#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import datetime
import json
import unittest
from unittest import mock

from sqlalchemy import create_engine, inspect

from tests.test_main import BID_EPUB, TestApp, TestWithUserLogin, get_db, temporary_book_scope
from tests.test_main import setUpModule as init
from webserver import models
from webserver.handlers.base import BaseHandler
from webserver.migrate_db import compare_and_migrate
from webserver.models import Annotation, AnnotationVote, Reader, ReadingState
from webserver.services import book_reviews as review_service


def setUpModule():
    init()


REVIEW_FIELDS = {
    "id",
    "book_id",
    "reader_id",
    "nickname",
    "avatar",
    "rating",
    "comment",
    "status",
    "update_time",
    "is_own",
}
PRIVATE_REVIEW_FIELDS = REVIEW_FIELDS | {"prev_status", "create_time", "deleted_at"}


class ReviewTestMixin:
    def setUp(self):
        super().setUp()
        self.user.return_value = 1
        self._original_approval = review_service.CONF.get("REVIEW_REQUIRES_APPROVAL", False)
        review_service.CONF["REVIEW_REQUIRES_APPROVAL"] = False
        self._clear()

    def tearDown(self):
        self.user.return_value = 1
        review_service.CONF["REVIEW_REQUIRES_APPROVAL"] = self._original_approval
        self._clear()
        super().tearDown()

    def _clear(self):
        review_service.clear_stats_cache()
        session = get_db()
        annotation_ids = {
            row.id
            for row in session.query(Annotation.id)
            .filter((Annotation.book_id == BID_EPUB) | Annotation.client_id.like(review_service.REVIEW_CLIENT_PREFIX + "%"))
            .all()
        }
        if annotation_ids:
            session.query(AnnotationVote).filter(AnnotationVote.annotation_id.in_(annotation_ids)).delete(
                synchronize_session=False
            )
            session.query(models.AnnotationSource).filter(models.AnnotationSource.annotation_id.in_(annotation_ids)).delete(
                synchronize_session=False
            )
        session.query(Annotation).filter(Annotation.id.in_(annotation_ids)).delete(synchronize_session=False)
        session.query(ReadingState).filter(ReadingState.book_id == BID_EPUB).delete(synchronize_session=False)
        session.query(Reader).filter(Reader.id.in_([1, 2, 3, 4])).update(
            {Reader.allow_review: True}, synchronize_session=False
        )
        session.commit()

    def _post_review(self, rating=8, comment="不错", book_id=BID_EPUB, user_id=None, **extra):
        if user_id is not None:
            self.user.return_value = user_id
        payload = {"rating": rating, "comment": comment}
        payload.update(extra)
        return self.json("/api/book/%d/review" % book_id, method="POST", body=json.dumps(payload))

    def _stats(self, book_id=BID_EPUB):
        return self.json("/api/book/%d/social-stats" % book_id)

    def _reviews(self, book_id=BID_EPUB):
        return self.json("/api/book/%d/reviews" % book_id)

    def _admin_post(self, review_id, action, user_id=1):
        self.user.return_value = user_id
        return self.json("/api/admin/book-reviews", method="POST", body=json.dumps({"id": review_id, "action": action}))


class TestBookReviewMigration(unittest.TestCase):
    def test_old_database_gets_review_columns_and_existing_readers_can_review(self):
        engine = create_engine("sqlite://")
        models.Base.metadata.create_all(engine)
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO readers (id, username, allow_review, session_version) VALUES (1, 'legacy', 1, 0)"
            )
            conn.exec_driver_sql("ALTER TABLE readers DROP COLUMN allow_review")
            for column in ("rating", "review_status", "review_prev_status", "deleted_at"):
                conn.exec_driver_sql("ALTER TABLE annotations DROP COLUMN %s" % column)

        self.assertTrue(compare_and_migrate(engine))

        inspector = inspect(engine)
        reader_columns = {column["name"] for column in inspector.get_columns("readers")}
        annotation_columns = {column["name"] for column in inspector.get_columns("annotations")}
        self.assertIn("allow_review", reader_columns)
        self.assertTrue({"rating", "review_status", "review_prev_status", "deleted_at"} <= annotation_columns)
        with engine.connect() as conn:
            value = conn.exec_driver_sql("SELECT allow_review FROM readers WHERE id = 1").scalar()
        self.assertEqual(bool(value), True)

    def test_syncdb_adds_review_columns_to_existing_tables(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        models.Base.metadata.create_all(engine)
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO readers (id, username, allow_review, session_version) VALUES (1, 'legacy', 1, 0)"
            )
            conn.exec_driver_sql("ALTER TABLE readers DROP COLUMN allow_review")
            conn.exec_driver_sql(
                "INSERT INTO annotations "
                "(reader_id, book_id, annotation_type, is_private, create_time, update_time) "
                "VALUES (1, 1, 'highlight', 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            )
            for column in ("rating", "review_status", "review_prev_status", "deleted_at"):
                conn.exec_driver_sql("ALTER TABLE annotations DROP COLUMN %s" % column)

        models.user_syncdb(engine)
        models.user_syncdb(engine)

        inspector = inspect(engine)
        reader_columns = {column["name"] for column in inspector.get_columns("readers")}
        annotation_columns = {column["name"] for column in inspector.get_columns("annotations")}
        self.assertIn("allow_review", reader_columns)
        self.assertTrue({"rating", "review_status", "review_prev_status", "deleted_at"} <= annotation_columns)
        with engine.connect() as conn:
            allow_review = conn.exec_driver_sql("SELECT allow_review FROM readers WHERE id = 1").scalar()
            rating = conn.exec_driver_sql("SELECT rating FROM annotations WHERE reader_id = 1").scalar()
        self.assertEqual(bool(allow_review), True)
        self.assertIsNone(rating)


class TestBookReviewGuest(TestApp):
    def setUp(self):
        super().setUp()
        review_service.clear_stats_cache()
        self.user_patch = mock.patch.object(BaseHandler, "user_id", return_value=None)
        self.user_patch.start()

    def tearDown(self):
        self.user_patch.stop()
        review_service.clear_stats_cache()
        super().tearDown()

    def test_guest_can_read_stats_and_reviews_but_cannot_write(self):
        stats = self.json("/api/book/%d/social-stats" % BID_EPUB)
        self.assertEqual(stats["err"], "ok")
        self.assertIn("rating_average", stats)
        reviews = self.json("/api/book/%d/reviews" % BID_EPUB)
        self.assertEqual(reviews["err"], "ok")
        self.assertEqual(reviews["reviews"], [])

        self.assertEqual(
            self.json("/api/book/%d/review" % BID_EPUB)["err"],
            "user.need_login",
        )
        self.assertEqual(
            self.json("/api/book/%d/review" % BID_EPUB, method="POST", body=json.dumps({"rating": 8, "comment": ""}))["err"],
            "user.need_login",
        )
        self.assertEqual(
            self.json("/api/book/%d/review" % BID_EPUB, method="DELETE")["err"],
            "user.need_login",
        )
        self.assertEqual(self.json("/api/admin/book-reviews")["err"], "user.need_login")
        self.assertEqual(
            self.json("/api/admin/book-reviews", method="POST", body=json.dumps({"id": 1, "action": "approve"}))["err"],
            "user.need_login",
        )


class TestBookReviews(ReviewTestMixin, TestWithUserLogin):
    def test_submit_validation_upsert_and_edit(self):
        for rating in (-1, 11, 5.5, "5", True, None):
            response = self._post_review(rating=rating, user_id=2)
            self.assertEqual(response["err"], "params.invalid", rating)

        too_long = self._post_review(rating=8, comment="x" * 5001, user_id=2)
        self.assertEqual(too_long["err"], "params.invalid")
        self.assertEqual(self._post_review(rating=8, comment="x" * 5000, user_id=2)["err"], "ok")
        self.assertEqual(
            self.json("/api/book/%d/review" % BID_EPUB, method="POST", body="not json")["err"],
            "params.invalid",
        )

        self._clear()
        first = self._post_review(rating=8, comment="第一次", user_id=2)
        self.assertEqual(first["err"], "ok")
        self.assertEqual(first["review"]["rating"], 8)
        self.assertEqual(first["review"]["status"], "approved")
        review_id = first["review"]["id"]

        second = self._post_review(rating=6, comment="修改后", user_id=2)
        self.assertEqual(second["err"], "ok")
        self.assertEqual(second["review"]["id"], review_id)
        self.assertEqual(second["review"]["rating"], 6)
        self.assertEqual(second["review"]["comment"], "修改后")
        session = get_db()
        rows = session.query(Annotation).filter(Annotation.book_id == BID_EPUB).all()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].annotation_type, "book_comment")
        self.assertEqual(rows[0].client_id, "review:2")
        self.assertFalse(rows[0].is_private)

        own = self.json("/api/book/%d/review" % BID_EPUB)
        self.assertEqual(own["err"], "ok")
        self.assertEqual(own["review"]["rating"], 6)
        self.assertEqual(self._post_review(rating=0, comment="", user_id=3)["err"], "ok")
        self.assertEqual(self._post_review(rating=10, comment="", user_id=4)["err"], "ok")

    def test_review_is_isolated_from_generic_annotation_endpoints(self):
        created = self._post_review(rating=9, comment="书评内容", user_id=2)
        self.assertEqual(created["err"], "ok")
        review_id = created["review"]["id"]
        self.user.return_value = 2

        listing = self.json("/api/book/%d/annotations" % BID_EPUB)
        self.assertEqual(listing["annotations"], [])
        self.assertEqual(self.json("/api/book/%d/annotations?view=book" % BID_EPUB)["items"], [])
        self.assertEqual(self.json("/api/book/%d/annotations?view=mine" % BID_EPUB)["items"], [])
        self.assertEqual(self.json("/api/book/%d/annotations/summary?chapter=x" % BID_EPUB)["items"], [])
        self.assertEqual(self.json("/api/annotations")["annotations"], [])
        self.assertEqual(self.json("/api/annotations/export")["export"]["annotations"], [])

        legacy_client = self.json(
            "/api/book/%d/annotations" % BID_EPUB,
            method="POST",
            body=json.dumps(
                {
                    "annotation_type": "book_comment",
                    "client_id": "review:2",
                    "content": "尝试占用",
                    "is_private": False,
                }
            ),
        )
        self.assertEqual(legacy_client["err"], "params.invalid")

        for method, url, body in (
            ("PUT", "/api/book/%d/annotations/%d" % (BID_EPUB, review_id), json.dumps({"content": "绕过"})),
            ("DELETE", "/api/book/%d/annotations/%d" % (BID_EPUB, review_id), None),
            ("GET", "/api/book/%d/annotations/%d" % (BID_EPUB, review_id), None),
            ("GET", "/api/book/%d/annotations/%d/replies" % (BID_EPUB, review_id), None),
            ("PUT", "/api/book/%d/annotations/%d/vote" % (BID_EPUB, review_id), json.dumps({"value": 1})),
        ):
            kwargs = {"method": method}
            if body is not None:
                kwargs["body"] = body
            response = self.json(url, **kwargs)
            self.assertEqual(response["err"], "annotation.not_found", (method, url))

        legacy = self.json(
            "/api/book/%d/annotations" % BID_EPUB,
            method="POST",
            body=json.dumps(
                {
                    "annotation_type": "book_comment",
                    "client_id": "legacy-book-comment",
                    "content": "旧整书评论",
                    "is_private": False,
                }
            ),
        )
        self.assertEqual(legacy["err"], "ok")
        self.assertEqual(len(self.json("/api/book/%d/annotations" % BID_EPUB)["annotations"]), 1)
        self.assertEqual(len(self._reviews()["reviews"]), 1)
        self.user.return_value = 1
        admin_list = self.json("/api/admin/book-reviews")
        self.assertEqual([item["id"] for item in admin_list["reviews"]], [review_id])

    def test_soft_delete_and_resubmit(self):
        created = self._post_review(rating=7, comment="待删", user_id=2)
        review_id = created["review"]["id"]
        self.assertEqual(self._stats()["recommend_count"], 1)

        deleted = self.json("/api/book/%d/review" % BID_EPUB, method="DELETE")
        self.assertEqual((deleted["err"], deleted["deleted"]), ("ok", True))
        self.assertEqual(self._stats()["recommend_count"], 0)
        self.assertEqual(self.json("/api/book/%d/review" % BID_EPUB)["review"], None)
        self.assertEqual(self._reviews()["reviews"], [])
        self.assertEqual(self.json("/api/book/%d/review" % BID_EPUB, method="DELETE")["err"], "review.not_found")
        session = get_db()
        row = session.get(Annotation, review_id)
        self.assertIsNotNone(row)
        self.assertIsNotNone(row.deleted_at)

        restored = self._post_review(rating=9, comment="重新提交", user_id=2)
        self.assertEqual(restored["err"], "ok")
        self.assertEqual(restored["review"]["id"], review_id)
        self.assertEqual(restored["review"]["rating"], 9)
        self.assertEqual(restored["review"]["comment"], "重新提交")
        self.assertIsNone(get_db().get(Annotation, review_id).deleted_at)
        self.assertEqual(self._stats()["recommend_count"], 1)

    def test_moderation_state_machine_and_visibility(self):
        review_service.CONF["REVIEW_REQUIRES_APPROVAL"] = True
        pending = self._post_review(rating=8, comment="待审", user_id=2)
        self.assertEqual(pending["review"]["status"], "pending")
        pending_id = pending["review"]["id"]
        approved = self._post_review(rating=6, comment="通过", user_id=3)
        self.assertEqual(approved["review"]["status"], "pending")
        approved_id = approved["review"]["id"]
        self.user.return_value = 1
        self.assertEqual(self._admin_post(approved_id, "approve")["review"]["status"], "approved")

        # 游客只看到已通过书评。
        self.user.return_value = None
        guest = self._reviews()
        self.assertEqual([item["id"] for item in guest["reviews"]], [approved_id])
        self.assertEqual(guest["total"], 1)
        self.assertEqual(self._stats()["recommend_count"], 1)

        # 作者自己看到自己的待审记录并置顶，看不到别人的待审。
        self.user.return_value = 2
        mine = self._reviews()
        self.assertEqual([item["id"] for item in mine["reviews"]], [pending_id, approved_id])
        self.assertEqual(mine["total"], 2)
        self.assertEqual(mine["reviews"][0]["status"], "pending")
        self.assertTrue(mine["reviews"][0]["is_own"])

        self.user.return_value = 3
        other = self._reviews()
        self.assertEqual([item["id"] for item in other["reviews"]], [approved_id])
        self.assertEqual(other["total"], 1)

        # 普通读者无权访问审核接口。
        self.assertEqual(self.json("/api/admin/book-reviews")["err"], "permission.not_admin")
        self.assertEqual(self._admin_post(pending_id, "approve", user_id=2)["err"], "permission.not_admin")

        # 隐藏待审记录，恢复时还原隐藏前的 pending 状态。
        self.user.return_value = 1
        hidden = self._admin_post(pending_id, "hide")
        self.assertEqual(hidden["review"]["status"], "hidden")
        self.assertEqual(hidden["review"]["prev_status"], "pending")
        self.user.return_value = 2
        self.assertEqual(self._reviews()["reviews"][0]["status"], "hidden")
        self.user.return_value = None
        self.assertEqual([item["id"] for item in self._reviews()["reviews"]], [approved_id])
        self.user.return_value = 1
        restored = self._admin_post(pending_id, "restore")
        self.assertEqual(restored["review"]["status"], "pending")
        self.assertIsNone(restored["review"]["prev_status"])
        self.assertEqual(self._admin_post(pending_id, "restore")["err"], "params.invalid")

        # 通过 -> 隐藏 -> 恢复：恢复为 approved。
        self.assertEqual(self._admin_post(pending_id, "approve")["review"]["status"], "approved")
        self.assertEqual(self._admin_post(pending_id, "hide")["review"]["prev_status"], "approved")
        self.assertEqual(self._admin_post(pending_id, "restore")["review"]["status"], "approved")
        # 隐藏状态下可直接通过。
        self._admin_post(pending_id, "hide")
        self.assertEqual(self._admin_post(pending_id, "approve")["review"]["status"], "approved")

        # 审核列表状态过滤与参数校验。
        self.assertEqual(self.json("/api/admin/book-reviews?status=approved")["total"], 2)
        self._admin_post(approved_id, "hide")
        hidden_total = self.json("/api/admin/book-reviews?status=hidden")["total"]
        self.assertEqual(hidden_total, 1)
        self.assertEqual(self.json("/api/admin/book-reviews?status=bogus")["err"], "params.invalid")
        self.assertEqual(
            self.json("/api/admin/book-reviews", method="POST", body=json.dumps({"id": "x"}))["err"], "params.invalid"
        )
        self.assertEqual(self._admin_post(approved_id, "bogus")["err"], "params.invalid")
        self.assertEqual(self._admin_post(999999, "approve")["err"], "review.not_found")
        invalid_page = self.json("/api/admin/book-reviews?page=abc")
        self.assertEqual(invalid_page["err"], "params.invalid")

        # 物理删除同时清理投票。
        session = get_db()
        session.add(AnnotationVote(annotation_id=approved_id, reader_id=2, value=1))
        session.commit()
        deleted = self._admin_post(approved_id, "delete")
        self.assertEqual((deleted["err"], deleted["deleted"]), ("ok", True))
        session = get_db()
        self.assertIsNone(session.get(Annotation, approved_id))
        self.assertEqual(session.query(AnnotationVote).filter(AnnotationVote.annotation_id == approved_id).count(), 0)
        self.assertEqual(self._admin_post(approved_id, "delete")["err"], "review.not_found")

    def test_banned_reader_and_admin_user_switch(self):
        self._post_review(rating=8, comment="正常", user_id=2)
        self.user.return_value = 1
        disable = self.json("/api/admin/users", method="POST", body=json.dumps({"id": 2, "allow_review": False}))
        self.assertEqual(disable["err"], "ok")
        users = self.json("/api/admin/users?page=1&num=100")
        user2 = next(user for user in users["users"]["items"] if user["id"] == 2)
        self.assertIs(user2["allow_review"], False)

        self.user.return_value = 2
        banned = self._post_review(rating=9, comment="被禁", user_id=2)
        self.assertEqual(banned["err"], "review.banned")
        self.user.return_value = 1
        invalid = self.json("/api/admin/users", method="POST", body=json.dumps({"id": 2, "allow_review": "yes"}))
        self.assertEqual(invalid["err"], "params.invalid")
        enabled = self.json("/api/admin/users", method="POST", body=json.dumps({"id": 2, "allow_review": True}))
        self.assertEqual(enabled["err"], "ok")
        self.assertEqual(self._post_review(rating=9, comment="恢复", user_id=2)["err"], "ok")

    def test_service_upsert_enforces_review_ban_for_direct_callers(self):
        created = self._post_review(rating=8, comment="禁评前", user_id=2)
        review_id = created["review"]["id"]
        session = get_db()
        reader2 = session.get(Reader, 2)
        reader2.allow_review = False
        reader3 = session.get(Reader, 3)
        reader3.allow_review = False
        session.commit()

        with self.assertRaises(review_service.ReviewBannedError):
            review_service.BookReviewService.upsert(session, BID_EPUB, reader2, 1, "绕过禁评")
        with self.assertRaises(review_service.ReviewBannedError):
            review_service.BookReviewService.upsert(session, BID_EPUB, reader3, 5, "新书评")
        session.rollback()
        row = session.get(Annotation, review_id)
        self.assertEqual((row.rating, row.content), (8, "禁评前"))
        self.assertIsNone(
            session.query(Annotation)
            .filter(
                Annotation.book_id == BID_EPUB,
                Annotation.reader_id == 3,
                Annotation.rating.isnot(None),
            )
            .first()
        )

    def test_hidden_review_stays_hidden_after_author_edit_and_resubmit(self):
        for requires_approval in (False, True):
            with self.subTest(requires_approval=requires_approval):
                self._clear()
                review_service.CONF["REVIEW_REQUIRES_APPROVAL"] = requires_approval
                submitted = self._post_review(rating=8, comment="原始内容", user_id=2)
                self.assertEqual(submitted["err"], "ok")
                review_id = submitted["review"]["id"]
                expected_prev = "pending" if requires_approval else "approved"
                self.assertEqual(submitted["review"]["status"], expected_prev)

                self.user.return_value = 1
                hidden = self._admin_post(review_id, "hide")
                self.assertEqual(hidden["review"]["status"], "hidden")

                # 作者编辑：仍保持隐藏，不因审核开关关闭而直接公开，隐藏前状态保留。
                edited = self._post_review(rating=10, comment="编辑后", user_id=2)
                self.assertEqual(edited["err"], "ok")
                self.assertEqual(edited["review"]["status"], "hidden")
                session = get_db()
                row = session.get(Annotation, review_id)
                self.assertEqual((row.rating, row.content), (10, "编辑后"))
                self.assertEqual(row.review_status, "hidden")
                self.assertEqual(row.review_prev_status, expected_prev)
                self.assertEqual(self._stats()["recommend_count"], 0)
                self.assertEqual(self._stats()["rating_count"], 0)
                self.user.return_value = None
                self.assertEqual(self._reviews()["reviews"], [])
                self.user.return_value = 2
                self.assertEqual(self._reviews()["reviews"][0]["status"], "hidden")

                # 作者删除后重新提交：仍保持隐藏，隐藏前状态保留。
                self.assertEqual(self.json("/api/book/%d/review" % BID_EPUB, method="DELETE")["err"], "ok")
                resubmitted = self._post_review(rating=7, comment="删除后重提", user_id=2)
                self.assertEqual(resubmitted["err"], "ok")
                self.assertEqual(resubmitted["review"]["status"], "hidden")
                session = get_db()
                row = session.get(Annotation, review_id)
                self.assertEqual(row.content, "删除后重提")
                self.assertEqual(row.review_status, "hidden")
                self.assertEqual(row.review_prev_status, expected_prev)
                self.assertIsNone(row.deleted_at)
                self.assertEqual(self._stats()["recommend_count"], 0)
                self.user.return_value = None
                self.assertEqual(self._reviews()["reviews"], [])

                # 管理员恢复后回到隐藏前状态；若为 pending 仍需通过后才公开。
                self.user.return_value = 1
                restored = self._admin_post(review_id, "restore")
                self.assertEqual(restored["review"]["status"], expected_prev)
                if requires_approval:
                    self.user.return_value = None
                    self.assertEqual(self._reviews()["reviews"], [])
                    self.user.return_value = 1
                    approved = self._admin_post(review_id, "approve")
                    self.assertEqual(approved["review"]["status"], "approved")
                self.user.return_value = None
                self.assertEqual([item["id"] for item in self._reviews()["reviews"]], [review_id])
                self.assertEqual(self._stats()["recommend_count"], 1)
        review_service.CONF["REVIEW_REQUIRES_APPROVAL"] = False

    def test_review_list_privacy_and_payload_whitelist(self):
        self._post_review(rating=8, comment="公开书评", user_id=2)
        self.user.return_value = 1
        admin_item = self.json("/api/admin/book-reviews")["reviews"][0]
        self.assertEqual(set(admin_item), PRIVATE_REVIEW_FIELDS)

        self.user.return_value = None
        public_item = self._reviews()["reviews"][0]
        self.assertEqual(set(public_item), REVIEW_FIELDS)
        dumped = json.dumps(self._reviews(), ensure_ascii=False)
        for field in ("email", "username", "permission", "extra", "password", "admin"):
            self.assertNotIn('"%s"' % field, dumped)
        self.assertTrue(public_item["nickname"])

    def test_admin_settings_approval_switch(self):
        self.assertEqual(self.json("/api/admin/settings")["settings"]["REVIEW_REQUIRES_APPROVAL"], False)
        self.assertEqual(
            self.json("/api/admin/settings", method="POST", body=json.dumps({"REVIEW_REQUIRES_APPROVAL": "yes"}))["err"],
            "params.review_requires_approval",
        )
        updated = self.json("/api/admin/settings", method="POST", body=json.dumps({"REVIEW_REQUIRES_APPROVAL": True}))
        self.assertEqual(updated["err"], "ok")
        self.assertIs(self.json("/api/admin/settings")["settings"]["REVIEW_REQUIRES_APPROVAL"], True)
        self.assertEqual(self._post_review(rating=8, comment="", user_id=2)["review"]["status"], "pending")
        self.user.return_value = 1
        reset = self.json("/api/admin/settings", method="POST", body=json.dumps({"REVIEW_REQUIRES_APPROVAL": False}))
        self.assertEqual(reset["err"], "ok")

    def test_stats_cache_and_invalidation(self):
        review_service.clear_stats_cache()
        initial = self._stats()
        self.assertEqual(
            (initial["reading_count"], initial["finished_count"], initial["favorite_count"], initial["recommend_count"]),
            (0, 0, 0, 0),
        )
        self.assertIsNone(initial["rating_average"])

        # 收藏与阅读状态变化立即失效缓存。
        self.assertEqual(
            self.json("/api/book/%d/favorite" % BID_EPUB, method="POST", body=json.dumps({"favorite": True}))["err"], "ok"
        )
        self.assertEqual(self._stats()["favorite_count"], 1)
        self.assertEqual(
            self.json("/api/book/%d/readstate" % BID_EPUB, method="POST", body=json.dumps({"read_state": 1}))["err"], "ok"
        )
        self.assertEqual(self._stats()["reading_count"], 1)
        self.assertEqual(
            self.json("/api/book/%d/readstate" % BID_EPUB, method="POST", body=json.dumps({"read_state": 2}))["err"], "ok"
        )
        latest = self._stats()
        self.assertEqual((latest["reading_count"], latest["finished_count"]), (0, 1))

        # 书评写入、审核、隐藏与软删除立即失效缓存。
        first = self._post_review(rating=8, comment="八分", user_id=2)
        first_id = first["review"]["id"]
        self._post_review(rating=6, comment="六分", user_id=3)
        stats = self._stats()
        self.assertEqual((stats["rating_count"], stats["recommend_count"], stats["rating_average"]), (2, 2, 7.0))
        self.user.return_value = 1
        self._admin_post(first_id, "hide")
        stats = self._stats()
        self.assertEqual((stats["rating_count"], stats["recommend_count"], stats["rating_average"]), (1, 1, 6.0))
        self._admin_post(first_id, "delete")
        self.assertEqual(self._stats()["rating_count"], 1)
        self.user.return_value = 4
        self._post_review(rating=4, comment="", user_id=4)
        self.assertEqual(self._stats()["rating_average"], 5.0)
        self.json("/api/book/%d/review" % BID_EPUB, method="DELETE")
        self.assertEqual(self._stats()["rating_count"], 1)

        # 直接写库不触发失效时会读取缓存，显式失效后刷新。
        session = get_db()
        session.add(
            Annotation(
                reader_id=3,
                book_id=BID_EPUB,
                client_id="direct-insert",
                annotation_type="book_comment",
                rating=10,
                review_status="approved",
                content="直接插入",
                is_private=False,
            )
        )
        session.commit()
        self.assertEqual(self._stats()["rating_count"], 1)
        review_service.BookReviewService.invalidate_stats(BID_EPUB)
        self.assertEqual(self._stats()["rating_count"], 2)

    def test_moderation_renews_recommendation_only_on_status_change(self):
        review_id = self._post_review(comment="待恢复", user_id=2)["review"]["id"]
        session = get_db()
        row = session.get(Annotation, review_id)
        row.update_time = datetime.datetime.now() - datetime.timedelta(days=8)
        session.commit()
        service = review_service.BookReviewService
        self.assertEqual(service.recent_recommendations(session, [BID_EPUB]), [])
        service.moderate(session, row, "hide")
        hidden_at = row.update_time
        self.assertGreater(hidden_at, datetime.datetime.now() - datetime.timedelta(minutes=1))
        service.moderate(session, row, "hide")
        self.assertEqual(row.update_time, hidden_at)
        service.moderate(session, row, "restore")
        self.assertEqual(service.recent_recommendations(session, [BID_EPUB], limit=1), [row])
        self.assertEqual(service.recent_recommendations(session, [BID_EPUB], limit=0), [])
        self.assertEqual(service.recent_recommendations(session, [BID_EPUB + 1]), [])

    def test_recent_recommendations_dedup_visibility_and_ttl(self):
        self._post_review(rating=8, comment="书一旧", user_id=2, book_id=1)
        self._post_review(rating=7, comment="书一新", user_id=3, book_id=1)
        self._post_review(rating=6, comment="书二", user_id=2, book_id=2)

        index = self.json("/api/index?random=0&recent=0")
        pairs = [(item["book_id"], item["comment"]) for item in index["recent_reviews"]]
        self.assertIn((1, "书一新"), pairs)
        self.assertIn((2, "书二"), pairs)
        self.assertEqual([book_id for book_id, _ in pairs].count(1), 1)
        self.assertEqual(index["recent_reviews_count"], len(pairs))
        self.assertIn("book", index["recent_reviews"][0])

        # 过期、待审、隐藏和软删除的书评不进入近期推荐。
        session = get_db()
        old = session.query(Annotation).filter(Annotation.book_id == 1, Annotation.reader_id == 3).one()
        old.update_time = datetime.datetime.now() - datetime.timedelta(days=8)
        session.commit()
        review_service.CONF["REVIEW_REQUIRES_APPROVAL"] = True
        self._post_review(rating=9, comment="新书三待审", user_id=2, book_id=3)
        index = self.json("/api/index?random=0&recent=0")
        pairs = [(item["book_id"], item["comment"]) for item in index["recent_reviews"]]
        self.assertNotIn((1, "书一新"), pairs)
        self.assertNotIn((3, "新书三待审"), pairs)
        review_service.CONF["REVIEW_REQUIRES_APPROVAL"] = False

        # 私藏书仅对所有者与管理员展示。
        with temporary_book_scope(2, "private", collector_id=2):
            self.user.return_value = 1
            pairs = [
                (item["book_id"], item["comment"]) for item in self.json("/api/index?random=0&recent=0")["recent_reviews"]
            ]
            self.assertIn((2, "书二"), pairs)
            self.user.return_value = 3
            pairs = [
                (item["book_id"], item["comment"]) for item in self.json("/api/index?random=0&recent=0")["recent_reviews"]
            ]
            self.assertNotIn((2, "书二"), pairs)
            self.user.return_value = 2
            pairs = [
                (item["book_id"], item["comment"]) for item in self.json("/api/index?random=0&recent=0")["recent_reviews"]
            ]
            self.assertIn((2, "书二"), pairs)
            self.user.return_value = None
            pairs = [
                (item["book_id"], item["comment"]) for item in self.json("/api/index?random=0&recent=0")["recent_reviews"]
            ]
            self.assertNotIn((2, "书二"), pairs)

    def test_private_book_visibility_for_writes_and_reads(self):
        created = self._post_review(rating=8, comment="私藏", user_id=2)
        review_id = created["review"]["id"]
        with temporary_book_scope(BID_EPUB, "private", collector_id=2):
            for method, url, body in (
                ("GET", "/api/book/%d/social-stats" % BID_EPUB, None),
                ("GET", "/api/book/%d/reviews" % BID_EPUB, None),
            ):
                self.user.return_value = None
                self.assertEqual(self.json(url)["err"], "book.not_found")
                self.user.return_value = 3
                self.assertEqual(self.json(url)["err"], "book.not_found")

            for method, url, body in (
                ("GET", "/api/book/%d/review" % BID_EPUB, None),
                ("POST", "/api/book/%d/review" % BID_EPUB, json.dumps({"rating": 5, "comment": ""})),
                ("DELETE", "/api/book/%d/review" % BID_EPUB, None),
            ):
                self.user.return_value = 3
                kwargs = {"method": method}
                if body is not None:
                    kwargs["body"] = body
                self.assertEqual(self.json(url, **kwargs)["err"], "params.book.invalid")

            self.user.return_value = 2
            self.assertEqual(self._stats()["recommend_count"], 1)
            self.assertEqual(len(self._reviews()["reviews"]), 1)
            self.assertEqual(self._post_review(rating=9, comment="所有者修改", user_id=2)["err"], "ok")
            self.user.return_value = 1
            self.assertEqual(self._stats()["recommend_count"], 1)

        reply_attempt = self.json(
            "/api/book/%d/annotations" % BID_EPUB,
            method="POST",
            body=json.dumps({"root_id": review_id, "client_id": "reply-on-review", "content": "回复书评"}),
        )
        self.assertEqual(reply_attempt["err"], "annotation.not_found")
        self.assertEqual(self._stats(999999)["err"], "book.not_found")
        self.assertEqual(self.json("/api/book/999999/reviews")["err"], "book.not_found")
        self.assertEqual(self._post_review(rating=8, comment="", book_id=999999, user_id=2)["err"], "params.book.invalid")
        self.assertEqual(self.json("/api/book/999999/review")["err"], "params.book.invalid")

    def test_pagination_limits_and_non_admin_access(self):
        for index in range(3):
            self._post_review(rating=index + 5, comment="读者%d" % (index + 2), user_id=2 + index)
        self.user.return_value = 1
        page = self.json("/api/admin/book-reviews?page=1&page_size=2")
        self.assertEqual(page["total"], 3)
        self.assertEqual(len(page["reviews"]), 2)
        page2 = self.json("/api/admin/book-reviews?page=2&page_size=2")
        self.assertEqual(len(page2["reviews"]), 1)
        self.assertEqual(self.json("/api/admin/book-reviews?page_size=abc")["err"], "params.invalid")
        self.user.return_value = 2
        self.assertEqual(self.json("/api/admin/book-reviews")["err"], "permission.not_admin")


if __name__ == "__main__":
    unittest.main()
