#!/usr/bin/env python3
# -*- coding: UTF-8 -*-

import hashlib
import html
import io
import json
import os
import re
import threading
import time
import zipfile
from unittest import mock

import pytest

from tests.test_main import BID_EPUB, BID_MOBI, TestWithUserLogin, get_db
from tests.test_main import setUpModule as init_main
from webserver import models
from webserver.migrate_db import compare_and_migrate
from webserver.services import epub_annotation_merge as merge_service
from webserver.services.epub_annotation_merge import (
    MergeError,
    UnlocatedThresholdError,
    create_merge_run,
    execute_merge_job,
    merge_epub,
)


def setUpModule():
    init_main()


def _sha256(path):
    with open(path, "rb") as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def _make_epub(
    path,
    chapters=None,
    extra_entries=None,
    fixed_layout=False,
    with_container=True,
    with_opf=True,
    with_spine=True,
):
    chapters = chapters or {
        "OEBPS/Text/ch1.xhtml": (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>第一章</title></head>'
            "<body><h1>第一章</h1><p>第一段文字，包含引文。</p><p>第二段文字，供批注定位。</p></body></html>"
        ),
        "OEBPS/Text/ch2.xhtml": (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>第二章</title></head>'
            "<body><h1>第二章</h1><p>第二章正文内容。</p></body></html>"
        ),
    }
    manifest = []
    spine = []
    for index, name in enumerate(chapters, start=1):
        item_id = "chap%d" % index
        href = name.replace("OEBPS/", "")
        manifest.append('<item id="%s" href="%s" media-type="application/xhtml+xml"/>' % (item_id, href))
        spine.append('<itemref idref="%s"/>' % item_id)
    extra_entries = extra_entries or {}
    for name, data in extra_entries.items():
        if name.endswith((".jpg", ".jpeg", ".png")):
            manifest.append('<item id="img-%s" href="%s" media-type="image/jpeg"/>' % (os.path.basename(name), name))
    meta = '<meta property="rendition:layout">pre-paginated</meta>' if fixed_layout else ""
    opf = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>测试图书</dc:title>'
        "<dc:creator>测试作者</dc:creator></metadata>"
        "<manifest>%s</manifest>%s%s</package>"
        % (
            "".join(manifest),
            "<spine>%s</spine>" % "".join(spine) if with_spine else "",
            meta,
        )
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        if with_container:
            archive.writestr(
                "META-INF/container.xml",
                '<?xml version="1.0"?><container version="1.0" '
                'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                "</rootfiles></container>",
            )
        if with_opf:
            archive.writestr("OEBPS/content.opf", opf)
        for name, body in chapters.items():
            archive.writestr(name, body)
        archive.writestr("OEBPS/Styles/book.css", "body { font-family: serif; }")
        for name, data in extra_entries.items():
            archive.writestr(name, data)
    return path


def _records():
    return [
        {
            "id": 1,
            "client_id": "c-highlight",
            "reader_id": 2,
            "annotation_type": "highlight",
            "chapter": "第一章",
            "quote_text": "第一段文字",
            "content": "",
            "color": "yellow",
            "author_name": "读者甲",
            "created_at": "2026-12-26T10:00:00",
        },
        {
            "id": 2,
            "client_id": "c-note",
            "reader_id": 3,
            "annotation_type": "note",
            "chapter": "第一章",
            "quote_text": "第二段文字",
            "content": "<script>alert('x')</script> 我的想法 & 补充",
            "color": "blue",
            "author_name": "读者乙",
            "created_at": "2026-12-26T11:00:00",
        },
        {
            "id": 3,
            "client_id": "c-chapter",
            "reader_id": 2,
            "annotation_type": "chapter_comment",
            "chapter": "第二章",
            "quote_text": "",
            "content": "章评内容",
            "color": "",
            "author_name": "读者甲",
            "created_at": "2026-12-26T12:00:00",
        },
        {
            "id": 4,
            "client_id": "c-book",
            "reader_id": 3,
            "annotation_type": "book_comment",
            "chapter": "",
            "quote_text": "",
            "content": "全书评论",
            "color": "",
            "author_name": "读者乙",
            "created_at": "2026-12-26T13:00:00",
        },
        {
            "id": 5,
            "client_id": "c-missing",
            "reader_id": 3,
            "annotation_type": "highlight",
            "chapter": "",
            "quote_text": "完全找不到的句子",
            "content": "",
            "color": "",
            "author_name": "读者乙",
            "created_at": "2026-12-26T14:00:00",
        },
    ]


def _zip_text(path):
    with zipfile.ZipFile(path) as archive:
        return {
            name: archive.read(name).decode("utf-8", errors="replace")
            for name in archive.namelist()
            if name.endswith((".xhtml", ".html", ".opf", ".json"))
        }


def _all_xhtml(path):
    return "\n".join(text for name, text in _zip_text(path).items() if name.endswith((".xhtml", ".html")))


def test_merge_highlights_notes_and_preserves_original_resources(tmp_path):
    source = _make_epub(
        str(tmp_path / "source.epub"),
        extra_entries={"OEBPS/Images/cover.jpg": b"FAKE-JPEG-DATA-123456"},
    )
    source_hash = _sha256(source)
    out = str(tmp_path / "derived.epub")
    result = merge_epub(
        source,
        out,
        annotations=_records(),
        annotations_mode="overwrite",
        write_profiles=True,
        book_id=1,
    )
    assert _sha256(source) == source_hash
    assert result["stats"]["annotations"] == 5
    assert result["stats"]["highlights"] == 2
    assert result["stats"]["unlocated"] == 1
    assert result["report"]["unlocatedCount"] == 1
    assert result["report"]["unlocated"][0]["quoteText"] == "完全找不到的句子"
    assert result["report"]["requiresConfirmation"] is False

    with zipfile.ZipFile(source) as src, zipfile.ZipFile(out) as dst:
        src_entries = {name: src.read(name) for name in src.namelist()}
        dst_entries = {name: dst.read(name) for name in dst.namelist()}
    assert dst_entries["OEBPS/Images/cover.jpg"] == src_entries["OEBPS/Images/cover.jpg"]
    assert dst_entries["OEBPS/Styles/book.css"] == src_entries["OEBPS/Styles/book.css"]
    assert dst_entries["mimetype"] == b"application/epub+zip"
    assert dst_entries["OEBPS/Text/ch2.xhtml"] != src_entries["OEBPS/Text/ch2.xhtml"]

    ch1 = _zip_text(out)["OEBPS/Text/ch1.xhtml"]
    assert "tb-annotation-highlight" in ch1
    assert "tb-annotation-ref" in ch1
    assert "tb-annotation-note" in ch1
    assert "读者乙" in ch1
    assert "2026-12-26" in ch1
    assert "&lt;script&gt;alert" in ch1
    assert "<script>alert" not in ch1
    assert "章评内容" in _zip_text(out)["OEBPS/Text/ch2.xhtml"]

    page_path = "OEBPS/talebook-annotations.xhtml"
    assert page_path in dst_entries
    page = dst_entries[page_path].decode("utf-8")
    assert "全书评论" in page
    assert "tb-annotation-notes" in page
    assert "tb-annotation-highlight" in page  # 生成的样式表包含可识别样式类
    from xml.etree import ElementTree

    ElementTree.fromstring(page)
    opf = dst_entries["OEBPS/content.opf"].decode("utf-8")
    assert '<itemref idref="%s"/>' % merge_service.GENERATED_PAGE_ID in opf
    assert 'id="talebook-annotations-page"' in opf
    assert "talebook-annotations.xhtml" in opf
    assert merge_service.read_embedded_sidecar(out)["annotations"][0]["key"] == "id:1"


def test_overwrite_append_idempotent_cleanup_and_profile_toggle(tmp_path):
    source = _make_epub(str(tmp_path / "source.epub"))
    records = _records()[:3]
    out1 = str(tmp_path / "out1.epub")
    out2 = str(tmp_path / "out2.epub")
    result1 = merge_epub(source, out1, annotations=records, annotations_mode="overwrite", book_id=1)
    result2 = merge_epub(source, out2, annotations=records, annotations_mode="overwrite", book_id=1)
    assert result1["sha256"] == result2["sha256"]
    assert _sha256(out1) == _sha256(out2)

    # 追加相同批注：全部跳过，逐字节复制源文件。
    out_append = str(tmp_path / "append.epub")
    append_result = merge_epub(out1, out_append, annotations=records, annotations_mode="append", book_id=1)
    assert append_result["unchanged"] is True
    assert append_result["stats"]["skipped"] == len(records)
    assert append_result["sha256"] == result1["sha256"]
    assert _all_xhtml(out_append).count("tb-annotation-highlight") == _all_xhtml(out1).count("tb-annotation-highlight")

    # 追加一条新批注：保留旧批注并新增，不再重复旧高亮。
    new_record = {
        "id": 9,
        "client_id": "c-new",
        "reader_id": 3,
        "annotation_type": "highlight",
        "chapter": "第二章",
        "quote_text": "第二章正文内容",
        "content": "",
        "color": "green",
        "author_name": "读者丙",
        "created_at": "2026-12-26T15:00:00",
    }
    out_append2 = str(tmp_path / "append2.epub")
    append2 = merge_epub(out1, out_append2, annotations=[new_record], annotations_mode="append", book_id=1)
    assert append2["stats"]["skipped"] == 0
    text2 = _all_xhtml(out_append2)
    assert "我的想法" in text2
    assert "tb-annotation-color-green" in text2
    assert text2.count('data-tb-annotation-key="id:1"') == 1

    # 覆盖模式只保留新集合，旧标记与旧附页内容必须被清理。
    keep_record = dict(new_record)
    out_overwrite = str(tmp_path / "overwrite.epub")
    overwrite = merge_epub(out_append2, out_overwrite, annotations=[keep_record], annotations_mode="overwrite", book_id=1)
    assert overwrite["stats"]["stripped"] > 0
    overwritten_text = _all_xhtml(out_overwrite)
    assert "我的想法" not in overwritten_text
    assert "章评内容" not in overwritten_text
    assert overwritten_text.count('data-tb-annotation-key="') == 1
    assert "tb-annotation-color-green" in overwritten_text
    sidecar = merge_service.read_embedded_sidecar(out_overwrite)
    assert [item["key"] for item in sidecar["annotations"]] == ["id:9"]

    # 不写入读者标识时，正文与脚注都不应出现作者名。
    out_anon = str(tmp_path / "anon.epub")
    merge_epub(
        out_overwrite, out_anon, annotations=[keep_record], annotations_mode="overwrite", write_profiles=False, book_id=1
    )
    assert "读者丙" not in _all_xhtml(out_anon)


def test_bottles_are_escaped_and_distinct_from_annotations(tmp_path):
    source = _make_epub(str(tmp_path / "source.epub"))
    out = str(tmp_path / "bottles.epub")
    bottle = {
        "id": 7,
        "nickname": "<i>管理员</i>",
        "message": "\"><script>alert('x')</script><b>留言</b> & 祝阅读愉快",
        "address": "来自 <书友>",
        "created_at": "2026-12-26T09:00:00",
    }
    result = merge_epub(
        source,
        out,
        annotations=[],
        bottles=[bottle],
        bottles_mode="overwrite",
        write_profiles=True,
        book_id=1,
    )
    assert result["stats"]["bottles"] == 1
    assert result["stats"]["bookPage"] is True
    page = _zip_text(out)["OEBPS/talebook-annotations.xhtml"]
    assert "tb-bottle-note" in page
    assert "tb-bottle-message" in page
    assert "&lt;script&gt;" in page
    assert "&lt;b&gt;留言&lt;/b&gt;" in page
    assert "&lt;i&gt;管理员&lt;/i&gt;" in page
    assert "&lt;书友&gt;" in page
    assert "<script>" not in page
    assert "<b>留言</b>" not in page
    from xml.etree import ElementTree

    ElementTree.fromstring(page)
    with zipfile.ZipFile(source) as archive:
        assert "OEBPS/talebook-annotations.xhtml" not in archive.namelist()


def test_unlocated_threshold_requires_confirmation(tmp_path):
    source = _make_epub(str(tmp_path / "source.epub"))
    out = str(tmp_path / "out.epub")
    records = [_records()[4]]
    records.append(dict(_records()[0], client_id="c-missing-2", quote_text="另一句找不到的话"))
    with mock.patch.object(merge_service, "unlocated_threshold", return_value=1):
        with pytest.raises(UnlocatedThresholdError) as ctx:
            merge_epub(source, out, annotations=records, annotations_mode="overwrite", book_id=1)
        payload = ctx.value.to_dict()
        assert payload["err"] == "annotation.merge.unlocated_threshold"
        assert payload["report"]["unlocatedCount"] == 2
        assert payload["requiresConfirmation"] is True
        assert not os.path.exists(out)

        result = merge_epub(
            source,
            out,
            annotations=records,
            annotations_mode="overwrite",
            book_id=1,
            confirm_unlocated=True,
        )
        assert result["report"]["unlocatedCount"] == 2
        assert result["report"]["requiresConfirmation"] is False
        assert os.path.exists(out)


def test_unsupported_layout_bad_file_and_write_failure_leave_original_intact(tmp_path):
    bad = tmp_path / "bad.epub"
    bad.write_bytes(b"not a zip")
    with pytest.raises(MergeError) as ctx:
        merge_epub(str(bad), str(tmp_path / "x.epub"), annotations=_records()[:1])
    assert ctx.value.code == "annotation.merge.unsupported"
    assert bad.read_bytes() == b"not a zip"

    fixed = _make_epub(str(tmp_path / "fixed.epub"), fixed_layout=True)
    with pytest.raises(MergeError) as ctx:
        merge_epub(fixed, str(tmp_path / "x.epub"), annotations=_records()[:1])
    assert ctx.value.code == "annotation.merge.unsupported"
    assert "固定版式" in ctx.value.message

    no_container = _make_epub(str(tmp_path / "nocontainer.epub"), with_container=False)
    with pytest.raises(MergeError) as ctx:
        merge_epub(no_container, str(tmp_path / "x.epub"), annotations=_records()[:1])
    assert ctx.value.code == "annotation.merge.unsupported"

    no_opf = _make_epub(str(tmp_path / "noopf.epub"), with_opf=False)
    with pytest.raises(MergeError) as ctx:
        merge_epub(no_opf, str(tmp_path / "x.epub"), annotations=_records()[:1])
    assert ctx.value.code == "annotation.merge.unsupported"

    no_spine = _make_epub(str(tmp_path / "nospine.epub"), with_spine=False)
    with pytest.raises(MergeError) as ctx:
        merge_epub(no_spine, str(tmp_path / "x.epub"), annotations=_records()[:1])
    assert ctx.value.code == "annotation.merge.unsupported"

    drm = _make_epub(str(tmp_path / "drm.epub"), extra_entries={"META-INF/rights.xml": b"<rights/>"})
    with pytest.raises(MergeError) as ctx:
        merge_epub(drm, str(tmp_path / "x.epub"), annotations=_records()[:1])
    assert ctx.value.code == "annotation.merge.unsupported"
    assert "DRM" in ctx.value.message

    encrypted = _make_epub(
        str(tmp_path / "encrypted.epub"),
        extra_entries={"META-INF/encryption.xml": b"<encryption><EncryptedData/></encryption>"},
    )
    with pytest.raises(MergeError) as ctx:
        merge_epub(encrypted, str(tmp_path / "x.epub"), annotations=_records()[:1])
    assert ctx.value.code == "annotation.merge.unsupported"
    assert "加密" in ctx.value.message

    source = _make_epub(str(tmp_path / "source.epub"))
    original_hash = _sha256(source)
    out = str(tmp_path / "out.epub")
    with mock.patch.object(merge_service, "write_epub_zip", side_effect=PermissionError("denied")):
        with pytest.raises(MergeError) as ctx:
            merge_epub(source, out, annotations=_records()[:1], book_id=1)
    assert ctx.value.code == "annotation.merge.write_failed"
    assert _sha256(source) == original_hash
    assert not os.path.exists(out)


def test_new_merge_tables_are_created_by_migration():
    from sqlalchemy import create_engine, inspect

    engine = create_engine("sqlite://")
    models.Reader.__table__.create(engine)
    assert compare_and_migrate(engine)
    names = set(inspect(engine).get_table_names())
    assert {"book_bottles", "annotation_merge_runs", "annotation_merge_events"} <= names


# ---------------------------------------------------------------------------
# HTTP / 数据库集成测试
# ---------------------------------------------------------------------------


def _real_quote(db, book_id=BID_EPUB):
    path = db.format_abspath(book_id, "EPUB", index_is_id=True)
    with zipfile.ZipFile(path) as archive:
        for name in archive.namelist():
            if not name.lower().endswith((".xhtml", ".html")):
                continue
            text = archive.read(name).decode("utf-8", errors="replace")
            for match in re.finditer(r">([^<>]{10,})<", text):
                decoded = html.unescape(match.group(1))
                found = re.search(r"[\u4e00-\u9fff]{6,}", decoded)
                if found:
                    return found.group(0)[:6]
    raise AssertionError("测试用 EPUB 中未找到可定位的中文片段")


def _book_epub_bytes(db, book_id):
    path = db.format_abspath(book_id, "EPUB", index_is_id=True)
    with open(path, "rb") as handle:
        return handle.read()


def _extract_epub_text(db, book_id):
    data = _book_epub_bytes(db, book_id)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {
            name: archive.read(name).decode("utf-8", errors="replace")
            for name in archive.namelist()
            if name.endswith((".xhtml", ".html", ".opf", ".json"))
        }


class TestAnnotationMergeHttp(TestWithUserLogin):
    def setUp(self):
        super().setUp()
        self.user.return_value = 1
        self.db = self.get_app().settings["legacy"]
        self._created_books = []
        self._clear()

    def tearDown(self):
        session = get_db()
        output_ids = {
            int(row[0])
            for row in session.query(models.AnnotationMergeRun.output_book_id)
            .filter(models.AnnotationMergeRun.output_book_id.isnot(None))
            .all()
        }
        for book_id in set(self._created_books) | output_ids:
            try:
                if self.db.new_api.has_id(book_id):
                    self.db.delete_book(book_id, permanent=True)
            except Exception:
                pass
            session.query(models.Item).filter(models.Item.book_id == book_id).delete()
        session.commit()
        self._clear()
        super().tearDown()

    def _clear(self):
        session = get_db()
        run_ids = [
            row[0]
            for row in session.query(models.AnnotationMergeRun.id).filter(models.AnnotationMergeRun.book_id == BID_EPUB).all()
        ]
        if run_ids:
            session.query(models.AnnotationMergeEvent).filter(models.AnnotationMergeEvent.run_id.in_(run_ids)).delete(
                synchronize_session=False
            )
            session.query(models.AnnotationMergeRun).filter(models.AnnotationMergeRun.id.in_(run_ids)).delete(
                synchronize_session=False
            )
        session.query(models.BookBottle).filter(models.BookBottle.book_id == BID_EPUB).delete()
        annotation_ids = [
            row[0] for row in session.query(models.Annotation.id).filter(models.Annotation.book_id == BID_EPUB).all()
        ]
        if annotation_ids:
            session.query(models.AnnotationVote).filter(models.AnnotationVote.annotation_id.in_(annotation_ids)).delete(
                synchronize_session=False
            )
            session.query(models.AnnotationSource).filter(models.AnnotationSource.annotation_id.in_(annotation_ids)).delete(
                synchronize_session=False
            )
            session.query(models.Annotation).filter(models.Annotation.id.in_(annotation_ids)).delete(synchronize_session=False)
        session.commit()

    def _seed_annotations(self, quote):
        session = get_db()
        session.add_all(
            [
                models.Annotation(
                    reader_id=2,
                    book_id=BID_EPUB,
                    client_id="seed-public-highlight",
                    annotation_type="highlight",
                    is_private=False,
                    chapter="",
                    quote_text=quote,
                    content="",
                    color="yellow",
                    author_name="读者乙",
                ),
                models.Annotation(
                    reader_id=2,
                    book_id=BID_EPUB,
                    client_id="seed-private-note",
                    annotation_type="note",
                    is_private=True,
                    chapter="",
                    quote_text=quote,
                    content="私密内容不要出现",
                    color="red",
                    author_name="读者乙",
                ),
                models.Annotation(
                    reader_id=3,
                    book_id=BID_EPUB,
                    client_id="seed-public-note",
                    annotation_type="note",
                    is_private=False,
                    chapter="",
                    quote_text=quote,
                    content="公开想法",
                    color="blue",
                    author_name="读者丙",
                ),
                models.Annotation(
                    reader_id=1,
                    book_id=BID_EPUB,
                    client_id="seed-self-private",
                    annotation_type="highlight",
                    is_private=True,
                    chapter="",
                    quote_text=quote,
                    content="",
                    color="green",
                    author_name="管理员",
                ),
            ]
        )
        session.commit()

    def test_admin_endpoints_require_admin_login(self):
        try:
            self.user.return_value = 0
            anonymous = self.json("/api/admin/book/%d/annotation-merge/sources" % BID_EPUB)
            assert anonymous["err"] == "user.need_login"
            self.user.return_value = 2
            reader = self.json("/api/admin/book/%d/annotation-merge/sources" % BID_EPUB)
            assert reader["err"] == "permission.not_admin"
            bottle = self.json(
                "/api/admin/book/%d/bottles" % BID_EPUB,
                method="POST",
                body=json.dumps({"message": "越权留言"}),
            )
            assert bottle["err"] == "permission.not_admin"
        finally:
            self.user.return_value = 1

    def test_sources_preview_filters_private_and_bottle_crud_and_limits(self):
        quote = _real_quote(self.db)
        self._seed_annotations(quote)
        created = self.json(
            "/api/admin/book/%d/bottles" % BID_EPUB,
            method="POST",
            body=json.dumps({"message": "第一条留言 <script>x</script>", "nickname": "管理员", "address": "书友"}),
        )
        assert created["err"] == "ok"
        bottle_id = created["bottle"]["id"]
        too_long = self.json(
            "/api/admin/book/%d/bottles" % BID_EPUB,
            method="POST",
            body=json.dumps({"message": "超" * 501}),
        )
        assert too_long["err"] == "bottle.too_long"
        empty = self.json(
            "/api/admin/book/%d/bottles" % BID_EPUB,
            method="POST",
            body=json.dumps({"message": "   "}),
        )
        assert empty["err"] == "bottle.invalid"
        updated = self.json(
            "/api/admin/book/%d/bottles/%d" % (BID_EPUB, bottle_id),
            method="PUT",
            body=json.dumps({"message": "更新后的留言"}),
        )
        assert updated["err"] == "ok"
        assert updated["bottle"]["message"] == "更新后的留言"
        listed = self.json("/api/admin/book/%d/bottles" % BID_EPUB)
        assert listed["err"] == "ok"
        assert listed["maxLength"] == 500
        assert [item["id"] for item in listed["bottles"]] == [bottle_id]

        preview = self.json("/api/admin/book/%d/annotation-merge/sources" % BID_EPUB)
        assert preview["err"] == "ok"
        assert preview["counts"]["all"] == 2
        assert preview["counts"]["self"] == 1
        assert preview["book"]["has_epub"] is True
        assert len(preview["bottles"]) == 1
        preview_text = json.dumps(preview, ensure_ascii=False)
        assert "私密内容不要出现" not in preview_text
        readers = {item["reader_id"]: item for item in preview["readers"]}
        assert readers[2]["public_count"] == 1
        assert "self_private_count" not in readers[2]
        assert readers[1]["self_private_count"] == 1

        deleted = self.json(
            "/api/admin/book/%d/bottles/%d" % (BID_EPUB, bottle_id),
            method="DELETE",
        )
        assert deleted["err"] == "ok"
        assert self.json("/api/admin/book/%d/bottles" % BID_EPUB)["bottles"] == []

    def test_merge_scope_all_writes_escaped_bottle_then_rolls_back(self):
        quote = _real_quote(self.db)
        self._seed_annotations(quote)
        original_bytes = _book_epub_bytes(self.db, BID_EPUB)
        original_hash = hashlib.sha256(original_bytes).hexdigest()
        bottle = self.json(
            "/api/admin/book/%d/bottles" % BID_EPUB,
            method="POST",
            body=json.dumps(
                {
                    "message": "\"><script>alert('x')</script> 管理员留言",
                    "nickname": "<b>管理员</b>",
                    "address": "<地址>",
                }
            ),
        )["bottle"]

        result = self.json(
            "/api/admin/book/%d/annotation-merge/runs" % BID_EPUB,
            method="POST",
            body=json.dumps(
                {
                    "scope": "all",
                    "mode": "overwrite",
                    "writeProfiles": True,
                    "bottleIds": [bottle["id"]],
                    "bottleMode": "overwrite",
                }
            ),
        )
        assert result["err"] == "ok", result
        run = result["run"]
        assert run["status"] == "succeeded"
        assert run["output_book_id"] and run["output_book_id"] != BID_EPUB
        self._created_books.append(run["output_book_id"])
        assert hashlib.sha256(_book_epub_bytes(self.db, BID_EPUB)).hexdigest() == original_hash

        entries = _extract_epub_text(self.db, run["output_book_id"])
        all_xhtml = "\n".join(text for name, text in entries.items() if name.endswith((".xhtml", ".html")))
        page_keys = [name for name in entries if name.endswith("talebook-annotations.xhtml")]
        assert page_keys, sorted(entries.keys())
        page = entries[page_keys[0]]
        assert "公开想法" in all_xhtml
        assert "读者丙" in all_xhtml
        assert "私密内容不要出现" not in all_xhtml
        assert "&lt;script&gt;alert" in page
        assert "&lt;b&gt;管理员&lt;/b&gt;" in page
        assert "<script>alert" not in page
        assert "管理员留言" in page
        assert run["stats"]["annotations"] == 2
        assert run["stats"]["bottles"] == 1
        assert run["report"]["unlocatedCount"] == 0

        detail = self.json("/api/admin/annotation-merge/runs/%d" % run["id"])
        assert detail["err"] == "ok"
        events = [event["event"] for event in detail["events"]]
        assert "created" in events and "started" in events and "succeeded" in events
        runs = self.json("/api/admin/book/%d/annotation-merge/runs" % BID_EPUB)
        assert any(item["id"] == run["id"] for item in runs["runs"])

        rollback = self.json(
            "/api/admin/annotation-merge/runs/%d/rollback" % run["id"],
            method="POST",
            body="{}",
        )
        assert rollback["err"] == "ok", rollback
        assert rollback["run"]["status"] == "rolled_back"
        assert rollback["run"]["rolled_back_at"]
        assert not self.db.new_api.has_id(run["output_book_id"])
        assert hashlib.sha256(_book_epub_bytes(self.db, BID_EPUB)).hexdigest() == original_hash
        detail = self.json("/api/admin/annotation-merge/runs/%d" % run["id"])
        assert "rolled_back" in [event["event"] for event in detail["events"]]

    def test_self_includes_public_and_empty_selection_stays_empty(self):
        self._seed_annotations(_real_quote(self.db))
        preview = merge_service.list_merge_sources(get_db(), BID_EPUB, 2)
        assert preview["counts"]["self"] == 2
        assert merge_service.resolve_annotations_for_merge(get_db(), BID_EPUB, "all", [], 1, []) == []
        records = [
            {"id": idx, "clientId": "same", "readerId": reader_id}
            for idx, reader_id in ((1, 1), (2, 2), (1, 1))
        ]
        assert len(merge_service._canonical_records(records)) == 2

    def test_append_on_derived_book_skips_written_annotations(self):
        quote = _real_quote(self.db)
        self._seed_annotations(quote)
        first = self.json(
            "/api/admin/book/%d/annotation-merge/runs" % BID_EPUB,
            method="POST",
            body=json.dumps({"scope": "all", "mode": "overwrite", "writeProfiles": True}),
        )
        assert first["err"] == "ok", first
        derived_id = first["run"]["output_book_id"]
        self._created_books.append(derived_id)
        created = self.json(
            "/api/admin/book/%d/bottles" % derived_id, method="POST", body=json.dumps({"message": "原书留言"})
        )
        original = self.json("/api/admin/book/%d/bottles" % BID_EPUB)
        assert created["bottle"]["id"] in [row["id"] for row in original["bottles"]]
        first_source_sha = hashlib.sha256(_book_epub_bytes(self.db, derived_id)).hexdigest()

        second = self.json(
            "/api/admin/book/%d/annotation-merge/runs" % derived_id,
            method="POST",
            body=json.dumps({"scope": "all", "mode": "append", "writeProfiles": True, "bottleIds": []}),
        )
        assert second["err"] == "ok", second
        run2 = second["run"]
        self._created_books.append(run2["output_book_id"])
        assert run2["status"] == "succeeded"
        assert run2["stats"]["skipped"] == 2
        assert run2["stats"]["annotations"] == 2
        second_sha = hashlib.sha256(_book_epub_bytes(self.db, run2["output_book_id"])).hexdigest()
        assert second_sha == first_source_sha
        entries = _extract_epub_text(self.db, run2["output_book_id"])
        all_xhtml = "\n".join(text for name, text in entries.items() if name.endswith((".xhtml", ".html")))
        session = get_db()
        seed_id = (
            session.query(models.Annotation.id)
            .filter(models.Annotation.book_id == BID_EPUB, models.Annotation.client_id == "seed-public-highlight")
            .scalar()
        )
        assert all_xhtml.count('data-tb-annotation-key="id:%d"' % seed_id) == 1

    def test_scope_users_validation_and_failure_keeps_original(self):
        quote = _real_quote(self.db)
        self._seed_annotations(quote)
        original_bytes = _book_epub_bytes(self.db, BID_EPUB)
        invalid = self.json(
            "/api/admin/book/%d/annotation-merge/runs" % BID_EPUB,
            method="POST",
            body=json.dumps({"scope": "users", "readerIds": [99999], "mode": "overwrite"}),
        )
        assert invalid["err"] == "annotation.merge.reader_invalid"
        no_epub = self.json(
            "/api/admin/book/%d/annotation-merge/runs" % BID_MOBI,
            method="POST",
            body=json.dumps({"scope": "all", "mode": "overwrite"}),
        )
        assert no_epub["err"] == "annotation.merge.epub_missing"

        # 删除全部批注后，生成失败但原书完全不变，且不产生新书。
        session = get_db()
        session.query(models.Annotation).filter(models.Annotation.book_id == BID_EPUB).delete()
        session.commit()
        empty = self.json(
            "/api/admin/book/%d/annotation-merge/runs" % BID_EPUB,
            method="POST",
            body=json.dumps({"scope": "all", "mode": "overwrite"}),
        )
        assert empty["err"] == "annotation.merge.no_annotations"
        assert _book_epub_bytes(self.db, BID_EPUB) == original_bytes
        assert empty["run"]["status"] == "failed"

    def test_unlocated_threshold_confirmation_and_source_replacement_fail(self):
        quote = _real_quote(self.db)
        self._seed_annotations(quote)
        session = get_db()
        session.add(
            models.Annotation(
                reader_id=2,
                book_id=BID_EPUB,
                client_id="seed-unlocated",
                annotation_type="note",
                is_private=False,
                chapter="",
                quote_text="书中完全不存在的句子 xyz",
                content="无法定位的想法",
                color="yellow",
                author_name="读者乙",
            )
        )
        session.commit()
        original_hash = hashlib.sha256(_book_epub_bytes(self.db, BID_EPUB)).hexdigest()

        with mock.patch.object(merge_service, "unlocated_threshold", return_value=0):
            pending = self.json(
                "/api/admin/book/%d/annotation-merge/runs" % BID_EPUB,
                method="POST",
                body=json.dumps({"scope": "all", "mode": "overwrite"}),
            )
            assert pending["err"] == "annotation.merge.unlocated_threshold", pending
            assert pending["requiresConfirmation"] is True
            assert pending["run"]["status"] == "needs_confirmation"
            assert pending["run"]["output_book_id"] is None
            assert pending["run"]["report"]["unlocatedCount"] >= 1

            confirmed = self.json(
                "/api/admin/book/%d/annotation-merge/runs" % BID_EPUB,
                method="POST",
                body=json.dumps({"scope": "all", "mode": "overwrite", "confirmUnlocated": True}),
            )
        assert confirmed["err"] == "ok", confirmed
        run = confirmed["run"]
        assert run["status"] == "succeeded"
        self._created_books.append(run["output_book_id"])
        assert run["report"]["unlocatedCount"] >= 1
        assert hashlib.sha256(_book_epub_bytes(self.db, BID_EPUB)).hexdigest() == original_hash

        # 任务创建后源文件哈希变化：执行阶段必须拒绝写入且原书不变。
        queued = create_merge_run(
            session,
            BID_EPUB,
            1,
            {"scope": "all", "mode": "overwrite"},
            db=self.db,
        )
        queued.source_sha256 = "0" * 64
        session.commit()
        assert execute_merge_job(queued.id, db=self.db, session=session) is None
        session.expire_all()
        failed = session.get(models.AnnotationMergeRun, queued.id)
        assert failed.status == "failed"
        assert failed.error_code == "annotation.merge.source_changed"
        assert failed.output_book_id is None
        assert hashlib.sha256(_book_epub_bytes(self.db, BID_EPUB)).hexdigest() == original_hash

    def test_preview_counts_and_by_type_match_scope_self(self):
        quote = _real_quote(self.db)
        session = get_db()
        session.query(models.Annotation).filter(models.Annotation.book_id == BID_EPUB).delete(synchronize_session=False)
        session.add(
            models.Annotation(
                reader_id=1,
                book_id=BID_EPUB,
                client_id="self-public-only",
                annotation_type="highlight",
                is_private=False,
                chapter="",
                quote_text=quote,
                content="",
                color="yellow",
                author_name="管理员",
            )
        )
        session.commit()
        preview = merge_service.list_merge_sources(get_db(), BID_EPUB, 1)
        self_count = len(merge_service.resolve_annotations_for_merge(get_db(), BID_EPUB, "self", [], 1))
        assert preview["counts"]["self"] == 1 == self_count
        assert preview["counts"]["by_type"].get("highlight") == 1

        session = get_db()
        session.add_all(
            [
                models.Annotation(
                    reader_id=1,
                    book_id=BID_EPUB,
                    client_id="self-private-note",
                    annotation_type="note",
                    is_private=True,
                    chapter="",
                    quote_text=quote,
                    content="私密想法",
                    color="red",
                    author_name="管理员",
                ),
                models.Annotation(
                    reader_id=2,
                    book_id=BID_EPUB,
                    client_id="other-public-note",
                    annotation_type="note",
                    is_private=False,
                    chapter="",
                    quote_text=quote,
                    content="公开想法",
                    color="blue",
                    author_name="读者乙",
                ),
            ]
        )
        session.commit()
        preview = merge_service.list_merge_sources(get_db(), BID_EPUB, 1)
        resolved = merge_service.resolve_annotations_for_merge(get_db(), BID_EPUB, "self", [], 1)
        assert preview["counts"]["self"] == len(resolved) == 2
        assert {item["type"] for item in resolved} == {"highlight", "note"}
        assert preview["counts"]["all"] == 2
        assert preview["counts"]["by_type"]["highlight"] == 1
        assert preview["counts"]["by_type"]["note"] == 2

    def test_private_annotation_forces_private_derived_book(self):
        quote = _real_quote(self.db)
        session = get_db()
        session.query(models.Annotation).filter(models.Annotation.book_id == BID_EPUB).delete(synchronize_session=False)
        session.add(
            models.Annotation(
                reader_id=1,
                book_id=BID_EPUB,
                client_id="admin-private",
                annotation_type="note",
                is_private=True,
                chapter="",
                quote_text=quote,
                content="私密批注内容",
                color="red",
                author_name="管理员",
            )
        )
        session.commit()
        result = self.json(
            "/api/admin/book/%d/annotation-merge/runs" % BID_EPUB,
            method="POST",
            body=json.dumps({"scope": "self", "mode": "overwrite", "writeProfiles": True}),
        )
        assert result["err"] == "ok", result
        run = result["run"]
        self._created_books.append(run["output_book_id"])
        item = get_db().query(models.Item).filter(models.Item.book_id == run["output_book_id"]).first()
        assert item is not None
        assert item.scope == "private"
        assert item.collector_id == 1

        # 纯公开批注才按公开书入库。
        session = get_db()
        session.query(models.Annotation).filter(models.Annotation.book_id == BID_EPUB).delete(synchronize_session=False)
        session.add(
            models.Annotation(
                reader_id=1,
                book_id=BID_EPUB,
                client_id="admin-public",
                annotation_type="highlight",
                is_private=False,
                chapter="",
                quote_text=quote,
                content="",
                color="yellow",
                author_name="管理员",
            )
        )
        session.commit()
        public_result = self.json(
            "/api/admin/book/%d/annotation-merge/runs" % BID_EPUB,
            method="POST",
            body=json.dumps({"scope": "self", "mode": "overwrite", "writeProfiles": True}),
        )
        assert public_result["err"] == "ok", public_result
        self._created_books.append(public_result["run"]["output_book_id"])
        public_item = get_db().query(models.Item).filter(models.Item.book_id == public_result["run"]["output_book_id"]).first()
        assert public_item is None or public_item.scope != "private"

    def test_omitted_bottle_ids_do_not_bypass_no_annotations_and_keep_ignores_new(self):
        created = self.json(
            "/api/admin/book/%d/bottles" % BID_EPUB,
            method="POST",
            body=json.dumps({"message": "未选择不应写入的留言"}),
        )
        bottle_id = created["bottle"]["id"]
        session = get_db()
        session.query(models.Annotation).filter(models.Annotation.book_id == BID_EPUB).delete(synchronize_session=False)
        session.commit()
        omitted = self.json(
            "/api/admin/book/%d/annotation-merge/runs" % BID_EPUB,
            method="POST",
            body=json.dumps({"scope": "all", "mode": "overwrite"}),
        )
        assert omitted["err"] == "annotation.merge.no_annotations", omitted
        empty = self.json(
            "/api/admin/book/%d/annotation-merge/runs" % BID_EPUB,
            method="POST",
            body=json.dumps({"scope": "all", "mode": "overwrite", "bottleIds": []}),
        )
        assert empty["err"] == "annotation.merge.no_annotations", empty

        self._seed_annotations(_real_quote(self.db))
        keep = self.json(
            "/api/admin/book/%d/annotation-merge/runs" % BID_EPUB,
            method="POST",
            body=json.dumps(
                {
                    "scope": "all",
                    "mode": "overwrite",
                    "bottleIds": [bottle_id],
                    "bottleMode": "keep",
                }
            ),
        )
        assert keep["err"] == "ok", keep
        self._created_books.append(keep["run"]["output_book_id"])
        assert keep["run"]["stats"]["bottles"] == 0
        entries = _extract_epub_text(self.db, keep["run"]["output_book_id"])
        all_text = "\n".join(entries.values())
        assert "未选择不应写入的留言" not in all_text

    def test_import_cleanup_when_final_commit_fails(self):
        self._seed_annotations(_real_quote(self.db))
        session = get_db()
        run = create_merge_run(session, BID_EPUB, 1, {"scope": "all", "mode": "overwrite"}, db=self.db)
        imported_ids = []
        from webserver.services import booktools

        real_import = booktools.import_as_new_book

        def record_import(*args, **kwargs):
            new_id = real_import(*args, **kwargs)
            imported_ids.append(int(new_id))
            return new_id

        original_commit = session.commit
        raised = {"done": False}

        def flaky_commit():
            if not raised["done"]:
                for obj in list(session.identity_map.values()) + list(session.new):
                    if isinstance(obj, models.AnnotationMergeRun) and obj.status == "succeeded":
                        raised["done"] = True
                        raise RuntimeError("commit failed after import")
            return original_commit()

        with mock.patch.object(booktools, "import_as_new_book", side_effect=record_import):
            with mock.patch.object(session, "commit", side_effect=flaky_commit):
                assert execute_merge_job(run.id, db=self.db, session=session) is None
        assert raised["done"] is True
        assert imported_ids
        session.expire_all()
        failed = session.get(models.AnnotationMergeRun, run.id)
        assert failed.status == "failed"
        assert failed.output_book_id is None
        assert not self.db.new_api.has_id(imported_ids[0])
        assert session.query(models.Item).filter(models.Item.book_id == imported_ids[0]).first() is None

    def test_reconcile_interrupted_merge_runs_on_startup(self):
        session = get_db()
        runs = []
        for status in ("queued", "running"):
            run = models.AnnotationMergeRun(
                book_id=BID_EPUB,
                requested_by=1,
                status=status,
                scope="self",
                mode="overwrite",
                write_profiles=True,
                bottle_mode="keep",
                params={},
                stats={},
                report={},
                progress_stage=status,
                progress_percent=0,
            )
            session.add(run)
            runs.append(run)
        session.commit()
        count = merge_service.reconcile_interrupted_merge_runs(session)
        assert count >= 2
        session.expire_all()
        for run in runs:
            current = session.get(models.AnnotationMergeRun, run.id)
            assert current.status == "failed"
            assert current.error_code == "annotation.merge.interrupted"
            events = merge_service.list_merge_events(session, current.id)
            assert any(event["event"] == "failed" for event in events)


def test_modified_chapter_xhtml_is_well_formed_with_epub2_source(tmp_path):
    from xml.etree import ElementTree

    source = _make_epub(
        str(tmp_path / "epub2.epub"),
        chapters={
            "OEBPS/Text/ch1.xhtml": (
                '<?xml version="1.0" encoding="utf-8"?>'
                '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>旧章节</title></head>'
                "<body><p>引文定位段落内容</p></body></html>"
            ),
            "OEBPS/Text/ch2.xhtml": (
                '<?xml version="1.0" encoding="utf-8"?>'
                '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>另一章</title></head>'
                "<body><p>未被批注的章节</p></body></html>"
            ),
        },
    )
    out = str(tmp_path / "out.epub")
    record = {
        "id": 1,
        "client_id": "c-epub2",
        "reader_id": 2,
        "annotation_type": "note",
        "chapter": "旧章节",
        "quote_text": "引文定位段落内容",
        "content": "想法内容",
        "color": "yellow",
        "author_name": "读者甲",
        "created_at": "2026-12-26T10:00:00",
    }
    merge_epub(source, out, annotations=[record], annotations_mode="overwrite", book_id=1)
    with zipfile.ZipFile(out) as archive:
        for name in archive.namelist():
            if not name.endswith((".xhtml", ".html")):
                continue
            text = archive.read(name).decode("utf-8")
            ElementTree.fromstring(text)
            if name == "OEBPS/Text/ch1.xhtml":
                assert 'xmlns:epub="http://www.idpf.org/2007/ops"' in text
                assert 'epub:type="noteref"' in text


def test_anonymous_merge_strips_identity_from_xhtml_and_sidecar(tmp_path):
    source = _make_epub(str(tmp_path / "source.epub"))
    out = str(tmp_path / "anon.epub")
    record = {
        "id": 42,
        "client_id": "secret-client",
        "reader_id": 7,
        "annotation_type": "note",
        "chapter": "第一章",
        "quote_text": "第一段文字",
        "content": "匿名想法",
        "color": "blue",
        "author_name": "保密读者甲",
        "created_at": "2026-12-26T11:00:00",
    }
    bottle = {
        "id": 7,
        "message": "匿名短留言",
        "nickname": "管理员甲",
        "address": "秘密漂流站",
        "created_at": "2026-12-26T09:00:00",
    }
    merge_epub(
        source,
        out,
        annotations=[record],
        annotations_mode="overwrite",
        bottles=[bottle],
        bottles_mode="overwrite",
        write_profiles=False,
        book_id=1,
    )
    xhtml = _all_xhtml(out)
    assert "保密读者甲" not in xhtml
    assert "2026-12-26" not in xhtml
    assert "管理员甲" not in xhtml
    assert "秘密漂流站" not in xhtml
    assert 'data-tb-annotation-key="id:42"' in xhtml
    assert "reader:" not in xhtml
    with zipfile.ZipFile(out) as archive:
        raw = archive.read(merge_service.SIDECAR_PATH).decode("utf-8")
    for forbidden in ('"author"', '"readerId"', '"createdAt"', '"cfi"', '"clientId"'):
        assert forbidden not in raw
    assert "保密读者甲" not in raw
    assert "2026-12-26" not in raw
    assert "读者 7" not in raw
    sidecar = merge_service.read_embedded_sidecar(out)
    assert set(sidecar["annotations"][0].keys()) == {
        "key",
        "id",
        "type",
        "chapter",
        "quoteText",
        "content",
        "color",
    }
    assert set(sidecar["bottles"][0].keys()) == {"id", "message"}


def test_cross_reader_same_client_id_keeps_both_and_legacy_key_compat(tmp_path):
    source = _make_epub(str(tmp_path / "source.epub"))
    out = str(tmp_path / "out.epub")
    records = [
        {
            "id": 10,
            "client_id": "shared-client",
            "reader_id": 2,
            "annotation_type": "note",
            "chapter": "第一章",
            "quote_text": "第一段文字",
            "content": "读者二的想法",
            "color": "yellow",
            "author_name": "读者二",
            "created_at": "2026-12-26T10:00:00",
        },
        {
            "id": 11,
            "client_id": "shared-client",
            "reader_id": 3,
            "annotation_type": "note",
            "chapter": "第一章",
            "quote_text": "第二段文字",
            "content": "读者三的想法",
            "color": "green",
            "author_name": "读者三",
            "created_at": "2026-12-26T11:00:00",
        },
    ]
    result = merge_epub(source, out, annotations=records, annotations_mode="overwrite", book_id=1)
    assert result["stats"]["annotations"] == 2
    sidecar = merge_service.read_embedded_sidecar(out)
    assert {item["key"] for item in sidecar["annotations"]} == {"id:10", "id:11"}
    xhtml = _all_xhtml(out)
    assert "id:10" in xhtml and "id:11" in xhtml
    canonical = merge_service._canonical_records(
        [
            {"key": "client:legacy", "id": 55, "clientId": "legacy", "type": "highlight"},
            {"key": "client:legacy-only", "id": 0, "clientId": "legacy-only"},
        ]
    )
    assert [item["key"] for item in canonical] == ["id:55", "client:legacy-only"]


def test_bottle_modes_keep_append_overwrite(tmp_path):
    source = _make_epub(str(tmp_path / "source.epub"))
    bottle_a = {"id": 1, "message": "留言甲", "nickname": "甲", "address": "站甲", "created_at": "2026-12-26T09:00:00"}
    bottle_b = {"id": 2, "message": "留言乙", "nickname": "乙", "address": "站乙", "created_at": "2026-12-26T10:00:00"}
    out1 = str(tmp_path / "b1.epub")
    merge_epub(source, out1, annotations=[], bottles=[bottle_a], bottles_mode="overwrite", book_id=1)
    out2 = str(tmp_path / "b2.epub")
    kept = merge_epub(out1, out2, annotations=[], bottles=[bottle_b], bottles_mode="keep", book_id=1)
    assert kept["stats"]["bottles"] == 1
    text2 = _all_xhtml(out2)
    assert "留言甲" in text2 and "留言乙" not in text2
    out3 = str(tmp_path / "b3.epub")
    appended = merge_epub(out2, out3, annotations=[], bottles=[bottle_a, bottle_b], bottles_mode="append", book_id=1)
    assert appended["stats"]["bottles"] == 2
    text3 = _all_xhtml(out3)
    assert "留言甲" in text3 and "留言乙" in text3
    changed_a = dict(bottle_a, message="留言甲被改写")
    out4 = str(tmp_path / "b4.epub")
    merge_epub(out3, out4, annotations=[], bottles=[changed_a], bottles_mode="append", book_id=1)
    text4 = _all_xhtml(out4)
    assert "留言甲" in text4 and "留言甲被改写" not in text4
    out5 = str(tmp_path / "b5.epub")
    overwritten = merge_epub(out4, out5, annotations=[], bottles=[bottle_b], bottles_mode="overwrite", book_id=1)
    assert overwritten["stats"]["bottles"] == 1
    text5 = _all_xhtml(out5)
    assert "留言乙" in text5 and "留言甲" not in text5


def test_zip_entries_fixed_timestamp_and_rebuild_deterministic(tmp_path):
    source = _make_epub(str(tmp_path / "source.epub"))
    records = _records()[:3]
    out1 = str(tmp_path / "out1.epub")
    out2 = str(tmp_path / "out2.epub")
    merge_epub(source, out1, annotations=records, annotations_mode="overwrite", book_id=1)
    with zipfile.ZipFile(out1) as archive:
        assert all(info.date_time == (1980, 1, 1, 0, 0, 0) for info in archive.infolist())
    time.sleep(2.1)
    merge_epub(source, out2, annotations=records, annotations_mode="overwrite", book_id=1)
    assert _sha256(out1) == _sha256(out2)


def test_config_bool_parsing_and_settings_defaults():
    from webserver import settings as default_settings

    assert default_settings.settings["ANNOTATION_MERGE_ENABLED"] is True
    assert default_settings.settings["ANNOTATION_MERGE_UNLOCATED_THRESHOLD"] == 10
    assert default_settings.settings["ANNOTATION_MERGE_MAX_ANNOTATIONS"] == 2000
    assert default_settings.settings["BOTTLE_MESSAGE_MAX_LENGTH"] == 500
    assert default_settings.settings["BOTTLE_MAX_PER_WRITE"] == 100
    for raw, expected in (("false", False), ("0", False), ("off", False), ("true", True), ("yes", True)):
        with mock.patch.object(
            merge_service.loader,
            "get_settings",
            return_value={"ANNOTATION_MERGE_ENABLED": raw},
        ):
            assert merge_service.is_epub_merge_enabled() is expected
    with mock.patch.object(merge_service.loader, "get_settings", return_value={}):
        assert merge_service.is_epub_merge_enabled() is True


def test_async_merge_job_registers_with_async_service_for_drain():
    from webserver.services.async_service import AsyncService

    service = AsyncService()
    started = threading.Event()
    release = threading.Event()

    def slow_job(run_id, db=None, session=None):
        started.set()
        release.wait(5)
        return None

    try:
        with mock.patch.object(merge_service, "execute_merge_job", side_effect=slow_job):
            with mock.patch.object(AsyncService, "async_mode", return_value=True):
                merge_service.enqueue_annotation_merge_run(987654)
                assert started.wait(3)
                assert service.upgrade_busy() is True
        release.set()
        deadline = time.time() + 5
        while service.upgrade_busy() and time.time() < deadline:
            time.sleep(0.02)
        assert service.upgrade_busy() is False
    finally:
        release.set()
