"""Manual admin command for adding request-mode force-sub channels."""

from pyrogram import filters
from pyrogram.types import Message

from admin_fsub_common import (
    add_force_sub_channels,
    parse_channel_ids,
    set_force_sub_globally_enabled,
)
from bot import Bot
from config import ADMINS


@Bot.on_message(
    filters.command(["fsub_add_request", "addreqfsubs"])
    & filters.private
    & filters.user(ADMINS),
    group=-2,
)
async def fsub_add_request_command(client: Bot, message: Message):
    channel_ids = parse_channel_ids(" ".join(message.command[1:]))
    if not channel_ids:
        await message.reply_text(
            "Usage: <code>/fsub_add_request -1001234567890</code>"
        )
        return

    try:
        added = await add_force_sub_channels(
            client,
            channel_ids,
            True,
            message.from_user.id,
        )
        set_force_sub_globally_enabled(True)
        text = "\n".join(
            f"✅ {item['title']} added as request FSUB" for item in added
        ) or "Nothing added."
        await message.reply_text(text)
    except Exception as exc:
        await message.reply_text(f"Failed: <code>{exc}</code>")
    message.stop_propagation()
