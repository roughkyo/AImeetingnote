from __future__ import annotations

from app.models import (
    BriefMinutes,
    DetailedMinutes,
    MinutesBundle,
    SingleMinutesMode,
    StandardMinutes,
)

MODE_LABELS: dict[SingleMinutesMode, str] = {
    SingleMinutesMode.DETAILED: "상세",
    SingleMinutesMode.STANDARD: "기본",
    SingleMinutesMode.BRIEF: "약식",
}


def render_minutes_markdown(
    minutes: MinutesBundle, mode: SingleMinutesMode
) -> str:
    if mode is SingleMinutesMode.DETAILED:
        return _render_detailed(minutes.detailed)
    if mode is SingleMinutesMode.STANDARD:
        return _render_standard(minutes.standard)
    return _render_brief(minutes.brief)


def _render_detailed(m: DetailedMinutes) -> str:
    lines: list[str] = [f"*{m.title}*", "", f"*개요*\n{m.overview}"]

    if m.agenda_details:
        lines.append("")
        lines.append("*안건별 상세 논의*")
        for idx, item in enumerate(m.agenda_details, start=1):
            lines.append(f"{idx}. *{item.topic}*")
            lines.append(f"   - 논의: {item.discussion}")
            if item.evidence:
                lines.append(f"   - 근거: _{item.evidence}_")

    if m.decisions:
        lines.append("")
        lines.append("*결정 사항*")
        lines.extend(f"• {d}" for d in m.decisions)

    if m.action_items:
        lines.append("")
        lines.append("*액션 아이템*")
        for a in m.action_items:
            lines.append(f"• [{a.owner}] {a.task} (기한: {a.due})")

    if m.open_questions:
        lines.append("")
        lines.append("*미결 · 확인 사항*")
        lines.extend(f"• {q}" for q in m.open_questions)

    return "\n".join(lines).strip()


def _render_standard(m: StandardMinutes) -> str:
    lines: list[str] = [f"*{m.title}*"]

    if m.summary_3lines:
        lines.append("")
        lines.append("*핵심 요약*")
        lines.extend(f"• {s}" for s in m.summary_3lines)

    if m.key_points:
        lines.append("")
        lines.append("*주요 안건 요점*")
        lines.extend(f"• {p}" for p in m.key_points)

    if m.decisions:
        lines.append("")
        lines.append("*결정 사항*")
        lines.extend(f"• {d}" for d in m.decisions)

    if m.action_items:
        lines.append("")
        lines.append("*할 일*")
        lines.extend(f"• {a}" for a in m.action_items)

    return "\n".join(lines).strip()


def _render_brief(m: BriefMinutes) -> str:
    lines: list[str] = [
        f"*{m.title}*",
        "",
        f"*한 줄 요약*: {m.one_line_summary}",
    ]
    if m.bullets:
        lines.append("")
        lines.append("*핵심 포인트*")
        lines.extend(f"• {b}" for b in m.bullets)
    lines.append("")
    lines.append(f"*다음 할 일*: {m.next_action or '없음'}")
    return "\n".join(lines).strip()


def split_text_chunks(text: str, max_chars: int = 3400) -> list[str]:
    """Split long transcript safely into Slack-friendly chunks."""
    cleaned = text.strip()
    if not cleaned:
        return ["(전사 내용이 비어 있습니다)"]
    if len(cleaned) <= max_chars:
        return [cleaned]

    chunks: list[str] = []
    remaining = cleaned
    while len(remaining) > max_chars:
        split_at = remaining.rfind("\n", 0, max_chars)
        if split_at < max_chars // 2:
            split_at = remaining.rfind(" ", 0, max_chars)
        if split_at < max_chars // 2:
            split_at = max_chars
        chunks.append(remaining[:split_at].strip())
        remaining = remaining[split_at:].strip()
    if remaining:
        chunks.append(remaining)
    return chunks
