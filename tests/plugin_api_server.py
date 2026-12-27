"""Serve real plugin HTTP routes on a disposable library for the Playwright API suite."""

import argparse
import shutil
import tempfile
from pathlib import Path
from unittest import mock

from tornado.ioloop import IOLoop

from tests import test_main
from tests.plugin_fixtures import MockMultiTabProvider
from webserver import main, models
from webserver.plugins.combo.weread.provider import WereadProvider
from webserver.plugins.runtime.domains import BookMetadata, CheckReport, Page, Review, SourceBook
from webserver.plugins.runtime.protocol import ProviderResult, UpstreamAuthError, UpstreamError
from webserver.services.plugin_runtime import REGISTRY
from webserver.services.update_checker import UpdateChecker


class BrowserPlugin(MockMultiTabProvider):
    """Deterministic upstream methods, with production routing, auth, storage and auditing."""

    download_mode = "none"
    manifest = {
        **MockMultiTabProvider.manifest,
        "id": "talebook.test.browser-api",
        "name": "Playwright fixture",
        "categories": ["metadata", "reviews", "sources"],
        "capabilities": ["metadata.lookup", "reviews.lookup", "sources.search"],
        "auth_schema": {"type": "object", "properties": {}},
        "permissions": ["books.read"],
        "download_mode": download_mode,
        "extra_features": {
            "lookup": {
                "mode": "read",
                "required_scopes": ["books.read"],
                "schema": {"type": "object", "properties": {"term": {"type": "string"}}, "required": ["term"]},
            },
        },
        "ui": {},
    }

    def initial_enabled(self, settings):
        return True

    def self_check(self, context):
        return CheckReport(healthy=True, message="fixture ready")

    def execute(self, context):
        if context["action"] == "run" and context["input_data"].get("fail_once"):
            raise UpstreamError("retry fixture failure")
        return ProviderResult(health_message="fixture ready")

    def search_books(self, query, context):
        return [BookMetadata.from_dict({"title": query.title, "isbn": query.isbn, "authors": list(query.authors)})]

    def get_reviews(self, query, context):
        return Page(items=[Review.from_dict({"source": "Fixture Reviews", "external_id": query["isbn"]})])

    def search(self, query, cursor, context):
        return Page(items=[SourceBook(external_id="fixture-book", title=query, format="epub")])

    def browse(self, category_id, cursor, context):
        return Page()

    def get_categories(self, context):
        return []

    def get_book(self, external_id, context):
        raise NotImplementedError

    def download(self, book, context):
        raise NotImplementedError

    def get_toc(self, book, context):
        raise NotImplementedError

    def get_chapter(self, chapter, context):
        raise NotImplementedError

    def execute_feature(self, action, params, context):
        return {"term": params["term"]}


class BrowserWeread(WereadProvider):
    def initial_enabled(self, settings):
        return True

    def _gateway(self, api_key, api_name, **params):
        if api_key != "playwright-weread-fixture":
            raise UpstreamAuthError("fixture rejected the API key")
        if api_name != "/store/search":
            raise UpstreamError("fixture only implements the search gateway")
        return {"results": [{"books": [{"bookInfo": {"bookId": "12345678", "title": params["keyword"]}}]}]}


def serve(address, port):
    fixture = Path(test_main.testdir)
    with tempfile.TemporaryDirectory(prefix="talebook-plugin-api-") as directory:
        root = Path(directory)
        shutil.copytree(fixture / "library", root / "library", ignore=shutil.ignore_patterns("*.db*", "audiobooks"))
        (root / "cases").mkdir()
        for filename in ("users.db", "metadata.db"):
            shutil.copyfile(fixture / "cases" / filename, root / "cases" / filename)
        test_main.testdir = str(root)
        REGISTRY.register(BrowserPlugin())
        REGISTRY.register(BrowserWeread())
        with mock.patch.object(UpdateChecker, "start_background_check"):
            test_main.setup_server()
        main.CONF.update(
            {
                "convert_path": str(root / "convert"),
                "settings_path": str(root),
                "PLUGIN_SECRET_KEY": "playwright-fixture-only-key",
            }
        )
        with test_main._app.settings["SessionMaker"]() as session:
            for user_id, username in ((1, "fixture_admin"), (2, "fixture_reader")):
                account = session.get(models.Reader, user_id)
                account.username = username
                account.admin = user_id == 1
                account.active = True
                account.permission = ""
                account.set_secure_password("playwright-fixture")
            session.commit()
        server = test_main._app.listen(port, address=address)
        try:
            IOLoop.current().start()
        finally:
            server.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--address", default="127.0.0.1")
    parser.add_argument("--port", default=8092, type=int)
    options = parser.parse_args()
    serve(options.address, options.port)
