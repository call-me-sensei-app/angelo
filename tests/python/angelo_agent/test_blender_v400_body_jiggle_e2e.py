# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless Blender 5.3.1 E2E suite for v4.0.0 Body Jiggle Studio."""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
import math
from pathlib import Path
import tempfile
import traceback

import addon_utils
import bpy
import numpy as np
from mathutils import Vector

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-body-jiggle-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "body-jiggle-e2e.json"

from angelo_agent import (  # noqa: E402
    agent_catalog_readonly,
    flesh_body,
    native_programs,
    node_graph_check,
    scene_queries,
    scene_settings,
    tool_specs,
    ui,
    v330_live_gn_registry,
    vrm_gather,
)
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from angelo_agent.studios.body_jiggle import (  # noqa: E402
    export as bj_export,
    ops as bj_ops,
    sample as bj_sample,
    spec as bj_spec,
)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append({"name": name, "passed": bool(cond), "detail": str(detail)})
    if not cond:
        raise AssertionError(f"CHECK FAILED: {name}: {detail}")


def _snapshot_weights(obj):
    """Capture exact {vert_idx: {vgroup_name: weight}} map before Body Jiggle touches anything."""
    names = {g.index: g.name for g in obj.vertex_groups}
    snap = {}
    for v in obj.data.vertices:
        row = {names[g.group]: round(float(g.weight), 6) for g in v.groups if g.group in names and g.weight > 1e-7}
        snap[v.index] = row
    return snap


def _eval_verts_world(obj):
    dg = bpy.context.evaluated_depsgraph_get()
    eo = obj.evaluated_get(dg)
    me = eo.to_mesh()
    try:
        n = len(me.vertices)
        co = np.empty(n * 3, dtype=np.float64)
        me.vertices.foreach_get("co", co)
        co = co.reshape((n, 3))
        mw = np.array(eo.matrix_world, dtype=np.float64)
        return co @ mw[:3, :3].T + mw[:3, 3]
    finally:
        eo.to_mesh_clear()


def _build_humanoid_scene(add_existing_breast_bones=False, nla_only=False):
    """Create a realistic synthetic animated humanoid mesh + fitted shirt + rig."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps = 24
    scene.frame_start = 1
    scene.frame_end = 24
    scene.frame_set(1)

    # 1. Build Armature
    arm_data = bpy.data.armatures.new("HeroRigData")
    arm_obj = bpy.data.objects.new("HeroRig", arm_data)
    scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones

    def _add_bone(name, head, tail, parent=None, deform=True):
        b = eb.new(name)
        b.head = Vector(head)
        b.tail = Vector(tail)
        b.use_deform = deform
        if parent:
            b.parent = eb[parent]
        return b

    _add_bone("Hips", (0, 0, 0.90), (0, 0, 1.05))
    _add_bone("Spine", (0, 0, 1.05), (0, 0, 1.18), "Hips")
    _add_bone("Chest", (0, 0, 1.18), (0, 0, 1.38), "Spine")
    _add_bone("Neck", (0, 0, 1.38), (0, 0, 1.48), "Chest")
    _add_bone("Head", (0, 0, 1.48), (0, 0, 1.66), "Neck")
    _add_bone("Shoulder.L", (0.05, 0, 1.36), (0.16, 0, 1.36), "Chest")
    _add_bone("UpperArm.L", (0.16, 0, 1.36), (0.38, 0, 1.34), "Shoulder.L")
    _add_bone("LowerArm.L", (0.38, 0, 1.34), (0.58, 0, 1.32), "UpperArm.L")
    _add_bone("Hand.L", (0.58, 0, 1.32), (0.68, 0, 1.32), "LowerArm.L")
    _add_bone("Shoulder.R", (-0.05, 0, 1.36), (-0.16, 0, 1.36), "Chest")
    _add_bone("UpperArm.R", (-0.16, 0, 1.36), (-0.38, 0, 1.34), "Shoulder.R")
    _add_bone("LowerArm.R", (-0.38, 0, 1.34), (-0.58, 0, 1.32), "UpperArm.R")
    _add_bone("Hand.R", (-0.58, 0, 1.32), (-0.68, 0, 1.32), "LowerArm.R")
    _add_bone("UpperLeg.L", (0.09, 0, 0.90), (0.09, 0, 0.48), "Hips")
    _add_bone("UpperLeg.R", (-0.09, 0, 0.90), (-0.09, 0, 0.48), "Hips")
    _add_bone("LowerLeg.L", (0.09, 0, 0.48), (0.09, 0, 0.08), "UpperLeg.L")
    _add_bone("LowerLeg.R", (-0.09, 0, 0.48), (-0.09, 0, 0.08), "UpperLeg.R")
    _add_bone("Foot.L", (0.09, 0, 0.08), (0.09, -0.14, 0.02), "LowerLeg.L")
    _add_bone("Foot.R", (-0.09, 0, 0.08), (-0.09, -0.14, 0.02), "LowerLeg.R")
    # Hair ponytail chain behind Head to verify VRM merge preserves existing hair springs!
    _add_bone("ponytail_01", (0, 0.09, 1.60), (0, 0.14, 1.44), "Head")
    _add_bone("ponytail_02", (0, 0.14, 1.44), (0, 0.16, 1.28), "ponytail_01")

    if add_existing_breast_bones:
        # Simulate Rigify setup: both control breast.L/R and DEF-breast.L/R
        _add_bone("breast.L", (0.085, -0.10, 1.24), (0.085, -0.16, 1.24), "Chest", deform=True)
        _add_bone("breast.R", (-0.085, -0.10, 1.24), (-0.085, -0.16, 1.24), "Chest", deform=True)
        _add_bone("DEF-breast.L", (0.085, -0.10, 1.24), (0.085, -0.16, 1.24), "Chest", deform=True)
        _add_bone("DEF-breast.R", (-0.085, -0.10, 1.24), (-0.085, -0.16, 1.24), "Chest", deform=True)

    bpy.ops.object.mode_set(mode="OBJECT")

    # Animate Hips (bounce + 180 deg turn) and Chest (secondary nod)
    arm_obj.animation_data_create()
    act = bpy.data.actions.new("HeroWalkTurn")
    arm_obj.animation_data.action = act
    for fr in range(1, 25):
        scene.frame_set(fr)
        t = (fr - 1) / 23.0
        hips_pb = arm_obj.pose.bones["Hips"]
        chest_pb = arm_obj.pose.bones["Chest"]
        # Double vertical hop + full 180 deg Z rotation by frame 18
        hips_pb.location = (0.0, 0.0, 0.08 * math.sin(4.0 * math.pi * t))
        yaw = math.pi * min(1.0, max(0.0, (fr - 10) / 8.0))
        hips_pb.rotation_mode = "QUATERNION"
        hips_pb.rotation_quaternion = (math.cos(0.5 * yaw), 0.0, 0.0, math.sin(0.5 * yaw))
        chest_pb.rotation_mode = "QUATERNION"
        pitch = 0.18 * math.sin(2.0 * math.pi * t)
        chest_pb.rotation_quaternion = (math.cos(0.5 * pitch), math.sin(0.5 * pitch), 0.0, 0.0)
        hips_pb.keyframe_insert("location", frame=fr)
        hips_pb.keyframe_insert("rotation_quaternion", frame=fr)
        chest_pb.keyframe_insert("rotation_quaternion", frame=fr)

    if nla_only:
        # Push action down into NLA and clear active action to test NLA-only coexistence!
        tr = arm_obj.animation_data.nla_tracks.new()
        tr.name = "BaseWalk"
        tr.strips.new("BaseWalkStrip", 1, act)
        arm_obj.animation_data.action = None

    scene.frame_set(1)

    # 2. Build Body Mesh with realistic breast & glute lobes + separated upper legs below crotch
    nz, na = 36, 40
    z_crotch_syn = 0.84
    zs = np.linspace(z_crotch_syn, 1.44, nz)
    ang = np.linspace(0.0, 2.0 * math.pi, na, endpoint=False)
    verts = []
    for z in zs:
        if z < 1.05:
            rx, ry = 0.175, 0.115
        elif z < 1.18:
            rx, ry = 0.135, 0.095
        else:
            rx, ry = 0.165, 0.105
        for a in ang:
            x = rx * math.cos(a)
            y = ry * math.sin(a)
            if y < -0.02:
                for sign in (1.0, -1.0):
                    d2 = ((x - sign * 0.085) / 0.068) ** 2 + ((z - 1.24) / 0.064) ** 2
                    if d2 < 1.0:
                        y -= 0.058 * ((1.0 - d2) ** 1.5)
            if y > 0.02:
                for sign in (1.0, -1.0):
                    d2 = ((x - sign * 0.085) / 0.078) ** 2 + ((z - 0.93) / 0.076) ** 2
                    if d2 < 1.0:
                        y += 0.052 * ((1.0 - d2) ** 1.5)
            verts.append((x, y, z))

    faces = []
    for iz in range(nz - 1):
        for ia in range(na):
            ia2 = (ia + 1) % na
            v00 = iz * na + ia
            v01 = iz * na + ia2
            v10 = (iz + 1) * na + ia
            v11 = (iz + 1) * na + ia2
            faces.append((v00, v01, v11, v10))

    # Add two separate upper-leg cylinders below crotch so skirt detector distinguishes legs cleanly
    leg_nz, leg_na = 10, 16
    leg_zs = np.linspace(0.48, z_crotch_syn - 0.015, leg_nz)
    leg_angs = np.linspace(0.0, 2.0 * math.pi, leg_na, endpoint=False)
    for sign in (1.0, -1.0):
        base_idx = len(verts)
        for z in leg_zs:
            for a in leg_angs:
                verts.append((sign * 0.095 + 0.065 * math.cos(a), 0.065 * math.sin(a), z))
        for iz in range(leg_nz - 1):
            for ia in range(leg_na):
                ia2 = (ia + 1) % leg_na
                v00 = base_idx + iz * leg_na + ia
                v01 = base_idx + iz * leg_na + ia2
                v10 = base_idx + (iz + 1) * leg_na + ia
                v11 = base_idx + (iz + 1) * leg_na + ia2
                faces.append((v00, v01, v11, v10))

    me_body = bpy.data.meshes.new("HeroBodyMesh")
    me_body.from_pydata(verts, [], faces)
    me_body.update()
    body_obj = bpy.data.objects.new("HeroBody", me_body)
    scene.collection.objects.link(body_obj)

    # Skin body smoothly to Hips / Spine / Chest
    vg_hips = body_obj.vertex_groups.new(name="Hips")
    vg_spine = body_obj.vertex_groups.new(name="Spine")
    vg_chest = body_obj.vertex_groups.new(name="Chest")
    for idx, (_x, _y, z) in enumerate(verts):
        if z < 1.04:
            vg_hips.add([idx], 1.0, "REPLACE")
        elif z < 1.16:
            t = (z - 1.04) / 0.12
            vg_hips.add([idx], 1.0 - t, "REPLACE")
            vg_spine.add([idx], t, "REPLACE")
        elif z < 1.20:
            t = (z - 1.16) / 0.04
            vg_spine.add([idx], 1.0 - t, "REPLACE")
            vg_chest.add([idx], t, "REPLACE")
        else:
            vg_chest.add([idx], 1.0, "REPLACE")

    arm_mod = body_obj.modifiers.new("Armature", "ARMATURE")
    arm_mod.object = arm_obj

    # 3. Build fitted shirt garment (offset 4 mm outward along radial xy, covering z in [1.08, 1.40])
    shirt_zs = [iz for iz, z in enumerate(zs) if 1.08 <= z <= 1.40]
    s_verts = []
    s_map = {}
    for s_iz, iz in enumerate(shirt_zs):
        for ia in range(na):
            x, y, z = verts[iz * na + ia]
            rl = math.hypot(x, y) or 1.0
            s_map[(s_iz, ia)] = len(s_verts)
            s_verts.append((x + 0.004 * (x / rl), y + 0.004 * (y / rl), z))
    s_faces = []
    for s_iz in range(len(shirt_zs) - 1):
        for ia in range(na):
            ia2 = (ia + 1) % na
            s_faces.append((s_map[(s_iz, ia)], s_map[(s_iz, ia2)], s_map[(s_iz + 1, ia2)], s_map[(s_iz + 1, ia)]))
    me_shirt = bpy.data.meshes.new("HeroShirtMesh")
    me_shirt.from_pydata(s_verts, [], s_faces)
    me_shirt.update()
    shirt_obj = bpy.data.objects.new("HeroShirt", me_shirt)
    scene.collection.objects.link(shirt_obj)
    sg_chest = shirt_obj.vertex_groups.new(name="Chest")
    sg_spine = shirt_obj.vertex_groups.new(name="Spine")
    for idx, (_x, _y, z) in enumerate(s_verts):
        if z < 1.18:
            sg_spine.add([idx], 1.0, "REPLACE")
        else:
            sg_chest.add([idx], 1.0, "REPLACE")
    s_arm_mod = shirt_obj.modifiers.new("Armature", "ARMATURE")
    s_arm_mod.object = arm_obj

    bpy.context.view_layer.objects.active = body_obj
    body_obj.select_set(True)
    bpy.context.view_layer.update()
    return scene, arm_obj, body_obj, shirt_obj


def _run_scene_program(ops_list, *, mode="APPLY", write_objs=(), read_objs=()):
    """Execute a full validated angelo_scene_program (PREVIEW or APPLY) through native_programs."""
    scene = bpy.context.scene
    bpy.context.view_layer.update()
    win = bpy.context.window_manager.windows[0]
    scene_queries.invalidate()
    hs, rs = scene_settings.scene_handle(scene), scene_settings.settings_revision(scene)
    w_set = [{"handle": hs, "revision": rs}]
    for o in write_objs:
        w_set.append({"handle": scene_queries.object_handle(o), "revision": scene_queries.object_revision(win, o)})
    r_set = []
    for o in read_objs:
        r_set.append({"handle": scene_queries.object_handle(o), "revision": scene_queries.object_revision(win, o)})
    resolved = []
    name_to_handle = {o.name: scene_queries.object_handle(o) for o in (*write_objs, *read_objs)}
    for op in ops_list:
        op_c = json.loads(json.dumps(op))
        p = op_c.setdefault("parameters", {})
        tgt = op_c.pop("target", None)
        if tgt and "target_object" not in p:
            p["target_object"] = name_to_handle.get(tgt, tgt)
        for k in ("target_object", "armature"):
            if isinstance(p.get(k), str) and p[k] in name_to_handle:
                p[k] = name_to_handle[p[k]]
        if isinstance(p.get("garments"), list):
            p["garments"] = [name_to_handle.get(g, g) for g in p["garments"]]
        op_c["target"] = hs
        resolved.append(op_c)
    args = {"mode": mode, "read_set": r_set, "write_set": w_set, "operations": resolved}
    canonical = tool_specs.validate_call("angelo_scene_program", args)
    approved = native_programs.precondition(win, "angelo_scene_program", canonical)
    job = native_programs.begin(win, "angelo_scene_program", canonical, approved_obligations=approved.obligations)
    staged = {}
    for _ in range(4096):
        staged = job.poll()
        if staged.get("final") or staged.get("ready_to_commit"):
            break
    if staged.get("ready_to_commit"):
        native_programs.commit_job(job.id)
        bpy.ops.ed.undo_push(message="angelo body_jiggle_ops commit")
        staged = job.result or staged
    bpy.context.view_layer.update()
    return staged


def _run_op(params, *, target_object="HeroBody"):
    p = dict(params)
    if target_object and "target_object" not in p:
        p["target_object"] = target_object
    return bj_ops.apply_body_jiggle_ops(bpy.context, {"kind": "body_jiggle_ops", "parameters": p})


def main():
    # =========================================================================
    # 1. Setup primary character + snapshot exact pre-jiggle state
    # =========================================================================
    scene, arm, body, shirt = _build_humanoid_scene()
    bpy.context.preferences.edit.use_global_undo = True
    orig_bone_names = set(arm.data.bones.keys())
    orig_body_weights = _snapshot_weights(body)
    orig_shirt_weights = _snapshot_weights(shirt)

    # Read-only INSPECT & TEST_BOUNCE via agent_catalog_readonly.execute_read_only_program
    scn_h = scene_settings.scene_handle(scene)
    win_stub = type("W", (), {"scene": scene, "view_layer": bpy.context.view_layer})()
    ro_insp = agent_catalog_readonly.execute_read_only_program(win_stub, {
        "operations": [{"kind": "body_jiggle_ops", "target": scn_h, "parameters": {"operation": "INSPECT", "target_object": "HeroBody"}}],
    })
    check("inspect_ok", ro_insp and ro_insp.get("success") and not ro_insp.get("scene_changed"), ro_insp)
    insp_rec = ro_insp["operation_results"][0]["result"]["details"]
    check("inspect_not_active_yet", not insp_rec.get("configured"), insp_rec)
    det_regs = (insp_rec.get("detection") or {}).get("regions") or {}
    det_enabled = [k for k, v in det_regs.items() if v.get("enabled")]
    check("inspect_detects_4_regions", len(det_enabled) == 4, det_regs)

    ro_tb = agent_catalog_readonly.execute_read_only_program(win_stub, {
        "operations": [{"kind": "body_jiggle_ops", "target": scn_h, "parameters": {"operation": "TEST_BOUNCE", "target_object": "HeroBody", "preset": "NATURAL"}}],
    })
    check("test_bounce_ok", ro_tb and ro_tb.get("success") and not ro_tb.get("scene_changed"), ro_tb)
    check("test_bounce_no_scene_mutation", bj_spec.JIGGLE_MODIFIER_NAME not in body.modifiers, list(body.modifiers.keys()))

    # =========================================================================
    # 2. PREVIEW mode isolation through full angelo_scene_program (zero scene edits)
    # =========================================================================
    res_prev = _run_scene_program(
        [{"kind": "body_jiggle_ops", "target": "HeroBody", "parameters": {"operation": "SETUP", "mode": "AUTO", "preset": "NATURAL"}}],
        mode="PREVIEW", write_objs=(arm, body, shirt),
    )
    check("preview_setup_ok", res_prev.get("status") == "preview", res_prev)
    check("preview_zero_scene_mutation", bj_spec.JIGGLE_MODIFIER_NAME not in body.modifiers and bj_sample.read_jiggle_state(arm) is None)

    # =========================================================================
    # 3. SETUP in default AUTO (MESH mode) through full angelo_scene_program APPLY
    # =========================================================================
    res_setup = _run_scene_program(
        [{"kind": "body_jiggle_ops", "target": "HeroBody", "parameters": {
            "operation": "SETUP", "mode": "AUTO", "preset": "NATURAL", "support": "NONE",
            "garments": ["HeroShirt"],
        }}],
        mode="APPLY", write_objs=(arm, body, shirt),
    )
    check("setup_mesh_ok", res_setup.get("status") == "committed", res_setup)
    st_mesh = bj_sample.read_jiggle_state(arm)
    check("setup_auto_resolves_mesh", st_mesh is not None and st_mesh.get("mode") == "MESH", st_mesh)
    check("mesh_mode_zero_rig_edits", set(arm.data.bones.keys()) == orig_bone_names)
    check("mesh_mode_zero_weight_edits", _snapshot_weights(body) == orig_body_weights)

    # Verify compiled GN modifier and live GN manifest verification
    mod_b = body.modifiers.get(bj_spec.JIGGLE_MODIFIER_NAME)
    mod_s = shirt.modifiers.get(bj_spec.JIGGLE_MODIFIER_NAME)
    check("mesh_gn_modifiers_exist", mod_b is not None and mod_s is not None)
    ng = mod_b.node_group
    ok_mf, _mf_data, mf_detail = v330_live_gn_registry.verify_tree_manifest(ng)
    check("gn_manifest_verified", ok_mf, mf_detail)
    resolved_tree, resolve_err = node_graph_check.resolve_tree(body, {"modifier": bj_spec.JIGGLE_MODIFIER_NAME})
    check("gn_node_graph_check_ok", resolved_tree is ng and resolve_err is None, (resolved_tree, resolve_err))

    # Identify left breast apex vertex index on body and nearest vertex on shirt
    body_rest = np.array([v.co[:] for v in body.data.vertices], dtype=np.float64)
    w_attr = body.data.attributes["angelo_jiggle_breast_l"]
    w_bl = np.empty(len(body_rest), dtype=np.float32)
    w_attr.data.foreach_get("value", w_bl)
    apex_vi = int(np.argmax(w_bl))
    check("breast_l_weight_peak", float(w_bl[apex_vi]) > 0.85, float(w_bl[apex_vi]))

    shirt_rest = np.array([v.co[:] for v in shirt.data.vertices], dtype=np.float64)
    s_apex_vi = int(np.argmin(np.linalg.norm(shirt_rest - body_rest[apex_vi], axis=1)))

    # Identity test: muting GN modifier vs active GN modifier on bounce frame 6
    scene.frame_set(6)
    bpy.context.view_layer.update()
    v_active_6 = _eval_verts_world(body)
    s_active_6 = _eval_verts_world(shirt)
    mod_b.show_viewport = False
    mod_s.show_viewport = False
    bpy.context.view_layer.update()
    v_base_6 = _eval_verts_world(body)
    s_base_6 = _eval_verts_world(shirt)
    mod_b.show_viewport = True
    mod_s.show_viewport = True
    bpy.context.view_layer.update()

    delta_apex_6 = v_active_6[apex_vi] - v_base_6[apex_vi]
    delta_shirt_6 = s_active_6[s_apex_vi] - s_base_6[s_apex_vi]
    check("mesh_jiggle_moves_apex_frame6", float(np.linalg.norm(delta_apex_6)) > 0.002, delta_apex_6.tolist())
    # Back ribcage vertex moves 0.0 mm
    back_vi = int(np.argmax(body_rest[:, 1] * (body_rest[:, 2] > 1.20)))
    check("mesh_back_ribcage_zero_motion", float(np.linalg.norm(v_active_6[back_vi] - v_base_6[back_vi])) < 1e-6)
    # Shirt moves in lockstep with body apex!
    lockstep_diff = float(np.linalg.norm(delta_shirt_6 - delta_apex_6))
    check("garment_lockstep_parity", lockstep_diff < 0.004, f"lockstep_diff={lockstep_diff:.5f}m")

    # 180-degree torso rotation frame 19: random scrub == sequential playback
    scene.frame_set(19)
    bpy.context.view_layer.update()
    v_scrub_19 = _eval_verts_world(body)
    for fr in range(1, 20):
        scene.frame_set(fr)
    bpy.context.view_layer.update()
    v_seq_19 = _eval_verts_world(body)
    scrub_err = float(np.max(np.linalg.norm(v_scrub_19 - v_seq_19, axis=1)))
    check("random_scrub_matches_sequential", scrub_err < 1e-6, f"err={scrub_err}")

    # Test Mesh-mode RUNTIME export refusal (REQUIRES_BONES)
    try:
        bj_export.export_body_jiggle_physics(scene, arm, export_target="VRM", export_mode="RUNTIME")
        check("mesh_mode_refuses_runtime_export", False, "Should have raised REQUIRES_BONES")
    except RefusalError as exc:
        check("mesh_mode_refuses_runtime_export", exc.code == "CHECK_FAILED" and exc.details.get("reason") == "REQUIRES_BONES", (exc.code, exc.details))

    # Test Flesh modifier coexistence & stack order (Armature -> Angelo_BodyJiggle -> Flesh -> Subsurf)
    sub_mod = body.modifiers.new("Subsurf", "SUBSURF")
    sub_mod.levels = 0
    flesh_body.setup(body)
    names_order = [m.name for m in body.modifiers]
    idx_arm = names_order.index("Armature")
    idx_jig = names_order.index(bj_spec.JIGGLE_MODIFIER_NAME)
    idx_fl = next(i for i, m in enumerate(body.modifiers) if m.type == "FLESH")
    idx_sub = names_order.index("Subsurf")
    check("flesh_stack_order", idx_arm < idx_jig < idx_fl < idx_sub, names_order)

    # Test UPDATE in Mesh mode (hits trajectory cache & changes preset to SOFT)
    upd_rec = _run_op({"operation": "UPDATE", "preset": "SOFT", "amount": 1.3})
    upd_d = upd_rec.get("details") or {}
    check("update_mesh_cache_ok", upd_rec.get("ok"), upd_rec)
    check("update_mesh_preset_applied", upd_d.get("preset") == "SOFT", upd_d)
    check("update_mesh_cache_hit", bool((upd_d.get("metrics") or {}).get("cache_hit")), upd_d.get("metrics"))
    insp_after = _run_op({"operation": "INSPECT"})["details"]
    check("flesh_attenuation_state", insp_after.get("has_flesh") is True, insp_after)

    # Remove Flesh & Subsurf before Bone mode exact weight-drift measurement
    for mname in [m.name for m in body.modifiers if m.type in ("FLESH", "SUBSURF")]:
        body.modifiers.remove(body.modifiers[mname])

    # =========================================================================
    # 4. UPDATE mode="BONE" — zero-drift anchor weight stealing + Action.layers OFFSET
    # =========================================================================
    mod_b.show_viewport = False
    scene.frame_set(19)
    bpy.context.view_layer.update()
    ref_body_19 = _eval_verts_world(body)
    mod_b.show_viewport = True

    bone_rec = _run_op({"operation": "UPDATE", "mode": "BONE", "preset": "NATURAL", "loop": True})
    bone_d = bone_rec.get("details") or {}
    check("update_bone_ok", bone_rec.get("ok"), bone_rec)
    check("bone_mode_active", bone_d.get("mode") == "BONE", bone_d)
    check("bone_mode_removed_gn", bj_spec.JIGGLE_MODIFIER_NAME not in body.modifiers)
    for bname in ("jiggle_breast.L", "jiggle_breast.R", "jiggle_glute.L", "jiggle_glute.R"):
        check(f"injected_bone_{bname}", bname in arm.data.bones)

    # Check 4-bone influence cap on all body vertices
    max_inf = max(len(v.groups) for v in body.data.vertices)
    check("bone_4_influence_cap", max_inf <= 4, f"max_inf={max_inf}")

    # Verify Blender 5.3 Action.layers OFFSET layer + Base layer
    act = arm.animation_data.action
    layer_names = [lyr.name for lyr in act.layers]
    check("action_layers_has_jiggle", bj_spec.JIGGLE_LAYER_NAME in layer_names, layer_names)
    j_layer = next(lyr for lyr in act.layers if lyr.name == bj_spec.JIGGLE_LAYER_NAME)
    check("action_layer_mix_offset", j_layer.mix_mode == "OFFSET", j_layer.mix_mode)

    # Mute Angelo_Jiggle layer -> verify 0.0 mm zero-jiggle pose drift at 180-deg frame 19!
    j_layer.influence = 0.0
    scene.frame_set(19)
    bpy.context.view_layer.update()
    muted_body_19 = _eval_verts_world(body)
    drift_mm = float(np.max(np.linalg.norm(muted_body_19 - ref_body_19, axis=1))) * 1000.0
    check("bone_zero_jiggle_pose_drift", drift_mm < 1e-3, f"drift={drift_mm:.6f} mm")

    # Re-enable Angelo_Jiggle layer -> verify bone jiggle visibly deforms apex at bounce frame 6
    j_layer.influence = 1.0
    scene.frame_set(6)
    bpy.context.view_layer.update()
    bone_act_6 = _eval_verts_world(body)
    j_layer.influence = 0.0
    bpy.context.view_layer.update()
    bone_mut_6 = _eval_verts_world(body)
    j_layer.influence = 1.0
    bpy.context.view_layer.update()
    bone_disp_6 = float(np.linalg.norm(bone_act_6[apex_vi] - bone_mut_6[apex_vi]))
    check("bone_jiggle_moves_apex_frame6", bone_disp_6 > 0.002, f"disp={bone_disp_6:.5f}m")

    # ADJUST_REGIONS
    adj_rec = _run_op({
        "operation": "ADJUST_REGIONS",
        "region_overrides": [{"region": "BREAST_L", "enabled": True, "radii": [0.075, 0.065, 0.075]}],
    })
    check("adjust_regions_ok", adj_rec.get("ok"), adj_rec)

    # =========================================================================
    # 5. Cross-Engine EXPORT_PHYSICS (VRM merge, VRChat, Godot, Unreal, BAKED, guards)
    # =========================================================================
    exp_dir = OUT / "exports"
    exp_dir.mkdir(parents=True, exist_ok=True)
    exp_rec = _run_op({
        "operation": "EXPORT_PHYSICS", "export_target": "ALL", "export_mode": "RUNTIME",
        "output_dir": str(exp_dir), "overwrite": True,
    })
    exp_d = exp_rec.get("details") or {}
    check("export_all_runtime_ok", exp_rec.get("ok"), exp_rec)
    check("export_double_apply_guarded", exp_d.get("double_apply_guarded") is True, exp_d)
    check("runtime_guard_restored_layer", abs(j_layer.influence - 1.0) < 1e-6, j_layer.influence)

    # Verify VRM gather merges manual body jiggle springs WITH auto-detected ponytail_01 spring!
    scene.frame_set(1)
    bpy.context.view_layer.update()
    _vrm_facts, vrm_cfg, _vrm_meshes = vrm_gather.gather_vrm_payload(bpy.context, arm)
    spring_roots = {sp["bones"][0] for sp in (vrm_cfg.get("springs") or ()) if sp.get("bones")}
    check("vrm_merge_keeps_body_jiggle", "jiggle_breast.L" in spring_roots, spring_roots)
    check("vrm_merge_keeps_hair_springs", "ponytail_01" in spring_roots, spring_roots)

    # Verify written companion files on disk
    written = [Path(p) for p in (exp_d.get("files_written") or ())]
    check("companion_files_written", len(written) >= 5, [p.name for p in written])
    exts = {p.suffix for p in written}
    check("companion_exts_present", {".json", ".cs", ".gd", ".txt"} <= exts, exts)
    cs_txt = next(p for p in written if p.suffix == ".cs").read_text(encoding="utf-8")
    gd_txt = next(p for p in written if p.suffix == ".gd").read_text(encoding="utf-8")
    ue_txt = next(p for p in written if p.suffix == ".txt").read_text(encoding="utf-8")
    check("vrchat_cs_has_physbone_v11", "VRCPhysBone" in cs_txt and "endpointPosition" in cs_txt)
    check("godot_gd_has_springbone", "SpringBoneSimulator3D" in gd_txt and "EditorScenePostImport" in gd_txt)
    check("unreal_snippet_marked_experimental", "EXPERIMENTAL" in ue_txt.upper() and "AnimGraphNode_AnimDynamics" in ue_txt)

    # Verify overwrite=False refuses existing file
    try:
        bj_export.export_body_jiggle_physics(scene, arm, export_target="GODOT", export_mode="RUNTIME", output_dir=str(exp_dir), overwrite=False)
        check("export_refuses_overwrite", False, "Should have refused existing file")
    except RefusalError as exc:
        check("export_refuses_overwrite", exc.code == "VALIDATION", exc.code)

    # Verify BAKED export mode
    baked_rec = _run_op({"operation": "EXPORT_PHYSICS", "export_target": "VRM", "export_mode": "BAKED"})
    baked_d = baked_rec.get("details") or {}
    check("export_baked_ok", baked_rec.get("ok"), baked_rec)
    check("export_baked_disables_runtime", baked_d.get("manifest", {}).get("runtime_springs_enabled") is False, baked_d)

    # Verify PREVIEW export writes ZERO files to disk
    prev_dir = OUT / "preview_exports"
    res_eprev = _run_scene_program(
        [{"kind": "body_jiggle_ops", "target": "HeroBody", "parameters": {
            "operation": "EXPORT_PHYSICS", "export_target": "GODOT", "export_mode": "RUNTIME",
            "output_dir": str(prev_dir), "overwrite": True,
        }}],
        mode="PREVIEW", write_objs=(arm, body),
    )
    check("preview_export_ok", res_eprev.get("status") == "preview", res_eprev)
    check("preview_export_no_disk_writes", not prev_dir.exists())

    # =========================================================================
    # 6. REMOVE restores exact bit-for-bit pre-jiggle weights & cleans everything
    # =========================================================================
    rem_rec = _run_op({"operation": "REMOVE"})
    check("remove_ok", rem_rec.get("ok"), rem_rec)
    check("remove_restores_bone_list", set(arm.data.bones.keys()) == orig_bone_names)
    check("remove_clears_state", bj_sample.read_jiggle_state(arm) is None)
    check("remove_removes_jiggle_layer", all(lyr.name != bj_spec.JIGGLE_LAYER_NAME for lyr in act.layers))
    restored_body_w = _snapshot_weights(body)
    restored_shirt_w = _snapshot_weights(shirt)
    check("remove_restores_exact_body_weights", restored_body_w == orig_body_weights)
    check("remove_restores_exact_shirt_weights", restored_shirt_w == orig_shirt_weights)

    # =========================================================================
    # 7. Existing Rigify Control Bone Reuse + NLA-only Rig Coexistence
    # =========================================================================
    scene2, arm2, body2, _shirt2 = _build_humanoid_scene(add_existing_breast_bones=True, nla_only=True)
    scene2.frame_set(6)
    bpy.context.view_layer.update()
    nla_hips_before = Vector(arm2.pose.bones["Hips"].matrix.translation)

    rigify_rec = _run_op({"operation": "SETUP", "mode": "BONE", "preset": "NATURAL"})
    check("rigify_nla_setup_ok", rigify_rec.get("ok"), rigify_rec)
    st2 = bj_sample.read_jiggle_state(arm2)
    binfo2 = st2.get("bone_info") or {}
    check("rigify_reuses_control_breast_l", binfo2["BREAST_L"]["bone_name"] == "breast.L", binfo2["BREAST_L"])
    check("rigify_reuses_control_breast_r", binfo2["BREAST_R"]["bone_name"] == "breast.R", binfo2["BREAST_R"])
    check("rigify_does_not_inject_duplicate_breast", "jiggle_breast.L" not in arm2.data.bones)

    scene2.frame_set(6)
    bpy.context.view_layer.update()
    nla_hips_after = Vector(arm2.pose.bones["Hips"].matrix.translation)
    check("nla_only_rig_preserves_other_bones", (nla_hips_after - nla_hips_before).length < 1e-5, (nla_hips_before, nla_hips_after))

    # =========================================================================
    # 8. Dual-Audit Regression Suite (P0/P1 Hardening Verification in Live Blender 5.3)
    # =========================================================================
    # 8a. dry_run=True performs ZERO scene mutations + operation['target'] targeting & unresolved refusal
    scene3, arm3, body3, shirt3 = _build_humanoid_scene()
    dry_rec = bj_ops.apply_body_jiggle_ops(
        bpy.context, {"kind": "body_jiggle_ops", "target": "HeroBody", "parameters": {"operation": "SETUP", "mode": "BONE", "dry_run": True}},
    )
    check("dry_run_ok_no_mutation", dry_rec.get("ok") and not dry_rec.get("scene_changed") and bj_sample.read_jiggle_state(arm3) is None, dry_rec)
    check("dry_run_no_bones_injected", "jiggle_breast.L" not in arm3.data.bones)
    try:
        bj_ops.apply_body_jiggle_ops(
            bpy.context, {"kind": "body_jiggle_ops", "target": "NonExistentRig", "parameters": {"operation": "SETUP"}},
        )
        check("unresolved_target_refused", False, "Should refuse unresolved target")
    except RefusalError as exc:
        check("unresolved_target_refused", exc.code == "VALIDATION", exc.code)

    # 8b. Atomic BONE setup refusal on shared armature data & AXIS_ANGLE leaves ZERO injected bones and ZERO altered weights
    orig_w3 = _snapshot_weights(body3)
    # Test 1: shared armature data (users > 1) must refuse atomically before any bone/weight edit
    arm3_shared = bpy.data.objects.new("HeroRig_SharedUser", arm3.data)
    scene3.collection.objects.link(arm3_shared)
    try:
        bj_ops.setup_or_update_body_jiggle(scene3, {"armature": arm3.name, "mode": "BONE"})
        check("shared_armature_refused_atomically", False, "Should have refused shared armature")
    except RefusalError as exc:
        check("shared_armature_refused_atomically", exc.details.get("reason") == "SHARED_ARMATURE", exc.details)
    finally:
        bpy.data.objects.remove(arm3_shared, do_unlink=True)
    check("shared_refusal_left_zero_bones", "jiggle_breast.L" not in arm3.data.bones)
    check("shared_refusal_left_zero_weight_edits", _snapshot_weights(body3) == orig_w3)

    # Test 2: NLA Tweak Mode (with actual NLA track/strip so use_tweak_mode activates) refuses atomically
    orig_act3 = arm3.animation_data.action
    nla_trk3 = arm3.animation_data.nla_tracks.new()
    nla_st3 = nla_trk3.strips.new("TweakStrip", 1, orig_act3)
    nla_st3.select = True
    arm3.animation_data.action = None
    arm3.animation_data.use_tweak_mode = True
    if arm3.animation_data.use_tweak_mode:
        try:
            bj_ops.setup_or_update_body_jiggle(scene3, {"armature": arm3.name, "mode": "BONE"})
            check("tweak_mode_refused_atomically", False, "Should have refused Tweak Mode")
        except RefusalError as exc:
            check("tweak_mode_refused_atomically", exc.details.get("reason") == "TWEAK_MODE", exc.details)
        finally:
            arm3.animation_data.use_tweak_mode = False
    arm3.animation_data.nla_tracks.remove(nla_trk3)
    arm3.animation_data.action = orig_act3
    check("tweak_mode_left_zero_bones", "jiggle_breast.L" not in arm3.data.bones)
    check("tweak_mode_left_zero_weight_edits", _snapshot_weights(body3) == orig_w3)

    # 8c. Mesh rename before REMOVE still restores exact pre-jiggle weights via persistent mesh_uid
    b3_rec = bj_ops.apply_body_jiggle_ops(
        bpy.context, {"kind": "body_jiggle_ops", "target": "HeroBody", "parameters": {"operation": "SETUP", "mode": "BONE"}},
    )
    check("envelope_target_setup_ok", b3_rec.get("ok") and b3_rec.get("measured", {}).get("mode") == "BONE", b3_rec)
    # Also verify external weight backup keeps arm state compact (< 8 KB) and VRM springs are cleaned on REMOVE
    check("arm_state_compact_no_inline_weights", len(arm3[bj_spec.STATE_PROP]) < 8192, len(arm3[bj_spec.STATE_PROP]))
    bj_export.export_body_jiggle_physics(scene3, arm3, export_target="VRM", export_mode="RUNTIME")
    check("vrm_springs_written_before_remove", any(sp.name.startswith("Jiggle_") for sp in arm3.data.angelo_vrm.springs))
    # Disable glutes on UPDATE in Bone mode -> glute curves must be cleared from Angelo_Jiggle!
    dis_rec = bj_ops.setup_or_update_body_jiggle(scene3, {"armature": arm3.name, "enable_glute": False}, is_update=True)
    check("disable_glute_update_ok", "GLUTE_L" not in dis_rec["enabled_regions"], dis_rec["enabled_regions"])
    act3 = arm3.animation_data.action
    jlay3 = next(l for l in act3.layers if l.name == bj_spec.JIGGLE_LAYER_NAME)
    jbag3 = jlay3.strips[0].channelbag(arm3.animation_data.action_slot, ensure=False)
    check("disabled_glute_curves_cleared", all("jiggle_glute" not in fc.data_path for fc in jbag3.fcurves))
    # Rename HeroBody -> HeroBodyRenamed before REMOVE
    body3.name = "HeroBodyRenamed"
    rem3 = bj_ops.remove_body_jiggle(scene3, {"armature": arm3.name})
    check("remove_renamed_mesh_restores_weights", rem3.get("removed") and _snapshot_weights(body3) == orig_w3)
    check("remove_cleans_vrm_jiggle_springs", not any(sp.name.startswith("Jiggle_") for sp in arm3.data.angelo_vrm.springs))

    # 8d. Long armature name (>= 55 chars) + similar prefix rigs ('Hero' vs 'Hero_2') in MESH mode
    scene4, arm4, body4, _shirt4 = _build_humanoid_scene()
    arm4.name = "VeryLongCharacterArmatureNameExceedingFiftyFiveCharacters_01"
    long_rec = bj_ops.setup_or_update_body_jiggle(scene4, {"armature": arm4.name, "mode": "MESH"})
    check("long_armature_name_mesh_ok", long_rec.get("mode") == "MESH" and len(long_rec["enabled_regions"]) == 4, long_rec)
    # Add a second character 'Hero_2' while first is 'Hero', remove 'Hero' -> 'Hero_2' proxies stay untouched!
    arm4.name = "Hero"
    st4 = bj_sample.read_jiggle_state(arm4)
    st4["owner_armature_name"] = "Hero"
    bj_sample.write_jiggle_state(arm4, st4)
    arm4b = arm4.copy()
    arm4b.data = arm4.data.copy()
    arm4b.name = "Hero_2"
    scene4.collection.objects.link(arm4b)
    # Duplicated armature must NOT read original's state as its own!
    check("duplicated_armature_state_isolated", bj_sample.read_jiggle_state(arm4b) is None)
    body4b = body4.copy()
    body4b.data = body4.data.copy()
    body4b.name = "Hero_2_Body"
    body4b.modifiers["Armature"].object = arm4b
    scene4.collection.objects.link(body4b)
    # Set up Hero_2 in MESH mode, then REMOVE Hero -> Hero_2 proxies must survive intact!
    rec4b = bj_ops.setup_or_update_body_jiggle(scene4, {"armature": arm4b.name, "target_object": body4b.name, "mode": "MESH"})
    st4b_before = bj_sample.read_jiggle_state(arm4b)
    bj_ops.remove_body_jiggle(scene4, {"armature": arm4.name})
    proxies_4b_alive = all(pname in bpy.data.objects for pname in (st4b_before.get("proxy_objects") or ()))
    check("remove_hero_keeps_hero2_proxies", proxies_4b_alive, st4b_before.get("proxy_objects"))

    # 8e. 0.01-scale FBX-style mesh & armature -> MESH jiggle is NOT crushed 100x by world DMax!
    scene5, arm5, body5, _shirt5 = _build_humanoid_scene()
    # Scale vertices up 100x in mesh local space and set object scale = 0.01 (exact Maya/FBX cm import!)
    for v in body5.data.vertices:
        v.co *= 100.0
    body5.data.update()
    body5.scale = (0.01, 0.01, 0.01)
    bpy.context.view_layer.update()
    fbx_rec = bj_ops.setup_or_update_body_jiggle(scene5, {"armature": arm5.name, "target_object": body5.name, "mode": "MESH"})
    check("fbx_001_scale_setup_ok", fbx_rec.get("mode") == "MESH", fbx_rec)
    w_attr5 = body5.data.attributes["angelo_jiggle_breast_l"]
    w5 = np.empty(len(body5.data.vertices), dtype=np.float32)
    w_attr5.data.foreach_get("value", w5)
    ap5 = int(np.argmax(w5))
    mod5 = body5.modifiers[bj_spec.JIGGLE_MODIFIER_NAME]
    scene5.frame_set(6)
    bpy.context.view_layer.update()
    v5_on = _eval_verts_world(body5)[ap5]
    mod5.show_viewport = False
    bpy.context.view_layer.update()
    v5_off = _eval_verts_world(body5)[ap5]
    mod5.show_viewport = True
    fbx_disp_mm = float(np.linalg.norm(v5_on - v5_off)) * 1000.0
    check("fbx_001_scale_jiggle_not_crushed", fbx_disp_mm > 2.0, f"fbx_disp={fbx_disp_mm:.3f}mm")

    # 8f. Parent/ancestor bone edit invalidates animation hash (Hips edited on breast-only Chest rig!)
    scene6, arm6, body6, _shirt6 = _build_humanoid_scene()
    bj_ops.setup_or_update_body_jiggle(scene6, {"armature": arm6.name, "enable_breast": True, "enable_glute": False, "mode": "MESH"})
    st6 = bj_sample.read_jiggle_state(arm6)
    h_before = st6["anim_hash"]
    act6 = arm6.animation_data.action
    bag6 = act6.layers[0].strips[0].channelbag(arm6.animation_data.action_slot, ensure=False)
    hips_fc = next(fc for fc in bag6.fcurves if 'pose.bones["Hips"].location' in fc.data_path and fc.array_index == 2)
    hips_fc.keyframe_points[1].co[1] += 0.12
    hips_fc.update()
    insp6 = bj_ops.inspect_body_jiggle(scene6, {"armature": arm6.name})
    check("ancestor_bone_edit_invalidates_hash", insp6.get("animation_changed") is True, (h_before, insp6))

    # 8g. Animator Pack card tool dispatch for jiggle_adjust_regions, jiggle_export & jiggle_remove (no TypeError/ImportError!)
    from angelo_agent import animator_pack_ui_tools as ap_tools
    bj_ops.setup_or_update_body_jiggle(scene6, {"armature": arm6.name, "mode": "BONE"}, is_update=True)
    modal_calls = []

    def _fake_invoke_modal(win, sc, vl, op_call, ok_msg, **kw):
        modal_calls.append((sc, vl, op_call, ok_msg, kw))
        return True, "info", ok_msg, ""

    ok_adj, _k_adj, t_adj, _b_adj = ap_tools.apply_tool_action(
        "jiggle_adjust_regions", None, {}, None, scene6, bpy.context.view_layer, arm6, body6, _fake_invoke_modal,
    )
    check("card_jiggle_adjust_regions_dispatch_ok", ok_adj and len(modal_calls) == 1 and modal_calls[0][4].get("armature_name") == arm6.name, modal_calls)
    ok_exp, _k_exp, title_exp, body_exp = ap_tools.apply_tool_action(
        "jiggle_export", "GODOT", {}, None, scene6, bpy.context.view_layer, arm6, body6, _fake_invoke_modal,
    )
    check("card_jiggle_export_dispatch_ok", ok_exp, (title_exp, body_exp))
    ok_rem1, _k_rem1, title_rem1, _ = ap_tools.apply_tool_action(
        "jiggle_remove", None, {}, None, scene6, bpy.context.view_layer, arm6, body6, _fake_invoke_modal,
    )
    ok_rem2, k_rem2, title_rem2, _ = ap_tools.apply_tool_action(
        "jiggle_remove", None, {}, None, scene6, bpy.context.view_layer, arm6, body6, _fake_invoke_modal,
    )
    check("card_jiggle_remove_idempotent_info", ok_rem1 and ok_rem2 and "Nothing to remove" in title_rem2, (title_rem1, k_rem2, title_rem2))

    # 8h. Opus Pass-2 Blocker 1: Duplicated character (Hero -> Hero_2) UPDATE & REMOVE in BOTH Mesh & Bone modes!
    scene7, arm7a, body7a, _shirt7a = _build_humanoid_scene()
    orig_w7a = _snapshot_weights(body7a)
    bj_ops.setup_or_update_body_jiggle(scene7, {"armature": arm7a.name, "target_object": body7a.name, "mode": "MESH"})
    # Duplicate BOTH armature AND mesh (copies JIGGLE_MESH_UID_PROP!)
    arm7b = arm7a.copy()
    arm7b.data = arm7a.data.copy()
    arm7b.name = "HeroRig_Dup"
    scene7.collection.objects.link(arm7b)
    body7b = body7a.copy()
    body7b.data = body7a.data.copy()
    body7b.name = "HeroBody_Dup"
    body7b.modifiers["Armature"].object = arm7b
    scene7.collection.objects.link(body7b)
    orig_w7b = _snapshot_weights(body7b)
    # Setup & REMOVE Hero_2 in MESH mode -> Hero's GN modifier & attributes MUST survive!
    bj_ops.setup_or_update_body_jiggle(scene7, {"armature": arm7b.name, "target_object": body7b.name, "mode": "MESH"})
    bj_ops.remove_body_jiggle(scene7, {"armature": arm7b.name})
    check("dup_mesh_remove_preserves_orig_mod", bj_spec.JIGGLE_MODIFIER_NAME in body7a.modifiers)
    check("dup_mesh_remove_cleans_dup_mod", bj_spec.JIGGLE_MODIFIER_NAME not in body7b.modifiers)
    # Now setup BOTH in BONE mode, then REMOVE Hero_2 -> Hero keeps BONE jiggle & Hero_2 restores exact weights!
    bj_ops.setup_or_update_body_jiggle(scene7, {"armature": arm7a.name, "mode": "BONE"}, is_update=True)
    bj_ops.setup_or_update_body_jiggle(scene7, {"armature": arm7b.name, "target_object": body7b.name, "mode": "BONE"})
    bj_ops.remove_body_jiggle(scene7, {"armature": arm7b.name})
    check("dup_bone_remove_restores_dup_weights", _snapshot_weights(body7b) == orig_w7b)
    check("dup_bone_remove_removes_dup_bones", "jiggle_breast.L" not in arm7b.data.bones)
    check("dup_bone_remove_preserves_orig_bones", "jiggle_breast.L" in arm7a.data.bones)
    bj_ops.remove_body_jiggle(scene7, {"armature": arm7a.name})
    check("orig_bone_remove_restores_orig_weights", _snapshot_weights(body7a) == orig_w7a)

    # 8i. Opus Pass-2 Blocker 2: Selecting shirt before card/F3 UPDATE never replaces body; unrelated mesh refused!
    scene8, arm8, body8, shirt8 = _build_humanoid_scene()
    bj_ops.setup_or_update_body_jiggle(scene8, {"armature": arm8.name, "mode": "MESH"})
    bpy.context.view_layer.objects.active = shirt8
    ok_su, _k_su, _t_su, _b_su = ap_tools.apply_tool_action(
        "jiggle_update", None, {"jiggle_mode": "MESH", "jiggle_preset": "SOFT"},
        None, scene8, bpy.context.view_layer, arm8, shirt8, _fake_invoke_modal,
    )
    st8 = bj_sample.read_jiggle_state(arm8)
    check("shirt_selected_card_update_keeps_body", ok_su and st8.get("body_object") == body8.name, st8)
    # Explicit shirt target on an already-configured rig resolves back to saved body
    su_direct = bj_ops.setup_or_update_body_jiggle(scene8, {"target_object": shirt8.name, "preset": "FIRM"}, is_update=True)
    check("shirt_explicit_target_keeps_body", su_direct.get("body_object") == body8.name, su_direct)
    # Unrelated mesh not driven by arm8 must be refused!
    cube_me = bpy.data.meshes.new("UnrelatedCube")
    cube_obj = bpy.data.objects.new("UnrelatedCube", cube_me)
    scene8.collection.objects.link(cube_obj)
    try:
        bj_ops.setup_or_update_body_jiggle(scene8, {"armature": arm8.name, "target_object": cube_obj.name})
        check("unrelated_mesh_refused", False, "Should have refused unrelated mesh")
    except RefusalError as exc:
        check("unrelated_mesh_refused", exc.details.get("reason") == "NOT_DRIVEN_BY_ARMATURE", exc.details)

    # 8j. Opus Pass-2 Blocker 3: Failed MESH -> BONE switch (ZERO_ANCHOR_WEIGHTS) keeps working MESH setup intact!
    scene9, arm9, body9, _shirt9 = _build_humanoid_scene()
    bj_ops.setup_or_update_body_jiggle(scene9, {"armature": arm9.name, "target_object": body9.name, "mode": "MESH"})
    st9_before = bj_sample.read_jiggle_state(arm9)
    # Clear Chest & Hips vertex groups so Bone mode hits ZERO_ANCHOR_WEIGHTS refusal!
    for gn in ("Chest", "Hips"):
        vg = body9.vertex_groups.get(gn)
        if vg is not None:
            body9.vertex_groups.remove(vg)
    try:
        bj_ops.setup_or_update_body_jiggle(scene9, {"armature": arm9.name, "mode": "BONE"}, is_update=True)
        check("zero_anchor_bone_switch_refused", False, "Should have refused ZERO_ANCHOR_WEIGHTS")
    except RefusalError as exc:
        check("zero_anchor_bone_switch_refused", exc.details.get("reason") == "ZERO_ANCHOR_WEIGHTS", exc.details)
    # Working MESH setup (GN modifier, proxies, state) MUST survive completely intact!
    check("failed_bone_switch_preserves_mesh_mod", bj_spec.JIGGLE_MODIFIER_NAME in body9.modifiers)
    check("failed_bone_switch_preserves_proxies", all(pn in bpy.data.objects for pn in (st9_before.get("proxy_objects") or ())))
    check("failed_bone_switch_preserves_mesh_state", (bj_sample.read_jiggle_state(arm9) or {}).get("mode") == "MESH")
    check("failed_bone_switch_cleans_new_bones", "jiggle_breast.L" not in arm9.data.bones)

    # 8k. Opus Pass-3: Full BONE->BONE transactional rollback (new region, new garment, moved region, ZERO_ANCHOR_WEIGHTS)
    #     AND same-rig shirt duplicated from body (copied UID) on BONE -> MESH!
    scene10, arm10, body10, shirt10 = _build_humanoid_scene()
    orig_w10_body = _snapshot_weights(body10)
    orig_w10_shirt = _snapshot_weights(shirt10)
    # Start breast-only BONE setup without shirt
    bj_ops.setup_or_update_body_jiggle(
        scene10, {"armature": arm10.name, "target_object": body10.name, "garments": [], "enable_breast": True, "enable_glute": False, "mode": "BONE"},
    )
    w10_after_breast = _snapshot_weights(body10)
    bk10_before = body10.get(bj_spec.JIGGLE_BACKUP_ATTR)
    bl_head_before = arm10.data.bones["jiggle_breast.L"].head_local.copy()

    # Force bake failure while enabling glutes + adding shirt10 + moving BREAST_L
    real_bake = bj_ops.bj_bake.bake_bone_mode_layer

    def _boom_bake(*_a, **_kw):
        raise RuntimeError("Simulated mid-bake failure")

    bj_ops.bj_bake.bake_bone_mode_layer = _boom_bake
    try:
        try:
            bj_ops.setup_or_update_body_jiggle(
                scene10,
                {
                    "armature": arm10.name,
                    "garments": [shirt10.name],
                    "enable_glute": True,
                    "region_overrides": [{"region": "BREAST_L", "center_offset": [0.0, 0.0, 0.04]}],
                },
                is_update=True, is_region_adjust=True,
            )
            check("bone_to_bone_forced_fail_raised", False, "Should have raised simulated bake error")
        except RuntimeError:
            check("bone_to_bone_forced_fail_raised", True)
    finally:
        bj_ops.bj_bake.bake_bone_mode_layer = real_bake

    # Verify complete transactional rollback: weights, raw backup, new garment, new glute bones, AND moved breast bone!
    check("bone_rb_body_weights_exact", _snapshot_weights(body10) == w10_after_breast)
    check("bone_rb_body_backup_exact", body10.get(bj_spec.JIGGLE_BACKUP_ATTR) == bk10_before)
    check("bone_rb_new_garment_weights_exact", _snapshot_weights(shirt10) == orig_w10_shirt)
    check("bone_rb_new_garment_no_backup", bj_spec.JIGGLE_BACKUP_ATTR not in shirt10)
    check("bone_rb_new_glute_bones_removed", "jiggle_glute.L" not in arm10.data.bones)
    check("bone_rb_breast_bone_pos_restored", (arm10.data.bones["jiggle_breast.L"].head_local - bl_head_before).length < 1e-6)

    # Trigger ZERO_ANCHOR_WEIGHTS from a region adjust on BONE setup -> existing bone pos & weights restored!
    orig_chest_vg_w = {v.index: next((g.weight for g in v.groups if body10.vertex_groups[g.group].name == "Chest"), 0.0) for v in body10.data.vertices}
    # Temporarily move BREAST_L far outside any weighted region (or clear Chest on backup test via extreme offset -> no vertices -> ZERO_ANCHOR_WEIGHTS!)
    try:
        bj_ops.setup_or_update_body_jiggle(
            scene10,
            {"armature": arm10.name, "region_overrides": [{"region": "BREAST_L", "center_offset": [0.0, 0.0, 5.0]}, {"region": "BREAST_R", "center_offset": [0.0, 0.0, 5.0]}]},
            is_update=True, is_region_adjust=True,
        )
        check("region_adjust_zero_anchor_refused", False, "Should have refused ZERO_ANCHOR_WEIGHTS")
    except RefusalError as exc:
        check("region_adjust_zero_anchor_refused", exc.details.get("reason") == "ZERO_ANCHOR_WEIGHTS", exc.details)
    check("region_adjust_rb_bone_pos_restored", (arm10.data.bones["jiggle_breast.L"].head_local - bl_head_before).length < 1e-6)
    check("region_adjust_rb_weights_exact", _snapshot_weights(body10) == w10_after_breast)

    # Same-rig RAW duplicate from a BONE-mode body (NO manual reset: carries copied UID, jiggled weights & backup!)
    dup_shirt = body10.copy()
    dup_shirt.data = body10.data.copy()
    dup_shirt.name = "DupFromBodyShirtRaw"
    scene10.collection.objects.link(dup_shirt)
    # Also create a topology-edited duplicate (carved shirt with vertices removed, still carrying jiggled weights & stale backup!)
    crop_shirt = body10.copy()
    crop_shirt.data = body10.data.copy()
    crop_shirt.name = "DupFromBodyCropTop"
    scene10.collection.objects.link(crop_shirt)
    import bmesh
    bm_crop = bmesh.new()
    bm_crop.from_mesh(crop_shirt.data)
    low_verts = [v for v in bm_crop.verts if v.co.z < 0.7]
    if low_verts:
        bmesh.ops.delete(bm_crop, geom=low_verts, context="VERTS")
    bm_crop.to_mesh(crop_shirt.data)
    bm_crop.free()
    crop_shirt.data.update()

    check("dup_shirt_initially_shares_body_uid", dup_shirt.get(bj_spec.JIGGLE_MESH_UID_PROP) == body10.get(bj_spec.JIGGLE_MESH_UID_PROP))
    bj_ops.setup_or_update_body_jiggle(
        scene10, {"armature": arm10.name, "garments": [dup_shirt.name, crop_shirt.name], "mode": "BONE"}, is_update=True,
    )
    check("dup_shirt_got_distinct_uid", dup_shirt.get(bj_spec.JIGGLE_MESH_UID_PROP) != body10.get(bj_spec.JIGGLE_MESH_UID_PROP))
    check("crop_shirt_got_distinct_uid", crop_shirt.get(bj_spec.JIGGLE_MESH_UID_PROP) not in (body10.get(bj_spec.JIGGLE_MESH_UID_PROP), dup_shirt.get(bj_spec.JIGGLE_MESH_UID_PROP)))
    # Unedited duplicate MUST match body10's exact jiggle weights (zero double-splitting!)
    check("dup_shirt_no_double_split_matches_body", _snapshot_weights(dup_shirt) == _snapshot_weights(body10))
    # Rename dup_shirt -> RenamedHoodie and run UPDATE in BONE mode -> must NOT strip its jiggle or backup!
    dup_shirt.name = "RenamedHoodie"
    bj_ops.setup_or_update_body_jiggle(scene10, {"armature": arm10.name, "preset": "SOFT"}, is_update=True)
    st10_ren = bj_sample.read_jiggle_state(arm10)
    check("bone_renamed_garment_kept_in_state", "RenamedHoodie" in (st10_ren.get("garments") or ()), st10_ren)
    check("bone_renamed_garment_keeps_jiggle_weights", _snapshot_weights(dup_shirt) == _snapshot_weights(body10))
    check("bone_renamed_garment_keeps_backup", bj_spec.JIGGLE_BACKUP_ATTR in dup_shirt)
    # Switch BONE -> MESH -> body10 AND unedited duplicate BOTH restore exact orig_w10_body; crop_shirt folds cleanly to Chest=1.0!
    bj_ops.setup_or_update_body_jiggle(scene10, {"armature": arm10.name, "mode": "MESH"}, is_update=True)
    check("same_rig_dup_shirt_bone_to_mesh_restores_body", _snapshot_weights(body10) == orig_w10_body)
    check("same_rig_dup_shirt_bone_to_mesh_restores_shirt", _snapshot_weights(dup_shirt) == orig_w10_body)
    crop_w_after = _snapshot_weights(crop_shirt)
    crop_chest_verts = [v.index for v in crop_shirt.data.vertices if 1.20 <= v.co.z <= 1.38 and v.co.y < -0.05]
    check(
        "same_rig_crop_shirt_folds_cleanly_no_jiggle_vg",
        len(crop_chest_verts) > 0
        and all("jiggle_breast.L" not in wd and "jiggle_breast.R" not in wd for wd in crop_w_after.values())
        and all(abs(sum(wd.values()) - 1.0) < 1e-4 for wd in crop_w_after.values() if wd)
        and all(abs(crop_w_after[vi].get("Chest", 0.0) - 1.0) < 1e-4 for vi in crop_chest_verts),
        [crop_w_after[vi] for vi in crop_chest_verts[:5]],
    )
    check("same_rig_dup_shirt_bone_to_mesh_removes_bones", "jiggle_breast.L" not in arm10.data.bones)
    # Rename garment in MESH mode (RenamedHoodie -> RenamedJacket) then UPDATE -> modifier & attributes MUST survive!
    dup_shirt.name = "RenamedJacket"
    bj_ops.setup_or_update_body_jiggle(scene10, {"armature": arm10.name, "preset": "FIRM"}, is_update=True)
    st10_mren = bj_sample.read_jiggle_state(arm10)
    check("mesh_renamed_garment_kept_in_state", "RenamedJacket" in (st10_mren.get("garments") or ()), st10_mren)
    check("mesh_renamed_garment_keeps_modifier", bj_spec.JIGGLE_MODIFIER_NAME in dup_shirt.modifiers)
    check("mesh_renamed_garment_keeps_weight_attr", "angelo_jiggle_breast_l" in dup_shirt.data.attributes)

    # 8l. Opus Pass-4: Tracked body & garment topology edited while in BONE mode -> re-SETUP + drop garment + BONE->MESH
    #     MUST fold inherited jiggle weights instead of double-splitting or writing index-shifted backups!
    scene11, arm11, body11, shirt11 = _build_humanoid_scene()
    bj_ops.setup_or_update_body_jiggle(
        scene11, {"armature": arm11.name, "target_object": body11.name, "garments": [shirt11.name], "enable_breast": True, "enable_glute": False, "mode": "BONE"},
    )
    # Delete lower vertices on BOTH tracked body11 AND tracked shirt11 using bmesh (changes vertex indices & topology!)
    for edit_mo, z_cut in ((body11, 0.70), (shirt11, 1.12)):
        bm_ed = bmesh.new()
        bm_ed.from_mesh(edit_mo.data)
        del_v = [v for v in bm_ed.verts if v.co.z < z_cut]
        if del_v:
            bmesh.ops.delete(bm_ed, geom=del_v, context="VERTS")
        bm_ed.to_mesh(edit_mo.data)
        bm_ed.free()
        edit_mo.data.update()
    # Re-run SETUP on tracked topology-edited body11 while dropping topology-edited shirt11!
    bj_ops.setup_or_update_body_jiggle(
        scene11, {"armature": arm11.name, "target_object": body11.name, "garments": [], "enable_breast": True, "enable_glute": False, "mode": "BONE"},
    )
    # Dropped topology-edited garment MUST fold cleanly to Chest=1.0 (no wrong-index restore, no jiggle_* groups!)
    shirt11_w = _snapshot_weights(shirt11)
    shirt11_chest = [v.index for v in shirt11.data.vertices if 1.20 <= v.co.z <= 1.38 and v.co.y < -0.05]
    check(
        "dropped_topo_edited_garment_clean",
        len(shirt11_chest) > 0
        and all("jiggle_breast.L" not in wd and "jiggle_breast.R" not in wd for wd in shirt11_w.values())
        and all(abs(sum(wd.values()) - 1.0) < 1e-4 for wd in shirt11_w.values())
        and all(abs(shirt11_w[vi].get("Chest", 0.0) - 1.0) < 1e-4 for vi in shirt11_chest),
        [shirt11_w[vi] for vi in shirt11_chest[:5]],
    )
    # Switch tracked topology-edited body11 from BONE -> MESH -> weights sum to 1.0, Chest == 1.0 in breast area, zero jiggle_* groups!
    bj_ops.setup_or_update_body_jiggle(scene11, {"armature": arm11.name, "mode": "MESH"}, is_update=True)
    body11_w = _snapshot_weights(body11)
    body11_chest = [v.index for v in body11.data.vertices if 1.20 <= v.co.z <= 1.38 and v.co.y < -0.05]
    check(
        "tracked_topo_edited_body_restores_cleanly",
        len(body11_chest) > 0
        and all("jiggle_breast.L" not in wd and "jiggle_breast.R" not in wd for wd in body11_w.values())
        and all(abs(sum(wd.values()) - 1.0) < 1e-4 for wd in body11_w.values())
        and all(abs(body11_w[vi].get("Chest", 0.0) - 1.0) < 1e-4 for vi in body11_chest),
        [body11_w[vi] for vi in body11_chest[:5]],
    )
    check("tracked_topo_edited_body_bones_removed", "jiggle_breast.L" not in arm11.data.bones)

    # 8m. Two-Way Cloth <-> Soft-Tissue COUPLED_IPC mode (real native Exact IPC) + multiphysics_coupled_sim rigged path + REMOVE
    from angelo_agent.ipc_physics_bridge import ipc_backend_info
    if ipc_backend_info().get("available"):
        scene12, arm12, body12, shirt12 = _build_humanoid_scene()
        # Run COUPLED_IPC over a short 6-frame bounce window with ANATOMICAL multi-zone fabric stiffness
        res_ipc = bj_ops.apply_body_jiggle_ops(bpy.context, {
            "kind": "body_jiggle_ops",
            "target": arm12.name,
            "parameters": {
                "operation": "SETUP",
                "armature": arm12.name,
                "target_object": body12.name,
                "garments": [shirt12.name],
                "mode": "COUPLED_IPC",
                "preset": "SOFT",
                "support": "NONE",
                "cloth_fabric": "SILK_CHIFFON",
                "fabric_zone_mode": "ANATOMICAL",
                "ipc_substeps": 1,
                "frame_start": 1,
                "frame_end": 4,
            },
        })
        m_ipc = res_ipc["measured"].get("metrics") or {}
        check("coupled_ipc_setup_ok", res_ipc.get("ok") and res_ipc["measured"].get("mode") == "COUPLED_IPC", res_ipc)
        check("coupled_ipc_zero_crossings", int(m_ipc.get("ipc_crossing_pairs_final", 99)) == 0, m_ipc)
        check("coupled_ipc_anatomical_zones_used", int(m_ipc.get("fabric_zones_used", 0)) >= 4, m_ipc)
        check("coupled_ipc_gap_metrics_reported", "median_side_gap_mm" in m_ipc and "median_center_gap_mm" in m_ipc, m_ipc)
        check("coupled_ipc_playback_mod_attached", bj_spec.JIGGLE_MODIFIER_NAME in body12.modifiers and bj_spec.JIGGLE_MODIFIER_NAME in shirt12.modifiers)
        st12 = bj_sample.read_jiggle_state(arm12)
        bakes12 = list((st12 or {}).get("ipc_bake_objects") or ())
        check("coupled_ipc_bake_objects_created", len(bakes12) == 2 and all(bn in bpy.data.objects for bn in bakes12), bakes12)
        # Switch COUPLED_IPC -> MESH -> REMOVE cleanly removes all IPC bake objects & modifiers
        bj_ops.setup_or_update_body_jiggle(scene12, {"armature": arm12.name, "mode": "MESH"}, is_update=True)
        check("coupled_ipc_to_mesh_cleans_bakes", all(bn not in bpy.data.objects for bn in bakes12), bakes12)
        bj_ops.remove_body_jiggle(scene12, {"armature": arm12.name})
        check("coupled_ipc_remove_clean", bj_spec.JIGGLE_MODIFIER_NAME not in body12.modifiers and bj_spec.JIGGLE_MODIFIER_NAME not in shirt12.modifiers)

        # Also verify multiphysics_coupled_sim rigged armature path directly!
        from angelo_agent import multiphysics_ops as mp_ops, v260_card_ctx
        mp_res = mp_ops.apply_multiphysics_coupled_sim(
            v260_card_ctx.LiveCardContext(scene12, bpy.context.view_layer),
            {
            "kind": "multiphysics_coupled_sim",
            "target": None,
            "parameters": {
                "cloth_objects": [shirt12.name],
                "soft_body_objects": [body12.name],
                "armature": arm12.name,
                "material_preset": "SILK_CHIFFON",
                "soft_body_preset": "FLESH_TISSUE",
                "fabric_zone_mode": "ANATOMICAL",
                "measure_gap_metrics": True,
                "solver_mode": "IPC_EXACT",
                "frames": 3,
                "substeps": 1,
                "gravity_z": -9.81,
                "wind_vec": [0.0, 0.0, 0.0],
                "ground_z": 0.0,
                "bake_keyframes": True,
            },
        })
        check(
            "mp_coupled_rigged_ipc_ok",
            mp_res.get("solver_mode") == "IPC_EXACT"
            and isinstance(mp_res.get("cloth_tissue_metrics"), dict)
            and int(mp_res.get("ipc_crossing_pairs_final", 99)) == 0,
            mp_res,
        )

    REPORT.write_text(json.dumps({"success": True, "ok": True, "checks": RESULTS}, indent=2), encoding="utf-8")
    print(f"ANGELO_BODY_JIGGLE_E2E_OK ({len(RESULTS)} checks passed)")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        tb = traceback.format_exc()
        REPORT.write_text(json.dumps({"success": False, "ok": False, "checks": RESULTS, "traceback": tb}, indent=2), encoding="utf-8")
        print(tb, file=sys.stderr)
        sys.exit(1)
