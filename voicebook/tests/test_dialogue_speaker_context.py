from book2audio.books import BookChapter
from book2audio.inspection import dialogue


def test_detached_order_belongs_to_named_commander_only():
    chapters = [
        BookChapter(1, "夜间", "张伟说道：“我走了。”\n“站住！”\n杨间抬手，带着几分命令的语气说道：“先把钥匙交出来。”"),
        BookChapter(2, "清晨", "“别动！”\n张伟问道：“轮到你了吗？”"),
        BookChapter(3, "傍晚", "“知道了。”\n张伟命令道：“站起来！”"),
        BookChapter(4, "车站", "“站住！”"),
        BookChapter(5, "车厢", "杨间命令道：“把门关上！”"),
    ]
    rows, *_ = dialogue(chapters)
    assert [[q.speaker for q in row] for row in rows] == [
        ["张伟", "杨间", "杨间"],
        [None, "张伟"],
        [None, "张伟"],
        [None],
        ["杨间"],
    ]


def test_detached_speech_needs_an_unambiguous_continuation():
    chapters = [
        BookChapter(1, "夜间", "“事情到此为止。”\n张伟说道，随后他又笑了笑：“明天见。”"),
        BookChapter(2, "清晨", "“去哪里？”\n张伟答道，随后他又问道：“你去不去？”"),
        BookChapter(3, "傍晚", "“丢了？”\n张伟说道，杨间又问：“什么东西？”"),
        BookChapter(4, "车站", "“别走！”\n张伟没有命令道：“停下来！”"),
        BookChapter(5, "走廊", "“不必了。”\n张伟说完，接着补充道：“他们走了。”"),
    ]
    rows, *_ = dialogue(chapters)
    assert [row[0].speaker for row in rows] == ["张伟", None, None, None, "张伟"]


def test_split_monologue_requires_first_person_repetition_with_no_interruption():
    chapters = [
        BookChapter(
            1,
            "北行",
            "张伟说：“我在北方的山里修过桥，也见过各种各样的隧道。”\n"
            "“如果我在北方的山里再待上一年，也许我会成为一名工程师。”\n"
            "“我会成为一名工程师，那是我从小到大一直以来的梦想。”\n"
            "“难道你会成为一名工程师，我就不能想去当一名设计师？”",
        ),
        BookChapter(
            2,
            "返程",
            "张伟说：“我在北方的山里修过桥，也见过各种各样的隧道。”\n"
            "大雨停了。\n"
            "“如果我在北方的山里再待上一年，也许我会成为一名工程师。”",
        ),
        BookChapter(
            3,
            "换班",
            "张伟说：“我在北方的山里修过桥，也见过各种各样的隧道。”张伟说完就走了。\n"
            "“如果我在北方的山里再待上一年，也许我会成为一名工程师。”",
        ),
    ]
    rows, *_ = dialogue(chapters)
    assert [[q.speaker for q in row] for row in rows] == [
        ["张伟", "张伟", "张伟", None],
        ["张伟", None],
        ["张伟", None],
    ]
