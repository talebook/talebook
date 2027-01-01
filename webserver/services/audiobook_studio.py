"""Editable studio documents and rendering from an immutable generation snapshot."""

import base64
import hashlib
import io
import json
import re
import subprocess
import sys
import tempfile
import time
import uuid
import wave
from dataclasses import asdict
from pathlib import Path

from book2audio.cloud_tts import MODELS as CLOUD_MODELS
from book2audio.inline_tags import escape_literal, plain_text
from book2audio.script import (
    ScriptChapter,
    ScriptCharacter,
    ScriptSegment,
    VoicebookScript,
    normalize_prompt,
    parse_voicebook_script,
    state_prompt,
    write_voicebook_script,
)
from book2audio.tool_pipeline import is_speakable


def _ffmpeg_command():
    # The Windows image adds FFmpeg to the Voicebook child's PATH only.
    # The studio mixes in the server process, including after an SPA upgrade.
    if sys.platform == "win32":
        bundled = Path("C:/talebook/ffmpeg/ffmpeg.exe")
        if bundled.is_file():
            return str(bundled)
    return "ffmpeg"


def line(tag, text):
    return {"id": uuid.uuid4().hex, "tag": tag, "text": text, "gap": 0}


def legacy_line(row):
    """v1 JSON stored literal brackets. Escape them once without editing the source."""

    return {
        **row,
        **{key: escape_literal(row[key]) for key in ("text", "source_text", "selection") if row.get(key)},
    }


def current_draft(draft):
    if not draft or draft.get("script_version") == 2:
        return draft
    if draft.get("script_version", 1) != 1:
        raise ValueError("不支持的剧本版本")
    return {
        **draft,
        "script_version": 2,
        "opening": legacy_line(draft["opening"]),
        "chapters": [
            {**chapter, "heading": legacy_line(chapter["heading"]), "lines": [legacy_line(r) for r in chapter["lines"]]}
            for chapter in draft["chapters"]
        ],
    }


def import_script(path, library_cover=None):
    from PIL import Image

    script = parse_voicebook_script(path)
    cover = ""
    embedded = path.parent / Path(script.cover).name
    image = io.BytesIO(library_cover) if library_cover else embedded if script.cover and embedded.is_file() else None
    if image:
        try:
            with Image.open(image) as original:
                original.thumbnail((1024, 1024))
                jpeg = io.BytesIO()
                original.convert("RGB").save(jpeg, format="JPEG", quality=85)
                cover = "data:image/jpeg;base64," + base64.b64encode(jpeg.getvalue()).decode("ascii")
        except (OSError, Image.DecompressionBombError):
            pass
    return {
        "script_version": 2,
        "title": script.title,
        **({"prompt": script.prompt} if script.prompt else {}),
        "author": script.author,
        "description": script.description,
        "cover": cover,
        "language": script.language,
        "opening": line("旁白", escape_literal(script.title)),
        "characters": [asdict(role) for role in script.characters],
        "assets": {},
        "chapters": [
            {
                "id": chapter.number,
                "title": chapter.title,
                "source_key": chapter.source_key,
                "volume": chapter.volume or "",
                "heading": line("旁白", escape_literal(chapter.title)),
                "lines": [
                    {
                        **line(seg.tag, seg.text),
                        **({"prompt": seg.prompt} if seg.prompt else {}),
                        **({"locator": seg.locator, "source_text": seg.text} if seg.locator else {}),
                    }
                    for seg in chapter.segments
                ],
                "tracks": [],
            }
            for chapter in script.chapters
        ],
        "protagonist_voices": script.protagonist_voices,
    }


def _field(value, size, empty=False):
    if not isinstance(value, str) or len(value) > size or (not empty and not value.strip()) or "\n" in value or "\r" in value:
        raise ValueError("文字为空、过长或包含换行")
    return value.strip()


def asset_path(directory, digest):
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("音频素材标识无效")
    return directory / (digest + ".wav")


def _normalize_prompt(fields):
    if "prompt" in fields:
        fields["prompt"] = normalize_prompt(fields["prompt"])


def validate(draft, directory):
    try:
        if "script_version" in draft and (type(draft["script_version"]) is not int or draft["script_version"] != 2):
            raise ValueError("不支持的剧本版本")
        if draft.get("include_opening", True) is not True:
            raise ValueError("完整草稿必须包含开篇书名")
        _normalize_prompt(draft)
        _field(draft["title"], 512)
        _field(draft["author"], 512, empty=True)
        if not isinstance(draft["description"], str) or len(draft["description"]) > 16000:
            raise ValueError("简介过长")
        if draft["cover"]:
            from PIL import Image

            match = re.fullmatch(r"data:image/(jpeg|png);base64,([A-Za-z0-9+/=]+)", draft["cover"])
            if not match or len(match[2]) > 3_000_000:
                raise ValueError("封面需要使用小于 2 MB 的 JPEG 或 PNG")
            with Image.open(io.BytesIO(base64.b64decode(match[2], validate=True))) as cover:
                if cover.format != match[1].upper() or max(cover.size) > 8192:
                    raise ValueError("封面格式或尺寸无效")
                cover.verify()
        for fields in draft["characters"]:
            _normalize_prompt(fields)
        roles = [ScriptCharacter(**role) for role in draft["characters"]]
        names = {role.name for role in roles}
        if "旁白" not in names or len(names) != len(roles):
            raise ValueError("角色表需要包含旁白且姓名不能重复")
        if draft.get("default_role", "旁白") not in names:
            raise ValueError("默认角色不存在")
        for role in roles:
            for value in (
                role.name,
                role.position,
                role.character_type,
                role.gender,
                role.age_group,
                role.region,
                role.voice_description,
                role.speed,
                *role.voice_overrides.values(),
            ):
                _field(value, 500, empty=True)
                if "|" in value:
                    raise ValueError("角色字段不能包含竖线")
            if re.search(r"[\[\]@#]", role.name):
                raise ValueError("角色名称不能包含标签标记")
        chapters = draft["chapters"]
        if not chapters or len({c["id"] for c in chapters}) != len(chapters):
            raise ValueError("章节不能为空或重复")
        for filename, digest in draft["assets"].items():
            _field(filename, 255)
            if not asset_path(directory, digest).is_file():
                raise ValueError("音频素材不存在")
        line_ids = set()
        for index, chapter in enumerate(chapters):
            _field(chapter["title"], 512)
            _field(chapter.get("volume", ""), 512, empty=True)
            _field(chapter["source_key"], 2048, empty=True)
            if len(chapter["tracks"]) > 32:
                raise ValueError("每章最多支持 32 个附加片段")
            for row in chapter_rows(draft, index):
                if not re.fullmatch(r"[a-f0-9]{32}", row["id"]) or row["id"] in line_ids:
                    raise ValueError("段落标识无效或重复")
                line_ids.add(row["id"])
                _normalize_prompt(row)
                if type(row.get("locked", False)) is not bool:
                    raise ValueError("段落锁定状态无效")
                if row.get("rendered_asset") and not asset_path(directory, row["rendered_asset"]).is_file():
                    raise ValueError("处理过的段落音频不存在")
                take = row.get("take")
                if take is not None and (
                    not isinstance(take, dict)
                    or not re.fullmatch(r"[0-9a-f]{64}", take.get("voice_key", ""))
                    or not asset_path(directory, take.get("asset")).is_file()
                ):
                    raise ValueError("历史录音无效或不存在")
                tag = _field(row["tag"], 255)
                if "]" in tag or tag.split("@", 1)[0] not in names | {"?", "音"}:
                    raise ValueError(f"未定义角色：{tag}")
                row["text"] = _field(row["text"], 100000)
                row["tag"] = tag
                if type(row["gap"]) not in (int, float) or not 0 <= row["gap"] <= 60:
                    raise ValueError("段前留白应为 0 至 60 秒")
            mix = chapter.get("mix", {})
            if not 0 <= mix.get("volume", 1) <= 1.5 or type(mix.get("muted", False)) is not bool:
                raise ValueError("主音轨音量无效")
            for track in chapter["tracks"]:
                clip = track.get("editor", {})
                if not 0 <= clip.get("offset", 0) <= 600 or not 0 < clip.get("length", 1) <= 600:
                    raise ValueError("素材裁剪位置无效")
                _field(track["label"], 255)
                if track["kind"] not in ("音效", "音乐") or track["file"] not in draft["assets"]:
                    raise ValueError("音轨类型或素材无效")
                if not 0 <= track["start"] <= 14400 or not 0 <= track["gain"] <= 1.5:
                    raise ValueError("音轨起点或音量超出范围")
    except (KeyError, TypeError, AttributeError, OSError, OverflowError) as exc:
        raise ValueError("草稿格式无效") from exc


def chapter_rows(draft, index):
    chapter = draft["chapters"][index]
    return ([draft["opening"]] if index == 0 and draft.get("include_opening", True) else []) + [
        chapter["heading"],
        *chapter["lines"],
    ]


def voice_key(draft, row, engine):
    name, _, state = row["tag"].strip().partition("@")
    if engine in CLOUD_MODELS and name in {"?", "音"}:
        name = "旁白"
    role = next((r for r in draft["characters"] if r["name"] == name), {})
    # Only effective delivery affects a saved take. Keep legacy non-cloud keys stable.
    fields = [row["text"].strip(), row["tag"].strip(), {k: v for k, v in role.items() if k != "prompt"}, engine]
    if engine in CLOUD_MODELS:
        cue = "" if engine == "doubao3" else state_prompt(state)
        fields.append(row.get("prompt") or cue or role.get("prompt") or draft.get("prompt", ""))
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def extract_take(output, number=1):
    timeline = json.loads((output / "timelines" / f"{number:04d}.json").read_text(encoding="utf-8"))
    (segment,) = timeline["segments"]
    payload = io.BytesIO()
    with wave.open(str(output / ".voicebook" / f"chapter-{number:04d}.wav")) as source, wave.open(payload, "wb") as target:
        rate = source.getframerate()
        start = round(segment["start_ms"] * rate / 1000)
        source.setpos(start)
        target.setparams(source.getparams())
        target.writeframes(source.readframes(round(segment["end_ms"] * rate / 1000) - start))
    return payload.getvalue()


def write_snapshot(draft, directory):
    directory.mkdir(parents=True, exist_ok=True)
    chapters = []
    for index, chapter in enumerate(draft["chapters"]):
        rows = chapter_rows(draft, index)
        chapters.append(
            ScriptChapter(
                index + 1,
                chapter["title"],
                [
                    ScriptSegment(
                        r["tag"],
                        r["text"],
                        r.get("locator")
                        if r.get("source_text") and plain_text(r["source_text"]) == plain_text(r["text"])
                        else None,
                        prompt=r.get("prompt", ""),
                    )
                    for r in rows
                ],
                volume=chapter.get("volume"),
                source_key=chapter["source_key"],
            )
        )
    script = VoicebookScript(
        draft["title"],
        description=draft["description"],
        prompt=draft.get("prompt", ""),
        author=draft["author"],
        language=draft.get("language", "zh-CN"),
        characters=[ScriptCharacter(**role) for role in draft["characters"]],
        chapters=chapters,
        protagonist_voices=draft.get("protagonist_voices", {}),
    )
    path = directory / "studio.script"
    write_voicebook_script(script, path)
    parse_voicebook_script(path)
    (directory / "studio.json").write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
    metadata = {k: draft[k] for k in ("title", "author", "description", "cover")}
    (directory / "studio-metadata.json").write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
    return path


def store_audio(directory, payload):
    if len(payload) > 32 * 1024 * 1024:
        raise ValueError("音频素材超过 32 MB")
    try:
        with wave.open(io.BytesIO(payload), "rb") as audio:
            if (
                audio.getsampwidth() != 2
                or audio.getnchannels() not in (1, 2)
                or not 8000 <= audio.getframerate() <= 96000
                or not 0 < audio.getnframes() <= audio.getframerate() * 600
                or len(audio.readframes(audio.getnframes())) != audio.getnframes() * 2 * audio.getnchannels()
            ):
                raise ValueError("音频需要使用十分钟以内的 16 位 PCM")
    except (wave.Error, EOFError) as exc:
        raise ValueError("无效的 WAV 素材") from exc
    digest = hashlib.sha256(payload).hexdigest()
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as handle:
        handle.write(payload)
    Path(handle.name).replace(asset_path(directory, digest))
    return digest


def _write_narration(source, target, segments, rows, check, assets, draft, engine):
    # Voicebook prepends its own narrated chapter title. Our explicit title rows carry the selected voices.
    with wave.open(str(source), "rb") as audio, wave.open(str(target), "wb") as out:
        out.setparams(audio.getparams())
        rate = audio.getframerate()
        width = audio.getsampwidth() * audio.getnchannels()
        origin = segments[0]["start_ms"]
        audio.setpos(round(origin * rate / 1000))
        shift = -origin

        def copy_until(end):
            while audio.tell() < end:
                count = min(65536, end - audio.tell())
                block = audio.readframes(count)
                if not block:
                    raise ValueError("合成音频提前结束")
                out.writeframesraw(block)

        for segment, row in zip(segments, rows, strict=True):
            check()
            start, end = segment["start_ms"], segment["end_ms"]
            copy_until(round(start * rate / 1000))
            gap = row["gap"]
            if gap:
                out.writeframesraw(bytes(round(gap * rate) * width))
                shift += round(gap * 1000)
            segment["start_ms"] = start + shift
            take = row.get("take")
            replacement_asset = row.get("rendered_asset")
            if not replacement_asset and take and take["voice_key"] == voice_key(draft, row, engine):
                replacement_asset = take["asset"]
            if replacement_asset:
                path = asset_path(assets, replacement_asset)
                with wave.open(str(path)) as imported:
                    if imported.getparams()[:3] != audio.getparams()[:3]:
                        converted = target.parent / "segment.wav"
                        subprocess.run(
                            [
                                _ffmpeg_command(),
                                "-nostdin",
                                "-loglevel",
                                "error",
                                "-y",
                                "-i",
                                str(path),
                                "-ac",
                                str(audio.getnchannels()),
                                "-ar",
                                str(rate),
                                "-c:a",
                                "pcm_s16le",
                                str(converted),
                            ],
                            check=True,
                            timeout=90,
                        )
                        path = converted
                with wave.open(str(path)) as replacement:
                    if replacement.getparams()[:3] != audio.getparams()[:3]:
                        raise ValueError("历史录音格式与主音轨不一致")
                    out.writeframesraw(replacement.readframes(replacement.getnframes()))
                    shift += round(replacement.getnframes() * 1000 / rate) - (end - start)
                audio.setpos(round(end * rate / 1000))
            segment["end_ms"] = end + shift
        copy_until(audio.getnframes())
        return round(out.getnframes() * 1000 / rate)


def render_mix(draft, output, assets, control):

    draft = current_draft(draft)
    manifest_path = output / "manifest.v2.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    next_check = 0

    def check():
        nonlocal next_check
        if time.monotonic() >= next_check:
            control()
            next_check = time.monotonic() + 1

    for record in manifest["chapters"]:
        control()
        number = int(record["number"])
        # A resumed Voicebook run may retain a manifest that already references the mixed assets.
        # Always read the producer's original timeline when reassembling from its original WAV.
        chapter = draft["chapters"][number - 1]
        rows = [r for r in chapter_rows(draft, number - 1) if is_speakable(r["text"], manifest.get("engine"))]
        source = output / ".voicebook" / f"chapter-{number:04d}.wav"
        timeline = json.loads((output / "timelines" / f"{number:04d}.json").read_text(encoding="utf-8"))
        segments = timeline["segments"]
        if not rows or [s["text"] for s in segments] != [plain_text(r["text"]) for r in rows]:
            raise ValueError("合成时间轴与剧本不一致")
        target = output / "studio-mix"
        target.mkdir(exist_ok=True)
        final_audio = target / f"{number}.mp3"
        final_timeline = target / f"{number}.json"
        with tempfile.TemporaryDirectory(dir=target) as stage:
            narration = Path(stage) / "narration.wav"
            duration = _write_narration(source, narration, segments, rows, check, assets, draft, manifest["engine"])
            inputs = ["-i", str(narration)]
            filters = []
            master = chapter.get("mix", {})
            master_gain = 0 if master.get("muted") else master.get("volume", 1)
            mix_inputs = "[0:a]"
            if master_gain != 1:
                filters.append(f"[0:a]volume={float(master_gain)}[voice]")
                mix_inputs = "[voice]"
            for i, track in enumerate(chapter["tracks"], 1):
                asset = asset_path(assets, draft["assets"][track["file"]])
                inputs.extend(["-i", str(asset)])
                delay = round(track["start"] * 1000)
                with wave.open(str(asset)) as audio:
                    source_duration = audio.getnframes() / audio.getframerate()
                clip = track.get("editor", {})
                offset = float(clip.get("offset", 0))
                length = min(float(clip.get("length", source_duration)), source_duration - offset)
                if length <= 0:
                    raise ValueError("音轨起点超出素材时长")
                duration = max(duration, delay + round(length * 1000))
                filters.append(
                    f"[{i}:a]atrim=start={offset}:duration={length},asetpts=PTS-STARTPTS,volume={float(track['gain'])},adelay={delay}:all=1[t{i}]"
                )
                mix_inputs += f"[t{i}]"
            args = []
            if filters:
                filters.append(f"{mix_inputs}amix=inputs={len(chapter['tracks']) + 1}:normalize=0,alimiter=latency=1[m]")
                args = ["-filter_complex", ";".join(filters), "-map", "[m]"]
            tmp_audio = Path(stage) / "out.mp3"
            with subprocess.Popen(
                [
                    _ffmpeg_command(),
                    "-nostdin",
                    "-v",
                    "error",
                    *inputs,
                    *args,
                    "-ac",
                    "2",
                    "-codec:a",
                    "libmp3lame",
                    "-q:a",
                    "3",
                    str(tmp_audio),
                ],
            ) as process:
                try:
                    while process.poll() is None:
                        check()
                        try:
                            process.wait(timeout=1)
                        except subprocess.TimeoutExpired:
                            pass
                    if process.returncode:
                        raise ValueError("FFmpeg 混音失败")
                finally:
                    if process.poll() is None:
                        process.kill()
            control()
            tmp_audio.replace(final_audio)
        timeline["duration_ms"] = duration
        final_timeline.write_text(json.dumps(timeline, ensure_ascii=False), encoding="utf-8")
        record.update(
            audio=final_audio.relative_to(output).as_posix(),
            timeline=final_timeline.relative_to(output).as_posix(),
            duration_ms=duration,
            timeline_duration_ms=duration,
            size_bytes=final_audio.stat().st_size,
            sha256=hashlib.sha256(final_audio.read_bytes()).hexdigest(),
        )
    manifest["duration_ms"] = sum(ch["duration_ms"] for ch in manifest["chapters"])
    pending = output / "studio-manifest.tmp"
    pending.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    pending.replace(manifest_path)
