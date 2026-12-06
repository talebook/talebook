import json
from unittest.mock import patch

from tests.test_main import Q, TestApp, temporary_book_scope
from tests.test_main import setUpModule as init
from webserver.handlers.base import BaseHandler


def setUpModule():
    init()


class TestSearchSuggestions(TestApp):
    def create_book(self, title, authors):
        from calibre.ebooks.metadata.book.base import Metadata

        db = self._app.settings["legacy"]
        book_id = db.create_book_entry(Metadata(title, authors))
        self.addCleanup(db.delete_book, book_id, permanent=True)
        return book_id

    def suggestions(self, term, field="all"):
        response = self.fetch(f"/api/search/suggestions?name={Q(term)}&field={Q(field)}")
        self.assertEqual(response.code, 200)
        self.assertEqual(response.headers["Cache-Control"], "private, no-store")
        payload = json.loads(response.body)
        self.assertEqual(payload["err"], "ok", payload)
        return payload["items"]

    def names(self, term, field="all"):
        return [item["name"] for item in self.suggestions(term, field)]

    def test_visibility_and_shared_authors(self):
        self.create_book("台湾秘本", ["餘華共筆"])
        private = self.create_book("臺灣秘本", ["祕名作家", "餘華共筆"])
        unowned = self.create_book("臺灣無主私藏", ["祕名無主"])
        roles = [(None, False), (3, False), (2, False), (1, True)]

        with (
            temporary_book_scope(private, "private", collector_id=2),
            temporary_book_scope(unowned, "private", collector_id=None),
        ):
            for user_id, admin in roles:
                with (
                    self.subTest(user_id=user_id, admin=admin),
                    patch.object(BaseHandler, "user_id", return_value=user_id),
                    patch.object(BaseHandler, "is_admin", return_value=admin),
                ):
                    self.assertEqual(self.names("臺灣秘本"), ["臺灣秘本" if user_id == 2 or admin else "台湾秘本"])
                    self.assertEqual(self.names("余华共", "author"), ["餘華共筆"])
                    self.assertEqual(self.names("祕名作", "author"), ["祕名作家"] if user_id == 2 or admin else [])
                    self.assertEqual(self.names("無主私藏"), ["臺灣無主私藏"] if admin else [])
                    self.assertEqual(self.names("祕名無", "author"), ["祕名無主"] if admin else [])

    def test_selected_candidate_round_trips_through_existing_search(self):
        book_id = self.create_book('Atlas: "Quoted" and (North)', ["Example, Reader", "餘華別傳"])
        for keyword, field, expected in [
            ("Atlas", "all", 'Atlas: "Quoted" and (North)'),
            ("example", "author", "Example, Reader"),
            ("余华别", "all", "餘華別傳"),
        ]:
            with self.subTest(keyword=keyword, field=field):
                (candidate,) = self.suggestions(keyword, field)
                self.assertEqual(candidate["name"], expected)
                result = self.json("/api/search?name=" + Q(candidate["query"]))
                self.assertEqual(result["err"], "ok", result)
                self.assertIn(book_id, [book["id"] for book in result["books"]])

        self.assertEqual(self.suggestions("  "), [])
        self.assertEqual(self.suggestions("Atlas", "isbn"), [])
        self.assertEqual(self.suggestions("title:Atlas"), [])
