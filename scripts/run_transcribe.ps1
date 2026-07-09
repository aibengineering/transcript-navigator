$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Project = Split-Path -Parent $ScriptDir
$LocalUv = Join-Path $Project "bin\uv.exe"
$Uv = if (Test-Path $LocalUv) { $LocalUv } else { "uv" }
$SharedPython = Join-Path $Project ".uv-python"

$env:UV_PYTHON_INSTALL_DIR = $SharedPython
$env:UV_MANAGED_PYTHON = "1"
$env:PYTORCH_CUDA_ALLOC_CONF = "expandable_segments:True"

Set-Location $Project
& $Uv run --managed-python --python 3.12 python src\transcribe_parakeet.py @args
