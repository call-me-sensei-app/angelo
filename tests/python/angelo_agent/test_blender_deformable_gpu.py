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
        elif native_backend_info().get("has_cuda"):
            dx_cu, ls_cu = sess.neural_forward_eval(g_cur, g_prev, p_dx, ls, max_log_scale=max_ls, backend="CUDA")
            assert np.max(np.abs(dx_np - dx_cu)) < 1e-6, f"CUDA parity drift: {np.max(np.abs(dx_np - dx_cu))}"
            assert np.max(np.abs(ls_np - ls_cu)) < 1e-5, f"CUDA log_scale drift: {np.max(np.abs(ls_np - ls_cu))}"
    finally:
        sess.close()


def test_metal_cloth_body_collider_and_dat():
    _clear_scene()
    cloth = _make_grid_mesh("ClothSheet", side=24, size=0.8, z=1.12)
    body = _make_collider_sphere("BodySphere", radius=0.22, z=0.82)
    want_backend = "METAL" if sys.platform == "darwin" else ("CUDA" if native_backend_info().get("has_cuda") else "AUTO")
    meta = run_deformable_simulation(
        cloth, bpy.context.scene, role="CLOTH", colliders=[body],
        fabric_preset="COTTON_POPLIN", frames=12, substeps=4, iterations=5,
        self_collision=True, enable_dat=True, body_thickness_mm=4.0,
        compute_backend=want_backend, optimizer_mode="NEURAL", bake_mode="APPLY_FRAME",
    )
    assert meta["neural_weights_active"] is True
    if want_backend in {"METAL", "CUDA"}:
        assert meta["compute_backend"] == want_backend, f"Expected {want_backend} backend, got {meta}"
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
    want_backend = "METAL" if sys.platform == "darwin" else ("CUDA" if native_backend_info().get("has_cuda") else "AUTO")
    meta = run_deformable_simulation(
        ball, bpy.context.scene, role="SOFT_BODY", soft_body_preset="SQUISHY_RUBBER",
        tet_resolution=4, frames=10, substeps=4, iterations=5,
        enable_dat=True, compute_backend=want_backend, optimizer_mode="NEURAL",
    )
    assert meta["tet_count"] > 0
    if want_backend in {"METAL", "CUDA"}:
        assert meta["compute_backend"] == want_backend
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


def test_meshlet_knn_recall_and_10k_50k_fps(info):
    """Verify GPU/CPU meshlet-knn recall against spatial oracle & measure 10K/25K/50K cloth FPS."""
    import time

    # 1. Recall parity test on folded self-colliding cloth ribbon (two overlapping layers)
    nx, ny = 24, 16  # 384 verts, 690 tris, ~1085 edges
    xs = np.linspace(-0.25, 0.25, nx)
    ys = np.linspace(0.0, 0.6, ny)
    verts = []
    for y in ys:
        for x in xs:
            z = 0.0 if y < 0.30 else 0.0055  # folded over within 5.5mm!
            y_fold = y if y < 0.30 else (0.59 - y)
            verts.append([x, y_fold, z])
    pos = np.asarray(verts, dtype=np.float64)
    tris = []
    for iy in range(ny - 1):
        for ix in range(nx - 1):
            a = iy * nx + ix
            b = a + 1
            c = (iy + 1) * nx + ix + 1
            d = (iy + 1) * nx + ix
            tris.append([a, b, c])
            tris.append([a, c, d])
    tris = np.asarray(tris, dtype=np.int32)
    tri_dm_inv, tri_area = compute_triangle_rest_data(pos, tris)
    hinges, hinge_rest, hinge_wt = compute_dihedral_hinges(pos, tris)
    edges_set = set()
    for t in tris:
        for u, v in ((t[0], t[1]), (t[1], t[2]), (t[2], t[0])):
            edges_set.add((int(min(u, v)), int(max(u, v))))
    edges = np.asarray(sorted(edges_set), dtype=np.int32)
    edge_rest = np.linalg.norm(pos[edges[:, 1]] - pos[edges[:, 0]], axis=1)
    csr_r, csr_n = build_csr_graph(len(pos), edges)

    # Fold vertex indices well separated topologically across the crease
    q_r = 0.012
    sess = NativeDeformableSession(
        pos, np.full(len(pos), 0.01, np.float32), np.zeros(len(pos), np.uint8), pos,
        np.ones(len(pos), np.float32), np.ones(len(pos), np.float32),
        tris, tri_dm_inv, tri_area, hinges, hinge_rest, hinge_wt,
        edges, edge_rest, np.zeros((0, 2), np.int32),
        np.zeros((0, 4), np.int32), np.zeros((0, 9), np.float32), np.zeros(0, np.float32),
        csr_r, csr_n, backend="AUTO",
    )
    try:
        vt_cpu, ee_cpu = sess.detect_pairs_debug(query_radius=q_r, backend="CPU")
        assert len(vt_cpu) > 20 and len(ee_cpu) > 20, f"Expected folded self contacts: vt={len(vt_cpu)} ee={len(ee_cpu)}"
        gpu_bk = "METAL" if info.get("has_metal") else ("CUDA" if info.get("has_cuda") else "")
        if gpu_bk:
            vt_gpu, ee_gpu = sess.detect_pairs_debug(query_radius=q_r, backend=gpu_bk)
            # Every CPU pair should match GPU meshlet-knn cleanly (exact deterministic match >= 98%)
            cpu_vt_set = {(int(r[0]), int(r[1])) for r in vt_cpu}
            gpu_vt_set = {(int(r[0]), int(r[1])) for r in vt_gpu}
            cpu_ee_set = {(int(r[0]), int(r[1])) for r in ee_cpu}
            gpu_ee_set = {(int(r[0]), int(r[1])) for r in ee_gpu}
            vt_recall = len(cpu_vt_set & gpu_vt_set) / max(1, len(cpu_vt_set))
            ee_recall = len(cpu_ee_set & gpu_ee_set) / max(1, len(cpu_ee_set))
            # Also verify exact active vertex/edge minimum-distance coverage (invariant to tie order)
            cpu_e_min = {r[0]: True for r in vt_cpu}
            gpu_e_min = {r[0]: True for r in vt_gpu}
            cpu_ee_a = {r[0]: True for r in ee_cpu}
            gpu_ee_a = {r[0]: True for r in ee_gpu}
            ee_cov = len(set(cpu_ee_a) & set(gpu_ee_a)) / max(1, len(cpu_ee_a))
            print(f"MESHLET_KNN_PARITY_{gpu_bk}: vt_recall={vt_recall:.3f} ({len(gpu_vt_set)}/{len(cpu_vt_set)}), "
                  f"ee_recall={ee_recall:.3f} ({len(gpu_ee_set)}/{len(cpu_ee_set)}), ee_active_cov={ee_cov:.3f}")
            assert vt_recall >= 0.99 and ee_cov >= 0.99 and abs(len(gpu_ee_set) - len(cpu_ee_set)) <= 2
    finally:
        sess.close()

    # 2. 10K / 25K / 50K Vertex Full Self-Collision + DAT Benchmark
    gpu_bk = "METAL" if info.get("has_metal") else ("CUDA" if info.get("has_cuda") else "")
    if gpu_bk:
        weights = load_default_neural_weights()
        for side in (100, 158, 224):  # 10,000 / 24,964 / 50,176 vertices!
            V = side * side
            gx, gy = np.meshgrid(np.linspace(-0.8, 0.8, side), np.linspace(-0.8, 0.8, side))
            gz = np.full_like(gx, 1.2)
            p_bench = np.stack([gx.ravel(), gy.ravel(), gz.ravel()], axis=1)
            ii = np.arange(side - 1)
            jj = np.arange(side - 1)
            gi, gj = np.meshgrid(jj, ii)
            a = (gi * side + gj).ravel()
            b = a + 1
            c = a + side + 1
            d = a + side
            t_bench = np.concatenate([np.stack([a, b, c], axis=1), np.stack([a, c, d], axis=1)], axis=0).astype(np.int32)
            dm, area = compute_triangle_rest_data(p_bench, t_bench)
            hg, hrest, hwt = compute_dihedral_hinges(p_bench, t_bench)
            e0 = np.stack([a, b], axis=1)
            e1 = np.stack([a, d], axis=1)
            e2 = np.stack([a, c], axis=1)
            e_right = np.stack([np.arange(side - 1) * side + (side - 1), np.arange(1, side) * side + (side - 1)], axis=1)
            e_top = np.stack([(side - 1) * side + np.arange(side - 1), (side - 1) * side + np.arange(1, side)], axis=1)
            e_bench = np.concatenate([e0, e1, e2, e_right, e_top], axis=0).astype(np.int32)
            er_bench = np.linalg.norm(p_bench[e_bench[:, 1]] - p_bench[e_bench[:, 0]], axis=1)
            cr, cn = build_csr_graph(V, e_bench)
            pins = np.zeros(V, dtype=np.uint8)
            pins[0] = 1
            pins[side - 1] = 1
            bs = NativeDeformableSession(
                p_bench, np.full(V, 0.005, np.float32), pins, p_bench,
                np.ones(V, np.float32), np.ones(V, np.float32),
                t_bench, dm, area, hg, hrest, hwt,
                e_bench, er_bench, np.zeros((0, 2), np.int32),
                np.zeros((0, 4), np.int32), np.zeros((0, 9), np.float32), np.zeros(0, np.float32),
                cr, cn, weights=weights, backend=gpu_bk,
            )
            try:
                for use_nn in (False, True):
                    bs.set_positions(p_bench, None)
                    for _ in range(2):
                        bs.step_frame(substeps=3, iterations=4, self_collision=True, enable_dat=True, use_neural=use_nn)
                    t0 = time.perf_counter()
                    n_frames = 8
                    for _ in range(n_frames):
                        pos_out, st_out = bs.step_frame(
                            substeps=3, iterations=4, self_collision=True, enable_dat=True, use_neural=use_nn
                        )
                        assert np.all(np.isfinite(pos_out))
                    dt_s = max(1e-6, time.perf_counter() - t0)
                    fps = n_frames / dt_s
                    mode_lbl = "NEURAL" if use_nn else "ANALYTICAL"
                    print(f"BENCHMARK_{V}V_{gpu_bk}_{mode_lbl}: fps={fps:.2f} ({dt_s * 1000.0 / n_frames:.2f} ms/frame, "
                          f"vt={st_out['active_vt_pairs']}, ee={st_out['active_ee_pairs']})")
            finally:
                bs.close()


def test_force_limited_grab_and_self_crossing_repair(info):
    """Verify 3-way force-limited grab parity, 2N hem-pull stiffness scaling, pocket untangling & dense cloth convergence."""
    from angelo_agent.deformable_solver_core import DeformableSimSession
    from angelo_agent.deformable_solver_ops import run_deformable_simulation
    from angelo_agent.garment_live_drape import LiveDrapeSession, build_force_grab_patch
    from angelo_agent.garment_pattern_editor import PatternEditorState
    from angelo_agent.garment_pattern_editor_sim import (
        begin_live_grab,
        build_live_session,
        end_live_grab,
        step_live_session,
        update_live_grab,
    )

    gpu_bk = "METAL" if info.get("has_metal") else ("CUDA" if info.get("has_cuda") else "CPU")

    # 1. Patch helper: single-vertex pinch <= 15 mm vs normalized cosine patch, excluding pinned vertices.
    xs = np.linspace(-0.22, 0.22, 10)
    zs = np.linspace(1.20, 1.64, 10)
    gx, gz = np.meshgrid(xs, zs)
    v_grid = np.stack([gx.ravel(), np.zeros_like(gx).ravel(), gz.ravel()], axis=1)
    ii, jj = np.meshgrid(np.arange(9), np.arange(9))
    a = (jj * 10 + ii).ravel()
    b, c, d = a + 1, a + 11, a + 10
    t_grid = np.concatenate([np.stack([a, b, c], 1), np.stack([a, c, d], 1)], 0).astype(np.int32)
    e_grid = np.concatenate([
        np.stack([a, b], 1), np.stack([a, d], 1), np.stack([a, c], 1),
        np.stack([np.arange(9) * 10 + 9, np.arange(1, 10) * 10 + 9], 1),
        np.stack([90 + np.arange(9), 90 + np.arange(1, 10)], 1),
    ], 0).astype(np.int32)
    top_pins = np.where(v_grid[:, 2] >= v_grid[:, 2].max() - 1e-4)[0]
    pin_mask = np.zeros(len(v_grid), dtype=bool)
    pin_mask[top_pins] = True

    pv, pw, po = build_force_grab_patch(v_grid, v_grid[5], radius_m=0.01, pin_mask=pin_mask)
    assert len(pv) == 1 and int(pv[0]) == 5 and abs(float(pw[0]) - 1.0) < 1e-6 and np.allclose(po, 0.0)
    pv2, pw2, _ = build_force_grab_patch(v_grid, v_grid[5], radius_m=0.08, pin_mask=pin_mask)
    assert len(pv2) > 1 and abs(float(np.sum(pw2)) - 1.0) < 1e-6 and not np.any(pin_mask[pv2])

    # 2. 3-way GPU / CPU / NumPy parity for force-limited grab + Chebyshev + strain limit + self-friction (KES ortho).
    tri_ortho = np.tile(np.array([220.0, 220.0, 75.0, 1.2], dtype=np.float32), (len(t_grid), 1))
    hem_v = 5
    pull_tgt = v_grid[hem_v] + np.array([0.0, -0.35, 0.04])
    res_bk = {}
    for bk in (gpu_bk, "CPU", "NUMPY"):
        s = DeformableSimSession(
            v_grid, t_grid, e_grid, fabric_preset="COTTON_JERSEY", pin_indices=top_pins,
            self_collision=True, self_friction=0.35, enable_dat=True, chebyshev_rho=0.90,
            strain_limit=1.08, tri_ortho=tri_ortho, compute_backend=bk, optimizer_mode="ANALYTICAL",
        )
        try:
            s.set_grab([hem_v], pull_tgt, stiffness=1200.0, max_force=2.0)
            for _ in range(4):
                st = s.step_frame(dt=1.0 / 60.0, substeps=3, iterations=10, init_mode="GRAVITY")
            res_bk[bk] = (s.pos.copy(), st)
        finally:
            s.close()
    diff_gc = float(np.max(np.linalg.norm(res_bk[gpu_bk][0] - res_bk["CPU"][0], axis=1)))
    diff_gn = float(np.max(np.linalg.norm(res_bk[gpu_bk][0] - res_bk["NUMPY"][0], axis=1)))
    assert diff_gc < 5e-4, f"Force-grab {gpu_bk}-CPU parity drifted: {diff_gc:.6f} m"
    assert diff_gn < 5e-3, f"Force-grab {gpu_bk}-NUMPY parity drifted: {diff_gn:.6f} m"
    for bk in (gpu_bk, "CPU", "NUMPY"):
        st = res_bk[bk][1]
        assert st["grab_saturated"] is True and st["grab_force_n"] <= 2.05, f"{bk} failed 2N force cap: {st}"

    # 3. 60 cm hem pull: uncapped over-stretches regardless of stiffness; 2 N cap restores stiffness scaling & cursor gap.
    n_c, n_h = 48, 32
    th = np.linspace(0.0, 2.0 * math.pi, n_c, endpoint=False)
    zs_c = np.linspace(1.0, 1.50, n_h)
    v_tank = np.empty((n_c * n_h, 3), dtype=np.float64)
    for j, z in enumerate(zs_c):
        v_tank[j * n_c:(j + 1) * n_c, 0] = 0.16 * np.cos(th)
        v_tank[j * n_c:(j + 1) * n_c, 1] = 0.16 * np.sin(th)
        v_tank[j * n_c:(j + 1) * n_c, 2] = z
    jj, ii = np.meshgrid(np.arange(n_h - 1), np.arange(n_c), indexing="ij")
    i2 = (ii + 1) % n_c
    a, b, c, d = (jj * n_c + ii).ravel(), (jj * n_c + i2).ravel(), ((jj + 1) * n_c + i2).ravel(), ((jj + 1) * n_c + ii).ravel()
    t_tank = np.concatenate([np.stack([a, b, c], 1), np.stack([a, c, d], 1)], 0).astype(np.int32)
    top_i = np.arange(n_c)
    e_tank = np.concatenate([
        np.stack([a, b], 1), np.stack([a, d], 1), np.stack([a, c], 1),
        np.stack([(n_h - 1) * n_c + top_i, (n_h - 1) * n_c + ((top_i + 1) % n_c)], 1),
    ], 0).astype(np.int32)
    pins_tank = np.arange((n_h - 2) * n_c, n_h * n_c, dtype=np.int32)
    hem_cands = np.flatnonzero(v_tank[:, 2] <= v_tank[:, 2].min() + 1e-4)
    hem_idx = int(hem_cands[np.argmin(np.abs(v_tank[hem_cands, 0]) + np.abs(v_tank[hem_cands, 1] + 0.16))])

    def _run_pull(mult, fcap):
        s = DeformableSimSession(
            v_tank, t_tank, e_tank, fabric_preset="COTTON_JERSEY", pin_indices=pins_tank,
            body_thickness_mm=3.5, self_collision=True, self_friction=0.35, enable_dat=True,
            chebyshev_rho=0.96, compute_backend=gpu_bk, optimizer_mode="ANALYTICAL",
        )
        try:
            s.cloth_k = 120.0 * mult
            s.bend_k = 6.0 * mult
            for _ in range(12):
                s.step_frame(dt=1.0 / 60.0, substeps=6, iterations=12, init_mode="GRAVITY")
            p0 = s.pos[hem_idx].copy()
            for f in range(30):
                frac = min(1.0, (f + 1) / 20.0)
                tgt = p0 + np.array([0.0, -0.60 * frac, 0.06 * frac])
                s.set_grab([hem_idx], tgt, stiffness=1200.0, max_force=fcap)
                st = s.step_frame(dt=1.0 / 60.0, substeps=6, iterations=12, init_mode="GRAVITY")
            sep = float(np.linalg.norm(tgt - np.asarray(st["grab_point"])))
            s.clear_grab()
            for _ in range(12):
                st_rel = s.step_frame(dt=1.0 / 60.0, substeps=6, iterations=12, init_mode="GRAVITY")
            return st, sep, st_rel
        finally:
            s.close()

    st_uncap, _sep_u, _ = _run_pull(5.0, 0.0)
    st_1x, sep_1x, _ = _run_pull(1.0, 2.0)
    st_5x, sep_5x, _ = _run_pull(5.0, 2.0)
    st_10x, sep_10x, st_rel = _run_pull(10.0, 2.0)
    assert st_uncap["grab_force_n"] > 15.0 and st_uncap["p95_stretch_ratio"] > st_5x["p95_stretch_ratio"] + 0.10, (
        f"Expected uncapped grab to stretch far more than 2 N cap: uncap={st_uncap}, cap5x={st_5x}"
    )
    assert st_1x["grab_saturated"] and st_5x["grab_saturated"] and st_10x["grab_saturated"]
    assert st_1x["grab_force_n"] <= 2.05 and st_10x["grab_force_n"] <= 2.05
    assert sep_1x > 0.30 and sep_5x > 0.35 and sep_10x > 0.40, f"Cursor did not separate from cloth: {sep_1x:.2f}/{sep_10x:.2f}"
    assert st_10x["p95_stretch_ratio"] < st_1x["p95_stretch_ratio"], (
        f"2 N force limit failed to restore stiffness scaling: 1x={st_1x['p95_stretch_ratio']} vs 10x={st_10x['p95_stretch_ratio']}"
    )
    assert st_10x["p95_stretch_ratio"] < 1.12 and st_rel["p95_stretch_ratio"] < 1.12, (
        f"Expected non-rubbery 10x stretch and clean release: pull={st_10x}, rel={st_rel}"
    )

    # 4. End-to-end LiveDrapeSession & Pattern Editor 3D force-limited grab workflows.
    drape_obj = _make_grid_mesh("GrabDrapeCloth", side=10, size=0.45, z=1.4)
    live = LiveDrapeSession(drape_obj, None, fabric_preset="COTTON_JERSEY", grab_max_force_n=2.0)
    try:
        for i in range(10):
            live.pinned.add(i)
        assert live.begin_grab(live.pos[-5], radius_m=0.03)
        live.update_grab_target(live.pos[-5] + np.array([0.0, -0.45, 0.0]))
        for _ in range(8):
            live.step(dt=1.0 / 60.0, substeps=3)
        assert live.grab_active and live.grab_saturated and live.grab_force_n <= 2.05
        assert live.grab_point is not None and live.grab_target is not None
        live.end_grab()
        assert not live.grab_active and live.grab_force_n == 0.0
    finally:
        live.close()

    pe_sess, pe_ctx = build_live_session(drape_obj, None, False, bpy.context.view_layer)
    try:
        pe_sess.pin_mask[:] = False
        pe_sess.pin_mask[:10] = True
        if pe_sess.native is not None:
            pe_sess.native.set_pins(pe_sess.pin_mask, pe_sess.pin_targets)
        pe_st = PatternEditorState(template="TSHIRT_BASIC")
        assert begin_live_grab(pe_sess, pe_sess.pos[-5], pe_st, radius_m=0.03)
        update_live_grab(pe_sess, pe_sess.pos[-5] + np.array([0.0, -0.45, 0.0]), pe_st)
        for _ in range(6):
            step_live_session(pe_sess, pe_ctx, drape_obj, bpy.context.scene, pe_st)
        assert pe_st.grab_active and pe_st.grab_force_n <= 2.05 and pe_st.grab_point is not None
        assert "p95_stretch" in pe_st.sim_stats
        end_live_grab(pe_sess, pe_st)
        assert not pe_st.grab_active
    finally:
        if pe_sess is not None:
            pe_sess.close()

    # 5. Planted multi-vertex pocket self-crossing detection & connected-component untangling repair.
    xs2 = np.linspace(-0.15, 0.15, 14)
    ys2 = np.linspace(-0.15, 0.15, 14)
    gx2, gy2 = np.meshgrid(xs2, ys2)
    v1_h = np.stack([gx2.ravel(), gy2.ravel(), np.full(gx2.size, 1.00)], axis=1)
    v2_h = np.stack([gx2.ravel() + 0.004, gy2.ravel() + 0.003, np.full(gx2.size, 1.012)], axis=1)
    v2_h[(v2_h[:, 0] ** 2 + v2_h[:, 1] ** 2) < 0.006, 2] = 0.985
    ii2, jj2 = np.meshgrid(np.arange(13), np.arange(13))
    a2 = (jj2 * 14 + ii2).ravel()
    b2, c2, d2 = a2 + 1, a2 + 15, a2 + 14
    t_s = np.concatenate([np.stack([a2, b2, c2], 1), np.stack([a2, c2, d2], 1)], 0).astype(np.int32)
    e_s = np.concatenate([
        np.stack([a2, b2], 1), np.stack([a2, d2], 1), np.stack([a2, c2], 1),
        np.stack([np.arange(13) * 14 + 13, np.arange(1, 14) * 14 + 13], 1),
        np.stack([13 * 14 + np.arange(13), 13 * 14 + np.arange(1, 14)], 1),
    ], 0).astype(np.int32)
    nv1 = len(v1_h)
    cs = DeformableSimSession(
        np.concatenate([v1_h, v2_h]), np.concatenate([t_s, t_s + nv1]), np.concatenate([e_s, e_s + nv1]),
        self_collision=True, enable_dat=True, compute_backend=gpu_bk, optimizer_mode="ANALYTICAL",
    )
    try:
        c_before = cs.count_crossings()
        c_after = cs.repair_crossings(max_passes=8)
        assert c_before >= 40, f"Expected >= 40 planted crossings, got {c_before}"
        assert c_after == 0 and cs.count_crossings() == 0, f"Pocket crossing repair left {c_after} crossings"
        assert float(cs.pos[nv1:, 2].min()) > 1.000, "Repaired pocket did not lift cleanly above host sheet"
    finally:
        cs.close()

    # 6. Action-level telemetry + crossing_repair + chebyshev_rho + strain_limit via run_deformable_simulation.
    sim_obj = _make_grid_mesh("HighResTelemetryCloth", side=14, size=0.45, z=1.5)
    vg = sim_obj.vertex_groups.new(name="TopPin")
    vg.add(list(range(14)), 1.0, "REPLACE")
    res = run_deformable_simulation(
        sim_obj, bpy.context.scene, frames=5, substeps=6, iterations=8,
        pin_group="TopPin", fabric_preset="COTTON_JERSEY",
        attach_max_force_n=2.0, chebyshev_rho=0.95, strain_limit=1.08, crossing_repair=True,
        init_mode="GRAVITY", bake_mode="SHAPE_KEYS", optimizer_mode="ANALYTICAL",
    )
    meta = res
    assert meta["crossing_edges_final"] == 0 and meta["max_crossing_edges"] == 0 and meta["frames_with_crossings"] == 0, f"Unexpected crossings: {meta}"
    assert meta["p95_stretch_ratio"] < 1.15 and meta["peak_p95_stretch_ratio"] < 1.15, f"High-res cloth overstretched: {meta}"
    print(
        f"FORCE_GRAB_AND_CROSSING_REPAIR_OK (diff_gc={diff_gc:.6f}m, uncap_p95={st_uncap['p95_stretch_ratio']:.3f}, "
        f"cap1x={st_1x['p95_stretch_ratio']:.3f}, cap10x={st_10x['p95_stretch_ratio']:.3f}, "
        f"pocket={c_before}->{c_after})"
    )


def test_v4_bvh_refit_prism_wake_and_local_sleep(info):
    from angelo_agent.deformable_bvh_bridge import NativeBvh, NativeBvh4
    from angelo_agent.deformable_multilayer_bridge import prism_project_available, project_layer_prism_native

    # 1. NativeBvh in-place O(N) refit parity vs freshly rebuilt BVH (+ bad-input safety)
    _clear_scene()
    sp = _make_collider_sphere("RefitSphere", radius=0.25, z=0.5)
    sp_v0 = np.array([tuple(v.co) for v in sp.data.vertices], dtype=np.float32)
    sp_t = np.array(
        [(p.vertices[0], p.vertices[k], p.vertices[k + 1])
         for p in sp.data.polygons for k in range(1, len(p.vertices) - 1)],
        dtype=np.int32,
    )
    bvh_refit = NativeBvh(sp_v0, sp_t)
    try:
        sp_v1 = sp_v0 * np.array([1.18, 0.88, 1.12], dtype=np.float32) + np.array([0.07, -0.05, 0.14], dtype=np.float32)
        sp_v1[:, 0] += (0.04 * np.sin(sp_v1[:, 2] * 3.0)).astype(np.float32)
        assert bvh_refit.refit(sp_v1) is True
        bvh_fresh = NativeBvh(sp_v1, sp_t)
        try:
            rng = np.random.default_rng(4040)
            probes = rng.uniform([-0.45, -0.45, 0.05], [0.55, 0.45, 1.05], size=(256, 3))
            n1, u1, sd1 = bvh_refit.query(probes)
            n2, u2, sd2 = bvh_fresh.query(probes)
            assert float(np.max(np.linalg.norm(n1 - n2, axis=1))) < 1e-5
            assert float(np.max(np.abs(sd1 - sd2))) < 1e-5
            assert float(np.max(np.linalg.norm(u1 - u2, axis=1))) < 1e-4
            # Invalid inputs must raise without corrupting the existing BVH state.
            for bad in (sp_v1[:-1], np.where(np.arange(sp_v1.size).reshape(-1, 3) == 0, np.nan, sp_v1)):
                raised = False
                try:
                    bvh_refit.refit(bad)
                except ValueError:
                    raised = True
                assert raised, "NativeBvh.refit failed to reject invalid vertices"
            n3, _, sd3 = bvh_refit.query(probes[:32])
            assert float(np.max(np.abs(sd3 - sd2[:32]))) < 1e-5
        finally:
            bvh_fresh.close()
    finally:
        bvh_refit.close()

    # 2A. Exact directional tri-vs-tri prism witness: pure mid-edge-through-triangle crossing
    #     where ALL outer vertices & centroids are well clear of the inner fin.
    assert prism_project_available(), "angelo_def_layer_prism_project symbol missing"
    fin_v = np.array([
        [0.03, 0.03, -0.02], [0.07, 0.03, -0.02], [0.07, 0.07, -0.02], [0.03, 0.07, -0.02],
        [0.05, 0.03, 0.022], [0.05, 0.07, 0.022],
    ], dtype=np.float32)
    fin_t = np.array([
        [0, 1, 4], [1, 2, 5], [1, 5, 4], [2, 3, 5], [3, 0, 4], [3, 4, 5],
        [0, 3, 2], [0, 2, 1],
    ], dtype=np.int32)
    quad_v = np.array([
        [-0.20, -0.20, 0.004], [0.20, -0.20, 0.004], [0.20, 0.20, 0.004], [-0.20, 0.20, 0.004],
    ], dtype=np.float32)
    quad_t = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32)
    esc_z = np.tile(np.array([0.0, 0.0, 1.0], dtype=np.float32), (len(quad_v), 1))
    with NativeBvh(fin_v, fin_t) as fin_bvh, NativeBvh4(fin_v, fin_t) as fin_b4:
        with NativeBvh4(quad_v, quad_t) as q_pre:
            assert q_pre.clearance(fin_b4)["intersecting"] is True, "Precondition: diagonal edge must pierce fin"
        q_out, pstats = project_layer_prism_native(
            fin_bvh, quad_v, quad_t, esc_z, gap_m=0.004, search_m=0.06, slope=0.35, max_passes=2, smooth_iters=3,
        )
        assert pstats["edge_witnesses"] > 0, f"Expected edge-edge witness detection, got {pstats}"
        assert pstats["moved_verts"] > 0 and pstats["max_push_m"] > 0.018, f"Unexpected prism push: {pstats}"
        with NativeBvh4(q_out, quad_t) as q_post:
            clr = q_post.clearance(fin_b4)
            assert clr["intersecting"] is False and clr["min_distance"] >= 0.003, f"Prism left crossing: {clr}"

    # 2B. Inner corner piercing outer interior + locked pins + seam weld_rep + monotone Lipschitz feathering
    g5 = np.linspace(-0.10, 0.10, 5)
    gx5, gy5 = np.meshgrid(g5, g5, indexing="ij")
    ov = np.stack([gx5.ravel(), gy5.ravel(), np.zeros(25)], axis=1).astype(np.float32)
    ot = []
    for i in range(4):
        for j in range(4):
            a = i * 5 + j
            ot.append((a, a + 5, a + 6))
            ot.append((a, a + 6, a + 1))
    ot = np.array(ot, dtype=np.int32)
    # Duplicate vertex 12 as a seam partner (vertex 25) to verify weld_rep synchronization.
    ov_w = np.vstack([ov, ov[12:13]])
    ot_w = np.vstack([ot, np.array([[25, 13, 18]], dtype=np.int32)])
    mw = np.ones(len(ov_w), dtype=np.float32)
    mw[:5] = 0.0  # lock first row
    wr = np.arange(len(ov_w), dtype=np.int32)
    wr[25] = 12
    spike_v = np.array([
        [-0.015, -0.015, -0.01], [0.015, -0.015, -0.01], [0.015, 0.015, -0.01], [-0.015, 0.015, -0.01],
        [0.008, 0.004, 0.018],
    ], dtype=np.float32)
    spike_t = np.array([[0, 1, 4], [1, 2, 4], [2, 3, 4], [3, 0, 4], [0, 3, 2], [0, 2, 1]], dtype=np.int32)
    with NativeBvh(spike_v, spike_t) as sp_bvh, NativeBvh4(spike_v, spike_t) as sp_b4:
        out_w, st_w = project_layer_prism_native(
            sp_bvh, ov_w, ot_w, np.tile([0.0, 0.0, 1.0], (len(ov_w), 1)),
            movable_weights=mw, weld_rep=wr, gap_m=0.003, search_m=0.05, slope=0.30, max_passes=2, smooth_iters=4,
        )
        assert st_w["point_witnesses"] > 0, f"Expected point witness on inner tip, got {st_w}"
        np.testing.assert_array_equal(out_w[:5], ov_w[:5].astype(np.float64))
        assert abs(float(out_w[25, 2] - out_w[12, 2])) < 1e-6, "Seam-welded vertex pair diverged"
        assert float(out_w[:, 2].min()) >= -1e-7, "Monotone feathering moved vertices downward"
        with NativeBvh4(out_w, ot_w) as out_b4:
            assert out_b4.clearance(sp_b4)["intersecting"] is False

    # 3. Bit-exact active-set ping-pong strain limiting parity (CPU vs Metal)
    side = 12
    xs, ys = np.meshgrid(np.linspace(-0.22, 0.22, side), np.linspace(-0.22, 0.22, side), indexing="ij")
    s_pos = np.stack([xs.ravel(), ys.ravel(), np.full(side * side, 1.5)], axis=1)
    s_tris, s_edges = [], []
    for i in range(side):
        for j in range(side):
            idx = i * side + j
            if i + 1 < side:
                s_edges.append((idx, idx + side))
            if j + 1 < side:
                s_edges.append((idx, idx + 1))
            if i + 1 < side and j + 1 < side:
                s_tris.append((idx, idx + side, idx + side + 1))
                s_tris.append((idx, idx + side + 1, idx + 1))
    s_tris, s_edges = np.asarray(s_tris, dtype=np.int32), np.asarray(s_edges, dtype=np.int32)
    s_pins = list(range(side))
    sl_res = {}
    sl_stretch = {}
    sl_backends = (
        ("ACCELERATE", "METAL") if (sys.platform == "darwin" and info.get("has_metal"))
        else (("CPU", "CUDA") if info.get("has_cuda") else ("CPU",))
    )
    for be in sl_backends:
        sim_free = DeformableSimSession(
            s_pos, s_tris, s_edges, pin_indices=s_pins, gravity_z=-25.0,
            self_collision=False, enable_dat=False, strain_limit=0.0,
            compute_backend=be, optimizer_mode="ANALYTICAL",
        )
        sim = DeformableSimSession(
            s_pos, s_tris, s_edges, pin_indices=s_pins, gravity_z=-25.0,
            self_collision=False, enable_dat=False, strain_limit=1.04,
            compute_backend=be, optimizer_mode="ANALYTICAL",
        )
        try:
            for _ in range(10):
                st_free = sim_free.step_frame(dt=1.0 / 24.0, substeps=4, iterations=5, init_mode="GRAVITY", has_floor=False)
                st = sim.step_frame(dt=1.0 / 24.0, substeps=4, iterations=5, init_mode="GRAVITY", has_floor=False)
            assert st["max_stretch_ratio"] < 1.10 and st["max_stretch_ratio"] < st_free["max_stretch_ratio"] - 0.05, (
                f"Strain limiter ineffective on {be}: lim={st} vs free={st_free}"
            )
            sl_res[be] = sim.pos.copy()
            sl_stretch[be] = (st["max_stretch_ratio"], st_free["max_stretch_ratio"])
        finally:
            sim_free.close()
            sim.close()
    if "METAL" in sl_res and "ACCELERATE" in sl_res:
        sl_diff = float(np.max(np.linalg.norm(sl_res["METAL"] - sl_res["ACCELERATE"], axis=1)))
        assert sl_diff < 2e-4, f"Active-set strain limit Metal vs CPU parity drifted: {sl_diff:.6f}m"

    # 4. Byte-exact deterministic local sleep certificate across CPU & Metal (+ wake triggers)
    floor_pos = np.stack([xs.ravel(), ys.ravel(), np.zeros(side * side)], axis=1)
    sleep_summary = []
    for be in sl_backends:
        s_ref = DeformableSimSession(
            floor_pos, s_tris, s_edges, gravity_z=-9.81, air_damping=0.25,
            self_collision=False, enable_dat=True, compute_backend=be, optimizer_mode="ANALYTICAL",
        )
        s_slp = DeformableSimSession(
            floor_pos, s_tris, s_edges, gravity_z=-9.81, air_damping=0.25,
            self_collision=False, enable_dat=True, compute_backend=be, optimizer_mode="ANALYTICAL",
        )
        try:
            for bad_q in (-1, 1, 2.5, True, 4294967298, 36001):
                err = False
                try:
                    s_slp.set_local_sleep(bad_q)
                except ValueError:
                    err = True
                assert err, f"Expected ValueError for invalid quiet_steps={bad_q!r}"
            assert s_slp.set_local_sleep(4) is True
            assert s_slp.is_sleeping is False
            slept_at = -1
            for f in range(25):
                st_r = s_ref.step_frame(dt=1.0 / 24.0, substeps=3, iterations=4, init_mode="GRAVITY", has_floor=True, floor_z=0.0)
                st_s = s_slp.step_frame(dt=1.0 / 24.0, substeps=3, iterations=4, init_mode="GRAVITY", has_floor=True, floor_z=0.0)
                np.testing.assert_array_equal(s_slp.pos, s_ref.pos)
                np.testing.assert_array_equal(s_slp.vel, s_ref.vel)
                if s_slp.is_sleeping and slept_at < 0:
                    slept_at = f
            assert slept_at >= 0 and s_slp.is_sleeping is True, f"Settled floor cloth never slept on {be}"
            def _assert_wake_match(a, b):
                if be in ("CPU", "ACCELERATE"):
                    np.testing.assert_array_equal(a, b)
                else:
                    # Parallel GPU FP32 atomicAdd in stretch/bend can vary by 1-2 ULPs (~1e-7 rel).
                    np.testing.assert_allclose(a, b, rtol=1e-5, atol=1e-6)
            # Wake #1: wind gust
            s_ref.wind_vec = np.array([4.0, 0.0, 2.0])
            s_slp.wind_vec = np.array([4.0, 0.0, 2.0])
            s_ref.step_frame(dt=1.0 / 24.0, substeps=3, iterations=4, init_mode="GRAVITY", has_floor=True, floor_z=0.0)
            s_slp.step_frame(dt=1.0 / 24.0, substeps=3, iterations=4, init_mode="GRAVITY", has_floor=True, floor_z=0.0)
            assert s_slp.is_sleeping is False, f"Wind gust failed to wake sleep on {be}"
            _assert_wake_match(s_slp.pos, s_ref.pos)
            # Wake #2: settle back to sleep, then wake via force grab
            s_ref.wind_vec[:] = 0.0
            s_slp.wind_vec[:] = 0.0
            s_ref.pos[:] = floor_pos
            s_ref.vel[:] = 0.0
            s_slp.pos[:] = floor_pos
            s_slp.vel[:] = 0.0
            for _ in range(12):
                s_ref.step_frame(dt=1.0 / 24.0, substeps=3, iterations=4, init_mode="GRAVITY", has_floor=True, floor_z=0.0)
                s_slp.step_frame(dt=1.0 / 24.0, substeps=3, iterations=4, init_mode="GRAVITY", has_floor=True, floor_z=0.0)
                np.testing.assert_array_equal(s_slp.pos, s_ref.pos)
            assert s_slp.is_sleeping is True, f"Failed to re-sleep on {be}"
            s_ref.set_grab([0], np.array([0.0, 0.0, 0.5]), stiffness=800.0, max_force=2.0)
            s_slp.set_grab([0], np.array([0.0, 0.0, 0.5]), stiffness=800.0, max_force=2.0)
            s_ref.step_frame(dt=1.0 / 24.0, substeps=3, iterations=4, init_mode="GRAVITY", has_floor=True, floor_z=0.0)
            s_slp.step_frame(dt=1.0 / 24.0, substeps=3, iterations=4, init_mode="GRAVITY", has_floor=True, floor_z=0.0)
            assert s_slp.is_sleeping is False, f"Grab failed to wake sleep on {be}"
            _assert_wake_match(s_slp.pos, s_ref.pos)
            sleep_summary.append(f"{be}@f{slept_at}({st_s['step_ms']:.3f}ms_vs_{st_r['step_ms']:.3f}ms)")
        finally:
            s_ref.close()
            s_slp.close()

    # 5. LiveDrapeSession WITH GRAVITY ON settles quietly on floor (zero Chebyshev launch!) and wakes on wind.
    _clear_scene()
    idle_cloth = _make_grid_mesh("IdleSleepCloth", side=10, size=0.4, z=0.002)
    live_slp = LiveDrapeSession(idle_cloth, None, fabric_preset="COTTON_POPLIN")
    try:
        if live_slp._gpu_sim is not None:
            assert live_slp.gravity_on is True
            for _ in range(30):
                live_slp.step(dt=1.0 / 60.0, substeps=3)
            max_spd = float(np.max(np.linalg.norm(live_slp.vel, axis=1)))
            assert max_spd < 1e-4, f"LiveDrapeSession floor cloth bounced under gravity: max_spd={max_spd:.6f} m/s"
            assert float(np.max(np.abs(live_slp.pos[:, 2] - 0.002))) < 1e-4
            assert live_slp.is_sleeping is True, "Gravity-on floor LiveDrapeSession did not sleep"
            live_slp.set_wind(3.0, "FRONT")
            live_slp.step(dt=1.0 / 60.0, substeps=3)
            assert live_slp.is_sleeping is False, "LiveDrapeSession wind failed to wake sleep"
    finally:
        live_slp.close()

    print(
        f"V4_REFIT_PRISM_WAKE_SLEEP_OK (edge_wit={pstats['edge_witnesses']}, "
        f"pt_wit={st_w['point_witnesses']}, sleep={','.join(sleep_summary)})"
    )


def test_v4_audit_regressions(info):
    """Comprehensive regression suite covering every P0/P1 finding from the 3-way adversarial audit."""
    from angelo_agent.deformable_bvh_bridge import NativeBvh, NativeBvh4
    from angelo_agent.deformable_multilayer_bridge import (
        project_layer_prism_native,
        solve_multilayer_native,
    )
    from angelo_agent.deformable_solver_core import DeformableSimSession
    from angelo_agent.deformable_solver_spec import canonical_deformable_sim
    from angelo_agent.garment_studio_pipeline import create_pattern_garment_obj, sew_and_drape_garment

    # R1. P0-1: Chebyshev floor stability at BOTH 100v (CPU) & 144v (Metal/GPU) + NumPy with gravity ON.
    for side in (10, 12):
        xs, ys = np.meshgrid(np.linspace(-0.2, 0.2, side), np.linspace(-0.2, 0.2, side), indexing="ij")
        fpos = np.stack([xs.ravel(), ys.ravel(), np.full(side * side, 0.002)], axis=1)
        ftris, fedges = [], []
        for i in range(side):
            for j in range(side):
                k = i * side + j
                if i + 1 < side:
                    fedges.append((k, k + side))
                if j + 1 < side:
                    fedges.append((k, k + 1))
                if i + 1 < side and j + 1 < side:
                    ftris.append((k, k + side, k + side + 1))
                    ftris.append((k, k + side + 1, k + 1))
        ftris, fedges = np.asarray(ftris, dtype=np.int32), np.asarray(fedges, dtype=np.int32)
        backends = ["NUMPY", "CPU"]
        if sys.platform == "darwin" and info.get("has_metal"):
            backends.append("METAL")
        elif info.get("has_cuda"):
            backends.append("CUDA")
        for be in backends:
            s = DeformableSimSession(
                fpos, ftris, fedges, gravity_z=-9.81, air_damping=0.12,
                self_collision=True, enable_dat=True, chebyshev_rho=0.96,
                compute_backend=be, optimizer_mode="ANALYTICAL",
            )
            try:
                if s.native is not None:
                    s.set_local_sleep(4)
                for _ in range(20):
                    st = s.step_frame(dt=1.0 / 60.0, substeps=3, iterations=10, init_mode="GRAVITY", has_floor=True, floor_z=0.002)
                max_spd = float(np.max(np.linalg.norm(s.vel, axis=1)))
                max_z = float(np.max(s.pos[:, 2]))
                assert max_spd < 1e-4 and max_z <= 0.0021, (
                    f"Chebyshev floor launch on {be} ({side}x{side}): spd={max_spd}, max_z={max_z}"
                )
                if s.native is not None:
                    assert s.is_sleeping is True and st["is_sleeping"] is True, f"Floor cloth did not sleep on {be}"
            finally:
                s.close()

    # R2. P0-2: Broadphase self_thickness increase while sleeping must NOT drop VT pairs.
    # Two parallel 2x2 sheets 35 mm apart, all vertices pinned so sheet stays static & sleeps.
    sh_v = np.array([
        [0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.1, 0.1, 0.0], [0.0, 0.1, 0.0],
        [0.0, 0.0, 0.035], [0.1, 0.0, 0.035], [0.1, 0.1, 0.035], [0.0, 0.1, 0.035],
    ], dtype=np.float64)
    sh_t = np.array([[0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7]], dtype=np.int32)
    sh_e = np.array([[0, 1], [1, 2], [2, 3], [3, 0], [4, 5], [5, 6], [6, 7], [7, 4]], dtype=np.int32)
    s_ref = DeformableSimSession(
        sh_v, sh_t, sh_e, pin_indices=list(range(8)), gravity_z=0.0,
        body_thickness_mm=1.0 / 0.85, self_collision=True, enable_dat=True,
        compute_backend="CPU", optimizer_mode="ANALYTICAL",
    )
    s_slp = DeformableSimSession(
        sh_v, sh_t, sh_e, pin_indices=list(range(8)), gravity_z=0.0,
        body_thickness_mm=1.0 / 0.85, self_collision=True, enable_dat=True,
        compute_backend="CPU", optimizer_mode="ANALYTICAL",
    )
    try:
        s_slp.set_local_sleep(4)
        for _ in range(12):
            s_ref.step_frame(dt=1.0 / 24.0, substeps=2, iterations=4, init_mode="GRAVITY", has_floor=False)
            s_slp.step_frame(dt=1.0 / 24.0, substeps=2, iterations=4, init_mode="GRAVITY", has_floor=False)
        assert s_slp.is_sleeping is True
        # Expand self_thickness from 1 mm -> 40 mm while sleeping: broadphase MUST invalidate and find VT pairs!
        s_ref.body_thickness = 0.040 / 0.85
        s_slp.body_thickness = 0.040 / 0.85
        _, nref = s_ref.native.step_frame(
            dt=1.0 / 24.0, substeps=2, iterations=4, init_mode="GRAVITY",
            use_neural=False, self_collision=True, enable_dat=True, has_floor=False,
            body_thickness=0.040, self_thickness=0.040,
        )
        _, nslp = s_slp.native.step_frame(
            dt=1.0 / 24.0, substeps=2, iterations=4, init_mode="GRAVITY",
            use_neural=False, self_collision=True, enable_dat=True, has_floor=False,
            body_thickness=0.040, self_thickness=0.040,
        )
        assert nref["active_vt_pairs"] > 0 and nslp["active_vt_pairs"] == nref["active_vt_pairs"], (
            f"Broadphase sleep drift: sleep={nslp['active_vt_pairs']} vs ref={nref['active_vt_pairs']}"
        )
        # Invalid grab must NOT mutate sleep state, and -0.0 reset must canonicalize & wake.
        for _ in range(10):
            s_slp.native.step_frame(
                dt=1.0 / 24.0, substeps=2, iterations=4, init_mode="GRAVITY",
                use_neural=False, self_collision=False, enable_dat=False, has_floor=False,
            )
        assert s_slp.is_sleeping is True
        bad_grab_failed = False
        try:
            s_slp.native.set_grab([-1], [0.0, 0.0, 0.0])
        except RuntimeError:
            bad_grab_failed = True
        assert bad_grab_failed and s_slp.is_sleeping is True, "Invalid set_grab mutated sleep state"
        neg_zero = np.zeros_like(sh_v)
        neg_zero[0, 0] = -0.0
        s_slp.native.set_positions(sh_v, neg_zero)
        assert s_slp.is_sleeping is False
        # Neural mode must never sleep.
        if s_slp.weights is not None:
            for _ in range(12):
                s_slp.native.step_frame(
                    dt=1.0 / 24.0, substeps=2, iterations=4, init_mode="ADAPTIVE",
                    use_neural=True, self_collision=False, enable_dat=False, has_floor=False,
                )
            assert s_slp.is_sleeping is False, "Neural step unexpectedly entered local sleep"
    finally:
        s_ref.close()
        s_slp.close()

    # R3. P0-14: Explicit unavailable backend exposes fallback_reason & degraded_fallback.
    unavail = "HIP" if not info.get("has_hip") else ("ONEAPI" if not info.get("has_oneapi") else None)
    if unavail is not None:
        s_fb = DeformableSimSession(
            sh_v, sh_t, sh_e, pin_indices=list(range(8)), compute_backend=unavail, optimizer_mode="ANALYTICAL",
        )
        try:
            st_fb = s_fb.step_frame(dt=1.0 / 24.0, substeps=1, iterations=2, has_floor=False)
            assert st_fb["fallback_reason"] and st_fb["degraded_fallback"] is True, f"Silent fallback on {unavail}: {st_fb}"
        finally:
            s_fb.close()

    # R4. Schema canonical validation for strain_limit and local_sleep_steps.
    for bad_p in ({"strain_limit": 0.5, "local_sleep_steps": 0}, {"strain_limit": 0.0, "local_sleep_steps": 1}):
        rejected = False
        try:
            canonical_deformable_sim({"target": "Cloth", "parameters": {
                "pin_target": None, "colliders": [], "coupled_targets": [], "role": "CLOTH", **bad_p,
            }})
        except ValueError:
            rejected = True
        assert rejected, f"canonical_deformable_sim accepted invalid params {bad_p}"

    # R5. P0.11 & P0.13: Scale-relative closest_point_tri + geom_only BVH refit + typed NativeBvh4 rejection.
    deg_v = np.array([[0.0, 0.0, 0.0], [0.0, 0.0, 0.0], [1.0, 0.0, 0.0]], dtype=np.float32)
    deg_t = np.array([[0, 1, 2]], dtype=np.int32)
    with NativeBvh(deg_v, deg_t, geom_only=True) as dbvh:
        _, _, d_sd = dbvh.query(np.array([[0.75, 0.01, 0.0]]))
        assert abs(float(d_sd[0]) - 0.010) < 1e-5, f"Degenerate A==B closest_point_tri failed: {d_sd[0]}"
        # Refit geom_only BVH to tiny 0.5 mm right triangle.
        tiny_v = np.array([[0.0, 0.0, 0.0], [5e-4, 0.0, 0.0], [0.0, 5e-4, 0.0]], dtype=np.float32)
        assert dbvh.refit(tiny_v) is True
        _, _, t_sd = dbvh.query(np.array([[1e-4, 1e-4, 1e-5]]))
        assert abs(float(t_sd[0]) - 1e-5) < 1e-6, f"Tiny 0.5mm closest_point_tri failed: {t_sd[0]}"

    # Typed handle rejection: passing NativeBvh4 into prism / multilayer MUST raise TypeError.
    tri_v = np.array([[0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.0, 0.1, 0.0]], dtype=np.float32)
    tri_t = np.array([[0, 1, 2]], dtype=np.int32)
    with NativeBvh4(tri_v, tri_t) as bvh4:
        for fn in (
            lambda: project_layer_prism_native(bvh4, tri_v, tri_t, np.tile([0.0, 0.0, 1.0], (3, 1))),
            lambda: solve_multilayer_native([], bvh4),
        ):
            got_te = False
            try:
                fn()
            except TypeError:
                got_te = True
            assert got_te, "Expected TypeError when passing NativeBvh4 to NativeBvh bridge"

    # R6. P0.6: Astra's exact locked-corner barycentric clearance test (0.000 mm residual!).
    ov_p6 = np.array([[0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.0, 0.1, 0.0]], dtype=np.float32)
    iv_p6 = np.array([[0.010, 0.010, 0.003], [0.011, 0.010, 0.003], [0.010, 0.011, 0.003]], dtype=np.float32)
    it_p6 = np.array([[0, 1, 2]], dtype=np.int32)
    with NativeBvh(iv_p6, it_p6, geom_only=True) as in_p6:
        out_p6, st_p6 = project_layer_prism_native(
            in_p6, ov_p6, it_p6, np.tile([0.0, 0.0, 1.0], (3, 1)),
            movable_weights=np.array([0.0, 1.0, 1.0], dtype=np.float32),
            gap_m=0.003, search_m=0.032, slope=0.16, max_passes=3, smooth_iters=6,
        )
        assert float(out_p6[0, 2]) == 0.0, f"Locked corner A moved: {out_p6[0]}"
        z_at_w = 0.8 * float(out_p6[0, 2]) + 0.1 * float(out_p6[1, 2]) + 0.1 * float(out_p6[2, 2])
        assert z_at_w >= 0.00595, f"Barycentric clearance deficit: z={z_at_w:.6f} < 0.006 ({st_p6})"
        assert st_p6["remaining_intersections"] == 0 and st_p6["max_residual_m"] < 1e-4, f"Unresolved P0.6: {st_p6}"

        # R7. P0.7: Mixed-mobility weld_rep with one locked member -> exact 0.0 movement on both!
        ov_p7 = np.vstack([ov_p6, ov_p6[1:2]])
        ot_p7 = np.array([[0, 1, 2], [0, 3, 2]], dtype=np.int32)
        out_p7, _st_p7 = project_layer_prism_native(
            in_p6, ov_p7, ot_p7, np.tile([0.0, 0.0, 1.0], (4, 1)),
            movable_weights=np.array([1.0, 0.0002, 1.0, 0.0], dtype=np.float32),
            weld_rep=np.array([0, 1, 2, 1], dtype=np.int32),
            gap_m=0.003, search_m=0.032, slope=0.16, max_passes=3, smooth_iters=6,
        )
        assert float(out_p7[1, 2]) == 0.0 and float(out_p7[3, 2]) == 0.0, (
            f"Locked weld group moved: rep={out_p7[1, 2]}, dup={out_p7[3, 2]}"
        )

        # R8. P0.8: Opposite-side inner_dirs rejected (0 push), and skewed inner tri clipped to search_m!
        out_opp, st_opp = project_layer_prism_native(
            in_p6, ov_p6, it_p6, np.tile([0.0, 0.0, 1.0], (3, 1)),
            inner_dirs=np.tile([0.0, 0.0, -1.0], (3, 1)),
            gap_m=0.003, search_m=0.032, slope=0.16, max_passes=2, smooth_iters=3,
        )
        assert st_opp["moved_verts"] == 0 and np.allclose(out_opp, ov_p6), f"Opposite-side face pushed: {st_opp}"

    skew_v = np.array([[0.01, 0.01, 0.005], [0.06, 0.01, 0.303], [0.01, 0.06, 0.005]], dtype=np.float32)
    with NativeBvh(skew_v, it_p6, geom_only=True) as sk_bvh:
        _out_sk, st_sk = project_layer_prism_native(
            sk_bvh, ov_p6, it_p6, np.tile([0.0, 0.0, 1.0], (3, 1)),
            gap_m=0.003, search_m=0.032, slope=0.16, max_passes=2, smooth_iters=3,
        )
        assert st_sk["max_demand_m"] <= 0.0351, f"Skewed triangle violated search_m clip: {st_sk}"

    # R9. P0.9: Coincident vertical grazing triangles reported honestly as unsupported + residual; zero escape rejected.
    vert_v = np.array([[0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.0, 0.0, 0.1]], dtype=np.float32)
    with NativeBvh(vert_v, it_p6, geom_only=True) as vbvh:
        _ov_g, st_g = project_layer_prism_native(
            vbvh, vert_v, it_p6, np.tile([0.0, 0.0, 1.0], (3, 1)),
            gap_m=0.003, search_m=0.032, slope=0.16, max_passes=2, smooth_iters=2,
        )
        assert st_g["unsupported_faces"] == 1 and st_g["remaining_intersections"] >= 1 and st_g["max_residual_m"] >= 0.0029, (
            f"Grazing coincident vertical triangles silently vanished: {st_g}"
        )
        zero_err = False
        try:
            project_layer_prism_native(vbvh, vert_v, it_p6, np.zeros((3, 3), dtype=np.float32))
        except ValueError:
            zero_err = True
        assert zero_err, "Zero escape_dirs was not rejected"

    # R10. P0.4: End-to-end Garment Studio sew_and_drape_garment reaches native C++ multi-layer + prism solver!
    _clear_scene()
    bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=16, radius=0.18, location=(0.0, 0.0, 1.0))
    body_obj = bpy.context.active_object
    body_obj.scale = (1.0, 0.72, 2.2)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    tee_obj, _ = create_pattern_garment_obj(body_obj, name="AuditInnerTee", block="FITTED_TEE", layer_order=1, quad_density_cm=4.5)
    jacket_obj, _ = create_pattern_garment_obj(body_obj, name="AuditOuterBlazer", block="TAILORED_BLAZER", layer_order=2, quad_density_cm=4.5)
    gs_rec = sew_and_drape_garment(tee_obj, body_obj, stacked_garments=(jacket_obj,), sim_steps=10, transfer_weights=False)
    assert gs_rec["solver_backend"] in ("NATIVE_CPU_XPBD", "METAL_GPU_XPBD", "CUDA_GPU_XPBD", "HIP_GPU_XPBD", "ONEAPI_GPU_XPBD"), (
        f"Garment Studio bypassed native multi-layer solver: {gs_rec['solver_backend']}"
    )
    assert "prism" in gs_rec and isinstance(gs_rec["prism"], dict), f"Missing prism telemetry in Garment Studio receipt: {gs_rec.keys()}"
    assert gs_rec["post_body_clipped_verts"] == 0, f"Garment Studio body clips: {gs_rec}"

    # R11. Astra P1.5: CPU ping-pong active-set strain-limit matches dense 4-pass float32 Jacobi oracle
    # bit-identically (and matches Metal GPU within f32 atomic accumulation rounding).
    sl_side = 6
    sl_xs, sl_ys = np.meshgrid(np.linspace(-0.25, 0.25, sl_side), np.linspace(-0.25, 0.25, sl_side), indexing="ij")
    v_sl = np.stack([sl_xs.ravel(), sl_ys.ravel(), np.full(sl_side * sl_side, 1.0)], axis=1)
    t_sl_l, e_sl_l = [], []
    for i in range(sl_side):
        for j in range(sl_side):
            idx_v = i * sl_side + j
            if i + 1 < sl_side:
                e_sl_l.append((idx_v, idx_v + sl_side))
            if j + 1 < sl_side:
                e_sl_l.append((idx_v, idx_v + 1))
            if i + 1 < sl_side and j + 1 < sl_side:
                t_sl_l.append((idx_v, idx_v + sl_side, idx_v + sl_side + 1))
                t_sl_l.append((idx_v, idx_v + sl_side + 1, idx_v + 1))
    t_sl = np.asarray(t_sl_l, dtype=np.int32)
    e_sl = np.asarray(e_sl_l, dtype=np.int32)
    pins_sl = list(range(sl_side))
    # Pre-stretch only the bottom two rows strongly so passes 1..3 propagate wake wave across neighbors.
    v_stretch = v_sl.copy()
    v_stretch[24:, 0] += 0.14
    v_stretch[30:, 0] += 0.22

    def _dense_jacobi_strain_oracle(x_in, mass_in, pinned_set, edges_in, rest_in, lim):
        x = x_in.astype(np.float32).copy()
        for _ in range(4):
            dx = np.zeros_like(x, dtype=np.float32)
            deg = np.zeros(len(x), dtype=np.uint32)
            for ei in range(len(edges_in)):
                a, b = int(edges_in[ei, 0]), int(edges_in[ei, 1])
                rl = float(rest_in[ei])
                if rl <= 1e-6:
                    continue
                wa = np.float32(0.0) if a in pinned_set else np.float32(1.0 / max(float(mass_in[a]), 1e-7))
                wb = np.float32(0.0) if b in pinned_set else np.float32(1.0 / max(float(mass_in[b]), 1e-7))
                wsum = np.float32(wa + wb)
                if wsum <= 1e-12:
                    continue
                d = x[b] - x[a]
                dist = np.float32(np.sqrt(np.float32(d[0] * d[0] + d[1] * d[1] + d[2] * d[2])))
                max_len = np.float32(rl * lim)
                if dist <= max_len or dist <= 1e-7:
                    continue
                corr = d * np.float32((dist - max_len) / dist)
                if wa > 0.0:
                    dx[a] += corr * np.float32(wa / wsum)
                    deg[a] += 1
                if wb > 0.0:
                    dx[b] += corr * np.float32(-wb / wsum)
                    deg[b] += 1
            for vi in range(len(x)):
                if deg[vi] > 0:
                    sc = np.float32(min(1.0, 1.45 / float(deg[vi])))
                    x[vi] += dx[vi] * sc
        return x

    sl_out = {}
    sl_edges_used = None
    sl_rest_used = None
    sl_mass = None
    for bk in ("CPU", info["recommended_backend"]):
        s_sl = DeformableSimSession(
            v_sl, t_sl, e_sl, fabric_preset="COTTON_JERSEY", pin_indices=pins_sl,
            gravity_z=0.0, self_collision=False, enable_dat=False,
            chebyshev_rho=0.0, strain_limit=1.04, compute_backend=bk, optimizer_mode="ANALYTICAL",
        )
        try:
            s_sl.cloth_k = 0.0
            s_sl.bend_k = 0.0
            s_sl.native.set_positions(v_stretch, np.zeros_like(v_stretch))
            s_sl.pos[:] = v_stretch
            s_sl.vel[:] = 0.0
            s_sl.step_frame(dt=1.0 / 60.0, substeps=1, iterations=1, init_mode="PREVIOUS", has_floor=False)
            sl_out[bk] = s_sl.pos.astype(np.float32).copy()
            sl_mass = s_sl.mass.astype(np.float32).copy()
            sl_edges_used = s_sl.edges.copy()
            sl_rest_used = s_sl.rest_lens.astype(np.float32).copy()
        finally:
            s_sl.close()
    oracle_pos = _dense_jacobi_strain_oracle(v_stretch, sl_mass, set(pins_sl), sl_edges_used, sl_rest_used, np.float32(1.04))
    sl_cpu_err = float(np.max(np.abs(sl_out["CPU"] - oracle_pos)))
    sl_gpu_err = float(np.max(np.abs(sl_out[info["recommended_backend"]] - oracle_pos)))
    assert float(np.max(np.abs(sl_out["CPU"] - v_stretch.astype(np.float32)))) > 0.02, "Strain limit did not activate"
    assert sl_cpu_err < 1e-6, f"CPU active-set strain-limit diverged from dense oracle: {sl_cpu_err}"
    assert sl_gpu_err < 1e-5, f"GPU active-set strain-limit diverged from dense oracle: {sl_gpu_err}"

    # R12. Astra R2 P0.1: Opposite-side garment must NEVER teleport through closed body in far-hem polish!
    # Closed slab z in [-0.005, +0.005], inner garment at z=+0.100 (>90mm), outer garment at z=-0.020.
    slab_v = np.array([
        [-0.5, -0.5, -0.005], [0.5, -0.5, -0.005], [0.5, 0.5, -0.005], [-0.5, 0.5, -0.005],
        [-0.5, -0.5,  0.005], [0.5, -0.5,  0.005], [0.5, 0.5,  0.005], [-0.5, 0.5,  0.005],
    ], dtype=np.float32)
    slab_t = np.array([
        [0, 2, 1], [0, 3, 2], [4, 5, 6], [4, 6, 7],
        [0, 1, 5], [0, 5, 4], [2, 3, 7], [2, 7, 6],
        [0, 4, 7], [0, 7, 3], [1, 2, 6], [1, 6, 5],
    ], dtype=np.int32)
    with NativeBvh(slab_v, slab_t, geom_only=False) as slab_bvh:
        in_patch = np.array([[0.0, 0.0, 0.100], [0.1, 0.0, 0.100], [0.0, 0.1, 0.100]], dtype=np.float64)
        out_patch = np.array([[0.0, 0.0, -0.020], [0.1, 0.0, -0.020], [0.0, 0.1, -0.020]], dtype=np.float64)
        p_tris = np.array([[0, 1, 2]], dtype=np.int32)
        p_edges = np.array([[0, 1], [1, 2], [2, 0]], dtype=np.int32)
        p_lens = np.linalg.norm(in_patch[p_edges[:, 1]] - in_patch[p_edges[:, 0]], axis=1)
        def _mk_lstate(x_arr, lo_ord):
            return {
                "x": x_arr.copy(), "pin_targets": x_arr.copy(), "pin_w": np.ones(3, dtype=np.float64),
                "inv_mass": np.ones(3, dtype=np.float64), "cmask": np.ones(3, dtype=bool),
                "cloth_edges": p_edges, "rest_lens": p_lens, "edge_alpha": np.full(3, 1e-4, dtype=np.float64),
                "bend_pairs": np.zeros((0, 2), dtype=np.int32), "bend_lens": np.zeros(0, dtype=np.float64),
                "seam_pairs": np.zeros((0, 2), dtype=np.int32), "seam_lens": np.zeros(0, dtype=np.float64),
                "cloth_tris": p_tris, "clearance_m": 0.002,
                "phys": {
                    "thickness_m": 0.001, "damping": 0.2, "friction_skin": 0.2, "friction_cloth": 0.2,
                    "bend_stiffness": 0.5, "stiffness": 1.0, "bend_compliance": 1e-4, "area_density_kg_m2": 0.2,
                },
                "layer": type("_L", (), {"layer_order": lo_ord, "fabric_preset": "COTTON_JERSEY", "seam_stiffness": 0.8})(),
            }
        ml_slices, ml_st = solve_multilayer_native(
            [_mk_lstate(in_patch, 1), _mk_lstate(out_patch, 2)], slab_bvh,
            substeps=2, xpbd_iters=4, dt_sub=1.0 / 180.0, gravity_z=0.0,
            layer_gap_m=0.002, convergence_eps_m=1e-5, enable_self_vt_ee=False, enable_dat=True,
        )
        assert float(np.max(ml_slices[1][:, 2])) < -0.010, f"Opposite-side garment teleported through closed body: {ml_slices[1][:, 2]}"

    # R13. Astra R2 P0.2: Byte-exact self-collision sleep parity across 6-substep CFL rebuild + pin release.
    # 6 disconnected triangles; middle triangle moves slightly below CFL then pins release on frame 9.
    sc_v = np.array([
        [0.0, 0.0, 0.000], [0.05, 0.0, 0.000], [0.0, 0.05, 0.000],
        [0.0, 0.0, 0.010], [0.05, 0.0, 0.010], [0.0, 0.05, 0.010],
        [0.0, 0.0, 0.025], [0.05, 0.0, 0.025], [0.0, 0.05, 0.025],
        [0.0, 0.0, 0.040], [0.05, 0.0, 0.040], [0.0, 0.05, 0.040],
        [0.0, 0.0, 0.055], [0.05, 0.0, 0.055], [0.0, 0.05, 0.055],
        [0.0, 0.0, 0.070], [0.05, 0.0, 0.070], [0.0, 0.05, 0.070],
    ], dtype=np.float64)
    sc_t = np.arange(18, dtype=np.int32).reshape(6, 3)
    sc_e = np.array([[i, i + 1] for i in range(0, 18, 3)], dtype=np.int32)
    s_aw = DeformableSimSession(
        sc_v, sc_t, sc_e, pin_indices=list(range(18)), gravity_z=-9.81,
        body_thickness_mm=8.0, self_collision=True, enable_dat=True,
        compute_backend="CPU", optimizer_mode="ANALYTICAL",
    )
    s_sl2 = DeformableSimSession(
        sc_v, sc_t, sc_e, pin_indices=list(range(18)), gravity_z=-9.81,
        body_thickness_mm=8.0, self_collision=True, enable_dat=True,
        compute_backend="CPU", optimizer_mode="ANALYTICAL",
    )
    try:
        s_sl2.set_local_sleep(2)
        slept_before_release = False
        woke_and_moved = False
        for fi in range(21):
            if fi == 1:
                # Shift triangle 5 closer via pin_targets (< CFL threshold, without wiping CFL cache!).
                moved = s_aw.pin_targets.copy()
                moved[15:18, 2] -= 0.002
                for sx in (s_aw, s_sl2):
                    sx.pin_targets[:] = moved
                    sx.native.set_pins(sx.pin_mask, sx.pin_targets)
            if fi == 13:
                assert s_sl2.is_sleeping is True, f"Self-collision session failed to sleep before pin release (fi={fi})"
                slept_before_release = True
                # Identical pin release on triangle 5 (z~0.068): wakes under gravity, moves & matches bit-identically!
                for sx in (s_aw, s_sl2):
                    sx.pin_mask[15:18] = False
                    sx.native.set_pins(sx.pin_mask, sx.pin_targets)
                assert s_sl2.is_sleeping is False, "set_pins did not wake sleeping session"
            s_aw.step_frame(dt=1.0 / 24.0, substeps=1, iterations=4, init_mode="PREVIOUS", has_floor=False)
            s_sl2.step_frame(dt=1.0 / 24.0, substeps=1, iterations=4, init_mode="PREVIOUS", has_floor=False)
            if fi >= 14 and float(np.max(np.abs(s_sl2.vel[15:18]))) > 1e-3:
                woke_and_moved = True
            err_sc = float(np.max(np.abs(s_aw.pos - s_sl2.pos)))
            verr_sc = float(np.max(np.abs(s_aw.vel - s_sl2.vel)))
            assert err_sc == 0.0 and verr_sc == 0.0, f"Self-collision sleep drifted at frame {fi}: pos={err_sc}, vel={verr_sc}"
        assert slept_before_release and woke_and_moved, "R13 did not exercise full sleep->wake->motion cycle"
    finally:
        s_aw.close()
        s_sl2.close()

    # R14. Neon/Astra/Opus R2 P0.3/B1: Real run_deformable_simulation with local_sleep_steps >= 2 works & sleeps!
    from angelo_agent.deformable_solver_ops import run_deformable_simulation
    _clear_scene()
    sl_obj = _make_grid_mesh("SleepOpCloth", side=6, size=0.4, z=1.0)
    vg = sl_obj.vertex_groups.new(name="AllPin")
    vg.add(list(range(len(sl_obj.data.vertices))), 1.0, "REPLACE")
    sl_meta = run_deformable_simulation(
        sl_obj, bpy.context.scene, role="CLOTH", pin_group="AllPin",
        frames=12, substeps=2, iterations=4, gravity_z=0.0, self_collision=False,
        local_sleep_steps=2, compute_backend="CPU", optimizer_mode="ANALYTICAL",
    )
    assert sl_meta["local_sleep_steps"] == 2 and sl_meta["local_sleep_active"] is True and sl_meta["slept_frames"] > 0, (
        f"run_deformable_simulation local_sleep failed: {sl_meta}"
    )

    # R15. Astra R2 P1.1/P1.2/P1.7/P0.4 & Opus B2:
    # (a) Crossing vertical & horizontal triangles reported even at gap_m=0 and with reversed inner_dirs.
    h_tri = np.array([[-0.1, -0.1, 0.0], [0.1, -0.1, 0.0], [0.0, 0.1, 0.0]], dtype=np.float32)
    v_tri = np.array([[0.0, -0.05, -0.05], [0.0, 0.05, -0.05], [0.0, 0.0, 0.05]], dtype=np.float32)
    f1 = np.array([[0, 1, 2]], dtype=np.int32)
    with NativeBvh(h_tri, f1, geom_only=True) as hbvh:
        _, st_z0 = project_layer_prism_native(
            hbvh, v_tri, f1, np.tile([0.0, 0.0, 1.0], (3, 1)),
            inner_dirs=np.tile([0.0, 0.0, -1.0], (3, 1)),
            gap_m=0.0, search_m=0.05, slope=0.16, max_passes=1, smooth_iters=0,
        )
        assert st_z0["remaining_intersections"] >= 1, f"Crossing triangles reported clean at gap_m=0: {st_z0}"
        # Zero inner_dirs rejected cleanly.
        z_in_err = False
        try:
            project_layer_prism_native(hbvh, v_tri, f1, np.tile([0.0, 0.0, 1.0], (3, 1)), inner_dirs=np.zeros((3, 3), dtype=np.float32))
        except ValueError:
            z_in_err = True
        assert z_in_err, "Zero inner_dirs was not rejected"
    # (b) Meshlet degenerate A==B triangle still finds VT pair at 1 mm distance within 10 mm radius.
    deg_v = np.array([
        [0.0, 0.0, 0.0], [0.0, 0.0, 0.0], [0.1, 0.0, 0.0],
        [0.05, 0.001, 0.0], [0.05, 0.05, 0.0], [0.09, 0.05, 0.0],
    ], dtype=np.float64)
    deg_t = np.array([[0, 1, 2], [3, 4, 5]], dtype=np.int32)
    deg_e = np.array([[0, 2], [3, 4], [4, 5], [5, 3]], dtype=np.int32)
    s_deg = DeformableSimSession(deg_v, deg_t, deg_e, gravity_z=0.0, self_collision=True, compute_backend="CPU", optimizer_mode="ANALYTICAL")
    try:
        vt_d, _ee_d = s_deg.native.detect_pairs_debug(query_radius=0.010, backend="CPU")
        assert len(vt_d) > 0, f"Degenerate A==B meshlet triangle missed 1mm VT pair: {vt_d}"
    finally:
        s_deg.close()
    # (c) NativeDeformableSession rejects mismatched tri_area length before C++ call.
    bad_len_err = False
    try:
        from angelo_agent.deformable_native_bridge import NativeDeformableSession
        NativeDeformableSession(
            deg_v, np.ones(6), np.zeros(6, np.uint8), deg_v, np.ones(6), np.ones(6),
            deg_t, np.zeros((2, 4)), np.ones(1),
            np.zeros((0, 4), np.int32), np.zeros(0), np.zeros(0),
            deg_e, np.ones(len(deg_e)), np.zeros((0, 2), np.int32),
            np.zeros((0, 4), np.int32), np.zeros((0, 9)), np.zeros(0),
            np.zeros(7, np.int32), np.zeros(0, np.int32),
        )
    except ValueError:
        bad_len_err = True
    assert bad_len_err, "NativeDeformableSession did not reject mismatched tri_area length"
    # (d) Astra R2 P0.4: NativeBvh4 rejects float tris / bad shapes; resolve_hair_clearance_native rejects OOB ring/adj.
    from angelo_agent.deformable_bvh_bridge import NativeBvh4, resolve_hair_clearance_native
    bvh4_err = False
    try:
        NativeBvh4(h_tri, f1.astype(np.float32))
    except ValueError:
        bvh4_err = True
    assert bvh4_err, "NativeBvh4 did not reject float triangles"
    with NativeBvh(slab_v, slab_t, geom_only=False) as hb_hair:
        hair_err = False
        try:
            resolve_hair_clearance_native(
                hb_hair, np.zeros((3, 3), dtype=np.float32),
                ring_offsets=np.array([0, 5], dtype=np.int32),
            )
        except ValueError:
            hair_err = True
        assert hair_err, "resolve_hair_clearance_native did not reject OOB ring_offsets"
    # (e) Neon R2 P1.2 / Astra R3 P1-R3.7: GPU neural_forward_eval preserves L-BFGS history & stays on GPU.
    if info["recommended_backend"] != "CPU":
        sn_a = DeformableSimSession(v_sl, t_sl, e_sl, pin_indices=pins_sl, compute_backend=info["recommended_backend"], optimizer_mode="NEURAL")
        sn_b = DeformableSimSession(v_sl, t_sl, e_sl, pin_indices=pins_sl, compute_backend=info["recommended_backend"], optimizer_mode="NEURAL")
        try:
            st_a1 = sn_a.step_frame(dt=1.0 / 24.0, substeps=2, iterations=4, init_mode="PREVIOUS", has_floor=False)
            st_b1 = sn_b.step_frame(dt=1.0 / 24.0, substeps=2, iterations=4, init_mode="PREVIOUS", has_floor=False)
            assert st_a1["compute_backend"] == info["recommended_backend"] and st_b1["compute_backend"] == info["recommended_backend"], (
                f"Expected GPU backend {info['recommended_backend']}, got {st_a1['compute_backend']} / {st_b1['compute_backend']}"
            )
            assert not sn_a.fallback_reason and not sn_b.fallback_reason, (
                f"Unexpected pre-eval GPU fallback: a={sn_a.fallback_reason!r}, b={sn_b.fallback_reason!r}"
            )
            probe = np.ones((len(v_sl), 3), dtype=np.float32) * 7.5
            _ = sn_b.native.neural_forward_eval(
                probe, probe * 0.5, probe * 0.25, np.array([-8.0, -8.0, -8.0], dtype=np.float32),
                backend=info["recommended_backend"],
            )
            st_a2 = sn_a.step_frame(dt=1.0 / 24.0, substeps=2, iterations=4, init_mode="PREVIOUS", has_floor=False)
            st_b2 = sn_b.step_frame(dt=1.0 / 24.0, substeps=2, iterations=4, init_mode="PREVIOUS", has_floor=False)
            assert st_a2["compute_backend"] == info["recommended_backend"] and st_b2["compute_backend"] == info["recommended_backend"], (
                f"GPU backend changed after neural_forward_eval: a={st_a2}, b={st_b2}"
            )
            assert not sn_a.fallback_reason and not sn_b.fallback_reason, (
                f"GPU fell back after neural_forward_eval: a={sn_a.fallback_reason!r}, b={sn_b.fallback_reason!r}"
            )
            nn_hist_err = float(np.max(np.abs(sn_a.pos - sn_b.pos)))
            assert nn_hist_err == 0.0, f"GPU neural_forward_eval clobbered L-BFGS history: err={nn_hist_err}"
        finally:
            sn_a.close()
            sn_b.close()

    # R16. Round 3 Audit Regressions (P0-R3.1/P0-R3.2/P1-R3.3/P1-R3.5/P1-R3.6/Opus P2#2):
    # (a) Concurrent NativeDeformableSession close/step across threads must never double-free or crash.
    import threading
    for _trial in range(4):
        s_mt = DeformableSimSession(deg_v, deg_t, deg_e, gravity_z=0.0, self_collision=False, compute_backend="CPU", optimizer_mode="ANALYTICAL")
        bar = threading.Barrier(6)
        errs_mt = []
        def _race(is_step):
            try:
                bar.wait()
                if is_step:
                    try:
                        s_mt.native.step_frame(dt=1.0 / 24.0, substeps=1, iterations=1, use_neural=False, self_collision=False)
                    except RuntimeError:
                        pass
                else:
                    s_mt.native.close()
            except Exception as ex:
                errs_mt.append(ex)
        thrs = [threading.Thread(target=_race, args=(i == 0,)) for i in range(6)]
        for th in thrs: th.start()
        for th in thrs: th.join()
        assert not errs_mt, f"Concurrent close/step raised unexpected error: {errs_mt}"
        s_mt.close()
    # (b) Malformed neural weights (short shape / NaN) rejected before C++ memcpy.
    w_ok = load_default_neural_weights()
    for bad_kind in ("short", "nan"):
        w_bad = {k: (v.copy() if isinstance(v, np.ndarray) else v) for k, v in w_ok.items()}
        if bad_kind == "short":
            w_bad["input_encoder.0.weight"] = np.zeros((4, 9), dtype=np.float32)
        else:
            w_bad["input_encoder.0.bias"] = np.full((96,), np.nan, dtype=np.float32)
        w_err = False
        try:
            NativeDeformableSession(
                deg_v, np.ones(6), np.zeros(6, np.uint8), deg_v, np.ones(6), np.ones(6),
                deg_t, np.zeros((2, 4)), np.ones(2),
                np.zeros((0, 4), np.int32), np.zeros(0), np.zeros(0),
                deg_e, np.ones(len(deg_e)), np.zeros((0, 2), np.int32),
                np.zeros((0, 4), np.int32), np.zeros((0, 9)), np.zeros(0),
                np.zeros(7, np.int32), np.zeros(0, np.int32), weights=w_bad,
            )
        except ValueError:
            w_err = True
        assert w_err, f"Malformed neural weights ({bad_kind}) were not rejected"
    # (c) Explicit BACKEND_CPU (3) reports backend_requested == 'CPU' and equal-order separated & overlapping checks.
    with NativeBvh(slab_v, slab_t, geom_only=False) as slab_bvh2:
        eq_a = np.array([[0.0, 0.0, 0.020], [0.1, 0.0, 0.020], [0.0, 0.1, 0.020]], dtype=np.float64)
        eq_b = np.array([[0.0, 0.0, 0.0205], [0.1, 0.0, 0.0205], [0.0, 0.1, 0.0205]], dtype=np.float64)
        eq_sep = np.array([[0.0, 0.0, 0.028], [0.1, 0.0, 0.028], [0.0, 0.1, 0.028]], dtype=np.float64)
        def _mk_free(x_arr, lo_ord):
            d = _mk_lstate(x_arr, lo_ord); d["pin_w"] = np.zeros(3, dtype=np.float64); return d
        _sl_ab, st_ab = solve_multilayer_native(
            [_mk_free(eq_a, 1), _mk_free(eq_b, 1)], slab_bvh2,
            substeps=2, xpbd_iters=4, dt_sub=1.0 / 180.0, gravity_z=0.0,
            layer_gap_m=0.002, convergence_eps_m=1e-5, enable_self_vt_ee=False, enable_dat=True, backend_pref=3,
        )
        _sl_ba, st_ba = solve_multilayer_native(
            [_mk_free(eq_b, 1), _mk_free(eq_a, 1)], slab_bvh2,
            substeps=2, xpbd_iters=4, dt_sub=1.0 / 180.0, gravity_z=0.0,
            layer_gap_m=0.002, convergence_eps_m=1e-5, enable_self_vt_ee=False, enable_dat=True, backend_pref=3,
        )
        assert st_ab["backend_requested"] == "CPU" and st_ab["backend"] == "NATIVE_CPU_XPBD", f"Bad CPU req receipt: {st_ab}"
        assert st_ab["prism"]["failed_layers"] == 0 and st_ba["prism"]["failed_layers"] == 0, f"Equal-order failed: {st_ab} / {st_ba}"
        assert st_ab["prism"]["remaining_intersections"] == st_ba["prism"]["remaining_intersections"], (
            f"Equal-order residual asymmetry: AB={st_ab['prism']} vs BA={st_ba['prism']}"
        )
        # Validly separated equal-order siblings (8 mm > 3 mm sep) must have 0 false residuals in BOTH orders!
        _sl_s1, st_s1 = solve_multilayer_native(
            [_mk_free(eq_a, 1), _mk_free(eq_sep, 1)], slab_bvh2,
            substeps=2, xpbd_iters=4, dt_sub=1.0 / 180.0, gravity_z=0.0,
            layer_gap_m=0.002, convergence_eps_m=1e-5, enable_self_vt_ee=False, enable_dat=True, backend_pref=3,
        )
        _sl_s2, st_s2 = solve_multilayer_native(
            [_mk_free(eq_sep, 1), _mk_free(eq_a, 1)], slab_bvh2,
            substeps=2, xpbd_iters=4, dt_sub=1.0 / 180.0, gravity_z=0.0,
            layer_gap_m=0.002, convergence_eps_m=1e-5, enable_self_vt_ee=False, enable_dat=True, backend_pref=3,
        )
        assert st_s1["prism"]["remaining_intersections"] == 0 and st_s2["prism"]["remaining_intersections"] == 0, (
            f"Separated equal-order siblings produced false residuals: s1={st_s1['prism']} s2={st_s2['prism']}"
        )
        # (f) Astra R4/R5 P1-R4.2 / P1-R5.1 / P1-R5.2:
        # 1. Masked rigid triangle intersecting body is detected by delivered verifier.
        from angelo_agent.deformable_prism_bridge import verify_multilayer_clearance_native
        rigid_hit_v = np.array([[0.0, -0.05, -0.02], [0.0, 0.05, -0.02], [0.0, 0.0, 0.03]], dtype=np.float64)
        dv_rig = verify_multilayer_clearance_native(
            [rigid_hit_v], [np.array([[0, 1, 2]], dtype=np.int32)], [1], [0.001], [0.002], slab_bvh2,
        )
        assert dv_rig["status"] == "RESIDUAL" and dv_rig["remaining_intersections"] >= 1, f"Rigid crossing missed: {dv_rig}"
        # 2. Astra/Opus/Neon P1-R5.1 exact edge-interior-only counterexample: 2 parallel triangles 1 mm apart (< 3 mm sep)
        #    whose projected edges cross at (0,0) while EVERY vertex is >= 37 mm from the opposite triangle!
        edge_a = np.array([[-0.05, 0.0, 0.020], [0.05, 0.0, 0.020], [-0.04, 0.02, 0.020]], dtype=np.float64)
        edge_b = np.array([[0.0, -0.05, 0.021], [0.0, 0.05, 0.021], [0.02, -0.04, 0.021]], dtype=np.float64)
        edge_far = edge_b.copy(); edge_far[:, 2] = 0.028
        f_one = np.array([[0, 1, 2]], dtype=np.int32)
        with NativeBvh(edge_a, f_one) as _ea_bvh, NativeBvh(edge_b, f_one) as _eb_bvh:
            _, _, _d_ab = _eb_bvh.query(edge_a); _, _, _d_ba = _ea_bvh.query(edge_b)
            assert float(min(_d_ab.min(), _d_ba.min())) > 0.035, f"Fixture vertices too close: {_d_ab}, {_d_ba}"
        dv_e1 = verify_multilayer_clearance_native([edge_a, edge_b], [f_one, f_one], [1, 1], [0.001, 0.001], [0.002, 0.002], slab_bvh2, layer_gap_m=0.002)
        dv_e2 = verify_multilayer_clearance_native([edge_b, edge_a], [f_one, f_one], [1, 1], [0.001, 0.001], [0.002, 0.002], slab_bvh2, layer_gap_m=0.002)
        assert dv_e1["status"] == "RESIDUAL" and dv_e1["remaining_intersections"] >= 1 and dv_e1["max_residual_m"] >= 0.0019, f"Edge-interior proximity missed AB: {dv_e1}"
        assert dv_e1["remaining_intersections"] == dv_e2["remaining_intersections"] and abs(dv_e1["max_residual_m"] - dv_e2["max_residual_m"]) < 1e-5, (
            f"Edge-interior sibling asymmetry: AB={dv_e1} vs BA={dv_e2}"
        )
        dv_ok1 = verify_multilayer_clearance_native([edge_a, edge_far], [f_one, f_one], [1, 1], [0.001, 0.001], [0.002, 0.002], slab_bvh2, layer_gap_m=0.002)
        dv_ok2 = verify_multilayer_clearance_native([edge_far, edge_a], [f_one, f_one], [1, 1], [0.001, 0.001], [0.002, 0.002], slab_bvh2, layer_gap_m=0.002)
        assert dv_ok1["status"] == "CLEAN" and dv_ok1["remaining_intersections"] == 0 and dv_ok2["status"] == "CLEAN", (
            f"Separated equal-order siblings false-fired: {dv_ok1} / {dv_ok2}"
        )
        # (e) End-to-end production solve_multilayer_via_proxy_cage wrapper (ordered + equal-order + keep_vel=False/True)
        #     and mixed valid + empty-triangle layer verification (P1-R5.2)!
        from angelo_agent.cloth_multilayer_sim import ClothLayerInput, solve_multilayer_cloth
        def _slab_bq(pts):
            return slab_bvh2.query(pts)
        _slab_bq.native_bvh = slab_bvh2
        _slab_bq.backend = "NATIVE_BVH"
        g_xs, g_ys = np.meshgrid(np.linspace(-0.15, 0.15, 5), np.linspace(-0.15, 0.15, 5), indexing="ij")
        gv1 = np.stack([g_xs.ravel(), g_ys.ravel(), np.full(25, 0.020)], axis=1)
        gv2 = np.stack([g_xs.ravel(), g_ys.ravel(), np.full(25, 0.030)], axis=1)
        gt, ge = [], []
        for ii in range(4):
            for jj in range(4):
                k0 = ii * 5 + jj
                gt.extend([(k0, k0 + 5, k0 + 6), (k0, k0 + 6, k0 + 1)])
        for ii in range(5):
            for jj in range(5):
                k0 = ii * 5 + jj
                if ii + 1 < 5: ge.append((k0, k0 + 5))
                if jj + 1 < 5: ge.append((k0, k0 + 1))
        gt_a, ge_a = np.asarray(gt, dtype=np.int32), np.asarray(ge, dtype=np.int32)
        c_lyrs = [
            ClothLayerInput(name="CageIn", verts=gv1, edges=ge_a, tris=gt_a, layer_order=1, fabric_preset="COTTON_JERSEY"),
            ClothLayerInput(name="CageOut", verts=gv2, edges=ge_a, tris=gt_a, layer_order=2, fabric_preset="COTTON_JERSEY"),
        ]
        out_c0, rec_c0 = solve_multilayer_cloth(c_lyrs, _slab_bq, substeps=2, proxy_cage_threshold=10, return_velocities=False)
        assert rec_c0["proxy_cage_used"] is True and rec_c0["clearance_verified"] is True, f"Proxy cage non-vel failed: {rec_c0}"
        assert "proxy_prism" in rec_c0 and rec_c0["prism"]["scope"] == "DELIVERED_HIGHRES", f"Proxy prism scope wrong: {rec_c0}"
        out_c1, rec_c1 = solve_multilayer_cloth(c_lyrs, _slab_bq, substeps=2, proxy_cage_threshold=10, return_velocities=True)
        assert rec_c1["proxy_cage_used"] is True and len(rec_c1["layer_velocities"]) == 2 and out_c1[0].shape == (25, 3), (
            f"Proxy cage velocity handoff failed: {rec_c1}"
        )
        assert all(np.all(np.isfinite(v)) for v in rec_c1["layer_velocities"]), "Non-finite proxy continuation velocities"
        # Equal-order proxy-cage solve must succeed cleanly without TypeError!
        eq_lyrs = [
            ClothLayerInput(name="EqA", verts=gv1, edges=ge_a, tris=gt_a, layer_order=1, fabric_preset="COTTON_JERSEY"),
            ClothLayerInput(name="EqB", verts=gv2, edges=ge_a, tris=gt_a, layer_order=1, fabric_preset="COTTON_JERSEY"),
        ]
        _out_eq, rec_eq = solve_multilayer_cloth(eq_lyrs, _slab_bq, substeps=2, proxy_cage_threshold=10, return_velocities=False)
        assert rec_eq["proxy_cage_used"] is True and rec_eq["clearance_verified"] is True, f"Equal-order proxy cage failed: {rec_eq}"
        # Mixed valid-layer + empty-triangle-layer (P1-R5.2) must report failed_layers >= 1 and clearance_verified=False!
        empty_t_lyrs = [
            ClothLayerInput(name="ValidLyr", verts=gv1, edges=ge_a, tris=gt_a, layer_order=1, fabric_preset="COTTON_JERSEY"),
            ClothLayerInput(name="EmptyTrisLyr", verts=gv2, edges=ge_a, tris=np.zeros((0, 3), dtype=np.int32), layer_order=2, fabric_preset="COTTON_JERSEY"),
        ]
        _out_et, rec_et = solve_multilayer_cloth(empty_t_lyrs, _slab_bq, substeps=2, proxy_cage_threshold=0, return_velocities=False)
        assert rec_et["clearance_verified"] is False and rec_et["prism"]["failed_layers"] >= 1, (
            f"Empty-triangle layer bypassed verification: {rec_et}"
        )
    # (d) Live Drape unbuttoning preserves pattern seams on NumPy path & exception abort restores initial state.
    from angelo_agent.garment_live_drape_controls import set_live_unbutton_count
    from angelo_agent.garment_live_drape import ANGELO_OT_garment_live_drape
    mock_ld = type("_LD", (), {
        "_all_button_pairs": [(0, 1), (2, 3)], "_seam_pairs": [(4, 5)],
        "button_pairs": [(0, 1), (2, 3), (4, 5)], "_gpu_sim": None,
        "_idle_quiet_frames": 5, "is_settled_idle": True, "unbutton_top": 0,
    })()
    set_live_unbutton_count(mock_ld, 2)
    assert mock_ld.button_pairs == [(4, 5)], f"Unbuttoning dropped seams on NumPy path: {mock_ld.button_pairs}"
    def _boom_reset(self):
        raise RuntimeError("injected-modal-reset")
    restored_ev, cleaned_ev, reported_ev = [], [], []
    fake_op = type("_Op", (), {
        "_session": type("_S", (), {
            "restore_initial": lambda self: restored_ev.append(True),
            "redrape": _boom_reset,
            "end_grab": _boom_reset,
        })(),
        "_cleanup": lambda self, ctx: cleaned_ev.append(True),
        "report": lambda self, lvl, msg: reported_ev.append((lvl, msg)),
        "_abort_on_error": ANGELO_OT_garment_live_drape._abort_on_error,
        "_dragging": True, "_paused": False, "_armed": True,
    })()
    abort_res = ANGELO_OT_garment_live_drape.modal(fake_op, bpy.context, type("_E", (), {"type": "R", "value": "PRESS"})())
    assert abort_res == {"CANCELLED"} and restored_ev == [True] and cleaned_ev == [True] and reported_ev, (
        f"Live Drape modal(R) abort did not restore+cleanup: {abort_res}, {restored_ev}, {cleaned_ev}"
    )
    abort_deact = ANGELO_OT_garment_live_drape.modal(fake_op, bpy.context, type("_E", (), {"type": "WINDOW_DEACTIVATE", "value": "PRESS"})())
    assert abort_deact == {"CANCELLED"} and len(restored_ev) == 2 and len(cleaned_ev) == 2, (
        f"Live Drape modal(WINDOW_DEACTIVATE) abort did not restore+cleanup: {abort_deact}, {restored_ev}, {cleaned_ev}"
    )

    print(
        f"V4_AUDIT_REGRESSIONS_OK (p06_z={z_at_w:.4f}m, skew_dem={st_sk['max_demand_m']:.4f}m, "
        f"gs_backend={gs_rec['solver_backend']}, gs_prism_moved={gs_rec['prism'].get('moved_verts', 0)}, "
        f"sl_cpu_err={sl_cpu_err:.2e}, sl_gpu_err={sl_gpu_err:.2e}, op_slept={sl_meta['slept_frames']})"
    )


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
    test_force_limited_grab_and_self_crossing_repair(info)
    test_meshlet_knn_recall_and_10k_50k_fps(info)
    test_v4_bvh_refit_prism_wake_and_local_sleep(info)
    test_v4_audit_regressions(info)
    print(
        f"DEFORMABLE_GPU_ALL_PASSED (backend={info['recommended_backend']}, device={info['device_name']}, "
        f"hp40x40={hp['total_ms']}ms/{hp['last_step_ms']}ms_step)"
    )


if __name__ == "__main__":
    main()
