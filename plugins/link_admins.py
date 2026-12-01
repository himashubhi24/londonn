import json
from pathlib import Path

from pyrogram import filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot import Bot
from config import ADMINS


STORE_PATH = Path(__file__).resolve().parent / "link_admins.json"
PENDING = {}


def load_ids():
    try:
        data = json.loads(STORE_PATH.read_text())
        return {int(value) for value in data if int(value) > 0}
    except Exception:
        return set()


def save_ids(values):
    STORE_PATH.write_text(json.dumps(sorted(values), indent=2) + "\n")


def is_link_admin(user_id):
    return int(user_id or 0) in set(ADMINS) | load_ids()


async def allowed_filter(_, __, update):
    user = getattr(update, "from_user", None)
    return bool(user and is_link_admin(user.id))


LINK_ADMINS = filters.create(allowed_filter)


def keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("➕ Add", callback_data="linkadmin:add"),
            InlineKeyboardButton("➖ Remove", callback_data="linkadmin:remove"),
        ],
        [
            InlineKeyboardButton("📋 List", callback_data="linkadmin:list"),
            InlineKeyboardButton("❌ Close", callback_data="linkadmin:close"),
        ],
    ])


def panel_text():
    ids = sorted(load_ids())
    listing = "\n".join(f"• <code>{value}</code>" for value in ids) or "No limited link admins."
    return (
        "<b>🔗 Link Admin Panel</b>\n\n"
        "These users can only create single links and use /batch.\n\n"
        f"{listing}"
    )


@Bot.on_message(filters.private & filters.user(ADMINS) & filters.command("linkadmin"))
async def open_link_admin_panel(_, message):
    PENDING.pop(message.from_user.id, None)
    await message.reply_text(panel_text(), reply_markup=keyboard())


@Bot.on_callback_query(filters.user(ADMINS) & filters.regex(r"^linkadmin:"))
async def link_admin_callback(_, query):
    action = query.data.split(":", 1)[1]
    if action == "close":
        PENDING.pop(query.from_user.id, None)
        await query.message.delete()
        return await query.answer()
    if action == "list" or action == "open":
        PENDING.pop(query.from_user.id, None)
        await query.message.edit_text(panel_text(), reply_markup=keyboard())
        return await query.answer()
    if action in {"add", "remove"}:
        PENDING[query.from_user.id] = action
        await query.answer()
        return await query.message.reply_text(
            "Send the user's numeric Telegram ID." if action == "add"
            else "Send the numeric Telegram ID to remove."
        )


@Bot.on_message(filters.private & filters.user(ADMINS) & filters.text, group=-2)
async def link_admin_input(_, message):
    action = PENDING.get(message.from_user.id)
    if not action:
        return
    try:
        user_id = int(message.text.strip())
        if user_id <= 0:
            raise ValueError
    except ValueError:
        message.stop_propagation()
        return await message.reply_text("❌ Send a valid positive numeric user ID.")

    values = load_ids()
    if action == "add":
        values.add(user_id)
        result = f"✅ <code>{user_id}</code> added as limited link admin."
    else:
        values.discard(user_id)
        result = f"✅ <code>{user_id}</code> removed."
    save_ids(values)
    PENDING.pop(message.from_user.id, None)
    message.stop_propagation()
    await message.reply_text(result, reply_markup=keyboard())

