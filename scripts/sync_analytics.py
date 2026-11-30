"""Download the Cloudflare D1 analytics database into a local SQLite file.

Usage (from the repo root):
    python scripts/sync_analytics.py           # production data  -> data/analytics.sqlite
    python scripts/sync_analytics.py --local   # wrangler dev data (testing)

Requires a one-time `npx wrangler login`. Each run replaces the local file with a full fresh copy.
"""
import argparse
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

DATABASE = "ibryam-analytics"
REPO_ROOT = Path(__file__).resolve().parent.parent
OUTPUT = REPO_ROOT / "data" / "analytics.sqlite"


def export_sql(remote: bool, dump_path: Path) -> None:
    npx = shutil.which("npx") or sys.exit("npx not found — install Node.js")
    cmd = [npx, "--yes", "wrangler@4", "d1", "export", DATABASE, "--output", str(dump_path),
           "--remote" if remote else "--local"]
    result = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True)
    if result.returncode != 0:
        sys.exit(f"wrangler export failed:\n{result.stderr or result.stdout}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--local", action="store_true", help="export the wrangler dev database instead of production")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        dump_path = Path(tmp) / "dump.sql"
        export_sql(remote=not args.local, dump_path=dump_path)

        OUTPUT.parent.mkdir(exist_ok=True)
        staging = OUTPUT.with_suffix(".tmp")
        staging.unlink(missing_ok=True)
        conn = sqlite3.connect(staging)
        conn.executescript(dump_path.read_text(encoding="utf-8"))
        tables = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'd1_%' ORDER BY name")]
        counts = {t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}
        conn.close()  # Windows can't rename a file that is still open
        staging.replace(OUTPUT)

    print(f"Saved {OUTPUT}")
    for table, count in counts.items():
        print(f"  {table:12} {count:>7} rows")


if __name__ == "__main__":
    main()
