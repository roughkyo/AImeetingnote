from __future__ import annotations

import logging
from pathlib import Path

from app.db import RecordingRepository
from app.models import (
    JobStatus,
    MinutesBundle,
    RegenerateResponse,
    SingleMinutesMode,
)
from app.services.formatter import render_minutes_markdown
from app.services.slack_poster import SlackPoster, SlackPostError
from app.services.transcriber import Transcriber, TranscriberError

logger = logging.getLogger(__name__)


class RecordingProcessor:
    """Coordinates transcription, 3-mode minutes generation, Slack posting, and temp cleanup."""

    def __init__(
        self,
        *,
        repo: RecordingRepository,
        transcriber: Transcriber,
        slack_poster: SlackPoster,
        store_transcript: bool = True,
    ) -> None:
        self.repo = repo
        self.transcriber = transcriber
        self.slack_poster = slack_poster
        self.store_transcript = store_transcript

    async def process_uploaded_recording(self, job_id: str, temp_audio_path: Path) -> None:
        job = self.repo.get_job(job_id)
        if job is None:
            self._safe_unlink(temp_audio_path)
            return

        try:
            self.repo.update_status(job_id, JobStatus.TRANSCRIBING)
            bundle = await self.transcriber.transcribe_and_summarize(
                temp_audio_path, title_hint=job.title or Path(job.filename).stem
            )
            self.repo.update_status(job_id, JobStatus.SUMMARIZING)
            resolved_title = job.title or bundle.minutes.standard.title or Path(job.filename).stem
            self.repo.save_transcription_result(
                job_id,
                transcript=bundle.transcript if self.store_transcript else None,
                duration_hint=bundle.duration_hint,
                minutes=bundle.minutes if self.store_transcript else None,
                resolved_title=resolved_title,
            )
        except TranscriberError as exc:
            logger.warning("Job %s transcription error: %s", job_id, exc)
            self.repo.update_status(
                job_id,
                JobStatus.FAILED,
                error_code="TRANSCRIPTION_FAILED",
                error_message=str(exc),
            )
            return
        except Exception as exc:
            logger.warning("Job %s unexpected transcription error: %s", job_id, type(exc).__name__)
            self.repo.update_status(
                job_id,
                JobStatus.FAILED,
                error_code="TRANSCRIPTION_ERROR",
                error_message=type(exc).__name__,
            )
            return
        finally:
            self._safe_unlink(temp_audio_path)

        await self.post_job_to_slack(
            job_id,
            in_memory_minutes=bundle.minutes,
            in_memory_transcript=bundle.transcript,
            in_memory_duration=bundle.duration_hint,
        )

    async def post_job_to_slack(
        self,
        job_id: str,
        *,
        in_memory_minutes: MinutesBundle | None = None,
        in_memory_transcript: str | None = None,
        in_memory_duration: str | None = None,
    ) -> None:
        job = self.repo.get_job(job_id)
        if job is None:
            return
        minutes = in_memory_minutes or job.minutes
        transcript = in_memory_transcript if in_memory_transcript is not None else job.transcript
        if minutes is None or transcript is None:
            return
        if job.status in (JobStatus.COMPLETED, JobStatus.POSTING_SLACK) and (
            job.status is JobStatus.POSTING_SLACK or job.slack_message_ts
        ):
            return

        self.repo.update_status(job_id, JobStatus.POSTING_SLACK)
        try:
            slack_res = await self.slack_poster.post_recording_minutes(
                job_id=job.job_id,
                title=job.title or minutes.standard.title or Path(job.filename).stem,
                mode=job.mode,
                minutes=minutes,
                transcript=transcript,
                recorded_at=job.recorded_at,
                device_name=job.device_name,
                duration_hint=in_memory_duration or job.duration_hint,
            )
            self.repo.save_slack_result(
                job_id,
                channel_id=slack_res.channel_id,
                message_ts=slack_res.message_ts,
                permalink=slack_res.permalink,
            )
        except SlackPostError as exc:
            logger.warning("Job %s Slack post error: %s", job_id, exc)
            self.repo.update_status(
                job_id,
                JobStatus.FAILED,
                error_code="SLACK_POST_FAILED",
                error_message=str(exc),
            )
        except Exception as exc:
            logger.warning("Job %s unexpected Slack error: %s", job_id, type(exc).__name__)
            self.repo.update_status(
                job_id,
                JobStatus.FAILED,
                error_code="SLACK_POST_ERROR",
                error_message=type(exc).__name__,
            )

    async def regenerate_mode(
        self, job_id: str, *, mode: SingleMinutesMode, post_to_slack: bool
    ) -> RegenerateResponse:
        job = self.repo.get_job(job_id)
        if job is None:
            raise LookupError("JOB_NOT_FOUND")
        if job.minutes is None:
            raise ValueError("MINUTES_NOT_READY")

        md = render_minutes_markdown(job.minutes, mode)
        slack_res = None
        if post_to_slack:
            slack_res = await self.slack_poster.post_single_mode(
                job_id=job.job_id,
                title=job.title or job.minutes.standard.title or Path(job.filename).stem,
                mode=mode,
                minutes_markdown=md,
                thread_ts=job.slack_message_ts,
            )
        return RegenerateResponse(
            job_id=job.job_id,
            mode=mode,
            minutes_markdown=md,
            slack_result=slack_res,
        )

    @staticmethod
    def _safe_unlink(path: Path) -> None:
        try:
            if path.exists():
                path.unlink()
        except OSError:
            logger.warning("Failed to remove temporary audio file: %s", path.name)
