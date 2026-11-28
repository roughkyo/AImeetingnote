from __future__ import annotations

import logging
import time
from typing import Any, Protocol

import httpx

from app.models import (
    MinutesBundle,
    MinutesMode,
    SingleMinutesMode,
    SlackPostResult,
)
from app.services.formatter import (
    MODE_LABELS,
    render_minutes_markdown,
    split_text_chunks,
)

logger = logging.getLogger(__name__)


class SlackPostError(RuntimeError):
    """Raised when posting to Slack fails."""


class SlackPoster(Protocol):
    async def post_recording_minutes(
        self,
        *,
        job_id: str,
        title: str,
        mode: MinutesMode,
        minutes: MinutesBundle,
        transcript: str,
        recorded_at: str | None = None,
        device_name: str | None = None,
        duration_hint: str | None = None,
    ) -> SlackPostResult: ...

    async def post_single_mode(
        self,
        *,
        job_id: str,
        title: str,
        mode: SingleMinutesMode,
        minutes_markdown: str,
        thread_ts: str | None = None,
    ) -> SlackPostResult: ...


def _build_main_message(
    *,
    job_id: str,
    title: str,
    primary_mode: SingleMinutesMode,
    minutes: MinutesBundle,
    recorded_at: str | None,
    device_name: str | None,
    duration_hint: str | None,
    is_all_mode: bool,
) -> str:
    mode_tag = "전체(기본+상세/약식 스레드)" if is_all_mode else MODE_LABELS[primary_mode]
    meta_parts = [f"작업 ID: `{job_id}`"]
    if device_name:
        meta_parts.append(f"기기: {device_name}")
    if recorded_at:
        meta_parts.append(f"녹음 시각: {recorded_at}")
    if duration_hint:
        meta_parts.append(f"길이: {duration_hint}")

    body = render_minutes_markdown(minutes, primary_mode)
    return (
        f":studio_microphone: *[회의록 · {mode_tag}] {title}*\n"
        f"_{' | '.join(meta_parts)}_\n\n"
        f"{body}\n\n"
        f"_전체 전사본은 이 메시지의 스레드에 첨부되었습니다._"
    )


def _build_thread_messages(
    *,
    mode: MinutesMode,
    minutes: MinutesBundle,
    transcript: str,
) -> list[str]:
    replies: list[str] = []

    if mode is MinutesMode.ALL:
        detailed_md = render_minutes_markdown(minutes, SingleMinutesMode.DETAILED)
        brief_md = render_minutes_markdown(minutes, SingleMinutesMode.BRIEF)
        replies.append(f":page_facing_up: *[상세 회의록]*\n\n{detailed_md}")
        replies.append(f":zap: *[약식 회의록]*\n\n{brief_md}")

    chunks = split_text_chunks(transcript, max_chars=3400)
    total = len(chunks)
    for idx, chunk in enumerate(chunks, start=1):
        prefix = f":memo: *전체 전사본 ({idx}/{total})*" if total > 1 else ":memo: *전체 전사본*"
        replies.append(f"{prefix}\n\n{chunk}")
    return replies


class MockSlackPoster:
    """In-memory Slack poster for tests and offline dry runs."""

    def __init__(self, channel_id: str = "YOUR_SLACK_CHANNEL_ID") -> None:
        self.channel_id = channel_id
        self.posted_messages: list[dict[str, Any]] = []

    async def post_recording_minutes(
        self,
        *,
        job_id: str,
        title: str,
        mode: MinutesMode,
        minutes: MinutesBundle,
        transcript: str,
        recorded_at: str | None = None,
        device_name: str | None = None,
        duration_hint: str | None = None,
    ) -> SlackPostResult:
        primary_mode = (
            SingleMinutesMode.STANDARD
            if mode is MinutesMode.ALL
            else SingleMinutesMode(mode.value)
        )
        main_text = _build_main_message(
            job_id=job_id,
            title=title,
            primary_mode=primary_mode,
            minutes=minutes,
            recorded_at=recorded_at,
            device_name=device_name,
            duration_hint=duration_hint,
            is_all_mode=(mode is MinutesMode.ALL),
        )
        ts = f"{time.time():.6f}"
        self.posted_messages.append(
            {"channel": self.channel_id, "text": main_text, "thread_ts": None, "ts": ts}
        )
        replies = _build_thread_messages(mode=mode, minutes=minutes, transcript=transcript)
        for reply in replies:
            self.posted_messages.append(
                {
                    "channel": self.channel_id,
                    "text": reply,
                    "thread_ts": ts,
                    "ts": f"{time.time():.6f}",
                }
            )
        return SlackPostResult(
            channel_id=self.channel_id,
            message_ts=ts,
            thread_reply_count=len(replies),
            permalink=f"https://app.slack.com/client/YOUR_WORKSPACE_ID/{self.channel_id}/p{ts.replace('.', '')}",
        )

    async def post_single_mode(
        self,
        *,
        job_id: str,
        title: str,
        mode: SingleMinutesMode,
        minutes_markdown: str,
        thread_ts: str | None = None,
    ) -> SlackPostResult:
        ts = f"{time.time():.6f}"
        text = (
            f":arrows_counterclockwise: *[회의록 재생성 · {MODE_LABELS[mode]}] {title}*\n"
            f"_작업 ID: `{job_id}`_\n\n{minutes_markdown}"
        )
        self.posted_messages.append(
            {"channel": self.channel_id, "text": text, "thread_ts": thread_ts, "ts": ts}
        )
        return SlackPostResult(
            channel_id=self.channel_id,
            message_ts=ts,
            thread_reply_count=0,
            permalink=f"https://app.slack.com/client/YOUR_WORKSPACE_ID/{self.channel_id}/p{ts.replace('.', '')}",
        )


class SlackWebApiPoster:
    """Slack Web API poster using Bot Token (chat.postMessage + chat.getPermalink)."""

    def __init__(self, *, bot_token: str, channel_id: str) -> None:
        if not bot_token:
            raise ValueError("SLACK_BOT_TOKEN is required when SLACK_PROVIDER=slack")
        self._bot_token = bot_token
        self.channel_id = channel_id

    async def _post_message(
        self, client: httpx.AsyncClient, *, text: str, thread_ts: str | None = None
    ) -> str:
        payload: dict[str, Any] = {
            "channel": self.channel_id,
            "text": text,
            "mrkdwn": True,
        }
        if thread_ts:
            payload["thread_ts"] = thread_ts

        resp = await client.post(
            "https://slack.com/api/chat.postMessage",
            headers={"Authorization": f"Bearer {self._bot_token}"},
            json=payload,
        )
        resp.raise_for_status()
        data = resp.json()
        if not data.get("ok"):
            err = data.get("error", "unknown_slack_error")
            raise SlackPostError(f"Slack API error: {err}")
        return str(data["ts"])

    async def _get_permalink(
        self, client: httpx.AsyncClient, *, message_ts: str
    ) -> str | None:
        try:
            resp = await client.get(
                "https://slack.com/api/chat.getPermalink",
                headers={"Authorization": f"Bearer {self._bot_token}"},
                params={"channel": self.channel_id, "message_ts": message_ts},
            )
            data = resp.json()
            if data.get("ok"):
                return str(data["permalink"])
        except Exception:
            logger.warning("Could not fetch Slack permalink")
        return None

    async def post_recording_minutes(
        self,
        *,
        job_id: str,
        title: str,
        mode: MinutesMode,
        minutes: MinutesBundle,
        transcript: str,
        recorded_at: str | None = None,
        device_name: str | None = None,
        duration_hint: str | None = None,
    ) -> SlackPostResult:
        primary_mode = (
            SingleMinutesMode.STANDARD
            if mode is MinutesMode.ALL
            else SingleMinutesMode(mode.value)
        )
        main_text = _build_main_message(
            job_id=job_id,
            title=title,
            primary_mode=primary_mode,
            minutes=minutes,
            recorded_at=recorded_at,
            device_name=device_name,
            duration_hint=duration_hint,
            is_all_mode=(mode is MinutesMode.ALL),
        )
        replies = _build_thread_messages(mode=mode, minutes=minutes, transcript=transcript)

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                main_ts = await self._post_message(client, text=main_text)
                for reply in replies:
                    await self._post_message(client, text=reply, thread_ts=main_ts)
                permalink = await self._get_permalink(client, message_ts=main_ts)
                return SlackPostResult(
                    channel_id=self.channel_id,
                    message_ts=main_ts,
                    thread_reply_count=len(replies),
                    permalink=permalink,
                )
        except SlackPostError:
            raise
        except Exception as exc:
            logger.warning("Slack posting failed: %s", type(exc).__name__)
            raise SlackPostError(f"Slack posting failed: {type(exc).__name__}") from exc

    async def post_single_mode(
        self,
        *,
        job_id: str,
        title: str,
        mode: SingleMinutesMode,
        minutes_markdown: str,
        thread_ts: str | None = None,
    ) -> SlackPostResult:
        text = (
            f":arrows_counterclockwise: *[회의록 재생성 · {MODE_LABELS[mode]}] {title}*\n"
            f"_작업 ID: `{job_id}`_\n\n{minutes_markdown}"
        )
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                ts = await self._post_message(client, text=text, thread_ts=thread_ts)
                permalink = await self._get_permalink(client, message_ts=ts)
                return SlackPostResult(
                    channel_id=self.channel_id,
                    message_ts=ts,
                    thread_reply_count=0,
                    permalink=permalink,
                )
        except SlackPostError:
            raise
        except Exception as exc:
            logger.warning("Slack single-mode posting failed: %s", type(exc).__name__)
            raise SlackPostError(
                f"Slack single-mode posting failed: {type(exc).__name__}"
            ) from exc
