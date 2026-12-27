"""Import the design handoff's four-chapter reference book into the isolated browser test catalog."""

import json
import re
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from calibre.ebooks.metadata.book.base import Metadata


def import_reference(directory, library):
    design = next((Path(__file__).parents[1] / "design" / "app").glob("20261211-audiobook-studio-demo.*.html"))
    match = re.search(r'<script id="library" type="application/json">(.*?)</script>', design.read_text(encoding="utf-8"), re.S)
    chapters = json.loads(match[1])["books"]
    path = directory / "雾港来信.epub"
    with zipfile.ZipFile(path, "w") as book:
        book.writestr("mimetype", "application/epub+zip")
        book.writestr(
            "META-INF/container.xml",
            '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0"><rootfiles><rootfile full-path="book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        manifest, spine = [], []
        for i, (name, rows) in enumerate(chapters, 1):
            manifest.append(f'<item id="c{i}" href="{i}.xhtml" media-type="application/xhtml+xml"/>')
            spine.append(f'<itemref idref="c{i}"/>')
            text = "".join("<p>" + escape(row[1]) + "</p>" for row in rows)
            book.writestr(
                f"{i}.xhtml",
                f'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>{name}</title></head><body><h1>{name}</h1>{text}</body></html>',
            )
        book.writestr(
            "book.opf",
            '<package xmlns="http://www.idpf.org/2007/opf" unique-identifier="id" version="3.0"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="id">studio-reference</dc:identifier><dc:title>雾港来信</dc:title><dc:creator>陆遥</dc:creator><dc:language>zh</dc:language></metadata><manifest>'
            + "".join(manifest)
            + "</manifest><spine>"
            + "".join(spine)
            + "</spine></package>",
        )
    metadata = Metadata("雾港来信", ["陆遥"])
    metadata.comments = "一封没有署名的来信，将林夏带回故乡的港口。每当海雾升起，灯塔就会闪出一串熟悉的信号。她和守塔人约定，在下一次涨潮前找出寄信的人。"
    metadata.tags = ["中文小说"]
    return library.import_book(metadata, [str(path)]), path
