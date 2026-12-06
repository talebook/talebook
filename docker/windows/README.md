# Windows 原生容器

SPA 和 SSR 镜像均包含 Talebook Web、后端及官方 Windows Calibre 8.5.0。SPA 由 Nginx 提供静态页面。SSR 通过 Nginx 转发到容器内的 Nuxt 服务。两个版本的 Web 入口均为 8080 端口。

## 运行

使用 x64 Windows 和处于 Windows 容器模式的 Docker Engine。按宿主版本选择隔离模式。

| 宿主 | Windows SPA 镜像构建号 | 隔离模式 | 验证状态 |
| --- | --- | --- | --- |
| Windows 10 Enterprise LTSC 2019（17763） | 17763 | `process`（本机验收组合） | 17763.8276 宿主从 `v26.12.04` 拉取后通过首次安装、样书读写和同卷重建。该虚拟机尝试 `hyperv` 时，Windows 在创建虚拟机阶段报缺少所需功能 |
| Windows Server 2019 LTSC（17763） | 17763 | `process` | 微软支持的组合，待在 Server 2019 宿主复测 |
| Windows 10 Enterprise LTSC 2021（19044） | 17763 | `hyperv` | 待在对应宿主验证正式标签选择、启动及书库读写 |
| Windows 10 22H2 Pro / Enterprise（19045） | 17763 | `hyperv` | 待在对应宿主验证正式标签选择、启动及书库读写 |
| Windows Server 2022（20348） | 20348 | `process` | Actions runner 从同一个 `v26.12.04` 选中 20348.5873，首次安装、样书读写和同卷重建通过。[验收日志](https://github.com/talebook/talebook/actions/runs/47526015243/job/145694250215) |

微软为 Windows 10 Pro / Enterprise 列出的受支持组合使用 Hyper-V 隔离。虚拟机内使用该模式还需要嵌套虚拟化。Windows 10 家庭版缺少原生 Windows 容器功能。Qt 6.8 的 x64 支持从 Windows 10 1809 开始。[Windows 容器要求](https://learn.microsoft.com/windows/virtualization/windowscontainers/deploy-containers/system-requirements) · [容器版本兼容性](https://learn.microsoft.com/windows/virtualization/windowscontainers/deploy-containers/version-compatibility) · [Qt 6.8 支持范围](https://doc.qt.io/qt-6.8/windows.html)

Docker Hub 的 `v26.12.04` 同时包含原有的三个 Linux 平台和 Windows x64 SPA 的 17763、20348 镜像。Docker Engine 根据宿主选择平台和 Windows 镜像版本。需要显式选择 17763 镜像时，可使用 `talebook/talebook:windows-spa-ltsc2019-v26.12.04`。GHCR 也提供独立的 `ghcr.io/talebook/talebook:windows-spa-ltsc2022` 和 `ghcr.io/talebook/talebook:windows-ssr-ltsc2022` 标签，可加 `-<版本标签>` 固定版本。主分支构建用 `-master` 后缀。同仓库 PR 的预览镜像标签和摘要见对应 Actions 运行的 `windows-ltsc2022-spa` 和 `windows-ltsc2022-ssr` 产物。

```powershell
$image = 'talebook/talebook:v26.12.04'
$isolation = 'process'
docker pull $image
if ($LASTEXITCODE -ne 0) { throw 'Talebook 镜像拉取失败。' }
docker volume create talebook-windows-data
docker run -d --name talebook-windows "--isolation=$isolation" -p 8080:8080 --mount 'type=volume,source=talebook-windows-data,target=C:\talebook-data' $image
```

对应宿主使用 Hyper-V 隔离时，将 `$isolation` 设为 `'hyperv'`。19044 和 19045 的实际标签选择结果以 Actions 矩阵为准。

宿主若无法经 `localhost:8080` 访问端口映射，可在宿主浏览器访问容器的 NAT 地址。

```powershell
$ip = docker inspect --format '{{.NetworkSettings.Networks.nat.IPAddress}}' talebook-windows
"http://${ip}:8080"
```

## Actions 兼容性验收

手动运行 `Verify Windows SPA host compatibility`，选定正式版本标签和宿主构建号。作业用相同标签实拉，校验自动选择的镜像构建号，然后安装、上传 TXT、下载比对并在同一测试卷重建后再次读取。Hyper-V 行的共享标签验收失败时，会用显式的 `windows-spa-ltsc2019-<版本标签>` 复测并保留原失败结果，以区分镜像选择和隔离启动问题。

17763、19044 和 19045 分别需要带有 `talebook-windows-17763`、`talebook-windows-19044` 和 `talebook-windows-19045` 标签的隔离自托管 runner。20348 使用 GitHub 的 `windows-2022` runner。为 17763 配置好受信任的发布 runner 后，设置仓库变量 `TALEBOOK_WINDOWS_17763_ENABLED=true`，正式标签构建才会纳入经过书库验收的 17763 SPA 镜像。

在宿主浏览器访问 `http://localhost:8080` 并按页面提示完成首次安装。书库、数据库和配置保存在命名卷内。已有 Calibre 书库位于卷内的 `C:\talebook-data\library`。此部署入口使用 HTTP。Windows 容器不提供站内证书安装。

Windows SPA 和 SSR 镜像均内置 Voicebook、FFmpeg 和 FFprobe。有声书生成使用 Edge 或 Qwen 的在线语音服务，需要容器能访问所选服务。Edge 使用 HTTPS 和安全 WebSocket。Qwen 默认请求 `https://qwen3ttsai.com/api/qwen3tts/generate`。常规启动的容器可通过环境变量 `QWEN3TTS_BASE_URL` 指向兼容服务。两项引擎都受服务可用性和限流约束。已发布的有声书可直接从书库播放。通过站内应用更新的 Windows SPA 实例需要先用包含音频运行时的镜像重建容器，重用原数据卷。

镜像中的 FFmpeg 及 FFprobe 来自 [Gyan FFmpeg 9.1 Windows 构建](https://github.com/GyanD/codexffmpeg/releases/tag/9.1)。其许可随二进制置于 `C:\talebook\ffmpeg\LICENSE`，源代码见 [FFmpeg 9.1](https://github.com/FFmpeg/FFmpeg/tree/n9.1)。

## 持久化数据

WebDAV 同步文件保存在数据卷内的 `C:\talebook-data\webdav\<同步目录名>\<用户 ID>`。更换旧版容器前，暂停 WebDAV 写入并保持旧容器运行。用仓库脚本将旧容器的 `C:\data\<同步目录名>` 复制到同一个数据卷。

```powershell
./docker/windows/migrate-webdav.ps1 -Container talebook-windows
```

使用了自定义同步目录名时，通过 `-SyncFolderName` 传入原有名称。迁移保留源文件，可以重试。若目标同名文件内容不同，脚本会报出路径，保留两份原件。迁移成功后，用原数据卷重建容器。

系统日志保存在 `C:\talebook-data\log\talebook.log`。自定义 `favicon.ico` 和 `link.png` 可放在 `C:\talebook-data\logo`，其余图标从镜像读取。Windows 容器的内置书源目录省略了依赖 Unix worker 的 Venera/MangaDex。

## SPA 应用内更新

在受管理员控制的目录准备 `config.json`，将其以只读方式挂载到 `C:\talebook-upgrade-config`。配置沿用现有发布包的公钥格式，`keys` 的键是发行方公钥 ID，值是 Base64 编码的 Ed25519 公钥。保留目录和文件的管理员或 SYSTEM 所有权，并将写权限限制在这些受信任主体。

```json
{"keys":{"<公钥 ID>":"<发行方 Ed25519 公钥>"}}
```

创建一个专用升级卷，将它和原数据卷一同挂载。升级卷保存签名应用版本、状态和数据库快照，`C:\talebook-data` 保存账号、书库及站点配置。重新创建容器时继续使用两个卷。

```powershell
$upgradeConfig = 'C:\talebook-upgrade-config'
docker volume create talebook-windows-updates
docker run -d --name talebook-windows --isolation=process -p 8080:8080 `
  --mount 'type=volume,source=talebook-windows-data,target=C:\talebook-data' `
  --mount 'type=volume,source=talebook-windows-updates,target=C:\talebook-updates' `
  --mount "type=bind,source=$upgradeConfig,target=C:\talebook-upgrade-config,readonly" $image
```

管理员通过系统设置检查并安装 `windows-amd64` 应用包。签名、运行时或数据库指纹校验失败时，页面会报告结果。发布包含运行时或数据库结构变化时，通过替换镜像升级。应用进程以 Windows `NetworkService` 身份运行，执行器在 Nginx 提供正确前端版本且后端通过健康检查后完成切换。启动失败时恢复上一应用版本。

## 从仓库构建和验证

构建机需要 Node.js 24、Windows x64 CPython 3.11、pip、setuptools 和 wheel。在仓库根目录运行以下命令。两个构建在同一检出目录请依次运行。

```powershell
py -3.11 -m pip install "setuptools<81" wheel
./docker/windows/build.ps1 -Frontend spa -Tag talebook:windows-spa
./docker/windows/build.ps1 -Frontend ssr -Tag talebook:windows-ssr
./tests/windows/smoke.ps1 -Image talebook:windows-spa -OutputDirectory "$env:TEMP/windows-spa"
./tests/windows/smoke.ps1 -Image talebook:windows-ssr -OutputDirectory "$env:TEMP/windows-ssr"
./tests/windows/server-tests.ps1 -Image talebook:windows-spa -OutputDirectory "$env:TEMP/windows-server"
```

### Calibre 无 Qt CLI 预览

Windows x64 CLI 使用 Calibre 9.20.0 的固定构建，归档 SHA-256 和 WeasyPrint 70.0 的固定来源见 `docker/windows/calibre-cli.json`。从 TB-587 附件合并三个 ZIP 分卷后，为 Windows 17763 进程隔离预览提供本地 ZIP。固定 Calibre 分支已提交上游评审。[Calibre PR #3545](https://github.com/kovidgoyal/calibre/pull/3545)

```powershell
$base = 'mcr.microsoft.com/windows@sha256:512cb12f6e6398e97744211416e3b956dd61de837db8ad8e61a8da34b0548d6b'
py -3.14 -m pip install 'setuptools<81' wheel
./docker/windows/build.ps1 -Frontend spa -WindowsBase $base -Tag talebook:windows-spa-cli -CalibreCliZip ./calibre-cli-9.20.0-x64.zip -UpgradeExport "$env:TEMP/talebook-spa-cli-export"
```

构建机也可以设置 `TALEBOOK_CALIBRE_CLI_ZIP` 指定同一归档。离线构建可使用 `-WeasyPrintZip` 提供预先下载的渲染器。无 CLI 归档时使用 Calibre 8.5.0 MSI 和 Python 3.11。

在 Windows 17763.8276 x64 进程隔离宿主上，可用 `-ServerCore` 从固定摘要的 Windows Server Core 构建精简无 Qt 镜像。该选项自带基础镜像，构建时省略 `-WindowsBase`。

```powershell
./docker/windows/build.ps1 -Frontend spa -ServerCore -Tag talebook:windows-spa-servercore -CalibreCliZip ./calibre-cli-9.20.0-x64.zip -UpgradeExport "$env:TEMP/talebook-spa-servercore-export"
```

Windows 底座和 Calibre 运行时会影响 SPA 更新指纹。使用 CLI 镜像时，由目标镜像的 `-UpgradeExport` 产物生成匹配的签名应用包。

构建脚本校验官方 Calibre MSI 和 Nginx ZIP 的 SHA256。可用 `-CalibreMsi` 和 `-NginxZip` 传入已下载的对应文件。默认发布镜像和配套签名包使用 `base-image.txt` 固定的 Windows Server 2022 基础镜像。更新 Windows 基础镜像时，一起验证镜像和签名包。可用 `-WindowsBase` 指定与本地宿主兼容的基础镜像。后端依赖有变化时同步更新 `requirements.lock`。

烟雾测试需要 Windows 宿主上的 Microsoft Edge。它用独立容器及临时卷验证 Calibre Qt、宿主浏览器首次安装、样书阅读和 TXT 下载，并在重启后复测。

可用同一构建入口导出 SPA 签名包输入，并在隔离书库中验证应用升级。测试使用临时 Ed25519 密钥和本地发布样本。

```powershell
python -m pip install "cryptography>=38"
./docker/windows/build.ps1 -Frontend spa -Tag talebook:windows-spa -UpgradeExport "$env:TEMP/talebook-spa-export"
./tests/windows/upgrade-smoke.ps1 -Image talebook:windows-spa -UpgradeExport "$env:TEMP/talebook-spa-export" -OutputDirectory "$env:TEMP/talebook-spa-upgrade"
```

`smoke.ps1` 会验证旧布局文件的迁移，并用同一数据卷重建容器。可用 `-LegacyImage` 传入实际旧镜像，直接用旧版 WebDAV 创建迁移样本。

`server-tests.ps1` 把现有后端测试目录交给镜像内的官方 Calibre Python，在独立容器中运行，并输出 JUnit 报告。Windows SPA 的 Actions 作业会上传该报告。Windows 的宿主浏览器用例还覆盖命名管道、NTFS 权限、Nginx 启动失败、日志、图标和重建持久化。Linux 的 POSIX 权限、Supervisor/Nginx 布局和 Unix socket 测试在 Linux 执行，Windows 测试报告会列出跳过原因。

| Linux 专属用例 | Windows 对应验证 |
| --- | --- |
| `test_nginx_cache_permissions.py`、`test_self_check.py` 的 Unix UID、缓存权限及 `sh` 启动探针 | 验证 `NetworkService` 的 NTFS 读写边界、日志持久化，以及同卷重建后的写入。 |
| `test_application_upgrade.py` 的文件模式、`umask` 和实际 Unix socket | 共用签名、回滚和状态机测试，验证 Windows 具名管道的 IPC 及运行时权限。 |
| `test_scan_runtime.py` 的实际 inotify 事件 | 共用合成事件解析和轮询回归，验证 Windows 写入后使用 NTFS ChangeTime 刷新书目缓存。 |
| `test_nginx_large_response.py` 的 Linux 容器缓存布局 | 通过 Nginx 写入并读取大于缓冲区的 WebDAV 文件，校验内容摘要。 |
| `test_makefile.py` 的 Linux Docker 构建目标、`test_upgrade_release.py` 的 Ubuntu 发布脚本 | Windows 执行原生 PowerShell 构建，校验 Windows Server 镜像摘要并验证签名包。 |
| `test_ssl_crt.py` 的 POSIX 证书文件锁、`test_venera_deployment.py` 的 Unix worker | Windows 镜像没有站内证书管理和 Venera worker。测试平台能力反馈和 Venera 隐藏。 |
