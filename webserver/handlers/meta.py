#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
import logging
from functools import cmp_to_key
from urllib.parse import quote

import tornado.escape

from webserver import utils
from webserver.handlers.base import ListHandler, auth, js
from webserver.i18n import _
from webserver.services.aliases import (
    AliasConflictError,
    AliasService,
    calibre_author_merge_plan,
    clean_alias_name,
    normalize_alias,
)
from webserver.services.external_index import rename_items_preserving_external_paths
from webserver.services.metadata_search import simplified_search_key
from webserver.services.series_index import (
    SERIES_SORT_MODES,
    series_index_warnings,
    sort_series_books,
)


def get_author_book_ids(handler, names):
    ids = set()
    for author_name in names:
        author_id = handler.cache.get_item_id("authors", author_name)
        if author_id:
            ids.update(handler.db.get_books_for_category("authors", author_id))
    return ids


def get_visible_author_book_count(handler, names):
    book_ids = get_author_book_ids(handler, names)
    return len(book_ids - handler._get_private_book_ids())


class AuthorBooksUpdate(ListHandler):
    def post(self, name):
        category = "authors"
        author_id = self.cache.get_item_id(category, name)
        ids = self.db.get_books_for_category(category, author_id)
        for book_id in list(ids)[:40]:
            self.do_book_update(book_id)
        self.redirect("/author/" + quote(name, safe=""), status=302)


class PubBooksUpdate(ListHandler):
    def post(self, name):
        category = "publisher"
        publisher_id = self.cache.get_item_id(category, name)
        if publisher_id:
            ids = self.db.get_books_for_category(category, publisher_id)
        else:
            ids = self.cache.search_for_books("")
            books = self.db.get_data_as_dict(ids=ids)
            ids = [b["id"] for b in books if not b["publisher"]]
        for book_id in list(ids)[:40]:
            self.do_book_update(book_id)
        self.redirect("/publisher/" + quote(name, safe=""), status=302)


class MetaList(ListHandler):
    @js
    def get(self, meta):
        page_arg = self.get_argument("page", None)
        size_arg = self.get_argument("page_size", None)
        try:
            page = int(page_arg) if page_arg is not None else 1
            page_size = int(size_arg) if size_arg is not None else 100
            if page < 1 or not 1 <= page_size <= 1000:
                raise ValueError
        except (TypeError, ValueError):
            return {"err": "params.pagination.invalid", "msg": _("分页参数无效")}
        query = self.get_argument("q", "").strip()
        titles = {
            "tag": _("全部标签"),
            "author": _("全部作者"),
            "series": _("丛书列表"),
            "rating": _("全部评分"),
            "publisher": _("全部出版社"),
            "format": _("全部格式"),
        }
        title = titles.get(meta, _("未知")) % vars()
        if meta == "format":
            # 直接聚合 data 表：data 每行 = 一本书的一个格式。
            # 原实现遍历全库、逐本调用 new_api.formats()，20 万册规模下单次请求可达数分钟，
            # 并因 Tornado 单线程阻塞整个站点。
            from collections import defaultdict

            format_count = defaultdict(int)
            with self._db_lock:
                rows = self.cache.backend.conn.get("SELECT format, count(*) FROM data GROUP BY format")
            for fmt, count in rows:
                format_count[fmt] = count
            items = [{"id": fmt, "name": fmt, "count": count} for fmt, count in format_count.items()]
        else:
            items = self.get_category_with_count(meta)
            if meta == "author":
                alias_service = AliasService(self.session)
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
                        item["count"] = len(get_author_book_ids(self, item["members"]))
                    item.pop("members")
                items = list(grouped.values())
        unfiltered_total = len(items)
        if query:
            # Match on normalized text while keeping the stored names for display.
            search_key = str.casefold
            if meta in {"author", "publisher", "series", "tag"} and self.use_simplified_keywords(query):
                search_key = simplified_search_key
            query = search_key(query)
            items = [item for item in items if query in search_key(str(item["name"]))]
        # Include a deterministic tie-breaker so equal counts cannot move between
        # pages when Calibre returns its categories in a different order.
        items.sort(
            key=lambda item: (
                -float(item["name"]) if meta == "rating" else -item["count"],
                str(item["name"]).casefold(),
                str(item["name"]),
                str(item["id"]),
            )
        )
        total = len(items)
        paginated = total >= 1000 or page_arg is not None or size_arg is not None
        if paginated:
            pages = max(1, (total + page_size - 1) // page_size)
            start = (page - 1) * page_size
            items = items[start : start + page_size]
        else:
            pages = 1
        # show=all refers to the complete category set, never an unbounded page.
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


class MetaBooks(ListHandler):
    @js
    def get(self, meta, name):
        titles = {
            "tag": _('含有"%(name)s"标签的书籍'),
            "author": _('"%(name)s"编著的书籍'),
            "series": _('"%(name)s"丛书包含的书籍'),
            "rating": _("评分为%(name)s星的书籍"),
            "publisher": _('"%(name)s"出版的书籍'),
            "format": _('格式为"%(name)s"的书籍'),
        }
        title = titles.get(meta, _("未知")) % vars()  # noqa: F841

        if meta == "format":
            # 同样改为一次查询（原实现逐本 formats()，大库下极慢）。
            with self._db_lock:
                matching_ids = [v[0] for v in self.cache.backend.conn.get("SELECT book FROM data WHERE format = ?", (name,))]
            books = self.db.get_data_as_dict(ids=matching_ids)
        else:
            category = meta + "s" if meta in ["tag", "author"] else meta
            if meta == "author":
                alias_service = AliasService(self.session)
                author_group = alias_service.get_author_group(name)
                name = author_group["canonical"]
                title = titles[meta] % vars()
                ids = get_author_book_ids(self, author_group["names"])
                books = self.db.get_data_as_dict(ids=ids)
            elif meta in ["rating"]:
                # rating 字段需要使用 rating 值查找对应的 item_id
                rating_value = int(name)
                # 使用 get_item_name_map 获取 rating 映射，如果方法不存在则使用替代方案
                try:
                    rating_map = self.cache.get_item_name_map("rating")
                    # rating_map 的 key 可能是整数或字符串，尝试两种可能
                    item_id = rating_map.get(rating_value) or rating_map.get(str(rating_value))
                except AttributeError:
                    # 如果 get_item_name_map 不存在，使用 get_item_id 替代
                    item_id = self.cache.get_item_id("rating", str(rating_value))

                if item_id:
                    ids = self.db.get_books_for_category("rating", item_id)
                    books = self.db.get_data_as_dict(ids=ids)
                else:
                    books = []
            else:
                books = self.get_item_books(category, name)

        if meta == "series":
            sort_mode = self.get_argument("sort", "series_index")
            if sort_mode not in SERIES_SORT_MODES:
                sort_mode = "series_index"
            books = sort_series_books(books, sort_mode)
            private_book_ids = self._get_private_book_ids()
            visible_books = [book for book in books if book["id"] not in private_book_ids]
        else:
            sort_mode = None
            books.sort(key=cmp_to_key(utils.compare_books_by_rating_or_id), reverse=True)
        response = self.render_book_list(books, title=title)
        if meta == "series":
            response["sort"] = sort_mode
            response["series_index_warnings"] = series_index_warnings(visible_books)
        if meta == "author":
            response["canonical_author"] = author_group["canonical"]
            response["author_aliases"] = author_group["aliases"]
        return response


class AuthorAliases(ListHandler):
    @js
    def get(self, name):
        alias_service = AliasService(self.session)
        group = alias_service.get_author_group(name)
        group["book_count"] = get_visible_author_book_count(self, group["names"])
        group["can_edit"] = bool(self.current_user and self.current_user.can_edit() and self.is_admin())
        return {"err": "ok", "author": group}

    @js
    @auth
    def post(self, name):
        if not self.current_user.can_edit() or not self.is_admin():
            return {"err": "permission", "msg": _("无权操作")}

        try:
            data = tornado.escape.json_decode(self.request.body)
            canonical = clean_alias_name(data.get("canonical") or name)
            aliases = data.get("aliases", [])
            merge = data.get("merge") is True
        except (AttributeError, TypeError, ValueError):
            return {"err": "params.aliases.invalid", "msg": _("别名参数无效")}

        alias_service = AliasService(self.session)
        source_names = alias_service.author_names(name)
        try:
            group = alias_service.replace_author_group(name, canonical, aliases, absorb_conflicts=merge)
        except AliasConflictError as error:
            return {"err": "author.alias.conflict", "msg": str(error)}
        except ValueError:
            return {"err": "params.aliases.invalid", "msg": _("别名参数无效")}

        merge_result = {"updated": 0, "failed": []}
        if merge:
            member_names = source_names + group["names"]
            rename_map, affected_books = calibre_author_merge_plan(self.cache, member_names, group["canonical"])
            if rename_map:
                try:
                    renamed_books, _id_map = rename_items_preserving_external_paths(
                        self.db,
                        self.session,
                        "authors",
                        rename_map,
                        affected_books,
                    )
                    merge_result["updated"] = len(renamed_books)
                except Exception:
                    logging.exception("Failed to merge Calibre authors %s", sorted(rename_map))
                    merge_result["failed"] = sorted(affected_books)
        group["book_count"] = get_visible_author_book_count(self, group["names"])
        return {
            "err": "ok",
            "author": group,
            "merge": merge_result,
            "msg": _("作者别名更新成功"),
        }


def routes():
    return [
        (r"/api/author/(.*)/alias", AuthorAliases),
        (r"/api/(author|publisher|tag|rating|series|format)", MetaList),
        (r"/api/(author|publisher|tag|rating|series|format)/(.*)", MetaBooks),
        (r"/api/author/(.*)/update", AuthorBooksUpdate),
        (r"/api/publisher/(.*)/update", PubBooksUpdate),
    ]
