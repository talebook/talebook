#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Persistent daily download quota for readers and guests.

Counting rules follow the comparison implementation while making the state
durable and concurrency safe:

- Reader quota preference lives in ``reader.extra["downloads"]["daily_quota"]``:
  ``-1`` follows the global default, ``0`` is unlimited, ``>0`` is explicit.
- Daily usage lives in ``download_quota_usage`` keyed by reader and site day.
- A reader's same book/format download within ``CHARGE_WINDOW`` seconds is
  counted once via ``download_quota_charges`` (resume, range and retries).
- Guests are counted by normalized IP per site day and book; IPv6 addresses
  are grouped by their /64 network.
- Admin readers and disabled policies never touch quota state.
"""

import contextlib
import datetime
import ipaddress
import logging
import threading
import time
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError

from webserver import loader
from webserver.models import (
    DownloadQuotaCharge,
    DownloadQuotaUsage,
    GuestDownloadDaily,
    GuestDownloadQuotaUsage,
    is_duplicate_key_error,
)


CONF = loader.get_settings()

DOWNLOAD_QUOTA_FOLLOW_GLOBAL = -1
DOWNLOAD_QUOTA_UNLIMITED = 0
MAX_DAILY_QUOTA = 100000
DEFAULT_GUEST_DOWNLOAD_QUOTA = 10
RETENTION_DAYS = 7
CHARGE_WINDOW = 3600
_WRITE_RETRIES = 5


def current_time():
    return datetime.datetime.now()


def site_today(now=None):
    """Site natural day. The server's local timezone defines the site clock."""
    return (now or current_time()).date()


def _is_sqlite(session):
    return session.get_bind().dialect.name == "sqlite"


@contextlib.contextmanager
def _write_transaction(session):
    # A handler session may already have an autobegun read transaction. Start
    # a fresh write transaction before making any quota decision.
    session.rollback()
    if _is_sqlite(session):
        session.execute(text("BEGIN IMMEDIATE"))
    try:
        yield
        session.commit()
    except Exception:
        session.rollback()
        raise


def _is_retryable_write_error(error):
    if is_duplicate_key_error(error):
        return True
    if isinstance(error, OperationalError):
        message = str(error).lower()
        return "locked" in message or "deadlock" in message
    return False


def _run_write(session, operation):
    """Run a short quota write transaction with retry for insert/lock races."""
    for attempt in range(_WRITE_RETRIES):
        try:
            with _write_transaction(session):
                return operation(session)
        except (IntegrityError, OperationalError) as error:
            if attempt == _WRITE_RETRIES - 1 or not _is_retryable_write_error(error):
                raise
            time.sleep(0.01 * (attempt + 1))


@dataclass(frozen=True)
class QuotaResult:
    allowed: bool
    used: int
    quota: int
    consumed: bool = False
    scope: str = "reader"
    day: datetime.date = None
    key: str = ""
    charge_id: int = None


def parse_reader_quota(value):
    """Validate an explicit reader quota override. Returns None when invalid."""
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and not value.is_integer():
        return None
    try:
        quota = int(value)
    except (TypeError, ValueError):
        return None
    if quota < DOWNLOAD_QUOTA_FOLLOW_GLOBAL or quota > MAX_DAILY_QUOTA:
        return None
    return quota


def reader_daily_quota(reader):
    downloads = (reader.extra or {}).get("downloads") if reader.extra else None
    if not isinstance(downloads, dict):
        return DOWNLOAD_QUOTA_FOLLOW_GLOBAL
    value = downloads.get("daily_quota", DOWNLOAD_QUOTA_FOLLOW_GLOBAL)
    parsed = parse_reader_quota(value)
    return DOWNLOAD_QUOTA_FOLLOW_GLOBAL if parsed is None else parsed


def set_reader_quota(reader, value):
    """Set a reader's quota preference while keeping any legacy extra fields."""
    quota = parse_reader_quota(value)
    if quota is None:
        raise ValueError("invalid download quota")
    extra = dict(reader.extra or {})
    downloads = extra.get("downloads")
    downloads = dict(downloads) if isinstance(downloads, dict) else {}
    downloads["daily_quota"] = quota
    extra["downloads"] = downloads
    reader.extra = extra
    return quota


def _config_quota(key, default=0):
    raw = CONF.get(key, default)
    if isinstance(raw, bool):
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(0, min(value, MAX_DAILY_QUOTA))


def global_download_quota():
    return _config_quota("GLOBAL_DOWNLOAD_QUOTA", 0)


def effective_reader_quota(reader):
    daily = reader_daily_quota(reader)
    if daily != DOWNLOAD_QUOTA_FOLLOW_GLOBAL:
        return daily
    return global_download_quota()


def _window_delta(window):
    seconds = CHARGE_WINDOW if window is None else window
    return datetime.timedelta(seconds=max(0, seconds))


class DownloadQuotaService:
    """Atomic daily quota service for logged-in readers."""

    CHARGE_WINDOW = CHARGE_WINDOW

    @classmethod
    def enabled(cls):
        return bool(CONF.get("ENABLE_DOWNLOAD_QUOTA", False))

    @classmethod
    def _active_charge(cls, session, reader_id, book_id, book_format, now, *, lock=False):
        query = session.query(DownloadQuotaCharge).filter_by(
            reader_id=reader_id, book_id=int(book_id), book_format=str(book_format).lower()
        )
        if lock:
            query = query.with_for_update()
        row = query.first()
        if row is not None and row.expires_at is not None and row.expires_at > now:
            return row
        return None

    @classmethod
    def get_usage(cls, session, reader, book_id=None, book_format=None, *, now=None):
        """Read-only quota status; used/quota include today's persisted usage."""
        now = now or current_time()
        today = site_today(now)
        quota = effective_reader_quota(reader)
        if quota == DOWNLOAD_QUOTA_UNLIMITED:
            return QuotaResult(True, 0, quota, scope="reader", day=today)
        row = session.query(DownloadQuotaUsage).filter_by(reader_id=reader.id, day=today).first()
        used = int(row.used or 0) if row is not None else 0
        allowed = quota == DOWNLOAD_QUOTA_UNLIMITED or used < quota
        if not allowed and book_id is not None and book_format:
            try:
                allowed = cls._active_charge(session, reader.id, int(book_id), book_format, now) is not None
            except (TypeError, ValueError):
                allowed = False
        return QuotaResult(allowed, used, quota, scope="reader", day=today)

    @classmethod
    def charge(cls, session, reader, book_id, book_format, *, now=None, window=None):
        """Consume one daily download unless deduplicated by the charge window.

        Raises nothing on quota denial; callers must honor ``allowed`` before
        transferring any bytes. The read-check-write happens inside one write
        transaction so concurrent downloads cannot exceed the limit.
        """
        now = now or current_time()
        today = site_today(now)
        if not cls.enabled() or reader.is_admin():
            return QuotaResult(True, 0, 0, scope="reader", day=today)
        maybe_prune(session, today)

        quota = effective_reader_quota(reader)
        if quota == DOWNLOAD_QUOTA_UNLIMITED:
            return QuotaResult(True, 0, quota, scope="reader", day=today)
        reader_id = reader.id
        try:
            book_id = int(book_id)
        except (TypeError, ValueError):
            return QuotaResult(True, 0, quota, scope="reader", day=today)
        book_format = str(book_format or "").lower()
        delta = _window_delta(window)

        def operation(db):
            active = cls._active_charge(db, reader_id, book_id, book_format, now, lock=True)
            usage = db.query(DownloadQuotaUsage).filter_by(reader_id=reader_id, day=today).with_for_update().first()
            used = int(usage.used or 0) if usage is not None else 0
            if active is not None:
                # Sliding window: retries/resumed segments keep the same charge alive.
                active.expires_at = now + delta
                active.pending = int(active.pending or 0) + 1
                db.flush()
                return QuotaResult(True, used, quota, consumed=False, scope="reader", day=today, charge_id=active.id)
            if quota != DOWNLOAD_QUOTA_UNLIMITED and used >= quota:
                return QuotaResult(False, used, quota, consumed=False, scope="reader", day=today)
            if usage is None:
                usage = DownloadQuotaUsage(reader_id=reader_id, day=today, used=1, update_time=now)
                db.add(usage)
            else:
                usage.used = used + 1
                usage.update_time = now
            charge = (
                db.query(DownloadQuotaCharge)
                .filter_by(reader_id=reader_id, book_id=book_id, book_format=book_format)
                .with_for_update()
                .first()
            )
            if charge is None:
                charge = DownloadQuotaCharge(
                    reader_id=reader_id,
                    book_id=book_id,
                    book_format=book_format,
                    charged_at=now,
                    expires_at=now + delta,
                    pending=1,
                    committed=False,
                )
                db.add(charge)
            else:
                charge.charged_at = now
                charge.expires_at = now + delta
                charge.pending = 1
                charge.committed = False
            db.flush()
            return QuotaResult(True, used + 1, quota, consumed=True, scope="reader", day=today, charge_id=charge.id)

        return _run_write(session, operation)

    @classmethod
    def commit(cls, session, reader_id, book_id, book_format, *, charge_id=None, now=None):
        """Mark a started download as completed so peer failures cannot refund it."""
        if charge_id is None:
            return
        now = now or current_time()
        try:
            book_id = int(book_id)
        except (TypeError, ValueError):
            return
        book_format = str(book_format or "").lower()

        def operation(db):
            query = db.query(DownloadQuotaCharge).filter_by(reader_id=reader_id, book_id=book_id, book_format=book_format)
            if charge_id is not None:
                query = query.filter(DownloadQuotaCharge.id == charge_id)
            charge = query.with_for_update().first()
            if charge is None:
                return
            charge.committed = True
            charge.pending = max(0, int(charge.pending or 1) - 1)
            db.flush()

        _run_write(session, operation)

    @classmethod
    def release(cls, session, reader_id, book_id, book_format, day=None, *, charge_id=None, now=None):
        """Refund a charge when this attempt failed and no peer is using it."""
        if charge_id is None:
            return
        now = now or current_time()
        day = day or site_today(now)
        try:
            book_id = int(book_id)
        except (TypeError, ValueError):
            return
        book_format = str(book_format or "").lower()

        def operation(db):
            query = db.query(DownloadQuotaCharge).filter_by(reader_id=reader_id, book_id=book_id, book_format=book_format)
            if charge_id is not None:
                query = query.filter(DownloadQuotaCharge.id == charge_id)
            charge = query.with_for_update().first()
            if charge is None:
                return
            remaining = max(0, int(charge.pending or 1) - 1)
            if remaining > 0:
                # Another concurrent attempt (for example a deduped resume/success)
                # still owns this window; do not refund or drop the charge.
                charge.pending = remaining
                db.flush()
                return
            if charge.committed:
                charge.pending = 0
                db.flush()
                return
            db.delete(charge)
            usage = db.query(DownloadQuotaUsage).filter_by(reader_id=reader_id, day=day).with_for_update().first()
            if usage is not None and (usage.used or 0) > 0:
                usage.used = usage.used - 1
                usage.update_time = now
            db.flush()

        _run_write(session, operation)

    @classmethod
    def delete_reader(cls, session, reader_id):
        """Remove quota state when a reader account is deleted."""

        def operation(db):
            db.query(DownloadQuotaCharge).filter_by(reader_id=reader_id).delete(synchronize_session=False)
            db.query(DownloadQuotaUsage).filter_by(reader_id=reader_id).delete(synchronize_session=False)
            db.flush()

        _run_write(session, operation)


def normalize_guest_ip(ip):
    raw = (ip or "").strip()
    if not raw:
        return ""
    try:
        address = ipaddress.ip_address(raw)
    except ValueError:
        return raw[:45]
    if address.version == 6:
        if address.ipv4_mapped:
            return str(address.ipv4_mapped)
        return str(ipaddress.ip_network("%s/64" % address, strict=False).network_address)
    return str(address)


class GuestDownloadQuotaService:
    """Persistent daily guest quota grouped by normalized IP."""

    @classmethod
    def enabled(cls):
        return bool(CONF.get("ENABLE_GUEST_DOWNLOAD_QUOTA", False))

    @classmethod
    def quota(cls):
        return _config_quota("GUEST_DOWNLOAD_QUOTA", DEFAULT_GUEST_DOWNLOAD_QUOTA)

    @classmethod
    def get_usage(cls, session, ip, book_id=None, *, now=None):
        now = now or current_time()
        today = site_today(now)
        if not cls.enabled():
            return QuotaResult(True, 0, 0, scope="guest", day=today)
        quota = cls.quota()
        key = normalize_guest_ip(ip)
        if not key or quota == DOWNLOAD_QUOTA_UNLIMITED:
            return QuotaResult(True, 0, quota, scope="guest", day=today, key=key)
        usage = session.query(GuestDownloadQuotaUsage).filter_by(ip=key, day=today).first()
        used = int(usage.used or 0) if usage is not None else 0
        try:
            parsed_book = int(book_id) if book_id is not None else None
        except (TypeError, ValueError):
            parsed_book = None
        if parsed_book is not None:
            recorded = (
                session.query(GuestDownloadDaily.id).filter_by(ip=key, day=today, book_id=parsed_book).first() is not None
            )
            if recorded:
                return QuotaResult(True, used, quota, scope="guest", day=today, key=key)
        return QuotaResult(used < quota, used, quota, scope="guest", day=today, key=key)

    @classmethod
    def charge(cls, session, ip, book_id, *, now=None):
        now = now or current_time()
        today = site_today(now)
        if not cls.enabled():
            return QuotaResult(True, 0, 0, scope="guest", day=today)
        maybe_prune(session, today)
        quota = cls.quota()
        key = normalize_guest_ip(ip)
        if not key or quota == DOWNLOAD_QUOTA_UNLIMITED:
            return QuotaResult(True, 0, quota, scope="guest", day=today, key=key)
        try:
            book_id = int(book_id)
        except (TypeError, ValueError):
            return QuotaResult(True, 0, quota, scope="guest", day=today, key=key)

        def operation(db):
            usage = db.query(GuestDownloadQuotaUsage).filter_by(ip=key, day=today).with_for_update().first()
            used = int(usage.used or 0) if usage is not None else 0
            recorded = db.query(GuestDownloadDaily).filter_by(ip=key, day=today, book_id=book_id).with_for_update().first()
            if recorded is not None:
                recorded.pending = int(recorded.pending or 0) + 1
                db.flush()
                return QuotaResult(True, used, quota, consumed=False, scope="guest", day=today, key=key, charge_id=recorded.id)
            if used >= quota:
                return QuotaResult(False, used, quota, consumed=False, scope="guest", day=today, key=key)
            daily = GuestDownloadDaily(ip=key, day=today, book_id=book_id, create_time=now, pending=1, committed=False)
            db.add(daily)
            if usage is None:
                db.add(GuestDownloadQuotaUsage(ip=key, day=today, used=1, update_time=now))
            else:
                usage.used = used + 1
                usage.update_time = now
            db.flush()
            return QuotaResult(True, used + 1, quota, consumed=True, scope="guest", day=today, key=key, charge_id=daily.id)

        return _run_write(session, operation)

    @classmethod
    def commit(cls, session, ip, book_id, day=None, *, charge_id=None, now=None):
        """Mark a guest download as completed so peer failures cannot refund it."""
        if charge_id is None:
            return
        key = normalize_guest_ip(ip)
        if not key:
            return
        now = now or current_time()
        day = day or site_today(now)
        try:
            book_id = int(book_id)
        except (TypeError, ValueError):
            return

        def operation(db):
            query = db.query(GuestDownloadDaily).filter_by(ip=key, day=day, book_id=book_id)
            if charge_id is not None:
                query = query.filter(GuestDownloadDaily.id == charge_id)
            daily = query.with_for_update().first()
            if daily is None:
                return
            daily.committed = True
            daily.pending = max(0, int(daily.pending or 1) - 1)
            db.flush()

        _run_write(session, operation)

    @classmethod
    def release(cls, session, ip, book_id, day=None, *, charge_id=None, now=None):
        """Remove a guest charge when this attempt failed and no peer succeeded."""
        if charge_id is None:
            return
        key = normalize_guest_ip(ip)
        if not key:
            return
        now = now or current_time()
        day = day or site_today(now)
        try:
            book_id = int(book_id)
        except (TypeError, ValueError):
            return

        def operation(db):
            query = db.query(GuestDownloadDaily).filter_by(ip=key, day=day, book_id=book_id)
            if charge_id is not None:
                query = query.filter(GuestDownloadDaily.id == charge_id)
            daily = query.with_for_update().first()
            if daily is None:
                return
            remaining = max(0, int(daily.pending or 1) - 1)
            if remaining > 0:
                daily.pending = remaining
                db.flush()
                return
            if daily.committed:
                daily.pending = 0
                db.flush()
                return
            db.delete(daily)
            usage = db.query(GuestDownloadQuotaUsage).filter_by(ip=key, day=day).with_for_update().first()
            if usage is not None and (usage.used or 0) > 0:
                usage.used = usage.used - 1
                usage.update_time = now
            db.flush()

        _run_write(session, operation)


def prune_expired(session, *, today=None, now=None, retention_days=RETENTION_DAYS):
    """Delete quota records older than the retention window."""
    now = now or current_time()
    today = today or site_today(now)
    cutoff_day = today - datetime.timedelta(days=retention_days)
    cutoff_time = now - datetime.timedelta(days=retention_days)
    deleted = {"reader_usage": 0, "reader_charges": 0, "guest_usage": 0, "guest_daily": 0}

    def operation(db):
        deleted["reader_usage"] = (
            db.query(DownloadQuotaUsage).filter(DownloadQuotaUsage.day < cutoff_day).delete(synchronize_session=False)
        )
        deleted["reader_charges"] = (
            db.query(DownloadQuotaCharge)
            .filter(DownloadQuotaCharge.expires_at < cutoff_time)
            .delete(synchronize_session=False)
        )
        deleted["guest_usage"] = (
            db.query(GuestDownloadQuotaUsage)
            .filter(GuestDownloadQuotaUsage.day < cutoff_day)
            .delete(synchronize_session=False)
        )
        deleted["guest_daily"] = (
            db.query(GuestDownloadDaily).filter(GuestDownloadDaily.day < cutoff_day).delete(synchronize_session=False)
        )
        db.flush()

    _run_write(session, operation)
    return deleted


_prune_lock = threading.Lock()
_last_prune_day = None


def maybe_prune(session, today=None):
    """Best-effort cleanup at most once per site day."""
    global _last_prune_day
    today = today or site_today()
    if _last_prune_day == today:
        return
    with _prune_lock:
        if _last_prune_day == today:
            return
        try:
            prune_expired(session, today=today)
        except Exception:
            logging.warning("[download_quota] prune failed", exc_info=True)
        finally:
            # Failures are retried on the next day, matching the reference
            # implementation's once-per-day cleanup budget.
            _last_prune_day = today


def reset_prune_schedule_for_tests():
    global _last_prune_day
    _last_prune_day = None
