# voicebook-tool

把 EPUB/TXT 小说识别成可编辑的多角色配音脚本，并输出分章节 MP3。默认使用 `edgetts`，也可显式选择 qwen3ttsai.com 的 `qwen3tts`。

## 来源与维护

本目录来自 [talebook/voicebook 的 215739b3](https://github.com/talebook/voicebook/tree/215739b3badf840e272f3731c3b7414eb438a3c9)，作者 Rex。此版本保留包名、命令和[生成进度协议](docs/progress-v2.md)。后续代码和测试在 Talebook 仓库一同维护。原版本未声明独立许可，此次迁入不额外授予第三方资源的使用权。

在仓库根目录运行 `cd voicebook` 后执行下列命令。无需安装 Talebook 或 Calibre。默认的 `inspect` 和工作室使用同一套章节整理、角色及共用音色规则。选用本地 CSI 模型时使用模型归属流程。
运行 `voicebook-tool voices --engine edgetts --all-languages --format json` 可查看包含手动音色的完整目录。

## 安装

需要 Python 3.11+、[uv](https://docs.astral.sh/uv/) 和 `ffmpeg`：

```bash
uv sync
uv run voicebook-tool --help
```

也可以安装为独立命令：

```bash
uv tool install .
voicebook-tool --version
```

运行 `uv run --with pytest python -m pytest tests` 验证引擎。四本书的人工参考和评测脚本支持离线测试，原始书稿由测试者自行提供。
运行 `uv run python -m scripts.benchmark_audiobook_roles --book-dir /path/to/epubs` 生成本地报告。

## 使用

先识别、人工检查脚本，再生成音频：

```bash
voicebook-tool inspect book.epub -o book.script
voicebook-tool generate book.script -o output/
```

或一步完成：

```bash
voicebook-tool convert book.txt -o output/
```

常用选项：

```bash
# 显式使用 Qwen3TTS
voicebook-tool generate book.script -o output/ --engine qwen3tts

# 只生成第 1、3、8 至 12 章
voicebook-tool generate book.script -o output/ --chapters 1,3,8-12

# 同时生成全书合并 MP3
voicebook-tool generate book.script -o output/ --combine

# 忽略增量缓存，重新合成
voicebook-tool generate book.script -o output/ --force

# 显式下载约 650 MB 的可选 CSI 说话人识别模型
voicebook-tool models download csi
```

`convert` 会在输出目录保留 `book.script`。默认恢复 `.voicebook/cache/` 中已完成的片段；修改一句对白后，只重新生成受影响的片段。任一引擎失败时命令都会明确报错，不会静默切换到另一引擎。

> 隐私提示：`qwen3tts` 和 `edgetts` 都是云端服务，生成时会把所选章节正文发送给对应第三方 TTS 服务。

## 单本并发与真实进度

同一章的语音片段可并发生成，结果按原章节和片段顺序合成。`--concurrency` 配置本次单本请求上限（1–32），
默认 Edge 为 1、Qwen 为 2；设为 1 可使用串行路径。Edge 多本、文本块与重试共享连接上限、5 秒启动间隔和冷却预算；其他引擎的总配额由宿主控制。
首个未缓存片段先探测服务，成功后再并发；瞬时错误默认额外重试 2 次，可用 `--max-retries 0` 关闭。

```bash
voicebook-tool generate book.script -o output/ --engine qwen3tts --concurrency 3 --resume \
  --progress-format jsonl --progress-version 2 --task-id book-job-123 \
  --cancel-file output/cancel
```

JSONL 在片段真正完成时立即上报，包含阶段、整本绝对工作量、活动请求、失败/重试/取消及更新时间。
一单位为一个章节标题或可朗读正文逻辑片段；片段比例表示工作量，不表示耗时。
音频合成、时间轴和 manifest 写入成功后才报告完成。最新事件同时原子保存到
`output/.voicebook/progress.v2.json`，human 模式也保存；每次调用默认产生新 `attempt_id`。
Edge 共享预算使用 `--edge-budget-path` 或 `VOICEBOOK_EDGE_BUDGET` 指定同一个 SQLite 文件；多 worker 必须共用文件和配置。
默认额外重试 2 次、累计退避/冷却等待预算 300 秒；有效 Retry-After 支持秒数及 HTTP 日期，等待不截短。
`rate_queued`、`rate_limit_retry`、`cooling_down` 带原因和计划请求时间；这些默认值不是官方配额或封禁时长。
创建 cancel-file 会停止提交新片段，正在执行的语音调用在返回或超时后停止后续文本块；重试前移除旧取消文件。

默认 JSONL schema 仍为 v1，新增字段和事件可被旧消费者忽略。宿主接入、尝试去重、完成条件与旧版本回退见
[进度契约](docs/progress-v2.md)。离线对照与事件演示可运行：

```bash
uv run python -m unittest discover -s tests -p 'test_*.py'
uv run python tests/concurrency_20261003/run_evaluation.py
```

评测仅使用本地模拟引擎和 ffmpeg；[报告](tests/concurrency_20261003/report.html) 展示串行、并发、限流重试、取消、失败和恢复。

## 音色试听

```bash
voicebook-tool voices --engine edgetts
voicebook-tool voices --format json --include-paths
```

安装包内预置 8 个 EdgeTTS 中文音色的试听 MP3，每个音频依次覆盖旁白、日常、喜悦、愤怒、悲伤、恐惧、低语、急切、威严和温柔 10 种场景。Qwen 目录仍会完整列出 49 个音色，但只有真实生成成功的资产才会标记为可试听；服务失败时不会用其他引擎冒充。

## book.script

文件从 YAML 头开始。前两个字段 `schema` 和 `version` 标明剧本格式与版本，随后是书籍信息、朗读提示词、角色表和各章正文。

```text
---
schema: voicebook-script
version: 2
书名: 凡人修仙传
简介: 多角色有声书配音脚本
作者: 忘语
语言: zh-CN
来源: book.epub
主角音:
  qwen3tts:
    男: Andre
    女: Serena
朗读提示词:
  项目: 保持自然语速，注意停顿。
  角色:
    韩立: 语气沉稳克制。
  段落:
    1:
      2: 放轻声音，略带疑惑。
---

## 角色表
# 角色 | 定位 | 类型 | 性别 | 年龄段 | 地域 | 音色描述 | 语速 | 音色覆盖
旁白 | 旁白 | 人类 | 男 | 中年 | 中原 | 沉稳、清晰 | x1.0 |
韩立 | 主角 | 人类 | 男 | 青年 | 山区 | 低沉、克制 | x1.05 |
机械守卫 | 配角 | 机器人 | 中性 | 未知 | 未知 | 冷硬、短促 | x0.9 |

## 章节 0001 | 第一章 山边小村

[@旁白] 二愣子睁大了双眼。
[@韩立] 这里是什么地方？
[@韩立][低语] 先别出声。
[@?] 外面有人吗？
[@音] 砰！
[@韩立][抽泣] 我以为……[吸气]你再也回不来了。
[@韩立@老年][叹气] 一晃就是几十年了。
```

每行开头用 `[@角色名]` 指定一位说话人。角色名取自角色表，`[@旁白]` 为叙述，`[@?]` 为待确认的对白，`[@音]` 为拟声。角色名后的第二个 `@` 可指定年龄变体，如 `[@韩立@老年]`。

普通方括号留给语音模型。情绪和表达标签控制后续台词，`[抽泣]`、`[叹气]` 等人声标签在指定位置插入声音。只识别[内置清单](src/book2audio/inline_tags.json)中的中英文标签和别名。`[图1]` 等普通引用保留原文。要把标签写成字面文字，请在左括号前加反斜杠，如 `\[抽泣]`、`\[@韩立]`。字面反斜杠写成 `\\`。导入原书时会自动保护这些字面内容。

生成命令仍可读取 v1 的 `格式`、`版本`、`[韩立]` 和 `[韩立@低语]`。只读旧稿不会重写文件。重新导出时写为 v2，并保留旧稿中的字面括号、段落定位及提示词。新稿只写一次格式和版本，避免同时声明中英文字段。

语速写成 `自动` 或 `x0.75`～`x1.5`。音色可按引擎覆盖，例如 `qwen3tts=Arthur; edgetts=zh-CN-YunyangNeural`。

## 中文对白标注

默认的 `inspect` 结合引语前后的署名和动作判断说话人。独立的短命令可从下一段明确的下令者找回归属，连续自述可凭重复的第一人称叙述衔接。归属不明时保留 `[@?]`，仍可识别语气。

新建剧本时优先看说话人本人的表情和说话方式，再看台词中的命令、安抚、追问等线索。明确的疑问表达可提示疑惑，普通寒暄不会单凭问号添加语气，“笑着道”不直接判为喜悦。语气可在句中转折处切换，缺少线索的地方不补标签。原文用词、标点和定位保持不变，`generate` 不会重新标注已有剧本。

例如林远说的“别动！谁让你进来的？”在剧本里写作 `[@林远][命令]别动！[疑惑]谁让你进来的？`。

### 离线评测

按原书顺序把人工抽样保存为 `gold.json` 。`number` 取剧本章号，`text` 取整条引语，`tone` 留空表示中性，`role` 留空表示不评角色。

```json
[
  {"book":"夜访","number":1,"text":"别动！谁让你进来的？","role":"林远","tone":"命令"},
  {"book":"夜访","number":1,"text":"我不知道。","role":"","tone":""}
]
```

```bash
uv run python -m scripts.benchmark_delivery --reference gold.json --script book.script --book 夜访
```

工具按章节和原文顺序对齐，允许一条引语跨多个片段。只比较抽样引语开头是否需要标签（`presence` ）、首个语气标签是否准确（`tone` ）和说话人是否匹配（`role` ），分别输出精确率、召回率、F1 和覆盖率。错类同时计一次 FP 和一次 FN。覆盖率是有预测的样本占比。重复短句无法唯一对齐时计入 `unaligned`，与缺失引语同样处理。未对齐的正例计 FN，未对齐的中性样本单列为 `unaligned_neutral`，保留在 `total` 中，排除在语气评分和覆盖率之外。只有对齐且双方均未标注的中性样本计 TN。

## 自动选角

- Qwen 目录包含 27 个普通中文、10 个方言、12 个海外音色。
- 角色按定位、类型、性别、年龄、长期地域和声音描述匹配音色。
- 非人类角色进入方言音色池；人类有长期地域证据时优先匹配对应方言。
- 海外音色只有通过中文可懂度门禁后才能自动使用。
- 男/女主角音分别保留，不会分给其他角色；没有对应主角时保持不用。
- 连续发言的不同角色不能同音；同一角色跨章节保持同音，明确年龄变化时允许换音。

标题后留白 900ms，逻辑片段间留白 250ms，章尾留白 700ms；长文本 API 切块之间不额外加停顿。Qwen WAV 会进行边缘平滑，避免片段衔接爆音。

## 目录

```text
src/book2audio/   CLI、书籍解析、脚本、选角、TTS 与音频流水线
tests/            单元与离线端到端测试
```

## GPT 和豆包配音

独立运行 CLI 时，在本地安全设置对应环境变量。工作室使用「系统设置 → 有声书」中的管理员密钥。请勿把密钥写进剧本或命令参数。

| 引擎参数 | 模型与接口 | 命令行环境变量 |
| --- | --- | --- |
| `--engine openai` | OpenAI Realtime，gpt-realtime-2.1-mini | `VOICEBOOK_OPENAI_API_KEY` |
| `--engine doubao` | 豆包语音合成 2.0，新版控制台 API Key | `VOICEBOOK_DOUBAO_API_KEY` |
| `--engine doubao3` | 豆包语音合成 3.0，支持原生行内标签 | `VOICEBOOK_DOUBAO_API_KEY` |

用 `voicebook-tool voices --engine doubao3` 列出豆包 3.0 的音色，用 `voicebook-tool generate book.script -o output/ --engine doubao3` 合成。切换到豆包 2.0 或 GPT 时把引擎名改成 `doubao` 或 `openai`。各引擎分别选用自己的音色。服务商会收到朗读文本和生效的朗读提示词，并可能收取费用。角色表的音色描述只用于选角。生成式语音可能改动原文，发布前请抽听核对。

### 朗读提示词（Prompt）

紧贴角色的惊讶、虚弱、愤怒、冷淡、低语、悲伤、急切、喜悦、恐惧和疑惑这十种标签表示段落的起始语气，如 `[@杨间][惊讶] 下雪了。`。若要把它们作为行内指令保留，在角色后留一个空格，如 `[@杨间] [惊讶] 下雪了。`。年龄变体之后的标签也作为行内指令保留。

豆包 3.0 直接使用行内标签。GPT 和豆包 2.0 通过独立朗读提示词表示语气变化及其位置。Edge 和 Qwen 朗读去除表演标签后的正文。只有支持原生人声标签的引擎可以单独合成一行 `[@杨间][抽泣]`。

可在 `book.script` 开头的 YAML 中填写「朗读提示词」，每项最多 500 个字符。手写段落提示词覆盖自动识别的段落起始语气，正文中的行内标签仍保留。GPT 和豆包 2.0 在没有段落提示词和起始语气时，依次使用角色或项目提示词。豆包 3.0 可将角色或项目提示词与自动识别的情绪标签配合使用。

「段落」下的两个数字分别是章节编号、章内从 1 开始的带标签正文行序号。示例中的 1 和 2 指第 1 章的第 2 行「这里是什么地方？」。自动朗读的章节标题沿用旁白或项目提示词，不占正文序号。手工调整正文顺序后，请同步检查这些序号。

### 工作室可选的 BGE 语气优化

在运行 Talebook 的服务器上准备与中文分类头配套的模型目录，包含 `tuned.safetensors`、`tokenizer.json`、`config.json` 和 `selection.json` 。通用 BGE 权重不能代替本项目的分类头。建议把目录只读挂载到容器，允许服务账号读取。模型和训练语料不在仓库内。

在独立的 Python 环境安装推理依赖，例如 `python -m pip install torch==2.12.0 transformers==5.10.2 tokenizers safetensors` 。为工作室服务及任务进程设置以下环境变量后重启。容器部署使用容器内路径。

```sh
export VOICEBOOK_BGE_MODEL=/models/voicebook-bge
export VOICEBOOK_BGE_PYTHON=/opt/bge/bin/python
```

未指定解释器时用服务自身的 Python。未设置模型目录时不启动分析。单个进程按顺序执行分析，每次推理限时 30 分钟，子进程退出后释放模型内存。建议文件保存在对应项目目录的 `bge.json` 中，包含候选对白原文，请按私有书稿保护。进程异常终止后，超过 31 分钟可在「工具 → AI 语气优化」重新分析。

![工作室语气建议，支持跨页勾选并手动应用](../document/audiobook-studio/tone-review.jpg)
