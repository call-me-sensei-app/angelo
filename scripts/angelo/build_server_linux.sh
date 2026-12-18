#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
# Build helper for slim open-source angelo-server Linux headless variants (`cpu` | `gpu`).

set -euo pipefail

VARIANT="${1:-cpu}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
REPO_PARENT="$(cd "${ROOT_DIR}/.." && pwd)"

case "${VARIANT}" in
  cpu)
    PRESET_FILE="${ROOT_DIR}/build_files/cmake/config/angelo_server_cpu.cmake"
    BUILD_DIR="${ANGELO_SERVER_BUILD_DIR:-${REPO_PARENT}/build-angelo-server-cpu}"
    ;;
  gpu)
    PRESET_FILE="${ROOT_DIR}/build_files/cmake/config/angelo_server_gpu.cmake"
    BUILD_DIR="${ANGELO_SERVER_BUILD_DIR:-${REPO_PARENT}/build-angelo-server-gpu}"
    ;;
  *)
    echo "Usage: $0 [cpu|gpu]" >&2
    exit 2
    ;;
esac

if [[ ! -f "${PRESET_FILE}" ]]; then
  echo "Missing CMake preset: ${PRESET_FILE}" >&2
  exit 1
fi

INSTALL_DIR="${ANGELO_SERVER_INSTALL_DIR:-${BUILD_DIR}/install}"
JOBS="${ANGELO_BUILD_JOBS:-$(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN 2>/dev/null || echo 8)}"
AGENT_RUNTIME_DIR="${ANGELO_AGENT_RUNTIME_DIR:-}"
if [[ -z "${AGENT_RUNTIME_DIR}" && -d "${ROOT_DIR}/release/agent-runtime-linux" ]]; then
  AGENT_RUNTIME_DIR="${ROOT_DIR}/release/agent-runtime-linux"
fi
REQUIRE_AGENT_RUNTIME="${ANGELO_REQUIRE_AGENT_RUNTIME:-ON}"

CMAKE_EXTRA=()
if [[ -n "${AGENT_RUNTIME_DIR}" ]]; then
  CMAKE_EXTRA+=(-DANGELO_AGENT_RUNTIME_DIR="${AGENT_RUNTIME_DIR}" -DANGELO_REQUIRE_AGENT_RUNTIME="${REQUIRE_AGENT_RUNTIME}")
elif [[ "${REQUIRE_AGENT_RUNTIME}" == "ON" ]]; then
  echo "WARNING: ANGELO_AGENT_RUNTIME_DIR not set; set ANGELO_AGENT_RUNTIME_DIR=<pinned-codex-linux-dir> to bundle Codex (or ANGELO_REQUIRE_AGENT_RUNTIME=OFF for stateless-only)." >&2
fi

cmake -S "${ROOT_DIR}" -B "${BUILD_DIR}" \
  -C "${PRESET_FILE}" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_INSTALL_PREFIX="${INSTALL_DIR}" \
  ${CMAKE_EXTRA[@]+"${CMAKE_EXTRA[@]}"}

cmake --build "${BUILD_DIR}" --parallel "${JOBS}"
cmake --install "${BUILD_DIR}"

echo "Built angelo-server (${VARIANT}) -> ${INSTALL_DIR}"
