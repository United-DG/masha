import os
import re

from . import config, db

TEXT_EXTS = {".md", ".txt", ".py", ".js", ".ts", ".json", ".yaml", ".yml",
             ".toml", ".sh", ".cfg", ".ini", ".csv"}
MAX_FILE = 200_000
SKIP_DIRS = {".git", "node_modules", "__pycache__", "venv", ".venv", "posted"}


def roots():
    return [config.KNOWLEDGE, config.WORKSPACE]


def reindex():
    db.execute("DELETE FROM docs_fts")
    n = 0
    for root in roots():
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for fn in filenames:
                if os.path.splitext(fn)[1].lower() not in TEXT_EXTS:
                    continue
                path = os.path.join(dirpath, fn)
                try:
                    if os.path.getsize(path) > MAX_FILE:
                        continue
                    with open(path, encoding="utf-8", errors="ignore") as f:
                        content = f.read()
                except OSError:
                    continue
                db.execute("INSERT INTO docs_fts (path, content) VALUES (?,?)",
                           (path, content))
                n += 1
    return n


def search(query: str, limit=5):
    terms = re.findall(r"[A-Za-z0-9_]{2,}", query)
    if not terms:
        return []
    fts_q = " OR ".join(f'"{t}"' for t in terms[:12])
    try:
        rows = db.query(
            "SELECT path, snippet(docs_fts,1,'>>','<<','...',24) AS snip "
            "FROM docs_fts WHERE docs_fts MATCH ? ORDER BY rank LIMIT ?",
            (fts_q, limit))
    except Exception:
        return []
    return [{"path": r["path"], "snippet": r["snip"]} for r in rows]


def safe_path(path: str, write=False):
    """Resolve path inside allowed roots; raise ValueError otherwise."""
    if not os.path.isabs(path):
        path = os.path.join(config.WORKSPACE, path)
    real = os.path.realpath(path)
    allowed = [os.path.realpath(r) for r in roots()]
    if write:
        allowed = [os.path.realpath(config.WORKSPACE), os.path.realpath(config.KNOWLEDGE)]
    if not any(real == a or real.startswith(a + os.sep) for a in allowed):
        raise ValueError(f"path outside allowed areas: {path}")
    if os.path.basename(real).startswith(".env"):
        raise ValueError("env files are off limits")
    return real
