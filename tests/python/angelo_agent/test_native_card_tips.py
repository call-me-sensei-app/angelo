# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every card control that is only an icon has a tooltip (``card_tips``), without Blender.

2.2.0 issue this pins: Angelo's card kit had no tooltips, so a card's close x and the providers page's edit, menu
and refresh buttons explained nothing on hover (the providers page's ``icon_button`` took a ``tip`` it dropped). The
class: an icon-only control made without a message saying what it does. Covered: icon-only items (``ICON_ONLY``) are
made only by the primitives that register a tip (``Builder.close_button``, ``Page.icon_button``), anywhere in the
add-on; every ``icon_button`` call passes one, and one without is refused; a secret field's eye says Show or Hide;
the plan carries the tips. A tooltip shows once the pointer rested ``TIP_DELAY`` on the control (as Blender's) or at
once for keyboard focus, never for a control without one; a new hover restarts the rest. Each tip is a translatable
message.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import canvas_controls, card_kit as kit, card_tips  # noqa: E402

# The functions allowed to append an icon-only item: each registers the item's tooltip.
PRIMITIVES = {("card_kit_header.py", "close_button"), ("card_kit_header.py", "collapse_button"),
              ("card_kit_header.py", "row_close_button"), ("providers_page_layout.py", "icon_button")}


class FakeView:
    _font = _mono = 0

    def measure(self, text, size, font=None):
        return 0.55 * size * len(text)

    def wrap(self, text, width, size, font=None):
        return [(text, 0)]


def _icon_only_appends(tree):
    """``(function name, kind)`` of every ``*.items.append((KIND, ...))`` whose KIND is icon-only."""
    found = []
    for function in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        for node in ast.walk(function):
            if (isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "append" and node.args
                    and isinstance(node.args[0], ast.Tuple) and node.args[0].elts
                    and isinstance(node.args[0].elts[0], ast.Constant)
                    and node.args[0].elts[0].value in card_tips.ICON_ONLY
                    and getattr(node.func.value, "attr", "") == "items"):
                found.append((function.name, node.args[0].elts[0].value))
    return found


class StructureTests(unittest.TestCase):
    def test_icon_only_items_are_made_only_by_primitives_that_name_them(self):
        stray = []
        for path in sorted(ADDON.glob("*.py")):
            for name, kind in _icon_only_appends(ast.parse(path.read_text(encoding="utf-8"))):
                if (path.name, name) not in PRIMITIVES:
                    stray.append("%s:%s makes a %s" % (path.name, name, kind))
        self.assertEqual(stray, [], "use close_button or icon_button with a tip, or give the new primitive a tip")

    def test_every_icon_button_call_passes_a_tip(self):
        missing = []
        for path in sorted(ADDON.glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "icon_button":
                    if len(node.args) < 6 and not any(k.arg == "tip" for k in node.keywords):
                        missing.append("%s:%d" % (path.name, node.lineno))
        self.assertEqual(missing, [])

    def test_tips_are_translatable(self):
        sources = {path.name: path.read_text(encoding="utf-8") for path in ADDON.glob("*.py")}
        for constant in ("CLOSE", "SHOW", "HIDE"):
            self.assertIn('n_("%s")' % getattr(card_tips, constant), sources["card_tips.py"])
        for name, text in (("providers_page_model.py", "EDIT_TIP = n_("), ("providers_page_model.py", "MORE_TIP = n_("),
                           ("providers_page_team.py", "REFRESH_TIP = n_(")):
            self.assertIn(text, sources[name])


class BuilderTests(unittest.TestCase):
    def test_close_button_says_close_or_more(self):
        b = kit.Builder(FakeView(), 1.0, 400)
        b.close_button("close")
        plan = b.place(10, 300, False, (800, 600))
        self.assertEqual(plan.tips[("close", None)], card_tips.CLOSE)
        b = kit.Builder(FakeView(), 1.0, 400)
        b.close_button("dismiss", tip="Close and keep the look")
        self.assertEqual(b.place(10, 300, False, (800, 600)).tips[("dismiss", None)], "Close and keep the look")

    def test_a_secret_fields_eye_says_what_it_does(self):
        from angelo_agent import ui_kit_field
        for revealed, expected in ((False, card_tips.SHOW), (True, card_tips.HIDE)):
            b = kit.Builder(FakeView(), 1.0, 400)
            b.text_field("key", "openai", ui_kit_field.FieldState(text="sk", secret=True, revealed=revealed))
            self.assertEqual(b.place(0, 300, False, (800, 600)).tips[("reveal", "openai")], expected)
        b = kit.Builder(FakeView(), 1.0, 400)
        b.text_field("name", None, ui_kit_field.FieldState(text="x"))
        self.assertEqual(b.place(0, 300, False, (800, 600)).tips, {})

    def test_an_icon_button_without_a_tip_is_refused(self):
        from angelo_agent import providers_page_layout
        page = providers_page_layout.Page(FakeView(), 1.0, 600, kit.UiState())
        with self.assertRaises(ValueError):
            page.icon_button(0, 0, "pencil", "edit", "id", "")
        page.icon_button(0, 0, "pencil", "edit", "id", "Edit this connection")
        self.assertEqual(page.tips[("edit", "id")], "Edit this connection")


class TimingTests(unittest.TestCase):
    def setUp(self):
        self.plan = kit.Plan(hits=[((10, 10, 30, 30), "close", None), ((50, 10, 80, 30), "ok", None)],
                             tips={("close", None): card_tips.CLOSE})
        self.ui = kit.UiState()

    def test_after_a_rest_as_blenders(self):
        self.ui.hover = ("close", None)
        card_tips.watch(self.ui, 100.0)
        self.assertIsNone(card_tips.due(self.plan, self.ui, 100.0 + canvas_controls.TIP_DELAY - 0.01))
        self.assertEqual(card_tips.due(self.plan, self.ui, 100.0 + canvas_controls.TIP_DELAY),
                         ((10, 10, 30, 30), card_tips.CLOSE))

    def test_a_new_hover_restarts_the_rest(self):
        self.ui.hover = ("ok", None)
        card_tips.watch(self.ui, 100.0)
        self.ui.hover = ("close", None)
        card_tips.watch(self.ui, 105.0)
        self.assertIsNone(card_tips.due(self.plan, self.ui, 105.2))
        card_tips.watch(self.ui, 105.6)   # The same hover: the rest goes on.
        self.assertIsNotNone(card_tips.due(self.plan, self.ui, 105.6))

    def test_keyboard_focus_shows_it_at_once(self):
        self.ui.focus = ("close", None)
        self.assertEqual(card_tips.due(self.plan, self.ui, 0.0), ((10, 10, 30, 30), card_tips.CLOSE))

    def test_a_control_with_words_has_none(self):
        self.ui.hover = ("ok", None)
        card_tips.watch(self.ui, 0.0)
        self.assertIsNone(card_tips.due(self.plan, self.ui, 10.0))

    def test_partially_covered_icon_button_shows_tip_on_every_fragment_and_never_on_worded_namesake(self):
        from angelo_agent import canvas_focus, firstlaunch_controls as fc
        ui = kit.UiState()
        b = fc.Builder(FakeView(), 1.0, 400, ui, padding=20)
        b.heading("Header", 20, width=b.inner - 40)
        b.close_button("cancel")
        b.gap(40)
        b.buttons([("cancel", None, "Cancel", "secondary", True)])
        # Vertical cover slicing the close_button's top-right 28x28 box into left and right fragments.
        close_x = b.width - b.pad - 28
        b.custom(close_x + 11, 0, 6, 80, fc.menu_panel, overlay=True)
        plan = b.place(10, 500, False, (800, 600))
        cancel_hits = [r for r, a, v in plan.hits if (a, v) == ("cancel", None)]
        # 2 fragments of the close x + 1 worded Cancel button.
        self.assertEqual(len(cancel_hits), 3, cancel_hits)
        close_frags = [r for r in cancel_hits if r[1] > 400]
        worded_cancel = next(r for r in cancel_hits if r[1] < 400)
        self.assertEqual(len(close_frags), 2)
        expected_union = canvas_focus.union_rect(close_frags)
        for frag in close_frags:
            ui.hover = ("cancel", None)
            ui.pointer = (frag[0] + frag[2] / 2, frag[1] + frag[3] / 2)
            card_tips.watch(ui, 0.0)
            self.assertEqual(card_tips.due(plan, ui, 10.0), (expected_union, card_tips.CLOSE))
        # Hovering the worded Cancel button sharing ("cancel", None) still shows no icon tip.
        ui.hover = ("cancel", None)
        ui.pointer = (worded_cancel[0] + worded_cancel[2] / 2, worded_cancel[1] + worded_cancel[3] / 2)
        self.assertIsNone(card_tips.due(plan, ui, 10.0))

    def test_duplicate_key_controls_without_explicit_bounds_anchor_to_hovered_control_only(self):
        """SHOULD-3: two separately drawn controls sharing (action, value) without tip_places anchor only to the
        hovered control (or its own occluded fragments), never the union of both separate controls."""
        from angelo_agent import canvas_focus
        rect_a = (10, 10, 28, 28)
        rect_b = (200, 10, 28, 28)
        # Case 1: two unsplit controls sharing one key without tip_places.
        plan = kit.Plan(hits=[(rect_a, "dup", "x"), (rect_b, "dup", "x")], tips={("dup", "x"): "Duplicate"})
        ui = kit.UiState(hover=("dup", "x"))
        ui.pointer = (24, 24)
        card_tips.watch(ui, 0.0)
        self.assertEqual(card_tips.due(plan, ui, 10.0), (rect_a, "Duplicate"))
        ui.pointer = (214, 24)
        self.assertEqual(card_tips.due(plan, ui, 10.0), (rect_b, "Duplicate"))
        # Case 2: control A is split into two fragments by a cover; control B is unsplit elsewhere.
        split_hits = canvas_focus.occlude([(rect_a, "dup", "x"), (rect_b, "dup", "x")], (22, 0, 4, 50))
        a_frags = [h[0] for h in split_hits if h[0][0] < 100]
        self.assertEqual(len(a_frags), 2)
        plan_split = kit.Plan(hits=split_hits, tips={("dup", "x"): "Duplicate"})
        ui.pointer = (a_frags[0][0] + 1, a_frags[0][1] + 5)
        self.assertEqual(card_tips.due(plan_split, ui, 10.0), (canvas_focus.union_rect(a_frags), "Duplicate"))
        ui.pointer = (214, 24)
        self.assertEqual(card_tips.due(plan_split, ui, 10.0), (rect_b, "Duplicate"))

    def test_host_pointer_move_between_same_key_controls_requests_redraw_and_moves_tooltip(self):
        """SHOULD-3: delivering one MOUSEMOVE directly between two separate controls sharing (action, value) through
        card_host and providers_page_host updates hover_hit, requests a redraw, and moves the tooltip cleanly; moving
        between fragments of ONE occluded control does not spuriously redraw or reset the rest timer."""
        import contextlib
        from types import SimpleNamespace
        from unittest import mock
        from angelo_agent import canvas_focus
        from notices_fakes import Notices
        import card_gallery

        rect_a = (10, 10, 28, 28)
        rect_b = (200, 10, 28, 28)
        split_hits = canvas_focus.occlude([(rect_a, "dup", "x"), (rect_b, "dup", "x")], (22, 0, 4, 50))
        a_frags = [h[0] for h in split_hits if h[0][0] < 100]
        self.assertEqual(len(a_frags), 2)
        expected_a = canvas_focus.union_rect(a_frags)

        # 1. card_host pointer-move path directly.
        with Notices() as n:
            host = n.card_host
            wm = n.bpy.context.window_manager
            win = wm.windows[0]
            area = win.screen.areas[0]
            op_h = [None]
            def invoke(_mode):
                op_h[0] = host.ANGELO_OT_card_host()
                return op_h[0].invoke(SimpleNamespace(window=win, window_manager=wm),
                                      SimpleNamespace(type='NONE', value='NOTHING', mouse_x=0, mouse_y=0))
            n.bpy.ops.angelo.card_host = invoke

            class DupCard(kit.BaseCard):
                kind, modal, priority = "dup", True, 50
                def layout(self, view, rw, rh, s, ui):
                    return kit.Plan(card=(0, 0, 400, 200), hits=list(split_hits), tips={("dup", "x"): "Duplicate"})
                def act(self, a, v, h):
                    pass

            host.request(DupCard())
            self.assertTrue(host.pump(lambda: True))
            state = host._active
            state.plan = state.card.layout(None, 1200, 800, 1.0, state.ui)
            ctx = SimpleNamespace(window=win, window_manager=wm)
            move = lambda x, y: SimpleNamespace(type='MOUSEMOVE', value='NOTHING', mouse_x=x, mouse_y=y, mouse_prev_y=y,
                                                shift=False)
            # Move onto fragment 1 of control A -> tooltip appears after TIP_DELAY.
            op_h[0].modal(ctx, move(a_frags[0][0] + 2, a_frags[0][1] + 5))
            card_tips.watch(state.ui, 100.0)
            self.assertEqual(card_tips.due(state.plan, state.ui, 100.0 + canvas_controls.TIP_DELAY),
                             (expected_a, "Duplicate"))
            # Move onto fragment 2 of the SAME control A -> same origin, no spurious redraw or timer reset.
            before_same = area.redraws
            op_h[0].modal(ctx, move(a_frags[1][0] + 2, a_frags[1][1] + 5))
            self.assertEqual(area.redraws, before_same)
            card_tips.watch(state.ui, 100.2)
            self.assertEqual(state.ui.hover_since, 100.0)
            # Deliver ONE pointer move directly to separate control B sharing ("dup", "x"): MUST request redraw!
            # NIT-1: host passes the winning hit to card_tips.track_hover without re-searching plan.hits.
            class CountingHits(list):
                def __init__(self, items):
                    super().__init__(items)
                    self.scans = 0
                def __reversed__(self):
                    self.scans += 1
                    return super().__reversed__()
            state.plan.hits = CountingHits(state.plan.hits)
            before_diff = area.redraws
            op_h[0].modal(ctx, move(214, 24))
            self.assertGreater(area.redraws, before_diff, "moving directly to same-key sibling must request redraw")
            self.assertEqual(state.plan.hits.scans, 1, "host hover move must walk plan.hits once (no repeat search)")
            card_tips.watch(state.ui, 101.0)
            self.assertIsNone(card_tips.due(state.plan, state.ui, 101.0), "old tooltip at A clears on move to B")
            self.assertEqual(card_tips.due(state.plan, state.ui, 101.0 + canvas_controls.TIP_DELAY),
                             (rect_b, "Duplicate"))

        # 2. providers_page_host pointer-move path directly (sheet + page).
        with contextlib.ExitStack() as stack:
            host_mod = card_gallery._blender(stack, "providers_page_host")
            plan = kit.Plan(card=(0, 0, 400, 200), hits=list(split_hits), tips={("dup", "x"): "Duplicate"})
            ui = kit.UiState()
            redraws = [0]
            area = SimpleNamespace(tag_redraw=lambda: redraws.__setitem__(0, redraws[0] + 1))
            win = SimpleNamespace(cursor_set=lambda _c: None, as_pointer=lambda: 1, session_uid=1)
            op = object.__new__(host_mod.ANGELO_OT_providers_page_input)
            ev = SimpleNamespace(type='MOUSEMOVE', value='NOTHING', mouse_x=0, mouse_y=0, mouse_prev_x=0, mouse_prev_y=0)
            with mock.patch.object(host_mod, "_sheet", SimpleNamespace()), \
                    mock.patch.object(host_mod, "_sheet_plan", plan), \
                    mock.patch.object(host_mod, "_sheet_ui", ui), \
                    mock.patch.object(host_mod, "_sheet_keyboard", False):
                op._sheet_event(ev, win, area, a_frags[0][0] + 2, a_frags[0][1] + 5)
                card_tips.watch(ui, 100.0)
                self.assertEqual(card_tips.due(plan, ui, 100.0 + canvas_controls.TIP_DELAY), (expected_a, "Duplicate"))
                before_diff = redraws[0]
                plan.hits = CountingHits(plan.hits)
                op._sheet_event(ev, win, area, 214, 24)
                self.assertGreater(redraws[0], before_diff, "sheet host must request redraw on same-key sibling move")
                self.assertEqual(plan.hits.scans, 1, "sheet hover move must walk plan.hits once")
                card_tips.watch(ui, 101.0)
                self.assertEqual(card_tips.due(plan, ui, 101.0 + canvas_controls.TIP_DELAY), (rect_b, "Duplicate"))

            # Page-level modal path (no open sheet/menu) also tracks hover by hit identity.
            page_ui = kit.UiState()
            page_redraws = [0]
            reg = SimpleNamespace(type='WINDOW', x=0, y=0, width=800, height=600, as_pointer=lambda: 77, session_uid=77)
            p_area = SimpleNamespace(type='PREFERENCES', regions=[reg],
                                     tag_redraw=lambda: page_redraws.__setitem__(0, page_redraws[0] + 1))
            p_win = SimpleNamespace(cursor_set=lambda _c: None, as_pointer=lambda: 1, session_uid=1,
                                    screen=SimpleNamespace(areas=[p_area]))
            op.window = 1
            p_ctx = SimpleNamespace(window=p_win, window_manager=SimpleNamespace(windows=[p_win]))
            mv = lambda x, y: SimpleNamespace(type='MOUSEMOVE', value='NOTHING', mouse_x=x, mouse_y=y,
                                              mouse_prev_x=x, mouse_prev_y=y)
            with mock.patch.object(host_mod, "_sheet", None), \
                    mock.patch.object(host_mod, "_menu", None), \
                    mock.patch.object(host_mod, "_plans", {77: (plan, 200)}), \
                    mock.patch.object(host_mod, "_ui", {77: page_ui}), \
                    mock.patch.object(host_mod.preferences_ui, "is_selected", lambda: True):
                op.modal(p_ctx, mv(a_frags[0][0] + 2, a_frags[0][1] + 5))
                before_page = page_redraws[0]
                op.modal(p_ctx, mv(214, 24))
                self.assertGreater(page_redraws[0], before_page, "page host must request redraw on same-key move")
                card_tips.watch(page_ui, 102.0)
                self.assertEqual(card_tips.due(plan, page_ui, 102.0 + canvas_controls.TIP_DELAY), (rect_b, "Duplicate"))


class PointerRecordTests(unittest.TestCase):
    """Window tooltip r7 follow-up: card_tips.due drops a tip whose icon is not under the pointer only when its host
    records the pointer. The Providers page (and its sheet) record it on every move, as the card host does
    (card_host_input.moved); without it, hovering a connection's worded row showed its pencil's tip."""

    def modal_body(self):
        tree = ast.parse((ADDON / "providers_page_host.py").read_text(encoding="utf-8"))
        return {node.name: ast.get_source_segment((ADDON / "providers_page_host.py").read_text(encoding="utf-8"), node)
                for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}

    def test_the_page_and_its_sheet_record_the_pointer_before_the_hover(self):
        bodies = self.modal_body()
        page, sheet = bodies["modal"], bodies["_sheet_event"]
        self.assertLess(page.index("state.pointer = (x, y)"), page.index("state.hover = target"))
        self.assertIn("state.pointer = None", page[:page.index("x, y = canvas_rtl.pointer_x")])
        self.assertLess(sheet.index("ui.pointer = (x, y)"), sheet.index("ui.hover = target"))
        self.assertIn("card_tips.hover_key(plan, state", page)
        self.assertIn("card_tips.hover_key(plan, ui", sheet)
        source = (ADDON / "providers_page_host.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        top_imports = {alias.asname or alias.name for node in tree.body
                       if isinstance(node, ast.ImportFrom) for alias in node.names}
        self.assertIn("card_tips", top_imports,
                      "providers_page_host must bind card_tips at module level for modal() and _sheet_event()")
        card_host = (ADDON / "card_host.py").read_text(encoding="utf-8")
        self.assertIn("card_tips.hover_key(plan, ui", card_host)

    def test_a_recorded_pointer_on_another_control_with_the_action_drops_the_tip(self):
        from types import SimpleNamespace
        plan = SimpleNamespace(card=(0, 0, 200, 200))
        plan.hits = [((10, 10, 30, 30), "edit", "a"), ((50, 10, 100, 30), "edit", "a")]
        plan.tips, plan.tip_places = {("edit", "a"): card_tips.CLOSE}, {("edit", "a"): (10, 30, 30)}
        ui = kit.UiState()
        ui.focus, ui.hover, ui.hover_since, ui.pointer = None, ("edit", "a"), 0.0, (100, 20)
        self.assertIsNone(card_tips.due(plan, ui, 10.0), "the pointer rests on the worded control, not the pencil")
        ui.pointer = (20, 20)
        self.assertIsNotNone(card_tips.due(plan, ui, 10.0))

    def _providers_missing_key_plan(self, width=760):
        from angelo_agent import providers_page_layout, providers_page_model
        row = {
            "name": "Tooltip fixture", "tile": "A", "dot": None,
            "lines": ["Anthropic"], "facts": [],
            "fix": ("Replace key\u2026", "edit", "c1"),
            "icons": [("pencil", "edit", "c1", providers_page_model.EDIT_TIP)],
        }
        model = {
            "hero": {"title": "AI Providers", "purpose": ""},
            "sections": [{"id": "mine", "title": "Connections", "rows": [row]}],
        }
        return providers_page_layout.layout(FakeView(), model, width, 600.0, 1.0, kit.UiState())

    def test_providers_plan_places_the_pencil_apart_from_replace_key(self):
        for width in (760, 111):
            with self.subTest(width=width):
                plan = self._providers_missing_key_plan(width=width)
                key = ("edit", "c1")
                hits = [rect for rect, action, value in plan.hits if (action, value) == key]
                self.assertEqual(len(hits), 2, "missing-key row emits both Replace key and the pencil")
                self.assertIn(key, plan.tip_places)
                placed = [rect for rect in hits if card_tips._at(rect, plan, key)]
                self.assertEqual(len(placed), 1, "tip_places must select only the pencil")
                pencil = placed[0]
                worded = next(rect for rect in hits if rect != pencil)
                self.assertAlmostEqual(pencil[2], 30.0)
                self.assertAlmostEqual(pencil[3], 30.0)
                self.assertGreater(worded[2], pencil[2])
                ui = kit.UiState(hover=key, hover_since=0.0)
                ui.pointer = (worded[0] + worded[2] / 2, worded[1] + worded[3] / 2)
                self.assertIsNone(card_tips.due(plan, ui, 10.0), "Replace key must show no tooltip")
                ui.pointer = (pencil[0] + pencil[2] / 2, pencil[1] + pencil[3] / 2)
                self.assertEqual(card_tips.due(plan, ui, 10.0)[0], pencil)

    def test_moving_directly_between_shared_action_controls_restarts_and_clears_hover(self):
        plan = self._providers_missing_key_plan()
        key = ("edit", "c1")
        hits = [rect for rect, action, value in plan.hits if (action, value) == key]
        pencil = next(rect for rect in hits if card_tips._at(rect, plan, key))
        worded = next(rect for rect in hits if rect != pencil)
        on_worded = (worded[0] + worded[2] / 2, worded[1] + worded[3] / 2)
        on_pencil = (pencil[0] + pencil[2] / 2, pencil[1] + pencil[3] / 2)
        ui = kit.UiState()
        scheduled = []

        # Rest on Replace key first.
        was = card_tips.hover_key(plan, ui)
        ui.pointer = on_worded
        self.assertNotEqual(card_tips.hover_key(plan, ui, key), was)
        ui.hover = key
        card_tips.watch(ui, 100.0, lambda: scheduled.append("w"), plan=plan)
        self.assertIsNone(card_tips.due(plan, ui, 110.0))

        # One move straight from Replace key onto the pencil: same action key, different control.
        was = card_tips.hover_key(plan, ui)
        ui.pointer = on_pencil
        self.assertNotEqual(card_tips.hover_key(plan, ui, key), was, "modal must tag redraw on control switch")
        with mock.patch.object(canvas_controls, "_redraw_later",
                               side_effect=lambda delay, cb: scheduled.append(delay)):
            card_tips.watch(ui, 110.0, lambda: None, plan=plan)
        self.assertEqual(len(scheduled), 1, "entering the pencil must schedule its delayed redraw")
        self.assertIsNone(card_tips.due(plan, ui, 110.0 + canvas_controls.TIP_DELAY - 0.01),
                          "must not reuse stale rest time from Replace key")
        self.assertEqual(card_tips.due(plan, ui, 110.0 + canvas_controls.TIP_DELAY)[0], pencil)

        # A small nudge inside the pencil keeps the same hover without restarting.
        was = card_tips.hover_key(plan, ui)
        ui.pointer = (on_pencil[0] + 1, on_pencil[1])
        self.assertEqual(card_tips.hover_key(plan, ui, key), was)
        card_tips.watch(ui, 111.0, lambda: None, plan=plan)
        self.assertEqual(card_tips.due(plan, ui, 111.0)[0], pencil)

        # One move straight from the pencil back to Replace key clears the tip and resets the timer.
        was = card_tips.hover_key(plan, ui)
        ui.pointer = on_worded
        self.assertNotEqual(card_tips.hover_key(plan, ui, key), was, "leaving the pencil for Replace key must redraw")
        card_tips.watch(ui, 112.0, lambda: None, plan=plan)
        self.assertIsNone(card_tips.due(plan, ui, 120.0))

        # Returning to the pencil requires a fresh delay.
        ui.pointer = on_pencil
        card_tips.watch(ui, 120.0, lambda: None, plan=plan)
        self.assertIsNone(card_tips.due(plan, ui, 120.0 + canvas_controls.TIP_DELAY - 0.01))
        self.assertEqual(card_tips.due(plan, ui, 120.0 + canvas_controls.TIP_DELAY)[0], pencil)


if __name__ == "__main__":
    unittest.main()
