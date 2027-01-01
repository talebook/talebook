"""Reconcile EPUB layout headings without modifying the source book or a saved edition."""

import re
from dataclasses import replace


CHAPTER = re.compile(r"^第[零〇一二三四五六七八九十百千万两\d]+[章节回集篇]")
SYNTHETIC = re.compile(r"#chapter-\d+$")


def compact(text):
    return "".join(text.split())


def _text(row):
    return row["text"] if isinstance(row, dict) else row.text


def _original(row, *, narration=True):
    if not isinstance(row, dict):
        return True
    editor = row.get("editor") or {}
    if not isinstance(editor, dict):
        return False
    return (
        (not narration or row.get("tag") == "旁白")
        and not any(row.get(k) for k in ("gap", "take", "locked", "rendered_asset", "prompt"))
        and not editor.keys() - {"autoText", "kind", "tagState", "specialTag"}
        and editor.get("autoText", row["text"]) == row["text"]
        and editor.get("kind", 1) == 1
        and row.get("source_text", row["text"]) == row["text"]
    )


def _href(section):
    return (section.get("source_key") or "").partition("#")[0]


def _unchanged(section):
    # User edits and recordings take precedence over all automatic cleanup.
    return (
        not section.get("tracks")
        and not section.get("mix", {}).get("muted")
        and section.get("mix", {}).get("volume", 1) == 1
        and ("heading" not in section or (_original(section["heading"]) and section["heading"]["text"] == section["title"]))
    )


def _identical(a, b):
    if len(a) != len(b):
        return False
    changes = 0
    for x, y in zip(a, b, strict=True):
        if isinstance(x, dict) and (
            x["tag"] != y["tag"] or not _original(x, narration=False) or not _original(y, narration=False)
        ):
            return False
        left, right = _text(x), _text(y)
        if left != right:
            changes += 1
            if changes > 1 or abs(len(left) - len(right)) != 1 or left.replace("。。", "。") != right.replace("。。", "。"):
                return False
    return not changes or sum(len(_text(x)) for x in a) >= 1000


def clean_sections(sections):
    """Keep genuine subchapters. Only adjacent entries with matching source evidence qualify."""
    result = []
    for item in sections:
        href = _href(item)
        if not href.lower().endswith((".xhtml", ".html", ".htm")):
            result.append(item)
            continue
        title = compact(item["title"])
        rows = item["lines"]
        if CHAPTER.match(title) and _unchanged(item):
            start = 0
            while start + 1 < len(rows) and compact(_text(rows[start])) == title and _original(rows[start]):
                start += 1
            if start:
                rows = rows[start:]
                item = {**item, "lines": rows}
        prev = result[-1] if result else None
        if prev and _href(prev) and _unchanged(prev) and prev.get("volume") == item.get("volume"):
            before = prev["lines"]
            previous = compact(prev["title"])
            same_file = _href(prev) == href
            if (
                same_file
                and CHAPTER.fullmatch(previous)
                and len(before) == 1
                and previous + compact(_text(before[0])) == title
                and _original(before[0])
            ):
                # <h2>第五章<br>迷路</h2><p>第五章 迷路</p>
                result[-1] = item
                continue
            if title == previous and rows and before and _unchanged(item):
                if _identical(before, rows):
                    continue
                if (
                    same_file
                    and CHAPTER.match(title)
                    and SYNTHETIC.search(prev["source_key"])
                    and SYNTHETIC.search(item["source_key"])
                ):
                    # A repeated page heading interrupted a chapter. Keep both sets of locators.
                    result[-1] = {**prev, "lines": before + rows}
                    continue
        result.append(item)
    return result


def clean_book(book):
    sections = [
        {"chapter": c, "source_key": c.source_key, "title": c.title, "volume": c.volume, "lines": c.paragraphs}
        for c in book.chapters
    ]
    cleaned = clean_sections(sections)
    chapters = []
    for number, section in enumerate(cleaned, 1):
        chapter, rows = section["chapter"], section["lines"]
        content = chapter.content if rows is chapter.paragraphs else "\n".join(p.text for p in rows)
        chapters.append(replace(chapter, number=number, paragraphs=rows, content=content))
    report = book.quality_report.copy()
    removed = len(sections) - len(chapters)
    if removed:
        report["removed_chapter_count"] = report.get("removed_chapter_count", 0) + removed
        report["chapters_after"] = len(chapters)
    return replace(book, chapters=chapters, quality_report=report)


def clean_draft(draft):
    if not draft or draft.get("editor", {}).get("history"):
        return draft
    chapters = draft["chapters"]
    cleaned = clean_sections(chapters)
    if len(cleaned) == len(chapters) and all(a is b for a, b in zip(cleaned, chapters, strict=True)):
        return draft
    if len(cleaned) != len(chapters):
        cleaned = [{**c, "editorIndex": i} if "editorIndex" in c else c for i, c in enumerate(cleaned)]
    return {**draft, "chapters": cleaned}
