<#
.SYNOPSIS
    Stage 1 of the local Windows acceptance: prepare WSL2 and Docker Desktop, then run every
    Evolution Lab software test inside the dedicated EvolutionLab WSL distribution.

.DESCRIPTION
    The trusted kernel is Linux code, so it runs in its own WSL2 distribution (Debian 13 from a
    pinned image). Docker Desktop provides the Docker Engine. The script:
      1. checks WSL2 and installs it if needed (administrator approval once, then a restart);
      2. sets networkingMode=mirrored in %UserProfile%\.wslconfig so WSL reaches Strata on
         127.0.0.1 (a backup of an existing file is kept next to it);
      3. installs Docker Desktop with winget if needed (administrator approval once) and starts it;
      4. imports the EvolutionLab distribution from the pinned Debian image;
      5. enables Docker Desktop's WSL integration for that distribution only;
      6. provisions the distribution (packages, checkout of this commit, Python, Node, browsers);
      7. runs scripts/wsl/acceptance.sh: every Python test including Docker, workspace and
         Chromium checks, the upstream tests, the web build and UI tests, GPU telemetry, and
         whether Strata answers on the Windows loopback port.
    Reports go to results\windows-acceptance\<timestamp>\ in this repository. No model is used.
    Changing .wslconfig restarts WSL once, which also stops other WSL distributions and Docker Desktop.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\windows-acceptance.ps1
#>
param(
    [string] $Root = (Join-Path $env:LOCALAPPDATA "EvolutionLab\wsl"),
    [string] $Distro = "EvolutionLab",
    [int] $StrataPort = 8080,
    [string] $Branch = "evolution-lab/p0-foundation"
)

# Native programs report through exit codes; "Stop" would turn their stderr into exceptions.
$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"
$env:WSL_UTF8 = "1"
$Repo = Split-Path -Parent $PSScriptRoot
$RepoUrl = "https://github.com/wachenpaul/evolution-lab.git"
# debian:trixie-20261123, multi-platform index digest. Debian 13 ships CPython 3.13 under /usr,
# which the coding image tests copy into their scratch images.
$BaseImage = "debian@sha256:3cda3ca472ce45507a5109c6a3907093e24d9ae67d55954c9a07a45665dafba2"
$Wsl = Join-Path $env:SystemRoot "System32\wsl.exe"
function Find-DockerDesktopDir {
    # Docker Desktop can be installed outside Program Files (installer --installation-dir, older setups).
    $Candidates = @((Join-Path $env:ProgramFiles "Docker\Docker"))
    foreach ($Root in @("HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
                        "HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
                        "HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall")) {
        Get-ChildItem -LiteralPath $Root -ErrorAction SilentlyContinue | ForEach-Object {
            $Entry = Get-ItemProperty -LiteralPath $_.PSPath -ErrorAction SilentlyContinue
            if ($Entry.DisplayName -like "Docker Desktop*" -and $Entry.InstallLocation) { $Candidates += $Entry.InstallLocation }
        }
    }
    $Cli = Get-Command docker.exe -ErrorAction SilentlyContinue
    if ($Cli) { $Candidates += (Split-Path (Split-Path (Split-Path $Cli.Source))) }  # <dir>\resources\bin\docker.exe
    if ($env:LOCALAPPDATA) { $Candidates += (Join-Path $env:LOCALAPPDATA "Programs\Docker\Docker") }
    foreach ($Dir in $Candidates) {
        if ($Dir -and (Test-Path -LiteralPath (Join-Path $Dir "Docker Desktop.exe") -PathType Leaf)) { return $Dir.TrimEnd("\") }
    }
    return (Join-Path $env:ProgramFiles "Docker\Docker")
}

function Set-DockerPaths {
    $Dir = Find-DockerDesktopDir
    $script:DockerDesktop = Join-Path $Dir "Docker Desktop.exe"
    $script:Docker = Join-Path $Dir "resources\bin\docker.exe"
}
Set-DockerPaths
$LinuxPath = "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:/mnt/wsl/docker-desktop/cli-tools/usr/bin"

function Fail([string] $Message) {
    Write-Host ""
    Write-Host "Windows acceptance stopped: $Message" -ForegroundColor Red
    exit 2
}

function Pause-ForRestart([string] $Message) {
    Write-Host ""
    Write-Host $Message -ForegroundColor Yellow
    exit 1
}

function Step([string] $Message) {
    Write-Host ""
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Test-DockerEngine {
    if (-not (Test-Path -LiteralPath $Docker -PathType Leaf)) { return $false }
    $null = & $Docker version --format "{{.Server.Version}}" 2>$null
    return ($LASTEXITCODE -eq 0)
}

function Wait-DockerEngine([int] $Seconds) {
    $Deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $Deadline) {
        if (Test-DockerEngine) { return $true }
        Start-Sleep -Seconds 5
    }
    return $false
}

function Stop-DockerDesktop {
    $null = & $Docker desktop stop 2>$null
    if ($LASTEXITCODE -ne 0) {
        Get-Process -Name "Docker Desktop" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    }
    $Deadline = (Get-Date).AddSeconds(60)
    while ((Get-Process -Name "Docker Desktop" -ErrorAction SilentlyContinue) -and (Get-Date) -lt $Deadline) {
        Start-Sleep -Seconds 2
    }
}

function Start-DockerDesktop {
    if (-not (Test-DockerEngine)) {
        Start-Process -FilePath $DockerDesktop
        if (-not (Wait-DockerEngine 300)) {
            Fail ("Docker Desktop did not start its engine within 5 minutes. Open Docker Desktop once, accept its " +
                  "terms and wait until it shows 'Engine running', then run this script again.")
        }
    }
}

function Get-Distros {
    $Names = & $Wsl --list --quiet 2>$null
    if ($LASTEXITCODE -ne 0) { return @() }
    return @($Names | ForEach-Object { $_.Trim() } | Where-Object { $_ })
}

function Test-DistroDocker {
    $null = & $Wsl -d $Distro -u root --exec /usr/bin/env $LinuxPath docker version --format "{{.Server.Version}}" 2>$null
    return ($LASTEXITCODE -eq 0)
}

function Set-MirroredNetworking {
    # Returns $true when .wslconfig changed. Only [wsl2] networkingMode is touched.
    $Path = Join-Path $env:USERPROFILE ".wslconfig"
    $Lines = New-Object System.Collections.Generic.List[string]
    if (Test-Path -LiteralPath $Path -PathType Leaf) {
        foreach ($Line in [IO.File]::ReadAllLines($Path)) { $Lines.Add($Line) }
    }
    $Section = ""
    $SectionIndex = -1
    $KeyIndex = -1
    $Current = ""
    for ($Index = 0; $Index -lt $Lines.Count; $Index++) {
        $Text = $Lines[$Index].Trim()
        if ($Text -match '^\[(.+)\]$') {
            $Section = $Matches[1].Trim().ToLowerInvariant()
            if ($Section -eq "wsl2" -and $SectionIndex -lt 0) { $SectionIndex = $Index }
            continue
        }
        if ($Section -eq "wsl2" -and $Text -match '^networkingMode\s*=\s*(.*)$') {
            $KeyIndex = $Index
            $Current = $Matches[1].Trim()
        }
    }
    if ($KeyIndex -ge 0 -and $Current -eq "mirrored") { return $false }
    if ($KeyIndex -ge 0) {
        $Lines[$KeyIndex] = "networkingMode=mirrored"
    } elseif ($SectionIndex -ge 0) {
        $Lines.Insert($SectionIndex + 1, "networkingMode=mirrored")
    } else {
        if ($Lines.Count -gt 0) { $Lines.Add("") }
        $Lines.Add("[wsl2]")
        $Lines.Add("networkingMode=mirrored")
    }
    if (Test-Path -LiteralPath $Path -PathType Leaf) {
        Copy-Item -LiteralPath $Path -Destination ("$Path.evolution-lab-backup-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
    }
    [IO.File]::WriteAllLines($Path, $Lines, (New-Object System.Text.UTF8Encoding $false))
    return $true
}

function Enable-DockerIntegration {
    # Adds this distribution to Docker Desktop's WSL integration list. Docker Desktop must be stopped.
    $Candidates = @(
        @{ Path = (Join-Path $env:APPDATA "Docker\settings-store.json"); Key = "IntegratedWslDistros" },
        @{ Path = (Join-Path $env:APPDATA "Docker\settings.json"); Key = "integratedWslDistros" }
    )
    foreach ($Candidate in $Candidates) {
        if (-not (Test-Path -LiteralPath $Candidate.Path -PathType Leaf)) { continue }
        $Text = [IO.File]::ReadAllText($Candidate.Path)
        try { $Settings = $Text | ConvertFrom-Json } catch { return $false }
        $Existing = @()
        if ($Settings.PSObject.Properties.Name -contains $Candidate.Key -and $null -ne $Settings.($Candidate.Key)) {
            $Existing = @($Settings.($Candidate.Key))
        }
        if ($Existing -contains $Distro) { return $true }
        $Quoted = @($Existing + $Distro) | ForEach-Object { '"' + $_ + '"' }
        $Entry = '"' + $Candidate.Key + '": [' + ($Quoted -join ", ") + ']'
        $Pattern = '"' + $Candidate.Key + '"\s*:\s*(\[[^\]]*\]|null)'
        if ($Text -match $Pattern) {
            $Updated = ([regex] $Pattern).Replace($Text, $Entry, 1)
        } else {
            $Updated = ([regex] '^\s*\{').Replace($Text, "{`n  $Entry,", 1)
        }
        try { $null = $Updated | ConvertFrom-Json } catch { return $false }
        Copy-Item -LiteralPath $Candidate.Path -Destination ($Candidate.Path + ".evolution-lab-backup-" + (Get-Date -Format "yyyyMMdd-HHmmss"))
        [IO.File]::WriteAllText($Candidate.Path, $Updated, (New-Object System.Text.UTF8Encoding $false))
        return $true
    }
    return $false
}

if ([Environment]::Is64BitOperatingSystem -ne $true -or $env:PROCESSOR_ARCHITECTURE -ne "AMD64") {
    Fail "this acceptance needs 64-bit Windows on an x64 processor."
}

Step "WSL2"
$VersionText = (& $Wsl --version 2>$null | Out-String)
$VersionMatch = [regex]::Match($VersionText, '(\d+)\.(\d+)\.(\d+)')
if ($LASTEXITCODE -ne 0 -or -not $VersionMatch.Success) {
    Write-Host "WSL2 is not installed. Windows asks once for administrator approval."
    $Process = Start-Process -FilePath $Wsl -ArgumentList @("--install", "--no-distribution") -Verb RunAs -Wait -PassThru
    if ($Process.ExitCode -ne 0) { Fail "WSL could not be installed (exit code $($Process.ExitCode))." }
    Pause-ForRestart "WSL2 was installed. Restart Windows, then run this script again."
}
$WslVersion = $VersionMatch.Value
if ([int] $VersionMatch.Groups[1].Value -lt 2) {
    Write-Host "WSL $WslVersion is too old for mirrored networking; updating (administrator approval once)."
    $Process = Start-Process -FilePath $Wsl -ArgumentList @("--update") -Verb RunAs -Wait -PassThru
    if ($Process.ExitCode -ne 0) { Fail "WSL could not be updated (exit code $($Process.ExitCode))." }
}
Write-Host "WSL $WslVersion"

Step "Mirrored networking for WSL"
if (Set-MirroredNetworking) {
    Write-Host "Set networkingMode=mirrored in .wslconfig. Restarting WSL; other WSL distributions and Docker Desktop stop for a moment."
    if (Test-Path -LiteralPath $Docker -PathType Leaf) { Stop-DockerDesktop }
    & $Wsl --shutdown
} else {
    Write-Host "Already set."
}

Step "Docker Desktop"
if (Test-Path -LiteralPath $DockerDesktop -PathType Leaf) {
    Write-Host "Found in $(Split-Path $DockerDesktop)."
} else {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Fail "Docker Desktop is not installed and winget is missing. Install Docker Desktop from docker.com, then run this script again."
    }
    Write-Host "Installing Docker Desktop with winget. Windows asks once for administrator approval."
    & winget install --exact --id Docker.DockerDesktop --source winget --accept-package-agreements --accept-source-agreements
    $WingetCode = $LASTEXITCODE
    Set-DockerPaths
    if (-not (Test-Path -LiteralPath $DockerDesktop -PathType Leaf)) {
        if ($WingetCode -eq -1978335189) {  # winget: installed already, no applicable update
            Fail ("winget lists Docker Desktop as installed, but 'Docker Desktop.exe' was not found (looked in Program Files, " +
                  "the uninstall registry and docker.exe on PATH). Tell us where it is installed, or remove the stale entry " +
                  "with 'winget uninstall --id Docker.DockerDesktop' and run this script again.")
        }
        Fail "the Docker Desktop installation did not finish (winget exit code $WingetCode)."
    }
    Write-Host "Found in $(Split-Path $DockerDesktop)."
    if ($WingetCode -ne -1978335189) {
        Pause-ForRestart ("Docker Desktop was installed. Sign out of Windows and back in (or restart), start Docker Desktop once " +
                          "and accept its terms, then run this script again.")
    }
}
Start-DockerDesktop
Write-Host ("Docker Engine " + (& $Docker version --format "{{.Server.Version}}" 2>$null))

Step "WSL distribution $Distro"
if ((Get-Distros) -notcontains $Distro) {
    New-Item -ItemType Directory -Force -Path $Root | Out-Null
    $Tar = Join-Path $Root "debian-trixie-rootfs.tar"
    Write-Host "Creating it from the pinned Debian 13 image."
    & $Docker pull --platform linux/amd64 $BaseImage
    if ($LASTEXITCODE -ne 0) { Fail "the pinned Debian image could not be pulled." }
    $Container = (& $Docker create --platform linux/amd64 $BaseImage | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $Container) { Fail "a container from the Debian image could not be created." }
    & $Docker export --output $Tar $Container
    $ExportCode = $LASTEXITCODE
    $null = & $Docker rm $Container 2>$null
    if ($ExportCode -ne 0) { Fail "the Debian file system could not be exported." }
    & $Wsl --import $Distro (Join-Path $Root $Distro) $Tar --version 2
    $ImportCode = $LASTEXITCODE
    Remove-Item -LiteralPath $Tar -Force -ErrorAction SilentlyContinue
    if ($ImportCode -ne 0) { Fail "WSL could not import the distribution (exit code $ImportCode)." }
} else {
    Write-Host "Already present."
}

Step "Docker access from $Distro"
if (-not (Test-DistroDocker)) {
    Write-Host "Enabling Docker Desktop's WSL integration for $Distro only; Docker Desktop restarts."
    Stop-DockerDesktop
    if (-not (Enable-DockerIntegration)) {
        Start-DockerDesktop
        Fail ("Docker Desktop's settings could not be updated. In Docker Desktop open Settings > Resources > WSL integration, " +
              "turn on '$Distro', apply, then run this script again.")
    }
    Start-DockerDesktop
    $Deadline = (Get-Date).AddSeconds(180)
    while (-not (Test-DistroDocker) -and (Get-Date) -lt $Deadline) { Start-Sleep -Seconds 5 }
    if (-not (Test-DistroDocker)) {
        Fail ("$Distro cannot reach Docker. In Docker Desktop open Settings > Resources > WSL integration, check that " +
              "'$Distro' is on, apply, then run this script again.")
    }
}
Write-Host "Docker Desktop answers inside $Distro."

Step "Provisioning $Distro"
$Commit = "-"
if ((Get-Command git -ErrorAction SilentlyContinue) -and (Test-Path -LiteralPath (Join-Path $Repo ".git"))) {
    $Head = (& git -C $Repo rev-parse HEAD 2>$null | Out-String).Trim()
    if ($LASTEXITCODE -eq 0 -and $Head -match '^[0-9a-f]{40}$') { $Commit = $Head }
}
$null = & $Wsl -d $Distro -u root --exec /bin/mkdir -p /opt/evolution-lab/bootstrap
$Share = "\\wsl.localhost\$Distro\opt\evolution-lab\bootstrap"
if (-not (Test-Path -LiteralPath $Share)) { $Share = "\\wsl$\$Distro\opt\evolution-lab\bootstrap" }
# Copy with Unix line endings: a Windows checkout may have converted them.
$Script = [IO.File]::ReadAllText((Join-Path $Repo "scripts\wsl\provision.sh")) -replace "`r`n", "`n"
try {
    [IO.File]::WriteAllText((Join-Path $Share "provision.sh"), $Script, (New-Object System.Text.UTF8Encoding $false))
} catch {
    Fail "the provisioning script could not be copied into $Distro ($($_.Exception.Message))."
}
# Clone from this Windows checkout rather than GitHub: the repository is private, and WSL has no GitHub sign-in.
$Source = $RepoUrl
if (Test-Path -LiteralPath (Join-Path $Repo ".git")) {
    $Translated = (& $Wsl -d $Distro -u root --exec /usr/bin/wslpath -a $Repo | Out-String).Trim()
    if ($Translated) { $Source = $Translated }
}
& $Wsl -d $Distro -u root --exec /bin/bash /opt/evolution-lab/bootstrap/provision.sh $Source $Branch $Commit
if ($LASTEXITCODE -ne 0) { Fail "provisioning $Distro failed (exit code $LASTEXITCODE); see the messages above." }

Step "Stage 1 tests"
$Results = Join-Path $Repo ("results\windows-acceptance\" + (Get-Date -Format "yyyyMMdd-HHmmss"))
New-Item -ItemType Directory -Force -Path $Results | Out-Null
$LinuxResults = (& $Wsl -d $Distro -u root --exec /usr/bin/wslpath -a $Results | Out-String).Trim()
if (-not $LinuxResults) { Fail "the report folder could not be translated into a WSL path." }
& $Wsl -d $Distro -u root --exec /bin/bash /opt/evolution-lab/repo/scripts/wsl/acceptance.sh $LinuxResults $StrataPort
$Code = $LASTEXITCODE
Write-Host ""
Write-Host "Reports: $Results"
if ($Code -eq 0) {
    Write-Host "Stage 1 passed." -ForegroundColor Green
} else {
    Write-Host "Stage 1 found problems; see summary.md and the step logs in the report folder." -ForegroundColor Yellow
}
exit $Code
