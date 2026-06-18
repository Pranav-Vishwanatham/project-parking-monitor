"""
SQLite persistence layer for parking readings.

Schema:
  readings — one row per capture cycle, storing counts, occupancy,
             snapshot path, Gemini confidence, and the raw JSON response.

All timestamps are stored as ISO-8601 UTC strings so SQLite's built-in
datetime() functions can be used directly in range queries.
"""

import json
import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import settings

logger = logging.getLogger(__name__)

# Ensure the parent directory of the DB file exists before any connection attempt
Path(settings.db_path).parent.mkdir(parents=True, exist_ok=True)


@contextmanager
def get_connection():
    """
    Yield a SQLite connection configured with row_factory so columns can be
    accessed by name (row["column"]).  Commits on clean exit, rolls back on error.
    """
    conn = sqlite3.connect(settings.db_path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    """
    Create the readings table and its index if they don't exist yet.
    Safe to call on every application startup — uses CREATE IF NOT EXISTS.
    """
    with get_connection() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS readings (
                id               INTEGER PRIMARY KEY AUTOINCREMENT,
                captured_at      TEXT    NOT NULL,
                total_spaces     INTEGER NOT NULL,
                occupied_spaces  INTEGER NOT NULL,
                available_spaces INTEGER NOT NULL,
                occupancy        REAL    NOT NULL,
                snapshot_path    TEXT,
                confidence       REAL,
                raw_json         TEXT,
                created_at       TEXT    DEFAULT (datetime('now'))
            );

            -- Index on captured_at is critical for all range queries in timeline
            CREATE INDEX IF NOT EXISTS idx_readings_captured_at
                ON readings(captured_at);
        """)
    logger.info("Database initialized at %s", settings.db_path)


def insert_reading(
    captured_at: datetime,
    total_spaces: int,
    occupied_spaces: int,
    available_spaces: int,
    occupancy: float,
    snapshot_path: Optional[str] = None,
    confidence: Optional[float] = None,
    raw_json: Optional[dict] = None,
) -> int:
    """Insert one parking reading and return its auto-assigned row id."""
    with get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO readings
                (captured_at, total_spaces, occupied_spaces, available_spaces,
                 occupancy, snapshot_path, confidence, raw_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                captured_at.astimezone(timezone.utc).isoformat(),
                total_spaces,
                occupied_spaces,
                available_spaces,
                occupancy,
                snapshot_path,
                confidence,
                json.dumps(raw_json) if raw_json else None,
            ),
        )
        return cursor.lastrowid


def latest_reading() -> Optional[Dict[str, Any]]:
    """Return the most recent reading as a plain dict, or None if empty."""
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM readings ORDER BY captured_at DESC LIMIT 1"
        ).fetchone()
        return dict(row) if row else None


def total_reading_count() -> int:
    """Return the total number of rows in the readings table."""
    with get_connection() as conn:
        return conn.execute("SELECT COUNT(*) FROM readings").fetchone()[0]


# Aggregation configuration for each timeline range.
# Using a lookup dict keeps the SQL construction safe — values come from here,
# not from user input, so there is no injection risk.
_RANGE_CONFIG = {
    "days": {
        # Last 7 days — return raw 15-min readings so the chart is precise
        "window": "-7 days",
        "bucket_expr": "captured_at",
        "aggregate": False,
    },
    "weeks": {
        # Last 4 weeks — aggregate to hourly averages (~672 points max)
        "window": "-28 days",
        "bucket_expr": "strftime('%Y-%m-%dT%H:00:00', captured_at)",
        "aggregate": True,
    },
    "months": {
        # Last 6 months — aggregate to daily averages (~180 points max)
        "window": "-180 days",
        "bucket_expr": "strftime('%Y-%m-%dT00:00:00', captured_at)",
        "aggregate": True,
    },
}


def readings_in_range(range_key: str) -> List[Dict[str, Any]]:
    """
    Return time-series data for the frontend chart, aggregated appropriately
    for the requested range_key ("days", "weeks", or "months").

    For "days": raw readings, one row per capture cycle.
    For "weeks": hourly averages.
    For "months": daily averages.
    """
    cfg = _RANGE_CONFIG.get(range_key)
    if cfg is None:
        raise ValueError(
            f"Unknown range_key {range_key!r}. Must be 'days', 'weeks', or 'months'."
        )

    bucket_expr = cfg["bucket_expr"]
    window = cfg["window"]

    if cfg["aggregate"]:
        sql = f"""
            SELECT
                {bucket_expr}                       AS time_bucket,
                ROUND(AVG(available_spaces), 1)     AS available_spaces,
                ROUND(AVG(occupied_spaces),  1)     AS occupied_spaces,
                ROUND(AVG(total_spaces),     1)     AS total_spaces,
                ROUND(AVG(occupancy),        4)     AS occupancy,
                COUNT(*)                            AS reading_count
            FROM readings
            WHERE captured_at >= datetime('now', '{window}')
            GROUP BY time_bucket
            ORDER BY time_bucket ASC
        """
    else:
        # Raw readings: wrap captured_at as time_bucket for a uniform shape
        sql = f"""
            SELECT
                captured_at         AS time_bucket,
                available_spaces    AS available_spaces,
                occupied_spaces     AS occupied_spaces,
                total_spaces        AS total_spaces,
                occupancy           AS occupancy,
                1                   AS reading_count
            FROM readings
            WHERE captured_at >= datetime('now', '{window}')
            ORDER BY captured_at ASC
        """

    with get_connection() as conn:
        rows = conn.execute(sql).fetchall()
        return [dict(r) for r in rows]
