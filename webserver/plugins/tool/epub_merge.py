"""Merge EPUB packages while keeping each volume's resource paths intact."""

import hashlib
import posixpath
import re
import shutil
import uuid
import zipfile
import zlib
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from urllib.parse import quote, unquote, urlsplit
from xml.etree import ElementTree as ET


OPF = "http://www.idpf.org/2007/opf"
DC = "http://purl.org/dc/elements/1.1/"
OCF = "urn:oasis:names:tc:opendocument:xmlns:container"
XHTML = "http://www.w3.org/1999/xhtml"
EPUB = "http://www.idpf.org/2007/ops"
NCX = "http://www.daisy.org/z3986/2005/ncx/"
ENC = "http://www.w3.org/2001/04/xmlenc#"
NS = {"opf": OPF, "dc": DC, "ocf": OCF, "x": XHTML, "ncx": NCX, "enc": ENC}
CONTAINER = "META-INF/container.xml"
ENCRYPTION = "META-INF/encryption.xml"
NCX_TYPE = "application/x-dtbncx+xml"
MIMETYPE = b"application/epub+zip"
IDPF_FONT = "http://www.idpf.org/2008/embedding"
ADOBE_FONT = "http://ns.adobe.com/pdf/enc#RC"


class EpubMergeError(RuntimeError):
    pass


def _idpf_font_key(publication_identifier: str) -> bytes:
    """Derive the EPUB 3.3 font obfuscation mask from the public package identifier."""
    normalized = re.sub(r"[\t\r\n ]", "", publication_identifier)
    return hashlib.sha1(normalized.encode("utf-8"), usedforsecurity=False).digest()


@dataclass
class Chapter:
    title: str
    href: str = ""
    children: list["Chapter"] = field(default_factory=list)

    def summary(self):
        return {"title": self.title, "children": [child.summary() for child in self.children]}


@dataclass
class Resource:
    name: str
    media_type: str
    attributes: dict
    remote: bool = False


def _resolve(base, href):
    url = urlsplit(href)
    if url.scheme or url.netloc or url.path.startswith("/"):
        raise EpubMergeError("EPUB 包含无效的本地资源链接")
    path = posixpath.normpath(posixpath.join(posixpath.dirname(base), unquote(url.path))) if url.path else base
    if not path or path in (".", "..") or path.startswith("../") or "\\" in path:
        raise EpubMergeError("EPUB 包含无效的资源路径")
    return path


def _chapter_href(base, href, paths):
    if not href:
        return ""
    path = _resolve(base, href)
    if path not in paths:
        return ""
    url = urlsplit(href)
    return url._replace(path=quote(path)).geturl()


def _nav_chapters(ordered_list, base, paths):
    chapters = []
    for item in ordered_list.findall("x:li", NS):
        children = item.find("x:ol", NS)
        nested = _nav_chapters(children, base, paths) if children is not None else []
        label = next((node for node in item if node.tag in (f"{{{XHTML}}}a", f"{{{XHTML}}}span")), None)
        if label is None:
            chapters.extend(nested)
            continue
        title = " ".join("".join(label.itertext()).split())
        href = _chapter_href(base, label.get("href"), paths)
        if (href or nested) and title:
            chapters.append(Chapter(title, href, nested))
        else:
            chapters.extend(nested)
    return chapters


def _ncx_chapters(nav, base, paths):
    chapters = []
    for item in nav.findall("ncx:navPoint", NS):
        nested = _ncx_chapters(item, base, paths)
        title = item.findtext("ncx:navLabel/ncx:text", namespaces=NS) or ""
        content = item.find("ncx:content", NS)
        href = _chapter_href(base, content.get("src"), paths) if content is not None else ""
        if title.strip() and (href or nested):
            chapters.append(Chapter(title.strip(), href, nested))
        else:
            chapters.extend(nested)
    return chapters


class Volume:
    def __init__(self, archive):
        self.archive = archive
        names = [info.filename for info in archive.infolist() if not info.is_dir()]
        if len(names) != len(set(names)):
            raise EpubMergeError("EPUB 内有重复的资源路径")
        self.names = set(names)
        container = ET.fromstring(archive.read(CONTAINER))
        rootfile = container.find("ocf:rootfiles/ocf:rootfile", NS)
        if rootfile is None:
            raise EpubMergeError("EPUB 缺少包文档")
        package_path = _resolve("", rootfile.attrib["full-path"])
        package = ET.fromstring(archive.read(package_path))
        self.language = (package.findtext("opf:metadata/dc:language", namespaces=NS) or "und").strip() or "und"
        self.resources = self._resources(package, package_path)
        cover_meta = package.find("opf:metadata/opf:meta[@name='cover']", NS)
        self.cover_id = next(
            (
                key
                for key, resource in self.resources.items()
                if "cover-image" in resource.attributes.get("properties", "").split()
            ),
            cover_meta.get("content") if cover_meta is not None else None,
        )
        spine = package.find("opf:spine", NS)
        if spine is None:
            raise EpubMergeError("EPUB 缺少阅读顺序")
        self.direction = spine.get("page-progression-direction", "default")
        self.spine = [node.attrib for node in spine.findall("opf:itemref", NS)]
        if not self.spine or any(ref["idref"] not in self.resources for ref in self.spine):
            raise EpubMergeError("EPUB 阅读顺序缺少章节资源")
        self.rendition = {}
        for meta in package.findall("opf:metadata/opf:meta", NS):
            prop = meta.get("property", "")
            if not meta.get("refines") and prop in ("rendition:layout", "rendition:orientation", "rendition:spread"):
                self.rendition[prop] = (meta.text or "").strip()
        self.font_keys = self._font_keys(package)
        self.chapters = self._chapters(spine.get("toc"))

    def _resources(self, package, package_path):
        resources = {}
        paths = set()
        for item in package.findall("opf:manifest/opf:item", NS):
            href = item.attrib["href"]
            url = urlsplit(href)
            remote = url.scheme in ("http", "https")
            path = href if remote else _resolve(package_path, href)
            if not remote and (path not in self.names or path.startswith("META-INF/") or path == "mimetype"):
                raise EpubMergeError(f"EPUB 缺少资源 {path}")
            if item.attrib["id"] in resources or path in paths:
                raise EpubMergeError("EPUB 清单内有重复的资源")
            paths.add(path)
            resources[item.attrib["id"]] = Resource(path, item.attrib["media-type"], item.attrib, remote)
        return resources

    def _font_keys(self, package):
        if ENCRYPTION not in self.names:
            return {}
        root = ET.fromstring(self.archive.read(ENCRYPTION))
        identifier = next(
            (
                node.text
                for node in package.findall("opf:metadata/dc:identifier", NS)
                if node.get("id") == package.get("unique-identifier")
            ),
            "",
        )
        fonts = {}
        for data in root.findall(".//enc:EncryptedData", NS):
            method_node = data.find("enc:EncryptionMethod", NS)
            reference = data.find("enc:CipherData/enc:CipherReference", NS)
            if method_node is None or reference is None:
                raise EpubMergeError("EPUB 加密信息不完整")
            method = method_node.attrib["Algorithm"]
            uri = reference.attrib["URI"]
            name = _resolve("", uri)
            if method not in (IDPF_FONT, ADOBE_FONT):
                raise EpubMergeError("EPUB 使用了无法合并的加密方式")
            if not identifier or name not in self.names:
                raise EpubMergeError("EPUB 字体混淆信息不完整")
            if method == IDPF_FONT:
                fonts[name] = (1040, _idpf_font_key(identifier))
            else:
                fonts[name] = (1024, uuid.UUID(identifier.strip().removeprefix("urn:uuid:")).bytes)
        return fonts

    def _chapters(self, ncx_id):
        paths = {item.name for item in self.resources.values() if not item.remote and item.media_type != NCX_TYPE}
        nav = next((item for item in self.resources.values() if "nav" in item.attributes.get("properties", "").split()), None)
        if nav is not None:
            root = ET.fromstring(self.archive.read(nav.name))
            for element in root.iter(f"{{{XHTML}}}nav"):
                if "toc" in element.get(f"{{{EPUB}}}type", "").split():
                    ordered_list = element.find("x:ol", NS)
                    if ordered_list is not None:
                        chapters = _nav_chapters(ordered_list, nav.name, paths)
                        if chapters:
                            return chapters
        ncx = self.resources.get(ncx_id)
        if ncx is not None:
            root = ET.fromstring(self.archive.read(ncx.name))
            nav_map = root.find("ncx:navMap", NS)
            if nav_map is not None:
                chapters = _ncx_chapters(nav_map, ncx.name, paths)
                if chapters:
                    return chapters
        chapters = []
        for ref in self.spine:
            resource = self.resources[ref["idref"]]
            if resource.name in paths:
                root = ET.fromstring(self.archive.read(resource.name))
                title = root.findtext("x:head/x:title", namespaces=NS) or posixpath.basename(resource.name)
                chapters.append(Chapter(title.strip() or resource.name, quote(resource.name)))
        if not chapters:
            raise EpubMergeError("EPUB 缺少可阅读的章节")
        return chapters

    def copy_resource(self, resource, target, name, font_key):
        info = zipfile.ZipInfo(name)
        info.file_size = self.archive.getinfo(resource.name).file_size
        info.compress_type = zipfile.ZIP_DEFLATED
        with self.archive.open(resource.name) as source, target.open(info, "w") as dest:
            if resource.name in self.font_keys:
                length, key = self.font_keys[resource.name]
                header = bytearray(source.read(1040))
                for i in range(min(length, len(header))):
                    header[i] ^= key[i % len(key)]
                dest.write(bytes(value ^ font_key[i % len(font_key)] for i, value in enumerate(header)))
            shutil.copyfileobj(source, dest)


@contextmanager
def _open_volume(source):
    try:
        with zipfile.ZipFile(source["path"]) as archive:
            yield Volume(archive)
    except (OSError, RuntimeError, zipfile.BadZipFile, ET.ParseError, KeyError, ValueError, zlib.error) as exc:
        reason = f"：{exc}" if isinstance(exc, EpubMergeError) else ""
        raise EpubMergeError(f"无法读取书籍 ID={source['id']} 的 EPUB{reason}") from exc


def preview(sources):
    books = []
    for source in sources:
        with _open_volume(source) as volume:
            books.append(
                {
                    "id": source["id"],
                    "title": source["title"],
                    "authors": source["authors"],
                    "chapters": [chapter.summary() for chapter in volume.chapters],
                }
            )
    return books


def _add_chapters(parent, chapters, prefix=""):
    ordered_list = ET.SubElement(parent, "ol")
    for chapter in chapters:
        item = ET.SubElement(ordered_list, "li")
        label = ET.SubElement(item, "a", href=prefix + chapter.href) if chapter.href else ET.SubElement(item, "span")
        label.text = chapter.title
        if chapter.children:
            _add_chapters(item, chapter.children, prefix)


def _add_volume(archive, volume, manifest, spine, index, encryption, font_key):
    prefix = f"volume-{index}/"
    ids = {key: f"v{index}-{key}" for key, resource in volume.resources.items() if resource.media_type != NCX_TYPE}
    for key, resource in volume.resources.items():
        if key not in ids:
            continue
        if not resource.remote:
            name = "EPUB/" + prefix + resource.name
            volume.copy_resource(resource, archive, name, font_key)
            if resource.name in volume.font_keys:
                data = ET.SubElement(encryption, f"{{{ENC}}}EncryptedData")
                ET.SubElement(data, f"{{{ENC}}}EncryptionMethod", Algorithm=IDPF_FONT)
                cipher = ET.SubElement(data, f"{{{ENC}}}CipherData")
                ET.SubElement(cipher, f"{{{ENC}}}CipherReference", URI=quote(name))
        attributes = {
            "id": ids[key],
            "href": resource.name if resource.remote else prefix + quote(resource.name),
            "media-type": resource.media_type,
        }
        for prop in ("fallback", "media-overlay"):
            if resource.attributes.get(prop) in ids:
                attributes[prop] = ids[resource.attributes[prop]]
        properties = set(resource.attributes.get("properties", "").split()) - {"nav", "cover-image"}
        if index == 1 and key == volume.cover_id:
            properties.add("cover-image")
        if properties:
            attributes["properties"] = " ".join(sorted(properties))
        ET.SubElement(manifest, "item", attributes)
    for ref in volume.spine:
        attributes = {"idref": ids[ref["idref"]]}
        if "linear" in ref:
            attributes["linear"] = ref["linear"]
        properties = ref.get("properties", "").split()
        for prop, value in volume.rendition.items():
            if value and not any(token.startswith(prop + "-") for token in properties):
                properties.append(f"{prop}-{value}")
        if properties:
            attributes["properties"] = " ".join(properties)
        ET.SubElement(spine, "itemref", attributes)


def merge(sources, out_path, title):
    package = ET.Element("package", xmlns=OPF, version="3.0", attrib={"unique-identifier": "book-id", "xmlns:dc": DC})
    metadata = ET.SubElement(package, "metadata")
    publication_urn = uuid.uuid4().urn
    ET.SubElement(metadata, "dc:identifier", id="book-id").text = publication_urn
    font_key = _idpf_font_key(publication_urn)
    encryption = ET.Element("encryption", xmlns=OCF)
    ET.SubElement(metadata, "dc:title").text = title
    ET.SubElement(metadata, "meta", property="dcterms:modified").text = datetime.now(timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    for author in sources[0]["authors"]:
        ET.SubElement(metadata, "dc:creator").text = author
    manifest = ET.SubElement(package, "manifest")
    ET.SubElement(
        manifest, "item", id="nav", href="nav.xhtml", properties="nav", attrib={"media-type": "application/xhtml+xml"}
    )
    spine = ET.SubElement(package, "spine")

    toc = ET.Element("html", xmlns=XHTML, attrib={"xmlns:epub": EPUB})
    ET.SubElement(ET.SubElement(toc, "head"), "title").text = title
    nav = ET.SubElement(ET.SubElement(toc, "body"), "nav", {"epub:type": "toc"})
    ET.SubElement(nav, "h1").text = title
    groups = ET.SubElement(nav, "ol")
    languages, directions = {}, set()
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("mimetype", MIMETYPE, compress_type=zipfile.ZIP_STORED)
        for index, source in enumerate(sources, 1):
            with _open_volume(source) as volume:
                _add_volume(archive, volume, manifest, spine, index, encryption, font_key)
                languages[volume.language] = None
                directions.add(volume.direction)
                group = ET.SubElement(groups, "li")
                ET.SubElement(group, "span").text = source["title"]
                _add_chapters(group, volume.chapters, f"volume-{index}/")
        if directions in ({"rtl"}, {"ltr"}):
            spine.set("page-progression-direction", directions.pop())
        for language in languages:
            ET.SubElement(metadata, "dc:language").text = language
        toc.set("xml:lang", next(iter(languages)))
        container = ET.Element("container", xmlns=OCF, version="1.0")
        ET.SubElement(
            ET.SubElement(container, "rootfiles"),
            "rootfile",
            {
                "full-path": "EPUB/package.opf",
                "media-type": "application/oebps-package+xml",
            },
        )
        for name, document in ((CONTAINER, container), ("EPUB/package.opf", package), ("EPUB/nav.xhtml", toc)):
            archive.writestr(name, ET.tostring(document, encoding="utf-8", xml_declaration=True))
        if len(encryption):
            archive.writestr(ENCRYPTION, ET.tostring(encryption, encoding="utf-8", xml_declaration=True))
