#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import base64
import datetime
import json
import unittest
import uuid
from unittest import mock

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tests.test_main import BID_EPUB, TestApp, TestWithUserLogin, get_db, temporary_book_scope
from tests.test_main import setUpModule as init
from webserver import kobo, models
from webserver.handlers.base import BaseHandler
from webserver.services.kobo import KoboService


def setUpModule():
    init()


DEVICE_HEADERS = {"X-Kobo-Deviceid": "kobo-device-001", "X-Kobo-Devicemodel": "Kobo Clara 2E"}
EPUB_QUOTE = "奥雷连诺上校发动了三十二次武装起义，三十二次都遭到了失败。"


class TestKoboHelpers(unittest.TestCase):
    def test_sync_token_is_signed_and_owner_scoped(self):
        now = datetime.datetime(2026, 10, 10, 12, 0, 0)
        token = kobo.new_sync_token(7, "device-a", credential="cred-a", secret="unit-secret", now=now)
        self.assertEqual(len(token.rsplit(".", 1)[1]), 64)
        self.assertTrue(
            kobo.sync_token_matches(
                token,
                7,
                "device-a",
                credential="cred-a",
                secret="unit-secret",
                now=now + datetime.timedelta(minutes=5),
            )
        )
        self.assertFalse(kobo.sync_token_matches(token, 8, "device-a", credential="cred-a", secret="unit-secret", now=now))
        self.assertFalse(kobo.sync_token_matches(token, 7, "device-b", credential="cred-a", secret="unit-secret", now=now))
        self.assertFalse(kobo.sync_token_matches(token, 7, "device-a", credential="cred-b", secret="unit-secret", now=now))
        self.assertFalse(kobo.sync_token_matches(token, 7, "device-a", credential="cred-a", secret="other-secret", now=now))
        self.assertFalse(
            kobo.sync_token_matches(
                token, 7, "device-a", credential="cred-a", secret="unit-secret", now=now - datetime.timedelta(seconds=1)
            )
        )
        expires_at = now + datetime.timedelta(seconds=kobo.SYNC_TOKEN_TTL_SECONDS)
        self.assertFalse(
            kobo.sync_token_matches(token, 7, "device-a", credential="cred-a", secret="unit-secret", now=expires_at)
        )
        body, signature = token.rsplit(".", 1)
        forged_signature = body + "." + ("0" if signature[-1] != "0" else "1") * len(signature)
        tampered_body = body[:-1] + ("A" if body[-1] != "A" else "B") + "." + signature
        self.assertFalse(
            kobo.sync_token_matches(forged_signature, 7, "device-a", credential="cred-a", secret="unit-secret", now=now)
        )
        self.assertFalse(
            kobo.sync_token_matches(tampered_body, 7, "device-a", credential="cred-a", secret="unit-secret", now=now)
        )
        expired = kobo.new_sync_token(7, "device-a", credential="cred-a", secret="unit-secret", now=now, ttl=-1)
        self.assertFalse(kobo.sync_token_matches(expired, 7, "device-a", credential="cred-a", secret="unit-secret", now=now))
        legacy = (
            base64.urlsafe_b64encode(json.dumps({"v": 1, "owner": 7, "issued": kobo.kobo_timestamp(now)}).encode("utf-8"))
            .decode("ascii")
            .rstrip("=")
        )
        self.assertFalse(kobo.sync_token_matches(legacy, 7, "device-a", credential="cred-a", secret="unit-secret", now=now))
        self.assertFalse(
            kobo.sync_token_matches(legacy + "." + "0" * 64, 7, "device-a", credential="cred-a", secret="unit-secret", now=now)
        )
        for invalid in ("", "not-base64", "a.b", None, "e30=", token[:-1] + "." + "0" * 64):
            self.assertFalse(
                kobo.sync_token_matches(invalid, 7, "device-a", credential="cred-a", secret="unit-secret", now=now)
            )
        default_token = kobo.new_sync_token(7, "device-a", credential="cred-a", now=now)
        self.assertTrue(
            kobo.sync_token_matches(default_token, 7, "device-a", credential="cred-a", now=now + datetime.timedelta(minutes=1))
        )

    def test_sync_token_rejects_non_ascii_signature_without_raising(self):
        now = datetime.datetime(2026, 10, 10, 12, 0, 0)
        token = kobo.new_sync_token(7, "device-a", credential="cred-a", secret="unit-secret", now=now)
        body, signature = token.rsplit(".", 1)
        malformed = (
            body + "." + "é" * 64,
            body + "." + "签" * 64,
            body + "." + signature[:63] + "é",
            body + ".é" + signature[1:],
            "é" * 64 + "." + signature,
        )
        for raw in malformed:
            self.assertFalse(kobo.sync_token_matches(raw, 7, "device-a", credential="cred-a", secret="unit-secret", now=now))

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
            annotation.id
            for annotation in session.query(models.Annotation).filter(models.Annotation.book_id == BID_EPUB).all()
        ]
        if annotation_ids:
            session.query(models.AnnotationSource).filter(models.AnnotationSource.annotation_id.in_(annotation_ids)).delete(
                synchronize_session=False
            )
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

    def _reading(self, path, method="GET", headers=None, body=None, device_headers=True, bearer=True):
        merged = dict(DEVICE_HEADERS) if device_headers else {}
        if bearer and "Authorization" not in (headers or {}):
            merged["Authorization"] = "Bearer " + self.token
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

    def test_generate_token_requires_active_account(self):
        session = get_db()
        reader = session.get(models.Reader, 1)
        original = reader.active
        reader.active = False
        session.commit()
        try:
            denied = self.json("/api/user/kobo", method="POST", body="{}", request_timeout=60)
            self.assertEqual(denied["err"], "user.activation_required")
        finally:
            session = get_db()
            session.get(models.Reader, 1).active = original
            session.commit()

    def test_initialization_prefers_explicit_site_url(self):
        with mock.patch.dict("webserver.handlers.kobo.CONF", {"SITE_URL": "https://books.example.com/"}):
            resources = self._init_device()["Resources"]
        self.assertTrue(resources["library_sync"].startswith("https://books.example.com/kobo/"))
        self.assertEqual(resources["reading_services_host"], "https://books.example.com")
        self.assertEqual(resources["image_host"], "https://books.example.com")

    def test_initialization_preserves_configured_base_path(self):
        with mock.patch("webserver.handlers.kobo.BASE_PATH", "/talebook"):
            resources = self._init_device()["Resources"]
        self.assertTrue(resources["reading_services_host"].endswith("/talebook"))
        self.assertTrue(resources["image_host"].endswith("/talebook"))
        self.assertTrue(resources["library_sync"].split("/kobo/")[0].endswith("/talebook"))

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
        book = next(
            item["NewEntitlement"] for item in items if item["NewEntitlement"]["BookEntitlement"]["Id"] == self._book_uuid()
        )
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

    def test_statistics_change_advances_reading_state_timestamp(self):
        book_uuid = self._book_uuid()
        first = datetime.datetime(2026, 10, 10, 15, 0, 0)
        second = first + datetime.timedelta(minutes=5)
        base_state = {
            "EntitlementId": book_uuid,
            "StatusInfo": {"Status": "Reading", "LastModified": "2026-10-10T15:00:00Z"},
            "CurrentBookmark": {
                "ProgressPercent": 12.5,
                "Location": {"Value": r"span#kobo\.1\.1", "Type": "KoboSpan", "Source": "OEBPS/ch1.xhtml"},
            },
        }
        with mock.patch("webserver.services.kobo.kobo.utc_now", return_value=first):
            response = self._kobo(
                "/v1/library/%s/state" % book_uuid,
                method="PUT",
                body={"ReadingStates": [{**base_state, "Statistics": {"SpentReadingMinutes": 5}}]},
            )
        self.assertEqual(response.code, 200)

        with mock.patch("webserver.services.kobo.kobo.utc_now", return_value=second):
            response = self._kobo(
                "/v1/library/%s/state" % book_uuid,
                method="PUT",
                body={"ReadingStates": [{"Statistics": {"SpentReadingMinutes": 15}}]},
            )
        self.assertEqual(response.code, 200)

        session = get_db()
        row = session.get(models.KoboReadingState, (1, BID_EPUB))
        self.assertEqual(row.update_time, second)
        self.assertEqual(row.state["Statistics"]["SpentReadingMinutes"], 15)
        self.assertEqual(row.state["CurrentBookmark"]["ProgressPercent"], 12.5)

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

        changes = self._reading(
            "/api/v3/content/checkforchanges", method="POST", body=[{"ContentId": content_id, "etag": old_etag}]
        )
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
            self._reading(
                "/api/v3/content/%s/annotations" % content_id, method="PATCH", body={"updatedAnnotations": [updated_note]}
            ).code,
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

        echo_rsp = self._reading(
            "/api/v3/content/%s/annotations" % content_id, method="PATCH", body={"updatedAnnotations": [item]}
        )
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

    def test_reading_services_require_bearer_and_matching_device(self):
        content_id = self._book_uuid()
        self._init_device()
        header_only = {"X-Kobo-Deviceid": "kobo-device-001"}
        for headers in (header_only, {"X-Kobo-Deviceid": "unknown-device"}, {}):
            denied = self._reading(
                "/api/v3/content/%s/annotations" % content_id, headers=headers, device_headers=False, bearer=False
            )
            self.assertEqual(denied.code, 401)
            denied_patch = self._reading(
                "/api/v3/content/%s/annotations" % content_id,
                method="PATCH",
                headers=headers,
                body={"updatedAnnotations": []},
                device_headers=False,
                bearer=False,
            )
            self.assertEqual(denied_patch.code, 401)
            denied_changes = self._reading(
                "/api/v3/content/checkforchanges",
                method="POST",
                headers=headers,
                body=[],
                device_headers=False,
                bearer=False,
            )
            self.assertEqual(denied_changes.code, 401)
            denied_storage = self._reading("/api/UserStorage/Metadata", headers=headers, device_headers=False, bearer=False)
            self.assertEqual(denied_storage.code, 401)
            denied_notebooks = self._reading("/api/internal/notebooks", headers=headers, device_headers=False, bearer=False)
            self.assertEqual(denied_notebooks.code, 401)

        invalid = self._reading(
            "/api/v3/content/%s/annotations" % content_id,
            headers={**header_only, "Authorization": "Bearer not-a-token"},
            device_headers=False,
            bearer=False,
        )
        self.assertEqual(invalid.code, 401)

        bearer = self._reading(
            "/api/v3/content/%s/annotations" % content_id,
            headers={"Authorization": "Bearer " + self.token},
            device_headers=False,
        )
        self.assertEqual(bearer.code, 200)
        self.assertEqual(json.loads(bearer.body)["annotations"], [])
        with_device = self._reading(
            "/api/v3/content/%s/annotations" % content_id,
            headers={"Authorization": "Bearer " + self.token, **header_only},
            device_headers=False,
            bearer=False,
        )
        self.assertEqual(with_device.code, 200)
        unknown_device = self._reading(
            "/api/v3/content/%s/annotations" % content_id,
            headers={"Authorization": "Bearer " + self.token, "X-Kobo-Deviceid": "unknown-device"},
            device_headers=False,
            bearer=False,
        )
        self.assertEqual(unknown_device.code, 200)

        changed = self._reading(
            "/api/v3/content/checkforchanges",
            method="POST",
            headers={"Authorization": "Bearer " + self.token},
            body=[],
            device_headers=False,
        )
        self.assertEqual(changed.code, 200)
        self.assertEqual(json.loads(changed.body), [])
        metadata = self._reading("/api/UserStorage/Metadata", device_headers=False)
        self.assertEqual(metadata.code, 200)
        self.assertEqual(json.loads(metadata.body), {"continuationToken": None, "metadata": []})
        stored = self._reading("/api/UserStorage/bookmarks", method="POST", body={}, device_headers=False)
        self.assertEqual(stored.code, 200)
        self.assertEqual(json.loads(stored.body), {})
        notebooks = self._reading("/api/internal/notebooks", device_headers=False)
        self.assertEqual(notebooks.code, 200)
        self.assertEqual(json.loads(notebooks.body), {"data": [], "totalResults": 0})
        notebooks_post = self._reading("/api/internal/notebooks", method="POST", body={}, device_headers=False)
        self.assertEqual(notebooks_post.code, 200)
        self.assertEqual(json.loads(notebooks_post.body), {"data": [], "totalResults": 0})

        missing = self._reading("/api/v3/content/%s/annotations" % ("0" * 32))
        self.assertEqual(missing.code, 404)

    def test_device_id_cannot_cross_readers_or_authenticate_reading_services(self):
        token_a = self.token
        self._init_device("device-a")
        with mock.patch.object(BaseHandler, "user_id", return_value=2):
            token_b = self._create_token()

        for path in ("/v1/initialization", "/v1/library/sync"):
            rsp = self.fetch(
                "/kobo/%s%s" % (token_b, path),
                headers={"X-Kobo-Deviceid": "device-a"},
                request_timeout=60,
            )
            self.assertEqual(rsp.code, 403)
        session = get_db()
        device = session.query(models.KoboDevice).filter(models.KoboDevice.device_id == "device-a").one()
        self.assertEqual(device.reader_id, 1)

        own = self.fetch(
            "/kobo/%s/v1/initialization" % token_b,
            headers={"X-Kobo-Deviceid": "device-b"},
            request_timeout=60,
        )
        self.assertEqual(own.code, 200)
        self.assertEqual(
            get_db().query(models.KoboDevice).filter(models.KoboDevice.device_id == "device-a").one().reader_id, 1
        )

        content_id = self._book_uuid()
        location = {
            "span": {
                "chapterFilename": "OEBPS/ch1.xhtml",
                "chapterTitle": "Chapter 1",
                "chapterProgress": 0.1,
                "startPath": "span#kobo\\.1\\.1",
                "startChar": 0,
                "endPath": "span#kobo\\.1\\.1",
                "endChar": 4,
            }
        }
        note_id = str(uuid.uuid4())
        patch = {
            "updatedAnnotations": [
                {
                    "id": note_id,
                    "type": "note",
                    "highlightColor": "#F6F3B3",
                    "highlightedText": "B private quote",
                    "noteText": "B private note",
                    "clientLastModifiedUtc": "2026-10-10T15:43:14Z",
                    "location": location,
                }
            ]
        }
        patched = self.fetch(
            "/api/v3/content/%s/annotations" % content_id,
            method="PATCH",
            headers={
                "Authorization": "Bearer " + token_b,
                "X-Kobo-Deviceid": "device-b",
                "Content-Type": "application/json",
            },
            body=json.dumps(patch).encode("utf-8"),
            request_timeout=60,
        )
        self.assertEqual(patched.code, 204)

        for headers in (
            {"X-Kobo-Deviceid": "device-a"},
            {"Authorization": "Bearer " + token_b, "X-Kobo-Deviceid": "device-a"},
            {"Authorization": "Bearer " + token_a, "X-Kobo-Deviceid": "device-b"},
        ):
            denied = self.fetch(
                "/api/v3/content/%s/annotations" % content_id,
                headers=headers,
                request_timeout=60,
            )
            self.assertEqual(denied.code, 401)
        denied_change = self.fetch(
            "/api/v3/content/checkforchanges",
            method="POST",
            headers={"Authorization": "Bearer " + token_b, "X-Kobo-Deviceid": "device-a", "Content-Type": "application/json"},
            body=b"[]",
            request_timeout=60,
        )
        self.assertEqual(denied_change.code, 401)
        for path in ("/api/UserStorage/Metadata", "/api/internal/notebooks"):
            denied_other = self.fetch(
                path,
                headers={"Authorization": "Bearer " + token_b, "X-Kobo-Deviceid": "device-a"},
                request_timeout=60,
            )
            self.assertEqual(denied_other.code, 401)

        allowed = self.fetch(
            "/api/v3/content/%s/annotations" % content_id,
            headers={"Authorization": "Bearer " + token_a, "X-Kobo-Deviceid": "device-a"},
            request_timeout=60,
        )
        self.assertEqual(allowed.code, 200)
        self.assertEqual(json.loads(allowed.body)["annotations"], [])

        sync_a = self.fetch(
            "/kobo/%s/v1/library/sync" % token_a,
            headers={"X-Kobo-Deviceid": "device-a"},
            request_timeout=60,
        )
        self.assertEqual(sync_a.code, 200)
        self.assertEqual(
            get_db().query(models.KoboDevice).filter(models.KoboDevice.device_id == "device-a").one().reader_id, 1
        )
        canonical = self.json("/api/book/%d/annotations?scope=mine" % BID_EPUB)["annotations"]
        self.assertEqual(len(canonical), 0)
        with mock.patch.object(BaseHandler, "user_id", return_value=2):
            canonical_b = self.json("/api/book/%d/annotations?scope=mine" % BID_EPUB)["annotations"]
        self.assertEqual(len(canonical_b), 1)
        self.assertEqual(canonical_b[0]["content"], "B private note")

    def test_forged_expired_or_legacy_sync_token_rebuilds_full_snapshot(self):
        def full_snapshot(items):
            return any(
                item.get("NewEntitlement", {}).get("BookEntitlement", {}).get("Id") == self._book_uuid() for item in items
            )

        rsp, items = self._sync()
        self.assertTrue(full_snapshot(items))
        synctoken = rsp.headers["x-kobo-synctoken"]
        rsp2, again = self._sync(synctoken)
        self.assertEqual(again, [])
        fresh = rsp2.headers["x-kobo-synctoken"]

        legacy = (
            base64.urlsafe_b64encode(json.dumps({"v": 1, "owner": 1, "issued": 0}).encode("utf-8")).decode("ascii").rstrip("=")
        )
        forged = synctoken[:-1] + ("0" if synctoken[-1] != "0" else "1")
        expired = kobo.new_sync_token(1, "kobo-device-001", credential=self.token, ttl=-1)
        wrong_credential = kobo.new_sync_token(1, "kobo-device-001", credential="other-token")
        wrong_device = kobo.new_sync_token(1, "other-device", credential=self.token)
        wrong_reader = kobo.new_sync_token(2, "kobo-device-001", credential=self.token)
        future_issued = kobo.new_sync_token(
            1,
            "kobo-device-001",
            credential=self.token,
            now=datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None) + datetime.timedelta(days=1),
        )
        for invalid in (legacy, forged, expired, wrong_credential, wrong_device, wrong_reader, future_issued):
            _, invalid_items = self._sync(invalid)
            self.assertTrue(full_snapshot(invalid_items), invalid)
        rsp3, items3 = self._sync(expired)
        self.assertTrue(full_snapshot(items3))
        _, after_new = self._sync(rsp3.headers["x-kobo-synctoken"])
        self.assertEqual(after_new, [])
        _, valid_again = self._sync(fresh)
        self.assertEqual(valid_again, [])

    def test_non_ascii_synctoken_falls_back_to_full_snapshot(self):
        def full_snapshot(items):
            return any(
                item.get("NewEntitlement", {}).get("BookEntitlement", {}).get("Id") == self._book_uuid() for item in items
            )

        rsp, items = self._sync()
        synctoken = rsp.headers["x-kobo-synctoken"]
        body, signature = synctoken.rsplit(".", 1)
        for malformed in (body + "." + "é" * 64, body + ".é" + signature[1:], "abc." + "é" * 64):
            malformed_rsp, malformed_items = self._sync(malformed)
            self.assertTrue(full_snapshot(malformed_items), malformed)
            issued = malformed_rsp.headers["x-kobo-synctoken"]
            self.assertTrue(issued.isascii())
        _, after = self._sync(malformed_rsp.headers["x-kobo-synctoken"])
        self.assertEqual(after, [])

    def test_old_sync_token_is_rejected_after_token_reset(self):
        rsp, items = self._sync()
        old_synctoken = rsp.headers["x-kobo-synctoken"]
        self.assertTrue(any("NewEntitlement" in item for item in items))
        old_url_token = self.token
        self.assertEqual(self.json("/api/user/kobo", method="DELETE")["err"], "ok")
        self.token = self._create_token()
        self.assertNotEqual(self.token, old_url_token)
        self.assertEqual(self.fetch("/kobo/%s/v1/initialization" % old_url_token).code, 401)

        rsp2, items2 = self._sync(device="reset-device")
        self.assertTrue(any("NewEntitlement" in item for item in items2))
        rsp3, items3 = self._sync(old_synctoken, device="reset-device")
        self.assertTrue(any("NewEntitlement" in item for item in items3))
        _, after = self._sync(rsp3.headers["x-kobo-synctoken"], device="reset-device")
        self.assertEqual(after, [])

    def test_device_registration_retries_concurrent_unique_conflicts(self):
        session = get_db()
        now = kobo.utc_now()
        session.add(
            models.KoboDevice(
                reader_id=1,
                device_id="race-owner-same",
                model="old",
                create_time=now,
                last_seen_time=now,
            )
        )
        session.commit()

        original = KoboService._device_row
        calls = {"count": 0}

        def stale_first(service, device_id):
            if calls["count"] == 0:
                calls["count"] += 1
                return None
            return original(service, device_id)

        with mock.patch.object(KoboService, "_device_row", stale_first):
            rsp = self._kobo(
                "/v1/initialization",
                headers={"X-Kobo-Deviceid": "race-owner-same", "X-Kobo-Devicemodel": "Retry Model"},
            )
        self.assertEqual(rsp.code, 200)
        self.assertGreaterEqual(calls["count"], 1)
        rows = get_db().query(models.KoboDevice).filter(models.KoboDevice.device_id == "race-owner-same").all()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].reader_id, 1)
        self.assertEqual(rows[0].model, "Retry Model")

        session = get_db()
        session.add(
            models.KoboDevice(
                reader_id=1,
                device_id="race-owner-other",
                model="old",
                create_time=now,
                last_seen_time=now,
            )
        )
        session.commit()
        with mock.patch.object(BaseHandler, "user_id", return_value=2):
            token_b = self._create_token()
        calls["count"] = 0
        with mock.patch.object(KoboService, "_device_row", stale_first):
            denied = self.fetch(
                "/kobo/%s/v1/initialization" % token_b,
                headers={"X-Kobo-Deviceid": "race-owner-other"},
                request_timeout=60,
            )
        self.assertEqual(denied.code, 403)
        self.assertGreaterEqual(calls["count"], 1)
        rows = get_db().query(models.KoboDevice).filter(models.KoboDevice.device_id == "race-owner-other").all()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].reader_id, 1)
        own = self.fetch(
            "/kobo/%s/v1/initialization" % token_b,
            headers={"X-Kobo-Deviceid": "race-owner-own"},
            request_timeout=60,
        )
        self.assertEqual(own.code, 200)

    def test_library_sync_retries_concurrent_synced_book_conflict(self):
        session = get_db()
        now = kobo.utc_now()
        session.add(
            models.KoboSyncedBook(
                reader_id=1,
                device_key="race-sync-device",
                book_id=BID_EPUB,
                book_uuid=self._book_uuid(),
                title="race",
                last_modified=now,
                sent_time=now,
                removed_at=None,
                dismissed=False,
            )
        )
        session.commit()

        original = KoboService._rows_by_book
        calls = {"count": 0}

        def stale_rows(service, reader_id, device_key):
            if device_key == "race-sync-device" and calls["count"] == 0:
                calls["count"] += 1
                return {}
            return original(service, reader_id, device_key)

        with mock.patch.object(KoboService, "_rows_by_book", stale_rows):
            rsp, items = self._sync(device="race-sync-device")
        self.assertTrue(rsp.headers.get("x-kobo-synctoken"))
        self.assertGreaterEqual(calls["count"], 1)
        self.assertTrue(
            any(item.get("NewEntitlement", {}).get("BookEntitlement", {}).get("Id") == self._book_uuid() for item in items)
        )
        rows = (
            get_db()
            .query(models.KoboSyncedBook)
            .filter(
                models.KoboSyncedBook.reader_id == 1,
                models.KoboSyncedBook.device_key == "race-sync-device",
                models.KoboSyncedBook.book_id == BID_EPUB,
            )
            .all()
        )
        self.assertEqual(len(rows), 1)

    def test_device_registration_retries_outer_commit_conflict(self):
        original_commit = Session.commit
        state = {"failed": False}

        def flaky_commit(session):
            if not state["failed"] and any(isinstance(obj, models.KoboDevice) for obj in session.identity_map.values()):
                state["failed"] = True
                raise IntegrityError("simulated concurrent device insert", None, Exception("unique"))
            return original_commit(session)

        with mock.patch.object(Session, "commit", flaky_commit):
            rsp = self._kobo(
                "/v1/initialization",
                headers={"X-Kobo-Deviceid": "commit-race-device", "X-Kobo-Devicemodel": "Commit Retry"},
            )
        self.assertTrue(state["failed"])
        self.assertEqual(rsp.code, 200)
        rows = get_db().query(models.KoboDevice).filter(models.KoboDevice.device_id == "commit-race-device").all()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].reader_id, 1)
        self.assertEqual(rows[0].model, "Commit Retry")

    def test_library_sync_retries_outer_commit_conflict(self):
        self._init_device("commit-sync-device")
        original_commit = Session.commit
        original_sync = KoboService.sync_library
        state = {"armed": False, "failed": False}

        def armed_sync(service, *args, **kwargs):
            result = original_sync(service, *args, **kwargs)
            state["armed"] = True
            return result

        def flaky_commit(session):
            if state["armed"] and not state["failed"]:
                state["armed"] = False
                state["failed"] = True
                raise IntegrityError("simulated concurrent synced row insert", None, Exception("unique"))
            return original_commit(session)

        with (
            mock.patch.object(KoboService, "sync_library", armed_sync),
            mock.patch.object(Session, "commit", flaky_commit),
        ):
            rsp, items = self._sync(device="commit-sync-device")
        self.assertTrue(state["failed"])
        self.assertTrue(rsp.headers.get("x-kobo-synctoken"))
        self.assertTrue(
            any(item.get("NewEntitlement", {}).get("BookEntitlement", {}).get("Id") == self._book_uuid() for item in items)
        )
        rows = (
            get_db()
            .query(models.KoboSyncedBook)
            .filter(
                models.KoboSyncedBook.reader_id == 1,
                models.KoboSyncedBook.device_key == "commit-sync-device",
                models.KoboSyncedBook.book_id == BID_EPUB,
            )
            .all()
        )
        self.assertEqual(len(rows), 1)

    def test_annotations_get_retries_concurrent_annotation_source_conflict(self):
        self._init_device()
        content_id = self._book_uuid()
        created = self.json(
            "/api/book/%d/annotations" % BID_EPUB,
            method="POST",
            body=json.dumps(
                {
                    "annotation_type": "note",
                    "client_id": "annotation-race-1",
                    "is_private": True,
                    "chapter": "第六章",
                    "quote_text": EPUB_QUOTE,
                    "content": "race note",
                    "color": "yellow",
                }
            ),
        )
        self.assertEqual(created["err"], "ok")
        annotation_id = created["annotation"]["id"]
        initial = self._reading("/api/v3/content/%s/annotations" % content_id)
        self.assertEqual(initial.code, 200)
        self.assertEqual(len(json.loads(initial.body)["annotations"]), 1)

        original = KoboService._source_map
        calls = {"count": 0}

        def stale_on_persist(service, reader_id, annotation_ids):
            if annotation_id in annotation_ids:
                calls["count"] += 1
                # First call computes the ETag; the second one persists the served annotations.
                if calls["count"] == 2:
                    return {}
            return original(service, reader_id, annotation_ids)

        with mock.patch.object(KoboService, "_source_map", stale_on_persist):
            rsp = self._reading("/api/v3/content/%s/annotations" % content_id)
        self.assertEqual(rsp.code, 200)
        self.assertGreaterEqual(calls["count"], 2)
        self.assertEqual(len(json.loads(rsp.body)["annotations"]), 1)
        sources = (
            get_db()
            .query(models.AnnotationSource)
            .filter(
                models.AnnotationSource.annotation_id == annotation_id,
                models.AnnotationSource.source_name == kobo.KOBO_SOURCE_NAME,
            )
            .all()
        )
        self.assertEqual(len(sources), 1)

    def test_annotation_patch_requires_valid_timestamp_and_respects_local_edit(self):
        self._init_device()
        content_id = self._book_uuid()
        location = {
            "span": {
                "chapterFilename": "OEBPS/ch1.xhtml",
                "chapterTitle": "Chapter 1",
                "chapterProgress": 0.25,
                "startPath": "span#kobo\\.1\\.1",
                "startChar": 0,
                "endPath": "span#kobo\\.1\\.1",
                "endChar": 8,
            }
        }
        base_time = kobo.kobo_timestamp(kobo.utc_now() - datetime.timedelta(days=2))
        note_id = str(uuid.uuid4())
        item = {
            "id": note_id,
            "type": "note",
            "highlightColor": "#F6F3B3",
            "highlightedText": "quote",
            "noteText": "device v1",
            "clientLastModifiedUtc": base_time,
            "location": location,
        }
        patch_rsp = self._reading(
            "/api/v3/content/%s/annotations" % content_id,
            method="PATCH",
            body={"updatedAnnotations": [item]},
        )
        self.assertEqual(patch_rsp.code, 204)
        served = json.loads(self._reading("/api/v3/content/%s/annotations" % content_id).body)["annotations"]
        self.assertEqual(len(served), 1)
        served_item = served[0]

        missing = dict(served_item)
        missing.pop("clientLastModifiedUtc", None)
        missing["noteText"] = "missing timestamp"
        self.assertEqual(
            self._reading(
                "/api/v3/content/%s/annotations" % content_id,
                method="PATCH",
                body={"updatedAnnotations": [missing]},
            ).code,
            204,
        )
        served = json.loads(self._reading("/api/v3/content/%s/annotations" % content_id).body)["annotations"]
        self.assertEqual(served[0]["noteText"], "device v1")

        invalid = dict(served_item)
        invalid["clientLastModifiedUtc"] = "not-a-timestamp"
        invalid["noteText"] = "invalid timestamp"
        self.assertEqual(
            self._reading(
                "/api/v3/content/%s/annotations" % content_id,
                method="PATCH",
                body={"updatedAnnotations": [invalid]},
            ).code,
            204,
        )
        served = json.loads(self._reading("/api/v3/content/%s/annotations" % content_id).body)["annotations"]
        self.assertEqual(served[0]["noteText"], "device v1")

        new_missing = dict(served_item)
        new_missing["id"] = str(uuid.uuid4())
        new_missing.pop("clientLastModifiedUtc", None)
        new_missing["noteText"] = "new without timestamp"
        self.assertEqual(
            self._reading(
                "/api/v3/content/%s/annotations" % content_id,
                method="PATCH",
                body={"updatedAnnotations": [new_missing]},
            ).code,
            204,
        )
        served = json.loads(self._reading("/api/v3/content/%s/annotations" % content_id).body)["annotations"]
        self.assertEqual(len(served), 1)

        canonical = self.json("/api/book/%d/annotations?scope=mine" % BID_EPUB)["annotations"]
        self.assertEqual(len(canonical), 1)
        annotation_id = canonical[0]["id"]
        updated = self.json(
            "/api/book/%d/annotations/%d" % (BID_EPUB, annotation_id),
            method="PUT",
            body=json.dumps({"content": "web wins"}),
        )
        self.assertEqual(updated["err"], "ok")
        canonical = self.json("/api/book/%d/annotations?scope=mine" % BID_EPUB)["annotations"]
        self.assertEqual(canonical[0]["content"], "web wins")
        modified_at = datetime.datetime.fromisoformat(canonical[0]["user_modified_at"])
        older_than_local = kobo.kobo_timestamp(modified_at - datetime.timedelta(seconds=1))

        stale = dict(served_item)
        stale["noteText"] = "device stale copy"
        stale["clientLastModifiedUtc"] = older_than_local
        self.assertEqual(
            self._reading(
                "/api/v3/content/%s/annotations" % content_id,
                method="PATCH",
                body={"updatedAnnotations": [stale]},
            ).code,
            204,
        )
        canonical = self.json("/api/book/%d/annotations?scope=mine" % BID_EPUB)["annotations"]
        self.assertEqual(canonical[0]["content"], "web wins")
        served = json.loads(self._reading("/api/v3/content/%s/annotations" % content_id).body)["annotations"]
        self.assertEqual(served[0]["noteText"], "web wins")

        newer = dict(served_item)
        newer["noteText"] = "device newer"
        newer["clientLastModifiedUtc"] = "2099-01-01T00:00:00Z"
        self.assertEqual(
            self._reading(
                "/api/v3/content/%s/annotations" % content_id,
                method="PATCH",
                body={"updatedAnnotations": [newer]},
            ).code,
            204,
        )
        served = json.loads(self._reading("/api/v3/content/%s/annotations" % content_id).body)["annotations"]
        self.assertEqual(served[0]["noteText"], "device newer")

    def test_protocol_error_responses_hide_exception_details_and_disable_sniffing(self):
        self._init_device()
        content_id = self._book_uuid()

        with mock.patch.object(
            KoboService,
            "apply_device_reading_state",
            side_effect=ValueError("internal-state-secret <script>alert(1)</script>"),
        ):
            state_rsp = self._kobo("/v1/library/%s/state" % content_id, method="PUT", body={"ReadingStates": [{}]})
        self.assertEqual(state_rsp.code, 422)
        self.assertEqual(json.loads(state_rsp.body), {"error": "invalid reading state"})
        self.assertNotIn("internal-state-secret", state_rsp.body.decode("utf-8"))
        self.assertEqual(state_rsp.headers.get("X-Content-Type-Options"), "nosniff")

        with mock.patch.object(
            KoboService,
            "apply_annotation_patch",
            side_effect=ValueError("internal-annotation-secret <script>alert(1)</script>"),
        ):
            annotation_rsp = self._reading(
                "/api/v3/content/%s/annotations" % content_id,
                method="PATCH",
                body={"updatedAnnotations": []},
            )
        self.assertEqual(annotation_rsp.code, 400)
        self.assertEqual(json.loads(annotation_rsp.body), {"error": "invalid annotation patch"})
        self.assertNotIn("internal-annotation-secret", annotation_rsp.body.decode("utf-8"))
        self.assertEqual(annotation_rsp.headers.get("X-Content-Type-Options"), "nosniff")

        normal_rsp = self._reading("/api/v3/content/%s/annotations" % content_id)
        self.assertEqual(normal_rsp.code, 200)
        self.assertEqual(normal_rsp.headers.get("X-Content-Type-Options"), "nosniff")

    def test_user_kobo_responses_disable_caching(self):
        rsp = self.fetch("/api/user/kobo", request_timeout=60)
        self.assertEqual(rsp.code, 200)
        self.assertEqual(rsp.headers.get("Cache-Control"), "private, no-store")
        posted = self.fetch("/api/user/kobo", method="POST", body="{}", request_timeout=60)
        self.assertEqual(posted.code, 200)
        self.assertEqual(posted.headers.get("Cache-Control"), "private, no-store")
        deleted = self.fetch("/api/user/kobo", method="DELETE", request_timeout=60)
        self.assertEqual(deleted.code, 200)
        self.assertEqual(deleted.headers.get("Cache-Control"), "private, no-store")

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
        self.assertFalse(
            any(item.get("NewEntitlement", {}).get("BookEntitlement", {}).get("Id") == self._book_uuid() for item in items)
        )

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
