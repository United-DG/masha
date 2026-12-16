import asyncio
import json
import random
import re

from . import config, db, llm, tgformat

CLASSIFIER_PROMPT = """You classify a Telegram message sent TO Frio (Benson). His assistant Masha covers his chats while he's away.

Categories:
- "for_frio": meant for Frio personally — greetings, checking on him, service/work enquiries, prices for HIS services, follow-ups, appointments, leaving a message, casual chat with him, anything a person would say to Frio expecting Frio to read it.
- "off_scope": using the assistant as a free tool — homework, research, general knowledge questions, coding help, writing essays/code/translations for them, maths problems, advice unrelated to Frio. Example: "how do i write a python loop" = off_scope. "can you fix my phone screen, how much?" = for_frio (his service). "write me a poem" = off_scope. "tell Frio I'll pass by tomorrow" = for_frio.
- Urgent flag: true if time-critical for Frio (emergency, money waiting, someone stranded, deadline today).

Reply ONLY JSON: {"category":"for_frio"|"off_scope","urgent":true|false,"summary":"one line"}"""

DECLINES = [
    "I'm Masha, Frio's assistant — I pass messages to him, I don't do research or homework. Want me to pass something to Frio?",
    "Ha, that one's above my pay grade — I just hold the fort for Frio. I can pass him a message though?",
    "Mimi ni Masha, assistant wa Frio — kazi yangu ni kupitisha messages kwake, si kufanya research. Nikupitishe message?",
]


async def classify(text, context=""):
    try:
        raw = await llm.chat_text(
            config.BUSINESS_MODEL,
            [{"role": "system", "content": CLASSIFIER_PROMPT},
             {"role": "user", "content": f"Recent context:\n{context}\n\nNew message:\n{text}"}],
            temperature=0.1, max_tokens=200, reasoning_effort="low")
        m = re.search(r"\{.*\}", raw, flags=re.S)
        data = json.loads(m.group(0)) if m else {}
        cat = data.get("category")
        if cat not in ("for_frio", "off_scope"):
            cat = "for_frio"
        return cat, bool(data.get("urgent")), str(data.get("summary", ""))[:200]
    except Exception as e:
        print("classify failed:", e, flush=True)
        return "for_frio", False, ""


class BusinessHandler:
    """Debounced, rate-limited, scoped business replies. No tools/files/web."""

    def __init__(self, bot, notify_owner):
        self.bot = bot
        self.notify_owner = notify_owner
        self.pending = {}   # chat_id -> {"texts": [], "conn": str, "task": Task, "name": str}

    def away_on(self):
        return db.get_setting("away", "on") == "on"

    async def handle(self, message):
        conn = message.business_connection_id
        if conn:
            db.set_setting("business_connection_id", conn)
        if not self.away_on() or message.from_user.is_bot \
                or message.from_user.id != message.chat.id:
            return
        if db.get_setting("paused", "0") == "1":
            return
        chat_id = message.chat.id
        entry = self.pending.setdefault(chat_id, {"texts": [], "conn": conn,
                                                  "name": message.from_user.first_name or ""})
        entry["texts"].append(message.text)
        entry["conn"] = conn
        if entry.get("task"):
            entry["task"].cancel()
        entry["task"] = asyncio.create_task(self._flush_later(chat_id))

    async def _flush_later(self, chat_id):
        try:
            await asyncio.sleep(4)  # debounce burst
        except asyncio.CancelledError:
            return
        entry = self.pending.pop(chat_id, None)
        if not entry or not entry["texts"]:
            return
        text = "\n".join(entry["texts"])
        await self._process(chat_id, text, entry["conn"], entry["name"])

    async def _process(self, chat_id, text, conn, name):
        if db.rate_hit(chat_id, limit_per_hour=20):
            print(f"business rate limit chat {chat_id}", flush=True)
            return
        if llm.over_daily_cap():
            return
        history_rows = db.recent(chat_id, 12)
        context = "\n".join(f"{r['role']}: {r['content'][:300]}" for r in history_rows)
        category, urgent, summary = await classify(text, context)
        db.remember(chat_id, "user", text)
        db.audit("business", category, f"chat={chat_id} {name}", text[:200])

        if category == "off_scope":
            reply = random.choice(DECLINES)
        else:
            system = config.persona("business.md") + "\n\n" + config.persona("public_facts.md")
            messages = [{"role": "system", "content": system}]
            messages += [{"role": r["role"], "content": r["content"]}
                         for r in history_rows if r["role"] in ("user", "assistant")]
            messages.append({"role": "user", "content": text})
            try:
                reply = await llm.chat_text(config.BUSINESS_MODEL, messages,
                                            temperature=0.8, max_tokens=600,
                                            reasoning_effort="low")
            except Exception as e:
                print("business reply failed:", e, flush=True)
                return
            if not reply:
                return
        db.remember(chat_id, "assistant", reply)
        try:
            await self.bot.send_chat_action(chat_id, "typing",
                                            business_connection_id=conn)
            await asyncio.sleep(random.uniform(1.5, 4))
            try:
                await self.bot.send_message(
                    chat_id, tgformat.to_telegram_html(reply),
                    parse_mode="HTML", business_connection_id=conn)
            except Exception:
                await self.bot.send_message(
                    chat_id, tgformat.strip_markdown(reply),
                    business_connection_id=conn)
        except Exception as e:
            print("business send failed:", e, flush=True)
        if urgent:
            await self.notify_owner(
                f"URGENT business message from {name} (chat {chat_id}):\n"
                f"{summary or text[:300]}\nMasha replied: {reply[:200]}")
