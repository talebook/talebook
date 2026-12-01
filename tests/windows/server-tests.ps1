param(
    [string]$Image = 'talebook:windows-spa',
    [string]$Python = 'python.exe',
    [Parameter(Mandatory)][string]$OutputDirectory,
    [string]$Dependencies,
    [string]$Source = (Join-Path $PSScriptRoot '../..'),
    [string[]]$PytestArgs
)

$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath $Source).Path
$output = (New-Item -ItemType Directory -Path $OutputDirectory -Force).FullName
if (!$Dependencies) {
    $Dependencies = Join-Path $output 'dependencies'
    & $Python -m pip install --target $Dependencies -r (Join-Path $repo 'requirements-test.txt')
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
$packages = (Resolve-Path -LiteralPath $Dependencies).Path
$node = Split-Path -Parent (Get-Command node.exe).Source
$git = Split-Path -Parent (Split-Path -Parent (Get-Command git.exe).Source)
& docker.exe run --rm --isolation=process --network=none --workdir C:\source `
    --mount "type=bind,source=$repo,target=C:\source" `
    --mount "type=bind,source=$packages,target=C:\test-dependencies,readonly" `
    --mount "type=bind,source=$output,target=C:\test-results" `
    --mount "type=bind,source=$node,target=C:\test-node,readonly" `
    --mount "type=bind,source=$git,target=C:\test-git,readonly" `
    --entrypoint C:\calibre\calibre-debug.exe $Image -e C:\source\tests\windows\run_pytest.py -- @PytestArgs
exit $LASTEXITCODE
