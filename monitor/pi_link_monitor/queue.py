"""Persistent SQLite print queue for multi-user .gcode.3mf job management."""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Optional


def _sanitize_filename(name: str) -> str:
    base = Path(name).name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    return cleaned or "print_job.gcode.3mf"


class PrintQueue:
    """Thread-safe SQLite-backed print queue with file storage."""

    def __init__(self, db_path: str | Path, files_dir: str | Path) -> None:
        self.db_path = Path(db_path)
        self.files_dir = Path(files_dir)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.files_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    position INTEGER NOT NULL,
                    submitted_by TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'queued',
                    use_ams INTEGER NOT NULL DEFAULT 1,
                    bed_leveling INTEGER NOT NULL DEFAULT 1,
                    flow_cali INTEGER NOT NULL DEFAULT 0,
                    vibration_cali INTEGER NOT NULL DEFAULT 0,
                    timelapse INTEGER NOT NULL DEFAULT 0,
                    plate INTEGER NOT NULL DEFAULT 1,
                    error TEXT,
                    created_at REAL NOT NULL,
                    started_at REAL,
                    finished_at REAL
                )
                """
            )
            # Migrate existing queue.db tables safely
            for col_def in (
                "use_ams INTEGER NOT NULL DEFAULT 1",
                "bed_leveling INTEGER NOT NULL DEFAULT 1",
                "flow_cali INTEGER NOT NULL DEFAULT 0",
                "vibration_cali INTEGER NOT NULL DEFAULT 0",
                "timelapse INTEGER NOT NULL DEFAULT 0",
                "plate INTEGER NOT NULL DEFAULT 1",
            ):
                try:
                    conn.execute(f"ALTER TABLE jobs ADD COLUMN {col_def}")
                except sqlite3.OperationalError:
                    pass
            # Recover any job left in 'uploading' if the service restarted mid-upload
            conn.execute(
                "UPDATE jobs SET status = 'failed', error = 'Interrupted during upload' WHERE status = 'uploading'"
            )
            conn.commit()

    def enqueue(
        self,
        submitted_by: str,
        filename: str,
        content: bytes,
        use_ams: bool = True,
        bed_leveling: bool = True,
        flow_cali: bool = False,
        vibration_cali: bool = False,
        timelapse: bool = False,
        plate: int = 1,
    ) -> dict[str, Any]:
        user = (submitted_by or "Anonymous").strip()[:64] or "Anonymous"
        safe_name = _sanitize_filename(filename)
        ts_ms = int(time.time() * 1000)
        dest_path = self.files_dir / f"{ts_ms}_{safe_name}"
        dest_path.write_bytes(content)

        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT COALESCE(MAX(position), 0) AS max_pos FROM jobs").fetchone()
            next_pos = int(row["max_pos"]) + 1
            cur = conn.execute(
                """
                INSERT INTO jobs (
                    position, submitted_by, filename, file_path, status,
                    use_ams, bed_leveling, flow_cali, vibration_cali, timelapse, plate,
                    created_at
                )
                VALUES (?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    next_pos,
                    user,
                    safe_name,
                    str(dest_path),
                    int(bool(use_ams)),
                    int(bool(bed_leveling)),
                    int(bool(flow_cali)),
                    int(bool(vibration_cali)),
                    int(bool(timelapse)),
                    max(1, int(plate)),
                    time.time(),
                ),
            )
            conn.commit()
            job_id = cur.lastrowid
            created = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            return dict(created)

    def list_jobs(self, include_done: bool = True) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if include_done:
                rows = conn.execute(
                    "SELECT * FROM jobs ORDER BY CASE status WHEN 'printing' THEN 0 WHEN 'uploading' THEN 1 WHEN 'queued' THEN 2 ELSE 3 END, position ASC, id ASC"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM jobs WHERE status IN ('queued', 'uploading', 'printing') ORDER BY position ASC, id ASC"
                ).fetchall()
            return [dict(r) for r in rows]

    def move_job(self, job_id: int, direction: str) -> bool:
        if direction not in ("up", "down"):
            return False
        with self._lock, self._connect() as conn:
            queued = conn.execute(
                "SELECT id, position FROM jobs WHERE status = 'queued' ORDER BY position ASC, id ASC"
            ).fetchall()
            idx = next((i for i, r in enumerate(queued) if r["id"] == job_id), None)
            if idx is None:
                return False
            swap_idx = idx - 1 if direction == "up" else idx + 1
            if swap_idx < 0 or swap_idx >= len(queued):
                return False
            a, b = queued[idx], queued[swap_idx]
            conn.execute("UPDATE jobs SET position = ? WHERE id = ?", (b["position"], a["id"]))
            conn.execute("UPDATE jobs SET position = ? WHERE id = ?", (a["position"], b["id"]))
            conn.commit()
            return True

    def delete_job(self, job_id: int, force: bool = False) -> bool:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if row is None:
                return False
            if not force and row["status"] == "printing":
                return False
            conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            conn.commit()
            p = Path(row["file_path"])
            if p.exists():
                try:
                    p.unlink()
                except OSError:
                    pass
            return True

    def next_queued(self) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE status = 'queued' ORDER BY position ASC, id ASC LIMIT 1"
            ).fetchone()
            return dict(row) if row else None

    def active_printing_job(self) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE status IN ('uploading', 'printing') ORDER BY id DESC LIMIT 1"
            ).fetchone()
            return dict(row) if row else None

    def mark_status(self, job_id: int, status: str, error: Optional[str] = None) -> None:
        now = time.time()
        with self._lock, self._connect() as conn:
            if status == "printing":
                conn.execute(
                    "UPDATE jobs SET status = ?, error = ?, started_at = ? WHERE id = ?",
                    (status, error, now, job_id),
                )
            elif status in ("completed", "failed"):
                conn.execute(
                    "UPDATE jobs SET status = ?, error = ?, finished_at = ? WHERE id = ?",
                    (status, error, now, job_id),
                )
            else:
                conn.execute("UPDATE jobs SET status = ?, error = ? WHERE id = ?", (status, error, job_id))
            conn.commit()
