#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import asyncio
import io
import json
import tempfile
import threading
import unittest
import urllib.parse
import warnings
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from PIL import Image
from tornado.testing import gen_test

from tests.test_main import BID_EPUB, TestApp, TestWithUserLogin, temporary_book_scope, testdir
from tests.test_main import setUpModule as init
from tests.test_pdf_import_cover import assert_pdf_cover, minimal_pdf


def setUpModule():
    init()


class TestDecodeFilename(unittest.TestCase):
    def setUp(self):
        from webserver.handlers.book import decode_filename
        self.decode = decode_filename

    def test_none_returns_none(self):
        self.assertIsNone(self.decode(None))

    def test_empty_string_returns_empty(self):
        self.assertEqual(self.decode(""), "")

    def test_ascii_filename_unchanged(self):
        self.assertEqual(self.decode("book.epub"), "book.epub")

    def test_chinese_already_utf8(self):
        chinese = "DeepSeek打开财富密码.pdf"
        self.assertEqual(self.decode(chinese), chinese)

    def test_chinese_misinterpreted_as_latin1(self):
        # Tornado decodes multipart filename headers as latin-1;
        # decode_filename recovers the original UTF-8 string.
        chinese = "索恩·德国史.epub"
        latin1_mangled = chinese.encode("utf-8").decode("latin-1")
        self.assertEqual(self.decode(latin1_mangled), chinese)


class TestFilenameDecodeFlow(unittest.TestCase):
    """模拟前端 encodeURIComponent → 后端 decode_filename + unquote 的完整流程"""

    def _decode(self, filename):
        import urllib.parse

        from webserver.handlers.book import decode_filename
        return urllib.parse.unquote(decode_filename(filename))

    def test_percent_encoded_chinese(self):
        # 前端 encodeURIComponent("DeepSeek打开财富密码.pdf") 的结果
        encoded = "DeepSeek%E6%89%93%E5%BC%80%E8%B4%A2%E5%AF%8C%E5%AF%86%E7%A0%81.pdf"
        self.assertEqual(self._decode(encoded), "DeepSeek打开财富密码.pdf")

    def test_percent_encoded_chinese_only(self):
        # 纯中文文件名
        encoded = "%E7%B4%A2%E6%81%A9%C2%B7%E5%BE%B7%E5%9B%BD%E5%8F%B2.epub"
        self.assertEqual(self._decode(encoded), "索恩·德国史.epub")

    def test_plain_ascii_filename(self):
        # ASCII 文件名不受影响
        self.assertEqual(self._decode("book.epub"), "book.epub")

class TestUpload(TestWithUserLogin):
    def test_upload_without_ebook_field_returns_json_error(self):
        d = self.json("/api/book/upload", method="POST", body="k=1")
        self.assertEqual(d["err"], "params.ebook")

    @mock.patch("webserver.handlers.book.BookUpload.get_upload_file")
    def test_upload_bad_filename(self, m1):
        name = "索恩·德国史"
        path = testdir + "/cases/old.epub"
        with open(path, "rb") as f:
            data = f.read()
            m1.return_value = (name, data)

            d = self.json("/api/book/upload", method="POST", body="k=1")
            self.assertEqual(d["err"], "params.filename")

    @mock.patch("webserver.handlers.book.BookUpload.get_upload_file")
    def test_upload_old_file_zh(self, m1):
        name = "索恩·德国史.epub"
        path = testdir + "/cases/old.epub"
        with open(path, "rb") as f:
            data = f.read()
            m1.return_value = (name, data)

            d = self.json("/api/book/upload", method="POST", body="k=1")
            self.assertEqual(d["err"], "samebook")

    @mock.patch("webserver.handlers.book.BookUpload.get_upload_file")
    def test_upload_old_file(self, m1):
        name = "abc.epub"
        path = testdir + "/cases/old.epub"
        with open(path, "rb") as f:
            data = f.read()
            m1.return_value = (name, data)

            d = self.json("/api/book/upload", method="POST", body="k=1")
            self.assertEqual(d["err"], "samebook")

    @mock.patch("webserver.handlers.book.BookUpload.get_upload_file")
    @mock.patch("webserver.handlers.base.BaseHandler.user_history")
    @mock.patch("webserver.handlers.base.BaseHandler.add_msg")
    @mock.patch("webserver.models.Item.save")
    @mock.patch("calibre.db.legacy.LibraryDatabase.import_book")
    def test_upload_new_file(self, m5, m4, m3, m2, m1):
        warnings.simplefilter("ignore", ResourceWarning)
        name = "new.epub"
        path = testdir + "/cases/new.epub"
        with open(path, "rb") as f:
            data = f.read()
            m1.return_value = (name, data)
            m2.return_value = True
            m3.return_value = True
            m4.return_value = True
            m5.return_value = 1008610086

            d = self.json("/api/book/upload", method="POST", body="k=1", request_timeout=30)
            self.assertEqual(d["err"], "ok")


class TestUploadFormatSecurity(TestWithUserLogin):
    """上传格式白名单和路径穿越防护的安全测试"""

    @mock.patch("webserver.handlers.book.BookUpload.get_upload_file")
    def test_upload_exe_rejected(self, m):
        """可执行文件扩展名必须被拒绝"""
        m.return_value = ("malware.exe", b"MZ\x90\x00" + b"\x00" * 100)
        d = self.json("/api/book/upload", method="POST", body="k=1")
        self.assertEqual(d["err"], "params.format")

    @mock.patch("webserver.handlers.book.BookUpload.get_upload_file")
    def test_upload_sh_rejected(self, m):
        """Shell 脚本扩展名必须被拒绝"""
        m.return_value = ("exploit.sh", b"#!/bin/bash\nrm -rf /")
        d = self.json("/api/book/upload", method="POST", body="k=1")
        self.assertEqual(d["err"], "params.format")

    @mock.patch("webserver.handlers.book.BookUpload.get_upload_file")
    def test_upload_py_rejected(self, m):
        """Python 脚本扩展名必须被拒绝"""
        m.return_value = ("auto.py", b"settings = {'autoreload': True}")
        d = self.json("/api/book/upload", method="POST", body="k=1")
        self.assertEqual(d["err"], "params.format")

    @mock.patch("webserver.handlers.book.BookUpload.get_upload_file")
    def test_upload_path_traversal_blocked(self, m):
        """路径穿越文件名在 basename 后扩展名不合法，必须被拒绝"""
        # basename("../../settings/auto.py") == "auto.py", fmt=="py" 不在白名单
        m.return_value = ("../../settings/auto.py", b"settings = {}")
        d = self.json("/api/book/upload", method="POST", body="k=1")
        self.assertEqual(d["err"], "params.format")

    @mock.patch("webserver.handlers.book.BookUpload.get_upload_file")
    def test_upload_epub_wrong_magic_rejected(self, m):
        """扩展名 .epub 但文件头不是 ZIP 魔数，必须被拒绝"""
        m.return_value = ("fake.epub", b"MZ\x90\x00" + b"\x00" * 100)
        d = self.json("/api/book/upload", method="POST", body="k=1")
        self.assertEqual(d["err"], "params.format")

    @mock.patch("webserver.handlers.book.BookUpload.get_upload_file")
    def test_upload_pdf_wrong_magic_rejected(self, m):
        """扩展名 .pdf 但文件头不是 %PDF，必须被拒绝"""
        m.return_value = ("fake.pdf", b"MZ\x90\x00" + b"\x00" * 100)
        d = self.json("/api/book/upload", method="POST", body="k=1")
        self.assertEqual(d["err"], "params.format")

    @mock.patch("webserver.handlers.book.BookUpload.get_upload_file")
    def test_upload_zip_with_non_image_content_rejected(self, m):
        body = io.BytesIO()
        with zipfile.ZipFile(body, "w") as archive:
            archive.writestr("payload.txt", "not a comic")
        m.return_value = ("documents.zip", body.getvalue())

        d = self.json("/api/book/upload", method="POST", body="k=1")

        self.assertEqual(d["err"], "params.format")
        self.assertIn("只能包含图片", d["msg"])

    @mock.patch("webserver.handlers.book.AutoFillService.auto_fill")
    @mock.patch("calibre.db.legacy.LibraryDatabase.import_book", return_value=987654)
    @mock.patch("webserver.models.Item.save", autospec=True)
    @mock.patch("webserver.handlers.base.BaseHandler.add_msg")
    @mock.patch("webserver.handlers.base.BaseHandler.user_history")
    @mock.patch("webserver.handlers.book.BookUpload.get_upload_file")
    def test_upload_image_cbz_persists_comic_classification(self, get_file, _history, _msg, item_save, _import, _fill):
        body = io.BytesIO()
        with zipfile.ZipFile(body, "w") as archive:
            archive.writestr("001.png", b"\x89PNG\r\n\x1a\n" + b"page")
        get_file.return_value = ("new-comic.cbz", body.getvalue())

        d = self.json("/api/book/upload", method="POST", body="k=1")

        self.assertEqual(d["err"], "ok")
        saved_item = item_save.call_args.args[0]
        self.assertEqual(saved_item.media_type, "comic")

    @mock.patch("webserver.handlers.book.BookUpload.get_upload_file")
    @mock.patch("webserver.handlers.base.BaseHandler.user_history")
    @mock.patch("webserver.handlers.base.BaseHandler.add_msg")
    @mock.patch("webserver.models.Item.save")
    @mock.patch("calibre.db.legacy.LibraryDatabase.import_book")
    def test_upload_valid_epub_passes_magic(self, mock_import, mock_save, mock_msg, mock_hist, m):
        """合法 EPUB 文件（ZIP 魔数）通过魔数校验"""
        mock_import.return_value = 9999
        path = testdir + "/cases/new.epub"
        with open(path, "rb") as f:
            data = f.read()
        m.return_value = ("new.epub", data)
        d = self.json("/api/book/upload", method="POST", body="k=1")
        self.assertNotEqual(d["err"], "params.format")

    @mock.patch("webserver.handlers.book.BookUpload.get_upload_file")
    @mock.patch("webserver.handlers.base.BaseHandler.user_history")
    @mock.patch("webserver.handlers.base.BaseHandler.add_msg")
    @mock.patch("webserver.models.Item.save")
    @mock.patch("calibre.db.legacy.LibraryDatabase.import_book")
    def test_upload_valid_pdf_passes_magic(self, mock_import, mock_save, mock_msg, mock_hist, m):
        """合法 PDF 文件（%PDF 魔数）通过魔数校验"""
        mock_import.return_value = 9999
        path = testdir + "/cases/title_has_0x00.pdf"
        with open(path, "rb") as f:
            data = f.read()
        m.return_value = ("test.pdf", data)
        d = self.json("/api/book/upload", method="POST", body="k=1")
        self.assertNotEqual(d["err"], "params.format")

    def test_pdf_upload_generates_cover_and_manual_refer_replaces_it(self):
        from calibre.ebooks.metadata.book.base import Metadata

        from webserver import loader
        from webserver.handlers.book import BookRefer
        from webserver.models import Item

        legacy = self.get_app().settings["legacy"]
        candidate = Metadata("Online title", ["Online author"])
        candidate.tags = ["PDF"]
        with io.BytesIO() as image:
            Image.new("RGB", (40, 60), "blue").save(image, "JPEG")
            candidate.cover_data = ("jpeg", image.getvalue())

        book_id = None
        with tempfile.TemporaryDirectory() as directory:
            try:
                with (
                    mock.patch.dict(loader.get_settings(), {"upload_path": directory, "auto_fill_meta": True}),
                    mock.patch("calibre.ebooks.metadata.meta.get_metadata", return_value=Metadata("PDF", ["Unknown"])),
                    mock.patch(
                        "webserver.handlers.book.BookUpload.get_upload_file",
                        return_value=("PDF cover test.pdf", minimal_pdf()),
                    ),
                    mock.patch(
                        "webserver.services.autofill.AutoFillService.plugin_search_best_book_info", return_value=None
                    ) as lookup,
                ):
                    result = self.json("/api/book/upload", method="POST", body="")
                    self.assertEqual(result["err"], "ok")
                    book_id = result["book_id"]
                    lookup.assert_called_once()
                assert_pdf_cover(legacy.cover(book_id, index_is_id=True))

                body = urllib.parse.urlencode({"provider_key": "Calibre", "provider_value": "online-candidate"})
                with mock.patch.object(BookRefer, "plugin_get_book_meta", return_value=candidate):
                    result = self.json(f"/api/book/{book_id}/refer", method="POST", body=body)
                self.assertEqual(result["err"], "ok")
                self.assertEqual(legacy.new_api.field_for("title", book_id), "Online title")
                with Image.open(io.BytesIO(legacy.cover(book_id, index_is_id=True))) as image:
                    red, green, blue = image.getpixel((20, 30))
                    self.assertTrue(red < 50 and green < 50 and blue > 200)
            finally:
                if book_id:
                    legacy.delete_book(book_id)
                    session = self.get_app().settings["ScopedSession"]
                    session.rollback()
                    session.query(Item).filter(Item.book_id == book_id).delete()
                    session.commit()


class TestUploadTargetBook(TestWithUserLogin):
    """书籍详情“上传新格式”携带 bid 时的目标书籍校验与追加写入测试"""

    @mock.patch("webserver.handlers.book.BookUpload.get_upload_file")
    def test_upload_with_bid_appends_format_despite_different_metadata(self, get_file):
        from calibre.ebooks.metadata.book.base import Metadata

        from webserver import loader
        from webserver.services.external_index import remove_formats_preserving_external_files

        legacy = self.get_app().settings["legacy"]
        session = self.get_app().settings["ScopedSession"]
        self.assertFalse(legacy.new_api.has_format(BID_EPUB, "PDF"))
        get_file.return_value = ("completely-different.pdf", minimal_pdf())
        before_ids = set(legacy.new_api.all_book_ids())
        original_title = legacy.new_api.field_for("title", BID_EPUB)
        original_authors = list(legacy.new_api.field_for("authors", BID_EPUB))
        try:
            with (
                tempfile.TemporaryDirectory() as upload_dir,
                mock.patch.dict(loader.get_settings(), {"upload_path": upload_dir, "auto_fill_meta": False}),
                mock.patch(
                    "webserver.handlers.book.read_pdf_upload_metadata",
                    return_value=Metadata("另一本书", ["另一位作者"]),
                ),
                mock.patch("webserver.services.autofill.AutoFillService.auto_fill"),
            ):
                result = self.json(f"/api/book/upload?bid={BID_EPUB}", method="POST", body="")

            self.assertEqual(result["err"], "ok")
            self.assertEqual(result["book_id"], BID_EPUB)
            self.assertTrue(legacy.new_api.has_format(BID_EPUB, "PDF"))
            self.assertEqual(set(legacy.new_api.all_book_ids()), before_ids)
            self.assertEqual(legacy.new_api.field_for("title", BID_EPUB), original_title)
            self.assertEqual(list(legacy.new_api.field_for("authors", BID_EPUB)), original_authors)
        finally:
            if legacy.new_api.has_format(BID_EPUB, "PDF"):
                session.rollback()
                remove_formats_preserving_external_files(legacy, session, BID_EPUB, ["PDF"])

    @mock.patch("webserver.handlers.book.BookUpload.get_upload_file")
    def test_upload_with_bid_existing_format_is_samebook(self, get_file):
        from webserver import loader

        legacy = self.get_app().settings["legacy"]
        path = testdir + "/cases/old.epub"
        with open(path, "rb") as f:
            data = f.read()
        get_file.return_value = ("different-title.epub", data)
        with (
            tempfile.TemporaryDirectory() as upload_dir,
            mock.patch.dict(loader.get_settings(), {"upload_path": upload_dir}),
            mock.patch.object(legacy, "add_format") as add_format,
            mock.patch.object(legacy, "import_book") as import_book,
            mock.patch("webserver.handlers.book.BookUploadBase._save_media_type"),
        ):
            result = self.json(f"/api/book/upload?bid={BID_EPUB}", method="POST", body="")

        self.assertEqual(result["err"], "samebook")
        self.assertEqual(result["book_id"], BID_EPUB)
        add_format.assert_not_called()
        import_book.assert_not_called()

    @mock.patch("webserver.handlers.book.BookUpload.get_upload_file")
    def test_upload_with_bid_rejects_non_owner(self, get_file):
        from webserver.handlers.base import BaseHandler

        legacy = self.get_app().settings["legacy"]
        get_file.return_value = ("other.pdf", minimal_pdf())
        with (
            temporary_book_scope(BID_EPUB, "public", collector_id=1),
            mock.patch.object(BaseHandler, "user_id", return_value=2),
            mock.patch.object(legacy, "add_format") as add_format,
            mock.patch.object(legacy, "import_book") as import_book,
        ):
            result = self.json(f"/api/book/upload?bid={BID_EPUB}", method="POST", body="")

        self.assertEqual(result["err"], "permission")
        get_file.assert_not_called()
        add_format.assert_not_called()
        import_book.assert_not_called()

    @mock.patch("webserver.handlers.book.BookUpload.get_upload_file")
    def test_upload_with_bid_requires_edit_permission(self, get_file):
        from webserver.models import Reader

        get_file.return_value = ("other.pdf", minimal_pdf())
        with (
            temporary_book_scope(BID_EPUB, "public", collector_id=1),
            mock.patch.object(Reader, "can_edit", return_value=False),
        ):
            result = self.json(f"/api/book/upload?bid={BID_EPUB}", method="POST", body="")

        self.assertEqual(result["err"], "permission")
        get_file.assert_not_called()

    @mock.patch("webserver.handlers.book.BookUpload.get_upload_file")
    def test_upload_with_invalid_bid_rejected(self, get_file):
        for bid in ("0", "-1", "abc", "999999999"):
            with self.subTest(bid=bid):
                result = self.json(f"/api/book/upload?bid={bid}", method="POST", body="")
                self.assertEqual(result["err"], "params.book.invalid")
        get_file.assert_not_called()


class TestUploadChunk(TestWithUserLogin):
    """分片上传（/api/book/upload/chunk + /api/book/upload/complete）测试"""

    def _chunk_request(self, upload_id, chunk_index, total_chunks, data):
        boundary = "----TalebookChunkBoundary"
        body = (
            "--%s\r\n"
            'Content-Disposition: form-data; name="chunk"; filename="chunk.bin"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n" % boundary
        ).encode() + data + ("\r\n--%s--\r\n" % boundary).encode()
        headers = {"Content-Type": "multipart/form-data; boundary=%s" % boundary}
        url = "/api/book/upload/chunk?upload_id=%s&chunk_index=%s&total_chunks=%s" % (
            urllib.parse.quote(str(upload_id), safe=""),
            chunk_index,
            total_chunks,
        )
        return url, {"method": "POST", "body": body, "headers": headers}

    def _upload_chunk(self, upload_id, chunk_index, total_chunks, data):
        url, options = self._chunk_request(upload_id, chunk_index, total_chunks, data)
        rsp = self.fetch(url, **options)
        self.assertEqual(rsp.code, 200)
        return json.loads(rsp.body)

    def _complete_upload(self, upload_id, filename, total_chunks):
        body = urllib.parse.urlencode({"upload_id": upload_id, "filename": filename, "total_chunks": total_chunks})
        return self.json("/api/book/upload/complete", method="POST", body=body)

    @gen_test(timeout=30)
    async def test_pdf_upload_and_chunk_completion_render_without_blocking_requests(self):
        from calibre.ebooks.metadata.book.base import Metadata

        from webserver.handlers.book import CONF
        from webserver.i18n import _
        from webserver.models import Item
        from webserver.services.import_metadata import ensure_pdf_cover

        legacy = self.get_app().settings["legacy"]
        session = self.get_app().settings["ScopedSession"]
        loop = asyncio.get_running_loop()
        with tempfile.TemporaryDirectory() as directory:
            for chunked in (False, True):
                with self.subTest(chunked=chunked):
                    title = "PDF cover attach chunked" if chunked else "PDF cover attach upload"
                    name = title + ".pdf"
                    source = Path(directory, title + ".txt")
                    source.write_text("existing book", encoding="utf-8")
                    book_id = legacy.import_book(Metadata(title, [_("佚名")]), [str(source)])
                    self.assertFalse(legacy.new_api.field_for("cover", book_id))
                    original_timestamp = legacy.new_api.field_for("timestamp", book_id)
                    # Hold the cover worker until a second request proves the I/O loop is free.
                    started = asyncio.Event()
                    release = threading.Event()

                    def delayed_cover(path, mi, started=started, release=release):
                        loop.call_soon_threadsafe(started.set)
                        if not release.wait(8):
                            raise TimeoutError("upload held the request loop")
                        ensure_pdf_cover(path, mi)

                    try:
                        with (
                            mock.patch.dict(CONF, {"upload_path": directory, "auto_fill_meta": False}),
                            mock.patch(
                                "calibre.ebooks.metadata.meta.get_metadata",
                                side_effect=lambda *args, **kwargs: Metadata("PDF", ["Unknown"]),
                            ),
                            mock.patch("webserver.services.import_metadata.ensure_pdf_cover", side_effect=delayed_cover),
                        ):
                            if chunked:
                                upload_id = "cover-review"
                                data = minimal_pdf()
                                for index, part in enumerate((data[:200], data[200:])):
                                    chunk_url, options = self._chunk_request(upload_id, index, 2, part)
                                    chunk = await self.http_client.fetch(self.get_url(chunk_url), **options)
                                    self.assertEqual(json.loads(chunk.body)["err"], "ok")
                                url = "/api/book/upload/complete"
                                body = urllib.parse.urlencode({"upload_id": upload_id, "filename": name, "total_chunks": 2})
                            else:
                                url = "/api/book/upload"
                                body = ""
                            with mock.patch(
                                "webserver.handlers.book.BookUpload.get_upload_file",
                                side_effect=[(name, minimal_pdf()), (None, None)] if not chunked else [(None, None)],
                            ):
                                response = self.http_client.fetch(self.get_url(url), method="POST", body=body)
                                try:
                                    await asyncio.wait_for(started.wait(), timeout=4)
                                    quick = await self.http_client.fetch(
                                        self.get_url("/api/book/upload"), method="POST", body="", request_timeout=4
                                    )
                                    self.assertEqual(json.loads(quick.body)["err"], "params.ebook")
                                    self.assertFalse(response.done())
                                finally:
                                    release.set()
                                    result = json.loads((await response).body)

                        self.assertEqual(result["err"], "ok")
                        self.assertEqual(result["book_id"], book_id)
                        self.assertTrue(legacy.new_api.has_format(book_id, "PDF"))
                        self.assertGreater(legacy.new_api.field_for("timestamp", book_id), original_timestamp)
                        assert_pdf_cover(legacy.cover(book_id, index_is_id=True))
                        self.assertFalse(list(Path(directory).glob("pdf-upload-*")))
                    finally:
                        legacy.delete_book(book_id)
                        session.rollback()
                        session.query(Item).filter(Item.book_id == book_id).delete()
                        session.commit()

    def test_chunk_invalid_upload_id_rejected(self):
        d = self._upload_chunk("../../evil", 0, 1, b"data")
        self.assertEqual(d["err"], "params.upload_id")

    def test_chunk_bad_index_params_rejected(self):
        d = self._upload_chunk("valid-id-1", "abc", 1, b"data")
        self.assertEqual(d["err"], "params.chunk")

    def test_chunk_index_out_of_range_rejected(self):
        d = self._upload_chunk("valid-id-2", 5, 2, b"data")
        self.assertEqual(d["err"], "params.chunk")

    def test_chunk_missing_file_rejected(self):
        headers = {"Content-Type": "multipart/form-data; boundary=empty"}
        rsp = self.fetch(
            "/api/book/upload/chunk?upload_id=valid-id-3&chunk_index=0&total_chunks=1",
            method="POST",
            body=b"--empty--\r\n",
            headers=headers,
        )
        self.assertEqual(rsp.code, 200)
        d = json.loads(rsp.body)
        self.assertEqual(d["err"], "params.chunk")

    def test_complete_missing_upload_rejected(self):
        d = self._complete_upload("no-such-upload", "book.epub", 2)
        self.assertEqual(d["err"], "params.upload_id")

    def test_complete_unsupported_format_rejected(self):
        d = self._complete_upload("some-id", "malware.exe", 1)
        self.assertEqual(d["err"], "params.format")

    def test_complete_missing_chunk_after_partial_upload(self):
        upload_id = "partialflow"
        d = self._upload_chunk(upload_id, 0, 2, b"AAAA")
        self.assertEqual(d["err"], "ok")
        d = self._complete_upload(upload_id, "partial.epub", 2)
        self.assertEqual(d["err"], "params.chunk")

    def test_complete_magic_mismatch_rejected(self):
        upload_id = "magicmismatch"
        d = self._upload_chunk(upload_id, 0, 1, b"NOT-A-REAL-PDF")
        self.assertEqual(d["err"], "ok")
        d = self._complete_upload(upload_id, "fake.pdf", 1)
        self.assertEqual(d["err"], "params.format")

    @mock.patch("webserver.handlers.base.BaseHandler.user_history")
    @mock.patch("webserver.handlers.base.BaseHandler.add_msg")
    @mock.patch("webserver.models.Item.save")
    @mock.patch("calibre.db.legacy.LibraryDatabase.import_book")
    def test_chunk_upload_full_flow(self, m_import, m_save, m_msg, m_hist):
        warnings.simplefilter("ignore", ResourceWarning)
        m_import.return_value = 1008610087
        path = testdir + "/cases/new.epub"
        with open(path, "rb") as f:
            data = f.read()
        mid = len(data) // 2
        chunks = [data[:mid], data[mid:]]
        upload_id = "flowtest1"
        for i, chunk in enumerate(chunks):
            d = self._upload_chunk(upload_id, i, len(chunks), chunk)
            self.assertEqual(d["err"], "ok")

        d = self._complete_upload(upload_id, "flow_new.epub", len(chunks))
        self.assertEqual(d["err"], "ok")

    def test_complete_total_chunks_exceeds_max_rejected(self):
        """total_chunks 超出 MAX_CHUNK_COUNT 时必须在拼接分片路径前被拒绝"""
        d = self._complete_upload("too-many-parts", "book.epub", 999999)
        self.assertEqual(d["err"], "params.chunk")

    def test_chunk_honors_configured_chunk_size(self):
        """单分片大小上限直接采用管理员配置的 UPLOAD_CHUNK_SIZE，放行该值以内的分片"""
        from webserver.handlers.book import CONF
        with mock.patch.dict(CONF, {"UPLOAD_CHUNK_SIZE": "2MB"}):
            data = b"x" * int(1.5 * 1024 * 1024)
            d = self._upload_chunk("size-honor-ok", 0, 1, data)
            self.assertEqual(d["err"], "ok")

    def test_chunk_rejects_oversized_chunk(self):
        """超出 UPLOAD_CHUNK_SIZE 的分片应被拒绝"""
        from webserver.handlers.book import CONF
        with mock.patch.dict(CONF, {"UPLOAD_CHUNK_SIZE": "2MB"}):
            data = b"x" * int(2.5 * 1024 * 1024)
            d = self._upload_chunk("size-honor-reject", 0, 1, data)
            self.assertEqual(d["err"], "params.chunk")

    def test_chunk_retry_existing_index_not_double_counted(self):
        """客户端重试已写入的分片索引时，总大小校验应减去旧分片大小，
        避免接近上限时重试被重复计入而误删整个分片目录"""
        from webserver.handlers.book import CONF

        # 限制设为单个分片大小的两倍少一点：刚好容纳一次写入，
        # 但容纳不下“旧分片 + 新分片”被重复计入的情形
        chunk_len = 1024
        max_total = int(chunk_len * 1.5)
        upload_id = "retry-index"
        with mock.patch.dict(CONF, {"MAX_UPLOAD_SIZE": "%dB" % max_total}):
            d = self._upload_chunk(upload_id, 0, 2, b"A" * chunk_len)
            self.assertEqual(d["err"], "ok")
            # 重试同一个 chunk_index（响应丢失后重发），应被减去旧分片大小后仍通过
            d = self._upload_chunk(upload_id, 0, 2, b"B" * chunk_len)
            self.assertEqual(d["err"], "ok")

    def test_chunk_retry_different_index_still_enforces_limit(self):
        """重试不同分片索引仍受总大小限制约束，不因修复逻辑而绕过校验"""
        from webserver.handlers.book import CONF

        chunk_len = 1024
        max_total = int(chunk_len * 1.5)
        upload_id = "retry-limit"
        with mock.patch.dict(CONF, {"MAX_UPLOAD_SIZE": "%dB" % max_total}):
            d = self._upload_chunk(upload_id, 0, 2, b"A" * chunk_len)
            self.assertEqual(d["err"], "ok")
            # 写入另一个不同索引的分片，新旧两份累计超过上限，应被拒绝
            d = self._upload_chunk(upload_id, 1, 2, b"B" * chunk_len)
            self.assertEqual(d["err"], "params.chunk")

    def test_max_chunk_count_accepts_string_config_without_crashing(self):
        """MAX_CHUNK_COUNT 经面板保存后可能是字符串（如 "10"），
        book.py 读取时用 int() 转换，避免 total_chunks > max_chunks 比较抛 TypeError；
        声明的总片数超过上限时，每一片都应在落盘前被拒绝（而非 500 异常）"""
        from webserver.handlers.book import CONF

        # 限制为最多 2 片（以字符串形式模拟面板保存结果）
        with mock.patch.dict(CONF, {"MAX_CHUNK_COUNT": "2"}):
            upload_id = "count-limit"
            # total_chunks=3 超过上限 2，所有分片都应在首片即被拒绝，且不抛 TypeError
            d = self._upload_chunk(upload_id, 0, 3, b"A" * 1024)
            self.assertEqual(d["err"], "params.chunk")
            d = self._upload_chunk(upload_id, 1, 3, b"B" * 1024)
            self.assertEqual(d["err"], "params.chunk")
            d = self._upload_chunk(upload_id, 2, 3, b"C" * 1024)
            self.assertEqual(d["err"], "params.chunk")

    def test_max_chunk_count_allows_within_limit(self):
        """声明的总片数未超过上限时，分片应正常接收（验证字符串配置下未误伤合法上传）"""
        from webserver.handlers.book import CONF

        with mock.patch.dict(CONF, {"MAX_CHUNK_COUNT": "5"}):
            upload_id = "count-ok"
            d = self._upload_chunk(upload_id, 0, 3, b"A" * 1024)
            self.assertEqual(d["err"], "ok")
            d = self._upload_chunk(upload_id, 1, 3, b"B" * 1024)
            self.assertEqual(d["err"], "ok")
            d = self._upload_chunk(upload_id, 2, 3, b"C" * 1024)
            self.assertEqual(d["err"], "ok")

    def test_complete_rechecks_total_size_bypassing_per_chunk_check(self):
        """并发上传绕过单次/chunk请求的总大小校验后，/complete合并前必须重新校验实际总大小"""
        from webserver.handlers.book import CONF

        upload_id = "resum-bypass"
        with mock.patch.dict(CONF, {"MAX_UPLOAD_SIZE": "1024MB"}):
            d = self._upload_chunk(upload_id, 0, 2, b"A" * 1024)
            self.assertEqual(d["err"], "ok")
            d = self._upload_chunk(upload_id, 1, 2, b"B" * 1024)
            self.assertEqual(d["err"], "ok")

        # 分片落盘时总大小限制是1024MB，此时都能通过；管理员随后把限制调小，
        # /complete 应基于磁盘上分片的实际大小重新求和校验，而不是信任之前的请求
        with mock.patch.dict(CONF, {"MAX_UPLOAD_SIZE": "1KB"}):
            d = self._complete_upload(upload_id, "resum.epub", 2)
            self.assertEqual(d["err"], "params.chunk")

    @mock.patch("webserver.handlers.base.BaseHandler.user_history")
    @mock.patch("webserver.handlers.base.BaseHandler.add_msg")
    @mock.patch("webserver.models.Item.save")
    @mock.patch("calibre.db.legacy.LibraryDatabase.import_book")
    def test_complete_preserves_chunks_on_unexpected_merge_error(self, m_import, m_save, m_msg, m_hist):
        """合并分片时出现非预期异常（如磁盘写满）时应保留分片目录，以便用户重试"""
        import os

        from webserver.handlers.book import CONF

        upload_id = "merge-io-error"
        path = testdir + "/cases/new.epub"
        with open(path, "rb") as f:
            data = f.read()
        mid = len(data) // 2
        d = self._upload_chunk(upload_id, 0, 2, data[:mid])
        self.assertEqual(d["err"], "ok")
        d = self._upload_chunk(upload_id, 1, 2, data[mid:])
        self.assertEqual(d["err"], "ok")

        chunk_dir = os.path.join(CONF["upload_path"], "chunks", "1", upload_id)
        self.assertTrue(os.path.isdir(chunk_dir))

        real_open = open

        def fake_open(file, mode="r", *args, **kwargs):
            # 仅让合并目标文件的写入失败，分片文件的读取与其它文件操作不受影响
            if "wb" in mode and "chunks" not in str(file):
                raise OSError("disk full")
            return real_open(file, mode, *args, **kwargs)

        body = urllib.parse.urlencode({"upload_id": upload_id, "filename": "merge_io.epub", "total_chunks": 2})
        with mock.patch("builtins.open", side_effect=fake_open):
            rsp = self.fetch("/api/book/upload/complete", method="POST", body=body)
        self.assertEqual(rsp.code, 200)
        d = json.loads(rsp.body)
        self.assertEqual(d["err"], "exception")
        self.assertTrue(os.path.isdir(chunk_dir))

    @mock.patch("webserver.handlers.book.read_pdf_upload_metadata")
    @mock.patch("webserver.services.autofill.AutoFillService.auto_fill")
    def test_complete_with_bid_appends_format_to_target_book(self, _auto_fill, read_metadata):
        from calibre.ebooks.metadata.book.base import Metadata

        from webserver import loader
        from webserver.services.external_index import remove_formats_preserving_external_files

        legacy = self.get_app().settings["legacy"]
        session = self.get_app().settings["ScopedSession"]
        self.assertFalse(legacy.new_api.has_format(BID_EPUB, "PDF"))
        read_metadata.return_value = Metadata("另一本书", ["另一位作者"])
        data = minimal_pdf()
        mid = len(data) // 2
        try:
            with (
                tempfile.TemporaryDirectory() as upload_dir,
                mock.patch.dict(loader.get_settings(), {"upload_path": upload_dir, "auto_fill_meta": False}),
            ):
                upload_id = "target-complete"
                for index, part in enumerate((data[:mid], data[mid:])):
                    self.assertEqual(self._upload_chunk(upload_id, index, 2, part)["err"], "ok")
                body = urllib.parse.urlencode(
                    {"upload_id": upload_id, "filename": "completely-different.pdf", "total_chunks": 2}
                )
                result = self.json(f"/api/book/upload/complete?bid={BID_EPUB}", method="POST", body=body)

            self.assertEqual(result["err"], "ok")
            self.assertEqual(result["book_id"], BID_EPUB)
            self.assertTrue(legacy.new_api.has_format(BID_EPUB, "PDF"))
        finally:
            if legacy.new_api.has_format(BID_EPUB, "PDF"):
                session.rollback()
                remove_formats_preserving_external_files(legacy, session, BID_EPUB, ["PDF"])

    def test_stale_chunk_dir_cleaned_up(self):
        """超过TTL未完成的分片目录，应在后续分片请求时被自动清理"""
        import os
        import time

        from webserver.handlers.book import CONF

        d = self._upload_chunk("stale-upload", 0, 2, b"AAAA")
        self.assertEqual(d["err"], "ok")
        stale_dir = os.path.join(CONF["upload_path"], "chunks", "1", "stale-upload")
        self.assertTrue(os.path.isdir(stale_dir))

        old_time = time.time() - 3600
        os.utime(stale_dir, (old_time, old_time))

        with mock.patch.dict(CONF, {"UPLOAD_CHUNK_TTL_SECONDS": 1}):
            d = self._upload_chunk("another-upload", 0, 1, b"BBBB")
            self.assertEqual(d["err"], "ok")

        self.assertFalse(os.path.exists(stale_dir))


class TestUploadChunkToggle(TestWithUserLogin):
    """分片上传功能开关（UPLOAD_CHUNK_ENABLED）测试"""

    def setUp(self):
        super().setUp()
        from webserver.handlers.book import CONF
        self.CONF = CONF
        self._prev_enabled = CONF.get("UPLOAD_CHUNK_ENABLED", True)

    def tearDown(self):
        self.CONF["UPLOAD_CHUNK_ENABLED"] = self._prev_enabled
        super().tearDown()

    def test_chunk_upload_rejected_when_disabled(self):
        self.CONF["UPLOAD_CHUNK_ENABLED"] = False
        headers = {"Content-Type": "multipart/form-data; boundary=empty"}
        rsp = self.fetch(
            "/api/book/upload/chunk?upload_id=toggle-id&chunk_index=0&total_chunks=1",
            method="POST",
            body=b"--empty--\r\n",
            headers=headers,
        )
        self.assertEqual(rsp.code, 200)
        d = json.loads(rsp.body)
        self.assertEqual(d["err"], "params.chunk_disabled")

    def test_complete_rejected_when_disabled(self):
        self.CONF["UPLOAD_CHUNK_ENABLED"] = False
        body = urllib.parse.urlencode({"upload_id": "toggle-id", "filename": "book.epub", "total_chunks": 1})
        rsp = self.fetch("/api/book/upload/complete", method="POST", body=body)
        self.assertEqual(rsp.code, 200)
        d = json.loads(rsp.body)
        self.assertEqual(d["err"], "params.chunk_disabled")


class TestUploadChunkGuestPermission(TestApp):
    """默认关闭访客上传时，分片上传接口也应拒绝匿名用户"""

    def test_chunk_upload_requires_login_by_default(self):
        headers = {"Content-Type": "multipart/form-data; boundary=empty"}
        rsp = self.fetch(
            "/api/book/upload/chunk?upload_id=guest-id&chunk_index=0&total_chunks=1",
            method="POST",
            body=b"--empty--\r\n",
            headers=headers,
        )
        self.assertEqual(rsp.code, 200)
        d = json.loads(rsp.body)
        self.assertEqual(d["err"], "user.need_login")

    def test_complete_requires_login_by_default(self):
        body = urllib.parse.urlencode({"upload_id": "guest-id", "filename": "book.epub", "total_chunks": 1})
        rsp = self.fetch("/api/book/upload/complete", method="POST", body=body)
        self.assertEqual(rsp.code, 200)
        d = json.loads(rsp.body)
        self.assertEqual(d["err"], "user.need_login")


class TestCoverUpload(TestWithUserLogin):
    def _upload_cover(self, filename, content_type, data, bid=1):
        part = (
            f"------TalebookTestBoundary\r\n"
            f'Content-Disposition: form-data; name="cover"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode()
        body = part + data + b"\r\n------TalebookTestBoundary--\r\n"
        headers = {"Content-Type": "multipart/form-data; boundary=----TalebookTestBoundary"}
        rsp = self.fetch(f"/api/book/{bid}/edit", method="POST", body=body, headers=headers)
        self.assertEqual(rsp.code, 200)
        return json.loads(rsp.body)

    def test_cover_non_image_bytes_rejected(self):
        """伪装成 JPEG 但实际是 ZIP 的文件必须被拒绝"""
        d = self._upload_cover("evil.jpg", "image/jpeg", b"PK\x03\x04" + b"\x00" * 100)
        self.assertEqual(d["err"], "params.cover.type")

    def test_cover_spoofed_content_type_rejected(self):
        """即使 Content-Type 声称是图片，魔数不匹配也必须被拒绝"""
        d = self._upload_cover("evil.exe", "image/png", b"MZ\x90\x00" + b"\x00" * 100)
        self.assertEqual(d["err"], "params.cover.type")

    def test_cover_exe_bytes_rejected(self):
        """Windows PE 可执行文件头（MZ）必须被拒绝"""
        d = self._upload_cover("cover.png", "image/png", b"MZ\x90\x00" + b"\x00" * 500)
        self.assertEqual(d["err"], "params.cover.type")

    def test_non_webp_riff_rejected(self):
        d = self._upload_cover("cover.webp", "image/webp", b"RIFF\x04\x00\x00\x00WAVE")
        self.assertEqual(d["err"], "params.cover.type")

    def test_damaged_webp_preserves_existing_cover(self):
        db = self.get_app().settings["legacy"]
        previous_cover = db.cover(1, index_is_id=True)
        d = self._upload_cover("cover.webp", "image/webp", b"RIFF\x04\x00\x00\x00WEBP")
        self.assertEqual(d["err"], "params.cover.invalid")
        self.assertEqual(db.cover(1, index_is_id=True), previous_cover)

    def test_real_images_are_saved_and_served(self):
        import os

        from calibre.ebooks.metadata.book.base import Metadata

        app = self.get_app()
        db = app.settings["legacy"]
        formats = [
            ("cover.jpg", "image/jpeg", "JPEG"),
            ("cover.png", "image/png", "PNG"),
            ("cover.gif", "image/gif", "GIF"),
            ("cover.webp", "image/webp", "WEBP"),
            ("cover.WEBP", "application/octet-stream", "WEBP"),
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            for filename, mime, fmt in formats:
                with self.subTest(filename=filename, mime=mime):
                    metadata = Metadata(f"Cover upload {fmt} {mime}", ["Test"])
                    metadata.timestamp = datetime(2020, 1, 1, tzinfo=timezone.utc)
                    bid = db.create_book_entry(metadata)
                    self.addCleanup(db.delete_book, bid)

                    path = Path(tmpdir) / filename
                    if fmt == "WEBP":
                        image = Image.new("RGBA", (90, 120), (255, 0, 0, 0))
                        image.paste("blue", (20, 20, 70, 100))
                    else:
                        image = Image.new("RGB", (90, 120), "blue")
                    image.save(path, fmt)

                    # Windows 上连续写入可能落在同一个文件时间刻度，显式固定旧封面的修改时间。
                    old_cover = io.BytesIO()
                    Image.new("RGB", (30, 40), "red").save(old_cover, "JPEG")
                    db.set_cover(bid, old_cover.getvalue())
                    cover_path = Path(db.library_path) / db.new_api.field_for("path", bid) / "cover.jpg"
                    old_time = metadata.timestamp.timestamp()
                    os.utime(cover_path, (old_time, old_time))
                    before = self.json(f"/api/book/{bid}")["book"]["img"]
                    d = self._upload_cover(path.name, mime, path.read_bytes(), bid)
                    self.assertEqual(d["err"], "ok")
                    book = self.json(f"/api/book/{bid}")["book"]
                    self.assertNotEqual(book["img"], before)
                    for url, size in ((book["img"], (90, 120)), (book["thumb"], (60, 80))):
                        url = urllib.parse.urlsplit(url)
                        rsp = self.fetch(urllib.parse.urlunsplit(("", "", url.path, url.query, "")))
                        self.assertEqual(rsp.code, 200)
                        self.assertEqual(rsp.headers["Content-Type"], "image/jpeg")
                        with Image.open(io.BytesIO(rsp.body)) as delivered:
                            self.assertEqual(delivered.format, "JPEG")
                            self.assertEqual(delivered.size, size)
                            red, green, blue = delivered.getpixel((size[0] // 2, size[1] // 2))
                            self.assertLess(max(red, green), 35)
                            self.assertGreater(blue, 220)
                            if fmt == "WEBP":
                                self.assertGreater(min(delivered.getpixel((2, 2))), 235)
                        if size == (90, 120):
                            self.assertEqual(rsp.body, db.cover(bid, index_is_id=True))

    def test_cover_write_failure_returns_error(self):
        with io.BytesIO() as image_file:
            Image.new("RGB", (30, 40), "blue").save(image_file, format="WEBP")
            cover = image_file.getvalue()
        with mock.patch("webserver.handlers.book.set_metadata_preserving_external_paths", side_effect=OSError):
            d = self._upload_cover("cover.webp", "image/webp", cover)
        self.assertEqual(d["err"], "params.cover.save")

    def test_cover_valid_uploads_save_cover_metadata(self):
        """JPEG/PNG/GIF 正常上传成功并把封面数据交给元数据保存"""
        uploads = [
            ("cover.jpg", "image/jpeg", b"\xff\xd8\xff\xe0" + b"\x00" * 200, "jpeg"),
            ("cover.png", "image/png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 200, "png"),
            ("cover.gif", "image/gif", b"GIF89a" + b"\x00" * 200, "gif"),
        ]
        for filename, content_type, data, expected_ext in uploads:
            with (
                self.subTest(filename=filename),
                mock.patch("webserver.handlers.book.set_metadata_preserving_external_paths") as save,
            ):
                d = self._upload_cover(filename, content_type, data)
                self.assertEqual(d["err"], "ok")
                save.assert_called_once()
                saved_mi = save.call_args.args[3]
                self.assertEqual(saved_mi.cover_data, (expected_ext, data))

    def test_cover_metadata_save_failure_returns_error(self):
        """保存元数据异常时返回失败错误码，不再假装上传成功"""
        jpeg_data = b"\xff\xd8\xff\xe0" + b"\x00" * 200
        with mock.patch(
            "webserver.handlers.book.set_metadata_preserving_external_paths",
            side_effect=OSError("disk full"),
        ):
            d = self._upload_cover("cover.jpg", "image/jpeg", jpeg_data)
        self.assertEqual(d["err"], "params.cover.save")
        self.assertNotEqual(d["err"], "ok")
        self.assertTrue(d.get("msg"))

    def test_cover_cache_invalidation_failure_returns_error(self):
        """缓存失效异常时同样返回失败响应"""
        png_data = b"\x89PNG\r\n\x1a\n" + b"\x00" * 200
        cache = self.get_app().settings["legacy"].new_api
        with (
            mock.patch("webserver.handlers.book.set_metadata_preserving_external_paths") as save,
            mock.patch.object(cache, "clear_caches", side_effect=RuntimeError("cache refresh failed")) as clear_caches,
        ):
            d = self._upload_cover("cover.png", "image/png", png_data)
        save.assert_called_once()
        clear_caches.assert_called_once_with(book_ids=[1])
        self.assertEqual(d["err"], "params.cover.save")
        self.assertNotEqual(d["err"], "ok")
        self.assertTrue(d.get("msg"))


class TestProxyImageHandlerSSRF(TestApp):
    """ProxyImageHandler SSRF 与响应加固集成测试"""

    @staticmethod
    def _response(body=b"FAKEIMG", content_type="image/jpeg", status=200, headers=None, chunks=None):
        fake_response = mock.MagicMock()
        fake_response.status_code = status
        fake_response.headers = {"Content-Type": content_type}
        if headers:
            fake_response.headers.update(headers)
        if chunks is None:
            chunks = [body] if body else []
        fake_response.iter_content.return_value = iter(chunks)
        return fake_response

    @mock.patch("requests.get")
    def test_valid_url_proxied_with_safe_options(self, mock_get):
        """合法白名单 URL 应以 allow_redirects=False、timeout=10、stream=True 调用 requests.get"""
        fake_response = self._response()
        mock_get.return_value = fake_response

        rsp = self.fetch("/get/pcover?url=http://img1.bcebos.com/test.jpg")
        self.assertEqual(rsp.code, 200)
        self.assertEqual(rsp.body, b"FAKEIMG")
        self.assertEqual(rsp.headers.get("Content-Type"), "image/jpeg")
        self.assertEqual(rsp.headers.get("Content-Length"), str(len(b"FAKEIMG")))
        self.assertEqual(rsp.headers.get("X-Content-Type-Options"), "nosniff")
        mock_get.assert_called_once()
        _, kwargs = mock_get.call_args
        self.assertFalse(kwargs.get("allow_redirects", True))
        self.assertEqual(kwargs.get("timeout"), 10)
        self.assertTrue(kwargs.get("stream"))
        fake_response.close.assert_called_once()

    @mock.patch("requests.get")
    def test_gzip_upstream_body_returned_without_encoding_headers(self, mock_get):
        """上游 gzip 响应由 requests 解压后，不得继续转发 Content-Encoding 与原始 Content-Length"""
        body = b"\x89PNG\r\n\x1a\n" + b"decompressed-image-bytes"
        fake_response = self._response(
            body=body,
            headers={
                "Content-Encoding": "gzip",
                "Content-Length": "9999",
                "Content-Type": "image/png",
            },
        )
        mock_get.return_value = fake_response

        rsp = self.fetch("/get/pcover?url=https://img1.bcebos.com/cover.png")
        self.assertEqual(rsp.code, 200)
        self.assertEqual(rsp.body, body)
        self.assertIsNone(rsp.headers.get("Content-Encoding"))
        self.assertEqual(rsp.headers.get("Content-Length"), str(len(body)))
        self.assertEqual(rsp.headers.get("Content-Type"), "image/png")

    @mock.patch("requests.get")
    def test_upstream_set_cookie_not_forwarded(self, mock_get):
        """上游 Set-Cookie 与其他非白名单响应头不得下发到客户端"""
        fake_response = self._response(
            headers={
                "Set-Cookie": "session=evil; Path=/; Domain=example.com",
                "Location": "https://evil.example/",
                "X-Upstream-Secret": "secret",
                "Cache-Control": "public, max-age=3600",
                "ETag": '"abc123"',
                "Last-Modified": "Wed, 21 Oct 2015 07:28:00 GMT",
            }
        )
        mock_get.return_value = fake_response

        rsp = self.fetch("/get/pcover?url=http://img1.bcebos.com/cover.jpg")
        self.assertEqual(rsp.code, 200)
        self.assertEqual(rsp.headers.get_list("Set-Cookie"), [])
        self.assertIsNone(rsp.headers.get("Location"))
        self.assertIsNone(rsp.headers.get("X-Upstream-Secret"))
        self.assertEqual(rsp.headers.get("Cache-Control"), "public, max-age=3600")
        self.assertEqual(rsp.headers.get("ETag"), '"abc123"')
        self.assertEqual(rsp.headers.get("Last-Modified"), "Wed, 21 Oct 2015 07:28:00 GMT")

    @mock.patch("requests.get")
    def test_html_upstream_rejected(self, mock_get):
        """上游返回 text/html 时必须以错误拒绝，不能以 200 同源下发"""
        html = b"<html><body><script>alert(1)</script></body></html>"
        fake_response = self._response(body=html, content_type="text/html; charset=UTF-8")
        mock_get.return_value = fake_response

        rsp = self.fetch("/get/pcover?url=http://img1.bcebos.com/error")
        self.assertEqual(rsp.code, 502)
        self.assertNotIn(b"<script>", rsp.body)
        self.assertNotIn(b"alert(1)", rsp.body)
        fake_response.close.assert_called_once()

    @mock.patch("requests.get")
    def test_svg_upstream_rejected(self, mock_get):
        """SVG 可携带脚本，即使声明 image/* 也必须拒绝"""
        fake_response = self._response(
            body=b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'></svg>",
            content_type="image/svg+xml",
        )
        mock_get.return_value = fake_response

        rsp = self.fetch("/get/pcover?url=http://img1.bcebos.com/cover.svg")
        self.assertEqual(rsp.code, 502)
        self.assertNotIn(b"<svg", rsp.body)

    @mock.patch("requests.get")
    def test_upstream_error_status_rejected(self, mock_get):
        """上游 404 映射为 404，其他非 2xx 映射为 502，且不透传上游响应体"""
        for upstream_status, expected_status in ((404, 404), (500, 502), (403, 502)):
            with self.subTest(upstream_status=upstream_status):
                fake_response = self._response(
                    body=b"<html>upstream error</html>",
                    content_type="text/html",
                    status=upstream_status,
                )
                mock_get.return_value = fake_response

                rsp = self.fetch("/get/pcover?url=http://img1.bcebos.com/missing.jpg")
                self.assertEqual(rsp.code, expected_status)
                self.assertNotIn(b"upstream error", rsp.body)
                fake_response.close.assert_called_once()

    @mock.patch("requests.get")
    def test_oversized_response_rejected(self, mock_get):
        """超过体积上限的响应体必须被拒绝，不下发部分图片"""
        from webserver.handlers.files import ProxyImageHandler

        fake_response = self._response(chunks=[b"12345", b"67890"])
        mock_get.return_value = fake_response

        with mock.patch.object(ProxyImageHandler, "MAX_IMAGE_BYTES", 8):
            rsp = self.fetch("/get/pcover?url=http://img1.bcebos.com/huge.jpg")

        self.assertEqual(rsp.code, 502)
        self.assertNotIn(b"12345", rsp.body)
        fake_response.close.assert_called_once()

    @mock.patch("requests.get")
    def test_upstream_timeout_returns_bad_gateway(self, mock_get):
        """上游请求异常返回 502，而不是抛 500"""
        import requests

        mock_get.side_effect = requests.exceptions.Timeout("timed out")

        rsp = self.fetch("/get/pcover?url=http://img1.bcebos.com/slow.jpg")
        self.assertEqual(rsp.code, 502)

    @mock.patch("requests.get")
    def test_common_cdn_covers_proxied(self, mock_get):
        """豆瓣与番茄封面的常见请求保持可用"""
        cases = [
            ("http://img9.doubanio.com/view/photo/s_ratio_poster/public/p1.jpg", b"DOUBAN"),
            ("https://p3-sign.byteimg.com/tos-cn-i/tomato.jpeg", b"TOMATO"),
        ]
        for url, payload in cases:
            with self.subTest(url=url):
                mock_get.return_value = self._response(body=payload)
                escaped = urllib.parse.quote(url, safe="")
                rsp = self.fetch("/get/pcover?url=" + escaped)
                self.assertEqual(rsp.code, 200)
                self.assertEqual(rsp.body, payload)
                self.assertEqual(mock_get.call_args.kwargs.get("stream"), True)

    def test_file_scheme_rejected(self):
        """file:// scheme 必须被拒绝，返回 yoho"""
        rsp = self.fetch("/get/pcover?url=file:///etc/passwd")
        self.assertEqual(rsp.code, 200)
        self.assertEqual(rsp.body, b"yoho")

    def test_ftp_scheme_rejected(self):
        """ftp:// scheme 必须被拒绝，返回 yoho"""
        rsp = self.fetch("/get/pcover?url=ftp://bcebos.com/file.jpg")
        self.assertEqual(rsp.code, 200)
        self.assertEqual(rsp.body, b"yoho")

    def test_credentials_in_url_rejected(self):
        """包含用户名的 URL（user@host 混淆攻击）必须被拒绝，返回 yoho"""
        rsp = self.fetch("/get/pcover?url=http://evil.com@img1.bcebos.com/img.jpg")
        self.assertEqual(rsp.code, 200)
        self.assertEqual(rsp.body, b"yoho")

    def test_non_standard_port_rejected(self):
        """非标准端口（不是 80/443）必须被拒绝，返回 yoho"""
        rsp = self.fetch("/get/pcover?url=http://img1.bcebos.com:8080/img.jpg")
        self.assertEqual(rsp.code, 200)
        self.assertEqual(rsp.body, b"yoho")

    def test_non_whitelist_domain_rejected(self):
        """非白名单域名必须被拒绝，返回 yoho"""
        rsp = self.fetch("/get/pcover?url=http://evil.com/img.jpg")
        self.assertEqual(rsp.code, 200)
        self.assertEqual(rsp.body, b"yoho")

    @mock.patch("requests.get")
    def test_safe_url_rebuilt_without_fragment(self, mock_get):
        """传给 requests.get 的 URL 不应包含 fragment"""
        fake_response = self._response(body=b"x")
        mock_get.return_value = fake_response

        self.fetch("/get/pcover?url=http://img1.bcebos.com/img.jpg%23evil")
        mock_get.assert_called_once()
        called_url = mock_get.call_args[0][0]
        self.assertNotIn("#", called_url)


class TestProxyImageWhitelist(unittest.TestCase):
    """ProxyImageHandler.is_whitelist 修复验证（直接测试 files.py 中的实现）"""

    PROVIDER_HOSTS = {
        "talebook.meta.baike": {"bcebos.com", "bdstatic.com"},
        "talebook.meta.douban-v2": {"doubanio.com"},
        "talebook.meta.tomato": {"byteimg.com", "fanqienovel.com"},
        "talebook.meta.qimao": {"wtzw.com"},
        "talebook.combo.weread": {"weread.qq.com"},
    }

    def setUp(self):
        from webserver.handlers.files import ProxyImageHandler
        self.handler = ProxyImageHandler.__new__(ProxyImageHandler)

    def test_exact_domain_allowed(self):
        self.assertTrue(self.handler.is_whitelist("bcebos.com"))

    def test_subdomain_allowed(self):
        self.assertTrue(self.handler.is_whitelist("img1.bcebos.com"))

    def test_deep_subdomain_allowed(self):
        self.assertTrue(self.handler.is_whitelist("a.b.doubanio.com"))

    def test_builtin_qimao_cover_cdn_allowed(self):
        self.assertTrue(self.handler.is_whitelist("cdn.wtzw.com"))

    def test_weread_cover_cdn_allowed(self):
        self.assertTrue(self.handler.is_whitelist("cdn.weread.qq.com"))

    def test_suffix_bypass_blocked(self):
        """attackerbcebos.com 以 bcebos.com 结尾，但不是合法子域名，必须被拒绝"""
        self.assertFalse(self.handler.is_whitelist("attackerbcebos.com"))

    def test_suffix_bypass_blocked_douban(self):
        self.assertFalse(self.handler.is_whitelist("evildoubanio.com"))

    def test_suffix_bypass_blocked_weread(self):
        self.assertFalse(self.handler.is_whitelist("evilweread.qq.com"))

    def test_unknown_domain_blocked(self):
        self.assertFalse(self.handler.is_whitelist("evil.com"))

    def test_empty_host_blocked(self):
        self.assertFalse(self.handler.is_whitelist(""))

    def test_each_plugin_owns_its_proxy_image_hosts(self):
        from webserver.services.plugin_runtime import REGISTRY

        for plugin_key, expected_hosts in self.PROVIDER_HOSTS.items():
            provider = REGISTRY.get(plugin_key)
            self.assertEqual(set(provider.proxy_image_hosts), expected_hosts, plugin_key)

    def test_registry_matches_provider_hosts_safely(self):
        from webserver.services.plugin_runtime import REGISTRY

        for hosts in self.PROVIDER_HOSTS.values():
            for host in hosts:
                self.assertTrue(REGISTRY.allows_image_proxy_host(host))
                self.assertTrue(REGISTRY.allows_image_proxy_host("cdn." + host))
                self.assertTrue(REGISTRY.allows_image_proxy_host(("CDN." + host + ".").upper()))
                self.assertFalse(REGISTRY.allows_image_proxy_host("evil" + host))
        self.assertFalse(REGISTRY.allows_image_proxy_host("evil.example"))
        self.assertFalse(REGISTRY.allows_image_proxy_host(""))

    def test_handler_does_not_hardcode_plugin_hosts(self):
        import inspect

        from webserver.handlers.files import ProxyImageHandler

        source = inspect.getsource(ProxyImageHandler)
        self.assertIn("REGISTRY.allows_image_proxy_host(host)", source)
        for hosts in self.PROVIDER_HOSTS.values():
            for host in hosts:
                self.assertNotIn(host, source)
