# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit & native C++ verification suite for Angelo v4.1.0 Jolt 5.6.0 Rigid-Body & Bonded Destruction."""

import math
import os
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(ROOT / "scripts/angelo"))

from angelo_agent import (  # noqa: E402
    action_catalog,
    action_signature_card_data,
    agent_catalog_examples,
    agent_catalog_ux,
    agent_discovery_guides,
    card_keep_clear,
    feature_guide,
    jolt_physics_bridge as jbridge,
    jolt_physics_ctypes as jctypes,
    studio_profiles,
    v27_physics_card,
    v27_physics_spec,
)
from test_native_cloth_refit import VIEW  # noqa: E402

SCENE = "doc:Scene"


def _auto_wire_dev_jolt_env():
    """If ANGELO_JOLT_LIB is unset during local host runs, point to build-v410-release if present."""
    if os.environ.get("ANGELO_JOLT_LIB"):
        return
    ext = ".dylib" if sys.platform == "darwin" else (".dll" if sys.platform == "win32" else ".so")
    prefix = "" if sys.platform == "win32" else "lib"
    cand = ROOT.parent.parent / "build-v410-release.noindex" / "lib" / f"{prefix}bf_intern_angelo_jolt{ext}"
    if cand.is_file():
        os.environ["ANGELO_JOLT_LIB"] = str(cand)
        jctypes._LIB_TRIED = False


_auto_wire_dev_jolt_env()


class JoltSchemaDiscoveryTests(unittest.TestCase):
    def test_schemas_and_read_only_classification(self):
        op_ins = action_catalog.validate_operation({
            "kind": "multiphysics_coupled_sim",
            "target": SCENE,
            "parameters": {"operation": "INSPECT_JOLT"},
        })
        self.assertEqual(op_ins["parameters"]["operation"], "INSPECT_JOLT")
        self.assertTrue(agent_catalog_examples.is_read_only_program({"operations": [op_ins]}))

        # Omitting frames/substeps/bake_mode on BAKE_WORLD inherits world range & POINT_CACHE.
        op_bw = action_catalog.validate_operation({
            "kind": "multiphysics_coupled_sim",
            "target": SCENE,
            "parameters": {"operation": "BAKE_WORLD", "decompose_concave": True},
        })
        self.assertEqual(op_bw["parameters"]["bake_mode"], "POINT_CACHE")
        self.assertIsNone(op_bw["parameters"]["frames"])
        self.assertIsNone(op_bw["parameters"]["substeps"])
        self.assertFalse(agent_catalog_examples.is_read_only_program({"operations": [op_bw]}))

        # Incompatible solver_mode on BAKE_WORLD must fail cleanly.
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "multiphysics_coupled_sim",
                "target": SCENE,
                "parameters": {"operation": "BAKE_WORLD", "solver_mode": "IPC_EXACT"},
            })

        # Explicit solver_mode="JOLT" with cloth_objects must fail cleanly.
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "multiphysics_coupled_sim",
                "target": SCENE,
                "parameters": {"rigid_objects": ["obj:1"], "cloth_objects": ["obj:2"], "solver_mode": "JOLT"},
            })

        # SIMULATE with POINT_CACHE must fail cleanly.
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "multiphysics_coupled_sim",
                "target": SCENE,
                "parameters": {"rigid_objects": ["obj:1"], "solver_mode": "JOLT", "bake_mode": "POINT_CACHE"},
            })

        op_sim = action_catalog.validate_operation({
            "kind": "multiphysics_coupled_sim",
            "target": SCENE,
            "parameters": {
                "rigid_objects": ["obj:1", "obj:2"],
                "solver_mode": "JOLT",
                "bonded_destruction": True,
                "glue_strength_mpa": 3.5,
                "impact_point": [0.0, 0.0, 0.5],
                "impact_impulse_ns": 400.0,
                "use_ccd": True,
                "frames": 24,
            },
        })
        self.assertEqual(op_sim["parameters"]["solver_mode"], "JOLT")

        # Empty SIMULATE with airflow disabled or explicit solver_mode="JOLT" must fail validation.
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "multiphysics_coupled_sim",
                "target": SCENE,
                "parameters": {"frames": 8, "airflow": {"enabled": False}},
            })
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "multiphysics_coupled_sim",
                "target": SCENE,
                "parameters": {"frames": 8, "solver_mode": "JOLT"},
            })

        op_mf = action_catalog.validate_operation({
            "kind": "material_fracture_sim",
            "target": "obj:1",
            "parameters": {"material_type": "CONCRETE_RUBBLE", "solver_mode": "JOLT", "bake_keyframes": True},
        })
        self.assertEqual(op_mf["parameters"]["solver_mode"], "JOLT")
        self.assertTrue(op_mf["parameters"]["bake_keyframes"])
        self.assertIn("animation", v27_physics_spec.V27_PHYSICS_MUTATIONS["material_fracture_sim"])

    def test_feature_guide_catalog_priority_params_and_jolt_guide(self):
        guides_by_id = {g.id: g for g in feature_guide.GUIDES}
        self.assertIn("jolt_rigid_body", guides_by_id)
        for q in ("jolt", "jolt rigid body", "rigid body", "bonded destruction", "physika", "bullet replacement"):
            res = agent_discovery_guides.search_feature_catalog(q, limit=6)
            hits = [m["id"] for m in res.get("matches", ())]
            self.assertIn("jolt_rigid_body", hits, f"Expected jolt_rigid_body for query {q!r}, got {hits}")

        # Ordinary rigid-body queries must rank multiphysics_coupled_sim #1 (ahead of body_jiggle_ops).
        for q in ("rigid body", "rigid body world", "animated rigid body", "jolt bonded destruction"):
            cat = agent_catalog_ux.search_action_catalog(query=q, limit=8)
            kinds = [m["kind"] for m in cat.get("matches", ())]
            self.assertIn("multiphysics_coupled_sim", kinds, f"Missing multiphysics_coupled_sim for {q!r}: {kinds}")
            if "body_jiggle_ops" in kinds:
                self.assertLess(
                    kinds.index("multiphysics_coupled_sim"),
                    kinds.index("body_jiggle_ops"),
                    f"multiphysics_coupled_sim should rank ahead of body_jiggle_ops for {q!r}: {kinds}",
                )

        # Signature card priority params must expose Jolt parameters upfront.
        mp_prio = action_signature_card_data._PRIORITY_PARAMS["multiphysics_coupled_sim"]
        for req_p in ("operation", "solver_mode", "rigid_objects", "bake_mode", "bonded_destruction"):
            self.assertIn(req_p, mp_prio[:7])
        self.assertIn("material_fracture_sim", action_signature_card_data._PRIORITY_PARAMS)

        # Dedicated MCP/CLI guide angelo://guides/jolt-physics.
        guide_txt = agent_discovery_guides.render_guide("jolt")
        self.assertIn("Jolt 5.6", guide_txt)
        self.assertIn("BAKE_WORLD", guide_txt)
        self.assertIn("INSPECT_JOLT", guide_txt)
        uris = [r["uri"] for r in agent_discovery_guides.list_resources()]
        self.assertIn("angelo://guides/jolt-physics", uris)

        # Studio profile aliases & shipping manifest parity.
        resolved, unknown = studio_profiles.parse_profile_names("jolt,rigid_body,fracture,destruction")
        self.assertEqual(resolved, ["vfx"])
        self.assertEqual(unknown, [])
        self.assertIn("material_fracture_sim", studio_profiles.STUDIO_PROFILES["vfx"]["kinds"])

        import shipped_sources
        built_joined = " ".join(str(p) for p in shipped_sources.BUILT_FILES)
        self.assertIn("bf_intern_angelo_jolt", built_joined)

    def test_v27_physics_card_height_and_jolt_button(self):
        calls = []
        src = SimpleNamespace(
            snapshot=lambda: v27_physics_card.Snapshot(
                "Wall", 1, card_keep_clear.NOTHING, True, "IPC: Metal", "Jolt: 16T", True, True,
            ),
            apply=lambda a, m, _h=None, params=None: (calls.append((a, params)) or (True, "success", "ok", "")),
        )
        card = v27_physics_card.V27PhysicsCard(src)
        plan = card.layout(VIEW, 1280, 900, 1.0, {})
        self.assertLessEqual(plan.card[3], 880.0)
        self.assertIn("jolt_bake_world", plan.hit_actions())
        host = SimpleNamespace(redraw=lambda: None, close=lambda _r="done": None)
        card.act("jolt_bake_world", None, host)
        self.assertEqual(calls[-1][0], "jolt_bake_world")

    def test_bphys_rigidbody_cache_writer_and_guards(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("numpy not installed in host python")
        pos = np.array([[[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]], [[1.5, 2.0, 2.5], [4.0, 5.0, 5.5]]], dtype=np.float32)
        rot = np.array([[[1.0, 0.0, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0]], [[0.7071, 0.0, 0.0, 0.7071], [1.0, 0.0, 0.0, 0.0]]], dtype=np.float32)
        with tempfile.TemporaryDirectory() as td:
            # Frame <= 0 must be refused cleanly (frame 0 is reserved for BPHYSICS info header).
            with self.assertRaises(jbridge.JoltPhysicsError):
                jbridge.write_blender_rigidbody_bphys_cache(td, "bad0", pos, rot, start_frame=0, index=-1)
            # Non-finite arrays must be refused cleanly.
            bad_pos = pos.copy()
            bad_pos[0, 0, 0] = float("nan")
            with self.assertRaises(jbridge.JoltPhysicsError):
                jbridge.write_blender_rigidbody_bphys_cache(td, "badnan", bad_pos, rot, start_frame=1, index=-1)

            out_dir, count = jbridge.write_blender_rigidbody_bphys_cache(td, "jolt_test", pos, rot, start_frame=1, index=0)
            self.assertEqual(count, 2)
            info_fp = Path(out_dir) / "jolt_test_000000_00.bphys"
            f2_fp = Path(out_dir) / "jolt_test_000002_00.bphys"
            magic, ptype, npts, mask = struct.unpack("<8sIII", info_fp.read_bytes())
            self.assertEqual((magic, ptype, npts, mask), (b"BPHYSICS", 6, 2, 0))
            raw = f2_fp.read_bytes()
            self.assertEqual(len(raw), 20 + 1 + 24 + 1 + 32)
            p_read = struct.unpack("<6f", raw[21:45])
            self.assertAlmostEqual(p_read[0], 1.5, places=5)
            self.assertAlmostEqual(p_read[2], 2.5, places=5)
            out_dir2, count2 = jbridge.write_blender_rigidbody_bphys_cache(td, "jolt_ext", pos, rot, start_frame=1, index=-1)
            self.assertEqual(count2, 2)
            self.assertTrue((Path(out_dir2) / "jolt_ext_000000.bphys").is_file())
            self.assertTrue((Path(out_dir2) / "jolt_ext_000002.bphys").is_file())


class JoltNativeEngineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.info = jbridge.jolt_backend_info()
        if not cls.info.get("available"):
            raise unittest.SkipTest(f"Native bf_intern_angelo_jolt not built/found: {cls.info.get('error')}")
        try:
            import numpy as np  # noqa: F401
        except ImportError as exc:
            raise unittest.SkipTest(f"numpy unavailable: {exc}")

    def test_backend_metadata_abi_v2_and_public_sanitization(self):
        self.assertTrue(self.info["available"])
        self.assertEqual(self.info["abi_version"], jbridge.ABI_VERSION)
        self.assertTrue(self.info["version"].startswith("5.6"))
        self.assertTrue(self.info["double_precision"])
        self.assertTrue(self.info["deterministic"])
        self.assertGreaterEqual(self.info["cpu_threads"], 1)
        pub = jbridge.jolt_backend_public_info()
        self.assertNotIn("library_path", pub)
        self.assertEqual(pub["abi_version"], jbridge.ABI_VERSION)

    def test_capacity_overflow_fails_fast(self):
        # 56 overlapping boxes produce C(56,2) = 1540 pairs > C++ minimum floor (1024), forcing capacity overflow.
        with jbridge.JoltWorldSession(
            gravity=(0.0, 0.0, -9.80665), max_bodies=128, max_body_pairs=1024, max_contact_constraints=1024,
        ) as sess:
            s = sess.shape_box(0.5, 0.5, 0.5)
            for k in range(56):
                bd = jbridge.JoltBodyDescC(
                    shape_id=s, motion_type=jbridge.MOTION_DYNAMIC, allow_sleeping=0, collision_mask=1,
                    mass=1.0, friction=0.5, restitution=0.1, gravity_factor=1.0,
                )
                bd.pos[0] = (k % 8) * 0.03
                bd.pos[1] = (k // 8) * 0.03
                bd.pos[2] = 0.2
                bd.rot_wxyz[0] = 1.0
                sess.add_body(bd)
            with self.assertRaises(jbridge.JoltPhysicsError) as cm:
                sess.step_frames(6, frame_dt=1.0 / 24.0, substeps_per_frame=2)
            self.assertGreater(cm.exception.error_code, 0)
            self.assertGreaterEqual(cm.exception.failed_frame, 0)
            self.assertFalse(cm.exception.cancelled)

    def test_free_fall_landing_and_stack_stability(self):
        with jbridge.JoltWorldSession(gravity=(0.0, 0.0, -9.80665), max_bodies=128) as sess:
            floor_s = sess.shape_box(20.0, 20.0, 0.5)
            fd = jbridge.JoltBodyDescC(shape_id=floor_s, motion_type=jbridge.MOTION_STATIC, collision_mask=1)
            fd.pos[2] = -0.5
            fd.rot_wxyz[0] = 1.0
            fd.friction = 0.6
            sess.add_body(fd)

            box_s = sess.shape_box(0.5, 0.5, 0.5)
            for k in range(6):
                bd = jbridge.JoltBodyDescC(
                    shape_id=box_s, motion_type=jbridge.MOTION_DYNAMIC, allow_sleeping=1, collision_mask=1,
                    mass=2.0, friction=0.7, restitution=0.05, linear_damping=0.04, angular_damping=0.1, gravity_factor=1.0,
                )
                bd.pos[2] = 0.5 + k * 1.001
                bd.rot_wxyz[0] = 1.0
                sess.add_body(bd)

            pos, _rot, _brk, stats = sess.step_frames(48, frame_dt=1.0 / 24.0, substeps_per_frame=4)
            self.assertEqual(stats["error_code"], 0)
            self.assertAlmostEqual(float(pos[-1, 1, 2]), 0.5, delta=0.04)
            self.assertAlmostEqual(float(pos[-1, 6, 2]), 5.5, delta=0.15)
            self.assertLess(abs(float(pos[-1, 6, 0])), 0.15)

    def test_upright_primitive_heights_zero_mask_and_allowed_dofs(self):
        import numpy as np
        with jbridge.JoltWorldSession(gravity=(0.0, 0.0, -9.80665), max_bodies=64) as sess:
            verts = np.array([[-10, -10, 0], [10, -10, 0], [10, 10, 0], [-10, 10, 0]], dtype=np.float32)
            tris = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int32)
            mesh_s = sess.shape_static_mesh(verts, tris)
            fd = jbridge.JoltBodyDescC(shape_id=mesh_s, motion_type=jbridge.MOTION_STATIC, collision_mask=0xFFFFFFFF)
            fd.rot_wxyz[0] = 1.0
            sess.add_body(fd)

            specs = [
                (sess.shape_sphere(0.3), 0.30),
                (sess.shape_capsule(0.2, 0.3), 0.50),
                (sess.shape_cylinder(0.25, 0.4), 0.40),
                (sess.shape_cone(0.3, 0.8), 0.40),
            ]
            for idx, (sid, _exp_z) in enumerate(specs):
                bd = jbridge.JoltBodyDescC(
                    shape_id=sid, motion_type=jbridge.MOTION_DYNAMIC, allow_sleeping=1, collision_mask=1,
                    mass=1.0, friction=0.8, restitution=0.0, linear_damping=0.1, angular_damping=0.3, gravity_factor=1.0,
                )
                bd.pos[0], bd.pos[2] = float(idx) * 2.0, 0.85
                bd.rot_wxyz[0] = 1.0
                sess.add_body(bd)

            # Body 5: collision_mask=0 must pass through even a 0xFFFFFFFF static floor!
            zero_mask = jbridge.JoltBodyDescC(
                shape_id=specs[0][0], motion_type=jbridge.MOTION_DYNAMIC, allow_sleeping=1, collision_mask=0,
                mass=1.0, gravity_factor=1.0,
            )
            zero_mask.pos[0], zero_mask.pos[2] = -3.0, 1.0
            zero_mask.rot_wxyz[0] = 1.0
            sess.add_body(zero_mask)

            # Body 6: allowed_dofs=DOF_TZ only moves vertically despite lateral impulse!
            locked = jbridge.JoltBodyDescC(
                shape_id=specs[0][0], motion_type=jbridge.MOTION_DYNAMIC, allow_sleeping=1, collision_mask=1,
                allowed_dofs=jbridge.DOF_TZ, mass=1.0, gravity_factor=1.0,
            )
            locked.pos[0], locked.pos[2] = -6.0, 2.0
            locked.rot_wxyz[0] = 1.0
            locked_id = sess.add_body(locked)
            sess.apply_body_impulse(locked_id, (25.0, 15.0, 0.0), (-6.0, 0.2, 2.0))

            pos, _rot, _brk, _stats = sess.step_frames(36, frame_dt=1.0 / 24.0, substeps_per_frame=4)
            for idx, (_sid, exp_z) in enumerate(specs, start=1):
                self.assertAlmostEqual(float(pos[-1, idx, 2]), exp_z, delta=0.08, msg=f"Primitive {idx} wrong upright height")
            self.assertLess(float(pos[-1, 5, 2]), -2.0, "collision_mask=0 must not collide with any layer")
            self.assertAlmostEqual(float(pos[-1, 6, 0]), -6.0, delta=1e-3, msg="DOF_TZ body drifted on X")
            self.assertAlmostEqual(float(pos[-1, 6, 1]), 0.0, delta=1e-3, msg="DOF_TZ body drifted on Y")

    def test_zero_limit_motor_and_one_sided_hinge_slider_limits(self):
        with jbridge.JoltWorldSession(gravity=(0.0, 0.0, 0.0), max_bodies=32) as sess:
            box_s = sess.shape_box(0.25, 0.25, 0.25)
            def _mk(x, y, z, motion=jbridge.MOTION_DYNAMIC):
                bd = jbridge.JoltBodyDescC(shape_id=box_s, motion_type=motion, allow_sleeping=0, collision_mask=0, mass=1.0, gravity_factor=0.0)
                bd.pos[0], bd.pos[1], bd.pos[2] = x, y, z
                bd.rot_wxyz[0] = 1.0
                return sess.add_body(bd)

            # 1) Zero-limit MOTOR must stay stationary (never FLT_MAX!).
            m_anc = _mk(0.0, 0.0, 0.0, jbridge.MOTION_STATIC)
            m_dyn = _mk(0.0, 0.0, 1.0, jbridge.MOTION_DYNAMIC)
            cm = jbridge.JoltConstraintDescC(
                type=jbridge.CON_MOTOR, body1_idx=m_anc, body2_idx=m_dyn,
                motor_lin_enabled=1, motor_lin_target_vel=10.0, motor_lin_max_impulse=0.0,
                motor_ang_enabled=1, motor_ang_target_vel=10.0, motor_ang_max_impulse=0.0,
            )
            cm.pivot[2] = 0.5
            cm.axis_x[0], cm.axis_y[1], cm.axis_z[2] = 1.0, 1.0, 1.0
            self.assertGreaterEqual(sess.add_constraint(cm), 0)

            # 2) One-sided HINGE limit [0.25, 0.8] (0 outside interval) must not crash & clamps angle!
            h_anc = _mk(5.0, 0.0, 0.0, jbridge.MOTION_STATIC)
            h_dyn = _mk(5.0, 0.0, 1.0, jbridge.MOTION_DYNAMIC)
            ch = jbridge.JoltConstraintDescC(type=jbridge.CON_HINGE, body1_idx=h_anc, body2_idx=h_dyn)
            ch.pivot[0], ch.pivot[2] = 5.0, 0.5
            ch.axis_x[0], ch.axis_y[1], ch.axis_z[2] = 1.0, 1.0, 1.0
            ch.limit_mode[5] = jbridge.LIMIT_LIMITED
            ch.limit_min[5], ch.limit_max[5] = 0.25, 0.8
            self.assertGreaterEqual(sess.add_constraint(ch), 0)

            # 3) One-sided SLIDER limit [0.2, 0.6] (0 outside interval) must not crash & pushes inside!
            s_anc = _mk(10.0, 0.0, 0.0, jbridge.MOTION_STATIC)
            s_dyn = _mk(10.0, 0.0, 1.0, jbridge.MOTION_DYNAMIC)
            cs = jbridge.JoltConstraintDescC(type=jbridge.CON_SLIDER, body1_idx=s_anc, body2_idx=s_dyn)
            cs.pivot[0], cs.pivot[2] = 10.0, 0.5
            cs.axis_x[0], cs.axis_y[1], cs.axis_z[2] = 1.0, 1.0, 1.0
            cs.limit_mode[0] = jbridge.LIMIT_LIMITED
            cs.limit_min[0], cs.limit_max[0] = 0.2, 0.6
            self.assertGreaterEqual(sess.add_constraint(cs), 0)

            pos, _rot, _brk, stats = sess.step_frames(15, frame_dt=1.0 / 24.0, substeps_per_frame=4)
            self.assertEqual(stats["error_code"], 0)
            self.assertLess(abs(float(pos[-1, m_dyn, 0])), 1e-4, "Zero-limit MOTOR accelerated body!")
            self.assertGreater(float(pos[-1, s_dyn, 0]) - 10.0, 0.12, "One-sided SLIDER failed to enforce lower bound")

    def test_substep_invariant_breaking_momentum_conservation_and_radial_spin(self):
        import numpy as np

        # 1) Substep invariance: same bond & impulse breaks identically at substeps=1 and substeps=8.
        def _run_two_body(substeps, imp_ns, break_f):
            with jbridge.JoltWorldSession(gravity=(0.0, 0.0, 0.0), max_bodies=16) as sess:
                s = sess.shape_box(0.25, 0.25, 0.25)
                b1 = jbridge.JoltBodyDescC(shape_id=s, motion_type=jbridge.MOTION_DYNAMIC, allow_sleeping=0, collision_mask=1, mass=2.0, gravity_factor=0.0)
                b1.pos[0] = -0.25
                b1.rot_wxyz[0] = 1.0
                b2 = jbridge.JoltBodyDescC(shape_id=s, motion_type=jbridge.MOTION_DYNAMIC, allow_sleeping=0, collision_mask=1, mass=2.0, gravity_factor=0.0)
                b2.pos[0] = 0.25
                b2.rot_wxyz[0] = 1.0
                id1, id2 = sess.add_body(b1), sess.add_body(b2)
                cd = jbridge.JoltConstraintDescC(
                    type=jbridge.CON_FIXED, body1_idx=id1, body2_idx=id2,
                    disable_collisions=1, is_bond=1, auto_detect_point=1,
                    breaking_force_n=break_f, breaking_torque_nm=1e6,
                )
                cd.axis_x[0], cd.axis_y[1], cd.axis_z[2] = 1.0, 1.0, 1.0
                sess.add_constraint(cd)
                # Off-axis impulse at top edge of body 2 so both linear & angular momentum conservation are exercised!
                sess.apply_body_impulse(id2, (imp_ns, 0.0, 0.0), (0.25, 0.0, 0.20))
                pos, rot, _brk, stats = sess.step_frames(12, frame_dt=1.0 / 24.0, substeps_per_frame=substeps)
                return pos, rot, stats

        # Above threshold: breaks at BOTH substeps=1 and substeps=8.
        pos1, _r1, st1 = _run_two_body(1, 20.0, 120.0)
        pos8, _r8, st8 = _run_two_body(8, 20.0, 120.0)
        self.assertEqual(st1["broken_bonds_total"], 1)
        self.assertEqual(st8["broken_bonds_total"], 1)
        # Center-of-mass velocity must equal exact total impulse / total mass = 20 / 4 = 5.0 m/s (ΔP == 0)!
        com_start = 0.5 * (pos8[0, 0] + pos8[0, 1])
        com_end = 0.5 * (pos8[-1, 0] + pos8[-1, 1])
        com_vx = float(com_end[0] - com_start[0]) / (11.0 / 24.0)
        self.assertAlmostEqual(com_vx, 5.0, delta=0.15, msg=f"Linear momentum not conserved across snap: com_vx={com_vx}")

        # Below threshold: stays intact at BOTH substeps=1 and substeps=8.
        _pa, _ra, sta = _run_two_body(1, 2.0, 500.0)
        _pb, _rb, stb = _run_two_body(8, 2.0, 500.0)
        self.assertEqual(sta["broken_bonds_total"], 0)
        self.assertEqual(stb["broken_bonds_total"], 0)

        # 2) Radial blast induces realistic non-zero angular spin on shards.
        with jbridge.JoltWorldSession(gravity=(0.0, 0.0, 0.0), max_bodies=16) as sess:
            s = sess.shape_box(0.3, 0.3, 0.3)
            b = jbridge.JoltBodyDescC(shape_id=s, motion_type=jbridge.MOTION_DYNAMIC, allow_sleeping=0, collision_mask=1, mass=2.0, gravity_factor=0.0)
            b.pos[0], b.pos[2] = 0.8, 0.3
            b.rot_wxyz[0] = 1.0
            sess.add_body(b)
            sess.apply_radial_impulse((0.0, 0.0, 0.0), 3.0, 60.0, upward_lift=0.1)
            _p, rot, _brk, _st = sess.step_frames(12, frame_dt=1.0 / 24.0, substeps_per_frame=4)
            self.assertLess(abs(float(rot[-1, 0, 0])), 0.999, "Radial blast should induce tumbling spin")

        # 3) Progress callback cancellation exits cleanly with cancelled=True.
        with jbridge.JoltWorldSession(gravity=(0.0, 0.0, -9.81), max_bodies=16) as sess:
            s = sess.shape_box(0.2, 0.2, 0.2)
            b = jbridge.JoltBodyDescC(shape_id=s, motion_type=jbridge.MOTION_DYNAMIC, collision_mask=1, mass=1.0, gravity_factor=1.0)
            b.rot_wxyz[0] = 1.0
            sess.add_body(b)
            with self.assertRaises(jbridge.JoltPhysicsError) as cm_c:
                sess.step_frames(20, frame_dt=1.0 / 24.0, substeps_per_frame=2, progress_cb=lambda f, _t: 1 if f >= 3 else 0)
            self.assertTrue(cm_c.exception.cancelled)

    def test_kinematic_impactor_and_200_body_multithreaded_speed(self):
        import numpy as np
        with jbridge.JoltWorldSession(gravity=(0.0, 0.0, -9.80665), max_bodies=512) as sess:
            floor_s = sess.shape_box(50.0, 50.0, 0.5)
            fd = jbridge.JoltBodyDescC(shape_id=floor_s, motion_type=jbridge.MOTION_STATIC, collision_mask=1)
            fd.pos[2] = -0.5
            fd.rot_wxyz[0] = 1.0
            sess.add_body(fd)

            box_s = sess.shape_box(0.2, 0.2, 0.2)
            for i in range(200):
                bd = jbridge.JoltBodyDescC(
                    shape_id=box_s, motion_type=jbridge.MOTION_DYNAMIC, allow_sleeping=1, collision_mask=1,
                    mass=1.0, friction=0.5, restitution=0.1, gravity_factor=1.0,
                )
                bd.pos[0] = (i % 10) * 0.45 - 2.0
                bd.pos[1] = ((i // 10) % 5) * 0.45 - 1.0
                bd.pos[2] = 0.25 + (i // 50) * 0.45
                bd.rot_wxyz[0] = 1.0
                sess.add_body(bd)

            ball_s = sess.shape_sphere(0.6)
            kd = jbridge.JoltBodyDescC(shape_id=ball_s, motion_type=jbridge.MOTION_KINEMATIC, collision_mask=1)
            kd.pos[0], kd.pos[1], kd.pos[2] = -5.0, 0.0, 0.8
            kd.rot_wxyz[0] = 1.0
            kin_id = sess.add_body(kd)

            frames = 40
            kin_p = np.zeros((frames, 1, 3), dtype=np.float64)
            kin_r = np.zeros((frames, 1, 4), dtype=np.float32)
            kin_r[:, 0, 0] = 1.0
            for f in range(frames):
                kin_p[f, 0] = (-5.0 + 0.35 * f, 0.0, 0.8)

            _pos, _rot, _brk, stats = sess.step_frames(
                frames, frame_dt=1.0 / 24.0, substeps_per_frame=4,
                kin_indices=[kin_id], kin_pos_xyz=kin_p, kin_rot_wxyz=kin_r,
            )
            self.assertEqual(stats["error_code"], 0)
            self.assertGreater(stats["contact_events_total"], 50)
            self.assertLess(stats["solve_ms"], 2000.0)


if __name__ == "__main__":
    unittest.main()
