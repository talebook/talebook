param(
    [Parameter(Mandatory)][string]$Container,
    [string]$SyncFolderName = 'reader'
)

$ErrorActionPreference = 'Stop'
if ([string]::IsNullOrWhiteSpace($SyncFolderName) -or
    $SyncFolderName.IndexOfAny([IO.Path]::GetInvalidFileNameChars()) -ge 0 -or
    $SyncFolderName.EndsWith('.') -or $SyncFolderName.EndsWith(' ') -or
    $SyncFolderName -match '^(CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])(\.|$)') {
    throw 'Specify the existing WebDAV sync folder name as a single Windows directory name.'
}

$info = & docker.exe inspect --type container -- $Container | Out-String | ConvertFrom-Json
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
if (!$info.State.Running -or !($info.Mounts | Where-Object { $_.Destination -eq 'C:\talebook-data' -and $_.RW })) {
    throw 'Migration requires the running legacy container with its writable C:\talebook-data mount.'
}

$migration = @'
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
function Assert-Plain($Item) {
    if ($Item.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "WebDAV migration cannot follow a reparse point: $($Item.FullName)"
    }
}

function Copy-SyncTree([string]$Source, [string]$Destination) {
    Assert-Plain (Get-Item -LiteralPath $Source -Force)
    [IO.Directory]::CreateDirectory($Destination) | Out-Null
    Assert-Plain (Get-Item -LiteralPath $Destination -Force)
    foreach ($item in Get-ChildItem -LiteralPath $Source -Force) {
        Assert-Plain $item
        $target = Join-Path $Destination $item.Name
        if ($item.PSIsContainer) {
            Copy-SyncTree $item.FullName $target
        } elseif (Test-Path -LiteralPath $target) {
            # Reruns may encounter a completed copy. Keep matching files and stop on conflicts.
            Assert-Plain (Get-Item -LiteralPath $target -Force)
            if (!(Test-Path -LiteralPath $target -PathType Leaf) -or
                (Get-FileHash -LiteralPath $target).Hash -ne (Get-FileHash -LiteralPath $item.FullName).Hash) {
                throw "WebDAV file conflicts with existing data: $target"
            }
        } else {
            # Publish only a complete copy, using a temporary file on the destination volume.
            $temporary = Join-Path $Destination ([guid]::NewGuid().ToString('N') + '.tmp')
            try {
                [IO.File]::Copy($item.FullName, $temporary)
                [IO.File]::Move($temporary, $target)
            } finally {
                [IO.File]::Delete($temporary)
            }
        }
    }
}

$source = Join-Path 'C:\data' $env:TALEBOOK_LEGACY_SYNC_NAME
if (!(Test-Path -LiteralPath $source -PathType Container)) {
    throw "The legacy sync directory does not exist: $source"
}
Assert-Plain (Get-Item -LiteralPath 'C:\data' -Force)
$storage = 'C:\talebook-data\webdav'
[IO.Directory]::CreateDirectory($storage) | Out-Null
Assert-Plain (Get-Item -LiteralPath $storage -Force)
Copy-SyncTree $source (Join-Path $storage $env:TALEBOOK_LEGACY_SYNC_NAME)
Write-Output 'Legacy WebDAV files copied to the mounted data volume.'
'@
$encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($migration))
& docker.exe exec --user ContainerAdministrator --env "TALEBOOK_LEGACY_SYNC_NAME=$SyncFolderName" -- $Container powershell.exe -NoProfile -NonInteractive -EncodedCommand $encoded
exit $LASTEXITCODE
