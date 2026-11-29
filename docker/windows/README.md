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
