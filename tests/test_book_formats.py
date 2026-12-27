#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Tests for book format management endpoints."""

import json
import os
import tempfile
from pathlib import Path
from unittest import mock

from tests.test_epub_to_cbz import write_comic_epub
from tests.test_main import (
    BID_AZW3,
    BID_EPUB,
    BID_MOBI,
    BID_PDF,
    BID_TXT,
    TestWithUserLogin,
    get_db,
    setUpModule as init,
    testdir,
)

from webserver.handlers.base import BaseHandler
from webserver.models import Item, Message, Reader
from webserver.services.background_service import BackgroundService
from webserver.services.convert import ConvertService


def setUpModule():
    init()


class TestBookDeleteFormat(TestWithUserLogin):
    """POST /api/book/:id/delete_format"""

    def test_missing_format_param(self):
        d = self.json(f"/api/book/{BID_EPUB}/delete_format", method="POST", body=json.dumps({}))
        self.assertEqual(d["err"], "params.missing")

    def test_invalid_json_body(self):
        d = self.json(f"/api/book/{BID_EPUB}/delete_format", method="POST", body="not json")
        self.assertEqual(d["err"], "params.invalid")

    def test_format_not_found(self):
        d = self.json(
            f"/api/book/{BID_EPUB}/delete_format",
            method="POST",
            body=json.dumps({"format": "pdf"}),
        )
        self.assertEqual(d["err"], "format.not_found")

    def test_cannot_delete_last_format(self):
        d = self.json(
            f"/api/book/{BID_EPUB}/delete_format",
            method="POST",
            body=json.dumps({"format": "epub"}),
        )
        self.assertEqual(d["err"], "last.format")

    def test_delete_format_success(self):
        cache = self._app.settings["legacy"].new_api
        with mock.patch.object(cache, "remove_formats", return_value=None) as mock_remove:
            mock_book = {
                "id": BID_EPUB,
                "title": "Test Book",
                "collector": {"id": 1},
                "fmt_epub": "/tmp/test.epub",
                "fmt_azw3": "/tmp/test.azw3",
                "available_formats": ["EPUB", "AZW3"],
            }
            with mock.patch.object(BaseHandler, "get_book", return_value=mock_book):
                d = self.json(
                    f"/api/book/{BID_EPUB}/delete_format",
                    method="POST",
                    body=json.dumps({"format": "azw3"}),
                )
                self.assertEqual(d["err"], "ok")
                mock_remove.assert_called_once_with({BID_EPUB: ["AZW3"]})


class TestBookSeparate(TestWithUserLogin):
    """POST /api/book/:id/separate"""

    def test_missing_format_param(self):
        d = self.json(f"/api/book/{BID_EPUB}/separate", method="POST", body=json.dumps({}))
        self.assertEqual(d["err"], "params.missing")

    def test_invalid_json_body(self):
        d = self.json(f"/api/book/{BID_EPUB}/separate", method="POST", body="not json")
        self.assertEqual(d["err"], "params.invalid")

    def test_format_not_found(self):
        d = self.json(
            f"/api/book/{BID_EPUB}/separate",
            method="POST",
            body=json.dumps({"format": "pdf"}),
        )
        self.assertEqual(d["err"], "format.not_found")

    def test_cannot_separate_last_format(self):
        d = self.json(
            f"/api/book/{BID_EPUB}/separate",
            method="POST",
            body=json.dumps({"format": "epub"}),
        )
        self.assertEqual(d["err"], "last.format")

    def test_separate_success(self):
        cache = self._app.settings["legacy"].new_api
        with mock.patch.object(cache, "remove_formats", return_value=None) as mock_remove:
            with mock.patch(
                "calibre.ebooks.metadata.meta.get_metadata"
            ) as mock_get_meta, mock.patch(
                "shutil.copy2"
            ), mock.patch(
                "os.path.exists", return_value=True
            ), mock.patch(
                "builtins.open", mock.mock_open(read_data=b"fake")
            ):
                mock_get_meta.return_value = mock.MagicMock()
                mock_get_meta.return_value.title = "Separated Book"
                mock_get_meta.return_value.authors = ["Author"]
                mock_get_meta.return_value.author_sort = "Author"

                mock_book = {
                    "id": BID_EPUB,
                    "title": "Test Book",
                    "collector": {"id": 1},
                    "fmt_epub": "/tmp/test.epub",
                    "fmt_azw3": "/tmp/test.azw3",
                    "available_formats": ["EPUB", "AZW3"],
                }
                with mock.patch.object(BaseHandler, "get_book", return_value=mock_book):
                    with mock.patch.object(
                        self._app.settings["legacy"], "import_book", return_value=999
                    ):
                        d = self.json(
                            f"/api/book/{BID_EPUB}/separate",
                            method="POST",
                            body=json.dumps({"format": "azw3"}),
                        )
                        self.assertEqual(d["err"], "ok")
                        self.assertEqual(d["original_book_id"], BID_EPUB)
                        self.assertEqual(d["new_book_id"], 999)
                        mock_remove.assert_called_once_with({BID_EPUB: ["AZW3"]})


class TestBookSaveMeta(TestWithUserLogin):
    """POST /api/book/:id/savemeta"""

    def test_save_meta_no_permission(self):
        with mock.patch.object(BaseHandler, "is_admin", return_value=False):
            with mock.patch.object(BaseHandler, "is_book_owner", return_value=False):
                d = self.json(
                    f"/api/book/{BID_EPUB}/savemeta",
                    method="POST",
                    body="",
                )
                self.assertEqual(d["err"], "user.no_permission")

    def test_save_meta_success(self):
        mock_mi = mock.MagicMock()
        mock_mi.title = "Test Title"
        mock_mi.authors = ["Test Author"]
        mock_mi.comments = "Test comments"

        mock_book = {
            "id": BID_EPUB,
            "title": "Test Book",
            "fmt_epub": os.path.join(testdir, "cases", "old.epub"),
        }
        with mock.patch.object(BaseHandler, "get_book", return_value=mock_book):
            with mock.patch.object(
                self._app.settings["legacy"], "get_metadata", return_value=mock_mi
            ):
                with mock.patch.object(
                    self._app.settings["legacy"], "cover", return_value=b"fake-cover"
                ):
                    with mock.patch(
                        "calibre.ebooks.metadata.meta.set_metadata"
                    ) as mock_set_meta:
                        with mock.patch(
                            "webserver.handlers.base.os.path.exists", return_value=True
                        ):
                            d = self.json(
                                f"/api/book/{BID_EPUB}/savemeta",
                                method="POST",
                                body="fmt=epub",
                            )
                            self.assertEqual(d["err"], "ok")
                            mock_set_meta.assert_called_once()


class TestBookConvert(TestWithUserLogin):
    """POST /api/book/:id/convert"""

    def test_convert_book_not_found(self):
        d = self.json("/api/book/99999/convert", method="POST", body="")
        self.assertEqual(d["err"], "params.book.invalid")

    def test_convert_no_permission(self):
        with mock.patch.object(BaseHandler, "is_admin", return_value=False):
            with mock.patch.object(BaseHandler, "is_book_owner", return_value=False):
                d = self.json(f"/api/book/{BID_EPUB}/convert", method="POST", body="")
                self.assertEqual(d["err"], "user.no_permission")

    def test_convert_no_supported_formats(self):
        """Book without the TXT source should be rejected."""
        mock_book = {
            "id": BID_EPUB,
            "title": "Test",
        }
        with mock.patch.object(BaseHandler, "get_book", return_value=mock_book):
            d = self.json(
                f"/api/book/{BID_EPUB}/convert",
                method="POST",
                body="source_format=txt&target_format=epub",
            )
            self.assertEqual(d["err"], "params.convert.source_missing")

    def test_convert_already_has_target_format(self):
        """Book with both TXT and EPUB should not overwrite the EPUB."""
        mock_book = {
            "id": BID_EPUB,
            "title": "Test",
            "fmt_txt": "/tmp/test.txt",
            "fmt_epub": "/tmp/test.epub",
        }
        with mock.patch.object(BaseHandler, "get_book", return_value=mock_book):
            d = self.json(
                f"/api/book/{BID_EPUB}/convert",
                method="POST",
                body="source_format=txt&target_format=epub",
            )
            self.assertEqual(d["err"], "params.convert.target_exists")

    def test_convert_rejects_unsupported_route(self):
        mock_book = {
            "id": BID_EPUB,
            "title": "Test",
            "fmt_epub": "/tmp/test.epub",
        }
        with mock.patch.object(BaseHandler, "get_book", return_value=mock_book):
            d = self.json(
                f"/api/book/{BID_EPUB}/convert",
                method="POST",
                body="source_format=epub&target_format=txt",
            )
            self.assertEqual(d["err"], "params.convert.unsupported")

    def test_convert_success(self):
        """Book with only TXT format should be convertible."""
        mock_book = {
            "id": BID_TXT,
            "title": "Test",
            "fmt_txt": "/tmp/test.txt",
        }
        with mock.patch.object(BaseHandler, "get_book", return_value=mock_book):
            with mock.patch(
                "webserver.services.convert.ConvertService.is_book_converting",
                return_value=False,
            ):
                with mock.patch(
                    "webserver.services.convert.ConvertService.convert_and_save",
                    return_value=None,
                ) as mock_convert:
                    d = self.json(
                        f"/api/book/{BID_TXT}/convert",
                        method="POST",
                        body="source_format=txt&target_format=epub",
                    )
                    self.assertEqual(d["err"], "ok")
                    mock_convert.assert_called_once_with(1, mock_book, "/tmp/test.txt", "epub")

    def test_convert_epub_to_azw3(self):
        mock_book = {
            "id": BID_EPUB,
            "title": "Test",
            "fmt_epub": "/tmp/test.epub",
        }
        with mock.patch.object(BaseHandler, "get_book", return_value=mock_book):
            with mock.patch("webserver.services.convert.ConvertService.is_book_converting", return_value=False):
                with mock.patch("webserver.services.convert.ConvertService.convert_and_save") as mock_convert:
                    d = self.json(
                        f"/api/book/{BID_EPUB}/convert",
                        method="POST",
                        body="source_format=epub&target_format=azw3",
                    )

        self.assertEqual(d["err"], "ok")
        mock_convert.assert_called_once_with(1, mock_book, "/tmp/test.epub", "azw3")

    def test_convert_epub_to_pdf(self):
        mock_book = {
            "id": BID_EPUB,
            "title": "Test",
            "fmt_epub": "/tmp/test.epub",
        }
        with mock.patch.object(BaseHandler, "get_book", return_value=mock_book):
            with mock.patch("webserver.services.convert.ConvertService.is_book_converting", return_value=False):
                with mock.patch("webserver.services.convert.ConvertService.convert_and_save") as mock_convert:
                    d = self.json(
                        f"/api/book/{BID_EPUB}/convert",
                        method="POST",
                        body="source_format=epub&target_format=pdf",
                    )

        self.assertEqual(d["err"], "ok")
        mock_convert.assert_called_once_with(1, mock_book, "/tmp/test.epub", "pdf")

    def test_convert_comic_epub_and_read_cbz_from_same_book(self):
        db = self._app.settings["legacy"]
        # Reuse the TXT fixture so the shared library's next book ID is unchanged.
        book_id = BID_TXT
        formats = set(db.new_api.formats(book_id))
        self.assertTrue({"EPUB", "CBZ"}.isdisjoint(formats))
        session = get_db()
        item = session.get(Item, book_id)
        original_media_type = item.media_type
        last_message_id = session.query(Message.id).order_by(Message.id.desc()).limit(1).scalar() or 0
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory, "ordered.epub")
            expected = write_comic_epub(source)
            original = source.read_bytes()
            try:
                self.assertTrue(db.add_format(book_id, "EPUB", str(source), index_is_id=True, replace=False))
                item.media_type = "comic"
                session.commit()
                base = f"/api/book/{book_id}"
                before = self.json(base)
                self.assertTrue(next(x["available"] for x in before["conversion_options"] if x["target_format"] == "cbz"))

                body = "source_format=epub&target_format=cbz"
                with (
                    mock.patch.object(ConvertService, "convert_comic_and_save") as queue,
                    self.assertLogs(level="ERROR") as submit_log,
                ):
                    first = self.json(f"{base}/convert", method="POST", body=body)
                    repeated = self.json(f"{base}/convert", method="POST", body=body)
                    self.assertEqual(first, repeated)
                    self.assertEqual(first["status"], "running")
                    queue.assert_called_once()
                    self.assertFalse(any("'password':" in line for line in submit_log.output))
                    task_id = first["task_id"]
                    background = BackgroundService()
                    try:
                        background.update_progress(task_id, 35)
                        self.assertEqual(self.json(f"{base}/convert?task_id={task_id}")["progress"], 35)
                        with mock.patch.object(BaseHandler, "get_book", return_value={"id": book_id + 1}):
                            other = self.json(f"/api/book/{book_id + 1}/convert?task_id={task_id}")
                            self.assertEqual(other["err"], "params.convert.task_missing")
                        with (
                            mock.patch.object(BaseHandler, "is_admin", return_value=False),
                            mock.patch.object(BaseHandler, "is_book_owner", return_value=False),
                        ):
                            self.assertEqual(self.json(f"{base}/convert?task_id={task_id}")["err"], "user.no_permission")
                            denied = self.json(f"{base}/convert", method="POST", body=body)
                            self.assertEqual(denied["err"], "user.no_permission")
                    finally:
                        background.cancel_task(task_id)

                stale_book = {
                    "id": book_id,
                    "title": before["book"]["title"],
                    "media_type": "comic",
                    "fmt_epub": str(source),
                }
                with (
                    mock.patch.object(BaseHandler, "get_book", return_value=stale_book),
                    mock.patch.dict("webserver.services.convert.CONF", {"convert_path": directory}),
                ):
                    write_comic_epub(source, second_image=b"broken")
                    failed = self.json(f"{base}/convert", method="POST", body=body)
                self.assertEqual(failed["err"], "ok")
                failed_status = self.json(f"{base}/convert?task_id={failed['task_id']}")
                self.assertEqual(failed_status["status"], "failed")
                self.assertIn("第 2 页", failed_status["error_message"])
                self.assertFalse(db.new_api.has_format(book_id, "CBZ"))
                self.assertEqual(list(Path(directory).iterdir()), [source])
                notifications = (
                    get_db().query(Message).filter_by(reader_id=1, status="danger").filter(Message.id > last_message_id)
                )
                self.assertTrue(
                    any(
                        f"[{book_id}]" in msg.data.get("message", "") and "第 2 页" in msg.data["message"]
                        for msg in notifications
                    )
                )

                with mock.patch.dict("webserver.services.convert.CONF", {"convert_path": directory}):
                    completed = self.json(f"{base}/convert", method="POST", body=body)
                self.assertEqual(completed["err"], "ok")
                self.assertEqual(completed["status"], "completed")
                self.assertEqual(completed["progress"], 100)

                detail = self.json(base)
                self.assertEqual({f["format"].upper() for f in detail["book"]["files"]}, formats | {"EPUB", "CBZ"})
                self.assertEqual(Path(db.format_abspath(book_id, "EPUB", index_is_id=True)).read_bytes(), original)
                self.assertEqual(list(Path(directory).iterdir()), [source])

                cbz = Path(db.format_abspath(book_id, "CBZ", index_is_id=True))
                converted = cbz.read_bytes()
                duplicate = self.json(f"{base}/convert", method="POST", body=body)
                self.assertEqual(duplicate["err"], "params.convert.target_exists")
                self.assertEqual(cbz.read_bytes(), converted)

                # Model a CBZ added after this request read the book.
                with (
                    mock.patch.object(BaseHandler, "get_book", return_value=stale_book),
                    mock.patch.dict("webserver.services.convert.CONF", {"convert_path": directory}),
                ):
                    write_comic_epub(source, page_content="<html><body><img src='../images/a'/></body></html>")
                    stale = self.json(f"{base}/convert", method="POST", body=body)
                    self.assertEqual(stale["err"], "params.convert.target_exists")
                self.assertEqual(cbz.read_bytes(), converted)

                manifest = self.json(f"{base}/comic/pages")
                self.assertEqual(manifest["err"], "ok")
                self.assertEqual([page["width"] for page in manifest["pages"]], [97, 62, 148, 97])
                self.assertEqual(tuple(self.fetch(page["url"]).body for page in manifest["pages"]), expected)
            finally:
                session = get_db()
                for msg in session.query(Message).filter_by(reader_id=1).filter(Message.id > last_message_id):
                    if f"[{book_id}]" in msg.data.get("message", ""):
                        session.delete(msg)
                session.get(Item, book_id).media_type = original_media_type
                session.commit()
                for fmt in ("EPUB", "CBZ"):
                    if db.new_api.has_format(book_id, fmt):
                        db.remove_format(book_id, fmt, index_is_id=True)


class TestBookToPDF(TestWithUserLogin):
    """POST /api/book/:id/topdf"""

    def test_topdf_book_not_found(self):
        d = self.json("/api/book/99999/topdf", method="POST", body="")
        self.assertEqual(d["err"], "params.book.invalid")

    def test_topdf_no_permission(self):
        with mock.patch.object(BaseHandler, "is_admin", return_value=False):
            with mock.patch.object(BaseHandler, "is_book_owner", return_value=False):
                d = self.json(f"/api/book/{BID_EPUB}/topdf", method="POST", body="")
                self.assertEqual(d["err"], "user.no_permission")

    def test_topdf_already_has_pdf(self):
        """Book with PDF format should be rejected."""
        mock_book = {
            "id": BID_PDF,
            "title": "Test",
            "fmt_pdf": "/tmp/test.pdf",
            "fmt_epub": "/tmp/test.epub",
        }
        with mock.patch.object(BaseHandler, "get_book", return_value=mock_book):
            d = self.json(f"/api/book/{BID_PDF}/topdf", method="POST", body="")
            self.assertEqual(d["err"], "params.book.invalid")

    def test_topdf_success(self):
        """Book with EPUB format should be convertible to PDF."""
        mock_book = {
            "id": BID_EPUB,
            "title": "Test",
            "fmt_epub": "/tmp/test.epub",
        }
        with mock.patch.object(BaseHandler, "get_book", return_value=mock_book):
            with mock.patch(
                "webserver.services.convert.ConvertService.is_book_converting",
                return_value=False,
            ):
                with mock.patch(
                    "webserver.services.convert.ConvertService.convert_and_save",
                    return_value=None,
                ) as mock_convert:
                    d = self.json(f"/api/book/{BID_EPUB}/topdf", method="POST", body="")
                    self.assertEqual(d["err"], "ok")
                    mock_convert.assert_called_once()


class TestAdminKindleConvert(TestWithUserLogin):
    """POST /api/admin/book/kindleconvert"""

    def test_kindleconvert_not_admin(self):
        """Regular user should not be able to start batch conversion."""
        session = get_db()
        user = session.query(Reader).filter(Reader.id == 1).first()
        original_admin = user.admin
        user.admin = False
        session.commit()
        try:
            d = self.json(
                "/api/admin/book/kindleconvert",
                method="POST",
                body=json.dumps({"idlist": [BID_AZW3, BID_MOBI]}),
            )
            self.assertEqual(d["err"], "permission.not_admin")
        finally:
            user.admin = original_admin
            session.commit()

    def test_kindleconvert_task_already_running(self):
        """Should reject if a conversion task is already running."""
        session = get_db()
        user = session.query(Reader).filter(Reader.id == 1).first()
        original_admin = user.admin
        user.admin = True
        session.commit()
        try:
            with mock.patch(
                "webserver.services.batch_convert.BatchConvertService.status",
                return_value={"is_running": True},
            ):
                d = self.json(
                    "/api/admin/book/kindleconvert",
                    method="POST",
                    body=json.dumps({"idlist": [BID_AZW3]}),
                )
                self.assertEqual(d["err"], "task.running")
        finally:
            user.admin = original_admin
            session.commit()

    def test_kindleconvert_invalid_idlist_not_a_list(self):
        """idlist must be a list."""
        session = get_db()
        user = session.query(Reader).filter(Reader.id == 1).first()
        original_admin = user.admin
        user.admin = True
        session.commit()
        try:
            with mock.patch(
                "webserver.services.batch_convert.BatchConvertService.status",
                return_value={"is_running": False},
            ):
                d = self.json(
                    "/api/admin/book/kindleconvert",
                    method="POST",
                    body=json.dumps({"idlist": "not_a_list"}),
                )
                self.assertEqual(d["err"], "params.error.idlist")
        finally:
            user.admin = original_admin
            session.commit()

    def test_kindleconvert_invalid_idlist_non_int(self):
        """idlist must contain only integers."""
        session = get_db()
        user = session.query(Reader).filter(Reader.id == 1).first()
        original_admin = user.admin
        user.admin = True
        session.commit()
        try:
            with mock.patch(
                "webserver.services.batch_convert.BatchConvertService.status",
                return_value={"is_running": False},
            ):
                d = self.json(
                    "/api/admin/book/kindleconvert",
                    method="POST",
                    body=json.dumps({"idlist": [1, "bad"]}),
                )
                self.assertEqual(d["err"], "params.error.idlist")
        finally:
            user.admin = original_admin
            session.commit()

    def test_kindleconvert_success(self):
        """Batch conversion should start successfully for admin."""
        session = get_db()
        user = session.query(Reader).filter(Reader.id == 1).first()
        original_admin = user.admin
        user.admin = True
        session.commit()
        try:
            with mock.patch(
                "webserver.services.batch_convert.BatchConvertService.status",
                return_value={"is_running": False},
            ):
                with mock.patch(
                    "webserver.services.batch_convert.BatchConvertService.convert_all",
                    return_value=None,
                ) as mock_convert:
                    d = self.json(
                        "/api/admin/book/kindleconvert",
                        method="POST",
                        body=json.dumps({"idlist": [BID_AZW3, BID_MOBI]}),
                    )
                    self.assertEqual(d["err"], "ok")
                    mock_convert.assert_called_once()
                    call_args = mock_convert.call_args[0]
                    self.assertEqual(call_args[1], [BID_AZW3, BID_MOBI])
        finally:
            user.admin = original_admin
            session.commit()
