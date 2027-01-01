"""Apply Postgres migrations when DATABASE_URL is set. Safe to skip otherwise."""
import os
from pathlib import Path

def main() -> None:
    url = (os.environ.get("DATABASE_URL") or "").strip()
    root = Path(__file__).resolve().parents[1]
    files = sorted((root / "migrations").glob("*.sql"))
    if not url or not files:
        print("migrate: nothing to do")
        return
    import psycopg
    unpooled = (os.environ.get("DATABASE_URL_UNPOOLED") or "").strip() or url
    with psycopg.connect(unpooled) as conn:
        conn.execute("SELECT pg_advisory_lock(7272741)")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
        done = {r[0] for r in conn.execute("SELECT name FROM schema_migrations")}
        for path in files:
            if path.name in done:
                continue
            with conn.transaction():
                conn.execute(path.read_text())
                conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
            print(f"migrate: applied {path.name}")
        conn.execute("SELECT pg_advisory_unlock(7272741)")

if __name__ == "__main__":
    main()
