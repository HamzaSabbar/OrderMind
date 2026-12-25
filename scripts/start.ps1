$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot/.."
& .venv/Scripts/python.exe scripts/serve.py
if ($LASTEXITCODE) { throw "OrderMind startup failed. Check the terminal output." }
