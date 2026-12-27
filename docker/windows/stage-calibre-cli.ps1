param(
    [Parameter(Mandatory)][string]$Archive,
    [Parameter(Mandatory)][string]$Destination,
    [string]$WeasyPrintZip
)

$ErrorActionPreference = 'Stop'
$lock = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'calibre-cli.json') -Raw | ConvertFrom-Json
$archivePath = (Resolve-Path -LiteralPath $Archive).Path
if ((Get-FileHash -LiteralPath $archivePath).Hash -ne $lock.sha256) {
    throw "Calibre CLI $($lock.version) ZIP SHA256 mismatch."
}

if (!$WeasyPrintZip) {
    $WeasyPrintZip = Join-Path (Split-Path -Parent $Destination) 'weasyprint-windows-onedir.zip'
    & curl.exe --fail --location --retry 3 --output $WeasyPrintZip $lock.weasyprint.url
    if ($LASTEXITCODE -ne 0) { throw 'Could not download WeasyPrint for Windows.' }
}
$renderer = (Resolve-Path -LiteralPath $WeasyPrintZip).Path
if ((Get-FileHash -LiteralPath $renderer).Hash -ne $lock.weasyprint.sha256) {
    throw 'WeasyPrint Windows ZIP SHA256 mismatch.'
}

New-Item -ItemType Directory -Path $Destination | Out-Null
& tar.exe -xf $archivePath -C $Destination
if ($LASTEXITCODE -ne 0) { throw 'Could not extract the Calibre CLI ZIP.' }
# Keep the renderer's private DLLs with its executable and outside Calibre's DLL directory.
$pdf = Join-Path $Destination 'weasyprint'
New-Item -ItemType Directory -Path $pdf | Out-Null
& tar.exe -xf $renderer -C $pdf --strip-components 2 'onedir/weasyprint'
if ($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath (Join-Path $pdf 'weasyprint.exe'))) {
    throw 'Could not extract the WeasyPrint Windows onedir package.'
}
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'calibre-cli.json') -Destination $Destination
