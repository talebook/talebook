import json
import unittest
import time
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from tornado.testing import AsyncHTTPTestCase
from tornado.web import Application, create_signed_value

from webserver.handlers.book_health import routes
from webserver.models import Reader, user_syncdb
from webserver.services.format_health import (
    clear_preference,
    inspect_book_formats,
    inspect_format_file,
    list_preferences,
    normalize_scenario,
    set_preference,
)


SECRET = "format-health-test-key"


def write_valid_epub(path):
    container = """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""
    opf = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Test</dc:title><dc:language>zh</dc:language></metadata>
<manifest><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/></manifest>
<spine><itemref idref="nav"/></spine>
</package>"""
    nav = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Nav</title></head><body><nav epub:type="toc"><ol><li><a href="nav.xhtml">Start</a></li></ol></nav></body></html>"""
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        archive.writestr("META-INF/container.xml", container)
        archive.writestr("OEBPS/content.opf", opf)
        archive.writestr("OEBPS/nav.xhtml", nav)


class FakeCache:
    def __init__(self, paths):
        self.paths = paths

    def field_for(self, field, book_id):
        if field == "formats":
            return list(self.paths.get(book_id, {}))
        if field == "title":
            return "Health book" if book_id in self.paths else None
        if field == "authors":
            return ["Author"]
        if field == "tags":
            return []
        return None

    def format_abspath(self, book_id, fmt):
        return self.paths.get(book_id, {}).get(fmt)


class FakeLibrary:
    def __init__(self, paths):
        self.new_api = FakeCache(paths)
        self.paths = paths

    def get_data_as_dict(self, ids=None, **kwargs):
        return [{"id": book_id, "title": "Health book", "authors": ["Author"]} for book_id in (ids or []) if book_id in self.paths]


class TestFormatInspection(unittest.TestCase):
    def test_missing_empty_and_corrupt_formats_are_read_only_errors(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing = inspect_format_file("EPUB", root / "missing.epub")
            assert missing["status"] == "missing"
            empty = root / "empty.epub"
            empty.write_bytes(b"")
            assert inspect_format_file("EPUB", empty)["status"] == "error"
            bad = root / "bad.epub"
            bad.write_bytes(b"not a zip")
            report = inspect_format_file("EPUB", bad)
            assert report["status"] == "error"
            assert report["issues"][0]["code"] == "invalid_zip"
            good = root / "good.epub"
            write_valid_epub(good)
            assert inspect_format_file("EPUB", good)["status"] == "ok"
            pdf = root / "book.pdf"
            pdf.write_bytes(b"%PDF-1.7\n")
            assert inspect_format_file("PDF", pdf)["status"] == "ok"
            pdf.write_bytes(b"broken")
            assert inspect_format_file("PDF", pdf)["status"] == "error"

    def test_book_summary_and_preference_round_trip(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            good = root / "good.epub"
            write_valid_epub(good)
            cache = FakeCache({1: {"EPUB": str(good)}})
            health = inspect_book_formats(cache, 1)
            assert health["status"] == "ok" and health["healthy"] is True
            assert health["formats"][0]["format"] == "EPUB"
            engine = create_engine("sqlite://")
            user_syncdb(engine)
            sessions = sessionmaker(bind=engine)
            with sessions.begin() as session:
                session.add(Reader(id=1, username="reader"))
            with sessions() as session:
                row = set_preference(session, 1, 1, "read", "EPUB")
                assert row.scenario == "read"
                assert list_preferences(session, 1, 1, ["EPUB"])[0]["available"] is True
                assert clear_preference(session, 1, 1, "read") is True
                assert list_preferences(session, 1, 1, ["EPUB"]) == []
            assert normalize_scenario("TRANSFER") == "transfer"
            assert normalize_scenario("unknown") is None


class TestFormatHealthHTTP(AsyncHTTPTestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.root = Path(temp)
        self.epub = self.root / "book.epub"
        write_valid_epub(self.epub)
        engine = create_engine(f"sqlite:///{(self.root / 'users.db').as_posix()}")
        self.addCleanup(engine.dispose)
        self.sessions = sessionmaker(bind=engine)
        user_syncdb(engine)
        with self.sessions.begin() as session:
            session.add_all(
                [
                    Reader(id=1, username="owner", email="owner@example.com"),
                    Reader(id=2, username="visitor", email="visitor@example.com"),
                ]
            )
        self.library = FakeLibrary({1: {"EPUB": str(self.epub)}})
        self.enterContext(patch.dict("webserver.handlers.base.CONF", {"installed": True, "INVITE_MODE": False}))
        super().setUp()

    def get_app(self):
        return Application(
            routes(),
            SessionMaker=self.sessions,
            legacy=self.library,
            build_time=0,
            default_cover="",
            cookie_secret=SECRET,
        )

    def call(self, path, *, method="GET", data=None, reader=1):
        headers = {}
        if reader is not None:
            values = {"user_id": str(reader), "lt": str(int(time.time()))}
            headers["Cookie"] = "; ".join(
                f"{key}={create_signed_value(SECRET, key, value).decode()}" for key, value in values.items()
            )
        body = json.dumps(data).encode("utf-8") if data is not None else None
        response = self.fetch(path, method=method, headers=headers, body=body)
        assert response.code == 200
        return json.loads(response.body)

    def test_health_and_preferred_format_endpoints(self):
        health = self.call("/api/book/1/format-health")
        assert health["err"] == "ok"
        assert health["health"]["healthy"] is True
        assert health["preferences"] == []
        assert self.call("/api/book/1/format-health", reader=None)["err"] == "user.need_login"
        assert self.call("/api/book/1/format-health")["err"] == "ok"
        put = self.call("/api/book/1/preferred-format", method="PUT", data={"scenario": "read", "format": "epub"})
        assert put["err"] == "ok"
        assert put["preference"]["format"] == "EPUB"
        assert self.call("/api/book/1/format-health")["preferences"][0]["format"] == "EPUB"
        assert self.call("/api/book/1/format-health", reader=2)["preferences"] == []
        assert self.call("/api/book/1/preferred-format", method="PUT", data={"format": "PDF"})["err"] == "format.not_found"
        assert self.call("/api/book/1/preferred-format", method="PUT", data={"scenario": "x", "format": "EPUB"})["err"] == (
            "params.scenario.invalid"
        )
        assert self.call("/api/book/1/preferred-format?scenario=read", method="DELETE")["removed"] is True
        assert self.call("/api/book/1/format-health")["preferences"] == []
