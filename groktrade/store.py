"""DuckDB is the trading store. Postgres keeps a checkpoint across published restarts."""
from __future__ import annotations

import os
import threading
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]


def _data_dir() -> Path:
    """Writable path: repo/data locally; /tmp on published serverless hosts."""
    if (os.environ.get("CURSOR_APP_ID") or "").strip():
        return Path("/tmp/groktrade-data")
    preferred = ROOT / "data"
    try:
        preferred.mkdir(parents=True, exist_ok=True)
        probe = preferred / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return preferred
    except Exception:
        return Path("/tmp/groktrade-data")


DATA_DIR = _data_dir()
DB_PATH = DATA_DIR / "grok.duckdb"

_lock = threading.RLock()
_con: duckdb.DuckDBPyConnection | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS candles (
  symbol TEXT, timeframe TEXT, ts BIGINT,
  open DOUBLE, high DOUBLE, low DOUBLE, close DOUBLE, volume DOUBLE,
  PRIMARY KEY (symbol, timeframe, ts)
);
CREATE TABLE IF NOT EXISTS ticks (
  ts BIGINT, symbol TEXT, price DOUBLE, amount DOUBLE, side TEXT, source TEXT
);
CREATE TABLE IF NOT EXISTS signals (
  ts BIGINT, symbol TEXT, agent TEXT, side TEXT, strength DOUBLE, detail TEXT
);
CREATE TABLE IF NOT EXISTS journal (
  id TEXT PRIMARY KEY, ts BIGINT, symbol TEXT, action TEXT, reason TEXT, payload TEXT
);
CREATE TABLE IF NOT EXISTS orders (
  id TEXT PRIMARY KEY, ts BIGINT, symbol TEXT, side TEXT, qty DOUBLE, price DOUBLE,
  status TEXT, mode TEXT, venue_id TEXT, reason TEXT
);
CREATE TABLE IF NOT EXISTS fills (
  id TEXT PRIMARY KEY, order_id TEXT, ts BIGINT, symbol TEXT, side TEXT,
  qty DOUBLE, price DOUBLE, fee DOUBLE, mode TEXT
);
CREATE TABLE IF NOT EXISTS positions (
  symbol TEXT PRIMARY KEY, qty DOUBLE, entry DOUBLE, stop DOUBLE, take DOUBLE,
  opened_ts BIGINT, mode TEXT, agents TEXT
);
CREATE TABLE IF NOT EXISTS equity (
  ts BIGINT PRIMARY KEY, equity DOUBLE, cash DOUBLE, mode TEXT
);
CREATE TABLE IF NOT EXISTS weight_log (
  ts BIGINT, agent TEXT, old_weight DOUBLE, new_weight DOUBLE, reason TEXT
);
CREATE TABLE IF NOT EXISTS backtests (
  ts BIGINT, agent TEXT, symbol TEXT, split TEXT, metrics TEXT
);
CREATE TABLE IF NOT EXISTS commentary (
  ts BIGINT, source TEXT, text TEXT
);
CREATE TABLE IF NOT EXISTS experiments (
  ts BIGINT,
  experiment_id TEXT,
  hypothesis TEXT,
  params TEXT,
  result TEXT,
  verdict TEXT,
  engine TEXT,
  kind TEXT
);
CREATE TABLE IF NOT EXISTS strategy_stages (
  agent TEXT PRIMARY KEY,
  stage TEXT,
  updated_ts BIGINT,
  metrics TEXT,
  reason TEXT
);
CREATE TABLE IF NOT EXISTS briefs (
  id TEXT PRIMARY KEY, ts BIGINT, kind TEXT, role TEXT, text TEXT, payload TEXT
);
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY, value TEXT
);
"""


def connect() -> duckdb.DuckDBPyConnection:
    global _con, DATA_DIR, DB_PATH
    with _lock:
        if _con is None:
            DATA_DIR = _data_dir()
            DB_PATH = DATA_DIR / "grok.duckdb"
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            _restore_checkpoint()
            try:
                _con = duckdb.connect(str(DB_PATH))
            except Exception:
                # Last resort: in-memory DB so the HTTP app still serves.
                _con = duckdb.connect(":memory:")
            _con.execute(SCHEMA)
        return _con


def execute(sql: str, params: list | tuple | None = None):
    with _lock:
        con = connect()
        if params is None:
            return con.execute(sql)
        return con.execute(sql, params)


def query(sql: str, params: list | tuple | None = None) -> list[tuple]:
    with _lock:
        cur = execute(sql, params)
        return cur.fetchall()


def meta_get(key: str, default: str = "") -> str:
    rows = query("SELECT value FROM meta WHERE key = ?", [key])
    return rows[0][0] if rows else default


def meta_set(key: str, value: str) -> None:
    execute(
        "INSERT INTO meta(key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        [key, value],
    )


def checkpoint() -> None:
    """Copy the DuckDB file into Postgres when the published host provides DATABASE_URL."""
    url = (os.environ.get("DATABASE_URL") or "").strip()
    if not url or not DB_PATH.exists():
        return
    with _lock:
        if _con is not None:
            _con.execute("CHECKPOINT")
        payload = DB_PATH.read_bytes()
    try:
        import psycopg
        with psycopg.connect(url) as conn:
            conn.execute(
                """
                INSERT INTO engine_checkpoint (id, payload, updated_at)
                VALUES (1, %s, now())
                ON CONFLICT (id) DO UPDATE SET payload = EXCLUDED.payload, updated_at = now()
                """,
                (payload,),
            )
            conn.commit()
    except Exception as exc:
        print(f"checkpoint skipped: {type(exc).__name__}")


def _restore_checkpoint() -> None:
    url = (os.environ.get("DATABASE_URL") or "").strip()
    if not url or DB_PATH.exists():
        return
    try:
        import psycopg
        with psycopg.connect(url) as conn:
            row = conn.execute("SELECT payload FROM engine_checkpoint WHERE id = 1").fetchone()
        if row and row[0]:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            DB_PATH.write_bytes(bytes(row[0]))
    except Exception as exc:
        print(f"checkpoint restore skipped: {type(exc).__name__}")


def reset_trading_tables() -> None:
    for table in ("positions", "orders", "fills", "equity", "journal", "signals"):
        execute(f"DELETE FROM {table}")
