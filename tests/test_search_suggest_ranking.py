from contextlib import nullcontext

from webserver.services.metadata_search import suggest_search_terms


class Catalog:
    read_lock = nullcontext()

    def get_id_map(self, field):
        if field == "title":
            return {
                1: "甲風",
                2: "風",
                3: "风景",
                4: "風景",
                5: '風語："遠方"',
                **{6 + i: f"風車第{i}卷" for i in range(12)},
            }
        return {1: "風行者", 2: "冰風", 3: "風見"}

    def books_for_field(self, field, item_id):
        return {1: {1, 4}, 2: {4}, 3: {5}}[item_id]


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
    catalog = Catalog()
    catalog.get_id_map = lambda field: {1: "TALe", 2: "Tale", 3: "A Tale", 4: "Tale & Co"} if field == "title" else {}
    results = suggest_search_terms(catalog, "TALe", "title", {1})
    assert [item["name"] for item in results] == ["Tale", "Tale & Co", "A Tale"]
