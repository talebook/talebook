"""Exercise merge recovery across abrupt exits with an actual Calibre library."""

import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock


TARGET_ID = 40001
SOURCE_ID = 40002
SECOND_SOURCE_ID = 40003
SCAN_HASH = "merge-restart-pdf"
SECOND_SCAN_HASH = "merge-restart-epub"
EXIT_AFTER_MERGE_COMMIT = 71
EXIT_AFTER_UNDO_COMMIT = 72
EXIT_BEFORE_FINALIZATION = 73
REQUEST = json.dumps({"idlist": [TARGET_ID, SOURCE_ID], "target_id": TARGET_ID})
MULTI_SOURCE_REQUEST = json.dumps({"idlist": [TARGET_ID, SOURCE_ID, SECOND_SOURCE_ID], "target_id": TARGET_ID})


def _scan_and_scope(root):
    with closing(sqlite3.connect(root / "users.db")) as conn:
        scan = conn.execute("SELECT book_id FROM scanfiles WHERE hash = ?", (SCAN_HASH,)).fetchone()
        item = conn.execute("SELECT scope FROM items WHERE book_id = ?", (SOURCE_ID,)).fetchone()
    return (scan[0] if scan else None), (item[0] if item else None)


def _source_exists_in_calibre(root):
    with closing(sqlite3.connect(root / "library" / "metadata.db")) as conn:
        return conn.execute("SELECT 1 FROM books WHERE id = ?", (SOURCE_ID,)).fetchone() is not None


class TestBookMergeRestart(unittest.TestCase):
    def run_process(self, root, phase, private, expected_returncode):
        from webserver import main

        script = str(Path(__file__).resolve())
        command = [sys.executable, "-e", script, "--"] if getattr(sys, "frozen", False) else [sys.executable, script]
        env = {
            **os.environ,
            "TALEBOOK_MERGE_TEST_PATH": json.dumps(sys.path),
            "TALEBOOK_MERGE_TEST_CALIBRE": json.dumps(
                {key: getattr(main.options, key) for key in ("path_calibre", "path_resources", "path_plugins", "path_bin")}
            ),
        }
        result = subprocess.run(
            [*command, str(root), phase, "private" if private else "public"],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
            timeout=90,
        )
        self.assertEqual(result.returncode, expected_returncode, result.stdout)

    def assert_restart_recovers_and_retries(self, private):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "library").mkdir()
            shutil.copyfile(Path(__file__).with_name("cases") / "users.db", root / "users.db")
            scope = "private" if private else "public"

            self.run_process(root, "interrupt-merge", private, EXIT_AFTER_MERGE_COMMIT)
            self.assertEqual(_scan_and_scope(root), (TARGET_ID, scope))
            self.assertTrue(_source_exists_in_calibre(root))
            journals = list((root / "library").glob(".talebook-merge-*/journal.json"))
            self.assertEqual(len(journals), 1)

            # Exit again after the undo transaction commits but before its journal is removed.
            self.run_process(root, "interrupt-recovery", private, EXIT_AFTER_UNDO_COMMIT)
            self.assertEqual(_scan_and_scope(root), (SOURCE_ID, scope))
            self.assertTrue(journals[0].is_file())
            self.run_process(root, "verify-recovery", private, 0)
            self.assertEqual(list((root / "library").glob(".talebook-merge-*/journal.json")), [])
            self.assertEqual(_scan_and_scope(root), (TARGET_ID, None if private else "public"))

    def test_partial_recovery_is_complete_on_the_first_request(self):
        for private in (False, True):
            with self.subTest(private=private), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                (root / "library").mkdir()
                shutil.copyfile(Path(__file__).with_name("cases") / "users.db", root / "users.db")
                self.run_process(root, "prepare-partial-recovery", private, 0)
                self.run_process(root, "verify-partial-recovery", private, 0)
                self.assertEqual(list((root / "library").glob(".talebook-merge-*/journal.json")), [])

    def assert_trash_publication_recovery(self, *, missing_backup):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "library").mkdir()
            shutil.copyfile(Path(__file__).with_name("cases") / "users.db", root / "users.db")
            phase = "prepare-missing-publication" if missing_backup else "prepare-deleted-publication"
            self.run_process(root, phase, False, 0)
            phase = "verify-missing-publication" if missing_backup else "verify-deleted-publication"
            self.run_process(root, phase, False, 0)
            journals = list((root / "library").glob(".talebook-merge-*/journal.json"))
            self.assertEqual(len(journals), int(missing_backup))

    def test_startup_finishes_publication_after_a_published_source_was_permanently_deleted(self):
        self.assert_trash_publication_recovery(missing_backup=False)

    def test_startup_preserves_the_journal_when_an_unpublished_source_backup_is_missing(self):
        self.assert_trash_publication_recovery(missing_backup=True)

    def test_restart_finalizes_a_committed_merge(self):
        for private in (False, True):
            with self.subTest(private=private), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                (root / "library").mkdir()
                shutil.copyfile(Path(__file__).with_name("cases") / "users.db", root / "users.db")

                self.run_process(root, "interrupt-finalization", private, EXIT_BEFORE_FINALIZATION)
                self.assertFalse(_source_exists_in_calibre(root))
                self.assertEqual(_scan_and_scope(root), (TARGET_ID, "private" if private else "public"))
                self.run_process(root, "verify-finalization", private, 0)
                self.assertEqual(list((root / "library").glob(".talebook-merge-*/journal.json")), [])
                self.assertEqual(_scan_and_scope(root), (TARGET_ID, None if private else "public"))

    def test_public_source_survives_interrupted_merge_and_recovery(self):
        self.assert_restart_recovers_and_retries(private=False)

    def test_private_source_stays_private_during_interrupted_merge_and_recovery(self):
        self.assert_restart_recovers_and_retries(private=True)


def _run_child(root, phase, scope):
    sys.path[:0] = json.loads(os.environ["TALEBOOK_MERGE_TEST_PATH"])
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import Session

    from tests.test_main import TestApp
    from webserver import main, models
    from webserver.handlers.base import BaseHandler
    from webserver.services.aliases import AliasService

    for option, value in json.loads(os.environ["TALEBOOK_MERGE_TEST_CALIBRE"]).items():
        setattr(main.options, option, value)
    main.options.with_library = (root / "library").as_posix()
    main.CONF.update(
        user_database=f"sqlite:///{(root / 'users.db').as_posix()}",
        installed=True,
        INVITE_MODE=False,
        ALLOW_GUEST_DOWNLOAD=True,
        BOOKSOURCE_RESUME_PENDING_CHECK_ON_START=False,
        AUDIOBOOK_RUNNER_ENABLED=False,
        AUDIOBOOK_PATH=str(root / "audiobooks"),
        themes_path=str(root / "themes"),
    )
    if phase in {"interrupt-merge", "interrupt-finalization"} or phase.startswith("prepare-"):
        engine = create_engine(main.CONF["user_database"])
        models.Base.metadata.create_all(engine)
        engine.dispose()

    def exit_after_commit(expected_book_id, exit_code):
        def stop(_session):
            scan_id, _scope = _scan_and_scope(root)
            if scan_id == expected_book_id:
                os._exit(exit_code)

        event.listen(Session, "after_commit", stop)

    if phase == "interrupt-recovery":
        exit_after_commit(SOURCE_ID, EXIT_AFTER_UNDO_COMMIT)

    if phase == "verify-missing-publication":
        try:
            main.make_app()
        except OSError as error:
            if str(error) == f"Missing merge backup for book {SECOND_SOURCE_ID}":
                return 0
            raise
        raise AssertionError("Startup accepted a missing, unpublished book backup")

    class RestartRequest(TestApp):
        def get_app(self):
            return main.make_app()

        def assert_download(self, book_id, fmt, payload):
            response = self.fetch(f"/api/book/{book_id}.{fmt}")
            self.assertEqual(response.code, 200)
            self.assertEqual(response.body, payload)

        def assert_guest_access_matches_scope(self):
            with mock.patch.object(BaseHandler, "user_id", return_value=None):
                detail = self.json(f"/api/book/{SOURCE_ID}")
                if scope == "private":
                    self.assertEqual(detail["err"], "book.not_found")
                    self.assertEqual(self.fetch(f"/api/book/{SOURCE_ID}.pdf").code, 404)
                else:
                    self.assertEqual(detail["book"]["title"], "Merge restart source")
                    self.assert_download(SOURCE_ID, "pdf", b"source PDF")

        def prepare_books(self, *, multiple_sources=False):
            from calibre.ebooks.metadata.book.base import Metadata

            database = self._app.settings["legacy"]
            cache = database.new_api
            books = [
                (TARGET_ID, "target", "TXT", b"target TXT"),
                (SOURCE_ID, "source", "PDF", b"source PDF"),
            ]
            sources = [(SOURCE_ID, SCAN_HASH, "Original alias")]
            if multiple_sources:
                books.append((SECOND_SOURCE_ID, "second source", "EPUB", b"second EPUB"))
                sources.append((SECOND_SOURCE_ID, SECOND_SCAN_HASH, "Second original alias"))
            with mock.patch.object(cache, "_queue_pages_scan", create=True):
                for book_id, label, fmt, payload in books:
                    metadata = Metadata(f"Merge restart {label}", ["Merge Author"])
                    metadata.comments = f"Original {label} metadata"
                    cache.create_book_entry(metadata, force_id=book_id)
                    cache.add_format(book_id, fmt, io.BytesIO(payload), run_hooks=False)
            database.data.books_added([book_id for book_id, *_ in books])
            with self._app.settings["SessionMaker"]() as session:
                for book_id, *_ in books:
                    item = models.Item()
                    item.book_id = book_id
                    item.scope = scope
                    item.collector_id = 1
                    session.add(item)
                for book_id, scan_hash, alias in sources:
                    scan = models.ScanFile(f"{scan_hash}.ebook", scan_hash, 0)
                    scan.book_id = book_id
                    scan.status = models.ScanFile.IMPORTED
                    session.add(scan)
                    AliasService(session).replace_book_aliases(book_id, [alias])

        def prepare_partial_recovery(self):
            from webserver.services import book_merge

            self.prepare_books(multiple_sources=True)
            cache = self._app.settings["cache"]
            library = Path(cache.backend.library_path)
            stage = library / ".talebook-merge-partial-fixture"
            staged_books = stage / "sources"
            staged_books.mkdir(parents=True)
            target_dir = cache.field_for("path", TARGET_ID)
            source_dirs = {str(book_id): cache.field_for("path", book_id) for book_id in (SOURCE_ID, SECOND_SOURCE_ID)}
            copies = {
                fmt: cache.backend.construct_file_name(TARGET_ID, "Merge restart target", "Merge Author", len(fmt) + 1)
                + "."
                + fmt.lower()
                for fmt in ("PDF", "EPUB")
            }
            # The PDF source and its association were already restored. The EPUB still
            # needs its directory and association restored and its target copy removed.
            shutil.copyfile(cache.format_abspath(SECOND_SOURCE_ID, "EPUB"), library / target_dir / copies["EPUB"])
            (library / source_dirs[str(SECOND_SOURCE_ID)]).rename(staged_books / str(SECOND_SOURCE_ID))
            with self._app.settings["SessionMaker"]() as session:
                scans = session.query(models.ScanFile).filter(models.ScanFile.hash.in_([SCAN_HASH, SECOND_SCAN_HASH]))
                aliases = session.query(models.BookAlias).filter(models.BookAlias.book_id.in_([SOURCE_ID, SECOND_SOURCE_ID]))
                book_merge._write_journal(
                    stage,
                    {
                        "version": book_merge.JOURNAL_VERSION,
                        "target_id": TARGET_ID,
                        "user_id": 1,
                        "target_dir": target_dir,
                        "target_dir_existed": True,
                        "copies": copies,
                        "source_dirs": source_dirs,
                        "private": scope == "private",
                        "related_before": {
                            "scans": [list(row) for row in scans.with_entities(models.ScanFile.id, models.ScanFile.book_id)],
                            "aliases": [row.to_dict() for row in aliases],
                        },
                    },
                )
                scans.filter(models.ScanFile.book_id == SECOND_SOURCE_ID).update({models.ScanFile.book_id: TARGET_ID})
                AliasService(session).delete_book_aliases(SECOND_SOURCE_ID)
                session.commit()

        def verify_partial_recovery(self):
            # Fetch the formerly staged file as the very first request after make_app().
            with mock.patch.object(BaseHandler, "user_id", return_value=1):
                self.assert_download(SECOND_SOURCE_ID, "epub", b"second EPUB")
                self.assert_download(SOURCE_ID, "pdf", b"source PDF")
                self.assert_download(TARGET_ID, "txt", b"target TXT")
            self.assert_guest_access_matches_scope()
            with mock.patch.object(BaseHandler, "user_id", return_value=None):
                if scope == "private":
                    self.assertEqual(self.json(f"/api/book/{SECOND_SOURCE_ID}")["err"], "book.not_found")
                    self.assertEqual(self.fetch(f"/api/book/{SECOND_SOURCE_ID}.epub").code, 404)
                else:
                    self.assert_download(SECOND_SOURCE_ID, "epub", b"second EPUB")
            with self._app.settings["SessionMaker"]() as session:
                scans = session.query(models.ScanFile.hash, models.ScanFile.book_id).filter(
                    models.ScanFile.hash.in_([SCAN_HASH, SECOND_SCAN_HASH])
                )
                self.assertEqual(dict(scans.all()), {SCAN_HASH: SOURCE_ID, SECOND_SCAN_HASH: SECOND_SOURCE_ID})
                aliases = AliasService(session)
                self.assertEqual(aliases.get_book_aliases(SOURCE_ID), ["Original alias"])
                self.assertEqual(aliases.get_book_aliases(SECOND_SOURCE_ID), ["Second original alias"])
            cache = self._app.settings["cache"]
            with (
                mock.patch.object(BaseHandler, "user_id", return_value=1),
                mock.patch.object(cache, "_queue_pages_scan", create=True),
            ):
                result = self.json("/api/book/merge", method="POST", body=MULTI_SOURCE_REQUEST)
                self.assertEqual(result["err"], "ok", result)
                self.assertFalse(result["cleanup_pending"])
                self.assert_download(TARGET_ID, "pdf", b"source PDF")
                self.assert_download(TARGET_ID, "epub", b"second EPUB")

        def prepare_publication_recovery(self):
            self.prepare_books(multiple_sources=True)
            rename = Path.rename

            def block_second_publication(path, destination):
                if path.name == str(SECOND_SOURCE_ID) and destination.parent.parent.name == ".caltrash":
                    raise OSError("simulated temporary trash filesystem failure")
                return rename(path, destination)

            with mock.patch.object(BaseHandler, "user_id", return_value=1):
                cache = self._app.settings["cache"]
                with (
                    mock.patch.object(Path, "rename", block_second_publication),
                    mock.patch.object(cache, "_queue_pages_scan", create=True),
                ):
                    result = self.json("/api/book/merge", method="POST", body=MULTI_SOURCE_REQUEST)
                self.assertEqual(result["err"], "ok", result)
                self.assertTrue(result["cleanup_pending"])
                deleted = self.json(
                    "/api/admin/trash",
                    method="DELETE",
                    body=json.dumps({"idlist": [SOURCE_ID], "confirm": True}),
                    allow_nonstandard_methods=True,
                )
                self.assertEqual(deleted["deleted"], [SOURCE_ID], deleted)
            if phase == "prepare-missing-publication":
                (journal,) = (root / "library").glob(".talebook-merge-*/journal.json")
                staged = journal.parent / "sources" / str(SECOND_SOURCE_ID)
                staged.rename(root / "withheld-source-backup")

        def runTest(self):
            if phase in {"prepare-deleted-publication", "prepare-missing-publication"}:
                self.prepare_publication_recovery()
                return
            if phase == "verify-deleted-publication":
                with mock.patch.object(BaseHandler, "user_id", return_value=1):
                    self.assert_download(TARGET_ID, "epub", b"second EPUB")
                    self.assert_download(TARGET_ID, "pdf", b"source PDF")
                    trash = self.json("/api/admin/trash")
                    ids = {book["id"] for book in trash["items"]}
                    self.assertIn(SECOND_SOURCE_ID, ids)
                    self.assertNotIn(SOURCE_ID, ids)
                return
            if phase == "prepare-partial-recovery":
                self.prepare_partial_recovery()
                return
            if phase == "verify-partial-recovery":
                self.verify_partial_recovery()
                return
            if phase == "interrupt-merge":
                self.prepare_books()
                self.assert_guest_access_matches_scope()
                exit_after_commit(TARGET_ID, EXIT_AFTER_MERGE_COMMIT)
                with mock.patch.object(BaseHandler, "user_id", return_value=1):
                    response = self.json("/api/book/merge", method="POST", body=REQUEST)
                self.fail(f"Merge returned before reaching the interruption point: {response}")
            if phase == "interrupt-recovery":
                self.fail("Startup returned before reaching the recovery interruption point")

            from webserver.services import book_merge

            if phase == "interrupt-finalization":
                self.prepare_books()

                def stop_before_finalization(*_args):
                    self.assertFalse(_source_exists_in_calibre(root))
                    os._exit(EXIT_BEFORE_FINALIZATION)

                with (
                    mock.patch.object(book_merge, "_recover_merge", stop_before_finalization),
                    mock.patch.object(BaseHandler, "user_id", return_value=1),
                ):
                    response = self.json("/api/book/merge", method="POST", body=REQUEST)
                self.fail(f"Merge returned before reaching the finalization interruption point: {response}")

            cache = self._app.settings["cache"]
            with self._app.settings["SessionMaker"]() as session:
                aliases = AliasService(session).get_book_aliases(SOURCE_ID)
            if phase == "verify-finalization":
                self.assertEqual(aliases, [])
                books_in_trash = {entry.book_id for entry in cache.list_trash_entries()[0]}
                self.assertEqual(SOURCE_ID in books_in_trash, scope == "public")
                with mock.patch.object(BaseHandler, "user_id", return_value=1):
                    self.assert_download(TARGET_ID, "txt", b"target TXT")
                    self.assert_download(TARGET_ID, "pdf", b"source PDF")
                return

            self.assertEqual(aliases, ["Original alias"])
            self.assert_guest_access_matches_scope()
            with mock.patch.object(BaseHandler, "user_id", return_value=1):
                source = self.json(f"/api/book/{SOURCE_ID}")
                self.assertEqual(source["book"]["comments"], "Original source metadata")
                self.assert_download(TARGET_ID, "txt", b"target TXT")
                self.assert_download(SOURCE_ID, "pdf", b"source PDF")
                self.assertEqual(cache.formats(TARGET_ID), ("TXT",))
                with mock.patch.object(cache, "_queue_pages_scan", create=True):
                    result = self.json("/api/book/merge", method="POST", body=REQUEST)
                self.assertEqual(result["err"], "ok", result)
                self.assert_download(TARGET_ID, "txt", b"target TXT")
                self.assert_download(TARGET_ID, "pdf", b"source PDF")

    result = unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite([RestartRequest()]))
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(_run_child(Path(sys.argv[1]), sys.argv[2], sys.argv[3]))
