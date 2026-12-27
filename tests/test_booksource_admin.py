#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""书源管理接口测试。"""

import datetime
import json
from unittest import mock

from tests.test_booksource_engine import FakeSession, text
from tests.test_main import TestWithAdminUser, get_db
from tests.test_main import setUpModule as init
from webserver import models


def setUpModule():
    init()


CSS_SOURCE = {
    "bookSourceName": "测试源",
    "bookSourceUrl": "http://x.com",
    "bookSourceGroup": "测试",
    "bookSourceType": 0,
    "searchUrl": "/search?key={{key}}",
    "ruleSearch": {
        "bookList": "@css:li.book-item",
        "name": "@css:.book-name a@text",
        "author": "@css:.author@text",
        "bookUrl": "@css:.book-name a@href",
        "coverUrl": "@css:img@src",
    },
    "ruleBookInfo": {"name": "@css:.name@text", "tocUrl": "@css:.toc-link@href"},
    "ruleToc": {"chapterList": "@css:a.chapter", "chapterName": "text", "chapterUrl": "href"},
    "ruleContent": {"content": "@css:#content@text"},
}

JS_SOURCE = {
    "bookSourceName": "JS源",
    "bookSourceUrl": "http://js.com",
    "bookSourceType": 0,
    "searchUrl": "@js:java.ajax('x')",
    "ruleSearch": {"bookList": "@css:li"},
    "ruleContent": {"content": "<js>get()</js>"},
}


class TestBookSourceAdmin(TestWithAdminUser):
    def setUp(self):
        super().setUp()
        session = get_db()
        session.query(models.BookSourceModel).delete()
        session.commit()

    def test_create_and_list(self):
        d = self.json("/api/admin/booksource", method="POST", body=json.dumps({"raw": CSS_SOURCE}))
        self.assertEqual(d["err"], "ok")
        sid = d["id"]

        d = self.json("/api/admin/booksource/list")
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["count"], 1)
        self.assertEqual(d["items"][0]["id"], sid)
        self.assertEqual(d["items"][0]["name"], "测试源")
        self.assertIn("测试", d["groups"])

    def test_cross_page_selection_and_batch_mutations_stay_in_scope(self):
        session = get_db()
        fixtures = []
        for n in range(507):
            fixtures.append(
                models.BookSourceModel(dict(CSS_SOURCE, bookSourceUrl=f"https://source-{n}.example", bookSourceName=f"匹配{n}"))
            )
        nonmatch = models.BookSourceModel(dict(CSS_SOURCE, bookSourceUrl="https://other.example", bookSourceName="其他"))
        disabled = models.BookSourceModel(dict(CSS_SOURCE, bookSourceUrl="https://disabled.example", bookSourceName="匹配停用"))
        disabled.enabled = False
        session.add_all([*fixtures, nonmatch, disabled])
        session.commit()
        ids = [source.id for source in fixtures]
        query = "/api/admin/booksource/list?enabled=true&q=%E5%8C%B9%E9%85%8D"
        page = self.json(query + "&size=50")
        self.assertEqual((len(page["items"]), page["count"]), (50, 507))
        selection = self.json(query + "&selection=ids&page=2&size=50")
        self.assertEqual(selection["ids"], ids)

        # 一个源在确认前离开可用范围，另一条匹配源是选择后才加入的。
        self.json("/api/admin/booksource/toggle", method="POST", body=json.dumps({"id": ids[0], "enabled": False}))
        later = models.BookSourceModel(dict(CSS_SOURCE, bookSourceUrl="https://later.example", bookSourceName="匹配新增"))
        # Reuse the same timestamp to exercise the selected ID boundary when the clock alone cannot distinguish rows.
        later.create_time = datetime.datetime.fromisoformat(selection["selected_before"])
        session.add(later)
        session.commit()
        scope = {
            "enabled": "true",
            "q": "匹配",
            "before": selection["selected_before"],
            "through_id": selection["selected_through_id"],
        }
        response = self.json(
            "/api/admin/booksource/toggle",
            method="POST",
            body=json.dumps({"ids": [*ids, nonmatch.id, disabled.id, later.id], "selection_filter": scope, "enabled": False}),
        )
        self.assertEqual(response["updated"], 506)
        remaining = self.json("/api/admin/booksource/list?enabled=true")
        self.assertEqual({source["id"] for source in remaining["items"]}, {nonmatch.id, later.id})

        # DELETE 使用 JSON 请求体；不把未选中的失效源或可用源一并删除。
        selection = self.json("/api/admin/booksource/list?enabled=false&selection=ids")
        scope = {
            "enabled": "false",
            "q": "",
            "before": selection["selected_before"],
            "through_id": selection["selected_through_id"],
        }
        removed = self.json(
            "/api/admin/booksource",
            method="DELETE",
            allow_nonstandard_methods=True,
            headers={"Content-Type": "application/json"},
            body=json.dumps({"ids": [*ids, nonmatch.id], "selection_filter": scope}),
        )
        self.assertEqual(removed["deleted"], 507)
        remaining = self.json("/api/admin/booksource/list")
        self.assertEqual({source["id"] for source in remaining["items"]}, {nonmatch.id, disabled.id, later.id})

    def test_create_duplicate_url(self):
        self.json("/api/admin/booksource", method="POST", body=json.dumps({"raw": CSS_SOURCE}))
        d = self.json("/api/admin/booksource", method="POST", body=json.dumps({"raw": CSS_SOURCE}))
        self.assertEqual(d["err"], "params.exist")

    def test_export_legado_json_uses_current_state_and_stable_order(self):
        first_id = self.json("/api/admin/booksource", method="POST", body=json.dumps({"raw": CSS_SOURCE}))["id"]
        weighted = dict(CSS_SOURCE, bookSourceName="高权重源", bookSourceUrl="https://weighted.example.com", weight=50)
        self.json("/api/admin/booksource", method="POST", body=json.dumps({"raw": weighted}))
        self.json(
            "/api/admin/booksource/toggle",
            method="POST",
            body=json.dumps({"id": first_id, "enabled": False}),
        )

        d = self.json("/api/admin/booksource/export")

        self.assertEqual(d["err"], "ok")
        self.assertEqual([source["bookSourceName"] for source in d["sources"]], ["高权重源", "测试源"])
        self.assertEqual(d["sources"][0]["ruleSearch"], CSS_SOURCE["ruleSearch"])
        self.assertEqual(d["sources"][0]["weight"], 50)
        self.assertFalse(d["sources"][1]["enabled"])
        self.assertEqual(d["sources"][1]["bookSourceGroup"], "测试")

    @mock.patch("webserver.handlers.booksource_admin.schedule_source_checks")
    @mock.patch("webserver.handlers.booksource_admin.validate_source_raw")
    def test_import_array_queues_checks(self, m_check, m_schedule):
        disabled_pending = dict(CSS_SOURCE, bookSourceName="禁用待检测", bookSourceUrl="http://disabled-pending.com", enabled=False)
        body = json.dumps({"json": json.dumps([CSS_SOURCE, JS_SOURCE, disabled_pending])})
        d = self.json("/api/admin/booksource/import", method="POST", body=body)
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["added"], 3)
        self.assertEqual(d["disabled"], 0)
        self.assertEqual(d["checking"], 3)
        self.assertEqual(len(d["failed"]), 0)
        self.assertFalse(m_check.called)
        self.assertEqual(len(m_schedule.call_args[0][0]), 3)
        items = {i["name"]: i for i in self.json("/api/admin/booksource/list")["items"]}
        self.assertTrue(items["测试源"]["enabled"])
        self.assertTrue(items["JS源"]["enabled"])
        self.assertEqual(items["JS源"]["check_status"], "pending")
        self.assertIn("check-pending", items["JS源"]["check_tags"])
        self.assertTrue(items["禁用待检测"]["enabled"])

        available = {i["name"] for i in self.json("/api/admin/booksource/list?enabled=true")["items"]}
        invalid = {i["name"] for i in self.json("/api/admin/booksource/list?enabled=false")["items"]}
        self.assertIn("禁用待检测", available)
        self.assertNotIn("禁用待检测", invalid)

    @mock.patch("webserver.handlers.booksource_admin.schedule_source_checks")
    def test_import_duplicate_url_skips_without_overwrite(self, m_schedule):
        self.json("/api/admin/booksource/import", method="POST", body=json.dumps({"json": json.dumps([CSS_SOURCE])}))
        m_schedule.reset_mock()
        changed = dict(CSS_SOURCE, bookSourceName="改名后")
        d = self.json(
            "/api/admin/booksource/import",
            method="POST",
            body=json.dumps({"json": json.dumps([changed]), "overwrite": True}),
        )
        self.assertEqual(d["updated"], 0)
        self.assertEqual(d["skipped"], 1)
        self.assertEqual(d["checking"], 0)
        self.assertFalse(m_schedule.called)
        d = self.json("/api/admin/booksource/list")
        self.assertEqual(d["items"][0]["name"], "测试源")

    @mock.patch("webserver.handlers.booksource_admin.schedule_source_checks")
    def test_seed_import(self, m_schedule):
        d = self.json("/api/admin/booksource/seed", method="POST", body="{}")
        self.assertEqual(d["err"], "ok")
        self.assertGreaterEqual(d["added"], 1)
        self.assertGreaterEqual(d["checking"], 1)

    def test_toggle(self):
        sid = self.json("/api/admin/booksource", method="POST", body=json.dumps({"raw": CSS_SOURCE}))["id"]
        d = self.json("/api/admin/booksource/toggle", method="POST", body=json.dumps({"id": sid, "enabled": False}))
        self.assertEqual(d["err"], "ok")
        self.assertFalse(d["enabled"])

    def test_delete(self):
        sid = self.json("/api/admin/booksource", method="POST", body=json.dumps({"raw": CSS_SOURCE}))["id"]
        d = self.json("/api/admin/booksource?id=%d" % sid, method="DELETE")
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["deleted"], 1)
        self.assertEqual(self.json("/api/admin/booksource/list")["count"], 0)

    def _two_sources(self):
        s1 = self.json("/api/admin/booksource", method="POST", body=json.dumps({"raw": CSS_SOURCE}))["id"]
        raw2 = dict(CSS_SOURCE, bookSourceUrl="http://other.example.com/", bookSourceName="源2")
        s2 = self.json("/api/admin/booksource", method="POST", body=json.dumps({"raw": raw2}))["id"]
        return s1, s2

    def test_toggle_batch(self):
        s1, s2 = self._two_sources()
        d = self.json("/api/admin/booksource/toggle", method="POST", body=json.dumps({"ids": [s1, s2], "enabled": False}))
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["updated"], 2)
        items = {i["id"]: i for i in self.json("/api/admin/booksource/list")["items"]}
        self.assertFalse(items[s1]["enabled"])
        self.assertFalse(items[s2]["enabled"])

    def test_delete_batch(self):
        s1, s2 = self._two_sources()
        d = self.json("/api/admin/booksource?ids=%d&ids=%d" % (s1, s2), method="DELETE")
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["deleted"], 2)
        self.assertEqual(self.json("/api/admin/booksource/list")["count"], 0)

    @mock.patch("webserver.services.AsyncService.async_mode", return_value=False)
    @mock.patch("webserver.handlers.booksource_admin.validate_source_raw")
    def test_check_sources_marks_invalid(self, m_check, _m_async):
        def fake_check(raw):
            if raw["bookSourceName"] == "源2":
                return {"ok": False, "status": "dns_failed", "message": "DNS 解析失败", "tags": ["dns-failed"]}
            if raw["bookSourceName"] == "源3":
                return {"ok": False, "status": "ssl_failed", "message": "SSL 校验失败", "tags": ["ssl-failed"]}
            return {"ok": True, "status": "ok", "message": "DNS/SSL 检测通过", "tags": ["dns-ok", "ssl-ok"]}

        m_check.side_effect = fake_check
        self.json("/api/admin/booksource", method="POST", body=json.dumps({"raw": CSS_SOURCE}))
        raw2 = dict(CSS_SOURCE, bookSourceUrl="http://bad-dns.example.com/", bookSourceName="源2")
        raw3 = dict(CSS_SOURCE, bookSourceUrl="https://bad-ssl.example.com/", bookSourceName="源3")
        self.json("/api/admin/booksource", method="POST", body=json.dumps({"raw": raw2}))
        self.json("/api/admin/booksource", method="POST", body=json.dumps({"raw": raw3}))

        d = self.json("/api/admin/booksource/check", method="POST", body="{}")
        self.assertEqual(d["err"], "ok")
        self.assertEqual(d["checked"], 3)
        self.assertEqual(d["checking"], 3)

        available = self.json("/api/admin/booksource/list?enabled=true")
        self.assertEqual(available["count"], 1)
        self.assertEqual(available["items"][0]["name"], "测试源")
        self.assertEqual(available["items"][0]["check_status"], "ok")
        self.assertIn("ssl-ok", available["items"][0]["check_tags"])

        invalid = self.json("/api/admin/booksource/list?enabled=false")
        self.assertEqual(invalid["count"], 2)
        self.assertEqual({i["check_status"] for i in invalid["items"]}, {"dns_failed", "ssl_failed"})

        status = self.json("/api/admin/booksource/check/status")
        self.assertEqual(status["err"], "ok")
        self.assertFalse(status["running"])

    @mock.patch("webserver.services.AsyncService.async_mode", return_value=False)
    @mock.patch("webserver.handlers.booksource_admin.validate_source_raw")
    def test_resume_pending_checks_demotes_dead_sources(self, m_check, _m_async):
        """启动兜底：重排卡在 pending 的书源，死源应被置为 enabled=False。"""
        from webserver.main import _enqueue_pending_booksource_checks
        from tests.test_main import get_db

        alive = dict(CSS_SOURCE, bookSourceName="活源", bookSourceUrl="http://alive.com")
        dead = dict(CSS_SOURCE, bookSourceName="死源", bookSourceUrl="http://dead.com")
        # 用 import 端点导入，并把后台体检 mock 掉，让书源保持 pending（enabled=True 但 last_check_ok=False）
        with mock.patch("webserver.handlers.booksource_admin.schedule_source_checks"):
            body = json.dumps({"json": json.dumps([alive, dead])})
            self.json("/api/admin/booksource/import", method="POST", body=body)

        pending = self.json("/api/admin/booksource/list?enabled=true")
        self.assertEqual(pending["count"], 2)
        self.assertTrue(all(not i["last_check_ok"] for i in pending["items"]))

        def fake_check(raw):
            if raw["bookSourceName"] == "死源":
                return {"ok": False, "status": "connect_failed", "message": "连不上", "tags": []}
            return {"ok": True, "status": "ok", "message": "", "tags": []}

        m_check.side_effect = fake_check

        # 启动兜底：重排 pending 源，真实体检把死源置为 enabled=False
        ids = _enqueue_pending_booksource_checks(get_db())
        self.assertEqual(len(ids), 2)

        available = {i["name"] for i in self.json("/api/admin/booksource/list?enabled=true")["items"]}
        invalid = {i["name"] for i in self.json("/api/admin/booksource/list?enabled=false")["items"]}
        self.assertEqual(available, {"活源"})
        self.assertEqual(invalid, {"死源"})

        # 收敛：活源已通过、死源已禁用，再次重排不应有待检测书源
        self.assertEqual(_enqueue_pending_booksource_checks(get_db()), [])

    def test_list_pagination(self):
        for i in range(3):
            raw = dict(CSS_SOURCE, bookSourceUrl="http://p%d.example.com/" % i, bookSourceName="源%d" % i)
            self.json("/api/admin/booksource", method="POST", body=json.dumps({"raw": raw}))
        d = self.json("/api/admin/booksource/list?page=1&size=2")
        self.assertEqual(d["count"], 3)  # count 为过滤后总数
        self.assertEqual(len(d["items"]), 2)
        self.assertEqual(len(self.json("/api/admin/booksource/list?page=2&size=2")["items"]), 1)

    @mock.patch("webserver.services.booksource.engine.build_session")
    def test_source(self, m_session):
        # 注意：FakeSession 取第一个子串匹配的 key，更具体的路径需放在前面，
        # 否则 /book/1001/toc、/book/1001/c/1 会被 /book/1001 抢先命中。
        m_session.return_value = FakeSession(
            {
                "/c/1": text("content.html"),
                "/toc": text("toc.html"),
                "/book/1001": text("bookinfo.html"),
                "/search": text("search.html"),
            }
        )
        sid = self.json("/api/admin/booksource", method="POST", body=json.dumps({"raw": CSS_SOURCE}))["id"]
        d = self.json("/api/admin/booksource/test", method="POST", body=json.dumps({"id": sid, "key": "剑来"}))
        self.assertEqual(d["err"], "ok")
        self.assertFalse(d["js_skipped"])
        self.assertGreaterEqual(len(d["search"]), 1)
        self.assertEqual(d["search"][0]["name"], "剑来")
        self.assertGreaterEqual(d["toc_count"], 1)
