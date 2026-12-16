import asyncio
import json
import os
from datetime import datetime, timedelta, timezone

from aiogram import Bot, Dispatcher, F
from aiogram.filters import BaseFilter, Command, CommandObject
from aiogram.types import (BusinessConnection, CallbackQuery,
                           InlineKeyboardButton, InlineKeyboardMarkup, Message,
                           Update)

from . import agent, api, business, config, db, knowledge, policy, scheduler, stories, tgformat, tools

bot = None
dp = Dispatcher()
biz = None
_running_jobs = set()


async def tg_send(chat_id, text, **kw):
    """Send with Telegram HTML formatting; plain-text fallback on parse error."""
    for i in range(0, max(len(text), 1), 3500):
        chunk = text[i:i + 3500]
        try:
            await bot.send_message(chat_id, tgformat.to_telegram_html(chunk),
                                   parse_mode="HTML", **kw)
        except Exception:
            await bot.send_message(chat_id, tgformat.strip_markdown(chunk), **kw)


async def tg_answer(message, text, **kw):
    for i in range(0, max(len(text), 1), 3500):
        chunk = text[i:i + 3500]
        try:
            await message.answer(tgformat.to_telegram_html(chunk),
                                 parse_mode="HTML", **kw)
        except Exception:
            await message.answer(tgformat.strip_markdown(chunk), **kw)


async def notify(text):
    try:
        await tg_send(config.OWNER_ID, text)
    except Exception as e:
        print("notify failed:", e, flush=True)


async def send_approval(aid, description):
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Approve", callback_data=f"appr:{aid}"),
        InlineKeyboardButton(text="Reject", callback_data=f"rej:{aid}"),
    ]])
    await tg_send(config.OWNER_ID,
                  f"Approval needed #{aid}:\n{description[:3500]}",
                  reply_markup=kb)


class OwnerFilter(BaseFilter):
    async def __call__(self, message: Message) -> bool:
        return bool(message.from_user) and message.from_user.id == config.OWNER_ID


def owner_only(message):
    return message.from_user and message.from_user.id == config.OWNER_ID


# ---------- middleware: capture business connection ----------
@dp.update.outer_middleware()
async def capture_connection(handler, event: Update, data):
    conn_id = None
    if event.business_connection is not None and event.business_connection.is_enabled:
        conn_id = event.business_connection.id
    else:
        for m in (event.business_message, event.edited_business_message):
            if m is not None and m.business_connection_id:
                conn_id = m.business_connection_id
        if event.deleted_business_messages is not None:
            conn_id = event.deleted_business_messages.business_connection_id
    if conn_id and conn_id != db.get_setting("business_connection_id"):
        db.set_setting("business_connection_id", conn_id)
    return await handler(event, data)


# ---------- owner commands ----------
@dp.message(Command("start", "help"), OwnerFilter())
async def cmd_help(message: Message):
    await tg_answer(message, 
        "Masha v2 (Azure). Just talk to me — I have tools, web search, files, "
        "shell (policy-tiered) and scheduled jobs.\n\n"
        "/status /jobs /audit /pause /resume\n"
        "/away on|off — business auto-reply\n"
        "/story, /story auto on|off, /story status\n"
        "Send a photo to post it as a story.\n"
        "Examples: 'check the vps', 'remind me Friday 9am to call X', "
        "'every Sunday 8am check disk and report', 'search the web for ...'")


@dp.message(Command("status"), OwnerFilter())
async def cmd_status(message: Message):
    rows = scheduler.list_jobs()
    nxt = min([r["next_run"] for r in rows if r["enabled"] and r["next_run"]],
              default="none")
    await tg_answer(message, 
        f"{tools._vps_status()}\n"
        f"away={db.get_setting('away','on')} paused={db.get_setting('paused','0')} "
        f"auto_stories={db.get_setting('auto_stories','on')}\n"
        f"images left {len(stories.list_images())} next job {nxt}")


@dp.message(Command("pause"), OwnerFilter())
async def cmd_pause(message: Message):
    db.set_setting("paused", "1")
    await tg_answer(message, "Paused: business replies, agent and jobs are off. /resume to restart.")


@dp.message(Command("resume"), OwnerFilter())
async def cmd_resume(message: Message):
    db.set_setting("paused", "0")
    await tg_answer(message, "Resumed.")


@dp.message(Command("away"), OwnerFilter())
async def cmd_away(message: Message, command: CommandObject):
    arg = (command.args or "").strip().lower()
    if arg in ("on", "off"):
        db.set_setting("away", arg)
    await tg_answer(message, f"Chat auto-reply: {db.get_setting('away','on').upper()}")


@dp.message(Command("audit"), OwnerFilter())
async def cmd_audit(message: Message):
    rows = db.recent_audit(12)
    if not rows:
        await tg_answer(message, "audit log empty")
        return
    await tg_answer(message, "\n".join(
        f"{r['ts']} {r['actor']}/{r['action']}: {(r['detail'] or '')[:90]}"
        for r in rows)[:4000])


@dp.message(Command("jobs"), OwnerFilter())
async def cmd_jobs(message: Message):
    rows = scheduler.list_jobs()
    if not rows:
        await tg_answer(message, "no jobs")
        return
    for r in rows:
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(
                text="Pause" if r["enabled"] else "Resume",
                callback_data=f"jobtoggle:{r['id']}"),
            InlineKeyboardButton(text="Delete", callback_data=f"jobdel:{r['id']}"),
        ]])
        await tg_answer(message, 
            f"#{r['id']} {r['name']} [{r['type']}] "
            f"{'on' if r['enabled'] else 'OFF'}\nnext {r['next_run']} (EAT)",
            reply_markup=kb)


@dp.message(Command("story"), OwnerFilter())
async def cmd_story(message: Message, command: CommandObject):
    args = (command.args or "").strip().lower().split()
    if not args:
        await tg_answer(message, "Posting a story now...")
        await stories.run_from_folder("manual")
    elif args[0] == "auto" and len(args) > 1 and args[1] in ("on", "off"):
        db.set_setting("auto_stories", args[1])
        await tg_answer(message, f"Auto stories: {args[1].upper()}")
    elif args[0] == "status":
        rows = [r for r in scheduler.list_jobs() if r["type"] == "story"]
        nxt = min([r["next_run"] for r in rows if r["next_run"]], default="none")
        await tg_answer(message, 
            f"Auto stories: {db.get_setting('auto_stories','on').upper()}\n"
            f"Next: {nxt} (EAT)\nImages left: {len(stories.list_images())}\n"
            f"Business connection: {'saved' if stories.current_connection_id() else 'MISSING'}")
    else:
        await tg_answer(message, "/story — post now\n/story auto on|off\n/story status")


@dp.message(F.photo, OwnerFilter())
async def manual_photo(message: Message):
    async with stories.story_lock:
        try:
            buf = await bot.download(message.photo[-1])
            raw = buf.read()
            caption = message.caption or await stories.caption_for(raw)
            await stories.post_story(raw, caption)
            await tg_answer(message, f"Story posted.\nCaption: {caption}")
        except Exception as e:
            await tg_answer(message, f"Story failed: {e}")


# ---------- approvals + job buttons ----------
@dp.callback_query(F.data.startswith(("appr:", "rej:", "jobtoggle:", "jobdel:")))
async def on_callback(cb: CallbackQuery):
    if cb.from_user.id != config.OWNER_ID:
        await cb.answer("not for you", show_alert=True)
        return
    action, _, ident = cb.data.partition(":")
    ident = int(ident)
    if action == "jobtoggle":
        job = scheduler.get_job(ident)
        if job:
            scheduler.set_enabled(ident, not job["enabled"])
            await cb.answer(f"job #{ident} {'paused' if job['enabled'] else 'resumed'}")
        return
    if action == "jobdel":
        scheduler.delete_job(ident)
        await cb.answer(f"job #{ident} deleted")
        return
    row = db.get_approval(ident)
    if not row or row["status"] != "pending":
        await cb.answer("already handled/expired", show_alert=True)
        return
    expires = datetime.fromisoformat(row["expires_at"])
    if datetime.now(timezone.utc) > expires:
        db.set_approval_status(ident, "expired")
        await cb.answer("expired", show_alert=True)
        return
    if action == "rej":
        db.set_approval_status(ident, "rejected")
        db.audit("owner", "approval_rejected", row["description"], f"id={ident}")
        await cb.answer("rejected")
        await notify(f"Rejected #{ident}: {row['description'][:300]}")
        return
    db.set_approval_status(ident, "approved")
    db.audit("owner", "approval_approved", row["description"], f"id={ident}")
    await cb.answer("approved, executing")
    payload = json.loads(row["payload"])
    if row["kind"] == "create_job":
        jid = scheduler.create_job(payload["name"], payload["type"],
                                   payload["payload"], payload["schedule"],
                                   payload.get("missed_policy", "skip"))
        job = scheduler.get_job(jid)
        await notify(f"Job #{jid} created: {payload['name']}, next {job['next_run']} (EAT)")
    elif row["kind"] == "tool":
        result = await tools.execute(payload["tool"], payload["args"],
                                     preapproved=True)
        await notify(f"Approved #{ident} result:\n{result[:3500]}")


# ---------- business ----------
@dp.business_connection()
async def on_connection(conn: BusinessConnection):
    if conn.is_enabled:
        db.set_setting("business_connection_id", conn.id)
        if conn.rights is not None and not getattr(conn.rights, "can_manage_stories", True):
            await notify("Bot connected, but 'Manage Stories' permission is off.")


@dp.business_message(F.text)
async def on_business_message(message: Message):
    await biz.handle(message)


# ---------- owner chat + strangers ----------
@dp.message(F.text)
async def on_message(message: Message):
    if not owner_only(message):
        if db.rate_hit(message.chat.id, limit_per_hour=5):
            return
        await tg_answer(message, "I'm Masha, Frio's assistant. I only work for him — "
                             "message @FrioNode directly.")
        return
    if db.get_setting("paused", "0") == "1":
        await tg_answer(message, "Paused. /resume to wake me.")
        return
    await bot.send_chat_action(message.chat.id, "typing")
    try:
        reply = await agent.run_owner(message.text)
    except Exception as e:
        print("agent failed:", e, flush=True)
        reply = f"Something broke on my side: {type(e).__name__}: {e}"
    await tg_answer(message, reply)


# ---------- scheduler engine ----------
async def execute_job(job):
    payload = json.loads(job["payload"])
    type_ = job["type"]
    if type_ == "reminder":
        await notify(f"Reminder: {payload.get('text','')}")
        return "sent"
    if type_ == "story":
        if db.get_setting("auto_stories", "on") != "on":
            return "auto stories off, skipped"
        ok = await stories.run_from_folder(f"scheduled {job['name']}")
        if not ok:
            raise RuntimeError("story failed")
        return "posted"
    if type_ == "command":
        tier, reason = policy.classify(payload["command"])
        if tier == policy.RED:
            raise RuntimeError(f"red line at runtime: {reason}")
        result = await tools.run_shell(payload["command"],
                                       payload.get("timeout", 120))
        await notify(f"Job '{job['name']}' done:\n{result[:3000]}")
        return result[:300]
    if type_ == "agent":
        reply = await agent.run_owner(payload.get("prompt", ""),
                                      unattended=True, remember=False)
        await notify(f"Job '{job['name']}':\n{reply[:3500]}")
        return reply[:300]
    raise RuntimeError(f"unknown job type {type_}")


async def scheduler_loop():
    while True:
        try:
            if db.get_setting("paused", "0") != "1":
                for job in scheduler.due_jobs():
                    if job["id"] in _running_jobs:
                        continue
                    scheduled_for = job["next_run"]
                    nxt_dt = datetime.fromisoformat(scheduled_for)
                    late = (scheduler.now() - nxt_dt).total_seconds()
                    if late > 600 and job["missed_policy"] == "skip":
                        scheduler.advance(job)
                        db.audit("scheduler", "missed_skip", job["name"],
                                 scheduled_for)
                        continue
                    run_id = scheduler.claim_run(job["id"], scheduled_for)
                    scheduler.advance(job)
                    if run_id is None:
                        continue  # already claimed — never double-fire
                    _running_jobs.add(job["id"])
                    asyncio.create_task(_run_job(job, run_id))
        except Exception as e:
            print("scheduler loop error:", e, flush=True)
        await asyncio.sleep(20)


async def _run_job(job, run_id):
    try:
        detail = await execute_job(job)
        scheduler.finish_run(run_id, "ok", detail)
        db.audit("scheduler", "job_ok", job["name"], str(detail)[:200])
    except Exception as e:
        scheduler.finish_run(run_id, "failed", str(e))
        db.audit("scheduler", "job_failed", job["name"], str(e)[:200])
        await notify(f"Job '{job['name']}' failed: {e}")
    finally:
        _running_jobs.discard(job["id"])


async def main():
    global bot, biz
    config.load_env()
    os.makedirs(config.DATA_DIR, exist_ok=True)
    os.makedirs(config.POSTED_DIR, exist_ok=True)
    db.conn()
    scheduler.seed_story_jobs()
    n = knowledge.reindex()
    print(f"knowledge indexed {n} files", flush=True)
    bot = Bot(config.BOT_TOKEN)
    biz = business.BusinessHandler(bot, notify)
    stories.bind(bot, notify)
    tools.Ctx.send_owner = notify
    tools.Ctx.send_approval = send_approval
    tools.Ctx.post_story_now = stories.run_from_folder
    me = await bot.me()
    print(f"Bot @{me.username} business={getattr(me,'can_connect_to_business',None)}",
          flush=True)
    await stories.resolve_connection_id()
    rows = scheduler.list_jobs()
    nxt = min([r["next_run"] for r in rows if r["enabled"] and r["next_run"]],
              default="none")
    await notify(f"Masha v2 online (Azure).\n"
                 f"Business auto-reply: {db.get_setting('away','on').upper()} (scoped)\n"
                 f"Auto stories: {db.get_setting('auto_stories','on').upper()}, "
                 f"images left {len(stories.list_images())}, next job {nxt} EAT\n"
                 f"Talk to me here, or /help.")
    asyncio.create_task(scheduler_loop())
    await api.start()
    await dp.start_polling(bot, allowed_updates=[
        "message", "callback_query", "business_connection", "business_message",
        "edited_business_message", "deleted_business_messages"])


if __name__ == "__main__":
    asyncio.run(main())
