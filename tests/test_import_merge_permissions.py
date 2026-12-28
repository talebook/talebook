#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""上传与在线保存的同名合并必须限制在当前用户可编辑的书籍范围内。"""

import contextlib
import io
import tempfile
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests.test_main import BID_EPUB, TestWithUserLogin, get_db, temporary_book_scope
from tests.test_main import setUpModule as init
from webserver import loader
from webserver.handlers.base import BaseHandler
from webserver.models import OnlineBookMeta
from webserver.plugins.runtime.domains import BookFile, SourceBookDetail
from webserver.services.booksource import save_service


def setUpModule():
    init()


def minimal_epub_bytes():
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        archive.writestr(
            "META-INF/container.xml",
            '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/book.opf" media-type="application/oebps-package+xml"/>'
            "</rootfiles></container>",
        )
        archive.writestr(
            "OEBPS/book.opf",
            '<package xmlns="http://www.idpf.org/2007/opf" version="2.0">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"/>'
            '<manifest><item id="page" href="page.xhtml" media-type="application/xhtml+xml"/></manifest>'
            '<spine><itemref idref="page"/></spine></package>',
        )
        archive.writestr("OEBPS/page.xhtml", '<html xmlns="http://www.w3.org/1999/xhtml"><body>正文</body></html>')
    return output.getvalue()


@contextlib.contextmanager
def upload_environment(tmpdir):
    with (
        mock.patch.dict(loader.get_settings(), {"upload_path": tmpdir}),
        mock.patch("webserver.handlers.book.BookUploadBase._save_media_type"),
        mock.patch("webserver.handlers.book.BookUploadBase.run_auto_transforms"),
        mock.patch("webserver.handlers.base.BaseHandler.user_history"),
        mock.patch("webserver.handlers.base.BaseHandler.add_msg"),
        mock.patch("webserver.models.Item.save"),
        mock.patch("webserver.services.autofill.AutoFillService.auto_fill"),
    ):
        yield


def metadata(title, authors):
    from calibre.ebooks.metadata.book.base import Metadata

    return Metadata(title, authors)


class TestUploadMergePermissions(TestWithUserLogin):
    def _upload(self, filename, data):
        with mock.patch("webserver.handlers.book.BookUpload.get_upload_file", return_value=(filename, data)):
            return self.json("/api/book/upload", method="POST", body="")

    def test_other_user_cannot_merge_into_private_or_public_book(self):
        legacy = self.get_app().settings["legacy"]
        for scope in ("private", "public"):
            with self.subTest(scope=scope), tempfile.TemporaryDirectory() as tmpdir, upload_environment(tmpdir):
                with (
                    temporary_book_scope(BID_EPUB, scope, collector_id=2),
                    mock.patch.object(BaseHandler, "user_id", return_value=3),
                    mock.patch(
                        "calibre.ebooks.metadata.meta.get_metadata",
                        return_value=metadata("百年孤独", ["加西亚·马尔克斯"]),
                    ),
                    mock.patch.object(legacy, "import_book", return_value=9999) as create,
                    mock.patch.object(legacy, "add_format") as add,
                    mock.patch.object(legacy, "set_metadata") as set_metadata,
                ):
                    result = self._upload("百年孤独.epub", minimal_epub_bytes())

                self.assertEqual(result["err"], "ok")
                self.assertEqual(result["book_id"], 9999)
                self.assertNotEqual(result["book_id"], BID_EPUB)
                create.assert_called_once()
                add.assert_not_called()
                set_metadata.assert_not_called()

    def test_other_user_cannot_merge_txt_into_private_book(self):
        legacy = self.get_app().settings["legacy"]
        candidate = [{"id": BID_EPUB, "authors": ["佚名"], "available_formats": "EPUB"}]
        with tempfile.TemporaryDirectory() as tmpdir, upload_environment(tmpdir):
            with (
                temporary_book_scope(BID_EPUB, "private", collector_id=2),
                mock.patch.object(BaseHandler, "user_id", return_value=3),
                mock.patch.object(legacy, "books_with_same_title", return_value={BID_EPUB}),
                mock.patch.object(legacy, "get_data_as_dict", return_value=candidate),
                mock.patch.object(legacy, "import_book", return_value=9999) as create,
                mock.patch.object(legacy, "add_format") as add,
            ):
                result = self._upload("重名私有书.txt", b"same title and author")

        self.assertEqual(result["err"], "ok")
        self.assertEqual(result["book_id"], 9999)
        create.assert_called_once()
        add.assert_not_called()

    def test_owner_can_still_merge_format_into_own_book(self):
        legacy = self.get_app().settings["legacy"]
        with tempfile.TemporaryDirectory() as tmpdir, upload_environment(tmpdir):
            with (
                temporary_book_scope(BID_EPUB, "private", collector_id=2),
                mock.patch.object(BaseHandler, "user_id", return_value=2),
                mock.patch(
                    "calibre.ebooks.metadata.meta.get_metadata",
                    return_value=metadata("百年孤独", ["加西亚·马尔克斯"]),
                ),
                mock.patch.object(legacy, "import_book", return_value=9999) as create,
                mock.patch.object(legacy, "add_format") as add,
            ):
                result = self._upload("百年孤独.azw3", b"azw3 content")

        self.assertEqual(result["err"], "ok")
        self.assertEqual(result["book_id"], BID_EPUB)
        create.assert_not_called()
        add.assert_called_once()
        self.assertEqual(add.call_args.args[0], BID_EPUB)
        self.assertEqual(add.call_args.args[1], "AZW3")


def _service(candidates, import_id=8888):
    service = object.__new__(save_service.SaveOnlineBookService)
    service.db = mock.Mock()
    service.db.books_with_same_title.return_value = [BID_EPUB]
    service.db.get_data_as_dict.return_value = candidates
    service.db.import_book.return_value = import_id
    service._local = SimpleNamespace(session=get_db())
    return service


def _detail():
    return SourceBookDetail(external_id="book-1", title="西游记", authors=("吴承恩",), cover_url="http://example/cover.jpg")


class TestOnlineSaveMergePermissions(TestWithUserLogin):
    def test_import_file_does_not_merge_other_users_book(self):
        service = _service([{"id": BID_EPUB, "authors": ["吴承恩"], "available_formats": "EPUB"}])
        detail = _detail()
        book_file = BookFile(filename="book.epub", content=b"epub content", format="epub")
        with tempfile.TemporaryDirectory() as tmpdir, mock.patch.dict(save_service.CONF, {"upload_path": tmpdir}):
            with temporary_book_scope(BID_EPUB, "private", collector_id=2):
                book_id = service._import_file(detail, book_file, user_id=3)

        self.assertEqual(book_id, 8888)
        service.db.add_format.assert_not_called()
        service.db.import_book.assert_called_once()
        metadata_arg, paths = service.db.import_book.call_args.args
        self.assertEqual(metadata_arg.title, "西游记")
        self.assertEqual(metadata_arg.authors, ["吴承恩"])
        self.assertEqual(len(paths), 1)

    def test_import_file_still_merges_own_book(self):
        service = _service([{"id": BID_EPUB, "authors": ["吴承恩"], "available_formats": "TXT"}])
        detail = _detail()
        book_file = BookFile(filename="book.epub", content=b"epub content", format="epub")
        with tempfile.TemporaryDirectory() as tmpdir, mock.patch.dict(save_service.CONF, {"upload_path": tmpdir}):
            with temporary_book_scope(BID_EPUB, "private", collector_id=2):
                book_id = service._import_file(detail, book_file, user_id=2)

        self.assertEqual(book_id, BID_EPUB)
        service.db.import_book.assert_not_called()
        service.db.add_format.assert_called_once()
        args = service.db.add_format.call_args.args
        self.assertEqual(args[0], BID_EPUB)
        self.assertEqual(args[1], "EPUB")
        self.assertTrue(args[3])

    def test_import_file_admin_owner_mode_merges_other_users_book(self):
        service = _service([{"id": BID_EPUB, "authors": ["吴承恩"], "available_formats": "TXT"}])
        detail = _detail()
        book_file = BookFile(filename="book.epub", content=b"epub content", format="epub")
        with tempfile.TemporaryDirectory() as tmpdir, mock.patch.dict(save_service.CONF, {"upload_path": tmpdir}):
            with temporary_book_scope(BID_EPUB, "private", collector_id=2):
                book_id = service._import_file(detail, book_file, user_id=3, is_admin=True)

        self.assertEqual(book_id, BID_EPUB)
        service.db.import_book.assert_not_called()
        service.db.add_format.assert_called_once()
        args = service.db.add_format.call_args.args
        self.assertEqual(args[0], BID_EPUB)
        self.assertEqual(args[1], "EPUB")
        self.assertTrue(args[3])

    def test_import_txt_does_not_merge_other_users_book(self):
        service = _service([{"id": BID_EPUB, "authors": ["吴承恩"], "available_formats": "EPUB"}])
        detail = _detail()
        with tempfile.TemporaryDirectory() as tmpdir:
            txt_path = str(Path(tmpdir) / "book.txt")
            with temporary_book_scope(BID_EPUB, "private", collector_id=2):
                book_id = service._import_txt(detail, txt_path, user_id=3)

        self.assertEqual(book_id, 8888)
        service.db.add_format.assert_not_called()
        service.db.import_book.assert_called_once()
        self.assertEqual(service.db.import_book.call_args.args[1], [txt_path])

    def test_import_txt_still_merges_own_book(self):
        service = _service([{"id": BID_EPUB, "authors": ["吴承恩"], "available_formats": "EPUB"}])
        detail = _detail()
        with tempfile.TemporaryDirectory() as tmpdir:
            txt_path = str(Path(tmpdir) / "book.txt")
            with temporary_book_scope(BID_EPUB, "private", collector_id=2):
                book_id = service._import_txt(detail, txt_path, user_id=2)

        self.assertEqual(book_id, BID_EPUB)
        service.db.import_book.assert_not_called()
        service.db.add_format.assert_called_once_with(BID_EPUB, "TXT", txt_path, True)

    def test_import_txt_admin_owner_mode_merges_other_users_book(self):
        service = _service([{"id": BID_EPUB, "authors": ["吴承恩"], "available_formats": "EPUB"}])
        detail = _detail()
        with tempfile.TemporaryDirectory() as tmpdir:
            txt_path = str(Path(tmpdir) / "book.txt")
            with temporary_book_scope(BID_EPUB, "private", collector_id=2):
                book_id = service._import_txt(detail, txt_path, user_id=3, is_admin=True)

        self.assertEqual(book_id, BID_EPUB)
        service.db.import_book.assert_not_called()
        service.db.add_format.assert_called_once_with(BID_EPUB, "TXT", txt_path, True)

    def test_save_meta_skips_existing_book_without_permission(self):
        service = _service([])
        source = SimpleNamespace(connection=SimpleNamespace(config={}), plugin_key="test.source")
        detail = _detail()
        session = get_db()
        before = session.query(OnlineBookMeta).filter(OnlineBookMeta.book_id == BID_EPUB).first()
        before_state = (before.source_url, before.last_chapter, before.serialize_status) if before else None
        with (
            temporary_book_scope(BID_EPUB, "private", collector_id=2),
            mock.patch.object(save_service, "_attach_cover") as attach,
        ):
            result = service._save_meta(BID_EPUB, 3, detail, [], source)

        self.assertIs(result, False)
        attach.assert_not_called()
        service.db.get_metadata.assert_not_called()
        service.db.set_cover.assert_not_called()
        session = get_db()
        after = session.query(OnlineBookMeta).filter(OnlineBookMeta.book_id == BID_EPUB).first()
        after_state = (after.source_url, after.last_chapter, after.serialize_status) if after else None
        self.assertEqual(after_state, before_state)

    def test_save_meta_allows_admin_owner_mode_for_existing_book(self):
        book_id = 777778
        service = _service([])
        service.db.get_metadata.return_value = mock.MagicMock(cover_data=None)
        source = SimpleNamespace(connection=SimpleNamespace(config={}), plugin_key="test.source")
        detail = _detail()
        try:
            with (
                temporary_book_scope(book_id, "private", collector_id=2),
                mock.patch.object(save_service, "_attach_cover") as attach,
            ):
                result = service._save_meta(book_id, 3, detail, [], source, is_admin=True)
                self.assertIs(result, True)
                attach.assert_called_once()
                service.db.get_metadata.assert_called_once_with(book_id, index_is_id=True)
                session = get_db()
                meta = session.query(OnlineBookMeta).filter(OnlineBookMeta.book_id == book_id).first()
                self.assertIsNotNone(meta)
        finally:
            session = get_db()
            session.query(OnlineBookMeta).filter(OnlineBookMeta.book_id == book_id).delete()
            session.commit()

    def test_save_meta_allows_owner_of_existing_book(self):
        book_id = 777777
        service = _service([])
        service.db.get_metadata.return_value = mock.MagicMock(cover_data=None)
        source = SimpleNamespace(connection=SimpleNamespace(config={}), plugin_key="test.source")
        detail = _detail()
        try:
            with (
                temporary_book_scope(book_id, "private", collector_id=2),
                mock.patch.object(save_service, "_attach_cover") as attach,
            ):
                result = service._save_meta(book_id, 2, detail, [], source)
                self.assertIs(result, True)
                attach.assert_called_once()
                service.db.get_metadata.assert_called_once_with(book_id, index_is_id=True)
                session = get_db()
                meta = session.query(OnlineBookMeta).filter(OnlineBookMeta.book_id == book_id).first()
                self.assertIsNotNone(meta)
        finally:
            session = get_db()
            session.query(OnlineBookMeta).filter(OnlineBookMeta.book_id == book_id).delete()
            session.commit()
