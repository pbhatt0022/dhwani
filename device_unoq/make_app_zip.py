"""Build dhwani-edge-node.zip for App Lab import (My Apps -> Import).

App Lab import is zip-only and requires forward-slash entry names — PowerShell's
Compress-Archive writes backslashes and fails with "main python file missing"
(docs/known_issues.md #7). Run from anywhere:

    python device_unoq/make_app_zip.py

Writes dhwani-edge-node.zip to the repo root.
"""
import os
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = Path(__file__).resolve().parent / "app"
DEST = ROOT / "dhwani-edge-node.zip"


def main():
    if DEST.exists():
        DEST.unlink()
    with zipfile.ZipFile(DEST, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(APP.rglob("*")):
            if path.is_dir() or "__pycache__" in path.parts:
                continue
            arc = path.relative_to(APP).as_posix()  # forward slashes, always
            z.write(path, arc)
            print(f"  {arc}")
    print(f"wrote {DEST} ({DEST.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
