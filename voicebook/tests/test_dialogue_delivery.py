"""Exercise the book -> editable script -> speech contract using original, short scenes."""

from book2audio.script import parse_voicebook_script
from book2audio.tool_pipeline import inspect_book


def inspect_scene(tmp_path, scene):
    source = tmp_path / "scene.txt"
    source.write_text("第一章 门内\n\n" + scene, encoding="utf-8")
    target = tmp_path / "book.script"
    inspect_book(source, target)
    return [s for c in parse_voicebook_script(target).chapters for s in c.segments if s.character != "旁白"]


def test_reaction_before_a_comma_survives_but_never_crosses_speakers(tmp_path):
    lines = inspect_scene(
        tmp_path,
        "林远说：“外面有人。”\n林远问道：“谁来？”\n"
        "“来开门？”林远有些诧异，没想到房里还有人。\n"
        "林远惊讶地看向许宁，许宁说：“我来。”\n"
        "“门开了。”林远毫不惊讶，走进屋内。\n"
        "“这把钥匙？”许宁似乎有些意外。\n",
    )
    lines = lines[-4:]
    assert [s.character for s in lines] == ["林远", "许宁", "林远", "许宁"]
    assert [s.state for s in lines] == ["惊讶", "", "", "惊讶"]


def test_dialogue_starts_and_turns_keep_the_words_and_avoid_a_false_smile(tmp_path):
    from book2audio.inline_tags import plain_text

    lines = inspect_scene(
        tmp_path,
        "林远说：“别动！谁让你进来的？”\n"
        "许宁笑着道：“好的，谢谢你。”\n"
        "林远皱了皱眉：“钥匙丢了？怎么可能！”\n"
        "许宁冷笑道：“真是好心啊。”\n"
        "林远带着几分命令的语气说道：“现在出去。”\n",
    )
    assert [s.text for s in lines] == [
        "[命令]别动！[疑惑]谁让你进来的？",
        "[轻柔发声]好的，谢谢你。",
        "[疑惑]钥匙丢了？[惊讶]怎么可能！",
        "[讽刺]真是好心啊。",
        "[命令]现在出去。",
    ]
    assert all(not s.state for s in lines)
    assert plain_text(lines[0].text) == "别动！谁让你进来的？"


def test_multiple_intents_and_literal_markup_in_a_single_quotation(tmp_path):
    from book2audio.inline_tags import native_text, plain_text

    lines = inspect_scene(
        tmp_path,
        "林远说：“如果他没有离开，我们该怎么办？别担心，我会保护你。”\n"
        "许宁道：“嘘，外面有人……千万别开门！”\n"
        "林远道：“不行，我没兴趣。你找别人吧。”\n"
        "许宁道：“麻烦你读一下[抽泣]，谢谢。”\n"
        "林远问道：“你说[惊讶]是什么意思？”",
    )
    assert [s.text for s in lines[:3]] == [
        "[若有所思]如果他没有离开，我们该怎么办？[安抚]别担心，我会保护你。",
        "[耳语]嘘，外面有人……[命令]千万别开门！",
        "[冷漠]不行，我没兴趣。[冷漠]你找别人吧。",
    ]
    assert native_text(lines[3].text) == ("[轻柔发声]麻烦你读一下［抽泣］，谢谢。", True)
    assert plain_text(lines[4].text) == "你说[惊讶]是什么意思？"
    assert native_text(lines[4].text) == ("[疑惑]你说［惊讶］是什么意思？", True)


def test_sentence_anchors_exclude_non_dialogue_and_keep_source_offsets(tmp_path):
    from hashlib import sha256

    from book2audio.inline_tags import plain_text

    line = "河上还有一艘船。你看见了吗？别怕。"
    lines = inspect_scene(
        tmp_path,
        f"林远说：“{line}”\n林远说：“See you. Good night!”\n林远说：“你应该学会游泳。数字是3.14，别记错了。”\n",
    )
    assert lines[0].text == "河上还有一艘船。[疑惑]你看见了吗？[安抚]别怕。"
    assert plain_text(lines[0].text) == line
    locator = lines[0].locator
    assert locator["end_char"] - locator["start_char"] == len(line)
    assert locator["text_sha256"] == sha256(line.encode()).hexdigest()
    assert lines[1].text == "See you. Good night!"
    assert "[冷漠]" not in lines[2].text and "3.14" in lines[2].text


def test_no_keyword_leakage_or_propagation_into_the_next_sentence(tmp_path):
    lines = inspect_scene(
        tmp_path,
        "林远说：“快走的那个人是我的姐姐。我没有说出事了。这可真是一座好看的桥。”\n"
        "林远惊讶地问：“什么？" + "他说那是今天。" * 7 + "别动！" + "门外还有声音。" * 4 + "”\n",
    )
    assert not any(x in lines[0].text for x in ("[命令]", "[讽刺]", "[紧张]"))
    assert lines[1].state == "惊讶"
    assert lines[2].state == "" and lines[2].text.startswith("[命令]别动！")


def test_local_turn_on_a_warning_or_question_without_rewriting_punctuation(tmp_path):
    lines = inspect_scene(
        tmp_path,
        "林远说：“天马上就要亮了，别怕，我送你回去。”\n"
        "林远说：“你已经见过这个人了，可是你为什么不告诉我？”\n"
        "林远说：“药在桌上，悄悄告诉你，房间里有人。”\n",
    )
    assert lines[0].text == "天马上就要亮了，[安抚]别怕，我送你回去。"
    assert lines[1].text == "你已经见过这个人了，[疑惑]可是你为什么不告诉我？"
    assert lines[2].text == "药在桌上，[耳语]悄悄告诉你，房间里有人。"


def test_group_cue_attaches_only_to_a_contiguous_anonymous_chorus(tmp_path):
    lines = inspect_scene(
        tmp_path,
        "林远说：“快跑！”\n“让路！”\n“开门！”\n“来人！”\n……\n学生们大声喊着，声音传到走廊。\n"
        "“为什么？”\n门外没有声音。\n林远答道：“别怕。”",
    )
    assert [s.text for s in lines] == [
        "[命令]快跑！",
        "[大喊]让路！",
        "[大喊]开门！",
        "[大喊]来人！",
        "[疑惑]为什么？",
        "[安抚]别怕。",
    ]


def test_unknown_speaker_does_not_prevent_scoped_delivery(tmp_path):
    lines = inspect_scene(
        tmp_path,
        "“放开我！救命！”\n“请收下。”她干笑回应。\n“你也来了？”她笑眯眯地问。\n"
        "“我就知道。”他暗自嘀咕。\n“别说了。”他恼火道。\n"
        "“好，我答应你。”他并没有生气。\n",
    )
    assert len(lines) == 6
    for line, label in zip(lines[:-1], ["恐慌", "尴尬", "好奇", "咕哝", "生气"], strict=True):
        assert line.text.startswith(f"[{label}]")
    assert lines[-1].text == "好，我答应你。"


def test_neutral_answer_and_negated_mood_stay_plain(tmp_path):
    lines = inspect_scene(
        tmp_path,
        "林远说：“我不知道。”\n林远说：“三十元。”\n林远毫不惊讶地说：“周三开会。”\n",
    )
    assert [s.text for s in lines] == ["我不知道。", "三十元。", "周三开会。"]


def test_anonymous_delivery_negative_and_stammer_are_distinct(tmp_path):
    lines = inspect_scene(
        tmp_path,
        "她低声道：“灯灭了。”\n她并不害怕地说：“我来点灯。”\n"
        "“我，我，我没有动它。”\n“这个条件不错。”\n“虽然看着危险，但别怕。”",
    )
    from book2audio.inline_tags import native_text

    assert native_text(lines[0].text)[0] == "[耳语]灯灭了。"
    assert lines[1].text == "我来点灯。"
    assert lines[2].text.startswith("[结巴]")
    assert lines[3].text == "这个条件不错。"
    assert lines[4].text.startswith("[安抚]")


def test_hard_cut_in_the_same_sentence_keeps_delivery(tmp_path):
    lines = inspect_scene(tmp_path, "林远低声道：“" + "走廊上的灯都熄灭了" * 12 + "。”")
    assert len(lines) > 1 and all(s.state == "低语" for s in lines)


def test_question_mark_alone_is_not_an_emotion():
    from book2audio.delivery import sentence_tone

    for sentence, expected in [
        ("晚饭吃了吗？", ""),
        ("明天有空吗？", ""),
        ("请问您住哪儿？", "轻柔发声"),
        ("你没事吧？", "担心"),
        ("是不是出事了？", "担心"),
        ("我该怎么办？", "担心"),
        ("你怎么还敢来？", "生气"),
        ("是你？！", "惊讶"),
        ("那，那怎么办？", "结巴"),
        ("这到底是怎么回事？", "疑惑"),
        ("快，快走！", "急促"),
        ("你……你认识他？", "结巴"),
        ("我……我没……", "结巴"),
        ("别怕，跟我走。", "安抚"),
        ("哈哈，多谢了。", "边笑边说"),
    ]:
        assert sentence_tone(sentence) == expected, sentence


def test_only_the_speakers_own_delivery_can_control_a_line():
    from book2audio.delivery import reported_tone

    for before, after, expected in [
        ("她诧异地问：", "", "惊讶"),
        ("", "王姐低声问。", "耳语"),
        ("", "我看见小张愣住。", ""),
        ("", "众人都愣住。", ""),
        ("", "他说小张紧张起来。", ""),
        ("", "她忍不住好奇地问。", "好奇"),
        ("", "她压低了声音问。", "耳语"),
        ("", "他不怎么紧张地说。", ""),
        ("", "他的声音在颤抖。", "声音颤抖"),
        ("", "他有气无力地答。", "无力"),
        ("", "他并不怎么慌张。", ""),
        ("", "他不紧不慢地说。", ""),
    ]:
        assert reported_tone("?", before, after) == expected, before or after
    assert reported_tone("林远", "林远望向许宁，她紧张地说：", "") == ""


def test_no_trailing_reaction_from_the_next_paragraph(tmp_path):
    lines = inspect_scene(tmp_path, "“门开了。”\n他惊讶地说。\n“门开了。”他惊讶地说。")
    assert lines[0].text == "门开了。"
    assert lines[1].text.startswith("[惊讶]")
