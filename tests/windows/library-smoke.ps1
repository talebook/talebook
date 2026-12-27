param(
    [Parameter(Mandatory)][string]$Image,
    [Parameter(Mandatory)][int]$HostBuild,
    [Parameter(Mandatory)][int]$ImageBuild,
    [ValidateSet('process','hyperv')][string]$Isolation = 'process',
    [string]$ExpectedId,
    [switch]$Pull
)

$ErrorActionPreference = 'Stop'
$hostVersion = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
if ([int]$hostVersion.CurrentBuildNumber -ne $HostBuild) {
    throw "Required Windows build $HostBuild, found $($hostVersion.CurrentBuildNumber)."
}
if ($Isolation -eq 'hyperv' -and (Get-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V).State -ne 'Enabled') {
    throw 'The Hyper-V isolation row requires Hyper-V on the matching Windows host.'
}

function Engine {
    & docker.exe @args
    if ($LASTEXITCODE -ne 0) { throw "docker $($args[0]) failed ($LASTEXITCODE)." }
}

$os = Engine version --format '{{.Server.Os}}'
if ($os -ne 'windows') { throw 'The host must run Docker in Windows containers mode.' }
if ($Pull) { Engine pull $Image }
$raw = Engine image inspect $Image
$info = @(($raw -join [Environment]::NewLine) | ConvertFrom-Json)[0]
if ($info.Os -ne 'windows' -or $info.Architecture -ne 'amd64' -or ([version]$info.OsVersion).Build -ne $ImageBuild) {
    throw "Docker selected $($info.Os)/$($info.Architecture) $($info.OsVersion), expected Windows amd64 build $ImageBuild."
}
if ($ExpectedId -and $info.Id -ne $ExpectedId) { throw 'Docker selected a different image configuration digest.' }
Engine run --rm "--isolation=$Isolation" --entrypoint 'C:\calibre\calibre-debug.exe' $Image --version

$name = 'talebook-library-' + [Guid]::NewGuid().ToString('N')
$temp = [IO.Path]::GetTempPath()
$sample = Join-Path $temp "$name.txt"
$download = Join-Path $temp "$name.download"
$cookie = Join-Path $temp "$name.cookies"
$user = 'library-smoke'
$password = 'Aa1' + [Guid]::NewGuid().ToString('N').Substring(0, 10)
$mount = "type=volume,source=$name,target=C:\talebook-data"
$url = ''

function Start-Library {
    Engine run -d --name $name "--isolation=$Isolation" --network nat --mount $mount $Image | Out-Null
    $ip = Engine inspect --format '{{.NetworkSettings.Networks.nat.IPAddress}}' $name
    if (!$ip) { throw 'The native Windows container did not receive a NAT address.' }
    "http://${ip}:8080"
}

function Request {
    & curl.exe --noproxy '*' --fail --silent --show-error --max-time 40 --cookie $cookie --cookie-jar $cookie @args
    if ($LASTEXITCODE -ne 0) { throw "The isolated library request failed ($LASTEXITCODE)." }
}

function Wait-Library([string]$Expected) {
    $deadline = [DateTime]::UtcNow.AddSeconds(120)
    do {
        $ready = & curl.exe --noproxy '*' --silent --fail --max-time 3 "$url/api/admin/install"
        if ($LASTEXITCODE -eq 0 -and $ready) {
            if (($ready | ConvertFrom-Json).err -eq $Expected) { return }
        }
        Start-Sleep -Seconds 2
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "The isolated library did not reach $Expected."
}

function Sign-In {
    $response = Request --data-urlencode "username=$user" --data-urlencode "password=$password" "$url/api/user/sign_in"
    if (($response | ConvertFrom-Json).err -ne 'ok') { throw 'Isolated library sign-in failed.' }
}

function Read-Book([int]$Id) {
    $response = Request "$url/api/book/$Id"
    if (($response | ConvertFrom-Json).book.id -ne $Id) { throw 'The uploaded book was missing.' }
    Request --output $download "$url/api/book/$Id.txt"
    if ((Get-FileHash -LiteralPath $sample).Hash -ne (Get-FileHash -LiteralPath $download).Hash) {
        throw 'The downloaded book differs from the uploaded sample.'
    }
}

Engine volume create $name | Out-Null
try {
    [IO.File]::WriteAllText($sample, "Talebook isolated Windows library sample.`nIt must survive container recreation.`n")
    $url = Start-Library
    Wait-Library 'not_intalled'
    $html = Request --location "$url/"
    if (-not ($html | Select-String -SimpleMatch '/_nuxt/')) { throw 'The SPA frontend did not load.' }
    $installed = Request --data-urlencode 'title=Windows containers test' --data-urlencode 'email=smoke@example.com' `
        --data-urlencode "username=$user" --data-urlencode "password=$password" "$url/api/admin/install"
    if (($installed | ConvertFrom-Json).err -ne 'ok') { throw 'Isolated library installation failed.' }
    Sign-In
    $result = Request --form "ebook=@$sample;filename=windows-container-smoke.txt;type=text/plain" "$url/api/book/upload"
    $loaded = $result | ConvertFrom-Json
    if ($loaded.err -ne 'ok' -or $loaded.book_id -le 0) { throw "Book upload failed ($($loaded.err))." }
    Read-Book $loaded.book_id

    Engine rm -f $name | Out-Null
    $url = Start-Library
    Wait-Library 'installed'
    Sign-In
    Read-Book $loaded.book_id
    "Host $HostBuild, image $($info.OsVersion) $($info.Id), $Isolation isolation. SPA, installation, book upload, and same-volume recreation verified."
    "Sample SHA-256 $((Get-FileHash -LiteralPath $sample).Hash.ToLowerInvariant())"
} catch {
    $failure = $_
    $ErrorActionPreference = 'Continue'
    & docker.exe logs --tail 40 $name 2>&1
    throw $failure
} finally {
    & docker.exe rm -f $name 2>$null | Out-Null
    & docker.exe volume rm $name 2>$null | Out-Null
    foreach ($file in $sample,$download,$cookie) {
        if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file }
    }
}
