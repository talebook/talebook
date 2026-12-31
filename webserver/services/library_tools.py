"""书库操作工具的统一注册表。

站内助手不直接访问数据库或外部服务，而是像 MCP 工具层一样从这里的注册表取工具，
执行时复用现有权限判断（library_access）和业务服务（external_index、aliases、mail 等）。
TB-707 的 MCP 工具层合入后，可将本注册表的 handler 替换为对应的 MCP 工具后端，
助手的工具筛选、调用上限与确认流程保持不变。
"""

import json
import os
import re
from dataclasses import dataclass, field

from webserver import demo_mode
from webserver.models import Item, ReadingState
from webserver.services.book_push import record_book_push
from webserver.services.library_access import can_view_book, private_book_ids


GROUP_SEARCH = "search"
GROUP_READING = "reading"
GROUP_METADATA = "metadata"
GROUP_PUSH = "push"
GROUP_TOOLS = "tools"

DOMAIN_KEYWORDS = {
    GROUP_READING: (
        "прочит",
        "читаю",
        "избранн",
        "хочу читать",
        "закладк",
        "阅读状态",
        "读过",
        "在读",
        "书架",
        "收藏",
        "想读",
        "书单",
        "进度",
        "标记",
        "favorite",
        "shelf",
        "reading",
        "progress",
    ),
    GROUP_METADATA: (
        "метаданн",
        "автор",
        "названи",
        "удал",
        "тег",
        "元数据",
        "补全",
        "作者",
        "标签",
        "简介",
        "出版",
        "书名",
        "修改",
        "更新",
        "删除",
        "metadata",
        "author",
        "tag",
        "title",
        "delete",
        "update",
    ),
    GROUP_PUSH: ("отправ", "почт", "устройств", "送书", "推送", "发送", "kindle", "邮箱", "设备", "send", "push", "mail"),
    GROUP_TOOLS: (
        "инструмент",
        "плагин",
        "转换",
        "替换",
        "修复",
        "美化",
        "简繁",
        "排版",
        "工具",
        "convert",
        "replace",
        "beautify",
        "tool",
    ),
}

EMAIL_RE = re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$")
MAX_BATCH_SIZE = 50


class ToolError(RuntimeError):
    """面向读者的工具错误，不包含路径、密钥或堆栈。"""


@dataclass
class ToolContext:
    session: object
    db: object
    cache: object
    user: object
    settings: dict = field(default_factory=dict)
    site_url: str = ""

    @property
    def user_id(self):
        return self.user.id if self.user else None

    @property
    def is_admin(self):
        return bool(self.user and self.user.is_admin())

    @property
    def read_only(self):
        return demo_mode.is_demo_restricted(self.settings or {}, self.user)

    def can_view(self, book_id):
        return can_view_book(self.session, book_id, self.user_id, self.is_admin)

    def can_manage(self, book_id):
        if not self.user or not self.user.can_edit():
            return False
        if self.is_admin:
            return True
        if int(self.settings.get("auto_login", 0) or 0):
            return True
        return self.session.query(Item).filter(Item.book_id == int(book_id), Item.collector_id == self.user_id).count() > 0

    def require_visible(self, book_id):
        if type(book_id) is not int or book_id <= 0:
            raise ToolError("参数错误：book_id 无效")
        if not self.cache.has_id(book_id) or not self.can_view(book_id):
            raise ToolError("书籍不存在或无权访问")
        return book_id

    def require_manage(self, book_id):
        book_id = self.require_visible(book_id)
        if not self.can_manage(book_id):
            raise ToolError("无权操作：需要编辑权限且为书籍所有者或管理员")
        return book_id


@dataclass
class ToolSpec:
    name: str
    group: str
    description: str
    parameters: dict
    handler: object
    requires_confirmation: bool = False
    destructive: bool = False
    bulk: bool = False
    mutates: bool = True
    impact: object = None

    def to_openai_tool(self):
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class LibraryToolRegistry:
    def __init__(self):
        self._tools = {}

    def register(self, spec):
        self._tools[spec.name] = spec
        return spec

    def get(self, name):
        return self._tools.get(name)

    def all_tools(self):
        return list(self._tools.values())

    def select_groups(self, question):
        text = (question or "").lower()
        groups = {GROUP_SEARCH}
        for group, keywords in DOMAIN_KEYWORDS.items():
            if any(keyword in text for keyword in keywords):
                groups.add(group)
        return groups

    def tools_for_groups(self, groups):
        return [tool for tool in self._tools.values() if tool.group in groups]


def _summary(book):
    formats = sorted(
        {str(key)[4:].upper() for key in book if str(key).startswith("fmt_") and book.get(key)}
        | {str(fmt).upper() for fmt in (book.get("formats") or [])}
    )
    return {
        "id": book["id"],
        "title": book.get("title") or "",
        "authors": [str(author) for author in (book.get("authors") or [])],
        "tags": [str(tag) for tag in (book.get("tags") or [])][:8],
        "series": book.get("series") or "",
        "formats": formats,
    }


def _book_rows(ctx, ids):
    ids = [int(book_id) for book_id in ids]
    if not ids:
        return {}
    rows = ctx.db.get_data_as_dict(ids=ids) or []
    return {row["id"]: row for row in rows}


def _visible_ids(ctx):
    hidden = private_book_ids(ctx.session, ctx.user_id, ctx.is_admin)
    return [book_id for book_id in sorted(ctx.cache.all_book_ids()) if book_id not in hidden]


def _string_arg(args, key, limit=500):
    value = args.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ToolError("参数错误：%s 必须是字符串" % key)
    value = value.strip()
    if len(value) > limit:
        raise ToolError("参数错误：%s 过长" % key)
    return value


def _list_arg(args, key, limit=50):
    value = args.get(key)
    if value is None:
        return None
    if isinstance(value, str):
        value = [part.strip() for part in re.split(r"[,，]", value) if part.strip()]
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ToolError("参数错误：%s 必须是字符串数组" % key)
    items = []
    for item in value:
        item = item.strip()
        if item and item not in items:
            items.append(item[:100])
    if len(items) > limit:
        raise ToolError("参数错误：%s 数量过多" % key)
    return items


def _book_id_arg(args, key="book_id"):
    book_id = args.get(key)
    if type(book_id) is not int or book_id <= 0:
        raise ToolError("参数错误：book_id 无效")
    return book_id


# ---------------------------------------------------------------------------
# 找书：搜索与详情
# ---------------------------------------------------------------------------


def search_books(ctx, args):
    query = (_string_arg(args, "query", 200) or "").strip()
    author = (_string_arg(args, "author", 100) or "").strip()
    try:
        limit = int(args.get("limit") or 10)
    except (TypeError, ValueError):
        limit = 10
    limit = max(1, min(limit, 20))
    visible = _visible_ids(ctx)
    if not visible:
        return {"books": [], "total": 0, "truncated": False}
    if query:
        try:
            matched = set(ctx.cache.search(query)) & set(visible)
        except Exception:
            matched = set()
        if not matched:
            rows = _book_rows(ctx, visible)
            keyword = query.lower()
            matched = {
                book_id
                for book_id, book in rows.items()
                if keyword in (book.get("title") or "").lower()
                or any(keyword in str(item).lower() for item in (book.get("authors") or []))
                or any(keyword in str(item).lower() for item in (book.get("tags") or []))
            }
        rows = list(_book_rows(ctx, matched).values())
    else:
        rows = list(_book_rows(ctx, visible).values())
    if author:
        keyword = author.lower()
        rows = [book for book in rows if any(keyword in str(item).lower() for item in (book.get("authors") or []))]
    rows.sort(key=lambda book: str(book.get("timestamp") or ""), reverse=True)
    total = len(rows)
    return {
        "books": [_summary(book) for book in rows[:limit]],
        "total": total,
        "truncated": total > limit,
    }


def get_book(ctx, args):
    book_id = ctx.require_visible(_book_id_arg(args))
    rows = _book_rows(ctx, [book_id])
    book = rows.get(book_id)
    if not book:
        raise ToolError("书籍不存在或无权访问")
    detail = _summary(book)
    mi = ctx.db.get_metadata(book_id, index_is_id=True)
    detail.update(
        {
            "publisher": book.get("publisher") or "",
            "pubdate": str(book.get("pubdate") or ""),
            "isbn": book.get("isbn") or (getattr(mi, "isbn", "") or ""),
            "comments": str(book.get("comments") or "")[:1000],
            "series": book.get("series") or "",
        }
    )
    return detail


# ---------------------------------------------------------------------------
# 阅读状态与书单
# ---------------------------------------------------------------------------


def _state_dict(state):
    return {
        "book_id": state.book_id,
        "favorite": bool(state.favorite),
        "wants": bool(state.wants),
        "read_state": int(state.read_state or 0),
        "read_date": state.read_date.isoformat() if state.read_date else None,
    }


def get_reading_state(ctx, args):
    if "book_id" in args and args.get("book_id") not in (None, ""):
        book_id = ctx.require_visible(_book_id_arg(args))
        state = (
            ctx.session.query(ReadingState)
            .filter(ReadingState.book_id == book_id, ReadingState.reader_id == ctx.user_id)
            .first()
        )
        if not state:
            return {"book_id": book_id, "favorite": False, "wants": False, "read_state": 0, "read_date": None}
        result = _state_dict(state)
        rows = _book_rows(ctx, [book_id])
        result["title"] = rows.get(book_id, {}).get("title") or ""
        return result

    visible = set(_visible_ids(ctx))
    states = (
        ctx.session.query(ReadingState)
        .filter(ReadingState.reader_id == ctx.user_id)
        .order_by(ReadingState.read_date.desc())
        .all()
    )
    states = [state for state in states if state.book_id in visible and (state.favorite or state.wants or state.read_state)][
        :50
    ]
    rows = _book_rows(ctx, [state.book_id for state in states])
    items = []
    for state in states:
        item = _state_dict(state)
        item["title"] = rows.get(state.book_id, {}).get("title") or ""
        items.append(item)
    return {"items": items, "total": len(items)}


def set_reading_state(ctx, args):
    book_id = ctx.require_visible(_book_id_arg(args))
    updates = {}
    if "favorite" in args and args["favorite"] is not None:
        if not isinstance(args["favorite"], bool):
            raise ToolError("参数错误：favorite 必须是布尔值")
        updates["favorite"] = args["favorite"]
    if "wants" in args and args["wants"] is not None:
        if not isinstance(args["wants"], bool):
            raise ToolError("参数错误：wants 必须是布尔值")
        updates["wants"] = args["wants"]
    if "read_state" in args and args["read_state"] is not None:
        try:
            read_state = int(args["read_state"])
        except (TypeError, ValueError):
            raise ToolError("参数错误：read_state 必须是 0、1 或 2")
        if read_state not in (0, 1, 2):
            raise ToolError("参数错误：read_state 必须是 0、1 或 2")
        updates["read_state"] = read_state
    if not updates:
        raise ToolError("参数错误：至少提供 favorite、wants 或 read_state 之一")

    state = (
        ctx.session.query(ReadingState).filter(ReadingState.book_id == book_id, ReadingState.reader_id == ctx.user_id).first()
    )
    if not state:
        state = ReadingState(book_id, ctx.user_id)
        ctx.session.add(state)
    if "favorite" in updates:
        state.set_favorite(updates["favorite"])
    if "wants" in updates:
        state.set_wants(updates["wants"])
    if "read_state" in updates:
        state.set_read_state(updates["read_state"])
    ctx.session.commit()
    result = _state_dict(state)
    result["title"] = _book_rows(ctx, [book_id]).get(book_id, {}).get("title") or ""
    return result


# ---------------------------------------------------------------------------
# 元数据维护
# ---------------------------------------------------------------------------


def _normalize_metadata_args(args):
    updates = {}
    if "title" in args and args["title"] is not None:
        title = _string_arg(args, "title", 300)
        if not title:
            raise ToolError("参数错误：title 不能为空")
        updates["title"] = title
    if "authors" in args and args["authors"] is not None:
        authors = _list_arg(args, "authors", 20)
        if not authors:
            raise ToolError("参数错误：authors 不能为空")
        updates["authors"] = authors
    if "tags" in args and args["tags"] is not None:
        updates["tags"] = _list_arg(args, "tags", 50) or []
    for key, limit in (("publisher", 200), ("series", 200), ("comments", 2000), ("language", 40), ("isbn", 40)):
        if key in args and args[key] is not None:
            updates[key] = _string_arg(args, key, limit) or ""
    return updates


def _apply_metadata(ctx, book_id, updates, mi=None):
    from webserver.services.external_index import set_metadata_preserving_external_paths

    if mi is None:
        mi = ctx.db.get_metadata(book_id, index_is_id=True)
    if not mi:
        raise ToolError("无法读取书籍元数据")
    original_title = mi.title
    original_authors = tuple(mi.authors or ())
    clear_tags = False
    for key, value in updates.items():
        if key == "tags":
            mi.set("tags", list(value))
            if not value:
                clear_tags = True
        elif key == "authors":
            mi.set("authors", list(value))
        else:
            mi.set(key, value)
    if mi.title != original_title:
        mi.title_sort = None
    if tuple(mi.authors or ()) != original_authors:
        mi.author_sort = None
    if clear_tags:
        ctx.db.set_tags(book_id, [])
    set_metadata_preserving_external_paths(ctx.db, ctx.session, book_id, mi)
    return updates


def update_book_metadata(ctx, args):
    book_id = ctx.require_manage(_book_id_arg(args))
    updates = _normalize_metadata_args(args)
    if not updates:
        raise ToolError("参数错误：没有可更新的元数据字段")
    _apply_metadata(ctx, book_id, updates)
    return {"book_id": book_id, "updated_fields": sorted(updates.keys())}


def _batch_ids(args):
    raw = args.get("book_ids")
    if not isinstance(raw, list) or not raw:
        raise ToolError("参数错误：book_ids 必须是非空数组")
    if len(raw) > MAX_BATCH_SIZE:
        raise ToolError("参数错误：一次最多修改 %d 本书" % MAX_BATCH_SIZE)
    ids = []
    for book_id in raw:
        if type(book_id) is not int or book_id <= 0:
            raise ToolError("参数错误：book_ids 包含无效 ID")
        if book_id not in ids:
            ids.append(book_id)
    return ids


def _batch_updates(ctx, args):
    tags_add = _list_arg(args, "tags_add", 20) or []
    tags_remove = _list_arg(args, "tags_remove", 20) or []
    shared = {}
    for key, limit in (("publisher", 200), ("series", 200)):
        if key in args and args[key] is not None:
            shared[key] = _string_arg(args, key, limit) or ""
    if not (tags_add or tags_remove or shared):
        raise ToolError("参数错误：至少提供 tags_add、tags_remove、publisher 或 series 之一")
    return tags_add, tags_remove, shared


def batch_update_metadata(ctx, args):
    book_ids = _batch_ids(args)
    tags_add, tags_remove, shared = _batch_updates(ctx, args)
    for book_id in book_ids:
        ctx.require_manage(book_id)
    # 先一次性确认全部书籍存在且可读取，避免写到一半才发现无效 ID 留下部分修改。
    rows = _book_rows(ctx, book_ids)
    missing = [book_id for book_id in book_ids if book_id not in rows]
    if missing:
        raise ToolError("书籍不存在：ID=%d" % missing[0])
    metadata = {}
    for book_id in book_ids:
        mi = ctx.db.get_metadata(book_id, index_is_id=True)
        if not mi:
            raise ToolError("无法读取书籍元数据：ID=%d" % book_id)
        metadata[book_id] = mi
    updated = []
    for book_id in book_ids:
        updates = dict(shared)
        if tags_add or tags_remove:
            current = [str(tag) for tag in (rows[book_id].get("tags") or [])]
            remove_set = set(tags_remove)
            merged = [tag for tag in current if tag not in remove_set]
            for tag in tags_add:
                if tag not in merged:
                    merged.append(tag)
            updates["tags"] = merged
        try:
            _apply_metadata(ctx, book_id, updates, mi=metadata[book_id])
        except ToolError as exc:
            if updated:
                raise ToolError("%s（已更新：%s）" % (exc, "、".join("#%d" % item for item in updated)))
            raise
        updated.append(book_id)
    return {"updated": updated, "total": len(updated)}


def delete_book(ctx, args):
    book_id = ctx.require_visible(_book_id_arg(args))
    if not ctx.user or not ctx.user.can_edit() or not ctx.user.can_delete():
        raise ToolError("无权操作：需要编辑与删除权限")
    if not ctx.can_manage(book_id):
        raise ToolError("无权操作：需要为书籍所有者或管理员")
    rows = _book_rows(ctx, [book_id])
    book = rows.get(book_id)
    if not book:
        raise ToolError("书籍不存在或无权访问")

    from webserver.models import ScanFile
    from webserver.services.aliases import AliasService
    from webserver.services.external_index import (
        delete_external_index_book_record,
        is_external_index_book,
    )

    item = ctx.session.get(Item, book_id)
    permanent = bool(item and item.scope == "private")
    external_indexed = is_external_index_book(ctx.session, book_id)
    if external_indexed:
        delete_external_index_book_record(ctx.db, book_id)
    else:
        ctx.db.delete_book(book_id, permanent=permanent)
    ctx.session.query(ScanFile).filter(ScanFile.book_id == book_id).delete()
    AliasService(ctx.session).delete_book_aliases(book_id)
    if external_indexed:
        ctx.session.query(Item).filter(Item.book_id == book_id).delete()
    ctx.session.commit()
    return {"deleted": book_id, "title": book.get("title") or ""}


# ---------------------------------------------------------------------------
# 送书
# ---------------------------------------------------------------------------


def _send_target(ctx, args, book_id):
    book = _book_rows(ctx, [book_id]).get(book_id)
    if not book:
        raise ToolError("书籍不存在或无权访问")
    email = _string_arg(args, "email", 200)
    if not email:
        email = str((ctx.user.extra or {}).get("kindle_email") or "").strip()
    if not email:
        raise ToolError("未配置接收邮箱：请先绑定 Kindle 邮箱或指定 email")
    if not EMAIL_RE.match(email):
        raise ToolError("邮箱地址格式不正确")
    if not ctx.settings.get("ALLOW_GUEST_PUSH", True):
        if not ctx.user.can_push():
            raise ToolError("无权进行推送，请联系管理员检查权限")
        if not ctx.user.is_active():
            raise ToolError("无权进行操作，请先激活账号")
    file_format = None
    file_path = None
    for fmt in ("epub", "azw3", "pdf", "mobi", "txt"):
        path = book.get("fmt_%s" % fmt)
        if path:
            file_format, file_path = fmt, path
            break
    if not file_path:
        raise ToolError("书籍没有支持的文件格式（EPUB/AZW3/PDF/MOBI/TXT）")
    if not os.path.exists(file_path):
        raise ToolError("书籍文件不存在")
    if os.path.getsize(file_path) > 50 * 1024 * 1024:
        raise ToolError("附件过大，邮件附件不能超过 50MB")
    return book, email, file_format, file_path


def send_to_kindle(ctx, args):
    book_id = ctx.require_visible(_book_id_arg(args))
    book, email, file_format, file_path = _send_target(ctx, args, book_id)
    from webserver.services.mail import MailService

    record_book_push(ctx.session, ctx.settings or {}, ctx.user, ctx.cache, book, count_download=1)
    MailService().send_book(ctx.user_id, ctx.site_url, book, email, file_format, file_path)
    return {"status": "queued", "book_id": book_id, "title": book.get("title") or "", "email": email, "format": file_format}


# ---------------------------------------------------------------------------
# 现有插件工具
# ---------------------------------------------------------------------------


def list_book_tools(ctx, _args):
    from webserver.services.plugin_runtime import PluginRuntime, ensure_builtin_installations

    ensure_builtin_installations(ctx.session, ctx.user_id, ctx.settings)
    runtime = PluginRuntime(ctx.session, ctx.settings)
    tools = []
    for provider in runtime.enabled_providers("integrations.tool"):
        manifest = provider.manifest
        tools.append(
            {
                "plugin_key": manifest["id"],
                "name": manifest["name"],
                "input_formats": list(getattr(provider, "input_formats", ()) or ()),
                "output_modes": list(getattr(provider, "output_modes", ()) or ()),
            }
        )
    return {"tools": tools, "total": len(tools)}


# ---------------------------------------------------------------------------
# 敏感操作影响说明
# ---------------------------------------------------------------------------


def _impact_delete(ctx, args):
    book_id = ctx.require_visible(_book_id_arg(args))
    if not ctx.user or not ctx.user.can_edit() or not ctx.user.can_delete() or not ctx.can_manage(book_id):
        raise ToolError("无权操作：需要编辑与删除权限")
    book = _book_rows(ctx, [book_id]).get(book_id) or {}
    # 与 delete_book 的实际删除路径保持一致：私藏书籍与外部索引书永久删除，
    # 其他书籍按书库删除规则进入回收站。
    permanent = False
    if ctx.session is not None:
        try:
            from webserver.services.external_index import is_external_index_book

            item = ctx.session.get(Item, book_id)
            if isinstance(item, Item):
                permanent = item.scope == "private"
            if not permanent:
                permanent = bool(is_external_index_book(ctx.session, book_id))
        except Exception:  # noqa: BLE001 - 无法判定时按永久删除提示，避免误导读者
            permanent = True
    title = book.get("title") or ""
    if permanent:
        return "将永久删除书籍《%s》(ID=%d) 及其所有格式文件和书库记录，删除后无法恢复。" % (title, book_id)
    return "将删除书籍《%s》(ID=%d) 并移入书库回收站，可由管理员恢复。" % (title, book_id)


def _impact_batch(ctx, args):
    book_ids = _batch_ids(args)
    tags_add, tags_remove, shared = _batch_updates(ctx, args)
    for book_id in book_ids:
        ctx.require_manage(book_id)
    rows = _book_rows(ctx, book_ids)
    titles = [str(rows.get(book_id, {}).get("title") or book_id) for book_id in book_ids[:5]]
    parts = []
    if tags_add:
        parts.append("添加标签：%s" % "、".join(tags_add))
    if tags_remove:
        parts.append("移除标签：%s" % "、".join(tags_remove))
    for key, value in shared.items():
        parts.append("将 %s 设为「%s」" % (key, value))
    return "将批量修改 %d 本书（%s%s）的元数据：%s。修改会直接写入书库。" % (
        len(book_ids),
        "、".join(titles),
        " 等" if len(book_ids) > len(titles) else "",
        "；".join(parts),
    )


def _impact_send(ctx, args):
    book_id = ctx.require_visible(_book_id_arg(args))
    book, email, file_format, _path = _send_target(ctx, args, book_id)
    return "将把《%s》(ID=%d) 以 %s 格式发送到邮箱 %s，并计入推送历史与推送统计。" % (
        book.get("title") or "",
        book_id,
        file_format.upper(),
        email,
    )


def _object(properties, required=None):
    schema = {"type": "object", "properties": properties, "additionalProperties": False}
    if required:
        schema["required"] = required
    return schema


def build_default_registry():
    registry = LibraryToolRegistry()
    registry.register(
        ToolSpec(
            name="search_books",
            group=GROUP_SEARCH,
            description="按关键词或作者搜索当前读者可见的书库书籍，返回书籍 ID、标题、作者、标签与可用格式。",
            parameters=_object(
                {
                    "query": {"type": "string", "description": "书名、作者或标签关键词"},
                    "author": {"type": "string", "description": "按作者筛选"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                }
            ),
            handler=search_books,
            mutates=False,
        )
    )
    registry.register(
        ToolSpec(
            name="get_book",
            group=GROUP_SEARCH,
            description="查看一本可见书籍的详细信息（作者、标签、出版社、出版日期、ISBN、简介、可用格式）。",
            parameters=_object({"book_id": {"type": "integer"}}, ["book_id"]),
            handler=get_book,
            mutates=False,
        )
    )
    registry.register(
        ToolSpec(
            name="get_reading_state",
            group=GROUP_READING,
            description="查询当前读者的收藏、书架（想读）、阅读状态；不传 book_id 时列出全部有状态的书籍。",
            parameters=_object({"book_id": {"type": "integer"}}),
            handler=get_reading_state,
            mutates=False,
        )
    )
    registry.register(
        ToolSpec(
            name="set_reading_state",
            group=GROUP_READING,
            description="更新当前读者对某本书的收藏、书架（想读）或阅读状态（0 未读、1 在读、2 已读完）。",
            parameters=_object(
                {
                    "book_id": {"type": "integer"},
                    "favorite": {"type": "boolean"},
                    "wants": {"type": "boolean"},
                    "read_state": {"type": "integer", "enum": [0, 1, 2]},
                },
                ["book_id"],
            ),
            handler=set_reading_state,
        )
    )
    registry.register(
        ToolSpec(
            name="update_book_metadata",
            group=GROUP_METADATA,
            description="修改单本书的元数据（书名、作者、标签、出版社、丛书、简介、语言、ISBN）。需要编辑权限且为书籍所有者或管理员。",
            parameters=_object(
                {
                    "book_id": {"type": "integer"},
                    "title": {"type": "string"},
                    "authors": {"type": "array", "items": {"type": "string"}},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "publisher": {"type": "string"},
                    "series": {"type": "string"},
                    "comments": {"type": "string"},
                    "language": {"type": "string"},
                    "isbn": {"type": "string"},
                },
                ["book_id"],
            ),
            handler=update_book_metadata,
        )
    )
    registry.register(
        ToolSpec(
            name="batch_update_metadata",
            group=GROUP_METADATA,
            description="批量增删多本书的标签或统一设置出版社/丛书。属于批量修改，需读者确认后才会执行。",
            parameters=_object(
                {
                    "book_ids": {"type": "array", "items": {"type": "integer"}, "minItems": 1},
                    "tags_add": {"type": "array", "items": {"type": "string"}},
                    "tags_remove": {"type": "array", "items": {"type": "string"}},
                    "publisher": {"type": "string"},
                    "series": {"type": "string"},
                },
                ["book_ids"],
            ),
            handler=batch_update_metadata,
            requires_confirmation=True,
            bulk=True,
            impact=_impact_batch,
        )
    )
    registry.register(
        ToolSpec(
            name="delete_book",
            group=GROUP_METADATA,
            description="删除一本书（公共书移入回收站，私藏书与外部索引书永久删除）。属于破坏性操作，需读者确认影响后才会执行。",
            parameters=_object({"book_id": {"type": "integer"}}, ["book_id"]),
            handler=delete_book,
            requires_confirmation=True,
            destructive=True,
            impact=_impact_delete,
        )
    )
    registry.register(
        ToolSpec(
            name="send_to_kindle",
            group=GROUP_PUSH,
            description="将一本书发送到读者绑定的 Kindle 邮箱或指定邮箱。发送前需读者确认。queued 仅代表加入邮件队列，不能报告已送达。",
            parameters=_object(
                {
                    "book_id": {"type": "integer"},
                    "email": {"type": "string", "description": "可选，默认使用读者绑定的 Kindle 邮箱"},
                },
                ["book_id"],
            ),
            handler=send_to_kindle,
            requires_confirmation=True,
            impact=_impact_send,
        )
    )
    registry.register(
        ToolSpec(
            name="list_book_tools",
            group=GROUP_TOOLS,
            description="列出当前已启用的书库文本工具插件（如格式清理、简繁转换、EPUB 美化）及其输入格式。",
            parameters=_object({}),
            handler=list_book_tools,
            mutates=False,
        )
    )
    return registry


REGISTRY = build_default_registry()


def default_registry():
    return REGISTRY


def parse_tool_arguments(raw):
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        raise ToolError("工具参数不是有效的 JSON")
    if not isinstance(value, dict):
        raise ToolError("工具参数必须是对象")
    return value


def redact_text(text, secrets=()):
    value = str(text or "")
    for secret in secrets:
        if secret:
            value = value.replace(str(secret), "***")
    value = re.sub(r"(Bearer\s+)[A-Za-z0-9._\-]+", r"\1***", value)
    return value
