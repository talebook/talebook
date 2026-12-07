import hashlib
import os
from pathlib import Path

from webserver.models import ShelfFolder, ShelfFolderBook


def relative_folder_parts(root, filename):
    try:
        parts = Path(os.path.relpath(os.path.dirname(filename), root)).parts
    except ValueError:
        # Windows 上扫描文件和根目录不同盘时无法计算相对路径，跳过书架目录分配。
        return []
    return list(parts) if parts and parts[0] != ".." else []


def assign_shelf_folder(session, book_id, parts):
    if not book_id or not parts:
        return
    parent_id = 0
    for name in parts:
        # File systems can distinguish names that database collations treat as equal.
        name_key = hashlib.sha256(name.encode("utf-8")).hexdigest()
        folder = session.query(ShelfFolder).filter_by(parent_id=parent_id, name_key=name_key).first()
        if folder is None:
            folder = ShelfFolder(parent_id=parent_id, name=name, name_key=name_key)
            session.add(folder)
            session.flush()
        parent_id = folder.id
    # 避免重复扫描创建同一关联，同时允许一本书出现在不同目录中。
    if session.get(ShelfFolderBook, (parent_id, book_id)) is None:
        session.add(ShelfFolderBook(folder_id=parent_id, book_id=book_id))


def shelf_folder_contents(session, folder_id, visible_book_ids):
    """Return children, ancestors and direct books, hiding branches without visible books."""
    folders = {folder.id: folder for folder in session.query(ShelfFolder).all()}
    visible_folders = set()
    direct_books = []
    for assigned_id, book_id in session.query(ShelfFolderBook.folder_id, ShelfFolderBook.book_id).yield_per(1000):
        if book_id not in visible_book_ids:
            continue
        if assigned_id == folder_id:
            direct_books.append(book_id)
        # 父目录可能没有直属书籍。沿可见书的目录向上标记，保留读者进入子目录所需的路径。
        while assigned_id in folders and assigned_id not in visible_folders:
            visible_folders.add(assigned_id)
            assigned_id = folders[assigned_id].parent_id

    if folder_id and folder_id not in visible_folders:
        return None

    def summary(folder):
        return {"id": folder.id, "name": folder.name}

    trail = []
    current = folder_id
    while current:
        folder = folders[current]
        trail.append(summary(folder))
        current = folder.parent_id
    children = sorted(
        (folder for folder in folders.values() if folder.parent_id == folder_id and folder.id in visible_folders),
        key=lambda folder: (folder.name.casefold(), folder.name),
    )
    return {
        "trail": list(reversed(trail)),
        "folders": [summary(folder) for folder in children],
        "book_ids": sorted(direct_books, reverse=True),
    }
