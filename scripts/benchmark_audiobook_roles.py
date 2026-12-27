"""Evaluate local EPUBs without uploading text or feeding reference names to the recognizer.

Run from the repository root with python -m scripts.benchmark_audiobook_roles
--book-dir /path/to/epubs [--report path.json]. Pass --book etc. for other filenames.
"""

import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
from time import perf_counter

from book2audio.books import read_book

from webserver.services.audiobook_chapters import clean_book
from webserver.services.audiobook_inspect import cast_roles, dialogue


BOOKS = {"book": "神秘复苏", "mush": "这个地下城长蘑菇了", "lord": "诡秘之主", "buffett": "沃伦·巴菲特全集"}
REFERENCES = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "audiobook_roles"
# Independent check of the easiest, explicitly signed turns only. No assumptions
# about free dialogue, pronouns, actions, or alternating speakers.
SIGNED = re.compile(
    r"(?:^|[。！？，”」])(?P<before>[一-龥.·]{1,16}?)(?:回答|问道|笑道|说道|喊道|道|说|问)[：:]\s*(?P<open>[“「])"
    r"|(?:^|[。！？])(?P<quote>“[^”]+”|「[^」]+」)(?P<after>[一-龥.·]{1,16}?)(?:回答|问道|笑道|说道|喊道|道|说|问)[。！]"
)
LABEL = re.compile(r"^(?:短片中)?([一-龥·.]{2,24})[：:]\s*(\S)")


def read_reference(key):
    result = {}
    for group in (REFERENCES / f"{key}.txt").read_text(encoding="utf-8").split():
        names = group.split("|")
        for name in names:
            if name in result:
                raise ValueError(f"重复的参考名 {name}")
            result[name] = names[0]
    return result


def review_candidates(key, reference, counts):
    # This is a second pass *after* inspecting predictions. It must not
    # increase the independent reference score or train the recognizer.
    notes = json.loads((REFERENCES / "review.json").read_text(encoding="utf-8")).get(key, {})
    roles = set(notes.get("roles", "").split())
    aliases = dict(group.split("|") for group in notes.get("aliases", "").split())
    noise = set(notes.get("noise", "").split())
    variants = set(notes.get("variants", "").split())
    if roles & noise or aliases.keys() & noise or roles & aliases.keys():
        raise ValueError("复核分类不能重叠")
    return {
        "additional_roles": sorted(roles & counts.keys()),
        "additional_aliases": {a: b for a, b in aliases.items() if a in counts},
        "false_positives": sorted(noise & counts.keys()),
        "possible_variants": sorted(variants & counts.keys()),
        "unresolved": sorted(counts.keys() - reference.keys() - roles - aliases.keys() - noise - variants),
    }


def score(chapters, turns, counts, reference):
    expected = set(reference.values())
    matched = Counter(reference[n] for n in counts if n in reference)
    total = correct = unknown = 0
    candidates = unassigned = 0
    signed_names = set()
    # Accept short, unambiguous action descriptions on the preceding line,
    # e.g. a name followed by a nod and a speech verb. Exclude intervening people.
    preceding = re.compile(
        "(" + "|".join(re.escape(n) for n in sorted(reference, key=len, reverse=True)) + ")"
        r"(?:坦然|忽然|点头|微笑|低声|沉声|摊手|笑着|平静|轻声|随口|缓缓|轻轻|直接|认真|好奇|疑惑|斟酌着|"
        r"毫不犹豫地|浅笑|就势|微微|站起身|呵呵|笑了笑|低沉|自嘲|赞同|一笑|幽默|微笑着|轻笑|嘴角上翘|"
        r"思考了一下|摇头|颔首|反|回应|笑|皱眉|继续|补充|回答|语气平常){0,3}"
        r"(?:问道|说道|喊道|道|说|问|回答|开口|回应|补充|解释|点头|摇头)[：:]"
    )
    for chapter, rows in zip(chapters, turns, strict=True):
        actual = {(q.para_idx, q.span[0]): q.speaker for q in rows if q.kind != "sfx"}
        candidates += len(actual)
        unassigned += sum(not speaker for speaker in actual.values())
        paragraphs = [p.strip() for p in chapter.content.splitlines() if p.strip()]
        for i, paragraph in enumerate(paragraphs):
            gold = {}
            label = LABEL.match(paragraph)
            if label and label[1] in reference:
                if paragraph[label.start(2) :] not in {"“”", "「」"}:
                    gold[0] = label[1]
            elif i and paragraph.startswith(("“", "「")):
                before = preceding.fullmatch(paragraphs[i - 1].replace(".", "·"))
                if before and before[1].replace(".", "·") in reference:
                    gold[0] = before[1].replace(".", "·")
            if not gold:
                for m in SIGNED.finditer(paragraph):
                    name = (m["before"] or m["after"]).replace(".", "·")
                    if name in reference:
                        gold[m.start("open" if m["before"] else "quote")] = name
            for start, name in gold.items():
                signed_names.add(reference[name])
                speaker = actual.get((i, start))
                if label and not speaker and start == 0:
                    speaker = actual.get((i, label.start(2)))
                total += 1
                unknown += not speaker
                correct += reference.get(speaker) == reference[name]
    return {
        "candidate_turns": candidates,
        "unassigned_turns": unassigned,
        "reference": len(expected),
        "matched": len(matched),
        "missing": sorted(expected - matched.keys()),
        "unlisted": [n for n, _ in counts.most_common() if n not in reference],
        "split_aliases": {n: c for n, c in matched.items() if c > 1},
        "signed_speakers": len(signed_names),
        "signed_missing": sorted(signed_names - matched.keys()),
        "signed_turns": total,
        "signed_correct": correct,
        "signed_unassigned": unknown,
        "signed_wrong": total - correct - unknown,
    }


def benchmark(path, key):
    start = perf_counter()
    book = clean_book(read_book(path))
    turns, counts, appearances, _, contexts = dialogue(book.chapters)
    cast = cast_roles(counts, appearances, contexts)
    duration = perf_counter() - start
    reference = read_reference(key)
    result = score(book.chapters, turns, counts, reference)
    result["review"] = review_candidates(key, reference, counts)
    result.update(
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        chapters=len(book.chapters),
        seconds=round(duration, 3),
        shared=sum(r.voice_description.startswith("共用音色") for r in cast),
        detected=len(counts),
        roles=dict(counts.most_common()),
    )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--book-dir", type=Path, default=Path.home() / "Downloads")
    parser.add_argument("--report", type=Path)
    for key, name in BOOKS.items():
        parser.add_argument(f"--{key}", type=Path, help=name)
    args = parser.parse_args()
    report = {}
    for key, title in BOOKS.items():
        path = getattr(args, key) or args.book_dir / f"{title}.epub"
        r = report[title] = benchmark(path, key)
        print(
            f"{title} {r['chapters']} 章  {r['seconds']}s  名单 {r['matched']}/{r['reference']}  "
            f"名单外 {len(r['unlisted'])}  拆分 {len(r['split_aliases'])}  "
            f"全部引语候选中待确认 {r['unassigned_turns']}/{r['candidate_turns']}  "
            f"署名对白 {r['signed_correct']}/{r['signed_turns']}  未分配 {r['signed_unassigned']}  "
            f"错配 {r['signed_wrong']}  共用音色 {r['shared']}"
        )
    if args.report:
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
