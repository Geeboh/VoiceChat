# Windows prerequisites for the native launcher. No application data or machine PATH
# is modified here. Functions emit only their documented result objects; progress
# goes to the host. Compatible with Windows PowerShell 5.1 and PowerShell 7.
function Write-VCPrerequisite([string]$Message) {
    Write-Host ("[{0:HH:mm:ss}] Prerequisites: {1}" -f (Get-Date), $Message)
}

function Add-VCProcessPath([string[]]$Directories, [switch]$First) {
    $existing = @($env:Path -split ';')
    $entries = if ($First) { @($Directories) + $existing } else { $existing + @($Directories) }
    $seen = @{}
    $unique = foreach ($entry in $entries) {
        if (-not [string]::IsNullOrWhiteSpace($entry)) {
            $value = [Environment]::ExpandEnvironmentVariables($entry.Trim().Trim('"'))
            $key = $value.TrimEnd('\')
            if (-not $seen.ContainsKey($key)) { $seen[$key] = $true; $value }
        }
    }
    $env:Path = @($unique) -join ';'
}

function Update-VCProcessEnvironment {
    # WinGet/MSI programs update the registry, not the already-running shell.
    # Preserve user-managed process PATH entries and add newly installed ones.
    $entries = @()
    foreach ($scope in @('Machine','User')) {
        $entries += @([Environment]::GetEnvironmentVariable('Path', $scope) -split ';')
    }
    if ($env:LOCALAPPDATA) { $entries += (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Links') }
    if ($env:ProgramFiles) { $entries += (Join-Path $env:ProgramFiles 'WinGet\Links') }
    Add-VCProcessPath $entries
}

function Get-VCCommandPaths([string]$Name) {
    foreach ($command in @(Get-Command -Name $Name -CommandType Application -All -ErrorAction SilentlyContinue)) {
        if ($command.Source) { [string]$command.Source }
    }
}

function Test-VCExecutable([string]$Path, [string[]]$Arguments) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $false }
    $ErrorActionPreference = 'Continue'
    $PSNativeCommandUseErrorActionPreference = $false
    try {
        & $Path @Arguments 2>&1 | Out-Null
        return ($LASTEXITCODE -eq 0)
    } catch { return $false }
}

function Get-VCPythonCandidates([string]$Requested, [bool]$Explicit) {
    # An explicit override is authoritative, not a request to replace Python.
    if ($Explicit -and (Test-Path -LiteralPath $Requested -PathType Leaf)) {
        (Get-Item -LiteralPath $Requested).FullName
    }
    foreach ($path in @(Get-VCCommandPaths $Requested)) { $path }
    if ($Explicit) { return }
    foreach ($path in @(Get-VCCommandPaths 'python3.exe')) { $path }
    # PEP 514 registrations cover Python not yet added to PATH.
    foreach ($key in @('HKCU:\Software\Python\PythonCore','HKLM:\Software\Python\PythonCore')) {
        if (Test-Path -LiteralPath $key) {
            foreach ($version in @(Get-ChildItem -LiteralPath $key -ErrorAction SilentlyContinue)) {
                $installPath = Join-Path $version.PSPath 'InstallPath'
                if (Test-Path -LiteralPath $installPath) {
                    $item = Get-Item -LiteralPath $installPath
                    $exe = $item.GetValue('ExecutablePath')
                    if ($exe) { [string]$exe }
                    $directory = $item.GetValue('')
                    if ($directory) { Join-Path $directory 'python.exe' }
                }
            }
        }
    }
    if ($env:LOCALAPPDATA) {
        $base = Join-Path $env:LOCALAPPDATA 'Programs\Python'
        foreach ($dir in @(Get-ChildItem -LiteralPath $base -Directory -ErrorAction SilentlyContinue)) {
            Join-Path $dir.FullName 'python.exe'
        }
    }
}

function Find-VCPython([string]$Requested, [bool]$Explicit) {
    $seen = @{}
    foreach ($path in @(Get-VCPythonCandidates $Requested $Explicit)) {
        if (-not $path -or $seen.ContainsKey($path)) { continue }
        $seen[$path] = $true
        # App Execution Aliases are not interpreters. Never launch these to probe
        # Python (doing so can open the Microsoft Store). Choose exactly ONE path.
        if ($path -match '(?i)[\\/]Microsoft[\\/]WindowsApps[\\/]') { continue }
        if (Test-VCExecutable $path @('-I','-c','import struct,sys; sys.exit(0 if sys.version_info >= (3,10) and struct.calcsize(''P'')==8 else 1)')) {
            Add-VCProcessPath @([IO.Path]::GetDirectoryName($path)) -First
            return [string]$path
        }
    }
    return $null
}

function Find-VCTool([string]$Name, [string[]]$Probe, [string[]]$ExtraPaths = @()) {
    foreach ($path in @(@(Get-VCCommandPaths $Name) + $ExtraPaths | Select-Object -Unique)) {
        if ($path -and (Test-VCExecutable $path $Probe)) {
            Add-VCProcessPath @([IO.Path]::GetDirectoryName($path)) -First
            return [string]$path
        }
    }
    return $null
}

function Get-VCProgramCandidates([string]$Relative) {
    foreach ($base in @($env:ProgramFiles, ${env:ProgramFiles(x86)}, $(if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA 'Programs' }))) {
        if ($base) { Join-Path $base $Relative }
    }
}

function Get-VCVisualStudioInstances([switch]$WithCompiler) {
    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
    if (-not (Test-Path -LiteralPath $vswhere -PathType Leaf)) { return }
    $argsList = @('-products','*','-version','[17.0,18.0)','-format','json','-utf8')
    if ($WithCompiler) { $argsList += @('-requires','Microsoft.VisualStudio.Component.VC.Tools.x86.x64') }
    else { $argsList += '-all' }
    $output = & $vswhere @argsList
    if ($LASTEXITCODE -ne 0) { throw "vswhere failed (exit $LASTEXITCODE)." }
    if ($output) {
        foreach ($instance in @((($output -join "`n") | ConvertFrom-Json))) {
            if ($instance -and $instance.installationPath -and (Test-Path -LiteralPath $instance.installationPath -PathType Container)) {
                $instance
            }
        }
    }
}

function Test-VCWindowsSdk {
    $paths = @()
    if ($env:WindowsSdkDir) { $paths += $env:WindowsSdkDir }
    if (${env:ProgramFiles(x86)}) { $paths += (Join-Path ${env:ProgramFiles(x86)} 'Windows Kits\10') }
    foreach ($key in @('HKLM:\SOFTWARE\Microsoft\Windows Kits\Installed Roots','HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows Kits\Installed Roots')) {
        if (Test-Path -LiteralPath $key) {
            $sdk = (Get-Item -LiteralPath $key).GetValue('KitsRoot10')
            if ($sdk) { $paths += [string]$sdk }
        }
    }
    foreach ($sdk in @($paths | Select-Object -Unique)) {
        foreach ($version in @(Get-ChildItem -LiteralPath (Join-Path $sdk 'Include') -Directory -ErrorAction SilentlyContinue)) {
            if ((Test-Path -LiteralPath (Join-Path $version.FullName 'um\Windows.h') -PathType Leaf) -and
                (Test-Path -LiteralPath (Join-Path $sdk ("Lib\{0}\um\x64\kernel32.lib" -f $version.Name)) -PathType Leaf) -and
                (Test-Path -LiteralPath (Join-Path $sdk ("Lib\{0}\ucrt\x64\ucrt.lib" -f $version.Name)) -PathType Leaf)) { return $true }
        }
    }
    return $false
}

function Find-VCVisualStudio {
    if (-not (Test-VCWindowsSdk)) { return $null }
    foreach ($instance in @(Get-VCVisualStudioInstances -WithCompiler)) {
        $tools = Join-Path $instance.installationPath 'VC\Tools\MSVC'
        foreach ($dir in @(Get-ChildItem -LiteralPath $tools -Directory -ErrorAction SilentlyContinue)) {
            if (Test-Path -LiteralPath (Join-Path $dir.FullName 'bin\Hostx64\x64\cl.exe') -PathType Leaf) {
                return [string]$instance.installationPath
            }
        }
    }
    return $null
}

function Find-VCVulkanSdk {
    $paths = @($env:VULKAN_SDK, [Environment]::GetEnvironmentVariable('VULKAN_SDK','User'),
        [Environment]::GetEnvironmentVariable('VULKAN_SDK','Machine'))
    if ($env:SystemDrive) {
        $default = Join-Path ($env:SystemDrive + '\') 'VulkanSDK'
        $paths += @(Get-ChildItem -LiteralPath $default -Directory -ErrorAction SilentlyContinue |
            Sort-Object Name -Descending | ForEach-Object { $_.FullName })
    }
    foreach ($path in @($paths | Where-Object { $_ } | Select-Object -Unique)) {
        if ((Test-Path -LiteralPath (Join-Path $path 'Include\vulkan\vulkan.h') -PathType Leaf) -and
            (Test-Path -LiteralPath (Join-Path $path 'Lib\vulkan-1.lib') -PathType Leaf) -and
            (Test-VCExecutable (Join-Path $path 'Bin\glslc.exe') @('--version'))) {
            $env:VULKAN_SDK = [string]$path
            Add-VCProcessPath @((Join-Path $path 'Bin')) -First
            return [string]$path
        }
    }
    return $null
}

function Get-VCPrerequisitePlan([bool]$Native, [bool]$Vulkan) {
    'Python'
    'FFmpeg'
    if ($Native) {
        'Git'
        'CMake'
        'VisualStudio'
        if ($Vulkan) { 'Vulkan' }
    }
}

function Find-VCPrerequisite([string]$Name, [string]$RequestedPython, [bool]$ExplicitPython) {
    switch ($Name) {
        'Python' { return (Find-VCPython $RequestedPython $ExplicitPython) }
        'FFmpeg' {
            $ffmpeg = Find-VCTool 'ffmpeg.exe' @('-version')
            $ffprobe = Find-VCTool 'ffprobe.exe' @('-version')
            if ($ffmpeg -and $ffprobe) { return "$ffmpeg | $ffprobe" }
            return $null
        }
        'Git' { return (Find-VCTool 'git.exe' @('--version') @(Get-VCProgramCandidates 'Git\cmd\git.exe')) }
        'CMake' {
            $candidates = @(Get-VCCommandPaths 'cmake.exe') + @(Get-VCProgramCandidates 'CMake\bin\cmake.exe')
            foreach ($instance in @(Get-VCVisualStudioInstances)) {
                $candidates += (Join-Path $instance.installationPath 'Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe')
            }
            foreach ($cmake in @($candidates | Select-Object -Unique)) {
                if ($cmake -and (Test-VCExecutable $cmake @('--version'))) {
                    # Validate the generator used by the real build, not just the filename.
                    $helpText = (& $cmake --help 2>&1) -join "`n"
                    if ($LASTEXITCODE -eq 0 -and $helpText -match 'Visual Studio 17 2022') {
                        Add-VCProcessPath @([IO.Path]::GetDirectoryName($cmake)) -First
                        return [string]$cmake
                    }
                }
            }
            return $null
        }
        'VisualStudio' { return (Find-VCVisualStudio) }
        'Vulkan' { return (Find-VCVulkanSdk) }
        default { throw "Unexpected prerequisite: $Name" }
    }
}

function Get-VCWingetArguments([string]$Name) {
    $package = switch ($Name) {
        'Python' { 'Python.Python.3.13' }
        'FFmpeg' { 'Gyan.FFmpeg' }
        'Git' { 'Git.Git' }
        'CMake' { 'Kitware.CMake' }
        'VisualStudio' { 'Microsoft.VisualStudio.2022.BuildTools' }
        'Vulkan' { 'KhronosGroup.VulkanSDK' }
        default { throw "Unknown package: $Name" }
    }
    $argsList = @('install','--id',$package,'--exact','--source','winget','--architecture','x64',
        '--accept-source-agreements','--accept-package-agreements','--disable-interactivity','--no-upgrade')
    if ($Name -eq 'VisualStudio') {
        $argsList += @('--override','--passive --wait --norestart --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended')
    } else { $argsList += '--silent' }
    if ($Name -eq 'Python') { $argsList += @('--scope','user') }
    return $argsList
}

function Assert-VCSystemSpace([string]$Name) {
    # Vendor installers may use C: even if the application lives on H:.
    $minimum = switch ($Name) { 'VisualStudio' { 12GB }; 'Vulkan' { 4GB }; default { 1GB } }
    $system = [IO.DriveInfo]::new($env:SystemDrive + '\')
    if ($system.AvailableFreeSpace -lt $minimum) {
        throw ("{0} requires system-drive installer space; {1:N1} GiB available, at least {2:N0} GiB recommended. Free space then rerun." -f $Name, ($system.AvailableFreeSpace / 1GB), ($minimum / 1GB))
    }
}

function Install-VCPrerequisite([string]$Name) {
    Assert-VCSystemSpace $Name
    if ($Name -eq 'VisualStudio') {
        # An installed Build Tools instance lacking C++/SDK components would be
        # skipped by winget --no-upgrade. Add only the missing workload to it.
        $existing = @(Get-VCVisualStudioInstances | Where-Object { $_.productId -eq 'Microsoft.VisualStudio.Product.BuildTools' })
        if ($existing.Count -gt 0) {
            $setup = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\setup.exe'
            if (-not (Test-Path -LiteralPath $setup -PathType Leaf)) { throw 'Existing Build Tools installer is missing; repair it in Visual Studio Installer.' }
            $path = [string]$existing[0].installationPath
            if ($path.Contains('"')) { throw 'Unexpected Visual Studio installation path.' }
            Write-VCPrerequisite "Adding the C++ build workload/SDK in existing Visual Studio Build Tools; approve the vendor UAC prompt."
            $modify = 'modify --installPath "' + $path + '" --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended --passive --norestart'
            $process = Start-Process -FilePath $setup -ArgumentList $modify -Verb RunAs -Wait -PassThru
            if ($process.ExitCode -ne 0) { throw "Visual Studio Installer returned $($process.ExitCode). Complete any requested restart and rerun." }
            return
        }
    }
    $winget = Find-VCTool 'winget.exe' @('--version')
    if (-not $winget) { throw 'WinGet is missing or not working. Install or update Microsoft App Installer from the Microsoft Store, then rerun. No arbitrary download fallback is used.' }
    $arguments = @(Get-VCWingetArguments $Name)
    Write-VCPrerequisite ("Installing {0} ({1}) through WinGet. Approve any vendor UAC prompt; this may take several minutes." -f $Name, $arguments[2])
    # Keep package progress visible, not captured. Do not permit forced upgrades,
    # hash bypasses, arbitrary packages, or automatic reboot.
    $ErrorActionPreference = 'Continue'
    $PSNativeCommandUseErrorActionPreference = $false
    & $winget @arguments | Out-Host
    $code = $LASTEXITCODE
    if ($code -ne 0) { throw "WinGet $Name returned $code. Review the installer output, complete any requested restart, and rerun. Existing VoiceChat data is untouched." }
}

function Resolve-VCPrerequisites([string]$Action, [string]$RequestedPython, [bool]$ExplicitPython,
    [bool]$Native, [bool]$Vulkan, [bool]$AllowInstall) {
    Update-VCProcessEnvironment
    $plan = @('Python')
    if ($Action -in @('Install','Preflight')) { $plan = @(Get-VCPrerequisitePlan $Native $Vulkan) }
    # No application mutation, downloads or package-manager invocation on SelfTest,
    # Start, Doctor, Verify, Configure, Rollback, Uninstall or Token.
    $missing = @()
    $pythonPath = $null
    foreach ($name in $plan) {
        $resolved = Find-VCPrerequisite $name $RequestedPython $ExplicitPython
        if (-not $resolved) {
            if ($name -eq 'Python' -and $ExplicitPython) {
                throw "The specified Python executable is not a working 64-bit Python 3.10+: $RequestedPython"
            }
            if ($AllowInstall -and $Action -in @('Install','Preflight')) {
                Install-VCPrerequisite $name
                Update-VCProcessEnvironment
                $resolved = Find-VCPrerequisite $name $RequestedPython $ExplicitPython
                if (-not $resolved) { throw "$name installation completed, but capability detection still failed. Reopen PowerShell (or restart if requested) and rerun; no VoiceChat release has been activated." }
            } else {
                $missing += $name
                continue
            }
        }
        if ($name -eq 'Python') { $pythonPath = [string]$resolved }
        if ($Action -in @('Install','Preflight','SelfTest')) { Write-VCPrerequisite "Ready: $name - $resolved" }
    }
    if ($missing.Count) {
        throw ("Missing prerequisites: {0}. Run -Action Install for automatic acquisition, or -Action Preflight -InstallPrerequisites." -f ($missing -join ', '))
    }
    return $pythonPath
}
