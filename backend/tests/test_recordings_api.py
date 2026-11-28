from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.models import JobStatus, MinutesMode, SingleMinutesMode, SlackPostResult
from app.services.slack_poster import MockSlackPoster, SlackPostError
from app.services.transcriber import MockTranscriber, TranscriberError


class FailingTranscriber:
    async def transcribe_and_summarize(self, audio_path: Path, *, title_hint: str | None = None):
        raise TranscriberError("simulated gemini outage")


class FlakySlackPoster(MockSlackPoster):
    def __init__(self, *, fail_times: int = 1) -> None:
        super().__init__(channel_id="YOUR_SLACK_CHANNEL_ID")
        self.remaining_failures = fail_times

    async def post_recording_minutes(self, **kwargs) -> SlackPostResult:
        if self.remaining_failures > 0:
            self.remaining_failures -= 1
            raise SlackPostError("simulated slack timeout")
        return await super().post_recording_minutes(**kwargs)


def _make_settings(tmp_path: Path, *, max_upload_mb: int = 10) -> Settings:
    return Settings(
        api_auth_token="test-secret-token-1234",
        llm_provider="mock",
        slack_provider="mock",
        slack_channel_id="YOUR_SLACK_CHANNEL_ID",
        max_upload_mb=max_upload_mb,
        database_path=tmp_path / "test.db",
        temp_upload_dir=tmp_path / "tmp_uploads",
    )


HEADERS = {"X-API-Key": "test-secret-token-1234"}


def test_health_endpoint_no_auth(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    client = TestClient(app)
    res = client.get("/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["providers"]["slack_channel_id"] == "YOUR_SLACK_CHANNEL_ID"


def test_auth_required_on_protected_endpoints(tmp_path: Path) -> None:
    app = create_app(settings=_make_settings(tmp_path))
    client = TestClient(app)
    assert client.get("/api/v1/recordings").status_code == 401
    assert client.get("/api/v1/recordings", headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.get("/api/v1/recordings", headers=HEADERS).status_code == 200


def test_rejects_invalid_extension_and_empty_file(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(settings=settings)
    client = TestClient(app)

    bad_ext = client.post(
        "/api/v1/recordings",
        headers=HEADERS,
        files={"file": ("notes.txt", b"hello", "text/plain")},
        data={"idempotency_key": "k-bad-ext"},
    )
    assert bad_ext.status_code == 400
    assert bad_ext.json()["detail"]["code"] == "INVALID_AUDIO_FORMAT"

    empty = client.post(
        "/api/v1/recordings",
        headers=HEADERS,
        files={"file": ("voice.m4a", b"", "audio/mp4")},
        data={"idempotency_key": "k-empty"},
    )
    assert empty.status_code == 400
    assert empty.json()["detail"]["code"] == "EMPTY_AUDIO_FILE"
    assert list(settings.temp_upload_dir.iterdir()) == []


@pytest.mark.parametrize("mode", [m.value for m in MinutesMode])
def test_e2e_recording_all_modes_and_temp_cleanup(tmp_path: Path, mode: str) -> None:
    settings = _make_settings(tmp_path)
    slack = MockSlackPoster(channel_id="YOUR_SLACK_CHANNEL_ID")
    app = create_app(settings=settings, transcriber=MockTranscriber(), slack_poster=slack)
    client = TestClient(app)

    res = client.post(
        "/api/v1/recordings",
        headers=HEADERS,
        files={"file": ("20261128_meeting.m4a", b"FAKE-M4A-DATA-12345", "audio/mp4")},
        data={
            "idempotency_key": f"uri://101|size=19|mode={mode}",
            "mode": mode,
            "title": "교무 회의",
            "device_name": "Galaxy Z Flip6",
            "recorded_at": "2026-11-28T14:00:00+09:00",
        },
    )
    assert res.status_code == 202
    job_id = res.json()["job_id"]

    detail = client.get(f"/api/v1/recordings/{job_id}", headers=HEADERS)
    assert detail.status_code == 200
    data = detail.json()
    assert data["status"] == JobStatus.COMPLETED.value
    assert data["transcript"]
    assert data["minutes"]["detailed"]["title"] == "교무 회의"
    assert data["minutes"]["standard"]["summary_3lines"]
    assert data["minutes"]["brief"]["one_line_summary"]
    assert data["slack_message_ts"]

    # Mode 'all' posts main(standard) + detailed thread + brief thread + transcript thread
    expected_msgs = 4 if mode == "all" else 2
    assert len(slack.posted_messages) == expected_msgs
    assert slack.posted_messages[0]["channel"] == "YOUR_SLACK_CHANNEL_ID"
    assert slack.posted_messages[0]["thread_ts"] is None

    # Temporary audio must be completely cleaned up (T03)
    assert list(settings.temp_upload_dir.iterdir()) == []


def test_idempotency_prevents_duplicate_slack_posts(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    slack = MockSlackPoster(channel_id="YOUR_SLACK_CHANNEL_ID")
    app = create_app(settings=settings, transcriber=MockTranscriber(), slack_poster=slack)
    client = TestClient(app)

    payload = {
        "idempotency_key": "content://media/audio/42|size=1024|mod=999999",
        "mode": "standard",
        "title": "중복 테스트",
    }
    r1 = client.post(
        "/api/v1/recordings",
        headers=HEADERS,
        files={"file": ("dup.m4a", b"AUDIO-BYTES", "audio/mp4")},
        data=payload,
    )
    assert r1.status_code == 202
    first_count = len(slack.posted_messages)

    r2 = client.post(
        "/api/v1/recordings",
        headers=HEADERS,
        files={"file": ("dup.m4a", b"AUDIO-BYTES", "audio/mp4")},
        data=payload,
    )
    assert r2.status_code == 200
    assert r2.json()["job_id"] == r1.json()["job_id"]
    assert len(slack.posted_messages) == first_count
    assert list(settings.temp_upload_dir.iterdir()) == []


def test_long_transcript_chunks_into_multiple_thread_replies(tmp_path: Path) -> None:
    long_text = "\n".join(f"[화자 1] 긴 회의 발화 문장 번호 {i} 입니다." for i in range(400))
    slack = MockSlackPoster(channel_id="YOUR_SLACK_CHANNEL_ID")
    app = create_app(
        settings=_make_settings(tmp_path),
        transcriber=MockTranscriber(transcript_override=long_text),
        slack_poster=slack,
    )
    client = TestClient(app)

    res = client.post(
        "/api/v1/recordings",
        headers=HEADERS,
        files={"file": ("long.m4a", b"LONG-AUDIO", "audio/mp4")},
        data={"idempotency_key": "k-long", "mode": "brief"},
    )
    assert res.status_code == 202
    assert len(slack.posted_messages) >= 4  # 1 main + >=3 transcript thread chunks
    for msg in slack.posted_messages[1:]:
        assert msg["thread_ts"] == slack.posted_messages[0]["ts"]
        assert len(msg["text"]) <= 3600


def test_regenerate_other_mode_from_stored_minutes(tmp_path: Path) -> None:
    slack = MockSlackPoster(channel_id="YOUR_SLACK_CHANNEL_ID")
    app = create_app(
        settings=_make_settings(tmp_path),
        transcriber=MockTranscriber(),
        slack_poster=slack,
    )
    client = TestClient(app)

    r = client.post(
        "/api/v1/recordings",
        headers=HEADERS,
        files={"file": ("regen.m4a", b"BYTES", "audio/mp4")},
        data={"idempotency_key": "k-regen", "mode": "brief"},
    )
    job_id = r.json()["job_id"]
    before_posts = len(slack.posted_messages)

    regen = client.post(
        f"/api/v1/recordings/{job_id}/regenerate",
        headers=HEADERS,
        json={"mode": SingleMinutesMode.DETAILED.value, "post_to_slack": True},
    )
    assert regen.status_code == 200
    body = regen.json()
    assert body["mode"] == "detailed"
    assert "*안건별 상세 논의*" in body["minutes_markdown"]
    assert body["slack_result"]["channel_id"] == "YOUR_SLACK_CHANNEL_ID"
    assert len(slack.posted_messages) == before_posts + 1


def test_transcription_failure_cleans_temp_and_retry_requires_reupload(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(
        settings=settings,
        transcriber=FailingTranscriber(),
        slack_poster=MockSlackPoster(),
    )
    client = TestClient(app)

    r = client.post(
        "/api/v1/recordings",
        headers=HEADERS,
        files={"file": ("fail.m4a", b"BYTES", "audio/mp4")},
        data={"idempotency_key": "k-fail-tx"},
    )
    job_id = r.json()["job_id"]
    detail = client.get(f"/api/v1/recordings/{job_id}", headers=HEADERS).json()
    assert detail["status"] == JobStatus.FAILED.value
    assert detail["error_code"] == "TRANSCRIPTION_FAILED"
    assert list(settings.temp_upload_dir.iterdir()) == []

    retry = client.post(f"/api/v1/recordings/{job_id}/retry", headers=HEADERS)
    assert retry.status_code == 409
    assert retry.json()["detail"]["code"] == "AUDIO_REUPLOAD_REQUIRED"


def test_slack_failure_can_recover_via_retry_without_retranscription(tmp_path: Path) -> None:
    flaky_slack = FlakySlackPoster(fail_times=1)
    app = create_app(
        settings=_make_settings(tmp_path),
        transcriber=MockTranscriber(),
        slack_poster=flaky_slack,
    )
    client = TestClient(app)

    r = client.post(
        "/api/v1/recordings",
        headers=HEADERS,
        files={"file": ("flaky.m4a", b"BYTES", "audio/mp4")},
        data={"idempotency_key": "k-flaky-slack"},
    )
    job_id = r.json()["job_id"]
    failed = client.get(f"/api/v1/recordings/{job_id}", headers=HEADERS).json()
    assert failed["status"] == JobStatus.FAILED.value
    assert failed["error_code"] == "SLACK_POST_FAILED"
    assert failed["transcript"] is not None

    retry = client.post(f"/api/v1/recordings/{job_id}/retry", headers=HEADERS)
    assert retry.status_code == 202
    recovered = client.get(f"/api/v1/recordings/{job_id}", headers=HEADERS).json()
    assert recovered["status"] == JobStatus.COMPLETED.value
    assert recovered["slack_message_ts"] is not None
    assert len(flaky_slack.posted_messages) == 2


def test_rejects_oversized_file_413_and_cleans_temp(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, max_upload_mb=1)
    app = create_app(settings=settings)
    client = TestClient(app)

    oversized = b"x" * (1024 * 1024 + 128)
    res = client.post(
        "/api/v1/recordings",
        headers=HEADERS,
        files={"file": ("huge.m4a", oversized, "audio/mp4")},
        data={"idempotency_key": "k-huge"},
    )
    assert res.status_code == 413
    assert res.json()["detail"]["code"] == "FILE_TOO_LARGE"
    assert list(settings.temp_upload_dir.iterdir()) == []


def test_list_recordings_with_status_filter(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(
        settings=settings,
        transcriber=MockTranscriber(),
        slack_poster=MockSlackPoster(),
    )
    client = TestClient(app)

    client.post(
        "/api/v1/recordings",
        headers=HEADERS,
        files={"file": ("one.m4a", b"DATA1", "audio/mp4")},
        data={"idempotency_key": "k-list-1", "mode": "brief"},
    )
    listed = client.get("/api/v1/recordings?status=COMPLETED", headers=HEADERS)
    assert listed.status_code == 200
    assert len(listed.json()["items"]) == 1

    failed_only = client.get("/api/v1/recordings?status=FAILED", headers=HEADERS)
    assert failed_only.status_code == 200
    assert failed_only.json()["items"] == []


def test_reupload_same_idempotency_key_recovers_failed_transcription(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    slack = MockSlackPoster(channel_id="YOUR_SLACK_CHANNEL_ID")

    app_fail = create_app(
        settings=settings,
        transcriber=FailingTranscriber(),
        slack_poster=slack,
    )
    client_fail = TestClient(app_fail)
    r1 = client_fail.post(
        "/api/v1/recordings",
        headers=HEADERS,
        files={"file": ("recover.m4a", b"AUDIO", "audio/mp4")},
        data={"idempotency_key": "k-recover-same-key", "mode": "standard"},
    )
    job_id = r1.json()["job_id"]
    assert client_fail.get(f"/api/v1/recordings/{job_id}", headers=HEADERS).json()["status"] == "FAILED"

    app_ok = create_app(
        settings=settings,
        transcriber=MockTranscriber(),
        slack_poster=slack,
    )
    client_ok = TestClient(app_ok)
    r2 = client_ok.post(
        "/api/v1/recordings",
        headers=HEADERS,
        files={"file": ("recover.m4a", b"AUDIO", "audio/mp4")},
        data={"idempotency_key": "k-recover-same-key", "mode": "standard"},
    )
    assert r2.status_code == 202
    assert r2.json()["job_id"] == job_id
    recovered = client_ok.get(f"/api/v1/recordings/{job_id}", headers=HEADERS).json()
    assert recovered["status"] == JobStatus.COMPLETED.value
    assert len(slack.posted_messages) == 2
    assert list(settings.temp_upload_dir.iterdir()) == []


def test_cloud_run_sync_zero_retention_mode(tmp_path: Path) -> None:
    settings = Settings(
        api_auth_token="test-secret-token-1234",
        llm_provider="mock",
        slack_provider="mock",
        slack_channel_id="YOUR_SLACK_CHANNEL_ID",
        sync_processing=True,
        store_transcript=False,
        database_path=tmp_path / "cloudrun.db",
        temp_upload_dir=tmp_path / "tmp_uploads",
    )
    slack = MockSlackPoster(channel_id="YOUR_SLACK_CHANNEL_ID")
    app = create_app(settings=settings, transcriber=MockTranscriber(), slack_poster=slack)
    client = TestClient(app)

    res = client.post(
        "/api/v1/recordings",
        headers=HEADERS,
        files={"file": ("cloudrun_test.m4a", b"AUDIO-BYTES", "audio/mp4")},
        data={"idempotency_key": "k-cloudrun-1", "mode": "all", "title": "클라우드런 무저장"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == JobStatus.COMPLETED.value
    assert body["slack_message_ts"] is not None
    # Zero-retention: DB must NOT store transcript or minutes text
    assert body["transcript"] is None
    assert body["minutes"] is None
    # Slack still received full 3-mode minutes + transcript thread
    assert len(slack.posted_messages) == 4
    assert list(settings.temp_upload_dir.iterdir()) == []

    # Regenerate cleanly returns 409 because transcript is intentionally not retained
    regen = client.post(
        f"/api/v1/recordings/{body['job_id']}/regenerate",
        headers=HEADERS,
        json={"mode": "brief", "post_to_slack": True},
    )
    assert regen.status_code == 409


def test_cloud_run_sync_failure_returns_502_and_recovers_on_retry(tmp_path: Path) -> None:
    settings = Settings(
        api_auth_token="test-secret-token-1234",
        llm_provider="mock",
        slack_provider="mock",
        slack_channel_id="YOUR_SLACK_CHANNEL_ID",
        sync_processing=True,
        store_transcript=False,
        database_path=tmp_path / "cloudrun_fail.db",
        temp_upload_dir=tmp_path / "tmp_uploads",
    )
    slack = MockSlackPoster(channel_id="YOUR_SLACK_CHANNEL_ID")

    client_fail = TestClient(
        create_app(settings=settings, transcriber=FailingTranscriber(), slack_poster=slack)
    )
    r1 = client_fail.post(
        "/api/v1/recordings",
        headers=HEADERS,
        files={"file": ("retry.m4a", b"AUDIO", "audio/mp4")},
        data={"idempotency_key": "k-cloudrun-retry", "mode": "standard"},
    )
    assert r1.status_code == 502
    assert r1.json()["detail"]["code"] == "TRANSCRIPTION_FAILED"
    assert list(settings.temp_upload_dir.iterdir()) == []

    client_ok = TestClient(
        create_app(settings=settings, transcriber=MockTranscriber(), slack_poster=slack)
    )
    r2 = client_ok.post(
        "/api/v1/recordings",
        headers=HEADERS,
        files={"file": ("retry.m4a", b"AUDIO", "audio/mp4")},
        data={"idempotency_key": "k-cloudrun-retry", "mode": "standard"},
    )
    assert r2.status_code == 200
    assert r2.json()["status"] == JobStatus.COMPLETED.value
    assert r2.json()["transcript"] is None
    assert len(slack.posted_messages) == 2


def test_resolve_audio_mime_type_without_os_mime_db() -> None:
    from app.services.transcriber import resolve_audio_mime_type

    assert resolve_audio_mime_type(Path("interview.m4a")) == "audio/mp4"
    assert resolve_audio_mime_type(Path("VOICE.M4A")) == "audio/mp4"
    assert resolve_audio_mime_type(Path("clip.mp3")) == "audio/mpeg"
    assert resolve_audio_mime_type(Path("clip.wav")) == "audio/wav"
    assert resolve_audio_mime_type(Path("clip.3gp")) == "audio/3gpp"




