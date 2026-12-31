import urllib.parse

from tests.test_main import BID_TXT, TestWithUserLogin
from tests.test_main import setUpModule as init


def setUpModule():
    init()


class TestTxtReadParams(TestWithUserLogin):
    def get_txt(self, **query):
        return self.json("/api/read/txt?" + urllib.parse.urlencode(query))

    def test_invalid_numeric_params_return_params_invalid(self):
        for query in (
            {"id": BID_TXT, "start": "abc"},
            {"id": BID_TXT, "end": "xyz"},
            {"id": BID_TXT, "start": "1.5"},
            {"id": BID_TXT, "start": "-1"},
            {"id": BID_TXT, "end": "-2"},
            {"id": BID_TXT, "start": "10", "end": "5"},
        ):
            with self.subTest(query=query):
                rsp = self.get_txt(**query)
                self.assertEqual(rsp["err"], "params.invalid")
                self.assertNotIn("Traceback", rsp.get("msg", ""))

    def test_valid_range_defaults_and_bounds(self):
        full = self.get_txt(id=BID_TXT)
        self.assertEqual(full["err"], "ok")
        self.assertTrue(full["content"])

        ranged = self.get_txt(id=BID_TXT, start=0, end=10)
        self.assertEqual(ranged["err"], "ok")
        self.assertTrue(ranged["content"])
        self.assertLessEqual(len(ranged["content"]), len(full["content"]))

        beyond_eof = self.get_txt(id=BID_TXT, start=0, end=10**12)
        self.assertEqual(beyond_eof["err"], "ok")
        self.assertEqual(beyond_eof["content"], full["content"])

        past_eof = self.get_txt(id=BID_TXT, start=10**12, end=-1)
        self.assertEqual(past_eof["err"], "format error")


class TestAdminPaginationParams(TestWithUserLogin):
    endpoints = ("/api/admin/users", "/api/admin/book/list")

    def test_invalid_pagination_params_return_params_invalid(self):
        for endpoint in self.endpoints:
            for query in (
                {"num": "abc"},
                {"page": "abc"},
                {"num": "1.5"},
                {"num": "1001"},
                {"page": "0"},
                {"page": "-1"},
                {"page": "1000001"},
            ):
                with self.subTest(endpoint=endpoint, query=query):
                    rsp = self.json(endpoint + "?" + urllib.parse.urlencode(query))
                    self.assertEqual(rsp["err"], "params.invalid")
                    self.assertNotIn("Traceback", rsp.get("msg", ""))

    def test_valid_pagination_behavior_unchanged(self):
        users = self.json("/api/admin/users?num=1&page=1")
        self.assertEqual(users["err"], "ok")
        self.assertEqual(len(users["users"]["items"]), 1)
        self.assertGreaterEqual(users["users"]["total"], 1)

        users_all = self.json("/api/admin/users?num=0")
        self.assertEqual(users_all["err"], "ok")
        self.assertEqual(len(users_all["users"]["items"]), users_all["users"]["total"])

        books = self.json("/api/admin/book/list?num=1&page=1&sort=id")
        self.assertEqual(books["err"], "ok")
        self.assertEqual(len(books["items"]), 1)

        books_all = self.json("/api/admin/book/list?num=-1&sort=id")
        self.assertEqual(books_all["err"], "ok")
        self.assertEqual(len(books_all["items"]), books_all["total"])
