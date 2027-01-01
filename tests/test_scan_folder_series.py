from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from webserver.models import Base, ScanFile
from webserver.services import scan
from webserver.services.autofill import AutoFillService
from webserver.services.scan_runtime import file_signature, full_hash


@pytest.fixture
def scanner(monkeypatch):
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        service = scan.ScanService()
        db = Mock()
        db.books_with_same_title.return_value = []
        db.new_api.field_for.return_value = datetime.now(timezone.utc)
        monkeypatch.setattr(type(service), "session", property(lambda self: session))
        monkeypatch.setattr(service, "db", db)
        monkeypatch.setattr(scan.AutoFillService, "auto_fill_all", lambda *args: None)

        def prepare(self, path, saved=None):
            title = Path(path).stem
            has_series = title == "embedded"
            metadata = SimpleNamespace(
                title=title,
                authors=["Author"],
                publisher="",
                tags=[],
                series="Original" if has_series else None,
                series_index=3.5 if has_series else None,
            )
            return {
                "metadata": metadata,
                "analysis": SimpleNamespace(media_type="ebook", to_dict=dict),
                "signature": file_signature(path),
                "hash": full_hash(path),
            }

        monkeypatch.setattr(type(service), "_prepare_file", prepare)
        yield service
    engine.dispose()


@pytest.mark.parametrize(
    ("mode", "trigger", "enabled"),
    [
        ("copy", "manual", True),
        ("move", "manual", True),
        ("index", "auto", True),
        ("copy", "event", True),
        ("copy", "manual", False),
    ],
)
def test_import_uses_scan_relative_folder(tmp_path, monkeypatch, scanner, mode, trigger, enabled):
    root = tmp_path / "incoming"
    paths = ["文学/文集/one.epub", "文学/文集/two.epub", "历史/文集/three.epub", "文学/embedded.epub", "loose.epub"]
    for relative_path in paths:
        path = root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(relative_path.encode("utf-8"))

    monkeypatch.setitem(scan.CONF, "import_series_from_folder", enabled)
    imported = {}
    library_file = tmp_path / "library.epub"
    library_file.touch()
    scanner.db.format_abspath.return_value = str(library_file)

    def write_book(metadata, files):
        imported[metadata.title] = (metadata.series, metadata.series_index)
        return len(imported)

    scanner.db.import_book.side_effect = write_book
    monkeypatch.setattr(
        "webserver.services.external_index.create_external_index_book",
        lambda db, mi, path, fmt: write_book(mi, [path]),
    )
    if trigger == "manual":
        scanner._do_scan(str(root))
        # The saved names belong to the scan that discovered the files.
        monkeypatch.setitem(scan.CONF, "scan_upload_path", str(tmp_path / "different-root"))
        scanner._do_import(None, 1, import_mode=mode)
    else:
        event_paths = [str(root / path) for path in paths] if trigger == "event" else None
        scanner._auto_cycle(str(root), event_paths, 1, mode, 20)

    assert imported == {
        "one": ("文学 / 文集" if enabled else None, None),
        "two": ("文学 / 文集" if enabled else None, None),
        "three": ("历史 / 文集" if enabled else None, None),
        "embedded": ("Original", 3.5),
        "loose": (None, None),
    }
    status = ScanFile.INDEXED if mode == "index" else ScanFile.IMPORTED
    assert {row.status for row in scanner.session.query(ScanFile)} == {status}
    assert all((root / path).exists() == (mode != "move") for path in paths)


def test_appending_format_leaves_existing_book_metadata_alone(tmp_path, monkeypatch, scanner):
    root = tmp_path / "incoming"
    path = root / "目录" / "existing.epub"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"another format of an existing book")
    monkeypatch.setitem(scan.CONF, "import_series_from_folder", True)
    scanner.db.books_with_same_title.return_value = {10}
    scanner.db.get_data_as_dict.return_value = [{"id": 10, "authors": ["Author"], "available_formats": "MOBI"}]

    scanner._do_scan(str(root))
    scanner._do_import(None, 1, import_mode="copy")

    row = scanner.session.query(ScanFile).one()
    assert (row.status, row.book_id) == (ScanFile.IMPORTED, 10)
    scanner.db.add_format.assert_called_once()
    scanner.db.import_book.assert_not_called()
    scanner.db.set_metadata.assert_not_called()
    scanner.db.new_api.set_field.assert_not_called()


def test_legacy_scan_record_without_folder_still_imports(tmp_path, monkeypatch, scanner):
    path = tmp_path / "folder" / "legacy.epub"
    path.parent.mkdir()
    path.write_bytes(b"legacy scan")
    row = ScanFile(str(path), full_hash(path), 1)
    row.status = ScanFile.READY
    scanner.session.add(row)
    scanner.session.commit()
    monkeypatch.setitem(scan.CONF, "import_series_from_folder", True)
    scanner.db.import_book.return_value = 1

    scanner._do_import(None, 1, import_mode="copy")

    assert row.status == ScanFile.IMPORTED
    assert scanner.db.import_book.call_args.args[0].series is None


@pytest.mark.parametrize("existing_series", [None, "Folder series"])
def test_autofill_only_supplies_series_when_missing(monkeypatch, existing_series):
    service = AutoFillService()
    db = Mock()
    monkeypatch.setattr(service, "db", db)
    monkeypatch.setattr(service, "session_maker", None)
    monkeypatch.setattr("webserver.services.autofill.utils.get_title_sort", lambda title: title)
    remote = SimpleNamespace(
        title="Book",
        authors=["Author"],
        series="Online series",
        series_index=8,
        cover_data=(None, None),
    )
    # Patch the class so teardown leaves no bound method on the shared service instance.
    monkeypatch.setattr(AutoFillService, "plugin_search_best_book_info", lambda self, mi: remote)
    metadata = SimpleNamespace(
        title="Book",
        authors=["Author"],
        series=existing_series,
        series_index=2 if existing_series else None,
        cover_data=(None, None),
        has_cover=False,
    )

    def smart_update(other, replace_metadata):
        metadata.series, metadata.series_index = other.series, other.series_index

    metadata.smart_update = smart_update
    assert service.do_fill_metadata(1, metadata)
    saved = db.set_metadata.call_args.args[1]
    assert (saved.series, saved.series_index) == ((existing_series, 2) if existing_series else ("Online series", 8))
