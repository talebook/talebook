import os
import shutil
import stat
import wave
from concurrent.futures import ThreadPoolExecutor

import pytest
from book2audio.call_trace import CallTrace, read_calls
from book2audio.tool_pipeline import generate_audio


def test_trace_is_private_optional_and_safe_to_page(tmp_path, monkeypatch):
    monkeypatch.delenv("VOICEBOOK_TRACE_PATH", raising=False)
    assert CallTrace.from_env() is None
    path = tmp_path / "private #1.sqlite3"
    empty = {"calls": [], "next_before": None}
    assert read_calls(path) == empty and not path.exists()
    old = os.umask(0o002)
    try:
        trace = CallTrace(path)
    finally:
        os.umask(old)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    def request(i):
        key = trace.record(
            engine="edgetts", voice="test", role="旁白", chapter=1 + i % 2,
            segment=i, attempt=1, chunk=1, text=str(i),
        )
        trace.finish(key, duration_ms=i, audio_bytes=10 * i)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(request, range(30)))
    first = read_calls(path, chapter=1, limit=10)
    assert first["next_before"] == first["calls"][-1]["id"]
    request(30)
    second = read_calls(path, chapter=1, before=first["next_before"], limit=10)
    assert second["next_before"] is None
    rows = first["calls"] + second["calls"]
    assert sorted(row["segment"] for row in rows) == list(range(0, 30, 2))
    assert all(row["duration_ms"] == int(row["text"]) and row["status"] == "succeeded" for row in rows)
    assert [row["id"] for row in rows] == sorted((row["id"] for row in rows), reverse=True)
    path.write_bytes(b"damaged file")
    request(31)
    assert read_calls(path) == empty


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="requires ffmpeg")
def test_actual_chunks_retries_deduplication_and_resume(tmp_path, monkeypatch):
    path = tmp_path / "calls.sqlite3"
    monkeypatch.setenv("VOICEBOOK_TRACE_PATH", str(path))
    source = tmp_path / "sample.script"
    text = "好" * 300 + "[抽泣]怎么回事？"
    source.write_text(
        f"""---
schema: voicebook-script
version: 2
---
## 角色表
旁白 | 旁白 | 人类 | 女 | 青年 | 中原 | | x1.0 |
杨间 | 主角 | 人类 | 男 | 青年 | 中原 | | x1.0 |
## 章节 1 | 开篇
[@杨间]{text}
[@杨间]{text}
"""
    )

    class Flaky:
        def synthesize(self, text, voice, engine, output):
            call = read_calls(path)["calls"][0]
            assert call["status"] == "started" and call["text"] == text
            if call["segment"] == 1 and call["attempt"] == 1:
                exc = RuntimeError("secret-key in body")
                exc.reason = "secret-key in reason"
                exc.http_status = 503
                raise exc
            with wave.open(str(output), "wb") as stream:
                stream.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
                stream.writeframes(b"\x01\x02" * 2400)

    generate_audio(source, tmp_path, engine="doubao3", synthesizer=Flaky(), concurrency=1, retry_backoff=0)
    calls = read_calls(path)["calls"][::-1]
    assert [(c["segment"], c["chunk"], c["attempt"], c["status"]) for c in calls] == [
        (0, 1, 1, "succeeded"),
        (1, 1, 1, "failed"),
        (1, 1, 2, "succeeded"),
        (1, 2, 2, "succeeded"),
        (2, 1, 1, "cached"),
    ]
    assert calls[1]["error_code"] == "provider_error" and calls[1]["http_status"] == 503
    assert calls[3]["inline"] is True and calls[3]["text"] == "[抽泣]怎么回事？"
    assert b"secret-key" not in path.read_bytes() and b"[@" not in path.read_bytes()
    generate_audio(source, tmp_path, engine="doubao3", synthesizer=Flaky(), resume=True)
    assert [c["status"] for c in read_calls(path)["calls"][:3]] == ["cached"] * 3
