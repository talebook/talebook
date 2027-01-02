#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import contextlib
import datetime
import hashlib
import json
import uuid
from unittest import mock

from tests.test_main import BID_EPUB, BaseHandler, TestApp, TestWithUserLogin, get_db, temporary_book_scope
from tests.test_main import setUpModule as init
from webserver.handlers.base import BaseHandler
from webserver.handlers.book import CONF


def setUpModule():
    init()


class TestBookReadingState(TestWithUserLogin):
    def _clear_reading_state(self, book_id, reader_id=1):
        from webserver.models import ReadingState

        session = get_db()
        state = (
            session.query(ReadingState)
            .filter(ReadingState.book_id == book_id, ReadingState.reader_id == reader_id)
            .first()
        )
        if state:
            session.delete(state)
            session.commit()

    def test_readstate_get_no_state(self):
        self._clear_reading_state(BID_EPUB)
        d = self.json("/api/book/%d/readstate" % BID_EPUB)
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["read_state"], 0)
        self.assertFalse(d["favorite"])
        self.assertFalse(d["wants"])

    def test_readstate_post_set_reading(self):
        self._clear_reading_state(BID_EPUB)
        try:
            body = json.dumps({"read_state": 1})
            d = self.json("/api/book/%d/readstate" % BID_EPUB, method="POST", body=body)
            self.assertEqual(d["err"], "ok")

            d = self.json("/api/book/%d/readstate" % BID_EPUB)
            self.assertEqual(d["read_state"], 1)
        finally:
            self._clear_reading_state(BID_EPUB)

    def test_readstate_post_set_read_done(self):
        self._clear_reading_state(BID_EPUB)
        try:
            body = json.dumps({"read_state": 2})
            d = self.json("/api/book/%d/readstate" % BID_EPUB, method="POST", body=body)
            self.assertEqual(d["err"], "ok")
        finally:
            self._clear_reading_state(BID_EPUB)

    def test_readstate_post_invalid_state(self):
        body = json.dumps({"read_state": 99})
        d = self.json("/api/book/%d/readstate" % BID_EPUB, method="POST", body=body)
        self.assertEqual(d["err"], "params.invalid")

    def test_readstate_post_nonexistent_book(self):
        body = json.dumps({"read_state": 1})
        d = self.json("/api/book/99999/readstate", method="POST", body=body)
        self.assertEqual(d["err"], "params.book.invalid")


class TestBookFavorite(TestWithUserLogin):
    def _clear_reading_state(self, book_id, reader_id=1):
        from webserver.models import ReadingState

        session = get_db()
        state = (
            session.query(ReadingState)
            .filter(ReadingState.book_id == book_id, ReadingState.reader_id == reader_id)
            .first()
        )
        if state:
            session.delete(state)
            session.commit()

    def test_favorite_post(self):
        self._clear_reading_state(BID_EPUB)
        try:
            body = json.dumps({"favorite": True})
            d = self.json("/api/book/%d/favorite" % BID_EPUB, method="POST", body=body)
            self.assertEqual(d["err"], "ok")
        finally:
            self._clear_reading_state(BID_EPUB)

    def test_favorite_unfavorite(self):
        self._clear_reading_state(BID_EPUB)
        try:
            body = json.dumps({"favorite": True})
            self.json("/api/book/%d/favorite" % BID_EPUB, method="POST", body=body)
            body = json.dumps({"favorite": False})
            d = self.json("/api/book/%d/favorite" % BID_EPUB, method="POST", body=body)
            self.assertEqual(d["err"], "ok")
        finally:
            self._clear_reading_state(BID_EPUB)

    def test_favorites_list(self):
        d = self.json("/api/favorites")
        self.assertEqual(d["err"], "ok")
        self.assertIn("books", d)
        self.assertIn("total", d)

    def test_favorite_nonexistent_book(self):
        body = json.dumps({"favorite": True})
        d = self.json("/api/book/99999/favorite", method="POST", body=body)
        self.assertEqual(d["err"], "params.book.invalid")


class TestBookShelf(TestWithUserLogin):
    def _clear_reading_state(self, book_id, reader_id=1):
        from webserver.models import ReadingState

        session = get_db()
        state = (
            session.query(ReadingState)
            .filter(ReadingState.book_id == book_id, ReadingState.reader_id == reader_id)
            .first()
        )
        if state:
            session.delete(state)
            session.commit()

    def test_shelf_post(self):
        self._clear_reading_state(BID_EPUB)
        try:
            body = json.dumps({"shelf": True})
            d = self.json("/api/book/%d/shelf" % BID_EPUB, method="POST", body=body)
            self.assertEqual(d["err"], "ok")
        finally:
            self._clear_reading_state(BID_EPUB)

    def test_shelf_list(self):
        d = self.json("/api/shelf")
        self.assertEqual(d["err"], "ok")
        self.assertIn("books", d)
        self.assertIn("total", d)

    def test_shelf_post_and_list(self):
        self._clear_reading_state(BID_EPUB)
        try:
            body = json.dumps({"shelf": True})
            d = self.json("/api/book/%d/shelf" % BID_EPUB, method="POST", body=body)
            self.assertEqual(d["err"], "ok")
            self.assertEqual(d["msg"], "加入书架成功")

            d = self.json("/api/shelf")
            self.assertEqual(d["err"], "ok")
            self.assertEqual(d["title"], "我的书架")
            self.assertIn("books", d)
            self.assertIn("total", d)
            self.assertTrue(any(book["id"] == BID_EPUB for book in d["books"]))

            body = json.dumps({"shelf": False})
            d = self.json("/api/book/%d/shelf" % BID_EPUB, method="POST", body=body)
            self.assertEqual(d["err"], "ok")
            self.assertEqual(d["msg"], "移除书架成功")
        finally:
            self._clear_reading_state(BID_EPUB)

    def test_shelf_nonexistent_book(self):
        body = json.dumps({"shelf": True})
        d = self.json("/api/book/99999/shelf", method="POST", body=body)
        self.assertEqual(d["err"], "params.book.invalid")


class TestBookReadingProgress(TestWithUserLogin):
    def _clear_reading_state(self, book_id, reader_id=1):
        from webserver.models import ReadingState

        session = get_db()
        state = (
            session.query(ReadingState)
            .filter(ReadingState.book_id == book_id, ReadingState.reader_id == reader_id)
            .first()
        )
        if state:
            session.delete(state)
            session.commit()

    def test_progress_get_no_state(self):
        self._clear_reading_state(BID_EPUB)
        d = self.json("/api/book/%d/progress" % BID_EPUB)
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["progress"], {})
        self.assertIsNone(d["update_time"])

    def test_progress_post_and_get(self):
        self._clear_reading_state(BID_EPUB)
        try:
            progress = {"cfi": "epubcfi(/6/4!/4/2/2)", "percentage": 12.5, "device": "iPhone"}
            body = json.dumps({"progress": progress})
            d = self.json("/api/book/%d/progress" % BID_EPUB, method="POST", body=body)
            self.assertEqual(d["err"], "ok")
            self.assertEqual(d["progress"], progress)

            d = self.json("/api/book/%d/progress" % BID_EPUB)
            self.assertEqual(d["err"], "ok")
            self.assertEqual(d["progress"], progress)
            self.assertIsNotNone(d["update_time"])
        finally:
            self._clear_reading_state(BID_EPUB)

    def test_progress_post_overwrites_previous(self):
        self._clear_reading_state(BID_EPUB)
        try:
            body = json.dumps({"progress": {"percentage": 10}})
            self.json("/api/book/%d/progress" % BID_EPUB, method="POST", body=body)

            body = json.dumps({"progress": {"percentage": 50}})
            d = self.json("/api/book/%d/progress" % BID_EPUB, method="POST", body=body)
            self.assertEqual(d["err"], "ok")

            d = self.json("/api/book/%d/progress" % BID_EPUB)
            self.assertEqual(d["progress"]["percentage"], 50)
        finally:
            self._clear_reading_state(BID_EPUB)

    def test_progress_post_invalid_payload(self):
        body = json.dumps({"progress": "not-a-dict"})
        d = self.json("/api/book/%d/progress" % BID_EPUB, method="POST", body=body)
        self.assertEqual(d["err"], "params.invalid")

    def test_progress_post_too_large(self):
        body = json.dumps({"progress": {"blob": "x" * 9000}})
        d = self.json("/api/book/%d/progress" % BID_EPUB, method="POST", body=body)
        self.assertEqual(d["err"], "params.invalid")

    def test_progress_post_nonexistent_book(self):
        body = json.dumps({"progress": {"percentage": 1}})
        d = self.json("/api/book/99999/progress", method="POST", body=body)
        self.assertEqual(d["err"], "params.book.invalid")

    def test_progress_get_nonexistent_book(self):
        d = self.json("/api/book/99999/progress")
        self.assertEqual(d["err"], "params.book.invalid")
        self.assertNotIn("progress", d)

    def test_progress_rejects_user_without_read_permission(self):
        from tests.test_main import mock_permission
        from webserver.models import ReadingState

        self._clear_reading_state(BID_EPUB)
        body = json.dumps({"progress": {"percentage": 42}})
        try:
            with mock_permission() as user:
                user.set_permission("R")
                d = self.json("/api/book/%d/progress" % BID_EPUB)
                self.assertEqual(d["err"], "user.no_permission")
                self.assertNotIn("progress", d)
                d = self.json("/api/book/%d/progress" % BID_EPUB, method="POST", body=body)
                self.assertEqual(d["err"], "user.no_permission")
            session = get_db()
            state = (
                session.query(ReadingState)
                .filter(ReadingState.book_id == BID_EPUB, ReadingState.reader_id == 1)
                .first()
            )
            self.assertIsNone(state)
        finally:
            self._clear_reading_state(BID_EPUB)

    def test_progress_hides_private_book_from_other_user(self):
        self._clear_reading_state(BID_EPUB, reader_id=2)
        try:
            progress = {"cfi": "epubcfi(/6/4!/4/2/2)", "percentage": 25}
            with mock.patch.object(BaseHandler, "user_id", return_value=2):
                d = self.json("/api/book/%d/progress" % BID_EPUB, method="POST", body=json.dumps({"progress": progress}))
                self.assertEqual(d["err"], "ok")

                with temporary_book_scope(BID_EPUB, "private", collector_id=1):
                    d = self.json("/api/book/%d/progress" % BID_EPUB)
                    self.assertEqual(d["err"], "params.book.invalid")
                    self.assertNotIn("progress", d)
                    d = self.json(
                        "/api/book/%d/progress" % BID_EPUB,
                        method="POST",
                        body=json.dumps({"progress": {"percentage": 99}}),
                    )
                    self.assertEqual(d["err"], "params.book.invalid")

                d = self.json("/api/book/%d/progress" % BID_EPUB)
                self.assertEqual(d["err"], "ok")
                self.assertEqual(d["progress"], progress)
        finally:
            self._clear_reading_state(BID_EPUB, reader_id=2)

    def test_conditional_progress_uses_calibre_epub(self):
        self._clear_reading_state(BID_EPUB)
        try:
            capability = self.json("/api/reading-progress/conditional")
            self.assertEqual(capability["err"], "ok", capability)
            path = f"/api/book/{BID_EPUB}/progress/conditional/EPUB"
            scope = self.json(path)
            self.assertEqual(scope["err"], "ok", scope)
            ebook = self.fetch(f"/api/book/{BID_EPUB}.epub")
            self.assertEqual(ebook.code, 200)
            self.assertEqual(scope["file_version"], "sha256:" + hashlib.sha256(ebook.body).hexdigest())
            self.assertEqual(scope["instance_id"], capability["instance_id"])
            position = {"kind": "epub_cfi", "cfi": "epubcfi(/6/4!/4/2/2)"}
            payload = {
                "instance_id": scope["instance_id"],
                "account_id": scope["account_id"],
                "file_version": scope["file_version"],
                "expected_progress_version": None,
                "write_id": str(uuid.uuid4()),
                "operation": "save",
                "position": position,
            }
            saved = self.json(path, method="POST", body=json.dumps(payload))
            self.assertEqual(saved["err"], "ok", saved)
            self.assertEqual(saved["current"]["position"], position)
            self.assertEqual(self.json(path)["current"], saved["current"])
        finally:
            self._clear_reading_state(BID_EPUB)


class TestReadingLists(TestWithUserLogin):
    def test_reading_list(self):
        d = self.json("/api/reading")
        self.assertEqual(d["err"], "ok")
        self.assertIn("books", d)

    def test_read_done_list(self):
        d = self.json("/api/read-done")
        self.assertEqual(d["err"], "ok")
        self.assertIn("books", d)

    def test_reading_stats(self):
        d = self.json("/api/reading/stats")
        self.assertEqual(d["err"], "ok")
        self.assertIn("stats", d)
        stats = d["stats"]
        self.assertIn("total_reading", stats)
        self.assertIn("total_read_done", stats)
        self.assertIn("month_reading", stats)
        self.assertIn("month_read_done", stats)


class TestBookListReadState(TestWithUserLogin):
    def _set_read_state(self, book_id, read_state, reader_id=1):
        from webserver.models import ReadingState

        session = get_db()
        state = (
            session.query(ReadingState)
            .filter(ReadingState.book_id == book_id, ReadingState.reader_id == reader_id)
            .first()
        )
        if not state:
            state = ReadingState(book_id, reader_id)
            session.add(state)
        state.set_read_state(read_state)
        session.commit()

    def _clear_reading_state(self, book_id, reader_id=1):
        from webserver.models import ReadingState

        session = get_db()
        state = (
            session.query(ReadingState)
            .filter(ReadingState.book_id == book_id, ReadingState.reader_id == reader_id)
            .first()
        )
        if state:
            session.delete(state)
            session.commit()

    def test_index_marks_read_done_book(self):
        self._set_read_state(BID_EPUB, 2)
        try:
            d = self.json("/api/index?random=1&recent=30")
            books = d["new_books"] + d["random_books"]
            book = next((b for b in books if b["id"] == BID_EPUB), None)
            self.assertIsNotNone(book)
            self.assertIn("state", book)
            self.assertEqual(book["state"]["read_state"], 2)
        finally:
            self._clear_reading_state(BID_EPUB)

    def test_scopedbooks_stream_marks_read_done_book(self):
        self._set_read_state(BID_EPUB, 2)
        try:
            with temporary_book_scope(BID_EPUB, "private", collector_id=1):
                rsp = self.fetch("/api/scopedbooks?stream=1")
                self.assertEqual(rsp.code, 200)
                lines = [json.loads(line) for line in rsp.body.decode("utf-8").splitlines()]
                self.assertEqual(lines[0]["err"], "ok")
                book = next((line for line in lines[1:] if line["id"] == BID_EPUB), None)
                self.assertIsNotNone(book)
                self.assertEqual(book["state"]["read_state"], 2)
        finally:
            self._clear_reading_state(BID_EPUB)

    def test_recent_marks_read_done_book(self):
        self._set_read_state(BID_EPUB, 2)
        try:
            d = self.json("/api/recent")
            book = next(b for b in d["books"] if b["id"] == BID_EPUB)
            self.assertIn("state", book)
            self.assertEqual(book["state"]["read_state"], 2)
        finally:
            self._clear_reading_state(BID_EPUB)

    def test_recent_defaults_to_unread(self):
        self._clear_reading_state(BID_EPUB)
        d = self.json("/api/recent")
        book = next(b for b in d["books"] if b["id"] == BID_EPUB)
        self.assertIn("state", book)
        self.assertEqual(book["state"]["read_state"], 0)


@contextlib.contextmanager
def temporary_reader_states(reader_id=1):
    """清空并恢复指定读者的阅读状态，隔离统计接口测试。"""
    from webserver.models import ReadingState

    session = get_db()
    existing = session.query(ReadingState).filter(ReadingState.reader_id == reader_id).all()
    snapshots = [{column.name: getattr(state, column.name) for column in ReadingState.__table__.columns} for state in existing]
    session.query(ReadingState).filter(ReadingState.reader_id == reader_id).delete(synchronize_session=False)
    session.commit()
    try:
        yield
    finally:
        session = get_db()
        session.query(ReadingState).filter(ReadingState.reader_id == reader_id).delete(synchronize_session=False)
        session.commit()
        for data in snapshots:
            state = ReadingState(data["book_id"], data["reader_id"])
            for key, value in data.items():
                setattr(state, key, value)
            session.add(state)
        session.commit()


class TestReadingStatsVisibility(TestWithUserLogin):
    def setUp(self):
        super().setUp()
        # 测试库默认管理员身份会跳过私有书过滤，这里固定以普通读者身份验证统计口径。
        admin_patch = mock.patch.object(BaseHandler, "is_admin", return_value=False)
        admin_patch.start()
        self.addCleanup(admin_patch.stop)

    def _clear_states(self, reader_id=1):
        from webserver.models import ReadingState

        session = get_db()
        session.query(ReadingState).filter(ReadingState.reader_id == reader_id).delete(synchronize_session=False)
        session.commit()

    def _seed_state(self, book_id, read_state, read_date=None, reader_id=1):
        from webserver.models import ReadingState

        session = get_db()
        state = ReadingState(book_id, reader_id)
        state.read_state = read_state
        state.read_date = read_date or datetime.datetime.now()
        session.add(state)
        session.commit()

    def test_stats_exclude_other_private_and_deleted_books(self):
        now = datetime.datetime.now()
        with temporary_reader_states(), temporary_book_scope(2, "private", collector_id=2), temporary_book_scope(
            4, "private", collector_id=2
        ):
            self._seed_state(1, 1, now)
            self._seed_state(2, 1, now)
            self._seed_state(99999, 1, now)
            self._seed_state(3, 2, now)
            self._seed_state(4, 2, now)
            self._seed_state(99998, 2, now)

            d = self.json("/api/reading/stats")

        self.assertEqual(d["err"], "ok")
        stats = d["stats"]
        self.assertEqual(stats["total_reading"], 1)
        self.assertEqual(stats["total_read_done"], 1)
        self.assertEqual(stats["month_reading"], 1)
        self.assertEqual(stats["month_read_done"], 1)
        self.assertEqual([book["id"] for book in d["current_reading_books"]], [1])
        self.assertEqual([book["id"] for book in d["month_read_done_books"]], [3])

    def test_stats_apply_limit_after_visibility_filter(self):
        book_ids = sorted(self._app.settings["cache"].all_book_ids())
        self.assertGreaterEqual(len(book_ids), 13)
        book_ids = book_ids[:13]
        now = datetime.datetime.now()
        hidden_book_id = book_ids[0]
        expected_ids = book_ids[1:]

        with temporary_reader_states(), temporary_book_scope(hidden_book_id, "private", collector_id=2):
            for read_state, list_key in ((1, "current_reading_books"), (2, "month_read_done_books")):
                with self.subTest(read_state=read_state):
                    self._clear_states()
                    for index, book_id in enumerate(book_ids):
                        self._seed_state(book_id, read_state, now - datetime.timedelta(minutes=index))

                    d = self.json("/api/reading/stats")

                    self.assertEqual(d["err"], "ok")
                    self.assertEqual(d["stats"]["total_reading" if read_state == 1 else "total_read_done"], len(expected_ids))
                    self.assertEqual(
                        d["stats"]["month_reading" if read_state == 1 else "month_read_done"], len(expected_ids)
                    )
                    returned_ids = [book["id"] for book in d[list_key]]
                    self.assertEqual(len(returned_ids), 12)
                    self.assertEqual(returned_ids, expected_ids)

    def test_stats_aggregate_across_small_id_chunks(self):
        book_ids = sorted(self._app.settings["cache"].all_book_ids())[:5]
        now = datetime.datetime.now()
        with temporary_reader_states():
            self._clear_states()
            for index, book_id in enumerate(book_ids):
                self._seed_state(book_id, 1 if index < 3 else 2, now - datetime.timedelta(minutes=index))
            with mock.patch("webserver.handlers.book.BookReadingStats.READING_STATS_ID_CHUNK_SIZE", 1):
                d = self.json("/api/reading/stats")
            self.assertEqual(d["err"], "ok")
            self.assertEqual(d["stats"]["total_reading"], 3)
            self.assertEqual(d["stats"]["total_read_done"], 2)
            self.assertEqual(d["stats"]["month_reading"], 3)
            self.assertEqual(d["stats"]["month_read_done"], 2)
            self.assertEqual([book["id"] for book in d["current_reading_books"]], book_ids[:3])
            self.assertEqual([book["id"] for book in d["month_read_done_books"]], book_ids[3:5])


class TestBookDetailWithReadingState(TestWithUserLogin):
    def test_book_detail_no_state(self):
        from webserver.models import ReadingState

        session = get_db()
        state = session.query(ReadingState).filter(ReadingState.book_id == BID_EPUB, ReadingState.reader_id == 1).first()
        if state:
            session.delete(state)
            session.commit()
        d = self.json("/api/book/%d" % BID_EPUB)
        self.assertEqual(d["err"], "ok")
        self.assertNotIn("state", d["book"])

    def test_book_detail_with_state(self):
        from webserver.models import ReadingState

        session = get_db()
        state = ReadingState(BID_EPUB, 1)
        state.set_favorite(True)
        session.add(state)
        session.commit()
        try:
            d = self.json("/api/book/%d" % BID_EPUB)
            self.assertEqual(d["err"], "ok")
            self.assertIn("state", d["book"])
            self.assertEqual(d["book"]["state"]["favorite"], 1)
        finally:
            session.delete(state)
            session.commit()


class TestBookUpNext(TestWithUserLogin):
    def setUp(self):
        super().setUp()
        admin_patch = mock.patch.object(BaseHandler, "is_admin", return_value=False)
        admin_patch.start()
        self.addCleanup(admin_patch.stop)
        self.book_ids = sorted(self._app.settings["cache"].all_book_ids())
        self.assertGreaterEqual(len(self.book_ids), 7)

    def _seed_shelf(self, book_id, reader_id=1, read_state=0, wants_date=None, up_next_order=None):
        from webserver.models import ReadingState

        session = get_db()
        state = (
            session.query(ReadingState)
            .filter(ReadingState.book_id == book_id, ReadingState.reader_id == reader_id)
            .first()
        )
        if not state:
            state = ReadingState(book_id, reader_id)
            session.add(state)
        state.set_wants(True)
        state.read_state = read_state
        if wants_date is not None:
            state.wants_date = wants_date
        state.up_next_order = up_next_order
        session.commit()

    def _put_up_next(self, book_ids):
        return self.json("/api/shelf/up-next", method="PUT", body=json.dumps({"book_ids": book_ids}))

    def test_empty_queue_default_limit_and_recent_candidates(self):
        with temporary_reader_states():
            d = self.json("/api/shelf/up-next")
            self.assertEqual(d["err"], "ok")
            self.assertEqual(d["title"], "接下来读")
            self.assertEqual(d["limit"], 5)
            self.assertEqual(d["total"], 0)
            self.assertEqual(d["books"], [])

            base = datetime.datetime(2026, 1, 1)
            for index, book_id in enumerate(self.book_ids[:6]):
                self._seed_shelf(book_id, wants_date=base + datetime.timedelta(minutes=index))

            d = self.json("/api/shelf/up-next")
            self.assertEqual(d["books"], [])
            expected = list(reversed(self.book_ids[:6]))[:5]
            self.assertEqual([book["id"] for book in d["candidates"]], expected)

    def test_put_persists_order_and_supports_reorder_and_remove(self):
        ids = self.book_ids[:3]
        with temporary_reader_states():
            for index, book_id in enumerate(ids):
                self._seed_shelf(book_id, wants_date=datetime.datetime(2026, 1, 1, 0, index))

            d = self._put_up_next([ids[2], ids[0]])
            self.assertEqual(d["err"], "ok")
            self.assertEqual(d["total"], 2)
            self.assertEqual([book["id"] for book in d["books"]], [ids[2], ids[0]])
            self.assertEqual([book["id"] for book in d["candidates"]], [ids[1]])

            d = self.json("/api/shelf/up-next")
            self.assertEqual([book["id"] for book in d["books"]], [ids[2], ids[0]])

            d = self._put_up_next([ids[0], ids[2]])
            self.assertEqual(d["err"], "ok")
            self.assertEqual([book["id"] for book in d["books"]], [ids[0], ids[2]])

            d = self._put_up_next([ids[2]])
            self.assertEqual(d["err"], "ok")
            self.assertEqual([book["id"] for book in d["books"]], [ids[2]])
            self.assertIn(ids[0], [book["id"] for book in d["candidates"]])

    def test_limit_is_configurable_and_rejects_overflow(self):
        ids = self.book_ids[:3]
        with temporary_reader_states(), mock.patch.dict(CONF, {"UP_NEXT_LIMIT": 2}):
            for book_id in ids:
                self._seed_shelf(book_id)

            d = self._put_up_next([ids[0], ids[1]])
            self.assertEqual(d["err"], "ok")
            self.assertEqual(d["limit"], 2)
            self.assertEqual([book["id"] for book in d["books"]], [ids[0], ids[1]])

            d = self._put_up_next(ids)
            self.assertEqual(d["err"], "params.limit_exceeded")
            self.assertEqual(d["limit"], 2)

            d = self.json("/api/shelf/up-next")
            self.assertEqual(d["limit"], 2)
            self.assertEqual([book["id"] for book in d["books"]], [ids[0], ids[1]])
            self.assertEqual(d["candidates"], [])

    def test_put_rejects_invalid_payloads_and_ineligible_books(self):
        shelf_id, done_id, off_shelf_id = self.book_ids[:3]
        with temporary_reader_states():
            self._seed_shelf(shelf_id)
            self._seed_shelf(done_id, read_state=2)
            for payload in ({}, {"book_ids": None}, {"book_ids": "x"}, {"book_ids": [True]}, {"book_ids": [shelf_id, shelf_id]}, {"book_ids": [0]}, {"book_ids": [-1]}):
                with self.subTest(payload=payload):
                    d = self.json("/api/shelf/up-next", method="PUT", body=json.dumps(payload))
                    self.assertEqual(d["err"], "params.invalid")

            for invalid_id in (done_id, off_shelf_id, 99999):
                with self.subTest(invalid_id=invalid_id):
                    d = self._put_up_next([invalid_id])
                    self.assertEqual(d["err"], "params.book.invalid")

            d = self._put_up_next([shelf_id])
            self.assertEqual(d["err"], "ok")
            self.assertEqual([book["id"] for book in d["books"]], [shelf_id])

    def test_visibility_and_reader_isolation(self):
        own_id, hidden_id = self.book_ids[:2]
        other_id = self.book_ids[2]
        with temporary_reader_states(1), temporary_reader_states(2):
            self._seed_shelf(own_id, reader_id=1, up_next_order=1)
            self._seed_shelf(hidden_id, reader_id=1, up_next_order=2)
            self._seed_shelf(other_id, reader_id=2, up_next_order=1)

            with temporary_book_scope(hidden_id, "private", collector_id=2):
                d = self.json("/api/shelf/up-next")
                self.assertEqual(d["err"], "ok")
                returned = [book["id"] for book in d["books"] + d["candidates"]]
                self.assertEqual(returned, [own_id])

                d = self._put_up_next([hidden_id])
                self.assertEqual(d["err"], "params.book.invalid")

                d = self._put_up_next([own_id])
                self.assertEqual(d["err"], "ok")
                self.assertEqual([book["id"] for book in d["books"]], [own_id])

            session = get_db()
            from webserver.models import ReadingState

            other_state = (
                session.query(ReadingState)
                .filter(ReadingState.book_id == other_id, ReadingState.reader_id == 2)
                .one()
            )
            self.assertEqual(other_state.up_next_order, 1)

    def test_removing_shelf_or_finishing_book_leaves_queue(self):
        first_id, second_id, third_id = self.book_ids[:3]
        with temporary_reader_states():
            for book_id in (first_id, second_id, third_id):
                self._seed_shelf(book_id)
            d = self._put_up_next([first_id, second_id, third_id])
            self.assertEqual(d["err"], "ok")

            d = self.json("/api/book/%d/readstate" % first_id, method="POST", body=json.dumps({"read_state": 2}))
            self.assertEqual(d["err"], "ok")
            d = self.json("/api/shelf/up-next")
            self.assertEqual([book["id"] for book in d["books"]], [second_id, third_id])

            d = self.json("/api/book/%d/shelf" % second_id, method="POST", body=json.dumps({"shelf": False}))
            self.assertEqual(d["err"], "ok")
            d = self.json("/api/shelf/up-next")
            self.assertEqual([book["id"] for book in d["books"]], [third_id])
            self.assertEqual(d["candidates"], [])


class TestBookUpNextRequiresLogin(TestApp):
    def test_requires_login(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=None), mock.patch.object(
            BaseHandler, "is_admin", return_value=False
        ):
            d = self.json("/api/shelf/up-next")
            self.assertEqual(d["err"], "user.need_login")
            d = self.json("/api/shelf/up-next", method="PUT", body=json.dumps({"book_ids": []}))
            self.assertEqual(d["err"], "user.need_login")
