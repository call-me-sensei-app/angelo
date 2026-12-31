# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host-side regression tests for Track 3 (L1 Stylized Hair audit fixes + AnimeCard/Ops P0s)."""

import suite_isolation  # noqa: F401  First: never see a real provider login.

import ast
import json
import math
from pathlib import Path
import sys
from types import MappingProxyType, SimpleNamespace
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(HERE))

from angelo_agent import (  # noqa: E402
    anime_card,
    card_kit,
    hair_card,
    hair_pose_lock_validate as pl_val,
    hair_sculpt_braid_math as braid_math,
    hair_sculpt_math as hmath,
    hair_sculpt_spec as hspec,
    program_collection_guard,
    program_names,
    ui_text,
)
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from test_native_scatter_card import VIEW  # noqa: E402


class _FakeVec3:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = float(x), float(y), float(z)

    def __len__(self):
        return 3

    def __getitem__(self, idx):
        return (self.x, self.y, self.z)[idx]

    def __iter__(self):
        return iter((self.x, self.y, self.z))


class _FakeHairSource:
    def __init__(self, snap, reply=(True, "ok")):
        self._snap = snap
        self.reply = reply
        self.calls = []

    def snapshot(self):
        return self._snap

    def apply(self, action, options, host):
        self.calls.append((action, dict(options)))
        return self.reply


class _FakeHost:
    def __init__(self):
        self.redraws = 0
        self.closed = None

    def redraw(self):
        self.redraws += 1

    def close(self, reason):
        self.closed = reason


class HairMathAndSpecAuditRegressionTests(unittest.TestCase):
    def test_l1_01_lbs_invert_matrix_enforces_det_eps(self):
        # Matrix with |det| = 1e-9 (< 1e-6 det_eps, > 1e-12 mat4_inv eps) MUST refuse!
        near_singular = (
            (1e-9, 0.0, 0.0, 0.0),
            (0.0, 1.0, 0.0, 0.0),
            (0.0, 0.0, 1.0, 0.0),
            (0.0, 0.0, 0.0, 1.0),
        )
        # mat4_inv alone succeeds at 1e-12, proving lbs_invert_matrix closes the det_eps bypass.
        self.assertIsNotNone(braid_math.mat4_inv(near_singular))
        with self.assertRaises(ValueError):
            braid_math.lbs_invert_matrix([(1.0, near_singular)])

    def test_l1_08_highlight_mutations_include_modifiers_and_tables_are_frozen(self):
        self.assertIn("modifiers", hspec.HAIR_MUTATIONS["stylized_hair_highlight"])
        self.assertIsInstance(hspec.HIGHLIGHT_PRESETS, MappingProxyType)
        self.assertIsInstance(hspec.HAIR_COLOR_PALETTE, MappingProxyType)
        for preset_map in hspec.HIGHLIGHT_PRESETS.values():
            self.assertIsInstance(preset_map, MappingProxyType)
        with self.assertRaises(TypeError):
            hspec.HIGHLIGHT_PRESETS["NEW"] = {}
        with self.assertRaises(TypeError):
            hspec.HAIR_COLOR_PALETTE["NEW"] = (0, 0, 0, 1)
        # highlight_preset_params still returns a fresh mutable dict copy.
        vals = hspec.highlight_preset_params("CRISP_COMB")
        self.assertIsInstance(vals, dict)
        vals["band_height"] = 0.99
        self.assertAlmostEqual(hspec.HIGHLIGHT_PRESETS["CRISP_COMB"]["band_height"], 0.28)

    def test_l1_14_next_bridge_selection_bridges_up_to_16_and_refuses_overflow(self):
        twelve = [f"G{i}" for i in range(12)]
        batch, rem = hmath.next_bridge_selection(twelve, [], keep_last=False)
        self.assertEqual(batch, twelve)
        self.assertEqual(rem, [])

        sixteen = [f"G{i}" for i in range(16)]
        batch16, rem16 = hmath.next_bridge_selection(sixteen, [], keep_last=True)
        self.assertEqual(batch16, sixteen)
        self.assertEqual(rem16, ["G15"])

        seventeen = [f"G{i}" for i in range(17)]
        with self.assertRaises(ValueError):
            hmath.next_bridge_selection(seventeen, [], keep_last=False)

    def test_l1_21_coincident_guide_curves_are_refused(self):
        c = [(0.0, -0.1, 0.2), (0.0, -0.1, 0.0), (0.0, -0.1, -0.2)]
        with self.assertRaises(ValueError):
            hmath.build_quad_wall_data([c, list(c)], samples_v=8)

    def test_l1_22_evaluate_nurbs_spline_honors_rational_weights_and_cyclic(self):
        # Rational quadratic Bezier with P0=(0,0,0), P1=(0.1,0.2,0), P2=(0.2,0,0), w=(1,5,1):
        # Exact peak at t=0.5 is y = (0.5*5*0.2)/(0.25 + 2.5 + 0.25) = 0.5 / 3.0 = 0.166667.
        pts = [(0.0, 0.0, 0.0), (0.1, 0.2, 0.0), (0.2, 0.0, 0.0)]
        out = hmath.evaluate_nurbs_spline(pts, [1.0, 5.0, 1.0], order_u=3, cyclic=False, endpoint=True, resolution_u=16)
        self.assertAlmostEqual(out[0][0], 0.0, places=5)
        self.assertAlmostEqual(out[-1][0], 0.2, places=5)
        peak_y = max(p[1] for p in out)
        self.assertAlmostEqual(peak_y, 1.0 / 6.0, places=3)

        # Cyclic NURBS square produces smooth closed loop inside control square.
        sq = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0)]
        cyc = hmath.evaluate_nurbs_spline(sq, [1.0] * 4, order_u=3, cyclic=True, resolution_u=8)
        self.assertGreaterEqual(len(cyc), 16)
        with self.assertRaises(ValueError):
            hmath.evaluate_nurbs_spline(pts, [1.0, 0.0, 1.0], order_u=3)


class PoseLockValidationAndIdentityRegressionTests(unittest.TestCase):
    def _fake_rig(self, *, bbone_segments=1, arm_uid=101, arm_data_uid=201, mesh_uid=301, bones=("Neck", "Head")):
        bone_objs = [SimpleNamespace(name=b, use_deform=True, bbone_segments=bbone_segments) for b in bones]
        arm_data = SimpleNamespace(bones=bone_objs, session_uid=arm_data_uid, library=None, override_library=None)
        arm = SimpleNamespace(
            name="HeroRig", type="ARMATURE", data=arm_data, session_uid=arm_uid,
            library=None, override_library=None,
        )
        arm_mod = SimpleNamespace(
            name="Armature", type="ARMATURE", show_viewport=True, object=arm,
            use_deform_preserve_volume=False, use_vertex_groups=True, use_bone_envelopes=False,
        )
        mesh_data = SimpleNamespace(
            vertices=[SimpleNamespace(co=_FakeVec3(0, 0, 1), groups=[])],
            shape_keys=None, library=None, override_library=None,
        )
        target = SimpleNamespace(
            name="HeroHead", type="MESH", data=mesh_data, session_uid=mesh_uid,
            parent_type="OBJECT", modifiers=[arm_mod], library=None, override_library=None,
        )
        return arm, target

    def test_l1_05_refuses_bbone_segmented_deform_bones(self):
        arm, target = self._fake_rig(bbone_segments=4)
        with self.assertRaises(RefusalError) as ctx:
            pl_val.validate_pose_lock_rig(target, arm)
        self.assertEqual(ctx.exception.code, "UNSUPPORTED")

    def test_l1_20_read_pose_lock_validates_target_mesh_and_uid_identity(self):
        # Missing target_mesh must return None (never KeyError downstream).
        bad_scene = {hspec.POSE_LOCK_PROP: json.dumps({"armature": "HeroRig", "bone_matrices": {"Head": []}})}
        self.assertIsNone(pl_val.read_pose_lock(bad_scene))

        # Valid lock payload resolves by session_uid even after rename, and rejects replacement rig with same name!
        arm, target = self._fake_rig(arm_uid=501, arm_data_uid=601, mesh_uid=701)
        lock_data = {
            "lock_id": "abc",
            "armature": "HeroRig", "armature_uid": 501, "armature_data_uid": 601,
            "target_mesh": "HeroHead", "target_mesh_uid": 701,
            "bone_names": ["Neck", "Head"],
            "bone_matrices": {"Neck": [], "Head": []},
        }

        class _ObjSeq(list):
            def get(self, name, default=None):
                return next((o for o in self if o.name == name), default)

        arm.name = "HeroRig_Renamed"
        scene_renamed = SimpleNamespace(objects=_ObjSeq([arm, target]))
        r_arm, r_target = pl_val.resolve_pose_lock_objects(scene_renamed, lock_data)
        self.assertIs(r_arm, arm)
        self.assertIs(r_target, target)

        # Replacement rig with the exact same name "HeroRig" & same bones, but new session_uid -> rejected!
        arm_fake, _ = self._fake_rig(arm_uid=999, arm_data_uid=998, mesh_uid=701)
        scene_replaced = SimpleNamespace(objects=_ObjSeq([arm_fake, target]))
        self.assertEqual(pl_val.resolve_pose_lock_objects(scene_replaced, lock_data), (None, None))

    def test_l1_02_is_already_bound_detects_armature_weights_and_lock_id(self):
        arm, _ = self._fake_rig()
        active_mod = SimpleNamespace(type="ARMATURE", show_viewport=True, object=arm)
        m_bound = SimpleNamespace(
            type="MESH", modifiers=[active_mod], vertex_groups=[],
            data=SimpleNamespace(vertices=[]), get=lambda k, d=None: None,
        )
        self.assertTrue(pl_val.is_already_bound(m_bound, arm, lock_id="L1"))

        # Unbound curve already baked to lock_id="L1" is detected as already bound.
        c_baked = SimpleNamespace(
            type="CURVE", modifiers=[], vertex_groups=[], data=None,
            get=lambda k, d=None: "L1" if k == hspec.POSE_BAKED_PROP else d,
        )
        self.assertTrue(pl_val.is_already_bound(c_baked, arm, lock_id="L1"))
        self.assertFalse(pl_val.is_already_bound(c_baked, arm, lock_id="L2"))

        # Mesh with pre-existing deform-bone vertex weights (even without Armature mod) is detected.
        vg_head = SimpleNamespace(name="Head", index=0)
        v0 = SimpleNamespace(groups=[SimpleNamespace(group=0, weight=0.8)])
        m_weighted = SimpleNamespace(
            type="MESH", modifiers=[], vertex_groups=[vg_head],
            data=SimpleNamespace(vertices=[v0]), get=lambda k, d=None: None,
        )
        self.assertTrue(pl_val.is_already_bound(m_weighted, arm, lock_id="L1"))


class CardAndIntegrationRegressionTests(unittest.TestCase):
    def setUp(self):
        anime_card.SESSION["anchor"] = None
        hair_card.SESSION["anchor"] = None
        hair_card.SESSION["collapsed"] = None

    def tearDown(self):
        anime_card.SESSION["anchor"] = None
        hair_card.SESSION["anchor"] = None
        hair_card.SESSION["collapsed"] = None

    def test_uiux_p0_anime_card_open_and_folded_drag_and_undrag(self):
        ui = card_kit.UiState()
        src = _FakeHairSource(anime_card.Snapshot(names=("HairWall",), engine="BLENDER_EEVEE"))
        card = anime_card.AnimeCard(src)

        plan_open = card.layout(VIEW, 1280, 900, 1.0, ui)
        self.assertIn("move", plan_open.hit_actions())
        self.assertIsNone(anime_card.SESSION["anchor"])

        # Drag open card -> moves without AttributeError and clamps cleanly.
        card.drag(140.0, 740.0)
        self.assertEqual(anime_card.SESSION["anchor"], (140.0, 160.0))
        plan_moved = card.layout(VIEW, 1280, 900, 1.0, ui)
        self.assertAlmostEqual(plan_moved.card[0], 140.0, delta=1.0)

        # Drag folded card -> also works cleanly without AttributeError and keeps move hit!
        card.fold.folded = True
        plan_folded = card.layout(VIEW, 1280, 900, 1.0, ui)
        self.assertIn("move", plan_folded.hit_actions())
        card.drag(5000.0, -400.0)
        plan_clamped = card.layout(VIEW, 1280, 900, 1.0, ui)
        self.assertLessEqual(plan_clamped.card[0] + plan_clamped.card[2], 1280.0)
        self.assertGreaterEqual(plan_clamped.card[1], 0.0)

        # undrag() returns card to automatic corner placement.
        card.undrag()
        self.assertIsNone(anime_card.SESSION["anchor"])
        card.fold.folded = False
        plan_reset = card.layout(VIEW, 1280, 900, 1.0, ui)
        self.assertAlmostEqual(plan_reset.card[0], plan_open.card[0], delta=1.0)

    def test_l1_02_l1_03_card_buttons_disabled_for_character_only_and_already_baked(self):
        ui = card_kit.UiState()
        # HairCard: character_only disables BOTH thicken_wall and apply_highlight; bakeable_count=0 disables pose_bake_rest!
        src_char = _FakeHairSource(hair_card.Snapshot(
            names=("HeroBody",), mesh_count=1, wall_count=0, character_only=True,
            pose_locked=True, pose_armature="HeroRig", bakeable_count=0,
        ))
        hcard = hair_card.HairCard(src_char)
        plan = hcard.layout(VIEW, 1280, 900, 1.0, ui)
        hits = plan.hit_actions()
        self.assertNotIn("thicken_wall", hits)
        self.assertNotIn("apply_highlight", hits)
        self.assertNotIn("pose_bake_rest", hits)

        # AnimeCard: character_only disables apply_hair_highlight!
        src_anime_char = _FakeHairSource(anime_card.Snapshot(names=("HeroBody",), character_only=True))
        acard = anime_card.AnimeCard(src_anime_char)
        aplan = acard.layout(VIEW, 1280, 900, 1.0, ui)
        self.assertNotIn("apply_hair_highlight", aplan.hit_actions())

    def test_l1_09_anime_card_stays_open_when_open_hair_toolkit_fails(self):
        src = _FakeHairSource(
            anime_card.Snapshot(names=("HeroBody",)),
            reply=(False, "Switch to Object or Pose Mode to open the Stylized Hair Toolkit"),
        )
        card = anime_card.AnimeCard(src)
        host = _FakeHost()
        card.act("open_hair_toolkit", None, host)
        self.assertIsNone(host.closed)
        self.assertIn("Object or Pose Mode", card.error)

    def test_int_01_program_names_and_collection_guard_wire_hair_creations(self):
        hair_creations = {"stylized_hair_panel", "stylized_hair_wall", "stylized_hair_braid", "stylized_hair_spec"}
        self.assertTrue(hair_creations <= program_names._NAMED_CREATIONS)
        self.assertTrue(hair_creations <= program_collection_guard._CREATED_OBJECT_KINDS)
        ops = [
            {"kind": "stylized_hair_panel", "target": None, "parameters": {"name": "P1", "alias": "p1"}},
            {"kind": "stylized_hair_wall", "target": None, "parameters": {"name": "W1", "alias": "w1"}},
            {"kind": "stylized_hair_braid", "target": None, "parameters": {"name": "B1", "alias": "b1"}},
            {"kind": "stylized_hair_spec", "target": None, "parameters": {"name": "S1", "alias": "s1"}},
        ]
        self.assertEqual(program_names.requested_names(ops), ["B1", "P1", "S1", "W1"])

    def test_static_invariants_depsgraph_update_stage_and_scene_scoped_lights(self):
        # L1-04: every build_world_bvh / head_world_center call in ops/tool/action passes depsgraph=
        for fname in ("hair_sculpt_ops.py", "hair_sculpt_tool.py", "action_hair_ops.py"):
            tree = ast.parse((ADDON / fname).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    if node.func.attr in ("build_world_bvh", "head_world_center"):
                        kw_names = {kw.arg for kw in node.keywords}
                        self.assertIn("depsgraph", kw_names, f"{fname}:{node.lineno} missing depsgraph=")

        # L1-07: action_hair_ops (and delegated action_hair_spec_ops) calls _update_stage in panel, wall, braid & spec
        ah_tree = ast.parse((ADDON / "action_hair_ops.py").read_text(encoding="utf-8"))
        spec_tree = ast.parse((ADDON / "action_hair_spec_ops.py").read_text(encoding="utf-8"))
        funcs = {n.name: n for n in ah_tree.body if isinstance(n, ast.FunctionDef)}
        spec_funcs = {n.name: n for n in spec_tree.body if isinstance(n, ast.FunctionDef)}
        for fn_name in ("apply_stylized_hair_panel", "apply_stylized_hair_wall", "apply_stylized_hair_braid",
                        "apply_stylized_hair_spec"):
            target_fn = spec_funcs.get(fn_name) if fn_name in spec_funcs else funcs[fn_name]
            calls = {n.func.id for n in ast.walk(target_fn)
                     if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
            self.assertIn("_update_stage", calls, f"{fn_name} missing _update_stage")

        # UI/UX P0: anime_card_ops ANGELO_OT_anime_lighting never calls bpy.data.objects.get(base_name)
        aco_src = (ADDON / "anime_card_ops.py").read_text(encoding="utf-8")
        aco_tree = ast.parse(aco_src)
        lighting_cls = next(n for n in aco_tree.body
                            if isinstance(n, ast.ClassDef) and n.name == "ANGELO_OT_anime_lighting")
        for node in ast.walk(lighting_cls):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get":
                self.assertNotIn("bpy.data.objects", ast.unparse(node.func))

        # L1-18: hair_ui.unregister calls tool.clear_draw_handlers()
        hui_tree = ast.parse((ADDON / "hair_ui.py").read_text(encoding="utf-8"))
        unreg = next(n for n in hui_tree.body if isinstance(n, ast.FunctionDef) and n.name == "unregister")
        unreg_calls = {ast.unparse(n.func) for n in ast.walk(unreg) if isinstance(n, ast.Call)}
        self.assertIn("tool.clear_draw_handlers", unreg_calls)

        # L1-12 / Neon L1-01: hair_sculpt_tool._context_gone checks area.type != "VIEW_3D"
        hst_src = (ADDON / "hair_sculpt_tool.py").read_text(encoding="utf-8")
        self.assertIn('context.area.type != "VIEW_3D"', hst_src)
        self.assertIn("_session_created_uids", hst_src)


class RuntimeStubAuditRegressionTests(unittest.TestCase):
    """Runtime checks for Blender-5.3 3-float SplinePoint.co, L1-09 timer/mode guard, and L1-12 modal cleanup."""

    def test_l1_01_three_float_spline_point_co_and_weight_preserved(self):
        # Directly test hair_pose_lock.commit_unpose_plan on BOTH 3-float (Blender 5.3) and 4-float SplinePoint.co!
        class _Vec:
            def __init__(self, vals):
                self._v = tuple(float(x) for x in vals)
                self.x, self.y, self.z = self._v[0], self._v[1], self._v[2]
                self.length = math.sqrt(self.x * self.x + self.y * self.y + self.z * self.z)

            def __len__(self):
                return len(self._v)

            def __getitem__(self, i):
                return self._v[i]

            def __sub__(self, other):
                return _Vec((self.x - other.x, self.y - other.y, self.z - other.z))

        class _IdMat:
            def __matmul__(self, v):
                return _Vec((v.x, v.y, v.z))

        class _SplinePoint3:
            def __init__(self, xyz, weight):
                self._co = _Vec(xyz)
                self.weight = weight

            @property
            def co(self):
                return self._co

            @co.setter
            def co(self, val):
                if len(val) != 3:
                    raise ValueError(f"Blender 5.3 SplinePoint.co expects 3 floats, got {len(val)}")
                self._co = _Vec(val)

        class _SplinePoint4:
            def __init__(self, xyzw):
                self._co = _Vec(xyzw)

            @property
            def co(self):
                return self._co

            @co.setter
            def co(self, val):
                if len(val) != 4:
                    raise ValueError(f"4-float SplinePoint.co expects 4 floats, got {len(val)}")
                self._co = _Vec(val)

        fake_bpy = SimpleNamespace(context=SimpleNamespace(view_layer=None, scene=None))
        fake_mathutils = SimpleNamespace(Vector=_Vec)
        fake_bvh = SimpleNamespace(BVHTree=SimpleNamespace())
        with mock.patch.dict(sys.modules, {
            "bpy": fake_bpy,
            "mathutils": fake_mathutils,
            "mathutils.bvhtree": fake_bvh,
        }):
            sys.modules.pop("angelo_agent.hair_pose_lock", None)
            from angelo_agent import hair_pose_lock as pl
            pt3 = _SplinePoint3((1.0, 2.0, 3.0), weight=2.75)
            pt4 = _SplinePoint4((1.0, 2.0, 3.0, 3.5))
            id4 = braid_math.mat4_identity()
            hair_obj = SimpleNamespace(name="NurbsCurve", matrix_world=_IdMat(), __setitem__=lambda s, k, v: None)
            props = {}
            hair_obj = type("Obj", (), {
                "name": "NurbsCurve", "matrix_world": _IdMat(),
                "__setitem__": lambda self, k, v: props.__setitem__(k, v),
            })()
            plan = {
                "kind": "CURVE",
                "hair_obj": hair_obj,
                "arm_obj": SimpleNamespace(name="Rig"),
                "bone_mats": {},
                "lock_id": "lock-1",
                "bezier_writes": [],
                "poly_writes": [
                    (pt3, _Vec((0.5, 1.5, 2.5)), _Vec((0.5, 1.5, 2.5)), id4),
                    (pt4, _Vec((0.2, 0.4, 0.6)), _Vec((0.2, 0.4, 0.6)), id4),
                ],
                "points": 2,
            }
            rec = pl.commit_unpose_plan(plan)
            self.assertEqual(rec["points"], 2)
            self.assertEqual(tuple(pt3.co), (0.5, 1.5, 2.5))
            self.assertAlmostEqual(pt3.weight, 2.75)
            self.assertEqual(tuple(pt4.co), (0.2, 0.4, 0.6, 3.5))
            self.assertEqual(props[hspec.POSE_BAKED_PROP], "lock-1")
            sys.modules.pop("angelo_agent.hair_pose_lock", None)

    def test_l1_09_anime_ui_open_hair_toolkit_refuses_edit_and_sculpt_modes_and_guards_timer(self):
        import contextlib
        overrides_seen = []
        registered_timers = []

        @contextlib.contextmanager
        def _temp_override(**kwargs):
            overrides_seen.append(dict(kwargs))
            yield

        class _PollOp:
            def __init__(self, should_raise=False):
                self.should_raise = should_raise

            def poll(self):
                return True

            def __call__(self, *args, **kwargs):
                if self.should_raise:
                    raise RuntimeError("poll failed at tick")
                return {"FINISHED"}

        fake_ops_angelo = SimpleNamespace(stylized_hair_card=_PollOp(should_raise=True))
        scene = SimpleNamespace(name="BoundScene", session_uid=42, view_layers={"VL": SimpleNamespace(name="VL")})
        vl = scene.view_layers["VL"]
        area = SimpleNamespace(type="VIEW_3D")
        win = SimpleNamespace(session_uid=99, scene=scene, view_layer=vl, screen=SimpleNamespace(areas=[area]))
        fake_bpy = SimpleNamespace(
            app=SimpleNamespace(background=False, timers=SimpleNamespace(register=lambda fn, first_interval=0.0: registered_timers.append(fn))),
            context=SimpleNamespace(temp_override=_temp_override, window_manager=SimpleNamespace(windows=[win])),
            data=SimpleNamespace(scenes=[scene]),
            ops=SimpleNamespace(angelo=fake_ops_angelo),
            types=SimpleNamespace(Operator=type("Operator", (), {})),
            props=SimpleNamespace(
                EnumProperty=lambda **kw: None, IntProperty=lambda **kw: None,
                FloatProperty=lambda **kw: None, BoolProperty=lambda **kw: None,
                StringProperty=lambda **kw: None,
            ),
        )
        fake_lw = SimpleNamespace(
            areas=lambda w: [area],
            session=lambda uid: uid,
            deferred=lambda wm_fn, sess, fn: (lambda: fn(win)),
        )
        with mock.patch.dict(sys.modules, {
            "bpy": fake_bpy,
            "bmesh": SimpleNamespace(),
            "mathutils": SimpleNamespace(Matrix=object, Vector=object),
            "angelo_agent.anime_card_ops": SimpleNamespace(CLASSES=(), last_result=lambda: {}),
            "angelo_agent.studios.painterly_foliage.card_bridge": SimpleNamespace(),
            "angelo_agent.studios.painterly_foliage.ui_ops": SimpleNamespace(CLASSES=()),
        }):
            sys.modules.pop("angelo_agent.anime_ui", None)
            from angelo_agent import anime_ui
            with (mock.patch.object(anime_ui, "live_windows", fake_lw),
                  mock.patch.object(anime_ui.Live, "_scene_and_layer", return_value=(win, scene, vl))):
                live = anime_ui.Live([], scope=None)

                # Edit Mode active object MUST refuse before closing AnimeCard or scheduling timer!
                vl.objects = SimpleNamespace(active=SimpleNamespace(mode="EDIT", data=SimpleNamespace(is_editmode=True)))
                ok_edit, msg_edit = live.apply("open_hair_toolkit", {}, host=None)
                self.assertFalse(ok_edit)
                self.assertTrue(bool(msg_edit))
                self.assertEqual(len(registered_timers), 0)

                # Sculpt Mode active object MUST also refuse!
                vl.objects = SimpleNamespace(active=SimpleNamespace(mode="SCULPT", data=SimpleNamespace(is_editmode=False)))
                ok_sculpt, _ = live.apply("open_hair_toolkit", {}, host=None)
                self.assertFalse(ok_sculpt)
                self.assertEqual(len(registered_timers), 0)

                # Object Mode schedules timer, passes bound scene/view_layer into temp_override, and catches RuntimeError!
                vl.objects = SimpleNamespace(active=SimpleNamespace(mode="OBJECT", data=SimpleNamespace(is_editmode=False)))
                ok_obj, _ = live.apply("open_hair_toolkit", {}, host=None)
                self.assertTrue(ok_obj)
                self.assertEqual(len(registered_timers), 1)
                overrides_seen.clear()
                # Invoking timer callback must NOT raise RuntimeError and MUST pass scene & view_layer!
                self.assertIsNone(registered_timers[0]())
                self.assertTrue(any(o.get("scene") is scene and o.get("view_layer") is vl for o in overrides_seen))
            sys.modules.pop("angelo_agent.anime_ui", None)

    def test_l1_12_and_l1_18_draw_handler_tracking_and_safe_removal(self):
        removed = []

        def _fake_add(cb, args, region_type, draw_type):
            return (cb, draw_type)

        def _fake_remove(handle, region_type):
            removed.append(handle)
            if len(removed) == 1:
                raise ValueError("already removed")

        fake_bpy = SimpleNamespace(
            app=SimpleNamespace(background=False),
            types=SimpleNamespace(SpaceView3D=SimpleNamespace(
                draw_handler_add=_fake_add, draw_handler_remove=_fake_remove,
            )),
            data=SimpleNamespace(objects={}, curves={}, meshes={}),
        )
        with mock.patch.dict(sys.modules, {
            "bpy": fake_bpy,
            "bmesh": SimpleNamespace(),
            "gpu": SimpleNamespace(),
            "bpy_extras": SimpleNamespace(view3d_utils=SimpleNamespace()),
            "gpu_extras": SimpleNamespace(batch=SimpleNamespace(batch_for_shader=None)),
            "gpu_extras.batch": SimpleNamespace(batch_for_shader=None),
            "mathutils": SimpleNamespace(Vector=object),
            "angelo_agent.anime_char_common": SimpleNamespace(LANDMARK_PROP="angelo_anime_landmarks"),
            "angelo_agent.hair_pose_lock": SimpleNamespace(
                read_pose_lock=lambda scene: None,
                resolve_pose_lock_objects=lambda scene, data: (None, None),
            ),
            "angelo_agent.hair_sculpt_core": SimpleNamespace(),
        }):
            sys.modules.pop("angelo_agent.hair_sculpt_draw", None)
            from angelo_agent import hair_sculpt_draw as dmod
            h1 = dmod.track_draw_handle(("cb1", "POST_VIEW"))
            h2 = dmod.track_draw_handle(("cb2", "POST_PIXEL"))
            self.assertEqual(len(dmod._ACTIVE_DRAW_HANDLES), 2)
            # clear_draw_handlers must remove BOTH even when the first raises ValueError!
            dmod.clear_draw_handlers()
            self.assertEqual(len(dmod._ACTIVE_DRAW_HANDLES), 0)
            self.assertEqual(set(removed), {h1, h2})

            # L1-13: find_scalp_in_scene never falls back to an arbitrary floor/prop mesh!
            floor = SimpleNamespace(type="MESH", name="Floor", get=lambda k, d=None: None)
            arm = SimpleNamespace(type="ARMATURE", name="Rig", get=lambda k, d=None: None)

            class _FakeScene(dict):
                pass

            scene = _FakeScene()
            scene.objects = type("ObjList", (list,), {"get": lambda self, n, d=None: None})([floor, arm])
            self.assertIsNone(dmod.find_scalp_in_scene(scene, arm))
            sys.modules.pop("angelo_agent.hair_sculpt_draw", None)


if __name__ == "__main__":
    unittest.main()
