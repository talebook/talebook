"""Offline Edge catalogue and the built-in Voicebook generation entry point."""

import json
import re
from pathlib import Path


EDGE_SPEAKABLE = re.compile(r"[^\W_]")


def edge_voices():
    # Snapshot of edge_tts.list_voices() on 2026-12-12, grouped by Locale and
    # Gender. Keep the exact ShortName, including dialect and multilingual IDs.
    groups = json.loads(Path(__file__).with_name("edge_voices.json").read_text(encoding="utf-8"))
    for locale, genders in groups.items():
        for gender, names in genders.items():
            for name in names:
                yield {
                    "engine": "edgetts",
                    "voice_id": name,
                    "locale": locale,
                    "gender": {"Male": "男", "Female": "女"}[gender],
                }


def complete_catalog(voices):
    existing = {v["voice_id"]: v for v in voices if v["engine"] == "edgetts"}
    for voice in edge_voices():
        if voice["voice_id"] in existing:
            existing[voice["voice_id"]].update(voice)
        else:
            voices.append({**voice, "preview_available": False})


def enable_manual_voices():
    """Called only in the generation subprocess, never in the web server."""
    from book2audio import tool_pipeline
    from book2audio.voice_casting import CATALOGS, VoiceProfile, all_voice_ids

    tool_pipeline.SPEAKABLE_RE = EDGE_SPEAKABLE
    # In Voicebook 0.8 only chinese_qa profiles enter automatic casting.
    known = all_voice_ids("edgetts")
    CATALOGS["edgetts"] += tuple(
        VoiceProfile(v["voice_id"], v["gender"], (), chinese_qa=False) for v in edge_voices() if v["voice_id"] not in known
    )


if __name__ == "__main__":
    from book2audio.cli import main

    enable_manual_voices()
    raise SystemExit(main())
