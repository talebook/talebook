"""Voicebook inline delivery cues shared by the editor, script and TTS adapters."""

import json
import re
from pathlib import Path


# Canonical names follow the Doubao 3.0 HTTP (fidelity_boost=false) vocabulary.
CATALOG = json.loads(Path(__file__).with_name("inline_tags.json").read_text(encoding="utf-8"))
TAGS = {row["zh"]: row["en"] for row in CATALOG}
ALIASES = {alias: row["zh"] for row in CATALOG for alias in row.get("aliases", [])}
_CANONICAL = {**{en: zh for zh, en in TAGS.items()}, **{zh: zh for zh in TAGS}, **ALIASES}
_SOUNDS = {row["zh"] for row in CATALOG if row["kind"] == "sound"}
_MAX_TAG_LENGTH = max(map(len, _CANONICAL)) + 2
TAG_RE = re.compile(r"\[(" + "|".join(map(re.escape, _CANONICAL)) + r")\]", re.ASCII | re.I)
_TOKEN = re.compile(r"\\([\\\[\]])|" + TAG_RE.pattern, TAG_RE.flags)


def escape_literal(text: str) -> str:
    """Keep imported book text literal, including pre-existing escape characters."""
    if "[" not in text:
        return text.replace("\\", "\\\\")
    text = text.replace("\\", "\\\\").replace("[@", r"\[@")
    return TAG_RE.sub(lambda m: "\\" + m[0], text)


def plain_text(text: str) -> str:
    """Return the words a reader should see, without interpreting unknown tags."""
    if "[" not in text and "\\" not in text:
        return text.strip()
    return _TOKEN.sub(lambda m: m[1] or "", text).strip()


def has_sound(text: str) -> bool:
    return any(_CANONICAL[m[2].lower()] in _SOUNDS for m in _TOKEN.finditer(text) if m[2])


def safe_cut(text: str, cut: int) -> int:
    """Keep tags intact and send trailing delivery cues with the words they modify."""
    trailing = None
    end = 0
    for m in _TOKEN.finditer(text, 0, cut + _MAX_TAG_LENGTH):
        if m.start() >= cut:
            break
        if trailing is not None and text[end : m.start()].strip():
            trailing = None
        if m.end() > cut:
            return trailing or m.start()
        if m[1] or _CANONICAL[m[2].lower()] in _SOUNDS:
            trailing = None
        elif trailing is None:
            trailing = m.start()
        end = m.end()
    return trailing if trailing and not text[end:cut].strip() else cut


def native_text(text: str) -> tuple[str, bool]:
    """Enable native tags only for intentional cues, never for a literal [laughs]."""
    if not any(m[2] for m in _TOKEN.finditer(text)):
        return plain_text(text), False

    # The provider switch applies to the entire request. Protect literal brackets
    # in mixed lines with their full-width counterparts while preserving subtitles.
    parts = []
    start = 0
    for m in _TOKEN.finditer(text):
        literal = text[start : m.start()] + (m[1] or "")
        parts.append(literal.replace("[", "［").replace("]", "］"))
        if m[2]:
            parts.append(f"[{ALIASES.get(m[2], m[2].lower())}]")
        start = m.end()
    parts.append(text[start:].replace("[", "［").replace("]", "］"))
    return "".join(parts).strip(), True


def directed_text(text: str, direction: str) -> tuple[str, str]:
    """Guide a prompt-only engine without placing stage directions in spoken text."""
    cues = []
    position = start = 0
    for m in _TOKEN.finditer(text):
        raw = text[start : m.start()]
        position += len(raw if position else raw.lstrip())
        if m[1]:
            position += 1
        else:
            cue = _CANONICAL[m[2].lower()]
            where = f"读完第{position}个字符后" if position else "开头"
            how = f"插入{cue}" if cue in _SOUNDS else f"转为{cue}"
            cues.append(where + how)
        start = m.end()
    if cues:
        direction = (direction + "\n" if direction else "") + "表演提示：" + "，".join(cues) + "。"
    return plain_text(text), direction
