"""Run the image's Voicebook package with the official Calibre interpreter."""

import os
import sys
from pathlib import Path


def main():
    builtin = Path(__file__).resolve().parent
    ffmpeg = builtin / "ffmpeg"
    for name in ("ffmpeg.exe", "ffprobe.exe"):
        if not (ffmpeg / name).is_file():
            raise SystemExit(f"Bundled audio encoder missing: {name}")
    os.environ["PATH"] = os.pathsep.join((str(ffmpeg), os.environ.get("PATH", "")))
    sys.path.append(str(builtin / "dependencies"))
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

    from book2audio.cli import main as voicebook_main

    return voicebook_main()


if __name__ == "__main__":
    raise SystemExit(main())
