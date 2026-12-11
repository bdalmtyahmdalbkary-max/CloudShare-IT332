#!/usr/bin/env bash
# Build the archive that requirement 9 asks for: source code + Dockerfile + README.md.
#
#   ./scripts/package_submission.sh [output-dir]
#
# Design notes:
#   * Archiving uses Python's standard-library `zipfile`, so the script works on a
#     bare Ubuntu host that has no `zip` package installed.
#   * Only project files travel. The virtualenv, caches and any local `.env` are
#     excluded — shipping a filled-in .env would leak the internal token.
#   * The file list and a SHA-256 checksum are printed, so the student can confirm
#     exactly what was submitted.
set -euo pipefail

cd "$(dirname "$0")/.."

OUT_DIR="${1:-$(pwd)}"
NAME="cloudshare-it332-submission"

exec python3 - "$OUT_DIR" "$NAME" <<'PY'
"""Create the submission zip with the standard library only."""

import hashlib
import os
import sys
import zipfile

out_dir, name = sys.argv[1], sys.argv[2]
archive = os.path.join(out_dir, f"{name}.zip")

# The deliverables named by the brief, plus the code and docs needed to run and defend it.
INCLUDE = [
    "app", "tests", "scripts", "iam", "nginx", "docs",
    "Dockerfile", "docker-compose.yml", "wsgi.py",
    "requirements.txt", "requirements-dev.txt",
    "README.md", "CHANGELOG.md", ".env.example", ".dockerignore",
]
SKIP_DIRS = {"__pycache__", ".pytest_cache", ".venv", ".git", "node_modules"}
SKIP_FILES = {".env"}

missing = [item for item in INCLUDE if not os.path.exists(item)]
if missing:
    sys.exit(f"ERROR: missing required path(s): {', '.join(missing)}")


def collect(path: str):
    """Yield file paths under `path`, skipping caches and local secrets."""
    if os.path.isfile(path):
        if os.path.basename(path) not in SKIP_FILES:
            yield path
        return
    for root, dirs, files in os.walk(path):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for filename in sorted(files):
            if filename in SKIP_FILES or filename.endswith((".pyc", ".pyo")):
                continue
            yield os.path.join(root, filename)


written = 0
os.makedirs(out_dir, exist_ok=True)
with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
    for entry in INCLUDE:
        for file_path in collect(entry):
            bundle.write(file_path, os.path.relpath(file_path, os.getcwd()))
            written += 1

with open(archive, "rb") as handle:
    digest = hashlib.sha256(handle.read()).hexdigest()

with zipfile.ZipFile(archive) as bundle:
    names = bundle.namelist()
    bad = bundle.testzip()
    tops = sorted({item.split("/")[0] for item in names})
    has_dockerfile = "Dockerfile" in names
    has_readme = "README.md" in names

print(f"Archive:  {archive}")
print(f"Size:     {os.path.getsize(archive) / 1024:.0f} KiB")
print(f"Files:    {written}")
print(f"SHA-256:  {digest}")
print()
print("Top-level entries:")
for top in tops:
    print(f"  - {top}")
print()
print(f"Integrity: {'OK' if bad is None else f'CORRUPT at {bad}'}")
print(f"Dockerfile: {'present' if has_dockerfile else 'MISSING'}   README.md: {'present' if has_readme else 'MISSING'}")

if bad is not None or not (has_dockerfile and has_readme):
    sys.exit(1)
PY