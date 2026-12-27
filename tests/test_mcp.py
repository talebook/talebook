#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Tests for the account-bound MCP tool interface."""

import json
import os
import tempfile
import uuid
from unittest import mock

from tests.test_main import (
    BID_EPUB,
    TestApp,
    get_db,
    temporary_book_scope,
)
from tests.test_main import setUpModule as init
from webserver import loader
from webserver.handlers.base import BaseHandler
from webserver.mcp import tokens
from webserver.models import Annotation, AnnotationSource, McpToken, Reader, ReadingState


def setUpModule():
    init()


def _create_reader(session, username, *, admin=False, permission="", password="mcp-secret-pass"):
    reader = Reader()
    reader.username = username
    reader.name = username
    reader.email = f"{username}@example.test"
    reader.avatar = ""
    reader.admin = admin
    reader.active = True
    reader.permission = permission
    reader.create_time = __import__("datetime").datetime.now()
    reader.update_time = __import__("datetime").datetime.now()
    reader.access_time = __import__("datetime").datetime.now()
    reader.extra = {"kindle_email": ""}
    reader.set_secure_password(password)
    session.add(reader)
    session.commit()
    return reader


class McpTestBase(TestApp):
    @classmethod
    def setUpClass(cls):
        session = get_db()
        suffix = uuid.uuid4().hex[:8]
        cls.reader_ids = []
        cls.admin_id = _create_reader(session, f"mcp_admin_{suffix}", admin=True).id
        cls.reader_id = _create_reader(session, f"mcp_reader_{suffix}").id
        cls.other_id = _create_reader(session, f"mcp_other_{suffix}").id
        cls.reader_ids = [cls.admin_id, cls.reader_id, cls.other_id]
        cls.reader_username = f"mcp_reader_{suffix}"
        cls.reader_password = "mcp-secret-pass"
        session.rollback()

    @classmethod
    def tearDownClass(cls):
        session = get_db()
        cls._cleanup_session(session)
        cls._cleanup_session(session)
        session.query(Reader).filter(Reader.id.in_(cls.reader_ids)).delete(synchronize_session=False)
        session.commit()

    @classmethod
    def _cleanup_session(cls, session):
        cls._delete_reader_data(session, cls.reader_ids)
        session.commit()

    @staticmethod
    def _delete_reader_data(session, reader_ids):
        session.query(McpToken).filter(McpToken.reader_id.in_(reader_ids)).delete(synchronize_session=False)
        session.query(ReadingState).filter(ReadingState.reader_id.in_(reader_ids)).delete(synchronize_session=False)
        annotation_ids = [row[0] for row in session.query(Annotation.id).filter(Annotation.reader_id.in_(reader_ids)).all()]
        if annotation_ids:
            session.query(AnnotationSource).filter(AnnotationSource.annotation_id.in_(annotation_ids)).delete(
                synchronize_session=False
            )
            session.query(Annotation).filter(Annotation.id.in_(annotation_ids)).delete(synchronize_session=False)

    def setUp(self):
        super().setUp()
        session = get_db()
        self._delete_reader_data(session, self.reader_ids)
        session.commit()

    def tearDown(self):
        session = get_db()
        self._delete_reader_data(session, self.reader_ids)
        session.commit()
        super().tearDown()

    def token_for(self, reader_id, *, kind="session", name="test", expires_in_days=None):
        session = get_db()
        reader = session.get(Reader, reader_id)
        raw, token = tokens.create_token(session, reader, kind=kind, name=name, expires_in_days=expires_in_days)
        return raw, token.id

    def rpc(self, token, method, params=None, request_id=1, raw_header=None):
        payload = {"jsonrpc": "2.0", "method": method}
        if request_id is not None:
            payload["id"] = request_id
        if params is not None:
            payload["params"] = params
        headers = {}
        if raw_header is not None:
            headers["Authorization"] = raw_header
        elif token:
            headers["Authorization"] = f"Bearer {token}"
        rsp = self.fetch("/api/mcp", method="POST", headers=headers, body=json.dumps(payload))
        body = json.loads(rsp.body) if rsp.body else None
        return rsp, body

    def call_tool(self, token, name, arguments=None):
        _rsp, body = self.rpc(token, "tools/call", {"name": name, "arguments": arguments or {}})
        self.assertIn("result", body, body)
        return body["result"]

    def assert_tool_ok(self, token, name, arguments=None):
        result = self.call_tool(token, name, arguments)
        if result.get("isError"):
            self.fail(result)
        return result["structuredContent"]

    def assert_tool_error(self, token, name, arguments, code):
        result = self.call_tool(token, name, arguments)
        self.assertTrue(result.get("isError"), result)
        self.assertEqual(result["structuredContent"]["err"], code)
        return result["structuredContent"]


class TestMcpLifecycle(McpTestBase):
    def test_default_switch_hides_entry_and_rejects_all_endpoints(self):
        conf = loader.get_settings()
        self.assertIs(conf.get("AI_ENABLED"), False)
        info = self.json("/api/user/info")
        self.assertIs(info["sys"]["ai_enabled"], False)
        self.assertIs(info["sys"]["mcp_enabled"], False)

        health = self.json("/api/mcp/health")
        self.assertEqual(health["err"], "mcp.disabled")
        self.assertFalse(health["enabled"])

        raw, _token_id = self.token_for(self.admin_id, kind="static")
        rsp, body = self.rpc(raw, "initialize", {"protocolVersion": "2025-06-18"})
        self.assertEqual(rsp.code, 403)
        self.assertEqual(body["err"], "mcp.disabled")

        with mock.patch.object(BaseHandler, "user_id", return_value=self.admin_id):
            created = self.json("/api/mcp/token", method="POST", body=json.dumps({"name": "off"}))
        self.assertEqual(created["err"], "mcp.disabled")

        auth = self.json(
            "/api/mcp/auth",
            method="POST",
            body=json.dumps({"username": self.reader_username, "password": self.reader_password}),
        )
        self.assertEqual(auth["err"], "mcp.disabled")

    def test_enabled_switch_exposes_health_usage_and_flags(self):
        conf = loader.get_settings()
        with mock.patch.dict(conf, {"AI_ENABLED": True}):
            info = self.json("/api/user/info")
            self.assertIs(info["sys"]["ai_enabled"], True)
            self.assertIs(info["sys"]["mcp_enabled"], True)

            health = self.json("/api/mcp/health")
            self.assertEqual(health["err"], "ok")
            self.assertTrue(health["enabled"])
            self.assertGreater(health["tool_count"], 10)

            raw, _ = self.token_for(self.reader_id)
            rsp = self.fetch("/api/mcp/usage", headers={"Authorization": f"Bearer {raw}"})
            self.assertEqual(rsp.code, 200)
            usage = json.loads(rsp.body)
            self.assertEqual(usage["err"], "ok")
            self.assertIn("client_config_example", usage)
            config_text = json.dumps(usage["client_config_example"])
            self.assertIn("<YOUR_MCP_TOKEN>", config_text)
            self.assertNotIn(raw, json.dumps(usage))
            self.assertIn("/api/mcp", usage["endpoint"])

    def test_missing_invalid_expired_and_revoked_tokens_rejected(self):
        conf = loader.get_settings()
        with mock.patch.dict(conf, {"AI_ENABLED": True}):
            rsp, body = self.rpc(None, "initialize", {})
            self.assertEqual(rsp.code, 401)
            self.assertEqual(body["err"], "mcp.unauthorized")

            rsp, body = self.rpc(None, "initialize", {}, raw_header="Bearer tbmcp_not-a-real-token")
            self.assertEqual(rsp.code, 401)
            self.assertEqual(body["err"], "mcp.unauthorized")

            raw, token_id = self.token_for(self.reader_id)
            rsp, body = self.rpc(raw, "initialize", {"protocolVersion": "2025-06-18"})
            self.assertEqual(rsp.code, 200)
            self.assertEqual(body["result"]["serverInfo"]["name"], "talebook-mcp")

            session = get_db()
            token = session.get(McpToken, token_id)
            token.revoked_at = __import__("datetime").datetime.now()
            session.commit()
            rsp, body = self.rpc(raw, "ping", {})
            self.assertEqual(rsp.code, 401)

            raw2, token_id2 = self.token_for(self.reader_id)
            session = get_db()
            token2 = session.get(McpToken, token_id2)
            token2.expires_at = __import__("datetime").datetime.now() - __import__("datetime").timedelta(seconds=1)
            session.commit()
            rsp, body = self.rpc(raw2, "ping", {})
            self.assertEqual(rsp.code, 401)

    def test_token_management_and_permissions(self):
        conf = loader.get_settings()
        with mock.patch.dict(conf, {"AI_ENABLED": True}):
            with mock.patch.object(BaseHandler, "user_id", return_value=self.admin_id):
                created = self.json(
                    "/api/mcp/token",
                    method="POST",
                    body=json.dumps({"kind": "static", "name": "admin-cli"}),
                )
                self.assertEqual(created["err"], "ok")
                self.assertTrue(created["token"].startswith("tbmcp_"))
                self.assertEqual(created["token_info"]["kind"], "static")
                self.assertIsNone(created["token_info"]["expires_at"])
                token_id = created["token_info"]["id"]

                listed = self.json("/api/mcp/token")
                self.assertEqual(listed["err"], "ok")
                self.assertEqual(len(listed["tokens"]), 1)
                self.assertNotIn("token", listed["tokens"][0])
                self.assertNotIn("token_hash", listed["tokens"][0])

                deleted = self.json(f"/api/mcp/token/{token_id}", method="DELETE")
                self.assertEqual(deleted["err"], "ok")
                self.assertTrue(deleted["token_info"]["revoked"])

                rsp, _body = self.rpc(created["token"], "ping", {})
                self.assertEqual(rsp.code, 401)

            with mock.patch.object(BaseHandler, "user_id", return_value=self.reader_id):
                denied = self.json(
                    "/api/mcp/token",
                    method="POST",
                    body=json.dumps({"kind": "static", "name": "reader-static"}),
                )
                self.assertEqual(denied["err"], "permission")

                session_token = self.json(
                    "/api/mcp/token",
                    method="POST",
                    body=json.dumps({"name": "reader-session", "expires_in_days": 7}),
                )
                self.assertEqual(session_token["err"], "ok")
                self.assertEqual(session_token["token_info"]["kind"], "session")
                self.assertIsNotNone(session_token["token_info"]["expires_at"])

                invalid_kind = self.json("/api/mcp/token", method="POST", body=json.dumps({"kind": "forever"}))
                self.assertEqual(invalid_kind["err"], "params.kind.invalid")

                too_long = self.json("/api/mcp/token", method="POST", body=json.dumps({"expires_in_days": 9999}))
                self.assertEqual(too_long["err"], "params.expires_in_days.invalid")

                other_id = self.token_for(self.other_id)[1]
                cannot_revoke_other = self.json(f"/api/mcp/token/{other_id}", method="DELETE")
                self.assertEqual(cannot_revoke_other["err"], "params.token.invalid")

    def test_login_exchange_creates_session_token_without_cookie(self):
        conf = loader.get_settings()
        with mock.patch.dict(conf, {"AI_ENABLED": True}):
            rsp = self.fetch(
                "/api/mcp/auth",
                method="POST",
                body=json.dumps({"username": self.reader_username, "password": self.reader_password}),
            )
            data = json.loads(rsp.body)
            self.assertEqual(data["err"], "ok")
            self.assertEqual(data["token_type"], "Bearer")
            self.assertEqual(data["token_info"]["kind"], "session")
            self.assertIsNotNone(data["token_info"]["expires_at"])
            self.assertEqual(rsp.headers.get_list("Set-Cookie"), [])

            raw = data["token"]
            rsp, body = self.rpc(raw, "initialize", {"protocolVersion": "2025-04-01"})
            self.assertEqual(rsp.code, 200)
            self.assertEqual(body["result"]["protocolVersion"], "2025-06-18")

            wrong = self.json(
                "/api/mcp/auth",
                method="POST",
                body=json.dumps({"username": self.reader_username, "password": "wrong-password"}),
            )
            self.assertEqual(wrong["err"], "params.invalid")

            no_password = self.json("/api/mcp/auth", method="POST", body=json.dumps({"username": self.reader_username}))
            self.assertEqual(no_password["err"], "params.invalid")

            session = get_db()
            reader = session.get(Reader, self.reader_id)
            reader.set_permission("L")
            session.commit()
            try:
                blocked = self.json(
                    "/api/mcp/auth",
                    method="POST",
                    body=json.dumps({"username": self.reader_username, "password": self.reader_password}),
                )
                self.assertEqual(blocked["err"], "permission")
            finally:
                session = get_db()
                reader = session.get(Reader, self.reader_id)
                reader.permission = ""
                session.commit()

    def test_token_and_password_are_redacted_from_logs(self):
        conf = loader.get_settings()
        with mock.patch.dict(conf, {"AI_ENABLED": True}):
            with self.assertLogs(level="INFO") as captured:
                raw, _ = self.token_for(self.reader_id, name="log-check")
                self.rpc(raw, "initialize", {})
                self.rpc(raw, "tools/list", {})
                self.json(
                    "/api/mcp/auth",
                    method="POST",
                    body=json.dumps({"username": self.reader_username, "password": self.reader_password}),
                )
            logs = "\n".join(captured.output)
            self.assertNotIn(raw, logs)
            self.assertNotIn(self.reader_password, logs)

    def test_admin_settings_accepts_boolean_ai_switch(self):
        conf = loader.get_settings()
        with mock.patch.object(BaseHandler, "user_id", return_value=self.admin_id):
            with (
                mock.patch.dict(conf, {"AI_ENABLED": False}),
                tempfile.TemporaryDirectory() as tmpdir,
                mock.patch("webserver.loader.SettingsLoader.set_store_path", return_value=tmpdir),
                mock.patch.dict(conf, nuxt_env_path=os.path.join(tmpdir, ".env")),
            ):
                invalid = self.json("/api/admin/settings", method="POST", body=json.dumps({"AI_ENABLED": "yes"}))
                self.assertEqual(invalid["err"], "params.ai_enabled")
                valid = self.json("/api/admin/settings", method="POST", body=json.dumps({"AI_ENABLED": True}))
                self.assertEqual(valid["err"], "ok")
                self.assertIs(valid["rsp"]["AI_ENABLED"], True)

    def test_rpc_errors_and_validation(self):
        conf = loader.get_settings()
        with mock.patch.dict(conf, {"AI_ENABLED": True}):
            raw, _ = self.token_for(self.reader_id)
            rsp, body = self.rpc(raw, "tools/list", {})
            self.assertEqual(rsp.code, 200)
            names = {tool["name"] for tool in body["result"]["tools"]}
            self.assertTrue(
                {
                    "search_books",
                    "list_categories",
                    "list_books",
                    "get_book_detail",
                    "get_reading_stats",
                    "get_reading_state",
                    "set_reading_state",
                    "set_favorite",
                    "set_shelf",
                    "list_favorites",
                    "list_shelf",
                    "list_reading",
                    "list_read_done",
                    "list_annotations",
                    "lookup_metadata_candidates",
                    "apply_book_metadata",
                    "edit_book",
                    "get_reading_progress",
                    "set_reading_progress",
                }.issubset(names)
            )

            rsp, body = self.rpc(raw, "ping", {})
            self.assertEqual(body["result"], {})

            rsp, body = self.rpc(raw, "unknown/method", {})
            self.assertEqual(body["error"]["code"], -32601)

            rsp, body = self.rpc(raw, "tools/call", {"name": "no_such_tool", "arguments": {}})
            self.assertEqual(body["error"]["code"], -32602)

            rsp, body = self.rpc(raw, "notifications/initialized", request_id=None)
            self.assertEqual(rsp.code, 202)
            self.assertEqual(rsp.body, b"")

            bad = self.fetch("/api/mcp", method="POST", headers={"Authorization": f"Bearer {raw}"}, body="{oops")
            self.assertEqual(bad.code, 400)
            self.assertEqual(json.loads(bad.body)["err"], "mcp.invalid_json")

            batch = self.fetch(
                "/api/mcp",
                method="POST",
                headers={"Authorization": f"Bearer {raw}"},
                body=json.dumps(
                    [
                        {"jsonrpc": "2.0", "id": 11, "method": "ping", "params": {}},
                        {"jsonrpc": "2.0", "method": "notifications/initialized"},
                        {"jsonrpc": "2.0", "id": 12, "method": "tools/list", "params": {}},
                    ]
                ),
            )
            self.assertEqual(batch.code, 200)
            batch_body = json.loads(batch.body)
            self.assertIsInstance(batch_body, list)
            self.assertEqual([item["id"] for item in batch_body], [11, 12])
            self.assertTrue(batch_body[1]["result"]["tools"])

            notify_only = self.fetch(
                "/api/mcp",
                method="POST",
                headers={"Authorization": f"Bearer {raw}"},
                body=json.dumps([{"jsonrpc": "2.0", "method": "notifications/initialized"}]),
            )
            self.assertEqual(notify_only.code, 202)
            self.assertEqual(notify_only.body, b"")


class TestMcpTools(McpTestBase):
    def setUp(self):
        super().setUp()
        self.admin_token, _ = self.token_for(self.admin_id)
        self.reader_token, _ = self.token_for(self.reader_id)
        self.other_token, _ = self.token_for(self.other_id)

    def test_search_browse_and_private_visibility(self):
        token_patch = mock.patch.dict(loader.get_settings(), {"AI_ENABLED": True})
        token_patch.start()
        self.addCleanup(token_patch.stop)

        admin_search = self.assert_tool_ok(self.admin_token, "search_books", {"query": "A", "limit": 100})
        self.assertEqual(admin_search["limit"], 50)
        self.assertLessEqual(len(admin_search["books"]), 50)
        admin_ids = {book["id"] for book in admin_search["books"]}
        self.assertIn(BID_EPUB, admin_ids)

        with temporary_book_scope(BID_EPUB, "private", collector_id=self.reader_id):
            owner = self.assert_tool_ok(self.reader_token, "search_books", {"query": "A"})
            self.assertIn(BID_EPUB, {book["id"] for book in owner["books"]})
            other = self.assert_tool_ok(self.other_token, "search_books", {"query": "A"})
            self.assertNotIn(BID_EPUB, {book["id"] for book in other["books"]})
            admin = self.assert_tool_ok(self.admin_token, "search_books", {"query": "A"})
            self.assertIn(BID_EPUB, {book["id"] for book in admin["books"]})

            admin_detail = self.assert_tool_ok(self.admin_token, "get_book_detail", {"book_id": BID_EPUB})
            self.assertTrue(admin_detail["book"]["files"])
            author = admin_detail["book"]["authors"][0]
            tags = admin_detail["book"].get("tags") or []
            tag = tags[0]

            owner_list = self.assert_tool_ok(self.reader_token, "list_books", {"category": "author", "name": author})
            self.assertIn(BID_EPUB, {book["id"] for book in owner_list["books"]})
            other_list = self.assert_tool_ok(self.other_token, "list_books", {"category": "author", "name": author})
            self.assertNotIn(BID_EPUB, {book["id"] for book in other_list["books"]})

            admin_categories = self.assert_tool_ok(
                self.admin_token, "list_categories", {"category": "tag", "q": tag, "page_size": 1000}
            )
            self.assertEqual(admin_categories["page_size"], 100)
            self.assertEqual(admin_categories["items"][0]["count"], 1)
            reader_categories = self.assert_tool_ok(self.reader_token, "list_categories", {"category": "tag", "q": tag})
            self.assertEqual(reader_categories["items"][0]["count"], 1)
            other_categories = self.assert_tool_ok(self.other_token, "list_categories", {"category": "tag", "q": tag})
            self.assertEqual(other_categories["items"], [])

            self.assert_tool_error(self.other_token, "get_book_detail", {"book_id": BID_EPUB}, "book.not_found")
            self.assert_tool_error(self.other_token, "get_reading_state", {"book_id": BID_EPUB}, "params.book.invalid")
            self.assert_tool_error(
                self.other_token,
                "set_favorite",
                {"book_id": BID_EPUB, "favorite": True},
                "params.book.invalid",
            )

    def test_tool_param_validation(self):
        with mock.patch.dict(loader.get_settings(), {"AI_ENABLED": True}):
            self.assert_tool_error(self.reader_token, "search_books", {}, "params.invalid")
            self.assert_tool_error(self.reader_token, "search_books", {"query": "   "}, "params.invalid")
            self.assert_tool_error(self.reader_token, "get_book_detail", {}, "params.invalid")
            self.assert_tool_error(self.reader_token, "get_book_detail", {"book_id": "abc"}, "params.invalid")
            self.assert_tool_error(self.reader_token, "get_book_detail", {"book_id": True}, "params.invalid")
            self.assert_tool_error(self.reader_token, "list_categories", {"category": "unknown"}, "params.invalid")
            self.assert_tool_error(self.reader_token, "list_books", {"category": "tag", "name": ""}, "params.invalid")
            self.assert_tool_error(
                self.reader_token, "set_favorite", {"book_id": BID_EPUB, "favorite": "yes"}, "params.invalid"
            )
            self.assert_tool_error(
                self.reader_token, "set_reading_state", {"book_id": BID_EPUB, "read_state": 9}, "params.invalid"
            )
            self.assert_tool_error(
                self.reader_token, "list_annotations", {"book_id": BID_EPUB, "scope": "all"}, "params.invalid"
            )

    def test_fail_closed_when_private_owner_unknown(self):
        with mock.patch.dict(loader.get_settings(), {"AI_ENABLED": True}):
            with temporary_book_scope(BID_EPUB, "private", collector_id=None):
                for token in (self.reader_token, self.other_token):
                    self.assert_tool_error(token, "get_book_detail", {"book_id": BID_EPUB}, "book.not_found")
                    self.assert_tool_error(
                        token, "set_reading_state", {"book_id": BID_EPUB, "read_state": 1}, "params.book.invalid"
                    )
                    self.assert_tool_error(token, "list_annotations", {"book_id": BID_EPUB}, "params.book.invalid")
                    self.assert_tool_error(
                        token, "set_reading_progress", {"book_id": BID_EPUB, "progress": {}}, "params.book.invalid"
                    )
                admin_detail = self.assert_tool_ok(self.admin_token, "get_book_detail", {"book_id": BID_EPUB})
                self.assertEqual(admin_detail["err"], "ok")

    def test_reading_state_favorite_shelf_stats_and_lists(self):
        with mock.patch.dict(loader.get_settings(), {"AI_ENABLED": True}):
            state = self.assert_tool_ok(self.reader_token, "get_reading_state", {"book_id": BID_EPUB})
            self.assertEqual(state["read_state"], 0)

            result = self.assert_tool_ok(
                self.reader_token,
                "set_reading_state",
                {"book_id": BID_EPUB, "read_state": 1, "online_read": True},
            )
            self.assertEqual(result["err"], "ok")
            state = self.assert_tool_ok(self.reader_token, "get_reading_state", {"book_id": BID_EPUB})
            self.assertEqual(state["read_state"], 1)
            self.assertEqual(state["online_read"], 1)

            self.assert_tool_ok(self.reader_token, "set_favorite", {"book_id": BID_EPUB, "favorite": True})
            self.assert_tool_ok(self.reader_token, "set_shelf", {"book_id": BID_EPUB, "shelf": True})
            self.assert_tool_ok(
                self.reader_token,
                "set_reading_progress",
                {"book_id": BID_EPUB, "progress": {"cfi": "epubcfi(/6/4!/4/2)", "percentage": 12.5}},
            )
            self.assert_tool_ok(self.reader_token, "set_reading_state", {"book_id": BID_EPUB, "read_state": 2})

            favorites = self.assert_tool_ok(self.reader_token, "list_favorites", {})
            self.assertIn(BID_EPUB, {book["id"] for book in favorites["books"]})
            shelf = self.assert_tool_ok(self.reader_token, "list_shelf", {})
            self.assertIn(BID_EPUB, {book["id"] for book in shelf["books"]})
            reading = self.assert_tool_ok(self.reader_token, "list_reading", {})
            self.assertNotIn(BID_EPUB, {book["id"] for book in reading["books"]})
            done = self.assert_tool_ok(self.reader_token, "list_read_done", {})
            self.assertIn(BID_EPUB, {book["id"] for book in done["books"]})
            stats = self.assert_tool_ok(self.reader_token, "get_reading_stats", {})
            self.assertEqual(stats["stats"]["total_read_done"], 1)
            self.assertIn(BID_EPUB, {book["id"] for book in stats["month_read_done_books"]})

            other_state = self.assert_tool_ok(self.other_token, "get_reading_state", {"book_id": BID_EPUB})
            self.assertEqual(other_state["read_state"], 0)
            other_favorites = self.assert_tool_ok(self.other_token, "list_favorites", {"limit": 1000})
            self.assertEqual(other_favorites["limit"], 100)
            self.assertNotIn(BID_EPUB, {book["id"] for book in other_favorites["books"]})

    def test_annotations_visibility_and_sources_redacted(self):
        from webserver.models import Annotation, AnnotationSource

        session = get_db()
        base = __import__("datetime").datetime(2026, 1, 1)
        other_public = Annotation(
            reader_id=self.other_id,
            book_id=BID_EPUB,
            annotation_type="note",
            client_id="mcp-other-public",
            is_private=False,
            chapter="mcp-chapter",
            content="其他读者的公开评论",
            author_name="other",
            create_time=base,
            update_time=base,
        )
        other_private = Annotation(
            reader_id=self.other_id,
            book_id=BID_EPUB,
            annotation_type="note",
            client_id="mcp-other-private",
            is_private=True,
            chapter="mcp-chapter",
            content="其他读者的私密笔记",
            author_name="other",
            create_time=base,
            update_time=base,
        )
        mine_private = Annotation(
            reader_id=self.reader_id,
            book_id=BID_EPUB,
            annotation_type="highlight",
            client_id="mcp-mine-private",
            is_private=True,
            chapter="mcp-chapter",
            content="我的私密笔记",
            author_name="me",
            create_time=base,
            update_time=base,
        )
        session.add_all([other_public, other_private, mine_private])
        session.commit()
        session.add(
            AnnotationSource(
                annotation_id=other_public.id,
                source_name="weread",
                source_connection_id="conn-1",
                source_annotation_id="remote-1",
            )
        )
        session.add(
            AnnotationSource(
                annotation_id=mine_private.id,
                source_name="weread",
                source_connection_id="conn-2",
                source_annotation_id="remote-2",
            )
        )
        session.commit()

        try:
            with mock.patch.dict(loader.get_settings(), {"AI_ENABLED": True}):
                visible = self.assert_tool_ok(self.reader_token, "list_annotations", {"book_id": BID_EPUB, "limit": 100})
                contents = {item["content"] for item in visible["annotations"]}
                self.assertIn("其他读者的公开评论", contents)
                self.assertIn("我的私密笔记", contents)
                self.assertNotIn("其他读者的私密笔记", contents)
                for item in visible["annotations"]:
                    if item["content"] == "我的私密笔记":
                        self.assertTrue(item["can_edit"])
                        self.assertTrue(item["sources"])
                    elif item["content"] == "其他读者的公开评论":
                        self.assertFalse(item["can_edit"])
                        self.assertNotIn("sources", item)

                public = self.assert_tool_ok(self.reader_token, "list_annotations", {"book_id": BID_EPUB, "scope": "public"})
                public_contents = {item["content"] for item in public["annotations"]}
                self.assertIn("其他读者的公开评论", public_contents)
                self.assertNotIn("我的私密笔记", public_contents)
                self.assertNotIn("其他读者的私密笔记", public_contents)

                mine = self.assert_tool_ok(self.reader_token, "list_annotations", {"book_id": BID_EPUB, "scope": "mine"})
                self.assertEqual({item["content"] for item in mine["annotations"]}, {"我的私密笔记"})

                with temporary_book_scope(BID_EPUB, "private", collector_id=self.other_id):
                    self.assert_tool_error(self.reader_token, "list_annotations", {"book_id": BID_EPUB}, "params.book.invalid")
        finally:
            session = get_db()
            ids = [other_public.id, other_private.id, mine_private.id]
            session.query(AnnotationSource).filter(AnnotationSource.annotation_id.in_(ids)).delete(synchronize_session=False)
            session.query(Annotation).filter(Annotation.id.in_(ids)).delete(synchronize_session=False)
            session.commit()

    def test_progress_requires_active_reader_with_read_permission(self):
        with mock.patch.dict(loader.get_settings(), {"AI_ENABLED": True}):
            for method, error in (("is_active", "user.activation_required"), ("can_read", "user.no_permission")):
                with self.subTest(method=method), mock.patch.object(Reader, method, return_value=False):
                    self.assert_tool_error(self.reader_token, "get_reading_progress", {"book_id": BID_EPUB}, error)
                    self.assert_tool_error(
                        self.reader_token, "set_reading_progress", {"book_id": BID_EPUB, "progress": {}}, error
                    )

    def test_reading_progress_and_payload_limit(self):
        with mock.patch.dict(loader.get_settings(), {"AI_ENABLED": True}):
            saved = self.assert_tool_ok(
                self.reader_token,
                "set_reading_progress",
                {"book_id": BID_EPUB, "progress": {"cfi": "epubcfi(/6/4!/4/2)", "percentage": 42.5}},
            )
            self.assertEqual(saved["progress"]["percentage"], 42.5)
            loaded = self.assert_tool_ok(self.reader_token, "get_reading_progress", {"book_id": BID_EPUB})
            self.assertEqual(loaded["progress"]["cfi"], "epubcfi(/6/4!/4/2)")
            other_loaded = self.assert_tool_ok(self.other_token, "get_reading_progress", {"book_id": BID_EPUB})
            self.assertEqual(other_loaded["progress"], {})

            self.assert_tool_error(
                self.reader_token, "set_reading_progress", {"book_id": BID_EPUB, "progress": "bad"}, "params.invalid"
            )
            self.assert_tool_error(
                self.reader_token,
                "set_reading_progress",
                {"book_id": BID_EPUB, "progress": {"payload": "x" * (9 * 1024)}},
                "params.invalid",
            )

    def test_edit_book_permissions_clear_tags_and_restore(self):
        legacy = self._app.settings["legacy"]
        with mock.patch.dict(loader.get_settings(), {"AI_ENABLED": True}):
            with temporary_book_scope(BID_EPUB, "public", collector_id=self.reader_id):
                with mock.patch("webserver.services.external_index.set_metadata_preserving_external_paths") as save_meta:
                    with mock.patch.object(legacy, "set_tags") as set_tags:
                        denied = self.assert_tool_error(
                            self.other_token, "edit_book", {"book_id": BID_EPUB, "title": "bad"}, "permission"
                        )
                        self.assertEqual(denied["err"], "permission")
                        save_meta.assert_not_called()

                        updated = self.assert_tool_ok(
                            self.reader_token,
                            "edit_book",
                            {"book_id": BID_EPUB, "title": "MCP 编辑测试", "tags": ["mcp-tag"]},
                        )
                        self.assertEqual(updated["err"], "ok")
                        saved_mi = save_meta.call_args.args[3]
                        self.assertEqual(saved_mi.title, "MCP 编辑测试")
                        self.assertEqual(saved_mi.tags, ["mcp-tag"])

                        cleared = self.assert_tool_ok(
                            self.reader_token,
                            "edit_book",
                            {"book_id": BID_EPUB, "tags": "__DELETE__"},
                        )
                        self.assertEqual(cleared["err"], "ok")
                        self.assertEqual(save_meta.call_args.args[3].tags, [])
                        self.assertTrue(set_tags.called)

                        self.assert_tool_error(
                            self.reader_token,
                            "edit_book",
                            {"book_id": BID_EPUB, "aliases": "not-a-list"},
                            "params.aliases.invalid",
                        )
                        self.assert_tool_error(
                            self.reader_token,
                            "edit_book",
                            {"book_id": BID_EPUB, "unknown": "x"},
                            "params.field.invalid",
                        )

                session = get_db()
                reader = session.get(Reader, self.reader_id)
                reader.set_permission("E")
                session.commit()
                try:
                    self.assert_tool_error(self.reader_token, "edit_book", {"book_id": BID_EPUB, "title": "x"}, "permission")
                finally:
                    session = get_db()
                    reader = session.get(Reader, self.reader_id)
                    reader.permission = ""
                    session.commit()

    def test_metadata_candidates_and_apply_permissions(self):
        candidates = [
            {
                "title": f"候选 {index}",
                "authors": ["作者"],
                "author": "作者",
                "author_sort": "",
                "publisher": "",
                "isbn": "",
                "comments": "简介",
                "cover_url": "",
                "source": "test",
                "website": "",
                "provider_key": "test",
                "provider_value": f"v{index}",
            }
            for index in range(20)
        ]
        with mock.patch.dict(loader.get_settings(), {"AI_ENABLED": True}):
            with mock.patch(
                "webserver.handlers.book.BookRefer._build_search_tasks", return_value={"test": lambda: candidates}
            ):
                result = self.assert_tool_ok(self.reader_token, "lookup_metadata_candidates", {"book_id": BID_EPUB})
                self.assertEqual(result["err"], "ok")
                self.assertLessEqual(len(result["books"]), 5)
                self.assertEqual(result["books"][0]["title"], "候选 0")

                capped = self.assert_tool_ok(
                    self.reader_token, "lookup_metadata_candidates", {"book_id": BID_EPUB, "limit": 999}
                )
                self.assertLessEqual(len(capped["books"]), 10)

            with temporary_book_scope(BID_EPUB, "public", collector_id=self.reader_id):
                denied = self.assert_tool_error(
                    self.other_token,
                    "apply_book_metadata",
                    {"book_id": BID_EPUB, "provider_key": "test", "provider_value": "v1"},
                    "permission",
                )
                self.assertEqual(denied["err"], "permission")

                self.assert_tool_error(
                    self.reader_token,
                    "apply_book_metadata",
                    {
                        "book_id": BID_EPUB,
                        "provider_key": "test",
                        "provider_value": "v1",
                        "only_meta": True,
                        "only_cover": True,
                    },
                    "params.conflict",
                )

                from calibre.ebooks.metadata.book.base import Metadata

                refer_mi = Metadata("新标题", ["新作者"])
                refer_mi.comments = "新简介"
                refer_mi.cover_data = None
                with (
                    mock.patch("webserver.handlers.book.BookRefer.plugin_get_book_meta", return_value=refer_mi),
                    mock.patch("webserver.services.external_index.set_metadata_preserving_external_paths") as save_meta,
                ):
                    applied = self.assert_tool_ok(
                        self.reader_token,
                        "apply_book_metadata",
                        {"book_id": BID_EPUB, "provider_key": "test", "provider_value": "v1"},
                    )
                self.assertEqual(applied["err"], "ok")
                save_meta.assert_called_once()
                saved_mi = save_meta.call_args.args[3]
                self.assertEqual(saved_mi.title, "新标题")

    def test_response_size_cap(self):
        with mock.patch.dict(loader.get_settings(), {"AI_ENABLED": True}):
            from webserver.mcp import protocol

            huge = {"err": "ok", "data": "x" * (protocol.MAX_RESPONSE_BYTES + 100)}
            result = protocol.bounded_tool_result(huge)
            self.assertFalse(result["isError"])
            self.assertLessEqual(len(result["structuredContent"]["data"]), protocol.MAX_STRING_LENGTH + 1)
            self.assertLessEqual(
                protocol.serialized_size({"jsonrpc": "2.0", "id": 1, "result": result}),
                protocol.MAX_RESPONSE_BYTES,
            )

            unstoppable = {
                "err": "ok",
                "items": [{"blob": "汉" * protocol.MAX_STRING_LENGTH} for _ in range(protocol.MAX_COLLECTION_ITEMS)],
            }
            result = protocol.bounded_tool_result(unstoppable)
            self.assertTrue(result["isError"])
            self.assertEqual(result["structuredContent"]["err"], "mcp.response_too_large")
            self.assertLessEqual(
                protocol.serialized_size({"jsonrpc": "2.0", "id": 1, "result": result}),
                protocol.MAX_RESPONSE_BYTES,
            )
