param(
    [string] $Database = "results/control.db",
    [int] $Port = 8765,
    [string] $Python = "python",
    [string] $ActivityDirectory = "results/activity"
)

$ErrorActionPreference = "Stop"
$Repo = Split-Path -Parent $PSScriptRoot

Push-Location -LiteralPath $Repo
try {
    $Parent = Split-Path -Parent $Database
    if ($Parent -and -not (Test-Path -LiteralPath $Parent -PathType Container)) {
        New-Item -ItemType Directory -Path $Parent -Force | Out-Null
    }

    $Command = @("-m", "evolution_lab", "serve", "--db", $Database, "--port", $Port)
    if (Test-Path -LiteralPath "web/dist/index.html" -PathType Leaf) {
        $Command += @("--web", "web/dist")
    }
    if (Test-Path -LiteralPath $ActivityDirectory -PathType Container) {
        $Command += @("--archive-dir", $ActivityDirectory)
    }
    & $Python @Command
    exit $LASTEXITCODE
}
finally {
    Pop-Location
}
