# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Comprehensive host test suite for Angelo v3.3.0 End-to-End Stylized & Avatar Hair Studio.

Tests NO_NUMPY_OK imports, schema/registry parity, adversarial strand geometries (quad strips,
tri tips, thick strips, closed tubes, bent S-curves, multi-region hairstyles + accessories),
strip UV invariants, optimizer/rhythm invariants, texture v2 determinism & normal-length bounds,
parallel-transport Bone Roll & smooth 4-bone weights, 1000-frame Verlet stability, frame-preserving
head refit, pinned customization shape keys, VRChat preflight rules, and Unity companion output.
"""

import suite_isolation  # noqa: F401

import math
import subprocess
import sys
import unittest
from pathlib import Path

ADDON_PARENT = Path(__file__).resolve().parents[3] / "scripts" / "addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))


def _make_open_ribbon(origin, length=0.22, width=0.04, rings=8, cols=3, bend_x=0.0, bend_y=0.0, tri_tip=False):
    """Build an open quad ribbon (optionally ending in a tapered triangle-fan apex)."""
    verts = []
    ring_ids = []
    for ri in range(rings):
        t = ri / float(rings if tri_tip else max(1, rings - 1))
        w_cur = width * (1.0 - 0.65 * (t ** 1.4))
        cx = origin[0] + bend_x * math.sin(t * math.pi)
        cy = origin[1] + bend_y * (t ** 1.5)
        cz = origin[2] - length * t
        row = []
        for ci in range(cols):
            u = (ci / float(max(1, cols - 1))) - 0.5
            row.append(len(verts))
            verts.append((cx + u * w_cur, cy, cz))
        ring_ids.append(row)

    faces = []
    for ri in range(rings - 1):
        ra, rb = ring_ids[ri], ring_ids[ri + 1]
        for ci in range(cols - 1):
            faces.append((ra[ci], ra[ci + 1], rb[ci + 1], rb[ci]))
    if tri_tip:
        apex = len(verts)
        verts.append((origin[0], origin[1] + bend_y, origin[2] - length))
        rl = ring_ids[-1]
        for ci in range(cols - 1):
            faces.append((rl[ci], rl[ci + 1], apex))
    return verts, faces


def _make_thick_strand(origin, length=0.26, width=0.045, thickness=0.014, rings=9, sides=6,
                       bend_x=0.02, bend_y=-0.02, tri_tip=True, s_curve=False):
    """Build a thickened strip or tube strand with optional S-curve and tapered apex."""
    verts = []
    ring_ids = []
    for ri in range(rings):
        t = ri / float(rings if tri_tip else max(1, rings - 1))
        taper = max(0.18, 1.0 - 0.72 * (t ** 1.5))
        wx = width * 0.5 * taper
        ty = thickness * 0.5 * taper
        if s_curve:
            cx = origin[0] + bend_x * math.sin(t * 2.0 * math.pi)
            cy = origin[1] + bend_y * math.cos(t * math.pi)
        else:
            cx = origin[0] + bend_x * math.sin(t * math.pi)
            cy = origin[1] + bend_y * (t ** 1.3)
        cz = origin[2] - length * t
        row = []
        for si in range(sides):
            ang = 2.0 * math.pi * (si / float(sides))
            row.append(len(verts))
            verts.append((cx + wx * math.cos(ang), cy + ty * math.sin(ang), cz))
        ring_ids.append(row)

    faces = []
    for ri in range(rings - 1):
        ra, rb = ring_ids[ri], ring_ids[ri + 1]
        for si in range(sides):
            sj = (si + 1) % sides
            faces.append((ra[si], ra[sj], rb[sj], rb[si]))
    if tri_tip:
        apex = len(verts)
        cx = origin[0]
        cy = origin[1] + (bend_y * -1.0 if s_curve else bend_y)
        verts.append((cx, cy, origin[2] - length))
        rl = ring_ids[-1]
        for si in range(sides):
            sj = (si + 1) % sides
            faces.append((rl[si], rl[sj], apex))
    return verts, faces


def _merge_meshes(parts):
    verts, faces = [], []
    for pv, pf in parts:
        off = len(verts)
        verts.extend(pv)
        for f in pf:
            faces.append(tuple(i + off for i in f))
    return verts, faces


def _build_full_hairstyle_fixture():
    """Adversarial multi-region hairstyle: bangs (tri-tip), sides (thick), back (S-curve), twintails, + flower accessory."""
    parts = [
        # 3 front bangs (uniform widths initially so rhythm lint can detect & fix monotony!)
        _make_open_ribbon((-0.035, -0.105, 0.08), length=0.14, width=0.034, rings=8, cols=3, bend_y=-0.015, tri_tip=True),
        _make_open_ribbon((0.000, -0.110, 0.085), length=0.14, width=0.034, rings=8, cols=3, bend_y=-0.015, tri_tip=True),
        _make_open_ribbon((0.035, -0.105, 0.08), length=0.14, width=0.034, rings=8, cols=3, bend_y=-0.015, tri_tip=True),
        # Left & Right side locks (thick diamond strips)
        _make_thick_strand((0.095, -0.04, 0.06), length=0.22, width=0.04, thickness=0.012, rings=9, sides=4, bend_x=0.015, tri_tip=True),
        _make_thick_strand((-0.095, -0.04, 0.06), length=0.22, width=0.04, thickness=0.012, rings=9, sides=4, bend_x=-0.015, tri_tip=True),
        # Long back hair locks (S-curve closed tubes)
        _make_thick_strand((0.03, 0.105, 0.07), length=0.32, width=0.048, thickness=0.036, rings=12, sides=6, bend_x=0.018, bend_y=0.025, tri_tip=True, s_curve=True),
        _make_thick_strand((-0.03, 0.105, 0.07), length=0.32, width=0.048, thickness=0.036, rings=12, sides=6, bend_x=-0.018, bend_y=0.025, tri_tip=True, s_curve=True),
        # Left & Right long twintails (off-center roots, long length)
        _make_thick_strand((0.12, 0.04, 0.05), length=0.38, width=0.044, thickness=0.022, rings=12, sides=6, bend_x=0.04, bend_y=0.02, tri_tip=True),
        _make_thick_strand((-0.12, 0.04, 0.05), length=0.38, width=0.044, thickness=0.022, rings=12, sides=6, bend_x=-0.04, bend_y=0.02, tri_tip=True),
        # Tiny compact flower accessory near left bang
        _make_open_ribbon((0.08, -0.08, 0.06), length=0.018, width=0.018, rings=3, cols=3, tri_tip=False),
    ]
    return _merge_meshes(parts)


class TestHairV330HostSuite(unittest.TestCase):
    def test_no_numpy_ok_imports_and_registry_parity(self):
        """All *_spec, *_math, VRChat rules, and HairCard modules must import with numpy blocked."""
        code = (
            "import sys; sys.modules['numpy'] = None; "
            f"sys.path.insert(0, {str(ADDON_PARENT)!r}); "
            "from angelo_agent import ("
            "hair_strand_spec, hair_strand_math, hair_strip_uv_math, hair_optimize_math, "
            "hair_texture_v2_math, hair_hm_spec, hair_hm_math, hair_rig_math, hair_refit_math, engine_vrchat_rules, "
            "vrchat_companion, hair_v330_spec, hair_card, hair_card_sections, "
            "action_v300_registry, action_v260_registry, derived_geometry); "
            "verbs = set(hair_v330_spec.HAIR_V330_SCHEMAS); "
            "assert len(verbs) == 9; "
            "assert verbs <= set(action_v300_registry.V300_SCHEMAS); "
            "assert verbs <= set(action_v260_registry.V260_SCHEMAS); "
            "assert verbs <= set(action_v260_registry.V260_MUTATIONS); "
            "assert verbs <= set(action_v260_registry.V260_NOTES); "
            "assert verbs <= set(derived_geometry.GEOMETRY_KEEPS); "
            "print('OK', len(verbs))"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, f"NO_NUMPY_OK failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
        self.assertIn("OK 9", proc.stdout)

    def test_phase0_strand_analysis_and_regions(self):
        from angelo_agent import hair_strand_math as smath
        verts, faces = _build_full_hairstyle_fixture()
        analysis = smath.analyze_hair_mesh(verts, faces, head_center=(0.0, 0.0, 0.0), head_radii=(0.10, 0.11, 0.12))
        self.assertEqual(len(analysis.strands), 10)
        self.assertEqual(analysis.unresolved_count, 0)
        regions = {s.region for s in analysis.strands}
        self.assertTrue({"bangs", "side_l", "side_r", "back", "twintail_l", "twintail_r", "accessory"} <= regions)
        topos = {s.topology for s in analysis.strands}
        self.assertTrue({"TRI_TIP", "THICK_STRIP", "CLOSED_TUBE", "OPEN_STRIP"} <= topos)

    def test_pillar2_strip_uv_invariants_and_accessory_split(self):
        from angelo_agent import hair_strand_math as smath, hair_strip_uv_math as uvmath
        verts, faces = _build_full_hairstyle_fixture()
        analysis = smath.analyze_hair_mesh(verts, faces, head_center=(0.0, 0.0, 0.0), head_radii=(0.10, 0.11, 0.12))
        for mode in ("STRIP", "STANDARD"):
            res = uvmath.compute_strip_uvs(verts, faces, analysis, mode=mode, padding_px=8, resolution=2048, separate_accessories=True)
            m = res["metrics"]
            self.assertEqual(m["inverted_tris"], 0, f"{mode}: inverted tris")
            self.assertEqual(m["zero_area_tris"], 0, f"{mode}: zero-area tris")
            self.assertEqual(m["v_reversals"], 0, f"{mode}: V reversals")
            self.assertEqual(m["overlaps"], 0, f"{mode}: box overlaps")
            self.assertGreaterEqual(m["min_gutter_px"], 8.0, f"{mode}: gutter < 8px")
            self.assertEqual(m["accessories_separated"], 1)
            self.assertIsNotNone(res["accessory_face_uvs"])
            self.assertGreater(m["seam_edge_count"], 0)

    def test_pillar1_optimizer_and_rhythm_invariants(self):
        from angelo_agent import hair_optimize_math as omath, hair_strand_math as smath, hair_strip_uv_math as uvmath
        verts, faces = _build_full_hairstyle_fixture()
        analysis = smath.analyze_hair_mesh(verts, faces, head_center=(0.0, 0.0, 0.0), head_radii=(0.10, 0.11, 0.12))
        uv_res = uvmath.compute_strip_uvs(verts, faces, analysis, mode="STRIP")

        # Optimize by 40% while preserving roots, tips, curls & strip UVs
        opt = omath.optimize_hair_strands(verts, faces, analysis, face_uvs=uv_res["face_uvs"], reduction_ratio=0.40)
        om = opt["metrics"]
        self.assertLess(om["post_tris"], om["pre_tris"])
        self.assertEqual(om["non_manifold_edges"], 0)
        self.assertEqual(om["degenerate_faces"], 0)
        self.assertLessEqual(om["max_centerline_err_frac"], 0.005)
        self.assertGreater(om["removed_rings"], 0)
        # Verify impossible tiny budget reports shortfall honestly without destroying roots/tips
        opt_tiny = omath.optimize_hair_strands(verts, faces, analysis, target_tris=12)
        self.assertGreater(opt_tiny["metrics"]["shortfall_tris"], 0)
        self.assertTrue(opt_tiny["metrics"]["shortfall_reason"])

        # L/M/S Rhythm variation keeps root ring displacement strictly 0.0
        rhy = omath.apply_hair_rhythm(verts, analysis, width_var=0.25, bend_var=0.20, splay_var=0.15, seed=11)
        self.assertLessEqual(rhy["metrics"]["max_root_displacement_m"], 1e-6)
        post_a = smath.analyze_hair_mesh(rhy["verts"], faces, head_center=(0.0, 0.0, 0.0), head_radii=(0.10, 0.11, 0.12))
        audit = omath.audit_hair_rhythm(post_a)
        self.assertGreaterEqual(audit["rhythm_score"], 50.0)

    def test_pillar3_texture_v2_determinism_normals_blush_and_colorways(self):
        import numpy as np
        from angelo_agent import hair_strand_math as smath, hair_strip_uv_math as uvmath, hair_texture_v2_math as tmath
        verts, faces = _build_full_hairstyle_fixture()
        analysis = smath.analyze_hair_mesh(verts, faces, head_center=(0.0, 0.0, 0.0), head_radii=(0.10, 0.11, 0.12))
        uv_res = uvmath.compute_strip_uvs(verts, faces, analysis, mode="STRIP")

        # Repeated seeded runs must match within <= 1/255 (exact deterministic here!)
        ci1, h1, n1 = tmath.generate_anisotropic_fibers(128, 128, seed=7, strand_boxes=uv_res["strand_boxes"])
        ci2, h2, n2 = tmath.generate_anisotropic_fibers(128, 128, seed=7, strand_boxes=uv_res["strand_boxes"])
        self.assertLessEqual(float(np.max(np.abs(ci1 - ci2))), 1.0 / 255.0)
        self.assertLessEqual(float(np.max(np.abs(n1 - n2))), 1.0 / 255.0)

        # Decoded tangent-space normal length error <= 0.01, zero NaN/inf
        n_xyz = n1 * 2.0 - 1.0
        len_err = float(np.max(np.abs(np.linalg.norm(n_xyz, axis=-1) - 1.0)))
        self.assertLessEqual(len_err, 0.01)
        self.assertEqual(int(np.isnan(n1).sum() + np.isinf(n1).sum()), 0)

        # Angel-ring specular mask bounded [0, 1]
        spec = tmath.generate_angel_ring_spec_mask(128, 128, strand_boxes=uv_res["strand_boxes"])
        self.assertGreaterEqual(float(spec.min()), 0.0)
        self.assertLessEqual(float(spec.max()), 1.0)

        # Toon-safe AO shadow floor strictly honored
        bake = tmath.compute_vertex_soft_bake(verts, faces, head_center=(0.0, 0.0, 0.0), head_radii=(0.10, 0.11, 0.12), shadow_floor=0.55)
        self.assertGreaterEqual(min(bake["ao"]), 0.55 - 1e-6)

        # Face blush MUST be strictly 0.0 on back hair / twintails / nape, and > 0 on front bangs tips!
        blush = tmath.compute_face_blush_weights(verts, analysis, strength=0.30)
        for s in analysis.strands:
            if s.region in ("back", "twintail_l", "twintail_r", "accessory"):
                for vi in s.vertex_indices:
                    self.assertEqual(blush[vi], 0.0, f"Blush leaked onto {s.region}")
            elif s.region == "bangs" and s.tip_vertex >= 0:
                self.assertGreater(blush[s.tip_vertex], 0.05)

        # All 8 colorway presets produce finite RGBA + distinct harmonized shadow colors
        ao_uv = tmath.rasterize_vertex_scalar_to_uv(128, faces, uv_res["face_uvs"], bake["ao"])
        shadows = set()
        for key, preset in tmath.COLORWAY_PRESETS.items():
            rgba, sh_rgb, _mid = tmath.apply_gradient_map_colorway(
                ci1, preset["stops"], ao_map=ao_uv, shadow_hsv_shift=preset["shadow_hsv_shift"],
            )
            self.assertEqual(rgba.shape, (128, 128, 4))
            self.assertEqual(int(np.isnan(rgba).sum()), 0)
            self.assertGreaterEqual(float(rgba.min()), 0.0)
            self.assertLessEqual(float(rgba.max()), 1.0)
            shadows.add(sh_rgb)
        self.assertEqual(len(shadows), len(tmath.COLORWAY_PRESETS))

    def test_pillar4_rig_parallel_transport_weights_and_1000frame_verlet(self):
        import numpy as np
        from angelo_agent import hair_rig_math as rmath, hair_strand_math as smath, vrm_spring_solver as spring
        verts, faces = _build_full_hairstyle_fixture()
        analysis = smath.analyze_hair_mesh(verts, faces, head_center=(0.0, 0.0, 0.0), head_radii=(0.10, 0.11, 0.12))

        plan = rmath.cluster_strands_for_bones(analysis, bone_budget=20, max_bones_per_chain=5, head_bone="Head")
        self.assertGreater(len(plan["chains"]), 0)
        self.assertLessEqual(plan["total_bones"], 20)
        fc = plan["frame_checks"]
        self.assertLessEqual(fc["max_ortho_err"], 1e-5)
        self.assertEqual(fc["negative_handed_frames"], 0)
        self.assertEqual(fc["roll_flips"], 0)
        # Verify L/R sides are NEVER cross-clustered into one chain
        for ch in plan["chains"]:
            sides = {rmath._side_tag(analysis.strands[si], analysis.head_center) for si in ch["strand_indices"]}
            self.assertEqual(len(sides), 1, f"Chain {ch['name']} mixed sides {sides}")

        wres = rmath.compute_smooth_hair_weights(verts, faces, analysis, plan, head_bone="Head", smooth_iters=2, max_influences=4)
        wm = wres["metrics"]
        self.assertLessEqual(wm["max_weight_sum_err"], 1e-5)
        self.assertLessEqual(wm["max_influences_used"], 4)
        self.assertLessEqual(wm["root_head_err_max"], 1e-5)
        self.assertGreater(wm["pinned_root_verts"], 0)

        # 1000-frame Verlet stability check with fitted Head/Neck/Chest/Arm colliders
        colliders = rmath.fit_avatar_body_colliders(analysis.head_center, analysis.head_radii)
        self.assertEqual(len(colliders), 7)
        world = spring.SpringBoneWorld()
        for c in colliders:
            world.add_collider(spring.SpringCollider(shape=c["shape"], head=c["head"], tail=c["tail"], radius=c["radius"], group=c["group"]))
        for ch in plan["chains"]:
            for b in ch["bones"]:
                world.add_joint(spring.SpringJoint(b["name"], b["head"], b["tail"], stiffness=0.6, drag_force=0.3, gravity_power=0.3, hit_radius=0.015))
        dt = 1.0 / 60.0
        for step in range(1000):
            ext = np.array([math.sin(step * 0.1) * 0.4, 0.1, -0.3], dtype=np.float64)
            for j in world.joints:
                h_np = j.curr_tail - j.rest_dir * j.length
                vel = (j.curr_tail - j.prev_tail) * (1.0 - j.drag_force)
                nxt = j.curr_tail + vel + (j.rest_dir * j.stiffness + ext) * (dt * dt * 15.0)
                for col in world.colliders:
                    nxt = col.resolve(nxt, j.hit_radius)
                self.assertTrue(np.isfinite(nxt).all(), f"NaN/Inf at frame {step}")
                j.prev_tail = j.curr_tail.copy()
                j.curr_tail = nxt

    def test_pillar5_head_refit_and_pinned_custom_shapekeys(self):
        from angelo_agent import hair_refit_math as rfmath, hair_rig_math as rmath, hair_strand_math as smath
        verts, faces = _build_full_hairstyle_fixture()
        analysis = smath.analyze_hair_mesh(verts, faces, head_center=(0.0, 0.0, 0.0), head_radii=(0.10, 0.11, 0.12))
        plan = rmath.cluster_strands_for_bones(analysis, bone_budget=20)

        # Refit onto a 15% larger, shifted head
        refit = rfmath.refit_hair_strands_to_head(
            verts, analysis,
            dst_head_center=(0.02, -0.01, 0.05),
            dst_head_radii=(0.115, 0.126, 0.138),
            clearance_mm=3.5,
            preserve_thickness=True,
            bone_chains=plan["chains"],
        )
        rm = refit["metrics"]
        self.assertEqual(rm["penetration_verts_over_0_5mm"], 0)
        self.assertLessEqual(rm["thickness_drift_p95_pct"], 5.0)
        self.assertEqual(len(refit["fitted_chains"]), len(plan["chains"]))

        # Customization shape keys: strict root pinning <= 0.1 mm
        sk = rfmath.generate_customization_shapekey_deltas(verts, analysis)
        sm = sk["metrics"]
        self.assertGreaterEqual(sm["generated_count"], 10)
        self.assertLessEqual(sm["max_root_displacement_mm"], 0.1)
        self.assertIn("Bangs_Long", sm["keys"])
        self.assertIn("Twintail_Spread", sm["keys"])
        self.assertIn("Hair_Volume", sm["keys"])

    def test_pillar6_vrchat_rules_manifest_and_companion_cs(self):
        from angelo_agent import engine_rules, vrchat_companion as vrc
        self.assertIn("VRCHAT", engine_rules.TARGETS)
        self.assertEqual(engine_rules.ENGINE_INFLUENCES["VRCHAT"], 4)

        # Evaluate VRChat preflight on high-poly & quest-tier hair facts using canonical facts shape
        import test_native_engine_preflight as pre_helpers
        facts_high = pre_helpers.facts(
            pre_helpers.obj("HairMesh", "MESH", triangles=42000, materials=["M1", "M2", "M3", "M4"], uv_maps=["UVMap_HairStrip"]),
            pre_helpers.obj("HairRig", "ARMATURE", bones=[f"Hair_Back_{i}" for i in range(72)]),
            armatures=[pre_helpers.armature("HairRig", roots=("Head",), leaves=10)],
        )
        findings = engine_rules.evaluate(facts_high, "VRCHAT", "FBX", {"add_leaf_bones": False})
        codes = {f["code"] for f in findings}
        self.assertIn("vrchat_tris_pc", codes)
        self.assertIn("vrchat_material_slots", codes)
        self.assertIn("vrchat_physbone_budget", codes)

        # Verify manifest schema + asymmetric Blender->Unity axis conversion
        u_vec = vrc.blender_to_unity_vec3((0.12, -0.08, 0.25))
        self.assertEqual(u_vec, [-0.12, 0.25, 0.08])
        manifest = vrc.build_vrchat_hair_manifest(
            asset_name="EphemeralTestHair", fbx_filename="EphemeralTestHair.fbx",
            mesh_entries=[{"name": "HairMesh", "path": "HairMesh", "triangles": 12000}],
            bone_entries=[{"name": "Head", "path": "Armature/Head", "head_unity": [0, 1.5, 0], "tail_unity": [0, 1.65, 0]}],
            chains=[], colliders=[], materials=[], total_tris=12000,
        )
        for req_key in ("schema_version", "generator_version", "asset_id", "coordinate_system", "unit_scale",
                        "root_path", "mesh_paths", "bone_paths", "rest_transforms", "chains", "collider_bindings",
                        "materials", "texture_paths", "colorways", "blendshapes", "platform_profile"):
            self.assertIn(req_key, manifest)
        self.assertEqual(manifest["platform_profile"]["scope"], "HAIR_ONLY_ESTIMATE")
        self.assertTrue(manifest["platform_profile"]["pc_advisory_pass"])
        self.assertFalse(manifest["platform_profile"]["quest_advisory_pass"])

        cs = vrc.generate_unity_companion_cs()
        self.assertIn("#if UNITY_EDITOR", cs)
        self.assertIn("Undo.RegisterFullObjectHierarchyUndo", cs)
        self.assertIn("ValidateDryRun", cs)
        self.assertIn("VRC.SDK3.Dynamics.PhysBone.Components.VRCPhysBone", cs)
        self.assertIn("nadena.dev.modular_avatar.core.ModularAvatarMeshSettings", cs)


if __name__ == "__main__":
    unittest.main()
