$ErrorActionPreference = 'Stop'
$loader = 'C:\talebook-upgrade'
$updates = 'C:\talebook-updates'
$config = 'C:\talebook-upgrade-config'
$admin = 'S-1-5-32-544'
$system = 'S-1-5-18'
$containerAdmin = 'S-1-5-93-2-1'
$app = 'S-1-5-20'
$trusted = @($admin, $system, $containerAdmin)
$sidType = [Security.Principal.SecurityIdentifier]
$rights = [Security.AccessControl.FileSystemRights]
$writeRights = $rights::Write -bor $rights::Delete -bor $rights::DeleteSubdirectoriesAndFiles -bor $rights::ChangePermissions -bor $rights::TakeOwnership

function Protect-Directory([string]$Path, [bool]$ReadForApp, [bool]$InheritRead) {
    $security = [Security.AccessControl.DirectorySecurity]::new()
    $security.SetOwner($sidType::new($admin))
    $security.SetAccessRuleProtection($true, $false)
    foreach ($id in $trusted) {
        $security.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
            $sidType::new($id), 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow'))
    }
    if ($ReadForApp) {
        $inheritance = if ($InheritRead) { 'ContainerInherit,ObjectInherit' } else { 'None' }
        $security.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
            $sidType::new($app), 'ReadAndExecute', $inheritance, 'None', 'Allow'))
    }
    Set-Acl -LiteralPath $Path -AclObject $security
}

function Assert-Trusted([string]$Path, [bool]$RequireProtected = $false) {
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Unexpected reparse point at $Path." }
    $security = Get-Acl -LiteralPath $Path
    if (($trusted -notcontains $security.GetOwner($sidType).Value) -or
        ($RequireProtected -and !$security.AreAccessRulesProtected)) {
        throw "Untrusted upgrade storage owner or inheritance at $Path."
    }
    foreach ($rule in $security.GetAccessRules($true, $true, $sidType)) {
        if ($rule.AccessControlType -eq 'Allow' -and ($rule.FileSystemRights -band $writeRights) -and
            ($trusted -notcontains $rule.IdentityReference.Value)) {
            throw "Untrusted write access at $Path."
        }
    }
}

if (!(Test-Path -LiteralPath $updates -PathType Container)) {
    throw 'Mount a dedicated persistent directory or volume at C:\talebook-updates.'
}
# The root must be mounted fresh or already owned by the trusted executor. Refuse
# to adopt preexisting application-writable state such as a planted active pointer.
if (!(Get-ChildItem -LiteralPath $updates -Force | Select-Object -First 1)) {
    Protect-Directory $updates $true $false
}
Assert-Trusted $updates $true
Assert-Trusted $config
Assert-Trusted (Join-Path $config 'config.json')
foreach ($path in $loader, 'C:\talebook', 'C:\calibre', 'C:\nginx') {
    Protect-Directory $path $true $true
}
$run = Join-Path $loader 'run'
New-Item -ItemType Directory -Path $run -Force | Out-Null
New-Item -ItemType Directory -Path 'C:\talebook-data\calibre' -Force | Out-Null
& icacls.exe 'C:\talebook-data' /grant '*S-1-5-20:(OI)(CI)M'
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$service = 'TalebookUpgradeApp'
$action = if (Get-Service -Name $service -ErrorAction SilentlyContinue) { 'config' } else { 'create' }
& sc.exe $action $service binPath= "$loader\AppService.exe" obj= 'NT AUTHORITY\NetworkService'
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
$env:TALEBOOK_UPGRADE_MODE = 'spa'
$env:CALIBRE_CONFIG_DIRECTORY = Join-Path $run 'calibre'
$env:PYTHONPATH = "$loader;C:\talebook\dependencies"
New-Item -ItemType Directory -Path $env:CALIBRE_CONFIG_DIRECTORY -Force | Out-Null
& 'C:\calibre\calibre-debug.exe' -e "$loader\windows_runtime.py"
exit $LASTEXITCODE
