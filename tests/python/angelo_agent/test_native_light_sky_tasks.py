# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The live-eval lighting cases (``eval_light_sky_tasks``) without Blender: each is its own task set reached by
``eval_live_tasks.tasks_for``, graded by its own checks (``case_checks``, an ``eval_grading`` basis), the dev and
held-out splits as declared, and messages that say what the person wants, never which tool or setting to use. That
each prepared scene fails and a reference fix passes is test_blender_sky_light's ``eval_cases_phase``.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
import eval_grading  # noqa: E402
import eval_light_sky_tasks as cases  # noqa: E402
import eval_live_tasks  # noqa: E402
import scenario_session  # noqa: E402

# Words that would name the route instead of the wish: operators, nodes, settings and Angelo's own tool names.
ROUTE_WORDS = ("angelo", "bpy", "sky texture", "sun_", "light_rig", "place light", "light rig", "sky and sun",
               "area light", "spot light", "volume", "elevation", "azimuth", "kelvin", "watt", "oktas")


class RegistryTests(unittest.TestCase):
    def test_each_case_is_a_task_set(self):
        for entry in cases.CASES:
            name = cases.task_set(entry)
            self.assertIn(name, eval_live_tasks.TASK_SETS)
            tasks = eval_live_tasks.tasks_for(name)
            self.assertEqual(len(tasks), 1)
            self.assertEqual(eval_grading.basis(tasks[0]), "case_checks")
            self.assertEqual(scenario_session.grading_route(tasks[0], False), "light_sky")

    def test_splits(self):
        self.assertEqual({c["id"] for c in cases.CASES if c["split"] == cases.DEV},
                         {"lightsky_golden_hour", "lightsky_rim_left", "lightsky_lisbon"})   # lisbon: seen, 11-27.
        self.assertEqual({c["id"] for c in cases.CASES if c["split"] == cases.HELDOUT},
                         {"lightsky_nairobi", "lightsky_overcast_fog", "lightsky_key_fill"})

    def test_every_case_declares_what_would_answer_it(self):
        """eval_leaks: a place case's city (or its coordinates), date and time; every case its graded arguments;
        the tasks themselves carry none of it (their digests stay)."""
        for entry in cases.CASES:
            key = (cases.task_set(entry), entry["id"])
            self.assertTrue(cases.ANSWER_PARAMS[key], key)
            if entry["why"].startswith("place and time"):
                self.assertEqual(len(cases.ANSWERS[key]), 3, key)
            else:
                self.assertTrue(cases.ANSWERS_NONE[key], key)
            for task in cases.tasks(key[0]):
                self.assertFalse({"answer", "params", "answer_why"} & set(task), key)

    def test_the_cities_coordinates_are_the_places_tables(self):
        from angelo_agent import sky_places
        for name, (lat, lon) in cases.PLACES.items():
            row = sky_places.find(name)
            self.assertAlmostEqual(row["latitude"], lat, places=2)
            self.assertAlmostEqual(row["longitude"], lon, places=2)

    def test_messages_say_the_wish_not_the_route(self):
        for entry in cases.CASES:
            prompt = entry["prompt"].casefold()
            self.assertFalse([w for w in ROUTE_WORDS if w in prompt], entry["prompt"])


if __name__ == "__main__":
    unittest.main()
