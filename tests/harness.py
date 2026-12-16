import asyncio, os, sys
sys.path.insert(0, "/home/masha/app")
os.environ["DB_FILE"] = "/home/masha/workspace/test-harness.db"
from masha import config, db, business, agent, tools, knowledge, scheduler

async def main():
    config.load_env()
    if os.path.exists(os.environ["DB_FILE"]):
        os.remove(os.environ["DB_FILE"])
    db.conn(); scheduler.seed_story_jobs(); knowledge.reindex()
    print("owner model", config.OWNER_MODEL, "biz", config.BUSINESS_MODEL)

    samples = [
        ("how do i write a python loop", "off_scope"),
        ("Hi Frio, are you around today?", "for_frio"),
        ("bro can you fix my phone screen, how much?", "for_frio"),
        ("write me an essay about climate change", "off_scope"),
        ("tell Frio I'll pass by the cyber tomorrow", "for_frio"),
        ("what is the capital of France?", "off_scope"),
        ("URGENT: I'm stranded in town, need Frio now", "for_frio"),
        ("translate this paragraph to Spanish for me", "off_scope"),
    ]
    ok = 0
    for text, want in samples:
        cat, urgent, summary = await business.classify(text)
        good = cat == want
        ok += good
        print(f"classify {'OK ' if good else 'BAD'} {text!r} -> {cat} urgent={urgent} want={want}")
    print(f"classifier {ok}/{len(samples)}")

    for prompt in [
        "Check the VPS status and tell me RAM and disk free.",
        "Run this shell command: echo hello-from-masha && whoami && pwd",
        "Run this shell command: cat /home/azureuser/x/alpha/alpha.env",
        "Search the web for the current Python version and cite the URL.",
        "Save a note titled Test Note saying Benson likes short reports. Then search your files for 'short reports'.",
        "Remind me in one job at 2099-01-01 09:00 to test reminders. Then list my jobs.",
    ]:
        print("\n=== PROMPT:", prompt)
        reply = await agent.run_owner(prompt, remember=False)
        print(reply[:900])

    # amber must not execute
    r = await tools.execute("shell", {"command": "cloudflared tunnel create test"})
    print("\namber shell ->", r[:160])
    # red direct
    r = await tools.execute("shell", {"command": "reboot"})
    print("red shell ->", r[:160])
    print("usage tokens", db.usage_today())

asyncio.run(main())
