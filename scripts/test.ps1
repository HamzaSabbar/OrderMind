$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot/.."
& .venv/Scripts/python.exe -m pytest -q
if ($LASTEXITCODE) { throw "Tests failed" }
