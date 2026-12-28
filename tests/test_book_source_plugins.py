import datetime
import hashlib
import json
import os
import socket
import ssl
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest import mock

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from tests.test_booksource_admin import CSS_SOURCE
from tests.test_booksource_engine import FakeSession, text
from webserver.models import Base, PluginRunItem, PluginSourceRecord
from webserver.plugins.register import SOURCE_PROVIDERS
from webserver.plugins.runtime.domains import MetadataQuery, SourceChapter
from webserver.plugins.runtime.protocol import PROTOCOL_VERSION, ProviderItem, ProviderResult
from webserver.plugins.runtime.safe_http import (
    EndpointPolicyError,
    HostQueueTimeout,
    SafeHttpClient,
    validate_remote_endpoint,
)
from webserver.plugins.source.base import OPDSProvider
from webserver.plugins.source.internet_archive import InternetArchiveProvider
from webserver.plugins.source.legado import PROVIDER as LEGADO_PROVIDER
from webserver.plugins.source.standard_ebooks import StandardEbooksProvider
from webserver.plugins.source.watch_folder import WatchFolderProvider
from webserver.plugins.source.webdav import WebDAVProvider
from webserver.services.booksource_search import TASK_TTL, SearchTaskService
from webserver.services.plugin_runtime import PluginRegistry, PluginRuntime, install_builtin, save_connection


SETTINGS = {"PLUGIN_SECRET_KEY": "source-test-key", "cookie_secret": "unused"}


def response(payload, content_type="application/json", status=200, headers=None):
    if isinstance(payload, (dict, list)):
        content = json.dumps(payload).encode()
    elif isinstance(payload, str):
        content = payload.encode()
    else:
        content = payload
    values = {"Content-Type": content_type, **(headers or {})}
    return SimpleNamespace(
        content=content,
        headers=values,
        status_code=status,
        json=lambda: json.loads(content.decode()),
    )


class FakeHttp:
    def __init__(self, values):
        self.values = values
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        value = self.values[url]
        return value() if callable(value) else value


def context(action="preview", config=None, cursor=None, platform=None):
    return {
        "action": action,
        "config": config or {},
        "cursor": cursor or {},
        "secrets": {},
        "platform": platform or {},
    }


def test_search_executor_reloads_concurrency_after_initialization():
    service = object.__new__(SearchTaskService)
    service._init()
    with service._executor_lock:
        first = service._ensure_executor_locked()
    service.configure(3)
    with service._executor_lock:
        second = service._ensure_executor_locked()

    try:
        assert first is not second
        assert second._max_workers == 3
    finally:
        first.shutdown(wait=True)
        second.shutdown(wait=True)


def test_shared_connection_health_aggregates_all_bound_sources():
    service = SearchTaskService()
    service._tasks["health-test"] = {
        "done": 2,
        "total": 2,
        "sources": {
            "legado:1": {"connection_id": 7, "state": "done", "error": ""},
            "legado:2": {"connection_id": 7, "state": "failed", "error": "fetch_failed"},
        },
    }

    assert service.pop_health_updates("health-test") == [{"connection_id": 7, "healthy": False, "message": "fetch_failed"}]
    assert service.pop_health_updates("health-test") == []
    service._tasks.pop("health-test", None)


def test_search_runtime_batch_finalizes_without_status_polling():
    service = SearchTaskService()
    finalized = threading.Event()
    observed = {}

    def finish(batch, outcomes):
        observed.update(outcomes)
        finalized.set()

    result = SimpleNamespace(items=[])
    source = {
        "source_id": "plugin:one",
        "source_name": "One",
        "connection_id": 7,
        "legacy_id": None,
        "call": lambda _key, _page: result,
        "runtime_batch": {"run_id": 7001, "finalize": finish},
    }
    task = service.create_task("book", 1, [source])

    assert finalized.wait(2), "batch finalizer must not depend on a status request"
    deadline = time.time() + 2
    settled = False
    while time.time() < deadline:
        with service._lock:
            settled = 7001 in service._tasks[task["task_id"]]["settled_runtime_batches"]
        if settled:
            break
        time.sleep(0.01)
    assert settled is True
    assert observed == {"plugin:one": result}
    service._tasks.pop(task["task_id"], None)


def test_search_runtime_batch_finalizer_failure_stays_retryable_until_persisted():
    service = SearchTaskService()
    first_attempt = threading.Event()
    calls = []

    def flaky_finish(_batch, outcomes):
        calls.append(outcomes)
        if len(calls) == 1:
            first_attempt.set()
            raise RuntimeError("temporary database failure")

    result = SimpleNamespace(items=[])
    source = {
        "source_id": "plugin:retry",
        "source_name": "Retry",
        "connection_id": 8,
        "legacy_id": None,
        "call": lambda _key, _page: result,
        "runtime_batch": {"run_id": 7003, "finalize": flaky_finish},
    }
    task = service.create_task("book", 1, [source])
    task_id = task["task_id"]

    assert first_attempt.wait(2)
    deadline = time.time() + 2
    while time.time() < deadline:
        with service._lock:
            state = service._tasks[task_id]
            retryable = 7003 not in state["settling_runtime_batches"]
            persisted = 7003 in state["settled_runtime_batches"]
        if retryable:
            break
        time.sleep(0.01)
    assert retryable is True
    assert persisted is False
    assert service.get_status(task_id)["finished"] is False

    updates = service.pop_runtime_updates(task_id)
    assert [update["run_id"] for update in updates] == [7003]
    updates[0]["batch"]["finalize"](updates[0]["batch"], updates[0]["outcomes"])
    service.settle_runtime_update(task_id, 7003, True)

    assert service.get_status(task_id)["finished"] is True
    assert service.pop_runtime_updates(task_id) == []
    assert calls == [{"plugin:retry": result}, {"plugin:retry": result}]
    service._tasks.pop(task_id, None)


def test_expired_search_task_drains_runtime_batch_before_cleanup():
    service = SearchTaskService()
    finalized = []
    service._tasks["expired-audit"] = {
        "created_at": time.time() - TASK_TTL - 1,
        "done": 1,
        "total": 1,
        "sources": {
            "source:1": {
                "source_id": "source:1",
                "state": "done",
                "runtime_batch_id": 7002,
                "_outcome": "ok",
            }
        },
        "runtime_batches": {7002: {"run_id": 7002, "finalize": lambda _batch, outcomes: finalized.append(outcomes)}},
        "settled_runtime_batches": set(),
        "settling_runtime_batches": set(),
    }

    service._cleanup()

    assert finalized == [{"source:1": "ok"}]
    assert "expired-audit" not in service._tasks


def test_catalog_declares_real_capabilities_and_keeps_excluded_servers_out():
    manifests = {
        provider.manifest["id"]: provider.manifest
        for provider in SOURCE_PROVIDERS
        if provider.manifest["runtime_kind"] != "builtin"
    }

    expected = {
        "talebook.source.kavita",
        "talebook.source.komga",
        "talebook.source.booklore",
        "talebook.source.standard-ebooks",
        "talebook.source.gutenberg",
        "talebook.source.internet-archive",
        "talebook.source.webdav",
        "talebook.source.watch-folder",
        "talebook.source.tomato-downloader",
        "talebook.source.venera",
    }
    if os.name == "nt":
        expected.remove("talebook.source.venera")
    assert set(manifests) == expected
    assert manifests["talebook.source.webdav"]["capabilities"] == [
        "sources.browse",
        "sources.acquire",
    ]
    assert manifests["talebook.source.watch-folder"]["capabilities"] == [
        "sources.browse",
        "sources.acquire",
    ]
    catalog = json.dumps(list(manifests.values()), ensure_ascii=False).lower()
    assert "calibre content server" not in catalog
    assert "calibre-web" not in catalog


def test_legado_prepares_and_searches_metadata_only_for_the_metadata_interface():
    source = mock.sentinel.source
    session = mock.sentinel.session
    settings = {**SETTINGS, "BOOKSOURCE_METADATA_TOP_K": 7}

    with mock.patch("webserver.plugins.source.legado.collect_metadata_sources", return_value=[source]) as collect:
        platform = LEGADO_PROVIDER.prepare_context(session, settings, "search_books")
        assert LEGADO_PROVIDER.prepare_context(session, settings, "search") == {}

    collect.assert_called_once_with(session, 7)
    service = mock.Mock()
    outcome = mock.sentinel.outcome
    service.search.return_value = outcome
    with mock.patch("webserver.plugins.source.legado.BookSourceMetadataService", return_value=service) as service_class:
        result = LEGADO_PROVIDER.search_books(
            MetadataQuery(title="活着", authors=("余华",)),
            context(platform=platform, config={"search_concurrency": 3, "search_result_limit": 2}),
        )

    assert result is outcome
    service_class.assert_called_once_with(
        [source],
        settings["cookie_secret"],
        config={"BOOKSOURCE_METADATA_WORKERS": 3, "BOOKSOURCE_SEARCH_RESULT_LIMIT": 2},
    )
    service.search.assert_called_once_with("活着", "余华")


def test_public_sources_are_ready_to_preview_without_configuration():
    manifests = {provider.manifest["id"]: provider.manifest for provider in SOURCE_PROVIDERS}

    for plugin_id in ("talebook.source.gutenberg", "talebook.source.standard-ebooks"):
        assert not manifests[plugin_id]["config_schema"].get("required")
        assert not manifests[plugin_id]["auth_schema"].get("required")
        expected_ui = {
            "icon": "mdi-bookshelf",
            "manage_kind": "book_source",
            "configuration_mode": "none",
            "primary_action": "preview",
            "catalog_access": "public_free",
        }
        assert {key: manifests[plugin_id]["ui"][key] for key in expected_ui} == expected_ui
        assert manifests[plugin_id]["ui"]["brand_icon"].startswith("/images/plugin-icons/")

    assert manifests["talebook.source.internet-archive"]["ui"]["catalog_access"] == "rights_vary"
    assert manifests["talebook.source.internet-archive"]["ui"]["primary_action"] == "details"


def test_standard_ebooks_open_atom_enclosure_is_a_downloadable_book():
    endpoint = StandardEbooksProvider().endpoint
    body = """<?xml version="1.0"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <entry>
        <id>https://standardebooks.org/ebooks/example/book</id>
        <title>Example Book</title>
        <author><name>Ada Author</name></author>
        <rights>Public domain in the United States</rights>
        <updated>2026-08-29T00:00:00Z</updated>
        <link rel="enclosure" type="application/epub+zip" href="https://standardebooks.org/ebooks/example/book/downloads/example_book.epub" />
      </entry>
    </feed>"""
    provider = StandardEbooksProvider()
    provider.http = FakeHttp({endpoint: response(body, "application/atom+xml")})

    item = provider.execute(context()).items[0].data

    assert item["title"] == "Example Book"
    assert item["authors"] == ["Ada Author"]
    assert item["access"] == "download"
    assert item["format"] == "epub"
    assert item["acquisition_url"].endswith("example_book.epub")


def test_endpoint_policy_rejects_private_credentials_and_redirect_targets():
    def public(*args, **kwargs):
        return [(2, 1, 6, "", ("93.184.216.34", 443))]

    def private(*args, **kwargs):
        return [(2, 1, 6, "", ("127.0.0.1", 80))]

    assert validate_remote_endpoint("https://books.example/opds", resolver=public).startswith("https://")
    with pytest.raises(EndpointPolicyError):
        validate_remote_endpoint("http://127.0.0.1/opds", resolver=private)
    with pytest.raises(EndpointPolicyError):
        validate_remote_endpoint("https://user:pass@books.example/opds", resolver=public)

    redirect = response(b"", status=302, headers={"Location": "http://127.0.0.1/private"})
    session = SimpleNamespace(request=lambda *args, **kwargs: redirect)
    with pytest.raises(EndpointPolicyError):
        SafeHttpClient(
            session=session, resolver=lambda host, *args, **kwargs: public() if host != "127.0.0.1" else private()
        ).request("GET", "https://books.example/opds")


class BlockingHttpSession:
    def __init__(self, started=None, release=None):
        self.started = started or threading.Event()
        self.release = release

    @staticmethod
    def resolver(host, port, **kwargs):
        return [(2, 1, 6, "", ("93.184.216.34", port or 443))]

    def request(self, *args, **kwargs):
        self.started.set()
        if self.release is not None:
            assert self.release.wait(2), "blocked HTTP request was not released"
        return response({"ok": True})


def test_plugin_host_queue_waits_and_keeps_other_keys_independent():
    release = threading.Event()
    first_started = threading.Event()
    second_started = threading.Event()
    first = SafeHttpClient(
        session=BlockingHttpSession(first_started, release),
        plugin_key="talebook.test.queue",
        max_concurrency=1,
    )
    second = SafeHttpClient(
        session=BlockingHttpSession(second_started),
        plugin_key="talebook.test.queue",
        max_concurrency=1,
    )

    with ThreadPoolExecutor(max_workers=2) as executor:
        first_future = executor.submit(first.request, "GET", "https://books.example/first")
        assert first_started.wait(1)
        second_future = executor.submit(second.request, "GET", "https://books.example/second")
        assert not second_started.wait(0.05), "same plugin+host request must wait for a slot"

        # The same host under another plugin and another host under the same
        # plugin are distinct queues and must not be held behind the first call.
        other_plugin = SafeHttpClient(
            session=BlockingHttpSession(),
            plugin_key="talebook.test.other",
            max_concurrency=1,
        )
        other_host = SafeHttpClient(
            session=BlockingHttpSession(),
            plugin_key="talebook.test.queue",
            max_concurrency=1,
        )
        assert other_plugin.request("GET", "https://books.example/other-plugin").status_code == 200
        assert other_host.request("GET", "https://catalog.example/other-host").status_code == 200

        release.set()
        assert first_future.result(timeout=1).status_code == 200
        assert second_future.result(timeout=1).status_code == 200
        assert second_started.is_set()


def test_plugin_host_queue_waits_until_request_deadline_before_timing_out():
    release = threading.Event()
    first_started = threading.Event()
    first = SafeHttpClient(
        session=BlockingHttpSession(first_started, release),
        plugin_key="talebook.test.deadline",
        max_concurrency=1,
    )
    waiting = SafeHttpClient(
        session=BlockingHttpSession(),
        plugin_key="talebook.test.deadline",
        max_concurrency=1,
    )

    with ThreadPoolExecutor(max_workers=2) as executor:
        first_future = executor.submit(first.request, "GET", "https://books.example/first")
        assert first_started.wait(1)
        started = time.monotonic()
        with pytest.raises(HostQueueTimeout):
            waiting.request("GET", "https://books.example/waiting", timeout=0.05)
        assert time.monotonic() - started >= 0.04
        release.set()
        assert first_future.result(timeout=1).status_code == 200


def test_legado_global_config_declares_safe_bounded_defaults():
    schema = LEGADO_PROVIDER.manifest["config_schema"]["properties"]

    assert schema["search_result_limit"] == {"type": "integer", "minimum": 1, "maximum": 100, "default": 5}
    assert schema["search_concurrency"]["default"] == 20
    assert schema["save_concurrency"]["default"] == 10
    assert schema["host_concurrency"] == {"type": "integer", "minimum": 1, "maximum": 100, "default": 10}
    assert schema["private_network_protection"] == {"type": "boolean", "default": True}


def test_legado_search_limits_each_source_result_count():
    session = FakeSession({"/search": text("search.html")})
    with mock.patch("webserver.plugins.source.legado.booksource_engine.build_session", return_value=session):
        result = LEGADO_PROVIDER.search(
            "剑来",
            {},
            context(config={"source_raw": CSS_SOURCE, "search_result_limit": 1}),
        )

    assert len(result.items) == 1
    assert result.items[0].title == "剑来"


def test_legado_search_and_save_reads_share_the_plugin_host_queue():
    search_started = threading.Event()
    chapter_started = threading.Event()
    release_search = threading.Event()

    class QueuedLegadoSession(FakeSession):
        def request(self, method, url, **kwargs):
            if "/search" in url:
                search_started.set()
                assert release_search.wait(2), "search request was not released"
            elif "/chapter" in url:
                chapter_started.set()
            return super().request(method, url, **kwargs)

    session = QueuedLegadoSession({"/search": text("search.html"), "/chapter": text("content.html")})
    config = {"source_raw": CSS_SOURCE, "host_concurrency": 1}
    chapter = SourceChapter(external_id="http://x.com/chapter", title="第一章")

    with mock.patch("webserver.plugins.source.legado.booksource_engine.build_session", return_value=session):
        with ThreadPoolExecutor(max_workers=2) as executor:
            search_future = executor.submit(LEGADO_PROVIDER.search, "剑来", {}, context(config=config))
            assert search_started.wait(1)
            chapter_future = executor.submit(LEGADO_PROVIDER.get_chapter, chapter, context(config=config))
            assert not chapter_started.wait(0.05), "save chapter must queue behind search for the same plugin+host"
            release_search.set()
            assert search_future.result(timeout=1).items
            assert chapter_future.result(timeout=1).content
            assert chapter_started.is_set()


def test_legado_admin_config_can_disable_only_the_private_address_check():
    session = FakeSession({"/search": text("search.html")})
    session.resolver = lambda host, port, **kwargs: [(2, 1, 6, "", ("127.0.0.1", port or 80))]
    raw = {**CSS_SOURCE, "bookSourceUrl": "http://127.0.0.1", "searchUrl": "/search?key={{key}}"}

    with mock.patch("webserver.plugins.source.legado.booksource_engine.build_session", return_value=session):
        result = LEGADO_PROVIDER.search(
            "剑来",
            {},
            context(
                config={
                    "source_raw": raw,
                    "private_network_protection": False,
                }
            ),
        )

    assert len(result.items) == 2


def test_legado_provider_does_not_allow_config_to_bypass_private_target_policy():
    raw = {
        "bookSourceName": "private target",
        "bookSourceUrl": "http://127.0.0.1",
        "searchUrl": "http://127.0.0.1/search?key={{key}}",
        "ruleSearch": {},
    }

    with pytest.raises(EndpointPolicyError) as exc:
        LEGADO_PROVIDER.search(
            "probe",
            {},
            context(
                config={
                    "source_raw": raw,
                    "engine_config": {"BOOKSOURCE_ALLOWED_HOSTS": ["127.0.0.1"]},
                }
            ),
        )

    assert "non-public" in str(exc.value)


def test_private_self_hosted_endpoint_requires_exact_platform_allowlist():
    def private(*args, **kwargs):
        return [(2, 1, 6, "", ("192.168.1.8", 443))]

    with pytest.raises(EndpointPolicyError):
        validate_remote_endpoint("https://kavita.lan/opds", resolver=private)
    assert validate_remote_endpoint("https://kavita.lan/opds", allowed_hosts=["kavita.lan"], resolver=private)


def test_safe_http_client_connects_to_pinned_address_with_original_host_header():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = self.headers.get("Host", "").encode("ascii")
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    resolved = []

    def resolver(host, port, **kwargs):
        resolved.append((host, port))
        assert len(resolved) == 1, "transport must not resolve the hostname again"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]

    try:
        client = SafeHttpClient(allowed_hosts=("pinned.invalid",), resolver=resolver)
        host = "pinned.invalid:%d" % server.server_port
        response = client.get("http://%s/echo" % host, timeout=5)
        assert response.status_code == 200
        assert response.content == host.encode("ascii")
        assert resolved == [("pinned.invalid", server.server_port)]
    finally:
        server.shutdown()
        server.server_close()


def test_pinned_https_preserves_host_header_and_tls_identity():
    with tempfile.TemporaryDirectory() as tmp:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "pinned.invalid")])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("pinned.invalid")]), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256())
        )
        cert_path = os.path.join(tmp, "cert.pem")
        key_path = os.path.join(tmp, "key.pem")
        with open(cert_path, "wb") as stream:
            stream.write(cert.public_bytes(serialization.Encoding.PEM))
        with open(key_path, "wb") as stream:
            stream.write(
                key.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.TraditionalOpenSSL,
                    serialization.NoEncryption(),
                )
            )

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                body = self.headers.get("Host", "").encode("ascii")
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        sni_names = []
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(cert_path, key_path)
        context.set_servername_callback(lambda _sock, server_name, _context: sni_names.append(server_name))
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        resolved = []

        def resolver(hostname, port, **kwargs):
            resolved.append((hostname, port))
            assert len(resolved) == 1, "transport must not resolve the hostname again"
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]

        try:
            client = SafeHttpClient(allowed_hosts=("pinned.invalid",), resolver=resolver)
            client.session.verify = cert_path
            host = "pinned.invalid:%d" % server.server_port
            response = client.get("https://%s/tls" % host, timeout=5)
            assert response.status_code == 200
            assert response.content == host.encode("ascii")
            assert resolved == [("pinned.invalid", server.server_port)]
            assert sni_names == ["pinned.invalid"]
        finally:
            server.shutdown()
            server.server_close()


def test_configurable_source_endpoints_ignore_connection_private_allowlists():
    endpoint = "https://catalog.example/opds"
    opds_http = FakeHttp({endpoint: response({"publications": []})})
    opds = OPDSProvider(
        "test.dynamic.opds",
        "Dynamic OPDS",
        "test provider",
        "https://example.com",
        http=opds_http,
    )
    opds.discover(context(config={"endpoint": endpoint, "allowed_hosts": ["catalog.example"]}))

    webdav_http = FakeHttp({endpoint: response('<multistatus xmlns="DAV:"/>', "application/xml")})
    webdav = WebDAVProvider(webdav_http)
    webdav.discover(context(config={"endpoint": endpoint, "allowed_hosts": ["catalog.example"]}))

    assert "allowed_hosts" not in opds.manifest["config_schema"]["properties"]
    assert "allowed_hosts" not in webdav.manifest["config_schema"]["properties"]
    assert "allowed_hosts" not in opds_http.calls[0][2]
    assert "allowed_hosts" not in webdav_http.calls[0][2]


def test_opds2_keeps_download_and_external_link_distinct():
    endpoint = "https://books.example/opds"
    http = FakeHttp(
        {
            endpoint: response(
                {
                    "publications": [
                        {
                            "metadata": {
                                "identifier": "urn:isbn:9781234567890",
                                "title": "Downloadable",
                                "author": [{"name": "Ada"}],
                                "rights": "CC0",
                            },
                            "links": [
                                {
                                    "rel": "http://opds-spec.org/acquisition/open-access",
                                    "href": "/book.epub",
                                    "type": "application/epub+zip",
                                }
                            ],
                        },
                        {
                            "metadata": {"identifier": "external", "title": "External only"},
                            "links": [{"rel": "alternate", "href": "/details"}],
                        },
                    ]
                }
            )
        }
    )
    provider = OPDSProvider("test.books.opds", "Test OPDS", "test", "https://example.com", http=http)
    result = provider.execute(context(config={"endpoint": endpoint, "formats": ["epub"], "target_library": "main"}))

    assert len(result.items) == 2
    downloadable, external = [item.data for item in result.items]
    assert downloadable["access"] == "download"
    assert downloadable["acquisition_url"] == "https://books.example/book.epub"
    assert downloadable["format"] == "epub"
    assert downloadable["isbn"] == "9781234567890"
    assert external["access"] == "external_link"
    assert external["acquisition_url"] == ""
    assert all(item.data["review_status"] == "pending" for item in result.items)


def test_opds_source_provider_returns_typed_detail_and_download_file():
    endpoint = "https://books.example/opds"
    acquisition = "https://books.example/book.epub"
    payload = {
        "publications": [
            {
                "metadata": {"identifier": "urn:book:1", "title": "Typed Book", "author": [{"name": "Ada"}]},
                "links": [
                    {
                        "rel": "http://opds-spec.org/acquisition/open-access",
                        "href": acquisition,
                        "type": "application/epub+zip",
                    }
                ],
            }
        ]
    }
    provider = OPDSProvider(
        "test.books.typed-opds",
        "Typed OPDS",
        "test",
        "https://example.com",
        http=FakeHttp(
            {
                endpoint: response(payload),
                acquisition: response(b"epub-bytes", "application/epub+zip"),
            }
        ),
    )
    ctx = context(config={"endpoint": endpoint, "formats": ["epub"]})

    item = provider.browse("", {}, ctx).items[0]
    detail = provider.get_book(item.external_id, ctx)
    book_file = provider.download(detail, ctx)

    assert detail.title == "Typed Book"
    assert detail.downloadable is True
    assert book_file.filename == "book.epub"
    assert book_file.format == "epub"
    assert book_file.content == b"epub-bytes"


def test_internet_archive_never_exposes_restricted_file_as_download():
    search_url = InternetArchiveProvider.endpoint
    restricted_meta = "https://archive.org/metadata/loaned"
    open_meta = "https://archive.org/metadata/open"
    http = FakeHttp(
        {
            search_url: response(
                {
                    "response": {
                        "docs": [
                            {"identifier": "loaned", "title": "Loaned"},
                            {"identifier": "open", "title": "Open"},
                        ]
                    }
                }
            ),
            restricted_meta: response(
                {
                    "metadata": {"access-restricted-item": "true", "rights": "Borrowing required"},
                    "files": [{"name": "loaned.epub", "private": "false"}],
                }
            ),
            open_meta: response(
                {
                    "metadata": {
                        "access-restricted-item": "false",
                        "licenseurl": "https://creativecommons.org/publicdomain/mark/1.0/",
                    },
                    "files": [{"name": "open.epub", "private": "false"}],
                }
            ),
        }
    )
    items = InternetArchiveProvider(http=http).execute(context(config={"formats": ["epub"]})).items
    values = {item.data["title"]: item.data for item in items}

    assert values["Loaned"]["access"] == "restricted"
    assert values["Loaned"]["acquisition_url"] == ""
    assert values["Open"]["access"] == "download"
    assert values["Open"]["acquisition_url"].endswith("/open/open.epub")


def test_webdav_filters_extensions_and_uses_etag_cursor():
    endpoint = "https://dav.example/books/"
    body = """<?xml version="1.0"?>
    <d:multistatus xmlns:d="DAV:">
      <d:response><d:href>/books/</d:href><d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype></d:prop></d:propstat></d:response>
      <d:response><d:href>/books/new.epub</d:href><d:propstat><d:prop><d:resourcetype/><d:getetag>"abc"</d:getetag><d:getlastmodified>now</d:getlastmodified></d:prop></d:propstat></d:response>
      <d:response><d:href>/books/ignore.exe</d:href><d:propstat><d:prop><d:resourcetype/><d:getetag>"bad"</d:getetag></d:prop></d:propstat></d:response>
    </d:multistatus>"""
    provider = WebDAVProvider(http=FakeHttp({endpoint: response(body, "application/xml")}))
    first = provider.execute(context(config={"endpoint": endpoint, "formats": ["epub"]}))
    second = provider.execute(context(config={"endpoint": endpoint, "formats": ["epub"]}, cursor=first.next_cursor))

    assert [item.data["title"] for item in first.items] == ["new"]
    assert first.items[0].data["format"] == "epub"
    assert first.items[0].data["remote_etag"] == "abc"
    assert first.items[0].data["content_hash"] == ""
    assert second.items == []


def test_watch_folder_enforces_root_hashes_content_and_discovers_incrementally(tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    book = allowed / "same.epub"
    book.write_bytes(b"book bytes")
    (allowed / "ignore.exe").write_bytes(b"ignore")
    provider = WatchFolderProvider()
    ctx = context(
        config={"path": str(allowed), "formats": ["epub"], "target_library": "main"},
        platform={"import_allowed_roots": [str(allowed)]},
    )
    first = provider.execute(ctx)
    second = provider.execute({**ctx, "cursor": first.next_cursor})

    assert len(first.items) == 1
    assert first.items[0].data["content_hash"] == hashlib.sha256(b"book bytes").hexdigest()
    assert first.items[0].data["target_library"] == "main"
    assert second.items == []

    outside = tmp_path / "outside"
    outside.mkdir()
    with pytest.raises(Exception, match="allowlist"):
        provider.execute(context(config={"path": str(outside)}, platform={"import_allowed_roots": [str(allowed)]}))

    escaped = allowed / "escaped.epub"
    escaped.symlink_to(outside / "escaped.epub")
    (outside / "escaped.epub").write_bytes(b"outside")
    with pytest.raises(Exception, match="allowlist"):
        provider.execute(ctx)


class DuplicateProvider:
    download_mode = "single_book"
    manifest = {
        "protocol_version": PROTOCOL_VERSION,
        "id": "test.source.duplicates",
        "name": "Duplicate books",
        "version": "1.0.0",
        "categories": ["sources"],
        "capabilities": ["sources.browse", "sources.acquire"],
        "download_mode": "single_book",
        "runtime_kind": "builtin",
        "actions": ["preview", "run"],
        "auth_schema": {"type": "object", "properties": {}},
        "config_schema": {"type": "object", "properties": {}},
        "permissions": ["books.read", "books.write"],
        "connection_owners": ["instance"],
        "data_policy": {},
        "compatibility": {},
        "homepage": "",
        "license": "GPL-3.0",
    }

    def execute(self, context):
        common = {
            "isbn": "9781234567890",
            "format": "epub",
            "content_hash": "abc",
            "source": "test",
            "access": "download",
            "license": "CC0",
            "target_library": "main",
            "review_status": "pending",
        }
        return ProviderResult(
            items=[
                ProviderItem("one", "book_source", {**common, "title": "One"}),
                ProviderItem("two", "book_source", {**common, "title": "Two"}),
            ]
        )

    def search(self, query, cursor, context):
        raise NotImplementedError

    def browse(self, category_id, cursor, context):
        raise NotImplementedError

    def get_categories(self, context):
        return []

    def get_book(self, external_id, context):
        raise NotImplementedError

    def download(self, book, context):
        raise NotImplementedError

    def get_toc(self, book, context):
        return []

    def get_chapter(self, chapter, context):
        raise NotImplementedError

    def self_check(self, context):
        raise NotImplementedError


def test_runtime_previews_and_skips_same_isbn_hash_format_before_pending_write():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    registry = PluginRegistry()
    registry.register(DuplicateProvider())
    installation = install_builtin(session, DuplicateProvider.manifest["id"], 1, registry=registry)
    connection = save_connection(session, SETTINGS, installation.id, "instance", 0, {})
    runtime = PluginRuntime(session, SETTINGS, registry=registry)

    preview = runtime.prepare_run(connection.id, "preview", 1)
    runtime.execute(preview.id)
    preview_items = session.query(PluginRunItem).filter(PluginRunItem.run_id == preview.id).order_by(PluginRunItem.id).all()
    assert [item.status for item in preview_items] == ["previewed", "skipped"]
    assert preview_items[1].operation == "duplicate"
    assert preview_items[1].data["duplicate_reason"] in {"content_hash", "isbn"}
    assert session.query(PluginSourceRecord).count() == 0

    run = runtime.prepare_run(connection.id, "run", 1)
    runtime.execute(run.id)
    assert run.counts["written"] == 1
    assert run.counts["skipped"] == 1
    assert session.query(PluginSourceRecord).count() == 1
    session.close()
    engine.dispose()


def test_public_source_connection_needs_no_secret_key_or_secret_row():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    registry = PluginRegistry()
    registry.register(DuplicateProvider())
    installation = install_builtin(session, DuplicateProvider.manifest["id"], 1, registry=registry)

    connection = save_connection(
        session,
        {"PLUGIN_SECRET_KEY": "", "cookie_secret": "cookie_secret"},
        installation.id,
        "instance",
        0,
        {},
    )

    assert connection.secret_id is None
    session.close()
    engine.dispose()
