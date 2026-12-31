"""图书可见性校验的共享实现。

HTTP handler 与内部工具（站内助手等）使用同一套私藏可见性规则，避免出现第二套权限判断。
"""

from webserver.models import Item


def can_view_book(session, book_id, user_id, is_admin):
    if is_admin:
        return True
    try:
        book_id = int(book_id)
    except (TypeError, ValueError):
        return False
    item = session.get(Item, book_id)
    if not item or item.scope != "private":
        return True
    return bool(user_id and item.collector_id == user_id)


def private_book_ids(session, user_id, is_admin):
    if is_admin:
        return set()
    if user_id:
        query = session.query(Item.book_id).filter(
            Item.scope == "private",
            Item.collector_id.is_distinct_from(user_id),
        )
    else:
        query = session.query(Item.book_id).filter(Item.scope == "private")
    return {book_id for (book_id,) in query.all()}
