import json

import pytest
from book2audio.script import ScriptChapter, ScriptCharacter, ScriptSegment, VoicebookScript, write_voicebook_script
from scripts.benchmark_delivery import evaluate, main, metrics


def test_wrong_label_costs_a_false_positive_and_a_false_negative():
    result = metrics([("严肃", "严肃"), ("开心", "伤心"), ("", ""), ("疑惑", ""), ("", "耳语")])
    assert result == {
        "n": 5,
        "tp": 1,
        "fp": 2,
        "fn": 2,
        "tn": 1,
        "wrong": 1,
        "precision": 1 / 3,
        "recall": 1 / 3,
        "f1": 1 / 3,
        "coverage": 3 / 5,
    }
    assert metrics([])["f1"] == 0


def test_score_reference_in_order_with_negatives_split_turns_and_missing_positives():
    script = VoicebookScript(
        "书",
        chapters=[
            ScriptChapter(
                2,
                "二",
                [
                    ScriptSegment("赵甲", "[紧张]样本外。"),
                    ScriptSegment("赵甲@低语", "风声停了，"),
                    ScriptSegment("赵甲", "你听。"),
                    ScriptSegment("?", "[叹气][serious]该走了。[开心]再见。"),
                    ScriptSegment("乙", r"\[开心]这只是字面。"),
                    ScriptSegment("乙", "[冷漠]停！"),
                ],
            ),
            ScriptChapter(3, "三", [ScriptSegment("赵甲", "[惊讶]停？")]),
        ],
    )
    report = evaluate(
        script,
        [
            {"number": 2, "text": "风声停了。你听！", "role": "赵甲", "tone": "耳语"},
            {"number": 2, "text": "该走了。再见。", "role": "乙", "tone": "严肃"},
            {"number": 2, "text": "没找到", "role": "赵甲", "tone": "开心"},
            {"number": 2, "text": "[开心]这只是字面", "role": "", "tone": ""},
            {"number": 3, "text": "停", "role": "乙", "tone": "疑惑"},
        ],
    )
    assert report["unaligned"] == 1
    keys = ("n", "tp", "fp", "fn", "tn", "wrong")
    assert [report["tone"][k] for k in keys] == [5, 2, 1, 2, 1, 1]
    assert [report["presence"][k] for k in keys] == [5, 3, 0, 1, 1, 0]
    assert [report["role"][k] for k in keys] == [4, 1, 1, 3, 0, 1]


def test_repeated_turns_require_unique_ordered_alignment_without_using_labels_to_choose():
    script = VoicebookScript(
        "书",
        chapters=[
            ScriptChapter(
                1,
                "一",
                [
                    ScriptSegment("甲", "[生气]好。"),
                    ScriptSegment("乙", "[疑惑]谁？"),
                    ScriptSegment("丙", "[开心]好。"),
                ],
            )
        ],
    )
    first = {"number": 1, "text": "好", "role": "甲", "tone": "愤怒"}
    last = {"number": 1, "text": "好", "role": "丙", "tone": "开心"}
    anchor = {"number": 1, "text": "谁", "role": "乙", "tone": "疑惑"}
    assert evaluate(script, [first])["unaligned"] == 1
    assert evaluate(script, [first, last])["tone"]["tp"] == 2
    assert evaluate(script, [anchor, last])["role"]["tp"] == 2
    assert evaluate(script, [first, first, last])["unaligned"] == 3


def test_command_filters_books_and_prints_counts_without_source_text(tmp_path, capsys):
    path = tmp_path / "book.script"
    script = VoicebookScript(
        "书",
        characters=[ScriptCharacter("旁白"), ScriptCharacter("张三")],
        chapters=[ScriptChapter(1, "一", [ScriptSegment("张三@惊讶", "你来了？")])],
    )
    write_voicebook_script(script, path)
    reference = tmp_path / "gold.json"
    reference.write_text(
        json.dumps(
            [{"book": name, "number": 1, "text": "你来了？", "role": "张三", "tone": "惊讶"} for name in ["书", "他书"]]
        ),
        encoding="utf-8",
    )
    main(["--reference", str(reference), "--script", str(path), "--book", "书"])
    output = capsys.readouterr().out
    assert json.loads(output)["tone"]["tp"] == 1
    assert "你来了" not in output


def test_unaligned_neutral_is_unscored_but_missing_tone_and_role_still_count():
    script = VoicebookScript("书", chapters=[ScriptChapter(1, "一", [ScriptSegment("甲", "好的。")])])
    report = evaluate(
        script,
        [
            {"number": 1, "text": "好的。", "role": None, "tone": None},
            {"number": 1, "text": "再见。", "role": "乙", "tone": ""},
            {"number": 2, "text": "真的吗？", "role": "", "tone": "惊讶"},
        ],
    )
    assert report["tone"]["tn"] == 1
    assert report["total"] == 3
    assert report["unaligned"] == 2
    assert report["unaligned_neutral"] == 1
    assert report["tone"]["n"] == 2
    assert report["tone"]["fn"] == report["role"]["fn"] == 1


def test_aliases_prompt_override_and_malformed_tone_boundaries():
    script = VoicebookScript(
        "书",
        chapters=[
            ScriptChapter(
                1,
                "一",
                [
                    ScriptSegment("甲", "[HAPPY]我来了。"),
                    ScriptSegment("甲@低语", "[叹气][生气]等着。", prompt="另有指令"),
                    ScriptSegment("甲", "[轻笑][开心别闹。"),
                    ScriptSegment("甲", "再会。[低语]晚安。"),
                ],
            )
        ],
    )
    report = evaluate(
        script,
        [
            {"number": 1, "text": "我来了。", "role": " ", "tone": "  [喜悦]  "},
            {"number": 1, "text": "等着。", "role": "", "tone": "angry"},
            {"number": 1, "text": "[开心别闹。", "role": "", "tone": "  "},
            {"number": 1, "text": "再会。晚安。", "role": "", "tone": ""},
        ],
    )
    assert report["tone"]["tp"] == report["tone"]["tn"] == 2
    assert report["role"]["n"] == report["unaligned"] == 0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("text", None),
        ("text", " "),
        ("tone", "[开心"),
        ("tone", "叹气"),
        ("tone", False),
        ("role", 42),
    ],
)
def test_bad_reference_never_becomes_a_neutral_match(field, value):
    with pytest.raises(ValueError):
        evaluate(VoicebookScript("书"), [{"number": 1, "text": "说。", "role": "", "tone": "", field: value}])


def test_standalone_sound_cannot_bridge_two_separate_turns():
    script = VoicebookScript(
        "书",
        chapters=[
            ScriptChapter(
                1, "一", [ScriptSegment("甲", "明天。"), ScriptSegment("甲", "[叹气]"), ScriptSegment("甲", "再见。")]
            )
        ],
    )
    report = evaluate(script, [{"number": 1, "text": "明天再见", "role": "甲", "tone": ""}])
    assert report["unaligned_neutral"] == report["role"]["fn"] == 1
