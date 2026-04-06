$ErrorActionPreference = "Stop"

if (-not (Test-Path ".venv\\Scripts\\python.exe")) {
  Write-Host "Virtual environment not found. Run .\\setup_flask_env.ps1 first."
  exit 1
}

if (-not $env:GOOGLE_CLIENT_ID) {
  Write-Host "GOOGLE_CLIENT_ID is not set. Set it in PowerShell before running if you want Google login."
}

if (-not $env:GOOGLE_CLIENT_SECRET) {
  Write-Host "GOOGLE_CLIENT_SECRET is not set. Set it in PowerShell before running if you want Google login."
}

& .\.venv\Scripts\python.exe gui.py
