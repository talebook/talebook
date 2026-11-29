param(
    [string]$Image = 'talebook:windows',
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

Invoke-Docker @('volume', 'create', $id) | Out-Null
try {
    Invoke-Docker @(
        'run', '--rm', '--isolation=process', '--network=none', '--user=ContainerAdministrator',
        '--mount', $mount, '--mount', $fixtures, '--entrypoint', 'C:\calibre\calibre-debug.exe',
        $Image, '-e', 'C:\smoke\seed_library.py'
    )
    Invoke-Docker @(
        'run', '-d', '--name', $id, '--isolation=process', '--network=nat', '--mount', $mount, $Image
    ) | Out-Null
    Test-Web 'first-install'
    Invoke-Docker @('restart', $id) | Out-Null
    Test-Web 'after-restart'
    'Host browser verified first installation, sample reading and persistence after container restart.'
} catch {
    $failure = $_
    $ErrorActionPreference = 'Continue'
    & docker.exe logs $id 2>&1 | Out-File -LiteralPath (Join-Path $OutputDirectory 'container.log') -Encoding utf8
    throw $failure
} finally {
    & docker.exe rm -f $id 2>$null | Out-Null
    & docker.exe volume rm $id 2>$null | Out-Null
}
