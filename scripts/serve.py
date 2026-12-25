"""Run the three local ASGI apps together until Ctrl+C."""

import os
import subprocess
import sys
import time
from pathlib import Path

from database import ROOT, main

os.chdir(ROOT)
main("start")
os.environ["ORDERMIND_STATE"] = str(ROOT / ".local/holds.sqlite3")
apps = [
    ("partners:supplier", 8001, Path("data/OrderMind_MVP/04_external")),
    ("partners:transport", 8002, Path("data/OrderMind_MVP/04_external")),
    ("app.main:app", 8000, ROOT),
]
children = []
try:
    for target, port, directory in apps:
        children.append(
            subprocess.Popen(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "uvicorn",
                    target,
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                ],
                cwd=directory,
            )
        )
    while all(child.poll() is None for child in children):
        time.sleep(0.5)
    raise SystemExit("A service exited unexpectedly. Check ports 8000-8002.")
except KeyboardInterrupt:
    pass
finally:
    for child in children:
        if child.poll() is None:
            child.terminate()
    for child in children:
        child.wait()
