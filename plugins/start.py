#(©)CodeXBotz

import os
import asyncio
from pyrogram import Client, filters
from pyrogram.enums import ParseMode
from pyrogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo
from pyrogram.errors import FloodWait, UserIsBlocked, InputUserDeactivated

from bot import Bot
from config import ADMINS, START_MSG, CUSTOM_CAPTION, DISABLE_CHANNEL_BUTTON, PROTECT_CONTENT, START_PIC, AUTO_DELETE_TIME, AUTO_DELETE_MSG, LEGACY_DB_CHANNEL_IDS
from helper_func import decode, delete_file
from database.database import add_user, del_user, full_userbase, present_user
from autopost_database import get_batch
from admin_fsub_common import send_force_sub_gate
from file_cache import get_or_fetch, send_cached
from daily_stats import record_event
from monetag_gate import consume_gate, create_gate


MONETAG_WEBAPP_URL = os.environ.get(
    "MONETAG_WEBAPP_URL", "https://iluvinvoice.net/london/monetag"
)


@Bot.on_message(filters.command('start') & filters.private)
async def start_command(client: Client, message: Message):
    if await send_force_sub_gate(client, message):
        return
    id = message.from_user.id
    if not await present_user(id):
        try:
            await add_user(id)
            await record_event("new_user", id)
        except:
            pass
    text = message.text
    if len(text)>7:
        try:
            base64_string = text.split(" ", 1)[1]
        except:
            return
        if base64_string.startswith("verified_"):
            original_payload = consume_gate(base64_string[9:], id)
            if not original_payload:
                await message.reply_text("⚠️ Verification expired or incomplete. Please open the original file link and try again.")
                return
            base64_string = original_payload
        else:
            token = create_gate(id, base64_string)
            webapp_url = f"{MONETAG_WEBAPP_URL}?token={token}"
            await message.reply_text(
                "🔒 <b>One short ad is required to unlock this file.</b>\n\nTap below, complete the ad, and your file will be released automatically.",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("▶️ Watch Ad & Unlock", web_app=WebAppInfo(url=webapp_url))
                ]]),
            )
            return
        string = await decode(base64_string)
        argument = string.split("-")
        track_msgs = []
        if len(argument) == 2 and argument[0] == "batch":
            batch = await get_batch(argument[1])
            if not batch or not batch.get("files"):
                await message.reply_text("⚠️ This file link is unavailable right now. Please contact the owner.")
                return
            for item in batch["files"]:
                try:
                    sent = await client.send_cached_media(message.from_user.id, item["file_id"], protect_content=PROTECT_CONTENT)
                    await record_event("file_received", id)
                    if sent and AUTO_DELETE_TIME and AUTO_DELETE_TIME > 0: track_msgs.append(sent)
                except FloodWait as e:
                    await asyncio.sleep(e.value)
                    sent = await client.send_cached_media(message.from_user.id, item["file_id"], protect_content=PROTECT_CONTENT)
                    await record_event("file_received", id)
                    if sent and AUTO_DELETE_TIME and AUTO_DELETE_TIME > 0: track_msgs.append(sent)
                except Exception as e:
                    print(f"Batch file delivery failed: {e}")
        else:
            db_channels = [int(client.db_channel.id)] + [int(x) for x in LEGACY_DB_CHANNEL_IDS]
            selected_channel = None
            ids = None
            if len(argument) in (2, 3) and argument[0] == "get":
                try: encoded_ids = [int(x) for x in argument[1:]]
                except (TypeError, ValueError): return
                for db_channel_id in db_channels:
                    divisor = abs(db_channel_id)
                    if divisor and all(x > 0 and x % divisor == 0 for x in encoded_ids):
                        decoded_ids = [x // divisor for x in encoded_ids]
                        selected_channel = db_channel_id
                        break
                if selected_channel is None:
                    await message.reply_text("⚠️ This file link could not be resolved. Please contact the owner.")
                    return
                if len(decoded_ids) == 1: ids = decoded_ids
                else:
                    first, last = decoded_ids
                    ids = range(first, last + 1) if first <= last else range(first, last - 1, -1)
            if ids is None: return
            for message_id in ids:
                try:
                    cached = await get_or_fetch(client, message_id, selected_channel)
                    if not cached:
                        continue
                    sent = await send_cached(client, message.from_user.id, cached, PROTECT_CONTENT)
                    if sent:
                        await record_event("file_received", id)
                    if sent and AUTO_DELETE_TIME and AUTO_DELETE_TIME > 0:
                        track_msgs.append(sent)
                except FloodWait as e:
                    await asyncio.sleep(e.value)
                    try:
                        cached = await get_or_fetch(client, message_id, selected_channel)
                        sent = await send_cached(client, message.from_user.id, cached, PROTECT_CONTENT)
                        if sent:
                            await record_event("file_received", id)
                        if sent and AUTO_DELETE_TIME and AUTO_DELETE_TIME > 0:
                            track_msgs.append(sent)
                    except Exception as retry_error:
                        print(f"Cached delivery retry failed for {message_id}: {retry_error}")
                except Exception as e:
                    print(f"Cached delivery failed for {message_id}: {e}")

        if track_msgs:
            asyncio.create_task(delete_file(track_msgs, client, None))
        else:
            print("No messages to track for deletion.")

        return
    else:
        reply_markup = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("😊 About Me", callback_data = "about"),
                    InlineKeyboardButton("🔒 Close", callback_data = "close")
                ]
            ]
        )
        if START_PIC:  # Check if START_PIC has a value
            await message.reply_photo(
                photo=START_PIC,
                caption=START_MSG.format(
                    first=message.from_user.first_name,
                    last=message.from_user.last_name,
                    username=None if not message.from_user.username else '@' + message.from_user.username,
                    mention=message.from_user.mention,
                    id=message.from_user.id
                ),
                reply_markup=reply_markup,
                quote=True
            )
        else:  # If START_PIC is empty, send only the text
            await message.reply_text(
                text=START_MSG.format(
                    first=message.from_user.first_name,
                    last=message.from_user.last_name,
                    username=None if not message.from_user.username else '@' + message.from_user.username,
                    mention=message.from_user.mention,
                    id=message.from_user.id
                ),
                reply_markup=reply_markup,
                disable_web_page_preview=True,
                quote=True
            )
        return

    
#=====================================================================================##

WAIT_MSG = """"<b>Processing ...</b>"""

REPLY_ERROR = """<code>Use this command as a replay to any telegram message with out any spaces.</code>"""

#=====================================================================================##


@Bot.on_message(filters.command('users') & filters.private & filters.user(ADMINS))
async def get_users(client: Bot, message: Message):
    msg = await client.send_message(chat_id=message.chat.id, text=WAIT_MSG)
    users = await full_userbase()
    await msg.edit(f"{len(users)} users are using this bot")

@Bot.on_message(filters.private & filters.command('broadcast') & filters.user(ADMINS))
async def send_text(client: Bot, message: Message):
    if message.reply_to_message:
        query = await full_userbase()
        broadcast_msg = message.reply_to_message
        total = 0
        successful = 0
        blocked = 0
        deleted = 0
        unsuccessful = 0
        
        pls_wait = await message.reply("<i>Broadcasting Message.. This will Take Some Time</i>")
        for chat_id in query:
            try:
                await broadcast_msg.copy(chat_id)
                successful += 1
            except FloodWait as e:
                await asyncio.sleep(e.value)
                await broadcast_msg.copy(chat_id)
                successful += 1
            except UserIsBlocked:
                await del_user(chat_id)
                await record_event("blocked", chat_id)
                blocked += 1
            except InputUserDeactivated:
                await del_user(chat_id)
                deleted += 1
            except:
                unsuccessful += 1
                pass
            total += 1
        
        status = f"""<b><u>Broadcast Completed</u>

Total Users: <code>{total}</code>
Successful: <code>{successful}</code>
Blocked Users: <code>{blocked}</code>
Deleted Accounts: <code>{deleted}</code>
Unsuccessful: <code>{unsuccessful}</code></b>"""
        
        return await pls_wait.edit(status)

    else:
        msg = await message.reply(REPLY_ERROR)
        await asyncio.sleep(8)
        await msg.delete()
