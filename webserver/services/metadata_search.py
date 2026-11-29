import re
from functools import lru_cache
from pathlib import Path


SEARCH_FIELDS = ("title", "authors", "tags", "publisher", "series")
DICTIONARY = Path(__file__).resolve().parents[1] / "plugins" / "tool" / "zh_converter" / "dictionary" / "TSCharacters.txt"
CHINESE_SEARCH_TEXT = re.compile(r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U000323af·‧]")
CALIBRE_SYNTAX = re.compile(r'[:()"\\]|(?:^|\s)(?:[=~^]|(?:and|or|not)(?=\s|$))', re.IGNORECASE)


@lru_cache(maxsize=1)
def _character_table():
    mapping = {"‧": "·"}
    with DICTIONARY.open(encoding="utf-8") as lines:
        for line in lines:
            if not line.strip() or line.startswith("#"):
                continue
            character, variants = line.split("\t", 1)
            mapping[character] = variants.split()[0]
    return str.maketrans(mapping)


@lru_cache(maxsize=65536)
def simplified_search_key(value):
    if CHINESE_SEARCH_TEXT.search(value):
        value = value.translate(_character_table())
    return value.casefold()


def supports_simplified_keywords(query):
    return bool(CHINESE_SEARCH_TEXT.search(query) and not CALIBRE_SYNTAX.search(query))


def search_books(cache, query, *, simplified=False):
    if not simplified or not supports_simplified_keywords(query):
        return cache.search(query)

    # Calibre's unquoted keyword lists use AND. Union the character matches
    # into each native term before intersecting so terms can span fields.
    with cache.read_lock:
        terms = query.split()
        native = {term: set(cache.search(term)) for term in terms}
        normalized = {term: simplified_search_key(term) for term in terms if CHINESE_SEARCH_TEXT.search(term)}
        for field in SEARCH_FIELDS:
            # For titles the field IDs are book IDs. Related fields are
            # already indexed by distinct value in Calibre's live cache.
            for item_id, value in cache.get_id_map(field).items():
                if not value or not CHINESE_SEARCH_TEXT.search(value):
                    continue
                value = simplified_search_key(value)
                matching_terms = [term for term, key in normalized.items() if key in value]
                if matching_terms:
                    book_ids = {item_id} if field == "title" else cache.books_for_field(field, item_id)
                    for term in matching_terms:
                        native[term].update(book_ids)
        return set.intersection(*native.values())
