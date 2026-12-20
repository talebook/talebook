#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import json
import unittest
import uuid
from unittest import mock

from tests.test_main import BID_EPUB, TestApp, TestWithUserLogin, get_db, temporary_book_scope
from tests.test_main import setUpModule as init
from webserver import kobo, models
from webserver.handlers.base import BaseHandler


def setUpModule():
    init()


DEVICE_HEADERS = {"X-Kobo-Deviceid": "kobo-device-001", "X-Kobo-Devicemodel": "Kobo Clara 2E"}
EPUB_QUOTE = "奥雷连诺上校发动了三十二次武装起义，三十二次都遭到了失败。"


class TestKoboHelpers(unittest.TestCase):
    def test_sync_token_is_owner_scoped(self):
        token = kobo.new_sync_token(7)
        self.assertTrue(kobo.sync_token_matches(token, 7))
        self.assertFalse(kobo.sync_token_matches(token, 8))
        for invalid in ("", "not-base64", "a.b", None, "e30="):
            self.assertFalse(kobo.sync_token_matches(invalid, 7))

    def test_color_and_uuid_normalization(self):
        self.assertEqual(kobo.color_to_kobo("yellow"), "#F6F3B3")
        self.assertEqual(kobo.color_to_kobo("#abc"), "#AABBCC")
        self.assertEqual(kobo.color_from_kobo("#f6f3b3"), "yellow")
        self.assertEqual(kobo.color_from_kobo("#ABC"), "#AABBCC")
        dashed = "7AEB35B8-1607-4571-88E6-F78A86678BBA"
        self.assertEqual(kobo.dashed_uuid("7aeb35b81607457188e6f78a86678bba"), dashed.lower())
        self.assertEqual(kobo.compact_uuid(dashed), "7aeb35b81607457188e6f78a86678bba")

    def test_locations_are_bounded_and_normalized(self):
        location = {
            "span": {
                "chapterFilename": "OEBPS/ch1.xhtml",
                "chapterTitle": "Chapter 1",
                "chapterProgress": 0.5,
                "startPath": "span#kobo\\.1\\.1",
                "startChar": -1,
                "endPath": "span#kobo\\.1\\.1",
                "endChar": 5,
            }
        }
        normalized = kobo.normalize_location(location)
        self.assertEqual(normalized["span"]["startChar"], 0)
        self.assertEqual(normalized["span"]["chapterProgress"], 0.5)
        self.assertEqual(kobo.location_from_text(kobo.location_to_text(normalized)), normalized)
        self.assertIsNone(kobo.normalize_location({"span": {"chapterFilename": "x", "startPath": 3}}))
        self.assertIsNone(kobo.normalize_location({"span": {"chapterFilename": "x" * 2048}}))

    def test_annotation_type_and_etag(self):
        self.assertEqual(kobo.annotation_type_from_kobo({"type": "dogear"}), "bookmark")
        self.assertEqual(kobo.annotation_type_from_kobo({"type": "highlight", "highlightedText": "x"}), "highlight")
        self.assertEqual(kobo.annotation_type_from_kobo({"type": "note", "highlightedText": "x", "noteText": "n"}), "note")
        self.assertEqual(kobo.kobo_annotation_type("bookmark", ""), "dogear")
        self.assertEqual(kobo.kobo_annotation_type("highlight", "n"), "note")
        payload = [{"id": "a", "type": "highlight", "highlightedText": "x", "location": {}}]
        etag = kobo.payload_etag(payload)
        self.assertEqual(etag, kobo.payload_etag(payload))
        self.assertEqual(kobo.normalize_etag('W/"abc"'), "abc")

    def test_request_summary_redacts_sync_token(self):
        from webserver.handlers.kobo import KoboBaseHandler

        handler = object.__new__(KoboBaseHandler)
        handler.request = mock.Mock(method="GET", uri="/kobo/secret-token/v1/library/sync?x=1", remote_ip="127.0.0.1")
        summary = handler._request_summary()
        self.assertNotIn("secret-token", summary)
        self.assertIn("/kobo/[redacted]/v1/library/sync?x=1", summary)


class TestKoboAnonymous(TestApp):
    def test_token_management_requires_login(self):
        assert self.json("/api/user/kobo", method="POST", body="{}")["err"] == "user.need_login"


class TestKoboSync(TestWithUserLogin):
    def setUp(self):
        super().setUp()
        self.user.return_value = 1
        self._clear()
        self.token = self._create_token()

    def tearDown(self):
        self._clear()
        super().tearDown()

    def _clear(self):
        session = get_db()
        annotation_ids = [
            annotation.id for annotation in session.query(models.Annotation).filter(models.Annotation.book_id == BID_EPUB).all()
        ]
        if annotation_ids:
            session.query(models.AnnotationSource).filter(
                models.AnnotationSource.annotation_id.in_(annotation_ids)
            ).delete(synchronize_session=False)
            session.query(models.Annotation).filter(models.Annotation.id.in_(annotation_ids)).delete(synchronize_session=False)
        session.query(models.KoboToken).filter(models.KoboToken.reader_id.in_([1, 2])).delete(synchronize_session=False)
        session.query(models.KoboDevice).filter(models.KoboDevice.reader_id.in_([1, 2])).delete(synchronize_session=False)
        session.query(models.KoboSyncedBook).filter(models.KoboSyncedBook.reader_id.in_([1, 2])).delete(
            synchronize_session=False
        )
        session.query(models.KoboReadingState).filter(models.KoboReadingState.reader_id.in_([1, 2])).delete(
            synchronize_session=False
        )
        session.query(models.ReadingState).filter(
            models.ReadingState.reader_id.in_([1, 2]), models.ReadingState.book_id == BID_EPUB
        ).delete(synchronize_session=False)
        session.commit()

    def _create_token(self):
        data = self.json("/api/user/kobo", method="POST", body="{}")
        self.assertEqual(data["err"], "ok")
        self.assertTrue(data["token"])
        self.assertEqual(data["endpoint_path"], "/kobo/" + data["token"])
        return data["token"]

    def _kobo(self, path, method="GET", headers=None, body=None):
        merged = {**DEVICE_HEADERS, **(headers or {})}
        if body is not None and not isinstance(body, bytes):
            body = json.dumps(body).encode("utf-8")
            merged.setdefault("Content-Type", "application/json")
        return self.fetch("/kobo/%s%s" % (self.token, path), method=method, headers=merged, body=body, request_timeout=60)

    def _kobo_json(self, path, method="GET", headers=None, body=None):
        rsp = self._kobo(path, method=method, headers=headers, body=body)
        self.assertIn(rsp.code, (200, 204, 304, 400, 401, 403, 404, 413, 422))
        data = json.loads(rsp.body) if rsp.body else None
        return rsp, data

    def _reading(self, path, method="GET", headers=None, body=None, device_headers=True):
        merged = dict(DEVICE_HEADERS) if device_headers else {}
        merged.update(headers or {})
        if body is not None and not isinstance(body, bytes):
            body = json.dumps(body).encode("utf-8")
            merged.setdefault("Content-Type", "application/json")
        return self.fetch(path, method=method, headers=merged, body=body, request_timeout=60)

    def _book_uuid(self, book_id=BID_EPUB):
        return kobo.dashed_uuid(self.get_app().settings["cache"].field_for("uuid", book_id))

    def _kobo_base(self):
        return self.get_url("/kobo/%s" % self.token).rstrip("/")

    def _sync(self, synctoken=None, device="kobo-device-001", headers=None):
        merged = {"X-Kobo-Deviceid": device}
        if synctoken is not None:
            merged["x-kobo-synctoken"] = synctoken
        merged.update(headers or {})
        rsp = self._kobo("/v1/library/sync", headers=merged)
        self.assertEqual(rsp.code, 200)
        return rsp, json.loads(rsp.body)

    def _init_device(self, device="kobo-device-001"):
        rsp = self._kobo("/v1/initialization", headers={"X-Kobo-Deviceid": device})
        self.assertEqual(rsp.code, 200)
        return json.loads(rsp.body)

    def test_token_lifecycle_and_initialization(self):
        initial = self.json("/api/user/kobo")
        self.assertEqual(initial["err"], "ok")
        self.assertEqual(initial["token"], self.token)
        resources = self._init_device()["Resources"]
        self.assertEqual(resources["library_sync"], self._kobo_base() + "/v1/library/sync")
        self.assertIn("reading_services_host", resources)
        self.assertTrue(resources["oauth_host"].endswith("/kobo/%s/oauth" % self.token))
        self.assertIn("image_url_template", resources)

        auth_rsp = self._kobo("/v1/auth/device", method="POST", body={"UserKey": "key-1"})
        self.assertEqual(auth_rsp.code, 200)
        auth = json.loads(auth_rsp.body)
        self.assertEqual(auth["AccessToken"], self.token)
        self.assertEqual(auth["UserKey"], "key-1")
        oauth = self._kobo("/oauth/.well-known/openid-configuration")
        self.assertEqual(oauth.code, 200)
        self.assertIn("token_endpoint", json.loads(oauth.body))

        counted = self.json("/api/user/kobo")
        self.assertEqual(counted["device_count"], 1)
        repeated = self.json("/api/user/kobo", method="POST", body="{}")
        self.assertEqual(repeated["token"], self.token)
        self.assertEqual(repeated["device_count"], 1)

        deleted = self.json("/api/user/kobo", method="DELETE")
        self.assertEqual(deleted["err"], "ok")
        self.assertIsNone(self.json("/api/user/kobo")["token"])
        self.assertEqual(self._kobo("/v1/initialization").code, 401)

    def test_library_sync_is_incremental_and_serves_book_files(self):
        rsp, items = self._sync()
        self.assertTrue(rsp.headers.get("x-kobo-synctoken"))
        self.assertNotIn("x-kobo-sync", rsp.headers)
        entitlements = [item["NewEntitlement"] for item in items if "NewEntitlement" in item]
        book1 = next(item for item in entitlements if item["BookEntitlement"]["Id"] == self._book_uuid())
        self.assertFalse(book1["BookEntitlement"]["IsRemoved"])
        metadata = book1["BookMetadata"]
        self.assertEqual(metadata["EntitlementId"], self._book_uuid())
        self.assertEqual(metadata["Title"], self.get_app().settings["cache"].field_for("title", BID_EPUB))
        self.assertTrue(metadata["DownloadUrls"])
        self.assertEqual(metadata["DownloadUrls"][0]["Url"], self._kobo_base() + "/v1/download/%s.epub" % self._book_uuid())
        self.assertEqual(book1["ReadingState"]["EntitlementId"], self._book_uuid())

        synctoken = rsp.headers["x-kobo-synctoken"]
        rsp2, again = self._sync(synctoken)
        self.assertEqual(again, [])
        self.assertNotIn("x-kobo-sync", rsp2.headers)

        metadata_rsp = self._kobo("/v1/library/%s/metadata" % self._book_uuid())
        self.assertEqual(metadata_rsp.code, 200)
        self.assertEqual(json.loads(metadata_rsp.body)[0]["Title"], metadata["Title"])

        download = self._kobo("/v1/download/%s.epub" % self._book_uuid())
        self.assertEqual(download.code, 200)
        self.assertEqual(download.headers["Content-Type"], "application/epub+zip")
        self.assertGreater(len(download.body), 1000)

        cover = self._kobo("/%s/600/800/false/image.jpg" % self._book_uuid())
        self.assertEqual(cover.code, 200)
        self.assertEqual(cover.headers["Content-Type"], "image/jpeg")
        self.assertGreater(len(cover.body), 1000)

    def test_library_sync_batches_and_respects_private_scope(self):
        with mock.patch.object(BaseHandler, "user_id", return_value=2):
            token2 = self._create_token()
        self.token = token2
        with temporary_book_scope(BID_EPUB, "private", collector_id=1):
            rsp, items = self._sync(device="private-device")
            ids = [item["NewEntitlement"]["BookEntitlement"]["Id"] for item in items]
            self.assertNotIn(self._book_uuid(), ids)

        self._clear()
        self.token = self._create_token()
        with mock.patch("webserver.kobo.SYNC_BATCH_SIZE", 2):
            synctoken = None
            seen = []
            rounds = 0
            while True:
                rsp, items = self._sync(synctoken, device="batch-device")
                seen.extend(item["NewEntitlement"]["BookEntitlement"]["Id"] for item in items if "NewEntitlement" in item)
                synctoken = rsp.headers["x-kobo-synctoken"]
                rounds += 1
                if rsp.headers.get("x-kobo-sync") != "continue":
                    break
                self.assertLessEqual(rounds, 20)
            self.assertGreater(rounds, 1)
            self.assertIn(self._book_uuid(), seen)
            self.assertEqual(len(seen), len(set(seen)))

    def test_reading_state_round_trip(self):
        rsp, items = self._sync()
        synctoken = rsp.headers["x-kobo-synctoken"]
        book = next(item["NewEntitlement"] for item in items if item["NewEntitlement"]["BookEntitlement"]["Id"] == self._book_uuid())
        state = {
            "ReadingStates": [
                {
                    "EntitlementId": self._book_uuid(),
                    "Created": book["ReadingState"]["Created"],
                    "LastModified": "2026-10-10T15:43:14Z",
                    "PriorityTimestamp": "2026-10-10T15:43:14Z",
                    "StatusInfo": {
                        "LastModified": "2026-10-10T15:43:14Z",
                        "Status": "Reading",
                        "TimesStartedReading": 2,
                    },
                    "Statistics": {"LastModified": "2026-10-10T15:43:14Z", "SpentReadingMinutes": 5},
                    "CurrentBookmark": {
                        "LastModified": "2026-10-10T15:43:14Z",
                        "ProgressPercent": 42.5,
                        "ContentSourceProgressPercent": 42.5,
                        "Location": {"Value": "span#kobo\\.1\\.1", "Type": "KoboSpan", "Source": "OEBPS/ch1.xhtml"},
                    },
                }
            ]
        }
        put_rsp = self._kobo("/v1/library/%s/state" % self._book_uuid(), method="PUT", body=state)
        self.assertEqual(put_rsp.code, 200)
        result = json.loads(put_rsp.body)
        self.assertEqual(result["RequestResult"], "Success")

        got = json.loads(self._kobo("/v1/library/%s/state" % self._book_uuid()).body)[0]
        self.assertEqual(got["StatusInfo"]["Status"], "Reading")
        self.assertEqual(got["CurrentBookmark"]["ProgressPercent"], 42.5)
        self.assertEqual(got["CurrentBookmark"]["Location"]["Value"], "span#kobo\\.1\\.1")

        progress = self.json("/api/book/%d/progress" % BID_EPUB)
        self.assertEqual(progress["progress"]["percentage"], 42.5)
        self.assertEqual(progress["progress"]["kobo_location"]["Value"], "span#kobo\\.1\\.1")
        self.assertEqual(self.json("/api/book/%d/readstate" % BID_EPUB)["read_state"], 1)

        self.json("/api/book/%d/readstate" % BID_EPUB, method="POST", body=json.dumps({"read_state": 2}))
        _, items = self._sync(synctoken)
        changed = [item["ChangedReadingState"]["ReadingState"] for item in items if "ChangedReadingState" in item]
        self.assertTrue(changed)
        self.assertEqual(changed[0]["StatusInfo"]["Status"], "Finished")

    def test_annotations_round_trip_and_change_detection(self):
        self._init_device()
        content_id = self._book_uuid()
        rsp = self._reading("/api/v3/content/%s/annotations" % content_id)
        self.assertEqual(rsp.code, 200)
        initial = json.loads(rsp.body)
        self.assertEqual(initial["annotations"], [])
        self.assertIsNone(initial["nextPageOffsetToken"])
        old_etag = rsp.headers["ETag"]

        highlight_id = str(uuid.uuid4())
        note_id = str(uuid.uuid4())
        dogear_id = str(uuid.uuid4())
        location = {
            "span": {
                "chapterFilename": "OEBPS/ch1.xhtml",
                "chapterTitle": "Chapter 1",
                "chapterProgress": 0.25,
                "startPath": "span#kobo\\.1\\.1",
                "startChar": 2,
                "endPath": "span#kobo\\.1\\.1",
                "endChar": 12,
            }
        }
        patch = {
            "updatedAnnotations": [
                {
                    "id": highlight_id,
                    "type": "highlight",
                    "highlightColor": "#F6F3B3",
                    "highlightedText": "twinkling",
                    "clientLastModifiedUtc": "2026-10-10T15:43:14Z",
                    "location": location,
                },
                {
                    "id": note_id,
                    "type": "note",
                    "highlightColor": "#C6E09E",
                    "highlightedText": "Smooth",
                    "noteText": "Mo0s",
                    "clientLastModifiedUtc": "2026-10-10T15:43:26Z",
                    "location": location,
                },
                {
                    "id": dogear_id,
                    "type": "dogear",
                    "clientLastModifiedUtc": "2026-10-10T15:44:00Z",
                    "location": location,
                },
            ],
            "deletedAnnotationIds": [],
        }
        patch_rsp = self._reading("/api/v3/content/%s/annotations" % content_id, method="PATCH", body=patch)
        self.assertEqual(patch_rsp.code, 204)

        changes = self._reading("/api/v3/content/checkforchanges", method="POST", body=[{"ContentId": content_id, "etag": old_etag}])
        self.assertEqual(json.loads(changes.body), [content_id])

        listed_rsp = self._reading("/api/v3/content/%s/annotations" % content_id)
        self.assertEqual(listed_rsp.code, 200)
        listed = json.loads(listed_rsp.body)
        self.assertEqual(len(listed["annotations"]), 3)
        by_id = {item["id"]: item for item in listed["annotations"]}
        self.assertEqual(by_id[highlight_id]["highlightedText"], "twinkling")
        self.assertEqual(by_id[highlight_id]["highlightColor"], "#F6F3B3")
        self.assertEqual(by_id[highlight_id]["type"], "highlight")
        self.assertNotIn("noteText", by_id[highlight_id])
        self.assertEqual(by_id[note_id]["noteText"], "Mo0s")
        self.assertEqual(by_id[note_id]["type"], "note")
        self.assertEqual(by_id[dogear_id]["type"], "dogear")
        self.assertNotIn("highlightColor", by_id[dogear_id])
        self.assertEqual(by_id[note_id]["location"], location)
        new_etag = listed_rsp.headers["ETag"]
        self.assertNotEqual(new_etag, old_etag)
        self.assertEqual(
            json.loads(
                self._reading(
                    "/api/v3/content/checkforchanges",
                    method="POST",
                    body=[{"ContentId": content_id, "etag": new_etag}],
                ).body
            ),
            [],
        )

        canonical = self.json("/api/book/%d/annotations?scope=mine" % BID_EPUB)["annotations"]
        self.assertEqual(len(canonical), 3)
        canonical_by_source = {item["sources"][0]["source_annotation_id"]: item for item in canonical}
        self.assertEqual(canonical_by_source[note_id]["content"], "Mo0s")
        self.assertTrue(canonical_by_source[note_id]["is_private"])
        self.assertEqual(canonical_by_source[highlight_id]["quote_text"], "twinkling")

        updated_note = dict(by_id[note_id])
        updated_note["noteText"] = "Moose"
        updated_note["clientLastModifiedUtc"] = "2026-10-10T15:50:00Z"
        self.assertEqual(
            self._reading("/api/v3/content/%s/annotations" % content_id, method="PATCH", body={"updatedAnnotations": [updated_note]}).code,
            204,
        )
        canonical = self.json("/api/book/%d/annotations?scope=mine" % BID_EPUB)["annotations"]
        self.assertEqual({item["sources"][0]["source_annotation_id"]: item for item in canonical}[note_id]["content"], "Moose")
        served = json.loads(self._reading("/api/v3/content/%s/annotations" % content_id).body)
        self.assertEqual({item["id"]: item for item in served["annotations"]}[note_id]["noteText"], "Moose")

        stale = dict(by_id[note_id])
        stale["noteText"] = "old copy"
        stale["clientLastModifiedUtc"] = "2026-10-10T15:40:00Z"
        self._reading("/api/v3/content/%s/annotations" % content_id, method="PATCH", body={"updatedAnnotations": [stale]})
        served = json.loads(self._reading("/api/v3/content/%s/annotations" % content_id).body)
        self.assertEqual({item["id"]: item for item in served["annotations"]}[note_id]["noteText"], "Moose")

        deleted = self._reading(
            "/api/v3/content/%s/annotations" % content_id,
            method="PATCH",
            body={"deletedAnnotationIds": [highlight_id]},
        )
        self.assertEqual(deleted.code, 204)
        after_delete = json.loads(self._reading("/api/v3/content/%s/annotations" % content_id).body)
        self.assertNotIn(highlight_id, {item["id"] for item in after_delete["annotations"]})
        self.assertEqual(len(self.json("/api/book/%d/annotations?scope=mine" % BID_EPUB)["annotations"]), 2)

    def test_web_annotation_is_served_and_can_be_deleted_from_device(self):
        self._init_device()
        content_id = self._book_uuid()
        before = self._reading("/api/v3/content/%s/annotations" % content_id)
        old_etag = before.headers["ETag"]
        created = self.json(
            "/api/book/%d/annotations" % BID_EPUB,
            method="POST",
            body=json.dumps(
                {
                    "annotation_type": "note",
                    "client_id": "web-kobo-1",
                    "is_private": True,
                    "chapter": "第六章",
                    "quote_text": EPUB_QUOTE,
                    "content": "web note",
                    "color": "yellow",
                }
            ),
        )
        self.assertEqual(created["err"], "ok")
        annotation_id = created["annotation"]["id"]
        changes = self._reading(
            "/api/v3/content/checkforchanges",
            method="POST",
            body=[{"ContentId": content_id, "etag": old_etag}],
        )
        self.assertEqual(json.loads(changes.body), [content_id])
        served_rsp = self._reading("/api/v3/content/%s/annotations" % content_id)
        served = json.loads(served_rsp.body)["annotations"]
        self.assertEqual(len(served), 1)
        item = served[0]
        self.assertEqual(item["type"], "note")
        self.assertEqual(item["highlightedText"], EPUB_QUOTE)
        self.assertEqual(item["noteText"], "web note")
        self.assertEqual(item["highlightColor"], "#F6F3B3")
        self.assertRegex(item["id"], r"^[0-9a-f-]{36}$")
        span = item["location"]["span"]
        self.assertTrue(span["chapterFilename"].endswith(".html"))
        self.assertEqual(span["chapterTitle"], "第六章")
        self.assertGreaterEqual(span["startChar"], 0)
        self.assertGreater(span["endChar"], span["startChar"])

        echo_rsp = self._reading("/api/v3/content/%s/annotations" % content_id, method="PATCH", body={"updatedAnnotations": [item]})
        self.assertEqual(echo_rsp.code, 204)
        after_echo = self.json("/api/book/%d/annotations?scope=mine" % BID_EPUB)["annotations"]
        self.assertEqual(after_echo[0]["content"], "web note")

        updated = self.json(
            "/api/book/%d/annotations/%d" % (BID_EPUB, annotation_id),
            method="PUT",
            body=json.dumps({"content": "updated on web"}),
        )
        self.assertEqual(updated["err"], "ok")
        served = json.loads(self._reading("/api/v3/content/%s/annotations" % content_id).body)["annotations"]
        self.assertEqual(served[0]["noteText"], "updated on web")
        served_id = served[0]["id"]

        self.assertEqual(
            self._reading(
                "/api/v3/content/%s/annotations" % content_id,
                method="PATCH",
                body={"deletedAnnotationIds": [served_id]},
            ).code,
            204,
        )
        self.assertEqual(len(self.json("/api/book/%d/annotations?scope=mine" % BID_EPUB)["annotations"]), 0)
        empty = json.loads(self._reading("/api/v3/content/%s/annotations" % content_id).body)
        self.assertEqual(empty["annotations"], [])

    def test_reading_services_require_known_device_or_bearer(self):
        content_id = self._book_uuid()
        denied = self._reading("/api/v3/content/%s/annotations" % content_id, headers={"X-Kobo-Deviceid": "unknown-device"}, device_headers=False)
        self.assertEqual(denied.code, 401)
        denied_patch = self._reading(
            "/api/v3/content/%s/annotations" % content_id,
            method="PATCH",
            headers={"X-Kobo-Deviceid": "unknown-device"},
            body={"updatedAnnotations": []},
            device_headers=False,
        )
        self.assertEqual(denied_patch.code, 401)
        changed = self._reading(
            "/api/v3/content/checkforchanges",
            method="POST",
            headers={"X-Kobo-Deviceid": "unknown-device"},
            body=[],
            device_headers=False,
        )
        self.assertEqual(changed.code, 200)
        self.assertEqual(json.loads(changed.body), [])

        self._init_device()
        bearer = self._reading(
            "/api/v3/content/%s/annotations" % content_id,
            headers={"Authorization": "Bearer " + self.token},
            device_headers=False,
        )
        self.assertEqual(bearer.code, 200)
        missing = self._reading("/api/v3/content/%s/annotations" % ("0" * 32))
        self.assertEqual(missing.code, 404)

    def test_unimplemented_endpoints_use_empty_protocol_payloads(self):
        items = self._kobo("/v1/library/items")
        self.assertEqual(items.code, 200)
        self.assertEqual(json.loads(items.body), {})
        search = self._kobo("/v1/library/search")
        self.assertEqual(search.code, 200)
        self.assertEqual(json.loads(search.body), {})
        tags = self._kobo("/v1/library/tags")
        self.assertEqual(tags.code, 200)
        self.assertEqual(json.loads(tags.body), [])
        book = self._kobo("/v1/library/%s" % self._book_uuid())
        self.assertEqual(book.code, 200)
        self.assertEqual(json.loads(book.body), {})
        denied = self._kobo("/v1/library/items", headers={"X-Kobo-Deviceid": "unknown-device"})
        self.assertEqual(denied.code, 200)
        unknown = self.fetch("/kobo/not-a-token/v1/library/items", request_timeout=60)
        self.assertEqual(unknown.code, 401)

    def test_web_delete_removes_annotation_from_device(self):
        self._init_device()
        content_id = self._book_uuid()
        created = self.json(
            "/api/book/%d/annotations" % BID_EPUB,
            method="POST",
            body=json.dumps(
                {
                    "annotation_type": "highlight",
                    "client_id": "web-kobo-delete-1",
                    "is_private": True,
                    "chapter": "第六章",
                    "quote_text": EPUB_QUOTE,
                    "content": "",
                    "color": "blue",
                }
            ),
        )
        self.assertEqual(created["err"], "ok")
        annotation_id = created["annotation"]["id"]
        served = json.loads(self._reading("/api/v3/content/%s/annotations" % content_id).body)["annotations"]
        self.assertEqual(len(served), 1)
        self.assertEqual(served[0]["type"], "highlight")
        deleted = self.json("/api/book/%d/annotations/%d" % (BID_EPUB, annotation_id), method="DELETE")
        self.assertEqual(deleted["err"], "ok")
        empty = json.loads(self._reading("/api/v3/content/%s/annotations" % content_id).body)
        self.assertEqual(empty["annotations"], [])

    def test_book_removed_from_kobo_is_not_pushed_again(self):
        rsp, _ = self._sync()
        synctoken = rsp.headers["x-kobo-synctoken"]
        delete_rsp = self._kobo("/v1/library/%s" % self._book_uuid(), method="DELETE")
        self.assertEqual(delete_rsp.code, 204)
        rsp2, items = self._sync(synctoken)
        self.assertFalse(any(item.get("NewEntitlement", {}).get("BookEntitlement", {}).get("Id") == self._book_uuid() for item in items))

    def test_disabled_by_admin(self):
        with mock.patch.dict("webserver.handlers.kobo.CONF", {"KOBO_SYNC_ENABLED": False}):
            data = self.json("/api/user/kobo")
            self.assertFalse(data["enabled"])
            denied = self.json("/api/user/kobo", method="POST", body="{}")
            self.assertEqual(denied["err"], "kobo.disabled")
            self.assertEqual(self._kobo("/v1/initialization").code, 401)

    def test_download_requires_permission(self):
        session = get_db()
        reader = session.get(models.Reader, 1)
        original = reader.permission
        reader.permission = "S"
        session.commit()
        try:
            rsp = self._kobo("/v1/download/%s.epub" % self._book_uuid())
            self.assertEqual(rsp.code, 403)
        finally:
            session = get_db()
            session.get(models.Reader, 1).permission = original
            session.commit()


if __name__ == "__main__":
    unittest.main()
