#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
# Build, tag, and optionally push open-source angelo-server CPU/GPU container images
# to one or more OCI registries (GHCR, GCP Artifact Registry, Alibaba Cloud ACR, Docker Hub)
# from any Linux build host (GCP VM, workstation, or CI) using Docker or Podman.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
REPO_PARENT="$(cd "${ROOT_DIR}/.." && pwd)"

VARIANT="both"
REGISTRIES=()
TAG="${ANGELO_SERVER_TAG:-3.3.1}"
PLATFORM="${ANGELO_SERVER_PLATFORM:-linux/amd64}"
CONTAINER_TOOL="${CONTAINER_TOOL:-}"
SKIP_CMAKE=0
PUSH=0
TAG_LATEST=1
CPU_INSTALL_DIR="${ANGELO_CPU_INSTALL_DIR:-}"
GPU_INSTALL_DIR="${ANGELO_GPU_INSTALL_DIR:-}"
DIGEST_OUT="${ANGELO_SERVER_DIGEST_OUT:-}"
INCLUDE_AGENT_RUNTIME="${ANGELO_INCLUDE_AGENT_RUNTIME:-1}"

CLEANUP_STAGES=()
cleanup_all_stages() {
  local s
  for s in "${CLEANUP_STAGES[@]+"${CLEANUP_STAGES[@]}"}"; do
    [[ -n "${s}" && -d "${s}" ]] && rm -rf "${s}"
  done
}
trap cleanup_all_stages EXIT INT TERM

if [[ -n "${ANGELO_SERVER_REGISTRY:-}" ]]; then
  REGISTRIES+=("${ANGELO_SERVER_REGISTRY}")
fi
if [[ -n "${ANGELO_SERVER_REGISTRIES:-}" ]]; then
  IFS=',' read -r -a _env_regs <<< "${ANGELO_SERVER_REGISTRIES}"
  for _r in "${_env_regs[@]}"; do
    _r="${_r#"${_r%%[![:space:]]*}"}"
    _r="${_r%"${_r##*[![:space:]]}"}"
    if [[ -n "${_r}" ]]; then
      REGISTRIES+=("${_r}")
    fi
  done
fi

usage() {
  cat <<'EOF'
Usage: scripts/angelo/publish_server_images.sh [options]

Build and optionally push angelo-server CPU and GPU container images to one or more OCI registries
(builds each variant once for --platform and tags/pushes across every --registry).

Options:
  --variant <cpu|gpu|both>   Which variant(s) to build (default: both)
  --registry <prefix>        OCI registry/repository prefix (repeatable), e.g.:
                               ghcr.io/<org>/angelo-server
                               asia-southeast1-docker.pkg.dev/<project>/angelo/angelo-server
                               registry.ap-southeast-1.aliyuncs.com/<namespace>/angelo-server
                             (default: local-only "angelo-server")
  --tag <version>            Release version tag (default: 3.3.1 -> <tag>-cpu, <tag>-gpu)
  --platform <os/arch>       Target OCI image platform (default: linux/amd64)
  --no-latest                Do not also tag :cpu / :gpu rolling tags
  --skip-cmake               Skip running build_server_linux.sh; use existing install dirs
  --cpu-install-dir <path>   Path to compiled CPU headless install (relative to repo root or absolute)
  --gpu-install-dir <path>   Path to compiled GPU headless install (relative to repo root or absolute)
  --tool <docker|podman>     Container CLI to use (default: auto-detect docker then podman)
  --digest-out <path.json>   Write JSON manifest of built/pushed image refs and per-registry digests
  --push                     Push tagged images to every --registry after building
  -h, --help                 Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --variant) VARIANT="${2:?missing value for --variant}"; shift 2 ;;
    --registry) REGISTRIES+=("${2:?missing value for --registry}"); shift 2 ;;
    --tag) TAG="${2:?missing value for --tag}"; shift 2 ;;
    --platform) PLATFORM="${2:?missing value for --platform}"; shift 2 ;;
    --no-latest) TAG_LATEST=0; shift ;;
    --skip-cmake) SKIP_CMAKE=1; shift ;;
    --cpu-install-dir) CPU_INSTALL_DIR="${2:?missing value for --cpu-install-dir}"; shift 2 ;;
    --gpu-install-dir) GPU_INSTALL_DIR="${2:?missing value for --gpu-install-dir}"; shift 2 ;;
    --tool) CONTAINER_TOOL="${2:?missing value for --tool}"; shift 2 ;;
    --digest-out) DIGEST_OUT="${2:?missing value for --digest-out}"; shift 2 ;;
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

if [[ "${PUSH}" -eq 1 && ${#REGISTRIES[@]} -eq 0 ]]; then
  echo "--push requires at least one --registry (or ANGELO_SERVER_REGISTRY / ANGELO_SERVER_REGISTRIES)" >&2
  exit 2
fi

IMAGE_BASES=()
if [[ ${#REGISTRIES[@]} -eq 0 ]]; then
  IMAGE_BASES=("angelo-server")
else
  for _r in "${REGISTRIES[@]}"; do
    _clean="${_r%/}"
    if [[ -n "${_clean}" ]]; then
      IMAGE_BASES+=("${_clean}")
    fi
  done
fi

DIGEST_LINES=()

record_digest() {
  local kind="$1"
  local ref="$2"
  local repo="${ref%:*}"
  local matched=""
  local line=""
  while IFS= read -r line; do
    if [[ "${line}" == "${repo}@sha256:"* ]]; then
      matched="${line}"
      break
    fi
  done < <("${CONTAINER_TOOL}" image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "${ref}" 2>/dev/null || true)
  DIGEST_LINES+=("${kind}|${ref}|${matched}")
}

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
  if [[ "${INCLUDE_AGENT_RUNTIME}" != "0" && ! -x "${install_dir}/agent-runtime/codex" ]]; then
    echo "Missing bundled Codex runtime '${install_dir}/agent-runtime/codex' (pass ANGELO_AGENT_RUNTIME_DIR to build_server_linux.sh, or set ANGELO_INCLUDE_AGENT_RUNTIME=0 for stateless-only)" >&2
    exit 1
  fi
  if [[ "${kind}" == "gpu" ]]; then
    if [[ -z "$(find "${install_dir}" -path '*/cycles/lib/*' \( -name '*.cubin*' -o -name '*.ptx*' -o -name '*.optixir*' \) -print -quit)" ]]; then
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
      CLEANUP_STAGES+=("${cleanup_stage}")
      rm -rf "${cleanup_stage}"
      mkdir -p "${cleanup_stage}"
      cp -a "${install_dir}/." "${cleanup_stage}/"
      rel_install=".angelo-server-stage-${kind}-$$"
      ;;
  esac

  local primary_base="${IMAGE_BASES[0]}"
  local primary_version_ref="${primary_base}:${TAG}-${kind}"
  local primary_rolling_ref="${primary_base}:${kind}"
  local build_args=(
    build
    --platform "${PLATFORM}"
    -f "${dockerfile}"
    --build-arg "ANGELO_INSTALL_DIR=${rel_install}"
    --build-arg "ANGELO_INCLUDE_AGENT_RUNTIME=${INCLUDE_AGENT_RUNTIME}"
    -t "${primary_version_ref}"
  )
  if [[ "${TAG_LATEST}" -eq 1 ]]; then
    build_args+=(-t "${primary_rolling_ref}")
  fi
  if [[ "${CONTAINER_TOOL}" == "podman" ]]; then
    build_args+=(--format docker)
  fi

  echo "=== Building container image ${primary_version_ref} (${CONTAINER_TOOL}, ${PLATFORM}) ==="
  local rc=0
  "${CONTAINER_TOOL}" "${build_args[@]}" "${ROOT_DIR}" || rc=$?
  if [[ -n "${cleanup_stage}" ]]; then
    rm -rf "${cleanup_stage}"
  fi
  if [[ "${rc}" -ne 0 ]]; then
    exit "${rc}"
  fi

  local idx
  for ((idx = 1; idx < ${#IMAGE_BASES[@]}; idx++)); do
    local extra_base="${IMAGE_BASES[${idx}]}"
    "${CONTAINER_TOOL}" tag "${primary_version_ref}" "${extra_base}:${TAG}-${kind}"
    if [[ "${TAG_LATEST}" -eq 1 ]]; then
      "${CONTAINER_TOOL}" tag "${primary_version_ref}" "${extra_base}:${kind}"
    fi
  done

  if [[ "${PUSH}" -eq 1 ]]; then
    for base in "${IMAGE_BASES[@]}"; do
      local vref="${base}:${TAG}-${kind}"
      local rref="${base}:${kind}"
      echo "=== Pushing ${vref} ==="
      "${CONTAINER_TOOL}" push "${vref}"
      record_digest "${kind}" "${vref}"
      if [[ "${TAG_LATEST}" -eq 1 ]]; then
        echo "=== Pushing ${rref} ==="
        "${CONTAINER_TOOL}" push "${rref}"
      fi
    done
  else
    for base in "${IMAGE_BASES[@]}"; do
      record_digest "${kind}" "${base}:${TAG}-${kind}"
    done
  fi
}

if [[ "${VARIANT}" == "cpu" || "${VARIANT}" == "both" ]]; then
  build_variant "cpu" "${CPU_INSTALL_DIR}"
fi
if [[ "${VARIANT}" == "gpu" || "${VARIANT}" == "both" ]]; then
  build_variant "gpu" "${GPU_INSTALL_DIR}"
fi

if [[ -n "${DIGEST_OUT}" ]]; then
  mkdir -p "$(dirname "${DIGEST_OUT}")"
  python3 - "${DIGEST_OUT}" "${TAG}" "${PLATFORM}" "${PUSH}" "${DIGEST_LINES[@]}" <<'PY'
import json, sys, time
out_path, tag, platform, pushed = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4] == "1"
images = []
for raw in sys.argv[5:]:
    kind, ref, digest = (raw.split("|", 2) + ["", "", ""])[:3]
    images.append({"variant": kind, "ref": ref, "repo_digest": digest or None})
doc = {
    "format": "angelo.server-images/1",
    "tag": tag,
    "platform": platform,
    "pushed": pushed,
    "generated_at": time.time(),
    "images": images,
}
with open(out_path, "w", encoding="utf-8") as fh:
    json.dump(doc, fh, indent=2)
    fh.write("\n")
PY
  echo "Wrote image digest manifest to ${DIGEST_OUT}"
fi

echo "Done (variant=${VARIANT}, platform=${PLATFORM}, registries=${IMAGE_BASES[*]}, tag=${TAG}, pushed=${PUSH})."
