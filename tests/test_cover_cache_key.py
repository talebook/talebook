import datetime
import urllib.parse
from unittest import TestCase

from webserver.utils import SimpleBookFormatter


def make_book(timestamp=None, **kwargs):
    return dict(
        {
            "id": 1,
            "title": "Sample",
            "rating": 0,
            "authors": ["Test"],
            "tags": [],
            "timestamp": timestamp or datetime.datetime(2026, 1, 1, 0, 0, 0),
        },
        **kwargs,
    )


class FakeDb:
    """只实现 cover_last_modified 的书库替身"""

    def __init__(self, updated=None, error=None):
        self.updated = updated
        self.error = error
        self.calls = []

    def cover_last_modified(self, book_id, index_is_id=False):
        self.calls.append((book_id, index_is_id))
        if self.error is not None:
            raise self.error
        return self.updated


def cover_version(url):
    return urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["t"][0]


class TestCoverCacheKey(TestCase):
    def test_cover_version_uses_cover_file_mtime(self):
        """封面地址的 t 取封面文件的修改时间，而不是书籍时间戳"""
        mtime = datetime.datetime(2026, 12, 20, 8, 0, 0, 123456)
        db = FakeDb(mtime)
        book = make_book(timestamp=datetime.datetime(2020, 5, 1, 12, 0, 0))

        d = SimpleBookFormatter(book, "", "", db).format()

        self.assertEqual(db.calls, [(1, True)])
        expected = str(int(mtime.timestamp() * 1000000))
        self.assertEqual(cover_version(d["img"]), expected)
        self.assertEqual(cover_version(d["thumb"]), expected)

    def test_overwriting_cover_file_changes_url_without_touching_book_timestamp(self):
        """直接覆盖书库里的 cover.jpg 只改文件 mtime，书籍 timestamp 不变，封面地址也要变"""
        timestamp = datetime.datetime(2026, 1, 1, 0, 0, 0)
        before = SimpleBookFormatter(make_book(timestamp), "", "", FakeDb(datetime.datetime(2026, 12, 20, 8, 0, 0))).format()
        after = SimpleBookFormatter(make_book(timestamp), "", "", FakeDb(datetime.datetime(2026, 12, 20, 8, 0, 1))).format()

        self.assertEqual(before["timestamp"], after["timestamp"])
        self.assertNotEqual(cover_version(before["img"]), cover_version(after["img"]))
        self.assertNotEqual(cover_version(before["thumb"]), cover_version(after["thumb"]))
        self.assertEqual(before["img"].split("?")[0], after["img"].split("?")[0])

    def test_cover_version_keeps_sub_second_precision(self):
        """同一秒内连续写封面也要得到不同的版本键"""
        first = SimpleBookFormatter(make_book(), "", "", FakeDb(datetime.datetime(2026, 12, 20, 8, 0, 0, 1000))).format()
        second = SimpleBookFormatter(make_book(), "", "", FakeDb(datetime.datetime(2026, 12, 20, 8, 0, 0, 2000))).format()

        self.assertNotEqual(cover_version(first["img"]), cover_version(second["img"]))

    def test_cover_version_falls_back_to_book_timestamp_without_db(self):
        timestamp = datetime.datetime(2026, 1, 1, 0, 0, 0)
        d = SimpleBookFormatter(make_book(timestamp), "", "").format()
        self.assertEqual(cover_version(d["img"]), str(int(timestamp.timestamp())))

    def test_cover_version_falls_back_to_book_timestamp_when_db_lookup_fails(self):
        timestamp = datetime.datetime(2026, 1, 1, 0, 0, 0)
        db = FakeDb(error=RuntimeError("cover lookup failed"))
        with self.assertLogs(level="WARNING"):
            d = SimpleBookFormatter(make_book(timestamp), "", "", db).format()
        self.assertEqual(cover_version(d["img"]), str(int(timestamp.timestamp())))

    def test_cover_version_falls_back_to_book_timestamp_when_cover_mtime_missing(self):
        timestamp = datetime.datetime(2026, 1, 1, 0, 0, 0)
        d = SimpleBookFormatter(make_book(timestamp), "", "", FakeDb(None)).format()
        self.assertEqual(cover_version(d["img"]), str(int(timestamp.timestamp())))
