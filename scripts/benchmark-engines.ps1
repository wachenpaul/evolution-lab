<#
.SYNOPSIS
    Benchmark the pinned Qwen4-35B-A3B inference engines on this Windows PC, fully automatically.

.DESCRIPTION
    Needs no administrator rights and no installed Python. The script:
      1. downloads the pinned uv release (SHA-256 checked) into the benchmark folder;
      2. lets uv provide a private Python 3.12 there;
      3. runs `python -m evolution_lab.engine_bench run --confirm-bakeoff`, which checks the GPU,
         stops a running Unsloth Studio, downloads every pinned model and engine file once,
         installs llama.cpp and Strata into the benchmark folder and measures each profile.
    Reports go to results\engine-bench\<timestamp>\ in this repository. Downloads are resumed
    when the script runs again; finished files are never downloaded twice.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\benchmark-engines.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\benchmark-engines.ps1 -Profiles llamacpp-q4xl-unsloth-mtp2

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\benchmark-engines.ps1 -Command serve
    Serves the selected profile (default strata-q4xl) on 127.0.0.1:8080 for the DGM loop until Ctrl+C.
#>
param(
    [string] $Root = (Join-Path $env:LOCALAPPDATA "EvolutionLab\engine-bench"),
    [string[]] $Profiles = @(),
    [ValidateSet("plan", "download", "run", "serve")]
    [string] $Command = "run",
    [int] $Port = 8080
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"   # Invoke-WebRequest is many times slower with the progress bar
$Repo = Split-Path -Parent $PSScriptRoot

$UvVersion = "0.13.13"
$UvSha256 = "b656d0fee47bfac6d2656743c74131b248aaadcfa7359fa0b0c05b07d8ed576a"
$UvUrl = "https://github.com/astral-sh/uv/releases/download/$UvVersion/uv-x86_64-pc-windows-msvc.zip"

function Fail([string] $Message) {
    Write-Host ""
    Write-Host "Engine benchmark stopped: $Message" -ForegroundColor Red
    exit 2
}

if ([Environment]::Is64BitOperatingSystem -ne $true -or $env:PROCESSOR_ARCHITECTURE -ne "AMD64") {
    Fail "this benchmark needs 64-bit Windows on an x64 processor."
}
if (-not (Get-Command nvidia-smi -ErrorAction SilentlyContinue)) {
    Fail "nvidia-smi was not found. Install the NVIDIA driver first (it needs administrator rights once)."
}

New-Item -ItemType Directory -Force -Path $Root | Out-Null
$UvDir = Join-Path $Root "uv-$UvVersion"
$Uv = Join-Path $UvDir "uv.exe"
if (-not (Test-Path -LiteralPath $Uv -PathType Leaf)) {
    Write-Host "Downloading uv $UvVersion..."
    $Zip = Join-Path $Root "uv-$UvVersion.zip"
    try { Invoke-WebRequest -UseBasicParsing -Uri $UvUrl -OutFile $Zip -TimeoutSec 600 }
    catch { Fail "uv could not be downloaded from github.com ($($_.Exception.Message))." }
    $Actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $Zip).Hash.ToLowerInvariant()
    if ($Actual -ne $UvSha256) {
        Remove-Item -LiteralPath $Zip -Force
        Fail "the uv download does not match its pinned SHA-256 (got $Actual)."
    }
    $Staging = "$UvDir.partial"
    if (Test-Path -LiteralPath $Staging) { Remove-Item -LiteralPath $Staging -Recurse -Force }
    Expand-Archive -LiteralPath $Zip -DestinationPath $Staging
    Move-Item -LiteralPath $Staging -Destination $UvDir
    Remove-Item -LiteralPath $Zip -Force
}

# Keep uv's Python and cache inside the benchmark folder, away from any other uv setup.
$env:UV_PYTHON_INSTALL_DIR = Join-Path $Root "python"
$env:UV_CACHE_DIR = Join-Path $Root "uv-cache"
$env:UV_PYTHON_PREFERENCE = "only-managed"
$env:PYTHONUTF8 = "1"

$Arguments = @("run", "--no-project", "--python", "3.12", "--", "python", "-m", "evolution_lab.engine_bench",
               $Command, "--root", $Root)
if ($Command -eq "run") { $Arguments += "--confirm-bakeoff" }
if ($Command -eq "serve") {
    if ($Profiles.Count -eq 0) { $Profiles = @("strata-q4xl") }   # owner's engine selection, 2026-12-05
    $Arguments += @("--port", "$Port")
}
foreach ($Name in $Profiles) { $Arguments += @("--profile", $Name) }

Push-Location -LiteralPath $Repo
try {
    & $Uv @Arguments
    $Code = $LASTEXITCODE
}
finally {
    Pop-Location
}
if ($Code -eq 3) {
    Write-Host "The benchmark finished, but some profiles failed or were skipped; see the summary above." -ForegroundColor Yellow
}
exit $Code
