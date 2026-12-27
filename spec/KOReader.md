# KOReader

## 1. 定义

KOReader 原生同步是 **Talebook 直接作为 KOReader 设备书库与阅读数据服务端**的一条外部通道。读者在 KOReader 上用 Talebook 账号连接站点，就能获取主页与书目、读写阅读进度和阅读状态、上报阅读时长、匹配书籍，并双向交换高亮、笔记、书签等批注数据，不需要额外部署第三方 KOSync 服务。

本篇描述的是 Talebook 自己的 KOReader 原生接口；与它名字相近、但用于转发外部 KOSync 服务的代理接口无关。

**不是什么：**

- **不是网页版阅读器。** 站内在线阅读、浏览器内的阅读界面属于 [阅读器](阅读器.md)。
- **不是第三方 KOSync 服务或其代理。** 原生同步完全由本站的账号、书库和阅读数据提供，不依赖外部同步服务器。
- **不是独立的阅读数据孤岛。** KOReader 写入的进度、状态、时长和批注都进入本站现有的阅读数据体系，与网页端共享同一份记录。
- **不是通用开放 API。** 接口契约只服务于 KOReader 插件的原生同步请求，不承诺给其他第三方客户端复用。

## 2. 使用场景

- **读者在 Kindle、Kobo 或其他设备上使用 KOReader**，希望直接连接自己的 Talebook 书库。
- **读者白天在网页上读到一半，晚上在 KOReader 上继续**，希望打开书就回到同一位置。
- **读者在 KOReader 上划线做笔记**，希望这些批注回到站内统一保存，也希望能收到站内或其他设备上的更新。
- **管理员不希望暴露这条通道**，希望有一个总开关能立即关闭全部 KOReader 接口。

## 3. 功能

- 使用站内账号通过 Cookie 或 HTTP Basic Auth 完成访问认证，并返回会话能力信息。
- 提供 KOReader 主页数据：读者资料、阅读统计、在读列表与分类入口。
- 按书籍 ID 批量读取阅读状态，并遵守书籍可见性。
- 搜索书库，返回精简后的书目与阅读状态字段。
- 按书与格式读写阅读位置，支持旧位置防覆盖。
- 上报阅读时长，按指纹幂等去重并按站点自然日累计。
- 读写收藏、书架与已读状态，支持时间戳防陈旧覆盖。
- 按书名与作者匹配书库中的书籍。
- 双向交换批注，写入站内权威批注并维护外部副本；缺少定位时尝试生成 CFI。
- 由管理员开关控制整组接口是否启用。
- 提供客户端配置与接口说明。

## 4. 术语与界面用词

### 术语表

| 标准用词 | 英文 | 含义 | 示例 |
|---|---|---|---|
| KOReader 原生同步 | native KOReader sync | Talebook 直接为 KOReader 设备提供书库、进度、状态、时长与批注接口的通道 | 读者在 KOReader 的同步设置里填入站点地址和 Talebook 账号，不再配置第三方 KOSync 服务器 |
| 会话探测 | session | 客户端确认登录身份、站点能力与访问权限的请求 | 打开 KOReader 同步插件时先拿到读者昵称与是否允许下载 |
| 阅读位置 | position | 一本设备书籍在指定格式下的当前位置，包含设备定位串与百分比 | KOReader 上报 `xpointer` 和 12% 的进度，网页端下次打开也从 12% 继续 |
| 阅读时长 | reading seconds | 读者在设备上有效阅读的自然日累计秒数 | KOReader 离线阅读 15 分钟后补报 900 秒，重复补报不会重复计分 |
| 批注交换 | annotation exchange | 把设备新增、修改、删除的批注写入本站，并取回本站自上次确认以来的变更 | 读者在 KOReader 划了一段话，回到网页打开同一本书能看到这条高亮 |
| 删除墓碑 | tombstone | 记录某条批注已删除及删除时间，用于在多次同步与重启后仍把删除结果发给设备 | 读者在设备上删除一条高亮，重新同步后这条高亮不会从站内复活 |
| 不可定位 | unresolvable | 批注缺少 KOReader 定位位置，无法在设备上精确还原 | 只带 CFI 而没有段落定位的批注会被标记为不可定位 |
| 书库匹配 | match | 根据设备上的书名、作者在站内查找候选书籍 | KOReader 打开一本本地书时，用书名和作者匹配到站内的同一本书 |

### 操作按钮用词

| 界面用词 | 位置 | 行为 |
|---|---|---|
| 同步 | KOReader 同步插件 | 上传本地进度、状态、时长与批注并拉回变更 |
| 匹配书籍 | KOReader 同步插件 | 用书名与作者查找站内书籍 |
| 登录 / 连接 | KOReader 同步插件设置 | 填写站点地址、账号与密码并测试会话 |

## 5. 行为逻辑

### 5.1 总开关与认证

站点通过总开关 `ENABLE_KOREADER_SERVICE` 控制整组原生接口。开关默认开启；关闭后，所有 KOReader 接口统一返回「服务未启用」，不读取也不改动任何个人数据。

所有接口都要求登录。同步进度、状态、时长和批注前，账号必须已激活并具有在线阅读权限。KOReader 可以用站点账号密码通过 HTTP Basic Auth 认证，也可以携带站内登录会话 Cookie。未登录请求统一返回需要登录的错误；已登录但没有阅读权限、或目标书籍对当前读者不可见时，按书籍可见性规则拒绝，不泄露私藏书是否存在。

### 5.2 会话与主页

会话接口返回当前读者身份、站点版本与对外地址、站点时区与站点自然日、能力列表与访问权限。客户端据此判断能否读写状态、批注、阅读时长与匹配书籍，以及当前账号是否允许下载。

主页接口返回读者资料、阅读时长统计（累计秒数、今日秒数、连续阅读天数、在读/想读/读完数量）、当前在读列表，以及收藏、书架、已读、分类、标签、作者和最新书籍等入口分组。入口分组只返回计数，不直接下发整批书目；需要书目时再通过搜索或状态接口获取。

### 5.3 书库搜索与状态批量读取

搜索接口接受客户端的 `q` 或 `name` 作为关键词，接受并兼容 `sort` 或 `order` 参数以及 `start`、`size` 分页参数，结果按书名相关度排序。返回结果只包含 KOReader 需要的精简字段：书籍标识、标题、作者、缩略图、可用格式、进度百分比、已读状态、是否收藏与累计阅读时长；分页结果用 `next` 表示下一页起点，没有下一页时为空。

状态接口一次最多接收 200 个书籍标识，返回每本可见书的已读状态、收藏、书架、下载标记、进度百分比、累计阅读时长、最后阅读时间与格式列表。不存在、不可见或重复的标识会被忽略，不报错。

### 5.4 阅读进度

进度按「读者 + 书 + 格式」分别保存，记录设备定位串、百分比、客户端事件时间与设备标识。写入时：

- 客户端事件时间早于或等于已保存时间的请求视为旧位置，返回未应用，同时带回当前有效位置供客户端对齐。
- 成功写入会同步桥接到站内阅读进度，网页阅读器可以看到同一位置；只提供定位串时也会更新位置，但不覆盖已有百分比。
- 进度大于 0 时隐式推进已读状态：未读变在读，达到 99.5% 变读完；已经读完的书不会因为后续回退进度而降级为在读。
- 只做心跳、不带位置和百分比的请求可以只刷新在读状态，不覆盖位置；`skip_heartbeat` 可以跳过这次刷新。
- 进度写入请求可以附带少量阅读时长条目，处理规则与独立的时长上报一致。

读取进度时优先返回设备保存的位置；如果没有设备位置但站内已有阅读进度，则把站内位置作为参考返回。响应同时带回站内阅读状态与累计阅读时长。

### 5.5 阅读时长与统计

阅读时长按条目上报，每条包含书籍、日期、秒数与可选的去重序号。单次最多 500 条，每条秒数夹取到 0 到 24 小时。相同「读者 + 书 + 格式 + 日期 + 秒数 + 序号」的条目只计一次：内存中先去重，数据库再以唯一指纹兜底，因此客户端重试、进程重启后重复提交都不会重复累计。

时长按条目给出的日期归入站点自然日，而不是服务器收到请求的时刻。阅读时长与网站在读/读完数量一起汇总为个人阅读统计：累计阅读秒数、今日阅读秒数、当前连续阅读天数与历史最长连续天数。统计页原有的在读、读完数量与书单保持不变。

如果时长条目携带进度百分比或阅读位置，且该条目是首次生效，也会按进度的隐式规则推进已读状态并桥接站内进度。

### 5.6 阅读状态

状态接口分别处理收藏、书架、已读状态与下载标记：

- 收藏、书架与已读状态各自比较客户端事件时间与本站记录的变更时间，旧事件不会覆盖新状态。
- 已读状态只接受未读、在读、读完三档；已经读完的书不会被降级为在读。
- 下载标记不参与防陈旧比较，每次都按请求写入。
- 不带客户端事件时间时视为最新事件直接生效。

状态写入与进度写入共享同一份站内阅读状态，因此 KOReader 上标记收藏或读完，网页端立刻可见，反之亦然。

### 5.7 书籍匹配

匹配接口根据书名与作者查找书库：先按完整书名、完整作者匹配，再在数量不足时补充模糊匹配，并限制返回条数。结果只包含当前读者可见的书籍，按匹配来源给出分数与原因，并附带格式、进度、已读状态等摘要字段。书名与作者都为空时返回参数错误。

### 5.8 批注双向交换

批注按「读者 + 书 + 格式」交换，单次最多 500 条。每条批注必须带有非空标识；如果请求携带了读者编号，该编号必须等于当前读者，否则整条忽略。设备提交的创建、更新、删除时间统一按毫秒时间戳处理。

写入规则：

- **权威内容只保存在站内批注表。** 来源副本只登记外部标识、位置串、指纹与同步状态，不保存批注正文。
- 新建批注默认私有，类型按设备标记推断为高亮、笔记或书签。
- 已存在批注收到更新时，如果更新时间早于站内记录的更新时间或来源同步时间，视为陈旧事件丢弃；否则更新正文、引文、位置、颜色、章节与修改时间。
- 批注缺少 CFI 时，对 EPUB 按引文文本尝试在书籍内容中定位并生成 CFI；无法定位或非 EPUB 时不生成。只带 CFI、没有段落定位的批注在返回时标记为不可定位。
- 删除请求采纳删除时间，写入或更新删除墓碑，并删除站内对应的权威记录与来源副本。此后同一标识在删除时间之后重新出现，可以覆盖旧墓碑并重新创建；删除时间不晚于墓碑的更新会被忽略。
- 相同标识的请求是幂等的，重复提交不会产生重复批注。

返回规则：

- 每次响应返回新的确认时间，客户端下次用它作为 `ack`。
- 返回自 `ack` 以来有变更或删除的批注，以及本次请求涉及的批注（即使时间戳未变化），按变更时间升序排列，最多 500 条。
- 已删除的批注以带删除时间的墓碑形式返回，因此设备删除、重启或重复同步后，删除结果仍然一致。
- 所有返回的记录都归属当前读者，并按当前读者与书籍隔离，不会看到其他读者的批注或墓碑。

## 6. 关联实体

- [阅读状态](阅读状态.md)——KOReader 的进度、收藏、书架、已读状态、阅读时长与站内共享同一份数据。
- [划线笔记](划线笔记.md)——KOReader 批注写入本站权威记录，并以 KOReader 作为外部来源登记副本。
- [书库](书库.md)——搜索、匹配与状态读取的内容来源。
- [书籍](书籍.md)——KOReader 接口遵守同一套可见性与格式规则。
- [用户](用户.md)——账号认证与权限是原生同步的前置条件。
- [外部访问](外部访问.md)——与 Moke、OPDS、WebDAV 同属不经网页界面的访问通道。
- [系统设置](系统设置.md)——`ENABLE_KOREADER_SERVICE` 总开关所在。
- [外部书库源](插件/外部书库源.md)——方向相反：从外部取书入站。

## 7. 实现对照

### 7.1 数据存储

| 概念 | 表与字段 | 说明 |
|---|---|---|
| 阅读位置 | `koreader_positions`，`KoreaderPosition` 模型 | 复合主键 `(reader_id, book_id, format)`，保存 `xpointer`、`percent`、`client_updated_at`、设备标识与名称 |
| 阅读时长 | `reading_duration_entries`，`ReadingDurationEntry` 模型 | 唯一指纹 `fingerprint` 保证幂等，记录 `reader_id`、`book_id`、`format`、`day`、`seconds`、`seq` |
| 删除墓碑 | `koreader_note_tombstones`，`KoreaderNoteTombstone` 模型 | 唯一约束 `(reader_id, book_id, format, note_id)`，保存 `deleted_at` |
| 阅读状态 | `reading_state`，`ReadingState` 模型 | 收藏、书架、已读状态、进度桥接与下载标记共用现有表 |
| 权威批注 | `annotations`，`Annotation` 模型 | KOReader 批注写入现有批注表，`client_id` 由书、格式与批注标识哈希得到 |
| 外部副本 | `annotation_sources`，`AnnotationSource` 模型 | `source_name = koreader`，`source_connection_id = <book_id>:<format>`，`source_annotation_id = <note_id>`；`source_position` 只保存定位键 |

### 7.2 API 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/koreader/session` | 会话与能力探测 |
| GET | `/api/koreader/home` | 主页资料、统计与入口计数 |
| GET | `/api/koreader/states` | 按 `ids` 批量读取阅读状态 |
| GET | `/api/koreader/search` | 搜索书库，接受 `q`/`name`、`sort`/`order` 与 `start`/`size` |
| GET | `/api/koreader/progress/<book_id>` | 按格式读取进度，参数 `format` 默认 `epub` |
| POST | `/api/koreader/progress` | 写入进度、心跳与可选阅读时长 |
| POST | `/api/koreader/reading-seconds` | 批量上报阅读时长，单次最多 500 条 |
| POST | `/api/koreader/state` | 写入收藏、书架、已读状态与下载标记 |
| POST | `/api/koreader/match` | 按书名与作者匹配书籍 |
| POST | `/api/koreader/annotations` | 双向交换批注与删除墓碑 |

### 7.3 关键定义

| 符号 | 值 | 含义 |
|---|---|---|
| `ENABLE_KOREADER_SERVICE` | `True` | KOReader 原生同步总开关，关闭时返回 `koreader.disabled` |
| `MAX_STATE_IDS` | `200` | 状态批量查询单次最多书籍数 |
| `READING_NOW_LIMIT` | `20` | 主页在读列表最多返回条数 |
| `SECONDS_BATCH_LIMIT` | `500` | 阅读时长单次最多条目数 |
| `MANUAL_READING_MAX_SECONDS` | `86400` | 单条时长上限，即 24 小时 |
| `FINISH_PROGRESS_THRESHOLD` | `99.5` | 进度达到该百分比即隐式标记读完 |
| `NOTES_LIMIT` | `500` | 批注单次交换最多条数 |
| 请求体上限 | `1 MB` | KOReader JSON 写接口的最大请求体字节数 |
| `KOREADER_SOURCE` | `koreader` | 批注外部副本的来源名 |

### 7.4 代码落点

| 行为 | 文件与函数 |
|---|---|
| 接口处理与路由 | `webserver/handlers/koreader.py` 的 `KoreaderSession`、`KoreaderHome`、`KoreaderStates`、`KoreaderSearch`、`KoreaderProgress`、`KoreaderReadingSeconds`、`KoreaderState`、`KoreaderMatch`、`KoreaderAnnotations` 与 `routes()` |
| 业务逻辑 | `webserver/services/koreader_service.py` 的 `session_payload()`、`home_payload()`、`batch_states()`、`update_progress()`、`get_progress()`、`update_reading_seconds()`、`update_state()`、`match_books()`、`exchange_annotations()` |
| 阅读时长与统计聚合 | `webserver/services/reading_stats.py` 的 `reading_stats_summary()`、`streak_stats()`、`daily_seconds()` |
| 数据模型 | `webserver/models.py` 的 `KoreaderPosition`、`ReadingDurationEntry`、`KoreaderNoteTombstone` |
| 批注写入与 CFI 定位 | `webserver/services/koreader_service.py` 的 `_upsert_annotation()`、`_resolve_note_cfi()`；`webserver/services/annotation_writer.py` 的 `locate_epub_quote()` |
| 路由注册 | `webserver/handlers/__init__.py` 追加 `koreader.routes()` |
| 总开关默认值与管理员设置 | `webserver/settings.py`、`webserver/handlers/admin.py` 的 `AdminSettings` 白名单 |
| 统计接口扩展 | `webserver/handlers/book.py` 的 `BookReadingStats` |
| 客户端配置说明 | `document/koreader.md` |

### 7.5 界面文案

| i18n 分组 | 覆盖 |
|---|---|
| KOReader 插件 | 原生同步不新增网页端界面，接口错误信息复用站内 `webserver/i18n` 翻译函数 |
| 阅读统计 | 本次不新增前端文案；现有 `readingState.*` 阅读天数相关文案保持复用 |
