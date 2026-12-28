# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.0.0 Procedural Crowd Studio (no Blender runtime required)."""

import suite_isolation  # noqa: F401

import math
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts" / "addons_core"))

from angelo_agent import action_catalog, action_v400_registry, feature_guide, system_readiness  # noqa: E402
from angelo_agent import agent_catalog_ux, agent_discovery_guides  # noqa: E402
from angelo_agent import pro_scene_card, v27_physics_card, v400_crowd_gn_policy  # noqa: E402
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.studios.crowd_studio import actors, formations, host, look, navsim, spec  # noqa: E402
from angelo_agent.studios.roads_facades import solver as roads_solver  # noqa: E402

SCENE = "scn:" + "3" * 32 + ":0"


class CrowdStudioSpecAndSchemaTests(unittest.TestCase):
    def test_spec_is_pure_stdlib_and_stated_preserves_omitted_fields(self):
        op_upd = {"kind": "crowd_studio_ops", "target": SCENE, "parameters": {"operation": "UPDATE_CROWD", "crowd": "C1", "teams": 3}}
        canon = validate_operation(op_upd)
        # Omitted fields must NOT be injected with defaults (would clobber crowd state!)
        self.assertEqual(set(canon["parameters"].keys()), {"operation", "crowd", "teams"})

    def test_spec_rules_validate_bounds_and_requirements(self):
        with self.assertRaises(Exception):
            validate_operation({"kind": "crowd_studio_ops", "target": SCENE, "parameters": {
                "operation": "CREATE_CROWD", "formation": "RVO2_SIM", "count": 2500,
            }})
        with self.assertRaises(Exception):
            validate_operation({"kind": "crowd_studio_ops", "target": SCENE, "parameters": {
                "operation": "CREATE_CROWD", "frame_start": 50, "frame_end": 10,
            }})
        with self.assertRaises(Exception):
            validate_operation({"kind": "crowd_studio_ops", "target": SCENE, "parameters": {
                "operation": "OVERRIDE_INSTANCE", "crowd": "C1",
            }})
        with self.assertRaises(Exception):
            validate_operation({"kind": "crowd_studio_ops", "target": SCENE, "parameters": {
                "operation": "EXPORT_CROWD", "crowd": "C1",
            }})
        with self.assertRaises(Exception):
            validate_operation({"kind": "crowd_studio_ops", "target": SCENE, "parameters": {
                "operation": "CREATE_CROWD", "lod_near": 50.0, "lod_far": 20.0,
            }})

    def test_clearable_empty_string_accepted_for_source_refs(self):
        canon = validate_operation({"kind": "crowd_studio_ops", "target": SCENE, "parameters": {
            "operation": "UPDATE_CROWD", "crowd": "C1", "focus": "", "actors": "",
        }})
        self.assertEqual(canon["parameters"]["focus"], "")
        self.assertEqual(canon["parameters"]["actors"], "")


class CrowdStudioActorsAndIKTests(unittest.TestCase):
    def test_builtin_variants_and_three_lod_tiers_monotonically_decrease(self):
        for vi in range(len(actors.BUILTIN_VARIANTS)):
            l0 = actors.generate_builtin_actor_poses(vi, "WALK", lod=0)
            l1 = actors.generate_builtin_actor_poses(vi, "WALK", lod=1)
            l2 = actors.generate_builtin_actor_poses(vi, "WALK", lod=2)
            self.assertEqual(l0["poses"].shape[0], spec.CLIP_POSE_COUNTS["WALK"])
            self.assertGreater(l0["poses"].shape[1], l1["poses"].shape[1])
            self.assertGreater(l1["poses"].shape[1], l2["poses"].shape[1])
            self.assertGreater(l0["stride_m"], 1.0)
            self.assertTrue(np.all(np.isfinite(l0["poses"])))
            # Soles grounded at >= 0
            self.assertGreaterEqual(float(l0["poses"][:, :, 2].min()), -1e-4)

    def test_stance_foot_slide_under_one_centimeter_all_variants(self):
        for vi in range(len(actors.BUILTIN_VARIANTS)):
            for clip in ("WALK", "RUN"):
                slide = actors.measure_stance_foot_slide(vi, clip)
                self.assertLess(slide, 0.01, f"Variant {vi} {clip} stance foot slide {slide:.4f} m >= 0.01 m")

    def test_all_five_clips_have_distinct_motion(self):
        for clip in spec.CLIPS:
            baked = actors.generate_builtin_actor_poses(0, clip, lod=0)
            span = float(np.linalg.norm(baked["poses"] - baked["poses"][0:1], axis=2).max())
            self.assertGreater(span, 0.005, f"Clip {clip} had near-zero motion")


class CrowdStudioLookAndHashTests(unittest.TestCase):
    def test_hash_is_count_invariant_and_deterministic(self):
        ids_small = np.array([formations.make_agent_id("AUDIENCE", 0, c) for c in range(10)], dtype=np.uint64)
        ids_large = np.array([formations.make_agent_id("AUDIENCE", 0, c) for c in range(25)], dtype=np.uint64)
        s1, t1, b1, tm1 = look.resolve_agent_colors(ids_small, seed=99, palette="STADIUM_TEAMS", teams=3)
        s2, t2, b2, tm2 = look.resolve_agent_colors(ids_large, seed=99, palette="STADIUM_TEAMS", teams=3)
        np.testing.assert_allclose(s1, s2[:10], atol=1e-6)
        np.testing.assert_allclose(t1, t2[:10], atol=1e-6)
        np.testing.assert_allclose(b1, b2[:10], atol=1e-6)
        np.testing.assert_array_equal(tm1, tm2[:10])
        self.assertGreater(int((tm2 > 0).sum()), 0)

    def test_overrides_and_dormant_tracking(self):
        bank_meta = {
            "actor_count": 6,
            "clips": ["IDLE", "CHEER"],
            "entries": [
                {"actor_idx": a, "clip": c, "bank_offset": a * 2 + ci, "poses": 24, "stride_m": 0.0, "rate_hz": 0.5}
                for a in range(6) for ci, c in enumerate(("IDLE", "CHEER"))
            ],
        }
        ids = np.array([101, 102, 103], dtype=np.int32)
        ovs = {
            "102": {"actor_index": 5, "scale": 1.4, "rotation_deg": [0, 0, 90], "hidden": True, "top_color": [0.9, 0.1, 0.2, 1.0]},
            "999": {"scale": 1.2},  # dormant
        }
        res = host.build_agent_attributes(ids, bank_meta, {"seed": 7, "clip": "IDLE", "accent_clip": "CHEER"}, overrides=ovs)
        self.assertEqual(res["active_overrides"], 1)
        self.assertEqual(res["dormant_overrides"], 1)
        self.assertEqual(int(res["actor_idx"][1]), 5)
        self.assertAlmostEqual(float(res["scale"][1]), 1.4, places=5)
        self.assertTrue(bool(res["hidden"][1]))
        self.assertAlmostEqual(float(res["rot"][1, 2]), math.radians(90.0), places=5)
        np.testing.assert_allclose(res["top"][1, :3], [0.9, 0.1, 0.2], atol=1e-5)


class CrowdStudioFormationsAndSidewalkTests(unittest.TestCase):
    def test_all_static_and_curve_formations(self):
        for fm in ("AUDIENCE", "CIRCLE", "FOLLOW_CURVE", "MARCH", "STADIUM", "SURFACE", "GROUPS"):
            p = dict(spec.CREATE_DEFAULTS, formation=fm, rows=4, columns=5, count=24)
            out = formations.solve_formation_layout(p)
            self.assertGreater(len(out["ids"]), 0, f"{fm} produced 0 agents")
            self.assertEqual(len(out["ids"]), len(set(int(x) for x in out["ids"])), f"{fm} duplicate agent IDs")

    def test_surface_dart_throwing_is_fixed_order_append_only(self):
        v0 = np.array([[-10.0, -10.0, 0.0], [-10.0, -10.0, 0.0]], dtype=np.float32)
        v1 = np.array([[10.0, -10.0, 0.0], [10.0, 10.0, 0.0]], dtype=np.float32)
        v2 = np.array([[10.0, 10.0, 0.0], [-10.0, 10.0, 0.0]], dtype=np.float32)
        w = np.array([200.0, 200.0], dtype=np.float64)
        a = formations.solve_formation_layout(dict(spec.CREATE_DEFAULTS, formation="SURFACE", count=15), surface_tris=(v0, v1, v2, w))
        b = formations.solve_formation_layout(dict(spec.CREATE_DEFAULTS, formation="SURFACE", count=30), surface_tris=(v0, v1, v2, w))
        np.testing.assert_array_equal(a["ids"], b["ids"][:15])
        np.testing.assert_allclose(a["positions"], b["positions"][:15], atol=1e-6)

    def test_sidewalk_extraction_from_roads_facades_solver(self):
        nodes = [
            {"id": "n0", "position": [-20, 0, 0]}, {"id": "n1", "position": [0, 0, 0]},
            {"id": "n2", "position": [20, 0, 0]}, {"id": "n3", "position": [0, 20, 0]},
        ]
        edges = [
            {"id": "e0", "start": "n0", "end": "n1", "width_m": 7.0, "sidewalk_width_m": 2.0, "curb_height_m": 0.15},
            {"id": "e1", "start": "n1", "end": "n2", "width_m": 7.0, "sidewalk_width_m": 0.9, "curb_height_m": 0.15},
            {"id": "e2", "start": "n1", "end": "n3", "width_m": 7.0, "sidewalk_width_m": 0.0, "curb_height_m": 0.15},
        ]
        solved = roads_solver.solve_road_network(nodes, edges)
        lanes, warns = formations.extract_sidewalk_lanes_from_road(solved, agent_radius=0.35)
        # e0 (2.0m >= 1.4m) -> 2 dual-lane cyclic loops; e1 (0.9m < 1.4m) -> 2 single non-cyclic lanes; e2 (0m) -> skipped!
        self.assertEqual(len(lanes), 4)
        self.assertEqual(sum(1 for ln in lanes if ln["cyclic"]), 2)
        self.assertGreaterEqual(len(warns), 2)

    def test_numpy_separation_and_heading_unwrap(self):
        pts = np.array([[0.0, 0.0], [0.05, 0.0], [0.0, 0.05], [0.05, 0.05]], dtype=np.float32)
        sep = navsim._numpy_grid_separation(pts, radius=0.35, passes=6)
        min_d = navsim._compute_min_separation(sep, radius=0.35)
        self.assertGreaterEqual(min_d, 0.68)

        # Heading rotating smoothly across +/-pi must unwrap without 2*pi jump
        ang = np.linspace(math.pi - 0.3, math.pi + 0.3, 12)
        vel = np.stack((-np.sin(ang), np.cos(ang)), axis=-1)[:, None, :].astype(np.float32)
        unw = navsim.smooth_and_unwrap_headings(vel, np.array([ang[0]], dtype=np.float32), window=3)
        self.assertLess(float(np.abs(np.diff(unw[:, 0])).max()), 0.5)


class CrowdStudioGNPolicyAndDiscoveryTests(unittest.TestCase):
    def _mk_node(self, bl_idname, src_sock_name=None, sock_key="Object"):
        if src_sock_name is not None:
            gi = SimpleNamespace(bl_idname="NodeGroupInput")
            fs = SimpleNamespace(name=src_sock_name, identifier=src_sock_name)
            lk = SimpleNamespace(from_node=gi, from_socket=fs, is_valid=True, is_muted=False)
            ins = [SimpleNamespace(name=sock_key, identifier=sock_key, enabled=True, links=[lk])]
        else:
            ins = [SimpleNamespace(name=sock_key, identifier=sock_key, enabled=True, links=[])]
        return SimpleNamespace(bl_idname=bl_idname, node_tree=None, inputs=ins)

    def test_gn_policy_allows_pinned_inputs_and_denies_realize_and_excess_obj_info(self):
        manifest = {"source": "crowd_studio"}
        ok_nodes = [
            self._mk_node("GeometryNodeObjectInfo", "Cull Camera"),
            self._mk_node("GeometryNodeObjectInfo", "Cull Camera"),
            self._mk_node("GeometryNodeObjectInfo", "Cull Camera"),
            self._mk_node("GeometryNodeObjectInfo", "Trajectory"),
            self._mk_node("GeometryNodeObjectInfo", "Path"),
            self._mk_node("GeometryNodeObjectInfo", "Focus"),
            self._mk_node("GeometryNodeCollectionInfo", "Actor Bank", sock_key="Collection"),
        ]
        iop = SimpleNamespace(bl_idname="GeometryNodeInstanceOnPoints", node_tree=None, inputs=[])
        out_lk = SimpleNamespace(from_node=iop, from_socket=SimpleNamespace(name="Instances"), is_valid=True, is_muted=False)
        out_node = SimpleNamespace(
            bl_idname="NodeGroupOutput",
            node_tree=None,
            inputs=[SimpleNamespace(name="Geometry", identifier="Geometry", enabled=True, links=[out_lk])],
        )
        ok_nodes_full = ok_nodes + [iop, out_node]
        ok, det = v400_crowd_gn_policy.verify_crowd_tree_policy(SimpleNamespace(nodes=ok_nodes_full, links=[]), manifest)
        self.assertTrue(ok, det)

        # Realize Instances MUST be denied
        bad_realize = ok_nodes_full + [SimpleNamespace(bl_idname="GeometryNodeRealizeInstances", node_tree=None, inputs=[])]
        ok2, det2 = v400_crowd_gn_policy.verify_crowd_tree_policy(SimpleNamespace(nodes=bad_realize, links=[]), manifest)
        self.assertFalse(ok2)
        self.assertIn("RealizeInstances", det2)

        # P1-7: Strict allowlist MUST deny mesh generators like MeshGrid even if node_generic allows them
        bad_grid = ok_nodes_full + [SimpleNamespace(bl_idname="GeometryNodeMeshGrid", node_tree=None, inputs=[])]
        ok_g, det_g = v400_crowd_gn_policy.verify_crowd_tree_policy(SimpleNamespace(nodes=bad_grid, links=[]), manifest)
        self.assertFalse(ok_g)
        self.assertIn("GeometryNodeMeshGrid", det_g)

        # Unpinned ObjectInfo MUST be denied
        bad_obj = [self._mk_node("GeometryNodeObjectInfo", None), iop, out_node]
        ok3, _ = v400_crowd_gn_policy.verify_crowd_tree_policy(SimpleNamespace(nodes=bad_obj, links=[]), manifest)
        self.assertFalse(ok3)

        # Downstream modifier conservative vertex bound (including fail-closed when modifier missing!)
        mod_c = SimpleNamespace(name="ANGELO_CROWD_SYSTEM", show_viewport=True, show_render=True)
        mod_after = SimpleNamespace(name="Subsurf", show_viewport=True, show_render=True)
        obj_last = {"angelo_crowd_max_pose_verts": 800}
        obj_wrap = SimpleNamespace(modifiers=[mod_c], get=obj_last.get)
        self.assertEqual(v400_crowd_gn_policy.bound_crowd_live_gn(obj_wrap, mod_c, 1000), 1000)
        obj_wrap2 = SimpleNamespace(modifiers=[mod_c, mod_after], get=obj_last.get)
        self.assertEqual(v400_crowd_gn_policy.bound_crowd_live_gn(obj_wrap2, mod_c, 1000), 800000)
        obj_missing = SimpleNamespace(modifiers=[], get=obj_last.get)
        self.assertEqual(v400_crowd_gn_policy.bound_crowd_live_gn(obj_missing, mod_c, 1000), 800000)

    def test_opus_audit_regressions_host_level(self):
        # P1-18: 10,000 agent IDs must be strictly unique on single-surface formations
        ids_10k = [formations.make_agent_id("SURFACE", 0, i) for i in range(10000)]
        self.assertEqual(len(ids_10k), len(set(ids_10k)))

        # P0-5, P1-4, P1-5, P1-19: moving formation never assigns zero-stride accent; rest_rate, thin, team recolor
        bmeta = {
            "actor_count": 2,
            "clips": ["WALK", "IDLE"],
            "entries": [
                {"actor_idx": 0, "clip": "WALK", "bank_offset": 0, "poses": 24, "stride_m": 1.4, "rate_hz": 1.0},
                {"actor_idx": 0, "clip": "IDLE", "bank_offset": 24, "poses": 36, "stride_m": 0.0, "rate_hz": 0.45},
                {"actor_idx": 1, "clip": "WALK", "bank_offset": 60, "poses": 24, "stride_m": 1.4, "rate_hz": 1.0},
                {"actor_idx": 1, "clip": "IDLE", "bank_offset": 84, "poses": 36, "stride_m": 0.0, "rate_hz": 0.45},
            ],
        }
        ids = np.array([101, 102, 103, 104], dtype=np.int32)
        attrs = host.build_agent_attributes(
            ids, bmeta,
            {"formation": "FOLLOW_CURVE", "seed": 7, "clip": "WALK", "accent_clip": "IDLE", "accent_ratio": 1.0},
            overrides={"102": {"team": 3}},
        )
        # Moving formation must keep WALK (clip_idx=0), never glide in IDLE!
        self.assertTrue(np.all(attrs["clip_idx"] == 0))
        self.assertLess(float(attrs["rest_rate"].mean()), float(attrs["rate"].mean()))
        self.assertTrue(np.all((attrs["thin"] >= 0.0) & (attrs["thin"] <= 1.0)))
        np.testing.assert_allclose(attrs["top"][1], look.TEAM_COLORS[2], atol=1e-5)

        # P1-39 & P1-40: ProSceneCard loads crowd params, syncs formation clip, tracks dirty fields
        snap_sw = pro_scene_card.Snapshot(
            "SWCrowd", "MESH", 1, (), False, False, "SWCrowd", 500, True,
            crowd_params=(("formation", "SIDEWALK"), ("count", 500), ("clip", "WALK"), ("teams", 4)),
        )
        card = pro_scene_card.ProSceneCard(SimpleNamespace(snapshot=lambda: snap_sw))
        card.version()
        self.assertEqual(card.crowd_formation, "SIDEWALK")
        self.assertEqual(card.crowd_count, 500)
        self.assertEqual(card.crowd_clip, "WALK")
        self.assertEqual(card.crowd_teams, 4)
        card.act("crowd_formation", "STADIUM", SimpleNamespace(redraw=lambda: None, close=lambda _r: None))
        self.assertEqual(card.crowd_clip, "CHEER")
        self.assertIn("formation", card._crowd_dirty)

        # P1-41: work counts include grid rows*cols and trajectory samples
        vc, _, _ = action_v400_registry.v400_work_counts(
            "crowd_studio_ops", {"operation": "CREATE_CROWD", "formation": "AUDIENCE", "rows": 50, "columns": 50}, (0, 0, 0)
        )
        self.assertGreaterEqual(vc, 2500)

        # P2: trim_ribbon_outside_hubs(..., fallback_original=False) returns [] when fully inside hub
        rib = {"points": [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0)], "frames": [((1, 0, 0), (0, 0, 1), (0, 1, 0))] * 2}
        hubs = [{"center": (0.5, 0.0, 0.0), "radius_m": 5.0}]
        self.assertEqual(roads_solver.trim_ribbon_outside_hubs(rib, hubs, fallback_original=False), [])

    def test_discovery_catalog_feature_guide_and_card_state(self):
        self.assertIn("crowd_studio_ops", action_v400_registry.V400_SCHEMAS)
        self.assertIn("crowd_studio", {g.id for g in feature_guide.GUIDES})
        self.assertIn("crowd_studio_ops", agent_discovery_guides.BUILTIN_STUDIO_SUMMARY)
        hits = agent_catalog_ux.search_action_catalog("procedural crowds", scope="ACTION", limit=5)
        self.assertIn("crowd_studio_ops", [r["kind"] for r in hits.get("matches", [])])
        fhits = agent_catalog_ux.search_action_catalog("stadium crowd", scope="FEATURE", limit=5)
        self.assertIn("crowd_studio", [r["id"] for r in fhits.get("matches", [])])

        # ProSceneCard & V27PhysicsCard state tests (no bpy)
        src = SimpleNamespace(snapshot=lambda: pro_scene_card.Snapshot("Grid", "MESH", 1, (), False, False, "C1", 20, True))
        card = pro_scene_card.ProSceneCard(src)
        card.select_target_tab("crowd_rvo")
        self.assertTrue(card.crowd_open)
        self.assertEqual(card.crowd_formation, "RVO2_SIM")
        self.assertIn("open_crowd_rvo", v27_physics_card.V27PhysicsCard.scene_actions)

        # System readiness exposes cross-platform RVO2 backend availability
        comp = system_readiness.components_readiness()
        self.assertIn("crowd_rvo_native", comp["optional_backends"])
        self.assertIsInstance(comp["optional_backends"]["crowd_rvo_native"]["available"], bool)
        self.assertIn(
            comp["optional_backends"]["crowd_rvo_native"]["backend"],
            {"METAL", "CUDA", "HIP", "ONEAPI", "CPU", "NUMPY"},
        )


if __name__ == "__main__":
    unittest.main()
