"""Isolated Voicebook worker. Read one private request on stdin, write only mono PCM on stdout."""

import asyncio
import json
import subprocess
import sys
import wave
from contextlib import contextmanager, nullcontext
from pathlib import Path

from book2audio import cloud_tts
from book2audio.call_trace import CallTrace, SegmentTrace
from book2audio.edge_budget import EdgeBudget
from book2audio.machine import ProgressEmitter
from book2audio.tool_pipeline import _speech_chunks
from book2audio.tts import EdgeEngine, QwenTTSClient, VoiceSpec
from book2audio.voice_casting import CastAssignment
from book2audio.work import WorkProgress, render_bounded


def stream_wav(source, output):
    with wave.open(source, "rb") as audio:
        if (audio.getframerate(), audio.getnchannels(), audio.getsampwidth()) != (24000, 1, 2):
            raise ValueError("试听需要 24 kHz 单声道 PCM16")
        while data := audio.readframes(2048):
            if Path("cancel").exists():
                raise InterruptedError()
            output.write(data)
            output.flush()
        if not audio.tell() or audio.tell() != audio.getnframes():
            raise ValueError("试听音频不完整")


@contextmanager
def mp3_decoder(ffmpeg):
    command = [
        ffmpeg,
        "-loglevel",
        "error",
        "-probesize",
        "2048",
        "-analyzeduration",
        "1",
        "-f",
        "mp3",
        "-i",
        "pipe:0",
        "-ac",
        "1",
        "-ar",
        "24000",
        "-f",
        "s16le",
        "-flush_packets",
        "1",
        "pipe:1",
    ]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as pipe:
        yield pipe.stdin
    if pipe.returncode:
        raise ValueError("试听解码失败")


def stream_preview(text, voice, engine, ffmpeg, options, prompt=""):
    trace = CallTrace.from_env()
    record = SegmentTrace(trace, engine, "旁白", 1, 1, attempt=1) if trace else None
    assignment = CastAssignment(voice, 1, direction=prompt)
    path = Path("preview.wav" if engine in ("openai", "qwen3tts") else "preview.mp3")
    limit = 100 if engine == "qwen3tts" else 600
    chunks = _speech_chunks(text, engine, limit)

    def render(index, stop):
        if Path("cancel").exists():
            raise InterruptedError()
        chunk = chunks[index]
        with record.call(chunk, index, assignment, path) if record else nullcontext():
            if engine == "qwen3tts":
                with (
                    QwenTTSClient() as client,
                    client.session.post(
                        client.endpoint,
                        json={"text": chunk, "voice": voice, "mode": "system"},
                        timeout=client.timeout,
                        stream=True,
                    ) as response,
                ):
                    response.raise_for_status()
                    if "audio/wav" not in response.headers.get("Content-Type", "").lower():
                        raise ValueError("无效的试听响应")
                    response.raw.decode_content = True
                    stream_wav(response.raw, sys.stdout.buffer)
                return

            with nullcontext(sys.stdout.buffer) if engine == "openai" else mp3_decoder(ffmpeg) as output:

                def write(data):
                    if Path("cancel").exists():
                        raise InterruptedError()
                    output.write(data)
                    output.flush()

                if engine == "edgetts":
                    edge = EdgeEngine(max_attempts=1, single_request=True)
                    asyncio.run(edge.synth(chunk, VoiceSpec(voice), path, on_audio=write))
                else:
                    asyncio.run(cloud_tts.synthesize(engine, chunk, voice, path, prompt, on_audio=write))

    if engine != "edgetts":
        for index in range(len(chunks)):
            render(index, None)
        return

    budget = EdgeBudget(
        Path(options["--edge-budget-path"]),
        interval=float(options["--edge-interval"]),
        concurrency=int(options["--edge-max-concurrency"]),
        request_limit=int(options["--edge-request-limit"]),
        window_seconds=float(options["--edge-window-seconds"]),
        cooldown_seconds=float(options["--edge-cooldown-seconds"]),
    )

    units = [str(i) for i in range(len(chunks))]
    for index in range(len(chunks)):
        # A retry after the first packet would play the same words twice.
        render_bounded(
            [(str(index), [index])],
            render,
            WorkProgress(ProgressEmitter(stream=None), units, 1, 1),
            units,
            lambda *_: None,
            Path("cancel"),
            0,
            0,
            budget=budget,
            max_wait_seconds=float(options["--max-wait-seconds"]),
        )


if __name__ == "__main__":
    stream_preview(**json.load(sys.stdin))
