# -*- coding: utf-8 -*-
"""EPUB 结构检测与修复核心（不依赖 Calibre / Talebook 其他模块）。

修复原则：只处理 EPUB 容器结构、目录链接、缺失的 manifest 条目、无用/垃圾文件与文本编码，
不改写书籍正文内容与 OPF 元数据（书名、作者、语言等保持原样）。
"""

import html
import os
import posixpath
import re
import shutil
import subprocess
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile

from webserver.plugins.tool.epub import (
    decode_entry,
    normalize_zip_path,
    opf_path_from_container,
    read_zip_entries,
    set_xml_encoding,
    write_epub_zip,
)

TEXT_EXTENSIONS = {
    ".xhtml",
    ".html",
    ".htm",
    ".xml",
    ".opf",
    ".ncx",
    ".css",
    ".svg",
    ".xpgt",
    ".js",
}
RESOURCE_MEDIA_TYPES = {
    ".xhtml": "application/xhtml+xml",
    ".html": "application/xhtml+xml",
    ".htm": "application/xhtml+xml",
    ".css": "text/css",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".svg": "image/svg+xml",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ncx": "application/x-dtbncx+xml",
    ".js": "application/javascript",
    ".mp3": "audio/mpeg",
    ".mp4": "video/mp4",
}
NCX_MEDIA_TYPE = "application/x-dtbncx+xml"
CONTENT_DOCUMENT_EXTENSIONS = {".xhtml", ".html", ".htm"}
# EPUB 规范允许的字体混淆算法（IDPF / Adobe）：不等于内容加密，可正常修复。
FONT_OBFUSCATION_ALGORITHMS = {
    "http://www.idpf.org/2008/embedding",
    "http://ns.adobe.com/pdf/enc#RC",
}
FONT_FILE_EXTENSIONS = {".ttf", ".otf", ".woff", ".woff2"}
JUNK_NAMES = {".ds_store", "thumbs.db", "desktop.ini"}
JUNK_SUFFIXES = (".tmp", ".bak", ".orig", ".swp")
EXTERNAL_SCHEME_RE = re.compile(r"^(?:[a-z][a-z0-9+.-]*:|//)", re.IGNORECASE)
XML_DECL_ENCODING_RE = re.compile(r"<\?xml[^>]*encoding\s*=\s*[\"']([^\"']+)[\"']", re.IGNORECASE)
META_CHARSET_RE = re.compile(r"(<meta\b[^>]*\bcharset\s*=\s*[\"']?)([^\"'\s/>]+)([\"']?)", re.IGNORECASE)
META_CONTENT_TYPE_RE = re.compile(
    r"(<meta\b[^>]*http-equiv\s*=\s*[\"']Content-Type[\"'][^>]*content\s*=\s*[\"'][^\"']*charset=)([^\"';\s]+)",
    re.IGNORECASE,
)
HEAD_OPEN_RE = re.compile(r"<head\b[^>]*>", re.IGNORECASE)
CSS_CHARSET_RE = re.compile(r"^\s*@charset\s+[\"'][^\"']+[\"']\s*;", re.IGNORECASE)


class EpubRepairError(ValueError):
    """EPUB 修复错误（消息面向用户，带机器可读错误码）。"""

    def __init__(self, message, code="repair_failed"):
        super().__init__(message)
        self.code = code


def _lower_path(path):
    return str(path or "").replace("\\", "/").lstrip("/").lower()


def _ci_map(entries):
    return {_lower_path(name): name for name in entries}


def _find_entry(entries, ci_map, path):
    if not path:
        return None
    return ci_map.get(_lower_path(path))


def _join_path(base_path, href):
    """解析相对引用：返回归一化 zip 路径；外部链接、纯锚点或越界路径返回 None。"""
    raw = str(href or "").strip()
    if not raw or raw.startswith("#") or EXTERNAL_SCHEME_RE.match(raw):
        return None
    target = raw.split("#", 1)[0].split("?", 1)[0]
    target = urllib.parse.unquote(target).strip()
    if not target:
        return None
    target = target.replace("\\", "/")
    base_dir = posixpath.dirname(str(base_path or "").replace("\\", "/"))
    if target.startswith("/"):
        combined = target.lstrip("/")
    else:
        combined = posixpath.join(base_dir, target)
    normalized = posixpath.normpath(combined)
    if normalized in (".", "..") or normalized.startswith("../"):
        return None
    return normalize_zip_path(normalized)


def _resolve(base_path, href, entries, ci_map):
    path = _join_path(base_path, href)
    if not path:
        return None, None
    real = _find_entry(entries, ci_map, path)
    return path, real


def _attr(tag, name):
    pattern = r"(?:^|\s)(?:[\w.-]+:)?%s\s*=\s*(?:\"([^\"]*)\"|'([^']*)')" % re.escape(name)
    match = re.search(pattern, tag, re.IGNORECASE)
    if not match:
        return ""
    return match.group(1) if match.group(1) is not None else match.group(2)


def _manifest_block(opf_text):
    match = re.search(r"(<manifest\b[^>]*>)(.*?)(</manifest>)", opf_text, re.IGNORECASE | re.DOTALL)
    if match:
        return match.group(2), match.start(2), match.end(2)
    return "", -1, -1


def _parse_manifest(opf_text):
    items = []
    body, _, _ = _manifest_block(opf_text)
    for match in re.finditer(r"<item\b[^>]*>", body, re.IGNORECASE):
        raw = match.group(0)
        items.append(
            {
                "raw": raw,
                "id": _attr(raw, "id"),
                "href": _attr(raw, "href"),
                "media_type": (_attr(raw, "media-type") or "").lower(),
                "properties": (_attr(raw, "properties") or "").split(),
            }
        )
    return items


def _parse_spine(opf_text):
    items = []
    body_match = re.search(r"<spine\b[^>]*>(.*?)</spine>", opf_text, re.IGNORECASE | re.DOTALL)
    if not body_match:
        return items
    for match in re.finditer(r"<itemref\b[^>]*>", body_match.group(1), re.IGNORECASE):
        raw = match.group(0)
        items.append({"raw": raw, "idref": _attr(raw, "idref")})
    return items


def _spine_toc(opf_text):
    match = re.search(r"<spine\b[^>]*>", opf_text, re.IGNORECASE | re.DOTALL)
    if not match:
        return ""
    return _attr(match.group(0), "toc")


def _parse_guide(opf_text):
    items = []
    body_match = re.search(r"<guide\b[^>]*>(.*?)</guide>", opf_text, re.IGNORECASE | re.DOTALL)
    if not body_match:
        return items
    for match in re.finditer(r"<reference\b[^>]*>", body_match.group(1), re.IGNORECASE):
        raw = match.group(0)
        items.append({"raw": raw, "href": _attr(raw, "href")})
    return items


def _parse_metadata(opf_text):
    def pick(pattern):
        match = re.search(pattern, opf_text, re.IGNORECASE | re.DOTALL)
        if not match:
            return ""
        return html.unescape(re.sub(r"<[^>]+>", "", match.group(1))).strip()

    return {
        "title": pick(r"<dc:title\b[^>]*>(.*?)</dc:title>"),
        "authors": [
            html.unescape(re.sub(r"<[^>]+>", "", value)).strip()
            for value in re.findall(r"<dc:creator\b[^>]*>(.*?)</dc:creator>", opf_text, re.IGNORECASE | re.DOTALL)
        ],
        "language": pick(r"<dc:language\b[^>]*>(.*?)</dc:language>"),
    }


def _has_fixed_layout(opf_text):
    patterns = (
        r"<meta\b[^>]*\bproperty\s*=\s*[\"']rendition:layout[\"'][^>]*>\s*pre-paginated\s*<",
        r"<meta\b[^>]*\bproperty\s*=\s*[\"']rendition:layout[\"'][^>]*\bcontent\s*=\s*[\"']pre-paginated[\"']",
        r"<meta\b[^>]*\bname\s*=\s*[\"'](?:rendition:layout|fixed-layout)[\"'][^>]*\bcontent\s*=\s*[\"'](?:pre-paginated|true)[\"']",
        r"<item\b[^>]*\bproperties\s*=\s*[\"'][^\"']*rendition:layout-pre-paginated[^\"']*[\"']",
    )
    return any(re.search(pattern, opf_text, re.IGNORECASE | re.DOTALL) for pattern in patterns)


def _font_manifest_paths(entries):
    """返回 OPF 路径以及 manifest 中 media-type 为 font/* 的容器内资源路径集合。"""
    ci_map = _ci_map(entries)
    container_real = _find_entry(entries, ci_map, "META-INF/container.xml")
    if not container_real:
        return None, set()
    try:
        container_text, _ = decode_entry(entries[container_real])
        opf_path = opf_path_from_container(container_text)
        opf_real = _find_entry(entries, ci_map, opf_path)
        if not opf_real:
            return None, set()
        opf_text, _ = decode_entry(entries[opf_real])
    except Exception:
        return None, set()
    font_paths = set()
    for item in _parse_manifest(opf_text):
        if not str(item.get("media_type") or "").startswith("font/"):
            continue
        href = str(item.get("href") or "")
        if not href or EXTERNAL_SCHEME_RE.match(href):
            continue
        resolved = _join_path(opf_real, href)
        if resolved:
            font_paths.add(_lower_path(resolved))
    return opf_real, font_paths


def _is_font_cipher_target(uri, opf_path=None, font_manifest_paths=None):
    """CipherReference 目标必须明确是字体文件（字体扩展名或 manifest font/*）。"""
    raw = str(uri or "").strip()
    if not raw or EXTERNAL_SCHEME_RE.match(raw):
        return False
    target = raw.split("#", 1)[0].split("?", 1)[0]
    target = urllib.parse.unquote(target).strip().replace("\\", "/")
    if not target:
        return False
    normalized = posixpath.normpath(target.lstrip("/") if target.startswith("/") else target)
    if normalized in (".", "..") or normalized.startswith("../"):
        return False
    candidates = {_lower_path(normalized)}
    if opf_path:
        joined = _join_path(opf_path, raw)
        if joined:
            candidates.add(_lower_path(joined))
    for candidate in candidates:
        if posixpath.splitext(candidate)[1].lower() in FONT_FILE_EXTENSIONS:
            return True
        if font_manifest_paths and candidate in font_manifest_paths:
            return True
    return False


def _is_encrypted(entries):
    """区分内容加密/DRM 与仅做字体混淆（IDPF/Adobe）的 encryption.xml。"""
    encryption_real = None
    for name in entries:
        lowered = _lower_path(name)
        if lowered == "meta-inf/rights.xml":
            return True
        if lowered == "meta-inf/encryption.xml":
            encryption_real = name
    if not encryption_real:
        return False
    try:
        root = ET.fromstring(entries[encryption_real])
    except (ET.ParseError, ValueError, LookupError):
        # 无法解析时保守拒绝，避免把真正加密内容当作字体混淆处理。
        return True
    encrypted_data = [node for node in root.iter() if node.tag.split("}")[-1] == "EncryptedData"]
    if not encrypted_data:
        return True
    opf_path, font_manifest_paths = _font_manifest_paths(entries)
    all_methods = [node for node in root.iter() if node.tag.split("}")[-1] == "EncryptionMethod"]
    seen_methods = 0
    for data in encrypted_data:
        methods = []
        cipher_references = []
        for node in data.iter():
            tag_name = node.tag.split("}")[-1]
            if tag_name == "EncryptionMethod":
                algorithm = (node.attrib.get("Algorithm") or node.attrib.get("algorithm") or "").strip()
                methods.append(algorithm)
            elif tag_name == "CipherReference":
                uri = (node.attrib.get("URI") or node.attrib.get("uri") or "").strip()
                cipher_references.append(uri)
        seen_methods += len(methods)
        if not methods or not cipher_references:
            return True
        if any(not algorithm or algorithm not in FONT_OBFUSCATION_ALGORITHMS for algorithm in methods):
            return True
        if any(not _is_font_cipher_target(uri, opf_path, font_manifest_paths) for uri in cipher_references):
            return True
    if seen_methods != len(all_methods):
        return True
    return False


def _is_text_path(path):
    return posixpath.splitext(path)[1].lower() in TEXT_EXTENSIONS


def _is_registerable(path):
    return posixpath.splitext(path)[1].lower() in RESOURCE_MEDIA_TYPES


def _is_content_document(path):
    return posixpath.splitext(path)[1].lower() in CONTENT_DOCUMENT_EXTENSIONS


def _has_scripts(entries, text_map):
    """是否存在脚本文件或内嵌脚本：动态拼接的资源路径无法静态穷尽，清理需保守。"""
    for path in entries:
        if _is_junk(path):
            continue
        ext = posixpath.splitext(path)[1].lower()
        if ext == ".js":
            return True
        if ext in CONTENT_DOCUMENT_EXTENSIONS or ext == ".svg":
            text = text_map.get(path, ("", ""))[0]
            if re.search(r"<script\b", text, re.IGNORECASE):
                return True
    return False


def _is_junk(path):
    normalized = str(path or "").replace("\\", "/")
    lowered = normalized.lower()
    if lowered.startswith("__macosx/") or "/__macosx/" in lowered:
        return True
    name = posixpath.basename(lowered)
    if name in JUNK_NAMES or name.startswith("._"):
        return True
    return any(name.endswith(suffix) for suffix in JUNK_SUFFIXES)


def _decode_text_entries(entries):
    """解码全部文本条目；返回 {path: (text, encoding)}。只对需要判断的文本解码，不修改 entries。"""
    decoded = {}
    for path, data in entries.items():
        if not _is_text_path(path):
            continue
        text, encoding = decode_entry(data)
        decoded[path] = (text, encoding)
    return decoded


def _needs_utf8(path, data, encoding):
    ext = posixpath.splitext(path)[1].lower()
    if encoding not in ("utf-8", "ascii"):
        return True
    if data.startswith((b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")):
        return True
    if ext in (".xml", ".opf", ".ncx", ".xhtml", ".html", ".htm", ".svg"):
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return True
        match = XML_DECL_ENCODING_RE.search(text)
        if match and match.group(1).strip().lower().replace("_", "-") not in ("utf-8", "utf8"):
            return True
    elif ext == ".css":
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            return True
        match = CSS_CHARSET_RE.match(text)
        if match and "utf-8" not in match.group(0).lower() and "utf8" not in match.group(0).lower():
            return True
    return False


def _ensure_utf8_text(path, text):
    """把已解码文本统一为 UTF-8：同步改写 XML 声明、meta charset 与 CSS @charset。"""
    ext = posixpath.splitext(path)[1].lower()
    text = text.lstrip("\ufeff")
    if ext in (".xml", ".opf", ".ncx", ".xhtml", ".html", ".htm", ".svg"):
        text = set_xml_encoding(text, "utf-8")
    if ext in (".xhtml", ".html", ".htm"):
        if META_CHARSET_RE.search(text):
            text = META_CHARSET_RE.sub(lambda m: m.group(1) + "utf-8" + m.group(3), text)
        elif META_CONTENT_TYPE_RE.search(text):
            text = META_CONTENT_TYPE_RE.sub(lambda m: m.group(1) + "utf-8", text)
        else:
            text = HEAD_OPEN_RE.sub(lambda m: m.group(0) + '<meta charset="utf-8"/>', text, count=1)
    elif ext == ".css":
        if CSS_CHARSET_RE.match(text):
            text = CSS_CHARSET_RE.sub('@charset "utf-8";', text, count=1)
        elif text.strip():
            text = '@charset "utf-8";\n' + text
    return text


def _add_reference(found, path, href, entries, ci_map):
    if not href:
        return
    _, real = _resolve(path, href, entries, ci_map)
    if real and real not in found:
        found.append(real)


def _extract_url_references(found, path, text, entries, ci_map):
    """提取 CSS url(...) 与 @import 引用（适用于 .css 文件、<style> 块与内联 style 属性）。"""
    for match in re.finditer(r"url\(\s*(?:\"([^\"]*)\"|'([^']*)'|([^)\s]+))\s*\)", text, re.IGNORECASE):
        _add_reference(found, path, match.group(1) or match.group(2) or match.group(3), entries, ci_map)
    for match in re.finditer(r"@import\s+(?:url\(\s*)?(?:\"([^\"]*)\"|'([^']*)')", text, re.IGNORECASE):
        _add_reference(found, path, match.group(1) or match.group(2), entries, ci_map)


def _text_references(path, text, entries, ci_map):
    """提取一个文本条目中引用的当前 zip 内实际存在条目（相对路径归一化）。"""
    found = []
    ext = posixpath.splitext(path)[1].lower()
    if ext in (".xhtml", ".html", ".htm", ".svg", ".xml", ".ncx"):
        for match in re.finditer(
            r"\b(?:href|src|xlink:href|poster|data)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')", text, re.IGNORECASE
        ):
            href = match.group(1) if match.group(1) is not None else match.group(2)
            _add_reference(found, path, href, entries, ci_map)
        # srcset：逗号分隔的多个候选地址（"url 1x, url 2x"）。
        for match in re.finditer(r"\bsrcset\s*=\s*(?:\"([^\"]*)\"|'([^']*)')", text, re.IGNORECASE):
            value = match.group(1) if match.group(1) is not None else match.group(2)
            for candidate in value.split(","):
                candidate = candidate.strip()
                if candidate:
                    _add_reference(found, path, candidate.split()[0], entries, ci_map)
        # 内联 style、<style> 块中的 url()/@import（覆盖 XHTML/SVG 内嵌样式）。
        _extract_url_references(found, path, text, entries, ci_map)
    if ext == ".css":
        _extract_url_references(found, path, text, entries, ci_map)
    if ext == ".js":
        # 脚本拼接的资源无法完整静态解析；至少保留所有以字符串字面量出现的已有条目引用。
        for match in re.finditer(r"[\"']([^\"'\s<>]{1,512})[\"']", text):
            _add_reference(found, path, match.group(1), entries, ci_map)
    return found


def _broken_toc_links(entries, text_map, ci_map, manifest_items, opf_path, spine_items):
    """返回 TOC / 导航 / guide 中的失效链接列表。"""
    broken = []
    for item in manifest_items:
        if item["media_type"] == NCX_MEDIA_TYPE or posixpath.splitext(item["href"])[1].lower() == ".ncx":
            ncx_real = _find_entry(entries, ci_map, _join_path(opf_path, item["href"]))
            if not ncx_real or ncx_real not in text_map:
                continue
            text = text_map[ncx_real][0]
            for match in re.finditer(r"<content\b[^>]*>", text, re.IGNORECASE):
                src = _attr(match.group(0), "src")
                if not src:
                    continue
                _, real = _resolve(ncx_real, src, entries, ci_map)
                if real is None:
                    # 跳过外部链接和纯锚点；其余相对路径找不到条目视为失效。
                    if _join_path(ncx_real, src) is not None:
                        broken.append(
                            {
                                "code": "broken_toc",
                                "path": ncx_real,
                                "target": src,
                                "message": "目录链接指向不存在的文件：%s" % src,
                            }
                        )
        if "nav" in item["properties"]:
            nav_real = _find_entry(entries, ci_map, _join_path(opf_path, item["href"]))
            if not nav_real or nav_real not in text_map:
                continue
            text = text_map[nav_real][0]
            for match in re.finditer(r"<a\b[^>]*>", text, re.IGNORECASE):
                href = _attr(match.group(0), "href")
                if not href or href.startswith("#") or EXTERNAL_SCHEME_RE.match(href):
                    continue
                _, real = _resolve(nav_real, href, entries, ci_map)
                if real is None and _join_path(nav_real, href) is not None:
                    broken.append(
                        {
                            "code": "broken_toc",
                            "path": nav_real,
                            "target": href,
                            "message": "导航目录链接指向不存在的文件：%s" % href,
                        }
                    )
    for guide in _parse_guide(text_map.get(opf_path, ("", ""))[0]):
        href = guide["href"]
        if not href or href.startswith("#") or EXTERNAL_SCHEME_RE.match(href):
            continue
        _, real = _resolve(opf_path, href, entries, ci_map)
        if real is None and _join_path(opf_path, href) is not None:
            broken.append(
                {
                    "code": "broken_toc",
                    "path": opf_path,
                    "target": href,
                    "message": "guide 目录引用指向不存在的文件：%s" % href,
                }
            )
    return broken


def _analyze_entries(entries):
    """分析 entries，返回 (report, plan)。report 可直接作为检测结果返回。"""
    ci_map = _ci_map(entries)
    issues = []
    counts = {
        "broken_toc_links": 0,
        "missing_manifest_entries": 0,
        "missing_resources": 0,
        "unreferenced_resources": 0,
        "junk_files": 0,
        "non_utf8_files": 0,
        "total_issues": 0,
    }
    report = {
        "ok": False,
        "rejected": False,
        "reject_code": "",
        "message": "",
        "issues": issues,
        "counts": counts,
        "metadata": {"title": "", "authors": [], "language": ""},
        "needs_reconvert": False,
        "can_repair": False,
        "repaired": False,
        "stats": {},
    }
    plan = {
        "opf_path": None,
        "manifest_items": [],
        "spine_items": [],
        "missing_manifest_paths": [],
        "dangling_items": [],
        "unreferenced_paths": [],
        "junk_paths": [],
        "ncx_paths": [],
        "nav_paths": [],
        "broken_guide_raw": [],
        "broken_toc_entries": [],
        "dangling_spine_toc": False,
        "text_map": {},
    }

    if _is_encrypted(entries):
        report.update(
            rejected=True,
            reject_code="encrypted",
            message="加密 EPUB（包含内容加密或 DRM 权限文件）不支持修复",
        )
        issues.append({"code": "encrypted", "path": "META-INF/encryption.xml", "message": report["message"]})
        counts["total_issues"] = len(issues)
        return report, plan

    container_real = _find_entry(entries, ci_map, "META-INF/container.xml")
    if not container_real:
        report["needs_reconvert"] = True
        report["message"] = "缺少 META-INF/container.xml，EPUB 结构损坏严重"
        issues.append({"code": "missing_container", "path": "META-INF/container.xml", "message": report["message"]})
        counts["total_issues"] = len(issues)
        return report, plan

    container_text, _ = decode_entry(entries[container_real])
    opf_path = opf_path_from_container(container_text)
    opf_real = _find_entry(entries, ci_map, opf_path)
    if not opf_real:
        report["needs_reconvert"] = True
        report["message"] = "container.xml 指向的 OPF 文件不存在：%s" % (opf_path or "（空）")
        issues.append({"code": "missing_opf", "path": opf_path or "", "message": report["message"]})
        counts["total_issues"] = len(issues)
        return report, plan

    opf_text, _ = decode_entry(entries[opf_real])
    report["metadata"] = _parse_metadata(opf_text)
    if _has_fixed_layout(opf_text):
        report.update(
            rejected=True,
            reject_code="fixed_layout",
            message="固定版式 EPUB（fixed-layout / pre-paginated）不支持自动修复",
        )
        issues.append({"code": "fixed_layout", "path": opf_real, "message": report["message"]})
        counts["total_issues"] = len(issues)
        return report, plan

    if "mimetype" not in entries or entries.get("mimetype", b"").strip() != b"application/epub+zip":
        issues.append({"code": "mimetype", "path": "mimetype", "message": "mimetype 缺失或不规范"})

    text_map = _decode_text_entries(entries)
    plan["text_map"] = text_map
    plan["opf_path"] = opf_real
    for path, (text, encoding) in text_map.items():
        if _needs_utf8(path, entries[path], encoding):
            counts["non_utf8_files"] += 1
            issues.append({"code": "encoding", "path": path, "message": "文本条目不是 UTF-8 编码：%s" % path})

    manifest_items = _parse_manifest(opf_text)
    spine_items = _parse_spine(opf_text)
    plan["manifest_items"] = manifest_items
    plan["spine_items"] = spine_items
    severe_messages = []
    if not manifest_items:
        manifest_message = "OPF 缺少 manifest 或 manifest 为空，无法确认正文结构"
        severe_messages.append(manifest_message)
        issues.append({"code": "missing_manifest", "path": opf_real, "message": manifest_message})
    if not spine_items:
        spine_message = "OPF 缺少 spine 或 spine 为空，无法确认正文顺序"
        severe_messages.append(spine_message)
        issues.append({"code": "missing_spine", "path": opf_real, "message": spine_message})
    if severe_messages:
        report["needs_reconvert"] = True
        if not report.get("message"):
            report["message"] = "；".join(severe_messages)
    spine_toc = _spine_toc(opf_text)
    manifest_real_paths = set()
    manifest_ids = set()
    dangling_ids = set()
    for item in manifest_items:
        if item["id"]:
            manifest_ids.add(item["id"])
        if not item["href"] or EXTERNAL_SCHEME_RE.match(item["href"]):
            continue
        expected = _join_path(opf_real, item["href"])
        real = _find_entry(entries, ci_map, expected)
        if real:
            manifest_real_paths.add(real)
        else:
            dangling_ids.add(item["id"])
            plan["dangling_items"].append(item)
            counts["missing_resources"] += 1
            issues.append(
                {
                    "code": "missing_resource",
                    "path": expected or item["href"],
                    "message": "manifest 条目指向不存在的文件：%s" % item["href"],
                }
            )
    if spine_toc and (spine_toc not in manifest_ids or spine_toc in dangling_ids):
        plan["dangling_spine_toc"] = True
        issues.append(
            {
                "code": "broken_spine_toc",
                "path": opf_real,
                "message": "spine 的 toc 属性指向不存在的 manifest 条目：%s" % spine_toc,
            }
        )
    for itemref in spine_items:
        if itemref["idref"] not in manifest_ids:
            report["needs_reconvert"] = True
            issues.append(
                {
                    "code": "broken_spine",
                    "path": opf_real,
                    "message": "spine 引用了不存在的 manifest 条目：%s" % itemref["idref"],
                }
            )
        elif itemref["idref"] in dangling_ids:
            report["needs_reconvert"] = True
            issues.append(
                {
                    "code": "broken_spine",
                    "path": opf_real,
                    "message": "spine 引用的章节文件缺失，无法自动恢复正文：%s" % itemref["idref"],
                }
            )
    for item in manifest_items:
        if item["media_type"] == NCX_MEDIA_TYPE or posixpath.splitext(item["href"])[1].lower() == ".ncx":
            real = _find_entry(entries, ci_map, _join_path(opf_real, item["href"]))
            if real:
                plan["ncx_paths"].append(real)
        if "nav" in item["properties"]:
            real = _find_entry(entries, ci_map, _join_path(opf_real, item["href"]))
            if real:
                plan["nav_paths"].append(real)

    broken_toc = _broken_toc_links(entries, text_map, ci_map, manifest_items, opf_real, spine_items)
    for item in broken_toc:
        counts["broken_toc_links"] += 1
        issues.append(item)
    plan["broken_toc_entries"] = broken_toc
    broken_guide_targets = {item["target"] for item in broken_toc if item["path"] == opf_real}
    for guide in _parse_guide(opf_text):
        if guide["href"] in broken_guide_targets:
            plan["broken_guide_raw"].append(guide["raw"])

    # 从 manifest 与结构文件出发做引用闭包，找到被引用但未登记的资源与完全没有被引用的资源。
    structural = {"mimetype", container_real, opf_real}
    reachable = set(manifest_real_paths) | structural
    queue = [path for path in reachable if path in text_map]
    visited = set()
    while queue:
        source = queue.pop(0)
        if source in visited:
            continue
        visited.add(source)
        for target in _text_references(source, text_map[source][0], entries, ci_map):
            if target in entries:
                reachable.add(target)
                if target in text_map and target not in visited:
                    queue.append(target)

    missing_manifest = []
    for path in sorted(reachable):
        if path in structural or path in manifest_real_paths:
            continue
        if not _is_registerable(path):
            continue
        missing_manifest.append(path)
        counts["missing_manifest_entries"] += 1
        issues.append(
            {"code": "missing_manifest_entry", "path": path, "message": "文件被引用但未登记在 OPF manifest：%s" % path}
        )
    plan["missing_manifest_paths"] = missing_manifest

    has_scripts = _has_scripts(entries, text_map)
    for path in sorted(entries):
        if path in structural:
            continue
        if _is_junk(path):
            plan["junk_paths"].append(path)
            counts["junk_files"] += 1
            issues.append({"code": "junk_file", "path": path, "message": "垃圾文件：%s" % path})
        elif path not in reachable and _is_registerable(path) and not _is_content_document(path) and not has_scripts:
            # 绝不把 .xhtml/.html/.htm 正文文档当作「未引用资源」删除，避免静默丢失章节正文。
            # 含脚本（.js 或内嵌脚本）的 EPUB 可能通过拼接字符串动态引用资源，无法静态穷尽，保守跳过清理。
            plan["unreferenced_paths"].append(path)
            counts["unreferenced_resources"] += 1
            issues.append({"code": "unreferenced_resource", "path": path, "message": "未被引用的资源：%s" % path})

    counts["total_issues"] = len(issues)
    report["can_repair"] = not report["needs_reconvert"]
    report["ok"] = True
    if report["needs_reconvert"]:
        report["message"] = "；".join(severe_messages) if severe_messages else "EPUB 结构损坏严重，无法确认正文结构"
    elif issues:
        report["message"] = "检测到 %d 个结构问题" % len(issues)
    else:
        report["message"] = "EPUB 结构正常"
    report["counts"] = counts
    return report, plan


def inspect_epub(path, entries=None):
    """检测 EPUB 结构，不修改文件。损坏 ZIP 返回带 rejected/reject_code 的报告。"""
    if entries is None:
        try:
            entries = read_zip_entries(path)
        except (zipfile.BadZipFile, OSError) as exc:
            return {
                "ok": False,
                "rejected": True,
                "reject_code": "invalid_zip",
                "message": "不是有效的 EPUB（ZIP 容器损坏或无法读取）：%s" % exc,
                "issues": [{"code": "invalid_zip", "path": "", "message": "ZIP 容器损坏"}],
                "counts": {"total_issues": 1},
                "metadata": {"title": "", "authors": [], "language": ""},
                "needs_reconvert": True,
                "can_repair": False,
                "repaired": False,
                "stats": {},
            }
    report, _ = _analyze_entries(entries)
    return report


def _remove_raw_tag(text, raw):
    if not raw:
        return text, False
    if raw in text:
        return text.replace(raw, "", 1), True
    return text, False


def _next_auto_id(existing_ids):
    index = 1
    while "auto-res-%d" % index in existing_ids:
        index += 1
    return "auto-res-%d" % index


def _add_manifest_items(opf_text, new_tags):
    if not new_tags:
        return opf_text
    block = "\n".join(new_tags)
    match = re.search(r"(<manifest\b[^>]*>)(.*?)(</manifest>)", opf_text, re.IGNORECASE | re.DOTALL)
    if match:
        return opf_text[: match.end(2)] + "\n" + block + "\n" + opf_text[match.end(2) :]
    self_closing = re.search(r"<manifest\b[^>]*/>", opf_text, re.IGNORECASE)
    if self_closing:
        raw = self_closing.group(0)
        replacement = re.sub(r"/>\s*$", ">%s</manifest>" % block, raw)
        return opf_text.replace(raw, replacement, 1)
    insert_at = re.search(r"<spine\b", opf_text, re.IGNORECASE)
    if insert_at:
        return opf_text[: insert_at.start()] + "<manifest>%s</manifest>\n" % block + opf_text[insert_at.start() :]
    close = re.search(r"</package\s*>", opf_text, re.IGNORECASE)
    if close:
        return opf_text[: close.start()] + "<manifest>%s</manifest>\n" % block + opf_text[close.start() :]
    return opf_text


def _repair_opf(opf_text, opf_path, plan, entries, ci_map, stats):
    text = opf_text
    dangling_ids = set()
    for item in plan["dangling_items"]:
        new_text, removed = _remove_raw_tag(text, item["raw"])
        text = new_text
        if removed:
            stats["removed_manifest"] += 1
            dangling_ids.add(item["id"])
    for itemref in plan["spine_items"]:
        if itemref["idref"] in dangling_ids:
            new_text, removed = _remove_raw_tag(text, itemref["raw"])
            text = new_text
    if plan.get("dangling_spine_toc"):
        new_text = re.sub(
            r"<spine\b[^>]*>",
            lambda match: re.sub(r"\s+toc\s*=\s*(?:\"[^\"]*\"|'[^']*')", "", match.group(0), count=1, flags=re.IGNORECASE),
            text,
            count=1,
            flags=re.IGNORECASE,
        )
        if new_text != text:
            text = new_text
            stats["fixed_spine_toc"] += 1
    for raw in plan["broken_guide_raw"]:
        new_text, removed = _remove_raw_tag(text, raw)
        text = new_text
        if removed:
            stats["removed_guide"] += 1

    existing_ids = {item["id"] for item in plan["manifest_items"]} - dangling_ids
    new_tags = []
    for path in plan["missing_manifest_paths"]:
        ext = posixpath.splitext(path)[1].lower()
        media_type = RESOURCE_MEDIA_TYPES.get(ext)
        if not media_type:
            continue
        rel_href = posixpath.relpath(path, posixpath.dirname(opf_path) or ".")
        href = html.escape(rel_href, quote=True)
        item_id = _next_auto_id(existing_ids)
        existing_ids.add(item_id)
        new_tags.append('<item id="%s" href="%s" media-type="%s"/>' % (item_id, href, media_type))
        stats["added_manifest"] += 1
    text = _add_manifest_items(text, new_tags)
    return text


def _repair_ncx(text, base_path, entries, ci_map):
    """移除失效 navPoint 的 content 链接（保留有效目录项），返回 (text, fixed_count)。"""
    fixed = 0

    def broken(src):
        if not src or src.startswith("#") or EXTERNAL_SCHEME_RE.match(src):
            return False
        path = _join_path(base_path, src)
        if path is None:
            return False
        return _find_entry(entries, ci_map, path) is None

    try:
        root = ET.fromstring(text)
        parent_map = {child: parent for parent in root.iter() for child in parent}
        removed_nodes = []
        for node in list(root.iter()):
            if node.tag.split("}")[-1] != "navPoint":
                continue
            for child in list(node):
                if child.tag.split("}")[-1] != "content":
                    continue
                src = child.attrib.get("src", "")
                if broken(src):
                    removed_nodes.append(node)
                    fixed += 1
                break
        for node in removed_nodes:
            parent = parent_map.get(node)
            if parent is not None and node in list(parent):
                parent.remove(node)
        if not fixed:
            return text, 0
        ns_match = re.match(r"\s*\{([^}]+)\}", root.tag)
        if ns_match:
            ET.register_namespace("", ns_match.group(1))
        body = ET.tostring(root, encoding="unicode")
        return '<?xml version="1.0" encoding="utf-8"?>\n' + body, fixed
    except ET.ParseError:
        pattern = re.compile(
            r"<navPoint\b[^>]*>.*?<content\b[^>]*\bsrc\s*=\s*(?:\"([^\"]*)\"|'([^']*)')[^>]*/?>.*?</navPoint>",
            re.IGNORECASE | re.DOTALL,
        )

        def replace(match):
            nonlocal fixed
            src = match.group(1) if match.group(1) is not None else match.group(2)
            if broken(src):
                fixed += 1
                return ""
            return match.group(0)

        return pattern.sub(replace, text), fixed


def _repair_nav(text, base_path, entries, ci_map):
    """把导航目录中指向不存在文件的 <a> 链接退化为纯文本，保留标签文字。"""
    fixed = 0

    def broken(href):
        if not href or href.startswith("#") or EXTERNAL_SCHEME_RE.match(href):
            return False
        path = _join_path(base_path, href)
        if path is None:
            return False
        return _find_entry(entries, ci_map, path) is None

    def replace(match):
        nonlocal fixed
        open_tag = match.group(1)
        href = _attr(open_tag, "href")
        if not broken(href):
            return match.group(0)
        fixed += 1
        return match.group(4)

    pattern = re.compile(r"(<a\b[^>]*\bhref\s*=\s*(?:\"([^\"]*)\"|'([^']*)')[^>]*>)(.*?)</a>", re.IGNORECASE | re.DOTALL)
    return pattern.sub(replace, text), fixed


def _reconvert_with_calibre(src, dst):
    """强制重转兜底：调用 Calibre ebook-convert 重新生成 EPUB。"""
    executable = shutil.which("ebook-convert")
    if not executable:
        raise EpubRepairError("未找到 ebook-convert，无法执行强制重转", code="reconvert_unavailable")
    try:
        completed = subprocess.run(
            [executable, src, dst, "--epub-version", "3"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=300,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise EpubRepairError("强制重转失败：%s" % exc, code="reconvert_failed")
    if completed.returncode != 0 or not os.path.isfile(dst):
        detail = (completed.stderr or b"").decode("utf-8", errors="replace").strip()[-300:]
        raise EpubRepairError("强制重转失败：%s" % (detail or "ebook-convert 未生成输出文件"), code="reconvert_failed")


def repair_epub(src, dst, force_reconvert=False, reconverter=None):
    """修复 EPUB 到 dst，返回修复报告。加密与固定版式 EPUB 始终拒绝（即使启用强制重转）。"""
    report = inspect_epub(src)
    if report.get("reject_code") in ("encrypted", "fixed_layout"):
        raise EpubRepairError(report.get("message") or "该 EPUB 不支持修复", code=report["reject_code"])

    if report.get("rejected") or report.get("needs_reconvert"):
        if not force_reconvert:
            message = report.get("message") or "EPUB 结构损坏严重，无法自动修复"
            if "强制重转" not in message:
                message += "；无法自动修复，可开启强制重转重试"
            raise EpubRepairError(
                message,
                code=report.get("reject_code") or ("needs_reconvert" if report.get("needs_reconvert") else "invalid_zip"),
            )
        converter = reconverter or _reconvert_with_calibre
        try:
            converter(src, dst)
        except EpubRepairError:
            raise
        except Exception as exc:
            raise EpubRepairError("强制重转失败：%s" % exc, code="reconvert_failed") from exc
        if not os.path.isfile(dst):
            raise EpubRepairError("强制重转未生成输出文件", code="reconvert_failed")
        post_check = inspect_epub(dst)
        if post_check.get("rejected") or post_check.get("needs_reconvert"):
            raise EpubRepairError("强制重转后的 EPUB 仍存在严重结构问题", code="repair_incomplete")
        out = dict(report)
        out.update(
            ok=True,
            repaired=True,
            reconverted=True,
            stats={
                "reconverted": 1,
                "removed_junk": 0,
                "removed_unreferenced": 0,
                "added_manifest": 0,
                "removed_manifest": 0,
                "fixed_toc": 0,
                "removed_guide": 0,
                "fixed_spine_toc": 0,
                "converted_encoding": 0,
                "fixed_mimetype": 0,
            },
            issues_before=list(report.get("issues") or []),
            issues_after=list(post_check.get("issues") or []),
            post_check=post_check,
            metadata=post_check.get("metadata") or report.get("metadata") or {},
            message="已强制重转 EPUB",
        )
        return out

    try:
        entries = read_zip_entries(src)
    except (zipfile.BadZipFile, OSError) as exc:
        raise EpubRepairError("无法读取 EPUB：%s" % exc, code="invalid_zip") from exc
    original_content_paths = {path for path in entries if _is_content_document(path) and not _is_junk(path)}

    stats = {
        "removed_junk": 0,
        "removed_unreferenced": 0,
        "added_manifest": 0,
        "removed_manifest": 0,
        "fixed_toc": 0,
        "removed_guide": 0,
        "fixed_spine_toc": 0,
        "converted_encoding": 0,
        "fixed_mimetype": 0,
        "reconverted": 0,
    }
    issues_before = list(report.get("issues") or [])

    for path in list(entries):
        if _is_junk(path):
            entries.pop(path, None)
            stats["removed_junk"] += 1

    for path in list(entries):
        if not _is_text_path(path):
            continue
        text, encoding = decode_entry(entries[path])
        if _needs_utf8(path, entries[path], encoding):
            text = _ensure_utf8_text(path, text)
            entries[path] = text.encode("utf-8")
            stats["converted_encoding"] += 1

    current_report, plan = _analyze_entries(entries)
    if current_report.get("rejected"):
        raise EpubRepairError(
            current_report.get("message") or "EPUB 已被拒绝修复", code=current_report.get("reject_code") or "rejected"
        )
    if current_report.get("needs_reconvert") or not plan.get("opf_path"):
        if not force_reconvert:
            message = current_report.get("message") or "EPUB 结构损坏严重，无法自动修复"
            if "强制重转" not in message:
                message += "；无法自动修复，可开启强制重转重试"
            raise EpubRepairError(message, code="needs_reconvert")
        converter = reconverter or _reconvert_with_calibre
        try:
            converter(src, dst)
        except EpubRepairError:
            raise
        except Exception as exc:
            raise EpubRepairError("强制重转失败：%s" % exc, code="reconvert_failed") from exc
        post_check = inspect_epub(dst)
        if post_check.get("rejected") or post_check.get("needs_reconvert"):
            raise EpubRepairError("强制重转后的 EPUB 仍存在严重结构问题", code="repair_incomplete")
        out = dict(report)
        out.update(
            ok=True,
            repaired=True,
            reconverted=True,
            stats={**stats, "reconverted": 1},
            issues_before=issues_before,
            issues_after=list(post_check.get("issues") or []),
            post_check=post_check,
            metadata=post_check.get("metadata") or report.get("metadata") or {},
            message="已强制重转 EPUB",
        )
        return out

    ci_map = _ci_map(entries)
    opf_path = plan["opf_path"]
    opf_text = entries[opf_path].decode("utf-8")
    opf_text = _repair_opf(opf_text, opf_path, plan, entries, ci_map, stats)
    entries[opf_path] = opf_text.encode("utf-8")

    for ncx_path in plan["ncx_paths"]:
        if ncx_path not in entries:
            continue
        text = entries[ncx_path].decode("utf-8")
        fixed_text, fixed = _repair_ncx(text, ncx_path, entries, ci_map)
        if fixed:
            entries[ncx_path] = fixed_text.encode("utf-8")
            stats["fixed_toc"] += fixed
    for nav_path in plan["nav_paths"]:
        if nav_path not in entries:
            continue
        text = entries[nav_path].decode("utf-8")
        fixed_text, fixed = _repair_nav(text, nav_path, entries, ci_map)
        if fixed:
            entries[nav_path] = fixed_text.encode("utf-8")
            stats["fixed_toc"] += fixed

    for path in plan["unreferenced_paths"]:
        if path in entries:
            entries.pop(path, None)
            stats["removed_unreferenced"] += 1

    if entries.get("mimetype", b"").strip() != b"application/epub+zip":
        entries["mimetype"] = b"application/epub+zip"
        stats["fixed_mimetype"] = 1

    try:
        write_epub_zip(entries, dst)
    except OSError as exc:
        raise EpubRepairError("写入修复后的 EPUB 失败：%s" % exc, code="write_failed") from exc

    post_check = inspect_epub(dst)
    if post_check.get("rejected") or post_check.get("needs_reconvert"):
        raise EpubRepairError("修复后的 EPUB 仍存在严重结构问题", code="repair_incomplete")
    try:
        post_entries = read_zip_entries(dst)
    except (zipfile.BadZipFile, OSError) as exc:
        raise EpubRepairError("无法复核修复后的 EPUB：%s" % exc, code="repair_incomplete") from exc
    after_content = {path for path in post_entries if _is_content_document(path) and not _is_junk(path)}
    if original_content_paths != after_content:
        raise EpubRepairError(
            "修复后的 EPUB 正文文档与原书不一致（%s），已中止交付" % ", ".join(sorted(original_content_paths ^ after_content)),
            code="repair_incomplete",
        )
    before_metadata = report.get("metadata") or {}
    after_metadata = post_check.get("metadata") or {}
    if before_metadata != after_metadata:
        raise EpubRepairError("修复后的 EPUB 元数据与原书不一致，已中止交付", code="repair_incomplete")
    out = dict(report)
    out.update(
        ok=True,
        repaired=True,
        reconverted=False,
        stats=stats,
        issues_before=issues_before,
        issues_after=list(post_check.get("issues") or []),
        post_check=post_check,
        metadata=post_check.get("metadata") or report.get("metadata") or {},
        message="EPUB 结构修复完成，共处理 %d 个问题" % len(issues_before) if issues_before else "EPUB 结构正常，无需修复",
        changed=bool(
            any(value for key, value in stats.items() if key != "reconverted") or plan["ncx_paths"] or plan["nav_paths"]
        ),
    )
    return out


def build_demo_corrupted_epub(path, *, encrypted=False, fixed_layout=False, broken_container=False):
    """构造用于测试的损坏 EPUB（不用于生产；仅测试夹具复用）。"""
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
        if not broken_container:
            zf.writestr(
                "META-INF/container.xml",
                '<?xml version="1.0" encoding="utf-8"?>'
                '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                "</rootfiles></container>",
            )
        if encrypted:
            zf.writestr("META-INF/encryption.xml", b"<encryption/>")
        fixed_meta = '<meta property="rendition:layout">pre-paginated</meta>' if fixed_layout else ""
        opf = (
            '<?xml version="1.0" encoding="gb18030"?>'
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            "<dc:title>测试书</dc:title><dc:creator>测试作者</dc:creator><dc:language>zh</dc:language>"
            "%s</metadata>"
            "<manifest>"
            '<item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="css" href="style.css" media-type="text/css"/>'
            '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
            '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
            '<item id="missing" href="missing.xhtml" media-type="application/xhtml+xml"/>'
            "</manifest>"
            '<spine toc="ncx"><itemref idref="c1"/></spine>'
            '<guide><reference type="text" title="缺失" href="missing.xhtml"/></guide>'
            "</package>"
        ) % fixed_meta
        zf.writestr("OEBPS/content.opf", opf.encode("gb18030"))
        ch1 = (
            '<?xml version="1.0" encoding="gb18030"?>'
            '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>第一章</title></head>'
            "<body><p>第一章 正文内容保持不变</p></body></html>"
        )
        zf.writestr("OEBPS/ch1.xhtml", ch1.encode("gb18030"))
        ch2 = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>第二章</title></head>'
            "<body><p>第二章 正文内容保持不变</p></body></html>"
        )
        zf.writestr("OEBPS/ch2.xhtml", ch2.encode("utf-8"))
        zf.writestr(
            "OEBPS/style.css",
            '@charset "gb18030";\nbody { font-family: serif; }\n'.encode("gb18030"),
        )
        ncx = (
            '<?xml version="1.0" encoding="gb18030"?>'
            '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1"><navMap>'
            '<navPoint id="n1"><navLabel><text>第一章</text></navLabel><content src="ch1.xhtml"/></navPoint>'
            '<navPoint id="n2"><navLabel><text>缺失</text></navLabel><content src="missing.xhtml"/></navPoint>'
            '<navPoint id="n3"><navLabel><text>第二章</text></navLabel><content src="ch2.xhtml"/></navPoint>'
            "</navMap></ncx>"
        )
        zf.writestr("OEBPS/toc.ncx", ncx.encode("gb18030"))
        nav = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>目录</title></head><body>'
            '<nav epub:type="toc" xmlns:epub="http://www.idpf.org/2007/ops"><ol>'
            '<li><a href="ch1.xhtml">第一章</a></li>'
            '<li><a href="missing.xhtml">缺失</a></li>'
            '<li><a href="ch2.xhtml">第二章</a></li>'
            "</ol></nav></body></html>"
        )
        zf.writestr("OEBPS/nav.xhtml", nav.encode("utf-8"))
        zf.writestr("OEBPS/unused.css", b"body { color: red; }\n")
        zf.writestr("__MACOSX/OEBPS/._ch1.xhtml", b"junk")
        zf.writestr("OEBPS/.DS_Store", b"junk")
