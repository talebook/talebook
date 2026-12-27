from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock, patch

from sqlalchemy import event, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from webserver.handlers.book_versions import MAX_WRITE_ATTEMPTS, BookVersions
from webserver.models import BookVersionMember


def test_mysql_concurrent_first_links_retry_entire_transaction(mysql_engine):
    engine = mysql_engine.execution_options(isolation_level="REPEATABLE READ")
    BookVersionMember.__table__.create(engine)
    first_read = Barrier(2, timeout=10)
    deadlocks = []

    @event.listens_for(engine, "handle_error")
    def record_deadlock(context):
        if context.original_exception.args[:1] == (1213,):
            deadlocks.append(1213)

    def link_pair(source_id, target_id):
        with Session(engine) as session:
            handler = BookVersions.__new__(BookVersions)
            handler.session = session
            handler.visible_uuid = Mock(side_effect=str)
            handler.can_edit = Mock(return_value=True)
            lock_members = handler.lock_members
            attempts = 0

            def lock_together(source_uuid, target_uuid):
                nonlocal attempts
                attempts += 1
                members = lock_members(source_uuid, target_uuid)
                if attempts == 1:
                    # Both transactions lock the same empty index gap before either inserts.
                    assert not members
                    first_read.wait()
                return members

            with patch.object(handler, "lock_members", side_effect=lock_together):
                response = handler.write_transaction(handler.link, source_id, target_id, "original", "translation")
            assert handler.visible_uuid.call_count == attempts * 2
            assert handler.can_edit.call_count == attempts * 2
            return response["err"], attempts

    with ThreadPoolExecutor(max_workers=2) as executor:
        tasks = [executor.submit(link_pair, 10, 11), executor.submit(link_pair, 20, 21)]
        outcomes = [task.result(timeout=20) for task in tasks]

    assert deadlocks == [1213]
    assert sorted(outcomes) == [("ok", 1), ("ok", 2)]
    with Session(engine) as session:
        rows = session.scalars(select(BookVersionMember).order_by(BookVersionMember.book_id)).all()
        assert [(row.book_id, row.book_uuid, row.version_type) for row in rows] == [
            (10, "10", "original"),
            (11, "11", "translation"),
            (20, "20", "original"),
            (21, "21", "translation"),
        ]
        assert rows[0].work_id == rows[1].work_id
        assert rows[2].work_id == rows[3].work_id
        assert rows[0].work_id != rows[2].work_id


def test_write_deadlock_exhaustion_returns_retryable_error():
    handler = BookVersions.__new__(BookVersions)
    handler.session = Mock()
    handler.session.get_bind.return_value = SimpleNamespace(dialect=SimpleNamespace(name="mysql"))
    operation = Mock(side_effect=OperationalError("statement", {}, Exception(1213, "deadlock")))

    assert handler.write_transaction(operation)["err"] == "book.version.retry"
    assert operation.call_count == MAX_WRITE_ATTEMPTS
    assert handler.session.rollback.call_count == MAX_WRITE_ATTEMPTS
