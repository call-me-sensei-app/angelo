# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Detail Kit frame record's schema and its pure rules (``detail_frame_record``; doc/angelo/detail_kit.rst).

``parse`` reads the one schema Blender writes too (version 2) as a whole or not at all, dropping only unreadable
entries; ``admissible`` is the one frame rule Blender, the add-on and Add apply; ``sampled_change`` follows a script's
own apply only when its samples fix it, within each component's float error. Source checks pin that Blender's side
reads and writes the same schema, never reads a byte-valued property as text, and places an Outliner copy by the
target's own scene. No Blender: the module needs only numpy.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import importlib.util
import json
import re
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location(
    "_detail_frame_record_under_test", ROOT / "scripts/addons_core/angelo_agent/detail_frame_record.py")
record = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(record)
NATIVE = ROOT / "source/blender/blenkernel/intern"


def text(**extra):
    base = {"r": 2, "b": np.eye(4).tolist(), "m": "Cube", "v": [[0.0, 0.0, 0.0]], "n": 1,
            "mods": {"7": {"a": np.eye(3).tolist()}}}
    return json.dumps({**base, **extra})


class ParseTests(unittest.TestCase):
    def test_a_record_of_another_schema_is_none(self):
        for bad in (text(r=1), text(r=2.0), json.dumps({"b": np.eye(4).tolist(), "mods": {}}), text(mods=[]), "{",
                    "[]", "NaN"):
            self.assertIsNone(record.parse(bad), bad)

    def test_an_unreadable_observation_keeps_the_entries(self):
        parsed = record.parse(text(n="1"))
        self.assertIsNone(parsed["obs"])
        np.testing.assert_array_equal(parsed["mods"]["7"]["a"], np.eye(3))
        self.assertIsNone(record.parse(text(v=[[0.0, 0.0]]))["obs"])
        self.assertIsNone(record.parse(text(n=4, v=[[0.0] * 3] * 2))["obs"])   # Four vertices: four samples.

    def test_unreadable_entries_are_dropped_alone(self):
        mods = {"7": {"a": np.eye(3).tolist()}, "x": {"a": np.eye(3).tolist()}, "8": {"a": [[1.0]]},
                "9": {"p": False}, "10": {"p": True}, "11": {"a": np.eye(3).tolist(), "s": {"b": 5}},
                "12": [[1.0, 0.0, 0.0]] * 3}
        parsed = record.parse(text(mods=mods))
        self.assertEqual(sorted(parsed["mods"]), ["10", "7"])
        self.assertTrue(parsed["mods"]["10"]["p"])

    def test_one_grammar_with_blenders_reader(self):
        """Numbers are JSON numbers (never text or booleans), uids canonical decimals, the size bounded."""
        self.assertIsNone(record.parse(text(b=[["1"] * 4] * 4))["obs"])
        self.assertIsNone(record.parse(text(v=[[True, 0.0, 0.0]]))["obs"])
        self.assertEqual(record.parse(text(mods={"01": {"a": np.eye(3).tolist()}}))["mods"], {})
        self.assertIsNone(record.parse(text(pad="x" * (4 << 20))))
        native = (NATIVE / "object_angelo_frame_record.cc").read_text(encoding="utf-8")
        self.assertIn("(stream >> std::ws).eof()", native)   # A trailing document is refused there too.
        self.assertIn("key[first] == '0'", native)

    def test_an_entrys_own_observation_is_read(self):
        own = {"b": np.eye(4).tolist(), "m": "Cube", "n": 1, "v": [[1.0, 2.0, 3.0]]}
        parsed = record.parse(text(mods={"7": {"a": np.eye(3).tolist(), "s": own}}))
        np.testing.assert_array_equal(parsed["mods"]["7"]["s"]["v"], [[1.0, 2.0, 3.0]])


class SampleTests(unittest.TestCase):
    def test_eight_spread_indices_as_blender_takes_them(self):   # object_angelo_frame_record.cc: sample_indices.
        self.assertEqual(record.sample_indices(0), [])
        self.assertEqual(record.sample_indices(1), [0])
        self.assertEqual(record.sample_indices(4), [0, 1, 2, 3])
        self.assertEqual(record.sample_indices(100), [0, 14, 28, 42, 56, 70, 84, 99])

    def test_same_samples_is_exact(self):
        observation = record.parse(text())["obs"]
        self.assertTrue(record.same_samples(observation, "Cube", ([[0.0, 0.0, 0.0]], 1)))
        self.assertFalse(record.same_samples(observation, "Cube", ([[1e-12, 0.0, 0.0]], 1)))
        self.assertFalse(record.same_samples(observation, "Other", ([[0.0, 0.0, 0.0]], 1)))


class AdmissibleTests(unittest.TestCase):
    def test_frames_the_node_can_invert(self):
        self.assertTrue(record.admissible(np.eye(3)))
        self.assertTrue(record.admissible(np.diag([1000.0, 1.0, 0.0005])))   # Unequal, independent axes.
        self.assertTrue(record.admissible(np.eye(3) * 1e-7))

    def test_frames_it_cannot(self):
        turned = np.array([[1.0, -1.0, 0.0], [1.0, 1.0, 0.0], [0.0, 0.0, 1.0]]) / np.sqrt(2.0)
        squashed = turned @ np.diag([1.0, 1e-8, 1.0]) @ turned.T   # Exact in double; its XY block rounds to 0.5s.
        for bad in (squashed, np.diag([1.0, 0.0, 1.0]), np.diag([1e39, 1.0, 1.0]), np.full((3, 3), np.nan),
                    np.eye(3) * 1e-16, np.eye(3) * 1e14, np.diag([1e4, 1e-4, 1.0]) @ turned):
            self.assertFalse(record.admissible(bad), bad)


class SampledChangeTests(unittest.TestCase):
    points = [[1.0, 0.0, 0.0], [0.0, 2.0, 0.0], [0.0, 0.0, 3.0], [1.0, 1.0, 1.0]]

    def test_a_script_apply_by_vertex_writes(self):
        before = np.diag([2.0, 1.0, 0.5, 1.0])
        moved = (np.asarray(self.points) @ before[:3, :3].T).tolist()   # The mesh took the scale, the matrix reset.
        np.testing.assert_allclose(record.sampled_change(before, np.eye(4), self.points, moved), before[:3, :3])

    def test_an_edit_or_a_move_alone_is_no_apply(self):
        self.assertIsNone(record.sampled_change(np.eye(4), np.eye(4), self.points, (np.asarray(self.points) * 2)))
        turned = np.eye(4)
        turned[:3, :3] = [[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]]
        self.assertIsNone(record.sampled_change(np.eye(4), turned, self.points, self.points))
        self.assertIsNone(record.sampled_change(np.diag([2.0, 1.0, 1.0, 1.0]), np.eye(4), self.points, self.points))

    def test_a_flat_mesh_with_a_change_across_its_plane_is_declined(self):
        flat = np.asarray([[x, y, 0.0] for x, y in ((0, 0), (1, 0), (0, 1), (1, 1))])
        shifted = flat + [0.3, 0.0, 0.0]   # An ordinary edit, batched with a Z scale of the object.
        self.assertEqual(record.sampled_change(np.eye(4), np.diag([1.0, 1.0, 2.0, 1.0]), flat, shifted), record.FLAT)
        before = np.diag([2.0, 3.0, 1.0, 1.0])   # Within the plane, the normal unchanged: verified.
        np.testing.assert_allclose(record.sampled_change(before, np.eye(4), flat, flat @ before[:3, :3].T),
                                   before[:3, :3])

    def test_a_line_is_declined(self):
        line = np.asarray([[x, 0.0, 0.0] for x in range(4)])
        self.assertIsNone(record.sampled_change(np.diag([2.0, 1.0, 1.0, 1.0]), np.eye(4), line, line * [2, 1, 1]))

    def test_each_component_has_its_own_float_bound(self):
        """A narrow strip 100 km out: its Y-only bake is found, and a Y error far above Y's float error is not."""
        strip = np.asarray([[1e5 + x, y, z] for x in (-0.5, 0.5) for y in (-0.005, 0.005) for z in (-0.5, 0.5)])
        before = np.diag([1.0, 1.5, 1.0, 1.0])
        baked = strip * [1.0, 1.5, 1.0]
        np.testing.assert_allclose(record.sampled_change(before, np.eye(4), strip, baked), before[:3, :3])
        wrong = baked.copy()
        wrong[1:, 1] += 1e-4   # Within an X-sized tolerance (1e5 * 2e-7), far above Y's own.
        self.assertIsNone(record.sampled_change(before, np.eye(4), strip, wrong))


class NativeSourceTests(unittest.TestCase):
    def test_blender_reads_text_records_only_within_their_length(self):
        source = (NATIVE / "object_angelo_frame_record.cc").read_text(encoding="utf-8")
        self.assertIn("IDP_STRING_SUB_UTF8", source)
        self.assertIn("strnlen", source)
        self.assertNotRegex(source, r"std::string\(IDP_string_get\([^)]*\)\)")

    def test_both_sides_write_one_schema(self):
        source = (NATIVE / "object_angelo_frame_record.cc").read_text(encoding="utf-8")
        header = (NATIVE / "object_angelo_frame_record.hh").read_text(encoding="utf-8")
        self.assertEqual(int(re.search(r"RECORD_VERSION = (\d+);", header).group(1)), record.VERSION)
        for key in ('"r"', '"b"', '"m"', '"n"', '"v"', '"mods"', '"a"', '"p"', '"s"'):
            self.assertIn(key, source)
        self.assertIn("BKE_id_full_name_get", source)   # As Python's ID.name_full, a linked mesh's library too.

    def test_an_outliner_copy_is_placed_in_its_targets_scene(self):
        drop = (ROOT / "source/blender/editors/space_outliner/outliner_dragdrop.cc").read_text(encoding="utf-8")
        self.assertEqual(drop.count("datastack_drop_placement(C, drop_data->drop_te)"), 2)


if __name__ == "__main__":
    unittest.main()
