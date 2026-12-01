import asyncio
from pathlib import Path

import aiohttp
import uvloop
from pyrogram import Client, idle

from auto_repost import AutoRepostWorker
from config import API_HASH, APP_ID, CHANNEL_ID, LOGGER, TG_BOT_TOKEN

logger = LOGGER(__name__)


async def prime_db_channel_peer(bot, chat_id=CHANNEL_ID):
    """Seed the in-memory Pyrogram peer cache from a Bot API channel update."""
    base = f"https://api.telegram.org/bot{TG_BOT_TOKEN}"
    timeout = aiohttp.ClientTimeout(total=20)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(
            f"{base}/sendMessage",
            data={"chat_id": str(chat_id), "text": "Auto-post worker initialization"},
        ) as response:
            payload = await response.json(content_type=None)
        message_id = (payload.get("result") or {}).get("message_id")
        if not message_id:
            raise RuntimeError(payload.get("description") or "DB channel peer initialization failed")
        try:
            # Let Pyrogram consume the channel_post update produced by the
            # Bot API message above, which seeds the numeric channel peer.
            await asyncio.sleep(5)
            await bot.get_chat(chat_id)
        finally:
            async with session.post(
                f"{base}/deleteMessage",
                data={"chat_id": str(chat_id), "message_id": str(message_id)},
            ):
                pass


async def main():
    session_path = Path(__file__).with_name(".bot_session_string")
    session_string = session_path.read_text().strip() if session_path.exists() else None
    bot = Client(
        "auto_repost_delivery_bot",
        api_id=APP_ID,
        api_hash=API_HASH,
        bot_token=TG_BOT_TOKEN,
        session_string=session_string,
        in_memory=True,
        no_updates=False,
    )
    await bot.start()
    while True:
        try:
            bot.db_channel = await bot.get_chat(CHANNEL_ID)
            break
        except (ValueError, RuntimeError) as error:
            try:
                await prime_db_channel_peer(bot)
                bot.db_channel = await bot.get_chat(CHANNEL_ID)
                break
            except Exception as retry_error:
                logger.warning(
                    "DB channel %s unavailable; retrying in 30s: %s",
                    CHANNEL_ID,
                    retry_error or error,
                )
                await asyncio.sleep(30)
    # Prime every active target as well; numeric private channels cannot be
    # resolved by a fresh in-memory bot session until an update is consumed.
    from autopost_database import list_channel_pairs
    for pair in await list_channel_pairs(active_only=True):
        target = int(pair["target_channel"])
        try:
            await bot.get_chat(target)
        except ValueError:
            await prime_db_channel_peer(bot, target)

    me = await bot.get_me()
    bot.username = me.username
    worker = AutoRepostWorker(bot)
    bot.auto_repost_worker = worker
    started = await worker.start()
    if not started:
        logger.warning("External auto-repost worker is configured but currently disabled")
    try:
        await idle()
    finally:
        await worker.stop()
        await bot.stop()


if __name__ == "__main__":
    uvloop.run(main())
