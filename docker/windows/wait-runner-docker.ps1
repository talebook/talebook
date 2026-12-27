$ErrorActionPreference = 'Stop'

function Test-WindowsEngine {
    $ErrorActionPreference = 'Continue'
    $platform = & docker.exe version --format '{{.Server.Os}}' 2>$null
    if ($LASTEXITCODE -ne 0) { return $false }
    if ($platform -ne 'windows') { throw "Expected a Windows Docker daemon, got $platform." }
    return $true
}

if (Test-WindowsEngine) { return }

$docker = Get-Service -Name docker -ErrorAction SilentlyContinue
if ($docker -and $docker.Status -eq 'Stopped') {
    Write-Host 'Starting the Docker service installed on the Windows runner.'
    try {
        Start-Service -InputObject $docker
    } catch {
        Write-Warning "Docker service start failed: $($_.Exception.Message)"
    }
}

$deadline = (Get-Date).AddSeconds(90)
do {
    if (Test-WindowsEngine) {
        Write-Host 'Windows Docker Engine is ready.'
        return
    }
    Start-Sleep -Seconds 2
} while ((Get-Date) -lt $deadline)

Get-CimInstance Win32_Service -Filter "Name='docker' OR Name='hns' OR Name='vmcompute'" -ErrorAction SilentlyContinue |
    Format-Table Name,State,StartMode,ExitCode,ServiceSpecificExitCode | Out-Host
Get-WinEvent -FilterHashtable @{LogName='Application'; ProviderName='docker'; StartTime=(Get-Date).AddMinutes(-10)} -ErrorAction SilentlyContinue |
    Where-Object Message -Match 'failed to start daemon|error initializing network controller' |
    Select-Object -First 5 TimeCreated,Message | Format-List | Out-Host
throw 'The Windows Docker Engine did not expose its API after waiting for the runner services.'
