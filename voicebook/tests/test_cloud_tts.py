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
        assert headers["X-Api-Key"] == "test-key" and headers["X-Api-Resource-Id"] == "seed-tts-2.0"
        assert url.endswith("/api/v3/tts/unidirectional") and not allow_redirects
        self.sent.append(json["req_params"])
        self.content = self.stream()
        yield self

    async def stream(self):
        for part in self.lines:
            yield json.dumps(part).encode() + b"\n"


@pytest.mark.parametrize("engine", cloud.MODELS)
@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requires ffmpeg")
def test_cloud_voice_and_direction_through_script_and_media(engine, monkeypatch, tmp_path):
    monkeypatch.setenv(cloud.KEYS[engine], "test-key")
    raw = b"\x00\x02" * 4800
    if engine == "doubao":
        raw = subprocess.check_output(
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=0.25", "-f", "mp3", "-"]
        )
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
    for request in transport.sent:
        if engine == "openai":
            text = request["input"][0]["content"][0]["text"]
            assert request["audio"]["output"]["voice"] == voice
            assert request["conversation"] == "none"
            direction = request["instructions"].split("vocal delivery only: ", 1)[1]
        else:
            text = request["text"]
            assert request["speaker"] == voice
            (direction,) = json.loads(request["additions"])["context_texts"]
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


@pytest.mark.parametrize("engine", [*cloud.MODELS, "edgetts", "qwen3tts"])
def test_delivery_state_and_prompt_are_scoped_to_a_single_cloud_line(engine):
    actor = ScriptCharacter("旁白", voice_description="选角备注")
    script = VoicebookScript("书", characters=[actor], chapters=[ScriptChapter(1, "章")])
    cast = assign_cast([actor], script.chapters, engine)

    def assignment(tag, prompt=""):
        line = ScriptSegment(tag, "下雪了。", prompt=prompt)
        return _segment_assignment(line, script.character_map(), cast, script, engine)[0]

    is_cloud = engine in cloud.MODELS
    assert assignment("旁白@惊讶").direction == ("请用惊讶的语气朗读。" if is_cloud else "")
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
    monkeypatch.setattr(cloud.aiohttp, "ClientSession", lambda **kwargs: transport)
    run()
    transport.frames[1]["delta"] = ""
    transport.frames[2]["response"]["status"] = "completed"
    transport.lines.clear()
    run()
