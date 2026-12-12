#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Tests for book format management endpoints."""

import asyncio
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree

from calibre.customize.ui import get_file_type_metadata
from calibre.ebooks.metadata.book.base import Metadata
from calibre.utils.date import parse_date
from tornado.testing import gen_test

from tests.test_epub_to_cbz import write_comic_epub
from tests.test_main import (
    BID_AZW3,
    BID_EPUB,
    BID_MOBI,
    BID_PDF,
    BID_TXT,
    TestWithAdminUser,
    TestWithUserLogin,
    get_db,
    testdir,
)
from tests.test_main import (
    setUpModule as init,
)
from webserver.handlers.base import BaseHandler
from webserver.models import Item, Message, Reader
from webserver.services.background_service import BackgroundService
from webserver.services.calibre_worker import enable_python_worker
from webserver.services.convert import ConvertService
from webserver.services.file_metadata import FileMetadataError, write_file_metadata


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

    def test_save_meta_updates_epub_contents(self):
        db = self._app.settings["legacy"]
        metadata = Metadata("新书名", ["新作者"])
        metadata.publisher = "测试出版社"
        metadata.tags = ["新标签"]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "epub.epub"
            shutil.copyfile(Path(testdir) / "cases" / "old.epub", path)
            book = {"id": BID_EPUB, "title": metadata.title, "fmt_epub": str(path)}
            with (
                mock.patch.object(BaseHandler, "get_book", return_value=book),
                mock.patch.object(db, "get_metadata", return_value=metadata),
                mock.patch.object(db, "cover", return_value=None),
            ):
                data = self.json(f"/api/book/{BID_EPUB}/savemeta", method="POST", body="fmt=epub")

            self.assertEqual(data["err"], "ok", data)
            self.assertEqual(data["formats"], [{"format": "EPUB", "err": "ok"}])
            with path.open("rb") as stream:
                actual = get_file_type_metadata(stream, "epub")
            self.assertEqual(actual.title, metadata.title)
            self.assertEqual(actual.authors, metadata.authors)
            self.assertEqual(actual.publisher, metadata.publisher)
            self.assertEqual(actual.tags, metadata.tags)

    def isolated_library(self):
        from calibre.db.legacy import LibraryDatabase

        directory = self.enterContext(tempfile.TemporaryDirectory())
        db = LibraryDatabase(directory)
        self.addCleanup(db.close)
        self.enterContext(mock.patch.dict(self.get_app().settings, {"legacy": db}))
        return db

    def test_save_meta_clears_empty_epub_fields_from_library(self):
        db = self.isolated_library()
        metadata = Metadata("Metadata clear regression", ["Author"])
        metadata.tags = ["New Tag"]
        metadata.publisher = "Old publisher"
        metadata.comments = "Old description"
        metadata.series = "Old series"
        metadata.pubdate = parse_date("2024-02-03")
        book_id = db.import_book(metadata, [str(Path(testdir) / "cases" / "old.epub")])
        path = Path(db.format_abspath(book_id, "EPUB", index_is_id=True))
        url = f"/api/book/{book_id}/savemeta"

        first = self.json(url, method="POST", body="fmt=epub")
        self.assertEqual(first["err"], "ok", first)
        with path.open("rb") as stream:
            before = get_file_type_metadata(stream, "epub")
        cleared = {"tags": [], "publisher": None, "comments": None, "series": None}
        for field, value in cleared.items():
            self.assertFalse(before.is_null(field), field)
            db.new_api.set_field(field, {book_id: value})
            self.assertTrue(db.get_metadata(book_id, index_is_id=True).is_null(field), field)

        second = self.json(url, method="POST", body="fmt=epub")
        self.assertEqual(second["err"], "ok", second)
        with path.open("rb") as stream:
            after = get_file_type_metadata(stream, "epub")
        for field in cleared:
            self.assertTrue(after.is_null(field), field)
        self.assertEqual(after.tags, [])

    def test_save_meta_preserves_file_identifiers_when_clearing_epub2_and_epub3(self):
        db = self.isolated_library()
        source_url = "https://example.org/original-publication"
        unique_id = "urn:uuid:86a6285b-fba9-4ddf-82ad-fcd3db3a7df8"

        def assert_source_url(path):
            # Older Calibre EPUB 3 readers do not map a bare HTTPS identifier to
            # "url". Check the actual package entry on both versions.
            with zipfile.ZipFile(path) as archive:
                package = ElementTree.fromstring(archive.read("book.opf"))
            self.assertIn(source_url, [node.text for node in package.findall("./{*}metadata/{*}identifier")])
            return package

        for version in ("2.0", "3.0"):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as directory:
                source = Path(directory) / "identifiers.epub"
                if version == "2.0":
                    series = '<meta name="calibre:series" content="Clearable series"/>'
                    other_collection = ""
                    url_scheme = 'opf:scheme="URL"'
                else:
                    series = '<meta property="belongs-to-collection" id="series">Clearable series</meta>'
                    series += '<meta refines="#series" property="collection-type">series</meta>'
                    other_collection = '<meta property="dcterms:modified">2024-02-03T00:00:00Z</meta>'
                    other_collection += '<meta property="belongs-to-collection" id="set">Keep this set</meta>'
                    other_collection += '<meta refines="#set" property="collection-type">set</meta>'
                    url_scheme = ""
                with zipfile.ZipFile(source, "w") as archive:
                    archive.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
                    archive.writestr(
                        "META-INF/container.xml",
                        '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">'
                        '<rootfiles><rootfile full-path="book.opf" media-type="application/oebps-package+xml"/></rootfiles>'
                        "</rootfiles></container>",
                    )
                    archive.writestr(
                        "book.opf",
                        f'<package xmlns="http://www.idpf.org/2007/opf" xmlns:opf="http://www.idpf.org/2007/opf"'
                        f' xmlns:dc="http://purl.org/dc/elements/1.1/" version="{version}" unique-identifier="pub-id">'
                        f'<metadata><dc:identifier id="pub-id">{unique_id}</dc:identifier>'
                        f"<dc:identifier {url_scheme}>{source_url}</dc:identifier>"
                        "<dc:title>Previous title</dc:title><dc:creator>Author</dc:creator><dc:language>fr</dc:language>"
                        "<dc:subject>Old Tag</dc:subject>"
                        f"{series}{other_collection}</metadata>"
                        '<manifest><item id="text" href="text.xhtml" media-type="application/xhtml+xml"/></manifest>'
                        '<spine><itemref idref="text"/></spine></package>',
                    )
                    archive.writestr("text.xhtml", '<html xmlns="http://www.w3.org/1999/xhtml"><body>Text</body></html>')
                metadata = Metadata(f"Updated title {version}", ["Author"])
                book_id = db.import_book(metadata, [str(source)])
                self.assertEqual(db.get_metadata(book_id, index_is_id=True).get_identifiers(), {})
                path = Path(db.format_abspath(book_id, "EPUB", index_is_id=True))
                with path.open("rb") as stream:
                    before = get_file_type_metadata(stream, "epub")
                assert_source_url(path)
                self.assertEqual(before.tags, ["Old Tag"])
                self.assertEqual(before.series, "Clearable series")

                data = self.json(f"/api/book/{book_id}/savemeta", method="POST", body="fmt=epub")

                self.assertEqual(data["err"], "ok", data)
                with path.open("rb") as stream:
                    after = get_file_type_metadata(stream, "epub")
                self.assertEqual(after.tags, [])
                self.assertIsNone(after.series)
                package = assert_source_url(path)
                publication_id = package.attrib["unique-identifier"]
                self.assertEqual(package.find(f".//{{*}}identifier[@id='{publication_id}']").text, unique_id)
                if version == "3.0":
                    self.assertEqual(package.find(".//{*}meta[@id='set']").text, "Keep this set")
                    self.assertIsNone(package.find(".//{*}meta[@refines='#series']"))

    def test_save_meta_round_trips_azw3_and_pdf(self):
        db = self._app.settings["legacy"]
        for fmt in ("azw3", "pdf"):
            with self.subTest(fmt=fmt), tempfile.TemporaryDirectory() as directory:
                source = next((Path(testdir) / "library").rglob(f"*.{fmt}"))
                path = Path(directory) / source.name
                shutil.copyfile(source, path)
                metadata = Metadata("书名 Title", ["第一作者", "Second Author"])
                book = {"title": metadata.title, f"fmt_{fmt}": str(path)}
                with (
                    mock.patch.object(BaseHandler, "get_book", return_value=book),
                    mock.patch.object(db, "get_metadata", return_value=metadata),
                    mock.patch.object(db, "cover", return_value=None),
                ):
                    data = self.json(f"/api/book/{BID_EPUB}/savemeta", method="POST", body=f"fmt={fmt}")
                self.assertEqual(data["err"], "ok", data)
                with path.open("rb") as stream:
                    actual = get_file_type_metadata(stream, fmt)
                self.assertEqual(actual.title, metadata.title)
                self.assertEqual(actual.authors, metadata.authors)


class TestAdminBookSaveMeta(TestWithAdminUser):
    url = "/api/admin/book/savemeta"

    def test_rejects_non_admin(self):
        with mock.patch.object(Reader, "is_admin", return_value=False):
            data = self.json(self.url, method="POST", body=json.dumps({"idlist": [BID_EPUB]}))
        self.assertEqual(data["err"], "permission.not_admin")

    def test_validates_all_ids_before_writing(self):
        for ids in ("all", [], [BID_EPUB, True], [0], [2**63], list(range(1, 7))):
            with self.subTest(ids=ids), mock.patch.object(BaseHandler, "save_book_meta") as save:
                data = self.json(self.url, method="POST", body=json.dumps({"idlist": ids}))
                self.assertEqual(data["err"], "params.error.idlist")
                save.assert_not_called()

    def test_reports_each_book_and_verifies_written_files(self):
        db = self._app.settings["legacy"]
        metadata = {BID_EPUB: Metadata("第一本", ["甲作者"]), BID_PDF: Metadata("另一本", ["乙作者"])}
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            first, last, external = [directory / name for name in ("first.epub", "last.epub", "external.epub")]
            for path in (first, last, external):
                shutil.copyfile(Path(testdir) / "cases" / "old.epub", path)
            before_external = external.read_bytes()
            books = {
                BID_EPUB: {
                    "title": metadata[BID_EPUB].title,
                    "fmt_epub": str(first),
                    "fmt_azw3": None,
                    "fmt_pdf": str(directory / "missing.pdf"),
                },
                BID_TXT: {"title": "纯文本", "fmt_txt": str(directory / "book.txt")},
                BID_AZW3: {"title": "外部索引", "fmt_epub": str(external)},
                BID_PDF: {"title": metadata[BID_PDF].title, "fmt_epub": str(last)},
            }
            selected = [BID_EPUB, BID_TXT, 99999, BID_AZW3, BID_PDF]
            with (
                mock.patch.object(BaseHandler, "get_book", side_effect=lambda bid, **kwargs: books.get(bid)),
                mock.patch.object(db, "get_metadata", side_effect=lambda bid, **kwargs: metadata[bid]),
                mock.patch.object(db, "cover", return_value=None),
                mock.patch(
                    "webserver.handlers.base.external_index_format_paths",
                    side_effect=lambda session, bid: {"EPUB": str(external)} if bid == BID_AZW3 else {},
                ),
            ):
                data = self.json(self.url, method="POST", body=json.dumps({"idlist": selected}))

            self.assertEqual(data["err"], "ok")
            results = data["results"]
            self.assertEqual([result["id"] for result in results], selected)
            self.assertEqual(
                [result["err"] for result in results],
                ["ok", "format.not_supported", "book.not_found", "external.index.readonly", "ok"],
            )
            self.assertEqual(
                [(result["format"], result["err"]) for result in results[0]["formats"]],
                [("EPUB", "ok"), ("AZW3", "format.not_found"), ("PDF", "format.not_found")],
            )
            self.assertTrue(results[0]["formats"][1]["msg"])
            self.assertTrue(all(result["msg"] for result in results[1:4]))
            self.assertEqual(external.read_bytes(), before_external)
            for bid, path in ((BID_EPUB, first), (BID_PDF, last)):
                with path.open("rb") as stream:
                    actual = get_file_type_metadata(stream, "epub")
                self.assertEqual(actual.title, metadata[bid].title)
                self.assertEqual(actual.authors, metadata[bid].authors)

    @gen_test(timeout=15)
    async def test_slow_save_meta_does_not_block_other_requests(self):
        db = self._app.settings["legacy"]
        started = threading.Event()
        release = threading.Event()

        def slow_worker(*args, **kwargs):
            started.set()
            if not release.wait(10):
                raise TimeoutError("test did not release metadata worker")
            return {"result": {"err": "ok"}}

        with (
            mock.patch.object(BaseHandler, "get_book", return_value={"title": "Slow", "fmt_epub": "slow.epub"}),
            mock.patch.object(db, "get_metadata", return_value=Metadata("Slow", ["Author"])),
            mock.patch.object(db, "cover", return_value=None),
            mock.patch("calibre.utils.ipc.simple_worker.fork_job", side_effect=slow_worker) as worker,
        ):

            def post():
                return self.http_client.fetch(
                    self.get_url(self.url),
                    method="POST",
                    headers={"Content-Type": "application/json"},
                    body=json.dumps({"idlist": [BID_EPUB, BID_EPUB]}),
                    request_timeout=12,
                )

            first, second = post(), post()
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 5))
                response = await self.http_client.fetch(self.get_url("/api/welcome"), request_timeout=3)
                self.assertEqual(response.code, 200)
                self.assertFalse(first.done())
                self.assertFalse(second.done())
                worker.assert_called_once()
            finally:
                release.set()
                responses = await asyncio.gather(first, second)
            self.assertEqual([[item["err"] for item in json.loads(r.body)["results"]] for r in responses], [["ok"], ["ok"]])
            self.assertEqual(worker.call_count, 2)


class TestFileSaveMeta(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory) / "book.epub"
        shutil.copyfile(Path(testdir) / "cases" / "old.epub", self.path)
        self.metadata = Metadata("Updated title", ["Updated author"])
        self.metadata.comments = "New description"
        self.metadata.tags = ["Updated tag"]
        self.metadata.publisher = "New publisher"
        self.metadata.series = "New series"
        self.metadata.pubdate = parse_date("2024-02-03")

    @unittest.skipUnless(sys.platform == "linux", "Linux Calibre startup")
    def test_python_worker_starts_when_calibre_parallel_is_missing(self):
        from calibre.utils.ipc import simple_worker
        from calibre.utils.ipc.launch import Worker

        with (
            mock.patch.object(simple_worker, "Worker", Worker),
            mock.patch.object(
                Worker, "executable", new_callable=mock.PropertyMock, return_value=str(self.path.parent / "calibre-parallel")
            ),
        ):
            enable_python_worker()
            result = simple_worker.fork_job("os", "getpid", no_output=True)
        self.assertIsInstance(result["result"], int)
        self.assertNotEqual(result["result"], os.getpid())

    @unittest.skipUnless(os.name == "nt", "Windows ACLs")
    def test_preserves_windows_owner_and_explicit_acl(self):
        path = str(self.path)
        env = dict(os.environ, TALEBOOK_TEST_ACL_PATH=path)
        read_sddl = [
            "powershell.exe",
            "-NoProfile",
            "-Command",
            "(Get-Acl -LiteralPath $env:TALEBOOK_TEST_ACL_PATH).GetSecurityDescriptorSddlForm('Access,Owner,Group')",
        ]
        subprocess.run(["icacls.exe", path, "/grant", "*S-1-5-32-545:(R)"], check=True, capture_output=True)
        subprocess.run(["icacls.exe", path, "/setintegritylevel", "H"], check=True, capture_output=True)

        def integrity_entry():
            acl = subprocess.check_output(["icacls.exe", path])
            entries = [line.strip() for line in acl.splitlines() if b":(NW)" in line]
            self.assertEqual(len(entries), 1, acl)
            return entries[0]

        integrity_before = integrity_entry()
        for inherit in (True, False):
            with self.subTest(inherit=inherit):
                if not inherit:
                    subprocess.run(["icacls.exe", path, "/inheritance:d"], check=True, capture_output=True)
                before = subprocess.check_output(read_sddl, env=env)
                original = self.path.read_bytes()
                self.metadata.title = f"Updated {inherit}"
                write_file_metadata(self.path, "epub", self.metadata)
                self.assertNotEqual(self.path.read_bytes(), original)
                self.assertEqual(subprocess.check_output(read_sddl, env=env), before)
                self.assertEqual(integrity_entry(), integrity_before)

    @unittest.skipUnless(os.name == "posix", "POSIX permissions")
    def test_preserves_posix_file_owner_group_and_mode(self):
        if os.geteuid() == 0:
            os.chown(self.path, 65534, 65534)
        self.path.chmod(0o640)
        before = self.path.stat()
        write_file_metadata(self.path, "epub", self.metadata)
        after = self.path.stat()
        self.assertEqual(
            (after.st_uid, after.st_gid, stat.S_IMODE(after.st_mode)),
            (before.st_uid, before.st_gid, 0o640),
        )

    def test_keeps_original_when_access_cannot_be_preserved(self):
        before = self.path.read_bytes()
        with (
            mock.patch("webserver.services.file_metadata.preserve_file_access", side_effect=PermissionError),
            self.assertRaises(FileMetadataError),
        ):
            write_file_metadata(self.path, "epub", self.metadata)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_keeps_original_when_written_file_does_not_validate(self):
        before = self.path.read_bytes()
        with mock.patch("calibre.ebooks.metadata.meta.set_metadata"), self.assertRaises(FileMetadataError):
            write_file_metadata(self.path, "epub", self.metadata)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_flags_uncleared_tags_when_other_metadata_matches(self):
        write_file_metadata(self.path, "epub", self.metadata)
        self.metadata.tags = []
        before = self.path.read_bytes()
        with mock.patch("webserver.services.file_metadata._clear_epub_fields"), self.assertRaises(FileMetadataError):
            write_file_metadata(self.path, "epub", self.metadata)
        self.assertEqual(self.path.read_bytes(), before)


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
