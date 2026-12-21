#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
# Compile Angelo's zero-dependency macOS Vision + AVFoundation webcam facial MoCap helper.
set -euo pipefail

SOURCE="$(cd "$(dirname "$0")/../../.." && pwd)"
SWIFT_SRC="$SOURCE/scripts/angelo/macos/angelo_facecam.swift"
OUT="${1:-$SOURCE/build_facecam/angelo_facecam}"

if [[ "$(uname -s)" != "Darwin" ]] || [[ ! -x /usr/bin/swiftc ]]; then
  echo "macOS /usr/bin/swiftc is required to compile angelo_facecam.swift." >&2
  exit 1
fi

mkdir -p "$(dirname "$OUT")"
ARCH="$(uname -m)"
MIN_VER="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["bundle"]["macos_min_version"])' \
  "$SOURCE/scripts/modules/angelo_identity.json" 2>/dev/null || echo "14.0")"

/usr/bin/swiftc \
  -O \
  -warnings-as-errors \
  -target "${ARCH}-apple-macosx${MIN_VER}" \
  -file-prefix-map "$SOURCE=/build/angelo" \
  -debug-prefix-map "$SOURCE=/build/angelo" \
  -framework Foundation \
  -framework AVFoundation \
  -framework CoreMedia \
  -framework Vision \
  -o "$OUT" \
  "$SWIFT_SRC"

strip -S -x "$OUT"
if otool -l "$OUT" | grep -q 'path /usr/lib/swift '; then
  install_name_tool -delete_rpath /usr/lib/swift "$OUT"
  codesign --force --sign - "$OUT" >/dev/null
fi
chmod 755 "$OUT"
"$OUT" --version
"$OUT" --check
