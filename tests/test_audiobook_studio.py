import io
import json
import math
import struct
import wave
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
from tests.test_audiobook import AudiobookFixture, setUpModule as setup_audio
from tests.test_reader_identity import mysql_engine  # noqa: F401 - shared isolated database fixture
from webserver import models
from webserver.migrate_db import ensure_studio_draft_capacity
from webserver.services import audiobook_studio as studio


def setUpModule():
    setup_audio()


def wav(frames, rate=8000):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setparams((1, 2, rate, 0, "NONE", ""))
        out.writeframes(b"".join(struct.pack("<h", v) for v in frames))
    return buf.getvalue()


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


def test_mix_uses_actual_time_and_is_identical_on_retry(tmp_path):
    import subprocess

    doc = draft_for(tmp_path)
    chapter = doc["chapters"][0]
    chapter["lines"][0]["gap"] = 1.5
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

    first = mix()
    assert mix() == first
    pcm = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", str(output / first["audio"]), "-ac", "1", "-ar", "8000", "-f", "s16le", "pipe:1"]
    )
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
