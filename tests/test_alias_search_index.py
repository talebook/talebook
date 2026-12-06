from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from webserver.models import AuthorAlias, BookAlias
from webserver.services.aliases import AliasService, find_simplified_alias_matches


@pytest.fixture
def alias_database(tmp_path):
    # 使用磁盘上的 SQLite 测试库，让请求线程和重建索引的线程能用各自的连接访问同一份数据。
    path = (tmp_path / "aliases.db").as_posix()
    engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
    BookAlias.__table__.create(engine)
    AuthorAlias.__table__.create(engine)
    selects = []

    @event.listens_for(engine, "before_cursor_execute")
    def capture_selects(_conn, _cursor, statement, _parameters, _context, _executemany):
        if statement.startswith("SELECT"):
            selects.append(statement)

    yield sessionmaker(engine), selects
    engine.dispose()


def test_existing_aliases_support_concurrent_hits_and_misses_without_rescanning(alias_database):
    sessions, selects = alias_database
    with sessions.begin() as session:
        session.add(BookAlias(book_id=1, name="風帆‧舊夢", normalized_name="風帆‧舊夢"))
        session.add_all(
            [
                AuthorAlias(normalized_name=name, name=name, canonical_name="江河", canonical_normalized_name="江河")
                for name in ("江河", "風帆·舊夢")
            ]
        )

    queries = ["帆·旧梦", "帆‧舊夢", "無匹配甲", "無匹配乙"] * 3
    with ThreadPoolExecutor(max_workers=4) as workers:
        results = list(workers.map(lambda query: find_simplified_alias_matches(sessions, query), queries))

    for index, (book_ids, author_names) in enumerate(results):
        if queries[index].startswith("帆"):
            assert book_ids == {1}
            assert set(author_names) == {"江河", "風帆·舊夢"}
        else:
            assert book_ids == set()
            assert author_names == []
    # One initial snapshot, even when the first callers arrive concurrently.
    assert len(selects) == 2

    selects.clear()
    assert find_simplified_alias_matches(sessions, "风帆‧旧梦")[0] == {1}
    assert find_simplified_alias_matches(sessions, "新的无匹配词") == (set(), [])
    assert selects == []


def test_committed_creates_edits_and_deletes_refresh_the_alias_index(alias_database):
    sessions, selects = alias_database

    def find(query):
        book_ids, author_names = find_simplified_alias_matches(sessions, query)
        return book_ids, set(author_names)

    assert find("雾港来信") == (set(), set())
    with sessions() as session:
        service = AliasService(session)
        service.replace_book_aliases(1, ["霧港來信"])
        service.replace_author_group("江河", "江河", ["霧港來信"])
        assert find("雾港来信") == ({1}, {"江河", "霧港來信"})

        service.replace_book_aliases(1, ["煙雨舊夢"])
        service.replace_author_group("江河", "江河", ["煙雨舊夢"])
        assert find("雾港来信") == (set(), set())
        assert find("烟雨旧梦") == ({1}, {"江河", "煙雨舊夢"})

        selects.clear()
        service.delete_book_aliases(1)
        assert find("烟雨旧梦") == ({1}, {"江河", "煙雨舊夢"})
        session.rollback()
        assert find("烟雨旧梦") == ({1}, {"江河", "煙雨舊夢"})
        assert selects == []

        service.delete_book_aliases(1)
        session.commit()
        assert find("烟雨旧梦") == (set(), {"江河", "煙雨舊夢"})
        service.replace_author_group("江河", "江河", [])
        assert find("烟雨旧梦") == (set(), set())
        assert find("江河") == (set(), {"江河"})

    selects.clear()
    assert find("烟雨旧梦") == (set(), set())
    assert find("江河") == (set(), {"江河"})
    assert selects == []


def test_orm_updates_invalidate_only_after_commit(alias_database):
    sessions, selects = alias_database
    with sessions.begin() as session:
        session.add(BookAlias(book_id=1, name="霧港來信", normalized_name="霧港來信"))
    assert find_simplified_alias_matches(sessions, "雾港来信")[0] == {1}

    with sessions() as session:
        alias = session.query(BookAlias).one()
        alias.name = alias.normalized_name = "遠航書記"
        session.flush()
        selects.clear()
        assert find_simplified_alias_matches(sessions, "远航书记") == (set(), [])
        assert selects == []
        session.commit()

    assert find_simplified_alias_matches(sessions, "远航书记")[0] == {1}
    assert find_simplified_alias_matches(sessions, "雾港来信") == (set(), [])


def test_snapshot_reloads_when_an_alias_changes_during_loading(alias_database):
    sessions, _ = alias_database
    with sessions.begin() as session:
        session.add(BookAlias(book_id=1, name="霧港來信", normalized_name="霧港來信"))

    author_read_started = Event()
    resume_load = Event()
    engine = sessions.kw["bind"]

    @event.listens_for(engine, "before_cursor_execute")
    def pause_alias_load(_conn, _cursor, statement, _parameters, _context, _executemany):
        if "FROM author_aliases" in statement and not author_read_started.is_set():
            author_read_started.set()
            assert resume_load.wait(timeout=5)

    with ThreadPoolExecutor(max_workers=1) as worker:
        result = worker.submit(find_simplified_alias_matches, sessions, "远航书记")
        try:
            assert author_read_started.wait(timeout=5)
            with sessions.begin() as session:
                session.query(BookAlias).update({BookAlias.name: "遠航書記", BookAlias.normalized_name: "遠航書記"})
        finally:
            resume_load.set()
        assert result.result(timeout=5) == ({1}, [])

    assert find_simplified_alias_matches(sessions, "雾港来信") == (set(), [])
