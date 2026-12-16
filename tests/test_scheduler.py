import os, sys, tempfile
from datetime import datetime
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
os.environ["MASHA_HOME"] = tempfile.mkdtemp()
os.environ["MASHA_DATA"] = os.environ["MASHA_HOME"]
from masha import config
config.DB_FILE = os.path.join(os.environ["MASHA_HOME"], "t.db")
from masha.scheduler import Cron, create_job, due_jobs, claim_run, advance, get_job
from masha import db
db.conn()

def main():
    tz = config.TZ
    # daily 09:00
    c = Cron("0 9 * * *")
    assert c.next_after(datetime(2026, 12, 16, 8, 0, tzinfo=tz)) == datetime(2026, 12, 16, 9, 0, tzinfo=tz)
    assert c.next_after(datetime(2026, 12, 16, 9, 0, tzinfo=tz)) == datetime(2026, 12, 17, 9, 0, tzinfo=tz)
    # midnight
    assert Cron("0 0 * * *").next_after(datetime(2026, 12, 16, 23, 59, tzinfo=tz)) == datetime(2026, 12, 17, 0, 0, tzinfo=tz)
    # weekly Sunday 08:00 (2026-12-16 is Wednesday)
    nxt = Cron("0 8 * * 0").next_after(datetime(2026, 12, 16, 12, 0, tzinfo=tz))
    assert nxt.weekday() == 6 and nxt.hour == 8, nxt
    # every 15 min
    assert Cron("*/15 * * * *").next_after(datetime(2026, 12, 16, 10, 7, tzinfo=tz)).minute == 15
    # weekday range Mon-Fri 17:00 from Friday evening -> Monday
    nxt = Cron("0 17 * * 1-5").next_after(datetime(2026, 12, 18, 18, 0, tzinfo=tz))  # Fri
    assert nxt.weekday() == 0, nxt
    # bad cron
    try:
        Cron("0 9 * *"); assert False
    except ValueError:
        pass
    # job lifecycle + idempotency
    jid = create_job("t", "reminder", {"text": "x"},
                     {"kind": "once", "at": "2020-01-01T09:00:00"})
    # once in past -> next_run None... create future then force due
    jid2 = create_job("t2", "reminder", {"text": "y"},
                      {"kind": "cron", "expr": "0 9 * * *"})
    job = get_job(jid2)
    db.execute("UPDATE jobs SET next_run=? WHERE id=?",
               (datetime(2020, 1, 1, tzinfo=tz).isoformat(), jid2))
    due = due_jobs()
    assert any(j["id"] == jid2 for j in due)
    slot = get_job(jid2)["next_run"]
    assert claim_run(jid2, slot) is not None
    assert claim_run(jid2, slot) is None, "double claim must fail"
    advance(get_job(jid2))
    assert get_job(jid2)["next_run"] > slot
    print("scheduler: all passed")
    return 0

if __name__ == "__main__":
    sys.exit(main())
