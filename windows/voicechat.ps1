# VoiceChat native Windows pilot. Run as your normal user, not Administrator.
[CmdletBinding()]
param(
    [ValidateSet('Install','Start','Preflight','Doctor','Verify','Configure','Token','Rollback','Uninstall','SelfTest')]
    [string]$Action = 'Install',
    [string]$Root = 'H:\VoiceChatWindows',
    [string]$Vault = 'X:\VoiceChatVault',
    [ValidateSet('Vulkan','CPU')][string]$Backend = 'Vulkan',
    [switch]$AppOnly,
    [switch]$EnableCloning,
    [ValidateSet('Vulkan','CPU')][string]$CloneBackend = 'CPU',
    [switch]$StrictJsonSchema,
    [switch]$VoiceTools,
    [switch]$PolyStrata,
    [string]$LlmUrl,
    [string]$LlmModel,
    [string]$LlmKeyEnv,
    [string]$TtsUrl,
    [string]$SttUrl,
    [ValidateRange(1,12)][int]$Jobs = 6,
    [ValidateRange(1,12)][int]$SttThreads = 4,
    [string]$Python = 'python.exe',
    [switch]$NoBrowser,
    [switch]$InstallPrerequisites,
    [switch]$NoInstallPrerequisites
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if ($env:OS -ne 'Windows_NT') { throw 'Use the Linux installer on Linux.' }
$identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
if (([System.Security.Principal.WindowsPrincipal]::new($identity)).IsInRole([System.Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run VoiceChat from a non-elevated PowerShell terminal.'
}
. (Join-Path $PSScriptRoot 'prerequisites.ps1')
if ($InstallPrerequisites -and $NoInstallPrerequisites) { throw 'Choose one prerequisite-installation policy.' }
if (($InstallPrerequisites -or $NoInstallPrerequisites) -and $Action -notin @('Install','Preflight')) {
    throw 'Prerequisite installation switches apply only to Install or Preflight.'
}
$explicitPython = $PSBoundParameters.ContainsKey('Python')
$allowPrerequisites = ($Action -eq 'Install' -and -not $NoInstallPrerequisites) -or ($Action -eq 'Preflight' -and $InstallPrerequisites)
function Assert-PlainPath([string]$Path) {
    if ($Path -notmatch '^[A-Za-z]:\\[^\\]') { throw "Choose a dedicated absolute local drive directory: $Path" }
    $full = [System.IO.Path]::GetFullPath($Path).TrimEnd('\')
    if ($full -ne $Path.TrimEnd('\')) { throw "Use a normalized dedicated path: $Path" }
    $drive = [System.IO.DriveInfo]::new($full.Substring(0,3))
    if (-not $drive.IsReady -or $drive.DriveType -ne 'Fixed' -or $drive.DriveFormat -ne 'NTFS') {
        throw "A local fixed NTFS volume is required: $Path"
    }
    $cursor = $full
    while ($cursor) {
        if (Test-Path -LiteralPath $cursor) {
            $entry = Get-Item -Force -LiteralPath $cursor
            if (($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) -or -not $entry.PSIsContainer) {
                throw "Linked or non-directory managed path refused: $cursor"
            }
        }
        $parent = [IO.Directory]::GetParent($cursor)
        if ($null -eq $parent) { break }
        $cursor = $parent.FullName
    }
    return $full
}
function Get-PrivateDirectory([string]$Path, [bool]$Create) {
    $full = Assert-PlainPath $Path
    $marker = Join-Path $full '.voicechat-windows'
    $allowed = @($identity.User.Value, 'S-1-5-18', 'S-1-5-32-544')
    if (-not (Test-Path -LiteralPath $full)) {
        if (-not $Create) { throw "Not installed: $full" }
        if (-not (Test-Path -LiteralPath ([IO.Directory]::GetParent($full).FullName))) {
            throw "Create the parent directory first: $full"
        }
        $null = New-Item -ItemType Directory -Path $full
        $security = [System.Security.AccessControl.DirectorySecurity]::new()
        $security.SetAccessRuleProtection($true, $false)
        $security.SetOwner($identity.User)
        foreach ($sidString in $allowed) {
            $sid = [System.Security.Principal.SecurityIdentifier]::new($sidString)
            $rule = [System.Security.AccessControl.FileSystemAccessRule]::new(
                $sid, [System.Security.AccessControl.FileSystemRights]::FullControl,
                ([System.Security.AccessControl.InheritanceFlags]::ContainerInherit -bor [System.Security.AccessControl.InheritanceFlags]::ObjectInherit),
                [System.Security.AccessControl.PropagationFlags]::None, [System.Security.AccessControl.AccessControlType]::Allow)
            $security.AddAccessRule($rule)
        }
        Set-Acl -LiteralPath $full -AclObject $security
        [IO.File]::WriteAllText($marker, 'VoiceChat Windows pilot v1')
    }
    $acl = Get-Acl -LiteralPath $full
    if (-not $acl.AreAccessRulesProtected) { throw "Managed root inherits permissions: $full" }
    foreach ($rule in $acl.Access) {
        $sid = $rule.IdentityReference.Translate([System.Security.Principal.SecurityIdentifier]).Value
        if ($sid -notin $allowed) { throw "Unexpected principal on managed root: $full" }
    }
    if (-not (Test-Path -LiteralPath $marker -PathType Leaf)) { throw "Refusing an existing unmarked directory: $full" }
    if ((Get-Item -Force -LiteralPath $marker).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Linked ownership marker refused.' }
    if ([IO.File]::ReadAllText($marker) -ne 'VoiceChat Windows pilot v1') { throw "Wrong ownership marker: $full" }
    return $full
}
if ($Action -notin @('SelfTest','Preflight')) {
    $rootFull = Assert-PlainPath $Root
    $vaultFull = Assert-PlainPath $Vault
    if ($rootFull -eq $vaultFull -or $rootFull.StartsWith($vaultFull+'\',[StringComparison]::OrdinalIgnoreCase) -or
        $vaultFull.StartsWith($rootFull+'\',[StringComparison]::OrdinalIgnoreCase)) { throw 'Root and vault must be separate, non-nested locations.' }
}
# Verify prerequisites before creating the app or vault; only vendor installers
# may ask for elevation. VoiceChat and its private data stay with the current user.
$needVulkan = (-not $AppOnly) -and ($Backend -eq 'Vulkan' -or ($EnableCloning -and $CloneBackend -eq 'Vulkan'))
$pythonPath = Resolve-VCPrerequisites $Action $Python $explicitPython (-not $AppOnly) $needVulkan $allowPrerequisites
if ($Action -notin @('SelfTest','Preflight')) {
    $Root = Get-PrivateDirectory $rootFull ($Action -eq 'Install')
    $Vault = Get-PrivateDirectory $vaultFull ($Action -eq 'Install')
}
$arguments = @((Join-Path $PSScriptRoot 'voicechat_windows.py'), $Action.ToLowerInvariant(), '--root', $Root, '--vault', $Vault,
    '--backend', $Backend, '--clone-backend', $CloneBackend, '--jobs', "$Jobs", '--stt-threads', "$SttThreads")
if ($AppOnly) { $arguments += '--app-only' }
if ($EnableCloning) { $arguments += '--enable-cloning' }
if ($StrictJsonSchema) { $arguments += '--strict-json-schema' }
if ($VoiceTools) { $arguments += '--voice-tools' }
if ($PolyStrata) { $arguments += '--polystrata' }
if ($LlmUrl) { $arguments += @('--llm-url', $LlmUrl) }
if ($LlmModel) { $arguments += @('--llm-model', $LlmModel) }
if ($LlmKeyEnv) { $arguments += @('--llm-key-env', $LlmKeyEnv) }
if ($TtsUrl) { $arguments += @('--tts-url', $TtsUrl) }
if ($SttUrl) { $arguments += @('--stt-url', $SttUrl) }
if ($NoBrowser) { $arguments += '--no-browser' }
& $pythonPath @arguments
exit $LASTEXITCODE
