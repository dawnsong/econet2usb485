"""SQLite persistence for EcoNet monitor runs and readings."""

from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_DATABASE_PATH = Path(__file__).with_name("econet_results.sqlite3")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS monitor_runs (
    run_id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    port TEXT NOT NULL,
    baud INTEGER NOT NULL,
    dst_address INTEGER NOT NULL,
    src_address INTEGER NOT NULL,
    interval_seconds REAL NOT NULL,
    timeout_seconds REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS readings (
    reading_id INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES monitor_runs(run_id),
    timestamp TEXT NOT NULL,
    datapoint TEXT NOT NULL,
    description TEXT NOT NULL,
    value TEXT,
    status TEXT NOT NULL CHECK (status IN ('ok', 'nak', 'no_response'))
);

CREATE INDEX IF NOT EXISTS readings_run_time_idx
    ON readings (run_id, timestamp);
"""


def utc_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def connect_database(
    database_path: Path,
    *,
    create: bool = False,
) -> sqlite3.Connection:
    if create:
        database_path.parent.mkdir(parents=True, exist_ok=True)
    elif not database_path.is_file():
        raise FileNotFoundError(f"Database does not exist: {database_path}")

    connection = sqlite3.connect(database_path, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    if create:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.executescript(_SCHEMA)
        connection.commit()
    return connection


def create_run(
    connection: sqlite3.Connection,
    port: str,
    baud: int,
    dst_address: int,
    src_address: int,
    interval_seconds: float,
    timeout_seconds: float,
) -> str:
    run_id = str(uuid.uuid4())
    connection.execute(
        """
        INSERT INTO monitor_runs (
            run_id, started_at, port, baud, dst_address, src_address,
            interval_seconds, timeout_seconds
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            utc_timestamp(),
            port,
            baud,
            dst_address,
            src_address,
            interval_seconds,
            timeout_seconds,
        ),
    )
    connection.commit()
    return run_id


def record_reading(
    connection: sqlite3.Connection,
    run_id: str,
    datapoint: str,
    description: str,
    value: str | None,
) -> None:
    status = "no_response" if value is None else "nak" if value == "device returned NAK" else "ok"
    connection.execute(
        """
        INSERT INTO readings (
            run_id, timestamp, datapoint, description, value, status
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (run_id, utc_timestamp(), datapoint, description, value, status),
    )
    connection.commit()


def finish_run(connection: sqlite3.Connection, run_id: str) -> None:
    connection.execute(
        "UPDATE monitor_runs SET ended_at = ? WHERE run_id = ?",
        (utc_timestamp(), run_id),
    )
    connection.commit()
