from pyrogram import filters
from pyrogram.enums import ChatMemberStatus

from bot import Bot
from admin_fsub_common import get_enabled_force_sub_entries
from daily_stats import record_event


@Bot.on_chat_member_updated(filters.group | filters.channel)
async def track_fsub_join(client, update):
    chat_id = getattr(getattr(update, "chat", None), "id", 0)
    enabled = {entry["channel_id"] for entry in get_enabled_force_sub_entries()}
    if chat_id not in enabled:
        return
    old_status = getattr(getattr(update, "old_chat_member", None), "status", None)
    new_member = getattr(update, "new_chat_member", None)
    new_status = getattr(new_member, "status", None)
    active = {ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER}
    if new_status in active and old_status not in active:
        await record_event("fsub_join", getattr(getattr(new_member, "user", None), "id", 0))
