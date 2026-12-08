$ErrorActionPreference = 'Stop'
$state = [pscustomobject]@{ Probes = 0; Started = $false }

function docker.exe {
    $state.Probes++
    if (!$state.Started -or $state.Probes -lt 3) {
        $global:LASTEXITCODE = 1
        return
    }
    $global:LASTEXITCODE = 0
    'windows'
}

function Get-Service { [pscustomobject]@{ Status = 'Stopped' } }
function Start-Service { $state.Started = $true }
function Start-Sleep {}

& (Join-Path $PSScriptRoot '../../docker/windows/wait-runner-docker.ps1')
if (!$state.Started -or $state.Probes -ne 3) {
    throw 'The runner did not start the stopped Docker service and retry the unavailable Docker API.'
}
'Verified recovery from an unavailable Docker named pipe.'
