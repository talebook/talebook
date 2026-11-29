$ErrorActionPreference = 'Stop'
$env:CALIBRE_CONFIG_DIRECTORY = 'C:\talebook-data\calibre'
$env:Path = 'C:\calibre;' + $env:Path
New-Item -ItemType Directory -Path $env:CALIBRE_CONFIG_DIRECTORY -Force | Out-Null

$debug = 'C:\calibre\calibre-debug.exe'
$script = Join-Path $PSScriptRoot 'start.py'
& $debug -e $script -- --syncdb
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

& $debug -e $script
exit $LASTEXITCODE
