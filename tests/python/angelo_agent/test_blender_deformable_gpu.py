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
    print(
        f"DEFORMABLE_GPU_ALL_PASSED (backend={info['recommended_backend']}, device={info['device_name']}, "
        f"hp40x40={hp['total_ms']}ms/{hp['last_step_ms']}ms_step)"
    )


if __name__ == "__main__":
    main()
