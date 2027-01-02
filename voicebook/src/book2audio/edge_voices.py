"""Offline Edge catalogue for manual casting."""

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
