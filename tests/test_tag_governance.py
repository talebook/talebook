import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from webserver.models import TagRenameSnapshot, user_syncdb
from webserver.services.tag_governance import (
    TagGovernanceError,
    apply_rename,
    history,
    preview,
    undo_rename,
)


class FakeCache:
    def __init__(self):
        self.tags = {1: ["old", "keep"], 2: ["old"], 3: ["target"]}
        self.titles = {1: "First", 2: "Second", 3: "Third"}
        self.authors = {1: ["A"], 2: ["B"], 3: ["C"]}

    def all_book_ids(self, type=None):
        ids = sorted(self.tags)
        return len(ids) if type is len else ids

    def has_id(self, book_id):
        return int(book_id) in self.tags

    def field_for(self, field, book_id):
        if field == "tags":
            return list(self.tags.get(book_id, []))
        if field == "title":
            return self.titles.get(book_id)
        if field == "authors":
            return self.authors.get(book_id, [])
        if field == "formats":
            return ["EPUB"]
        return None

    def _all_tags(self):
        return sorted({tag for tags in self.tags.values() for tag in tags})

    def get_item_id(self, field, name):
        assert field == "tags"
        names = self._all_tags()
        return names.index(name) + 1 if name in names else None

    def search(self, query):
        marker = 'tags:"='
        if marker in query:
            value = query.split(marker, 1)[1].split('"', 1)[0].replace('\\"', '"').replace("\\\\", "\\")
            return {book_id for book_id, tags in self.tags.items() if value in tags}
        return set()

    def rename_items(self, field, mapping):
        assert field == "tags"
        old_names = self._all_tags()
        old_by_id = {index + 1: name for index, name in enumerate(old_names)}
        rename = {old_by_id[tag_id]: new_name for tag_id, new_name in mapping.items() if tag_id in old_by_id}
        for book_id, tags in list(self.tags.items()):
            updated = []
            for tag in tags:
                replacement = rename.get(tag, tag)
                if replacement not in updated:
                    updated.append(replacement)
            self.tags[book_id] = updated
        return {}, {}


class FakeDb:
    def __init__(self, cache):
        self.new_api = cache
        self.cache = cache

    def set_tags(self, book_id, tags):
        self.cache.tags[int(book_id)] = list(tags)


class TestTagGovernance:
    def setup_method(self):
        engine = create_engine("sqlite://")
        user_syncdb(engine)
        self.sessions = sessionmaker(bind=engine)
        self.cache = FakeCache()
        self.db = FakeDb(self.cache)

    def test_preview_apply_merge_and_undo_restore_original_tags(self):
        result = preview(self.cache, "old", "target")
        assert result["affected_count"] == 2
        assert result["merge"] is True and result["target_exists"] is True
        assert [book["id"] for book in result["affected_books"]] == [1, 2]
        with self.sessions() as session:
            snapshot = apply_rename(session, self.cache, self.db, 1, "old", "target")
            assert snapshot.affected_count == 2
            assert self.cache.tags == {1: ["target", "keep"], 2: ["target"], 3: ["target"]}
            rows = history(session)
            assert len(rows) == 1 and rows[0]["can_undo"] is True
            undone = undo_rename(session, self.cache, self.db, snapshot.id, 1)
            assert undone["restored"] == 2
            assert self.cache.tags == {1: ["old", "keep"], 2: ["old"], 3: ["target"]}
            assert history(session)[0]["can_undo"] is False
            assert session.query(TagRenameSnapshot).count() == 1
            with pytest.raises(TagGovernanceError) as error:
                undo_rename(session, self.cache, self.db, snapshot.id, 1)
            assert error.value.code == "tag.snapshot.undone"

    def test_validation_and_missing_tag_errors(self):
        with pytest.raises(TagGovernanceError) as error:
            preview(self.cache, "same", "same")
        assert error.value.code == "params.tag.noop"
        with pytest.raises(TagGovernanceError) as error:
            preview(self.cache, "", "x")
        assert error.value.code == "params.tag.invalid"
        with self.sessions() as session:
            with pytest.raises(TagGovernanceError) as error:
                apply_rename(session, self.cache, self.db, 1, "missing", "x")
            assert error.value.code == "tag.not_found"
            with pytest.raises(TagGovernanceError) as error:
                undo_rename(session, self.cache, self.db, 999, 1)
            assert error.value.code == "tag.snapshot.not_found"
