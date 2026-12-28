# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless Blender 5.3.1 E2E suite for v4.0.0 Limb Twist Ramp & Game-Ready Corrective Bones."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
import math
from pathlib import Path
import tempfile
import traceback

import addon_utils
import bmesh
import bpy
from mathutils import Matrix, Vector

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-twist-corrective-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "twist-corrective-e2e.json"

from angelo_agent import (  # noqa: E402
    action_v400_registry as v4r,
    driver_rules,
    rig_auto_weights,
    scene_queries,
    scene_settings,
    ui,
)
from test_blender_cloth_refit import _run_program  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append({"name": name, "ok": bool(cond), "detail": str(detail)})
    if not cond:
        raise AssertionError(f"CHECK FAILED: {name}: {detail}")


def _run_op(params):
    return v4r.dispatch_v400_live(bpy.context, {"kind": "twist_corrective_ops", "target": None, "parameters": params})


def _add_tube(bm, p0, p1, radius, rings=14, segs=16):
    """Append a clean quad-loop limb tube from p0 to p1 and return its created BMVerts."""
    v0, v1 = Vector(p0), Vector(p1)
    axis = v1 - v0
    length = axis.length
    d = axis / length
    ref = Vector((0.0, 0.0, 1.0)) if abs(d.z) < 0.8 else Vector((1.0, 0.0, 0.0))
    e1 = d.cross(ref).normalized()
    e2 = d.cross(e1).normalized()
    ring_verts = []
    for r_i in range(rings):
        t = r_i / float(rings - 1)
        c = v0.lerp(v1, t)
        ring = []
        for s_i in range(segs):
            ang = 2.0 * math.pi * (s_i / float(segs))
            pos = c + (e1 * math.cos(ang) + e2 * math.sin(ang)) * radius
            ring.append(bm.verts.new(pos))
        ring_verts.append(ring)
    for r_i in range(rings - 1):
        for s_i in range(segs):
            sn = (s_i + 1) % segs
            bm.faces.new((ring_verts[r_i][s_i], ring_verts[r_i][sn], ring_verts[r_i + 1][sn], ring_verts[r_i + 1][s_i]))
    return [v for ring in ring_verts for v in ring]


def _build_ue5_humanoid_fixture(misaligned_hand=False):
    """Build a clean UE5-named humanoid armature + clean-quad tube body/limbs with initial coarse weights."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 10

    arm_data = bpy.data.armatures.new("HeroUE5RigData")
    arm_obj = bpy.data.objects.new("HeroUE5Rig", arm_data)
    scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    arm_obj.select_set(True)
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones

    def _bone(name, head, tail, parent=None, connect=False):
        b = eb.new(name)
        b.head, b.tail = Vector(head), Vector(tail)
        b.use_deform = True
        if parent:
            b.parent = eb[parent]
            b.use_connect = connect
        return b

    # Facing -Y, Z up, +X = Left
    _bone("root", (0, 0, 0), (0, 0, 0.12))
    _bone("pelvis", (0, 0, 0.92), (0, 0, 1.04), "root")
    _bone("spine_01", (0, 0, 1.04), (0, 0, 1.18), "pelvis", True)
    _bone("spine_02", (0, 0, 1.18), (0, 0, 1.32), "spine_01", True)
    _bone("spine_03", (0, 0, 1.32), (0, 0, 1.44), "spine_02", True)
    _bone("neck_01", (0, 0, 1.44), (0, 0, 1.54), "spine_03", True)
    _bone("head", (0, 0, 1.54), (0, 0, 1.72), "neck_01", True)

    for s, sx in (("l", 1.0), ("r", -1.0)):
        _bone(f"clavicle_{s}", (0.04 * sx, 0.0, 1.40), (0.18 * sx, 0.0, 1.40), "spine_03")
        # Slight natural 12-deg elbow bend toward -Y (forward) so rest bend detection works cleanly!
        _bone(f"upperarm_{s}", (0.18 * sx, 0.0, 1.40), (0.46 * sx, 0.03, 1.40), f"clavicle_{s}", True)
        _bone(f"lowerarm_{s}", (0.46 * sx, 0.03, 1.40), (0.74 * sx, -0.03, 1.40), f"upperarm_{s}", True)
        hand_tail = (0.86 * sx, -0.06, 1.37) if misaligned_hand else (0.86 * sx, -0.0557, 1.40)
        _bone(f"hand_{s}", (0.74 * sx, -0.03, 1.40), hand_tail, f"lowerarm_{s}", True)
        # Slight natural knee bend forward (-Y)
        _bone(f"thigh_{s}", (0.10 * sx, 0.0, 0.90), (0.10 * sx, -0.04, 0.48), "pelvis")
        _bone(f"calf_{s}", (0.10 * sx, -0.04, 0.48), (0.10 * sx, 0.01, 0.08), f"thigh_{s}", True)
        _bone(f"foot_{s}", (0.10 * sx, 0.01, 0.08), (0.10 * sx, -0.14, 0.02), f"calf_{s}", True)
        _bone(f"ball_{s}", (0.10 * sx, -0.14, 0.02), (0.10 * sx, -0.22, 0.02), f"foot_{s}", True)
    bpy.ops.object.mode_set(mode="OBJECT")

    # Build clean quad-loop body + continuous arm/leg meshes
    bm = bmesh.new()
    groups_map = {}  # bone_name -> list of BMVert

    def _limb_chain(segments, radius):
        # Build one continuous quad tube across connected joints so elbow/knee/hip skin is continuous!
        all_rings = []
        v_bone_pairs = []
        segs = 16
        for seg_idx, (bname, p0, p1, n_rings) in enumerate(segments):
            v0, v1 = Vector(p0), Vector(p1)
            d = (v1 - v0).normalized()
            ref = Vector((0.0, 0.0, 1.0)) if abs(d.z) < 0.8 else Vector((1.0, 0.0, 0.0))
            e1 = d.cross(ref).normalized()
            e2 = d.cross(e1).normalized()
            start_r = 0 if seg_idx == 0 else 1
            for r_i in range(start_r, n_rings):
                t = r_i / float(n_rings - 1)
                c = v0.lerp(v1, t)
                ring = [bm.verts.new(c + (e1 * math.cos(2 * math.pi * k / segs) + e2 * math.sin(2 * math.pi * k / segs)) * radius) for k in range(segs)]
                all_rings.append(ring)
                v_bone_pairs.append((ring, bname, t))
        for r_i in range(len(all_rings) - 1):
            for k in range(segs):
                kn = (k + 1) % segs
                bm.faces.new((all_rings[r_i][k], all_rings[r_i][kn], all_rings[r_i + 1][kn], all_rings[r_i + 1][k]))
        return v_bone_pairs

    torso_pairs = _limb_chain([
        ("pelvis", (0, 0, 0.84), (0, 0, 1.04), 8),
        ("spine_01", (0, 0, 1.04), (0, 0, 1.24), 6),
        ("spine_03", (0, 0, 1.24), (0, 0, 1.44), 8),
    ], radius=0.14)
    l_arm_pairs = _limb_chain([
        ("clavicle_l", (0.04, 0, 1.40), (0.18, 0, 1.40), 6),
        ("upperarm_l", (0.18, 0, 1.40), (0.46, 0.03, 1.40), 12),
        ("lowerarm_l", (0.46, 0.03, 1.40), (0.74, -0.03, 1.40), 14),
        ("hand_l", (0.74, -0.03, 1.40), (0.86, -0.0557, 1.40), 6),
    ], radius=0.048)
    r_arm_pairs = _limb_chain([
        ("clavicle_r", (-0.04, 0, 1.40), (-0.18, 0, 1.40), 6),
        ("upperarm_r", (-0.18, 0, 1.40), (-0.46, 0.03, 1.40), 12),
        ("lowerarm_r", (-0.46, 0.03, 1.40), (-0.74, -0.03, 1.40), 14),
        ("hand_r", (-0.74, -0.03, 1.40), (-0.86, -0.0557, 1.40), 6),
    ], radius=0.048)
    l_leg_pairs = _limb_chain([
        ("thigh_l", (0.10, 0, 0.90), (0.10, -0.04, 0.48), 12),
        ("calf_l", (0.10, -0.04, 0.48), (0.10, 0.01, 0.08), 12),
        ("foot_l", (0.10, 0.01, 0.08), (0.10, -0.18, 0.02), 6),
    ], radius=0.068)
    r_leg_pairs = _limb_chain([
        ("thigh_r", (-0.10, 0, 0.90), (-0.10, -0.04, 0.48), 12),
        ("calf_r", (-0.10, -0.04, 0.48), (-0.10, 0.01, 0.08), 12),
        ("foot_r", (-0.10, 0.01, 0.08), (-0.10, -0.18, 0.02), 6),
    ], radius=0.068)

    bm.verts.index_update()
    # Map vertex index -> bone name before finalizing mesh
    v_to_bone = {}
    for pair_list in (torso_pairs, l_arm_pairs, r_arm_pairs, l_leg_pairs, r_leg_pairs):
        for ring, bname, _t in pair_list:
            for v in ring:
                v_to_bone[v.index] = bname

    mesh = bpy.data.meshes.new("HeroMeshData")
    bm.to_mesh(mesh)
    bm.free()
    mesh_obj = bpy.data.objects.new("HeroMesh", mesh)
    scene.collection.objects.link(mesh_obj)

    for b in arm_obj.data.bones:
        mesh_obj.vertex_groups.new(name=b.name)
    for vi, bn in v_to_bone.items():
        mesh_obj.vertex_groups[bn].add([vi], 1.0, "REPLACE")

    # Add a non-deform user vertex group to verify it is NEVER modified!
    user_vg = mesh_obj.vertex_groups.new(name="UserCustomMask")
    user_vg.add([0, 1, 2, 3], 0.77, "REPLACE")

    mod = mesh_obj.modifiers.new(name="Armature", type="ARMATURE")
    mod.object = arm_obj
    mod.use_deform_preserve_volume = False
    mesh_obj.parent = arm_obj
    bpy.context.view_layer.update()
    return scene, arm_obj, mesh_obj


def _snapshot_deform_weights(mesh_obj, arm_obj):
    deform = {b.name for b in arm_obj.data.bones if b.use_deform}
    dg = {g.index: g.name for g in mesh_obj.vertex_groups if g.name in deform}
    snap = {}
    for v in mesh_obj.data.vertices:
        row = sorted((dg[g.group], round(float(g.weight), 5)) for g in v.groups if g.group in dg and g.weight > 1e-6)
        snap[v.index] = row
    return snap


def _run_suite():
    # 1. Main UE5 Humanoid Twist + Correctives + Validate + Bake + Exact REMOVE
    scene, arm_obj, mesh_obj = _build_ue5_humanoid_fixture(misaligned_hand=False)
    pre_weights = _snapshot_deform_weights(mesh_obj, arm_obj)

    insp = _run_op({"operation": "INSPECT", "armature": arm_obj.name, "limbs": ["ALL"]})
    check("inspect_ok", insp.get("ok") and len(insp["measured"]["limbs"]) == 8, f"limbs={len(insp.get('measured', {}).get('limbs', []))}")

    plan = _run_op({"operation": "PLAN", "armature": arm_obj.name, "limbs": ["FOREARM"], "twist_count": 3})
    check("plan_ok", plan.get("ok") and len(plan["measured"]["planned_limbs"]) == 2, str(plan.get("measured")))

    # Build twist chains on ALL 4 limbs (L & R), N=3, UE5 naming
    bt = _run_op({
        "operation": "BUILD_TWIST",
        "armature": arm_obj.name,
        "meshes": [mesh_obj.name],
        "limbs": ["ALL"],
        "sides": ["BOTH"],
        "twist_count": 3,
        "naming": "UE5",
        "basis": "LINEAR",
        "max_influences": 4,
    })
    check("build_twist_ok", bt.get("ok"), str(bt))
    check("twist_ue5_bone_created", "lowerarm_twist_01_l" in arm_obj.data.bones and "lowerarm_twist_03_l" in arm_obj.data.bones)
    check("twist_sibling_hierarchy", arm_obj.data.bones["hand_l"].parent.name == "lowerarm_l")
    check("twist_upperarm_counter", "upperarm_twist_01_l" in arm_obj.data.bones and arm_obj.data.bones["lowerarm_l"].parent.name == "upperarm_l")
    check("twist_drivers_all_native", bt["measured"]["native_drivers"]["all_native"] and bt["measured"]["native_drivers"]["checked"] >= 24, str(bt["measured"]["native_drivers"]))

    # Validate LBS deformation at ±80 deg twist (Preserve Volume OFF)
    val1 = _run_op({
        "operation": "VALIDATE_DEFORM",
        "armature": arm_obj.name,
        "meshes": [mesh_obj.name],
        "limbs": ["FOREARM", "UPPER_ARM"],
        "design_twist_deg": 80.0,
        "engine": "UE5",
    })
    check("validate_twist_ok", val1.get("ok"), json.dumps(val1.get("measured"), indent=2)[:800])
    m1 = val1["measured"]
    check("rest_identity_after_twist", m1["rest_identity_ok"], f"rest_disp={m1['rest_identity_max_disp_m']}")
    check("no_false_stale_warnings_after_twist", len(m1.get("stale_bones") or ()) == 0, str(m1.get("stale_bones")))
    check("ue5_hierarchy_ok", m1["game_rig_hierarchy"]["ok"], str(m1["game_rig_hierarchy"]))
    forearm_l_rep = next((r for r in m1["twist_limbs"] if r["segment"] == "lowerarm_l"), None)
    check("forearm_l_metrics_present", forearm_l_rep is not None)
    check("forearm_l_ring_uniformity", forearm_l_rep["ring_uniformity"] <= 0.03, f"uniformity={forearm_l_rep['ring_uniformity']}")
    check("forearm_l_linearity_monotonic", forearm_l_rep["linearity_error"] <= 0.08 and forearm_l_rep["monotonic"], f"lin={forearm_l_rep['linearity_error']} mono={forearm_l_rep['monotonic']}")
    check("forearm_l_radius_retention", forearm_l_rep["min_radius_retention"] >= 0.96, f"rad={forearm_l_rep['min_radius_retention']}")

    # Build FULL_BODY game-ready corrective bones
    bc = _run_op({
        "operation": "BUILD_CORRECTIVES",
        "armature": arm_obj.name,
        "meshes": [mesh_obj.name],
        "presets": ["FULL_BODY"],
        "sides": ["BOTH"],
        "strength": 1.0,
        "max_influences": 4,
        "naming": "UE5",
    })
    check("build_correctives_ok", bc.get("ok") and bc["measured"]["count"] >= 14, str(bc.get("measured", {}).get("count")))
    check("correctives_all_native_drivers", bc["measured"]["native_drivers"]["all_native"], str(bc["measured"]["native_drivers"]))
    check("correctives_ue5_hierarchy_ok", bc["measured"]["game_rig_hierarchy"]["ok"], str(bc["measured"]["game_rig_hierarchy"]))
    # Check live probes on built correctives
    probes = [c["probe"] for c in bc["measured"]["correctives"]]
    check("all_correctives_rest_identity", all(p["rest_identity_ok"] for p in probes), str(probes[:4]))
    check("correctives_trigger_fire", sum(1 for p in probes if p["trigger_fires_ok"]) >= len(probes) - 2, str(probes[:6]))

    # Re-validate full character (twist + correctives)
    val2 = _run_op({
        "operation": "VALIDATE_DEFORM",
        "armature": arm_obj.name,
        "meshes": [mesh_obj.name],
        "limbs": ["FOREARM"],
        "design_twist_deg": 80.0,
        "max_influences": 4,
        "engine": "UE5",
    })
    m2 = val2["measured"]
    check("full_rest_identity_ok", m2["rest_identity_ok"], f"disp={m2['rest_identity_max_disp_m']}")
    check("no_false_stale_warnings_after_correctives", len(m2.get("stale_bones") or ()) == 0, str(m2.get("stale_bones")))
    check("full_influences_cap_4", all(a["ok"] for a in m2["influences"]), str(m2["influences"]))
    check("user_vertex_group_untouched", abs(mesh_obj.vertex_groups["UserCustomMask"].weight(0) - 0.77) < 1e-4)

    # Animate wrist twist + elbow bend over frames 1..10, then BAKE visual keys
    pb_hand = arm_obj.pose.bones["hand_l"]
    pb_fore = arm_obj.pose.bones["lowerarm_l"]
    pb_hand.rotation_mode = "XYZ"
    pb_fore.rotation_mode = "XYZ"
    for fr, tw_deg, bend_deg in ((1, 0.0, 0.0), (5, 45.0, 55.0), (10, 80.0, 100.0)):
        scene.frame_set(fr)
        pb_hand.rotation_euler = (0.0, math.radians(tw_deg), 0.0)
        pb_fore.rotation_euler = (math.radians(bend_deg), 0.0, 0.0)
        pb_hand.keyframe_insert("rotation_euler", frame=fr)
        pb_fore.keyframe_insert("rotation_euler", frame=fr)

    bk = _run_op({
        "operation": "BAKE",
        "armature": arm_obj.name,
        "frame_start": 1,
        "frame_end": 10,
        "frame_step": 1,
    })
    check("bake_ok", bk.get("ok") and bk["measured"]["frames_baked"] == 10, str(bk))
    check(
        "bake_fidelity",
        bk["measured"]["max_fidelity_error_m"] < 1e-4
        and bk["measured"]["max_rotation_error_deg"] < 0.25
        and bk["measured"]["max_scale_error"] < 1e-4
        and bk["measured"]["fidelity_ok"],
        str(bk["measured"]),
    )

    # Exact REMOVE round-trip: weights must return identically to pre-build weights!
    rm_res = _run_op({
        "operation": "REMOVE",
        "armature": arm_obj.name,
        "meshes": [mesh_obj.name],
        "remove_scope": "ALL",
    })
    check("remove_ok", rm_res.get("ok") and len(rm_res["measured"]["removed_bones"]) >= 20, str(rm_res["measured"]))
    check("no_tagged_bones_remain", not any(b.get("angelo_tc_role") for b in arm_obj.data.bones))
    post_weights = _snapshot_deform_weights(mesh_obj, arm_obj)
    check("remove_weights_exact_roundtrip", post_weights == pre_weights, f"diff_verts={sum(1 for k in pre_weights if pre_weights[k] != post_weights.get(k))}")

    # 2. Misaligned Hand Quaternion Projection Twist Test
    scene2, arm2, mesh2 = _build_ue5_humanoid_fixture(misaligned_hand=True)
    bt2 = _run_op({
        "operation": "BUILD_TWIST",
        "armature": arm2.name,
        "meshes": [mesh2.name],
        "limbs": ["FOREARM"],
        "sides": ["L"],
        "twist_count": 3,
        "naming": "UE5",
    })
    check("misaligned_hand_build_ok", bt2.get("ok"), str(bt2))
    drv_info = bt2["measured"]["limbs"][0]["drivers"]
    check("misaligned_hand_used_quat_proj", not drv_info["child_aligned"] and any("atan2" in e for e in drv_info["expressions"].values()), str(drv_info))
    check("misaligned_hand_native_drivers", bt2["measured"]["native_drivers"]["all_native"])

    # 3. Rigify-style multi-segment DEF chain + rig_auto_weights hook test
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc3 = bpy.context.scene
    ad3 = bpy.data.armatures.new("RigifyMockData")
    arm3 = bpy.data.objects.new("RigifyMock", ad3)
    sc3.collection.objects.link(arm3)
    bpy.context.view_layer.objects.active = arm3
    bpy.ops.object.mode_set(mode="EDIT")
    eb3 = ad3.edit_bones
    b0 = eb3.new("DEF-forearm.L")
    b0.head, b0.tail, b0.use_deform, b0.bbone_segments = Vector((0, 0, 0)), Vector((0, 0.15, 0)), True, 4
    b1 = eb3.new("DEF-forearm.L.001")
    b1.head, b1.tail, b1.use_deform, b1.bbone_segments, b1.parent = Vector((0, 0.15, 0)), Vector((0, 0.30, 0)), True, 4, b0
    bpy.ops.object.mode_set(mode="OBJECT")

    bm3 = bmesh.new()
    _add_tube(bm3, (0, 0, 0), (0, 0.30, 0), 0.05, rings=15, segs=16)
    m3_data = bpy.data.meshes.new("RigifyLimbData")
    bm3.to_mesh(m3_data)
    bm3.free()
    m3 = bpy.data.objects.new("RigifyLimb", m3_data)
    sc3.collection.objects.link(m3)
    vg0 = m3.vertex_groups.new(name="DEF-forearm.L")
    vg1 = m3.vertex_groups.new(name="DEF-forearm.L.001")
    # Author jagged hard seam around midpoint y=0.15
    for v in m3.data.vertices:
        cutoff = 0.15 + (0.03 if v.co.x > 0 else -0.03)
        if v.co.y < cutoff:
            vg0.add([v.index], 1.0, "REPLACE")
        else:
            vg1.add([v.index], 1.0, "REPLACE")
    rig_auto_weights.clean_weights(m3, arm3, 1.7)
    # After clean_weights (with rig_auto_twist_ramp SEAM hook), every vertex at midpoint ring y==0.15 has uniform ~0.5/0.5!
    mid_w0 = [next((g.weight for g in v.groups if g.group == vg0.index), 0.0) for v in m3.data.vertices if abs(v.co.y - 0.15) < 1e-4]
    check("rig_auto_twist_ramp_midpoint_uniform", len(mid_w0) == 16 and (max(mid_w0) - min(mid_w0)) < 0.05, f"mid_w0={mid_w0[:4]}")

    # 4. Staged angelo_scene_program PREVIEW (zero scene mutation) -> APPLY commit check
    sc4, arm4, mesh4 = _build_ue5_humanoid_fixture(misaligned_hand=False)
    win = bpy.context.window_manager.windows[0]
    scene_queries.invalidate()
    h_a = scene_queries.object_handle(arm4)
    r_a = scene_queries.object_revision(win, arm4)
    h_m = scene_queries.object_handle(mesh4)
    r_m = scene_queries.object_revision(win, mesh4)
    h_s = scene_settings.scene_handle(sc4)
    r_s = scene_settings.settings_revision(sc4)
    wset = [{"handle": h_a, "revision": r_a}, {"handle": h_m, "revision": r_m}, {"handle": h_s, "revision": r_s}]
    ops = [{
        "kind": "twist_corrective_ops",
        "target": h_s,
        "parameters": {"operation": "BUILD_TWIST", "armature": h_a, "meshes": [h_m], "limbs": ["FOREARM"], "twist_count": 3},
    }]
    prev = _run_program(win, {"mode": "PREVIEW", "write_set": wset, "operations": ops})
    check("staged_preview_ok", prev.get("status") == "preview", str(prev))
    check("staged_preview_zero_mutation", "lowerarm_twist_01_l" not in arm4.data.bones)
    bpy.ops.ed.undo_push(message="before_tc_apply")
    app = _run_program(win, {"mode": "APPLY", "write_set": wset, "operations": ops})
    check("staged_apply_committed", app.get("status") == "committed", str(app))
    check("staged_apply_created_bones", "lowerarm_twist_01_l" in bpy.data.objects["HeroUE5Rig"].data.bones)

    # 5. Opus 5.6 XHigh Audit Regression Battery:
    #    (a) Rebuild N=4 -> N=3 cleans stale groups/drivers (P0 #1)
    #    (b) BOTH mode moves 100% of segment weight onto twist children & validates (P0 #2)
    #    (c) Name collision safety preserves untagged user bone (P1 #5)
    #    (d) Hidden armature works & restores hide state (P1 #7)
    #    (e) Multi-mesh + 5+ unnormalized influences + re-run carve + TWIST-scope remove + exact ALL remove (P1 #8,#9,#10,#12)
    sc5, arm5, mesh5 = _build_ue5_humanoid_fixture(misaligned_hand=False)

    # 5a: Rebuild N=4 -> N=3
    r_n4 = _run_op({"operation": "BUILD_TWIST", "armature": arm5.name, "meshes": [mesh5.name], "limbs": ["FOREARM"], "sides": ["L"], "twist_count": 4, "naming": "UE5"})
    check("rebuild_n4_ok", r_n4.get("ok") and "lowerarm_twist_04_l" in arm5.data.bones)
    r_n3 = _run_op({"operation": "BUILD_TWIST", "armature": arm5.name, "meshes": [mesh5.name], "limbs": ["FOREARM"], "sides": ["L"], "twist_count": 3, "naming": "UE5"})
    check("rebuild_n3_ok", r_n3.get("ok") and "lowerarm_twist_04_l" not in arm5.data.bones)
    check("rebuild_n3_no_stale_vgroup", "lowerarm_twist_04_l" not in mesh5.vertex_groups)
    deform_names_5 = {b.name for b in arm5.data.bones if b.use_deform}
    orphan_vgs = [g.name for g in mesh5.vertex_groups if g.name != "UserCustomMask" and g.name not in deform_names_5]
    check("rebuild_n3_zero_orphan_groups", len(orphan_vgs) == 0, str(orphan_vgs))

    # 5b: BOTH mode moves segment weight -> 0 inside limb span and validates cleanly
    r_both = _run_op({
        "operation": "BUILD_TWIST", "armature": arm5.name, "meshes": [mesh5.name],
        "limbs": ["FOREARM"], "sides": ["R"], "twist_mode": "BOTH", "twist_count": 3, "naming": "UE5",
    })
    check("both_mode_build_ok", r_both.get("ok"), str(r_both))
    both_entry = r_both["measured"]["limbs"][0]
    check("both_mode_updated_verts", both_entry["meshes"][0]["vertices_updated"] > 100, str(both_entry["meshes"]))
    # Segment lowerarm_r must have 0 weight on the transferred twist vertices, while lowerarm_twist_01..04_r hold weights
    vg_seg_r = mesh5.vertex_groups.get("lowerarm_r")
    vg_tw1_r = mesh5.vertex_groups.get("lowerarm_twist_01_r")
    tw1_verts = [v.index for v in mesh5.data.vertices if any(g.group == vg_tw1_r.index and g.weight > 0.2 for g in v.groups)]
    seg_w_on_tw1 = max((next((g.weight for g in mesh5.data.vertices[vi].groups if g.group == vg_seg_r.index), 0.0) for vi in tw1_verts), default=1.0)
    check("both_mode_segment_zeroed", len(tw1_verts) > 0 and seg_w_on_tw1 < 1e-4, f"cnt={len(tw1_verts)} seg_w={seg_w_on_tw1}")
    v_both = _run_op({"operation": "VALIDATE_DEFORM", "armature": arm5.name, "meshes": [mesh5.name], "limbs": ["FOREARM"], "sides": ["R"], "design_twist_deg": 80.0})
    rep_both = next((r for r in v_both["measured"]["twist_limbs"] if r["segment"] == "lowerarm_r"), None)
    check("both_mode_validate_ok", rep_both is not None and rep_both["mode"] == "BOTH" and rep_both["pass_uniformity"] and rep_both["pass_radius"], str(rep_both))

    # 5c: Name collision safety (untagged user bone with UE5 twist name must NOT be overwritten/deleted)
    bpy.context.view_layer.objects.active = arm5
    bpy.ops.object.mode_set(mode="EDIT")
    ub = arm5.data.edit_bones.new("upperarm_twist_01_l")
    ub.head, ub.tail, ub.use_deform = Vector((0.3, 0.0, 1.3)), Vector((0.3, 0.0, 1.4)), False
    bpy.ops.object.mode_set(mode="OBJECT")
    r_col = _run_op({
        "operation": "BUILD_TWIST", "armature": arm5.name, "meshes": [mesh5.name],
        "limbs": ["UPPER_ARM"], "sides": ["L"], "twist_count": 2, "adopt_existing": False, "naming": "UE5",
    })
    check("name_collision_build_ok", r_col.get("ok"), str(r_col))
    check("name_collision_user_bone_untouched", arm5.data.bones["upperarm_twist_01_l"].get("angelo_tc_role") is None and not arm5.data.bones["upperarm_twist_01_l"].use_deform)
    check("name_collision_tc_suffix_before_side", "upperarm_twist_01_tc_l" in arm5.data.bones)

    # 5d: Hidden armature build & remove restores hide state
    arm5.hide_viewport = True
    arm5.hide_set(True)
    r_hid = _run_op({"operation": "REMOVE", "armature": arm5.name, "meshes": [mesh5.name], "remove_scope": "ALL"})
    check("hidden_armature_remove_ok", r_hid.get("ok"), str(r_hid))
    check("hidden_armature_state_restored", arm5.hide_viewport is True and arm5.hide_get() is True)
    check("name_collision_user_bone_survived_remove", "upperarm_twist_01_l" in arm5.data.bones)
    arm5.hide_viewport = False
    arm5.hide_set(False)

    # 5e: Multi-mesh + 5+ unnormalized influences + re-run carve + TWIST-scope remove + exact ALL round-trip
    sc6, arm6, mesh6 = _build_ue5_humanoid_fixture(misaligned_hand=False)
    # Add second skinned sleeve mesh on lowerarm_l
    bm_slv = bmesh.new()
    _add_tube(bm_slv, arm6.data.bones["lowerarm_l"].head_local, arm6.data.bones["lowerarm_l"].tail_local, 0.055, rings=10, segs=12)
    slv_data = bpy.data.meshes.new("SleeveMeshData")
    bm_slv.to_mesh(slv_data)
    bm_slv.free()
    sleeve = bpy.data.objects.new("SleeveMesh", slv_data)
    sc6.collection.objects.link(sleeve)
    slv_mod = sleeve.modifiers.new("Armature", "ARMATURE")
    slv_mod.object = arm6
    vg_slv = sleeve.vertex_groups.new(name="lowerarm_l")
    vg_slv.add(list(range(len(sleeve.data.vertices))), 1.0, "REPLACE")
    # Inject 5 unnormalized influences on vertex 0 of sleeve!
    for bn_extra, w_extra in (("upperarm_l", 0.15), ("hand_l", 0.10), ("clavicle_l", 0.08), ("spine_01", 0.05)):
        vg_e = sleeve.vertex_groups.get(bn_extra) or sleeve.vertex_groups.new(name=bn_extra)
        vg_e.add([0], w_extra, "REPLACE")
    pre_m6 = _snapshot_deform_weights(mesh6, arm6)
    pre_slv = _snapshot_deform_weights(sleeve, arm6)

    _run_op({"operation": "BUILD_TWIST", "armature": arm6.name, "meshes": [mesh6.name, sleeve.name], "limbs": ["FOREARM"], "sides": ["L"], "twist_count": 3, "naming": "UE5"})
    _run_op({"operation": "BUILD_CORRECTIVES", "armature": arm6.name, "meshes": [mesh6.name, sleeve.name], "presets": ["ELBOW", "WRIST"], "sides": ["L"], "strength": 1.0, "naming": "UE5"})
    # Re-run corrective carving with lower strength (P1 #12 idempotency)
    c_re = _run_op({"operation": "BUILD_CORRECTIVES", "armature": arm6.name, "meshes": [mesh6.name, sleeve.name], "presets": ["ELBOW"], "sides": ["L"], "strength": 0.5, "naming": "UE5"})
    check("rerun_carve_ok", c_re.get("ok"), str(c_re))
    # TWIST-scope remove while ELBOW/WRIST correctives survive: weights must NOT double-count (> 1.01)
    rm_tw = _run_op({"operation": "REMOVE", "armature": arm6.name, "meshes": [mesh6.name], "remove_scope": "TWIST"})
    check("twist_scope_remove_cleaned_both_meshes", rm_tw.get("ok") and sleeve.name in rm_tw["measured"]["meshes_cleaned"], str(rm_tw["measured"]))
    # Check no vertex on mesh6 exceeded 1.001 deform weight sum after TWIST-scope remove with surviving correctives
    d6 = {b.name for b in arm6.data.bones if b.use_deform}
    dg6 = {g.index for g in mesh6.vertex_groups if g.name in d6}
    max_sum_tw = max((sum(g.weight for g in v.groups if g.group in dg6) for v in mesh6.data.vertices), default=0.0)
    check("twist_scope_no_double_count", max_sum_tw <= 1.005, f"max_sum={max_sum_tw}")
    # Full REMOVE passing ONLY primary mesh must still clean sleeve AND restore exact 5-influence unnormalized weights!
    rm_all = _run_op({"operation": "REMOVE", "armature": arm6.name, "meshes": [mesh6.name], "remove_scope": "ALL"})
    check("multi_mesh_remove_all_ok", rm_all.get("ok") and sleeve.name in rm_all["measured"]["meshes_cleaned"])
    check("multi_mesh_exact_roundtrip_primary", _snapshot_deform_weights(mesh6, arm6) == pre_m6)
    check("multi_mesh_exact_roundtrip_5inf_unnorm", _snapshot_deform_weights(sleeve, arm6) == pre_slv)

    # 6. Round 2 Dual-Audit Regression Battery (Opus 5.6 XHigh + Pro Audit):
    # 6a. WRIST corrective proximal=p_org (no twist-parented reader!), N=3->2->4 rebuild retargeting, REMOVE(TWIST) survival
    sc7, arm7, mesh7 = _build_ue5_humanoid_fixture(misaligned_hand=False)
    _run_op({"operation": "BUILD_TWIST", "armature": arm7.name, "meshes": [mesh7.name], "limbs": ["FOREARM"], "sides": ["L"], "twist_count": 3, "naming": "UE5"})
    _run_op({"operation": "BUILD_CORRECTIVES", "armature": arm7.name, "meshes": [mesh7.name], "presets": ["WRIST"], "sides": ["L"], "naming": "UE5"})
    wrist_readers = [b.name for b in arm7.data.bones if b.name.startswith("TC_READ_corr_wrist")]
    check("wrist_no_spurious_twist_reader", len(wrist_readers) == 0, str(wrist_readers))
    check("wrist_parented_to_distal_n3", arm7.data.bones["corr_wrist_palmar_l"].parent.name == "lowerarm_twist_03_l")
    # Shrink N=3 -> N=2
    r_sh = _run_op({"operation": "BUILD_TWIST", "armature": arm7.name, "meshes": [mesh7.name], "limbs": ["FOREARM"], "sides": ["L"], "twist_count": 2, "naming": "UE5"})
    check("wrist_retargeted_on_shrink_n2", r_sh.get("ok") and arm7.data.bones["corr_wrist_palmar_l"].parent.name == "lowerarm_twist_02_l")
    # Grow N=2 -> N=4
    r_gr = _run_op({"operation": "BUILD_TWIST", "armature": arm7.name, "meshes": [mesh7.name], "limbs": ["FOREARM"], "sides": ["L"], "twist_count": 4, "naming": "UE5"})
    check("wrist_retargeted_on_grow_n4", r_gr.get("ok") and arm7.data.bones["corr_wrist_palmar_l"].parent.name == "lowerarm_twist_04_l")
    insp7 = _run_op({"operation": "INSPECT", "armature": arm7.name})
    check("inspect_default_all_limbs_no_stale", len(insp7["measured"]["limbs"]) == 8 and len(insp7["measured"]["stale_bones"]) == 0, str(insp7["measured"]["stale_bones"]))
    # REMOVE(TWIST) reparents surviving WRIST corrective cleanly back to lowerarm_l with zero stale warnings
    _run_op({"operation": "REMOVE", "armature": arm7.name, "meshes": [mesh7.name], "remove_scope": "TWIST"})
    check("wrist_reparented_on_remove_twist", arm7.data.bones["corr_wrist_palmar_l"].parent.name == "lowerarm_l")
    insp7b = _run_op({"operation": "INSPECT", "armature": arm7.name})
    check("wrist_zero_stale_after_remove_twist", len(insp7b["measured"]["stale_bones"]) == 0, str(insp7b["measured"]["stale_bones"]))

    # 6b. BUILD_CORRECTIVES before BUILD_TWIST(mode="BOTH") retargets proximal/distal correctives to exact ends
    sc8, arm8, mesh8 = _build_ue5_humanoid_fixture(misaligned_hand=False)
    _run_op({"operation": "BUILD_CORRECTIVES", "armature": arm8.name, "meshes": [mesh8.name], "presets": ["ELBOW", "WRIST"], "sides": ["L"], "naming": "UE5"})
    r_b8 = _run_op({"operation": "BUILD_TWIST", "armature": arm8.name, "meshes": [mesh8.name], "limbs": ["FOREARM"], "sides": ["L"], "twist_mode": "BOTH", "twist_count": 2, "naming": "UE5"})
    check("both_mode_has_proximal_probe", r_b8.get("ok") and "probe_proximal" in r_b8["measured"]["limbs"][0], str(r_b8["measured"]["limbs"][0].keys()))
    check("corr_before_twist_elbow_out_proximal", arm8.data.bones["corr_elbow_out_l"].parent.name == "lowerarm_twist_01_l")
    check("corr_before_twist_wrist_distal", arm8.data.bones["corr_wrist_palmar_l"].parent.name == "lowerarm_twist_03_l")

    # 6c. REMOVE(scope="CORRECTIVES") restores exact pre-op snapshot & deletes snapshot tags when 0 tagged bones remain
    sc9, arm9, mesh9 = _build_ue5_humanoid_fixture(misaligned_hand=False)
    pre9 = _snapshot_deform_weights(mesh9, arm9)
    _run_op({"operation": "BUILD_CORRECTIVES", "armature": arm9.name, "meshes": [mesh9.name], "presets": ["ELBOW"], "sides": ["L"], "naming": "UE5"})
    check("snap_stored_on_mesh_data", "angelo_tc_weights" in mesh9.data and "angelo_tc_topo_hash" in mesh9.data)
    rm9 = _run_op({"operation": "REMOVE", "armature": arm9.name, "meshes": [mesh9.name], "remove_scope": "CORRECTIVES"})
    check("remove_correctives_exact_weights", rm9.get("ok") and _snapshot_deform_weights(mesh9, arm9) == pre9)
    check("remove_correctives_clears_snap", "angelo_tc_weights" not in mesh9.data and "angelo_tc_weights" not in mesh9 and "angelo_tc_topo_hash" not in mesh9.data)

    # 6d. Atomic REMOVE refusal on changed topology (must NOT strip drivers/bones on refusal!)
    sc10, arm10, mesh10 = _build_ue5_humanoid_fixture(misaligned_hand=False)
    _run_op({"operation": "BUILD_TWIST", "armature": arm10.name, "meshes": [mesh10.name], "limbs": ["FOREARM"], "sides": ["L"], "twist_count": 2, "naming": "UE5"})
    drv_cnt_before = len(arm10.animation_data.drivers)
    bm10 = bmesh.new()
    bm10.from_mesh(mesh10.data)
    bm10.verts.ensure_lookup_table()
    bmesh.ops.delete(bm10, geom=[bm10.verts[0]], context="VERTS")
    bm10.to_mesh(mesh10.data)
    bm10.free()
    rm10_fail = _run_op({"operation": "REMOVE", "armature": arm10.name, "meshes": [mesh10.name], "remove_scope": "ALL", "force_merge_back": False})
    check("atomic_remove_refuses_topo_change", not rm10_fail.get("ok"), str(rm10_fail))
    check("atomic_remove_preserves_drivers_and_bones", len(arm10.animation_data.drivers) == drv_cnt_before and "lowerarm_twist_01_l" in arm10.data.bones)
    rm10_force = _run_op({"operation": "REMOVE", "armature": arm10.name, "meshes": [mesh10.name], "remove_scope": "ALL", "force_merge_back": True})
    check("force_merge_back_succeeds", rm10_force.get("ok") and "lowerarm_twist_01_l" not in arm10.data.bones)

    # 6e. DIAGNOSE preserves unkeyed pose tweaks AND scene frame even when active Action exists
    sc11, arm11, mesh11 = _build_ue5_humanoid_fixture(misaligned_hand=False)
    pb_h11 = arm11.pose.bones["hand_l"]
    pb_h11.rotation_mode = "XYZ"
    for fr, deg in ((1, 0.0), (10, 45.0)):
        sc11.frame_set(fr)
        pb_h11.rotation_euler = (0.0, math.radians(deg), 0.0)
        pb_h11.keyframe_insert("rotation_euler", frame=fr)
    sc11.frame_set(4)
    pb_ua11 = arm11.pose.bones["upperarm_l"]
    tweak_mat = Matrix.Rotation(math.radians(33.0), 4, "X")
    pb_ua11.matrix_basis = tweak_mat.copy()
    bpy.context.view_layer.update()
    diag11 = _run_op({"operation": "DIAGNOSE", "armature": arm11.name, "meshes": [mesh11.name], "limbs": ["FOREARM"], "sides": ["L"]})
    check("diagnose_ok_with_action", diag11.get("ok"))
    mat_diff = max(abs(pb_ua11.matrix_basis[r][c] - tweak_mat[r][c]) for r in range(4) for c in range(4))
    check("diagnose_preserves_unkeyed_pose_and_frame", sc11.frame_current == 4 and mat_diff < 1e-5, f"fr={sc11.frame_current} diff={mat_diff}")

    # 6f. Corrective bone name collision safety (untagged user bone untouched, _tc placed before side suffix)
    bpy.context.view_layer.objects.active = arm11
    bpy.ops.object.mode_set(mode="EDIT")
    cb_user = arm11.data.edit_bones.new("corr_elbow_out_l")
    cb_user.head, cb_user.tail, cb_user.use_deform = Vector((0.46, 0.0, 1.35)), Vector((0.46, 0.0, 1.45)), False
    bpy.ops.object.mode_set(mode="OBJECT")
    bc11 = _run_op({"operation": "BUILD_CORRECTIVES", "armature": arm11.name, "meshes": [mesh11.name], "presets": ["ELBOW"], "sides": ["L"], "naming": "UE5"})
    check("corr_name_collision_ok", bc11.get("ok"), str(bc11))
    check("corr_name_collision_user_untouched", arm11.data.bones["corr_elbow_out_l"].get("angelo_tc_role") is None and not arm11.data.bones["corr_elbow_out_l"].use_deform)
    check("corr_name_collision_tc_suffix_before_side", "corr_elbow_out_tc_l" in arm11.data.bones)

    # 6g. Operator target_tab RNA property registered cleanly
    op_rna = bpy.ops.angelo.skin_voxel_card.get_rna_type()
    check("skin_voxel_card_has_target_tab_prop", "target_tab" in op_rna.properties, str(list(op_rna.properties.keys())))

    REPORT.write_text(json.dumps({"success": True, "checks": RESULTS}, indent=2), encoding="utf-8")
    print("ANGELO_TWIST_CORRECTIVE_E2E_OK")


if __name__ == "__main__":
    try:
        _run_suite()
    except Exception:
        traceback.print_exc()
        REPORT.write_text(json.dumps({"success": False, "checks": RESULTS}, indent=2), encoding="utf-8")
        sys.exit(1)
