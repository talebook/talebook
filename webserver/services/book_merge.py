"""Merge Calibre entries while keeping the selected entry as the destination."""

import json
import logging
import os
import shutil
import tempfile
from pathlib import Path

from webserver.i18n import _
from webserver.models import BookAlias, Item, OnlineBookMeta, ScanFile
from webserver.services.aliases import AliasService
from webserver.services.external_index import is_external_index_scanfile


class BookMergeError(Exception):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.response = {"err": code, "msg": message, **details}


STAGING_PREFIX = ".talebook-merge-"
JOURNAL_NAME = "journal.json"
JOURNAL_TEMP_NAME = "journal.tmp"
JOURNAL_VERSION = 1


def unsupported_merge_book_ids(session, book_ids):
    if not book_ids:
        return set()
    online_ids = {
        book_id for (book_id,) in session.query(OnlineBookMeta.book_id).filter(OnlineBookMeta.book_id.in_(book_ids))
    }
    indexed = session.query(ScanFile).filter(ScanFile.book_id.in_(book_ids), ScanFile.status == ScanFile.INDEXED)
    return online_ids | {row.book_id for row in indexed if is_external_index_scanfile(row)}


def _library_directory(cache):
    from calibre.utils.filenames import make_long_path_useable

    return Path(make_long_path_useable(cache.backend.library_path))


def _managed_path(library, relative_path):
    path = library / relative_path
    resolved = path.resolve()
    root = library.resolve()
    if resolved == root or not resolved.is_relative_to(root):
        raise ValueError("Merge path is outside the library")
    return path


def _write_journal(stage, plan):
    with (stage / JOURNAL_TEMP_NAME).open("w", encoding="utf-8") as stream:
        json.dump(plan, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(stage / JOURNAL_TEMP_NAME, stage / JOURNAL_NAME)


def _update_related_records(session, stage, plan, source_ids):
    scans = session.query(ScanFile).filter(ScanFile.book_id.in_(source_ids))
    aliases = session.query(BookAlias).filter(BookAlias.book_id.in_(source_ids))
    plan["related_before"] = {
        "scans": [list(row) for row in scans.with_entities(ScanFile.id, ScanFile.book_id)],
        "aliases": [alias.to_dict() for alias in aliases],
    }
    _write_journal(stage, plan)
    scans.update({ScanFile.book_id: plan["target_id"]})
    alias_service = AliasService(session)
    for book_id in source_ids:
        alias_service.delete_book_aliases(book_id)
    # Private Items protect the source books until Calibre commits their deletion.
    session.commit()


def _restore_related_records(session, before, target_id):
    for scan_id, source_id in before["scans"]:
        session.query(ScanFile).filter(ScanFile.id == scan_id, ScanFile.book_id == target_id).update(
            {ScanFile.book_id: source_id}
        )
    for record in before["aliases"]:
        existing = session.get(BookAlias, record["id"])
        if existing is None:
            session.add(BookAlias(**record))
        elif existing.to_dict() != record:
            raise RuntimeError(f"Cannot restore book alias {record['id']} during merge recovery")
    session.commit()


def _trash_directory(cache):
    from calibre.utils.filenames import make_long_path_useable

    cache.backend.ensure_trash_dir()
    return Path(make_long_path_useable(cache.backend.trash_dir)) / "b"


def _publish_public_sources(cache, stage, staged_books, plan):
    trash = _trash_directory(cache)
    published_sources = plan.setdefault("published_sources", [])
    for book_id in plan["source_dirs"]:
        if book_id in published_sources:
            continue
        staged = staged_books / book_id
        destination = trash / book_id
        moved = staged.is_dir()
        if moved:
            if os.path.lexists(destination):
                raise OSError(f"Trash already contains book {book_id}")
            os.utime(staged, None)
            staged.rename(destination)
        elif not destination.is_dir() and not cache.has_id(int(book_id)):
            raise OSError(f"Missing merge backup for book {book_id}")

        # Remember each move before a later source can fail. Restore or permanent deletion
        # may remove a published book from the trash while this merge still needs cleanup.
        published_sources.append(book_id)
        try:
            _write_journal(stage, plan)
        except OSError:
            if moved:
                destination.rename(staged)
            raise


def _read_journal(stage):
    with (stage / JOURNAL_NAME).open(encoding="utf-8") as stream:
        plan = json.load(stream)
    if plan.get("version") != JOURNAL_VERSION or not plan.get("source_dirs") or not plan.get("copies"):
        raise RuntimeError(f"Invalid book merge journal in {stage.name}")
    return plan


def _is_committed(cache, plan):
    return plan.get("committed") or (
        plan["related_before"] is not None
        and cache.has_id(plan["target_id"])
        and all(not cache.has_id(int(book_id)) for book_id in plan["source_dirs"])
        and set(plan["copies"]).issubset(cache.field_for("formats", plan["target_id"]) or ())
    )


def _recover_merge(cache, session, library, stage):
    plan = _read_journal(stage)
    target_id = plan["target_id"]
    source_dirs = plan["source_dirs"]
    staged_books = stage / "sources"

    if _is_committed(cache, plan):
        if not plan.get("committed"):
            for fmt in plan["copies"]:
                filename = cache.format_abspath(target_id, fmt)
                if not filename or not Path(filename).is_file():
                    raise OSError(f"Missing committed {fmt} format for book {target_id}")
            # After publication starts, restoring a source from trash or editing the target
            # must not change the outcome of the original database transaction.
            plan["committed"] = True
            _write_journal(stage, plan)

        if plan["private"]:
            if any(cache.has_id(int(book_id)) for book_id in source_dirs):
                raise RuntimeError("A committed private merge source is active again")
            if staged_books.exists():
                shutil.rmtree(staged_books)
            session.query(Item).filter(Item.book_id.in_([int(book_id) for book_id in source_dirs])).delete()
            session.commit()
        else:
            _publish_public_sources(cache, stage, staged_books, plan)
    elif (
        cache.has_id(target_id)
        and all(cache.has_id(int(book_id)) for book_id in source_dirs)
        and set(plan["copies"]).isdisjoint(cache.field_for("formats", target_id) or ())
    ):
        for book_id, relative_path in source_dirs.items():
            original = _managed_path(library, relative_path)
            staged = staged_books / book_id
            if staged.is_dir():
                if os.path.lexists(original):
                    raise OSError(f"Original directory already exists for book {book_id}")
                original.parent.mkdir(parents=True, exist_ok=True)
                staged.rename(original)
            elif not original.is_dir():
                raise OSError(f"Missing original directory for book {book_id}")
        target_dir = _managed_path(library, plan["target_dir"])
        for name in plan["copies"].values():
            _managed_path(library, target_dir / name).unlink(missing_ok=True)
        if not plan["target_dir_existed"] and target_dir.is_dir():
            target_dir.rmdir()
        if plan["related_before"] is not None:
            _restore_related_records(session, plan["related_before"], target_id)
    else:
        raise RuntimeError(f"Inconsistent Calibre state while recovering merge into book {target_id}")

    if staged_books.exists():
        staged_books.rmdir()
    (stage / JOURNAL_TEMP_NAME).unlink(missing_ok=True)
    (stage / JOURNAL_NAME).unlink()
    try:
        stage.rmdir()
    except OSError:
        logging.warning("Could not remove completed merge staging directory %s", stage.name, exc_info=True)


def _complete_committed_merge(cache, session, library, stage, target_id):
    cleanup_pending = False
    try:
        _recover_merge(cache, session, library, stage)
    except Exception:
        cleanup_pending = True
        logging.exception("Cleanup pending for committed book merge into %s", target_id)
        session.rollback()
    return {
        "err": "ok",
        "book_id": target_id,
        "formats": sorted(cache.field_for("formats", target_id) or ()),
        "cleanup_pending": cleanup_pending,
    }


def retry_merge_cleanup(cache, session, target_id, source_ids, user_id, *, is_admin):
    """Retry only an existing committed operation after authorization for its target."""
    library = _library_directory(cache)
    sources = {str(book_id) for book_id in source_ids}
    with cache.write_lock:
        for stage in sorted(library.glob(f"{STAGING_PREFIX}*")):
            if not os.path.lexists(stage / JOURNAL_NAME):
                continue
            plan = _read_journal(stage)
            if (
                plan["target_id"] == target_id
                and set(plan["source_dirs"]) == sources
                and (is_admin or plan.get("user_id") == user_id)
                and _is_committed(cache, plan)
            ):
                return _complete_committed_merge(cache, session, library, stage, target_id)
    return None


def recover_book_merges(cache, session):
    """Recover interrupted merges before starting services that use the library."""
    library = _library_directory(cache)
    with cache.write_lock:
        for stage in sorted(library.glob(f"{STAGING_PREFIX}*")):
            if os.path.lexists(stage / JOURNAL_NAME):
                logging.info("Recovering book merge in %s", stage.name)
                _recover_merge(cache, session, library, stage)


def merge_books(cache, session, target_id, source_ids, user_id, *, private=False):
    from calibre.ebooks.metadata.opf2 import metadata_to_opf

    backend = cache.backend
    library = _library_directory(cache)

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
            try:
                book_dir = _managed_path(library, relative_path)
            except ValueError as error:
                raise BookMergeError("book.unsupported", _("只能合并书库托管的书籍")) from error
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

        if not private:
            trash = _trash_directory(cache)
            for book_id in source_ids:
                if os.path.lexists(trash / str(book_id)):
                    raise OSError(f"Trash already contains book {book_id}")

        stage = Path(tempfile.mkdtemp(prefix=STAGING_PREFIX, dir=library))
        staged_books = stage / "sources"
        staged_books.mkdir()
        plan = {
            "version": JOURNAL_VERSION,
            "target_id": target_id,
            "user_id": user_id,
            "target_dir": str(target_dir.relative_to(library)),
            "target_dir_existed": target_dir_existed,
            "copies": {fmt: path.name for fmt, path in destination_files.items()},
            "source_dirs": {str(book_id): str(directories[book_id].relative_to(library)) for book_id in source_ids},
            "private": private,
            "related_before": None,
        }
        _write_journal(stage, plan)

        try:
            # Both Calibre versions expose the transaction on the APSW connection.
            with backend.conn:
                for fmt, path in source_files.items():
                    if not cache.add_format(target_id, fmt, path, replace=False, run_hooks=False):
                        raise BookMergeError("format.conflict", _("以下格式重复，未合并书籍：%s") % fmt, formats=[fmt])

                for book_id in source_ids:
                    book_dir = directories[book_id]
                    if not private:
                        # Match Calibre's trash snapshot. The backup queue only returns dirty books.
                        metadata = cache._metadata_as_object_for_dump(book_id)
                        cache.write_backup(book_id, metadata_to_opf(metadata))
                    book_dir.rename(staged_books / str(book_id))
                cache.remove_books(source_ids, permanent=True)
                _update_related_records(session, stage, plan, source_ids)
        except (Exception, KeyboardInterrupt):
            session.rollback()
            # The Calibre cache updates before its database transaction commits.
            cache.reload_from_db()
            _recover_merge(cache, session, library, stage)
            raise

        return _complete_committed_merge(cache, session, library, stage, target_id)
