#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Regression tests for request body validation on book action endpoints."""

import json
from unittest import mock

from tests.test_main import BID_EPUB, TestWithUserLogin, get_db
from tests.test_main import setUpModule as init


def setUpModule():
    init()


class BookActionValidationTest(TestWithUserLogin):
    def _clear_reading_state(self, book_id=BID_EPUB, reader_id=1):
        from webserver.models import ReadingState

        session = get_db()
        state = (
            session.query(ReadingState).filter(ReadingState.book_id == book_id, ReadingState.reader_id == reader_id).first()
        )
        if state:
            session.delete(state)
            session.commit()

    def _reading_state(self, book_id=BID_EPUB, reader_id=1):
        from webserver.models import ReadingState

        return (
            get_db().query(ReadingState).filter(ReadingState.book_id == book_id, ReadingState.reader_id == reader_id).first()
        )

    def test_action_endpoints_reject_non_object_json(self):
        endpoints = [
            ("favorite", f"/api/book/{BID_EPUB}/favorite"),
            ("shelf", f"/api/book/{BID_EPUB}/shelf"),
            ("readstate", f"/api/book/{BID_EPUB}/readstate"),
        ]
        self._clear_reading_state()
        try:
            for name, url in endpoints:
                for body in ("[]", "null", '"text"', "not-json"):
                    with self.subTest(endpoint=name, body=body):
                        response = self.json(url, method="POST", body=body)
                        self.assertEqual(response["err"], "params.invalid", response)
            self.assertIsNone(self._reading_state())
        finally:
            self._clear_reading_state()

    def test_favorite_rejects_invalid_types_without_writing(self):
        self._clear_reading_state()
        try:
            response = self.json(
                f"/api/book/{BID_EPUB}/favorite",
                method="POST",
                body=json.dumps({"favorite": True}),
            )
            self.assertEqual(response["err"], "ok")
            self.assertEqual(self._reading_state().favorite, 1)

            for invalid in ("false", {}, [], 2, None):
                with self.subTest(favorite=invalid):
                    response = self.json(
                        f"/api/book/{BID_EPUB}/favorite",
                        method="POST",
                        body=json.dumps({"favorite": invalid}),
                    )
                    self.assertEqual(response["err"], "params.invalid", response)
                    self.assertEqual(self._reading_state().favorite, 1)

            response = self.json(
                f"/api/book/{BID_EPUB}/favorite",
                method="POST",
                body=json.dumps({"favorite": 0}),
            )
            self.assertEqual(response["err"], "ok")
            self.assertEqual(self._reading_state().favorite, 0)
        finally:
            self._clear_reading_state()

    def test_shelf_rejects_invalid_types_without_writing(self):
        self._clear_reading_state()
        try:
            response = self.json(
                f"/api/book/{BID_EPUB}/shelf",
                method="POST",
                body=json.dumps({"shelf": True}),
            )
            self.assertEqual(response["err"], "ok")
            self.assertEqual(self._reading_state().wants, 1)

            for invalid in ("false", {"enabled": True}, 2, None):
                with self.subTest(shelf=invalid):
                    response = self.json(
                        f"/api/book/{BID_EPUB}/shelf",
                        method="POST",
                        body=json.dumps({"shelf": invalid}),
                    )
                    self.assertEqual(response["err"], "params.invalid", response)
                    self.assertEqual(self._reading_state().wants, 1)

            response = self.json(
                f"/api/book/{BID_EPUB}/shelf",
                method="POST",
                body=json.dumps({"shelf": 1}),
            )
            self.assertEqual(response["err"], "ok")
            self.assertEqual(self._reading_state().wants, 1)
        finally:
            self._clear_reading_state()

    def test_readstate_rejects_invalid_types_atomically(self):
        self._clear_reading_state()
        try:
            response = self.json(
                f"/api/book/{BID_EPUB}/readstate",
                method="POST",
                body=json.dumps({"read_state": 1, "online_read": True, "download": False}),
            )
            self.assertEqual(response["err"], "ok")
            state = self._reading_state()
            self.assertEqual((state.read_state, state.online_read, state.download), (1, 1, 0))

            invalid_payloads = [
                {"read_state": True},
                {"read_state": 1.0},
                {"read_state": "1"},
                {"read_state": 2, "online_read": "false"},
                {"read_state": 2, "download": "no"},
                {"read_state": 2, "online_read": {}},
            ]
            for payload in invalid_payloads:
                with self.subTest(payload=payload):
                    response = self.json(
                        f"/api/book/{BID_EPUB}/readstate",
                        method="POST",
                        body=json.dumps(payload),
                    )
                    self.assertEqual(response["err"], "params.invalid", response)
                    state = self._reading_state()
                    self.assertEqual((state.read_state, state.online_read, state.download), (1, 1, 0))

            response = self.json(
                f"/api/book/{BID_EPUB}/readstate",
                method="POST",
                body=json.dumps({"read_state": 2, "online_read": 0, "download": 1}),
            )
            self.assertEqual(response["err"], "ok")
            state = self._reading_state()
            self.assertEqual((state.read_state, state.online_read, state.download), (2, 0, 1))
        finally:
            self._clear_reading_state()

    def test_edit_rejects_non_object_body(self):
        legacy = self._app.settings["legacy"]
        with mock.patch.object(legacy, "set_metadata") as set_metadata:
            for body in ("[]", "null", '"text"', "not-json"):
                with self.subTest(body=body):
                    response = self.json(f"/api/book/{BID_EPUB}/edit", method="POST", body=body)
                    self.assertEqual(response["err"], "params.invalid", response)
            set_metadata.assert_not_called()

    def test_edit_rejects_invalid_field_types_before_writing(self):
        legacy = self._app.settings["legacy"]
        invalid_payloads = [
            {"title": 123},
            {"title": {"value": "x"}},
            {"tags": "not-a-list"},
            {"tags": [1]},
            {"authors": {"name": "x"}},
            {"authors": ["ok", 2]},
            {"rating": "8"},
            {"rating": 99},
            {"rating": True},
            {"comments": ["x"]},
            {"pubdate": 20200101},
            {"aliases": {"bad": 1}},
            {"title": "Should Not Persist", "tags": 123},
        ]
        with mock.patch.object(legacy, "set_metadata") as set_metadata:
            for payload in invalid_payloads:
                with self.subTest(payload=payload):
                    response = self.json(
                        f"/api/book/{BID_EPUB}/edit",
                        method="POST",
                        body=json.dumps(payload),
                    )
                    self.assertIn(
                        response["err"],
                        ("params.invalid", "params.aliases.invalid", "params.pudate.invalid"),
                        response,
                    )
            set_metadata.assert_not_called()

        book = self.json(f"/api/book/{BID_EPUB}")["book"]
        self.assertNotEqual(book["title"], "Should Not Persist")
