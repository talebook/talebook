"""Optional studio suggestions. The worker never writes to a draft or a generation job."""

import json
import logging
import os
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from book2audio import bge_review
from book2audio.inline_tags import TAGS, plain_text


_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="studio-bge")
_supported = {f"[{name}]" for name in TAGS}
_TIMEOUT = 1800


def candidates(draft):
    for chapter in draft["chapters"]:
        lines = chapter["lines"]
        words = [plain_text(line["text"]) for line in lines]
        for i, line in enumerate(lines):
            if (
                line["tag"] in ("旁白", "音")
                or "@" in line["tag"]
                or not words[i]
                or any(line.get(k) for k in ("locked", "prompt", "take"))
                or (line.get("editor") or {}).get("recording")
                or words[i] != line["text"].strip()
            ):
                continue
            before = "".join(words[max(0, i - 4) : i])[-48:]
            after = "".join(words[i + 1 : i + 5])[:48]
            yield {k: line[k] for k in ("id", "tag", "text")}, f"{before}“{words[i]}”{after}"


def status(directory):
    path = directory / "bge.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        if state["status"] == "running" and time.time() - path.stat().st_mtime > _TIMEOUT + 60:
            return {"status": "failed"}
        return state
    except FileNotFoundError:
        return {"status": "idle" if os.getenv("VOICEBOOK_BGE_MODEL") else "unavailable"}


def _write(directory, state):
    tmp = directory / (state["run"] + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    tmp.replace(directory / "bge.json")


def start(directory, draft):
    model = os.getenv("VOICEBOOK_BGE_MODEL")
    if not model:
        return {"status": "unavailable"}
    directory.mkdir(parents=True, exist_ok=True)
    # Claim once across web and scheduler processes, including double clicks.
    claim = directory / "bge.lock"
    try:
        claim.touch(exist_ok=False)
    except FileExistsError:
        try:
            if time.time() - claim.stat().st_mtime <= _TIMEOUT + 60:
                return {"status": "running"}
            claim.unlink()
        except FileNotFoundError:
            pass
        return start(directory, draft)
    state = {"status": "running", "run": uuid.uuid4().hex}
    try:
        _write(directory, state)
        _executor.submit(_review, directory, draft, model, state["run"])
    except Exception:
        claim.unlink(missing_ok=True)
        _write(directory, {"status": "failed", "run": state["run"]})
        raise
    return state


def _review(directory, draft, model, run):
    claim = directory / "bge.lock"
    state = {"status": "failed", "run": run}
    try:
        if status(directory).get("run") != run:
            return
        claim.touch()
        _write(directory, {"status": "running", "run": run})
        rows = list(candidates(draft))
        suggestions = []
        if rows:
            result = subprocess.run(
                [os.getenv("VOICEBOOK_BGE_PYTHON") or sys.executable, bge_review.__file__, model],
                input="".join(json.dumps(text) + "\n" for _, text in rows),
                capture_output=True,
                encoding="utf-8",
                check=True,
                timeout=_TIMEOUT,
                env={**os.environ, "HF_HUB_OFFLINE": "1", "PYTHONPATH": ""},
            )
            for (line, _), prediction in zip(rows, result.stdout.splitlines(), strict=True):
                tags = [t for t in json.loads(prediction) if t in _supported]
                if tags:
                    suggestions.append({**line, "tags": tags})
        state.update(status="ready", suggestions=suggestions)
    except Exception:
        logging.exception("Studio BGE analysis failed")
    finally:
        if status(directory).get("run") == run:
            try:
                _write(directory, state)
            finally:
                claim.unlink(missing_ok=True)
