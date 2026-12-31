# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.1.0 Sparse 8x8x8-Tiled GPU APIC Liquids, Surface Bubbles & BFECC Steam."""

from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
ADDONS_CORE = ROOT / "scripts" / "addons_core"
if str(ADDONS_CORE) not in sys.path:
    sys.path.insert(0, str(ADDONS_CORE))


class TestV410ApicFluidHost(unittest.TestCase):
    def test_01_mit_attribution_and_cross_platform_sources_lockstep(self):
        lic = ADDONS_CORE / "angelo_agent" / "assets" / "espresso_pour_sim_LICENSE.txt"
        self.assertTrue(lic.is_file(), f"Missing MIT attribution file: {lic}")
        lic_txt = lic.read_text(encoding="utf-8")
        self.assertIn("MIT License", lic_txt)
        self.assertIn("jackspiluttini/espresso-pour-sim", lic_txt)

        gpu_dir = ROOT / "intern" / "angelo_gpu_sim"
        for fn in (
            "angelo_apic_fluid_api.h",
            "gpu_sim_apic_fluid_internal.h",
            "gpu_sim_apic_fluid.cpp",
            "gpu_sim_apic_fluid_metal_shaders.h",
            "gpu_sim_apic_fluid_metal.mm",
            "gpu_sim_apic_fluid_cuda.cu",
            "gpu_sim_hip.hip",
            "gpu_sim_oneapi.cpp",
            "gpu_sim_plugin_loader.cpp",
            "CMakeLists.txt",
        ):
            self.assertTrue((gpu_dir / fn).is_file(), f"Missing native backend file: {fn}")

        # Verify vtable v3 ABI stayed untouched (v4.1.0 snow_env ABI contract).
        int_h = (gpu_dir / "gpu_sim_internal.h").read_text(encoding="utf-8")
        self.assertIn("#define ANGELO_GPUSIM_VTABLE_ABI_VERSION 3u", int_h)

        # Verify additive APIC vtable hooks in HIP, oneAPI, CUDA, Metal, and CMake (Windows + Linux + macOS).
        hip_src = (gpu_dir / "gpu_sim_hip.hip").read_text(encoding="utf-8")
        self.assertIn("gpu_sim_apic_fluid_cuda.cu", hip_src)
        self.assertIn("angelo_gpu_sim_hip_get_apic_vtable_v1", hip_src)

        one_src = (gpu_dir / "gpu_sim_oneapi.cpp").read_text(encoding="utf-8")
        self.assertIn("angelo_gpu_sim_oneapi_get_apic_vtable_v1", one_src)

        cuda_src = (gpu_dir / "gpu_sim_apic_fluid_cuda.cu").read_text(encoding="utf-8")
        for sym in ("cu_apic_p2g", "cu_apic_viscosity", "cu_apic_rbgs", "cu_steam_bfecc", "angelo_gpu_sim_cuda_apic_vtable"):
            self.assertIn(sym, cuda_src)

        metal_src = (gpu_dir / "gpu_sim_apic_fluid_metal.mm").read_text(encoding="utf-8")
        self.assertIn("angelo_gpu_sim_metal_apic_vtable", metal_src)

        cmake = (gpu_dir / "CMakeLists.txt").read_text(encoding="utf-8")
        self.assertIn("gpu_sim_apic_fluid.cpp", cmake)
        self.assertIn("gpu_sim_apic_fluid_metal.mm", cmake)
        self.assertIn("gpu_sim_apic_fluid_cuda.cu", cmake)
        self.assertIn("bf_intern_angelo_gpu_sim_apic_cuda_obj", cmake)

        # Zero NVIDIA Warp dependency anywhere in new modules.
        for pyf in (
            ADDONS_CORE / "angelo_agent" / "gpu_sim_apic_fluid_bridge.py",
            ADDONS_CORE / "angelo_agent" / "studios" / "apic_fluid" / "ops.py",
            ADDONS_CORE / "angelo_agent" / "studios" / "apic_fluid" / "bubbles.py",
            ADDONS_CORE / "angelo_agent" / "studios" / "apic_fluid" / "usd_export.py",
        ):
            txt = pyf.read_text(encoding="utf-8")
            self.assertNotIn("import warp", txt)

    def test_02_schemas_presets_and_readonly_registration(self):
        from angelo_agent import (
            action_catalog,
            action_v400_registry,
            action_v410_registry,
            agent_catalog_examples,
            v30_fluids_spec,
        )
        from angelo_agent.studios.apic_fluid import presets
        from angelo_agent.studios.sim_cache import spec as sim_spec
        from angelo_agent.studios.sim_cache.store import CACHE_EXTS

        self.assertIn(".usdc", CACHE_EXTS)
        self.assertIn(".usd", CACHE_EXTS)

        # All presets & containers resolve cleanly (NO_NUMPY_OK).
        for p in presets.LIQUID_PRESET_NAMES:
            spec = presets.resolve_liquid_preset(p)
            self.assertIn("surface_tension", spec)
            self.assertIn("kinematic_viscosity", spec)
        for c in ("ESPRESSO_CUP", "TUMBLER_GLASS", "BOWL"):
            rings = presets.resolve_container_profile(c)
            self.assertGreaterEqual(len(rings), 3)
            for ri, ro, _z in rings:
                self.assertGreater(ro, ri)

        # Validate extended fluid_liquid_sim schema (both INSPECT_APIC and 5M pour stream).
        scn_h = agent_catalog_examples.SAMPLE_SCENE_HANDLE
        op_insp = action_catalog.validate_operation({
            "kind": "fluid_liquid_sim",
            "target": scn_h,
            "parameters": {"operation": "INSPECT_APIC"},
        })
        self.assertEqual(op_insp["parameters"]["operation"], "INSPECT_APIC")
        self.assertTrue(agent_catalog_examples.is_read_only_operation(op_insp))
        self.assertIn(("fluid_liquid_sim", "INSPECT_APIC"), action_v410_registry.V410_READ_ONLY_OPS)
        self.assertTrue(action_v410_registry.is_v410_read_only("fluid_liquid_sim", {"operation": "INSPECT_APIC"}))

        op_pour = action_catalog.validate_operation({
            "kind": "fluid_liquid_sim",
            "target": scn_h,
            "parameters": {
                "solver_mode": "APIC_SPARSE",
                "preset": "ESPRESSO_POUR",
                "emitter_mode": "POUR_STREAM",
                "container_profile": "ESPRESSO_CUP",
                "spawn_container": True,
                "particle_count": 4840000,
                "frames": 240,
                "surface_tension": 0.046,
                "cache_sequence": True,
                "backend": "AUTO",
            },
        })
        self.assertEqual(op_pour["parameters"]["particle_count"], 4840000)
        self.assertFalse(agent_catalog_examples.is_read_only_operation(op_pour))

        # Validate extended fluid_whitewater_sim & fluid_vdb_sequence schemas.
        op_bub = action_catalog.validate_operation({
            "kind": "fluid_whitewater_sim",
            "target": scn_h,
            "parameters": {
                "liquid_object": "Angelo_Liquid",
                "bubble_mode": "SURFACE_BUBBLES",
                "bubble_count": 95,
                "speck_count": 320,
                "cache_sequence": True,
            },
        })
        self.assertEqual(op_bub["parameters"]["bubble_mode"], "SURFACE_BUBBLES")

        op_stm = action_catalog.validate_operation({
            "kind": "fluid_vdb_sequence",
            "target": scn_h,
            "parameters": {
                "sim_mode": "STEAM_PLUME",
                "advection_mode": "BFECC",
                "grid_res": 128,
                "frames": 120,
                "liquid_object": "Angelo_Liquid",
                "stream_active": True,
                "fast_volume_shading": True,
            },
        })
        self.assertEqual(op_stm["parameters"]["advection_mode"], "BFECC")
        self.assertIn("fluid_vdb_sequence", action_v400_registry.V400_REF_SPECS)
        self.assertIn("liquid_object", action_v400_registry.V400_REF_SPECS["fluid_vdb_sequence"][0])
        self.assertIn("fluid_liquid_sim", v30_fluids_spec.V30_FLUIDS_SCHEMAS)
        self.assertIn("fluid_vdb_sequence", sim_spec.SIM_CACHE_SCHEMAS)

    def test_03_discovery_feature_guide_and_readiness(self):
        from angelo_agent import (
            agent_catalog_ux,
            agent_discovery_guides,
            feature_guide,
            system_readiness,
        )

        # Feature guide entry & synonyms
        g_ids = {g.id for g in feature_guide.GUIDES}
        self.assertIn("sparse_apic_fluid", g_ids)
        for q in ("espresso pour", "sparse apic", "surface tension", "surface bubbles", "bfecc steam"):
            res = agent_discovery_guides.search_feature_catalog(query=q, limit=5)
            ids = [m["id"] for m in res["matches"]]
            self.assertIn("sparse_apic_fluid", ids, f"Query {q!r} missed sparse_apic_fluid: {ids}")

        # Action catalog semantic aliases
        for q, expected in (
            ("espresso pour", "fluid_liquid_sim"),
            ("surface bubbles", "fluid_whitewater_sim"),
            ("bfecc steam", "fluid_vdb_sequence"),
        ):
            ares = agent_catalog_ux.search_action_catalog(query=q, limit=6)
            kinds = [m["kind"] for m in ares["matches"]]
            self.assertIn(expected, kinds, f"Action search {q!r} missed {expected}: {kinds}")

        # Live system_readiness
        snap = system_readiness.snapshot(domains=["components"])
        opt = snap["components"]["optional_backends"]
        self.assertIn("sparse_apic_fluid", opt)
        self.assertIn("max_particles", opt["sparse_apic_fluid"])
        self.assertEqual(opt["sparse_apic_fluid"]["max_particles"], 5000000)
        compact = system_readiness.compact_capabilities_summary()
        self.assertIn("sparse_apic_fluid_ready", compact)
        self.assertIn("sparse_apic_backend", compact)

    def test_04_native_apic_pour_cpu_and_gpu_parity(self):
        import numpy as np
        from angelo_agent import gpu_sim_apic_fluid_bridge as bridge
        from angelo_agent.studios.apic_fluid import presets

        if not bridge.apic_native_available():
            self.skipTest("Native bf_intern_angelo_gpu_sim library not present in this test environment")

        summary = bridge.apic_backend_summary()
        self.assertTrue(summary["available"])
        backends_to_test = ["CPU"]
        if summary.get("has_metal"):
            backends_to_test.append("METAL")
        elif summary.get("has_cuda"):
            backends_to_test.append("CUDA")

        rings = presets.resolve_container_profile("ESPRESSO_CUP")
        for bname in backends_to_test:
            with bridge.ApicFluidSession(
                domain_min=(-0.036, -0.036, 0.0),
                domain_max=(0.036, 0.036, 0.14),
                dx=0.0025,
                max_particles=40000,
                max_tiles=2048,
                emitter_mode="POUR_STREAM",
                surface_tension=0.046,
                kinematic_viscosity=6.0e-6,
                foam_drag_linear=25.0,
                foam_drag_quad=300.0,
                backend=bname,
            ) as sim:
                sim.set_lathe_container(rings, center_xy=(0.0, 0.0))
                counts = []
                last_st = None
                for fi in range(8):
                    st = sim.step_frame(
                        frame_dt=1.0 / 24.0,
                        sim_time=fi / 24.0,
                        max_substeps=32,
                        emit_active=True,
                        inflow_pos=(0.0, 0.0, 0.125),
                        inflow_radius_m=0.0025,
                        inflow_vel=(0.0, 0.0, -0.45),
                        flow_rate_m3_s=4.0e-6,
                        flutter_amp=0.05,
                        foam_ramp=min(1.0, fi / 6.0),
                    )
                    counts.append(st["particle_count"])
                    last_st = st
                self.assertEqual(last_st["backend"], bname)
                self.assertGreater(counts[-1], counts[0], f"Backend {bname} pour did not accumulate particles: {counts}")
                self.assertGreater(last_st["active_tiles"], 0)
                self.assertTrue(np.isfinite(last_st["pool_level_z"]))
                self.assertTrue(np.isfinite(last_st["max_speed_m_s"]))

                pos, vel, age = sim.read_particles()
                self.assertEqual(len(pos), counts[-1])
                self.assertTrue(np.all(np.isfinite(pos)))
                self.assertTrue(np.all(np.isfinite(vel)))
                self.assertTrue(np.all(np.isfinite(age)))
                # Particles accelerated under gravity all the way down into the cup (never froze in mid-air!)
                self.assertGreaterEqual(float(pos[:, 2].min()), -0.002)
                self.assertLess(float(pos[:, 2].min()), 0.035, f"Backend {bname} stream froze in mid-air: min_z={float(pos[:, 2].min())}")
                self.assertGreater(float(last_st["max_speed_m_s"]), 0.70, f"Backend {bname} gravity did not accelerate stream: {last_st}")

                mesh = sim.extract_surface_mesh(
                    iso_level=0.5,
                    pool_level_z=last_st["pool_level_z"],
                    stream_slim_radius_m=0.003,
                    smooth_pool_iters=2,
                )
                self.assertGreater(len(mesh["verts"]), 24, f"Backend {bname} extracted empty mesh")
                self.assertGreater(len(mesh["tris"]), 12)
                self.assertTrue(np.all(np.isfinite(mesh["verts"])))
                self.assertGreaterEqual(int(mesh["tris"].min()), 0)
                self.assertLess(int(mesh["tris"].max()), len(mesh["verts"]))
                self.assertGreaterEqual(float(mesh["pool"].min()), 0.0)
                self.assertLessEqual(float(mesh["pool"].max()), 1.0)

    def test_05_native_apic_mesh_collider_voxelizer(self):
        import numpy as np
        from angelo_agent import gpu_sim_apic_fluid_bridge as bridge

        if not bridge.apic_native_available():
            self.skipTest("Native bf_intern_angelo_gpu_sim library not present")

        # Build a simple flat floor quad (2 triangles) at z = 0.03 m.
        tris = np.array([
            [-0.08, -0.08, 0.03, 0.08, -0.08, 0.03, 0.08, 0.08, 0.03],
            [-0.08, -0.08, 0.03, 0.08, 0.08, 0.03, -0.08, 0.08, 0.03],
        ], dtype=np.float32)
        with bridge.ApicFluidSession(
            domain_min=(-0.06, -0.06, 0.0),
            domain_max=(0.06, 0.06, 0.14),
            dx=0.005,
            max_particles=4096,
            max_tiles=512,
            emitter_mode="BLOCK",
            surface_tension=0.0728,
            mist_cull_thresh=0.0,
            backend="AUTO",
        ) as sim:
            rc = sim.voxelize_colliders(tris, wall_thickness_m=0.006)
            self.assertEqual(rc, 0)
            # Drop a block of particles above z = 0.06 m onto the voxelized plate at z = 0.03 m.
            xs = np.linspace(-0.015, 0.015, 6, dtype=np.float32)
            ys = np.linspace(-0.015, 0.015, 6, dtype=np.float32)
            zs = np.linspace(0.065, 0.095, 6, dtype=np.float32)
            gz, gy, gx = np.meshgrid(zs, ys, xs, indexing="ij")
            pts = np.stack([gx.ravel(), gy.ravel(), gz.ravel()], axis=-1)
            sim.seed_particles(pts)
            for fi in range(6):
                sim.step_frame(frame_dt=1.0 / 24.0, sim_time=fi / 24.0, emit_active=False)
            pos, _vel, _age = sim.read_particles()
            self.assertEqual(len(pos), len(pts))
            self.assertTrue(np.all(np.isfinite(pos)))
            # Particles should fall toward z=0.03 plate and be blocked from dropping to z=0.0.
            self.assertLess(float(pos[:, 2].mean()), 0.078)
            self.assertGreater(float(pos[:, 2].min()), 0.020)

    def test_06_native_bfecc_steam_cpu_and_gpu(self):
        import numpy as np
        from angelo_agent import gpu_sim_apic_fluid_bridge as bridge

        if not bridge.apic_native_available():
            self.skipTest("Native bf_intern_angelo_gpu_sim library not present")

        summary = bridge.apic_backend_summary()
        backends = ["CPU"]
        if summary.get("has_metal"):
            backends.append("METAL")
        elif summary.get("has_cuda"):
            backends.append("CUDA")

        for bname in backends:
            with bridge.SteamSimSession(
                grid_dims=(24, 24, 32),
                dx=0.005,
                domain_min=(-0.06, -0.06, 0.0),
                substeps=2,
                pressure_iters=14,
                advection_mode="BFECC",
                buoyancy=3.6,
                vorticity=2.0,
                curl_strength=0.45,
                backend=bname,
            ) as st:
                # Set solid floor on z=0..1.
                mask = np.zeros((32, 24, 24), dtype=np.uint8)
                mask[:2, :, :] = 1
                st.set_solid_mask(mask)
                dens_last = None
                b_used = None
                for fi in range(5):
                    dens, temp, mdiv, b_used = st.step_frame(
                        frame_dt=1.0 / 24.0,
                        sim_time=fi / 24.0,
                        emitter_kind="LIQUID_SURFACE_DISK",
                        emitter_pos=(0.0, 0.0, 0.02 + fi * 0.002),
                        emitter_radius_m=0.022,
                        emit_density=1.4,
                        emit_temp=1.2,
                        stream_active=(fi < 3),
                        liquid_level_z=0.02 + fi * 0.002,
                    )
                    self.assertTrue(np.all(np.isfinite(dens)))
                    self.assertTrue(np.all(np.isfinite(temp)))
                    self.assertTrue(np.isfinite(mdiv))
                    dens_last = dens
                self.assertEqual(b_used, bname)
                self.assertGreater(float(dens_last.max()), 0.05)
                # Steam must rise into upper z slices above emission plane.
                self.assertGreater(float(dens_last[10:, :, :].sum()), 0.0)
                # Solid mask z=0 stays zero.
                self.assertEqual(float(dens_last[0, :, :].max()), 0.0)

    def test_07_surface_bubbles_and_usdc_roundtrip(self):
        import numpy as np
        from angelo_agent.studios.apic_fluid import bubbles, presets, usd_export

        rings = presets.resolve_container_profile("ESPRESSO_CUP")
        levels = [0.008 + 0.003 * i for i in range(10)]
        frames = bubbles.simulate_surface_bubbles_sequence(
            levels,
            fps=24.0,
            center_xy=(0.0, 0.0),
            impact_xy=(0.0, 0.0),
            pool_radius_m=0.026,
            container_rings=rings,
            large_count=36,
            speck_count=80,
            seed=7,
        )
        self.assertEqual(len(frames), 10)
        last = frames[-1]
        self.assertGreater(len(last["verts"]), 100)
        self.assertGreater(len(last["tris"]), 100)
        parts = set(np.unique(last["part"]).tolist())
        # Must contain all 3 structural bubble parts (collar=0, bowl=1, Fresnel dome=2).
        self.assertEqual(parts, {0, 1, 2})
        # Check radial containment inside outer rim (with meniscus tolerance).
        r_xy = np.hypot(last["verts"][:, 0], last["verts"][:, 1])
        self.assertLessEqual(float(r_xy.max()), 0.032)

        # Round-trip through pxr.Usd .usdc writer if pxr is available (bundled Blender Python has pxr).
        try:
            from pxr import Usd, UsdGeom
        except ImportError:
            return
        with tempfile.TemporaryDirectory() as td:
            out_usd = Path(td) / "bubbles.usdc"
            try:
                info = usd_export.write_animated_mesh_usdc(
                    out_usd, frames, prim_path="/Bubbles", fps=24.0, frame_start=1,
                )
            except Exception as exc:
                # Outside the Blender binary process, Blender's confined ArResolver plugin is inactive.
                if "BlenderConfinedResolver" in str(exc):
                    return
                raise
            self.assertIsNotNone(info)
            self.assertTrue(out_usd.is_file())
            self.assertGreater(info["bytes"], 512)
            self.assertGreater(info["total_tris"], 100)

            stage = Usd.Stage.Open(str(out_usd))
            prim = stage.GetPrimAtPath("/Bubbles")
            self.assertTrue(prim.IsValid())
            umesh = UsdGeom.Mesh(prim)
            self.assertEqual(len(umesh.GetPointsAttr().GetTimeSamples()), 10)
            pv = UsdGeom.PrimvarsAPI(umesh).GetPrimvar("part")
            self.assertTrue(pv.IsDefined())
            self.assertGreater(len(pv.Get(10.0)), 100)

    def test_08_bubble_outward_normals_stationary_pool_and_wall_clearance(self):
        import numpy as np
        from angelo_agent.studios.apic_fluid import bubbles, presets

        # 1. Verify 100% of triangles across collar/bowl/dome have outward +Z normals & consistent manifold seams.
        v, t, _p = bubbles._bubble_unit_template(segments=12, include_dome=True)
        v0, v1, v2 = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
        normals = np.cross(v1 - v0, v2 - v0)
        nz = normals[:, 2]
        self.assertEqual(len(t), 168)
        self.assertTrue(np.all(nz > 0.0), f"Found inverted bubble triangles: min nz={float(nz.min())}, count<=0={int((nz <= 0).sum())}")
        # Verify dome seam at ring d3 has consistently oriented shared edges (each interior directed edge has reverse partner).
        directed = set()
        for a, b, c in t:
            for e in ((int(a), int(b)), (int(b), int(c)), (int(c), int(a))):
                self.assertNotIn(e, directed, f"Duplicate directed edge (non-manifold winding seam): {e}")
                directed.add(e)

        rings = presets.resolve_container_profile("ESPRESSO_CUP")
        # 2. Stationary pool AND single-frame pool must emit > 0 bubbles (never silently 0).
        for label, levels in (("stationary", [0.04] * 6), ("single_frame", [0.04])):
            seq = bubbles.simulate_surface_bubbles_sequence(
                levels,
                fps=24.0,
                center_xy=(0.0, 0.0),
                impact_xy=(0.0, 0.0),
                pool_radius_m=0.025,
                container_rings=rings,
                large_count=24,
                speck_count=60,
                seed=11,
            )
            self.assertEqual(len(seq), len(levels), label)
            self.assertGreater(len(seq[-1]["tris"]), 50, f"{label} pool emitted 0 bubble tris")
            self.assertEqual(set(np.unique(seq[-1]["part"]).tolist()), {0, 1, 2}, label)
            # Wall clearance: outer collar (1.22*r) must remain inside inner wall radius at z=0.04.
            wall_r = bubbles._vessel_inner_radius(0.04, rings, 0.025)
            r_xy = np.hypot(seq[-1]["verts"][:, 0], seq[-1]["verts"][:, 1])
            self.assertLessEqual(float(r_xy.max()), wall_r + 2e-4, f"{label} bubble collar clipped vessel wall")

        # 3. pool_valid_mask suppresses invalid frames and spawns on valid frames.
        seq_masked = bubbles.simulate_surface_bubbles_sequence(
            [0.0, 0.0, 0.03, 0.035],
            pool_valid_mask=[False, False, True, True],
            fps=24.0,
            center_xy=(0.0, 0.0),
            impact_xy=(0.0, 0.0),
            pool_radius_m=0.025,
            container_rings=rings,
            large_count=16,
            speck_count=32,
            seed=19,
        )
        self.assertEqual(len(seq_masked[0]["tris"]), 0)
        self.assertEqual(len(seq_masked[1]["tris"]), 0)
        self.assertGreater(len(seq_masked[-1]["tris"]), 20)

    def test_09_explicit_error_codes_sparse_512_sdf_and_truthful_caps(self):
        import numpy as np
        from angelo_agent import gpu_sim_apic_fluid_bridge as bridge
        from angelo_agent.studios.apic_fluid import presets

        if not bridge.apic_native_available():
            self.skipTest("Native bf_intern_angelo_gpu_sim library not present")

        summary = bridge.apic_backend_summary()
        self.assertFalse(summary.get("has_oneapi"), summary)
        self.assertNotIn("ONEAPI", summary.get("apic_backends") or ())
        self.assertIn("CPU", summary.get("apic_backends") or ())
        self.assertIn("pressure_solver", summary)
        self.assertIn("recommended_tiers", summary)
        self.assertIn("usd_export_available", summary)
        self.assertIn("openvdb_available", summary)

        # Explicit ONEAPI backend must refuse cleanly with ApicBackendUnavailableError (-5).
        with self.assertRaises(bridge.ApicBackendUnavailableError) as ctx_be:
            with bridge.ApicFluidSession(
                domain_min=(-0.05, -0.05, 0.0), domain_max=(0.05, 0.05, 0.10),
                dx=0.005, max_particles=256, max_tiles=64, backend="ONEAPI",
            ):
                pass
        self.assertEqual(ctx_be.exception.code, -5)

        # Exceeding 512 cells/axis must refuse cleanly with ApicDomainLimitError (-4) (no silent clamp).
        with self.assertRaises(bridge.ApicDomainLimitError) as ctx_dom:
            with bridge.ApicFluidSession(
                domain_min=(-0.5, -0.5, 0.0), domain_max=(0.5, 0.5, 1.0),
                dx=0.001, max_particles=256, max_tiles=64, backend="CPU",
            ):
                pass
        self.assertEqual(ctx_dom.exception.code, -4)

        # Tile capacity overflow must raise ApicTileCapacityError (-3) rather than silently dropping gravity.
        with bridge.ApicFluidSession(
            domain_min=(-0.08, -0.08, 0.0), domain_max=(0.08, 0.08, 0.16),
            dx=0.004, max_particles=512, max_tiles=1, emitter_mode="BLOCK", backend="CPU",
        ) as sim:
            pts = np.array([
                [-0.06, -0.06, 0.04],
                [0.06, -0.06, 0.04],
                [-0.06, 0.06, 0.04],
                [0.06, 0.06, 0.04],
                [0.0, 0.0, 0.12],
            ], dtype=np.float32)
            sim.seed_particles(pts)
            with self.assertRaises(bridge.ApicTileCapacityError) as ctx_tile:
                sim.step_frame(frame_dt=1.0 / 24.0, sim_time=0.0, emit_active=False)
            self.assertEqual(ctx_tile.exception.code, -3)
            self.assertGreater(ctx_tile.exception.details.get("tiles_required", 0), 1)

        # 512^3 sparse lathe SDF must succeed without hitting the old 406^3 (67M) dense SDF wall.
        rings = presets.resolve_container_profile("ESPRESSO_CUP")
        with bridge.ApicFluidSession(
            domain_min=(-0.0512, -0.0512, 0.0), domain_max=(0.0512, 0.0512, 0.1024),
            dx=0.0002, max_particles=128, max_tiles=64, emitter_mode="BLOCK", backend="CPU",
        ) as sim512:
            rc = sim512.set_lathe_container(rings, center_xy=(0.0, 0.0))
            self.assertEqual(rc, 0)

    def test_10_zero_lag_surface_mc_resize_elapsed_age_and_real_stats(self):
        import numpy as np
        from angelo_agent import gpu_sim_apic_fluid_bridge as bridge
        from angelo_agent.studios.apic_fluid import presets

        if not bridge.apic_native_available():
            self.skipTest("Native bf_intern_angelo_gpu_sim library not present")

        # 1. Zero-lag surface extraction + auto-grow MC buffer on tiny initial cap + real stats.
        with bridge.ApicFluidSession(
            domain_min=(-0.06, -0.06, 0.0), domain_max=(0.06, 0.06, 0.16),
            dx=0.005, max_particles=4096, max_tiles=512, emitter_mode="BLOCK",
            mist_cull_thresh=0.0, backend="CPU",
        ) as sim:
            xs = np.linspace(-0.015, 0.015, 11, dtype=np.float32)
            ys = np.linspace(-0.015, 0.015, 11, dtype=np.float32)
            zs = np.linspace(0.08, 0.11, 11, dtype=np.float32)
            gz, gy, gx = np.meshgrid(zs, ys, xs, indexing="ij")
            sim.seed_particles(np.stack([gx.ravel(), gy.ravel(), gz.ravel()], axis=-1))
            last_st = None
            for fi in range(6):
                last_st = sim.step_frame(frame_dt=1.0 / 24.0, sim_time=fi / 24.0, emit_active=False)
            pos, _vel, age = sim.read_particles()
            self.assertGreater(last_st["max_speed_m_s"], 0.05)
            self.assertTrue(np.isfinite(last_st["max_div"]) and last_st["max_div"] >= 0.0)
            self.assertIn(last_st["pressure_solver"], ("MGPCG", "PCG_RBGS"))
            self.assertGreaterEqual(float(age.min()), 0.0)
            self.assertLessEqual(float(age.max()), 6.0 / 24.0 + 0.05)
            # Trigger MC auto-grow retry with tiny initial max_verts/max_tris = 32.
            mesh = sim.extract_surface_mesh(iso_level=0.5, max_verts=32, max_tris=32)
            self.assertGreater(len(mesh["verts"]), 32)
            self.assertGreater(len(mesh["tris"]), 32)
            # Post-advection surface Z center matches final particle Z center closely (zero 1-substep lag).
            p_mid = 0.5 * (float(pos[:, 2].min()) + float(pos[:, 2].max()))
            m_mid = 0.5 * (float(mesh["verts"][:, 2].min()) + float(mesh["verts"][:, 2].max()))
            self.assertLess(abs(p_mid - m_mid), 0.012)

        # 2. Pour elapsed age (newer particles younger than earlier particles) + collider hits > 0.
        rings = presets.resolve_container_profile("ESPRESSO_CUP")
        with bridge.ApicFluidSession(
            domain_min=(-0.036, -0.036, 0.0), domain_max=(0.036, 0.036, 0.14),
            dx=0.0028, max_particles=12000, max_tiles=1024, emitter_mode="POUR_STREAM", backend="CPU",
        ) as sim_p:
            sim_p.set_lathe_container(rings, center_xy=(0.0, 0.0))
            total_hits = 0
            for fi in range(8):
                st = sim_p.step_frame(
                    frame_dt=1.0 / 24.0, sim_time=fi / 24.0, emit_active=True,
                    inflow_pos=(0.0, 0.0, 0.12), inflow_radius_m=0.0025,
                    inflow_vel=(0.0, 0.0, -0.5), flow_rate_m3_s=4.0e-6,
                )
                total_hits += int(st.get("collider_hits") or 0)
            _p2, _v2, age2 = sim_p.read_particles()
            self.assertGreater(len(age2), 100)
            self.assertGreaterEqual(float(age2.min()), 0.0)
            self.assertLessEqual(float(age2.max()), 8.0 / 24.0 + 0.05)
            # Earlier-spawned particles must have strictly greater elapsed age than freshly emitted particles.
            self.assertGreater(float(age2[:20].mean()), float(age2[-20:].mean()))
            self.assertGreater(total_hits, 0)

    def test_11_all_five_presets_resolve_and_emit_geometry_and_frame_101(self):
        import numpy as np
        from angelo_agent import action_catalog, agent_catalog_examples, gpu_sim_apic_fluid_bridge as bridge
        from angelo_agent.studios.apic_fluid import presets

        # Minimal schema validation across all 5 named presets (all preset-overridable fields omitted).
        scn_h = agent_catalog_examples.SAMPLE_SCENE_HANDLE
        for pname in ("ESPRESSO_POUR", "WATER_SPLASH", "HONEY_DRIP", "MILK_POUR", "CHAMPAGNE_FIZZ"):
            op = action_catalog.validate_operation({
                "kind": "fluid_liquid_sim",
                "target": scn_h,
                "parameters": {"preset": pname},
            })
            self.assertEqual(op["parameters"]["preset"], pname)
            pspec = presets.resolve_liquid_preset(pname)
            self.assertIsNotNone(pspec.get("default_domain_bounds"), pname)
            self.assertGreater(float(pspec.get("default_cell_size_m") or 0.0), 0.0, pname)

        if not bridge.apic_native_available():
            self.skipTest("Native bf_intern_angelo_gpu_sim library not present")

        # Verify each of the 5 named presets produces live particles and non-empty Marching Cubes triangles.
        for pname in ("ESPRESSO_POUR", "WATER_SPLASH", "HONEY_DRIP", "MILK_POUR", "CHAMPAGNE_FIZZ"):
            pspec = presets.resolve_liquid_preset(pname)
            bounds = list(pspec["default_domain_bounds"])
            bmin, bmax = tuple(bounds[:3]), tuple(bounds[3:6])
            em = str(pspec["default_emitter_mode"]).upper()
            cprof = str(pspec["default_container_profile"]).upper()
            rings = presets.resolve_container_profile(cprof) if cprof != "NONE" else ()
            dx = max(float(pspec["default_cell_size_m"]), (max(bmax[i] - bmin[i] for i in range(3)) / 48.0))
            with bridge.ApicFluidSession(
                domain_min=bmin, domain_max=bmax, dx=dx,
                max_particles=8192, max_tiles=1024, emitter_mode=em,
                surface_tension=float(pspec["surface_tension"]),
                kinematic_viscosity=float(pspec["kinematic_viscosity"]),
                mist_cull_thresh=0.0, backend="CPU",
            ) as sim:
                if rings:
                    cx = 0.5 * (bmin[0] + bmax[0])
                    cy = 0.5 * (bmin[1] + bmax[1])
                    sim.set_lathe_container(rings, center_xy=(cx, cy))
                if em == "BLOCK":
                    span = [bmax[i] - bmin[i] for i in range(3)]
                    half = min(0.18 * min(span), dx * 4.5)
                    cx = 0.5 * (bmin[0] + bmax[0])
                    cy = 0.5 * (bmin[1] + bmax[1])
                    cz = bmin[2] + 0.45 * span[2]
                    step = max(1e-4, dx * 0.5)
                    xs = np.arange(cx - half, cx + half + 1e-6, step, dtype=np.float32)
                    ys = np.arange(cy - half, cy + half + 1e-6, step, dtype=np.float32)
                    zs = np.arange(cz - half, cz + half + 1e-6, step, dtype=np.float32)
                    gz, gy, gx = np.meshgrid(zs, ys, xs, indexing="ij")
                    sim.seed_particles(np.stack([gx.ravel(), gy.ravel(), gz.ravel()], axis=-1)[:8000])
                inflow_pos = tuple(pspec.get("default_inflow_pos") or (0.0, 0.0, bmax[2] - 2.0 * dx))
                inflow_r = float(pspec.get("default_inflow_radius_m") or max(0.0025, dx * 1.5))
                inflow_v = tuple(pspec.get("default_inflow_vel") or (0.0, 0.0, -0.45))
                flow_rate = float(pspec.get("default_flow_rate_ml_s", 6.0)) * 1e-6
                last_st = None
                for fi in range(5):
                    last_st = sim.step_frame(
                        frame_dt=1.0 / 24.0, sim_time=fi / 24.0,
                        emit_active=(em == "POUR_STREAM"),
                        inflow_pos=inflow_pos, inflow_radius_m=inflow_r,
                        inflow_vel=inflow_v, flow_rate_m3_s=flow_rate,
                    )
                self.assertGreater(last_st["particle_count"], 50, f"Preset {pname} emitted too few particles")
                iso_lvl = max(0.22, min(0.50, 0.36 * (inflow_r / dx))) if (em == "POUR_STREAM" and dx > inflow_r * 0.75) else 0.5
                mesh = sim.extract_surface_mesh(iso_level=iso_lvl, pool_level_z=last_st["pool_level_z"])
                self.assertGreater(len(mesh["tris"]), 12, f"Preset {pname} produced 0 surface triangles")

    def test_12_fluids_card_ux_log_slider_submodes_and_compact_signatures(self):
        from types import SimpleNamespace
        from angelo_agent import (
            agent_discovery_guides as guides,
            headless_mcp_contract as hmc,
            studio_profiles,
            v30_fluids_card as fc_mod,
        )

        # 1. V30FluidsCard sub-modes, log particle slider, non-sticky preset switch, bound clear confirm & server payload.
        applied = []
        snap_state = {"mesh": "Cube", "out": "/tmp/simcache_a"}
        src = SimpleNamespace(
            snapshot=lambda: fc_mod.Snapshot(
                mesh_name=snap_state["mesh"],
                default_output_dir=snap_state["out"],
                backend_label="METAL GPU",
            ),
            apply=lambda act, preset, host=None, params=None: (applied.append((act, preset, dict(params or {}))) or (True, "success", "ok", "")),
        )
        host = SimpleNamespace(redraw=lambda: None, close=lambda _r="done": None)
        card = fc_mod.V30FluidsCard(src)
        self.assertEqual(card.sim_mode, "LIQUID")
        self.assertFalse(card.use_extra_collider)
        # Switch preset ESPRESSO_POUR -> WATER_SPLASH -> CUSTOM resets pour/container/bubbles/steam (no sticky toggles!).
        card.act("liquid_preset", "WATER_SPLASH", host)
        self.assertFalse(card.pour_stream)
        self.assertEqual(card.container_profile, "BOWL")
        self.assertFalse(card.surface_bubbles)
        self.assertFalse(card.chain_steam)
        card.act("liquid_preset", "CUSTOM", host)
        self.assertEqual(card.container_profile, "NONE")
        # Log slider reaches 5M smoothly (slider_set uses 0..1 fraction) and formats human labels.
        card.act("slider_set", ("particle_log", 1.0), host)
        self.assertEqual(card.particles, 5000000)
        self.assertEqual(fc_mod.format_particles(card.particles), "5.0M")
        card.act("slider_set", ("particle_log", 0.0), host)
        self.assertEqual(card.particles, 256)
        # Coach reveal_control switches tabs & sub-modes cleanly.
        card.reveal_control("smoke_sim")
        self.assertEqual((card.active_tab, card.sim_mode), ("SIM", "SMOKE"))
        card.reveal_control("math_expr")
        self.assertEqual((card.active_tab, card.sim_mode), ("SIM", "MATH"))
        card.reveal_control("cache_clear")
        self.assertEqual(card.active_tab, "CACHE")
        # Clear confirmation resets automatically when output dir or active object changes.
        card.output_field.text = "/tmp/simcache_a"
        card.act("cache_clear", None, host)
        self.assertTrue(card.confirm_clear)
        card.output_field.text = "/tmp/simcache_b"
        card._sync_defaults(src.snapshot())
        self.assertFalse(card.confirm_clear)
        # Dispatch liquid_sim and verify full v4.1.0 APIC params reach source.apply.
        card.reveal_control("liquid_sim")
        card.act("liquid_preset", "ESPRESSO_POUR", host)
        card.act("liquid_sim", None, host)
        self.assertTrue(applied)
        p = applied[-1][2]
        for key in ("liquid_preset", "quality_tier", "container_profile", "pour_stream", "surface_bubbles", "chain_steam", "use_extra_collider"):
            self.assertIn(key, p)

        # 2. Tier-2 compact signatures expose critical preset/chaining fields within <= 600 B.
        sigs = hmc.compact_kind_signatures(["fluid_liquid_sim", "fluid_whitewater_sim", "fluid_vdb_sequence"])
        by_kind = {m["kind"]: m for m in sigs["matches"]}
        for req_k in ("preset", "quality_tier", "emitter_mode", "cell_size_m", "cache_sequence", "alias"):
            self.assertIn(req_k, by_kind["fluid_liquid_sim"]["params"], by_kind["fluid_liquid_sim"])
        for req_k in ("liquid_object", "bubble_mode", "alias"):
            self.assertIn(req_k, by_kind["fluid_whitewater_sim"]["params"], by_kind["fluid_whitewater_sim"])
        for req_k in ("sim_mode", "advection_mode", "liquid_object"):
            self.assertIn(req_k, by_kind["fluid_vdb_sequence"]["params"], by_kind["fluid_vdb_sequence"])

        # 3. Dedicated sparse-apic-fluid guide resource & vfx/fluids studio profile.
        txt = guides.render_guide("apic")
        self.assertIn("fluid_liquid_sim", txt)
        self.assertIn("TILE_CAPACITY_EXCEEDED", txt)
        self.assertLess(len(txt.encode("utf-8")), 6144)
        self.assertIn("fluid_liquid_sim", studio_profiles.STUDIO_PROFILES["vfx"]["kinds"])
        self.assertEqual(studio_profiles.PROFILE_ALIASES.get("fluids"), "vfx")


if __name__ == "__main__":
    unittest.main()
