"""SQLite storage for Phase 1 (jobs, assets, usage_records).

The jobs table doubles as the job queue. Postgres replaces SQLite in Phase 4;
all SQL is kept in this one file so that swap stays small.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid

SCHEMA = """
CREATE TABLE IF NOT EXISTS assets (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,              -- clip | final | product_image | ...
    storage_key TEXT NOT NULL,
    duration_s REAL,
    size_bytes INTEGER,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS storyboards (
    id TEXT PRIMARY KEY,
    data TEXT NOT NULL,              -- JSON: see storyboard.py
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    mode TEXT NOT NULL,
    prompt TEXT NOT NULL,
    settings TEXT NOT NULL,          -- JSON: aspect_ratio, duration_s, image_path
    status TEXT NOT NULL,            -- queued | running | done | failed
    provider_job_id TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    next_run_at REAL NOT NULL,
    error TEXT,
    asset_id TEXT REFERENCES assets(id),
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_jobs_due ON jobs(status, next_run_at);
CREATE TABLE IF NOT EXISTS usage_records (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id),
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    seconds REAL NOT NULL,
    est_cost_usd REAL NOT NULL,
    created_at REAL NOT NULL
);
"""


class Database:
    def __init__(self, path: str = ":memory:"):
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._conn.executescript(SCHEMA)
            cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(assets)")}
            if "meta" not in cols:  # Phase 4: upload details (name, media type, size in pixels)
                self._conn.execute("ALTER TABLE assets ADD COLUMN meta TEXT")
                self._conn.commit()

    # -- jobs ----------------------------------------------------------
    def create_job(self, *, provider: str, model: str, mode: str, prompt: str,
                   settings: dict, max_attempts: int = 3, now: float | None = None) -> str:
        now = time.time() if now is None else now
        job_id = uuid.uuid4().hex
        with self._lock:
            self._conn.execute(
                "INSERT INTO jobs (id, provider, model, mode, prompt, settings, status,"
                " max_attempts, next_run_at, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?, 'queued', ?, ?, ?, ?)",
                (job_id, provider, model, mode, prompt, json.dumps(settings),
                 max_attempts, now, now, now))
            self._conn.commit()
        return job_id

    def get_job(self, job_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return self._job(row) if row else None

    def list_jobs(self, limit: int = 50) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [self._job(r) for r in rows]

    def due_jobs(self, now: float, limit: int = 20) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM jobs WHERE status IN ('queued','running') AND next_run_at <= ?"
                " ORDER BY next_run_at LIMIT ?", (now, limit)).fetchall()
        return [self._job(r) for r in rows]

    def update_job(self, job_id: str, now: float, **fields) -> None:
        allowed = {"status", "provider_job_id", "attempts", "next_run_at", "error", "asset_id"}
        if not set(fields) <= allowed:
            raise ValueError(f"cannot update {set(fields) - allowed}")
        fields["updated_at"] = now
        cols = ", ".join(f"{k}=?" for k in fields)
        with self._lock:
            self._conn.execute(f"UPDATE jobs SET {cols} WHERE id=?", (*fields.values(), job_id))
            self._conn.commit()

    # -- storyboards ---------------------------------------------------
    def save_storyboard(self, sb: dict, now: float) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO storyboards (id, data, created_at, updated_at) VALUES (?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at",
                (sb["id"], json.dumps(sb), now, now))
            self._conn.commit()

    def get_storyboard(self, sb_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT data FROM storyboards WHERE id=?", (sb_id,)).fetchone()
        return json.loads(row["data"]) if row else None

    def list_storyboards(self, limit: int = 50) -> list[dict]:
        with self._lock:
            rows = self._conn.execute("SELECT data FROM storyboards ORDER BY updated_at DESC LIMIT ?",
                                      (limit,)).fetchall()
        return [json.loads(r["data"]) for r in rows]

    # -- assets / usage ------------------------------------------------
    def add_asset(self, *, kind: str, storage_key: str, duration_s: float | None,
                  size_bytes: int, now: float, meta: dict | None = None) -> str:
        asset_id = uuid.uuid4().hex
        with self._lock:
            self._conn.execute(
                "INSERT INTO assets (id, kind, storage_key, duration_s, size_bytes, created_at, meta)"
                " VALUES (?,?,?,?,?,?,?)",
                (asset_id, kind, storage_key, duration_s, size_bytes, now,
                 json.dumps(meta) if meta else None))
            self._conn.commit()
        return asset_id

    def get_asset_by_key(self, storage_key: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM assets WHERE storage_key=? ORDER BY created_at DESC LIMIT 1",
                                     (storage_key,)).fetchone()
        return self._asset(row) if row else None

    def list_assets(self, kind: str | None = None, limit: int = 200) -> list[dict]:
        with self._lock:
            if kind:
                rows = self._conn.execute("SELECT * FROM assets WHERE kind=? ORDER BY created_at DESC "
                                          "LIMIT ?", (kind, limit)).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM assets ORDER BY created_at DESC LIMIT ?",
                                          (limit,)).fetchall()
        return [self._asset(r) for r in rows]

    def get_asset(self, asset_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone()
        return self._asset(row) if row else None

    @staticmethod
    def _asset(row: sqlite3.Row) -> dict:
        d = dict(row)
        d["meta"] = json.loads(d["meta"]) if d.get("meta") else {}
        return d

    def add_usage(self, *, job_id: str, provider: str, model: str, seconds: float,
                  est_cost_usd: float, now: float) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO usage_records (id, job_id, provider, model, seconds, est_cost_usd,"
                " created_at) VALUES (?,?,?,?,?,?,?)",
                (uuid.uuid4().hex, job_id, provider, model, seconds, est_cost_usd, now))
            self._conn.commit()

    def spent_since(self, ts: float) -> float:
        with self._lock:
            row = self._conn.execute("SELECT COALESCE(SUM(est_cost_usd), 0) AS s FROM usage_records WHERE created_at >= ?",
                                     (ts,)).fetchone()
        return float(row["s"])

    def usage_for_job(self, job_id: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM usage_records WHERE job_id=?", (job_id,)).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _job(row: sqlite3.Row) -> dict:
        job = dict(row)
        job["settings"] = json.loads(job["settings"])
        return job
