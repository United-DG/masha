import asyncio
import json
import re

import httpx

from . import config, db

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

# Free-tier limits are PER MODEL (~100 req/day each on this org), so a 429
# on one model falls through to the next instead of dying.
FALLBACKS = {
    "openai/gpt-oss-120b": ["qwen/qwen3.8-27b", "openai/gpt-oss-20b"],
    "openai/gpt-oss-20b": ["qwen/qwen3.8-27b"],
    "qwen/qwen3.8-27b": ["openai/gpt-oss-20b"],
}


async def chat(model, messages, tools=None, temperature=0.6, max_tokens=1500,
               reasoning_effort=None):
    """Returns the assistant message dict. Tracks token usage.
    On a daily-cap 429, falls through FALLBACKS (limits are per model)."""
    payload = {"model": model, "messages": messages, "stream": False,
               "temperature": temperature, "max_tokens": max_tokens}
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    if reasoning_effort:
        payload["reasoning_effort"] = reasoning_effort
    last_err = None
    for model_try in [model] + FALLBACKS.get(model, []):
        payload["model"] = model_try
        delay = 3
        for attempt in range(5):
            try:
                async with httpx.AsyncClient(timeout=120) as http:
                    r = await http.post(
                        GROQ_URL,
                        headers={"Authorization": f"Bearer {config.GROQ_KEY}"},
                        json=payload)
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last_err = e
                if attempt == 4:
                    break
                await asyncio.sleep(delay)
                delay *= 2
                continue
            if r.status_code == 429:
                retry_after = float(r.headers.get("retry-after", 0) or 0)
                if retry_after > 60 or "per day" in r.text:
                    print(f"groq daily cap on {model_try}, falling back",
                          flush=True)
                    last_err = RuntimeError(f"groq 429: {r.text[:300]}")
                    break  # next model
                if attempt < 4:
                    await asyncio.sleep(min(retry_after or delay, 30))
                    delay *= 2
                    continue
            if r.status_code in (500, 502, 503, 504) and attempt < 4:
                await asyncio.sleep(delay)
                delay *= 2
                continue
            if r.status_code == 400 and "tool_use_failed" in r.text \
                    and attempt < 4:
                # Model emitted a malformed/invented tool call; retrying
                # the same request usually produces a valid one.
                print(f"groq tool_use_failed on {model_try}, retrying",
                      flush=True)
                continue
            if r.status_code >= 400:
                raise RuntimeError(f"groq {r.status_code}: {r.text[:500]}")
            data = r.json()
            usage = data.get("usage") or {}
            db.add_usage(usage.get("total_tokens", 0))
            msg = data["choices"][0]["message"]
            if msg.get("content"):
                msg["content"] = re.sub(r"<think>.*?</think>", "",
                                        msg["content"], flags=re.S).strip()
            return msg
    raise last_err or RuntimeError("groq failed: all models exhausted")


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
