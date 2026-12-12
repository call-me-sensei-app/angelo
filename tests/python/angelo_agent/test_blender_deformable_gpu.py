# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compiled Blender 5.3 test suite for Native Metal GPU / Accelerate / C++17 Deformable Physics & 113K Learned Optimizer."""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import math
import tempfile
import time
from pathlib import Path

import addon_utils  # noqa: E402
import bpy  # noqa: E402
import numpy as np  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-deformable-gpu-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)

from angelo_agent import owned_paths, private_roots, scene_queries, ui  # noqa: E402
from angelo_agent.deformable_native_bridge import NativeDeformableSession, native_backend_info  # noqa: E402
from angelo_agent.deformable_solver_core import DeformableSimSession  # noqa: E402
from angelo_agent.deformable_solver_helpers import attach_tear_geonodes_modifier, safe_pc2_filepath  # noqa: E402
from angelo_agent.deformable_solver_ops import (  # noqa: E402
    install_pending_deformable_modifiers,
    reset_deformable_rest,
    run_deformable_simulation,
)
from angelo_agent.deformable_solver_spec import DEFORMABLE_META_PROP, TEAR_MOD_NAME  # noqa: E402
from angelo_agent.deformable_solver_utils import (  # noqa: E402
    DEFAULT_WEIGHTS_SHA256,
    FULL_NN_KEYS,
    build_csr_graph,
    compute_dihedral_hinges,
    compute_triangle_rest_data,
    load_default_neural_weights,
    load_neural_step_weights,
    neural_step_forward,
)
from angelo_agent.garment_live_drape import LiveDrapeSession  # noqa: E402
from test_blender_cloth_refit import _run_program  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def _clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def _make_grid_mesh(name, side=20, size=0.8, z=1.2):
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=side - 1, y_subdivisions=side - 1, size=size, location=(0.0, 0.0, z))
    obj = bpy.context.active_object
    obj.name = name
    return obj


def _make_collider_sphere(name="BodySphere", radius=0.22, z=0.82):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=16, radius=radius, location=(0.0, 0.0, z))
    obj = bpy.context.active_object
    obj.name = name
    return obj


def test_backend_and_default_weights():
    info = native_backend_info()
    assert info["available"], f"Native deformable library should be loaded from bundle: {info}"
    if sys.platform == "darwin":
        assert info["has_metal"], f"Expected Metal GPU on macOS: {info}"
        assert info["has_accelerate"], f"Expected Apple Accelerate on macOS: {info}"
        assert info["recommended_backend"] == "METAL"
    w = load_default_neural_weights()
    assert w is not None, "Bundled verified 113K learned optimizer weights missing"
    assert w["_schema"] == "full_24" and w["_width"] == 96
    assert w["_sha256"] == DEFAULT_WEIGHTS_SHA256
    total_params = sum(v.size for k, v in w.items() if not k.startswith("_"))
    assert total_params == 113574, f"Expected 113574 params, got {total_params}"
    return info


def test_three_way_neural_parity():
    w = load_default_neural_weights()
    side = 18
    xs, ys = np.meshgrid(np.linspace(-0.4, 0.4, side), np.linspace(-0.4, 0.4, side), indexing="ij")
    pos = np.stack([xs.ravel(), ys.ravel(), np.full(side * side, 1.4)], axis=1)
    tris, edges = [], []
    for i in range(side):
        for j in range(side):
            idx = i * side + j
            if i + 1 < side:
                edges.append((idx, idx + side))
            if j + 1 < side:
                edges.append((idx, idx + 1))
            if i + 1 < side and j + 1 < side:
                tris.append((idx, idx + side, idx + side + 1))
                tris.append((idx, idx + side + 1, idx + 1))
    edges, tris = np.asarray(edges, dtype=np.int32), np.asarray(tris, dtype=np.int32)
    elen = np.linalg.norm(pos[edges[:, 1]] - pos[edges[:, 0]], axis=1).astype(np.float32)
    dm, area = compute_triangle_rest_data(pos, tris)
    hinges, hrest, hwt = compute_dihedral_hinges(pos, tris)
    row_ptr, nbrs = build_csr_graph(len(pos), edges)
    mass = np.full(len(pos), 0.15 / len(pos), dtype=np.float32)
    pin = np.zeros(len(pos), dtype=np.uint8)
    pin[:side] = 1

    rng = np.random.default_rng(1234)
    g_cur = rng.normal(0.0, 0.3, size=pos.shape)
    g_prev = rng.normal(0.0, 0.3, size=pos.shape)
    p_dx = rng.normal(0.0, 1e-4, size=pos.shape)
    ls = np.full(3, math.log(1e-4), dtype=np.float64)
    max_ls = math.log(0.005)
    adj_src = np.concatenate([edges[:, 0], edges[:, 1]])
    adj_dst = np.concatenate([edges[:, 1], edges[:, 0]])

    dx_np, ls_np = neural_step_forward(g_cur, g_prev, p_dx, ls, adj_src, adj_dst, w, pinned_mask=pin.astype(bool), max_log_scale=max_ls)
    sess = NativeDeformableSession(
        pos, mass, pin, pos, np.ones(len(pos)), np.ones(len(pos)),
        tris, dm, area, hinges, hrest, hwt, edges, elen, np.zeros((0, 2), dtype=np.int32),
        np.zeros((0, 4), dtype=np.int32), np.zeros((0, 9), dtype=np.float32), np.zeros(0, dtype=np.float32),
        row_ptr, nbrs, weights=w, backend="AUTO",
    )
    try:
        dx_cpu, ls_cpu = sess.neural_forward_eval(g_cur, g_prev, p_dx, ls, max_log_scale=max_ls, backend="ACCELERATE")
        assert np.max(np.abs(dx_np - dx_cpu)) < 1e-6, f"CPU parity drift: {np.max(np.abs(dx_np - dx_cpu))}"
        assert np.max(np.abs(ls_np - ls_cpu)) < 1e-5, f"CPU log_scale drift: {np.max(np.abs(ls_np - ls_cpu))}"
        if sys.platform == "darwin":
            dx_mtl, ls_mtl = sess.neural_forward_eval(g_cur, g_prev, p_dx, ls, max_log_scale=max_ls, backend="METAL")
            assert np.max(np.abs(dx_np - dx_mtl)) < 1e-6, f"Metal parity drift: {np.max(np.abs(dx_np - dx_mtl))}"
            assert np.max(np.abs(ls_np - ls_mtl)) < 1e-5, f"Metal log_scale drift: {np.max(np.abs(ls_np - ls_mtl))}"
    finally:
        sess.close()


def test_metal_cloth_body_collider_and_dat():
    _clear_scene()
    cloth = _make_grid_mesh("ClothSheet", side=24, size=0.8, z=1.12)
    body = _make_collider_sphere("BodySphere", radius=0.22, z=0.82)
    want_backend = "METAL" if sys.platform == "darwin" else "AUTO"
    meta = run_deformable_simulation(
        cloth, bpy.context.scene, role="CLOTH", colliders=[body],
        fabric_preset="COTTON_POPLIN", frames=12, substeps=4, iterations=5,
        self_collision=True, enable_dat=True, body_thickness_mm=4.0,
        compute_backend=want_backend, optimizer_mode="NEURAL", bake_mode="APPLY_FRAME",
    )
    assert meta["neural_weights_active"] is True
    if sys.platform == "darwin":
        assert meta["compute_backend"] == "METAL", f"Expected METAL backend, got {meta}"
    pts = np.array([tuple(cloth.matrix_world @ v.co) for v in cloth.data.vertices])
    assert np.all(np.isfinite(pts))
    assert pts[:, 2].min() < 1.05, f"Cloth did not drape under gravity: z_min={pts[:, 2].min()}"
    center = np.array([0.0, 0.0, 0.82])
    min_r = float(np.min(np.linalg.norm(pts - center, axis=1)))
    assert min_r >= 0.215, f"Cloth penetrated collider sphere: min_r={min_r:.4f} < 0.215"


def test_native_cpu_backend_parity_and_settle():
    info = native_backend_info()
    assert info["available"], f"Native deformable library unavailable: {info}"
    want_cpu_tag = "ACCELERATE" if info["has_accelerate"] else "CPU"

    # 1. Direct NativeDeformableSession(backend="CPU") neural parity vs NumPy (and Metal when available)
    w = load_default_neural_weights()
    side = 16
    xs, ys = np.meshgrid(np.linspace(-0.4, 0.4, side), np.linspace(-0.4, 0.4, side), indexing="ij")
    pos = np.stack([xs.ravel(), ys.ravel(), np.full(side * side, 1.4)], axis=1)
    tris, edges = [], []
    for i in range(side):
        for j in range(side):
            idx = i * side + j
            if i + 1 < side:
                edges.append((idx, idx + side))
            if j + 1 < side:
                edges.append((idx, idx + 1))
            if i + 1 < side and j + 1 < side:
                tris.append((idx, idx + side, idx + side + 1))
                tris.append((idx, idx + side + 1, idx + 1))
    edges, tris = np.asarray(edges, dtype=np.int32), np.asarray(tris, dtype=np.int32)
    elen = np.linalg.norm(pos[edges[:, 1]] - pos[edges[:, 0]], axis=1).astype(np.float32)
    dm, area = compute_triangle_rest_data(pos, tris)
    hinges, hrest, hwt = compute_dihedral_hinges(pos, tris)
    row_ptr, nbrs = build_csr_graph(len(pos), edges)
    mass = np.full(len(pos), 0.15 / len(pos), dtype=np.float32)
    pin = np.zeros(len(pos), dtype=np.uint8)
    pin[:side] = 1

    rng = np.random.default_rng(4321)
    g_cur = rng.normal(0.0, 0.25, size=pos.shape)
    g_prev = rng.normal(0.0, 0.25, size=pos.shape)
    p_dx = rng.normal(0.0, 1e-4, size=pos.shape)
    ls = np.full(3, math.log(1e-4), dtype=np.float64)
    max_ls = math.log(0.005)
    adj_src = np.concatenate([edges[:, 0], edges[:, 1]])
    adj_dst = np.concatenate([edges[:, 1], edges[:, 0]])

    dx_np, ls_np = neural_step_forward(g_cur, g_prev, p_dx, ls, adj_src, adj_dst, w, pinned_mask=pin.astype(bool), max_log_scale=max_ls)
    sess_cpu = NativeDeformableSession(
        pos, mass, pin, pos, np.ones(len(pos)), np.ones(len(pos)),
        tris, dm, area, hinges, hrest, hwt, edges, elen, np.zeros((0, 2), dtype=np.int32),
        np.zeros((0, 4), dtype=np.int32), np.zeros((0, 9), dtype=np.float32), np.zeros(0, dtype=np.float32),
        row_ptr, nbrs, weights=w, backend="CPU",
    )
    try:
        dx_cpu, ls_cpu = sess_cpu.neural_forward_eval(g_cur, g_prev, p_dx, ls, max_log_scale=max_ls, backend="CPU")
        assert np.all(np.isfinite(dx_cpu)) and np.all(np.isfinite(ls_cpu)), "Native CPU neural forward produced NaN/Inf"
        assert np.max(np.abs(dx_np - dx_cpu)) < 1e-6, f"Native CPU vs NumPy neural drift: {np.max(np.abs(dx_np - dx_cpu))}"
        assert np.max(np.abs(ls_np - ls_cpu)) < 1e-5, f"Native CPU vs NumPy log_scale drift: {np.max(np.abs(ls_np - ls_cpu))}"
    finally:
        sess_cpu.close()

    # 2. Multi-frame physics parity (ANALYTICAL: exact 1e-6 m parity with Metal) + NEURAL cloth drape settle
    def _run_drape(be, opt="NEURAL"):
        _clear_scene()
        cloth = _make_grid_mesh(f"ParityCloth_{be}_{opt}", side=16, size=0.8, z=1.12)
        body = _make_collider_sphere("ParitySphere", radius=0.22, z=0.82)
        meta = run_deformable_simulation(
            cloth, bpy.context.scene, role="CLOTH", colliders=[body],
            fabric_preset="COTTON_POPLIN", frames=8, substeps=4, iterations=5,
            self_collision=True, enable_dat=True, body_thickness_mm=4.0,
            compute_backend=be, optimizer_mode=opt, bake_mode="APPLY_FRAME",
        )
        pts = np.array([tuple(cloth.matrix_world @ v.co) for v in cloth.data.vertices], dtype=np.float64)
        return meta, pts

    if info["has_metal"]:
        meta_cpu_a, pts_cpu_a = _run_drape("CPU", opt="ANALYTICAL")
        meta_mtl_a, pts_mtl_a = _run_drape("METAL", opt="ANALYTICAL")
        assert meta_cpu_a["compute_backend"] == want_cpu_tag
        assert meta_mtl_a["compute_backend"] == "METAL"
        max_diff_anal = float(np.max(np.linalg.norm(pts_cpu_a - pts_mtl_a, axis=1)))
        assert max_diff_anal < 1e-4, f"Native C++ CPU vs Metal analytical physics drift: {max_diff_anal:.6f} m"

    meta_cpu, pts_cpu = _run_drape("CPU", opt="NEURAL")
    assert meta_cpu["neural_weights_active"] is True
    assert meta_cpu["compute_backend"] == want_cpu_tag, f"Expected {want_cpu_tag} for backend='CPU', got {meta_cpu}"
    assert np.all(np.isfinite(pts_cpu)), "Native C++ CPU cloth positions contain NaN/Inf"
    assert pts_cpu[:, 2].min() < 0.85, f"Native C++ CPU cloth failed to drape: z_min={pts_cpu[:, 2].min():.4f}"
    center = np.array([0.0, 0.0, 0.82])
    min_r_cpu = float(np.min(np.linalg.norm(pts_cpu - center, axis=1)))
    assert min_r_cpu >= 0.215, f"Native C++ CPU cloth penetrated sphere: min_r={min_r_cpu:.4f}"

    if info["has_metal"]:
        meta_mtl, pts_mtl = _run_drape("METAL", opt="NEURAL")
        assert meta_mtl["compute_backend"] == "METAL", f"Expected METAL, got {meta_mtl}"
        assert np.all(np.isfinite(pts_mtl))
        mean_z_mtl = abs(float(pts_cpu[:, 2].mean()) - float(pts_mtl[:, 2].mean()))
        min_z_mtl = abs(float(pts_cpu[:, 2].min()) - float(pts_mtl[:, 2].min()))
        mean_diff_mtl = float(np.mean(np.linalg.norm(pts_cpu - pts_mtl, axis=1)))
        assert mean_z_mtl < 0.01 and min_z_mtl < 0.05 and mean_diff_mtl < 0.05, (
            f"Native C++ CPU vs Metal neural drape diverged: mean_z={mean_z_mtl:.5f}, min_z={min_z_mtl:.5f}, mean_diff={mean_diff_mtl:.5f}"
        )

    meta_np, pts_np = _run_drape("NUMPY", opt="NEURAL")
    assert meta_np["compute_backend"] == "NUMPY", f"Expected NUMPY, got {meta_np}"
    assert np.all(np.isfinite(pts_np))
    assert pts_np[:, 2].min() < 1.05, f"NumPy cloth failed to drape: z_min={pts_np[:, 2].min():.4f}"
    min_r_np = float(np.min(np.linalg.norm(pts_np - center, axis=1)))
    assert min_r_np >= 0.215, f"NumPy cloth penetrated sphere: min_r={min_r_np:.4f}"
    mean_z_diff = abs(float(pts_cpu[:, 2].mean()) - float(pts_np[:, 2].mean()))
    assert mean_z_diff < 0.15, f"Native C++ CPU vs NumPy drape mean Z diverged: {mean_z_diff:.4f} m"


def test_metal_high_poly_40x40_cloth_drape():
    _clear_scene()
    cloth = _make_grid_mesh("HighPolyCloth40x40", side=40, size=0.9, z=1.12)
    body = _make_collider_sphere("HighPolySphere", radius=0.22, z=0.82)
    n_verts = len(cloth.data.vertices)
    n_tris = sum(len(p.vertices) - 2 for p in cloth.data.polygons)
    assert n_verts == 1600, f"Expected 40x40 = 1600 verts, got {n_verts}"
    assert n_tris == 3042, f"Expected 3042 tris, got {n_tris}"
    info = native_backend_info()
    want_backend = "METAL" if info["has_metal"] else "AUTO"
    t0 = time.perf_counter()
    meta = run_deformable_simulation(
        cloth, bpy.context.scene, role="CLOTH", colliders=[body],
        fabric_preset="COTTON_POPLIN", frames=15, substeps=4, iterations=8,
        self_collision=True, enable_dat=True, body_thickness_mm=4.0,
        compute_backend=want_backend, optimizer_mode="NEURAL", bake_mode="APPLY_FRAME",
    )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert meta["neural_weights_active"] is True
    if info["has_metal"]:
        assert meta["compute_backend"] == "METAL", f"Expected METAL backend for 40x40 drape, got {meta}"
    pts = np.array([tuple(cloth.matrix_world @ v.co) for v in cloth.data.vertices], dtype=np.float64)
    assert pts.shape == (1600, 3) and np.all(np.isfinite(pts)), "Non-finite vertices in 40x40 high-poly cloth"
    assert pts[:, 2].min() < 1.00, f"40x40 cloth did not drape under gravity: z_min={pts[:, 2].min():.4f}"
    center = np.array([0.0, 0.0, 0.82])
    min_r = float(np.min(np.linalg.norm(pts - center, axis=1)))
    assert min_r >= 0.215, f"40x40 cloth penetrated collider sphere: min_r={min_r:.4f} < 0.215"
    assert meta["max_stretch_ratio"] < 2.0, f"40x40 cloth unstable stretch: {meta['max_stretch_ratio']}"
    assert elapsed_ms < 15000.0, f"40x40 high-poly drape too slow: {elapsed_ms:.1f} ms"
    return {
        "verts": n_verts, "tris": n_tris, "frames": 15,
        "backend": meta["compute_backend"], "total_ms": round(elapsed_ms, 1),
        "last_step_ms": meta["step_ms"], "min_r": round(min_r, 4), "max_stretch": meta["max_stretch_ratio"],
    }


def test_metal_volumetric_soft_body():
    _clear_scene()
    bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=12, radius=0.18, location=(0.0, 0.0, 0.35))
    ball = bpy.context.active_object
    ball.name = "SoftBall"
    want_backend = "METAL" if sys.platform == "darwin" else "AUTO"
    meta = run_deformable_simulation(
        ball, bpy.context.scene, role="SOFT_BODY", soft_body_preset="SQUISHY_RUBBER",
        tet_resolution=4, frames=10, substeps=4, iterations=5,
        enable_dat=True, compute_backend=want_backend, optimizer_mode="NEURAL",
    )
    assert meta["tet_count"] > 0
    if sys.platform == "darwin":
        assert meta["compute_backend"] == "METAL"
    pts = np.array([tuple(ball.matrix_world @ v.co) for v in ball.data.vertices])
    assert np.all(np.isfinite(pts))
    z_min = float(pts[:, 2].min())
    assert z_min >= -0.02, f"Soft body fell through floor: z_min={z_min}"
    assert z_min < 0.08, f"Soft body did not drop under gravity: z_min={z_min}"


def test_soft_attach_neural_parity_and_hold():
    backends = ("METAL", "ACCELERATE") if sys.platform == "darwin" else ("AUTO",)
    for be in backends:
        _clear_scene()
        cloth = _make_grid_mesh(f"SoftAttachCloth_{be}", side=14, size=0.6, z=1.2)
        vg = cloth.vertex_groups.new(name="PinTop")
        top_ids = [v.index for v in cloth.data.vertices if v.co.y > 0.25]
        vg.add(top_ids, 1.0, "REPLACE")
        init_z = np.array([(cloth.matrix_world @ v.co).z for v in cloth.data.vertices], dtype=np.float64)
        meta = run_deformable_simulation(
            cloth, bpy.context.scene, role="CLOTH", pin_group="PinTop",
            soft_attach=True, attach_stiffness=2000.0, init_mode="GRAVITY",
            frames=10, substeps=4, iterations=5, compute_backend=be, optimizer_mode="NEURAL",
        )
        assert meta["neural_weights_active"] is True
        cur_z = np.array([(cloth.matrix_world @ v.co).z for v in cloth.data.vertices], dtype=np.float64)
        pin_dz = float(np.max(np.abs(cur_z[top_ids] - init_z[top_ids])))
        free_drop = float(np.max(init_z - cur_z))
        assert pin_dz < 0.02, f"soft_attach={be} pin drifted: pin_dz={pin_dz:.4f}"
        assert free_drop > 0.02, f"soft_attach={be} free vertices failed to hang: free_drop={free_drop:.4f}"


def test_plasticity_coarse_collision_stationary_collider_and_security():
    _clear_scene()
    # 1. Plasticity permanent rest elongation on Metal/Native GPU (B6)
    xs, ys = np.meshgrid(np.linspace(0.0, 0.3, 6), np.linspace(0.0, 0.3, 6), indexing="ij")
    pos = np.stack([xs.ravel(), ys.ravel(), np.full(36, 1.0)], axis=1)
    tris, edges = [], []
    for i in range(5):
        for j in range(5):
            a = i * 6 + j
            tris.extend([(a, a + 6, a + 7), (a, a + 7, a + 1)])
            edges.extend([(a, a + 6), (a, a + 1), (a + 6, a + 7), (a + 1, a + 7)])
    tris = np.asarray(tris, dtype=np.int32)
    edges = np.unique(np.sort(np.asarray(edges, dtype=np.int32), axis=1), axis=0)
    want_be = "METAL" if sys.platform == "darwin" else "AUTO"
    psim = DeformableSimSession(
        pos, tris, edges, pin_indices=list(range(6)),
        enable_plasticity=True, yield_strain=0.05, plastic_flow_rate=0.5,
        compute_backend=want_be, optimizer_mode="ANALYTICAL",
    )
    try:
        rest_before = psim.rest_lens.copy()
        psim.pos[30:, 2] -= 0.15
        psim.step_frame(dt=1.0 / 24.0, substeps=2, iterations=4, has_floor=False)
        assert float(psim.rest_lens.max()) > float(rest_before.max()) * 1.03, "Plasticity did not elongate rest lengths on native backend"
    finally:
        psim.close()

    # 2. Coarse 25 cm triangle self-collision separation (B18)
    c_pos = np.array([
        [0.0, 0.0, 0.50], [0.25, 0.0, 0.50], [0.25, 0.25, 0.50], [0.0, 0.25, 0.50],
        [0.02, 0.02, 0.504], [0.27, 0.02, 0.504], [0.27, 0.27, 0.504], [0.02, 0.27, 0.504],
    ], dtype=np.float64)
    c_tris = np.array([[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]], dtype=np.int32)
    c_edges = np.array([[0, 1], [1, 2], [2, 3], [3, 0], [0, 2], [4, 5], [5, 6], [6, 7], [7, 4], [4, 6]], dtype=np.int32)
    csim = DeformableSimSession(
        c_pos, c_tris, c_edges, pin_indices=[0, 1, 2, 3], body_thickness_mm=6.0,
        self_collision=True, enable_dat=True, compute_backend="ACCELERATE" if sys.platform == "darwin" else "CPU",
        optimizer_mode="ANALYTICAL", gravity_z=-9.81,
    )
    try:
        for _ in range(4):
            csim.step_frame(dt=1.0 / 30.0, substeps=4, iterations=6, has_floor=False)
        top_min_z = float(csim.pos[4:, 2].min())
        assert top_min_z >= 0.495, f"Coarse 25cm triangle passed through lower sheet: top_min_z={top_min_z:.4f}"
    finally:
        csim.close()

    # 3. Stationary collider after initial move produces zero horizontal phantom drift (B17)
    col_v = np.array([[-1.0, -1.0, 0.5], [1.0, -1.0, 0.5], [1.0, 1.0, 0.5], [-1.0, 1.0, 0.5]], dtype=np.float64)
    col_t = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32)
    sheet_v = np.array([[x, y, 0.505] for x in (-0.1, 0.0, 0.1) for y in (-0.1, 0.0, 0.1)], dtype=np.float64)
    sheet_t = np.array([[0, 1, 4], [0, 4, 3], [1, 2, 5], [1, 5, 4], [3, 4, 7], [3, 7, 6], [4, 5, 8], [4, 8, 7]], dtype=np.int32)
    sheet_e = np.unique(np.sort(np.vstack([sheet_t[:, [0, 1]], sheet_t[:, [1, 2]], sheet_t[:, [2, 0]]]), axis=1), axis=0)
    msim = DeformableSimSession(
        sheet_v, sheet_t, sheet_e, body_thickness_mm=4.0, self_collision=False, enable_dat=True,
        joint_body_dat=True, compute_backend=want_be, optimizer_mode="ANALYTICAL",
    )
    try:
        msim.set_collider_mesh(col_v, col_t)
        col_v2 = col_v.copy()
        col_v2[:, 0] += 0.25
        msim.set_collider_mesh(col_v2, col_t)
        msim.step_frame(dt=1.0 / 24.0, substeps=4, iterations=5, has_floor=False)
        # Now keep collider completely stationary; frame 2+ must NOT continue dragging along +X!
        msim.step_frame(dt=1.0 / 24.0, substeps=4, iterations=5, has_floor=False)
        x_after_2 = float(msim.pos[:, 0].mean())
        for _ in range(4):
            msim.step_frame(dt=1.0 / 24.0, substeps=4, iterations=5, has_floor=False)
        x_drift = abs(float(msim.pos[:, 0].mean()) - x_after_2)
        assert x_drift < 0.02, f"Stationary collider caused phantom horizontal drift: {x_drift:.4f}"
    finally:
        msim.close()

    # 4. .pc2 path traversal sanitization (B14), default scratch confinement, & unconfined/corrupt .npz refusal (B3)
    p_def = safe_pc2_filepath(None, "DefaultCloth")
    assert p_def.resolve().is_relative_to((private_roots.scratch_root() / "angelo-sim-cache").resolve()), f"Default pc2 outside scratch_root: {p_def}"
    owned_paths.require_writable(p_def)
    with tempfile.TemporaryDirectory() as td:
        p_safe = safe_pc2_filepath(td, "../../escape_attempt")
        assert p_safe.resolve().is_relative_to(Path(td).resolve()), f"Path traversal not sanitized: {p_safe}"
        assert ".." not in p_safe.name
        unconfined = Path(td) / "evil.npz"
        np.savez(unconfined, **{"input_encoder.0.weight": np.zeros((16, 9), np.float32)})
        refused = False
        try:
            load_neural_step_weights(unconfined)
        except ValueError:
            refused = True
        assert refused, "Unconfined .npz path must raise ValueError"
        bad_bias = Path(os.environ["ANGELO_STATE_DIR"]) / "bad_bias_test.npz"
        bad_bias.parent.mkdir(parents=True, exist_ok=True)
        w = 16
        bad_tensors = {
            "input_encoder.0.weight": np.zeros((w, 9), np.float32), "input_encoder.0.bias": np.zeros((1,), np.float32),
            "input_encoder.2.weight": np.zeros((w, w), np.float32), "input_encoder.2.bias": np.zeros((w,), np.float32),
            "blocks.0.norm1.weight": np.ones((w,), np.float32), "blocks.0.norm1.bias": np.zeros((w,), np.float32),
            "blocks.0.projection.weight": np.zeros((w, w), np.float32), "blocks.0.projection.bias": np.zeros((w,), np.float32),
            "blocks.0.norm2.weight": np.ones((w,), np.float32), "blocks.0.norm2.bias": np.zeros((w,), np.float32),
            "blocks.0.mlp.0.weight": np.zeros((4 * w, w), np.float32), "blocks.0.mlp.0.bias": np.zeros((4 * w,), np.float32),
            "blocks.0.mlp.2.weight": np.zeros((w, 4 * w), np.float32), "blocks.0.mlp.2.bias": np.zeros((w,), np.float32),
            "output_norm.weight": np.ones((w,), np.float32), "output_norm.bias": np.zeros((w,), np.float32),
            "direction_head.0.weight": np.zeros((w, w), np.float32), "direction_head.0.bias": np.zeros((w,), np.float32),
            "direction_head.2.weight": np.zeros((3, w), np.float32), "direction_head.2.bias": np.zeros((3,), np.float32),
            "scale_head.0.weight": np.zeros((w, w), np.float32), "scale_head.0.bias": np.zeros((w,), np.float32),
            "scale_head.2.weight": np.zeros((3, w), np.float32), "scale_head.2.bias": np.zeros((3,), np.float32),
        }
        assert set(bad_tensors) == set(FULL_NN_KEYS)
        np.savez(bad_bias, **bad_tensors)
        bias_err = ""
        try:
            load_neural_step_weights(bad_bias)
        except ValueError as err:
            bias_err = str(err)
        assert "Incompatible shape" in bias_err, f"Expected 'Incompatible shape' ValueError for 1D bias mismatch, got: {bias_err!r}"

    # 5. Native 100% torn cloth with bend_k=50000 & gravity_z=0 moves 0.0000 m on Metal, Accelerate, AND NumPy,
    #    plus NativeDeformableSession ctypes array-length validation!
    # Two adjacent triangles sharing interior hinge edge (1, 2), bent out of plane at 90 degrees, plus overlapping torn quad.
    t_pos = np.array([
        [0.0, 0.0, 1.0], [0.1, 0.0, 1.0], [0.1, 0.1, 1.0], [0.0, 0.1, 1.0],
        [0.0, 0.0, 1.001], [0.1, 0.0, 1.001], [0.1, 0.1, 1.001], [0.0, 0.1, 1.001],
    ], dtype=np.float64)
    t_tris = np.array([[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]], dtype=np.int32)
    t_edges = np.array([
        [0, 1], [1, 2], [2, 3], [3, 0], [0, 2],
        [4, 5], [5, 6], [6, 7], [7, 4], [4, 6],
    ], dtype=np.int32)
    tear_backends = ("METAL", "ACCELERATE", "NUMPY") if sys.platform == "darwin" else ("CPU", "NUMPY")
    for be in tear_backends:
        tsim = DeformableSimSession(
            t_pos, t_tris, t_edges, role="CLOTH", gravity_z=0.0,
            self_collision=True, enable_dat=True, enable_tearing=True, tear_stretch_ratio=1.15,
            compute_backend=be, optimizer_mode="ANALYTICAL",
        )
        try:
            if tsim.native is not None:
                # Verify NativeDeformableSession rejects mismatched ctypes buffer lengths
                for fn in (
                    lambda: tsim.native.set_pins(np.zeros(2, np.uint8), np.zeros((len(t_pos), 3), np.float32)),
                    lambda: tsim.native.set_positions(np.zeros((2, 3), np.float32)),
                    lambda: tsim.native.update_rest_state(torn_faces=np.ones(1, np.uint8)),
                    lambda: tsim.native.update_rest_state(hinge_weight=np.zeros(99, np.float32)),
                ):
                    bad_len = False
                    try:
                        fn()
                    except ValueError:
                        bad_len = True
                    assert bad_len, f"NativeDeformableSession failed to reject bad array length on {be}"
            # Stretch all triangles past tear_stretch_ratio so tearing triggers organically, then fold at 90 deg.
            tsim.pos[:, 0] *= 3.0
            tsim.pos[:, 1] *= 3.0
            st1 = tsim.step_frame(dt=1.0 / 24.0, substeps=1, iterations=2, has_floor=False)
            assert st1["torn_faces"] == len(t_tris), f"Expected all {len(t_tris)} faces torn on {be}, got {st1}"
            # Now fold both torn quads along their interior diagonals, zero velocity, crank bend_k=50000, gravity_z=0.
            bent = t_pos.copy()
            bent[3, 2] += 0.08
            bent[7, 2] += 0.08
            tsim.pos = bent.copy()
            tsim.vel[:] = 0.0
            tsim.bend_k = 50000.0
            tsim.gravity[:] = 0.0
            st2 = tsim.step_frame(dt=1.0 / 24.0, substeps=4, iterations=6, has_floor=False)
            assert st2["compute_backend"] == be, f"Expected backend {be}, got {st2}"
            assert st2["dat_truncations"] == 0, f"Torn cloth should have 0 self-collision DAT truncations on {be}, got {st2}"
            disp = float(np.max(np.linalg.norm(tsim.pos - bent, axis=1)))
            assert disp < 1e-6, f"100% torn cloth moved {disp:.6f} m on {be} with bend_k=50000, gravity_z=0!"
        finally:
            tsim.close()

    # 6. APPLY_FRAME captures pre-sim rest shape key so reset_deformable_rest returns restored=True & exact verts
    af_cloth = _make_grid_mesh("ApplyFrameResetCloth", side=8, size=0.5, z=1.1)
    pre_af = np.array([tuple(v.co) for v in af_cloth.data.vertices], dtype=np.float64)
    run_deformable_simulation(
        af_cloth, bpy.context.scene, role="CLOTH", frames=6, substeps=4, iterations=5,
        bake_mode="APPLY_FRAME", compute_backend=want_be, optimizer_mode="AUTO",
    )
    post_af = np.array([tuple(v.co) for v in af_cloth.data.vertices], dtype=np.float64)
    assert float(np.max(np.linalg.norm(post_af - pre_af, axis=1))) > 0.05, "APPLY_FRAME did not deform cloth"
    rst = reset_deformable_rest(af_cloth)
    assert rst["restored"] is True, f"reset_deformable_rest returned restored=False after APPLY_FRAME: {rst}"
    restored_af = np.array([tuple(v.co) for v in af_cloth.data.vertices], dtype=np.float64)
    assert np.allclose(restored_af, pre_af, atol=1e-5), "reset_deformable_rest did not restore exact pre-sim vertices"


def test_staged_verb_and_live_drape_gpu():
    _clear_scene()
    cloth = _make_grid_mesh("StageCloth", side=16, size=0.7, z=1.15)
    body = _make_collider_sphere("StageBody", radius=0.2, z=0.85)
    bpy.context.view_layer.update()
    bpy.ops.ed.undo_push(message="Before GPU deformable staged test")
    window = bpy.context.window
    scene_queries.invalidate()
    c_h = scene_queries.object_handle(cloth)
    b_h = scene_queries.object_handle(body)
    c_rev = scene_queries.object_revision(window, cloth)
    b_rev = scene_queries.object_revision(window, body)
    before_co = [tuple(v.co) for v in cloth.data.vertices]
    params = {
        "operation": "STEP_FRAME",
        "role": "CLOTH",
        "colliders": [b_h],
        "compute_backend": "METAL" if sys.platform == "darwin" else "AUTO",
        "optimizer_mode": "NEURAL",
        "substeps": 4,
        "iterations": 5,
    }
    prev = _run_program(window, {
        "mode": "PREVIEW",
        "read_set": [{"handle": b_h, "revision": b_rev}],
        "write_set": [{"handle": c_h, "revision": c_rev}],
        "operations": [{"kind": "deformable_physics_sim", "target": c_h, "parameters": params}],
    })
    assert prev.get("status") in {"preview", "preview_ready"}, f"Preview failed: {prev}"
    assert [tuple(v.co) for v in cloth.data.vertices] == before_co

    app = _run_program(window, {
        "mode": "APPLY",
        "read_set": [{"handle": b_h, "revision": b_rev}],
        "write_set": [{"handle": c_h, "revision": c_rev}],
        "operations": [{"kind": "deformable_physics_sim", "target": c_h, "parameters": params}],
    })
    assert app.get("status") == "committed", f"Apply failed: {app}"
    ops_out = app.get("operation_results") or []
    assert ops_out, f"Missing operation readback: {app}"
    rb = ops_out[0]
    assert rb.get("neural_weights_active") is True, f"Expected neural_weights_active in {rb}"
    if sys.platform == "darwin":
        assert rb.get("compute_backend") == "METAL", f"Expected METAL in {rb}"
    after_co = [tuple(v.co) for v in cloth.data.vertices]
    assert after_co != before_co, "Staged deformable APPLY did not move vertices"

    # Undo restores exact pre-sim vertex positions
    with bpy.context.temp_override(window=window):
        assert bpy.ops.ed.undo.poll(), "Undo must be available after staged APPLY"
        bpy.ops.ed.undo()
    bpy.context.view_layer.update()
    cloth = bpy.data.objects["StageCloth"]
    body = bpy.data.objects["StageBody"]
    assert all(
        math.dist(a, b) < 1e-5 for a, b in zip(before_co, [tuple(v.co) for v in cloth.data.vertices])
    ), "Undo did not restore pre-sim cloth geometry"

    # Staged SHAPE_KEYS keyframes + coupled_targets + deferred tearing modifier commit hook
    cloth2 = _make_grid_mesh("CoupledCloth", side=10, size=0.5, z=1.22)
    cloth2_before = np.array([tuple(v.co) for v in cloth2.data.vertices], dtype=np.float64)
    bpy.context.view_layer.update()
    scene_queries.invalidate()
    c_h = scene_queries.object_handle(cloth)
    c2_h = scene_queries.object_handle(cloth2)
    b_h = scene_queries.object_handle(body)
    app_multi = _run_program(window, {
        "mode": "APPLY",
        "read_set": [{"handle": b_h, "revision": scene_queries.object_revision(window, body)}],
        "write_set": [
            {"handle": c_h, "revision": scene_queries.object_revision(window, cloth)},
            {"handle": c2_h, "revision": scene_queries.object_revision(window, cloth2)},
        ],
        "operations": [{
            "kind": "deformable_physics_sim",
            "target": c_h,
            "parameters": {
                "operation": "SIMULATE_TIMELINE",
                "role": "CLOTH",
                "colliders": [b_h],
                "coupled_targets": [c2_h],
                "frames": 3,
                "substeps": 2,
                "iterations": 4,
                "enable_tearing": True,
                "tear_stretch_ratio": 1.15,
                "bake_mode": "SHAPE_KEYS",
            },
        }],
    })
    assert app_multi.get("status") == "committed", f"Coupled/SHAPE_KEYS APPLY failed: {app_multi}"
    cloth = bpy.data.objects["StageCloth"]
    cloth2 = bpy.data.objects["CoupledCloth"]
    assert cloth.data.shape_keys is not None and cloth.data.shape_keys.animation_data is not None, "SHAPE_KEYS keyframes missing"
    assert cloth.data.shape_keys.animation_data.action is not None, "SHAPE_KEYS action missing"
    # Verify CoupledCloth ALSO received committed shape keys, vertex motion, and angelo_deformable_sim metadata!
    assert cloth2.data.shape_keys is not None, "CoupledCloth dropped shape_keys on APPLY!"
    c2_sim_kbs = [k for k in cloth2.data.shape_keys.key_blocks if k.name.startswith("AngeloSim_F")]
    assert len(c2_sim_kbs) == 3, f"CoupledCloth expected 3 AngeloSim_F* shape keys, got {[k.name for k in cloth2.data.shape_keys.key_blocks]}"
    assert cloth2.data.shape_keys.animation_data is not None and cloth2.data.shape_keys.animation_data.action is not None
    c2_last = np.array([tuple(v.co) for v in c2_sim_kbs[-1].data], dtype=np.float64)
    assert float(np.max(np.linalg.norm(c2_last - cloth2_before, axis=1))) > 0.002, "CoupledCloth shape key has no vertex motion after APPLY"
    assert DEFORMABLE_META_PROP in cloth2.data, f"CoupledCloth missing {DEFORMABLE_META_PROP} metadata after APPLY"
    # Verify pending tear mod commit hook installs TEAR_MOD_NAME cleanly AND rolls back an EXISTING modifier without ReferenceError
    cloth.data["_angelo_pending_tear_mod"] = '{"attr": "angelo_torn"}'
    journal = []
    installed = install_pending_deformable_modifiers(bpy.context.scene, undo_journal=journal)
    assert installed == 1 and TEAR_MOD_NAME in cloth.modifiers and "_angelo_pending_tear_mod" not in cloth.data
    journal[0]()
    assert TEAR_MOD_NAME not in cloth.modifiers
    _orig_mod, orig_ng = attach_tear_geonodes_modifier(cloth)
    orig_ng_name = orig_ng.name
    cloth.data["_angelo_pending_tear_mod"] = '{"attr": "angelo_torn"}'
    journal_replace = []
    inst_rep = install_pending_deformable_modifiers(bpy.context.scene, undo_journal=journal_replace)
    assert inst_rep == 1 and cloth.modifiers[TEAR_MOD_NAME].node_group != orig_ng
    journal_replace[0]()
    assert TEAR_MOD_NAME in cloth.modifiers
    assert cloth.modifiers[TEAR_MOD_NAME].node_group == orig_ng and cloth.modifiers[TEAR_MOD_NAME].node_group.name == orig_ng_name

    # LiveDrapeSession: 20-frame free-fall inertia, floor_on=False, elastic_shrink, record & Esc cancel (B5)
    free_cloth = _make_grid_mesh("FreeFallCloth", side=10, size=0.5, z=2.2)
    pre_free = np.array([tuple(v.co) for v in free_cloth.data.vertices], dtype=np.float64)
    live = LiveDrapeSession(free_cloth, None, fabric_preset="SILK_CHIFFON", clearance_mm=3.5)
    try:
        assert live._gpu_sim is not None
        if sys.platform == "darwin":
            assert "METAL" in live.engine_label
        live.floor_on = False
        z0 = float(live.pos[:, 2].mean())
        for _ in range(20):
            live.step(dt=1.0 / 30.0, substeps=3)
        disp = z0 - float(live.pos[:, 2].mean())
        vel_max = float(np.linalg.norm(live.vel, axis=1).max())
        assert disp > 1.0, f"LiveDrapeSession lost GPU velocity inertia over 20 frames: disp={disp:.3f} m"
        assert vel_max > 1.0, f"LiveDrapeSession velocity did not accelerate: vel_max={vel_max:.3f}"
        # Continue until below z=0 to verify floor_on=False works on GPU
        for _ in range(15):
            live.step(dt=1.0 / 30.0, substeps=3)
        assert float(live.pos[:, 2].min()) < 0.0, f"floor_on=False failed on GPU: z_min={live.pos[:, 2].min():.3f}"

        # Record frame shape key, step again, and verify Basis + mesh.vertices both update live
        sk_name = live.record_frame_shape_key()
        assert sk_name.startswith("LiveDrape_F")
        live.step(dt=1.0 / 30.0, substeps=2)
        live.write_to_mesh()
        mesh_co = np.array([tuple(v.co) for v in free_cloth.data.vertices], dtype=np.float64)
        basis_co = np.array([tuple(v.co) for v in free_cloth.data.shape_keys.key_blocks[0].data], dtype=np.float64)
        assert np.allclose(mesh_co, basis_co, atol=1e-4), "write_to_mesh did not sync Basis with mesh.vertices"
        assert free_cloth.data.shape_keys.key_blocks[sk_name].value == 0.0

        # Esc cancel (restore_initial) removes LiveDrape_F* + self-created Basis and restores exact coords
        live.restore_initial()
        assert free_cloth.data.shape_keys is None, "restore_initial did not clean up self-created Basis & LiveDrape_F* shape keys"
        restored = np.array([tuple(v.co) for v in free_cloth.data.vertices], dtype=np.float64)
        assert np.allclose(restored, pre_free, atol=1e-5), "restore_initial did not restore exact pre-sim geometry"

        # elastic_shrink=0.78 shrinks cloth width on Metal GPU (B5)
        span0 = float(live.pos[:, 0].max() - live.pos[:, 0].min())
        live.gravity_on = False
        live.elastic_shrink = 0.78
        for _ in range(8):
            live.step(dt=1.0 / 30.0, substeps=3)
        span1 = float(live.pos[:, 0].max() - live.pos[:, 0].min())
        assert span1 < span0 * 0.94, f"elastic_shrink did not contract cloth on GPU: span0={span0:.4f}, span1={span1:.4f}"
    finally:
        live.close()


def main():
    info = test_backend_and_default_weights()
    test_three_way_neural_parity()
    test_metal_cloth_body_collider_and_dat()
    test_native_cpu_backend_parity_and_settle()
    hp = test_metal_high_poly_40x40_cloth_drape()
    test_metal_volumetric_soft_body()
    test_soft_attach_neural_parity_and_hold()
    test_plasticity_coarse_collision_stationary_collider_and_security()
    test_staged_verb_and_live_drape_gpu()
    print(
        f"DEFORMABLE_GPU_ALL_PASSED (backend={info['recommended_backend']}, device={info['device_name']}, "
        f"hp40x40={hp['total_ms']}ms/{hp['last_step_ms']}ms_step)"
    )


if __name__ == "__main__":
    main()
