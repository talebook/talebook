param([switch]$EmulateLegacy)

$ErrorActionPreference = 'Stop'
if ($EmulateLegacy) {
    $legacy = 'C:\data\reader'
    New-Item -ItemType Directory -Path $legacy -Force | Out-Null
    $current = 'C:\talebook-data\webdav\reader'
    Get-ChildItem -LiteralPath $current -Force | Copy-Item -Destination $legacy -Recurse
    Rename-Item -LiteralPath $current -NewName 'fixture-original'
}
$data = 'C:\talebook-data'
$logs = Join-Path $data 'log'
$logos = Join-Path $data 'logo'
New-Item -ItemType Directory -Path $logs,$logos -Force | Out-Null
Add-Content -LiteralPath (Join-Path $logs 'talebook.log') -Value 'Windows persistence fixture' -Encoding Ascii
$png = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/B9sAAAAASUVORK5CYII='
[IO.File]::WriteAllBytes((Join-Path $logos 'link.png'), [Convert]::FromBase64String($png))
