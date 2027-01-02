import asyncio
import io
import json
import math
import struct
import tempfile
import wave
from pathlib import Path
from unittest import mock

import pytest
from book2audio.script import (
    ScriptChapter,
    ScriptCharacter,
    ScriptSegment,
    VoicebookScript,
    parse_voicebook_script,
    write_voicebook_script,
)

from tests import test_main
from tests.test_audiobook import AudiobookFixture
from tests.test_audiobook import setUpModule as setup_audio
from webserver import models
from webserver.migrate_db import ensure_studio_draft_capacity
from webserver.services import audiobook_studio as studio
from webserver.services.audiobook import CALL_TRACE_FILE, AudiobookStorage


def setUpModule():
    setup_audio()


def wav(frames, rate=8000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setparams((1, 2, rate, 0, "NONE", ""))
        out.writeframes(b"".join(struct.pack("<h", v) for v in frames))
    return buf.getvalue()


def test_preview_flushes_wav_frames_before_eof_and_rejects_truncation():
    from webserver.services.audiobook_preview import stream_wav

    source = io.BytesIO(wav([123] * 5000, 24000))
    flushed = []

    class Output(io.BytesIO):
        def flush(self):
            flushed.append(source.tell())

    result = Output()
    stream_wav(source, result)
    assert flushed[0] < len(source.getvalue())
    assert result.getvalue() == struct.pack("<h", 123) * 5000
    with pytest.raises(ValueError, match="不完整"):
        stream_wav(io.BytesIO(source.getvalue()[:-100]), io.BytesIO())


def draft_for(tmp_path):
    path = tmp_path / "book.script"
    write_voicebook_script(
        VoicebookScript(
            "试音",
            characters=[ScriptCharacter("旁白"), ScriptCharacter("林夏")],
            chapters=[
                ScriptChapter(1, "第一章", [ScriptSegment("旁白", "正文")], source_key="first"),
                ScriptChapter(2, "第二章", [ScriptSegment("林夏", "对白")], source_key="second"),
            ],
        ),
        path,
    )
    return studio.import_script(path)


def trace_call(path, chapter=1, error=None):
    from book2audio.call_trace import CallTrace

    trace = CallTrace(path)
    ident = trace.record(
        engine="doubao3", voice="voice", role="杨间", chapter=chapter, segment=2, chunk=1, attempt=1,
        text="[抽泣] 你好", instructions="低声", inline=True,
    )
    if error:
        trace.finish(ident, duration_ms=123, error=error)
    else:
        trace.finish(ident, duration_ms=123, audio_bytes=456)
    return ident


def test_existing_script_keeps_roles_order_sources_and_one_spoken_book_title(tmp_path):
    doc = draft_for(tmp_path)
    doc["chapters"].reverse()
    doc["opening"]["tag"] = "林夏"
    studio.validate(doc, tmp_path)
    script = parse_voicebook_script(studio.write_snapshot(doc, tmp_path / "version"))
    assert [c.source_key for c in script.chapters] == ["second", "first"]
    assert [s.text for s in script.chapters[0].segments] == ["试音", "第二章", "对白"]
    assert script.chapters[0].segments[0].tag == "林夏"
    assert [s.text for s in script.chapters[1].segments] == ["第一章", "正文"]


def test_legacy_draft_preserves_literal_brackets_and_v2_takes_match_their_actual_delivery(tmp_path):
    from book2audio.inline_tags import plain_text

    old = draft_for(tmp_path)
    old.pop("script_version")
    original = old["chapters"][1]["lines"][0]
    original.update(text="[抽泣] 是个标签。", source_text="[抽泣] 是个标签。")
    migrated = studio.current_draft(old)
    row = migrated["chapters"][1]["lines"][0]
    assert migrated["script_version"] == 2
    assert row["source_text"] == row["text"] == r"\[抽泣] 是个标签。"
    assert plain_text(row["text"]) == original["text"]
    assert studio.current_draft(migrated) is migrated
    row.update(tag="林夏@惊讶", text="[抽泣] 你回来了？[吸气]我……")
    row.update(source_text="你回来了？我……", locator={"paragraph": 2})
    before = studio.voice_key(migrated, row, "doubao3")
    migrated["characters"][1]["prompt"] = "轻柔"
    assert studio.voice_key(migrated, row, "doubao3") != before
    path = studio.write_snapshot(migrated, tmp_path / "v2")
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\nschema: voicebook-script\nversion: 2\n")
    assert "[@林夏][惊讶][抽泣] 你回来了？[吸气]我……" in text
    new = parse_voicebook_script(path).chapters[1].segments[-1]
    assert (new.tag, new.text, new.locator) == (row["tag"], row["text"], row["locator"])
    with pytest.raises(ValueError, match="版本"):
        studio.validate({**migrated, "script_version": 42}, tmp_path)


def test_legacy_workspace_migrates_the_entire_document_and_rejects_missing_speaker(tmp_path):
    from webserver.services.audiobook import ScriptValidationError, read_script_workspace, save_script_chapter

    draft_for(tmp_path)
    path = tmp_path / "book.script"
    old = path.read_text(encoding="utf-8").replace("schema: voicebook-script\nversion: 2", "格式: voicebook-script\n版本: 1")
    old = old.replace("[@旁白] 正文", "[旁白] [惊讶] 是原文。").replace("[@林夏]", "[林夏]")
    path.write_text(old, encoding="utf-8")
    version = read_script_workspace(path)["revision"]
    updated = save_script_chapter(path, 2, "[@林夏][抽泣] 回来了。[大喊]别走！", version)
    saved = path.read_text(encoding="utf-8")
    assert saved.startswith("---\nschema: voicebook-script\nversion: 2\n")
    assert r"[@旁白] \[惊讶] 是原文。" in saved
    assert updated["chapters"][1]["lines"] == ["[@林夏][抽泣] 回来了。[大喊]别走！"]
    with pytest.raises(ScriptValidationError):
        save_script_chapter(path, 2, "[抽泣] 不允许省略角色。", updated["revision"])
    assert path.read_text(encoding="utf-8") == saved


def test_detected_dialogue_keeps_its_prompt_from_source_to_frozen_studio(tmp_path):
    from book2audio.books import BookChapter, BookDocument
    from book2audio.inspection import inspect_book
    from book2audio.tool_pipeline import _segment_assignment
    from book2audio.voice_casting import assign_cast

    text = "杨间惊讶地说：他要走么？\n杨间说：“我不知道。”"
    book = BookDocument("试读", chapters=[BookChapter(1, "第一章", text)])
    source = tmp_path / "book.script"
    with mock.patch("book2audio.inspection.read_book", return_value=book):
        inspect_book("original.epub", source)
    doc = studio.import_script(source)
    studio.validate(doc, tmp_path)
    script = parse_voicebook_script(studio.write_snapshot(doc, tmp_path / "version"))
    segments = script.chapters[0].segments
    assert [line.text for line in segments[-4:]] == ["杨间惊讶地说：", "他要走么？", "杨间说：", "我不知道。"]
    for engine in ["openai", "doubao"]:
        cast = assign_cast(script.characters, script.chapters, engine)
        assert [_segment_assignment(line, script.character_map(), cast, script, engine)[0].direction
                for line in segments[-4:]] == ["", "请用惊讶的语气朗读。", "", ""]


def test_cloud_prompts_survive_reorder_and_chapter_only_snapshot(tmp_path):
    doc = draft_for(tmp_path)
    doc["prompt"] = "自然，舒缓。"
    doc["characters"][1]["prompt"] = "声音清亮"
    chapter = doc["chapters"][1]
    chapter["heading"]["prompt"] = "郑重"
    row = chapter["lines"][0]
    row.update(tag="林夏@惊讶", prompt=" 轻声，\n略带迟疑。 ")
    studio.validate(doc, tmp_path)
    frozen = {**doc, "chapters": [chapter], "include_opening": False}
    path = studio.write_snapshot(frozen, tmp_path / "partial")
    script = parse_voicebook_script(path)
    assert script.prompt == doc["prompt"]
    assert script.characters[1].prompt == "声音清亮"
    heading, sentence = script.chapters[0].segments
    assert heading.prompt == "郑重"
    assert (sentence.state, sentence.text, sentence.prompt) == ("惊讶", "对白", "轻声，\n略带迟疑。")
    assert "[@林夏][惊讶] 对白" in path.read_text(encoding="utf-8")
    imported = studio.import_script(path)
    assert imported["prompt"] == doc["prompt"]
    assert imported["chapters"][0]["lines"][1]["prompt"] == sentence.prompt


def test_saved_take_only_uses_effective_cloud_prompt(tmp_path):
    doc = draft_for(tmp_path)
    row = doc["chapters"][1]["lines"][0]
    edge = studio.voice_key(doc, row, "edgetts")
    raw = studio.voice_key(doc, row, "openai")
    doc["prompt"] = "清晰"
    project = studio.voice_key(doc, row, "openai")
    doc["characters"][1]["prompt"] = "紧张"
    role = studio.voice_key(doc, row, "openai")
    assert len({raw, project, role}) == 3
    assert studio.voice_key(doc, row, "edgetts") == edge
    row["tag"] = "林夏@惊讶"
    surprise = studio.voice_key(doc, row, "openai")
    doc["characters"][1]["prompt"] = "冷静"
    assert studio.voice_key(doc, row, "openai") == surprise
    row["prompt"] = "像在耳语"
    assert studio.voice_key(doc, row, "openai") != surprise


@pytest.mark.parametrize("bad", [501 * "长", 123, None])
def test_invalid_prompts_cannot_be_saved(tmp_path, bad):
    doc = draft_for(tmp_path)
    for target in (doc, doc["characters"][0], doc["opening"], doc["chapters"][0]["lines"][0]):
        target["prompt"] = bad
        with pytest.raises(ValueError, match="提示词"):
            studio.validate(doc, tmp_path)
        target.pop("prompt")


@pytest.mark.parametrize("platform,bundled", [("win32", True), ("win32", False), ("linux", True)])
def test_studio_resolves_windows_encoder_without_voicebook_child_path(platform, bundled):
    with mock.patch.object(studio.sys, "platform", platform), mock.patch.object(studio.Path, "is_file", return_value=bundled):
        command = studio._ffmpeg_command()
    if platform == "win32" and bundled:
        assert studio.Path(command).as_posix() == "C:/talebook/ffmpeg/ffmpeg.exe"
    else:
        assert command == "ffmpeg"


def test_mix_uses_actual_time_and_is_identical_on_retry(tmp_path):
    import subprocess

    doc = draft_for(tmp_path)
    chapter = doc["chapters"][0]
    chapter["lines"][0]["gap"] = 1.5
    chapter["lines"][0]["text"] = "За окном дождь."
    assets = tmp_path / "assets"
    signal = [round(9000 * math.sin(i / 4)) for i in range(800)]
    digest = studio.store_audio(assets, wav(signal))
    doc["assets"] = {"bell.wav": digest}
    chapter["tracks"] = [{"kind": "音效", "label": "铃", "start": 1.0, "gain": 0.7, "file": "bell.wav"}]
    output = tmp_path / "output"
    (output / ".voicebook").mkdir(parents=True)
    (output / "timelines").mkdir()
    (output / ".voicebook/chapter-0001.wav").write_bytes(wav(signal * 6))
    record = {"number": 1, "audio": "chapters/0001.mp3", "timeline": "timelines/0001.json"}
    (output / "manifest.v2.json").write_text(json.dumps({"engine": "edgetts", "chapters": [record]}))
    (output / record["timeline"]).write_text(
        json.dumps(
            {
                "segments": [
                    {"text": r["text"], "start_ms": 200 + i * 100, "end_ms": 300 + i * 100}
                    for i, r in enumerate(studio.chapter_rows(doc, 0))
                ]
            }
        )
    )

    def mix():
        studio.render_mix(doc, output, assets, lambda: None)
        record = json.loads((output / "manifest.v2.json").read_text())["chapters"][0]
        segments = json.loads((output / record["timeline"]).read_text())["segments"]
        assert [r["start_ms"] for r in segments] == [0, 100, 1700]
        return record

    # Producer timelines contain spoken text only. A sound-only row is silent on Edge.
    chapter["lines"][0]["text"] = "[紧张]За окном [抽泣]дождь."
    chapter["lines"].append(studio.line("旁白", "[叹气]"))
    first = mix()
    assert mix() == first
    # Output to a file and redirect all standard handles to DEVNULL: on Windows CI
    # the pytest process can have invalid inherited stdin/stderr handles, and
    # _get_handles() would fail with OSError [WinError 6] when duplicating them.
    pcm_path = tmp_path / "chapter-0001.pcm"
    subprocess.run(
        [
            studio._ffmpeg_command(),
            "-nostdin",
            "-v",
            "error",
            "-y",
            "-i",
            str(output / first["audio"]),
            "-ac",
            "1",
            "-ar",
            "8000",
            "-f",
            "s16le",
            str(pcm_path),
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
        timeout=120,
    )
    pcm = pcm_path.read_bytes()
    samples = [n[0] for n in struct.iter_unpack("<h", pcm)]
    assert max(abs(n) for n in samples[3200:4000]) < 20
    assert max(abs(n) for n in samples[8080:8720]) > 1000


def test_invalid_source_and_missing_assets_leave_previous_snapshot(tmp_path):
    doc = draft_for(tmp_path)
    path = studio.write_snapshot(doc, tmp_path / "version")
    before = path.read_bytes()
    doc["chapters"][0]["lines"][0]["tag"] = "未知角色"
    with pytest.raises(ValueError, match="未定义角色"):
        studio.validate(doc, tmp_path)
    assert before == path.read_bytes()
    with pytest.raises(ValueError):
        studio.store_audio(tmp_path, b"not audio")
    with pytest.raises(ValueError):
        studio.asset_path(tmp_path, "../other-book")


def test_studio_draft_column_preserves_large_json_on_upgrade(mysql_engine):
    from sqlalchemy import inspect, select
    from sqlalchemy.dialects.mysql import LONGTEXT

    table = models.AudiobookStudio.__table__
    table.create(mysql_engine)
    assert isinstance(next(c["type"] for c in inspect(mysql_engine).get_columns(table.name) if c["name"] == "draft"), LONGTEXT)
    with mysql_engine.begin() as conn:
        conn.exec_driver_sql("ALTER TABLE audiobook_studios MODIFY COLUMN draft TEXT NULL")
        conn.execute(table.insert().values(book_id=1, draft={"title": "原稿"}, latest_job_id=7, title="原稿"))
    ensure_studio_draft_capacity(mysql_engine)
    ensure_studio_draft_capacity(mysql_engine)
    with mysql_engine.begin() as conn:
        assert conn.scalar(select(table.c.draft)) == {"title": "原稿"}
        large = {"chapters": [{"text": "超过六十四千字节" * 25000}], "cover": "x" * 200000}
        conn.execute(table.update().values(draft=large))
        assert conn.scalar(select(table.c.draft)) == large


class TestStudioPermissions(AudiobookFixture, test_main.TestWithAdminUser):
    def create_project(self, **options):
        return self.json(
            "/api/book/1/audio-jobs",
            method="POST",
            body=json.dumps({"studio": True, "mode": "advanced", **options}),
        )

    def edition_action(self, ident, action):
        return self.json(f"/api/audio/{ident}", method="PATCH", body=json.dumps({"action": action}))

    def test_bge_launch_failure_leaves_inspected_project_editable(self):
        from webserver.services.audiobook import AudiobookScheduler, VoicebookProcess

        job = self.create_project()["job"]

        def inspect(job, args, *_):
            assert args[0] == "inspect"
            draft_for(Path(args[args.index("-o") + 1]).parent)
            return 0

        with (
            mock.patch.dict("os.environ", {"VOICEBOOK_BGE_MODEL": "local"}),
            mock.patch.object(VoicebookProcess, "run", side_effect=inspect),
            mock.patch.object(VoicebookProcess, "progress_version", return_value=1),
            mock.patch("webserver.services.studio_bge.start", side_effect=OSError) as start,
        ):
            assert AudiobookScheduler().run_once()
            start.assert_called_once()
        state = self.json("/api/book/1/audio-studio")
        assert state["jobs"][0]["id"] == job["id"]
        assert state["jobs"][0]["status"] == "awaiting_review"
        assert state["draft"]["chapters"][1]["lines"][0]["text"] == "对白"

    def test_tone_review_requires_current_project_access(self):
        self.addCleanup(setattr, self.user, "return_value", 1)
        self.user.return_value = 2
        job = self.create_project()["job"]
        key = job["config"]["studio_project"]
        url = f"/api/book/1/audio-studio/tone-review?project={key}"
        session = test_main.get_db()
        project = models.studio_project_query(session, 1, key).one()
        with tempfile.TemporaryDirectory() as temp:
            project.draft = draft_for(Path(temp))
        session.commit()
        with mock.patch("webserver.services.studio_bge.start", return_value={"status": "running"}) as start:
            assert self.json(url, method="POST", body="")["status"] == "running"
            assert self.fetch(url).headers["Cache-Control"] == "private, no-store"
            with mock.patch("webserver.handlers.base.BaseHandler.can_view_book", return_value=False):
                assert self.json(url)["err"] == "not_found"
            self.user.return_value = 3
            assert self.json(url)["err"] == "not_found"
            assert self.json(url, method="POST", body="")["err"] == "not_found"
            start.assert_called_once()

    def test_job_calls_are_private_scoped_to_one_book_project_and_job(self):
        self.addCleanup(setattr, self.user, "return_value", 1)
        self.user.return_value = 2
        first = self.create_project()["job"]
        key = first["config"]["studio_project"]
        url = f"/api/book/1/audio-studio/job/{first['id']}/calls"
        assert self.json(url)["calls"] == []
        directory = AudiobookStorage().job_dir(first["id"])
        directory.mkdir(parents=True, exist_ok=True)
        trace_call(directory / CALL_TRACE_FILE)
        assert self.fetch(url).headers["Cache-Control"] == "private, no-store"
        assert self.json(url)["calls"][0]["text"] == "[抽泣] 你好"
        assert "[抽泣]" not in str(self.json("/api/book/1/audio-studio"))
        with mock.patch("webserver.handlers.base.BaseHandler.can_view_book", return_value=False):
            assert self.json(url)["err"] == "not_found"
        with mock.patch.dict(test_main.main.CONF, {"ALLOW_AUDIOBOOK_STUDIO": False}):
            assert self.json(url)["err"] == "not_found"
        self.user.return_value = 3
        other = self.create_project()["job"]["config"]["studio_project"]
        assert self.json(url)["err"] == "not_found"
        assert self.json(url + "?project=" + key)["err"] == "not_found"
        self.user.return_value = 1
        assert self.json(url + "?project=" + key)["calls"][0]["role"] == "杨间"
        assert self.json(url + "?project=" + other)["err"] == "not_found"
        assert self.json(url.replace("book/1", "book/2") + "?project=" + key)["err"] == "not_found"
        self.user.return_value = None
        assert self.json(url)["err"] == "user.need_login"

    def test_job_calls_paginate_and_map_standalone_chapter_to_source_number(self):
        ident = self.create_project()["job"]["id"]
        url = f"/api/book/1/audio-studio/job/{ident}/calls"
        directory = AudiobookStorage().job_dir(ident)
        directory.mkdir(parents=True, exist_ok=True)
        first = trace_call(directory / CALL_TRACE_FILE)
        second = trace_call(directory / CALL_TRACE_FILE)
        page = self.json(url + "?limit=1")
        assert page["next_before"] == page["calls"][0]["id"] == second
        earlier = self.json(url + f"?before={second}")
        assert [row["id"] for row in earlier["calls"]] == [first] and earlier["next_before"] is None
        for params in ("chapter=0", "before=-1", "before=no", "limit=101", "chapter=9999999999999999999"):
            assert self.json(url + "?" + params)["err"] == "params.invalid"
        session = test_main.get_db()
        session.get(models.AudiobookJob, ident).chapter_selection = "7"
        session.commit()
        assert self.json(url + "?chapter=1")["calls"] == []
        assert [row["chapter"] for row in self.json(url + "?chapter=7")["calls"]] == [7, 7]

    def test_audition_script_respects_prompt_and_never_conflates_description(self):
        session = test_main.get_db()
        job = self.create_project()["job"]
        project = models.studio_project_query(session, 1, job["config"].get("studio_project")).one()
        with tempfile.TemporaryDirectory() as folder:
            draft = draft_for(Path(folder))
        draft["prompt"] = "平稳叙述"
        draft["characters"][0].update(voice_description="私有选角备注", prompt="旁白专用")
        row = draft["chapters"][1]["lines"][0]
        row.update(tag="林夏@惊讶", prompt="放慢语速")
        project.draft = draft
        existing = session.get(models.AudiobookJob, job["id"])
        existing.config = {**existing.config, "engine": "openai"}
        session.commit()
        endpoint = f"/api/book/1/audio-studio/line/{row['id']}/takes"
        scripts = []
        paths = []
        failed = False

        async def capture(*args, **kwargs):
            scripts.append(parse_voicebook_script(Path(args[args.index("generate") + 1])))
            paths.append(Path(kwargs["env"]["VOICEBOOK_TRACE_PATH"]))
            trace_call(paths[-1], error=TimeoutError("private response") if failed else None)
            if failed:
                return mock.Mock(returncode=1, wait=mock.AsyncMock(return_value=1))
            return mock.Mock(returncode=0, wait=mock.AsyncMock(return_value=0))

        def post(**extra):
            return self.json(endpoint, method="POST", body=json.dumps({"revision": project.revision, **extra}))

        settings = {"VOICEBOOK_COMMAND": "voicebook-tool", "VOICEBOOK_OPENAI_API_KEY": "fake", "AUDIOBOOK_MIN_FREE_GB": 0}
        with (
            mock.patch.dict(test_main.main.CONF, settings),
            mock.patch("webserver.handlers.audiobook_studio.asyncio.create_subprocess_exec", side_effect=capture),
            mock.patch.object(studio, "extract_take", return_value=wav([1] * 100)),
        ):
            preview = {"text": "他要走么？", "voice": "marin", "engine": "openai", "prompt": "请用惊讶的语气朗读。"}
            assert post(preview={**preview, "prompt": "太" * 501})["err"] == "params.invalid"
            assert not scripts
            assert post(preview={**preview, "text": "[抽泣]"})["err"] == "params.invalid"
            result = post(preview=preview)
            assert result["err"] == "ok" and result["calls"][0]["status"] == "succeeded"
            assert not paths[-1].exists()
            script = scripts.pop()
            assert not script.prompt and not script.characters[0].prompt and not script.characters[0].voice_description
            sentence = script.chapters[0].segments[0]
            assert (sentence.text, sentence.prompt) == (preview["text"], preview["prompt"])
            assert post(selection="白")["err"] == "ok"
            original = scripts.pop()
            assert original.prompt == draft["prompt"]
            assert [(c.segments[0].tag, c.segments[0].prompt) for c in original.chapters] == [("林夏@惊讶", "放慢语速")] * 2
            assert "calls" not in self.json(endpoint)["takes"][0]
            failed = True
            result = post(preview=preview)
            assert result["err"] == "voicebook.unavailable" and result["calls"][0]["status"] == "failed"
            assert "private response" not in str(result) and "fake" not in str(result)
            assert not paths[-1].exists()

    def test_independent_readers_publish_and_restore_same_book(self):
        self.addCleanup(setattr, self.user, "return_value", 1)
        endpoint = "/api/book/1/audio-studio"
        self.user.return_value = 2
        user = self.json("/api/user/info")["user"]
        assert not user["is_admin"] and user["can_use_audio_studio"]
        first = self.create_project(studio_title="演绎甲")["job"]
        assert "studio_owner" not in first["config"]
        key = first["config"]["studio_project"]
        assert self.create_project()["job"]["id"] == first["id"]
        assert self.json(endpoint)["can_publish"]
        assert self.json(endpoint + "/assets", method="POST", body=wav([100] * 200))["err"] == "ok"

        self.user.return_value = 3
        assert self.json("/api/audio-studios")["projects"] == []
        assert self.json(endpoint + "?project=" + key)["err"] == "not_found"
        assert self.json(endpoint + "/assets?project=" + key, method="POST", body=wav([0] * 100))["err"] == "not_found"
        assert self.create_project(studio_project=key)["err"] == "not_found"
        second = self.create_project(studio_title="演绎乙")["job"]
        assert second["config"]["studio_project"] != key
        assert [j["id"] for j in self.json(endpoint)["jobs"]] == [second["id"]]
        assert [card["title"] for card in self.json("/api/audio-studios")["projects"]] == ["演绎乙"]

        session = test_main.get_db()
        a, b = first["edition_id"], second["edition_id"]
        for job in (first, second):
            session.get(models.AudiobookJob, job["id"]).status = "completed"
            session.get(models.AudiobookEdition, job["edition_id"]).status = "ready"
        config = session.get(models.AudiobookEdition, a).config
        storage = AudiobookStorage()
        assert storage.studio_assets(1, config).exists()
        assert not storage.studio_assets(1, session.get(models.AudiobookEdition, b).config).exists()
        newer = models.AudiobookEdition(book_id=1, created_by=2, status="ready", config={**config, "revision_number": 2})
        session.add(newer)
        session.commit()
        c = newer.id

        assert self.edition_action(a, "publish")["err"] == "permission.not_admin"
        assert self.edition_action(b, "publish")["err"] == "ok"
        self.user.return_value = 2
        assert self.edition_action(a, "delete")["err"] == "permission.not_admin"
        assert self.edition_action(a, "publish")["err"] == "ok"
        assert self.edition_action(c, "publish")["err"] == "ok"
        self.user.return_value = 1
        with mock.patch.dict(test_main.main.CONF, {"AUDIOBOOK_BACKUP_RETENTION": 0}):
            assert self.json("/api/book/1/audio-backups", method="DELETE")["deleted_count"] == 0
        self.user.return_value = 2
        assert {book["edition"]["id"] for book in self.json("/api/audios")["books"]} == {b, c}
        assert self.edition_action(a, "rollback")["err"] == "ok"
        self.user.return_value = None
        assert {book["edition"]["id"] for book in self.json("/api/audios/home")["recent"]} == {a, b}
        assert {e["id"] for e in self.json("/api/book/1/audios")["editions"]} == {a, b}
        assert self.json("/api/audio-studios")["err"] == "user.need_login"

    def test_switch_and_book_read_access_apply_to_existing_projects(self):
        self.addCleanup(setattr, self.user, "return_value", 1)
        self.user.return_value = 2
        first = self.create_project()["job"]
        endpoint = "/api/book/1/audio-studio?project=" + first["config"]["studio_project"]
        with mock.patch("webserver.handlers.base.BaseHandler.can_view_book", return_value=False):
            assert self.json(endpoint)["err"] == "not_found"
            assert self.json("/api/audio-studios")["projects"] == []
            assert self.create_project()["err"] != "ok"
        with mock.patch.dict(test_main.main.CONF, {"ALLOW_AUDIOBOOK_STUDIO": False}):
            assert not self.json("/api/user/info")["user"]["can_use_audio_studio"]
            assert not self.json("/api/book/1/audios")["generation"]["permitted"]
            assert self.json("/api/audio-studios")["err"] == "permission"
            assert self.create_project()["err"] == "permission"
            assert self.json(endpoint)["err"] == "not_found"
            assert self.json("/api/audio-jobs")["jobs"] == []
            assert self.edition_action(first["edition_id"], "publish")["err"] == "permission.not_admin"
            self.user.return_value = 1
            assert self.json("/api/user/info")["user"]["can_use_audio_studio"]
            assert self.json(endpoint)["err"] == "ok"
            assert self.create_project()["err"] == "ok"

    def test_history_is_one_card_per_visible_book_with_paginated_jobs_and_distinct_editions(self):
        session = test_main.get_db()
        edition = models.AudiobookEdition(book_id=1, created_by=1, status="published", config={"revision_number": 3})
        session.add(edition)
        session.flush()
        for index in range(52):
            session.add(
                models.AudiobookJob(
                    book_id=1,
                    edition_id=edition.id,
                    creator_id=1,
                    status="completed",
                    config={"studio": index == 51},
                )
            )
        session.commit()

        assert self.json("/api/audio-studios")["projects"] == []
        shelf = "/api/audio-studios?include_legacy=1"
        (card,) = self.json(shelf)["projects"]
        assert card["legacy"] and card["book_id"] == 1 and card["title"]
        assert card["versions"] == 1 and card["published"] and card["published_version"] == 3

        url = "/api/audio-jobs?legacy_book_id=1"
        page = self.json(url)
        assert len(page["jobs"]) == 50
        assert not any(job["config"].get("studio") for job in page["jobs"])
        assert page["next_before"] == page["jobs"][-1]["id"]
        last = self.json(f"{url}&before={page['next_before']}")
        (oldest,) = last["jobs"]
        assert oldest["id"] < page["next_before"] and last["next_before"] is None
        bookmark = f"/api/audio-jobs?job_id={oldest['id']}"
        assert [job["id"] for job in self.json(bookmark)["jobs"]] == [oldest["id"]]
        assert self.json(url + "&before=-1")["err"] == "params.invalid"
        self.user.return_value = 2
        try:
            assert self.json(shelf)["projects"] == []
            assert self.json(bookmark)["jobs"] == []
            assert self.json(url)["jobs"] == []
        finally:
            self.user.return_value = 1

    def test_streamed_preview_is_private_revision_checked_and_never_saves_a_partial_take(self):
        from webserver.services.audiobook import AudiobookStorage

        self.addCleanup(setattr, self.user, "return_value", 1)
        job = self.create_project()["job"]
        session = test_main.get_db()
        project = session.query(models.AudiobookStudio).filter_by(book_id=1).one()
        directory = AudiobookStorage().job_dir(job["id"])
        directory.mkdir(parents=True, exist_ok=True)
        draft = draft_for(directory)
        project.draft = draft
        project.revision = 1
        session.commit()
        url = "/api/book/1/audio-studio/line/" + draft["opening"]["id"] + "/takes"
        preview = {"stream": True, "engine": "edgetts", "voice": "zh-CN-YunxiaNeural", "text": "第一句。"}

        def request(revision=1):
            return self.fetch(url, method="POST", body=json.dumps({"revision": revision, "preview": preview}))

        proc = mock.Mock(returncode=0)
        proc.wait = mock.AsyncMock(return_value=0)
        proc.stdout = asyncio.StreamReader()
        proc.stdout.feed_data(b"\x01\x00" * 9000)
        proc.stdout.feed_eof()
        with mock.patch.dict(test_main.main.CONF, {"VOICEBOOK_COMMAND": "voicebook-tool"}), mock.patch(
            "webserver.handlers.audiobook_studio.asyncio.create_subprocess_exec", return_value=proc
        ) as spawn:
            assert json.loads(request(0).body)["err"] == "revision.conflict"
            self.user.return_value = None
            assert json.loads(request().body)["err"] == "user.need_login"
            self.user.return_value = 3
            assert json.loads(request().body)["err"] == "state.invalid"
            self.user.return_value = 1
            spawn.assert_not_called()
            reply = request()
            assert reply.headers["Content-Type"].startswith("application/x-ndjson")
            first, second, end = map(json.loads, reply.body.splitlines())
            assert first["pcm"] and second["pcm"] and end == {"err": "ok", "done": True, "calls": []}
            from book2audio.cloud_tts import VOICES

            for engine in ("doubao", "doubao3", "openai"):
                preview.update(engine=engine, voice=VOICES[engine][0][0], prompt="轻声朗读")
                proc.stdout = mock.Mock(read=mock.AsyncMock(side_effect=[b"4567", b""]))
                with mock.patch.dict(test_main.main.CONF, {"VOICEBOOK_DOUBAO_API_KEY":"db", "VOICEBOOK_OPENAI_API_KEY":"oa"}):
                    assert json.loads(request().body.splitlines()[-1])["done"]
                    env = spawn.call_args.kwargs["env"]
                    assert ("VOICEBOOK_DOUBAO_API_KEY" in env) == engine.startswith("doubao")
                    assert ("VOICEBOOK_OPENAI_API_KEY" in env) == (engine == "openai")
                    assert json.loads(proc.stdin.write.call_args.args[0])["prompt"] == "轻声朗读"
            preview.update(engine="edgetts", voice="zh-CN-YunxiaNeural")
            proc.wait.return_value = 1
            proc.stdout = mock.Mock(read=mock.AsyncMock(side_effect=[b"\x01\x00", b""]))
            assert json.loads(request().body.splitlines()[-1])["err"] == "voicebook.unavailable"
            assert self.json(url)["takes"] == []

    def test_private_previews_and_drafts_check_current_generation_access(self):
        with mock.patch.dict(test_main.main.CONF, {"AUDIOBOOK_OWNER_GENERATE": False}):
            response = self.json(
                "/api/book/1/audio-jobs", method="POST", body=json.dumps({"mode": "advanced", "studio": True})
            )
            assert response["err"] == "ok"
            assert self.json("/api/book/1/audio-studio")["err"] == "ok"
            session = test_main.get_db()
            job = session.get(models.AudiobookJob, response["job"]["id"])
            job.creator_id = 2
            session.commit()
            self.user.return_value = 2
            try:
                assert self.json("/api/book/1/audio-studio")["err"] == "not_found"
                assert self.json("/api/audio-studios")["projects"] == []
                assert self.json("/api/audio-jobs")["jobs"] == []
                assert (
                    self.json(
                        f"/api/audio-job/{response['job']['id']}", method="PATCH", body=json.dumps({"action": "cancel"})
                    )["err"]
                    == "not_found"
                )
                assert self.json("/api/book/1/audio-studio/assets", method="POST", body=wav([1] * 10))["err"] == "not_found"
                assert self.fetch(f"/media/audio-studio/{response['job']['edition_id']}/chapter/1.mp3").code == 404
                self.user.return_value = None
                assert self.json("/api/book/1/audio-studio")["err"] == "user.need_login"
            finally:
                self.user.return_value = 1
                session = test_main.get_db()
                session.query(models.AudiobookStudio).filter_by(book_id=1).delete()
                session.commit()

    def test_status_only_casting_requires_current_job_attempt_and_permission(self):
        from webserver.services.audiobook import AudiobookStorage

        endpoint = "/api/book/1/audio-studio?status=1&casting=1"
        response = self.json("/api/book/1/audio-jobs", method="POST", body=json.dumps({"mode": "advanced", "studio": True}))
        session = test_main.get_db()
        job = session.get(models.AudiobookJob, response["job"]["id"])
        try:
            job.data = {**job.data, "voicebook_invocation": {"attempt_id": "current"}}
            job.status = "inspecting"
            session.commit()
            path = AudiobookStorage().job_dir(job.id) / "casting.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"attempt_id": "old", "characters": []}))
            assert "casting" not in self.json(endpoint)
            path.write_text(json.dumps({"attempt_id": "current", "characters": [{"name": "杨间"}]}))
            state = self.json(endpoint)
            assert "draft" not in state and state["casting"] == {"characters": [{"name": "杨间"}]}
            assert "casting" not in self.json("/api/book/1/audio-studio")
            assert "casting" not in self.json(endpoint + "&project=" + "a" * 32)
            job.cancel_requested = True
            session.commit()
            assert "casting" not in self.json(endpoint)
            self.user.return_value = None
            assert self.json(endpoint)["err"] == "user.need_login"
        finally:
            self.user.return_value = 1
            session.query(models.AudiobookStudio).filter_by(book_id=1).delete()
            session.commit()


def test_bge_review_is_optional_deduplicated_and_does_not_edit(tmp_path, monkeypatch):
    from webserver.services import studio_bge

    doc = draft_for(tmp_path)
    line = doc["chapters"][1]["lines"][0]
    for fields in ({"tag": "林夏@惊讶"}, {"locked": True}, {"prompt": "小声"}, {"take": {"asset": "a"}},
                   {"text": "[开心]对白"}, {"tag": "音"}):
        doc["chapters"][1]["lines"].append({**line, **fields})
    monkeypatch.delenv("VOICEBOOK_BGE_MODEL", raising=False)
    assert studio_bge.start(tmp_path, doc)["status"] == "unavailable"
    monkeypatch.setenv("VOICEBOOK_BGE_MODEL", "local")
    with mock.patch.object(studio_bge._executor, "submit") as submit:
        state = studio_bge.start(tmp_path, doc)
        assert state["status"] == studio_bge.start(tmp_path, doc)["status"] == "running"
        submit.assert_called_once()
        worker, *args = submit.call_args.args
    with mock.patch.object(studio_bge.subprocess, "run") as run:
        run.return_value.stdout = '["[开心]", "[不支持]"]\n'
        worker(*args)
        assert len(run.call_args.kwargs["input"].splitlines()) == 1
    result = studio_bge.status(tmp_path)
    assert result["suggestions"] == [{"id": line["id"], "tag": "林夏", "text": "对白", "tags": ["[开心]"]}]
    assert line["text"] == "对白"
    with mock.patch.object(studio_bge._executor, "submit") as submit:
        studio_bge.start(tmp_path, doc)
        worker, *args = submit.call_args.args
    with mock.patch.object(studio_bge.subprocess, "run", side_effect=OSError):
        worker(*args)
    assert studio_bge.status(tmp_path)["status"] == "failed"
    assert not (tmp_path / "bge.lock").exists()
