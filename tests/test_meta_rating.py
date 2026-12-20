#!/usr/bin/env python3
# -*- coding: UTF-8 -*-
"""Regression tests for non-numeric rating names on /api/rating/<name>."""

from tests import test_main


def setUpModule():
    test_main.setUpModule()


class TestMetaRatingValidation(test_main.TestApp):
    def test_non_numeric_rating_returns_params_invalid_without_traceback(self):
        for name in ("not-a-number", "1.5", "<img src=x onerror=alert(1)>", "<script>alert(1)</script>"):
            with self.subTest(name=name):
                result = self.json("/api/rating/" + test_main.Q(name))
                self.assertEqual(result["err"], "params.invalid")
                self.assertIsInstance(result["msg"], str)
                self.assertNotIn("<", result["msg"])
                self.assertNotIn("Traceback", result["msg"])

    def test_valid_rating_name_still_returns_books(self):
        ratings = self.json("/api/rating")
        self.assertEqual(ratings["err"], "ok")
        self.assertTrue(ratings["items"])
        value = ratings["items"][0]["name"]
        result = self.json("/api/rating/" + test_main.Q(str(value)))
        self.assertEqual(result["err"], "ok")
