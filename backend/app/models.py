from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class MinutesMode(str, Enum):
    DETAILED = "detailed"
    STANDARD = "standard"
    BRIEF = "brief"
    ALL = "all"


class SingleMinutesMode(str, Enum):
    DETAILED = "detailed"
    STANDARD = "standard"
    BRIEF = "brief"


class JobStatus(str, Enum):
    QUEUED = "QUEUED"
    TRANSCRIBING = "TRANSCRIBING"
    SUMMARIZING = "SUMMARIZING"
    POSTING_SLACK = "POSTING_SLACK"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class AgendaDetail(BaseModel):
    topic: str
    discussion: str
    evidence: str = ""


class ActionItem(BaseModel):
    owner: str = "미정"
    task: str
    due: str = "미정"


class DetailedMinutes(BaseModel):
    title: str
    overview: str
    agenda_details: list[AgendaDetail] = Field(default_factory=list)
    decisions: list[str] = Field(default_factory=list)
    action_items: list[ActionItem] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)


class StandardMinutes(BaseModel):
    title: str
    summary_3lines: list[str] = Field(default_factory=list)
    key_points: list[str] = Field(default_factory=list)
    decisions: list[str] = Field(default_factory=list)
    action_items: list[str] = Field(default_factory=list)


class BriefMinutes(BaseModel):
    title: str
    one_line_summary: str
    bullets: list[str] = Field(default_factory=list)
    next_action: str = "없음"


class MinutesBundle(BaseModel):
    detailed: DetailedMinutes
    standard: StandardMinutes
    brief: BriefMinutes


class TranscriptionBundle(BaseModel):
    transcript: str
    duration_hint: str = ""
    minutes: MinutesBundle


class SlackPostResult(BaseModel):
    channel_id: str
    message_ts: str
    thread_reply_count: int = 0
    permalink: str | None = None


class RecordingJobSummary(BaseModel):
    job_id: str
    idempotency_key: str
    filename: str
    mode: MinutesMode
    status: JobStatus
    title: str | None = None
    device_name: str | None = None
    recorded_at: str | None = None
    file_size_bytes: int
    slack_message_ts: str | None = None
    slack_permalink: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    created_at: str
    updated_at: str


class RecordingJobDetail(RecordingJobSummary):
    file_sha256: str
    transcript: str | None = None
    duration_hint: str | None = None
    minutes: MinutesBundle | None = None


class RecordingListResponse(BaseModel):
    items: list[RecordingJobSummary]


class RegenerateRequest(BaseModel):
    mode: SingleMinutesMode
    post_to_slack: bool = True


class RegenerateResponse(BaseModel):
    job_id: str
    mode: SingleMinutesMode
    minutes_markdown: str
    slack_result: SlackPostResult | None = None


class HealthResponse(BaseModel):
    status: str
    version: str
    providers: dict[str, Any]
