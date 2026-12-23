<!-- SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd. -->
<!-- SPDX-License-Identifier: GPL-2.0-or-later -->

# Angelo Headless Server (`angelo-server`)

Self-hostable open-source headless Angelo server supporting **stateless compute**, **1-click Angelo Desktop offload**, **shared GPU render pools with idle session parking**, **stateful agentic creation** (bundled Codex + live Three.js browser preview), and a **12-tool remote MCP bridge** from a single slim headless build:

- **Stateless compute pool (`--mode stateless | both`)**: warm isolated workers (`--factory-startup --disable-autoexec --offline-mode`) with strict per-job factory reset for `scene_program`, `blockout_render`, `bake_maps`, `fluid_sim`, `cloth_sim`, `batch_rig_export`, `mesh_to_hair`, and `geonodes_recook`, plus zero-Blender NLE video conform (`POST /v1/conform`) and Frame Store caching (`/v1/frame-store/*`).
- **1-click Desktop Offload & CAS Delta Sync**: connect Angelo Desktop (`Edit > Preferences > AI Providers > Compute server & GPU pool` or `Sidebar (N) > Angelo > Compute Server & GPU Pool`) to stream only changed 2 MiB Blender DNA blocks (`/v1/cas/*`, 92–99% warm chunk reuse) for Bake Maps, Fluid Smoke/Fire, Fluid Liquid, Cloth Simulation, and Batch Export.
- **Stateful agentic & preview sessions (`--mode agent | both`)**: prompt-driven 3D creation via Angelo's bundled shared `codex app-server` (~53 MB shared RAM, 0 MB when idle) plus direct no-agent tool calls (`/tool`), live Three.js browser preview (`/v1/preview/<token>/`), CPU-only authoring with an isolated disposable GPU pool (`--cpu-author --gpu-slots 2`), and idle session parking to disk (`--park-on-idle`, 0 MB RAM while parked).
- **Hard & soft memory controls**: bounded Blender undo/cache limits (`undo_steps=2` / `64 MB` stateless, `undo_steps=8` / `256 MB` stateful), soft RSS recycling (`ANGELO_SERVER_MAX_WORKER_RSS_MB`), hard mid-job RSS kill with HTTP `507 MEMORY_LIMIT_EXCEEDED` (`ANGELO_SERVER_HARD_WORKER_RSS_MB`), combined pool RAM admission queueing (`ANGELO_SERVER_MAX_TOTAL_RSS_MB`), lazy scale-to-zero workers (`ANGELO_SERVER_MIN_WORKERS=0`), idle worker reaping (`ANGELO_SERVER_IDLE_SECONDS`), and automatic idle Codex shutdown (`ANGELO_AGENT_IDLE_SECONDS`).

See `doc/angelo/headless_server.rst` for the full operator guide and `doc/angelo/headless_guard.rst` for `-b` memory guardrails.

## Build Variants

| Image | CMake Preset | Rendering & Compute | Base & Notes |
| --- | --- | --- | --- |
| `angelo-server:cpu` | `build_files/cmake/config/angelo_server_cpu.cmake` | CPU Cycles, Embree, OIDN, OpenVDB, OpenUSD, Alembic, FFmpeg, native C++17 `meshlet-knn` & GPU-sim fallback, `angelo-lite`, bundled Codex (`0 MB` RAM when unused) | `rockylinux:8-minimal` (2-stage trimmed; disables GUI, audio, locales, OSL, Hydra, Jolt, Freestyle, Cineon, Haru, Potrace) |
| `angelo-server:gpu` | `build_files/cmake/config/angelo_server_gpu.cmake` | Offscreen NVIDIA EGL Workbench/EEVEE 24 fps, CUDA Cycles (`sm_75–sm_120`), CUDA `meshlet-knn` & GPU-sim, `angelo-lite`, bundled Codex (`0 MB` RAM when unused) | `nvidia/cuda:12.4.1-base-rockylinux8` (`cudart_static` + host `libcuda.so.1` + NVIDIA EGL vendor ICD) |

Pass `--build-arg ANGELO_INCLUDE_AGENT_RUNTIME=0` to strip `agent-runtime/` if you want a strictly compute-only image with no Codex binary on disk.

## Quick Start (Bare-Metal or Container)

```sh
# 1. Bare-metal on loopback (127.0.0.1:8420, no token required on loopback)
./angelo-server --port 8420 --mode both

# 2. LAN / remote host (non-loopback requires a strong >=16-char token; terminate HTTPS via Caddy/Nginx/Cloud LB)
export ANGELO_SERVER_HOST=0.0.0.0
export ANGELO_SERVER_AUTH_TOKEN="$(openssl rand -hex 24)"
./angelo-server --port 8420 --mode both --cpu-author --gpu-slots 2 --park-on-idle \
  --hard-worker-rss-mb 6144 --max-total-rss-mb 12288 --shader-cache-dir /var/cache/angelo-shaders

# 3. Verify readiness & smoke-test a stateless scene program
curl -sS http://127.0.0.1:8420/readyz
curl -sS -X POST http://127.0.0.1:8420/v1/scene-program \
  -H "Authorization: Bearer $ANGELO_SERVER_AUTH_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"program":{"mode":"APPLY","operations":[{"kind":"create_primitive","target":null,"parameters":{"primitive":"CUBE","alias":"box","name":"Box"}}]}}'
```

## LLM Provider Configuration (Stateful Agentic Sessions)

When running `--mode agent` or `--mode both`, configure the bundled Codex runtime via environment variables:

| `ANGELO_AGENT_PROVIDER` | Required Env Vars | Notes |
| --- | --- | --- |
| `auto` *(default)* | Detects `OPENAI_API_KEY` -> `GEMINI_API_KEY` -> `ANGELO_AGENT_BASE_URL` -> `local` | Zero-config when exporting `OPENAI_API_KEY` or `GEMINI_API_KEY`. |
| `openai` | `OPENAI_API_KEY` (optional: `ANGELO_AGENT_MODEL`) | OpenAI API through bundled Codex. |
| `gemini` | `GEMINI_API_KEY` or `GOOGLE_API_KEY` (optional: `ANGELO_AGENT_MODEL`, default `gemini-4-carbon`) | Native Gemini wire API. |
| `custom` | `ANGELO_AGENT_BASE_URL` + `ANGELO_AGENT_API_KEY` (optional: `ANGELO_AGENT_MODEL`) | OpenAI Responses-compatible gateways (Alibaba Cloud Model Studio Qwen, vLLM, Ollama, Angelo gateway). |
| `local` | Local ChatGPT login under `~/.codex` / `CODEX_HOME` | Personal workstation mode. |

For **zero-static-key hosted mode** (no org LLM keys in container env), set `ANGELO_AGENT_BASE_URL` (HTTPS) and `--allow-request-agent-token` / `ANGELO_AGENT_ALLOW_REQUEST_TOKEN=1` alongside `ANGELO_AGENT_PROVIDER=auto` (or `custom`/`gemini`). Callers pass an ephemeral per-turn `X-Angelo-Agent-Token` header on `POST /v1/sessions/{id}/chat`, isolated per session slot in RAM with timeout slot quarantine.

## Connect Desktop Offload & Remote MCP Clients

### 1. Angelo Desktop (1-Click Offload)
1. Open **Edit > Preferences > AI Providers > Compute server & GPU pool** (or **3D Viewport Sidebar (N) > Angelo > Compute Server & GPU Pool**) and click **Configure...**.
2. Enter your server URL (`https://...` is required for non-loopback hosts unless *Allow Insecure HTTP (LAN only)* is checked) and paste `ANGELO_SERVER_AUTH_TOKEN` (stored in the OS Keychain, never plaintext JSON).
3. Offload **Bake Maps**, **Fluid Smoke/Fire**, **Fluid Liquid**, **Cloth Simulation**, or **Batch Export** from the Sidebar panel or tool cards.

### 2. Remote MCP Bridge (`scripts/angelo/angelo_server_mcp.py`, 17 tools)
Pass `ANGELO_SERVER_URL` and `ANGELO_SERVER_AUTH_TOKEN` (and optional `ANGELO_AGENT_TOKEN` for zero-static-key hosted `/chat`) via environment variables (avoid `--token` on argv). Non-loopback URLs require `https://` unless `ANGELO_SERVER_ALLOW_INSECURE_HTTP=1` is set:

```sh
# Claude Code
claude mcp add --scope user angelo-server \
  -e ANGELO_SERVER_URL=https://angelo-gpu.example.com \
  -e ANGELO_SERVER_AUTH_TOKEN="$ANGELO_SERVER_AUTH_TOKEN" \
  -- python3 /path/to/angelo_server_mcp.py
```

Exposes 17 remote tools: `angelo_server_health`, `angelo_server_catalog`, `angelo_server_upload` (2 MiB CAS chunks), `angelo_server_download`, `angelo_server_run`, `angelo_server_submit_job`, `angelo_server_job_status` (supports `wait_seconds` long-polling), `angelo_server_job_cancel`, `angelo_server_recook`, `angelo_server_session_create`, `angelo_server_session_manage` (`list|status|park|wake|save|preview_refresh`), `angelo_server_session_chat`, `angelo_server_session_tool`, `angelo_server_session_export`, `angelo_server_session_close`, `angelo_server_conform`, and `angelo_server_frame_store`. Includes automatic cold-start retry/backoff on `502`/`503`/`504`, native MCP `image` content blocks for rendered previews, and JSON-RPC `ping`.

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
# Build once and push to GHCR, GCP Artifact Registry, and Alibaba Cloud ACR in a single run:
scripts/angelo/publish_server_images.sh \
  --variant both \
  --tag 3.3.1 \
  --registry ghcr.io/YOUR_ORG/angelo-server \
  --registry asia-southeast1-docker.pkg.dev/YOUR_PROJECT/angelo/angelo-server \
  --registry registry.ap-southeast-1.aliyuncs.com/YOUR_NAMESPACE/angelo-server \
  --digest-out build/angelo-server-digests.json \
  --push
```

Pass `--skip-cmake --cpu-install-dir <path> --gpu-install-dir <path>` to package already-compiled headless installs. `--digest-out` emits a JSON manifest of pushed image tags and immutable `RepoDigests`.

## One-Command Deploy

### 1. Self-Hosted Docker Compose (Zero-Build Pull)

```sh
# CPU server (binds 127.0.0.1:8420 by default; set ANGELO_BIND_HOST=0.0.0.0 behind TLS proxy)
ANGELO_SERVER_IMAGE=ghcr.io/YOUR_ORG/angelo-server \
ANGELO_SERVER_AUTH_TOKEN="$(openssl rand -hex 24)" \
docker compose -f build_files/docker/angelo-server/docker-compose.yml up -d angelo-server-cpu

# NVIDIA GPU server (separate profile & volumes — no port collision with CPU service)
ANGELO_SERVER_IMAGE=ghcr.io/YOUR_ORG/angelo-server \
ANGELO_SERVER_AUTH_TOKEN="$(openssl rand -hex 24)" \
docker compose -f build_files/docker/angelo-server/docker-compose.yml --profile gpu up -d angelo-server-gpu
```

On rootless Podman hosts using `nvidia-container-runtime`:

```sh
podman --runtime /usr/bin/nvidia-container-runtime run -d -p 8420:8420 \
  -e ANGELO_SERVER_AUTH_TOKEN="$(openssl rand -hex 24)" \
  ghcr.io/YOUR_ORG/angelo-server:gpu
```

### 2. GCP Cloud Run (L4 GPU or CPU)

Store your Bearer token in Secret Manager (`angelo-server-auth-token`), set `YOUR_PROJECT` in the manifest, and deploy in one command:

```sh
# 1x NVIDIA L4 GPU (4 vCPU, 16 GiB RAM, scale-to-zero, maxScale=1)
gcloud run services replace build_files/docker/angelo-server/deploy/cloudrun-gpu.yaml --region us-central1
gcloud run services add-iam-policy-binding angelo-server-gpu \
  --region us-central1 --member="allUsers" --role="roles/run.invoker"

# CPU-only (4 vCPU, 8 GiB RAM, scale-to-zero, maxScale=1)
gcloud run services replace build_files/docker/angelo-server/deploy/cloudrun-cpu.yaml --region us-central1
gcloud run services add-iam-policy-binding angelo-server-cpu \
  --region us-central1 --member="allUsers" --role="roles/run.invoker"
```

Both manifests default to `maxScale: "1"`, `containerConcurrency: 40`, `ANGELO_SERVER_MODE: "both"`, hard RSS caps, scale-to-zero checkpoint parking (`ANGELO_SERVER_PARK_ON_IDLE=1` + `ANGELO_SERVER_PARK_ON_SHUTDOWN=1`), and a dedicated `ANGELO_SERVER_PERSIST_DIR=/var/lib/angelo/persist` mount point for GCS FUSE (so durable checkpoints & shader caches survive scale-to-zero without putting hot Blender scratch on object storage). For private org deployments without `allUsers`, keep Cloud Run IAM enabled and send a Google ID token in `X-Serverless-Authorization` alongside Angelo's `Authorization: Bearer` header. Grant the runtime service account `roles/secretmanager.secretAccessor` for `angelo-server-auth-token`.

### 3. Alibaba Cloud Function Compute 3.0 & ROS 1-Click Stack (International SG / HK / Tokyo)

Deploy serverless CPU (4 vCPU / 8 GiB) or GPU (`fc.gpu.tesla.1` 4 vCPU / 16 GiB / T4 16 GB, `fc.gpu.ampere.1` 8 vCPU / 32 GiB / A10 24 GB, or `fc.gpu.ada.1` 8 vCPU / 64 GiB / Ada 48 GB) in Alibaba Cloud International regions (`ap-southeast-1`, `cn-hongkong`, `ap-northeast-1`, zero ICP required) using Serverless Devs or the 1-Click ROS stack:

```sh
# Serverless Devs FC 3.0 (GPU 24 GB Ampere or CPU 8 GiB):
export ANGELO_ACR_NAMESPACE=your-acr-namespace
export ANGELO_SERVER_AUTH_TOKEN="$(openssl rand -hex 24)"
s deploy -t build_files/docker/angelo-server/deploy/alibabacloud-fc3-gpu.yaml
# Or CPU:
s deploy -t build_files/docker/angelo-server/deploy/alibabacloud-fc3-cpu.yaml
```

For browser-based 1-click deployment in Alibaba Cloud Console, launch `build_files/docker/angelo-server/deploy/alibabacloud-ros.yaml` via Alibaba Cloud ROS (wired with `Handler: index.handler`, `PreStop` lifecycle parking on `/pre-stop`, conditional `OPENAI_API_KEY`/`GEMINI_API_KEY`/`ANGELO_AGENT_API_KEY` mapping, and `NoEcho: true` secrets). Attach Alibaba Cloud NAS (with `vpcConfig`) at `/var/lib/angelo/persist` for durable checkpoints and shader caches, and bind a custom HTTPS domain in FC Console to render `/v1/preview/<token>/` inline (default `*.fcapp.run` trigger domains force attachment downloads). Use `GET /v1/jobs/{id}?wait_seconds=25` (or `/events` SSE) so FC 3.0 keeps instances unfrozen during async jobs.

### 4. RunPod GPU Template

Import `build_files/docker/angelo-server/deploy/runpod-template.json` in RunPod, replace `YOUR_ORG`, set a strong random `ANGELO_SERVER_AUTH_TOKEN` (>= 16 chars) plus `OPENAI_API_KEY` or `GEMINI_API_KEY`, and launch a GPU pod on port `8420`.

## HTTP & SSE Endpoints

All routes except `/health`, `/healthz`, `/readyz`, and `/v1/preview/{token}/` require `Authorization: Bearer <token>` when `ANGELO_SERVER_AUTH_TOKEN` is set.

- `GET /health`, `GET /healthz`, `GET /readyz` — unauthenticated liveness/readiness probes, mode, GPU pool, CAS/Frame Store stats, active/parked session counts, and RSS telemetry
- `GET /capabilities` — active mode, routes, worker pool stats, cache stats, and Codex runtime status
- `GET /v1/openapi.json` — OpenAPI 3.1 schema document
- `GET /v1/catalog?q=...&limit=8` — searchable 200+ action catalog with typed schemas and examples
- `POST /v1/scene-program` — execute stateless `angelo_scene_program` operations
- `POST /v1/blockout-render` — render synchronized Clay/Color-ID/Depth/Normal/Edge video guides (with Frame Store caching)
- `POST /v1/bake-maps` — headless Cycles texture-set baking (GLTF/Unreal/Unity packing, cages, selected-to-active)
- `POST /v1/fluid-sim` — headless GPU/C++ Smoke/Fire (with OpenVDB export) or Liquid simulation
- `POST /v1/cloth-sim` — run native Metal/CUDA/CPU `meshlet-knn` + DAT cloth simulation
- `POST /v1/batch-rig-export` — batch armature binding, retargeting, or glTF/USD/Alembic/VRM export
- `POST /v1/mesh-to-hair` — convert sculpted or chroma-keyed hair meshes to Hair Curves or Hair Cards
- `POST /v1/geonodes-recook` — live Geometry Nodes parameter recook + GLB export (JSON or raw binary GLB)
- `POST /v1/uploads` — stream a binary `.blend`/`.glb`/`.gltf`/`.obj`/`.usd` file (up to 256 MiB, `X-Angelo-Ext` header) and receive an `upload_id`
- `POST /v1/cas/missing`, `PUT /v1/cas/chunks/{sha256}`, `POST /v1/cas/assemble` — 2 MiB DNA-block CAS delta upload assembling an `upload_id`
- `POST /v1/jobs`, `GET /v1/jobs/{id}`, `GET /v1/jobs/{id}/events`, `POST /v1/jobs/{id}/cancel`, `GET /v1/jobs/{id}/files/{name}` — async job queue, SSE progress, cancellation, and artifact download
- `GET /v1/frame-store/stats`, `POST /v1/frame-store/clear` — content-addressed Frame Store cache stats and purge
- `POST /v1/conform`, `GET /v1/conform/{project}/files/{name}` — zero-Blender incremental NLE video conform & ITU-R BS.1770-4 loudness mastering
- `POST /v1/sessions`, `GET /v1/sessions`, `GET /v1/sessions/{id}`, `DELETE /v1/sessions/{id}[?keep_workspace=1]` — stateful headless sessions (agentic or no-agent)
- `POST /v1/sessions/{id}/chat`, `POST /v1/sessions/{id}/tool` — Codex agentic turn or direct typed tool (0 MB LLM RAM)
- `POST /v1/sessions/{id}/park`, `POST /v1/sessions/{id}/wake` — checkpoint idle sessions to disk (0 MB Blender RAM) and wake from SHA-256-verified `.blend`
- `POST /v1/sessions/{id}/export`, `POST /v1/sessions/{id}/save`, `POST /v1/sessions/{id}/preview/refresh`, `GET /v1/sessions/{id}/events`, `GET /v1/sessions/{id}/files/{name}`
- `GET /v1/preview/{token}/` — token-scoped live Three.js browser preview for a stateful session (strict CSP, zero cross-session access)

Stateless jobs execute inside isolated temporary job workspaces with strict factory-scene reset before and after completion so no datablocks leak across requests. Stateful sessions isolate each session into its own workspace and dedicated Blender worker with bounded undo/cache RAM and automatic idle reaping or disk parking.
