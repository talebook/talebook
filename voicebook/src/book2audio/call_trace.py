"""Opt-in, private per-job request history; never part of progress or media output."""

import os
import sqlite3
import time
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .cloud_tts import MODELS, request_fields
from .provider_errors import error_info


_SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    status TEXT NOT NULL, timestamp TEXT NOT NULL, engine TEXT NOT NULL, model TEXT NOT NULL,
    voice TEXT NOT NULL, role TEXT NOT NULL, chapter INTEGER NOT NULL, segment INTEGER NOT NULL,
    chunk INTEGER NOT NULL, attempt INTEGER NOT NULL, text TEXT NOT NULL, instructions TEXT NOT NULL,
    inline INTEGER NOT NULL, duration_ms INTEGER, audio_bytes INTEGER, error_code TEXT, http_status INTEGER
);
CREATE INDEX IF NOT EXISTS calls_by_chapter ON calls(chapter, id);
"""
_COLUMNS = """id, status, timestamp, engine, model, voice, role, chapter, segment, chunk, attempt,
              text, instructions, inline, duration_ms, audio_bytes, error_code, http_status"""
_ERRORS = {"rate_limited", "provider_error", "network_error", "clock_skew_adjustment", "generation_error"}


def read_calls(path: Path, *, chapter: int | None = None, before: int | None = None, limit: int = 50) -> dict:
    """Newest first. Reading a missing or legacy job must not create a file."""
    where, args = [], []
    limit = min(100, max(1, limit))
    if chapter is not None:
        where.append("chapter = ?")
        args.append(chapter)
    if before is not None:
        where.append("id < ?")
        args.append(before)
    clauses = " WHERE " + " AND ".join(where) if where else ""
    sql = f"SELECT {_COLUMNS} FROM calls{clauses} ORDER BY id DESC LIMIT ?"
    try:
        if path.is_symlink():
            return {"calls": [], "next_before": None}
        with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=0.25)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(sql, (*args, limit + 1)).fetchall()
    except (OSError, sqlite3.Error, OverflowError):
        return {"calls": [], "next_before": None}
    return {
        "calls": [{**row, "inline": bool(row["inline"])} for row in rows[:limit]],
        "next_before": rows[limit - 1]["id"] if len(rows) > limit else None,
    }


class CallTrace:
    """Use independent short transactions so each worker can safely write its own call."""

    def __init__(self, path: Path):
        self.path = path
        try:
            # Create privately even on hosts with a permissive umask.
            if not path.exists():
                path.touch(mode=0o600, exist_ok=False)
            if path.is_symlink() or not path.is_file():
                self.path = None
                return
            with closing(self._connect()) as db:
                db.executescript(_SCHEMA)
        except (OSError, sqlite3.Error):
            self.path = None

    @classmethod
    def from_env(cls):
        path = os.environ.get("VOICEBOOK_TRACE_PATH")
        return cls(Path(path)) if path else None

    def _connect(self):
        return sqlite3.connect(self.path.absolute().as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=1)

    def _write(self, sql, params):
        if self.path is not None:
            try:
                with closing(self._connect()) as db:
                    return db.execute(sql, params).lastrowid
            except (OSError, sqlite3.Error):
                # Diagnostics must not interrupt or cause retries of paid speech synthesis.
                return None

    def record(self, *, engine, voice, role, chapter, segment, chunk, attempt, text, instructions="", inline=False,
               cached=False):
        return self._write(
            """INSERT INTO calls (status,timestamp,engine,model,voice,role,chapter,segment,chunk,attempt,
                                  text,instructions,inline) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "cached" if cached else "started", datetime.now(timezone.utc).isoformat(), engine,
                MODELS.get(engine, engine), voice, role, chapter, segment, chunk, attempt, text, instructions, inline,
            ),
        )

    def finish(self, key, *, duration_ms, audio_bytes=None, error=None):
        if key is None:
            return
        code = status = None
        if error is not None:
            info = error_info(error)
            # A provider's reason may contain arbitrary text, URLs or even credentials.
            code = info.reason if info.reason in _ERRORS else "provider_error"
            status = info.http_status if isinstance(info.http_status, int) and 100 <= info.http_status <= 599 else None
        self._write(
            """UPDATE calls SET status=?,duration_ms=?,audio_bytes=?,error_code=?,http_status=? WHERE id=?""",
            ("failed" if error is not None else "succeeded", duration_ms, audio_bytes, code, status, key),
        )


@dataclass
class SegmentTrace:
    store: CallTrace
    engine: str
    role: str
    chapter: int
    segment: int
    attempt: int = 0

    def cached(self, text, assignment):
        self.store.record(engine=self.engine, voice=assignment.voice, role=self.role, chapter=self.chapter,
                          segment=self.segment, chunk=1, attempt=1, text=text, cached=True)

    @contextmanager
    def call(self, chunk, index, assignment, output):
        text, instructions, inline = request_fields(self.engine, chunk, assignment.direction)
        key = self.store.record(
            engine=self.engine, voice=assignment.voice, role=self.role, chapter=self.chapter,
            segment=self.segment, chunk=index + 1, attempt=self.attempt, text=text,
            instructions=instructions, inline=inline,
        )
        started = time.monotonic()
        try:
            yield
        except Exception as exc:
            self.store.finish(key, duration_ms=round((time.monotonic() - started) * 1000), error=exc)
            raise
        else:
            try:
                size = output.stat().st_size
            except OSError:
                size = None
            self.store.finish(key, duration_ms=round((time.monotonic() - started) * 1000), audio_bytes=size)
