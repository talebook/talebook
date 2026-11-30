# Windows 原生容器

SPA 和 SSR 镜像均包含 Talebook Web、后端及官方 Windows Calibre 8.5.0。SPA 由 Nginx 提供静态页面。SSR 通过 Nginx 转发到容器内的 Nuxt 服务。两个版本的 Web 入口均为 8080 端口。

## 运行

在启用了 Windows Containers 的 x64 Windows Server 2022 上，使用处于 Windows 容器模式的 Docker Engine 和进程隔离。[Windows 容器版本兼容性](https://learn.microsoft.com/windows/virtualization/windowscontainers/deploy-containers/version-compatibility)

版本发布使用 `ghcr.io/talebook/talebook:windows-spa-ltsc2022` 和 `ghcr.io/talebook/talebook:windows-ssr-ltsc2022`。可在标签后加 `-<版本标签>` 固定版本。主分支构建用 `-master` 后缀。同仓库 PR 的预览镜像标签和摘要见对应 Actions 运行的 `windows-ltsc2022-spa` 和 `windows-ltsc2022-ssr` 产物。

```powershell
$image = 'ghcr.io/talebook/talebook:windows-spa-ltsc2022'
docker pull $image
docker volume create talebook-windows-data
docker run -d --name talebook-windows --isolation=process -p 8080:8080 --mount 'type=volume,source=talebook-windows-data,target=C:\talebook-data' $image
```

在宿主浏览器访问 `http://localhost:8080` 并按页面提示完成首次安装。书库、数据库和配置保存在命名卷内。已有 Calibre 书库位于卷内的 `C:\talebook-data\library`。此部署入口使用 HTTP。Windows 容器的站内证书安装和有声书生成不可用。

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

管理员通过系统设置检查并安装 `windows-amd64` 应用包。签名、运行时或数据库指纹校验失败时，页面会报告结果。发布包含运行时或数据库结构变化时，通过替换镜像升级。应用进程以 Windows `NetworkService` 身份运行，镜像内的执行器负责应用切换和失败回滚。

## 从仓库构建和验证

构建机需要 Node.js 24、Windows x64 CPython 3.11、pip、setuptools 和 wheel。在仓库根目录运行以下命令。两个构建在同一检出目录请依次运行。

```powershell
py -3.11 -m pip install "setuptools<81" wheel
./docker/windows/build.ps1 -Frontend spa -Tag talebook:windows-spa
./docker/windows/build.ps1 -Frontend ssr -Tag talebook:windows-ssr
./tests/windows/smoke.ps1 -Image talebook:windows-spa -OutputDirectory "$env:TEMP/windows-spa"
./tests/windows/smoke.ps1 -Image talebook:windows-ssr -OutputDirectory "$env:TEMP/windows-ssr"
```

构建脚本校验官方 Calibre MSI 和 Nginx ZIP 的 SHA256。可用 `-CalibreMsi` 和 `-NginxZip` 传入已下载的对应文件。可用 `-WindowsBase` 指定与宿主兼容的完整 Windows 基础镜像。后端依赖有变化时同步更新 `requirements.lock`。

烟雾测试需要 Windows 宿主上的 Microsoft Edge。它用独立容器及临时卷验证 Calibre Qt、宿主浏览器首次安装、样书阅读和 TXT 下载，并在重启后复测。

可用同一构建入口导出 SPA 签名包输入，并在隔离书库中验证应用升级。测试使用临时 Ed25519 密钥和本地发布样本。

```powershell
python -m pip install "cryptography>=38"
./docker/windows/build.ps1 -Frontend spa -Tag talebook:windows-spa -UpgradeExport "$env:TEMP/talebook-spa-export"
./tests/windows/upgrade-smoke.ps1 -Image talebook:windows-spa -UpgradeExport "$env:TEMP/talebook-spa-export" -OutputDirectory "$env:TEMP/talebook-spa-upgrade"
```
