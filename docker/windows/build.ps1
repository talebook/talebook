param(
    [string]$Tag = 'talebook:windows',
    [string]$WindowsBase = 'mcr.microsoft.com/windows/server:ltsc2022',
    [ValidateSet('spa','ssr')]
    [string]$Frontend = 'spa',
    [string]$CalibreMsi,
    [string]$NginxZip,
    [string]$Python
)

$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$engineOs = & docker.exe info --format '{{.OSType}}'
if ($LASTEXITCODE -ne 0 -or $engineOs -ne 'windows') {
    throw 'Build requires a Docker engine in Windows containers mode.'
}

$pythonArgs = @()
if (!$Python) {
    $Python = 'py.exe'
    $pythonArgs = @('-3.11')
}
& $Python @pythonArgs -c "import sys, struct; sys.exit(sys.version_info[:2] != (3, 11) or struct.calcsize('P') != 8)"
if ($LASTEXITCODE -ne 0) { throw 'Specify a Windows x64 CPython 3.11 interpreter with pip, setuptools and wheel.' }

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

    & $Python @pythonArgs -m pip install --no-build-isolation --no-deps --requirement (Join-Path $PSScriptRoot 'requirements.lock') --target (Join-Path $context 'dependencies')
    if ($LASTEXITCODE -ne 0) { throw 'Could not install the Windows backend dependencies.' }

    & robocopy.exe (Join-Path $repo 'webserver') (Join-Path $context 'webserver') /E /R:1 /W:1 /NFL /NDL /NJH /NJS /NP /XD __pycache__ /XF *.pyc auto.py manual.py
    if ($LASTEXITCODE -ge 8) { throw 'Could not stage the Talebook backend.' }
    Copy-Item -LiteralPath (Join-Path $repo 'server.py') -Destination $context
    foreach ($file in 'Dockerfile','start.ps1','start.py','nginx.conf') {
        Copy-Item -LiteralPath (Join-Path $PSScriptRoot $file) -Destination $context
    }

    $env:DOCKER_BUILDKIT = '0'
    & docker.exe build --isolation=process --build-arg "WINDOWS_BASE=$WindowsBase" --tag $Tag $context
    if ($LASTEXITCODE -ne 0) { throw "Docker build failed with exit code $LASTEXITCODE." }
} finally {
    $env:DOCKER_BUILDKIT = $previousBuilder
    $env:API_URL = $previousApi
    $env:TALEBOOK_BASE_PATH = $previousBasePath
    $resolved = (Resolve-Path -LiteralPath $work).Path
    if ((Split-Path -Parent $resolved) -eq $tempRoot -and $resolved -eq $work) {
        Remove-Item -LiteralPath $resolved -Recurse -Force
    }
}
