from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Protocol

from app.models import (
    ActionItem,
    AgendaDetail,
    BriefMinutes,
    DetailedMinutes,
    MinutesBundle,
    StandardMinutes,
    TranscriptionBundle,
)

logger = logging.getLogger(__name__)

AUDIO_MIME_BY_EXT: dict[str, str] = {
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".3gp": "audio/3gpp",
    ".aac": "audio/aac",
    ".flac": "audio/flac",
    ".webm": "audio/webm",
}


def resolve_audio_mime_type(audio_path: Path) -> str:
    return AUDIO_MIME_BY_EXT.get(audio_path.suffix.lower(), "audio/mp4")

TRANSCRIPTION_PROMPT = """
당신은 한국어 음성 녹음 전문 전사 및 회의록 작성 비서입니다.
첨부된 오디오 파일을 듣고 다음 규칙을 엄격히 지켜 JSON 스키마에 맞춰 응답하세요.

1. transcript:
   - 오디오 전체 내용을 누락 없이 자연스러운 한국어로 전사합니다.
   - 화자가 구분되면 [화자 1], [화자 2] 형식으로 줄바꿈해 표시합니다.
   - 들리지 않거나 불명확한 구간은 임의로 지어내지 말고 (불명확)으로 표기합니다.
2. duration_hint:
   - 추정 녹음 길이(예: "약 3분 20초").
3. minutes:
   - 오직 오디오에 실제 등장한 내용만을 근거로 3가지 버전의 회의록을 작성합니다.
   - detailed(상세): 개요, 안건별 상세 논의와 근거 구절, 결정 사항, 액션 아이템(담당/기한), 미결 사항.
   - standard(기본): 3줄 핵심 요약, 주요 안건 요점, 결정 사항, 할 일.
   - brief(약식): 한 줄 요약, 핵심 포인트 3~5개, 당장 할 일 1가지(없으면 "없음").
   - 녹음에 없는 날짜·숫자·담당자를 절대 추측하지 마세요.
""".strip()


class TranscriberError(RuntimeError):
    """Raised when transcription or minutes generation fails."""


class Transcriber(Protocol):
    async def transcribe_and_summarize(
        self, audio_path: Path, *, title_hint: str | None = None
    ) -> TranscriptionBundle: ...


class MockTranscriber:
    """Deterministic local transcriber for automated testing without API keys."""

    def __init__(self, *, transcript_override: str | None = None) -> None:
        self._transcript_override = transcript_override

    async def transcribe_and_summarize(
        self, audio_path: Path, *, title_hint: str | None = None
    ) -> TranscriptionBundle:
        title = title_hint or audio_path.stem or "테스트 녹음 회의"
        transcript = self._transcript_override or (
            f"[화자 1] {title} 녹음을 시작합니다. 다음 주 수요일까지 1단계 자동화 점검을 완료하겠습니다.\n"
            "[화자 2] 네, 갤럭시 Z 플립6 녹음 업로드와 슬랙 회의록 3모드 출력 여부를 확인하겠습니다."
        )
        return TranscriptionBundle(
            transcript=transcript,
            duration_hint="약 1분",
            minutes=MinutesBundle(
                detailed=DetailedMinutes(
                    title=title,
                    overview="1단계 갤럭시 녹음 자동화 및 슬랙 회의록 출력 일정 논의.",
                    agenda_details=[
                        AgendaDetail(
                            topic="1단계 자동화 점검 일정",
                            discussion="다음 주 수요일까지 갤럭시 녹음 감지 및 슬랙 3모드 회의록 출력 검증 완료.",
                            evidence="다음 주 수요일까지 1단계 자동화 점검을 완료하겠습니다.",
                        )
                    ],
                    decisions=["1단계 점검 기한을 다음 주 수요일로 확정"],
                    action_items=[
                        ActionItem(
                            owner="화자 2",
                            task="갤럭시 Z 플립6 녹음 업로드 및 슬랙 3모드 출력 확인",
                            due="다음 주 수요일",
                        )
                    ],
                    open_questions=[],
                ),
                standard=StandardMinutes(
                    title=title,
                    summary_3lines=[
                        "1단계 갤럭시 녹음 자동화 점검 일정을 확정함.",
                        "갤럭시 Z 플립6 녹음 감지 후 슬랙 3모드 회의록 출력을 검증 예정.",
                        "완료 목표 시점은 다음 주 수요일.",
                    ],
                    key_points=["갤럭시 Z 플립6 녹음 업로드", "슬랙 회의록 상세/기본/약식 출력"],
                    decisions=["1단계 점검 기한: 다음 주 수요일"],
                    action_items=["[화자 2] 업로드 및 3모드 출력 확인 (다음 주 수요일)"],
                ),
                brief=BriefMinutes(
                    title=title,
                    one_line_summary="다음 주 수요일까지 1단계 녹음·슬랙 회의록 자동화를 검증하기로 함.",
                    bullets=[
                        "갤럭시 Z 플립6 녹음 자동 업로드 점검",
                        "슬랙 채널 회의록 3모드 출력 확인",
                        "기한: 다음 주 수요일",
                    ],
                    next_action="갤럭시 Z 플립6 녹음 업로드 및 3모드 출력 확인",
                ),
            ),
        )


class GeminiTranscriber:
    """Gemini Files API + Structured Output transcriber with strict remote cleanup."""

    def __init__(self, *, api_key: str, model: str) -> None:
        if not api_key:
            raise ValueError("GEMINI_API_KEY is required when LLM_PROVIDER=gemini")
        self._api_key = api_key
        self._model = model

    async def transcribe_and_summarize(
        self, audio_path: Path, *, title_hint: str | None = None
    ) -> TranscriptionBundle:
        return await asyncio.to_thread(
            self._run_sync, audio_path, title_hint
        )

    def _run_sync(
        self, audio_path: Path, title_hint: str | None
    ) -> TranscriptionBundle:
        try:
            from google import genai
            from google.genai import types
        except ImportError as exc:
            raise TranscriberError("google-genai package is not installed") from exc

        client = genai.Client(api_key=self._api_key)
        uploaded_file = None
        try:
            mime_type = resolve_audio_mime_type(audio_path)
            uploaded_file = client.files.upload(
                file=str(audio_path),
                config=types.UploadFileConfig(mime_type=mime_type),
            )
            prompt = TRANSCRIPTION_PROMPT
            if title_hint:
                prompt += f"\n\n참고 파일/제목 힌트: {title_hint}"

            response = client.models.generate_content(
                model=self._model,
                contents=[uploaded_file, prompt],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=TranscriptionBundle,
                    temperature=0.1,
                ),
            )
            if not response.text:
                raise TranscriberError("Gemini returned an empty response")
            return TranscriptionBundle.model_validate_json(response.text)
        except TranscriberError:
            raise
        except Exception as exc:
            logger.warning("Gemini transcription failed: %s", type(exc).__name__)
            raise TranscriberError(f"Gemini transcription failed: {type(exc).__name__}") from exc
        finally:
            if uploaded_file is not None and getattr(uploaded_file, "name", None):
                try:
                    client.files.delete(name=uploaded_file.name)
                except Exception:
                    logger.warning("Failed to delete remote Gemini temp file")
