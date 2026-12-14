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
from book2audio.script import ScriptCharacter
from book2audio.tool_pipeline import generate_audio, _segment_fingerprint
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
---

## 角色表
旁白 | 旁白 | 人类 | 女 | 青年 | 中原 | 轻声慢读 | x1.0 | {engine}={voice}

## 章节 1 | 开篇

[旁白] 下雪了。
""",
        encoding="utf-8",
    )
    generate_audio(path, tmp_path, engine=engine, concurrency=1)
    assert len(transport.sent) == 2
    last = transport.sent[-1]
    if engine == "openai":
        assert last["input"][0]["content"][0]["text"] == "下雪了。"
        assert last["audio"]["output"]["voice"] == voice
        assert "轻声慢读" in last["instructions"]
        assert last["conversation"] == "none"
    else:
        assert last["text"] == "下雪了。" and last["speaker"] == voice
        assert json.loads(last["additions"]) == {"context_texts": ["轻声慢读"]}
    with wave.open(str(tmp_path / ".voicebook/chapter-0001.wav")) as audio:
        assert audio.getnframes() > 5000
    assert list(tmp_path.rglob("*.mp3"))
    assert all(b"test-key" not in f.read_bytes() for f in tmp_path.rglob("*.json"))
    role = ScriptCharacter(name="旁白", voice_description="轻声慢读")
    assignment = assign_cast([role], [], engine)["旁白"]
    before = _segment_fingerprint("下雪了。", assignment, engine, 1)
    assignment.direction = "大声"
    assert _segment_fingerprint("下雪了。", assignment, engine, 1) != before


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
