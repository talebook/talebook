from webserver.services.duplicate_review import review


class FakeCache:
    def __init__(self):
        self.books = {
            1: {
                "title": "The Book!",
                "authors": ["Alice"],
                "formats": ["EPUB"],
                "identifiers": {},
            },
            2: {
                "title": "the   book",
                "authors": ["alice"],
                "formats": ["PDF"],
                "identifiers": {},
            },
            3: {
                "title": "Other work",
                "authors": ["Bob"],
                "formats": ["EPUB"],
                "identifiers": {"isbn": "978-0-306-40615-7"},
            },
            4: {
                "title": "Different title",
                "authors": ["Carol"],
                "formats": ["MOBI"],
                "identifiers": {"ISBN13": "9780306406157"},
            },
            5: {
                "title": "Unique",
                "authors": ["Dana"],
                "formats": ["EPUB"],
                "identifiers": {},
            },
        }

    def all_book_ids(self, type=None):
        ids = sorted(self.books)
        return len(ids) if type is len else ids

    def field_for(self, field, book_id):
        book = self.books.get(book_id, {})
        return book.get(field)


class TestDuplicateReview:
    def test_groups_by_title_author_and_isbn_without_writes(self):
        cache = FakeCache()
        before = {book_id: dict(book) for book_id, book in cache.books.items()}
        result = review(cache, page=1, page_size=10)
        assert result["err"] == "ok"
        assert result["readonly"] is True
        assert result["total_groups"] == 2
        by_ids = {tuple(book["id"] for book in group["books"]): group for group in result["groups"]}
        assert set(by_ids) == {(1, 2), (3, 4)}
        assert by_ids[(1, 2)]["reasons"] == ["title_author"]
        assert by_ids[(3, 4)]["reasons"] == ["isbn"]
        assert cache.books == before

    def test_reason_filter_and_pagination(self):
        cache = FakeCache()
        only_isbn = review(cache, reason="isbn")
        assert only_isbn["total_groups"] == 1
        assert only_isbn["groups"][0]["reasons"] == ["isbn"]
        page = review(cache, page=1, page_size=1)
        assert page["total_groups"] == 2
        assert len(page["groups"]) == 1
        assert page["has_more"] is True
