# Compose + SQLite 备份校验与隔离恢复演练

本文面向通过 Docker Compose 自托管、业务数据库与 Calibre 元数据库均使用 SQLite 的部署方式。目标是把“有备份文件”升级为**可校验、可演练**的备份：生成带 SHA-256 清单的备份包，随时校验完整性，并在隔离目录中做恢复演练，全程不修改生产数据。

> 适用范围：`docker-compose.yml` 默认的 `/data` 持久化目录，`/data/books/calibre-webserver.db`、`/data/books/settings/` 与 `/data/books/library/metadata.db`。
> 非目标：定时调度、云备份、加密打包、跨版本自动迁移。生产恢复仍需由部署者确认后手工执行。

## 1. 生成备份包

在宿主机仓库目录执行（将 `TALEBOOK_DATA_DIR` 替换为实际数据目录，默认 `./data`）：

```bash
docker compose exec -T talebook python3 /var/www/talebook/scripts/backup_bundle.py create \
  --data-dir /data --output /data/backup/talebook-$(date +%Y%m%d).tar.gz
```

如果还需要把书库里的电子书文件一并打包（体积较大），加 `--with-books`：

```bash
docker compose exec -T talebook python3 /var/www/talebook/scripts/backup_bundle.py create \
  --data-dir /data --output /data/backup/talebook-full.tar.gz --with-books
```

默认包含：

- `books/calibre-webserver.db`（Talebook 业务库，SQLite）
- `books/library/metadata.db` 与 `books/library/metadata_db_prefs_backup.json`（Calibre 元数据）
- `books/settings/auto.py`（管理员保存的运行时配置；可能包含凭据，请按敏感文件保管）
- 可选的 `books/library/users.db`（旧布局）
- `--with-books` 时包含 `books/library` 下的书籍文件，自动跳过 `.caltrash` 与 `.talebook-*` 暂存目录

备份包是 `tar.gz`，根目录有 `manifest.json`，记录 `schema_version`、生成时间、每个文件的相对路径、字节数与 SHA-256，以及需要做 SQLite 完整性检查的数据库列表。不会写入生产数据目录。

## 2. 校验备份包

```bash
python3 scripts/backup_bundle.py verify /path/to/talebook-20260101.tar.gz
```

校验内容：

- `manifest.json` 结构、版本与路径安全（拒绝绝对路径、`..`、重复项）
- 包内文件与清单一一对应，不允许未列出的额外文件
- 每个文件的大小与 SHA-256 与清单一致

成功时输出 `{"ok": true, ...}` 并返回退出码 0；任何缺失、篡改或路径异常都返回非 0，并在 `errors` 中列出原因。

## 3. 隔离恢复演练

```bash
python3 scripts/backup_bundle.py restore-drill /path/to/talebook-20260101.tar.gz
```

演练流程：

1. 先完整执行第 2 节的校验。
2. 在临时目录中安全解包（不写入 `/data`，不覆盖现有数据）。
3. 对清单中的每个 `.db` 文件以只读方式执行 `PRAGMA integrity_check`，要求返回 `ok`。
4. 对 `.py` 配置文件做语法解析检查。
5. 结束后删除临时目录，输出数据库检查结果。

如需保留解包内容用于人工比对，可指定 `--workdir ./restore-check`（演练目录不应指向生产数据目录）。输出中 `extracted_to` 为保留目录，否则为空。

## 4. 真实恢复建议步骤（手工、需确认）

1. 停止服务：`docker compose down`（或仅停止 `talebook` 服务）。
2. 备份当前数据目录：把宿主机 `TALEBOOK_DATA_DIR` 整体改名或复制一份，保留回退路径。
3. 用 `tar -xzf` 解包已验证的备份包，按相对路径恢复到新的数据目录。
4. 确认目录属主与 `PUID`/`PGID` 一致，再启动服务。
5. 启动后检查 `/api/welcome`、管理员登录、书库列表与最近导入记录。

不要跳过第 1 步的现网数据保留，也不要在服务运行中覆盖 SQLite 数据库文件。

## 5. 边界与限制

- 仅覆盖 Compose + SQLite 场景；MySQL 部署请使用数据库原生备份工具并另行校验。
- 本工具不负责上传到对象存储、加密、保留策略或定时调度。
- `books/settings/auto.py` 可能包含第三方密钥，请限制备份文件访问权限。
- 隔离演练只验证包内容与 SQLite 可读性，不验证外部服务（邮件、元数据源、推送设备）是否可达。
