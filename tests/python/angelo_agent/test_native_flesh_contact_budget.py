# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The work charged for each pass in MOD_flesh.cc's contact solver."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login.

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import action_flesh_dependencies as flesh  # noqa: E402


class ContactBudgetTests(unittest.TestCase):
    def test_each_native_pass_is_charged(self):
        # Pass 1: nearest. Pass 2: bounds. Pass 3 entry: blocking() (inside or within the gap, and containment).
        self.assertEqual(flesh.CONTACT_PASS_SCANS, 3)
        # Up to 2*C+2 steps, one exit_point ray and one outside_all query per collider per step.
        self.assertEqual(flesh.EXIT_STEPS_PER_COLLIDER, 2)
        self.assertEqual(flesh.EXIT_EXTRA_STEPS, 2)
        self.assertEqual(flesh.EXIT_SCANS_PER_STEP, 2)
        # Each fallback candidate costs one nearest query and one outside_all scan.
        self.assertEqual(flesh.FALLBACK_NEAREST_PER_COLLIDER, 1)
        self.assertEqual(flesh.FALLBACK_SCANS_PER_COLLIDER, 1)

        vertices = 37
        for colliders in (0, 1, 2, 9, 27):
            with self.subTest(colliders=colliders):
                passes = 3 * colliders
                exit_checks = (2 * colliders + 2) * (colliders + colliders)
                fallback = colliders * (1 + colliders)
                self.assertEqual(flesh.flesh_contact_checks(vertices, colliders),
                                 vertices * (passes + exit_checks + fallback))

    def test_charges_match_the_native_pass_three(self):
        """The constants above against MOD_flesh.cc itself, so a change in the native queries fails here: the
        exit loop's step count, and each query the pass makes per step and per fallback collider."""
        source = (Path(__file__).resolve().parents[3] / "source/blender/modifiers/intern/MOD_flesh.cc").read_text(
            encoding="utf-8")
        start = source.index("/* Pass 3:")
        end = source.index("if (!(fmd.flag & MOD_FLESH_CREASE_CONTACT))", start)
        block = source[start:end]
        steps = "IndexRange({} * colliders.size() + {})".format(flesh.EXIT_STEPS_PER_COLLIDER, flesh.EXIT_EXTRA_STEPS)
        self.assertEqual(block.count(steps), 1, "the exit loop's step count changed")
        loop = block[block.index(steps):block.index("if (out_found)")]
        # One ray and one clearance scan per step.
        self.assertEqual(loop.count("exit_point(") + loop.count("outside_all("), flesh.EXIT_SCANS_PER_STEP)
        fallback = block[block.index("for (const Collider &collider : colliders)"):]
        surface_queries = sum(fallback.count(name) for name in ("blocks(", "collider_nearest(", "collider_query(",
                                                                 "inside_depth("))
        self.assertEqual(surface_queries, flesh.FALLBACK_NEAREST_PER_COLLIDER)
        scans = ("outside_all(", "blocking(", "judge_clearance(")   # Each one pass over every collider.
        self.assertEqual(sum(fallback.count(name) for name in scans), flesh.FALLBACK_SCANS_PER_COLLIDER)
        # Pass 3's entry test: one scan.
        self.assertEqual(sum(block[:block.index(steps)].count(name) for name in scans), 1)

        def body(name):
            start = source.index("\nstatic bool %s(" % name) if "\nstatic bool %s(" % name in source else \
                source.index("\nstatic void %s(" % name)
            return source[start:source.index("\n}\n", start)]

        # Each charge counts one surface query per collider: blocks() makes one, and each scan calls it once per
        # collider (a second query moved inside them would fail here).
        self.assertEqual(body("blocks").count("collider_query("), 1)
        # The leaves: blocks() makes no other query, and collider_query() one BVH lookup.
        self.assertEqual(sum(body("blocks").count(name) for name in ("collider_nearest(", "inside_depth(",
                                                                     "BLI_bvhtree_")), 0)
        query = source[source.index("\nstatic Near collider_query("):]
        query = query[:query.index("\n}\n")]
        self.assertEqual(query.count("BLI_bvhtree_"), 1)
        for scan in ("outside_all", "blocking", "judge_clearance"):
            with self.subTest(scan=scan):
                text = body(scan)
                self.assertEqual(text.count("blocks("), 1)
                self.assertEqual(sum(text.count(name) for name in ("collider_query(", "collider_nearest(",
                                                                    "inside_depth(")), 0)


if __name__ == "__main__":
    unittest.main()
