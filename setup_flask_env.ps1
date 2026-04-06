param(
  [string]$VenvName = ".venv"
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path $VenvName)) {
  python -m venv $VenvName
}

$python = Join-Path $VenvName "Scripts\\python.exe"

& $python -m pip install --upgrade pip
& $python -m pip install -r requirements.txt

Write-Host ""
Write-Host "Flask environment ready."
Write-Host "Run app with:"
Write-Host "  .\\$VenvName\\Scripts\\python.exe gui.py"
