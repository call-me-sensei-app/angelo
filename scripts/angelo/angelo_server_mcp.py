#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Zero-GUI Headless Angelo Server MCP Bridge (JSON-RPC 2.0 stdio).

Connects coding agents directly to a local or cloud `angelo-server` HTTP instance.
Prefer setting ANGELO_SERVER_AUTH_TOKEN in the environment rather than passing --token on argv.
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

MCP_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
MCP_PROTOCOL_VERSION = MCP_PROTOCOL_VERSIONS[0]


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, f"Redirects disabled ({msg})", headers, fp)


_HTTP_OPENER = urllib.request.build_opener(_NoRedirectHandler())

TOOLS = [
    {
        "name": "angelo_server_catalog",
        "description": "Search Angelo's 200+ scene-program actions by keyword and receive compact JSON schemas + minimal copy-pasteable examples.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Keyword query (e.g. 'cage bake normal', 'ifc wall', 'cloth drape', 'openvdb smoke')."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 6},
            },
        },
    },
    {
        "name": "angelo_server_run",
        "description": "Execute a stateless Angelo scene program synchronously on angelo-server.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "operations": {"type": "array", "description": "Ordered list of scene-program operations."},
                "input_blend": {"type": "string", "description": "Optional starting .blend path."},
                "export_format": {"type": "string", "enum": ["NONE", "GLB", "USD", "OBJ", "FBX", "BLEND"]},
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
        "description": "Check progress and fetch results of an async angelo-server job.",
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
                "output_dir": {"type": "string"},
            },
            "required": ["target_object", "params"],
        },
    },
    {
        "name": "angelo_server_session_create",
        "description": "Create a stateful headless 3D session on angelo-server (supports both Codex agent prompts and direct tools, plus live Three.js browser preview URL).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "agent": {"type": "boolean", "default": True, "description": "Enable bundled Codex agent for natural-language prompts (false = zero LLM RAM)."},
                "preview": {"type": "boolean", "default": True, "description": "Start a live Three.js browser preview URL for this session."},
                "input_blend": {"type": "string", "description": "Optional starting .blend file inside allowed input roots."},
            },
        },
    },
    {
        "name": "angelo_server_session_chat",
        "description": "Send a natural-language prompt to an agentic angelo-server session (e.g. build a blockout scene, render 4-pass blockout video, rig, export).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string"},
                "prompt": {"type": "string"},
                "model": {"type": "string"},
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
            "Export the current stateful session scene to a confined file (GLB, FBX, USD, OBJ, ABC, BLEND) with "
            "optional game-engine target preset, preflight, and read-back verification (ROBLOX, GODOT, UNITY, UNREAL). "
            "Returns written/verified/verdict/upload_ready status, exported_path, relative_path, and an authenticated "
            "angelo-server download_url (GET with server Bearer token; pass keep_workspace=true on session close to "
            "keep files downloadable after stopping the worker)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string"},
                "target": {
                    "type": "string",
                    "enum": ["ROBLOX", "GODOT", "UNITY", "UNREAL"],
                    "description": "Optional game engine target (runs preflight + engine preset, e.g. ROBLOX 20k tri / 4-bone / 20 MB checks).",
                },
                "export_format": {
                    "type": "string",
                    "enum": ["AUTO", "GLB", "FBX", "USD", "OBJ", "ABC", "BLEND"],
                    "description": "Output format (default AUTO when target is set, else GLB).",
                },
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
                "keep_workspace": {
                    "type": "boolean",
                    "default": False,
                    "description": "Keep exported files in the session directory on disk after stopping the Blender worker.",
                },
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


def _http_json(base_url, path, method="GET", payload=None, token="", *, timeout=120.0):
    parsed = urllib.parse.urlparse(str(base_url))
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return {"ok": False, "error": "Server URL must use http:// or https://"}
    url = base_url.rstrip("/") + path
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token.strip()}"
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _HTTP_OPENER.open(req, timeout=float(timeout)) as resp:
            parsed_body = json.loads(resp.read().decode("utf-8"))
            if isinstance(parsed_body, dict):
                return parsed_body
            return {"ok": True, "result": parsed_body}
    except urllib.error.HTTPError as err:
        body = err.read().decode("utf-8", errors="replace") if err.fp else ""
        try:
            decoded = json.loads(body)
        except Exception:
            decoded = None
        if isinstance(decoded, dict):
            normalized = dict(decoded)
            normalized["ok"] = False
            normalized.setdefault("status", err.code)
            normalized.setdefault("error", body or str(err))
            return normalized
        return {"ok": False, "status": err.code, "error": body or str(err)}
    except TimeoutError as err:
        return {
            "ok": False,
            "error": f"Request timed out after {float(timeout):.0f}s (server operation may still be running): {err}",
            "error_code": "CLIENT_TIMEOUT",
        }
    except Exception as err:
        return {"ok": False, "error": str(err)}


def handle_tool_call(name, args, base_url, token=""):
    if not isinstance(args, dict):
        return {"ok": False, "error": "Tool arguments must be a JSON object"}
    if name == "angelo_server_catalog":
        try:
            lim = max(1, min(20, int(args.get("limit", 6))))
        except (TypeError, ValueError):
            return {"ok": False, "error": "limit must be an integer"}
        q = urllib.parse.urlencode({"q": str(args.get("query", "")), "limit": lim})
        return _http_json(base_url, f"/v1/catalog?{q}", "GET", token=token, timeout=60.0)
    if name == "angelo_server_run":
        ops = args.get("operations")
        if not isinstance(ops, list):
            return {"ok": False, "error": "operations must be a list"}
        body = {"program": {"mode": "APPLY", "operations": ops}}
        in_blend = args.get("input_blend") or args.get("blend_path")
        if in_blend:
            body["input_blend"] = str(in_blend)
        if args.get("export_format"):
            body["export_format"] = str(args["export_format"])
        return _http_json(base_url, "/v1/scene-program", "POST", body, token=token, timeout=330.0)
    if name == "angelo_server_submit_job":
        if not args.get("op"):
            return {"ok": False, "error": "Missing required parameter: op"}
        return _http_json(
            base_url, "/v1/jobs", "POST",
            {"op": str(args["op"]), "payload": args.get("payload") or {}},
            token=token, timeout=60.0,
        )
    if name == "angelo_server_job_status":
        if not args.get("job_id"):
            return {"ok": False, "error": "Missing required parameter: job_id"}
        jid = urllib.parse.quote(str(args["job_id"]), safe="")
        return _http_json(base_url, f"/v1/jobs/{jid}", "GET", token=token, timeout=60.0)
    if name == "angelo_server_recook":
        return _http_json(base_url, "/v1/geonodes-recook", "POST", args, token=token, timeout=330.0)
    if name == "angelo_server_session_create":
        return _http_json(base_url, "/v1/sessions", "POST", args, token=token, timeout=150.0)
    if name == "angelo_server_session_chat":
        sid = urllib.parse.quote(str(args.get("session_id") or ""), safe="")
        if not sid or not args.get("prompt"):
            return {"ok": False, "error": "Missing required parameters: session_id and prompt"}
        body = {"prompt": str(args["prompt"])}
        if args.get("model"):
            body["model"] = str(args["model"])
        return _http_json(base_url, f"/v1/sessions/{sid}/chat", "POST", body, token=token, timeout=630.0)
    if name == "angelo_server_session_tool":
        sid = urllib.parse.quote(str(args.get("session_id") or ""), safe="")
        if not sid or not args.get("tool"):
            return {"ok": False, "error": "Missing required parameters: session_id and tool"}
        body = {
            "tool": str(args["tool"]),
            "arguments": args.get("arguments") or {},
            "refresh_preview": bool(args.get("refresh_preview", True)),
        }
        return _http_json(base_url, f"/v1/sessions/{sid}/tool", "POST", body, token=token, timeout=330.0)
    if name == "angelo_server_session_export":
        sid = urllib.parse.quote(str(args.get("session_id") or ""), safe="")
        if not sid:
            return {"ok": False, "error": "Missing required parameter: session_id"}
        body = {}
        if args.get("target"):
            body["target"] = str(args["target"])
        if args.get("export_format"):
            body["export_format"] = str(args["export_format"])
        if args.get("output_path"):
            body["output_path"] = str(args["output_path"])
        if args.get("selection_only"):
            body["selection_only"] = True
        return _http_json(base_url, f"/v1/sessions/{sid}/export", "POST", body, token=token, timeout=330.0)
    if name == "angelo_server_session_close":
        sid = urllib.parse.quote(str(args.get("session_id") or ""), safe="")
        if not sid:
            return {"ok": False, "error": "Missing required parameter: session_id"}
        qs = "?keep_workspace=1" if bool(args.get("keep_workspace", False)) else ""
        return _http_json(base_url, f"/v1/sessions/{sid}{qs}", "DELETE", token=token, timeout=60.0)
    if name == "angelo_server_conform":
        if not isinstance(args.get("timeline"), dict):
            return {"ok": False, "error": "Missing required parameter: timeline"}
        return _http_json(base_url, "/v1/conform", "POST", args, token=token, timeout=330.0)
    if name == "angelo_server_frame_store":
        action = str(args.get("action") or "stats").strip().lower()
        if action == "clear":
            return _http_json(base_url, "/v1/frame-store/clear", "POST", {}, token=token, timeout=60.0)
        return _http_json(base_url, "/v1/frame-store/stats", "GET", token=token, timeout=60.0)
    return {"ok": False, "error": f"Unknown tool: {name}"}


def dispatch_rpc(msg, base_url, token=""):
    if not isinstance(msg, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    is_notif = "id" not in msg
    rid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        asked = params.get("protocolVersion")
        version = asked if asked in MCP_PROTOCOL_VERSIONS else MCP_PROTOCOL_VERSION
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "protocolVersion": version,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "angelo-server-mcp", "version": "3.2.1"},
        }}
    if is_notif or method == "notifications/initialized":
        return None
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        p = msg.get("params")
        if not isinstance(p, dict):
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "Invalid params"}}
        res = handle_tool_call(p.get("name"), p.get("arguments") or {}, base_url, token=token)
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "content": [{"type": "text", "text": json.dumps(res, indent=2)}],
            "isError": not bool(res.get("ok", True)),
        }}
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Headless Angelo Server MCP Bridge")
    ap.add_argument("--url", default=os.environ.get("ANGELO_SERVER_URL", "http://127.0.0.1:8420"))
    ap.add_argument("--token", default=os.environ.get("ANGELO_SERVER_AUTH_TOKEN", ""))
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
            resp = dispatch_rpc(msg, args.url, token=args.token)
        except Exception as exc:
            rid = msg.get("id") if isinstance(msg, dict) else None
            resp = {"jsonrpc": "2.0", "id": rid, "error": {"code": -32603, "message": str(exc)}}
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
