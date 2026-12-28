.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

###################################################
Angelo Headless Server (``angelo-server``) Guide
###################################################

``scripts/angelo/angelo_server.py`` (packaged with the portable ``angelo-server`` launcher and
container images under ``build_files/docker/angelo-server/``) runs Angelo without a desktop GUI
across macOS (Apple Silicon Metal), Windows (x64 CUDA/OptiX/CPU), and Linux (CPU & NVIDIA GPU).

A single server process supports four workflows:

1. **1-click Angelo Desktop offload** (``server_offload_ui.py``, ``server_offload_panel.py``) with
   2 MiB CAS chunk delta sync (``cas_chunk_sync.py``).
2. **Remote MCP for coding agents** via the pure-stdlib stdio bridge
   ``scripts/angelo/angelo_server_mcp.py`` (12 ``angelo_server_*`` tools).
3. **Stateful agentic & direct-tool sessions** (``server_agent.py``, ``server_session.py``) with
   bundled shared Codex (~53 MB shared RAM, 0 MB when idle), live Three.js browser preview
   (``/v1/preview/{token}/``), CPU-only authoring with an isolated GPU render pool
   (``server_gpu_pool.py``), and idle checkpoint parking.
4. **Stateless HTTP/SSE compute & zero-Blender video conform** (``server_pool.py``,
   ``server_async_api.py``, ``server_v320_routes.py``).

See also :doc:`headless_guard` for ``-b`` / ``--memory-limit`` memory watchdogs and
``build_files/docker/angelo-server/README.md`` for Docker, Compose, GCP Cloud Run, Alibaba Cloud
Function Compute 3.0 / ROS 1-Click, and RunPod manifests.

For one-off headless Python scripts directly against the desktop Angelo binary (without running ``angelo-server``),
always enable Angelo and Cycles explicitly when passing ``--factory-startup``::

  angelo -b --factory-startup --addons angelo_agent,cycles --python script.py

Launching the Server
====================

Bare-metal loopback (default ``127.0.0.1:8420``, workspace ``./angelo-jobs``)::

  # macOS / Linux packaged archive
  ./angelo-server --port 8420 --mode both

  # Windows packaged archive
  .\angelo-server.bat --port 8420 --mode both

  # Direct from source checkout
  python3 scripts/angelo/angelo_server.py --binary /path/to/blender --port 8420 --mode both

Non-loopback (LAN or cloud)::

  export ANGELO_SERVER_HOST=0.0.0.0
  export ANGELO_SERVER_AUTH_TOKEN="$(openssl rand -hex 24)"
  ./angelo-server \
    --port 8420 \
    --mode both \
    --cpu-author --gpu-slots 2 --max-gpu-sessions 3 \
    --park-on-idle --session-idle-seconds 900 \
    --hard-worker-rss-mb 6144 --max-total-rss-mb 12288 \
    --shader-cache-dir /var/cache/angelo-shaders

Security & Reverse-Proxy Rules
------------------------------

* **Non-loopback auth enforcement**: binding any host other than ``127.0.0.1``, ``localhost``, or
  ``::1`` fails startup unless ``--auth-token`` / ``ANGELO_SERVER_AUTH_TOKEN`` is at least 16
  characters and non-placeholder (or ``--allow-unauthenticated`` is passed explicitly).
* **HTTPS termination**: ``angelo_server.py`` serves plain HTTP on port ``8420``. Put Caddy, Nginx,
  Cloud Run TLS, or a cloud load balancer in front of non-loopback servers. Angelo Desktop refuses
  non-loopback ``http://`` URLs unless *Allow Insecure HTTP (LAN only)* is explicitly checked in
  ``angelo.server_offload_config``.
* **Host & Origin checks**: forward the public ``Host`` header through reverse proxies so
  same-origin ``Origin`` CSRF checks and ``/v1/preview/{token}/`` POST callbacks succeed cleanly.
* **Worker isolation**: every Blender worker runs with
  ``--factory-startup --disable-autoexec --offline-mode`` (non-root ``uid 10001`` in Docker).
* **Path confinement**: server-side read paths (``input_blend`` or ``/v1/conform`` media paths) are
  confined to ``--workspace`` plus repeatable ``--allow-input-root <dir>`` directories; symlinks
  and paths outside allowed roots return HTTP ``403 FORBIDDEN``.

CLI Flags & Environment Variables
=================================

==========================================  ====================================  ========================  =======================================================================
Environment Variable                        CLI Flag                              Default                   Purpose
==========================================  ====================================  ========================  =======================================================================
``ANGELO_SERVER_HOST``                      ``--host``                            ``127.0.0.1`` (``0.0.0.0`` Docker)  Bind interface.
``ANGELO_SERVER_PORT``                      ``--port``                            ``8420``                  HTTP listen port.
``ANGELO_SERVER_AUTH_TOKEN``                ``--auth-token``                      *(empty)*                 Bearer token (>= 16 chars required on non-loopback hosts).
``ANGELO_SERVER_MODE``                      ``--mode``                            ``both``                  ``stateless``, ``agent``, or ``both``.
``ANGELO_SERVER_WORKERS``                   ``--workers``                         ``2``                     Max warm stateless Blender workers.
``ANGELO_SERVER_MIN_WORKERS``               ``--min-workers``                     ``1`` (``0`` in ``agent``) Minimum always-warm stateless workers (``0`` = lazy scale-to-zero).
``ANGELO_SERVER_IDLE_SECONDS``              ``--worker-idle-seconds``             ``0`` (``300`` Docker)    Seconds before reaping idle stateless workers above ``min-workers``.
``ANGELO_SERVER_MAX_WORKER_RSS_MB``         ``--max-worker-rss-mb``               ``1536``                  Soft RSS recycle threshold (MiB) evaluated between jobs.
``ANGELO_SERVER_HARD_WORKER_RSS_MB``        ``--hard-worker-rss-mb``              ``0``                     Hard mid-job RSS cap (MiB); passes ``--memory-limit`` and returns HTTP ``507``.
``ANGELO_SERVER_MAX_TOTAL_RSS_MB``          ``--max-total-rss-mb``                ``0``                     Combined live worker RSS cap (MiB); queues extra jobs cleanly.
``ANGELO_SERVER_WORKSPACE``                 ``--workspace``                       *(temp / jobs dir)*       Local workspace root holding active jobs, ``_uploads``, ``_cas_chunks``, ``_frame_store``, ``_conform``.
``ANGELO_SERVER_PERSIST_DIR``               ``--persist-dir``                     *(same as workspace)*     Optional persistent volume root (GCS FUSE / Alibaba NAS) for ``_parked`` checkpoints & ``_shader_cache`` while keeping active scratch local.
``ANGELO_SERVER_PREVIEW_FRAME_ANCESTORS``   ``--preview-frame-ancestors``         *(empty = ``'none'``)*    Optional explicit ``https://`` origins permitted to embed ``/v1/preview/{token}/`` in an iframe (e.g. ``https://console.angelo.studio``).
``ANGELO_SERVER_MAX_SESSIONS``              ``--max-sessions``                    ``8``                     Max concurrent active stateful sessions.
``ANGELO_SERVER_SESSION_IDLE_SECONDS``      ``--session-idle-seconds``            ``900``                   Idle timeout before closing or parking a stateful session.
``ANGELO_SERVER_CPU_AUTHOR``                ``--cpu-author``                      ``0``                     Keep authoring sessions CPU-only (0 MB VRAM) and isolate GPU renders.
``ANGELO_SERVER_GPU_SLOTS``                 ``--gpu-slots``                       ``2``                     Max concurrent GPU renders/bakes in ``GpuRenderPool``.
``ANGELO_SERVER_MAX_GPU_SESSIONS``          ``--max-gpu-sessions``                ``3``                     Max warm LRU disposable GPU workers kept resident.
``ANGELO_SERVER_PARK_ON_IDLE``              ``--park-on-idle``                    ``0``                     Checkpoint idle sessions to disk (``_parked``) and exit Blender.
``ANGELO_SERVER_PARK_ON_SHUTDOWN``          ``--park-on-shutdown``                ``0``                     Auto-park active sessions on ``SIGTERM`` and preserve ``_parked`` across container restarts.
``ANGELO_SERVER_REHYDRATE_PARKED``          ``--no-rehydrate-parked``             ``1`` (enabled)           Rehydrate valid ``_parked/<sid>/`` checkpoints from persistent storage on boot (0 MB RAM until woken).
``ANGELO_SERVER_PARKED_TTL_SECONDS``        ``--parked-ttl-seconds``              ``86400``                 Expiry TTL (s) for parked checkpoints (``0`` = never).
``ANGELO_SERVER_MAX_PARKED_MB``             ``--max-parked-mb``                   ``4096``                  Max disk quota (MiB) for parked checkpoints (LRU eviction).
``ANGELO_CACHE_DIR``                        ``--shader-cache-dir``                ``<ws>/_shader_cache``    Shared OptiX, CUDA, OpenGL, Mesa, and Metal shader/kernel cache dir.
``ANGELO_AGENT_PROVIDER``                   ``--agent-provider``                  ``auto``                  ``auto``, ``openai``, ``gemini``, ``custom``, or ``local``.
``ANGELO_AGENT_MODEL``                      ``--agent-model``                     *(provider default)*      Override model name for bundled Codex agent sessions.
``ANGELO_AGENT_BASE_URL``                   ``--agent-base-url``                  *(provider default)*      OpenAI Responses-compatible, Angelo Gateway, or Gemini endpoint override.
``ANGELO_AGENT_ALLOW_REQUEST_TOKEN``        ``--allow-request-agent-token``       ``0``                     Zero-static-key hosted mode: accept ephemeral per-turn ``X-Angelo-Agent-Token`` forwarded via slot-isolated loopback proxy to ``ANGELO_AGENT_BASE_URL`` (HTTPS required).
``ANGELO_AGENT_API_KEY``                    *(env only)*                          *(empty)*                 Static API key for ``custom`` provider (falls back to ``OPENAI_API_KEY``).
``ANGELO_AGENT_IDLE_SECONDS``               ``--agent-idle-seconds``              ``300``                   Shut down shared ``codex app-server`` when idle (returns LLM RAM to 0 MB).
==========================================  ====================================  ========================  =======================================================================

HTTP & SSE API Overview
=======================

Inspect the live machine-readable OpenAPI 3.1 schema at ``GET /v1/openapi.json`` and searchable
action definitions at ``GET /v1/catalog?q=<query>&limit=8``.

Health & Discovery
------------------
* ``GET /healthz`` / ``HEAD /healthz`` — unauthenticated supervisor liveness (``200`` alive, ``503`` stopping).
* ``GET /health``, ``GET /readyz`` (and ``HEAD``) — unauthenticated pool readiness (``200`` ready, ``503``
  degraded) with worker counts, GPU pool stats, CAS/Frame Store stats, parked sessions, and RSS.
* ``GET /pre-stop`` / ``POST /pre-stop`` — cloud lifecycle PreStop hook (loopback or Bearer-authorized)
  that marks ``/healthz`` unhealthy and checkpoints active sessions concurrently within a 6s budget.
* ``GET /capabilities`` — authenticated full route list, pool health, CAS/Frame Store, and session status.

Scene Uploads & CAS Delta Sync
------------------------------
* ``POST /v1/uploads`` — binary stream upload up to 256 MiB (``Content-Type: application/octet-stream``,
  ``X-Angelo-Ext: .blend|.glb|.gltf|.obj|.usd|.usda|.usdc``); returns ``upload_id``.
* ``POST /v1/cas/missing`` — send ``{"hashes": [...]}``; returns missing 64-hex SHA-256 chunks.
* ``PUT /v1/cas/chunks/{sha256}`` — upload one <= 2 MiB verified chunk (optional header
  ``X-Angelo-Chunk-Encoding: zlib``). Naturally stays below 32 MiB serverless HTTP/1.1 body limits.
* ``POST /v1/cas/assemble`` — reassemble chunk manifest into a staged ``upload_id``.

Stateless Compute, Async Jobs & Video Conform
---------------------------------------------
* Synchronous routes: ``POST /v1/scene-program``, ``/v1/blockout-render``, ``/v1/bake-maps``,
  ``/v1/fluid-sim``, ``/v1/cloth-sim``, ``/v1/batch-rig-export``, ``/v1/mesh-to-hair``,
  ``/v1/geonodes-recook`` (set ``"response_format": "glb"`` or ``Accept: model/gltf-binary`` for
  raw binary GLB).
* Async queue: ``POST /v1/jobs`` (``202``), ``GET /v1/jobs/{job_id}[?wait_seconds=25]`` (supports
  long-polling for FC 3.0 / serverless), ``GET /v1/jobs/{job_id}/events`` (SSE),
  ``POST /v1/jobs/{job_id}/cancel``, ``GET /v1/jobs/{job_id}/files/{name}``.
* Frame Store & NLE Conform: ``GET /v1/frame-store/stats``, ``POST /v1/frame-store/clear``,
  ``POST /v1/conform``, ``GET /v1/conform/{project}/files/{name}``.

Stateful Sessions & Live Browser Preview
----------------------------------------
* ``POST /v1/sessions``, ``GET /v1/sessions``, ``GET /v1/sessions/{id}``,
  ``DELETE /v1/sessions/{id}[?keep_workspace=1]``.
* ``POST /v1/sessions/{id}/chat`` (Codex agent turn; accepts ``X-Angelo-Agent-Token`` when
  ``--allow-request-agent-token`` is enabled) and ``POST /v1/sessions/{id}/tool`` (direct
  typed tool, 0 MB inner LLM RAM).
* ``POST /v1/sessions/{id}/export``, ``/save``, ``/preview/refresh``, ``/park``, ``/wake``.
  With ``--park-on-shutdown`` and persistent storage mounted at ``--workspace`` (GCS FUSE /
  Alibaba Cloud NAS), parked checkpoints automatically rehydrate on container restart with the
  same ``session_id`` and ``preview_token`` at 0 MB Blender RAM until woken.
* ``GET /v1/sessions/{id}/events`` (SSE with ``Last-Event-ID``) and
  ``GET /v1/sessions/{id}/files/{name}``.
* ``GET /v1/preview/{token}/`` — unauthenticated token-scoped live Three.js viewer with strict CSP.

Connecting Clients
==================

Angelo Desktop 1-Click Offload
------------------------------
Configured in **Edit > Preferences > AI Providers > Compute server & GPU pool** or
**3D Viewport Sidebar (N) > Angelo > Compute Server & GPU Pool > Configure...**
(``server_offload_prefs.py``, ``server_offload_ui.py``, ``server_offload_panel.py``). Non-secret
settings persist in ``<state_dir>/compute_server.json`` and the Bearer token is stored exclusively
in the OS keychain (``angelo_compute_server_token``).

Remote MCP Bridge (``angelo_server_mcp.py``)
--------------------------------------------
Run ``scripts/angelo/angelo_server_mcp.py`` as a stdio MCP server with environment variables
``ANGELO_SERVER_URL`` and ``ANGELO_SERVER_AUTH_TOKEN`` (avoid passing ``--token`` on argv)::

  claude mcp add --scope user angelo-server \
    -e ANGELO_SERVER_URL=https://angelo-gpu.example.com \
    -e ANGELO_SERVER_AUTH_TOKEN="$ANGELO_SERVER_AUTH_TOKEN" \
    -- python3 scripts/angelo/angelo_server_mcp.py

Exposes 17 tools: ``angelo_server_health``, ``angelo_server_catalog``, ``angelo_server_upload``,
``angelo_server_download``, ``angelo_server_run``, ``angelo_server_submit_job``,
``angelo_server_job_status``, ``angelo_server_job_cancel``, ``angelo_server_recook``,
``angelo_server_session_create``, ``angelo_server_session_manage``, ``angelo_server_session_chat``,
``angelo_server_session_tool``, ``angelo_server_session_export``, ``angelo_server_session_close``,
``angelo_server_conform``, and ``angelo_server_frame_store``.
