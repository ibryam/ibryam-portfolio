"""Download the Cloudflare D1 analytics database into a local SQLite file.

Usage (from the repo root):
    python scripts/sync_analytics.py           # production data  -> data/analytics.sqlite
    python scripts/sync_analytics.py --local   # wrangler dev data (testing)

Requires a one-time `npx wrangler login`. Each run rebuilds the local file as a full fresh copy.

The local copy adds what D1 deliberately doesn't have (D1 must accept events in any order):
  - a `sessions` hub table and foreign keys to it, so ER-diagram tools draw the relations
  - views: v_session_overview (one row per visit, everything joined) and v_activity (unified timeline),
    on top of the activity views copied from D1 (v_events, v_clicks, v_questions, v_daily_summary, ...)
"""
import argparse
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

DATABASE = "ibryam-analytics"
REPO_ROOT = Path(__file__).resolve().parent.parent
OUTPUT = REPO_ROOT / "data" / "analytics.sqlite"
DATA_TABLES = ("page_views", "events", "chat_turns", "leads")

SESSIONS_DDL = """
CREATE TABLE sessions (
  session_id     TEXT PRIMARY KEY,
  visitor_day_id TEXT,
  first_seen     TEXT,
  last_seen      TEXT
)"""

POPULATE_SESSIONS = """
INSERT INTO sessions (session_id, visitor_day_id, first_seen, last_seen)
SELECT a.session_id,
       (SELECT visitor_day_id FROM src.page_views p WHERE p.session_id = a.session_id ORDER BY id LIMIT 1),
       MIN(a.ts), MAX(a.ts)
FROM (SELECT session_id, ts FROM src.page_views UNION ALL SELECT session_id, ts FROM src.events
      UNION ALL SELECT session_id, ts FROM src.chat_turns UNION ALL SELECT session_id, ts FROM src.leads) a
WHERE a.session_id IS NOT NULL
GROUP BY a.session_id"""

VIEWS = """
CREATE VIEW v_session_overview AS
SELECT s.session_id, s.first_seen, s.last_seen, s.visitor_day_id,
       pv.country_name, pv.region, pv.city, pv.network, pv.referrer, pv.utm_source, pv.utm_campaign,
       pv.browser, pv.os, pv.device, pv.browser_language, pv.is_bot,
       (SELECT COUNT(*) FROM page_views p WHERE p.session_id = s.session_id) AS page_views,
       (SELECT COUNT(*) FROM events e WHERE e.session_id = s.session_id AND e.type = 'click') AS clicks,
       (SELECT group_concat(e.label, ' | ') FROM events e WHERE e.session_id = s.session_id AND e.type = 'click') AS clicked,
       EXISTS (SELECT 1 FROM events e WHERE e.session_id = s.session_id AND e.label = 'cv_download') AS downloaded_cv,
       EXISTS (SELECT 1 FROM events e WHERE e.session_id = s.session_id AND e.type = 'chat_open') AS opened_chat,
       (SELECT MAX(json_extract(e.data, '$.seconds')) FROM events e WHERE e.session_id = s.session_id AND e.type = 'engagement') AS seconds_on_page,
       (SELECT MAX(json_extract(e.data, '$.max_scroll')) FROM events e WHERE e.session_id = s.session_id AND e.type = 'engagement') AS max_scroll_pct,
       (SELECT COUNT(*) FROM chat_turns t WHERE t.session_id = s.session_id) AS questions,
       (SELECT group_concat(DISTINCT t.category) FROM chat_turns t WHERE t.session_id = s.session_id) AS question_categories,
       (SELECT SUM(t.is_unknown) FROM chat_turns t WHERE t.session_id = s.session_id) AS unknown_questions,
       l.name AS lead_name, l.email AS lead_email
FROM sessions s
LEFT JOIN page_views pv ON pv.id = (SELECT MIN(id) FROM page_views p WHERE p.session_id = s.session_id)
LEFT JOIN leads l ON l.id = (SELECT MAX(id) FROM leads x WHERE x.session_id = s.session_id);

CREATE VIEW v_activity AS
SELECT a.ts, a.session_id, a.activity, a.detail, a.category, a.language,
       pv.country_name, pv.city, pv.network, pv.referrer, pv.device
FROM (
  SELECT ts, session_id, 'page_view' AS activity, path AS detail, NULL AS category, browser_language AS language FROM page_views
  UNION ALL SELECT ts, session_id, type, COALESCE(label, data), NULL, NULL FROM events
  UNION ALL SELECT ts, session_id, 'question', question, category, language FROM chat_turns
  UNION ALL SELECT ts, session_id, 'lead', COALESCE(name, '?') || ' <' || email || '>', NULL, NULL FROM leads
) a
LEFT JOIN page_views pv ON pv.id = (SELECT MIN(id) FROM page_views p WHERE p.session_id = a.session_id);
"""


def export_sql(remote: bool, dump_path: Path) -> None:
    npx = shutil.which("npx") or sys.exit("npx not found — install Node.js")
    cmd = [npx, "--yes", "wrangler@4", "d1", "export", DATABASE, "--output", str(dump_path),
           "--remote" if remote else "--local"]
    result = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True)
    if result.returncode != 0:
        sys.exit(f"wrangler export failed:\n{result.stderr or result.stdout}")


def with_session_fk(create_sql: str) -> str:
    return re.sub(r"\bsession_id(\s+)TEXT\b", r"session_id\1TEXT REFERENCES sessions(session_id)", create_sql, count=1)


def build_local_copy(raw_db: Path, staging: Path) -> dict:
    conn = sqlite3.connect(staging)
    try:
        return _build(conn, raw_db)
    finally:
        conn.close()  # an open handle would block temp-dir cleanup on Windows


def _build(conn: sqlite3.Connection, raw_db: Path) -> dict:
    conn.execute("ATTACH DATABASE ? AS src", (str(raw_db),))
    conn.execute(SESSIONS_DDL)
    conn.execute(POPULATE_SESSIONS)
    for table in DATA_TABLES:
        create_sql = conn.execute("SELECT sql FROM src.sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()[0]
        conn.execute(with_session_fk(create_sql))
        conn.execute(f"INSERT INTO {table} SELECT * FROM src.{table}")
    for (index_sql,) in conn.execute(
            "SELECT sql FROM src.sqlite_master WHERE type = 'index' AND sql IS NOT NULL").fetchall():
        conn.execute(index_sql)
    # D1's own views (worker/migrations), in creation order since some build on others
    for (view_sql,) in conn.execute("SELECT sql FROM src.sqlite_master WHERE type = 'view' ORDER BY rowid").fetchall():
        conn.execute(view_sql)
    conn.executescript(VIEWS)
    conn.commit()
    conn.execute("DETACH DATABASE src")

    broken = conn.execute("PRAGMA foreign_key_check").fetchall()
    if broken:
        sys.exit(f"foreign key check failed: {broken[:5]}")
    return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("sessions",) + DATA_TABLES}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--local", action="store_true", help="export the wrangler dev database instead of production")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        dump_path = Path(tmp) / "dump.sql"
        export_sql(remote=not args.local, dump_path=dump_path)
        raw_db = Path(tmp) / "raw.sqlite"
        raw = sqlite3.connect(raw_db)
        try:
            raw.executescript(dump_path.read_text(encoding="utf-8"))
        finally:
            raw.close()
        missing = [t for t in DATA_TABLES if t not in dump_path.read_text(encoding="utf-8")]
        if missing:
            sys.exit(f"export has no {missing} — run: npx wrangler d1 migrations apply {DATABASE} "
                     f"{'--local' if args.local else '--remote'}")

        staging = Path(tmp) / "staging.sqlite"
        counts = build_local_copy(raw_db, staging)

        # Copy pages into the existing file instead of renaming over it: works even while
        # DBeaver/DB Browser keeps the file open (Windows blocks renames of open files).
        OUTPUT.parent.mkdir(exist_ok=True)
        src, dst = sqlite3.connect(staging), sqlite3.connect(OUTPUT)
        src.backup(dst)
        src.close()
        dst.close()

    print(f"Saved {OUTPUT}")
    for table, count in counts.items():
        print(f"  {table:12} {count:>7} rows")


if __name__ == "__main__":
    main()
