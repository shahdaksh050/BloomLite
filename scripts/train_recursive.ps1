param(
    [string]$Period = "3y",
    [int]$Horizon = 5,
    [int]$Rounds = 3,
    [switch]$OfflineSynthetic
)

$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot\..\backend"

$argsList = @("run", "python", "-m", "app.learning_loop.train_recursive", "--period", $Period, "--horizon", "$Horizon", "--rounds", "$Rounds")
if ($OfflineSynthetic) {
    $argsList += "--offline-synthetic"
}

& uv @argsList
exit $LASTEXITCODE
