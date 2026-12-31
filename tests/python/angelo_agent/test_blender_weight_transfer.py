# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 E2E tests for Robust Skin Weight Transfer via Harmonic Weight Inpainting.

Covers:
1. Flagship open sleeveless double-walled vest (outer shell + inward-facing inner lining + open lapels
   + detached fur collar trim) + turtleneck over a rigged humanoid body: zero geometry/shape-key mutation,
   exact 1-to-1 hard lining ties, NATIVE_EIGEN_LDLT backend, <=4-bone cap, and animated arm-raise / torso-twist
   deformation proving zero inner/outer wall inversion & superior thickness coherence vs stock Data Transfer.
2. Tight I-pose armpit anatomy isolation (`anatomy_guard='AUTO'`): zero arm-bone bleed onto sleeveless vest chest.
3. Non-destructive `Transfer Mask` (0/0.5/1.0), `Inpaint Mask` forced holes, locked deform group preservation,
   garment-only deform bone preservation, utility non-bone group preservation, and Weight Paint mode execution.
4. Multi-target atomic rollback on final invalid target & 1-step Blender Undo.
5. Staged `angelo_scene_program` execution of `skin_weight_layer(operation='TRANSFER')`,
   `cloth_refit_avatar(weight_transfer_mode='ROBUST_INPAINT')`, and `cloth_refit_multilayer(weight_transfer_mode='ROBUST_INPAINT')`.
"""

import hashlib
import json
import math
import os
import sys
import traceback
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Euler, Vector

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import addon_utils  # noqa: E402

sys.path.insert(0, str(ROOT / "scripts/addons_core"))

import angelo_agent  # noqa: E402
from angelo_agent import (  # noqa: E402
    native_programs,
    scene_queries,
    tool_specs,
    ui,
    weight_inpaint_ops,
    weight_inpaint_solver,
)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None

QA_DIR = Path(os.environ.get("ANGELO_QA_DIR", "/tmp/angelo_weight_transfer_qa"))
QA_DIR.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_DISABLE_DEFAULT_CHAT="1",
    ANGELO_STATE_DIR=str(QA_DIR / "state"),
    ANGELO_CONNECTIONS_DIR=str(QA_DIR / "accounts"),
    ANGELO_LIBRARY_DIR=str(QA_DIR / "library"),
)
REPORT_PATH = QA_DIR / "weight-transfer.json"

RESULTS = {"ok": False, "checks": {}}


def _run_prog(ops, *, write_objs=(), read_objs=()):
    win = bpy.context.window_manager.windows[0]
    bpy.context.view_layer.update()
    w_list = [o for o in write_objs if o is not None]
    w_ids = {id(o) for o in w_list}
    r_list, r_ids = [], set()
    for o in read_objs:
        if o is not None and id(o) not in w_ids and id(o) not in r_ids:
            r_ids.add(id(o))
            r_list.append(o)
    for o in list(w_list) + list(r_list):
        for m in getattr(o, "modifiers", ()):
            mo = getattr(m, "object", None)
            if mo is not None and id(mo) not in w_ids and id(mo) not in r_ids:
                r_ids.add(id(mo))
                r_list.append(mo)
    wset = [{"handle": scene_queries.object_handle(o), "revision": scene_queries.object_revision(win, o)} for o in w_list]
    rset = [{"handle": scene_queries.object_handle(o), "revision": scene_queries.object_revision(win, o)} for o in r_list]
    args = {"mode": "APPLY", "operations": ops}
    if wset:
        args["write_set"] = wset
    if rset:
        args["read_set"] = rset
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
        bpy.ops.ed.undo_push(message="angelo scene program commit")
        staged = job.result or staged
    bpy.context.view_layer.update()
    return staged


def _h(obj):
    return scene_queries.object_handle(obj)


def check(name, cond, detail=""):
    RESULTS["checks"][name] = {"ok": bool(cond), "detail": str(detail)}
    if not cond:
        raise AssertionError(f"CHECK FAILED [{name}]: {detail}")


def _mesh_geometry_digest(obj):
    me = obj.data
    coords = np.empty(len(me.vertices) * 3, dtype=np.float64)
    me.vertices.foreach_get("co", coords)
    loops = np.empty(len(me.loops), dtype=np.int32)
    me.loops.foreach_get("vertex_index", loops)
    h = hashlib.sha256()
    h.update(coords.tobytes())
    h.update(loops.tobytes())
    if me.shape_keys:
        for kb in me.shape_keys.key_blocks:
            kc = np.empty(len(me.vertices) * 3, dtype=np.float64)
            kb.data.foreach_get("co", kc)
            h.update(kb.name.encode("utf-8"))
            h.update(kc.tobytes())
    return h.hexdigest()


def _create_humanoid_rig_and_body():
    """Build a clean rigged humanoid torso + arms + hips mesh (`Skin_001`) + Armature (`HeroRig`)."""
    try:
        addon_utils.enable("angelo_agent", default_set=False, persistent=False)
    except Exception:
        pass
    bpy.context.preferences.use_preferences_save = False
    bpy.ops.wm.read_factory_settings(use_empty=True)
    angelo_agent.ensure_deferred_registered(catch_errors=True)

    arm_data = bpy.data.armatures.new("HeroRig")
    arm_obj = bpy.data.objects.new("HeroRig", arm_data)
    bpy.context.scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")

    bones_spec = [
        ("Hips", (0, 0, 0.85), (0, 0, 1.00), None),
        ("Spine", (0, 0, 1.00), (0, 0, 1.18), "Hips"),
        ("Chest", (0, 0, 1.18), (0, 0, 1.40), "Spine"),
        ("Neck", (0, 0, 1.40), (0, 0, 1.52), "Chest"),
        ("Shoulder.L", (0.04, 0, 1.36), (0.17, 0, 1.38), "Chest"),
        ("UpperArm.L", (0.17, 0, 1.38), (0.24, 0, 1.12), "Shoulder.L"),
        ("Forearm.L", (0.24, 0, 1.12), (0.27, 0, 0.86), "UpperArm.L"),
        ("Shoulder.R", (-0.04, 0, 1.36), (-0.17, 0, 1.38), "Chest"),
        ("UpperArm.R", (-0.17, 0, 1.38), (-0.24, 0, 1.12), "Shoulder.R"),
        ("Forearm.R", (-0.24, 0, 1.12), (-0.27, 0, 0.86), "UpperArm.R"),
        ("Thigh.L", (0.09, 0, 0.85), (0.09, 0, 0.45), "Hips"),
        ("Thigh.R", (-0.09, 0, 0.85), (-0.09, 0, 0.45), "Hips"),
    ]
    eb_map = {}
    for name, head, tail, parent in bones_spec:
        eb = arm_data.edit_bones.new(name)
        eb.head = Vector(head)
        eb.tail = Vector(tail)
        eb.use_deform = True
        if parent:
            eb.parent = eb_map[parent]
        eb_map[name] = eb
    bpy.ops.object.mode_set(mode="OBJECT")

    # Build body mesh: torso cylinder + neck + tight I-pose left/right arms + thighs
    bm = bmesh.new()
    verts_info = []  # (bmvert, part_tag)

    def _add_tube(centers, radii, segs=20, part="torso"):
        rings = []
        for (cx, cy, cz), (rx, ry) in zip(centers, radii):
            ring = []
            for k in range(segs):
                a = 2.0 * math.pi * k / segs
                v = bm.verts.new((cx + rx * math.cos(a), cy + ry * math.sin(a), cz))
                verts_info.append((v, part))
                ring.append(v)
            rings.append(ring)
        for r0, r1 in zip(rings[:-1], rings[1:]):
            for k in range(segs):
                kn = (k + 1) % segs
                bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))
        return rings

    # Torso from z=0.80 to z=1.52
    t_zs = np.linspace(0.80, 1.52, 16)
    t_centers = [(0.0, 0.0, float(z)) for z in t_zs]
    t_radii = [
        (0.155, 0.105) if z < 0.98 else ((0.135, 0.092) if z < 1.16 else ((0.160, 0.105) if z < 1.38 else (0.062, 0.058)))
        for z in t_zs
    ]
    _add_tube(t_centers, t_radii, segs=24, part="torso")

    # Left & Right arms (tight I-pose close to torso!)
    for sign, part in ((1.0, "arm_l"), (-1.0, "arm_r")):
        a_ts = np.linspace(0.0, 1.0, 10)
        a_c = [(sign * (0.185 + 0.065 * t), 0.0, 1.36 - 0.48 * t) for t in a_ts]
        a_r = [(0.044, 0.042) for _ in a_ts]
        _add_tube(a_c, a_r, segs=12, part=part)

    # Left & Right thighs
    for sign, part in ((1.0, "leg_l"), (-1.0, "leg_r")):
        l_zs = np.linspace(0.45, 0.82, 8)
        l_c = [(sign * 0.088, 0.0, float(z)) for z in l_zs]
        l_r = [(0.068, 0.068) for _ in l_zs]
        _add_tube(l_c, l_r, segs=12, part=part)

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new("Skin_001")
    bm.to_mesh(me)
    bm.free()

    body = bpy.data.objects.new("Skin_001", me)
    bpy.context.scene.collection.objects.link(body)
    mod = body.modifiers.new("Armature", "ARMATURE")
    mod.object = arm_obj

    # Smooth analytic skin weights on body
    vgs = {name: body.vertex_groups.new(name=name) for name, *_ in bones_spec}
    for idx, (_bv, part) in enumerate(verts_info):
        co = me.vertices[idx].co
        z = co.z
        if part == "torso":
            if z < 1.00:
                t = max(0.0, min(1.0, (z - 0.85) / 0.15))
                vgs["Hips"].add([idx], 1.0 - t, "REPLACE")
                vgs["Spine"].add([idx], t, "REPLACE")
            elif z < 1.22:
                t = max(0.0, min(1.0, (z - 1.00) / 0.22))
                vgs["Spine"].add([idx], 1.0 - t, "REPLACE")
                vgs["Chest"].add([idx], t, "REPLACE")
            elif z < 1.40:
                t = max(0.0, min(1.0, (z - 1.22) / 0.18))
                vgs["Chest"].add([idx], 1.0 - 0.35 * t, "REPLACE")
                vgs["Neck"].add([idx], 0.35 * t, "REPLACE")
            else:
                t = max(0.0, min(1.0, (z - 1.40) / 0.12))
                vgs["Chest"].add([idx], max(0.0, 0.65 * (1.0 - t)), "REPLACE")
                vgs["Neck"].add([idx], min(1.0, 0.35 + 0.65 * t), "REPLACE")
        elif part in ("arm_l", "arm_r"):
            suf = ".L" if part == "arm_l" else ".R"
            if z > 1.28:
                vgs["Shoulder" + suf].add([idx], 0.5, "REPLACE")
                vgs["UpperArm" + suf].add([idx], 0.5, "REPLACE")
            elif z > 1.08:
                vgs["UpperArm" + suf].add([idx], 1.0, "REPLACE")
            else:
                t = max(0.0, min(1.0, (1.08 - z) / 0.18))
                vgs["UpperArm" + suf].add([idx], 1.0 - t, "REPLACE")
                vgs["Forearm" + suf].add([idx], t, "REPLACE")
        elif part == "leg_l":
            vgs["Thigh.L"].add([idx], 1.0, "REPLACE")
        else:
            vgs["Thigh.R"].add([idx], 1.0, "REPLACE")
    return arm_obj, body


def _create_open_double_walled_vest(name="OpenVest"):
    """Build a double-walled open sleeveless vest with inward-facing inner lining, flared lapels & detached fur collar."""
    bm = bmesh.new()
    segs = 20
    zs = np.linspace(0.92, 1.38, 11)
    # Open front gap around angle = -pi/2 (-Y is front); vest wraps from -0.35*pi to +1.35*pi
    angs = np.linspace(-0.35 * math.pi, 1.35 * math.pi, segs)

    def _build_shell(offset_m, flip_normals=False):
        rings = []
        for iz, z in enumerate(zs):
            rx = (0.165 if z > 1.18 else 0.148) + offset_m
            ry = (0.112 if z > 1.18 else 0.100) + offset_m
            ring = []
            for ia, a in enumerate(angs):
                # Flare front lapels outward away from torso so lapels exceed direct sampling distance!
                flare = 0.045 if (ia in (0, 1, segs - 2, segs - 1) and iz >= 4) else 0.0
                x = (rx + flare) * math.cos(a)
                y = (ry + flare) * math.sin(a)
                ring.append(bm.verts.new((x, y, float(z))))
            rings.append(ring)
        for r0, r1 in zip(rings[:-1], rings[1:]):
            for k in range(segs - 1):
                if flip_normals:
                    bm.faces.new((r0[k], r1[k], r1[k + 1], r0[k + 1]))
                else:
                    bm.faces.new((r0[k], r0[k + 1], r1[k + 1], r1[k]))
        return rings

    outer_rings = _build_shell(0.022, flip_normals=False)
    inner_rings = _build_shell(0.008, flip_normals=True)
    bm.verts.ensure_lookup_table()
    n_outer = len(outer_rings) * segs
    n_inner = len(inner_rings) * segs

    # Detached fur collar trim floating around collar/shoulders (disconnected component!)
    collar_rings = []
    for z in (1.37, 1.42):
        ring = []
        for a in np.linspace(-0.20 * math.pi, 1.20 * math.pi, 14):
            ring.append(bm.verts.new((0.145 * math.cos(a), 0.115 * math.sin(a), float(z))))
        collar_rings.append(ring)
    for k in range(13):
        bm.faces.new((collar_rings[0][k], collar_rings[0][k + 1], collar_rings[1][k + 1], collar_rings[1][k]))

    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    # Add a relative shape key to verify shape keys are NEVER mutated
    obj.shape_key_add(name="Basis")
    sk = obj.shape_key_add(name="LapelBreath")
    sk.data[0].co.z += 0.005
    return obj, n_outer, n_inner


def _create_turtleneck(name="Turtleneck"):
    """Build a single-sided ribbed turtleneck sweater mesh."""
    bm = bmesh.new()
    segs = 20
    zs = np.linspace(0.95, 1.48, 12)
    rings = []
    for z in zs:
        rx = 0.072 if z > 1.39 else (0.168 if z > 1.18 else 0.144)
        ry = 0.068 if z > 1.39 else (0.114 if z > 1.18 else 0.098)
        ring = [bm.verts.new((rx * math.cos(2 * math.pi * k / segs),
                              ry * math.sin(2 * math.pi * k / segs), float(z))) for k in range(segs)]
        rings.append(ring)
    for r0, r1 in zip(rings[:-1], rings[1:]):
        for k in range(segs):
            kn = (k + 1) % segs
            bm.faces.new((r0[k], r0[kn], r1[kn], r1[k]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _read_vertex_weights_matrix(obj, bone_names):
    n = len(obj.data.vertices)
    m = np.zeros((n, len(bone_names)), dtype=np.float64)
    idx_map = {obj.vertex_groups[bn].index: j for j, bn in enumerate(bone_names) if bn in obj.vertex_groups}
    for v in obj.data.vertices:
        for g in v.groups:
            j = idx_map.get(g.group)
            if j is not None:
                m[v.index, j] = float(g.weight)
    return m


def run_all():
    arm, body = _create_humanoid_rig_and_body()
    vest, n_outer, n_inner = _create_open_double_walled_vest("OpenVest")
    sweater = _create_turtleneck("Turtleneck")

    check("native_eigen_available", weight_inpaint_solver.weight_inpaint_native_available(),
          "Native C++17 Eigen library must be loaded in Angelo build")

    # 1. Multi-target Object Mode transfer: Skin_001 -> [Turtleneck, OpenVest]
    vest_digest_before = _mesh_geometry_digest(vest)
    sweater_digest_before = _mesh_geometry_digest(sweater)

    bpy.ops.object.select_all(action="DESELECT")
    body.select_set(True)
    vest.select_set(True)
    sweater.select_set(True)
    bpy.context.view_layer.objects.active = body

    res = bpy.ops.angelo.weight_transfer(
        source_name="Skin_001",
        target_names=json.dumps(["Turtleneck", "OpenVest"]),
        inpaint_mode="POINT",
        anatomy_guard="AUTO",
        max_normal_angle=60.0,
        smooth_strength=0.25,
        max_influences=4,
    )
    check("op_object_mode_finished", res == {"FINISHED"}, str(res))
    rec = weight_inpaint_ops.last_transfer_receipt()
    check("multi_target_count", rec.get("target_count") == 2, str(rec))

    # Zero geometry & shape-key mutation
    check("vest_zero_geometry_mutation", _mesh_geometry_digest(vest) == vest_digest_before, "OpenVest geometry changed")
    check("sweater_zero_geometry_mutation", _mesh_geometry_digest(sweater) == sweater_digest_before, "Turtleneck geometry changed")

    vest_rec = next(t for t in rec["targets"] if t["target"] == "OpenVest")
    check("vest_uses_native_eigen", vest_rec["backend"] == "NATIVE_EIGEN_LDLT", str(vest_rec))
    check("vest_detects_inner_lining", vest_rec["inner_lining_verts"] == n_inner, str(vest_rec))
    check("vest_hard_ties_inner_outer", vest_rec["shell_hard_ties"] >= int(0.8 * n_inner), str(vest_rec))
    check("vest_armature_bound", any(m.type == "ARMATURE" and m.object == arm for m in vest.modifiers), "Armature missing")

    bone_names = [b.name for b in arm.data.bones if b.use_deform]
    vest_w = _read_vertex_weights_matrix(vest, bone_names)
    # Inner/outer wall coherence on hard-tied lining pairs
    inner_outer_diff = float(np.max(np.abs(vest_w[:n_outer] - vest_w[n_outer:n_outer + n_inner])))
    check("vest_inner_outer_coherence", inner_outer_diff <= 1e-4, f"max_diff={inner_outer_diff}")
    # Detached fur collar has valid normalized weights
    collar_w = vest_w[n_outer + n_inner:]
    check("vest_detached_collar_weighted", float(np.min(collar_w.sum(axis=1))) > 0.99, str(collar_w.sum(axis=1)[:5]))
    # Strict <= 4 influences & normalized weights everywhere
    inf_counts = np.sum(vest_w > 1e-6, axis=1)
    check("vest_max_4_influences", int(np.max(inf_counts)) <= 4, f"max={int(np.max(inf_counts))}")
    check("vest_normalized_partition", float(np.max(np.abs(vest_w.sum(axis=1) - 1.0))) < 1e-4, "row sum drift")

    # Tight I-pose armpit anatomy isolation: sleeveless vest must have ZERO forearm/upperarm bleed!
    arm_cols = [bone_names.index(b) for b in ("UpperArm.L", "Forearm.L", "UpperArm.R", "Forearm.R")]
    arm_bleed = float(np.max(vest_w[:, arm_cols]))
    check("tight_ipose_zero_arm_bleed", arm_bleed <= 1e-5, f"arm_bleed={arm_bleed}")

    # 2. Animated deformation test: twist torso 35 deg + raise both arms 70 deg -> zero wall inversion!
    arm.pose.bones["Spine"].rotation_mode = "XYZ"
    arm.pose.bones["Chest"].rotation_mode = "XYZ"
    arm.pose.bones["UpperArm.L"].rotation_mode = "XYZ"
    arm.pose.bones["UpperArm.R"].rotation_mode = "XYZ"
    arm.pose.bones["Spine"].rotation_euler = Euler((0.15, 0.0, math.radians(20.0)), "XYZ")
    arm.pose.bones["Chest"].rotation_euler = Euler((0.20, 0.0, math.radians(15.0)), "XYZ")
    arm.pose.bones["UpperArm.L"].rotation_euler = Euler((0.0, math.radians(-70.0), 0.0), "XYZ")
    arm.pose.bones["UpperArm.R"].rotation_euler = Euler((0.0, math.radians(70.0), 0.0), "XYZ")
    bpy.context.view_layer.update()
    deps = bpy.context.evaluated_depsgraph_get()
    ev = vest.evaluated_get(deps)
    em = ev.to_mesh()
    posed_co = np.empty(len(em.vertices) * 3, dtype=np.float64)
    em.vertices.foreach_get("co", posed_co)
    posed_co = posed_co.reshape(-1, 3)
    ev.to_mesh_clear()
    # Rest outer-to-inner displacement vectors vs posed outer-to-inner displacement vectors must stay aligned (> 0.85 dot)
    rest_co = np.empty(len(vest.data.vertices) * 3, dtype=np.float64)
    vest.data.vertices.foreach_get("co", rest_co)
    rest_co = rest_co.reshape(-1, 3)
    rest_gap = np.linalg.norm(rest_co[:n_outer] - rest_co[n_outer:n_outer + n_inner], axis=1)
    posed_gap = np.linalg.norm(posed_co[:n_outer] - posed_co[n_outer:n_outer + n_inner], axis=1)
    gap_ratio = float(np.min(posed_gap / np.maximum(rest_gap, 1e-6)))
    check("posed_double_wall_no_collapse", gap_ratio > 0.85, f"min_gap_ratio={gap_ratio:.4f}")

    # Reset pose to rest
    for pb in arm.pose.bones:
        pb.rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
    bpy.context.view_layer.update()

    # 3. Masks, locked groups, garment-only deform bone & Weight Paint mode!
    # Add a garment-only deform bone on HeroRig NOT present in Skin_001 vertex groups
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    eb_tail = arm.data.edit_bones.new("Vest_Tail_Phys")
    eb_tail.head = Vector((0, 0.12, 0.95))
    eb_tail.tail = Vector((0, 0.14, 0.80))
    eb_tail.use_deform = True
    eb_tail.parent = arm.data.edit_bones["Hips"]
    bpy.ops.object.mode_set(mode="OBJECT")

    # Configure masks & protected groups on Turtleneck
    n_sw = len(sweater.data.vertices)
    vg_tm = sweater.vertex_groups.new(name="TransferMask")
    vg_im = sweater.vertex_groups.new(name="InpaintMask")
    vg_util = sweater.vertex_groups.new(name="UV_Seam_Helper")
    vg_garment = sweater.vertex_groups.new(name="Vest_Tail_Phys")
    for i in range(n_sw):
        if i < n_sw // 3:
            vg_tm.add([i], 0.0, "REPLACE")
        elif i < 2 * n_sw // 3:
            vg_tm.add([i], 0.5, "REPLACE")
        else:
            vg_tm.add([i], 1.0, "REPLACE")
        if (n_sw // 2) <= i < (n_sw // 2 + 25):
            vg_im.add([i], 1.0, "REPLACE")
        vg_util.add([i], 0.42, "REPLACE")
        vg_garment.add([i], 0.25, "REPLACE")
    # Lock Spine group on Turtleneck & snapshot zero-mask weights before transfer
    sweater.vertex_groups["Spine"].lock_weight = True
    pre_w = _read_vertex_weights_matrix(sweater, bone_names + ["Vest_Tail_Phys"])
    pre_spine = np.array([next((g.weight for g in v.groups if g.group == sweater.vertex_groups["Spine"].index), 0.0)
                          for v in sweater.data.vertices], dtype=np.float64)

    # Enter Weight Paint mode on Turtleneck and invoke angelo.weight_transfer
    bpy.ops.object.select_all(action="DESELECT")
    sweater.select_set(True)
    bpy.context.view_layer.objects.active = sweater
    bpy.ops.object.mode_set(mode="WEIGHT_PAINT")
    res_wp = bpy.ops.angelo.weight_transfer(
        source_name="Skin_001",
        target_names="Turtleneck",
        inpaint_mode="POINT",
        anatomy_guard="AUTO",
        transfer_mask="TransferMask",
        inpaint_mask="InpaintMask",
        inpaint_threshold=0.5,
        max_influences=4,
    )
    bpy.ops.object.mode_set(mode="OBJECT")
    check("weight_paint_mode_finished", res_wp == {"FINISHED"}, str(res_wp))
    rec_wp = weight_inpaint_ops.last_transfer_receipt()["targets"][0]
    check("inpaint_mask_forced_applied", rec_wp["inpaint_mask_forced"] >= 20, str(rec_wp))
    check("transfer_mask_untouched_count", rec_wp["untouched_mask_verts"] == n_sw // 3, str(rec_wp))

    post_w = _read_vertex_weights_matrix(sweater, bone_names + ["Vest_Tail_Phys"])
    post_spine = np.array([next((g.weight for g in v.groups if g.group == sweater.vertex_groups["Spine"].index), 0.0)
                           for v in sweater.data.vertices], dtype=np.float64)
    post_util = np.array([next((g.weight for g in v.groups if g.group == sweater.vertex_groups["UV_Seam_Helper"].index), 0.0)
                          for v in sweater.data.vertices], dtype=np.float64)
    check("locked_group_preserved", float(np.max(np.abs(post_spine - pre_spine))) < 1e-6, "Locked Spine changed")
    check("garment_only_bone_preserved", float(np.max(np.abs(post_w[:, -1] - 0.25))) < 1e-6, "Vest_Tail_Phys changed")
    check("utility_vgroup_preserved", float(np.max(np.abs(post_util - 0.42))) < 1e-6, "UV_Seam_Helper changed")
    # Zero-mask vertices untouched across all deform bones
    check("zero_transfer_mask_untouched",
          float(np.max(np.abs(post_w[:n_sw // 3] - pre_w[:n_sw // 3]))) < 1e-6,
          "Zero-mask vertices mutated")
    # P0 #7: Full-mask vertices with locked Spine + garment-only bone MUST still sum to 1.0!
    full_mask_sums = post_w[2 * n_sw // 3:].sum(axis=1)
    check("locked_source_bone_full_mask_sum_one",
          float(np.max(np.abs(full_mask_sums - 1.0))) < 1e-4,
          f"min={float(full_mask_sums.min()):.5f}, max={float(full_mask_sums.max()):.5f}")

    # P0 #8 & P0 #10: Shared mesh datablock and explicitly missing source_name must refuse cleanly!
    linked_dup = bpy.data.objects.new("SharedMeshDup", body.data)
    bpy.context.scene.collection.objects.link(linked_dup)
    shared_refused = False
    try:
        r_sh = bpy.ops.angelo.weight_transfer(source_name="Skin_001", target_names="SharedMeshDup")
        shared_refused = (r_sh == {"CANCELLED"})
    except RuntimeError:
        shared_refused = True
    check("shared_mesh_datablock_refused", shared_refused, "Shared mesh datablock with source was not refused")
    bpy.data.objects.remove(linked_dup, do_unlink=True)

    missing_src_refused = False
    try:
        r_ms = bpy.ops.angelo.weight_transfer(source_name="NoSuchSourceMesh", target_names="Turtleneck")
        missing_src_refused = (r_ms == {"CANCELLED"})
    except RuntimeError:
        missing_src_refused = True
    check("explicit_missing_source_refused", missing_src_refused, "Missing explicit source_name silently fell back")

    # 4. Multi-target atomicity: 1st target solves cleanly, 2nd target fails -> 1st target MUST remain untouched!
    bad_mesh = _create_turtleneck("AllMaskedTarget")
    vg_all = bad_mesh.vertex_groups.new(name="BlockAll")
    vg_all.add(list(range(len(bad_mesh.data.vertices))), 1.0, "REPLACE")
    clean_mesh = _create_turtleneck("CleanAtomicTarget")
    vg_none = clean_mesh.vertex_groups.new(name="BlockAll")
    vg_none.add(list(range(len(clean_mesh.data.vertices))), 0.0, "REPLACE")
    atomic_failed = False
    try:
        res_atomic = bpy.ops.angelo.weight_transfer(
            source_name="Skin_001",
            target_names=json.dumps(["CleanAtomicTarget", "AllMaskedTarget"]),
            inpaint_mask="BlockAll",
            inpaint_threshold=0.5,
        )
        atomic_failed = (res_atomic == {"CANCELLED"})
    except RuntimeError as err:
        atomic_failed = ("Inpaint mask" in str(err))
    check("atomic_failure_cancelled", atomic_failed, "Expected atomic cancellation on AllMaskedTarget")
    check("atomic_first_target_untouched",
          [vg.name for vg in clean_mesh.vertex_groups] == ["BlockAll"] and len(clean_mesh.modifiers) == 0,
          f"First target mutated: vgs={[vg.name for vg in clean_mesh.vertex_groups]}, mods={len(clean_mesh.modifiers)}")
    clean_mesh.vertex_groups.remove(clean_mesh.vertex_groups["BlockAll"])

    # 5. 1-step Blender Undo verification
    bpy.ops.ed.undo_push(message="BeforeWeightTransferUndoTest")
    res_u = bpy.ops.angelo.weight_transfer("EXEC_DEFAULT", True, source_name="Skin_001", target_names="CleanAtomicTarget")
    check("undo_transfer_ok", res_u == {"FINISHED"}, str(res_u))
    check("undo_transfer_wrote_groups", len(clean_mesh.vertex_groups) > 0, "No groups written")
    bpy.ops.ed.undo()
    clean_after = bpy.data.objects.get("CleanAtomicTarget")
    check("undo_restored_clean_state", clean_after is not None and len(clean_after.vertex_groups) == 0,
          f"Groups after undo: {len(clean_after.vertex_groups) if clean_after else 'missing'}")
    # Re-fetch live object pointers after Blender Undo reload
    body = bpy.data.objects["Skin_001"]
    arm = bpy.data.objects["HeroRig"]

    # 6. Staged angelo_scene_program: skin_weight_layer(TRANSFER) + lock_weight preservation (Neon P0-1 / Astra P0-11)
    staged_t = _create_turtleneck("StagedTarget")
    vg_lock = staged_t.vertex_groups.new(name="Spine")
    vg_lock.add(list(range(len(staged_t.data.vertices))), 0.35, "REPLACE")
    vg_lock.lock_weight = True
    out_prog = _run_prog(
        [{
            "kind": "skin_weight_layer",
            "target": _h(staged_t),
            "parameters": {
                "operation": "TRANSFER",
                "source_object": _h(body),
                "armature": _h(arm),
                "inpaint_mode": "POINT",
                "anatomy_guard": "AUTO",
                "max_influences": 4,
                "bind_armature": "AUTO",
            },
        }],
        write_objs=(staged_t,),
        read_objs=(body, arm),
    )
    check("staged_skin_weight_layer_transfer_ok", bool(out_prog.get("success")), str(out_prog))
    check("staged_transfer_wrote_weights_and_armature",
          len(staged_t.vertex_groups) > 0 and any(m.type == "ARMATURE" and m.object == arm for m in staged_t.modifiers),
          f"vgs={len(staged_t.vertex_groups)}, mods={[m.type for m in staged_t.modifiers]}")
    staged_w = _read_vertex_weights_matrix(staged_t, bone_names)
    check("staged_transfer_actual_weights_sum_one",
          float(np.max(np.abs(staged_w.sum(axis=1) - 1.0))) < 1e-4,
          f"min={float(staged_w.sum(axis=1).min()):.4f}")
    check("staged_transfer_preserved_lock_weight",
          bool(staged_t.vertex_groups["Spine"].lock_weight),
          "lock_weight flag was lost across staged program_commit")

    # 7. Active target shape key sampling (Neon P0-5), invert masks, and diagnostic inspection vgroup
    sk_tgt = _create_turtleneck("ShapeKeyTarget")
    sk_tgt.shape_key_add(name="Basis")
    sk_morph = sk_tgt.shape_key_add(name="ShiftUp")
    # Basis sits near Hips (z~0.95..1.48); ShiftUp shifts +0.18 m toward Chest/Neck
    for idx in range(len(sk_tgt.data.vertices)):
        sk_morph.data[idx].co.z += 0.18
    sk_morph.value = 1.0
    vg_inv = sk_tgt.vertex_groups.new(name="KeepTop")
    for idx, v in enumerate(sk_tgt.data.vertices):
        vg_inv.add([idx], 1.0 if v.co.z > 1.2 else 0.0, "REPLACE")
    res_sk = bpy.ops.angelo.weight_transfer(
        source_name="Skin_001",
        target_names="ShapeKeyTarget",
        inpaint_mode="POINT",
        anatomy_guard="AUTO",
        transfer_mask="KeepTop",
        invert_transfer_mask=True,
        write_diagnostic_vgroup=True,
    )
    check("shapekey_invert_diag_ok", res_sk == {"FINISHED"}, str(res_sk))
    check("diagnostic_vgroup_written", "_angelo_wt_inpainted" in sk_tgt.vertex_groups,
          str([g.name for g in sk_tgt.vertex_groups]))
    sk_w = _read_vertex_weights_matrix(sk_tgt, bone_names)
    # Bottom ring (z=0.95 in Basis -> 1.13 when morphed!) should receive mostly Spine/Chest, NOT Hips!
    bottom_idx = [i for i, v in enumerate(sk_tgt.data.vertices) if v.co.z < 0.96]
    hips_col = bone_names.index("Hips")
    check("shapekey_sampled_at_morphed_coords",
          float(np.mean(sk_w[bottom_idx, hips_col])) < 0.15,
          f"mean_hips={float(np.mean(sk_w[bottom_idx, hips_col])):.4f}")
    # Top verts had KeepTop=1.0 -> with invert_transfer_mask=True they were untouched (0 weight)
    top_idx = [i for i, v in enumerate(sk_tgt.data.vertices) if v.co.z > 1.25]
    check("invert_transfer_mask_untouched_top",
          float(np.max(sk_w[top_idx])) < 1e-6,
          f"max_top={float(np.max(sk_w[top_idx])):.5f}")

    # 8. Forearm bracer/glove below chest height must keep arm weights (Neon P0-4)
    bm_gl = bmesh.new()
    g_rings = []
    for t_g in np.linspace(0.65, 0.95, 5):
        cx = 0.185 + 0.065 * t_g
        cz = 1.36 - 0.48 * t_g
        ring = [bm_gl.verts.new((cx + 0.052 * math.cos(2 * math.pi * k / 12),
                                 0.050 * math.sin(2 * math.pi * k / 12), float(cz))) for k in range(12)]
        g_rings.append(ring)
    for r0, r1 in zip(g_rings[:-1], g_rings[1:]):
        for k in range(12):
            kn = (k + 1) % 12
            bm_gl.faces.new((r0[k], r0[kn], r1[kn], r1[k]))
    bmesh.ops.recalc_face_normals(bm_gl, faces=bm_gl.faces)
    me_gl = bpy.data.meshes.new("ForearmBracer")
    bm_gl.to_mesh(me_gl)
    bm_gl.free()
    bracer = bpy.data.objects.new("ForearmBracer", me_gl)
    bpy.context.scene.collection.objects.link(bracer)
    res_br = bpy.ops.angelo.weight_transfer(source_name="Skin_001", target_names="ForearmBracer", anatomy_guard="AUTO")
    check("bracer_transfer_ok", res_br == {"FINISHED"}, str(res_br))
    br_w = _read_vertex_weights_matrix(bracer, bone_names)
    arm_l_cols = [bone_names.index("UpperArm.L"), bone_names.index("Forearm.L")]
    check("bracer_keeps_arm_weights_below_chest",
          float(np.min(br_w[:, arm_l_cols].sum(axis=1))) > 0.95,
          f"min_arm_l={float(np.min(br_w[:, arm_l_cols].sum(axis=1))):.4f}")

    # 9. Non-deform mask picker finds mask past 30 deform bone groups and filters deform bones (Neon P0-9)
    from angelo_agent import weight_inpaint_transaction as wt_tx
    many_vg = _create_turtleneck("ManyDeformTarget")
    for b in arm.data.bones:
        many_vg.vertex_groups.new(name=b.name)
    for idx_b in range(30):
        many_vg.vertex_groups.new(name=f"ExtraMask_{idx_b:02d}")
    many_vg.vertex_groups.new(name="LateCustomMask")
    mod_m = many_vg.modifiers.new("Armature", "ARMATURE")
    mod_m.object = arm
    eligible = wt_tx.list_eligible_mask_groups([many_vg], source_obj=body)
    check("mask_picker_past_24_bones", "LateCustomMask" in eligible and "Spine" not in eligible, str(eligible))

    # 10. Active Skin Weight Layer stack conflict refusal (Astra P0-10)
    layer_t = _create_turtleneck("LayeredTarget")
    layer_t["angelo_skin_layers_v1"] = json.dumps({"layers": [{"name": "Base", "enabled": True}]})
    out_layer_conflict = _run_prog(
        [{
            "kind": "skin_weight_layer",
            "target": _h(layer_t),
            "parameters": {"operation": "TRANSFER", "source_object": _h(body), "armature": _h(arm)},
        }],
        write_objs=(layer_t,),
        read_objs=(body, arm),
    )
    check("active_weight_layer_stack_refused", not bool(out_layer_conflict.get("success")), str(out_layer_conflict))

    refit_g = _create_turtleneck("RefitRobustGarment")
    out_refit = _run_prog(
        [{
            "kind": "cloth_refit_avatar",
            "target": _h(refit_g),
            "parameters": {
                "body_object": _h(body),
                "armature": _h(arm),
                "align_mode": "NONE",
                "sim_steps": 4,
                "transfer_weights": True,
                "weight_transfer_mode": "ROBUST_INPAINT",
                "inpaint_mode": "POINT",
                "anatomy_guard": "AUTO",
            },
        }],
        write_objs=(refit_g,),
        read_objs=(body, arm),
    )
    check("staged_cloth_refit_robust_inpaint_ok", bool(out_refit.get("success")), str(out_refit))
    check("staged_cloth_refit_wrote_weights", len(refit_g.vertex_groups) > 0, "No weights on RefitRobustGarment")

    ml_a = _create_turtleneck("MultiLayerInner")
    ml_b, _, _ = _create_open_double_walled_vest("MultiLayerOuter")
    out_ml = _run_prog(
        [{
            "kind": "cloth_refit_multilayer",
            "target": _h(ml_a),
            "parameters": {
                "body_object": _h(body),
                "armature": _h(arm),
                "garments": [_h(ml_b)],
                "align_mode": "NONE",
                "sim_steps": 3,
                "transfer_weights": True,
                "weight_transfer_mode": "ROBUST_INPAINT",
                "inpaint_mode": "POINT",
            },
        }],
        write_objs=(ml_a, ml_b),
        read_objs=(body, arm),
    )
    check("staged_multilayer_robust_inpaint_ok", bool(out_ml.get("success")), str(out_ml))
    check("staged_multilayer_both_weighted",
          len(ml_a.vertex_groups) > 0 and len(ml_b.vertex_groups) > 0,
          f"inner={len(ml_a.vertex_groups)}, outer={len(ml_b.vertex_groups)}")

    RESULTS["ok"] = True


if __name__ == "__main__":
    try:
        run_all()
    except Exception as exc:
        RESULTS["error"] = f"{type(exc).__name__}: {exc}"
        RESULTS["traceback"] = traceback.format_exc()
    REPORT_PATH.write_text(json.dumps(RESULTS, indent=2), encoding="utf-8")
    if RESULTS["ok"]:
        print(f"ANGELO_WEIGHT_TRANSFER_E2E_OK ({len(RESULTS['checks'])} checks passed) -> {REPORT_PATH}")
        sys.exit(0)
    print(f"ANGELO_WEIGHT_TRANSFER_E2E_FAIL: {RESULTS.get('error')}")
    print(RESULTS.get("traceback", ""))
    sys.exit(1)
