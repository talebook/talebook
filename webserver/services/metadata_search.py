import asyncio
import re
from array import array
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from heapq import nsmallest
from pathlib import Path


SEARCH_FIELDS = ("title", "authors", "tags", "publisher", "series")
SUGGESTION_FIELDS = {"title": "title", "author": "authors"}
DICTIONARY = Path(__file__).resolve().parents[1] / "plugins" / "tool" / "zh_converter" / "dictionary" / "TSCharacters.txt"
CHINESE_SEARCH_TEXT = re.compile(r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U000323af·‧]")
CALIBRE_SYNTAX = re.compile(r'[:()"\\]|(?:^|\s)(?:[=~^]|(?:and|or|not)(?=\s|$))', re.IGNORECASE)
_SEARCH_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="metadata-search")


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


def suggest_search_terms(cache, keyword, scope, private_book_ids):
    if not 0 < len(keyword) <= 200 or CALIBRE_SYNTAX.search(keyword):
        return []
    fields = SUGGESTION_FIELDS if scope == "all" else {scope: SUGGESTION_FIELDS[scope]}
    keyword_key = simplified_search_key(keyword)
    original_key = keyword.casefold()
    matches = {}

    with cache.read_lock:
        for field, cache_field in fields.items():
            for item_id, name in cache.get_id_map(cache_field).items():
                if not name:
                    continue
                key = simplified_search_key(name)
                position = key.find(keyword_key)
                if position < 0:
                    continue
                if field == "title":
                    visible = item_id not in private_book_ids
                else:
                    visible = not cache.books_for_field(cache_field, item_id).issubset(private_book_ids)
                if not visible:
                    continue
                relevance = 0 if key == keyword_key else 1 if position == 0 else 2
                rank = (relevance, original_key not in name.casefold(), key, name)
                if key not in matches or rank < matches[key][0]:
                    matches[key] = (rank, field)

    return [
        {"name": name, "query": _suggestion_query(name, field, scope)}
        for (_, _, _, name), field in nsmallest(8, matches.values())
    ]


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
