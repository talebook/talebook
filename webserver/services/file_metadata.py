"""Write and verify embedded metadata before replacing a library format file."""

import asyncio
import logging
import os
import shutil
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory, mkstemp

from webserver.i18n import _, get_language, set_language
from webserver.services.calibre_worker import enable_python_worker
from webserver.services.file_access import preserve_file_access


# Keep a single queue for all library writes. Each format runs in a separate
# Calibre process so a format failure cannot hide earlier successful writes.
_WRITE_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="file-metadata")
_EPUB_DC_FIELDS = {"tags": "subject", "publisher": "publisher", "comments": "description"}
_EPUB_CLEARABLE_FIELDS = (*_EPUB_DC_FIELDS, "series")
_WORKER_BOOTSTRAP = """
def run(import_paths, *args):
    import sys

    # Calibre's executable does not inherit the application's Python path.
    sys.path[:0] = [path for path in import_paths if path not in sys.path]
    from webserver.services.file_metadata import write_format_in_worker

    return write_format_in_worker(*args)
"""


async def write_book_metadata(db, book_id, formats, metadata, cover):
    return await asyncio.get_running_loop().run_in_executor(
        _WRITE_EXECUTOR, _write_book_metadata, db, book_id, formats, metadata, cover, get_language()
    )


def _write_book_metadata(db, book_id, formats, metadata, cover, language):
    from calibre.ebooks.metadata.book.json_codec import SERIALIZABLE_FIELDS
    from calibre.utils.ipc.simple_worker import fork_job

    enable_python_worker()
    set_language(language)
    cover = cover or db.cover(book_id, index_is_id=True)
    # Use Calibre's transport field list. Library-only fields such as formats
    # can contain lazy objects that reference the live Calibre database.
    fields = {}
    for field in SERIALIZABLE_FIELDS - {"user_metadata", "thumbnail"}:
        value = metadata.get(field)
        if value is not None:
            fields[field] = value
    cover_data = ("jpeg", cover) if cover else metadata.cover_data
    custom_fields = metadata.get_all_user_metadata(make_copy=True)
    import_paths = [os.path.abspath(entry) for entry in sys.path if entry]
    results = []
    for fmt, path in formats:
        try:
            outcome = fork_job(
                _WORKER_BOOTSTRAP,
                "run",
                args=(import_paths, path, fmt, fields, custom_fields, cover_data, language),
                module_is_source_code=True,
                no_output=True,
            )["result"]
        except Exception:
            logging.exception("[SAVE_META] Worker failed to write %s for book %d", fmt.upper(), book_id)
            outcome = {"err": "format.write_failed", "msg": _("无法写入文件，请查看服务器日志")}
        results.append({"format": fmt.upper(), **outcome})
    return results


def write_format_in_worker(path, fmt, fields, custom_fields, cover_data, language):
    from calibre.ebooks.metadata.book.base import Metadata

    set_language(language)
    metadata = Metadata(None)
    for field, value in fields.items():
        metadata.set(field, value)
    metadata.set_all_user_metadata(custom_fields)
    metadata.cover_data = cover_data
    try:
        write_file_metadata(path, fmt, metadata)
    except FileNotFoundError:
        return {"err": "format.not_found", "msg": _("文件不存在")}
    except PermissionError:
        return {"err": "format.permission", "msg": _("没有权限写入文件，或文件正被占用")}
    except FileMetadataError as exc:
        return {"err": "format.metadata_failed", "msg": str(exc)}
    return {"err": "ok"}


class FileMetadataError(Exception):
    """A metadata failure with a message safe to show in the interface."""


def _preserve_access(path, staged):
    try:
        preserve_file_access(path, staged)
    except OSError as exc:
        logging.warning("[SAVE_META] Could not preserve file access: %s", exc)
        raise FileMetadataError(_("无法保留原文件的访问权限或所有者")) from exc


@contextmanager
def _stage_copy(path, fmt):
    if os.name != "nt":
        with TemporaryDirectory(prefix=".talebook-meta-", dir=path.parent) as directory:
            staged = Path(directory) / f"book.{fmt}"
            shutil.copy2(path, staged)
            yield staged
        return

    # NTFS derives inherited ACEs from the parent. Stage under the same parent
    # and apply the original security descriptor before copying any book data.
    fd, name = mkstemp(prefix=".talebook-meta-", suffix=f".{fmt}", dir=path.parent)
    os.close(fd)
    staged = Path(name)
    try:
        _preserve_access(path, staged)
        with path.open("rb") as source, staged.open("wb") as target:
            shutil.copyfileobj(source, target, length=1024 * 1024)
        shutil.copystat(path, staged)
        yield staged
    finally:
        staged.unlink(missing_ok=True)


def _clear_epub_fields(stream, fields):
    from calibre.ebooks.metadata.epub import get_zip_reader
    from calibre.ebooks.metadata.opf3 import properties_for_id, read_refines, remove_element
    from calibre.ebooks.metadata.utils import parse_opf
    from calibre.ebooks.oeb.base import DC, OPF
    from calibre.utils.localunzip import LocalZipFile
    from calibre.utils.zipfile import safe_replace
    from lxml import etree

    stream.seek(0)
    reader = get_zip_reader(stream)
    root = parse_opf(BytesIO(reader.read_bytes(reader.opf_path)))
    metadata = root.find(OPF("metadata"))
    if metadata is None:
        return

    dc_tags = {DC(tag) for field, tag in _EPUB_DC_FIELDS.items() if field in fields}
    refines = read_refines(root)
    removed = [node for node in metadata if node.tag in dc_tags]
    if "series" in fields:
        for node in metadata.iterchildren(OPF("meta")):
            if node.get("name") in ("calibre:series", "calibre:series_index") or (
                node.get("property") == "belongs-to-collection"
                and properties_for_id(node.get("id"), refines).get("collection-type") == "series"
            ):
                removed.append(node)

    if removed:
        for node in removed:
            remove_element(node, refines)
        package = etree.tostring(root, encoding="utf-8", xml_declaration=True)
        if isinstance(reader.archive, LocalZipFile):
            reader.archive.safe_replace(reader.opf_path, package)
        else:
            safe_replace(stream, reader.opf_path, package)


def write_file_metadata(path, fmt, metadata):
    from calibre.customize.ui import can_set_metadata, get_file_type_metadata
    from calibre.ebooks.metadata.meta import set_metadata

    def report_error(_metadata, _fmt, details):
        logging.error("[SAVE_META] Calibre could not write %s: %s", fmt.upper(), details)
        raise FileMetadataError(_("无法在文件中写入元数据"))

    if not can_set_metadata(fmt):
        raise FileMetadataError(_("当前环境不支持写入此格式的元数据"))

    if not path:
        raise FileNotFoundError
    path = Path(path).resolve()
    original = path.stat()
    with path.open("rb+"):
        pass  # Require write access to the original file as well as its directory.
    if fmt != "epub" and not metadata.comments:
        metadata.comments = "<>"
    expected_title = metadata.title
    expected_authors = tuple(metadata.authors or ())
    cleared_fields = [field for field in _EPUB_CLEARABLE_FIELDS if fmt == "epub" and metadata.is_null(field)]
    with _stage_copy(path, fmt) as staged:
        with staged.open("rb+") as stream:
            set_metadata(stream, metadata, stream_type=fmt, report_error=report_error)
            if cleared_fields:
                _clear_epub_fields(stream, cleared_fields)

        # Read embedded metadata directly. Calibre's generic importer may fall
        # back to the filename or an OPF sidecar, which can hide a failed write.
        with staged.open("rb") as stream:
            actual = get_file_type_metadata(stream, fmt)
        if actual.title != expected_title or tuple(actual.authors or ()) != expected_authors:
            raise FileMetadataError(_("回读校验失败：文件中的书名或作者不一致"))

        uncleared = [field for field in cleared_fields if not actual.is_null(field)]
        if uncleared:
            logging.warning("[SAVE_META] EPUB fields still present after clearing: %s", ", ".join(uncleared))
            raise FileMetadataError(_("回读校验失败：文件中仍有应清空的元数据"))

        current = path.stat()
        if not os.path.samestat(original, current) or original.st_mtime_ns != current.st_mtime_ns:
            raise FileMetadataError(_("文件已被其他操作修改，请重试"))
        _preserve_access(path, staged)
        os.replace(staged, path)
