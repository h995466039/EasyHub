# Easy Hub backend launcher (Windows PowerShell).
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path ".venv")) {
    python -m venv .venv
}
& ".\.venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt
$env:EASYHUB_DEV_MODE = if ($env:EASYHUB_DEV_MODE) { $env:EASYHUB_DEV_MODE } else { "true" }
& ".\.venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
