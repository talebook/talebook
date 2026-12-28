"""MCP tool implementations backed by Talebook's existing services and rules."""

import asyncio
import datetime
import json
import logging
from collections import defaultdict
from functools import cmp_to_key

from sqlalchemy import extract, or_

from webserver import loader, utils
from webserver.i18n import _
from webserver.models import Annotation, ReadingState


CONF = loader.get_settings()

MAX_SEARCH_LIMIT = 50
MAX_LIST_LIMIT = 50
MAX_STATE_LIST_LIMIT = 100
MAX_CATEGORY_PAGE_SIZE = 100
MAX_ANNOTATION_LIMIT = 100
MAX_CANDIDATES = 10
MAX_PROGRESS_BYTES = 8 * 1024
CATEGORY_TYPES = {"author", "publisher", "tag", "series", "rating", "format"}
EDITABLE_BOOK_FIELDS = {
    "authors",
    "title",
    "comments",
    "tags",
    "publisher",
    "isbn",
    "series",
    "rating",
    "language",
    "pubdate",
    "aliases",
}


class ToolError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def _error(code, message):
    return {"err": code, "msg": message}


def _parse_int(value, *, field, minimum=None, maximum=None, clamp=False, default=None):
    if value is None:
        if default is not None:
            return default
        raise ToolError("params.invalid", _("缺少参数：%s") % field)
    if isinstance(value, bool):
        raise ToolError("params.invalid", _("参数错误：%s") % field)
    if isinstance(value, float) and not value.is_integer():
        raise ToolError("params.invalid", _("参数错误：%s") % field)
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped or not (stripped.isdigit() or (stripped.startswith("-") and stripped[1:].isdigit())):
            raise ToolError("params.invalid", _("参数错误：%s") % field)
        value = int(stripped)
    elif isinstance(value, int):
        pass
    else:
        raise ToolError("params.invalid", _("参数错误：%s") % field)
    if minimum is not None and value < minimum:
        if clamp:
            return minimum
        raise ToolError("params.invalid", _("参数错误：%s") % field)
    if maximum is not None and value > maximum:
        if clamp:
            return maximum
        raise ToolError("params.invalid", _("参数错误：%s") % field)
    return value


def _limit_offset(args, *, default_limit, max_limit, unlimited_ok=False):
    limit = _parse_int(args.get("limit"), field="limit", minimum=1, maximum=max_limit, clamp=True, default=default_limit)
    offset = _parse_int(args.get("offset"), field="offset", minimum=0, default=0)
    return limit, offset


def _parse_book_id(args):
    if "book_id" not in args:
        raise ToolError("params.invalid", _("缺少参数：book_id"))
    value = _parse_int(args.get("book_id"), field="book_id")
    if value <= 0:
        raise ToolError("params.book.invalid", _("书籍不存在"))
    return value


def _require_visible_book(handler, book_id):
    if not handler.can_view_book(book_id):
        raise ToolError("params.book.invalid", _("书籍已不存在或无权访问"))
    book = handler.get_book(book_id, raise_exception=False)
    if not book:
        raise ToolError("params.book.invalid", _("书籍已不存在或无权访问"))
    return book


def _require_bool(args, key, default=None):
    if key not in args or args[key] is None:
        if default is None:
            raise ToolError("params.invalid", _("缺少参数：%s") % key)
        return default
    value = args[key]
    if not isinstance(value, bool):
        raise ToolError("params.invalid", _("参数必须为布尔值：%s") % key)
    return value


def _parse_str(value, *, field, required=False, default="", max_length=500):
    if value is None:
        if required:
            raise ToolError("params.invalid", _("缺少参数：%s") % field)
        return default
    if not isinstance(value, str):
        raise ToolError("params.invalid", _("参数错误：%s") % field)
    if len(value) > max_length:
        raise ToolError("params.invalid", _("参数过长：%s") % field)
    if required and not value.strip():
        raise ToolError("params.invalid", _("缺少参数：%s") % field)
    return value.strip() if required else value


def _format_books(handler, books):
    return handler.attach_reading_states([utils.BookFormatter(handler, b).format() for b in books])


def _author_book_ids(handler, names):
    ids = set()
    for author_name in names:
        author_id = handler.cache.get_item_id("authors", author_name)
        if author_id:
            ids.update(handler.db.get_books_for_category("authors", author_id))
    return ids


def _private_category_values(handler, meta, book_id):
    cache = handler.cache
    try:
        if meta == "tag":
            values = cache.field_for("tags", book_id) or ()
        elif meta == "author":
            values = cache.field_for("authors", book_id) or ()
        elif meta == "publisher":
            value = cache.field_for("publisher", book_id)
            values = (value,) if value else ()
        elif meta == "series":
            value = cache.field_for("series", book_id)
            values = (value,) if value else ()
        elif meta == "rating":
            value = cache.field_for("rating", book_id)
            values = (value,) if value else ()
        elif meta == "format":
            values = cache.field_for("formats", book_id) or ()
        else:
            return ()
    except Exception:
        return ()
    return values


def _subtract_private_categories(handler, meta, items):
    private_ids = handler._get_private_book_ids()
    if not private_ids:
        return items
    decrements = defaultdict(int)
    for book_id in private_ids:
        for value in _private_category_values(handler, meta, book_id):
            if meta == "author":
                name = str(value)
                decrements[("raw", name)] += 1
                decrements[("display", name.replace("|", ","))] += 1
            elif meta == "format":
                decrements[("raw", str(value).upper())] += 1
                decrements[("display", str(value).upper())] += 1
            elif meta == "rating":
                decrements[("raw", str(value))] += 1
                try:
                    decrements[("display", str(int(float(value))))] += 1
                except (TypeError, ValueError):
                    pass
            else:
                decrements[("raw", str(value))] += 1
                if meta == "author":
                    decrements[("display", str(value).replace("|", ","))] += 1
    output = []
    for item in items:
        name = str(item.get("name"))
        if meta == "author":
            reduction = max(decrements.get(("raw", name), 0), decrements.get(("display", name), 0))
        elif meta == "format":
            reduction = decrements.get(("display", name.upper()), 0)
        elif meta == "rating":
            reduction = max(decrements.get(("raw", name), 0), decrements.get(("display", name), 0))
        else:
            reduction = decrements.get(("raw", name), 0)
        if not reduction:
            output.append(item)
            continue
        original = item.get("count", 0)
        reduced = max(0, original - reduction)
        if original > 0 and reduced <= 0:
            continue
        updated = dict(item)
        updated["count"] = reduced
        output.append(updated)
    return output


async def tool_search_books(handler, args):
    from webserver.services.aliases import AliasService, find_simplified_alias_matches
    from webserver.services.metadata_search import simplified_search_key

    query = args.get("query") if "query" in args else args.get("name")
    if not isinstance(query, str) or not query.strip():
        raise ToolError("params.invalid", _("请输入搜索关键字"))
    if len(query) > 500:
        raise ToolError("params.invalid", _("搜索关键字过长"))
    limit, offset = _limit_offset(args, default_limit=20, max_limit=MAX_SEARCH_LIMIT)

    simplified = handler.use_simplified_keywords(query)
    ids = set(await handler.search_library(query))
    if simplified:
        title_alias_ids, author_names = await asyncio.to_thread(
            find_simplified_alias_matches, handler.settings["SessionMaker"], query
        )
    else:
        alias_service = AliasService(handler.session)
        title_alias_ids = alias_service.find_book_ids(query)
        author_names = alias_service.matching_author_names(query)
    ids.update(title_alias_ids)
    for author_name in author_names:
        author_id = handler.cache.get_item_id("authors", author_name)
        if author_id:
            ids.update(handler.db.get_books_for_category("authors", author_id))

    search_key = simplified_search_key if simplified else str.lower
    keyword = search_key(query.strip())

    def sort_key(book_id):
        book_title = search_key(handler.cache.field_for("title", book_id) or "")
        title_matched = (bool(keyword) and keyword in book_title) or book_id in title_alias_ids
        return (0 if title_matched else 1, -book_id)

    private_ids = handler._get_private_book_ids()
    visible_ids = [book_id for book_id in sorted(ids, key=sort_key) if book_id not in private_ids]
    total = len(visible_ids)
    page_ids = visible_ids[offset : offset + limit]
    books = handler.get_books(ids=page_ids, check_permission=False) if page_ids else []
    order = {book_id: index for index, book_id in enumerate(page_ids)}
    books.sort(key=lambda b: order.get(b["id"], len(order)))
    return {
        "err": "ok",
        "title": _("搜索：%(name)s") % {"name": query},
        "total": total,
        "offset": offset,
        "limit": limit,
        "books": _format_books(handler, books),
    }


def tool_list_categories(handler, args):
    from webserver.services.aliases import AliasService, normalize_alias

    meta = args.get("category") if "category" in args else args.get("meta")
    if not isinstance(meta, str) or meta not in CATEGORY_TYPES:
        raise ToolError("params.invalid", _("分类类型错误"))
    query = _parse_str(args.get("q"), field="q", default="", max_length=200)
    page = _parse_int(args.get("page"), field="page", minimum=1, default=1)
    page_size = _parse_int(
        args.get("page_size"),
        field="page_size",
        minimum=1,
        maximum=MAX_CATEGORY_PAGE_SIZE,
        clamp=True,
        default=MAX_CATEGORY_PAGE_SIZE,
    )
    titles = {
        "tag": _("全部标签"),
        "author": _("全部作者"),
        "series": _("丛书列表"),
        "rating": _("全部评分"),
        "publisher": _("全部出版社"),
        "format": _("全部格式"),
    }
    title = titles.get(meta, _("未知"))

    if meta == "format":
        format_count = defaultdict(int)
        with handler._db_lock:
            rows = handler.cache.backend.conn.get("SELECT format, count(*) FROM data GROUP BY format")
        for fmt, count in rows:
            format_count[fmt] = count
        items = [{"id": fmt, "name": fmt, "count": count} for fmt, count in format_count.items()]
    else:
        items = handler.get_category_with_count(meta)
    items = _subtract_private_categories(handler, meta, items)
    if meta == "author":
        alias_service = AliasService(handler.session)
        author_mapping = alias_service.author_mapping()
        grouped = {}
        for item in items:
            canonical = author_mapping.get(normalize_alias(item["name"]), item["name"])
            key = normalize_alias(canonical)
            if key not in grouped:
                grouped[key] = {"id": item["id"], "name": canonical, "count": 0, "members": []}
            grouped[key]["count"] += item["count"]
            grouped[key]["members"].append(item["name"])
        for item in grouped.values():
            if len(item["members"]) > 1:
                item["count"] = len(_author_book_ids(handler, item["members"]) - handler._get_private_book_ids())
            item.pop("members")
        items = list(grouped.values())

    unfiltered_total = len(items)
    query = query.strip()
    if query:
        search_key = str.casefold
        if meta in {"author", "publisher", "series", "tag"} and handler.use_simplified_keywords(query):
            from webserver.services.metadata_search import simplified_search_key

            search_key = simplified_search_key
        query_key = search_key(query)
        items = [item for item in items if query_key in search_key(str(item["name"]))]
    items.sort(
        key=lambda item: (
            -float(item["name"]) if meta == "rating" else -item["count"],
            str(item["name"]).casefold(),
            str(item["name"]),
            str(item["id"]),
        )
    )
    total = len(items)
    explicit_paging = "page" in args or "page_size" in args
    paginated = total > page_size or explicit_paging
    pages = max(1, (total + page_size - 1) // page_size) if paginated else 1
    start = (page - 1) * page_size
    if paginated:
        items = items[start : start + page_size]
    return {
        "err": "ok",
        "meta": meta,
        "title": title,
        "items": items,
        "total": total,
        "unfiltered_total": unfiltered_total,
        "page": page,
        "page_size": page_size if paginated else max(total, 1),
        "pages": pages,
        "paginated": paginated,
    }


def tool_list_books(handler, args):
    from webserver.services.aliases import AliasService

    meta = args.get("category") if "category" in args else args.get("meta")
    if not isinstance(meta, str) or meta not in CATEGORY_TYPES:
        raise ToolError("params.invalid", _("分类类型错误"))
    name = _parse_str(args.get("name"), field="name", required=True, max_length=500)
    limit, offset = _limit_offset(args, default_limit=20, max_limit=MAX_LIST_LIMIT)
    titles = {
        "tag": _('含有"%(name)s"标签的书籍'),
        "author": _('"%(name)s"编著的书籍'),
        "series": _('"%(name)s"丛书包含的书籍'),
        "rating": _("评分为%(name)s星的书籍"),
        "publisher": _('"%(name)s"出版的书籍'),
        "format": _('格式为"%(name)s"的书籍'),
    }
    title = titles.get(meta, _("未知")) % {"name": name}
    author_group = None

    if meta == "format":
        with handler._db_lock:
            matching_ids = [v[0] for v in handler.cache.backend.conn.get("SELECT book FROM data WHERE format = ?", (name,))]
        books = handler.db.get_data_as_dict(ids=matching_ids)
    elif meta == "author":
        alias_service = AliasService(handler.session)
        try:
            author_group = alias_service.get_author_group(name)
        except Exception:
            author_group = {"canonical": name, "names": [name], "aliases": []}
        name = author_group["canonical"]
        title = titles[meta] % {"name": name}
        ids = _author_book_ids(handler, author_group["names"])
        books = handler.db.get_data_as_dict(ids=ids)
    elif meta == "rating":
        if not name.isdigit():
            raise ToolError("params.rating.invalid", _("评分参数错误"))
        rating_value = int(name)
        try:
            rating_map = handler.cache.get_item_name_map("rating")
            item_id = rating_map.get(rating_value) or rating_map.get(str(rating_value))
        except AttributeError:
            item_id = handler.cache.get_item_id("rating", str(rating_value))
        if item_id:
            ids = handler.db.get_books_for_category("rating", item_id)
            books = handler.db.get_data_as_dict(ids=ids)
        else:
            books = []
    else:
        category = "tags" if meta == "tag" else meta
        item_id = handler.cache.get_item_id(category, name)
        if item_id:
            ids = handler.db.get_books_for_category(category, item_id)
            books = handler.db.get_data_as_dict(ids=ids)
        else:
            books = []

    books.sort(key=cmp_to_key(utils.compare_books_by_rating_or_id), reverse=True)
    private_ids = handler._get_private_book_ids()
    books = [b for b in books if b["id"] not in private_ids]
    total = len(books)
    page_books = books[offset : offset + limit]
    response = {
        "err": "ok",
        "title": title,
        "total": total,
        "offset": offset,
        "limit": limit,
        "books": _format_books(handler, page_books),
    }
    if meta == "author" and author_group is not None:
        response["canonical_author"] = author_group["canonical"]
        response["author_aliases"] = author_group["aliases"]
    return response


def tool_get_book_detail(handler, args):
    from webserver.services.convert import ConvertService

    book_id = _parse_book_id(args)
    if not handler.can_view_book(book_id):
        return _error("book.not_found", _("书籍不存在"))
    book = handler.get_book(book_id, raise_exception=False)
    if not book:
        return _error("book.not_found", _("书籍不存在"))
    book_info = utils.BookFormatter(handler, book).format(with_files=True, with_perms=True)
    try:
        from webserver.handlers.audiobook import _supports_audiobook_source, can_produce_audiobook

        book_info["can_create_audiobook"] = bool(
            CONF.get("AUDIOBOOK_ENABLED", True)
            and _supports_audiobook_source(book)
            and can_produce_audiobook(handler, book_id)
        )
    except Exception:
        book_info["can_create_audiobook"] = False
    from webserver.services.aliases import AliasService

    book_info["aliases"] = AliasService(handler.session).get_book_aliases(book_id)
    user_id = handler.user_id()
    if user_id:
        state = (
            handler.session.query(ReadingState)
            .filter(ReadingState.book_id == book_id, ReadingState.reader_id == user_id)
            .first()
        )
        if state:
            book_info["state"] = utils.ReadingStateFormatter.format_reading_state(state)
    return {
        "err": "ok",
        "kindle_sender": CONF.get("smtp_username", ""),
        "book": book_info,
        "conversion_options": ConvertService.get_conversion_options(book),
    }


def tool_get_reading_stats(handler, args):
    user_id = handler.user_id()
    now = datetime.datetime.now()
    current_year = now.year
    current_month = now.month
    total_reading = (
        handler.session.query(ReadingState).filter(ReadingState.reader_id == user_id, ReadingState.read_state == 1).count()
    )
    total_read_done = (
        handler.session.query(ReadingState).filter(ReadingState.reader_id == user_id, ReadingState.read_state == 2).count()
    )
    month_filter = (
        ReadingState.reader_id == user_id,
        extract("year", ReadingState.read_date) == current_year,
        extract("month", ReadingState.read_date) == current_month,
    )
    month_reading = handler.session.query(ReadingState).filter(*month_filter, ReadingState.read_state == 1).count()
    month_read_done = handler.session.query(ReadingState).filter(*month_filter, ReadingState.read_state == 2).count()
    month_read_done_states = (
        handler.session.query(ReadingState)
        .filter(*month_filter, ReadingState.read_state == 2)
        .order_by(ReadingState.read_date.desc())
        .limit(12)
        .all()
    )
    month_read_done_books = []
    for state in month_read_done_states:
        book = handler.get_book(state.book_id, raise_exception=False)
        if not book:
            continue
        book_data = utils.BookFormatter(handler, book).format()
        book_data["state"] = utils.ReadingStateFormatter.format_reading_state(state)
        month_read_done_books.append(book_data)
    current_reading_states = (
        handler.session.query(ReadingState)
        .filter(ReadingState.reader_id == user_id, ReadingState.read_state == 1)
        .order_by(ReadingState.read_date.desc())
        .limit(12)
        .all()
    )
    current_reading_books = []
    for state in current_reading_states:
        book = handler.get_book(state.book_id, raise_exception=False)
        if not book:
            continue
        book_data = utils.BookFormatter(handler, book).format()
        book_data["state"] = utils.ReadingStateFormatter.format_reading_state(state)
        current_reading_books.append(book_data)
    return {
        "err": "ok",
        "stats": {
            "total_reading": total_reading,
            "total_read_done": total_read_done,
            "month_reading": month_reading,
            "month_read_done": month_read_done,
            "current_year": current_year,
            "current_month": current_month,
        },
        "month_read_done_books": month_read_done_books,
        "current_reading_books": current_reading_books,
    }


def tool_get_reading_state(handler, args):
    book_id = _parse_book_id(args)
    _require_visible_book(handler, book_id)
    user_id = handler.user_id()
    state = (
        handler.session.query(ReadingState).filter(ReadingState.book_id == book_id, ReadingState.reader_id == user_id).first()
    )
    return utils.ReadingStateFormatter.format_reading_state_with_api_format(state)


def tool_set_reading_state(handler, args):
    book_id = _parse_book_id(args)
    _require_visible_book(handler, book_id)
    if "read_state" not in args:
        raise ToolError("params.invalid", _("缺少参数：read_state"))
    read_state = _parse_int(args.get("read_state"), field="read_state")
    if read_state not in (0, 1, 2):
        raise ToolError("params.invalid", _("阅读状态参数错误"))
    online_read = args.get("online_read")
    download = args.get("download")
    if online_read is not None and not isinstance(online_read, bool):
        raise ToolError("params.invalid", _("参数必须为布尔值：online_read"))
    if download is not None and not isinstance(download, bool):
        raise ToolError("params.invalid", _("参数必须为布尔值：download"))
    user_id = handler.user_id()
    state = (
        handler.session.query(ReadingState).filter(ReadingState.book_id == book_id, ReadingState.reader_id == user_id).first()
    )
    if not state:
        state = ReadingState(book_id, user_id)
        handler.session.add(state)
    state.set_read_state(read_state)
    if online_read is not None:
        state.set_online_read(online_read)
    if download is not None:
        state.set_download(download)
    handler.session.commit()
    state_names = {0: "未读", 1: "在读", 2: "已读完"}
    return {"err": "ok", "msg": _("阅读状态已设置为：%s") % state_names[read_state]}


def tool_set_favorite(handler, args):
    book_id = _parse_book_id(args)
    _require_visible_book(handler, book_id)
    favorite = _require_bool(args, "favorite")
    user_id = handler.user_id()
    state = (
        handler.session.query(ReadingState).filter(ReadingState.book_id == book_id, ReadingState.reader_id == user_id).first()
    )
    if not state:
        state = ReadingState(book_id, user_id)
        handler.session.add(state)
    state.set_favorite(favorite)
    handler.session.commit()
    action = "收藏" if favorite else "取消收藏"
    return {"err": "ok", "msg": _("%s成功") % action}


def tool_set_shelf(handler, args):
    book_id = _parse_book_id(args)
    _require_visible_book(handler, book_id)
    shelf = _require_bool(args, "shelf")
    user_id = handler.user_id()
    state = (
        handler.session.query(ReadingState).filter(ReadingState.book_id == book_id, ReadingState.reader_id == user_id).first()
    )
    if not state:
        state = ReadingState(book_id, user_id)
        handler.session.add(state)
    state.set_wants(shelf)
    handler.session.commit()
    return {"err": "ok", "msg": _("加入书架成功") if shelf else _("移除书架成功")}


def _list_reading_states(handler, args, *, field_column, field_value, order_column, title, default_limit):
    limit, offset = _limit_offset(args, default_limit=default_limit, max_limit=MAX_STATE_LIST_LIMIT)
    user_id = handler.user_id()
    states = (
        handler.session.query(ReadingState)
        .filter(ReadingState.reader_id == user_id, field_column == field_value)
        .order_by(order_column.desc())
        .all()
    )
    book_ids = [state.book_id for state in states]
    books_by_id = {book["id"]: book for book in handler.get_books(ids=book_ids)} if book_ids else {}
    visible = [(state, books_by_id[state.book_id]) for state in states if state.book_id in books_by_id]
    total = len(visible)
    page = visible[offset : offset + limit]
    books = []
    for state, book in page:
        book_data = utils.BookFormatter(handler, book).format()
        book_data["state"] = utils.ReadingStateFormatter.format_reading_state(state)
        books.append(book_data)
    return {"err": "ok", "title": title, "total": total, "offset": offset, "limit": limit, "books": books}


def tool_list_favorites(handler, args):
    return _list_reading_states(
        handler,
        args,
        field_column=ReadingState.favorite,
        field_value=1,
        order_column=ReadingState.favorite_date,
        title=_("我的收藏"),
        default_limit=MAX_LIST_LIMIT,
    )


def tool_list_shelf(handler, args):
    return _list_reading_states(
        handler,
        args,
        field_column=ReadingState.wants,
        field_value=1,
        order_column=ReadingState.wants_date,
        title=_("我的书架"),
        default_limit=MAX_LIST_LIMIT,
    )


def tool_list_reading(handler, args):
    return _list_reading_states(
        handler,
        args,
        field_column=ReadingState.read_state,
        field_value=1,
        order_column=ReadingState.read_date,
        title=_("在读书籍"),
        default_limit=MAX_LIST_LIMIT,
    )


def tool_list_read_done(handler, args):
    return _list_reading_states(
        handler,
        args,
        field_column=ReadingState.read_state,
        field_value=2,
        order_column=ReadingState.read_date,
        title=_("已读完书籍"),
        default_limit=MAX_LIST_LIMIT,
    )


def tool_list_annotations(handler, args):
    book_id = _parse_book_id(args)
    _require_visible_book(handler, book_id)
    scope = args.get("scope", "visible")
    if scope not in {"visible", "public", "mine"}:
        raise ToolError("params.invalid", _("笔记范围错误"))
    chapter = args.get("chapter")
    if chapter is not None and not isinstance(chapter, str):
        raise ToolError("params.invalid", _("参数错误：chapter"))
    if chapter is not None and len(chapter) > 500:
        raise ToolError("params.invalid", _("参数过长：chapter"))
    limit, offset = _limit_offset(args, default_limit=20, max_limit=MAX_ANNOTATION_LIMIT)
    user_id = handler.user_id()
    query = handler.session.query(Annotation).filter(
        Annotation.book_id == book_id,
        Annotation.root_id.is_(None),
        or_(Annotation.reader_id == user_id, Annotation.is_private.is_(False)),
    )
    if scope == "public":
        query = query.filter(Annotation.is_private.is_(False))
    elif scope == "mine":
        query = query.filter(Annotation.reader_id == user_id)
    if chapter is not None:
        query = query.filter(Annotation.chapter == chapter)
    total = query.count()
    rows = query.order_by(Annotation.chapter, Annotation.cfi, Annotation.id).offset(offset).limit(limit).all()
    annotations = []
    for annotation in rows:
        data = annotation.to_api_dict()
        if annotation.reader_id != user_id:
            data.pop("sources", None)
        data["can_edit"] = annotation.reader_id == user_id
        annotations.append(data)
    return {
        "err": "ok",
        "annotations": annotations,
        "total": total,
        "offset": offset,
        "limit": limit,
    }


def _book_refer_adapter(handler):
    from webserver.handlers import book as book_module

    adapter = book_module.BookRefer.__new__(book_module.BookRefer)
    adapter.session = handler.session
    adapter.db = handler.db
    adapter.cache = handler.cache
    adapter.current_user = handler.current_user
    adapter.user_id = handler.user_id
    adapter.request = handler.request
    adapter.application = handler.application
    adapter._db_lock = handler._db_lock
    adapter._plugin_runtime = None
    adapter._plugin_units = []
    adapter._plugin_task_keys = {}
    return adapter


def tool_lookup_metadata_candidates(handler, args):
    book_id = _parse_book_id(args)
    _require_visible_book(handler, book_id)
    limit = _parse_int(args.get("limit"), field="limit", minimum=1, maximum=MAX_CANDIDATES, clamp=True, default=5)
    mi = handler.db.get_metadata(book_id, index_is_id=True)
    if not mi:
        return _error("params.book.invalid", _("书籍不存在"))

    adapter = _book_refer_adapter(handler)
    books = adapter.plugin_search_books(mi)
    candidates = []
    for book in books:
        formatted = adapter._fmt_refer_book(book)
        if formatted:
            candidates.append(formatted)
            if len(candidates) >= limit:
                break
    summary = getattr(adapter, "_refer_summary", {})
    if isinstance(summary, dict):
        summary = dict(summary)
        if isinstance(summary.get("failures"), list):
            summary["failures"] = summary["failures"][:10]
    return {"err": "ok", "books": candidates, "summary": summary}


def tool_apply_book_metadata(handler, args):
    book_id = _parse_book_id(args)
    _require_visible_book(handler, book_id)
    current_user = handler.current_user
    if (
        not current_user
        or not current_user.can_edit()
        or not (handler.is_admin() or handler.is_book_owner(book_id, handler.user_id()))
    ):
        return _error("permission", _("无权操作"))
    provider_key = _parse_str(args.get("provider_key"), field="provider_key", required=True, max_length=200)
    provider_value = _parse_str(args.get("provider_value"), field="provider_value", required=True, max_length=500)
    only_meta = _require_bool(args, "only_meta", default=False)
    only_cover = _require_bool(args, "only_cover", default=False)
    if only_meta and only_cover:
        return _error("params.conflict", _("参数冲突"))

    from webserver.handlers import book as book_module
    from webserver.services.external_index import set_metadata_preserving_external_paths

    mi = handler.db.get_metadata(book_id, index_is_id=True)
    if not mi:
        return _error("params.book.invalid", _("书籍不存在"))
    adapter = _book_refer_adapter(handler)
    original_cover_data = mi.cover_data
    try:
        refer_mi = adapter.plugin_get_book_meta(provider_key, provider_value, mi)
    except RuntimeError as error:
        if error.args and isinstance(error.args[0], dict):
            return error.args[0]
        return _error("unknown.error", str(error))
    except Exception as error:
        logging.error("MCP metadata lookup failed for book %s: %s", book_id, type(error).__name__)
        return _error("httprequest.failed", _("元数据查询失败"))

    if provider_key == book_module.douban_v2.KEY and refer_mi is mi and not only_cover:
        return _error("metadata.not_found", _("未获取到所选记录，请重新搜索"))

    cover_fallback = False
    if only_cover:
        refer_cover_data = getattr(refer_mi, "cover_data", None)
        if refer_cover_data and len(refer_cover_data) > 1 and refer_cover_data[1]:
            mi.cover_data = refer_cover_data
            mi.timestamp = datetime.datetime.now(datetime.timezone.utc)
        else:
            return _error("cover.empty", _("获取到的封面数据为空"))
    else:
        if only_meta:
            refer_mi.cover_data = None
        else:
            if not refer_mi.cover_data and original_cover_data:
                refer_mi.cover_data = original_cover_data
                cover_fallback = True
            elif refer_mi.cover_data and len(refer_mi.cover_data) == 0:
                refer_mi.cover_data = None
        if len(refer_mi.tags) == 0 and len(mi.tags) == 0:
            tags = []
            refer_title = refer_mi.title or ""
            refer_comments = refer_mi.comments or ""
            refer_authors = refer_mi.authors or []
            for tag in CONF.get("BOOK_NAV", "").replace("=", "/").replace("\n", "/").split("/"):
                if not tag:
                    continue
                if tag in refer_title or tag in refer_comments:
                    tags.append(tag)
                elif tag in refer_authors:
                    tags.append(tag)
            if tags:
                mi.tags += tags[:8]
                handler.db.set_tags(book_id, mi.tags)
        mi.smart_update(refer_mi, replace_metadata=True)

    set_metadata_preserving_external_paths(handler.db, handler.session, book_id, mi)
    try:
        handler.session.commit()
    except Exception:
        handler.session.rollback()
    if cover_fallback:
        return {
            "err": "ok",
            "msg": _("书籍信息更新成功，但豆瓣封面获取失败，已使用本地原有封面"),
        }
    return {"err": "ok"}


def _validate_edit_value(key, value):
    delete_marker = value == "__DELETE__" or (isinstance(value, list) and len(value) == 1 and value[0] == "__DELETE__")
    if key in ("authors", "tags"):
        if delete_marker:
            return
        if (
            not isinstance(value, list)
            or len(value) > 200
            or any(not isinstance(item, str) or len(item) > 500 for item in value)
        ):
            raise ToolError("params.invalid", _("参数错误：%s") % key)
    elif key == "pubdate":
        if delete_marker or isinstance(value, str):
            return
        raise ToolError("params.pudate.invalid", _("出版日期参数错误"))
    elif key == "rating":
        if delete_marker or isinstance(value, (int, float)) and not isinstance(value, bool):
            return
        if isinstance(value, str) and len(value) <= 20:
            return
        raise ToolError("params.invalid", _("参数错误：%s") % key)
    elif key == "aliases":
        if not isinstance(value, list):
            raise ToolError("params.aliases.invalid", _("别名参数无效"))
    else:
        if delete_marker or isinstance(value, str):
            if isinstance(value, str) and len(value) > 100000:
                raise ToolError("params.invalid", _("参数过长：%s") % key)
            return
        raise ToolError("params.invalid", _("参数错误：%s") % key)


def tool_edit_book(handler, args):
    book_id = _parse_book_id(args)
    book = _require_visible_book(handler, book_id)
    current_user = handler.current_user
    if (
        not current_user
        or not current_user.can_edit()
        or not (handler.is_admin() or handler.is_book_owner(book_id, handler.user_id()))
    ):
        return _error("permission", _("无权操作"))

    data = {key: value for key, value in args.items() if key != "book_id"}
    unknown = sorted(set(data) - EDITABLE_BOOK_FIELDS)
    if unknown:
        raise ToolError("params.field.invalid", _("不支持编辑字段：%s") % ", ".join(unknown[:5]))
    for key, value in data.items():
        _validate_edit_value(key, value)

    from webserver.plugins.meta import common as meta_common
    from webserver.services.aliases import AliasService, clean_aliases
    from webserver.services.external_index import set_metadata_preserving_external_paths

    aliases = None
    if "aliases" in data:
        try:
            aliases = clean_aliases(data["aliases"], excluded=[data.get("title") or book["title"]])
        except ValueError:
            return _error("params.aliases.invalid", _("别名参数无效"))

    mi = handler.db.get_metadata(book_id, index_is_id=True)
    if not mi:
        return _error("params.book.invalid", _("书籍不存在"))
    original_title = mi.title
    original_authors = tuple(mi.authors or ())
    clear_tags = False
    for key, value in data.items():
        if key not in EDITABLE_BOOK_FIELDS or key in ("aliases", "pubdate"):
            continue
        is_delete = value == "__DELETE__" or (isinstance(value, list) and len(value) == 1 and value[0] == "__DELETE__")
        if is_delete:
            if key in ("authors", "tags"):
                mi.set(key, [])
                if key == "tags":
                    clear_tags = True
            else:
                mi.set(key, " ")
        else:
            mi.set(key, value)

    if mi.title != original_title:
        mi.title_sort = None
    if tuple(mi.authors or ()) != original_authors:
        mi.author_sort = None

    if data.get("pubdate"):
        if data["pubdate"] == "__DELETE__":
            mi.set("pubdate", None)
        else:
            content = meta_common.str2date(data["pubdate"])
            if content is None:
                return _error("params.pudate.invalid", _("出版日期参数错误，格式应为 2019-05-10或2019-05或2019年或2019"))
            mi.set("pubdate", content)

    if clear_tags or ("tags" in data and not data["tags"]):
        handler.db.set_tags(book_id, [])

    set_metadata_preserving_external_paths(handler.db, handler.session, book_id, mi)
    if aliases is not None:
        AliasService(handler.session).replace_book_aliases(book_id, aliases, title=mi.title)
    try:
        handler.session.commit()
    except Exception:
        handler.session.rollback()
    return {"err": "ok", "msg": _("更新成功")}


def _require_reading_access(handler, book_id):
    from webserver.handlers.reading_progress import ACCESS_ERROR_MESSAGES, reading_access_error

    error = reading_access_error(handler, book_id)
    if error:
        raise ToolError(error, _(ACCESS_ERROR_MESSAGES[error]))


def tool_get_reading_progress(handler, args):
    book_id = _parse_book_id(args)
    _require_reading_access(handler, book_id)
    user_id = handler.user_id()
    state = (
        handler.session.query(ReadingState).filter(ReadingState.book_id == book_id, ReadingState.reader_id == user_id).first()
    )
    if not state:
        return {"err": "ok", "progress": {}, "update_time": None}
    update_time = state.progress_update_time.isoformat() if state.progress_update_time else None
    return {"err": "ok", "progress": state.get_progress(), "update_time": update_time}


def tool_set_reading_progress(handler, args):
    from webserver.services import reading_progress as progress_service

    book_id = _parse_book_id(args)
    _require_reading_access(handler, book_id)
    progress = args.get("progress")
    if not isinstance(progress, dict):
        raise ToolError("params.invalid", _("阅读进度参数错误"))
    if len(json.dumps(progress)) > MAX_PROGRESS_BYTES:
        raise ToolError("params.invalid", _("阅读进度数据过大"))
    progress_service.lock_progress_transaction(handler.session)
    state = progress_service.save_progress(handler.session, book_id, handler.user_id(), progress)
    handler.session.commit()
    return {"err": "ok", "msg": _("阅读进度已保存"), "progress": state.get_progress()}


_TOOL_REGISTRY = [
    {
        "name": "search_books",
        "description": "按关键字、书名别名、作者或标签搜索当前读者可见的书籍。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "搜索关键字"},
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_SEARCH_LIMIT, "default": 20},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        "handler": tool_search_books,
    },
    {
        "name": "list_categories",
        "description": "列出作者、出版社、标签、丛书、评分或格式等分类及其可见书籍数量。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "category": {"type": "string", "enum": sorted(CATEGORY_TYPES)},
                "q": {"type": "string"},
                "page": {"type": "integer", "minimum": 1, "default": 1},
                "page_size": {"type": "integer", "minimum": 1, "maximum": MAX_CATEGORY_PAGE_SIZE, "default": 100},
            },
            "required": ["category"],
            "additionalProperties": False,
        },
        "handler": tool_list_categories,
    },
    {
        "name": "list_books",
        "description": "按作者、出版社、标签、丛书、评分或格式浏览当前读者可见的书籍。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "category": {"type": "string", "enum": sorted(CATEGORY_TYPES)},
                "name": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_LIST_LIMIT, "default": 20},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
            },
            "required": ["category", "name"],
            "additionalProperties": False,
        },
        "handler": tool_list_books,
    },
    {
        "name": "get_book_detail",
        "description": "获取单本书的详情、可用格式、权限、阅读状态和可转换格式。",
        "inputSchema": {
            "type": "object",
            "properties": {"book_id": {"type": "integer", "minimum": 1}},
            "required": ["book_id"],
            "additionalProperties": False,
        },
        "handler": tool_get_book_detail,
    },
    {
        "name": "get_reading_stats",
        "description": "获取当前读者的阅读统计（在读、读完、本月数据及书籍列表）。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "handler": tool_get_reading_stats,
    },
    {
        "name": "get_reading_state",
        "description": "获取指定书籍的阅读状态（阅读进度状态、收藏、书架）。",
        "inputSchema": {
            "type": "object",
            "properties": {"book_id": {"type": "integer", "minimum": 1}},
            "required": ["book_id"],
            "additionalProperties": False,
        },
        "handler": tool_get_reading_state,
    },
    {
        "name": "set_reading_state",
        "description": "设置指定书籍的阅读状态（0 未读、1 在读、2 已读完）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "book_id": {"type": "integer", "minimum": 1},
                "read_state": {"type": "integer", "enum": [0, 1, 2]},
                "online_read": {"type": "boolean"},
                "download": {"type": "boolean"},
            },
            "required": ["book_id", "read_state"],
            "additionalProperties": False,
        },
        "handler": tool_set_reading_state,
    },
    {
        "name": "set_favorite",
        "description": "收藏或取消收藏指定书籍。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "book_id": {"type": "integer", "minimum": 1},
                "favorite": {"type": "boolean"},
            },
            "required": ["book_id", "favorite"],
            "additionalProperties": False,
        },
        "handler": tool_set_favorite,
    },
    {
        "name": "set_shelf",
        "description": "将指定书籍加入或移出书架。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "book_id": {"type": "integer", "minimum": 1},
                "shelf": {"type": "boolean"},
            },
            "required": ["book_id", "shelf"],
            "additionalProperties": False,
        },
        "handler": tool_set_shelf,
    },
    {
        "name": "list_favorites",
        "description": "列出当前读者的收藏书籍。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_STATE_LIST_LIMIT, "default": 50},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
            },
            "additionalProperties": False,
        },
        "handler": tool_list_favorites,
    },
    {
        "name": "list_shelf",
        "description": "列出当前读者书架中的书籍。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_STATE_LIST_LIMIT, "default": 50},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
            },
            "additionalProperties": False,
        },
        "handler": tool_list_shelf,
    },
    {
        "name": "list_reading",
        "description": "列出当前读者正在阅读的书籍。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_STATE_LIST_LIMIT, "default": 50},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
            },
            "additionalProperties": False,
        },
        "handler": tool_list_reading,
    },
    {
        "name": "list_read_done",
        "description": "列出当前读者已读完的书籍。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_STATE_LIST_LIMIT, "default": 50},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
            },
            "additionalProperties": False,
        },
        "handler": tool_list_read_done,
    },
    {
        "name": "list_annotations",
        "description": "读取指定书籍中当前读者可见的笔记与评论；不会返回其他读者的同步来源。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "book_id": {"type": "integer", "minimum": 1},
                "scope": {"type": "string", "enum": ["visible", "public", "mine"], "default": "visible"},
                "chapter": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_ANNOTATION_LIMIT, "default": 20},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
            },
            "required": ["book_id"],
            "additionalProperties": False,
        },
        "handler": tool_list_annotations,
    },
    {
        "name": "lookup_metadata_candidates",
        "description": "为指定书籍查询可用的元数据候选记录。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "book_id": {"type": "integer", "minimum": 1},
                "limit": {"type": "integer", "minimum": 1, "maximum": MAX_CANDIDATES, "default": 5},
            },
            "required": ["book_id"],
            "additionalProperties": False,
        },
        "handler": tool_lookup_metadata_candidates,
    },
    {
        "name": "apply_book_metadata",
        "description": "将指定元数据候选应用到书籍（需要编辑权限与书籍所有权/管理员权限）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "book_id": {"type": "integer", "minimum": 1},
                "provider_key": {"type": "string"},
                "provider_value": {"type": "string"},
                "only_meta": {"type": "boolean", "default": False},
                "only_cover": {"type": "boolean", "default": False},
            },
            "required": ["book_id", "provider_key", "provider_value"],
            "additionalProperties": False,
        },
        "handler": tool_apply_book_metadata,
    },
    {
        "name": "edit_book",
        "description": "编辑书籍的标题、作者、标签、简介、出版社、ISBN、丛书、评分、语言或别名（需要编辑权限与所有权）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "book_id": {"type": "integer", "minimum": 1},
                "title": {"type": "string"},
                "authors": {"type": "array", "items": {"type": "string"}},
                "comments": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "publisher": {"type": "string"},
                "isbn": {"type": "string"},
                "series": {"type": "string"},
                "rating": {"type": ["number", "string"]},
                "language": {"type": "string"},
                "pubdate": {"type": "string"},
                "aliases": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["book_id"],
            "additionalProperties": False,
        },
        "handler": tool_edit_book,
    },
    {
        "name": "get_reading_progress",
        "description": "获取指定书籍的阅读进度数据。",
        "inputSchema": {
            "type": "object",
            "properties": {"book_id": {"type": "integer", "minimum": 1}},
            "required": ["book_id"],
            "additionalProperties": False,
        },
        "handler": tool_get_reading_progress,
    },
    {
        "name": "set_reading_progress",
        "description": "保存指定书籍的阅读进度数据（JSON 对象，最大 8KB）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "book_id": {"type": "integer", "minimum": 1},
                "progress": {"type": "object"},
            },
            "required": ["book_id", "progress"],
            "additionalProperties": False,
        },
        "handler": tool_set_reading_progress,
    },
]

TOOLS_BY_NAME = {tool["name"]: tool for tool in _TOOL_REGISTRY}


def tool_descriptors():
    return [
        {
            "name": tool["name"],
            "description": tool["description"],
            "inputSchema": tool["inputSchema"],
        }
        for tool in _TOOL_REGISTRY
    ]


async def call_tool(handler, name, arguments):
    if not isinstance(name, str) or name not in TOOLS_BY_NAME:
        raise ToolError("mcp.tool.unknown", _("未知工具：%s") % name)
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise ToolError("params.invalid", _("工具参数必须为对象"))
    if handler.current_user is None:
        raise ToolError("user.need_login", _("请先登录"))
    result = TOOLS_BY_NAME[name]["handler"](handler, arguments)
    if asyncio.iscoroutine(result):
        result = await result
    if not isinstance(result, dict):
        result = {"err": "ok", "result": result}
    return result
