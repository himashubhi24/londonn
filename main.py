import sys
import asyncio
import time
from pyrogram.errors import FloodWait

if sys.platform != "win32":
    try:
        import uvloop
        uvloop.install()
        asyncio.set_event_loop(uvloop.new_event_loop())
    except ImportError:
        pass

from bot import Bot

while True:
    try:
        Bot().run()
        break
    except FloodWait as error:
        time.sleep(error.value + 5)
