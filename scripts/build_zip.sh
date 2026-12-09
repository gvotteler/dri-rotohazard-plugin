#!/usr/bin/env bash
# Build a clean RotorHazard plugin archive.
#
# macOS Finder's "Compress" adds __MACOSX/.../._manifest.json entries. RotorHazard
# treats any entry ending in "manifest.json" as the plugin manifest, so it tries to
# parse the AppleDouble file as JSON and fails with a UTF-16 decode error.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ARCHIVE="$ROOT/dri.zip"

rm -f "$ARCHIVE"
(
  cd "$ROOT/custom_plugins"
  zip -qr "$ARCHIVE" dri \
    -x '*.DS_Store' \
    -x '__MACOSX/*' \
    -x '*/._*' \
    -x '*/__pycache__/*' \
    -x '*.pyc'
)

python3 - "$ARCHIVE" <<'PY'
import sys
import zipfile

with zipfile.ZipFile(sys.argv[1]) as archive:
    names = archive.namelist()
    bad = [
        name
        for name in names
        if "__MACOSX" in name
        or "__pycache__" in name
        or name.endswith((".DS_Store", ".pyc"))
        or name.rsplit("/", 1)[-1].startswith("._")
    ]
    manifest_entries = [
        name for name in names if name.endswith("manifest.json") and "/._" not in name
    ]
    if bad:
        raise SystemExit("invalid archive entries: " + ", ".join(bad))
    if manifest_entries != ["dri/manifest.json"]:
        raise SystemExit(f"unexpected manifest entries: {manifest_entries}")
print(f"Built {sys.argv[1]} with {len(names)} entries")
PY
