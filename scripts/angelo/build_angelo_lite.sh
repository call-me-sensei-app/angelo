#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
# Build and smoke-test the standalone Tier-3 native C++20 `angelo-lite` binary.
set -euo pipefail

BUILD_DIR="${1:-build-v300-release.noindex}"
JOBS="${JOBS:-$(sysctl -n hw.ncpu 2>/dev/null || nproc 2>/dev/null || echo 8)}"
OS="$(uname -s)"

cmake --build "$BUILD_DIR" --target angelo-lite --parallel "$JOBS"

EXE_NAME="angelo-lite"
case "$OS" in
  MINGW*|MSYS*|CYGWIN*) EXE_NAME="angelo-lite.exe" ;;
esac

BIN=""
for cand in \
  "$BUILD_DIR/bin/$EXE_NAME" \
  "$BUILD_DIR/bin/Release/$EXE_NAME" \
  "$BUILD_DIR/bin/RelWithDebInfo/$EXE_NAME" \
  "$BUILD_DIR/bin/Debug/$EXE_NAME"; do
  if [[ -f "$cand" ]]; then
    BIN="$cand"
    break
  fi
done

if [[ -z "$BIN" ]]; then
  echo "error: expected $EXE_NAME under $BUILD_DIR/bin" >&2
  exit 1
fi

ls -lh "$BIN"
if [[ "$OS" == "Darwin" ]]; then
  otool -L "$BIN"
  APP_BIN="$BUILD_DIR/bin/Angelo.app/Contents/MacOS/angelo-lite"
  if [[ -d "$BUILD_DIR/bin/Angelo.app/Contents/MacOS" ]]; then
    cp "$BIN" "$APP_BIN"
    # Replace any absolute build-tree LC_RPATHs with the bundle-relative install RPATHs.
    while IFS= read -r rp; do
      if [[ "$rp" == /* ]]; then
        install_name_tool -delete_rpath "$rp" "$APP_BIN" 2>/dev/null || true
      fi
    done < <(otool -l "$APP_BIN" | awk '/cmd LC_RPATH/{f=1;next} f&&/path /{print $2; f=0}')
    for want_rp in "@executable_path/../Resources/lib" "@executable_path/lib" "@executable_path"; do
      install_name_tool -add_rpath "$want_rp" "$APP_BIN" 2>/dev/null || true
    done
    strip "$APP_BIN" || true
    codesign --force --sign - "$APP_BIN"
    ls -lh "$APP_BIN"
    "$APP_BIN" version
  else
    "$BIN" version
  fi
elif [[ "$OS" == "Linux" ]]; then
  ldd "$BIN" || true
  "$BIN" version
else
  "$BIN" version
fi
