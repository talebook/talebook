#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import hashlib
import json
import uuid
from unittest import mock

from tests.test_main import BID_EPUB, BaseHandler, TestWithUserLogin, get_db, temporary_book_scope
from tests.test_main import setUpModule as init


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

    def test_shelf_imported_folder_lists_calibre_book(self):
        from webserver.models import ShelfFolder, ShelfFolderBook
        from webserver.services.shelf_folders import assign_shelf_folder

        session = get_db()
        root_name = f"导入分类回归-{uuid.uuid4().hex}"
        assign_shelf_folder(session, BID_EPUB, [root_name, "文集"])
        root = session.query(ShelfFolder).filter_by(parent_id=0, name=root_name).one()
        child = session.query(ShelfFolder).filter_by(parent_id=root.id, name="文集").one()
        root_summary = {"id": root.id, "name": root.name}
        child_summary = {"id": child.id, "name": child.name}
        session.commit()

        try:
            categories = self.json("/api/shelf?folder=0")
            self.assertEqual(categories["err"], "ok", categories.get("msg"))
            self.assertIn(root_summary, categories["folders"])

            category = self.json(f"/api/shelf?folder={root_summary['id']}")
            self.assertEqual(category["err"], "ok", category.get("msg"))
            self.assertEqual(category["folders"], [child_summary])

            leaf = self.json(f"/api/shelf?folder={child_summary['id']}")
            self.assertEqual(leaf["err"], "ok", leaf.get("msg"))
            self.assertEqual(leaf["trail"], [root_summary, child_summary])
            self.assertEqual([book["id"] for book in leaf["books"]], [BID_EPUB])
        finally:
            # The HTTP requests need committed rows. Remove the link before deleting its folders.
            session.delete(session.get(ShelfFolderBook, (child_summary["id"], BID_EPUB)))
            session.flush()
            session.delete(child)
            session.delete(root)
            session.commit()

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
