import json
from urllib.parse import urlencode

from tests.test_main import BID_EPUB, TestWithAdminUser, TestWithUserLogin
from tests.test_main import setUpModule as init


def setUpModule():
    init()


class TestSmartShelfCalibre(TestWithUserLogin):
    def test_saved_filter_queries_real_library_and_delete_cleans_up(self):
        title = self.json(f"/api/book/{BID_EPUB}")["book"]["title"]
        filters = {
            "schema_version": 1,
            "match": "all",
            "clauses": [{"field": "title", "op": "exact", "value": title}],
        }
        created = self.json(
            "/api/smart-shelf",
            method="POST",
            body=json.dumps({"name": "Calibre exact title", "filters": filters}),
        )
        self.assertEqual(created["err"], "ok")
        shelf_id = created["shelf"]["id"]
        try:
            result = self.json(f"/api/smart-shelf/{shelf_id}/books")
            self.assertEqual(result["err"], "ok")
            self.assertGreaterEqual(result["total"], 1)
            self.assertIn(BID_EPUB, [book["id"] for book in result["books"]])
            self.assertEqual(result["shelf"]["name"], "Calibre exact title")
        finally:
            deleted = self.json(f"/api/smart-shelf/{shelf_id}", method="DELETE")
            self.assertEqual(deleted["err"], "ok")


class TestFormatHealthCalibre(TestWithUserLogin):
    def test_real_epub_health_and_preferred_format(self):
        health = self.json(f"/api/book/{BID_EPUB}/format-health")
        self.assertEqual(health["err"], "ok")
        self.assertTrue(health["health"]["formats"])
        epub = next(item for item in health["health"]["formats"] if item["format"] == "EPUB")
        self.assertIn(epub["status"], ("ok", "warning", "error", "missing"))
        updated = self.json(
            f"/api/book/{BID_EPUB}/preferred-format",
            method="PUT",
            body=json.dumps({"scenario": "read", "format": "EPUB"}),
        )
        self.assertEqual(updated["err"], "ok")
        try:
            preferences = self.json(f"/api/book/{BID_EPUB}/format-health")["preferences"]
            self.assertEqual(preferences[0]["format"], "EPUB")
            self.assertTrue(preferences[0]["available"])
        finally:
            cleared = self.json(
                f"/api/book/{BID_EPUB}/preferred-format?scenario=read",
                method="DELETE",
            )
            self.assertEqual(cleared["err"], "ok")
            self.assertTrue(cleared["removed"])


class TestLibraryMaintenanceCalibre(TestWithAdminUser):
    def test_integrity_storage_duplicates_diagnostics_with_real_library(self):
        integrity = self.json("/api/admin/library/integrity")
        self.assertEqual(integrity["err"], "ok")
        self.assertGreater(integrity["summary"]["books_scanned"], 0)
        baseline = self.json("/api/admin/library/integrity/baseline", method="POST", body="")
        self.assertEqual(baseline["err"], "ok")
        self.assertGreater(baseline["captured"], 0)
        storage = self.json("/api/admin/storage/attribution")
        self.assertEqual(storage["err"], "ok")
        self.assertGreater(storage["summary"]["total_bytes"], 0)
        duplicates = self.json("/api/admin/duplicate/review")
        self.assertEqual(duplicates["err"], "ok")
        diagnostics = self.json("/api/admin/diagnostics")
        self.assertEqual(diagnostics["err"], "ok")
        self.assertEqual(diagnostics["diagnostics"]["index"]["book_count"], integrity["summary"]["books_scanned"])

    def test_tag_rename_and_undo_on_real_library(self):
        book = self.json(f"/api/book/{BID_EPUB}")["book"]
        old_tag = book["tags"][0]
        new_tag = old_tag + " 治理测试"
        preview = self.json("/api/admin/tag/preview?" + urlencode({"old_name": old_tag, "new_name": new_tag}))
        self.assertEqual(preview["err"], "ok")
        self.assertGreaterEqual(preview["affected_count"], 1)
        renamed = self.json(
            "/api/admin/tag/rename",
            method="POST",
            body=json.dumps({"old_name": old_tag, "new_name": new_tag}),
        )
        self.assertEqual(renamed["err"], "ok")
        snapshot_id = renamed["snapshot"]["id"]
        try:
            updated = self.json(f"/api/book/{BID_EPUB}")["book"]
            self.assertIn(new_tag, updated["tags"])
            self.assertNotIn(old_tag, updated["tags"])
        finally:
            undone = self.json(
                "/api/admin/tag/undo",
                method="POST",
                body=json.dumps({"snapshot_id": snapshot_id}),
            )
            self.assertEqual(undone["err"], "ok")
        restored = self.json(f"/api/book/{BID_EPUB}")["book"]
        self.assertIn(old_tag, restored["tags"])
        self.assertNotIn(new_tag, restored["tags"])
