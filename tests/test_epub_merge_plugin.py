import json
import tempfile
import zipfile
from pathlib import Path
from unittest import mock

from tests.test_epub_merge import make_volume
from tests.test_main import BID_EPUB, BID_TXT, TestApp, get_db, temporary_book_scope
from tests.test_main import setUpModule as init_main
from webserver.handlers.base import BaseHandler
from webserver.models import Item


SECOND_EPUB_ID = 6
EXEC = "/api/plugins/talebook.tool.epub-merge/exec/tool."


def setUpModule():
    init_main()


class TestEpubMergePlugin(TestApp):
    def execute(self, action, book_ids, uid=1, **options):
        with mock.patch.object(BaseHandler, "user_id", return_value=uid):
            return self.json(EXEC + action, method="POST", body=json.dumps({"book_ids": book_ids, **options}))

    def test_merge_actions_require_admin(self):
        for action in ("preview", "run"):
            with self.subTest(action=action):
                result = self.execute(action, [BID_EPUB, SECOND_EPUB_ID], uid=2)
                self.assertEqual(result["err"], "permission.not_admin")

    def test_each_source_must_be_visible_and_have_epub(self):
        with mock.patch.object(BaseHandler, "can_view_book", side_effect=lambda book_id: book_id != SECOND_EPUB_ID):
            result = self.execute("preview", [BID_EPUB, SECOND_EPUB_ID])
        self.assertEqual(result["err"], "booktools.failed")
        self.assertIn(f"ID={SECOND_EPUB_ID}", result["msg"])

        for ids in ([BID_EPUB, BID_TXT], [BID_EPUB, BID_EPUB], [BID_EPUB], [BID_EPUB, True]):
            with self.subTest(ids=ids):
                self.assertEqual(self.execute("preview", ids)["err"], "booktools.failed")

    def test_import_failure_removes_stub_and_retry_creates_private_book(self):
        db = self.get_app().settings["legacy"]
        original_ids = set(db.new_api.all_book_ids())
        with tempfile.TemporaryDirectory() as directory, temporary_book_scope(SECOND_EPUB_ID, "private", collector_id=2):
            first = Path(directory) / "first.epub"
            second = Path(directory) / "second.epub"
            red = make_volume(first, "First", b"\xff\0\0", epub2=True)
            blue = make_volume(second, "Second", b"\0\0\xff")
            sources = {BID_EPUB: str(first), SECOND_EPUB_ID: str(second)}
            book_ids = [SECOND_EPUB_ID, BID_EPUB]
            with mock.patch(
                "webserver.handlers.plugin_booktools.get_format_path", side_effect=lambda _db, bid, _fmt: sources[bid]
            ):
                preview = self.execute("preview", book_ids)
                self.assertEqual(preview["err"], "ok", preview)
                self.assertEqual([source["id"] for source in preview["books"]], book_ids)
                with mock.patch.object(db, "add_format_with_hooks", return_value=False):
                    failed = self.execute("run", book_ids, params={"title": "Combined"})
                self.assertEqual(failed["err"], "booktools.failed", failed)
                self.assertEqual(set(db.new_api.all_book_ids()), original_ids)
                result = self.execute("run", book_ids, params={"title": "Combined"})

            self.assertEqual(result["err"], "ok", result)
            new_id = result["book_id"]
            try:
                self.assertEqual(set(db.new_api.all_book_ids()), original_ids | {new_id})
                entry = get_db().get(Item, new_id)
                self.assertEqual((entry.scope, entry.collector_id), ("private", 1))
                with zipfile.ZipFile(db.format_abspath(new_id, "EPUB", index_is_id=True)) as book:
                    self.assertEqual(book.read("EPUB/volume-1/OPS/Images/picture one.png"), blue)
                    self.assertEqual(book.read("EPUB/volume-2/OPS/Images/picture one.png"), red)
            finally:
                db.delete_book(new_id, permanent=True)
                session = get_db()
                session.delete(session.get(Item, new_id))
                session.commit()
