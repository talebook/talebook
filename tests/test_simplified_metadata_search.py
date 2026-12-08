import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import get_ident
from unittest.mock import patch

from tests.test_main import Q, TestWithAdminUser, get_db, temporary_book_scope
from tests.test_main import setUpModule as init
from webserver import loader, main, models, settings
from webserver.handlers.base import BaseHandler
from webserver.services.aliases import AliasService, find_simplified_alias_matches
from webserver.services.metadata_search import simplified_search_key


def setUpModule():
    init()


def test_search_key_uses_only_character_and_punctuation_mappings():
    assert simplified_search_key("餘華、史蒂芬‧金、軟體") == "余华、史蒂芬·金、软体"
    assert simplified_search_key("软件") == "软件"


class TestSimplifiedMetadataSearch(TestWithAdminUser):
    def search(self, keyword):
        response = self.json("/api/search?name=" + Q(keyword))
        self.assertEqual(response["err"], "ok", response)
        return response["books"]

    def assert_search_ids(self, expected, *variants):
        for keyword in variants:
            with self.subTest(keyword=keyword):
                self.assertEqual([book["id"] for book in self.search(keyword)], expected)

    def test_long_search_runs_one_unrestricted_native_query_in_a_worker(self):
        from calibre.db.search import Search

        query = " ".join(f"罕見詞{i}" for i in range(60))
        request_thread = get_ident()
        native_calls = []
        alias_threads = []
        native_search = Search.__call__

        def trace_native_search(search, cache, text, restriction, **kwargs):
            if "罕見詞" in text:
                native_calls.append((text, kwargs.get("book_ids"), get_ident()))
            return native_search(search, cache, text, restriction, **kwargs)

        def trace_alias_search(session_factory, keyword):
            if keyword == query:
                alias_threads.append(get_ident())
            return find_simplified_alias_matches(session_factory, keyword)

        with (
            patch.object(Search, "__call__", trace_native_search),
            patch("webserver.handlers.book.find_simplified_alias_matches", trace_alias_search),
        ):
            self.assert_search_ids([], query)

        self.assertEqual([(text, book_ids) for text, book_ids, _ in native_calls], [(query, None)])
        self.assertNotEqual(native_calls[0][2], request_thread)
        self.assertEqual(len(alias_threads), 1)
        self.assertNotEqual(alias_threads[0], request_thread)

    def test_search_before_and_after_upload_and_metadata_edit(self):
        from calibre.ebooks.metadata import title_sort
        from calibre.ebooks.metadata.book.base import Metadata

        db = self._app.settings["legacy"]
        cache = db.new_api
        metadata = Metadata("臺灣軟體故事", ["餘華", "史蒂芬‧金"])
        metadata.tags = ["懸疑奇談"]
        metadata.publisher = "燈塔書社"
        metadata.series = "遠方叢書"
        metadata.comments = "只在簡介中的關鍵字"

        with TemporaryDirectory() as directory, patch.dict(main.CONF, {"upload_path": directory}):
            existing = db.create_book_entry(metadata)
            self.addCleanup(db.delete_book, existing, permanent=True)

            self.assert_search_ids([existing], "台湾软体故事", "臺灣軟體故事")
            with patch.object(cache, "get_id_map", wraps=cache.get_id_map) as get_id_map:
                self.assert_search_ids([existing], "余华", "余華", "餘華")
                self.assert_search_ids([existing], "史蒂芬·金", "史蒂芬‧金")
                get_id_map.assert_not_called()
            self.assert_search_ids([existing], "悬疑奇谈", "懸疑奇談")
            self.assert_search_ids([existing], "灯塔书社", "燈塔書社")
            self.assert_search_ids([existing], "远方丛书", "遠方叢書")
            self.assert_search_ids([existing], "台湾软体故事 余华", "臺灣軟體故事 餘華")
            self.assert_search_ids([existing], "台湾软体故事 簡介中的關鍵字")
            self.assert_search_ids([], "台湾软件故事")
            self.assertEqual(self.search("台湾软体故事")[0]["title"], metadata.title)
            for keyword in ("余华", "余華", "餘華"):
                authors = self.json("/api/author?q=" + Q(keyword))["items"]
                self.assertEqual([author["name"] for author in authors], ["餘華"])
            with patch.object(BaseHandler, "user_id", return_value=None):
                self.assert_search_ids([existing], "余华", "餘華")
                with temporary_book_scope(existing, "private"):
                    self.assert_search_ids([], "余华", "餘華")

            title = "霧港來信"
            body = "臺灣軟體與書籍原文。\n".encode()
            boundary = "talebook-test"
            multipart = (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="ebook"; filename="{Q(title)}.txt"\r\n'
                "Content-Type: text/plain\r\n\r\n"
            ).encode()
            upload = self.json(
                "/api/book/upload",
                method="POST",
                headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
                body=multipart + body + f"\r\n--{boundary}--\r\n".encode(),
            )
            self.assertEqual(upload["err"], "ok", upload)
            uploaded = upload["book_id"]
            self.addCleanup(self.delete_uploaded_book, db, uploaded)
            self.assert_search_ids([uploaded], "雾港来信", "霧港來信")

            edited = self.json(
                f"/api/book/{uploaded}/edit",
                method="POST",
                body=json.dumps({"title": "遠航書記", "authors": ["余華"], "aliases": ["風帆舊夢"]}),
            )
            self.assertEqual(edited["err"], "ok", edited)
            self.assertEqual(cache.field_for("title", uploaded), "遠航書記")
            self.assertEqual(cache.field_for("sort", uploaded), title_sort("遠航書記"))
            self.assertEqual(cache.field_for("author_sort", uploaded), cache.author_sort_from_authors(["余華"]))
            self.assert_search_ids([], "雾港来信", "霧港來信")
            self.assert_search_ids([uploaded], "远航书记", "遠航書記")
            self.assert_search_ids([uploaded], "风帆旧梦", "風帆舊夢")
            self.assert_search_ids([uploaded, existing], "余华", "余華", "餘華")
            self.assertEqual(self.search("远航书记")[0]["title"], "遠航書記")
            self.assertEqual(cache.format(uploaded, "TXT"), body)

    def delete_uploaded_book(self, db, book_id):
        db.delete_book(book_id, permanent=True)
        session = get_db()
        AliasService(session).delete_book_aliases(book_id)
        session.query(models.Item).filter_by(book_id=book_id).delete()
        session.commit()

    def test_upgrade_ignores_legacy_disabled_search_setting(self):
        from calibre.ebooks.metadata.book.base import Metadata

        path = "/api/admin/settings"
        key = "SIMPLIFIED_METADATA_SEARCH"
        db = self._app.settings["legacy"]
        existing = db.create_book_entry(Metadata("升級之前的舊書", ["餘華"]))
        self.addCleanup(db.delete_book, existing, permanent=True)

        with TemporaryDirectory() as directory:
            auto_path = Path(directory) / "auto.py"
            legacy_config = f"settings = {{{key!r}: False, 'site_title': 'Old library'}}\n"
            auto_path.write_text(legacy_config, encoding="utf-8")
            with (
                patch.dict(settings.settings, {"settings_path": directory}),
                patch.object(sys, "path", sys.path.copy()),
                patch.dict(sys.modules),
            ):
                sys.modules.pop("auto", None)
                sys.modules.pop("manual", None)
                upgraded = loader.SettingsLoader()

            # Keep the live fixture's application settings and apply the persisted overrides.
            overrides = {name: upgraded[name] for name in ("settings_path", "site_title")}
            overrides["nuxt_env_path"] = str(Path(directory) / ".env")
            self.assertNotIn(key, upgraded)
            with patch.dict(main.CONF, overrides):
                self.assertEqual(auto_path.read_text(encoding="utf-8"), legacy_config)
                self.assert_search_ids([existing], "升级之前的旧书", "升級之前的舊書")
                current = self.json(path)["settings"]
                self.assertNotIn(key, current)
                self.assertEqual(current["site_title"], "Old library")

                response = self.json(path, method="POST", body=json.dumps({key: False, "site_title": "New library"}))
                self.assertEqual(response["err"], "ok", response)
                self.assertNotIn(key, response["rsp"])
                saved = auto_path.read_text(encoding="utf-8")
                self.assertNotIn(key, saved)
                self.assertRegex(saved, r"'site_title'\s*:\s*'New library',")
                self.assert_search_ids([existing], "升级之前的旧书", "升級之前的舊書")
