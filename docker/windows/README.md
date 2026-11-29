# Windows 原生容器后端原型

镜像在 Windows 容器中通过官方 Calibre 8.5.0 的内置 Python 启动 Talebook，保留 Calibre 的 Qt 和插件。本原型覆盖后端 HTTP API。Nuxt 前端需要另行部署，Nginx 证书安装和有声书生成在此入口不可用。

## 构建

已验证 Windows 10 Enterprise LTSC 2019 x64 `10.0.17763.8276` 与 Windows Docker Engine 29.10.1 的进程隔离组合。启用 Windows Containers 功能并按系统提示重启。可以用 `-WindowsBase` 指定与宿主匹配的完整 Windows 镜像。[Windows 容器版本兼容性](https://learn.microsoft.com/windows/virtualization/windowscontainers/deploy-containers/version-compatibility)

在仓库根目录的管理员 PowerShell 中运行。构建机需要 Windows x64 CPython 3.11 及 pip、setuptools 和 wheel，也可以用 `-Python` 指定 Python 可执行文件。构建脚本通过 SHA256 校验官方 Calibre MSI，支持用 `-CalibreMsi` 传入预下载的官方安装包。后端依赖变更时同步更新本目录的 `requirements.lock`。

```powershell
py -3.11 -m pip install "setuptools<81" wheel
powershell -ExecutionPolicy Bypass -File .\docker\windows\build.ps1
```

## 启动与验收

用命名卷持久化书库、数据库及 Calibre 和 Talebook 设置。以下示例在容器内完成 HTTP 验证。首次启动通过 `POST /api/admin/install` 传入 `username`、`password`、`email` 和 `title` 初始化管理员。现有 Calibre 书库可放到卷内的 `C:\talebook-data\library`。

```powershell
docker volume create talebook-windows-data
docker run -d --name talebook-windows --isolation=process --network=none --mount 'type=volume,source=talebook-windows-data,target=C:\talebook-data' talebook:windows
docker exec -it talebook-windows powershell.exe -NoProfile
```

在容器内的 PowerShell 使用部署者提供的账号信息完成首次安装。下面的调用只输出安装状态。

```powershell
$username = Read-Host 'Administrator username'
$password = Read-Host 'Administrator password' -AsSecureString
$credential = [pscredential]::new($username, $password)
Invoke-RestMethod http://127.0.0.1:8080/api/admin/install -Method Post -Body @{
  username = $credential.UserName
  password = $credential.GetNetworkCredential().Password
  email = Read-Host 'Administrator email'
  title = Read-Host 'Library title'
} | Select-Object -ExpandProperty err
```

需要发布端口时，用同一命名卷在 Windows NAT 网络中重建容器并设置 `-p 8080:8080`。部署者通过宿主防火墙控制外部访问范围。

烟雾测试用独立容器和临时卷，验证 Qt 平台、首次安装、样书详情和下载，以及重启后的数据持久化。

```powershell
powershell -ExecutionPolicy Bypass -File .\tests\windows\smoke.ps1
```
