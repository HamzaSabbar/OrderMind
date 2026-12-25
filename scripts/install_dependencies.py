"""Install the local development stack without running database setup."""

import subprocess
import sys
import tomllib
from pathlib import Path


def main():
    path = Path(__file__).resolve().parents[1] / "pyproject.toml"
    project = tomllib.loads(path.read_text(encoding="utf8"))["project"]
    extras = project["optional-dependencies"]
    packages = [*project["dependencies"], *extras["workspace"], *extras["dev"]]
    pip = [sys.executable, "-m", "pip", "--disable-pip-version-check"]
    subprocess.run([*pip, "install", *packages], check=True)
    subprocess.run([*pip, "check"], check=True)


if __name__ == "__main__":
    main()
