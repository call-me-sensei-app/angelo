# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The top bar labels Studio and Flows whenever they fit (``top_bar_fit``). No Blender.

2.2.0 issue this pins (test_blender_studio_discoverability): in Manual, Studio and Flows were icon-only in every
language at the default window, because ``compact`` reserved the width of every workspace tab (fifteen). The class:
room reserved for what gives way. Now the left side is the menus (read from the menu that draws them, Project too
while a project is open) and what the tab row needs at least (``template_ID_tabs``): the active tab, "+N" and the add
button; the other tabs go behind "+N". Covered, with the real catalogues and the canvas fonts' advances
(``test_native_chat_add_layout``'s model) at the widget font: the level is the least compaction that fits; the
reservation; and in Manual at a 1600 and a 1440 window at Resolution Scale 1, with fifteen workspaces, Studio and Flows
are labelled in all 21 languages. ``test_blender_workspace_tabs`` checks the estimate against the C++ row as drawn,
across scales and with a project open: nothing of the row is cut while the labels show.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import test_native_chat_add_layout as base
from angelo_agent import top_bar_fit  # noqa: E402

ADDON = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"


def chat_toggle():
    bpy = types.ModuleType("bpy")
    bpy.types = SimpleNamespace(Operator=object)
    handlers = types.ModuleType("bpy.app.handlers")
    handlers.persistent = lambda function: function
    bpy.app = SimpleNamespace(handlers=handlers)
    with mock.patch.dict(sys.modules, {"bpy": bpy, "bpy.types": bpy.types, "bpy.app": bpy.app,
                                       "bpy.app.handlers": handlers}):
        sys.modules.pop("angelo_agent.chat_toggle", None)
        import angelo_agent.chat_toggle as module
    return module


def constant(module, name):
    """A label constant (``NAME = n_("text")``) as its module declares it: the message the button translates."""
    tree = ast.parse((ADDON / module).read_text(encoding="utf-8"))
    value = next(node.value for node in tree.body if isinstance(node, ast.Assign)
                 and any(getattr(target, "id", None) == name for target in node.targets))
    return value.args[0].value


TOGGLE = chat_toggle()
CHAT, STUDIO, FLOWS = (constant("chat_toggle.py", "LABEL"), constant("studio_toggle.py", "LABEL"),
                       constant("flow_open.py", "TOP_BAR_LABEL"))
WORKSPACES = ("Director", "Media Studio", "Generation Flows", "Layout", "Modeling", "Sculpting", "UV Editing",
              "Texture Paint", "Shading", "Animation", "Rendering", "Compositing", "Geometry Nodes", "Scripting",
              "Video Editing")
WINDOWS = (1024, 1280, 1440, 1600, 1920)
MENUS = ("File", "Edit", "Render", "Window", "Help")   # TOPBAR_MT_editor_menus.menus() without a project open.
SCALES = (1.0, 1.25, 1.5, 2.0)
WIDGET = 11   # The widget font's points (Preferences > Interface > Text): drawn at that size times the scale.


def laid_out(code, window, scale, director=False, workspace="Media Studio"):
    translate = base.translator(code)
    unit = round(18.0 * scale) + 2 * max(1, round(scale))
    size = WIDGET * scale

    def text(value):
        return base.measure(value, size)

    def button(label):
        return TOGGLE.button_units(text(label), unit) * unit
    chat = translate(CHAT)
    labels = {"chat": chat + " Ctrl Alt N", "chat_short": chat, "studio": translate(STUDIO), "flows": translate(FLOWS),
              "mode": max((translate("Director"), translate("Manual")), key=len)}
    lefts = top_bar_fit.left_widths(text, [translate(name) for name in MENUS],
                                    None if director else workspace, unit, len(WORKSPACES))
    widths = top_bar_fit.right_widths(button, labels, director, unit)
    return lefts, widths, top_bar_fit.level_for(lefts, widths, window)


class TopBarFitTests(unittest.TestCase):
    def test_the_level_is_the_least_compaction_that_fits(self):
        widths = {0: 900, 1: 800, 2: 700, 3: 500, 4: 400}
        self.assertEqual(top_bar_fit.level_for(300, widths, 1300), 0)
        self.assertEqual(top_bar_fit.level_for(300, widths, 1050), 2)
        self.assertEqual(top_bar_fit.level_for(300, widths, 600), top_bar_fit.CHAT_ICON, "nothing fits: the last")
        lefts = {level: 700 if level < top_bar_fit.MENUS_FOLDED else 300 for level in range(8)}
        widths = {**widths, 5: 380, 6: 340, 7: 300}
        self.assertEqual(top_bar_fit.level_for(lefts, widths, 700), top_bar_fit.MENUS_FOLDED, "the menus fold")

    def test_the_plus_n_is_reserved_as_the_tab_row_reserves_it(self):
        """2.2.0 review N-a: the C++ reserves "+" and the number of all tabs; at exactly ten workspaces Python had
        reserved "+9"."""
        text = lambda value: 7 * len(value)   # noqa: E731
        self.assertEqual(top_bar_fit.left_width(text, (), "Layout", 20, 10) -
                         top_bar_fit.left_width(text, (), "Layout", 20, 9), 7, '"+10" is a digit wider than "+9"')

    def test_nothing_covers_blenders_menus_at_any_window_scale_or_language(self):
        """2.2.0 review T-S2, T-S4: at 1024 x 700 and Resolution Scale 2 or 4 the right side covered Blender's menus,
        and at 3-4 the last fold still overflowed (the active tab, "+N" and "+" cut). Every window, scale, language and
        mode: the chosen level's two sides fit the window. The only exceptions are windows narrower than the bar's
        least (every item at its last fold: Studio, Flows, Chat and the mode icons, the scene menu, the menus and the
        active tab behind their menus), listed here with how far they overflow (review N1: 1280 at 4 cut "+"; one
        more fold, SCENE_MENU, holds it)."""
        folded, short, exceptions = 0, 0, {}
        for code in base.LANGUAGE_CODES:
            for window in WINDOWS:
                for scale in SCALES + (3.0, 4.0):
                    for director in (False, True):
                        lefts, widths, level = laid_out(code, window, scale, director)
                        over = lefts[level] + widths[level] - window
                        with self.subTest(language=code, window=window, scale=scale, director=director):
                            if over > 0:   # Only where even the least does not fit: everything is at its last fold.
                                self.assertEqual(level, top_bar_fit.TAB_SHORT, (lefts[level], widths[level]))
                                key = (window, scale, "Director" if director else "Manual")
                                exceptions[key] = max(exceptions.get(key, 0), round(over))
                            if level < top_bar_fit.MENUS_FOLDED:
                                self.assertLessEqual(lefts[level] + widths[level], window, "the menus show whole")
                        folded += level >= top_bar_fit.MENUS_FOLDED
                        short += level == top_bar_fit.TAB_SHORT
        self.assertGreater(folded, 0, "the matrix has a window too narrow for the menus (1024 at 2)")
        self.assertGreater(short, 0, "the matrix has a window where the active tab gives way")
        # Measured 2026-11-27 (with the right side's gaps, the scene menu and 1.25-unit icon rows): a 1024-pixel
        # window at Resolution Scale 4 is 12.8 UI units; the bar's least in Manual is about 16 (overflow in px).
        self.assertEqual(sorted(exceptions), [(1024, 4.0, "Manual")], exceptions)

    def test_the_scene_menu_picks_a_scene_by_its_session_id_never_its_name(self):
        """2.2.0 review: wm.context_set_id took the scene by name, so a linked scene sharing a local scene's name (or
        a name with characters a path reads otherwise) picked the wrong one."""
        local = SimpleNamespace(name="Scene", name_full="Scene", session_uid=11)
        linked = SimpleNamespace(name="Scene", name_full="Scene [shot.blend]", session_uid=42)
        self.assertIs(top_bar_fit.scene_with_uid([local, linked], 42), linked)
        self.assertIs(top_bar_fit.scene_with_uid([local, linked], 11), local)
        self.assertIsNone(top_bar_fit.scene_with_uid([local, linked], 7), "removed since the menu was drawn")
        source = (ADDON / "director.py").read_text(encoding="utf-8")
        menu = source.split("class ANGELO_MT_top_bar_scenes", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("item.session_uid = scene.session_uid", menu)
        self.assertIn("text=scene.name_full", menu, "a linked scene's row names its library")
        self.assertNotIn("context_set_id", menu)

    def test_the_active_tab_gives_way_last(self):
        """Review T-S4: the tab row's active tab is the last to give way (``template_ID_tabs`` shortens it, then puts
        it behind "+N"): TAB_SHORT reserves the row without it, every earlier level with it."""
        text = lambda value: 7 * len(value)   # noqa: E731
        lefts = top_bar_fit.left_widths(text, ["File"], "Media Studio", 20, 15)
        self.assertEqual(lefts[top_bar_fit.SELECTOR_NARROW] - lefts[top_bar_fit.TAB_SHORT], 7 * 12 + 20)
        self.assertEqual(max(lefts), top_bar_fit.TAB_SHORT)

    def test_the_tab_row_reserves_the_active_tab_plus_n_and_add_never_every_tab(self):
        text = lambda value: 7 * len(value)   # noqa: E731
        bare = top_bar_fit.left_width(text, ["File"], None, 20)
        row = top_bar_fit.left_width(text, ["File"], "Layout", 20, 14)
        self.assertEqual(row - bare, 42 + 20 + 21 + 40 + 20 + 10, "the tab, '+14' with its arrow, '+', half a unit")
        self.assertLess(row, bare + sum(20 + text(name) + 32 for name in WORKSPACES), "never every tab")
        self.assertEqual(top_bar_fit.left_width(text, ["File", "Project"], None, 20) - bare, 7 * 7 + 20,
                         "an open project's menu counts (TOPBAR_MT_editor_menus.menus)")

    def test_manual_labels_studio_and_flows_at_the_common_windows_in_every_language(self):
        for code in base.LANGUAGE_CODES:
            for window in (1440, 1600):
                with self.subTest(language=code, window=window):
                    self.assertLess(laid_out(code, window, 1.0)[2], top_bar_fit.STUDIO_ICONS)

    def test_the_menus_list_project_while_a_project_is_open(self):
        """2.2.0 review N-d: what ``menu_labels`` reads, by behaviour: the menus ``TOPBAR_MT_editor_menus`` draws, the
        Project menu among them only while a project is open."""
        import types
        menus = types.SimpleNamespace(menus=lambda: ["TOPBAR_MT_file", "TOPBAR_MT_project"])
        fake = types.SimpleNamespace(types=types.SimpleNamespace(
            TOPBAR_MT_file=types.SimpleNamespace(bl_label="File"),
            TOPBAR_MT_project=types.SimpleNamespace(bl_label="Project")))
        topbar = types.SimpleNamespace(TOPBAR_MT_editor_menus=menus)
        translations = types.SimpleNamespace(pgettext_iface=lambda text: text)
        with unittest.mock.patch.dict(sys.modules, {"bpy": fake, "bl_ui.space_topbar": topbar,
                                                    "bpy.app.translations": translations}):
            fake.app = types.SimpleNamespace(translations=translations)
            self.assertEqual(top_bar_fit.menu_labels(), ["File", "Project"])
            menus.menus = lambda: ["TOPBAR_MT_file"]
            self.assertEqual(top_bar_fit.menu_labels(), ["File"])


if __name__ == "__main__":
    unittest.main()
