# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""The 2.2.0 audit's fixes to ``connect_settle`` that never admit a press the rule refused (P1-10 and P2).

A press the rule refuses is the surface's: it, and its release, reach nothing beneath (P1-10: the chat's refused press
fell through to the hits under it, text selection or the console). The AI Providers page tracks every connection
control it draws; a lost control's key-up ends its gesture; every arm ends through ``cancel_arm``; Return never fires a
default the sheet does not draw enabled, nor a focused control that went away, nor submits again while a check runs.
The rule itself is unchanged: a control the person's own action moved is unsettled too, a stated limit until 2.3.0
(P1-8, P1-9), pinned here so the limit is a decision and not an accident. The Linux GUI proof drives the real surfaces.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import canvas_focus, connect_settle as settle  # noqa: E402


def centre(rect):
    return rect[0] + rect[2] / 2, rect[1] + rect[3] / 2


def event(kind, value="PRESS"):
    return SimpleNamespace(type=kind, value=value, shift=False, ctrl=False, alt=False, oskey=False, is_repeat=False)


def rows(names, top=400):
    hits, y = [], top
    for name in names:
        y -= 40
        hits.append(((20, y, 300, 32), "welcome_connect", name))
    return hits


class Tracked(unittest.TestCase):
    def test_every_connection_control_the_page_draws_is_tracked(self):
        """P2: Fab's connect/reconnect/disconnect, the team's sign-out and cancel, an MCP disconnect and the endpoint
        tests start or end a connection too."""
        sources = [path.read_text(encoding="utf-8") for path in ADDON.glob("*.py") if path.name != "connect_settle.py"]
        for action in ("fab_connect", "fab_reconnect", "fab_disconnect", "team_sign_out", "team_cancel",
                       "mcp_disconnect", "personal_endpoint_test", "endpoint_test"):
            with self.subTest(action=action):
                self.assertIn(action, settle.AI_PROVIDERS)
                self.assertTrue(any("'%s'" % action in source or '"%s"' % action in source for source in sources))
                tracker = settle.Tracker(settle.AI_PROVIDERS)
                tracker.drawn([((20, 100, 160, 30), "quick_connect", "a")], now=0)
                tracker.drawn([((20, 100, 160, 30), action, "x")], now=1)   # It took that place just now.
                self.assertFalse(tracker.lands(100, 115, now=1.1, action=action))

    def test_the_rule_is_unchanged_for_the_persons_own_changes(self):
        """Stated limit until 2.3.0 (P1-8, P1-9): options their own click opened are unsettled for SETTLE too."""
        tracker = settle.Tracker(settle.EVERY)
        tracker.drawn([((20, 400, 300, 32), "provider_open", None)], now=0)
        option = ((20, 360, 300, 30), "provider", "codex")
        tracker.drawn([((20, 400, 300, 32), "provider_open", None), option], now=1)
        self.assertFalse(tracker.lands(*centre(option[0]), now=1.1))
        self.assertTrue(tracker.lands(*centre(option[0]), now=1 + settle.SETTLE + 0.01))
        doc = settle.__doc__
        self.assertIn("Stated limits", doc)
        self.assertIn("Provider dropdown", doc)


class Keys(unittest.TestCase):
    def test_a_lost_controls_key_up_ends_its_gesture(self):
        """P2: Return armed a Connect row; a late row clipped it away before the key-up: the key-up reaches nothing and
        leaves nothing behind (the next Return's release is the field's, not a swallowed one)."""
        state = {"focus": ("welcome_connect", "codex")}
        guarded = settle.CHAT.__contains__
        self.assertIs(canvas_focus.key(event("RET"), state, lambda: None, rows(["claude", "codex"]), on_release=True,
                                       guarded=guarded), False)
        self.assertIs(canvas_focus.key(event("RET", "RELEASE"), state, lambda: None, rows(["claude"]),
                                       on_release=True, guarded=guarded), False)
        self.assertFalse(canvas_focus.swallowing(state, "RET"))

    def test_end_swallowed_ends_only_a_swallowed_key_up_and_clears_it(self):
        state = {"swallow": {"RET"}}
        self.assertFalse(canvas_focus.end_swallowed(state, event("RET", "PRESS")))
        self.assertTrue(canvas_focus.end_swallowed(state, event("RET", "RELEASE")))
        self.assertFalse(canvas_focus.swallowing(state, "RET"))
        self.assertFalse(canvas_focus.end_swallowed(state, event("RET", "RELEASE")))

    def test_hit_actions_is_what_is_drawn_and_pressable(self):
        """A default carries no value; its drawn control may (Detail Kit's Add is ("apply", "panels"))."""
        from angelo_agent import card_kit
        plan = card_kit.Plan(hits=[((0, 0, 10, 10), "cancel", None), ((20, 0, 10, 10), "apply", "panels")])
        self.assertEqual(plan.hit_actions(), {"cancel", "apply"})

    def test_a_cancelled_keys_key_up_in_a_pending_reveal_leaves_nothing(self):
        from angelo_agent import canvas_controls
        state = {"armed": ("welcome_connect", "codex"), "armed_key": "RET", "focus": ("welcome_connect", "codex")}
        original = canvas_controls._pending_reveal
        canvas_controls._pending_reveal = lambda _state: True
        try:
            self.assertIs(canvas_controls.key(event("RET", "RELEASE"), state, lambda: None), False)
        finally:
            canvas_controls._pending_reveal = original
        self.assertNotIn("armed", state)
        self.assertFalse(canvas_focus.swallowing(state, "RET"))

    def test_an_admitted_second_keys_release_on_stale_region_clears_only_that_key(self):
        """Review ag1-0322 S1: a two-key release the native modal admits. SPACE's gesture was cancelled (swallowed)
        and RET armed the control; the region goes stale. The modal's release predicate admits SPACE's key-up;
        releasing it clears SPACE and keeps RET swallowed; releasing RET ends the gesture, and nothing dispatches."""
        from angelo_agent import canvas_controls, chat_key_arming
        key = ("welcome_connect", "codex")
        controller = SimpleNamespace(state={"id": "chat-a"}, pending={}, _closing=False)
        dispatched, redraws = [], []
        state = {"focus": key, "armed": key, "armed_key": "RET", "swallow": {"SPACE"}, "hit_region": (400, 600)}
        stale = SimpleNamespace(width=500, height=600)
        self.assertTrue(canvas_controls.releases(event("SPACE", "RELEASE"), state), "the modal admits SPACE's key-up")
        self.assertIs(chat_key_arming.key(event("SPACE", "RELEASE"), state, lambda: redraws.append(1),
                                          controller, lambda *a: dispatched.append(a), hits_for=stale), False)
        self.assertFalse(canvas_focus.swallowing(state, "SPACE"))
        self.assertTrue(canvas_focus.swallowing(state, "RET"), "the still-held RET stays swallowed")
        self.assertNotIn("armed", state)
        self.assertTrue(canvas_controls.releases(event("RET", "RELEASE"), state), "the modal admits RET's key-up")
        self.assertIs(chat_key_arming.key(event("RET", "RELEASE"), state, lambda: redraws.append(1),
                                          controller, lambda *a: dispatched.append(a), hits_for=stale), False)
        self.assertFalse(canvas_focus.swallowing(state, "RET"))
        self.assertEqual(dispatched, [])

    def test_a_different_activation_keys_release_on_stale_region_keeps_the_held_key_swallowed(self):
        """5a: RET armed a control, the region resized (stale hit_region), and a different activation key (SPACE)
        released while RET is still held: cancel_arm swallows RET and end_swallowed(SPACE) leaves RET swallowed;
        releasing RET itself ends the swallow without activating."""
        from angelo_agent import chat_key_arming
        key = ("welcome_connect", "codex")
        controller = SimpleNamespace(state={"id": "chat-a"}, pending={}, _closing=False)
        dispatched, redraws = [], []
        # Two-key case: RET armed, then SPACE releases on a stale hit_region -> RET stays swallowed.
        state = {"focus": key, "armed": key, "armed_key": "RET", "hit_region": (400, 600)}
        stale = SimpleNamespace(width=500, height=600)
        self.assertIs(chat_key_arming.key(event("SPACE", "RELEASE"), state, lambda: redraws.append(1),
                                          controller, lambda *a: dispatched.append(a), hits_for=stale), False)
        self.assertNotIn("armed", state)
        self.assertTrue(canvas_focus.swallowing(state, "RET"),
                        "releasing SPACE must keep the still-held RET swallowed")
        self.assertFalse(canvas_focus.swallowing(state, "SPACE"))
        self.assertEqual(dispatched, [])
        self.assertEqual(len(redraws), 1)
        # Later release of RET ends its swallowed gesture and leaves nothing behind.
        self.assertIs(chat_key_arming.key(event("RET", "RELEASE"), state, lambda: redraws.append(1),
                                          controller, lambda *a: dispatched.append(a), hits_for=stale), False)
        self.assertFalse(canvas_focus.swallowing(state, "RET"))
        self.assertEqual(dispatched, [])
        # Same-key case: RET armed, then RET itself releases on stale hit_region -> arm dropped and nothing swallowed.
        same = {"focus": key, "armed": key, "armed_key": "RET", "hit_region": (400, 600)}
        self.assertIs(chat_key_arming.key(event("RET", "RELEASE"), same, lambda: None,
                                          controller, lambda *a: dispatched.append(a), hits_for=stale), False)
        self.assertNotIn("armed", same)
        self.assertFalse(canvas_focus.swallowing(same, "RET"))
        self.assertEqual(dispatched, [])


class Pins(unittest.TestCase):
    """Source pins for the paths a host test cannot drive (bpy modals); the Linux GUI proof drives them for real."""

    def source(self, name):
        return (ADDON / name).read_text(encoding="utf-8")

    def test_a_refused_press_and_its_release_are_consumed(self):
        source = self.source("chat_view.py")
        refusal = source.index("if not connect_settle.tracker(state, connect_settle.CHAT).lands(x, y, action=action):")
        following = [line.strip().split("#")[0].strip() for line in source[refusal:].split("\n")[1:3]]
        self.assertEqual(following, ["self.refused_press = True", "return {'RUNNING_MODAL'}"])
        self.assertLess(refusal, source.index("if not approval_arming.press_lands(state, (rect, action, value)):"))
        owner = source.index("""if event.type == 'LEFTMOUSE' and getattr(self, "refused_press", False):""")
        for later in ("if overlay_passes(event, context.window_manager):", "blocking = canvas_blocking(window)",
                      "area, pointer, captured, readonly = routing.target("):   # Before every early return,
            self.assertLess(owner, source.index(later), later)
        self.assertLess(source.index("approval_wait.note_event(event.type"), owner)   # after the event notes.
        self.assertIn("operator.dragging = operator.refused_press = False", self.source("chat_input_routing.py"))
        # Leaving the window ends a refused press's gesture, as a pending click (and a held key's: window_left).
        self.assertIn("routing.window_left(self, areas, _views)", source)
        self.assertIn("operator.refused_press = False", self.source("chat_input_routing.py").split("def window_left(")[1])
        for overlay in ("card_host.py", "intro.py", "connect_hero.py"):   # Every overlay that takes a chat release says so.
            self.assertIn("chat_input_routing.overlay_release(context.window)", self.source(overlay), overlay)
        self.assertIn("if target is not None or refused:", self.source("card_host.py"))
        page = self.source("providers_page_host.py")   # The page's newly tracked actions: their release is its too.
        self.assertIn("state.pressed, state.refused = (target, False) if providers_page_layout.press_lands(", page)
        self.assertIn("if (_sheet is not None or (_menu or {}).get(\"plan\") is not None) and event.type == 'LEFTMOUSE':", page)
        self.assertIn("return {'RUNNING_MODAL'} if pressed or refused else {'PASS_THROUGH'}", page)

    def test_no_arm_ends_without_cancel_arm(self):
        for name in ("chat_key_arming.py", "canvas_controls.py"):
            self.assertNotIn('state.pop("armed", None)', self.source(name), name)

    def test_return_fires_only_what_is_drawn_enabled(self):
        tree = ast.parse(self.source("providers_page_host.py"))
        sheet_event = next(node for node in ast.walk(tree)
                           if isinstance(node, ast.FunctionDef) and node.name == "_sheet_event")
        expected = ("event.type != 'SPACE' and (not (_sheet_keyboard and ui.focus))"
                    " and (not getattr(plan, 'covers', None))"
                    " and (card.default_action in plan.hit_actions())")
        self.assertTrue(any(isinstance(node, ast.If) and ast.unparse(node.test) == expected
                            and any("sheet_default" in ast.unparse(stmt) for stmt in node.body)
                            for node in ast.walk(sheet_event)),
                        "expected _sheet_event default Return branch guarded by covers and hit_actions()")
        host_input = self.source("card_host_input.py")
        self.assertIn("if state.keyboard and ui.focus is not None and ui.focus not in order:", host_input)
        self.assertIn("and default(card) in plan.hit_actions()", host_input)
        self.assertIn('if self.status and self.status[0] in {"info", "success"}:', self.source("providers_sheet.py"))
        modal = next(node for node in ast.walk(tree)
                     if isinstance(node, ast.FunctionDef) and node.name == "modal")
        outside = next((node for node in ast.walk(modal)
                        if isinstance(node, ast.If) and ast.unparse(node.test) == "not over"), None)
        self.assertIsNotNone(outside, "expected 'if not over:' guard in providers_page_host.modal")
        clears_refused = any(
            isinstance(node, ast.If) and isinstance(node.test, ast.BoolOp) and isinstance(node.test.op, ast.Or)
            and {"state.hover", "state.pressed", "getattr(state, 'refused', False)"}
            <= {ast.unparse(v) for v in node.test.values}
            and any(isinstance(stmt, ast.Assign) and "state.refused" in {ast.unparse(t) for t in stmt.targets}
                    and isinstance(stmt.value, ast.Constant) and stmt.value.value in (None, False)
                    for stmt in node.body)   # A real clear (None or False), not a read or a True (ag1-0322 NIT).
            for node in outside.body
        )
        self.assertTrue(clears_refused, "outside the content: a refused press must be cleared")

    def test_nothing_relaxes_the_rule(self):
        """No surface tells the tracker who moved a control: the subset never admits a press the rule refuses."""
        tree = ast.parse(self.source("connect_settle.py"))
        methods = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
        self.assertNotIn("acted", methods)
        self.assertNotIn("note_input", methods)


if __name__ == "__main__":
    unittest.main()
