# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Only a surface's controls are C's consent regions (grant_guard.canvas_regions; doc/angelo/grant_operators.rst,
"Authority in C").

A hit that takes no press (an approval reveal's shield, a disabled control, an info row) drawn over a control made a
press on that control land in two regions, which C refuses as ambiguous. C keeps the regions of the last draw, so a
reveal's shield still covered the card's buttons after it lapsed, until the next redraw, and a person's armed click on
"Allow for this session" in a chat opened from the status bar's notice was refused.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import angelo_guard_twin as twin
from test_native_grant_operators import GuardCase

WINDOW = SimpleNamespace(as_pointer=lambda: 0x2000)
REGION = SimpleNamespace(x=10, y=20, width=400, height=600, as_pointer=lambda: 0x3000)


class OnlyControlsAreRegions(GuardCase):
    def setUp(self):
        self.assertIsNotNone(self.guard, "no grant guard")
        twin.reset()
        self.addCleanup(twin.reset)

    def regions(self, hits, surface="chat:1"):
        with patch.object(self.guard, "script_running", return_value=False):
            self.guard.canvas_regions(WINDOW, REGION, surface, hits, 1.0, False)
        return twin._regions[(0x2000, surface)]

    def test_the_regions_name_the_region_they_are_drawn_in(self):
        """The review of f6b01a9..da9ba66, SHOULD 1: C gives them only input Blender routes to that region."""
        calls = []
        with patch.object(twin, "consent_regions", side_effect=lambda *args: calls.append(args)), \
                patch.object(self.guard, "script_running", return_value=False):
            self.guard.canvas_regions(WINDOW, REGION, "chat:2", [((100, 100, 120, 24), "approve", "c")], 1.0, False)
        self.assertEqual([call[3] for call in calls], [0x3000])

    def test_a_reveal_shield_over_the_card_is_no_region(self):
        card = ((100, 100, 120, 24), "script_session_allow", "call-1")
        regions = self.regions([((0, 0, 400, 600), "inert", 99.0), card])
        self.assertEqual([region[4] for region in regions], ["canvas.script_session_allow"])
        self.assertTrue(regions[0][6], "the approval's control stays shielded")
        self.assertEqual(regions[0][:4], (110, 120, 120, 24))

    def test_disabled_and_info_hits_are_no_regions_either(self):
        regions = self.regions([((0, 300, 400, 20), "info", None), ((5, 5, 50, 20), "disabled", None),
                                ((100, 300, 80, 20), "approve", "call-2")])
        self.assertEqual([region[4] for region in regions], ["canvas.approve"])

    def test_past_the_cap_the_surfaces_own_order_stands(self):
        """Codex r4 of the chat covers: putting grants first admitted an Approve the cap had always left out."""
        rows = [((0, i, 10, 1), "url", i) for i in range(self.guard.MAX_REGIONS + 40)]
        regions = self.regions(rows + [((100, 100, 120, 24), "approve", "call-4")])
        self.assertEqual(len(regions), self.guard.MAX_REGIONS)
        self.assertNotIn("canvas.approve", [region[4] for region in regions])

    def test_a_grants_region_is_its_earlier_truncation_exactly(self):
        """Codex r4: a 92-point Approve at x = 32 and scale 61/72 kept [27, 104) before covers; it keeps it now, its
        aim footprint included."""
        scale = 61 / 72
        with patch.object(self.guard, "script_running", return_value=False):
            self.guard.canvas_regions(WINDOW, REGION, "chat:6", [((32, 50, 92, 30), "approve", "c")], scale, False)
        region = twin._regions[(0x2000, "chat:6")][0]
        self.assertEqual(region[:4], (10 + int(32 * scale), 20 + int(50 * scale), int(92 * scale), int(30 * scale)))

    def test_regions_are_the_whole_pixels_inside_each_control(self):
        """Codex r1 of the chat covers: truncation moved a fractional start a pixel back, into a cover beside it."""
        with patch.object(self.guard, "script_running", return_value=False):
            self.guard.canvas_regions(WINDOW, REGION, "chat:5", [((337, 100, 100, 35), "changes", None)], 0.7, False)
        region = twin._regions[(0x2000, "chat:5")][0]
        self.assertEqual(region[:2], (10 + 236, 20 + 70))   # 337 x 0.7 = 235.9: from pixel 236, never 235.

    def test_the_cap_counts_controls_only(self):
        shields = [((0, 0, 400, 600), "inert", 99.0)] * self.guard.MAX_REGIONS
        regions = self.regions(shields + [((100, 100, 120, 24), "approve", "call-3")])
        self.assertEqual([region[4] for region in regions], ["canvas.approve"])

    def test_split_fragments_do_not_starve_later_controls_within_the_cap(self):
        """50 controls split by ``canvas_focus.occlude`` into 4 fragments each + 150 intact controls + 10 popover
        options + 1 approve = 211 distinct controls (<= MAX_REGIONS=256) but 361 rects: every distinct control gets
        its primary fragment first, preserving all 10 popover options and Approve while fitting within MAX_REGIONS."""
        from angelo_agent import canvas_focus
        hits = []
        for i in range(50):
            # Real occlusion splits each wide row around a center cover into 4 origin-stamped fragments.
            base = ((0, i * 20, 120, 18), "row", i)
            pieces = canvas_focus.occlude([base], (40, i * 20 + 5, 40, 8))
            self.assertEqual(len(pieces), 4)
            hits.extend(pieces)
        for i in range(150):
            hits.append(((140, i * 4, 40, 3), "item", i))
        for i in range(10):
            hits.append(((200, i * 20, 80, 18), "option", i))
        hits.append(((200, 250, 90, 24), "approve", "call-split"))
        self.assertGreater(len(hits), self.guard.MAX_REGIONS)
        regions = self.regions(hits)
        self.assertEqual(len(regions), self.guard.MAX_REGIONS)
        actions = [region[4] for region in regions]
        self.assertEqual(actions.count("canvas.option"), 10, "popover options must not be dropped by earlier split fragments")
        self.assertIn("canvas.approve", actions, "approve within 256 distinct controls must be preserved")

    def test_adjacent_distinct_controls_sharing_key_stay_separate_at_the_cap(self):
        """SHOULD-1: unsplit adjacent controls sharing (action, value) carry no shared occlusion origin, so they count
        as distinct controls and NEVER admit a grant past MAX_REGIONS."""
        rows = [((0, i * 2, 20, 1), "cancel", None) for i in range(self.guard.MAX_REGIONS + 10)]
        regions = self.regions(rows + [((100, 100, 120, 24), "approve", "call-adj")])
        self.assertEqual(len(regions), self.guard.MAX_REGIONS)
        self.assertNotIn("canvas.approve", [region[4] for region in regions])


if __name__ == "__main__":
    unittest.main()
