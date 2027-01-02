"""Unit tests for the explicit public site address resolver."""

from types import SimpleNamespace

import pytest

from webserver.site_url import (
    SiteUrlError,
    configured_site_url,
    normalize_site_url,
    resolve_site_url,
)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("", ""),
        ("   ", ""),
        ("https://books.example.com", "https://books.example.com"),
        (" https://books.example.com/ ", "https://books.example.com"),
        ("http://books.example.com:8080///", "http://books.example.com:8080"),
        ("https://books.example.com/team/books/", "https://books.example.com/team/books"),
        ("HTTPS://books.example.com/", "https://books.example.com"),
        ("http://[::1]:8080/", "http://[::1]:8080"),
    ],
)
def test_normalize_site_url_accepts_and_normalizes(value, expected):
    assert normalize_site_url(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        None,
        123,
        ["https://books.example.com"],
        "books.example.com",
        "//books.example.com",
        "ftp://books.example.com",
        "javascript:alert(1)",
        "file:///etc/passwd",
        "http://user:pw@books.example.com",
        "http://user@books.example.com",
        "https://books.example.com/?a=1",
        "https://books.example.com/?",
        "https://books.example.com/#section",
        "https://books.example.com/#",
        "https://books.example.com:99999",
        "https://books.example.com:abc",
        "http:///missing-host",
        "https://books.example.com/a/../b",
        "https://books.example.com/a//b",
        "https://books.example.com/a\\b",
        "https://exa mple.com",
        "https://books.example.com/\n",
    ],
)
def test_normalize_site_url_rejects_invalid_values(value):
    with pytest.raises(SiteUrlError):
        normalize_site_url(value)


def test_configured_site_url_ignores_invalid_or_empty_config():
    assert configured_site_url({"SITE_URL": ""}) == ""
    assert configured_site_url({"SITE_URL": "not-a-url"}) == ""
    assert configured_site_url({"SITE_URL": "javascript:alert(1)"}) == ""
    assert configured_site_url({}) == ""


def test_configured_site_url_keeps_base_path_without_duplication():
    assert configured_site_url({"SITE_URL": "https://books.example.com/"}, "/team/books") == (
        "https://books.example.com/team/books"
    )
    assert configured_site_url({"SITE_URL": "https://books.example.com/team/books/"}, "/team/books") == (
        "https://books.example.com/team/books"
    )
    assert configured_site_url({"SITE_URL": "https://books.example.com/custom/"}, "/team/books") == (
        "https://books.example.com/custom"
    )


def _request(protocol="http", host="internal:8080", headers=None):
    return SimpleNamespace(protocol=protocol, host=host, headers=headers or {})


def test_resolve_site_url_prefers_explicit_configuration():
    request = _request(headers={"X-Forwarded-Host": "proxy.example.com"})
    assert resolve_site_url({"SITE_URL": "https://books.example.com/"}, request, "") == (
        "https://books.example.com"
    )


def test_resolve_site_url_falls_back_to_request_headers():
    request = _request(protocol="http", host="internal:8080", headers={"X-Forwarded-Host": "books.example.com"})
    assert resolve_site_url({}, request, "") == "http://books.example.com"
    assert resolve_site_url({}, _request(), "") == "http://internal:8080"
    assert resolve_site_url({}, _request(), "/team/books") == "http://internal:8080/team/books"


def test_resolve_site_url_falls_back_when_configured_value_is_invalid():
    request = _request(protocol="https", host="internal:8080")
    assert resolve_site_url({"SITE_URL": "ftp://bad.example.com"}, request, "") == "https://internal:8080"


def test_resolve_site_url_appends_base_path_to_explicit_origin():
    request = _request()
    assert resolve_site_url({"SITE_URL": "https://books.example.com"}, request, "/team/books") == (
        "https://books.example.com/team/books"
    )
