# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The build-accuracy tests (``oneshot_accuracy``) and their grader (``oneshot_fact_checks``), without Blender.

Their ground truths are proven in Blender by the reference job's self-check (each check fails on the factory scene
and passes on the stand-in); this file pins the registry, the briefs and the grader's rules on stand-in objects.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
for _path in (str(HERE.parents[2] / "scripts/addons_core"), str(HERE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import oneshot_accuracy as accuracy  # noqa: E402
import oneshot_checks  # noqa: E402
import oneshot_fact_checks as facts  # noqa: E402
import scenario_specs as specs  # noqa: E402

FACTS = {"name", "count", "size", "place"}
QUOTES = (("'", "'"), ("‘", "’"), ("「", "」"))


class RegistryTests(unittest.TestCase):
    def test_the_two_sets_are_the_registry_groups_and_never_overlap(self):
        self.assertEqual(accuracy.DEVELOP_IDS, specs.ONESHOT_ACCURACY_DEVELOP)
        self.assertEqual(accuracy.HELD_OUT_IDS, specs.ONESHOT_ACCURACY_HELD_OUT)
        self.assertFalse(set(accuracy.DEVELOP_IDS) & set(accuracy.HELD_OUT_IDS))
        self.assertEqual(len(accuracy.DEVELOP_IDS), 10)
        self.assertEqual(len(accuracy.HELD_OUT_IDS), 10)

    def test_each_set_spans_languages(self):
        for ids in (accuracy.DEVELOP_IDS, accuracy.HELD_OUT_IDS):
            languages = {accuracy.REQUESTS[name]["language"] for name in ids}
            with self.subTest(ids=ids):
                self.assertGreaterEqual(len(languages - {"en"}), 3)

    def test_every_check_is_a_known_kind_tagged_with_its_fact(self):
        for name in accuracy.IDS:
            for check in accuracy.REQUESTS[name]["checks"]:
                with self.subTest(test=name, label=check["label"]):
                    self.assertIn(check["kind"], oneshot_checks.CHECKS)
                    self.assertIn(check["fact"], FACTS)

    def test_the_brief_quotes_every_name_a_check_looks_for(self):
        for name in accuracy.IDS:
            entry = accuracy.REQUESTS[name]
            for check in entry["checks"]:
                for key in ("target", "on", "to"):
                    target = check.get(key)
                    if not target:
                        continue
                    wanted = target.get("name") or target.get("whole")
                    with self.subTest(test=name, label=check["label"], name=wanted):
                        self.assertIn(wanted, entry["names"])
                        self.assertTrue(any(left + wanted + right in entry["prompt"] for left, right in QUOTES))

    def test_every_check_knows_the_other_named_things(self):
        for name in accuracy.IDS:
            entry = accuracy.REQUESTS[name]
            for check in entry["checks"]:
                own = check["target"].get("name")
                if own is None:
                    continue
                with self.subTest(test=name, label=check["label"]):
                    self.assertEqual([other["name"] for other in check["others"]],
                                     [other for other in entry["names"] if other != own])

    def test_each_test_module_reads_its_request(self):
        for name in accuracy.IDS:
            module = specs.module(specs.scenario_id(specs.ONESHOT_PREFIX + name))
            with self.subTest(test=name):
                title, prompt, checks = accuracy.request(name)
                self.assertEqual((module.TITLE, module.PROMPT, module.CHECKS), (title, prompt, checks))
                self.assertEqual(module.TURNS[0]["references"], [])
                self.assertIsNone(module.FINAL_STILL["name"])

    def test_ranges(self):
        self.assertEqual(accuracy.exact(2.0), [1.98, 2.02])
        self.assertEqual(accuracy.exact(0.3), [0.29, 0.31])   # 1 cm beats 1 % below a metre.
        self.assertEqual(accuracy.about(0.5), [0.45, 0.55])


class Thing(SimpleNamespace):
    def __init__(self, name, parent=None, at=(0.0, 0.0, 0.0)):
        super().__init__(name=name, parent=parent, children=[], matrix_world=SimpleNamespace(translation=list(at)))
        if parent is not None:
            parent.children.append(self)


def scene(*objects):
    return SimpleNamespace(objects=list(objects))


def box(low, high):
    return (list(low), list(high))


class GraderTests(unittest.TestCase):
    def test_things_are_named_roots_and_copies(self):
        chair = Thing("Chair")
        seat = Thing("Chair.001", parent=chair)   # A part named like the thing is that thing, not another.
        other = Thing("Chair.002")
        lamp = Thing("Chair Lamp")
        found = facts.things(scene(chair, seat, other, lamp), {"name": "Chair"})
        self.assertEqual([obj.name for obj in found], ["Chair", "Chair.002"])

    def test_a_thing_leaves_out_another_named_thing_parented_under_it(self):
        desk = Thing("Desk")
        top = Thing("Desk Top", parent=desk)
        lamp = Thing("Desk Lamp", parent=desk)
        shade = Thing("Shade", parent=lamp)
        self.assertEqual(facts._members(desk, [{"name": "Desk Lamp"}]), {"Desk", "Desk Top"})
        self.assertEqual(facts._members(desk, []), {"Desk", "Desk Top", "Desk Lamp", "Shade"})
        del top, shade

    def test_extents_read_the_two_horizontal_sides_either_way(self):
        sides = facts.extents(box((0, 0, 0), (0.8, 1.6, 0.75)))
        self.assertEqual((round(sides["long"], 3), round(sides["short"], 3), round(sides["height"], 3)),
                         (1.6, 0.8, 0.75))

    def checked(self, kind, check, found, objects=()):
        objects = list(objects) or [Thing(name) for name in found if name != "*"]
        with mock.patch.object(facts, "bounds", lambda depsgraph, roots, others=(): {
                root.name: found.get(root.name) for root in roots}):
            return facts.CHECKS[kind](None, scene(*objects), None, check)

    def test_size_passes_within_range_and_names_what_is_off(self):
        check = {"target": {"name": "Desk"}, "long": [1.59, 1.61], "short": [0.79, 0.81], "height": [0.74, 0.76]}
        passed, details = self.checked("size", check, {"Desk": box((2.2, -0.4, 0), (3.8, 0.4, 0.75))})
        self.assertTrue(passed, details)
        passed, details = self.checked("size", check, {"Desk": box((2.2, -0.4, 0), (3.8, 0.4, 0.9))})
        self.assertFalse(passed)
        self.assertEqual(details["off"], ["Desk: height 0.900"])

    def test_a_missing_or_empty_thing_fails(self):
        check = {"target": {"name": "Desk"}, "height": [0.74, 0.76]}
        passed, details = self.checked("size", check, {}, objects=[Thing("Table")])
        self.assertFalse(passed)
        self.assertEqual(details["reason"], "no object with this name")
        passed, details = self.checked("size", check, {"Desk": None})
        self.assertFalse(passed)

    def test_on_needs_the_bottom_at_the_support_top_and_the_centre_over_it(self):
        objects = [Thing("Desk"), Thing("Desk Lamp")]
        found = {"Desk": box((2.2, -0.4, 0), (3.8, 0.4, 0.75)), "Desk Lamp": box((3.3, 0, 0.75), (3.5, 0.2, 1.2))}
        check = {"target": {"name": "Desk Lamp"}, "on": {"name": "Desk"}}
        self.assertTrue(self.checked("on", check, found, objects)[0])
        found["Desk Lamp"] = box((3.3, 0, 0.9), (3.5, 0.2, 1.35))   # Floating 15 cm above.
        self.assertFalse(self.checked("on", check, found, objects)[0])
        found["Desk Lamp"] = box((4.3, 0, 0.75), (4.5, 0.2, 1.2))   # Beside the desk, at its height.
        self.assertFalse(self.checked("on", check, found, objects)[0])

    def test_inside_admits_any_bottom_within_the_support(self):
        objects = [Thing("Planter"), Thing("Shrub")]
        found = {"Planter": box((-1, 2.5, 0), (1, 3.5, 0.4)), "Shrub": box((-0.2, 2.8, 0.3), (0.2, 3.2, 0.8))}
        check = {"target": {"name": "Shrub"}, "on": {"name": "Planter"}, "inside": True}
        self.assertTrue(self.checked("on", check, found, objects)[0])
        check.pop("inside")
        self.assertFalse(self.checked("on", check, found, objects)[0])

    def test_gap_is_the_plan_distance_between_bounds(self):
        objects = [Thing("Bench"), Thing("Bin")]
        found = {"Bench": box((-0.9, 2.7, 0), (0.9, 3.3, 0.8)), "Bin": box((1.4, 2.8, 0), (1.8, 3.2, 0.6))}
        passed, details = self.checked("gap", {"target": {"name": "Bin"}, "to": {"name": "Bench"},
                                               "gap": [0.48, 0.52]}, found, objects)
        self.assertTrue(passed, details)
        self.assertEqual(details["gaps"], {"Bin": 0.5})

    def test_neighbours_read_gaps_or_centre_spacing_along_the_line(self):
        objects = [Thing("Car"), Thing("Car.001"), Thing("Car.002")]
        found = {"Car": box((0, 0, 0), (1.8, 4.5, 1.5)), "Car.001": box((2.8, 0, 0), (4.6, 4.5, 1.5)),
                 "Car.002": box((5.6, 0, 0), (7.4, 4.5, 1.5))}
        passed, details = self.checked("neighbours", {"target": {"name": "Car"}, "gap": [0.98, 1.02]}, found, objects)
        self.assertTrue(passed, details)
        self.assertEqual(details["axis"], "x")
        passed, details = self.checked("neighbours", {"target": {"name": "Car"}, "spacing": [2.75, 2.85]}, found,
                                       objects)
        self.assertTrue(passed, details)

    def test_rows_group_centres_along_either_axis(self):
        objects, found = [], {}
        for index, (x, y) in enumerate([(-1.7, 0), (0, 0), (1.7, 0), (-1.7, 1.6), (0, 1.6), (1.7, 1.6)]):
            name = "Pupitre" if index == 0 else "Pupitre.%03d" % index
            objects.append(Thing(name))
            found[name] = box((x - 0.6, y - 0.3, 0), (x + 0.6, y + 0.3, 0.76))
        check = {"target": {"name": "Pupitre"}, "rows": 2, "per_row": 3, "gap": [0.48, 0.52]}
        passed, details = self.checked("rows", check, found, objects)
        self.assertTrue(passed, details)
        self.assertFalse(self.checked("rows", dict(check, rows=3, per_row=2), found, objects)[0])

    def test_at_needs_one_thing_per_position(self):
        objects = [Thing("Crate", at=(-4, -4, 0)), Thing("Crate.001", at=(-4, -4, 1.2))]
        found = {"Crate": box((-4.6, -4.6, 0), (-3.4, -3.4, 1.2)), "Crate.001": box((-4.6, -4.6, 1.2), (-3.4, -3.4, 2.4))}
        check = {"target": {"name": "Crate"}, "points": [[-4, -4, 0], [-4, -4, 1.2]], "radius": 0.05}
        self.assertTrue(self.checked("at", check, found, objects)[0])
        passed, details = self.checked("at", dict(check, points=[[-4, -4, 0], [-4, -4, 1.2], [-4, -4, 2.4]]), found,
                                       objects)
        self.assertFalse(passed)
        self.assertEqual(details["missing"], [[-4, -4, 2.4]])


class ReportTests(unittest.TestCase):
    """``oneshot_accuracy_report`` reads every model trial once and leaves a campaign's scripted dry run out."""

    def record(self, folder, plan, passed):
        import json
        folder.mkdir(parents=True)
        task = {"status": "completed" if passed else "timeout", "total_ms": 1000.0,
                "host_check": {"results": [{"index": 0, "passed": passed, "label": "one object named 'Bench'"}]}}
        (folder / "eval-live-agent.json").write_text(json.dumps(
            {"plan": plan, "trials": [{"trial": 1, "tasks": [task]}]}))

    def test_a_dry_run_is_never_a_trial_and_misses_name_their_folder(self):
        import tempfile
        import oneshot_accuracy_report as report
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            graded = {"grading": {"task_set": "oneshot-acc-bench"}}
            self.record(root / "acc-bench" / "angelo-trial-01", graded, True)
            self.record(root / "acc-bench" / "angelo-trial-02", graded, False)
            self.record(root / "dry-run" / "scripted-oneshot-acc-bench" / "angelo-trial-01",
                        {"dry_run": True, "task_set": "oneshot-acc-bench"}, True)
            records = report.trials(root)
            summary = report.summary(records, "develop")
            self.assertEqual((summary["valid"], summary["matched"], summary["scripted"]), (2, 1, 1))
            self.assertEqual(summary["per_request"]["trials"], [2])
            self.assertEqual([miss["where"] for miss in report.misses(records)], ["angelo-trial-02"])


class AnswerTests(unittest.TestCase):
    """Each test declares its graded literals for the eval leak scan (benchmark integrity: never game a benchmark)."""

    def test_every_test_of_both_sets_declares_its_answer_by_set_and_task(self):
        sets = specs.ONESHOT_GROUPS["oneshot-accuracy-develop"] + specs.ONESHOT_GROUPS["oneshot-accuracy-held-out"]
        self.assertEqual(set(accuracy.ANSWERS), {(name, task["id"]) for name in sets
                                                  for task in specs.tasks(specs.scenario_id(name))})
        self.assertEqual(len(accuracy.ANSWERS), 20)

    def test_one_rule_makes_every_answer_from_its_request(self):
        for name, entry in accuracy.REQUESTS.items():
            with self.subTest(name):
                answer = accuracy.ANSWERS[("oneshot-" + name, "brief")]
                measured = answer[len(entry["names"]):]
                self.assertEqual(answer[:len(entry["names"])], tuple(entry["names"]))
                self.assertTrue(measured, "a request states at least one measurement")
                self.assertTrue(all(part in entry["prompt"] for part in answer))

    def test_a_measurement_is_a_number_and_its_unit_as_written(self):
        found = accuracy.MEASUREMENT.findall
        self.assertEqual(found("1.6 m long, 2,2 m high, 180 cm, 長さ3 m, 1230 mm"),
                         ["1.6 m", "2,2 m", "180 cm", "3 m", "1230 mm"])
        self.assertEqual(found("x = -3, 12.5mm, 5 more, 4 metres, H2 m"), ["12.5mm"])

    def test_no_shipped_file_holds_a_whole_answer(self):
        """The leak scan's answer rule over whole files, stricter than the shared scan (eval_leaks, which reads
        ``ANSWERS`` per entry): no shipped file holds all of one test's literals."""
        root = HERE.parents[2] / "scripts/addons_core/angelo_agent"
        texts = {path: path.read_text(encoding="utf-8", errors="replace") for path in root.rglob("*")
                 if path.is_file() and path.suffix in (".py", ".json", ".md", ".txt", ".toml", ".rst")}
        self.assertGreater(len(texts), 100)
        for key, answer in accuracy.ANSWERS.items():
            hits = [str(path.relative_to(root)) for path, text in texts.items() if all(part in text for part in answer)]
            self.assertEqual(hits, [], "%s: its answer %r is in %s" % (key, answer, hits))


if __name__ == "__main__":
    unittest.main()
