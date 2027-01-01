"""voicebook-tool 的 book.script 写出 v2，读取 v1 和 v2。

    [@旁白] 房间里只剩一盏灯。
    [@杨间][惊讶] 你回来了？[叹气]我还以为……
    [@杨间@老年][抽泣] 我老了啊……

旧 pipeline.py 的 write_script / parse_script 单独使用无 YAML 的角色表：
    ## 角色表
    李项平 | male | 少年 |              # 末列"音色覆盖"留空=按性别/年龄自动选；填则强制
    李长湖 | male | 少年 |              # 基准音色
    李长湖@老年 | male | 老年 |         # 变体：同角色不同年龄/状态，单独一行(@后缀)

    ## 第一章 初入
    [@陆江仙][虚弱] 咳……扶我起来
    [@李长湖@老年] 我老了啊……
    [@音] 咣当！
    [@?] 我好像……挂了？
"""

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Tuple

import yaml

from .cloud_tts import MODELS
from .inline_tags import TAG_RE as INLINE_TAG_RE
from .inline_tags import escape_literal, plain_text
from .parser import Chapter


NARRATION_TAGS = {"旁白", "音", "?"}
TAG_RE = re.compile(r"\[([^\]]*)\]\s?(.*)")


def _segments(chapter: Chapter, quotes) -> List[Tuple[str, str]]:
    """章节正文线性化为 (tag, text) 段序列，与 report/合成的切分一致。"""
    by_para: Dict[int, list] = {}
    for q in quotes:
        by_para.setdefault(q.para_idx, []).append(q)
    paras = [p.strip() for p in chapter.content.splitlines() if p.strip()]
    segs: List[Tuple[str, str]] = []
    for pi, para in enumerate(paras):
        pos = 0
        for q in sorted(by_para.get(pi, []), key=lambda x: x.span[0]):
            pre = para[pos:q.span[0]].strip()
            if pre:
                segs.append(("旁白", pre))
            if q.kind == "sfx":
                segs.append(("音", q.text))
            elif q.speaker:
                tag = f"{q.speaker}@{q.state}" if q.state else q.speaker
                segs.append((tag, q.text))
            else:
                segs.append(("?", q.text))
            pos = q.span[1]
        tail = para[pos:].strip()
        if tail:
            segs.append(("旁白", tail))
    return segs


def write_script(book_name: str, chapters: List[Chapter], quotes_by_ch: Dict,
                 profiles: Dict, voices: Dict, output: Path):
    lines = [
        f"# {book_name} 配音脚本（中间格式，可编辑后回灌合成）",
        "# 用法：改完此文件后  uv run python -m book2audio --from-script 本文件 -o out.mp4 [--engine edge|qwen]",
        "# 标签：[@旁白]=旁白  [@角色名]=对白  [@音]=拟声  [@?]=未识别(请改成角色名)",
        "#       [@角色名][低语]=低声说话  [@角色名@老年]=切换年龄音色",
        "# 改音色：编辑下方角色表 性别/年龄段，或末列写音色覆盖；同角色多年龄→单独加 角色名@老年 行",
        "",
        "## 角色表",
        "# 角色 | 性别 | 年龄段 | 音色覆盖（留空=自动）",
    ]
    for n in sorted(profiles):
        p = profiles[n]
        cur = voices.get(n)
        hint = ""
        if cur:
            hint = f"  # 当前自动→ {Path(cur[0]).stem if '/' in str(cur[0]) else cur[0].replace('zh-CN-', '')}"
        lines.append(f"{n} | {role_label(p.gender, legacy=True)} | {p.age_stage} | {hint}")
    lines.append("")

    for ch in chapters:
        lines += [f"## {ch.title}", ""]
        for tag, text in _segments(ch, quotes_by_ch[ch.num]):
            lines.append(format_segment_line(tag, escape_literal(text)))
        lines.append("")

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(lines), encoding="utf-8")


def parse_script(path: Path):
    """解析配音脚本。返回 (cast, chapters)：
    cast: {name: (gender, age_stage, override_or_None)}
    chapters: [(title, [(tag, text), ...]), ...]
    """
    cast: Dict[str, tuple] = {}
    chapters: List[Tuple[str, list]] = []
    section = None  # "cast" | "chapter"
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        if line.startswith("## "):
            head = line[3:].strip()
            if head == "角色表":
                section = "cast"
            else:
                section = "chapter"
                chapters.append((head, []))
            continue
        if line.lstrip().startswith("#"):
            continue  # 注释
        if section == "cast" and "|" in line:
            cols = [c.strip() for c in line.split("#", 1)[0].split("|")]
            name = cols[0]
            gender = cols[1] if len(cols) > 1 and cols[1] else "unknown"
            stage = cols[2] if len(cols) > 2 and cols[2] else "青年"
            override = cols[3] if len(cols) > 3 and cols[3] else None
            if name:
                cast[name] = (gender, stage, override)
            continue
        if section == "chapter" and chapters:
            body = line.strip()
            if body.startswith("[@"):
                segment = parse_segment_line(body)
            elif (m := TAG_RE.match(body)) and len(m[1]) <= 20:
                segment = parse_segment_line(body, 1)
            else:  # 旧版还允许无标签的旁白。
                segment = "旁白", escape_literal(body)
            chapters[-1][1].append(segment)
    return cast, chapters


# ---------- voicebook-script ----------

SCRIPT_FORMAT = "voicebook-script"
SCRIPT_VERSION = 2
HEADER_FIELDS = {"schema": "schema", "格式": "schema", "version": "version", "版本": "version"}
SCRIPT_FIELDS = {
    *HEADER_FIELDS, "书名", "简介", "作者", "语言", "来源", "封面", "主角音", "章节来源", "定位文件", "朗读提示词"
}
ROLE_RE = re.compile(r"\[@([^\[\]\r\n]+)\]([^\r\n]*)")
EXTRA_ROLE_RE = re.compile(r"(?<!\\)(?:\\\\)*\[@")
DELIVERY_STATES = {"低语", "虚弱", "愤怒", "冷淡", "悲伤", "急切", "惊讶", "喜悦", "恐惧", "疑惑"}
ROLE_COLUMNS = ("角色", "定位", "类型", "性别", "年龄段", "地域", "音色描述", "语速", "音色覆盖")
POSITIONS = {"旁白", "主角", "重要角色", "配角", "群体", "未知"}
CHARACTER_TYPES = {"人类", "机器人", "怪兽", "妖怪", "灵兽", "鬼魂", "神明", "其他非人类"}
ROLE_LABELS = {label: label for label in ("男", "女", "中性", "未知")}
AGE_GROUPS = {"童年", "少年", "青年", "中年", "老年", "幼体", "成年", "古老", "未知"}
SPEED_RE = re.compile(r"^x(0\.\d+|1(?:\.\d+)?)$")


def normalize_prompt(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("朗读提示词必须为字符串")
    value = value.strip()
    if len(value) > 500:
        raise ValueError("朗读提示词最多 500 个字符")
    return value


def state_prompt(state: str) -> str:
    """Only recognized delivery cues may supply instructions from a script tag."""
    if state == "低语":
        return "请压低声音，像在耳语。"
    if state in DELIVERY_STATES:
        return f"请用{state}的语气朗读。"
    return ""


def _validate_segment(tag: str, text: str) -> None:
    fields = tag.split("@")
    if len(fields) > 2 or not all(field.strip() for field in fields) or re.search(r"[|\[\]\r\n]", tag):
        raise ValueError("角色或变体名称无效")
    if "[@" in text and EXTRA_ROLE_RE.search(text):
        raise ValueError(r"每行只能指定一位角色，正文中的 [@ 请写成 \[@")


def format_segment_line(tag: str, text: str) -> str:
    """Write an in-memory row as v2, with automatic delivery separated from the role."""
    _validate_segment(tag, text)
    if not text.strip() or "\n" in text or "\r" in text:
        raise ValueError("每行必须包含一段台词")
    role, _, variant = tag.partition("@")
    automatic = variant in DELIVERY_STATES
    prefix = f"[@{role}][{variant}]" if automatic else f"[@{tag}]"
    first = INLINE_TAG_RE.match(text)
    # A space distinguishes a manual initial cue from an inferred, removable state.
    adjacent = first and (variant or first[1] not in DELIVERY_STATES)
    return prefix + ("" if adjacent else " ") + text


def parse_segment_line(line: str, version: int = SCRIPT_VERSION) -> tuple[str, str]:
    """Keep the role and inferred state in tag, other inline cues in text."""
    if version == 1:
        match = TAG_RE.fullmatch(line)
        if not match or not match[1].strip():
            raise ValueError("缺少显式标签：[旁白]/[角色]/[?]/[音]")
        tag, body = match[1].strip(), escape_literal(match[2].strip())
        _validate_segment(tag, body)
        return tag, body
    if version != SCRIPT_VERSION:
        raise ValueError(f"不支持的脚本版本：{version!r}")
    match = ROLE_RE.fullmatch(line)
    if not match:
        raise ValueError("缺少显式标签：[@旁白]/[@角色]/[@?]/[@音]")
    tag, body = match[1].strip(), match[2]
    _validate_segment(tag, body)
    first = INLINE_TAG_RE.match(body)
    if first and "@" not in tag and first[1] in DELIVERY_STATES:
        tag += "@" + first[1]
        body = body[first.end():]
    body = body.strip()
    if not body:
        raise ValueError("台词不能为空")
    return tag, body


def role_label(value: str, *, legacy: bool = False) -> str:
    """Only emit canonical role labels, never free-form profile attributes."""
    if legacy:
        return {"male": "male", "female": "female"}.get(value, "unknown")
    return ROLE_LABELS.get(value, "未知")


@dataclass
class ScriptCharacter:
    name: str
    position: str = "配角"
    character_type: str = "人类"
    gender: str = "未知"
    age_group: str = "青年"
    region: str = "未知"
    voice_description: str = ""
    speed: str = "自动"
    voice_overrides: dict[str, str] = field(default_factory=dict)
    prompt: str = ""

    def speed_multiplier(self) -> float:
        if self.speed == "自动":
            return 1.0
        _validate_speed(self.speed)
        return float(self.speed[1:])


@dataclass
class ScriptSegment:
    tag: str
    text: str
    locator: dict[str, Any] | None = None
    prompt: str = ""

    @property
    def character(self) -> str:
        return self.tag.split("@", 1)[0]

    @property
    def state(self) -> str:
        return self.tag.split("@", 1)[1] if "@" in self.tag else ""


@dataclass
class ScriptChapter:
    number: int
    title: str
    segments: list[ScriptSegment] = field(default_factory=list)
    volume: str | None = None
    source_key: str = ""


@dataclass
class VoicebookScript:
    title: str
    description: str = "多角色有声书配音脚本"
    author: str = ""
    language: str = "zh-CN"
    source: str = ""
    cover: str = ""
    protagonist_voices: dict[str, dict[str, str]] = field(default_factory=dict)
    characters: list[ScriptCharacter] = field(default_factory=list)
    chapters: list[ScriptChapter] = field(default_factory=list)
    extra_meta: dict[str, Any] = field(default_factory=dict)
    quality_report: dict[str, int] = field(default_factory=dict, repr=False, compare=False)
    prompt: str = ""

    def character_map(self) -> dict[str, ScriptCharacter]:
        return {character.name: character for character in self.characters}


def _validate_speed(value: str) -> None:
    if value == "自动":
        return
    if not SPEED_RE.match(value):
        raise ValueError(f"语速格式无效：{value}（应为 自动 或 x0.9）")
    speed = float(value[1:])
    if not 0.75 <= speed <= 1.5:
        raise ValueError(f"语速超出范围 x0.75..x1.5：{value}")


def _parse_overrides(value: str) -> dict[str, str]:
    overrides: dict[str, str] = {}
    if not value:
        return overrides
    for token in re.split(r"[;；]", value):
        token = token.strip()
        if not token:
            continue
        if "=" not in token:
            raise ValueError(f"音色覆盖格式无效：{token}（应为 引擎=音色）")
        engine, voice = (part.strip() for part in token.split("=", 1))
        if engine not in {"qwen3tts", "edgetts", *MODELS} or not voice:
            raise ValueError(f"音色覆盖无效：{token}")
        overrides[engine] = voice
    return overrides


def _format_overrides(overrides: dict[str, str]) -> str:
    return "; ".join(f"{engine}={voice}" for engine, voice in overrides.items())


def write_voicebook_script(script: VoicebookScript, output: Path) -> Path:
    meta: dict[str, Any] = {
        "schema": SCRIPT_FORMAT,
        "version": SCRIPT_VERSION,
        "书名": script.title,
        "简介": script.description,
        "作者": script.author,
        "语言": script.language,
        "来源": script.source,
    }
    if script.cover:
        meta["封面"] = script.cover
    if script.protagonist_voices:
        meta["主角音"] = script.protagonist_voices
    chapter_sources = {
        str(chapter.number): chapter.source_key
        for chapter in script.chapters
        if chapter.source_key
    }
    if chapter_sources:
        meta["章节来源"] = chapter_sources
    locator_filename = f"{output.name}.locators.json"
    if any(segment.locator for chapter in script.chapters for segment in chapter.segments):
        meta["定位文件"] = locator_filename
    meta.update((key, value) for key, value in script.extra_meta.items() if key not in SCRIPT_FIELDS)
    prompts = {}
    if prompt := normalize_prompt(script.prompt):
        prompts["项目"] = prompt
    lines = ["## 角色表", "# " + " | ".join(ROLE_COLUMNS)]
    for character in script.characters:
        _validate_speed(character.speed)
        if prompt := normalize_prompt(character.prompt):
            prompts.setdefault("角色", {})[character.name] = prompt
        values = (
            character.name,
            character.position,
            character.character_type,
            role_label(character.gender),
            character.age_group,
            character.region,
            character.voice_description,
            character.speed,
            _format_overrides(character.voice_overrides),
        )
        lines.append(
            " | ".join(value.replace("|", "／").replace("\n", " ") for value in values).rstrip()
        )
    lines.append("")
    for chapter in script.chapters:
        heading = f"## 章节 {chapter.number:04d} | {chapter.title}"
        if chapter.volume:
            heading += f"  # {chapter.volume}"
        lines.extend((heading, ""))
        # Number only emitted rows, before engine-specific punctuation filtering.
        ordinal = 0
        for segment in chapter.segments:
            text = segment.text.replace("\r", "").replace("\n", " ").strip()
            if text:
                ordinal += 1
                if prompt := normalize_prompt(segment.prompt):
                    prompts.setdefault("段落", {}).setdefault(chapter.number, {})[ordinal] = prompt
                lines.append(format_segment_line(segment.tag, text))
        lines.append("")
    if prompts:
        meta["朗读提示词"] = prompts
    yaml_text = yaml.safe_dump(meta, allow_unicode=True, sort_keys=False, default_flow_style=False).rstrip()
    lines[:0] = ["---", yaml_text, "---", ""]
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.tmp")
    temporary.write_text("\n".join(lines), encoding="utf-8")
    temporary.replace(output)
    if "定位文件" in meta:
        write_voicebook_locators(script, output.parent / locator_filename)
    return output


def _segment_locator_key(tag: str, text: str) -> str:
    normalized = " ".join(text.split())
    return hashlib.sha256(f"{tag}\0{normalized}".encode("utf-8")).hexdigest()


def write_voicebook_locators(script: VoicebookScript, output: Path) -> Path:
    entries = []
    occurrences: dict[tuple[int, str], int] = {}
    for chapter in script.chapters:
        for segment in chapter.segments:
            if not segment.text.strip():
                continue
            key = _segment_locator_key(segment.tag, segment.text)
            occurrence_key = (chapter.number, key)
            occurrence = occurrences.get(occurrence_key, 0)
            occurrences[occurrence_key] = occurrence + 1
            # Count every emitted row, even when an editor added a duplicate with no locator.
            if not segment.locator:
                continue
            entries.append(
                {
                    "chapter_number": chapter.number,
                    "segment_sha256": key,
                    "occurrence": occurrence,
                    "locator": segment.locator,
                }
            )
    payload = {"format": "voicebook-locators", "version": 1, "segments": entries}
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(f".{output.name}.tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(output)
    return output


def _load_voicebook_locators(script: VoicebookScript, script_path: Path, filename: str, version: int) -> None:
    candidate = (script_path.parent / filename).resolve()
    root = script_path.parent.resolve()
    if candidate.parent != root or not candidate.is_file():
        return
    payload = json.loads(candidate.read_text(encoding="utf-8"))
    if payload.get("format") != "voicebook-locators" or payload.get("version") != 1:
        raise ValueError("不支持的定位文件格式")
    locators = {
        (int(item["chapter_number"]), str(item["segment_sha256"]), int(item["occurrence"])): item["locator"]
        for item in payload.get("segments", [])
    }
    occurrences: dict[tuple[int, str], int] = {}
    for chapter in script.chapters:
        for segment in chapter.segments:
            # v1 fingerprints predate the escaping of literal brackets and backslashes.
            text = plain_text(segment.text) if version == 1 else segment.text
            key = _segment_locator_key(segment.tag, text)
            occurrence_key = (chapter.number, key)
            occurrence = occurrences.get(occurrence_key, 0)
            occurrences[occurrence_key] = occurrence + 1
            segment.locator = locators.get((chapter.number, key, occurrence))


class _ScriptLoader(yaml.SafeLoader):
    """Check root keys before PyYAML silently replaces duplicate header fields."""

    def construct_document(self, node):
        if isinstance(node, yaml.MappingNode):
            self.flatten_mapping(node)
            seen = set()
            for key, _ in node.value:
                if not isinstance(key, yaml.ScalarNode) or key.value not in HEADER_FIELDS:
                    continue
                field = HEADER_FIELDS[key.value]
                if field in seen:
                    raise ValueError(f"book.script 的 {field} 重复或冲突")
                seen.add(field)
        return super().construct_document(node)


def _read_front_matter(text: str) -> tuple[dict[str, Any], str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("book.script 缺少 YAML front matter（首行应为 ---）")
    try:
        # A multiline YAML value can contain an indented line consisting of "---".
        end = next(index for index in range(1, len(lines)) if lines[index].rstrip() == "---")
    except StopIteration as exc:
        raise ValueError("book.script 的 YAML front matter 未闭合") from exc
    try:
        loaded = yaml.load("\n".join(lines[1:end]), Loader=_ScriptLoader)
    except yaml.YAMLError as exc:
        raise ValueError(f"book.script 的 YAML front matter 无效：{exc}") from exc
    if not isinstance(loaded, dict):
        raise ValueError("book.script 的 YAML front matter 必须是对象")
    return loaded, "\n".join(lines[end + 1:])


def _checked_version(meta: dict) -> int:
    schema = meta.get("schema", meta.get("格式"))
    if schema != SCRIPT_FORMAT:
        raise ValueError(f"不支持的脚本格式：{schema!r}")
    version = meta.get("version", meta.get("版本"))
    if type(version) is not int or version not in (1, SCRIPT_VERSION):
        raise ValueError(f"不支持的脚本版本：{version!r}")
    return version


def script_version(text: str) -> int:
    """Read the header of a work in progress. Old review files have no YAML."""
    text = text.lstrip("\ufeff")
    if not re.match(r"^[ \t]*---[ \t]*(?:\r?\n|$)", text):
        return 1
    meta, _ = _read_front_matter(text)
    return _checked_version(meta) if HEADER_FIELDS.keys() & meta.keys() else 1


def _load_prompts(script: VoicebookScript, prompts: dict) -> None:
    if not isinstance(prompts, dict) or prompts.keys() - {"项目", "角色", "段落"}:
        raise ValueError("朗读提示词必须是包含项目、角色或段落的映射")
    script.prompt = normalize_prompt(prompts.get("项目", ""))
    roles = prompts.get("角色", {})
    lines = prompts.get("段落", {})
    if not isinstance(roles, dict) or not isinstance(lines, dict):
        raise ValueError("角色和段落朗读提示词必须为映射")
    characters = script.character_map()
    for name, value in roles.items():
        if name not in characters:
            raise ValueError("朗读提示词引用了不存在的角色")
        characters[name].prompt = normalize_prompt(value)
    chapters = {chapter.number: chapter for chapter in script.chapters}
    for number, overrides in lines.items():
        if type(number) is not int or number not in chapters or not isinstance(overrides, dict):
            raise ValueError("段落朗读提示词必须按有效的章节编号分组")
        segments = chapters[number].segments
        for ordinal, value in overrides.items():
            if type(ordinal) is not int or not 1 <= ordinal <= len(segments):
                raise ValueError("朗读提示词引用了不存在的段落")
            segments[ordinal - 1].prompt = normalize_prompt(value)


def parse_voicebook_script(path: Path) -> VoicebookScript:
    meta, body = _read_front_matter(path.read_text(encoding="utf-8-sig"))
    version = _checked_version(meta)

    characters: list[ScriptCharacter] = []
    chapters: list[ScriptChapter] = []
    section = ""
    chapter_re = re.compile(r"^##\s+章节\s+(\d+)\s*\|\s*(.*?)(?:\s+#\s*(.+))?$")
    seen_names: set[str] = set()
    for line_number, raw in enumerate(body.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue
        if line == "## 角色表":
            section = "characters"
            continue
        chapter_match = chapter_re.match(line)
        if chapter_match:
            title = chapter_match.group(2).strip() or f"第{chapter_match.group(1)}章"
            chapters.append(ScriptChapter(int(chapter_match.group(1)), title, volume=chapter_match.group(3)))
            section = "chapter"
            continue
        if line.startswith("#"):
            continue
        if section == "characters":
            cols = [column.strip() for column in line.split("|")]
            if len(cols) != len(ROLE_COLUMNS):
                raise ValueError(f"角色表第 {line_number} 行应有 {len(ROLE_COLUMNS)} 列，实际 {len(cols)} 列")
            name, position, kind, gender, age, region, voice_desc, speed, overrides = cols
            if not name or name in seen_names:
                raise ValueError(f"角色名为空或重复：{name!r}")
            if position not in POSITIONS:
                raise ValueError(f"{name} 的定位无效：{position}")
            if kind not in CHARACTER_TYPES:
                raise ValueError(f"{name} 的类型无效：{kind}")
            if gender not in ROLE_LABELS:
                raise ValueError(f"{name} 的性别无效：{gender}")
            if age not in AGE_GROUPS:
                raise ValueError(f"{name} 的年龄段无效：{age}")
            _validate_speed(speed)
            characters.append(ScriptCharacter(name, position, kind, gender, age, region, voice_desc, speed, _parse_overrides(overrides)))
            seen_names.add(name)
            continue
        if section == "chapter":
            if not chapters:
                raise ValueError("正文出现在章节标题之前")
            try:
                tag, text = parse_segment_line(line, version)
            except ValueError as exc:
                raise ValueError(f"章节正文第 {line_number} 行{exc}") from exc
            if not text:
                continue
            base = tag.split("@", 1)[0]
            if base not in NARRATION_TAGS and base not in seen_names:
                raise ValueError(f"正文引用了角色表中不存在的角色：{base}")
            chapters[-1].segments.append(ScriptSegment(tag, text))
            continue
        raise ValueError(f"无法识别的脚本内容（第 {line_number} 行）：{line[:80]}")

    if not chapters:
        raise ValueError("book.script 没有章节")
    chapter_numbers = [chapter.number for chapter in chapters]
    if len(set(chapter_numbers)) != len(chapter_numbers) or chapter_numbers != sorted(chapter_numbers):
        raise ValueError("book.script 的章节编号必须唯一且递增")
    if not any(chapter.segments for chapter in chapters):
        raise ValueError("book.script 没有可合成正文")
    sources = meta.get("章节来源") or {}
    if not isinstance(sources, dict):
        raise ValueError("章节来源必须是映射")
    for chapter in chapters:
        chapter.source_key = str(sources.get(str(chapter.number), sources.get(chapter.number, "")))
    protagonists = meta.get("主角音") or {}
    if not isinstance(protagonists, dict):
        raise ValueError("主角音必须是按引擎分组的映射")
    script = VoicebookScript(
        title=str(meta.get("书名") or path.stem),
        description=str(meta.get("简介") or ""),
        author=str(meta.get("作者") or ""),
        language=str(meta.get("语言") or "zh-CN"),
        source=str(meta.get("来源") or ""),
        cover=str(meta.get("封面") or ""),
        protagonist_voices=protagonists,
        characters=characters,
        chapters=chapters,
        extra_meta={key: value for key, value in meta.items() if key not in SCRIPT_FIELDS},
    )
    if "朗读提示词" in meta:
        _load_prompts(script, meta["朗读提示词"])
    locator_filename = meta.get("定位文件")
    if locator_filename:
        _load_voicebook_locators(script, path, str(locator_filename), version)
    return script
