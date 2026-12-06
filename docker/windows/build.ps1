param(
    [string]$Tag = 'talebook:windows',
    [string]$WindowsBase,
    [ValidateSet('spa','ssr')]
    [string]$Frontend = 'spa',
    [string]$CalibreMsi,
    [string]$CalibreCliZip,
    [string]$WeasyPrintZip,
    [string]$NginxZip,
    [string]$FfmpegZip,
    [string]$Python,
    [string]$Version,
    [string]$Commit,
    [long]$Sequence,
    [string]$UpgradeExport,
    [switch]$ServerCore
)

$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
if (!$CalibreCliZip -and !$CalibreMsi) { $CalibreCliZip = $env:TALEBOOK_CALIBRE_CLI_ZIP }
if ($CalibreCliZip -and $CalibreMsi) { throw 'Choose either the Calibre CLI ZIP or the official MSI.' }
if ($ServerCore -and (!$CalibreCliZip -or $WindowsBase)) {
    throw 'ServerCore requires the Calibre CLI ZIP and selects its own Windows base image.'
}
if (!$WindowsBase) {
    # Server Core is opt-in because it targets a different host build than the release image.
    $baseFile = if ($ServerCore) { 'servercore-image.txt' } else { 'base-image.txt' }
    $baseRepository = if ($ServerCore) { 'servercore' } else { 'server' }
    $WindowsBase = (Get-Content -LiteralPath (Join-Path $PSScriptRoot $baseFile) -Raw).Trim()
    if ($WindowsBase -notmatch "^mcr\.microsoft\.com/windows/$baseRepository@sha256:[0-9a-f]{64}$") {
        throw 'The repository Windows base image must be pinned by digest.'
    }
}
$engineOs = & docker.exe info --format '{{.OSType}}'
if ($LASTEXITCODE -ne 0 -or $engineOs -ne 'windows') {
    throw 'Build requires a Docker engine in Windows containers mode.'
}

$pythonArgs = @()
# Native wheels must match the Python embedded in the selected Calibre package.
$pythonVersion = if ($CalibreCliZip) { '3.14' } else { '3.11' }
$pythonMinor = [int]($pythonVersion.Split('.')[1])
if (!$Python) {
    $Python = 'py.exe'
    $pythonArgs = @("-$pythonVersion")
}
& $Python @pythonArgs -c "import sys, struct; sys.exit(sys.version_info[:2] != (3, $pythonMinor) or struct.calcsize('P') != 8)"
if ($LASTEXITCODE -ne 0) { throw "Specify a Windows x64 CPython $pythonVersion interpreter with pip, setuptools and wheel." }

$tempRoot = (Resolve-Path -LiteralPath ([IO.Path]::GetTempPath())).Path
$work = Join-Path $tempRoot ('talebook-' + [IO.Path]::GetRandomFileName())
$context = Join-Path $work 'context'
$previousBuilder = $env:DOCKER_BUILDKIT
$previousApi = $env:API_URL
$previousBasePath = $env:TALEBOOK_BASE_PATH
New-Item -ItemType Directory -Path $context | Out-Null
try {
    $app = Join-Path $repo 'app'
    Push-Location $app
    try {
        $env:API_URL = 'http://127.0.0.1:8000'
        $env:TALEBOOK_BASE_PATH = ''
        & npm.cmd ci --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { throw 'Could not install the Nuxt dependencies.' }
        $task = if ($Frontend -eq 'ssr') { 'build' } else { 'build-spa' }
        & npm.cmd run $task
        if ($LASTEXITCODE -ne 0) { throw "Could not build the $Frontend frontend." }
    } finally {
        Pop-Location
    }
    $output = Join-Path $app '.output'
    $frontendDir = Join-Path $context 'frontend'
    & robocopy.exe (Join-Path $output 'public') (Join-Path $frontendDir 'public') /E /R:1 /W:1 /NFL /NDL /NJH /NJS /NP
    if ($LASTEXITCODE -ge 8) { throw 'Could not stage the Nuxt public assets.' }
    if ($Frontend -eq 'ssr') {
        & robocopy.exe (Join-Path $output 'server') (Join-Path $frontendDir 'server') /E /R:1 /W:1 /NFL /NDL /NJH /NJS /NP
        if ($LASTEXITCODE -ge 8) { throw 'Could not stage the Nitro server.' }
        Copy-Item -LiteralPath (Get-Command node.exe).Source -Destination $frontendDir
        $frontendConfig = @'
location / { try_files $uri @nuxt; }
location @nuxt { proxy_pass http://127.0.0.1:9000; }
'@
    } else {
        $public = Join-Path $frontendDir 'public'
        $index = Join-Path $public 'index.html'
        if (!(Test-Path -LiteralPath $index)) {
            Copy-Item -LiteralPath (Join-Path $public '200.html') -Destination $index
        }
        $frontendConfig = 'location / { try_files $uri $uri/index.html /index.html; }'
    }
    $frontendConfig | Set-Content -LiteralPath (Join-Path $context 'frontend.conf') -Encoding ASCII

    if ($NginxZip) {
        $nginxArchive = (Resolve-Path -LiteralPath $NginxZip).Path
    } else {
        $nginxArchive = Join-Path $work 'nginx-1.30.8.zip'
        & curl.exe --fail --location --retry 3 --output $nginxArchive https://nginx.org/download/nginx-1.30.8.zip
        if ($LASTEXITCODE -ne 0) { throw 'Could not download Nginx for Windows.' }
    }
    if ((Get-FileHash -LiteralPath $nginxArchive -Algorithm SHA256).Hash -ne 'CCD0C03FF665D4534E6595E455624EDEDC9EEB11A81A6A128920FCC928BE1151') {
        throw 'Nginx Windows ZIP SHA256 mismatch.'
    }
    Expand-Archive -LiteralPath $nginxArchive -DestinationPath $work
    Rename-Item -LiteralPath (Join-Path $work 'nginx-1.30.8') -NewName 'nginx'
    & robocopy.exe (Join-Path $work 'nginx') (Join-Path $context 'nginx') /E /R:1 /W:1 /NFL /NDL /NJH /NJS /NP
    if ($LASTEXITCODE -ge 8) { throw 'Could not stage Nginx.' }

    $ffmpegName = 'ffmpeg-9.1-essentials_build'
    if ($FfmpegZip) {
        $ffmpegArchive = (Resolve-Path -LiteralPath $FfmpegZip).Path
    } else {
        $ffmpegArchive = Join-Path $work "$ffmpegName.zip"
        & curl.exe --fail --location --retry 3 --output $ffmpegArchive "https://github.com/GyanD/codexffmpeg/releases/download/9.1/$ffmpegName.zip"
        if ($LASTEXITCODE -ne 0) { throw 'Could not download FFmpeg for Windows.' }
    }
    if ((Get-FileHash -LiteralPath $ffmpegArchive -Algorithm SHA256).Hash -ne 'B9BBBB3ACECE000CBEEC994F856649354E52C773807841E78908374B24D658FD') {
        throw 'FFmpeg Windows ZIP SHA256 mismatch.'
    }
    Expand-Archive -LiteralPath $ffmpegArchive -DestinationPath $work
    $ffmpegSource = Join-Path $work $ffmpegName
    $ffmpeg = New-Item -ItemType Directory -Path (Join-Path $context 'ffmpeg')
    foreach ($file in 'bin/ffmpeg.exe','bin/ffprobe.exe','LICENSE') {
        Copy-Item -LiteralPath (Join-Path $ffmpegSource $file) -Destination $ffmpeg.FullName
    }

    if ($CalibreCliZip) {
        & (Join-Path $PSScriptRoot 'stage-calibre-cli.ps1') -Archive $CalibreCliZip -Destination (Join-Path $context 'calibre') -WeasyPrintZip $WeasyPrintZip
        $expected = (Get-Content -LiteralPath (Join-Path $PSScriptRoot 'calibre-cli.json') -Raw | ConvertFrom-Json).sha256
    } else {
        if ($CalibreMsi) {
            $msi = (Resolve-Path -LiteralPath $CalibreMsi).Path
        } else {
            $msi = Join-Path $work 'calibre-64bit-8.5.0.msi'
            $url = 'https://download.calibre-ebook.com/8.5.0/calibre-64bit-8.5.0.msi'
            & curl.exe --fail --location --retry 3 --output $msi $url
            if ($LASTEXITCODE -ne 0) { throw 'Could not download the official Calibre installer.' }
        }
        $expected = 'E9789C7B3A0F9A7E4D0712C802F14E3EC528AC12D49781690872A6B9C16F3A54'
        if ((Get-FileHash -LiteralPath $msi -Algorithm SHA256).Hash -ne $expected) {
            throw 'Calibre 8.5.0 MSI SHA256 mismatch.'
        }
        $extract = Join-Path $work 'extract'
        $msiArgs = '/a "{0}" /qn TARGETDIR="{1}"' -f $msi,$extract
        $installer = Start-Process -FilePath msiexec.exe -ArgumentList $msiArgs -Wait -PassThru -WindowStyle Hidden
        if ($installer.ExitCode -ne 0) { throw "Calibre MSI extraction failed with exit code $($installer.ExitCode)." }
        $calibre = Join-Path $extract 'PFiles64/Calibre2'
        if (!(Test-Path -LiteralPath (Join-Path $calibre 'calibre-debug.exe'))) {
            throw 'The Calibre MSI did not extract the expected Windows layout.'
        }
        & robocopy.exe $calibre (Join-Path $context 'calibre') /E /R:1 /W:1 /NFL /NDL /NJH /NJS /NP
        if ($LASTEXITCODE -ge 8) { throw 'Could not stage the Calibre runtime.' }
    }

    $dependencies = Join-Path $context 'dependencies'
    & $Python @pythonArgs -m pip install --no-build-isolation --no-deps --requirement (Join-Path $PSScriptRoot 'requirements.lock') --target $dependencies
    if ($LASTEXITCODE -ne 0) { throw 'Could not install the Windows backend dependencies.' }
    $voicebook = @(Get-Content -LiteralPath (Join-Path $repo 'requirements.txt') | Where-Object { $_ -match '^voicebook-tool @ https://github\.com/talebook/voicebook/archive/[0-9a-f]{40}\.tar\.gz$' })
    if ($voicebook.Count -ne 1) { throw 'Expected one commit-pinned Voicebook requirement.' }
    # Use the same build tools for Voicebook and the locked Windows dependencies.
    & $Python @pythonArgs -m pip install --no-build-isolation --no-deps --target $dependencies $voicebook[0]
    if ($LASTEXITCODE -ne 0) { throw 'Could not install Voicebook for Windows.' }

    & robocopy.exe (Join-Path $repo 'webserver') (Join-Path $context 'webserver') /E /R:1 /W:1 /NFL /NDL /NJH /NJS /NP /XD __pycache__ /XF *.pyc auto.py manual.py
    if ($LASTEXITCODE -ge 8) { throw 'Could not stage the Talebook backend.' }
    Copy-Item -LiteralPath (Join-Path $repo 'server.py') -Destination $context
    foreach ($file in 'Dockerfile','start.ps1','start.py','voicebook.py','nginx.conf') {
        Copy-Item -LiteralPath (Join-Path $PSScriptRoot $file) -Destination $context
    }

    $upgrade = Join-Path $context 'upgrade'
    New-Item -ItemType Directory -Path $upgrade | Out-Null
    if ($Frontend -eq 'spa') {
        if (!$Version) { $Version = & git -C $repo describe --tags --always }
        if (!$Commit) { $Commit = & git -C $repo rev-parse HEAD }
        if (!$Sequence) { $Sequence = [long](& git -C $repo show -s --format=%ct HEAD) }
        $baseId = & docker.exe image inspect --format '{{.Id}}' $WindowsBase
        if ($LASTEXITCODE -ne 0) {
            & docker.exe pull $WindowsBase
            if ($LASTEXITCODE -ne 0) { throw 'Could not pull the Windows base image.' }
            $baseId = & docker.exe image inspect --format '{{.Id}}' $WindowsBase
            if ($LASTEXITCODE -ne 0) { throw 'Could not inspect the Windows base image.' }
        }
        $tools = Join-Path $repo 'scripts/upgrade'
        foreach ($file in 'executor.py','protocol.py','windows_runtime.py','check_database.py') {
            Copy-Item -LiteralPath (Join-Path $tools $file) -Destination $upgrade
        }
        Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'start-upgrade.ps1') -Destination $upgrade
        Add-Type -Path (Join-Path $PSScriptRoot 'AppService.cs') -ReferencedAssemblies System.ServiceProcess.dll -OutputType ConsoleApplication -OutputAssembly (Join-Path $upgrade 'AppService.exe')
        & $Python @pythonArgs (Join-Path $tools 'windows_image.py') $repo $context $baseId $expected (Get-FileHash -LiteralPath $nginxArchive).Hash $voicebook[0] $Version $Sequence $Commit
        if ($LASTEXITCODE -ne 0) { throw 'Could not stamp the Windows SPA image.' }
    }

    $env:DOCKER_BUILDKIT = '0'
    & docker.exe build --isolation=process --build-arg "WINDOWS_BASE=$WindowsBase" --tag $Tag $context
    if ($LASTEXITCODE -ne 0) { throw "Docker build failed with exit code $LASTEXITCODE." }
    if ($UpgradeExport) {
        if ($Frontend -ne 'spa' -or (Test-Path -LiteralPath $UpgradeExport)) {
            throw 'UpgradeExport needs an unused destination and a Windows SPA build.'
        }
        New-Item -ItemType Directory -Path (Join-Path $UpgradeExport 'app') | Out-Null
        Copy-Item -LiteralPath (Join-Path $context 'server.py'),(Join-Path $upgrade 'image.json') -Destination $UpgradeExport
        # The Windows SPA launcher serves the public assets of installed releases from app/dist.
        foreach ($item in @(@('webserver','webserver'), @('frontend/public','app/dist'))) {
            & robocopy.exe (Join-Path $context $item[0]) (Join-Path $UpgradeExport $item[1]) /E /R:1 /W:1 /NFL /NDL /NJH /NJS /NP
            if ($LASTEXITCODE -ge 8) { throw "Could not export $($item[0])." }
        }
    }
} finally {
    $env:DOCKER_BUILDKIT = $previousBuilder
    $env:API_URL = $previousApi
    $env:TALEBOOK_BASE_PATH = $previousBasePath
    $resolved = (Resolve-Path -LiteralPath $work).Path
    if ((Split-Path -Parent $resolved) -eq $tempRoot -and $resolved -eq $work) {
        Remove-Item -LiteralPath $resolved -Recurse -Force
    }
}
exit 0
