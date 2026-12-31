# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""An Asset Shelf that lists nothing says so and offers Media Studio (1.0.5, ``shelf_empty``), on a stand-in ``bpy``.

Covered: the state shows only when the shelf's library has finished loading and its last build listed nothing (never
while loading, never on a build without Angelo's count); its one line stays centred and inside the shelf, dropping the
message (never the button) when narrow; its button is hit-tested per window and routed through the shelf pills' input
as the "empty" action, which opens Media Studio like the Media Studio pill; the pills show in every interactive run.
It shows only on Angelo Media Studio's own view (``shows_studio``): never on a brush shelf, a person's own catalog,
Current File or another library, and only once the library exists.
The running app's proof is ``test_blender_media_shelf``.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import addon_stand_in_import  # noqa: E402


def fake_bpy():
    bpy = types.ModuleType("bpy")
    bpy.types = SimpleNamespace(Operator=object, Menu=object, AssetShelf=object)
    bpy.props = types.ModuleType("bpy.props")
    bpy.props.__getattr__ = lambda name: (lambda *args, **kwargs: None)
    bpy.utils = SimpleNamespace(register_class=lambda cls: None, unregister_class=lambda cls: None)
    handlers = types.ModuleType("bpy.app.handlers")
    handlers.persistent = lambda function: function
    bpy.app = SimpleNamespace(translations=SimpleNamespace(pgettext_iface=lambda text, context=None: text),
                              handlers=handlers, background=False)
    return {"bpy": bpy, "bpy.types": bpy.types, "bpy.props": bpy.props, "bpy.app": bpy.app,
            "bpy.app.handlers": handlers}


# Fresh copies bound to this file's stand-in: ``from angelo_agent import`` inside a ``sys.modules`` patch returns the
# package's attribute when one is there, which can be a copy an earlier file imported under its own stand-in (2.3.0 R11,
# Windows shard 4: after test_native_approval_note kept the package imported, test_native_asset_shelf_add's copy, whose
# ``bpy.app.background`` is True, reached this file and every viewport draw forgot the empty button).
_STAND_INS = fake_bpy()
asset_shelf_add, shelf_empty = addon_stand_in_import.import_against_stand_ins(
    _STAND_INS["bpy"], ("asset_shelf_add", "shelf_empty"),
    {name: module for name, module in _STAND_INS.items() if name.startswith("bpy.app")})
# The add-on modules these hold, as imported with them: the product imports some again as it runs
# (``shelf_empty._draw``: ``from . import asset_shelf_add``), and must find these, never another file's copy.
_OWN = {"angelo_agent." + module.__name__.rsplit(".", 1)[1]: module
        for holder in (asset_shelf_add, shelf_empty)
        for module in (holder, *vars(holder).values())
        if isinstance(module, types.ModuleType) and module.__name__.startswith("angelo_agent.")}


class _OwnModules(unittest.TestCase):
    """Each test runs with this file's stand-ins and its own add-on modules where code imports them at run time
    (``sys.modules`` and the package's attributes), and puts both back after: alone, after any other file, and in a
    process with no ``bpy`` and no runner binding them (the review of 74fc9cd2140)."""

    def setUp(self):
        super().setUp()
        import angelo_agent
        self.enterContext(mock.patch.dict(sys.modules, {**_STAND_INS, **_OWN}))
        for name, module in _OWN.items():
            self.enterContext(mock.patch.object(angelo_agent, name.rsplit(".", 1)[1], module, create=True))


class StateTests(_OwnModules):
    def test_only_a_loaded_shelf_that_lists_nothing(self):
        self.assertTrue(shelf_empty.empty(SimpleNamespace(angelo_list_ready=True, angelo_shown_count=0)))
        self.assertFalse(shelf_empty.empty(SimpleNamespace(angelo_list_ready=False, angelo_shown_count=0)),
                         "Still reading the library: its count can still grow")
        self.assertFalse(shelf_empty.empty(SimpleNamespace(angelo_list_ready=True, angelo_shown_count=3)))
        self.assertFalse(shelf_empty.empty(SimpleNamespace(angelo_list_ready=True, angelo_shown_count=-1)),
                         "Before its first build")
        self.assertFalse(shelf_empty.empty(SimpleNamespace()), "A build without Angelo's count shows nothing")
        self.assertFalse(shelf_empty.empty(None))

    def test_the_wording(self):
        self.assertEqual(shelf_empty.MESSAGE, "Your generated images and models appear here")
        self.assertEqual(shelf_empty.GENERATE, "Generate in Media Studio", "The Asset Browser's empty-state button")


class ScopeTests(_OwnModules):
    """Only Angelo Media Studio's view says "Your generated images and models appear here"."""
    SHELF, LIBRARY, TAB = "ANGELO_AST_object_assets", "Angelo Media Studio", "Angelo Media Studio"
    PATHS = (TAB, "Angelo Media Studio/Models", "Angelo Media Studio/Images")

    def shows(self, library, tab, shelf=SHELF, studio_library=LIBRARY, paths=PATHS):
        return shelf_empty.shows_studio(shelf, library, tab, studio_library, paths)

    def test_the_studio_tab_from_every_library_or_its_own(self):
        self.assertTrue(self.shows('ALL', self.TAB))
        self.assertTrue(self.shows(self.LIBRARY, self.TAB))
        self.assertTrue(self.shows('ALL', "Angelo Media Studio/Models"), "A catalog under it")

    def test_the_studio_library_on_its_all_tab(self):
        self.assertTrue(self.shows(self.LIBRARY, ""))
        self.assertTrue(self.shows("My Studio", "", studio_library="My Studio"), "The person renamed the library")

    def test_nothing_on_any_other_empty_shelf(self):
        self.assertFalse(self.shows('ALL', ""), "Every library's All tab is not Angelo's")
        self.assertFalse(self.shows('ALL', "Props/Chairs"), "A person's own catalog")
        self.assertFalse(self.shows('ALL', "Angelo Media Studio Extras"), "A sibling named alike is not under it")
        self.assertFalse(self.shows('LOCAL', ""), "Current File")
        self.assertFalse(self.shows('LOCAL', self.TAB), "Current File, even on the tab")
        self.assertFalse(self.shows('ESSENTIALS', ""))
        self.assertFalse(self.shows("Kitbash", ""), "Another library")
        self.assertFalse(self.shows("Kitbash", self.TAB), "Another library, even on the tab")
        self.assertFalse(self.shows('ALL', self.TAB, shelf="VIEW3D_AST_brush_sculpt"), "A brush shelf")
        self.assertFalse(self.shows(self.LIBRARY, "", shelf="VIEW3D_AST_brush_sculpt"), "A brush shelf on it")

    def test_nothing_before_the_library_exists(self):
        self.assertFalse(self.shows('ALL', self.TAB, studio_library=None))
        self.assertFalse(self.shows('ALL', "", studio_library=None))

    def test_a_library_with_top_level_catalogs_only(self):
        paths = (None, "Models", "Images")   # No parent tab yet: Part E's catalogs at the top.
        self.assertTrue(self.shows('ALL', "Models", paths=paths))
        self.assertFalse(self.shows('ALL', "", paths=paths))

    def test_blender_leaves_its_hint_out_where_this_state_shows(self):
        """Blender's "No assets in this catalog." is never drawn under this state, and nothing is painted over it: the
        shelf type answers ``angelo_own_empty_state`` for Media Studio's view, and C asks it when a build lists
        nothing (the review of a0c5bef5904, S2)."""
        source = (ADDON / "shelf_empty.py").read_text(encoding="utf-8")
        draw = source.split("def _draw(", 1)[1].split("\ndef ", 1)[0]
        self.assertNotIn("regions.asset_shelf.back", draw, "the shelf keeps its theme's look")
        shelf = (ADDON / "media_shelf.py").read_text(encoding="utf-8")
        self.assertIn("def angelo_own_empty_state(cls, shelf):", shelf)
        self.assertIn("return shelf_empty.owns(shelf)", shelf)
        with mock.patch.object(shelf_empty, "_studio_view", side_effect=RuntimeError("broken")):
            self.assertFalse(shelf_empty.owns(object()), "a failure leaves Blender's hint, never a blank shelf")
        with mock.patch.object(shelf_empty, "_studio_view", return_value=True):
            self.assertTrue(shelf_empty.owns(object()))
        view = (ROOT / "source/blender/editors/asset/intern/asset_shelf_asset_view.cc").read_text(encoding="utf-8")
        hint = view.split("if (grid_view->get_item_count() == 0) {", 1)[1].split("else if", 1)[0]
        self.assertIn("type->angelo_own_empty_state(type, &shelf)", hint)
        self.assertIn('RPT_("No assets in this catalog.")', hint)
        rna = (ROOT / "source/blender/makesrna/intern/rna_ui.cc").read_text(encoding="utf-8")
        callback = rna.split("static bool asset_shelf_angelo_own_empty_state(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn('RNA_parameter_set_lookup(&list, "shelf", &shelf);', callback)

    def test_the_draw_applies_the_scope(self):
        source = (ADDON / "shelf_empty.py").read_text(encoding="utf-8")
        draw = source.split("def _draw(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("_studio_view(shelf)", draw)


class LayoutTests(_OwnModules):
    def test_one_centred_line_inside_the_shelf(self):
        glyph_x, text_x, (x, y, w, h) = shelf_empty.layout(1000, 80, 300, 150, 1.0)
        self.assertIsNotNone(text_x)
        line = (x + w) - glyph_x
        self.assertAlmostEqual(glyph_x, (1000 - line) / 2)
        self.assertEqual(h, 28.0)
        self.assertAlmostEqual(y, (80 - 28) / 2)
        self.assertLess(text_x + 300, x, "The message ends before the button")

    def test_narrow_drops_the_message_never_the_button(self):
        _glyph, text_x, (x, _y, w, _h) = shelf_empty.layout(260, 80, 300, 150, 1.0)
        self.assertIsNone(text_x)
        self.assertEqual(w, 150 + 2 * shelf_empty.PAD)

    def test_a_view_too_narrow_for_glyph_and_button_drops_the_glyph_then_narrows_the_button(self):
        """uiux CW-5: at 1024 x 700 and 2x each view is ~253 px, and the button (346 px) ran past it."""
        for width, text_w, label_w, scale in ((253, 600, 318, 2.0), (120, 300, 150, 1.0), (40, 300, 150, 1.0)):
            glyph_x, text_x, (x, _y, w, _h) = shelf_empty.layout(width, 80, text_w, label_w, scale)
            self.assertIsNone(text_x)
            self.assertIsNone(glyph_x, width)
            self.assertGreaterEqual(x, 0)
            self.assertLessEqual(x + w, width, width)
        glyph_x, _text, (x, _y, w, _h) = shelf_empty.layout(260, 80, 300, 150, 1.0)
        self.assertIsNotNone(glyph_x, "the glyph stays while it fits beside the button")

    def test_a_shortened_label_ends_with_an_ellipsis_inside_its_room(self):
        measure = lambda text: 7.0 * len(text)   # noqa: E731
        self.assertEqual(shelf_empty.label("Generate in Media Studio", 1000, measure), "Generate in Media Studio")
        short = shelf_empty.label("Generate in Media Studio", 100, measure)
        self.assertTrue(short.endswith("\u2026"))
        self.assertLessEqual(measure(short), 100)

    def test_what_a_narrow_view_cut_is_in_its_tooltip_whole(self):
        """The audit of a0c5bef5904: at 2x the button read only "In Media..."; its tooltip carries what was cut."""
        self.assertIsNone(shelf_empty.tip_text("Message", "Label", True, True))
        self.assertEqual(shelf_empty.tip_text("Message", "Label", False, True), "Message")
        self.assertEqual(shelf_empty.tip_text("Message", "Label", False, False), "Message\nLabel")
        source = (ADDON / "shelf_empty.py").read_text(encoding="utf-8")
        draw = source.split("\ndef _draw(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("_tip_for(window, (x, y, w, h), box, cut, scale, region)", draw,
                      "the window's own tooltip, beside the button: whole over the shelf, its pills and the view")
        self.assertNotIn("'WINDOW', 'POST_PIXEL'", source, "no tooltip drawn inside the view (cut by its regions)")

    def test_the_window_tooltip_is_asked_for_on_each_hovered_draw_and_nothing_is_kept(self):
        """Renew or close (wm_tooltip.cc): asked on each draw while hovered, nothing kept between draws (no window
        wrapper outlives its window: the review of 6254b053a1c, MUST-2); without the window's tooltip, a bubble in
        the shelf's own region (NIT-3)."""
        calls = []
        window = SimpleNamespace(tooltip_request=lambda **kw: calls.append((kw["text"], kw["rect"], kw["immediate"])),
                                 tooltip_measure=lambda text: (len(text) * 10, 600))
        region = SimpleNamespace(width=300, height=40)
        shelf_empty._tip_for(window, (1, 2, 100, 30), (10, 20, 100, 30), "Message\nLabel", 1.0, region)
        shelf_empty._tip_for(window, (1, 2, 100, 30), (10, 20, 100, 30), "Message\nLabel", 1.0, region)
        self.assertEqual(calls, [("Message\nLabel", (10, 20, 100, 30), False)] * 2)
        self.assertFalse([name for name, value in vars(shelf_empty).items()
                          if isinstance(value, dict) and name == "asked"], "no window kept between draws")
        drawn = []
        with mock.patch("angelo_agent.canvas_controls.tip", lambda *a, **k: drawn.append(a[1:3])), \
                mock.patch.dict(sys.modules, {"angelo_agent.card_host": SimpleNamespace(_View=lambda: None)}):
            shelf_empty._tip_for(SimpleNamespace(), (1, 2, 100, 30), (10, 20, 100, 30), "Message", 1.0, region)
        self.assertEqual(drawn, [((1, 2, 100, 30), "Message")])
        source = (ADDON / "shelf_empty.py").read_text(encoding="utf-8")
        self.assertIn("app_hooks.add_handler(bpy.app.handlers.load_post, _load_post)", source,
                      "a load drops what it recorded")

    def test_a_short_arabic_label_keeps_the_start_of_its_reading_order(self):
        from angelo_agent import rtl_text

        for start, end in (("أنشئ", "في Media Studio"), ("احفظ", "في Project Archive")):
            with self.subTest(start=start):
                text = rtl_text.to_visual(f"{start} {end}")
                expected = rtl_text.to_visual(start + "…")
                shown = shelf_empty.label(text, len(expected), len)
                self.assertEqual(shown, expected)

    def test_a_view_too_narrow_for_the_pills_keeps_the_button_working(self):
        """A view with no room for the header pills stays in ``asset_shelf_add.places`` with none: the empty-state
        button's hover, tooltip and click go through it (``pill_at``), and were dead in a narrow view at 2x."""
        source = (ADDON / "asset_shelf_add.py").read_text()
        draw = source.split("\ndef _draw(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("placed if placed is not None else ((), False)", draw)
        self.assertNotIn("if placed is None:\n            _forget(pointer)", draw)

    def test_a_shortened_label_never_leaves_a_mark_without_its_letter(self):
        """Cut on whole clusters (text_layout.cluster_ends, the rule every wrap and cut shares): a Thai or Hindi vowel sign stays with its letter, an emoji
        with its selector (the review of a0c5bef5904, NIT-3)."""
        from angelo_agent import canvas_rtl, text_layout
        import unicodedata
        for text in ("สร้างใน Media Studio", "मीडिया स्टूडियो में बनाएँ", "Generate ❤️‍🔥 here", "Gen\u0301erate in"):
            for width in range(1, len(text) + 2):
                shown = shelf_empty.label(text, width, len)
                with self.subTest(text=text, width=width):
                    kept = shown[:-1] if shown.endswith("\u2026") else shown
                    self.assertTrue(text.startswith(kept))
                    rest = text[len(kept):]
                    self.assertFalse(rest and unicodedata.category(rest[0]) in ("Mn", "Mc", "Me"), (kept, rest))
                    self.assertFalse(rest and (0xFE00 <= ord(rest[0]) <= 0xFE0F or rest[0] == "\u200d"), (kept, rest))
        self.assertEqual(list(text_layout.cluster_ends("ab")), [1, 2])
        self.assertEqual(list(text_layout.cluster_ends("e\u0301x")), [2, 3])
        for width in range(2, 12):   # The shared cut every canvas title uses, the same rule.
            elided = canvas_rtl.elide("สร้างใน Media Studio", len, width)
            with self.subTest(width=width):
                rest = "สร้างใน Media Studio"[len(elided) - 1:]
                self.assertTrue(elided.endswith("…") and "สร้างใน Media Studio".startswith(elided[:-1]), elided)
                self.assertNotIn(unicodedata.category(rest[0]), ("Mn", "Mc", "Me"), (elided, rest))

    def test_a_view_with_no_room_records_no_button(self):
        source = (ADDON / "shelf_empty.py").read_text(encoding="utf-8")
        draw = source.split("\ndef _draw(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("if rect[2] > 0:", draw, "no zero-wide target (NIT-4)")

    def test_scales_with_the_interface(self):
        _glyph, _text, (_x, _y, w, h) = shelf_empty.layout(2000, 160, 600, 300, 2.0)
        self.assertEqual((w, h), (300 + 4 * shelf_empty.PAD, 56.0))


class InputTests(_OwnModules):
    def setUp(self):
        super().setUp()
        for mod, names in (
            (shelf_empty, ("places", "_generation", "_painted", "_retry_hover")),
            (asset_shelf_add, ("places", "_drawn_in", "_drawn_header")),
        ):
            for name in names:
                table = getattr(mod, name, None)
                if table is not None:
                    table.clear()
                    self.addCleanup(table.clear)

    def test_its_button_is_the_empty_action_of_the_pills_input(self):
        header = SimpleNamespace(type='ASSET_SHELF_HEADER', x=0, y=80, width=800, height=28)
        rows = SimpleNamespace(type='ASSET_SHELF', x=0, y=0, width=800, height=80)
        area = SimpleNamespace(x=0, y=0, width=800, height=600, regions=[rows, header])
        win = SimpleNamespace(as_pointer=lambda: 1, session_uid=1)
        live = mock.patch.object(asset_shelf_add, "_area", lambda pointer: (win, area) if pointer == 7 else (None, None))
        live.start()
        self.addCleanup(live.stop)
        asset_shelf_add.places[7] = (1, (("studio", (10, 300, 100, 28)), ("flows", (116, 300, 120, 28))), True, "3d")
        asset_shelf_add._drawn_in[7] = (0, 0, 800, 600)
        asset_shelf_add._drawn_header[7] = (0, 80, 800, 28)
        shelf_empty.places[7] = (1, (400, 40, 180, 28))
        # Unstamped or older-generation cached rectangles are ignored.
        self.assertIsNone(asset_shelf_add.pill_at(1, 450, 50), "Unstamped button is never hit")
        shelf_empty._generation[7] = 2
        shelf_empty._painted[7] = (1, (0, 0, 800, 80))
        self.assertIsNone(asset_shelf_add.pill_at(1, 450, 50), "Older draw generation is ignored")
        # Stamped in the current draw generation at the live rows geometry: clickable.
        shelf_empty._painted[7] = (2, (0, 0, 800, 80))
        self.assertEqual(asset_shelf_add.pill_at(1, 450, 50), (7, "empty"))
        self.assertIsNone(asset_shelf_add.pill_at(2, 450, 50), "Another window")
        self.assertEqual(asset_shelf_add.pill_at(1, 50, 310), (7, "studio"), "The pills still answer")

    def test_the_empty_action_opens_media_studio_not_flows(self):
        source = (ADDON / "asset_shelf_add.py").read_text(encoding="utf-8")
        run = source.split("def activate(", 1)[1].split("\n# -- input", 1)[0]
        self.assertIn('if action == "flows":', run, "Only the Flows pill takes the other route")
        self.assertIn("angelo.open_media_studio", run)

    def test_the_pills_show_in_every_interactive_run(self):
        with mock.patch.object(asset_shelf_add.bpy.app, "background", False):
            self.assertTrue(asset_shelf_add.enabled(), "Automation runs see the product as people do")
        with mock.patch.object(asset_shelf_add.bpy.app, "background", True):
            self.assertFalse(asset_shelf_add.enabled())

    def test_hover_recovers_after_transient_library_refresh_only_while_pointer_stays_on_button(self):
        shelf_empty.hovered.clear()
        shelf_empty._hover_at.clear()
        self.addCleanup(shelf_empty.hovered.clear)
        self.addCleanup(shelf_empty._hover_at.clear)
        redrawn = []
        box = (30.0, 140.0, 200.0, 56.0)
        shelf_empty.places[7] = (1, box)
        shelf_empty.set_hover(1, (7, "empty"), 120, 165, redrawn.append)
        self.assertEqual(shelf_empty.hovered, {7})
        self.assertEqual(redrawn, [7])
        # Transient refresh clears places/hovered while keeping a hover-only record for window 1.
        shelf_empty.suspend_hover(7, 1)
        self.assertEqual(shelf_empty.hovered, set())
        self.assertNotIn(7, shelf_empty.places)
        shelf_empty.restore_hover(7, 1, box, lambda: True)
        self.assertEqual(shelf_empty.hovered, {7})
        # If the button moved away from the pointer, or validation fails, hover does not come back.
        shelf_empty.suspend_hover(7, 1)
        shelf_empty.restore_hover(7, 1, box, lambda: False)
        self.assertEqual(shelf_empty.hovered, set())
        shelf_empty.restore_hover(7, 1, (300.0, 140.0, 200.0, 56.0), lambda: True)
        self.assertEqual(shelf_empty.hovered, set())
        # Moving off clears the recorded hover point.
        shelf_empty.places[7] = (1, box)
        shelf_empty.set_hover(1, (7, "empty"), 120, 165, redrawn.append)
        shelf_empty.set_hover(1, None, 500, 500, redrawn.append)
        shelf_empty.restore_hover(7, 1, box, lambda: True)
        self.assertEqual(shelf_empty.hovered, set())


class _FakeRegion:
    def __init__(self, kind, x, y, width, height, *, visible=None):
        self.type, self.x, self.y, self.width, self.height = kind, x, y, width, height
        if visible is not None:
            self.angelo_is_visible = visible
        self.redraws = 0

    def tag_redraw(self):
        self.redraws += 1


class _FakeArea:
    def __init__(self, pointer, x=0, y=0, width=260, height=300):
        self.pointer, self.x, self.y, self.width, self.height = pointer, x, y, width, height
        self.type = 'VIEW_3D'
        self.redraws = 0
        self.rows_region = _FakeRegion('ASSET_SHELF', x, y, width, 80)
        self.header_region = _FakeRegion('ASSET_SHELF_HEADER', x, y + 80, width, 28)
        self.window_region = _FakeRegion('WINDOW', x, y, width, height)
        self.regions = [self.rows_region, self.header_region, self.window_region]

    def sync_regions(self):
        self.header_region.x, self.header_region.width = self.x, self.width
        self.window_region.x, self.window_region.y = self.x, self.y
        self.window_region.width, self.window_region.height = self.width, self.height
        if self.rows_region.height > 1:
            self.rows_region.x, self.rows_region.y, self.rows_region.width = self.x, self.y, self.width
            self.header_region.y = self.y + self.rows_region.height
        else:
            self.header_region.y = self.y

    def collapse(self, collapsed=True):
        if collapsed:
            self.rows_region.width = 1
            self.rows_region.height = 1
            self.header_region.y = self.y
        else:
            self.rows_region.width = self.width
            self.rows_region.height = 80
            self.header_region.y = self.y + 80

    def as_pointer(self):
        return self.pointer

    session_uid = property(lambda self: self.as_pointer())   # This branch keys by session number.

    def tag_redraw(self):
        self.redraws += 1


class _FakeWindow:
    def __init__(self, pointer, areas):
        self.pointer = pointer
        self.screen = SimpleNamespace(areas=list(areas), is_temporary=False)
        self.modal_operators = ()
        self.cursors = []
        self.cursor_restores = 0

    def as_pointer(self):
        return self.pointer

    session_uid = property(lambda self: self.as_pointer())   # This branch keys by session number.

    def cursor_modal_set(self, cursor):
        self.cursors.append(cursor)

    def cursor_modal_restore(self):
        self.cursor_restores += 1


def _event(kind, value='NOTHING', x=0, y=0):
    return SimpleNamespace(type=kind, value=value, mouse_x=x, mouse_y=y, mouse_prev_x=x - 1, mouse_prev_y=y,
                           shift=False, ctrl=False, alt=False, oskey=False)


class ModalHoverTests(_OwnModules):
    """Exercise empty-shelf hover, async refresh, window focus, teardown, and draw perf through the modal and draw."""

    def setUp(self):
        super().setUp()
        self.area_a = _FakeArea(7, width=260, height=300)
        self.area_b = _FakeArea(8, width=260, height=300)
        self.win_a = _FakeWindow(1, [self.area_a])
        self.win_b = _FakeWindow(2, [self.area_b])
        self.wm = SimpleNamespace(windows=[self.win_a, self.win_b], keyconfigs=None,
                                  modal_handler_add=lambda op: None)
        self.context = SimpleNamespace(window=self.win_a, area=self.area_a, region=None,
                                       asset_shelf=None, window_manager=self.wm, mode='OBJECT')
        self.activated = []
        self.tipped = []
        self.canvas = SimpleNamespace(
            ui_scale=lambda: 1.0,
            measure=lambda text, size, scale=1.0: 7.0 * len(text),
            _font=0,
            shape=lambda *args, **kwargs: None,
            stroke=lambda *args, **kwargs: None,
        )
        gpu = types.ModuleType("gpu")
        gpu.state = SimpleNamespace(blend_set=lambda mode: None)
        gpu.shader = SimpleNamespace(
            from_builtin=lambda *args, **kwargs: SimpleNamespace(
                bind=lambda: None, uniform_sampler=lambda *a: None, uniform_float=lambda *a: None,
            )
        )
        gpu_extras = types.ModuleType("gpu_extras")
        gpu_batch = types.ModuleType("gpu_extras.batch")
        gpu_batch.batch_for_shader = lambda *args, **kwargs: SimpleNamespace(draw=lambda *a: None)
        gpu_presets = types.ModuleType("gpu_extras.presets")
        gpu_presets.draw_texture_2d = lambda *args, **kwargs: None
        gpu_extras.batch = gpu_batch
        gpu_extras.presets = gpu_presets
        blf = types.ModuleType("blf")
        blf.size = blf.position = blf.color = blf.draw = lambda *args, **kwargs: None
        studio_toggle = SimpleNamespace(kind_for=lambda _area_type, _mode: "3d")
        import angelo_agent
        self._real_activate = asset_shelf_add.activate
        self._real_ensure_input = asset_shelf_add._ensure_input
        patches = [
            mock.patch.dict(sys.modules, {"gpu": gpu, "gpu_extras": gpu_extras, "gpu_extras.batch": gpu_batch,
                                          "gpu_extras.presets": gpu_presets,
                                          "blf": blf, "angelo_agent.chat_view": self.canvas,
                                          "angelo_agent.studio_toggle": studio_toggle}),
            mock.patch.object(angelo_agent, "chat_view", self.canvas, create=True),
            mock.patch.object(angelo_agent, "studio_toggle", studio_toggle, create=True),
            mock.patch.object(shelf_empty.bpy, "context", self.context, create=True),
            mock.patch.object(asset_shelf_add.bpy, "context", self.context, create=True),
            mock.patch.object(shelf_empty, "_studio_view", lambda _shelf: True),
            mock.patch.object(shelf_empty, "_tooltips_on", lambda: True),
            mock.patch.object(shelf_empty, "_tip_for", lambda *args: self.tipped.append(args)),
            mock.patch.object(asset_shelf_add, "_texture", lambda _name: None),
            mock.patch.object(asset_shelf_add, "_covered", lambda _area: False),
            mock.patch.object(asset_shelf_add, "_ensure_input", lambda _window: None),
            mock.patch.object(asset_shelf_add, "obstacle_rects", lambda _area, _win: []),
            mock.patch.object(asset_shelf_add, "activate", lambda key, win: self.activated.append((key, win))),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        for mod, names in (
            (shelf_empty, ("places", "_generation", "_painted", "_retry_hover", "hovered", "_hover_at", "tips", "texts")),
            (asset_shelf_add, ("places", "_drawn_in", "_drawn_header", "_hover", "_pressed", "_starting")),
        ):
            for name in names:
                table = getattr(mod, name, None)
                if table is not None:
                    table.clear()
                    self.addCleanup(table.clear)
        self.register_area(self.win_a, self.area_a)
        self.register_area(self.win_b, self.area_b)
        self.op_a = self.start_modal(self.win_a)
        self.op_b = self.start_modal(self.win_b)

    def register_area(self, window, area, pills=(("studio", (10.0, 260.0, 80.0, 28.0)),)):
        area.sync_regions()
        asset_shelf_add.places[area.as_pointer()] = (window.as_pointer(), pills, True, "3d")
        asset_shelf_add._drawn_in[area.as_pointer()] = (area.x, area.y, area.width, area.height)
        h = area.header_region
        if hasattr(asset_shelf_add, "_drawn_header"):
            asset_shelf_add._drawn_header[area.as_pointer()] = (h.x, h.y, h.width, h.height)

    def draw_viewport(self, window, area):
        area.sync_regions()
        self.context.window = window
        self.context.area = area
        self.context.region = area.window_region
        asset_shelf_add._draw()

    def start_modal(self, window):
        op = asset_shelf_add.ANGELO_OT_asset_shelf_add_input()
        op.invoke(SimpleNamespace(window=window, window_manager=self.wm), _event('NONE'))
        return op

    def ctx(self, window):
        return SimpleNamespace(window=window, window_manager=self.wm)

    def draw_shelf(self, window, area, *, ready=True, count=0, width=None):
        area.sync_regions()
        if width is not None:
            area.rows_region.width = width
        self.context.window = window
        self.context.area = area
        self.context.region = area.rows_region
        self.context.asset_shelf = SimpleNamespace(angelo_list_ready=ready, angelo_shown_count=count)
        shelf_empty._draw()

    def test_in_bounds_motion_while_unready_keeps_hover_only_record_and_never_clicks(self):
        self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
        box = shelf_empty.places[7][1]
        cx, cy = int(box[0] + box[2] / 2), int(box[1] + box[3] / 2)
        self.assertEqual(self.op_a.modal(self.ctx(self.win_a), _event('MOUSEMOVE', x=cx, y=cy)), {'PASS_THROUGH'})
        self.assertEqual(shelf_empty.hovered, {7})

        # Async library refresh starts: loading draw removes the painted hit rectangle.
        self.draw_shelf(self.win_a, self.area_a, ready=False, count=0)
        self.assertNotIn(7, shelf_empty.places)
        self.assertEqual(shelf_empty.hovered, set())

        # Move within the button footprint while unready: hover-only record stays and updates, clicks stay dead.
        near_right = int(box[0] + box[2] - 4)
        self.assertEqual(self.op_a.modal(self.ctx(self.win_a), _event('MOUSEMOVE', x=cx + 4, y=cy + 2)),
                         {'PASS_THROUGH'})
        self.assertEqual(self.op_a.modal(self.ctx(self.win_a), _event('INBETWEEN_MOUSEMOVE', x=near_right, y=cy)),
                         {'PASS_THROUGH'})
        self.assertEqual(shelf_empty.hovered, set())
        self.assertEqual(self.op_a.modal(self.ctx(self.win_a), _event('LEFTMOUSE', 'PRESS', x=near_right, y=cy)),
                         {'PASS_THROUGH'})
        self.assertEqual(self.op_a.modal(self.ctx(self.win_a), _event('LEFTMOUSE', 'RELEASE', x=near_right, y=cy)),
                         {'PASS_THROUGH'})
        self.assertEqual(self.op_a.modal(self.ctx(self.win_a), _event('RET', 'PRESS', x=near_right, y=cy)),
                         {'PASS_THROUGH'})
        self.assertEqual(self.activated, [], "clicks stay tied strictly to the painted button")

        # When the same empty button returns, hover and tooltip come back without another mouse move.
        self.tipped.clear()
        self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
        self.assertEqual(shelf_empty.hovered, {7})
        self.assertTrue(self.tipped, "narrow-shelf tooltip resumes on the repainted button")

        # Moving near the right edge while unready is checked against the repainted bounds when the shelf narrows.
        # Reset pointer to the original center first so the test genuinely distinguishes old (inside) vs updated (outside).
        self.op_a.modal(self.ctx(self.win_a), _event('MOUSEMOVE', x=cx, y=cy))
        self.draw_shelf(self.win_a, self.area_a, ready=False, count=0)
        self.op_a.modal(self.ctx(self.win_a), _event('MOUSEMOVE', x=near_right, y=cy))
        self.area_a.width = 200
        self.register_area(self.win_a, self.area_a)
        self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
        narrow_box = shelf_empty.places[7][1]
        self.assertTrue(narrow_box[0] <= cx < narrow_box[0] + narrow_box[2],
                        "original center lies inside the repainted 200 px button")
        self.assertLess(narrow_box[0] + narrow_box[2], near_right,
                        "updated right-edge point lies outside the repainted 200 px button")
        self.assertEqual(shelf_empty.hovered, set(), "updated pointer falls outside the repainted bounds")

        # Clicking the repainted button still activates normally.
        ncx, ncy = int(narrow_box[0] + narrow_box[2] / 2), int(narrow_box[1] + narrow_box[3] / 2)
        self.assertEqual(self.op_a.modal(self.ctx(self.win_a), _event('LEFTMOUSE', 'PRESS', x=ncx, y=ncy)),
                         {'RUNNING_MODAL'})
        self.assertEqual(self.op_a.modal(self.ctx(self.win_a), _event('LEFTMOUSE', 'RELEASE', x=ncx, y=ncy)),
                         {'RUNNING_MODAL'})
        self.assertEqual(self.activated, [((7, "empty"), 1)])

    def test_actual_leave_while_unready_clears_hover_through_modal(self):
        self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
        box = shelf_empty.places[7][1]
        cx, cy = int(box[0] + box[2] / 2), int(box[1] + box[3] / 2)
        self.op_a.modal(self.ctx(self.win_a), _event('MOUSEMOVE', x=cx, y=cy))
        self.assertEqual(shelf_empty.hovered, {7})

        self.draw_shelf(self.win_a, self.area_a, ready=False, count=0)
        self.op_a.modal(self.ctx(self.win_a), _event('MOUSEMOVE', x=500, y=500))
        self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
        self.assertEqual(shelf_empty.hovered, set(), "leaving while unready must not restore hover")

        # Moving onto a header pill while unready also clears the saved empty-button hover.
        self.op_a.modal(self.ctx(self.win_a), _event('MOUSEMOVE', x=cx, y=cy))
        self.draw_shelf(self.win_a, self.area_a, ready=False, count=0)
        self.op_a.modal(self.ctx(self.win_a), _event('MOUSEMOVE', x=40, y=270))
        self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
        self.assertEqual(shelf_empty.hovered, set())

    def test_other_window_motion_never_touches_or_redraws_window_a(self):
        self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
        self.draw_shelf(self.win_b, self.area_b, ready=True, count=0)
        box_a, box_b = shelf_empty.places[7][1], shelf_empty.places[8][1]
        ax, ay = int(box_a[0] + box_a[2] / 2), int(box_a[1] + box_a[3] / 2)
        bx, by = int(box_b[0] + box_b[2] / 2), int(box_b[1] + box_b[3] / 2)

        self.op_a.modal(self.ctx(self.win_a), _event('MOUSEMOVE', x=ax, y=ay))
        self.assertEqual(shelf_empty.hovered, {7})
        redraws_a = self.area_a.redraws
        self.op_b.modal(self.ctx(self.win_b), _event('MOUSEMOVE', x=5, y=5))
        self.op_b.modal(self.ctx(self.win_b), _event('MOUSEMOVE', x=bx, y=by))
        self.op_b.modal(self.ctx(self.win_b), _event('MOUSEMOVE', x=5, y=5))
        self.assertEqual(self.area_a.redraws, redraws_a, "moves in window B must never redraw window A")
        self.assertEqual(shelf_empty.hovered, {7}, "moves in window B must never clear window A's hover")

    def test_keyboard_window_switch_window_deactivate_clears_hover_and_blocks_restore(self):
        self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
        self.draw_shelf(self.win_b, self.area_b, ready=True, count=0)
        box_a = shelf_empty.places[7][1]
        ax, ay = int(box_a[0] + box_a[2] / 2), int(box_a[1] + box_a[3] / 2)

        self.op_a.modal(self.ctx(self.win_a), _event('MOUSEMOVE', x=ax, y=ay))
        self.assertEqual(shelf_empty.hovered, {7})
        redraws_a = self.area_a.redraws

        # Keyboard switch A -> B: WINDOW_DEACTIVATE clears A's hover and saved point, passing the event through.
        self.assertEqual(self.op_a.modal(self.ctx(self.win_a), _event('WINDOW_DEACTIVATE')), {'PASS_THROUGH'})
        self.assertEqual(shelf_empty.hovered, set())
        self.assertNotIn(1, shelf_empty._hover_at)
        self.assertNotIn((7, "empty"), asset_shelf_add._hover)
        self.assertGreater(self.area_a.redraws, redraws_a)
        self.assertGreater(self.win_a.cursor_restores, 0)

        # A's ensuing redraw must not restore the cleared highlight, and further moves in B never redraw A.
        redraws_a = self.area_a.redraws
        self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
        self.assertEqual(shelf_empty.hovered, set())
        self.op_b.modal(self.ctx(self.win_b), _event('MOUSEMOVE', x=10, y=10))
        self.op_b.modal(self.ctx(self.win_b), _event('MOUSEMOVE', x=15, y=15))
        self.assertEqual(self.area_a.redraws, redraws_a)

        # Deactivation during an unready refresh also clears the hover-only record.
        self.op_a.modal(self.ctx(self.win_a), _event('MOUSEMOVE', x=ax, y=ay))
        self.draw_shelf(self.win_a, self.area_a, ready=False, count=0)
        self.assertEqual(self.op_a.modal(self.ctx(self.win_a), _event('WINDOW_DEACTIVATE')), {'PASS_THROUGH'})
        self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
        self.assertEqual(shelf_empty.hovered, set())

    def test_modal_cancel_drops_closed_window_entries_without_touching_other_windows(self):
        self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
        self.draw_shelf(self.win_b, self.area_b, ready=True, count=0)
        box_a, box_b = shelf_empty.places[7][1], shelf_empty.places[8][1]
        self.op_a.modal(self.ctx(self.win_a), _event('MOUSEMOVE', x=int(box_a[0] + 10), y=int(box_a[1] + 10)))
        self.op_b.modal(self.ctx(self.win_b), _event('MOUSEMOVE', x=int(box_b[0] + 10), y=int(box_b[1] + 10)))
        self.assertEqual(shelf_empty.hovered, {7, 8})
        self.op_a.cancel(self.ctx(self.win_a))
        self.assertNotIn(1, shelf_empty._hover_at)
        self.assertEqual(shelf_empty.hovered, {8})
        self.assertNotIn(7, shelf_empty.places)
        self.assertNotIn(7, asset_shelf_add.places)
        self.assertIn(2, shelf_empty._hover_at)
        self.assertIn(8, shelf_empty.places)
        self.assertIn(8, asset_shelf_add.places)

    def test_draw_skips_window_and_area_walk_and_validates_against_draw_area(self):
        fail_walk = mock.Mock(side_effect=AssertionError("must not walk all windows/areas during shelf draw"))
        # Unhovered draw must not walk windows/areas or even inspect asset_shelf_add.matches.
        with mock.patch.object(asset_shelf_add.live_windows, "window_areas", fail_walk), \
                mock.patch.object(asset_shelf_add, "current", fail_walk), \
                mock.patch.object(asset_shelf_add, "matches", side_effect=fail_walk, create=True):
            self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
        box = shelf_empty.places[7][1]
        cx, cy = int(box[0] + box[2] / 2), int(box[1] + box[3] / 2)
        self.op_a.modal(self.ctx(self.win_a), _event('MOUSEMOVE', x=cx, y=cy))
        self.draw_shelf(self.win_a, self.area_a, ready=False, count=0)
        # Recovery checks the saved hover by window and validates directly against live area/region.
        with mock.patch.object(asset_shelf_add.live_windows, "window_areas", fail_walk), \
                mock.patch.object(asset_shelf_add, "current", fail_walk):
            self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
            self.assertEqual(shelf_empty.hovered, {7})
            # If the area is covered during refresh, hover does not restore.
            self.draw_shelf(self.win_a, self.area_a, ready=False, count=0)
            with mock.patch.object(asset_shelf_add, "_covered", lambda _area: True):
                self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
                self.assertEqual(shelf_empty.hovered, set())
            self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
        # If the area widens enough that the pointer falls outside the repainted button, hover drops cleanly.
        box = shelf_empty.places[7][1]
        self.op_a.modal(self.ctx(self.win_a), _event('MOUSEMOVE', x=int(box[0] + 4), y=int(box[1] + box[3] / 2)))
        with mock.patch.object(asset_shelf_add.live_windows, "window_areas", fail_walk), \
                mock.patch.object(asset_shelf_add, "current", fail_walk):
            self.draw_shelf(self.win_a, self.area_a, ready=False, count=0)
            self.area_a.width += 120
            self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
            self.assertEqual(shelf_empty.hovered, set())
        fail_walk.assert_not_called()

    def test_non_empty_draw_drops_saved_hover(self):
        self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
        box = shelf_empty.places[7][1]
        self.op_a.modal(self.ctx(self.win_a), _event('MOUSEMOVE', x=int(box[0] + 10), y=int(box[1] + 10)))
        self.draw_shelf(self.win_a, self.area_a, ready=False, count=0)
        self.draw_shelf(self.win_a, self.area_a, ready=True, count=2)
        self.assertNotIn(1, shelf_empty._hover_at)
        self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
        self.assertEqual(shelf_empty.hovered, set())

    def test_collapsing_shelf_invalidates_empty_button_and_blocks_click_at_former_spot(self):
        """E11 r3 MUST: collapsing hides rows while keeping header & enclosing area size; clicking the former
        Generate in Media Studio spot must not hit, consume, or open Media Studio."""
        self.area_a.width = 800
        self.area_a.height = 400
        self.area_a.sync_regions()
        with mock.patch.object(asset_shelf_add, "folds", lambda _area, _mode: True):
            self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
            self.draw_viewport(self.win_a, self.area_a)
            box = shelf_empty.places[7][1]
            cx, cy = int(box[0] + box[2] / 2), int(box[1] + box[3] / 2)
            self.assertEqual(asset_shelf_add.pill_at(1, cx, cy), (7, "empty"))
            # Hover the empty button, then collapse the shelf (rows hide, header moves down, area keeps same size).
            self.op_a.modal(self.ctx(self.win_a), _event('MOUSEMOVE', x=cx, y=cy))
            self.assertEqual(shelf_empty.hovered, {7})
            self.area_a.collapse(True)
            # Even before the viewport redraws, clicking the former spot must ignore the hidden rows' rectangle
            # while leaving the modal alive for the remaining collapsed header pills and tagging WINDOW to follow.
            self.assertEqual(self.op_a.modal(self.ctx(self.win_a), _event('LEFTMOUSE', 'PRESS', x=cx, y=cy)),
                             {'PASS_THROUGH'})
            self.assertEqual(self.op_a.modal(self.ctx(self.win_a), _event('LEFTMOUSE', 'RELEASE', x=cx, y=cy)),
                             {'PASS_THROUGH'})
            self.assertNotIn(7, shelf_empty.places)
            self.assertEqual(self.activated, [])
            # Now expand, repaint, collapse again, and let the viewport draw (rows draw does NOT run when collapsed).
            self.area_a.collapse(False)
            self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
            self.draw_viewport(self.win_a, self.area_a)
            box = shelf_empty.places[7][1]
            cx, cy = int(box[0] + box[2] / 2), int(box[1] + box[3] / 2)
            self.area_a.collapse(True)
            self.draw_viewport(self.win_a, self.area_a)
            self.assertNotIn(7, shelf_empty.places)
            self.assertEqual(shelf_empty.hovered, set())
            self.assertIsNone(asset_shelf_add.pill_at(1, cx, cy))
            self.assertEqual(self.op_a.modal(self.ctx(self.win_a), _event('LEFTMOUSE', 'PRESS', x=cx, y=cy)),
                             {'PASS_THROUGH'})
            self.assertEqual(self.op_a.modal(self.ctx(self.win_a), _event('LEFTMOUSE', 'RELEASE', x=cx, y=cy)),
                             {'PASS_THROUGH'})
            self.assertEqual(self.activated, [], "former empty-button spot must never open Media Studio when collapsed")
            # Remaining collapsed header chevron & pills stay clickable.
            fold_rect = dict(asset_shelf_add.places[7][1])[asset_shelf_add.FOLD]
            fx, fy = int(fold_rect[0] + fold_rect[2] / 2), int(fold_rect[1] + fold_rect[3] / 2)
            self.assertEqual(asset_shelf_add.pill_at(1, fx, fy), (7, asset_shelf_add.FOLD))
            # Expanding makes the button clickable again ONLY after the rows actually paint in the new generation.
            self.area_a.collapse(False)
            self.draw_viewport(self.win_a, self.area_a)
            self.assertIsNone(asset_shelf_add.pill_at(1, cx, cy), "not clickable before rows repaint")
            self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
            self.assertEqual(asset_shelf_add.pill_at(1, cx, cy), (7, "empty"))

    def test_partial_viewport_redraw_keeps_visible_empty_button_and_stale_rows_geometry_is_rejected(self):
        self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
        self.draw_viewport(self.win_a, self.area_a)
        box = shelf_empty.places[7][1]
        cx, cy = int(box[0] + box[2] / 2), int(box[1] + box[3] / 2)
        # Partial WINDOW-only redraw (e.g. 3D orbit) while rows stay visible keeps the painted empty button clickable.
        self.draw_viewport(self.win_a, self.area_a)
        self.assertEqual(asset_shelf_add.pill_at(1, cx, cy), (7, "empty"))
        # If rows change height without repainting yet, the stale button box is rejected until rows repaint.
        self.area_a.rows_region.height = 140
        self.area_a.sync_regions()
        self.assertIsNone(asset_shelf_add.pill_at(1, cx, cy))
        self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
        new_box = shelf_empty.places[7][1]
        self.assertEqual(asset_shelf_add.pill_at(1, int(new_box[0] + new_box[2] / 2), int(new_box[1] + new_box[3] / 2)),
                         (7, "empty"))
        # A stale generation stamp in places is ignored even while rows look visible.
        shelf_empty._generation[7] += 1
        self.assertIsNone(shelf_empty.hit(1, int(new_box[0] + new_box[2] / 2), int(new_box[1] + new_box[3] / 2)))

    def test_rows_geometry_growth_and_shrinkage_keep_empty_button_clickable_with_real_activate(self):
        """E11 r4/r5: simulated rows-height growth and shrinkage before WINDOW redraws (Blender's native Size notifier
        and C++ viewport invalidation are exercised in ``test_blender_asset_shelf_add``). Sweeping stale viewport
        pills evicts only the viewport placement, and clicking the fresh row button runs the real
        ``asset_shelf_add.activate()`` with the viewport placement absent and invokes the deferred Studio operator."""
        import contextlib
        self.area_a.width, self.area_a.height = 800, 400
        self.area_a.sync_regions()
        self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
        self.draw_viewport(self.win_a, self.area_a)
        old_pill = dict(asset_shelf_add.places[7][1])["studio"]
        timers, studio_calls, override_wins = [], [], []
        self.context.temp_override = lambda **kw: (override_wins.append(kw.get("window")) or contextlib.nullcontext())
        fake_ops = SimpleNamespace(
            angelo=SimpleNamespace(open_media_studio=lambda *args, **kwargs: studio_calls.append((args, kwargs))))
        fake_app = SimpleNamespace(
            timers=SimpleNamespace(register=lambda fn, first_interval=0.0: timers.append((fn, first_interval))))
        fake_media_shelf = SimpleNamespace(shelf_kind=lambda _win, _area: None)
        import angelo_agent
        # Unpatch setUp's activate stub so this test runs the real asset_shelf_add.activate() path end to end.
        for rows_height, label in ((160, "rows_grow"), (110, "rows_shrink")):
            with self.subTest(geometry=label):
                timers.clear()
                studio_calls.clear()
                override_wins.clear()
                asset_shelf_add.opened.clear()
                self.area_a.rows_region.height = rows_height
                self.area_a.sync_regions()
                # Rows repaint at the new height before WINDOW redraws: sync_header tags WINDOW immediately.
                vp_on_draw = self.area_a.window_region.redraws
                self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
                self.assertEqual(self.area_a.window_region.redraws, vp_on_draw + 1,
                                 "shelf_empty._draw() must sync_header() to move viewport pills on the same frame")
                new_box = shelf_empty.places[7][1]
                cx, cy = int(new_box[0] + new_box[2] / 2), int(new_box[1] + new_box[3] / 2)
                # Sweeping mouse over the old stale pill position evicts the viewport placement and tags WINDOW,
                # while keeping the fresh empty-shelf row button intact.
                vp_before = self.area_a.window_region.redraws
                self.op_a.modal(self.ctx(self.win_a),
                                _event('MOUSEMOVE', x=int(old_pill[0] + 10), y=int(old_pill[1] + 10)))
                self.assertNotIn(7, asset_shelf_add.places, "stale viewport placement must be evicted")
                self.assertEqual(self.area_a.window_region.redraws, vp_before + 1)
                self.assertIn(7, shelf_empty.places)
                # Clicking the visible Generate in Media Studio button with viewport placement ABSENT exercises the
                # real asset_shelf_add.activate() and schedules the deferred Media Studio operator call.
                with mock.patch.object(asset_shelf_add, "activate", self._real_activate), \
                        mock.patch.object(asset_shelf_add.bpy, "app", fake_app, create=True), \
                        mock.patch.object(asset_shelf_add.bpy, "ops", fake_ops, create=True), \
                        mock.patch.dict(sys.modules, {"angelo_agent.media_shelf": fake_media_shelf}), \
                        mock.patch.object(angelo_agent, "media_shelf", fake_media_shelf, create=True):
                    self.assertEqual(self.op_a.modal(self.ctx(self.win_a), _event('LEFTMOUSE', 'PRESS', x=cx, y=cy)),
                                     {'RUNNING_MODAL'})
                    self.assertEqual(self.op_a.modal(self.ctx(self.win_a), _event('LEFTMOUSE', 'RELEASE', x=cx, y=cy)),
                                     {'RUNNING_MODAL'})
                    self.assertEqual(len(timers), 1, "real activate() must register one deferred timer")
                    self.assertIsNone(timers[0][0]())
                self.assertEqual(asset_shelf_add.opened, ["3d"])
                self.assertEqual(studio_calls, [(('EXEC_DEFAULT',), {'kind': '3D'})])
                self.assertEqual(override_wins, [self.win_a])
                # When WINDOW redraws, pills follow the new header and the row button stays live.
                self.draw_viewport(self.win_a, self.area_a)
                new_pill = dict(asset_shelf_add.places[7][1])["studio"]
                self.assertGreaterEqual(new_pill[1], self.area_a.header_region.y + self.area_a.header_region.height)
                self.assertEqual(asset_shelf_add.pill_at(1, cx, cy), (7, "empty"))
                old_pill = new_pill
        asset_shelf_add.opened.clear()

    def test_evaluated_region_visibility_false_hides_pills_and_empty_button_despite_positive_dims(self):
        """E11 r5 MUST: when Blender marks shelf/header hidden (angelo_is_visible=False) while keeping positive RNA
        width/height, both drawing and hit testing treat them as hidden, pass clicks through, and never repaint pills
        beside the hidden header."""
        self.area_a.width, self.area_a.height = 800, 400
        self.area_a.rows_region.angelo_is_visible = True
        self.area_a.header_region.angelo_is_visible = True
        self.area_a.sync_regions()
        self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
        self.draw_viewport(self.win_a, self.area_a)
        pill_rect = dict(asset_shelf_add.places[7][1])["studio"]
        px, py = int(pill_rect[0] + pill_rect[2] / 2), int(pill_rect[1] + pill_rect[3] / 2)
        box = shelf_empty.places[7][1]
        ex, ey = int(box[0] + box[2] / 2), int(box[1] + box[3] / 2)
        self.assertEqual(asset_shelf_add.pill_at(1, px, py), (7, "studio"))
        self.assertEqual(asset_shelf_add.pill_at(1, ex, ey), (7, "empty"))
        self.op_a.modal(self.ctx(self.win_a), _event('MOUSEMOVE', x=ex, y=ey))
        self.assertEqual(shelf_empty.hovered, {7})

        # Short split overflow hides rows and dependent header without clearing header's positive RNA dimensions.
        self.area_a.rows_region.angelo_is_visible = False
        self.area_a.header_region.angelo_is_visible = False
        self.assertGreater(self.area_a.header_region.width, 1)
        self.assertGreater(self.area_a.header_region.height, 1)
        self.assertIsNone(asset_shelf_add.shelf_header(self.area_a))
        self.assertIsNone(asset_shelf_add.shelf_rows(self.area_a))

        # Before WINDOW redraws, clicking the old pill coordinates passes through, evicts cached targets,
        # and immediately tags WINDOW to clear the stale pills; with no targets left, release finishes modal.
        vp_before = self.area_a.window_region.redraws
        self.assertEqual(self.op_a.modal(self.ctx(self.win_a), _event('LEFTMOUSE', 'PRESS', x=px, y=py)),
                         {'PASS_THROUGH'})
        self.assertEqual(self.area_a.window_region.redraws, vp_before + 1,
                         "clicking stale overflow pill must immediately redraw WINDOW")
        self.assertEqual(self.op_a.modal(self.ctx(self.win_a), _event('LEFTMOUSE', 'RELEASE', x=px, y=py)),
                         {'FINISHED', 'PASS_THROUGH'})
        self.assertNotIn(7, asset_shelf_add.places)
        self.assertNotIn(7, shelf_empty.places)
        self.assertEqual(self.activated, [])

        # A subsequent WINDOW redraw must NOT repaint pills beside the hidden header despite positive header dims.
        self.draw_viewport(self.win_a, self.area_a)
        self.assertNotIn(7, asset_shelf_add.places)
        self.assertIsNone(asset_shelf_add.pill_at(1, px, py))
        self.assertIsNone(asset_shelf_add.pill_at(1, ex, ey))

        # shelf_empty._draw() also obeys evaluated visibility (even with positive rows dims, ready or loading).
        self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
        self.assertNotIn(7, shelf_empty.places)
        self.draw_shelf(self.win_a, self.area_a, ready=False, count=0)
        self.assertNotIn(1, shelf_empty._hover_at)

        # Restoring evaluated visibility brings pills and the empty-shelf button back cleanly.
        self.area_a.rows_region.angelo_is_visible = True
        self.area_a.header_region.angelo_is_visible = True
        self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
        self.draw_viewport(self.win_a, self.area_a)
        self.assertIn(7, asset_shelf_add.places)
        self.assertIn(7, shelf_empty.places)
        self.assertEqual(asset_shelf_add.pill_at(1, px, py), (7, "studio"))

    def test_hiding_shelf_then_closing_secondary_window_leaks_no_generation_or_state(self):
        """E11 r4 SHOULD: hiding a shelf (View -> Asset Shelf) and closing a secondary window leaves zero retired
        area entries in _generation, _painted, places, _retry_hover, tips, texts, hovered, or _hover_at."""
        self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
        self.draw_viewport(self.win_a, self.area_a)
        self.draw_shelf(self.win_b, self.area_b, ready=True, count=0)
        self.draw_viewport(self.win_b, self.area_b)
        box_b = shelf_empty.places[8][1]
        self.op_b.modal(self.ctx(self.win_b), _event('MOUSEMOVE', x=int(box_b[0] + 10), y=int(box_b[1] + 10)))
        self.assertIn(8, shelf_empty._generation)
        # Fully hide the shelf in secondary window B (View -> Asset Shelf), then close window B.
        self.area_b.header_region.height = 1
        self.area_b.rows_region.height = 1
        self.draw_viewport(self.win_b, self.area_b)
        self.op_b.cancel(self.ctx(self.win_b))
        for table in (shelf_empty._generation, shelf_empty._painted, shelf_empty.places, shelf_empty._retry_hover,
                      shelf_empty.tips, shelf_empty.texts, shelf_empty.hovered,
                      asset_shelf_add.places, asset_shelf_add._drawn_in, asset_shelf_add._drawn_header):
            self.assertNotIn(8, table)
        self.assertNotIn(2, shelf_empty._hover_at)
        # Primary window A remains intact.
        self.assertIn(7, shelf_empty.places)
        self.assertIn(7, shelf_empty._generation)
        # Also verify hiding + closing during an async refresh (suspend_hover) leaves no generation behind.
        area_c = _FakeArea(9, width=260, height=300)
        win_c = _FakeWindow(3, [area_c])
        self.wm.windows.append(win_c)
        self.register_area(win_c, area_c)
        op_c = self.start_modal(win_c)
        self.draw_shelf(win_c, area_c, ready=True, count=0)
        box_c = shelf_empty.places[9][1]
        op_c.modal(self.ctx(win_c), _event('MOUSEMOVE', x=int(box_c[0] + 10), y=int(box_c[1] + 10)))
        self.draw_shelf(win_c, area_c, ready=False, count=0)
        self.assertNotIn(9, shelf_empty._generation)
        area_c.header_region.height = 1
        area_c.rows_region.height = 1
        self.draw_viewport(win_c, area_c)
        op_c.cancel(self.ctx(win_c))
        for table in (shelf_empty._generation, shelf_empty._painted, shelf_empty.places, shelf_empty._retry_hover):
            self.assertNotIn(9, table)
        self.assertNotIn(3, shelf_empty._hover_at)

    def test_refresh_finishing_on_resize_frame_restores_hover_immediately_against_live_region(self):
        """E11 Option (a): hover validation checks the live area/region directly instead of viewport matches(), so
        when library loading finishes on a resize frame with the pointer still inside the repainted button, hover
        and tooltip restore immediately on the first ASSET_SHELF draw without waiting for WINDOW."""
        self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
        self.draw_viewport(self.win_a, self.area_a)
        box = shelf_empty.places[7][1]
        cx, cy = int(box[0] + box[2] / 2), int(box[1] + box[3] / 2)
        self.op_a.modal(self.ctx(self.win_a), _event('MOUSEMOVE', x=cx, y=cy))
        self.assertEqual(shelf_empty.hovered, {7})
        self.draw_shelf(self.win_a, self.area_a, ready=False, count=0)
        # Resize frame: area widens slightly while pointer stays inside the new button too.
        self.area_a.width += 20
        self.area_a.sync_regions()
        self.tipped.clear()
        self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
        new_box = shelf_empty.places[7][1]
        self.assertTrue(new_box[0] <= cx < new_box[0] + new_box[2])
        self.assertEqual(shelf_empty.hovered, {7})
        self.assertTrue(self.tipped)
        self.draw_viewport(self.win_a, self.area_a)
        self.assertEqual(shelf_empty.hovered, {7})

    def test_rows_visible_with_hidden_header_keeps_empty_button_live_starts_modal_hovers_and_activates(self):
        """E11 Option (a) MUST 3: when shelf rows stay visible while the header hides (short-split ~25 px band or
        screen.region_toggle), shelf_empty starts the passive modal via _ensure_input, survives WINDOW redraws,
        restores hover/tooltip without places/header, and opens Media Studio on click."""
        import contextlib
        asset_shelf_add.places.clear()
        asset_shelf_add._drawn_in.clear()
        asset_shelf_add._drawn_header.clear()
        self.area_a.width, self.area_a.height = 260, 120
        self.area_a.rows_region.angelo_is_visible = True
        self.area_a.header_region.angelo_is_visible = False
        self.area_a.sync_regions()

        # 1. With NO viewport pills in any area of the window, shelf_empty._draw() starts the passive modal.
        timers, modal_invokes, studio_calls = [], [], []
        self.context.temp_override = lambda **kw: contextlib.nullcontext()
        fake_app = SimpleNamespace(
            timers=SimpleNamespace(register=lambda fn, first_interval=0.0: timers.append((fn, first_interval))))
        fake_ops = SimpleNamespace(angelo=SimpleNamespace(
            asset_shelf_add_input=lambda mode: modal_invokes.append(mode),
            open_media_studio=lambda *args, **kwargs: studio_calls.append((args, kwargs))))
        fake_media_shelf = SimpleNamespace(shelf_kind=lambda _win, _area: None)
        import angelo_agent
        with mock.patch.object(asset_shelf_add, "_ensure_input", self._real_ensure_input), \
                mock.patch.object(asset_shelf_add.bpy, "app", fake_app, create=True), \
                mock.patch.object(asset_shelf_add.bpy, "ops", fake_ops, create=True), \
                mock.patch.object(asset_shelf_add.input_policy, "handler_running", lambda _w, _id: False):
            self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
            self.assertIn(7, shelf_empty.places)
            self.assertNotIn(7, asset_shelf_add.places)
            self.assertEqual(len(timers), 1, "shelf_empty._draw() must start passive modal when header is hidden")
            self.assertIsNone(timers[0][0]())
        self.assertEqual(modal_invokes, ['INVOKE_DEFAULT'])

        # 2. WINDOW redraw while header is hidden preserves shelf_empty.places (keep_empty=True).
        self.draw_viewport(self.win_a, self.area_a)
        self.assertNotIn(7, asset_shelf_add.places)
        self.assertIn(7, shelf_empty.places, "WINDOW redraw must not wipe shelf_empty while rows are visible")

        # 3. Hover and tooltip work and survive async library refresh with header still hidden.
        box = shelf_empty.places[7][1]
        cx, cy = int(box[0] + box[2] / 2), int(box[1] + box[3] / 2)
        self.assertEqual(asset_shelf_add.pill_at(1, cx, cy), (7, "empty"))
        self.assertEqual(self.op_a.modal(self.ctx(self.win_a), _event('MOUSEMOVE', x=cx, y=cy)), {'PASS_THROUGH'})
        self.assertEqual(shelf_empty.hovered, {7})
        self.draw_shelf(self.win_a, self.area_a, ready=False, count=0)
        self.tipped.clear()
        self.draw_shelf(self.win_a, self.area_a, ready=True, count=0)
        self.assertEqual(shelf_empty.hovered, {7}, "hover restores against live area/region without shelf header")
        self.assertTrue(self.tipped, "narrow-shelf tooltip fires while header is hidden")

        # 4. Click activates Media Studio through real asset_shelf_add.activate() with places empty.
        timers.clear()
        asset_shelf_add.opened.clear()
        with mock.patch.object(asset_shelf_add, "activate", self._real_activate), \
                mock.patch.object(asset_shelf_add.bpy, "app", fake_app, create=True), \
                mock.patch.object(asset_shelf_add.bpy, "ops", fake_ops, create=True), \
                mock.patch.dict(sys.modules, {"angelo_agent.media_shelf": fake_media_shelf}), \
                mock.patch.object(angelo_agent, "media_shelf", fake_media_shelf, create=True):
            self.assertEqual(self.op_a.modal(self.ctx(self.win_a), _event('LEFTMOUSE', 'PRESS', x=cx, y=cy)),
                             {'RUNNING_MODAL'})
            self.assertEqual(self.op_a.modal(self.ctx(self.win_a), _event('LEFTMOUSE', 'RELEASE', x=cx, y=cy)),
                             {'RUNNING_MODAL'})
            self.assertEqual(len(timers), 1)
            self.assertIsNone(timers[0][0]())
        self.assertEqual(asset_shelf_add.opened, ["3d"])
        self.assertEqual(studio_calls, [(('EXEC_DEFAULT',), {'kind': '3D'})])
        asset_shelf_add.opened.clear()

    def test_viewport_without_shelf_header_passes_draw_window_to_cleanup(self):
        """E11 r3 NIT 2 / r4 NIT: a shelf-less viewport's cleanup uses its known draw window and never enumerates
        _hover_at across other windows. Instruments _hover_at directly so the behavioral check reaches the base too."""
        class _NoScanDict(dict):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.scans = 0

            def items(self):
                self.scans += 1
                return super().items()

            def __iter__(self):
                self.scans += 1
                return super().__iter__()

            def keys(self):
                self.scans += 1
                return super().keys()

            def values(self):
                self.scans += 1
                return super().values()

        self.draw_shelf(self.win_b, self.area_b, ready=True, count=0)
        box_b = shelf_empty.places[8][1]
        self.op_b.modal(self.ctx(self.win_b), _event('MOUSEMOVE', x=int(box_b[0] + 10), y=int(box_b[1] + 10)))
        self.area_a.header_region.height = 1
        tracked = _NoScanDict(shelf_empty._hover_at)
        with mock.patch.object(shelf_empty, "_hover_at", tracked):
            self.draw_viewport(self.win_a, self.area_a)
            self.area_a.rows_region.height = 1
            self.draw_viewport(self.win_a, self.area_a)   # Fully shelf-less viewport cleanup must also never scan.
            self.assertEqual(tracked.scans, 0, "shelf-less viewport cleanup must never scan _hover_at across windows")
            self.assertIn(2, tracked, "other window's hover stays untouched")


if __name__ == "__main__":
    unittest.main()
