# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Headless Blender 5.3.1 E2E Suite for Angelo v4.0.0 Mars-Shot Pillars.

Exercises real ``bpy``, ``bmesh``, ``mathutils``, live ``bf_intern_angelo_deformable``
native C++/GPU BVH & XPBD cloth solver, and real glTF 2.0 ``.glb`` export/rebuild:

1. MARS-07 (FORGE-JIT) + MARS-05 (ZERO-COPY) + MARS-15 (BIFROST-IPC):
   - Multi-object APVM-Lite script compiling all 7 native mesh kernels
     (gear, lathe, arch, tube, loft, stair, radial_tile) + 25,281-vert sine-wave dome.
   - Real ``mesh_from_data_ops.apply_mesh_from_data`` + ``commit_contiguous_mesh``
     under both ``ANGELO_MARS_ZERO_COPY=1`` (``foreach_set``) and ``0`` (``from_pydata``).
   - ``mesh.validate(verbose=False) == False``, exact coord parity ``< 1e-5``,
     ``bmesh`` manifoldness & positive volume on every watertight kernel.
   - 10,000-vertex mesh + UVs packed through ``BIFROST-IPC`` SHM unpacked directly
     inside ``apply_mesh_from_data`` with zero leaked SHM segments.
2. MARS-04 (SILICON-ORACLE) + MARS-11 (AUTO-SETTLE) on real evaluated ``bpy`` objects:
   - Courtyard with sloped/stepped stone floor, floating statues, 3 floating crates,
     occluding pillar + 1.65 m mannequin + camera, and 20x20 cloth cape over sphere.
   - ``ground_object``, ``check_clearances`` + ``push_vec``, ``audit_camera_visibility``
     + ``auto_frame_camera``, ``settle_objects(STACK)`` (both default & explicit depsgraph),
     ``settle_objects(DRAPE)`` (live native XPBD + NumPy fallback), and
     ``post_commit_spatial_digest <= 240 B``.
3. MARS-08 (HYBRID-BREP-SDF) + MARS-09 (SILVA-GPU) in live Blender:
   - ``smooth_union`` + ``smooth_diff`` SDF meshes + ``MANIFOLD_CSG`` boolean committed
     and verified manifold/watertight/positive-volume in ``bmesh``.
   - 16-tree obstacle-aware grove (``<= 2`` prototypes, ``0`` obstacle collisions) +
     climbing vine committed around a real Blender pillar with ``0`` inward penetration.
4. MARS-14 (INVERSE-APVM) Real Blender ``.glb`` Export -> Decompile -> Re-Build:
   - 5 primitive families (Box, Cylinder, Sphere, Cone, Torus) + 3 repeated pillars +
     2 Principled BSDF materials exported via ``bpy.ops.export_scene.gltf``, decompiled
     to APVM-Lite, compiled, and rebuilt in a clean Blender scene with ``< 3%`` dim error.
5. MARS-06 (AETHER-TRACE) + MARS-10 (DIFF-LOOKDEV) on real ``bpy.context.scene``:
   - ``aether_look_settings`` & ``aether_preview_context`` live Cycles RNA mutation &
     100% restore (or graceful no-op when ``WITH_CYCLES=OFF``), PNG telemetry,
     ``solve_camera_composition`` verified against Blender's ``world_to_camera_view``
     NDC ``[0, 1]^2``, and ``fit_principled_material`` bound to real Principled BSDF.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import sys
import tempfile
import time
import traceback
import uuid

import bmesh
import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector
import numpy as np

# Load the live worktree's angelo_agent package when invoked from a checkout; otherwise use the installed bundle.
_PARENTS = Path(__file__).resolve().parents
_WORKTREE_ADDONS = (_PARENTS[3] / "scripts" / "addons_core") if len(_PARENTS) > 3 else None
if _WORKTREE_ADDONS is not None and _WORKTREE_ADDONS.is_dir() and str(_WORKTREE_ADDONS) not in sys.path:
    sys.path.insert(0, str(_WORKTREE_ADDONS))
for _mod_name in [k for k in list(sys.modules) if k == "angelo_agent" or k.startswith("angelo_agent.")]:
    del sys.modules[_mod_name]

from angelo_agent import (  # noqa: E402
    action_catalog,
    apvm_lite,
    deformable_bvh_bridge,
    deformable_multilayer_bridge,
    job_render_samples,
    mars_aether_preview,
    mars_auto_settle,
    mars_bifrost_ipc,
    mars_diff_lookdev,
    mars_hybrid_solid,
    mars_inverse_apvm,
    mars_silicon_oracle,
    mars_silva_gpu,
    mars_zero_copy,
    mesh_from_data_ops,
)
from angelo_agent.action_context import StagedActionContext  # noqa: E402
from angelo_agent.action_kernels import apply_operation  # noqa: E402
from angelo_agent.legacy_names import PROGRAM_STAGE  # noqa: E402
from angelo_agent.stage_guard import guarded  # noqa: E402

assert bpy.app.background and "--factory-startup" in sys.argv, (
    "Run inside headless Blender with -b --factory-startup"
)


REPORT = {
    "binary": bpy.app.binary_path,
    "blender_version": bpy.app.version_string,
    "cycles_available": hasattr(bpy.context.scene, "cycles"),
    "native_bvh": deformable_bvh_bridge.bvh_native_available(),
    "native_xpbd": deformable_multilayer_bridge.multilayer_native_available(),
    "checks": {},
    "timings_ms": {},
    "observed": {},
    "success": False,
}


def record_check(name: str, passed: bool, **observed) -> None:
    REPORT["checks"][name] = bool(passed)
    if observed:
        REPORT["observed"][name] = observed
    if not passed:
        raise AssertionError(f"Check {name!r} FAILED: {json.dumps(observed, default=str)}")


def _reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    return bpy.context.scene


def _make_stage(label: str, *, scene_handles=()) -> StagedActionContext:
    scn = bpy.data.scenes.new(f"Stage_{label}")
    col = bpy.data.collections.new(f"StageCol_{label}")
    scn.collection.children.link(col)
    scn[PROGRAM_STAGE[0]] = uuid.uuid4().hex
    return StagedActionContext(scn, col, scene_handles=scene_handles)


def _world_verts(obj) -> np.ndarray:
    mw = np.asarray(obj.matrix_world, dtype=np.float64)
    co = np.empty(len(obj.data.vertices) * 3, dtype=np.float64)
    obj.data.vertices.foreach_get("co", co)
    return co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]


def _world_bbox(obj) -> dict:
    corners = [obj.matrix_world @ Vector(c) for c in obj.bound_box]
    return {
        "min": [min(float(c[i]) for c in corners) for i in range(3)],
        "max": [max(float(c[i]) for c in corners) for i in range(3)],
    }


def _bmesh_topology_stats(mesh) -> dict:
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.normal_update()
        non_manifold = sum(1 for e in bm.edges if not e.is_manifold)
        boundary = sum(1 for e in bm.edges if e.is_boundary)
        interior_non_manifold = sum(1 for e in bm.edges if not e.is_manifold and not e.is_boundary)
        vol = float(bm.calc_volume(signed=True))
        return {
            "verts": len(bm.verts),
            "edges": len(bm.edges),
            "faces": len(bm.faces),
            "non_manifold_edges": non_manifold,
            "interior_non_manifold_edges": interior_non_manifold,
            "boundary_edges": boundary,
            "signed_volume": round(vol, 6),
        }
    finally:
        bm.free()


def _mesh_coords(mesh) -> np.ndarray:
    co = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", co)
    return co.reshape(-1, 3)


def _set_env(overrides: dict):
    old = {}
    for k, v in overrides.items():
        old[k] = os.environ.get(k)
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = str(v)
    return old


def _restore_env(old: dict):
    for k, v in old.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


# =============================================================================
# 1. MARS-07 (FORGE-JIT) + MARS-05 (ZERO-COPY) + MARS-15 (BIFROST-IPC)
# =============================================================================


def test_01_forge_jit_zero_copy_and_bifrost() -> None:
    t0 = time.perf_counter()
    _reset_scene()

    apvm_script = """
gear("ClockGear", teeth=20, module=0.025, thickness=0.02, bore_r=0.05, spokes=5, shade="SMOOTH")
lathe("TempleChalice", [(0.18, 0.0), (0.06, 0.25), (0.05, 0.55), (0.28, 0.85), (0.22, 1.0)], segs=32, cap_bottom=True, cap_top=True, shade="SMOOTH")
arch("GothicArch", width=2.4, height=3.2, depth=0.6, thickness=0.35, segs=24, style="POINTED", shade="FLAT")
arch("RomanArch", width=2.4, height=3.0, depth=0.5, thickness=0.35, segs=24, style="ROUND", shade="SMOOTH")
tube("SpiralPipe", [[0.6 * cos(a), 0.6 * sin(a), 0.25 * a] for a in linspace(0.0, tau, 28)], radius=0.05, segs=12, closed=False, cap_ends=True, shade="SMOOTH")
tube("ClosedRing", [[0.8 * cos(a), 0.8 * sin(a), 0.15 * sin(2.0 * a)] for a in angles(24)], radius=0.06, segs=12, closed=True, shade="SMOOTH")
loft("FlutedVase", [[[ (0.35 + 0.10 * sin(k * 1.1)) * cos(a), (0.35 + 0.10 * sin(k * 1.1)) * sin(a), k * 0.25 ] for a in angles(20)] for k in range(5)], closed_u=True, closed_v=False, cap_ends=True, shade="SMOOTH")
stair("GrandStair", steps=8, width=2.4, rise=0.18, run=0.32, solid=True, shade="FLAT")
stair("FloatingStair", steps=6, width=1.8, rise=0.18, run=0.32, solid=False, shade="FLAT")
radial_tile("CourtyardMedallion", radius=2.5, rings=4, sectors=24, thickness=0.04, shade="FLAT")

n = 159
xs = linspace(-2.0, 2.0, n)
dome_verts = [[x, y, 1.5 * cos(sqrt(x * x + y * y) * 0.55) + 0.12 * sin(3.5 * sqrt(x * x + y * y))] for y in xs for x in xs]
dome_faces = [[iy * n + ix, iy * n + ix + 1, (iy + 1) * n + ix + 1, (iy + 1) * n + ix] for iy in range(n - 1) for ix in range(n - 1)]
mesh("SineWaveDome", verts=dome_verts, faces=dome_faces, shade="SMOOTH")
"""
    prog, meta = apvm_lite.compile_script_with_meta(apvm_script)
    ops = prog["operations"]
    mesh_ops = [op for op in ops if op["kind"] == "mesh_from_data"]
    record_check(
        "forge_jit_apvm_compile_all_7_kernels_and_25k_dome",
        meta["vm_mode"] == "bytecode" and len(mesh_ops) == 11,
        vm_mode=meta["vm_mode"],
        vm_steps=meta["vm_steps"],
        compile_ms=meta["compile_ms"],
        mesh_op_count=len(mesh_ops),
    )

    watertight_names = {
        "ClockGear",
        "TempleChalice",
        "GothicArch",
        "RomanArch",
        "SpiralPipe",
        "ClosedRing",
        "FlutedVase",
        "GrandStair",
        "FloatingStair",
        "CourtyardMedallion",
    }

    # Execute every mesh_from_data op under BOTH ANGELO_MARS_ZERO_COPY=1 and =0.
    ctx_zc1 = _make_stage("ZC1")
    ctx_zc0 = _make_stage("ZC0")
    summary = {}

    t_zc1 = time.perf_counter()
    old_env = _set_env({"ANGELO_MARS_ZERO_COPY": "1"})
    try:
        rbs_zc1 = [mesh_from_data_ops.apply_mesh_from_data(ctx_zc1, op) for op in mesh_ops]
    finally:
        _restore_env(old_env)
    zc1_ms = (time.perf_counter() - t_zc1) * 1000.0

    t_zc0 = time.perf_counter()
    old_env = _set_env({"ANGELO_MARS_ZERO_COPY": "0"})
    try:
        rbs_zc0 = [mesh_from_data_ops.apply_mesh_from_data(ctx_zc0, op) for op in mesh_ops]
    finally:
        _restore_env(old_env)
    zc0_ms = (time.perf_counter() - t_zc0) * 1000.0

    max_diff_all = 0.0
    for op, rb1, rb0 in zip(mesh_ops, rbs_zc1, rbs_zc0):
        name = op["parameters"]["name"]
        ob1 = ctx_zc1.aliases[rb1["alias"]]
        ob0 = ctx_zc0.aliases[rb0["alias"]]
        m1, m0 = ob1.data, ob0.data

        assert rb1["stats"].get("zero_copy") is True, f"{name}: expected zero_copy=True under ZC=1"
        assert not rb0["stats"].get("zero_copy"), f"{name}: expected zero_copy off under ZC=0"
        assert m1.validate(verbose=False) is False, f"{name} (ZC=1) failed Blender C++ mesh.validate()"
        assert m0.validate(verbose=False) is False, f"{name} (ZC=0) failed Blender C++ mesh.validate()"

        exp_v = len(op["parameters"]["verts"])
        exp_f = len(op["parameters"]["faces"])
        assert len(m1.vertices) == exp_v and len(m0.vertices) == exp_v, f"{name} vert count mismatch"
        assert len(m1.polygons) == exp_f and len(m0.polygons) == exp_f, f"{name} face count mismatch"

        c1, c0 = _mesh_coords(m1), _mesh_coords(m0)
        diff = float(np.max(np.abs(c1 - c0)))
        max_diff_all = max(max_diff_all, diff)
        assert diff < 1e-5, f"{name}: ZC=1 vs ZC=0 coord mismatch {diff}"

        topo = _bmesh_topology_stats(m1)
        if name in watertight_names:
            assert topo["non_manifold_edges"] == 0, f"{name}: non-manifold edges {topo}"
            assert topo["boundary_edges"] == 0, f"{name}: boundary edges {topo}"
            assert topo["signed_volume"] > 0.0, f"{name}: non-positive volume {topo}"
        else:
            assert name == "SineWaveDome" and exp_v == 25281 and exp_f == 24964
            assert topo["interior_non_manifold_edges"] == 0, f"SineWaveDome interior non-manifold: {topo}"
            assert topo["boundary_edges"] == 4 * 158, f"SineWaveDome boundary mismatch: {topo}"
        summary[name] = {"verts": exp_v, "faces": exp_f, "diff": diff, **topo}

    record_check(
        "apply_mesh_from_data_zc1_vs_zc0_parity_and_manifoldness",
        max_diff_all < 1e-5 and len(summary) == 11,
        max_coord_diff=max_diff_all,
        zc1_total_ms=round(zc1_ms, 2),
        zc0_total_ms=round(zc0_ms, 2),
        dome_verts=summary["SineWaveDome"]["verts"],
        dome_faces=summary["SineWaveDome"]["faces"],
    )

    # Direct commit_contiguous_mesh ZC=1 (foreach_set) vs ZC=0 (from_pydata) on 25,281-vert dome + UVs.
    dome_params = mesh_ops[-1]["parameters"]
    dome_v = np.asarray(dome_params["verts"], dtype=np.float32)
    dome_f = np.asarray(dome_params["faces"], dtype=np.int32)
    dome_uvs = np.tile(np.array([[0, 0], [1, 0], [1, 1], [0, 1]], dtype=np.float32), (len(dome_f), 1))
    blob = mars_zero_copy.pack_mesh_blob(dome_v, dome_f, uvs=dome_uvs)

    me_fs = bpy.data.meshes.new("Dome_ForeachSet")
    me_fp = bpy.data.meshes.new("Dome_FromPydata")
    rep_fs = mars_zero_copy.commit_contiguous_mesh(me_fs, blob, shade="SMOOTH", environ={"ANGELO_MARS_ZERO_COPY": "1"})
    rep_fp = mars_zero_copy.commit_contiguous_mesh(me_fp, blob, shade="SMOOTH", environ={"ANGELO_MARS_ZERO_COPY": "0"})

    assert me_fs.validate(verbose=False) is False and me_fp.validate(verbose=False) is False
    dome_diff = float(np.max(np.abs(_mesh_coords(me_fs) - _mesh_coords(me_fp))))
    uv_fs = np.empty(len(me_fs.loops) * 2, dtype=np.float32)
    uv_fp = np.empty(len(me_fp.loops) * 2, dtype=np.float32)
    me_fs.uv_layers["UVMap"].data.foreach_get("uv", uv_fs)
    me_fp.uv_layers["UVMap"].data.foreach_get("uv", uv_fp)
    uv_diff = float(np.max(np.abs(uv_fs - uv_fp)))
    sm_fs = np.empty(len(me_fs.polygons), dtype=bool)
    sm_fp = np.empty(len(me_fp.polygons), dtype=bool)
    me_fs.polygons.foreach_get("use_smooth", sm_fs)
    me_fp.polygons.foreach_get("use_smooth", sm_fp)

    record_check(
        "commit_contiguous_mesh_foreach_set_vs_from_pydata_25k_with_uvs",
        rep_fs["zero_copy"] is True
        and rep_fp["zero_copy"] is False
        and dome_diff < 1e-5
        and uv_diff < 1e-5
        and bool(np.all(sm_fs))
        and bool(np.all(sm_fp)),
        foreach_set_ms=rep_fs["elapsed_ms"],
        from_pydata_ms=rep_fp["elapsed_ms"],
        coord_max_diff=dome_diff,
        uv_max_diff=uv_diff,
    )

    # BIFROST-IPC SHM 10,000-vertex mesh + UVs unpacked directly inside apply_mesh_from_data.
    gn = 100
    lin = np.linspace(-2.5, 2.5, gn, dtype=np.float32)
    gx, gy = np.meshgrid(lin, lin)
    gz = (0.45 * np.sin(gx * 1.8) * np.cos(gy * 1.8) + 0.1 * np.sin(gx + gy)).astype(np.float32)
    bf_verts = np.stack((gx, gy, gz), axis=-1).reshape(-1, 3)
    iy, ix = np.meshgrid(np.arange(gn - 1, dtype=np.int32), np.arange(gn - 1, dtype=np.int32), indexing="ij")
    i0 = (iy * gn + ix).ravel()
    bf_faces = np.stack((i0, i0 + 1, i0 + gn + 1, i0 + gn), axis=-1)
    bf_uvs = np.random.RandomState(2026).rand(bf_faces.size, 2).astype(np.float32)

    mars_bifrost_ipc.cleanup_all()
    tok1 = mars_bifrost_ipc.put_mesh(bf_verts, bf_faces, uvs=bf_uvs)
    tok2 = mars_bifrost_ipc.put_mesh(bf_verts, bf_faces, uvs=bf_uvs)
    assert mars_bifrost_ipc.is_bifrost_token(tok1) and len(mars_bifrost_ipc.active_segments()) == 2

    rb_bf1 = mesh_from_data_ops.apply_mesh_from_data(
        ctx_zc1, {"kind": "mesh_from_data", "target": None, "parameters": {"name": "Bifrost10K_Verts", "verts": tok1, "shade": "SMOOTH"}},
    )
    rb_bf2 = mesh_from_data_ops.apply_mesh_from_data(
        ctx_zc1, {"kind": "mesh_from_data", "target": None, "parameters": {"name": "Bifrost10K_Key", "bifrost_mesh": tok2, "shade": "SMOOTH"}},
    )
    ob_bf1 = ctx_zc1.aliases[rb_bf1["alias"]]
    ob_bf2 = ctx_zc1.aliases[rb_bf2["alias"]]
    assert ob_bf1.data.validate(verbose=False) is False and ob_bf2.data.validate(verbose=False) is False
    bf_diff1 = float(np.max(np.abs(_mesh_coords(ob_bf1.data) - bf_verts)))
    bf_diff2 = float(np.max(np.abs(_mesh_coords(ob_bf2.data) - bf_verts)))
    got_uv = np.empty(len(ob_bf1.data.loops) * 2, dtype=np.float32)
    ob_bf1.data.uv_layers["UVMap"].data.foreach_get("uv", got_uv)
    bf_uv_diff = float(np.max(np.abs(got_uv.reshape(-1, 2) - bf_uvs)))

    record_check(
        "bifrost_ipc_shm_10k_mesh_apply_mesh_from_data_zero_leaks",
        rb_bf1["stats"].get("bifrost_shm") is True
        and rb_bf1["stats"].get("zero_copy") is True
        and rb_bf2["stats"].get("bifrost_shm") is True
        and len(ob_bf1.data.vertices) == 10000
        and len(ob_bf1.data.polygons) == 9801
        and bf_diff1 < 1e-5
        and bf_diff2 < 1e-5
        and bf_uv_diff < 1e-5
        and len(mars_bifrost_ipc.active_segments()) == 0,
        verts=len(ob_bf1.data.vertices),
        faces=len(ob_bf1.data.polygons),
        coord_diff=max(bf_diff1, bf_diff2),
        uv_diff=bf_uv_diff,
        shm_bytes=tok1["size"],
        leaked_segments=len(mars_bifrost_ipc.active_segments()),
    )

    REPORT["timings_ms"]["section_1_forge_zc_bifrost"] = round((time.perf_counter() - t0) * 1000.0, 2)


# =============================================================================
# 2. MARS-04 (SILICON-ORACLE) + MARS-11 (AUTO-SETTLE) ON REAL BLENDER SCENE
# =============================================================================


def test_02_silicon_oracle_and_auto_settle_courtyard() -> None:
    t0 = time.perf_counter()
    scene = _reset_scene()
    scene.render.resolution_x = 1280
    scene.render.resolution_y = 720

    # Build a sloped & stepped stone courtyard floor:
    # - Flat stone landing: x in [-6, 0], y in [-6, 6], z = 0.35
    # - Sloped stone ramp:  x in [0, 6],  y in [-6, 6], z = 0.35 + 0.10 * x (0.35 -> 0.95)
    bm = bmesh.new()
    v0 = bm.verts.new((-6.0, -6.0, 0.35))
    v1 = bm.verts.new((0.0, -6.0, 0.35))
    v2 = bm.verts.new((0.0, 6.0, 0.35))
    v3 = bm.verts.new((-6.0, 6.0, 0.35))
    v4 = bm.verts.new((6.0, -6.0, 0.95))
    v5 = bm.verts.new((6.0, 6.0, 0.95))
    bm.faces.new((v0, v1, v2, v3))
    bm.faces.new((v1, v4, v5, v2))
    me_floor = bpy.data.meshes.new("CourtyardFloorMesh")
    bm.to_mesh(me_floor)
    bm.free()
    me_floor.update()
    floor = bpy.data.objects.new("CourtyardFloor", me_floor)
    scene.collection.objects.link(floor)

    # 2a. Grounding floating statues (z = +1.75 m) against BOTH sloped ramp & flat step.
    bpy.ops.mesh.primitive_cube_add(size=0.6, location=(2.0, 0.0, 1.75 + 0.3))
    statue_slope = bpy.context.active_object
    statue_slope.name = "StatueSlope"

    bpy.ops.mesh.primitive_cube_add(size=0.6, location=(-2.0, 0.0, 1.75 + 0.3))
    statue_step = bpy.context.active_object
    statue_step.name = "StatueStep"

    bpy.context.view_layer.update()

    # Deliberately DO NOT call view_layer.update() after ground_object to verify live-Blender fix!
    g_slope = mars_silicon_oracle.ground_object(statue_slope, [floor], apply=True)
    g_step = mars_silicon_oracle.ground_object(statue_step, [floor], apply=True)

    vs_slope = _world_verts(statue_slope)
    vs_step = _world_verts(statue_step)
    # Ramp height z(x) = 0.35 + 0.10 * x; for statue x in [1.7, 2.3], highest contact point is z = 0.58.
    slope_floor_z = 0.35 + 0.10 * vs_slope[:, 0]
    slope_clearance = vs_slope[:, 2] - slope_floor_z
    slope_min_gap = float(slope_clearance.min())
    step_min_z = float(vs_step[:, 2].min())

    record_check(
        "oracle_ground_object_sloped_and_stepped_floor",
        g_slope["grounded"]
        and g_step["grounded"]
        and abs(float(vs_slope[:, 2].min()) - 0.58) < 1e-4
        and abs(slope_min_gap) < 1e-4
        and abs(step_min_z - 0.35) < 1e-4,
        slope_min_z=round(float(vs_slope[:, 2].min()), 6),
        slope_min_gap=round(slope_min_gap, 6),
        step_min_z=round(step_min_z, 6),
        slope_normal=g_slope["support_normal"],
    )

    # Also test stabilize_tilt=True on sloped ramp with explicit depsgraph!
    bpy.ops.mesh.primitive_cube_add(size=0.5, location=(3.5, 2.5, 2.5))
    tilt_box = bpy.context.active_object
    tilt_box.name = "TiltBox"
    bpy.context.view_layer.update()
    dg_tilt = bpy.context.evaluated_depsgraph_get()
    res_tilt = mars_auto_settle.settle_objects([tilt_box], [floor], mode="GROUND", stabilize_tilt=True, depsgraph=dg_tilt)
    vt = _world_verts(tilt_box)
    tilt_gaps = vt[:, 2] - (0.35 + 0.10 * vt[:, 0])
    expected_slope_deg = math.degrees(math.atan(0.10))
    record_check(
        "auto_settle_ground_stabilize_tilt_on_sloped_ramp",
        res_tilt["ok"]
        and abs(res_tilt["settled"][0]["tilt_deg"] - expected_slope_deg) < 0.2
        and abs(float(tilt_gaps.min())) < 1e-3,
        tilt_deg=res_tilt["settled"][0]["tilt_deg"],
        expected_slope_deg=round(expected_slope_deg, 3),
        min_gap_m=round(float(tilt_gaps.min()), 6),
    )

    # 2b. Overlapping objects clearance check -> apply push_vec -> re-check clear == True.
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(-3.5, 3.0, 0.85))
    ov_a = bpy.context.active_object
    ov_a.name = "OverlapCrateA"
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(-2.85, 3.0, 0.85))
    ov_b = bpy.context.active_object
    ov_b.name = "OverlapCrateB"
    bpy.context.view_layer.update()

    clr_before = mars_silicon_oracle.check_clearances([ov_a, ov_b])
    assert clr_before["clear"] is False and len(clr_before["overlaps"]) == 1
    ov = clr_before["overlaps"][0]
    assert abs(ov["depth_m"] - 0.35) < 1e-3
    pv = ov["push_vec"]
    ov_a.location.x += pv[0]
    ov_a.location.y += pv[1]
    ov_a.location.z += pv[2]
    clr_after = mars_silicon_oracle.check_clearances([ov_a, ov_b])
    record_check(
        "oracle_check_clearances_detect_push_and_resolve",
        clr_before["clear"] is False and clr_after["clear"] is True and clr_after["overlaps"] == [],
        depth_before=ov["depth_m"],
        push_vec=pv,
        clear_after=clr_after["clear"],
    )

    # 2c. Occluding stone pillar between camera and 1.65 m hero mannequin -> auto_frame -> re-audit.
    bpy.ops.mesh.primitive_cylinder_add(vertices=24, radius=0.24, depth=1.65, location=(-4.0, -2.5, 0.35 + 0.825))
    hero = bpy.context.active_object
    hero.name = "HeroMannequin"
    bpy.ops.mesh.primitive_cylinder_add(vertices=24, radius=0.38, depth=2.6, location=(-4.0, -4.2, 0.35 + 1.3))
    pillar = bpy.context.active_object
    pillar.name = "OccludingPillar"
    bpy.ops.object.camera_add(location=(-4.0, -7.2, 1.35))
    cam = bpy.context.active_object
    cam.name = "CourtyardCam"
    cam.rotation_euler = (Vector((-4.0, -2.5, 1.175)) - cam.location).to_track_quat("-Z", "Y").to_euler()
    scene.camera = cam
    bpy.context.view_layer.update()

    scene_vis_objs = [floor, hero, pillar]
    aud_before = mars_silicon_oracle.audit_camera_visibility(cam, [hero], scene_vis_objs, grid=24)
    af = mars_silicon_oracle.auto_frame_camera(cam, [hero], scene_vis_objs, grid=24, apply=True)
    # Immediately re-audit WITHOUT manual view_layer.update() to test live-Blender camera matrix flush!
    aud_after = mars_silicon_oracle.audit_camera_visibility(cam, [hero], scene_vis_objs, grid=24)

    record_check(
        "oracle_camera_occlusion_audit_and_auto_frame_re_audit",
        aud_before["ok"] is False
        and any(o["name"] == "OccludingPillar" for o in aud_before["occluders"])
        and af["ok"] is True
        and aud_after["ok"] is True
        and aud_after["subject_visible_pct"] >= 95.0
        and aud_after["clipped_edges"] == []
        and aud_after["occluders"] == [],
        before_vis_pct=aud_before["subject_visible_pct"],
        before_occluders=aud_before["occluders"],
        after_vis_pct=aud_after["subject_visible_pct"],
        after_headroom_pct=aud_after["headroom_pct"],
        offset_deg=af["offset_deg"],
        backend=aud_after["backend"],
    )

    # 2d. STACK settle on 3 misaligned floating crates at z=0.5, 2.2, 4.0 (BOTH default & explicit depsgraph!).
    for tag, pass_dg in (("default_dg", False), ("explicit_dg", True)):
        x_base = -1.5 if not pass_dg else -4.5
        y_base = -1.5 if not pass_dg else 0.5
        crates = []
        offsets = ((0.0, 0.0, 0.5), (0.04, -0.03, 2.2), (-0.03, 0.04, 4.0))
        for i, (dx, dy, zc) in enumerate(offsets):
            bpy.ops.mesh.primitive_cube_add(size=0.6, location=(x_base + dx, y_base + dy, zc))
            c = bpy.context.active_object
            c.name = f"Crate_{tag}_{i}"
            crates.append(c)
        bpy.context.view_layer.update()
        dg = bpy.context.evaluated_depsgraph_get() if pass_dg else None
        res_stack = mars_auto_settle.settle_objects(crates, [floor], mode="STACK", depsgraph=dg)
        z_spans = [(float(_world_verts(c)[:, 2].min()), float(_world_verts(c)[:, 2].max())) for c in crates]
        gap0 = abs(z_spans[0][0] - 0.35)
        gap1 = abs(z_spans[1][0] - z_spans[0][1])
        gap2 = abs(z_spans[2][0] - z_spans[1][1])
        stack_clr = mars_silicon_oracle.check_clearances(crates)
        record_check(
            f"auto_settle_stack_3_crates_{tag}",
            res_stack["ok"]
            and res_stack["penetrating_verts"] == 0
            and gap0 < 1e-4
            and gap1 < 1e-4
            and gap2 < 1e-4
            and stack_clr["clear"] is True,
            z_spans=[[round(a, 5), round(b, 5)] for a, b in z_spans],
            gaps=[round(gap0, 6), round(gap1, 6), round(gap2, 6)],
            clear=stack_clr["clear"],
            elapsed_ms=res_stack["elapsed_ms"],
        )

    # 2e. DRAPE settle on real 20x20 subdivided cloth cape over real torso sphere (native XPBD + NumPy parity!).
    for mode_tag, backend_arg in (("native_auto", "AUTO"), ("numpy_fallback", "NUMPY")):
        cx = 2.5 if backend_arg == "AUTO" else 4.5
        cy = -3.0
        sphere_r = 0.35
        sphere_center = np.array([cx, cy, 1.0], dtype=np.float64)
        bpy.ops.mesh.primitive_uv_sphere_add(segments=24, ring_count=16, radius=sphere_r, location=tuple(sphere_center))
        torso = bpy.context.active_object
        torso.name = f"Torso_{mode_tag}"

        bpy.ops.mesh.primitive_grid_add(x_subdivisions=20, y_subdivisions=20, size=1.0, location=(cx, cy, 1.40))
        cape = bpy.context.active_object
        cape.name = f"ClothCape_{mode_tag}"
        vg = cape.vertex_groups.new(name="pin")
        ymax = max(v.co.y for v in cape.data.vertices)
        pin_ids = [v.index for v in cape.data.vertices if v.co.y >= ymax - 1e-4]
        vg.add(pin_ids, 1.0, "REPLACE")
        bpy.context.view_layer.update()

        v_before = _world_verts(cape).copy()
        res_drape = mars_auto_settle.settle_objects(
            [cape], [torso], mode="DRAPE", substeps=25, max_displacement_m=0.65, clearance_m=0.002, backend=backend_arg,
        )
        v_after = _world_verts(cape)

        pin_drift = float(np.max(np.linalg.norm(v_after[pin_ids] - v_before[pin_ids], axis=1)))
        free_mask = np.ones(len(v_before), dtype=bool)
        free_mask[pin_ids] = False
        mean_dz_free = float(np.mean(v_after[free_mask, 2] - v_before[free_mask, 2]))
        dists = np.linalg.norm(v_after - sphere_center[None, :], axis=1)
        # Polyhedral UV sphere (24 segs x 16 rings) facet centers sit at inscribed radius R * cos(pi/24) * cos(pi/16).
        inscribed_r = sphere_r * math.cos(math.pi / 24.0) * math.cos(math.pi / 16.0)
        inside_inscribed = int(np.count_nonzero(dists < inscribed_r - 1e-4))
        t_nm, t_v, t_tri, t_src = mars_silicon_oracle.extract_mesh_proxy(torso)
        torso_bvh = mars_silicon_oracle.SpatialMeshBVH(t_nm, t_v, t_tri, src=t_src)
        try:
            _, _, sd_cloth = torso_bvh.query_signed(v_after)
            bvh_pen = int(np.count_nonzero(sd_cloth < -1e-4))
            min_bvh_sd = float(sd_cloth.min())
        finally:
            torso_bvh.close()

        expected_native_ok = (backend_arg == "NUMPY") or (not REPORT["native_xpbd"]) or res_drape["backend"].startswith("NATIVE_")
        record_check(
            f"auto_settle_drape_20x20_cloth_{mode_tag}",
            res_drape["ok"]
            and res_drape["penetrating_verts"] == 0
            and expected_native_ok
            and len(pin_ids) == 21
            and pin_drift < 1e-5
            and mean_dz_free < -0.04
            and inside_inscribed == 0
            and bvh_pen == 0
            and min_bvh_sd >= -1e-4
            and cape.data.validate(verbose=False) is False,
            backend=res_drape["backend"],
            pinned_verts=len(pin_ids),
            pin_drift=round(pin_drift, 7),
            mean_dz_free=round(mean_dz_free, 5),
            min_sphere_dist=round(float(dists.min()), 5),
            min_bvh_sd=round(min_bvh_sd, 5),
            inside_inscribed=inside_inscribed,
            bvh_pen=bvh_pen,
            elapsed_ms=res_drape["elapsed_ms"],
        )

    # 2f. post_commit_spatial_digest(bpy.context.scene) <= 240 bytes JSON + clean-scene all-green check.
    digest = mars_silicon_oracle.post_commit_spatial_digest(scene)
    digest_bytes = json.dumps(digest, separators=(",", ":")).encode("utf-8")

    clean_scn = _reset_scene()
    clean_scn.render.resolution_x, clean_scn.render.resolution_y = 1280, 720
    bpy.ops.mesh.primitive_plane_add(size=10.0, location=(0.0, 0.0, 0.0))
    cl_floor = bpy.context.active_object
    cl_floor.name = "CleanFloor"
    bpy.ops.mesh.primitive_cube_add(size=0.8, location=(0.0, 0.0, 2.0))
    cl_hero = bpy.context.active_object
    cl_hero.name = "CleanHero"
    bpy.ops.object.camera_add(location=(0.0, -4.0, 1.2))
    cl_cam = bpy.context.active_object
    clean_scn.camera = cl_cam
    bpy.context.view_layer.update()
    mars_silicon_oracle.ground_object(cl_hero, [cl_floor], apply=True)
    mars_silicon_oracle.auto_frame_camera(cl_cam, [cl_hero], [cl_floor, cl_hero], apply=True)
    clean_digest = mars_silicon_oracle.post_commit_spatial_digest(clean_scn)
    clean_bytes = json.dumps(clean_digest, separators=(",", ":")).encode("utf-8")

    record_check(
        "oracle_post_commit_spatial_digest_under_240b",
        len(digest_bytes) <= 240
        and len(clean_bytes) <= 240
        and {"floating_count", "overlap_count", "camera_ok", "hints"} <= set(digest.keys())
        and clean_digest["floating_count"] == 0
        and clean_digest["overlap_count"] == 0
        and clean_digest["camera_ok"] is True,
        courtyard_digest=digest,
        courtyard_bytes=len(digest_bytes),
        clean_digest=clean_digest,
        clean_bytes=len(clean_bytes),
    )

    REPORT["timings_ms"]["section_2_oracle_and_settle"] = round((time.perf_counter() - t0) * 1000.0, 2)


# =============================================================================
# 3. MARS-08 (HYBRID-BREP-SDF) + MARS-09 (SILVA-GPU) IN REAL BLENDER
# =============================================================================


def test_03_hybrid_solid_and_silva_gpu() -> None:
    t0 = time.perf_counter()
    scene = _reset_scene()
    ctx = _make_stage("HybridSilva", scene_handles=("scn:silva",))

    # 3a. MARS-08 Smooth SDF union & smooth SDF difference committed into real Blender meshes.
    sdf_cases = (
        (
            "SmoothUnionBlob",
            mars_hybrid_solid.smooth_union(
                mars_hybrid_solid.sdf_sphere(0.5, at=(-0.28, 0.0, 0.0)),
                mars_hybrid_solid.sdf_box((0.8, 0.8, 0.8), at=(0.28, 0.0, 0.0)),
                k=0.15,
            ),
        ),
        (
            "SmoothDiffSocket",
            mars_hybrid_solid.smooth_diff(
                mars_hybrid_solid.sdf_box((1.0, 1.0, 1.0)),
                mars_hybrid_solid.sdf_cyl(0.32, 1.4),
                k=0.08,
            ),
        ),
    )
    for name, node in sdf_cases:
        compiled = mars_hybrid_solid.compile_hybrid_solid_to_ops(node, name, resolution=36)
        assert compiled["kernel"] == "GPU_SDF" and compiled["watertight"] is True
        rb = mesh_from_data_ops.apply_mesh_from_data(ctx, compiled["operations"][0])
        obj = ctx.aliases[rb["alias"]]
        corrupt = obj.data.validate(verbose=False)
        topo = _bmesh_topology_stats(obj.data)
        vol_rel_err = abs(topo["signed_volume"] - compiled["volume"]) / max(compiled["volume"], 1e-6)
        record_check(
            f"hybrid_solid_{name.lower()}_bmesh_watertight",
            corrupt is False
            and topo["non_manifold_edges"] == 0
            and topo["boundary_edges"] == 0
            and topo["signed_volume"] > 0.0
            and vol_rel_err < 0.01,
            kernel=compiled["kernel"],
            compiled_volume=compiled["volume"],
            bmesh_volume=topo["signed_volume"],
            verts=topo["verts"],
            faces=topo["faces"],
            compile_ms=compiled["elapsed_ms"],
        )

    # Also verify MANIFOLD_CSG lowering executed live in Blender via apply_operation!
    csg_node = mars_hybrid_solid.diff(
        mars_hybrid_solid.sdf_box((1.2, 1.2, 1.2)),
        mars_hybrid_solid.sdf_cyl(0.35, 1.6),
    )
    csg_res = mars_hybrid_solid.compile_hybrid_solid_to_ops(csg_node, "DrilledBlock")
    for op in csg_res["operations"]:
        apply_operation(ctx, op)
    guarded(ctx, ctx.view_layer.update)
    csg_ob = ctx.aliases["$" + csg_res["alias"]]
    csg_topo = _bmesh_topology_stats(csg_ob.data)
    world_vol = csg_topo["signed_volume"] * abs(float(csg_ob.matrix_world.determinant()))
    expected_vol = (1.2 ** 3) - math.pi * (0.35 ** 2) * 1.2
    record_check(
        "hybrid_solid_manifold_csg_live_boolean",
        csg_res["kernel"] == "MANIFOLD_CSG"
        and csg_ob.data.validate(verbose=False) is False
        and csg_topo["non_manifold_edges"] == 0
        and csg_topo["boundary_edges"] == 0
        and abs(world_vol - expected_vol) / expected_vol < 0.02,
        world_vol=round(world_vol, 5),
        expected_vol=round(expected_vol, 5),
        verts=csg_topo["verts"],
        faces=csg_topo["faces"],
    )

    # 3b. MARS-09 SILVA-GPU: 16-tree obstacle-aware grove around 2 real Blender obstacles.
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(-3.0, -2.0, 1.5))
    obs_house = bpy.context.active_object
    obs_house.name = "ObstacleHouse"
    obs_house.scale = (3.0, 2.4, 3.0)

    bpy.ops.mesh.primitive_cylinder_add(vertices=24, radius=1.2, depth=2.0, location=(3.5, 2.5, 1.0))
    obs_well = bpy.context.active_object
    obs_well.name = "ObstacleWell"
    bpy.context.view_layer.update()

    ob1_bb = {**_world_bbox(obs_house), "clearance": 0.45}
    ob2_bb = {**_world_bbox(obs_well), "clearance": 0.45}
    grove = mars_silva_gpu.plan_scene_aware_grove(
        "English Oak",
        16,
        ((-14.0, -14.0, 0.0), (14.0, 14.0, 0.0)),
        obstacles=[ob1_bb, ob2_bb],
        min_spacing=2.6,
        max_prototypes=2,
        seed=42,
        scene_target="scn:silva",
    )

    # Independently check every tree placement bbox against both real Blender obstacle bboxes + validate ops.
    indep_collisions = 0
    for pl in grove["placements"]:
        tlo, thi = pl["bbox"]["min"], pl["bbox"]["max"]
        for ob in (ob1_bb, ob2_bb):
            m = ob["clearance"]
            if all(tlo[a] - m <= ob["max"][a] and ob["min"][a] - m <= thi[a] for a in range(3)):
                indep_collisions += 1
    for op in grove["operations"]:
        action_catalog.validate_operation(op)
        q_res = apply_operation(ctx, op)
        assert q_res.get("ok") is True and q_res.get("staged_for_commit") is True

    record_check(
        "silva_gpu_16_tree_grove_zero_collisions_and_max_2_prototypes",
        grove["placed_count"] == 16
        and grove["obstacle_collisions"] == 0
        and indep_collisions == 0
        and grove["prototype_count"] <= 2
        and len(set(grove["prototype_seeds"])) <= 2
        and grove["instanced_count"] == 14,
        placed=grove["placed_count"],
        prototype_seeds=grove["prototype_seeds"],
        instanced=grove["instanced_count"],
        min_pairwise_spacing=grove["min_pairwise_spacing"],
        elapsed_ms=grove["elapsed_ms"],
    )

    # 3c. MARS-09 climbing vine around a real Blender pillar -> commit into Blender -> BVH non-penetration check!
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(6.0, -4.0, 1.5))
    pillar = bpy.context.active_object
    pillar.name = "StoneVinePillar"
    pillar.scale = (0.7, 0.7, 3.0)
    bpy.context.view_layer.update()

    pillar_bb = _world_bbox(pillar)
    vine = mars_silva_gpu.generate_climbing_vine(
        pillar_bb, strands=4, wraps=2.5, radius=0.025, leaf_count=32, seed=9, name="PillarIvy",
    )
    rb_vine = mesh_from_data_ops.apply_mesh_from_data(ctx, vine["operations"][0])
    vine_ob = ctx.aliases[rb_vine["alias"]]
    vine_corrupt = vine_ob.data.validate(verbose=False)
    vine_verts = _mesh_coords(vine_ob.data).astype(np.float64)

    p_nm, p_v, p_t, p_src = mars_silicon_oracle.extract_mesh_proxy(pillar)
    p_bvh = mars_silicon_oracle.SpatialMeshBVH(p_nm, p_v, p_t, src=p_src)
    try:
        _, _, sd_vine = p_bvh.query_signed(vine_verts)
        pen_count = int(np.count_nonzero(sd_vine <= 0.0))
        min_sd = float(sd_vine.min())
    finally:
        p_bvh.close()

    record_check(
        "silva_gpu_climbing_vine_live_blender_non_penetrating",
        vine["inward_penetrations"] == 0
        and vine_corrupt is False
        and len(vine_ob.data.vertices) == vine["verts_count"]
        and len(vine_ob.data.polygons) == vine["faces_count"]
        and pen_count == 0
        and min_sd > 0.005,
        verts=len(vine_ob.data.vertices),
        faces=len(vine_ob.data.polygons),
        bvh_penetrations=pen_count,
        bvh_min_clearance_m=round(min_sd, 5),
        elapsed_ms=vine["elapsed_ms"],
    )

    REPORT["timings_ms"]["section_3_hybrid_and_silva"] = round((time.perf_counter() - t0) * 1000.0, 2)


# =============================================================================
# 4. MARS-14 (INVERSE-APVM) REAL BLENDER GLB EXPORT -> DECOMPILE -> REBUILD
# =============================================================================


def test_04_inverse_apvm_real_glb_roundtrip() -> None:
    t0 = time.perf_counter()
    _reset_scene()

    def _make_pbr(name, rgba, metallic, roughness):
        mat = bpy.data.materials.new(name=name)
        if mat.node_tree is None:
            mat.use_nodes = True
        bsdf = mat.node_tree.nodes["Principled BSDF"]
        bsdf.inputs["Base Color"].default_value = rgba
        bsdf.inputs["Metallic"].default_value = metallic
        bsdf.inputs["Roughness"].default_value = roughness
        return mat

    mat_gold = _make_pbr("GoldMetal", (0.95, 0.78, 0.25, 1.0), 0.95, 0.20)
    mat_clay = _make_pbr("TerracottaClay", (0.72, 0.36, 0.22, 1.0), 0.0, 0.80)

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.35))
    o_box = bpy.context.active_object
    o_box.name = "RT_Box"
    o_box.scale = (1.4, 0.9, 0.7)
    o_box.data.materials.append(mat_gold)

    bpy.ops.mesh.primitive_cylinder_add(vertices=32, radius=0.35, depth=1.5, location=(2.4, 0.0, 0.75))
    o_cyl = bpy.context.active_object
    o_cyl.name = "RT_Cyl"
    o_cyl.data.materials.append(mat_clay)

    bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, radius=0.52, location=(-2.4, 0.0, 0.52))
    o_sph = bpy.context.active_object
    o_sph.name = "RT_Sphere"
    o_sph.data.materials.append(mat_gold)

    bpy.ops.mesh.primitive_cone_add(vertices=32, radius1=0.55, radius2=0.0, depth=1.25, location=(0.0, 2.4, 0.625))
    o_cone = bpy.context.active_object
    o_cone.name = "RT_Cone"
    o_cone.data.materials.append(mat_clay)

    bpy.ops.mesh.primitive_torus_add(major_segments=48, minor_segments=16, major_radius=0.75, minor_radius=0.18, location=(0.0, -2.4, 0.18))
    o_tor = bpy.context.active_object
    o_tor.name = "RT_Torus"
    o_tor.data.materials.append(mat_gold)

    # Add 3 repeated identical columns in a linear row to verify loop/duplicate synthesis!
    cols = []
    for i in range(3):
        bpy.ops.mesh.primitive_cylinder_add(vertices=28, radius=0.22, depth=2.0, location=(-2.0 + i * 2.0, 5.0, 1.0))
        c = bpy.context.active_object
        c.name = f"Col_{i}"
        c.data.materials.append(mat_clay)
        cols.append(c)

    bpy.context.view_layer.update()
    originals = [o_box, o_cyl, o_sph, o_cone, o_tor, *cols]
    orig_meta = {}
    for ob in originals:
        bb = _world_bbox(ob)
        dims = [bb["max"][i] - bb["min"][i] for i in range(3)]
        center = [0.5 * (bb["min"][i] + bb["max"][i]) for i in range(3)]
        orig_meta[ob.name] = {"dims": dims, "center": center, "mat": ob.data.materials[0].name}

    with tempfile.TemporaryDirectory(prefix="angelo-mars14-") as td:
        glb_path = Path(td) / "mars14_roundtrip.glb"
        res_exp = bpy.ops.export_scene.gltf(filepath=str(glb_path), export_format="GLB", export_yup=True)
        assert "FINISHED" in res_exp and glb_path.is_file()
        glb_bytes = glb_path.read_bytes()
        assert glb_bytes[:4] == b"glTF" and len(glb_bytes) > 10_000

        dec = mars_inverse_apvm.decompile_glb_to_apvm(glb_path, convert_y_up=True)

    prog = apvm_lite.compile_script_to_program(dec["script"])

    # Rebuild the decompiled APVM program into a completely clean Blender scene!
    _reset_scene()
    rt_ctx = _make_stage("InverseApvmRT")
    for op in prog["operations"]:
        apply_operation(rt_ctx, op)
    guarded(rt_ctx, rt_ctx.view_layer.update)

    rebuilt_objs = list(rt_ctx.aliases.values())
    assert len(rebuilt_objs) == len(originals), f"Expected {len(originals)} rebuilt objs, got {len(rebuilt_objs)}"

    max_dim_err_pct = 0.0
    max_center_err = 0.0
    matched = 0
    for r_ob in rebuilt_objs:
        assert r_ob.data.validate(verbose=False) is False
        r_bb = _world_bbox(r_ob)
        r_dims = sorted(r_bb["max"][i] - r_bb["min"][i] for i in range(3))
        r_cen = [0.5 * (r_bb["min"][i] + r_bb["max"][i]) for i in range(3)]
        # Match by closest original center (handles auto-renamed duplicate stem names cleanly).
        best_name = min(
            orig_meta.keys(),
            key=lambda nm: math.dist(orig_meta[nm]["center"], r_cen),
        )
        o_info = orig_meta[best_name]
        o_dims = sorted(o_info["dims"])
        dim_err = max(abs(a - b) / max(a, 1e-6) for a, b in zip(o_dims, r_dims)) * 100.0
        cen_err = math.dist(o_info["center"], r_cen)
        max_dim_err_pct = max(max_dim_err_pct, dim_err)
        max_center_err = max(max_center_err, cen_err)
        assert len(r_ob.data.materials) == 1 and r_ob.data.materials[0].name == o_info["mat"], (
            f"Material mismatch on {r_ob.name}: got {[m.name for m in r_ob.data.materials]} vs {o_info['mat']}"
        )
        matched += 1

    # Verify both Principled BSDF materials preserved exact PBR values.
    gold_rebuilt = bpy.data.materials["GoldMetal"].node_tree.nodes["Principled BSDF"]
    clay_rebuilt = bpy.data.materials["TerracottaClay"].node_tree.nodes["Principled BSDF"]
    mat_ok = (
        abs(float(gold_rebuilt.inputs["Metallic"].default_value) - 0.95) < 0.02
        and abs(float(gold_rebuilt.inputs["Roughness"].default_value) - 0.20) < 0.02
        and abs(float(gold_rebuilt.inputs["Base Color"].default_value[0]) - 0.95) < 0.02
        and abs(float(clay_rebuilt.inputs["Metallic"].default_value) - 0.0) < 0.02
        and abs(float(clay_rebuilt.inputs["Roughness"].default_value) - 0.80) < 0.02
        and abs(float(clay_rebuilt.inputs["Base Color"].default_value[0]) - 0.72) < 0.02
    )

    record_check(
        "inverse_apvm_real_glb_decompile_and_blender_rebuild_roundtrip",
        matched == 8
        and dec["fit_types"].get("box", 0) == 1
        and dec["fit_types"].get("cyl", 0) == 4
        and dec["fit_types"].get("sphere", 0) == 1
        and dec["fit_types"].get("cone", 0) == 1
        and dec["fit_types"].get("torus", 0) == 1
        and dec["fit_types"].get("mesh", 0) == 0
        and dec["repeated_groups"] >= 1
        and dec["instanced_parts"] >= 2
        and max_dim_err_pct < 3.0
        and max_center_err < 0.02
        and mat_ok,
        glb_bytes=len(glb_bytes),
        script_bytes=dec["script_bytes"],
        compression_ratio_x=dec["compression_ratio_x"],
        fit_types=dec["fit_types"],
        max_dim_err_pct=round(max_dim_err_pct, 4),
        max_center_err_m=round(max_center_err, 5),
        decompile_ms=dec["elapsed_ms"],
    )

    REPORT["timings_ms"]["section_4_inverse_apvm_glb"] = round((time.perf_counter() - t0) * 1000.0, 2)


# =============================================================================
# 5. MARS-06 (AETHER-TRACE) + MARS-10 (DIFF-LOOKDEV) ON REAL BLENDER SCENE
# =============================================================================


def test_05_aether_trace_and_diff_lookdev() -> None:
    t0 = time.perf_counter()
    scene = _reset_scene()

    # 5a. MARS-06 AETHER-TRACE on live bpy.context.scene (Cycles RNA mutate/restore OR graceful WITH_CYCLES=OFF no-op).
    has_cycles = hasattr(scene, "cycles")
    forbidden_rejected = False
    try:
        mars_aether_preview.select_aether_preview_config(scene, quality="FAST", purpose="F12")
    except ValueError:
        forbidden_rejected = True

    if has_cycles:
        scene.render.engine = "CYCLES"
        scene.cycles.samples = 128
        scene.cycles.max_bounces = 12
        scene.cycles.use_denoising = False
        scene.cycles.use_adaptive_sampling = False
        scene.render.resolution_x = 1920
        scene.render.resolution_y = 1080
        before_snap = (
            scene.cycles.samples,
            scene.cycles.max_bounces,
            scene.cycles.use_denoising,
            scene.cycles.use_adaptive_sampling,
            scene.render.resolution_x,
            scene.render.resolution_y,
        )
        look_map = job_render_samples.aether_look_settings(scene, quality="FAST", purpose="VIEW")
        assert look_map.get("cycles.samples") == 4 and look_map.get("cycles.use_denoising") is True

        with mars_aether_preview.aether_preview_context(
            scene, quality="FAST", purpose="VIEW", resolution=(640, 360),
        ) as cfg:
            in_ctx_ok = (
                cfg["enabled"] is True
                and scene.cycles.samples == 4
                and scene.cycles.max_bounces == 4
                and scene.cycles.use_denoising is True
                and scene.render.resolution_x == 640
                and scene.render.resolution_y == 360
            )
        after_snap = (
            scene.cycles.samples,
            scene.cycles.max_bounces,
            scene.cycles.use_denoising,
            scene.cycles.use_adaptive_sampling,
            scene.render.resolution_x,
            scene.render.resolution_y,
        )
        # Also test exception-path restoration!
        try:
            with mars_aether_preview.aether_preview_context(scene, quality="BALANCED", purpose="DIFF_LOOKDEV"):
                assert scene.cycles.samples == 12
                raise RuntimeError("simulated preview abort")
        except RuntimeError:
            pass
        after_exc_snap = (
            scene.cycles.samples,
            scene.cycles.max_bounces,
            scene.cycles.use_denoising,
            scene.cycles.use_adaptive_sampling,
            scene.render.resolution_x,
            scene.render.resolution_y,
        )
        record_check(
            "aether_trace_live_cycles_mutate_and_100pct_restore",
            forbidden_rejected and in_ctx_ok and after_snap == before_snap and after_exc_snap == before_snap,
            mode="CYCLES_LIVE",
            backend=cfg["backend"],
            denoiser=cfg["denoiser"],
            restored_exact=after_snap == before_snap,
        )
    else:
        # Local dev build with WITH_CYCLES=OFF: verify graceful zero-crash no-op!
        orig_res = (scene.render.resolution_x, scene.render.resolution_y, scene.render.engine)
        look_map = job_render_samples.aether_look_settings(scene, quality="FAST", purpose="VIEW")
        with mars_aether_preview.aether_preview_context(
            scene, quality="FAST", purpose="VIEW", resolution=(640, 360),
        ) as cfg:
            noop_ok = cfg["enabled"] is False
        after_res = (scene.render.resolution_x, scene.render.resolution_y, scene.render.engine)
        record_check(
            "aether_trace_with_cycles_off_graceful_noop",
            forbidden_rejected and look_map == {} and noop_ok and after_res == orig_res,
            mode="WITH_CYCLES_OFF_NOOP",
            reason=cfg.get("reason"),
            engine=scene.render.engine,
        )

    # Save a real PNG via Blender's bpy.data.images and verify AETHER frame telemetry reads it cleanly!
    with tempfile.TemporaryDirectory(prefix="angelo-aether-png-") as td:
        png_path = Path(td) / "probe_frame.png"
        w, h = 64, 48
        img = bpy.data.images.new("AetherProbe", width=w, height=h, alpha=True)
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        rgba = np.stack(
            [
                0.20 + 0.65 * (xx / max(w - 1, 1)),
                0.18 + 0.50 * (yy / max(h - 1, 1)),
                0.14 + 0.35 * ((xx + yy) / max(w + h - 2, 1)),
                np.ones((h, w), dtype=np.float32),
            ],
            axis=-1,
        )
        img.pixels.foreach_set(rgba.ravel())
        img.filepath_raw = str(png_path)
        img.file_format = "PNG"
        img.save()
        tel = mars_aether_preview.analyze_frame_telemetry(png_path)
        record_check(
            "aether_trace_real_blender_png_telemetry",
            tel["width"] == w and tel["height"] == h and 0.25 < tel["mean_luma"] < 0.75 and tel["warnings"] == [],
            mean_luma=tel["mean_luma"],
            contrast_ratio=tel["contrast_ratio"],
            warmth_bias=tel["warmth_bias"],
            elapsed_ms=tel["elapsed_ms"],
        )

    # 5b. MARS-10 solve_camera_composition applied to real Blender Camera -> verified via world_to_camera_view!
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(1.5, -0.8, 1.1))
    subj = bpy.context.active_object
    subj.name = "HeroSculpture"
    subj.scale = (1.1, 0.7, 1.65)
    bpy.ops.object.camera_add(location=(0.0, 0.0, 0.0))
    cam = bpy.context.active_object
    cam.name = "LookDevCam"
    scene.camera = cam
    bpy.context.view_layer.update()

    world_corners = [subj.matrix_world @ Vector(c) for c in subj.bound_box]
    subj_bb = _world_bbox(subj)

    for case_name, rule, res_xy, lens_mm, sensor_fit in (
        ("thirds_landscape_16x9", "THIRDS", (1280, 720), 50.0, "HORIZONTAL"),
        ("center_portrait_4x5", "CENTER", (800, 1000), 85.0, "VERTICAL"),
    ):
        scene.render.resolution_x, scene.render.resolution_y = res_xy
        aspect = res_xy[0] / res_xy[1]
        sol = mars_diff_lookdev.solve_camera_composition(
            subj_bb, rule=rule, aspect=aspect, lens_mm=lens_mm, headroom=0.12, fill=0.62,
        )
        cam.location = Vector(sol["location"])
        cam.rotation_euler = (Vector(sol["look_at"]) - Vector(sol["location"])).to_track_quat("-Z", "Y").to_euler()
        cam.data.lens = sol["lens"]
        cam.data.sensor_fit = sensor_fit
        if sensor_fit == "HORIZONTAL":
            cam.data.sensor_width = sol["sensor_width_mm"]
        else:
            cam.data.sensor_height = sol["sensor_width_mm"]
        cam.data.dof.use_dof = True
        cam.data.dof.focus_distance = sol["dof_distance"]
        cam.data.dof.aperture_fstop = sol["fstop"]
        bpy.context.view_layer.update()

        ndcs = [world_to_camera_view(scene, cam, pt) for pt in world_corners]
        u_min, u_max = min(p.x for p in ndcs), max(p.x for p in ndcs)
        v_min, v_max = min(p.y for p in ndcs), max(p.y for p in ndcs)
        z_min = min(p.z for p in ndcs)
        pb = sol["projected_bounds"]
        ndc_err = max(
            abs(u_min - pb["u_min"]),
            abs(u_max - pb["u_max"]),
            abs(v_min - pb["v_min"]),
            abs(v_max - pb["v_max"]),
        )
        record_check(
            f"diff_lookdev_camera_projection_{case_name}",
            z_min > 0.0
            and 0.0 <= u_min < u_max <= 1.0
            and 0.0 <= v_min < v_max <= 1.0
            and ndc_err < 1e-3
            and abs((1.0 - v_max) - 0.12) < 0.01,
            blender_ndc=[round(u_min, 5), round(u_max, 5), round(v_min, 5), round(v_max, 5)],
            solver_ndc=[pb["u_min"], pb["u_max"], pb["v_min"], pb["v_max"]],
            ndc_max_err=round(ndc_err, 6),
            z_min=round(z_min, 4),
        )

    # 5c. MARS-10 fit_principled_material bound directly onto a real Blender 5.3 Principled BSDF!
    gold_swatch = mars_diff_lookdev.render_principled_swatch(
        {"Base Color": [0.92, 0.74, 0.24, 1.0], "Roughness": 0.22, "Metallic": 0.96}, size=32,
    )
    fit = mars_diff_lookdev.fit_principled_material(gold_swatch, material_hint="brushed_gold")
    mat_fit = bpy.data.materials.new("FittedGold")
    if mat_fit.node_tree is None:
        mat_fit.use_nodes = True
    bsdf = mat_fit.node_tree.nodes["Principled BSDF"]
    for sock_name in ("Base Color", "Roughness", "Metallic", "IOR", "Specular IOR Level", "Coat Weight"):
        assert sock_name in bsdf.inputs, f"Socket {sock_name!r} missing on Blender 5.3 Principled BSDF"
        bsdf.inputs[sock_name].default_value = fit["params"][sock_name]
    record_check(
        "diff_lookdev_fit_principled_bound_to_live_bsdf",
        fit["disabled"] is False
        and fit["rmse"] < 0.05
        and fit["params"]["Metallic"] > 0.80
        and 0.08 < fit["params"]["Roughness"] < 0.45,
        rmse=fit["rmse"],
        metallic=fit["params"]["Metallic"],
        roughness=fit["params"]["Roughness"],
        elapsed_ms=fit["elapsed_ms"],
    )

    REPORT["timings_ms"]["section_5_aether_and_lookdev"] = round((time.perf_counter() - t0) * 1000.0, 2)


def main() -> None:
    t_all = time.perf_counter()
    try:
        test_01_forge_jit_zero_copy_and_bifrost()
        test_02_silicon_oracle_and_auto_settle_courtyard()
        test_03_hybrid_solid_and_silva_gpu()
        test_04_inverse_apvm_real_glb_roundtrip()
        test_05_aether_trace_and_diff_lookdev()
        REPORT["timings_ms"]["total"] = round((time.perf_counter() - t_all) * 1000.0, 2)
        REPORT["success"] = bool(REPORT["checks"]) and all(REPORT["checks"].values())
    except Exception:
        REPORT["error"] = traceback.format_exc()
        traceback.print_exc()
    finally:
        qa_dir = os.environ.get("ANGELO_QA_DIR")
        if qa_dir:
            out = Path(qa_dir)
            out.mkdir(parents=True, exist_ok=True)
            (out / "v400-mars-real-e2e.json").write_text(json.dumps(REPORT, indent=2, default=str), encoding="utf-8")

    passed = sum(1 for v in REPORT["checks"].values() if v)
    total = len(REPORT["checks"])
    print(f"V400_MARS_REAL_E2E_SUMMARY: {passed}/{total} checks passed in {REPORT['timings_ms'].get('total', 0.0)} ms")
    print("V400_MARS_REAL_E2E_TIMINGS:", json.dumps(REPORT["timings_ms"]))
    print("V400_MARS_REAL_E2E_OBSERVED:", json.dumps(REPORT["observed"], default=str))
    assert REPORT["success"], REPORT.get("error") or [k for k, v in REPORT["checks"].items() if not v]
    print("ANGELO_V400_MARS_REAL_E2E_OK")


if __name__ == "__main__":
    main()
