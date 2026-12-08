# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The engine proof's grader (fbx_engine_e2e/run_engines.py) measures the mesh as each engine draws it.

An engine's own culling box is not the model: Godot's and Unity's count every blend shape target, and Godot's
MeshInstance box ignores the skin. A reader's ``drawn_low``/``drawn_high`` (the vertices with the skin and the blend
shape weights applied) is graded where it is given; ``low``/``high`` only where it is not (2026-11-27: a 1 m cube
with one shape key read 1.72 m tall in Godot and Unity, the same cube Unreal and Blender show 1 m tall). Angelo's
side is the evaluated vertices in world space, never the eight corners of a rotated object's own box
(make_exports.py)."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("fbx_run_engines", HERE / "fbx_engine_e2e/run_engines.py")
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)

CUBE = {"up": 1.0, "plan": [1.0, 1.0], "bones": {}, "shape_keys": ["Key 1"], "fps": 24.0,
        "meshes": [["Cube", "Cube Mesh"]], "clips": [],
        "posed": {"up": 1.0, "plan": [1.0, 1.0], "bones": {}}}
# Godot's report for that cube: the culling box with the shape key's target in it, and the cube as drawn.
CULLED = {"name": "Cube", "low": [-1.42, 0.12, -1.06], "high": [1.72, 1.85, 0.70], "shape_keys": ["Key 1"]}
DRAWN = dict(CULLED, drawn_low=[-0.5, 0.5, -0.5], drawn_high=[0.5, 1.5, 0.5])


class DrawnBoxTests(unittest.TestCase):
    def test_the_drawn_vertices_are_graded_over_the_engines_culling_box(self):
        checks = run.grade("godot", CUBE, {"meshes": [DRAWN], "skeletons": [], "clips": []})
        self.assertTrue(checks["up"]["ok"], checks)
        self.assertEqual(checks["up"]["got"], 1.0)
        self.assertEqual(checks["plan"]["got"], [1.0, 1.0])

    def test_a_reader_without_drawn_vertices_is_graded_on_its_box(self):
        checks = run.grade("godot", CUBE, {"meshes": [CULLED], "skeletons": [], "clips": []})
        self.assertFalse(checks["up"]["ok"])
        self.assertAlmostEqual(checks["up"]["got"], 1.73, places=2)

    def test_meshes_mix_drawn_and_boxed_readings_per_mesh(self):
        other = {"name": "Base", "low": [-0.5, 0.0, -0.5], "high": [0.5, 0.5, 0.5], "shape_keys": []}
        box = run._box([DRAWN, other], 1.0)
        self.assertEqual([round(v, 4) for v in box], [1.0, 1.5, 1.0])

    def test_unreal_centimetres_are_scaled_like_the_box(self):
        drawn = {"name": "Cube", "low": [-90.0, -90.0, 0.0], "high": [90.0, 90.0, 180.0],
                 "drawn_low": [-50.0, -50.0, 50.0], "drawn_high": [50.0, 50.0, 150.0]}
        self.assertEqual([round(v, 4) for v in run._box([drawn], 0.01)], [1.0, 1.0, 1.0])

    def test_the_godot_and_unity_readers_report_the_drawn_vertices(self):
        self.assertIn('"drawn_low"', (HERE / "fbx_engine_e2e/godot_read.gd").read_text(encoding="utf-8"))
        self.assertIn("BakeMesh", (HERE / "fbx_engine_e2e/unity/FbxRead.cs").read_text(encoding="utf-8"))
        source = (HERE / "fbx_engine_e2e/make_exports.py").read_text(encoding="utf-8")
        self.assertIn("to_mesh()", source)
        self.assertNotIn("bound_box", source)

    def test_missing_or_malformed_meshes_fail_the_grade(self):
        for meshes in ([], [None], [dict(DRAWN, drawn_high=[0.0, float("nan"), 1.0])]):
            with self.subTest(meshes=meshes):
                checks = run.grade("godot", CUBE, {"meshes": meshes, "clips": []})
                self.assertFalse(checks["meshes"]["ok"])
                self.assertFalse(checks["up"]["ok"])
        expected = dict(CUBE, meshes=CUBE["meshes"] + [["Stand", "Stand Mesh"]])
        checks = run.grade("godot", expected, {"meshes": [DRAWN, dict(DRAWN, name="Spare")], "clips": []})
        self.assertFalse(checks["meshes"]["ok"])
        self.assertEqual(checks["meshes"]["missing"], ["Stand"])

    def test_the_source_clip_inventory_sets_the_expectation(self):
        expected = dict(CUBE, clips=[{"name": "Turn", "seconds": 1.0}], readback_clips=[])
        for clips in ([], None, [{"name": "Turn", "seconds": 0.25}], [{"name": "Turn", "seconds": "one"}]):
            self.assertFalse(run.grade("godot", expected, {"meshes": [DRAWN], "clips": clips})["clips"]["ok"])
        self.assertTrue(run.grade("godot", expected, {"meshes": [DRAWN], "clips": expected["clips"]})["clips"]["ok"])

    def test_source_inventory_includes_tweak_mode_and_stashed_takes(self):
        spec = importlib.util.spec_from_file_location("fbx_make_exports", HERE / "fbx_engine_e2e/make_exports.py")
        exports = importlib.util.module_from_spec(spec)
        with mock.patch.dict(sys.modules, {"bpy": SimpleNamespace()}), mock.patch.object(sys, "path", sys.path.copy()):
            spec.loader.exec_module(exports)

        class Action:
            def __init__(self, name, frames, slots=()):
                self.name = name
                self.frame_range = frames
                self.slots = [SimpleNamespace(target_id_type=kind, name_display=name) for kind, name in slots]

        shared = Action("Sweep", (10, 34), (("OBJECT", "Crane"), ("CAMERA", "Survey Lens")))
        tweak = Action("Latch", (2, 14))
        inactive = Action("Focus", (3.5, 51.5), (("CAMERA", "Survey Lens"),))
        previous = Action("Park", (1, 25))
        stashed = Action("Stow", (5, 41))
        strips = [SimpleNamespace(action=action, strips=[]) for action in (tweak, stashed)]
        track = SimpleNamespace(strips=[SimpleNamespace(action=None, strips=strips)])
        data = SimpleNamespace(action=tweak, action_tweak_storage=previous, nla_tracks=[track],
                               is_property_readonly=lambda name: name == "action")
        crane = SimpleNamespace(name="Crane", id_type="OBJECT", type="EMPTY", data=None, animation_data=data)
        lens = SimpleNamespace(name="Survey Lens", id_type="CAMERA", animation_data=None)
        camera = SimpleNamespace(name="Survey", id_type="OBJECT", type="CAMERA", data=lens, animation_data=None)

        clips = exports.source_clips([crane, camera], [shared, inactive, tweak, previous, stashed], 24.0)
        self.assertEqual(clips, [{"name": "Crane|Latch", "seconds": 0.5}, {"name": "Crane|Park", "seconds": 1.0},
                                 {"name": "Crane|Stow", "seconds": 1.5}, {"name": "Survey|Focus", "seconds": 2.0},
                                 {"name": "Sweep", "seconds": 1.0}])
        result = run.grade("godot", dict(CUBE, clips=clips), {"meshes": [DRAWN], "clips": clips[1:]})
        self.assertFalse(result["clips"]["ok"])

    def test_an_equal_length_replacement_and_swapped_clip_lengths_fail_by_name(self):
        clip = lambda name, seconds: {"name": name, "seconds": seconds}
        wanted = [clip("Gate|Open", 1), clip("Gate|Close", 2)]
        expected = dict(CUBE, clips=wanted)
        for names in ([clip("Gate|Lock", 1), wanted[1]], [clip("Gate|Close", 1), clip("Gate|Open", 2)]):
            with self.subTest(clips=names):
                self.assertFalse(run.grade("godot", expected, {"meshes": [DRAWN], "clips": names})["clips"]["ok"])
        self.assertTrue(run.grade("godot", expected, {"meshes": [DRAWN], "clips": wanted[::-1]})["clips"]["ok"])
        expected = dict(CUBE, clips=[clip("Boom|Move", 1), clip("Boom|Move.001", 1)])
        names = [clip("crane_unreal_Boom_Move_001", 1), clip("crane_unreal_Boom_Move", 1)]
        self.assertTrue(run.grade("unreal", expected, {"meshes": [], "clips": names}, "crane.unreal")["clips"]["ok"])

    def test_two_rigs_with_shared_bone_names_need_two_matching_skeletons(self):
        def rig(length):
            return {"Root": [0, 0, 0], "Tip": [0, 0, length]}

        def engine_rig(length):
            return [{"name": name, "head": point} for name, point in rig(length).items()]

        want = dict(CUBE, bones={"West": rig(1), "East": rig(1)})
        for rig_list in ([engine_rig(1)], [engine_rig(1), engine_rig(2)]):
            result = run.grade("godot", want, {"meshes": [], "clips": [], "skeletons": rig_list})
            self.assertFalse(result["bones"]["ok"])
            self.assertEqual(len(result["bones"]["missing_rigs"]), 1)
        different = dict(CUBE, bones={"West": rig(1), "East": rig(2)})
        result = run.grade("godot", different, {"meshes": [], "clips": [],
                                               "skeletons": [engine_rig(2), engine_rig(1)]})
        self.assertTrue(result["bones"]["ok"])
        self.assertEqual({name: rig["skeleton"] for name, rig in result["bones"]["rigs"].items()},
                         {"West": 1, "East": 0})

    def test_unity_transform_evidence_partitions_unskinned_rigs_by_hierarchy(self):
        roots = {"North": 1, "South": 10}
        bones = {"Pin": [0, 0, 0], "Link": [0, 0, 1]}
        wanted = dict(CUBE, bones={name: bones for name in roots})
        transforms = []
        for name, identity in roots.items():
            transforms.extend([{"id": identity, "parent_id": 0, "name": name, "head": [0, 0, 0]},
                               {"id": identity + 1, "parent_id": identity, "name": "Pin", "head": [0, 0, 0]},
                               {"id": identity + 2, "parent_id": identity + 1, "name": "Link", "head": [0, 0, 1]}])
        receipt = {"meshes": [], "clips": [], "skeletons": [], "transforms": transforms}
        self.assertTrue(run.grade("unity", wanted, receipt)["bones"]["ok"])
        self.assertFalse(run.grade("unity", wanted, dict(receipt, transforms=transforms[:3]))["bones"]["ok"])

    def test_regrade_exits_nonzero_when_its_summary_has_a_failed_check(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            wanted = {"cube": {"engines": {"GODOT": dict(CUBE, verdict="clean")}}}
            (root / "expected.json").write_text(json.dumps(wanted), encoding="utf-8")
            raw = root / "recorded.json"
            raw.write_text(json.dumps({"godot": {"files": {"cube.godot.fbx": {"meshes": [], "clips": []}}}}),
                           encoding="utf-8")
            out = root / "report"
            self.assertNotEqual(run.main(["--exports", str(root), "--out", str(out), "--regrade", str(raw)]), 0)
            report = json.loads((out / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(report["counts"]["godot"]["failed_checks"]["meshes"], 1)


if __name__ == "__main__":
    unittest.main()
