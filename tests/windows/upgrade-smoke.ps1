param(
    [string]$Image = 'talebook:windows-spa',
    [Parameter(Mandatory)][string]$UpgradeExport,
    [string]$Python = 'python.exe',
    [Parameter(Mandatory)][string]$OutputDirectory,
    [string]$FixtureImage
)

$ErrorActionPreference = 'Stop'
$id = 'talebook-upgrade-' + [Guid]::NewGuid().ToString('N')
$data = "type=volume,source=$id-data,target=C:\talebook-data"
$updates = "type=volume,source=$id-updates,target=C:\talebook-updates"
$fixtures = "type=bind,source=$PSScriptRoot,target=C:\smoke,readonly"
$source = (Resolve-Path -LiteralPath $UpgradeExport).Path
$output = (New-Item -ItemType Directory -Path $OutputDirectory -Force).FullName
$stage = (New-Item -ItemType Directory -Path (Join-Path $output ([IO.Path]::GetRandomFileName()))).FullName
$fixture = Join-Path $stage 'fixture'
$config = "type=bind,source=$fixture,target=C:\talebook-upgrade-config,readonly"
$browserTest = Join-Path $PSScriptRoot '../../app/test/windows-application-upgrade.mjs'
$fixtureScript = Join-Path $PSScriptRoot 'upgrade_fixture.py'
$createImage = !$FixtureImage
if ($createImage) { $FixtureImage = "${id}:fixture" }

function Invoke-Docker([string[]]$Arguments) {
    & docker.exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "docker $($Arguments[0]) failed with exit code $LASTEXITCODE." }
}

try {
    & $Python $fixtureScript prepare $fixture $source
    if ($LASTEXITCODE -ne 0) { throw 'Could not generate the signed Windows test releases.' }
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'upgrade-permissions.ps1') -Destination (Join-Path $fixture 'permissions.ps1')
    & icacls.exe $fixture /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F'
    if ($LASTEXITCODE -ne 0) { throw 'Could not restrict writes to the test configuration.' }
    & icacls.exe $fixture /setowner '*S-1-5-32-544' /T
    if ($LASTEXITCODE -ne 0) { throw 'Could not protect the test configuration owner.' }

    if ($createImage) {
        $context = (New-Item -ItemType Directory -Path (Join-Path $stage 'context')).FullName
        Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'upgrade_fixture_loader.py') -Destination $context
        $startup = Get-Content -LiteralPath (Join-Path $PSScriptRoot '../../docker/windows/start-upgrade.ps1') -Raw
        $startup.Replace('windows_runtime.py', 'upgrade_fixture_loader.py') |
            Set-Content -LiteralPath (Join-Path $context 'start-upgrade.ps1') -Encoding Ascii
        "FROM $Image`nCOPY upgrade_fixture_loader.py start-upgrade.ps1 C:/talebook-upgrade/" |
            Set-Content -LiteralPath (Join-Path $context 'Dockerfile') -Encoding Ascii
        Invoke-Docker @('build', '--isolation=process', '--tag', $FixtureImage, $context)
    }
    Invoke-Docker @(
        'run', '--rm', '--isolation=process', '--network=none', '--user=ContainerAdministrator',
        '--mount', $data, '--mount', $fixtures, '--entrypoint', 'C:\calibre\calibre-debug.exe',
        $FixtureImage, '-e', 'C:\smoke\seed_library.py'
    )
    Invoke-Docker @('run', '-d', '--name', $id, '--isolation=process', '--network=nat',
        '--mount', $data, '--mount', $updates, '--mount', $config, $FixtureImage) | Out-Null
    & node.exe $browserTest $id $fixture $fixtureScript $Python $output
    if ($LASTEXITCODE -ne 0) { throw 'The host browser failed Windows application-upgrade verification.' }
    Invoke-Docker @('exec', '--user', 'NT AUTHORITY\NetworkService', $id,
        'powershell.exe', '-NoProfile', '-File', 'C:\talebook-upgrade-config\permissions.ps1')
} catch {
    $failure = $_
    $ErrorActionPreference = 'Continue'
    & docker.exe logs $id 2>&1 | Out-File -LiteralPath (Join-Path $output 'container.log') -Encoding utf8
    throw $failure
} finally {
    & docker.exe rm -f $id 2>$null | Out-Null
    & docker.exe volume rm "$id-data" "$id-updates" 2>$null | Out-Null
    if ($createImage) { & docker.exe image rm $FixtureImage 2>$null | Out-Null }
}
