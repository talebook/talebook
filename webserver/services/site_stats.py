# -*- coding: UTF-8 -*-
"""站点统计脚本的配置校验与解析。

代码必须是若干 ``<script ...>...</script>`` 片段的拼接（片段之间只允许空白），
最多 10 个。每个脚本元素只允许安全的标签属性，``src`` 只允许 ``http:`` /
``https:`` / 站内相对路径或协议相对路径；脚本内容不能包含任何 HTML/CSS 标签。
"""

import re


MAX_CODE_LENGTH = 10000
MAX_SCRIPT_COUNT = 10

ALLOWED_SCRIPT_TYPES = (
    "",
    "text/javascript",
    "application/javascript",
    "application/ecmascript",
    "text/ecmascript",
    "module",
)
SAFE_SCRIPT_ATTRS = ("async", "defer", "crossorigin", "integrity", "referrerpolicy")
ALLOWED_SRC_SCHEMES = ("http:", "https:")

_SCRIPT_OPEN_RE = re.compile(r"<script\b([^>]*)>")
_SCRIPT_ELEMENT_RE = re.compile(r"<script\b[^>]*>.*?</script>", re.S)
_ATTR_TOKEN_RE = re.compile(r"([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*(?:=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+))?")
_SCHEME_RE = re.compile(r"^([a-zA-Z][a-zA-Z0-9+.\-]*):")
# 脚本内容里不允许出现任何 HTML/CSS 标记。
_FORBIDDEN_INNER_RE = re.compile(r"<!--|<!|<script|<style|<[a-zA-Z]|</[a-zA-Z]")


class SiteStatsError(ValueError):
    """站点统计代码不符合白名单规则。"""


def _parse_attributes(text):
    """解析 ``text`` 中的标签属性；重复属性与非法属性名抛 SiteStatsError。

    属性名不区分大小写，按小写化后再做白名单判断。
    """
    attrs = {}
    for match in _ATTR_TOKEN_RE.finditer(text):
        name = match.group(1)
        if not name:
            continue
        # HTML 属性名不区分大小写，归一化为小写
        name = name.lower()
        if name in attrs:
            raise SiteStatsError("duplicate attribute: %s" % name)
        if match.group(2) is not None:
            value = match.group(2)
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            attrs[name] = value
        else:
            attrs[name] = None
    return attrs


def _parse_script(code, start, end):
    """解析代码片段 [start, end) 对应的一个 script 元素，返回 {attrs, content}。"""
    open_match = _SCRIPT_OPEN_RE.match(code, start)
    if open_match is None:
        raise SiteStatsError("invalid <script> tag")
    attr_text = open_match.group(1)
    inner = code[open_match.end() : end - len("</script>")]
    attrs = _parse_attributes(attr_text)
    for name in attrs:
        if name in SAFE_SCRIPT_ATTRS or name.startswith("data-"):
            continue
        if name not in ("type", "src"):
            raise SiteStatsError("unsupported attribute: %s" % name)
    script_type = attrs.get("type")
    if script_type is not None and script_type not in ALLOWED_SCRIPT_TYPES:
        raise SiteStatsError("unsupported script type: %s" % script_type)
    if "src" in attrs:
        src = attrs["src"]
        # 无值属性（<script src>）解析为 None，按空 src 拒绝，不能对 None 调用 strip()。
        if src is None:
            raise SiteStatsError("empty src")
        src = src.strip()
        if not src:
            raise SiteStatsError("empty src")
        attrs["src"] = src
        scheme_match = _SCHEME_RE.match(src)
        if scheme_match is not None and "%s:" % scheme_match.group(1) not in ALLOWED_SRC_SCHEMES:
            raise SiteStatsError("unsupported src: %s" % src)
    if _FORBIDDEN_INNER_RE.search(inner):
        raise SiteStatsError("script content must not contain HTML or CSS")
    return {"attrs": attrs, "content": inner}


def parse_site_stats_code(code):
    """把代码解析为 script 片段列表；非法输入抛出 SiteStatsError。"""
    if not isinstance(code, str):
        raise SiteStatsError("code must be a string")
    if len(code) > MAX_CODE_LENGTH:
        raise SiteStatsError("code exceeds %d characters" % MAX_CODE_LENGTH)
    matches = list(_SCRIPT_ELEMENT_RE.finditer(code))
    if len(matches) > MAX_SCRIPT_COUNT:
        raise SiteStatsError("too many script tags (max %d)" % MAX_SCRIPT_COUNT)
    scripts = []
    pos = 0
    for match in matches:
        if code[pos : match.start()].strip():
            raise SiteStatsError("only script fragments are allowed")
        scripts.append(_parse_script(code, match.start(), match.end()))
        pos = match.end()
    if code[pos:].strip():
        raise SiteStatsError("only script fragments are allowed")
    return scripts


def normalize_site_stats(enabled, code):
    """校验 enabled/code，返回规范化后的 {"enabled", "code"}。

    代码必须满足白名单规则；关闭时 code 恒为空字符串。
    """
    if type(enabled) is not bool:
        raise SiteStatsError("enabled must be a boolean")
    if not isinstance(code, str):
        raise SiteStatsError("code must be a string")
    parse_site_stats_code(code)
    if not enabled:
        code = ""
    return {"enabled": enabled, "code": code}


def public_site_stats_config(enabled, code):
    """返回公开配置 {enabled, code}。

    关闭时 code 恒为空字符串；即使存储的代码不合法（例如配置被手改），
    宁可不下发脚本，避免前台执行任意内容。
    """
    if not enabled:
        return {"enabled": False, "code": ""}
    if not isinstance(code, str):
        return {"enabled": True, "code": ""}
    try:
        parse_site_stats_code(code)
    except SiteStatsError:
        return {"enabled": True, "code": ""}
    return {"enabled": True, "code": code}
