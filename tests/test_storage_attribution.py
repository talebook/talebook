from pathlib import Path
from tempfile import TemporaryDirectory

from webserver.services.storage_attribution import summarize


class FakeCache:
    def __init__(self, root):
        self.root = Path(root)
        self.formats = {1: ["EPUB", "PDF"], 2: ["EPUB"], 3: ["MOBI"]}
        self.paths = {
            1: {"EPUB": str(self.root / "one.epub"), "PDF": str(self.root / "one.pdf")},
            2: {"EPUB": str(self.root / "two.epub")},
            3: {"MOBI": str(self.root / "missing.mobi")},
        }

    def all_book_ids(self, type=None):
        ids = [1, 2, 3]
        return len(ids) if type is len else ids

    def field_for(self, field, book_id):
        if field == "formats":
            return list(self.formats.get(book_id, []))
        if field == "title":
            return "Book %d" % book_id
        if field == "authors":
            return ["Author %d" % book_id]
        return None

    def format_abspath(self, book_id, fmt):
        return self.paths.get(book_id, {}).get(fmt)


class TestStorageAttribution:
    def test_summary_and_duplicate_hints_are_readonly(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "one.epub").write_bytes(b"A" * 100)
            (root / "one.pdf").write_bytes(b"P" * 50)
            (root / "two.epub").write_bytes(b"A" * 100)
            cache = FakeCache(root)
            result = summarize(
                cache,
                library_path=root,
                top=5,
                include_duplicates=True,
                trash_sizes={"trash": 30, "upload": 20},
                trash_books=[{"id": 9}],
            )
            summary = result["summary"]
            assert summary["books"] == 3
            assert summary["files"] == 3
            assert summary["missing_files"] == 1
            assert summary["total_bytes"] == 250
            assert summary["formats"][0] == {"format": "EPUB", "count": 2, "bytes": 200}
            assert summary["largest_books"][0]["book_id"] == 1
            assert summary["largest_files"][0]["bytes"] == 100
            assert summary["duplicates"]["total_groups"] == 1
            assert summary["duplicates"]["wasted_bytes"] == 100
            assert summary["duplicates"]["readonly_hint"] is True
            assert summary["reclaimable"] == {
                "trash_bytes": 30,
                "upload_bytes": 20,
                "total_bytes": 50,
                "trash_books": 1,
            }
            assert not (root / "two.epub").exists() or (root / "two.epub").is_file()
            no_dup = summarize(
                cache,
                library_path=root,
                include_duplicates=False,
                trash_sizes={"trash": 0, "upload": 0},
                trash_books=[],
            )
            assert no_dup["summary"]["duplicates"]["total_groups"] == 0
