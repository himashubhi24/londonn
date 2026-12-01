import asyncio
from pyrogram.errors import PeerIdInvalid
from database.database import get_cached_file, save_cached_file
IN_FLIGHT_FETCHES = {}
MEDIA_TYPES = ("document", "video", "audio", "photo", "animation", "voice", "video_note", "sticker")
async def cache_message(message, channel_id=None):
    if not message or getattr(message, "empty", False) or getattr(message, "service", None): return None
    channel_id = int(channel_id or getattr(getattr(message, "chat", None), "id", 0) or 0) or None
    caption = message.caption.html if message.caption else (message.text.html if message.text else "")
    for media_type in MEDIA_TYPES:
        media = getattr(message, media_type, None)
        if media:
            await save_cached_file(message.id, media.file_id, media_type, caption, channel_id)
            return await get_cached_file(message.id, channel_id)
    await save_cached_file(message.id, "", "text", caption, channel_id)
    return await get_cached_file(message.id, channel_id)
async def get_or_fetch(client, message_id, channel_id=None):
    channel_id = int(channel_id or client.db_channel.id)
    cached = await get_cached_file(message_id, channel_id)
    if cached: return cached
    key = (channel_id, int(message_id)); existing = IN_FLIGHT_FETCHES.get(key)
    if existing: return await existing
    task = asyncio.create_task(_fetch(client, message_id, channel_id)); IN_FLIGHT_FETCHES[key] = task
    try: return await task
    finally: IN_FLIGHT_FETCHES.pop(key, None)
async def _fetch(client, message_id, channel_id):
    try:
        message = await client.get_messages(channel_id, message_id)
    except PeerIdInvalid:
        # Refresh Pyrogram's peer cache for legacy/new database channels.
        await client.get_chat(channel_id)
        message = await client.get_messages(channel_id, message_id)
    return await cache_message(message, channel_id)
async def send_cached(client, chat_id, cached, protect_content=False):
    if not cached: return None
    if cached["media_type"] == "text":
        return await client.send_message(chat_id, cached.get("caption") or " ", protect_content=protect_content)
    return await client.send_cached_media(chat_id, cached["file_id"], caption=cached.get("caption") or None, protect_content=protect_content)
