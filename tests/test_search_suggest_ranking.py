import asyncio
from contextlib import contextmanager
from unittest.mock import patch

from webserver.services import metadata_search
from webserver.services.metadata_search import search_suggestions, suggest_search_terms


class Catalog:
    def __init__(self, titles=None, authors=None, author_books=None):
        self.titles = (
            {
                1: "甲風",
                2: "風",
                3: "风景",
                4: "風景",
                5: '風語："遠方"',
                **{6 + i: f"風車第{i}卷" for i in range(12)},
            }
            if titles is None
            else titles
        )
        self.authors = {1: "風行者", 2: "冰風", 3: "風見"} if authors is None else authors
        self.author_books = {1: {1, 4}, 2: {4}, 3: {5}} if author_books is None else author_books
        self.clear_search_cache_count = 0
        self.field_reads = []
        self.link_reads = []
        self.locked = False

    @property
    @contextmanager
    def read_lock(self):
        assert not self.locked
        self.locked = True
        try:
            yield
        finally:
            self.locked = False

    def all_book_ids(self, type=len):
        assert self.locked
        return type(self.titles)

    def get_id_map(self, field):
        assert self.locked
        self.field_reads.append(field)
        return (self.titles if field == "title" else self.authors).copy()

    def books_for_field(self, field, item_id):
        assert self.locked
        self.link_reads.append(item_id)
        return self.author_books[item_id]


def test_suggestion_order_limit_and_original_spelling():
    results = suggest_search_terms(Catalog(), "風", "all", {4})
    names = [item["name"] for item in results]
    assert len(names) == 8
    assert names[:3] == ["風", "風行者", "風見"]
    assert "風景" not in names
    assert "冰風" not in names

    results = suggest_search_terms(Catalog(), "風景", "title", {4})
    assert results == [{"name": "风景", "query": 'title:"=风景"'}]
    assert suggest_search_terms(Catalog(), "風語", "all", set()) == [
        {"name": '風語："遠方"', "query": 'title:"=風語：\\"遠方\\""'},
    ]
    assert suggest_search_terms(Catalog(), "title:風", "all", set()) == []
    assert suggest_search_terms(Catalog(), "風" * 201, "all", set()) == []


def test_suggestion_case_folding_and_visibility_precede_deduplication():
    catalog = Catalog(titles={1: "TALe", 2: "Tale", 3: "A Tale", 4: "Tale & Co"})
    results = suggest_search_terms(catalog, "TALe", "title", {1})
    assert [item["name"] for item in results] == ["Tale", "Tale & Co", "A Tale"]


def test_typing_reuses_one_snapshot_and_only_reads_ranked_candidates_outside_the_lock():
    catalog = Catalog(
        titles={i: f"Atlas {i:05}" for i in range(50_000)},
        authors={1: "Atlas Author"},
        author_books={1: {1}},
    )
    original_build = metadata_search._build_suggestion_index
    original_normalize = metadata_search.simplified_search_key
    reads = []

    class CountedTerms:
        def __init__(self, terms):
            self.terms = terms
            reads.append(0)

        def __len__(self):
            return len(self.terms)

        def __getitem__(self, index):
            assert not catalog.locked
            reads[-1] += 1
            return self.terms[index]

    def counted_index(*args):
        terms, *rest = original_build(*args)
        return CountedTerms(terms), *rest

    def normalize(value):
        assert not catalog.locked
        return original_normalize(value)

    async def type_queries():
        return await asyncio.gather(*(search_suggestions(catalog, text, "all", set()) for text in ("a", "at", "atl", "atla")))

    with (
        patch.object(metadata_search, "_build_suggestion_index", side_effect=counted_index),
        patch.object(metadata_search, "simplified_search_key", side_effect=normalize),
    ):
        results = asyncio.run(type_queries())

    assert [len(items) for items in results] == [8] * 4
    assert catalog.field_reads == ["title", "authors"]
    assert catalog.link_reads == [1]
    # Includes the binary-search probes as well as the selected terms.
    assert len(reads) == 4
    assert max(reads) < 64


def test_cached_suggestions_apply_current_visibility_and_refresh_author_links():
    catalog = Catalog(titles={1: "台湾秘本", 2: "臺灣秘本"}, authors={4: "餘華"}, author_books={4: {1, 2}})
    assert suggest_search_terms(catalog, "臺灣", "all", set()) == [{"name": "臺灣秘本", "query": "臺灣秘本"}]
    assert suggest_search_terms(catalog, "臺灣", "all", {2}) == [{"name": "台湾秘本", "query": "台湾秘本"}]
    assert suggest_search_terms(catalog, "余华", "author", {2}) == [{"name": "餘華", "query": 'author:"=餘華"'}]
    assert suggest_search_terms(catalog, "余华", "author", {1, 2}) == []
    assert catalog.field_reads == ["title", "authors"]

    catalog.author_books[4].remove(1)
    catalog.titles[2] = "臺灣紀事"
    catalog.clear_search_cache_count += 1
    assert suggest_search_terms(catalog, "余华", "author", {2}) == []
    assert suggest_search_terms(catalog, "臺灣紀事", "title", set()) == [{"name": "臺灣紀事", "query": 'title:"=臺灣紀事"'}]
    assert catalog.field_reads == ["title", "authors"] * 2

    del catalog.titles[2]
    assert suggest_search_terms(catalog, "臺灣紀事", "title", set()) == []
    assert catalog.field_reads == ["title", "authors"] * 3


def test_suggestions_retry_if_author_loses_its_public_book_while_ranking():
    catalog = Catalog(titles={1: "公开书", 2: "私藏书"}, authors={4: "餘華"}, author_books={4: {1, 2}})
    original_candidates = metadata_search._suggestion_candidates

    def edit_during_ranking(*args):
        if catalog.clear_search_cache_count == 0:
            catalog.author_books[4].remove(1)
            catalog.clear_search_cache_count += 1
        return original_candidates(*args)

    with patch.object(metadata_search, "_suggestion_candidates", side_effect=edit_during_ranking):
        assert suggest_search_terms(catalog, "余华", "author", {2}) == []
    assert catalog.field_reads == ["title", "authors"] * 2
