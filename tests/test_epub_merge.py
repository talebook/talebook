import hashlib
import posixpath
import struct
import zipfile
import zlib
from urllib.parse import unquote
from xml.etree import ElementTree as ET

import pytest

from webserver.plugins.tool import epub_merge


def _png(color):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(b"\0" + color)) + chunk(b"IEND", b"")


def make_volume(path, title, color, *, epub2=False, missing_image=False, font=False):
    image = _png(color)
    container = (
        '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0"><rootfiles>'
        '<rootfile full-path="OPS/content.opf" media-type="application/oebps-package+xml"/>'
        "</rootfiles></container>"
    )
    nav_item = (
        '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
        if epub2
        else '<item id="nav" href="toc.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
    )
    font_item = '<item id="font" href="Fonts/chapter.otf" media-type="font/otf"/>' if font else ""
    modified = "" if epub2 else '<meta property="dcterms:modified">2026-12-13T00:00:00Z</meta>'
    package = f'''<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/"
        version="{"2.0" if epub2 else "3.0"}" unique-identifier="id">
        <metadata><dc:identifier id="id">urn:uuid:c0761572-89b9-4358-a981-5c506dd3e915</dc:identifier>
        <dc:title>{title}</dc:title><dc:language>en</dc:language><dc:creator>Author</dc:creator>
        {modified}</metadata>
        <manifest>
          <item id="chapter" href="Text/chapter.xhtml" media-type="application/xhtml+xml"/>
          <item id="cover" href="Images/picture%20one.png" media-type="image/png"/>
          <item id="css" href="Styles/book.css" media-type="text/css"/>
          {nav_item}{font_item}
        </manifest>
        <spine {'toc="ncx"' if epub2 else ""}><itemref idref="chapter"/></spine></package>'''
    chapter = f'''<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en">
        <head><title>{title}</title><link href="../Styles/book.css" rel="stylesheet"/></head>
        <body><h1 id="start">{title}</h1><img src="../Images/picture%20one.png" alt="{title}"/></body></html>'''
    with zipfile.ZipFile(path, "w") as book:
        book.writestr("mimetype", epub_merge.MIMETYPE)
        book.writestr(epub_merge.CONTAINER, container)
        book.writestr("OPS/content.opf", package)
        book.writestr("OPS/Text/chapter.xhtml", chapter)
        book.writestr("OPS/Styles/book.css", 'body { background-image: url("../Images/picture%20one.png"); }')
        if not missing_image:
            book.writestr("OPS/Images/picture one.png", image)
        if epub2:
            book.writestr(
                "OPS/toc.ncx",
                f"""<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
                    <head><meta name="dtb:uid" content="urn:uuid:c0761572-89b9-4358-a981-5c506dd3e915"/>
                    <meta name="dtb:depth" content="1"/><meta name="dtb:totalPageCount" content="0"/>
                    <meta name="dtb:maxPageNumber" content="0"/></head><docTitle><text>{title}</text></docTitle>
                    <navMap><navPoint id="p1" playOrder="1"><navLabel><text>{title} chapter</text></navLabel>
                    <content src="Text/chapter.xhtml#start"/></navPoint></navMap></ncx>""",
            )
        else:
            book.writestr(
                "OPS/toc.xhtml",
                f"""<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
                    <head><title>{title}</title></head><body><nav epub:type="toc"><ol>
                    <li><span>Part</span><ol><li><a href="Text/chapter.xhtml#start">{title} chapter</a></li></ol></li>
                    </ol></nav></body></html>""",
            )
        if font:
            book.writestr(
                epub_merge.ENCRYPTION,
                f'''<encryption xmlns="{epub_merge.OCF}" xmlns:enc="{epub_merge.ENC}">
                    <enc:EncryptedData><enc:EncryptionMethod Algorithm="http://www.idpf.org/2008/embedding"/>
                    <enc:CipherData><enc:CipherReference URI="OPS/Fonts/chapter.otf"/></enc:CipherData>
                    </enc:EncryptedData></encryption>''',
            )
            key = hashlib.sha1(b"urn:uuid:c0761572-89b9-4358-a981-5c506dd3e915", usedforsecurity=False).digest()
            book.writestr("OPS/Fonts/chapter.otf", bytes(value ^ key[i % len(key)] for i, value in enumerate(b"font data")))
    return image


def test_merge_uses_preview_order_and_preserves_distinct_images(tmp_path):
    first, second, output = (tmp_path / name for name in ("first.epub", "second.epub", "merged.epub"))
    red = make_volume(first, "First", b"\xff\0\0", epub2=True)
    blue = make_volume(second, "Second", b"\0\0\xff", font=True)
    originals = [path.read_bytes() for path in (first, second)]
    sources = [
        {"id": 2, "title": "Second", "authors": ["B"], "path": second},
        {"id": 1, "title": "First", "authors": ["A"], "path": first},
    ]

    previews = epub_merge.preview(sources)
    assert [book["id"] for book in previews] == [2, 1]
    second_chapters, first_chapters = (book["chapters"] for book in previews)
    assert second_chapters == [{"title": "Part", "children": [{"title": "Second chapter", "children": []}]}]
    assert first_chapters == [{"title": "First chapter", "children": []}]
    epub_merge.merge(sources, output, "Combined")

    ns = epub_merge.NS
    with zipfile.ZipFile(output) as book:
        assert book.testzip() is None
        assert book.infolist()[0].filename == "mimetype"
        assert book.getinfo("mimetype").compress_type == zipfile.ZIP_STORED
        package = ET.fromstring(book.read("EPUB/package.opf"))
        assert package.findtext("opf:metadata/dc:title", namespaces=ns) == "Combined"
        manifest = {item.get("id"): item.get("href") for item in package.findall("opf:manifest/opf:item", ns)}
        spine = [manifest[item.get("idref")] for item in package.findall("opf:spine/opf:itemref", ns)]
        nav = ET.fromstring(book.read("EPUB/nav.xhtml"))
        assert [node.text for node in nav.findall(".//x:nav/x:ol/x:li/x:span", ns)] == ["Second", "First"]
        links = [node.get("href") for node in nav.findall(".//x:nav//x:a", ns)]
        assert links == [f"{href}#start" for href in spine]
        identifier = package.findtext("opf:metadata/dc:identifier", namespaces=ns)
        key = hashlib.sha1(identifier.encode("utf-8"), usedforsecurity=False).digest()
        encryption = ET.fromstring(book.read(epub_merge.ENCRYPTION))
        font_path = encryption.find(".//enc:CipherReference", ns).get("URI")
        assert font_path == "EPUB/volume-1/OPS/Fonts/chapter.otf"
        font_header = book.read(font_path)
        assert bytes(value ^ key[i % len(key)] for i, value in enumerate(font_header)) == b"font data"
        for href, expected_image in zip(spine, (blue, red), strict=True):
            path = posixpath.join("EPUB", unquote(href))
            chapter = ET.fromstring(book.read(path))
            image_href = chapter.find(".//x:img", ns).get("src")
            css_href = chapter.find(".//x:link", ns).get("href")
            image_path = posixpath.normpath(posixpath.join(posixpath.dirname(path), unquote(image_href)))
            css_path = posixpath.normpath(posixpath.join(posixpath.dirname(path), css_href))
            assert book.read(image_path) == expected_image
            assert image_href.encode() in book.read(css_path)
    assert [path.read_bytes() for path in (first, second)] == originals


@pytest.mark.parametrize("invalid", ["broken_zip", "missing_image"])
def test_preview_identifies_unreadable_source(tmp_path, invalid):
    path = tmp_path / "invalid.epub"
    if invalid == "broken_zip":
        path.write_bytes(b"not an EPUB")
    else:
        make_volume(path, "Incomplete", b"\0\0\xff", missing_image=True)
    with pytest.raises(epub_merge.EpubMergeError, match="ID=2"):
        epub_merge.preview([{"id": 2, "path": path}])
