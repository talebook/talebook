#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Reading duration, site-day and streak aggregation shared by web and KOReader."""

import datetime

from sqlalchemy import func

from webserver.models import ReadingDurationEntry, ReadingState


FINISH_PROGRESS_THRESHOLD = 99.5
MANUAL_READING_MAX_SECONDS = 24 * 3600


def site_now():
    return datetime.datetime.now().astimezone()


def site_today():
    return site_now().date()


def site_timezone_name():
    return site_now().tzname() or "UTC"


def daily_seconds(session, reader_id):
    rows = (
        session.query(ReadingDurationEntry.day, func.sum(ReadingDurationEntry.seconds))
        .filter(ReadingDurationEntry.reader_id == reader_id)
        .group_by(ReadingDurationEntry.day)
        .all()
    )
    result = {}
    for day, seconds in rows:
        if day is not None:
            result[day] = int(seconds or 0)
    return result


def streak_stats(days, today=None):
    """Return current and best consecutive-day streaks for a set of site days."""
    today = today or site_today()
    ordered = sorted(set(days))
    if not ordered:
        return {"current": 0, "best": 0}
    best = current_run = 1
    for previous, day in zip(ordered, ordered[1:], strict=False):
        if (day - previous).days == 1:
            current_run += 1
        else:
            current_run = 1
        best = max(best, current_run)
    current = 0
    cursor = today if today in ordered else today - datetime.timedelta(days=1)
    known = set(ordered)
    while cursor in known:
        current += 1
        cursor -= datetime.timedelta(days=1)
    return {"current": current, "best": best}


def reading_stats_summary(session, reader_id, today=None):
    today = today or site_today()
    daily = daily_seconds(session, reader_id)
    states = session.query(ReadingState.read_state, ReadingState.wants).filter(ReadingState.reader_id == reader_id).all()
    reading = sum(1 for read_state, _wants in states if read_state == 1)
    to_read = sum(1 for _read_state, wants in states if wants)
    finished = sum(1 for read_state, _wants in states if read_state == 2)
    return {
        "total_seconds": sum(daily.values()),
        "today_seconds": daily.get(today, 0),
        "streak": streak_stats(daily.keys(), today),
        "book_status": {"reading": reading, "to_read": to_read, "finished": finished},
        "daily_seconds": daily,
    }
