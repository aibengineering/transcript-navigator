# Launch the stream transcript web UI (sections + combined transcript).
param(
    [string]$HostAddress = "127.0.0.1",
    [int]$Port = 8765
)

$Project = Split-Path -Parent $PSScriptRoot
Set-Location $Project
$LocalUv = Join-Path $Project "bin\uv.exe"
$Uv = if (Test-Path $LocalUv) { $LocalUv } else { "uv" }
Write-Host "Starting transcript UI on http://${HostAddress}:${Port}/"
& $Uv run --managed-python --python 3.12 python src\serve_ui.py --host $HostAddress --port $Port
