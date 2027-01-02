import json
from itertools import count
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from tornado.testing import AsyncHTTPTestCase
from tornado.web import Application

from webserver.handlers.book import BookShelf
from webserver.models import Base, Item, ReadingState, ScanFile, ShelfFolder, ShelfFolderBook
from webserver.services import scan
from webserver.services.scan_runtime import file_signature, full_hash
from webserver.services.shelf_folders import assign_shelf_folder, shelf_folder_contents
from webserver.utils import BookFormatter


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def test_reuses_single_level_category_and_hides_unavailable_branches(session):
    assign_shelf_folder(session, 1, ["文学"])
    session.commit()
    original = shelf_folder_contents(session, 0, {1})["folders"][0]

    assign_shelf_folder(session, 2, ["文学"])
    assign_shelf_folder(session, 3, ["文学", "中国文学", "鲁迅"])
    assign_shelf_folder(session, 4, ["私人资料", "同名"])
    session.commit()

    assert shelf_folder_contents(session, 0, {1, 2, 3})["folders"] == [original]
    contents = shelf_folder_contents(session, original["id"], {1, 2, 3})
    assert contents["book_ids"] == [2, 1]
    assert [folder["name"] for folder in contents["folders"]] == ["中国文学"]
    hidden = session.query(ShelfFolder).filter_by(name="私人资料").one()
    assert shelf_folder_contents(session, hidden.id, {1, 2, 3}) is None


@pytest.mark.parametrize(("mode", "automatic"), [("copy", False), ("move", False), ("index", False), ("copy", True)])
def test_scan_and_import_preserve_relative_folders_and_are_idempotent(session, tmp_path, monkeypatch, mode, automatic):
    root = tmp_path / "扫描根目录"
    # 两个同名目录位于不同分支。根目录下的书用来检查导入时不会生成多余的分类。
    paths = ["文学/中国文学/文集/呐喊.epub", "技术/文集/数据库.epub", "独立/单层.epub", "直属.epub"]
    for relative_path in paths:
        filename = root / relative_path
        filename.parent.mkdir(parents=True, exist_ok=True)
        filename.write_bytes(relative_path.encode("utf-8"))

    next_id = count(1)
    ids = {}

    def import_book(metadata, files):
        book_id = next(next_id)
        ids[metadata.title] = book_id
        (tmp_path / f"{book_id}.epub").write_bytes(b"library copy")
        return book_id

    db = Mock()
    db.books_with_same_title.return_value = []
    db.import_book.side_effect = import_book
    db.new_api.field_for.return_value = None
    db.format_abspath.side_effect = lambda book_id, *args, **kwargs: str(tmp_path / f"{book_id}.epub")

    def prepare(path, saved=None):
        return {
            "metadata": SimpleNamespace(title=path.rsplit(".", 1)[0], authors=[], publisher="", tags=[]),
            "analysis": SimpleNamespace(media_type="ebook", to_dict=dict),
            "signature": file_signature(path),
            "hash": full_hash(path),
        }

    service = scan.ScanService()
    monkeypatch.setattr(type(service), "session", property(lambda self: session))
    monkeypatch.setattr(service, "db", db)
    monkeypatch.setattr(service, "_prepare_file", prepare)
    monkeypatch.setattr(scan.AutoFillService, "auto_fill_all", lambda *args: None)
    monkeypatch.setattr(
        scan,
        "add_external_index_record",
        lambda db, session, metadata, path, *args, **kwargs: (import_book(metadata, [path]), True),
    )

    if automatic:
        service._auto_cycle(str(root), None, 1, mode, 20)
    else:
        service._do_scan(str(root))
        assert session.query(ScanFile).filter_by(status=ScanFile.READY).count() == len(paths)
        assert session.query(ShelfFolder).count() == 0
        service._do_import(None, 1, import_mode=mode)
    status = ScanFile.INDEXED if mode == "index" else ScanFile.IMPORTED
    assert session.query(ScanFile).filter_by(status=status).count() == len(paths)
    assert all((root / path).is_file() == (mode != "move") for path in paths)

    visible = set(ids.values())
    root_contents = shelf_folder_contents(session, 0, visible)
    assert root_contents["book_ids"] == []
    top = {folder["name"]: folder["id"] for folder in root_contents["folders"]}
    assert set(top) == {"文学", "技术", "独立"}
    middle = shelf_folder_contents(session, top["文学"], visible)["folders"][0]
    left = shelf_folder_contents(session, middle["id"], visible)["folders"][0]
    right = shelf_folder_contents(session, top["技术"], visible)["folders"][0]
    assert left["name"] == right["name"] == "文集"
    assert left["id"] != right["id"]
    for folder_id, path in zip((left["id"], right["id"], top["独立"]), paths[:3], strict=True):
        contents = shelf_folder_contents(session, folder_id, visible)
        assert contents["book_ids"] == [ids[str(root / path).rsplit(".", 1)[0]]]
    assert [part["name"] for part in shelf_folder_contents(session, left["id"], visible)["trail"]] == [
        "文学",
        "中国文学",
        "文集",
    ]

    service._do_scan(str(root))
    service._do_import(None, 1, import_mode=mode)
    assert session.query(ScanFile).count() == len(paths)
    assert session.query(ShelfFolder).count() == 6
    assert session.query(ShelfFolderBook).count() == 3
    assert next(next_id) == 5


class TestShelfFolderApi(AsyncHTTPTestCase):
    def get_app(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        session_maker = sessionmaker(bind=engine)
        with session_maker() as db_session:
            state = ReadingState(1, 1)
            state.set_wants(True)
            private_item = Item()
            private_item.book_id = 3
            private_item.scope = "private"
            private_item.collector_id = 2
            db_session.add_all([state, private_item])
            assign_shelf_folder(db_session, 2, ["公开分类"])
            assign_shelf_folder(db_session, 3, ["私有分类"])
            db_session.commit()

        class ShelfHandler(BookShelf):
            def prepare(self):
                self.api_url = self.cdn_url = ""

            def user_id(self):
                return 1 if self.request.headers.get("X-Test-Reader") else None

            def get_current_user(self):
                if self.user_id():
                    return SimpleNamespace(id=1, username="reader", is_admin=lambda: False, can_view=lambda: True)
                return None

        library = Mock(spec_set=["get_data_as_dict", "new_api"])
        library.new_api = Mock(spec_set=["all_book_ids"])
        library.new_api.all_book_ids.return_value = {1, 2, 3}
        library.get_data_as_dict.side_effect = lambda ids: [{"id": book_id} for book_id in ids]
        return Application(
            [(r"/api/shelf", ShelfHandler)],
            SessionMaker=session_maker,
            legacy=library,
            build_time=0,
            default_cover=None,
        )

    def test_folder_scope_and_legacy_shelf(self):
        def fetch_shelf(query="", logged_in=True):
            headers = {"X-Test-Reader": "1"} if logged_in else {}
            return json.loads(self.fetch("/api/shelf" + query, headers=headers).body)

        with patch.object(BookFormatter, "format", lambda formatter: {"id": formatter.book["id"]}):
            assert fetch_shelf("?folder=0", logged_in=False)["err"] == "user.need_login"
            assert fetch_shelf("?folder=invalid")["err"] == "params.invalid"
            assert [book["id"] for book in fetch_shelf()["books"]] == [1]
            root = fetch_shelf("?folder=0")
            assert root["err"] == "ok"
            assert [folder["name"] for folder in root["folders"]] == ["公开分类"]
            folder = root["folders"][0]
            contents = fetch_shelf(f"?folder={folder['id']}")
            assert contents["trail"] == [folder]
            assert [book["id"] for book in contents["books"]] == [2]
            assert not contents["books"][0]["state"]["wants"]
