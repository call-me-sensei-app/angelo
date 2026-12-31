# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host-side unit, schema, native C++20 IPC solver, .bphys cache, UI card & discovery tests for v4.1.0 Exact IPC Physics."""

from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np  # noqa: E402

from angelo_agent import (  # noqa: E402
    action_catalog,
    agent_catalog_examples,
    agent_catalog_ux,
    agent_discovery_guides,
    card_keep_clear,
    deformable_solver_spec,
    feature_guide,
    garment_studio_card,
    ipc_physics_bridge,
    ipc_physics_materials,
    system_readiness,
    v27_physics_card,
)
from angelo_agent.studios.hair_dynamics import spec as hair_dyn_spec  # noqa: E402
from test_native_cloth_refit import VIEW  # noqa: E402


def _make_grid_mesh(nx=5, ny=5, size=0.6, z=0.4):
    """Build a subdivided quad grid triangulated as (verts_f64, tris_i32)."""
    verts = []
    for j in range(ny):
        for i in range(nx):
            x = (i / (nx - 1) - 0.5) * size
            y = (j / (ny - 1) - 0.5) * size
            verts.append((x, y, z))
    tris = []
    for j in range(ny - 1):
        for i in range(nx - 1):
            a = j * nx + i
            b = a + 1
            c = a + nx + 1
            d = a + nx
            tris.append((a, b, c))
            tris.append((a, c, d))
    return np.asarray(verts, dtype=np.float64), np.asarray(tris, dtype=np.int32)


def _make_box_mesh(cx=0.0, cy=0.0, cz=0.35, hx=0.14, hy=0.14, hz=0.14, open_top=False):
    """Build a 3x3-per-face subdivided box mesh; optionally drop top face to test open-hole Finite-Cell meshing."""
    corners = [
        (cx - hx, cy - hy, cz - hz),
        (cx + hx, cy - hy, cz - hz),
        (cx + hx, cy + hy, cz - hz),
        (cx - hx, cy + hy, cz - hz),
        (cx - hx, cy - hy, cz + hz),
        (cx + hx, cy - hy, cz + hz),
        (cx + hx, cy + hy, cz + hz),
        (cx - hx, cy + hy, cz + hz),
    ]
    faces = [
        (0, 3, 2, 1),  # bottom (-Z)
        (0, 1, 5, 4),  # front (-Y)
        (1, 2, 6, 5),  # right (+X)
        (2, 3, 7, 6),  # back (+Y)
        (3, 0, 4, 7),  # left (-X)
    ]
    if not open_top:
        faces.append((4, 5, 6, 7))  # top (+Z)
    verts = list(corners)
    tris = []
    vmap = {tuple(round(c, 7) for c in v): idx for idx, v in enumerate(verts)}

    def _add(p):
        key = tuple(round(c, 7) for c in p)
        if key not in vmap:
            vmap[key] = len(verts)
            verts.append(p)
        return vmap[key]

    def _lerp(a, b, t):
        return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)

    n = 3
    for q0, q1, q2, q3 in faces:
        p0, p1, p2, p3 = corners[q0], corners[q1], corners[q2], corners[q3]
        grid = []
        for j in range(n + 1):
            v_t = j / n
            row = []
            for i in range(n + 1):
                u_t = i / n
                b_pt = _lerp(p0, p1, u_t)
                t_pt = _lerp(p3, p2, u_t)
                row.append(_add(_lerp(b_pt, t_pt, v_t)))
            grid.append(row)
        for j in range(n):
            for i in range(n):
                a, b, c, d = grid[j][i], grid[j][i + 1], grid[j + 1][i + 1], grid[j + 1][i]
                tris.append((a, b, c))
                tris.append((a, c, d))
    return np.asarray(verts, dtype=np.float64), np.asarray(tris, dtype=np.int32)


def _signed_volume(verts, tris):
    v0 = verts[tris[:, 0]]
    v1 = verts[tris[:, 1]]
    v2 = verts[tris[:, 2]]
    return float(abs(np.sum(np.einsum("ij,ij->i", v0, np.cross(v1, v2))) / 6.0))


class IpcMaterialsAndSchemasTests(unittest.TestCase):
    def test_all_fabric_softbody_pressure_and_hair_presets_valid(self):
        cat = ipc_physics_materials.catalog_summary()
        self.assertGreaterEqual(len(cat["cloth_presets"]), 18)
        self.assertGreaterEqual(len(ipc_physics_materials.MEASURED_IPC_FABRICS), 6)
        for name in cat["cloth_presets"]:
            p = ipc_physics_materials.resolve_ipc_fabric(name)
            self.assertGreater(p["density"], 0.0)
            self.assertGreater(p["warp"], 0.0)
            self.assertGreater(p["weft"], 0.0)
            self.assertGreater(p["bend_warp"], 0.0)
            self.assertGreater(p["thickness"], 0.0)

        for name in deformable_solver_spec.SOFT_BODY_PRESETS:
            sp = ipc_physics_materials.resolve_ipc_solid(name)
            self.assertGreater(sp["young"], 0.0)
            self.assertGreater(sp["density"], 0.0)
            self.assertTrue(0.0 <= sp["poisson"] < 0.5)
        for req_sb in ("GUMMY_BEAR", "FLESH_TISSUE", "PLUSH_CUSHION", "BOUNCY_BALL"):
            self.assertIn(req_sb, deformable_solver_spec.SOFT_BODY_PRESETS)

        for pname in deformable_solver_spec.DEFORMABLE_PRESSURE_PRESETS:
            pr = ipc_physics_materials.resolve_ipc_pressure(pname)
            self.assertIn("pressure", pr)
            self.assertIn("gas", pr)
        self.assertGreater(ipc_physics_materials.resolve_ipc_pressure("PILLOW_PLUMP")["pressure"], 0.0)
        self.assertGreater(ipc_physics_materials.resolve_ipc_pressure("BALLOON_LATEX")["gas"], 0.0)

        self.assertGreaterEqual(len(ipc_physics_materials.IPC_HAIR_FIBRE_PRESETS), 8)
        for hname in ipc_physics_materials.IPC_HAIR_FIBRE_PRESETS:
            hp = ipc_physics_materials.resolve_ipc_hair_fibre(hname)
            self.assertGreater(hp["diameter"], 0.0)
            self.assertGreater(hp["young"], 0.0)
            self.assertGreater(hp["density"], 0.0)

    def test_schemas_validate_new_ipc_operations_and_params(self):
        obj_h = "scn:" + "0" * 32 + ":1"
        obj_h2 = "scn:" + "0" * 32 + ":2"
        scene_h = "scn:" + "0" * 32 + ":0"

        # 1. deformable_physics_sim Exact IPC cloth + inflatable + tearing
        op1 = action_catalog.validate_operation({
            "kind": "deformable_physics_sim",
            "target": obj_h,
            "parameters": {
                "operation": "SIMULATE_TIMELINE",
                "role": "SOFT_BODY",
                "solver_mode": "IPC_EXACT",
                "soft_body_preset": "GUMMY_BEAR",
                "pressure_preset": "PILLOW_PLUMP",
                "pressure_pa": 350.0,
                "gas_stiffness_pa": 12000.0,
                "solid_cell_size_m": 0.05,
                "tear_strength_nm": 120.0,
                "bake_mode": "MODIFIER_CACHE",
                "frames": 12,
            },
        })
        self.assertEqual(op1["parameters"]["solver_mode"], "IPC_EXACT")
        self.assertEqual(op1["parameters"]["soft_body_preset"], "GUMMY_BEAR")

        # 2. BAKE_MODIFIER & INSPECT_IPC read-only classification
        op_bake = action_catalog.validate_operation({
            "kind": "deformable_physics_sim",
            "target": obj_h,
            "parameters": {"operation": "BAKE_MODIFIER", "modifier_kind": "CLOTH", "bake_mode": "MODIFIER_CACHE"},
        })
        self.assertEqual(op_bake["parameters"]["operation"], "BAKE_MODIFIER")

        op_insp = action_catalog.validate_operation({
            "kind": "deformable_physics_sim",
            "target": obj_h,
            "parameters": {"operation": "INSPECT_IPC", "fabric_preset": "MEASURED_SILK"},
        })
        self.assertTrue(agent_catalog_examples.is_read_only_operation(op_insp))
        self.assertFalse(agent_catalog_examples.is_read_only_operation(op_bake))
        self.assertFalse(agent_catalog_examples.is_read_only_operation(op1))

        # 3. multiphysics_coupled_sim Exact IPC fields
        op_mp = action_catalog.validate_operation({
            "kind": "multiphysics_coupled_sim",
            "target": scene_h,
            "parameters": {
                "cloth_objects": [obj_h],
                "soft_body_objects": [obj_h2],
                "solver_mode": "IPC_EXACT",
                "soft_body_preset": "FLESH_TISSUE",
                "pressure_pa": 200.0,
                "gas_stiffness_pa": 8000.0,
                "frames": 8,
            },
        })
        self.assertEqual(op_mp["parameters"]["solver_mode"], "IPC_EXACT")

        # 4. hair_dynamics_sim BAKE_COSSERAT
        op_hair = action_catalog.validate_operation({
            "kind": "hair_dynamics_sim",
            "target": scene_h,
            "parameters": {
                "operation": "BAKE_COSSERAT",
                "groom_object": obj_h,
                "fibre_preset": "HUMAN_HAIR",
                "hold_groom": 0.35,
                "frames": 12,
            },
        })
        self.assertEqual(op_hair["parameters"]["operation"], "BAKE_COSSERAT")
        self.assertIn("BAKE_COSSERAT", hair_dyn_spec.HAIR_DYNAMICS_OPERATIONS)

    def test_bphys_cache_writer_binary_header_and_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Plant a stale frame file to verify clean_stale removes it
            stale = Path(tmp) / "test_cloth_000099_00.bphys"
            stale.write_bytes(b"STALE")
            frames = [
                np.asarray([(0.0, 0.0, 1.0), (1.0, 0.0, 1.0), (0.0, 1.0, 1.0)], dtype=np.float32),
                np.asarray([(0.0, 0.0, 0.9), (1.0, 0.0, 0.9), (0.0, 1.0, 0.9)], dtype=np.float32),
            ]
            vels = [
                np.asarray([(0.0, 0.0, -2.4), (0.0, 0.0, -2.4), (0.0, 0.0, -2.4)], dtype=np.float32),
                np.asarray([(0.0, 0.0, -4.8), (0.0, 0.0, -4.8), (0.0, 0.0, -4.8)], dtype=np.float32),
            ]
            out_dir, count = ipc_physics_bridge.write_blender_bphys_cache(
                tmp, "test_cloth", frames, frames_vel_world=vels,
                kind="CLOTH", start_frame=1, index=0, dt_seconds=1.0 / 24.0, clean_stale=True,
            )
            self.assertEqual(count, 2)
            self.assertFalse(stale.exists(), "Stale .bphys file was not cleaned")
            # Frame-0 info header (mandatory for Blender pointcache.cc to accept external cache)
            p0 = Path(out_dir) / "test_cloth_000000_00.bphys"
            self.assertTrue(p0.is_file(), "Frame-0 info .bphys file missing")
            raw0 = p0.read_bytes()
            self.assertEqual(len(raw0), 20)
            self.assertEqual(raw0[:8], b"BPHYSICS")
            tf0, tp0, dm0 = struct.unpack("<III", raw0[8:20])
            self.assertEqual(tf0, 2)  # PTCACHE_TYPE_CLOTH (uncompressed header)
            self.assertEqual(tp0, 3)
            self.assertEqual(dm0, 0)  # Info header has data_types == 0

            # Frame-1 data payload (velocity scaled from m/s to m/frame via dt_seconds)
            p1 = Path(out_dir) / "test_cloth_000001_00.bphys"
            self.assertTrue(p1.is_file())
            raw = p1.read_bytes()
            self.assertEqual(raw[:8], b"BPHYSICS")
            typeflag, totpoint, data_mask = struct.unpack("<III", raw[8:20])
            self.assertEqual(typeflag, 2 | (1 << 16))  # PTCACHE_TYPE_CLOTH | COMPRESS
            self.assertEqual(totpoint, 3)
            self.assertEqual(data_mask, (1 << 1) | (1 << 2) | (1 << 4))
            self.assertEqual(raw[20], 0)  # PTCACHE_COMPRESS_NO
            loc_floats = struct.unpack("<9f", raw[21:21 + 36])
            self.assertAlmostEqual(loc_floats[2], 1.0, places=5)
            self.assertAlmostEqual(loc_floats[3], 1.0, places=5)
            vel_off = 21 + 36 + 1  # after locations + 1-byte compress flag
            self.assertEqual(raw[21 + 36], 0)
            vel_floats = struct.unpack("<9f", raw[vel_off:vel_off + 36])
            self.assertAlmostEqual(vel_floats[2], -2.4 / 24.0, places=5)

    def test_material_physics_fidelity_and_blender_pressure_translation(self):
        # P0-4 / P1-03: Garment KES overrides must map damping -> drag (NOT GPU-incompatible viscosity),
        # and honor warp_stiffness_nm & bending_length_cm.
        fab = ipc_physics_materials.resolve_ipc_fabric(
            "COTTON_POPLIN",
            overrides={
                "damping": 0.40,
                "warp_stiffness_nm": 12000.0,
                "weft_stiffness_nm": 8000.0,
                "bending_length_cm": 4.0,
                "friction_cloth": 0.55,
            },
        )
        self.assertEqual(fab["damping"], 0.0, "Garment KES damping must NOT populate viscosity damping")
        self.assertGreater(fab["drag"], 0.0)
        self.assertAlmostEqual(fab["warp"], 12000.0, places=1)
        self.assertAlmostEqual(fab["weft"], 8000.0, places=1)
        self.assertAlmostEqual(fab["friction"], 0.55, places=3)
        # Explicit IPC viscosity still works when explicitly requested
        fab_visc = ipc_physics_materials.resolve_ipc_fabric("COTTON_POPLIN", overrides={"ipc_viscosity": 0.02})
        self.assertAlmostEqual(fab_visc["damping"], 0.02, places=6)
        # BALLOON_LATEX ideal-gas baseline above atmospheric pressure
        balloon = ipc_physics_materials.resolve_ipc_pressure("BALLOON_LATEX")
        self.assertAlmostEqual(balloon["gas"], 101325.0 + 1800.0, places=1)
        # Blender SIM_mass_spring.cc pressure translation
        zero_p, zero_g = ipc_physics_materials.translate_blender_cloth_pressure(
            SimpleNamespace(use_pressure=True, uniform_pressure_force=1.0, pressure_factor=0.0),
        )
        self.assertEqual(zero_p, 0.0)
        self.assertEqual(zero_g, 0.0)
        pos_p, pos_g = ipc_physics_materials.translate_blender_cloth_pressure(
            SimpleNamespace(use_pressure=True, uniform_pressure_force=2.0, pressure_factor=0.5, use_pressure_volume=True),
        )
        self.assertGreater(pos_p, 0.0)
        self.assertGreater(pos_g, 0.0)


class NativeIpcSolverTests(unittest.TestCase):
    def setUp(self):
        info = ipc_physics_bridge.ipc_backend_info()
        self.assertTrue(info["available"], f"Native IPC cloth symbols must be built & loadable: {info}")
        self.assertTrue(info["hair_available"], f"Native IPC hair symbols must be built & loadable: {info}")

    def test_cloth_drape_zero_crossings_and_state_roundtrip(self):
        verts, tris = _make_grid_mesh(nx=5, ny=5, size=0.5, z=0.25)
        floor_v, floor_t = _make_grid_mesh(nx=2, ny=2, size=2.0, z=0.0)
        mat = ipc_physics_materials.resolve_ipc_fabric("MEASURED_SILK")

        with ipc_physics_bridge.IpcClothSession(
            rest=verts, triangle=tris,
            body=floor_v, body_triangle=floor_t,
            fabric=mat, device="cpu",
        ) as sess:
            for _ in range(12):
                st = sess.step(seconds=1.0 / 24.0)
                self.assertEqual(st["unsolved"], 0)
            pos, _vel = sess.read()
            self.assertEqual(pos.shape, verts.shape)
            z_min = float(pos[:, 2].min())
            z_max = float(pos[:, 2].max())
            self.assertLess(z_max, 0.24)  # Fell under gravity
            self.assertGreater(z_min, -0.01)  # Did not tunnel through floor
            self.assertEqual(ipc_physics_bridge.ipc_count_crossings(pos, tris), 0)

            blob = sess.save_state()
            self.assertGreater(len(blob), 64)
            sess.step(seconds=1.0 / 24.0)
            sess.load_state(blob)
            pos_restored, _ = sess.read()
            np.testing.assert_allclose(pos, pos_restored, atol=1e-6)

    def test_volumetric_finite_cell_soft_body_closed_and_open_hole_mesh(self):
        floor_v, floor_t = _make_grid_mesh(nx=2, ny=2, size=2.0, z=0.0)
        sb_mat = ipc_physics_materials.resolve_ipc_solid("GUMMY_BEAR")

        for open_top in (False, True):
            verts, tris = _make_box_mesh(cz=0.25, hx=0.12, hy=0.12, hz=0.12, open_top=open_top)
            v0 = _signed_volume(verts, tris) if not open_top else None
            _full_mask, _vol, n_full = ipc_physics_bridge.ipc_detect_solid_interior(verts, tris)
            self.assertGreater(n_full, 0, f"Expected full solid faces (open_top={open_top})")
            with ipc_physics_bridge.IpcClothSession(
                rest=verts, triangle=tris,
                body=floor_v, body_triangle=floor_t,
                solid=sb_mat,
                device="cpu",
            ) as sess:
                for _ in range(16):
                    st = sess.step(seconds=1.0 / 24.0)
                    self.assertEqual(st["unsolved"], 0)
                pos, _ = sess.read()
                z_min = float(pos[:, 2].min())
                z_max = float(pos[:, 2].max())
                self.assertGreater(z_min, -0.01, f"Soft body penetrated floor (open_top={open_top})")
                self.assertGreater(z_max - z_min, 0.14, f"Soft body collapsed flat (open_top={open_top})")
                if v0 is not None:
                    v1 = _signed_volume(pos, tris)
                    self.assertGreater(v1 / v0, 0.70, f"Volume ratio too low: {v1 / v0:.3f}")
                self.assertEqual(ipc_physics_bridge.ipc_count_crossings(pos, tris), 0)

    def test_closed_shell_ideal_gas_inflatable_expands(self):
        verts, tris = _make_box_mesh(cz=0.5, hx=0.15, hy=0.15, hz=0.15, open_top=False)
        v0 = _signed_volume(verts, tris)
        mat = ipc_physics_materials.resolve_ipc_fabric("COTTON_POPLIN")
        pr = ipc_physics_materials.resolve_ipc_pressure("PILLOW_PLUMP")

        with ipc_physics_bridge.IpcClothSession(
            rest=verts, triangle=tris,
            fabric=mat,
            device="cpu",
        ) as sess:
            for _ in range(12):
                st = sess.step(seconds=1.0 / 24.0, gravity=(0.0, 0.0, 0.0), press=pr)
                self.assertEqual(st["unsolved"], 0)
            pos, _ = sess.read()
            v1 = _signed_volume(pos, tris)
            self.assertGreater(v1, v0 * 1.03, f"Expected inflatable expansion: v0={v0:.5f}, v1={v1:.5f}")
            self.assertEqual(ipc_physics_bridge.ipc_count_crossings(pos, tris), 0)

    def test_coupled_cloth_and_volumetric_soft_body(self):
        sb_v, sb_t = _make_box_mesh(cz=0.16, hx=0.12, hy=0.12, hz=0.12, open_top=False)
        cl_v, cl_t = _make_grid_mesh(nx=5, ny=5, size=0.45, z=0.38)
        floor_v, floor_t = _make_grid_mesh(nx=2, ny=2, size=2.0, z=0.0)
        off = len(sb_v)
        all_v = np.vstack([sb_v, cl_v])
        all_t = np.vstack([sb_t, cl_t + off])
        mat = ipc_physics_materials.resolve_ipc_fabric("COTTON_POPLIN")
        sb_mat = ipc_physics_materials.resolve_ipc_solid("GUMMY_BEAR")
        solid_of = np.concatenate([np.zeros(len(sb_t), dtype=np.int32), np.full(len(cl_t), -1, dtype=np.int32)])
        fabric_of = np.zeros(len(all_t), dtype=np.int32)
        with ipc_physics_bridge.IpcClothSession(
            rest=all_v, triangle=all_t,
            body=floor_v, body_triangle=floor_t,
            fabric=mat, solid=sb_mat,
            fabric_of=fabric_of, solid_of=solid_of,
            device="cpu",
        ) as sess:
            for _ in range(12):
                st = sess.step(seconds=1.0 / 24.0)
                self.assertEqual(st["unsolved"], 0)
            pos, _ = sess.read()
            self.assertEqual(ipc_physics_bridge.ipc_count_crossings(pos, all_t), 0)
            cl_z_min = float(pos[off:, 2].min())
            self.assertLess(cl_z_min, 0.36)
            self.assertGreater(cl_z_min, 0.0)

    def test_cosserat_rod_hair_session_wind_and_floor_collision(self):
        pts = []
        first = [0]
        for ox, oy in ((-0.06, 0.0), (-0.02, 0.0), (0.02, 0.0), (0.06, 0.0)):
            for k in range(8):
                pts.append((ox, oy, 0.5 - k * 0.05))
            first.append(len(pts))
        floor_v, floor_t = _make_grid_mesh(nx=2, ny=2, size=2.0, z=0.0)
        fibre = ipc_physics_materials.resolve_ipc_hair_fibre("HUMAN_HAIR")

        with ipc_physics_bridge.IpcHairSession(
            first=np.asarray(first, dtype=np.int32),
            point=np.asarray(pts, dtype=np.float64),
            fibre=fibre,
            body=floor_v, body_triangle=floor_t,
        ) as hs:
            for _ in range(12):
                st = hs.step(seconds=1.0 / 24.0, wind=(3.5, 0.0, 0.0))
                self.assertEqual(st["unsolved"], 0)
                self.assertEqual(st["through"], 0)
            out_pos, _ = hs.read()
            self.assertEqual(len(out_pos), len(pts))
            self.assertAlmostEqual(float(out_pos[0, 0]), -0.06, places=4)
            self.assertGreater(float(out_pos[7, 0]), -0.04)

    def test_positive_self_crossing_and_cross_set_detection(self):
        # P0-2 regression: two intersecting non-incident triangles MUST return 1 (not 0!).
        verts = np.asarray([
            # Triangle 0: lies in z = 0 plane
            (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0),
            # Triangle 1: pierces Triangle 0 cleanly at (0.25, 0.25, 0.0)
            (0.25, 0.25, -0.5), (0.25, 0.25, 0.5), (0.8, 0.8, 0.0),
        ], dtype=np.float64)
        tris_both = np.asarray([(0, 1, 2), (3, 4, 5)], dtype=np.int32)
        self.assertEqual(ipc_physics_bridge.ipc_count_crossings(verts, tris_both), 1)
        # Cross-set: triangle 0 vs triangle 1
        t0 = np.asarray([(0, 1, 2)], dtype=np.int32)
        t1 = np.asarray([(3, 4, 5)], dtype=np.int32)
        self.assertEqual(ipc_physics_bridge.ipc_count_crossings(verts, t0, other_tris=t1), 1)
        # Separated non-intersecting triangles MUST return 0
        verts_sep = verts.copy()
        verts_sep[3:, 2] += 2.0
        self.assertEqual(ipc_physics_bridge.ipc_count_crossings(verts_sep, tris_both), 0)
        # Incident edge-sharing pair MUST return 0
        verts_adj = np.asarray([(0, 0, 0), (1, 0, 0), (0, 1, 0), (1, 1, 0)], dtype=np.float64)
        tris_adj = np.asarray([(0, 1, 2), (1, 3, 2)], dtype=np.int32)
        self.assertEqual(ipc_physics_bridge.ipc_count_crossings(verts_adj, tris_adj), 0)

    def test_ctypes_abi_sizes_and_gpu_routing_and_fallback(self):
        sizes = ipc_physics_bridge.ipc_abi_sizes()
        for key in (
            "cloth_scene", "cloth_fabric", "cloth_solid", "cloth_press",
            "cloth_options", "cloth_motion", "cloth_report",
            "hair_scene", "hair_fibre", "hair_options", "hair_motion", "hair_report",
        ):
            self.assertGreater(sizes[key], 0, f"Invalid ctypes size for {key}")

        info = ipc_physics_bridge.ipc_backend_info()
        # GPU feature preflight: fabric viscosity > 0 must fallback cleanly on AUTO and refuse on explicit GPU
        fab_visc = ipc_physics_materials.resolve_ipc_fabric("COTTON_POPLIN", overrides={"ipc_viscosity": 0.05})
        unsup = ipc_physics_bridge.cloth_gpu_unsupported_reason(fabrics=fab_visc)
        self.assertTrue(bool(unsup), "fabric.damping > 0 must be detected as GPU-unsupported")
        dev_auto, reason_auto = ipc_physics_bridge.resolve_ipc_device("AUTO", num_points=5000, gpu_unsupported_reason=unsup)
        self.assertEqual(dev_auto, "cpu")
        if info.get("has_gpu"):
            self.assertIn("GPU_FEATURE_UNSUPPORTED", reason_auto)
            gpu_key = "METAL" if info.get("has_metal") else "CUDA"
            with self.assertRaises(ipc_physics_bridge.IpcPhysicsError):
                ipc_physics_bridge.resolve_ipc_device(gpu_key, num_points=5000, gpu_unsupported_reason=unsup)

            # Real GPU execution test (>= 2,500 verts on Metal/CUDA!)
            verts, tris = _make_grid_mesh(nx=52, ny=52, size=0.8, z=0.35)
            floor_v, floor_t = _make_grid_mesh(nx=2, ny=2, size=2.0, z=0.0)
            mat = ipc_physics_materials.resolve_ipc_fabric("MEASURED_COTTON")
            with ipc_physics_bridge.IpcClothSession(
                rest=verts, triangle=tris, body=floor_v, body_triangle=floor_t,
                fabric=mat, device=gpu_key,
            ) as sess:
                self.assertEqual(sess.active_device, gpu_key.lower())
                st = sess.step(seconds=1.0 / 24.0)
                self.assertEqual(st["unsolved"], 0)
                pos, _ = sess.read()
                self.assertLess(float(pos[:, 2].max()), 0.349)
                self.assertEqual(ipc_physics_bridge.ipc_count_crossings(pos, tris), 0)


class DiscoveryReadinessAndUiCardTests(unittest.TestCase):
    def test_system_readiness_reports_exact_ipc_physics(self):
        from angelo_agent import agent_catalog_data_v410, scene_settings, studio_profiles

        comp = system_readiness.components_readiness()
        ipc = comp["optional_backends"]["exact_ipc_physics"]
        self.assertTrue(ipc["available"])
        self.assertTrue(ipc["hair_available"])
        self.assertIn("cpu", ipc["devices"])
        self.assertIn("cpu", ipc["hair_devices"])
        self.assertIsInstance(ipc["device_names"], dict)
        self.assertIn("hair_gpu_cuda_only", ipc["capabilities"])
        summary = system_readiness.compact_capabilities_summary()
        self.assertTrue(summary["exact_ipc_physics_ready"])
        self.assertNotEqual(summary["exact_ipc_device"], "unavailable")
        ss_ipc = scene_settings._exact_ipc_physics()["exact_ipc_physics"]
        self.assertTrue(ss_ipc["available"])
        self.assertIn("deformable_physics_sim", studio_profiles.STUDIO_PROFILES["anime"]["kinds"])
        self.assertIn("hair_dynamics_sim", studio_profiles.STUDIO_PROFILES["anime"]["kinds"])
        self.assertIn("deformable_physics_sim", studio_profiles.STUDIO_PROFILES["vfx"]["kinds"])
        self.assertIn("multiphysics_coupled_sim", studio_profiles.STUDIO_PROFILES["vfx"]["kinds"])
        self.assertIn("deformable_physics_sim", agent_catalog_data_v410.V410_ROUTING_HINTS)
        self.assertIn("multiphysics_coupled_sim", agent_catalog_data_v410.V410_ROUTING_HINTS)
        self.assertIn("hair_dynamics_sim", agent_catalog_data_v410.V410_ROUTING_HINTS)

    def test_feature_guide_docs_and_catalog_search_parity(self):
        guides_by_id = {g.id: g for g in feature_guide.GUIDES}
        self.assertIn("exact_ipc_physics", guides_by_id)
        g = guides_by_id["exact_ipc_physics"]
        # hair_dynamics_sim example targets the active scene handle
        hair_ex = [ex for ex in g.examples if ex.get("operation", {}).get("kind") == "hair_dynamics_sim"]
        self.assertTrue(hair_ex and hair_ex[0]["operation"]["target"] is not None, hair_ex)
        features_rst = (ROOT / "doc/angelo/features.rst").read_text(encoding="utf-8")
        self.assertIn(g.heading, features_rst)
        self.assertIn("MEASURED_JERSEY", features_rst)
        self.assertIn("MEASURED_RUBBER", features_rst)
        self.assertNotIn("MEASURED_LINEN", features_rst)
        self.assertNotIn("MEASURED_WOOL", features_rst)
        cov_rst = (ROOT / "doc/angelo/native_coverage.rst").read_text(encoding="utf-8")
        self.assertIn("Exact IPC cloth, volumetric Finite-Cell soft bodies", cov_rst)

        for q in ("exact ipc", "gummy bear soft body", "inflatable balloon", "cosserat hair", "bake modifier"):
            res = agent_discovery_guides.search_feature_catalog(q, limit=5)
            ids = [m["id"] for m in res["matches"]]
            self.assertIn("exact_ipc_physics", ids, f"Query {q!r} missed exact_ipc_physics: {ids}")
            self.assertEqual(ids[0], "exact_ipc_physics", f"Query {q!r} should rank exact_ipc_physics #1, got {ids}")

        for q, expected_kind in (
            ("exact_ipc", "deformable_physics_sim"),
            ("volumetric_soft_body", "deformable_physics_sim"),
            ("inflatable", "deformable_physics_sim"),
            ("bake_modifier", "deformable_physics_sim"),
            ("cosserat_hair", "hair_dynamics_sim"),
        ):
            res = agent_catalog_ux.search_action_catalog(query=q, limit=6)
            kinds = [m["kind"] for m in res["matches"]]
            self.assertIn(expected_kind, kinds, f"Action search {q!r} missed {expected_kind}: {kinds}")

        beyond = agent_discovery_guides.render_guide("ipc")
        self.assertIn("IPC_EXACT", beyond)
        hair_guide = agent_discovery_guides.render_guide("hair-studio")
        self.assertIn("BAKE_COSSERAT", hair_guide)

    def test_ui_cards_expose_ipc_controls_without_overflow(self):
        self.assertIn("ipc_physics", garment_studio_card.GarmentStudioCard.scene_actions)
        self.assertIn("ipc_physics_bake", garment_studio_card.GarmentStudioCard.scene_actions)
        self.assertIn("deformable_reset", garment_studio_card.GarmentStudioCard.scene_actions)
        self.assertEqual(len(garment_studio_card.MEASURED_FABRIC_UI_CHOICES), 6)
        g_src = SimpleNamespace(
            snapshot=lambda: garment_studio_card.Snapshot(body_name="Body", garment_name="Dress", tri_count=1200),
            apply=lambda a, o, h: (True, "success", "ok", ""),
        )
        g_card = garment_studio_card.GarmentStudioCard(g_src)
        g_plan = g_card.layout(VIEW, 1280, 800, 1.0, {})
        self.assertLessEqual(g_plan.card[3], 625.0)   # Kit rhythm (4.1.0): groups breathe; well inside 800.
        self.assertIn("ipc_physics", g_plan.hit_actions())
        g_card.act("toggle_patterns", None, SimpleNamespace(redraw=lambda: None, close=lambda _r="done": None))
        g_plan_p = g_card.layout(VIEW, 1280, 800, 1.0, {})
        self.assertIn("ipc_physics_bake", g_plan_p.hit_actions())
        self.assertIn("deformable_reset", g_plan_p.hit_actions())

        calls = []
        p_src = SimpleNamespace(
            snapshot=lambda: v27_physics_card.Snapshot("Cube", 1, card_keep_clear.NOTHING, True, "IPC: Metal"),
            apply=lambda a, m, _h=None, params=None: (calls.append((a, params)) or (True, "success", "ok", "")),
        )
        p_card = v27_physics_card.V27PhysicsCard(p_src)
        host = SimpleNamespace(redraw=lambda: None, close=lambda _r="done": None)
        p_plan = p_card.layout(VIEW, 1280, 900, 1.0, {})
        self.assertLessEqual(p_plan.card[3], 880.0)   # Within the 900 px region's edges; the rest scrolls (card_kit_fit).
        self.assertIn("ipc_bake_modifier", p_plan.hit_actions())
        p_card.act("toggle_ipc", None, host)
        self.assertTrue(p_card.use_exact_ipc)
        p_card.act("soft_body_preset", "FLESH_TISSUE", host)
        p_card.act("pressure_preset", "BALLOON_LATEX", host)
        p_card.act("ipc_bake_mode", "SHAPE_KEYS", host)
        p_card.act("multiphysics", None, host)
        self.assertTrue(calls[-1][1]["use_exact_ipc"])
        self.assertEqual(calls[-1][1]["soft_body_preset"], "FLESH_TISSUE")
        p_card.act("ipc_soft_body", None, host)
        self.assertEqual(calls[-1][0], "ipc_soft_body")
        self.assertEqual(calls[-1][1]["soft_body_preset"], "FLESH_TISSUE")
        p_card.act("ipc_inflate", None, host)
        self.assertEqual(calls[-1][0], "ipc_inflate")
        self.assertEqual(calls[-1][1]["pressure_preset"], "BALLOON_LATEX")
        # Without a physics modifier, Bake Modifier is contextually disabled
        p_nomod = v27_physics_card.V27PhysicsCard(SimpleNamespace(
            snapshot=lambda: v27_physics_card.Snapshot("Cube", 1, card_keep_clear.NOTHING, False, ""),
            apply=lambda *a, **k: (True, "success", "ok", ""),
        ))
        self.assertNotIn("ipc_bake_modifier", p_nomod.layout(VIEW, 1280, 900, 1.0, {}).hit_actions())
        p_card.act("ipc_bake_modifier", None, host)
        self.assertEqual(calls[-1][0], "ipc_bake_modifier")


if __name__ == "__main__":
    unittest.main()
