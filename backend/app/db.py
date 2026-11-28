from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.models import (
    JobStatus,
    MinutesBundle,
    MinutesMode,
    RecordingJobDetail,
    RecordingJobSummary,
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class RecordingRepository:
    """Thread-safe SQLite store for Phase 1 recording jobs and idempotency keys."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS recordings (
                    job_id TEXT PRIMARY KEY,
                    idempotency_key TEXT UNIQUE NOT NULL,
                    filename TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    status TEXT NOT NULL,
                    title TEXT,
                    device_name TEXT,
                    recorded_at TEXT,
                    file_size_bytes INTEGER NOT NULL,
                    file_sha256 TEXT NOT NULL,
                    transcript TEXT,
                    duration_hint TEXT,
                    minutes_json TEXT,
                    slack_channel_id TEXT,
                    slack_message_ts TEXT,
                    slack_permalink TEXT,
                    error_code TEXT,
                    error_message TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_recordings_created_at ON recordings (created_at DESC)"
            )
            conn.commit()

    def create_or_get_by_idempotency(
        self,
        *,
        job_id: str,
        idempotency_key: str,
        filename: str,
        mode: MinutesMode,
        title: str | None,
        device_name: str | None,
        recorded_at: str | None,
        file_size_bytes: int,
        file_sha256: str,
    ) -> tuple[RecordingJobDetail, bool]:
        """Atomically insert a new job or return existing job for the same idempotency_key.

        Returns (job, created_new).
        """
        now = utc_now_iso()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM recordings WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if row is not None:
                existing = self._row_to_detail(row)
                if existing.status is JobStatus.FAILED and existing.transcript is None:
                    conn.execute(
                        """
                        UPDATE recordings
                        SET filename = ?, mode = ?, status = ?,
                            title = COALESCE(?, title),
                            device_name = COALESCE(?, device_name),
                            recorded_at = COALESCE(?, recorded_at),
                            file_size_bytes = ?, file_sha256 = ?,
                            error_code = NULL, error_message = NULL,
                            updated_at = ?
                        WHERE job_id = ?
                        """,
                        (
                            filename,
                            mode.value,
                            JobStatus.QUEUED.value,
                            title,
                            device_name,
                            recorded_at,
                            file_size_bytes,
                            file_sha256,
                            now,
                            existing.job_id,
                        ),
                    )
                    conn.commit()
                    requeued = conn.execute(
                        "SELECT * FROM recordings WHERE job_id = ?", (existing.job_id,)
                    ).fetchone()
                    assert requeued is not None
                    return self._row_to_detail(requeued), True
                return existing, False

            conn.execute(
                """
                INSERT INTO recordings (
                    job_id, idempotency_key, filename, mode, status,
                    title, device_name, recorded_at, file_size_bytes, file_sha256,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    idempotency_key,
                    filename,
                    mode.value,
                    JobStatus.QUEUED.value,
                    title,
                    device_name,
                    recorded_at,
                    file_size_bytes,
                    file_sha256,
                    now,
                    now,
                ),
            )
            conn.commit()
            created = conn.execute(
                "SELECT * FROM recordings WHERE job_id = ?", (job_id,)
            ).fetchone()
            assert created is not None
            return self._row_to_detail(created), True

    def get_job(self, job_id: str) -> RecordingJobDetail | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM recordings WHERE job_id = ?", (job_id,)
            ).fetchone()
            return self._row_to_detail(row) if row is not None else None

    def list_jobs(
        self, *, limit: int = 20, status: JobStatus | None = None
    ) -> list[RecordingJobSummary]:
        with self._lock, self._connect() as conn:
            if status is not None:
                rows = conn.execute(
                    "SELECT * FROM recordings WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status.value, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM recordings ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [self._row_to_summary(row) for row in rows]

    def update_status(
        self,
        job_id: str,
        status: JobStatus,
        *,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE recordings
                SET status = ?, error_code = ?, error_message = ?, updated_at = ?
                WHERE job_id = ?
                """,
                (status.value, error_code, error_message, utc_now_iso(), job_id),
            )
            conn.commit()

    def save_transcription_result(
        self,
        job_id: str,
        *,
        transcript: str | None,
        duration_hint: str,
        minutes: MinutesBundle | None,
        resolved_title: str | None = None,
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE recordings
                SET transcript = ?,
                    duration_hint = ?,
                    minutes_json = ?,
                    title = COALESCE(NULLIF(title, ''), ?),
                    updated_at = ?
                WHERE job_id = ?
                """,
                (
                    transcript,
                    duration_hint,
                    minutes.model_dump_json() if minutes is not None else None,
                    resolved_title,
                    utc_now_iso(),
                    job_id,
                ),
            )
            conn.commit()

    def save_slack_result(
        self,
        job_id: str,
        *,
        channel_id: str,
        message_ts: str,
        permalink: str | None,
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE recordings
                SET slack_channel_id = ?,
                    slack_message_ts = ?,
                    slack_permalink = ?,
                    status = ?,
                    error_code = NULL,
                    error_message = NULL,
                    updated_at = ?
                WHERE job_id = ?
                """,
                (
                    channel_id,
                    message_ts,
                    permalink,
                    JobStatus.COMPLETED.value,
                    utc_now_iso(),
                    job_id,
                ),
            )
            conn.commit()

    def _row_to_summary(self, row: sqlite3.Row) -> RecordingJobSummary:
        return RecordingJobSummary(
            job_id=row["job_id"],
            idempotency_key=row["idempotency_key"],
            filename=row["filename"],
            mode=MinutesMode(row["mode"]),
            status=JobStatus(row["status"]),
            title=row["title"],
            device_name=row["device_name"],
            recorded_at=row["recorded_at"],
            file_size_bytes=row["file_size_bytes"],
            slack_message_ts=row["slack_message_ts"],
            slack_permalink=row["slack_permalink"],
            error_code=row["error_code"],
            error_message=row["error_message"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _row_to_detail(self, row: sqlite3.Row) -> RecordingJobDetail:
        minutes_raw = row["minutes_json"]
        minutes_obj: MinutesBundle | None = None
        if minutes_raw:
            minutes_obj = MinutesBundle.model_validate(json.loads(minutes_raw))
        summary = self._row_to_summary(row)
        data: dict[str, Any] = summary.model_dump()
        data.update(
            {
                "file_sha256": row["file_sha256"],
                "transcript": row["transcript"],
                "duration_hint": row["duration_hint"],
                "minutes": minutes_obj,
            }
        )
        return RecordingJobDetail.model_validate(data)
