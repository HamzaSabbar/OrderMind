$ErrorActionPreference = "Stop"
Set-Location "$PSScriptRoot/.."
python -B data/OrderMind_MVP/00_checks/verify_files.py
if ($LASTEXITCODE) { throw "Dataset verification failed" }
if (!(Test-Path .venv/Scripts/python.exe)) {
    python -m venv .venv
    if ($LASTEXITCODE) { throw "Virtual environment creation failed" }
}
$python = ".venv/Scripts/python.exe"
& $python scripts/install_dependencies.py
if ($LASTEXITCODE) { throw "Dependency installation failed" }
& $python scripts/database.py setup
if ($LASTEXITCODE) { throw "Database setup failed" }
& $python -m scripts.workspace
if ($LASTEXITCODE) { throw "Workspace setup failed" }
