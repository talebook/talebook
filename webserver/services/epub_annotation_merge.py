# -*- coding: utf-8 -*-
"""把读者批注与管理员短留言合并进 EPUB 派生文件。

本模块只做两件事：

1. 纯文件处理：读取原 EPUB（只读，绝不改写），剥离上一次写入的旧标记，
   在正文中包住可定位的高亮/想法并附脚注，把书评与漂流留言写入独立附页，
   最后打包成一个全新的派生 EPUB。处理结果同时写入
   ``META-INF/talebook-annotations.json`` 侧车，供追加模式去重与回滚审计。
2. 书库编排：从 ``Annotation`` / ``BookBottle`` 读取候选、按可见性过滤，
   通过 ``import_as_new_book`` 把派生文件入库为新书；原书文件始终不会被覆盖。

所有输出字段与文案均为中文；错误通过 :class:`MergeError` 返回稳定的错误码。
"""

import datetime
import hashlib
import html
import json
import logging
import os
import posixpath
import re
import shutil
import tempfile
import threading
import zipfile
from typing import Any, Callable, Optional

from webserver import loader
from webserver.plugins.tool.epub import (
    decode_entry,
    encode_entry,
    normalize_zip_path,
    opf_path_from_container,
    read_zip_entries,
    write_epub_zip,
)


logger = logging.getLogger(__name__)

SIDECAR_PATH = "META-INF/talebook-annotations.json"
GENERATED_PAGE_ID = "talebook-annotations-page"
GENERATED_PAGE_NAME = "talebook-annotations.xhtml"
GENERATED_STYLE_ATTR = 'data-talebook-generated="style"'
SIDECAR_SCHEMA = "talebook.epub-annotations.v1"

ALLOWED_ANNOTATION_TYPES = ("highlight", "note", "chapter_comment", "book_comment")
TEXT_MEDIA_TYPES = ("application/xhtml+xml", "text/html")
SCOPE_VALUES = ("self", "all", "users")
MODE_VALUES = ("overwrite", "append")
ANNOTATIONS_MODE_VALUES = ("overwrite", "append", "keep")
BOTTLES_MODE_VALUES = ("overwrite", "append", "keep")

DEFAULT_MAX_ANNOTATIONS = 2000
DEFAULT_UNLOCATED_THRESHOLD = 10
DEFAULT_BOTTLE_MESSAGE_MAX_LENGTH = 500
DEFAULT_BOTTLE_MAX_PER_WRITE = 100

TITLE_SUFFIX_BY_KIND = {
    "annotations": "（批注版）",
    "bottles": "（留言版）",
    "mixed": "（批注与留言版）",
}

STYLE_TEXT = """
.tb-annotation-highlight{background-color:rgba(255,214,10,.55);border-bottom:2px solid #c99700;border-radius:2px;padding:0 .08em}
.tb-annotation-highlight.tb-annotation-color-green{background-color:rgba(126,211,33,.45);border-bottom-color:#3c8d0a}
.tb-annotation-highlight.tb-annotation-color-blue{background-color:rgba(76,175,80,.15);border-bottom-color:#1976d2}
.tb-annotation-highlight.tb-annotation-color-red{background-color:rgba(244,67,54,.28);border-bottom-color:#c62828}
.tb-annotation-ref{font-size:.72em;vertical-align:super;margin-left:.15em}
.tb-annotation-ref a{text-decoration:none}
.tb-annotation-notes{margin-top:2em;padding-top:1em;border-top:1px solid #d0d0d0;font-size:.92em;line-height:1.65}
.tb-annotation-notes-title{font-size:1.05em;margin:0 0 .6em}
.tb-annotation-notes-list{padding-left:1.4em;margin:0}
.tb-annotation-note{margin:.45em 0}
.tb-annotation-quote{font-weight:600}
.tb-annotation-meta{color:#666;font-size:.88em}
.tb-annotation-backref{margin-left:.35em;text-decoration:none}
.tb-generated-page{padding:.5em 0}
.tb-generated-title{font-size:1.25em;margin:1.2em 0 .6em}
.tb-bottle-notes{padding-left:1.4em;margin:0}
.tb-bottle-note{margin:.65em 0;padding:.55em .75em;border-left:3px solid #d98a2b;background-color:#fff8ee}
.tb-bottle-message{margin:0 0 .3em}
.tb-bottle-meta{margin:0;color:#666;font-size:.88em}
""".strip()

_RE_HEAD_END = re.compile(r"</head\s*>", re.IGNORECASE)
_RE_BODY_END = re.compile(r"</body\s*>", re.IGNORECASE)
_RE_BODY_START = re.compile(r"<body\b[^>]*>", re.IGNORECASE)
_RE_TAG = re.compile(r"<[^>]+>")
_RE_GENERATED_STYLE = re.compile(
    r'<style\b[^>]*data-talebook-generated=["\']style["\'][^>]*>.*?</style\s*>',
    re.IGNORECASE | re.DOTALL,
)
_RE_GENERATED_SECTION = re.compile(
    r'<section\b[^>]*data-talebook-generated=["\']annotation["\'][^>]*>.*?</section\s*>',
    re.IGNORECASE | re.DOTALL,
)
_RE_GENERATED_SPAN = re.compile(
    r'<span\b[^>]*class=["\'][^"\']*\btb-annotation-highlight\b[^"\']*["\'][^>]*>(.*?)</span\s*>',
    re.IGNORECASE | re.DOTALL,
)
_RE_GENERATED_SUP = re.compile(
    r'<sup\b[^>]*class=["\'][^"\']*\btb-annotation-ref\b[^"\']*["\'][^>]*>.*?</sup\s*>',
    re.IGNORECASE | re.DOTALL,
)
_RE_ATTR = re.compile(r'([\w:-]+)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')')
_RE_ENTITY = re.compile(r"&(?:#\d+|#x[0-9a-fA-F]+|[A-Za-z][A-Za-z0-9]+);")
_RE_XML_ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class MergeError(Exception):
    """带稳定错误码的合并错误。"""

    def __init__(self, code: str, message: str, status: int = 422, **extra: Any):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.extra = extra

    def to_dict(self) -> dict:
        return {"err": self.code, "msg": self.message, **self.extra}


class UnlocatedThresholdError(MergeError):
    def __init__(self, report: dict, threshold: int):
        count = int(report.get("unlocatedCount") or 0)
        super().__init__(
            "annotation.merge.unlocated_threshold",
            "有 %d 条批注未能在正文中定位，超过阈值 %d 条；请确认后再生成" % (count, threshold),
            409,
            report=report,
            unlocatedThreshold=threshold,
            requiresConfirmation=True,
        )


class MergeCancelled(MergeError):
    def __init__(self):
        super().__init__("annotation.merge.cancelled", "任务已取消", 409)


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off", ""):
        return False
    return default


def config_int(key: str, default: int) -> int:
    try:
        value = loader.get_settings().get(key, default)
        return int(value)
    except (TypeError, ValueError):
        return default


def is_epub_merge_enabled() -> bool:
    settings = loader.get_settings()
    return _as_bool(settings.get("ANNOTATION_MERGE_ENABLED"), True)


def unlocated_threshold() -> int:
    return max(0, config_int("ANNOTATION_MERGE_UNLOCATED_THRESHOLD", DEFAULT_UNLOCATED_THRESHOLD))


def max_annotations_limit() -> int:
    return max(1, config_int("ANNOTATION_MERGE_MAX_ANNOTATIONS", DEFAULT_MAX_ANNOTATIONS))


def bottle_message_limit() -> int:
    return max(1, config_int("BOTTLE_MESSAGE_MAX_LENGTH", DEFAULT_BOTTLE_MESSAGE_MAX_LENGTH))


def bottle_batch_limit() -> int:
    return max(1, config_int("BOTTLE_MAX_PER_WRITE", DEFAULT_BOTTLE_MAX_PER_WRITE))


def utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def clean_text(value: Any, max_length: Optional[int] = None) -> str:
    """去掉控制字符并裁剪长度，供留言/昵称/地址等用户输入使用。"""
    text = _RE_XML_ILLEGAL.sub("", str(value if value is not None else ""))
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if max_length is not None:
        text = text[:max_length]
    return text


def escape_xml(value: Any) -> str:
    """转义为可安全嵌入 XHTML 文本与属性的字符串。"""
    return html.escape(clean_text(value), quote=True)


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_stamp(path: str) -> dict:
    try:
        stat = os.stat(path)
    except OSError:
        return {}
    return {"size": int(stat.st_size), "mtime_ns": int(stat.st_mtime_ns)}


def _annotation_fingerprint(record: dict) -> str:
    payload = {
        "type": str(record.get("type") or record.get("annotation_type") or ""),
        "chapter": clean_text(record.get("chapter"), 500),
        "quoteText": clean_text(record.get("quoteText") if "quoteText" in record else record.get("quote_text")),
        "content": clean_text(record.get("content")),
        "color": clean_text(record.get("color"), 32),
        "cfi": str(record.get("cfi") or ""),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:16]


def annotation_key(record: dict) -> str:
    """生成不含读者身份的稳定去重键：优先批注 ID，其次内容指纹，兼容旧 client:<id> 键。"""
    ann_id = record.get("id")
    try:
        if ann_id is not None and str(ann_id).strip() not in ("", "0"):
            number = int(ann_id)
            if number > 0:
                return "id:%d" % number
    except (TypeError, ValueError):
        pass
    payload = {
        "type": str(record.get("type") or record.get("annotation_type") or ""),
        "chapter": clean_text(record.get("chapter"), 500),
        "quoteText": clean_text(record.get("quoteText") if "quoteText" in record else record.get("quote_text")),
        "content": clean_text(record.get("content")),
        "color": clean_text(record.get("color"), 32),
        "cfi": str(record.get("cfi") or ""),
    }
    if not any(payload.values()):
        legacy = str(record.get("key") or "").strip()
        if legacy.startswith("client:"):
            return legacy
        client_id = str(record.get("clientId") or record.get("client_id") or "").strip()
        if client_id:
            return "client:%s" % client_id
        return "id:0"
    return "fp:%s" % _annotation_fingerprint(record)


def _dom_id(key: str) -> str:
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def _format_time(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return text.replace("T", " ")[:16]


def _attrs(tag: str) -> dict:
    return {
        match.group(1).lower(): (match.group(2) if match.group(2) is not None else match.group(3))
        for match in _RE_ATTR.finditer(tag)
    }


def _xml_attr(value: str) -> str:
    return escape_xml(value).replace("\n", " ")


def _annotations_limit_reached(count: int, limit: int) -> bool:
    return count > limit


# ---------------------------------------------------------------------------
# EPUB 包结构解析与校验
# ---------------------------------------------------------------------------


def _parse_package(entries: dict) -> dict:
    if "mimetype" not in entries:
        # 有些 EPUB 省略 mimetype，仍可读取；但明显不是 ZIP 时 read_zip_entries 已报错。
        pass
    container = entries.get("META-INF/container.xml")
    if not container:
        raise MergeError("annotation.merge.unsupported", "EPUB 缺少 META-INF/container.xml，布局不受支持", 422)
    opf_path = opf_path_from_container(container.decode("utf-8", errors="replace"))
    if not opf_path:
        raise MergeError("annotation.merge.unsupported", "EPUB 缺少 OPF 清单路径，布局不受支持", 422)
    opf_path = normalize_zip_path(opf_path)
    lower_map = {name.lower(): name for name in entries}
    real_opf = lower_map.get(opf_path.lower())
    if not real_opf:
        raise MergeError("annotation.merge.unsupported", "EPUB 缺少 OPF 文件，布局不受支持", 422)
    if "META-INF/rights.xml" in entries:
        raise MergeError("annotation.merge.unsupported", "EPUB 带有 DRM 版权信息，不支持写入", 422)
    encryption = entries.get("META-INF/encryption.xml") or b""
    if b"EncryptedData" in encryption:
        raise MergeError("annotation.merge.unsupported", "EPUB 正文已加密，不支持写入", 422)

    opf_text, opf_encoding = decode_entry(entries[real_opf])
    if re.search(r"rendition:layout[^>]*>\s*pre-paginated|<meta[^>]*fixed-layout[^>]*true", opf_text, re.IGNORECASE):
        raise MergeError("annotation.merge.unsupported", "EPUB 为固定版式（fixed layout），不支持合并批注", 422)

    opf_dir = posixpath.dirname(real_opf)

    def resolve(href: str) -> str:
        raw = href.split("#", 1)[0].split("?", 1)[0]
        raw = raw.strip()
        if not raw:
            return ""
        path = posixpath.join(opf_dir, raw) if opf_dir else raw
        return normalize_zip_path(path)

    manifest_match = re.search(r"<manifest\b[^>]*>(.*?)</manifest\s*>", opf_text, re.IGNORECASE | re.DOTALL)
    manifest_text = manifest_match.group(1) if manifest_match else opf_text
    items: dict = {}
    href_to_id: dict = {}
    for tag in re.findall(r"<item\b[^>]*>", manifest_text, re.IGNORECASE):
        attrs = _attrs(tag)
        item_id = attrs.get("id") or ""
        href = attrs.get("href") or ""
        if not item_id or not href:
            continue
        path = resolve(href)
        real_path = lower_map.get(path.lower())
        if real_path:
            path = real_path
        item = {
            "id": item_id,
            "href": href,
            "media_type": (attrs.get("media-type") or "").lower(),
            "properties": attrs.get("properties") or "",
            "path": path,
        }
        items[item_id] = item
        href_to_id[path.lower()] = item_id

    spine_match = re.search(r"<spine\b[^>]*>(.*?)</spine\s*>", opf_text, re.IGNORECASE | re.DOTALL)
    if not spine_match:
        raise MergeError("annotation.merge.unsupported", "EPUB 缺少 spine，布局不受支持", 422)
    spine_ids = []
    for tag in re.findall(r"<itemref\b[^>]*>", spine_match.group(1), re.IGNORECASE):
        idref = _attrs(tag).get("idref") or ""
        if idref and idref not in spine_ids:
            spine_ids.append(idref)

    text_items = []
    seen_paths = set()
    for item_id in spine_ids:
        item = items.get(item_id)
        if not item or item["media_type"] not in TEXT_MEDIA_TYPES:
            continue
        path = item["path"]
        if path.lower() in seen_paths or path not in entries:
            continue
        seen_paths.add(path.lower())
        text_items.append(item)
    # 未进入 spine 的正文文档也纳入候选，避免批注章节被漏掉。
    for item in items.values():
        if item["media_type"] not in TEXT_MEDIA_TYPES:
            continue
        path = item["path"]
        if path.lower() in seen_paths or path not in entries:
            continue
        seen_paths.add(path.lower())
        text_items.append(item)
    if not text_items:
        raise MergeError("annotation.merge.unsupported", "EPUB 中没有可写入的正文文档", 422)

    return {
        "opf_path": real_opf,
        "opf_dir": opf_dir,
        "opf_text": opf_text,
        "opf_encoding": opf_encoding,
        "items": items,
        "href_to_id": href_to_id,
        "spine_ids": spine_ids,
        "text_items": text_items,
    }


def _strip_generated_page_opf(opf_text: str) -> str:
    def drop_item(match):
        tag = match.group(0)
        return "" if _attrs(tag).get("id") == GENERATED_PAGE_ID else tag

    def drop_itemref(match):
        tag = match.group(0)
        return "" if _attrs(tag).get("idref") == GENERATED_PAGE_ID else tag

    opf_text = re.sub(r"<item\b[^>]*>", drop_item, opf_text, flags=re.IGNORECASE)
    opf_text = re.sub(r"<itemref\b[^>]*>", drop_itemref, opf_text, flags=re.IGNORECASE)
    return opf_text


def _add_generated_page_opf(opf_text: str, title: str) -> str:
    item_tag = '<item id="%s" href="%s" media-type="application/xhtml+xml"/>' % (GENERATED_PAGE_ID, GENERATED_PAGE_NAME)
    itemref_tag = '<itemref idref="%s"/>' % GENERATED_PAGE_ID
    opf_text = re.sub(
        r"(</manifest\s*>)",
        lambda match: item_tag + match.group(1),
        opf_text,
        count=1,
        flags=re.IGNORECASE,
    )
    opf_text = re.sub(
        r"(</spine\s*>)",
        lambda match: itemref_tag + match.group(1),
        opf_text,
        count=1,
        flags=re.IGNORECASE,
    )
    # 如果 OPF 缺少 dc:title，则不强行修改 DCMETA；生成的附页自身带标题即可。
    return opf_text


def _strip_generated_markup(text: str) -> tuple:
    count = 0
    text, removed = _RE_GENERATED_STYLE.subn("", text)
    count += removed
    text, removed = _RE_GENERATED_SECTION.subn("", text)
    count += removed
    text, removed = _RE_GENERATED_SPAN.subn(r"\1", text)
    count += removed
    text, removed = _RE_GENERATED_SUP.subn("", text)
    count += removed
    return text, count


# ---------------------------------------------------------------------------
# 批注定位与渲染
# ---------------------------------------------------------------------------


def _plain_text(fragment: str) -> str:
    return html.unescape(_RE_TAG.sub("", fragment or "")).strip()


def _chapter_meta(item: dict, raw_text: str) -> dict:
    title_match = re.search(r"<title[^>]*>(.*?)</title\s*>", raw_text, re.IGNORECASE | re.DOTALL)
    title = _plain_text(title_match.group(1)) if title_match else ""
    headings = [
        _plain_text(match.group(1))
        for match in re.finditer(r"<h[1-4]\b[^>]*>(.*?)</h[1-4]\s*>", raw_text, re.IGNORECASE | re.DOTALL)
    ]
    headings = [heading for heading in headings if heading]
    basename = posixpath.basename(item["path"])
    stem = basename.rsplit(".", 1)[0]
    return {
        "path": item["path"],
        "id": item["id"],
        "href": item["href"],
        "title": title,
        "headings": headings,
        "basename": basename,
        "stem": stem,
    }


def _chapter_matches(chapter: str, meta: dict) -> bool:
    needle = clean_text(chapter).casefold()
    if not needle:
        return False
    candidates = [meta["basename"], meta["stem"], meta["path"], meta["href"], meta["title"]]
    if any(candidate.casefold() == needle for candidate in candidates if candidate):
        return True
    if any(needle in heading.casefold() or heading.casefold() in needle for heading in meta["headings"] if heading):
        return True
    if any(heading and (needle in heading.casefold() or heading.casefold() in needle) for heading in meta["headings"]):
        return True
    if meta["title"] and (needle in meta["title"].casefold() or meta["title"].casefold() in needle):
        return True
    return False


def _match_chapter(chapter: str, metas: list) -> Optional[dict]:
    if not clean_text(chapter):
        return None
    for meta in metas:
        if _chapter_matches(chapter, meta):
            return meta
    return None


def _unescape_with_map(segment: str) -> tuple:
    """把 HTML 实体解码为字符，同时保留每个解码字符对应的原始起止位置。"""
    out = []
    mapping = []
    last = 0
    for match in _RE_ENTITY.finditer(segment):
        for index in range(last, match.start()):
            out.append(segment[index])
            mapping.append((index, index + 1))
        decoded = html.unescape(match.group(0))
        for char in decoded:
            out.append(char)
            mapping.append((match.start(), match.end()))
        last = match.end()
    for index in range(last, len(segment)):
        out.append(segment[index])
        mapping.append((index, index + 1))
    return "".join(out), mapping


def _find_in_segment(segment: str, quote: str) -> Optional[tuple]:
    """在一段纯文本中定位引文，返回相对起止偏移。"""
    if not quote:
        return None
    index = segment.find(quote)
    if index >= 0:
        return index, index + len(quote)
    escaped = html.escape(quote, quote=False)
    index = segment.find(escaped)
    if index >= 0:
        return index, index + len(escaped)
    normalized = " ".join(quote.split())
    if normalized:
        pattern = re.compile(r"\s+".join(re.escape(token) for token in normalized.split(" ")))
        match = pattern.search(segment)
        if match:
            return match.start(), match.end()
    unescaped, mapping = _unescape_with_map(segment)
    index = unescaped.find(quote)
    if index >= 0 and mapping:
        start = mapping[index][0]
        end = mapping[index + len(quote) - 1][1]
        return start, end
    return None


def _find_quote(text: str, quote: str) -> Optional[tuple]:
    """在 XHTML 正文的文本节点（不含标签/脚本/样式）中查找引文，返回绝对偏移。"""
    quote = clean_text(quote)
    if not quote:
        return None
    body_match = _RE_BODY_START.search(text)
    body_start = body_match.end() if body_match else 0
    body_end_match = None
    for match in _RE_BODY_END.finditer(text, body_start):
        body_end_match = match
    body_end = body_end_match.start() if body_end_match else len(text)
    cursor = body_start
    skip_depth = 0
    for tag_match in _RE_TAG.finditer(text, body_start, body_end):
        segment = text[cursor : tag_match.start()]
        if segment and not skip_depth:
            found = _find_in_segment(segment, quote)
            if found:
                return cursor + found[0], cursor + found[1]
        tag = tag_match.group(0)
        lower = tag.lower()
        if lower.startswith("<script") or lower.startswith("<style"):
            if not lower.startswith("</"):
                skip_depth += 1
        elif lower.startswith("</script") or lower.startswith("</style"):
            skip_depth = max(0, skip_depth - 1)
        cursor = tag_match.end()
    if cursor < body_end and not skip_depth:
        segment = text[cursor:body_end]
        found = _find_in_segment(segment, quote)
        if found:
            return cursor + found[0], cursor + found[1]
    return None


def _author_label(record: dict) -> str:
    for field in ("author", "authorName", "author_name"):
        value = clean_text(record.get(field))
        if value:
            return value
    return "匿名读者"


def _meta_html(record: dict, write_profiles: bool) -> str:
    if not write_profiles:
        return ""
    author = escape_xml(_author_label(record))
    when = escape_xml(_format_time(record.get("createdAt")))
    parts = [author]
    if when:
        parts.append(when)
    return '<span class="tb-annotation-meta">— %s</span>' % " · ".join(parts)


def _footnote_html(seq: int, record: dict, write_profiles: bool, with_backref: bool = True) -> str:
    key = record["key"]
    dom = _dom_id(key)
    content = escape_xml(record.get("content") or "").replace("\n", "<br />")
    quote = escape_xml(record.get("quoteText") or "")
    parts = []
    if quote:
        parts.append('<span class="tb-annotation-quote">「%s」</span>' % quote)
    if content:
        parts.append('<span class="tb-annotation-content">%s</span>' % content)
    meta = _meta_html(record, write_profiles)
    if meta:
        parts.append(meta)
    if with_backref:
        parts.append('<a class="tb-annotation-backref" href="#tb-annref-%s" aria-label="返回正文">↩</a>' % dom)
    return '<li class="tb-annotation-note" id="tb-ann-%s">%s</li>' % (dom, " ".join(parts))


def _notes_section_html(title: str, items: list, write_profiles: bool) -> str:
    if not items:
        return ""
    lis = [[item["seq"], _footnote_html(item["seq"], item["record"], write_profiles)] for item in items]
    lis.sort(key=lambda pair: pair[0])
    body = "".join(html_fragment for _, html_fragment in lis)
    return (
        '<section class="tb-annotation-notes" data-talebook-generated="annotation">'
        '<h2 class="tb-annotation-notes-title">%s</h2>'
        '<ol class="tb-annotation-notes-list">%s</ol>'
        "</section>" % (escape_xml(title), body)
    )


def _book_notes_html(items: list, write_profiles: bool) -> str:
    if not items:
        return ""
    parts = []
    for index, record in enumerate(items, start=1):
        dom = _dom_id(record["key"])
        content = escape_xml(record.get("content") or "").replace("\n", "<br />")
        quote = escape_xml(record.get("quoteText") or "")
        inner = []
        if quote:
            inner.append('<span class="tb-annotation-quote">「%s」</span>' % quote)
        if content:
            inner.append('<span class="tb-annotation-content">%s</span>' % content)
        meta = _meta_html(record, write_profiles)
        if meta:
            inner.append(meta)
        parts.append('<li class="tb-annotation-note" id="tb-ann-%s">%s</li>' % (dom, " ".join(inner)))
    return (
        '<section class="tb-annotation-notes" data-talebook-generated="annotation">'
        '<h2 class="tb-annotation-notes-title">书评与随想</h2>'
        '<ol class="tb-annotation-notes-list">%s</ol>'
        "</section>" % "".join(parts)
    )


def _bottles_html(bottles: list, write_profiles: bool = True) -> str:
    if not bottles:
        return ""
    parts = []
    for bottle in bottles:
        dom = _dom_id("bottle:%s" % str(bottle.get("id") or ""))
        message = escape_xml(bottle.get("message") or "").replace("\n", "<br />")
        meta_html = ""
        if write_profiles:
            nickname = escape_xml(bottle.get("nickname") or "匿名读者")
            address = escape_xml(bottle.get("address") or "")
            when = escape_xml(_format_time(bottle.get("createdAt")))
            meta_parts = [nickname]
            if address:
                meta_parts.append(address)
            if when:
                meta_parts.append(when)
            meta_html = '<p class="tb-bottle-meta">— %s</p>' % " · ".join(meta_parts)
        parts.append(
            '<li class="tb-bottle-note" id="tb-bottle-%s" data-tb-bottle-id="%s">'
            '<p class="tb-bottle-message">%s</p>%s'
            "</li>"
            % (
                dom,
                _xml_attr(str(bottle.get("id") or "")),
                message,
                meta_html,
            )
        )
    return (
        '<section class="tb-generated-page" data-talebook-generated="bottle">'
        '<h1 class="tb-generated-title">读者短留言</h1>'
        '<ol class="tb-bottle-notes">%s</ol>'
        "</section>" % "".join(parts)
    )


def _generated_page_document(bottles: list, book_notes: list, write_profiles: bool, title: str) -> str:
    body_parts = []
    bottles_html = _bottles_html(bottles, write_profiles)
    if bottles_html:
        body_parts.append(bottles_html)
    notes_html = _book_notes_html(book_notes, write_profiles)
    if notes_html:
        body_parts.append(notes_html)
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        "<!DOCTYPE html>\n"
        '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" lang="zh-CN">\n'
        "<head>\n"
        '<meta charset="utf-8"/>\n'
        "<title>%s</title>\n"
        '<style type="text/css" %s>%s</style>\n'
        "</head>\n"
        '<body class="tb-generated-body">\n%s\n</body>\n'
        "</html>\n"
        % (
            escape_xml(title or "读者批注与留言"),
            GENERATED_STYLE_ATTR,
            STYLE_TEXT,
            "\n".join(body_parts) or '<p class="tb-generated-empty">本书暂无附页内容。</p>',
        )
    )


def _inject_style(text: str) -> str:
    style = '<style type="text/css" %s>%s</style>' % (GENERATED_STYLE_ATTR, STYLE_TEXT)
    if _RE_HEAD_END.search(text):
        return _RE_HEAD_END.sub(lambda match: style + match.group(0), text, count=1)
    body = _RE_BODY_START.search(text)
    if body:
        return text[: body.start()] + style + text[body.start() :]
    return style + text


_RE_HTML_ROOT = re.compile(r"<html\b[^>]*>", re.IGNORECASE)
_EPUB_NS_ATTR = 'xmlns:epub="http://www.idpf.org/2007/ops"'


def _ensure_epub_namespace(text: str) -> str:
    """正文引用 epub:type 等属性时，确保根 <html> 声明了 epub 命名空间。"""
    if "epub:" not in text:
        return text
    match = _RE_HTML_ROOT.search(text)
    if not match:
        return text
    tag = match.group(0)
    if re.search(r"\bxmlns:epub\s*=", tag, re.IGNORECASE):
        return text
    if tag.endswith("/>"):
        new_tag = tag[:-2].rstrip() + " " + _EPUB_NS_ATTR + " />"
    else:
        new_tag = tag[:-1].rstrip() + " " + _EPUB_NS_ATTR + ">"
    return text[: match.start()] + new_tag + text[match.end() :]


def _append_to_body(text: str, fragment: str) -> str:
    if not fragment:
        return text
    matches = list(_RE_BODY_END.finditer(text))
    if matches:
        match = matches[-1]
        return text[: match.start()] + fragment + text[match.start() :]
    return text + fragment


def _record_has_note(record: dict) -> bool:
    return bool((record.get("content") or "").strip()) or record.get("type") == "note"


def _apply_inline_edits(text: str, ops: list) -> tuple:
    """把同一文档中的内联批注替换为高亮 span 与脚注引用。"""
    if not ops:
        return text, 0, 0
    # 按位置排序；重叠的批注只包裹一次，后一条共享前一条的锚点。
    ops = sorted(ops, key=lambda op: (op["start"], -op["end"], op["seq"] or 0))
    accepted = []
    for op in ops:
        target = None
        for existing in accepted:
            if op["start"] < existing["end"] and op["end"] > existing["start"]:
                target = existing
                break
        if target is None:
            op["refs"] = []
            op["keys"] = [op["record"]["key"]]
            accepted.append(op)
        else:
            target.setdefault("refs", []).append(op["record"])
            target.setdefault("keys", []).append(op["record"]["key"])
    wrapped = 0
    refs = 0
    for op in sorted(accepted, key=lambda item: item["start"], reverse=True):
        key = op["record"]["key"]
        color = re.sub(r"[^a-z0-9_-]", "", str(op["record"].get("color") or "").lower())
        classes = "tb-annotation-highlight" + (" tb-annotation-color-%s" % color if color else "")
        keys_attr = " ".join(_xml_attr(item) for item in op.get("keys") or [key])
        inner = text[op["start"] : op["end"]]
        span = '<span class="%s" data-tb-annotation-key="%s" data-tb-annotation-keys="%s">%s</span>' % (
            classes,
            _xml_attr(key),
            keys_attr,
            inner,
        )
        ref_html = []
        for record in [op["record"]] + list(op.get("refs") or []):
            if not _record_has_note(record) or not record.get("seq"):
                continue
            record_dom = _dom_id(record["key"])
            seq = record.get("seq") or 1
            ref_html.append(
                '<sup class="tb-annotation-ref"><a id="tb-annref-%s" href="#tb-ann-%s" epub:type="noteref">[%s]</a></sup>'
                % (record_dom, record_dom, seq)
            )
        if ref_html:
            refs += len(ref_html)
            span += "".join(ref_html)
        text = text[: op["start"]] + span + text[op["end"] :]
        wrapped += 1
    return text, wrapped, refs


def _annotation_record(annotation: dict) -> dict:
    """把数据库 Annotation 转成侧车使用的规范结构。"""
    record = {
        "key": annotation_key(annotation),
        "id": annotation.get("id") or 0,
        "clientId": str(annotation.get("clientId") or annotation.get("client_id") or ""),
        "readerId": int(annotation.get("readerId") or annotation.get("reader_id") or 0),
        "type": str(annotation.get("type") or annotation.get("annotation_type") or "note"),
        "isPrivate": bool(annotation.get("isPrivate") if "isPrivate" in annotation else annotation.get("is_private", False)),
        "chapter": clean_text(annotation.get("chapter"), 500),
        "cfi": str(annotation.get("cfi") or ""),
        "quoteText": clean_text(annotation.get("quoteText") if "quoteText" in annotation else annotation.get("quote_text")),
        "content": clean_text(annotation.get("content")),
        "color": clean_text(annotation.get("color"), 32),
        "author": clean_text(annotation.get("author") if "author" in annotation else annotation.get("author_name"), 255),
        "createdAt": str(annotation.get("createdAt") or annotation.get("created_at") or ""),
    }
    return record


def _bottle_record(bottle: dict) -> dict:
    return {
        "id": str(bottle.get("id") or ""),
        "nickname": clean_text(bottle.get("nickname"), 100),
        "message": clean_text(bottle.get("message"), bottle_message_limit()),
        "address": clean_text(bottle.get("address"), 200),
        "createdAt": str(bottle.get("createdAt") or bottle.get("created_at") or ""),
    }


def _sidecar_annotation(record: dict, write_profiles: bool) -> dict:
    """侧车只保留去重与重渲染最小字段；关闭读者标识时剔除所有身份与时间字段。"""
    data = {
        "key": record.get("key") or annotation_key(record),
        "id": record.get("id") or 0,
        "type": record.get("type") or "note",
        "chapter": record.get("chapter") or "",
        "quoteText": record.get("quoteText") or "",
        "content": record.get("content") or "",
        "color": record.get("color") or "",
    }
    if write_profiles:
        data.update(
            {
                "clientId": record.get("clientId") or "",
                "readerId": int(record.get("readerId") or 0),
                "cfi": record.get("cfi") or "",
                "author": record.get("author") or "",
                "createdAt": record.get("createdAt") or "",
            }
        )
    return data


def _sidecar_bottle(bottle: dict, write_profiles: bool) -> dict:
    data = {
        "id": str(bottle.get("id") or ""),
        "message": bottle.get("message") or "",
    }
    if write_profiles:
        data.update(
            {
                "nickname": bottle.get("nickname") or "",
                "address": bottle.get("address") or "",
                "createdAt": bottle.get("createdAt") or "",
            }
        )
    return data


def _canonical_records(records: list) -> list:
    result = []
    seen = set()
    for record in records:
        record = dict(record)
        key = annotation_key(record)
        record["key"] = key
        if key in seen:
            continue
        seen.add(key)
        result.append(record)
    return result


def _canonical_json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _load_sidecar(entries: dict) -> dict:
    raw = entries.get(SIDECAR_PATH)
    if not raw:
        return {}
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise MergeError("annotation.merge.file_invalid", "EPUB 内的批注元数据已损坏，无法安全追加", 422) from exc
    if not isinstance(data, dict) or data.get("schema") != SIDECAR_SCHEMA:
        raise MergeError("annotation.merge.file_invalid", "EPUB 内的批注元数据结构不受支持", 422)
    return data


def _copy_file(source_path: str, out_path: str) -> str:
    try:
        parent = os.path.dirname(os.path.abspath(out_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        temp_path = out_path + ".tmp"
        shutil.copyfile(source_path, temp_path)
        os.replace(temp_path, out_path)
    except OSError as exc:
        raise MergeError("annotation.merge.write_failed", "无法写入生成的 EPUB 文件：%s" % exc, 500) from exc
    return sha256_file(out_path)


def _write_entries(entries: dict, out_path: str) -> str:
    temp_path = out_path + ".tmp"
    try:
        parent = os.path.dirname(os.path.abspath(out_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        write_epub_zip(entries, temp_path)
        os.replace(temp_path, out_path)
    except OSError as exc:
        try:
            if os.path.exists(temp_path):
                os.remove(temp_path)
        except OSError:
            pass
        raise MergeError("annotation.merge.write_failed", "无法写入生成的 EPUB 文件：%s" % exc, 500) from exc
    return sha256_file(out_path)


def _check_cancel(cancel_check: Optional[Callable[[], bool]]) -> None:
    if cancel_check is not None and cancel_check():
        raise MergeCancelled()


def _report_progress(progress: Optional[Callable[[str, int], None]], stage: str, value: int) -> None:
    if progress is not None:
        try:
            progress(stage, value)
        except Exception:
            logger.warning("[annotation-merge] progress callback failed", exc_info=True)


def merge_epub(
    source_path: str,
    out_path: str,
    *,
    annotations: Optional[list] = None,
    annotations_mode: str = "overwrite",
    bottles: Optional[list] = None,
    bottles_mode: str = "keep",
    write_profiles: bool = True,
    book_id: int = 0,
    confirm_unlocated: bool = False,
    progress: Optional[Callable[[str, int], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> dict:
    """基于原 EPUB 生成一份包含批注/留言的新 EPUB 文件（不修改原文件）。

    返回包含 ``stats``、``report``、``sha256``、``size`` 的结果字典；失败时抛出
    :class:`MergeError`。
    """
    annotations = [_annotation_record(item) for item in (annotations or [])]
    if annotations_mode not in ANNOTATIONS_MODE_VALUES:
        raise MergeError("params.invalid", "annotations_mode 只接受 overwrite / append / keep", 400)
    if bottles_mode not in BOTTLES_MODE_VALUES:
        raise MergeError("params.invalid", "bottles_mode 只接受 overwrite / append / keep", 400)
    new_bottles = [_bottle_record(item) for item in (bottles or [])]

    _check_cancel(cancel_check)
    _report_progress(progress, "read", 5)
    try:
        entries = read_zip_entries(source_path)
    except (zipfile.BadZipFile, OSError) as exc:
        raise MergeError("annotation.merge.unsupported", "源文件不是可读取的 EPUB：%s" % exc, 422) from exc
    package = _parse_package(entries)
    page_path = normalize_zip_path(
        posixpath.join(package["opf_dir"], GENERATED_PAGE_NAME) if package["opf_dir"] else GENERATED_PAGE_NAME
    )
    existing_sidecar = _load_sidecar(entries)
    existing_annotations = _canonical_records(existing_sidecar.get("annotations") or [])
    existing_bottles = [dict(item) for item in (existing_sidecar.get("bottles") or []) if isinstance(item, dict)]
    existing_unlocated = [dict(item) for item in (existing_sidecar.get("unlocated") or []) if isinstance(item, dict)]

    # 计算最终要写入的批注集合与跳过数量。
    existing_keys = {item["key"] for item in existing_annotations}
    skipped = 0
    if annotations_mode == "overwrite":
        final_annotations = _canonical_records(annotations)
    elif annotations_mode == "append":
        merged = [dict(item) for item in existing_annotations]
        seen = set(existing_keys)
        for item in annotations:
            key = item["key"]
            if key in seen:
                skipped += 1
                continue
            merged.append(item)
            seen.add(key)
        final_annotations = merged
    else:  # keep
        final_annotations = existing_annotations

    # 计算最终留言集合。
    if bottles_mode == "overwrite":
        final_bottles = []
        seen_bottles = set()
        for item in new_bottles:
            if item["id"] in seen_bottles:
                continue
            seen_bottles.add(item["id"])
            final_bottles.append(item)
    elif bottles_mode == "append":
        final_bottles = [dict(item) for item in existing_bottles]
        seen_bottle_ids = {str(item.get("id") or "") for item in final_bottles}
        for item in new_bottles:
            if item["id"] in seen_bottle_ids:
                continue
            seen_bottle_ids.add(item["id"])
            final_bottles.append(item)
    else:  # keep：不写入新留言，仅保留派生版已有留言
        final_bottles = [dict(item) for item in existing_bottles]

    # 追加结果与已有侧车完全一致：直接复制源文件，保证逐字节幂等。
    if existing_sidecar:
        same_payload = (
            existing_annotations == final_annotations
            and existing_bottles == final_bottles
            and bool(existing_sidecar.get("writeProfiles", True)) == bool(write_profiles)
            and int(existing_sidecar.get("bookId") or 0) == int(book_id)
        )
        if same_payload and (annotations_mode == "append" or bottles_mode == "append"):
            _check_cancel(cancel_check)
            _report_progress(progress, "write", 90)
            output_sha = _copy_file(source_path, out_path)
            return {
                "sha256": output_sha,
                "size": os.path.getsize(out_path),
                "unchanged": True,
                "stats": {
                    "annotations": len(final_annotations),
                    "highlights": 0,
                    "footnotes": 0,
                    "unlocated": len(existing_unlocated),
                    "bottles": len(final_bottles),
                    "skipped": skipped,
                    "stripped": 0,
                    "bookPage": bool(existing_bottles)
                    or any(item.get("type") == "book_comment" for item in final_annotations),
                },
                "report": {
                    "unlocated": existing_unlocated,
                    "unlocatedCount": len(existing_unlocated),
                    "threshold": unlocated_threshold(),
                    "requiresConfirmation": False,
                },
                "annotations": final_annotations,
                "bottles": final_bottles,
            }

    _field_cancel_and_progress(cancel_check, progress, "render", 20)

    # 准备各正文文档：先清理旧标记，再定位与渲染。
    texts: dict = {}
    encodings: dict = {}
    metas = []
    stripped_count = 0
    dirty_paths = set()
    for item in package["text_items"]:
        path = item["path"]
        if path == page_path:
            continue
        original_text, encoding = decode_entry(entries[path])
        text = original_text
        if existing_sidecar or "tb-annotation-highlight" in text or "data-talebook-generated" in text:
            text, removed = _strip_generated_markup(text)
            stripped_count += removed
            if text != original_text:
                dirty_paths.add(path)
        texts[path] = text
        encodings[path] = encoding
        metas.append(_chapter_meta(item, text))

    path_order = [item["path"] for item in package["text_items"] if item["path"] != page_path]
    book_title = ""
    opf_title = re.search(r"<dc:title[^>]*>(.*?)</dc:title\s*>", package["opf_text"], re.IGNORECASE | re.DOTALL)
    if opf_title:
        book_title = _plain_text(opf_title.group(1))

    per_entry_ops: dict = {path: [] for path in path_order}
    per_entry_notes: dict = {path: [] for path in path_order}
    book_notes: list = []
    unlocated: list = []
    written_keys: list = []
    sequence: dict = {path: 0 for path in path_order}

    for record in final_annotations:
        _check_cancel(cancel_check)
        kind = record["type"]
        quote = record.get("quoteText") or ""
        chapter = record.get("chapter") or ""
        chapter_meta = _match_chapter(chapter, metas) if chapter else None
        search_quote = kind in ("highlight", "note") and bool(quote)
        if search_quote:
            candidate_paths = [chapter_meta["path"]] if chapter_meta else list(path_order)
            found = None
            for path in candidate_paths:
                location = _find_quote(texts[path], quote)
                if location:
                    found = (path, location[0], location[1])
                    break
            if found is None:
                reason = "quote_not_found"
                if chapter and chapter_meta is None:
                    reason = "chapter_and_quote_not_found"
                unlocated.append(
                    {
                        "id": record["id"],
                        "key": record["key"],
                        "type": kind,
                        "chapter": chapter,
                        "quoteText": quote,
                        "reason": reason,
                    }
                )
                continue
            path, start, end = found
            has_note = bool((record.get("content") or "").strip()) or kind == "note"
            if has_note:
                sequence[path] += 1
                seq = sequence[path]
                per_entry_notes[path].append({"seq": seq, "record": record})
                record_with_seq = dict(record)
                record_with_seq["seq"] = seq
            else:
                seq = None
                record_with_seq = record
            per_entry_ops[path].append(
                {
                    "start": start,
                    "end": end,
                    "record": record_with_seq,
                    "seq": seq,
                    "hasNote": has_note,
                }
            )
            written_keys.append(record["key"])
            continue
        if kind == "book_comment":
            book_notes.append(record)
            written_keys.append(record["key"])
            continue
        if kind == "highlight" and not quote:
            unlocated.append(
                {
                    "id": record["id"],
                    "key": record["key"],
                    "type": kind,
                    "chapter": chapter,
                    "quoteText": quote,
                    "reason": "quote_missing",
                }
            )
            continue
        if kind == "chapter_comment" or (kind == "note" and not quote):
            if chapter_meta is None:
                unlocated.append(
                    {
                        "id": record["id"],
                        "key": record["key"],
                        "type": kind,
                        "chapter": chapter,
                        "quoteText": quote,
                        "reason": "chapter_not_found",
                    }
                )
                continue
            path = chapter_meta["path"]
            sequence[path] += 1
            per_entry_notes[path].append({"seq": sequence[path], "record": record})
            written_keys.append(record["key"])
            continue
        unlocated.append(
            {
                "id": record["id"],
                "key": record["key"],
                "type": kind,
                "chapter": chapter,
                "quoteText": quote,
                "reason": "unsupported_type",
            }
        )

    threshold = unlocated_threshold()
    report = {
        "unlocated": unlocated,
        "unlocatedCount": len(unlocated),
        "threshold": threshold,
        "requiresConfirmation": len(unlocated) > threshold and not confirm_unlocated,
    }
    if len(unlocated) > threshold and not confirm_unlocated:
        raise UnlocatedThresholdError(report, threshold)

    _field_cancel_and_progress(cancel_check, progress, "render", 55)

    wrapped_total = 0
    refs_total = 0
    for path in path_order:
        text = texts[path]
        ops = per_entry_ops.get(path) or []
        notes = per_entry_notes.get(path) or []
        if not ops and not notes:
            texts[path] = text
            continue
        text, wrapped, refs = _apply_inline_edits(text, ops)
        wrapped_total += wrapped
        refs_total += refs
        if notes:
            title = "批注与想法"
            text = _append_to_body(text, _notes_section_html(title, notes, write_profiles))
        text = _inject_style(text)
        text = _ensure_epub_namespace(text)
        texts[path] = text
        dirty_paths.add(path)

    # 生成附页（漂流留言 + 书评/随想）。
    has_page = bool(final_bottles or book_notes)
    if has_page:
        page_doc = _generated_page_document(final_bottles, book_notes, write_profiles, book_title or "读者批注与留言")
        entries[page_path] = page_doc.encode("utf-8")
    else:
        entries.pop(page_path, None)

    # 写回所有发生变化的正文条目（包括仅剥离旧标记的文档）。
    for path in path_order:
        if path in dirty_paths:
            entries[path] = encode_entry(texts[path], encodings.get(path, "utf-8"))

    # 更新 OPF：先移除旧附页引用，再按需追加。
    opf_text = _strip_generated_page_opf(package["opf_text"])
    if has_page:
        opf_text = _add_generated_page_opf(opf_text, book_title or "读者批注与留言")
    entries[package["opf_path"]] = encode_entry(opf_text, package["opf_encoding"])

    # 侧车元数据：不包含易变时间戳，保证重复构建逐字节幂等；匿名模式下只保留最小字段。
    sidecar = {
        "schema": SIDECAR_SCHEMA,
        "bookId": int(book_id),
        "originBookId": int(book_id),
        "writeProfiles": bool(write_profiles),
        "annotations": [_sidecar_annotation(item, write_profiles) for item in final_annotations],
        "bottles": [_sidecar_bottle(item, write_profiles) for item in final_bottles],
        "unlocated": unlocated,
    }
    entries[SIDECAR_PATH] = _canonical_json(sidecar)

    _field_cancel_and_progress(cancel_check, progress, "pack", 80)
    output_sha = _write_entries(entries, out_path)
    _report_progress(progress, "pack", 95)

    stats = {
        "annotations": len(final_annotations),
        "highlights": wrapped_total,
        "footnotes": refs_total,
        "unlocated": len(unlocated),
        "bottles": len(final_bottles),
        "skipped": skipped,
        "stripped": stripped_count,
        "bookPage": has_page,
        "bookNotes": len(book_notes),
        "privateAnnotations": sum(
            1
            for item in final_annotations
            if _as_bool(item.get("isPrivate") if "isPrivate" in item else item.get("is_private"), False)
        ),
    }
    return {
        "sha256": output_sha,
        "size": os.path.getsize(out_path),
        "unchanged": False,
        "stats": stats,
        "report": report,
        "annotations": final_annotations,
        "bottles": final_bottles,
    }


def _field_cancel_and_progress(cancel_check, progress, stage: str, value: int) -> None:
    _check_cancel(cancel_check)
    _report_progress(progress, stage, value)


def read_embedded_sidecar(source_path: str) -> dict:
    """读取派生 EPUB 中已写入的批注/留言侧车；没有或损坏时返回空结构。"""
    try:
        with zipfile.ZipFile(source_path) as archive:
            if SIDECAR_PATH not in set(archive.namelist()):
                return {"annotations": [], "bottles": [], "unlocated": []}
            data = json.loads(archive.read(SIDECAR_PATH).decode("utf-8"))
    except (zipfile.BadZipFile, OSError, UnicodeDecodeError, ValueError):
        return {"annotations": [], "bottles": [], "unlocated": []}
    if not isinstance(data, dict):
        return {"annotations": [], "bottles": [], "unlocated": []}
    return {
        "annotations": data.get("annotations") or [],
        "bottles": data.get("bottles") or [],
        "unlocated": data.get("unlocated") or [],
        "writeProfiles": data.get("writeProfiles"),
        "originBookId": data.get("originBookId") or data.get("bookId"),
    }


# ---------------------------------------------------------------------------
# 书库编排：候选来源、短留言、后台任务、取消、回滚与审计
# ---------------------------------------------------------------------------

_CANCEL_LOCK = threading.Lock()
_CANCEL_EVENTS: dict = {}


def _cancel_event(run_id: int) -> threading.Event:
    with _CANCEL_LOCK:
        event = _CANCEL_EVENTS.get(int(run_id))
        if event is None:
            event = threading.Event()
            _CANCEL_EVENTS[int(run_id)] = event
        return event


def is_cancel_requested(run_id: int) -> bool:
    return _cancel_event(run_id).is_set()


def clear_cancel_request(run_id: int) -> None:
    with _CANCEL_LOCK:
        _CANCEL_EVENTS.pop(int(run_id), None)


def _reader_display_name(reader: Any) -> str:
    if reader is None:
        return "读者"
    name = clean_text(getattr(reader, "name", "") or getattr(reader, "username", ""), 100)
    if name:
        return name
    return "读者 %s" % getattr(reader, "id", "")


def _annotation_model_record(annotation: Any, reader_map: dict) -> dict:
    reader = reader_map.get(annotation.reader_id)
    author = annotation.author_name or _reader_display_name(reader)
    created = annotation.create_time.isoformat() if annotation.create_time else ""
    return _annotation_record(
        {
            "id": annotation.id,
            "client_id": annotation.client_id or "",
            "reader_id": annotation.reader_id,
            "annotation_type": annotation.annotation_type,
            "is_private": bool(annotation.is_private),
            "chapter": annotation.chapter or "",
            "cfi": annotation.cfi or "",
            "quote_text": annotation.quote_text or "",
            "content": annotation.content or "",
            "color": annotation.color or "",
            "author_name": author,
            "created_at": created,
        }
    )


def _reader_map_for(session, reader_ids) -> dict:
    from webserver.models import Reader

    ids = [int(value) for value in set(reader_ids) if int(value) > 0]
    if not ids:
        return {}
    readers = session.query(Reader).filter(Reader.id.in_(ids)).all()
    return {reader.id: reader for reader in readers}


def resolve_origin_book_id(db, book_id: int) -> int:
    """派生版再次合并时，批注与留言仍归属原书；读不到侧车时退回当前书。"""
    try:
        book_id = int(book_id)
    except (TypeError, ValueError):
        return 0
    if db is None:
        return book_id
    try:
        from webserver.services.booktools import get_format_path, resolve_book

        book = resolve_book(db, book_id)
        formats = {str(fmt).upper() for fmt in (book.get("available_formats") or [])}
        if "EPUB" not in formats:
            return book_id
        bundled = read_embedded_sidecar(get_format_path(db, book_id, "EPUB"))
        origin = bundled.get("originBookId") or bundled.get("bookId")
        return int(origin) if origin else book_id
    except Exception:  # noqa: BLE001 - 预览对非 EPUB / 损坏源保持可打开
        return book_id


def list_merge_sources(session, book_id: int, user_id: int, db=None) -> dict:
    """返回管理员可合并的来源预览，不暴露其他读者的私密批注或计数。"""
    from webserver.models import Annotation, BookBottle, Reader

    book_id = resolve_origin_book_id(db, book_id)
    annotations = (
        session.query(Annotation)
        .filter(
            Annotation.book_id == int(book_id),
            Annotation.root_id.is_(None),
            Annotation.annotation_type.in_(ALLOWED_ANNOTATION_TYPES),
        )
        .order_by(Annotation.id)
        .all()
    )
    reader_map = _reader_map_for(session, [item.reader_id for item in annotations] + [user_id])
    preview_items = []
    reader_stats: dict = {}
    self_count = 0
    public_count = 0
    for annotation in annotations:
        is_mine = annotation.reader_id == int(user_id)
        if not is_mine and annotation.is_private:
            continue
        if is_mine:
            self_count += 1
        if not annotation.is_private:
            public_count += 1
        record = _annotation_model_record(annotation, reader_map)
        preview_items.append(
            {
                "id": annotation.id,
                "reader_id": annotation.reader_id,
                "author": record["author"],
                "type": record["type"],
                "chapter": record["chapter"],
                "quote_preview": record["quoteText"][:120],
                "content_preview": record["content"][:120],
                "is_private": bool(annotation.is_private),
                "created_at": record["createdAt"],
            }
        )
        stat = reader_stats.setdefault(
            annotation.reader_id,
            {
                "reader_id": annotation.reader_id,
                "name": _reader_display_name(reader_map.get(annotation.reader_id)),
                "username": getattr(reader_map.get(annotation.reader_id), "username", "") or "",
                "public_count": 0,
                "self_private_count": 0,
                "self_total_count": 0,
            },
        )
        if annotation.is_private:
            stat["self_private_count"] += 1
        else:
            stat["public_count"] += 1

    if int(user_id) not in reader_stats:
        me = reader_map.get(int(user_id))
        if me is None:
            me = session.get(Reader, int(user_id))
        reader_stats[int(user_id)] = {
            "reader_id": int(user_id),
            "name": _reader_display_name(me),
            "username": getattr(me, "username", "") or "",
            "public_count": 0,
            "self_private_count": 0,
            "self_total_count": 0,
        }
    for stat in reader_stats.values():
        if stat["reader_id"] == int(user_id):
            stat["self_total_count"] = stat["public_count"] + stat["self_private_count"]
        else:
            # 不暴露其他读者私密批注的存在性。
            stat.pop("self_private_count", None)
            stat.pop("self_total_count", None)

    readers = sorted(reader_stats.values(), key=lambda item: (item["reader_id"] != int(user_id), item["reader_id"]))
    by_type = {}
    for annotation in annotations:
        if annotation.is_private and annotation.reader_id != int(user_id):
            continue
        by_type[annotation.annotation_type] = by_type.get(annotation.annotation_type, 0) + 1

    bottles = session.query(BookBottle).filter(BookBottle.book_id == int(book_id)).order_by(BookBottle.id).all()
    return {
        "origin_book_id": book_id,
        "current_user_id": int(user_id),
        "counts": {
            "all": public_count,
            "self": self_count,
            "users": public_count,
            "by_type": by_type,
        },
        "readers": readers,
        "annotations": preview_items[:300],
        "bottles": [bottle.to_api_dict() for bottle in bottles],
        "limits": {
            "max_annotations": max_annotations_limit(),
            "unlocated_threshold": unlocated_threshold(),
            "bottle_message_max_length": bottle_message_limit(),
            "bottle_batch_limit": bottle_batch_limit(),
        },
        "defaults": {
            "scope": "self",
            "mode": "overwrite",
            "write_profiles": True,
            "bottle_mode": "keep",
        },
    }


def _int_list(value: Any, field: str, allow_none: bool = True) -> Optional[list]:
    if value is None:
        return None if allow_none else []
    if not isinstance(value, list):
        raise MergeError("params.invalid", "%s 必须是整数数组" % field, 400)
    result = []
    for item in value:
        if isinstance(item, bool):
            raise MergeError("params.invalid", "%s 必须是整数数组" % field, 400)
        try:
            number = int(item)
        except (TypeError, ValueError):
            raise MergeError("params.invalid", "%s 必须是整数数组" % field, 400)
        if number > 0 and number not in result:
            result.append(number)
    return result


def parse_merge_payload(payload: Any) -> dict:
    if not isinstance(payload, dict):
        raise MergeError("params.invalid", "请求体必须是 JSON 对象", 400)
    scope = str(payload.get("scope") or "self").strip()
    if scope not in SCOPE_VALUES:
        raise MergeError("annotation.merge.scope_invalid", "scope 只接受 self / all / users", 400)
    mode = str(payload.get("mode") or payload.get("annotationsMode") or "overwrite").strip()
    if mode not in MODE_VALUES:
        raise MergeError("annotation.merge.mode_invalid", "mode 只接受 overwrite / append", 400)
    reader_ids = _int_list(payload.get("readerIds", payload.get("reader_ids")), "readerIds")
    if reader_ids is None:
        reader_ids = []
    if scope == "users" and not reader_ids:
        raise MergeError("annotation.merge.reader_invalid", "指定读者范围需要提供 readerIds", 400)
    annotation_ids = _int_list(payload.get("annotationIds", payload.get("annotation_ids")), "annotationIds")
    bottle_ids_raw = payload.get("bottleIds", payload.get("bottle_ids"))
    bottle_ids = _int_list(bottle_ids_raw, "bottleIds") or []
    bottle_mode = payload.get("bottleMode", payload.get("bottle_mode"))
    if bottle_mode is None:
        bottle_mode = "overwrite" if bottle_ids else "keep"
    bottle_mode = str(bottle_mode or "keep").strip()
    if bottle_mode not in BOTTLES_MODE_VALUES:
        raise MergeError("params.invalid", "bottleMode 只接受 overwrite / append / keep", 400)
    write_profiles = _as_bool(payload.get("writeProfiles", payload.get("write_profiles")), True)
    confirm_unlocated = _as_bool(payload.get("confirmUnlocated", payload.get("confirm_unlocated")), False)
    return {
        "scope": scope,
        "mode": mode,
        "readerIds": reader_ids,
        "annotationIds": annotation_ids,
        "bottleIds": bottle_ids,
        "bottleMode": bottle_mode,
        "writeProfiles": write_profiles,
        "confirmUnlocated": confirm_unlocated,
    }


def resolve_annotations_for_merge(
    session,
    book_id: int,
    scope: str,
    reader_ids: list,
    user_id: int,
    annotation_ids: Optional[list] = None,
) -> list:
    from webserver.models import Annotation, Reader

    if scope not in SCOPE_VALUES:
        raise MergeError("annotation.merge.scope_invalid", "scope 只接受 self / all / users", 400)
    if scope == "users":
        if not reader_ids:
            raise MergeError("annotation.merge.reader_invalid", "指定读者范围需要提供 readerIds", 400)
        existing_ids = {row[0] for row in session.query(Reader.id).filter(Reader.id.in_(reader_ids)).all()}
        missing = [rid for rid in reader_ids if rid not in existing_ids]
        if missing:
            raise MergeError("annotation.merge.reader_invalid", "指定的读者不存在", 400, missingReaderIds=missing)

    query = session.query(Annotation).filter(
        Annotation.book_id == int(book_id),
        Annotation.root_id.is_(None),
        Annotation.annotation_type.in_(ALLOWED_ANNOTATION_TYPES),
    )
    if scope == "self":
        query = query.filter(Annotation.reader_id == int(user_id))
    elif scope == "all":
        query = query.filter(Annotation.is_private.is_(False))
    else:
        query = query.filter(Annotation.reader_id.in_(reader_ids), Annotation.is_private.is_(False))
    if annotation_ids is not None:
        query = query.filter(Annotation.id.in_(annotation_ids))
    annotations = query.order_by(Annotation.id).all()
    if len(annotations) > max_annotations_limit():
        raise MergeError(
            "annotation.merge.too_many_annotations",
            "批注数量 %d 超过单次上限 %d" % (len(annotations), max_annotations_limit()),
            400,
        )
    reader_map = _reader_map_for(session, [item.reader_id for item in annotations])
    return [_annotation_model_record(annotation, reader_map) for annotation in annotations]


def resolve_bottles_for_merge(session, book_id: int, bottle_ids: Optional[list]) -> list:
    from webserver.models import BookBottle

    # 省略 bottleIds 与空数组都表示未选择任何留言，不能默认写入该书全部留言。
    if not bottle_ids:
        return []
    query = session.query(BookBottle).filter(BookBottle.book_id == int(book_id))
    bottles = query.filter(BookBottle.id.in_(bottle_ids)).all()
    found = {bottle.id for bottle in bottles}
    missing = [bid for bid in bottle_ids if bid not in found]
    if missing:
        raise MergeError("bottle.not_found", "部分短留言不存在或已删除", 404, missingBottleIds=missing)
    by_id = {bottle.id: bottle for bottle in bottles}
    ordered = [by_id[bid] for bid in bottle_ids]
    if len(ordered) > bottle_batch_limit():
        raise MergeError(
            "annotation.merge.too_many_bottles",
            "留言数量 %d 超过单次上限 %d" % (len(ordered), bottle_batch_limit()),
            400,
        )
    return [
        _bottle_record(
            {
                "id": bottle.id,
                "nickname": bottle.nickname,
                "message": bottle.message,
                "address": bottle.address,
                "created_at": bottle.create_time.isoformat() if bottle.create_time else "",
            }
        )
        for bottle in ordered
    ]


def add_merge_event(session, run, event: str, actor_id: Optional[int], message: str = "", data: Optional[dict] = None):
    from webserver.models import AnnotationMergeEvent

    item = AnnotationMergeEvent(
        run_id=run.id,
        book_id=run.book_id,
        event=event,
        actor_id=actor_id,
        message=(message or "")[:500],
        data=dict(data or {}),
    )
    session.add(item)
    return item


def create_merge_run(session, book_id: int, user_id: int, payload: Any, db=None):
    from webserver.models import AnnotationMergeRun

    params = parse_merge_payload(payload)
    if params["scope"] == "users":
        from webserver.models import Reader

        existing_ids = {row[0] for row in session.query(Reader.id).filter(Reader.id.in_(params["readerIds"])).all()}
        missing = [rid for rid in params["readerIds"] if rid not in existing_ids]
        if missing:
            raise MergeError("annotation.merge.reader_invalid", "指定的读者不存在", 400, missingReaderIds=missing)
    source_sha256 = ""
    if db is not None:
        try:
            from webserver.services.booktools import get_format_path, resolve_book

            book = resolve_book(db, int(book_id))
            formats = {str(fmt).upper() for fmt in (book.get("available_formats") or [])}
            if "EPUB" in formats:
                source_sha256 = sha256_file(get_format_path(db, int(book_id), "EPUB"))
        except Exception:  # noqa: BLE001 - 源文件快照失败留给执行阶段报告
            source_sha256 = ""
    run = AnnotationMergeRun(
        book_id=int(book_id),
        requested_by=int(user_id),
        status="queued",
        scope=params["scope"],
        mode=params["mode"],
        write_profiles=params["writeProfiles"],
        bottle_mode=params["bottleMode"],
        params=params,
        stats={},
        report={},
        progress_stage="queued",
        progress_percent=0,
        source_sha256=source_sha256,
    )
    session.add(run)
    session.flush()
    add_merge_event(session, run, "created", user_id, "已创建批注版生成任务", {"params": params})
    session.commit()
    return run


def _save_progress(session, run, stage: str, percent: int) -> None:
    run.progress_stage = stage
    run.progress_percent = int(percent)
    session.commit()


def _finish_run_failure(
    session,
    run_id: int,
    event: str,
    code: str,
    message: str,
    report: Optional[dict] = None,
    output_book_id: Optional[int] = None,
):
    from webserver.models import AnnotationMergeRun

    session.rollback()
    run = session.get(AnnotationMergeRun, int(run_id))
    if run is None:
        return None
    now = datetime.datetime.now()
    if event == "cancelled":
        run.status = "cancelled"
        run.cancelled_at = now
        run.progress_stage = "cancelled"
        run.finished_at = now
    elif event == "needs_confirmation":
        run.status = "needs_confirmation"
        run.progress_stage = "needs_confirmation"
    else:
        run.status = "failed"
        run.progress_stage = "failed"
        run.finished_at = now
    if report:
        run.report = report
    if output_book_id is not None:
        # 已入库但自动清理失败时保留派生书 ID，允许管理员通过回滚任务清理孤儿书。
        run.output_book_id = int(output_book_id)
    run.error_code = code
    run.error_message = message
    add_merge_event(session, run, event, run.requested_by, message, {"code": code})
    session.commit()
    return run


def _cleanup_imported_book(db, session, book_id: int) -> bool:
    from webserver.services.booktools import discard_new_book

    try:
        discard_new_book(db, session, int(book_id))
        return True
    except Exception:  # noqa: BLE001 - 清理失败时保留任务记录供管理员回滚
        logger.exception("[annotation-merge] cleanup imported book %s failed", book_id)
        return False


def _cleanup_after_import_failure(db, session, imported_book_id: Optional[int]) -> Optional[int]:
    if imported_book_id is None:
        return None
    if _cleanup_imported_book(db, session, imported_book_id):
        return None
    return int(imported_book_id)


def execute_merge_job(run_id: int, db=None, session=None) -> Optional[dict]:
    """执行一个合并任务。可传入请求线程的 db/session 同步执行，或由后台线程自行创建会话。"""
    from webserver.models import AnnotationMergeRun
    from webserver.services.booktools import get_format_path, import_as_new_book, resolve_book

    own_session = session is None
    temp_dir = None
    run = None
    imported_book_id = None
    try:
        if session is None or db is None:
            from webserver.services.async_service import AsyncService

            service = AsyncService()
            if session is None:
                if service.session_maker is None:
                    raise MergeError("annotation.merge.service_unavailable", "后台任务服务尚未初始化", 500)
                session = service.session_maker()
            if db is None:
                db = service.db
        run = session.get(AnnotationMergeRun, int(run_id))
        if run is None:
            return None
        if run.status == "cancelled":
            return None
        if is_cancel_requested(run.id):
            _finish_run_failure(session, run.id, "cancelled", "annotation.merge.cancelled", "任务已取消")
            return None

        run.status = "running"
        run.started_at = datetime.datetime.now()
        run.progress_stage = "read"
        run.progress_percent = 5
        run.error_code = ""
        run.error_message = ""
        add_merge_event(session, run, "started", run.requested_by, "开始生成批注版 EPUB")
        session.commit()
        params = dict(run.params or {})
        _check_cancel(lambda: is_cancel_requested(run.id))

        book = resolve_book(db, run.book_id)
        formats = {str(fmt).upper() for fmt in (book.get("available_formats") or [])}
        if "EPUB" not in formats:
            raise MergeError("annotation.merge.epub_missing", "该书籍没有 EPUB 格式，无法生成批注版", 422)
        source_path = get_format_path(db, run.book_id, "EPUB")
        current_sha256 = sha256_file(source_path)
        if run.source_sha256:
            if current_sha256 != run.source_sha256:
                raise MergeError(
                    "annotation.merge.source_changed",
                    "源 EPUB 在任务创建后已被替换，已终止且未写入书库",
                    409,
                )
        else:
            run.source_sha256 = current_sha256
            session.commit()

        # 若源文件本身是先前生成的派生版，批注/留言仍归属于原始书；据此实现追加幂等。
        origin_book_id = resolve_origin_book_id(db, run.book_id)
        _check_cancel(lambda: is_cancel_requested(run.id))

        annotations = resolve_annotations_for_merge(
            session,
            origin_book_id,
            run.scope,
            list(params.get("readerIds") or []),
            run.requested_by or 0,
            params.get("annotationIds"),
        )
        bottles = resolve_bottles_for_merge(session, origin_book_id, params.get("bottleIds"))
        effective_bottles = bottles if run.bottle_mode != "keep" else []
        if not annotations and not effective_bottles:
            raise MergeError("annotation.merge.no_annotations", "当前范围内没有可写入的批注或短留言", 422)
        _check_cancel(lambda: is_cancel_requested(run.id))

        temp_dir = tempfile.mkdtemp(prefix="talebook-annotation-merge-")
        out_path = os.path.join(temp_dir, "derived.epub")

        def on_progress(stage: str, value: int) -> None:
            _save_progress(session, run, stage, value)

        result = merge_epub(
            source_path,
            out_path,
            annotations=annotations,
            annotations_mode=run.mode,
            bottles=bottles,
            bottles_mode=run.bottle_mode,
            write_profiles=bool(run.write_profiles),
            book_id=origin_book_id,
            confirm_unlocated=bool(params.get("confirmUnlocated")),
            progress=on_progress,
            cancel_check=lambda: is_cancel_requested(run.id),
        )
        _check_cancel(lambda: is_cancel_requested(run.id))
        if sha256_file(source_path) != run.source_sha256:
            raise MergeError(
                "annotation.merge.source_changed",
                "源 EPUB 在生成过程中发生变化，已终止且未写入书库",
                409,
            )

        kinds = []
        if result.get("stats", {}).get("annotations"):
            kinds.append("annotations")
        if result.get("stats", {}).get("bottles"):
            kinds.append("bottles")
        kind = "mixed" if len(kinds) > 1 else (kinds[0] if kinds else "annotations")
        title_suffix = TITLE_SUFFIX_BY_KIND.get(kind, "（批注版）")
        source_title = str(book.get("title") or "").strip()
        if any(source_title.endswith(suffix) for suffix in TITLE_SUFFIX_BY_KIND.values()):
            title_suffix = ""
        contains_private = any(
            _as_bool(item.get("isPrivate") if "isPrivate" in item else item.get("is_private"), False)
            for item in (result.get("annotations") or [])
        ) or any(
            _as_bool(item.get("isPrivate") if "isPrivate" in item else item.get("is_private"), False) for item in annotations
        )
        new_book_id = import_as_new_book(
            db,
            session,
            run.book_id,
            out_path,
            title_suffix=title_suffix,
            collector_id=run.requested_by,
            force_private=contains_private,
        )
        imported_book_id = int(new_book_id)
        run.output_book_id = int(new_book_id)
        run.output_sha256 = result.get("sha256") or sha256_file(out_path)
        run.stats = result.get("stats") or {}
        run.report = result.get("report") or {}
        run.status = "succeeded"
        run.progress_stage = "done"
        run.progress_percent = 100
        run.finished_at = datetime.datetime.now()
        add_merge_event(
            session,
            run,
            "succeeded",
            run.requested_by,
            "已生成派生书籍 ID=%d" % new_book_id,
            {
                "outputBookId": int(new_book_id),
                "stats": dict(run.stats or {}),
                "unlocatedCount": int((run.report or {}).get("unlocatedCount") or 0),
            },
        )
        session.commit()
        imported_book_id = None
        return run.to_api_dict(include_report=True, include_params=True)
    except MergeCancelled:
        remaining_id = _cleanup_after_import_failure(db, session, imported_book_id)
        if run is not None:
            _finish_run_failure(
                session, run.id, "cancelled", "annotation.merge.cancelled", "任务已取消", output_book_id=remaining_id
            )
        return None
    except UnlocatedThresholdError as exc:
        remaining_id = _cleanup_after_import_failure(db, session, imported_book_id)
        if run is not None:
            report = dict(exc.extra.get("report") or {})
            _finish_run_failure(
                session,
                run.id,
                "needs_confirmation",
                exc.code,
                exc.message,
                report,
                output_book_id=remaining_id,
            )
        return None
    except MergeError as exc:
        remaining_id = _cleanup_after_import_failure(db, session, imported_book_id)
        if run is not None:
            report = exc.extra.get("report") if isinstance(exc.extra, dict) else None
            _finish_run_failure(
                session,
                run.id,
                "failed",
                exc.code,
                exc.message,
                report,
                output_book_id=remaining_id,
            )
        return None
    except Exception as exc:  # noqa: BLE001 - 后台任务必须把任何异常落为可读失败记录
        logger.exception("[annotation-merge] run %s failed", run_id)
        remaining_id = _cleanup_after_import_failure(db, session, imported_book_id)
        if run is not None:
            _finish_run_failure(
                session,
                run.id,
                "failed",
                "annotation.merge.failed",
                str(exc)[:1000],
                output_book_id=remaining_id,
            )
        return None
    finally:
        clear_cancel_request(int(run_id))
        if temp_dir:
            shutil.rmtree(temp_dir, ignore_errors=True)
        if own_session and session is not None:
            try:
                session.close()
            except Exception:
                logger.debug("[annotation-merge] close session failed", exc_info=True)


def request_cancel_merge(session, run_id: int, actor_id: Optional[int] = None):
    from webserver.models import AnnotationMergeRun

    run = session.get(AnnotationMergeRun, int(run_id))
    if run is None:
        raise MergeError("annotation.merge.run_missing", "合并任务不存在", 404)
    if run.status not in ("queued", "running"):
        raise MergeError("annotation.merge.not_cancellable", "只有排队中或执行中的任务可以取消", 409)
    _cancel_event(run.id).set()
    add_merge_event(session, run, "cancel_requested", actor_id, "已请求取消任务")
    if run.status == "queued":
        now = datetime.datetime.now()
        run.status = "cancelled"
        run.cancelled_at = now
        run.finished_at = now
        run.progress_stage = "cancelled"
        run.error_code = "annotation.merge.cancelled"
        run.error_message = "任务已取消"
        add_merge_event(session, run, "cancelled", actor_id, "任务在排队阶段已取消")
    session.commit()
    return run


def rollback_merge_run(db, session, run_id: int, actor_id: Optional[int] = None):
    from webserver.models import AnnotationMergeRun, Item

    run = session.get(AnnotationMergeRun, int(run_id))
    if run is None:
        raise MergeError("annotation.merge.run_missing", "合并任务不存在", 404)
    if run.status not in ("succeeded", "failed") or not run.output_book_id:
        raise MergeError(
            "annotation.merge.not_rollbackable",
            "只有已生成派生书籍的任务可以回滚（含入库后清理失败的失败任务）",
            409,
        )
    output_id = int(run.output_book_id)
    if output_id == int(run.book_id):
        raise MergeError("annotation.merge.rollback_forbidden", "拒绝删除原书，原书从未被覆盖", 409)
    item = session.get(Item, output_id)
    exists = True
    try:
        exists = bool(db.new_api.has_id(output_id)) if hasattr(db, "new_api") and db.new_api else True
    except Exception:
        exists = True
    if exists:
        permanent = bool(item is not None and item.scope == "private")
        try:
            db.delete_book(output_id, permanent=permanent)
        except Exception as exc:  # noqa: BLE001
            logger.exception("[annotation-merge] rollback delete book %s failed", output_id)
            raise MergeError("annotation.merge.rollback_failed", "删除派生书籍失败：%s" % exc, 500) from exc
    if item is not None:
        session.delete(item)
    now = datetime.datetime.now()
    run.status = "rolled_back"
    run.rolled_back_at = now
    run.finished_at = run.finished_at or now
    add_merge_event(
        session,
        run,
        "rolled_back",
        actor_id,
        "已回滚并删除派生书籍 ID=%d，原书未被修改" % output_id,
        {"outputBookId": output_id},
    )
    session.commit()
    return run


def list_merge_runs(session, book_id: int, limit: int = 20) -> list:
    from webserver.models import AnnotationMergeRun

    runs = (
        session.query(AnnotationMergeRun)
        .filter(AnnotationMergeRun.book_id == int(book_id))
        .order_by(AnnotationMergeRun.id.desc())
        .limit(max(1, int(limit)))
        .all()
    )
    return [run.to_api_dict(include_report=True, include_params=False) for run in runs]


def list_merge_events(session, run_id: int) -> list:
    from webserver.models import AnnotationMergeEvent

    events = (
        session.query(AnnotationMergeEvent)
        .filter(AnnotationMergeEvent.run_id == int(run_id))
        .order_by(AnnotationMergeEvent.id)
        .all()
    )
    return [event.to_api_dict() for event in events]


def execute_annotation_merge_async(service, run_id: int) -> Optional[dict]:
    """AsyncService 队列 worker：执行单个合并任务。"""
    return execute_merge_job(int(run_id), db=service.db, session=service.session)


def enqueue_annotation_merge_run(run_id: int) -> None:
    """把合并任务登记到 AsyncService 队列，使 upgrade_busy() 能感知并等待任务排空。"""
    from webserver.services.application_upgrade import MAINTENANCE
    from webserver.services.async_service import AsyncService

    service = AsyncService()
    service.setup(service.db, service.session_maker)
    if not service.async_mode():
        execute_merge_job(int(run_id), db=service.db, session=service.session)
        return
    if MAINTENANCE.exists():
        raise RuntimeError("Application upgrade is draining background tasks")
    queue = service.start_service(execute_annotation_merge_async)
    queue.put(((int(run_id),), {}))


def reconcile_interrupted_merge_runs(session) -> int:
    """服务启动时把上次进程遗留的 queued/running 合并任务收敛为失败并记录审计。"""
    from webserver.models import AnnotationMergeRun

    runs = (
        session.query(AnnotationMergeRun)
        .filter(AnnotationMergeRun.status.in_(("queued", "running")))
        .order_by(AnnotationMergeRun.id)
        .all()
    )
    now = datetime.datetime.now()
    for run in runs:
        run.status = "failed"
        run.progress_stage = "failed"
        run.finished_at = now
        run.error_code = "annotation.merge.interrupted"
        run.error_message = "服务重启，批注合并任务已中断"
        add_merge_event(
            session,
            run,
            "failed",
            run.requested_by,
            "服务重启，批注合并任务已中断",
            {"code": "annotation.merge.interrupted"},
        )
    if runs:
        session.commit()
    return len(runs)
