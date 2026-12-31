import json
import os
import re
import urllib.parse
from html import unescape
from pathlib import Path
from unittest import mock

from tests.test_main import (
    BID_EPUB,
    BID_TXT,
    TestWithUserLogin,
    get_db,
    mock_permission,
    temporary_book_scope,
)
from tests.test_main import (
    setUpModule as init,
)
from tests.test_user_history_cards import history_records
from webserver.handlers.base import BaseHandler
from webserver.handlers.book import CONF
from webserver.models import Reader


def setUpModule():
    init()


class TestReadestEmbed(TestWithUserLogin):
    def readest_launch_params(self, response):
        self.assertEqual(response.code, 200)
        self.assertNotIn("Location", response.headers)
        self.assertEqual(response.headers["Cache-Control"], "private, no-store")
        self.assertEqual(response.headers["Cross-Origin-Embedder-Policy"], "require-corp")
        self.assertIn("script-src 'self' 'wasm-unsafe-eval'", response.headers["Content-Security-Policy"])
        self.assertNotIn(b'"nextExport":true', response.body)
        tag = re.search(r'<meta name="talebook-reader-launch" content="([^"]+)">', response.body.decode("utf-8"))
        self.assertIsNotNone(tag)
        return dict(urllib.parse.parse_qsl(unescape(tag[1])))

    def test_explicit_readest_includes_authorized_resource_and_signed_in_capability(self):
        response = self.fetch("/read/%d?reader=readest" % BID_EPUB, follow_redirects=False)
        bootstrap = self.json("/api/book/%d/reader-bootstrap?engine=readest" % BID_EPUB)
        self.assertEqual(
            self.readest_launch_params(response),
            {
                "file": bootstrap["resource"]["url"],
                "moke": "1",
                "mokeBookId": str(BID_EPUB),
                "mokeReturnTo": "/library",
                "mokeKOSync": "1",
            },
        )

    def test_readest_entry_keeps_book_read_permission_gate(self):
        url = "/read/%d?reader=readest" % BID_EPUB
        with mock_permission() as user:
            user.set_permission("R")
            self.assertEqual(self.fetch(url).code, 403)
        with temporary_book_scope(BID_EPUB, "private", collector_id=1):
            with mock.patch.object(BaseHandler, "user_id", return_value=2):
                self.assertEqual(self.fetch(url).code, 404)

    def test_candle_fallback_keeps_existing_reader(self):
        response = self.fetch("/read/%d?reader=candle" % BID_EPUB)
        self.assertEqual(response.code, 200)
        self.assertIn(b"candle-reader", response.body)
        self.assertIn("script-src 'self' 'nonce-", response.headers["Content-Security-Policy"])

    def test_readest_can_be_selected_as_default_reader(self):
        with mock.patch.dict(CONF, {"EPUB_VIEWER": "readest"}):
            response = self.fetch("/read/%d" % BID_EPUB, follow_redirects=False)
        self.assertEqual(self.readest_launch_params(response)["mokeBookId"], str(BID_EPUB))

    def test_readest_launch_passes_visitor_interface_language(self):
        with mock.patch.dict(CONF, {"EPUB_VIEWER": "readest"}):
            for language in ("zh-CN", "en-US", "ru-RU"):
                with self.subTest(language=language):
                    response = self.fetch(
                        "/read/%d" % BID_EPUB,
                        headers={"Cookie": "i18n_redirected=" + language, "Accept-Language": "en-US"},
                        follow_redirects=False,
                    )
                    self.assertEqual(self.readest_launch_params(response)["mokeSystemLanguage"], language)

            response = self.fetch("/read/%d" % BID_EPUB, headers={"Cookie": "i18n_redirected=unknown"})
            self.assertNotIn("mokeSystemLanguage", self.readest_launch_params(response))

    def test_explicit_candle_overrides_readest_default(self):
        with mock.patch.dict(CONF, {"EPUB_VIEWER": "readest"}):
            response = self.fetch("/read/%d?reader=candle" % BID_EPUB)
        self.assertEqual(response.code, 200)
        self.assertIn(b"candle-reader", response.body)

    def test_bootstrap_and_resource_support_epub_range_and_cache_revocation(self):
        bootstrap = self.fetch("/api/book/%d/reader-bootstrap?engine=readest" % BID_EPUB)
        self.assertEqual(bootstrap.code, 200)
        self.assertEqual(bootstrap.headers["Cache-Control"], "private, no-store")
        body = json.loads(bootstrap.body)
        self.assertEqual(body["schema"], "talebook.reader.bootstrap.v1")
        self.assertEqual(body["book"]["format"], "epub")
        self.assertEqual(body["resource"]["mime"], "application/epub+zip")
        self.assertTrue(body["resource"]["range"])
        self.assertEqual(body["navigation"]["fallback"], "/read/%d?reader=candle" % BID_EPUB)
        self.assertIn("revision=", body["resource"]["url"])
        self.assertEqual(
            [key for key, enabled in body["capabilities"].items() if enabled],
            [
                "readerCore",
                "navigation",
                "tableOfContents",
                "textSearch",
                "localPosition",
                "localSettings",
                "layoutSettings",
                "appearanceSettings",
                "languageSettings",
                "kosync",
            ],
        )

        full = self.fetch(body["resource"]["url"])
        ranged = self.fetch(body["resource"]["url"], headers={"Range": "bytes=0-3"})
        self.assertEqual(full.code, 200)
        self.assertEqual(full.headers["Content-Type"], "application/epub+zip")
        self.assertEqual(full.headers["Cache-Control"], "private, no-store")
        self.assertEqual(ranged.code, 206)
        self.assertEqual(ranged.body, full.body[:4])
        self.assertTrue(full.headers.get("ETag"))

    def test_read_permission_is_not_download_permission(self):
        with mock_permission() as user:
            user.set_permission("S")
            resource = self.fetch("/read/resource/%d.epub" % BID_EPUB)
            download = self.fetch("/api/book/%d.epub" % BID_EPUB)
            self.assertEqual(resource.code, 200)
            self.assertEqual(download.code, 403)

    def test_inactive_and_read_denied_users_get_403(self):
        with mock_permission() as user:
            user.set_permission("R")
            self.assertEqual(self.fetch("/read/resource/%d.epub" % BID_EPUB).code, 403)

        with mock_permission() as user:
            original_active = user.active
            user._user.active = False
            user._session.commit()
            try:
                self.assertEqual(self.fetch("/read/resource/%d.epub" % BID_EPUB).code, 403)
            finally:
                user._user.active = original_active
                user._session.commit()

    def test_bootstrap_returns_structured_activation_and_permission_errors(self):
        with mock_permission() as user:
            user.set_permission("R")
            denied = self.fetch("/api/book/%d/reader-bootstrap?engine=readest" % BID_EPUB)
        self.assertEqual(denied.code, 403)
        self.assertEqual(json.loads(denied.body)["err"], "user.no_permission")

        with mock_permission() as user:
            original_active = user.active
            user._user.active = False
            user._session.commit()
            try:
                inactive = self.fetch("/api/book/%d/reader-bootstrap?engine=readest" % BID_EPUB)
            finally:
                user._user.active = original_active
                user._session.commit()
        self.assertEqual(inactive.code, 403)
        self.assertEqual(json.loads(inactive.body)["err"], "user.activation_required")

    def test_guest_setting_applies_to_bootstrap_and_resource(self):
        reader_path = f"/read/{BID_EPUB}?reader=readest&chapter=one%26two"
        with mock.patch.dict(CONF, {"ALLOW_GUEST_READ": False}):
            with mock.patch.object(BaseHandler, "get_current_user", return_value=None):
                bootstrap = self.fetch(
                    "/api/book/%d/reader-bootstrap?engine=readest" % BID_EPUB,
                    follow_redirects=False,
                )
                resource = self.fetch("/read/resource/%d.epub" % BID_EPUB, follow_redirects=False)
                reader = self.fetch(reader_path, follow_redirects=False)
        self.assertEqual(bootstrap.code, 302)
        self.assertEqual(resource.code, 302)
        self.assertEqual(bootstrap.headers["Location"], "/login")
        self.assertEqual(reader.code, 302)
        location = urllib.parse.urlsplit(reader.headers["Location"])
        self.assertEqual(location.path, "/login")
        self.assertEqual(urllib.parse.parse_qs(location.query), {"redirect": [reader_path]})

    def test_guest_can_open_readest_without_kosync_capability(self):
        with mock.patch.dict(CONF, {"ALLOW_GUEST_READ": True}):
            # A session can still supply an ID after the account is deleted.
            for user_id in (None, 999999):
                with self.subTest(user_id=user_id), mock.patch.object(BaseHandler, "user_id", return_value=user_id):
                    bootstrap = self.fetch("/api/book/%d/reader-bootstrap?engine=readest" % BID_EPUB)
                    reader = self.fetch("/read/%d?reader=readest" % BID_EPUB, follow_redirects=False)
                    self.assertEqual(bootstrap.code, 200)
                    self.assertEqual(bootstrap.headers["Cache-Control"], "private, no-store")
                    self.assertIs(json.loads(bootstrap.body)["capabilities"]["kosync"], False)
                    self.assertEqual(self.readest_launch_params(reader)["mokeKOSync"], "0")

    def test_signed_in_readest_records_reading_history(self):
        with history_records(1, {"read_history": []}):
            response = self.fetch("/read/%d?reader=readest" % BID_EPUB, follow_redirects=False)
            self.assertEqual(self.readest_launch_params(response)["mokeKOSync"], "1")

            session = get_db()
            session.expire_all()
            records = session.get(Reader, 1).extra["read_history"]
            self.assertEqual([record["id"] for record in records], [BID_EPUB])

    def test_private_book_owner_admin_and_other_user(self):
        with temporary_book_scope(BID_EPUB, "private", collector_id=1):
            with mock.patch.object(BaseHandler, "user_id", return_value=1):
                self.assertEqual(self.fetch("/read/resource/%d.epub" % BID_EPUB).code, 200)
            with mock.patch.object(BaseHandler, "user_id", return_value=2):
                self.assertEqual(self.fetch("/read/resource/%d.epub" % BID_EPUB).code, 404)
        with temporary_book_scope(BID_EPUB, "private", collector_id=2):
            with mock.patch.object(BaseHandler, "user_id", return_value=1):
                self.assertEqual(self.fetch("/read/resource/%d.epub" % BID_EPUB).code, 200)

    def test_permission_revocation_invalidates_conditional_cache_use(self):
        initial = self.fetch("/read/resource/%d.epub" % BID_EPUB)
        etag = initial.headers["ETag"]
        with mock_permission() as user:
            user.set_permission("R")
            revoked = self.fetch(
                "/read/resource/%d.epub" % BID_EPUB,
                headers={"If-None-Match": etag},
            )
        self.assertEqual(revoked.code, 403)

    def test_resource_change_updates_bootstrap_revision(self):
        initial = self.json("/api/book/%d/reader-bootstrap?engine=readest" % BID_EPUB)
        epub_path = self._app.settings["legacy"].format_abspath(BID_EPUB, "EPUB", index_is_id=True)
        real_stat = os.stat
        original_stat = real_stat(epub_path)
        changed_stat = os.stat_result(original_stat, {"st_mtime_ns": original_stat.st_mtime_ns + 1_000_000_000})

        def stat_with_changed_epub(path, *args, **kwargs):
            if path == epub_path:
                return changed_stat
            # 保留其他路径的真实状态，避免误判升级维护标记等无关文件。
            return real_stat(path, *args, **kwargs)

        with mock.patch("webserver.handlers.book.os.stat", side_effect=stat_with_changed_epub):
            changed = self.json("/api/book/%d/reader-bootstrap?engine=readest" % BID_EPUB)
        self.assertNotEqual(initial["book"]["revision"], changed["book"]["revision"])
        self.assertNotEqual(initial["resource"]["url"], changed["resource"]["url"])

    def test_stale_resource_revision_is_rejected(self):
        bootstrap = json.loads(self.fetch("/api/book/%d/reader-bootstrap?engine=readest" % BID_EPUB).body)
        with mock.patch("webserver.handlers.book.reader_resource_revision", return_value="new-revision"):
            changed = self.fetch(bootstrap["resource"]["url"])
        self.assertEqual(changed.code, 409)

    def test_readest_entry_reports_conversion_pending(self):
        converting = {"id": 77, "title": "Converting", "fmt_mobi": "/tmp/book.mobi"}
        with mock.patch.object(BaseHandler, "get_book_or_404", return_value=converting):
            with mock.patch("webserver.handlers.book.ConvertService.is_book_converting", return_value=True):
                response = self.fetch("/read/77?reader=readest")
        self.assertEqual(response.code, 409)
        self.assertIn(b"reader.conversion_pending", response.body)
        self.assertIn(b"reader=candle", response.body)
        self.assertIn("default-src 'none'", response.headers["Content-Security-Policy"])

    def test_readest_default_preserves_the_dedicated_txt_reader(self):
        with mock.patch.dict(CONF, {"EPUB_VIEWER": "readest"}):
            response = self.fetch("/read/%d" % BID_TXT, follow_redirects=False)
        self.assertEqual(response.code, 302)
        self.assertEqual(response.headers["Location"], "/book/%d/readtxt" % BID_TXT)

    def test_embed_static_deployment_contract_has_csp_and_cache_boundaries(self):
        root = Path(__file__).parents[1]
        nginx_configs = [
            (root / "conf" / "nginx" / name).read_text(encoding="utf-8")
            for name in ("talebook.conf", "server-side-render.conf")
        ]
        nuxt = (root / "app" / "nuxt.config.ts").read_text(encoding="utf-8")
        readest_root = root / "app" / "public" / "readest"
        reader = (readest_root / "reader.html").read_text(encoding="utf-8")
        launcher = (readest_root / "talebook-launch.html").read_text(encoding="utf-8")
        launcher_script = (readest_root / "talebook-launch.js").read_text(encoding="utf-8")
        source = json.loads((readest_root / "TALEBOOK_SOURCE.json").read_text(encoding="utf-8"))
        not_found = (readest_root / "404.html").read_text(encoding="utf-8")
        cleanup_script = (readest_root / "legacy-worker-cleanup.js").read_text(encoding="utf-8")
        read_proxy = (root / "app" / "server" / "routes" / "read" / "[...path].ts").read_text(encoding="utf-8")
        service_worker = readest_root / "sw.js"
        service_worker_text = service_worker.read_text(encoding="utf-8")
        for nginx in nginx_configs:
            self.assertIn("location = /readest/reader.html", nginx)
            self.assertIn("location = /readest/talebook-launch.html", nginx)
            self.assertIn("location = /readest/legacy-worker-cleanup.js", nginx)
            self.assertIn("location ^~ /read/resource/", nginx)
            self.assertIn("location ^~ /_nuxt/", nginx)
            self.assertIn("try_files $uri =404", nginx)
            self.assertNotIn("stale-nuxt-recovery", nginx)
            self.assertIn("Content-Security-Policy", nginx)
            self.assertIn("script-src 'self' 'wasm-unsafe-eval'", nginx)
            self.assertIn("connect-src 'self' data:", nginx)
            self.assertIn("worker-src 'self' blob:", nginx)
            self.assertIn('Cross-Origin-Opener-Policy "same-origin"', nginx)
            self.assertIn('Cross-Origin-Embedder-Policy "require-corp"', nginx)
            self.assertIn("immutable", nginx)
            self.assertIn('add_header Service-Worker-Allowed "/" always', nginx)
        self.assertIn("/readest/**", nuxt)
        self.assertIn("'Service-Worker-Allowed': '/'", nuxt)
        self.assertIn("'/readest/legacy-worker-cleanup.js'", nuxt)
        self.assertIn("'/readest/talebook-launch.html'", nuxt)
        self.assertIn("script-src 'self' 'wasm-unsafe-eval'", nuxt)
        self.assertIn("connect-src 'self' data:", nuxt)
        self.assertIn("worker-src 'self' blob:", nuxt)
        self.assertIn("'Cross-Origin-Opener-Policy': 'same-origin'", nuxt)
        self.assertIn("'Cross-Origin-Embedder-Policy': 'require-corp'", nuxt)
        self.assertNotIn("'/read/**': { proxy:", nuxt)
        self.assertNotIn("stale-nuxt-recovery", nuxt)
        self.assertNotIn("errorHandler:", nuxt)
        self.assertIn("redirect: 'manual'", read_proxy)
        self.assertIn("buildReadProxyResponse", read_proxy)
        self.assertIn("/readest/talebook-launch.js", launcher)
        self.assertIn("reader-bootstrap?engine=readest", launcher_script)
        self.assertIn("application/epub+zip", launcher_script)
        self.assertIn("mokeBookId", launcher_script)
        self.assertIn("mokeSourceServerUrl", launcher_script)
        self.assertEqual(source["repository"], "https://github.com/hehetoshang/readest-reader")
        self.assertEqual(source["commit"], "a4fc84077ad4f4c490305961235086f25bd4da12")
        self.assertEqual(source["readerAppVersion"], "0.12.1")
        self.assertEqual(source["build"]["appPlatform"], "web")
        self.assertTrue((readest_root / "LICENSE").exists())
        self.assertTrue((readest_root / "THIRD_PARTY_NOTICES.md").exists())
        self.assertNotIn("swe-worker", reader)
        self.assertIn("/readest/legacy-worker-cleanup.js", reader)
        self.assertIn("/readest/legacy-worker-cleanup.js", not_found)
        self.assertLess(reader.index("/readest/legacy-worker-cleanup.js"), reader.index("/readest/_next/"))
        self.assertIn("getRegistrations", cleanup_script)
        self.assertIn("registration.unregister", cleanup_script)
        self.assertIn("globalThis.location.reload", cleanup_script)
        self.assertIn("forceCacheCleanup: true", cleanup_script)
        self.assertNotIn("recoverStaleNuxtPage", cleanup_script)
        for cache_name in ("client-pages", "offline-cache", "fonts-cache"):
            self.assertIn(cache_name, cleanup_script)
            self.assertIn(cache_name, service_worker_text)
        self.assertIn("registration.unregister", service_worker_text)
        self.assertFalse((readest_root / "stale-nuxt-recovery.js").exists())
        self.assertFalse((root / "app" / "server" / "error-handler.ts").exists())
        self.assertFalse(any(service_worker.parent.glob("swe-worker*")))
        main_bundles = list((service_worker.parent / "_next" / "static" / "chunks").glob("main-*.js"))
        self.assertTrue(main_bundles)
        self.assertTrue(all("serviceWorker.register" not in path.read_text(encoding="utf-8") for path in main_bundles))
        reader_bundles = list((service_worker.parent / "_next" / "static" / "chunks" / "pages").glob("reader-*.js"))
        self.assertEqual(len(reader_bundles), 1)
        reader_bundle = reader_bundles[0].read_text(encoding="utf-8")
        self.assertIn("mokeSourceServerUrl", reader_bundle)
        self.assertIn("online.range_unsupported", reader_bundle)

    def test_missing_book_and_unsupported_engine(self):
        self.assertEqual(self.fetch("/read/resource/999999.epub").code, 404)
        response = self.fetch("/api/book/%d/reader-bootstrap?engine=other" % BID_EPUB)
        self.assertEqual(response.code, 400)
