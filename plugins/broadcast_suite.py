import asyncio
import json
import os
import sqlite3
import time
from datetime import datetime
from pathlib import Path

from pyrogram import Client, filters
from pyrogram.errors import FloodWait, InputUserDeactivated, PeerIdInvalid, UserIsBlocked
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot import Bot
from config import ADMINS
from database.database import full_userbase


ROOT = Path(__file__).resolve().parent.parent
DB_PATH = ROOT / "broadcast_history.sqlite3"
STATE = {}
DRAFTS = {}
RUNNING = {}


def _db(sql, args=(), fetch=False, many=False):
    with sqlite3.connect(DB_PATH, timeout=30) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        cur = conn.executemany(sql, args) if many else conn.execute(sql, args)
        rows = cur.fetchall() if fetch else None
        conn.commit()
        return rows


def _init_db():
    _db("""CREATE TABLE IF NOT EXISTS broadcasts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL,
        mode TEXT NOT NULL,
        source_chat INTEGER NOT NULL,
        source_ids TEXT NOT NULL,
        buttons TEXT NOT NULL DEFAULT '[]',
        status TEXT NOT NULL DEFAULT 'ready',
        total INTEGER NOT NULL DEFAULT 0,
        sent INTEGER NOT NULL DEFAULT 0,
        failed INTEGER NOT NULL DEFAULT 0,
        deleted INTEGER NOT NULL DEFAULT 0
    )""")
    _db("""CREATE TABLE IF NOT EXISTS broadcast_deliveries (
        broadcast_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        message_ids TEXT NOT NULL DEFAULT '[]',
        status TEXT NOT NULL,
        error TEXT DEFAULT '',
        PRIMARY KEY (broadcast_id, user_id)
    )""")


_init_db()


def _insert_broadcast(now, draft):
    with sqlite3.connect(DB_PATH, timeout=30) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        cur = conn.execute(
            "INSERT INTO broadcasts(created_at,mode,source_chat,source_ids,buttons,status) VALUES(?,?,?,?,?,'ready')",
            (now, draft["mode"], draft["source_chat"], json.dumps(draft["source_ids"]), json.dumps(draft.get("buttons", []))),
        )
        conn.commit()
        return int(cur.lastrowid)


def _markup(rows):
    if not rows:
        return None
    return InlineKeyboardMarkup([[InlineKeyboardButton(x["text"], url=x["url"])] for x in rows])


def _panel():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📣 New Broadcast", callback_data="bcast:new")],
        [InlineKeyboardButton("🖼 Album / Multi-media", callback_data="bcast:album")],
        [InlineKeyboardButton("🗂 Broadcast History", callback_data="bcast:history")],
        [InlineKeyboardButton("⏹ Cancel Running", callback_data="bcast:cancel")],
        [InlineKeyboardButton("❌ Close", callback_data="bcast:close")],
    ])


def _draft_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔗 Add URL Button", callback_data="bcast:addbtn")],
        [InlineKeyboardButton("🚀 Start Without Button", callback_data="bcast:start")],
        [InlineKeyboardButton("❌ Cancel", callback_data="bcast:home")],
    ])


async def _edit(query, text, markup=None):
    try:
        await query.message.edit_text(text, reply_markup=markup, disable_web_page_preview=True)
    except Exception:
        await query.message.reply_text(text, reply_markup=markup, disable_web_page_preview=True)


async def _show_panel(target):
    text = (
        "<b>📣 Professional Broadcast Panel</b>\n\n"
        "• Single message or Telegram album\n"
        "• Premium emoji/formatting preserved\n"
        "• URL inline buttons\n"
        "• Live progress, cancel and failed retry\n"
        "• History and delete-from-users"
    )
    if hasattr(target, "message"):
        await _edit(target, text, _panel())
    else:
        await target.reply_text(text, reply_markup=_panel())


@Bot.on_message(filters.command(["broadcastpanel", "bcastpanel"]) & filters.private & filters.user(ADMINS), group=-110)
async def broadcast_panel_command(client, message):
    STATE.pop(message.from_user.id, None)
    DRAFTS.pop(message.from_user.id, None)
    await _show_panel(message)


def _state_filter(_, __, message):
    return bool(message.from_user and message.from_user.id in STATE)


@Bot.on_message(filters.private & filters.user(ADMINS) & filters.create(_state_filter), group=-109)
async def broadcast_input(client, message):
    uid = message.from_user.id
    state = STATE.get(uid)
    if not state:
        return
    if state == "button":
        lines = [x.strip() for x in (message.text or "").splitlines() if x.strip()]
        rows = []
        try:
            for line in lines:
                label, url = [x.strip() for x in line.split("|", 1)]
                if not (url.startswith("https://") or url.startswith("http://") or url.startswith("tg://")):
                    raise ValueError
                rows.append({"text": label[:64], "url": url})
            if not rows or len(rows) > 8:
                raise ValueError
        except Exception:
            await message.reply_text("❌ Format galat hai. Har line: <code>Button Name | https://link</code> (maximum 8).")
            return
        STATE.pop(uid, None)
        DRAFTS[uid]["buttons"] = rows
        await message.reply_text("✅ Button saved. Broadcast start karein?", reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🚀 Start Broadcast", callback_data="bcast:start")],
            [InlineKeyboardButton("❌ Cancel", callback_data="bcast:home")],
        ]))
        message.stop_propagation()
        return

    mode = state
    if mode == "album" and not message.media_group_id:
        await message.reply_text("❌ Telegram album bhejiye (2 ya zyada grouped photos/videos).")
        return
    STATE.pop(uid, None)
    try:
        if mode == "album":
            group = await client.get_media_group(message.chat.id, message.id)
            ids = sorted({m.id for m in group})
            if len(ids) < 2:
                raise ValueError("Album needs at least 2 media")
        else:
            ids = [message.id]
        DRAFTS[uid] = {"mode": mode, "source_chat": message.chat.id, "source_ids": ids, "buttons": []}
        await message.reply_text(
            f"✅ {'Album' if mode == 'album' else 'Message'} captured ({len(ids)} item).\n"
            "Premium emojis/caption formatting original copy ke saath preserve honge.",
            reply_markup=_draft_keyboard(),
        )
    except Exception as exc:
        STATE[uid] = mode
        await message.reply_text(f"❌ Capture failed: <code>{str(exc)[:180]}</code>")
    message.stop_propagation()


async def _create_broadcast(draft):
    now = datetime.now().isoformat(timespec="seconds")
    return await asyncio.to_thread(_insert_broadcast, now, draft)


async def _load_broadcast(bid):
    rows = await asyncio.to_thread(_db, "SELECT id,mode,source_chat,source_ids,buttons,status,total,sent,failed,deleted,created_at FROM broadcasts WHERE id=?", (bid,), True)
    if not rows:
        return None
    r = rows[0]
    return {"id": r[0], "mode": r[1], "source_chat": r[2], "source_ids": json.loads(r[3]), "buttons": json.loads(r[4]), "status": r[5], "total": r[6], "sent": r[7], "failed": r[8], "deleted": r[9], "created_at": r[10]}


async def _send_one(client, user_id, job):
    markup = _markup(job["buttons"])
    if job["mode"] == "album":
        copied = await client.copy_media_group(user_id, job["source_chat"], job["source_ids"][0])
        ids = [m.id for m in copied]
        if markup:
            companion = await client.send_message(user_id, "🔗 <b>Open Link</b>", reply_markup=markup)
            ids.append(companion.id)
        return ids
    copied = await client.copy_message(user_id, job["source_chat"], job["source_ids"][0], reply_markup=markup)
    return [copied.id]


async def _broadcast_worker(client, bid, progress_message, retry=False):
    job = await _load_broadcast(bid)
    cancel = asyncio.Event()
    RUNNING[bid] = cancel
    if retry:
        rows = await asyncio.to_thread(_db, "SELECT user_id FROM broadcast_deliveries WHERE broadcast_id=? AND status='failed'", (bid,), True)
        users = [int(x[0]) for x in rows]
    else:
        users = list(dict.fromkeys(int(x) for x in await full_userbase()))
        await asyncio.to_thread(_db, "DELETE FROM broadcast_deliveries WHERE broadcast_id=?", (bid,))
    total = len(users)
    sent = failed = blocked = 0
    pending_rows = []
    started = time.monotonic()
    await asyncio.to_thread(_db, "UPDATE broadcasts SET status='running',total=?,sent=0,failed=0,deleted=0 WHERE id=?", (total, bid))
    for index, user_id in enumerate(users, 1):
        if cancel.is_set():
            break
        status, mids, error = "sent", [], ""
        try:
            mids = await _send_one(client, user_id, job)
            sent += 1
        except FloodWait as exc:
            await asyncio.sleep(min(int(exc.value) + 1, 60))
            try:
                mids = await _send_one(client, user_id, job)
                sent += 1
            except Exception as inner:
                status, error = "failed", str(inner)[:300]
                failed += 1
        except (UserIsBlocked, InputUserDeactivated, PeerIdInvalid) as exc:
            status, error = "failed", type(exc).__name__
            failed += 1
            blocked += 1
        except Exception as exc:
            status, error = "failed", str(exc)[:300]
            failed += 1
        pending_rows.append((bid, user_id, json.dumps(mids), status, error))
        if len(pending_rows) >= 50 or index == total:
            await asyncio.to_thread(_db, "INSERT OR REPLACE INTO broadcast_deliveries(broadcast_id,user_id,message_ids,status,error) VALUES(?,?,?,?,?)", pending_rows, False, True)
            pending_rows.clear()
        if index % 20 == 0:
            await asyncio.sleep(1)
        if index == total or index % 100 == 0 or time.monotonic() - started > 5:
            started = time.monotonic()
            pct = (index * 100 / total) if total else 100
            try:
                await progress_message.edit_text(
                    f"<b>📣 Broadcast #{bid}</b>\n\n"
                    f"Progress: <code>{index}/{total}</code> ({pct:.1f}%)\n"
                    f"✅ Sent: <code>{sent}</code>\n❌ Failed: <code>{failed}</code>\n🚫 Blocked/deactivated: <code>{blocked}</code>",
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⏹ Cancel", callback_data=f"bcast:cancel:{bid}")]]),
                )
            except Exception:
                pass
    status = "cancelled" if cancel.is_set() else "completed"
    await asyncio.to_thread(_db, "UPDATE broadcasts SET status=?,sent=?,failed=? WHERE id=?", (status, sent, failed, bid))
    RUNNING.pop(bid, None)
    await progress_message.edit_text(
        f"<b>{'⏹ Cancelled' if status == 'cancelled' else '✅ Broadcast completed'} #{bid}</b>\n\n"
        f"Audience: <code>{total}</code>\n✅ Sent: <code>{sent}</code>\n❌ Failed: <code>{failed}</code>",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🔁 Retry Failed", callback_data=f"bcast:retry:{bid}"), InlineKeyboardButton("🗑 Delete", callback_data=f"bcast:delete:{bid}")],
            [InlineKeyboardButton("⬅️ Panel", callback_data="bcast:home")],
        ]),
    )


async def _delete_worker(client, bid, progress_message):
    rows = await asyncio.to_thread(_db, "SELECT user_id,message_ids FROM broadcast_deliveries WHERE broadcast_id=? AND status='sent'", (bid,), True)
    deleted = failed = 0
    for idx, (uid, raw_ids) in enumerate(rows, 1):
        try:
            ids = json.loads(raw_ids)
            if ids:
                await client.delete_messages(int(uid), ids)
            deleted += 1
        except FloodWait as exc:
            await asyncio.sleep(min(int(exc.value) + 1, 60))
        except Exception:
            failed += 1
        if idx % 25 == 0:
            await asyncio.sleep(1)
        if idx == len(rows) or idx % 100 == 0:
            try:
                await progress_message.edit_text(f"🗑 <b>Deleting #{bid}</b>\nProgress: <code>{idx}/{len(rows)}</code>\n✅ Deleted: {deleted}\n❌ Failed: {failed}")
            except Exception:
                pass
    await asyncio.to_thread(_db, "UPDATE broadcasts SET status='deleted',deleted=? WHERE id=?", (deleted, bid))
    await progress_message.edit_text(f"✅ <b>Broadcast #{bid} delete complete</b>\nDeleted from: <code>{deleted}</code> users\nFailed: <code>{failed}</code>", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ History", callback_data="bcast:history")]]))


async def _history(query):
    rows = await asyncio.to_thread(_db, "SELECT id,created_at,status,total,sent,failed FROM broadcasts ORDER BY id DESC LIMIT 10", (), True)
    text = ["<b>🗂 Broadcast History</b>", ""]
    buttons = []
    for bid, created, status, total, sent, failed in rows:
        text.append(f"#{bid} · {created.replace('T',' ')} · {status}\n✅ {sent}/{total} · ❌ {failed}")
        buttons.append([InlineKeyboardButton(f"📄 #{bid}", callback_data=f"bcast:view:{bid}"), InlineKeyboardButton("🗑", callback_data=f"bcast:delete:{bid}")])
    if not rows:
        text.append("Abhi koi broadcast history nahi hai.")
    buttons.append([InlineKeyboardButton("⬅️ Panel", callback_data="bcast:home")])
    await _edit(query, "\n".join(text), InlineKeyboardMarkup(buttons))


@Bot.on_callback_query(filters.regex(r"^bcast:") & filters.user(ADMINS), group=-110)
async def broadcast_callbacks(client, query):
    data = query.data
    uid = query.from_user.id
    try:
        await query.answer()
    except Exception:
        pass
    if data == "bcast:close":
        STATE.pop(uid, None); DRAFTS.pop(uid, None)
        await query.message.delete(); return
    if data == "bcast:home":
        STATE.pop(uid, None); DRAFTS.pop(uid, None)
        await _show_panel(query); return
    if data in ("bcast:new", "bcast:album"):
        STATE[uid] = "album" if data.endswith("album") else "single"
        DRAFTS.pop(uid, None)
        prompt = "🖼 Ek Telegram album bhejiye." if STATE[uid] == "album" else "📨 Ab jis message/photo/video ko broadcast karna hai, woh bhejiye ya forward kijiye."
        await _edit(query, prompt, InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="bcast:home")]])); return
    if data == "bcast:addbtn":
        if uid not in DRAFTS:
            await _show_panel(query); return
        STATE[uid] = "button"
        await _edit(query, "🔗 Button bhejiye:\n<code>Watch Now | https://example.com</code>\n\nMultiple buttons ke liye har button new line par. Maximum 8.", InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="bcast:home")]])); return
    if data == "bcast:start":
        draft = DRAFTS.pop(uid, None)
        STATE.pop(uid, None)
        if not draft:
            await _show_panel(query); return
        bid = await _create_broadcast(draft)
        await _edit(query, f"⏳ Broadcast #{bid} audience load ho rahi hai…")
        asyncio.create_task(_broadcast_worker(client, bid, query.message)); return
    if data == "bcast:history":
        await _history(query); return
    if data == "bcast:cancel":
        for event in RUNNING.values(): event.set()
        await query.message.reply_text("⏹ Running broadcast cancel signal sent."); return
    parts = data.split(":")
    if len(parts) == 3 and parts[2].isdigit():
        action, bid = parts[1], int(parts[2])
        if action == "cancel":
            if bid in RUNNING: RUNNING[bid].set()
            await query.message.reply_text(f"⏹ Broadcast #{bid} cancel signal sent."); return
        job = await _load_broadcast(bid)
        if not job:
            await query.message.reply_text("❌ Broadcast record nahi mila."); return
        if action == "view":
            await _edit(query, f"<b>Broadcast #{bid}</b>\nCreated: {job['created_at']}\nMode: {job['mode']}\nStatus: {job['status']}\nAudience: {job['total']}\nSent: {job['sent']}\nFailed: {job['failed']}\nDeleted: {job['deleted']}", InlineKeyboardMarkup([
                [InlineKeyboardButton("🔁 Retry Failed", callback_data=f"bcast:retry:{bid}"), InlineKeyboardButton("🗑 Delete", callback_data=f"bcast:delete:{bid}")],
                [InlineKeyboardButton("⬅️ History", callback_data="bcast:history")],
            ])); return
        if action == "retry":
            await _edit(query, f"⏳ Broadcast #{bid} failed users retry ho rahe hain…")
            asyncio.create_task(_broadcast_worker(client, bid, query.message, retry=True)); return
        if action == "delete":
            await _edit(query, f"⚠️ Broadcast #{bid} ko sab recipients ke chat se delete karein?", InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ Yes, Delete", callback_data=f"bcast:confirmdelete:{bid}")],
                [InlineKeyboardButton("⬅️ Cancel", callback_data=f"bcast:view:{bid}")],
            ])); return
        if action == "confirmdelete":
            await _edit(query, f"⏳ Broadcast #{bid} delete start…")
            asyncio.create_task(_delete_worker(client, bid, query.message)); return
