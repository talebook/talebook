param(
    [string]$Image = 'talebook:windows',
    [string]$LegacyImage,
    [string]$OutputDirectory = (Join-Path $PWD 'windows-smoke-results')
)

$ErrorActionPreference = 'Stop'
$id = 'talebook-smoke-' + [Guid]::NewGuid().ToString('N')
$mount = "type=volume,source=$id,target=C:\talebook-data"
$fixtures = "type=bind,source=$PSScriptRoot,target=C:\smoke,readonly"
$browserTest = Join-Path $PSScriptRoot '../../app/test/windows-container-smoke.mjs'
New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null

function Invoke-Docker([string[]]$Arguments) {
    & docker.exe @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "docker $($Arguments[0]) failed with exit code $LASTEXITCODE."
    }
}

function Test-Web([string]$Phase) {
    $inspection = Invoke-Docker @('inspect', $id) | Out-String | ConvertFrom-Json
    $ip = $inspection[0].NetworkSettings.Networks.nat.IPAddress
    if (!$ip) { throw 'The Windows NAT network did not allocate an address.' }
    & node.exe $browserTest "http://${ip}:8080" $Phase $OutputDirectory
    if ($LASTEXITCODE -ne 0) { throw "Host-browser verification failed during $Phase." }
}

function Start-Container([string]$ContainerImage) {
    Invoke-Docker @(
        'run', '-d', '--name', $id, '--isolation=process', '--network=nat',
        '--env', 'QWEN3TTS_BASE_URL=http://127.0.0.1:8765',
        '--mount', $mount, '--mount', $fixtures, $ContainerImage
    ) | Out-Null
}

Invoke-Docker @('volume', 'create', $id) | Out-Null
try {
    Invoke-Docker @(
        'run', '--rm', '--isolation=process', '--network=none', '--user=ContainerAdministrator',
        '--mount', $mount, '--mount', $fixtures, '--entrypoint', 'C:\calibre\calibre-debug.exe',
        $Image, '-e', 'C:\smoke\seed_library.py'
    )
    if ($LegacyImage) { Start-Container $LegacyImage } else { Start-Container $Image }
    Test-Web 'first-install'
    Invoke-Docker @('restart', $id) | Out-Null
    Test-Web 'after-restart'
    $fixtureArgs = @('exec', $id, 'powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass',
        '-File', 'C:\smoke\persistence-fixture.ps1')
    if (!$LegacyImage) { $fixtureArgs += '-EmulateLegacy' }
    Invoke-Docker $fixtureArgs
    $migrate = Join-Path $PSScriptRoot '../../docker/windows/migrate-webdav.ps1'
    foreach ($copy in 1, 2) {
        & $migrate -Container $id
        if ($LASTEXITCODE -ne 0) { throw "WebDAV migration run $copy failed." }
    }
    Invoke-Docker @('rm', '-f', $id) | Out-Null
    # Reuse the same data volume to verify persisted state after replacing the container.
    Start-Container $Image
    Invoke-Docker @('exec', '-d', $id, 'C:\calibre\calibre-debug.exe', '-e', 'C:\smoke\audiobook_provider.py')
    Test-Web 'after-recreate'
    'Host browser verified first installation, restart and recreation using the same data volume.'
} catch {
    $failure = $_
    $ErrorActionPreference = 'Continue'
    & docker.exe logs $id 2>&1 | Out-File -LiteralPath (Join-Path $OutputDirectory 'container.log') -Encoding utf8
    throw $failure
} finally {
    & docker.exe rm -f $id 2>$null | Out-Null
    & docker.exe volume rm $id 2>$null | Out-Null
}
