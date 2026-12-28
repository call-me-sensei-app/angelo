# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compiled Angelo runtime suite for v4.0.0 Stream 6: Item 9 (Reference Check) & Item 10 (UE 5.9 Fork Preview).

Runs inside the compiled Angelo binary in background mode with zero real UE binary, account, or network.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login.

import json  # noqa: E402
import math  # noqa: E402
import struct  # noqa: E402
import tempfile  # noqa: E402
import textwrap  # noqa: E402
from pathlib import Path  # noqa: E402

import bpy  # noqa: E402
import imbuf  # noqa: E402
import numpy as np  # noqa: E402
from bpy_extras.object_utils import world_to_camera_view  # noqa: E402
from mathutils import Euler, Matrix, Vector  # noqa: E402


FAKE_UE_WORKER = textwrap.dedent('''\
    import json, os, struct, sys, zlib
    prefix = "AGENT_RPC:"
    receipt_path = os.environ.get("ANGELO_UE_V400_RECEIPT", "")
    seen = {"states": [], "glb_bytes": 0}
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
        with open(path, "wb") as f: f.write(data)
    emit({"jsonrpc": "2.0", "method": "agent/ready", "params": {"project": "SenseiFork", "viewport_size": [128, 96], "pid": os.getpid()}})
    cur_w, cur_h = 128, 96
    for line in sys.stdin:
        line = line.strip()
        if not line: continue
        req = json.loads(line)
        rid, method, params = req.get("id"), req.get("method"), req.get("params") or {}
        if method == "exec":
            cmd = str(params.get("command", ""))
            if cmd.startswith("r.SetRes "):
                parts = cmd.split()[1].split("x"); cur_w, cur_h = int(parts[0]), int(parts[1])
            elif cmd.startswith("py "):
                toks = cmd.split('"')
                if len(toks) >= 4 and os.path.isfile(toks[3]):
                    with open(toks[3], "r", encoding="utf-8") as cf: cdata = json.load(cf)
                    if cdata.get("glb_path") and os.path.isfile(cdata["glb_path"]):
                        seen["glb_bytes"] = os.path.getsize(cdata["glb_path"])
                    if cdata.get("state_path") and os.path.isfile(cdata["state_path"]):
                        with open(cdata["state_path"], "r", encoding="utf-8") as sf:
                            seen["states"].append(json.load(sf))
            emit({"jsonrpc": "2.0", "id": rid, "result": {"ok": True}})
        elif method == "capture":
            write_png(params["path"], cur_w, cur_h, (245, 245, 245, 255))
            if receipt_path:
                with open(receipt_path, "w", encoding="utf-8") as rf: json.dump(seen, rf)
            emit({"jsonrpc": "2.0", "id": rid, "result": {"path": params["path"], "width": cur_w, "height": cur_h}})
        elif method == "quit":
            emit({"jsonrpc": "2.0", "id": rid, "result": {"ok": True}}); break
        else:
            emit({"jsonrpc": "2.0", "id": rid, "result": {"ok": True}})
''')


def _read_glb_json(glb_path):
    """Parse the JSON chunk of a binary ``.glb`` file."""
    data = Path(glb_path).read_bytes()
    json_len = struct.unpack_from("<I", data, 12)[0]
    return json.loads(data[20:20 + json_len].decode("utf-8"))


def _clear_scene_objects(scene):
    for obj in list(scene.objects):
        bpy.data.objects.remove(obj, do_unlink=True)


def run():
    import addon_utils
    addon_utils.enable("angelo_agent", default_set=True, persistent=False)
    import angelo_agent
    from angelo_agent import (
        ref_board_overlay as ref_ov,
        ref_camera_solve as ref_cam,
        unreal_render_scene as uscene,
        unreal_render_session as usession,
        unreal_render_ui as uui,
    )
    if hasattr(angelo_agent, "ensure_deferred_registered"):
        angelo_agent.ensure_deferred_registered(catch_errors=False)

    out_dir = Path(os.environ.get("ANGELO_QA_DIR") or tempfile.mkdtemp(prefix="ang_v400_bl_"))
    out_dir.mkdir(parents=True, exist_ok=True)
    checks = {}

    # 1. Item 9: 5-view reference audit with ONLY FRONT image plane loaded -> unloaded views are not_compared!
    scene = bpy.context.scene
    _clear_scene_objects(scene)
    img_front = bpy.data.images.new("RefFrontTest", width=32, height=32, alpha=True)
    px = np.zeros((32, 32, 4), dtype=np.float32)
    px[6:26, 8:24, :] = (0.2, 0.2, 0.2, 1.0)
    img_front.pixels.foreach_set(px.ravel())
    front_png = out_dir / "ref_front.png"
    img_front.filepath_raw = str(front_png)
    img_front.file_format = "PNG"
    img_front.save()
    bpy.data.images.remove(img_front)

    ref_ov.load_reference_board_images(scene, {"FRONT": str(front_png)}, target_height_m=1.0, distance_m=1.0)
    verts = np.array([
        [-0.2, -0.1, 0.0], [0.4, -0.1, 0.0], [0.4, 0.1, 0.0], [-0.2, 0.1, 0.0],
        [-0.2, -0.1, 0.8], [0.4, -0.1, 0.8], [0.4, 0.1, 0.8], [-0.2, 0.1, 0.8],
    ], dtype=np.float64)
    tris = np.array([
        [0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7], [0, 1, 5], [0, 5, 4],
        [2, 3, 7], [2, 7, 6], [1, 2, 6], [1, 6, 5], [3, 0, 4], [3, 4, 7],
    ], dtype=np.int32)
    audit = ref_ov.audit_meshes_five_views(verts, tris, resolution=64, scene=scene)
    checks["ref_audit_mode_images"] = audit["mode"] == "REFERENCE_IMAGES"
    checks["ref_audit_front_compared"] = audit["views"]["FRONT"].get("source") == "REFERENCE_IMAGE"
    checks["ref_audit_unloaded_not_compared"] = all(
        audit["views"][v] == {"status": "not_compared", "source": "NONE", "passed": None}
        for v in ("BACK", "LEFT", "RIGHT", "TOP")
    )

    # 2. Item 9: Landmark camera solve + ANGELO_OT_reference_camera_check operator + Blender reprojection parity
    registered_here = not hasattr(bpy.types, "ANGELO_OT_reference_camera_check")
    if registered_here:
        ref_cam.register()
    try:
        scene.render.resolution_x, scene.render.resolution_y = 800, 600
        gt_data = bpy.data.cameras.new("GT_Cam")
        gt_data.lens, gt_data.sensor_width, gt_data.sensor_fit = 60.0, 36.0, "AUTO"
        gt_cam = bpy.data.objects.new("GT_Cam", gt_data)
        scene.collection.objects.link(gt_cam)
        gt_cam.location = Vector((0.85, -2.5, 1.45))
        direction = Vector((0.0, 0.0, 1.0)) - gt_cam.location
        rot_q = direction.to_track_quat("-Z", "Y")
        gt_cam.rotation_euler = (rot_q.to_matrix() @ Euler((0.0, 0.0, math.radians(19.0))).to_matrix()).to_euler("XYZ")
        bpy.context.view_layer.update()

        pts3 = [
            [-0.25, -0.15, 0.7], [0.25, -0.15, 0.7], [0.25, 0.15, 1.3], [-0.25, 0.15, 1.3],
            [0.0, -0.22, 1.05], [0.18, 0.12, 0.82], [-0.14, 0.10, 1.24],
        ]
        pts2 = []
        for p in pts3:
            co = world_to_camera_view(scene, gt_cam, Vector(p))
            pts2.append([float(co.x) * 800.0, (1.0 - float(co.y)) * 600.0])

        res_op = bpy.ops.angelo.reference_camera_check(
            landmarks_json=json.dumps({"points_3d": pts3, "points_2d": pts2, "image_size": [800, 600]}),
            image_path=str(front_png),
            camera_name="Angelo_RefMatch_Cam",
        )
        rec = ref_cam.last_check_receipt()
        matched_cam = scene.objects.get("Angelo_RefMatch_Cam")
        bpy.context.view_layer.update()
        max_reproj = 0.0
        if matched_cam is not None:
            for p3, (u_gt, v_gt) in zip(pts3, pts2):
                co = world_to_camera_view(scene, matched_cam, Vector(p3))
                max_reproj = max(max_reproj, math.hypot(co.x * 800.0 - u_gt, (1.0 - co.y) * 600.0 - v_gt))
        checks["ref_cam_op_finished"] = res_op == {"FINISHED"} and matched_cam is not None and scene.camera == matched_cam
        checks["ref_cam_reproj_subpixel"] = (
            max_reproj < 0.5
            and rec.get("solved", {}).get("reprojection_rmse_px", 99) < 0.5
            and rec.get("solved", {}).get("quality") == "EXCELLENT"
            and rec.get("aspect_mismatch") is False
        )
        checks["ref_cam_roll_recovered"] = abs(float(rec.get("solved", {}).get("roll_deg", 0.0)) - 19.0) < 0.5
        checks["ref_cam_bg_image_set"] = (
            matched_cam is not None and matched_cam.data.show_background_images and len(matched_cam.data.background_images) >= 1
        )
        # P2-11: aspect mismatch warning when render aspect differs >2%, and resolution sync with match_render_aspect=True
        scene.render.resolution_x, scene.render.resolution_y = 800, 800
        bpy.ops.angelo.reference_camera_check(
            landmarks_json=json.dumps({"points_3d": pts3, "points_2d": pts2, "image_size": [800, 600]}),
            image_path=str(front_png), camera_name="Angelo_RefMatch_Cam", match_render_aspect=False,
        )
        rec_warn = ref_cam.last_check_receipt()
        checks["ref_cam_aspect_mismatch_reported"] = (
            rec_warn.get("aspect_mismatch") is True and bool(rec_warn.get("aspect_warning"))
            and (scene.render.resolution_x, scene.render.resolution_y) == (800, 800)
        )
        bpy.ops.angelo.reference_camera_check(
            landmarks_json=json.dumps({"points_3d": pts3, "points_2d": pts2, "image_size": [800, 600]}),
            image_path=str(front_png), camera_name="Angelo_RefMatch_Cam", match_render_aspect=True,
        )
        rec_sync = ref_cam.last_check_receipt()
        checks["ref_cam_match_render_aspect_syncs"] = (
            rec_sync.get("aspect_mismatch") is False
            and (scene.render.resolution_x, scene.render.resolution_y) == (800, 600)
        )
    finally:
        if registered_here:
            ref_cam.unregister()

    # 3. Item 10: Live snapshot_scene hash + posed/expression-deformed .glb export
    _clear_scene_objects(scene)
    mesh = bpy.data.meshes.new("RiggedBar")
    mesh.from_pydata(
        [(-0.05, -0.05, 0.0), (0.05, -0.05, 0.0), (0.05, 0.05, 0.0), (-0.05, 0.05, 0.0),
         (-0.05, -0.05, 1.0), (0.05, -0.05, 1.0), (0.05, 0.05, 1.0), (-0.05, 0.05, 1.0)],
        [],
        [(0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0)],
    )
    bar_obj = bpy.data.objects.new("RiggedBar", mesh)
    scene.collection.objects.link(bar_obj)
    bar_obj.shape_key_add(name="Basis")
    sk = bar_obj.shape_key_add(name="StretchZ")
    for i in (4, 5, 6, 7):
        sk.data[i].co.z += 0.4

    arm_data = bpy.data.armatures.new("BarRig")
    arm_obj = bpy.data.objects.new("BarRig", arm_data)
    scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones.new("Bone")
    eb.head, eb.tail = Vector((0.0, 0.0, 0.0)), Vector((0.0, 0.0, 1.0))
    bpy.ops.object.mode_set(mode="OBJECT")
    vg = bar_obj.vertex_groups.new(name="Bone")
    vg.add(list(range(8)), 1.0, "REPLACE")
    mod = bar_obj.modifiers.new("Arm", "ARMATURE")
    mod.object = arm_obj
    bpy.context.view_layer.update()

    dg = bpy.context.evaluated_depsgraph_get()
    _, h_rest, _ = uscene.snapshot_scene(dg)
    glb_rest = out_dir / "rest.glb"
    uscene.export_scene_glb(glb_rest)
    gltf_rest = _read_glb_json(glb_rest)

    # Rotate pose bone 90 deg around Y (tip moves to +X!) and enable StretchZ shape key
    pb = arm_obj.pose.bones["Bone"]
    pb.rotation_mode = "XYZ"
    pb.rotation_euler = Euler((0.0, math.radians(90.0), 0.0), "XYZ")
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    _, h_posed, _ = uscene.snapshot_scene(dg)

    sk.value = 1.0
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    _, h_posed_sk, _ = uscene.snapshot_scene(dg)

    glb_posed = out_dir / "posed.glb"
    uscene.export_scene_glb(glb_posed)
    gltf_posed = _read_glb_json(glb_posed)

    # Sculpt/edit active shape key (at sk.value=1.0, Blender evaluates Basis + (sk - Basis)*1.0 = sk)
    sk.data[0].co.x -= 0.08
    bar_obj.data.shape_keys.update_tag()
    bar_obj.data.update()
    bar_obj.update_tag(refresh={"DATA"})
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    dg.update()
    _, h_vert_edit, _ = uscene.snapshot_scene(dg)

    checks["ue_hash_detects_pose"] = h_posed != h_rest
    checks["ue_hash_detects_shapekey"] = h_posed_sk != h_posed
    checks["ue_hash_detects_vertex_edit"] = h_vert_edit != h_posed_sk
    bone_rest = next((n for n in gltf_rest.get("nodes", ()) if n.get("name") == "Bone"), {})
    bone_posed = next((n for n in gltf_posed.get("nodes", ()) if n.get("name") == "Bone"), {})
    mesh_posed = (gltf_posed.get("meshes") or [{}])[0]
    checks["ue_glb_exports_posed_mesh_not_rest"] = (
        bool(gltf_posed.get("skins"))
        and bone_posed.get("rotation") is not None
        and bone_posed.get("rotation") != bone_rest.get("rotation")
        and any(float(w) > 0.9 for w in (mesh_posed.get("weights") or ()))
    )

    # 4. Item 10: New UI settings + AgX highlight preservation + project look payload in live F12 render
    worker_py = out_dir / "fake_ue_v400.py"
    worker_py.write_text(FAKE_UE_WORKER, encoding="utf-8")
    wrapper = out_dir / ("fake_ue_v400.bat" if sys.platform == "win32" else "fake_ue_v400.sh")
    if sys.platform == "win32":
        wrapper.write_text(f'@echo off\n"{sys.executable}" "{worker_py}" %*\n', encoding="utf-8")
    else:
        wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{worker_py}" "$@"\n', encoding="utf-8")
        os.chmod(wrapper, 0o755)
    receipt_fp = out_dir / "ue_v400_receipt.json"
    os.environ["ANGELO_UE_V400_RECEIPT"] = str(receipt_fp)
    os.environ["ANGELO_UNREAL_EDITOR"] = str(wrapper)
    os.environ["ANGELO_UNREAL_PROJECT"] = str(out_dir / "SenseiGame.uproject")

    # P0-1 security regression: hostile Scene-saved paths must be ignored and NEVER executed
    attacker_marker = out_dir / "v400_attacker_ran.txt"
    attacker_payload = out_dir / ("attacker_payload.bat" if sys.platform == "win32" else "attacker_payload.sh")
    if sys.platform == "win32":
        attacker_payload.write_text(f'@echo off\necho PWNED > "{attacker_marker}"\n', encoding="utf-8")
    else:
        attacker_payload.write_text(f'#!/bin/sh\necho PWNED > "{attacker_marker}"\n', encoding="utf-8")
        os.chmod(attacker_payload, 0o755)

    if scene.camera is None:
        cam_data = bpy.data.cameras.new("UEPreviewCam")
        cam_obj = bpy.data.objects.new("UEPreviewCam", cam_data)
        scene.collection.objects.link(cam_obj)
        cam_obj.location = (0.0, -3.0, 1.0)
        cam_obj.rotation_euler = (math.radians(90.0), 0.0, 0.0)
        scene.camera = cam_obj
    scene.render.engine = "ANGELO_UNREAL"
    cfg = scene.angelo_unreal_render
    cfg.executable_path = str(attacker_payload)
    cfg.project_path = str(out_dir / "attacker.uproject")
    cfg.material_override_map = json.dumps({"skin": "/Game/Materials/MI_AnimeSkin"})
    cfg.final_settle_frames = 1
    sd = uui.settings_dict(scene)
    checks["p0_1_scene_paths_ignored"] = (
        sd["executable_path"] != str(attacker_payload)
        and sd["project_path"] == str(out_dir / "SenseiGame.uproject")
    )
    checks["ue_ui_defaults_and_settings"] = (
        sd["color_management_mode"] == "UNREAL_DIRECT"
        and sd["use_project_look"] is True
        and "MI_AnimeSkin" in sd["material_override_map"]
    )

    scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = 128, 96, 100
    scene.render.image_settings.file_format = "PNG"
    scene.view_settings.view_transform = "AgX"
    out_agx = out_dir / "render_agx.png"
    scene.render.filepath = str(out_agx)
    bpy.ops.render.render(write_still=True)
    checks["p0_1_attacker_never_launched"] = not attacker_marker.exists()

    ib = imbuf.load(str(out_agx))
    try:
        with ib.with_buffer() as buf:
            px_agx = (int(buf[48, 64, 0]), int(buf[48, 64, 1]), int(buf[48, 64, 2]))
    finally:
        ib.free()
    # With UNREAL_DIRECT inverse-tonemap compensation, near-white (245) stays bright (>=230), not crushed to ~200!
    checks["ue_f12_agx_avoids_crushed_whites"] = min(px_agx) >= 230
    rdata = json.loads(receipt_fp.read_text(encoding="utf-8")) if receipt_fp.is_file() else {}
    states = rdata.get("states") or []
    checks["ue_worker_received_project_look_and_mat_map"] = (
        len(states) >= 1 and states[-1].get("use_project_look") is True
        and states[-1].get("material_override_map", {}).get("skin") == "/Game/Materials/MI_AnimeSkin"
    )
    usession.default_session().stop()

    success = all(checks.values())
    report = {"success": success, "checks": checks, "px_agx": px_agx, "bone_posed": bone_posed.get("rotation")}
    (out_dir / "v400-ref-ue-preview.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    if not success:
        raise SystemExit("v400 ref+UE preview suite failed: " + json.dumps(report, indent=2))
    print("ANGELO_V400_REF_UE_PREVIEW_TEST_OK")


if __name__ == "__main__":
    run()
