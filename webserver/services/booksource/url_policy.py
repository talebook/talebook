#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""客户端提交的书源 URL 策略：必须与所选书源配置同源，阻断认证后 SSRF。"""

import json
import urllib.parse

from webserver.plugins.runtime.safe_http import EndpointPolicyError


_HTTP_SCHEMES = ("http://", "https://")
# 与 AnalyzeUrl 一致：客户端输入不得夹带动态生成 URL 的 JS 规则，否则可绕过同源校验。
_JS_MARKERS = ("@js:", "<js>", "{{js.", "{{java")
_FORBIDDEN_CHARS = frozenset("\\ \t\r\n")


def split_options(rule):
    """拆分 Legado `url,{...json...}`，返回 (url_part, options_suffix)。"""
    text = str(rule or "").strip()
    idx = text.find(",{")
    while idx != -1:
        try:
            options = json.loads(text[idx + 1 :].strip())
        except ValueError:
            options = None
        if isinstance(options, dict):
            return text[:idx].strip(), text[idx:]
        idx = text.find(",{", idx + 1)
    return text, ""


def _origin(url):
    try:
        parsed = urllib.parse.urlsplit(url)
        port = parsed.port
    except ValueError:
        return None
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.hostname:
        return None
    if parsed.username or parsed.password:
        return None
    return scheme, parsed.hostname.rstrip(".").lower(), port or (443 if scheme == "https" else 80)


def _check_text(value):
    if any(ch in _FORBIDDEN_CHARS or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        raise EndpointPolicyError("Book source URL contains unsupported characters")
    lowered = value.lower()
    if any(marker in lowered for marker in _JS_MARKERS):
        raise EndpointPolicyError("Book source URL must not use dynamic URL rules")


def validate_source_url(url, base_url):
    """校验客户端提交的 URL 与书源配置同源，返回保留选项后缀的绝对 URL。

    只接受 http/https、无凭据、无控制字符或反斜杠、未夹带 JS URL 规则，并且
    scheme + hostname + port 与 ``bookSourceUrl`` 一致；相对路径按书源 base 补齐。
    """
    part, suffix = split_options(url)
    if not part:
        raise EndpointPolicyError("Book source URL is missing")
    _check_text(part)
    base, _base_suffix = split_options(base_url)
    expected = _origin(base)
    if expected is None:
        raise EndpointPolicyError("Book source base URL is invalid")
    if part.lower().startswith(_HTTP_SCHEMES):
        resolved = part
    else:
        resolved = urllib.parse.urljoin(base, part)
    actual = _origin(resolved)
    if actual is None:
        raise EndpointPolicyError("Book source URL must be an absolute HTTP(S) URL")
    if actual != expected:
        raise EndpointPolicyError("Book source URL is not on the configured source origin")
    return resolved + suffix
