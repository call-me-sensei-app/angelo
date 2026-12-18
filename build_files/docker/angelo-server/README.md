<!-- SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd. -->
<!-- SPDX-License-Identifier: GPL-2.0-or-later -->

# Angelo Headless Server (`angelo-server`)

Self-hostable open-source headless Angelo server supporting **both** stateless compute and stateful agentic creation (with bundled Codex + live Three.js browser preview) from a single slim headless build:

- **Stateless compute pool (`--mode stateless | both`)**: warm isolated workers with strict per-job factory reset for `scene_program`, `blockout_render`, `cloth_sim`, `batch_rig_export`, `mesh_to_hair`, and `geonodes_recook`.
- **Stateful agentic & preview sessions (`--mode agent | both`)**: prompt-driven 3D creation (e.g. building blockout scenes, placing cameras, inspecting views, rendering 4-pass blockout video guides, running cloth/hair sims) via Angelo's bundled shared `codex app-server` (~53 MB shared RAM, 0 MB when idle) plus direct no-agent tool calls and live Three.js browser preview streaming (`/v1/preview/<token>/`).
- **Low-RAM controls**: bounded Blender undo/cache limits (`undo_steps=2` / `64 MB` stateless, `undo_steps=8` / `256 MB` stateful), RSS high-water worker recycling (`ANGELO_SERVER_MAX_WORKER_RSS_MB`), lazy scale-to-zero workers (`ANGELO_SERVER_MIN_WORKERS=0`), idle worker reaping (`ANGELO_SERVER_IDLE_SECONDS`), and automatic idle Codex shutdown (`ANGELO_AGENT_IDLE_SECONDS`).

## Build Variants

| Image | CMake Preset | Rendering & Compute | Base & Notes |
| --- | --- | --- | --- |
| `angelo-server:cpu` | `build_files/cmake/config/angelo_server_cpu.cmake` | CPU Cycles, Embree, OIDN, native C++17 `meshlet-knn` & GPU-sim fallback, bundled Codex (`0 MB` RAM when unused) | `rockylinux:8-minimal` (2-stage trimmed; disables GUI, audio, locales, OSL, Hydra, Jolt, Freestyle, Cineon, Haru, Potrace) |
| `angelo-server:gpu` | `build_files/cmake/config/angelo_server_gpu.cmake` | Offscreen EGL Workbench/EEVEE 24 fps, CUDA Cycles, CUDA `meshlet-knn` & GPU-sim, bundled Codex (`0 MB` RAM when unused) | `nvidia/cuda:12.4.1-base-rockylinux8` (`cudart_static` + host `libcuda.so.1`) |

Pass `--build-arg ANGELO_INCLUDE_AGENT_RUNTIME=0` to strip `agent-runtime/` if you want a strictly compute-only image with no Codex binary on disk.

## Desktop Low-RAM Headless Mode

The full Desktop App also ships `scripts/angelo/angelo_headless_app.py`, which runs Angelo in zero-GUI `--background` mode (~295 MB no-agent, ~350 MB with shared Codex, 0 MB Blender viewport VRAM) with an optional local Three.js live browser preview (`127.0.0.1`):

```sh
# No-agent low-RAM mode (0 MB LLM RAM) + live Three.js browser preview:
python3 scripts/angelo/angelo_headless_app.py --no-agent --preview --serve --file scene.blend

# With-agent low-RAM mode (shared Codex) + live browser preview:
python3 scripts/angelo/angelo_headless_app.py --agent --preview --open-browser \
  --prompt "Create a stylized cyberpunk alley blockout scene with camera framing" \
  --export-format GLB --output out/alley.blend
```

MCP clients can also pass `"mode": "background", "preview": true` to `angelo_open_file` to get a live `127.0.0.1` Three.js preview URL from a zero-GUI `--background` worker.

## Build & Publish Images (No GitHub Actions Required)

Build and push directly from any Linux build host (such as a GCP VM) with Docker or Podman:

```sh
# Push to GCP Artifact Registry (for Cloud Run GPU / GKE):
scripts/angelo/publish_server_images.sh \
  --variant both \
  --registry us-central1-docker.pkg.dev/YOUR_PROJECT/angelo/angelo-server \
  --tag 3.0.0 \
  --push

# Or push public open-source images to GHCR / Docker Hub:
scripts/angelo/publish_server_images.sh \
  --variant both \
  --registry ghcr.io/YOUR_ORG/angelo-server \
  --tag 3.0.0 \
  --push
```

Pass `--skip-cmake --cpu-install-dir <path> --gpu-install-dir <path>` to package already-compiled headless installs.

## One-Command Deploy

### 1. Self-Hosted Docker Compose (Zero-Build Pull)

```sh
# CPU server
ANGELO_SERVER_IMAGE=ghcr.io/YOUR_ORG/angelo-server \
ANGELO_SERVER_AUTH_TOKEN=replace-with-strong-token \
docker compose -f build_files/docker/angelo-server/docker-compose.yml up -d

# NVIDIA GPU server
ANGELO_SERVER_IMAGE=ghcr.io/YOUR_ORG/angelo-server \
ANGELO_SERVER_AUTH_TOKEN=replace-with-strong-token \
docker compose -f build_files/docker/angelo-server/docker-compose.yml --profile gpu up -d angelo-server-gpu
```

On rootless Podman hosts using `nvidia-container-runtime`:

```sh
podman --runtime /usr/bin/nvidia-container-runtime run -d -p 8420:8420 \
  -e ANGELO_SERVER_AUTH_TOKEN=replace-with-strong-token \
  ghcr.io/YOUR_ORG/angelo-server:gpu
```

### 2. GCP Cloud Run (L4 GPU or CPU)

Store your Bearer token in Secret Manager (`angelo-server-auth-token`), set `YOUR_PROJECT` in the manifest, and deploy in one command:

```sh
# 1x NVIDIA L4 GPU (4 vCPU, 16 GiB RAM, scale-to-zero)
gcloud run services replace build_files/docker/angelo-server/deploy/cloudrun-gpu.yaml --region us-central1

# CPU-only (4 vCPU, 8 GiB RAM, scale-to-zero)
gcloud run services replace build_files/docker/angelo-server/deploy/cloudrun-cpu.yaml --region us-central1
```

### 3. RunPod GPU Template

Import `build_files/docker/angelo-server/deploy/runpod-template.json` in RunPod, replace `YOUR_ORG`, set a strong random `ANGELO_SERVER_AUTH_TOKEN` (>= 16 chars) plus `OPENAI_API_KEY` or `GEMINI_API_KEY`, and launch a GPU pod on port `8420`.

## HTTP Endpoints

- `GET /health` — unauthenticated pool liveness, mode, active session count, and RSS telemetry
- `GET /capabilities` — active mode, routes, worker pool stats, and Codex runtime status (Bearer auth)
- `GET /v1/openapi.json` — OpenAPI 3.1 schema document (Bearer auth)
- `GET /v1/catalog?q=...` — searchable 189+ action catalog with schemas (Bearer auth)
- `POST /v1/scene-program` — execute stateless `angelo_scene_program` operations
- `POST /v1/blockout-render` — render synchronized Clay/Color-ID/Depth/Normal/Edge video guides
- `POST /v1/cloth-sim` — run native Metal/CUDA/CPU `meshlet-knn` + DAT cloth simulation
- `POST /v1/batch-rig-export` — batch armature binding, retargeting, or glTF/USD/Alembic export
- `POST /v1/mesh-to-hair` — convert sculpted or chroma-keyed hair meshes to Hair Curves or Hair Cards
- `POST /v1/geonodes-recook` — live Geometry Nodes parameter recook + GLB export
- `POST /v1/jobs`, `GET /v1/jobs/{id}`, `GET /v1/jobs/{id}/events` — async job queue & SSE progress
- `POST /v1/sessions`, `GET /v1/sessions`, `GET /v1/sessions/{id}`, `DELETE /v1/sessions/{id}` — stateful headless sessions (agentic or no-agent)
- `POST /v1/sessions/{id}/chat` — run a Codex agentic turn on the persistent session scene (auto-refreshes preview)
- `POST /v1/sessions/{id}/tool` — run a direct typed Angelo tool on the persistent session (0 MB Codex RAM)
- `POST /v1/sessions/{id}/export`, `POST /v1/sessions/{id}/save`, `POST /v1/sessions/{id}/preview/refresh`, `GET /v1/sessions/{id}/events`
- `GET /v1/preview/{token}/` — token-scoped live Three.js browser preview for a stateful session (strict CSP, zero cross-session access)

Stateless jobs execute inside isolated temporary job workspaces with strict factory-scene reset before and after completion so no datablocks leak across requests. Stateful sessions isolate each session into its own workspace and dedicated Blender worker with bounded undo/cache RAM and automatic idle reaping.
