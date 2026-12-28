#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Security regression tests for book write endpoint ownership checks."""

import contextlib
import datetime
import json
from unittest import mock

from calibre.ebooks.metadata.book.base import Metadata

from tests.test_main import (
    BID_EPUB,
    BID_TXT,
    TestWithUserLogin,
    get_db,
    mock_permission,
    temporary_book_scope,
)
from tests.test_main import setUpModule as init
from webserver.handlers.base import BaseHandler
from webserver.handlers.book import BookRefer
from webserver.models import Item


def setUpModule():
    init()


@contextlib.contextmanager
def owner_with_permission(permission):
    """Act as a non-admin book owner whose edit permission is set to `permission`."""
    with mock_permission() as user:
        user.set_permission(permission)
        with (
            mock.patch.object(BaseHandler, "is_admin", return_value=False),
            mock.patch.object(BaseHandler, "is_book_owner", return_value=True),
        ):
            yield


@contextlib.contextmanager
def temporary_book_without_item(book_id):
    """Remove an Item for one request, then restore its complete row."""
    session = get_db()
    item = session.get(Item, book_id)
    snapshot = None
    if item:
        snapshot = {column.name: getattr(item, column.name) for column in Item.__table__.columns}
        session.delete(item)
        session.commit()

    try:
        yield
    finally:
        session = get_db()
        current = session.get(Item, book_id)
        if current:
            session.delete(current)
            session.commit()
        if snapshot:
            restored = Item()
            for key, value in snapshot.items():
                setattr(restored, key, value)
            session.add(restored)
            session.commit()


class TestBookWritePermissions(TestWithUserLogin):
    """A user with write capabilities still cannot mutate another user's book."""

    def test_non_owner_cannot_edit_book(self):
        legacy = self._app.settings["legacy"]
        with temporary_book_scope(BID_EPUB, "public", collector_id=1):
            with mock.patch.object(BaseHandler, "user_id", return_value=2):
                with mock.patch.object(legacy, "set_metadata") as set_metadata:
                    d = self.json(
                        f"/api/book/{BID_EPUB}/edit",
                        method="POST",
                        body=json.dumps({"title": "unauthorized"}),
                    )

        self.assertEqual(d["err"], "permission")
        set_metadata.assert_not_called()

    def test_non_owner_cannot_delete_book(self):
        legacy = self._app.settings["legacy"]
        with temporary_book_scope(BID_EPUB, "public", collector_id=1):
            with mock.patch.object(BaseHandler, "user_id", return_value=2):
                with mock.patch.object(legacy, "delete_book") as delete_book:
                    d = self.json(f"/api/book/{BID_EPUB}/delete", method="POST", body="")

        self.assertEqual(d["err"], "permission")
        delete_book.assert_not_called()

    def test_non_owner_cannot_set_book_scope(self):
        with temporary_book_scope(BID_EPUB, "public", collector_id=1):
            with mock.patch.object(BaseHandler, "user_id", return_value=2):
                d = self.json(f"/api/book/{BID_EPUB}/setscope", method="POST", body="")

            item = get_db().get(Item, BID_EPUB)
            self.assertEqual(item.scope, "public")
            self.assertEqual(item.collector_id, 1)

        self.assertEqual(d["err"], "permission")

    def test_non_owner_cannot_delete_book_format(self):
        cache = self._app.settings["legacy"].new_api
        with temporary_book_scope(BID_EPUB, "public", collector_id=1):
            with mock.patch.object(BaseHandler, "user_id", return_value=2):
                with mock.patch.object(cache, "remove_formats") as remove_formats:
                    d = self.json(
                        f"/api/book/{BID_EPUB}/delete_format",
                        method="POST",
                        body=json.dumps({"format": "epub"}),
                    )

        self.assertEqual(d["err"], "permission")
        remove_formats.assert_not_called()

    def test_non_owner_cannot_separate_book_format(self):
        with temporary_book_scope(BID_EPUB, "public", collector_id=1):
            with mock.patch.object(BaseHandler, "user_id", return_value=2):
                with mock.patch("webserver.handlers.book.shutil.copy2") as copy_format:
                    d = self.json(
                        f"/api/book/{BID_EPUB}/separate",
                        method="POST",
                        body=json.dumps({"format": "epub"}),
                    )

        self.assertEqual(d["err"], "permission")
        copy_format.assert_not_called()

    def test_set_scope_new_item_uses_current_admin_as_collector(self):
        with temporary_book_without_item(BID_EPUB):
            with mock.patch.object(BaseHandler, "user_id", return_value=30):
                d = self.json(f"/api/book/{BID_EPUB}/setscope", method="POST", body="")

            item = get_db().get(Item, BID_EPUB)
            self.assertEqual(item.scope, "private")
            self.assertEqual(item.collector_id, 30)

        self.assertEqual(d["err"], "ok")


class TestBookEditPermissionFlag(TestWithUserLogin):
    """Owners with edit permission disabled cannot mutate metadata or add formats."""

    def test_edit_disabled_owner_cannot_update_refer_metadata(self):
        with owner_with_permission("E"):
            with mock.patch.object(BookRefer, "plugin_get_book_meta") as get_meta:
                with mock.patch("webserver.handlers.book.set_metadata_preserving_external_paths") as save_metadata:
                    d = self.json(
                        f"/api/book/{BID_EPUB}/refer",
                        method="POST",
                        body="provider_key=Test&provider_value=value",
                    )

        self.assertEqual(d["err"], "user.no_permission")
        get_meta.assert_not_called()
        save_metadata.assert_not_called()

    def test_owner_with_edit_permission_can_update_refer_metadata(self):
        candidate = Metadata("Refer Title", ["Refer Author"])
        candidate.author_sort = "Refer Author"
        candidate.tags = ["小说"]
        candidate.comments = "简介"
        candidate.pubdate = datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc)
        candidate.cover_data = ("jpeg", b"candidate-cover")
        with owner_with_permission("e"):
            with mock.patch.object(BookRefer, "plugin_get_book_meta", return_value=candidate) as get_meta:
                with mock.patch("webserver.handlers.book.set_metadata_preserving_external_paths") as save_metadata:
                    d = self.json(
                        f"/api/book/{BID_EPUB}/refer",
                        method="POST",
                        body="provider_key=Test&provider_value=value",
                    )

        self.assertEqual(d["err"], "ok")
        get_meta.assert_called_once()
        save_metadata.assert_called_once()

    def test_edit_disabled_owner_cannot_save_meta_to_book_file(self):
        with owner_with_permission("E"):
            with mock.patch.object(BaseHandler, "save_book_meta") as save_meta:
                d = self.json(f"/api/book/{BID_EPUB}/savemeta", method="POST", body="fmt=epub")

        self.assertEqual(d["err"], "user.no_permission")
        save_meta.assert_not_called()

    def test_owner_with_edit_permission_can_save_meta_to_book_file(self):
        with owner_with_permission("e"):
            with mock.patch.object(BaseHandler, "save_book_meta", return_value={"err": "ok"}) as save_meta:
                d = self.json(f"/api/book/{BID_EPUB}/savemeta", method="POST", body="fmt=epub")

        self.assertEqual(d["err"], "ok")
        save_meta.assert_called_once_with(BID_EPUB, fmt="epub")

    def test_edit_disabled_owner_cannot_convert_format(self):
        mock_book = {"id": BID_TXT, "title": "Test", "fmt_txt": "/tmp/test.txt"}
        with owner_with_permission("E"):
            with mock.patch.object(BaseHandler, "get_book", return_value=mock_book):
                with mock.patch("webserver.services.convert.ConvertService.is_book_converting", return_value=False):
                    with mock.patch("webserver.services.convert.ConvertService.convert_and_save") as convert:
                        d = self.json(
                            f"/api/book/{BID_TXT}/convert",
                            method="POST",
                            body="source_format=txt&target_format=epub",
                        )

        self.assertEqual(d["err"], "user.no_permission")
        convert.assert_not_called()

    def test_owner_with_edit_permission_can_convert_format(self):
        mock_book = {"id": BID_TXT, "title": "Test", "fmt_txt": "/tmp/test.txt"}
        with owner_with_permission("e"):
            with mock.patch.object(BaseHandler, "get_book", return_value=mock_book):
                with mock.patch("webserver.services.convert.ConvertService.is_book_converting", return_value=False):
                    with mock.patch("webserver.services.convert.ConvertService.convert_and_save") as convert:
                        d = self.json(
                            f"/api/book/{BID_TXT}/convert",
                            method="POST",
                            body="source_format=txt&target_format=epub",
                        )

        self.assertEqual(d["err"], "ok")
        convert.assert_called_once_with(1, mock_book, "/tmp/test.txt", "epub")

    def test_edit_disabled_owner_cannot_convert_to_pdf(self):
        mock_book = {"id": BID_EPUB, "title": "Test", "fmt_epub": "/tmp/test.epub"}
        with owner_with_permission("E"):
            with mock.patch.object(BaseHandler, "get_book", return_value=mock_book):
                with mock.patch("webserver.services.convert.ConvertService.is_book_converting", return_value=False):
                    with mock.patch("webserver.services.convert.ConvertService.convert_and_save") as convert:
                        d = self.json(f"/api/book/{BID_EPUB}/topdf", method="POST", body="")

        self.assertEqual(d["err"], "user.no_permission")
        convert.assert_not_called()

    def test_owner_with_edit_permission_can_convert_to_pdf(self):
        mock_book = {"id": BID_EPUB, "title": "Test", "fmt_epub": "/tmp/test.epub"}
        with owner_with_permission("e"):
            with mock.patch.object(BaseHandler, "get_book", return_value=mock_book):
                with mock.patch("webserver.services.convert.ConvertService.is_book_converting", return_value=False):
                    with mock.patch("webserver.services.convert.ConvertService.convert_and_save") as convert:
                        d = self.json(f"/api/book/{BID_EPUB}/topdf", method="POST", body="")

        self.assertEqual(d["err"], "ok")
        convert.assert_called_once_with(1, mock_book, "/tmp/test.epub", "pdf")
