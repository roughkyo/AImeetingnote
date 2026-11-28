from __future__ import annotations

import hashlib
import hmac
import logging
import uuid
from pathlib import Path
from typing import Annotated

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)

from app.config import Settings
from app.db import RecordingRepository
from app.models import (
    HealthResponse,
    JobStatus,
    MinutesMode,
    RecordingJobDetail,
    RecordingListResponse,
    RegenerateRequest,
    RegenerateResponse,
)
from app.services.recording_processor import RecordingProcessor
from app.services.slack_poster import (
    MockSlackPoster,
    SlackPoster,
    SlackPostError,
    SlackWebApiPoster,
)
from app.services.transcriber import (
    GeminiTranscriber,
    MockTranscriber,
    Transcriber,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)

ALLOWED_AUDIO_EXTENSIONS = {
    ".m4a",
    ".mp3",
    ".wav",
    ".ogg",
    ".3gp",
    ".aac",
    ".flac",
    ".webm",
    ".mp4",
}
STREAM_CHUNK_BYTES = 1024 * 1024  # 1 MiB


def _build_transcriber(settings: Settings) -> Transcriber:
    if settings.llm_provider == "gemini":
        return GeminiTranscriber(
            api_key=settings.gemini_api_key,
            model=settings.gemini_model,
        )
    return MockTranscriber()


def _build_slack_poster(settings: Settings) -> SlackPoster:
    if settings.slack_provider == "slack":
        return SlackWebApiPoster(
            bot_token=settings.slack_bot_token,
            channel_id=settings.slack_channel_id,
        )
    return MockSlackPoster(channel_id=settings.slack_channel_id)


def create_app(
    *,
    settings: Settings | None = None,
    transcriber: Transcriber | None = None,
    slack_poster: SlackPoster | None = None,
) -> FastAPI:
    cfg = settings or Settings()
    cfg.temp_upload_dir.mkdir(parents=True, exist_ok=True)
    repo = RecordingRepository(cfg.database_path)
    tx = transcriber or _build_transcriber(cfg)
    sp = slack_poster or _build_slack_poster(cfg)
    processor = RecordingProcessor(
        repo=repo,
        transcriber=tx,
        slack_poster=sp,
        store_transcript=cfg.store_transcript,
    )

    app = FastAPI(
        title="YangphagoAgent Backend",
        version="1.0.0",
        description="Phase 1: Galaxy recording transcription, 3-mode minutes, and Slack publishing.",
    )
    app.state.settings = cfg
    app.state.repo = repo
    app.state.processor = processor

    def verify_api_key(
        x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
    ) -> None:
        if not x_api_key or not hmac.compare_digest(x_api_key, cfg.api_auth_token):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "UNAUTHORIZED", "message": "Invalid or missing X-API-Key"},
            )

    @app.get("/health", response_model=HealthResponse)
    async def health() -> HealthResponse:
        return HealthResponse(
            status="ok",
            version="1.0.0",
            providers={
                "llm_provider": cfg.llm_provider,
                "gemini_model": cfg.gemini_model if cfg.llm_provider == "gemini" else "mock",
                "slack_provider": cfg.slack_provider,
                "slack_channel_id": cfg.slack_channel_id,
                "sync_processing": cfg.sync_processing,
                "store_transcript": cfg.store_transcript,
            },
        )

    @app.post(
        "/api/v1/recordings",
        response_model=RecordingJobDetail,
        status_code=status.HTTP_202_ACCEPTED,
        dependencies=[Depends(verify_api_key)],
    )
    async def upload_recording(
        response: Response,
        background_tasks: BackgroundTasks,
        file: UploadFile = File(...),
        idempotency_key: str = Form(..., min_length=1, max_length=256),
        mode: MinutesMode = Form(default=MinutesMode.STANDARD),
        title: str | None = Form(default=None, max_length=200),
        device_name: str | None = Form(default=None, max_length=100),
        recorded_at: str | None = Form(default=None, max_length=64),
    ) -> RecordingJobDetail:
        original_name = Path(file.filename or "").name
        ext = Path(original_name).suffix.lower()
        if not original_name or ext not in ALLOWED_AUDIO_EXTENSIONS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={
                    "code": "INVALID_AUDIO_FORMAT",
                    "message": f"Unsupported audio extension '{ext or '(none)'}'",
                },
            )

        job_id = uuid.uuid4().hex
        temp_path = cfg.temp_upload_dir / f"{job_id}{ext}"
        hasher = hashlib.sha256()
        total_bytes = 0

        try:
            with temp_path.open("wb") as out_fp:
                while True:
                    chunk = await file.read(STREAM_CHUNK_BYTES)
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > cfg.max_upload_bytes:
                        raise HTTPException(
                            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                            detail={
                                "code": "FILE_TOO_LARGE",
                                "message": f"File exceeds max size of {cfg.max_upload_mb} MB",
                            },
                        )
                    hasher.update(chunk)
                    out_fp.write(chunk)
        except HTTPException:
            RecordingProcessor._safe_unlink(temp_path)
            raise
        except Exception as exc:
            RecordingProcessor._safe_unlink(temp_path)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={"code": "UPLOAD_IO_ERROR", "message": type(exc).__name__},
            ) from exc
        finally:
            await file.close()

        if total_bytes == 0:
            RecordingProcessor._safe_unlink(temp_path)
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "EMPTY_AUDIO_FILE", "message": "Uploaded audio file is empty"},
            )

        job, created_new = repo.create_or_get_by_idempotency(
            job_id=job_id,
            idempotency_key=idempotency_key.strip(),
            filename=original_name,
            mode=mode,
            title=title.strip() if title else None,
            device_name=device_name.strip() if device_name else None,
            recorded_at=recorded_at.strip() if recorded_at else None,
            file_size_bytes=total_bytes,
            file_sha256=hasher.hexdigest(),
        )

        if not created_new:
            RecordingProcessor._safe_unlink(temp_path)
            response.status_code = status.HTTP_200_OK
            return job

        if cfg.sync_processing:
            await processor.process_uploaded_recording(job.job_id, temp_path)
            updated = repo.get_job(job.job_id)
            assert updated is not None
            if updated.status is JobStatus.FAILED:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail={
                        "code": updated.error_code or "PROCESSING_FAILED",
                        "message": updated.error_message or "Recording processing failed",
                        "job_id": updated.job_id,
                    },
                )
            response.status_code = status.HTTP_200_OK
            return updated

        background_tasks.add_task(processor.process_uploaded_recording, job.job_id, temp_path)
        return job

    @app.get(
        "/api/v1/recordings",
        response_model=RecordingListResponse,
        dependencies=[Depends(verify_api_key)],
    )
    async def list_recordings(
        limit: int = Query(default=20, ge=1, le=100),
        status_filter: JobStatus | None = Query(default=None, alias="status"),
    ) -> RecordingListResponse:
        return RecordingListResponse(items=repo.list_jobs(limit=limit, status=status_filter))

    @app.get(
        "/api/v1/recordings/{job_id}",
        response_model=RecordingJobDetail,
        dependencies=[Depends(verify_api_key)],
    )
    async def get_recording(job_id: str) -> RecordingJobDetail:
        job = repo.get_job(job_id)
        if job is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "JOB_NOT_FOUND", "message": f"Job {job_id} not found"},
            )
        return job

    @app.post(
        "/api/v1/recordings/{job_id}/regenerate",
        response_model=RegenerateResponse,
        dependencies=[Depends(verify_api_key)],
    )
    async def regenerate_minutes(
        job_id: str, payload: RegenerateRequest
    ) -> RegenerateResponse:
        try:
            return await processor.regenerate_mode(
                job_id,
                mode=payload.mode,
                post_to_slack=payload.post_to_slack,
            )
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "JOB_NOT_FOUND", "message": f"Job {job_id} not found"},
            ) from exc
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "MINUTES_NOT_READY", "message": "Minutes are not ready yet"},
            ) from exc
        except SlackPostError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail={"code": "SLACK_POST_FAILED", "message": str(exc)},
            ) from exc

    @app.post(
        "/api/v1/recordings/{job_id}/retry",
        response_model=RecordingJobDetail,
        status_code=status.HTTP_202_ACCEPTED,
        dependencies=[Depends(verify_api_key)],
    )
    async def retry_recording(
        job_id: str, background_tasks: BackgroundTasks
    ) -> RecordingJobDetail:
        job = repo.get_job(job_id)
        if job is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "JOB_NOT_FOUND", "message": f"Job {job_id} not found"},
            )
        if job.status is JobStatus.COMPLETED:
            return job
        if job.transcript is None or job.minutes is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "AUDIO_REUPLOAD_REQUIRED",
                    "message": "Temporary audio was deleted after failure; re-upload with a new idempotency key.",
                },
            )
        background_tasks.add_task(processor.post_job_to_slack, job.job_id)
        return job

    return app


app = create_app()
