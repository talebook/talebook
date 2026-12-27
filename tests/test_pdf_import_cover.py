import io
import os
import shutil
from contextlib import nullcontext
from types import SimpleNamespace
from unittest import mock

import pytest
from PIL import Image

from webserver.services.import_metadata import add_book_format, ensure_pdf_cover, import_book_file


def minimal_pdf():
    contents = b"1 0 0 rg\n0 0 72 108 re f\n"
    objects = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Count 1 /Kids [3 0 R] >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 72 108] /Resources << >> /Contents 4 0 R >>",
        b"<< /Length %d >>\nstream\n" % len(contents) + contents + b"endstream",
    )
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, obj in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(b"%d 0 obj\n" % index + obj + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    pdf.extend(b"".join(b"%010d 00000 n \n" % offset for offset in offsets))
    pdf.extend(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref))
    return bytes(pdf)


def assert_pdf_cover(data):
    assert data
    with Image.open(io.BytesIO(data)) as image:
        assert image.format == "JPEG"
        assert image.height > image.width
        red, green, blue = image.getpixel((image.width // 2, image.height // 2))
        assert red > 200 and green < 50 and blue < 50


def test_import_renders_pdf_without_cover(tmp_path):
    path = tmp_path / "PDF 首页.pdf"
    path.write_bytes(minimal_pdf())
    mi = SimpleNamespace(cover_data=(None, None), cover=None)
    db = mock.Mock()
    db.import_book.side_effect = lambda metadata, paths: assert_pdf_cover(metadata.cover_data[1])

    import_book_file(db, mi, path, "pdf")

    assert mi.cover_data[0] == "jpeg"
    db.import_book.assert_called_once_with(mi, [path])


@pytest.mark.skipif(os.name != "nt", reason="Windows Calibre bundles Poppler outside the application's PATH")
def test_windows_pdf_cover_uses_calibres_bundled_poppler(tmp_path, monkeypatch):
    pdf = tmp_path / "PDF 首页.pdf"
    pdf.write_bytes(minimal_pdf())
    mi = SimpleNamespace(cover_data=(None, None), cover=None)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert shutil.which("pdftoppm.exe") is None

    ensure_pdf_cover(pdf, mi)

    assert mi.cover_data[0] == "jpeg"
    assert_pdf_cover(mi.cover_data[1])


def test_import_preserves_existing_pdf_cover():
    mi = SimpleNamespace(cover_data=("jpeg", b"existing cover"), cover=None)
    db = mock.Mock()
    with mock.patch("webserver.services.import_metadata.subprocess.run") as render:
        import_book_file(db, mi, "book.pdf", "pdf")

    render.assert_not_called()
    assert mi.cover_data == ("jpeg", b"existing cover")


def test_import_continues_when_pdf_render_fails(tmp_path):
    path = tmp_path / "damaged.pdf"
    path.write_bytes(b"%PDF-1.4\n")
    mi = SimpleNamespace(cover_data=(None, None), cover=None)
    db = mock.Mock()
    assert import_book_file(db, mi, path, "pdf") is db.import_book.return_value
    db.import_book.assert_called_once_with(mi, [path])
    assert mi.cover_data == (None, None)


def test_import_persists_path_based_pdf_cover(tmp_path):
    cover = tmp_path / "metadata.png"
    Image.new("RGB", (40, 60), "blue").save(cover)
    mi = SimpleNamespace(cover_data=(None, None), cover=str(cover))
    db = mock.Mock()
    with mock.patch("webserver.services.import_metadata.subprocess.run") as render:
        import_book_file(db, mi, "book.pdf", "pdf")

    render.assert_not_called()
    assert mi.cover_data == ("png", cover.read_bytes())
    assert mi.cover is None
    db.import_book.assert_called_once_with(mi, ["book.pdf"])


@pytest.mark.parametrize("cover_file", ["missing", "invalid"])
def test_import_renders_pdf_when_cover_path_is_unusable(tmp_path, cover_file):
    pdf = tmp_path / "book.pdf"
    pdf.write_bytes(minimal_pdf())
    cover = tmp_path / "metadata.jpg"
    if cover_file == "invalid":
        cover.write_bytes(b"invalid image")
    mi = SimpleNamespace(cover_data=(None, None), cover=str(cover))
    db = mock.Mock()

    import_book_file(db, mi, pdf, "pdf")

    assert_pdf_cover(mi.cover_data[1])


@pytest.mark.parametrize("has_cover,added", [(False, True), (True, True), (False, False)])
def test_adding_pdf_format_only_sets_missing_cover(has_cover, added):
    mi = SimpleNamespace(cover_data=("jpeg", b"new cover"))
    db = mock.Mock()
    db.add_format.return_value = added
    db.new_api.field_for.return_value = has_cover
    db.new_api.write_lock = nullcontext()

    add_book_format(db, 1, mi, "book.pdf", "pdf")

    db.add_format.assert_called_once_with(1, "PDF", "book.pdf", True, replace=True)
    if added and not has_cover:
        db.set_cover.assert_called_once_with(1, b"new cover")
        db.new_api.set_field.assert_called_once_with("timestamp", {1: mock.ANY})
    else:
        db.set_cover.assert_not_called()
        db.new_api.set_field.assert_not_called()
