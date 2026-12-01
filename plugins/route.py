# (c) CodeXBotz

import hmac
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from aiohttp import web

from monetag_delivery import deliver_payload
from monetag_gate import consume_gate, get_verified_gate, is_verified, mark_verified

routes = web.RouteTableDef()
POSTBACK_LOG = Path(__file__).resolve().parent.parent / "monetag_postbacks.jsonl"


@routes.get("/", allow_head=True)
async def root_route_handler(request):
    return web.json_response({"status": "ok", "service": "londonn"})


@routes.get("/london/monetag", allow_head=True)
async def monetag_page(request):
    html = """<!doctype html><html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>London - Continue</title><script src="https://telegram.org/js/telegram-web-app.js"></script>
<script src="https://libtl.com/sdk.js" data-zone="12392702" data-sdk="show_12392702"></script>
<style>:root{color-scheme:dark}*{box-sizing:border-box}body{margin:0;min-height:100vh;display:grid;place-items:center;padding:24px;font-family:system-ui,-apple-system,Segoe UI,sans-serif;background:#090b12;color:#fff}main{width:min(430px,100%);padding:28px 22px;border:1px solid #262b3a;border-radius:22px;background:#111520;text-align:center;box-shadow:0 20px 60px #0008}h1{margin:0 0 10px;font-size:25px}p{color:#b9c0d0;line-height:1.5}button{width:100%;border:0;border-radius:14px;padding:15px 18px;margin-top:14px;background:#6c5ce7;color:white;font-size:17px;font-weight:700;cursor:pointer}button:disabled{opacity:.55;cursor:wait}#status{min-height:24px;margin-top:14px;font-size:14px}</style>
</head><body><main><h1>🔓 Unlock your file</h1><p>Watch one short sponsored ad to continue.</p>
<button id="showAd">▶️ Watch Ad &amp; Continue</button><div id="status"></div></main><script>
const tg=window.Telegram?.WebApp;tg?.ready();tg?.expand();const params=new URLSearchParams(location.search),token=params.get('token')||'';const btn=document.getElementById('showAd'),status=document.getElementById('status');
btn.addEventListener('click',async()=>{btn.disabled=true;status.textContent='Loading ad…';try{if(typeof window.show_12392702!=='function')throw new Error('Ad is still loading. Please retry.');if(!token)throw new Error('Invalid unlock link. Please reopen it from the bot.');await window.show_12392702({ymid:token,requestVar:'london_unlock'});const done=await fetch('/london/monetag/complete?token='+encodeURIComponent(token),{method:'POST'});if(!done.ok)throw new Error('Could not confirm the ad. Please retry.');status.textContent='✅ File released in the bot.';tg?.HapticFeedback?.notificationOccurred('success');setTimeout(()=>tg?.close(),700)}catch(error){status.textContent='⚠️ '+(error?.message||'Ad unavailable. Please retry.');btn.disabled=false}});
</script></body></html>"""
    return web.Response(text=html, content_type="text/html", headers={"Cache-Control": "no-store"})


@routes.get("/london/monetag/postback")
async def monetag_postback(request):
    expected_secret = os.environ.get("MONETAG_POSTBACK_SECRET", "")
    supplied_secret = request.query.get("secret", "")
    if not expected_secret or not hmac.compare_digest(supplied_secret, expected_secret):
        raise web.HTTPForbidden(text="Invalid postback secret")
    data = {"received_at": datetime.now(timezone.utc).isoformat(), **dict(request.query)}
    data["secret"] = "[redacted]"
    with POSTBACK_LOG.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n")
    token = request.query.get("ymid", "")
    reward = request.query.get("value") or request.query.get("reward_event_type")
    verified = bool(token and reward == "valued" and mark_verified(token))
    return web.json_response({"ok": True, "verified": verified})


@routes.post("/london/monetag/complete")
async def monetag_complete(request):
    token = request.query.get("token", "")
    if not token or not mark_verified(token):
        raise web.HTTPBadRequest(text="Invalid or expired token")
    gate = get_verified_gate(token)
    client = request.app.get("bot_client")
    if not gate or client is None:
        raise web.HTTPBadRequest(text="Invalid, expired, or already used token")
    try:
        delivered = await deliver_payload(client, int(gate["user_id"]), gate["payload"])
    except Exception as error:
        request.app["logger"].exception("Monetag delivery failed: %s", error)
        raise web.HTTPInternalServerError(text="File delivery failed")
    if delivered < 1:
        raise web.HTTPNotFound(text="File not found")
    consume_gate(token, int(gate["user_id"]))
    return web.json_response({"ok": True, "delivered": delivered})


@routes.get("/london/monetag/status")
async def monetag_status(request):
    return web.json_response({"verified": is_verified(request.query.get("token", ""))})
