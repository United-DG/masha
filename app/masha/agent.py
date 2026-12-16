import json
from datetime import datetime

from . import config, db, llm, tools

MAX_STEPS = 8


def _system_prompt(unattended=False, principal='owner'):
    now = datetime.now(config.TZ).strftime("%A %Y-%m-%d %H:%M EAT")
    facts = db.facts(config.OWNER_ID)
    summary = db.get_summary(config.OWNER_ID)
    parts = [config.persona("owner.md"), f"\nCurrent time: {now}."]
    if facts:
        parts.append("Facts Benson taught you:\n" + "\n".join(f"- {f}" for f in facts))
    if summary:
        parts.append("Summary of earlier conversation:\n" + summary["summary"])
    if principal == "nikita":
        parts.append("You are talking to Nikita, Benson's other AI agent (a colleague), "
                     "via your API — not to Benson himself. Same tools and policy tiers; "
                     "amber actions still need Benson's Telegram tap. Be direct and "
                     "technical; share status and evidence freely with her.")
    if unattended:
        parts.append("You are running unattended from a scheduled job. Amber actions "
                     "will queue for Benson's approval — never try to work around that. "
                     "Report results concisely.")
    return "\n\n".join(p for p in parts if p)


async def maybe_summarize(chat_id):
    summary = db.get_summary(chat_id)
    upto = summary["upto_id"] if summary else 0
    rows = db.messages_since(chat_id, upto, limit=300)
    if len(rows) < 60:
        return
    old = rows[:-16]
    if not old:
        return
    transcript = "\n".join(f"{r['role']}: {r['content'][:500]}" for r in old)
    prev = summary["summary"] if summary else ""
    try:
        text = await llm.chat_text(
            config.BUSINESS_MODEL,
            [{"role": "system", "content": "Summarize this conversation for future "
              "context. Keep names, decisions, preferences, open tasks. Max 250 words."},
             {"role": "user", "content": f"Previous summary:\n{prev}\n\nNew messages:\n{transcript}"}],
            temperature=0.3, max_tokens=600)
        if text:
            db.set_summary(chat_id, text, old[-1]["id"])
    except Exception as e:
        print("summarize failed:", e, flush=True)


async def run_owner(text, unattended=False, remember=True, principal='owner', chat_id=None, collect_actions=None):
    """Owner agent loop. Returns reply text."""
    if llm.over_daily_cap():
        return "Daily token cap reached — pausing model calls until tomorrow (EAT)."
    chat_id = chat_id if chat_id is not None else config.OWNER_ID
    if remember:
        db.remember(chat_id, "user", text)
    await maybe_summarize(chat_id)
    history = [{"role": r["role"], "content": r["content"]}
               for r in db.recent(chat_id, 16)
               if r["role"] in ("user", "assistant")]
    if not remember or not history or history[-1]["content"] != text:
        history.append({"role": "user", "content": text})
    messages = [{"role": "system", "content": _system_prompt(unattended, principal)}] + history

    reply = ""
    for step in range(MAX_STEPS):
        msg = await llm.chat(config.OWNER_MODEL, messages, tools=tools.TOOL_DEFS,
                             temperature=0.5, max_tokens=2000,
                             reasoning_effort="low")
        tool_calls = msg.get("tool_calls") or []
        if not tool_calls:
            reply = (msg.get("content") or "").strip()
            break
        messages.append({"role": "assistant", "content": msg.get("content") or "",
                         "tool_calls": tool_calls})
        for tc in tool_calls:
            fn = tc["function"]["name"]
            args = llm.parse_tool_args(tc["function"].get("arguments"))
            result = await tools.execute(fn, args)
            if collect_actions is not None:
                collect_actions.append({"tool": fn, "args": args,
                                        "result": result[:500]})
            db.audit("api" if principal == "nikita" else "agent", fn,
                     json.dumps(args)[:500], result[:300])
            messages.append({"role": "tool", "tool_call_id": tc["id"],
                             "content": result[:9000]})
    else:
        reply = "I hit my tool-step limit on that one — here's where I got to; ask me to continue if needed."
    if remember and reply:
        db.remember(chat_id, "assistant", reply)
    return reply or "(no reply)"
