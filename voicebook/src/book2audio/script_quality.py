"""Deterministic preparation for scripts newly built by inspect/convert."""

from __future__ import annotations

import hashlib
import re
from dataclasses import replace

from .delivery import annotate, chorus_lines, reported_tone
from .inline_tags import escape_literal
from .script import DELIVERY_STATES, ScriptSegment, VoicebookScript


CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]")
WORD_RE = re.compile(r"[A-Za-z0-9]+(?:[-'’][A-Za-z0-9]+)*")
SENTENCE_ENDS = frozenset("。！？!?；;….")
CLOSERS = frozenset('”’"」』）)]》〉')
PAUSES = frozenset("，,、：:；;")
LIMITS = {
    "cjk": (28, 50, 80),
    "words": (14, 25, 40),
}


def _mode(value: str) -> str:
    visible = [char for char in value if not char.isspace()]
    cjk = sum(bool(CJK_RE.fullmatch(char)) for char in visible)
    return "cjk" if cjk and cjk / max(1, len(visible)) >= 0.2 else "words"


def _measure(value: str, mode: str) -> int:
    if mode == "cjk":
        return sum(not char.isspace() for char in value)
    words = WORD_RE.findall(value)
    return len(words) if words else sum(not char.isspace() for char in value)


def _trimmed_range(value: str, start: int, end: int) -> tuple[int, int]:
    while start < end and value[start].isspace():
        start += 1
    while end > start and value[end - 1].isspace():
        end -= 1
    return start, end


def _sentence_ranges(value: str) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    start = 0
    index = 0
    while index < len(value):
        if value[index] not in SENTENCE_ENDS or (
            value[index] == "."
            and 0 < index < len(value) - 1
            and value[index - 1].isascii()
            and value[index - 1].isalnum()
            and value[index + 1].isascii()
            and value[index + 1].isalnum()
        ):
            index += 1
            continue
        end = index + 1
        while end < len(value) and value[end] in SENTENCE_ENDS | CLOSERS:
            end += 1
        left, right = _trimmed_range(value, start, end)
        if left < right:
            ranges.append((left, right))
        start = end
        index = end
    left, right = _trimmed_range(value, start, len(value))
    if left < right:
        ranges.append((left, right))
    return ranges or ([(0, len(value))] if value else [])


def _unit_boundaries(value: str, start: int, end: int, mode: str) -> list[int]:
    if mode == "cjk":
        return [index + 1 for index in range(start, end) if not value[index].isspace()]
    boundaries = [start + match.end() for match in WORD_RE.finditer(value[start:end])]
    return boundaries or [index + 1 for index in range(start, end) if not value[index].isspace()]


def _split_long_range(value: str, start: int, end: int, mode: str) -> list[tuple[int, int]]:
    minimum, target, maximum = LIMITS[mode]
    ranges: list[tuple[int, int]] = []
    while _measure(value[start:end], mode) > maximum:
        candidates = []
        for position in range(start + 1, end + 1):
            if value[position - 1] not in PAUSES:
                continue
            size = _measure(value[start:position], mode)
            if minimum <= size <= maximum:
                candidates.append((abs(size - target), position))
        if candidates:
            cut = min(candidates)[1]
        else:
            boundaries = _unit_boundaries(value, start, end, mode)
            cut = boundaries[min(maximum, len(boundaries)) - 1]
        left, right = _trimmed_range(value, start, cut)
        if left < right:
            ranges.append((left, right))
        start = cut
        while start < end and value[start].isspace():
            start += 1
    left, right = _trimmed_range(value, start, end)
    if left < right:
        ranges.append((left, right))
    return ranges


def _script_ranges(value: str) -> list[tuple[int, int]]:
    mode = _mode(value)
    minimum, target, maximum = LIMITS[mode]
    units: list[tuple[int, int]] = []
    for start, end in _sentence_ranges(value):
        units.extend(_split_long_range(value, start, end, mode))
    grouped: list[list[int]] = []
    for start, end in units:
        if not grouped:
            grouped.append([start, end])
            continue
        current = grouped[-1]
        current_size = _measure(value[current[0] : current[1]], mode)
        combined_size = _measure(value[current[0] : end], mode)
        if combined_size <= maximum and (
            current_size < minimum or abs(combined_size - target) <= abs(current_size - target)
        ):
            current[1] = end
        else:
            grouped.append([start, end])
    if len(grouped) > 1:
        tail = grouped[-1]
        previous = grouped[-2]
        if (
            _measure(value[tail[0] : tail[1]], mode) < minimum
            and _measure(value[previous[0] : tail[1]], mode) <= maximum
        ):
            previous[1] = tail[1]
            grouped.pop()
    return [(start, end) for start, end in grouped]


def _segment_locator(
    locator: dict[str, object] | None,
    text: str,
    start: int,
    end: int,
) -> tuple[dict[str, object] | None, bool]:
    if not isinstance(locator, dict):
        return None, False
    value = dict(locator)
    base_start = value.get("start_char")
    base_end = value.get("end_char")
    if not isinstance(base_start, int) or not isinstance(base_end, int) or base_end < base_start:
        return value, False
    piece = text[start:end]
    value.update(
        {
            "start_char": base_start + start,
            "end_char": base_start + end,
            "text_sha256": hashlib.sha256(piece.encode("utf-8")).hexdigest(),
        }
    )
    return value, True


def _delivery_cue(rows: list[ScriptSegment], i: int) -> str:
    segment = rows[i]
    before = rows[i - 1].text if i and rows[i - 1].character == "旁白" else ""
    after = ""
    if i + 1 < len(rows) and rows[i + 1].character == "旁白":
        following = rows[i + 1]
        # A fresh paragraph starts at zero. The quote span already includes its delimiters.
        end = (segment.locator or {}).get("end_char")
        start = (following.locator or {}).get("start_char")
        if isinstance(start, int) and isinstance(end, int) and start >= end > 0:
            after = following.text
    return reported_tone(segment.character, before, after)


def prepare_new_script(
    script: VoicebookScript,
    extraction_report: dict[str, int] | None = None,
) -> dict[str, int]:
    """Prepare an in-memory script built by inspect; never call this from generate."""

    report = {
        "version": 1,
        "chapters_before": len(script.chapters),
        "chapters_after": len(script.chapters),
        "segments_before": sum(len(chapter.segments) for chapter in script.chapters),
        "segments_after": 0,
        "removed_chapter_count": 0,
        "renamed_chapter_count": 0,
        "removed_noncontent_block_count": 0,
        "locator_unmapped_count": 0,
    }
    for key, value in (extraction_report or {}).items():
        if key in report:
            report[key] = int(value)
    if not extraction_report or "chapters_before" not in extraction_report:
        report["chapters_before"] = len(script.chapters) + report["removed_chapter_count"]
    if not extraction_report or "chapters_after" not in extraction_report:
        report["chapters_after"] = len(script.chapters)

    for chapter in script.chapters:
        prepared: list[ScriptSegment] = []
        rows = chapter.segments
        chorus = chorus_lines(rows)
        for i, segment in enumerate(rows):
            text = segment.text
            if not text.strip():
                continue
            first_end = _sentence_ranges(text)[0][1] if segment.state in DELIVERY_STATES else 0
            for start, end in _script_ranges(text):
                piece = text[start:end]
                if not piece:
                    continue
                locator, mapped = _segment_locator(segment.locator, text, start, end)
                if not mapped:
                    report["locator_unmapped_count"] += 1
                # Both inspect paths enter here with verbatim book text. Escape only
                # after calculating locators so offsets and hashes refer to the source.
                tag = segment.tag
                if segment.character in {"旁白", "音"}:
                    annotated = escape_literal(piece)
                else:
                    if first_end and start >= first_end:
                        tag = segment.character
                    cue = ""
                    if not start and not first_end:
                        cue = "大喊" if i in chorus else _delivery_cue(rows, i)
                    annotated = annotate(
                        piece, _sentence_ranges(piece), cue, segment.state if start < first_end else ""
                    )
                prepared.append(replace(segment, tag=tag, text=annotated, locator=locator))
        chapter.segments = prepared
    report["segments_after"] = sum(len(chapter.segments) for chapter in script.chapters)
    script.quality_report = report
    return report
