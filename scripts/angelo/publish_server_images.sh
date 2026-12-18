#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
# Build, tag, and optionally push open-source angelo-server CPU/GPU container images
# from any Linux build host (GCP VM, workstation, or CI) using Docker or Podman.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
REPO_PARENT="$(cd "${ROOT_DIR}/.." && pwd)"

VARIANT="both"
REGISTRY="${ANGELO_SERVER_REGISTRY:-}"
TAG="${ANGELO_SERVER_TAG:-3.0.0}"
CONTAINER_TOOL="${CONTAINER_TOOL:-}"
SKIP_CMAKE=0
PUSH=0
TAG_LATEST=1
CPU_INSTALL_DIR="${ANGELO_CPU_INSTALL_DIR:-}"
GPU_INSTALL_DIR="${ANGELO_GPU_INSTALL_DIR:-}"

usage() {
  cat <<'EOF'
Usage: scripts/angelo/publish_server_images.sh [options]

Build and optionally push angelo-server CPU and GPU container images without GitHub Actions.

Options:
  --variant <cpu|gpu|both>   Which variant(s) to build (default: both)
  --registry <prefix>        OCI registry/repository prefix, e.g.:
                               us-central1-docker.pkg.dev/<project>/angelo/angelo-server
                               ghcr.io/<org>/angelo-server
                               docker.io/<org>/angelo-server
                             (default: local-only "angelo-server")
  --tag <version>            Release version tag (default: 3.0.0 -> <tag>-cpu, <tag>-gpu)
  --no-latest                Do not also tag :cpu / :gpu rolling tags
  --skip-cmake               Skip running build_server_linux.sh; use existing install dirs
  --cpu-install-dir <path>   Path to compiled CPU headless install (relative to repo root or absolute)
  --gpu-install-dir <path>   Path to compiled GPU headless install (relative to repo root or absolute)
  --tool <docker|podman>     Container CLI to use (default: auto-detect docker then podman)
  --push                     Push tagged images to --registry after building
  -h, --help                 Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --variant) VARIANT="${2:?missing value for --variant}"; shift 2 ;;
    --registry) REGISTRY="${2:?missing value for --registry}"; shift 2 ;;
    --tag) TAG="${2:?missing value for --tag}"; shift 2 ;;
    --no-latest) TAG_LATEST=0; shift ;;
    --skip-cmake) SKIP_CMAKE=1; shift ;;
    --cpu-install-dir) CPU_INSTALL_DIR="${2:?missing value for --cpu-install-dir}"; shift 2 ;;
    --gpu-install-dir) GPU_INSTALL_DIR="${2:?missing value for --gpu-install-dir}"; shift 2 ;;
    --tool) CONTAINER_TOOL="${2:?missing value for --tool}"; shift 2 ;;
    --push) PUSH=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

case "${VARIANT}" in
  cpu|gpu|both) ;;
  *) echo "Invalid --variant '${VARIANT}' (expected cpu, gpu, or both)" >&2; exit 2 ;;
esac

if [[ -z "${CONTAINER_TOOL}" ]]; then
  if command -v docker >/dev/null 2>&1; then
    CONTAINER_TOOL="docker"
  elif command -v podman >/dev/null 2>&1; then
    CONTAINER_TOOL="podman"
  else
    echo "Neither docker nor podman found in PATH" >&2
    exit 1
  fi
fi

IMAGE_BASE="${REGISTRY:-angelo-server}"
IMAGE_BASE="${IMAGE_BASE%/}"

if [[ "${PUSH}" -eq 1 && -z "${REGISTRY}" ]]; then
  echo "--push requires --registry (or ANGELO_SERVER_REGISTRY)" >&2
  exit 2
fi

build_variant() {
  local kind="$1"
  local dockerfile="${ROOT_DIR}/build_files/docker/angelo-server/Dockerfile.${kind}"
  local install_dir="$2"

  if [[ -z "${install_dir}" ]]; then
    install_dir="${REPO_PARENT}/build-angelo-server-${kind}/install"
  fi
  if [[ "${SKIP_CMAKE}" -eq 0 ]]; then
    echo "=== Building headless Linux binary (${kind}) ==="
    ANGELO_SERVER_INSTALL_DIR="${install_dir}" bash "${SCRIPT_DIR}/build_server_linux.sh" "${kind}"
  fi
  if [[ ! -x "${install_dir}/blender" ]]; then
    echo "Missing executable '${install_dir}/blender' for variant '${kind}'" >&2
    exit 1
  fi
  if [[ "${ANGELO_INCLUDE_AGENT_RUNTIME:-1}" != "0" && ! -x "${install_dir}/agent-runtime/codex" ]]; then
    echo "Missing bundled Codex runtime '${install_dir}/agent-runtime/codex' (pass ANGELO_AGENT_RUNTIME_DIR to build_server_linux.sh, or set ANGELO_INCLUDE_AGENT_RUNTIME=0 for stateless-only)" >&2
    exit 1
  fi
  if [[ "${kind}" == "gpu" ]]; then
    if ! find "${install_dir}" -path '*/cycles/lib/*' \( -name '*.cubin*' -o -name '*.ptx*' -o -name '*.optixir*' \) | grep -q .; then
      echo "Missing compiled Cycles CUDA/OptiX kernels under '${install_dir}' for GPU image variant" >&2
      exit 1
    fi
  fi
  install_dir="$(cd "${install_dir}" && pwd)"

  # Stage inside a clean build context if install_dir lives outside ROOT_DIR.
  local rel_install=""
  local cleanup_stage=""
  case "${install_dir}" in
    "${ROOT_DIR}"/*)
      rel_install="${install_dir#"${ROOT_DIR}"/}"
      ;;
    *)
      cleanup_stage="${ROOT_DIR}/.angelo-server-stage-${kind}-$$"
      trap '[[ -n "${cleanup_stage:-}" ]] && rm -rf "${cleanup_stage}"' EXIT INT TERM
      rm -rf "${cleanup_stage}"
      mkdir -p "${cleanup_stage}"
      cp -a "${install_dir}/." "${cleanup_stage}/"
      rel_install=".angelo-server-stage-${kind}-$$"
      ;;
  esac

  local version_ref="${IMAGE_BASE}:${TAG}-${kind}"
  local rolling_ref="${IMAGE_BASE}:${kind}"
  local build_args=(
    build
    -f "${dockerfile}"
    --build-arg "ANGELO_INSTALL_DIR=${rel_install}"
    -t "${version_ref}"
  )
  if [[ "${TAG_LATEST}" -eq 1 ]]; then
    build_args+=(-t "${rolling_ref}")
  fi
  if [[ "${CONTAINER_TOOL}" == "podman" ]]; then
    build_args+=(--format docker)
  fi

  echo "=== Building container image ${version_ref} (${CONTAINER_TOOL}) ==="
  local rc=0
  "${CONTAINER_TOOL}" "${build_args[@]}" "${ROOT_DIR}" || rc=$?
  if [[ -n "${cleanup_stage}" ]]; then
    rm -rf "${cleanup_stage}"
  fi
  if [[ "${rc}" -ne 0 ]]; then
    exit "${rc}"
  fi

  if [[ "${PUSH}" -eq 1 ]]; then
    echo "=== Pushing ${version_ref} ==="
    "${CONTAINER_TOOL}" push "${version_ref}"
    if [[ "${TAG_LATEST}" -eq 1 ]]; then
      echo "=== Pushing ${rolling_ref} ==="
      "${CONTAINER_TOOL}" push "${rolling_ref}"
    fi
  fi
}

if [[ "${VARIANT}" == "cpu" || "${VARIANT}" == "both" ]]; then
  build_variant "cpu" "${CPU_INSTALL_DIR}"
fi
if [[ "${VARIANT}" == "gpu" || "${VARIANT}" == "both" ]]; then
  build_variant "gpu" "${GPU_INSTALL_DIR}"
fi

echo "Done (variant=${VARIANT}, image=${IMAGE_BASE}, tag=${TAG}, pushed=${PUSH})."
