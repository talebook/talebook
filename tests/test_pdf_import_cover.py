import io
from types import SimpleNamespace
from unittest import mock

from PIL import Image

from webserver.services.import_metadata import import_book_file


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
