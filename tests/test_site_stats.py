#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import pytest

from webserver.services import site_stats
from webserver.services.site_stats import SiteStatsError


def test_parse_accepts_single_inline_script_with_safe_type():
    code = '<script type="text/javascript">window.__stats = 1;</script>'
    scripts = site_stats.parse_site_stats_code(code)
    assert len(scripts) == 1
    assert scripts[0]["attrs"]["type"] == "text/javascript"
    assert scripts[0]["content"] == "window.__stats = 1;"


def test_parse_accepts_multiple_scripts_with_only_whitespace_between():
    code = '<script>var a = 1;</script>\n  <script type="application/ecmascript">var b = 2;</script>'
    scripts = site_stats.parse_site_stats_code(code)
    assert [s["content"] for s in scripts] == ["var a = 1;", "var b = 2;"]


def test_parse_allows_safe_attributes_and_data_attributes():
    code = '<script async defer crossorigin integrity referrerpolicy data-x="1">x</script>'
    (script,) = site_stats.parse_site_stats_code(code)
    assert script["attrs"]["async"] is None
    assert script["attrs"]["crossorigin"] is None
    assert script["attrs"]["data-x"] == "1"


def test_parse_allows_allowed_src_values():
    for src in (
        "https://example.com/stats.js",
        "http://example.com/stats.js",
        "/stats.js",
        "stats.js",
        "//example.com/stats.js",
    ):
        code = '<script src="%s"></script>' % src
        (script,) = site_stats.parse_site_stats_code(code)
        assert script["attrs"]["src"] == src


def test_parse_accepts_all_allowed_types():
    for script_type in (
        "",
        "text/javascript",
        "application/javascript",
        "application/ecmascript",
        "text/ecmascript",
        "module",
    ):
        code = '<script type="%s">x</script>' % script_type
        assert len(site_stats.parse_site_stats_code(code)) == 1


def test_parse_accepts_empty_code_and_up_to_max_length():
    assert site_stats.parse_site_stats_code("") == []
    code = "<script>x</script>"
    assert len(site_stats.parse_site_stats_code(" " * (site_stats.MAX_CODE_LENGTH - len(code)) + code)) == 1


def test_parse_rejects_non_string_code():
    for code in (None, 123, ["x"]):
        with pytest.raises(SiteStatsError):
            site_stats.parse_site_stats_code(code)


def test_parse_rejects_code_over_max_length():
    with pytest.raises(SiteStatsError):
        site_stats.parse_site_stats_code("<script>x</script>" + " " * (site_stats.MAX_CODE_LENGTH))


def test_parse_rejects_more_than_max_scripts():
    code = "<script>a</script>" * (site_stats.MAX_SCRIPT_COUNT + 1)
    with pytest.raises(SiteStatsError):
        site_stats.parse_site_stats_code(code)
    code = "<script>a</script>" * site_stats.MAX_SCRIPT_COUNT
    assert len(site_stats.parse_site_stats_code(code)) == site_stats.MAX_SCRIPT_COUNT


def test_parse_rejects_text_outside_script_fragments():
    for code in ("var x;", "<div></div>", "<script>a</script>var x;", "var x;<script>a</script>", "<p>x</p>"):
        with pytest.raises(SiteStatsError):
            site_stats.parse_site_stats_code(code)


def test_parse_rejects_unclosed_script_tag():
    for code in ("<script>var x", '<script src="a">', "<script>"):
        with pytest.raises(SiteStatsError):
            site_stats.parse_site_stats_code(code)


def test_parse_rejects_invalid_script_type():
    for script_type in ("text/html", "module; x", "TEXT/JAVASCRIPT"):
        with pytest.raises(SiteStatsError):
            site_stats.parse_site_stats_code('<script type="%s">x</script>' % script_type)


def test_parse_rejects_unsafe_src():
    for src in (
        "javascript:alert(1)",
        "data:text/javascript,alert(1)",
        "vbscript:msgbox",
        "file:///etc/passwd",
        "ftp://example.com/x.js",
        "javascripts:x",
    ):
        with pytest.raises(SiteStatsError):
            site_stats.parse_site_stats_code('<script src="%s"></script>' % src)


def test_parse_rejects_unsupported_attributes_and_event_handlers():
    for attr in ("onclick", "onload", "class", "id", "style", "srcset", "href"):
        with pytest.raises(SiteStatsError):
            site_stats.parse_site_stats_code('<script %s="x">y</script>' % attr)
    with pytest.raises(SiteStatsError):
        site_stats.parse_site_stats_code('<script type="text/javascript" type="text/javascript">y</script>')
    with pytest.raises(SiteStatsError):
        site_stats.parse_site_stats_code('<script src="a" src="b"></script>')


def test_parse_rejects_html_and_css_inside_script_content():
    for inner in (
        "var x = '<div>';",
        "var x = '</div>';",
        "var x = '<!-- comment -->';",
        "var x = '<script>';",
        "var x = '</script>' + 1;",
    ):
        with pytest.raises(SiteStatsError):
            site_stats.parse_site_stats_code("<script>%s</script>" % inner)


def test_normalize_requires_bool_enabled_and_string_code():
    for enabled in (None, "true", 1, []):
        with pytest.raises(SiteStatsError):
            site_stats.normalize_site_stats(enabled, "")
    for code in (None, 123, ["x"]):
        with pytest.raises(SiteStatsError):
            site_stats.normalize_site_stats(True, code)


def test_normalize_clears_code_when_disabled():
    result = site_stats.normalize_site_stats(False, "<script>x</script>")
    assert result == {"enabled": False, "code": ""}


def test_normalize_keeps_valid_code_when_enabled():
    code = '<script type="text/javascript">x</script>'
    assert site_stats.normalize_site_stats(True, code) == {"enabled": True, "code": code}


def test_normalize_rejects_invalid_code_even_when_disabled():
    with pytest.raises(SiteStatsError):
        site_stats.normalize_site_stats(False, "var x;")


def test_parse_rejects_bad_code_when_disabled_but_structure_still_validated():
    # 关闭时 code 会被清空，但代码结构仍必须合法。
    with pytest.raises(SiteStatsError):
        site_stats.normalize_site_stats(False, "<script>var x</div></script>")


# ---------- QA findings regression: src whitespace bypass ----------


def test_parse_rejects_empty_src():
    r"""\<script src\>（无值）必须被结构化拒绝。

    修复前：attrs["src"] 为 None，调用 .strip() 抛 AttributeError。
    """
    for code in (
        "<script src></script>",
        "<script src ></script>",
        "<script SRC></script>",
        "<script src=></script>",
        "<script src = ></script>",
    ):
        with pytest.raises(SiteStatsError):
            site_stats.parse_site_stats_code(code)


def test_parse_strips_src_before_scheme_check():
    """前导空白包裹的 javascript: src 必须被拒绝。

    修复前：_SCHEME_RE 只匹配开头，`` javascript:`` 不匹配而被当作相对路径放行；
    浏览器会忽略前导空白并按 javascript: 解析。
    """
    for src in (
        " javascript:alert(1)",
        "\tjavascript:alert(1)",
        "\n javascript:alert(1)",
        "   data:text/javascript,alert(1)",
        "  vbscript:msgbox",
    ):
        with pytest.raises(SiteStatsError):
            site_stats.parse_site_stats_code('<script src="%s"></script>' % src)


def test_parse_strips_src_and_rejects_whitespace_only():
    """strip 后为空的 src 必须被拒绝。"""
    for src in (" ", "   ", "\t", "  \n", "\r\n\t "):
        with pytest.raises(SiteStatsError):
            site_stats.parse_site_stats_code('<script src="%s"></script>' % src)


def test_parse_stores_stripped_src_value():
    """合法 src 的前导/尾部空白在校验后被归一化掉。"""
    for raw, expected in (
        ("  https://example.com/stats.js", "https://example.com/stats.js"),
        ("\thttp://example.com/stats.js\n", "http://example.com/stats.js"),
        ("  //example.com/stats.js  ", "//example.com/stats.js"),
        ("  /stats.js ", "/stats.js"),
    ):
        (script,) = site_stats.parse_site_stats_code('<script src="%s"></script>' % raw)
        assert script["attrs"]["src"] == expected


# ---------- QA findings regression: attribute name case normalization ----------


def test_parse_normalizes_attribute_names_to_lowercase():
    """HTML 属性名不区分大小写：大写/混合大小写应被接受并归一化。"""
    (script,) = site_stats.parse_site_stats_code('<script ASYNC DEFER DATA-X="1">x</script>')
    assert "async" in script["attrs"]
    assert "defer" in script["attrs"]
    assert script["attrs"]["data-x"] == "1"
    assert "ASYNC" not in script["attrs"]

    (script,) = site_stats.parse_site_stats_code('<script TYPE="text/javascript">x</script>')
    assert script["attrs"]["type"] == "text/javascript"

    (script,) = site_stats.parse_site_stats_code('<script SRC="https://example.com/a.js"></script>')
    assert script["attrs"]["src"] == "https://example.com/a.js"


def test_parse_rejects_event_handlers_regardless_of_case():
    """事件处理器属性名大小写不影响拒绝。"""
    for attr in ("ONCLICK", "OnLoad", "onError"):
        with pytest.raises(SiteStatsError):
            site_stats.parse_site_stats_code('<script %s="x">y</script>' % attr)


def test_parse_rejects_duplicate_attributes_case_insensitively():
    """同名属性仅大小写不同仍视为重复。"""
    with pytest.raises(SiteStatsError):
        site_stats.parse_site_stats_code('<script src="a" SRC="b"></script>')
    with pytest.raises(SiteStatsError):
        site_stats.parse_site_stats_code('<script TYPE="text/javascript" type="text/javascript">y</script>')


# ---------- QA findings regression: CSP allows injected scripts on main site ----------


def _read_repo_file(relative_path):
    from pathlib import Path

    return (Path(__file__).resolve().parents[1] / relative_path).read_text(encoding="utf-8")


def test_main_site_csp_allows_site_stats_scripts():
    """主站页面 CSP 必须放行 inline（textContent）与 http:/https: 脚本来源。"""
    nuxt = _read_repo_file("app/nuxt.config.ts")
    nginx = _read_repo_file("conf/nginx/talebook.conf")
    for text in (nuxt, nginx):
        assert "script-src 'self' 'unsafe-inline' http: https:" in text


def test_reader_csp_stays_strict():
    """阅读器页面渲染不可信 EPUB 内容，CSP 不应被统计脚本需求放宽。"""
    nuxt = _read_repo_file("app/nuxt.config.ts")
    nginx = _read_repo_file("conf/nginx/talebook.conf")
    strict = "script-src 'self' 'wasm-unsafe-eval';"
    assert strict in nuxt
    assert strict in nginx
    assert "script-src 'self' 'unsafe-inline' http: https:" not in nuxt.split("/readest/**", 1)[1]
