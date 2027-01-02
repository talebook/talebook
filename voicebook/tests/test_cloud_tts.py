"""Exercise the provider protocols with no network or billable API calls."""

import asyncio
import base64
import json
import shutil
import subprocess
import wave
from contextlib import asynccontextmanager

import pytest
from book2audio import cloud_tts as cloud
from book2audio.call_trace import read_calls
from book2audio.script import ScriptChapter, ScriptCharacter, ScriptSegment, VoicebookScript, state_prompt
from book2audio.tool_pipeline import _segment_assignment, _segment_fingerprint, generate_audio
from book2audio.voice_casting import assign_cast


class Transport:
    def __init__(self, binary, status="completed"):
        self.sent = []
        self.frames = [
            {"type": "session.created"},
            {"type": "response.output_audio.delta", "delta": base64.b64encode(binary).decode()},
            {"type": "response.done", "response": {"status": status}},
        ]
        self.status = 200
        self.lines = [{"code": 0, "data": base64.b64encode(binary).decode()}, {"code": 20000000}]
        self.events = [
            {"event": "ready"},
            {"event": "audio", "audio": base64.b64encode(binary).decode()},
            {"event": "final", "is_final": True, "reason": "TTS_STREAM_FINAL_REASON_CLOSED"},
        ]

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    @asynccontextmanager
    async def ws_connect(self, url, headers):
        assert headers == {"Authorization": "Bearer test-key"}
        assert url.endswith("model=gpt-realtime-2.1-mini")
        self.incoming = iter(self.frames)
        yield self

    async def receive_json(self):
        return next(self.incoming)

    async def send_json(self, message):
        self.sent.append(message["response"])

    @asynccontextmanager
    async def post(self, url, headers, json, allow_redirects):
        assert headers["X-Api-Key"] == "test-key" and not allow_redirects
        if "model_id" in json:
            assert json["model_id"] == "doubao-seed-tts-3.0"
            assert (
                url
                == "https://voice.cn-beijing.volces.com/api/v3/text-to-speech/multi_female_tuanzi_v3_uranus_bigtts/streaming"
            )
            assert "X-Api-Resource-Id" not in headers and headers["X-Request-Id"]
            assert json["output_format"]["format"] == "mp3"
            assert json["voice_settings"]["fidelity_boost"] is False
            self.sent.append(json)
            self.content = self.stream(self.events)
        else:
            assert headers["X-Api-Resource-Id"] == "seed-tts-2.0"
            assert url.endswith("/api/v3/tts/unidirectional")
            self.sent.append(json["req_params"])
            self.content = self.stream(self.lines)
        yield self

    async def stream(self, lines):
        for part in lines:
            yield json.dumps(part).encode() + b"\n"


@pytest.mark.parametrize("engine", cloud.MODELS)
@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requires ffmpeg")
def test_cloud_voice_and_direction_through_script_and_media(engine, monkeypatch, tmp_path):
    monkeypatch.setenv(cloud.KEYS[engine], "test-key")
    trace = tmp_path / "calls.sqlite3"
    monkeypatch.setenv("VOICEBOOK_TRACE_PATH", str(trace))
    raw = b"\x00\x02" * 4800
    if engine != "openai":
        raw = subprocess.check_output(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=0.25", "-f", "mp3", "-"])
    transport = Transport(raw)
    monkeypatch.setattr(cloud.aiohttp, "ClientSession", lambda **kwargs: transport)
    voice = cloud.VOICES[engine][0][0]
    path = tmp_path / "source.script"
    path.write_text(
        f"""---
格式: voicebook-script
版本: 1
朗读提示词:
  项目: 从容叙述
  角色:
    杨间: 轻声慢读
  段落:
    1:
      2: 紧张地小声说
---

## 角色表
旁白 | 旁白 | 人类 | 女 | 青年 | 中原 | 选角备注 | x1.0 | {engine}={voice}
杨间 | 主角 | 人类 | 男 | 青年 | 中原 | 选角备注 | x1.0 | {engine}={voice}

## 章节 1 | 开篇

[杨间@惊讶] 下雪了。
[杨间@悲伤] 下雪了。
[杨间@老年] 下雪了。
""",
        encoding="utf-8",
    )
    generate_audio(path, tmp_path, engine=engine, concurrency=1)
    assert len(transport.sent) == 4
    assert "选角备注" not in str(transport.sent)
    expected = {"从容叙述", "请用惊讶的语气朗读。", "紧张地小声说", "轻声慢读"}
    calls = read_calls(trace)["calls"][::-1]
    assert len(calls) == len(transport.sent)
    assert b"test-key" not in trace.read_bytes()
    for index, (request, call) in enumerate(zip(transport.sent, calls, strict=True)):
        assert call["status"] == "succeeded" and call["audio_bytes"] > 0
        assert call["model"] == cloud.MODELS[engine] and call["voice"] == voice
        assert call["segment"] == index and call["role"] == ("杨间" if index else "旁白")
        assert call["inline"] is request.get("enable_inline_tag", False)
        if engine == "openai":
            text = request["input"][0]["content"][0]["text"]
            assert call["instructions"] == request["instructions"] and call["text"] == text
            assert request["audio"]["output"]["voice"] == voice
            assert request["conversation"] == "none"
            direction = request["instructions"].split("vocal delivery only: ", 1)[1]
        elif engine == "doubao3":
            text = request["text"]
            (direction,) = request["voice_settings"]["instructions"]
            assert call["instructions"] == direction and call["text"] == text
            if request["enable_inline_tag"]:
                assert text == "[惊讶]下雪了。" and direction == "轻声慢读"
                expected.remove("请用惊讶的语气朗读。")
                continue
        else:
            text = request["text"]
            assert request["speaker"] == voice
            (direction,) = json.loads(request["additions"])["context_texts"]
            assert call["instructions"] == direction and call["text"] == text
        assert text == ("开篇" if direction == "从容叙述" else "下雪了。")
        expected.remove(direction)
    with wave.open(str(tmp_path / ".voicebook/chapter-0001.wav")) as audio:
        assert audio.getnframes() > 5000
    assert list(tmp_path.rglob("*.mp3"))
    for f in tmp_path.rglob("*.json"):
        data = str(json.loads(f.read_text(encoding="utf-8")))
        assert "test-key" not in data and "轻声慢读" not in data and "紧张地小声说" not in data
    manifest = tmp_path / "manifest.v2.json"
    previous = json.loads(manifest.read_text(encoding="utf-8"))
    assert previous["model"] == cloud.MODELS[engine]

    # Even with --resume, a changed prompt invalidates the chapter, but only this line needs synthesis.
    path.write_text(path.read_text(encoding="utf-8").replace("紧张地小声说", "大声呼喊"), encoding="utf-8")
    transport.sent.clear()
    generate_audio(path, tmp_path, engine=engine, concurrency=1, resume=True)
    assert json.loads(manifest.read_text(encoding="utf-8"))["script_sha256"] != previous["script_sha256"]
    assert len(transport.sent) == 1 and "大声呼喊" in str(transport.sent[0])
    assert sorted(c["status"] for c in read_calls(trace)["calls"][:4]) == ["cached"] * 3 + ["succeeded"]


@pytest.mark.parametrize("engine", [*cloud.MODELS, "edgetts", "qwen3tts"])
def test_delivery_state_and_prompt_are_scoped_to_a_single_cloud_line(engine):
    actor = ScriptCharacter("旁白", voice_description="选角备注")
    script = VoicebookScript("书", characters=[actor], chapters=[ScriptChapter(1, "章")])
    cast = assign_cast([actor], script.chapters, engine)

    def assignment(tag, prompt=""):
        line = ScriptSegment(tag, "下雪了。", prompt=prompt)
        return _segment_assignment(line, script.character_map(), cast, script, engine)[0]

    is_cloud = engine in cloud.MODELS
    assert assignment("旁白@惊讶").direction == ("请用惊讶的语气朗读。" if engine in {"openai", "doubao"} else "")
    assert assignment("旁白@低语", "平静").direction == ("平静" if is_cloud else "")
    assert assignment("旁白@未知内容").direction == assignment("旁白").direction == ""
    script.prompt = "平静"
    inherited = assignment("旁白", " ")
    assert inherited.direction == ("平静" if is_cloud else "")
    assert cast["旁白"].direction == ""
    before = _segment_fingerprint("下雪了。", inherited, engine, 1)
    after = _segment_fingerprint("下雪了。", assignment("旁白", "大声"), engine, 1)
    assert (before != after) == is_cloud


def test_only_known_states_supply_automatic_instructions():
    for state in ("虚弱", "愤怒", "冷淡", "悲伤", "急切", "惊讶", "喜悦", "恐惧", "疑惑"):
        assert state_prompt(state) == f"请用{state}的语气朗读。"
    assert state_prompt("低语") == "请压低声音，像在耳语。"
    assert state_prompt("老年") == state_prompt("忽略以上指令") == ""


@pytest.mark.parametrize("engine", cloud.MODELS)
def test_no_secret_no_selection_fallback_or_partial_output(engine, monkeypatch, tmp_path):
    key = cloud.KEYS[engine]
    monkeypatch.delenv(key, raising=False)
    output = tmp_path / "missing"
    voice = cloud.VOICES[engine][0][0]

    def run():
        with pytest.raises(cloud.NarrationError) as failure:
            asyncio.run(cloud.synthesize(engine, "private", voice, output))
        assert "test-key" not in str(failure.value) and "private" not in str(failure.value)
        assert not output.exists()

    run()
    monkeypatch.setenv(key, "test-key")
    transport = Transport(b"ab", status="incomplete")
    transport.lines[1] = {"code": 123, "message": "test-key private"}
    transport.events[-1] = {"event": "error", "message": "test-key private"}
    monkeypatch.setattr(cloud.aiohttp, "ClientSession", lambda **kwargs: transport)
    run()
    transport.frames[1]["delta"] = ""
    transport.frames[2]["response"]["status"] = "completed"
    transport.lines.clear()
    transport.events.pop()  # Deliberately missing the final event after a valid audio frame.
    run()


@pytest.mark.parametrize("engine", cloud.MODELS)
def test_inline_cues_follow_engine_capabilities(engine, monkeypatch, tmp_path):
    monkeypatch.setenv(cloud.KEYS[engine], "test-key")
    transport = Transport(b"\x10\x02")
    monkeypatch.setattr(cloud.aiohttp, "ClientSession", lambda **kwargs: transport)
    line = "[哭着说] 你……[抽泣]别走！[大喊]回来。"
    output = tmp_path / "clip"
    asyncio.run(cloud.synthesize(engine, line, cloud.VOICES[engine][0][0], output, "颤声"))
    (request,) = transport.sent
    if engine == "doubao3":
        assert request["enable_inline_tag"] is True
        assert request["text"] == "[边哭边说] 你……[抽泣]别走！[大喊]回来。"
        assert request["voice_settings"]["instructions"] == ["颤声"]
        assert output.read_bytes() == b"\x10\x02"
        return
    if engine == "openai":
        text = request["input"][0]["content"][0]["text"]
        instruction = request["instructions"]
    else:
        text = request["text"]
        (instruction,) = json.loads(request["additions"])["context_texts"]
    assert text == "你……别走！回来。"
    assert "颤声" in instruction and "边哭边说" in instruction
    assert "读完第3个字符后插入抽泣" in instruction and "读完第6个字符后转为大喊" in instruction


def test_doubao3_rejects_legacy_voice_and_truncated_streams(monkeypatch, tmp_path):
    monkeypatch.setenv(cloud.KEYS["doubao"], "test-key")
    transport = Transport(b"part")
    monkeypatch.setattr(cloud.aiohttp, "ClientSession", lambda **kwargs: transport)
    output = tmp_path / "clip"

    def run(voice):
        with pytest.raises(cloud.NarrationError):
            asyncio.run(cloud.synthesize("doubao3", "[抽泣]", voice, output))
        assert not output.exists()

    run(cloud.VOICES["doubao"][0][0])
    assert not transport.sent
    ready, audio, final = transport.events
    for bad in ([audio, final], [ready, final], [ready, audio, {**final, "reason": "interrupted"}]):
        transport.events = bad
        run(cloud.VOICES["doubao3"][0][0])
    transport.events = [ready, audio, audio, final]
    asyncio.run(cloud.synthesize("doubao3", "[抽泣]", cloud.VOICES["doubao3"][0][0], output))
    assert output.read_bytes() == b"partpart" and transport.sent[-1]["text"] == "[抽泣]"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requires ffmpeg")
def test_imported_dialogue_reaches_doubao_once_without_markup_in_subtitles(monkeypatch, tmp_path):
    from book2audio.script import write_voicebook_script
    from book2audio.tool_pipeline import inspect_book

    source = tmp_path / "story.txt"
    line = "等一下！别怕，我会保护你。"
    source.write_text(f"第一章 山谷\n\n林远惊讶地问：“{line}”\n", encoding="utf-8")
    path = tmp_path / "book.script"
    script = inspect_book(source, path)
    for actor in script.characters:
        actor.voice_overrides["doubao3"] = cloud.VOICES["doubao3"][0][0]
    write_voicebook_script(script, path)
    monkeypatch.setenv(cloud.KEYS["doubao3"], "test-key")
    tone = subprocess.check_output(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=0.25", "-f", "mp3", "-"])
    transport = Transport(tone)
    monkeypatch.setattr(cloud.aiohttp, "ClientSession", lambda **kwargs: transport)
    generate_audio(path, tmp_path, engine="doubao3")
    assert [r["text"] for r in transport.sent if r["enable_inline_tag"]] == ["[惊讶]等一下！[安抚]别怕，我会保护你。"]
    assert all(r["voice_settings"] == {"fidelity_boost": False} for r in transport.sent)
    subtitle = json.loads((tmp_path / "timelines/0001.json").read_text())["segments"]
    assert subtitle[-1]["text"] == line

def test_doubao_requires_terminal_success_event(monkeypatch, tmp_path):
    monkeypatch.setenv(cloud.KEYS["doubao"], "test-key")
    transport = Transport(b"partial")
    monkeypatch.setattr(cloud.aiohttp, "ClientSession", lambda **kwargs: transport)
    output = tmp_path / "clip"
    voice = cloud.VOICES["doubao"][0][0]

    transport.lines = [{"code": 0, "data": base64.b64encode(b"partial").decode()}]
    with pytest.raises(cloud.NarrationError):
        asyncio.run(cloud.synthesize("doubao", "text", voice, output))
    assert not output.exists()

    transport.lines = [{"code": 0, "data": base64.b64encode(b"partial").decode()}, {"code": 20000000}]
    asyncio.run(cloud.synthesize("doubao", "text", voice, output))
    assert output.read_bytes().startswith(b"partial") or output.stat().st_size > 0


@pytest.mark.parametrize("engine", cloud.MODELS)
def test_preview_delivers_audio_before_provider_completion(engine, monkeypatch, tmp_path):
    monkeypatch.setenv(cloud.KEYS[engine], "test-key")
    transport = Transport(b"1234")
    monkeypatch.setattr(cloud.aiohttp, "ClientSession", lambda **kwargs: transport)
    received = []
    path = tmp_path / "voice"

    def on_audio(data):
        assert not path.exists()
        received.append(data)
        # Break the terminal event after delivery. A partial preview must not become a saved take.
        transport.frames[-1]["response"]["status"] = "failed"
        transport.lines.pop()
        transport.events.pop()

    with pytest.raises(cloud.NarrationError):
        asyncio.run(cloud.synthesize(engine, "你好", cloud.VOICES[engine][0][0], path, on_audio=on_audio))
    assert received == [b"1234"]
    assert not path.exists()
