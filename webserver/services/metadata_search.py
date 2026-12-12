import asyncio
import re
from array import array
from bisect import bisect_left, bisect_right
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from operator import attrgetter
from pathlib import Path


SEARCH_FIELDS = ("title", "authors", "tags", "publisher", "series")
SUGGESTION_FIELDS = {"title": "title", "author": "authors"}
DICTIONARY = Path(__file__).resolve().parents[1] / "plugins" / "tool" / "zh_converter" / "dictionary" / "TSCharacters.txt"
CHINESE_SEARCH_TEXT = re.compile(r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U000323af·‧]")
CALIBRE_SYNTAX = re.compile(r'[:()"\\]|(?:^|\s)(?:[=~^]|(?:and|or|not)(?=\s|$))', re.IGNORECASE)
_SEARCH_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="metadata-search")
_SUGGESTION_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="search-suggestions")


def filter_library_book_ids(cache, ids, *, formats=(), query="", title=""):
    """Filter catalog metadata in input order, without loading full book records."""
    query = query.strip().lower()
    title = title.strip().lower()
    formats = set(formats)
    if not (formats or query or title):
        return ids

    matches = []
    for book_id in ids:
        matching_formats = formats.intersection(cache.field_for("formats", book_id)) if formats else ()
        if formats and not matching_formats:
            continue
        if title or query:
            book_title = (cache.field_for("title", book_id) or "").lower()
            if title and title not in book_title:
                continue
            if query and query not in book_title:
                authors = " ".join(cache.field_for("authors", book_id)).lower()
                if query not in f"{book_title} {authors}":
                    continue
        # A Calibre record can still name a format whose file is missing.
        if matching_formats and not any(cache.has_format(book_id, fmt) for fmt in matching_formats):
            continue
        matches.append(book_id)
    return matches


@lru_cache(maxsize=1)
def _character_table():
    mapping = {"‧": "·"}
    # 逐字符取词典首选字形，保持搜索键稳定，避免词组转换改写书名。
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
    # 字段筛选和布尔表达式保留 Calibre 原生语义，简繁索引只补充普通关键词。
    return bool(CHINESE_SEARCH_TEXT.search(query) and not CALIBRE_SYNTAX.search(query))


def _suggestion_query(name, field, scope):
    if scope == "all" and not CALIBRE_SYNTAX.search(name):
        return name
    escaped = name.replace("\\", "\\\\").replace('"', '\\"')
    return f'{field}:"={escaped}"'


@dataclass(frozen=True, slots=True)
class _SuggestionTerm:
    key: str
    spelling: str
    name: str
    field: str
    item_id: int


@lru_cache(maxsize=1)
def _build_suggestion_index(cache, _revision_key):
    # Only copy Calibre data under its lock. Normalization and sorting run on the snapshots.
    with cache.read_lock:
        snapshots = {field: cache.get_id_map(cache_field) for field, cache_field in SUGGESTION_FIELDS.items()}
        author_books = {item_id: frozenset(cache.books_for_field("authors", item_id)) for item_id in snapshots["author"]}

    terms = sorted(
        (
            _SuggestionTerm(simplified_search_key(name), name.casefold(), name, field, item_id)
            for field, names in snapshots.items()
            for item_id, name in names.items()
            if name
        ),
        key=attrgetter("key", "name"),
    )
    normalized_postings = defaultdict(lambda: array("I"))
    spelling_postings = defaultdict(lambda: array("I"))
    for index, term in enumerate(terms):
        for char in set(term.key):
            normalized_postings[char].append(index)
        for char in set(term.spelling):
            spelling_postings[char].append(index)
    return terms, normalized_postings, spelling_postings, author_books


def _suggestion_candidates(terms, normalized_postings, spelling_postings, key, spelling, scope):
    term_key = attrgetter("key")
    first = bisect_left(terms, key, key=term_key)
    exact_end = bisect_right(terms, key, lo=first, key=term_key)
    prefix_end = bisect_right(terms, key, lo=exact_end, key=lambda term: term.key[: len(key)])
    phases = (((first, exact_end),), ((exact_end, prefix_end),), ((0, first), (prefix_end, len(terms))))
    # Intersect each rank's range with its rarest query character. Within a rank,
    # try matching the typed spelling first and keep the index's stable order.
    literal_ids = min((spelling_postings.get(char, ()) for char in set(spelling)), key=len)
    normalized_ids = min((normalized_postings.get(char, ()) for char in set(key)), key=len)
    for ranges in phases:
        for literal, indexes in ((True, literal_ids), (False, normalized_ids)):
            for start, stop in ranges:
                left = bisect_left(indexes, start)
                right = bisect_left(indexes, stop, lo=left)
                for offset in range(left, right):
                    term = terms[indexes[offset]]
                    if (scope == "all" or term.field == scope) and key in term.key and (spelling in term.spelling) == literal:
                        yield term


def suggest_search_terms(cache, keyword, scope, private_book_ids):
    if not 0 < len(keyword) <= 200 or CALIBRE_SYNTAX.search(keyword):
        return []
    key = simplified_search_key(keyword)
    spelling = keyword.casefold()
    for _ in range(2):
        with cache.read_lock:
            revision = _revision(cache)
        terms, normalized_postings, spelling_postings, author_books = _build_suggestion_index(cache, revision)
        results = []
        seen = set()
        for term in _suggestion_candidates(terms, normalized_postings, spelling_postings, key, spelling, scope):
            if term.key in seen:
                continue
            if term.field == "title":
                visible = term.item_id not in private_book_ids
            else:
                visible = not author_books[term.item_id].issubset(private_book_ids)
            if visible:
                seen.add(term.key)
                results.append({"name": term.name, "query": _suggestion_query(term.name, term.field, scope)})
                if len(results) == 8:
                    break
        with cache.read_lock:
            if revision == _revision(cache):
                return results
    return []


async def search_suggestions(cache, keyword, scope, private_book_ids):
    # Serialize builds and searches on a separate worker so concurrent suggestion
    # calls reuse the index and leave the default and regular search pools available.
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_SUGGESTION_EXECUTOR, suggest_search_terms, cache, keyword, scope, private_book_ids)


def _revision(cache):
    # Metadata changes invalidate Calibre's search cache. Deletions can simply
    # discard result IDs, so also track the book count without copying the IDs.
    return cache.clear_search_cache_count, cache.all_book_ids(type=len)


@lru_cache(maxsize=1)
def _build_index(cache, _revision_key):
    # Capture field maps under the read lock, then build postings outside it to keep catalog writes moving.
    with cache.read_lock:
        snapshots = [(field, cache.get_id_map(field)) for field in SEARCH_FIELDS]

    records = []
    postings = defaultdict(lambda: array("I"))
    for field, snapshot in snapshots:
        for item_id, value in snapshot.items():
            if not value or not CHINESE_SEARCH_TEXT.search(value):
                continue
            value = simplified_search_key(value)
            record_id = len(records)
            records.append((value, field, item_id))
            for char in set(CHINESE_SEARCH_TEXT.findall(value)):
                postings[char].append(record_id)
    return records, postings


def _normalized_matches(cache, keywords):
    with cache.read_lock:
        revision = _revision(cache)
    records, postings = _build_index(cache, revision)

    matches = {}
    for keyword in keywords:
        chars = set(CHINESE_SEARCH_TEXT.findall(keyword))
        # 命中的字段必须包含关键词的每个汉字。从最短的候选列表开始，再检查完整关键词。
        candidates = min((postings.get(char, ()) for char in chars), key=len, default=())
        matches[keyword] = [index for index in candidates if keyword in records[index][0]]

    with cache.read_lock:
        # 索引建在元数据快照上。扫描期间若有写入，调用方会按新版本重新查询。
        if revision != _revision(cache):
            return revision, {}
        book_ids = {}
        for keyword, candidates in matches.items():
            hits = book_ids[keyword] = set()
            for index in candidates:
                _, field, item_id = records[index]
                if field == "title":
                    hits.add(item_id)
                else:
                    hits.update(cache.books_for_field(field, item_id))
        return revision, book_ids


@lru_cache(maxsize=1)
def _worker_search(cache, _revision_key):
    from calibre.db.search import Search

    # The request thread still uses Calibre's own mutable parser/result caches.
    return Search(cache, "saved_searches", cache.field_metadata.get_search_terms())


def _search_simplified(cache, query):
    terms = tuple(dict.fromkeys(query.split()))
    normalized = {term: simplified_search_key(term) for term in terms if CHINESE_SEARCH_TEXT.search(term)}
    keywords = set(normalized.values())
    while True:
        revision, extra = _normalized_matches(cache, keywords)
        with cache.read_lock:
            if revision != _revision(cache):
                continue
            search = _worker_search(cache, revision)
            native = search(cache, query, "")
            candidates = set().union(*extra.values()).difference(native)
            # Additional results must match at least one term via the index.
            # Ask Calibre only about their missing terms to preserve AND.
            for term in terms:
                if not candidates:
                    break
                missing = candidates.difference(extra.get(normalized.get(term), ()))
                if missing:
                    candidates.difference_update(missing - search(cache, term, "", book_ids=missing))
            return native | candidates


async def search_books(cache, query):
    if not supports_simplified_keywords(query):
        return cache.search(query)

    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_SEARCH_EXECUTOR, _search_simplified, cache, query)
