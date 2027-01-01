"""Integration tests for merging Calibre books through the Talebook API."""

import io
import json
from pathlib import Path
from unittest import mock

from tests.test_main import BID_EPUB, TestWithAdminUser, get_db, temporary_book_scope
from tests.test_main import setUpModule as init
from webserver.handlers.base import BaseHandler
from webserver.models import Item, OnlineBookMeta, ScanFile
from webserver.services.aliases import AliasService


def setUpModule():
    init()


class TestBookMerge(TestWithAdminUser):
    def setUp(self):
        super().setUp()
        self.legacy = self._app.settings["legacy"]
        self.cache = self.legacy.new_api
        # The app fixture can contain Item rows whose books are absent from Calibre.
        last_item = get_db().query(Item.book_id).order_by(Item.book_id.desc()).first()
        self.last_book_id = max(max(self.cache.all_book_ids(), default=0), last_item[0] if last_item else 0)
        page_scan = mock.patch.object(self.cache, "_queue_pages_scan", create=True)
        page_scan.start()
        self.addCleanup(page_scan.stop)
        self.ids = []
        self.addCleanup(self.cleanup_books)

    def cleanup_books(self):
        if self.ids:
            session = get_db()
            session.query(ScanFile).filter(ScanFile.book_id.in_(self.ids)).delete()
            aliases = AliasService(session)
            for book_id in self.ids:
                aliases.delete_book_aliases(book_id)
            session.query(Item).filter(Item.book_id.in_(self.ids)).delete()
            session.query(OnlineBookMeta).filter(OnlineBookMeta.book_id.in_(self.ids)).delete()
            session.commit()
        for book_id in self.ids:
            if self.cache.has_id(book_id):
                self.legacy.delete_book(book_id, permanent=True)
            self.cache.delete_trash_entry(book_id, "b")

    def book(self, fmt, data, title="Merge fixture", comments=None, cover=None):
        from calibre.ebooks.metadata.book.base import Metadata

        metadata = Metadata(title, ["Merge Author"])
        metadata.comments = comments
        self.last_book_id += 1
        book_id = self.cache.create_book_entry(metadata, cover=cover, force_id=self.last_book_id)
        self.ids.append(book_id)
        self.assertTrue(self.cache.add_format(book_id, fmt, io.BytesIO(data), run_hooks=False))
        self.legacy.data.books_added((book_id,))
        return book_id

    def merge(self, target, *sources):
        return self.json(
            "/api/book/merge", method="POST", body=json.dumps({"idlist": [*sources, target], "target_id": target})
        )

    def assert_download(self, book_id, fmt, expected):
        with mock.patch.object(BaseHandler, "user_history"), mock.patch.object(BaseHandler, "count_increase"):
            response = self.fetch(f"/api/book/{book_id}.{fmt.lower()}")
        self.assertEqual(response.code, 200, response.body[:1000])
        self.assertEqual(response.body, expected)

    def test_preserves_selected_metadata_and_downloads_each_format(self):
        cover = self.cache.cover(BID_EPUB)
        self.assertTrue(cover)
        retained = self.book("TXT", b"text edition", title="Chosen title", comments="Chosen introduction", cover=cover)
        pdf = self.book("PDF", b"pdf edition", title="Other metadata")
        mobi = self.book("MOBI", b"mobi edition")
        # Calibre may re-encode JPEG data when it stores the cover.
        retained_cover = self.cache.cover(retained)
        self.assertTrue(retained_cover)
        self.assertEqual(self.json(f"/api/book/{retained}")["book"]["formats"], ["TXT"])
        before = {book["id"]: book for book in self.json("/api/library")["books"]}
        self.assertEqual(before[retained]["formats"], ["TXT"])

        result = self.merge(retained, pdf, mobi)
        self.assertEqual(result["err"], "ok", result)
        self.assertEqual(result["book_id"], retained)
        self.assertEqual(result["formats"], ["MOBI", "PDF", "TXT"])
        self.assertFalse(self.cache.has_id(pdf))
        self.assertFalse(self.cache.has_id(mobi))
        self.assertEqual(self.cache.field_for("title", retained), "Chosen title")
        self.assertEqual(self.cache.field_for("comments", retained), "Chosen introduction")
        self.assertEqual(self.cache.cover(retained), retained_cover)
        detail = self.json(f"/api/book/{retained}")
        self.assertEqual(detail["err"], "ok")
        self.assertCountEqual(detail["book"]["formats"], ["MOBI", "PDF", "TXT"])
        self.assertCountEqual([file["format"] for file in detail["book"]["files"]], ["MOBI", "PDF", "TXT"])
        legacy_row = self.legacy.get_data_as_dict(ids=[retained])[0]
        self.assertCountEqual(legacy_row["available_formats"], ["MOBI", "PDF", "TXT"])
        listed = self.fetch("/api/library?stream=1")
        self.assertEqual(listed.code, 200)
        rows = {book["id"]: book for book in map(json.loads, listed.body.splitlines()[1:])}
        self.assertCountEqual(rows[retained]["formats"], ["MOBI", "PDF", "TXT"])
        self.assertTrue({pdf, mobi}.isdisjoint(rows))
        self.assert_download(retained, "TXT", b"text edition")
        self.assert_download(retained, "PDF", b"pdf edition")
        self.assert_download(retained, "MOBI", b"mobi edition")
        trash, _ = self.cache.list_trash_entries()
        self.assertTrue({pdf, mobi}.issubset({entry.book_id for entry in trash}))

    def test_committed_merge_reports_pending_cleanup_and_retries_the_same_request(self):
        retained = self.book("TXT", b"retained")
        first = self.book("PDF", b"first")
        second = self.book("MOBI", b"second")
        rename = Path.rename

        def blocked_trash_move(path, destination):
            if path.name == str(second) and destination.parent.parent.name == ".caltrash":
                raise OSError("simulated temporary trash filesystem failure")
            return rename(path, destination)

        with mock.patch.object(Path, "rename", blocked_trash_move):
            for _ in range(2):
                pending = self.merge(retained, first, second)
                self.assertEqual(pending["err"], "ok", pending)
                self.assertEqual(pending["book_id"], retained)
                self.assertTrue(pending["cleanup_pending"])
        self.assert_download(retained, "TXT", b"retained")
        self.assert_download(retained, "PDF", b"first")
        self.assert_download(retained, "MOBI", b"second")
        trash, _ = self.cache.list_trash_entries()
        trash_ids = {entry.book_id for entry in trash}
        self.assertIn(first, trash_ids)
        self.assertNotIn(second, trash_ids)

        self.assertEqual(self.merge(retained, second)["err"], "book.not_found")
        with temporary_book_scope(retained, "public", collector_id=2):
            with mock.patch.object(BaseHandler, "user_id", return_value=2):
                self.assertEqual(self.merge(retained, first, second)["err"], "book.not_found")

        restored = self.json("/api/admin/trash", method="PATCH", body=json.dumps({"idlist": [first]}))
        self.assertEqual(restored["restored"], [first])
        finished = self.merge(retained, second, first)
        self.assertEqual(finished["err"], "ok", finished)
        self.assertEqual(finished["book_id"], retained)
        self.assertFalse(finished["cleanup_pending"])
        self.assert_download(first, "PDF", b"first")
        self.assert_download(retained, "MOBI", b"second")
        trash, _ = self.cache.list_trash_entries()
        self.assertIn(second, {entry.book_id for entry in trash})

    def test_source_stays_staged_if_its_publication_cannot_be_recorded(self):
        from webserver.services import book_merge

        retained = self.book("TXT", b"retained")
        source = self.book("PDF", b"source")
        write_journal = book_merge._write_journal

        def fail_publication_write(stage, plan):
            if plan.get("published_sources"):
                raise OSError("simulated error saving publication progress")
            write_journal(stage, plan)

        with mock.patch.object(book_merge, "_write_journal", fail_publication_write):
            result = self.merge(retained, source)
        self.assertEqual(result["err"], "ok", result)
        self.assertTrue(result["cleanup_pending"])
        trash, _ = self.cache.list_trash_entries()
        self.assertNotIn(source, {entry.book_id for entry in trash})
        self.assert_download(retained, "PDF", b"source")

        result = self.merge(retained, source)
        self.assertEqual(result["err"], "ok", result)
        self.assertFalse(result["cleanup_pending"])
        trash, _ = self.cache.list_trash_entries()
        self.assertIn(source, {entry.book_id for entry in trash})

    def test_merges_a_previously_backed_up_public_source_and_restores_it_from_trash(self):
        cover = self.cache.cover(BID_EPUB)
        self.assertTrue(cover)
        retained = self.book("TXT", b"target", title="Retained title")
        source = self.book("PDF", b"pdf source", title="Public source", comments="Public introduction", cover=cover)
        self.assertTrue(self.cache.add_format(source, "MOBI", io.BytesIO(b"mobi source"), run_hooks=False))
        self.cache.dump_metadata(book_ids=(source,))
        self.assertTrue(self.cache.read_backup(source))
        self.assertIsNone(self.cache.get_metadata_for_dump(source)[0])
        source_cover = self.cache.cover(source)
        self.assertTrue(source_cover)

        result = self.merge(retained, source)
        self.assertEqual(result["err"], "ok", result)
        self.assertFalse(self.cache.has_id(source))
        self.assert_download(retained, "TXT", b"target")
        self.assert_download(retained, "PDF", b"pdf source")
        self.assert_download(retained, "MOBI", b"mobi source")

        self.assertIn(source, {entry["id"] for entry in self.json("/api/admin/trash")["items"]})
        restored = self.json("/api/admin/trash", method="PATCH", body=json.dumps({"idlist": [source]}))
        self.assertEqual(restored["restored"], [source], restored)
        self.assertEqual(restored["failures"], [])
        metadata = self.json(f"/api/book/{source}")["book"]
        self.assertEqual(metadata["title"], "Public source")
        self.assertEqual(metadata["authors"], ["Merge Author"])
        self.assertEqual(metadata["comments"], "Public introduction")
        self.assertEqual(self.cache.cover(source), source_cover)
        self.assertEqual(set(self.cache.formats(source)), {"MOBI", "PDF"})
        self.assert_download(source, "PDF", b"pdf source")
        self.assert_download(source, "MOBI", b"mobi source")
        self.assert_download(retained, "PDF", b"pdf source")
        self.assert_download(retained, "MOBI", b"mobi source")

    def test_rejects_duplicate_format_between_sources_without_modifying_any_entry(self):
        retained = self.book("TXT", b"retained")
        first = self.book("PDF", b"first")
        second = self.book("PDF", b"second")

        result = self.merge(retained, first, second)
        self.assertEqual(result["err"], "format.conflict")
        self.assertEqual(result["formats"], ["PDF"])
        self.assertEqual(self.cache.formats(retained), ("TXT",))
        self.assert_download(retained, "TXT", b"retained")
        self.assert_download(first, "PDF", b"first")
        self.assert_download(second, "PDF", b"second")

    def test_rejects_duplicate_format_with_target(self):
        retained = self.book("TXT", b"retained")
        other = self.book("TXT", b"other")

        self.assertEqual(self.merge(retained, other)["err"], "format.conflict")
        self.assert_download(retained, "TXT", b"retained")
        self.assert_download(other, "TXT", b"other")

    def test_rejects_an_untracked_destination_file_without_overwriting_it(self):
        retained = self.book("TXT", b"retained")
        other = self.book("PDF", b"source")
        occupied = Path(self.cache.format_abspath(retained, "TXT")).with_suffix(".pdf")
        occupied.write_bytes(b"untracked copy")

        result = self.merge(retained, other)
        self.assertEqual(result["err"], "format.conflict")
        self.assertEqual(result["formats"], ["PDF"])
        self.assertEqual(occupied.read_bytes(), b"untracked copy")
        self.assert_download(retained, "TXT", b"retained")
        self.assert_download(other, "PDF", b"source")

    def test_rolls_back_after_second_copy_has_written_its_file(self):
        retained = self.book("TXT", b"retained")
        first = self.book("PDF", b"first")
        second = self.book("MOBI", b"second")
        target_dir = Path(self.cache.format_abspath(retained, "TXT")).parent
        original_files = set(target_dir.iterdir())
        add_format = self.cache.add_format

        def fail_after_copy(*args, **kwargs):
            result = add_format(*args, **kwargs)
            if args[1] == "MOBI":
                raise OSError("injected copy failure")
            return result

        with mock.patch.object(self.cache, "add_format", side_effect=fail_after_copy):
            self.assertEqual(self.merge(retained, first, second)["err"], "merge.failed")
        self.assertEqual(self.cache.formats(retained), ("TXT",))
        self.assertEqual(set(target_dir.iterdir()), original_files)
        self.assert_download(retained, "TXT", b"retained")
        self.assert_download(first, "PDF", b"first")
        self.assert_download(second, "MOBI", b"second")
        self.assertEqual(self.merge(retained, first, second)["err"], "ok")

    def test_rolls_back_deleted_rows_and_source_directories(self):
        retained = self.book("TXT", b"retained")
        first = self.book("PDF", b"first", comments="Source introduction")
        second = self.book("MOBI", b"second")
        remove_books = self.cache.remove_books

        def fail_after_delete(book_ids, **kwargs):
            remove_books(book_ids, **kwargs)
            raise OSError("injected removal failure")

        with mock.patch.object(self.cache, "remove_books", side_effect=fail_after_delete):
            self.assertEqual(self.merge(retained, first, second)["err"], "merge.failed")

        self.assertTrue(all(self.cache.has_id(book_id) for book_id in self.ids))
        self.assertEqual(self.cache.field_for("comments", first), "Source introduction")
        self.assertEqual(self.cache.formats(retained), ("TXT",))
        self.assert_download(retained, "TXT", b"retained")
        self.assert_download(first, "PDF", b"first")
        self.assert_download(second, "MOBI", b"second")
        self.assertEqual(self.merge(retained, first, second)["err"], "ok")

    def add_related_records(self, source):
        session = get_db()
        item = Item()
        item.book_id = source
        item.scope = "private"
        item.collector_id = 1
        item.count_download = 7
        scan = ScanFile("merge-source.pdf", f"test-merge-{source}", 0)
        scan.book_id = source
        scan.status = ScanFile.IMPORTED
        session.add_all([item, scan])
        AliasService(session).replace_book_aliases(source, ["Source alias"])
        return scan.id

    def assert_originals_after_record_failure(self, retained, source, scan_id):
        self.assertEqual(self.cache.formats(retained), ("TXT",))
        self.assert_download(retained, "TXT", b"target")
        self.assert_download(source, "PDF", b"source")
        session = get_db()
        self.assertEqual(session.get(ScanFile, scan_id).book_id, source)
        self.assertEqual(AliasService(session).get_book_aliases(source), ["Source alias"])
        item = session.get(Item, source)
        self.assertEqual((item.scope, item.collector_id, item.count_download), ("private", 1, 7))

    def test_rolls_back_calibre_and_talebook_when_alias_cleanup_fails(self):
        retained = self.book("TXT", b"target")
        source = self.book("PDF", b"source")
        scan_id = self.add_related_records(source)
        delete_aliases = AliasService.delete_book_aliases

        def fail_after_cleanup(service, book_id):
            delete_aliases(service, book_id)
            raise OSError("injected alias cleanup failure")

        with temporary_book_scope(retained, "private", collector_id=1):
            with mock.patch.object(AliasService, "delete_book_aliases", fail_after_cleanup):
                self.assertEqual(self.merge(retained, source)["err"], "merge.failed")
            self.assert_originals_after_record_failure(retained, source, scan_id)

            self.assertEqual(self.merge(retained, source)["err"], "ok")
            self.assert_download(retained, "PDF", b"source")

        session = get_db()
        self.assertEqual(session.get(ScanFile, scan_id).book_id, retained)
        self.assertEqual(AliasService(session).get_book_aliases(source), [])
        self.assertIsNone(session.get(Item, source))

    def test_restores_committed_talebook_records_if_calibre_commit_fails(self):
        retained = self.book("TXT", b"target")
        source = self.book("PDF", b"source")
        scan_id = self.add_related_records(source)
        connection = self.cache.backend.conn
        reject_commit = mock.Mock(return_value=True)

        with temporary_book_scope(retained, "private", collector_id=1):
            connection.setcommithook(reject_commit)
            try:
                self.assertEqual(self.merge(retained, source)["err"], "merge.failed")
            finally:
                connection.setcommithook(None)
            reject_commit.assert_called_once_with()
            self.assert_originals_after_record_failure(retained, source, scan_id)
            self.assertEqual(self.merge(retained, source)["err"], "ok")

    def test_rejects_different_visibility_and_an_unowned_book(self):
        retained = self.book("TXT", b"retained")
        other = self.book("PDF", b"other")
        with temporary_book_scope(other, "private", collector_id=1):
            self.assertEqual(self.merge(retained, other)["err"], "scope.conflict")
            self.assert_download(other, "PDF", b"other")
        with temporary_book_scope(retained, "public", collector_id=2):
            with temporary_book_scope(other, "public", collector_id=1):
                with mock.patch.object(BaseHandler, "user_id", return_value=2):
                    self.assertEqual(self.merge(retained, other)["err"], "permission")
        self.assert_download(retained, "TXT", b"retained")
        self.assert_download(other, "PDF", b"other")

    def test_library_merge_eligibility_matches_book_ownership(self):
        owned = self.book("TXT", b"owned")
        other = self.book("PDF", b"other")
        unowned = self.book("MOBI", b"unowned")

        with (
            temporary_book_scope(owned, "public", collector_id=2),
            temporary_book_scope(other, "public", collector_id=1),
            mock.patch.object(BaseHandler, "user_id", return_value=2),
        ):
            rows = {book["id"]: book["can_merge"] for book in self.json("/api/library")["books"]}
            self.assertTrue(rows[owned])
            self.assertFalse(rows[other])
            self.assertFalse(rows[unowned])

        rows = {book["id"]: book["can_merge"] for book in self.json("/api/library")["books"]}
        for book_id in (owned, other, unowned):
            self.assertTrue(rows[book_id])

        with mock.patch.object(BaseHandler, "user_id", return_value=None):
            rows = {book["id"]: book["can_merge"] for book in self.json("/api/library")["books"]}
            self.assertFalse(rows[owned])

    def test_saved_network_books_are_excluded_and_keep_their_status(self):
        local = self.book("PDF", b"local")
        online = self.book("TXT", b"online")
        session = get_db()
        meta = OnlineBookMeta(online, source_url="https://example.com/source", origin_book_url="book-1")
        meta.serialize_status = OnlineBookMeta.SERIAL
        session.add(meta)
        session.commit()
        before = self.json("/api/library/online?status=serial")

        for path, key in (("/api/library", "books"), ("/api/admin/book/list?desc=true", "items")):
            rows = {book["id"]: book for book in self.json(path)[key]}
            self.assertTrue(rows[local]["can_merge"])
            self.assertFalse(rows[online]["can_merge"])

        for target, source in ((local, online), (online, local)):
            self.assertEqual(self.merge(target, source)["err"], "book.unsupported")

        self.assert_download(local, "PDF", b"local")
        self.assert_download(online, "TXT", b"online")
        after = self.json("/api/library/online?status=serial")
        self.assertEqual(after["total"], before["total"])
        self.assertIn(online, {book["id"] for book in after["books"]})
        self.assertEqual(get_db().get(OnlineBookMeta, online).serialize_status, OnlineBookMeta.SERIAL)

    def test_private_sources_do_not_enter_the_shared_trash(self):
        retained = self.book("TXT", b"retained")
        other = self.book("PDF", b"other")
        session = get_db()
        item = Item()
        item.book_id = other
        item.scope = "private"
        item.collector_id = 1
        session.add(item)
        session.commit()
        with temporary_book_scope(retained, "private", collector_id=1):
            self.assertEqual(self.merge(retained, other)["err"], "ok")
            self.assert_download(retained, "PDF", b"other")
        self.assertFalse(self.cache.has_id(other))
        self.assertIsNone(get_db().get(Item, other))
        trash, _ = self.cache.list_trash_entries()
        self.assertNotIn(other, {entry.book_id for entry in trash})
