#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
# @author: PoxenStudio, 2026-06

import json
import logging
import re
from types import SimpleNamespace

from webserver.i18n import _

from . import api
from webserver.plugins.meta.base import MetaSourceMixin, meta_manifest

from .api import KEY


# 自动补全与搜索页都需要多条候选才能按书名/作者筛选。豆瓣的每条候选都要再抓一次
# 详情页，因此上限比 NeoDB 低，避免把自动补全的请求量放大到触发反爬。
SEARCH_MAX_COUNT = 3


class DoubanV2MetaPlugin:
    """豆瓣(V2)信息源插件 —— 仅使用 subject_search 接口，不发二次详情请求。"""

    PROVIDER_KEY = KEY

    def search(self, title=None, isbn=None, publisher=None):
        query = isbn or title
        if not query:
            return []
        items, search_url = api.search(query, max_count=SEARCH_MAX_COUNT)
        results = []
        for item in items:
            try:
                mi = api.build_metadata(item, search_url, isbn=isbn, copy_image=False)
                results.append(mi)
            except Exception as e:
                logging.warning("豆瓣V2构建元数据失败: %s", e)
        return results

    def search_best(self, mi):
        query = mi.isbn or mi.title
        if not query:
            return None
        items, search_url = api.search(query)
        if not items:
            return None
        # 优先取标题完全匹配的，否则取首个结果
        best = next((i for i in items if i.get("title") == mi.title), items[0])
        try:
            return api.build_metadata(best, search_url, isbn=getattr(mi, "isbn", None), copy_image=True)
        except Exception:
            logging.error(_("豆瓣V2查询 %s 失败"), query)
            return None

    def get_metadata_by_provider(self, provider_value, mi=None):
        # 用与搜索时相同的 query（优先 isbn）重新搜索，找到 provider_value 匹配的条目后构建完整元数据。
        # 若仅按标题重搜，初次用 ISBN 搜到的条目可能不在结果中，导致选择静默失效。
        query = (mi.isbn or mi.title) if mi else None
        if not query:
            return mi
        items, search_url = api.search(query, max_count=10)
        for item in items:
            if str(item.get("id")) == str(provider_value):
                try:
                    return api.build_metadata(
                        item,
                        search_url,
                        isbn=getattr(mi, "isbn", None),
                        copy_image=True,
                    )
                except Exception:
                    logging.error("豆瓣V2获取详情失败，provider_value=%s", provider_value)
                    break
        # 兜底：对已有 cover_url 直接下载封面
        cover_url = getattr(mi, "cover_url", None)
        if mi and cover_url:
            cover_data = api.get_cover(cover_url)
            if cover_data:
                mi.cover_data = cover_data
        return mi

    def get_cover(self, cover_url):
        return api.get_cover(cover_url)

    def search_physical_by_isbn(self, isbn):
        """按 ISBN 精确查询实体书信息（用于 BookSearch.find_physical_book_by_isbn 兜底链）"""
        if not isbn:
            return None
        items, search_url = api.search(isbn, max_count=1)
        if not items:
            return None
        try:
            return api.build_metadata(items[0], search_url, isbn=isbn, copy_image=True)
        except Exception:
            logging.error("豆瓣V2 ISBN查询 %s 失败", isbn)
            return None


class DoubanV2Provider(MetaSourceMixin, DoubanV2MetaPlugin):
    legacy_sources = ("douban", "douban_v2")
    proxy_image_hosts = ("doubanio.com",)
    REFERENCE_PREFIX = "douban_v2:v1:"
    manifest = meta_manifest(
        "talebook.meta.douban-v2",
        "豆瓣",
        "解析豆瓣读书搜索页，提取书名、作者、出版信息、评分与简介。",
        "mdi-book-search",
        "https://book.douban.com/",
        brand_icon="/images/plugin-icons/douban.ico",
    )

    def _search(self, query, context):
        results = self.search(title=query.title, isbn=query.isbn, publisher=query.publisher) or []
        for mi in results:
            # 通用插件详情只收到 external_id，没有原书 mi：把初次搜索实际使用的查询词
            # （query.isbn / query.title，而不是候选条目补出的 ISBN／标题）和豆瓣条目 id
            # 分开编码进 provider_value，供 _fetch 用同一查询词重搜。
            mi.provider_value = self.REFERENCE_PREFIX + json.dumps(
                {"id": mi.provider_value, "isbn": query.isbn or None, "title": query.title or None},
                ensure_ascii=False,
                separators=(",", ":"),
            )
        return results

    def _fetch(self, external_id, context):
        if not isinstance(external_id, str) or len(external_id) > 4096:
            return None
        if not external_id.startswith(self.REFERENCE_PREFIX):
            return None
        try:
            reference = json.loads(external_id[len(self.REFERENCE_PREFIX) :])
        except (ValueError, RecursionError):
            return None
        if not isinstance(reference, dict):
            return None
        item_id, isbn, title = (reference.get(key) for key in ("id", "isbn", "title"))
        if not isinstance(item_id, str) or not re.fullmatch(r"[0-9]{1,20}", item_id):
            return None
        if title is not None and (not isinstance(title, str) or len(title) > 512):
            return None
        if isbn is not None and (not isinstance(isbn, str) or len(isbn) > 64):
            return None
        if not (isbn or "").strip() and not (title or "").strip():
            return None
        # get_metadata_by_provider 只读 isbn/title/cover_url，不需要真正的 calibre Metadata。
        mi = SimpleNamespace(title=title, isbn=isbn, cover_url=None)
        result = self.get_metadata_by_provider(item_id, mi)
        # 重搜没找到所选条目或构建元数据失败时，旧 helper 会退回传入的 mi；这里的 mi
        # 只是查询占位对象，不能当成元数据返回，交给调用方走 metadata.not_found。
        if result is mi:
            return None
        return result

    def get_cover(self, cover_url, context=None):
        return DoubanV2MetaPlugin.get_cover(self, cover_url)


PROVIDER = DoubanV2Provider()
