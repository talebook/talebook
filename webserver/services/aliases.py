#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

from array import array
from collections import OrderedDict, defaultdict
from itertools import chain
from threading import Lock
from weakref import WeakKeyDictionary

from sqlalchemy import event
from sqlalchemy.orm import Session

from webserver.models import AuthorAlias, BookAlias
from webserver.services.metadata_search import simplified_search_key


MAX_ALIAS_LENGTH = 500
MAX_ALIASES_PER_ITEM = 50
_ALIAS_MODELS = (BookAlias, AuthorAlias)
_ALIAS_WRITE = "talebook.alias_search_write"
_alias_indexes = WeakKeyDictionary()
_alias_indexes_lock = Lock()


class _AliasPostings:
    def __init__(self, entries):
        self.records = []
        self.postings = defaultdict(lambda: array("I"))
        for name, value in entries:
            name = simplified_search_key(name)
            position = len(self.records)
            self.records.append((name, value))
            for char in set(name):
                self.postings[char].append(position)

    def match(self, keyword):
        candidates = min((self.postings.get(char, ()) for char in set(keyword)), key=len)
        return {self.records[pos][1] for pos in candidates if keyword in self.records[pos][0]}


class _AliasSnapshot:
    def __init__(self, session):
        book_aliases = session.query(BookAlias.normalized_name, BookAlias.book_id).yield_per(500)
        self.books = _AliasPostings(book_aliases)

        self.author_groups = defaultdict(list)
        author_aliases = session.query(AuthorAlias.normalized_name, AuthorAlias.canonical_normalized_name, AuthorAlias.name)
        self.authors = _AliasPostings(self._group_authors(author_aliases.yield_per(500)))

    def _group_authors(self, rows):
        for name, canonical, display_name in rows:
            self.author_groups[canonical].append(display_name)
            yield name, canonical

    def match(self, keyword):
        authors = [name for canonical in self.authors.match(keyword) for name in self.author_groups[canonical]]
        return self.books.match(keyword), authors


class _AliasSearchCache:
    def __init__(self):
        self._load_lock = Lock()
        self.generation = object()
        self._entry = None

    def snapshot(self, session):
        with self._load_lock:
            while True:
                generation = self.generation
                if self._entry is not None and self._entry[0] is generation:
                    return self._entry[1]
                snapshot = _AliasSnapshot(session)
                if self.generation is generation:
                    self._entry = generation, snapshot
                    return snapshot
                # A concurrent commit may have changed the rows while loading.
                # Restart the worker's read transaction to see the new version.
                session.rollback()


def find_simplified_alias_matches(session_factory, keyword):
    keyword = simplified_search_key(normalize_alias(keyword))
    with session_factory() as session:
        with _alias_indexes_lock:
            engine = session.get_bind().engine
            cache = _alias_indexes.get(engine)
            # 同一数据库的工作线程共用索引，切换数据库时从独立快照开始。
            if cache is None:
                cache = _alias_indexes[engine] = _AliasSearchCache()
        snapshot = cache.snapshot(session)
    return snapshot.match(keyword)


@event.listens_for(Session, "after_flush")
def _track_flushed_aliases(session, _flush_context):
    if any(isinstance(row, _ALIAS_MODELS) for row in chain(session.new, session.dirty, session.deleted)):
        session.info[_ALIAS_WRITE] = True


@event.listens_for(Session, "do_orm_execute")
def _track_bulk_alias_writes(state):
    # Bulk ORM writes bypass the flush hook, so flag them here for commit-time invalidation.
    if state.is_insert or state.is_update or state.is_delete:
        mapper = state.bind_mapper
        if mapper is not None and mapper.class_ in _ALIAS_MODELS:
            state.session.info[_ALIAS_WRITE] = True


@event.listens_for(Session, "after_commit")
def _invalidate_committed_aliases(session):
    if not session.in_nested_transaction() and session.info.get(_ALIAS_WRITE):
        with _alias_indexes_lock:
            cache = _alias_indexes.get(session.get_bind().engine)
            if cache is not None:
                # Publishing a fresh token does not wait for a worker's rebuild.
                cache.generation = object()


@event.listens_for(Session, "after_transaction_end")
def _clear_alias_write_flag(session, transaction):
    if transaction.parent is None:
        session.info.pop(_ALIAS_WRITE, None)


class AliasConflictError(ValueError):
    pass


def clean_alias_name(value):
    if not isinstance(value, str):
        raise ValueError("alias must be a string")
    value = " ".join(value.split())
    if not value:
        raise ValueError("alias cannot be empty")
    if len(value) > MAX_ALIAS_LENGTH:
        raise ValueError("alias is too long")
    return value


def normalize_alias(value):
    return clean_alias_name(value).casefold()


def clean_aliases(values, excluded=()):
    if values is None:
        return []
    if not isinstance(values, list):
        raise ValueError("aliases must be a list")
    if len(values) > MAX_ALIASES_PER_ITEM:
        raise ValueError("too many aliases")

    excluded_names = set()
    for value in excluded:
        try:
            excluded_names.add(normalize_alias(value))
        except (TypeError, ValueError):
            continue
    cleaned = OrderedDict()
    for value in values:
        name = clean_alias_name(value)
        normalized = name.casefold()
        if normalized not in excluded_names:
            cleaned.setdefault(normalized, name)
    return list(cleaned.values())


def calibre_author_merge_plan(cache, names, canonical):
    """Build a Calibre author-id rename map and the books it will affect."""
    canonical = clean_alias_name(canonical)
    member_names = {normalize_alias(canonical)}
    for name in names:
        try:
            member_names.add(normalize_alias(name))
        except (TypeError, ValueError):
            continue

    rename_map = {}
    affected_books = set()
    for author_id, data in cache.author_data().items():
        name = data.get("name")
        try:
            is_member = normalize_alias(name) in member_names
        except (TypeError, ValueError):
            continue
        if is_member and name != canonical:
            rename_map[author_id] = canonical
            affected_books.update(cache.books_for_field("authors", author_id))
    return rename_map, affected_books


class AliasService:
    def __init__(self, session):
        self.session = session

    def get_book_aliases(self, book_id):
        rows = self.session.query(BookAlias).filter(BookAlias.book_id == int(book_id)).order_by(BookAlias.id.asc()).all()
        return [row.name for row in rows]

    def replace_book_aliases(self, book_id, aliases, title=None):
        aliases = clean_aliases(aliases, excluded=[title] if title else [])
        self.session.query(BookAlias).filter(BookAlias.book_id == int(book_id)).delete()
        for name in aliases:
            self.session.add(
                BookAlias(
                    book_id=int(book_id),
                    name=name,
                    normalized_name=normalize_alias(name),
                )
            )
        self.session.commit()
        return aliases

    def delete_book_aliases(self, book_id):
        self.session.query(BookAlias).filter(BookAlias.book_id == int(book_id)).delete()

    def find_book_ids(self, keyword):
        keyword = normalize_alias(keyword)
        rows = self.session.query(BookAlias.book_id).filter(BookAlias.normalized_name.contains(keyword)).distinct().all()
        return {row.book_id for row in rows}

    def author_mapping(self):
        rows = self.session.query(AuthorAlias.normalized_name, AuthorAlias.canonical_name).all()
        return {row.normalized_name: row.canonical_name for row in rows}

    def _author_row(self, name):
        try:
            normalized = normalize_alias(name)
        except ValueError:
            return None
        return self.session.query(AuthorAlias).filter(AuthorAlias.normalized_name == normalized).first()

    def canonical_author(self, name):
        row = self._author_row(name)
        return row.canonical_name if row else clean_alias_name(name)

    def author_names(self, name):
        canonical = self.canonical_author(name)
        canonical_normalized = normalize_alias(canonical)
        rows = (
            self.session.query(AuthorAlias)
            .filter(AuthorAlias.canonical_normalized_name == canonical_normalized)
            .order_by(AuthorAlias.name.asc())
            .all()
        )
        names = OrderedDict([(canonical_normalized, canonical)])
        for row in rows:
            names.setdefault(row.normalized_name, row.name)
        return list(names.values())

    def get_author_group(self, name):
        canonical = self.canonical_author(name)
        names = self.author_names(canonical)
        aliases = [value for value in names if normalize_alias(value) != normalize_alias(canonical)]
        return {"canonical": canonical, "aliases": aliases, "names": names}

    def matching_author_names(self, keyword):
        keyword = normalize_alias(keyword)
        rows = (
            self.session.query(AuthorAlias.canonical_normalized_name)
            .filter(AuthorAlias.normalized_name.contains(keyword))
            .distinct()
            .all()
        )
        matching_canonicals = {row.canonical_normalized_name for row in rows}
        if not matching_canonicals:
            return []
        rows = self.session.query(AuthorAlias).filter(AuthorAlias.canonical_normalized_name.in_(matching_canonicals)).all()
        return list(OrderedDict((row.normalized_name, row.name) for row in rows).values())

    def replace_author_group(self, source_name, canonical, aliases, absorb_conflicts=False):
        source_group = self.get_author_group(source_name)
        canonical = clean_alias_name(canonical)
        requested_values = [canonical] + (aliases or [])
        if normalize_alias(canonical) != normalize_alias(source_group["canonical"]):
            requested_values.append(source_group["canonical"])
        requested_names = clean_aliases(requested_values)
        requested_normalized = {normalize_alias(name) for name in requested_names}

        existing_rows = self.session.query(AuthorAlias).filter(AuthorAlias.normalized_name.in_(requested_normalized)).all()
        source_canonical = normalize_alias(source_group["canonical"])
        foreign_canonicals = {
            row.canonical_normalized_name for row in existing_rows if row.canonical_normalized_name != source_canonical
        }
        if foreign_canonicals and not absorb_conflicts:
            conflicting = sorted(row.name for row in existing_rows if row.canonical_normalized_name in foreign_canonicals)
            raise AliasConflictError("aliases already belong to another author: %s" % ", ".join(conflicting))

        absorbed_rows = []
        if foreign_canonicals:
            absorbed_rows = (
                self.session.query(AuthorAlias).filter(AuthorAlias.canonical_normalized_name.in_(foreign_canonicals)).all()
            )

        all_names = OrderedDict()
        for name in requested_names + [row.name for row in absorbed_rows]:
            all_names.setdefault(normalize_alias(name), clean_alias_name(name))

        obsolete_canonicals = foreign_canonicals | {source_canonical}
        obsolete_rows = (
            self.session.query(AuthorAlias).filter(AuthorAlias.canonical_normalized_name.in_(obsolete_canonicals)).all()
        )
        existing_by_name = {row.normalized_name: row for row in obsolete_rows}
        for row in obsolete_rows:
            if row.normalized_name not in all_names:
                self.session.delete(row)

        canonical_normalized = normalize_alias(canonical)
        for normalized, name in all_names.items():
            row = existing_by_name.get(normalized)
            if row is None:
                row = AuthorAlias(
                    normalized_name=normalized,
                )
                self.session.add(row)
            row.name = canonical if normalized == canonical_normalized else name
            row.canonical_name = canonical
            row.canonical_normalized_name = canonical_normalized
        self.session.commit()
        return self.get_author_group(canonical)
