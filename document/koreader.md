# KOReader 原生同步配置说明

Talebook 可以直接作为 KOReader 设备的原生同步服务端：不需要部署额外的第三方 KOSync 服务，使用站内账号即可同步主页、书库、阅读进度、阅读状态、阅读时长与批注。

## 1. 配置前确认

1. 站点能够被 KOReader 设备访问。公网使用建议配置 HTTPS；同一局域网可直接使用站点地址。
2. 读者的 Talebook 账号可以登录，并且对要同步的书籍有阅读权限。
3. 管理员没有关闭 KOReader 原生同步开关 `ENABLE_KOREADER_SERVICE`。该开关默认开启；关闭后所有 `/api/koreader/*` 接口返回 `{"err": "koreader.disabled"}`。
4. 反向代理把 `/api/` 转发给 Talebook 后端，并保留 `Authorization` 请求头。KOReader 的 JSON 写接口单次请求体上限为 1 MB，反向代理的请求体上限建议不小于 2 MB（例如 Nginx 的 `client_max_body_size 2m;`）。

## 2. 在 KOReader 中连接

1. 在 KOReader 上打开用于连接 Talebook 的同步插件，进入服务地址与账号设置。
2. 服务地址使用站点地址，接口固定位于站点的 `/api/koreader/` 路径下。若插件要求填完整同步根地址，填写 `https://<你的站点>/api/koreader`；若插件分别要求填写主机、端口和协议，则对应填写站点域名、`443`（或自定义端口）与 `https`，由插件拼接接口路径。
3. 账号填写 Talebook 用户名，密码填写 Talebook 登录密码。接口同时支持 HTTP Basic Auth 与站内会话 Cookie；设备上推荐使用 Basic Auth。
4. 保存后执行一次连接或会话测试。成功时会话接口返回读者昵称、站点地址、站点时区、今日日期与能力列表。

会话接口也可以手动检查：

```bash
curl -u '你的用户名:你的密码' https://<你的站点>/api/koreader/session
```

返回 `"err": "ok"` 且 `allowed.read` 为 `true` 表示认证与阅读权限正常。若返回 `user.need_login`，请检查账号密码和反向代理是否保留了 `Authorization` 头。

## 3. 同步能力

连接成功后，插件可调用下列接口：

| 用途 | 方法与路径 | 说明 |
|---|---|---|
| 会话与能力 | `GET /api/koreader/session` | 登录探测、读者身份与能力列表 |
| 主页 | `GET /api/koreader/home` | 读者资料、阅读统计、在读列表与入口计数 |
| 批量阅读状态 | `GET /api/koreader/states?ids=1,2,3` | 一次最多 200 本书，仅返回当前读者可见的书 |
| 搜索书库 | `GET /api/koreader/search?q=关键词&start=0&size=60` | 返回精简书目、格式与阅读状态 |
| 读取进度 | `GET /api/koreader/progress/<book_id>?format=epub` | 读取设备位置或站内进度参考 |
| 写入进度 | `POST /api/koreader/progress` | 位置、百分比、设备信息与客户端时间；旧位置不会覆盖新位置 |
| 上报阅读时长 | `POST /api/koreader/reading-seconds` | 单次最多 500 条，按指纹幂等去重，按站点自然日累计 |
| 写入阅读状态 | `POST /api/koreader/state` | 收藏、书架、已读状态与下载标记 |
| 匹配书籍 | `POST /api/koreader/match` | 按书名与作者查找站内候选书 |
| 交换批注 | `POST /api/koreader/annotations` | 推送设备批注与删除，并拉回自上次确认以来的变更，单次最多 500 条 |

同步行为要点：

- **进度与状态互通。** KOReader 写入的进度、收藏、书架与已读状态会进入站内阅读状态，与网页端共享；网页端看到的位置变化也会作为设备没有本地位置时的参考。
- **时间以设备事件为准。** 写入进度与状态时请携带客户端事件时间（秒或毫秒均可），服务器据此避免旧数据覆盖新数据。进度大于 0 时会隐式把未读推进为在读，达到 99.5% 推进为读完；已经读完不会被后续回退进度降级。
- **阅读时长可重试。** 每条时长携带 `book_id`、`date`、`seconds` 与可选的 `seq`。重复提交同一条记录会被去重，不会重复计入统计。
- **批注以站内为权威。** 设备批注会写入站内批注记录，设备只作为来源登记副本，不另存正文；删除会以墓碑形式返回，重启或重复同步后删除结果保持一致。缺少 CFI 的 EPUB 批注会尝试按引文定位，无法定位或只带 CFI 的批注会被标记为 `unresolvable`。

## 4. 常见错误

| 错误值 | 含义与处理 |
|---|---|
| `user.need_login` | 未登录或账号密码错误；检查凭据与反向代理是否透传 `Authorization` |
| `koreader.disabled` | 管理员关闭了 `ENABLE_KOREADER_SERVICE`，在系统设置中重新开启 |
| `book.not_found` / `book.forbidden` | 书籍不存在、对当前读者不可见或账号无阅读权限 |
| `params.invalid` | 请求 JSON 非法、缺少书籍标识、条目超过数量限制或请求体超过 1 MB |
| `failed` | 服务器处理写请求时发生异常；可重试，仍失败请查看服务端日志 |

## 5. 隐私与安全

- 原生同步不依赖第三方 KOSync 服务器，账号密码只用于向本站认证，建议始终通过 HTTPS 访问。
- 服务端日志不记录账号密码。
- 私有书籍、私有批注及其他读者的数据不会通过 KOReader 接口暴露给无权读者。
- 关闭 `ENABLE_KOREADER_SERVICE` 后，所有原生同步接口立即拒绝请求，但已保存的进度、时长与批注仍保留在站内数据中。
