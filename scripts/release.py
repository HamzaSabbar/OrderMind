"""Repeat the local MVP 0.1.1 checks without replacing the dashboard report."""

import subprocess
import sys

import httpx
from sqlalchemy import text

from app.workspace.database import workspace_transaction
from scripts import capture, validate
from scripts.workspace import ROOT


def workspace_state():
    # Compare the workspace at the boundaries without logging any buyer data.
    with workspace_transaction() as repo:
        return {
            table: repo.db.execute(
                text(f"SELECT id, to_jsonb(t) FROM workspace.{table} t ORDER BY id")
            ).all()
            for table in (
                "prospects",
                "receiving_sites",
                "order_drafts",
                "order_versions",
                "evaluations",
                "scenarios",
            )
        }


def audit(replay=False):
    import json

    capture.CAPTURE = ROOT / ".local" / "mvp-0.1.1.json"
    validate.REPORTS = ROOT / "reports" / "mvp-0.1.1"
    data = json.loads(capture.CAPTURE.read_text(encoding="utf8")) if replay else capture.capture()
    validate.validate(data)


def main():
    if not __debug__:
        raise RuntimeError("Run release checks with Python assertions enabled")
    if sys.argv[1:] == ["--replay"]:
        audit(replay=True)
        return
    if sys.argv[1:]:
        raise SystemExit("Usage: python -m scripts.release [--replay]")
    httpx.get("http://127.0.0.1:8000/health", trust_env=False, timeout=15).raise_for_status()
    baseline = workspace_state()
    factory = capture.state()
    try:
        for args in [
            ["-B", "data/OrderMind_MVP/00_checks/verify_files.py"],
            ["-m", "ruff", "check", "app", "scripts", "tests", "migrations"],
            ["-m", "ruff", "format", "--check", "app", "scripts", "tests", "migrations"],
            ["-m", "pytest", "-q"],
            ["-m", "scripts.check_release"],
        ]:
            subprocess.run([sys.executable, *args], check=True, cwd=ROOT)
        audit()
    finally:
        if factory != capture.state() or baseline != workspace_state():
            raise RuntimeError(
                "Factory, holds or workspace changed during checks. Investigate before release."
            )
    print("Release checks passed with unchanged workspace, factory rows and hold state.")


if __name__ == "__main__":
    main()
