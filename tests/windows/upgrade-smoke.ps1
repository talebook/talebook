param(
    [string]$Image = 'talebook:windows-spa',
    [Parameter(Mandatory)][string]$UpgradeExport,
    [string]$Python = 'python.exe',
    [Parameter(Mandatory)][string]$OutputDirectory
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
$fixtureImage = "${id}:fixture"

function Invoke-Docker([string[]]$Arguments) {
    & docker.exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "docker $($Arguments[0]) failed with exit code $LASTEXITCODE." }
}

try {
    & $Python $fixtureScript prepare $fixture $source
    if ($LASTEXITCODE -ne 0) { throw 'Could not generate the signed Windows test releases.' }
    & icacls.exe $fixture /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F'
    if ($LASTEXITCODE -ne 0) { throw 'Could not restrict writes to the test configuration.' }
    & icacls.exe $fixture /setowner '*S-1-5-32-544' /T
    if ($LASTEXITCODE -ne 0) { throw 'Could not protect the test configuration owner.' }

    $context = (New-Item -ItemType Directory -Path (Join-Path $stage 'context')).FullName
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'upgrade_fixture_loader.py'),
        (Join-Path $PSScriptRoot 'upgrade-permissions.ps1') -Destination $context
    $startup = Get-Content -LiteralPath (Join-Path $PSScriptRoot '../../docker/windows/start-upgrade.ps1') -Raw
    $startup.Replace('windows_runtime.py', 'upgrade_fixture_loader.py') |
        Set-Content -LiteralPath (Join-Path $context 'start-upgrade.ps1') -Encoding Ascii
    @(
        "FROM $Image"
        'COPY upgrade_fixture_loader.py upgrade-permissions.ps1 start-upgrade.ps1 C:/talebook-upgrade/'
    ) | Set-Content -LiteralPath (Join-Path $context 'Dockerfile') -Encoding Ascii
    Invoke-Docker @('build', '--isolation=process', '--tag', $fixtureImage, $context)
    Invoke-Docker @(
        'run', '--rm', '--isolation=process', '--network=none', '--user=ContainerAdministrator',
        '--mount', $data, '--mount', $fixtures, '--entrypoint', 'C:\calibre\calibre-debug.exe',
        $fixtureImage, '-e', 'C:\smoke\seed_library.py'
    )
    Invoke-Docker @('run', '-d', '--name', $id, '--isolation=process', '--network=nat',
        '--mount', $data, '--mount', $updates, '--mount', $config, $fixtureImage) | Out-Null
    & node.exe $browserTest $id $fixture $fixtureScript $Python $output
    if ($LASTEXITCODE -ne 0) { throw 'The host browser failed Windows application-upgrade verification.' }
    $ErrorActionPreference = 'Continue'
    $logs = & docker.exe logs $id 2>&1
    $logExit = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    if ($logExit -ne 0 -or !($logs | Select-String -Quiet 'bind\(\).*failed') -or
        !($logs | Select-String -Quiet 'Nginx exited before serving frontend fixture-windows-nginx-fail')) {
        throw 'The expected Nginx bind failure and failed frontend readiness check were not recorded.'
    }
    'Verified actual Nginx bind failure and rollback before accepting the candidate.'
    Invoke-Docker @('exec', '--user', 'NT AUTHORITY\NetworkService', $id,
        'powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', 'C:\talebook-upgrade\upgrade-permissions.ps1')
} catch {
    $failure = $_
    $ErrorActionPreference = 'Continue'
    & docker.exe logs $id 2>&1 | Out-File -LiteralPath (Join-Path $output 'container.log') -Encoding utf8
    & docker.exe cp "${id}:C:\talebook-data\log\talebook.log" (Join-Path $output 'talebook.log') 2>$null
    throw $failure
} finally {
    & docker.exe rm -f $id 2>$null | Out-Null
    & docker.exe volume rm "$id-data" "$id-updates" 2>$null | Out-Null
    & docker.exe image rm $fixtureImage 2>$null | Out-Null
}
