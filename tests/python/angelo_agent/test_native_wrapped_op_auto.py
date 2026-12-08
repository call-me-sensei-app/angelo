# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every wrapped kind asks in Auto until the FrozenMap lane is in this line (break-it M2-R4, X1).

Through an ordering comparison a confined script can still reach the real ``__dict__`` of a class the reviewed
operators use and plant a function there unjournaled (doc/angelo/wrapped_ops.rst, "Sealed"); FrozenMap closes it.
Until its proxy is in the tree, ``auto_reasons.bounded_reason`` returns ``WRAPPED_KIND`` (with its card line) for any
scene program that names an offered wrapped kind at any depth, so no wrapped call runs without the person's card.
This fails if a kind is offered without the gate and without the lane.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
import angelo_guard_twin  # noqa: E402  C's authority, as the app's (strict: no scope but the one a test opens).
from host_test_policy import required_skip  # noqa: E402

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from angelo_agent import auto_reasons  # noqa: E402
from angelo_agent.wrapped_op_modules import AGENT_KINDS  # noqa: E402

LANE = ROOT / "source/blender/python/intern/bpy_angelo_frozen_proxies.cc"   # The FrozenMap lane's proxy.
CHAT = "wrapped-auto-chat"


def program(*operations):
    return SimpleNamespace(name="angelo_scene_program", arguments={"mode": "APPLY", "read_set": [], "write_set": [],
                                                                    "operations": list(operations)})


class AutoAsks(unittest.TestCase):
    def setUp(self):
        angelo_guard_twin.automatic(angelo_guard_twin.set, "approval_modes", CHAT, "AUTO_BOUNDED")
        self.chat = SimpleNamespace(state={"id": CHAT})

    def reason(self, call):
        return auto_reasons.bounded_reason(self.chat, call, "AUTO_BOUNDED")

    def test_every_offered_kind_asks_at_any_depth(self):
        self.assertTrue(AGENT_KINDS)
        for kind in AGENT_KINDS:
            operation = {"kind": kind, "target": "obj:Rig:1", "parameters": {}}
            with self.subTest(kind=kind):
                self.assertEqual(self.reason(program(operation)), auto_reasons.WRAPPED_KIND)
                nested = {"kind": "group", "operations": [{"kind": "transform", "target": "obj:Cube:2"}, operation]}
                self.assertEqual(self.reason(program(nested)), auto_reasons.WRAPPED_KIND)

    def test_an_unreadable_shape_asks(self):   # Break-it N4-R5: fails closed, never open.
        from types import MappingProxyType
        kind = sorted(AGENT_KINDS)[0]
        for shape in ({"kind": [kind], "target": "obj:Rig:1"}, {"kind": {"kind": kind}},
                      MappingProxyType({"kind": kind, "target": "obj:Rig:1", "parameters": {}})):
            with self.subTest(shape=type(shape).__name__):
                self.assertEqual(self.reason(program(shape)), auto_reasons.WRAPPED_KIND)

    def test_a_program_without_one_keeps_auto_s_rule(self):
        call = program({"kind": "transform", "target": "obj:Cube:2", "parameters": {"location": [0, 0, 1]}})
        self.assertIsNone(self.reason(call))

    def test_the_card_says_why(self):
        self.assertIn(auto_reasons.WRAPPED_KIND, auto_reasons.LINES)

    def test_no_kind_is_offered_ungated_without_the_lane(self):
        if LANE.exists():   # CI never takes this skip: the lane's arrival makes lifting the gate a review's decision.
            self.skipTest(required_skip("the FrozenMap lane is in this line: lifting the gate is the next review's "
                                        "to decide"))
        gated = [kind for kind in AGENT_KINDS
                 if self.reason(program({"kind": kind, "target": "obj:Rig:1"})) == auto_reasons.WRAPPED_KIND]
        self.assertEqual(sorted(gated), sorted(AGENT_KINDS))


if __name__ == "__main__":
    unittest.main()
