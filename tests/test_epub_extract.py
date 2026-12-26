"""HTTP regression coverage for EPUB member extraction security headers."""

import os
import tempfile
import zipfile
from unittest import mock

from tests.test_main import BID_EPUB, TestWithUserLogin
from tests.test_main import setUpModule as init
from webserver.handlers.base import BaseHandler


def setUpModule():
    init()


MALICIOUS_XHTML = b"""<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>evil</title></head>
<body><script>alert(document.domain)</script><p>hello</p></body>
</html>
"""

# 常见 EPUB 章节使用非严格 HTML（未闭合 <br>/<b>、&nbsp; 实体），不能按 XML 严格解析。
NON_STRICT_HTML = b"""<html><body>
<p>line one<br>line two&nbsp;with&nbsp;spaces
<b>unclosed bold
<script>alert(document.domain)</script>
</body></html>
"""


class TestEpubExtractContentType(TestWithUserLogin):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tempdir = tempfile.TemporaryDirectory()
        cls.epub_path = os.path.join(cls.tempdir.name, "malicious.epub")
        members = {
            "mimetype": b"application/epub+zip",
            "META-INF/container.xml": b'<?xml version="1.0"?><container version="1.0" />',
            "OEBPS/content.opf": b'<?xml version="1.0"?><package version="3.0" />',
            "OEBPS/toc.ncx": b'<?xml version="1.0"?><ncx version="2005-1" />',
            "OEBPS/evil.xhtml": MALICIOUS_XHTML,
            "OEBPS/evil.html": MALICIOUS_XHTML,
            "OEBPS/legacy.html": NON_STRICT_HTML,
            "OEBPS/legacy.htm": NON_STRICT_HTML,
            "OEBPS/evil.svg": b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
            "OEBPS/payload.js": b"alert(document.domain)",
            "OEBPS/unknown.bin": b"<script>alert(1)</script>",
            "OEBPS/style.css": b"body { color: #333; }",
            "OEBPS/cover.jpg": b"\xff\xd8\xff\xe0fake-jpeg",
        }
        with zipfile.ZipFile(cls.epub_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for name, data in members.items():
                zf.writestr(name, data)
        cls.members = members

    @classmethod
    def tearDownClass(cls):
        cls.tempdir.cleanup()
        super().tearDownClass()

    def fetch_member(self, member):
        book = {"id": BID_EPUB, "fmt_epub": self.epub_path}
        with mock.patch.object(BaseHandler, "get_book", return_value=book):
            return self.fetch(f"/get/extract/{BID_EPUB}/{member}")

    def assert_sandboxed_document_headers(self, response):
        self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")
        csp = response.headers.get("Content-Security-Policy", "")
        self.assertIn("sandbox", csp)
        self.assertIn("script-src 'none'", csp)
        self.assertNotIn("allow-scripts", csp)

    def test_xml_and_svg_members_are_sandboxed_and_never_returned_as_html(self):
        for member in (
            "OEBPS/evil.xhtml",
            "OEBPS/evil.svg",
            "OEBPS/content.opf",
            "OEBPS/toc.ncx",
            "META-INF/container.xml",
        ):
            with self.subTest(member=member):
                response = self.fetch_member(member)
                self.assertEqual(response.code, 200)
                content_type = response.headers.get("Content-Type", "")
                self.assertNotIn("text/html", content_type.lower())
                self.assert_sandboxed_document_headers(response)
                self.assertEqual(response.body, self.members[member])

    def test_html_members_are_sandboxed_with_scripts_disabled(self):
        for member in ("OEBPS/evil.html", "OEBPS/legacy.html", "OEBPS/legacy.htm"):
            with self.subTest(member=member):
                response = self.fetch_member(member)
                self.assertEqual(response.code, 200)
                self.assertEqual(response.headers.get("Content-Type"), "text/html; charset=utf-8")
                self.assert_sandboxed_document_headers(response)
                self.assertEqual(response.body, self.members[member])

    def test_legacy_non_strict_html_chapters_render_without_xml_parse_error(self):
        for member in ("OEBPS/legacy.html", "OEBPS/legacy.htm"):
            with self.subTest(member=member):
                response = self.fetch_member(member)
                self.assertEqual(response.code, 200)
                # 非严格 HTML 必须继续以 text/html 返回；若返回 application/xhtml+xml，
                # 未闭合 <br>/<b> 与 &nbsp; 会触发浏览器 XML 解析错误。
                self.assertEqual(response.headers.get("Content-Type"), "text/html; charset=utf-8")
                self.assertNotEqual(response.headers.get("Content-Type"), "application/xhtml+xml; charset=utf-8")
                self.assertIn(b"<br>", response.body)
                self.assertIn(b"&nbsp;", response.body)
                self.assert_sandboxed_document_headers(response)

    def test_xhtml_returns_renderable_type_for_legacy_reader_iframes(self):
        response = self.fetch_member("OEBPS/evil.xhtml")
        self.assertEqual(response.headers.get("Content-Type"), "application/xhtml+xml; charset=utf-8")
        self.assertIn(b"<script>alert(document.domain)</script>", response.body)

    def test_script_and_unknown_members_are_not_served_as_html(self):
        for member in ("OEBPS/payload.js", "OEBPS/unknown.bin"):
            with self.subTest(member=member):
                response = self.fetch_member(member)
                self.assertEqual(response.code, 200)
                self.assertEqual(response.headers.get("Content-Type"), "application/octet-stream")
                self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")
                self.assertNotIn("Content-Security-Policy", response.headers)
                self.assertEqual(response.body, self.members[member])

    def test_static_resources_still_accessible_with_safe_types(self):
        expected = {
            "OEBPS/style.css": "text/css; charset=utf-8",
            "OEBPS/cover.jpg": "image/jpeg",
            "META-INF/container.xml": "application/xml; charset=utf-8",
            "OEBPS/content.opf": "application/oebps-package+xml",
            "OEBPS/toc.ncx": "application/x-dtbncx+xml",
        }
        for member, content_type in expected.items():
            with self.subTest(member=member):
                response = self.fetch_member(member)
                self.assertEqual(response.code, 200)
                self.assertEqual(response.headers.get("Content-Type"), content_type)
                self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")
                self.assertEqual(response.body, self.members[member])

    def test_missing_member_still_404(self):
        response = self.fetch_member("OEBPS/not-found.xhtml")
        self.assertEqual(response.code, 404)

    def test_library_epub_chapter_still_served_as_sandboxed_html(self):
        response = self.fetch(f"/get/extract/{BID_EPUB}/index_split_008.html")
        self.assertEqual(response.code, 200)
        self.assertEqual(response.headers.get("Content-Type"), "text/html; charset=utf-8")
        self.assert_sandboxed_document_headers(response)
