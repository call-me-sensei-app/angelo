#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
# Backward-compatible Linux wrapper around the cross-platform builder scripts/angelo/build_server.py.

set -euo pipefail

VARIANT="${1:-cpu}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
REPO_PARENT="$(cd "${ROOT_DIR}/.." && pwd)"

if [[ -z "${ANGELO_SERVER_BUILD_DIR:-}" ]]; then
  export ANGELO_SERVER_BUILD_DIR="${REPO_PARENT}/build-angelo-server-${VARIANT}"
fi

exec python3 "${SCRIPT_DIR}/build_server.py" "${VARIANT}" --platform linux "${@:2}"
