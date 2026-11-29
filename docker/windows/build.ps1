param(
    [string]$Tag = 'talebook:windows',
    [string]$WindowsBase = 'mcr.microsoft.com/windows:10.0.17763.8276',
    [string]$CalibreMsi,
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
New-Item -ItemType Directory -Path $context | Out-Null
try {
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
    foreach ($file in 'Dockerfile','start.ps1','start.py') {
        Copy-Item -LiteralPath (Join-Path $PSScriptRoot $file) -Destination $context
    }

    $env:DOCKER_BUILDKIT = '0'
    & docker.exe build --isolation=process --build-arg "WINDOWS_BASE=$WindowsBase" --tag $Tag $context
    if ($LASTEXITCODE -ne 0) { throw "Docker build failed with exit code $LASTEXITCODE." }
} finally {
    $env:DOCKER_BUILDKIT = $previousBuilder
    $resolved = (Resolve-Path -LiteralPath $work).Path
    if ((Split-Path -Parent $resolved) -eq $tempRoot -and $resolved -eq $work) {
        Remove-Item -LiteralPath $resolved -Recurse -Force
    }
}
