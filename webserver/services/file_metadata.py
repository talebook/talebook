"""Write and verify embedded metadata before replacing a library format file."""

import logging
import os
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from webserver.i18n import _


class FileMetadataError(Exception):
    """A metadata failure with a message safe to show in the interface."""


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
    expected_title = metadata.title
    expected_authors = tuple(metadata.authors or ())
    with TemporaryDirectory(prefix=".talebook-meta-", dir=path.parent) as directory:
        staged = Path(directory) / f"book.{fmt}"
        shutil.copy2(path, staged)
        with staged.open("rb+") as stream:
            set_metadata(stream, metadata, stream_type=fmt, report_error=report_error)

        # Read embedded metadata directly. Calibre's generic importer may fall
        # back to the filename or an OPF sidecar, which can hide a failed write.
        with staged.open("rb") as stream:
            actual = get_file_type_metadata(stream, fmt)
        if actual.title != expected_title or tuple(actual.authors or ()) != expected_authors:
            raise FileMetadataError(_("回读校验失败：文件中的书名或作者不一致"))

        current = path.stat()
        if not os.path.samestat(original, current) or original.st_mtime_ns != current.st_mtime_ns:
            raise FileMetadataError(_("文件已被其他操作修改，请重试"))
        os.replace(staged, path)
