#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Zero-GUI Headless Angelo Server MCP Bridge (JSON-RPC 2.0 stdio).

Connects coding agents (Claude Code, Codex, Cursor, VS Code) directly to a local or cloud
`angelo-server` HTTP instance. Prefer setting ANGELO_SERVER_AUTH_TOKEN (and optional
ANGELO_AGENT_TOKEN for zero-static-key hosted chat) in the environment rather than argv.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

MCP_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
MCP_PROTOCOL_VERSION = MCP_PROTOCOL_VERSIONS[0]
SERVER_INFO_VERSION = "4.1.0"
_SERVER_MCP_MODES = frozenset({"legacy", "unified"})
_DEFAULT_BRIDGE = None


def _get_unified_bridge():
    global _DEFAULT_BRIDGE
    if _DEFAULT_BRIDGE is None:
        script_dir = str(Path(__file__).resolve().parent)
        if script_dir not in sys.path:
            sys.path.insert(0, script_dir)
        from angelo_server_mcp_unified import UnifiedServerBridge
        _DEFAULT_BRIDGE = UnifiedServerBridge(handle_tool_call)
    return _DEFAULT_BRIDGE
CAS_CHUNK_BYTES = 2 * 1024 * 1024
MAX_UPLOAD_BYTES = 256 * 1024 * 1024
MAX_DOWNLOAD_BYTES = 256 * 1024 * 1024
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_ALLOWED_UPLOAD_EXTS = frozenset({
    ".blend", ".angelo", ".fbx", ".glb", ".gltf", ".usd", ".usdc", ".usda", ".usdz",
    ".obj", ".abc", ".stl", ".ply", ".step", ".stp", ".iges", ".igs", ".dxf", ".dwg", ".3dm", ".ifc",
    ".las", ".laz", ".e57", ".xyz", ".pts", ".spz", ".vrm", ".vrma",
})
_ALL_EXPORT_FORMATS = [
    "GLB", "GLTF", "FBX", "USD", "USDC", "USDA", "USDZ", "OBJ", "ABC",
    "STL", "PLY", "3MF", "DAE", "DXF", "X3D", "PMX", "VRM", "VRM0", "VRMA", "STEP", "IGES", "3DM", "BLEND", "ANGELO",
]
_RETRY_STATUSES = frozenset({502, 503, 504})
_RETRY_BACKOFFS = (1.0, 2.5, 5.0)


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, f"Redirects disabled ({msg})", headers, fp)


_HTTP_OPENER = urllib.request.build_opener(_NoRedirectHandler())

TOOLS = [
    {
        "name": "angelo_server_health",
        "description": "Inspect angelo-server health, mode, GPU pool, active/parked session counts, memory limits, and authenticated capabilities.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "angelo_server_catalog",
        "description": "Search Angelo's 285+ native studio actions, tools, node types, or built-in studios (scope='ACTION'|'TOOL'|'NODE_TYPE'|'FEATURE', or family_index=true).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Keyword query (e.g. 'vroid hair', 'unreal', 'cage bake normal', 'cloth drape')."},
                "queries": {"type": "array", "items": {"type": "string"}, "maxItems": 8, "description": "Optional batch of 1-8 queries."},
                "scope": {"type": "string", "enum": ["ACTION", "TOOL", "NODE_TYPE", "FEATURE"], "default": "ACTION"},
                "family_index": {"type": "boolean", "default": False},
                "category": {"type": "string"},
                "compact": {"type": "boolean"},
                "include_schema": {"type": "boolean", "default": False},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 6},
            },
        },
    },
    {
        "name": "angelo_server_upload",
        "description": "Upload a local .blend, .angelo, .fbx, .glb, .gltf, .usd/.usdc/.usda/.usdz, .obj, .abc, .stl, .ply, .step, .iges, .dxf, .dwg, .3dm, .ifc, .las/.laz/.e57/.xyz/.pts, or .spz file to angelo-server using 2 MiB SHA-256 CAS chunks and return a staged upload_id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "Local path to the scene file to upload."},
            },
            "required": ["file_path"],
        },
    },
    {
        "name": "angelo_server_download",
        "description": "Download an authenticated artifact from angelo-server (download_url from export/job/conform) to a local file path.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "download_url": {"type": "string", "description": "Relative (/v1/...) or full artifact URL returned by angelo-server."},
                "output_path": {"type": "string", "description": "Local destination path to write the downloaded file."},
                "overwrite": {"type": "boolean", "default": False, "description": "Replace existing local file if true (default false)."},
            },
            "required": ["download_url", "output_path"],
        },
    },
    {
        "name": "angelo_server_run",
        "description": "Execute a stateless Angelo scene program synchronously on angelo-server.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "operations": {"type": "array", "description": "Ordered list of scene-program operations."},
                "input_blend": {"type": "string", "description": "Optional starting .blend path on server."},
                "upload_id": {"type": "string", "description": "Optional upload_id from angelo_server_upload."},
                "export_format": {"type": "string", "enum": ["NONE", *_ALL_EXPORT_FORMATS]},
                "timeout_seconds": {"type": "number", "minimum": 1, "maximum": 600},
            },
            "required": ["operations"],
        },
    },
    {
        "name": "angelo_server_submit_job",
        "description": "Submit a long-running async job (cloth_sim, blockout_render, scene_program, batch_rig_export, geonodes_recook, mesh_to_hair, bake_maps, fluid_sim) without blocking.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "op": {"type": "string", "enum": ["scene_program", "blockout_render", "cloth_sim", "batch_rig_export", "geonodes_recook", "mesh_to_hair", "bake_maps", "fluid_sim"]},
                "payload": {"type": "object"},
            },
            "required": ["op", "payload"],
        },
    },
    {
        "name": "angelo_server_job_status",
        "description": "Check progress and fetch results of an async angelo-server job (supports wait_seconds long-polling for serverless FC 3.0 / Cloud Run).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "job_id": {"type": "string"},
                "wait_seconds": {"type": "number", "minimum": 0, "maximum": 55, "default": 0, "description": "Optional long-poll wait (seconds) for completion before returning."},
            },
            "required": ["job_id"],
        },
    },
    {
        "name": "angelo_server_job_cancel",
        "description": "Cancel a queued or running async angelo-server job.",
        "inputSchema": {
            "type": "object",
            "properties": {"job_id": {"type": "string"}},
            "required": ["job_id"],
        },
    },
    {
        "name": "angelo_server_recook",
        "description": "Live Geometry Nodes parameter recook + GLB export for Unity/Unreal/Godot.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target_object": {"type": "string"},
                "params": {"type": "object"},
                "upload_id": {"type": "string"},
                "output_dir": {"type": "string"},
            },
            "required": ["target_object", "params"],
        },
    },
    {
        "name": "angelo_server_session_create",
        "description": "Create a stateful headless 3D session on angelo-server with live Three.js browser preview URL. Tip: pass agent=false when you (the coding agent) drive tools directly for 0 MB inner LLM RAM.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "agent": {"type": "boolean", "description": "Enable bundled Codex agent for natural-language prompts (pass false for direct tool control & 0 MB LLM RAM)."},
                "preview": {"type": "boolean", "default": True, "description": "Start a live Three.js browser preview URL for this session."},
                "input_blend": {"type": "string", "description": "Optional starting .blend file inside allowed server input roots."},
                "input_glb": {"type": "string", "description": "Optional starting .glb file inside allowed server input roots."},
                "upload_id": {"type": "string", "description": "Optional staged upload_id from angelo_server_upload."},
            },
        },
    },
    {
        "name": "angelo_server_session_manage",
        "description": "List, inspect, park (sleep to disk at 0 MB RAM), wake, save, or refresh preview for stateful angelo-server sessions.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "status", "park", "wake", "save", "preview_refresh"], "default": "list"},
                "session_id": {"type": "string", "description": "Required for status, park, wake, save, and preview_refresh."},
                "include_history": {"type": "boolean", "default": False, "description": "Include saved chat history when action='status'."},
                "output_path": {"type": "string", "description": "Optional relative .blend filename when action='save'."},
            },
            "required": ["action"],
        },
    },
    {
        "name": "angelo_server_session_chat",
        "description": "Send a natural-language prompt to an agentic angelo-server session (e.g. build a blockout scene, render 5-pass blockout video, rig, export).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string"},
                "prompt": {"type": "string"},
                "model": {"type": "string"},
                "timeout_seconds": {"type": "number", "minimum": 1, "maximum": 600},
            },
            "required": ["session_id", "prompt"],
        },
    },
    {
        "name": "angelo_server_session_tool",
        "description": "Run a direct typed Angelo tool on a stateful session (zero inner LLM RAM, updates live Three.js preview).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string"},
                "tool": {"type": "string"},
                "arguments": {"type": "object"},
                "refresh_preview": {"type": "boolean", "default": True},
            },
            "required": ["session_id", "tool"],
        },
    },
    {
        "name": "angelo_server_session_export",
        "description": (
            "Export the current stateful session scene to a confined file (GLB, GLTF, FBX, USD/USDC/USDA/USDZ, OBJ, ABC, "
            "STL, PLY, 3MF, DAE, DXF, X3D, PMX, STEP, IGES, 3DM, BLEND) with optional game-engine target preset, "
            "preflight, and read-back verification (ROBLOX, GODOT, UNITY, UNREAL). "
            "Returns download_url that can be fetched directly via angelo_server_download."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string"},
                "target": {"type": "string", "enum": ["ROBLOX", "GODOT", "UNITY", "UNREAL"]},
                "export_format": {"type": "string", "enum": ["AUTO", *_ALL_EXPORT_FORMATS]},
                "output_path": {"type": "string", "description": "Optional relative filename inside the session workspace (e.g. exports/model.glb)."},
                "selection_only": {"type": "boolean", "default": False},
            },
            "required": ["session_id"],
        },
    },
    {
        "name": "angelo_server_session_close",
        "description": "Close a stateful angelo-server session to release its Blender worker RAM and preview site.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string"},
                "keep_workspace": {"type": "boolean", "default": False},
            },
            "required": ["session_id"],
        },
    },
    {
        "name": "angelo_server_conform",
        "description": "Zero-Blender incremental NLE conform & audio mastering on angelo-server (reuses unchanged shot segments via -c:v copy, masters audio to BS.1770-4, returns output_path and download_url).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {"type": "string", "default": "default"},
                "output_name": {"type": "string", "default": "master.mp4"},
                "timeline": {"type": "object", "description": "Timeline object with video_shots, optional audio_tracks, width, height, fps, codec."},
                "commit": {"type": "boolean", "default": True},
                "message": {"type": "string"},
                "bookmark": {"type": "string"},
            },
            "required": ["timeline"],
        },
    },
    {
        "name": "angelo_server_frame_store",
        "description": "Inspect or clear the angelo-server content-addressed Frame Store cache.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["stats", "clear"], "default": "stats"},
            },
        },
    },
]


def _validate_base_url(base_url, *, allow_insecure_http=None):
    parsed = urllib.parse.urlparse(str(base_url or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None, "Server URL must use http:// or https://"
    host = (parsed.hostname or "").strip().lower()
    allow_http = (
        os.environ.get("ANGELO_SERVER_ALLOW_INSECURE_HTTP", "") == "1"
        if allow_insecure_http is None else bool(allow_insecure_http)
    )
    if parsed.scheme == "http" and host not in _LOOPBACK_HOSTS and not allow_http:
        return None, (
            "Non-loopback angelo-server URLs require https:// "
            "(set ANGELO_SERVER_ALLOW_INSECURE_HTTP=1 only on a trusted private LAN)."
        )
    return str(base_url).rstrip("/"), None


def _absolutize_urls(obj, origin):
    """Expand relative server paths (preview_url, download_url) to full clickable URLs."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in {"preview_url", "download_url"} and isinstance(v, str) and v.startswith("/"):
                out[k] = origin + v
            else:
                out[k] = _absolutize_urls(v, origin)
        return out
    if isinstance(obj, list):
        return [_absolutize_urls(item, origin) for item in obj]
    return obj


def _extract_typed_images(obj):
    """Strip ``png_b64`` / ``images_b64`` / ``thumbnail_jpeg_b64`` from JSON text -> ``(cleaned_obj, [(b64, mime)])``."""
    images = []
    seen = set()

    def _add(b64, mime="image/png"):
        if isinstance(b64, str) and b64 and b64 not in seen:
            seen.add(b64)
            images.append((b64, mime))

    def _walk(node):
        if isinstance(node, dict):
            out = {}
            for k, v in node.items():
                if k == "png_b64" and isinstance(v, str) and v:
                    _add(v, "image/png")
                elif k == "thumbnail_jpeg_b64" and isinstance(v, str) and v:
                    _add(v, "image/jpeg")
                elif k == "images_b64" and isinstance(v, list):
                    for item in v:
                        _add(item, "image/png")
                else:
                    out[k] = _walk(v)
            return out
        if isinstance(node, list):
            return [_walk(item) for item in node]
        return node

    return _walk(obj), images[:6]


def _extract_images(obj):
    """Backwards-compatible wrapper returning ``(cleaned_obj, [b64_str, ...])``."""
    cleaned, typed = _extract_typed_images(obj)
    return cleaned, [b64 for b64, _mime in typed]


def _http_raw(base_url, path, method="GET", body_bytes=None, token="", *,
              extra_headers=None, timeout=120.0, retry_transient=False, allow_insecure_http=None):
    origin, url_err = _validate_base_url(base_url, allow_insecure_http=allow_insecure_http)
    if url_err:
        return None, {"ok": False, "error": url_err, "error_code": "INVALID_URL"}
    url = origin + path
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token.strip()}"
    if extra_headers:
        for hk, hv in extra_headers.items():
            if hv:
                headers[str(hk)] = str(hv)
    if body_bytes is not None:
        headers["Content-Length"] = str(len(body_bytes))
    attempts = (len(_RETRY_BACKOFFS) + 1) if retry_transient else 1
    last_err = None
    for idx in range(attempts):
        req = urllib.request.Request(url, data=body_bytes, headers=headers, method=method)
        try:
            with _HTTP_OPENER.open(req, timeout=float(timeout)) as resp:
                return resp.read(), None
        except urllib.error.HTTPError as err:
            body = err.read().decode("utf-8", errors="replace") if err.fp else ""
            if retry_transient and err.code in _RETRY_STATUSES and idx < len(_RETRY_BACKOFFS):
                time.sleep(_RETRY_BACKOFFS[idx])
                continue
            try:
                decoded = json.loads(body)
            except Exception:
                decoded = None
            if isinstance(decoded, dict):
                normalized = dict(decoded)
                normalized["ok"] = False
                normalized.setdefault("status", err.code)
                normalized.setdefault("error", body or str(err))
                if err.code in _RETRY_STATUSES:
                    normalized.setdefault("retryable", True)
                    normalized.setdefault("recovery_hint", "Server may be cold-starting from scale-to-zero; retry in a few seconds.")
                return None, normalized
            return None, {
                "ok": False, "status": err.code, "error": body or str(err),
                "retryable": err.code in _RETRY_STATUSES,
            }
        except TimeoutError as err:
            return None, {
                "ok": False,
                "error": f"Request timed out after {float(timeout):.0f}s (server operation may still be running): {err}",
                "error_code": "CLIENT_TIMEOUT",
                "retryable": True,
                "recovery_hint": "For long renders or cold GPU wakes, inspect session/job status before retrying.",
            }
        except Exception as err:  # noqa: BLE001
            last_err = err
            if retry_transient and idx < len(_RETRY_BACKOFFS):
                time.sleep(_RETRY_BACKOFFS[idx])
                continue
            return None, {
                "ok": False, "error": str(err), "retryable": True,
                "recovery_hint": "Verify ANGELO_SERVER_URL is reachable or waking from sleep.",
            }
    return None, {"ok": False, "error": str(last_err or "Request failed"), "retryable": True}


def _http_json(base_url, path, method="GET", payload=None, token="", *,
               extra_headers=None, timeout=120.0, retry_transient=False, allow_insecure_http=None):
    hdrs = dict(extra_headers or {})
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    raw, err = _http_raw(
        base_url, path, method=method, body_bytes=data, token=token,
        extra_headers=hdrs, timeout=timeout, retry_transient=retry_transient,
        allow_insecure_http=allow_insecure_http,
    )
    if err is not None:
        return err
    try:
        parsed_body = json.loads(raw.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"Invalid JSON response from server: {exc}"}
    origin = str(base_url).rstrip("/")
    if isinstance(parsed_body, dict):
        return _absolutize_urls(parsed_body, origin)
    return {"ok": True, "result": _absolutize_urls(parsed_body, origin)}


def _is_macos_os_root_symlink(path_obj):
    if sys.platform != "darwin" or not path_obj.is_absolute() or len(path_obj.parts) != 2:
        return False
    try:
        return path_obj.is_symlink() and os.readlink(path_obj) in ("private/tmp", "private/var", "private/etc")
    except OSError:
        return False


def _reject_symlink_chain(path_obj):
    """Refuse symlinks/junctions on the target path or its immediate parent (portable across macOS, Linux, Windows)."""
    for cand in (path_obj, path_obj.parent):
        if (cand.is_symlink() or getattr(cand, "is_junction", lambda: False)()) and not _is_macos_os_root_symlink(cand):
            raise ValueError(f"Refusing to traverse or write through symlink: {path_obj}")


def _cas_upload_file(base_url, file_path, token="", *, allow_insecure_http=None):
    p = Path(str(file_path or "")).expanduser()
    try:
        _reject_symlink_chain(p)
    except ValueError as err:
        return {"ok": False, "error": str(err), "error_code": "READ_ONLY"}
    if not p.is_file():
        return {"ok": False, "error": f"Local file not found: {file_path}"}
    ext = p.suffix.lower()
    if ext not in _ALLOWED_UPLOAD_EXTS:
        return {"ok": False, "error": f"Unsupported file extension {ext!r}; allowed: {sorted(_ALLOWED_UPLOAD_EXTS)}"}
    size = p.stat().st_size
    if size <= 0 or size > MAX_UPLOAD_BYTES:
        return {"ok": False, "error": f"File size ({size} bytes) must be between 1 and {MAX_UPLOAD_BYTES} bytes"}
    chunks = []
    manifest_chunks = []
    offset = 0
    file_hasher = hashlib.sha256()
    with p.open("rb") as fh:
        while True:
            buf = fh.read(CAS_CHUNK_BYTES)
            if not buf:
                break
            file_hasher.update(buf)
            digest = hashlib.sha256(buf).hexdigest()
            chunks.append((digest, buf))
            manifest_chunks.append({"sha256": digest, "offset": offset, "size": len(buf)})
            offset += len(buf)
    hashes = [h for h, _ in chunks]
    miss_res = _http_json(
        base_url, "/v1/cas/missing", "POST", {"hashes": hashes},
        token=token, timeout=60.0, retry_transient=True, allow_insecure_http=allow_insecure_http,
    )
    if not miss_res.get("ok"):
        return miss_res
    missing = set(miss_res.get("missing") or [])
    uploaded = 0
    seen_uploaded = set()
    for h, buf in chunks:
        if h not in missing or h in seen_uploaded:
            continue
        comp = zlib.compress(buf, level=3)
        use_z = len(comp) < len(buf)
        wire = comp if use_z else buf
        hdrs = {"Content-Type": "application/octet-stream"}
        if use_z:
            hdrs["X-Angelo-Chunk-Encoding"] = "zlib"
        _raw, err = _http_raw(
            base_url, f"/v1/cas/chunks/{h}", method="PUT", body_bytes=wire, token=token,
            extra_headers=hdrs, timeout=120.0, retry_transient=True, allow_insecure_http=allow_insecure_http,
        )
        if err is not None:
            return err
        seen_uploaded.add(h)
        uploaded += 1
    manifest = {
        "schema": "angelo-cas:v1",
        "ext": ext,
        "total_bytes": size,
        "file_sha256": file_hasher.hexdigest(),
        "chunks": manifest_chunks,
    }
    asm = _http_json(
        base_url, "/v1/cas/assemble", "POST", {"manifest": manifest},
        token=token, timeout=120.0, retry_transient=True, allow_insecure_http=allow_insecure_http,
    )
    if asm.get("ok"):
        asm["chunks_uploaded"] = uploaded
        asm["chunks_reused"] = max(0, len(hashes) - uploaded)
    return asm


def _download_artifact(base_url, download_url, output_path, token="", *, allow_insecure_http=None, overwrite=True):
    origin, url_err = _validate_base_url(base_url, allow_insecure_http=allow_insecure_http)
    if url_err:
        return {"ok": False, "error": url_err, "error_code": "INVALID_URL"}
    raw_u = str(download_url or "").strip()
    if raw_u.startswith(origin + "/"):
        rel_path = raw_u[len(origin):]
    elif raw_u.startswith("/"):
        rel_path = raw_u
    else:
        return {"ok": False, "error": "download_url must belong to the configured angelo-server origin"}
    allowed_prefixes = ("/v1/sessions/", "/v1/jobs/", "/v1/conform/")
    if not rel_path.startswith(allowed_prefixes) or "/files/" not in rel_path:
        return {"ok": False, "error": "download_url must point to a /files/ artifact route"}
    dest = Path(str(output_path or "")).expanduser()
    try:
        _reject_symlink_chain(dest)
    except ValueError as err:
        return {"ok": False, "error": str(err), "error_code": "READ_ONLY"}
    raw, err = _http_raw(
        origin, rel_path, method="GET", token=token, timeout=300.0,
        retry_transient=True, allow_insecure_http=allow_insecure_http,
    )
    if err is not None:
        return err
    if len(raw) > MAX_DOWNLOAD_BYTES:
        return {"ok": False, "error": f"Artifact exceeds {MAX_DOWNLOAD_BYTES} bytes limit"}
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not overwrite:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        try:
            fd = os.open(str(dest), flags, 0o600)
        except FileExistsError:
            return {"ok": False, "error": f"Output file already exists (pass overwrite=true): {dest}", "error_code": "FILE_EXISTS"}
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(raw)
        except Exception:
            try:
                dest.unlink(missing_ok=True)
            except OSError:
                pass
            raise
    else:
        fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(raw)
            if os.name != "nt":
                try: os.chmod(tmp_path, 0o600)
                except OSError: pass
            os.replace(tmp_path, dest)
        except Exception:
            try: tmp_path.unlink(missing_ok=True)
            except OSError: pass
            raise
    return {"ok": True, "output_path": str(dest.resolve()), "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def handle_tool_call(name, args, base_url, token="", *, agent_token="", allow_insecure_http=None):
    if not isinstance(args, dict):
        return {"ok": False, "error": "Tool arguments must be a JSON object"}
    eff_agent_tok = str(agent_token or os.environ.get("ANGELO_AGENT_TOKEN", "")).strip()
    if name == "angelo_server_health":
        h = _http_json(base_url, "/health", "GET", token=token, timeout=60.0, retry_transient=True, allow_insecure_http=allow_insecure_http)
        c = _http_json(base_url, "/capabilities", "GET", token=token, timeout=60.0, retry_transient=True, allow_insecure_http=allow_insecure_http)
        return {"ok": bool(h.get("ok", True)) and bool(c.get("ok", True)), "health": h, "capabilities": c}
    if name == "angelo_server_catalog":
        try:
            lim = max(1, min(20, int(args.get("limit", 6))))
        except (TypeError, ValueError):
            return {"ok": False, "error": "limit must be an integer"}
        params = {"q": str(args.get("query", "")), "limit": lim}
        if isinstance(args.get("queries"), list) and args["queries"]:
            params["queries"] = json.dumps([str(x) for x in args["queries"][:8]])
        if args.get("scope"):
            params["scope"] = str(args["scope"]).strip().upper()
        if args.get("family_index"):
            params["family_index"] = "1"
        if args.get("category"):
            params["category"] = str(args["category"])
        if args.get("compact") is not None:
            params["compact"] = "1" if args["compact"] else "0"
        if args.get("include_schema"):
            params["include_schema"] = "1"
        if args.get("mode"):
            params["mode"] = str(args["mode"]).strip().lower()
        q = urllib.parse.urlencode(params)
        return _http_json(base_url, f"/v1/catalog?{q}", "GET", token=token, timeout=60.0, retry_transient=True, allow_insecure_http=allow_insecure_http)
    if name == "angelo_server_upload":
        return _cas_upload_file(base_url, args.get("file_path"), token=token, allow_insecure_http=allow_insecure_http)
    if name == "angelo_server_download":
        raw_ow = args.get("overwrite", False)
        if not isinstance(raw_ow, bool):
            return {"ok": False, "error": "'overwrite' must be a boolean"}
        return _download_artifact(
            base_url, args.get("download_url"), args.get("output_path"), token=token,
            allow_insecure_http=allow_insecure_http, overwrite=raw_ow,
        )
    if name == "angelo_server_run":
        ops = args.get("operations")
        if not isinstance(ops, list):
            return {"ok": False, "error": "operations must be a list"}
        body = {"program": {"mode": "APPLY", "operations": ops}}
        in_blend = args.get("input_blend") or args.get("blend_path")
        if in_blend:
            body["input_blend"] = str(in_blend)
        if args.get("upload_id"):
            body["upload_id"] = str(args["upload_id"])
        if args.get("export_format"):
            body["export_format"] = str(args["export_format"])
        if args.get("timeout_seconds") is not None:
            body["timeout_seconds"] = float(args["timeout_seconds"])
        return _http_json(base_url, "/v1/scene-program", "POST", body, token=token, timeout=330.0, allow_insecure_http=allow_insecure_http)
    if name == "angelo_server_submit_job":
        if not args.get("op"):
            return {"ok": False, "error": "Missing required parameter: op"}
        return _http_json(
            base_url, "/v1/jobs", "POST",
            {"op": str(args["op"]), "payload": args.get("payload") or {}},
            token=token, timeout=60.0, allow_insecure_http=allow_insecure_http,
        )
    if name == "angelo_server_job_status":
        if not args.get("job_id"):
            return {"ok": False, "error": "Missing required parameter: job_id"}
        jid = urllib.parse.quote(str(args["job_id"]), safe="")
        wait_s = max(0.0, min(55.0, float(args.get("wait_seconds") or 0.0)))
        qs = f"?wait_seconds={wait_s:.1f}" if wait_s > 0.0 else ""
        return _http_json(
            base_url, f"/v1/jobs/{jid}{qs}", "GET", token=token,
            timeout=max(60.0, wait_s + 20.0), retry_transient=True, allow_insecure_http=allow_insecure_http,
        )
    if name == "angelo_server_job_cancel":
        if not args.get("job_id"):
            return {"ok": False, "error": "Missing required parameter: job_id"}
        jid = urllib.parse.quote(str(args["job_id"]), safe="")
        return _http_json(base_url, f"/v1/jobs/{jid}/cancel", "POST", {}, token=token, timeout=60.0, retry_transient=True, allow_insecure_http=allow_insecure_http)
    if name == "angelo_server_recook":
        return _http_json(base_url, "/v1/geonodes-recook", "POST", args, token=token, timeout=330.0, allow_insecure_http=allow_insecure_http)
    if name == "angelo_server_session_create":
        return _http_json(base_url, "/v1/sessions", "POST", args, token=token, timeout=150.0, allow_insecure_http=allow_insecure_http)
    if name == "angelo_server_session_manage":
        action = str(args.get("action") or "list").strip().lower()
        if action == "list":
            return _http_json(base_url, "/v1/sessions", "GET", token=token, timeout=60.0, retry_transient=True, allow_insecure_http=allow_insecure_http)
        raw_sid = str(args.get("session_id") or "").strip()
        if not raw_sid:
            return {"ok": False, "error": f"session_id is required for action={action!r}"}
        sid = urllib.parse.quote(raw_sid, safe="")
        sess_hdr = {"X-Angelo-Session-Id": raw_sid}
        if action == "status":
            qs = "?include_history=1" if bool(args.get("include_history", False)) else ""
            return _http_json(base_url, f"/v1/sessions/{sid}{qs}", "GET", token=token, extra_headers=sess_hdr, timeout=60.0, retry_transient=True, allow_insecure_http=allow_insecure_http)
        if action == "park":
            return _http_json(base_url, f"/v1/sessions/{sid}/park", "POST", {}, token=token, extra_headers=sess_hdr, timeout=120.0, retry_transient=True, allow_insecure_http=allow_insecure_http)
        if action == "wake":
            return _http_json(base_url, f"/v1/sessions/{sid}/wake", "POST", {}, token=token, extra_headers=sess_hdr, timeout=150.0, retry_transient=True, allow_insecure_http=allow_insecure_http)
        if action == "save":
            body = {"output_path": str(args["output_path"])} if args.get("output_path") else {}
            return _http_json(base_url, f"/v1/sessions/{sid}/save", "POST", body, token=token, extra_headers=sess_hdr, timeout=120.0, allow_insecure_http=allow_insecure_http)
        if action == "preview_refresh":
            return _http_json(base_url, f"/v1/sessions/{sid}/preview/refresh", "POST", {"force": True}, token=token, extra_headers=sess_hdr, timeout=120.0, retry_transient=True, allow_insecure_http=allow_insecure_http)
        return {"ok": False, "error": f"Unknown session_manage action: {action!r}"}
    if name == "angelo_server_session_chat":
        raw_sid = str(args.get("session_id") or "").strip()
        sid = urllib.parse.quote(raw_sid, safe="")
        if not sid or not args.get("prompt"):
            return {"ok": False, "error": "Missing required parameters: session_id and prompt"}
        body = {"prompt": str(args["prompt"])}
        if args.get("model"):
            body["model"] = str(args["model"])
        if args.get("timeout_seconds") is not None:
            body["timeout_seconds"] = float(args["timeout_seconds"])
        hdrs = {"X-Angelo-Session-Id": raw_sid}
        if eff_agent_tok:
            hdrs["X-Angelo-Agent-Token"] = eff_agent_tok
        return _http_json(base_url, f"/v1/sessions/{sid}/chat", "POST", body, token=token, extra_headers=hdrs, timeout=630.0, allow_insecure_http=allow_insecure_http)
    if name == "angelo_server_session_tool":
        raw_sid = str(args.get("session_id") or "").strip()
        sid = urllib.parse.quote(raw_sid, safe="")
        if not sid or not args.get("tool"):
            return {"ok": False, "error": "Missing required parameters: session_id and tool"}
        body = {
            "tool": str(args["tool"]),
            "arguments": args.get("arguments") or {},
            "refresh_preview": bool(args.get("refresh_preview", True)),
        }
        return _http_json(base_url, f"/v1/sessions/{sid}/tool", "POST", body, token=token, extra_headers={"X-Angelo-Session-Id": raw_sid}, timeout=330.0, allow_insecure_http=allow_insecure_http)
    if name == "angelo_server_session_export":
        raw_sid = str(args.get("session_id") or "").strip()
        sid = urllib.parse.quote(raw_sid, safe="")
        if not sid:
            return {"ok": False, "error": "Missing required parameter: session_id"}
        body = {}
        for k in ("target", "export_format", "output_path"):
            if args.get(k):
                body[k] = str(args[k])
        if args.get("selection_only"):
            body["selection_only"] = True
        return _http_json(base_url, f"/v1/sessions/{sid}/export", "POST", body, token=token, extra_headers={"X-Angelo-Session-Id": raw_sid}, timeout=330.0, allow_insecure_http=allow_insecure_http)
    if name == "angelo_server_session_close":
        raw_sid = str(args.get("session_id") or "").strip()
        sid = urllib.parse.quote(raw_sid, safe="")
        if not sid:
            return {"ok": False, "error": "Missing required parameter: session_id"}
        qs = "?keep_workspace=1" if bool(args.get("keep_workspace", False)) else ""
        return _http_json(base_url, f"/v1/sessions/{sid}{qs}", "DELETE", token=token, extra_headers={"X-Angelo-Session-Id": raw_sid}, timeout=60.0, retry_transient=True, allow_insecure_http=allow_insecure_http)
    if name == "angelo_server_conform":
        if not isinstance(args.get("timeline"), dict):
            return {"ok": False, "error": "Missing required parameter: timeline"}
        return _http_json(base_url, "/v1/conform", "POST", args, token=token, timeout=330.0, allow_insecure_http=allow_insecure_http)
    if name == "angelo_server_frame_store":
        action = str(args.get("action") or "stats").strip().lower()
        if action == "clear":
            return _http_json(base_url, "/v1/frame-store/clear", "POST", {}, token=token, timeout=60.0, retry_transient=True, allow_insecure_http=allow_insecure_http)
        return _http_json(base_url, "/v1/frame-store/stats", "GET", token=token, timeout=60.0, retry_transient=True, allow_insecure_http=allow_insecure_http)
    return {"ok": False, "error": f"Unknown tool: {name}"}


def _discovery_guides():
    addons = str(Path(__file__).resolve().parents[1] / "addons_core")
    if addons not in sys.path:
        sys.path.insert(0, addons)
    try:
        from angelo_agent import agent_discovery_guides
        return agent_discovery_guides
    except Exception:  # noqa: BLE001 - standalone bridge without add-on tree still initializes cleanly.
        return None


_FALLBACK_SERVER_INSTRUCTIONS = (
    "Angelo (Hyperbond Studio) headless server: Anime/Stylized, 4-track Hair Studio (stylized_hair_*, v3.3 hair_* "
    "VRoid upgrade, create_hair_cards, UE5/realistic groom), Characters/VRoid/VRM/Garments, Unreal 5.9 RenderEngine "
    "(ANGELO_UNREAL out-of-process bridge) + engine links, OpenPBR/Paint, Animator Pack, CAD/BIM/Jewelry/Fluids. "
    "Call angelo_server_catalog (scope=ACTION|TOOL|NODE_TYPE|FEATURE, family_index=true) to discover all 310+ native studio actions and tools."
)


def dispatch_rpc(msg, base_url, token="", *, agent_token="", allow_insecure_http=None, mode="legacy", bridge=None):
    if not isinstance(msg, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    is_notif = "id" not in msg
    rid = msg.get("id")
    method = msg.get("method")
    resolved_mode = str(mode or "legacy").strip().lower()
    if resolved_mode not in _SERVER_MCP_MODES:
        resolved_mode = "legacy"
    active_bridge = bridge if bridge is not None else (_get_unified_bridge() if resolved_mode == "unified" else None)
    if method == "initialize":
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        asked = params.get("protocolVersion")
        version = asked if asked in MCP_PROTOCOL_VERSIONS else MCP_PROTOCOL_VERSION
        guides = _discovery_guides()
        caps = {
            "tools": {},
            "experimental": {"angelo": {"mode": resolved_mode, "supportedModes": ["unified", "legacy"]}},
        }
        if guides is not None:
            caps["resources"] = {"listChanged": False}
        if resolved_mode == "unified" and active_bridge is not None:
            instr = active_bridge.instructions()
        else:
            instr = guides.SERVER_MCP_INSTRUCTIONS if guides is not None else _FALLBACK_SERVER_INSTRUCTIONS
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "protocolVersion": version,
            "capabilities": caps,
            "serverInfo": {"name": "angelo-server-mcp", "version": SERVER_INFO_VERSION},
            "instructions": instr,
        }}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": rid, "result": {}}
    if is_notif or method == "notifications/initialized":
        return None
    if method == "tools/list":
        tools = active_bridge.tools() if (resolved_mode == "unified" and active_bridge is not None) else TOOLS
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": tools}}
    if method == "resources/list":
        guides = _discovery_guides()
        return {"jsonrpc": "2.0", "id": rid, "result": {"resources": guides.list_resources() if guides else []}}
    if method == "resources/read":
        guides = _discovery_guides()
        p = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        uri = str(p.get("uri") or "").strip()
        if guides is None:
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": f"Unknown resource URI: {uri!r}"}}
        try:
            return {"jsonrpc": "2.0", "id": rid, "result": guides.read_resource(uri)}
        except KeyError:
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": f"Unknown resource URI: {uri!r}"}}
    if method in {"prompts/list", "resources/templates/list"}:
        return {"jsonrpc": "2.0", "id": rid, "result": {"prompts" if method == "prompts/list" else "resourceTemplates": []}}
    if method == "tools/call":
        p = msg.get("params")
        if not isinstance(p, dict):
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "Invalid params"}}
        tname, targs = p.get("name"), p.get("arguments") or {}
        if active_bridge is not None:
            if active_bridge.handles(tname):
                res = active_bridge.call(
                    tname, targs, base_url, token=token,
                    agent_token=agent_token, allow_insecure_http=allow_insecure_http,
                )
            else:
                res = {
                    "ok": False,
                    "code": "not_available",
                    "error": (f"{tname} is not a top-level tool in unified mode; call angelo_action_catalog_search(scope='TOOL') "
                              "and invoke supported tools via angelo_call_tool."),
                }
        else:
            res = handle_tool_call(
                tname, targs, base_url, token=token,
                agent_token=agent_token, allow_insecure_http=allow_insecure_http,
            )
        cleaned, images = _extract_typed_images(res)
        content = [{"type": "text", "text": json.dumps(cleaned, separators=(",", ":"))}]
        for b64, mime in images:
            content.append({"type": "image", "data": b64, "mimeType": mime})
        failed_job = isinstance(cleaned, dict) and cleaned.get("status") == "failed" and bool(cleaned.get("job_id"))
        is_err = (not bool(cleaned.get("ok", True))) or failed_job
        res_payload = {"content": content, "isError": is_err}
        if resolved_mode == "unified":
            res_payload["structuredContent"] = cleaned
        return {"jsonrpc": "2.0", "id": rid, "result": res_payload}
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Headless Angelo Server MCP Bridge")
    ap.add_argument("--url", default=os.environ.get("ANGELO_SERVER_URL", "http://127.0.0.1:8420"))
    ap.add_argument("--token", default=os.environ.get("ANGELO_SERVER_AUTH_TOKEN", ""))
    ap.add_argument("--agent-token", default=os.environ.get("ANGELO_AGENT_TOKEN", ""))
    ap.add_argument("--mode", choices=("unified", "legacy"),
                    default=os.environ.get("ANGELO_SERVER_MCP_MODE", "legacy"),
                    help="MCP tool contract: legacy (17 angelo_server_* tools, default) or unified (canonical 12 angelo_* tools).")
    ap.add_argument("--allow-insecure-http", action="store_true",
                    default=os.environ.get("ANGELO_SERVER_ALLOW_INSECURE_HTTP", "") == "1")
    args = ap.parse_args(argv)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
            continue
        try:
            resp = dispatch_rpc(
                msg, args.url, token=args.token,
                agent_token=args.agent_token, allow_insecure_http=args.allow_insecure_http,
                mode=args.mode,
            )
        except Exception as exc:
            rid = msg.get("id") if isinstance(msg, dict) else None
            resp = {"jsonrpc": "2.0", "id": rid, "error": {"code": -32603, "message": str(exc)}}
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
