$ErrorActionPreference = 'Stop'
foreach ($path in 'C:\talebook-updates\active.json', 'C:\talebook-upgrade\run\current.json',
    'C:\talebook-upgrade\image.json', 'C:\talebook-upgrade-config\config.json', 'C:\calibre\calibre-debug.exe',
    'C:\talebook-updates\releases\cccccccccccccccccccccccccccccccccccccccc\server.py') {
    try {
        $stream = [IO.File]::Open($path, 'Open', 'Write', 'ReadWrite')
        $stream.Dispose()
        throw "The application can write $path."
    } catch [UnauthorizedAccessException] {
        "Application write denied at $path"
    }
}
$ErrorActionPreference = 'Continue'
$serviceControl = & sc.exe stop TalebookUpgradeApp 2>&1 | Out-String
if ($LASTEXITCODE -ne 5) { throw "Expected access denied when stopping the application service: $serviceControl" }
'Application cannot control its supervisor service'
