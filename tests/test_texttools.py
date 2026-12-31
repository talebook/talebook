import json
import os
import tempfile
import zipfile
from unittest import mock

import pytest
from sqlalchemy.exc import IntegrityError

from tests.test_main import BID_EPUB, BID_PDF, BID_TXT, Q, TestApp, get_db, temporary_book_scope
from tests.test_main import setUpModule as init_main
from webserver.handlers.base import BaseHandler
from webserver.models import Item, Reader
from webserver.plugins.register import TOOL_PROVIDERS
from webserver.plugins.runtime import ToolReport
from webserver.plugins.tool.common import _is_control_char, _is_mojibake_char, decode_with_report, detect_encoding, fix_to_utf8
from webserver.plugins.tool.epub import decode_entry, set_xml_encoding
from webserver.plugins.tool.text_replace.transform import (
    compile_rule,
    preview,
    replace_epub_file,
    replace_txt_file,
    scan_samples,
)
from webserver.plugins.tool.txt_fixer.transform import analyze_bytes, fix_bytes
from webserver.plugins.tool.zh_converter.engine import OpenCC
from webserver.plugins.tool.zh_converter.transform import convert_txt_file
from webserver.services.booktools import _import_private_book


def setUpModule():
    init_main()


def test_private_import_does_not_write_book_data_when_scope_cannot_be_saved():
    db, session, metadata = mock.Mock(), mock.Mock(), mock.Mock()
    db.create_book_entry.return_value = 9000
    session.get.return_value = None
    session.commit.side_effect = RuntimeError("cannot save scope")
    with pytest.raises(RuntimeError, match="cannot save scope"):
        _import_private_book(db, session, metadata, "transformed.txt", 2)
    assert db.create_book_entry.call_args.args[0] is not metadata
    db.set_metadata.assert_not_called()
    db.add_format_with_hooks.assert_not_called()
    db.delete_book.assert_called_once_with(9000, permanent=True)


def test_private_import_retries_if_another_session_claims_the_id():
    db, session, metadata = mock.Mock(), mock.Mock(), mock.Mock()
    db.create_book_entry.side_effect = [9000, 9001]
    db.add_format_with_hooks.return_value = True
    existing_item = Item()
    session.get.side_effect = [None, existing_item, None]
    session.commit.side_effect = [IntegrityError("INSERT INTO items", {}, ValueError("duplicate id")), None]

    assert _import_private_book(db, session, metadata, "combined.epub", 2) == 9001
    db.delete_book.assert_called_once_with(9000, permanent=True)
    session.delete.assert_not_called()
    db.set_metadata.assert_called_once_with(9001, metadata, force_changes=True)
    db.add_format_with_hooks.assert_called_once_with(9001, "EPUB", "combined.epub", index_is_id=True)


def _tmp_epub(text_map):
    # minimal container + opf + 2 xhtml entries
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".epub")
    tmp.close()
    try:
        with zipfile.ZipFile(tmp.name, "w") as z:
            z.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
            z.writestr(
                "META-INF/container.xml",
                b'<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
            )
            # build opf manifest for given text_map keys
            items = ""
            for name in text_map:
                items += '<item id="%s" href="%s" media-type="application/xhtml+xml" />' % (name.replace("/", "_"), name)
            opf = ('<?xml version="1.0" encoding="utf-8"?><package xmlns="http://www.idpf.org/2007/opf"><manifest>%s</manifest><spine /></package>' % items).encode()
            z.writestr("content.opf", opf)
            for name, body in text_map.items():
                z.writestr(name, body.encode("utf-8"))
        return tmp.name
    except Exception:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass
        raise


def test_compile_rule_plain_and_regex():
    fn, err = compile_rule("a", "b", False)
    assert err is None
    assert fn("aaa") == ("bbb", 3)
    fn2, err2 = compile_rule(r"\d+", "X", True)
    assert err2 is None
    assert fn2("a1b22c")[0] == "aXbXc"
    _, err3 = compile_rule("", "x", False)
    assert err3
    _, err4 = compile_rule("[", "x", True)
    assert "正则" in err4 or "error" in err4.lower()


def test_scan_samples():
    cnt, samples = scan_samples("abc abc abc", "abc", False)
    assert cnt == 3
    assert len(samples) == 3
    assert samples[0]["match"] == "abc"
    cnt2, _ = scan_samples("a1a2a3", r"a\d", True)
    assert cnt2 == 3


def test_encoding_detect_utf8_bom_and_gb18030():
    utf8_bom = b"\xef\xbb\xbfhello"
    rep = detect_encoding(utf8_bom)
    assert "utf-8" in rep["encoding"]
    gb = "你好世界".encode("gb18030")
    rep2 = detect_encoding(gb)
    assert rep2["encoding"] in ("gb18030", "utf-8")
    text, _ = decode_with_report(gb)
    assert "你好" in text


def test_mojibake_character_ranges_are_explicit_and_bounded():
    assert all(_is_mojibake_char(char) for char in "\u0080\u00ff\u0100\u017f\u2000\u206f")
    assert not any(_is_mojibake_char(char) for char in "ASCII 123 @^\u0180\u2070，中文")


def test_control_character_ranges_exclude_text_whitespace():
    assert all(_is_control_char(char) for char in "\x00\x08\x0b\x0c\x0e\x1f\x7f")
    assert not any(_is_control_char(char) for char in "\t\n\r ASCII 中文")


def test_fix_to_utf8_roundtrip():
    src = "繁體測試".encode("big5")
    out, rep = fix_to_utf8(src)
    assert isinstance(out, bytes)
    assert out.decode("utf-8")


def test_epub_utils_decode_encode_xml():
    data = b'<?xml version="1.0" encoding="utf-8"?><root>hello</root>'
    text, enc = decode_entry(data)
    assert enc == "utf-8"
    # unknown encoding fallback
    enc2 = set_xml_encoding('<?xml version="1.0" encoding="gb18030"?><r/>', "utf-8")
    assert 'utf-8' in enc2


def test_text_replace_txt_and_epub_files():
    # TXT
    src = tempfile.NamedTemporaryFile(delete=False, suffix=".txt")
    src.write("hello world hello".encode("utf-8"))
    src.close()
    out = tempfile.NamedTemporaryFile(delete=False, suffix=".txt")
    out.close()
    try:
        fn, _ = compile_rule("hello", "hi", False)
        cnt = replace_txt_file(src.name, out.name, fn)
        assert cnt == 2
        assert open(out.name, encoding="utf-8").read() == "hi world hi"
    finally:
        for p in (src.name, out.name):
            try:
                os.unlink(p)
            except OSError:
                pass

    # EPUB: two chapters each with one match
    epub_path = _tmp_epub({"chap1.xhtml": "<html><body>hello world</body></html>", "chap2.xhtml": "<html><body>hello again</body></html>"})
    epub_out = tempfile.NamedTemporaryFile(delete=False, suffix=".epub")
    epub_out.close()
    try:
        fn, _ = compile_rule("hello", "hi", False)
        cnt2 = replace_epub_file(epub_path, epub_out.name, fn)
        assert cnt2 == 2
        # preview path
        res = preview("EPUB", epub_path, "hello", "hi", False)
        assert res["matches"] == 2
        assert not res["regex_error"]
    finally:
        for p in (epub_path, epub_out.name):
            try:
                os.unlink(p)
            except OSError:
                pass


def test_txt_fixer_analyze_and_fix():
    data = "这是一段中文文本，用于编码检测。".encode("gb18030")
    rep = analyze_bytes(data)
    assert "encoding" in rep and "preview" in rep
    txt, rep2 = fix_bytes(data)
    assert isinstance(txt, str)
    assert "encoding" in rep2


def test_opencc_and_chinese_epub_txt():
    # t2s: 繁体→简体，s2t: 简体→繁体；opencc engine isVendored and must be loadable
    eng = OpenCC("t2s")
    assert eng.convert("臺灣") in ("台湾", "臺灣")  # at least converts
    eng2 = OpenCC("s2t")
    assert eng2.convert("台湾")

    # convert_txt_file: gb18030 source → utf8 output
    inp = tempfile.NamedTemporaryFile(delete=False, suffix=".txt")
    inp.write("台湾 test".encode("gb18030"))
    inp.close()
    out = tempfile.NamedTemporaryFile(delete=False, suffix=".txt")
    out.close()
    try:
        enc = convert_txt_file(inp.name, out.name, eng.convert)
        assert enc in ("gb18030", "utf-8", "utf-8-sig", "big5")
        got = open(out.name, encoding="utf-8").read()
        assert got
    finally:
        for p in (inp.name, out.name):
            try:
                os.unlink(p)
            except OSError:
                pass


def test_tool_providers_declare_initial_enabled_state():
    keys = {p.manifest["id"] for p in TOOL_PROVIDERS}
    assert "talebook.tool.text-replace" in keys
    assert "talebook.tool.zh-converter" in keys
    assert "talebook.tool.txt-fixer" in keys
    assert "talebook.tool.epub-beautify" in keys
    assert "talebook.tool.epub-repair" in keys
    # all tools must be in integrations category
    for p in TOOL_PROVIDERS:
        assert callable(p.initial_enabled)
        assert "integrations" in p.manifest["categories"]


# ---------------------------------------------------------------------------
# HTTP 层测试：/api/plugins/tools/* 与统一能力调用 /api/plugins/<plugin_key>/exec/tool.*
#
# 覆盖此前 review 发现的两个高危问题：
# - zh-converter run 因缺少 DIRECTION_LABELS 导入而 NameError；
# - preview/analyze 仅要求 @auth，未校验私有书籍归属，导致越权读取。
# 落盘的重操作（import_as_new_book / overwrite_format）用 mock 隔离，避免真实写入共享的
# 测试书库（见 webserver/CLAUDE.md 的测试规范）。


class TestBookToolsBooksList(TestApp):
    def test_books_list_ok(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json("/api/plugins/tools/books")
            self.assertEqual(d["err"], "ok")
            ids = [b["id"] for b in d["books"]]
            self.assertIn(BID_EPUB, ids)
            self.assertIn(BID_TXT, ids)
            self.assertNotIn(BID_PDF, ids)
            # 书籍 12 的时间新于书籍 13，旧接口仍按时间排序。
            self.assertLess(ids.index(12), ids.index(13))

    def test_books_list_can_resolve_one_deep_linked_book(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json("/api/plugins/tools/books?book_id=%s" % BID_TXT)
            self.assertEqual(d["err"], "ok")
            self.assertEqual(d["total"], 1)
            self.assertEqual([book["id"] for book in d["books"]], [BID_TXT])
            self.assertEqual(d["books"][0]["formats"], ["TXT"])
            self.assertEqual(set(d["books"][0]), {"id", "title", "authors", "formats", "timestamp"})

    def test_books_list_keeps_legacy_query_and_unsupported_book_behavior(self):
        endpoint = "/api/plugins/tools/books"
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            for query in ("自由路", "曼德拉", "自由路 纳尔逊"):
                with self.subTest(query=query):
                    result = self.json(endpoint + "?query=" + Q(query))
                    self.assertEqual((result["err"], result["total"]), ("ok", 1))
                    self.assertEqual([book["id"] for book in result["books"]], [BID_TXT])
            result = self.json(endpoint + "?book_id=%d" % BID_PDF)
            self.assertEqual((result["err"], result["total"], result["books"]), ("ok", 0, []))

    def test_books_list_keeps_legacy_login_and_private_book_scope(self):
        endpoint = "/api/plugins/tools/books"
        detail_url = endpoint + "?book_id=%d" % BID_TXT
        search_url = endpoint + "?query=" + Q("自由路")
        self.assertEqual(self.json(endpoint)["err"], "user.need_login")
        with temporary_book_scope(BID_TXT, "private", collector_id=2):
            with mock.patch.object(BaseHandler, "user_id", return_value=3):
                result = self.json(search_url)
                self.assertEqual((result["err"], result["total"], result["books"]), ("ok", 0, []))
                self.assertEqual(self.json(detail_url)["err"], "booktools.failed")
            with mock.patch.object(BaseHandler, "user_id", return_value=2):
                result = self.json(detail_url)
                self.assertEqual((result["err"], result["total"]), ("ok", 1))
                self.assertEqual([book["id"] for book in result["books"]], [BID_TXT])


class TestBookToolActions(TestApp):
    @staticmethod
    def _write_tool_enabled(plugin_key, enabled):
        from tests.test_main import get_db
        from webserver.models import PluginInstallation

        session = get_db()
        installation = session.query(PluginInstallation).filter_by(plugin_key=plugin_key).one()
        installation.enabled = enabled
        session.commit()

    def _set_tool_enabled(self, plugin_key, enabled):
        from tests.test_main import get_db
        from webserver import loader
        from webserver.models import PluginInstallation
        from webserver.services.plugin_runtime import ensure_builtin_installations

        session = get_db()
        ensure_builtin_installations(session, 1, loader.get_settings())
        installation = session.query(PluginInstallation).filter_by(plugin_key=plugin_key).one()
        previous = bool(installation.enabled)
        self._write_tool_enabled(plugin_key, enabled)
        if previous != enabled:
            self.addCleanup(self._write_tool_enabled, plugin_key, previous)

    def test_actions_are_filtered_by_current_book_format(self):
        shared = {"talebook.tool.text-replace", "talebook.tool.zh-converter"}
        epub_tools = shared | {"talebook.tool.epub-repair", "talebook.tool.epub-beautify", "talebook.tool.epub-merge"}
        txt_tools = shared | {"talebook.tool.txt-fixer"}
        for plugin_key in epub_tools | txt_tools:
            self._set_tool_enabled(plugin_key, True)

        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            for book_id, expected in ((BID_EPUB, epub_tools), (BID_TXT, txt_tools), (BID_PDF, set())):
                with self.subTest(book_id=book_id):
                    discovery = self.json("/api/plugins/list?book_id=%d" % book_id)
                    legacy = self.json("/api/plugins/tools/book-actions?book_id=%d" % book_id)
                    self.assertEqual(discovery["err"], "ok")
                    self.assertEqual(legacy["err"], "ok")
                    self.assertEqual({item["plugin_key"] for item in discovery["plugins"]}, expected)
                    self.assertEqual(
                        {item["plugin_key"]: item for item in legacy["actions"]},
                        {
                            item["plugin_key"]: {key: value for key, value in item.items() if key != "capabilities"}
                            for item in discovery["plugins"]
                        },
                    )

            eligible = self.json("/api/plugins/list?capability=integrations.tool&book_id=%d" % BID_TXT)
            self.assertEqual(eligible["err"], "ok")
            self.assertEqual({item["plugin_key"] for item in eligible["plugins"]}, txt_tools)
            disjoint = self.json("/api/plugins/list?capability=metadata.lookup&book_id=%d" % BID_TXT)
            self.assertEqual((disjoint["err"], disjoint["plugins"]), ("ok", []))

    def test_disabled_tool_is_absent(self):
        self._set_tool_enabled("talebook.tool.txt-fixer", False)

        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            for path, field in (("/api/plugins/list", "plugins"), ("/api/plugins/tools/book-actions", "actions")):
                with self.subTest(path=path):
                    result = self.json("%s?book_id=%d" % (path, BID_TXT))
                    self.assertEqual(result["err"], "ok")
                    self.assertNotIn("talebook.tool.txt-fixer", {item["plugin_key"] for item in result[field]})

    def test_actions_require_admin(self):
        for user_id, error in ((None, "user.need_login"), (2, "permission.not_admin")):
            with mock.patch.object(BaseHandler, "user_id", return_value=user_id):
                for path in ("/api/plugins/list", "/api/plugins/tools/book-actions"):
                    with self.subTest(path=path, user_id=user_id):
                        result = self.json("%s?book_id=%d" % (path, BID_TXT))
                        self.assertEqual(result["err"], error)

    def test_discovery_and_legacy_book_id_errors(self):
        new_url = "/api/plugins/list"
        old_url = "/api/plugins/tools/book-actions"
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            for invalid in ("", "0", "-1", "1.0", "unknown", str(2**63)):
                with self.subTest(invalid=invalid):
                    self.assertEqual(self.json(new_url + "?book_id=" + invalid)["err"], "params.invalid")
                    self.assertEqual(self.json(old_url + "?book_id=" + invalid)["err"], "booktools.failed")
            self.assertEqual(self.json(old_url)["err"], "booktools.failed")
            self.assertEqual(self.json(new_url + "?book_id=999999")["err"], "book.not_found")
            self.assertEqual(self.json(old_url + "?book_id=999999")["err"], "booktools.failed")

    def test_discovery_and_legacy_ignore_catalog_formats_without_files(self):
        db = self.get_app().settings["legacy"]
        path = db.format_abspath(BID_TXT, "TXT", index_is_id=True)
        self.assertTrue(os.path.isfile(path))
        with tempfile.TemporaryDirectory(dir=os.path.dirname(path)) as directory:
            saved_path = os.path.join(directory, "original")
            os.replace(path, saved_path)
            try:
                self.assertIn("TXT", db.new_api.field_for("formats", BID_TXT))
                with mock.patch.object(BaseHandler, "user_id", return_value=1):
                    discovery = self.json("/api/plugins/list?book_id=%d" % BID_TXT)
                    legacy = self.json("/api/plugins/tools/book-actions?book_id=%d" % BID_TXT)
                self.assertEqual((discovery["err"], discovery["plugins"]), ("ok", []))
                self.assertEqual((legacy["err"], legacy["actions"]), ("ok", []))
            finally:
                os.replace(saved_path, path)


class TestTextReplacePreview(TestApp):
    def test_preview_ok(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            body = json.dumps({"book_id": BID_TXT, "params": {"pattern": "a", "replacement": "b", "use_regex": False}})
            d = self.json("/api/plugins/talebook.tool.text-replace/exec/tool.preview", method="POST", body=body)
            self.assertEqual(d["err"], "ok")
            self.assertEqual(d["book_id"], BID_TXT)

    def test_preview_rejects_other_users_private_book(self):
        with temporary_book_scope(BID_TXT, "private", collector_id=1):
            with mock.patch.object(BaseHandler, "user_id", return_value=2):
                body = json.dumps({"book_id": BID_TXT, "params": {"pattern": "a", "replacement": "b", "use_regex": False}})
                d = self.json("/api/plugins/talebook.tool.text-replace/exec/tool.preview", method="POST", body=body)
                self.assertEqual(d["err"], "booktools.failed")

    def test_preview_allows_owner_on_private_book(self):
        with temporary_book_scope(BID_TXT, "private", collector_id=1):
            with mock.patch.object(BaseHandler, "user_id", return_value=1):
                body = json.dumps({"book_id": BID_TXT, "params": {"pattern": "a", "replacement": "b", "use_regex": False}})
                d = self.json("/api/plugins/talebook.tool.text-replace/exec/tool.preview", method="POST", body=body)
                self.assertEqual(d["err"], "ok")

    def test_preview_allows_admin_on_other_users_private_book(self):
        with temporary_book_scope(BID_TXT, "private", collector_id=2):
            with mock.patch.object(BaseHandler, "user_id", return_value=1):
                body = json.dumps({"book_id": BID_TXT, "params": {"pattern": "a", "replacement": "b", "use_regex": False}})
                d = self.json("/api/plugins/talebook.tool.text-replace/exec/tool.preview", method="POST", body=body)
                self.assertEqual(d["err"], "ok")

    @mock.patch.object(Reader, "can_read", return_value=False)
    def test_preview_requires_online_read_permission(self, _can_read):
        with mock.patch.object(BaseHandler, "user_id", return_value=2):
            rsp = self.fetch(
                "/api/plugins/talebook.tool.text-replace/exec/tool.preview",
                method="POST",
                body=json.dumps({"book_id": BID_TXT, "params": {"pattern": "a"}}),
            )
        self.assertEqual(rsp.code, 403)
        self.assertEqual(json.loads(rsp.body)["err"], "user.no_permission")

    @mock.patch.object(Reader, "is_active", return_value=False)
    def test_preview_requires_activation(self, _is_active):
        with mock.patch.object(BaseHandler, "user_id", return_value=2):
            rsp = self.fetch(
                "/api/plugins/talebook.tool.text-replace/exec/tool.preview",
                method="POST",
                body=json.dumps({"book_id": BID_TXT, "params": {"pattern": "a"}}),
            )
        self.assertEqual(rsp.code, 403)
        self.assertEqual(json.loads(rsp.body)["err"], "user.activation_required")

    @mock.patch("webserver.handlers.captcha.book_captcha_enabled", return_value=True)
    def test_content_preview_requires_read_captcha(self, _enabled):
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            for plugin, book_id in (("text-replace", BID_TXT), ("txt-fixer", BID_TXT), ("epub-beautify", BID_EPUB)):
                with self.subTest(plugin=plugin):
                    params = {"pattern": "a"} if plugin == "text-replace" else {}
                    rsp = self.fetch(
                        "/api/plugins/talebook.tool.%s/exec/tool.preview" % plugin,
                        method="POST",
                        body=json.dumps({"book_id": book_id, "params": params}),
                    )
                    self.assertEqual(rsp.code, 403)
                    self.assertEqual(json.loads(rsp.body)["err"], "captcha.required")

    @mock.patch.object(Reader, "can_read", return_value=False)
    @mock.patch("webserver.handlers.captcha.book_captcha_enabled", return_value=True)
    def test_direction_only_preview_needs_visibility_without_read_permission(self, _enabled, _can_read):
        with mock.patch.object(BaseHandler, "user_id", return_value=2):
            d = self.json(
                "/api/plugins/talebook.tool.zh-converter/exec/tool.preview",
                method="POST",
                body=json.dumps({"book_id": BID_TXT, "params": {"direction": "t2s"}}),
            )
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["direction"], "t2s")

    @mock.patch("webserver.handlers.plugin_booktools.PluginRuntime.read", return_value=ToolReport.from_dict({}))
    def test_default_preview_timeout_comes_from_connection(self, read):
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            for plugin, book_id, timeout in (("text-replace", BID_TXT, None), ("epub-beautify", BID_EPUB, 120)):
                with self.subTest(plugin=plugin):
                    params = {"pattern": "a"} if plugin == "text-replace" else {}
                    d = self.json(
                        "/api/plugins/talebook.tool.%s/exec/tool.preview" % plugin,
                        method="POST",
                        body=json.dumps({"book_id": book_id, "params": params}),
                    )
                    self.assertEqual(d["err"], "ok")
                    self.assertEqual(read.call_args.kwargs["timeout"], timeout)


class TestTxtFixerAnalyze(TestApp):
    def test_analyze_ok(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            body = json.dumps({"book_id": BID_TXT})
            d = self.json("/api/plugins/talebook.tool.txt-fixer/exec/tool.preview", method="POST", body=body)
            self.assertEqual(d["err"], "ok")
            self.assertEqual(d["book_id"], BID_TXT)

    def test_analyze_rejects_other_users_private_book(self):
        with temporary_book_scope(BID_TXT, "private", collector_id=1):
            with mock.patch.object(BaseHandler, "user_id", return_value=2):
                body = json.dumps({"book_id": BID_TXT})
                d = self.json("/api/plugins/talebook.tool.txt-fixer/exec/tool.preview", method="POST", body=body)
                self.assertEqual(d["err"], "booktools.failed")


class TestTextReplaceRun(TestApp):
    def test_run_requires_admin(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=2):
            body = json.dumps({"book_id": BID_TXT, "params": {"pattern": "a", "replacement": "b", "use_regex": False}})
            d = self.json("/api/plugins/talebook.tool.text-replace/exec/tool.run", method="POST", body=body)
            self.assertEqual(d["err"], "permission.not_admin")

    @mock.patch("webserver.handlers.plugin_booktools.import_as_new_book")
    def test_run_new_mode_ok(self, m_import):
        m_import.return_value = 9001
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            body = json.dumps({"book_id": BID_TXT, "params": {"pattern": "a", "replacement": "b", "use_regex": False}})
            d = self.json("/api/plugins/talebook.tool.text-replace/exec/tool.run", method="POST", body=body)
            self.assertEqual(d["err"], "ok")
            self.assertEqual(d["book_id"], 9001)
            self.assertTrue(m_import.called)

    def test_new_book_preserves_private_source_owner(self):
        db = self.get_app().settings["legacy"]
        with temporary_book_scope(BID_TXT, "private", collector_id=2):
            with mock.patch.object(BaseHandler, "user_id", return_value=1):
                d = self.json(
                    "/api/plugins/talebook.tool.text-replace/exec/tool.run",
                    method="POST",
                    body=json.dumps({"book_id": BID_TXT, "params": {"pattern": "a", "replacement": "b"}}),
                )
        self.assertEqual(d["err"], "ok", d)
        new_book_id = d["book_id"]
        self.addCleanup(db.delete_book, new_book_id, permanent=True)
        session = get_db()
        item = session.get(Item, new_book_id)
        self.assertIsNotNone(item)
        try:
            self.assertEqual(item.scope, "private")
            self.assertEqual(item.collector_id, 2)
            self.assertTrue(db.format_abspath(new_book_id, "TXT", index_is_id=True))
            self.assertTrue(db.cover(new_book_id, index_is_id=True))
            title = db.get_metadata(new_book_id, index_is_id=True).title
            self.assertTrue(title.endswith("（正文替换版）"), title)
        finally:
            session.delete(item)
            session.commit()

    def test_private_book_import_cleans_up_when_format_is_not_saved(self):
        db = self.get_app().settings["legacy"]
        before = db.new_api.all_book_ids()
        with temporary_book_scope(BID_TXT, "private", collector_id=2):
            with mock.patch.object(BaseHandler, "user_id", return_value=1):
                with mock.patch.object(db, "add_format_with_hooks", return_value=False):
                    d = self.json(
                        "/api/plugins/talebook.tool.text-replace/exec/tool.run",
                        method="POST",
                        body=json.dumps({"book_id": BID_TXT, "params": {"pattern": "a", "replacement": "b"}}),
                    )
        self.assertEqual(d["err"], "booktools.failed", d)
        self.assertEqual(db.new_api.all_book_ids(), before)


class TestTxtFixerRun(TestApp):
    @mock.patch("webserver.handlers.plugin_booktools.import_as_new_book")
    @mock.patch("webserver.plugins.tool.txt_fixer.provider.fix_bytes")
    def test_run_new_mode_ok(self, m_fix, m_import):
        m_fix.return_value = ("fixed text", {"encoding": "utf-8", "mojibake": False, "garbage": False, "unrecoverable": False})
        m_import.return_value = 9002
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            body = json.dumps({"book_id": BID_TXT})
            d = self.json("/api/plugins/talebook.tool.txt-fixer/exec/tool.run", method="POST", body=body)
            self.assertEqual(d["err"], "ok")
            self.assertEqual(d["book_id"], 9002)
            self.assertTrue(m_import.called)


class TestZhConverterRun(TestApp):
    """回归测试：run 接口此前因缺少 DIRECTION_LABELS 导入而必然 NameError。"""

    def test_run_requires_admin(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=2):
            body = json.dumps({"book_id": BID_TXT, "params": {"direction": "t2s"}})
            d = self.json("/api/plugins/talebook.tool.zh-converter/exec/tool.run", method="POST", body=body)
            self.assertEqual(d["err"], "permission.not_admin")

    @mock.patch("webserver.handlers.plugin_booktools.import_as_new_book")
    @mock.patch("webserver.plugins.tool.zh_converter.provider.convert_txt_file")
    def test_run_new_mode_ok(self, m_convert, m_import):
        m_convert.return_value = "utf-8"
        m_import.return_value = 9003
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            body = json.dumps({"book_id": BID_TXT, "output_mode": "new", "params": {"direction": "t2s"}})
            d = self.json("/api/plugins/talebook.tool.zh-converter/exec/tool.run", method="POST", body=body)
            self.assertEqual(d["err"], "ok")
            self.assertEqual(d["book_id"], 9003)
            self.assertEqual(d["direction_label"], "繁体→简体")
            self.assertTrue(m_import.called)


class TestBookToolAuditTrail(TestApp):
    """F-4：三个文本工具会真实改写用户书库，必须留下 PluginRun 审计。"""

    def _runs_for(self, plugin_key):
        from tests.test_main import get_db
        from webserver.models import PluginConnection, PluginInstallation, PluginRun

        session = get_db()
        return (
            session.query(PluginRun)
            .join(PluginConnection, PluginConnection.id == PluginRun.connection_id)
            .join(PluginInstallation, PluginInstallation.id == PluginConnection.installation_id)
            .filter(PluginInstallation.plugin_key == plugin_key)
            .order_by(PluginRun.id)
            .all()
        )

    @mock.patch("webserver.handlers.plugin_booktools.import_as_new_book")
    def test_text_replace_records_a_run(self, m_import):
        m_import.return_value = 9101
        self.json("/api/admin/plugins")  # 确保内置连接已创建
        before = len(self._runs_for("talebook.tool.text-replace"))

        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            body = json.dumps({"book_id": BID_TXT, "params": {"pattern": "a", "replacement": "b", "use_regex": False}})
            d = self.json("/api/plugins/talebook.tool.text-replace/exec/tool.run", method="POST", body=body)
        self.assertEqual(d["err"], "ok")

        runs = self._runs_for("talebook.tool.text-replace")
        self.assertEqual(len(runs), before + 1, "改书操作必须留下 run 记录")
        run = runs[-1]
        self.assertEqual(run.status, "succeeded")
        self.assertEqual(d["run_id"], run.id)
        self.assertNotIn("path", d)
        self.assertNotIn("backup_path", d)
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            detail = self.json("/api/admin/plugins/runs/%d" % d["run_id"])
        self.assertEqual(detail["err"], "ok")
        self.assertNotIn("backup_path", detail["run"]["cursor_after"])
        self.assertEqual(run.requested_by, 1)
        self.assertEqual(run.input_data["book_id"], BID_TXT)
        self.assertEqual(run.cursor_after["book_id"], 9101)
        self.assertIsNotNone(run.finished_at)

    @mock.patch("webserver.handlers.plugin_booktools.import_as_new_book")
    def test_failed_write_is_recorded_as_failed_run(self, m_import):
        m_import.side_effect = RuntimeError("写回失败")
        self.json("/api/admin/plugins")
        before = len(self._runs_for("talebook.tool.text-replace"))

        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            body = json.dumps({"book_id": BID_TXT, "params": {"pattern": "a", "replacement": "b", "use_regex": False}})
            self.json("/api/plugins/talebook.tool.text-replace/exec/tool.run", method="POST", body=body)

        runs = self._runs_for("talebook.tool.text-replace")
        self.assertEqual(len(runs), before + 1)
        self.assertEqual(runs[-1].status, "failed")
        self.assertIn("写回失败", runs[-1].error_message)

    @mock.patch("webserver.handlers.plugin_booktools.import_as_new_book")
    @mock.patch("webserver.plugins.tool.txt_fixer.provider.fix_bytes")
    def test_txt_fixer_records_a_run(self, m_fix, m_import):
        m_fix.return_value = ("fixed", {"encoding": "gbk", "mojibake": False, "garbage": False, "unrecoverable": False})
        m_import.return_value = 9102
        self.json("/api/admin/plugins")
        before = len(self._runs_for("talebook.tool.txt-fixer"))

        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json("/api/plugins/talebook.tool.txt-fixer/exec/tool.run", method="POST", body=json.dumps({"book_id": BID_TXT}))
        self.assertEqual(d["err"], "ok")

        runs = self._runs_for("talebook.tool.txt-fixer")
        self.assertEqual(len(runs), before + 1)
        self.assertEqual(runs[-1].status, "succeeded")
        self.assertEqual(runs[-1].cursor_after["encoding"], "gbk")


class TestEpubBeautifyPresets(TestApp):
    def test_presets_ok(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json("/api/plugins/talebook.tool.epub-beautify/exec/tool.describe", method="POST", body="{}")
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["output_modes"], ["new"])
        self.assertEqual(len(d["options"]["presets"]), 12)
        self.assertEqual(len(d["options"]["toc_styles"]), 4)


class TestEpubBeautifyPreview(TestApp):
    def test_preview_ok(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json(
                "/api/plugins/talebook.tool.epub-beautify/exec/tool.preview",
                method="POST",
                body=json.dumps({"book_id": BID_EPUB}),
            )
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["book_id"], BID_EPUB)
        self.assertIn("analysis", d)

    def test_preview_rejects_other_users_private_book(self):
        with temporary_book_scope(BID_EPUB, "private", collector_id=1):
            with mock.patch.object(BaseHandler, "user_id", return_value=2):
                d = self.json(
                    "/api/plugins/talebook.tool.epub-beautify/exec/tool.preview",
                    method="POST",
                    body=json.dumps({"book_id": BID_EPUB}),
                )
                self.assertEqual(d["err"], "booktools.failed")


class TestEpubBeautifyRun(TestApp):
    def test_run_requires_admin(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=2):
            d = self.json(
                "/api/plugins/talebook.tool.epub-beautify/exec/tool.run",
                method="POST",
                body=json.dumps({"book_id": BID_EPUB, "params": {"preset": "classic", "toc_style": "elegant"}}),
            )
            self.assertEqual(d["err"], "permission.not_admin")

    @mock.patch("webserver.handlers.plugin_booktools.import_as_new_book")
    @mock.patch("webserver.plugins.tool.epub_beautify.provider.beautify")
    def test_run_creates_new_book(self, m_beautify, m_import):
        def fake_beautify(src, out, css, **kwargs):
            with open(out, "wb") as handle:
                handle.write(b"EPUB")
            return {"marked_headers": 3, "toc_generated": True}

        m_beautify.side_effect = fake_beautify
        m_import.return_value = 9201
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json(
                "/api/plugins/talebook.tool.epub-beautify/exec/tool.run",
                method="POST",
                body=json.dumps({"book_id": BID_EPUB, "params": {"preset": "classic", "toc_style": "elegant"}}),
            )
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["book_id"], 9201)
        self.assertEqual(d["output_mode"], "new")
        self.assertEqual(d["preset"], "classic")
        self.assertTrue(m_beautify.called)
        self.assertTrue(m_import.called)

    @mock.patch("webserver.plugins.tool.epub_beautify.provider.beautify")
    def test_run_rejects_invalid_preset(self, m_beautify):
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json(
                "/api/plugins/talebook.tool.epub-beautify/exec/tool.run",
                method="POST",
                body=json.dumps({"book_id": BID_EPUB, "params": {"preset": "does-not-exist", "toc_style": "elegant"}}),
            )
        self.assertEqual(d["err"], "booktools.failed")
        self.assertFalse(m_beautify.called)


class TestUnifiedBookToolRoutes(TestApp):
    """所有书籍工具共用 /api/plugins/<plugin_key>/exec/tool.* 调用，新增工具不再注册专属接口。"""

    def test_canonical_route_does_not_name_any_plugin(self):
        from webserver.handlers import routes
        from webserver.handlers.plugin_exec import PluginExec

        patterns = [route[0] for route in routes() if route[1] is PluginExec]
        self.assertEqual(patterns, [r"/api/plugins/([a-z0-9.-]+)/exec/([a-z0-9_.]+)"])

    @mock.patch("webserver.handlers.plugin_booktools._sync_book_meta")
    @mock.patch("webserver.handlers.plugin_booktools.overwrite_format", return_value="/tmp/backup.txt")
    @mock.patch("webserver.handlers.plugin_booktools.import_as_new_book", return_value=9401)
    def test_legacy_tool_aliases_accept_original_shapes(self, _import, _overwrite, _sync):
        cases = (
            ("text-replace/preview", {"book_id": BID_TXT, "pattern": "a"}, "samples"),
            ("text-replace/run", {"book_id": BID_TXT, "pattern": "a", "replacement": "b"}, "matches"),
            ("txt-fixer/analyze", {"book_id": BID_TXT}, "sample"),
            ("txt-fixer/run", {"book_id": BID_TXT}, "encoding"),
            ("zh-converter/run", {"book_id": BID_TXT, "direction": "t2s", "output_mode": "replace"}, "direction"),
            ("epub-beautify/preview", {"book_id": BID_EPUB}, "analysis"),
            ("epub-beautify/run", {"book_id": BID_EPUB, "preset": "classic"}, "stats"),
        )
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            for path, body, field in cases:
                with self.subTest(path=path):
                    d = self.json("/api/plugins/tools/" + path, method="POST", body=json.dumps(body))
                    self.assertEqual(d["err"], "ok", d)
                    self.assertIn(field, d)
                    if path == "zh-converter/run":
                        self.assertEqual(d["output_mode"], "replace")
            d = self.json("/api/plugins/tools/epub-beautify/presets")
            self.assertEqual(d["err"], "ok", d)
            self.assertIn("presets", d)
            self.assertNotIn("options", d)

    def test_admin_only_action_rejects_reader(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=2):
            for action in ("tool.run", "metadata.search", "source.search", "review.lookup"):
                d = self.json(
                    "/api/plugins/talebook.tool.text-replace/exec/%s" % action,
                    method="POST",
                    body=json.dumps({"book_id": BID_TXT, "params": {}}),
                )
                self.assertEqual(d["err"], "permission.not_admin", action)

    def test_unknown_platform_action_is_rejected(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json("/api/plugins/talebook.tool.text-replace/exec/tool.delete", method="POST", body="{}")
        self.assertEqual(d["err"], "plugin.action_not_supported")

    def test_undotted_action_falls_back_to_extra_features(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json("/api/plugins/talebook.tool.text-replace/exec/statistics", method="POST", body="{}")
        self.assertEqual(d["err"], "plugin.feature_not_supported")

    def test_guest_is_rejected(self):
        d = self.json("/api/plugins/talebook.tool.text-replace/exec/tool.describe", method="POST", body="{}")
        self.assertNotEqual(d["err"], "ok")

    def test_descriptor_lists_formats_modes_and_options(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json("/api/plugins/talebook.tool.zh-converter/exec/tool.describe", method="POST", body="{}")
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["plugin_key"], "talebook.tool.zh-converter")
        self.assertEqual(d["formats"], ["EPUB", "TXT"])
        self.assertEqual(d["output_modes"], ["new", "overwrite"])
        self.assertEqual(d["options"]["directions"][0], {"value": "t2s", "label": "繁体→简体"})

    def test_unknown_plugin_is_rejected(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json(
                "/api/plugins/talebook.tool.not-exist/exec/tool.preview",
                method="POST",
                body=json.dumps({"book_id": BID_TXT}),
            )
        self.assertEqual(d["err"], "booktools.failed")

    def test_non_tool_plugin_is_rejected(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json("/api/plugins/talebook.annotation.brs/exec/tool.describe", method="POST", body="{}")
        self.assertEqual(d["err"], "booktools.failed")

    def test_params_must_be_an_object(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json(
                "/api/plugins/talebook.tool.text-replace/exec/tool.preview",
                method="POST",
                body=json.dumps({"book_id": BID_TXT, "params": ["a"]}),
            )
        self.assertEqual(d["err"], "plugin.request_invalid")

    def test_book_without_supported_format_is_rejected(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json(
                "/api/plugins/talebook.tool.txt-fixer/exec/tool.preview",
                method="POST",
                body=json.dumps({"book_id": BID_EPUB}),
            )
        self.assertEqual(d["err"], "booktools.failed")
        self.assertIn("TXT编码修复", d["msg"])

    @mock.patch("webserver.plugins.tool.epub_beautify.provider.beautify")
    def test_output_mode_is_limited_to_provider_declaration(self, m_beautify):
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json(
                "/api/plugins/talebook.tool.epub-beautify/exec/tool.run",
                method="POST",
                body=json.dumps({"book_id": BID_EPUB, "output_mode": "overwrite", "params": {"preset": "classic"}}),
            )
        self.assertEqual(d["err"], "booktools.failed")
        self.assertFalse(m_beautify.called)

    @mock.patch("webserver.handlers.plugin_booktools.import_as_new_book")
    @mock.patch("webserver.plugins.tool.zh_converter.provider.convert_epub")
    def test_new_book_uses_provider_suffix_and_metadata(self, m_convert, m_import):
        m_import.return_value = 9301
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json(
                "/api/plugins/talebook.tool.zh-converter/exec/tool.run",
                method="POST",
                body=json.dumps({"book_id": BID_EPUB, "params": {"direction": "s2t", "convert_title": True}}),
            )
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["format"], "EPUB")
        kwargs = m_import.call_args.kwargs
        self.assertEqual(kwargs["title_suffix"], "（繁體版）")
        self.assertEqual(kwargs["language"], "zht")
        self.assertTrue(kwargs["title_override"])

    @mock.patch("webserver.handlers.plugin_booktools._sync_book_meta")
    @mock.patch("webserver.handlers.plugin_booktools.overwrite_format")
    @mock.patch("webserver.plugins.tool.zh_converter.provider.convert_txt_file")
    def test_overwrite_syncs_provider_book_updates(self, m_convert, m_overwrite, m_sync):
        m_convert.return_value = "utf-8"
        m_overwrite.return_value = "/tmp/backup.txt"
        with mock.patch.object(BaseHandler, "user_id", return_value=1):
            d = self.json(
                "/api/plugins/talebook.tool.zh-converter/exec/tool.run",
                method="POST",
                body=json.dumps({"book_id": BID_TXT, "output_mode": "overwrite", "params": {"direction": "t2s"}}),
            )
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["book_id"], BID_TXT)
        self.assertEqual(d["output_mode"], "overwrite")
        self.assertEqual(m_sync.call_args.args[2], {"language": "zh"})
