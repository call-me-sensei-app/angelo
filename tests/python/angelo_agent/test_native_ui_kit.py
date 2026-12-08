# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure logic of the shared UI kit (``ui_kit*``) on a fake view: state, layout maths, hits, masking, keys.

No Blender here: the fake view measures text at a fixed width per character. The real pixels of every component
in every state are checked by the GUI gallery (``test_blender_ui_kit_gallery``).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from test_native_notice_cards import FakeView  # noqa: E402
from angelo_agent import card_kit as kit, ui_kit, ui_kit_status as status  # noqa: E402


def inside(outer, inner):
    return (outer[0] - 0.01 <= inner[0] and inner[0] + inner[2] <= outer[0] + outer[2] + 0.01
            and outer[1] - 0.01 <= inner[1] and inner[1] + inner[3] <= outer[1] + outer[3] + 0.01)


class StateTests(unittest.TestCase):
    def test_state_for_reads_every_host_shape(self):
        for ui in (kit.UiState(hover=("a", 1), pressed=("a", 1), focus=("a", 1)),
                   {"hover": ("a", 1), "pressed": ("a", 1), "focus": ("a", 1)}, ui_kit.Ui(("a", 1), ("a", 1), ("a", 1))):
            self.assertEqual(ui_kit.state_for(ui, "a", 1)[:4], (True, True, True, True))
            self.assertEqual(ui_kit.state_for(ui, "a", 2)[:4], (False, False, False, True))
            self.assertEqual(ui_kit.state_for(ui, "a", 1, enabled=False)[:4], (False, False, False, False))

    def test_pressed_shows_only_while_the_pointer_stays_on_it(self):
        ui = kit.UiState(hover=("b", None), pressed=("a", None))
        self.assertFalse(ui_kit.state_for(ui, "a").pressed)
        self.assertEqual(ui_kit.state_for(None, "a"), ui_kit.REST)


class CanvasTests(unittest.TestCase):
    def test_register_hits_marks_kit_controls_for_canvas_controls(self):
        from angelo_agent import canvas_controls
        state = {"hover": ("toggle", "a")}
        ui_kit.register_hits(state, [((0, 0, 10, 10), "toggle", "a")])
        self.assertEqual(state["hits"], [((0, 0, 10, 10), "toggle", "a")])
        self.assertEqual(state["hit_style"][("toggle", "a")], "kit")
        self.assertTrue(ui_kit.state_for(state, "toggle", "a").hover)
        self.assertEqual(canvas_controls.focus_order(state["hits"]), [("toggle", "a")])


class ClipTests(unittest.TestCase):
    def test_clip_stays_inside_the_callers_scissor_and_restores_it(self):
        import sys
        import types
        # The caller clips through the very helper ui_kit.clip calls: a fresh import can be another copy of the module
        # (one an earlier file's sys.modules patch left behind in a full run), whose clip ui_kit never sees (R12 host
        # red, shard 3: ui_kit's clip read only the viewport). In the product there is one helper.
        scissor_rect = ui_kit.scissor_rect
        calls, held = [], {"rect": (0, 0, 800, 600)}
        state = types.SimpleNamespace(
            color_mask_set=lambda *m: None, viewport_get=lambda: (0, 0, 800, 600), depth_mask_get=lambda: True, depth_mask_set=lambda value: None,
            scissor_get=lambda: held["rect"],
            scissor_set=lambda *rect: (calls.append(("set", rect)), held.__setitem__("rect", rect)),
            scissor_test_set=lambda on: calls.append(("test", on)))
        fake = types.ModuleType("gpu")
        fake.state = state
        saved = sys.modules.get("gpu")
        sys.modules["gpu"] = fake
        try:
            with scissor_rect.host(), scissor_rect.clip(100, 100, 200, 200):   # The caller's own clip.
                del calls[:]
                with ui_kit.clip(50, 150, 400, 100):
                    calls.append("draw")
                inner = list(calls)   # Read while the caller's clip is still open (r2: its close adds its own).
        finally:
            if saved is None:
                sys.modules.pop("gpu")
            else:
                sys.modules["gpu"] = saved
        self.assertEqual(inner, [("test", True), ("set", (100, 150, 200, 100)), "draw",
                                 ("test", True), ("set", (100, 100, 200, 200))])
        self.assertNotIn(("test", False), inner)   # Never unclips the caller.


class StatusTests(unittest.TestCase):
    view = FakeView()

    def test_every_chip_kind_has_a_label_and_a_pill_size(self):
        for kind in status.CHIP_KINDS:
            w, h = status.chip_size(self.view, kind, 1.0)
            self.assertGreater(w, 40)
            self.assertEqual(h, 22)
        self.assertGreater(status.chip_size(self.view, "done", 2.0)[0], status.chip_size(self.view, "done", 1.0)[0] * 1.9)

    def test_notice_grows_with_text_and_details_and_keeps_hits_inside(self):
        short, _ = status.notice(self.view, 10, 500, 420, 1.0, draw=False, kind="warn", title="Sign in again")
        long_, hits = status.notice(self.view, 10, 500, 420, 1.0, draw=False, kind="error", title="Could not connect",
                                    body="The provider did not answer. " * 6,
                                    actions=[("retry", None, "Try again", "primary"), ("help", None, "Help", "ghost")],
                                    details="NET-3 timeout after 30 s", details_action="details")
        self.assertGreater(long_, short)
        rect = (10, 500 - long_, 420, long_)
        self.assertEqual([hit[1] for hit in hits], ["retry", "help", "details"])
        for hit in hits:
            self.assertTrue(inside(rect, hit[0]), hit)
        expanded, _ = status.notice(self.view, 10, 500, 420, 1.0, draw=False, kind="error", title="Could not connect",
                                    details="NET-3 timeout after 30 s", details_action="details", expanded=True)
        collapsed, _ = status.notice(self.view, 10, 500, 420, 1.0, draw=False, kind="error", title="Could not connect",
                                     details="NET-3 timeout after 30 s", details_action="details")
        self.assertGreater(expanded, collapsed)

    def test_details_hit_carries_the_notice_key(self):
        _, hits = status.notice(self.view, 0, 400, 400, 1.0, draw=False, kind="error", title="Failed",
                                details="trace", details_action="details", details_value="job-7")
        self.assertEqual(hits[-1][1:], ("details", "job-7"))

    def test_draw_functions_blend_their_own_shapes(self):
        calls = []

        class Recorder(FakeView):
            def shape(self, *args, **kwargs):
                calls.append("shape")

        wrapped = ui_kit.blended(Recorder())
        self.assertIs(ui_kit.blended(wrapped), wrapped)
        self.assertEqual(wrapped._font, 1)
        self.assertTrue(hasattr(wrapped, "measure"))
        for module, names in ((status, ("draw_chip", "notice", "draw_code_block")),):
            for name in names:
                self.assertTrue(hasattr(getattr(module, name), "__wrapped__"), name)

    def test_notice_buttons_wrap_in_a_narrow_notice(self):
        actions = [("a%d" % i, None, "Action number %d" % i, "secondary") for i in range(4)]
        height, hits = status.notice(self.view, 0, 400, 220, 1.0, draw=False, title="Narrow", actions=actions)
        rect = (0, 400 - height, 220, height)
        self.assertGreater(len({hit[0][1] for hit in hits}), 1)
        for hit in hits:
            self.assertTrue(inside(rect, hit[0]), hit)

    def test_a_closable_notice_keeps_its_close_inside_and_its_title_clear_of_it(self):
        title = "Each chat now keeps its own files and a title long enough to wrap"
        for width, scale in ((420, 1.0), (220, 1.0), (420, 2.0)):
            height, hits = status.notice(self.view, 0, 400, width, scale, draw=False, title=title, body="One line.",
                                         actions=[("open", None, "Open Earlier Files", "secondary")],
                                         close=("close", None))
            rect = (0, 400 - height, width, height)
            close = next(hit[0] for hit in hits if hit[1] == "close")
            self.assertTrue(inside(rect, close), (width, scale, close))
            self.assertTrue(all(inside(rect, hit[0]) for hit in hits))
            plain, _ = status.notice(self.view, 0, 400, width, scale, draw=False, title=title, body="One line.",
                                     actions=[("open", None, "Open Earlier Files", "secondary")])
            self.assertGreaterEqual(height, plain)   # The title wraps clear of the x, never under it.
            opened = next(hit[0] for hit in hits if hit[1] == "open")
            self.assertLess(opened[1] + opened[3], close[1])   # The button row is below the x.
            # Its hit target: at least 24 x 24 at UI scale 1 (WCAG 2.5.8's minimum; the break-it of 20b6e6f205f,
            # NIT-7), growing with the scale.
            self.assertGreaterEqual(min(close[2], close[3]), 24 * scale)

    def test_code_block_height_and_copy_hit(self):
        code = "import bpy\nbpy.ops.mesh.primitive_cube_add(size=2)\nprint('done')"
        bare = status.code_block_height(self.view, code, 1.0, header=False)
        framed = status.code_block_height(self.view, code, 1.0, header=True)
        self.assertGreater(framed, bare)
        rect = (20, 100, 300, framed)
        hits = status.code_block_hits(rect, 1.0, "copy", 7, self.view)
        self.assertEqual(hits[0][1:], ("copy", 7))
        self.assertTrue(inside(rect, hits[0][0]))
        self.assertGreater(hits[0][0][0] + hits[0][0][2], rect[0] + rect[2] * 0.8)   # At the end of the header.
        self.assertEqual(status.code_block_hits(rect, 1.0), [])


class FieldTests(unittest.TestCase):
    def test_typing_editing_and_caret(self):
        from angelo_agent.ui_kit_field import FieldState, field_key
        fs = FieldState(editing=True)
        for ch in "cubes":
            self.assertEqual(field_key(fs, ch.upper(), ch), "changed")
        self.assertEqual(field_key(fs, 'BACK_SPACE'), "changed")
        self.assertEqual(fs.text, "cube")
        self.assertEqual(field_key(fs, 'HOME'), "moved")
        field_key(fs, 'A', "a")
        self.assertEqual((fs.text, fs.caret()), ("acube", 1))
        field_key(fs, 'DEL')
        self.assertEqual(fs.text, "aube")
        self.assertIsNone(field_key(fs, 'TAB'))
        self.assertIsNone(field_key(fs, 'A', "a", command=True))
        self.assertEqual(field_key(fs, 'RET'), "submit")
        self.assertFalse(fs.editing)

    def test_mask_reveal_and_paste(self):
        from angelo_agent.ui_kit_field import FieldState, field_key, masked
        fs = FieldState(text="sk-123", secret=True, editing=True)
        self.assertEqual(masked(fs), "\u2022" * 6)
        fs.revealed = True
        self.assertEqual(masked(fs), "sk-123")
        self.assertEqual(field_key(fs, 'V', "v", command=True, clipboard=lambda: "45\n6"), "changed")
        self.assertEqual(fs.text, "sk-123456")
        fs.error = "Wrong key"
        field_key(fs, 'BACK_SPACE')
        self.assertEqual(fs.error, "")
        self.assertEqual(masked(FieldState(text="plain")), "plain")

    def test_secret_field_buttons_sit_inside_the_field_and_win(self):
        from angelo_agent.ui_kit_field import field_height, field_hits
        rect = (10, 10, 300, field_height(1.0))
        hits = field_hits(rect, 1.0, "field", "k", secret=True)
        self.assertEqual([hit[1] for hit in hits], ["paste", "reveal", "field"])
        for hit in hits[:2]:
            self.assertTrue(inside(hits[2][0], hit[0]))
        self.assertGreater(field_height(1.0, "error"), field_height(1.0))


class SelectTests(unittest.TestCase):
    def test_keyboard_navigation(self):
        from angelo_agent.ui_kit_select import select_key
        options = [("a", "A"), ("b", "B"), ("c", "C")]
        self.assertEqual(select_key(options, None, 'DOWN_ARROW'), ("a", None, False))
        self.assertEqual(select_key(options, "c", 'DOWN_ARROW'), ("a", None, False))
        self.assertEqual(select_key(options, "a", 'UP_ARROW'), ("c", None, False))
        self.assertEqual(select_key(options, "b", 'END'), ("c", None, False))
        self.assertEqual(select_key(options, "b", 'RET'), ("b", "b", True))
        self.assertEqual(select_key(options, "b", 'ESC'), ("b", None, True))

    def test_popover_opens_below_and_flips_above_at_the_bottom(self):
        from angelo_agent.ui_kit_select import popover_rects
        panel, rows = popover_rects((100, 500, 200, 36), 3, 1.0)
        self.assertLess(panel[1] + panel[3], 500)
        self.assertEqual(len(rows), 3)
        self.assertGreater(rows[0][1], rows[1][1])   # First option on top.
        flipped, _ = popover_rects((100, 20, 200, 36), 3, 1.0, region_h=800)
        self.assertGreater(flipped[1], 56)
        kept, _ = popover_rects((100, 20, 200, 36), 3, 1.0, flip=False)
        self.assertLess(kept[1], 20)

    def test_select_key_page_home_end_and_selected_fallback(self):
        from angelo_agent.ui_kit_select import select_key
        options = [("o%02d" % i, "Option %d" % i) for i in range(20)]
        # With highlighted=None and selected given, arrows/pages step from selected.
        self.assertEqual(select_key(options, None, 'DOWN_ARROW', page=5, selected="o10"), ("o11", None, False))
        self.assertEqual(select_key(options, None, 'UP_ARROW', page=5, selected="o10"), ("o09", None, False))
        self.assertEqual(select_key(options, "o02", 'PAGE_DOWN', page=5), ("o07", None, False))
        self.assertEqual(select_key(options, "o18", 'PAGE_DOWN', page=5), ("o19", None, False))   # Clamped at end.
        self.assertEqual(select_key(options, "o03", 'PAGE_UP', page=5), ("o00", None, False))     # Clamped at start.
        self.assertEqual(select_key(options, "o10", 'HOME', page=5), ("o00", None, False))
        self.assertEqual(select_key(options, "o10", 'END', page=5), ("o19", None, False))
        self.assertEqual(select_key(options, None, 'RET', selected="o04"), ("o04", "o04", True))
        self.assertEqual(select_key(options, "o04", 'TAB'), ("o04", None, True))
        self.assertEqual(select_key([], None, 'ESC'), (None, None, True))

    def test_popover_clamps_first_and_draws_scrollbar_after_rows(self):
        from angelo_agent import ui_tokens as tk
        from angelo_agent.ui_kit_select import draw_popover, popover_hits, popover_rects
        options = [("o%02d" % i, "Very Long Option Label Number %d" % i) for i in range(30)]
        anchor = (40, 120, 180, 36)
        panel, rows = popover_rects(anchor, len(options), 1.0, region_h=240)
        self.assertGreaterEqual(panel[1], 4 - 1e-6)
        self.assertLessEqual(panel[1] + panel[3], 240 - 4 + 1e-6)
        self.assertLess(len(rows), len(options))
        # Out-of-range first indices are clamped cleanly in both hits and drawing.
        neg = popover_hits(anchor, options, 1.0, "pick", region_h=240, first=-50)
        self.assertEqual(neg[0][2], "o00")
        past = popover_hits(anchor, options, 1.0, "pick", region_h=240, first=999)
        self.assertEqual(past[-1][2], "o29")

        shapes = []

        class RecordingView(FakeView):
            def shape(self, x, y, w, h, color, radius=0):
                shapes.append((color, (x, y, w, h)))

            def text(self, *args, **kwargs):
                pass

        import unittest.mock as mock
        from angelo_agent import ui_kit, ui_kit_select
        with mock.patch.object(ui_kit, "outline", lambda *a, **k: None), \
                mock.patch.object(ui_kit, "check", lambda *a, **k: None), \
                mock.patch.object(ui_kit_select, "text_middle", lambda *a, **k: None), \
                mock.patch.object(ui_kit, "blended", lambda v: v):
            draw_popover.__wrapped__(RecordingView(), anchor, 1.0, options=options, selected="o29",
                                     highlighted="o28", action="pick", region_h=240, first=999)
        colors = [c for c, _r in shapes]
        row_hl = next(i for i, c in enumerate(colors) if c == (1, 1, 1, 0.055))
        track_i = colors.index(tk.SCROLL_TRACK)
        thumb_i = colors.index(tk.SCROLL_THUMB)
        self.assertLess(row_hl, track_i, "scrollbar must paint after row highlight")
        self.assertLess(track_i, thumb_i)
        # Highlighted row stays clear of the scrollbar track.
        self.assertLessEqual(shapes[row_hl][1][0] + shapes[row_hl][1][2], shapes[track_i][1][0] + 0.5)

    def test_clicking_scrollbar_track_is_inert_and_shared_row_geometry_keeps_hits_clear(self):
        """MUST-5: option hits share row geometry with drawing so clicking the scrollbar track/thumb hits nothing."""
        from angelo_agent.ui_kit_select import popover_hits, popover_rects
        options = [("o%02d" % i, "Option %d" % i) for i in range(30)]
        for scale in (1.0, 2.0):
            with self.subTest(scale=scale):
                b = kit.Builder(FakeView(), scale, 220 * scale, kit.UiState())
                b.select("open", None, options, "o00", open=True, option_action="pick")
                plan = b.place(20 * scale, 280 * scale, False, (500 * scale, 300 * scale))
                panel = plan.open_select["panel"]
                track_x = panel[0] + panel[2] - 6 * scale
                opt_hits = [(r, a, v) for r, a, v in plan.hits if a == "pick"]
                self.assertTrue(opt_hits)
                for rect, _a, _v in opt_hits:
                    self.assertLessEqual(rect[0] + rect[2], track_x, "option hit must not overlap scrollbar track")
                    # Clicking inside the row left of the gutter hits the option.
                    self.assertEqual(kit.hit_test(plan, rect[0] + rect[2] / 2, rect[1] + rect[3] / 2)[0], "pick")
                    # Clicking directly on the scrollbar track/thumb beside the row hits None (inert).
                    self.assertIsNone(kit.hit_test(plan, track_x + 1.5 * scale, rect[1] + rect[3] / 2))

    def test_hover_and_keyboard_highlight_stay_in_sync_and_offscreen_choice_scrolls_first(self):
        """MUST-4: hovering row 3 then pressing Down updates visual highlight to row 4 and commits row 4;
        an offscreen wheeled keyboard choice scrolls back into view on first Return and commits on second."""
        import unittest.mock as mock
        from types import SimpleNamespace
        from angelo_agent import ui_kit, ui_kit_select
        options = [("w%02d" % i, "World %02d" % i) for i in range(30)]
        ui = kit.UiState()
        b = kit.Builder(FakeView(), 1.0, 260, ui)
        b.select("open", None, options, "w00", open=True, option_action="world")
        plan = b.place(20, 280, False, (600, 300))

        # Hover row 3 (w02) while w00 is selected, then press Down without moving mouse.
        ui.hover = ("world", "w02")
        ui.pointer = (100.0, 150.0)
        acted = []
        ev = lambda kind: SimpleNamespace(type=kind, value='PRESS', is_repeat=False)
        self.assertTrue(kit.popover_key(plan, ui, ev('DOWN_ARROW'), lambda a, v: acted.append((a, v))))
        self.assertIsNone(ui.hover, "keyboard navigation clears stale option hover")
        self.assertEqual(ui.list_highlights[plan.open_select["key"]], "w03")

        # Draw after Down: ONLY row 4 (w03) is visually highlighted (never row 3).
        lit_rows = []
        _, drawn_rows = ui_kit_select.popover_rects(
            next(op[2] for op in plan.ops if op[0] == "kit" and op[1] == "select_popover"),
            len(options), 1.0, 300)

        class RecordingView(FakeView):
            def shape(self, x, y, w, h, color, radius=0):
                if color == (1, 1, 1, 0.055):
                    lit_rows.append((x, y, w, h))

        anchor = next(op[2] for op in plan.ops if op[0] == "kit" and op[1] == "select_popover")
        with mock.patch.object(ui_kit, "outline", lambda *a, **k: None), \
                mock.patch.object(ui_kit, "check", lambda *a, **k: None), \
                mock.patch.object(ui_kit_select, "text_middle", lambda *a, **k: None), \
                mock.patch.object(ui_kit, "blended", lambda v: v):
            ui_kit_select.draw_popover.__wrapped__(
                RecordingView(), anchor, 1.0, ui=ui, options=options, selected="w00",
                highlighted=plan.open_select["highlighted"], action="world", region_h=300, first=0)
        self.assertEqual(lit_rows, [drawn_rows[3]], "only row 4 (w03) should be highlighted on screen")

        # Return commits the exact same row (w03) that is highlighted on screen.
        self.assertTrue(kit.popover_key(plan, ui, ev('RET'), lambda a, v: acted.append((a, v))))
        self.assertEqual(acted, [("world", "w03")])

        # Offscreen wheeled choice: jump to END (w29), wheel back to top, first Return scrolls w29 into view only.
        acted.clear()
        ui = kit.UiState()
        b = kit.Builder(FakeView(), 1.0, 260, ui)
        b.select("open", None, options, "w00", open=True, option_action="world")
        plan = b.place(20, 280, False, (600, 300))
        self.assertTrue(kit.popover_key(plan, ui, ev('END'), lambda a, v: acted.append((a, v))))
        key_name = plan.open_select["key"]
        ui.scroll[key_name] = 0.0   # Wheeled back to the top; w29 is now offscreen!
        self.assertTrue(kit.popover_key(plan, ui, ev('RET'), lambda a, v: acted.append((a, v))))
        self.assertEqual(acted, [], "offscreen choice must scroll into view instead of committing blind")
        self.assertIsNotNone(plan.open_select, "picker stays open until the brought-back choice is drawn and confirmed")
        self.assertGreater(ui.scroll[key_name], 0.0)
        # MUST-3: before redraw, neither a repeat nor a second Return may commit an unpainted row.
        self.assertTrue(kit.popover_key(plan, ui, SimpleNamespace(type='RET', value='PRESS', is_repeat=True),
                                        lambda a, v: acted.append((a, v))))
        self.assertTrue(kit.popover_key(plan, ui, ev('RET'), lambda a, v: acted.append((a, v))))
        self.assertEqual(acted, [], "unpainted row must not commit before redraw")
        # Redraw so w29 is now painted in the frame.
        b2 = kit.Builder(FakeView(), 1.0, 260, ui)
        b2.select("open", None, options, "w00", open=True, option_action="world")
        plan2 = b2.place(20, 280, False, (600, 300))
        # Repeat of the reveal Return press AFTER redraw still must not commit.
        self.assertTrue(kit.popover_key(plan2, ui, SimpleNamespace(type='RET', value='PRESS', is_repeat=True),
                                        lambda a, v: acted.append((a, v))))
        self.assertEqual(acted, [], "repeat of reveal Return must not commit even after redraw")
        # Release + fresh Return after redraw commits w29.
        self.assertTrue(kit.popover_key(plan2, ui, SimpleNamespace(type='RET', value='RELEASE', is_repeat=False),
                                        lambda a, v: acted.append((a, v))))
        self.assertTrue(kit.popover_key(plan2, ui, ev('RET'), lambda a, v: acted.append((a, v))))
        self.assertEqual(acted, [("world", "w29")])

    def test_popover_key_discards_unrelated_keys_without_scanning_options(self):
        """NIT-1: typing/Backspace/Delete/paste returns True immediately without calling select_key."""
        import unittest.mock as mock
        from types import SimpleNamespace
        from angelo_agent import ui_kit_select
        ui = kit.UiState()
        plan = kit.Plan()
        plan.open_select = {"key": "list:x", "open_action": "open", "open_value": None, "option_action": "x",
                            "options": [("o%d" % i, "Opt %d" % i) for i in range(500)], "selected": "o0",
                            "highlighted": None, "shown": 10, "first": 0, "row_h": 30.0, "panel": (0, 0, 200, 300)}
        with mock.patch.object(ui_kit_select, "select_key", side_effect=AssertionError("must not scan options")):
            for kind in ('A', 'ONE', 'BACK_SPACE', 'DEL', 'V', 'LEFT_ARROW', 'RIGHT_ARROW'):
                self.assertTrue(kit.popover_key(plan, ui, SimpleNamespace(type=kind, value='PRESS'), lambda *_: None))

    def test_navigation_scans_long_option_list_at_most_once_per_keypress(self):
        """NIT-1: Home/End and repeated activations perform 0 scans, stale highlight fallback resolves in 1 traversal,
        and every navigation keypress scans at most once while asserting the exact resulting highlight."""
        from types import SimpleNamespace

        class CountingOptions(tuple):
            def __new__(cls, items):
                obj = super().__new__(cls, items)
                obj.scans = 0
                return obj

            def __iter__(self):
                self.scans += 1
                return super().__iter__()

        options = CountingOptions([("o%03d" % i, "Opt %03d" % i) for i in range(400)])
        ui = kit.UiState()
        plan = kit.Plan()
        plan.open_select = {"key": "list:x", "open_action": "open", "open_value": None, "option_action": "x",
                            "options": options, "selected": "o250", "highlighted": "o200", "shown": 8, "first": 195,
                            "row_h": 32.0, "panel": (0, 0, 200, 264)}
        for kind, expected, max_scans in (
            ('DOWN_ARROW', "o201", 1),
            ('DOWN_ARROW', "o202", 1),
            ('UP_ARROW', "o201", 1),
            ('PAGE_DOWN', "o209", 1),
            ('PAGE_UP', "o201", 1),
            ('HOME', "o000", 0),
            ('END', "o399", 0),
        ):
            options.scans = 0
            self.assertTrue(kit.popover_key(plan, ui, SimpleNamespace(type=kind, value='PRESS', is_repeat=False),
                                            lambda *_: None))
            self.assertEqual(plan.open_select["highlighted"], expected, kind)
            self.assertEqual(ui.list_highlights["list:x"], expected, kind)
            self.assertLessEqual(options.scans, max_scans, f"{kind} scanned options {options.scans} times")

        # Repeated activation (RET / SPACE) is discarded before scanning options.
        acted = []
        for kind in ('RET', 'SPACE'):
            options.scans = 0
            self.assertTrue(kit.popover_key(plan, ui, SimpleNamespace(type=kind, value='PRESS', is_repeat=True),
                                            lambda a, v: acted.append((a, v))))
            self.assertEqual(options.scans, 0, f"repeated {kind} must not scan options")
            self.assertEqual(acted, [])
            self.assertEqual(plan.open_select["highlighted"], "o399")

        # Stale highlight falls back to selected in a single traversal (1 scan, never 2).
        ui.list_highlights["list:x"] = "deleted_opt"
        plan.open_select["highlighted"] = "deleted_opt"
        options.scans = 0
        self.assertTrue(kit.popover_key(plan, ui, SimpleNamespace(type='DOWN_ARROW', value='PRESS', is_repeat=False),
                                        lambda *_: None))
        self.assertEqual(options.scans, 1, "stale highlight fallback must scan options once")
        self.assertEqual(plan.open_select["highlighted"], "o251")
        self.assertEqual(ui.list_highlights["list:x"], "o251")

    def test_popover_fits_within_unobscured_viewport_bounds_for_rows_and_flip(self):
        """MUST-3: popover_rects/hits/rows_shown stay strictly inside unobscured viewport bounds (e.g. above an
        overlapping asset shelf and below headers), flipping short lists above the anchor when below enters the shelf."""
        from angelo_agent.ui_kit_select import popover_hits, popover_rects, rows_shown
        options = [("w%02d" % i, "World %02d" % i) for i in range(40)]
        bounds = (120.0, 694.0)
        shown = rows_shown(len(options), 1.0, 720, bounds=bounds)
        self.assertGreater(shown, 0)
        self.assertLess(shown, rows_shown(len(options), 1.0, 720))
        panel, rows = popover_rects((100, 260, 240, 36), len(options), 1.0, region_h=720, bounds=bounds)
        self.assertGreaterEqual(panel[1], bounds[0])
        self.assertLessEqual(panel[1] + panel[3], bounds[1])
        self.assertEqual(len(rows), shown)
        for r in rows:
            self.assertGreaterEqual(r[1], bounds[0])
            self.assertLessEqual(r[1] + r[3], bounds[1])
        hits = popover_hits((100, 260, 240, 36), options, 1.0, "world", region_h=720, first=999, bounds=bounds)
        self.assertEqual(hits[-1][2], "w39")
        self.assertGreaterEqual(hits[-1][0][1], bounds[0])
        # Short list anchored just above shelf flips above anchor instead of opening under the shelf.
        short_panel, short_rows = popover_rects((100, 140, 240, 36), 3, 1.0, region_h=720, bounds=bounds)
        self.assertGreaterEqual(short_panel[1], 140 + 36)
        self.assertTrue(all(r[1] >= bounds[0] for r in short_rows))
        # Band narrower than a single row reports 0 shown and no rows.
        self.assertEqual(rows_shown(len(options), 1.0, 720, bounds=(690.0, 720.0)), 0)
        self.assertEqual(popover_rects((100, 700, 240, 36), len(options), 1.0, region_h=720, bounds=(690.0, 720.0))[1], [])


class ControlTests(unittest.TestCase):
    def test_toggle_row_grows_when_its_caption_wraps(self):
        from angelo_agent.ui_kit_controls import toggle_row_height
        view = FakeView()
        one = toggle_row_height(view, 520, 1.0, "Sync scene changes", "Short caption")
        two = toggle_row_height(view, 300, 1.0, "Sync scene changes",
                                "On: saved in your login Keychain for this profile. Off: memory only.")
        self.assertEqual(toggle_row_height(view, 520, 1.0, "Show experimental tools"), 44)
        self.assertLess(one, 54)
        self.assertGreater(two, one)


class RowTests(unittest.TestCase):
    def test_scrollbar_maths(self):
        from angelo_agent import ui_kit_rows as rows
        rect = (0, 0, 300, 400)
        self.assertIsNone(rows.scrollbar_rects(rect, 400, 400, 0, 1.0))
        track, top = rows.scrollbar_rects(rect, 1200, 400, 0, 1.0)
        _, bottom = rows.scrollbar_rects(rect, 1200, 400, 800, 1.0)
        self.assertAlmostEqual(top[1] + top[3], track[1] + track[3])      # At the start: the thumb is at the top.
        self.assertAlmostEqual(bottom[1], track[1])                         # At the end: at the bottom.
        self.assertGreater(track[0], rect[2] - 12)                          # Inside the trailing edge.
        travel = track[3] - top[3]
        self.assertAlmostEqual(rows.drag_offset(0, -travel / 2, rect, 1200, 400, 1.0), 400)
        self.assertEqual(rows.drag_offset(0, 50, rect, 1200, 400, 1.0), 0)  # Clamped at the start.
        self.assertEqual(rows.drag_offset(800, -500, rect, 1200, 400, 1.0), 800)

    def test_scrollbar_hides_when_idle(self):
        from angelo_agent.ui_kit_rows import scrollbar_alpha
        self.assertEqual(scrollbar_alpha(0.5), 1.0)
        self.assertTrue(0 < scrollbar_alpha(1.4) < 1)
        self.assertEqual(scrollbar_alpha(5), 0.0)
        self.assertEqual(scrollbar_alpha(5, hover=True), 1.0)
        self.assertEqual(scrollbar_alpha(5, dragging=True), 1.0)

    def test_provider_tiles_and_rows_in_a_card(self):
        b = kit.Builder(FakeView(), 1.0, 560)
        b.list_row("row", "a", "Anthropic API", "Billed to your account", lead=("letter", "A", "ok"), trailing=("chip", "done"))
        b.list_row("row", "off", "Off", enabled=False)
        b.provider_tiles("provider", [(str(i), "X", "Name %d" % i, "API key") for i in range(5)], "1")
        plan = b.place(0, 900, False, (1000, 1000))
        tiles = [rect for rect, action, _ in plan.hits if action == "provider"]
        self.assertEqual(len(tiles), 5)
        self.assertEqual(len({round(rect[1]) for rect in tiles}), 2)   # Three per row, then two.
        for a, c in zip(tiles, tiles[1:]):
            self.assertFalse(a[0] < c[0] + c[2] and c[0] < a[0] + a[2] and a[1] < c[1] + c[3] and c[1] < a[1] + a[3])
        self.assertNotIn(("row", "off"), plan.focus_order)
        selected = [op[3]["value"] for op in plan.ops if op[0] == "kit" and op[1] == "provider_tile" and op[3]["selected"]]
        self.assertEqual(selected, ["1"])


class TooltipTests(unittest.TestCase):
    def test_tooltip_stays_inside_a_narrow_region(self):
        from angelo_agent.canvas_controls import tip_rect, tip_wrap_width
        send = (258, 20, 28, 28)                   # The send button near the right edge of a 300 px chat.
        x, y, w, h = tip_rect(send, 230, 30, 1.0, region_width=300, region_height=600)
        self.assertGreaterEqual(x, 8)
        self.assertLessEqual(x + w, 300 - 8)
        self.assertGreater(y, send[1] + send[3])     # Above the control.
        self.assertAlmostEqual(x + w, send[0] + send[2])   # Flush with the button's outer edge.
        x, _, w, _ = tip_rect((2, 20, 28, 28), 230, 30, 1.0, region_width=300)
        self.assertGreaterEqual(x, 8)
        _, y, _, h = tip_rect((100, 570, 28, 24), 120, 30, 1.0, region_width=300, region_height=600)
        self.assertLess(y + h, 570)                  # No room above: below the control.
        self.assertLessEqual(tip_wrap_width(1.0, 200) + 16, 200)
        for region in range(40, 400, 7):   # However narrow the region, the bubble (text, padding, margins) fits it.
            self.assertLessEqual(tip_wrap_width(1.0, region) + 32, max(region, 40), region)
        self.assertEqual(tip_wrap_width(1.0, 1200), 260)
        self.assertEqual(tip_wrap_width(2.0), 520)
        for scale, width in ((1.0, 90), (2.0, 150), (2.0, 224)):   # Below the floor: the bubble still fits.
            self.assertLessEqual(tip_wrap_width(scale, width) + 2 * 8 * scale + 2 * 8 * scale, width, (scale, width))


class BuilderTests(unittest.TestCase):
    def test_builder_places_kit_components_with_hits_and_focus(self):
        view = FakeView()
        b = kit.Builder(view, 1.0, 520)
        b.heading("Gallery")
        b.chip("running")
        b.notice("error", "Could not connect", "Body", actions=[("retry", None, "Try again", "primary")],
                 details="x", details_action="details")
        b.code_block("a = 1\nb = 2", copy_action="copy", copy_value=1)
        plan = b.place(100, 900, False, (1200, 1000))
        kinds = [op[1] for op in plan.ops if op[0] == "kit"]
        self.assertEqual(kinds, ["chip", "notice", "code_block"])
        self.assertIn(("retry", None), plan.focus_order)
        self.assertIn(("copy", 1), plan.focus_order)
        for rect, action, value in plan.hits:
            self.assertTrue(inside(plan.card, rect), (action, rect))
        self.assertTrue(all(len(op) == 6 for op in plan.ops if op[0] == "kit"))
        notice_op = next(op for op in plan.ops if op[0] == "kit" and op[1] == "notice")
        retry = next(rect for rect, action, _ in plan.hits if action == "retry")
        self.assertTrue(inside(notice_op[2], retry))

    def test_open_select_popover_is_drawn_last_and_hit_first(self):
        from angelo_agent.ui_kit_field import FieldState
        b = kit.Builder(FakeView(), 1.0, 400)
        b.select("select", "m", [("a", "Alpha"), ("b", "Beta")], "a", open=True)
        b.text_field("field", "under", FieldState(), placeholder="Below the select")
        plan = b.place(0, 800, False, (1000, 1000))
        self.assertEqual(plan.ops[-1][1], "select_popover")
        beta = next(rect for rect, action, value in plan.hits if action == "option" and value == "b")
        middle = (beta[0] + beta[2] / 2, beta[1] + beta[3] / 2)
        self.assertEqual(kit.hit_test(plan, *middle), ("option", "b"))


if __name__ == "__main__":
    unittest.main()
