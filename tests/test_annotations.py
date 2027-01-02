#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import json
import unittest

from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from tests.test_main import BID_EPUB, BID_MOBI, BID_TXT, Q, TestApp, TestWithUserLogin, get_db, temporary_book_scope
from tests.test_main import setUpModule as init
from webserver import models
from webserver.migrate_db import compare_and_migrate
from webserver.plugins.runtime.domains import Annotation as PluginAnnotation
from webserver.plugins.runtime.domains import CheckReport, Page, PushReceipt
from webserver.plugins.runtime.protocol import PROTOCOL_VERSION
from webserver.services.annotation_sync import AnnotationSyncService
from webserver.services.plugin_runtime import PluginRegistry, install_builtin, save_connection


PLUGIN_SETTINGS = {"PLUGIN_SECRET_KEY": "annotation-sync-test-key", "cookie_secret": "unused-cookie-secret"}


def setUpModule():
    init()


class TestAnnotationModelsAndMigration(unittest.TestCase):
    def test_missing_annotation_tables_are_migrated_with_constraints(self):
        engine = create_engine("sqlite://")
        models.Reader.__table__.create(engine)

        self.assertTrue(compare_and_migrate(engine))

        inspector = inspect(engine)
        self.assertIn("annotations", inspector.get_table_names())
        self.assertIn("annotation_sources", inspector.get_table_names())
        self.assertNotIn("book_annotations", inspector.get_table_names())
        self.assertNotIn("chapter_comments", inspector.get_table_names())
        annotation_constraints = {item["name"] for item in inspector.get_unique_constraints("annotations")}
        source_constraints = {item["name"] for item in inspector.get_unique_constraints("annotation_sources")}
        self.assertIn("uq_annotation_client_id", annotation_constraints)
        self.assertIn("uq_annotation_source_connection", source_constraints)
        self.assertIn("uq_annotation_source_identity", source_constraints)

    def test_upgrade_adds_indexes_for_reply_columns(self):
        engine = create_engine("sqlite://")
        models.Base.metadata.create_all(engine)
        with engine.begin() as conn:
            conn.exec_driver_sql("DROP INDEX ix_annotations_root_id")
            conn.exec_driver_sql("DROP INDEX ix_annotations_thread_id")

        self.assertTrue(compare_and_migrate(engine))

        indexes = {item["name"] for item in inspect(engine).get_indexes("annotations")}
        self.assertTrue({"ix_annotations_root_id", "ix_annotations_thread_id"} <= indexes)

    def test_source_identity_is_unique_across_authoritative_annotations(self):
        engine = create_engine("sqlite://")
        models.Base.metadata.create_all(engine)
        session = sessionmaker(bind=engine)()
        session.add(models.Reader(id=1, username="owner"))
        first = models.Annotation(reader_id=1, book_id=1, annotation_type="highlight", client_id="first")
        second = models.Annotation(reader_id=1, book_id=1, annotation_type="note", client_id="second")
        session.add_all([first, second])
        session.flush()
        session.add(
            models.AnnotationSource(
                annotation_id=first.id,
                source_name="weread",
                source_connection_id="conn-1",
                source_annotation_id="same",
            )
        )
        session.commit()
        session.add(
            models.AnnotationSource(
                annotation_id=second.id,
                source_name="weread",
                source_connection_id="conn-1",
                source_annotation_id="same",
            )
        )
        with self.assertRaises(IntegrityError):
            session.commit()
        session.rollback()


class TestAnnotationAuthentication(TestApp):
    def test_annotation_endpoints_require_login(self):
        d = self.json("/api/book/%d/annotations" % BID_EPUB)
        self.assertEqual(d["err"], "user.need_login")

    def test_category_browse_endpoints_require_login(self):
        self.assertEqual(self.json("/api/annotations/categories")["err"], "user.need_login")
        self.assertEqual(self.json("/api/annotations/categories/%s" % Q("经典"))["err"], "user.need_login")

    def test_guest_reader_gets_no_reader_identity(self):
        rsp = self.fetch("/read/%d?reader=candle" % BID_EPUB)
        body = rsp.body.decode("utf-8")
        self.assertIn("const READER = null", body)
        # 游客读取评论列表时以 need_login 拒绝，阅读器显示登录提示。
        self.assertIn("code: 'need_login'", body)
        # 登录页记录阅读页的完整地址，登录后以当前读者身份重新打开。
        self.assertIn('window.location.assign("/login?"', body)
        self.assertIn("new URLSearchParams({ redirect: pathname + search + hash })", body)


class TestAnnotations(TestWithUserLogin):
    def setUp(self):
        super().setUp()
        self.user.return_value = 1
        AnnotationSyncService.reset_writers()
        self._clear()

    def tearDown(self):
        self.user.return_value = 1
        AnnotationSyncService.reset_writers()
        self._clear()
        super().tearDown()

    def _clear(self):
        session = get_db()
        annotation_ids = [
            annotation_id
            for (annotation_id,) in session.query(models.Annotation.id).filter(models.Annotation.book_id == BID_EPUB).all()
        ]
        if annotation_ids:
            session.query(models.AnnotationVote).filter(models.AnnotationVote.annotation_id.in_(annotation_ids)).delete(
                synchronize_session=False
            )
            session.query(models.PluginSourceRecord).filter(
                models.PluginSourceRecord.entity_type == "annotation",
                models.PluginSourceRecord.entity_id.in_([str(value) for value in annotation_ids]),
            ).delete(synchronize_session=False)
            session.query(models.AnnotationSource).filter(models.AnnotationSource.annotation_id.in_(annotation_ids)).delete(
                synchronize_session=False
            )
        session.query(models.Annotation).filter(models.Annotation.book_id == BID_EPUB).delete()
        session.commit()

    def _post_local(self, **overrides):
        data = {
            "annotation_type": "note",
            "client_id": "client-1",
            "is_private": True,
            "chapter": "第一章",
            "cfi": None,
            "quote_text": "引用",
            "content": "本地笔记",
            "color": "yellow",
        }
        data.update(overrides)
        return self.json(
            "/api/book/%d/annotations" % BID_EPUB,
            method="POST",
            body=json.dumps(data),
        )

    def _post_source(self, **overrides):
        data = {
            "annotation_type": "highlight",
            "source_name": "weread",
            "source_connection_id": "conn-1",
            "source_annotation_id": "ann-1",
            "source_run_id": "run-1",
            "source_position": "chapter:1#p2",
            "source_raw_hash": "hash-1",
            "source_updated_at": "2026-08-14T10:00:00Z",
            "chapter": "第一章",
            "cfi": None,
            "quote_text": "引用",
            "content": "来源笔记",
            "is_private": True,
        }
        data.update(overrides)
        return self.json(
            "/api/book/%d/annotations" % BID_EPUB,
            method="POST",
            body=json.dumps(data),
        )

    def test_reader_page_injects_hooks_and_no_host_drawn_annotation_ui(self):
        rsp = self.fetch("/read/%d?reader=candle" % BID_EPUB)
        body = rsp.body.decode("utf-8")
        # 阅读器自带完整的评论界面，宿主只注入回调。
        self.assertIn("annotation_callbacks: annotationCallbacks", body)
        self.assertIn("audiobook_callbacks: audiobookCallbacks", body)
        self.assertRegex(body, r'const READER = \{"id": 1,')
        for removed in ("talebook-selection-toolbar", "annotation-shell", "legacyCommunityResponse", "server: window.location.origin"):
            self.assertNotIn(removed, body)
        self.assertRegex(body, r"candle-reader\.es\.js\?v=[0-9a-f]{12}|candle-reader\.es\.js\?v=dev")

    # ---- 阅读器的查看范围、分页、回复与投票 ----

    def _comment(self, client_id, reader=1, **fields):
        session = get_db()
        values = {
            "reader_id": reader,
            "book_id": BID_EPUB,
            "client_id": client_id,
            "annotation_type": "note",
            "is_private": False,
            "chapter": "第一章",
            "cfi": "epubcfi(/6/4!/4/2)",
            "content": client_id,
            "author_name": "读者%d" % reader,
        }
        values.update(fields)
        item = models.Annotation(**values)
        session.add(item)
        session.commit()
        return item.id

    def _view(self, view, **params):
        query = "&".join("%s=%s" % (key, value) for key, value in {"view": view, **params}.items())
        return self.json("/api/book/%d/annotations?%s" % (BID_EPUB, query))

    def test_reader_views_filter_scope_and_put_my_comments_first_across_pages(self):
        import datetime

        base = datetime.datetime(2026, 1, 1)
        for index in range(5):
            self._comment("other-%d" % index, reader=2, create_time=base + datetime.timedelta(minutes=10 + index))
        mine = self._comment("mine-old", create_time=base)
        self._comment("private-mine", is_private=True, content="私密")
        self._comment("private-other", reader=2, is_private=True, content="别人的私密")
        self._comment("book", reader=2, annotation_type="book_comment", chapter="", cfi=None)
        self._comment("other-chapter", reader=2, chapter="第二章")
        self._comment("legacy", reader=2, annotation_type="chapter_comment", cfi=None)
        self._comment("highlight", annotation_type="highlight", is_private=True)

        first = self._view("chapter", chapter="第一章", limit=3)
        self.assertEqual(first["err"], "ok")
        self.assertTrue(first["has_more"])
        # 自己的评论即使最旧，也排在全量结果的最前面，而不是只在某一页内靠前。
        self.assertEqual(first["items"][0]["id"], mine)
        self.assertTrue(first["items"][0]["is_mine"])
        items, page = list(first["items"]), first
        while page["has_more"]:
            page = self._view("chapter", chapter="第一章", limit=3, cursor=page["next_cursor"])
            items += page["items"]
        ids = [item["id"] for item in items]
        # 跨页不重不漏。
        self.assertEqual(len(ids), len(set(ids)))
        contents = {item["content"] for item in items}
        # 章节范围：含旧章评，不含私密、整书评论、别的章节和划线。
        self.assertIn("legacy", contents)
        for excluded in ("私密", "别人的私密", "book", "other-chapter", "highlight"):
            self.assertNotIn(excluded, contents)
        self.assertEqual(len(ids), 7)

        book = self._view("book", limit=50)
        self.assertIn("book", {item["content"] for item in book["items"]})
        self.assertNotIn("highlight", {item["content"] for item in book["items"]})

        paragraph = self._view("paragraph", chapter="第一章", paragraph_cfi="epubcfi(/6/4!/4/2)")
        self.assertNotIn("legacy", {item["content"] for item in paragraph["items"]})

        my = self._view("mine", limit=50)
        self.assertEqual({item["content"] for item in my["items"]}, {"mine-old", "私密", "highlight"})
        self.assertEqual(self._view("everyone")["err"], "params.invalid")

    def test_summary_counts_public_top_level_notes_per_paragraph(self):
        root = self._comment("a", reader=2)
        self._comment("b", reader=2)
        self._comment("c", reader=2, cfi="epubcfi(/6/4!/4/8)")
        self._comment("private", is_private=True)
        self._comment("reply", reader=2, root_id=root, cfi=None)
        d = self.json("/api/book/%d/annotations/summary?chapter=第一章" % BID_EPUB)
        counts = {item["paragraph_cfi"]: item["count"] for item in d["items"]}
        self.assertEqual(counts, {"epubcfi(/6/4!/4/2)": 2, "epubcfi(/6/4!/4/8)": 1})

    def _reply(self, root, content, reply_to=None, client_id=None):
        return self.json(
            "/api/book/%d/annotations" % BID_EPUB,
            method="POST",
            body=json.dumps(
                {"client_id": client_id or content, "root_id": root, "reply_to_id": reply_to, "content": content, "chapter": "伪造", "cfi": "伪造"}
            ),
        )

    def test_replies_are_threaded_follow_root_and_hidden_when_root_is_private(self):
        root = self._comment("root", reader=2)
        first = self._reply(root, "第一层")
        self.assertEqual(first["err"], "ok")
        reply = first["annotation"]
        self.assertEqual((reply["root_id"], reply["thread_id"], reply["is_private"]), (root, None, False))
        # 位置与章节跟随主评论，不信任客户端。
        self.assertEqual((reply["chapter"], reply["cfi"]), ("第一章", None))
        self.user.return_value = 2
        second = self._reply(root, "第二层", reply_to=reply["id"])["annotation"]
        self.assertEqual(second["thread_id"], reply["id"])
        third = self._reply(root, "第三层", reply_to=second["id"])["annotation"]
        self.assertEqual(third["thread_id"], reply["id"])

        replies = self.json("/api/book/%d/annotations/%d/replies" % (BID_EPUB, root))
        self.assertEqual([item["content"] for item in replies["items"]], ["第一层", "第二层", "第三层"])
        self.assertEqual(replies["items"][1]["reply_to_name"], reply["author_name"])
        self.assertEqual(self._view("chapter", chapter="第一章")["items"][0]["reply_count"], 3)
        # 回复不进入顶层列表，也不计入笔记列表。
        self.assertEqual(len(self._view("chapter", chapter="第一章")["items"]), 1)

        # 主评论改为私密：回复只有主评论作者可见，其他人（包括回复作者）读不到也不能再回复或投票。
        self.assertEqual(
            self.json("/api/book/%d/annotations/%d" % (BID_EPUB, root), method="PUT", body=json.dumps({"is_private": True}))["err"],
            "ok",
        )
        self.user.return_value = 1
        self.assertEqual(self.json("/api/book/%d/annotations/%d/replies" % (BID_EPUB, root))["err"], "annotation.not_found")
        self.assertEqual(self._reply(root, "再回复")["err"], "annotation.not_found")
        self.assertEqual(
            self.json("/api/book/%d/annotations/%d/vote" % (BID_EPUB, reply["id"]), method="PUT", body=json.dumps({"value": 1}))["err"],
            "annotation.not_found",
        )
        self.user.return_value = 2
        self.assertEqual(len(self.json("/api/book/%d/annotations/%d/replies" % (BID_EPUB, root))["items"]), 3)

    def test_votes_are_one_per_reader_and_switchable(self):
        target = self._comment("target", reader=2)
        url = "/api/book/%d/annotations/%d/vote" % (BID_EPUB, target)
        d = self.json(url, method="PUT", body=json.dumps({"value": 1}))
        self.assertEqual((d["like_count"], d["dislike_count"], d["user_vote"]), (1, 0, 1))
        d = self.json(url, method="PUT", body=json.dumps({"value": -1}))
        self.assertEqual((d["like_count"], d["dislike_count"], d["user_vote"]), (0, 1, -1))
        self.user.return_value = 2
        d = self.json(url, method="PUT", body=json.dumps({"value": -1}))
        self.assertEqual((d["dislike_count"], d["user_vote"]), (2, -1))
        self.user.return_value = 1
        d = self.json(url, method="PUT", body=json.dumps({"value": 0}))
        self.assertEqual((d["like_count"], d["dislike_count"], d["user_vote"]), (0, 1, 0))
        self.assertEqual(self.json(url, method="PUT", body=json.dumps({"value": 5}))["err"], "params.invalid")
        private = self._comment("private", is_private=True)
        d = self.json("/api/book/%d/annotations/%d/vote" % (BID_EPUB, private), method="PUT", body=json.dumps({"value": 1}))
        self.assertEqual(d["err"], "annotation.not_found")

    def test_delete_cascades_replies_and_votes_only_for_the_author(self):
        root = self._comment("root")
        self.user.return_value = 2
        first = self._reply(root, "第一层")["annotation"]
        nested = self._reply(root, "第二层", reply_to=first["id"])["annotation"]
        other_first = self._reply(root, "另一条第一层")["annotation"]
        self.json("/api/book/%d/annotations/%d/vote" % (BID_EPUB, root), method="PUT", body=json.dumps({"value": 1}))
        # 只能删自己的；删第一层回复连同其下回复。
        self.assertEqual(self.json("/api/book/%d/annotations/%d" % (BID_EPUB, root), method="DELETE")["err"], "annotation.not_found")
        d = self.json("/api/book/%d/annotations/%d" % (BID_EPUB, first["id"]), method="DELETE")
        self.assertEqual(d["deleted"], 2)
        session = get_db()
        self.assertIsNone(session.get(models.Annotation, nested["id"]))
        self.assertIsNotNone(session.get(models.Annotation, other_first["id"]))
        # 主评论作者删除主评论：其下他人的回复与投票一并删除。
        self.user.return_value = 1
        d = self.json("/api/book/%d/annotations/%d" % (BID_EPUB, root), method="DELETE")
        self.assertEqual(d["deleted"], 2)
        session.expire_all()
        self.assertEqual(session.query(models.Annotation).filter(models.Annotation.book_id == BID_EPUB).count(), 0)
        self.assertEqual(session.query(models.AnnotationVote).filter(models.AnnotationVote.annotation_id == root).count(), 0)

    def test_book_comment_type_and_range_cfi_are_saved(self):
        d = self._post_local(client_id="book-1", annotation_type="book_comment", is_private=False, cfi="epubcfi(/6/2!/4)", chapter="")
        self.assertEqual(d["err"], "ok")
        self.assertTrue(d["annotation"]["is_mine"])
        d = self._post_local(client_id="note-1", cfi="epubcfi(/6/4!/4/6)", range_cfi="epubcfi(/6/4!/4/2,/1:1,/1:9)")
        self.assertEqual(d["annotation"]["range_cfi"], "epubcfi(/6/4!/4/2,/1:1,/1:9)")
        self.assertEqual(d["annotation"]["cfi"], "epubcfi(/6/4!/4/6)")
        # 修改只改传入的字段。
        d = self.json(
            "/api/book/%d/annotations/%d" % (BID_EPUB, d["annotation"]["id"]), method="PUT", body=json.dumps({"content": "改过"})
        )
        self.assertEqual((d["annotation"]["content"], d["annotation"]["range_cfi"]), ("改过", "epubcfi(/6/4!/4/2,/1:1,/1:9)"))

    def test_highlight_creation_is_always_private(self):
        created = self._post_local(
            client_id="public-highlight",
            annotation_type="highlight",
            is_private=False,
            quote_text="公开划线",
        )
        self.assertEqual(created["err"], "ok")
        self.assertTrue(created["annotation"]["is_private"])
        self.assertFalse(created["sync_enqueued"])
        annotation_id = created["annotation"]["id"]
        session = get_db()
        session.expire_all()
        self.assertTrue(session.get(models.Annotation, annotation_id).is_private)

        # 幂等更新时传入公开标记也不能把划线改为公开。
        updated = self._post_local(
            client_id="public-highlight",
            annotation_type="highlight",
            is_private=False,
            content="仍为私有",
        )
        self.assertEqual(updated["annotation"]["id"], annotation_id)
        self.assertTrue(updated["annotation"]["is_private"])
        self.assertFalse(updated["sync_enqueued"])
        public_ids = {item["id"] for item in self.json("/api/book/%d/annotations?scope=public" % BID_EPUB)["annotations"]}
        self.assertNotIn(annotation_id, public_ids)

        self.user.return_value = 2
        vote = self.json(
            "/api/book/%d/annotations/%d/vote" % (BID_EPUB, annotation_id),
            method="PUT",
            body=json.dumps({"value": 1}),
        )
        self.assertEqual(vote["err"], "annotation.not_found")

    def test_public_note_updated_to_highlight_becomes_private(self):
        created = self._post_local(
            client_id="public-note",
            annotation_type="note",
            is_private=False,
            content="公开笔记",
        )
        self.assertEqual(created["err"], "ok")
        self.assertFalse(created["annotation"]["is_private"])
        annotation_id = created["annotation"]["id"]
        public_ids = {item["id"] for item in self.json("/api/book/%d/annotations?scope=public" % BID_EPUB)["annotations"]}
        self.assertIn(annotation_id, public_ids)

        updated = self.json(
            "/api/book/%d/annotations/%d" % (BID_EPUB, annotation_id),
            method="PUT",
            body=json.dumps({"annotation_type": "highlight", "is_private": False}),
        )
        self.assertEqual(updated["err"], "ok")
        self.assertEqual(updated["annotation"]["annotation_type"], "highlight")
        self.assertTrue(updated["annotation"]["is_private"])
        self.assertFalse(updated["sync_enqueued"])
        session = get_db()
        session.expire_all()
        self.assertTrue(session.get(models.Annotation, annotation_id).is_private)

        public_ids = {item["id"] for item in self.json("/api/book/%d/annotations?scope=public" % BID_EPUB)["annotations"]}
        self.assertNotIn(annotation_id, public_ids)
        self.user.return_value = 2
        vote = self.json(
            "/api/book/%d/annotations/%d/vote" % (BID_EPUB, annotation_id),
            method="PUT",
            body=json.dumps({"value": 1}),
        )
        self.assertEqual(vote["err"], "annotation.not_found")

        # 幂等更新路径把公开笔记改成划线时同样必须变为私有。
        self.user.return_value = 1
        upsert = self._post_local(
            client_id="public-note-upsert",
            annotation_type="note",
            is_private=False,
            content="公开笔记",
        )
        upsert_id = upsert["annotation"]["id"]
        switched = self._post_local(
            client_id="public-note-upsert",
            annotation_type="highlight",
            is_private=False,
            content="改为划线",
        )
        self.assertEqual(switched["annotation"]["id"], upsert_id)
        self.assertTrue(switched["annotation"]["is_private"])
        session = get_db()
        session.expire_all()
        self.assertTrue(session.get(models.Annotation, upsert_id).is_private)

    def test_idempotent_post_public_note_to_highlight_withdraws_external_copies(self):
        pushed = []

        def writer(annotation, source):
            pushed.append(annotation["id"])
            return {"source_annotation_id": "remote-%s" % annotation["id"]}

        AnnotationSyncService.register_writer("brs-like", writer)
        created = self._post_local(
            client_id="synced-public-note",
            annotation_type="note",
            is_private=False,
            content="公开笔记",
        )
        self.assertEqual(created["err"], "ok")
        self.assertTrue(created["sync_enqueued"])
        annotation_id = created["annotation"]["id"]
        reply = self._reply(annotation_id, "公开回复")["annotation"]
        self.assertEqual(pushed, [annotation_id, reply["id"]])
        session = get_db()
        self.assertEqual(
            session.query(models.AnnotationSource).filter_by(annotation_id=annotation_id, source_name="brs-like").count(),
            1,
        )
        self.assertEqual(
            session.query(models.AnnotationSource).filter_by(annotation_id=reply["id"], source_name="brs-like").count(),
            1,
        )

        # 其他读者在切换前可以看到公开笔记。
        self.user.return_value = 2
        public_ids = {item["id"] for item in self.json("/api/book/%d/annotations?scope=public" % BID_EPUB)["annotations"]}
        self.assertIn(annotation_id, public_ids)
        self.user.return_value = 1

        deleted = []
        original = AnnotationSyncService._delete_states
        AnnotationSyncService._delete_states = lambda service, runtime, states: deleted.extend(states)
        try:
            switched = self._post_local(
                client_id="synced-public-note",
                annotation_type="highlight",
                is_private=False,
                content="改为私有划线",
            )
        finally:
            AnnotationSyncService._delete_states = original

        self.assertEqual(switched["err"], "ok")
        self.assertEqual(switched["annotation"]["id"], annotation_id)
        self.assertEqual(switched["annotation"]["annotation_type"], "highlight")
        self.assertTrue(switched["annotation"]["is_private"])
        self.assertFalse(switched["sync_enqueued"])
        # 不再向外部推送。外部来源删除主评论时会级联删除其下回复，因此只撤回主评论副本；回复映射已在本地解除。
        self.assertEqual(pushed, [annotation_id, reply["id"]])
        self.assertEqual(
            {(state["source_name"], state["source_annotation_id"]) for state in deleted},
            {("brs-like", "remote-%s" % annotation_id)},
        )
        session = get_db()
        session.expire_all()
        self.assertTrue(session.get(models.Annotation, annotation_id).is_private)
        self.assertEqual(session.query(models.AnnotationSource).filter_by(annotation_id=annotation_id).count(), 0)
        self.assertEqual(session.query(models.AnnotationSource).filter_by(annotation_id=reply["id"]).count(), 0)

        # 另一位读者不能再看到或投票这条已转为私有划线的记录。
        self.user.return_value = 2
        public_ids = {item["id"] for item in self.json("/api/book/%d/annotations?scope=public" % BID_EPUB)["annotations"]}
        self.assertNotIn(annotation_id, public_ids)
        hidden = self.json("/api/book/%d/annotations/%d" % (BID_EPUB, reply["id"]))
        self.assertEqual(hidden["err"], "annotation.not_found")
        vote = self.json(
            "/api/book/%d/annotations/%d/vote" % (BID_EPUB, annotation_id),
            method="PUT",
            body=json.dumps({"value": 1}),
        )
        self.assertEqual(vote["err"], "annotation.not_found")

    def test_source_upsert_is_idempotent_and_uses_prefixed_source_fields(self):
        first = self._post_source()
        self.assertEqual(first["err"], "ok")
        self.assertTrue(first["created"])
        self.assertIsNone(first["annotation"]["cfi"])

        second = self._post_source(
            content="更新后的笔记",
            source_run_id="run-2",
            source_raw_hash="hash-2",
        )
        self.assertEqual(second["err"], "ok")
        self.assertFalse(second["created"])
        self.assertEqual(second["annotation"]["id"], first["annotation"]["id"])

        d = self.json("/api/book/%d/annotations?source_name=weread&source_run_id=run-2&source_connection_id=conn-1" % BID_EPUB)
        self.assertEqual(len(d["annotations"]), 1)
        self.assertEqual(d["annotations"][0]["content"], "更新后的笔记")
        self.assertEqual(d["annotations"][0]["sources"][0]["source_position"], "chapter:1#p2")

        d = self.json("/api/annotations/export?source_name=weread&source_run_id=run-2")
        self.assertEqual(d["export"]["schema"], "talebook.annotations.v2")
        self.assertEqual(len(d["export"]["annotations"]), 1)

    def test_legacy_unprefixed_source_fields_are_rejected(self):
        d = self._post_local(source="weread", external_id="legacy-id")
        self.assertEqual(d["err"], "params.invalid")
        self.assertEqual(get_db().query(models.Annotation).count(), 0)

    def test_local_client_id_upsert_is_authoritative(self):
        first = self._post_local()
        second = self._post_local(content="same client updated")
        self.assertEqual(first["annotation"]["id"], second["annotation"]["id"])
        self.assertEqual(second["annotation"]["content"], "same client updated")
        self.assertIsNotNone(second["annotation"]["user_modified_at"])
        self.assertEqual(get_db().query(models.Annotation).count(), 1)

    def test_admin_identity_cannot_read_another_users_private_annotation(self):
        session = get_db()
        admin = session.get(models.Reader, 1)
        self.assertTrue(admin.is_admin())
        session.add(
            models.Annotation(
                reader_id=2,
                book_id=BID_EPUB,
                annotation_type="note",
                client_id="private-user-2",
                content="user two secret",
                is_private=True,
            )
        )
        session.commit()

        d = self.json("/api/annotations")
        self.assertEqual(d["annotations"], [])
        d = self.json("/api/book/%d/annotations" % BID_EPUB)
        self.assertNotIn("user two secret", json.dumps(d, ensure_ascii=False))

    def test_public_chapter_comment_uses_annotations_table_and_owner_write_rule(self):
        created = self._post_source(
            annotation_type="chapter_comment",
            source_annotation_id="comment-1",
            content="公开章评",
            author_name="读者甲",
            is_private=False,
        )
        annotation_id = created["annotation"]["id"]
        self.assertEqual(get_db().query(models.Annotation).filter_by(annotation_type="chapter_comment").count(), 1)

        d = self.json("/api/book/%d/annotations" % BID_EPUB)
        self.assertTrue(d["annotations"][0]["can_edit"])

        self.user.return_value = 2
        d = self.json("/api/book/%d/annotations" % BID_EPUB)
        self.assertEqual(len(d["annotations"]), 1)
        self.assertEqual(d["annotations"][0]["content"], "公开章评")
        self.assertFalse(d["annotations"][0]["can_edit"])
        d = self.json(
            "/api/book/%d/annotations/%d" % (BID_EPUB, annotation_id),
            method="PUT",
            body=json.dumps({"content": "越权修改"}),
        )
        self.assertEqual(d["err"], "annotation.not_found")
        d = self.json(
            "/api/book/%d/annotations/%d" % (BID_EPUB, annotation_id),
            method="DELETE",
        )
        self.assertEqual(d["err"], "annotation.not_found")

    def test_local_public_annotation_uses_the_authenticated_reader_name(self):
        created = self._post_local(client_id="public-author", is_private=False, author_name="伪造用户")

        self.assertTrue(created["annotation"]["author_name"])
        self.assertNotEqual(created["annotation"]["author_name"], "伪造用户")
        updated = self.json(
            "/api/book/%d/annotations/%d" % (BID_EPUB, created["annotation"]["id"]),
            method="PUT",
            body=json.dumps({"author_name": "另一个伪造用户"}),
        )
        self.assertEqual(updated["annotation"]["author_name"], created["annotation"]["author_name"])

    def test_source_fields_cannot_override_the_authenticated_reader_name(self):
        created = self._post_source(
            source_annotation_id="forged-author",
            is_private=False,
            author_name="伪造管理员",
        )

        self.assertTrue(created["annotation"]["author_name"])
        self.assertNotEqual(created["annotation"]["author_name"], "伪造管理员")

    def test_book_annotation_scopes_separate_public_activity_from_my_notes(self):
        own_private = self._post_local(client_id="own-private", chapter="第一章", content="我的私密笔记")
        own_public = self._post_local(
            client_id="own-public",
            chapter="第一章",
            content="我的公开笔记",
            is_private=False,
        )
        session = get_db()
        session.add(
            models.Annotation(
                reader_id=2,
                book_id=BID_EPUB,
                annotation_type="chapter_comment",
                client_id="other-public",
                chapter="第一章",
                content="其他读者的公开评论",
                is_private=False,
            )
        )
        session.commit()

        public = self.json("/api/book/%d/annotations?scope=public" % BID_EPUB)
        mine = self.json("/api/book/%d/annotations?scope=mine" % BID_EPUB)

        self.assertEqual(
            {item["content"] for item in public["annotations"]},
            {"我的公开笔记", "其他读者的公开评论"},
        )
        self.assertEqual(
            {item["id"] for item in mine["annotations"]},
            {own_private["annotation"]["id"], own_public["annotation"]["id"]},
        )

    def test_default_annotation_list_hides_foreign_sync_sources(self):
        created = self._post_source(
            annotation_type="note",
            source_annotation_id="shared-1",
            source_connection_id="conn-shared",
            source_run_id="run-shared",
            client_id="weread:conn-shared:shared-1",
            content="公开来源笔记",
            is_private=False,
        )
        self.assertEqual(created["err"], "ok")
        annotation_id = created["annotation"]["id"]
        self.assertEqual(created["annotation"]["sources"][0]["source_connection_id"], "conn-shared")
        self.assertEqual(created["annotation"]["client_id"], "weread:conn-shared:shared-1")

        # 作者本人在默认列表、各 scope 与导出中仍能看到完整的外部同步详情。
        for query in ("", "?scope=public", "?scope=visible", "?scope=mine"):
            d = self.json("/api/book/%d/annotations%s" % (BID_EPUB, query))
            item = next(item for item in d["annotations"] if item["id"] == annotation_id)
            self.assertEqual(item["client_id"], "weread:conn-shared:shared-1")
            self.assertEqual(item["sources"][0]["source_annotation_id"], "shared-1")
            self.assertEqual(item["sources"][0]["source_run_id"], "run-shared")
        exported = self.json("/api/annotations/export?book_id=%d" % BID_EPUB)
        exported_item = next(item for item in exported["export"]["annotations"] if item["id"] == annotation_id)
        self.assertEqual(exported_item["sources"][0]["source_connection_id"], "conn-shared")

        # 其他读者能读到公开正文，但所有列表都不应出现作者的外部连接、同步详情与客户端标识。
        self.user.return_value = 2
        for query in ("", "?scope=public", "?scope=visible"):
            d = self.json("/api/book/%d/annotations%s" % (BID_EPUB, query))
            item = next(item for item in d["annotations"] if item["id"] == annotation_id)
            self.assertEqual((item["content"], item["can_edit"]), ("公开来源笔记", False))
            self.assertNotIn("sources", item)
            self.assertNotIn("client_id", item)
            body = json.dumps(d, ensure_ascii=False)
            self.assertNotIn("conn-shared", body)
            self.assertNotIn("shared-1", body)
            self.assertNotIn("run-shared", body)
        self.assertEqual(self.json("/api/book/%d/annotations?scope=mine" % BID_EPUB)["annotations"], [])
        reader = self.json("/api/book/%d/annotations?view=chapter&chapter=%s" % (BID_EPUB, "第一章"))
        reader_item = next(item for item in reader["items"] if item["id"] == annotation_id)
        self.assertNotIn("sources", reader_item)
        self.assertNotIn("client_id", reader_item)

    def test_source_filters_only_match_own_records_and_foreign_client_id_is_hidden(self):
        created = self._post_source(
            annotation_type="chapter_comment",
            source_annotation_id="secret-ext",
            source_connection_id="conn-secret",
            source_run_id="run-secret",
            client_id="weread:conn-secret:secret-ext",
            chapter="第一章",
            content="甲的外部公开章评",
            is_private=False,
        )
        self.assertEqual(created["err"], "ok")
        annotation_id = created["annotation"]["id"]

        # 甲自己按来源筛选仍能命中自己的记录。
        own_filtered = self.json(
            "/api/book/%d/annotations?source_name=weread&source_connection_id=conn-secret"
            "&source_annotation_id=secret-ext&source_run_id=run-secret" % BID_EPUB
        )
        self.assertEqual([item["id"] for item in own_filtered["annotations"]], [annotation_id])

        # 乙不能用 source_* 过滤探测甲公开记录的外部来源；命中与不命中结果一致。
        self.user.return_value = 2
        for query in (
            "source_name=weread",
            "source_name=weread&source_annotation_id=secret-ext",
            "source_name=weread&source_connection_id=conn-secret",
            "source_name=weread&source_run_id=run-secret",
            "source_name=weread&source_sync_status=synced",
            "source_annotation_id=secret-ext",
            "source_name=unrelated",
        ):
            d = self.json("/api/book/%d/annotations?%s" % (BID_EPUB, query))
            self.assertEqual(d["err"], "ok")
            self.assertEqual(d["annotations"], [])

        # 乙自己的来源记录仍可按来源筛选，且不会带出甲的记录。
        own_by_b = self._post_source(
            annotation_type="chapter_comment",
            source_annotation_id="b-ext",
            source_connection_id="conn-b",
            source_run_id="run-b",
            client_id="weread:conn-b:b-ext",
            chapter="第一章",
            content="乙的外部公开章评",
            is_private=False,
        )
        filtered_by_b = self.json("/api/book/%d/annotations?source_name=weread" % BID_EPUB)
        self.assertEqual([item["id"] for item in filtered_by_b["annotations"]], [own_by_b["annotation"]["id"]])

        # 乙读取甲的公开记录（列表、单条、读者分页）都看不到来源与客户端标识。
        foreign_item = self.json("/api/book/%d/annotations/%d" % (BID_EPUB, annotation_id))["annotation"]
        self.assertNotIn("sources", foreign_item)
        self.assertNotIn("client_id", foreign_item)
        body = json.dumps(foreign_item, ensure_ascii=False)
        for secret in ("weread:conn-secret", "secret-ext", "conn-secret", "run-secret"):
            self.assertNotIn(secret, body)
        reader = self.json("/api/book/%d/annotations?view=chapter&chapter=%s" % (BID_EPUB, "第一章"))
        reader_item = next(item for item in reader["items"] if item["id"] == annotation_id)
        self.assertNotIn("sources", reader_item)
        self.assertNotIn("client_id", reader_item)

        # 甲的公开回复同样不向乙暴露 client_id。
        root = get_db().get(models.Annotation, annotation_id)
        reply = models.Annotation(
            reader_id=1,
            book_id=BID_EPUB,
            client_id="weread:conn-secret:secret-reply",
            annotation_type="note",
            is_private=False,
            root_id=root.id,
            chapter=root.chapter,
            content="甲的回复",
        )
        session = get_db()
        session.add(reply)
        session.commit()
        replies = self.json("/api/book/%d/annotations/%d/replies" % (BID_EPUB, annotation_id))
        reply_item = next(item for item in replies["items"] if item["id"] == reply.id)
        self.assertNotIn("sources", reply_item)
        self.assertNotIn("client_id", reply_item)

        # 作者本人仍能看到自己的 client_id 与来源详情，且按来源筛选不会带出乙的公开记录。
        self.user.return_value = 1
        own_item = self.json("/api/book/%d/annotations/%d" % (BID_EPUB, annotation_id))["annotation"]
        self.assertEqual(own_item["client_id"], "weread:conn-secret:secret-ext")
        own_filtered = self.json("/api/book/%d/annotations?source_name=weread" % BID_EPUB)
        self.assertEqual([item["id"] for item in own_filtered["annotations"]], [annotation_id])
        self.assertEqual(own_filtered["annotations"][0]["sources"][0]["source_annotation_id"], "secret-ext")

    def test_book_annotations_can_be_limited_to_the_current_chapter(self):
        first = self._post_local(client_id="chapter-one", chapter="第一章", content="第一章笔记")
        self._post_local(client_id="chapter-two", chapter="第二章", content="第二章笔记")

        filtered = self.json("/api/book/%d/annotations?chapter=第一章&scope=mine" % BID_EPUB)

        self.assertEqual([item["id"] for item in filtered["annotations"]], [first["annotation"]["id"]])

        invalid = self.json("/api/book/%d/annotations?scope=everyone" % BID_EPUB)
        self.assertEqual(invalid["err"], "params.invalid")

    def test_book_permission_is_checked_for_regular_user(self):
        self.user.return_value = 2
        with temporary_book_scope(BID_EPUB, "private", collector_id=1):
            d = self._post_local(client_id="denied")
            self.assertEqual(d["err"], "params.book.invalid")
            d = self.json("/api/book/%d/annotations" % BID_EPUB)
            self.assertEqual(d["err"], "params.book.invalid")

    def test_manual_update_is_protected_from_later_source_import(self):
        created = self._post_source()
        annotation_id = created["annotation"]["id"]
        d = self.json(
            "/api/book/%d/annotations/%d" % (BID_EPUB, annotation_id),
            method="PUT",
            body=json.dumps({"content": "我的手工修订"}),
        )
        self.assertIsNotNone(d["annotation"]["user_modified_at"])

        imported = self._post_source(
            content="远端覆盖内容",
            source_raw_hash="hash-new",
            source_run_id="run-new",
            source_updated_at="2026-08-15T10:00:00Z",
        )
        self.assertTrue(imported["conflict_protected"])
        self.assertEqual(imported["annotation"]["content"], "我的手工修订")
        self.assertEqual(imported["annotation"]["sources"][0]["source_run_id"], "run-new")

    def test_manual_update_and_delete_mark_materialized_plugin_records_as_local(self):
        updated = self._post_source(source_annotation_id="plugin-update")
        deleted = self._post_source(source_annotation_id="plugin-delete")
        self.json("/api/admin/plugins")
        session = get_db()
        installation = session.query(models.PluginInstallation).filter_by(plugin_key="talebook.combo.weread").one()
        connection = models.PluginConnection(
            installation_id=installation.id,
            owner_type="user",
            owner_id=1,
            role="annotation-local-protection",
            name="annotation local protection",
            config={},
            scopes=[],
        )
        session.add(connection)
        session.flush()
        run = models.PluginRun(connection_id=connection.id, action="run", status="succeeded", requested_by=1)
        session.add(run)
        session.flush()
        records = []
        for value, external_id in ((updated, "weread:update"), (deleted, "weread:delete")):
            record = models.PluginSourceRecord(
                connection_id=connection.id,
                source="talebook.combo.weread",
                external_id=external_id,
                entity_type="annotation",
                entity_id=str(value["annotation"]["id"]),
                run_id=run.id,
                raw_hash="remote-hash",
                local_modified=False,
                status="active",
                data={},
            )
            session.add(record)
            records.append(record)
        session.commit()
        connection_id, run_id = connection.id, run.id
        record_ids = [record.id for record in records]

        def cleanup():
            cleanup_session = get_db()
            cleanup_session.query(models.PluginSourceRecord).filter(
                models.PluginSourceRecord.id.in_(record_ids)
            ).delete(synchronize_session=False)
            cleanup_session.query(models.PluginRun).filter(models.PluginRun.id == run_id).delete()
            cleanup_session.query(models.PluginConnection).filter(models.PluginConnection.id == connection_id).delete()
            cleanup_session.commit()

        self.addCleanup(cleanup)
        changed = self.json(
            "/api/book/%d/annotations/%d" % (BID_EPUB, updated["annotation"]["id"]),
            method="PUT",
            body=json.dumps({"content": "manual edit"}),
        )
        removed = self.json(
            "/api/book/%d/annotations/%d" % (BID_EPUB, deleted["annotation"]["id"]),
            method="DELETE",
        )
        session.expire_all()

        self.assertEqual(changed["annotation"]["content"], "manual edit")
        self.assertEqual(removed["err"], "ok")
        self.assertTrue(session.get(models.PluginSourceRecord, record_ids[0]).local_modified)
        self.assertTrue(session.get(models.PluginSourceRecord, record_ids[1]).local_modified)

    def test_older_source_event_is_ignored(self):
        self._post_source(content="new content")
        stale = self._post_source(
            content="old content",
            source_raw_hash="old-hash",
            source_updated_at="2026-08-13T10:00:00Z",
        )
        self.assertTrue(stale["stale_ignored"])
        self.assertEqual(stale["annotation"]["content"], "new content")

    def test_source_cleanup_unlinks_replica_but_keeps_authoritative_content(self):
        self._post_source()
        d = self.json("/api/annotations?book_id=%d" % BID_EPUB, method="DELETE")
        self.assertEqual(d["err"], "params.invalid")

        d = self.json("/api/annotations?source_name=weread&source_connection_id=conn-1", method="DELETE")
        self.assertEqual(d["sources_deleted"], 1)
        self.assertEqual(d["annotations_deleted"], 0)
        self.assertEqual(get_db().query(models.Annotation).count(), 1)
        self.assertEqual(get_db().query(models.AnnotationSource).count(), 0)

    def test_public_annotation_fans_out_to_all_writers_and_private_does_not(self):
        calls = []

        def calibre_writer(annotation, source):
            calls.append(("calibre", annotation["id"], source["source_sync_status"]))
            return {
                "source_annotation_id": "calibre-1",
                "source_raw_hash": "calibre-hash",
                "source_updated_at": "2026-08-15T12:00:00Z",
            }

        def weread_writer(annotation, source):
            calls.append(("weread", annotation["id"], source["source_sync_status"]))
            raise RuntimeError("remote unavailable")

        AnnotationSyncService.register_writer("calibre", calibre_writer)
        AnnotationSyncService.register_writer("weread", weread_writer, "conn-1")

        private = self._post_local(client_id="private")
        self.assertFalse(private["sync_enqueued"])
        self.assertEqual(calls, [])

        public = self._post_local(client_id="public", is_private=False)
        self.assertTrue(public["sync_enqueued"])
        self.assertEqual([call[0] for call in calls], ["calibre", "weread"])
        sources = {
            source.source_name: source
            for source in get_db().query(models.AnnotationSource).filter_by(annotation_id=public["annotation"]["id"])
        }
        self.assertEqual(sources["calibre"].source_sync_status, "synced")
        self.assertEqual(sources["calibre"].source_annotation_id, "calibre-1")
        self.assertEqual(sources["weread"].source_sync_status, "failed")
        self.assertIn("remote unavailable", sources["weread"].source_sync_error)

    def test_reply_sync_carries_remote_parent_ids_and_waits_for_the_root(self):
        received = []

        def writer(annotation, source):
            received.append(annotation)
            if annotation.get("content") == "同步失败的主评论":
                raise RuntimeError("remote down")
            return {"source_annotation_id": "remote-%s" % annotation["id"]}

        AnnotationSyncService.register_writer("brs-like", writer)
        root = self._post_local(client_id="root", is_private=False, content="主评论")["annotation"]
        reply = self._reply(root["id"], "回复")["annotation"]
        nested = self._reply(root["id"], "回复的回复", reply_to=reply["id"])["annotation"]
        by_id = {item["id"]: item for item in received}
        self.assertEqual(by_id[reply["id"]]["remote_root_id"], "remote-%s" % root["id"])
        self.assertEqual(by_id[reply["id"]]["remote_reply_to_id"], "remote-%s" % root["id"])
        self.assertEqual(by_id[nested["id"]]["remote_reply_to_id"], "remote-%s" % reply["id"])

        # 主评论没同步过去时，回复记为同步失败，不会作为顶层评论外发。
        failed_root = self._post_local(client_id="failed-root", is_private=False, content="同步失败的主评论")["annotation"]
        orphan = self._reply(failed_root["id"], "等待主评论")["annotation"]
        source = get_db().query(models.AnnotationSource).filter_by(annotation_id=orphan["id"], source_name="brs-like").one()
        self.assertEqual(source.source_sync_status, "failed")
        self.assertIn("主评论尚未同步", source.source_sync_error)
        self.assertNotIn(orphan["id"], {item["id"] for item in received})

    def test_making_a_public_comment_private_detaches_external_copies(self):
        AnnotationSyncService.register_writer("brs-like", lambda annotation, source: {"source_annotation_id": "remote-%s" % annotation["id"]})
        root = self._post_local(client_id="root", is_private=False, content="主评论")["annotation"]
        self._reply(root["id"], "回复")
        session = get_db()
        brs_like = session.query(models.AnnotationSource).filter_by(source_name="brs-like")
        self.assertEqual(brs_like.count(), 2)
        d = self.json("/api/book/%d/annotations/%d" % (BID_EPUB, root["id"]), method="PUT", body=json.dumps({"is_private": True}))
        self.assertEqual(d["err"], "ok")
        session.expire_all()
        # 私有内容永不外发：主评论与其回复的外部映射都已解除，之后重新公开会作为新记录同步。
        self.assertEqual(brs_like.count(), 0)

    def test_idempotent_upsert_cannot_change_the_reply_relationship(self):
        root = self._comment("root", reader=2)
        other_root = self._comment("other-root", reader=2)
        top = self._post_local(client_id="taken", is_private=True, content="私密笔记")["annotation"]
        # client_id 已属于一条顶层私密笔记：不能借回复把它挂到别人评论下并改为公开。
        self.assertEqual(self._reply(root, "回复", client_id="taken")["err"], "annotation.id_conflict")
        reply = self._reply(root, "回复", client_id="reply-1")["annotation"]
        # client_id 已属于另一条主评论下的回复，也不能被挪走。
        self.assertEqual(self._reply(other_root, "挪走", client_id="reply-1")["err"], "annotation.id_conflict")
        self.assertEqual(self._post_local(client_id="reply-1", content="改成顶层")["err"], "annotation.id_conflict")
        session = get_db()
        session.expire_all()
        self.assertTrue(session.get(models.Annotation, top["id"]).is_private)
        self.assertEqual(session.get(models.Annotation, reply["id"]).root_id, root)
        # 同一回复关系下的幂等更新照常生效。
        again = self._reply(root, "回复（修改）", client_id="reply-1")
        self.assertEqual((again["err"], again["annotation"]["id"]), ("ok", reply["id"]))

    def test_reopening_a_root_resyncs_its_replies(self):
        AnnotationSyncService.register_writer(
            "brs-like", lambda annotation, source: {"source_annotation_id": "remote-%s" % annotation["id"]}
        )
        root = self._post_local(client_id="root", is_private=False, content="主评论")["annotation"]
        reply = self._reply(root["id"], "回复")["annotation"]
        url = "/api/book/%d/annotations/%d" % (BID_EPUB, root["id"])
        self.json(url, method="PUT", body=json.dumps({"is_private": True}))
        self.json(url, method="PUT", body=json.dumps({"is_private": False}))
        session = get_db()
        session.expire_all()
        synced = {
            source.annotation_id: source.source_sync_status
            for source in session.query(models.AnnotationSource).filter_by(source_name="brs-like")
        }
        self.assertEqual(synced, {root["id"]: "synced", reply["id"]: "synced"})

    def test_collection_endpoints_hide_replies_under_a_private_root(self):
        root = self._comment("root", reader=2)
        reply = self._reply(root, "我的回复")["annotation"]
        own = self._post_local(client_id="own", content="我的笔记")["annotation"]
        listed = [item["id"] for item in self.json("/api/annotations?book_id=%d" % BID_EPUB)["annotations"]]
        self.assertEqual(listed, [own["id"]])
        exported = [item["id"] for item in self.json("/api/annotations/export?book_id=%d" % BID_EPUB)["export"]["annotations"]]
        self.assertEqual(sorted(exported), sorted([own["id"], reply["id"]]))

        session = get_db()
        session.get(models.Annotation, root).is_private = True
        session.commit()
        exported = [item["id"] for item in self.json("/api/annotations/export?book_id=%d" % BID_EPUB)["export"]["annotations"]]
        self.assertEqual(exported, [own["id"]])

    def test_remote_parent_ids_are_scoped_to_the_same_instance(self):
        session = get_db()
        connections = [
            models.PluginConnection(
                installation_id=1,
                owner_type="user",
                owner_id=owner,
                role="scope-test-%d" % owner,
                name="t",
                config=config,
                scopes=[],
            )
            for owner, config in (
                (1, {"endpoint": "https://brs.example.org/"}),
                (2, {"endpoint": "https://brs.example.org"}),
                (3, {"endpoint": "https://other.example.org"}),
            )
        ]
        session.add_all(connections)
        session.flush()
        root = models.Annotation(reader_id=1, book_id=BID_EPUB, client_id="scoped", annotation_type="note", is_private=False)
        session.add(root)
        session.flush()
        session.add(
            models.AnnotationSource(
                annotation_id=root.id,
                source_name="brs",
                source_connection_id=str(connections[0].id),
                source_annotation_id="remote-on-main",
            )
        )
        session.commit()
        try:
            service = AnnotationSyncService()
            # 同一连接、指向同一实例的其他读者连接都能复用副本 id；另一个实例上没有副本。
            self.assertEqual(service._remote_id(root.id, "brs", str(connections[0].id)), "remote-on-main")
            self.assertEqual(service._remote_id(root.id, "brs", str(connections[1].id)), "remote-on-main")
            self.assertIsNone(service._remote_id(root.id, "brs", str(connections[2].id)))
        finally:
            session.query(models.AnnotationSource).filter_by(annotation_id=root.id).delete()
            for connection in connections:
                session.delete(connection)
            session.commit()

    def test_comment_made_private_during_an_external_write_is_retracted(self):
        deleted = []

        def slow_writer(annotation, source):
            # 写入途中读者把评论改为私有（与改私有接口相同：置私有并解除映射），此时映射还没有外部 id。
            session = get_db()
            session.get(models.Annotation, annotation["id"]).is_private = True
            session.query(models.AnnotationSource).filter_by(annotation_id=annotation["id"]).delete()
            session.commit()
            return {"source_annotation_id": "remote-late"}

        AnnotationSyncService.register_writer("brs-like", slow_writer)
        original = AnnotationSyncService._delete_states
        AnnotationSyncService._delete_states = lambda service, runtime, states: deleted.extend(states)
        try:
            annotation = self._post_local(client_id="racy", is_private=False, content="途中改私有")["annotation"]
        finally:
            AnnotationSyncService._delete_states = original
        self.assertEqual([state["source_annotation_id"] for state in deleted], ["remote-late"])
        session = get_db()
        session.expire_all()
        self.assertEqual(session.query(models.AnnotationSource).filter_by(annotation_id=annotation["id"]).count(), 0)

    def test_public_annotation_discovers_typed_writer_and_excludes_its_source(self):
        calls = []

        class WritableAnnotationPlugin:
            manifest = {
                "protocol_version": PROTOCOL_VERSION,
                "id": "talebook.annotation.sync-test",
                "name": "Annotation sync test",
                "version": "1.0.0",
                "categories": ["annotations"],
                "capabilities": ["annotations.push"],
                "runtime_kind": "builtin",
                "actions": ["test"],
                "auth_schema": {"type": "object", "properties": {}},
                "config_schema": {"type": "object", "properties": {}},
                "connection_owners": ["user"],
                "permissions": ["annotations.write"],
                "data_policy": {},
                "compatibility": {},
                "homepage": "",
                "license": "GPL-3.0",
            }

            def list_annotations(self, context):
                return Page()

            def push_annotation(self, item, state, context):
                calls.append((item, dict(state), context["action"]))
                return PushReceipt(
                    source_annotation_id="remote-1",
                    source_position="chapter=1",
                    source_raw_hash="remote-hash",
                    source_updated_at="2026-08-25T12:00:00Z",
                )

            def self_check(self, context):
                return CheckReport(healthy=True, message="ready")

        session = get_db()
        registry = PluginRegistry()
        plugin = WritableAnnotationPlugin()
        registry.register(plugin)
        installation = install_builtin(session, plugin.manifest["id"], installed_by=1, registry=registry)
        connection = save_connection(
            session,
            PLUGIN_SETTINGS,
            installation.id,
            "user",
            1,
            {},
            name="同步连接",
            scopes=["annotations.write"],
        )
        annotation = models.Annotation(
            reader_id=1,
            book_id=BID_EPUB,
            client_id="typed-sync",
            annotation_type="note",
            is_private=False,
            content="同步给外部服务",
        )
        session.add(annotation)
        session.commit()

        service = AnnotationSyncService()
        service.sync_annotation(annotation.id, registry=registry, settings=PLUGIN_SETTINGS)

        self.assertEqual(len(calls), 1)
        self.assertIsInstance(calls[0][0], PluginAnnotation)
        self.assertTrue(calls[0][0]["book_title"])
        self.assertEqual(calls[0][2], "sync")
        source = session.query(models.AnnotationSource).filter_by(annotation_id=annotation.id).one()
        self.assertEqual(source.source_name, "talebook.annotation.sync-test")
        self.assertEqual(source.source_connection_id, str(connection.id))
        self.assertEqual(source.source_annotation_id, "remote-1")
        self.assertEqual(source.source_sync_status, "synced")
        run = session.query(models.PluginRun).filter_by(connection_id=connection.id, action="sync").one()
        self.assertEqual(run.status, "succeeded")

        service.sync_annotation(
            annotation.id,
            exclude_source_name="talebook.annotation.sync-test",
            exclude_source_connection_id=str(connection.id),
            registry=registry,
            settings=PLUGIN_SETTINGS,
        )
        self.assertEqual(len(calls), 1)

    def _clear_book_annotations(self, *book_ids):
        session = get_db()
        annotation_ids = [
            annotation_id
            for (annotation_id,) in session.query(models.Annotation.id)
            .filter(models.Annotation.book_id.in_(book_ids))
            .all()
        ]
        if annotation_ids:
            session.query(models.AnnotationVote).filter(models.AnnotationVote.annotation_id.in_(annotation_ids)).delete(
                synchronize_session=False
            )
            session.query(models.PluginSourceRecord).filter(
                models.PluginSourceRecord.entity_type == "annotation",
                models.PluginSourceRecord.entity_id.in_([str(value) for value in annotation_ids]),
            ).delete(synchronize_session=False)
            session.query(models.AnnotationSource).filter(
                models.AnnotationSource.annotation_id.in_(annotation_ids)
            ).delete(synchronize_session=False)
        session.query(models.Annotation).filter(models.Annotation.book_id.in_(book_ids)).delete()
        session.commit()

    def test_category_browse_groups_visible_annotations_and_filters_private_and_hidden_books(self):
        self._clear_book_annotations(BID_TXT, BID_MOBI)
        try:
            self.user.return_value = 2
            session = get_db()
            own_private = models.Annotation(
                reader_id=2,
                book_id=BID_EPUB,
                client_id="cat-own-private",
                annotation_type="note",
                is_private=True,
                chapter="第一章",
                cfi="epubcfi(/6/4!/4/2)",
                quote_text="自己的引用",
                content="自己的私密笔记",
                author_name="读者乙",
            )
            own_public = models.Annotation(
                reader_id=2,
                book_id=BID_EPUB,
                client_id="cat-own-public",
                annotation_type="note",
                is_private=False,
                chapter="第二章",
                cfi="epubcfi(/6/4!/4/8)",
                quote_text="自己的公开引用",
                content="自己的公开笔记",
                author_name="读者乙",
            )
            other_public = models.Annotation(
                reader_id=1,
                book_id=BID_MOBI,
                client_id="weread:conn-secret:ext-1",
                annotation_type="note",
                is_private=False,
                chapter="第一章",
                cfi="epubcfi(/6/4!/4/2)",
                quote_text="他人公开引用",
                content="他人的公开来源笔记",
                author_name="读者甲",
            )
            other_private = models.Annotation(
                reader_id=1,
                book_id=BID_MOBI,
                client_id="cat-other-private",
                annotation_type="note",
                is_private=True,
                chapter="第一章",
                content="他人的私密笔记",
                author_name="读者甲",
            )
            review = models.Annotation(
                reader_id=1,
                book_id=BID_EPUB,
                client_id="review:1",
                annotation_type="book_comment",
                rating=8,
                is_private=False,
                content="这是书评不是批注",
                author_name="读者甲",
            )
            hidden_book = models.Annotation(
                reader_id=1,
                book_id=BID_TXT,
                client_id="cat-hidden",
                annotation_type="note",
                is_private=False,
                chapter="第一章",
                content="隐藏私有书里的批注",
                author_name="读者甲",
            )
            session.add_all([own_private, own_public, other_public, other_private, review, hidden_book])
            session.flush()
            session.add(
                models.AnnotationSource(
                    annotation_id=other_public.id,
                    source_name="weread",
                    source_connection_id="conn-secret",
                    source_annotation_id="ext-1",
                    source_run_id="run-secret",
                )
            )
            session.add(
                models.Annotation(
                    reader_id=1,
                    book_id=BID_MOBI,
                    client_id="cat-reply",
                    annotation_type="note",
                    is_private=False,
                    root_id=other_public.id,
                    chapter="第一章",
                    content="这是回复",
                    author_name="读者甲",
                )
            )
            session.commit()

            with temporary_book_scope(BID_TXT, "private", collector_id=1):
                categories_rsp = self.json("/api/annotations/categories")
                self.assertEqual(categories_rsp["err"], "ok")
                categories = {item["name"]: item for item in categories_rsp["categories"]}
                self.assertIn("外国文学", categories)
                self.assertEqual(categories["外国文学"]["annotation_count"], 3)
                self.assertEqual(categories["外国文学"]["book_count"], 2)
                self.assertEqual(categories["经典"]["annotation_count"], 3)
                self.assertEqual(categories["文学"]["annotation_count"], 3)
                # 仅存在于他人私藏书的标签不能泄露。
                self.assertNotIn("传记", categories)

                detail = self.json("/api/annotations/categories/%s?group_by=book&limit=10" % Q("外国文学"))
                self.assertEqual(detail["err"], "ok")
                self.assertEqual(detail["total"], 3)
                self.assertFalse(detail["has_more"])
                self.assertEqual(len(detail["items"]), 3)
                self.assertEqual(len(detail["groups"]), 2)
                groups = {group["book"]["id"]: group for group in detail["groups"]}
                self.assertEqual(len(groups[BID_EPUB]["annotations"]), 2)
                self.assertEqual(groups[BID_EPUB]["book"]["title"], "百年孤独")
                self.assertEqual(len(groups[BID_MOBI]["annotations"]), 1)
                self.assertEqual(groups[BID_MOBI]["book"]["title"], "安徒生童话")
                body = json.dumps(detail, ensure_ascii=False)
                for hidden in (
                    "他人的私密笔记",
                    "这是书评不是批注",
                    "这是回复",
                    "隐藏私有书里的批注",
                    "conn-secret",
                    "ext-1",
                    "weread:conn-secret:ext-1",
                ):
                    self.assertNotIn(hidden, body)
                other_item = next(item for item in detail["items"] if item["content"] == "他人的公开来源笔记")
                self.assertFalse(other_item["is_mine"])
                self.assertNotIn("sources", other_item)
                self.assertNotIn("client_id", other_item)
                self.assertEqual(other_item["book"]["id"], BID_MOBI)
                self.assertEqual(other_item["cfi"], "epubcfi(/6/4!/4/2)")
                own_item = next(item for item in detail["items"] if item["content"] == "自己的私密笔记")
                self.assertTrue(own_item["can_edit"])
                self.assertTrue(own_item["is_private"])

                first = self.json("/api/annotations/categories/%s?limit=2" % Q("外国文学"))
                self.assertEqual((first["total"], first["has_more"], first["next_cursor"]), (3, True, "2"))
                self.assertEqual(len(first["items"]), 2)
                second = self.json("/api/annotations/categories/%s?limit=2&cursor=2" % Q("外国文学"))
                self.assertEqual((second["has_more"], second["next_cursor"]), (False, None))
                self.assertEqual(len(second["items"]), 1)
        finally:
            self.user.return_value = 1
            self._clear_book_annotations(BID_TXT, BID_MOBI)

    def test_category_browse_validates_parameters_and_returns_empty_states(self):
        empty = self.json("/api/annotations/categories")
        self.assertEqual(empty["err"], "ok")
        self.assertEqual(empty["categories"], [])
        self.assertEqual(empty["total"], 0)

        for index in range(3):
            self._post_local(client_id="cat-page-%d" % index, chapter="第一章", content="分页笔记%d" % index)
        for url in (
            "/api/annotations/categories/%s" % Q("不存在的分类"),
            "/api/annotations/categories/%s" % Q("经" * 101),
            "/api/annotations/categories/%s?limit=abc" % Q("经典"),
            "/api/annotations/categories/%s?limit=0" % Q("经典"),
            "/api/annotations/categories/%s?limit=101" % Q("经典"),
            "/api/annotations/categories/%s?cursor=-1" % Q("经典"),
            "/api/annotations/categories/%s?group_by=bad" % Q("经典"),
        ):
            self.assertEqual(self.json(url)["err"], "params.invalid", url)

        page = self.json("/api/annotations/categories/%s?limit=2" % Q("经典"))
        self.assertEqual((page["err"], page["total"], page["has_more"], page["next_cursor"]), ("ok", 3, True, "2"))
        self.assertEqual(len(page["items"]), 2)
        self.assertTrue(all("book" in item for item in page["items"]))
        rest = self.json("/api/annotations/categories/%s?limit=2&cursor=2" % Q("经典"))
        self.assertEqual((rest["has_more"], rest["next_cursor"], len(rest["items"])), (False, None, 1))


if __name__ == "__main__":
    unittest.main()
