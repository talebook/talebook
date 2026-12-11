# 有声书工作室界面对照

36 个状态，72 张原尺寸截图。同一 Chromium 浏览器、中文界面、1× 像素密度。桌面为 1440 × 900，窄屏为 390 × 844。原稿和正式页面分别操作并抓取完整视口。点击缩略图可打开原尺寸 PNG。

正式页面连接 Talebook、Calibre、Voicebook 与 FFmpeg。截图环境使用固定 WAV 代替外部语音供应端。音频时长、任务编号和时间、可用音色、角色识别结果及项目数取自实际数据。

实验导入《雾港来信》四章样稿，在角色分配和添加港口钟声、夜航旋律后对齐选区。对编辑器 13 个元素逐一比对坐标、尺寸、字体、字号、文字色、背景色及圆角。采样值见 [measurements](comparison/metrics.json)。原稿固定于 [#1152 的交接提交](https://github.com/talebook/talebook/blob/1b39a33aa5f0d579aeec781f8a8f56e14e42cf5e/design/app/20261211-audiobook-studio-demo.wip.html)。

## 编辑与角色

| 操作 | #1152 Demo | 正式页面 |
| --- | --- | --- |
| **剧本编辑器**<br>第二章「灯塔来信」，选中林夏的台词，展开人声、音效和音乐三轨。 | [![剧本编辑器 · demo](comparison/01-editor-demo.png)](comparison/01-editor-demo.png) | [![剧本编辑器 · live](comparison/01-editor-live.png)](comparison/01-editor-live.png) |
| **原始 Markdown**<br>在同一章节切换编辑模式，查看角色标签与素材时间。 | [![原始 Markdown · demo](comparison/02-markdown-demo.png)](comparison/02-markdown-demo.png) | [![原始 Markdown · live](comparison/02-markdown-live.png)](comparison/02-markdown-live.png) |
| **角色详情**<br>从角色列表悬停进入老周的配置。 | [![角色详情 · demo](comparison/03-role-demo.png)](comparison/03-role-demo.png) | [![角色详情 · live](comparison/03-role-live.png)](comparison/03-role-live.png) |
| **音色选择**<br>展开角色音色选择器。 | [![音色选择 · demo](comparison/04-voices-demo.png)](comparison/04-voices-demo.png) | [![音色选择 · live](comparison/04-voices-live.png)](comparison/04-voices-live.png) |
| **段落设置**<br>选中正文后查看段落参数与生成历史。 | [![段落设置 · demo](comparison/05-paragraph-demo.png)](comparison/05-paragraph-demo.png) | [![段落设置 · live](comparison/05-paragraph-live.png)](comparison/05-paragraph-live.png) |
| **项目设置**<br>查看书目与项目语音模型。 | [![项目设置 · demo](comparison/06-settings-demo.png)](comparison/06-settings-demo.png) | [![项目设置 · live](comparison/06-settings-live.png)](comparison/06-settings-live.png) |
| **封面**<br>打开封面预览与更换操作。 | [![封面 · demo](comparison/07-cover-demo.png)](comparison/07-cover-demo.png) | [![封面 · live](comparison/07-cover-live.png)](comparison/07-cover-live.png) |

## 段落工具与时间轴

| 操作 | #1152 Demo | 正式页面 |
| --- | --- | --- |
| **工具面板**<br>同一选区显示四项工具。 | [![工具面板 · demo](comparison/08-tools-demo.png)](comparison/08-tools-demo.png) | [![工具面板 · live](comparison/08-tools-live.png)](comparison/08-tools-live.png) |
| **优化文本**<br>打开当前段落的文本校对。 | [![优化文本 · demo](comparison/09-text-demo.png)](comparison/09-text-demo.png) | [![优化文本 · live](comparison/09-text-live.png)](comparison/09-text-live.png) |
| **去除背景音**<br>查看录音降噪设置。 | [![去除背景音 · demo](comparison/22-noise-demo.png)](comparison/22-noise-demo.png) | [![去除背景音 · live](comparison/22-noise-live.png)](comparison/22-noise-live.png) |
| **变声器**<br>打开当前段落的变声试听控件。 | [![变声器 · demo](comparison/23-voice-changer-demo.png)](comparison/23-voice-changer-demo.png) | [![变声器 · live](comparison/23-voice-changer-live.png)](comparison/23-voice-changer-live.png) |
| **录制朗读**<br>打开录制与导入自己的声音。 | [![录制朗读 · demo](comparison/24-record-demo.png)](comparison/24-record-demo.png) | [![录制朗读 · live](comparison/24-record-live.png)](comparison/24-record-live.png) |
| **添加音轨**<br>展开导入与示例素材操作。 | [![添加音轨 · demo](comparison/10-add-track-demo.png)](comparison/10-add-track-demo.png) | [![添加音轨 · live](comparison/10-add-track-live.png)](comparison/10-add-track-live.png) |
| **音效片段**<br>点击港口钟声音轨，查看片段参数。 | [![音效片段 · demo](comparison/11-clip-demo.png)](comparison/11-clip-demo.png) | [![音效片段 · live](comparison/11-clip-live.png)](comparison/11-clip-live.png) |
| **拖动片段**<br>通过鼠标拖动钟声片段，并断言实际横向位置发生变化。 | [![拖动片段 · demo](comparison/34-track-drag-demo.png)](comparison/34-track-drag-demo.png) | [![拖动片段 · live](comparison/34-track-drag-live.png)](comparison/34-track-drag-live.png) |
| **章节栏收起**<br>收起右侧章序，检查正文重新分配的宽度。 | [![章节栏收起 · demo](comparison/12-collapsed-demo.png)](comparison/12-collapsed-demo.png) | [![章节栏收起 · live](comparison/12-collapsed-live.png)](comparison/12-collapsed-live.png) |
| **章节菜单**<br>展开灯塔来信的章节操作。 | [![章节菜单 · demo](comparison/13-chapter-menu-demo.png)](comparison/13-chapter-menu-demo.png) | [![章节菜单 · live](comparison/13-chapter-menu-live.png)](comparison/13-chapter-menu-live.png) |
| **播放选项**<br>展开时间轴的播放设置。 | [![播放选项 · demo](comparison/14-playback-demo.png)](comparison/14-playback-demo.png) | [![播放选项 · live](comparison/14-playback-live.png)](comparison/14-playback-live.png) |

## 生成、导出与窄屏

| 操作 | #1152 Demo | 正式页面 |
| --- | --- | --- |
| **生成范围**<br>检查整本、当前章节与待生成段落。 | [![生成范围 · demo](comparison/15-generate-demo.png)](comparison/15-generate-demo.png) | [![生成范围 · live](comparison/15-generate-live.png)](comparison/15-generate-live.png) |
| **导出**<br>检查范围、文件结构和音频格式。 | [![导出 · demo](comparison/16-export-demo.png)](comparison/16-export-demo.png) | [![导出 · live](comparison/16-export-live.png)](comparison/16-export-live.png) |
| **390 像素窄屏**<br>相同选区与素材，视口为 390 × 844。 | [![390 像素窄屏 · demo](comparison/17-mobile-demo.png)](comparison/17-mobile-demo.png) | [![390 像素窄屏 · live](comparison/17-mobile-live.png)](comparison/17-mobile-live.png) |

## 项目与制作向导

| 操作 | #1152 Demo | 正式页面 |
| --- | --- | --- |
| **项目网格**<br>从编辑器返回工作室首页。 | [![项目网格 · demo](comparison/20-workshop-demo.png)](comparison/20-workshop-demo.png) | [![项目网格 · live](comparison/20-workshop-live.png)](comparison/20-workshop-live.png) |
| **项目列表**<br>在同一项目集合切换到列表。 | [![项目列表 · demo](comparison/21-list-demo.png)](comparison/21-list-demo.png) | [![项目列表 · live](comparison/21-list-live.png)](comparison/21-list-live.png) |
| **制作向导**<br>选择高级制作并准备识别角色。 | [![制作向导 · demo](comparison/25-wizard-demo.png)](comparison/25-wizard-demo.png) | [![制作向导 · live](comparison/25-wizard-live.png)](comparison/25-wizard-live.png) |
| **选角**<br>识别结束后查看候选角色并进入校对。 | [![选角 · demo](comparison/26-casting-demo.png)](comparison/26-casting-demo.png) | [![选角 · live](comparison/26-casting-live.png)](comparison/26-casting-live.png) |

## 执行记录与版本发布

| 操作 | #1152 Demo | 正式页面 |
| --- | --- | --- |
| **首次执行记录**<br>生成音频前打开执行记录。 | [![首次执行记录 · demo](comparison/18-jobs-demo.png)](comparison/18-jobs-demo.png) | [![首次执行记录 · live](comparison/18-jobs-live.png)](comparison/18-jobs-live.png) |
| **首次发布管理**<br>首次生成前查看版本区域。 | [![首次发布管理 · demo](comparison/19-releases-demo.png)](comparison/19-releases-demo.png) | [![首次发布管理 · live](comparison/19-releases-live.png)](comparison/19-releases-live.png) |
| **生成完成**<br>整本生成 v1 后展开逐章完成明细。 | [![生成完成 · demo](comparison/27-completed-demo.png)](comparison/27-completed-demo.png) | [![生成完成 · live](comparison/27-completed-live.png)](comparison/27-completed-live.png) |
| **候选试听**<br>展开 v1 第二章，点击试听本章。 | [![候选试听 · demo](comparison/28-candidate-demo.png)](comparison/28-candidate-demo.png) | [![候选试听 · live](comparison/28-candidate-live.png)](comparison/28-candidate-live.png) |
| **发布确认**<br>查看 v1 的发布范围与确认动作。 | [![发布确认 · demo](comparison/29-publish-demo.png)](comparison/29-publish-demo.png) | [![发布确认 · live](comparison/29-publish-live.png)](comparison/29-publish-live.png) |
| **已发布 v1**<br>确认发布后核对当前版本。 | [![已发布 v1 · demo](comparison/30-published-demo.png)](comparison/30-published-demo.png) | [![已发布 v1 · live](comparison/30-published-live.png)](comparison/30-published-live.png) |
| **版本对比**<br>修改第二章并生成 v2，打开 v1 与 v2 的试听对比。 | [![版本对比 · demo](comparison/31-compare-demo.png)](comparison/31-compare-demo.png) | [![版本对比 · live](comparison/31-compare-live.png)](comparison/31-compare-live.png) |
| **回滚确认**<br>发布 v2 后选择历史 v1，打开切回旧版的确认框。 | [![回滚确认 · demo](comparison/32-rollback-demo.png)](comparison/32-rollback-demo.png) | [![回滚确认 · live](comparison/32-rollback-live.png)](comparison/32-rollback-live.png) |
| **回滚完成**<br>核对 v1 恢复为已发布，v2 仍在历史中。 | [![回滚完成 · demo](comparison/33-restored-demo.png)](comparison/33-restored-demo.png) | [![回滚完成 · live](comparison/33-restored-live.png)](comparison/33-restored-live.png) |

## 工作室说明与项目创建

| 操作 | #1152 Demo | 正式页面 |
| --- | --- | --- |
| **演示说明**<br>从编辑器打开原始交接说明，查看可折叠的对照记录。 | [![演示说明 · demo](comparison/35-guide-demo.png)](comparison/35-guide-demo.png) | [![演示说明 · live](comparison/35-guide-live.png)](comparison/35-guide-live.png) |
| **创建新项目**<br>在工作室首页为同一本原书新建独立项目。 | [![创建新项目 · demo](comparison/36-new-project-demo.png)](comparison/36-new-project-demo.png) | [![创建新项目 · live](comparison/36-new-project-live.png)](comparison/36-new-project-live.png) |

