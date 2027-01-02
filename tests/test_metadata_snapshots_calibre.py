import json
from unittest import mock

from tests.test_main import BID_EPUB, TestWithUserLogin, get_db
from tests.test_main import setUpModule as init
from webserver.models import MetadataSnapshot


def setUpModule():
    init()


class TestMetadataSnapshotHooks(TestWithUserLogin):
    def setUp(self):
        super().setUp()
        self.original_title = self.json(f"/api/book/{BID_EPUB}")["book"]["title"]

    def tearDown(self):
        current = self.json(f"/api/book/{BID_EPUB}")["book"]["title"]
        if current != self.original_title:
            self.json(
                f"/api/book/{BID_EPUB}/edit",
                method="POST",
                body=json.dumps({"title": self.original_title}),
            )
        session = get_db()
        session.query(MetadataSnapshot).filter(MetadataSnapshot.book_id == BID_EPUB).delete()
        session.commit()
        super().tearDown()

    def test_manual_edit_saves_snapshot_and_restore_rolls_back(self):
        new_title = self.original_title + " snapshot"
        result = self.json(
            f"/api/book/{BID_EPUB}/edit",
            method="POST",
            body=json.dumps({"title": new_title}),
        )
        self.assertEqual(result["err"], "ok")
        self.assertEqual(self.json(f"/api/book/{BID_EPUB}")["book"]["title"], new_title)
        listing = self.json(f"/api/book/{BID_EPUB}/metadata-snapshots")
        self.assertEqual(listing["err"], "ok")
        snapshot = listing["snapshots"][0]
        self.assertEqual(snapshot["source"], "manual_edit")
        detail = self.json(f"/api/book/{BID_EPUB}/metadata-snapshots/{snapshot['id']}")
        changes = {item["field"]: item for item in detail["changes"]}
        self.assertEqual(changes["title"]["before"], self.original_title)
        self.assertEqual(changes["title"]["after"], new_title)
        restored = self.json(
            f"/api/book/{BID_EPUB}/metadata-snapshots/{snapshot['id']}/restore",
            method="POST",
            body="",
        )
        self.assertEqual(restored["err"], "ok")
        self.assertEqual(self.json(f"/api/book/{BID_EPUB}")["book"]["title"], self.original_title)
        after_restore = self.json(f"/api/book/{BID_EPUB}/metadata-snapshots")
        self.assertEqual(after_restore["snapshots"][0]["source"], "restore")

    def test_metadata_refer_saves_snapshot_before_update(self):
        from calibre.ebooks.metadata.book.base import Metadata

        from webserver.handlers.book import BookRefer

        refer_mi = Metadata("Refer snapshot title", ["Refer Author"])
        with mock.patch.object(BookRefer, "plugin_get_book_meta", return_value=refer_mi):
            result = self.json(
                f"/api/book/{BID_EPUB}/refer",
                method="POST",
                body="provider_key=Test&provider_value=1",
            )
        self.assertEqual(result["err"], "ok")
        self.assertEqual(self.json(f"/api/book/{BID_EPUB}")["book"]["title"], "Refer snapshot title")
        listing = self.json(f"/api/book/{BID_EPUB}/metadata-snapshots")
        snapshot = listing["snapshots"][0]
        self.assertEqual(snapshot["source"], "metadata_update")
        detail = self.json(f"/api/book/{BID_EPUB}/metadata-snapshots/{snapshot['id']}")
        fields = detail["snapshot"]["fields"]
        self.assertEqual(fields["title"], self.original_title)
