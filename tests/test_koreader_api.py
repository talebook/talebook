#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""KOReader 同步 API 集成测试。"""

import datetime
import json
import urllib.parse
from unittest import mock

from tests.test_main import BID_EPUB, TestWithUserLogin, enabled_builtin_plugin, get_db, temporary_book_scope
from tests.test_main import setUpModule as init
from webserver.handlers.base import BaseHandler
from webserver import main
from webserver.models import (
    Annotation,
    AnnotationSource,
    KoreaderNoteTombstone,
    KoreaderPosition,
    ReadingDurationEntry,
    ReadingState,
)
from webserver.services import koreader_service


def setUpModule():
    init()


class KoreaderApiMixin:
    def setUp(self):
        super().setUp()
        koreader_service._SECONDS_DEDUP.clear()
        self._clear_book()

    def tearDown(self):
        self._clear_book()
        super().tearDown()

    def _clear_book(self, book_id=BID_EPUB):
        session = get_db()
        sources = (
            session.query(AnnotationSource)
            .filter(
                AnnotationSource.source_name == "koreader",
                AnnotationSource.source_connection_id.like(f"{book_id}:%"),
            )
            .all()
        )
        annotation_ids = [source.annotation_id for source in sources]
        session.query(AnnotationSource).filter(
            AnnotationSource.source_name == "koreader",
            AnnotationSource.source_connection_id.like(f"{book_id}:%"),
        ).delete(synchronize_session=False)
        if annotation_ids:
            session.query(Annotation).filter(Annotation.id.in_(annotation_ids)).delete(synchronize_session=False)
        session.query(KoreaderNoteTombstone).filter(
            KoreaderNoteTombstone.reader_id == 1,
            KoreaderNoteTombstone.book_id == book_id,
        ).delete(synchronize_session=False)
        session.query(KoreaderPosition).filter(
            KoreaderPosition.reader_id == 1,
            KoreaderPosition.book_id == book_id,
        ).delete(synchronize_session=False)
        session.query(ReadingDurationEntry).filter(
            ReadingDurationEntry.reader_id == 1,
            ReadingDurationEntry.book_id == book_id,
        ).delete(synchronize_session=False)
        session.query(ReadingState).filter(
            ReadingState.reader_id == 1,
            ReadingState.book_id == book_id,
        ).delete(synchronize_session=False)
        session.commit()

    def post_json(self, path, data):
        return self.json(
            path,
            method="POST",
            body=json.dumps(data),
            headers={"Content-Type": "application/json"},
        )


class TestKoreaderReadApi(KoreaderApiMixin, TestWithUserLogin):
    def test_session_requires_login(self):
        with mock.patch("webserver.handlers.base.BaseHandler.user_id", return_value=None):
            d = self.json("/api/koreader/session")
        self.assertEqual(d["err"], "user.need_login")

    def test_session_payload(self):
        d = self.json("/api/koreader/session")
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["api"], 1)
        self.assertEqual(d["user"]["userId"], 1)
        self.assertTrue(d["allowed"]["read"])
        self.assertTrue(d["capabilities"]["annotations"])
        self.assertIn("site_url", d["server"])
        self.assertTrue(d["today"])

    def test_disabled_service(self):
        with mock.patch.dict(main.CONF, {"ENABLE_KOREADER_SERVICE": False}):
            d = self.json("/api/koreader/session")
        self.assertEqual(d["err"], "koreader.disabled")

    def test_states_respects_book_visibility(self):
        d = self.json(f"/api/koreader/states?ids={BID_EPUB},999999")
        self.assertEqual(d["err"], "ok")
        self.assertIn(str(BID_EPUB), d["states"])
        self.assertNotIn("999999", d["states"])
        self.assertIn("epub", d["states"][str(BID_EPUB)]["formats"])
        with temporary_book_scope(BID_EPUB, "private", collector_id=1), mock.patch.object(
            BaseHandler, "user_id", return_value=2
        ):
            d = self.json(f"/api/koreader/states?ids={BID_EPUB}")
        self.assertEqual(d["states"], {})

    def test_search_uses_q_and_returns_trimmed_shape(self):
        q = urllib.parse.quote("百年")
        d = self.json(f"/api/koreader/search?q={q}")
        self.assertEqual(d["err"], "ok")
        self.assertIn("total", d)
        self.assertIn("next", d)
        for book in d["books"]:
            self.assertEqual(
                set(book),
                {"id", "title", "author", "thumb", "formats", "progress_percent", "read_state", "favorite", "total_seconds"},
            )
        self.assertTrue(any(book["id"] == BID_EPUB for book in d["books"]))

    def test_home_payload_shape(self):
        d = self.json("/api/koreader/home")
        self.assertEqual(d["err"], "ok")
        self.assertIn("profile", d)
        self.assertIn("total_seconds", d["stats"])
        self.assertIn("streak", d["stats"])
        kinds = {section["kind"] for section in d["sections"]}
        self.assertTrue({"favorites", "wants", "read_done", "categories", "tags", "authors", "recent"} <= kinds)


class TestKoreaderProgressApi(KoreaderApiMixin, TestWithUserLogin):
    def test_progress_write_read_and_stale_guard(self):
        payload = {
            "book_id": BID_EPUB,
            "format": "epub",
            "progress": [120, 1000],
            "percent": 12.0,
            "location": {
                "xpointer": "/body/DocFragment[2]/body/p[3]/text().5",
                "cfi": "epubcfi(/6/4!/4/2/2/1:5)",
            },
            "device": {"id": "dev-1", "name": "Kindle"},
            "client_updated_at": 1760900000,
        }
        d = self.post_json("/api/koreader/progress", payload)
        self.assertEqual(d["err"], "ok")
        self.assertTrue(d["applied"])
        self.assertEqual(d["progress_percent"], 12.0)
        self.assertEqual(d["progress"], [120, 1000])
        self.assertEqual(d["location"]["xpointer"], payload["location"]["xpointer"])
        self.assertEqual(d["location"]["device_id"], "dev-1")
        self.assertEqual(d["read_state"], 1)

        got = self.json(f"/api/koreader/progress/{BID_EPUB}?format=epub")
        self.assertEqual(got["err"], "ok")
        self.assertEqual(got["progress_percent"], 12.0)
        self.assertEqual(got["location"]["xpointer"], payload["location"]["xpointer"])

        session = get_db()
        state = session.get(ReadingState, (BID_EPUB, 1))
        self.assertIsNotNone(state)
        snapshot = state.get_progress()
        self.assertEqual(snapshot["xpointer"], payload["location"]["xpointer"])
        self.assertEqual(snapshot["cfi"], payload["location"]["cfi"])
        self.assertEqual(snapshot["percentage"], 12.0)

        stale = dict(payload, progress=[900, 1000], client_updated_at=1760800000)
        d = self.post_json("/api/koreader/progress", stale)
        self.assertEqual(d["err"], "ok")
        self.assertFalse(d["applied"])
        self.assertIsNone(d["progress"])
        self.assertEqual(d["progress_percent"], 12.0)
        self.assertEqual(d["location"]["xpointer"], payload["location"]["xpointer"])

        finished = dict(
            payload,
            progress=[1000, 1000],
            percent=100.0,
            client_updated_at=1761000000,
        )
        d = self.post_json("/api/koreader/progress", finished)
        self.assertTrue(d["applied"])
        self.assertEqual(d["read_state"], 2)

        downgrade = {
            "book_id": BID_EPUB,
            "format": "epub",
            "progress": [200, 1000],
            "percent": 20,
            "client_updated_at": 1761100000,
        }
        d = self.post_json("/api/koreader/progress", downgrade)
        self.assertEqual(d["read_state"], 2)

    def test_progress_requires_book_access(self):
        with temporary_book_scope(BID_EPUB, "private", collector_id=1), mock.patch.object(
            BaseHandler, "user_id", return_value=2
        ):
            d = self.post_json(
                "/api/koreader/progress",
                {"book_id": BID_EPUB, "progress": [1, 10], "client_updated_at": 1760900000},
            )
            self.assertEqual(d["err"], "book.not_found")
            got = self.json(f"/api/koreader/progress/{BID_EPUB}")
            self.assertEqual(got["err"], "book.not_found")


class TestKoreaderSecondsAndStateApi(KoreaderApiMixin, TestWithUserLogin):
    def test_reading_seconds_idempotent_and_stats(self):
        today = datetime.datetime.now().astimezone().date().isoformat()
        entry = {
            "book_id": BID_EPUB,
            "format": "epub",
            "date": today,
            "seconds": 90,
            "seq": "seq-1",
        }
        d = self.post_json("/api/koreader/reading-seconds", {"entries": [entry]})
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["applied"], 1)
        self.assertEqual(d["skipped"], [])

        d = self.post_json("/api/koreader/reading-seconds", {"entries": [entry]})
        self.assertEqual(d["applied"], 0)
        self.assertEqual(d["skipped"][0]["reason"], "duplicate")

        session = get_db()
        self.assertEqual(
            session.query(ReadingDurationEntry)
            .filter(ReadingDurationEntry.reader_id == 1, ReadingDurationEntry.book_id == BID_EPUB)
            .count(),
            1,
        )

        d = self.json("/api/koreader/states?ids=%d" % BID_EPUB)
        self.assertEqual(d["states"][str(BID_EPUB)]["total_seconds"], 90)

        stats = self.json("/api/reading/stats")["stats"]
        self.assertGreaterEqual(stats["total_seconds"], 90)
        self.assertGreaterEqual(stats["today_seconds"], 90)
        self.assertIn("streak", stats)

        home = self.json("/api/koreader/home")
        self.assertGreaterEqual(home["stats"]["total_seconds"], 90)
        self.assertGreaterEqual(home["stats"]["today_seconds"], 90)

    def test_reading_seconds_skips_inaccessible_book(self):
        today = datetime.datetime.now().astimezone().date().isoformat()
        with temporary_book_scope(BID_EPUB, "private", collector_id=1), mock.patch.object(
            BaseHandler, "user_id", return_value=2
        ):
            d = self.post_json(
                "/api/koreader/reading-seconds",
                {"entries": [{"book_id": BID_EPUB, "date": today, "seconds": 30, "seq": "s"}]},
            )
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["applied"], 0)
        self.assertEqual(d["skipped"][0]["book_id"], BID_EPUB)

    def test_state_update_and_no_read_state_downgrade(self):
        d = self.post_json(
            "/api/koreader/state",
            {
                "book_id": BID_EPUB,
                "favorite": True,
                "wants": True,
                "read_state": 2,
                "download": True,
                "client_updated_at": 1760900001,
            },
        )
        self.assertEqual(d["err"], "ok")
        state = d["state"]
        self.assertEqual(state["book_id"], BID_EPUB)
        self.assertTrue(state["favorite"])
        self.assertTrue(state["wants"])
        self.assertEqual(state["read_state"], 2)
        self.assertTrue(state["download"])

        d = self.post_json(
            "/api/koreader/state",
            {"book_id": BID_EPUB, "read_state": 1, "client_updated_at": 1761000000},
        )
        self.assertEqual(d["state"]["read_state"], 2)

        d = self.post_json(
            "/api/koreader/state",
            {"book_id": BID_EPUB, "favorite": False, "client_updated_at": 1760800000},
        )
        self.assertTrue(d["state"]["favorite"])


class TestKoreaderMatchAndAnnotationsApi(KoreaderApiMixin, TestWithUserLogin):
    def test_match_returns_candidates(self):
        d = self.post_json("/api/koreader/match", {"title": "百年孤独", "author": "加西亚"})
        self.assertEqual(d["err"], "ok")
        ids = [item["book_id"] for item in d["candidates"]]
        self.assertIn(BID_EPUB, ids)
        candidate = next(item for item in d["candidates"] if item["book_id"] == BID_EPUB)
        for key in ("id", "title", "author", "img", "thumb", "progress_percent", "formats", "read_state", "score", "reason"):
            self.assertIn(key, candidate)

    def test_annotation_exchange_push_update_delete(self):
        with mock.patch.object(koreader_service, "locate_epub_quote", return_value="epubcfi(/6/2!/4/2/1:0)") as locate:
            d = self.post_json(
                "/api/koreader/annotations",
                {
                    "book_id": BID_EPUB,
                    "format": "epub",
                    "notes": [
                        {
                            "id": "ko-note-1",
                            "type": "highlight",
                            "xpointer0": "/body/DocFragment[2]/body/p[4]/text().12",
                            "text": "一段足够长的原文引用内容",
                            "note": "我的想法",
                            "chapter": "第一章",
                            "color": "#ffcc00",
                            "createdAt": 1760900000000,
                            "updatedAt": 1760900000001,
                        },
                        {
                            "id": "ko-note-cfi",
                            "type": "highlight",
                            "cfi": "epubcfi(/6/2!/4/2)",
                            "text": "只有 CFI 的标注",
                            "createdAt": 1760900000100,
                            "updatedAt": 1760900000200,
                        },
                    ],
                },
            )
        self.assertEqual(d["err"], "ok")
        self.assertTrue(d["ack"].endswith("Z"))
        self.assertEqual(d["pending"], 2)
        locate.assert_called_once()
        by_id = {item["id"]: item for item in d["notes"]}
        self.assertEqual(by_id["ko-note-1"]["cfi"], "epubcfi(/6/2!/4/2/1:0)")
        self.assertFalse(by_id["ko-note-1"].get("unresolvable"))
        self.assertTrue(by_id["ko-note-cfi"]["unresolvable"])

        session = get_db()
        annotations = (
            session.query(Annotation)
            .filter(Annotation.reader_id == 1, Annotation.book_id == BID_EPUB)
            .order_by(Annotation.id)
            .all()
        )
        self.assertEqual(len(annotations), 2)
        self.assertEqual(annotations[0].annotation_type, "note")
        self.assertEqual(annotations[0].quote_text, "一段足够长的原文引用内容")
        self.assertEqual(annotations[0].content, "我的想法")
        self.assertEqual(annotations[0].chapter, "第一章")
        self.assertEqual(annotations[0].cfi, "epubcfi(/6/2!/4/2/1:0)")
        self.assertTrue(annotations[0].is_private)
        source = session.query(AnnotationSource).filter(AnnotationSource.annotation_id == annotations[0].id).one()
        self.assertEqual(source.source_name, "koreader")
        self.assertEqual(source.source_connection_id, f"{BID_EPUB}:epub")
        self.assertEqual(source.source_annotation_id, "ko-note-1")
        self.assertEqual(session.query(KoreaderNoteTombstone).count(), 0)

        # 推送删除，并把之前 cfi 标注一并删除
        d = self.post_json(
            "/api/koreader/annotations",
            {
                "book_id": BID_EPUB,
                "format": "epub",
                "notes": [
                    {
                        "id": "ko-note-1",
                        "deletedAt": 1760900001000,
                        "updatedAt": 1760900001000,
                    },
                    {
                        "id": "ko-note-cfi",
                        "deletedAt": 1760900001100,
                        "updatedAt": 1760900001100,
                    },
                ],
            },
        )
        self.assertEqual(d["err"], "ok")
        self.assertEqual({item["id"] for item in d["notes"]}, {"ko-note-1", "ko-note-cfi"})
        self.assertTrue(all(item.get("deleted_at") for item in d["notes"]))

        session = get_db()
        self.assertEqual(session.query(Annotation).filter(Annotation.book_id == BID_EPUB).count(), 0)
        self.assertEqual(session.query(KoreaderNoteTombstone).count(), 2)

        # 不带新变更再次拉取，墓碑仍然返回
        d = self.post_json(
            "/api/koreader/annotations",
            {"book_id": BID_EPUB, "format": "epub", "notes": [], "ack": "1970-01-01T00:00:00Z"},
        )
        self.assertEqual({item["id"] for item in d["notes"]}, {"ko-note-1", "ko-note-cfi"})


    def test_annotations_isolated_per_account(self):
        self.post_json(
            "/api/koreader/annotations",
            {"book_id": BID_EPUB, "format": "epub", "notes": [{"id": "owner-note", "text": "只属于用户 1", "xpointer0": "/x"}]},
        )
        with mock.patch.object(BaseHandler, "user_id", return_value=2):
            d = self.post_json(
                "/api/koreader/annotations",
                {"book_id": BID_EPUB, "format": "epub", "notes": [], "ack": "1970-01-01T00:00:00Z"},
            )
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["notes"], [])

    def test_annotation_tombstones_are_isolated_per_format(self):
        note = {"id": "shared-note", "text": "同一标识", "xpointer0": "/x", "updatedAt": 1760900000000}
        for fmt in ("epub", "pdf"):
            d = self.post_json(
                "/api/koreader/annotations",
                {"book_id": BID_EPUB, "format": fmt, "notes": [note]},
            )
            self.assertEqual(d["err"], "ok")

        d = self.post_json(
            "/api/koreader/annotations",
            {
                "book_id": BID_EPUB,
                "format": "epub",
                "notes": [{"id": "shared-note", "deletedAt": 1760900001000, "updatedAt": 1760900001000}],
            },
        )
        self.assertEqual(d["err"], "ok")
        self.assertTrue(d["notes"][0]["deleted_at"])

        pdf = self.post_json(
            "/api/koreader/annotations",
            {"book_id": BID_EPUB, "format": "pdf", "notes": [], "ack": "1970-01-01T00:00:00Z"},
        )
        self.assertEqual(pdf["err"], "ok")
        self.assertEqual([item["id"] for item in pdf["notes"]], ["shared-note"])
        self.assertNotIn("deleted_at", pdf["notes"][0])

        session = get_db()
        tombstone = session.query(KoreaderNoteTombstone).one()
        self.assertEqual(tombstone.format, "epub")

    def test_annotation_limits_request_body_and_count(self):
        too_many = [{"id": f"n{i}", "text": "x", "xpointer0": "/x"} for i in range(koreader_service.NOTES_LIMIT + 1)]
        d = self.post_json("/api/koreader/annotations", {"book_id": BID_EPUB, "format": "epub", "notes": too_many})
        self.assertEqual(d["err"], "params.invalid")
        huge = {"book_id": BID_EPUB, "format": "epub", "notes": [], "pad": "x" * (1024 * 1024 + 10)}
        d = self.post_json("/api/koreader/annotations", huge)
        self.assertEqual(d["err"], "params.invalid")

    def test_annotation_foreign_uid_rejected(self):
        d = self.post_json(
            "/api/koreader/annotations",
            {"book_id": BID_EPUB, "format": "epub", "notes": [{"id": "foreign", "uid": 99, "text": "x"}]},
        )
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["notes"], [])
        session = get_db()
        self.assertEqual(session.query(Annotation).filter(Annotation.book_id == BID_EPUB).count(), 0)


class TestKoreaderPushApi(TestWithUserLogin):
    def test_push_non_epub_rejected(self):
        with enabled_builtin_plugin("talebook.push.koreader"):
            d = self.json(
                "/api/book/2/send_to_device",
                method="POST",
                body=json.dumps({"device_type": "koreader", "device_url": "192.168.1.9"}),
            )
        self.assertEqual(d["err"], "format.not_supported")

    def test_push_epub_uses_koreader_provider(self):
        from webserver.plugins.register import PUSH_PROVIDERS_BY_DEVICE

        provider = PUSH_PROVIDERS_BY_DEVICE["koreader"]
        with enabled_builtin_plugin("talebook.push.koreader"):
            with mock.patch.object(provider, "uploader_class") as MockUploader:
                MockUploader.return_value.upload.return_value = {"success": True, "data": {}}
                d = self.json(
                    "/api/book/1/send_to_device",
                    method="POST",
                    body=json.dumps({"device_type": "koreader", "device_url": "192.168.1.9:80"}),
                )
        self.assertEqual(d["err"], "ok")
        MockUploader.assert_called_once()
        self.assertEqual(MockUploader.return_value.upload.call_args.args[0], "http://192.168.1.9:80")

    def test_push_respects_book_visibility(self):
        with temporary_book_scope(1, "private", collector_id=1), mock.patch.object(
            BaseHandler, "user_id", return_value=2
        ):
            d = self.json(
                "/api/book/1/send_to_device",
                method="POST",
                body=json.dumps({"device_type": "koreader", "device_url": "192.168.1.9"}),
            )
        self.assertEqual(d["err"], "book.not_found")


if __name__ == "__main__":
    import unittest

    unittest.main()
