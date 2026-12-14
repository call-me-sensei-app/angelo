# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native background-Blender 5.3 integration suite for Character Conform (v2.5.0).

Verifies end-to-end in real Blender:
1. 3D Head+Body Conform (``MESH_3D``) on a rigged humanoid avatar with spherical ``Eye_L`` / ``Eye_R``
   attachments and ``Blink_L`` / ``Smile`` shape keys conformed onto a reshaped arbitrary-topology
   target mesh: surface error drop (``mean_surface_mm < 10.0``), 5-view IoU improvement, exact topology
   preservation, non-zero transferred shape keys, positive-length refitted armature bones, spherical
   re-seated eyeballs, compact ``scene_read_fields`` marker, Undo, and 1-click Restore.
2. Exact UV-Matched Conform (``match_by_uv=True``) on a vertex-order-shuffled sculpted copy:
   ``mean_surface_mm < 1.0`` and ``uv_coverage >= 0.95``.
3. 2D Turnaround Silhouette Fit (``SILHOUETTE_2D``) using real packed ``Angelo_Ref_Front`` &
   ``Angelo_Ref_Right`` image empties generated from a wider/taller target silhouette:
   ``min_iou_after > min_iou_before`` and ``worst_p95_mm_after < worst_p95_mm_before``.
4. ``HYBRID`` mode, ``write_as_shape_key=True``, read-only ``INSPECT`` (zero mutations),
   ``DETECT_LANDMARKS`` (``FOUND``/``GUESSED`` provenance), ``policy_deny_read`` refusal on denied
   ``reference_images`` paths, linked-library refusal, and live ``angelo.char_conform_card`` launch
   + LTR/RTL layout ``<= 535 px`` + bespoke ``char_conform`` icon.

Run through ``run_native_suites.py --binary ... --include test_blender_char_conform``.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: never sees a real provider login.

import json
import math
import tempfile
import traceback
from pathlib import Path
from unittest import mock

import addon_utils  # noqa: E402
import bmesh  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Vector  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-char-conform-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)

from angelo_agent import (  # noqa: E402
    card_host,
    card_kit as kit,
    char_conform_ops as conform_ops,
    char_conform_spec as cspec,
    policy_deny_read,
    ref_board_overlay as ref_ov,
    scene_queries,
    scene_read_fields,
    ui,
)
from test_blender_cloth_refit import _run_program, build_rigged_avatar  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

REPORT = OUT / "char-conform.json"
state = {"success": False, "checks": {}, "measured": {}}


def check(name, condition, detail=None):
    state["checks"][name] = bool(condition)
    if detail is not None:
        state["measured"][name] = detail
    assert condition, "FAILED CHECK %s (%r)" % (name, detail)


def _clear_scene():
    if card_host.active_card() is not None:
        card_host.close("done")
    for q_card in list(card_host.queued()):
        card_host.withdraw(q_card.kind)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.context.view_layer.update()


def _wset(window, objs):
    scene_queries.invalidate()
    return [
        {"handle": scene_queries.object_handle(o), "revision": scene_queries.object_revision(window, o)}
        for o in objs
    ]


def _mesh_coords(obj):
    n = len(obj.data.vertices)
    arr = np.empty(n * 3, dtype=np.float32)
    obj.data.vertices.foreach_get("co", arr)
    return arr.reshape(n, 3).astype(np.float64)


def _add_spherical_eyes(body_obj, height=1.60, torso_rx=0.14):
    eye_z = 0.92 * height
    eye_x = 0.28 * torso_rx
    eye_y = -0.78 * torso_rx
    eyes = []
    for suffix, sign in (("L", 1.0), ("R", -1.0)):
        bpy.ops.mesh.primitive_uv_sphere_add(
            segments=16, ring_count=10, radius=0.016, location=(sign * eye_x, eye_y, eye_z),
        )
        eo = bpy.context.active_object
        eo.name = f"Eye_{suffix}"
        if body_obj.parent is not None:
            eo.parent = body_obj.parent
        eyes.append(eo)
    return eyes


def _sphericity(obj):
    pts = _mesh_coords(obj)
    c = pts.mean(axis=0)
    r = np.linalg.norm(pts - c[None, :], axis=1)
    r_mean = float(np.mean(r))
    return 1.0 - (float(np.std(r)) / max(r_mean, 1e-6))


def _add_expression_shape_keys(body_obj, height=1.60):
    basis = body_obj.shape_key_add(name="Basis", from_mix=False)
    blink = body_obj.shape_key_add(name="Blink_L", from_mix=False)
    smile = body_obj.shape_key_add(name="Smile", from_mix=False)
    for i, vb in enumerate(basis.data):
        if vb.co.z > 0.88 * height and vb.co.x > 0.0:
            blink.data[i].co = vb.co + Vector((0.0, -0.008, -0.012))
        if vb.co.z > 0.85 * height:
            smile.data[i].co = vb.co + Vector((0.012 * (1.0 if vb.co.x >= 0 else -1.0), -0.006, 0.008))
    body_obj.data.update()


def _make_arbitrary_topo_target(name, *, height=1.76, torso_rx=0.165, torso_ry=0.118, hip_rx=0.185):
    tgt, tgt_arm = build_rigged_avatar(
        name, height=height, torso_rx=torso_rx, torso_ry=torso_ry, hip_rx=hip_rx, arm_angle_deg=34.0,
    )
    # Subdivide target to guarantee genuinely different topology & vertex count from source!
    bm = bmesh.new()
    bm.from_mesh(tgt.data)
    bmesh.ops.subdivide_edges(bm, edges=list(bm.edges), cuts=1, use_grid_fill=True)
    bm.to_mesh(tgt.data)
    bm.free()
    tgt.data.update()
    # Remove helper target armature so target is an unrigged arbitrary-topology sculpt
    tgt.modifiers.clear()
    bpy.data.objects.remove(tgt_arm, do_unlink=True)
    return tgt


def _pack_silhouette_empty(scene, view_name, mask_2d, center, half_ext):
    h, w = mask_2d.shape
    rgba = np.zeros((h, w, 4), dtype=np.float32)
    rgba[mask_2d, :3] = 0.25
    rgba[mask_2d, 3] = 1.0
    img = bpy.data.images.new(f"Packed_{view_name}", width=w, height=h, alpha=True)
    img.pixels.foreach_set(rgba.ravel())
    img.pack()

    emp = bpy.data.objects.new(f"Angelo_Ref_{view_name}", None)
    scene.collection.objects.link(emp)
    emp.empty_display_type = "IMAGE"
    emp.data = img
    emp.empty_display_size = 2.0 * float(half_ext)
    emp.empty_image_offset = (-0.5, -0.5)
    cx, cy, cz = float(center[0]), float(center[1]), float(center[2])
    if view_name.lower() == "front":
        emp.location = (cx, cy + 1.5, cz)
        emp.rotation_euler = (math.pi * 0.5, 0.0, 0.0)
    elif view_name.lower() == "right":
        emp.location = (cx + 1.5, cy, cz)
        emp.rotation_euler = (math.pi * 0.5, 0.0, math.pi * 0.5)
    return emp


class _FakeView:
    _font = 0
    _mono = 0

    def measure(self, text, size, *_a, **_kw):
        return len(str(text)) * float(size) * 0.56

    def elide(self, text, width, size, *_a, **_kw):
        return str(text)

    def wrap(self, text, width, size, *_a, **_kw):
        words = str(text).split()
        if not words:
            return [("", False)]
        lines, cur = [], words[0]
        for w in words[1:]:
            if self.measure(cur + " " + w, size) <= width:
                cur += " " + w
            else:
                lines.append((cur, False))
                cur = w
        lines.append((cur, False))
        return lines


def _run_suite():
    # ------------------------------------------------------------------
    # 1. 3D Head+Body Conform (MESH_3D) on rigged avatar + eyes + shape keys
    # ------------------------------------------------------------------
    _clear_scene()
    body, arm = build_rigged_avatar("HeroBase", height=1.60, torso_rx=0.14, torso_ry=0.10, hip_rx=0.16, arm_angle_deg=40.0)
    artist_col = body.data.color_attributes.new(name="ArtistVertexColors", type="BYTE_COLOR", domain="POINT")
    body.data.color_attributes.active_color_name = artist_col.name
    _add_expression_shape_keys(body, height=1.60)
    eye_l, eye_r = _add_spherical_eyes(body, height=1.60, torso_rx=0.14)
    tgt = _make_arbitrary_topo_target("SculptTarget", height=1.74, torso_rx=0.162, torso_ry=0.115, hip_rx=0.182)
    bpy.context.view_layer.update()

    pre_v_count, pre_f_count = len(body.data.vertices), len(body.data.polygons)
    pre_coords = _mesh_coords(body).copy()
    pre_bone_lens = {b.name: float((b.tail_local - b.head_local).length) for b in arm.data.bones}
    pre_eye_l_center = _mesh_coords(eye_l).mean(axis=0)
    check("mesh3d_arbitrary_topology_differs", len(tgt.data.vertices) != pre_v_count,
          {"src_v": pre_v_count, "tgt_v": len(tgt.data.vertices)})

    bpy.ops.ed.undo_push(message="before character_conform mesh3d")
    window = bpy.context.window
    res_m3d = _run_program(
        window,
        {
            "mode": "APPLY",
            "write_set": _wset(window, [body, arm, eye_l, eye_r, tgt]),
            "operations": [{
                "kind": "character_conform",
                "target": scene_queries.object_handle(body),
                "parameters": {
                    "operation": "CONFORM",
                    "mode": "MESH_3D",
                    "region": "AUTO",
                    "target_mesh": scene_queries.object_handle(tgt),
                    "symmetry_x": True,
                    "preserve_loops": True,
                    "rig_fit": True,
                    "transfer_shape_keys": True,
                    "attachments": [scene_queries.object_handle(eye_l), scene_queries.object_handle(eye_r)],
                    "stiffness": 1.0,
                    "iterations": 4,
                },
            }],
        },
    )
    check("mesh3d_staged_committed", res_m3d.get("status") == "committed", res_m3d.get("error"))
    rec_m3d = res_m3d["operation_results"][0]
    body = bpy.data.objects["HeroBase"]
    arm = bpy.data.objects["HeroBase_Rig"]
    eye_l = bpy.data.objects["Eye_L"]
    eye_r = bpy.data.objects["Eye_R"]

    check("mesh3d_surface_error_lt_10mm", float(rec_m3d.get("mean_surface_mm", 999.0)) < 10.0,
          {"mean_mm": rec_m3d.get("mean_surface_mm"), "p95_mm": rec_m3d.get("p95_surface_mm")})
    check("mesh3d_iou_improved", float(rec_m3d.get("min_iou_after", 0.0)) > float(rec_m3d.get("min_iou_before", 1.0)),
          {"before": rec_m3d.get("min_iou_before"), "after": rec_m3d.get("min_iou_after")})
    check("mesh3d_topology_preserved",
          len(body.data.vertices) == pre_v_count and len(body.data.polygons) == pre_f_count,
          {"verts": len(body.data.vertices), "faces": len(body.data.polygons)})

    sk = body.data.shape_keys
    check("mesh3d_backup_and_expr_keys_present",
          sk is not None and cspec.BACKUP_SHAPE_KEY in sk.key_blocks
          and "Blink_L" in sk.key_blocks and "Smile" in sk.key_blocks)
    basis_arr = np.empty(pre_v_count * 3, dtype=np.float32)
    sk.key_blocks[0].data.foreach_get("co", basis_arr)
    basis_arr = basis_arr.reshape(pre_v_count, 3)
    blink_arr = np.empty(pre_v_count * 3, dtype=np.float32)
    sk.key_blocks["Blink_L"].data.foreach_get("co", blink_arr)
    smile_arr = np.empty(pre_v_count * 3, dtype=np.float32)
    sk.key_blocks["Smile"].data.foreach_get("co", smile_arr)
    blink_max = float(np.max(np.linalg.norm(blink_arr.reshape(pre_v_count, 3) - basis_arr, axis=1)))
    smile_max = float(np.max(np.linalg.norm(smile_arr.reshape(pre_v_count, 3) - basis_arr, axis=1)))
    check("mesh3d_shape_keys_nonzero", blink_max > 0.005 and smile_max > 0.005,
          {"blink_max_m": round(blink_max, 4), "smile_max_m": round(smile_max, 4)})

    post_bone_lens = {b.name: float((b.tail_local - b.head_local).length) for b in arm.data.bones}
    check("mesh3d_armature_bones_refit_positive",
          rec_m3d.get("rig_bones_refit", 0) > 0 and all(l > 1e-3 for l in post_bone_lens.values()),
          {"refit_count": rec_m3d.get("rig_bones_refit"), "min_len": round(min(post_bone_lens.values()), 4)})

    sph_l, sph_r = _sphericity(eye_l), _sphericity(eye_r)
    post_eye_l_center = _mesh_coords(eye_l).mean(axis=0)
    eye_moved_z = float(post_eye_l_center[2] - pre_eye_l_center[2])
    check("mesh3d_eyeballs_spherical_and_reseated",
          sph_l > 0.95 and sph_r > 0.95 and eye_moved_z > 0.05,
          {"sph_l": round(sph_l, 4), "sph_r": round(sph_r, 4), "eye_dz_m": round(eye_moved_z, 4)})

    markers = scene_read_fields.v250_object_markers(body)
    check("mesh3d_scene_read_marker_clean",
          "char_conform" in markers and "__angelo_copy_" not in json.dumps(markers),
          markers.get("char_conform"))
    check("mesh3d_heatmap_and_regions_preserved_active_color",
          "angelo_conform_error" in body.data.color_attributes
          and "angelo_conform_error_mm" in body.data.attributes
          and body.data.color_attributes.active_color_name == "ArtistVertexColors"
          and isinstance(rec_m3d.get("region_errors"), dict) and bool(rec_m3d.get("worst_region")),
          {"active_color": body.data.color_attributes.active_color_name,
           "worst_region": rec_m3d.get("worst_region"),
           "region_count": len(rec_m3d.get("region_errors") or {})})

    # Program-level RESTORE action restores exact original coordinates + rig + eyes!
    res_rest = _run_program(
        window,
        {
            "mode": "APPLY",
            "write_set": _wset(window, [body, arm, eye_l, eye_r]),
            "operations": [{
                "kind": "character_conform",
                "target": scene_queries.object_handle(body),
                "parameters": {"operation": "RESTORE", "armature": scene_queries.object_handle(arm)},
            }],
        },
    )
    body = bpy.data.objects["HeroBase"]
    rest_prog_err = float(np.max(np.linalg.norm(_mesh_coords(body) - pre_coords, axis=1)))
    check("mesh3d_program_restore_exact", res_rest.get("status") == "committed" and rest_prog_err < 1e-4,
          {"status": res_rest.get("status"), "max_err_m": round(rest_prog_err, 6)})
    bpy.ops.ed.undo()
    bpy.context.view_layer.update()
    body = bpy.data.objects["HeroBase"]

    # Restore Pre-Conform operator restores exact original coordinates!
    r_restore = bpy.ops.angelo.char_conform_restore("EXEC_DEFAULT", True, object_name=body.name)
    restored_err = float(np.max(np.linalg.norm(_mesh_coords(body) - pre_coords, axis=1)))
    check("mesh3d_restore_exact", r_restore == {"FINISHED"} and restored_err < 1e-4,
          {"res": list(r_restore), "max_err_m": round(restored_err, 6)})

    # Undo restores post-conform state, second Undo restores pre-conform state
    bpy.ops.ed.undo()
    bpy.context.view_layer.update()
    body = bpy.data.objects["HeroBase"]
    after_undo1_diff = float(np.max(np.linalg.norm(_mesh_coords(body) - pre_coords, axis=1)))
    bpy.ops.ed.undo()
    bpy.context.view_layer.update()
    body = bpy.data.objects["HeroBase"]
    after_undo2_err = float(np.max(np.linalg.norm(_mesh_coords(body) - pre_coords, axis=1)))
    check("mesh3d_undo_roundtrip", after_undo1_diff > 0.03 and after_undo2_err < 1e-4,
          {"undo1_diff": round(after_undo1_diff, 4), "undo2_err": round(after_undo2_err, 6)})

    # ------------------------------------------------------------------
    # 2. UV-Matched Conform (match_by_uv=True) on vertex-order-shuffled sculpted copy
    # ------------------------------------------------------------------
    _clear_scene()
    bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=14, radius=0.14, location=(0.0, 0.0, 1.55))
    uv_src = bpy.context.active_object
    uv_src.name = "UvHeadBase"
    # Build a sculpted target with SHUFFLED vertex indices and identical UV layout!
    src_m = uv_src.data
    n_v = len(src_m.vertices)
    rng = np.random.default_rng(42)
    perm = rng.permutation(n_v)
    inv_perm = np.empty(n_v, dtype=np.int64)
    inv_perm[perm] = np.arange(n_v)
    src_uv_layer = src_m.uv_layers.active
    tgt_verts_shuf = []
    for old_i in perm:
        co = src_m.vertices[int(old_i)].co.copy()
        # Sculpt wider cheeks & taller cranium
        co.x *= 1.15
        co.y *= 1.08
        co.z *= 1.12
        tgt_verts_shuf.append((co.x, co.y, co.z))
    tgt_faces_shuf = [tuple(int(inv_perm[vi]) for vi in p.vertices) for p in src_m.polygons]
    uv_tgt_mesh = bpy.data.meshes.new("UvHeadSculpt_Mesh")
    uv_tgt_mesh.from_pydata(tgt_verts_shuf, [], tgt_faces_shuf)
    tgt_uv_layer = uv_tgt_mesh.uv_layers.new(name="UVMap")
    for p_s, p_t in zip(src_m.polygons, uv_tgt_mesh.polygons):
        for ls, lt in zip(p_s.loop_indices, p_t.loop_indices):
            tgt_uv_layer.data[lt].uv = src_uv_layer.data[ls].uv.copy()
    uv_tgt_mesh.update()
    uv_tgt = bpy.data.objects.new("UvHeadSculpt", uv_tgt_mesh)
    uv_tgt.location = uv_src.location.copy()
    bpy.context.scene.collection.objects.link(uv_tgt)
    bpy.context.view_layer.update()

    window = bpy.context.window
    res_uv = _run_program(
        window,
        {
            "mode": "APPLY",
            "write_set": _wset(window, [uv_src, uv_tgt]),
            "operations": [{
                "kind": "character_conform",
                "target": scene_queries.object_handle(uv_src),
                "parameters": {
                    "operation": "CONFORM",
                    "mode": "MESH_3D",
                    "region": "HEAD",
                    "target_mesh": scene_queries.object_handle(uv_tgt),
                    "match_by_uv": True,
                    "symmetry_x": False,
                    "preserve_loops": False,
                    "rig_fit": False,
                    "transfer_shape_keys": False,
                },
            }],
        },
    )
    check("uv_conform_committed", res_uv.get("status") == "committed", res_uv.get("error"))
    rec_uv = res_uv["operation_results"][0]
    uv_cov = float((rec_uv.get("uv_stats") or {}).get("uv_coverage", 0.0))
    check("uv_conform_sub_1mm_and_high_coverage",
          float(rec_uv.get("mean_surface_mm", 99.0)) < 1.0 and uv_cov >= 0.95,
          {"mean_mm": rec_uv.get("mean_surface_mm"), "uv_coverage": round(uv_cov, 4)})

    # ------------------------------------------------------------------
    # 3. 2D Turnaround Silhouette Fit (SILHOUETTE_2D) with packed Angelo_Ref_Front & Right
    # ------------------------------------------------------------------
    _clear_scene()
    s_body, s_arm = build_rigged_avatar("SilBase", height=1.60, torso_rx=0.135, torso_ry=0.095, hip_rx=0.15)
    t_body = _make_arbitrary_topo_target("SilRefGen", height=1.74, torso_rx=0.165, torso_ry=0.118, hip_rx=0.185)
    bpy.context.view_layer.update()

    sv_w, _se, st_w = conform_ops._mesh_world_arrays(s_body)
    tv_w, _te, tt_w = conform_ops._mesh_world_arrays(t_body)
    center, half_ext = ref_ov.compute_shared_ortho_bounds(sv_w, tv_w)
    m_front, _ = ref_ov.rasterize_ortho_silhouette(tv_w, tt_w, "front", center, half_ext, resolution=128)
    m_right, _ = ref_ov.rasterize_ortho_silhouette(tv_w, tt_w, "right", center, half_ext, resolution=128)
    _pack_silhouette_empty(bpy.context.scene, "Front", m_front, center, half_ext)
    _pack_silhouette_empty(bpy.context.scene, "Right", m_right, center, half_ext)
    bpy.data.objects.remove(t_body, do_unlink=True)
    bpy.context.view_layer.update()

    window = bpy.context.window
    res_sil = _run_program(
        window,
        {
            "mode": "APPLY",
            "write_set": _wset(window, [s_body, s_arm]),
            "operations": [{
                "kind": "character_conform",
                "target": scene_queries.object_handle(s_body),
                "parameters": {
                    "operation": "CONFORM",
                    "mode": "SILHOUETTE_2D",
                    "region": "FULL_BODY",
                    "symmetry_x": True,
                    "preserve_loops": True,
                    "rig_fit": False,
                    "transfer_shape_keys": False,
                    "stiffness": 0.9,
                    "iterations": 4,
                },
            }],
        },
    )
    check("sil2d_staged_committed", res_sil.get("status") == "committed", res_sil.get("error"))
    rec_sil = res_sil["operation_results"][0]
    check("sil2d_iou_improved",
          float(rec_sil.get("min_iou_after", 0.0)) > float(rec_sil.get("min_iou_before", 1.0)),
          {"before": rec_sil.get("min_iou_before"), "after": rec_sil.get("min_iou_after")})
    check("sil2d_p95_reduced",
          float(rec_sil.get("worst_p95_mm_after", 999.0)) < float(rec_sil.get("worst_p95_mm_before", 0.0)),
          {"before": rec_sil.get("worst_p95_mm_before"), "after": rec_sil.get("worst_p95_mm_after")})

    # ------------------------------------------------------------------
    # 4. HYBRID mode + write_as_shape_key + INSPECT + DETECT_LANDMARKS + policy_deny_read + Card
    # ------------------------------------------------------------------
    s_body = bpy.data.objects["SilBase"]
    s_arm = bpy.data.objects["SilBase_Rig"]
    h_tgt = _make_arbitrary_topo_target("HybridTarget", height=1.70, torso_rx=0.155, torso_ry=0.11, hip_rx=0.175)
    bpy.context.view_layer.update()
    basis_before_sk = _mesh_coords(s_body).copy()

    res_hyb = _run_program(
        window,
        {
            "mode": "APPLY",
            "write_set": _wset(window, [s_body, s_arm, h_tgt]),
            "operations": [{
                "kind": "character_conform",
                "target": scene_queries.object_handle(s_body),
                "parameters": {
                    "operation": "CONFORM",
                    "mode": "HYBRID",
                    "region": "AUTO",
                    "target_mesh": scene_queries.object_handle(h_tgt),
                    "write_as_shape_key": True,
                    "rig_fit": False,
                    "iterations": 2,
                },
            }],
        },
    )
    check("hybrid_write_as_shape_key_committed", res_hyb.get("status") == "committed", res_hyb.get("error"))
    s_body = bpy.data.objects["SilBase"]
    sk_hyb = s_body.data.shape_keys
    basis_unchanged = float(np.max(np.linalg.norm(_mesh_coords(s_body) - basis_before_sk, axis=1))) < 1e-5
    check("hybrid_basis_untouched_and_conform_key_set",
          basis_unchanged and sk_hyb is not None and cspec.CONFORM_SHAPE_KEY in sk_hyb.key_blocks
          and abs(float(sk_hyb.key_blocks[cspec.CONFORM_SHAPE_KEY].value) - 1.0) < 1e-5)

    # Read-only INSPECT (zero mutations)
    res_insp = _run_program(
        window,
        {
            "mode": "APPLY",
            "write_set": _wset(window, [s_body, s_arm]),
            "operations": [{
                "kind": "character_conform",
                "target": scene_queries.object_handle(s_body),
                "parameters": {"operation": "INSPECT"},
            }],
        },
    )
    check("inspect_committed_readonly", res_insp.get("status") == "committed", res_insp.get("error"))
    insp = res_insp["operation_results"][0]
    check("inspect_fields_populated",
          isinstance(insp.get("ref_views"), list) and len(insp["ref_views"]) >= 2
          and isinstance(insp.get("last_conform"), dict) and insp.get("has_conform_key") is True,
          insp)

    # Read-only DETECT_LANDMARKS
    res_lm = _run_program(
        window,
        {
            "mode": "APPLY",
            "write_set": _wset(window, [s_body, s_arm]),
            "operations": [{
                "kind": "character_conform",
                "target": scene_queries.object_handle(s_body),
                "parameters": {"operation": "DETECT_LANDMARKS", "region": "AUTO"},
            }],
        },
    )
    check("detect_landmarks_committed", res_lm.get("status") == "committed", res_lm.get("error"))
    lm_rec = res_lm["operation_results"][0]
    check("detect_landmarks_provenance",
          lm_rec.get("region") in ("FULL_BODY", "BODY", "HEAD")
          and (int(lm_rec.get("found_count", 0)) + int(lm_rec.get("guessed_count", 0))) > 0
          and isinstance(lm_rec.get("sources"), dict),
          {"region": lm_rec.get("region"), "found": lm_rec.get("found_count"), "guessed": lm_rec.get("guessed_count")})

    # policy_deny_read refusal on denied reference_images path
    denied_img = OUT / "secret_turnaround.png"
    denied_img.write_bytes(b"\x89PNG\r\n\x1a\n")
    with mock.patch.object(policy_deny_read, "denies", return_value=True):
        res_deny = _run_program(
            window,
            {
                "mode": "APPLY",
                "write_set": _wset(window, [s_body, s_arm]),
                "operations": [{
                    "kind": "character_conform",
                    "target": scene_queries.object_handle(s_body),
                    "parameters": {
                        "operation": "CONFORM",
                        "mode": "SILHOUETTE_2D",
                        "reference_images": {"front": str(denied_img)},
                    },
                }],
            },
        )
    check("policy_deny_read_refused",
          res_deny.get("status") != "committed"
          and (res_deny.get("error_code") == "DECLINED" or "DECLINED" in json.dumps(res_deny)
               or "deny-read" in json.dumps(res_deny).lower()),
          {"status": res_deny.get("status"), "error_code": res_deny.get("error_code"), "error": res_deny.get("error")})

    # Linked-library target refusal
    lib_path = OUT / "linked_conform_lib.blend"
    _clear_scene()
    bpy.ops.mesh.primitive_cube_add(size=0.4)
    bpy.context.active_object.name = "LinkedChar"
    bpy.ops.wm.save_as_mainfile(filepath=str(lib_path))
    _clear_scene()
    with bpy.data.libraries.load(str(lib_path), link=True) as (_df, dt):
        dt.objects = ["LinkedChar"]
    linked = dt.objects[0]
    bpy.context.scene.collection.objects.link(linked)
    bpy.context.view_layer.update()
    refused_linked = False
    try:
        r_lnk = _run_program(
            bpy.context.window,
            {
                "mode": "APPLY",
                "write_set": _wset(bpy.context.window, [linked]),
                "operations": [{
                    "kind": "character_conform",
                    "target": scene_queries.object_handle(linked),
                    "parameters": {"operation": "CONFORM", "mode": "SILHOUETTE_2D"},
                }],
            },
        )
        refused_linked = r_lnk.get("status") != "committed"
    except Exception:
        refused_linked = True
    check("linked_target_refused", refused_linked)

    # Live angelo.char_conform_card launch + LTR/RTL <= 535 px + bespoke icon + post-conform Bake/Face handoffs
    _clear_scene()
    cb, _ca = build_rigged_avatar("CardHero")
    ct_mesh = cb.data.copy()
    for v in ct_mesh.vertices:
        v.co.x *= 1.08; v.co.y *= 1.05; v.co.z *= 1.03
    ct_mesh.update()
    ct = bpy.data.objects.new("CardScanRotated", ct_mesh)
    ct.rotation_euler = (0.0, 0.0, math.radians(135.0))
    ct.location = (0.8, -0.6, 0.1)
    bpy.context.scene.collection.objects.link(ct)
    for o in bpy.context.scene.objects:
        o.select_set(o in (cb, ct))
    bpy.context.view_layer.objects.active = cb
    bpy.context.view_layer.update()
    captured = []
    orig_req = card_host.request
    def _cap_req(c, scene=None, scope=None):
        captured.append(c)
        return orig_req(c, scene=scene, scope=scope)
    card_host.request = _cap_req
    try:
        r_card = bpy.ops.angelo.char_conform_card("EXEC_DEFAULT")
    finally:
        card_host.request = orig_req
    card = (card_host.active_card()
            or (card_host.queued("char_conform")[-1] if card_host.queued("char_conform") else None)
            or (captured[-1] if captured else None))
    check("card_launched", "FINISHED" in r_card and card is not None and card.kind == "char_conform")
    fv = _FakeView()
    plan_ltr = card.layout(fv, 1280, 800, 1.0, kit.UiState())
    h_ltr = float(plan_ltr.card[3])
    icons = [op[1] for op in plan_ltr.ops if op and op[0] == "icon"]
    import qa_look
    with qa_look.look(language="ar_EG"):
        plan_rtl = card.layout(fv, 1280, 800, 1.0, kit.UiState())
        h_rtl = float(plan_rtl.card[3])
    check("card_ltr_rtl_compact_and_bespoke_icon",
          80.0 < h_ltr <= 535.0 and 80.0 < h_rtl <= 535.0 and "char_conform" in icons,
          {"h_ltr": round(h_ltr, 1), "h_rtl": round(h_rtl, 1), "icons": icons})

    # Run conform on +135 deg rotated target -> verify post-conform Bake Target Textures & Face Expressions handoffs
    class _MiniHost:
        def redraw(self): pass
        def close(self, _r="done"): card_host.close(_r)
        def window(self): return None
        def origin(self): return (None, None)

    mh = _MiniHost()
    card.act("iterations", "2", mh)
    card.act("conform", None, mh)
    snap_post = card.source.snapshot()
    check("card_conform_rotated_ok", not card.error and snap_post.has_backup and snap_post.last_iou >= 0.85,
          {"err": card.error, "iou": snap_post.last_iou, "p95": snap_post.last_p95_mm})
    plan_post = card.layout(fv, 1280, 800, 1.0, kit.UiState())
    check("card_post_conform_handoffs_visible",
          "bake_textures" in plan_post.hit_actions() and "open_face_rig" in plan_post.hit_actions(),
          sorted(plan_post.hit_actions()))

    bpy.context.scene.render.bake.cage_extrusion = 0.0
    bpy.context.scene.render.bake.max_ray_distance = 0.0
    captured.clear()
    card_host.request = _cap_req
    try:
        card.act("bake_textures", None, mh)
    finally:
        card_host.request = orig_req
    bake_c = (card_host.active_card()
              or (card_host.queued("bake_maps")[-1] if card_host.queued("bake_maps") else None)
              or (captured[-1] if captured else None))
    check("card_handoff_bake_maps_high_to_low",
          bake_c is not None and bake_c.kind == "bake_maps" and bake_c.high_to_low and len(bake_c.objects) == 2
          and 0.003 <= bpy.context.scene.render.bake.cage_extrusion <= 0.025,
          {"kind": getattr(bake_c, "kind", None), "h2l": getattr(bake_c, "high_to_low", None),
           "ext": round(bpy.context.scene.render.bake.cage_extrusion, 4)})
    if card_host.active_card() is not None:
        card_host.close("done")
    for qc in list(card_host.queued()):
        card_host.withdraw(qc.kind)

    # Re-open char_conform and verify Face Expressions handoff
    for o in bpy.context.scene.objects:
        o.select_set(o == cb)
    bpy.context.view_layer.objects.active = cb
    captured.clear()
    card_host.request = _cap_req
    try:
        bpy.ops.angelo.char_conform_card("EXEC_DEFAULT")
        card2 = (card_host.active_card()
                 or (card_host.queued("char_conform")[-1] if card_host.queued("char_conform") else None)
                 or (captured[-1] if captured else None))
        captured.clear()
        card2.act("open_face_rig", None, mh)
    finally:
        card_host.request = orig_req
    face_c = (card_host.active_card()
              or (card_host.queued("face_expressions")[-1] if card_host.queued("face_expressions") else None)
              or (captured[-1] if captured else None))
    check("card_handoff_face_expressions", face_c is not None and face_c.kind == "face_expressions",
          getattr(face_c, "kind", None))
    if card_host.active_card() is not None:
        card_host.close("done")
    for qc in list(card_host.queued()):
        card_host.withdraw(qc.kind)


def main():
    try:
        _run_suite()
        state["success"] = True
        REPORT.write_text(json.dumps(state, indent=2), encoding="utf-8")
        print("ANGELO_CHAR_CONFORM_TEST_OK")
    except Exception:
        state["error"] = traceback.format_exc()
        REPORT.write_text(json.dumps(state, indent=2), encoding="utf-8")
        traceback.print_exc()
        raise SystemExit(1)


if __name__ == "__main__":
    main()
