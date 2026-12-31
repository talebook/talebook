#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Tests for daily reader and guest download quotas (TB-712)."""

import datetime
import json
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest import mock

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from tests.test_main import BID_EPUB, BID_MOBI, BID_PDF, BID_TXT, TestApp, get_db
from tests.test_main import setUpModule as init
from webserver import main
from webserver.handlers.base import BaseHandler
from webserver.models import (
    Base,
    DownloadQuotaCharge,
    DownloadQuotaUsage,
    GuestDownloadDaily,
    GuestDownloadQuotaUsage,
    Reader,
)
from webserver.services import download_quota as quota_module
from webserver.services.download_quota import (
    DownloadQuotaService,
    GuestDownloadQuotaService,
    effective_reader_quota,
    normalize_guest_ip,
    parse_reader_quota,
    prune_expired,
    reader_daily_quota,
    reset_prune_schedule_for_tests,
    set_reader_quota,
    site_today,
)


def setUpModule():
    init()


def _json(response):
    return json.loads(response.body)


class QuotaTestBase(TestApp):
    def setUp(self):
        super().setUp()
        reset_prune_schedule_for_tests()
        self.addCleanup(reset_prune_schedule_for_tests)
        patcher = mock.patch.dict(
            main.CONF,
            {
                "ENABLE_DOWNLOAD_QUOTA": False,
                "GLOBAL_DOWNLOAD_QUOTA": 0,
                "ENABLE_GUEST_DOWNLOAD_QUOTA": False,
                "GUEST_DOWNLOAD_QUOTA": 10,
            },
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self._reset_quota_state()

    def _reset_quota_state(self):
        session = get_db()
        session.query(DownloadQuotaCharge).delete(synchronize_session=False)
        session.query(DownloadQuotaUsage).delete(synchronize_session=False)
        session.query(GuestDownloadDaily).delete(synchronize_session=False)
        session.query(GuestDownloadQuotaUsage).delete(synchronize_session=False)
        reader = session.query(Reader).filter(Reader.id == 2).one()
        extra = dict(reader.extra or {})
        extra.pop("downloads", None)
        reader.extra = extra
        session.commit()

    def _reader(self, reader_id=2):
        return get_db().query(Reader).filter(Reader.id == reader_id).one()

    def _usage_rows(self, reader_id=2):
        return get_db().query(DownloadQuotaUsage).filter(DownloadQuotaUsage.reader_id == reader_id).all()

    def _guest_usage(self, ip="127.0.0.1", day=None):
        day = day or site_today()
        return get_db().query(GuestDownloadQuotaUsage).filter_by(ip=ip, day=day).first()


class TestDownloadQuotaService(QuotaTestBase):
    def test_guest_ip_normalization_groups_ipv6_by_64(self):
        self.assertEqual(normalize_guest_ip("192.0.2.10"), "192.0.2.10")
        self.assertEqual(normalize_guest_ip("::ffff:192.0.2.10"), "192.0.2.10")
        first = normalize_guest_ip("2001:db8:abcd:1234::1")
        second = normalize_guest_ip("2001:db8:abcd:1234:ffff:ffff:ffff:ffff")
        other = normalize_guest_ip("2001:db8:abcd:1235::1")
        self.assertEqual(first, "2001:db8:abcd:1234::")
        self.assertEqual(first, second)
        self.assertNotEqual(first, other)
        self.assertEqual(normalize_guest_ip("not-an-ip-" + "x" * 60), ("not-an-ip-" + "x" * 60)[:45])

    def test_reader_quota_preference_follows_global_or_overrides(self):
        reader = self._reader()
        set_reader_quota(reader, -1)
        self.assertEqual(reader_daily_quota(reader), -1)
        self.assertEqual(effective_reader_quota(reader), 0)
        with mock.patch.dict(main.CONF, {"GLOBAL_DOWNLOAD_QUOTA": 4}):
            self.assertEqual(effective_reader_quota(reader), 4)
        set_reader_quota(reader, 0)
        with mock.patch.dict(main.CONF, {"GLOBAL_DOWNLOAD_QUOTA": 4}):
            self.assertEqual(effective_reader_quota(reader), 0)
        set_reader_quota(reader, 7)
        self.assertEqual(effective_reader_quota(reader), 7)
        for invalid in (-2, 100001, 1.5, True, "abc", None):
            self.assertIsNone(parse_reader_quota(invalid))

    def test_reader_charge_deduplicates_same_book_and_format_within_window(self):
        reader = self._reader()
        with (
            mock.patch.dict(
                main.CONF,
                {"ENABLE_DOWNLOAD_QUOTA": True, "GLOBAL_DOWNLOAD_QUOTA": 3, "ENABLE_GUEST_DOWNLOAD_QUOTA": False},
            ),
            mock.patch.object(quota_module, "maybe_prune"),
        ):
            start = datetime.datetime(2026, 3, 1, 10, 0, 0)
            first = DownloadQuotaService.charge(get_db(), reader, 1, "EPUB", now=start)
            self.assertTrue(first.allowed)
            self.assertTrue(first.consumed)
            self.assertEqual(first.used, 1)

            resumed = DownloadQuotaService.charge(get_db(), reader, 1, "epub", now=start + datetime.timedelta(minutes=20))
            self.assertTrue(resumed.allowed)
            self.assertFalse(resumed.consumed)
            self.assertEqual(resumed.used, 1)

            other_format = DownloadQuotaService.charge(get_db(), reader, 1, "mobi", now=start + datetime.timedelta(minutes=21))
            self.assertTrue(other_format.consumed)
            self.assertEqual(other_format.used, 2)

            # Retry extends the sliding window and remains free.
            DownloadQuotaService.charge(get_db(), reader, 1, "epub", now=start + datetime.timedelta(minutes=40))
            after_window_extension = DownloadQuotaService.charge(
                get_db(), reader, 1, "epub", now=start + datetime.timedelta(minutes=70)
            )
            self.assertFalse(after_window_extension.consumed)
            self.assertEqual(after_window_extension.used, 2)

            after_window = DownloadQuotaService.charge(
                get_db(), reader, 1, "epub", now=start + datetime.timedelta(minutes=140)
            )
            self.assertTrue(after_window.consumed)
            self.assertEqual(after_window.used, 3)

            exceeded = DownloadQuotaService.charge(get_db(), reader, 9, "epub", now=start + datetime.timedelta(minutes=150))
            self.assertFalse(exceeded.allowed)
            self.assertEqual(exceeded.used, 3)
            self.assertEqual(exceeded.quota, 3)
            self.assertEqual(len(self._usage_rows()), 1)
            self.assertEqual(self._usage_rows()[0].used, 3)

            # Same book/format dedup still lets an in-window retry through at the limit.
            at_limit = DownloadQuotaService.charge(get_db(), reader, 1, "epub", now=start + datetime.timedelta(minutes=150))
            self.assertTrue(at_limit.allowed)
            self.assertFalse(at_limit.consumed)
            status = DownloadQuotaService.get_usage(get_db(), reader, 1, "epub", now=start + datetime.timedelta(minutes=150))
            self.assertTrue(status.allowed)
            self.assertEqual(status.used, 3)

    def test_reader_quota_resets_on_next_site_day(self):
        reader = self._reader()
        day_one = datetime.datetime(2026, 4, 10, 23, 50, 0)
        day_two = datetime.datetime(2026, 4, 11, 0, 5, 0)
        with mock.patch.dict(
            main.CONF,
            {"ENABLE_DOWNLOAD_QUOTA": True, "GLOBAL_DOWNLOAD_QUOTA": 1, "ENABLE_GUEST_DOWNLOAD_QUOTA": False},
        ):
            charged = DownloadQuotaService.charge(get_db(), reader, 1, "epub", now=day_one)
            self.assertTrue(charged.allowed)
            self.assertFalse(
                DownloadQuotaService.charge(get_db(), reader, 2, "txt", now=day_one + datetime.timedelta(minutes=1)).allowed
            )
            next_status = DownloadQuotaService.get_usage(get_db(), reader, now=day_two)
            self.assertTrue(next_status.allowed)
            self.assertEqual(next_status.used, 0)
            next_charge = DownloadQuotaService.charge(get_db(), reader, 2, "txt", now=day_two)
            self.assertTrue(next_charge.allowed)
            self.assertEqual(next_charge.used, 1)
            rows = self._usage_rows()
            self.assertEqual({row.day for row in rows}, {datetime.date(2026, 4, 10), datetime.date(2026, 4, 11)})

    def test_reader_release_refunds_failed_download_and_allows_retry(self):
        reader = self._reader()
        now = datetime.datetime(2026, 5, 1, 12, 0, 0)
        with mock.patch.dict(
            main.CONF,
            {"ENABLE_DOWNLOAD_QUOTA": True, "GLOBAL_DOWNLOAD_QUOTA": 1, "ENABLE_GUEST_DOWNLOAD_QUOTA": False},
        ):
            charged = DownloadQuotaService.charge(get_db(), reader, 3, "mobi", now=now)
            self.assertTrue(charged.consumed)
            DownloadQuotaService.release(get_db(), reader.id, 3, "MOBI", day=charged.day, charge_id=charged.charge_id, now=now)
            self.assertEqual(self._usage_rows()[0].used, 0)
            retried = DownloadQuotaService.charge(get_db(), reader, 3, "mobi", now=now + datetime.timedelta(seconds=1))
            self.assertTrue(retried.allowed)
            self.assertTrue(retried.consumed)
            self.assertEqual(retried.used, 1)

    def test_reader_zero_quota_unlimited_and_does_not_record_usage(self):
        reader = self._reader()
        with mock.patch.dict(
            main.CONF,
            {"ENABLE_DOWNLOAD_QUOTA": True, "GLOBAL_DOWNLOAD_QUOTA": 0, "ENABLE_GUEST_DOWNLOAD_QUOTA": False},
        ):
            for book_id in (1, 2, 3):
                result = DownloadQuotaService.charge(get_db(), reader, book_id, "epub")
                self.assertTrue(result.allowed)
                self.assertFalse(result.consumed)
                self.assertEqual(result.used, 0)
            self.assertEqual(self._usage_rows(), [])
            self.assertEqual(get_db().query(DownloadQuotaCharge).count(), 0)
            status = DownloadQuotaService.get_usage(get_db(), reader)
            self.assertTrue(status.allowed)
            self.assertEqual(status.used, 0)

    def test_switching_quota_to_unlimited_does_not_settle_old_charge(self):
        reader = self._reader()
        now = datetime.datetime(2026, 5, 4, 12, 0, 0)
        with mock.patch.dict(
            main.CONF,
            {"ENABLE_DOWNLOAD_QUOTA": True, "GLOBAL_DOWNLOAD_QUOTA": 2, "ENABLE_GUEST_DOWNLOAD_QUOTA": False},
        ):
            old = DownloadQuotaService.charge(get_db(), reader, 3, "mobi", now=now)
            self.assertTrue(old.consumed)
            self.assertIsNotNone(old.charge_id)

        with mock.patch.dict(main.CONF, {"GLOBAL_DOWNLOAD_QUOTA": 0}):
            unlimited = DownloadQuotaService.charge(get_db(), reader, 3, "mobi", now=now)
            self.assertTrue(unlimited.allowed)
            self.assertFalse(unlimited.consumed)
            self.assertIsNone(unlimited.charge_id)
            # A caller must not settle with charge_id=None (no-op in the service).
            DownloadQuotaService.commit(get_db(), reader.id, 3, "mobi", charge_id=None, now=now)
            DownloadQuotaService.release(get_db(), reader.id, 3, "mobi", day=old.day, charge_id=None, now=now)

        charge = get_db().query(DownloadQuotaCharge).filter_by(id=old.charge_id).one()
        self.assertEqual(charge.pending, 1)
        self.assertFalse(charge.committed)
        self.assertEqual(self._usage_rows()[0].used, 1)

    def test_guest_switching_quota_to_unlimited_does_not_settle_old_charge(self):
        now = datetime.datetime(2026, 6, 5, 8, 0, 0)
        with mock.patch.dict(main.CONF, {"ENABLE_GUEST_DOWNLOAD_QUOTA": True, "GUEST_DOWNLOAD_QUOTA": 2}):
            old = GuestDownloadQuotaService.charge(get_db(), "198.51.100.12", 1, now=now)
            self.assertTrue(old.consumed)
            self.assertIsNotNone(old.charge_id)

        with mock.patch.dict(main.CONF, {"GUEST_DOWNLOAD_QUOTA": 0}):
            unlimited = GuestDownloadQuotaService.charge(get_db(), "198.51.100.12", 1, now=now)
            self.assertTrue(unlimited.allowed)
            self.assertFalse(unlimited.consumed)
            self.assertIsNone(unlimited.charge_id)
            GuestDownloadQuotaService.commit(get_db(), "198.51.100.12", 1, day=old.day, charge_id=None, now=now)
            GuestDownloadQuotaService.release(get_db(), "198.51.100.12", 1, day=old.day, charge_id=None, now=now)

        daily = get_db().query(GuestDownloadDaily).filter_by(id=old.charge_id).one()
        self.assertEqual(daily.pending, 1)
        self.assertFalse(daily.committed)
        self.assertEqual(self._guest_usage("198.51.100.12", old.day).used, 1)

    def test_reader_release_does_not_refund_when_peer_attempt_succeeded(self):
        reader = self._reader()
        now = datetime.datetime(2026, 5, 5, 12, 0, 0)
        with mock.patch.dict(
            main.CONF,
            {"ENABLE_DOWNLOAD_QUOTA": True, "GLOBAL_DOWNLOAD_QUOTA": 5, "ENABLE_GUEST_DOWNLOAD_QUOTA": False},
        ):
            first = DownloadQuotaService.charge(get_db(), reader, 3, "mobi", now=now)
            second = DownloadQuotaService.charge(get_db(), reader, 3, "mobi", now=now)
            self.assertTrue(first.consumed)
            self.assertFalse(second.consumed)
            self.assertEqual(first.charge_id, second.charge_id)

            # First attempt fails while the deduped peer is still pending.
            DownloadQuotaService.release(get_db(), reader.id, 3, "mobi", day=first.day, charge_id=first.charge_id, now=now)
            self.assertEqual(self._usage_rows()[0].used, 1)
            self.assertIsNotNone(get_db().query(DownloadQuotaCharge).filter_by(id=first.charge_id).first())

            # Peer completes; later/wrong release must not refund the counted download.
            DownloadQuotaService.commit(get_db(), reader.id, 3, "mobi", charge_id=second.charge_id, now=now)
            DownloadQuotaService.release(get_db(), reader.id, 3, "mobi", day=second.day, charge_id=second.charge_id, now=now)
            DownloadQuotaService.release(get_db(), reader.id, 3, "mobi", day=first.day, charge_id=999999, now=now)
            self.assertEqual(self._usage_rows()[0].used, 1)
            charge = get_db().query(DownloadQuotaCharge).filter_by(id=first.charge_id).first()
            self.assertIsNotNone(charge)
            self.assertTrue(charge.committed)

    def test_guest_release_does_not_refund_when_peer_attempt_succeeded(self):
        now = datetime.datetime(2026, 6, 4, 8, 0, 0)
        with mock.patch.dict(
            main.CONF,
            {"ENABLE_GUEST_DOWNLOAD_QUOTA": True, "GUEST_DOWNLOAD_QUOTA": 5},
        ):
            first = GuestDownloadQuotaService.charge(get_db(), "198.51.100.11", 1, now=now)
            second = GuestDownloadQuotaService.charge(get_db(), "198.51.100.11", 1, now=now)
            self.assertTrue(first.consumed)
            self.assertFalse(second.consumed)
            self.assertEqual(first.charge_id, second.charge_id)

            GuestDownloadQuotaService.release(get_db(), "198.51.100.11", 1, day=first.day, charge_id=first.charge_id, now=now)
            self.assertEqual(self._guest_usage("198.51.100.11", first.day).used, 1)
            self.assertIsNotNone(get_db().query(GuestDownloadDaily).filter_by(id=first.charge_id).first())

            GuestDownloadQuotaService.commit(get_db(), "198.51.100.11", 1, day=second.day, charge_id=second.charge_id, now=now)
            GuestDownloadQuotaService.release(
                get_db(), "198.51.100.11", 1, day=second.day, charge_id=second.charge_id, now=now
            )
            self.assertEqual(self._guest_usage("198.51.100.11", first.day).used, 1)
            daily = get_db().query(GuestDownloadDaily).filter_by(id=first.charge_id).first()
            self.assertIsNotNone(daily)
            self.assertTrue(daily.committed)

    def test_webdav_download_charges_dedups_releases_and_rejects(self):
        from wsgidav.dav_error import DAVError

        from webserver.webdav.dav_provider import MyBooksDavProvider, WebDavResource

        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        db_path = Path(directory.name) / "webdav_users.db"
        engine = create_engine(
            "sqlite:///%s" % db_path.as_posix(),
            connect_args={"check_same_thread": False, "timeout": 30},
        )
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        sessions = sessionmaker(bind=engine)
        with sessions.begin() as session:
            session.add(
                Reader(
                    id=2,
                    username="dav_reader",
                    name="DAV Reader",
                    email="dav@example.com",
                    active=True,
                    extra={"downloads": {"daily_quota": -1}},
                )
            )
        files = []
        for index in range(3):
            path = Path(directory.name) / ("book%d.epub" % index)
            path.write_bytes(b"epub-content-%d" % index)
            files.append(str(path))

        provider = MyBooksDavProvider(cache=None, get_session_func=sessions)
        environ = {"wsgidav.auth.user_name": "dav_reader", "wsgidav.provider": provider}

        def resource(book_id, path):
            item = {"id": book_id, "title": "Book %d" % book_id, "fmt_epub": path}
            return WebDavResource("/books/最新/%d.epub" % book_id, environ, item, None, provider)

        with mock.patch.dict(
            main.CONF,
            {
                "ENABLE_DOWNLOAD_QUOTA": True,
                "GLOBAL_DOWNLOAD_QUOTA": 1,
                "ENABLE_GUEST_DOWNLOAD_QUOTA": False,
            },
        ):
            first = resource(1, files[0]).get_content()
            self.assertEqual(first.read(), b"epub-content-0")
            first.close()
            with sessions() as session:
                self.assertEqual(session.query(DownloadQuotaUsage).filter_by(reader_id=2).one().used, 1)

            # Same book/format inside the window is deduplicated.
            second = resource(1, files[0]).get_content()
            second.seek(0)
            self.assertEqual(second.read(), b"epub-content-0")
            second.close()
            with sessions() as session:
                self.assertEqual(session.query(DownloadQuotaUsage).filter_by(reader_id=2).one().used, 1)

            # Another book exceeds the quota with a clear DAV error.
            with self.assertRaises(DAVError) as raised:
                resource(2, files[1]).get_content()
            self.assertEqual(getattr(raised.exception, "value", None), 429)

        with mock.patch.dict(
            main.CONF,
            {
                "ENABLE_DOWNLOAD_QUOTA": True,
                "GLOBAL_DOWNLOAD_QUOTA": 2,
                "ENABLE_GUEST_DOWNLOAD_QUOTA": False,
            },
        ):
            # Failed attempt before reading releases the charge and refunds usage.
            pending = resource(3, files[2]).get_content()
            pending.close()
            with sessions() as session:
                self.assertEqual(session.query(DownloadQuotaUsage).filter_by(reader_id=2).one().used, 1)
                self.assertEqual(session.query(DownloadQuotaCharge).filter_by(book_id=3).count(), 0)

            retry = resource(3, files[2]).get_content()
            self.assertEqual(retry.read(), b"epub-content-2")
            retry.close()
            with sessions() as session:
                self.assertEqual(session.query(DownloadQuotaUsage).filter_by(reader_id=2).one().used, 2)

    def test_admin_is_exempt_and_does_not_touch_quota_state(self):
        admin = self._reader(1)
        with mock.patch.dict(
            main.CONF,
            {"ENABLE_DOWNLOAD_QUOTA": True, "GLOBAL_DOWNLOAD_QUOTA": 1, "ENABLE_GUEST_DOWNLOAD_QUOTA": False},
        ):
            for book_id in (1, 2, 3, 4, 5):
                result = DownloadQuotaService.charge(get_db(), admin, book_id, "epub", now=datetime.datetime(2026, 5, 2, 9))
                self.assertTrue(result.allowed)
                self.assertFalse(result.consumed)
            self.assertEqual(self._usage_rows(1), [])
            status = DownloadQuotaService.get_usage(get_db(), admin)
            self.assertTrue(status.allowed)
            self.assertEqual(status.used, 0)

    def test_disabled_reader_quota_does_not_consume(self):
        reader = self._reader()
        with mock.patch.dict(
            main.CONF,
            {"ENABLE_DOWNLOAD_QUOTA": False, "GLOBAL_DOWNLOAD_QUOTA": 1, "ENABLE_GUEST_DOWNLOAD_QUOTA": False},
        ):
            result = DownloadQuotaService.charge(get_db(), reader, 1, "epub")
            self.assertTrue(result.allowed)
            self.assertFalse(result.consumed)
            self.assertEqual(self._usage_rows(), [])

    def test_guest_charge_deduplicates_book_per_day_and_resets_next_day(self):
        day_one = datetime.datetime(2026, 6, 1, 23, 55, 0)
        day_two = datetime.datetime(2026, 6, 2, 0, 5, 0)
        with mock.patch.dict(
            main.CONF,
            {
                "ENABLE_DOWNLOAD_QUOTA": False,
                "ENABLE_GUEST_DOWNLOAD_QUOTA": True,
                "GUEST_DOWNLOAD_QUOTA": 1,
            },
        ):
            first = GuestDownloadQuotaService.charge(get_db(), "2001:db8:1:2::1", 1, now=day_one)
            self.assertTrue(first.allowed)
            self.assertTrue(first.consumed)
            same_book = GuestDownloadQuotaService.charge(get_db(), "2001:db8:1:2::abcd", 1, now=day_one)
            self.assertTrue(same_book.allowed)
            self.assertFalse(same_book.consumed)
            self.assertEqual(same_book.used, 1)
            denied = GuestDownloadQuotaService.charge(get_db(), "2001:db8:1:2::ffff", 2, now=day_one)
            self.assertFalse(denied.allowed)
            self.assertEqual(denied.used, 1)
            different_64 = GuestDownloadQuotaService.charge(get_db(), "2001:db8:1:3::1", 2, now=day_one)
            self.assertTrue(different_64.allowed)
            self.assertEqual(different_64.used, 1)
            next_day = GuestDownloadQuotaService.charge(get_db(), "2001:db8:1:2::1", 1, now=day_two)
            self.assertTrue(next_day.allowed)
            self.assertTrue(next_day.consumed)
            self.assertEqual(next_day.used, 1)
            self.assertIsNotNone(self._guest_usage("2001:db8:1:2::", datetime.date(2026, 6, 2)))

    def test_guest_release_refunds_failed_download(self):
        now = datetime.datetime(2026, 6, 3, 8, 0, 0)
        with mock.patch.dict(
            main.CONF,
            {"ENABLE_GUEST_DOWNLOAD_QUOTA": True, "GUEST_DOWNLOAD_QUOTA": 1},
        ):
            charged = GuestDownloadQuotaService.charge(get_db(), "198.51.100.7", 1, now=now)
            self.assertTrue(charged.consumed)
            GuestDownloadQuotaService.release(
                get_db(), "198.51.100.7", 1, day=charged.day, charge_id=charged.charge_id, now=now
            )
            self.assertEqual(self._guest_usage("198.51.100.7", charged.day).used, 0)
            retry = GuestDownloadQuotaService.charge(get_db(), "198.51.100.7", 1, now=now + datetime.timedelta(seconds=1))
            self.assertTrue(retry.allowed)
            self.assertTrue(retry.consumed)
            self.assertEqual(retry.used, 1)

    def test_invalid_book_id_is_ignored_by_services(self):
        reader = self._reader()
        with mock.patch.dict(
            main.CONF,
            {
                "ENABLE_DOWNLOAD_QUOTA": True,
                "GLOBAL_DOWNLOAD_QUOTA": 1,
                "ENABLE_GUEST_DOWNLOAD_QUOTA": True,
                "GUEST_DOWNLOAD_QUOTA": 1,
            },
        ):
            self.assertTrue(DownloadQuotaService.charge(get_db(), reader, "bad", "epub").allowed)
            self.assertTrue(GuestDownloadQuotaService.charge(get_db(), "198.51.100.8", "bad").allowed)
            self.assertEqual(self._usage_rows(), [])
            self.assertEqual(GuestDownloadQuotaService.get_usage(get_db(), "198.51.100.8", "bad").used, 0)

    def test_cleanup_removes_old_quota_records_and_keeps_recent(self):
        now = datetime.datetime(2026, 7, 20, 12, 0, 0)
        today = site_today(now)
        old_day = today - datetime.timedelta(days=30)
        old_time = now - datetime.timedelta(days=30)
        session = get_db()
        session.add_all(
            [
                DownloadQuotaUsage(reader_id=2, day=old_day, used=5, update_time=old_time),
                DownloadQuotaUsage(reader_id=2, day=today, used=1, update_time=now),
                DownloadQuotaCharge(reader_id=2, book_id=1, book_format="epub", charged_at=old_time, expires_at=old_time),
                DownloadQuotaCharge(reader_id=2, book_id=2, book_format="epub", charged_at=now, expires_at=now),
                GuestDownloadQuotaUsage(ip="203.0.113.1", day=old_day, used=5, update_time=old_time),
                GuestDownloadQuotaUsage(ip="203.0.113.1", day=today, used=1, update_time=now),
                GuestDownloadDaily(ip="203.0.113.1", day=old_day, book_id=1, create_time=old_time),
                GuestDownloadDaily(ip="203.0.113.1", day=today, book_id=1, create_time=now),
            ]
        )
        session.commit()

        deleted = prune_expired(session, today=today, now=now)
        self.assertEqual(deleted["reader_usage"], 1)
        self.assertEqual(deleted["reader_charges"], 1)
        self.assertEqual(deleted["guest_usage"], 1)
        self.assertEqual(deleted["guest_daily"], 1)
        session.expire_all()
        self.assertEqual(
            session.query(DownloadQuotaUsage).filter_by(reader_id=2).one().day,
            today,
        )
        self.assertEqual(session.query(DownloadQuotaCharge).count(), 1)
        self.assertEqual(session.query(GuestDownloadQuotaUsage).count(), 1)
        self.assertEqual(session.query(GuestDownloadDaily).count(), 1)

    def test_maybe_prune_runs_automatically_once_per_day(self):
        now = datetime.datetime(2026, 7, 21, 12, 0, 0)
        old_day = site_today(now) - datetime.timedelta(days=30)
        session = get_db()
        session.add(DownloadQuotaUsage(reader_id=2, day=old_day, used=1, update_time=now))
        session.commit()
        reset_prune_schedule_for_tests()
        with mock.patch.object(quota_module, "current_time", return_value=now):
            quota_module.maybe_prune(session, today=site_today(now))
        session.expire_all()
        self.assertIsNone(session.query(DownloadQuotaUsage).filter_by(reader_id=2, day=old_day).first())


class TestDownloadQuotaConcurrency(QuotaTestBase):
    def _temp_db(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        db_path = Path(directory.name) / "users.db"
        engine = create_engine(
            "sqlite:///%s" % db_path.as_posix(),
            connect_args={"check_same_thread": False, "timeout": 30},
        )
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        sessions = sessionmaker(bind=engine)
        with sessions.begin() as session:
            session.add(Reader(id=2, username="quota_reader", name="Reader", email="reader@example.com", active=True))
        return sessions

    def _run_concurrent_charges(self, sessions, count, action):
        barrier = Barrier(count, timeout=10)

        def worker(index):
            session = sessions()
            try:
                barrier.wait()
                return action(session, index)
            finally:
                session.close()

        with ThreadPoolExecutor(max_workers=count) as pool:
            return list(pool.map(worker, range(count)))

    def test_concurrent_reader_charges_never_exceed_limit(self):
        sessions = self._temp_db()
        with mock.patch.dict(
            main.CONF,
            {"ENABLE_DOWNLOAD_QUOTA": True, "GLOBAL_DOWNLOAD_QUOTA": 3, "ENABLE_GUEST_DOWNLOAD_QUOTA": False},
        ):

            def action(session, index):
                reader = session.get(Reader, 2)
                return DownloadQuotaService.charge(session, reader, index + 1, "epub", now=datetime.datetime(2026, 8, 1, 9))

            results = self._run_concurrent_charges(sessions, 12, action)
        self.assertEqual(sum(1 for result in results if result.allowed), 3)
        self.assertEqual(sum(1 for result in results if result.consumed), 3)
        self.assertEqual(sum(1 for result in results if not result.allowed), 9)
        with sessions() as session:
            usage = session.query(DownloadQuotaUsage).filter_by(reader_id=2).one()
            self.assertEqual(usage.used, 3)
            self.assertEqual(session.query(DownloadQuotaCharge).count(), 3)

    def test_concurrent_guest_charges_never_exceed_limit(self):
        sessions = self._temp_db()
        with mock.patch.dict(
            main.CONF,
            {"ENABLE_GUEST_DOWNLOAD_QUOTA": True, "GUEST_DOWNLOAD_QUOTA": 2},
        ):

            def action(session, index):
                return GuestDownloadQuotaService.charge(
                    session, "198.51.100.20", index + 1, now=datetime.datetime(2026, 8, 2, 9)
                )

            results = self._run_concurrent_charges(sessions, 8, action)
        self.assertEqual(sum(1 for result in results if result.allowed), 2)
        self.assertEqual(sum(1 for result in results if result.consumed), 2)
        self.assertEqual(sum(1 for result in results if not result.allowed), 6)
        with sessions() as session:
            usage = session.query(GuestDownloadQuotaUsage).filter_by(ip="198.51.100.20").one()
            self.assertEqual(usage.used, 2)
            self.assertEqual(session.query(GuestDownloadDaily).filter_by(ip="198.51.100.20").count(), 2)

    def test_concurrent_same_book_guest_charge_counts_once(self):
        sessions = self._temp_db()
        with mock.patch.dict(
            main.CONF,
            {"ENABLE_GUEST_DOWNLOAD_QUOTA": True, "GUEST_DOWNLOAD_QUOTA": 5},
        ):

            def action(session, index):
                return GuestDownloadQuotaService.charge(session, "198.51.100.21", 7, now=datetime.datetime(2026, 8, 2, 9))

            results = self._run_concurrent_charges(sessions, 6, action)
        self.assertTrue(all(result.allowed for result in results))
        self.assertEqual(sum(1 for result in results if result.consumed), 1)
        with sessions() as session:
            usage = session.query(GuestDownloadQuotaUsage).filter_by(ip="198.51.100.21").one()
            self.assertEqual(usage.used, 1)
            self.assertEqual(session.query(GuestDownloadDaily).filter_by(ip="198.51.100.21").count(), 1)


class TestDownloadQuotaHttp(QuotaTestBase):
    def test_reader_http_enforces_quota_before_body_and_dedups_resume(self):
        with (
            mock.patch.dict(
                main.CONF,
                {"ENABLE_DOWNLOAD_QUOTA": True, "GLOBAL_DOWNLOAD_QUOTA": 2, "ENABLE_GUEST_DOWNLOAD_QUOTA": False},
            ),
            mock.patch.object(BaseHandler, "user_id", return_value=2),
        ):
            full = self.fetch(f"/api/book/{BID_EPUB}.epub")
            self.assertEqual(full.code, 200)
            self.assertTrue(full.body)

            ranged = self.fetch(f"/api/book/{BID_EPUB}.epub", headers={"Range": "bytes=0-0"})
            self.assertEqual(ranged.code, 206)
            self.assertEqual(len(ranged.body), 1)

            retry = self.fetch(f"/api/book/{BID_EPUB}.epub")
            self.assertEqual(retry.code, 200)

            status = self.json("/api/book/download_quota?book_id=1&format=epub")
            self.assertEqual(status["err"], "ok")
            self.assertTrue(status["allowed"])
            self.assertEqual(status["used"], 1)
            self.assertEqual(status["quota"], 2)
            self.assertEqual(status["scope"], "reader")

            second_book = self.fetch(f"/api/book/{BID_TXT}.txt")
            self.assertEqual(second_book.code, 200)
            self.assertEqual(self.json("/api/book/download_quota")["used"], 2)

            head = self.fetch(f"/api/book/{BID_MOBI}.mobi", method="HEAD", follow_redirects=False)
            self.assertEqual(head.code, 200)
            self.assertEqual(self.json("/api/book/download_quota")["used"], 2)

            denied = self.fetch(f"/api/book/{BID_MOBI}.mobi")
            self.assertEqual(denied.code, 429)
            body = _json(denied)
            self.assertEqual(body["err"], "quota.exceeded")
            self.assertFalse(body["allowed"])
            self.assertEqual(body["used"], 2)
            self.assertEqual(body["quota"], 2)
            self.assertEqual(body["scope"], "reader")
            self.assertIn("2/2", body["msg"])
            self.assertEqual(denied.headers["X-Download-Quota-Used"], "2")
            self.assertEqual(denied.headers["X-Download-Quota-Limit"], "2")
            self.assertTrue(denied.headers["Content-Type"].startswith("application/json"))
            self.assertNotIn("attachment", denied.headers.get("Content-Disposition", ""))
            self.assertNotIn(b"AN TU SHENG TONG HUA", denied.body)

            denied_status = self.json("/api/book/download_quota?book_id=3&format=mobi")
            self.assertEqual(denied_status["err"], "quota.exceeded")
            self.assertFalse(denied_status["allowed"])

            # Inline online reading (PDF preview) does not consume download quota.
            inline_read = self.fetch(f"/api/book/{BID_PDF}.pdf?inline=1")
            self.assertEqual(inline_read.code, 200)
            self.assertEqual(self.json("/api/book/download_quota")["used"], 2)

            # Non-PDF inline=1 still returns an attachment and cannot bypass quota.
            # Use a book/format that has no active charge in the current window.
            inline_denied = self.fetch(f"/api/book/{BID_MOBI}.mobi?inline=1")
            self.assertEqual(inline_denied.code, 429)
            self.assertEqual(self.json("/api/book/download_quota")["used"], 2)

            invalid = self.fetch("/api/book/999.epub")
            self.assertEqual(invalid.code, 404)
            self.assertEqual(self.json("/api/book/download_quota")["used"], 2)

            # Quota status tolerates an invalid book id without consuming.
            bad_status = self.json("/api/book/download_quota?book_id=bad&format=")
            self.assertEqual(bad_status["used"], 2)
            self.assertEqual(bad_status["quota"], 2)

    def test_reader_failed_stream_refunds_quota(self):
        from webserver.handlers.book import BookDownload

        def failing_stream(self, abspath, start, end, ticket):
            raise IOError("simulated stream failure")
            yield b""  # pragma: no cover

        with (
            mock.patch.dict(
                main.CONF,
                {"ENABLE_DOWNLOAD_QUOTA": True, "GLOBAL_DOWNLOAD_QUOTA": 1, "ENABLE_GUEST_DOWNLOAD_QUOTA": False},
            ),
            mock.patch.object(BaseHandler, "user_id", return_value=2),
            mock.patch.object(BookDownload, "_stream_with_quota", failing_stream),
            mock.patch.object(DownloadQuotaService, "release", wraps=DownloadQuotaService.release) as release_mock,
        ):
            response = self.fetch(f"/api/book/{BID_EPUB}.epub")
            self.assertEqual(response.code, 500)
            self.assertEqual(release_mock.call_count, 1)
            rows = self._usage_rows()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].used, 0)
            self.assertEqual(get_db().query(DownloadQuotaCharge).count(), 0)

    def test_http_unlimited_download_failure_does_not_settle_old_charge(self):
        from webserver.handlers.book import BookDownload

        def failing_stream(self, abspath, start, end, ticket):
            raise IOError("simulated stream failure")
            yield b""  # pragma: no cover

        session = get_db()
        reader = session.query(Reader).filter(Reader.id == 2).one()
        with mock.patch.dict(
            main.CONF,
            {"ENABLE_DOWNLOAD_QUOTA": True, "GLOBAL_DOWNLOAD_QUOTA": 2, "ENABLE_GUEST_DOWNLOAD_QUOTA": False},
        ):
            old = DownloadQuotaService.charge(session, reader, BID_EPUB, "epub")
            self.assertTrue(old.consumed)
        with (
            mock.patch.dict(main.CONF, {"GLOBAL_DOWNLOAD_QUOTA": 0}),
            mock.patch.object(BaseHandler, "user_id", return_value=2),
            mock.patch.object(BookDownload, "_stream_with_quota", failing_stream),
            mock.patch.object(DownloadQuotaService, "release", wraps=DownloadQuotaService.release) as release_mock,
        ):
            response = self.fetch(f"/api/book/{BID_EPUB}.epub")
            self.assertEqual(response.code, 500)
            self.assertEqual(release_mock.call_count, 0)

        session = get_db()
        charge = session.query(DownloadQuotaCharge).filter_by(id=old.charge_id).one()
        self.assertEqual(charge.pending, 1)
        self.assertFalse(charge.committed)
        usage = session.query(DownloadQuotaUsage).filter_by(reader_id=2).one()
        self.assertEqual(usage.used, 1)

    def test_reader_quota_disabled_and_admin_exemption(self):
        with mock.patch.dict(
            main.CONF,
            {"ENABLE_DOWNLOAD_QUOTA": False, "GLOBAL_DOWNLOAD_QUOTA": 1, "ENABLE_GUEST_DOWNLOAD_QUOTA": False},
        ):
            with mock.patch.object(BaseHandler, "user_id", return_value=2):
                for book_id, fmt in ((BID_EPUB, "epub"), (BID_TXT, "txt"), (BID_MOBI, "mobi")):
                    self.assertEqual(self.fetch(f"/api/book/{book_id}.{fmt}").code, 200)
                self.assertEqual(self._usage_rows(), [])

        with mock.patch.dict(
            main.CONF,
            {"ENABLE_DOWNLOAD_QUOTA": True, "GLOBAL_DOWNLOAD_QUOTA": 1, "ENABLE_GUEST_DOWNLOAD_QUOTA": False},
        ):
            with mock.patch.object(BaseHandler, "user_id", return_value=1):
                for book_id, fmt in ((BID_EPUB, "epub"), (BID_TXT, "txt"), (BID_MOBI, "mobi")):
                    self.assertEqual(self.fetch(f"/api/book/{book_id}.{fmt}").code, 200)
                self.assertEqual(self._usage_rows(1), [])
                status = self.json("/api/book/download_quota")
                self.assertTrue(status["allowed"])
                self.assertTrue(status["exempt"])
                self.assertEqual(status["used"], 0)

    def test_guest_http_quota_dedups_book_and_ignores_head_and_invalid(self):
        with (
            mock.patch.dict(
                main.CONF,
                {
                    "ALLOW_GUEST_DOWNLOAD": True,
                    "ENABLE_GUEST_DOWNLOAD_QUOTA": True,
                    "GUEST_DOWNLOAD_QUOTA": 1,
                },
            ),
            mock.patch.object(BaseHandler, "user_id", return_value=None),
        ):
            first = self.fetch(f"/api/book/{BID_EPUB}.epub")
            self.assertEqual(first.code, 200)

            resumed = self.fetch(f"/api/book/{BID_EPUB}.epub", headers={"Range": "bytes=0-0"})
            self.assertEqual(resumed.code, 206)

            status = self.json("/api/book/download_quota?book_id=1")
            self.assertEqual(status["err"], "ok")
            self.assertTrue(status["allowed"])
            self.assertEqual(status["used"], 1)
            self.assertEqual(status["quota"], 1)
            self.assertEqual(status["scope"], "guest")
            self.assertEqual(self._guest_usage().used, 1)

            denied = self.fetch(f"/api/book/{BID_TXT}.txt")
            self.assertEqual(denied.code, 429)
            body = _json(denied)
            self.assertEqual(body["err"], "quota.exceeded")
            self.assertEqual(body["scope"], "guest")
            self.assertEqual(body["used"], 1)
            self.assertEqual(body["quota"], 1)
            self.assertIn("1/1", body["msg"])

            denied_status = self.json("/api/book/download_quota?book_id=2")
            self.assertEqual(denied_status["err"], "quota.exceeded")
            self.assertFalse(denied_status["allowed"])

            head = self.fetch(f"/api/book/{BID_TXT}.txt", method="HEAD", follow_redirects=False)
            self.assertEqual(head.code, 200)
            invalid = self.fetch("/api/book/999.epub")
            self.assertEqual(invalid.code, 404)
            self.assertEqual(self._guest_usage().used, 1)

    def test_reader_inline_epub_cannot_bypass_quota(self):
        session = get_db()
        session.add(
            DownloadQuotaUsage(
                reader_id=2,
                day=site_today(),
                used=1,
                update_time=datetime.datetime.now(),
            )
        )
        session.commit()
        with (
            mock.patch.dict(
                main.CONF,
                {"ENABLE_DOWNLOAD_QUOTA": True, "GLOBAL_DOWNLOAD_QUOTA": 1, "ENABLE_GUEST_DOWNLOAD_QUOTA": False},
            ),
            mock.patch.object(BaseHandler, "user_id", return_value=2),
        ):
            denied = self.fetch(f"/api/book/{BID_EPUB}.epub?inline=1")
            self.assertEqual(denied.code, 429)
            body = _json(denied)
            self.assertEqual(body["err"], "quota.exceeded")
            self.assertEqual(body["used"], 1)
            self.assertEqual(body["quota"], 1)
            self.assertEqual(self.json("/api/book/download_quota")["used"], 1)

    def test_guest_inline_epub_cannot_bypass_quota(self):
        session = get_db()
        session.add(
            GuestDownloadQuotaUsage(
                ip="127.0.0.1",
                day=site_today(),
                used=1,
                update_time=datetime.datetime.now(),
            )
        )
        session.commit()
        with (
            mock.patch.dict(
                main.CONF,
                {
                    "ALLOW_GUEST_DOWNLOAD": True,
                    "ENABLE_GUEST_DOWNLOAD_QUOTA": True,
                    "GUEST_DOWNLOAD_QUOTA": 1,
                },
            ),
            mock.patch.object(BaseHandler, "user_id", return_value=None),
        ):
            denied = self.fetch(f"/api/book/{BID_EPUB}.epub?inline=1")
            self.assertEqual(denied.code, 429)
            body = _json(denied)
            self.assertEqual(body["err"], "quota.exceeded")
            self.assertEqual(body["scope"], "guest")
            self.assertEqual(body["used"], 1)
            self.assertEqual(self._guest_usage().used, 1)

    def test_rejected_and_missing_downloads_do_not_update_history_or_counts(self):
        from webserver.models import Item

        session = get_db()
        reader = session.query(Reader).filter(Reader.id == 2).one()
        extra = dict(reader.extra or {})
        extra.pop("download_history", None)
        reader.extra = extra
        txt_item = session.query(Item).filter(Item.book_id == BID_TXT).first()
        txt_before = txt_item.count_download if txt_item is not None else 0
        existing_ids = [row[0] for row in session.query(Item.book_id).all()]
        missing_book_id = max(existing_ids or [0]) + 1000
        session.commit()
        with (
            mock.patch.dict(
                main.CONF,
                {"ENABLE_DOWNLOAD_QUOTA": True, "GLOBAL_DOWNLOAD_QUOTA": 1, "ENABLE_GUEST_DOWNLOAD_QUOTA": False},
            ),
            mock.patch.object(BaseHandler, "user_id", return_value=2),
        ):
            ok = self.fetch(f"/api/book/{BID_EPUB}.epub")
            self.assertEqual(ok.code, 200)
            denied = self.fetch(f"/api/book/{BID_TXT}.txt")
            self.assertEqual(denied.code, 429)
            missing = self.fetch(f"/api/book/{missing_book_id}.epub")
            self.assertEqual(missing.code, 404)

        session = get_db()
        txt_item = session.query(Item).filter(Item.book_id == BID_TXT).first()
        self.assertEqual(txt_item.count_download if txt_item is not None else 0, txt_before)
        self.assertIsNone(session.query(Item).filter(Item.book_id == missing_book_id).first())
        reader = session.query(Reader).filter(Reader.id == 2).one()
        history = (reader.extra or {}).get("download_history", [])
        self.assertNotIn(BID_TXT, [entry["id"] for entry in history])
        self.assertNotIn(missing_book_id, [entry["id"] for entry in history])

    def test_guest_quota_status_disabled(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=None):
            status = self.json("/api/book/download_quota?book_id=1")
        self.assertEqual(status["err"], "ok")
        self.assertTrue(status["allowed"])
        self.assertFalse(status["enabled"])

    def test_admin_users_exposes_and_updates_reader_quota(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            listing = self.json("/api/admin/users?num=0")
            user_two = next(item for item in listing["users"]["items"] if item["id"] == 2)
            self.assertEqual(user_two["download_quota"], -1)
            self.assertEqual(user_two["download_quota_used"], 0)
            self.assertEqual(user_two["download_quota_limit"], 0)

            for invalid in (-2, 1.5, True, "bad"):
                response = self.json(
                    "/api/admin/users",
                    method="POST",
                    body=json.dumps({"id": 2, "download_quota": invalid}),
                )
                self.assertEqual(response["err"], "params.download_quota.invalid")

            with mock.patch.dict(main.CONF, {"GLOBAL_DOWNLOAD_QUOTA": 5}):
                response = self.json(
                    "/api/admin/users",
                    method="POST",
                    body=json.dumps({"id": 2, "download_quota": 2}),
                )
                self.assertEqual(response["err"], "ok")
                listing = self.json("/api/admin/users?num=0")
                user_two = next(item for item in listing["users"]["items"] if item["id"] == 2)
                self.assertEqual(user_two["download_quota"], 2)
                self.assertEqual(user_two["download_quota_limit"], 2)

                with (
                    mock.patch.object(BaseHandler, "user_id", return_value=2),
                    mock.patch.dict(main.CONF, {"ENABLE_DOWNLOAD_QUOTA": True}),
                ):
                    self.assertEqual(self.fetch(f"/api/book/{BID_EPUB}.epub").code, 200)
                    self.assertEqual(self.fetch(f"/api/book/{BID_TXT}.txt").code, 200)
                    self.assertEqual(self.fetch(f"/api/book/{BID_MOBI}.mobi").code, 429)
                listing = self.json("/api/admin/users?num=0")
                user_two = next(item for item in listing["users"]["items"] if item["id"] == 2)
                self.assertEqual(user_two["download_quota_used"], 2)

                # Unlimited override (0) bypasses the global quota.
                response = self.json("/api/admin/users", method="POST", body=json.dumps({"id": 2, "download_quota": 0}))
                self.assertEqual(response["err"], "ok")
                with (
                    mock.patch.object(BaseHandler, "user_id", return_value=2),
                    mock.patch.dict(main.CONF, {"ENABLE_DOWNLOAD_QUOTA": True}),
                ):
                    self.assertEqual(self.fetch(f"/api/book/{BID_MOBI}.mobi").code, 200)

                # -1 follows global again.
                self.json("/api/admin/users", method="POST", body=json.dumps({"id": 2, "download_quota": -1}))
                listing = self.json("/api/admin/users?num=0")
                user_two = next(item for item in listing["users"]["items"] if item["id"] == 2)
                self.assertEqual(user_two["download_quota"], -1)
                self.assertEqual(user_two["download_quota_limit"], 5)

    def test_admin_settings_validates_and_saves_quota_settings(self):
        conf = main.loader.get_settings()
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            settings = self.json("/api/admin/settings")["settings"]
            for key in (
                "ENABLE_DOWNLOAD_QUOTA",
                "GLOBAL_DOWNLOAD_QUOTA",
                "ENABLE_GUEST_DOWNLOAD_QUOTA",
                "GUEST_DOWNLOAD_QUOTA",
            ):
                self.assertIn(key, settings)

            with tempfile.TemporaryDirectory() as tmpdir:
                with (
                    mock.patch("webserver.loader.SettingsLoader.set_store_path", return_value=tmpdir),
                    mock.patch.dict(conf, nuxt_env_path=os.path.join(tmpdir, ".env")),
                ):
                    response = self.json(
                        "/api/admin/settings",
                        method="POST",
                        body=json.dumps(
                            {
                                "ENABLE_DOWNLOAD_QUOTA": True,
                                "GLOBAL_DOWNLOAD_QUOTA": 3,
                                "ENABLE_GUEST_DOWNLOAD_QUOTA": True,
                                "GUEST_DOWNLOAD_QUOTA": 8,
                            }
                        ),
                    )
                    self.assertEqual(response["err"], "ok")
                    self.assertTrue(response["rsp"]["ENABLE_DOWNLOAD_QUOTA"])
                    self.assertEqual(response["rsp"]["GLOBAL_DOWNLOAD_QUOTA"], 3)
                    self.assertTrue(response["rsp"]["ENABLE_GUEST_DOWNLOAD_QUOTA"])
                    self.assertEqual(response["rsp"]["GUEST_DOWNLOAD_QUOTA"], 8)

                    for key in ("ENABLE_DOWNLOAD_QUOTA", "ENABLE_GUEST_DOWNLOAD_QUOTA"):
                        for invalid in ("true", 1, None):
                            response = self.json("/api/admin/settings", method="POST", body=json.dumps({key: invalid}))
                            self.assertEqual(response["err"], "params.%s" % key.lower())
                    for key in ("GLOBAL_DOWNLOAD_QUOTA", "GUEST_DOWNLOAD_QUOTA"):
                        for invalid in (-1, 100001, True, 1.5, "abc", None):
                            response = self.json("/api/admin/settings", method="POST", body=json.dumps({key: invalid}))
                            self.assertEqual(response["err"], "params.%s" % key.lower())
