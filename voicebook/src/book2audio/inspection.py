"""Local studio inspection. Index speaker evidence once, then resolve dialogue in chapter order."""

import json
import re
from collections import Counter, defaultdict
from dataclasses import asdict
from importlib.resources import files

from book2audio.attribution import DELIVERY, SFX_RE, SURNAMES, Attributor, Quote, plausible_name
from book2audio.books import parse_chapter_selection, read_book, selected_chapters
from book2audio.casting import build_profiles
from book2audio.chapters import clean_book
from book2audio.machine import check_cancelled
from book2audio.script import ScriptChapter, ScriptCharacter, VoicebookScript, write_voicebook_script
from book2audio.script_quality import prepare_new_script
from book2audio.voice_casting import DEFAULT_PROTAGONISTS, enrich_character


# Chinese dialogue often puts the speaking verb after the closing quote. A colon
# introducing another quote is evidence for the *next* turn, not the current one.
QUOTES = re.compile(r'“([^“”\n]+)(?:”|$)|「([^「」\n]+)(?:」|$)|"([^"\n]+)"')
LABEL = re.compile(r"^([一-龥·.]{2,24})[：:]\s*(.+)$")
TRANSCRIPT = re.compile(r"^(?:[一-龥]{1,7}[·.]){1,4}[一-龥]{1,8}$")
GROUP = re.compile(
    r"(?:大会|现场|全场|台下|场外|观众席|短片)?(?:听众|观众|提问者|主持人|记者|发言人|声音|众人齐声|齐声|嘉宾|众人|旁白|工作人员|译员|众声)\d*$"
)
SAY = re.compile(
    r"(?:命令|下令|喝令)(?:道|$)|"
    r"说道|說道|回答|答道|问道|問道|笑道|写道|喊道|补充|提醒|解释|回应|反驳|打断|吩咐|感慨|低语|嘀咕|嘟囔|质问|询问|开口|出声|自语|说着|说完|叹息|道|问|說|"
    r"说|喊|叫|答|喝|嚷|骂|講|問|曰"
)
ACTION = re.compile(
    r"大笑|大喝|大怒|大喊|大叫|大吼|带着|脸庞|满脸|高喊|伸出手|据理力争|期待地|愣了|的声音|"
    r"展示|示意|警告|确认|不耐烦|低吼|用手|挥了|指了|扫了|无奈|喝止|伸手|回头|淡漠|面色|摇了|苦笑|应道|答应|转而|恼火|沉稳|迟疑|呵呵|低着|疑惑|压着|脚步|依旧|"
    r"很快|口中|手中|依然|高兴|兴奋|气恼|神情|不了|紧张|眸子|虚弱|诧异|已经|又是|不含|本能|主动|没|之前|嗓音|轻柔|终于|缓慢|毫不|如实|似|忽然|反复|坦然|"
    r"望着|没有|并没|未曾|语调|脸上|眼中|眼眸|表情|此刻|转身|含笑|浅笑|轻笑|连声|摆手|望向|笑了|不禁|侧头|想要|从容|突然|开口|轻声|低声|高声|大声|应声|小声|"
    r"沉声|厉声|失声|出声|低头|沉默|微微|摇头|点头|冷哼|看了|看向|看着|目光|眼神|眼睛|脸色|神色|眉头|语气|声音|露出|皱|颔首|反问|立刻|随即|赶紧|马上|顿时|"
    r"赶忙|连忙|急忙|沉吟|心中|心里|想了|想起|一边|一下|一脸|上前|近前|拍手|躬身|叩头|慌忙|咬牙|正色|抬|转|顺口|继续|跟着|缓缓|轻轻|低沉|平静|淡淡|平淡|"
    r"非常|认真|有些|好奇|忍不住|犹豫|斟酌|压低|略|嘿|哈哈|不由|略显|又|也|则|却|再|便|才|忽|忙|笑|怒|冷|急|遂|暗|惊|哭|听|闻|见|对|向|把|被|将|让|"
    r"还|正|朝|似乎|直接|当即|顿了|点了|撇|瞥|叹|盯|接着|随口|简单|安静|随意|老实|立即|连连"
)
PREFIX = re.compile(r"^(?:只听|只聽|就听|只见|此时的|一旁的|这时|一旁|这个|这位|这名|那个|那位|那名|这|那|但|而|是个|一个)")
DESCRIPTOR = re.compile(r"^(?:中年男子|中年女子|老妇人|小女孩|小男孩)(?:名叫|叫做)?(?=[一-龥]{2,3}(?:说|问|回答|喊))")
NOT_NAME = re.compile(
    r"^(?:语气|嗓音|个|他|她|它|没有|必须|要知|因为|似乎|看向|望向|眼中|眼前|目光|眼睛|脸上|表情|身后|身旁|身体|心中|只是|此刻|抬头|然而|可以|虽然|不能|"
    r"紧跟|沉吟|露出|点头|摇头|缓缓|继续|认真|随即|随口|低头|直接|回头|一起|不由|不禁|忍不住|如此|接着|轻笑|微笑|苦笑|冷笑|笑着|也许|为此|即使|仿佛|不等|"
    r"明显|确实|大家|完全|似乎|不过|根本|看了|由于|于是|赶紧|开始|听完|轻声|此时|既然|抬起|沉声|语调|心情|轻轻|突然|"
    r"[我你您其每这那以才还的了在又便将把被让向朝对从跟与给想看说问听叫一两却更而也]|别人|有人|我们|自己|对方|这里|原来|心里|刚才|其实|此刻|此时|一声|顿了|见状|忽的|"
    r"最后|另外|再|已经|甚至|忽然|刚刚|当时|说完|声音|电话|随后|之前|接下来|知道|换句|或者|直接|同时|依旧|大声|轻轻|现场|转而|对面|结果|当然|现在|可能|还是|"
    r"等到|转头|这个|发现|原本|呵呵|简单|接过|打断|最终|目前|同样|微微|低声|慢慢|一位|旁边|刚要|连忙|好奇|马上|平静|看着|立刻|很快|终于|如果|所以|只|当|并|"
    r"除此|于是|这样|按照|同一|反而|很|那边|突然|无奈|轻声|开口|低沉|前面|经过)"
)
BREAK = re.compile(r"[，,。！？；;：:…\s“”「」\"]+")
NAME = re.compile(r"[一-龥·.]{2,26}")
GENERIC = re.compile(
    r"(?:执事|保安|警员|通讯员|传教士|钢琴家|记者|商人|精灵|蜥蜴人|侍卫长|卫兵|牧师|总管|人鱼|亲王|蛇人|猫人祭司|红龙|车夫|警长|老祭司|副官|老大|剑圣|小卖部老板|"
    r"保镖|老头|服务生|猎人|助手|海盗大副|冒险者|首领|老族长|老精灵|树妖|矮人|卫兵长|农妇|祭司|神父|船长|信使|小女孩|小男孩|老妇人|老奶奶|老爷爷|中年男子|"
    r"中年男人|中年女人|中年妇女|小姑娘|老人|老者|男孩|女孩|少女|少年|男子|女子|青年|男声|女声|男生|女生|男人|女人|姑娘|夫人|小姐|先生|警察|司机|队长|老师|"
    r"医生|护士|侍者|侍女|士兵|守卫|店员|经理|老板|同学|众人|众猴|和尚|国王|童子|祖师|长老|师父|大圣|菩萨|弟子|小妖|妖王|老僧|大仙|大王|大人|法师|警官|先生|"
    r"女士|阁下|伯爵|公爵|少爷|太太|爸爸|妈妈|父亲|母亲)"
)
CONTINUE = re.compile(r"^(?:他|她)?(?:又|接着|继续|复又|补充|续|接下去|说完又)")
NARRATOR = "旁白"
DIRECT = re.compile(
    r"(?:命令|下令|喝令)(?:道)?|"
    r"^(?:[轻低大高小沉]声|微笑着|笑着)?(?:展示道|确认道|道|说|說|曰|喊|答|问|笑道|问道|说道|回答|解释|补充|答道|提醒|开口道|叫道|喝道|嘀咕道|打断道|回应道)$"
)


def direct_speech(suffix):
    return DIRECT.fullmatch(suffix) or (SAY.search(suffix) and DELIVERY.fullmatch(suffix))


# A second, independent class of evidence. A word frequently following a
# quotation (e.g. "语气") is not necessarily a person.
MENTION = re.compile(
    r"(?:^|[，,。！？；：…“”「」\n])(?:此时|这时|一旁的|只见|一旁|而|但|那|这)?([一-龥]{2,9}?)(?=的(?:脸|头|眼|身|手|表情|目光|话|"
    r"语气|心|声音|反应|肩|脑|嘴)|神情|赶忙|皱眉|脸上|立刻|上前|接过|笑着|低头|走过|望着|轻笑|松了|瞪了|说完|似乎|举起|露出|满脸|立刻|招了|笑出|看[向着了]|"
    r"没[有说]|笑[了着]|也[不没]|回头|闻言|转身|忽然|微微|愣了|顿时|似乎|摇了|点了|抬[起头]|望向|听[见到完]|站[起在]|走[向了]|想了想|忍不住|皱了|伸手|"
    r"沉默|停下)"
)
LEADING_ACTIONS = tuple(
    (
        "上前 且 人都 仍 从 仿佛 伸出 低 低声 依 假装 偏 全都 再 再次 即 却 只 可 "
        "和 嘴 回却 如果 学着 就 屏住 岔开 应该 开口 张口 张开 往 微 忙 忽 急 总是 "
        "恭 想 或 所有 手 才 抬 拍 指着 挥 摇 摊开 旋即 既 是 有 未 板起 正在 沉思 "
        "没 由衷 略 盯 看 眼 紧 继续 而 脱 脸 见 让 话 起身 转 转而 边 还 这 退后 "
        "遂 那 都 随 隔了 静 "
    ).split()
)
# Reject tense markers, action complements and location phrases which are
# productive across books. Special-case only the syntax, never a cast list.
FRAGMENT = re.compile(
    r"^(?:人(?:问|开口)|时候|然后|于是|觉得|站在|只是|位于|到了|背对|取下|反倒|反而|显得|变得|快速|下意识|几[位名个]|非常|哪怕|第[一二三四五六七八九十]+[次个]|"
    r"几乎|短暂|始终|于[身胸心]|缓慢|到现在|些[人事]|似|悠然|自嘲|猛然|凝重|估计|实在|语气|保持|一时|旁边|含糊|随后|打算|就算|匆忙|有些)"
    r"|(?:之中|着|突然|顺时针|倒是|和.{2,}|一起|不自觉|地按|意识|脑袋|胸口|眼中|[一二三四五六七八九十]楼)"
    r"|(?:大声|几秒|口气|都|还|般|透|刚|谦虚|半空|一来|一圈|想|起见|[店铺室间楼]内|上面|前方|后面|身上|那边|旁边|左边|右边|里头|肩上|纸上|额头|邮局)$"
)
INVALID_END = tuple(
    "在 是 回 不 微 低 苦 追 知 的 向 用 边 轻 并 了 地 有 要 和 给 着 来 去 个 也 就 又 让 到 里 时 后".split()
)
ACTION_END = tuple(
    "未 色 继续 微微 左右 还是 过去 摇头 说 低沉 谦虚 提醒 缓慢 身后 话 直接 看 好奇 几秒 一声 下头 口气 一圈 般 一下".split()
)
DISCOURSE = set(
    (
        "冷漠 陌生 麻木 第一 后面 周身 帝国 浑浊 关心 反倒 附耳 信号 普通 经验 教会 水光 聚会 呲牙 抿嘴 睁眼 侧面 淡漠 风趣 行礼 除非 隔空 半点 时间 段时间 "
        "一侧 一声 一脸 万万 下意识 下颌 不过 东西 丝毫 严肃 之后 事情 交握双手 亲自 "
        "人都 今天 他人 以前 伸出 伸出右手 伸手 似乎 低吼 低声 低笑一声 低语 侃侃而谈 "
        "依然 侧头 其他人 其实 内心 再次 冷声 冷着脸 准备 几乎 几人 出现 刚才 到底 "
        "前方 剧烈 剩下 动作 危险 原本 双手 双手交握 反应 另外 可惜 可是 台词 右手 "
        "右掌 叹了口气 叹气 同时 前者 后者 吐了口气 吐出 否则 周围 命令 响起 哒哒哒 嗓子 "
        "嘴巴 嘴角 嘴里 嘻嘻 嘿了一声 嘿嘿 四周 回答 因为 因此 地面 声线 声调 声音 "
        "外表 外面 大家 大怒 大概 头发 头顶 好半天 如今 如此 始终 字眼 安静 对此 左右 "
        "左掌 差点 希望 常见 平淡 年纪 应该 开始 异常 张开嘴巴 当然 微微 心中 心情 "
        "心里 忽的 态度 思绪 思考 急声 总算 总部 恐惧 恼火 情况 情绪 感觉 戏谑 房间 "
        "房间里 所有 所有人 手中 手掌 手机 手里 打开 打算 拒绝 指尖 指着前方 按开 接着 "
        "摊手 故意 整个人 方向 无声 无论 时候 时间 是却 显得很 更加 最後 有些 望向 "
        "本能 极为 果然 棕色 棺材 棺材铺 正常 此事 步伐 毕竟 气息 气氛 沉哑 沉思片刻 "
        "沉然 沉稳 沉默了几秒 沙哑 沙沙 浅蓝色 浑身 浑身都 满脸 灰色 灵异 点了下头 点头 "
        "然後 玩意 环视一圈 环顾一圈 现在 电梯 略微 略显苍老 白色 皱眉 皱着眉 目光 目标 "
        "相反 眉头 看了 眸子 眼中 眼光 眼前 眼眸 眼睛 眼神 眼角 瞬间 瞳孔 知道 确定 "
        "确认般 礼貌 神态 神情 神色 稍微 空气 空洞 突然 立马 站起身 笑了一声 笑声 笑容 "
        "笑笑 第一 答案 粉色 精神 红色 终於 结果 缓慢 耳中 耳畔 耳边 肩膀 脑海 脑海中 "
        "脑海之中 脑海内 脑海里 脑袋 脚步 脚步声 脱口而出 脸上 脸庞 脸色 脸颊 腔调 自然 "
        "至于 茫然 蓝色 虚幻 行了一礼 表情 表示 表面 见状 视线 觉得自己 解释 言语 许久 "
        "话语 话音 语气 语气平静 语调 语音 说着 起身 身体 身前 身后 身影 身旁 身躯 "
        "身边 转身 这时 逆时针 道路 邮局 郑重 里面 金色 闲聊般 附近 除此 随後 随意 "
        "随手 面前 面庞 顺势 顺时针 额头 额头上 骤然 鬼域 鬼眼 黑夜 黑暗之中 黑色 默然 "
        "默默 "
    ).split()
)
TITLE = re.compile(
    r"(?:师傅|经理|太太|女士|小姐|夫人|先生|教授|司机|先生|警官|队长|老板|长老|律师|神父|主教|伯爵|子爵|国王|公爵|少爷|大爷|大哥|大师|老人|老头|女孩|男子|女子|男人|"
    r"女人|少女|男孩|侍者|夫妇)$"
)


def common_words(candidates):
    # Only keep lexicon entries for this book's candidates. Segmenting the full
    # text or running part-of-speech tagging per chapter is much more expensive.
    words = set()
    with (files("jieba") / "dict.txt").open(encoding="utf-8") as source:
        for row in source:
            token, _, tag = row.rstrip().split()
            if token in candidates and not tag.startswith(("n", "m", "x")):
                words.add(token)
    return words


def normalize(name):
    return name.replace(".", "·").strip("·")


def speaker_clause(clause):
    return DESCRIPTOR.sub("", PREFIX.sub("", clause.strip(), count=1))


def subject(clause):
    """Return a possible subject before a cue, never an arbitrary suffix of a long clause."""
    clause = speaker_clause(clause)
    token = NAME.match(clause)
    if not token:
        return ""
    value = token[0]
    boundary = ACTION.search(value, 2)
    speech = SAY.search(value, 2)
    end = min(boundary.start() if boundary else len(value), speech.start() if speech else len(value))
    if speech and end > 2 and (delivery := DELIVERY.search(value, 2)):
        end = min(end, delivery.start())
    name = normalize(value[:end])
    if not name or name in {NARRATOR, "音"} or (NOT_NAME.match(name) and not GENERIC.fullmatch(name)):
        return ""
    if GENERIC.fullmatch(name):
        return name
    generic = GENERIC.match(value)
    if generic and (generic.end() < end or not speech) and not TITLE.search(name) and (not speech or end - generic.end() > 2):
        return generic[0]
    if end == len(value) and not speech and not TITLE.search(name):
        return ""
    if len(name) > 8 and not TRANSCRIPT.fullmatch(name):
        return ""
    if (
        name in DISCOURSE
        or name[0] in "不为用它就需要个没等如或已正更在和只让将很最先是"
        or (not (TRANSCRIPT.fullmatch(name) or name.startswith("莫")) and not plausible_name(name))
        or name.endswith(INVALID_END)
    ):
        return ""
    return name


def context(paras, index, match):
    para = paras[index]
    before = para[max(0, match.start() - 86) : match.start()].strip()
    after = para[match.end() : match.end() + 56].strip()
    if not before and index and paras[index - 1].endswith(("：", ":")):
        before = paras[index - 1][-86:]
    left = before.endswith(("：", ":")) or SAY.search(before[-3:])
    if left:
        # Do not cross a preceding quote when two people speak in the same paragraph.
        sentence = re.split(r'[。”」！？；"]', before.rstrip("：:"))[-1]
        # A reader of a message is not automatically its author.
        if re.search(
            r"(?:帖子|信中|屏幕|短信|报纸|信上|纸上|日记|留言|书中|书上|提示框).{0,28}(?:写着|内容|一句话|显示|如下|写道|文字|信息|记录|内容是)$",
            sentence,
        ):
            return "", False
        return sentence, True
    right = re.split(r'[。！？；“「"]', after)[0].strip()
    if right and not right.endswith(("：", ":")):
        return right, False
    return "", False


def evidence(text):
    """Check the nearest speaker clause first, then its subject before a comma."""
    parts = [part for part in BREAK.split(text) if part]
    for part in reversed(parts[-3:]):
        if name := subject(part):
            return name
    return ""


ORDER = re.compile(
    r"(?:别|不要|不许|给我|马上|立刻|快)[一-龥]{1,6}|"
    r"[站停]住|[坐放跪趴蹲停]下(?:来)?|[让走滚退]开|[住放举]手|闭嘴|抬头|转身|起来|回去|过来"
)
ORDER_CUE = re.compile(
    r"(?:立即|当即|厉声|沉声)?(?:命令|下令|喝令)(?:道)?|"
    r"(?:带着|用)?(?:几分|一丝)?(?:命令|不容置疑)的(?:语气|口吻)(?:说)?道"
)
RESUME = re.compile(r"(说完|说道|說道)[，,](?:随后|然后|随即)?(?:他|她)?(?:又|接着|继续|补充)")
MONOLOGUE_BREAK = re.compile(r"[你您？?！!]|我也(?:是|去|在)|我却|我不同意")
ACCOUNT_END = re.compile(r"[^，,。！？；;：:]{0,12}(?:讲述|解释|回忆|补充)(?:道|说)?。?")
REPEATED_PHRASE = re.compile(r"(?=([一-龥]{6}))")


def detached_speech(paras, quote, following, names):
    """Require the next paragraph to explicitly link both speech turns."""
    index = quote.para_idx
    next_quote, name, hint, front = following
    if quote.span != (0, len(paras[index])) or next_quote.para_idx != index + 1 or not front:
        return None, ""
    if name not in names or not hint.startswith(name):
        return None, ""
    if paras[index + 1][:next_quote.span[0]].rstrip("：: ") != hint:
        return None, ""
    suffix = hint[len(name):]
    if resume := RESUME.match(suffix):
        return name, name + resume[1]
    if ORDER_CUE.fullmatch(suffix.rsplit("，", 1)[-1]) and ORDER.fullmatch(quote.text.rstrip("。！!")):
        return name, hint
    return None, ""


def continues_account(paras, previous, quote):
    """A repeated phrase can link adjacent first-person statements, never a reply or question."""
    if not previous or not previous.speaker or quote.para_idx != previous.para_idx + 1:
        return False
    if quote.span != (0, len(paras[quote.para_idx])) or not 20 <= len(quote.text) <= 180:
        return False
    tail = paras[previous.para_idx][previous.span[1]:].strip()
    if tail and not (tail.startswith(previous.speaker) and ACCOUNT_END.fullmatch(tail[len(previous.speaker):])):
        return False
    if not 20 <= len(previous.text) <= 180 or "我" not in previous.text or "我" not in quote.text:
        return False
    if MONOLOGUE_BREAK.search(previous.text) or MONOLOGUE_BREAK.search(quote.text):
        return False
    return any(phrase in previous.text for phrase in REPEATED_PHRASE.findall(quote.text))


def resolve_names(labels, candidates, mentions, vocatives, bare, direct):
    # Reinforce proper nouns seen with several actions outside of dialogue.
    for name, freq in mentions.items():
        if (
            len(name) <= 7
            and freq >= 2
            and not NOT_NAME.match(name)
            and name not in DISCOURSE
            and (plausible_name(name) or name.startswith("莫"))
            and (vocatives[name] or freq >= 5)
        ):
            candidates.setdefault(name, 0)
    for name, count in bare.items():
        if count >= 1 and (mentions[name] or vocatives[name] or GENERIC.fullmatch(name)):
            candidates[name] += count
    names = set(labels)
    if sum(labels.values()) > max(30, sum(candidates.values())):
        return names, {}, {}
    words = common_words(candidates) if candidates else set()
    for name, count in candidates.most_common():
        if GENERIC.fullmatch(name):
            names.add(name)
            continue
        if name.endswith("头") and not (mentions[name] or vocatives[name]) and count < 2:
            continue
        if name in DISCOURSE or name.startswith(LEADING_ACTIONS) or FRAGMENT.search(name):
            continue
        if "·" not in name and ("的" in name or "了" in name or "自己" in name or name.endswith(ACTION_END)):
            continue
        if TITLE.search(name) and len(name) <= 6 and "的" not in name:
            names.add(name)
        elif (
            name in words
            and not (vocatives[name] and mentions[name])
            and not (name[0] in SURNAMES and direct[name] and mentions[name])
        ):
            continue
        elif TRANSCRIPT.fullmatch(name) and (count > 1 or direct[name]):
            names.add(name)
        elif (name[0] in SURNAMES and len(name) <= 3 and mentions[name] >= 1 and count) or (
            len(name) <= 5 and vocatives[name] and mentions[name]
        ):
            names.add(name)
        elif direct[name] and (
            mentions[name]
            or vocatives[name]
            or (len(name) <= 3 and name[0] in SURNAMES)
            or (len(name) <= 3 and direct[name] >= 2)
        ):
            names.add(name)
        elif count >= 2 and vocatives[name] and len(name) <= 5:
            names.add(name)
        elif (
            mentions[name] and (count >= 2 or mentions[name] >= 5 or vocatives[name] or (count and mentions[name] >= 2))
        ) or (vocatives[name] >= 2 and count):
            names.add(name)
    # Repeated action fragments attached to a known speaker are not new people.
    names = {
        name
        for name in names
        if name in labels
        or not any(
            name[:n] in names
            and not GENERIC.fullmatch(name)
            and not (direct[name] and mentions[name] and GENERIC.fullmatch(name[:n]))
            and candidates[name[:n]] > candidates[name] * 2
            and (not vocatives[name] or name[n:] in {"大", "头", "笑", "问", "说", "低", "微"})
            and not (mentions[name] and direct[name] and len(name) <= 3)
            for n in range(2, len(name))
            if "·" not in name or "·" in name[:n]
        )
    }
    # Short and full forms can only be merged when the full name is unique.
    aliases = defaultdict(set)
    for name in names:
        if "·" in name:
            aliases[name.split("·")[0]].add(name)
    by_short = {}
    for short, forms in aliases.items():
        if len(forms) == 1 and short not in labels and short in names:
            full = next(iter(forms))
            if candidates[short] > candidates[full]:
                by_short[full] = short
            else:
                by_short[short] = full
    # A one-character given name needs an unambiguous full form and a cue.
    singles = {n: next(iter(forms)) for n, forms in aliases.items() if len(n) == 1 and len(forms) == 1}
    for n in names - labels.keys():
        title = TITLE.search(n)
        if (
            title
            and title.start() >= 2
            and n[: title.start()] in names
            and not GENERIC.fullmatch(n)
            and not GENERIC.fullmatch(n[: title.start()])
        ):
            by_short[n] = n[: title.start()]
    return names, by_short, singles


def dialogue(chapters, cancel=None, *, selected=None):
    """Resolve the entire book, returning only the selected chapters and cast.

    A character speaking in two chapters never qualifies for a shared voice.
    For a character speaking in just one, selecting that chapter necessarily
    includes their entire line count.
    """
    turns = []
    labels = Counter()
    candidates = Counter()
    mentions = Counter()
    vocatives = Counter()
    direct = Counter()
    bare = Counter()
    for chapter in chapters:
        check_cancelled(cancel)
        mentions.update(MENTION.findall(chapter.content))
        vocatives.update(re.findall(r"[“「]([一-龥·.]{2,12})[，！？]", chapter.content))
        paras = [p.strip() for p in chapter.content.splitlines() if p.strip()]
        rows = []
        closing = None
        for index, para in enumerate(paras):
            # Carry an interrupted quotation over the paragraph boundary only
            # when a closing mark actually precedes the next opening mark.
            if closing:
                end = para.find(closing)
                if end > 0 and not any(c in para[:end] for c in "“「"):
                    rows.append((Quote(para[:end], index, (0, end + 1), method="continued"), "", "", False))
                closing = None
            if label := LABEL.match(para):
                name = normalize(label[1]).removeprefix("短片中")
                # Keep an explicit reporting clause as narration, even without
                # quotation marks. Interview labels below have no spoken lead-in.
                if label[2][0] not in '“「"' and (speaker := subject(label[1])):
                    clause = speaker_clause(label[1])
                    if direct_speech(clause[len(speaker):]):
                        candidates[speaker] += 1
                        direct[speaker] += 1
                        rows.append((Quote(label[2], index, label.span(2)), speaker, clause, True))
                        continue
                if (
                    TRANSCRIPT.fullmatch(name)
                    and not name.startswith(("我", "你", "想", "这", "致", "引用", "再看"))
                    and not name.endswith(("道", "回答", "问", "笑", "说", "业务", "曾言", "写道", "名言", "有关", "同理"))
                ) or (name != NARRATOR and GROUP.fullmatch(name)):
                    labels[name] += 1
                    rows.append((Quote(label[2], index, (0, len(para)), method="label"), name, "", True))
                    continue
                if (
                    label[2][0] not in '“「"'
                    and len(name) <= 6
                    and (GENERIC.fullmatch(name) or (not NOT_NAME.match(name) and plausible_name(name)))
                ):
                    bare[name] += 1
                    rows.append((Quote(label[2], index, (0, len(para)), method="candidate"), name, "", True))
                    continue
            if not any(mark in para for mark in ("“", "「", '"')):
                continue
            for match in QUOTES.finditer(para):
                value = match[match.lastindex]
                # Keep inline terms (e.g. 他提到“利率”的变化) in the narration.
                if (
                    match.start()
                    and para[match.start() - 1] not in "：:，,！？。；… ”」"
                    and not re.search(r"[！？，。…?!]", value)
                ):
                    continue
                q = Quote(value, index, match.span())
                if match[0][-1] not in '”」"':
                    closing = "”" if match[0][0] == "“" else "」"
                hint, front = context(paras, index, match)
                name = evidence(hint)
                if front and GENERIC.fullmatch(hint):
                    name = hint
                if front and re.fullmatch(r"[一-龥]{2,5}", hint) and not NOT_NAME.match(hint):
                    bare[hint] += 1
                if name:
                    candidates[name] += 1
                    clauses = map(speaker_clause, BREAK.split(hint))
                    if any(direct_speech(part[len(name) :]) for part in clauses if part.startswith(name)):
                        direct[name] += 1
                rows.append((q, name, hint, front))
        turns.append((paras, rows))
    names, by_short, singles = resolve_names(labels, candidates, mentions, vocatives, bare, direct)
    # Look up only known heads while resolving turns.
    max_width = min(24, max(map(len, names), default=2))
    result = []
    contexts = defaultdict(list)
    counts = Counter()
    samples = defaultdict(list)
    signed_samples = defaultdict(list)
    appearances = defaultdict(set)
    for chapter, (paras, rows) in zip(chapters, turns, strict=True):
        check_cancelled(cancel)
        included = selected is None or chapter.number in selected
        quotes = []
        previous = None
        for pos, (q, name, hint, front) in enumerate(rows):
            if q.method == "candidate" and name not in names:
                continue
            quotes.append(q)
            if not q.method and SFX_RE.fullmatch(q.text):
                q.kind = "sfx"
                continue
            if q.method == "continued":
                name = previous.speaker if previous else None
            elif name not in labels:
                # Prefer a well-attested shorter subject over a name glued to an action.
                for part in reversed(BREAK.split(hint)[-3:]):
                    head = normalize(PREFIX.sub("", part, count=1))
                    known = next((head[:n] for n in range(min(max_width, len(head)), 1, -1) if head[:n] in names), None)
                    if head[:1] in singles and (ACTION.match(head, 1) or SAY.match(head, 1)):
                        name = singles[head[0]]
                        break
                    if known and head[len(known) :].startswith(("上站", "上有", "里有", "中的", "旁的", "里的", "前的")):
                        continue
                    if known and name not in names:
                        name = known
                        break
                if name not in names:
                    name = None
                    if previous and q.para_idx <= previous.para_idx + 2 and CONTINUE.match(hint):
                        name = previous.speaker
                if (
                    name
                    and not front
                    and not direct_speech(hint[len(name) :])
                    and q.text.startswith((name + "，", name + "！", name + "？"))
                ):
                    name = None
                if not name and not hint and not q.method:
                    if pos + 1 < len(rows):
                        name, hint = detached_speech(paras, q, rows[pos + 1], names)
                    if not name and continues_account(paras, previous, q):
                        name = previous.speaker
            if name:
                name = by_short.get(name, name)
                q.speaker = name
                appearances[name].add(chapter.number)
                if not included:
                    previous = q
                    continue
                q.state = Attributor.detect_state(paras, q, hint)
                counts[name] += 1
                target = (
                    signed_samples
                    if q.method == "label" or (hint.startswith(name) and direct_speech(hint[len(name) :]))
                    else samples
                )
                if len(target[name]) < 2:
                    target[name].append([chapter.title, q.text[:120]])
                if len(contexts[name]) < 32:
                    contexts[name].append(hint[:96] or name)
            previous = q
        if included:
            result.append(quotes)
    for name, lines in signed_samples.items():
        samples[name] = (lines + samples[name])[:2]
    return result, counts, appearances, samples, contexts


# Keep a distinct script role even when a minor part shares a casting preset.
# Users can change a single role later without changing its peers or the dialogue.
PRESETS = {
    ("男", "童年"): ("小男孩", "Yunxia", "Mochi"),
    ("女", "童年"): ("小女孩", "Xiaoyi", "Bella"),
    ("男", "少年"): ("少年", "Yunxia", "Mochi"),
    ("女", "少年"): ("少女", "Xiaoyi", "Bella"),
    ("男", "青年"): ("青年男子", "Yunxi", "Andre"),
    ("女", "青年"): ("青年女子", "Xiaoyi", "Serena"),
    ("男", "中年"): ("中年男子", "Yunyang", "Neil"),
    ("女", "中年"): ("中年女子", "Xiaoxiao", "Katerina"),
    ("男", "老年"): ("老年男子", "Yunjian", "Arthur"),
    ("女", "老年"): ("老妇人", "Xiaoxiao", "Katerina"),
}


def cast_roles(counts, appearances, contexts):
    characters = [
        ScriptCharacter(
            name=NARRATOR,
            position=NARRATOR,
            gender="男",
            age_group="中年",
            region="中原",
            voice_description="沉稳、清晰",
            speed="x1.0",
        )
    ]
    for name, count in counts.most_common():
        text = "\n".join(contexts[name])
        profile = build_profiles(text, {name})[name]
        gender = {"male": "男", "female": "女"}.get(profile.gender, "未知")
        age = profile.age_stage
        # A role may already be a description instead of a proper name.
        for (g, a), (label, _, _) in PRESETS.items():
            if name == label or re.search(re.escape(label) + r"(?:名叫|叫做)?" + re.escape(name), text):
                gender, age = g, a
                break
        role = enrich_character(
            ScriptCharacter(name=name, gender=gender, age_group=age, voice_description="、".join(profile.voice_desc)), text
        )
        preset = PRESETS.get((gender, age))
        if age == "青年" and not re.search(r"青年|年轻|小伙|姑娘|\d+岁", text):
            preset = None
        if preset and count <= 3 and len(appearances[name]) == 1:
            label, edge, qwen = preset
            role.voice_overrides = {"edgetts": f"zh-CN-{edge}Neural", "qwen3tts": qwen}
            role.voice_description = "共用音色 · " + label
        characters.append(role)
    return characters


def inspect_book(source, output, chapters=None, cancel=None, attempt=None):
    from .tool_pipeline import _detect_protagonists, _segments_from_quotes

    check_cancelled(cancel)
    output.parent.mkdir(parents=True, exist_ok=True)
    book = clean_book(read_book(source))
    chosen = selected_chapters(book.chapters, parse_chapter_selection(chapters, len(book.chapters)))
    quotes, counts, appearances, samples, contexts = dialogue(book.chapters, cancel, selected={c.number for c in chosen})
    characters = cast_roles(counts, appearances, contexts)
    check_cancelled(cancel)
    script_chapters = []
    for chapter, rows in zip(chosen, quotes, strict=True):
        check_cancelled(cancel)
        script_chapters.append(
            ScriptChapter(
                chapter.number, chapter.title, _segments_from_quotes(chapter, rows), chapter.volume, chapter.source_key
            )
        )
    _detect_protagonists(characters[1:], script_chapters)
    if attempt and cancel:
        for chapter, rows in zip(chosen, quotes, strict=True):
            spoken = {row.para_idx for row in rows}
            for i, line in enumerate(filter(None, map(str.strip, chapter.content.splitlines()))):
                if i not in spoken and len(line) > 8:
                    samples[NARRATOR].append([chapter.title, line[:120]])
                    break
            if len(samples[NARRATOR]) == 2:
                break
        payload = {
            "layout_version": 2,
            "language": book.language,
            "attempt_id": attempt,
            "chapter_count": len(chosen),
            "characters": [asdict(role) for role in characters],
            "samples": samples,
        }
        partial = cancel.with_name("casting.tmp")
        partial.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        partial.replace(cancel.with_name("casting.json"))

    cover = ""
    if book.cover_data:
        cover = f"{output.stem}.cover{book.cover_suffix}"
        (output.parent / cover).write_bytes(book.cover_data)
    script = VoicebookScript(
        title=book.title,
        description=book.description or "多角色有声书配音脚本",
        author=book.author,
        language=book.language,
        source=book.source,
        cover=cover,
        protagonist_voices=DEFAULT_PROTAGONISTS,
        characters=characters,
        chapters=script_chapters,
        extra_meta={"解析警告": book.warnings} if book.warnings else {},
    )
    prepare_new_script(script, book.quality_report)
    check_cancelled(cancel)
    write_voicebook_script(script, output)
    return script
