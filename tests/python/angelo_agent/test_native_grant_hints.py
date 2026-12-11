# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The person's press on a grant control before it armed is answered quietly, with a hint (grant_hints; the
coordinator's ruling on the 0.3 s arm, 2026-11-16; doc/angelo/grant_operators.rst, "Authority in C").

C records such a press (``unarmed``: the control and where). A surface's click that minted no ticket and reaches a
guarded operator, and a press on Blender's own button for one, refuse without a report and show the hint there; a
guarded setting's refused change too. Any other refusal (an agent script running, no press at all) reports as before.
Real operator classes against the stand-in for Blender, under the strict twin of C.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import angelo_guard_twin as twin
from test_native_grant_operators import AUDIT, GuardCase, operator

WINDOW_ADDR = 0x1000
WINDOW_UID = 17
RAW_SPOT = (WINDOW_ADDR, 300, 200, 120, 24)
SPOT = (WINDOW_UID, 300, 200, 120, 24)


class AFastPressIsAnsweredWithAHint(GuardCase):
    def setUp(self):
        self.assertIsNotNone(self.guard, "no grant guard")
        twin.reset()
        self.addCleanup(twin.reset)
        import bpy
        self.window = SimpleNamespace(as_pointer=lambda: WINDOW_ADDR, session_uid=WINDOW_UID, screen=object())
        bpy.context.window_manager.windows = [self.window]
        from angelo_agent import grant_hints
        self.hints = grant_hints
        self.shown = []
        patcher = patch.object(grant_hints, "show", self.shown.append)
        patcher.start()
        self.addCleanup(patcher.stop)

    def execute(self, idname):
        cls = self.cls_of(idname)
        calls = []
        op = operator(cls)
        with patch.object(cls, "_granted_execute", lambda op, ctx: calls.append(op) or {'FINISHED'}):
            result = cls.execute(op, SimpleNamespace())
        return result, calls, [message for _kind, message in op.report.reports]

    def test_a_surfaces_click_before_its_control_armed_refuses_quietly_and_hints(self):
        for idname in AUDIT:
            with self.subTest(operator=idname):
                self.shown.clear()
                twin.unarmed_press("canvas.approve", self.guard.value_digest("call"), RAW_SPOT)
                outcome = self.guard.ticketed("canvas.", "approve", "call", self.execute, idname)
                self.assertEqual(outcome[:2], ({'CANCELLED'}, []), "nothing granted")
                self.assertEqual(outcome[2], [], "no error report")
                self.assertEqual(self.shown, [SPOT], "the hint on the control")

    def test_a_key_before_its_control_armed_refuses_quietly_and_hints_to_press_again(self):
        """Return on a control the person Tabbed to that just came into view: C records the key there (the spot's
        last field), the operator refuses without "Only your own click…", and the key's hint shows (2.2.0)."""
        raw_key_spot = RAW_SPOT + (True,)
        key_spot = SPOT + (True,)
        for idname in AUDIT:
            with self.subTest(operator=idname):
                self.shown.clear()
                twin.unarmed_press("canvas.plan_go", self.guard.value_digest("go"), raw_key_spot)
                outcome = self.guard.ticketed("canvas.", "plan_go", "go", self.execute, idname)
                self.assertEqual(outcome[:2], ({'CANCELLED'}, []), "nothing granted")
                self.assertEqual(outcome[2], [], "no error report")
                self.assertEqual(self.shown, [key_spot], "the key's hint on the control")

    def test_a_key_python_holds_back_shows_the_hint_c_recorded(self):
        """A grant within the surface's own shield (approval_arming.key_lands): the key does nothing, and the hint
        C recorded for it shows; a key C recorded nothing for (not the person's) shows none."""
        self.hints.key_refused("canvas.", "approve", "call")
        self.assertEqual(self.shown, [], "no record: no hint")
        twin.unarmed_press("canvas.approve", self.guard.value_digest("call"), RAW_SPOT + (True,))
        self.hints.key_refused("canvas.", "approve", "call")
        self.assertEqual(self.shown, [SPOT + (True,)])
        self.hints.key_refused("canvas.", "approve", "call")
        self.assertEqual(len(self.shown), 1, "taken once")

    def test_a_key_on_focus_the_draw_moved_refuses_quietly_and_says_tab_reaches_it(self):
        """Studio's draw handed focus on (no C focus): a grant the key reaches refuses with no error report, and the
        hint says Tab reaches the control (the review of 395860caf94, N4)."""
        spot = SPOT + ("tab",)
        for idname in AUDIT:
            with self.subTest(operator=idname):
                self.shown.clear()
                outcome = self.hints.answer_at(spot, self.execute, idname)
                self.assertEqual(outcome[:2], ({'CANCELLED'}, []), "nothing granted")
                self.assertEqual(outcome[2], [], "no error report")
                self.assertEqual(self.shown, [spot])

    def test_a_key_on_a_focus_c_no_longer_holds_refuses_quietly_and_says_tab_reaches_it(self):
        """Claude review of R1's first-key fix, SHOULD-1, and of 05bcc65efe9, S1: C dropped the focus the surface still
        rings (the window left and come back to, an agent's script or tool, a popover closed, a scroll), with or
        without a redraw since: at the key C is asked again, and a grant the key reaches refuses quietly with "Press
        Tab to reach this button" (a text field's: the click hint), never "Only your own click…". C still holding it,
        another surface, control or value, or an agent's call: as before."""
        from angelo_agent import agent_tool_scope, grant_focus, live_windows
        self.addCleanup(grant_focus._shown.clear)
        guard = self.guard._authority().GUARD
        digest = self.guard.value_digest("call")
        regions = (SPOT[1:] + ("canvas.approve", digest, True),)
        holds, asked = [], []   # What C answers at the key (nothing held here unless a case says so), and what it
        patcher = patch.object(guard, "focus", lambda *args: asked.append(args) or bool(holds))   # was asked.
        patcher.start()
        self.addCleanup(patcher.stop)
        window = self.window
        grant_focus.report(SimpleNamespace(focus=lambda *a: True), window, "chat:1", "canvas.approve", digest,
                           regions, False)   # C took it at the draw (the person's Tab); it dropped it since, unredrawn.
        for idname in AUDIT:
            with self.subTest(operator=idname):
                self.shown.clear()
                outcome = self.hints.key_answer(window, "chat:1", "canvas.approve", "call", self.execute, idname)
                self.assertEqual(outcome, ({'CANCELLED'}, [], []), "nothing granted, no error report")
                self.assertEqual(self.shown, [SPOT + ("tab",)])
                # C is asked about exactly that focus (Claude review of 0f143cd8ea6, NIT-3): window, surface, control,
                # value and whether it moves, as the draw reported it.
                self.assertEqual(asked[-1], (WINDOW_ADDR, "chat:1", "canvas.approve", digest, False))
        self.shown.clear()
        self.hints.key_answer(window, "chat:1", "canvas.approve", "call", self.execute, next(iter(AUDIT)), hint=None)
        self.assertEqual(self.shown, [SPOT], "a text field's Return: the click hint")
        self.shown.clear()
        self.hints.key_refused("canvas.", "approve", "call", window=window, surface="chat:1")   # Python's shield.
        self.assertEqual(self.shown, [SPOT + ("tab",)])
        idname = next(iter(AUDIT))
        self.shown.clear()
        for others in (("chat:2", "canvas.approve", "call"), ("chat:1", "canvas.review", "call"),
                       ("chat:1", "canvas.approve", "other")):   # Another surface, control or value: as before.
            self.assertIn(self.guard.NOT_YOURS, self.hints.key_answer(window, *others, self.execute, idname)[2])
        with agent_tool_scope.agent_tool():
            self.assertIn(self.guard.NOT_YOURS, self.hints.key_answer(window, "chat:1", "canvas.approve", "call",
                                                                       self.execute, idname)[2])
        holds.append(True)   # C still holds it: the key is as it always was.
        self.assertIn(self.guard.NOT_YOURS, self.hints.key_answer(window, "chat:1", "canvas.approve", "call",
                                                                   self.execute, idname)[2])
        self.assertEqual(self.shown, [])

    def test_a_click_reaching_no_grant_shows_no_hint(self):
        twin.unarmed_press("canvas.details", self.guard.value_digest(None), RAW_SPOT)
        self.assertEqual(self.guard.ticketed("canvas.", "details", None, lambda: "opened"), "opened")
        self.assertEqual(self.shown, [])

    def test_a_press_on_blenders_own_button_before_it_armed_refuses_quietly_and_hints(self):
        for idname in AUDIT:
            with self.subTest(operator=idname):
                self.shown.clear()
                twin.unarmed_press(idname, "", RAW_SPOT)
                self.assertEqual(self.execute(idname), ({'CANCELLED'}, [], []))
                self.assertEqual(self.shown, [SPOT])

    def test_without_the_persons_press_the_refusal_reports_as_before(self):
        for idname in AUDIT:
            with self.subTest(operator=idname):
                result, calls, reports = self.execute(idname)
                self.assertEqual((result, calls), ({'CANCELLED'}, []))
                self.assertIn(self.guard.NOT_YOURS, reports)
        self.assertEqual(self.shown, [])

    def test_an_agents_call_never_takes_the_persons_press(self):
        """An agent tool calling the same operator within the press's freshness is refused as the agent's (the error
        it gets is NOT_YOURS), and the person's record stays for their own press (the review of 69d589a, NIT)."""
        from angelo_agent import agent_tool_scope
        idname = next(iter(AUDIT))
        twin.unarmed_press(idname, "", RAW_SPOT)
        with agent_tool_scope.agent_tool():
            self.assertIn(self.guard.NOT_YOURS, self.execute(idname)[2])
        self.assertEqual(self.shown, [])
        self.assertEqual(self.execute(idname), ({'CANCELLED'}, [], []), "the person's own press: still the hint")
        self.assertEqual(self.shown, [SPOT])

    def test_another_buttons_press_is_not_this_operators(self):
        idname = next(iter(AUDIT))
        twin.unarmed_press("angelo.some_other_operator", "", RAW_SPOT)
        self.assertIn(self.guard.NOT_YOURS, self.execute(idname)[2])
        self.assertEqual(self.shown, [])

    def test_a_refused_setting_change_hints_on_its_checkbox(self):
        from angelo_agent import grant_guard
        twin.unarmed_press("prop.allow_local_cli", "", RAW_SPOT)
        prefs = SimpleNamespace(allow_local_cli=True)
        with patch.dict(grant_guard._accepted, {"allow_local_cli": False}):
            grant_guard.setting("allow_local_cli")(prefs, None)
        self.assertFalse(prefs.allow_local_cli, "refused: put back")
        self.assertEqual(self.shown, [SPOT])


if __name__ == "__main__":
    unittest.main()
