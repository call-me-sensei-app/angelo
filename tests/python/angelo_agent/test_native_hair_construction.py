# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Static guide schema, sampling, topology and handoff to the motion runner."""

import suite_isolation  # noqa: F401

from collections import Counter
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[3] / "scripts/angelo"), *sys.path]):
    from hair_construction import groom, schema, sweep
    from hair_motion.dynamics import Section
    from hair_motion.from_spec import reuse, template


SAMPLING = dict(spacing_mm=4, max_sides=16, equator_mm=0, crown_rise_mm=70)


def recipe():
    hook = dict(azimuth_deg=0, roll_deg=[-15, 0, 40],
                knots_mm=[[0, 0, 80, 12, 6], [5, 0, 28, 24, 14], [29, 3, 0, 15, 7], [48, 2, 15, 0, 0]])
    return dict(version=1, source_blend="Source.blend", parent="Pivot", colliders={"Shell": "two_sided"},
                guides={"Hook": hook}, sampling=SAMPLING.copy(), clearance_mm=1.5)


class StaticGuides(unittest.TestCase):
    def test_contract_and_starter(self):
        data = recipe()
        parsed = schema.read(json.dumps(data).encode())
        self.assertEqual(parsed, data)
        motion = template(parsed)
        self.assertEqual((motion["head"], motion["source_blend"]), ("Pivot", "Rest.blend"))
        self.assertEqual(list(motion["locks"]), ["Hook"])
        self.assertEqual(motion["colliders"], ["Shell"])

    def test_unsafe_ambiguous_or_malformed(self):
        for key, value in (("source_blend", "../other.blend"), ("version", True), ("guides", {}),
                           ("clearance_mm", -1), ("colliders", {"A": "up"}), ("script", "pass"),
                           ("sampling", dict(SAMPLING, max_sides=9)), ("sampling", dict(SAMPLING, spacing_mm=0))):
            with self.subTest(key=key), self.assertRaises(ValueError):
                schema.read(json.dumps(dict(recipe(), **{key: value})))
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            schema.read('{"x":0,"x":1}')
        for field, value in (("azimuth_deg", np.nan), ("phase", True), ("roll_deg", []), ("relief", .7),
                             ("knots_mm", [[0, 0, 0, 9, 7]] * 3)):
            data = recipe()
            data["guides"]["Hook"][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                schema.read(json.dumps(data))

    def test_closed_shell_with_one_welded_tip_and_consistent_winding(self):
        guide = recipe()["guides"]["Hook"]
        rings = sweep.sweep(guide, SAMPLING)
        np.testing.assert_array_equal(rings, sweep.sweep(guide, SAMPLING))
        points, faces, rows, uv = sweep.surface(rings)
        self.assertEqual(sum(len(face) for face in faces), len(uv))
        self.assertTrue(np.all((uv >= 0) & (uv <= 1)))
        edges = Counter((i, j) for face in faces for i, j in zip(face, face[1:] + face[:1]))
        self.assertTrue(all(n == 1 and edges[j, i] == 1 for (i, j), n in edges.items()))
        self.assertEqual(len(points) - len(edges)//2 + len(faces), 2)
        self.assertEqual((rows == rows.max()).sum(), 1)
        section = Section(points * .001, rows)
        np.testing.assert_allclose(section.center * 1000, rings.mean(axis=1), atol=1.e-10)
        np.testing.assert_allclose(points[-1], guide["knots_mm"][-1][:3], atol=1.e-10)

    def test_derived_guides_follow_rolled_sections_and_replay(self):
        spec = recipe()
        spec["sampling"]["spacing_mm"] = 2
        spec["guides"]["Hook"].update(roll_deg=[90], relief=0)
        spec["guides"]["Tail"] = dict(azimuth_deg=45, knots_mm=[
            [-10, 0, 10, 6, 4], [-12, 0, 0, 3, 2], [-14, 0, -10, 0, 0]])
        branch = dict(source="Hook", phase=1.25, path=[
            [0, 1, 0, 0, 0, 0, 2, 1], [.3, -.5, 1, 0, 4, 2, 1, .5], [1, 0, 0, 1, 0, -4, 0, 0]])
        roots = {"Tail": dict(taper_mm=14, attach=dict(source="Hook", arc=0))}
        raw = json.dumps(dict(version=1, roots=roots, branches={"Silk": branch}))
        result = groom.expand(spec, raw)
        self.assertEqual(result, groom.expand(spec, raw.encode()))
        self.assertEqual(result, schema.read(json.dumps(result)))
        guides = result["guides"]
        self.assertEqual(list(template(result)["locks"]), ["Hook", "Tail", "Silk"])
        self.assertEqual(guides["Tail"]["knots_mm"][0], [0, 0, 80, 6, 4])
        self.assertNotIn("root_taper_mm", spec["guides"]["Tail"])
        self.assertEqual(guides["Silk"]["roll_deg"], [90])
        self.assertEqual(guides["Silk"]["phase"], 1.25)
        points = guides["Silk"]["knots_mm"]
        self.assertEqual(points[-1], [49, 2, 11, 0, 0])
        rings = sweep.sweep(guides["Hook"], spec["sampling"])
        np.testing.assert_allclose(points[0][:3], rings[0, rings.shape[1]//4], atol=1.e-6)
        for pt in spec["guides"]["Hook"]["knots_mm"]:
            pt[0] += 21
        changed = groom.expand(spec, raw)["guides"]
        delta = np.array(changed["Silk"]["knots_mm"]) - points
        np.testing.assert_allclose(delta, [[21, 0, 0, 0, 0]] * 3, atol=1.e-6)
        self.assertEqual(changed["Tail"]["knots_mm"][0][0], 21)

    def test_taper_with_split_keeps_tip_and_solid_root(self):
        spec = recipe()
        guide = spec["guides"]["Hook"]
        normal = sweep.sweep(guide, SAMPLING)
        tapered = sweep.sweep(dict(guide, root_taper_mm=19), SAMPLING)
        np.testing.assert_allclose(normal.mean(1), tapered.mean(1), atol=1.e-8)
        section = np.linalg.norm(np.ptp(tapered[0], axis=0))
        self.assertGreater(section, 0)
        self.assertLess(section, np.linalg.norm(np.ptp(normal[0], axis=0)) * .1)
        np.testing.assert_allclose(tapered[-6:], normal[-6:])
        path = [[0, 1, 0, 0, 0, 0, 1, 1], [.5, 0, 0, 0, 0, 0, 2, 2], [1, 0, 0, 0, 0, -1, 0, 0]]
        roots = dict(Hook=dict(taper_mm=19))
        branches = dict(Offset=dict(source="Hook", path=path))
        data = groom.expand(spec, json.dumps(dict(version=1, roots=roots, branches=branches)))
        split = data["guides"]["Offset"]
        self.assertNotIn("root_taper_mm", split)
        self.assertLess(np.linalg.norm(np.array(split["knots_mm"][0][:3]) - [0, 0, 80]), 1.)

    def test_comb_uses_centerline_distance_and_preserves_the_curl(self):
        guide = recipe()["guides"]["Hook"]
        rings = sweep.sweep(guide, SAMPLING)
        center = rings.mean(1)
        lengths = np.r_[0., np.linalg.norm(np.diff(center, axis=0), axis=1).cumsum()]
        arc = lengths / lengths[-1]
        delta = np.array([2., -4., 1.5])
        comb = dict(from_arc=.25, to_arc=.5, offset_mm=delta.tolist())
        updated = sweep.sweep(dict(guide, comb=comb), SAMPLING)
        np.testing.assert_allclose(updated[0], rings[0], atol=1.e-9)
        t = np.clip((arc - .25) * 4., 0., 1.)
        np.testing.assert_allclose(updated.mean(1), center + (t*t*(3.-2.*t))[:, None] * delta, atol=1.e-9)
        np.testing.assert_allclose(updated.mean(1)[arc >= .5], center[arc >= .5] + delta, atol=1.e-9)
        zero = dict(comb, offset_mm=[0., 0., 0.])
        np.testing.assert_array_equal(rings, sweep.sweep(dict(guide, comb=zero), SAMPLING))

    def test_comb_is_independent_for_each_named_branch(self):
        spec = recipe()
        child = dict(source="Hook", path=[
            [.2, 0, 0, 0, 0, 0, 2, 1], [.5, 1, 0, 0, 1, 0, 1, .5], [1, 0, 0, 1, 0, -1, 0, 0]])
        settings = dict(version=1, roots={}, branches={"Silk": child})
        before = groom.expand(spec, json.dumps(settings))
        parent = dict(from_arc=.1, to_arc=.4, offset_mm=[4., 3., 2.])
        other = dict(from_arc=.4, to_arc=.7, offset_mm=[-2., 0., 0.])
        settings["comb"] = dict(Hook=parent, Silk=other)
        result = groom.expand(spec, json.dumps(settings))
        self.assertEqual(result["guides"]["Hook"], dict(spec["guides"]["Hook"], comb=parent))
        self.assertEqual(result["guides"]["Silk"], dict(before["guides"]["Silk"], comb=other))
        self.assertEqual(spec, recipe())
        self.assertEqual(schema.read(json.dumps(result)), result)

    def test_invalid_comb_entries(self):
        entry = dict(from_arc=.25, to_arc=.6, offset_mm=[1, 2, 3])
        invalid = [None, [], {"Ghost": entry}, {"Hook": {"from_arc": .2}}]
        for change in (dict(script=""), dict(from_arc=.6), dict(from_arc=.7), dict(from_arc=-.2),
                       dict(to_arc=1.1), dict(offset_mm=[0]), dict(offset_mm=[True, 0, 1]),
                       dict(offset_mm=[0, -1001., 0]), dict(offset_mm=[0, 0, np.nan])):
            invalid.append(dict(Hook=dict(entry, **change)))
        for comb in invalid:
            with self.subTest(comb=comb), self.assertRaises(ValueError):
                groom.expand(recipe(), json.dumps(dict(version=1, roots={}, branches={}, comb=comb)))

    def test_invalid_groom_cannot_replace_an_existing_guide(self):
        base = dict(version=1, roots={}, branches={})
        points = [[0, 1, 0, 0, 0, 0, 1, 1], [.5, 0, 0, 0, 0, 0, 2, 2], [1, 0, 0, 0, 0, -1, 0, 0]]
        child = dict(source="Hook", path=points)
        for invalid in (dict(version=True), dict(version=1.), dict(roots={"Missing": {}}),
                        dict(roots={"Hook": dict(taper_mm=-1)}),
                        dict(roots={"Hook": dict(taper_mm=1, attach=dict(source="Hook", arc=.1))}),
                        dict(branches=dict(Hook=child)), dict(unexpected=[])):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                groom.expand(recipe(), json.dumps(dict(base, **invalid)))
        for change in (dict(source="Silk"), dict(path=points[::-1]), dict(path=points[:-1] + [[1]]),
                       dict(path=points[:2] + [points[1]]), dict(path=[points[0][:2] + [True]*6] + points[1:]),
                       dict(phase=float("nan")), dict(callback="pass")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                groom.expand(recipe(), json.dumps(dict(base, branches=dict(Silk=dict(child, **change)))))
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            groom.expand(recipe(), b'{"branches": {}, "branches": {}}')

    def test_sheen_is_opt_in(self):
        color = dict(key="Lamp", strength=.6, color_linear=[.8, .43, .2], width=.13)
        spec = dict(recipe(), material="Hair", sheen=color)
        self.assertEqual(schema.read(json.dumps(spec)), spec)
        for change in (dict(width=0), dict(key=""), dict(color_linear=[1, 1]), dict(strength=False),
                       dict(color_linear=[0, 1, 1.01]), dict(expression="x")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                schema.read(json.dumps(dict(spec, sheen=dict(color, **change))))
        with self.assertRaisesRegex(ValueError, "material"):
            schema.read(json.dumps(dict(recipe(), sheen=color)))

    def test_reuse_motion_on_edited_splits(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "construction.json"
            motion = Path(folder) / "previous.json"
            spec = recipe()
            branch = dict(source="Hook", path=[[0, 0, 0, 0, 0, 0, 2, 1],
                                               [.6, .4, 1, 1, 1, -2, 2, 1],
                                               [1, 0, 0, 3, 0, 0, 0, 0]])
            raw = json.dumps(dict(version=1, roots={}, branches={"New": branch, "Kept": branch}))
            path.with_name("guide-source.json").write_text(json.dumps(spec))
            path.with_name("grooming.json").write_text(raw)
            path.write_text(json.dumps(groom.expand(spec, raw)))
            old = template(spec)
            old["locks"]["Hook"]["drag_per_m"] = .42
            old["locks"]["Kept"] = dict(profile="soft", drag_per_m=.16)
            old["locks"]["Removed"] = dict(profile="soft")
            motion.write_text(json.dumps(old))
            new = reuse(path, motion)
            self.assertEqual(new["locks"]["Kept"], old["locks"]["Kept"])
            self.assertEqual(new["locks"]["New"], old["locks"]["Hook"])
            self.assertIsNot(new["locks"]["New"], new["locks"]["Hook"])
            self.assertNotIn("Removed", new["locks"])
            self.assertEqual(json.loads(motion.read_bytes()), old)
            self.assertEqual(new["wind_m_s"], old["wind_m_s"])
            motion.write_text(json.dumps(dict(old, head="Other")))
            with self.assertRaisesRegex(ValueError, "same head"):
                reuse(path, motion)
            motion.write_text(json.dumps(old))
            path.write_text(json.dumps(spec))
            with self.assertRaisesRegex(ValueError, "snapshots"):
                reuse(path, motion)

    def test_adaptive_resolution_and_taper(self):
        guide = recipe()["guides"]["Hook"]
        fine = sweep.sweep(guide, SAMPLING)
        coarse = sweep.sweep(guide, dict(SAMPLING, spacing_mm=12))
        self.assertGreater(len(fine), len(coarse))
        self.assertGreater(fine.shape[1], coarse.shape[1])
        for resolution in (fine, coarse):
            np.testing.assert_allclose(resolution[0].mean(axis=0), [0, 0, 80], atol=1.e-10)
            self.assertTrue(np.isfinite(resolution).all())
        sample, _ = sweep.sample([[0, 0, 5, 80, 6], [0, 0, 2, .1, .1], [0, 0, -80, 0, 0]], 16, 2)
        self.assertTrue(np.all(np.diff(sample[:, 3:], axis=0) <= 0))

    def test_tight_reverse_bend_preserves_section_order(self):
        g = dict(azimuth_deg=22, knots_mm=[[0, 0, 60, 8, 5], [0, 0, 0, 36, 21],
                                         [7, 0, -3, 21, 12], [16, 1, 22, 0, 0]])
        rings = sweep.sweep(g, SAMPLING)
        direction = sweep.unit(np.diff(rings.mean(axis=1), axis=0))
        before = np.sum(rings[:-1] * direction[:, None], axis=-1).max(axis=1)
        after = np.sum(rings[1:] * direction[:, None], axis=-1).min(axis=1)
        self.assertTrue(np.all(before < after))
        g["knots_mm"][1] = g["knots_mm"][0]
        with self.assertRaisesRegex(ValueError, "distinct"):
            sweep.sweep(g, SAMPLING)

    def test_frame_at_a_parallel_axis_and_roll(self):
        g = dict(azimuth_deg=0, relief=0., knots_mm=[[0, 0, 0, 10, 4], [0, 25, 0, 10, 4], [0, 50, 0, 0, 0]])
        plain = sweep.sweep(g, SAMPLING)
        turned = sweep.sweep(dict(g, roll_deg=[90]), SAMPLING)
        self.assertTrue(np.isfinite(plain).all())
        self.assertAlmostEqual(np.linalg.norm(plain[0, 0]), 2.)
        self.assertAlmostEqual(plain[0, 0] @ turned[0, 0], 0.)


if __name__ == "__main__":
    unittest.main()
