#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import io
import json
import os
import tempfile
import time
import urllib.parse
import zipfile
from pathlib import Path
from unittest import mock

from PIL import Image
from sqlalchemy import event

from tests.test_main import TestWithUserLogin, testdir
from tests.test_main import setUpModule as init
from tests.test_pdf_import_cover import assert_pdf_cover, minimal_pdf
from webserver import handlers, loader, main
from webserver.migrate_db import ensure_scanfile_indexes
from webserver.models import Item, ScanFile
from webserver.services.external_index import delete_external_index_book_record
from webserver.services.scan import SCAN_EXT, ScanService


def setUpModule():
    init()
    handlers.scan.SCAN_DIR_PREFIX = "/"


def write_supported_media(path, extension):
    if extension == "epub":
        with open(testdir + "/cases/new.epub", "rb") as source, open(path, "wb") as target:
            target.write(source.read())
    elif extension == "djvu":
        with open(path, "wb") as stream:
            stream.write(b"AT&TFORM\x00\x00\x00\x04DJVU")
    elif extension == "uvz":
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("0001.pdg", b"scanned page")
    elif extension == "pdf":
        with open(path, "wb") as stream:
            stream.write(b"%PDF-1.4 indexed test")
    elif extension in ("cbz", "zip"):
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("001.png", b"\x89PNG\r\n\x1a\n" + b"page")
    elif extension in ("cbr", "rar"):
        with open(testdir + "/cases/comics/images-rar4.rar", "rb") as source, open(path, "wb") as target:
            target.write(source.read())
    else:
        with open(path, "wb") as stream:
            stream.write(("indexed %s" % extension).encode("utf-8"))


class TestScan(TestWithUserLogin):
    NEW_ROW_ID = 69
    RECORDS_COUNT = 2

    def setUp(self):
        # 将这行记录设置为可导入的状态
        self.session = self.get_app().settings["ScopedSession"]
        self.session.rollback()

        row = self.session.query(ScanFile).filter(ScanFile.id == self.NEW_ROW_ID).one()
        row.path = testdir + "/cases/new.epub"
        row.status = ScanFile.NEW
        row.book_id = 0
        row.import_id = 0
        row.save()
        self.session.commit()
        return super().setUp()

    def test_list(self):
        d = self.json("/api/admin/scan/list?num=10000")
        self.assertEqual(d["total"], self.RECORDS_COUNT)

    def test_scan(self):
        d = self.json("/api/admin/scan/run", method="POST", body="")
        self.assertEqual(d["err"], "ok")

        row = self.session.query(ScanFile).filter(ScanFile.id == self.NEW_ROW_ID).one()
        self.assertEqual(row.status, ScanFile.READY)

        d = self.json("/api/admin/scan/list?num=10000")
        self.assertGreaterEqual(d["total"], self.RECORDS_COUNT)

    def test_scan_background(self):
        self.async_service.return_value = True

        d = self.json("/api/admin/scan/run", method="POST", body="")
        self.assertEqual(d["err"], "ok")

        q = ScanService().get_queue("do_scan")
        self.assertIsNotNone(q)
        deadline = time.monotonic() + 10
        while q.unfinished_tasks and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(q.unfinished_tasks, 0)
        self.session.expire_all()

        row = self.session.query(ScanFile).filter(ScanFile.id == self.NEW_ROW_ID).one()
        self.assertEqual(row.status, ScanFile.READY)
        # self.assertEqual(row.status, ScanFile.DROP)

    def test_scan_status(self):
        d = self.json("/api/admin/scan/status")
        self.assertEqual(d["err"], "ok")

    def test_import_status(self):
        d = self.json("/api/admin/import/status")
        self.assertEqual(d["err"], "ok")

    def test_scan_classifies_image_cbz_and_rejects_damaged_container(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            comic_path = os.path.join(tmpdir, "scan-comic.cbz")
            body = io.BytesIO()
            with zipfile.ZipFile(body, "w") as archive:
                archive.writestr("001.png", b"\x89PNG\r\n\x1a\n" + b"page")
            with open(comic_path, "wb") as stream:
                stream.write(body.getvalue())

            damaged_path = os.path.join(tmpdir, "damaged.cbz")
            with open(damaged_path, "wb") as stream:
                stream.write(b"PK\x03\x04broken")

            ScanService()._do_scan(tmpdir)
            self.session.rollback()
            comic = self.session.query(ScanFile).filter(ScanFile.path == comic_path).one()
            damaged = self.session.query(ScanFile).filter(ScanFile.path == damaged_path).one()

            self.assertEqual(comic.status, ScanFile.READY)
            self.assertEqual(comic.data["media_type"], "comic")
            self.assertEqual(damaged.status, ScanFile.FAILED)
            self.assertIn("analysis_error", damaged.data)

            self.session.delete(comic)
            self.session.delete(damaged)
            self.session.commit()


class TestImportSettings(TestWithUserLogin):
    def _with_import_roots(self, root):
        previous = {
            "import_allowed_roots": main.CONF.get("import_allowed_roots"),
            "scan_upload_path": main.CONF.get("scan_upload_path"),
        }
        main.CONF["import_allowed_roots"] = [root]
        main.CONF["scan_upload_path"] = root
        return previous

    def _restore_import_roots(self, previous):
        for key, value in previous.items():
            main.CONF[key] = value

    def test_directory_check_counts_supported_files(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            epub_path = os.path.join(tmpdir, "book.epub")
            with open(epub_path, "wb") as f:
                f.write(b"epub")
            with open(os.path.join(tmpdir, "note.doc"), "wb") as f:
                f.write(b"doc")

            previous_roots = main.CONF.get("import_allowed_roots")
            previous_scan_path = main.CONF.get("scan_upload_path")
            try:
                main.CONF["import_allowed_roots"] = [tmpdir]
                main.CONF["scan_upload_path"] = tmpdir
                d = self.json(
                    "/api/admin/import/directory/check",
                    method="POST",
                    body=json.dumps({"path": tmpdir}),
                )
            finally:
                main.CONF["import_allowed_roots"] = previous_roots
                main.CONF["scan_upload_path"] = previous_scan_path

        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["directory"]["status"], "ok")
        self.assertEqual(d["directory"]["supported_file_count"], 1)

    def test_directory_list_accepts_allowed_child_directory(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            child = os.path.join(tmpdir, "child")
            grandchild = os.path.join(child, "grandchild")
            os.makedirs(grandchild)

            previous = self._with_import_roots(tmpdir)
            try:
                d = self.json(
                    "/api/admin/import/directory/list?" + urllib.parse.urlencode({"path": child}),
                    method="GET",
                )
            finally:
                self._restore_import_roots(previous)

        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["path"], os.path.realpath(child))
        self.assertIn("grandchild", [item["name"] for item in d["items"]])

    def test_directory_list_rejects_path_escape(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = os.path.join(tmpdir, "root")
            outside = os.path.join(tmpdir, "outside")
            os.makedirs(os.path.join(root, "allowed"))
            os.makedirs(os.path.join(outside, "secret"))

            previous = self._with_import_roots(root)
            try:
                escaped = os.path.join(root, "..", "outside")
                d = self.json(
                    "/api/admin/import/directory/list?" + urllib.parse.urlencode({"path": escaped}),
                    method="GET",
                )
            finally:
                self._restore_import_roots(previous)

        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["path"], os.path.realpath(root))
        self.assertIn("allowed", [item["name"] for item in d["items"]])
        self.assertNotIn("secret", [item["name"] for item in d["items"]])

    def test_save_import_settings_persists_mode_directory_and_series_option(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            previous = {
                "scan_upload_path": main.CONF.get("scan_upload_path"),
                "import_mode": main.CONF.get("import_mode"),
                "import_auto_watch_enabled": main.CONF.get("import_auto_watch_enabled"),
                "import_series_from_folder": main.CONF.get("import_series_from_folder"),
                "import_allowed_roots": main.CONF.get("import_allowed_roots"),
                "nuxt_env_path": main.CONF.get("nuxt_env_path"),
            }
            try:
                main.CONF["import_allowed_roots"] = [tmpdir]
                main.CONF["nuxt_env_path"] = os.path.join(tmpdir, ".env")
                with mock.patch.object(loader.SettingsLoader, "set_store_path", return_value=tmpdir):
                    d = self.json(
                        "/api/admin/import/settings",
                        method="POST",
                        body=json.dumps(
                            {
                                "scan_upload_path": tmpdir,
                                "import_mode": "index",
                                "auto_watch_enabled": False,
                                "series_from_folder": True,
                            }
                        ),
                    )
                self.assertEqual(d["err"], "ok")
                self.assertEqual(d["settings"]["scan_upload_path"], tmpdir)
                self.assertEqual(d["settings"]["import_mode"], "index")
                self.assertEqual(main.CONF["scan_upload_path"], tmpdir)
                self.assertEqual(main.CONF["import_mode"], "index")
                self.assertIs(d["settings"]["series_from_folder"], True)
                self.assertIs(main.CONF["import_series_from_folder"], True)
            finally:
                for key, value in previous.items():
                    main.CONF[key] = value


class TestScanContinue(TestWithUserLogin):
    NEW_ROW_ID = 69

    def setUp(self):
        # 将这行记录设置为可导入的状态
        self.session = self.get_app().settings["ScopedSession"]
        self.session.rollback()

        row = self.session.query(ScanFile).filter(ScanFile.id == self.NEW_ROW_ID).one()
        row.path = testdir + "/cases/new.epub"
        row.status = ScanFile.NEW
        row.book_id = 0
        row.import_id = 0
        row.save()
        self.session.commit()
        return super().setUp()

    def test_scan(self):
        d = self.json("/api/admin/scan/run", method="POST", body="")
        self.assertEqual(d["err"], "ok")

        row = self.session.query(ScanFile).filter(ScanFile.id == self.NEW_ROW_ID).one()
        self.assertEqual(row.status, ScanFile.READY)


class TestImport(TestWithUserLogin):
    READY_ROW_ID = 69

    def test_numbered_folder_series_can_be_browsed_after_copy(self):
        self._assert_numbered_folder_series("copy")

    def test_numbered_folder_series_can_be_browsed_after_index(self):
        self._assert_numbered_folder_series("index")

    @mock.patch("webserver.services.scan.AutoFillService.auto_fill_all")
    def _assert_numbered_folder_series(self, mode, auto_fill):
        from calibre.ebooks.metadata.book.base import Metadata
        from calibre.ebooks.metadata.meta import set_metadata

        legacy = self.get_app().settings["legacy"]
        session = self.get_app().settings["ScopedSession"]
        shelf = f"Numbered series {mode}"
        with tempfile.TemporaryDirectory() as root, mock.patch.dict(main.CONF, {"import_series_from_folder": True}):
            expected = {}
            for suffix in ("[1]", "[2]", "[[1]]"):
                folder = Path(root, shelf, f"Collection {suffix}")
                folder.mkdir(parents=True)
                path = folder / f"{shelf} {suffix}.txt"
                path.write_text(path.stem, encoding="utf-8")
                expected[str(path)] = (f"{shelf} / Collection [{suffix}]", 1.0)

            folder = Path(root, shelf, "Embedded [3]")
            folder.mkdir()
            path = folder / f"{shelf} embedded.epub"
            write_supported_media(path, "epub")
            metadata = Metadata(path.stem, ["Series test author"])
            metadata.series, metadata.series_index = f"{shelf} original series", 4.5
            with path.open("r+b") as stream:
                set_metadata(stream, metadata, "epub")
            expected[str(path)] = (metadata.series, metadata.series_index)

            query = session.query(ScanFile).filter(ScanFile.path.in_(expected))
            try:
                ScanService().do_scan(root)
                session.rollback()
                rows = query.all()
                self.assertEqual({row.path for row in rows}, set(expected))
                self.assertTrue(all(row.status == ScanFile.READY for row in rows))
                ScanService().do_import([row.hash for row in rows], 1, import_mode=mode)
                session.rollback()

                status = ScanFile.INDEXED if mode == "index" else ScanFile.IMPORTED
                for row in query.all():
                    with self.subTest(path=row.path):
                        self.assertEqual(row.status, status)
                        series, index = expected[row.path]
                        self.assertEqual(legacy.new_api.field_for("series", row.book_id), series)
                        self.assertEqual(legacy.new_api.field_for("series_index", row.book_id), index)
                        result = self.json("/api/series/" + urllib.parse.quote(series, safe=""))
                        self.assertEqual([book["id"] for book in result["books"]], [row.book_id])
                        fmt = Path(row.path).suffix[1:].upper()
                        stored_path = legacy.format_abspath(row.book_id, fmt, index_is_id=True)
                        self.assertTrue(os.path.isfile(stored_path))
                        self.assertEqual(Path(stored_path).samefile(row.path), mode == "index")
            finally:
                session.rollback()
                book_ids = [row.book_id for row in query.all() if row.book_id]
                if mode == "index":
                    self._cleanup_external_books(book_ids)
                else:
                    for book_id in book_ids:
                        legacy.delete_book(book_id)
                    session.query(Item).filter(Item.book_id.in_(book_ids)).delete(synchronize_session=False)
                query.delete(synchronize_session=False)
                session.commit()

    @mock.patch("webserver.services.scan.AutoFillService.auto_fill_all")
    def test_imported_folder_series_can_be_browsed(self, auto_fill):
        legacy = self.get_app().settings["legacy"]
        session = self.get_app().settings["ScopedSession"]
        with tempfile.TemporaryDirectory() as root, mock.patch.dict(main.CONF, {"import_series_from_folder": True}):
            folder = os.path.join(root, "Folder series test", "Collected works")
            os.makedirs(folder)
            source = os.path.join(folder, "Folder series test book.txt")
            with open(source, "w", encoding="utf-8") as stream:
                stream.write("A book in a nested folder.")
            ScanService().do_scan(root)
            session.rollback()
            row = session.query(ScanFile).filter(ScanFile.path == source).one()
            try:
                self.assertEqual(row.status, ScanFile.READY)
                ScanService().do_import([row.hash], 1, import_mode="copy")
                session.rollback()
                session.refresh(row)
                self.assertEqual(row.status, ScanFile.IMPORTED)
                series = "Folder series test / Collected works"
                self.assertEqual(legacy.new_api.field_for("series", row.book_id), series)
                book = self.json("/api/book/%s" % row.book_id)["book"]
                self.assertEqual(book["series"], series)
                results = self.json("/api/series/" + urllib.parse.quote(series, safe=""))
                self.assertIn(row.book_id, [book["id"] for book in results["books"]])
            finally:
                if row.book_id:
                    legacy.delete_book(row.book_id)
                    session.query(Item).filter(Item.book_id == row.book_id).delete()
                session.delete(row)
                session.commit()

    @mock.patch("webserver.services.scan.AutoFillService.auto_fill_all")
    def test_long_titles_survive_scan_import_and_api(self, auto_fill):
        from calibre.ebooks.metadata.book.base import Metadata
        from calibre.ebooks.metadata.meta import set_metadata

        legacy = self.get_app().settings["legacy"]
        backend = legacy.new_api.backend
        session = self.get_app().settings["ScopedSession"]
        title = "命运攸关的抉择：1940-1941年间改变世界的十个决策"
        with (
            mock.patch.object(backend, "construct_path_name", main.utf8_construct_path_name),
            mock.patch.object(backend, "construct_file_name", main.utf8_construct_file_name),
            tempfile.TemporaryDirectory() as directory,
        ):
            for fmt in ("epub", "pdf", "txt"):
                for mode in ("copy", "move", "index"):
                    with self.subTest(fmt=fmt, mode=mode):
                        # Distinct contents avoid scan hash deduplication between cases.
                        expected = title + " " + fmt + " " + mode
                        source = os.path.join(directory, expected + "." + fmt)
                        write_supported_media(source, fmt)
                        if fmt == "epub":
                            with open(source, "r+b") as stream:
                                set_metadata(stream, Metadata(expected, ["回归作者"]), "epub")
                        else:
                            with open(source, "ab") as stream:
                                stream.write(expected.encode("utf-8"))
                        row = None
                        book_id = None
                        try:
                            ScanService().do_scan(directory)
                            session.rollback()
                            row = session.query(ScanFile).filter(ScanFile.path == source).one()
                            self.assertEqual(row.status, ScanFile.READY)
                            self.assertEqual(row.title, expected)

                            ScanService().do_import([row.hash], 1, import_mode=mode)
                            session.rollback()
                            session.refresh(row)
                            book_id = row.book_id
                            self.assertEqual(row.status, ScanFile.INDEXED if mode == "index" else ScanFile.IMPORTED)
                            self.assertEqual(legacy.new_api.field_for("title", book_id), expected)
                            self.assertEqual(self.json("/api/book/%s" % book_id)["book"]["title"], expected)
                            result = self.json("/api/search?name=" + urllib.parse.quote(expected))
                            self.assertIn(expected, [book["title"] for book in result["books"]])

                            stored = legacy.format_abspath(book_id, fmt.upper(), index_is_id=True)
                            self.assertTrue(os.path.isfile(stored))
                            if mode == "index":
                                self.assertEqual(stored, source)
                            else:
                                self.assertEqual(
                                    os.path.basename(stored),
                                    main.utf8_construct_file_name(book_id, expected, row.author, len(fmt)) + "." + fmt,
                                )
                            self.assertEqual(os.path.exists(source), mode != "move")
                        finally:
                            if book_id:
                                if mode == "index":
                                    self._cleanup_external_books([book_id])
                                else:
                                    legacy.delete_book(book_id)
                                    session.query(Item).filter(Item.book_id == book_id).delete()
                            if row is not None:
                                session.delete(row)
                            session.commit()
                            if os.path.exists(source):
                                os.unlink(source)

    @mock.patch("webserver.services.scan.AutoFillService.auto_fill_all")
    def test_pdf_scan_import_generates_cover(self, auto_fill):
        from calibre.ebooks.metadata.book.base import Metadata

        legacy = self.get_app().settings["legacy"]
        session = self.get_app().settings["ScopedSession"]
        with tempfile.TemporaryDirectory() as directory:
            for mode in ("copy", "move"):
                with self.subTest(mode=mode):
                    source = os.path.join(directory, f"PDF cover scan {mode}.pdf")
                    with open(source, "wb") as stream:
                        stream.write(minimal_pdf() + f"% {mode}\n".encode("ascii"))
                    row = None
                    book_id = None
                    try:
                        with mock.patch(
                            "calibre.ebooks.metadata.meta.get_metadata", return_value=Metadata("PDF", ["Unknown"])
                        ):
                            ScanService().do_scan(directory)
                            session.rollback()
                            row = session.query(ScanFile).filter(ScanFile.path == source).one()
                            self.assertEqual(row.status, ScanFile.READY)
                            ScanService().do_import([row.hash], 1, import_mode=mode)
                        session.rollback()
                        session.refresh(row)
                        book_id = row.book_id
                        self.assertEqual(row.status, ScanFile.IMPORTED)
                        assert_pdf_cover(legacy.cover(book_id, index_is_id=True))
                        self.assertEqual(os.path.exists(source), mode == "copy")
                    finally:
                        if book_id:
                            legacy.delete_book(book_id)
                            session.query(Item).filter(Item.book_id == book_id).delete()
                        if row is not None:
                            session.delete(row)
                        session.commit()
                        if os.path.exists(source):
                            os.unlink(source)

    @mock.patch("webserver.services.scan.AutoFillService.auto_fill_all")
    def test_scan_appending_pdf_adds_cover_to_existing_book(self, auto_fill):
        from calibre.ebooks.metadata.book.base import Metadata

        from webserver.i18n import _

        legacy = self.get_app().settings["legacy"]
        session = self.get_app().settings["ScopedSession"]
        session.rollback()
        with tempfile.TemporaryDirectory() as directory:
            title = "PDF cover append scan"
            txt = os.path.join(directory, title + ".txt")
            with open(txt, "wb") as stream:
                stream.write(b"existing book")
            book_id = legacy.import_book(Metadata(title, [_("佚名")]), [txt])
            os.unlink(txt)
            source = os.path.join(directory, title + ".pdf")
            with open(source, "wb") as stream:
                stream.write(minimal_pdf())
            row = None
            try:
                self.assertFalse(legacy.new_api.field_for("cover", book_id))
                with mock.patch("calibre.ebooks.metadata.meta.get_metadata", return_value=Metadata("PDF", ["Unknown"])):
                    ScanService().do_scan(directory)
                    session.rollback()
                    row = session.query(ScanFile).filter(ScanFile.path == source).one()
                    self.assertEqual(row.status, ScanFile.READY)
                    ScanService().do_import([row.hash], 1, import_mode="copy")
                session.rollback()
                session.refresh(row)
                self.assertEqual(row.status, ScanFile.IMPORTED)
                self.assertEqual(row.book_id, book_id)
                self.assertTrue(legacy.new_api.has_format(book_id, "PDF"))
                assert_pdf_cover(legacy.cover(book_id, index_is_id=True))
            finally:
                legacy.delete_book(book_id)
                session.query(Item).filter(Item.book_id == book_id).delete()
                if row is not None:
                    session.delete(row)
                session.commit()

    def _cleanup_external_books(self, book_ids):
        legacy = self.get_app().settings["legacy"]
        session = self.get_app().settings["ScopedSession"]
        session.rollback()
        for book_id in set(book_id for book_id in book_ids if book_id):
            try:
                delete_external_index_book_record(legacy, book_id)
            except Exception:
                pass
            session.query(Item).filter(Item.book_id == book_id).delete()
        session.commit()

    def setUp(self):
        # 将这行记录设置为可导入的状态
        session = self.get_app().settings["ScopedSession"]
        session.rollback()

        row = session.query(ScanFile).filter(ScanFile.id == self.READY_ROW_ID).first()
        if not row:
            row = ScanFile(
                testdir + "/cases/new.epub",
                "sha256:3cfd51afe17f3051e24921825c05e1df0bce03d22837a916a4d4ddcbf0301a13",
                0,
            )
            row.id = self.READY_ROW_ID
            session.add(row)
        row.path = testdir + "/cases/new.epub"
        row.status = ScanFile.READY
        row.book_id = 0
        row.import_id = 0
        row.hash = "sha256:3cfd51afe17f3051e24921825c05e1df0bce03d22837a916a4d4ddcbf0301a13"
        row.save()
        session.commit()
        return super().setUp()

    @mock.patch("calibre.db.legacy.LibraryDatabase.import_book")
    def test_import_one(self, m1):
        m1.return_value = 1008610086
        hash = "sha256:3cfd51afe17f3051e24921825c05e1df0bce03d22837a916a4d4ddcbf0301a13"
        req = {"hashlist": [hash]}
        d = self.json("/api/admin/import/run", method="POST", body=json.dumps(req))
        self.assertEqual(d["err"], "ok")

    @mock.patch("calibre.db.legacy.LibraryDatabase.import_book")
    def test_import_all(self, m1):
        m1.return_value = 1008610086
        req = {"hashlist": "all"}
        d = self.json("/api/admin/import/run", method="POST", body=json.dumps(req))
        self.assertEqual(d["err"], "ok")

    @mock.patch("calibre.db.legacy.LibraryDatabase.import_book")
    def test_import_index_mode_records_original_path_in_calibre(self, m1):
        hash = "sha256:3cfd51afe17f3051e24921825c05e1df0bce03d22837a916a4d4ddcbf0301a13"
        req = {"hashlist": [hash], "import_mode": "index"}
        book_id = None
        session = self.get_app().settings["ScopedSession"]
        try:
            d = self.json("/api/admin/import/run", method="POST", body=json.dumps(req))
            self.assertEqual(d["err"], "ok")
            m1.assert_not_called()

            session.rollback()
            row = session.query(ScanFile).filter(ScanFile.id == self.READY_ROW_ID).one()
            book_id = row.book_id
            source_path = os.path.realpath(testdir + "/cases/new.epub")
            self.assertEqual(row.status, ScanFile.INDEXED)
            self.assertGreater(book_id, 0)
            self.assertEqual(row.data["import_mode"], "index")
            self.assertEqual(row.data["source_path"], source_path)
            self.assertTrue(row.data["external_path"])

            legacy = self.get_app().settings["legacy"]
            self.assertEqual(legacy.format_abspath(book_id, "EPUB", index_is_id=True), source_path)
            item = session.query(Item).filter(Item.book_id == book_id).one()
            self.assertEqual(item.src_path, source_path)
        finally:
            self._cleanup_external_books([book_id])

    @mock.patch("calibre.ebooks.metadata.meta.get_metadata")
    def test_indexed_book_serves_saved_cover_after_metadata_edit(self, get_metadata):
        from calibre.ebooks.metadata.book.base import Metadata

        metadata = Metadata("Indexed book with a saved cover", ["Index Cover Author"])
        with io.BytesIO() as image:
            Image.new("RGB", (120, 180), "red").save(image, "PNG")
            metadata.cover_data = ("png", image.getvalue())
        get_metadata.return_value = metadata
        legacy = self.get_app().settings["legacy"]
        session = self.get_app().settings["ScopedSession"]
        # The HTTP fixture opens an existing database without running startup sync.
        engine = session.get_bind()
        ensure_scanfile_indexes(engine)
        book_id = None
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory, "indexed-cover.epub").resolve()
            write_supported_media(source, "epub")
            sidecar = source.with_name("cover.jpg")
            sidecar.write_bytes(b"unrelated cover in the source directory")
            row = ScanFile(str(source), "sha256:index-mode-cover", 10100)
            row.status = ScanFile.READY
            session.add(row)
            session.commit()
            try:
                req = {"hashlist": [row.hash], "import_mode": "index"}
                self.assertEqual(self.json("/api/admin/import/run", method="POST", body=json.dumps(req))["err"], "ok")
                session.rollback()
                session.refresh(row)
                self.assertEqual(row.status, ScanFile.INDEXED)
                book_id = row.book_id
                cache = legacy.new_api
                self.assertEqual(cache.field_for("path", book_id), str(source.parent))
                library_path = cache.backend.construct_path_name(book_id, metadata.title, metadata.authors[0])
                stored_cover = Path(cache.backend.library_path, library_path, "cover.jpg").read_bytes()

                cover_url = f"/get/cover/{book_id}.jpg"
                queries = []

                def record_scan_query(_conn, _cursor, statement, parameters, _context, _executemany):
                    if "FROM scanfiles" in statement and statement.lstrip().startswith("SELECT"):
                        queries.append((statement, parameters))

                event.listen(engine, "before_cursor_execute", record_scan_query)
                try:
                    self.assertEqual(self.fetch(cover_url).body, stored_cover)
                    thumbnail = self.fetch(f"/get/thumb_60_80/{book_id}.jpg")
                finally:
                    event.remove(engine, "before_cursor_execute", record_scan_query)
                self.assertEqual(len(queries), 2)
                with engine.connect() as connection:
                    for statement, parameters in queries:
                        plan = connection.exec_driver_sql("EXPLAIN QUERY PLAN " + statement, parameters).all()
                        details = "\n".join(row[-1] for row in plan)
                        self.assertIn("SEARCH scanfiles USING INDEX ix_scanfiles_book_id", details)
                self.assertEqual(thumbnail.code, 200)
                with Image.open(io.BytesIO(thumbnail.body)) as image:
                    red, green, blue = image.convert("RGB").getpixel((0, 0))
                    self.assertGreater(red, max(green, blue))

                changes = {"title": "Renamed indexed book", "authors": ["Renamed index author"]}
                edit = self.json(f"/api/book/{book_id}/edit", method="POST", body=json.dumps(changes))
                self.assertEqual(edit["err"], "ok")
                self.assertEqual(self.fetch(cover_url).body, stored_cover)
                self.assertEqual(legacy.format_abspath(book_id, "EPUB", index_is_id=True), str(source))
                self.assertEqual(sidecar.read_bytes(), b"unrelated cover in the source directory")
            finally:
                self._cleanup_external_books([book_id])
                session.delete(row)
                session.commit()

    @mock.patch("calibre.ebooks.metadata.meta.get_metadata")
    def test_import_index_mode_supports_all_supported_formats(self, get_metadata):
        from calibre.ebooks.metadata.book.base import Metadata

        def metadata_for_file(stream, stream_type, use_libprs_metadata):
            name = os.path.basename(stream.name)
            return Metadata("Indexed %s" % name, ["Author %s" % stream_type.upper()])

        get_metadata.side_effect = metadata_for_file
        session = self.get_app().settings["ScopedSession"]
        legacy = self.get_app().settings["legacy"]
        book_ids = []
        hashes = []
        rows = []

        with tempfile.TemporaryDirectory() as tmpdir:
            try:
                for index, ext in enumerate(SCAN_EXT):
                    source_path = os.path.join(tmpdir, "indexed_%s.%s" % (index, ext))
                    write_supported_media(source_path, ext)
                    hash_value = "sha256:index-mode-%s" % ext
                    row = ScanFile(source_path, hash_value, 10000 + index)
                    row.status = ScanFile.READY
                    session.add(row)
                    rows.append((row, source_path, ext.upper()))
                    hashes.append(hash_value)
                session.commit()

                req = {"hashlist": hashes, "import_mode": "index"}
                d = self.json("/api/admin/import/run", method="POST", body=json.dumps(req))
                self.assertEqual(d["err"], "ok")

                session.rollback()
                for row, source_path, fmt in rows:
                    imported_row = session.query(ScanFile).filter(ScanFile.hash == row.hash).one()
                    book_ids.append(imported_row.book_id)
                    self.assertEqual(imported_row.status, ScanFile.INDEXED)
                    self.assertEqual(imported_row.data["format"], fmt)
                    self.assertEqual(
                        legacy.format_abspath(imported_row.book_id, fmt, index_is_id=True),
                        os.path.realpath(source_path),
                    )
            finally:
                self._cleanup_external_books(book_ids)
                session.rollback()
                session.query(ScanFile).filter(ScanFile.hash.in_(hashes)).delete(synchronize_session=False)
                session.commit()

    @mock.patch("calibre.db.legacy.LibraryDatabase.import_book")
    def test_delete_indexed_book_keeps_original_file(self, m1):
        hash = "sha256:3cfd51afe17f3051e24921825c05e1df0bce03d22837a916a4d4ddcbf0301a13"
        req = {"hashlist": [hash], "import_mode": "index"}
        session = self.get_app().settings["ScopedSession"]
        legacy = self.get_app().settings["legacy"]
        book_id = None
        source_path = os.path.realpath(testdir + "/cases/new.epub")
        try:
            d = self.json("/api/admin/import/run", method="POST", body=json.dumps(req))
            self.assertEqual(d["err"], "ok")
            m1.assert_not_called()

            session.rollback()
            row = session.query(ScanFile).filter(ScanFile.id == self.READY_ROW_ID).one()
            book_id = row.book_id
            self.assertTrue(os.path.exists(source_path))

            d = self.json("/api/book/%d/delete" % book_id, method="POST", body="")
            self.assertEqual(d["err"], "ok")
            self.assertTrue(os.path.exists(source_path))
            self.assertEqual(legacy.get_data_as_dict(ids=[book_id]), [])
            session.rollback()
            self.assertIsNone(session.query(Item).filter(Item.book_id == book_id).first())
            self.assertEqual(session.query(ScanFile).filter(ScanFile.book_id == book_id).count(), 0)
            book_id = None
        finally:
            self._cleanup_external_books([book_id])

    @mock.patch("calibre.db.legacy.LibraryDatabase.import_book")
    def test_edit_indexed_book_preserves_original_path(self, m1):
        hash = "sha256:3cfd51afe17f3051e24921825c05e1df0bce03d22837a916a4d4ddcbf0301a13"
        req = {"hashlist": [hash], "import_mode": "index"}
        session = self.get_app().settings["ScopedSession"]
        legacy = self.get_app().settings["legacy"]
        book_id = None
        source_path = os.path.realpath(testdir + "/cases/new.epub")
        try:
            d = self.json("/api/admin/import/run", method="POST", body=json.dumps(req))
            self.assertEqual(d["err"], "ok")
            m1.assert_not_called()

            session.rollback()
            row = session.query(ScanFile).filter(ScanFile.id == self.READY_ROW_ID).one()
            book_id = row.book_id
            body = {"title": "索引模式标题更新", "authors": ["索引模式作者"]}
            d = self.json("/api/book/%d/edit" % book_id, method="POST", body=json.dumps(body))
            self.assertEqual(d["err"], "ok")
            self.assertEqual(legacy.format_abspath(book_id, "EPUB", index_is_id=True), source_path)
        finally:
            self._cleanup_external_books([book_id])

    @mock.patch("calibre.db.legacy.LibraryDatabase.format_abspath")
    @mock.patch("calibre.db.legacy.LibraryDatabase.import_book")
    @mock.patch("webserver.services.scan.os.remove")
    def test_import_move_mode_deletes_source_after_successful_import(self, remove, import_book, format_abspath):
        import_book.return_value = 1008610086
        format_abspath.return_value = testdir + "/cases/new.epub"
        hash = "sha256:3cfd51afe17f3051e24921825c05e1df0bce03d22837a916a4d4ddcbf0301a13"
        req = {"hashlist": [hash], "import_mode": "move"}

        d = self.json("/api/admin/import/run", method="POST", body=json.dumps(req))

        self.assertEqual(d["err"], "ok")
        remove.assert_called_once_with(testdir + "/cases/new.epub")


class TestScanPDFTitle(TestWithUserLogin):
    """PDF文件扫描时应使用文件名作为书名，而不是PDF元数据中的书名（issue #770）"""

    def setUp(self):
        self.session = self.get_app().settings["ScopedSession"]
        self.session.rollback()
        return super().setUp()

    @mock.patch("calibre.ebooks.metadata.meta.get_metadata")
    def test_pdf_scan_uses_filename_not_metadata_title(self, mock_get_metadata):
        """当PDF元数据书名为'副本'等无意义值时，扫描记录应使用文件名作为书名"""
        from calibre.ebooks.metadata.book.base import Metadata

        bad_mi = Metadata("副本", ["某作者"])
        bad_mi.tags = []
        bad_mi.publisher = None
        mock_get_metadata.return_value = bad_mi

        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = os.path.join(tmpdir, "my_real_book.pdf")
            with open(pdf_path, "wb") as f:
                f.write(b"%PDF-1.4 minimal pdf")

            ScanService().do_scan(tmpdir)

            self.session.rollback()
            row = self.session.query(ScanFile).filter(ScanFile.path == pdf_path).first()
            self.assertIsNotNone(row, "应当创建ScanFile记录")
            self.assertEqual(row.title, "my_real_book", "PDF书名应使用文件名，不应是元数据中的'副本'")

            self.session.delete(row)
            self.session.commit()

    @mock.patch("calibre.ebooks.metadata.meta.get_metadata")
    def test_pdf_scan_uses_filename_when_metadata_fails(self, mock_get_metadata):
        """当PDF元数据解析失败时，扫描记录应使用文件名（不含扩展名）作为书名"""
        mock_get_metadata.side_effect = Exception("failed to parse PDF metadata")

        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = os.path.join(tmpdir, "my_book_file.pdf")
            with open(pdf_path, "wb") as f:
                f.write(b"%PDF-1.4 minimal pdf")

            ScanService().do_scan(tmpdir)

            self.session.rollback()
            row = self.session.query(ScanFile).filter(ScanFile.path == pdf_path).first()
            self.assertIsNotNone(row, "应当创建ScanFile记录")
            self.assertEqual(row.title, "my_book_file", "PDF解析失败时书名应使用文件名（不含扩展名）")

            self.session.delete(row)
            self.session.commit()

    @mock.patch("calibre.ebooks.metadata.meta.get_metadata")
    def test_pdf_scan_multiple_files_use_own_filename(self, mock_get_metadata):
        """多文件扫描时，每个PDF都应使用自己的文件名作为书名，而非最后一个文件的文件名"""
        from calibre.ebooks.metadata.book.base import Metadata

        mock_get_metadata.side_effect = lambda stream, stream_type, use_libprs_metadata: Metadata("副本", ["某作者"])

        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_a = os.path.join(tmpdir, "book_a.pdf")
            pdf_b = os.path.join(tmpdir, "book_b.pdf")
            # Use different content so each file gets a distinct SHA256 hash;
            # identical content would trigger the duplicate-hash cleanup path in do_scan()
            # and cause the first file's ScanFile record to be deleted.
            with open(pdf_a, "wb") as f:
                f.write(b"%PDF-1.4 minimal pdf for book_a")
            with open(pdf_b, "wb") as f:
                f.write(b"%PDF-1.4 minimal pdf for book_b")

            ScanService().do_scan(tmpdir)

            self.session.rollback()
            row_a = self.session.query(ScanFile).filter(ScanFile.path == pdf_a).first()
            row_b = self.session.query(ScanFile).filter(ScanFile.path == pdf_b).first()

            self.assertIsNotNone(row_a, "应当为 book_a.pdf 创建ScanFile记录")
            self.assertIsNotNone(row_b, "应当为 book_b.pdf 创建ScanFile记录")
            self.assertEqual(row_a.title, "book_a", "book_a.pdf 的书名应为 book_a，而非其他文件的文件名")
            self.assertEqual(row_b.title, "book_b", "book_b.pdf 的书名应为 book_b")

            for row in [row_a, row_b]:
                if row:
                    self.session.delete(row)
            self.session.commit()

    @mock.patch("calibre.ebooks.metadata.meta.get_metadata")
    def test_txt_scan_uses_filename_not_metadata_title(self, mock_get_metadata):
        """TXT 文件与 PDF 使用相同逻辑（scan.py 第189行），应同样用文件名而非元数据书名"""
        from calibre.ebooks.metadata.book.base import Metadata

        mock_get_metadata.return_value = Metadata("Untitled", ["Unknown"])

        with tempfile.TemporaryDirectory() as tmpdir:
            txt_path = os.path.join(tmpdir, "my_text_book.txt")
            with open(txt_path, "wb") as f:
                f.write(b"This is a text book content")

            ScanService().do_scan(tmpdir)

            self.session.rollback()
            row = self.session.query(ScanFile).filter(ScanFile.path == txt_path).first()
            self.assertIsNotNone(row, "应当为 TXT 文件创建ScanFile记录")
            self.assertEqual(row.title, "my_text_book", "TXT 书名应使用文件名，不应是元数据中的'Untitled'")

            self.session.delete(row)
            self.session.commit()

    @mock.patch("calibre.ebooks.metadata.meta.get_metadata")
    def test_pdf_filename_with_multiple_dots(self, mock_get_metadata):
        """含多个点的文件名用 os.path.splitext 才能正确提取（只去掉最后的 .pdf）"""
        from calibre.ebooks.metadata.book.base import Metadata

        mock_get_metadata.return_value = Metadata("副本", ["某作者"])

        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = os.path.join(tmpdir, "my.book.chapter1.pdf")
            with open(pdf_path, "wb") as f:
                f.write(b"%PDF-1.4 minimal pdf")

            ScanService().do_scan(tmpdir)

            self.session.rollback()
            row = self.session.query(ScanFile).filter(ScanFile.path == pdf_path).first()
            self.assertIsNotNone(row)
            self.assertEqual(row.title, "my.book.chapter1")

            if row:
                self.session.delete(row)
                self.session.commit()

    @mock.patch("calibre.ebooks.metadata.meta.get_metadata")
    def test_epub_scan_uses_metadata_title_not_filename(self, mock_get_metadata):
        """EPUB 不在 ['txt','pdf'] 范围内，应使用元数据书名而非文件名（回归验证）"""
        from calibre.ebooks.metadata.book.base import Metadata

        good_mi = Metadata("这是一本好书", ["著名作者"])
        good_mi.tags = ["小说"]
        good_mi.publisher = "某出版社"
        mock_get_metadata.return_value = good_mi

        with tempfile.TemporaryDirectory() as tmpdir:
            epub_path = os.path.join(tmpdir, "filename_is_irrelevant.epub")
            with open(testdir + "/cases/new.epub", "rb") as source, open(epub_path, "wb") as target:
                target.write(source.read())

            ScanService().do_scan(tmpdir)

            self.session.rollback()
            row = self.session.query(ScanFile).filter(ScanFile.path == epub_path).first()
            if row:
                self.assertEqual(row.title, "这是一本好书", "EPUB 书名应来自元数据，不是文件名")
                self.session.delete(row)
                self.session.commit()

    @mock.patch("calibre.ebooks.metadata.meta.get_metadata")
    def test_pdf_in_subdirectory_uses_filename(self, mock_get_metadata):
        """do_scan 会递归扫描子目录（os.walk），子目录中的 PDF 也应使用文件名"""
        from calibre.ebooks.metadata.book.base import Metadata

        mock_get_metadata.return_value = Metadata("副本", ["某作者"])

        with tempfile.TemporaryDirectory() as tmpdir:
            subdir = os.path.join(tmpdir, "fiction", "sci-fi")
            os.makedirs(subdir)
            pdf_path = os.path.join(subdir, "deep_scan_book.pdf")
            with open(pdf_path, "wb") as f:
                f.write(b"%PDF-1.4 minimal pdf")

            ScanService().do_scan(tmpdir)

            self.session.rollback()
            row = self.session.query(ScanFile).filter(ScanFile.path == pdf_path).first()
            self.assertIsNotNone(row, "子目录中的 PDF 应被递归扫描到")
            self.assertEqual(row.title, "deep_scan_book", "子目录中的 PDF 书名应使用文件名")

            self.session.delete(row)
            self.session.commit()

    @mock.patch("calibre.ebooks.metadata.meta.get_metadata")
    def test_pdf_chinese_filename(self, mock_get_metadata):
        """中文文件名的 PDF 应正确提取书名（os.path.splitext 对 Unicode 安全）"""
        from calibre.ebooks.metadata.book.base import Metadata

        mock_get_metadata.return_value = Metadata("副本", ["某作者"])

        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = os.path.join(tmpdir, "三体全集.pdf")
            with open(pdf_path, "wb") as f:
                f.write(b"%PDF-1.4 minimal pdf")

            ScanService().do_scan(tmpdir)

            self.session.rollback()
            row = self.session.query(ScanFile).filter(ScanFile.path == pdf_path).first()
            self.assertIsNotNone(row, "中文文件名的 PDF 应被正确扫描")
            self.assertEqual(row.title, "三体全集")

            self.session.delete(row)
            self.session.commit()

    @mock.patch("calibre.ebooks.metadata.meta.get_metadata")
    def test_pdf_scan_three_files_all_use_own_filename(self, mock_get_metadata):
        """3个PDF同时扫描，全部各用自己的文件名（fname 变量泄漏修复的更强验证）"""
        from calibre.ebooks.metadata.book.base import Metadata

        mock_get_metadata.side_effect = lambda s, stream_type, use_libprs_metadata: Metadata("副本", ["某作者"])

        with tempfile.TemporaryDirectory() as tmpdir:
            names = ["alpha", "beta", "gamma"]
            paths = {}
            for name in names:
                path = os.path.join(tmpdir, f"{name}.pdf")
                with open(path, "wb") as f:
                    f.write(f"%PDF-1.4 content for {name}".encode())
                paths[name] = path

            ScanService().do_scan(tmpdir)

            self.session.rollback()
            for name, path in paths.items():
                row = self.session.query(ScanFile).filter(ScanFile.path == path).first()
                self.assertIsNotNone(row, f"应当为 {name}.pdf 创建ScanFile记录")
                self.assertEqual(row.title, name, f"{name}.pdf 的书名应为 {name}，不是其他文件的文件名")

            for path in paths.values():
                row = self.session.query(ScanFile).filter(ScanFile.path == path).first()
                if row:
                    self.session.delete(row)
            self.session.commit()


class TestScanMetadataParseFailure(TestWithUserLogin):
    """元数据解析失败时，do_scan()应与do_import()的兜底逻辑保持一致（PR #861 review反馈）

    do_import()解析失败时用文件名+“佚名”构造兜底metadata并照常查重；
    do_scan()此前解析失败会直接用"Unknown"作者跳过查重，导致已入库、
    但物理文件解析失败的书籍重扫时仍被判定为可导入。
    """

    def setUp(self):
        self.session = self.get_app().settings["ScopedSession"]
        self.session.rollback()
        return super().setUp()

    @mock.patch("calibre.db.legacy.LibraryDatabase.get_data_as_dict")
    @mock.patch("calibre.db.legacy.LibraryDatabase.books_with_same_title")
    @mock.patch("calibre.ebooks.metadata.meta.get_metadata")
    def test_parse_failure_scan_marks_existing_book_as_exist(self, mock_get_metadata, mock_same_title, mock_get_data):
        mock_get_metadata.side_effect = Exception("failed to parse PDF metadata")

        mock_same_title.return_value = {1}
        mock_get_data.return_value = [{"id": 1, "authors": ["佚名"], "available_formats": "PDF"}]

        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = os.path.join(tmpdir, "broken_but_imported.pdf")
            with open(pdf_path, "wb") as f:
                f.write(b"%PDF-1.4 minimal pdf")

            ScanService().do_scan(tmpdir)

            self.session.rollback()
            row = self.session.query(ScanFile).filter(ScanFile.path == pdf_path).first()
            self.assertIsNotNone(row, "应当创建ScanFile记录")
            self.assertEqual(row.status, ScanFile.EXIST, "解析失败但已入库的文件重新扫描应标记为EXIST")
            self.assertEqual(row.book_id, 1)
            self.assertEqual(row.title, "broken_but_imported")
            self.assertEqual(row.author, "佚名")

            self.session.delete(row)
            self.session.commit()


class TestScanBatchWindow(TestWithUserLogin):
    """扫描批次名额不应被已登记处理完毕的文件占用

    _do_scan()每轮从树根收集前limit个候选文件就停止。若已导入的文件也占名额，
    copy/index模式下源文件常驻磁盘，前limit个名额永远被同一批旧文件占死，
    扫描窗口卡在目录头部，其后的新文件永远扫不到。
    修复后：已登记且处理完毕（非NEW状态、真实哈希）的路径在收集阶段被跳过，
    名额只留给真正需要处理的文件；NEW状态行与fstat:临时哈希行仍占名额并照常重处理。
    """

    def setUp(self):
        # Production workers close their session after each queued operation.
        # Direct synchronous tests must do the same when fixtures delete rows.
        ScanService().close_session()
        self.addCleanup(ScanService().close_session)
        self.session = self.get_app().settings["ScopedSession"]
        self.session.rollback()
        return super().setUp()

    def _write_pdf(self, tmpdir, name):
        path = os.path.join(tmpdir, name + ".pdf")
        with open(path, "wb") as f:
            # 内容嵌入文件名，保证各文件真实哈希不同，避免触发真实哈希去重级联删除记录
            f.write(("%%PDF-1.4 %s" % name).encode("utf-8"))
        return path

    def _tmpdir_rows(self, tmpdir):
        return self.session.query(ScanFile).filter(ScanFile.path.startswith(tmpdir, autoescape=True)).all()

    def _remove_tmpdir_rows(self, tmpdir):
        for row in self._tmpdir_rows(tmpdir):
            self.session.delete(row)
        self.session.commit()

    def _add_done_row(self, path, hash_index, scan_id=1000):
        row = ScanFile(path, "sha256:%064d" % hash_index, scan_id)
        row.status = ScanFile.IMPORTED
        self.session.add(row)
        return row

    @staticmethod
    def _mock_metadata():
        from calibre.ebooks.metadata.book.base import Metadata

        mi = Metadata("书名", ["佚名"])
        mi.tags = []
        mi.publisher = None
        return mi

    @mock.patch("calibre.ebooks.metadata.meta.get_metadata")
    def test_same_name_and_size_in_different_directories_are_both_scanned(self, mock_get_metadata):
        mock_get_metadata.return_value = self._mock_metadata()
        with tempfile.TemporaryDirectory() as tmpdir:
            for folder, content in [("a", b"%PDF-1.4 AAA"), ("b", b"%PDF-1.4 BBB")]:
                os.mkdir(os.path.join(tmpdir, folder))
                with open(os.path.join(tmpdir, folder, "book.pdf"), "wb") as stream:
                    stream.write(content)
            try:
                ScanService()._do_scan(tmpdir)
                self.session.rollback()
                rows = self._tmpdir_rows(tmpdir)
                self.assertEqual(len(rows), 2)
                self.assertEqual({row.status for row in rows}, {ScanFile.READY})
                self.assertEqual(len({row.hash for row in rows}), 2)
            finally:
                self._remove_tmpdir_rows(tmpdir)

    @mock.patch("calibre.ebooks.metadata.meta.get_metadata")
    def test_full_hash_distinguishes_unsampled_content(self, mock_get_metadata):
        import hashlib

        mock_get_metadata.return_value = self._mock_metadata()
        with tempfile.TemporaryDirectory() as tmpdir:
            expected = set()
            for name, middle in [("a", b"A"), ("b", b"B")]:
                content = b"%PDF-1.4" + b"x" * (2 * 1024 * 1024) + middle + b"z" * (2 * 1024 * 1024)
                with open(os.path.join(tmpdir, name + ".pdf"), "wb") as stream:
                    stream.write(content)
                expected.add("sha256:" + hashlib.sha256(content).hexdigest())
            try:
                ScanService()._do_scan(tmpdir)
                self.session.rollback()
                self.assertEqual({row.hash for row in self._tmpdir_rows(tmpdir)}, expected)
            finally:
                self._remove_tmpdir_rows(tmpdir)

    @mock.patch("calibre.ebooks.metadata.meta.get_metadata")
    def test_done_files_do_not_block_batch_window(self, mock_get_metadata):
        """已登记文件排满limit名额时，扫描仍应越过它们登记其后的新文件"""
        mock_get_metadata.return_value = self._mock_metadata()

        with tempfile.TemporaryDirectory() as tmpdir:
            done_a = self._write_pdf(tmpdir, "a_done1")
            done_b = self._write_pdf(tmpdir, "b_done2")
            new_c = self._write_pdf(tmpdir, "c_new1")
            new_d = self._write_pdf(tmpdir, "d_new2")

            self._add_done_row(done_a, 1)
            self._add_done_row(done_b, 2)
            self.session.commit()

            ScanService()._do_scan(tmpdir, limit=2)
            self.session.rollback()

            for path, name in ((new_c, "c_new1"), (new_d, "d_new2")):
                row = self.session.query(ScanFile).filter(ScanFile.path == path).first()
                self.assertIsNotNone(row, "窗口应越过已登记文件，为其后的新文件%s建行" % name)
                self.assertEqual(row.status, ScanFile.READY)

            # 已登记文件不应被重复建行、也不应被重新登记
            self.assertEqual(len(self._tmpdir_rows(tmpdir)), 4)
            done_row = self.session.query(ScanFile).filter(ScanFile.path == done_a).first()
            self.assertEqual(done_row.status, ScanFile.IMPORTED)
            self.assertEqual(done_row.scan_id, 1000)

            self._remove_tmpdir_rows(tmpdir)

    @mock.patch("calibre.ebooks.metadata.meta.get_metadata")
    def test_batch_limit_only_counts_unregistered_files(self, mock_get_metadata):
        """名额只限制未登记文件：首轮恰好登记limit个，后续轮次窗口推进补齐剩余"""
        mock_get_metadata.return_value = self._mock_metadata()

        with tempfile.TemporaryDirectory() as tmpdir:
            for name in ("aaa", "bbb", "ccc"):
                self._write_pdf(tmpdir, name)

            ScanService()._do_scan(tmpdir, limit=2)
            self.session.rollback()
            self.assertEqual(len(self._tmpdir_rows(tmpdir)), 2, "首轮应恰好登记2个未登记文件")

            ScanService()._do_scan(tmpdir, limit=2)
            self.session.rollback()
            self.assertEqual(len(self._tmpdir_rows(tmpdir)), 3, "第二轮窗口应推进到剩余文件")

            self._remove_tmpdir_rows(tmpdir)

    @mock.patch("calibre.ebooks.metadata.meta.get_metadata")
    def test_new_and_temp_hash_rows_still_reprocessed(self, mock_get_metadata):
        """NEW状态行与fstat:临时哈希行仍占名额并被重新处理，done行不受影响"""
        mock_get_metadata.return_value = self._mock_metadata()

        with tempfile.TemporaryDirectory() as tmpdir:
            new_path = self._write_pdf(tmpdir, "a_new_row")
            done_path = self._write_pdf(tmpdir, "b_done")
            fresh_path = self._write_pdf(tmpdir, "c_fresh")

            new_row = ScanFile(new_path, "fstat:123/abc", 2000)
            new_row.status = ScanFile.NEW
            self.session.add(new_row)
            self._add_done_row(done_path, 9, scan_id=2001)
            self.session.commit()

            ScanService()._do_scan(tmpdir, limit=1)
            self.session.rollback()

            done_row = self.session.query(ScanFile).filter(ScanFile.path == done_path).first()
            self.assertEqual(done_row.scan_id, 2001, "done行不应被本轮重新登记")
            self.assertEqual(done_row.status, ScanFile.IMPORTED)

            fresh_row = self.session.query(ScanFile).filter(ScanFile.path == fresh_path).first()
            new_row = self.session.query(ScanFile).filter(ScanFile.path == new_path).first()
            processed = (1 if fresh_row else 0) + (1 if new_row and new_row.status == ScanFile.READY else 0)
            self.assertEqual(processed, 1, "limit=1时本轮应恰好处理NEW行与全新文件中的一个")

            ScanService()._do_scan(tmpdir, limit=1)
            self.session.rollback()

            fresh_row = self.session.query(ScanFile).filter(ScanFile.path == fresh_path).first()
            new_row = self.session.query(ScanFile).filter(ScanFile.path == new_path).first()
            self.assertIsNotNone(fresh_row, "第二轮应登记并处理剩余的全新文件")
            self.assertIsNotNone(new_row)
            self.assertEqual(fresh_row.status, ScanFile.READY)
            self.assertEqual(new_row.status, ScanFile.READY)

            self._remove_tmpdir_rows(tmpdir)


class TestScanDuplicateDetection(TestWithUserLogin):
    """已入库的PDF/TXT再次扫描应被识别为重复（issue #855）

    do_import() 对PDF/TXT强制使用“佚名”作为作者写入书库，
    但do_scan()的查重逻辑此前使用文件元数据中的原始作者比对，
    两者不一致导致已入库文件永远无法被判定为EXIST，一直显示“可导入”。
    """

    def setUp(self):
        self.session = self.get_app().settings["ScopedSession"]
        self.session.rollback()
        return super().setUp()

    @mock.patch("calibre.db.legacy.LibraryDatabase.get_data_as_dict")
    @mock.patch("calibre.db.legacy.LibraryDatabase.books_with_same_title")
    @mock.patch("calibre.ebooks.metadata.meta.get_metadata")
    def test_pdf_scan_marks_existing_book_as_exist(self, mock_get_metadata, mock_same_title, mock_get_data):
        from calibre.ebooks.metadata.book.base import Metadata

        # PDF文件自身元数据里的作者与入库时强制使用的“佚名”不同
        mi = Metadata("副本", ["某个PDF元数据作者"])
        mi.tags = []
        mi.publisher = None
        mock_get_metadata.return_value = mi

        mock_same_title.return_value = {1}
        mock_get_data.return_value = [{"id": 1, "authors": ["佚名"], "available_formats": "PDF"}]

        with tempfile.TemporaryDirectory() as tmpdir:
            pdf_path = os.path.join(tmpdir, "already_imported.pdf")
            with open(pdf_path, "wb") as f:
                f.write(b"%PDF-1.4 minimal pdf")

            ScanService().do_scan(tmpdir)

            self.session.rollback()
            row = self.session.query(ScanFile).filter(ScanFile.path == pdf_path).first()
            self.assertIsNotNone(row, "应当创建ScanFile记录")
            self.assertEqual(row.status, ScanFile.EXIST, "已入库的PDF重新扫描应标记为EXIST，而不是可导入")
            self.assertEqual(row.book_id, 1)

            self.session.delete(row)
            self.session.commit()
