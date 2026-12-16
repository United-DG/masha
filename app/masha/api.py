"""HTTP API for Nikita (Benson's sandbox agent). Tailscale/localhost only,
bearer-token auth. Amber still needs Benson's Telegram tap; red still denied.
No endpoint speaks into business chats as Benson."""
import hmac
import time
import zlib

from aiohttp import web

from . import agent, config, db, scheduler, stories, tools

START = time.time()
_hits = []  # timestamps for rate limiting


def session_chat_id(session: str) -> int:
    if session == "owner":
        return config.OWNER_ID
    return -1_000_000 - (zlib.crc32(session.encode()) % 1_000_000)


@web.middleware
async def auth_mw(request, handler):
    if request.path == "/api/health":
        return await handler(request)
    token = config.API_TOKEN
    supplied = request.headers.get("Authorization", "")
    if supplied.startswith("Bearer "):
        supplied = supplied[7:]
    if not token or not hmac.compare_digest(supplied, token):
        return web.json_response({"error": "unauthorized"}, status=401)
    now = time.time()
    _hits[:] = [t for t in _hits if now - t < 60]
    if len(_hits) >= 30:
        return web.json_response({"error": "rate limited"}, status=429)
    _hits.append(now)
    if request.content_length and request.content_length > 65536:
        return web.json_response({"error": "body too large"}, status=413)
    return await handler(request)


async def health(request):
    return web.json_response({"ok": True})


async def status(request):
    rows = scheduler.list_jobs()
    return web.json_response({
        "ok": True, "model": config.OWNER_MODEL,
        "business_model": config.BUSINESS_MODEL,
        "uptime_s": int(time.time() - START),
        "jobs_enabled": sum(1 for r in rows if r["enabled"]),
        "images_left": len(stories.list_images()),
        "away": db.get_setting("away", "on"),
        "paused": db.get_setting("paused", "0") == "1",
        "tokens_today": db.usage_today(),
    })


async def chat(request):
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"error": "bad json"}, status=400)
    message = (data.get("message") or "").strip()
    if not message or len(message) > 8000:
        return web.json_response({"error": "message required (max 8000)"}, status=400)
    session = str(data.get("session") or "nikita")[:64]
    if db.get_setting("paused", "0") == "1":
        return web.json_response({"reply": "Paused by Benson.", "actions": []})
    actions = []
    reply = await agent.run_owner(
        message, remember=True, principal="nikita",
        chat_id=session_chat_id(session), collect_actions=actions)
    db.audit("api", "chat", f"session={session}", message[:200])
    return web.json_response({"reply": reply, "actions": actions,
                              "session": session})


async def history(request):
    session = request.query.get("session", "nikita")[:64]
    limit = max(1, min(int(request.query.get("limit", 20)), 100))
    rows = db.recent(session_chat_id(session), limit)
    return web.json_response({"session": session, "messages": [
        {"role": r["role"], "content": r["content"]} for r in rows]})


async def notify(request):
    try:
        data = await request.json()
    except Exception:
        return web.json_response({"error": "bad json"}, status=400)
    text = (data.get("text") or "").strip()
    if not text or len(text) > 3500:
        return web.json_response({"error": "text required (max 3500)"}, status=400)
    await tools.Ctx.send_owner(f"[via Nikita API]\n{text}")
    db.audit("api", "notify", "", text[:200])
    return web.json_response({"ok": True})


async def business_recent(request):
    limit = max(1, min(int(request.query.get("limit", 20)), 100))
    rows = db.query(
        "SELECT chat_id,role,content,ts FROM messages "
        "WHERE chat_id>0 AND chat_id!=? ORDER BY id DESC LIMIT ?",
        (config.OWNER_ID, limit))
    chats = {}
    for r in rows:
        chats.setdefault(r["chat_id"], []).append(
            {"role": r["role"], "content": r["content"][:500], "ts": r["ts"]})
    escalations = db.query(
        "SELECT ts,action,detail FROM audit WHERE actor='business' "
        "ORDER BY id DESC LIMIT 20")
    return web.json_response({
        "chats": [{"chat_id": cid, "messages": list(reversed(msgs))}
                  for cid, msgs in chats.items()],
        "recent_classifications": [
            {"ts": r["ts"], "category": r["action"], "detail": r["detail"]}
            for r in escalations]})


def build_app():
    app = web.Application(middlewares=[auth_mw], client_max_size=65536)
    app.router.add_get("/api/health", health)
    app.router.add_get("/api/status", status)
    app.router.add_post("/api/chat", chat)
    app.router.add_get("/api/history", history)
    app.router.add_post("/api/notify", notify)
    app.router.add_get("/api/business/recent", business_recent)
    return app


async def start():
    if not config.API_TOKEN:
        print("API disabled: no MASHA_API_TOKEN", flush=True)
        return None
    runner = web.AppRunner(build_app())
    await runner.setup()
    bound = []
    for host in (config.API_BIND, "127.0.0.1"):
        try:
            site = web.TCPSite(runner, host, config.API_PORT)
            await site.start()
            bound.append(f"{host}:{config.API_PORT}")
        except OSError as e:
            print(f"API bind {host} failed: {e}", flush=True)
    print(f"API listening on {bound}", flush=True)
    return runner
