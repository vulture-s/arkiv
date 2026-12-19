#!/bin/bash
# Build "arkiv DIT.app": a SwiftUI shell + a portable Python running arkiv's own offload.py /
# mhl.py / camera_report.py. No arkiv server, library or venv is needed to run it.
#
#   bash dit-app/build.sh             # tests → build → bundle smoke → dit-app/build/arkiv DIT.app
#   bash dit-app/build.sh --install   # …and copy to ~/Applications
#
# Downloads (cached in dit-app/.cache, each checked against the publisher's SHA-256 list):
#   python-build-standalone (same pin as src-tauri/assemble-backend.sh), ExifTool (exiftool.org),
#   xxhash wheel (PyPI, version pinned in constraints.txt). ffprobe is NOT bundled (licensing):
#   if the Mac has one (Homebrew etc.) config.py finds it; without it the report leaves
#   TC / duration / FPS empty and says so.
# Ad-hoc signed: fine on the Mac that built it. A Developer ID + notarization is needed before
# handing the .app to anyone else.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
OUT="$HERE/build"
CACHE="$HERE/.cache"
APP="$OUT/arkiv DIT.app"
TARGET="arm64-apple-macos14.0"

PY_VERSION="3.12.13"
PBS_TAG="20260623"
PBS_FILE="cpython-${PY_VERSION}+${PBS_TAG}-aarch64-apple-darwin-install_only.tar.gz"
PBS_BASE="https://github.com/astral-sh/python-build-standalone/releases/download/${PBS_TAG}"
XXHASH_PIN="$(grep -E '^xxhash==' "$REPO/constraints.txt" | head -1)"
[ -n "$XXHASH_PIN" ] || { echo "xxhash pin not found in constraints.txt"; exit 1; }
# Only these arkiv modules ship. tests/test_camera_report_from_dir.py pins that camera_report +
# clipmeta import no db / ingest; the bundle smoke below imports every one of them.
SRC_FILES=(offload.py mhl.py orphan_guard.py camera_report.py clipmeta.py config.py mediatypes.py)

mkdir -p "$OUT" "$CACHE"

sha256_ok() {  # <file> <expected-hex>
  [ "$(shasum -a 256 "$1" | awk '{print $1}')" = "$2" ]
}

echo "== swift tests"
swiftc -swift-version 5 -target "$TARGET" "$HERE/Events.swift" "$HERE/tests/main.swift" -o "$OUT/dit-tests"
"$OUT/dit-tests"

echo "== compile app"
swiftc -O -swift-version 5 -target "$TARGET" -parse-as-library \
  "$HERE/Events.swift" "$HERE/App.swift" -o "$OUT/ArkivDIT"

echo "== python-build-standalone $PY_VERSION ($PBS_TAG)"
if [ ! -f "$CACHE/$PBS_FILE" ]; then
  curl -fsSL "$PBS_BASE/${PBS_FILE//+/%2B}" -o "$CACHE/$PBS_FILE.part"
  mv "$CACHE/$PBS_FILE.part" "$CACHE/$PBS_FILE"
fi
[ -f "$CACHE/SHA256SUMS-$PBS_TAG" ] || curl -fsSL "$PBS_BASE/SHA256SUMS" -o "$CACHE/SHA256SUMS-$PBS_TAG"
want="$(grep " $PBS_FILE\$" "$CACHE/SHA256SUMS-$PBS_TAG" | awk '{print $1}')"
[ -n "$want" ] && sha256_ok "$CACHE/$PBS_FILE" "$want" || { echo "python tarball SHA-256 mismatch"; rm -f "$CACHE/$PBS_FILE"; exit 1; }

echo "== ExifTool"
ET_VER="$(cat "$CACHE/exiftool-ver.txt" 2>/dev/null || true)"
if [ -z "$ET_VER" ]; then
  ET_VER="$(curl -fsSL https://exiftool.org/ver.txt | tr -d '[:space:]')"
  echo "$ET_VER" > "$CACHE/exiftool-ver.txt"
fi
ET_FILE="Image-ExifTool-${ET_VER}.tar.gz"
if [ ! -f "$CACHE/$ET_FILE" ]; then
  # exiftool.org lists the checksums but serves the tarball from SourceForge.
  curl -fsSL "https://sourceforge.net/projects/exiftool/files/$ET_FILE/download" -o "$CACHE/$ET_FILE.part"
  mv "$CACHE/$ET_FILE.part" "$CACHE/$ET_FILE"
  curl -fsSL "https://exiftool.org/checksums.txt" -o "$CACHE/exiftool-checksums-$ET_VER.txt"
fi
want="$(grep -E "^SHA2-256\($ET_FILE\)" "$CACHE/exiftool-checksums-$ET_VER.txt" | awk -F'= ' '{print $2}')"
[ -n "$want" ] && sha256_ok "$CACHE/$ET_FILE" "$want" || { echo "ExifTool SHA-256 mismatch"; rm -f "$CACHE/$ET_FILE"; exit 1; }

echo "== assemble bundle"
rm -rf "$APP"
RES="$APP/Contents/Resources"
mkdir -p "$APP/Contents/MacOS" "$RES/arkiv" "$RES/site-packages" "$RES/exiftool"
cp "$OUT/ArkivDIT" "$APP/Contents/MacOS/ArkivDIT"
cp "$HERE/Info.plist" "$APP/Contents/Info.plist"
[ -f "$REPO/src-tauri/icons/icon.icns" ] && cp "$REPO/src-tauri/icons/icon.icns" "$RES/AppIcon.icns"

tar xzf "$CACHE/$PBS_FILE" -C "$RES"            # → Resources/python
PYLIB="$(echo "$RES"/python/lib/python3.*)"
rm -rf "$PYLIB/tkinter" "$PYLIB/idlelib" "$PYLIB/turtledemo" "$PYLIB/test" "$PYLIB"/lib-dynload/_tkinter* \
       "$RES"/python/lib/tcl[0-9]* "$RES"/python/lib/tk[0-9]* "$RES"/python/lib/itcl[0-9]* \
       "$RES"/python/lib/thread[0-9]* "$RES"/python/lib/libtcl* "$RES"/python/lib/libtk*

# xxhash only (mhl.py's one non-stdlib import). Installed with the bundled interpreter so the
# wheel matches its ABI; pip itself is removed afterwards (nothing installs at runtime).
"$RES/python/bin/python3" -m pip install --quiet --disable-pip-version-check --no-deps \
  --only-binary :all: --target "$RES/site-packages" "$XXHASH_PIN"
rm -rf "$PYLIB/site-packages/pip" "$PYLIB"/site-packages/pip-*.dist-info "$RES/python/bin/pip"*
find "$RES" -name __pycache__ -type d -prune -exec rm -rf {} +

for f in "${SRC_FILES[@]}"; do cp "$REPO/$f" "$RES/arkiv/$f"; done
tar xzf "$CACHE/$ET_FILE" -C "$CACHE"
cp "$CACHE/Image-ExifTool-$ET_VER/exiftool" "$RES/exiftool/exiftool"
cp -R "$CACHE/Image-ExifTool-$ET_VER/lib" "$RES/exiftool/lib"
chmod +x "$RES/exiftool/exiftool"

echo "== bundle smoke (bundled python, synthetic files only)"
SMOKE="$(mktemp -d)"
trap 'rm -rf "$SMOKE"' EXIT
mkdir -p "$SMOKE/card/DCIM/100TEST" "$SMOKE/a" "$SMOKE/b" "$SMOKE/state"
for i in 1 2 3; do head -c $((200000 * i)) /dev/urandom > "$SMOKE/card/DCIM/100TEST/C000$i.MP4"; done
export PYTHONPATH="$RES/site-packages" PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 \
       ARKIV_PROJECT_ROOT="$SMOKE/state" ARKIV_EXIFTOOL_PATH="$RES/exiftool/exiftool"
( cd "$RES/arkiv" && "$RES/python/bin/python3" -s -c \
  "import offload, mhl, camera_report, clipmeta, orphan_guard, xxhash, sys; \
   bad = {'db','ingest'} & set(sys.modules); assert not bad, bad; print('imports ok')" )
"$RES/exiftool/exiftool" -ver >/dev/null && echo "exiftool ok ($ET_VER)"
( cd "$SMOKE/state" && "$RES/python/bin/python3" -s -u "$RES/arkiv/offload.py" --src "$SMOKE/card" \
    --dst "$SMOKE/a" --dst "$SMOKE/b" --progress json --resume "$SMOKE/state/s.json" ) > "$SMOKE/out.jsonl"
tail -1 "$SMOKE/out.jsonl" | "$RES/python/bin/python3" -s -c \
  "import json,sys; d=json.loads(sys.stdin.read()); assert d['type']=='done' and d['code']==0, d; \
   assert all(s['verified_files']==3 and s['mhl_path'] for s in d['summary'].values()), d; print('offload ok: 3 files × 2 dst, MHL written')"
cmp -s "$SMOKE/card/DCIM/100TEST/C0003.MP4" "$SMOKE/b/DCIM/100TEST/C0003.MP4" && echo "bytes ok"
( cd "$SMOKE/state" && "$RES/python/bin/python3" -s "$RES/arkiv/camera_report.py" --from-dir "$SMOKE/card" \
    --output "$SMOKE/r.csv" ) >/dev/null 2>"$SMOKE/report.err" || true
grep -q "C0001.MP4" "$SMOKE/r.csv" && echo "report ok (rows written; synthetic files carry no metadata)"
unset PYTHONPATH PYTHONNOUSERSITE PYTHONDONTWRITEBYTECODE ARKIV_PROJECT_ROOT ARKIV_EXIFTOOL_PATH

echo "== sign (ad-hoc)"
# Every Mach-O under Resources first (python, its dylibs, the xxhash extension), then the app.
while IFS= read -r -d '' f; do
  if file -b "$f" | grep -q "Mach-O"; then codesign --force -s - "$f" 2>/dev/null; fi
done < <(find "$RES" -type f \( -perm -u+x -o -name '*.so' -o -name '*.dylib' \) -print0)
codesign --force -s - "$APP"
codesign --verify --strict "$APP"
du -sh "$APP" | awk '{print "size: "$1}'

if [ "${1:-}" = "--install" ]; then
  DEST="$HOME/Applications/arkiv DIT.app"
  mkdir -p "$HOME/Applications"
  if [ -e "$DEST" ]; then
    bid=$(/usr/libexec/PlistBuddy -c "Print :CFBundleIdentifier" "$DEST/Contents/Info.plist" 2>/dev/null || true)
    [ "$bid" = "com.vulture-s.arkiv.dit" ] || { echo "refusing to replace $DEST (bundle id '$bid')"; exit 2; }
    rm -rf "$DEST"
  fi
  ditto "$APP" "$DEST"
  echo "installed → $DEST"
else
  echo "built → $APP"
fi
