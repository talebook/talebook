"""Merge Calibre entries while keeping the selected entry as the destination."""

import logging
import os
import shutil
import tempfile
from pathlib import Path

from webserver.i18n import _


class BookMergeError(Exception):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.response = {"err": code, "msg": message, **details}


def merge_books(cache, target_id, source_ids, private=False):
    from calibre.ebooks.metadata.opf2 import metadata_to_opf
    from calibre.utils.filenames import make_long_path_useable

    backend = cache.backend
    library = Path(make_long_path_useable(backend.library_path))
    resolved_library = library.resolve()

    with cache.write_lock:
        formats_by_book = {}
        seen, duplicates = set(), set()
        for book_id in (target_id, *source_ids):
            if not cache.has_id(book_id):
                raise BookMergeError("book.not_found", _("书籍已不存在"))
            # Read the database field so a registered format with a missing file still blocks an overwrite.
            formats = set(cache.field_for("formats", book_id) or ())
            duplicates.update(seen & formats)
            seen.update(formats)
            formats_by_book[book_id] = formats
        if duplicates:
            formats = sorted(duplicates)
            raise BookMergeError("format.conflict", _("以下格式重复，未合并书籍：%s") % ", ".join(formats), formats=formats)

        directories = {}
        source_files = {}
        for book_id, formats in formats_by_book.items():
            relative_path = cache.field_for("path", book_id)
            if not relative_path:
                raise BookMergeError("file.missing", _("找不到书籍目录"))
            book_dir = library / relative_path
            resolved_dir = book_dir.resolve()
            if resolved_dir == resolved_library or not resolved_dir.is_relative_to(resolved_library):
                raise BookMergeError("book.unsupported", _("只能合并书库托管的书籍"))
            directories[book_id] = book_dir
            if book_id != target_id and (not formats or not book_dir.is_dir()):
                raise BookMergeError("file.missing", _("来源条目没有可合并的文件"))
            for fmt in formats:
                filename = cache.format_abspath(book_id, fmt)
                if not filename or not Path(filename).is_file():
                    raise BookMergeError("file.missing", _("找不到 %s 格式文件") % fmt)
                if book_id != target_id:
                    source_files[fmt] = filename

        target_dir = directories[target_id]
        target_dir_existed = target_dir.is_dir()
        # Calibre may overwrite an orphan file on disk even with replace=False.
        title = cache.field_for("title", target_id)
        authors = cache.field_for("authors", target_id)
        author = authors[0] if authors else _("Unknown")
        destination_files = {}
        for fmt in source_files:
            suffix = "." + fmt.lower()
            name = backend.construct_file_name(target_id, title, author, len(suffix))
            destination_files[fmt] = target_dir / (name + suffix)
        occupied = sorted(fmt for fmt, path in destination_files.items() if os.path.lexists(path))
        if occupied:
            raise BookMergeError("format.conflict", _("以下格式重复，未合并书籍：%s") % ", ".join(occupied), formats=occupied)

        moved = {}
        attempted = []
        private_staging = None
        try:
            if private:
                private_staging = Path(tempfile.mkdtemp(prefix=".talebook-merge-", dir=library))
                staging = private_staging
            else:
                backend.ensure_trash_dir()
                staging = Path(make_long_path_useable(backend.trash_dir)) / "b"

            # Calibre updates its in-memory tables eagerly. On SQL rollback we reload them after
            # restoring the directories. Move complete source directories before removing their rows
            # so Calibre never deletes one of the original files during the transaction.
            with backend:
                for fmt, path in source_files.items():
                    attempted.append(destination_files[fmt])
                    if not cache.add_format(target_id, fmt, path, replace=False, run_hooks=False):
                        attempted.pop()
                        raise BookMergeError("format.conflict", _("以下格式重复，未合并书籍：%s") % fmt, formats=[fmt])

                for book_id in source_ids:
                    book_dir = directories[book_id]
                    backup = staging / str(book_id)
                    if os.path.lexists(backup):
                        raise OSError(f"Merge staging path already exists for book {book_id}")
                    if not private:
                        metadata = cache.get_metadata_for_dump(book_id)[0]
                        cache.write_backup(book_id, metadata_to_opf(metadata))
                    os.rename(book_dir, backup)
                    moved[book_dir] = backup
                    if not private:
                        os.utime(backup, None)
                cache.remove_books(source_ids, permanent=True)
        except (Exception, KeyboardInterrupt):
            for book_dir, backup in reversed(moved.items()):
                try:
                    os.rename(backup, book_dir)
                except OSError:
                    logging.exception("Could not restore merge source from %s to %s", backup, book_dir)
            for path in attempted:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    logging.exception("Could not remove failed merge copy %s", path)
            if not target_dir_existed and target_dir.is_dir():
                try:
                    target_dir.rmdir()
                except OSError:
                    logging.exception("Could not remove failed merge destination %s", target_dir)
            if private_staging:
                try:
                    private_staging.rmdir()
                except OSError:
                    logging.exception("Could not remove private merge staging directory %s", private_staging)
            if attempted or moved:
                cache.reload_from_db()
            raise

        if private_staging:
            try:
                shutil.rmtree(private_staging)
            except OSError:
                logging.exception("Could not remove private merge staging directory %s", private_staging)
        return sorted(seen)
