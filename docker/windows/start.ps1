$ErrorActionPreference = 'Stop'
# SPA upgrade images start through the loader. SSR images start the services below.
if (!(Test-Path 'C:\talebook\app\server\index.mjs') -and
    (Test-Path 'C:\talebook-upgrade\image.json') -and (Test-Path 'C:\talebook-upgrade-config\config.json')) {
    & 'C:\talebook-upgrade\start-upgrade.ps1'
    exit $LASTEXITCODE
}
$env:CALIBRE_CONFIG_DIRECTORY = 'C:\talebook-data\calibre'
$env:Path = 'C:\calibre;' + $env:Path
New-Item -ItemType Directory -Path $env:CALIBRE_CONFIG_DIRECTORY -Force | Out-Null

$debug = 'C:\calibre\calibre-debug.exe'
$script = Join-Path $PSScriptRoot 'start.py'
& $debug -e $script -- --syncdb
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$nginx = 'C:\nginx\nginx.exe'
$nginxArgs = @('-p', 'C:/nginx/', '-c', 'C:/talebook/nginx.conf')
& $nginx -t @nginxArgs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$services = @()
try {
    $services += Start-Process -FilePath $debug -ArgumentList @('-e', $script) -PassThru -WindowStyle Hidden
    $ssr = Join-Path $PSScriptRoot 'app\server\index.mjs'
    if (Test-Path -LiteralPath $ssr) {
        $env:NITRO_HOST = '127.0.0.1'
        $env:NITRO_PORT = '9000'
        $services += Start-Process -FilePath (Join-Path $PSScriptRoot 'app\node.exe') -ArgumentList $ssr -PassThru -WindowStyle Hidden
    }
    $services += Start-Process -FilePath $nginx -ArgumentList $nginxArgs -PassThru -WindowStyle Hidden
    # Fail the container if any managed service exits, so the runtime can report or restart it.
    while ($true) {
        foreach ($service in $services) {
            if ($service.HasExited) {
                throw "$($service.ProcessName) exited unexpectedly with code $($service.ExitCode)."
            }
        }
        Start-Sleep -Seconds 1
    }
} finally {
    foreach ($service in $services) {
        if (!$service.HasExited) { $service.Kill(); $service.WaitForExit() }
    }
}
