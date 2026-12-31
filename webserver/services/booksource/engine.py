#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""BookSourceEngine：基于一份书源，提供搜索 / 发现 / 详情 / 目录 / 正文能力。"""

import json
import logging
from collections import deque
from dataclasses import dataclass, field
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from webserver.plugins.runtime.safe_http import SafeHttpClient

from . import cleaner
from .analyze_rule import AnalyzeRule
from .analyze_url import AnalyzeUrl
from .book_source import BookSource
from .exceptions import JsRuleUnsupported
from .http_client import build_session
from .url_policy import validate_source_url


FINISHED_KEYWORDS = ("完本", "完结", "全本", "已完结", "番外", "尾声", "终章", "大结局")
SERIAL_KEYWORDS = ("连载", "連載", "更新中", "连载中")

DEFAULT_MAX_TOC_PAGES = 1000
DEFAULT_MAX_CONTENT_PAGES = 20


@dataclass
class BookSummary:
    name: str = ""
    author: str = ""
    kind: str = ""
    word_count: str = ""
    last_chapter: str = ""
    intro: str = ""
    cover_url: str = ""
    book_url: str = ""

    def to_dict(self):
        return dict(self.__dict__)


@dataclass
class BookDetail:
    name: str = ""
    author: str = ""
    kind: str = ""
    last_chapter: str = ""
    intro: str = ""
    cover_url: str = ""
    word_count: str = ""
    book_url: str = ""
    toc_url: str = ""

    def to_dict(self):
        return dict(self.__dict__)


@dataclass
class Chapter:
    name: str = ""
    url: str = ""
    is_vip: bool = False
    update_time: str = ""

    def to_dict(self):
        return dict(self.__dict__)


@dataclass
class ChapterContent:
    title: str = ""
    content: str = ""
    extra: dict = field(default_factory=dict)

    def to_dict(self):
        return {"title": self.title, "content": self.content}


def _dedupe_chapters(chapters):
    """章节去重，重复项保留靠后出现的一项。

    对应 Legado 的"反转 + LinkedHashSet + 再反转"语义：目录页顶部常有
    "最新章节"块，与正文列表重复，应保留正文列表中的那份以维持顺序。
    """
    last_index = {}
    for i, ch in enumerate(chapters):
        last_index[(ch.name, ch.url)] = i
    keep = set(last_index.values())
    return [ch for i, ch in enumerate(chapters) if i in keep]


def make_doc(text, rule_hint=""):
    """根据规则提示把响应文本解析为 JSON 对象或 BeautifulSoup。"""
    hint = (rule_hint or "").strip()
    if hint.startswith("$") or hint.startswith("@json:"):
        try:
            return json.loads(text)
        except ValueError:
            pass
    stripped = text.lstrip()
    if stripped[:1] in ("{", "["):
        try:
            return json.loads(text)
        except ValueError:
            pass
    return BeautifulSoup(text or "", "html.parser")


class BookSourceEngine:
    def __init__(self, source, session=None, config=None):
        if isinstance(source, BookSource):
            self.source = source
        else:
            self.source = BookSource(source)
        self.session = session if session is not None else self._protected_session()
        self.config = config or {}
        self.timeout = self.config.get("BOOKSOURCE_HTTP_TIMEOUT", 20)
        self.max_toc_pages = self.config.get("BOOKSOURCE_MAX_TOC_PAGES", DEFAULT_MAX_TOC_PAGES)
        self.max_content_pages = self.config.get("BOOKSOURCE_MAX_CONTENT_PAGES", DEFAULT_MAX_CONTENT_PAGES)
        self.ad_patterns = self.config.get("BOOKSOURCE_AD_PATTERNS", [])
        self.clean_enabled = self.config.get("BOOKSOURCE_CLEAN_ENABLED", True)

    def _protected_session(self):
        """默认抓取会话同样走 SSRF 防护客户端：DNS、内网地址与每次重定向都校验。"""
        return SafeHttpClient(session=build_session(self.source), plugin_key="")

    @property
    def base_url(self):
        return self.source.book_source_url

    def _client_url(self, url):
        """校验客户端提交的 URL 与书源同源，避免认证后把服务端当内网代理。"""
        return validate_source_url(url, self.base_url)

    def _resolve(self, url, base=None):
        if not url:
            return ""
        if url.lower().startswith(("http://", "https://")):
            return url
        return urljoin(base or self.base_url, url)

    def _safe(self, rule_ctx, rule):
        """安全求值字段：JS 规则跳过返回空串。"""
        try:
            return rule_ctx.get_string(rule)
        except JsRuleUnsupported:
            logging.info("booksource[%s]: skip js rule: %s", self.source.book_source_name, rule)
            return ""

    def _safe_list(self, rule_ctx, rule):
        """安全求值多值字段（如 nextTocUrl），JS 规则跳过返回空列表。"""
        try:
            return rule_ctx.get_string_list(rule)
        except JsRuleUnsupported:
            logging.info("booksource[%s]: skip js rule: %s", self.source.book_source_name, rule)
            return []

    def _make_context(self, text, page_url, rule, hint_rule=""):
        doc = make_doc(text, hint_rule)
        ctx = AnalyzeRule(doc, base_url=page_url)
        init_rule = rule.get("init")
        if not init_rule:
            return ctx

        try:
            elements = ctx.get_elements(init_rule)
        except JsRuleUnsupported:
            logging.info("booksource[%s]: init rule uses js", self.source.book_source_name)
            return ctx
        if elements:
            return ctx.child(elements[0])
        return ctx

    # ------------------------------------------------------------------
    def search(self, key, page=1):
        variables = {"key": key, "page": page}
        au = AnalyzeUrl(
            self.source.search_url,
            base_url=self.base_url,
            variables=variables,
            source=self.source,
            session=self.session,
            timeout=self.timeout,
        )
        resp = au.fetch()
        return self._parse_book_list(resp.text, resp.url, self.source.rule_search)

    def explore(self, url, page=1):
        variables = {"page": page}
        au = AnalyzeUrl(
            self._client_url(url),
            base_url=self.base_url,
            variables=variables,
            source=self.source,
            session=self.session,
            timeout=self.timeout,
        )
        validate_source_url(au.url, self.base_url)
        resp = au.fetch()
        rule = self.source.rule_search
        rule_explore = self.source.raw.get("ruleExplore")
        from .book_source import RuleGroup

        if rule_explore:
            rule = RuleGroup(rule_explore)
        return self._parse_book_list(resp.text, resp.url, rule)

    def _parse_book_list(self, text, page_url, rule):
        book_list_rule = rule.get("bookList")
        ctx = self._make_context(text, page_url, rule, book_list_rule)
        results = []
        try:
            elements = ctx.get_elements(book_list_rule) if book_list_rule else []
        except JsRuleUnsupported:
            logging.info("booksource[%s]: bookList rule uses js", self.source.book_source_name)
            return results
        for node in elements:
            c = ctx.child(node)
            book = BookSummary(
                name=self._safe(c, rule.get("name")),
                author=self._safe(c, rule.get("author")),
                kind=self._safe(c, rule.get("kind")),
                word_count=self._safe(c, rule.get("wordCount")),
                last_chapter=self._safe(c, rule.get("lastChapter")),
                intro=self._safe(c, rule.get("intro")),
                cover_url=self._resolve(self._safe(c, rule.get("coverUrl")), page_url),
                book_url=self._resolve(self._safe(c, rule.get("bookUrl")), page_url),
            )
            if book.name or book.book_url:
                results.append(book)
        return results

    # ------------------------------------------------------------------
    def book_info(self, book_url):
        url = self._client_url(book_url)
        au = AnalyzeUrl(url, base_url=self.base_url, source=self.source, session=self.session, timeout=self.timeout)
        validate_source_url(au.url, self.base_url)
        resp = au.fetch()
        rule = self.source.rule_book_info
        name_rule = rule.get("name")
        ctx = self._make_context(resp.text, resp.url, rule, name_rule)
        detail = BookDetail(
            name=self._safe(ctx, rule.get("name")),
            author=self._safe(ctx, rule.get("author")),
            kind=self._safe(ctx, rule.get("kind")),
            last_chapter=self._safe(ctx, rule.get("lastChapter")),
            intro=self._safe(ctx, rule.get("intro")),
            cover_url=self._resolve(self._safe(ctx, rule.get("coverUrl")), resp.url),
            word_count=self._safe(ctx, rule.get("wordCount")),
            book_url=url,
        )
        toc_url = self._safe(ctx, rule.get("tocUrl"))
        detail.toc_url = self._resolve(toc_url, resp.url) if toc_url else url
        return detail

    # ------------------------------------------------------------------
    def toc(self, toc_url):
        rule = self.source.rule_toc
        chapter_list_rule = (rule.get("chapterList") or "").strip()
        # Legado：`-` 前缀表示站点目录是倒序的，解析后需翻正；`+` 为占位前缀
        reverse = chapter_list_rule.startswith("-")
        if chapter_list_rule[:1] in ("-", "+"):
            chapter_list_rule = chapter_list_rule[1:]
        next_rule = rule.get("nextTocUrl")
        chapters = []
        seen = set()
        # nextTocUrl 两种语义：单 URL 是"下一页"逐页跟进；多 URL 是一次给出的全部分页列表。
        # 统一用队列处理：每页解析出的 URL 全部入队，seen 防环。
        queue = deque([self._client_url(toc_url)])
        pages = 0
        while queue and pages < self.max_toc_pages:
            url = queue.popleft()
            if not url or url in seen:
                continue
            seen.add(url)
            pages += 1
            au = AnalyzeUrl(url, base_url=self.base_url, source=self.source, session=self.session, timeout=self.timeout)
            resp = au.fetch()
            ctx = self._make_context(resp.text, resp.url, rule, chapter_list_rule)
            try:
                elements = ctx.get_elements(chapter_list_rule) if chapter_list_rule else []
            except JsRuleUnsupported:
                logging.info("booksource[%s]: chapterList rule uses js", self.source.book_source_name)
                break
            for node in elements:
                c = ctx.child(node)
                ch = Chapter(
                    name=self._safe(c, rule.get("chapterName")),
                    url=self._resolve(self._safe(c, rule.get("chapterUrl")), resp.url),
                    is_vip=bool(self._safe(c, rule.get("isVip"))),
                    update_time=self._safe(c, rule.get("updateTime")),
                )
                if ch.name or ch.url:
                    chapters.append(ch)
            # 翻页
            if next_rule:
                for next_url in self._safe_list(ctx, next_rule):
                    resolved = self._resolve(next_url, resp.url)
                    if resolved and resolved not in seen:
                        queue.append(resolved)
        if reverse:
            chapters.reverse()
        return _dedupe_chapters(chapters)

    # ------------------------------------------------------------------
    def content(self, chapter_url, clean=True):
        rule = self.source.rule_content
        content_rule = rule.get("content")
        next_rule = rule.get("nextContentUrl")
        replace_regex = rule.get("replaceRegex")
        parts = []
        seen = set()
        # 与目录翻页一致：nextContentUrl 单 URL 逐页跟进，多 URL 视为全部分页列表
        queue = deque([self._client_url(chapter_url)])
        pages = 0
        while queue and pages < self.max_content_pages:
            url = queue.popleft()
            if not url or url in seen:
                continue
            seen.add(url)
            pages += 1
            au = AnalyzeUrl(url, base_url=self.base_url, source=self.source, session=self.session, timeout=self.timeout)
            resp = au.fetch()
            ctx = self._make_context(resp.text, resp.url, rule, content_rule)
            try:
                parts.append(ctx.get_string(content_rule))
            except JsRuleUnsupported:
                logging.info("booksource[%s]: content rule uses js", self.source.book_source_name)
                break
            if next_rule:
                for next_url in self._safe_list(ctx, next_rule):
                    resolved = self._resolve(next_url, resp.url)
                    if resolved and resolved not in seen:
                        queue.append(resolved)
        text = "\n".join(p for p in parts if p)
        if clean:
            text = cleaner.clean(
                text,
                source_replace_regex=replace_regex,
                blacklist=self.ad_patterns,
                enabled=self.clean_enabled,
            )
        else:
            text = cleaner.normalize_whitespace(text)
        return text

    # ------------------------------------------------------------------
    def detect_serialization(self, detail, chapters=None):
        """根据书源元数据 + 目录判断连载状态：serial / finished / unknown。"""
        haystack = " ".join(str(x) for x in [getattr(detail, "kind", ""), getattr(detail, "last_chapter", "")] if x)
        if chapters:
            last = chapters[-1].name if hasattr(chapters[-1], "name") else ""
            haystack += " " + (last or "")
        for kw in FINISHED_KEYWORDS:
            if kw in haystack:
                return "finished"
        for kw in SERIAL_KEYWORDS:
            if kw in haystack:
                return "serial"
        return "unknown"
