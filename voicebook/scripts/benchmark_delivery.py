"""Score the first tone and speaker of sampled quotes without sending text to TTS.

From voicebook/: python -m scripts.benchmark_delivery --reference gold.json --script book.script [--book TITLE]
Provide a JSON array in source order with book, number (chapter), text, role and tone.
An empty tone means neutral. An empty role means the speaker is not scored.
"""

import argparse
import json
import re
from bisect import bisect_right
from collections import defaultdict
from pathlib import Path

from book2audio.inline_tags import ALIASES, CATALOG, TAG_RE, plain_text
from book2audio.script import DELIVERY_STATES, parse_voicebook_script


TONES = {label: row["zh"] for row in CATALOG if row["kind"] == "tone" for label in (row["zh"], row["en"])}


def metrics(pairs):
    """Exact-label micro scores. TN counts correctly blank rows, not unused classes."""
    tp = fp = fn = tn = wrong = 0
    for expected, predicted in pairs:
        if not expected and not predicted:
            tn += 1
        elif expected == predicted:
            tp += 1
        else:
            fp += bool(predicted)
            fn += bool(expected)
            wrong += bool(expected and predicted)
    n = tp + fp + fn + tn - wrong
    return {
        "n": n,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "wrong": wrong,
        "precision": tp / (tp + fp or 1),
        "recall": tp / (tp + fn or 1),
        "f1": 2 * tp / (2 * tp + fp + fn or 1),
        "coverage": (tp + fp) / (n or 1),
    }


def _label(value):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("参考语气和角色须为文本或空值")
    return value.strip()


def _tone(label):
    if tagged := TAG_RE.fullmatch(label):
        label = tagged[1]
    return TONES.get(ALIASES.get(label, label).lower(), "")


def _opening(segment):
    if segment.state in DELIVERY_STATES and not segment.prompt:
        return _tone(segment.state)
    text = segment.text.lstrip()
    while match := TAG_RE.match(text):
        if tone := _tone(match[1]):
            return tone
        text = text[match.end() :].lstrip()
    return ""


def _key(text):
    if not isinstance(text, str) or "\0" in text:
        raise ValueError("对白必须是有效文本")
    return re.sub(r"[\W_]+", "", text) or text.strip()


def _ranks(candidates, reverse=False):
    # Minimum end of an ordered, non-overlapping chain for each length. Process
    # alternatives right-to-left so the same reference cannot extend its own chain.
    ends = []
    ranks = {}
    for row in reversed(candidates) if reverse else candidates:
        for match in row if reverse else reversed(row):
            _, start, end = match
            if reverse:
                start, end = -end, -start
            pos = bisect_right(ends, start)
            ranks[match] = pos + 1
            if pos == len(ends):
                ends.append(end)
            else:
                ends[pos] = min(ends[pos], end)
    return ranks


def _align(segments, rows):
    # Quotes can span several script segments. Require complete segment boundaries
    # and never join through a narrator or standalone sound.
    words = []
    for segment in segments:
        word = "" if segment.character in {"旁白", "音"} else _key(plain_text(segment.text))
        words.append(word or "\0")
    ends = {0: 0}
    offset = 0
    for i, word in enumerate(words):
        offset += len(word)
        ends[offset] = i + 1
    text = "".join(words)
    candidates = []
    for i, row in enumerate(rows):
        key = _key(row["text"])
        if not key:
            raise ValueError("参考对白不能为空")
        candidates.append(
            [
                (i, j, ends[start + len(key)])
                for start, j in ends.items()
                if start + len(key) in ends and text.startswith(key, start)
            ]
        )

    # Repeated short quotes only count if *every* longest alignment agrees.
    left, right = _ranks(candidates), _ranks(candidates, reverse=True)
    longest = max(left.values(), default=0)
    choices = defaultdict(list)
    for match, rank in left.items():
        if rank + right[match] - 1 == longest:
            choices[rank].append(match)
    return {i: segments[j] for group in choices.values() if len(group) == 1 for i, j, _ in group}


def evaluate(script, reference):
    """Missing positives are FN. Missing neutrals are not evidence of a correct blank.

    Tone counts and coverage exclude unaligned neutrals. Score roles independently.
    """
    by_chapter = defaultdict(list)
    for row in reference:
        by_chapter[int(row["number"])].append(row)
    chapters = {c.number: c.segments for c in script.chapters}
    tones, roles = [], []
    unmatched = unaligned_neutral = 0
    for chapter, rows in by_chapter.items():
        hits = _align(chapters.get(chapter, []), rows)
        unmatched += len(rows) - len(hits)
        for i, row in enumerate(rows):
            segment = hits.get(i)
            label = _label(row["tone"])
            if label and not _tone(label):
                raise ValueError(f"未知语气标签 {label}")
            if not segment and not label:
                unaligned_neutral += 1
            else:
                tones.append((_tone(label), _opening(segment) if segment else ""))
            if role := _label(row["role"]):
                roles.append((role, segment.character if segment and segment.character != "?" else ""))
    return {
        "total": len(tones) + unaligned_neutral,
        "unaligned": unmatched,
        "unaligned_neutral": unaligned_neutral,
        "presence": metrics((bool(expected), bool(predicted)) for expected, predicted in tones),
        "tone": metrics(tones),
        "role": metrics(roles),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--script", type=Path, required=True)
    parser.add_argument("--book", help="Exact reference title, defaults to the script title")
    args = parser.parse_args(argv)
    script = parse_voicebook_script(args.script)
    gold = json.loads(args.reference.read_text(encoding="utf-8"))
    rows = [row for row in gold if row["book"] == (args.book or script.title)]
    if not rows:
        parser.error("找不到该书的参考标注")
    print(json.dumps(evaluate(script, rows), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
