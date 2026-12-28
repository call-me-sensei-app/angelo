# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Blender 5.3 background suite for warm headless angelo-server end-to-end HTTP execution."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import base64
import json
from pathlib import Path
import tempfile
import threading
import traceback
import urllib.error
import urllib.request

import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-server-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "angelo-server.json"

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/angelo"))

import angelo_server  # noqa: E402
from angelo_agent.server_agent import HeadlessSessionManager, SharedCodexRuntime  # noqa: E402
from angelo_agent.server_pool import ServerWorkerPool  # noqa: E402


def _write_e2e_standin_codex(path):
    """Stand-in codex app-server executing real blockout scene creation + 4-pass render on Blender 5.3."""
    script = """import base64
import json, sys
threads = 0
turns = 0
for raw in sys.stdin:
    raw = raw.strip()
    if not raw:
        continue
    msg = json.loads(raw)
    if "id" not in msg:
        continue
    method = msg.get("method")
    params = msg.get("params") or {}
    if method == "initialize":
        sys.stdout.write(json.dumps({"id": msg["id"], "result": {"userAgent": "codex_cli_rs/0.177.3 (e2e)"}}) + "\\n")
        sys.stdout.flush()
    elif method == "thread/start":
        threads += 1
        sys.stdout.write(json.dumps({"id": msg["id"], "result": {"thread": {"id": f"e2e-thr-{threads}"}}}) + "\\n")
        sys.stdout.flush()
    elif method == "turn/start":
        turns += 1
        tid = params.get("threadId")
        turn_id = f"e2e-turn-{turns}"
        sys.stdout.write(json.dumps({"id": msg["id"], "result": {"turn": {"id": turn_id, "status": "inProgress"}}}) + "\\n")
        sys.stdout.flush()
        calls = [
            ("angelo_scene_program", {
                "operations": [
                    {"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "alias": "tower", "name": "AgentBlockoutTower"}},
                    {"kind": "create_primitive", "target": None, "parameters": {"primitive": "PLANE", "alias": "ground", "name": "AgentBlockoutGround"}},
                ],
            }),
            ("angelo_blockout_video", {
                "preset": "VIDEO_GEN_4PASS",
                "engine": "CYCLES",
                "cycles_device": "CPU",
                "width": 64,
                "height": 64,
                "frame_start": 1,
                "frame_end": 1,
                "cycles_samples": 1,
                "export_mp4": False,
            }),
        ]
        for idx, (tool_name, tool_args) in enumerate(calls, 1):
            cid = f"e2e-call-{turns}-{idx}"
            sys.stdout.write(json.dumps({
                "id": cid,
                "method": "item/tool/call",
                "params": {"threadId": tid, "turnId": turn_id, "callId": cid, "tool": tool_name, "arguments": tool_args},
            }) + "\\n")
            sys.stdout.flush()
            for rline in sys.stdin:
                rmsg = json.loads(rline)
                if rmsg.get("id") == cid:
                    break
        reply = "Created AgentBlockoutTower and AgentBlockoutGround and rendered 4-pass blockout guide."
        sys.stdout.write(json.dumps({"method": "item/agentMessage/delta", "params": {"threadId": tid, "turnId": turn_id, "delta": reply}}) + "\\n")
        sys.stdout.write(json.dumps({"method": "item/completed", "params": {"threadId": tid, "turnId": turn_id, "item": {"type": "agentMessage", "id": f"m-{turns}", "text": reply}}}) + "\\n")
        sys.stdout.write(json.dumps({"method": "turn/completed", "params": {"threadId": tid, "turnId": turn_id, "turn": {"id": turn_id, "status": "completed", "error": None}}}) + "\\n")
        sys.stdout.flush()
    else:
        sys.stdout.write(json.dumps({"id": msg["id"], "result": {}}) + "\\n")
        sys.stdout.flush()
"""
    path.write_text(script, encoding="utf-8")
    return [sys.executable, "-u", str(path)]


def _http_get(url):
    with urllib.request.urlopen(url, timeout=15) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _http_post(url, payload):
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        return err.code, json.loads(err.read().decode("utf-8"))


def main():
    checks = {}
    details = {}
    pool = None
    sessions = None
    httpd = None
    try:
        jobs_root = Path(tempfile.mkdtemp(prefix="angelo-srv-e2e-"))
        pool = ServerWorkerPool(
            binary=bpy.app.binary_path,
            workers=1,
            workspace_root=jobs_root,
            ready_timeout=90.0,
            job_timeout=90.0,
        )
        health = pool.start()
        checks["pool_started"] = health["status"] == "ready" and health["workers_alive"] == 1
        mem_budget = (health.get("capabilities") or {}).get("memory_budget") or {}
        checks["stateless_ram_budget"] = (
            mem_budget.get("undo_steps") == 2
            and mem_budget.get("undo_memory_mb") == 64
            and mem_budget.get("memory_cache_mb") == 256
            and health.get("total_rss_mb", 0.0) > 0.0
        )

        standin_cmd = _write_e2e_standin_codex(jobs_root / "standin_codex.py")
        codex_rt = SharedCodexRuntime(command_override=standin_cmd, idle_seconds=60.0)
        sessions = HeadlessSessionManager(
            binary=bpy.app.binary_path,
            workspace_root=jobs_root,
            codex_runtime=codex_rt,
            allow_agent=True,
            ready_timeout=90.0,
            job_timeout=90.0,
        )

        httpd = angelo_server.AngeloHTTPServer(("127.0.0.1", 0), pool, mode="both", sessions=sessions)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{httpd.server_address[1]}"

        st_h, body_h = _http_get(f"{base}/health")
        st_c, body_c = _http_get(f"{base}/capabilities")
        checks["http_health_and_caps"] = (
            st_h == 200 and st_c == 200
            and body_h["workers_alive"] == 1
            and "/v1/blockout-render" in body_c["routes"]
        )

        # Job 1: scene_program creating a unique object and exporting .glb
        st1, r1 = _http_post(f"{base}/v1/scene-program", {
            "program": {
                "operations": [{
                    "kind": "create_primitive",
                    "target": None,
                    "parameters": {"primitive": "CUBE", "alias": "box", "name": "UniqueJobOneObj"},
                }],
            },
            "export_format": "GLB",
        })
        details["scene_program_res"] = r1
        checks["scene_program_ok"] = (
            st1 == 200 and r1["ok"]
            and any(o["name"] == "UniqueJobOneObj" for o in r1["result"]["scene_objects"])
            and Path(r1["result"]["exported_path"]).is_file()
        )

        # Job 2: stateless isolation — UniqueJobOneObj from Job 1 MUST NOT exist in Job 2!
        st2, r2 = _http_post(f"{base}/v1/scene-program", {
            "program": {
                "operations": [{
                    "kind": "create_primitive",
                    "target": None,
                    "parameters": {"primitive": "UV_SPHERE", "alias": "sph", "name": "JobTwoSphere"},
                }],
            },
        })
        names2 = {o["name"] for o in r2["result"]["scene_objects"]} if r2.get("ok") else set()
        checks["stateless_scene_reset"] = (
            st2 == 200 and r2["ok"]
            and "JobTwoSphere" in names2
            and "UniqueJobOneObj" not in names2
        )
        # Verify real Blender preferences survived _reset_scene across consecutive jobs!
        st_cap2, cap2 = _http_get(f"{base}/capabilities")
        post_budget = ((cap2.get("pool") or {}).get("capabilities") or {}).get("memory_budget") or {}
        # Also query live capabilities from the worker itself via ping/health
        ping_ans = pool.submit("capabilities", {})
        live_budget = ((ping_ans.get("result") or {}).get("memory_budget") or {}) if ping_ans.get("ok") else {}
        checks["ram_budget_persists_after_reset"] = (
            st_cap2 == 200
            and live_budget.get("undo_steps") == 2
            and live_budget.get("undo_memory_mb") == 64
            and live_budget.get("memory_cache_mb") == 256
        )

        # Job 3: inline cloth_sim over HTTP (quad patch + collider)
        nx, ny = 7, 7
        verts = [[(x / (nx - 1) - 0.5) * 0.8, (y / (ny - 1) - 0.5) * 0.8, 0.8]
                 for y in range(ny) for x in range(nx)]
        faces = [[y * nx + x, y * nx + x + 1, (y + 1) * nx + x + 1, (y + 1) * nx + x]
                 for y in range(ny - 1) for x in range(nx - 1)]
        pins = [y * nx + 0 for y in range(ny)]
        st3, r3 = _http_post(f"{base}/v1/cloth-sim", {
            "cloth_mesh": {"name": "HttpCloth", "vertices": verts, "faces": faces, "pin_indices": pins},
            "fabric_preset": "SILK_CHIFFON",
            "frames": 4,
            "substeps": 3,
            "return_vertices": True,
        })
        details["cloth_sim_elapsed_ms"] = r3.get("elapsed_ms")
        details["cloth_sim_res"] = {k: v for k, v in r3.items() if k != "result"} | (
            {"result_keys": sorted(r3["result"].keys()), "z_last": r3["result"]["vertices"][-1][2]}
            if isinstance(r3.get("result"), dict) and "vertices" in r3["result"] else {"result": r3.get("result")}
        )
        checks["http_cloth_sim_ok"] = (
            st3 == 200 and r3["ok"]
            and r3["result"]["frames"] == 4
            and len(r3["result"]["vertices"]) == nx * ny
            and r3["result"]["vertices"][-1][2] < 0.79  # unpinned corner drooped under gravity
        )

        # Job 4: blockout_render over HTTP
        st4, r4 = _http_post(f"{base}/v1/blockout-render", {
            "blend_b64": "",
            "preset": "VIDEO_GEN_4PASS",
            "engine": "CYCLES",
            "cycles_device": "CPU",
            "width": 64,
            "height": 64,
            "frame_start": 1,
            "frame_end": 1,
            "cycles_samples": 1,
            "export_mp4": False,
        })
        # Empty scene renders clean manifest too!
        checks["http_blockout_render_ok"] = (
            st4 == 200 and r4["ok"] and r4["result"]["cycles_device"] == "CPU"
            and Path(r4["result"]["manifest_path"]).is_file()
        )

        # Job 5: path traversal escape MUST fail closed with 422
        st5, r5 = _http_post(f"{base}/v1/scene-program", {
            "program": {
                "operations": [{
                    "kind": "create_primitive",
                    "target": None,
                    "parameters": {"primitive": "CUBE", "alias": "c", "name": "EscCube"},
                }],
            },
            "export_format": "GLB",
            "output_path": "../../evil_escape.glb",
        })
        checks["path_escape_refused"] = st5 == 422 and not r5["ok"]

        # Job 6: /v1/mesh-to-hair over HTTP (sculpted hair dome over scalp sphere -> native CURVES + .usdc export)
        import math as _m
        s_verts, s_faces = [[0.0, 0.0, 0.32]], []
        h_verts, h_faces = [[0.0, 0.0, 0.35]], []
        nl, nn = 8, 12
        for i in range(1, nl):
            phi = _m.pi * (i / float(nl))
            for j in range(nn):
                th = 2.0 * _m.pi * (j / float(nn))
                s_verts.append([0.10 * _m.sin(phi) * _m.cos(th), 0.10 * _m.sin(phi) * _m.sin(th), 0.22 + 0.10 * _m.cos(phi)])
        for i in range(1, nl):
            phi = 0.72 * _m.pi * (i / float(nl - 1))
            for j in range(nn):
                th = 2.0 * _m.pi * (j / float(nn))
                h_verts.append([0.125 * _m.sin(phi) * _m.cos(th), 0.125 * _m.sin(phi) * _m.sin(th), 0.23 + 0.12 * _m.cos(phi)])
        for j in range(nn):
            jn = (j + 1) % nn
            s_faces.append([0, 1 + j, 1 + jn])
            h_faces.append([0, 1 + j, 1 + jn])
        for i in range(nl - 2):
            r0, r1 = 1 + i * nn, 1 + (i + 1) * nn
            for j in range(nn):
                jn = (j + 1) % nn
                s_faces.append([r0 + j, r1 + j, r1 + jn, r0 + jn])
                h_faces.append([r0 + j, r1 + j, r1 + jn, r0 + jn])
        st6, r6 = _http_post(f"{base}/v1/mesh-to-hair", {
            "hair_mesh": {"name": "HttpHairShell", "vertices": h_verts, "faces": h_faces},
            "scalp_mesh": {"name": "HttpScalp", "vertices": s_verts, "faces": s_faces},
            "output_mode": "CURVES",
            "chroma_key_mode": "OFF",
            "strand_count": 48,
            "child_multiplier": 4,
            "export_format": "USDC",
            "groom_name": "HttpHairCurves",
        })
        details["mesh_to_hair_res"] = r6
        checks["http_mesh_to_hair_ok"] = (
            st6 == 200 and r6["ok"]
            and r6["result"]["mesh_to_hair"]["guide_strands"] == 48
            and r6["result"]["mesh_to_hair"]["effective_strands"] == 192
            and Path(r6["result"]["exported_path"]).is_file()
            and Path(r6["result"]["exported_path"]).stat().st_size > 500
        )

        # Job 7: verify stateless reset purged hair_curves after Job 6
        st7, r7 = _http_post(f"{base}/v1/scene-program", {
            "program": {
                "operations": [{
                    "kind": "create_primitive",
                    "target": None,
                    "parameters": {"primitive": "CUBE", "alias": "c", "name": "PostHairCube"},
                }],
            },
        })
        names7 = {o["name"] for o in r7["result"]["scene_objects"]} if r7.get("ok") else set()
        checks["post_hair_stateless_reset"] = (
            st7 == 200 and r7["ok"]
            and "PostHairCube" in names7
            and "HttpHairCurves" not in names7
        )

        # Job 8: Real stateful session (agent=true, preview=true) creating blockout + live Three.js GLB preview
        st_sc, r_sc = _http_post(f"{base}/v1/sessions", {"agent": True, "preview": True})
        sid = (r_sc.get("session") or {}).get("session_id", "")
        prev_url = (r_sc.get("session") or {}).get("preview_url", "")
        checks["stateful_session_created"] = (
            st_sc == 201 and r_sc["ok"] and bool(sid) and prev_url.startswith("/v1/preview/")
            and not codex_rt.running  # Codex stays 0 MB RAM until first chat turn
        )

        # Run direct no-agent tool on the same session first
        st_dt, r_dt = _http_post(f"{base}/v1/sessions/{sid}/tool", {
            "tool": "angelo_scene_program",
            "arguments": {"operations": [{"kind": "create_primitive", "target": None, "parameters": {"primitive": "CUBE", "alias": "base", "name": "DirectSessionCube"}}]},
        })
        checks["stateful_direct_tool_ok"] = st_dt == 200 and r_dt["ok"] and not codex_rt.running

        # Verify angelo_view and angelo_scene_program post.preview return PNG pictures in stateful sessions
        has_gpu_view = "BLENDER_EEVEE" in ((health.get("capabilities") or {}).get("render_engines") or ())
        view_shading = "SOLID" if has_gpu_view else "RENDERED"
        view_list = ["ISO"] if has_gpu_view else ["SCENE_CAMERA"]
        if not has_gpu_view:
            _http_post(f"{base}/v1/sessions/{sid}/tool", {
                "tool": "angelo_scene_program",
                "arguments": {"operations": [{"kind": "create_camera", "target": None, "parameters": {"name": "E2ECam", "location": [4.0, -4.0, 3.0], "look_at": [0.0, 0.0, 0.0], "set_active": True}}]},
            })
        st_vw, r_vw = _http_post(f"{base}/v1/sessions/{sid}/tool", {
            "tool": "angelo_view",
            "arguments": {"views": view_list, "shading": view_shading, "resolution": 256},
        })
        vw_imgs = ((r_vw.get("result") or {}).get("images_b64") or []) if isinstance(r_vw, dict) else []
        checks["stateful_angelo_view_png_ok"] = (
            st_vw == 200 and bool(r_vw.get("ok")) and len(vw_imgs) == 1
            and base64.b64decode(vw_imgs[0]).startswith(b"\x89PNG\r\n\x1a\n")
        )
        if not checks["stateful_angelo_view_png_ok"]:
            details["stateful_angelo_view_res"] = {"status": st_vw, "error": r_vw.get("error") if isinstance(r_vw, dict) else r_vw}

        st_pp, r_pp = _http_post(f"{base}/v1/sessions/{sid}/tool", {
            "tool": "angelo_scene_program",
            "arguments": {
                "operations": [{
                    "kind": "create_primitive",
                    "target": None,
                    "parameters": {"primitive": "UV_SPHERE", "alias": "post_ball", "name": "PostPreviewSphere"},
                }],
                "post": {
                    "preview": {
                        "views": view_list,
                        "shading": view_shading,
                        "resolution": 768 if has_gpu_view else 256,
                        "attach": "small",
                    },
                },
            },
        })
        pp_imgs = ((r_pp.get("result") or {}).get("images_b64") or []) if isinstance(r_pp, dict) else []
        checks["stateful_post_preview_png_ok"] = (
            st_pp == 200 and bool(r_pp.get("ok")) and len(pp_imgs) == 1
            and base64.b64decode(pp_imgs[0]).startswith(b"\x89PNG\r\n\x1a\n")
        )
        if not checks["stateful_post_preview_png_ok"]:
            details["stateful_post_preview_res"] = {"status": st_pp, "error": r_pp.get("error") if isinstance(r_pp, dict) else r_pp}

        # Verify stateless /v1/scene-program with post.preview also returns its PNG picture cleanly
        stateless_ops = [{
            "kind": "create_primitive",
            "target": None,
            "parameters": {"primitive": "CUBE", "alias": "stateless_box", "name": "StatelessPostCube"},
        }]
        if not has_gpu_view:
            stateless_ops.append({
                "kind": "create_camera",
                "target": None,
                "parameters": {"name": "StatelessCam", "location": [4.0, -4.0, 3.0], "look_at": [0.0, 0.0, 0.0], "set_active": True},
            })
        st_sp, r_sp = _http_post(f"{base}/v1/scene-program", {
            "program": {
                "operations": stateless_ops,
                "post": {
                    "preview": {
                        "views": view_list,
                        "shading": view_shading,
                        "resolution": 256,
                        "attach": "small",
                    },
                },
            },
        })
        sp_imgs = ((r_sp.get("result") or {}).get("images_b64") or []) if isinstance(r_sp, dict) else []
        checks["stateless_post_preview_png_ok"] = (
            st_sp == 200 and bool(r_sp.get("ok")) and len(sp_imgs) == 1
            and base64.b64decode(sp_imgs[0]).startswith(b"\x89PNG\r\n\x1a\n")
        )
        if not checks["stateless_post_preview_png_ok"]:
            details["stateless_post_preview_res"] = {"status": st_sp, "error": r_sp.get("error") if isinstance(r_sp, dict) else r_sp}

        # Now run Codex agentic chat turn to add blockout buildings + render 4-pass blockout guide
        st_ch, r_ch = _http_post(f"{base}/v1/sessions/{sid}/chat", {
            "prompt": "Create a blockout scene and render 4-pass video guide",
        })
        details["agent_chat_res"] = r_ch
        st_ss, r_ss = _http_get(f"{base}/v1/sessions/{sid}")
        scene_names = {o["name"] for o in (r_ss.get("scene") or {}).get("objects", [])}
        checks["stateful_agent_blockout_ok"] = (
            st_ch == 200 and r_ch["ok"]
            and len(r_ch.get("tool_calls", [])) == 2
            and all(tc["ok"] for tc in r_ch["tool_calls"])
            and "DirectSessionCube" in scene_names
            and "AgentBlockoutTower" in scene_names
            and "AgentBlockoutGround" in scene_names
        )

        # Verify live Three.js browser preview serves real GLB & report.json
        with urllib.request.urlopen(f"{base}{prev_url}scene.glb", timeout=15) as gresp:
            glb_bytes = gresp.read()
        with urllib.request.urlopen(f"{base}{prev_url}report.json", timeout=15) as rresp:
            prev_rep = json.loads(rresp.read().decode("utf-8"))
        checks["stateful_live_preview_glb_ok"] = (
            glb_bytes.startswith(b"glTF") and len(glb_bytes) > 200 and prev_rep.get("status") == "ok"
        )

        # Close session cleanly via DELETE
        del_req = urllib.request.Request(f"{base}/v1/sessions/{sid}", method="DELETE")
        with urllib.request.urlopen(del_req, timeout=15) as dresp:
            del_body = json.loads(dresp.read().decode("utf-8"))
        checks["stateful_session_closed"] = dresp.status == 200 and del_body.get("closed") is True

        success = all(checks.values())
    except Exception:
        details["traceback"] = traceback.format_exc()
        success = False
    finally:
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        if sessions is not None:
            sessions.close()
        if pool is not None:
            pool.close()

    REPORT.write_text(json.dumps({"success": success, "checks": checks, "details": details}, indent=2))
    print("ANGELO_SERVER CHECKS:", json.dumps(checks, indent=2))
    if not success:
        print("ANGELO_SERVER DETAILS:", json.dumps(details, indent=2))
        sys.exit(1)
    print("ANGELO_ANGELO_SERVER_TEST_OK")


if __name__ == "__main__":
    main()
