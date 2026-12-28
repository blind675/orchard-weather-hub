from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path

from .models import Observation

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS stations (
    station_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    device_type TEXT NOT NULL,
    timezone TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sensors (
    id INTEGER PRIMARY KEY,
    station_id TEXT NOT NULL,
    sensor_key TEXT NOT NULL,
    sensor_name TEXT NOT NULL,
    unit TEXT NOT NULL,
    aggregation TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    UNIQUE(station_id, sensor_key, aggregation),
    FOREIGN KEY(station_id) REFERENCES stations(station_id)
);
CREATE TABLE IF NOT EXISTS measurements (
    id INTEGER PRIMARY KEY,
    station_id TEXT NOT NULL,
    sensor_key TEXT NOT NULL,
    sensor_name TEXT NOT NULL,
    unit TEXT NOT NULL,
    aggregation TEXT NOT NULL,
    timestamp_utc TEXT NOT NULL,
    timestamp_local TEXT NOT NULL,
    value REAL NOT NULL,
    source_adapter TEXT NOT NULL,
    provenance TEXT NOT NULL,
    retrieved_at TEXT NOT NULL,
    UNIQUE(station_id, sensor_key, aggregation, timestamp_utc),
    FOREIGN KEY(station_id) REFERENCES stations(station_id)
);
CREATE INDEX IF NOT EXISTS idx_measurements_station_time
    ON measurements(station_id, timestamp_utc);
CREATE INDEX IF NOT EXISTS idx_measurements_name_time
    ON measurements(station_id, sensor_name, aggregation, timestamp_utc);
CREATE TABLE IF NOT EXISTS gaps (
    id INTEGER PRIMARY KEY,
    station_id TEXT NOT NULL,
    sensor_key TEXT NOT NULL,
    aggregation TEXT NOT NULL,
    gap_start_utc TEXT NOT NULL,
    gap_end_utc TEXT NOT NULL,
    duration_minutes INTEGER NOT NULL,
    detected_at TEXT NOT NULL,
    UNIQUE(station_id, sensor_key, aggregation, gap_start_utc, gap_end_utc)
);
CREATE INDEX IF NOT EXISTS idx_gaps_station_end ON gaps(station_id, gap_end_utc);
CREATE TABLE IF NOT EXISTS sync_runs (
    id INTEGER PRIMARY KEY,
    source_adapter TEXT NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    status TEXT NOT NULL,
    observations_received INTEGER NOT NULL DEFAULT 0,
    observations_inserted INTEGER NOT NULL DEFAULT 0,
    first_timestamp TEXT,
    last_timestamp TEXT,
    message TEXT NOT NULL DEFAULT ''
);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=60)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA busy_timeout=60000")
    db.executescript(SCHEMA)
    return db


def upsert_station(db: sqlite3.Connection, station: dict) -> None:
    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        """INSERT INTO stations(station_id,name,device_type,timezone,updated_at)
           VALUES(?,?,?,?,?)
           ON CONFLICT(station_id) DO UPDATE SET
             name=excluded.name, device_type=excluded.device_type,
             timezone=excluded.timezone, updated_at=excluded.updated_at""",
        (station["id"], station["name"], station["device_type"], station["timezone"], now),
    )
    db.commit()


def insert_observations(db: sqlite3.Connection, rows: Iterable[Observation], chunk_size: int = 5000) -> tuple[int, int]:
    sql = """INSERT OR IGNORE INTO measurements(
        station_id,sensor_key,sensor_name,unit,aggregation,timestamp_utc,timestamp_local,
        value,source_adapter,provenance,retrieved_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)"""
    sensor_sql = """INSERT INTO sensors(station_id,sensor_key,sensor_name,unit,aggregation,first_seen,last_seen)
        VALUES(?,?,?,?,?,?,?) ON CONFLICT(station_id,sensor_key,aggregation) DO UPDATE SET
        sensor_name=excluded.sensor_name, unit=excluded.unit,
        first_seen=MIN(first_seen,excluded.first_seen), last_seen=MAX(last_seen,excluded.last_seen)"""
    received = inserted = 0
    batch: list[tuple] = []
    sensor_rows: dict[tuple[str, str, str], tuple] = {}
    for row in rows:
        received += 1
        ts = row.timestamp_utc.astimezone(timezone.utc).isoformat()
        batch.append((row.station_id,row.sensor_key,row.sensor_name,row.unit,row.aggregation,ts,
                      row.timestamp_local,row.value,row.source_adapter,row.provenance,
                      row.retrieved_at.astimezone(timezone.utc).isoformat()))
        key = (row.station_id, row.sensor_key, row.aggregation)
        old = sensor_rows.get(key)
        if old is None:
            sensor_rows[key] = (row.station_id,row.sensor_key,row.sensor_name,row.unit,row.aggregation,ts,ts)
        else:
            sensor_rows[key] = (*old[:5], min(old[5], ts), max(old[6], ts))
        if len(batch) >= chunk_size:
            before = db.total_changes
            db.executemany(sql, batch)
            inserted += db.total_changes - before
            batch.clear()
    if batch:
        before = db.total_changes
        db.executemany(sql, batch)
        inserted += db.total_changes - before
    db.executemany(sensor_sql, sensor_rows.values())
    db.commit()
    return received, inserted


def record_gaps(db: sqlite3.Connection, station_id: str, gap_after_minutes: int) -> int:
    now = datetime.now(timezone.utc).isoformat()
    rows = db.execute(
        """SELECT sensor_key,aggregation,timestamp_utc,
           LAG(timestamp_utc) OVER(PARTITION BY sensor_key,aggregation ORDER BY timestamp_utc) AS prev
           FROM measurements WHERE station_id=?""", (station_id,)
    )
    found = []
    for row in rows:
        if not row["prev"]:
            continue
        start = datetime.fromisoformat(row["prev"])
        end = datetime.fromisoformat(row["timestamp_utc"])
        minutes = round((end - start).total_seconds() / 60)
        if minutes > gap_after_minutes:
            found.append((station_id,row["sensor_key"],row["aggregation"],row["prev"],
                          row["timestamp_utc"],minutes,now))
    before = db.total_changes
    db.executemany("""INSERT OR IGNORE INTO gaps(station_id,sensor_key,aggregation,gap_start_utc,
        gap_end_utc,duration_minutes,detected_at) VALUES(?,?,?,?,?,?,?)""", found)
    db.commit()
    return db.total_changes - before
