#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
# Container and CLI entrypoint for angelo-server (CPU and GPU headless builds).

set -euo pipefail

BIN="${ANGELO_SERVER_BINARY:-/opt/angelo/blender}"
HOST="${ANGELO_SERVER_HOST:-0.0.0.0}"
PORT="${ANGELO_SERVER_PORT:-8420}"
MODE="${ANGELO_SERVER_MODE:-both}"
WORKERS="${ANGELO_SERVER_WORKERS:-2}"
MIN_WORKERS="${ANGELO_SERVER_MIN_WORKERS:-}"
IDLE_SECONDS="${ANGELO_SERVER_IDLE_SECONDS:-0}"
MAX_WORKER_RSS_MB="${ANGELO_SERVER_MAX_WORKER_RSS_MB:-1536}"
AGENT_IDLE_SECONDS="${ANGELO_AGENT_IDLE_SECONDS:-300}"
MAX_SESSIONS="${ANGELO_SERVER_MAX_SESSIONS:-8}"
WORKSPACE="${ANGELO_SERVER_WORKSPACE:-/var/lib/angelo/jobs}"
SERVER_SCRIPT="${ANGELO_SERVER_SCRIPT:-/opt/angelo/angelo_server.py}"

if [[ ! -x "${BIN}" ]]; then
  echo "angelo-server entrypoint: binary not executable at ${BIN}" >&2
  exit 1
fi

PYTHON_BIN=""
for candidate in "${BIN%/*}"/*/python/bin/python3.[0-9]*; do
  if [[ -x "${candidate}" && "${candidate}" != *-config ]]; then
    PYTHON_BIN="${candidate}"
    break
  fi
done
if [[ -z "${PYTHON_BIN}" ]]; then
  PYTHON_BIN="$(command -v python3)"
fi

if [[ "${1:-}" == "--healthcheck" ]]; then
  exec "${PYTHON_BIN}" -c "import sys, urllib.request; r = urllib.request.urlopen('http://127.0.0.1:${PORT}/healthz', timeout=3); sys.exit(0 if r.status == 200 else 1)"
fi

EXTRA_ARGS=()
if [[ -n "${MIN_WORKERS}" ]]; then
  EXTRA_ARGS+=(--min-workers "${MIN_WORKERS}")
fi

exec "${PYTHON_BIN}" "${SERVER_SCRIPT}" \
  --binary "${BIN}" \
  --host "${HOST}" \
  --port "${PORT}" \
  --mode "${MODE}" \
  --workers "${WORKERS}" \
  --worker-idle-seconds "${IDLE_SECONDS}" \
  --max-worker-rss-mb "${MAX_WORKER_RSS_MB}" \
  --agent-idle-seconds "${AGENT_IDLE_SECONDS}" \
  --max-sessions "${MAX_SESSIONS}" \
  --workspace "${WORKSPACE}" \
  ${EXTRA_ARGS[@]+"${EXTRA_ARGS[@]}"} \
  "$@"
