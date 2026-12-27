import io
import zipfile

import pytest
from PIL import Image

from webserver.services.comic_archive import ComicArchiveError, ComicArchiveService
from webserver.services.epub_to_cbz import write_epub_as_cbz
from webserver.services.media_analysis import analyze_media_file


def _png(size, color):
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, format="PNG")
    return out.getvalue()


def write_comic_epub(path, *, page_content=None, svg_text="", second_image=None):
    first = _png((97, 141), "red")
    second = _png((62, 112), "green") if second_image is None else second_image
    third = _png((148, 109), "blue")
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr(
            "META-INF/container.xml",
            '<container><rootfiles><rootfile full-path="OPS/book.opf"/></rootfiles></container>',
        )
        archive.writestr(
            "OPS/book.opf",
            """<package><manifest>
                <item id="a" href="images/a" media-type="image/png"/>
                <item id="b" href="images/b%23.png" media-type="image/png"/>
                <item id="z" href="images/z.png" media-type="image/png"/>
                <item id="page" href="pages/z.xhtml" media-type="application/xhtml+xml"/>
                <item id="wrapper" href="pages/b.svg" media-type="image/svg+xml"/>
                <item id="aside" href="aside.xhtml" media-type="application/xhtml+xml"/>
            </manifest><spine page-progression-direction="rtl">
                <itemref idref="page"/><itemref idref="aside" linear="no"/>
                <itemref idref="wrapper"/><itemref idref="a"/><itemref idref="z"/>
            </spine></package>""",
        )
        archive.writestr("OPS/images/a", third)
        archive.writestr("OPS/images/b#.png", second)
        archive.writestr("OPS/images/z.png", first)
        archive.writestr(
            "OPS/pages/z.xhtml",
            page_content or '<html><body><img src="../images/z.png"/></body></html>',
        )
        archive.writestr(
            "OPS/pages/b.svg",
            '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">'
            "<title>Second illustrated page</title><desc>Opening panel of the second page</desc>"
            "<style>image { image-rendering: auto; }</style>"
            f'<image xlink:href="../images/b%23.png"/>{svg_text}</svg>',
        )
        archive.writestr("OPS/aside.xhtml", "<html><body>Supplemental navigation and notes</body></html>")
    return first, second, third, first


def test_numbered_cbz_preserves_spine_order_and_repeated_images(tmp_path):
    source = tmp_path / "comic.epub"
    target = tmp_path / "comic.cbz"
    expected = write_comic_epub(source)
    original = source.read_bytes()
    assert analyze_media_file(source, "epub").media_type == "comic"

    progress = []
    write_epub_as_cbz(source, target, lambda done, total: progress.append((done, total)))

    assert progress == [(1, 4), (2, 4), (3, 4), (4, 4)]
    assert source.read_bytes() == original
    reader = ComicArchiveService()
    manifest = reader.get_manifest(target, "cbz")
    assert [page.entry_name for page in manifest.pages] == ["0001.png", "0002.png", "0003.png", "0004.png"]
    assert [page.width for page in manifest.pages] == [97, 62, 148, 97]
    assert tuple(reader.read_page(target, "cbz", page.index, manifest.revision).data for page in manifest.pages) == expected


def test_rejects_text_in_primary_reading_order(tmp_path):
    source = tmp_path / "novel.epub"
    target = tmp_path / "novel.cbz"
    write_comic_epub(source, page_content="<html><body>This is a chapter of prose.</body></html>")

    with pytest.raises(ComicArchiveError) as error:
        write_epub_as_cbz(source, target)

    assert error.value.code == "epub.not_image_spine"
    assert not target.exists()


def test_rejects_rendered_svg_text(tmp_path):
    source = tmp_path / "text-overlay.epub"
    target = tmp_path / "text-overlay.cbz"
    write_comic_epub(source, svg_text="<text>Visible commentary on the illustration</text>")

    with pytest.raises(ComicArchiveError) as error:
        write_epub_as_cbz(source, target)

    assert error.value.code == "epub.not_image_spine"
    assert not target.exists()


def test_rejects_damaged_page_with_page_number(tmp_path):
    source = tmp_path / "comic.epub"
    target = tmp_path / "comic.cbz"
    write_comic_epub(source, second_image=b"broken image")

    with pytest.raises(ComicArchiveError) as error:
        write_epub_as_cbz(source, target)

    assert error.value.code == "comic.page_type"
    assert "第 2 页" in error.value.message
