#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
# Contains code adapted from PoxenStudio/MyBooks (https://github.com/PoxenStudio/mybooks).
# Copyright (c) 2025, PoxenStudio. Licensed under the BSD 2-Clause License; see LICENSE.
"""Talebook native KOReader plugin API service.

The handler layer stays thin; this module owns validation, permission checks and
the mapping between KOReader payloads and Talebook's existing reading-state,
annotation and reading-duration storage.
"""

import datetime
import hashlib
import json
import logging
import time

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from webserver import loader
from webserver.i18n import _
from webserver.models import (
    Annotation,
    AnnotationSource,
    KoreaderNoteTombstone,
    KoreaderPosition,
    Reader,
    ReadingDurationEntry,
    ReadingState,
)
from webserver.services.annotation_writer import locate_epub_quote
from webserver.services.reading_stats import (
    FINISH_PROGRESS_THRESHOLD,
    MANUAL_READING_MAX_SECONDS,
    reading_stats_summary,
    site_timezone_name,
    site_today,
)
from webserver.utils import BookFormatter
from webserver.version import VERSION


CONF = loader.get_settings()

MAX_STATE_IDS = 200
READING_NOW_LIMIT = 20
SECONDS_BATCH_LIMIT = 500
SECONDS_DEDUP_TTL = 24 * 3600
_SECONDS_DEDUP = {}
NOTES_LIMIT = 500
KOREADER_SOURCE = "koreader"


def is_enabled():
    return bool(CONF.get("ENABLE_KOREADER_SERVICE", True))


def disabled_error():
    return {"err": "koreader.disabled", "msg": _("KOReader 服务未启用")}


def _iso_utc(value):
    if not value:
        return None
    if isinstance(value, datetime.datetime):
        if value.tzinfo is None:
            value = value.astimezone()
        return value.astimezone(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    return str(value)


def avatar_url(handler, user):
    if not user.avatar:
        return ""
    if user.avatar.startswith("http"):
        gravatar_url = "https://www.gravatar.com"
        return user.avatar.replace("http://", "https://").replace(gravatar_url, CONF.get("avatar_service", ""))
    return handler.site_url.rstrip("/") + "/avatar/%s" % user.avatar


def session_payload(handler):
    user = handler.current_user
    return {
        "err": "ok",
        "api": 1,
        "server": {
            "version": VERSION,
            "site_title": CONF.get("site_title", "Talebook"),
            "site_url": handler.site_url,
        },
        "timezone": site_timezone_name(),
        "today": site_today().isoformat(),
        "user": {
            "userId": user.id,
            "username": user.username,
            "nickname": user.name or user.username,
            "avatar": avatar_url(handler, user),
        },
        "capabilities": {"annotations": True, "states": True, "readingSeconds": True, "match": True},
        "allowed": {"read": user.can_read(), "download": user.can_save(), "can_save": user.can_save()},
    }


def _home_counts(session, reader_id):
    rows = (
        session.query(ReadingState.read_state, ReadingState.wants, ReadingState.favorite)
        .filter(ReadingState.reader_id == reader_id)
        .all()
    )
    counts = {"favorites": 0, "wants": 0, "read_done": 0}
    for read_state, wants, favorite in rows:
        if favorite:
            counts["favorites"] += 1
        if wants:
            counts["wants"] += 1
        if read_state == 2:
            counts["read_done"] += 1
    return counts


def _reading_now_ids(session, reader_id, limit):
    rows = (
        session.query(ReadingState.book_id)
        .filter(ReadingState.reader_id == reader_id, ReadingState.read_state == 1)
        .order_by(ReadingState.read_date.desc())
        .limit(limit * 2)
        .all()
    )
    return [row[0] for row in rows]


def _duration_totals(session, reader_id, ids=None):
    query = session.query(ReadingDurationEntry.book_id, func.sum(ReadingDurationEntry.seconds)).filter(
        ReadingDurationEntry.reader_id == reader_id
    )
    if ids is not None:
        if not ids:
            return {}
        query = query.filter(ReadingDurationEntry.book_id.in_(ids))
    return {book_id: int(seconds or 0) for book_id, seconds in query.group_by(ReadingDurationEntry.book_id).all()}


def _duration_last_read(session, reader_id, ids=None):
    query = session.query(ReadingDurationEntry.book_id, func.max(ReadingDurationEntry.create_time)).filter(
        ReadingDurationEntry.reader_id == reader_id
    )
    if ids is not None:
        if not ids:
            return {}
        query = query.filter(ReadingDurationEntry.book_id.in_(ids))
    return {book_id: last for book_id, last in query.group_by(ReadingDurationEntry.book_id).all()}


def _progress_map(session, reader_id, ids):
    if not ids:
        return {}
    result = {}
    rows = (
        session.query(KoreaderPosition.book_id, func.max(KoreaderPosition.percent))
        .filter(KoreaderPosition.reader_id == reader_id, KoreaderPosition.book_id.in_(ids))
        .group_by(KoreaderPosition.book_id)
        .all()
    )
    for book_id, percent in rows:
        if percent is not None:
            result[book_id] = round(float(percent), 2)
    for state in session.query(ReadingState).filter(ReadingState.reader_id == reader_id, ReadingState.book_id.in_(ids)).all():
        progress = state.get_progress() or {}
        percent = progress.get("percentage", progress.get("percent"))
        if percent is None:
            continue
        value = _percent(percent)
        if value is None:
            continue
        value = round(value, 2)
        if state.book_id not in result or value > result[state.book_id]:
            result[state.book_id] = value
    return result


def _book_summary(handler, book, progress):
    data = BookFormatter(handler, book).format()
    return {
        "id": data.get("id"),
        "title": data.get("title"),
        "author": data.get("author"),
        "img": data.get("img"),
        "thumb": data.get("thumb"),
        "series": data.get("series"),
        "series_index": book.get("series_index"),
        "progress_percent": progress.get(data.get("id"), 0),
    }


def _category_count(handler):
    try:
        tagmap = handler.all_tags_with_count()
        count = 0
        for line in CONF.get("BOOK_NAV", "").splitlines():
            parts = line.split("=")
            if len(parts) != 2:
                continue
            tags = [item.strip() for item in parts[1].split("/") if item.strip()]
            if any(tagmap.get(tag, 0) > 0 for tag in tags):
                count += 1
        return count
    except Exception as exc:
        logging.warning("[koreader] category count failed: %s", exc)
        return None


def _meta_count(handler, field):
    try:
        return len(handler.get_category_with_count(field))
    except Exception as exc:
        logging.warning("[koreader] %s count failed: %s", field, exc)
        return None


def home_payload(handler):
    user = handler.current_user
    session = handler.session
    if session.get(Reader, user.id) is None:
        return {"err": "failed", "msg": _("用户不存在")}
    summary = reading_stats_summary(session, user.id)
    counts = _home_counts(session, user.id)
    candidate_ids = _reading_now_ids(session, user.id, READING_NOW_LIMIT)
    reading_now = []
    if candidate_ids:
        books = handler.get_books(ids=candidate_ids)
        by_id = {book["id"]: book for book in books}
        visible_ids = [book_id for book_id in candidate_ids if book_id in by_id][:READING_NOW_LIMIT]
        progress = _progress_map(session, user.id, visible_ids)
        for book_id in visible_ids:
            reading_now.append(_book_summary(handler, by_id[book_id], progress))
    sections = [
        {"kind": "favorites", "title": _("我的收藏"), "count": counts["favorites"]},
        {"kind": "wants", "title": _("我的书架"), "count": counts["wants"]},
        {"kind": "read_done", "title": _("我的已读"), "count": counts["read_done"]},
        {"kind": "categories", "title": _("分类"), "count": _category_count(handler)},
        {"kind": "tags", "title": _("标签"), "count": _meta_count(handler, "tag")},
        {"kind": "authors", "title": _("作者"), "count": _meta_count(handler, "author")},
        {"kind": "recent", "title": _("最新"), "count": None},
    ]
    return {
        "err": "ok",
        "profile": {"nickname": user.name or user.username, "avatar": avatar_url(handler, user)},
        "stats": {
            "total_seconds": summary["total_seconds"],
            "today_seconds": summary["today_seconds"],
            "streak": summary["streak"],
            "book_status": summary["book_status"],
        },
        "reading_now": reading_now,
        "sections": sections,
    }


def parse_book_ids(raw):
    ids = []
    seen = set()
    for part in (raw or "").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            book_id = int(part)
        except ValueError:
            continue
        if book_id <= 0 or book_id in seen:
            continue
        seen.add(book_id)
        ids.append(book_id)
        if len(ids) >= MAX_STATE_IDS:
            break
    return ids


def _book_formats(handler, book_id, book=None):
    formats = None
    try:
        formats = handler.cache.formats(book_id, verify_formats=False)
    except Exception as exc:
        logging.debug("[koreader] formats lookup failed for %s: %s", book_id, exc)
    if formats is None and book is not None:
        formats = book.get("available_formats") or []
    return sorted({str(fmt).lower() for fmt in (formats or []) if fmt})


def _batch_states_sync(handler, ids):
    if not ids:
        return {}
    reader_id = handler.current_user.id
    session = handler.session
    books = handler.get_books(ids=ids)
    by_id = {book["id"]: book for book in books}
    visible_ids = [book_id for book_id in ids if book_id in by_id]
    if not visible_ids:
        return {}
    raw_states = {
        state.book_id: state
        for state in session.query(ReadingState)
        .filter(ReadingState.reader_id == reader_id, ReadingState.book_id.in_(visible_ids))
        .all()
    }
    progress = _progress_map(session, reader_id, visible_ids)
    totals = _duration_totals(session, reader_id, visible_ids)
    duration_last = _duration_last_read(session, reader_id, visible_ids)
    states = {}
    for book_id in visible_ids:
        state = raw_states.get(book_id)
        last_read = state.read_date if state else None
        duration_time = duration_last.get(book_id)
        if duration_time and (last_read is None or duration_time > last_read):
            last_read = duration_time
        states[str(book_id)] = {
            "read_state": (state.read_state or 0) if state else 0,
            "favorite": bool(state.favorite) if state else False,
            "wants": bool(state.wants) if state else False,
            "download": bool(state.download) if state else False,
            "progress_percent": progress.get(book_id, 0),
            "total_seconds": totals.get(book_id, 0),
            "last_read": _iso_utc(last_read),
            "formats": _book_formats(handler, book_id, by_id.get(book_id)),
        }
    return states


async def batch_states(handler, ids):
    return _batch_states_sync(handler, ids)


def _search_book(book, state):
    formats = state.get("formats") or [
        str(item.get("format", "")).lower() for item in (book.get("files") or []) if item.get("format")
    ]
    if not formats:
        formats = [str(fmt).lower() for fmt in (book.get("available_formats") or []) if fmt]
    return {
        "id": book.get("id"),
        "title": book.get("title"),
        "author": book.get("author"),
        "thumb": book.get("thumb"),
        "formats": formats,
        "progress_percent": state.get("progress_percent", 0),
        "read_state": state.get("read_state", 0),
        "favorite": state.get("favorite", False),
        "total_seconds": state.get("total_seconds", 0),
    }


async def trim_search_response(handler, rsp):
    books = rsp.get("books") or []
    ids = [book["id"] for book in books if book.get("id")]
    states = await batch_states(handler, ids)
    trimmed = [_search_book(book, states.get(str(book.get("id")), {})) for book in books]
    total = rsp.get("total", len(trimmed))
    start = handler.get_argument_start()
    try:
        size = int(handler.get_argument("size", "0"))
    except (TypeError, ValueError):
        size = 0
    step = size if size > 0 else CONF.get("DEFAULT_PAGE_SIZE", 60)
    next_offset = start + step
    return {"err": "ok", "total": total, "books": trimmed, "next": next_offset if next_offset < total else None}


def _timestamp(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _client_ms(value):
    ts = _timestamp(value)
    if ts is None:
        return None
    return ts * 1000 if ts < 100000000000 else ts


def _iso_now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _iso_to_ms(text):
    if not text:
        return 0
    try:
        parsed = datetime.datetime.fromisoformat(str(text).strip().replace("Z", "+00:00"))
    except ValueError:
        return 0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.timezone.utc)
    return int(parsed.timestamp() * 1000)


def _ms_to_dt(value):
    try:
        value = int(value)
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    try:
        return datetime.datetime.fromtimestamp(value / 1000.0)
    except (OverflowError, OSError, ValueError):
        return None


def _dt_ms(value):
    if value is None:
        return 0
    try:
        if value.tzinfo is not None:
            return int(value.timestamp() * 1000)
        return int(value.timestamp() * 1000)
    except (OverflowError, OSError, ValueError):
        return 0


def _percent(value):
    try:
        return max(0.0, min(100.0, float(value)))
    except (TypeError, ValueError):
        return None


def _normalize_progress(payload):
    raw = payload.get("progress")
    if isinstance(raw, (list, tuple)) and len(raw) == 2:
        try:
            current, total = int(raw[0]), int(raw[1])
            if total > 0:
                return current, total
        except (TypeError, ValueError):
            pass
    percent = _percent(payload.get("percent"))
    if percent is None:
        return None
    return int(round(percent * 100)), 10000


def _progress_percent(progress, fallback=None):
    if progress and progress[1] > 0:
        return round(progress[0] * 100.0 / progress[1], 2)
    return fallback


def normalize_format(value):
    fmt = str(value or "").strip().lower()
    if not fmt or not fmt.replace("-", "").isalnum():
        return None
    return fmt[:16]


def _book_id(value):
    try:
        book_id = int(value)
    except (TypeError, ValueError):
        return None
    return book_id if book_id > 0 else None


def _access_error(handler):
    if not handler.current_user or not handler.current_user.is_active() or not handler.current_user.can_read():
        return "book.forbidden"
    return None


def _exists(handler, book_id):
    try:
        return bool(handler.cache.has_id(book_id))
    except Exception as exc:
        logging.warning("[koreader] book %s lookup failed: %s", book_id, exc)
        return False


def _check_book(handler, book_id):
    if book_id is None:
        return "params.invalid"
    error = _access_error(handler)
    if error:
        return error
    if not _exists(handler, book_id):
        return "book.not_found"
    if not handler.can_view_book(book_id):
        return "book.not_found"
    return None


def _position_job(session, reader_id, book_id, fmt):
    row = session.get(KoreaderPosition, (reader_id, book_id, fmt))
    return row.format_dict() if row else None


def _save_position(session, reader_id, book_id, fmt, xpointer, percent, client_updated_at, device):
    row = session.get(KoreaderPosition, (reader_id, book_id, fmt))
    now = datetime.datetime.now()
    if row is None:
        row = KoreaderPosition(reader_id=reader_id, book_id=book_id, format=fmt)
        session.add(row)
    elif client_updated_at is not None and row.client_updated_at is not None and client_updated_at <= row.client_updated_at:
        return False, row.format_dict()
    if xpointer is not None:
        row.xpointer = xpointer
    if percent is not None:
        row.percent = percent
    if client_updated_at is not None:
        row.client_updated_at = client_updated_at
    row.device_id = device.get("id") or row.device_id or ""
    row.device_name = device.get("name") or row.device_name or ""
    row.update_time = now
    session.add(row)
    session.commit()
    return True, row.format_dict()


def _bridge_progress_snapshot(session, reader_id, book_id, fmt, xpointer, progress, client_ts, cfi=None):
    state = session.get(ReadingState, (book_id, reader_id))
    if state is None:
        state = ReadingState(book_id, reader_id)
        session.add(state)
    snapshot = dict(state.get_progress() or {})
    percent = _progress_percent(progress)
    if percent is not None:
        snapshot["percentage"] = percent
        snapshot["percent"] = percent
    if progress:
        snapshot["progress"] = [int(progress[0]), int(progress[1])]
    if xpointer:
        snapshot["xpointer"] = xpointer
    if cfi:
        snapshot["cfi"] = cfi
    snapshot["format"] = fmt
    snapshot["source"] = KOREADER_SOURCE
    if client_ts is not None:
        snapshot["updated_at"] = client_ts
    state.set_progress(snapshot)
    session.add(state)
    session.commit()


def _apply_implicit_state(session, reader_id, book_id, percent, client_ts=None):
    if percent is None or percent <= 0:
        return
    state = session.get(ReadingState, (book_id, reader_id))
    if state is None:
        state = ReadingState(book_id, reader_id)
        session.add(state)
    if client_ts is not None and state.read_date is not None and client_ts <= _dt_ms(state.read_date):
        return
    current = state.read_state or 0
    target = 2 if percent >= FINISH_PROGRESS_THRESHOLD else 1
    if target > current:
        state.set_read_state(target)
        event_time = _ms_to_dt(client_ts)
        if event_time is not None:
            # 统一使用客户端事件时间，避免设备与服务端时钟偏差让后续状态被误判为过期。
            state.read_date = event_time
        session.add(state)
        session.commit()


def _seconds_fingerprint(reader_id, book_id, fmt, date, seconds, seq):
    raw = "|".join(str(item) for item in (reader_id, book_id, fmt, date, seconds, seq))
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def _dedup_hit(key):
    now = time.time()
    for old in [k for k, ts in _SECONDS_DEDUP.items() if now - ts > SECONDS_DEDUP_TTL]:
        _SECONDS_DEDUP.pop(old, None)
    if key in _SECONDS_DEDUP:
        return True
    _SECONDS_DEDUP[key] = now
    return False


def _report_seconds(session, reader_id, book_id, fmt, entries, progress, client_ts):
    applied = 0
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        seq = entry.get("seq")
        if seq is None:
            seq = client_ts
        date_text = str(entry.get("date") or "").strip()
        try:
            day = datetime.date.fromisoformat(date_text)
        except ValueError:
            continue
        try:
            seconds = int(entry.get("seconds") or 0)
        except (TypeError, ValueError):
            continue
        seconds = min(max(seconds, 0), MANUAL_READING_MAX_SECONDS)
        if seconds <= 0:
            continue
        key = _seconds_fingerprint(reader_id, book_id, fmt, date_text, seconds, seq)
        if _dedup_hit(key):
            continue
        if session.query(ReadingDurationEntry.id).filter_by(fingerprint=key).first() is not None:
            continue
        row = ReadingDurationEntry(
            reader_id=reader_id,
            book_id=book_id,
            format=fmt,
            day=day,
            seconds=seconds,
            fingerprint=key,
            source=KOREADER_SOURCE,
            seq=str(seq)[:128] if seq is not None else None,
        )
        session.add(row)
        try:
            session.commit()
            applied += 1
        except IntegrityError:
            session.rollback()
    return applied


def _state_for(handler, book_id):
    states = _batch_states_sync(handler, [book_id])
    return states.get(str(book_id), {})


def update_progress(handler, payload):
    book_id = _book_id(payload.get("book_id"))
    error = _check_book(handler, book_id)
    if error:
        return {"err": error, "msg": _("书籍不存在或无权限")}
    reader_id = handler.current_user.id
    fmt = normalize_format(payload.get("format")) or "epub"
    progress = _normalize_progress(payload)
    percent = _progress_percent(progress, _percent(payload.get("percent")))
    client_ts = _client_ms(payload.get("client_updated_at"))
    location = payload.get("location") if isinstance(payload.get("location"), dict) else {}
    xpointer = location.get("xpointer")
    cfi = location.get("cfi")
    device = payload.get("device") if isinstance(payload.get("device"), dict) else {}
    session = handler.session

    entries = payload.get("reading_seconds") or []
    if not isinstance(entries, list) or len(entries) > SECONDS_BATCH_LIMIT:
        return {"err": "params.invalid", "msg": _("条目数量超出限制")}
    if entries:
        _report_seconds(session, reader_id, book_id, fmt, entries, progress, client_ts)

    if xpointer is not None or percent is not None:
        applied, position = _save_position(session, reader_id, book_id, fmt, xpointer, percent, client_ts, device)
        if not applied:
            state = _state_for(handler, book_id)
            return {
                "err": "ok",
                "book_id": book_id,
                "applied": False,
                "progress_percent": position.get("percent")
                if position.get("percent") is not None
                else state.get("progress_percent", 0),
                "progress": None,
                "location": {
                    "xpointer": position.get("xpointer"),
                    "client_updated_at": position.get("client_updated_at"),
                    "device_id": position.get("device_id"),
                },
                "read_state": state.get("read_state", 0),
                "total_seconds": state.get("total_seconds", 0),
                "server_time": int(time.time()),
            }
        if xpointer is not None or percent is not None:
            _bridge_progress_snapshot(session, reader_id, book_id, fmt, xpointer, progress, client_ts, cfi=cfi)
        _apply_implicit_state(session, reader_id, book_id, percent, client_ts)
    elif not payload.get("skip_heartbeat"):
        _touch_reading_state(session, reader_id, book_id)

    state = _state_for(handler, book_id)
    position = _position_job(session, reader_id, book_id, fmt) or {}
    stored = position.get("percent")
    return {
        "err": "ok",
        "book_id": book_id,
        "applied": True,
        "progress_percent": stored if stored is not None else state.get("progress_percent", percent or 0),
        "progress": list(progress) if progress else None,
        "location": {
            "xpointer": position.get("xpointer"),
            "client_updated_at": position.get("client_updated_at"),
            "device_id": position.get("device_id"),
        },
        "read_state": state.get("read_state", 0),
        "total_seconds": state.get("total_seconds", 0),
        "server_time": int(time.time()),
    }


def _touch_reading_state(session, reader_id, book_id):
    state = session.get(ReadingState, (book_id, reader_id))
    if state is None:
        state = ReadingState(book_id, reader_id)
        session.add(state)
    if (state.read_state or 0) == 1:
        state.set_read_state(1)
    session.add(state)
    session.commit()


def update_reading_seconds(handler, payload):
    reader_id = handler.current_user.id
    entries = payload.get("entries") or []
    if not isinstance(entries, list) or len(entries) > SECONDS_BATCH_LIMIT:
        return {"err": "params.invalid", "msg": _("条目数量超出限制")}
    client_ts = _client_ms(payload.get("client_updated_at"))
    applied = 0
    skipped = []
    for entry in entries:
        if not isinstance(entry, dict):
            skipped.append({"book_id": None, "reason": "params.invalid"})
            continue
        book_id = _book_id(entry.get("book_id"))
        error = _check_book(handler, book_id)
        if error:
            skipped.append({"book_id": book_id, "reason": error})
            continue
        fmt = normalize_format(entry.get("format")) or "epub"
        progress = _normalize_progress(entry)
        percent = _progress_percent(progress, _percent(entry.get("percent")))
        count = _report_seconds(handler.session, reader_id, book_id, fmt, [entry], progress, client_ts)
        if count:
            applied += 1
            if percent is not None:
                _apply_implicit_state(handler.session, reader_id, book_id, percent, client_ts)
            if progress is not None:
                _bridge_progress_snapshot(handler.session, reader_id, book_id, fmt, None, progress, client_ts)
        else:
            skipped.append({"book_id": book_id, "reason": "duplicate"})
    return {"err": "ok", "applied": applied, "skipped": skipped}


def _apply_state(session, reader_id, book_id, payload, client_ts):
    state = session.get(ReadingState, (book_id, reader_id))
    if state is None:
        state = ReadingState(book_id, reader_id)
        session.add(state)

    def newer(existing):
        if client_ts is None or existing is None:
            return True
        return client_ts > _dt_ms(existing)

    event_time = _ms_to_dt(client_ts)

    def stamp(attr):
        if event_time is not None:
            setattr(state, attr, event_time)

    if "favorite" in payload and newer(state.favorite_date):
        state.set_favorite(bool(payload.get("favorite")))
        stamp("favorite_date")
    if "wants" in payload and newer(state.wants_date):
        state.set_wants(bool(payload.get("wants")))
        stamp("wants_date")
    if "read_state" in payload:
        try:
            target = int(payload.get("read_state"))
        except (TypeError, ValueError):
            target = None
        if target in (0, 1, 2) and newer(state.read_date):
            if not (target == 1 and (state.read_state or 0) == 2):
                state.set_read_state(target)
                stamp("read_date")
    if "download" in payload:
        state.set_download(bool(payload.get("download")))
    session.add(state)
    session.commit()


def update_state(handler, payload):
    book_id = _book_id(payload.get("book_id"))
    error = _check_book(handler, book_id)
    if error:
        return {"err": error, "msg": _("书籍不存在或无权限")}
    reader_id = handler.current_user.id
    _apply_state(handler.session, reader_id, book_id, payload, _client_ms(payload.get("client_updated_at")))
    state = _state_for(handler, book_id)
    state["book_id"] = book_id
    return {"err": "ok", "state": state}


def get_progress(handler, book_id, fmt):
    error = _check_book(handler, book_id)
    if error:
        return {"err": error, "msg": _("书籍不存在或无权限")}
    reader_id = handler.current_user.id
    fmt = normalize_format(fmt) or "epub"
    session = handler.session
    position = _position_job(session, reader_id, book_id, fmt)
    if position is None:
        state = session.get(ReadingState, (book_id, reader_id))
        snapshot = dict(state.get_progress() or {}) if state else {}
        if snapshot:
            percent_value = _percent(snapshot.get("percentage", snapshot.get("percent")))
            position = {
                "xpointer": snapshot.get("xpointer"),
                "percent": round(percent_value, 2) if percent_value is not None else None,
                "client_updated_at": snapshot.get("updated_at"),
                "device_id": "",
                "device_name": "",
            }
            if snapshot.get("cfi"):
                position["cfi"] = snapshot.get("cfi")
    state = _state_for(handler, book_id)
    return {
        "err": "ok",
        "book_id": book_id,
        "format": fmt,
        "progress_percent": state.get("progress_percent", 0),
        "read_state": state.get("read_state", 0),
        "total_seconds": state.get("total_seconds", 0),
        "last_read": state.get("last_read"),
        "location": position or {},
    }


def _quote(text):
    return '"' + str(text).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _match_job(cache, title, author, limit):
    found = []
    seen = set()

    def add(ids, score, reason):
        for book_id in ids:
            book_id = int(book_id)
            if book_id in seen:
                continue
            seen.add(book_id)
            found.append((book_id, score, reason))

    try:
        if title:
            add(list(cache.search(f"title:={_quote(title)}"))[:limit], 1.0, "title")
        if author:
            add(list(cache.search(f"authors:={_quote(author)}"))[:limit], 0.9, "author")
        if len(found) < limit and title:
            add(list(cache.search(f"title:{_quote(title)}"))[:limit], 0.7, "title_fuzzy")
        if len(found) < limit and author:
            add(list(cache.search(f"authors:{_quote(author)}"))[:limit], 0.6, "author_fuzzy")
    except Exception as exc:
        logging.warning("[koreader] match search failed: %s", exc)
    return found[:limit]


def match_books(handler, payload):
    title = str(payload.get("title") or "").strip()
    author = str(payload.get("author") or "").strip()
    if not title and not author:
        return {"err": "params.invalid", "msg": _("请提供书名或作者")}
    try:
        limit = max(1, min(int(payload.get("limit") or 10), 30))
    except (TypeError, ValueError):
        limit = 10
    found = _match_job(handler.cache, title, author, limit)
    ids = [item[0] for item in found]
    books = handler.get_books(ids=ids) if ids else []
    by_id = {book["id"]: book for book in books}
    states = _batch_states_sync(handler, ids)
    candidates = []
    for book_id, score, reason in found:
        book = by_id.get(book_id)
        if not book:
            continue
        state = states.get(str(book_id), {})
        summary = _book_summary(handler, book, {book_id: state.get("progress_percent", 0)})
        summary.update(
            {
                "book_id": book_id,
                "formats": state.get("formats", []),
                "read_state": state.get("read_state", 0),
                "score": score,
                "reason": reason,
            }
        )
        candidates.append(summary)
    return {"err": "ok", "candidates": candidates}


def _book_hash(book_id, fmt):
    return f"cloud-{book_id}-{fmt}"


def _normalize_note(note, uid):
    note_id = str(note.get("id") or "").strip()
    if not note_id:
        return None
    clean = dict(note)
    clean["id"] = note_id
    owner = clean.get("uid")
    if owner is not None:
        try:
            if int(owner) != int(uid):
                return None
        except (TypeError, ValueError):
            return None
    clean["uid"] = int(uid)
    for source, target in (("createdAt", "created_at"), ("updatedAt", "updated_at"), ("deletedAt", "deleted_at")):
        if source in clean:
            value = clean.pop(source)
            if value is None:
                clean.pop(target, None)
            else:
                try:
                    clean[target] = int(value)
                except (TypeError, ValueError):
                    clean.pop(target, None)
    for key in ("created_at", "updated_at", "deleted_at"):
        if key in clean and clean[key] is not None:
            try:
                clean[key] = int(clean[key])
            except (TypeError, ValueError):
                clean.pop(key, None)
        elif key in clean and clean[key] is None:
            clean.pop(key, None)
    if not clean.get("updated_at"):
        clean["updated_at"] = clean.get("created_at") or int(time.time() * 1000)
    return clean


def _changed_since(payload, since):
    latest = max(int(payload.get("updated_at") or 0), int(payload.get("deleted_at") or 0))
    return latest > int(since or 0)


def _note_items(records, since, always=None):
    items = []
    always = always or set()
    for payload in records.values():
        if not isinstance(payload, dict):
            continue
        if payload.get("id") not in always and not _changed_since(payload, since):
            continue
        item = dict(payload)
        if not item.get("xpointer0"):
            item["unresolvable"] = True
        items.append(item)
    items.sort(key=lambda item: (max(item.get("updated_at") or 0, item.get("deleted_at") or 0), item.get("id") or ""))
    return items[:NOTES_LIMIT]


def _connection_id(book_id, fmt):
    return f"{book_id}:{fmt}"


def _annotation_client_id(book_id, fmt, note_id):
    value = "koreader:" + hashlib.sha256(f"{book_id}:{fmt}:{note_id}".encode("utf-8")).hexdigest()
    return value[:64]


def _annotation_type(note):
    note_type = str(note.get("type") or "").strip().lower()
    if note_type in ("bookmark", "bookmark_page"):
        return "bookmark"
    content = str(note.get("note") or note.get("content") or "").strip()
    quote = str(note.get("text") or note.get("quote") or "").strip()
    if content:
        return "note"
    if quote or note.get("xpointer0"):
        return "highlight"
    return "bookmark"


def _note_quote(note):
    return str(note.get("text") or note.get("quote") or "")


def _note_content(note):
    return str(note.get("note") or note.get("content") or "")


def _resolve_note_cfi(handler, book_id, fmt, note):
    cfi = str(note.get("cfi") or "").strip()
    if cfi:
        return cfi
    quote = _note_quote(note)
    if not quote or fmt != "epub":
        return None
    try:
        return locate_epub_quote(handler.db, book_id, quote)
    except Exception as exc:
        logging.warning("[koreader] cfi lookup failed for book %s: %s", book_id, exc)
        return None


def _upsert_annotation(session, handler, reader_id, book_id, fmt, note, now):
    note_id = note["id"]
    source_id = note_id[:255]
    connection_id = _connection_id(book_id, fmt)
    source = (
        session.query(AnnotationSource)
        .join(Annotation)
        .filter(
            Annotation.reader_id == reader_id,
            Annotation.book_id == book_id,
            AnnotationSource.source_name == KOREADER_SOURCE,
            AnnotationSource.source_connection_id == connection_id,
            AnnotationSource.source_annotation_id == source_id,
        )
        .first()
    )
    annotation = source.annotation if source else None
    tombstone = (
        session.query(KoreaderNoteTombstone)
        .filter(
            KoreaderNoteTombstone.reader_id == reader_id,
            KoreaderNoteTombstone.book_id == book_id,
            KoreaderNoteTombstone.format == fmt,
            KoreaderNoteTombstone.note_id == note_id,
        )
        .first()
    )
    deleted_at = int(note.get("deleted_at") or 0)
    updated_at = int(note.get("updated_at") or 0)
    if deleted_at:
        if tombstone is None:
            tombstone = KoreaderNoteTombstone(
                reader_id=reader_id,
                book_id=book_id,
                format=fmt,
                note_id=note_id,
                deleted_at=deleted_at,
                update_time=now,
            )
            session.add(tombstone)
        elif deleted_at > (tombstone.deleted_at or 0):
            tombstone.deleted_at = deleted_at
            tombstone.update_time = now
        if annotation is not None:
            session.delete(annotation)
        return

    if tombstone is not None:
        if updated_at <= (tombstone.deleted_at or 0):
            return
        session.delete(tombstone)

    existing_ms = 0
    if annotation is not None:
        existing_ms = max(_dt_ms(annotation.update_time), _dt_ms(source.source_updated_at) if source else 0)
        if updated_at < existing_ms:
            return

    created_at = int(note.get("created_at") or updated_at)
    quote = _note_quote(note)
    content = _note_content(note)
    cfi = _resolve_note_cfi(handler, book_id, fmt, note)
    annotation_type = _annotation_type(note)
    if annotation is None:
        annotation = Annotation(
            reader_id=reader_id,
            book_id=book_id,
            client_id=_annotation_client_id(book_id, fmt, note_id),
            annotation_type=annotation_type,
            is_private=True,
            create_time=_ms_to_dt(created_at) or now,
        )
        session.add(annotation)
        session.flush()
    elif annotation.cfi and cfi is None and quote == (annotation.quote_text or ""):
        cfi = annotation.cfi

    annotation.annotation_type = annotation_type
    annotation.is_private = True
    annotation.cfi = cfi
    annotation.chapter = str(note.get("chapter") or "")[:500]
    annotation.quote_text = quote
    annotation.content = content
    annotation.color = str(note.get("color") or "")[:32]
    annotation.user_modified_at = _ms_to_dt(updated_at)
    annotation.update_time = _ms_to_dt(updated_at) or now

    if source is None:
        source = AnnotationSource(
            annotation=annotation,
            source_name=KOREADER_SOURCE,
            source_connection_id=connection_id,
            source_annotation_id=source_id,
            create_time=now,
        )
        session.add(source)
    # 外部副本只登记身份、位置与同步状态，不保存正文；正文只存在于权威记录。
    position_payload = {
        key: note.get(key) for key in ("xpointer0", "xpointer1", "pos0", "pos1", "page", "cfi") if note.get(key) is not None
    }
    serialized = json.dumps(position_payload, ensure_ascii=False, sort_keys=True)
    source.source_position = serialized
    source.source_raw_hash = hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:128]
    source.source_updated_at = _ms_to_dt(updated_at)
    source.source_sync_status = "synced"
    source.source_synced_at = now
    source.source_sync_error = None
    source.update_time = now
    session.add(source)


def _book_note_records(session, reader_id, book_id, fmt):
    connection_id = _connection_id(book_id, fmt)
    records = {}
    sources = (
        session.query(AnnotationSource)
        .join(Annotation)
        .filter(
            Annotation.reader_id == reader_id,
            Annotation.book_id == book_id,
            AnnotationSource.source_name == KOREADER_SOURCE,
            AnnotationSource.source_connection_id == connection_id,
        )
        .all()
    )
    for source in sources:
        annotation = source.annotation
        if annotation is None:
            continue
        try:
            payload = json.loads(source.source_position or "{}")
        except (TypeError, ValueError):
            payload = {}
        note = dict(payload) if isinstance(payload, dict) else {}
        note_id = str(note.get("id") or source.source_annotation_id or "").strip()
        if not note_id:
            continue
        note["id"] = note_id
        note["uid"] = reader_id
        note["text"] = annotation.quote_text or note.get("text") or ""
        note["note"] = annotation.content or note.get("note") or ""
        if annotation.color or "color" in note:
            note["color"] = annotation.color or note.get("color") or ""
        if annotation.chapter or "chapter" in note:
            note["chapter"] = annotation.chapter or note.get("chapter") or ""
        if annotation.cfi:
            note["cfi"] = annotation.cfi
        if not note.get("type"):
            note["type"] = annotation.annotation_type
        note["updated_at"] = max(
            int(note.get("updated_at") or 0),
            _dt_ms(annotation.update_time),
            _dt_ms(source.source_updated_at),
        )
        note["created_at"] = int(note.get("created_at") or _dt_ms(annotation.create_time))
        note.pop("deleted_at", None)
        records[("notes", note_id)] = note

    for tombstone in (
        session.query(KoreaderNoteTombstone)
        .filter(
            KoreaderNoteTombstone.reader_id == reader_id,
            KoreaderNoteTombstone.book_id == book_id,
            KoreaderNoteTombstone.format == fmt,
        )
        .all()
    ):
        note_id = tombstone.note_id
        deleted_at = int(tombstone.deleted_at or 0)
        live = records.get(("notes", note_id))
        if live is not None and int(live.get("updated_at") or 0) >= deleted_at:
            continue
        records.pop(("notes", note_id), None)
        records[("deleted", note_id)] = {
            "id": note_id,
            "uid": reader_id,
            "deleted_at": deleted_at,
            "updated_at": deleted_at,
        }
    return records


def exchange_annotations(handler, payload):
    book_id = _book_id(payload.get("book_id"))
    error = _check_book(handler, book_id)
    if error:
        return {"err": error, "msg": _("书籍不存在或无权限")}
    fmt = normalize_format(payload.get("format")) or "epub"
    raw_notes = payload.get("notes") or []
    if not isinstance(raw_notes, list) or len(raw_notes) > NOTES_LIMIT:
        return {"err": "params.invalid", "msg": _("标注数量超出限制")}
    reader_id = handler.current_user.id
    notes = [item for item in (_normalize_note(note, reader_id) for note in raw_notes if isinstance(note, dict)) if item]
    session = handler.session
    now = datetime.datetime.now()
    try:
        for note in notes:
            _upsert_annotation(session, handler, reader_id, book_id, fmt, note, now)
        session.commit()
    except Exception:
        session.rollback()
        logging.error("[koreader] notes push failed for user %s book %s", reader_id, book_id, exc_info=True)
        return {"err": "failed", "msg": _("标注写入失败")}
    since = _iso_to_ms(payload.get("ack"))
    records = _book_note_records(session, reader_id, book_id, fmt)
    items = _note_items(records, since, {note["id"] for note in notes})
    return {"err": "ok", "ack": _iso_now(), "notes": items, "pending": len(items)}
