# No package installation, elevation, network, or real application roots.
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. (Join-Path $PSScriptRoot '../windows/prerequisites.ps1')

$script:assertions = 0
function Assert-Equal($Actual, $Expected, [string]$Label) {
    if (($Actual -join '|') -cne ($Expected -join '|')) {
        throw "$Label expected '$($Expected -join '|')', got '$($Actual -join '|')'"
    }
    $script:assertions++
}
function Assert-Throws([scriptblock]$Operation, [string]$Pattern) {
    $threw = $false
    try { & $Operation | Out-Null } catch {
        if ($_.Exception.Message -notmatch $Pattern) { throw }
        $threw = $true
    }
    Assert-Equal $threw $true "expected terminating error ($Pattern)"
}

# Real interpreter invocation on the CI host before any mocking.
$originalPath = $env:Path
try {
    $real = Find-VCPython 'python.exe' $false
    if (-not $real) { throw 'CI must have an actual supported x64 Python' }
    Assert-Equal @($real).Count 1 'one real Python path'
    Assert-Equal (Test-VCExecutable $real @('-I','-c','import sys; sys.exit(0)')) $true 'launch actual interpreter'
} finally { $env:Path = $originalPath }

Assert-Equal @(Get-VCPrerequisitePlan $false $false) @('Python','FFmpeg') 'app-only plan'
Assert-Equal @(Get-VCPrerequisitePlan $true $false) @('Python','FFmpeg','Git','CMake','VisualStudio') 'CPU plan'
Assert-Equal @(Get-VCPrerequisitePlan $true $true) @('Python','FFmpeg','Git','CMake','VisualStudio','Vulkan') 'Vulkan plan'
foreach ($name in @('Python','FFmpeg','Git','CMake','VisualStudio','Vulkan')) {
    $argsList = @(Get-VCWingetArguments $name)
    Assert-Equal $argsList[0] 'install' "$name command"
    Assert-Equal ($argsList -contains '--exact') $true "$name exact identity"
    Assert-Equal ($argsList -contains '--no-upgrade') $true "$name reuse installed versions"
    foreach ($unsafe in @('--force','--ignore-security-hash','--allow-reboot','--uninstall-previous')) {
        Assert-Equal ($argsList -contains $unsafe) $false "$name no $unsafe"
    }
}
Assert-Equal (@(Get-VCWingetArguments 'Python')[2]) 'Python.Python.3.13' 'Python package'
Assert-Equal (@(Get-VCWingetArguments 'FFmpeg')[2]) 'Gyan.FFmpeg' 'FFmpeg package'
Assert-Equal (@(Get-VCWingetArguments 'Git')[2]) 'Git.Git' 'Git package'
Assert-Equal (@(Get-VCWingetArguments 'CMake')[2]) 'Kitware.CMake' 'CMake package'
Assert-Equal (@(Get-VCWingetArguments 'VisualStudio')[2]) 'Microsoft.VisualStudio.2022.BuildTools' 'VS package'
Assert-Equal (@(Get-VCWingetArguments 'Vulkan')[2]) 'KhronosGroup.VulkanSDK' 'SDK package'

# Reproduce the report: multiple application paths, including the Store alias,
# with a broken candidate first. Selection must return one scalar executable,
# and probing must never launch the Store alias.
$script:probed = @()
function Get-VCPythonCandidates([string]$Requested, [bool]$Explicit) {
    'C:\Users\Fixture\AppData\Local\Microsoft\WindowsApps\python.exe'
    'C:\PythonBroken\python.exe'
    'C:\Program Files\Python313\python.exe'
    'C:\Program Files\Python313\python.exe'
}
function Test-VCExecutable([string]$Path, [string[]]$Arguments) {
    $script:probed += $Path
    return ($Path -eq 'C:\Program Files\Python313\python.exe')
}
function Add-VCProcessPath([string[]]$Directories, [switch]$First) { }
$python = Find-VCPython 'python.exe' $false
Assert-Equal @($python).Count 1 'single selected path'
Assert-Equal $python 'C:\Program Files\Python313\python.exe' 'real Python after alias'
Assert-Equal $script:probed @('C:\PythonBroken\python.exe','C:\Program Files\Python313\python.exe') 'alias not executed'

# Simulate capability discovery and the acquisition/recheck loop. No external
# package-manager calls can occur after these functions are replaced.
$script:available = @{}
$script:installed = @()
$script:refreshed = 0
$script:failInstall = ''
$script:noCapability = ''
function Update-VCProcessEnvironment { $script:refreshed++ }
function Find-VCPrerequisite([string]$Name, [string]$RequestedPython, [bool]$ExplicitPython) {
    if ($script:available.ContainsKey($Name)) { return "ready:$Name" }
    return $null
}
function Install-VCPrerequisite([string]$Name) {
    $script:installed += $Name
    if ($Name -eq $script:failInstall) { throw 'vendor installer failed' }
    if ($Name -ne $script:noCapability) { $script:available[$Name] = $true }
}
function Reset-Fixture {
    $script:available = @{}
    $script:installed = @()
    $script:refreshed = 0
    $script:failInstall = ''
    $script:noCapability = ''
}

Reset-Fixture
$script:available.Python = $true
$script:available.Git = $true
$script:available.VisualStudio = $true
Assert-Equal (Resolve-VCPrerequisites 'Install' 'python.exe' $false $true $true $true) 'ready:Python' 'install selects interpreter'
Assert-Equal $script:installed @('FFmpeg','CMake','Vulkan') 'only missing capabilities installed'
Assert-Equal $script:refreshed 4 'initial refresh plus every install'
$script:installed = @()
Assert-Equal (Resolve-VCPrerequisites 'Install' 'python.exe' $false $true $true $true) 'ready:Python' 'repeat install'
Assert-Equal $script:installed @() 'repeat is idempotent'

Reset-Fixture
$script:available.Python = $true
Assert-Throws { Resolve-VCPrerequisites 'Preflight' 'python.exe' $false $true $true $false } 'Missing prerequisites: FFmpeg, Git, CMake, VisualStudio, Vulkan'
Assert-Equal $script:installed @() 'read-only preflight'
Assert-Equal (Resolve-VCPrerequisites 'Preflight' 'python.exe' $false $false $false $true) 'ready:Python' 'explicit repair preflight'
Assert-Equal $script:installed @('FFmpeg') 'app-only never installs build tools or SDK'

Reset-Fixture
Assert-Throws { Resolve-VCPrerequisites 'SelfTest' 'python.exe' $false $true $true $true } 'Missing prerequisites: Python'
Assert-Equal $script:installed @() 'selftest never downloads anything'
Assert-Throws { Resolve-VCPrerequisites 'Install' 'C:\Missing\python.exe' $true $true $true $true } 'specified Python executable'
Assert-Equal $script:installed @() 'explicit invalid path never replaced'
Assert-Equal (Resolve-VCPrerequisites 'Install' 'python.exe' $false $false $false $true) 'ready:Python' 'bootstrap absent Python'
Assert-Equal $script:installed @('Python','FFmpeg') 'Python acquired before app-only media tools'

Reset-Fixture
$script:available.Python = $true
$script:failInstall = 'FFmpeg'
Assert-Throws { Resolve-VCPrerequisites 'Install' 'python.exe' $false $true $true $true } 'vendor installer failed'
Assert-Equal $script:installed @('FFmpeg') 'stop on installer failure'

Reset-Fixture
$script:available.Python = $true
$script:noCapability = 'FFmpeg'
Assert-Throws { Resolve-VCPrerequisites 'Install' 'python.exe' $false $true $true $true } 'capability detection still failed'
Assert-Equal $script:installed @('FFmpeg') 'do not continue or reinstall on invalid capability'
Write-Host "PASS: $script:assertions prerequisite assertions; no real package installation."
