import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from book2audio.attribution import Quote
from book2audio.casting import CharacterProfile
from book2audio.parser import Chapter
from book2audio.pipeline import run_from_script
from book2audio.script import (
    ScriptChapter,
    ScriptCharacter,
    ScriptSegment,
    VoicebookScript,
    format_segment_line,
    normalize_prompt,
    parse_script,
    parse_segment_line,
    parse_voicebook_script,
    script_version,
    write_script,
    role_label,
    write_voicebook_script,
)


class VoicebookScriptTests(unittest.TestCase):
    def test_role_output_uses_only_catalog_labels(self):
        for label in ("男", "女", "中性", "未知"):
            self.assertEqual(label, role_label(label))
        for label in ("male", "female", "unknown"):
            self.assertEqual(label, role_label(label, legacy=True))
        self.assertEqual("未知", role_label("unexpected\nvalue"))
        self.assertEqual("unknown", role_label("unexpected", legacy=True))

    def test_chinese_front_matter_and_role_table_round_trip(self):
        value = VoicebookScript(
            title="凡人修仙传",
            author="忘语",
            source="book.epub",
            cover="book.cover.jpg",
            protagonist_voices={"qwen3tts": {"男": "Andre", "女": "Serena"}},
            characters=[
                ScriptCharacter("旁白", "旁白", gender="男", age_group="中年", speed="x1.0"),
                ScriptCharacter("韩立", "主角", "人类", "男", "青年", "山区", "低沉、克制", "x1.05", {"qwen3tts": "Andre"}),
                ScriptCharacter("机械守卫", "配角", "机器人", "中性", "未知", "未知", "冷硬", "x0.9"),
            ],
            chapters=[ScriptChapter(1, "第一章", [ScriptSegment("旁白", "夜深了。"), ScriptSegment("韩立@低语", "走吧。"), ScriptSegment("?", "谁？")])],
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "book.script"
            write_voicebook_script(value, path)
            parsed = parse_voicebook_script(path)
            raw = path.read_text(encoding="utf-8")

        self.assertTrue(raw.startswith("---\nschema: voicebook-script\nversion: 2\n"))
        self.assertIn("## 章节 0001 | 第一章", raw)
        self.assertIn("[@旁白] 夜深了。\n[@韩立][低语] 走吧。\n[@?] 谁？", raw)
        self.assertNotIn("朗读提示词", raw)
        self.assertFalse(any(line.endswith((" ", "\t")) for line in raw.splitlines()))
        self.assertEqual(value, parsed)

    def test_prompts_round_trip_without_changing_the_role_table_or_dialogue(self):
        value = VoicebookScript(
            "试读",
            characters=[ScriptCharacter("旁白", prompt="平静叙述"), ScriptCharacter("杨间", voice_description="青年")],
            chapters=[
                ScriptChapter(7, "试读", [
                    ScriptSegment("旁白", "杨间惊讶地说："),
                    ScriptSegment("杨间@惊讶", "下雪了。", prompt="低声说 | 别喊"),
                ]),
            ],
            prompt="慢速朗读。\n---\n注意停顿。",
            extra_meta={"自定义": 3},
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "book.script"
            write_voicebook_script(value, path)
            self.assertEqual(value, parse_voicebook_script(path))
            raw = path.read_text(encoding="utf-8")
            self.assertIn("[@杨间][惊讶] 下雪了。", raw)
            self.assertNotIn("低声说", raw.split("## 角色表")[1])
            for change in ("0: 低声说", "3: 低声说", "2: 17"):
                path.write_text(raw.replace("2: 低声说 | 别喊", change), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "提示词"):
                    parse_voicebook_script(path)

    def test_role_prefix_preserves_inline_cues_and_ages(self):
        cases = [
            ("[@杨间][抽泣] 你回来了。[叹气]真好。", "杨间", "[抽泣] 你回来了。[叹气]真好。"),
            ("[@杨间][惊讶][吸气]你回来了？", "杨间@惊讶", "[吸气]你回来了？"),
            ("[@杨间@老年][惊讶] 你回来了？", "杨间@老年", "[惊讶] 你回来了？"),
            ("[@杨间] [惊讶] 这是手动标签。", "杨间", "[惊讶] 这是手动标签。"),
            ("[@音][抽泣]", "音", "[抽泣]"),
            ("[@?] 谁？", "?", "谁？"),
            ("[@旁白] 请看[图 1]和[脚注]。", "旁白", "请看[图 1]和[脚注]。"),
            (r"[@旁白] \[惊讶\] 和 \[@杨间]", "旁白", r"\[惊讶\] 和 \[@杨间]"),
        ]
        for line, tag, text in cases:
            with self.subTest(line=line):
                self.assertEqual((tag, text), parse_segment_line(line))
                self.assertEqual(line, format_segment_line(tag, text))
        self.assertEqual(("杨间@惊讶", "你好。"), parse_segment_line("[@杨间][惊讶]你好。"))

    def test_requires_one_explicit_role_in_v2(self):
        for bad in (
            "[惊讶] 你好。", "[旁白] 你好。", "[@] 你好。", "[@ ] 你好。", "[@杨间@] 你好。",
            "[@@杨间] 你好。", "[@杨间] 你好。[@张伟] 你好。", r"[@旁白] \\[@杨间] 你好。",
            "[@杨间]", "[@杨间][惊讶]", "[@杨间|张伟] 你好。",
        ):
            with self.subTest(line=bad), self.assertRaises(ValueError):
                parse_segment_line(bad)
        with self.assertRaises(ValueError):
            format_segment_line("旁白", "第一句。[@杨间] 第二句。")
        with self.assertRaises(ValueError):
            parse_segment_line("[@杨间] 你好。", 1)

    def test_v1_upgrade_protects_old_text_and_locators(self):
        old = """---
格式: voicebook-script
版本: 1
书名: 测试
定位文件: old.json
---
## 角色表
杨间 | 主角 | 人类 | 男 | 青年 | | | 自动 |
## 章节 0001 | 开始
[杨间@惊讶] 屏幕上有[抽泣]、[注3]和[@杨间]。
[杨间@老年] 好久不见。
"""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "book.script"
            path.write_text(old, encoding="utf-8")
            digest = hashlib.sha256("杨间@惊讶\0屏幕上有[抽泣]、[注3]和[@杨间]。".encode()).hexdigest()
            payload = {
                "format": "voicebook-locators", "version": 1,
                "segments": [{
                    "chapter_number": 1, "segment_sha256": digest, "occurrence": 0, "locator": {"start_char": 8},
                }],
            }
            (path.parent / "old.json").write_text(json.dumps(payload), encoding="utf-8")
            script = parse_voicebook_script(path)
            self.assertEqual(script.chapters[0].segments[0].locator, {"start_char": 8})
            self.assertEqual(path.read_text(encoding="utf-8"), old)
            write_voicebook_script(script, path)
            updated = path.read_text(encoding="utf-8")
            self.assertIn(r"[@杨间][惊讶] 屏幕上有\[抽泣]、[注3]和\[@杨间]。", updated)
            self.assertIn("[@杨间@老年] 好久不见。", updated)
            self.assertEqual(parse_voicebook_script(path), script)
            path.write_text(updated.replace("version: 2", "version: 3"), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "版本"):
                parse_voicebook_script(path)

    def test_script_version_only_reads_the_header(self):
        self.assertEqual(script_version("## 角色表\n## 章节 0001 | 第一章\n[旁白] 版本: 2"), 1)
        self.assertEqual(script_version("---\nname: 简版\n---\n正文"), 1)
        self.assertEqual(script_version("\ufeff---\r\nschema: voicebook-script\r\nversion: 2\r\n---\r\n版本: 1"), 2)
        self.assertEqual(script_version("---\n格式: voicebook-script\n版本: 1\n---\n未编辑完成"), 1)
        for invalid in ("true", "1.0", "'2'", "3", ""):
            with self.subTest(version=invalid), self.assertRaisesRegex(ValueError, "版本"):
                script_version(f"---\nschema: voicebook-script\nversion: {invalid}\n---")

    def test_header_is_canonical_and_rejects_conflicts(self):
        value = VoicebookScript(
            "原书名",
            chapters=[ScriptChapter(1, "开篇", [ScriptSegment("旁白", "夜深了。")])],
            extra_meta={"格式": "旧", "版本": 1, "schema": "bad", "version": 9, "书名": "覆盖", "备注": "保留"},
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "book.script"
            write_voicebook_script(value, path)
            raw = path.read_text(encoding="utf-8")
            self.assertTrue(raw.startswith("---\nschema: voicebook-script\nversion: 2\n书名: 原书名\n"))
            self.assertNotIn("格式:", raw)
            self.assertNotIn("版本:", raw)
            self.assertEqual({"备注": "保留"}, parse_voicebook_script(path).extra_meta)
            for duplicate in ("schema: other", "version: 2", "版本: 1", "格式: voicebook-script", "'version': 1"):
                with self.subTest(key=duplicate), self.assertRaisesRegex(ValueError, "重复"):
                    path.write_text(raw.replace("version: 2", f"version: 2\n{duplicate}"), encoding="utf-8")
                    parse_voicebook_script(path)
            with self.assertRaisesRegex(ValueError, "格式"):
                script_version("---\nschema: another-script\nversion: 2\n---")

    def test_legacy_pipeline_writes_role_prefix_and_synthesizes_only_spoken_words(self):
        chapter = Chapter(1, "第一章", "风停了。杨间说：“走吧。”")
        quote = Quote("走吧。", 0, (8, 13), speaker="杨间", state="低语")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "book.script"
            write_script("测试", [chapter], {1: [quote]}, {"杨间": CharacterProfile("杨间")}, {}, path)
            raw = path.read_text(encoding="utf-8")
            self.assertIn("[@旁白] 风停了。杨间说：\n[@杨间][低语] 走吧。", raw)
            path.write_text(raw + "\n[@杨间][抽泣] 等我。[叹气]\n[杨间] 旧稿[惊讶]。\n旧旁白。", encoding="utf-8")
            _, chapters = parse_script(path)
            self.assertEqual(chapters[0][1][1], ("杨间@低语", "走吧。"))
            self.assertEqual(chapters[0][1][-1], ("旁白", "旧旁白。"))
            with patch("book2audio.pipeline._synthesize") as synthesize:
                run_from_script(path, Path(directory) / "test.mp4")
            spoken = "".join(text for text, _ in synthesize.call_args.args[0][1])
            self.assertIn("等我。", spoken)
            self.assertIn("旧稿[惊讶]。", spoken)
            self.assertNotIn("[抽泣]", spoken)
            self.assertNotIn("[叹气]", spoken)

    def test_prompt_limits_count_unicode_characters(self):
        self.assertEqual(normalize_prompt("  \n "), "")
        self.assertEqual(normalize_prompt("  " + "🎧" * 500), "🎧" * 500)
        for invalid in (None, 12, [], "🎧" * 501):
            with self.assertRaisesRegex(ValueError, "提示词"):
                normalize_prompt(invalid)

    def test_rejects_unknown_role_and_invalid_speed(self):
        raw = """---
格式: voicebook-script
版本: 1
书名: 测试
---
## 角色表
# 角色 | 定位 | 类型 | 性别 | 年龄段 | 地域 | 音色描述 | 语速 | 音色覆盖
旁白 | 旁白 | 人类 | 男 | 中年 | 中原 | 沉稳 | x1.0 |
## 章节 0001 | 开始
[不存在] 你好
"""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "book.script"
            path.write_text(raw, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "不存在"):
                parse_voicebook_script(path)

    def test_locator_sidecar_round_trip_uses_text_fingerprint(self):
        locator = {
            "type": "epub-dom-text",
            "href": "OPS/ch1.xhtml",
            "element_id": "p1",
            "dom_path": "html[1]/body[1]/p[1]",
            "start_char": 0,
            "end_char": 4,
        }
        value = VoicebookScript(
            title="定位测试",
            characters=[ScriptCharacter("旁白", "旁白", gender="男")],
            chapters=[
                ScriptChapter(
                    1,
                    "开始",
                    [ScriptSegment("旁白", "天亮了。"), ScriptSegment("旁白", "天亮了。", locator)],
                    source_key="OPS/ch1.xhtml#start",
                )
            ],
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "book.script"
            write_voicebook_script(value, path)
            parsed = parse_voicebook_script(path)

            self.assertTrue((Path(directory) / "book.script.locators.json").is_file())
            self.assertIsNone(parsed.chapters[0].segments[0].locator)
            self.assertEqual(locator, parsed.chapters[0].segments[1].locator)
            self.assertEqual("OPS/ch1.xhtml#start", parsed.chapters[0].source_key)


if __name__ == "__main__":
    unittest.main()
