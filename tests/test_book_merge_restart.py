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
SCAN_HASH = "merge-restart-pdf"
EXIT_AFTER_MERGE_COMMIT = 71
EXIT_AFTER_UNDO_COMMIT = 72
EXIT_BEFORE_FINALIZATION = 73
REQUEST = json.dumps({"idlist": [TARGET_ID, SOURCE_ID], "target_id": TARGET_ID})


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
    if phase in {"interrupt-merge", "interrupt-finalization"}:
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

        def prepare_books(self):
            from calibre.ebooks.metadata.book.base import Metadata

            database = self._app.settings["legacy"]
            cache = database.new_api
            with mock.patch.object(cache, "_queue_pages_scan", create=True):
                for book_id, label, fmt, payload in (
                    (TARGET_ID, "target", "TXT", b"target TXT"),
                    (SOURCE_ID, "source", "PDF", b"source PDF"),
                ):
                    metadata = Metadata(f"Merge restart {label}", ["Merge Author"])
                    metadata.comments = f"Original {label} metadata"
                    cache.create_book_entry(metadata, force_id=book_id)
                    cache.add_format(book_id, fmt, io.BytesIO(payload), run_hooks=False)
            database.data.books_added((TARGET_ID, SOURCE_ID))
            with self._app.settings["SessionMaker"]() as session:
                for book_id in (TARGET_ID, SOURCE_ID):
                    item = models.Item()
                    item.book_id = book_id
                    item.scope = scope
                    item.collector_id = 1
                    session.add(item)
                scan = models.ScanFile("restart.pdf", SCAN_HASH, 0)
                scan.book_id = SOURCE_ID
                scan.status = models.ScanFile.IMPORTED
                session.add(scan)
                AliasService(session).replace_book_aliases(SOURCE_ID, ["Original alias"])

        def runTest(self):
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
                book_merge.recover_book_merges(cache, session)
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
