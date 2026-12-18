#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Compile Angelo's on-device macOS Speech dictation helper (`angelo_dictate.swift`)
# into a stripped arm64 Mach-O binary ready for `Angelo.app/Contents/Helpers/angelo_dictate`.
#
# Usage:
#   build_dictate_helper.sh [OUT_BINARY]
set -euo pipefail

SOURCE="$(cd "$(dirname "$0")/../../.." && pwd)"
SWIFT_SRC="$SOURCE/scripts/angelo/macos/angelo_dictate.swift"
OUT="${1:-$SOURCE/build_dictate/angelo_dictate}"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "angelo_dictate is a macOS-only Speech framework helper." >&2
  exit 1
fi
if [[ ! -x /usr/bin/swiftc ]]; then
  echo "/usr/bin/swiftc is required to compile angelo_dictate.swift." >&2
  exit 1
fi

mkdir -p "$(dirname "$OUT")"
ARCH="$(uname -m)"
MIN_VER="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["bundle"]["macos_min_version"])' \
  "$SOURCE/scripts/modules/angelo_identity.json" 2>/dev/null || echo "14.0")"

# Scrub builder source paths so release_checks.py builder-paths passes cleanly.
/usr/bin/swiftc \
  -O \
  -warnings-as-errors \
  -target "${ARCH}-apple-macosx${MIN_VER}" \
  -file-prefix-map "$SOURCE=/build/angelo" \
  -debug-prefix-map "$SOURCE=/build/angelo" \
  -framework Foundation \
  -framework AVFoundation \
  -framework Speech \
  -o "$OUT" \
  "$SWIFT_SRC"

strip -S -x "$OUT"
# Remove absolute /usr/lib/swift LC_RPATH added by swiftc (macOS dyld shared cache provides Swift runtime).
if otool -l "$OUT" | grep -q 'path /usr/lib/swift '; then
  install_name_tool -delete_rpath /usr/lib/swift "$OUT"
  codesign --force --sign - "$OUT" >/dev/null
fi
chmod 755 "$OUT"
"$OUT" --version
"$OUT" --check
