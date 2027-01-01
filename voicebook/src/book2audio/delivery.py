"""Chinese dialogue directions for newly inspected text, before any user edits."""

from __future__ import annotations

import re

from .attribution import DELIVERY
from .inline_tags import ALIASES, escape_literal


# These are acting directions, not names or sound effects. A smile alone
# says nothing about happiness, and a reported threat is not an instruction.
_REPORTS = {
    "大喊": "大喊|大叫|大声嚷嚷|高喊|高声喊|大声喊|高呼|扯着嗓子喊|高声叫|吼了一声|大声吼|高声|大声",
    "生气": "恼火|气愤|怒气冲冲|气急败坏|暴躁",
    "惊讶": "一怔|愣住|愣了愣|呆住|啧啧称奇",
    "咕哝": "嘟囔|嘀咕|咕哝|自言自语",
    "尴尬": "干笑|尴尬|不好意思",
    "好奇": "好奇|笑眯眯问|笑眯眯地问|饶有兴致|兴致盎然|忍不住问",
    "耳语": "压低了?声音|无声低语|凑近耳边|悄声|小声嘀咕",
    "声音颤抖": "(?:声音|嗓音|语气)(?:都|还|依然)?(?:有些|在|带着)?(?:颤抖|打颤|发抖|发颤)",
    "急促": "急声|急促|急切|迫不及待|催促|赶忙|匆忙",
    "边笑边说": "幽默|开玩笑|打趣|调侃|笑嘻嘻|笑眯眯|顽皮地笑|笑着解释",
    "兴奋": "欢呼|大笑|兴致勃勃|兴高采烈|兴冲冲",
    "失望": "惋惜|遗憾|失望|可惜",
    "冷漠": "不在意|漫不经心|不以为然|不耐烦|面无表情|冷冰冰|不带一点情绪",
    "命令": "命令|吩咐|下令|喝令",
    "讽刺": "冷笑|讥讽|嘲讽|讽刺|讥笑",
    "疲惫": "苦笑|无奈|疲惫|叹息|叹了口气|叹了叹气|叹气|疲倦|精疲力尽",
    "轻柔发声": "低声念|轻声念|笑着|笑|一笑|展颜一笑|微笑|柔声|温柔",
    "严肃": "严肃|郑重|认真|正色|沉声|严厉|严正|警告|凝重|肃然|提醒",
    "紧张": "紧张|紧张不安|慌张|忐忑|惴惴不安",
    "恳求": "恳求|哀求|央求|苦苦哀求",
    "边哭边说": "哭诉|哭喊|哭着喊|哭着嚷",
    "自信": "信心十足|自信|胸有成竹|斩钉截铁|笃定",
    "担心": "担心|担忧|忧心忡忡",
    "安抚": "安慰|安抚",
    "若有所思": "若有所思|沉吟|想了想|想起来了|思索|沉思|暗暗想到|思忖",
    "疑惑": "皱了皱眉|皱眉|皱了皱眉头|皱起了眉头|疑惑地望了过来|一头雾水",
}
_REPORT = re.compile(
    r"(?:(?:随后|然后|接着)[他她]?)?(?:又|却|反而)?(?:似乎|显得|不禁|暗自|只能|顿时|下意识|忍不住|不由)?"
    r"(?:有些|有点|十分|很|微微|轻轻|带着几分|带着|越发|略显|颇为|并)?"
    + "(?:"
    + "|".join(f"(?P<{tone}>{words})" for tone, words in _REPORTS.items())
    + ")"
    + r"(?:的语气|地|着|的)?(?:说|问|答|追问|反问|叫|嚷|喊|解释|开口|回答|回应|道|起来|了一句)?道?"
)


_CHORUS = re.compile(
    r"(?:众人|大家|人群|人们|商贩|小贩|街贩|大伙|群众|[一-龥]{1,4}们)[^。！？]{0,8}(?:齐声|一齐|高声|大声)(?:吆喝|叫卖|呼喊|嚷|喊|叫|高呼)"
)


def chorus_lines(rows) -> set[int]:
    """A collective description can follow a run of anonymous exclamations."""
    marked = set()
    run = []
    for i, row in enumerate(rows):
        if row.character == "?" and row.text.endswith(("！", "!")):
            run.append(i)
            continue
        if run and row.character == "旁白":
            if not row.text.strip("… .。"):
                continue
            if len(run) >= 2 and _CHORUS.search(row.text[:56]):
                marked.update(run)
        run.clear()
    return marked


def _modifier(clause: str) -> str:
    if match := _REPORT.fullmatch(clause):
        return match.lastgroup
    if match := DELIVERY.fullmatch(clause):
        if not match["negated"]:
            return ALIASES.get(match.lastgroup, match.lastgroup)
    return ""


_OBSERVER = re.compile(
    r"看见|看到|听见|听到|对方|众人|他们|她们|别人|转述|告诉|并不|毫不|不怎么|不曾|不再|没|毫无|未曾"
)
_SPEECH_END = re.compile(r"(?:道|说|答|问|回应|喊|叫|嚷|吼|低语|嘀咕|嘟囔|咕哝|打趣|解释|提醒|警告|催促|感叹|开口)$")


def reported_tone(speaker: str, before: str, after: str) -> str:
    """Only accept the speaker's own introduction or immediately trailing reaction."""
    leading = before.endswith(("：", ":"))
    if leading:
        report = re.split(r"[。！？；]", before[-86:-1])[-1]
    else:
        report = re.split(r"[。！？；]", after[:86])[0]
        if report.endswith(("：", ":")):
            return ""
    clauses = re.split(r"[，,]", report)
    for clause in reversed(clauses[-3:]) if leading else clauses[:3]:
        clause = clause.strip()
        if speaker != "?":
            if tone := _modifier(clause.removeprefix(speaker)):
                return tone
            if _SPEECH_END.search(clause) and not clause.startswith(speaker):
                return ""
            continue
        # A bare observer's reaction cannot establish who spoke. An unknown
        # subject requires a speech verb, or a direct description of the voice.
        if _OBSERVER.search(clause):
            continue
        if tone := _modifier(re.sub(r"^[他她]的?", "", clause)):
            return tone
        if _SPEECH_END.search(clause):
            for pos in range(1, min(7, len(clause))):
                if re.search(r"不|非|未|说|问|听|看", clause[:pos]):
                    break
                if tone := _modifier(clause[pos:]):
                    return tone
    return ""


# Prefer speech acts to generic punctuation. Keep patterns bounded: a
# question at the end of a long explanation does not govern its opening.
_INTENTS = (
    ("急促", r"^(?:快[，、！!]|快点|赶快|赶紧|快去|来不及[了啦]|快告诉|快说)|再不.{1,6}就要"),
    ("紧张", r"^不[，,]不(?:是|能|行|要)"),
    ("疲惫", r"^(.{2,4})(?:[，,]|…+|\.{3,})\1(?:的|地)"),
    ("结巴", r"^([一-龥]{1,2})(?:[，,]|…+|\.{3,}|—+)\1(?![，,。！!？?]|$)"),
    ("生气", r"^.{0,6}(?:还敢|找死|活腻了|想死吗|放屁|该死的)|^(?:滚[！!，,。]|可恶|闭上你的|胡说八道|他娘的)"),
    ("惊讶", r"[!！][?？]|[?？][!！]|^(?:居然|难道真|这不可能|不会吧|天哪|我的天|你竟)|^.{0,12}居然.{0,16}[！!]"),
    ("担心", r"^.{0,8}(?:怎么办|没事吧|怎么样了|你还好|你受伤|出事了[吗么？?]|会不会有事|要不要紧|还好吗)"),
    ("恳求", r"^(?:你|您)?(?:能不能|可不可以|能否)(?:请|帮|借|放过|饶|让)"),
    ("轻柔发声", r"^(?:请问|打扰一下|劳烦|请教|借过|辛苦[你您]|不客气|慢走|一路平安)"),
    ("边笑边说", r"^(?:哈哈|嘿嘿|嘻嘻)"),
    ("尴尬", r"^(?:呃|额|那个)[，,。…]|^(?:这个|那个|这)…+"),
    ("讽刺", r"^(?:呵呵|可笑|真是可笑|就凭你|少装|好一个)|^.{0,10}你(?:可真|还真是|倒是挺)"),
    ("严肃", r"^(?:千万要|切记|记得|听着|听好了|小心(?!眼)|当心|注意|我警告|你没有选择|事到如今)"),
    ("命令", r"^(?:你们?|大家|都|快)?(?:跟着我|听我的|住口|退后|停下|让开|滚出去|放手|起来[！!]|去把|给我出去)"),
    ("恐惧", r"^(?:吓死|太可怕|好可怕|好恐怖|别过来|别靠近我)"),
    ("自信", r"^(?:相信我|交给我|我向你保证|当然可以|当然会)(?![吗么？?])"),
    ("若有所思", r"^(?:难不成|难道说|莫非|如此说来|我觉得|我倒是觉得|我怀疑|那就是说|大概是|应该是)"),
    ("生气", r"^(?:你们?|他|她).{0,15}(?:竟敢|竟然敢|背叛|居然敢|披着人皮)|^(?:有种|有本事)(?:就|你|来|动|杀)"),
    ("恐慌", r"^(?:快)?(?:放开我|救救我|救命啊)[！!]|^快逃[！!]"),
    ("结巴", r"^(?:[^，,]{1,8}[，,])?呃[，,]|^(.{1,2})(?:[，,]\1){2}"),
    ("生气", r"^(?:蠢货|混蛋|混账|废物|王八蛋|畜生|都怪你|该死)"),
    ("冷漠", r"^(?:怕什么|关我什么事|爱信不信|随你的便)"),
    ("自信", r"^我.{0,8}(?:很准|最强|一定能|有把握|有信心)"),
    ("惊讶", r"^.{1,10}(?:昨天|刚才|前几天|前两天|以前|原先)不是.{1,12}[？?]"),
    (
        "命令",
        r"^(?:别|不要)(?:笑|哭|闹|说|跑|乱动)了[，,。！!]|(?:^|[，,])把.{1,6}(?:起来|下来|交出|拿走|带走|放下)[。！!]",
    ),
    ("耳语", r"^嘘[！!，,。…]|^(?:我|你)?悄悄(?:说|告诉)|^小声点"),
    ("安抚", r"^(?:你们?|您)?(?:别|不必|不用|不要)(?:怕|着急|担心|紧张|害怕|慌)|^放心|^没关系|我相信你(?:能|可以)"),
    ("惊讶", r"^(?:什么[？！]|怎么可能|怎么会|竟然|居然|真没想到|万万没想到|难以置信)|(?:死了|失踪了|被杀了)[？?]"),
    (
        "命令",
        r"^(?:给我|立刻|马上|千万)?(?:(?:站住|坐下|住手|闭嘴|放下|出去|退下|快走|快跑)(?=[！!，,。…]|$)"
        r"|别动(?!的)|别出声|不许|别开|别碰)",
    ),
    ("紧张", r"^(?:不[，,]不|我[，,]我|你[，,]你|不好了|出事了|来不及了)"),
    ("担心", r"^(?:万一|要是).{0,20}(?:怎么办|如何是好)|^我(?:很|有些)?担心"),
    (
        "冷漠",
        r"^(?:不行[！。，]|不帮[！。，]|免谈|没空|随便你|你找别人|少来|滚开)|^.{0,14}(?:没兴趣|不感兴趣|说了也没用)",
    ),
    ("讽刺", r"^.{0,12}(?:好大的(?:口气|架子)|还真(?:不少|厉害)|可真有本事|也配|算什么东西)|有命.{1,4}没命|小心眼"),
    (
        "严肃",
        r"^.{0,10}(?:早就|早已|一直在|昨[天晚]).{0,12}(?:监视|跟踪|盯上|调查)|(?:必然|责任|代价|后果|危险|真相|使命|承诺)|(?:你的|我的|有个|有一个|什么)条件",
    ),
    ("轻柔发声", r"^(?:谢谢|多谢|劳驾|麻烦你|不好意思|抱歉|说[得的]也对|那好吧)|[，,]谢谢|不打[扰搅]了"),
    (
        "若有所思",
        r"^(?:如果|假如|也许|或许|难怪|原来|看来|这么说|照这么说|但是|我想了想)|^.{1,8}有些心动|^(?:也就是说|这就意味着|照你这么说|说起来)",
    ),
    ("自信", r"^我可以(?:帮|教|告诉|保证)|^包在我身上|^我保证|^没问题|不会让你白"),
    ("冷漠", r"^.{0,8}(?:没你的事|与你无关|不关你的事|爱走就走)|^你们?是(?:个|一群)?(?:恶[人客徒]|外人|陌生人|叛徒)"),
    ("严肃", r"^(?:必须|记住|我建议|告诉|我不喜欢|那得看|务必|请注意|听清楚)|[，,](?:直接说|事关)"),
    ("疲惫", r"^(?:唉|哎|我累了)[，,。…]"),
    ("恳求", r"^(?:求求|拜托|求你|求您|可怜可怜)"),
    ("恐惧", r"^(?:我好怕|我害怕|别杀我|救命[！!])"),
    ("开心", r"^(?:太好了|太棒了|真高兴|我们赢了)[！!]"),
    ("生气", r"^(?:混账|放肆|你敢|气死我了|够了)[！!，,]"),
)
_PATTERNS = [(tone, re.compile(pattern)) for tone, pattern in _INTENTS]
_CHINESE = re.compile(r"[\u3400-\u9fff]")


def sentence_tone(text: str, report: str = "") -> str:
    """Weigh an explicit direction above speech acts, then punctuation."""
    if report and report != "疑惑":
        return report
    for tone, pattern in _PATTERNS:
        if pattern.search(text):
            return tone
    if report or (text.endswith(("？", "?")) and _PUZZLED.search(text)):
        return "疑惑"
    return ""


_PUZZLED = re.compile(
    r"为什么|为何|怎么|什么|哪个|哪[里儿]|谁|难道|到底|究竟|不是.{0,10}吗|是吗|看见了吗|真的[吗么]|有区别[吗么]"
)
_REASSURANCE = re.compile(
    r"虽然.{0,16}(?:危险|可怕|麻烦)[，,]但(?:是)?(?:我相信你|(?:你们?)?(?:别|不必|不用|不要)(?:怕|担心|紧张|害怕|慌))"
)
_TURN = re.compile(
    r"[，,](?=(?:但(?:是)?|不过|可是|而且|偏偏|所以|否则|然而|其实|只是|快[走跑]|千万|别|不许|嘘|"
    r"悄悄告诉|放心|求求|拜托|难道|你怎么|为什么|怎么可能))"
)


def directions(sentence: str, report: str, state: str):
    """At a comma require an explicit change of intent, not a fresh default."""
    previous = ALIASES.get(state, state)
    if not report and not state and _REASSURANCE.search(sentence):
        report = "安抚"
    start = 0
    for end in [m.end() for m in _TURN.finditer(sentence)] + [len(sentence)]:
        if start or not state:
            tone = sentence_tone(sentence[start:end], report if not start else "")
            if tone and tone != previous:
                previous = tone
                yield start, previous
        start = end


def annotate(piece: str, spans: list[tuple[int, int]], report: str, state: str) -> str:
    """Insert into escaped text only, never alter source spans or punctuation."""
    parts = []
    cursor = 0
    for start, end in spans:
        sentence = piece[start:end]
        if not _CHINESE.search(sentence):
            continue
        for offset, tone in directions(sentence, report if not start else "", state if not start else ""):
            pos = start + offset
            parts.extend((escape_literal(piece[cursor:pos]), f"[{tone}]"))
            cursor = pos
    parts.append(escape_literal(piece[cursor:]))
    return "".join(parts)
