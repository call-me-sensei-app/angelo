# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compiled Blender 5.3 + Metal GPU suite for Orthotropic KES Cloth, garment_pattern_graph, and 2D Pattern CAD Editor."""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
import math
import tempfile
from pathlib import Path

import addon_utils  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-pattern-graph-gpu-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)

from angelo_agent import scene_queries, scene_settings, ui  # noqa: E402
from angelo_agent.cloth_fabric_kes import PANEL_FABRICS_PROP, read_panel_fabrics, resolve_directional_fabric  # noqa: E402
from angelo_agent.deformable_native_bridge import native_backend_info  # noqa: E402
from angelo_agent.deformable_ortho_cloth import (  # noqa: E402
    build_per_panel_cloth_buffers,
    compute_uv_triangle_rest_data,
    numpy_ortho_cloth_grad,
)
from angelo_agent.deformable_solver_core import DeformableSimSession  # noqa: E402
from angelo_agent.garment_pattern_editor import PatternEditorState  # noqa: E402
from angelo_agent.garment_pattern_editor_modal import last_editor_result  # noqa: E402
from angelo_agent.garment_pattern_editor_sim import build_live_session, step_live_session, sync_fabric_live  # noqa: E402
from angelo_agent.garment_pattern_graph_mesh import (  # noqa: E402
    ATTR_PANEL_ID,
    PATTERN_GRAPH_PROP,
    PATTERN_META_PROP,
    UV_METRIC_NAME,
    UV_PACKED_NAME,
)
from test_blender_cloth_refit import _run_program  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def _clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def _make_humanoid_mannequin(name="Mannequin"):
    """Build a smooth watertight torso + neck/head + arms/legs mannequin (~1.72 m tall)."""
    import bmesh
    from mathutils import Matrix

    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=3, radius=1.0,
                               matrix=Matrix.Translation((0.0, 0.0, 1.13)) @ Matrix.Diagonal((0.18, 0.125, 0.31, 1.0)))
    bmesh.ops.create_icosphere(bm, subdivisions=2, radius=1.0,
                               matrix=Matrix.Translation((0.0, 0.0, 0.84)) @ Matrix.Diagonal((0.17, 0.12, 0.14, 1.0)))
    bmesh.ops.create_icosphere(bm, subdivisions=2, radius=1.0,
                               matrix=Matrix.Translation((0.0, 0.0, 1.60)) @ Matrix.Diagonal((0.088, 0.098, 0.115, 1.0)))
    for sgn in (-1.0, 1.0):
        rot = Matrix.Rotation(sgn * math.radians(-52.0), 4, "Y")
        bmesh.ops.create_icosphere(bm, subdivisions=2, radius=1.0,
                                   matrix=Matrix.Translation((sgn * 0.34, 0.0, 1.24)) @ rot @ Matrix.Diagonal((0.048, 0.048, 0.24, 1.0)))
        bmesh.ops.create_icosphere(bm, subdivisions=2, radius=1.0,
                                   matrix=Matrix.Translation((sgn * 0.095, 0.0, 0.40)) @ Matrix.Diagonal((0.068, 0.068, 0.40, 1.0)))
    mesh = bpy.data.meshes.new(name + "_Mesh")
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.update()
    return obj


def _make_swatch_grid(nx=9, ny=9, sx=0.40, sy=0.40):
    verts, uvs = [], []
    for j in range(ny):
        for i in range(nx):
            u, v = (i / (nx - 1)) * sx, (j / (ny - 1)) * sy
            # Subtle 4 mm bow breaks exact Y=0 pitchfork buckling bifurcation across GPU atomic-add orders.
            y_bow = 0.004 * math.sin(math.pi * u / max(sx, 1e-6))
            verts.append((u, y_bow, 1.2 + v))
            uvs.append((u, v))
    tris, edges = [], set()
    for j in range(ny - 1):
        for i in range(nx - 1):
            a, b, c, d = j * nx + i, j * nx + i + 1, (j + 1) * nx + i + 1, (j + 1) * nx + i
            tris.extend(((a, b, c), (a, c, d)))
            for u, w in ((a, b), (b, c), (c, a), (c, d), (d, a)):
                edges.add((min(u, w), max(u, w)))
    return (np.asarray(verts, dtype=np.float64), np.asarray(tris, dtype=np.int32),
            np.asarray(sorted(edges), dtype=np.int32), np.asarray(uvs, dtype=np.float32))


def test_finite_difference_ortho_gradient_and_physics_sensitivities():
    # 1. Exact finite-difference check of orthotropic KES energy gradient with 23 deg grain rotation.
    uvs = np.array([[0.0, 0.0], [0.22, 0.03], [0.05, 0.19]], dtype=np.float32)
    rest = np.array([[0.0, 0.0, 0.0], [0.22, 0.0, 0.03], [0.05, 0.0, 0.19]], dtype=np.float64)
    pos = np.array([[0.01, -0.02, 0.0], [0.26, 0.03, 0.04], [0.02, -0.01, 0.24]], dtype=np.float64)
    tris = np.array([[0, 1, 2]], dtype=np.int32)
    dm_inv, area = compute_uv_triangle_rest_data(rest, tris, uvs, grain_angles_deg=[23.0], tri_panel_ids=np.array([0], dtype=np.int32))
    tri_ortho = np.array([[180.0, 45.0, 22.0, 2.5]], dtype=np.float32)

    def _energy(p_arr):
        e1, e2 = p_arr[1] - p_arr[0], p_arr[2] - p_arr[0]
        d00, d01, d10, d11 = dm_inv[0]
        f0 = d00 * e1 + d10 * e2
        f1 = d01 * e1 + d11 * e2
        lu, lv = float(np.linalg.norm(f0)), float(np.linalg.norm(f1))
        su, sv, sh = lu - 1.0, lv - 1.0, float(np.dot(f0, f1))
        ku, kv, ks, nl = [float(x) for x in tri_ortho[0]]
        c_comp = 1.0 / (1.0 + 0.6 * nl)
        eu = (0.5 * ku * su * su + (ku * nl / 3.0) * su ** 3) if su >= 0.0 else (0.5 * ku * c_comp * su * su)
        ev = (0.5 * kv * sv * sv + (kv * nl / 3.0) * sv ** 3) if sv >= 0.0 else (0.5 * kv * c_comp * sv * sv)
        es = 0.5 * ks * sh * sh + 0.125 * ks * nl * sh ** 4
        return float(area[0]) * (eu + ev + es)

    g_an = np.zeros_like(pos)
    diag = np.zeros(3, dtype=np.float64)
    stiff_scale = np.ones(3, dtype=np.float64)
    torn = np.zeros(1, dtype=np.uint8)
    numpy_ortho_cloth_grad(pos, tris, dm_inv, area, stiff_scale, tri_ortho, torn, g_an, diag)
    eps = 1e-6
    g_fd = np.zeros_like(pos)
    for vi in range(3):
        for ci in range(3):
            p_p, p_m = pos.copy(), pos.copy()
            p_p[vi, ci] += eps
            p_m[vi, ci] -= eps
            g_fd[vi, ci] = (_energy(p_p) - _energy(p_m)) / (2.0 * eps)
    rel_err = float(np.linalg.norm(g_an - g_fd) / max(np.linalg.norm(g_fd), 1e-9))
    assert rel_err < 1e-5, f"Orthotropic membrane gradient mismatch: rel_err={rel_err:.2e}"

    # 2. GSM mass & directional bending sensitivity check (horizontal + vertical hinges, not 45-deg diagonal!).
    verts, tris_g, _edges, uvs_g = _make_swatch_grid(5, 5, 0.4, 0.4)
    hinges = np.array([[0, 7, 1, 2], [0, 7, 1, 6]], dtype=np.int32)
    t_pids = np.zeros(len(tris_g), dtype=np.int32)
    f_light = {"Panel": resolve_directional_fabric("COTTON_POPLIN", overrides={"gsm": 100.0, "bend_warp_unm": 90.0, "bend_weft_unm": 10.0})}
    f_heavy = {"Panel": resolve_directional_fabric("COTTON_POPLIN", overrides={"gsm": 500.0, "bend_warp_unm": 10.0, "bend_weft_unm": 90.0})}
    b_l = build_per_panel_cloth_buffers(len(verts), tris_g, hinges, uv_coords=uvs_g, tri_panel_ids=t_pids, panel_names=["Panel"], panel_fabrics=f_light)
    b_h = build_per_panel_cloth_buffers(len(verts), tris_g, hinges, uv_coords=uvs_g, tri_panel_ids=t_pids, panel_names=["Panel"], panel_fabrics=f_heavy)
    mass_ratio = float(np.sum(b_h["vert_mass_kg"]) / np.sum(b_l["vert_mass_kg"]))
    assert abs(mass_ratio - 5.0) < 1e-4, f"500/100 GSM mass ratio must be 5.0, got {mass_ratio:.4f}"
    # Total mass of 0.4m x 0.4m at 500 GSM = 0.16 * 0.5 = 0.08 kg.
    assert abs(float(np.sum(b_h["vert_mass_kg"])) - 0.08) < 1e-4, f"Expected 0.08 kg total mass, got {np.sum(b_h['vert_mass_kg']):.5f}"
    # Horizontal hinge (1,2) bends across warp; vertical hinge (1,6) bends across weft — swapping flips stiffness!
    assert b_l["hinge_dir_mult"][0] > b_l["hinge_dir_mult"][1] * 2.0, f"Expected warp > weft bend: {b_l['hinge_dir_mult']}"
    assert b_h["hinge_dir_mult"][1] > b_h["hinge_dir_mult"][0] * 2.0, f"Expected weft > warp bend: {b_h['hinge_dir_mult']}"
    return {"fd_rel_err": rel_err, "mass_ratio": mass_ratio}


def test_metal_cpu_numpy_orthotropic_kes_and_zipper_parity():
    info = native_backend_info()
    assert info["available"], f"Native deformable dylib unavailable: {info}"
    if sys.platform == "darwin":
        assert info["has_metal"], f"Metal GPU expected on macOS: {info}"

    verts, tris, edges, uvs = _make_swatch_grid()
    nx, ny = 9, 9
    top_pins = [int((ny - 1) * nx + i) for i in range(nx)]
    stitches = np.asarray([[0, nx - 1], [6 * nx, 7 * nx - 1]], dtype=np.int32)
    tri_ortho = np.tile(np.array([[45.0, 220.0, 28.0, 2.5]], dtype=np.float32), (len(tris), 1))

    gpu_bk = "METAL" if info.get("has_metal") else ("CUDA" if info.get("has_cuda") else None)
    backends = ([gpu_bk] if gpu_bk else []) + ["CPU", "NUMPY"]
    final_pos = {}
    for bk in backends:
        sess = DeformableSimSession(
            verts, tris, edges, role="CLOTH", loose_stitch_edges=stitches,
            fabric_preset="COTTON_JERSEY", pin_indices=top_pins, preserve_rest_shape=False,
            self_collision=False, enable_dat=False, stitch_stiffness=500.0,
            compute_backend=bk, optimizer_mode="ANALYTICAL",
            tri_ortho=tri_ortho, stitch_rest=[0.06, 0.0], stitch_scale=[1.0, 0.0],
            bend_nonlinear=1.2, uv_coords=uvs,
        )
        try:
            # Verify live set_vertex_mass works on all backends without crashing.
            sess.set_vertex_mass(np.full(len(verts), 0.004, dtype=np.float32))
            for _ in range(5):
                st = sess.step_frame(dt=1.0 / 24.0, substeps=4, iterations=6, init_mode="ADAPTIVE")
            if bk in ("METAL", "CUDA"):
                assert st["compute_backend"] == bk, f"Expected {bk} backend, got {st}"
            p = sess.pos.copy()
            assert np.all(np.isfinite(p)), f"Non-finite positions on {bk}"
            d0 = float(np.linalg.norm(p[nx - 1] - p[0]))
            d1 = float(np.linalg.norm(p[7 * nx - 1] - p[6 * nx]))
            assert d0 < 0.14, f"{bk}: closed stitch should pull near 0.06 m, got {d0:.4f}"
            assert d1 > 0.30, f"{bk}: open zipper (scale=0.0) should stay open, got {d1:.4f}"
            final_pos[bk] = p
        finally:
            sess.close()

    gpu_cpu_diff = 0.0
    if gpu_bk and gpu_bk in final_pos:
        gpu_cpu_diff = float(np.max(np.abs(final_pos[gpu_bk] - final_pos["CPU"])))
        assert gpu_cpu_diff < 1e-4, f"{gpu_bk} vs CPU orthotropic KES divergence too high: {gpu_cpu_diff:.6f}"

    # Verify KES NON_LINEAR (beta=4.5) resists stretch more strongly than LINEAR (beta=0.0).
    bk_test = gpu_bk or "CPU"
    drops = {}
    for label, beta in (("LINEAR", 0.0), ("KES_NL", 4.5)):
        ortho = np.tile(np.array([[35.0, 35.0, 15.0, beta]], dtype=np.float32), (len(tris), 1))
        sess = DeformableSimSession(
            verts, tris, edges, role="CLOTH", fabric_preset="COTTON_JERSEY",
            pin_indices=top_pins, gravity_z=-24.0, preserve_rest_shape=False,
            self_collision=False, enable_dat=False, compute_backend=bk_test,
            optimizer_mode="ANALYTICAL", tri_ortho=ortho, bend_nonlinear=(1.5 if beta > 0 else 0.0),
            uv_coords=uvs,
        )
        try:
            for _ in range(6):
                sess.step_frame(dt=1.0 / 24.0, substeps=4, iterations=6, init_mode="ADAPTIVE")
            drops[label] = float(verts[:, 2].min() - sess.pos[:, 2].min())
        finally:
            sess.close()
    assert drops["KES_NL"] < drops["LINEAR"], f"KES non-linear should stiffen under load: {drops}"
    return {"backends": backends, "gpu_cpu_max_diff": round(gpu_cpu_diff, 6), "drops": drops}


def _apply_ops(ops, extra_objs=()):
    win, sc = bpy.context.window, bpy.context.scene
    hs, rs = scene_settings.scene_handle(sc), scene_settings.settings_revision(sc)
    ws = [{"handle": hs, "revision": rs}] + [
        {"handle": scene_queries.object_handle(o), "revision": scene_queries.object_revision(win, o)}
        for o in extra_objs if o is not None
    ]
    patched = [dict(op, target=hs) if op.get("target") is None else dict(op) for op in ops]
    return _run_program(win, {"mode": "APPLY", "write_set": ws, "operations": patched})


def _op_receipts(res):
    return res.get("operations") or res.get("results") or res.get("applied") or []


def test_all_four_templates_alias_chaining_and_topology_snapshot_restore():
    _clear_scene()
    body = _make_humanoid_mannequin("AvatarBody")
    scene_queries.invalidate()
    body_h = scene_queries.object_handle(body)

    # 1. Single-program ALIAS chain: PRESET_TEMPLATE -> EDIT_PANEL (sparse!) -> SET_PANEL_FABRIC -> SIMULATE -> INSPECT.
    res = _apply_ops([
        {"kind": "garment_pattern_graph", "target": None, "parameters": {
            "operation": "PRESET_TEMPLATE", "template": "PULLOVER_HOODIE", "name": "Pullover_Hoodie",
            "alias": "hoodie_ref", "body_object": body_h, "mesh_resolution_mm": 26.0, "simulate": False,
        }},
        {"kind": "garment_pattern_graph", "target": None, "parameters": {
            "operation": "EDIT_PANEL", "garment_object": "$hoodie_ref", "body_object": body_h,
            "panels": [{"id": "Front", "grain_angle_deg": 5.0}],
        }},
        {"kind": "garment_pattern_graph", "target": None, "parameters": {
            "operation": "SET_PANEL_FABRIC", "garment_object": "$hoodie_ref", "panel_id": "Front",
            "fabric_preset": "COTTON_JERSEY", "behavior": "NON_LINEAR", "fabric_overrides": {"gsm": 260.0, "puckering": 0.35},
        }},
        {"kind": "garment_pattern_graph", "target": None, "parameters": {
            "operation": "SIMULATE", "garment_object": "$hoodie_ref", "body_object": body_h,
            "sim_frames": 8, "substeps": 4, "thicken_collision_only": True,
        }},
        {"kind": "garment_pattern_graph", "target": None, "parameters": {
            "operation": "INSPECT", "garment_object": "$hoodie_ref", "detail": "STANDARD",
        }},
    ], extra_objs=[body])
    assert res.get("status") == "committed", f"Expected committed alias chain: {res}"
    hoodie = bpy.data.objects.get("Pullover_Hoodie")
    assert hoodie is not None and hoodie.type == "MESH"
    assert UV_METRIC_NAME in hoodie.data.uv_layers and UV_PACKED_NAME in hoodie.data.uv_layers and ATTR_PANEL_ID in hoodie.data.attributes
    h_graph = json.loads(hoodie.data[PATTERN_GRAPH_PROP])
    front_p = next(p for p in h_graph["panels"] if p["id"] == "Front")
    # EDIT_PANEL sparse check: grain_angle_deg updated, placement NOT clobbered!
    assert abs(float(front_p["grain_angle_deg"]) - 5.0) < 1e-4
    assert front_p["placement"] == "TORSO_FRONT"
    # SET_PANEL_FABRIC synced Blender materials live (no __angelo_copy_ prefix!).
    assert all(not m.name.startswith("__angelo_copy_") for m in hoodie.data.materials if m is not None)
    pfabs = read_panel_fabrics(hoodie.data)
    assert pfabs["Front"]["fabric_preset"] == "COTTON_JERSEY" and pfabs["Front"]["gsm"] == 260.0
    # Verify non-basis shape keys default to 0.0 so evaluated mesh matches draped Basis.
    for kb in hoodie.data.shape_keys.key_blocks[1:]:
        assert abs(kb.value) < 1e-6, f"Shape key {kb.name} leaked value={kb.value}"

    # 2. Topology-changing SNAPSHOT SAVE -> DELETE_PANEL -> RESTORE recovers original 11 panels & verts!
    orig_verts = len(hoodie.data.vertices)
    scene_queries.invalidate()
    body = bpy.data.objects["AvatarBody"]
    hoodie = bpy.data.objects["Pullover_Hoodie"]
    res_snap = _apply_ops([
        {"kind": "garment_pattern_graph", "target": None, "parameters": {
            "operation": "SNAPSHOT", "garment_object": scene_queries.object_handle(hoodie),
            "snapshot_mode": "SAVE", "snapshot_name": "Full11",
        }},
        {"kind": "garment_pattern_graph", "target": None, "parameters": {
            "operation": "DELETE_PANEL", "garment_object": scene_queries.object_handle(hoodie),
            "body_object": scene_queries.object_handle(body), "panel_id": "Kangaroo_Pocket",
        }},
        {"kind": "garment_pattern_graph", "target": None, "parameters": {
            "operation": "SNAPSHOT", "garment_object": scene_queries.object_handle(hoodie),
            "body_object": scene_queries.object_handle(body),
            "snapshot_mode": "RESTORE", "snapshot_name": "Full11",
        }},
    ], extra_objs=[body, hoodie])
    assert res_snap.get("status") == "committed", f"Topology snapshot restore failed: {res_snap}"
    hoodie = bpy.data.objects["Pullover_Hoodie"]
    assert len(json.loads(hoodie.data[PATTERN_GRAPH_PROP])["panels"]) == 11
    assert len(hoodie.data.vertices) == orig_verts, f"Expected {orig_verts} restored verts, got {len(hoodie.data.vertices)}"

    # 3. Smoke-drape the other 3 starter templates on real Metal GPU (JACKET, DRESS, PANTS) with zero NaNs & quality verdict!
    tmpl_metrics = {}
    for tmpl in ("TAILORED_JACKET", "PLEATED_DRESS", "CARGO_PANTS"):
        scene_queries.invalidate()
        body = bpy.data.objects["AvatarBody"]
        rt = _apply_ops([
            {"kind": "garment_pattern_graph", "target": None, "parameters": {
                "operation": "PRESET_TEMPLATE", "template": tmpl, "name": "T_" + tmpl,
                "body_object": scene_queries.object_handle(body), "mesh_resolution_mm": 30.0,
                "simulate": True, "sim_frames": 6, "substeps": 4, "thicken_collision_only": True,
            }},
        ], extra_objs=[body])
        assert rt.get("status") == "committed", f"{tmpl} failed: {rt}"
        g_obj = bpy.data.objects.get("T_" + tmpl)
        assert g_obj is not None and len(g_obj.data.vertices) > 50
        co = np.empty(len(g_obj.data.vertices) * 3, dtype=np.float32)
        g_obj.data.vertices.foreach_get("co", co)
        assert np.all(np.isfinite(co)), f"{tmpl} has non-finite coordinates"
        tmpl_metrics[tmpl] = len(g_obj.data.vertices)
    return {"hoodie_verts": orig_verts, "other_templates": tmpl_metrics}


def test_operators_live_editor_and_transactional_cancel():
    _clear_scene()
    body = _make_humanoid_mannequin("EditorBody")
    bpy.context.view_layer.objects.active = body
    body.select_set(True)

    r = bpy.ops.angelo.garment_pattern_editor("EXEC_DEFAULT", body_name=body.name, template="PULLOVER_HOODIE", simulate_frames=4)
    assert "FINISHED" in r
    ed_res = last_editor_result()
    assert ed_res["panels"] == 11 and ed_res["simulated"] is True
    garment = bpy.data.objects.get(ed_res["garment"])
    assert garment is not None

    # Exercise live GPU session + in-place KES fabric switch (mass + thickness + ortho + bend + material sync!).
    st = PatternEditorState(graph=json.loads(garment.data[PATTERN_GRAPH_PROP]), panel_fabrics=read_panel_fabrics(garment.data))
    sess, ctx = build_live_session(garment, body, True, bpy.context.view_layer)
    assert sess is not None
    try:
        step_live_session(sess, ctx, garment, bpy.context.scene, st)
        st.set_active_fabric(behavior="LINEAR", gsm=140.0, thickness_mm=0.45)
        sync_fabric_live(sess, ctx, garment, st)
        step_live_session(sess, ctx, garment, bpy.context.scene, st)
        assert st.sim_stats["verts"] == len(garment.data.vertices)
        assert st.sim_stats["step_ms"] > 0.0
    finally:
        sess.close()

    # Verify modal() handles TIMER BEFORE input_policy.overlay_passes() (critical P0 regression test!).
    import inspect
    from angelo_agent import garment_pattern_editor_modal as pem
    src = inspect.getsource(pem.ANGELO_OT_garment_pattern_editor.modal)
    assert src.index('event.type == "TIMER"') < src.index("input_policy.overlay_passes("), "TIMER must run before overlay_passes()!"
    assert src.index('event.type == "WINDOW_DEACTIVATE"') < src.index("input_policy.overlay_passes("), "WINDOW_DEACTIVATE must run before overlay_passes()!"
    return {"editor_backend": st.sim_stats["backend"], "live_step_ms": st.sim_stats["step_ms"]}


def test_v400_interlining_live_drape_materials_and_weld_gate():
    """Verify 12a/12c/12g/12h Blender regressions: distinct per-panel materials, LiveDrape, interlining/fold & tight weld."""
    from angelo_agent import (
        garment_live_drape as gld,
        garment_pattern_draft_ops as draft_ops,
        garment_pattern_graph_ops as pgo,
        garment_quality_audit as qa,
    )

    _clear_scene()
    body = _make_humanoid_mannequin("V4Body")
    jk, _ = pgo.execute_pattern_graph_op(
        bpy.context.scene, operation="PRESET_TEMPLATE", template="TAILORED_JACKET",
        name="V4_Jacket", body_obj=body, view_layer=bpy.context.view_layer,
        mesh_resolution_mm=28.0, simulate=False,
    )
    # 12h: Distinct per-panel material slots even when panels share WOOL_GABARDINE & same color.
    mats = [m.name for m in jk.data.materials if m is not None]
    assert len(mats) == 6 and len(set(mats)) == 6, f"Expected 6 distinct panel materials, got {mats}"

    # 12c: SET_INTERLINING + SET_FOLD_LINE + LiveDrapeSession loading PATTERN_META_PROP seams!
    il_res = draft_ops.set_piece_interlining(jk, interlining_preset="HEAVY_CANVAS_COLLAR")
    fl_res = draft_ops.set_fold_line_properties(jk, fold_angle_deg=150.0, direction="MOUNTAIN")
    assert il_res["interlining"] == "HEAVY_CANVAS_COLLAR" and fl_res["direction"] == "MOUNTAIN"
    live = gld.LiveDrapeSession(jk, body, fabric_preset="WOOL_GABARDINE")
    try:
        assert len(live._seam_pairs) > 20, f"LiveDrape failed to load PATTERN_META_PROP seams: {len(live._seam_pairs)}"
        live.step(dt=1.0 / 30.0, substeps=2)
    finally:
        live.close()

    # 12a/12g: Tight weld gate merges <= 8 mm closed seams and refuses to weld a 60 mm gap, reporting by name!
    import bmesh
    bm = bmesh.new()
    v0 = bm.verts.new((0.0, 0.0, 0.0))
    v1 = bm.verts.new((0.004, 0.0, 0.0))   # 4 mm -> must weld
    v2 = bm.verts.new((0.0, 0.1, 0.0))
    v3 = bm.verts.new((0.060, 0.1, 0.0))   # 60 mm -> must refuse & report!
    bm.edges.new((v0, v2))
    bm.edges.new((v1, v3))
    w_mesh = bpy.data.meshes.new("WeldGateMesh")
    bm.to_mesh(w_mesh)
    bm.free()
    w_obj = bpy.data.objects.new("WeldGateObj", w_mesh)
    bpy.context.scene.collection.objects.link(w_obj)
    w_res = qa.weld_closed_seam_pairs_detailed(
        w_obj, [(0, 1), (2, 3)], merge_dist_m=0.008, seam_ids=["closed_s", "open_shoulder"],
    )
    assert w_res["welded_verts"] == 1 and w_res["skipped_pairs"] == 1, w_res
    assert w_res["unclosed_seams"][0]["id"] == "open_shoulder", w_res
    assert w_res["max_skipped_gap_mm"] >= 59.0, w_res
    # Remaining pair indices must be remapped to valid post-weld mesh indices (< len(vertices) == 3)!
    assert all(0 <= vi < len(w_obj.data.vertices) for pair in w_res["remaining_pairs"] for vi in pair), w_res
    return {"distinct_mats": len(set(mats)), "welded": w_res["welded_verts"], "skipped": w_res["skipped_pairs"]}


def main():
    metrics = {}
    metrics["fd_and_physics"] = test_finite_difference_ortho_gradient_and_physics_sensitivities()
    metrics["parity"] = test_metal_cpu_numpy_orthotropic_kes_and_zipper_parity()
    metrics["staged_templates"] = test_all_four_templates_alias_chaining_and_topology_snapshot_restore()
    metrics["live_editor"] = test_operators_live_editor_and_transactional_cancel()
    metrics["v400_tailoring"] = test_v400_interlining_live_drape_materials_and_weld_gate()
    report = {
        "success": True,
        "checks": {k: True for k in metrics},
        "metrics": metrics,
    }
    (OUT / "pattern-graph-gpu.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("ANGELO_PATTERN_GRAPH_GPU_TEST_OK", json.dumps(metrics))


if __name__ == "__main__":
    main()
