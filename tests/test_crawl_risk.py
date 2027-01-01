#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

"""反爬风险评分服务单元测试（P3 MVP）。"""

from types import SimpleNamespace

from webserver.services import crawl_risk


def make_request(uri, headers=None, query_arguments=None, remote_ip="1.2.3.4"):
    return SimpleNamespace(
        uri=uri,
        headers=headers or {},
        remote_ip=remote_ip,
        query_arguments=query_arguments or {},
        arguments={},
        body_arguments={},
    )


def test_is_suspicious_user_agent_detects_automation():
    assert crawl_risk.is_suspicious_user_agent("python-requests/2.31")
    assert crawl_risk.is_suspicious_user_agent("curl/8.0")
    assert not crawl_risk.is_suspicious_user_agent("Mozilla/5.0 (Windows NT 10.0)")


def test_is_exempt_path():
    for path in ("/", "/status.json", "/favicon.ico", "/api/user/sign_in", "/api/user/sign_up", "/api/user/reset", "/static/x.js", "/api/admin/users", "/opds/", "/webdav/", "/api/koreader/x"):
        assert crawl_risk.is_exempt_path(path), path
    for path in ("/api/user/messages", "/api/books/list", "/search"):
        assert not crawl_risk.is_exempt_path(path), path


def test_is_bulk_enumeration_detects_repeated_params():
    request = make_request("/api/books", query_arguments={"id": ["1", "2"]})
    assert crawl_risk.is_bulk_enumeration(request)
    request = make_request("/api/books", query_arguments={"id": ["1"]})
    assert not crawl_risk.is_bulk_enumeration(request)
    request = make_request("/api/books", query_arguments={"book": ["a", "b", "c"]})
    assert crawl_risk.is_bulk_enumeration(request)


def test_score_request_combines_signals():
    request = make_request("/api/books", headers={"User-Agent": "python-requests/2.31"}, query_arguments={"id": ["1", "2"]})
    assert crawl_risk.score_request(request) == 6


def test_evaluate_request_exempt_returns_zero_score():
    request = make_request("/api/user/sign_in")
    result = crawl_risk.evaluate_request(request)
    assert result["exempt"] is True
    assert result["score"] == 0
    assert result["signals"] == []


def test_threshold_for_level():
    assert crawl_risk.threshold_for_level("standard") == 3
    assert crawl_risk.threshold_for_level("strict") == 5


def test_get_crawl_config_defaults():
    config = crawl_risk.get_crawl_config()
    assert config["enabled"] is False
    assert config["mode"] in ("monitor", "challenge")
    assert config["level"] in ("standard", "strict")
