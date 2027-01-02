#!/usr/bin/env python3
"""Create, verify and restore-drill Talebook Compose/SQLite backup bundles.

The tool never modifies the production data directory. A bundle is a tar.gz archive
containing ``manifest.json`` (schema, sizes, SHA-256 hashes) and the selected files.
"""

import argparse
import ast
import datetime
import hashlib
import io
import json
import os
import sqlite3
import sys
import tarfile
import tempfile
from pathlib import Path


MANIFEST_NAME = "manifest.json"
SCHEMA_VERSION = 1
CHUNK_SIZE = 1024 * 1024
DEFAULT_SOURCES = (
    "books/calibre-webserver.db",
    "books/library/users.db",
    "books/settings/auto.py",
    "books/library/metadata.db",
    "books/library/metadata_db_prefs_backup.json",
)
SKIPPED_DIRS = {".caltrash"}
SKIPPED_PREFIXES = (".talebook-",)


class BackupError(Exception):
    pass


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        while True:
            chunk = stream.read(CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _safe_relative(path):
    path = Path(path)
    if path.is_absolute() or ".." in path.parts:
        raise BackupError("unsafe relative path: %s" % path)
    return path.as_posix()


def _collect_sources(data_dir, output_path, extra_sources=(), with_books=False):
    root = Path(data_dir).resolve()
    output = Path(output_path).resolve()
    sources = {}

    def add_file(path, rel):
        resolved = Path(path).resolve()
        if not resolved.is_file() or resolved == output:
            return
        rel = _safe_relative(rel)
        sources[rel] = resolved

    for rel in DEFAULT_SOURCES:
        candidate = root / rel
        if candidate.is_file():
            add_file(candidate, rel)
    for rel in extra_sources:
        raw = Path(rel)
        candidate = raw if raw.is_absolute() else root / raw
        resolved = candidate.resolve()
        try:
            relative = resolved.relative_to(root)
        except ValueError as exc:
            raise BackupError("extra source must be inside data dir: %s" % rel) from exc
        if not resolved.is_file():
            raise BackupError("extra source not found: %s" % rel)
        add_file(resolved, relative.as_posix())
    if with_books:
        library = root / "books" / "library"
        if library.is_dir():
            for current, dirs, files in os.walk(library, followlinks=False):
                current_path = Path(current)
                dirs[:] = sorted(
                    name
                    for name in dirs
                    if name not in SKIPPED_DIRS
                    and not name.startswith(SKIPPED_PREFIXES)
                    and not (current_path / name).is_symlink()
                )
                for name in sorted(files):
                    full = current_path / name
                    if full.is_symlink():
                        continue
                    rel = full.resolve().relative_to(root).as_posix()
                    add_file(full, rel)
    return sources


def create_bundle(data_dir, output_path, extra_sources=(), with_books=False):
    sources = _collect_sources(data_dir, output_path, extra_sources=extra_sources, with_books=with_books)
    if not sources:
        raise BackupError("no backup sources found in %s" % data_dir)
    files = []
    for rel in sorted(sources):
        path = sources[rel]
        files.append({"path": rel, "size": path.stat().st_size, "sha256": sha256_file(path)})
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "created_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "files": files,
        "databases": [item["path"] for item in files if item["path"].endswith(".db")],
    }
    manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=output.name + ".", suffix=".tmp", dir=str(output.parent))
    os.close(fd)
    try:
        with tarfile.open(temp_name, "w:gz") as archive:
            info = tarfile.TarInfo(MANIFEST_NAME)
            info.size = len(manifest_bytes)
            info.mtime = 0
            info.mode = 0o644
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            archive.addfile(info, io.BytesIO(manifest_bytes))
            for item in files:
                source = sources[item["path"]]
                info = tarfile.TarInfo(item["path"])
                info.size = item["size"]
                info.mtime = 0
                info.mode = 0o644
                info.uid = info.gid = 0
                info.uname = info.gname = ""
                with open(source, "rb") as stream:
                    archive.addfile(info, stream)
        os.replace(temp_name, output)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise
    return manifest


def _load_manifest(archive):
    try:
        member = archive.getmember(MANIFEST_NAME)
    except KeyError as exc:
        raise BackupError("manifest.json is missing") from exc
    if not member.isfile():
        raise BackupError("manifest.json is not a regular file")
    stream = archive.extractfile(member)
    if stream is None:
        raise BackupError("manifest.json cannot be read")
    try:
        manifest = json.loads(stream.read().decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise BackupError("manifest.json is invalid: %s" % exc) from exc
    if not isinstance(manifest, dict) or manifest.get("schema_version") != SCHEMA_VERSION:
        raise BackupError("unsupported manifest schema_version")
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        raise BackupError("manifest files list is empty")
    seen = set()
    for item in files:
        if not isinstance(item, dict):
            raise BackupError("manifest file entry is invalid")
        path = item.get("path")
        if not isinstance(path, str) or not path or path.startswith("/") or ".." in Path(path).parts:
            raise BackupError("manifest contains an unsafe path")
        if path == MANIFEST_NAME or path in seen:
            raise BackupError("manifest contains a duplicate or reserved path: %s" % path)
        seen.add(path)
        if type(item.get("size")) is not int or item["size"] < 0:
            raise BackupError("manifest file size is invalid: %s" % path)
        digest = item.get("sha256")
        if not isinstance(digest, str) or len(digest) != 64:
            raise BackupError("manifest file sha256 is invalid: %s" % path)
    return manifest


def verify_bundle(bundle_path):
    errors = []
    manifest = None
    verified = 0
    try:
        with tarfile.open(bundle_path, "r:gz") as archive:
            manifest = _load_manifest(archive)
            expected = {item["path"]: item for item in manifest["files"]}
            members = {}
            for member in archive.getmembers():
                if member.name == MANIFEST_NAME:
                    continue
                if not member.isfile():
                    errors.append("archive contains non-regular entry: %s" % member.name)
                    continue
                if member.name not in expected:
                    errors.append("archive contains unlisted entry: %s" % member.name)
                    continue
                members[member.name] = member
            for path, item in expected.items():
                member = members.get(path)
                if member is None:
                    errors.append("missing file in archive: %s" % path)
                    continue
                if member.size != item["size"]:
                    errors.append("size mismatch: %s" % path)
                stream = archive.extractfile(member)
                digest = hashlib.sha256()
                size = 0
                while True:
                    chunk = stream.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    size += len(chunk)
                    digest.update(chunk)
                if size != item["size"]:
                    errors.append("read size mismatch: %s" % path)
                if digest.hexdigest() != item["sha256"]:
                    errors.append("sha256 mismatch: %s" % path)
                if size == item["size"] and digest.hexdigest() == item["sha256"]:
                    verified += 1
    except (OSError, tarfile.TarError, BackupError) as exc:
        errors.append(str(exc))
    return {
        "ok": not errors,
        "errors": errors,
        "files_verified": verified,
        "manifest": manifest,
    }


def restore_drill(bundle_path, workdir=None):
    check = verify_bundle(bundle_path)
    if not check["ok"]:
        return {
            "ok": False,
            "errors": check["errors"],
            "files_verified": check["files_verified"],
            "databases": {},
            "extracted_to": None,
        }
    errors = []
    databases = {}
    manifest = check["manifest"]
    temporary = None
    if workdir is None:
        temporary = tempfile.TemporaryDirectory(prefix="talebook-restore-drill-")
        target_root = Path(temporary.name)
    else:
        target_root = Path(workdir).resolve()
        target_root.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(bundle_path, "r:gz") as archive:
            for item in manifest["files"]:
                member = archive.getmember(item["path"])
                stream = archive.extractfile(member)
                destination = (target_root / item["path"]).resolve()
                if target_root.resolve() not in destination.parents:
                    errors.append("unsafe extraction target: %s" % item["path"])
                    continue
                destination.parent.mkdir(parents=True, exist_ok=True)
                with open(destination, "wb") as output:
                    while True:
                        chunk = stream.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        output.write(chunk)
        for rel in manifest.get("databases") or []:
            path = target_root / rel
            if not path.is_file():
                databases[rel] = "missing"
                errors.append("database missing after extraction: %s" % rel)
                continue
            try:
                connection = sqlite3.connect("file:%s?mode=ro" % path.as_posix(), uri=True)
                try:
                    row = connection.execute("PRAGMA integrity_check").fetchone()
                finally:
                    connection.close()
                status = str(row[0]) if row else "unknown"
                databases[rel] = status
                if status != "ok":
                    errors.append("sqlite integrity_check failed: %s (%s)" % (rel, status))
            except sqlite3.Error as exc:
                databases[rel] = "error: %s" % exc
                errors.append("sqlite open failed: %s (%s)" % (rel, exc))
        for item in manifest["files"]:
            if item["path"].endswith(".py"):
                path = target_root / item["path"]
                try:
                    ast.parse(path.read_text(encoding="utf-8"), filename=item["path"])
                except (OSError, UnicodeDecodeError, SyntaxError) as exc:
                    errors.append("python settings parse failed: %s (%s)" % (item["path"], exc))
        result = {
            "ok": not errors,
            "errors": errors,
            "files_verified": check["files_verified"],
            "databases": databases,
            "extracted_to": str(target_root) if workdir is not None else None,
        }
    finally:
        if temporary is not None:
            temporary.cleanup()
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    create = subparsers.add_parser("create", help="create a checksummed backup bundle")
    create.add_argument("--data-dir", default="/data", help="Talebook data directory (default: /data)")
    create.add_argument("--output", required=True, help="output .tar.gz bundle path")
    create.add_argument("--include", action="append", default=[], help="extra file relative to data dir")
    create.add_argument("--with-books", action="store_true", help="also include library book files")
    verify = subparsers.add_parser("verify", help="verify bundle structure and checksums")
    verify.add_argument("bundle")
    drill = subparsers.add_parser("restore-drill", help="verify bundle and check SQLite in isolation")
    drill.add_argument("bundle")
    drill.add_argument("--workdir", default=None, help="optional directory to keep extracted files")
    args = parser.parse_args(argv)
    if args.command == "create":
        try:
            manifest = create_bundle(args.data_dir, args.output, args.include, args.with_books)
        except (BackupError, OSError) as exc:
            print(json.dumps({"ok": False, "errors": [str(exc)]}, ensure_ascii=False))
            return 1
        print(
            json.dumps(
                {
                    "ok": True,
                    "output": args.output,
                    "files": len(manifest["files"]),
                    "databases": manifest["databases"],
                },
                ensure_ascii=False,
            )
        )
        return 0
    if args.command == "verify":
        result = verify_bundle(args.bundle)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result["ok"] else 1
    result = restore_drill(args.bundle, args.workdir)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
