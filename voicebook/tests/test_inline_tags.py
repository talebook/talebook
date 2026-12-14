import hashlib
import json
import shutil
import wave

import pytest
from book2audio.books import BookChapter, BookDocument
from book2audio.inline_tags import CATALOG, escape_literal, has_sound, native_text, plain_text
from book2audio.inspection import inspect_book
from book2audio.script import parse_voicebook_script
from book2audio.tool_pipeline import _speech_chunks, generate_audio, is_speakable


def test_catalog_and_localized_cues():
    assert len(CATALOG) == len({t["zh"] for t in CATALOG}) == len({t["en"] for t in CATALOG}) == 82
    for item in CATALOG:
        for name in (item["zh"], item["en"], item["en"].upper(), *item.get("aliases", [])):
            text = f"[{name}]留下。"
            assert native_text(text) in [(f"[{key}]留下。", True) for key in (item["en"], item["zh"])]
            assert plain_text(text) == "留下。"
            assert has_sound(text) == (item["kind"] == "sound")
            assert plain_text(escape_literal(text)) == text


def test_escaped_unknown_and_mixed_tags():
    assert native_text(r"\[大喊\] [脚注] \[sobs]") == ("[大喊] [脚注] [sobs]", False)
    assert native_text(r"[惊讶]【消息】\[抽泣]") == ("[惊讶]【消息】［抽泣］", True)
    assert plain_text(r"[惊讶]【消息】\[抽泣]") == "【消息】[抽泣]"
    assert plain_text(r"\\[惊讶]路径\文件") == r"\路径\文件"
    assert plain_text("看[第12章]和[very  fast]。") == "看[第12章]和[very  fast]。"
    assert plain_text(escape_literal(r"路径\文件\[@名字][惊讶]\[抽泣]")) == r"路径\文件\[@名字][惊讶]\[抽泣]"


@pytest.mark.parametrize("engine", ["doubao3", "doubao", "edgetts", "openai", "qwen3tts"])
def test_chunk_boundaries_do_not_split_controls(engine):
    assert is_speakable("[sobs]", engine) == (engine == "doubao3")
    assert not is_speakable("[大喊]", engine)
    assert is_speakable(r"\[大喊]", engine)
    text = "天" * 298 + "[laughing hysterically]他又来了。"
    chunks = _speech_chunks(text, engine, 600)
    if engine in {"edgetts", "qwen3tts"}:
        assert chunks == ["天" * 298 + "他又来了。"]
    else:
        assert chunks == ["天" * 298, "[laughing hysterically]他又来了。"]
        at_limit = "天" * 292 + "[紧张][大喊]站住！"
        assert _speech_chunks(at_limit, engine, 600) == ["天" * 292, "[紧张][大喊]站住！"]


def test_source_text_remains_literal_with_original_locator(monkeypatch, tmp_path):
    raw = r"请阅读[大喊]、[sobs]、[@人物]和\[抽泣]。"
    book = BookDocument("试读", chapters=[BookChapter(1, "第一章", raw)])
    monkeypatch.setattr("book2audio.inspection.read_book", lambda _: book)
    path = tmp_path / "book.script"
    inspect_book("fixture.epub", path)
    (segment,) = parse_voicebook_script(path).chapters[0].segments
    assert segment.text == escape_literal(raw)
    assert plain_text(segment.text) == raw and native_text(segment.text) == (raw, False)
    assert segment.locator["end_char"] == len(raw)
    assert segment.locator["text_sha256"] == hashlib.sha256(raw.encode()).hexdigest()


@pytest.mark.parametrize("engine", ["edgetts", "doubao3"])
@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requires ffmpeg")
def test_generation_timeline_only_contains_words_and_cache_honors_cues(tmp_path, engine):
    class FakeSpeech:
        def __init__(self):
            self.requests = []

        def synthesize(self, text, voice, engine, output):
            self.requests.append(text)
            with wave.open(str(output), "wb") as stream:
                stream.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                stream.writeframes(b"\x01\x02" * 2400)

    source = """---
schema: voicebook-script
version: 2
---
## 角色表
旁白 | 旁白 | 人类 | 女 | 青年 | 中原 | | x1.0 |
杨间 | 主角 | 人类 | 男 | 青年 | 中原 | | x1.0 |
## 章节 1 | 开篇
[@杨间][惊讶] 现在？[叹气]好吧。
[@杨间][抽泣]
"""
    path = tmp_path / "source.script"
    synth = FakeSpeech()
    path.write_text(source)
    generate_audio(path, tmp_path, engine=engine, synthesizer=synth)
    timeline = json.loads((tmp_path / "timelines/0001.json").read_text())
    assert [s["text"] for s in timeline["segments"]] == (["现在？好吧。", ""] if engine == "doubao3" else ["现在？好吧。"])
    assert synth.requests == (
        ["开篇", "[惊讶]现在？[叹气]好吧。", "[抽泣]"] if engine == "doubao3" else ["开篇", "现在？好吧。"]
    )
    path.write_text(source.replace("[叹气]", "[吸气]"))
    synth.requests.clear()
    generate_audio(path, tmp_path, engine=engine, synthesizer=synth, resume=True)
    assert synth.requests == (["[惊讶]现在？[吸气]好吧。"] if engine == "doubao3" else [])
