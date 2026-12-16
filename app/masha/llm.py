import asyncio
import json
import re

import httpx

from . import config, db

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"


async def chat(model, messages, tools=None, temperature=0.6, max_tokens=1500,
               reasoning_effort=None):
    """Returns the assistant message dict. Tracks token usage."""
    payload = {"model": model, "messages": messages, "stream": False,
               "temperature": temperature, "max_tokens": max_tokens}
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    if reasoning_effort:
        payload["reasoning_effort"] = reasoning_effort
    delay = 3
    last = None
    for attempt in range(5):
        try:
            async with httpx.AsyncClient(timeout=120) as http:
                r = await http.post(GROQ_URL,
                                    headers={"Authorization": f"Bearer {config.GROQ_KEY}"},
                                    json=payload)
            if r.status_code in (429, 500, 502, 503, 504) and attempt < 4:
                wait = min(float(r.headers.get("retry-after", delay)), 30)
                await asyncio.sleep(wait)
                delay *= 2
                continue
            if r.status_code >= 400:
                raise RuntimeError(
                    f"groq {r.status_code}: {r.text[:500]}")
            data = r.json()
            usage = data.get("usage") or {}
            db.add_usage(usage.get("total_tokens", 0))
            msg = data["choices"][0]["message"]
            if msg.get("content"):
                msg["content"] = re.sub(r"<think>.*?</think>", "", msg["content"],
                                        flags=re.S).strip()
            return msg
        except (httpx.TimeoutException, httpx.TransportError) as e:
            last = e
            if attempt == 4:
                raise
            await asyncio.sleep(delay)
            delay *= 2
    raise last or RuntimeError("groq failed")


async def chat_text(model, messages, **kw):
    msg = await chat(model, messages, **kw)
    return (msg.get("content") or "").strip()


def parse_tool_args(raw):
    try:
        args = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}
    if not isinstance(args, dict):
        return {}
    args.pop("", None)  # gpt-oss sometimes emits {"": {...}} or {"":{}}
    return args


def over_daily_cap():
    return db.usage_today() >= config.DAILY_TOKEN_CAP
