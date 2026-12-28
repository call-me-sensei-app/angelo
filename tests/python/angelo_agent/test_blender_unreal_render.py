# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compiled Angelo runtime suite for the Unreal 5.9 RenderEngine (``ANGELO_UNREAL``).

Runs in background mode inside the compiled Angelo binary against a real subprocess stand-in
implementing ``call-me-sensei-app/unreal-engine``'s ``-AgentEditor -AgentEditorCLI`` JSON-RPC 2.0
contract (no real Unreal install, account, or network required).

Verifies:
* ``ANGELO_UNREAL`` registers cleanly and appears in ``render_engines.choices(scene)`` and
  ``render_engines.every_label()`` as ``Unreal 5.9`` (untranslated).
* ``render_engines.apply(scene, "ANGELO_UNREAL")`` switches the active scene engine.
* ``bpy.ops.render.render(write_still=True)`` exports a real ``.glb`` via Blender's glTF exporter,
  streams camera/light/world deltas over JSON-RPC stdin/stdout, receives the rendered PNG, decodes
  it to linear float32 RGBA, writes it into ``Render Result`` and the output PNG, and matches the
  expected pixel colour.
* ``bpy.ops.angelo.unreal_render_stop()`` shuts down the worker cleanly with no orphaned process.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json  # noqa: E402
import tempfile  # noqa: E402
import textwrap  # noqa: E402
from pathlib import Path  # noqa: E402

import bpy  # noqa: E402
import imbuf  # noqa: E402


FAKE_WORKER = textwrap.dedent('''\
    import json, os, struct, sys, zlib
    prefix = "AGENT_RPC:"
    receipt_path = os.environ.get("ANGELO_UE_TEST_RECEIPT", "")
    seen = {"args": sys.argv[1:], "methods": [], "glb_bytes": 0, "camera": None}
    def emit(obj):
        sys.stdout.write(prefix + json.dumps(obj, separators=(",", ":")) + "\\n")
        sys.stdout.flush()
    def write_png(path, w, h, rgba):
        row = bytes([0] + list(rgba) * w)
        raw = row * h
        def chunk(t, p):
            return struct.pack(">I", len(p)) + t + p + struct.pack(">I", zlib.crc32(t + p) & 0xFFFFFFFF)
        ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
        data = b"\\x89PNG\\r\\n\\x1a\\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
        with open(path, "wb") as f:
            f.write(data)
    emit({"jsonrpc": "2.0", "method": "agent/ready", "params": {"project": "AngeloRenderHost", "viewport_size": [160, 90], "pid": os.getpid()}})
    cur_w, cur_h = 160, 90
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req = json.loads(line)
        rid, method, params = req.get("id"), req.get("method"), req.get("params") or {}
        seen["methods"].append(method)
        if method == "exec":
            cmd = str(params.get("command", ""))
            if cmd.startswith("r.SetRes "):
                parts = cmd.split()[1].split("x")
                cur_w, cur_h = int(parts[0]), int(parts[1])
            elif cmd.startswith("py "):
                # Inspect the JSON command file to verify Angelo exported a real non-empty .glb.
                tokens = cmd.split('"')
                if len(tokens) >= 4 and os.path.isfile(tokens[3]):
                    with open(tokens[3], "r", encoding="utf-8") as cf:
                        cdata = json.load(cf)
                    glb = cdata.get("glb_path", "")
                    if glb and os.path.isfile(glb):
                        seen["glb_bytes"] = os.path.getsize(glb)
            emit({"jsonrpc": "2.0", "id": rid, "result": {"ok": True}})
        elif method == "set_camera":
            seen["camera"] = params
            emit({"jsonrpc": "2.0", "id": rid, "result": {"ok": True}})
        elif method == "set_view_mode":
            emit({"jsonrpc": "2.0", "id": rid, "result": {"ok": True}})
        elif method == "capture":
            write_png(params["path"], cur_w, cur_h, (204, 77, 26, 255))
            if receipt_path:
                with open(receipt_path, "w", encoding="utf-8") as rf:
                    json.dump(seen, rf)
            emit({"jsonrpc": "2.0", "id": rid, "result": {"path": params["path"], "width": cur_w, "height": cur_h, "non_black_ratio": 1.0}})
        elif method == "quit":
            emit({"jsonrpc": "2.0", "id": rid, "result": {"ok": True}})
            break
        else:
            emit({"jsonrpc": "2.0", "id": rid, "result": {"ok": True}})
''')


def run():
    import addon_utils
    addon_utils.enable("angelo_agent", default_set=True, persistent=False)
    import angelo_agent
    from angelo_agent import render_engines, unreal_render_session as usession, unreal_render_ui as uui

    if hasattr(angelo_agent, "ensure_deferred_registered"):
        angelo_agent.ensure_deferred_registered(catch_errors=False)

    out_dir = Path(os.environ.get("ANGELO_QA_DIR") or tempfile.mkdtemp(prefix="ang_ue_bl_"))
    out_dir.mkdir(parents=True, exist_ok=True)
    worker_py = out_dir / "fake_ue_worker.py"
    worker_py.write_text(FAKE_WORKER, encoding="utf-8")
    wrapper = out_dir / ("fake_ue_worker.bat" if sys.platform == "win32" else "fake_ue_worker.sh")
    py_exe = sys.executable
    if sys.platform == "win32":
        wrapper.write_text(f'@echo off\n"{py_exe}" "{worker_py}" %*\n', encoding="utf-8")
    else:
        wrapper.write_text(f'#!/bin/sh\nexec "{py_exe}" "{worker_py}" "$@"\n', encoding="utf-8")
        os.chmod(wrapper, 0o755)

    worker_receipt = out_dir / "worker-receipt.json"
    os.environ["ANGELO_UE_TEST_RECEIPT"] = str(worker_receipt)
    os.environ["ANGELO_UNREAL_EDITOR"] = str(wrapper)

    # P0-1 security regression: hostile Scene-saved executable_path/project_path must be ignored and NEVER launched!
    attacker_marker = out_dir / "attacker_ran.txt"
    attacker_payload = out_dir / ("attacker_payload.bat" if sys.platform == "win32" else "attacker_payload.sh")
    if sys.platform == "win32":
        attacker_payload.write_text(f'@echo off\necho PWNED > "{attacker_marker}"\n', encoding="utf-8")
    else:
        attacker_payload.write_text(f'#!/bin/sh\necho PWNED > "{attacker_marker}"\n', encoding="utf-8")
        os.chmod(attacker_payload, 0o755)

    scene = bpy.context.scene
    checks = {}
    checks["engine_registered"] = "ANGELO_UNREAL" in render_engines.engine_ids()
    rows = render_engines.choices(scene)
    unreal_row = next((r for r in rows if r["value"] == "engine:ANGELO_UNREAL"), None)
    checks["switcher_lists_unreal_untranslated"] = (
        unreal_row is not None
        and unreal_row["label"] == "Unreal 5.9"
        and unreal_row.get("translate") is False
    )
    checks["every_label_includes_unreal"] = "Unreal 5.9" in render_engines.every_label()

    applied_engine, _preset, _line = render_engines.apply(scene, "ANGELO_UNREAL")
    checks["apply_sets_scene_engine"] = applied_engine == "ANGELO_UNREAL" and scene.render.engine == "ANGELO_UNREAL"

    required_panels = (
        "RENDER_PT_format",
        "RENDER_PT_color_management",
        "DATA_PT_light",
        "EEVEE_MATERIAL_PT_context_material",
        "EEVEE_MATERIAL_PT_surface",
        "EEVEE_WORLD_PT_surface",
    )
    checks["compat_panels_enabled"] = all(
        "ANGELO_UNREAL" in getattr(getattr(bpy.types, pname, None), "COMPAT_ENGINES", set())
        for pname in required_panels
    )

    cfg = scene.angelo_unreal_render
    cfg.executable_path = str(attacker_payload)
    cfg.project_path = str(out_dir / "attacker.uproject")
    sd_check = uui.settings_dict(scene)
    checks["p0_1_scene_paths_ignored"] = (
        sd_check["executable_path"] != str(attacker_payload)
        and sd_check["project_path"] != str(out_dir / "attacker.uproject")
    )
    cfg.final_settle_frames = 2
    cfg.quality_mode = "LUMEN_REALTIME"
    scene.render.resolution_x = 160
    scene.render.resolution_y = 90
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.view_settings.view_transform = "Standard"
    out_png = out_dir / "rendered.png"
    scene.render.filepath = str(out_png)

    bpy.ops.render.render(write_still=True)
    checks["p0_1_attacker_never_launched"] = not attacker_marker.exists()
    checks["output_png_written"] = out_png.is_file() and out_png.stat().st_size > 100

    ib = imbuf.load(str(out_png))
    try:
        checks["output_dimensions_match"] = tuple(ib.size) == (160, 90)
        with ib.with_buffer() as buf:
            # Verify the sRGB (204, 77, 26) colour round-tripped through Blender's linear RenderPass cleanly.
            px = (int(buf[45, 80, 0]), int(buf[45, 80, 1]), int(buf[45, 80, 2]))
            checks["pixel_color_roundtrip"] = (
                abs(px[0] - 204) <= 6 and abs(px[1] - 77) <= 6 and abs(px[2] - 26) <= 6
            )
    finally:
        ib.free()

    wdata = json.loads(worker_receipt.read_text(encoding="utf-8")) if worker_receipt.is_file() else {}
    checks["worker_received_real_glb"] = int(wdata.get("glb_bytes", 0)) > 100
    checks["worker_received_camera"] = isinstance(wdata.get("camera"), dict) and len(wdata["camera"].get("location", ())) == 3
    checks["worker_running_before_stop"] = usession.default_session().is_running()

    bpy.ops.angelo.unreal_render_stop()
    checks["worker_stopped_cleanly"] = not usession.default_session().is_running()

    success = all(checks.values())
    report = {"success": success, "checks": checks, "pixel": px, "glb_bytes": wdata.get("glb_bytes", 0)}
    (out_dir / "unreal-render.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    if not success:
        raise SystemExit("Unreal render suite failed: " + json.dumps(report, indent=2))
    print("ANGELO_UNREAL_RENDER_TEST_OK")


if __name__ == "__main__":
    run()
