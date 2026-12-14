# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native background-Blender 5.3 integration suite for Profile-Free Avatar Clothing Refit.

Verifies end-to-end in real Blender:
1. Profile-free refit matrix across 3 held-out avatar body proportions (Tall A-pose, Medium A-pose,
   Compact/Stylized T-pose with unnamed bones) x 3 garment types (fitted top, pleated skirt,
   sleeved jacket with 3 disconnected rigid button islands) with ZERO conversion profiles.
2. Rigid button islands keep rigid geometry & uniform non-shearing bone weights; max-4-bone cap
   and unit weight normalization hold on every garment vertex.
3. Multi-pose movement-clipping detection & repair (HYBRID rest push, pose-driven CORRECTIVE
   Shape Keys with live drivers, and non-destructive angelo_covered BODY_MASK).
4. Blendshape / Shape Key export (Refit_<Avatar> preserving Basis + Original_Fit + body
   shape_key_sync drivers) and Avatar Toggle round-trip (toggling clothes OFF un-hides body skin).
5. Full transactional ``angelo_scene_program`` preview + commit + Undo + linked-data refusal.

Run through ``run_native_suites.py --include test_blender_cloth_refit``; check ``cloth-refit.json``.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: never sees a real provider login.

import json
import math
import tempfile
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bmesh  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Matrix, Vector  # noqa: E402
from mathutils.bvhtree import BVHTree  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-cloth-refit-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)

from angelo_agent import (  # noqa: E402
    native_programs,
    scene_queries,
    shape_key_classify,
    tool_specs,
    ui,
)

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

from angelo_agent import cloth_refit_ops as refit_ops  # noqa: E402

REPORT = OUT / "cloth-refit.json"
state = {"success": False, "checks": {}, "measured": {}}


def check(name, condition, detail=None):
    state["checks"][name] = bool(condition)
    if detail is not None:
        state["measured"][name] = detail
    assert condition, "FAILED CHECK %s (%r)" % (name, detail)


def _clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.view_layer.update()


def _add_loft_tube(bm, rings_pts, cap_bottom=True, cap_top=True):
    """Add a closed or open lofted quad tube from list of vertex rings."""
    ring_verts = [[bm.verts.new(Vector(p)) for p in ring] for ring in rings_pts]
    n_seg = len(rings_pts[0])
    for r in range(len(ring_verts) - 1):
        a, b = ring_verts[r], ring_verts[r + 1]
        for s in range(n_seg):
            s1 = (s + 1) % n_seg
            bm.faces.new((a[s], a[s1], b[s1], b[s]))
    if cap_bottom and len(ring_verts[0]) >= 3:
        bm.faces.new(list(reversed(ring_verts[0])))
    if cap_top and len(ring_verts[-1]) >= 3:
        bm.faces.new(list(ring_verts[-1]))
    return ring_verts


def build_rigged_avatar(name, *, height=1.60, torso_rx=0.14, torso_ry=0.10, hip_rx=0.16,
                        arm_angle_deg=40.0, unnamed_bones=False, add_shape_keys=False):
    """Build a watertight manifold procedural humanoid avatar + weighted armature."""
    z_crotch = 0.46 * height
    z_hip = 0.52 * height
    z_waist = 0.62 * height
    z_chest = 0.72 * height
    z_sh = 0.80 * height
    z_neck = 0.84 * height
    z_head = 0.92 * height

    bm = bmesh.new()
    segs = 18
    # Main torso + neck + head tube
    profile = [
        (z_crotch - 0.02 * height, hip_rx * 0.88, torso_ry * 0.95),
        (z_hip, hip_rx, torso_ry * 1.05),
        (z_waist, torso_rx * 0.80, torso_ry * 0.84),
        (z_chest, torso_rx * 1.08, torso_ry * 1.18),
        (z_sh, torso_rx * 1.15, torso_ry * 0.96),
        (z_neck, torso_rx * 0.36, torso_ry * 0.38),
        (z_head, torso_rx * 0.72, torso_ry * 0.85),
        (height, torso_rx * 0.15, torso_ry * 0.15),
    ]
    rings = []
    for z, rx, ry in profile:
        rings.append([(rx * math.cos(2.0 * math.pi * s / segs), ry * math.sin(2.0 * math.pi * s / segs), z) for s in range(segs)])
    _add_loft_tube(bm, rings, cap_bottom=True, cap_top=True)

    # Legs
    leg_x = hip_rx * 0.46
    leg_r = hip_rx * 0.33
    for sign in (-1.0, 1.0):
        l_rings = []
        for s_i in range(7):
            t = s_i / 6.0
            z = t * (z_crotch + 0.02 * height)
            rad = leg_r * (0.62 + 0.38 * t)
            l_rings.append([(sign * leg_x + rad * math.cos(2.0 * math.pi * k / 12), rad * math.sin(2.0 * math.pi * k / 12), z) for k in range(12)])
        _add_loft_tube(bm, l_rings, cap_bottom=True, cap_top=True)

    # Arms at arm_angle_deg below horizontal
    ang = math.radians(arm_angle_deg)
    sh_x = torso_rx * 1.12
    arm_len = 0.32 * height
    arm_r = max(0.028, torso_ry * 0.38)
    for sign in (-1.0, 1.0):
        a_rings = []
        axis_x = sign * math.cos(ang)
        axis_z = -math.sin(ang)
        up_x = sign * math.sin(ang)
        up_z = math.cos(ang)
        for s_i in range(7):
            u = (s_i / 6.0) * arm_len
            cx = sign * sh_x + u * axis_x
            cz = z_sh + u * axis_z
            r = arm_r * (1.0 - 0.25 * (s_i / 6.0))
            ring = []
            for k in range(10):
                th = 2.0 * math.pi * k / 10
                ca, sa = math.cos(th), math.sin(th)
                ring.append((cx + r * sa * up_x, r * ca, cz + r * sa * up_z))
            a_rings.append(ring)
        _add_loft_tube(bm, a_rings, cap_bottom=True, cap_top=True)

    bm.normal_update()
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name + "_Mesh")
    bm.to_mesh(mesh)
    bm.free()
    body = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(body)

    if add_shape_keys:
        body.shape_key_add(name="Basis", from_mix=False)
        chest_k = body.shape_key_add(name="Chest_Full", from_mix=False)
        waist_k = body.shape_key_add(name="Waist_Slim", from_mix=False)
        for i, v in enumerate(mesh.vertices):
            if abs(v.co.z - z_chest) < 0.08 * height and v.co.y < 0.0:
                chest_k.data[i].co.y -= 0.025
            if abs(v.co.z - z_waist) < 0.06 * height:
                waist_k.data[i].co.x *= 0.88
                waist_k.data[i].co.y *= 0.88

    # Build 15-bone humanoid armature (optionally completely unnamed to prove zero profile reliance!)
    arm_data = bpy.data.armatures.new(name + "_ArmData")
    arm = bpy.data.objects.new(name + "_Rig", arm_data)
    bpy.context.scene.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")

    ua_len, fa_len = 0.16 * height, 0.14 * height
    el_x = sh_x + ua_len * math.cos(ang)
    el_z = z_sh - ua_len * math.sin(ang)
    wr_x = el_x + fa_len * math.cos(ang)
    wr_z = el_z - fa_len * math.sin(ang)

    raw_bones = [
        ("hips", None, (0, 0, z_hip - 0.03 * height), (0, 0, z_waist - 0.02 * height)),
        ("spine", "hips", (0, 0, z_waist - 0.02 * height), (0, 0, z_chest - 0.02 * height)),
        ("chest", "spine", (0, 0, z_chest - 0.02 * height), (0, 0, z_sh)),
        ("neck", "chest", (0, 0, z_sh), (0, 0, z_neck + 0.02 * height)),
        ("head", "neck", (0, 0, z_neck + 0.02 * height), (0, 0, height)),
        ("clavicle.L", "chest", (0.02 * height, 0, z_sh - 0.02 * height), (sh_x, 0, z_sh)),
        ("upper_arm.L", "clavicle.L", (sh_x, 0, z_sh), (el_x, 0, el_z)),
        ("forearm.L", "upper_arm.L", (el_x, 0, el_z), (wr_x, 0, wr_z)),
        ("clavicle.R", "chest", (-0.02 * height, 0, z_sh - 0.02 * height), (-sh_x, 0, z_sh)),
        ("upper_arm.R", "clavicle.R", (-sh_x, 0, z_sh), (-el_x, 0, el_z)),
        ("forearm.R", "upper_arm.R", (-el_x, 0, el_z), (-wr_x, 0, wr_z)),
        ("thigh.L", "hips", (leg_x, 0, z_hip - 0.02 * height), (leg_x, 0, 0.24 * height)),
        ("shin.L", "thigh.L", (leg_x, 0, 0.24 * height), (leg_x, 0, 0.03 * height)),
        ("thigh.R", "hips", (-leg_x, 0, z_hip - 0.02 * height), (-leg_x, 0, 0.24 * height)),
        ("shin.R", "thigh.R", (-leg_x, 0, 0.24 * height), (-leg_x, 0, 0.03 * height)),
    ]
    rename = {orig: ("B%02d" % i if unnamed_bones else orig) for i, (orig, *_r) in enumerate(raw_bones)}
    eb_map = {}
    for orig, par, head, tail in raw_bones:
        bname = rename[orig]
        eb = arm_data.edit_bones.new(bname)
        eb.head = Vector(head)
        eb.tail = Vector(tail)
        eb.use_deform = True
        if par is not None:
            eb.parent = eb_map[rename[par]]
        eb_map[bname] = eb
    bpy.ops.object.mode_set(mode="OBJECT")

    # Smooth distance-based bone skinning onto body mesh
    bone_segs = [(b.name, b.head_local.copy(), b.tail_local.copy()) for b in arm_data.bones]
    vgs = {bname: body.vertex_groups.new(name=bname) for bname, _, _ in bone_segs}
    for v in mesh.vertices:
        p = v.co
        scored = []
        for bname, h, t in bone_segs:
            ab = t - h
            ab2 = max(ab.dot(ab), 1e-8)
            u = max(0.0, min(1.0, (p - h).dot(ab) / ab2))
            closest = h + ab * u
            d = (p - closest).length
            scored.append((d, bname))
        scored.sort(key=lambda item: item[0])
        top = scored[:3]
        d0 = top[0][0]
        sigma = max(0.05 * height, d0 * 1.4)
        ws = [(bname, math.exp(-((d - d0) / sigma) ** 2) / (d + 1e-4)) for d, bname in top]
        wsum = sum(w for _, w in ws)
        for bname, w in ws:
            vgs[bname].add([v.index], w / wsum, "REPLACE")

    mod = body.modifiers.new("Armature", "ARMATURE")
    mod.object = arm
    bpy.context.view_layer.update()
    return body, arm


def build_garment(name, kind, *, ref_height=1.58, tight_offset=0.0):
    """Build 3 distinct held-out garment types authored for a generic 1.58m A-pose Medium frame."""
    bm = bmesh.new()
    segs = 20
    button_groups = []
    if kind == "FITTED_TOP":
        z_lo, z_hi = 0.60 * ref_height, 0.80 * ref_height
        rings = []
        for r in range(8):
            t = r / 7.0
            z = z_lo + t * (z_hi - z_lo)
            rx = (0.125 + 0.032 * t) + tight_offset
            ry = (0.095 + 0.024 * t) + tight_offset
            rings.append([(rx * math.cos(2.0 * math.pi * s / segs), ry * math.sin(2.0 * math.pi * s / segs), z) for s in range(segs)])
        _add_loft_tube(bm, rings, cap_bottom=False, cap_top=False)
    elif kind == "PLEATED_SKIRT":
        z_lo, z_hi = 0.36 * ref_height, 0.63 * ref_height
        rings = []
        for r in range(8):
            t = r / 7.0
            z = z_lo + t * (z_hi - z_lo)
            flare = (1.0 - t) * 0.13
            rx_base = 0.132 + flare
            ry_base = 0.105 + flare * 0.85
            ring = []
            for s in range(28):
                a = 2.0 * math.pi * s / 28
                pleat = 1.0 + 0.045 * (1.0 - t) * math.sin(14.0 * a)
                ring.append((rx_base * pleat * math.cos(a), ry_base * pleat * math.sin(a), z))
            rings.append(ring)
        _add_loft_tube(bm, rings, cap_bottom=False, cap_top=False)
    elif kind == "JACKET_BUTTONS":
        # Sleeved A-pose jacket torso + 2 sleeves + 3 disconnected rigid button cubes
        z_lo, z_hi = 0.54 * ref_height, 0.81 * ref_height
        rings = []
        for r in range(9):
            t = r / 8.0
            z = z_lo + t * (z_hi - z_lo)
            rx = 0.148 + 0.025 * t + tight_offset
            ry = 0.112 + 0.018 * t + tight_offset
            rings.append([(rx * math.cos(2.0 * math.pi * s / segs), ry * math.sin(2.0 * math.pi * s / segs), z) for s in range(segs)])
        _add_loft_tube(bm, rings, cap_bottom=False, cap_top=False)
        # Sleeves (A-pose 42 deg)
        ang = math.radians(42.0)
        sh_x, sh_z = 0.165, 0.80 * ref_height
        for sign in (-1.0, 1.0):
            s_rings = []
            ax, az = sign * math.cos(ang), -math.sin(ang)
            ux, uz = sign * math.sin(ang), math.cos(ang)
            for s_i in range(6):
                u = (s_i / 5.0) * (0.24 * ref_height)
                cx, cz = sign * sh_x + u * ax, sh_z + u * az
                rad = 0.056 * (1.0 - 0.15 * (s_i / 5.0)) + tight_offset * 0.5
                s_rings.append([(cx + rad * math.sin(2.0 * math.pi * k / 10) * ux,
                                 rad * math.cos(2.0 * math.pi * k / 10),
                                 cz + rad * math.sin(2.0 * math.pi * k / 10) * uz) for k in range(10)])
            _add_loft_tube(bm, s_rings, cap_bottom=False, cap_top=False)
        # 3 disconnected rigid buttons down front placket (-Y)
        bm.verts.ensure_lookup_table()
        for b_i, frac in enumerate((0.30, 0.55, 0.78)):
            bz = z_lo + frac * (z_hi - z_lo)
            by = -(0.112 + 0.018 * frac) - 0.014
            start_n = len(bm.verts)
            bmesh.ops.create_cube(bm, size=0.015, matrix=Matrix.Translation((0.0, by, bz)))
            bm.verts.ensure_lookup_table()
            button_groups.append(list(range(start_n, len(bm.verts))))
    else:
        raise ValueError("Unknown garment kind: " + kind)

    bm.normal_update()
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name + "_Mesh")
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    return obj, button_groups


def _measure_independent_penetration(body_obj, garment_obj):
    """Independently measure garment vertex penetration against evaluated body BVH."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    bev = body_obj.evaluated_get(depsgraph)
    bmesh_eval = bev.to_mesh()
    gev = garment_obj.evaluated_get(depsgraph)
    gmesh_eval = gev.to_mesh()
    try:
        bmesh_eval.calc_loop_triangles()
        bmw, gmw = body_obj.matrix_world, garment_obj.matrix_world
        b_verts = [bmw @ v.co for v in bmesh_eval.vertices]
        b_tris = [tuple(t.vertices) for t in bmesh_eval.loop_triangles]
        bvh = BVHTree.FromPolygons(b_verts, b_tris, all_triangles=True)
        clipped, max_pen = 0, 0.0
        for v in gmesh_eval.vertices:
            p = gmw @ v.co
            loc, norm, _idx, _dist = bvh.find_nearest(p)
            if loc is None or norm.length < 1e-6:
                continue
            signed = float((p - loc).dot(norm.normalized()))
            if signed < -1e-4:
                clipped += 1
                max_pen = max(max_pen, -signed)
        return clipped, round(max_pen * 1000.0, 3)
    finally:
        bev.to_mesh_clear()
        gev.to_mesh_clear()


def _vert_weight_dict(obj, vi):
    return {obj.vertex_groups[g.group].name: round(float(g.weight), 5) for g in obj.data.vertices[vi].groups if g.weight > 1e-5}


def test_1_profile_free_refit_matrix():
    """3 distinct avatar proportions x 3 garment types with ZERO conversion profiles."""
    avatars = [
        ("Tall", dict(height=1.78, torso_rx=0.155, torso_ry=0.112, hip_rx=0.172, arm_angle_deg=38.0, unnamed_bones=False)),
        ("Medium", dict(height=1.58, torso_rx=0.138, torso_ry=0.100, hip_rx=0.155, arm_angle_deg=42.0, unnamed_bones=False)),
        ("Compact", dict(height=0.98, torso_rx=0.112, torso_ry=0.088, hip_rx=0.125, arm_angle_deg=2.0, unnamed_bones=True)),
    ]
    garment_kinds = ("FITTED_TOP", "PLEATED_SKIRT", "JACKET_BUTTONS")

    for av_name, av_cfg in avatars:
        for g_kind in garment_kinds:
            _clear_scene()
            body, arm = build_rigged_avatar(av_name, **av_cfg)
            garment, btn_groups = build_garment(g_kind, g_kind)
            btn_d0 = [
                np.linalg.norm(
                    np.array([tuple(garment.data.vertices[i].co) for i in grp])[:, None, :]
                    - np.array([tuple(garment.data.vertices[i].co) for i in grp])[None, :, :],
                    axis=2,
                )
                for grp in btn_groups
            ]
            res = bpy.ops.angelo.cloth_refit(
                "EXEC_DEFAULT",
                garment_name=garment.name,
                body_name=body.name,
                clearance_mm=3.5,
                sim_steps=16,
                transfer_weights=True,
                preserve_rigid_islands=True,
                max_bone_influences=4,
            )
            key = f"matrix_{av_name}_{g_kind}"
            check(key + "_finished", res == {"FINISHED"})
            clipped, max_mm = _measure_independent_penetration(body, garment)
            check(key + "_zero_clipping", clipped == 0 and max_mm == 0.0, {"clipped": clipped, "max_mm": max_mm})
            # Check max-4-bone cap & normalization on every vertex
            max_inf = 0
            bad_norm = 0
            for v in garment.data.vertices:
                nz = [g.weight for g in v.groups if g.weight > 1e-5]
                max_inf = max(max_inf, len(nz))
                if not nz or abs(sum(nz) - 1.0) > 1e-3:
                    bad_norm += 1
            check(key + "_weights_4bone_norm", max_inf <= 4 and bad_norm == 0, {"max_inf": max_inf, "bad_norm": bad_norm})
            # Verify rigid buttons stayed rigid & received unified weights
            if btn_groups:
                rec = refit_ops.last_receipt()
                check(key + "_buttons_detected", rec.get("rigid_islands_preserved") == 3, rec.get("rigid_islands_preserved"))
                max_shape_err = 0.0
                uniform_ok = True
                for grp, d0 in zip(btn_groups, btn_d0):
                    pts = np.array([tuple(garment.data.vertices[i].co) for i in grp])
                    d1 = np.linalg.norm(pts[:, None, :] - pts[None, :, :], axis=2)
                    max_shape_err = max(max_shape_err, float(np.max(np.abs(d1 - d0))))
                    ref_w = _vert_weight_dict(garment, grp[0])
                    for vi in grp[1:]:
                        if _vert_weight_dict(garment, vi) != ref_w:
                            uniform_ok = False
                check(key + "_buttons_rigid_and_uniform_weights", max_shape_err < 1e-4 and uniform_ok,
                      {"max_shape_err": round(max_shape_err, 6), "uniform_ok": uniform_ok})


def test_2_movement_clipping_detect_and_fix():
    """Intentionally tight garment clips in pose battery -> HYBRID & CORRECTIVE_KEYS & BODY_MASK fix it."""
    # A. HYBRID rest-push repair
    _clear_scene()
    body, arm = build_rigged_avatar("TallClip", height=1.75, torso_rx=0.15, torso_ry=0.108, hip_rx=0.168, arm_angle_deg=38.0)
    # Build intentionally tight top penetrating body slightly before fix
    garment, _ = build_garment("TightTop", "FITTED_TOP", ref_height=1.75, tight_offset=-0.022)
    bpy.ops.angelo.cloth_refit("EXEC_DEFAULT", garment_name=garment.name, body_name=body.name,
                               align_mode="NONE", clearance_mm=0.0, sim_steps=0, transfer_weights=True)
    # Re-tighten slightly to guarantee real posed clipping across pose sweep
    for v in garment.data.vertices:
        v.co.x *= 0.88
        v.co.y *= 0.88
    garment.data.update()
    bpy.context.view_layer.update()

    r_hyb = bpy.ops.angelo.cloth_refit_clipping(
        "EXEC_DEFAULT", garment_name=garment.name, body_name=body.name,
        pose_profile="STANDARD", fix_mode="HYBRID", clearance_mm=3.5, max_iterations=8,
    )
    rec = refit_ops.last_receipt()
    check("clip_hybrid_finished", r_hyb == {"FINISHED"})
    check("clip_hybrid_detected_pre", rec["pre_clipped_verts"] > 0 and rec["pre_max_penetration_mm"] > 0.0, rec)
    check("clip_hybrid_fixed_post", rec["post_clipped_verts"] == 0 and rec["post_max_penetration_mm"] == 0.0 and rec["clean"], rec)

    # B. CORRECTIVE_KEYS mode (pose-driven CORRECTIVE Shape Keys with live Simple-Expression drivers)
    _clear_scene()
    body2, arm2 = build_rigged_avatar("TallCorr", height=1.75, torso_rx=0.15, torso_ry=0.108, hip_rx=0.168, arm_angle_deg=38.0)
    jacket, _ = build_garment("TightJacket", "JACKET_BUTTONS", ref_height=1.75, tight_offset=-0.010)
    bpy.ops.angelo.cloth_refit("EXEC_DEFAULT", garment_name=jacket.name, body_name=body2.name,
                               clearance_mm=2.5, sim_steps=10, transfer_weights=True)
    # Pinch sleeves tightly at shoulder/armpit so arms_raised clips during movement while rest is nearly clean
    for v in jacket.data.vertices:
        if abs(v.co.x) > 0.145:
            v.co.z -= 0.015
    jacket.data.update()
    bpy.context.view_layer.update()

    r_corr = bpy.ops.angelo.cloth_refit_clipping(
        "EXEC_DEFAULT", garment_name=jacket.name, body_name=body2.name,
        pose_profile="UPPER_BODY", fix_mode="CORRECTIVE_KEYS", clearance_mm=4.0,
    )
    rec_c = refit_ops.last_receipt()
    created = rec_c.get("corrective_keys_created", [])
    check("clip_corrective_finished", r_corr == {"FINISHED"})
    check("clip_corrective_detected_and_created", rec_c["pre_clipped_verts"] > 0 and len(created) >= 1, rec_c)
    check("clip_corrective_classified", all(shape_key_classify.classify_shape_key(k) == "CORRECTIVE" for k in created), created)
    check("clip_corrective_reduced", rec_c["post_max_penetration_mm"] < rec_c["pre_max_penetration_mm"], rec_c)

    # C. BODY_MASK mode
    r_mask = bpy.ops.angelo.cloth_refit_clipping(
        "EXEC_DEFAULT", garment_name=jacket.name, body_name=body2.name,
        pose_profile="UPPER_BODY", fix_mode="BODY_MASK", mask_covered_body=True,
    )
    rec_m = refit_ops.last_receipt()
    check("clip_mask_finished", r_mask == {"FINISHED"} and rec_m["masked_body_vertices"] > 0
          and rec_m.get("mask_modifier") == "angelo_hide_TightJacket"
          and body2.modifiers.get(rec_m["mask_modifier"]) is not None
          and rec_m["post_clipped_verts"] == 0 and rec_m["post_max_penetration_mm"] == 0.0, rec_m)


def test_3_export_shape_keys_and_toggle_roundtrip():
    """Verify Refit_<Avatar> Shape Key preserves Basis, syncs body SKs, and Toggle drives visibility + body Mask."""
    _clear_scene()
    body, arm = build_rigged_avatar("HeroAvatar", height=1.74, torso_rx=0.152, torso_ry=0.11,
                                    hip_rx=0.17, arm_angle_deg=38.0, add_shape_keys=True)
    garment, _ = build_garment("HeroTop", "FITTED_TOP", ref_height=1.58)
    orig_co = np.array([tuple(v.co) for v in garment.data.vertices], dtype=np.float64)

    bpy.ops.angelo.cloth_refit("EXEC_DEFAULT", garment_name=garment.name, body_name=body.name,
                               clearance_mm=3.5, sim_steps=12, transfer_weights=True)
    refitted_co = np.array([tuple(v.co) for v in garment.data.vertices], dtype=np.float64)

    r_exp = bpy.ops.angelo.cloth_refit_export(
        "EXEC_DEFAULT", garment_name=garment.name, body_name=body.name,
        export_mode="BOTH", sync_body_shape_keys=True, mask_covered_body=True, default_visible=True,
    )
    rec = refit_ops.last_receipt()
    check("export_both_finished", r_exp == {"FINISHED"}, rec)

    # 1. Verify Basis == original pre-refit & Refit_HeroAvatar == refitted
    sk = garment.data.shape_keys
    sk_name = rec["shape_key_name"]
    check("export_refit_key_exists", sk is not None and sk_name == "Refit_HeroAvatar" and sk_name in sk.key_blocks, sk_name)
    basis_co = np.array([tuple(p.co) for p in sk.key_blocks[0].data], dtype=np.float64)
    key_co = np.array([tuple(p.co) for p in sk.key_blocks[sk_name].data], dtype=np.float64)
    check("export_basis_preserved", float(np.max(np.abs(basis_co - orig_co))) < 1e-4)
    check("export_refit_matches", float(np.max(np.abs(key_co - refitted_co))) < 1e-4 and abs(sk.key_blocks[sk_name].value - 1.0) < 1e-5)

    # 2. Verify body Shape Key sync live driver evaluation
    check("export_body_sk_synced", rec.get("body_keys_synced", 0) >= 2 and "Chest_Full" in sk.key_blocks, rec)
    body.data.shape_keys.key_blocks["Chest_Full"].value = 0.75
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    ev_val = float(garment.data.shape_keys.evaluated_get(dg).key_blocks["Chest_Full"].value)
    check("export_body_sk_driver_live", abs(ev_val - 0.75) < 1e-3, {"evaluated_Chest_Full": ev_val})

    # 3. Verify Avatar Toggle round-trip (ON hides covered body skin; OFF hides garment & un-hides body skin!)
    tprop = rec["toggle_property"]
    mask_mod = body.modifiers.get(rec["mask_modifier"])
    check("export_toggle_installed", tprop in arm and mask_mod is not None and rec["mask_driven"], rec)

    arm[tprop] = 1
    arm.update_tag()
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    g_on = garment.evaluated_get(dg)
    b_on_m = body.evaluated_get(dg).to_mesh()
    faces_on = len(b_on_m.polygons)
    body.evaluated_get(dg).to_mesh_clear()
    check("export_toggle_on", (not g_on.hide_viewport) and (not g_on.hide_render) and mask_mod.show_viewport,
          {"hide_vp": g_on.hide_viewport, "mask_vp": mask_mod.show_viewport, "faces_on": faces_on})

    arm[tprop] = 0
    arm.update_tag()
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    g_off = garment.evaluated_get(dg)
    b_off_m = body.evaluated_get(dg).to_mesh()
    faces_off = len(b_off_m.polygons)
    body.evaluated_get(dg).to_mesh_clear()
    check("export_toggle_off_unhides_skin", g_off.hide_viewport and g_off.hide_render
          and (not mask_mod.show_viewport) and faces_off > faces_on,
          {"hide_vp": g_off.hide_viewport, "mask_vp": mask_mod.show_viewport, "faces_on": faces_on, "faces_off": faces_off})

    # 4. Verify ORIGINAL_KEY mode keeps Basis refitted and stores Original_Fit at 0.0
    bpy.ops.angelo.cloth_refit_export("EXEC_DEFAULT", garment_name=garment.name, body_name=body.name,
                                      export_mode="ORIGINAL_KEY", sync_body_shape_keys=False)
    check("export_original_key_mode", "Original_Fit" in garment.data.shape_keys.key_blocks
          and abs(garment.data.shape_keys.key_blocks["Original_Fit"].value) < 1e-5)


def _run_program(window, args):
    bpy.context.view_layer.update()
    canonical = tool_specs.validate_call("angelo_scene_program", args)
    approved = native_programs.precondition(window, "angelo_scene_program", canonical)
    job = native_programs.begin(window, "angelo_scene_program", canonical, approved_obligations=approved.obligations)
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


def test_4_scene_program_commit_undo_and_linked_refusal():
    """Full typed angelo_scene_program PREVIEW + APPLY commit + live toggle/SK + Undo + linked-data refusal."""
    _clear_scene()
    body, arm = build_rigged_avatar("ProgBody", height=1.74, torso_rx=0.15, torso_ry=0.108,
                                    hip_rx=0.168, arm_angle_deg=38.0, add_shape_keys=True)
    garment, _ = build_garment("ProgTop", "FITTED_TOP", ref_height=1.58)
    orig_co = np.array([tuple(v.co) for v in garment.data.vertices], dtype=np.float64)
    bpy.context.preferences.edit.use_global_undo = True
    window = bpy.context.window
    with bpy.context.temp_override(window=window):
        bpy.ops.ed.undo_push(message="before program")

    scene_queries.invalidate()
    g_h = scene_queries.object_handle(garment)
    b_h = scene_queries.object_handle(body)
    a_h = scene_queries.object_handle(arm)
    g_rev = scene_queries.object_revision(window, garment)
    b_rev = scene_queries.object_revision(window, body)
    a_rev = scene_queries.object_revision(window, arm)

    ops_list = [
        {
            "kind": "cloth_refit_avatar",
            "target": g_h,
            "parameters": {"body_object": b_h, "armature": a_h, "clearance_mm": 3.5, "sim_steps": 14},
        },
        {
            "kind": "cloth_refit_clipping_fix",
            "target": g_h,
            "parameters": {"body_object": b_h, "armature": a_h, "fix_mode": "HYBRID", "clearance_mm": 3.5},
        },
        {
            "kind": "cloth_refit_export_toggle",
            "target": g_h,
            "parameters": {"body_object": b_h, "armature": a_h, "export_mode": "BOTH", "sync_body_shape_keys": True},
        },
    ]
    wset = [
        {"handle": g_h, "revision": g_rev},
        {"handle": b_h, "revision": b_rev},
        {"handle": a_h, "revision": a_rev},
    ]

    # 1. Staged PREVIEW must validate and leave live scene completely untouched
    prev = _run_program(window, {"mode": "PREVIEW", "write_set": wset, "operations": ops_list})
    check("program_preview_ok", prev.get("status") in ("preview", "preview_ready") or bool(prev.get("preview_id")),
          {"status": prev.get("status"), "preview_id": prev.get("preview_id"), "error": prev.get("error")})
    live_co_after_prev = np.array([tuple(v.co) for v in garment.data.vertices], dtype=np.float64)
    check("program_preview_no_live_mutation", garment.data.shape_keys is None and "cloth_ProgTop" not in arm
          and float(np.max(np.abs(live_co_after_prev - orig_co))) < 1e-5)

    # 2. Staged APPLY commit
    res = _run_program(window, {"mode": "APPLY", "write_set": wset, "operations": ops_list})
    check("program_committed", res.get("status") == "committed", {"status": res.get("status"), "error": res.get("error")})
    # Verify committed live Refit_ProgBody shape key, synced body SK driver, and working toggle property
    live_g = bpy.data.objects["ProgTop"]
    live_b = bpy.data.objects["ProgBody"]
    live_a = bpy.data.objects["ProgBody_Rig"]
    check("program_live_shape_key", live_g.data.shape_keys is not None and "Refit_ProgBody" in live_g.data.shape_keys.key_blocks)
    check("program_live_toggle_prop", "cloth_ProgTop" in live_a)
    live_a["cloth_ProgTop"] = 0
    live_a.update_tag()
    bpy.context.view_layer.update()
    check("program_live_toggle_works", live_g.hide_viewport and not live_b.modifiers["angelo_hide_ProgTop"].show_viewport)

    # 3. Verify Undo is genuinely available and restores pre-program clean state!
    with bpy.context.temp_override(window=window):
        undo_ready = bpy.ops.ed.undo.poll()
        check("program_undo_poll_true", undo_ready, {"use_global_undo": bpy.context.preferences.edit.use_global_undo})
        bpy.ops.ed.undo()
    bpy.context.view_layer.update()
    undone_g = bpy.data.objects["ProgTop"]
    undone_a = bpy.data.objects["ProgBody_Rig"]
    undone_co = np.array([tuple(v.co) for v in undone_g.data.vertices], dtype=np.float64)
    max_undo_err = float(np.max(np.abs(undone_co - orig_co)))
    check(
        "program_undo_clean",
        undone_g.data.shape_keys is None and "cloth_ProgTop" not in undone_a and max_undo_err < 1e-4,
        {"max_undo_err": round(max_undo_err, 6), "has_shape_keys": undone_g.data.shape_keys is not None, "has_toggle": "cloth_ProgTop" in undone_a},
    )

    # Verify linked-data refusal (interactive operator refuses linked garment without mutating)
    lib_path = OUT / "linked_garment_src.blend"
    _clear_scene()
    lg, _ = build_garment("LinkedShirt", "FITTED_TOP")
    bpy.ops.wm.save_as_mainfile(filepath=str(lib_path))

    _clear_scene()
    body_l, _arm_l = build_rigged_avatar("LocalBody")
    with bpy.data.libraries.load(str(lib_path), link=True) as (data_from, data_to):
        data_to.objects = ["LinkedShirt"]
    linked_obj = data_to.objects[0]
    bpy.context.scene.collection.objects.link(linked_obj)
    bpy.context.view_layer.update()
    check("linked_obj_is_linked", linked_obj.library is not None)
    linked_before = np.array([tuple(v.co) for v in linked_obj.data.vertices], dtype=np.float64)
    refused_ok = False
    try:
        r_linked = bpy.ops.angelo.cloth_refit("EXEC_DEFAULT", garment_name=linked_obj.name, body_name=body_l.name)
        refused_ok = (r_linked == {"CANCELLED"})
    except RuntimeError as err:
        refused_ok = "linked" in str(err).lower()
    linked_after = np.array([tuple(v.co) for v in linked_obj.data.vertices], dtype=np.float64)
    check("linked_refused", refused_ok and float(np.max(np.abs(linked_after - linked_before))) == 0.0)


def test_5_ui_audit_regressions_and_rerefit_safety():
    """Verify P0/P1 UI regressions in live Blender: live selection switch, decoupled repair mask, unrigged honesty, re-refit preset safety."""
    from angelo_agent import cloth_refit_ui as refit_ui

    _clear_scene()
    body, _arm = build_rigged_avatar("AuditBody", height=1.70, torso_rx=0.145, torso_ry=0.105, hip_rx=0.165)
    shirt, _ = build_garment("AuditShirt", "FITTED_TOP", ref_height=1.56)
    skirt, _ = build_garment("AuditSkirt", "PLEATED_SKIRT", ref_height=1.56)
    layer = bpy.context.view_layer

    # 1. Live selection switches cleanly from (Body, Shirt) to (Body, Skirt) and resets swap
    for o in layer.objects:
        o.select_set(False)
    body.select_set(True)
    shirt.select_set(True)
    layer.objects.active = body
    live = refit_ui.Live(body, shirt)
    live.swap()
    check("ui_live_swap_held_same_pair", live._resolve(layer) == (shirt, body))
    shirt.select_set(False)
    skirt.select_set(True)
    check("ui_live_switches_to_new_pair", live._resolve(layer) == (body, skirt) and not live._swapped)

    # 2. Repair Clipping with HYBRID + mask_covered_body=True in options does NOT add MASK modifier to body!
    opts = {
        "align_mode": "AUTO", "fit_preset": "STANDARD", "match_rest_pose": True,
        "transfer_weights": True, "preserve_rigid_islands": True,
        "fix_mode": "HYBRID", "export_mode": "BOTH",
        "sync_body_shape_keys": True, "mask_covered_body": True,
    }
    refit_ui._invoke_op("refit", opts, shirt.name, body.name, has_armature=True)
    refit_ui._invoke_op("fix_clipping", opts, shirt.name, body.name, has_armature=True)
    check("ui_repair_hybrid_does_not_mask_body", not any(m.type == "MASK" for m in body.modifiers))

    # 3. Re-refit preset safety: Snug -> Loose without Undo matches fresh Loose refit (no drift accumulation)
    shirt_fresh, _ = build_garment("AuditShirtFresh", "FITTED_TOP", ref_height=1.56)
    bpy.ops.angelo.cloth_refit("EXEC_DEFAULT", garment_name=shirt.name, body_name=body.name,
                               align_mode="AUTO", clearance_mm=2.0, ease_mm=0.0, sim_steps=14)
    bpy.ops.angelo.cloth_refit("EXEC_DEFAULT", garment_name=shirt.name, body_name=body.name,
                               align_mode="AUTO", clearance_mm=7.5, ease_mm=3.5, sim_steps=14)
    bpy.ops.angelo.cloth_refit("EXEC_DEFAULT", garment_name=shirt_fresh.name, body_name=body.name,
                               align_mode="AUTO", clearance_mm=7.5, ease_mm=3.5, sim_steps=14)
    co_switched = np.array([tuple(v.co) for v in shirt.data.vertices], dtype=np.float64)
    co_fresh = np.array([tuple(v.co) for v in shirt_fresh.data.vertices], dtype=np.float64)
    drift = float(np.max(np.abs(co_switched - co_fresh)))
    check("rerefit_snug_to_loose_zero_drift", drift < 1e-5, {"max_drift": drift})

    # 4. Unrigged body check reports honest rest-pose clean (0 movement poses, never "Pose sweep")
    for mod in list(body.modifiers):
        body.modifiers.remove(mod)
    body.parent = None
    bpy.context.view_layer.update()
    r_unrig = bpy.ops.angelo.cloth_refit_clipping(
        "EXEC_DEFAULT", garment_name=shirt_fresh.name, body_name=body.name, scan_only=True,
    )
    rec_u = refit_ops.last_receipt()
    kind_u, title_u, _ = refit_ui._format_clipping_status("scan_clipping", shirt_fresh.name, rec_u)
    check("unrigged_honest_rest_report",
          r_unrig == {"FINISHED"} and rec_u.get("movement_poses_count") == 0
          and "Rest-pose check clean" in title_u and "Pose sweep" not in title_u,
          {"kind": kind_u, "title": title_u, "rec": rec_u})


def test_6_audit_regressions():
    """Verify v2.4.0 RC1 audit regressions in live Blender (L2-01..L2-21 + Astra/Neon)."""
    from mathutils import Quaternion
    from angelo_agent import (
        cloth_refit_clipping as clip_mod,
        cloth_refit_export as exp_mod,
        cloth_refit_poses as pose_mod,
        cloth_refit_rollback as rb_mod,
        cloth_refit_state as state_mod,
    )

    # 1. L2-01 + L2-18: pin_groups & custom user groups preserved across repaint_garment_weights
    _clear_scene()
    body, arm = build_rigged_avatar("RegBody", height=1.70, torso_rx=0.145, torso_ry=0.105, hip_rx=0.165, add_shape_keys=True)
    # Add a relative child shape key on body (Astra L2-17) and zero morph values for clean rest comparison
    for bkb in body.data.shape_keys.key_blocks[1:]:
        bkb.value = 0.0
    p_kb = body.data.shape_keys.key_blocks["Chest_Full"]
    c_kb = body.shape_key_add(name="Chest_Child", from_mix=False)
    c_kb.relative_key = p_kb
    c_kb.value = 0.0
    for i in range(len(body.data.vertices)):
        c_kb.data[i].co = p_kb.data[i].co + Vector((0.0, -0.015, 0.0))

    shirt, _ = build_garment("RegShirt", "FITTED_TOP", ref_height=1.56)
    pin_vg = shirt.vertex_groups.new(name="pin_collar")
    usr_vg = shirt.vertex_groups.new(name="custom_seam")
    pin_vg.add([0, 1, 2, 3, 4, 5], 1.0, "REPLACE")
    usr_vg.add([6, 7, 8], 0.5, "REPLACE")
    orig_co = np.array([tuple(v.co) for v in shirt.data.vertices], dtype=np.float64)
    shirt.shape_key_add(name="Basis", from_mix=False)
    pleats = shirt.shape_key_add(name="Pleats", from_mix=False)
    pleats.value = 0.0
    pleat_delta = np.zeros_like(orig_co)
    pleat_delta[:, 1] = 0.012
    for i in range(len(orig_co)):
        pleats.data[i].co = Vector(orig_co[i] + pleat_delta[i])

    # Astra L2-06: Basis key name refused without mutating
    basis_refused = False
    try:
        r_b = bpy.ops.angelo.cloth_refit(
            "EXEC_DEFAULT", garment_name=shirt.name, body_name=body.name,
            store_as_shape_key=True, shape_key_name="Basis",
        )
        basis_refused = (r_b == {"CANCELLED"})
    except RuntimeError:
        basis_refused = True
    check("reg_basis_name_refused", basis_refused)

    # L2-01 + L2-03 + Astra L2-03 (weights before Basis restore + pin preservation + expression rebasing)
    r_ref = bpy.ops.angelo.cloth_refit(
        "EXEC_DEFAULT", garment_name=shirt.name, body_name=body.name,
        pin_groups="pin_collar", store_as_shape_key=True, sim_steps=10,
    )
    check("reg_refit_sk_finished", r_ref == {"FINISHED"})
    pin_sum = sum(g.weight for v in shirt.data.vertices for g in v.groups if g.group == pin_vg.index)
    usr_sum = sum(g.weight for v in shirt.data.vertices for g in v.groups if g.group == usr_vg.index)
    check("reg_l2_01_groups_preserved", abs(pin_sum - 6.0) < 1e-4 and abs(usr_sum - 1.5) < 1e-4, {"pin": pin_sum, "usr": usr_sum})

    sk = shirt.data.shape_keys
    refit1 = np.array([tuple(p.co) for p in sk.key_blocks["Refit_RegBody"].data], dtype=np.float64)
    # L2-03: Pleats does NOT double-apply refit
    pleats.value = 1.0
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    ev_m = shirt.evaluated_get(dg).to_mesh()
    ev_co = np.array([tuple(v.co) for v in ev_m.vertices], dtype=np.float64)
    shirt.evaluated_get(dg).to_mesh_clear()
    pleats.value = 0.0
    check("reg_l2_03_pleats_no_double_refit", float(np.max(np.abs(ev_co - (refit1 + pleat_delta)))) < 1e-4)

    # L2-04: Repeat Export is idempotent & Astra L2-17 relative child key preserved
    bpy.ops.angelo.cloth_refit_export(
        "EXEC_DEFAULT", garment_name=shirt.name, body_name=body.name,
        export_mode="BOTH", sync_body_shape_keys=True, mask_covered_body=True,
    )
    refit2 = np.array([tuple(p.co) for p in sk.key_blocks["Refit_RegBody"].data], dtype=np.float64)
    check("reg_l2_04_repeat_export_idempotent", float(np.max(np.abs(refit2 - refit1))) < 1e-4)
    check("reg_astra_l2_17_relative_key", sk.key_blocks["Chest_Child"].relative_key == sk.key_blocks["Chest_Full"])

    # L2-05: Second garment gets independent per-garment mask group/modifier/driver
    skirt, _ = build_garment("RegSkirt", "PLEATED_SKIRT", ref_height=1.56)
    bpy.ops.angelo.cloth_refit("EXEC_DEFAULT", garment_name=skirt.name, body_name=body.name, sim_steps=8)
    bpy.ops.angelo.cloth_refit_export(
        "EXEC_DEFAULT", garment_name=skirt.name, body_name=body.name,
        export_mode="TOGGLE", mask_covered_body=True,
    )
    arm["cloth_RegShirt"] = 0
    arm.update_tag()
    bpy.context.view_layer.update()
    check(
        "reg_l2_05_multi_garment_independent_masks",
        "angelo_hide_RegShirt" in body.modifiers and "angelo_hide_RegSkirt" in body.modifiers
        and (not body.modifiers["angelo_hide_RegShirt"].show_viewport)
        and body.modifiers["angelo_hide_RegSkirt"].show_viewport,
    )
    arm["cloth_RegShirt"] = 1
    arm.update_tag()
    bpy.context.view_layer.update()

    # L2-08: Driven Mask modifier is muted cleanly in eval_world_bvh (no missing masked faces)
    dg = bpy.context.evaluated_depsgraph_get()
    _bvh, b_verts, _b_tris, h_tris, _s_tris, _tok = pose_mod.eval_world_bvh(body, dg)
    check("reg_l2_08_driven_mask_eval_closed", len(b_verts) == len(body.data.vertices) and len(h_tris) > 0)

    # L2-02: Re-refit after SHAPE_KEY export does NOT double displacement
    shirt_fresh, _ = build_garment("RegShirtFresh", "FITTED_TOP", ref_height=1.56)
    bpy.ops.angelo.cloth_refit("EXEC_DEFAULT", garment_name=shirt.name, body_name=body.name, clearance_mm=7.5, ease_mm=3.5, sim_steps=10)
    bpy.ops.angelo.cloth_refit("EXEC_DEFAULT", garment_name=shirt_fresh.name, body_name=body.name, clearance_mm=7.5, ease_mm=3.5, sim_steps=10)
    dg = bpy.context.evaluated_depsgraph_get()
    m1 = shirt.evaluated_get(dg).to_mesh()
    c1 = np.array([tuple(v.co) for v in m1.vertices], dtype=np.float64)
    shirt.evaluated_get(dg).to_mesh_clear()
    m2 = shirt_fresh.evaluated_get(dg).to_mesh()
    c2 = np.array([tuple(v.co) for v in m2.vertices], dtype=np.float64)
    shirt_fresh.evaluated_get(dg).to_mesh_clear()
    check("reg_l2_02_rerefit_after_sk_no_double", float(np.max(np.abs(c1 - c2))) < 1e-4)

    # L2-11: Manual edit invalidates coordinate fingerprint cache
    shirt.data.vertices[0].co.y -= 0.04
    shirt.data.update()
    check("reg_l2_11_manual_edit_invalidates_fp", state_mod.read_original_coords(shirt, check_fingerprint=True) is None)

    # L2-12: Subframe and unkeyed pose preserved across scan_only clipping check
    arm.pose.bones["chest"].rotation_mode = "XYZ"
    arm.pose.bones["chest"].rotation_euler = (0.0, 0.0, 0.0)
    arm.keyframe_insert(data_path='pose.bones["chest"].rotation_euler', frame=10)
    bpy.context.scene.frame_set(10, subframe=0.5)
    arm.pose.bones["chest"].rotation_euler = (0.55, 0.0, 0.0)
    bpy.context.view_layer.update()
    clip_mod.detect_and_fix_clipping(bpy.context.scene, bpy.context.view_layer, body, shirt_fresh, arm, scan_only=True)
    check(
        "reg_l2_12_subframe_and_unkeyed_pose",
        bpy.context.scene.frame_current == 10 and abs(bpy.context.scene.frame_subframe - 0.5) < 1e-4
        and abs(arm.pose.bones["chest"].rotation_euler.x - 0.55) < 1e-4,
    )

    # L2-17: Damped SVD prevents opposing-bone explosion
    arm.pose.bones["spine"].rotation_mode = "XYZ"
    arm.pose.bones["spine"].rotation_euler = (0.0, 0.0, 0.0)
    arm.pose.bones["chest"].rotation_euler = (0.0, 0.0, math.radians(179.99))
    bpy.context.view_layer.update()
    for vg in shirt_fresh.vertex_groups:
        vg.remove([0])
    shirt_fresh.vertex_groups["spine"].add([0], 0.5, "REPLACE")
    shirt_fresh.vertex_groups["chest"].add([0], 0.5, "REPLACE")
    pw = np.zeros((len(shirt_fresh.data.vertices), 3), dtype=np.float64)
    pw[0] = (0.005, 0.0, 0.0)
    rd = pose_mod.world_push_to_rest_local(shirt_fresh, arm, pw)
    check("reg_l2_17_svd_clamped", float(np.linalg.norm(rd[0])) <= 0.0151)

    # L2-06: Mirrored body (det < 0) reverses BVH winding and does not pull cloth inward
    _clear_scene()
    bm_b = bmesh.new()
    bmesh.ops.create_uvsphere(bm_b, u_segments=16, v_segments=10, radius=0.30)
    m_b = bpy.data.meshes.new("MirBodyM")
    bm_b.to_mesh(m_b)
    bm_b.free()
    mir_b = bpy.data.objects.new("MirBody", m_b)
    mir_b.scale = (-1.0, 1.0, 1.0)
    bpy.context.scene.collection.objects.link(mir_b)
    bm_g = bmesh.new()
    bmesh.ops.create_uvsphere(bm_g, u_segments=16, v_segments=10, radius=0.40)
    m_g = bpy.data.meshes.new("MirGarmM")
    bm_g.to_mesh(m_g)
    bm_g.free()
    mir_g = bpy.data.objects.new("MirGarm", m_g)
    bpy.context.scene.collection.objects.link(mir_g)
    bpy.context.view_layer.update()
    bpy.ops.angelo.cloth_refit("EXEC_DEFAULT", garment_name=mir_g.name, body_name=mir_b.name, align_mode="NONE", sim_steps=8, transfer_weights=False)
    rec_mir = refit_ops.last_receipt()
    check("reg_l2_06_mirrored_body", rec_mir["pre_clipped_verts"] == 0 and min(v.co.length for v in mir_g.data.vertices) > 0.35)

    # L2-16 + Astra L2-09 + L2-21: Singular scale rollback, full driver snapshot/restore, dead corrective skip
    mir_g.scale = (1.0, 1.0, 0.0)
    bpy.context.view_layer.update()
    try:
        exp_mod.export_refit_shape_key(mir_g, mir_b, sync_body_shape_keys=True)
        sing_refused = False
    except ValueError:
        sing_refused = (mir_g.data.shape_keys is None)
    check("reg_l2_16_singular_no_mutation", sing_refused)

    fc = mir_g.driver_add("hide_viewport")
    for m in list(fc.modifiers):
        fc.modifiers.remove(m)
    fc.keyframe_points.add(2)
    fc.keyframe_points[0].co = (0.0, 0.0)
    fc.keyframe_points[1].co = (1.25, 1.0)
    fc.update()
    snap = rb_mod.snapshot_drivers(mir_g, {"hide_viewport"})
    mir_g.driver_remove("hide_viewport")
    rb_mod.restore_drivers(mir_g, {"hide_viewport"}, snap)
    fc2 = next(f for f in mir_g.animation_data.drivers if f.data_path == "hide_viewport")
    check("reg_astra_l2_09_driver_kfs_restored", len(fc2.keyframe_points) == 2 and abs(fc2.keyframe_points[1].co[0] - 1.25) < 1e-5)
    check("reg_l2_21_zero_angle_corrective_skipped", clip_mod._create_corrective_shape_key(
        mir_g, None, "zero", "chest", Quaternion((1, 0, 0, 0)), np.zeros((len(mir_g.data.vertices), 3)),
    ) is None)


def test_7_visual_polish_p0_regressions():
    """Targeted P0/P1 visual-polish regressions: skirt arm-weight exclusion, HYBRID rest stability, rigid SK sync, safe mask."""
    from angelo_agent import cloth_refit_export as exp_mod
    from angelo_agent import cloth_refit_mask as mask_mod

    # P0-3: Pleated skirt on A-pose avatar with hanging arms MUST receive ZERO arm/hand bone weights
    _clear_scene()
    body, arm = build_rigged_avatar("SkirtGuardAv", height=1.68, torso_rx=0.145, torso_ry=0.105, hip_rx=0.165, arm_angle_deg=52.0)
    skirt, _ = build_garment("GuardSkirt", "PLEATED_SKIRT", ref_height=1.68)
    bpy.ops.angelo.cloth_refit("EXEC_DEFAULT", garment_name=skirt.name, body_name=body.name, clearance_mm=3.5, sim_steps=12, transfer_weights=True)
    arm_w_max = 0.0
    for v in skirt.data.vertices:
        for g in v.groups:
            gname = skirt.vertex_groups[g.group].name.lower()
            if any(tok in gname for tok in ("arm", "hand", "clavicle", "shoulder")):
                arm_w_max = max(arm_w_max, float(g.weight))
    check("p0_3_skirt_zero_arm_weights", arm_w_max == 0.0, {"arm_w_max": round(arm_w_max, 5)})

    # P0-6 + P1-3: Rigid button islands stay rigid during Shape Key Sync & covered-body mask protects head/hands
    _clear_scene()
    body2, _arm2 = build_rigged_avatar("SyncMaskAv", height=1.70, torso_rx=0.145, torso_ry=0.105, hip_rx=0.165, arm_angle_deg=42.0)
    body2.shape_key_add(name="Basis", from_mix=False)
    sk_b = body2.shape_key_add(name="Chest_Full", from_mix=False)
    for i, v in enumerate(body2.data.vertices):
        if 1.10 <= v.co.z <= 1.38 and v.co.y < 0.0:
            sk_b.data[i].co.y -= 0.035
    jacket, btn_groups = build_garment("SyncJacket", "JACKET_BUTTONS", ref_height=1.70)
    bpy.ops.angelo.cloth_refit("EXEC_DEFAULT", garment_name=jacket.name, body_name=body2.name, clearance_mm=3.5, sim_steps=12, transfer_weights=True, preserve_rigid_islands=True)
    btn_d0 = [
        np.linalg.norm(
            np.array([tuple(jacket.data.vertices[i].co) for i in grp])[:, None, :]
            - np.array([tuple(jacket.data.vertices[i].co) for i in grp])[None, :, :],
            axis=2,
        )
        for grp in btn_groups
    ]
    exp_mod.export_refit_shape_key(jacket, body2, sync_body_shape_keys=True)
    body2.data.shape_keys.key_blocks["Chest_Full"].value = 1.0
    bpy.context.view_layer.update()
    dg = bpy.context.evaluated_depsgraph_get()
    jev = jacket.evaluated_get(dg)
    jmesh = jev.to_mesh()
    try:
        max_btn_err = 0.0
        for grp, d0 in zip(btn_groups, btn_d0):
            pts = np.array([tuple(jmesh.vertices[i].co) for i in grp])
            d1 = np.linalg.norm(pts[:, None, :] - pts[None, :, :], axis=2)
            max_btn_err = max(max_btn_err, float(np.max(np.abs(d1 - d0))))
    finally:
        jev.to_mesh_clear()
    check("p0_6_shape_key_sync_buttons_rigid", max_btn_err < 5e-4, {"max_btn_err": round(max_btn_err, 6)})

    # P1-3: Covered-body mask on torso top MUST NOT hide head/neck vertices above collar
    body2.data.shape_keys.key_blocks["Chest_Full"].value = 0.0
    bpy.context.view_layer.update()
    mask_mod.update_covered_body_mask(body2, jacket, mask_group="test_cov", mask_modifier="test_cov_mod")
    vg = body2.vertex_groups.get("test_cov")
    head_masked = 0
    if vg is not None:
        for v in body2.data.vertices:
            if v.co.z > 1.48:
                for g in v.groups:
                    if g.group == vg.index and g.weight > 0.5:
                        head_masked += 1
    check("p1_3_mask_protects_head_neck", head_masked == 0, {"head_masked": head_masked})


def main():
    try:
        test_1_profile_free_refit_matrix()
        test_2_movement_clipping_detect_and_fix()
        test_3_export_shape_keys_and_toggle_roundtrip()
        test_4_scene_program_commit_undo_and_linked_refusal()
        test_5_ui_audit_regressions_and_rerefit_safety()
        test_6_audit_regressions()
        test_7_visual_polish_p0_regressions()
        state["success"] = bool(state["checks"]) and all(state["checks"].values())
    except Exception:
        state["traceback"] = traceback.format_exc()
        state["success"] = False
    REPORT.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
    if not state["success"]:
        print("CLOTH_REFIT_TEST_FAILED:", json.dumps(state, indent=2))
        sys.exit(1)
    print("ANGELO_CLOTH_REFIT_TEST_OK (%d checks passed)" % len(state["checks"]))


if __name__ == "__main__":
    main()
