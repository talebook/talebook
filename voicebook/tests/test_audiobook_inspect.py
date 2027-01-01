import json
from collections import Counter

import pytest
from book2audio.books import BookChapter, BookDocument
from book2audio.inspection import cast_roles, dialogue, inspect_book
from book2audio.machine import GenerationCancelled
from scripts.benchmark_audiobook_roles import BOOKS, read_reference, review_candidates, score


def chapters(*bodies):
    return [BookChapter(i, f"第{i}章", text) for i, text in enumerate(bodies, 1)]


def test_cast_preview_and_saved_script_agree_on_lead_role(tmp_path, monkeypatch):
    quote = "杨间说道：“" + "门外还有人正在敲门。" * 6 + "”"
    book = BookDocument("选角测试", chapters=chapters(quote, quote + "张伟道：“知道了。”"))
    monkeypatch.setattr("book2audio.inspection.read_book", lambda _: book)
    script = inspect_book("test.epub", tmp_path / "book.script", cancel=tmp_path / "cancel", attempt="first")
    preview = json.loads((tmp_path / "casting.json").read_text())
    assert preview["language"] == book.language
    roles = {role["name"]: role["position"] for role in preview["characters"]}
    assert roles == {role.name: role.position for role in script.characters}
    assert roles["杨间"] in ("主角", "重要角色")


def test_dialogue_boundaries_actions_and_continuation():
    source = chapters(
        "杨间道：“甲。”张伟说道：“乙。”\n“丙。”杨间小声道。\n杨间看了看窗外，说道：“丁。”\n"
        "杨间继续说道：“前半段\n后半段。”\n“没有线索。”\n他翻开了“手册”的末页。\n杨间道：“别急。”",
        "“另一章。”\n张伟问道：\n「真的？」",
    )
    rows, counts, appearances, samples, _ = dialogue(source)
    assert [[q.speaker for q in row] for row in rows] == [
        ["杨间", "张伟", "杨间", "杨间", "杨间", "杨间", None, "杨间"],
        [None, "张伟"],
    ]
    assert set(counts) == {"杨间", "张伟"}
    assert appearances["张伟"] == {1, 2}
    assert len(samples["杨间"]) == 2
    metrics = score(source, rows, counts, {"杨间": "杨间", "张伟": "张伟", "周正": "周正"})
    assert metrics["missing"] == ["周正"]
    assert metrics["candidate_turns"] == 10
    assert metrics["unassigned_turns"] == 2
    assert metrics["signed_correct"] == metrics["signed_turns"] > 1


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("杨间惊讶地说：“他要走么？”", [("旁白", "杨间惊讶地说："), ("杨间@惊讶", "他要走么？")]),
        ("杨间惊讶地说：bbbb", [("旁白", "杨间惊讶地说："), ("杨间@惊讶", "bbbb")]),
        ("杨间惊讶地问：\n「谁？」", [("旁白", "杨间惊讶地问："), ("杨间@惊讶", "谁？")]),
        ("“谁？”杨间惊讶地问。", [("杨间@惊讶", "谁？"), ("旁白", "杨间惊讶地问。")]),
    ],
)
def test_inspection_keeps_speech_cue_out_of_spoken_dialogue(text, expected, tmp_path, monkeypatch):
    from book2audio.script import parse_voicebook_script

    book = BookDocument("试音", chapters=chapters(text))
    monkeypatch.setattr("book2audio.inspection.read_book", lambda _: book)
    path = tmp_path / "book.script"
    inspect_book("test.epub", path)
    raw = path.read_text(encoding="utf-8")
    assert "[@杨间][惊讶] " in raw
    assert "[@旁白] " in raw
    assert "[杨间@惊讶]" not in raw
    script = parse_voicebook_script(path)
    assert [(seg.tag, seg.text) for seg in script.chapters[0].segments] == expected


def test_speech_modifiers_are_scoped_to_their_own_turn():
    source = chapters(
        "杨间说：“走吧。”张伟惊讶地问：“真的？”杨间说：“是。”\n"
        "张伟惊讶地看向杨间，杨间说：“怎么？”\n"
        "杨间毫不惊讶地说：“意料之中。”\n"
        "张伟说：“我很惊讶。”\n"
        "“好。”杨间高兴地说。\n"
        "张伟恐惧地说：“谁在那里？”杨间疑惑地问：“哪里？”"
    )
    rows, *_ = dialogue(source)
    assert [(q.speaker, q.state) for q in rows[0]] == [
        ("杨间", None), ("张伟", "惊讶"), ("杨间", None), ("杨间", None),
        ("杨间", None), ("张伟", None), ("杨间", "喜悦"), ("张伟", "恐惧"), ("杨间", "疑惑"),
    ]


def test_two_deliveries_by_the_same_actor_stay_distinct():
    rows, *_ = dialogue(chapters("杨间惊讶地说：“他走了。”又愤怒地说：“不许走。”"))
    assert [(q.speaker, q.state) for q in rows[0]] == [("杨间", "惊讶"), ("杨间", "愤怒")]


def test_explicit_delivery_for_existing_speech_states():
    states = ["虚弱", "愤怒", "冷淡", "低语", "悲伤", "急切"]
    source = chapters("\n".join(f"杨间{state}地说：“走吧。”" for state in states))
    rows, *_ = dialogue(source)
    assert [q.state for q in rows[0]] == states


def test_interview_and_inline_terms_do_not_create_roles():
    source = chapters("沃伦·巴菲特：我谈到“复利”的好处。\n查理·芒格：同意。\n现场听众：为什么？\n我的问题是：如何投资？")
    rows, counts, _, samples, _ = dialogue(source)
    assert list(counts) == ["沃伦·巴菲特", "查理·芒格", "现场听众"]
    assert samples["查理·芒格"] == [["第1章", "同意。"]]
    assert rows[0][0].text.startswith("我谈到")


def test_minor_character_uses_shared_voice_not_shared_identity():
    counts = Counter({"赵甲": 1, "赵乙": 3, "李华": 4, "张莉": 2, "王五": 2, "林珺": 1})
    appearances = {n: {1} for n in counts}
    appearances["王五"].add(2)
    contexts = {n: [f"中年男子{n}说"] for n in counts}
    contexts.update(张莉=["小女孩张莉说"], 林珺=["林珺说"])
    roles = {r.name: r for r in cast_roles(counts, appearances, contexts)}
    assert next(iter(roles)) == "旁白"
    assert roles["赵甲"].voice_overrides == roles["赵乙"].voice_overrides
    assert roles["赵甲"].voice_overrides["edgetts"] == "zh-CN-YunyangNeural"
    assert roles["张莉"].voice_overrides["qwen3tts"] == "Bella"
    for name in ("李华", "王五", "林珺"):
        assert not roles[name].voice_overrides


def test_selected_chapters_limit_script_but_not_minor_role_eligibility():
    source = chapters("中年男子王强说道：“其他章。”\n李明说：“你好。”", "中年男子王强说道：“本章。”\n小女孩张莉说：“走吧。”")
    rows, counts, appearances, samples, contexts = dialogue(source, selected={2})
    assert len(rows) == 1
    assert counts == {"王强": 1, "张莉": 1}
    assert appearances["王强"] == {1, 2}
    assert samples == {"王强": [["第2章", "本章。"]], "张莉": [["第2章", "走吧。"]]}
    roles = {role.name: role for role in cast_roles(counts, appearances, contexts)}
    assert not roles["王强"].voice_overrides
    assert roles["张莉"].voice_overrides


def test_reader_of_post_is_not_its_author_and_samples_prefer_named_turns():
    bodies = chapters("杨间关了网页，打开另一个帖子，开头就是这么一句话：\n“我是一名医生。”\n杨间说道：“走吧。”")
    rows, _, _, samples, _ = dialogue(bodies)
    assert [q.speaker for q in rows[0]] == [None, "杨间"]
    assert samples["杨间"] == [["第1章", "走吧。"]]


def test_action_after_known_name_does_not_split_cast():
    source = chapters("王强大喝道：“停！”\n王强大怒道：“你走！”\n王强道：“慢着。”")
    rows, counts, *_ = dialogue(source)
    assert counts == {"王强": 3}
    assert all(q.speaker == "王强" for q in rows[0])


def test_modified_speech_cue_and_specific_title_keep_the_speaker():
    source = chapters("伊芙看向门口。\n伊芙轻声说道：“早安。”\n“谢谢。”卫兵长躬身感激道。\n这个郑经理说道：“你好。”")
    rows, *_ = dialogue(source)
    assert [q.speaker for q in rows[0]] == ["伊芙", "卫兵长", "郑经理"]


def test_cancel_before_inspect(tmp_path):
    cancel = tmp_path / "cancel"
    cancel.touch()
    with pytest.raises(GenerationCancelled):
        dialogue(chapters("杨间道：“走。”"), cancel)


def test_reference_lists_are_separate_and_aliases_count_once():
    for key in BOOKS:
        aliases = read_reference(key)
        assert "旁白" not in aliases
        assert len(aliases) > 50
        checked = review_candidates(key, aliases, Counter({"测试候选": 1}))
        assert checked["unresolved"] == ["测试候选"]
    result = score([], [], Counter({"甲": 2, "乙": 1, "丙": 1}), {"甲": "甲", "乙": "甲"})
    assert result["matched"] == 1
    assert result["split_aliases"] == {"甲": 2}
    assert result["unlisted"] == ["丙"]


def test_epub_duplicate_headings_and_page_continuations_keep_paragraph_locators():
    from book2audio.books import BookDocument, BookParagraph
    from book2audio.chapters import clean_book

    def section(index, source, title, *rows):
        return BookChapter(index, title, "\n".join(rows), source_key=source,
            paragraphs=[BookParagraph(t, {"id": f"{index}/{i}"}) for i, t in enumerate(rows)])

    book = BookDocument("测试", chapters=[
        section(1, "a.html#chapter-1", "第五章", "迷路"),
        section(2, "a.html#chapter-2", "第五章 迷路", "原文。", "再来。", "再来。"),
        section(3, "a.html#chapter-3", "第五章迷路", "下一页。"),
        section(4, "a.html#chapter-4", "第六章 揭晓", "第六章揭晓", "第六章 揭晓", "第二段。"),
        section(5, "b.html#chapter-1", "第六章揭晓", "第二段。"),
        section(6, "c.html#chapter-1", "第六章揭晓", "同名异文。"),
    ])
    cleaned = clean_book(book)
    assert len(book.chapters) == 6
    assert [(c.number, c.content) for c in cleaned.chapters] == [
        (1, "原文。\n再来。\n再来。\n下一页。"), (2, "第二段。"), (3, "同名异文。")
    ]
    assert [p.locator["id"] for p in cleaned.chapters[0].paragraphs] == ["2/0", "2/1", "2/2", "3/0"]
    assert clean_book(cleaned) == cleaned


def test_pending_draft_cleanup_protects_manual_changes_and_chapter_ids():
    from copy import deepcopy

    from book2audio.chapters import clean_draft

    def section(i, title, text):
        return {
            "id": i, "editorIndex": i - 1, "source_key": f"book.html#chapter-{i}", "title": title,
            "heading": {"text": title, "tag": "旁白", "editor": {"autoText": title, "kind": 1}},
            "lines": [{"text": text, "source_text": text, "tag": "旁白"}],
        }

    draft = {"chapters": [section(1, "第五章", "迷路"), section(2, "第五章 迷路", "后文")]}
    cleaned = clean_draft(draft)
    assert [(c["id"], c["editorIndex"]) for c in cleaned["chapters"]] == [(2, 0)]
    assert len(draft["chapters"]) == 2
    assert clean_draft(cleaned) is cleaned
    directed = deepcopy(draft)
    directed["chapters"][1]["heading"]["tag"] = "杨间"
    assert [c["heading"]["tag"] for c in clean_draft(directed)["chapters"]] == ["杨间"]
    for change in (
        {"locked": True}, {"gap": 2}, {"tag": "杨间"}, {"take": {"asset": "v"}},
        {"source_text": "改过"}, {"prompt": "缓慢低声"},
    ):
        edited = deepcopy(draft)
        edited["chapters"][0]["lines"][0].update(change)
        assert clean_draft(edited) is edited
    draft["chapters"][0]["tracks"] = [{"label": "环境声"}]
    assert clean_draft(draft) is draft


def test_deduplication_only_tolerates_an_extra_stop_in_long_matching_chapters():
    from book2audio.chapters import clean_sections

    def pair(body, other):
        return [{"title": "第一章", "source_key": f"{i}.html#id", "lines": [{"text": line, "tag": "杨间"}]}
                for i, line in enumerate((body, other))]

    text = "前文。" * 340
    assert len(clean_sections(pair(text + "好。。", text + "好。"))) == 1
    assert len(clean_sections(pair("好。。", "好。"))) == 2
    assert len(clean_sections(pair(text + "好？", text + "好。"))) == 2
    assert len(clean_sections(pair(text + "好。", text + "不好。"))) == 2
