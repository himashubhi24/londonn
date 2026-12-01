import asyncio
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from config import ADMINS
from database.database import database

IST = ZoneInfo("Asia/Kolkata")
events = database["daily_bot_stats"]


def _period_key(now=None):
    now = now or datetime.now(IST)
    boundary = now.replace(hour=12, minute=0, second=0, microsecond=0)
    if now < boundary:
        boundary -= timedelta(days=1)
    return boundary.strftime("%Y-%m-%d")


async def record_event(kind, user_id):
    if not user_id:
        return
    key = _period_key()
    await events.update_one(
        {"_id": f"{key}:{kind}:{int(user_id)}"},
        {"$setOnInsert": {"period": key, "kind": kind, "user_id": int(user_id), "created_at": datetime.now(IST)}},
        upsert=True,
    )


async def _send_previous_report(client):
    now = datetime.now(IST)
    current_start = now.replace(hour=12, minute=0, second=0, microsecond=0)
    previous_start = current_start - timedelta(days=1)
    key = previous_start.strftime("%Y-%m-%d")
    counts = {}
    for kind in ("file_received", "new_user", "blocked", "fsub_join"):
        counts[kind] = await events.count_documents({"period": key, "kind": kind})
    text = (
        "📊 <b>Daily Bot Report</b>\n\n"
        f"📅 Date: <b>{key}</b>\n"
        f"🕛 Period: {previous_start:%d %b %Y, 12:00 PM} – {current_start:%d %b %Y, 12:00 PM} IST\n\n"
        f"📥 Unique file receivers: <b>{counts['file_received']}</b>\n"
        f"👤 New users: <b>{counts['new_user']}</b>\n"
        f"🚫 Users detected blocking bot: <b>{counts['blocked']}</b>\n"
        f"✅ FSub channel joins: <b>{counts['fsub_join']}</b>"
    )
    for admin in set(ADMINS):
        try:
            await client.send_message(admin, text)
        except Exception:
            pass


async def daily_report_loop(client):
    while True:
        now = datetime.now(IST)
        next_run = now.replace(hour=12, minute=0, second=0, microsecond=0)
        if next_run <= now:
            next_run += timedelta(days=1)
        await asyncio.sleep((next_run - now).total_seconds())
        await _send_previous_report(client)

