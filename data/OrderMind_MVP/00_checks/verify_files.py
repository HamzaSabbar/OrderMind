"""Verify all distributed files against the packaged manifest, using only Python 3."""
from pathlib import Path
from hashlib import sha256

root = Path(__file__).resolve().parent.parent
lines = (root / "00_checks" / "sha256.txt").read_text(encoding="utf-8").splitlines()
errors = []
for line in lines:
    digest, relative = line.split("  ", 1)
    path = root / relative
    if not path.is_file() or sha256(path.read_bytes()).hexdigest() != digest:
        errors.append(relative)
if errors:
    raise SystemExit("Missing or changed files\n" + "\n".join(errors))
print(f"Verified {len(lines)} files.")

