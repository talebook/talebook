#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

"""反爬风险评分服务单元测试（P3）。"""

from types import SimpleNamespace
from unittest import mock

from webserver import loader
from webserver.services import crawl_risk


def make_request(uri, headers=None, query_arguments=None, remote_ip="1.2.3.4"):
    return SimpleNamespace(
        uri=uri,
        path=uri.split("?", 1)[0],
        headers=headers or {},
        remote_ip=remote_ip,
        query_arguments=query_arguments or {},
        arguments={},
        body_arguments={},
    )


def test_is_suspicious_user_agent_detects_automation():
    assert crawl_risk.is_suspicious_user_agent("python-requests/2.31")
    assert crawl_risk.is_suspicious_user_agent("curl/8.0")
    assert crawl_risk.is_suspicious_user_agent("Go-http-client/1.1")
    assert crawl_risk.is_suspicious_user_agent("Scrapy/2.11")
    assert crawl_risk.is_suspicious_user_agent("Mozilla/5.0 (compatible; SEMRushBot/1.0)")
    assert not crawl_risk.is_suspicious_user_agent("Mozilla/5.0 (Windows NT 10.0)")
    assert not crawl_risk.is_suspicious_user_agent(None)


def test_is_exempt_path():
    # 与 webserver 实际路由对应的豁免路径
    for path in (
        "/",
        "/status.json",
        "/favicon.ico",
        "/robots.txt",
        "/static/x.js",
        "/api/admin/users",
        "/api/admin/settings",
        "/api/captcha/config",
        "/opds/catalog",
        "/books/A/B/C",
        "/get/cover/42.jpg",
        "/get/thumb_240_320/42.jpg?size=240x320",
        "/logo/link.png",
        "/api/koreader/progress",
        "/api/kosync/state",
        "/api/welcome",
        "/api/active/alice/code-123",
        "/api/user/sign_in",
        "/api/user/sign_up",
        "/api/user/reset",
        "/api/user/messages",
        "/api/user/info",
        "/auth/login/github/",
        "/auth/complete/github.do",
    ):
        assert crawl_risk.is_exempt_path(path), path
    for path in (
        "/api/user/sign_out",
        "/api/books/list",
        "/search",
        "/api/book/1/comments",
        "/comic/page/2?token=secret",
    ):
        assert not crawl_risk.is_exempt_path(path), path


def test_exempt_paths_extended_from_settings():
    conf = loader.get_settings()
    with mock.patch.dict(conf, {"SECURITY_CRAWL_EXEMPT_PATHS": ["/custom-preview/"]}):
        assert crawl_risk.is_exempt_path("/custom-preview/x")
        snapshot = crawl_risk.exempt_paths_snapshot()
        assert "/custom-preview/" in snapshot["prefixes"]
        assert "/books/" in snapshot["prefixes"]


def test_is_bulk_enumeration_detects_repeated_params():
    request = make_request("/api/books", query_arguments={"id": ["1", "2"]})
    assert crawl_risk.is_bulk_enumeration(request)
    request = make_request("/api/books", query_arguments={"id": ["1"]})
    assert not crawl_risk.is_bulk_enumeration(request)
    request = make_request("/api/books", query_arguments={"book": ["a", "b", "c"]})
    assert crawl_risk.is_bulk_enumeration(request)


def test_score_request_combines_signals():
    crawl_risk.reset_state_for_tests()
    try:
        request = make_request("/api/books", headers={"User-Agent": "python-requests/2.31"}, query_arguments={"id": ["1", "2"]})
        assert crawl_risk.score_request(request) == 6
    finally:
        crawl_risk.reset_state_for_tests()


def test_evaluate_request_exempt_returns_zero_score():
    request = make_request("/api/user/sign_in")
    result = crawl_risk.evaluate_request(request)
    assert result["exempt"] is True
    assert result["score"] == 0
    assert result["signals"] == []


def test_evaluate_request_collects_metrics():
    crawl_risk.reset_state_for_tests()
    try:
        request = make_request("/api/books", headers={"User-Agent": "python-requests/2.31"})
        result = crawl_risk.evaluate_request(request)
        assert result["exempt"] is False
        assert result["score"] == 3
        assert result["signals"] == ["suspicious_user_agent"]
        metrics = crawl_risk.risk_metrics()
        assert metrics.get("suspicious_user_agent", 0) >= 1
        assert metrics.get("risky", 0) >= 1
    finally:
        crawl_risk.reset_state_for_tests()


def test_ip_counter_is_bounded():
    crawl_risk.reset_state_for_tests()
    original = crawl_risk.IP_COUNTER_MAX_ENTRIES
    crawl_risk.IP_COUNTER_MAX_ENTRIES = 5
    try:
        for i in range(10):
            crawl_risk.note_ip_request(f"10.0.0.{i}")
        assert len(crawl_risk._ip_request_times) <= 6
    finally:
        crawl_risk.IP_COUNTER_MAX_ENTRIES = original
        crawl_risk.reset_state_for_tests()


def test_threshold_for_level():
    assert crawl_risk.threshold_for_level("standard") == 3
    assert crawl_risk.threshold_for_level("strict") == 5


def test_get_crawl_config_defaults():
    config = crawl_risk.get_crawl_config()
    assert config["enabled"] is False
    assert config["mode"] in ("monitor", "challenge")
    assert config["level"] in ("standard", "strict")


def test_allowance_payload_binds_ip_fingerprint_and_expires():
    request = make_request("/api/books", remote_ip="1.2.3.4", headers={"X-Talebook-Fingerprint": "client-fp-0001"})
    payload = crawl_risk.make_allowance_payload(request, now=1000)
    assert crawl_risk.allowance_valid(payload, request, now=1010)
    # 过期后失效
    assert not crawl_risk.allowance_valid(payload, request, now=1000 + crawl_risk.CRAWL_ALLOWANCE_TTL + 1)
    # IP 绑定不同则失效
    other = make_request("/api/books", remote_ip="5.6.7.8", headers={"X-Talebook-Fingerprint": "client-fp-0001"})
    assert not crawl_risk.allowance_valid(payload, other, now=1010)
    # 指纹改变则失效
    changed = make_request("/api/books", remote_ip="1.2.3.4", headers={"X-Talebook-Fingerprint": "different-fp"})
    assert not crawl_risk.allowance_valid(payload, changed, now=1010)


def test_ip_threshold_configurable_and_ignores_exempt_polling():
    crawl_risk.reset_state_for_tests()
    conf = loader.get_settings()
    with mock.patch.dict(conf, {"SECURITY_CRAWL_IP_THRESHOLD": 12}):
        assert crawl_risk.get_crawl_config()["ip_threshold"] == 12
        ua = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0)"}
        # 后台轮询接口豁免，不累计 IP 计数
        for _ in range(5):
            crawl_risk.evaluate_request(make_request("/api/user/messages", headers=ua, remote_ip="9.9.9.9"))
        assert crawl_risk.ip_request_count("9.9.9.9") == 0
        for index in range(12):
            result = crawl_risk.evaluate_request(make_request("/api/books/list", headers=ua, remote_ip="9.9.9.9"))
        assert "ip_high_frequency" in result["signals"]
    crawl_risk.reset_state_for_tests()
