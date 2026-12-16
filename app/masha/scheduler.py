"""Cron parsing + job store. Times are Africa/Nairobi wall clock."""
import json
from datetime import datetime, timedelta

from . import config, db


def _field(spec, lo, hi):
    vals = set()
    for part in spec.split(","):
        part = part.strip()
        if "/" in part:
            base, step = part.split("/", 1)
            step = int(step)
        else:
            base, step = part, 1
        if base == "*":
            start, end = lo, hi
        elif "-" in base:
            a, b = base.split("-", 1)
            start, end = int(a), int(b)
        else:
            start = end = int(base)
        for v in range(start, end + 1, step):
            if lo <= v <= hi:
                vals.add(v)
    return vals


class Cron:
    def __init__(self, expr: str):
        f = expr.split()
        if len(f) != 5:
            raise ValueError(f"cron needs 5 fields: {expr!r}")
        self.minute = _field(f[0], 0, 59)
        self.hour = _field(f[1], 0, 23)
        self.dom = _field(f[2], 1, 31)
        self.month = _field(f[3], 1, 12)
        dow = _field(f[4], 0, 7)
        self.dow = {0 if d == 7 else d for d in dow}  # cron 0/7 = Sunday
        self.dom_restricted = f[2] != "*"
        self.dow_restricted = f[4] != "*"
        self.expr = expr

    def matches(self, dt: datetime):
        cron_dow = (dt.weekday() + 1) % 7  # Mon=0 -> cron Mon=1, Sun=0
        if dt.minute not in self.minute or dt.hour not in self.hour or dt.month not in self.month:
            return False
        dom_ok = dt.day in self.dom
        dow_ok = cron_dow in self.dow
        if self.dom_restricted and self.dow_restricted:
            return dom_ok or dow_ok  # standard cron semantics
        return dom_ok and dow_ok

    def next_after(self, dt: datetime):
        cur = dt.replace(second=0, microsecond=0) + timedelta(minutes=1)
        limit = cur + timedelta(days=366)
        while cur <= limit:
            if self.matches(cur):
                return cur
            cur += timedelta(minutes=1)
        raise ValueError("no run time within a year")


def now():
    return datetime.now(config.TZ)


def compute_next(schedule: dict, after=None):
    """schedule: {"kind":"cron","expr":...} or {"kind":"once","at":iso}"""
    after = after or now()
    if schedule["kind"] == "once":
        at = datetime.fromisoformat(schedule["at"])
        if at.tzinfo is None:
            at = at.replace(tzinfo=config.TZ)
        return at if at > after else None
    return Cron(schedule["expr"]).next_after(after)


def create_job(name, type_, payload, schedule, missed_policy="skip"):
    nxt = compute_next(schedule)
    cur = db.execute(
        "INSERT INTO jobs (name,type,payload,schedule,next_run,missed_policy) VALUES (?,?,?,?,?,?)",
        (name, type_, json.dumps(payload), json.dumps(schedule),
         nxt.isoformat() if nxt else None, missed_policy))
    return cur.lastrowid


def list_jobs():
    return db.query("SELECT * FROM jobs ORDER BY enabled DESC, next_run")


def get_job(job_id):
    return db.query1("SELECT * FROM jobs WHERE id=?", (job_id,))


def set_enabled(job_id, enabled):
    db.execute("UPDATE jobs SET enabled=? WHERE id=?", (1 if enabled else 0, job_id))


def delete_job(job_id):
    db.execute("DELETE FROM jobs WHERE id=?", (job_id,))


def due_jobs(at=None):
    at = at or now()
    rows = db.query("SELECT * FROM jobs WHERE enabled=1 AND next_run IS NOT NULL AND next_run<=?",
                    (at.isoformat(),))
    return rows


def claim_run(job_id, scheduled_for: str):
    """Idempotency: returns run id, or None if this slot already claimed."""
    try:
        cur = db.execute(
            "INSERT INTO job_runs (job_id,scheduled_for,started,status) VALUES (?,?,?,?)",
            (job_id, scheduled_for, now().isoformat(), "running"))
        return cur.lastrowid
    except Exception:
        return None


def finish_run(run_id, status, detail=""):
    db.execute("UPDATE job_runs SET finished=?,status=?,detail=? WHERE id=?",
               (now().isoformat(), status, str(detail)[:1000], run_id))


def advance(job, at=None):
    """Move next_run past `at`; once-jobs disable themselves."""
    schedule = json.loads(job["schedule"])
    if schedule["kind"] == "once":
        db.execute("UPDATE jobs SET next_run=NULL,last_run=?,enabled=0 WHERE id=?",
                   (now().isoformat(), job["id"]))
        return None
    nxt = Cron(schedule["expr"]).next_after(at or now())
    db.execute("UPDATE jobs SET next_run=?,last_run=? WHERE id=?",
               (nxt.isoformat(), now().isoformat(), job["id"]))
    return nxt


def seed_story_jobs():
    existing = db.query("SELECT id FROM jobs WHERE type='story'")
    if existing:
        return
    for expr, name in [("0 0 * * *", "story midnight"), ("0 9 * * *", "story 09:00")]:
        create_job(name, "story", {}, {"kind": "cron", "expr": expr},
                   missed_policy="skip")
