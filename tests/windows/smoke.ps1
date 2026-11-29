param([string]$Image = 'talebook:windows')

$ErrorActionPreference = 'Stop'
$id = 'talebook-smoke-' + [Guid]::NewGuid().ToString('N')
$mount = "type=volume,source=$id,target=C:\talebook-data"
$fixtures = "type=bind,source=$PSScriptRoot,target=C:\smoke,readonly"

function Invoke-Docker([string[]]$Arguments) {
    & docker.exe @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "docker $($Arguments[0]) failed with exit code $LASTEXITCODE."
    }
}

function Invoke-InContainer([string]$Script) {
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($Script))
    Invoke-Docker @('exec', $id, 'powershell.exe', '-NoLogo', '-NoProfile', '-NonInteractive', '-OutputFormat', 'Text', '-EncodedCommand', $encoded)
}

$waitForServer = @'
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$url = 'http://127.0.0.1:8080'
for ($attempt = 0; $attempt -lt 45; $attempt++) {
    try {
        $install = Invoke-RestMethod "$url/api/admin/install" -UseBasicParsing -TimeoutSec 2
        break
    } catch {
        Start-Sleep -Seconds 1
    }
}
if (!$install) { throw 'Talebook did not become ready.' }
'@

$firstSetup = @'
if ($install.err -ne 'not_intalled') { throw 'Expected the first-install API.' }
$result = Invoke-RestMethod "$url/api/admin/install" -UseBasicParsing -Method Post -Body @{
    username = 'tb569'
    password = 'Tb569SmokeTest9'
    email = 'tb569@example.com'
    title = 'Windows smoke library'
}
if ($result.err -ne 'ok') { throw "First install failed: $($result.err)" }
'@

$checkInstalled = @'
if ($install.err -ne 'installed') { throw 'Installation did not survive restart.' }
'@

$checkSample = @'
$detail = Invoke-WebRequest "$url/api/book/1" -UseBasicParsing
$result = $detail.Content | ConvertFrom-Json
if ($detail.StatusCode -ne 200 -or $result.err -ne 'ok' -or
    $result.book.title -ne 'Windows Container Sample' -or $result.book.authors[0] -ne 'Talebook QA') {
    throw 'Unexpected book detail response.'
}
$download = Invoke-WebRequest "$url/api/book/1.txt" -UseBasicParsing -OutFile C:/talebook-data/download.txt -PassThru
$expected = (Get-FileHash -LiteralPath C:/talebook-data/sample.txt).Hash
$actual = (Get-FileHash -LiteralPath C:/talebook-data/download.txt).Hash
if ($download.StatusCode -ne 200 -or $actual -ne $expected) { throw 'Downloaded bytes did not match.' }
"Book detail and TXT download both HTTP 200. TXT SHA256=$actual"
'@

Invoke-Docker @('volume', 'create', $id) | Out-Null
try {
    Invoke-Docker @(
        'run', '--rm', '--isolation=process', '--network=none', '--user=ContainerAdministrator',
        '--mount', $mount, '--mount', $fixtures, '--entrypoint', 'C:\calibre\calibre-debug.exe',
        $Image, '-e', 'C:\smoke\seed_library.py'
    )
    Invoke-Docker @(
        'run', '-d', '--name', $id, '--isolation=process', '--network=none', '--mount', $mount, $Image
    ) | Out-Null
    Invoke-InContainer ($waitForServer + "`n" + $firstSetup + "`n" + $checkSample)
    Invoke-Docker @('restart', $id) | Out-Null
    Invoke-InContainer ($waitForServer + "`n" + $checkInstalled + "`n" + $checkSample)
    'Installation and sample library survived restart.'
} catch {
    & docker.exe logs $id
    throw
} finally {
    & docker.exe rm -f $id 2>$null | Out-Null
    & docker.exe volume rm $id 2>$null | Out-Null
}
