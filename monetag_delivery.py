import asyncio

from pyrogram.errors import FloodWait

from config import AUTO_DELETE_TIME, PROTECT_CONTENT, LEGACY_DB_CHANNEL_IDS
from daily_stats import record_event
from autopost_database import get_batch
from file_cache import get_or_fetch, send_cached
from helper_func import decode, delete_file


async def deliver_payload(client, user_id: int, payload: str) -> int:
    decoded = await decode(payload)
    argument = decoded.split("-")
    if len(argument) == 2 and argument[0] == "batch":
        batch = await get_batch(argument[1])
        if not batch: return 0
        sent_messages = []; delivered = 0
        for item in batch.get("files", []):
            sent = await client.send_cached_media(user_id, item["file_id"], protect_content=PROTECT_CONTENT)
            if sent:
                delivered += 1; await record_event("file_received", user_id)
                if AUTO_DELETE_TIME and AUTO_DELETE_TIME > 0: sent_messages.append(sent)
        if sent_messages: asyncio.create_task(delete_file(sent_messages, client, None))
        return delivered
    db_channels = [int(client.db_channel.id)] + [int(x) for x in LEGACY_DB_CHANNEL_IDS]
    channel_id = None
    if len(argument) not in (2, 3) or argument[0] != "get": return 0
    try: encoded_ids = [int(x) for x in argument[1:]]
    except (TypeError, ValueError): return 0
    for candidate in db_channels:
        divisor = abs(candidate)
        if divisor and all(x > 0 and x % divisor == 0 for x in encoded_ids):
            channel_id = candidate; decoded_ids = [x // divisor for x in encoded_ids]; break
    if channel_id is None: return 0
    if len(decoded_ids) == 1: ids = decoded_ids
    else:
        first, last = decoded_ids
        ids = range(first, last + 1) if first <= last else range(first, last - 1, -1)

    sent_messages = []
    delivered = 0
    for message_id in ids:
        for attempt in range(2):
            try:
                cached = await get_or_fetch(client, message_id, channel_id)
                if not cached:
                    break
                sent = await send_cached(client, user_id, cached, PROTECT_CONTENT)
                if sent:
                    delivered += 1
                    await record_event("file_received", user_id)
                    if AUTO_DELETE_TIME and AUTO_DELETE_TIME > 0:
                        sent_messages.append(sent)
                break
            except FloodWait as error:
                if attempt == 0:
                    await asyncio.sleep(error.value)
                    continue
                raise

    if sent_messages:
        asyncio.create_task(delete_file(sent_messages, client, None))
    return delivered
