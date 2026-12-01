#(©)Codexbotz

import asyncio
import sys
from types import SimpleNamespace
import aiohttp
from aiohttp import web
import pyromod.listen
from pyrogram import Client
from pyrogram.enums import ParseMode
from datetime import datetime

from config import API_HASH, APP_ID, LOGGER, TG_BOT_TOKEN, TG_BOT_WORKERS, CHANNEL_ID, PORT
from daily_stats import daily_report_loop
from plugins import web_server


ascii_art = """
░█████╗░░█████╗░██████╗░███████╗██╗░░██╗██████╗░░█████╗░████████╗███████╗
██╔══██╗██╔══██╗██╔══██╗██╔════╝╚██╗██╔╝██╔══██╗██╔══██╗╚══██╔══╝╚════██║
██║░░╚═╝██║░░██║██║░░██║█████╗░░░╚███╔╝░██████╦╝██║░░██║░░░██║░░░░░███╔═╝
██║░░██╗██║░░██║██║░░██║██╔══╝░░░██╔██╗░██╔══██╗██║░░██║░░░██║░░░██╔══╝░░
╚█████╔╝╚█████╔╝██████╔╝███████╗██╔╝╚██╗██████╦╝╚█████╔╝░░░██║░░░███████╗
░╚════╝░░╚════╝░╚═════╝░╚══════╝╚═╝░░╚═╝╚═════╝░░╚════╝░░░░╚═╝░░░╚══════╝
"""

class Bot(Client):
    def __init__(self):
        super().__init__(
            name="Bot",
            api_hash=API_HASH,
            api_id=APP_ID,
            plugins={
                "root": "plugins"
            },
            workers=TG_BOT_WORKERS,
            bot_token=TG_BOT_TOKEN,
            in_memory=True
        )
        self.LOGGER = LOGGER

    async def _prime_db_channel_peer(self):
        base = f"https://api.telegram.org/bot{TG_BOT_TOKEN}"
        timeout = aiohttp.ClientTimeout(total=15)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                f"{base}/sendMessage",
                data={"chat_id": str(CHANNEL_ID), "text": "Bot initialization check"},
            ) as response:
                payload = await response.json(content_type=None)
            message_id = (payload.get("result") or {}).get("message_id")
            if not message_id:
                raise RuntimeError(payload.get("description") or "DB channel initialization failed")
            await asyncio.sleep(3)
            async with session.post(
                f"{base}/deleteMessage",
                data={"chat_id": str(CHANNEL_ID), "message_id": str(message_id)},
            ):
                pass

    async def start(self):
        await super().start()
        web_app = await web_server()
        web_app["bot_client"] = self
        web_app["logger"] = self.LOGGER(__name__)
        self.web_runner = web.AppRunner(web_app)
        await self.web_runner.setup()
        self.web_site = web.TCPSite(self.web_runner, "127.0.0.1", int(PORT))
        await self.web_site.start()
        self.LOGGER(__name__).info(f"WebApp server listening on 127.0.0.1:{PORT}")
        usr_bot_me = await self.get_me()
        self.username = usr_bot_me.username
        self.uptime = datetime.now()

        try:
            try:
                db_channel = await self.get_chat(CHANNEL_ID)
            except ValueError:
                await self._prime_db_channel_peer()
                db_channel = await self.get_chat(CHANNEL_ID)
            self.db_channel = db_channel
            test = await self.send_message(chat_id = db_channel.id, text = "Test Message")
            await test.delete()
        except Exception as e:
            self.LOGGER(__name__).warning(e)
            self.LOGGER(__name__).warning(f"Make Sure bot is Admin in DB Channel, and Double check the CHANNEL_ID Value, Current Value {CHANNEL_ID}")
            self.LOGGER(__name__).info("\nBot Stopped. Join https://t.me/CodeXBotzSupport for support")
            self.db_channel = SimpleNamespace(id=CHANNEL_ID, username=None)

        self.set_parse_mode(ParseMode.HTML)
        self.LOGGER(__name__).info(f"Bot Running..!\n\nCreated by \nhttps://t.me/CodeXBotz")
        print(ascii_art)
        print("""Welcome to CodeXBotz File Sharing Bot""")
        self.username = usr_bot_me.username
        self.daily_report_task = asyncio.create_task(daily_report_loop(self))

    async def stop(self, *args):
        task = getattr(self, "daily_report_task", None)
        if task:
            task.cancel()
        runner = getattr(self, "web_runner", None)
        if runner:
            await runner.cleanup()
        await super().stop()
        self.LOGGER(__name__).info("Bot stopped.")
