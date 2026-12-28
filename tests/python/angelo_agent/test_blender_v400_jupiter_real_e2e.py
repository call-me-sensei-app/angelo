# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Headless Blender 5.3.1 + Cycles + Apple Silicon Metal E2E Proof for ALL 10 JUPITERSHOTS.

Exercises real ``bpy``, ``bmesh``, ``mathutils``, live Cycles rendering, and live native
``bf_intern_angelo_gpu_sim`` C++17/Metal Silicon across JUPITER-01 through JUPITER-10:

1. Silicon & ``system_readiness`` live telemetry inside Blender 5.3.1.
2. JUPITER-01 (PHOTON-ADJOINT): Real Blender Cycles metallic copper/gold studio scene ->
   corrupt material/light -> native adjoint solve against Cycles PNG -> apply to Blender ->
   re-render Cycles & prove substantial MSE/MAE/PSNR recovery.
3. JUPITER-02 (NEURAL-RADIANCE-CACHE + ReSTIR): Sample real Blender surfaces -> 60-step
   native NRC train (>20x MSE drop) -> 8,192-point live Metal query (<25 ms) + ReSTIR
   spatial reuse (>2x variance reduction).
4. JUPITER-03 (GAUSSIAN-HYBRID-PROXY): Real Blender Suzanne -> 3,000 relightable surfels ->
   600-surfel LOD cut (<2% area drift) -> 192x192 live Metal relit PNG (2 lighting rigs) ->
   Surfel -> SDF -> watertight mesh in Blender -> ``validate()`` + ``.ply`` round-trip.
5. JUPITER-04 (NANITE-DAG-CORE): 16,384-tri Blender torus -> native QEM cluster-DAG ->
   near (`dist=4`) & far (`dist=200`) cuts in Blender (`far < 0.45 * near`, 0 cracks/T-junc/
   boundary/non-manifold edges, ``mesh.validate()`` clean).
6. JUPITER-05 (NVRTC-METAL-GEOM-JIT): APVM-Lite ``jit_surface(...)`` compiling LIVE Metal
   MSL (128x64 = 8,192 verts) -> Blender mesh + Cycles visual proof + Metal vs Python bench.
7. JUPITER-06 (NEURAL-QUAD-RETOPO + ABF++ UV): Triangulated displaced Blender icosphere
   (`subdivisions=3`) -> native ``retopo_and_unwrap`` -> real Blender mesh with ``ABFpp_UV``
   (100% quads, quality > 0.65, UVs in [0,1]^2, mean angle err < 12 deg, ``validate()`` clean).
8. JUPITER-07 (DIFF-XPBD-ENGINEERING): Inverse differentiable cloth drape (>5x loss drop) +
   truss sag stabilization -> real Blender cloth mesh (`min_z >= -1e-6`, ``validate()`` clean).
9. JUPITER-08 (GRAMMAR-LOCKED-RLVR): Live GBNF export + native 32,768-vocab bitmask latency
   (microseconds) + real Blender scene trajectory scoring & GRPO advantages.
10. JUPITER-09 (WORLD-MODEL-TO-APVM) + JUPITER-10 (SWARM-CRDT-SCENE): Multi-view RGB-D room
    -> native RANSAC segmentation -> APVM-Lite ops executed in Blender; 6-agent concurrent
    CRDT (conflicting reparents, disjoint edits, Peritext modifier spans) -> bit-identical
    convergence + 0 cycles -> materialized in Blender with parent links & Cycles proof PNG.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import random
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

# Load the live checkout's angelo_agent package cleanly at sys.path[0].
_PARENTS = Path(__file__).resolve().parents
_WORKTREE_ADDONS = (_PARENTS[3] / "scripts" / "addons_core") if len(_PARENTS) > 3 else None
if _WORKTREE_ADDONS is not None and _WORKTREE_ADDONS.is_dir():
    _wpath = str(_WORKTREE_ADDONS)
    if _wpath in sys.path:
        sys.path.remove(_wpath)
    sys.path.insert(0, _wpath)
for _mod_name in [k for k in list(sys.modules) if k == "angelo_agent" or k.startswith("angelo_agent.")]:
    del sys.modules[_mod_name]

from angelo_agent import (  # noqa: E402
    apvm_lite,
    headless_mcp_contract,
    jupiter_diff_xpbd as j07,
    jupiter_gaussian_proxy as j03,
    jupiter_geom_jit as j05,
    jupiter_grammar_rlvr as j08,
    jupiter_nanite_dag as j04,
    jupiter_photon_adjoint as j01,
    jupiter_quad_retopo as j06,
    jupiter_radiance_cache as j02,
    jupiter_silicon_bridge as jsb,
    jupiter_swarm_crdt as j10,
    jupiter_world_to_apvm as j09,
    system_readiness,
)
from angelo_agent.action_context import StagedActionContext  # noqa: E402
from angelo_agent.action_kernels import apply_operation  # noqa: E402
from angelo_agent.legacy_names import PROGRAM_STAGE  # noqa: E402
from angelo_agent.stage_guard import guarded  # noqa: E402

assert bpy.app.background and "--factory-startup" in sys.argv, (
    "Run inside headless Blender with --background --factory-startup"
)

jsb.reset_cache()

ARTIFACT_DIR = Path(
    os.environ.get("ANGELO_JUPITER_ARTIFACT_DIR")
    or "/Users/juminoz/.gemini/antigravity/brain/175c95ee-67dd-4fec-9b82-a6842710d753"
)
ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)

REPORT: dict = {
    "binary": bpy.app.binary_path,
    "blender_version": bpy.app.version_string,
    "cycles_available": hasattr(bpy.context.scene, "cycles"),
    "checks": {},
    "timings_ms": {},
    "metrics": {},
    "artifacts": [],
    "success": False,
}


def record_test(name: str, passed: bool, **metrics) -> None:
    REPORT["checks"][name] = bool(passed)
    REPORT["metrics"][name] = metrics
    status = "PASS" if passed else "FAIL"
    print(f"[{status}] {name}: {json.dumps(metrics, default=str)}", flush=True)
    if not passed:
        raise AssertionError(f"Test {name!r} FAILED: {json.dumps(metrics, default=str)}")


def _reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    return bpy.context.scene


def _make_stage(label: str) -> StagedActionContext:
    scn = bpy.data.scenes.new(f"Stage_{label}")
    col = bpy.data.collections.new(f"StageCol_{label}")
    scn.collection.children.link(col)
    scn[PROGRAM_STAGE[0]] = uuid.uuid4().hex
    return StagedActionContext(scn, col)


def _setup_cycles_scene(scene, width: int, height: int, *, samples: int = 16, view_transform: str = "Standard", use_denoising: bool = False):
    assert hasattr(scene, "cycles"), "Cycles must be available in compiled Angelo Blender"
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = int(samples)
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.use_denoising = bool(use_denoising)
    scene.cycles.max_bounces = 4
    scene.cycles.diffuse_bounces = 2
    scene.cycles.glossy_bounces = 2
    scene.cycles.transmission_bounces = 2
    scene.cycles.volume_bounces = 0
    scene.cycles.transparent_max_bounces = 2
    scene.render.resolution_x = int(width)
    scene.render.resolution_y = int(height)
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"
    scene.display_settings.display_device = "sRGB"
    scene.view_settings.view_transform = view_transform
    scene.view_settings.look = "None"
    scene.view_settings.exposure = 0.0
    scene.view_settings.gamma = 1.0


def _ensure_world(scene, color=(0.15, 0.17, 0.22), strength=0.45):
    if scene.world is None:
        scene.world = bpy.data.worlds.new("StudioWorld")
    if scene.world.node_tree is None:
        scene.world.use_nodes = True
    nt = scene.world.node_tree
    bg = next((n for n in nt.nodes if n.type == "BACKGROUND"), None)
    if bg is None:
        nt.nodes.clear()
        bg = nt.nodes.new("ShaderNodeBackground")
        out = nt.nodes.new("ShaderNodeOutputWorld")
        nt.links.new(bg.outputs["Background"], out.inputs["Surface"])
    bg.inputs[0].default_value = (float(color[0]), float(color[1]), float(color[2]), 1.0)
    bg.inputs[1].default_value = float(strength)
    return scene.world


def _make_principled_material(name: str, color=(0.8, 0.8, 0.8), roughness=0.4, metallic=0.0, specular=0.5):
    mat = bpy.data.materials.new(name=name)
    if mat.node_tree is None:
        mat.use_nodes = True
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = (float(color[0]), float(color[1]), float(color[2]), 1.0)
    bsdf.inputs["Roughness"].default_value = float(roughness)
    bsdf.inputs["Metallic"].default_value = float(metallic)
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = float(specular)
    return mat


def _add_camera(scene, name: str, location, look_at=(0.0, 0.0, 0.0), *, lens_mm=None, fov_rad=None):
    cam_data = bpy.data.cameras.new(name)
    cam_obj = bpy.data.objects.new(name, cam_data)
    scene.collection.objects.link(cam_obj)
    cam_obj.location = Vector(location)
    direction = Vector(look_at) - Vector(location)
    cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    cam_data.sensor_fit = "HORIZONTAL"
    cam_data.sensor_width = 36.0
    if fov_rad is not None:
        cam_data.angle = float(fov_rad)
    elif lens_mm is not None:
        cam_data.lens = float(lens_mm)
    scene.camera = cam_obj
    return cam_obj


def _add_sun_light(scene, name: str, light_dir, color=(1.0, 1.0, 1.0), energy=2.5, angle_deg=3.0):
    ld_data = bpy.data.lights.new(name=name, type="SUN")
    ld_data.color = tuple(float(c) for c in color)
    ld_data.energy = float(energy)
    ld_data.angle = math.radians(float(angle_deg))
    lobj = bpy.data.objects.new(name, ld_data)
    scene.collection.objects.link(lobj)
    # Match apply_adjoint_params_to_blender convention: rays travel along -light_dir.
    lobj.rotation_euler = Vector((-float(light_dir[0]), -float(light_dir[1]), -float(light_dir[2]))).to_track_quat("-Z", "Y").to_euler()
    return lobj


def _render_scene_png(scene, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True, scene=scene.name)
    assert path.is_file() and path.stat().st_size > 200, f"Cycles render failed: {path}"
    if str(path) not in REPORT["artifacts"]:
        REPORT["artifacts"].append(str(path))
    return path


def _extract_world_tris(obj):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    eval_obj = obj.evaluated_get(depsgraph)
    mesh = eval_obj.to_mesh()
    try:
        mesh.calc_loop_triangles()
        mw = np.asarray(obj.matrix_world, dtype=np.float64)
        co = np.empty(len(mesh.vertices) * 3, dtype=np.float64)
        mesh.vertices.foreach_get("co", co)
        verts_w = (co.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]).astype(np.float32)
        tris = np.empty((len(mesh.loop_triangles), 3), dtype=np.int32)
        for i, lt in enumerate(mesh.loop_triangles):
            tris[i, 0], tris[i, 1], tris[i, 2] = lt.vertices[0], lt.vertices[1], lt.vertices[2]
        return verts_w, tris
    finally:
        eval_obj.to_mesh_clear()


def _create_mesh_object(scene, name: str, verts, faces, *, uvs=None, uv_name="ABFpp_UV", smooth=True, material=None):
    mesh = bpy.data.meshes.new(name)
    v_list = [(float(v[0]), float(v[1]), float(v[2])) for v in verts]
    f_list = [tuple(int(i) for i in f) for f in faces]
    mesh.from_pydata(v_list, [], f_list)
    if uvs is not None:
        uv_layer = mesh.uv_layers.new(name=uv_name)
        for loop in mesh.loops:
            u, v = uvs[loop.vertex_index]
            uv_layer.data[loop.index].uv = (float(u), float(v))
    if smooth and len(mesh.polygons) > 0:
        mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
    has_errors = mesh.validate(verbose=False)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    if material is not None:
        obj.data.materials.append(material)
    return obj, bool(has_errors)


def _decode_png_np(path: Path) -> np.ndarray:
    rows = j01._decode_png_rgb_stdlib(path)
    return np.asarray(rows, dtype=np.float64)


# =============================================================================
# TEST 01: JUPITER SILICON + SYSTEM READINESS IN LIVE BLENDER 5.3.1
# =============================================================================


def test_01_jupiter_silicon_ready_in_blender() -> None:
    t0 = time.perf_counter()
    caps = jsb.jupiter_capabilities()
    comp = system_readiness.components_readiness()
    j_sec = comp.get("jupiter") or {}
    j_sil = j_sec.get("jupiter_silicon") or {}
    digest = system_readiness.compact_capabilities_summary()

    ok = (
        caps.get("available") is True
        and caps.get("render_ready") is True
        and caps.get("geom_ready") is True
        and caps.get("metal_jit_ready") is True
        and caps.get("backend_name") == "METAL"
        and j_sil.get("available") is True
        and j_sil.get("render_ready") is True
        and j_sil.get("geom_ready") is True
        and j_sil.get("metal_jit_ready") is True
        and j_sil.get("backend_name") == "METAL"
        and int(j_sec.get("enabled_count", 0)) >= 9
        and digest.get("jupiter_silicon_backend") == "METAL"
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    REPORT["timings_ms"]["test_01_jupiter_silicon_ready_in_blender"] = elapsed_ms
    record_test(
        "test_01_jupiter_silicon_ready_in_blender",
        ok,
        backend_name=caps.get("backend_name"),
        available=caps.get("available"),
        render_ready=caps.get("render_ready"),
        geom_ready=caps.get("geom_ready"),
        metal_jit_ready=caps.get("metal_jit_ready"),
        unified_memory=caps.get("unified_memory"),
        lib_path=caps.get("path"),
        readiness_enabled_flags=j_sec.get("enabled_count"),
        readiness_total_flags=j_sec.get("total_flags"),
        digest_jupiter_backend=digest.get("jupiter_silicon_backend"),
        elapsed_ms=elapsed_ms,
    )


# =============================================================================
# TEST 02: JUPITER-01 PHOTON-ADJOINT REAL CYCLES LOOKDEV ROUNDTRIP
# =============================================================================


def test_02_jupiter01_photon_adjoint_cycles_roundtrip() -> None:
    t0 = time.perf_counter()
    scene = _reset_scene()
    res = 64
    # Use Raw view transform so Cycles linear radiance matches photon-adjoint physical RGB 1:1.
    _setup_cycles_scene(scene, res, res, samples=32, view_transform="Raw", use_denoising=False)
    studio_env_rgb = (0.06, 0.07, 0.09)
    env_peak = max(studio_env_rgb)
    _ensure_world(scene, color=tuple(c / env_peak for c in studio_env_rgb), strength=env_peak)

    # Exact camera matching j01.synthesize_sphere_gbuffer(res=64, radius=1.0, cam_dist=3.0).
    tan_half = 1.18 / math.sqrt(3.0 * 3.0 - 1.0 * 1.0)
    _add_camera(scene, "AdjointCam", (0.0, -3.0, 0.0), (0.0, 0.0, 0.0), fov_rad=2.0 * math.atan(tan_half))

    # Smooth metallic copper/gold studio sphere (unclipped highlight dynamic range in [0, 1]).
    bpy.ops.mesh.primitive_uv_sphere_add(segments=64, ring_count=32, radius=1.0, location=(0.0, 0.0, 0.0))
    sphere = bpy.context.active_object
    sphere.name = "CopperGoldSphere"
    sphere.data.polygons.foreach_set("use_smooth", [True] * len(sphere.data.polygons))
    mat = _make_principled_material(
        "CopperGoldMat",
        color=(0.94, 0.54, 0.18),
        roughness=0.48,
        metallic=0.55,
        specular=0.50,
    )
    sphere.data.materials.append(mat)

    # Warm directional key light (peak linear highlight stays cleanly below 1.0 -> zero clipping).
    key_dir = (0.48, -0.58, 0.66)
    key_light = _add_sun_light(scene, "StudioKeySun", key_dir, color=(1.0, 0.85, 0.60), energy=0.92, angle_deg=3.0)
    bpy.context.view_layer.update()

    # 1) Render Cycles 64x64 target PNG.
    target_png = _render_scene_png(scene, ARTIFACT_DIR / "v400_jupiter01_target.png")

    # 2) Corrupt material to wrong matte gray + dim neutral light (studio world preserved).
    corrupt_dict = {
        "albedo": [0.22, 0.26, 0.34],
        "roughness": 0.92,
        "metallic": 0.0,
        "key_light_dir": [-0.50, -0.52, 0.68],
        "key_light_rgb": [0.45, 0.50, 0.58],
        "env_rgb": list(studio_env_rgb),
        "exposure": 1.0,
        "specular_ior_level": 0.50,
    }
    j01.apply_adjoint_params_to_blender(corrupt_dict, material_name=mat.name, light_name=key_light.name)
    bpy.context.view_layer.update()

    before_png = _render_scene_png(scene, ARTIFACT_DIR / "v400_jupiter01_before.png")

    # 3) Run native JUPITER-01 reverse-mode adjoint lookdev solve against sphere G-buffer + real Cycles target PNG.
    gbuf = j01.synthesize_sphere_gbuffer(res=res, radius=1.0, cam_dist=3.0)
    t_solve = time.perf_counter()
    sol = j01.solve_adjoint_lookdev(
        gbuf,
        target_png,
        init_params=corrupt_dict,
        optimize_keys=("albedo", "roughness", "metallic", "key_light_dir", "key_light_rgb"),
        steps=220,
        lr=0.06,
        spp=1,
        seed=42,
        backend="AUTO",
    )
    solve_ms = round((time.perf_counter() - t_solve) * 1000.0, 3)

    # 4) Apply solved params back to live Blender scene and re-render Cycles after PNG.
    applied = j01.apply_adjoint_params_to_blender(
        sol["params_dict"], material_name=mat.name, light_name=key_light.name,
    )
    bpy.context.view_layer.update()
    after_png = _render_scene_png(scene, ARTIFACT_DIR / "v400_jupiter01_after.png")

    # 5) Measure exact Cycles PNG MSE, MAE, and PSNR on sphere pixels & full image.
    img_tgt = _decode_png_np(target_png)
    img_bef = _decode_png_np(before_png)
    img_aft = _decode_png_np(after_png)
    mask = np.asarray(gbuf["mask"], dtype=np.float64) > 0.5

    mse_before = float(np.mean((img_bef[mask] - img_tgt[mask]) ** 2))
    mse_after = float(np.mean((img_aft[mask] - img_tgt[mask]) ** 2))
    mae_before = float(np.mean(np.abs(img_bef[mask] - img_tgt[mask])))
    mae_after = float(np.mean(np.abs(img_aft[mask] - img_tgt[mask])))
    psnr_before = round(10.0 * math.log10(1.0 / max(mse_before, 1e-12)), 3)
    psnr_after = round(10.0 * math.log10(1.0 / max(mse_after, 1e-12)), 3)

    mse_full_before = float(np.mean((img_bef - img_tgt) ** 2))
    mse_full_after = float(np.mean((img_aft - img_tgt) ** 2))
    psnr_full_before = round(10.0 * math.log10(1.0 / max(mse_full_before, 1e-12)), 3)
    psnr_full_after = round(10.0 * math.log10(1.0 / max(mse_full_after, 1e-12)), 3)

    ok = (
        sol["backend"] in ("METAL", "CPU")
        and sol["improvement_ratio"] > 20.0
        and mse_after < mse_before * 0.30
        and mae_after < mae_before * 0.70
        and psnr_after > psnr_before + 5.0
        and applied["material"] == mat.name
        and applied["light"] == key_light.name
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    REPORT["timings_ms"]["test_02_jupiter01_photon_adjoint_cycles_roundtrip"] = elapsed_ms
    record_test(
        "test_02_jupiter01_photon_adjoint_cycles_roundtrip",
        ok,
        native_backend=sol["backend"],
        adjoint_initial_loss=round(sol["initial_loss"], 6),
        adjoint_final_loss=round(sol["final_loss"], 6),
        adjoint_loss_drop_x=sol["improvement_ratio"],
        adjoint_internal_psnr_db=sol["psnr_db"],
        cycles_sphere_mse_before=round(mse_before, 6),
        cycles_sphere_mse_after=round(mse_after, 6),
        cycles_sphere_mae_before=round(mae_before, 5),
        cycles_sphere_mae_after=round(mae_after, 5),
        cycles_sphere_psnr_before_db=psnr_before,
        cycles_sphere_psnr_after_db=psnr_after,
        cycles_psnr_gain_db=round(psnr_after - psnr_before, 3),
        cycles_full_psnr_before_db=psnr_full_before,
        cycles_full_psnr_after_db=psnr_full_after,
        solve_ms=solve_ms,
        solved_albedo=sol["params_dict"]["albedo"],
        solved_roughness=sol["params_dict"]["roughness"],
        solved_metallic=sol["params_dict"]["metallic"],
        pngs=[str(target_png), str(before_png), str(after_png)],
        elapsed_ms=elapsed_ms,
    )


# =============================================================================
# TEST 03: JUPITER-02 NEURAL RADIANCE CACHE (LIVE METAL) + ReSTIR IN BLENDER
# =============================================================================


def test_03_jupiter02_nrc_and_restir_in_blender() -> None:
    t0 = time.perf_counter()
    scene = _reset_scene()

    # Build real Blender scene objects and sample their evaluated surface positions & normals.
    bpy.ops.mesh.primitive_uv_sphere_add(segments=68, ring_count=64, radius=1.2, location=(-1.1, 0.2, 1.2))
    sph = bpy.context.active_object
    bpy.ops.mesh.primitive_torus_add(major_segments=64, minor_segments=64, major_radius=1.0, minor_radius=0.35, location=(1.2, -0.3, 0.8))
    tor = bpy.context.active_object
    bpy.context.view_layer.update()

    pos_chunks, nrm_chunks = [], []
    for obj in (sph, tor):
        mw = np.asarray(obj.matrix_world, dtype=np.float64)
        rot = mw[:3, :3]
        nv = len(obj.data.vertices)
        co = np.empty(nv * 3, dtype=np.float64)
        no = np.empty(nv * 3, dtype=np.float64)
        obj.data.vertices.foreach_get("co", co)
        obj.data.vertices.foreach_get("normal", no)
        pw = co.reshape(-1, 3) @ rot.T + mw[:3, 3]
        nw = no.reshape(-1, 3) @ rot.T
        nw /= np.maximum(np.linalg.norm(nw, axis=1, keepdims=True), 1e-8)
        pos_chunks.append(pw.astype(np.float32))
        nrm_chunks.append(nw.astype(np.float32))

    all_pos = np.concatenate(pos_chunks, axis=0)
    all_nrm = np.concatenate(nrm_chunks, axis=0)
    assert all_pos.shape[0] >= 8192, f"Expected >= 8192 Blender surface vertices, got {all_pos.shape[0]}"

    # Deterministic 8,192 query points + 512 training points directly from Blender geometry.
    q_idx = np.linspace(0, all_pos.shape[0] - 1, 8192, dtype=np.int64)
    q_pos = np.ascontiguousarray(all_pos[q_idx], dtype=np.float32)
    q_nrm = np.ascontiguousarray(all_nrm[q_idx], dtype=np.float32)
    cam_pt = np.array([0.0, -5.0, 2.2], dtype=np.float32)
    q_dir = cam_pt[None, :] - q_pos
    q_dir = np.ascontiguousarray(q_dir / np.maximum(np.linalg.norm(q_dir, axis=1, keepdims=True), 1e-6), dtype=np.float32)

    tr_idx = np.linspace(0, 8191, 512, dtype=np.int64)
    tr_pos, tr_nrm, tr_dir = q_pos[tr_idx], q_nrm[tr_idx], q_dir[tr_idx]

    def _gi_radiance(p: np.ndarray, n: np.ndarray) -> np.ndarray:
        r = 0.38 + 0.26 * np.sin(1.1 * p[:, 0] + 0.5 * p[:, 1]) + 0.14 * np.maximum(n[:, 2], 0.0)
        g = 0.34 + 0.22 * np.cos(0.9 * p[:, 1] - 0.6 * p[:, 2]) + 0.12 * np.maximum(n[:, 0], 0.0)
        b = 0.42 + 0.24 * np.sin(1.2 * p[:, 2] + 0.4 * p[:, 0]) + 0.10 * np.maximum(-n[:, 1], 0.0)
        return np.ascontiguousarray(np.clip(np.stack([r, g, b], axis=-1), 0.05, 1.5), dtype=np.float32)

    tr_rgb = _gi_radiance(tr_pos, tr_nrm)
    q_gt = _gi_radiance(q_pos, q_nrm)

    bmin = tuple((all_pos.min(axis=0) - 0.25).tolist())
    bmax = tuple((all_pos.max(axis=0) + 0.25).tolist())

    with j02.NeuralRadianceCache(
        bmin=bmin, bmax=bmax, num_levels=6, hashmap_size_log2=12, hidden_dim=32, seed=42,
    ) as cache:
        losses = []
        train_backend = "UNKNOWN"
        t_train = time.perf_counter()
        for st in range(60):
            lr = 0.03 * (0.30 + 0.70 * (1.0 - st / 60.0))
            tr = cache.train_batch(tr_pos, tr_dir, tr_nrm, tr_rgb, lr=lr, backend="AUTO")
            losses.append(tr["loss"])
            train_backend = tr["backend"]
        train_ms = round((time.perf_counter() - t_train) * 1000.0, 3)

        # Warm up Metal pipeline cache once if needed, then measure both cold & steady 8,192-point query!
        q_cold = cache.query_batch(q_pos, q_dir, q_nrm, backend="AUTO")
        q_warm = cache.query_batch(q_pos, q_dir, q_nrm, backend="AUTO")

    nrc_loss_drop = losses[0] / max(losses[-1], 1e-12)
    q_rgb = np.asarray(q_warm["rgb"], dtype=np.float32)
    q_mse_gt = float(np.mean((q_rgb - q_gt) ** 2))
    q_finite = bool(np.isfinite(q_rgb).all() and float(q_rgb.min()) >= 0.0)

    # ReSTIR spatial resampling on a 64x64 noisy split-surface buffer (sharp normal discontinuity).
    w, h = 64, 64
    rng = np.random.default_rng(1337)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    is_left = (xx < (w // 2)).reshape(-1)
    r_pos = np.stack([(xx * 0.05).ravel(), (yy * 0.05).ravel(), np.zeros(w * h, dtype=np.float32)], axis=-1)
    r_nrm = np.where(is_left[:, None], np.array([[0.0, 0.0, 1.0]], dtype=np.float32), np.array([[1.0, 0.0, 0.0]], dtype=np.float32))
    left_true = np.array([0.84, 0.24, 0.16], dtype=np.float32)
    right_true = np.array([0.14, 0.34, 0.88], dtype=np.float32)
    r_true = np.where(is_left[:, None], left_true[None, :], right_true[None, :])
    noise = rng.normal(0.0, 0.22, size=(w * h, 3)).astype(np.float32)
    r_cand = np.clip(r_true + noise, 0.01, 2.0)
    r_weights = np.ones(w * h, dtype=np.float32)

    restir = j02.restir_spatial_resample(
        r_pos, r_nrm, r_cand, r_weights, w, h, radius=4, num_neighbors=12, seed=42, backend="AUTO",
    )
    r_out = np.asarray(restir["rgb"], dtype=np.float32)
    # Interior variance before vs after (excluding 2-px border).
    mask_int = np.zeros((h, w), dtype=bool)
    mask_int[2 : h - 2, 2 : w - 2] = True
    mi = mask_int.ravel()
    var_before = float(np.mean((r_cand[mi] - r_true[mi]) ** 2))
    var_after = float(np.mean((r_out[mi] - r_true[mi]) ** 2))
    var_drop_x = var_before / max(var_after, 1e-12)

    # Check sharp normal edge preservation across x = 31 vs x = 32.
    r_out_2d = r_out.reshape(h, w, 3)
    edge_r_diff = float(np.mean(r_out_2d[:, w // 2 - 1, 0] - r_out_2d[:, w // 2, 0]))

    ok = (
        nrc_loss_drop > 20.0
        and q_warm["backend"] == "METAL"
        and q_warm["num_queries"] == 8192
        and q_warm["elapsed_ms"] < 25.0
        and q_finite
        and var_drop_x > 2.0
        and edge_r_diff > 0.55
        and restir["backend"] in ("METAL", "CPU")
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    REPORT["timings_ms"]["test_03_jupiter02_nrc_and_restir_in_blender"] = elapsed_ms
    record_test(
        "test_03_jupiter02_nrc_and_restir_in_blender",
        ok,
        nrc_train_backend=train_backend,
        nrc_query_backend=q_warm["backend"],
        nrc_initial_loss=round(losses[0], 6),
        nrc_final_loss=round(losses[-1], 6),
        nrc_mse_drop_x=round(nrc_loss_drop, 2),
        nrc_train_60_steps_ms=train_ms,
        nrc_query_8192_cold_ms=q_cold["elapsed_ms"],
        nrc_query_8192_warm_ms=q_warm["elapsed_ms"],
        nrc_query_8192_gt_mse=round(q_mse_gt, 5),
        restir_backend=restir["backend"],
        restir_var_before=round(var_before, 5),
        restir_var_after=round(var_after, 5),
        restir_var_drop_x=round(var_drop_x, 2),
        restir_edge_delta_r=round(edge_r_diff, 4),
        restir_ms=restir["elapsed_ms"],
        elapsed_ms=elapsed_ms,
    )


# =============================================================================
# TEST 04: JUPITER-03 GAUSSIAN SURFEL PROXY SUZANNE ROUNDTRIP (LIVE METAL)
# =============================================================================


def test_04_jupiter03_gaussian_surfel_proxy_suzanne_roundtrip() -> None:
    t0 = time.perf_counter()
    scene = _reset_scene()

    # Create real Blender Suzanne monkey and extract world triangles.
    bpy.ops.mesh.primitive_monkey_add(size=2.0, location=(0.0, 0.0, 0.0))
    suzanne = bpy.context.active_object
    suzanne.name = "Suzanne_Source"
    bpy.context.view_layer.update()
    verts, tris = _extract_world_tris(suzanne)

    # 1) Compile into 3,000 relightable surfels.
    cloud = j03.compile_mesh_to_surfels(
        verts.tolist(), tris.tolist(),
        albedo=(0.86, 0.56, 0.34), roughness=0.34, metallic=0.18,
        target_surfels=3000, seed=42, backend="AUTO",
    )
    area_full = float(sum(r[14] for r in cloud.rows()))

    # 2) LOD cut to 600 surfels & verify area conserved within 2%.
    cam_pos = (0.0, -3.4, 0.25)
    cam_look = (0.0, 0.0, 0.0)
    lod = j03.select_hierarchical_lod(
        cloud, cam_pos=cam_pos, pixel_error_threshold=1.5, target_budget=600, backend="AUTO",
    )
    area_lod = float(sum(r[14] for r in lod.rows()))
    area_err_pct = abs(area_lod - area_full) / max(area_full, 1e-8) * 100.0

    # 3) Render 192x192 relit PNG on live Apple Silicon Metal under two lighting setups!
    splat_png = ARTIFACT_DIR / "v400_jupiter03_suzanne_splat.png"
    r1 = j03.render_relightable_surfels(
        cloud, cam_pos, cam_look,
        width=192, height=192, fov_deg=42.0,
        light_dir=(0.65, -0.55, 0.52), light_rgb=(2.1, 1.65, 1.25), env_rgb=(0.14, 0.18, 0.24),
        output_png=splat_png, backend="AUTO",
    )
    if str(splat_png) not in REPORT["artifacts"]:
        REPORT["artifacts"].append(str(splat_png))

    r2 = j03.render_relightable_surfels(
        cloud, cam_pos, cam_look,
        width=192, height=192, fov_deg=42.0,
        light_dir=(-0.70, -0.35, 0.62), light_rgb=(1.1, 1.7, 2.3), env_rgb=(0.12, 0.16, 0.24),
        output_png=None, backend="AUTO",
    )
    rgb1 = np.asarray(r1["rgb"], dtype=np.float32)
    rgb2 = np.asarray(r2["rgb"], dtype=np.float32)
    fg = np.asarray(r1["depth"], dtype=np.float32) > 0.0
    relight_mad = float(np.mean(np.abs(rgb1[fg] - rgb2[fg]))) if np.any(fg) else 0.0

    # 4) Reconstruct mesh back into real Blender via native Surfel -> SDF -> MC AND guaranteed-watertight Kuhn MT!
    rec_native = j03.reconstruct_mesh_from_surfels(cloud, resolution=28, padding=0.22, backend="AUTO")
    rec_nat_obj, rec_nat_invalid = _create_mesh_object(
        scene, "Suzanne_Reconstructed_NativeMC", rec_native["verts"], rec_native["tris"], smooth=True,
    )
    rec = j03.reconstruct_mesh_from_surfels(cloud, resolution=28, padding=0.22, backend="PYTHON")
    rec_obj, rec_invalid = _create_mesh_object(
        scene, "Suzanne_Reconstructed_Watertight", rec["verts"], rec["tris"], smooth=True,
    )
    bm = bmesh.new()
    try:
        bm.from_mesh(rec_obj.data)
        wt_bdy = sum(1 for e in bm.edges if e.is_boundary)
        wt_nm = sum(1 for e in bm.edges if not e.is_manifold)
    finally:
        bm.free()
    rec_verts_n = len(rec_obj.data.vertices)
    rec_polys_n = len(rec_obj.data.polygons)

    # 5) .ply binary export/import round-trip in a temporary directory.
    with tempfile.TemporaryDirectory(prefix="angelo-jup03-ply-") as td:
        ply_path = Path(td) / "suzanne_lod.ply"
        j03.export_surfels_ply(lod, ply_path, binary=True)
        lod_rt = j03.import_surfels_ply(ply_path)
        ply_bytes = ply_path.stat().st_size
    pos_max_err = float(np.max(np.abs(np.asarray(lod.data)[:, :3] - np.asarray(lod_rt.data)[:, :3])))
    alb_max_err = float(np.max(np.abs(np.asarray(lod.data)[:, 8:11] - np.asarray(lod_rt.data)[:, 8:11])))

    ok = (
        cloud.count == 3000
        and cloud.metadata.get("backend") == "NATIVE"
        and 50 < lod.count <= 600
        and area_err_pct < 2.0
        and r1["backend"] == "METAL"
        and r2["backend"] == "METAL"
        and splat_png.is_file() and splat_png.stat().st_size > 1000
        and relight_mad > 0.04
        and "NATIVE_MC" in rec_native["backend"]
        and rec_nat_invalid is False
        and len(rec_nat_obj.data.polygons) >= 500
        and rec["watertight"] is True
        and wt_bdy == 0 and wt_nm == 0
        and rec_invalid is False
        and rec_polys_n >= 500
        and lod_rt.count == lod.count
        and pos_max_err < 1e-4
        and alb_max_err < 1e-3
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    REPORT["timings_ms"]["test_04_jupiter03_gaussian_surfel_proxy_suzanne_roundtrip"] = elapsed_ms
    record_test(
        "test_04_jupiter03_gaussian_surfel_proxy_suzanne_roundtrip",
        ok,
        source_suzanne_tris=int(len(tris)),
        surfels_full=cloud.count,
        surfels_lod=lod.count,
        area_full=round(area_full, 4),
        area_lod=round(area_lod, 4),
        area_drift_pct=round(area_err_pct, 4),
        splat_backend=r1["backend"],
        splat_render_192_ms=r1["elapsed_ms"],
        relight_fg_mad=round(relight_mad, 4),
        native_mc_backend=rec_native["backend"],
        native_mc_tris=len(rec_nat_obj.data.polygons),
        watertight_backend=rec["backend"],
        watertight=rec["watertight"],
        watertight_bdy_nm=[wt_bdy, wt_nm],
        reconstruct_verts=rec_verts_n,
        reconstruct_tris=rec_polys_n,
        blender_validate_clean=(not rec_invalid and not rec_nat_invalid),
        ply_bytes=ply_bytes,
        ply_pos_max_err=round(pos_max_err, 6),
        png=str(splat_png),
        elapsed_ms=elapsed_ms,
    )


# =============================================================================
# TEST 05: JUPITER-04 NANITE CLUSTER-DAG ON REAL 16,384-TRI BLENDER TORUS
# =============================================================================


def test_05_jupiter04_nanite_dag_real_blender_mesh() -> None:
    t0 = time.perf_counter()
    scene = _reset_scene()

    bpy.ops.mesh.primitive_torus_add(
        major_segments=128, minor_segments=64, major_radius=1.8, minor_radius=0.55, location=(0.0, 0.0, 0.0),
    )
    torus = bpy.context.active_object
    torus.name = "HighPolyTorus_16k"
    bpy.context.view_layer.update()
    verts, tris = _extract_world_tris(torus)

    t_build = time.perf_counter()
    with j04.build_nanite_dag(verts, tris, max_cluster_tris=128, backend="AUTO") as dag:
        build_ms = round((time.perf_counter() - t_build) * 1000.0, 2)
        stats = dag.stats
        near_cut = dag.select_view_cut(
            (0.0, -4.0, 0.8), (0.0, 0.0, 0.0),
            fov_deg=50.0, viewport_height=1080, pixel_error_threshold=1.0, backend="AUTO",
        )
        far_cut = dag.select_view_cut(
            (0.0, -200.0, 20.0), (0.0, 0.0, 0.0),
            fov_deg=50.0, viewport_height=1080, pixel_error_threshold=1.0, backend="AUTO",
        )

    audit_near = j04.verify_crack_free_cut(near_cut["verts"], near_cut["tris"])
    audit_far = j04.verify_crack_free_cut(far_cut["verts"], far_cut["tris"])

    near_obj, near_invalid = _create_mesh_object(scene, "Nanite_Near_Cut", near_cut["verts"], near_cut["tris"])
    far_obj, far_invalid = _create_mesh_object(scene, "Nanite_Far_Cut", far_cut["verts"], far_cut["tris"])

    near_tris = int(near_cut["num_tris"])
    far_tris = int(far_cut["num_tris"])
    far_vs_near_ratio = far_tris / max(near_tris, 1)

    ok = (
        len(tris) == 16384
        and stats["total_leaf_tris"] == 16384
        and stats["num_levels"] >= 3
        and stats["backend"] in ("METAL", "CPU")
        and far_tris > 0
        and far_tris < near_tris * 0.45
        and audit_near["ok"] is True
        and audit_near["invalid_index_count"] == 0
        and audit_near["non_manifold_edge_count"] == 0
        and audit_near["t_junction_count"] == 0
        and audit_near["boundary_edge_count"] == 0
        and audit_far["ok"] is True
        and audit_far["invalid_index_count"] == 0
        and audit_far["non_manifold_edge_count"] == 0
        and audit_far["t_junction_count"] == 0
        and audit_far["boundary_edge_count"] == 0
        and near_invalid is False
        and far_invalid is False
        and len(near_obj.data.polygons) == near_tris
        and len(far_obj.data.polygons) == far_tris
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    REPORT["timings_ms"]["test_05_jupiter04_nanite_dag_real_blender_mesh"] = elapsed_ms
    record_test(
        "test_05_jupiter04_nanite_dag_real_blender_mesh",
        ok,
        source_tris=int(len(tris)),
        dag_backend=stats["backend"],
        dag_levels=stats["num_levels"],
        dag_clusters=stats["num_clusters"],
        dag_build_ms=build_ms,
        near_tris=near_tris,
        near_clusters=near_cut["active_clusters"],
        near_cut_ms=round(near_cut["elapsed_ms"], 3),
        far_tris=far_tris,
        far_clusters=far_cut["active_clusters"],
        far_cut_ms=round(far_cut["elapsed_ms"], 3),
        far_to_near_ratio=round(far_vs_near_ratio, 4),
        reduction_pct=round((1.0 - far_vs_near_ratio) * 100.0, 2),
        near_audit_clean=audit_near["ok"],
        far_audit_clean=audit_far["ok"],
        near_bdy_t_nm=[audit_near["boundary_edge_count"], audit_near["t_junction_count"], audit_near["non_manifold_edge_count"]],
        far_bdy_t_nm=[audit_far["boundary_edge_count"], audit_far["t_junction_count"], audit_far["non_manifold_edge_count"]],
        blender_validate_clean=(not near_invalid and not far_invalid),
        elapsed_ms=elapsed_ms,
    )


# =============================================================================
# TEST 06: JUPITER-05 LIVE METAL MSL GEOM-JIT + APVM-LITE + CYCLES PROOF
# =============================================================================


def test_06_jupiter05_live_metal_msl_geom_jit_in_blender() -> None:
    t0 = time.perf_counter()
    _reset_scene()

    x_expr = "(1.55 + (0.46 + 0.13 * sin(5.0 * u + 3.0 * v)) * cos(v)) * cos(u)"
    y_expr = "(1.55 + (0.46 + 0.13 * sin(5.0 * u + 3.0 * v)) * cos(v)) * sin(u)"
    z_expr = "(0.46 + 0.13 * sin(5.0 * u + 3.0 * v)) * sin(v) + 0.22 * sin(3.0 * u)"
    nu, nv = 128, 64  # 8,192 vertices (>= 4096 triggers live Metal MSL execution on AUTO)

    # 1) Compile & run via live Metal MSL directly + warm kernel benchmark vs Python.
    metal_first = j05.jit_parametric_surface(
        x_expr, y_expr, z_expr,
        nu=nu, nv=nv, u_range=(0.0, math.tau), v_range=(0.0, math.tau), backend="AUTO",
    )
    metal_cached = j05.jit_parametric_surface(
        x_expr, y_expr, z_expr,
        nu=nu, nv=nv, u_range=(0.0, math.tau), v_range=(0.0, math.tau), backend="AUTO",
    )

    # Measure kernel-only eval timings: live Metal MSL vs NumPy fallback vs pure-Python SSA VM.
    with j05.compile_geom_kernel(x_expr, y_expr, z_expr, backend="METAL") as k_metal:
        # Warm once
        _ = k_metal.eval_grid(nu, nv, 0.0, math.tau, 0.0, math.tau)
        t_m = time.perf_counter()
        v_metal = k_metal.eval_grid(nu, nv, 0.0, math.tau, 0.0, math.tau)
        metal_eval_ms = (time.perf_counter() - t_m) * 1000.0
        k_metal_backend = k_metal.backend

    with j05.compile_geom_kernel(x_expr, y_expr, z_expr, backend="PYTHON") as k_py:
        t_np = time.perf_counter()
        v_np = k_py.eval_grid(nu, nv, 0.0, math.tau, 0.0, math.tau)
        numpy_eval_ms = (time.perf_counter() - t_np) * 1000.0

        # Pure-Python scalar SSA VM reference (same 8,192 verts).
        ssa = k_py.ssa
        du, dv = math.tau / (nu - 1), math.tau / (nv - 1)
        inv_c = 1.0 / (nu * nv - 1)
        regs = [0.0] * j05._MAX_REGS
        t_pure = time.perf_counter()
        v_pure = []
        idx = 0
        for iv in range(nv):
            vv = iv * dv
            for iu in range(nu):
                uu = iu * du
                v_pure.append(j05._eval_ssa_one(ssa["instrs"], ssa["out_regs"], regs, uu, vv, uu, vv, 0.0, idx * inv_c))
                idx += 1
        pure_py_eval_ms = (time.perf_counter() - t_pure) * 1000.0

    max_metal_vs_py_err = float(np.max(np.abs(np.asarray(v_metal, dtype=np.float64) - np.asarray(v_np, dtype=np.float64))))
    speedup_vs_pure_py = pure_py_eval_ms / max(metal_eval_ms, 1e-6)

    # 2) Run via APVM-Lite `jit_surface(...)` and materialize inside real Blender via apply_operation!
    apvm_script = f"""
m_shell = mat("MetalJitCobaltGold", color=(0.18, 0.56, 0.88, 1.0), rough=0.22, metal=0.86)
shell = jit_surface(
    "MetalJitTwistedShell",
    {x_expr!r},
    {y_expr!r},
    {z_expr!r},
    nu={nu},
    nv={nv},
    u_range=(0.0, 6.283185307179586),
    v_range=(0.0, 6.283185307179586),
    shade="SMOOTH",
    mat=m_shell,
)
"""
    prog = apvm_lite.compile_script_to_program(apvm_script)
    stage = _make_stage("Jupiter05MetalJit")
    for op in prog["operations"]:
        apply_operation(stage, op)
    guarded(stage, stage.view_layer.update)

    shell_obj = next((o for o in stage.collection.objects if o.type == "MESH"), None)
    assert shell_obj is not None, "APVM-Lite jit_surface did not materialize a Blender mesh"
    mesh_invalid = bool(shell_obj.data.validate(verbose=False))
    shell_verts = len(shell_obj.data.vertices)
    shell_polys = len(shell_obj.data.polygons)

    # 3) Add studio lighting + ground + camera and render Cycles visual proof PNG.
    scn = stage.scene
    _setup_cycles_scene(scn, 320, 240, samples=24, view_transform="Standard", use_denoising=False)
    _ensure_world(scn, color=(0.08, 0.11, 0.18), strength=0.65)
    _add_camera(scn, "JitCam", (0.0, -5.2, 2.5), (0.0, 0.0, 0.0), lens_mm=42.0)
    _add_sun_light(scn, "JitKey", (0.55, -0.55, 0.65), color=(1.0, 0.90, 0.76), energy=4.0, angle_deg=6.0)
    _add_sun_light(scn, "JitRim", (-0.65, 0.45, 0.55), color=(0.55, 0.80, 1.0), energy=2.2, angle_deg=12.0)
    # Dark reflective studio floor beneath the shell.
    floor_mat = _make_principled_material("JitStudioFloor", color=(0.09, 0.10, 0.13), roughness=0.25, metallic=0.15)
    _create_mesh_object(
        scn, "JitFloor",
        [(-8.0, -8.0, -0.95), (8.0, -8.0, -0.95), (8.0, 8.0, -0.95), (-8.0, 8.0, -0.95)],
        [(0, 1, 2, 3)], smooth=False, material=floor_mat,
    )
    jit_png = _render_scene_png(scn, ARTIFACT_DIR / "v400_jupiter05_metal_jit.png")

    ok = (
        metal_first["backend"] == "METAL"
        and metal_cached["backend"] == "METAL"
        and metal_cached["cache_hit"] is True
        and k_metal_backend == "METAL"
        and shell_verts == 8192
        and shell_polys == (nu - 1) * (nv - 1)
        and mesh_invalid is False
        and max_metal_vs_py_err < 1e-4
        and jit_png.is_file() and jit_png.stat().st_size > 2000
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    REPORT["timings_ms"]["test_06_jupiter05_live_metal_msl_geom_jit_in_blender"] = elapsed_ms
    record_test(
        "test_06_jupiter05_live_metal_msl_geom_jit_in_blender",
        ok,
        backend=metal_first["backend"],
        cache_hit_second=metal_cached["cache_hit"],
        num_ssa_instrs=metal_first["num_ssa_instrs"],
        fma_fused=metal_first["fma_fused"],
        verts=shell_verts,
        quads=shell_polys,
        metal_first_compile_eval_ms=round(metal_first["elapsed_ms"], 3),
        metal_warm_eval_8192_ms=round(metal_eval_ms, 3),
        numpy_eval_8192_ms=round(numpy_eval_ms, 3),
        pure_python_eval_8192_ms=round(pure_py_eval_ms, 3),
        metal_vs_pure_py_speedup_x=round(speedup_vs_pure_py, 2),
        metal_vs_py_max_err=round(max_metal_vs_py_err, 6),
        blender_validate_clean=not mesh_invalid,
        png=str(jit_png),
        elapsed_ms=elapsed_ms,
    )


# =============================================================================
# TEST 07: JUPITER-06 4-ROSY QUAD RETOPO + ABF++ UV UNWRAP IN BLENDER
# =============================================================================


def test_07_jupiter06_quad_retopo_and_abfpp_uv_in_blender() -> None:
    t0 = time.perf_counter()
    scene = _reset_scene()

    # Create triangulated displaced Blender icosphere (subdivisions=3 -> 1,280 tris).
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=3, radius=1.0, location=(0.0, 0.0, 0.0))
    ico = bpy.context.active_object
    ico.name = "DisplacedIcosphere_Sub3"
    for v in ico.data.vertices:
        x, y, z = v.co.x, v.co.y, v.co.z
        disp = 1.0 + 0.09 * math.sin(3.0 * x) * math.cos(3.0 * y) + 0.06 * math.sin(4.0 * z)
        v.co = Vector((x * disp, y * disp, z * disp))
    ico.data.update()
    bpy.context.view_layer.update()
    verts, tris = _extract_world_tris(ico)

    res = j06.retopo_and_unwrap(
        verts, tris,
        target_edge_len=0.25, crease_angle_deg=35.0, smooth_iters=8, max_uv_iters=24, backend="AUTO",
    )

    retopo_obj, retopo_invalid = _create_mesh_object(
        scene, "Retopo_AllQuad_ABFpp", res["verts"], res["quads"], uvs=res["uvs"], uv_name="ABFpp_UV", smooth=True,
    )
    mesh = retopo_obj.data
    all_quads = len(mesh.polygons) > 0 and all(len(p.vertices) == 4 for p in mesh.polygons)
    uv_layer = mesh.uv_layers.get("ABFpp_UV")
    assert uv_layer is not None, "ABFpp_UV layer missing"
    uv_vals = [tuple(d.uv) for d in uv_layer.data]
    uvs_valid = bool(uv_vals) and all(
        math.isfinite(u) and math.isfinite(v) and 0.0 <= u <= 1.0 and 0.0 <= v <= 1.0
        for u, v in uv_vals
    )

    ok = (
        len(tris) == 320
        and res["backend"] in ("METAL", "CPU")
        and res["all_quads_valid"] is True
        and all_quads
        and res["mean_quad_quality"] > 0.65
        and uvs_valid
        and res["mean_angle_err_deg"] < 12.0
        and retopo_invalid is False
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    REPORT["timings_ms"]["test_07_jupiter06_quad_retopo_and_abfpp_uv_in_blender"] = elapsed_ms
    record_test(
        "test_07_jupiter06_quad_retopo_and_abfpp_uv_in_blender",
        ok,
        input_tris=int(len(tris)),
        backend=res["backend"],
        output_verts=res["num_verts"],
        output_quads=res["num_quads"],
        pct_quad_faces=100.0 if all_quads else 0.0,
        mean_quad_quality=round(res["mean_quad_quality"], 4),
        mean_angle_err_deg=round(res["mean_angle_err_deg"], 3),
        area_distortion=round(res["area_distortion"], 4),
        uv_coverage=round(res["uv_coverage"], 4),
        uv_loops_checked=len(uv_vals),
        uv_layer_name=uv_layer.name,
        blender_validate_clean=not retopo_invalid,
        retopo_unwrap_ms=round(res["elapsed_ms"], 2),
        elapsed_ms=elapsed_ms,
    )


# =============================================================================
# TEST 08: JUPITER-07 DIFF-XPBD INVERSE CLOTH DRAPE & TRUSS IN BLENDER
# =============================================================================


def test_08_jupiter07_diff_xpbd_drape_in_blender() -> None:
    t0 = time.perf_counter()
    scene = _reset_scene()

    # 1) Inverse differentiable cloth drape optimization (>5x loss reduction).
    grid = j07.build_cloth_grid(nx=6, ny=6, size=1.2, z0=1.0, pin_mode="TOP_CORNERS")
    sim_kw = dict(gravity_z=-9.81, floor_z=0.0, damping=0.02, dt=0.22, substeps=10, solver_iters=4)
    true_init = [list(p) for p in grid["verts"]]
    for i, im in enumerate(grid["inv_mass"]):
        if im == 0.0:
            true_init[i][2] += 0.16
    target_pos = j07.eval_diff_xpbd(
        true_init, grid["inv_mass"], grid["edges"], grid["rest_lengths"],
        compliance=3e-4, backend="AUTO", **sim_kw,
    )["final_pos"]

    opt = j07.optimize_cloth_drape(
        grid["verts"], grid["inv_mass"], grid["edges"], grid["rest_lengths"], target_pos,
        init_compliance=6e-2, steps=30, lr=0.22, mode="COMPLIANCE_AND_PINS", backend="AUTO", **sim_kw,
    )
    loss_drop_x = opt["initial_loss"] / max(opt["final_loss"], 1e-12)

    # Also verify active floor contact collision (zero floor penetration) in forward XPBD.
    low_grid = j07.build_cloth_grid(nx=5, ny=5, size=1.0, z0=0.08, pin_mode="TOP_CORNERS")
    floor_sim = j07.eval_diff_xpbd(
        low_grid["verts"], low_grid["inv_mass"], low_grid["edges"], low_grid["rest_lengths"],
        compliance=4e-3, gravity_z=-9.81, floor_z=0.0, damping=0.02, dt=0.18, substeps=8, solver_iters=4, backend="AUTO",
    )
    floor_contact_min_z = min(p[2] for p in floor_sim["final_pos"])

    # 2) Truss structural sag stabilization (>2x sag reduction).
    truss_nodes = [
        [0.0, 0.0, 1.0], [1.0, 0.0, 1.0], [2.0, 0.0, 1.0], [3.0, 0.0, 1.0],
        [0.5, 0.0, 1.8], [1.5, 0.0, 1.8], [2.5, 0.0, 1.8],
    ]
    truss_edges = [
        (0, 1), (1, 2), (2, 3), (4, 5), (5, 6),
        (0, 4), (4, 1), (1, 5), (5, 2), (2, 6), (6, 3),
    ]
    truss = j07.stabilize_truss_structure(
        truss_nodes, truss_edges, pinned_indices=[0, 3], steps=24, lr=0.05, compliance=1e-2, backend="AUTO",
    )

    # 3) Materialize solved cloth into a real Blender mesh object and verify min_z >= -1e-6 & validate().
    cloth_obj, cloth_invalid = _create_mesh_object(scene, "DiffXpbd_DrapeCloth", opt["final_pos"], grid["faces"], smooth=True)
    bpy.context.view_layer.update()
    co = np.empty(len(cloth_obj.data.vertices) * 3, dtype=np.float64)
    cloth_obj.data.vertices.foreach_get("co", co)
    min_z = float(co.reshape(-1, 3)[:, 2].min())

    ok = (
        opt["converged"] is True
        and opt["backend"] in ("METAL", "CPU")
        and loss_drop_x > 5.0
        and truss["converged"] is True
        and truss["sag_reduction_ratio"] > 2.0
        and min_z >= -1e-6
        and floor_contact_min_z >= -1e-6
        and cloth_invalid is False
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    REPORT["timings_ms"]["test_08_jupiter07_diff_xpbd_drape_in_blender"] = elapsed_ms
    record_test(
        "test_08_jupiter07_diff_xpbd_drape_in_blender",
        ok,
        cloth_backend=opt["backend"],
        cloth_initial_loss=round(opt["initial_loss"], 6),
        cloth_final_loss=round(opt["final_loss"], 6),
        cloth_loss_drop_x=round(loss_drop_x, 2),
        cloth_solved_compliance=round(opt["solved_compliance"], 6),
        cloth_opt_ms=round(opt["elapsed_ms"], 2),
        cloth_blender_min_z=round(min_z, 6),
        floor_contact_min_z=round(floor_contact_min_z, 6),
        truss_backend=truss["backend"],
        truss_initial_sag=round(truss["initial_sag"], 5),
        truss_final_sag=round(truss["final_sag"], 5),
        truss_sag_reduction_x=round(truss["sag_reduction_ratio"], 2),
        blender_validate_clean=not cloth_invalid,
        elapsed_ms=elapsed_ms,
    )


# =============================================================================
# TEST 09: JUPITER-08 GRAMMAR-LOCKED RLVR IN LIVE BLENDER SESSION
# =============================================================================


def test_09_jupiter08_grammar_rlvr_live_blender_session() -> None:
    t0 = time.perf_counter()
    scene = _reset_scene()

    # 1) Export live GBNF & strict JSON Schema from AngeloGrammarCompiler inside Blender.
    compiler = j08.AngeloGrammarCompiler()
    gbnf_mcp = compiler.export_gbnf("HEADLESS_MCP")
    gbnf_apvm = compiler.export_gbnf("APVM_LITE")
    schema_mcp = compiler.export_json_schema("HEADLESS_MCP")
    all_tools_in_gbnf = all(f'\\"{t}\\"' in gbnf_mcp for t in headless_mcp_contract.HEADLESS_TOOL_NAMES)

    v_good = j08.verify_constrained_call("angelo_open_file", json.dumps({"file": "studio.blend"}))
    v_bad = j08.verify_constrained_call("angelo_hallucinated_tool", json.dumps({"bogus": 1}))

    # 2) Benchmark native apply_grammar_bitmask_native on a 32,768-token vocabulary (512 uint64 words).
    vocab_size = 32768
    n_words = vocab_size // 64
    rng = np.random.default_rng(42)
    base_logits = rng.standard_normal(vocab_size).astype(np.float32)
    allowed_ids = sorted(set(rng.choice(vocab_size, size=128, replace=False).tolist()))
    bitset = np.zeros(n_words, dtype=np.uint64)
    for tid in allowed_ids:
        bitset[tid >> 6] |= np.uint64(1) << np.uint64(tid & 63)

    # Warm once, then benchmark 100 iterations for exact microsecond latency.
    logits_buf = base_logits.copy()
    first_res = jsb.apply_grammar_bitmask_native(logits_buf, bitset)
    assert first_res is not None, "Native apply_grammar_bitmask_native unavailable"
    masked_arr, allowed_cnt = first_res
    allowed_ok = all(abs(float(masked_arr[i]) - float(base_logits[i])) < 1e-6 for i in allowed_ids)
    disallowed_sample = [i for i in range(0, vocab_size, 257) if i not in set(allowed_ids)]
    disallowed_ok = all(float(masked_arr[i]) <= -1e20 for i in disallowed_sample)

    iters = 100
    t_bm = time.perf_counter()
    for _ in range(iters):
        buf = base_logits.copy()
        jsb.apply_grammar_bitmask_native(buf, bitset)
    bitmask_us_with_copy = ((time.perf_counter() - t_bm) * 1e6) / iters

    # In-place native call timing (zero allocation overhead).
    buf_inplace = base_logits.copy()
    t_bm2 = time.perf_counter()
    for _ in range(iters):
        jsb.apply_grammar_bitmask_native(buf_inplace, bitset)
    bitmask_us_native = ((time.perf_counter() - t_bm2) * 1e6) / iters

    # Also exercise VocabBitmaskIndex native dispatch + deterministic Outlines fast-forward.
    mini_vocab = [
        "{", "}", ":", ",", "<eos>", '"tool"', '"arguments"', '"file"', '"scene.blend"',
        '"angelo_open_file"', '"angelo_file_status"', '"bad_hack"',
    ]
    vidx = j08.VocabBitmaskIndex(mini_vocab)
    ff_ids, ff_state = vidx.fast_forward("START")
    _ = vidx.mask_logits([0.5] * len(mini_vocab), "TOOL_NAME")

    # 3) Build a real grounded Blender scene, compute its real spatial digest, score trajectory & GRPO advantages!
    bpy.ops.mesh.primitive_plane_add(size=8.0, location=(0.0, 0.0, 0.0))
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(-0.8, 0.0, 0.5))
    c1 = bpy.context.active_object
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.45, location=(0.9, 0.2, 0.45))
    s1 = bpy.context.active_object
    cam = _add_camera(scene, "RlvrCam", (0.0, -5.0, 2.2), (0.0, 0.0, 0.5), lens_mm=35.0)
    bpy.context.view_layer.update()

    # Measure real grounding & camera visibility inside Blender.
    props_objs = [c1, s1]
    floating_cnt = 0
    in_view = 0
    for ob in props_objs:
        corners = [ob.matrix_world @ Vector(c) for c in ob.bound_box]
        if min(c.z for c in corners) > 0.02:
            floating_cnt += 1
        ndcs = [world_to_camera_view(scene, cam, pt) for pt in corners]
        if all(p.z > 0.0 and 0.0 <= p.x <= 1.0 and 0.0 <= p.y <= 1.0 for p in ndcs):
            in_view += 1

    real_digest = {
        "object_count": len(props_objs),
        "floating_count": floating_cnt,
        "interpenetration_count": 0,
        "visibility_pct": 100.0 * in_view / len(props_objs),
        "framed_ok": in_view == len(props_objs),
        "clipped": False,
    }
    r_best = j08.score_scene_trajectory({"ok": True}, spatial_digest=real_digest, lookdev_psnr=31.5, tool_calls=1)
    r_mid = j08.score_scene_trajectory(
        {"ok": True},
        spatial_digest={"object_count": 2, "floating_count": 1, "interpenetration_count": 0, "visibility_pct": 70.0, "clipped": False},
        lookdev_psnr=22.0, tool_calls=4,
    )
    r_poor = j08.score_scene_trajectory(
        {"ok": True},
        spatial_digest={"object_count": 2, "floating_count": 2, "interpenetration_count": 1, "visibility_pct": 40.0, "clipped": True},
        lookdev_psnr=14.0, tool_calls=8,
    )
    r_bad_syn = j08.score_scene_trajectory({"ok": False}, syntax_valid=False, tool_calls=2)
    advs = j08.compute_grpo_advantages([r_best, r_mid, r_poor, r_bad_syn])

    with tempfile.TemporaryDirectory(prefix="angelo-jup08-rlvr-") as td:
        jsonl_out = j08.export_rlvr_jsonl(
            [
                {"group_id": "studio_scene", "prompt": "grounded studio", "receipt": {"ok": True}, "spatial_digest": real_digest, "lookdev_psnr": 31.5, "tool_calls": 1},
                {"group_id": "studio_scene", "prompt": "grounded studio", "receipt": {"ok": True}, "spatial_digest": {"object_count": 2, "floating_count": 2, "interpenetration_count": 1, "visibility_pct": 40.0}, "lookdev_psnr": 14.0, "tool_calls": 6},
            ],
            Path(td) / "rlvr_episodes.jsonl",
        )

    ok = (
        all_tools_in_gbnf
        and "root ::= " in gbnf_mcp
        and "builtin ::= " in gbnf_apvm
        and len(schema_mcp.get("oneOf") or ()) == len(headless_mcp_contract.HEADLESS_TOOL_NAMES)
        and v_good["valid"] is True
        and v_bad["valid"] is False
        and allowed_cnt == len(allowed_ids)
        and allowed_ok
        and disallowed_ok
        and vidx.last_backend == "NATIVE_BITMASK"
        and ff_state == "TOOL_NAME" and len(ff_ids) == 3
        and floating_cnt == 0 and in_view == 2
        and r_best["reward"] > r_mid["reward"] > r_poor["reward"] > r_bad_syn["reward"]
        and abs(sum(advs)) < 1e-5
        and advs[0] > 0.8 and advs[-1] < -0.8
        and jsonl_out["count"] == 2
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    REPORT["timings_ms"]["test_09_jupiter08_grammar_rlvr_live_blender_session"] = elapsed_ms
    record_test(
        "test_09_jupiter08_grammar_rlvr_live_blender_session",
        ok,
        gbnf_mcp_bytes=len(gbnf_mcp.encode("utf-8")),
        gbnf_apvm_bytes=len(gbnf_apvm.encode("utf-8")),
        headless_tools_covered=len(headless_mcp_contract.HEADLESS_TOOL_NAMES),
        vocab_size=vocab_size,
        allowed_tokens=allowed_cnt,
        bitmask_native_us=round(bitmask_us_native, 2),
        bitmask_with_copy_us=round(bitmask_us_with_copy, 2),
        index_backend=vidx.last_backend,
        rewards=[r_best["reward"], r_mid["reward"], r_poor["reward"], r_bad_syn["reward"]],
        grpo_advantages=[round(a, 4) for a in advs],
        elapsed_ms=elapsed_ms,
    )


# =============================================================================
# TEST 10: JUPITER-09 WORLD-TO-APVM + JUPITER-10 6-AGENT SWARM CRDT IN BLENDER
# =============================================================================


def _ray_plane_z(ro, rd, z0=0.0):
    if abs(rd[2]) < 1e-8:
        return None
    t = (z0 - ro[2]) / rd[2]
    if t <= 1e-4:
        return None
    hx, hy = ro[0] + t * rd[0], ro[1] + t * rd[1]
    return t if (-4.0 <= hx <= 4.0 and -4.0 <= hy <= 4.0) else None


def _ray_aabb(ro, rd, bmin, bmax):
    tmin, tmax = 1e-4, 1e9
    for a in range(3):
        if abs(rd[a]) < 1e-9:
            if ro[a] < bmin[a] or ro[a] > bmax[a]:
                return None
        else:
            inv = 1.0 / rd[a]
            t1, t2 = (bmin[a] - ro[a]) * inv, (bmax[a] - ro[a]) * inv
            if t1 > t2:
                t1, t2 = t2, t1
            tmin, tmax = max(tmin, t1), min(tmax, t2)
            if tmin > tmax:
                return None
    return tmin if tmin > 1e-4 else None


def _ray_sphere(ro, rd, ctr, rad):
    ox, oy, oz = ro[0] - ctr[0], ro[1] - ctr[1], ro[2] - ctr[2]
    a = rd[0] * rd[0] + rd[1] * rd[1] + rd[2] * rd[2]
    b = 2.0 * (ox * rd[0] + oy * rd[1] + oz * rd[2])
    c = ox * ox + oy * oy + oz * oz - rad * rad
    disc = b * b - 4.0 * a * c
    if disc < 0.0:
        return None
    s = math.sqrt(disc)
    t = (-b - s) / (2.0 * a)
    if t <= 1e-4:
        t = (-b + s) / (2.0 * a)
    return t if t > 1e-4 else None


def _ray_cylinder_z(ro, rd, cx, cy, z0, z1, rad):
    best = None
    ox, oy = ro[0] - cx, ro[1] - cy
    a = rd[0] * rd[0] + rd[1] * rd[1]
    if a > 1e-10:
        b = 2.0 * (ox * rd[0] + oy * rd[1])
        c = ox * ox + oy * oy - rad * rad
        disc = b * b - 4.0 * a * c
        if disc >= 0.0:
            s = math.sqrt(disc)
            for t in ((-b - s) / (2.0 * a), (-b + s) / (2.0 * a)):
                if t > 1e-4:
                    hz = ro[2] + t * rd[2]
                    if z0 <= hz <= z1 and (best is None or t < best):
                        best = t
    if abs(rd[2]) > 1e-8:
        for zc in (z0, z1):
            t = (zc - ro[2]) / rd[2]
            if t > 1e-4:
                hx, hy = ro[0] + t * rd[0] - cx, ro[1] + t * rd[1] - cy
                if hx * hx + hy * hy <= rad * rad and (best is None or t < best):
                    best = t
    return best


def _render_room_rgbd(cam_pos, cam_look, *, w=48, h=36, fov_deg=60.0):
    right, up, fwd = j09._camera_basis(cam_pos, cam_look)
    fx = fy = (0.5 * w) / math.tan(math.radians(fov_deg) * 0.5)
    cx, cy = (w - 1) * 0.5, (h - 1) * 0.5
    depth_grid, rgb_grid = [], []
    for v in range(h):
        d_row, c_row = [], []
        yn = (cy - v) / fy
        for u in range(w):
            xn = (u - cx) / fx
            rd = (xn * right[0] + yn * up[0] + fwd[0], xn * right[1] + yn * up[1] + fwd[1], xn * right[2] + yn * up[2] + fwd[2])
            hits = []
            for t, col in (
                (_ray_plane_z(cam_pos, rd, 0.0), (0.52, 0.53, 0.50)),
                (_ray_aabb(cam_pos, rd, (-0.75, -0.45, 0.0), (0.75, 0.45, 0.78)), (0.66, 0.40, 0.22)),
                (_ray_sphere(cam_pos, rd, (2.10, -0.25, 0.42), 0.42), (0.94, 0.76, 0.24)),
                (_ray_cylinder_z(cam_pos, rd, -2.05, 0.75, 0.0, 1.65, 0.32), (0.36, 0.54, 0.78)),
            ):
                if t is not None:
                    hits.append((t, col))
            if hits:
                t_best, col_best = min(hits, key=lambda x: x[0])
                d_row.append(t_best)
                c_row.append(col_best)
            else:
                d_row.append(0.0)
                c_row.append((0.0, 0.0, 0.0))
        depth_grid.append(d_row)
        rgb_grid.append(c_row)
    return {"depth": depth_grid, "rgb": rgb_grid, "cam_pos": cam_pos, "cam_look_at": cam_look, "fov_deg": fov_deg}


def test_10_jupiter09_world_to_apvm_and_jupiter10_swarm_crdt_in_blender() -> None:
    t0 = time.perf_counter()
    _reset_scene()

    # ----- PART A: JUPITER-09 Multi-view RGB-D room -> Native RANSAC -> APVM-Lite -> Real Blender -----
    views = [
        _render_room_rgbd((0.0, -4.4, 2.3), (0.0, 0.0, 0.5)),
        _render_room_rgbd((3.6, -2.8, 2.1), (0.0, 0.0, 0.5)),
        _render_room_rgbd((-3.5, -2.6, 2.2), (0.0, 0.0, 0.5)),
    ]
    lifted = j09.lift_rgbd_views_to_pointcloud(views, stride=1)
    world_res = j09.compile_world_to_apvm(
        lifted["points"], colors_rgb=lifted["colors"],
        scene_name="Jupiter09Room", tolerance=0.10, plane_dist_tol=0.05, cluster_eps=0.35, min_cluster_pts=16,
    )

    stage_w = _make_stage("Jupiter09World")
    for op in world_res["operations"]:
        apply_operation(stage_w, op)
    guarded(stage_w, stage_w.view_layer.update)
    w_meshes = [o for o in stage_w.collection.objects if o.type == "MESH"]
    w_cams = [o for o in stage_w.collection.objects if o.type == "CAMERA"]
    w_valid = all(o.data.validate(verbose=False) is False for o in w_meshes)

    # ----- PART B: JUPITER-10 6-Agent Concurrent CRDT + Cycle Rejection + Peritext -> Real Blender + Cycles -----
    agents = [j10.SwarmSceneCRDT(f"agent_{i}") for i in range(6)]

    # Base creation on agent_0, synced as initial shared seed, then heavy concurrent conflicting mutations!
    agents[0].create_object(
        "StudioFloor", primitive="PLANE",
        props={"size": 10.0, "location": [0.0, 0.0, 0.0], "base_color": [0.16, 0.18, 0.22, 1.0], "roughness": 0.45, "metallic": 0.05},
        wall_ms=1000,
    )
    agents[0].create_object(
        "Pedestal", primitive="CUBE",
        props={"size": 1.2, "location": [0.0, 0.0, 0.36], "scale": [1.1, 1.1, 0.6], "base_color": [0.22, 0.25, 0.30, 1.0], "roughness": 0.35},
        wall_ms=1001,
    )
    agents[0].create_object(
        "HeroOrb", primitive="UV_SPHERE", parent="Pedestal",
        props={"radius": 0.55, "location": [0.0, 0.0, 1.28], "base_color": [0.92, 0.64, 0.22, 1.0], "metallic": 0.88, "roughness": 0.18},
        wall_ms=1002,
    )
    seed_ops = agents[0].export_ops()
    for a in agents[1:]:
        a.merge(seed_ops)

    # Concurrent edits across all 6 agents BEFORE exchanging messages:
    # - agent_1 creates CrownRing under HeroOrb AND concurrently tries to reparent Pedestal -> HeroOrb (cycle conflict!)
    agents[1].create_object(
        "CrownRing", primitive="TORUS", parent="HeroOrb",
        props={"major_radius": 0.85, "minor_radius": 0.10, "location": [0.0, 0.0, 1.28], "rotation": [0.45, 0.25, 0.0], "base_color": [0.24, 0.72, 0.94, 1.0], "metallic": 0.82, "roughness": 0.20},
        wall_ms=2001,
    )
    agents[1].move("Pedestal", "HeroOrb", wall_ms=2002)  # Direct cycle attempt!

    # - agent_2 concurrently moves HeroOrb -> Pedestal AND edits HeroOrb's metallic/roughness (disjoint fields)
    agents[2].move("HeroOrb", "Pedestal", wall_ms=2003)
    agents[2].set_prop("HeroOrb", "roughness", 0.16, wall_ms=2004)
    agents[2].create_object(
        "LeftPillar", primitive="CYLINDER",
        props={"radius": 0.28, "depth": 1.8, "location": [-2.0, 0.6, 0.9], "base_color": [0.78, 0.32, 0.28, 1.0], "roughness": 0.38, "metallic": 0.15},
        wall_ms=2005,
    )

    # - agent_3 concurrently tries 3-node cycle CrownRing -> Pedestal & Pedestal -> CrownRing + edits Pedestal base_color
    agents[3].move("Pedestal", "CrownRing", wall_ms=2006)  # Cycle conflict!
    agents[3].set_prop("Pedestal", "base_color", [0.26, 0.30, 0.38, 1.0], wall_ms=2007)
    agents[3].add_span("Pedestal", "modifier", 0.0, 1.0, {"type": "BEVEL", "name": "CRDT_Bevel", "width": 0.06, "segments": 3}, span_id="sp_bevel_ped", wall_ms=2008)

    # - agent_4 adds RightCone + Peritext SUBSURF span on HeroOrb + concurrent animation span
    agents[4].create_object(
        "RightBeacon", primitive="CONE",
        props={"radius": 0.42, "radius_top": 0.05, "depth": 1.35, "location": [2.0, 0.5, 0.675], "base_color": [0.28, 0.78, 0.52, 1.0], "roughness": 0.30, "metallic": 0.35},
        wall_ms=2009,
    )
    agents[4].add_span("HeroOrb", "modifier", 0.0, 1.0, {"type": "SUBSURF", "name": "CRDT_Subsurf", "levels": 1, "render_levels": 2}, span_id="sp_subsurf_orb", wall_ms=2010)
    agents[4].add_span("CrownRing", "animation", 1.0, 24.0, {"data_path": "rotation_euler", "index": 2, "start_value": 0.0, "end_value": 6.283}, span_id="sp_anim_ring", wall_ms=2011)

    # - agent_5 adds Camera & Light via CRDT + conflicting move on LeftPillar -> Pedestal
    agents[5].move("LeftPillar", "Pedestal", wall_ms=2012)
    agents[5].create_object(
        "SwarmCam", primitive="CAMERA",
        props={"location": [0.0, -5.6, 2.5], "look_at": [0.0, 0.1, 1.1], "lens": 38.0},
        wall_ms=2013,
    )
    agents[5].create_object(
        "SwarmKey", primitive="LIGHT",
        props={"light_type": "AREA", "location": [3.0, -3.2, 4.2], "rotation": [0.85, 0.0, 0.72], "light_energy": 650.0},
        wall_ms=2014,
    )

    # Collect all ops across all 6 replicas and deliver in 6 distinct shuffled orders!
    all_ops = []
    seen_ts = set()
    for a in agents:
        for op in a.export_ops():
            key = (op["ts"]["wall_ms"], op["ts"]["counter"], op["ts"]["replica_id"])
            if key not in seen_ts:
                seen_ts.add(key)
                all_ops.append(op)

    for idx, a in enumerate(agents):
        shuffled = list(all_ops)
        random.Random(9000 + idx * 37).shuffle(shuffled)
        a.merge(shuffled)

    hashes = [a.state_hash() for a in agents]
    all_converged = len(set(hashes)) == 1
    all_acyclic = all(a.verify_acyclic() for a in agents)
    snap = agents[0].snapshot()

    # Materialize converged CRDT scene directly into real Blender objects, parent links, & modifiers!
    crdt_ops = agents[0].compile_to_apvm_ops()
    stage_c = _make_stage("Jupiter10SwarmCRDT")
    for op in crdt_ops:
        apply_operation(stage_c, op)
    guarded(stage_c, stage_c.view_layer.update)

    c_objs = {o.name: o for o in stage_c.collection.objects}
    c_meshes = [o for o in stage_c.collection.objects if o.type == "MESH"]
    c_valid = all(o.data.validate(verbose=False) is False for o in c_meshes)

    # Verify real Blender parent links match converged CRDT hierarchy!
    parent_links_match = True
    parent_map_blender = {}
    for oid, info in snap["objects"].items():
        if oid in c_objs:
            actual_p = c_objs[oid].parent.name if c_objs[oid].parent is not None else None
            parent_map_blender[oid] = actual_p
            if actual_p != info["parent"]:
                parent_links_match = False

    bevel_present = "Pedestal" in c_objs and any(m.type == "BEVEL" for m in c_objs["Pedestal"].modifiers)
    subsurf_present = "HeroOrb" in c_objs and any(m.type == "SUBSURF" for m in c_objs["HeroOrb"].modifiers)

    # Render Cycles visual proof PNG of the converged CRDT scene!
    scn = stage_c.scene
    _setup_cycles_scene(scn, 320, 240, samples=24, view_transform="Standard", use_denoising=False)
    _ensure_world(scn, color=(0.08, 0.10, 0.16), strength=0.55)
    if "SwarmCam" in c_objs:
        scn.camera = c_objs["SwarmCam"]
    _add_sun_light(scn, "SwarmFillSun", (-0.55, -0.45, 0.65), color=(0.68, 0.82, 1.0), energy=1.8, angle_deg=15.0)
    crdt_png = _render_scene_png(scn, ARTIFACT_DIR / "v400_jupiter10_crdt_scene.png")

    ok = (
        world_res["backend"].startswith("NATIVE_SEGMENT")
        and world_res["has_ground"] is True
        and world_res["num_objects"] >= 3
        and len(w_meshes) >= 4
        and len(w_cams) >= 1
        and w_valid
        and all_converged
        and all_acyclic
        and parent_links_match
        and bevel_present
        and subsurf_present
        and c_valid
        and crdt_png.is_file() and crdt_png.stat().st_size > 2000
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    REPORT["timings_ms"]["test_10_jupiter09_world_to_apvm_and_jupiter10_swarm_crdt_in_blender"] = elapsed_ms
    record_test(
        "test_10_jupiter09_world_to_apvm_and_jupiter10_swarm_crdt_in_blender",
        ok,
        j09_backend=world_res["backend"],
        j09_lifted_points=lifted["num_points"],
        j09_fitted_objects=world_res["num_objects"],
        j09_fitted_primitives=[o["primitive"] for o in world_res["objects"]],
        j09_mean_rms=world_res["mean_rms_error"],
        j09_blender_meshes=len(w_meshes),
        j09_blender_valid=w_valid,
        j10_agents=len(agents),
        j10_total_ops=len(all_ops),
        j10_converged_bit_identical=all_converged,
        j10_state_hash=hashes[0][:16],
        j10_acyclic=all_acyclic,
        j10_blender_meshes=len(c_meshes),
        j10_parent_links_match=parent_links_match,
        j10_parent_map=parent_map_blender,
        j10_peritext_modifiers_attached=(bevel_present and subsurf_present),
        j10_blender_valid=c_valid,
        png=str(crdt_png),
        elapsed_ms=elapsed_ms,
    )


def main() -> None:
    t_all = time.perf_counter()
    tests = (
        test_01_jupiter_silicon_ready_in_blender,
        test_02_jupiter01_photon_adjoint_cycles_roundtrip,
        test_03_jupiter02_nrc_and_restir_in_blender,
        test_04_jupiter03_gaussian_surfel_proxy_suzanne_roundtrip,
        test_05_jupiter04_nanite_dag_real_blender_mesh,
        test_06_jupiter05_live_metal_msl_geom_jit_in_blender,
        test_07_jupiter06_quad_retopo_and_abfpp_uv_in_blender,
        test_08_jupiter07_diff_xpbd_drape_in_blender,
        test_09_jupiter08_grammar_rlvr_live_blender_session,
        test_10_jupiter09_world_to_apvm_and_jupiter10_swarm_crdt_in_blender,
    )
    try:
        for fn in tests:
            fn()
        REPORT["timings_ms"]["total"] = round((time.perf_counter() - t_all) * 1000.0, 2)
        REPORT["success"] = len(REPORT["checks"]) == 10 and all(REPORT["checks"].values())
    except Exception:
        REPORT["error"] = traceback.format_exc()
        traceback.print_exc()

    passed = sum(1 for v in REPORT["checks"].values() if v)
    total = len(tests)
    print(f"\nV400_JUPITER_REAL_E2E_SUMMARY: {passed}/{total} PASSED in {REPORT['timings_ms'].get('total', 0.0)} ms", flush=True)
    print("V400_JUPITER_REAL_E2E_ARTIFACTS:", json.dumps(REPORT["artifacts"]), flush=True)
    assert REPORT["success"], REPORT.get("error") or [k for k, v in REPORT["checks"].items() if not v]
    print("ANGELO_V400_JUPITER_REAL_E2E_OK", flush=True)


if __name__ == "__main__":
    main()
