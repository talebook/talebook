# -*- coding: utf-8 -*-
"""EPUB 结构修复核心、Provider 与批量后台服务单测（standalone，不依赖 calibre）。"""

import os
import re
import shutil
import tempfile
import unittest
import zipfile
from unittest import mock

from webserver.models import Message
from webserver.plugins.runtime import PluginManifest, ToolInput, contract_violations
from webserver.plugins.runtime.protocol import UpstreamError
from webserver.plugins.tool.epub_repair.provider import PROVIDER
from webserver.plugins.tool.epub_repair.repair_lib import (
    EpubRepairError,
    build_demo_corrupted_epub,
    inspect_epub,
    repair_epub,
)
from webserver.services import AsyncService
from webserver.services import epub_repair as _service_module
from webserver.services.background_service import BackgroundService, BackgroundTask
from webserver.services.epub_repair import EpubRepairService


class FakeMetadata:
    def __init__(self, formats):
        self.formats = list(formats)
        self.title = "Original Title"
        self.authors = ["Original Author"]


class FakeDb:
    """内存版 Calibre 书库接口：真实读写临时 EPUB 文件，便于验证备份与回滚。"""

    def __init__(self, books):
        # books: {book_id: {"formats": [...], "path": ...}}
        self.books = {int(key): dict(value) for key, value in books.items()}
        self.add_format_calls = []

    def all_book_ids(self):
        return list(self.books)

    def has_id(self, book_id):
        try:
            return int(book_id) in self.books
        except (TypeError, ValueError):
            return False

    def get_metadata(self, book_id, index_is_id=False):
        # 与真实 Calibre 保持一致：未知 ID 返回空 Metadata，而不是 None。
        book = self.books.get(book_id)
        if not book:
            return FakeMetadata([])
        return FakeMetadata(book["formats"])

    def format_abspath(self, book_id, fmt, index_is_id=False):
        book = self.books.get(book_id)
        if not book or fmt.upper() != "EPUB":
            return None
        return book["path"]

    def add_format(self, book_id, fmt, handle, index_is_id=False):
        data = handle.read()
        self.add_format_calls.append((book_id, fmt, len(data)))
        path = self.books[book_id]["path"]
        tmp_path = path + ".writing"
        with open(tmp_path, "wb") as output:
            output.write(data)
        os.replace(tmp_path, path)
        return True


class FakeSession:
    def __init__(self):
        self.added = []
        self.commits = 0
        self.closed = 0

    def add(self, item):
        self.added.append(item)

    def commit(self):
        self.commits += 1

    def close(self):
        self.closed += 1


def _read_entries(path):
    with zipfile.ZipFile(path, "r") as source:
        return {info.filename: source.read(info.filename) for info in source.infolist() if not info.is_dir()}


def _replace_entries(src, dst, replacements):
    entries = _read_entries(src)
    entries.update(replacements)
    with zipfile.ZipFile(dst, "w") as target:
        for name, data in entries.items():
            target.writestr(name, data)


class TestRepairLib(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="talebook-epub-repair-unit-")
        self.src = os.path.join(self.dir, "corrupted.epub")
        build_demo_corrupted_epub(self.src)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_detect_reports_all_issue_types_without_modifying_source(self):
        before = open(self.src, "rb").read()
        report = inspect_epub(self.src)
        after = open(self.src, "rb").read()
        self.assertEqual(before, after)
        self.assertTrue(report["ok"])
        self.assertFalse(report["rejected"])
        self.assertTrue(report["can_repair"])
        codes = {issue["code"] for issue in report["issues"]}
        self.assertTrue(
            {"encoding", "missing_manifest_entry", "missing_resource", "broken_toc", "unreferenced_resource", "junk_file"}
            <= codes
        )
        counts = report["counts"]
        self.assertEqual(counts["broken_toc_links"], 3)  # NCX + nav + guide
        self.assertGreaterEqual(counts["missing_manifest_entries"], 1)
        self.assertEqual(counts["missing_resources"], 1)
        self.assertGreaterEqual(counts["unreferenced_resources"], 1)
        self.assertGreaterEqual(counts["junk_files"], 2)
        self.assertGreaterEqual(counts["non_utf8_files"], 3)
        self.assertEqual(report["metadata"]["title"], "测试书")
        self.assertEqual(report["metadata"]["authors"], ["测试作者"])

    def test_repair_fixes_structure_encoding_toc_manifest_and_cleans_files(self):
        out = os.path.join(self.dir, "repaired.epub")
        result = repair_epub(self.src, out)
        self.assertTrue(result["ok"])
        self.assertTrue(result["repaired"])
        self.assertFalse(result["reconverted"])
        self.assertTrue(os.path.isfile(out))
        self.assertGreaterEqual(result["stats"]["converted_encoding"], 3)
        self.assertGreaterEqual(result["stats"]["added_manifest"], 1)
        self.assertEqual(result["stats"]["removed_manifest"], 1)
        self.assertEqual(result["stats"]["fixed_toc"], 2)
        self.assertEqual(result["stats"]["removed_guide"], 1)
        self.assertGreaterEqual(result["stats"]["removed_unreferenced"], 1)
        self.assertGreaterEqual(result["stats"]["removed_junk"], 2)

        post = inspect_epub(out)
        self.assertTrue(post["ok"])
        self.assertEqual(post["issues"], [])
        self.assertEqual(post["metadata"]["title"], "测试书")
        self.assertEqual(post["metadata"]["authors"], ["测试作者"])

        with zipfile.ZipFile(out) as zf:
            names = set(zf.namelist())
            self.assertIn("mimetype", names)
            self.assertEqual(zf.getinfo("mimetype").compress_type, zipfile.ZIP_STORED)
            self.assertNotIn("OEBPS/unused.css", names)
            self.assertNotIn("OEBPS/.DS_Store", names)
            self.assertFalse(any(name.startswith("__MACOSX/") for name in names))
            self.assertIn("OEBPS/ch2.xhtml", names)
            opf = zf.read("OEBPS/content.opf").decode("utf-8")
            self.assertIn('href="ch2.xhtml"', opf)
            self.assertNotIn('href="missing.xhtml"', opf)
            self.assertIn("<dc:title>测试书</dc:title>", opf)
            self.assertIn("<dc:creator>测试作者</dc:creator>", opf)
            self.assertIn('encoding="utf-8"', opf)
            ch1 = zf.read("OEBPS/ch1.xhtml").decode("utf-8")
            self.assertIn("第一章 正文内容保持不变", ch1)
            self.assertIn('encoding="utf-8"', ch1)
            css = zf.read("OEBPS/style.css").decode("utf-8")
            self.assertIn('charset "utf-8"', css)
            ncx = zf.read("OEBPS/toc.ncx").decode("utf-8")
            self.assertNotIn("missing.xhtml", ncx)
            self.assertIn("第一章", ncx)
            self.assertIn("第二章", ncx)
            nav = zf.read("OEBPS/nav.xhtml").decode("utf-8")
            self.assertNotIn('href="missing.xhtml"', nav)
            self.assertIn("缺失", nav)
            self.assertIn("第一章", nav)

    def test_repair_is_idempotent_on_clean_epub(self):
        out = os.path.join(self.dir, "repaired.epub")
        repair_epub(self.src, out)
        out2 = os.path.join(self.dir, "repaired-again.epub")
        result = repair_epub(out, out2)
        self.assertTrue(result["ok"])
        self.assertEqual(result["issues_before"], [])
        self.assertEqual(inspect_epub(out2)["issues"], [])

    def test_encrypted_epub_is_rejected_even_with_force_reconvert(self):
        encrypted = os.path.join(self.dir, "encrypted.epub")
        build_demo_corrupted_epub(encrypted, encrypted=True)
        report = inspect_epub(encrypted)
        self.assertTrue(report["rejected"])
        self.assertEqual(report["reject_code"], "encrypted")
        self.assertIn("加密", report["message"])
        with self.assertRaises(EpubRepairError) as ctx:
            repair_epub(encrypted, os.path.join(self.dir, "out.epub"), force_reconvert=True)
        self.assertEqual(ctx.exception.code, "encrypted")
        self.assertFalse(os.path.exists(os.path.join(self.dir, "out.epub")))

    def test_fixed_layout_epub_is_rejected_even_with_force_reconvert(self):
        fixed = os.path.join(self.dir, "fixed.epub")
        build_demo_corrupted_epub(fixed, fixed_layout=True)
        report = inspect_epub(fixed)
        self.assertTrue(report["rejected"])
        self.assertEqual(report["reject_code"], "fixed_layout")
        self.assertIn("固定版式", report["message"])
        with self.assertRaises(EpubRepairError) as ctx:
            repair_epub(fixed, os.path.join(self.dir, "out.epub"), force_reconvert=True)
        self.assertEqual(ctx.exception.code, "fixed_layout")

    def test_invalid_zip_is_rejected_and_can_force_reconvert(self):
        broken = os.path.join(self.dir, "broken.epub")
        with open(broken, "wb") as handle:
            handle.write(b"not a zip")
        report = inspect_epub(broken)
        self.assertTrue(report["rejected"])
        self.assertEqual(report["reject_code"], "invalid_zip")
        self.assertTrue(report["needs_reconvert"])
        with self.assertRaises(EpubRepairError) as ctx:
            repair_epub(broken, os.path.join(self.dir, "out.epub"))
        self.assertEqual(ctx.exception.code, "invalid_zip")

        valid_fixture = self.src
        reconverted_calls = []

        def fake_reconverter(src, dst):
            reconverted_calls.append((src, dst))
            with open(valid_fixture, "rb") as handle:
                data = handle.read()
            with open(dst, "wb") as handle:
                handle.write(data)

        out = os.path.join(self.dir, "reconverted.epub")
        # 强制重转后的输出是仍带问题的夹具，但结构可修复场景由下一步验证；这里验证转换调用与后续检测成功。
        result = repair_epub(broken, out, force_reconvert=True, reconverter=fake_reconverter)
        self.assertTrue(result["reconverted"])
        self.assertEqual(len(reconverted_calls), 1)
        self.assertTrue(os.path.isfile(out))

    def test_missing_container_uses_force_reconvert_fallback(self):
        no_container = os.path.join(self.dir, "no-container.epub")
        build_demo_corrupted_epub(no_container, broken_container=True)
        report = inspect_epub(no_container)
        self.assertTrue(report["needs_reconvert"])
        self.assertFalse(report["can_repair"])
        with self.assertRaises(EpubRepairError) as ctx:
            repair_epub(no_container, os.path.join(self.dir, "out.epub"))
        self.assertEqual(ctx.exception.code, "needs_reconvert")

        clean_fixture = os.path.join(self.dir, "clean.epub")
        source = os.path.join(self.dir, "source.epub")
        build_demo_corrupted_epub(source)
        repair_epub(source, clean_fixture)

        def fake_reconverter(_src, dst):
            shutil.copyfile(clean_fixture, dst)

        out = os.path.join(self.dir, "fallback.epub")
        result = repair_epub(no_container, out, force_reconvert=True, reconverter=fake_reconverter)
        self.assertTrue(result["reconverted"])
        self.assertEqual(result["post_check"]["issues"], [])
        self.assertEqual(inspect_epub(out)["metadata"]["title"], "测试书")

    def test_missing_epub_entry_fails_gracefully(self):
        with self.assertRaises(EpubRepairError):
            repair_epub(os.path.join(self.dir, "nope.epub"), os.path.join(self.dir, "out.epub"))

    def test_missing_manifest_and_spine_are_severe_and_do_not_delete_chapters(self):
        opf = (
            '<?xml version="1.0" encoding="gb18030"?>'
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            "<dc:title>测试书</dc:title><dc:creator>测试作者</dc:creator><dc:language>zh</dc:language>"
            "</metadata></package>"
        )
        severe = os.path.join(self.dir, "missing-manifest-spine.epub")
        _replace_entries(self.src, severe, {"OEBPS/content.opf": opf.encode("gb18030")})
        report = inspect_epub(severe)
        self.assertTrue(report["ok"])
        self.assertFalse(report["rejected"])
        self.assertTrue(report["needs_reconvert"])
        self.assertFalse(report["can_repair"])
        codes = {issue["code"] for issue in report["issues"]}
        self.assertIn("missing_manifest", codes)
        self.assertIn("missing_spine", codes)
        self.assertIn("manifest", report["message"])
        self.assertIn("spine", report["message"])
        unreferenced = {issue["path"] for issue in report["issues"] if issue["code"] == "unreferenced_resource"}
        self.assertFalse({path for path in unreferenced if path.lower().endswith((".xhtml", ".html", ".htm"))})
        out = os.path.join(self.dir, "out.epub")
        with self.assertRaises(EpubRepairError) as ctx:
            repair_epub(severe, out)
        self.assertEqual(ctx.exception.code, "needs_reconvert")
        self.assertIn("强制重转", str(ctx.exception))
        self.assertFalse(os.path.exists(out))

        clean_fixture = os.path.join(self.dir, "clean-fallback.epub")
        source = os.path.join(self.dir, "fallback-source.epub")
        build_demo_corrupted_epub(source)
        repair_epub(source, clean_fixture)

        def fake_reconverter(_src, dst):
            shutil.copyfile(clean_fixture, dst)

        fallback_out = os.path.join(self.dir, "reconverted.epub")
        result = repair_epub(severe, fallback_out, force_reconvert=True, reconverter=fake_reconverter)
        self.assertTrue(result["reconverted"])
        self.assertTrue(result["post_check"]["ok"])
        with zipfile.ZipFile(fallback_out) as zf:
            names = set(zf.namelist())
        self.assertIn("OEBPS/ch1.xhtml", names)
        self.assertIn("OEBPS/ch2.xhtml", names)

    def test_empty_spine_is_severe_and_content_documents_are_never_deleted(self):
        entries = _read_entries(self.src)
        opf = entries["OEBPS/content.opf"].decode("gb18030")
        opf = opf.replace('<spine toc="ncx"><itemref idref="c1"/></spine>', '<spine toc="ncx"></spine>')
        entries["OEBPS/content.opf"] = opf.encode("gb18030")
        for path in ("OEBPS/orphan.html", "OEBPS/orphan.htm", "OEBPS/orphan.xhtml"):
            entries[path] = b"<html><body><p>unregistered chapter</p></body></html>"
        fixture = os.path.join(self.dir, "empty-spine.epub")
        with zipfile.ZipFile(fixture, "w") as zf:
            for name, data in entries.items():
                zf.writestr(name, data)
        report = inspect_epub(fixture)
        self.assertTrue(report["needs_reconvert"])
        self.assertFalse(report["can_repair"])
        codes = {issue["code"] for issue in report["issues"]}
        self.assertIn("missing_spine", codes)
        self.assertNotIn("missing_manifest", codes)
        unreferenced = {issue["path"] for issue in report["issues"] if issue["code"] == "unreferenced_resource"}
        self.assertFalse({path for path in unreferenced if path.lower().endswith((".xhtml", ".html", ".htm"))})
        out = os.path.join(self.dir, "empty-spine-out.epub")
        with self.assertRaises(EpubRepairError) as ctx:
            repair_epub(fixture, out)
        self.assertEqual(ctx.exception.code, "needs_reconvert")
        self.assertFalse(os.path.exists(out))

    def test_inline_style_srcset_and_embedded_css_references_are_preserved(self):
        entries = _read_entries(self.src)
        ch1 = entries["OEBPS/ch1.xhtml"].decode("gb18030")
        ch1 = ch1.replace(
            "</body>",
            '<div style="background-image:url(images/inline.png)">'
            '<img srcset="images/src-1x.png 1x, images/src-2x.png 2x" alt=""/></div>'
            "<style>.cover { background: url(images/from-style-block.png); }</style></body>",
        )
        entries["OEBPS/ch1.xhtml"] = ch1.encode("gb18030")
        style = entries["OEBPS/style.css"].decode("gb18030")
        style += '\n@import "theme.css";\n.cover { background: url("images/from-css.png"); }\n'
        entries["OEBPS/style.css"] = style.encode("gb18030")
        entries["OEBPS/theme.css"] = b".theme { color: #333; }\n"
        image_names = ("inline.png", "src-1x.png", "src-2x.png", "from-css.png", "from-style-block.png")
        for name in image_names:
            entries["OEBPS/images/" + name] = b"\x89PNG\r\n\x1a\n" + name.encode("ascii")
        fixture = os.path.join(self.dir, "rich-refs.epub")
        with zipfile.ZipFile(fixture, "w") as zf:
            for name, data in entries.items():
                zf.writestr(name, data)

        out = os.path.join(self.dir, "rich-refs-fixed.epub")
        result = repair_epub(fixture, out)
        self.assertTrue(result["repaired"])
        with zipfile.ZipFile(out) as zf:
            names = set(zf.namelist())
            opf = zf.read("OEBPS/content.opf").decode("utf-8")
        for name in image_names:
            self.assertIn("OEBPS/images/" + name, names)
            self.assertIn('href="images/%s"' % name, opf)
        self.assertIn("OEBPS/theme.css", names)
        self.assertIn('href="theme.css"', opf)
        self.assertNotIn("OEBPS/unused.css", names)
        self.assertEqual(inspect_epub(out)["issues"], [])

    def test_scripted_epub_conservatively_keeps_unreferenced_resources(self):
        entries = _read_entries(self.src)
        opf = entries["OEBPS/content.opf"].decode("gb18030")
        opf = opf.replace(
            "</manifest>",
            '<item id="appjs" href="app.js" media-type="application/javascript"/></manifest>',
        )
        entries["OEBPS/content.opf"] = opf.encode("gb18030")
        entries["OEBPS/app.js"] = (
            b'var base = "images/"; var name = chapter; img.src = base + name + ".png";\n'
            b'var fixedRef = "images/js-static.png";\n'
        )
        entries["OEBPS/images/dynamic.png"] = b"\x89PNG\r\n\x1a\nnav\n"
        entries["OEBPS/images/js-static.png"] = b"\x89PNG\r\n\x1a\nstatic\n"
        scripted = os.path.join(self.dir, "scripted.epub")
        with zipfile.ZipFile(scripted, "w") as zf:
            for name, data in entries.items():
                zf.writestr(name, data)
        out = os.path.join(self.dir, "scripted-fixed.epub")
        result = repair_epub(scripted, out)
        self.assertTrue(result["repaired"])
        with zipfile.ZipFile(out) as zf:
            names = set(zf.namelist())
            opf = zf.read("OEBPS/content.opf").decode("utf-8")
        self.assertIn("OEBPS/app.js", names)
        self.assertIn("OEBPS/images/dynamic.png", names)
        self.assertIn("OEBPS/images/js-static.png", names)
        self.assertIn('href="images/js-static.png"', opf)
        self.assertEqual(inspect_epub(out)["issues"], [])

    def test_inline_scripted_epub_conservatively_keeps_unreferenced_resources(self):
        scripted = os.path.join(self.dir, "inline-scripted.epub")
        entries = _read_entries(self.src)
        ch1 = entries["OEBPS/ch1.xhtml"].decode("gb18030")
        ch1 = ch1.replace(
            "</body>",
            '<script>var base = "images/"; var name = chapter; img.src = base + name + ".png";</script></body>',
        )
        entries["OEBPS/ch1.xhtml"] = ch1.encode("gb18030")
        entries["OEBPS/images/inline-dynamic.png"] = b"\x89PNG\r\n\x1a\nnav\n"
        with zipfile.ZipFile(scripted, "w") as zf:
            for name, data in entries.items():
                zf.writestr(name, data)
        out = os.path.join(self.dir, "inline-scripted-fixed.epub")
        result = repair_epub(scripted, out)
        self.assertTrue(result["repaired"])
        with zipfile.ZipFile(out) as zf:
            names = set(zf.namelist())
        self.assertIn("OEBPS/images/inline-dynamic.png", names)
        self.assertIn("OEBPS/unused.css", names)
        self.assertEqual(inspect_epub(out)["issues"], [])

    def test_dangling_spine_toc_is_removed_and_post_check_clean(self):
        fixture = os.path.join(self.dir, "dangling-spine-toc.epub")
        entries = _read_entries(self.src)
        opf = entries["OEBPS/content.opf"].decode("gb18030")
        opf = opf.replace('href="toc.ncx"', 'href="missing.ncx"')
        entries["OEBPS/content.opf"] = opf.encode("gb18030")
        with zipfile.ZipFile(fixture, "w") as zf:
            for name, data in entries.items():
                zf.writestr(name, data)
        report = inspect_epub(fixture)
        self.assertIn("broken_spine_toc", {issue["code"] for issue in report["issues"]})

        out = os.path.join(self.dir, "dangling-spine-toc-fixed.epub")
        result = repair_epub(fixture, out)
        self.assertEqual(result["stats"]["fixed_spine_toc"], 1)
        with zipfile.ZipFile(out) as zf:
            opf_out = zf.read("OEBPS/content.opf").decode("utf-8")
        self.assertIsNone(re.search(r"<spine\b[^>]*\btoc\s*=", opf_out, re.IGNORECASE))
        self.assertEqual(inspect_epub(out)["issues"], [])

    def test_second_force_reconvert_preserves_reconvert_unavailable_code(self):
        entries = _read_entries(self.src)
        opf = entries["OEBPS/content.opf"].decode("gb18030")
        # 初始检测时章节指向的 .DS_Store 尚存在；清理垃圾文件后 spine 才暴露缺失，进入第二段重转分支。
        opf = opf.replace('href="ch1.xhtml"', 'href=".DS_Store"', 1)
        entries["OEBPS/content.opf"] = opf.encode("gb18030")
        fixture = os.path.join(self.dir, "needs-reconvert-after-cleanup.epub")
        with zipfile.ZipFile(fixture, "w") as zf:
            for name, data in entries.items():
                zf.writestr(name, data)
        report = inspect_epub(fixture)
        self.assertFalse(report["rejected"])
        self.assertFalse(report["needs_reconvert"])
        self.assertTrue(report["can_repair"])
        out = os.path.join(self.dir, "second-reconvert-out.epub")
        with mock.patch("webserver.plugins.tool.epub_repair.repair_lib.shutil.which", return_value=None):
            with self.assertRaises(EpubRepairError) as ctx:
                repair_epub(fixture, out, force_reconvert=True)
        self.assertEqual(ctx.exception.code, "reconvert_unavailable")
        self.assertFalse(os.path.exists(out))

    def test_font_obfuscation_only_is_allowed_but_content_encryption_is_rejected(self):
        font_cases = (
            ("http://www.idpf.org/2008/embedding", "OEBPS/fonts/body.ttf"),
            ("http://ns.adobe.com/pdf/enc#RC", "OEBPS/fonts/body.otf"),
            ("http://www.idpf.org/2008/embedding", "OEBPS/fonts/body.woff"),
            ("http://ns.adobe.com/pdf/enc#RC", "OEBPS/fonts/body.woff2"),
        )
        for index, (algorithm, target) in enumerate(font_cases):
            encryption = (
                '<?xml version="1.0" encoding="utf-8"?>'
                '<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container" '
                'xmlns:enc="http://www.w3.org/2001/04/xmlenc#">'
                '<enc:EncryptedData><enc:EncryptionMethod Algorithm="%s"/>'
                '<enc:CipherData><enc:CipherReference URI="%s"/></enc:CipherData>'
                "</enc:EncryptedData></encryption>"
            ) % (algorithm, target)
            font_fixture = os.path.join(self.dir, "font-obfuscated-%d.epub" % index)
            _replace_entries(self.src, font_fixture, {"META-INF/encryption.xml": encryption.encode("utf-8")})
            report = inspect_epub(font_fixture)
            self.assertFalse(report["rejected"], target)
            self.assertTrue(report["can_repair"], target)
            if index == 0:
                out = os.path.join(self.dir, "font-obfuscated-fixed.epub")
                result = repair_epub(font_fixture, out)
                self.assertTrue(result["repaired"])
                self.assertEqual(inspect_epub(out)["issues"], [])

        # manifest 声明 media-type 为 font/* 时，即使扩展名不是常见字体后缀也视为字体混淆。
        entries = _read_entries(self.src)
        opf = entries["OEBPS/content.opf"].decode("gb18030")
        opf = opf.replace(
            '<item id="missing" href="missing.xhtml" media-type="application/xhtml+xml"/>',
            '<item id="missing" href="missing.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="font" href="fonts/body.fnt" media-type="font/ttf"/>',
        )
        entries["OEBPS/content.opf"] = opf.encode("gb18030")
        entries["OEBPS/fonts/body.fnt"] = b"font-data"
        encryption = (
            b'<?xml version="1.0" encoding="utf-8"?>'
            b'<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            b'<EncryptedData><EncryptionMethod Algorithm="http://www.idpf.org/2008/embedding"/>'
            b'<CipherData><CipherReference URI="OEBPS/fonts/body.fnt"/></CipherData>'
            b"</EncryptedData></encryption>"
        )
        entries["META-INF/encryption.xml"] = encryption
        font_media_fixture = os.path.join(self.dir, "font-media-type.epub")
        with zipfile.ZipFile(font_media_fixture, "w") as zf:
            for name, data in entries.items():
                zf.writestr(name, data)
        report = inspect_epub(font_media_fixture)
        self.assertFalse(report["rejected"])
        self.assertTrue(report["can_repair"])

        content_encrypted = os.path.join(self.dir, "content-encrypted.epub")
        content_encryption = (
            b'<?xml version="1.0" encoding="utf-8"?>'
            b'<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            b'<EncryptedData><EncryptionMethod Algorithm="http://www.w3.org/2001/04/xmlenc#aes256-cbc"/>'
            b"</EncryptedData></encryption>"
        )
        _replace_entries(self.src, content_encrypted, {"META-INF/encryption.xml": content_encryption})
        report = inspect_epub(content_encrypted)
        self.assertTrue(report["rejected"])
        self.assertEqual(report["reject_code"], "encrypted")
        self.assertIn("加密", report["message"])
        out = os.path.join(self.dir, "content-encrypted-out.epub")
        with self.assertRaises(EpubRepairError) as ctx:
            repair_epub(content_encrypted, out, force_reconvert=True)
        self.assertEqual(ctx.exception.code, "encrypted")
        self.assertFalse(os.path.exists(out))

        rejected_cases = {
            "rights.xml": {"META-INF/rights.xml": b"<rights/>"},
            "malformed-encryption.xml": {"META-INF/encryption.xml": b"<encryption"},
            "missing-algorithm": {
                "META-INF/encryption.xml": (
                    b'<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><EncryptedData/></encryption>'
                )
            },
            "font-algorithm-without-cipher-reference": {
                "META-INF/encryption.xml": (
                    b'<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                    b'<EncryptedData><EncryptionMethod Algorithm="http://www.idpf.org/2008/embedding"/>'
                    b"</EncryptedData></encryption>"
                )
            },
            "font-algorithm-targets-chapter": {
                "META-INF/encryption.xml": (
                    b'<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                    b'<EncryptedData><EncryptionMethod Algorithm="http://www.idpf.org/2008/embedding"/>'
                    b'<CipherData><CipherReference URI="OEBPS/ch1.xhtml"/></CipherData>'
                    b"</EncryptedData></encryption>"
                )
            },
            "font-algorithm-targets-external-uri": {
                "META-INF/encryption.xml": (
                    b'<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                    b'<EncryptedData><EncryptionMethod Algorithm="http://www.idpf.org/2008/embedding"/>'
                    b'<CipherData><CipherReference URI="https://example.com/body.ttf"/></CipherData>'
                    b"</EncryptedData></encryption>"
                )
            },
            "mixed-font-and-content-encryption": {
                "META-INF/encryption.xml": (
                    b'<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                    b'<EncryptedData><EncryptionMethod Algorithm="http://ns.adobe.com/pdf/enc#RC"/>'
                    b'<CipherData><CipherReference URI="OEBPS/fonts/body.otf"/></CipherData></EncryptedData>'
                    b'<EncryptedData><EncryptionMethod Algorithm="http://www.w3.org/2001/04/xmlenc#aes256-cbc"/>'
                    b'<CipherData><CipherReference URI="OEBPS/ch1.xhtml"/></CipherData></EncryptedData>'
                    b"</encryption>"
                )
            },
        }
        for label, replacements in rejected_cases.items():
            fixture = os.path.join(self.dir, "%s.epub" % label)
            _replace_entries(self.src, fixture, replacements)
            report = inspect_epub(fixture)
            self.assertTrue(report["rejected"], label)
            self.assertEqual(report["reject_code"], "encrypted", label)
            self.assertFalse(report["can_repair"], label)
            out = os.path.join(self.dir, "%s-out.epub" % label)
            with self.assertRaises(EpubRepairError, msg=label) as ctx:
                repair_epub(fixture, out, force_reconvert=True)
            self.assertEqual(ctx.exception.code, "encrypted", label)
            self.assertFalse(os.path.exists(out), label)


class TestProvider(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="talebook-epub-repair-provider-")
        self.src = os.path.join(self.dir, "src.epub")
        build_demo_corrupted_epub(self.src)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_manifest_and_admin_only_contract(self):
        manifest = PluginManifest.validate(PROVIDER.manifest)
        self.assertEqual(manifest.raw["id"], "talebook.tool.epub-repair")
        self.assertEqual(manifest.raw["capabilities"], ["integrations.tool"])
        self.assertEqual(contract_violations(PROVIDER, manifest), [])
        self.assertTrue(PROVIDER.admin_only)
        self.assertEqual(set(PROVIDER.supported_formats), {"EPUB"})
        self.assertEqual(set(PROVIDER.output_modes), {"new", "overwrite"})
        self.assertIn("force_reconvert_available", PROVIDER.describe())

    def test_preview_returns_detection_report(self):
        report = PROVIDER.preview(ToolInput.from_dict({"path": self.src, "format": "EPUB"}), {})
        self.assertTrue(report["ok"])
        self.assertGreater(len(report["issues"]), 0)
        self.assertEqual(report["metadata"]["title"], "测试书")

    def test_apply_repairs_to_output_and_keeps_metadata(self):
        out_dir = os.path.join(self.dir, "out")
        os.makedirs(out_dir)
        output = PROVIDER.apply(ToolInput.from_dict({"path": self.src, "format": "EPUB"}), out_dir, {})
        self.assertEqual(output["format"], "EPUB")
        self.assertTrue(output["repaired"])
        self.assertTrue(os.path.isfile(output["path"]))
        self.assertEqual(output["report"]["metadata"]["title"], "测试书")
        self.assertEqual(inspect_epub(output["path"])["issues"], [])
        self.assertIn("report", output)

    def test_apply_rejects_encrypted_with_clear_error(self):
        encrypted = os.path.join(self.dir, "encrypted.epub")
        build_demo_corrupted_epub(encrypted, encrypted=True)
        out_dir = os.path.join(self.dir, "out-enc")
        os.makedirs(out_dir)
        with self.assertRaises(UpstreamError) as ctx:
            PROVIDER.apply(ToolInput.from_dict({"path": encrypted, "format": "EPUB"}), out_dir, {})
        self.assertIn("加密", str(ctx.exception))

    def test_apply_rejects_bad_inputs(self):
        with self.assertRaises(UpstreamError):
            PROVIDER.apply(ToolInput.from_dict({"path": self.src, "format": "TXT"}), self.dir, {})
        with self.assertRaises(UpstreamError):
            PROVIDER.apply(ToolInput.from_dict({"path": os.path.join(self.dir, "none.epub"), "format": "EPUB"}), self.dir, {})
        with self.assertRaises(UpstreamError):
            PROVIDER.apply(ToolInput.from_dict({"path": self.src, "format": "EPUB"}), "", {})


class TestBatchService(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="talebook-epub-repair-batch-")
        # AsyncService 的线程本地 session 为类级共享：先清理前序测试模块残留的 session，避免通知写入旧 session。
        AsyncService().close_session()
        self._previous_async_db = AsyncService().db
        self._previous_async_session_maker = AsyncService().session_maker
        self.service = EpubRepairService()
        self.service.is_running = False
        self.service.task_id = None
        self.service.mode = "detect"
        self.service.save_mode = "overwrite"
        self.service.force_reconvert = False
        self.service.total = 0
        self.service.checked = 0
        self.service.repaired = 0
        self.service.skipped = 0
        self.service.clean = 0
        self.service.detected = 0
        self.service.failed = 0
        self.service.rejected = 0
        self.service.issues = 0
        self.service.errors = []
        self.service.backups = []
        self.service.new_book_ids = []
        self.service.last_message = ""
        self.session = FakeSession()
        self.book1 = os.path.join(self.dir, "book1.epub")
        build_demo_corrupted_epub(self.book1)
        self.clean_book = os.path.join(self.dir, "clean.epub")
        source = os.path.join(self.dir, "source.epub")
        build_demo_corrupted_epub(source)
        repair_epub(source, self.clean_book)
        self.encrypted = os.path.join(self.dir, "encrypted.epub")
        build_demo_corrupted_epub(self.encrypted, encrypted=True)
        self.fake_db = FakeDb(
            {
                1: {"formats": ["EPUB", "TXT"], "path": self.book1},
                2: {"formats": ["EPUB"], "path": self.clean_book},
                3: {"formats": ["TXT"], "path": self.encrypted},
                4: {"formats": ["EPUB"], "path": self.encrypted},
            }
        )
        AsyncService().setup(self.fake_db, lambda: self.session)
        self.async_patch = mock.patch.object(AsyncService, "async_mode", return_value=False)
        self.async_patch.start()
        self.backup_dir = os.path.join(self.dir, "backups")
        os.makedirs(self.backup_dir, exist_ok=True)
        self.backup_patch = mock.patch.object(EpubRepairService, "_backup_dir", return_value=self.backup_dir)
        self.backup_patch.start()
        self.background = BackgroundService()
        self.created_task_ids = []

    def tearDown(self):
        self.backup_patch.stop()
        self.async_patch.stop()
        for task_id in self.created_task_ids:
            self.background._tasks.pop(task_id, None)
        self.service.task_id = None
        self.service.close_session()
        # 恢复其他测试模块依赖的全局 Calibre 书库配置，避免单测把 AsyncService.db 置空。
        AsyncService().setup(self._previous_async_db, self._previous_async_session_maker)
        shutil.rmtree(self.dir, ignore_errors=True)

    def _track_task(self):
        task_id = self.service.status().get("task_id")
        if task_id:
            self.created_task_ids.append(task_id)
        return task_id

    def _messages(self):
        return [item for item in self.session.added if isinstance(item, Message)]

    def test_detect_mode_reports_issues_and_rejections_without_writing(self):
        before = open(self.book1, "rb").read()
        self.service.start(1, "detect", [1, 2, 3, 4], "overwrite", False)
        task_id = self._track_task()
        status = self.service.status()
        self.assertFalse(status["is_running"])
        self.assertEqual(status["checked"], 4)
        self.assertEqual(status["detected"], 1)
        self.assertEqual(status["clean"], 1)
        self.assertEqual(status["skipped"], 1)  # book 3 has no EPUB
        self.assertEqual(status["rejected"], 1)  # book 4 encrypted
        self.assertGreater(status["issues"], 0)
        self.assertEqual(open(self.book1, "rb").read(), before)
        self.assertEqual(len(self.fake_db.add_format_calls), 0)
        errors = status["errors"]
        self.assertEqual(errors[0]["book_id"], 4)
        self.assertEqual(errors[0]["code"], "encrypted")
        task = self.background.get_task(task_id)
        self.assertEqual(task["status"], BackgroundTask.STATUS_COMPLETED)
        self.assertEqual(task["progress"], 100)
        messages = self._messages()
        self.assertEqual(messages[0].status, "success")
        self.assertIn("任务已启动", messages[0].data["message"])
        self.assertEqual(messages[-1].status, "warning")
        self.assertIn("EPUB 结构检测完成", messages[-1].data["message"])
        self.assertIn("检查 4 本书", messages[-1].data["message"])

    def test_repair_overwrite_creates_backup_and_repairs_file(self):
        original = open(self.book1, "rb").read()
        self.service.start(1, "repair", [1, 2], "overwrite", False)
        task_id = self._track_task()
        status = self.service.status()
        self.assertEqual(status["checked"], 2)
        self.assertEqual(status["repaired"], 1)
        self.assertEqual(status["clean"], 1)
        self.assertEqual(status["failed"], 0)
        self.assertEqual(len(status["backups"]), 1)
        backup_path = status["backups"][0]["backup_path"]
        self.assertTrue(os.path.isfile(backup_path))
        self.assertEqual(open(backup_path, "rb").read(), original)
        self.assertNotEqual(open(self.book1, "rb").read(), original)
        self.assertEqual(inspect_epub(self.book1)["issues"], [])
        self.assertEqual(len(self.fake_db.add_format_calls), 1)
        task = self.background.get_task(task_id)
        self.assertEqual(task["status"], BackgroundTask.STATUS_COMPLETED)
        self.assertEqual(task["progress_data"]["repaired"], 1)
        self.assertEqual(task["progress_data"]["save_mode"], "overwrite")
        messages = self._messages()
        self.assertEqual(messages[-1].status, "success")
        self.assertIn("EPUB 结构修复完成", messages[-1].data["message"])
        self.assertIn("修复 1 本", messages[-1].data["message"])

    def test_repair_encrypted_or_fixed_layout_is_reported_and_untouched(self):
        fixed = os.path.join(self.dir, "fixed.epub")
        build_demo_corrupted_epub(fixed, fixed_layout=True)
        self.fake_db.books[5] = {"formats": ["EPUB"], "path": fixed}
        encrypted_before = open(self.encrypted, "rb").read()
        fixed_before = open(fixed, "rb").read()
        self.service.start(1, "repair", [4, 5], "overwrite", False)
        self._track_task()
        status = self.service.status()
        self.assertEqual(status["checked"], 2)
        self.assertEqual(status["rejected"], 2)
        self.assertEqual(status["repaired"], 0)
        self.assertEqual(status["failed"], 0)
        self.assertEqual([item["code"] for item in status["errors"]], ["encrypted", "fixed_layout"])
        self.assertEqual(open(self.encrypted, "rb").read(), encrypted_before)
        self.assertEqual(open(fixed, "rb").read(), fixed_before)
        self.assertEqual(len(self.fake_db.add_format_calls), 0)
        self.assertEqual(status["backups"], [])

    def test_repair_save_as_new_book_keeps_original(self):
        original = open(self.book1, "rb").read()
        captured = {}

        def fake_import(db, session, src_book_id, out_path, **kwargs):
            captured["src_book_id"] = src_book_id
            captured["out_path"] = out_path
            captured["kwargs"] = kwargs
            captured["bytes"] = open(out_path, "rb").read()
            return 9001

        with mock.patch.object(_service_module, "import_as_new_book", side_effect=fake_import):
            self.service.start(7, "repair", [1], "new", False)
        task_id = self._track_task()
        status = self.service.status()
        self.assertEqual(status["repaired"], 1)
        self.assertEqual(status["new_book_ids"], [9001])
        self.assertEqual(status["backups"], [])
        self.assertEqual(open(self.book1, "rb").read(), original)
        self.assertEqual(captured["src_book_id"], 1)
        self.assertEqual(captured["kwargs"]["title_suffix"], "（结构修复版）")
        self.assertEqual(captured["kwargs"]["collector_id"], 7)
        self.assertEqual(len(self.fake_db.add_format_calls), 0)
        imported = os.path.join(self.dir, "imported.epub")
        with open(imported, "wb") as handle:
            handle.write(captured["bytes"])
        self.assertEqual(inspect_epub(imported)["issues"], [])
        self.assertEqual(self.background.get_task(task_id)["status"], BackgroundTask.STATUS_COMPLETED)

    def test_repair_overwrite_failure_rolls_back_and_keeps_original(self):
        original = open(self.book1, "rb").read()

        def failing_overwrite(db, book_id, fmt, out_path, backup_dir=None, backup_state=None):
            backup_path = os.path.join(backup_dir, "backup_%d.epub" % book_id)
            shutil.copyfile(db.format_abspath(book_id, fmt, index_is_id=True), backup_path)
            backup_state["backup_path"] = backup_path
            # 模拟写回过程中把原文件写坏后失败，随后应由服务从备份恢复。
            with open(db.format_abspath(book_id, fmt, index_is_id=True), "wb") as handle:
                handle.write(b"broken during write")
            raise RuntimeError("disk full")

        with mock.patch.object(_service_module, "overwrite_format", side_effect=failing_overwrite):
            self.service.start(1, "repair", [1], "overwrite", False)
        self._track_task()
        status = self.service.status()
        self.assertEqual(status["checked"], 1)
        self.assertEqual(status["repaired"], 0)
        self.assertEqual(status["failed"], 1)
        self.assertEqual(open(self.book1, "rb").read(), original)
        self.assertIn("已回滚原文件", status["errors"][0]["error"])
        self.assertEqual(len(self.fake_db.add_format_calls), 1)
        messages = self._messages()
        self.assertEqual(messages[-1].status, "warning")
        self.assertIn("失败 1 本", messages[-1].data["message"])

    def test_missing_book_id_is_recorded_as_failed(self):
        self.service.start(1, "repair", [2, 999], "overwrite", False)
        self._track_task()
        status = self.service.status()
        self.assertEqual(status["checked"], 2)
        self.assertEqual(status["clean"], 1)
        self.assertEqual(status["repaired"], 0)
        self.assertEqual(status["failed"], 1)
        self.assertEqual(status["skipped"], 0)
        self.assertEqual(status["errors"][0]["book_id"], 999)
        self.assertIn("书籍不存在", status["errors"][0]["error"])

    def test_repair_unrepairable_without_force_reconvert_fails_this_book_only(self):
        no_container = os.path.join(self.dir, "no-container.epub")
        build_demo_corrupted_epub(no_container, broken_container=True)
        self.fake_db.books[6] = {"formats": ["EPUB"], "path": no_container}
        self.service.start(1, "repair", [1, 6], "overwrite", False)
        self._track_task()
        status = self.service.status()
        self.assertEqual(status["repaired"], 1)
        self.assertEqual(status["failed"], 1)
        self.assertEqual(status["errors"][0]["book_id"], 6)
        self.assertEqual(status["errors"][0]["code"], "needs_reconvert")
        self.assertIn("强制重转", status["errors"][0]["error"])

    def test_second_start_rejected_while_running(self):
        self.service.is_running = True
        with self.assertRaises(EpubRepairError) as ctx:
            self.service.start(1, "detect")
        self.assertEqual(ctx.exception.code, "task.running")
        self.assertEqual(len(self.fake_db.add_format_calls), 0)

    def test_start_validates_mode_and_save_mode(self):
        with self.assertRaises(EpubRepairError) as ctx:
            self.service.start(1, "bogus")
        self.assertEqual(ctx.exception.code, "params.mode.invalid")
        with self.assertRaises(EpubRepairError) as ctx2:
            self.service.start(1, "repair", save_mode="replace")
        self.assertEqual(ctx2.exception.code, "params.save_mode.invalid")
        with self.assertRaises(EpubRepairError) as ctx3:
            self.service.start(1, "repair", idlist=["1"])
        self.assertEqual(ctx3.exception.code, "params.error.idlist")
        self.assertFalse(self.service.is_running)

    def test_cancellation_stops_between_books(self):
        calls = {"count": 0}

        def cancel_on_second_check(service):
            calls["count"] += 1
            if calls["count"] == 1:
                return False
            self.background.cancel_task(service.task_id)
            return True

        with mock.patch.object(EpubRepairService, "_cancelled", cancel_on_second_check):
            self.service.start(1, "repair", [1, 2], "overwrite", False)
        task_id = self._track_task()
        status = self.service.status()
        self.assertFalse(status["is_running"])
        self.assertEqual(status["checked"], 1)
        self.assertEqual(status["repaired"], 1)
        task = self.background.get_task(task_id)
        self.assertEqual(task["status"], BackgroundTask.STATUS_CANCELLED)
        self.assertIn("已取消", self._messages()[-1].data["message"])
        self.assertEqual(self._messages()[-1].status, "warning")

    def test_cancellation_during_last_book_still_marks_task_cancelled(self):
        calls = {"count": 0}

        def cancel_after_processing(service):
            calls["count"] += 1
            if calls["count"] == 1:
                return False
            self.background.cancel_task(service.task_id)
            return True

        with mock.patch.object(EpubRepairService, "_cancelled", cancel_after_processing):
            self.service.start(1, "repair", [1], "overwrite", False)
        task_id = self._track_task()
        status = self.service.status()
        self.assertFalse(status["is_running"])
        self.assertEqual(status["checked"], 1)
        self.assertEqual(status["repaired"], 1)
        self.assertEqual(status["task"]["status"], BackgroundTask.STATUS_CANCELLED)
        self.assertIn("已取消", status["last_message"])
        self.assertEqual(self._messages()[-1].status, "warning")
        self.assertEqual(self.background.get_task(task_id)["status"], BackgroundTask.STATUS_CANCELLED)

    def test_start_failure_marks_task_failed(self):
        with mock.patch.object(EpubRepairService, "process", side_effect=RuntimeError("draining")):
            with self.assertRaises(RuntimeError):
                self.service.start(1, "repair", [1], "overwrite", False)
        task_id = self._track_task()
        self.assertIsNotNone(task_id)
        status = self.service.status()
        self.assertFalse(status["is_running"])
        self.assertIn("draining", status["last_message"])
        self.assertEqual(status["task"]["status"], BackgroundTask.STATUS_FAILED)
        self.assertIn("draining", status["task"]["error_message"])
        self.assertEqual(len(self.fake_db.add_format_calls), 0)


if __name__ == "__main__":
    unittest.main()
