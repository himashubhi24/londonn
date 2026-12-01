import asyncio
import inspect
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import aiohttp
from pyrogram.enums import ChatMemberStatus
from pyrogram.errors import (
    ChannelInvalid,
    ChannelPrivate,
    ChatAdminRequired,
    ChatWriteForbidden,
    FloodWait,
    PeerIdInvalid,
    UsernameInvalid,
    UsernameNotOccupied,
)
from pyrogram.errors.exceptions.bad_request_400 import UserNotParticipant
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

import config


STORE_PATH = Path(__file__).resolve().parent / "force_sub_store.json"
ACTIVE_STATUSES = {
    ChatMemberStatus.OWNER,
    ChatMemberStatus.ADMINISTRATOR,
    ChatMemberStatus.MEMBER,
}

# Errors that mean the channel itself is gone/unreachable (bot kicked, channel
# deleted, username freed, etc.) as opposed to the user simply not being a
# member. Seeing one of these repeatedly means the FSUB entry is dead weight.
FATAL_FSUB_ERRORS = (
    ChannelInvalid,
    ChannelPrivate,
    ChatAdminRequired,
    PeerIdInvalid,
    UsernameInvalid,
    UsernameNotOccupied,
    ChatWriteForbidden,
)


_REQUEST_INVITE_LOCKS = {}


def _request_invite_lock(channel_id):
    """Serialize first-time invite creation inside one bot process."""
    key = _safe_int(channel_id)
    lock = _REQUEST_INVITE_LOCKS.get(key)
    if lock is None:
        lock = __import__("asyncio").Lock()
        _REQUEST_INVITE_LOCKS[key] = lock
    return lock


def _now():
    return datetime.now(timezone.utc).isoformat()


def _safe_int(value):
    if value in (None, "", False):
        return 0
    try:
        return int(str(value).strip())
    except Exception:
        return 0


def _config_admins():
    admins = set()
    for value in getattr(config, "ADMINS", []) or []:
        ivalue = _safe_int(value)
        if ivalue:
            admins.add(ivalue)
    owner_id = _safe_int(getattr(config, "OWNER_ID", 0))
    if owner_id:
        admins.add(owner_id)
    return admins


def _default_store():
    return {
        "enabled": True,
        "link_flow_enabled": True,
        "request_auto_approve": False,
        "channels": [],
        "join_requests": {},
        "removal_log": [],
        "disabled_channels": [],
    }


def load_store():
    if not STORE_PATH.exists():
        return _default_store()
    try:
        data = json.loads(STORE_PATH.read_text())
    except Exception:
        return _default_store()
    store = _default_store()
    if isinstance(data, dict):
        store.update({k: v for k, v in data.items() if k in store})
    if not isinstance(store["channels"], list):
        store["channels"] = []
    if not isinstance(store["join_requests"], dict):
        store["join_requests"] = {}
    if not isinstance(store["removal_log"], list):
        store["removal_log"] = []
    if not isinstance(store["disabled_channels"], list):
        store["disabled_channels"] = []
    return store


def save_store(store):
    # write-then-rename so a concurrent reader never sees a half-written file
    tmp_path = STORE_PATH.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(store, indent=2, sort_keys=True) + "\n")
    tmp_path.replace(STORE_PATH)


def parse_channel_ids(text):
    ids = []
    for raw in (text or "").replace(",", " ").split():
        value = _safe_int(raw)
        if value:
            ids.append(value)
    return list(dict.fromkeys(ids))


def get_all_force_sub_entries():
    merged = {}
    for entry in load_store()["channels"]:
        channel_id = _safe_int(entry.get("channel_id"))
        if not channel_id:
            continue
        merged[channel_id] = {
            "channel_id": channel_id,
            "title": entry.get("title") or str(channel_id),
            "username": entry.get("username") or "",
            "enabled": bool(entry.get("enabled", True)),
            "request_mode": bool(entry.get("request_mode", False)),
            "source": entry.get("source", "dynamic"),
            "added_by": _safe_int(entry.get("added_by")),
            "created_at": entry.get("created_at") or _now(),
        }
    return list(merged.values())


def get_force_sub_entry(channel_id):
    wanted = _safe_int(channel_id)
    for entry in get_all_force_sub_entries():
        if _safe_int(entry.get("channel_id")) == wanted:
            return entry
    return None


def is_force_sub_globally_enabled():
    return bool(load_store().get("enabled", True))


def set_force_sub_globally_enabled(enabled):
    store = load_store()
    store["enabled"] = bool(enabled)
    save_store(store)


def is_link_flow_enabled():
    return bool(load_store().get("link_flow_enabled", True))


def set_link_flow_enabled(enabled):
    store = load_store()
    store["link_flow_enabled"] = bool(enabled)
    save_store(store)


def get_enabled_force_sub_entries():
    store = load_store()
    if not store.get("enabled", True):
        return []
    return [entry for entry in get_all_force_sub_entries() if entry.get("enabled", True)]


def remember_join_request(channel_id, user_id):
    channel_id = _safe_int(channel_id)
    user_id = _safe_int(user_id)
    if not channel_id or not user_id:
        return False
    store = load_store()
    requests = store.setdefault("join_requests", {})
    users = requests.setdefault(str(channel_id), {})
    users[str(user_id)] = _now()
    save_store(store)
    return True


def has_remembered_join_request(channel_id, user_id):
    store = load_store()
    users = store.get("join_requests", {}).get(str(_safe_int(channel_id)), {})
    return str(_safe_int(user_id)) in users


async def has_pending_join_request(client, channel_id, user_id):
    if has_remembered_join_request(channel_id, user_id):
        return True
    try:
        async for joiner in client.get_chat_join_requests(channel_id, limit=200):
            user = getattr(joiner, "user", None)
            if _safe_int(getattr(user, "id", 0)) == _safe_int(user_id):
                remember_join_request(channel_id, user_id)
                return True
    except Exception:
        pass
    return False


def build_pyrogram_markup(rows):
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    text=button["text"],
                    url=button.get("url"),
                    callback_data=button.get("callback_data"),
                )
                for button in row
            ]
            for row in rows
        ]
    )


def _build_markup_payload(rows, include_style=False):
    inline_keyboard = []
    for row in rows:
        payload_row = []
        for button in row:
            item = {"text": button["text"]}
            if button.get("url"):
                item["url"] = button["url"]
            if button.get("callback_data"):
                item["callback_data"] = button["callback_data"]
            if include_style and button.get("style"):
                item["style"] = button["style"]
            payload_row.append(item)
        if payload_row:
            inline_keyboard.append(payload_row)
    return {"inline_keyboard": inline_keyboard}


def _supports_native_button_styles():
    try:
        params = inspect.signature(InlineKeyboardButton.__init__).parameters
    except Exception:
        return False
    return "style" in params


async def _bot_api_request(method, payload):
    token = getattr(config, "TG_BOT_TOKEN", "") or ""
    if not token:
        raise RuntimeError("TG_BOT_TOKEN missing")
    url = f"https://api.telegram.org/bot{token}/{method}"
    async with aiohttp.ClientSession() as session:
        async with session.post(url, json=payload, timeout=30) as response:
            data = await response.json(content_type=None)
            if response.status != 200 or not data.get("ok"):
                raise RuntimeError(data.get("description") or f"Bot API {method} failed")
            return data["result"]


async def send_markup_message(
    client,
    *,
    chat_id,
    text,
    rows,
    reply_to_message_id=None,
    disable_web_page_preview=True,
):
    if _supports_native_button_styles():
        kwargs = {
            "chat_id": chat_id,
            "text": text,
            "reply_markup": build_pyrogram_markup(rows),
            "disable_web_page_preview": disable_web_page_preview,
        }
        if reply_to_message_id:
            kwargs["reply_to_message_id"] = reply_to_message_id
        sent = await client.send_message(**kwargs)
        return getattr(sent, "id", None)

    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": disable_web_page_preview,
        "reply_markup": _build_markup_payload(rows, include_style=True),
    }
    if reply_to_message_id:
        payload["reply_to_message_id"] = reply_to_message_id
        payload["allow_sending_without_reply"] = True
    result = await _bot_api_request("sendMessage", payload)
    return result.get("message_id")


async def edit_markup_message(
    client,
    *,
    chat_id,
    message_id,
    text,
    rows,
    disable_web_page_preview=True,
):
    if _supports_native_button_styles():
        await client.edit_message_text(
            chat_id=chat_id,
            message_id=message_id,
            text=text,
            reply_markup=build_pyrogram_markup(rows),
            disable_web_page_preview=disable_web_page_preview,
        )
        return

    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": disable_web_page_preview,
        "reply_markup": _build_markup_payload(rows, include_style=True),
    }
    await _bot_api_request("editMessageText", payload)


async def delete_message_ids_later(client, chat_id, message_ids, delay=300):
    try:
        await asyncio.sleep(delay)
        await client.delete_messages(chat_id, list(dict.fromkeys(mid for mid in message_ids if mid)))
    except Exception:
        pass


async def get_client_username(client):
    username = getattr(client, "username", None)
    if username:
        return username
    me = await client.get_me()
    username = me.username
    try:
        client.username = username
    except Exception:
        pass
    return username


async def _resolve_join_link(client, entry):
    channel_id = entry["channel_id"]
    try:
        chat = await client.get_chat(channel_id)
        title = chat.title or entry.get("title") or str(channel_id)
        username = getattr(chat, "username", None) or entry.get("username") or ""
    except PeerIdInvalid:
        raw = await _bot_api_request("getChat", {"chat_id": channel_id})
        title = raw.get("title") or entry.get("title") or str(channel_id)
        username = raw.get("username") or entry.get("username") or ""
        if entry.get("request_mode"):
            invite = await _bot_api_request("createChatInviteLink", {
                "chat_id": channel_id, "creates_join_request": True,
                "name": f"fsub-{title}"[:32],
            })
            return title, username, invite["invite_link"]
        if username:
            return title, username, f"https://t.me/{username}"
        link = raw.get("invite_link")
        if not link:
            link = await _bot_api_request("exportChatInviteLink", {"chat_id": channel_id})
        return title, username, link
    if entry.get("request_mode"):
        # A request-to-join link has no member/expiry limit, so one canonical
        # link is enough for every user. Persisting it prevents Telegram from
        # accumulating a new admin invite link on every /start or retry.
        stored_link = str(entry.get("request_invite_link") or "").strip()
        if stored_link.startswith("https://t.me/"):
            return title, username, stored_link

        async with _request_invite_lock(channel_id):
            store = load_store()
            canonical = next(
                (
                    item for item in store.get("channels", [])
                    if _safe_int(item.get("channel_id")) == _safe_int(channel_id)
                    and item.get("request_mode")
                ),
                None,
            )
            stored_link = str(
                (canonical or {}).get("request_invite_link") or ""
            ).strip()
            if not stored_link.startswith("https://t.me/"):
                invite = await client.create_chat_invite_link(
                    channel_id,
                    creates_join_request=True,
                    name=f"fsub-{title}",
                )
                stored_link = invite.invite_link
                if canonical is not None:
                    canonical["request_invite_link"] = stored_link
                    canonical["request_invite_created_at"] = _now()
                    save_store(store)
            entry["request_invite_link"] = stored_link
            return title, username, stored_link
    if username:
        return title, username, f"https://t.me/{username}"
    link = getattr(chat, "invite_link", None)
    if not link:
        link = await client.export_chat_invite_link(channel_id)
    return title, username, link


async def validate_channel(client, channel_id):
    try:
        chat = await client.get_chat(channel_id)
    except PeerIdInvalid:
        try:
            raw = await _bot_api_request("getChat", {"chat_id": channel_id})
            me = await _bot_api_request("getMe", {})
            member = await _bot_api_request("getChatMember", {"chat_id": channel_id, "user_id": me["id"]})
            if member.get("status") not in {"creator", "administrator", "member"}:
                raise RuntimeError(f"Bot is not active in {channel_id}")
            title = raw.get("title") or str(channel_id)
            username = raw.get("username") or ""
            link = f"https://t.me/{username}" if username else raw.get("invite_link")
            if not link:
                link = await _bot_api_request("exportChatInviteLink", {"chat_id": channel_id})
            return {"channel_id": channel_id, "title": title, "username": username, "link": link}
        except Exception as exc:
            raise RuntimeError(f"Channel access failed for {channel_id}: {exc}") from exc
    me = await client.get_me()
    try:
        member = await client.get_chat_member(channel_id, me.id)
    except Exception as exc:
        raise RuntimeError(f"Bot is not a member/admin in {channel_id}: {exc}")
    if member.status not in ACTIVE_STATUSES:
        raise RuntimeError(f"Bot is not active in {channel_id}")
    title, username, link = await _resolve_join_link(
        client,
        {
            "channel_id": channel_id,
            "title": chat.title or str(channel_id),
            "username": getattr(chat, "username", None) or "",
            "request_mode": False,
        },
    )
    return {
        "channel_id": channel_id,
        "title": title,
        "username": username,
        "link": link,
    }


async def add_force_sub_channels(client, channel_ids, request_mode, added_by):
    store = load_store()
    channels = {entry["channel_id"]: entry for entry in store["channels"] if _safe_int(entry.get("channel_id"))}
    added = []
    for channel_id in channel_ids:
        info = await validate_channel(client, channel_id)
        channels[channel_id] = {
            "channel_id": channel_id,
            "title": info["title"],
            "username": info["username"],
            "enabled": True,
            "request_mode": bool(request_mode),
            "source": "dynamic",
            "added_by": _safe_int(added_by),
            "created_at": channels.get(channel_id, {}).get("created_at") or _now(),
        }
        added.append(channels[channel_id])
    store["channels"] = sorted(channels.values(), key=lambda item: str(item.get("title") or item["channel_id"]).lower())
    disabled = {_safe_int(value) for value in store.get("disabled_channels", [])}
    disabled.difference_update({_safe_int(value) for value in channel_ids})
    store["disabled_channels"] = sorted(value for value in disabled if value)
    save_store(store)
    return added


def remove_force_sub_channels(channel_ids):
    store = load_store()
    before = len(store["channels"])
    wanted = set(channel_ids)
    store["channels"] = [entry for entry in store["channels"] if _safe_int(entry.get("channel_id")) not in wanted]
    save_store(store)
    return before - len(store["channels"])


def set_force_sub_channels_enabled(channel_ids, enabled):
    store = load_store()
    wanted = set(channel_ids)
    changed = 0
    for entry in store["channels"]:
        if _safe_int(entry.get("channel_id")) in wanted:
            if bool(entry.get("enabled", True)) != bool(enabled):
                entry["enabled"] = bool(enabled)
                changed += 1
    save_store(store)
    return changed


_MEMBERSHIP_CACHE = {}
_MEMBERSHIP_CACHE_TTL = 600  # seconds; avoids a get_chat_member round-trip on every message

# Auto-cleanup bookkeeping for FSUB channels that start throwing fatal errors
# (bot kicked, channel deleted, username freed, etc). We only remove a channel
# after it fails FATAL_STRIKE_THRESHOLD times, with at least FATAL_STRIKE_MIN_GAP
# seconds between counted strikes, so a transient Telegram-side blip (which can
# look identical to a dead channel for one call) doesn't nuke a healthy entry.
_FATAL_STRIKES = {}  # channel_id -> (count, last_strike_monotonic)
_FATAL_STRIKE_THRESHOLD = 3
_FATAL_STRIKE_MIN_GAP = 30
_LAST_CHECKED = {}  # channel_id -> unix timestamp of last live Telegram check


def _register_fatal_strike(channel_id):
    channel_id = _safe_int(channel_id)
    now = time.monotonic()
    count, last = _FATAL_STRIKES.get(channel_id, (0, 0.0))
    if count and now - last < _FATAL_STRIKE_MIN_GAP:
        return count
    count += 1
    _FATAL_STRIKES[channel_id] = (count, now)
    return count


def _clear_fatal_strikes(channel_id):
    _FATAL_STRIKES.pop(_safe_int(channel_id), None)


def _invalidate_membership_cache_for_channel(channel_id):
    channel_id = _safe_int(channel_id)
    for key in list(_MEMBERSHIP_CACHE.keys()):
        if key[0] == channel_id:
            _MEMBERSHIP_CACHE.pop(key, None)


def _record_channel_removal(channel_id, title, reason):
    channel_id = _safe_int(channel_id)
    store = load_store()
    store.setdefault("removal_log", [])
    store.setdefault("disabled_channels", [])
    if channel_id not in store["disabled_channels"]:
        store["disabled_channels"].append(channel_id)
    store["removal_log"].insert(
        0,
        {
            "channel_id": channel_id,
            "title": title,
            "reason": reason,
            "removed_at": _now(),
        },
    )
    store["removal_log"] = store["removal_log"][:200]
    store["channels"] = [
        entry for entry in store["channels"]
        if _safe_int(entry.get("channel_id")) != channel_id
    ]
    save_store(store)


async def _notify_fsub_removal(client, channel_id, title, reason):
    text = (
        "⚠️ <b>FSub channel automatically removed</b>\n\n"
        f"<b>Channel:</b> {title}\n"
        f"<b>ID:</b> <code>{channel_id}</code>\n"
        f"<b>Reason:</b> <code>{reason}</code>\n\n"
        "Bot can no longer access this channel, so it was removed from FSub "
        "to prevent users getting stuck. Add it again after restoring bot access."
    )
    recipients = list(_config_admins())
    log_channel = _safe_int(getattr(config, "LOG_CHANNEL", 0))
    if log_channel:
        recipients.append(log_channel)
    for recipient in dict.fromkeys(recipients):
        try:
            await client.send_message(recipient, text)
        except Exception:
            pass


async def _handle_fatal_channel_error(client, channel_id, exc):
    channel_id = _safe_int(channel_id)
    strikes = _register_fatal_strike(channel_id)
    if strikes < _FATAL_STRIKE_THRESHOLD:
        return
    entry = get_force_sub_entry(channel_id)
    title = (entry.get("title") if entry else None) or str(channel_id)
    _record_channel_removal(channel_id, title, type(exc).__name__)
    _invalidate_membership_cache_for_channel(channel_id)
    _clear_fatal_strikes(channel_id)
    await _notify_fsub_removal(client, channel_id, title, type(exc).__name__)


async def _get_membership_status(client, channel_id, user_id):
    key = (channel_id, user_id)
    now = time.monotonic()
    cached = _MEMBERSHIP_CACHE.get(key)
    # Cache only successful membership checks. Caching a negative result for
    # ten minutes keeps newly joined users trapped behind the force-sub gate.
    if cached and cached[1] == "active" and now - cached[0] < _MEMBERSHIP_CACHE_TTL:
        return cached[1]
    try:
        member = await client.get_chat_member(channel_id, user_id)
        status = "active" if member.status in ACTIVE_STATUSES else "inactive"
        _clear_fatal_strikes(channel_id)
        _LAST_CHECKED[_safe_int(channel_id)] = time.time()
    except UserNotParticipant:
        status = "not_participant"
        _clear_fatal_strikes(channel_id)
        _LAST_CHECKED[_safe_int(channel_id)] = time.time()
    except PeerIdInvalid:
        try:
            raw = await _bot_api_request("getChatMember", {"chat_id": channel_id, "user_id": user_id})
            status = "active" if raw.get("status") in {"creator", "administrator", "member"} else "inactive"
        except Exception as exc:
            status = "not_participant" if "not found" in str(exc).lower() else "error"
    except FATAL_FSUB_ERRORS as exc:
        # Don't make the user pay for a broken channel: let them through this
        # gate rather than get stuck, while we confirm (via strikes) whether
        # the channel is actually dead and should be dropped from FSUB.
        status = "error"
        _LAST_CHECKED[_safe_int(channel_id)] = time.time()
        await _handle_fatal_channel_error(client, channel_id, exc)
    except Exception:
        status = "error"
    _MEMBERSHIP_CACHE[key] = (now, status)
    return status


async def is_user_authorized_for_force_sub(client, user_id):
    if user_id in _config_admins():
        return True
    entries = get_enabled_force_sub_entries()
    if not entries:
        return True
    for entry in entries:
        status = await _get_membership_status(client, entry["channel_id"], user_id)
        if status in {"inactive", "not_participant"}:
            if entry.get("request_mode") and await has_pending_join_request(client, entry["channel_id"], user_id):
                continue
            return False
    return True


async def get_missing_force_sub_entries(client, user_id):
    if user_id in _config_admins():
        return []
    missing = []
    for entry in get_enabled_force_sub_entries():
        status = await _get_membership_status(client, entry["channel_id"], user_id)
        if status in {"inactive", "not_participant"}:
            if entry.get("request_mode") and await has_pending_join_request(client, entry["channel_id"], user_id):
                continue
            missing.append(entry)
    return missing


def _format_force_message(message, missing_entries):
    template = getattr(
        config,
        "FORCE_MSG",
        "Hello {first}!\nPlease join the required channel(s), then tap Try Again.",
    )
    user = message.from_user
    values = {
        "first": user.first_name or "",
        "last": user.last_name or "",
        "username": "" if not user.username else f"@{user.username}",
        "mention": user.mention if user else "",
        "id": user.id if user else 0,
    }
    try:
        text = template.format(**values)
    except Exception:
        text = template
    return text


async def build_force_sub_rows(client, message, missing_entries):
    rows = []
    current_row = []
    for entry in missing_entries:
        try:
            title, username, link = await _resolve_join_link(client, entry)
            entry["title"] = title
            entry["username"] = username
        except Exception:
            title = entry.get("title") or str(entry["channel_id"])
            link = None
        if link:
            current_row.append(
                {
                    "text": "Join Channel",
                    "url": link,
                    "style": "primary",
                }
            )
            if len(current_row) == 2:
                rows.append(current_row)
                current_row = []
    if current_row:
        rows.append(current_row)
    bot_username = await get_client_username(client)
    payload = ""
    try:
        payload = message.command[1]
    except Exception:
        payload = ""
    retry_url = f"https://t.me/{bot_username}?start={payload}" if payload else f"https://t.me/{bot_username}"
    rows.append([{"text": "Try Again", "url": retry_url, "style": "success"}])
    return rows


async def send_force_sub_gate(client, message):
    missing_entries = await get_missing_force_sub_entries(client, message.from_user.id)
    if not missing_entries:
        return False
    rows = await build_force_sub_rows(client, message, missing_entries)
    text = _format_force_message(message, missing_entries)
    sent_message_id = await send_markup_message(
        client,
        chat_id=message.chat.id,
        text=text,
        rows=rows,
        reply_to_message_id=message.id,
        disable_web_page_preview=True,
    )
    asyncio.create_task(delete_message_ids_later(client, message.chat.id, [message.id, sent_message_id], 300))
    return True


async def handle_join_request(client, join_request):
    chat_id = _safe_int(getattr(getattr(join_request, "chat", None), "id", 0))
    user_id = _safe_int(getattr(getattr(join_request, "from_user", None), "id", 0))
    request_channels = {
        _safe_int(item.get("channel_id"))
        for item in get_all_force_sub_entries()
        if item.get("request_mode")
    }
    if chat_id in request_channels and user_id:
        remember_join_request(chat_id, user_id)
    # The request remains pending until an admin explicitly approves it.
    return False


async def approve_all_pending_join_requests(client):
    total = 0
    request_channels = [
        item for item in get_enabled_force_sub_entries()
        if item.get("request_mode")
    ]
    for entry in request_channels:
        chat_id = entry["channel_id"]
        async for joiner in client.get_chat_join_requests(chat_id, limit=200):
            user = getattr(joiner, "user", None)
            user_id = getattr(user, "id", 0)
            if not user_id:
                continue
            try:
                await client.approve_chat_join_request(chat_id, user_id)
                total += 1
            except FloodWait as exc:
                import asyncio
                await asyncio.sleep(exc.value)
                await client.approve_chat_join_request(chat_id, user_id)
                total += 1
            except Exception:
                continue
    return total


async def get_pending_join_request_counts(client, limit_per_channel=1000):
    items = []
    for entry in get_enabled_force_sub_entries():
        chat_id = entry["channel_id"]
        title = entry.get("title") or str(chat_id)
        count = 0
        try:
            async for _joiner in client.get_chat_join_requests(chat_id, limit=limit_per_channel):
                count += 1
        except Exception:
            continue
        items.append(
            {
                "channel_id": chat_id,
                "title": title,
                "count": count,
            }
        )
    return items


async def approve_pending_join_requests_for_channel(client, channel_id, limit_count):
    channel_id = _safe_int(channel_id)
    limit_count = max(0, _safe_int(limit_count))
    if not channel_id or not limit_count:
        return 0
    approved = 0
    async for joiner in client.get_chat_join_requests(channel_id, limit=limit_count):
        user = getattr(joiner, "user", None)
        user_id = getattr(user, "id", 0)
        if not user_id:
            continue
        try:
            await client.approve_chat_join_request(channel_id, user_id)
            approved += 1
        except FloodWait as exc:
            await asyncio.sleep(exc.value)
            await client.approve_chat_join_request(channel_id, user_id)
            approved += 1
        except Exception:
            continue
        if approved >= limit_count:
            break
    return approved


def render_force_sub_list():
    lines = [
        "<b>Force-Subscribe Settings</b>",
        f"Global gate: <code>{'ON' if is_force_sub_globally_enabled() else 'OFF'}</code>",
        f"Link flow: <code>{'ON' if is_link_flow_enabled() else 'OFF'}</code>",
        "",
    ]
    entries = get_all_force_sub_entries()
    if not entries:
        lines.append("No force-sub channels configured.")
    else:
        for item in entries:
            lines.append(
                f"<code>{item['channel_id']}</code> | "
                f"{item.get('title') or item['channel_id']} | "
                f"{'request' if item.get('request_mode') else 'normal'} | "
                f"{'enabled' if item.get('enabled', True) else 'disabled'} | "
                f"{item.get('source', 'dynamic')}"
            )
    lines.extend(
        [
            "",
            "Dynamic buttons hide channels already joined by the user.",
            "Request-mode channels create request-to-join links when possible.",
        ]
    )
    return "\n".join(lines)


def render_fsub_health_text():
    lines = ["<b>Force-Sub Health Status</b>", ""]
    entries = get_all_force_sub_entries()
    if not entries:
        lines.append("No force-sub channels configured.")
    else:
        for entry in entries:
            channel_id = _safe_int(entry.get("channel_id"))
            strikes, _ = _FATAL_STRIKES.get(channel_id, (0, 0.0))
            last_checked = _LAST_CHECKED.get(channel_id)
            if last_checked:
                last_checked_str = datetime.fromtimestamp(last_checked, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            else:
                last_checked_str = "never"
            if strikes == 0:
                health = "🟢 healthy"
            elif strikes < _FATAL_STRIKE_THRESHOLD:
                health = f"🟡 {strikes}/{_FATAL_STRIKE_THRESHOLD} strikes"
            else:
                health = "🔴 pending removal"
            lines.append(
                f"<code>{channel_id}</code> | {entry.get('title') or channel_id} | {health} | last check: {last_checked_str}"
            )
    removals = load_store().get("removal_log", [])[:10]
    if removals:
        lines.append("")
        lines.append("<b>Recent auto-removals</b>")
        for item in removals:
            lines.append(
                f"• {item.get('title')} (<code>{item.get('channel_id')}</code>) — "
                f"{item.get('reason')} @ {item.get('removed_at')}"
            )
    lines.append("")
    lines.append("Use /fsub_add &lt;channel_id&gt; or /fsub_remove &lt;channel_id&gt; for manual control.")
    return "\n".join(lines)


async def fsub_health_check_loop(client, interval_seconds=5 * 60):
    """Background task: every interval_seconds, proactively get_chat() every
    enabled FSUB channel so dead channels are caught before a real user hits
    the gate and gets stuck."""
    await asyncio.sleep(15)  # let the client finish connecting first
    while True:
        try:
            for entry in get_all_force_sub_entries():
                channel_id = _safe_int(entry.get("channel_id"))
                if not channel_id:
                    continue
                try:
                    await client.get_chat(channel_id)
                    _LAST_CHECKED[channel_id] = time.time()
                    _clear_fatal_strikes(channel_id)
                except FATAL_FSUB_ERRORS as exc:
                    _LAST_CHECKED[channel_id] = time.time()
                    await _handle_fatal_channel_error(client, channel_id, exc)
                except Exception:
                    pass
                await asyncio.sleep(2)  # stagger calls, avoid a FloodWait burst
        except Exception:
            pass
        await asyncio.sleep(interval_seconds)


_health_check_task_started = False


def start_fsub_health_check_task(client, interval_seconds=5 * 60):
    global _health_check_task_started
    if _health_check_task_started:
        return None
    _health_check_task_started = True
    return asyncio.create_task(fsub_health_check_loop(client, interval_seconds))
