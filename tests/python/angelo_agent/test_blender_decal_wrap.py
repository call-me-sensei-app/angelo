# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3.1 BACKGROUND suite verifying v4.0.0 Conform Decals upgrades:
double-sided curved shells, Procrustes sphere relaxation, smooth placement normals & overhang guard,
rotated/scaled hover normal accuracy, angle=0 auto in decal_place, deformation-safe Facing Fade & Cycles
bake attenuation, on-demand |controls Roughness & Normal Strength (Alt+D isolation & keyframed animation),
synchronous decal_edit (with refusal rollback) / decal_inspect / decal_switch_conform, sibling-safe &
follow-respecting flush before bake, rotation-keyed WYSIWYG hover preview cache, and save/reopen parity."""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json  # noqa: E402
import math  # noqa: E402
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402

import bmesh  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Matrix  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts" / "addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

import angelo_agent  # noqa: E402
if not hasattr(bpy.types.Object, "angelo_decal"):
    angelo_agent.register()

from angelo_agent import (  # noqa: E402
    decal,
    decal_bake,
    decal_edit_ops,
    decal_material,
    decal_material_controls as controls_mod,
    decal_ops,
    decal_props,
    decal_seat,
    decal_tool,
    decal_tool_draw,
    decal_verify,
)

report = {"checks": {}, "observed": {}, "binary": bpy.app.binary_path, "success": False}


def check(name, cond, **obs):
    report["checks"][name] = bool(cond)
    if obs:
        report["observed"][name] = obs


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if not hasattr(bpy.types.Object, "angelo_decal"):
        angelo_agent.register()
    decal.forget()
    decal_props.stale()


def make_mat(name, color=(0.5, 0.5, 0.5, 1.0), rough=0.5):
    m = bpy.data.materials.new(name)
    if m.node_tree is None:
        m.use_nodes = True
    bsdf = next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = color
    bsdf.inputs["Roughness"].default_value = rough
    return m


def make_cyl_uv(name="Cyl", segs=48, r=0.4, depth=1.6, smooth=True):
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=False, segments=segs, radius1=r, radius2=r, depth=depth)
    bm.to_mesh(mesh)
    bm.free()
    if smooth:
        mesh.shade_smooth()
    uv = mesh.uv_layers.new(name="UVMap")
    for poly in mesh.polygons:
        angles = []
        for li in poly.loop_indices:
            co = mesh.vertices[mesh.loops[li].vertex_index].co
            angles.append(math.atan2(co.y, co.x))
        # Unwrap continuously across the +-pi seam per face so baked texels never stretch across UV.
        ref = angles[0]
        for li, a in zip(poly.loop_indices, angles):
            if a - ref > math.pi:
                a -= 2.0 * math.pi
            elif a - ref < -math.pi:
                a += 2.0 * math.pi
            co = mesh.vertices[mesh.loops[li].vertex_index].co
            uv.data[li].uv = ((a + math.pi) / (2.0 * math.pi), (co.z + depth / 2.0) / depth)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.data.materials.append(make_mat(name + "_Mat", color=(0.15, 0.15, 0.18, 1.0), rough=0.5))
    bpy.context.view_layer.update()
    return obj


def make_double_sided_cyl(name="DSCyl", segs=32, r=0.5, depth=1.8):
    mesh = bpy.data.meshes.new(name)
    th = np.linspace(0.0, 2.0 * math.pi, segs, endpoint=False)
    verts, faces = [], []
    for i in range(segs):
        verts.append((r * math.cos(th[i]), r * math.sin(th[i]), -depth / 2.0))
        verts.append((r * math.cos(th[i]), r * math.sin(th[i]), depth / 2.0))
    for i in range(segs):
        j = (i + 1) % segs
        v00, v01 = 2 * i, 2 * i + 1
        v10, v11 = 2 * j, 2 * j + 1
        faces.append((v00, v10, v11, v01))
        faces.append((v00, v01, v11, v10))  # Opposite-winding back face sharing exact vertices!
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    obj.data.materials.append(make_mat(name + "_Mat"))
    bpy.context.view_layer.update()
    return obj


def read_pixels(img):
    arr = np.empty(img.size[0] * img.size[1] * 4, dtype=np.float32)
    img.pixels.foreach_get(arr)
    return arr.reshape(img.size[1], img.size[0], 4)


def run_suite():
    # 1. Double-sided curved shell wraps past 90 deg cleanly (no 1-face collapse).
    fresh()
    ds = make_double_sided_cyl()
    decs, _, _ = decal_tool.run(ds, {
        "decal": "hazard_stripes", "towards": [1.0, 0.0, 0.0], "size": [1.9, 0.5],
        "projection": "CONFORM", "angle": 150.0, "crease": 75.0,
    })
    f_ds = decal_verify.decal_facts(decs[0])
    check("double_sided_cylinder_wraps_past_90", f_ds["coverage"] > 0.98 and f_ds["stretch"] < 1.05,
          cov=f_ds["coverage"], stretch=f_ds["stretch"], faces=f_ds["faces"])

    # 2. Sphere Procrustes relaxation keeps high coverage & low p95 stretch.
    fresh()
    bpy.ops.mesh.primitive_uv_sphere_add(segments=36, ring_count=18, radius=1.0)
    sph = bpy.context.active_object
    sph.data.shade_smooth()
    sph.data.materials.append(make_mat("SphMat"))
    bpy.context.view_layer.update()
    decs_s, _, _ = decal_tool.run(sph, {
        "decal": "warning_sign", "towards": [1.0, 0.0, 0.0], "size": [1.1, 1.1],
        "projection": "CONFORM", "angle": 150.0, "crease": 75.0,
    })
    f_s = decal_verify.decal_facts(decs_s[0])
    rep_s = f_s.get("unfold_report") or {}
    check("sphere_procrustes_relaxed", bool(rep_s.get("relaxed")) and f_s["coverage"] > 0.98
          and f_s["stretch_p95"] < 1.35,
          relaxed=rep_s.get("relaxed"), cov=f_s["coverage"], stretch_p95=f_s["stretch_p95"],
          stretch=f_s["stretch"])

    # 3. Smooth placement normals + overhang guard on huge 60m host.
    fresh()
    cyl = make_cyl_uv("SmoothCyl", segs=12, r=0.5, depth=2.0, smooth=True)
    surf = decal.surface(cyl)
    # Probe a mid-facet point: smooth_hit must return radial normal, not faceted flat normal.
    ang = math.radians(15.0)
    mid = np.array([0.5 * math.cos(ang) * math.cos(math.pi / 12),
                    0.5 * math.sin(ang) * math.cos(math.pi / 12), 0.0])
    rad_expected = np.array([math.cos(ang), math.sin(ang), 0.0])
    found = surf.find_nearest(mid)
    sn = decal_seat.smooth_hit(surf, found[0], found[1])
    ang_err = math.degrees(math.acos(max(-1.0, min(1.0, float(sn @ rad_expected)))))
    check("smooth_hit_radial_normal", ang_err < 2.0, ang_err_deg=round(ang_err, 3))

    # Overhang guard: 60 m floor at z=0 with an overhang ceiling at z=0.04 m (4 cm above!).
    mesh_oh = bpy.data.meshes.new("Overhang60m")
    mesh_oh.from_pydata([
        (-30, -30, 0), (30, -30, 0), (30, 30, 0), (-30, 30, 0),
        (-1, -1, 0.04), (1, -1, 0.04), (1, 1, 0.04), (-1, 1, 0.04),
    ], [], [(0, 1, 2, 3), (4, 7, 6, 5)])
    mesh_oh.update()
    oh = bpy.data.objects.new("Overhang60m", mesh_oh)
    bpy.context.scene.collection.objects.link(oh)
    bpy.context.view_layer.update()
    oh_surf = decal.surface(oh)
    sn_oh = decal_seat.smooth_hit(oh_surf, np.array([0.0, 0.0, 0.0]), np.array([0.0, 0.0, 1.0]))
    check("smooth_hit_overhang_guard", float(sn_oh[2]) > 0.99, normal=sn_oh.tolist())

    # 4. Default material untouched; Roughness (OWN) & Normal Strength (NORMAL) Cycles bake + Alt+D + animation.
    fresh()
    plane_mesh = bpy.data.meshes.new("BakePlate")
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=8, y_segments=8, size=1.0)
    bm.to_mesh(plane_mesh)
    bm.free()
    uv = plane_mesh.uv_layers.new(name="UVMap")
    for poly in plane_mesh.polygons:
        for li in poly.loop_indices:
            co = plane_mesh.vertices[plane_mesh.loops[li].vertex_index].co
            uv.data[li].uv = ((co.x + 1.0) * 0.5, (co.y + 1.0) * 0.5)
    plate = bpy.data.objects.new("BakePlate", plane_mesh)
    bpy.context.scene.collection.objects.link(plate)
    plate.data.materials.append(make_mat("PlateMat", color=(0.5, 0.5, 0.5, 1.0), rough=0.5))
    bpy.context.view_layer.update()

    # Default OWN sticker keeps non-|controls key.
    d_def = decal_tool.run(plate, {"decal": "warning_sign", "finish": "OWN", "size": [0.3, 0.3], "offset": [0.0, 0.6]})[0][0]
    k_def = d_def.data.materials[0].get(decal_material.KEY, "")
    check("default_material_key_unchanged", not k_def.endswith("|controls"), key=k_def)

    # Two OWN stickers with roughness 0.1 and 0.9 share ONE |controls material and bake distinct roughness!
    d_l = decal_tool.run(plate, {"decal": "warning_sign", "finish": "OWN", "roughness": 0.1,
                                 "size": [0.6, 0.6], "offset": [-0.5, -0.3]})[0][0]
    d_r = decal_tool.run(plate, {"decal": "warning_sign", "finish": "OWN", "roughness": 0.9,
                                 "size": [0.6, 0.6], "offset": [0.5, -0.3]})[0][0]
    k_l = d_l.data.materials[0].get(decal_material.KEY, "")
    check("controls_material_shared", k_l.endswith("|controls") and d_l.data.materials[0] == d_r.data.materials[0],
          key=k_l)

    # Alt+D linked duplicate safety: tweaking roughness on linked copy detaches mesh & preserves original!
    dup = d_def.copy()
    bpy.context.scene.collection.objects.link(dup)
    bpy.context.view_layer.update()
    orig_mat_before = d_def.data.materials[0]
    dup.angelo_decal.roughness = 0.05
    check("alt_d_look_changed_isolates_sibling",
          d_def.data != dup.data and d_def.data.materials[0] == orig_mat_before
          and dup.data.materials[0].get(decal_material.KEY, "").endswith("|controls"))
    bpy.data.objects.remove(dup, do_unlink=True)
    bpy.data.objects.remove(d_def, do_unlink=True)

    # Keyframed roughness forces |controls even when frame value == default 0.35!
    d_anim = decal_tool.run(plate, {"decal": "warning_sign", "finish": "OWN",
                                    "size": [0.25, 0.25], "offset": [0.0, 0.65]})[0][0]
    d_anim.keyframe_insert(data_path="angelo_decal.roughness", frame=1)
    decal.reproject(d_anim)
    check("animated_roughness_binds_controls",
          d_anim.data.materials[0].get(decal_material.KEY, "").endswith("|controls"),
          key=d_anim.data.materials[0].get(decal_material.KEY, ""))
    bpy.data.objects.remove(d_anim, do_unlink=True)

    # Cycles bake verifies distinct roughness 0.1 vs 0.9 in ORM green channel.
    decal_bake.bake(bpy.context, plate, size=512)
    out = plate.get(decal_bake.OUTPUTS)
    orm_img = out["orm"]
    orm_px = read_pixels(orm_img)
    h, w = orm_px.shape[:2]
    # Left sticker center at x=-0.5, y=-0.3 -> u=0.25, v=0.35; right at x=+0.5 -> u=0.75, v=0.35
    r_left = float(orm_px[int(0.35 * h), int(0.25 * w), 1])
    r_right = float(orm_px[int(0.35 * h), int(0.75 * w), 1])
    check("cycles_bake_roughness_controls", abs(r_left - 0.1) < 0.08 and abs(r_right - 0.9) < 0.08,
          r_left=round(r_left, 4), r_right=round(r_right, 4))
    decal_bake.unbake(plate)

    # Normal strength = 0 flattens relief decal in Cycles Normal bake.
    for d in list(decal.decals_of(plate)):
        bpy.data.objects.remove(d, do_unlink=True)
    d_n = decal_tool.run(plate, {"decal": "panel_inset", "normal_strength": 0.0, "size": [0.8, 0.8]})[0][0]
    decal_bake.bake(bpy.context, plate, size=512)
    nrm_px = read_pixels(plate[decal_bake.OUTPUTS]["normal"])
    nh, nw = nrm_px.shape[:2]
    sub = nrm_px[nh // 4: 3 * nh // 4, nw // 4: 3 * nw // 4, :3]
    flat_err = float(np.max(np.abs(sub - np.array([0.5, 0.5, 1.0]))))
    check("cycles_bake_normal_strength_zero_flat", flat_err < 0.03, flat_err=round(flat_err, 4))

    # 5. Facing Fade attribute + Cycles bake attenuation + reset-to-0 attribute cleanup + scripted set-then-bake flush!
    fresh()
    c_fade = make_cyl_uv("FadeCyl", segs=48, r=0.4, depth=1.6, smooth=True)
    # High-contrast dark host so full decal (0 deg) vs faded wing (~112 deg) vs untouched back (180 deg) is stark.
    c_fade.data.materials[0].node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.01, 0.01, 0.02, 1.0)
    d_f = decal_tool.run(c_fade, {
        "decal": "hazard_stripes", "towards": [1.0, 0.0, 0.0], "size": [1.75, 0.45],
        "projection": "PLANAR", "angle": 80.0, "finish": "OWN",
    })[0][0]
    # Scripted raw property mutation WITHOUT waiting for timer -> immediate decal_bake MUST flush!
    d_f.angelo_decal.projection = "CONFORM"
    d_f.angelo_decal.angle = 120.0
    d_f.angelo_decal.fade = 40.0
    decal_bake.bake(bpy.context, c_fade, size=512)
    # After flush+bake, fade attribute must exist spanning [0, >0.85] and mesh must wrap past x=-0.15!
    f_attr = d_f.data.attributes.get(controls_mod.FADE_ATTR)
    f_vals = np.empty(len(d_f.data.loops), dtype=np.float32) if f_attr is not None else np.zeros(0)
    if f_attr is not None:
        f_attr.data.foreach_get("value", f_vals)
    wx = [(d_f.matrix_world @ v.co).x for v in d_f.data.vertices]
    check("scripted_set_then_bake_flushes_conform_and_fade",
          f_attr is not None and float(f_vals.min()) < 0.05 and float(f_vals.max()) > 0.85 and min(wx) < -0.15,
          has_attr=f_attr is not None, f_min=round(float(f_vals.min()), 3) if len(f_vals) else -1,
          f_max=round(float(f_vals.max()), 3) if len(f_vals) else -1, min_x=round(min(wx), 4))
    # Verify baked color attenuates inside the [80 deg, 120 deg] fade band (~112 deg) toward untouched host (180 deg).
    base_px = read_pixels(c_fade[decal_bake.OUTPUTS]["base"])
    bh, bw = base_px.shape[:2]
    band_y = slice(int(0.40 * bh), int(0.60 * bh))
    host_rgb = base_px[band_y, 8:24, :3].mean(axis=(0, 1))
    center_rgb = base_px[band_y, bw // 2 - 6: bw // 2 + 7, :3].mean(axis=(0, 1))  # atan2(0, 1)=0 -> u=0.5
    gx = int(((math.radians(112.0) + math.pi) / (2.0 * math.pi)) * bw) % bw
    grazing_rgb = base_px[band_y, max(0, gx - 6): min(bw, gx + 7), :3].mean(axis=(0, 1))
    center_delta = float(np.linalg.norm(center_rgb - host_rgb))
    grazing_delta = float(np.linalg.norm(grazing_rgb - host_rgb))
    check("facing_fade_attenuates_cycles_bake",
          center_delta > 0.25 and grazing_delta < center_delta * 0.45,
          center_delta=round(center_delta, 4), grazing_delta=round(grazing_delta, 4))
    decal_bake.unbake(c_fade)

    # Reset fade -> 0 via typed decal_edit synchronously removes stale fade attribute & restores default material!
    facts_e, checks_e = decal_edit_ops.edit_decal(d_f, fade=0.0, angle=175.0)
    check("decal_edit_fade_reset_cleans_attr_and_material",
          d_f.data.attributes.get(controls_mod.FADE_ATTR) is None
          and not d_f.data.materials[0].get(decal_material.KEY, "").endswith("|controls")
          and facts_e["fade"] == 0.0 and facts_e["angle"] == 175.0,
          has_attr=d_f.data.attributes.get(controls_mod.FADE_ATTR) is not None,
          key=d_f.data.materials[0].get(decal_material.KEY, ""))

    # 6. Typed operators: decal_edit, decal_inspect, decal_switch_conform + WYSIWYG hover preview cache.
    d_p = decal_tool.run(c_fade, {
        "decal": "warning_sign", "towards": [-1.0, 0.0, 0.0], "size": [0.75, 0.35],
        "projection": "PLANAR", "angle": 80.0,
    })[0][0]
    f_planar = decal_edit_ops.inspect_decal(d_p)["facts"]
    with bpy.context.temp_override(active_object=d_p, object=d_p, selected_objects=[d_p]):
        res_sw = bpy.ops.angelo.decal_switch_conform()
    f_after = json.loads(d_p.angelo_decal.facts)["facts"]
    check("switch_to_conform_reduces_stretch",
          res_sw == {"FINISHED"} and f_after["projection"] == "CONFORM"
          and f_after["stretch"] < f_planar["stretch"] and f_after["stretch"] < 1.05,
          before=f_planar["stretch"], after=f_after["stretch"])

    with bpy.context.temp_override(active_object=d_p, object=d_p, selected_objects=[d_p]):
        res_ed = bpy.ops.angelo.decal_edit(finish="OWN", roughness=0.22, fade=15.0)
        res_in = bpy.ops.angelo.decal_inspect()
    f_in = json.loads(d_p.angelo_decal.facts)["facts"]
    check("typed_decal_edit_and_inspect_roundtrip",
          res_ed == {"FINISHED"} and res_in == {"FINISHED"}
          and abs(f_in["roughness"] - 0.22) < 1e-3 and abs(f_in["fade"] - 15.0) < 1e-3,
          roughness=f_in["roughness"], fade=f_in["fade"])

    # Hover preview cache produces valid triangulated conforming geometry and updates on Ctrl+Wheel rotation.
    cache = decal_tool_draw.HoverPreviewCache()
    box_h = np.array(d_p.matrix_world)
    verts_h, uvs_h, border_h = cache.get(c_fade, box_h, 175.0, 75.0, 0.35, force=True)
    rot45 = np.array(Matrix.Rotation(math.radians(45.0), 4, 'Z'))
    box_rot = box_h @ rot45
    verts_r, uvs_r, border_r = cache.get(c_fade, box_rot, 175.0, 75.0, 0.35, force=True)
    check("hover_preview_cache_builds_conforming_mesh",
          bool(verts_h) and len(verts_h) == len(uvs_h) and len(verts_h) % 3 == 0 and bool(border_h)
          and bool(verts_r) and verts_r != verts_h,
          tri_verts=len(verts_h or ()), border_pts=len(border_h or ()), rot_changed=verts_r != verts_h)

    # 6b. NEON/Opus audit regressions: angle=0 auto in decal_place, edit_decal refusal rollback,
    #     flush(obj) sibling preservation + flush(host) follow=False respect, rotated/scaled hover normal.
    with bpy.context.temp_override(active_object=c_fade, object=c_fade, selected_objects=[c_fade]):
        res_auto = bpy.ops.angelo.decal_place(
            decal="hazard_stripes", towards=(0.0, 1.0, 0.0), size=(1.6, 0.4), projection="CONFORM", angle=0.0,
        )
    d_auto = bpy.context.active_object
    f_auto = decal_verify.decal_facts(d_auto)
    check("angle_zero_auto_in_decal_place",
          res_auto == {"FINISHED"} and abs(d_auto.angelo_decal.angle - 175.0) < 1e-3 and f_auto["coverage"] > 0.95,
          angle=d_auto.angelo_decal.angle, cov=f_auto["coverage"])

    # edit_decal refusal must leave settings untouched (collapsed transform triggers Refused in refit).
    old_state = (d_auto.angelo_decal.projection, d_auto.angelo_decal.angle, d_auto.angelo_decal.fade)
    saved_scale_z = d_auto.scale.z
    d_auto.scale.z = 0.0
    bpy.context.view_layer.update()
    refused_ok = False
    try:
        decal_edit_ops.edit_decal(d_auto, projection="PLANAR", angle=60.0, fade=20.0)
    except Exception:
        refused_ok = True
    after_state = (d_auto.angelo_decal.projection, d_auto.angelo_decal.angle, d_auto.angelo_decal.fade)
    d_auto.scale.z = saved_scale_z
    bpy.context.view_layer.update()
    check("edit_decal_refusal_restores_settings", refused_ok and after_state == old_state,
          refused=refused_ok, before=old_state, after=after_state)

    # flush(obj=dA) must preserve dirty sibling dB and flush(host) must respect follow=False on dC!
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(5.0, 0.0, 0.0))
    cube_f = bpy.context.active_object
    cube_f.data.materials.append(make_mat("FlushCubeMat"))
    bpy.context.view_layer.update()
    d_a = decal_tool.run(cube_f, {"decal": "warning_sign", "towards": [0, 0, 1], "size": [0.4, 0.4], "offset": [-0.4, 0.0]})[0][0]
    d_b = decal_tool.run(cube_f, {"decal": "warning_sign", "towards": [0, 0, 1], "size": [0.4, 0.4], "offset": [0.4, 0.0]})[0][0]
    d_c = decal_tool.run(cube_f, {"decal": "warning_sign", "towards": [0, 0, 1], "size": [0.4, 0.4], "offset": [0.0, 0.4]})[0][0]
    d_c.angelo_decal.follow = False
    # Raise top face of cube by +0.05 m (inside decal box half-depth) and flag host dirty (simulating _flag).
    for v in cube_f.data.vertices:
        if v.co.z > 0.5:
            v.co.z += 0.05
    cube_f.data.update()
    bpy.context.view_layer.update()
    decal_props._dirty_hosts.add(cube_f.session_uid)
    decal_props.flush(obj=d_a)
    za = max((d_a.matrix_world @ v.co).z for v in d_a.data.vertices)
    b_queued = d_b.session_uid in decal_props._dirty_decals
    decal_props.flush(host=cube_f)
    zb = max((d_b.matrix_world @ v.co).z for v in d_b.data.vertices)
    zc = max((d_c.matrix_world @ v.co).z for v in d_c.data.vertices)
    check("flush_preserves_siblings_and_respects_follow",
          za > 1.04 and b_queued and zb > 1.04 and zc < 1.02,
          za=round(za, 4), b_queued=b_queued, zb=round(zb, 4), zc=round(zc, 4))

    # Rotated & non-uniformly scaled host uses M^T (not M^-T) for local_n in smooth_hit!
    rot_cyl = make_cyl_uv("RotScaleCyl", segs=16, r=0.5, depth=2.0, smooth=True)
    rot_cyl.location = (10.0, 0.0, 0.0)
    rot_cyl.rotation_euler = (0.0, 0.0, math.radians(90.0))
    rot_cyl.scale = (1.0, 3.0, 1.0)
    bpy.context.view_layer.update()
    g_rs = bpy.context.evaluated_depsgraph_get()
    hit_ok, loc_rs, nrm_rs, poly_rs, obj_rs, _ = bpy.context.scene.ray_cast(g_rs, (10.0, 4.0, 0.0), (0.0, -1.0, 0.0))
    surf_rs = decal.surface(rot_cyl, g_rs)
    local_n_rs = np.array(rot_cyl.matrix_world.to_3x3().transposed() @ nrm_rs, dtype=np.float64)
    sn_rs = decal_seat.smooth_hit(surf_rs, np.array(loc_rs, dtype=np.float64),
                                  np.array(nrm_rs.normalized(), dtype=np.float64),
                                  polygon=poly_rs, native_normal=local_n_rs)
    err_rs = math.degrees(math.acos(max(-1.0, min(1.0, float(sn_rs @ np.array([0.0, 1.0, 0.0]))))))
    check("rotated_scaled_host_hover_normal_accuracy", hit_ok and obj_rs == rot_cyl and err_rs < 2.0,
          err_deg=round(err_rs, 3))

    # 7. Save & reopen preserves projection, fade, roughness, normal_strength, and |controls!
    d_p_name = d_p.name
    with tempfile.TemporaryDirectory() as tmp:
        blend_path = str(Path(tmp) / "decal_wrap_v400.blend")
        bpy.ops.wm.save_as_mainfile(filepath=blend_path)
        bpy.ops.wm.open_mainfile(filepath=blend_path)
        reloaded = bpy.data.objects.get(d_p_name)
        check("save_reopen_preserves_wrap_fade_and_controls",
              reloaded is not None
              and reloaded.angelo_decal.projection == "CONFORM"
              and abs(reloaded.angelo_decal.fade - 15.0) < 1e-3
              and abs(reloaded.angelo_decal.roughness - 0.22) < 1e-3
              and reloaded.data.materials[0].get(decal_material.KEY, "").endswith("|controls"))

    report["success"] = bool(report["checks"]) and all(report["checks"].values())
    out_dir = Path(os.environ.get("ANGELO_QA_DIR") or os.environ.get("ANGELO_EVAL_OUT")
                   or tempfile.mkdtemp(prefix="angelo-decal-wrap-"))
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "decal-wrap.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    failed = sorted(k for k, v in report["checks"].items() if not v)
    print("DECAL_WRAP_V400_CHECKS:", len(report["checks"]), "FAILED:", json.dumps(failed))
    if not report["success"]:
        print("DECAL_WRAP_V400_REPORT:", json.dumps(report, sort_keys=True))
        sys.exit(1)
    print("ANGELO_DECAL_WRAP_V400_OK")


if __name__ == "__main__":
    run_suite()
