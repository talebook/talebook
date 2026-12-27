"""Loopback Qwen-compatible speech fixture for deterministic container smoke."""

import io
import json
import math
import struct
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def make_audio():
    sample_rate = 24000
    frames = bytearray()
    for index in range(sample_rate * 2):
        frames.extend(struct.pack("<h", int(4000 * math.sin(2 * math.pi * 440 * index / sample_rate))))
    result = io.BytesIO()
    with wave.open(result, "wb") as audio:
        audio.setparams((1, 2, sample_rate, 0, "NONE", "not compressed"))
        audio.writeframes(frames)
    return result.getvalue()


class Speech(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/api/qwen3tts/generate":
            self.send_error(404)
            return
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if not all(payload.get(field) for field in ("text", "voice", "mode")):
            self.send_error(400)
            return
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(AUDIO)))
        self.end_headers()
        self.wfile.write(AUDIO)


if __name__ == "__main__":
    AUDIO = make_audio()
    ThreadingHTTPServer(("127.0.0.1", 8765), Speech).serve_forever()
