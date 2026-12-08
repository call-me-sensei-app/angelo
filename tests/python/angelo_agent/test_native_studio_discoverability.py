# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Media Studio and Generation Flows are discoverable (1.0.5), on a stand-in ``bpy``.

Before 1.0.5 Media Studio was reachable only through the editor-type menu, which Director never shows, and nothing in
the welcome or the empty chat named it. Covered: the Studio button's icon and which window it toggles
(``studio_toggle``); where it is drawn (Director's top bar beside Chat, the Angelo menu in both modes); the welcome's
Media Studio slide opens it and the welcome fits, in English, German and French (the real catalogues). The empty chat's generation suggestions are
``test_native_first_run``'s; the running app's proof is ``test_blender_studio_discoverability``.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import threading
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from blender_stand_in import StandIn

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(ROOT / "scripts/angelo"))
from angelo_agent import live_windows  # noqa: E402  Session keys for studio_toggle._opened.


def fake_bpy():
    bpy = types.ModuleType("bpy")
    bpy.types = SimpleNamespace(Operator=object, Menu=object)
    bpy.props = types.ModuleType("bpy.props")
    bpy.props.__getattr__ = lambda name: (lambda *args, **kwargs: None)   # Any property type: a placeholder.
    bpy.utils = SimpleNamespace(register_class=lambda cls: None, unregister_class=lambda cls: None)
    bpy.app = SimpleNamespace(translations=SimpleNamespace(pgettext_iface=lambda text, context=None: text))
    return {"bpy": bpy, "bpy.types": bpy.types, "bpy.props": bpy.props}


# flow_spec is imported here with flow_templates: patch.dict drops the modules first imported in the block when it
# exits, so a later import in a test would load a second flow_spec whose FlowError flow_templates never raises.
with mock.patch.dict(sys.modules, fake_bpy()):
    from angelo_agent import (chat_add_nav, chat_destinations, chosen_tools, flow_spec, flow_templates,
                              studio_host, studio_toggle, welcome_screen)
_ = chosen_tools  # Keep loaded outside test sys.modules patches so chat_add_nav.dispatch never parts it.


def area(kind, width, height, language=None):
    space = SimpleNamespace(language=language)
    return SimpleNamespace(type=kind, ui_type=kind, width=width, height=height, spaces=SimpleNamespace(active=space),
                           regions=[SimpleNamespace(type='WINDOW')])


def window(pointer, areas, scene="Scene"):
    return SimpleNamespace(as_pointer=lambda: pointer, session_uid=pointer, screen=SimpleNamespace(areas=areas), scene=scene)


class IconTests(unittest.TestCase):
    def test_filled_while_open_outlined_while_closed_with_the_spark_in_both(self):
        size = studio_toggle.ICON_SIZE
        filled, outline = studio_toggle.frame_icon(True), studio_toggle.frame_icon(False)
        self.assertEqual(len(filled), size * size * 4)
        coverage = [sum(pixels[3::4]) for pixels in (filled, outline)]
        self.assertGreater(coverage[0], coverage[1] * 1.5, "Open reads heavier at a glance, as Chat's bubble does")
        spark = ((size - 7) * size + (size - 7)) * 4 + 3   # The spark's centre pixel's alpha.
        self.assertEqual((filled[spark], outline[spark]), (1.0, 1.0))
        self.assertTrue(all(0.0 <= value <= 1.0 for value in filled + outline))


class WindowTests(unittest.TestCase):
    def setUp(self):
        studio_toggle._opened.clear()
        self.addCleanup(studio_toggle._opened.clear)

    def test_only_a_window_it_opened_is_toggled_and_a_closed_one_is_forgotten(self):
        studio = window(2, [area("CONSOLE", 900, 700, language="angelo_genai")])
        mine = window(3, [area("CONSOLE", 900, 700, language="angelo_genai")])
        main = window(1, [area("VIEW_3D", 1200, 800)])
        studio_toggle._opened.add(live_windows.Session(3))
        self.assertIs(studio_toggle.opened_window([main, studio, mine]), mine,
                      "A Studio the person placed in a layout is never closed from the button")
        self.assertIsNone(studio_toggle.opened_window([main, studio]), "Closed by the person: forgotten")
        self.assertEqual(studio_toggle._opened, set())

    def test_a_window_no_longer_showing_the_studio_is_forgotten(self):
        studio_toggle._opened.add(live_windows.Session(3))
        repurposed = window(3, [area("VIEW_3D", 900, 700)])
        self.assertIsNone(studio_toggle.opened_window([repurposed]))

    def test_the_largest_3d_view_is_copied_never_a_bar(self):
        small, large = area("VIEW_3D", 400, 300), area("VIEW_3D", 1200, 800)
        bar, chat = area("TOPBAR", 3000, 40), area("CONSOLE", 2000, 900, language="angelo")
        self.assertIs(studio_toggle.source_area(window(1, [bar, small, chat, large])), large)
        self.assertIs(studio_toggle.source_area(window(1, [bar, chat])), chat, "No 3D view: the largest editor")
        self.assertIsNone(studio_toggle.source_area(window(1, [bar])))


class WorkflowsTests(unittest.TestCase):
    """Workflows (1.0.6): Media Studio's third tab, opened by the one opener (``open_media_studio``) from the chat bar's
    + menu as a contextual entry (studio_entry_points.rst, sections 1-3)."""

    def test_workflows_is_a_tab_of_the_one_opener(self):
        self.assertEqual(studio_toggle.TABS["workflow"], "WORKFLOW", "Studio's own kind for the tab")
        source = (ADDON / "studio_toggle.py").read_text()
        operator = source.split("class ANGELO_OT_open_media_studio", 1)[1].split("\nclass ", 1)[0]
        self.assertIn('("WORKFLOW", "", "")', operator, "contextual entries select it")
        self.assertNotIn("studio_workflow_open", source, "no second opener")

    def test_the_plus_menu_row_follows_the_contract(self):
        source = (ADDON / "studio_toggle.py").read_text()
        register = source.split("\ndef register(", 1)[1].split("\ndef ", 1)[0]
        row = register.split('"workflows", WORKFLOWS_LABEL', 1)[1].split("))", 1)[0]
        for needed in ('glyph="workflow"', 'order=25', 'operator="angelo.open_media_studio"', '(("kind", "WORKFLOW"),)'):
            self.assertIn(needed, row)
        self.assertEqual(studio_toggle.WORKFLOWS_WHY,
                         "Ready-made runs in Media Studio, such as a character image made into separate 3D parts",
                         "the why line of studio_entry_points.rst, section 1, word for word")


class PlaceFromOwnWindowTests(unittest.TestCase):
    """Media Studio and flows open in windows with no 3D view (1.0.5); their Place buttons import into the scene the
    person works in, through a window that shows it."""

    def test_a_window_without_a_3d_view_imports_through_one_showing_its_scene(self):
        view = area("VIEW_3D", 1200, 800)
        studio_window = window(2, [area("CONSOLE", 900, 700, language="angelo_genai")])
        main = window(1, [area("TOPBAR", 1200, 30), view])
        elsewhere = window(3, [area("VIEW_3D", 800, 600)], scene="Another scene")
        context = SimpleNamespace(window_manager=SimpleNamespace(windows=[main, studio_window, elsewhere]))
        with mock.patch.object(studio_host.bpy, "context", context, create=True):
            self.assertEqual(studio_host.scene_view(main), (main, view), "its own 3D view first")
            self.assertEqual(studio_host.scene_view(studio_window), (main, view))
            alone = window(4, [area("CONSOLE", 900, 700)], scene="Unshown")
            context.window_manager.windows.append(alone)
            self.assertEqual(studio_host.scene_view(alone), (None, None), "never another scene's view")
            bare = SimpleNamespace(as_pointer=lambda: 5, session_uid=5, screen=None, scene="Scene")
            context.window_manager.windows.insert(0, bare)
            self.assertEqual(studio_host.scene_view(studio_window), (main, view), "a window without a screen is skipped")


class PlacementTests(unittest.TestCase):
    def test_studio_and_flows_beside_chat_in_both_modes_top_bar_and_in_the_angelo_menu(self):
        """Both modes reach both directly (maintainer, 1.0.5): no editor-type menu needed; compact when tight."""
        topbar = (ADDON / "director.py").read_text().split("\ndef draw_topbar(", 1)[1].split("\ndef ", 1)[0]
        chat = topbar.index("chat_toggle.draw(self.layout, context, level >= top_bar_fit.CHAT_SHORT")
        studio = topbar.index("studio_toggle.draw(self.layout, context, level >= top_bar_fit.STUDIO_ICONS)")
        flows = topbar.index("flow_open.draw_top_bar(self.layout, context, level >= top_bar_fit.STUDIO_ICONS)")
        self.assertLess(chat, studio, "Studio follows Chat")
        self.assertLess(studio, flows, "Flows follows Studio")
        self.assertNotIn("if active:", topbar[chat:flows], "the same buttons in Director and Manual")
        self.assertIn("top_bar_fit.level(context)", topbar[:chat])
        source = (ADDON / "top_bar_fit.py").read_text()
        self.assertIn("(FULL, CHAT_SHORT, NO_VIEW_LAYER, STUDIO_ICONS, CHAT_ICON, MENUS_FOLDED, MODE_ICON, SELECTOR_NARROW, "
                      "SCENE_MENU,\n TAB_SHORT) = range(10)", source,
                      "less important items give way first; Studio and Flows only lose their labels")
        source = (ADDON / "studio_toggle.py").read_text()
        entries = source.split("\ndef menu_entries(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn(".mode = 'OPEN'", entries, "A menu entry opens; only the button toggles")
        self.assertIn(".kind = 'AUTO'", entries, "the shared opener when it is registered")
        self.assertIn('layout.menu("ANGELO_MT_flows"', entries)
        self.assertIn('menu_entries(self.layout, "TOPBAR_MT_blender")', source.split("\ndef menu_item(", 1)[1])
        window = (ADDON / "director.py").read_text().split("\ndef window_menu(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn('studio_toggle.menu_entries(self.layout, "TOPBAR_MT_window")', window, "Window > Media Studio")
        self.assertIn("bpy.types.TOPBAR_MT_blender.prepend(menu_item)", source)
        self.assertIn("bpy.types.TOPBAR_MT_blender.remove(menu_item)", source)
        init = (ADDON / "__init__.py").read_text()
        self.assertIn("studio_toggle.register()", init)
        self.assertIn("studio_toggle.unregister()", init)

    def test_it_opens_a_window_and_never_rearranges_the_layout(self):
        source = (ADDON / "studio_toggle.py").read_text()
        window = source.split("\ndef new_window(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("bpy.ops.screen.area_dupli('INVOKE_DEFAULT')", window)
        opening = source.split("\ndef open_studio(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("created = new_window(window)", opening)
        self.assertIn("area = live_windows.areas(created)[0]\n    select_console(created, area, generative=True)", opening)
        self.assertIn("area.spaces.active.show_region_header = False", opening, "No stock header in its own window")
        self.assertNotIn("area_close", source.split("\ndef close_studio(", 1)[0], "Only its own window is closed")


class FlowTests(unittest.TestCase):
    def test_every_entry_point_lists_the_one_template_table(self):
        """1.0.5 folded the starter flows into ``flow_templates``: one table, never two (maintainer, 2026-10-23)."""
        ids = [entry["id"] for entry in flow_templates.listing()]
        self.assertEqual(ids[:2], ["image_to_3d", "image_reference_3d"])
        self.assertFalse((ADDON / "flow_starters.py").exists(), "the starter table is gone")
        for template_id in ("image_to_3d", "image_reference_3d"):
            flow, unresolved = flow_templates.instantiate(template_id, [])
            self.assertTrue(set(node["type"] for node in flow["nodes"]) <= set(flow_spec.NODE_TYPES))
            self.assertEqual(flow["nodes"][0]["type"], "IMAGE", "starts from the person's image")
            self.assertEqual(flow["nodes"][-1]["type"], "PLACE_IN_SCENE", "ends in the scene")
            self.assertFalse(any(node.get("connection_id") for node in flow["nodes"]), "no account connected: none named")
            self.assertTrue(unresolved, "its generator steps ask for an account")
        flow, _ = flow_templates.instantiate("image_to_3d", [])
        flow["nodes"].clear()
        self.assertTrue(flow_templates.instantiate("image_to_3d", [])[0]["nodes"], "the table is never edited")
        with self.assertRaises(flow_spec.FlowError):
            flow_templates.instantiate("nothing", [])
        for module in ("flow_open.py", "chat_destinations.py", "flow_nodes.py", "studio_workflows.py"):
            self.assertNotIn("flow_starters", (ADDON / module).read_text(), module)

    def test_flows_open_in_their_own_window_reused_for_the_next(self):
        source = (ADDON / "flow_open.py").read_text()
        show = source.split("\ndef show(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("target = flow_window(live_windows.every_window(bpy.context.window_manager))", show)
        self.assertIn("studio_toggle.new_window(window, NOT_OPENED)", show)
        self.assertIn("area.ui_type = flow_nodes.TREE", show)
        created = source.split("\ndef from_template(", 1)[1].split("\nclass ", 1)[0]
        self.assertIn("flow_tree.write_flow(tree, flow)", created)
        self.assertIn("_show_or_remove(window, tree)", created)
        guard = source.split("\ndef _show_or_remove(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("bpy.data.node_groups.remove(tree)", guard, "a flow no window can show isn't left in the file")
        menu = source.split("class ANGELO_MT_flows", 1)[1].split("\ndef ", 1)[0]
        for needed in ("NEW", "TEMPLATES", "draw_templates(layout)", "YOURS"):
            self.assertIn(needed, menu)
        self.assertNotIn("Workflows", menu, "one route per view: Workflows is the + menu's and Studio's own tab")
        add_menu = source.split("class ANGELO_MT_flow_templates", 1)[1].split("\nclass ", 1)[0]
        self.assertIn("draw_templates(self.layout)", add_menu, "the Node Editor's Add menu lists the same templates")
        self.assertIn("flow_templates.listing()", source.split("\ndef draw_templates(", 1)[1].split("\nclass ", 1)[0])


class View:
    """Measures as a proportional font roughly does; wraps greedily (enough to compare layouts)."""
    _font = _mono = 0

    def measure(self, text, size, font):
        return len(text) * size * 0.55

    def elide(self, text, width, size, font=0):
        return text

    def wrap(self, text, width, size, font):
        lines, line = [], ""
        for word in text.split():
            trial = (line + " " + word).strip()
            if line and self.measure(trial, size, font) > width:
                lines.append((line, 0))
                line = word
            else:
                line = trial
        return lines + [(line, 0)]


def catalogue(code):
    from i18n import po
    if code == "en":
        return {}
    _, entries = po.read(str(ROOT / "locale/angelo/po" / (code + ".po")))
    return {(entry.ctxt, entry.id): entry.str for entry in entries if entry.str}


class WelcomeCardTests(unittest.TestCase):
    """The welcome's Media Studio entry is its slideshow's second slide since 1.0.5 (``welcome_slides``; the
    slideshow's own rules are ``test_native_welcome_slides``)."""

    def plan(self, code, width=1100, height=860, slide=1):
        table = catalogue(code)

        def iface(text, context=""):
            return table.get((context or "", text)) or table.get(("", text)) or text
        patches = [mock.patch.object(welcome_screen, "iface_", iface),
                   mock.patch.object(welcome_screen.welcome_slides, "iface_", iface),
                   mock.patch.object(welcome_screen, "shortcut_keys", lambda: ["Ctrl", "Alt", "M"])]
        for patch in patches:
            patch.start()
        try:
            return welcome_screen.layout(View(), width, height, 1.0, slide=slide)
        finally:
            for patch in patches:
                patch.stop()

    def test_the_media_studio_slide_opens_media_studio(self):
        plan = self.plan("en")
        (rect,) = [rect for rect, action, value in plan["hits"] if (action, value) == ("slide_try", "studio")]
        x, y, w, h = plan["card"]
        self.assertTrue(x <= rect[0] and rect[0] + rect[2] <= x + w and y <= rect[1] and rect[1] + rect[3] <= y + h)
        intro = (ADDON / "intro.py").read_text()
        self.assertIn('if action == "slide_try":\n            welcome_slides.open_feature(context.window, value)', intro)
        slides = (ADDON / "welcome_slides.py").read_text()
        self.assertIn('"studio": _open_studio', slides)

    def test_fits_in_english_german_and_french(self):
        # At the person's scale, never shrunk (welcome_screen.layout, 2.2.0): it fits its view or scrolls, the Media
        # Studio card reachable either way (test_native_welcome_screen_fit holds every language and scale).
        for code in ("en", "de", "fr"):
            for width, height in ((1100, 860), (900, 700)):
                with self.subTest(code=code, size=(width, height)):
                    plan = self.plan(code, width, height)
                    self.assertEqual(plan["scale"], 1.0)
                    self.assertTrue(plan["height"] <= height - 32 * plan["scale"] or plan["scroll"]["most"] > 0)
                    self.assertTrue(any((action, value) == ("slide_try", "studio")   # On screen or scrolled to.
                                        for _, action, value in plan["focus_hits"]))

    def test_the_switch_line_and_its_keys_sit_above_the_slideshow(self):
        for code in ("en", "de", "fr"):
            plan = self.plan(code)
            box = plan["slides"]
            keys = [op[1] for op in plan["ops"] if op[0] == "keycap"]
            self.assertTrue(keys, code)
            for rect in keys:
                self.assertGreater(rect[1], box[1] + box[3], code)


class ToggleStudioOpenTests(unittest.TestCase):
    """Q4-3: ``angelo.toggle_studio(mode='OPEN')`` (registered by ``studio_toggle.register()`` for + ▸ Create ▸
    Media Studio and menu fallbacks) routes through ``open_media_studio`` and raises an already-open Studio window in
    place via ``Window.angelo_raise`` (``wm_window_raise``), keeping its live window, bounds, area address, Expand
    prompt draft and in-flight AI Enhance state."""

    def setUp(self):
        self.views = {}
        self.closed = []
        self.raised = []
        self.opened_from = None
        self.redraws = 0
        self.manual = False
        self.tab_calls = []
        self.made = 0
        self.fail_open = None
        self.native_raise = True
        self.active_window = None
        self.main = self._window(1, [self._area(10, "VIEW_3D")], bounds=(0, 0, 1440, 900))
        self.active_window = self.main
        self.windows = [self.main]
        self.context = SimpleNamespace(window=self.main, area=self.main.screen.areas[0],
                                       window_manager=SimpleNamespace(windows=self.windows))
        studio = types.ModuleType("angelo_agent.studio")
        studio.is_studio = lambda a: getattr(a, "studio", False)
        studio.view = lambda a: self.views.setdefault(a.as_pointer(), {"kind": "IMAGE", "prompt": ""})
        studio.select_tab = lambda state, kind: state.update(kind=kind, focus=None)
        chat_toggle = types.ModuleType("angelo_agent.chat_toggle")
        chat_toggle.redraw_top_bars = self._redraw_top_bars
        noop = SimpleNamespace(register=lambda: None, unregister=lambda: None)
        tabs = SimpleNamespace(
            show=self._workspace_show, active=lambda *args: False,
            in_manual=lambda window: self.manual, tab=lambda kind: None,
            register=lambda: None, unregister=lambda: None,
        )
        layout_after = SimpleNamespace(busy=lambda: False, run_after=lambda *args: None, again=lambda *args, **kw: None)
        fakes = {
            "studio": studio, "studio_workspaces": tabs, "chat_toggle": chat_toggle, "layout_after": layout_after,
            "flow_open": noop, "chrome_guard": noop, "asset_browser_entry": noop,
        }
        topbar_menu = SimpleNamespace(prepend=lambda fn: None, remove=lambda fn: None)
        patches = [
            mock.patch.dict(sys.modules, {"angelo_agent." + name: fake for name, fake in fakes.items()}),
            mock.patch.object(studio_toggle.bpy, "context", self.context, create=True),
            mock.patch.object(studio_toggle.bpy.types, "TOPBAR_MT_blender", topbar_menu, create=True),
            mock.patch.object(studio_toggle, "is_studio", lambda a: getattr(a, "studio", False)),
            mock.patch.object(studio_toggle, "open_studio", self._open_studio),
            mock.patch.object(studio_toggle, "close_studio", self._close_studio),
            mock.patch.object(studio_toggle, "shown_this_session", set()),
        ]
        package = sys.modules.get("angelo_agent")
        if package is not None:
            patches += [mock.patch.object(package, name, fake, create=True) for name, fake in fakes.items()]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        studio_toggle._opened.clear()
        self.addCleanup(studio_toggle._opened.clear)

    def _area(self, pointer, kind="VIEW_3D", studio=False):
        node = SimpleNamespace(as_pointer=lambda: pointer, session_uid=pointer, type=kind, ui_type=kind, studio=studio, redraws=0)
        node.tag_redraw = lambda: setattr(node, "redraws", node.redraws + 1)
        return node

    def _window(self, pointer, areas, bounds=(100, 100, 900, 700), with_raise=None):
        suite = self
        can_raise = self.native_raise if with_raise is None else with_raise

        class FakeWindow:
            def __init__(self):
                self.screen = SimpleNamespace(areas=areas)
                self.x, self.y, self.width, self.height = bounds

            def as_pointer(self):
                return pointer

            session_uid = property(lambda self: self.as_pointer())   # This branch keys by session number.

            @property
            def angelo_is_active(self):
                return suite.active_window is self

        win = FakeWindow()
        if can_raise:
            def angelo_raise():
                suite.raised.append(win)
                suite.active_window = win
                return True
            win.angelo_raise = angelo_raise
        return win

    def _redraw_top_bars(self):
        self.redraws += 1

    def _workspace_show(self, win, home, toggle=False):
        if not self.manual:
            return False
        self.tab_calls.append((win, home, toggle))
        return True

    def _open_studio(self, win):
        if self.fail_open is not None:
            raise self.fail_open
        self.made += 1
        # A newly duplicated window inherits the caller's bounds (as screen.area_dupli does).
        bounds = (win.x, win.y, win.width, win.height)
        created = self._window(100 + self.made, [self._area(1000 + self.made, "CONSOLE", studio=True)], bounds=bounds)
        self.windows.append(created)
        studio_toggle._opened.add(live_windows.uid(created))
        self.opened_from = win
        self.active_window = created
        return created

    def _close_studio(self, win):
        for a in getattr(win.screen, "areas", ()):
            self.views.pop(a.as_pointer(), None)
        self.windows.remove(win)
        studio_toggle._opened.discard(live_windows.uid(win))
        self.closed.append(win.as_pointer())

    def _run_toggle(self, mode="OPEN", win=None):
        op = studio_toggle.ANGELO_OT_toggle_studio()
        op.mode = mode
        reports = []
        op.report = lambda level, message: reports.append((level, message))
        target = self.context.window if win is None else win
        self.context.window = target
        ctx = SimpleNamespace(window=target, area=target.screen.areas[0] if target and target.screen else None,
                              window_manager=self.context.window_manager)
        return op.execute(ctx), reports

    def _dispatch_registered_plus_media_studio(self, win):
        """Register the actual ``studio_toggle`` + menu entries and dispatch ``media_studio`` via ``chat_add_nav``."""
        saved = dict(chat_destinations._features)
        self.addCleanup(lambda: (chat_destinations._features.clear(), chat_destinations._features.update(saved)))
        studio_toggle.register()
        self.addCleanup(studio_toggle.unregister)
        entry = next(item for item in chat_destinations.entries() if item["value"] == "media_studio")
        results = []

        def toggle_studio(_exec_ctx="INVOKE_DEFAULT", _undo=False, **kwargs):
            result, reports = self._run_toggle(mode=kwargs.get("mode", "TOGGLE"), win=win)
            results.append((result, reports, kwargs))
            return result

        fake_ops = SimpleNamespace(toggle_studio=toggle_studio)
        grant_guard = types.ModuleType("angelo_agent.grant_guard")
        grant_guard.clicked = lambda: fake_ops
        bpy_stub = types.ModuleType("bpy")
        bpy_stub.ops = SimpleNamespace(angelo=fake_ops)
        controller = SimpleNamespace(version=0)
        state = {"popover": {"kind": "add", "rows": [entry], "entries": [entry]}}
        ctx = SimpleNamespace(window=win, area=win.screen.areas[0], window_manager=self.context.window_manager)
        package = sys.modules.get("angelo_agent")
        with mock.patch.dict(sys.modules, {"bpy": bpy_stub, "angelo_agent.grant_guard": grant_guard}), \
                mock.patch.object(package, "grant_guard", grant_guard, create=True):
            chat_add_nav.dispatch(ctx, controller, state, "popup_add_open", "media_studio")
        self.assertNotIn("popover", state)
        self.assertEqual(len(results), 1)
        return results[0]

    def test_plus_create_media_studio_raises_in_place_keeping_bounds_identity_and_expand_draft(self):
        first = studio_toggle.open_media_studio("3d", self.main)
        orig_area = first.screen.areas[0]
        first.x, first.y, first.width, first.height = 320, 180, 960, 720   # User moved and resized Studio.
        self.views[orig_area.as_pointer()].update(
            kind="3D", prompt="a ceramic fox", references=[{"id": "ref1"}], folder="PROPS",
            models={"3D": ("fal", "trellis")}, selection=(0, 5), video_duration="5",
            prompt_dialog={"enhanced": False}, expanded_prompt="a ceramic fox with gold glaze",
            field_focus="expanded_prompt", caret=29,
        )
        self.active_window = self.main   # Focus moved back to main window.
        self.redraws = 0
        orig_area.redraws = 0
        with mock.patch.object(studio_toggle, "open_media_studio", wraps=studio_toggle.open_media_studio) as spy:
            result, reports, kwargs = self._dispatch_registered_plus_media_studio(self.main)
        self.assertEqual((result, reports, kwargs), ({'FINISHED'}, [], {"mode": "OPEN"}))
        spy.assert_called_once_with(None, self.main)
        self.assertEqual(self.raised, [first], "Native raise called on the existing Studio window")
        self.assertEqual(self.closed, [], "Never closes or recreates an open Studio window")
        self.assertEqual(self.made, 1, "No replacement window opened")
        front = studio_toggle.opened_window(self.windows)
        self.assertIs(front, first, "Exact same Studio window identity")
        self.assertIs(front.screen.areas[0], orig_area, "Exact same live Studio area pointer")
        self.assertTrue(front.angelo_is_active)
        self.assertFalse(self.main.angelo_is_active)
        self.assertEqual((front.x, front.y, front.width, front.height), (320, 180, 960, 720),
                         "User-set window placement and size preserved")
        kept = self.views[orig_area.as_pointer()]
        self.assertEqual(kept["kind"], "3D")
        self.assertEqual(kept["prompt"], "a ceramic fox")
        self.assertEqual(kept["prompt_dialog"], {"enhanced": False}, "Unapplied Expand editor stays open")
        self.assertEqual(kept["expanded_prompt"], "a ceramic fox with gold glaze", "Unapplied draft kept")
        self.assertEqual(kept["field_focus"], "expanded_prompt")
        self.assertEqual(kept["references"], [{"id": "ref1"}])
        self.assertEqual(kept["folder"], "PROPS")
        self.assertEqual(kept["models"], {"3D": ("fal", "trellis")})
        self.assertGreater(orig_area.redraws, 0)
        self.assertGreater(self.redraws, 0)

    def test_open_mode_raises_existing_studio_when_popped_out_chat_is_focused_preserving_bounds(self):
        first = studio_toggle.open_media_studio("video", self.main)
        orig_area = first.screen.areas[0]
        first.x, first.y, first.width, first.height = 120, 200, 1024, 768
        self.views[orig_area.as_pointer()].update(
            kind="VIDEO", prompt="orbit shot", video_first="/tmp/frame1.png",
            prompt_dialog={"enhanced": False}, expanded_prompt="orbit shot slow pan",
        )
        popped_chat = self._window(2, [self._area(20, "CONSOLE")], bounds=(1100, 100, 360, 700))
        self.windows.append(popped_chat)
        self.active_window = popped_chat
        self.redraws = 0
        result, reports, _ = self._dispatch_registered_plus_media_studio(popped_chat)
        self.assertEqual((result, reports), ({'FINISHED'}, []))
        self.assertEqual(self.raised, [first])
        self.assertEqual(self.closed, [])
        self.assertEqual(self.made, 1)
        front = studio_toggle.opened_window(self.windows)
        self.assertIs(front, first)
        self.assertTrue(front.angelo_is_active)
        self.assertFalse(popped_chat.angelo_is_active)
        self.assertEqual((front.x, front.y, front.width, front.height), (120, 200, 1024, 768),
                         "Never replaced with the narrow popped-out Chat window's bounds")
        kept = self.views[orig_area.as_pointer()]
        self.assertEqual((kept["kind"], kept["prompt"], kept["video_first"], kept["expanded_prompt"]),
                         ("VIDEO", "orbit shot", "/tmp/frame1.png", "orbit shot slow pan"))
        self.assertEqual(kept["prompt_dialog"], {"enhanced": False})
        self.assertGreater(self.redraws, 0)

    def test_open_mode_from_inside_studio_keeps_window_in_place(self):
        first = studio_toggle.open_media_studio("3d", self.main)
        self.views[first.screen.areas[0].as_pointer()].update(prompt="keep me", prompt_dialog={"enhanced": False})
        first.screen.areas[0].redraws = 0
        self.redraws = 0
        result, reports = self._run_toggle("OPEN", win=first)
        self.assertEqual((result, reports), ({'FINISHED'}, []))
        self.assertEqual(self.closed, [], "Already frontmost: never closed or recreated")
        self.assertEqual(self.raised, [], "Already focused: no redundant raise")
        self.assertIs(studio_toggle.opened_window(self.windows), first)
        self.assertEqual(self.views[first.screen.areas[0].as_pointer()]["prompt"], "keep me")
        self.assertEqual(self.views[first.screen.areas[0].as_pointer()]["prompt_dialog"], {"enhanced": False})
        self.assertGreater(first.screen.areas[0].redraws, 0)
        self.assertGreater(self.redraws, 0)

    def test_open_mode_when_no_studio_is_open_opens_fresh_window(self):
        result, reports = self._run_toggle("OPEN", win=self.main)
        self.assertEqual((result, reports), ({'FINISHED'}, []))
        created = studio_toggle.opened_window(self.windows)
        self.assertIsNotNone(created)
        self.assertIs(self.opened_from, self.main)
        self.assertEqual([w.as_pointer() for w in self.windows], [self.main.as_pointer(), created.as_pointer()])
        self.assertGreater(self.redraws, 0)

    def test_toggle_mode_opens_when_closed_and_closes_when_open(self):
        result, reports = self._run_toggle("TOGGLE", win=self.main)
        self.assertEqual((result, reports), ({'FINISHED'}, []))
        created = studio_toggle.opened_window(self.windows)
        self.assertIsNotNone(created)
        self.assertEqual(self.redraws, 1)
        result, reports = self._run_toggle("TOGGLE", win=self.main)
        self.assertEqual((result, reports), ({'FINISHED'}, []))
        self.assertEqual(self.closed, [created.as_pointer()])
        self.assertIsNone(studio_toggle.opened_window(self.windows))
        self.assertEqual(self.windows, [self.main])
        self.assertEqual(self.redraws, 2)

    def test_open_mode_raises_only_angelo_studio_and_leaves_users_own_studio_alone(self):
        user_studio = self._window(2, [self._area(20, "CONSOLE", studio=True)])
        self.views[20] = {"kind": "IMAGE", "prompt": "user own layout"}
        self.windows.append(user_studio)
        angelo_studio = studio_toggle.open_media_studio("workflow", self.main)
        self.views[angelo_studio.screen.areas[0].as_pointer()].update(prompt="character parts")
        other = self._window(3, [self._area(30, "VIEW_3D")])
        self.windows.append(other)
        self.active_window = self.main
        result, reports = self._run_toggle("OPEN", win=self.main)
        self.assertEqual((result, reports), ({'FINISHED'}, []))
        front = studio_toggle.opened_window(self.windows)
        self.assertIs(front, angelo_studio)
        self.assertEqual(self.raised, [angelo_studio])
        self.assertEqual(self.closed, [])
        self.assertEqual(self.views[20], {"kind": "IMAGE", "prompt": "user own layout"})
        kept = self.views[front.screen.areas[0].as_pointer()]
        self.assertEqual((kept["kind"], kept["prompt"]), ("WORKFLOW", "character parts"))

    def test_existing_studio_stays_intact_when_native_raise_is_unavailable(self):
        for case, with_raise, return_value in (("mixed_build_no_attr", False, None),
                                               ("no_native_handle_false", True, False)):
            with self.subTest(case=case):
                studio_toggle._opened.clear()
                self.windows[:] = [self.main]
                self.views.clear()
                self.closed.clear()
                self.raised.clear()
                self.native_raise = with_raise
                first = studio_toggle.open_media_studio("3d", self.main)
                if return_value is False:
                    first.angelo_raise = lambda: False
                orig_area = first.screen.areas[0]
                first.x, first.y, first.width, first.height = 240, 140, 980, 740
                self.views[orig_area.as_pointer()].update(
                    prompt="keep draft", prompt_dialog={"enhanced": False},
                    expanded_prompt="unapplied expand draft", enhancing=True,
                )
                result, reports = self._run_toggle("OPEN", win=self.main)
                self.assertEqual((result, reports), ({'FINISHED'}, []))
                self.assertEqual(self.closed, [], "Never destroy/reopen an existing Studio when raise is unavailable")
                front = studio_toggle.opened_window(self.windows)
                self.assertIs(front, first)
                self.assertIs(front.screen.areas[0], orig_area)
                self.assertEqual((front.x, front.y, front.width, front.height), (240, 140, 980, 740))
                kept = self.views[orig_area.as_pointer()]
                self.assertEqual((kept["kind"], kept["prompt"], kept["expanded_prompt"]),
                                 ("3D", "keep draft", "unapplied expand draft"))
                self.assertEqual(kept["prompt_dialog"], {"enhanced": False})
                self.assertTrue(kept["enhancing"])

    def test_manual_mode_and_error_guards(self):
        self.manual = True
        self.assertEqual(self._run_toggle("OPEN", win=self.main), ({'FINISHED'}, []))
        self.assertEqual(self._run_toggle("TOGGLE", win=self.main), ({'FINISHED'}, []))
        self.assertEqual(self.tab_calls, [(self.main, "studio", False), (self.main, "studio", True)])
        self.assertEqual(len(self.windows), 1)
        self.manual = False
        # Missing context.window cancels cleanly.
        op = studio_toggle.ANGELO_OT_toggle_studio()
        op.mode = "OPEN"
        op.report = lambda *args: None
        self.assertEqual(op.execute(SimpleNamespace(window=None, window_manager=self.context.window_manager)),
                         {'CANCELLED'})
        # Studio window between screens cancels silently without closing.
        transient = SimpleNamespace(as_pointer=lambda: 77, session_uid=77, screen=None)
        self.windows.append(transient)
        studio_toggle._opened.add(live_windows.Session(77))
        self.assertEqual(self._run_toggle("OPEN", win=self.main), ({'CANCELLED'}, []))
        self.assertEqual(self.closed, [])
        self.windows.remove(transient)
        studio_toggle._opened.discard(live_windows.Session(77))
        # RuntimeError from open_media_studio reports an error and cancels.
        self.fail_open = RuntimeError(studio_toggle.NOT_OPENED)
        result, reports = self._run_toggle("OPEN", win=self.main)
        self.assertEqual(result, {'CANCELLED'})
        self.assertEqual(reports, [({'ERROR'}, studio_toggle.NOT_OPENED)])


class StudioRaiseProductionTests(unittest.TestCase):
    """Production ``studio.select_tab``, ``studio_input`` modal, ``studio.pump``, and ``studio_toggle`` together
    against ``StandIn``: contextual tab-switch popover dismissal, real Enhance pump delivery, and non-destructive
    unavailable-raise handling."""

    def setUp(self):
        self.stand_in = StandIn(("studio", "studio_toggle", "studio_input", "studio_views",
                                 "chat_add_nav", "chat_destinations"))
        self.stand_in.__enter__()
        import bpy
        from angelo_agent import chat_add_nav, chat_destinations, studio, studio_input, studio_toggle, studio_views
        self.bpy = bpy
        self.studio = studio
        self.studio_input = studio_input
        self.studio_toggle = studio_toggle
        self.studio_views = studio_views
        self.chat_add_nav = chat_add_nav
        self.chat_destinations = chat_destinations
        self.closed = []
        self.raised = []
        self.active_window = None

        class FakeArea:
            def __init__(self, ptr, is_studio=False):
                self._ptr = ptr
                self.type = "CONSOLE" if is_studio else "VIEW_3D"
                self.ui_type = self.type
                self.x = self.y = 0
                self.width, self.height = 960, 720
                self.spaces = SimpleNamespace(active=SimpleNamespace(language="angelo_genai" if is_studio else ""))
                self.regions = [SimpleNamespace(type="WINDOW", x=0, y=0, width=960, height=720)]
                self.redraws = 0

            def as_pointer(self):
                return self._ptr

            session_uid = property(lambda self: self.as_pointer())   # This branch keys by session number.

            def tag_redraw(self):
                self.redraws += 1

        suite = self

        class FakeWin:
            def __init__(self, ptr, areas, bounds=(120, 140, 960, 720), raise_mode="true"):
                self._ptr = ptr
                self.screen = SimpleNamespace(areas=areas)
                self.x, self.y, self.width, self.height = bounds
                if raise_mode != "absent":
                    def angelo_raise():
                        suite.raised.append(self)
                        if raise_mode == "true":
                            suite.active_window = self
                            return True
                        return False
                    self.angelo_raise = angelo_raise

            def as_pointer(self):
                return self._ptr

            session_uid = property(lambda self: self.as_pointer())   # This branch keys by session number.

            @property
            def angelo_is_active(self):
                return suite.active_window is self

        self._Area = FakeArea
        self._Win = FakeWin
        self.main = FakeWin(1, [FakeArea(10)], bounds=(0, 0, 1440, 900))
        self.studio_area = FakeArea(1001, is_studio=True)
        self.studio_win = FakeWin(101, [self.studio_area], bounds=(320, 180, 960, 720))
        self.active_window = self.main
        self.windows = [self.main, self.studio_win]
        bpy.context.window = self.main
        bpy.context.window_manager = SimpleNamespace(windows=self.windows)
        bpy.data.screens = [self.main.screen, self.studio_win.screen]
        studio_toggle._opened.clear()
        studio_toggle._opened.add(live_windows.uid(self.studio_win))
        studio._enabled = True
        studio._jobs = None
        studio._enhancements.clear()
        studio._enhancement_connections.clear()
        while not studio._enhancement_events.empty():
            studio._enhancement_events.get_nowait()

        saved_features = dict(chat_destinations._features)
        self.addCleanup(lambda: (chat_destinations._features.clear(), chat_destinations._features.update(saved_features)))

        def fake_close(win):
            self.closed.append(win.as_pointer())
            raise AssertionError("open_media_studio must never close an existing Studio window")

        topbar_menu = SimpleNamespace(prepend=lambda fn: None, remove=lambda fn: None)
        self.patches = [
            mock.patch.object(bpy.types, "TOPBAR_MT_blender", topbar_menu, create=True),
            mock.patch.object(studio_toggle, "is_studio", studio.is_studio),
            mock.patch.object(studio_toggle, "close_studio", fake_close),
            mock.patch("angelo_agent.studio_workspaces.in_manual", return_value=False),
            mock.patch("angelo_agent.studio_workspaces.show", return_value=False),
            mock.patch("angelo_agent.chat_toggle.redraw_top_bars", lambda: None),
            mock.patch("angelo_agent.layout_after.busy", return_value=False),
            mock.patch("angelo_agent.input_policy.canvas_blocking", return_value=False),
            mock.patch("angelo_agent.input_policy.overlay_passes", return_value=False),
            mock.patch("angelo_agent.edit_tool_hold.running", return_value=False),
            mock.patch("angelo_agent.grant_gestures.landed", lambda: None),
            mock.patch.object(studio, "ensure_input", lambda *args: None),
            mock.patch("angelo_agent.flow_open.register", lambda: None),
            mock.patch("angelo_agent.flow_open.unregister", lambda: None),
            mock.patch("angelo_agent.studio_workspaces.register", lambda: None),
            mock.patch("angelo_agent.studio_workspaces.unregister", lambda: None),
            mock.patch("angelo_agent.chrome_guard.register", lambda: None),
            mock.patch("angelo_agent.chrome_guard.unregister", lambda: None),
            mock.patch("angelo_agent.asset_browser_entry.register", lambda: None),
            mock.patch("angelo_agent.asset_browser_entry.unregister", lambda: None),
        ]
        for patch in self.patches:
            patch.start()
        self.studio_toggle.register()
        self.studio_toggle._opened.clear()
        self.studio_toggle._opened.add(live_windows.uid(self.studio_win))

    def tearDown(self):
        self.studio._enabled = False
        self.studio._enhancements.clear()
        self.studio._enhancement_connections.clear()
        while not self.studio._enhancement_events.empty():
            self.studio._enhancement_events.get_nowait()
        self.studio_views.clear(self.studio._views)
        self.studio_toggle.unregister()
        self.studio_toggle._opened.clear()
        for patch in reversed(self.patches):
            patch.stop()
        self.stand_in.__exit__(None, None, None)

    def _dispatch_plus(self, feature_id, win):
        parent = self.chat_destinations.PARENTS.get(feature_id)
        rows = (self.chat_destinations.group_rows(parent, None, None)
                if parent else self.chat_destinations.entries())
        entry = next(item for item in rows if item["value"] == feature_id)

        def toggle_studio(_exec="INVOKE_DEFAULT", _undo=False, **kwargs):
            op = self.studio_toggle.ANGELO_OT_toggle_studio()
            op.mode = kwargs.get("mode", "TOGGLE")
            op.report = lambda *a: None
            ctx = SimpleNamespace(window=win, area=win.screen.areas[0],
                                  window_manager=self.bpy.context.window_manager)
            return op.execute(ctx)

        def open_media_studio(_exec="INVOKE_DEFAULT", _undo=False, **kwargs):
            op = self.studio_toggle.ANGELO_OT_open_media_studio()
            op.kind = kwargs.get("kind", "AUTO")
            op.report = lambda *a: None
            ctx = SimpleNamespace(window=win, area=win.screen.areas[0],
                                  window_manager=self.bpy.context.window_manager)
            return op.execute(ctx)

        fake_ops = SimpleNamespace(toggle_studio=toggle_studio, open_media_studio=open_media_studio)
        grant_guard = types.ModuleType("angelo_agent.grant_guard")
        grant_guard.clicked = lambda: fake_ops
        ctx = SimpleNamespace(window=win, area=win.screen.areas[0],
                              window_manager=self.bpy.context.window_manager)
        state = {"popover": {"kind": "add", "rows": [entry], "entries": [entry]}}
        with mock.patch.dict(sys.modules, {"angelo_agent.grant_guard": grant_guard}), \
                mock.patch.object(self.bpy, "ops", SimpleNamespace(angelo=fake_ops), create=True):
            self.chat_add_nav.dispatch(ctx, SimpleNamespace(version=0), state, "popup_add_open", feature_id)

    def _modal_click(self, win, x, y):
        op = self.studio_input.ANGELO_OT_studio_input()
        op.window_pointer = win.as_pointer()
        op.input_generation = self.studio._input_generation
        op.focus_area = None
        op.dragging = False
        event = SimpleNamespace(type="LEFTMOUSE", value="PRESS", mouse_x=x, mouse_y=y)
        ctx = SimpleNamespace(window=win, window_manager=self.bpy.context.window_manager)
        return op.modal(ctx, event)

    def test_contextual_video_open_dismisses_image_popover_and_preserves_expand_and_enhance(self):
        state = self.studio.view(self.studio_area)
        state.update(
            kind="IMAGE", prompt="a lighthouse", enhancing=True,
            prompt_dialog={"enhanced": False}, expanded_prompt="unapplied lighthouse draft",
            popover={"action": "model", "kind": "IMAGE", "title": "Select model",
                     "entries": [{"label": "GPT Image", "value": ("openai", "gpt-image-1")}],
                     "anchor": (40, 500), "scroll": 0},
            popup_hits=[((50, 420, 260, 41), ("openai", "gpt-image-1"))],
            popup_rect=(40, 400, 280, 100),
            popup_hover=("openai", "gpt-image-1"),
        )
        area_key = str(self.studio_area.as_pointer())
        self.studio._enhancements[area_key] = threading.Event()
        self.studio._enhancement_connections[area_key] = "conn-1"

        self._dispatch_plus("video", self.main)

        self.assertEqual(self.closed, [])
        self.assertEqual(self.raised, [self.studio_win])
        self.assertEqual(state["kind"], "VIDEO")
        self.assertNotIn("popover", state, "Outgoing Image popover must be dismissed on tab switch")
        self.assertEqual(state.get("popup_hits"), [], "Outgoing popover hit targets must be cleared")
        self.assertNotIn("popup_rect", state)
        self.assertNotIn("popup_hover", state)
        self.assertEqual(state["prompt_dialog"], {"enhanced": False}, "Expand dialog preserved across tab switch")
        self.assertEqual(state["expanded_prompt"], "unapplied lighthouse draft", "Expand draft preserved")
        self.assertTrue(state["enhancing"], "Pending Enhance stays active across tab switch")
        self.assertIn(area_key, self.studio._enhancements)

        # Clicking where the outgoing Image model row was drawn must not write the Image model into Video.
        self._modal_click(self.studio_win, 100, 440)
        self.assertNotIn("VIDEO", state["models"])
        self.assertIsNone(self.studio_views.chosen("VIDEO"))

    def test_stale_popover_from_outgoing_tab_cannot_overwrite_current_tab_model(self):
        state = self.studio.view(self.studio_area)
        state.update(
            kind="VIDEO",
            popover={"action": "model", "kind": "IMAGE", "title": "Select model",
                     "entries": [{"label": "GPT Image", "value": ("openai", "gpt-image-1")}],
                     "anchor": (40, 500), "scroll": 0},
            popup_hits=[((50, 420, 260, 41), ("openai", "gpt-image-1"))],
        )
        self._modal_click(self.studio_win, 100, 440)
        self.assertNotIn("popover", state)
        self.assertEqual(state.get("popup_hits"), [])
        self.assertNotIn("VIDEO", state["models"])

    def test_delayed_enhance_reply_lands_through_real_studio_pump_after_raise(self):
        state = self.studio.view(self.studio_area)
        area_key = str(self.studio_area.as_pointer())
        state.update(kind="IMAGE", prompt="a lantern", enhancing=True)
        self.studio._enhancements[area_key] = threading.Event()
        self.studio._enhancement_connections[area_key] = "conn-1"
        self.studio_area.redraws = 0

        self._dispatch_plus("media_studio", self.main)

        self.assertEqual(self.closed, [])
        self.assertEqual(self.raised, [self.studio_win])
        self.assertIn(live_windows.uid(self.studio_win), self.studio_toggle._opened,
                      "Studio must remain registered through the delayed pump")
        self.assertTrue(state["enhancing"])
        self.assertIn(area_key, self.studio._enhancements)

        # Queue a stub completion for the original area pointer and run the real production pump.
        self.studio._enhancement_events.put(
            (area_key, {"enhanced": "a warm brass lantern", "notice": "Enhanced prompt ready."}))
        self.studio_area.redraws = 0
        self.assertEqual(self.studio.pump(), 0.1)

        # Assert via a fresh studio.view(area) lookup so view pruning cannot hide behind a stale local reference.
        live_state = self.studio.view(self.studio_area)
        self.assertIs(live_state, state)
        self.assertIn(live_windows.uid(self.studio_win), self.studio_toggle._opened)
        self.assertEqual(live_state["enhanced"], "a warm brass lantern")
        self.assertEqual(live_state["notice"], "Enhanced prompt ready.")
        self.assertFalse(live_state["enhancing"], "Real pump must clear enhancing once the delayed reply lands")
        self.assertNotIn(area_key, self.studio._enhancements)
        self.assertNotIn(area_key, self.studio._enhancement_connections)
        self.assertGreater(self.studio_area.redraws, 0)

    def test_unavailable_raise_keeps_live_studio_intact_for_real_pump_and_tab_switch(self):
        for raise_mode in ("absent", "false"):
            with self.subTest(raise_mode=raise_mode):
                self.closed.clear()
                self.raised.clear()
                self.studio_views.clear(self.studio._views)
                self.studio._enhancements.clear()
                self.studio._enhancement_connections.clear()
                while not self.studio._enhancement_events.empty():
                    self.studio._enhancement_events.get_nowait()

                area_obj = self._Area(2002, is_studio=True)
                win = self._Win(202, [area_obj], bounds=(220, 160, 920, 680), raise_mode=raise_mode)
                self.windows[:] = [self.main, win]
                self.bpy.data.screens = [self.main.screen, win.screen]
                self.studio_toggle._opened.clear()
                self.studio_toggle._opened.add(live_windows.uid(win))

                state = self.studio.view(area_obj)
                area_key = str(area_obj.as_pointer())
                state.update(
                    kind="IMAGE", prompt="a lantern", enhancing=True,
                    prompt_dialog={"enhanced": False}, expanded_prompt="keep draft when raise unavailable",
                    popover={"action": "model", "kind": "IMAGE", "title": "Select model",
                             "entries": [{"label": "GPT Image", "value": ("openai", "gpt-image-1")}],
                             "anchor": (40, 500), "scroll": 0},
                    popup_hits=[((50, 420, 260, 41), ("openai", "gpt-image-1"))],
                )
                self.studio._enhancements[area_key] = threading.Event()
                self.studio._enhancement_connections[area_key] = "conn-1"

                returned = self.studio_toggle.open_media_studio("video", self.main)
                self.assertIs(returned, win)
                self.assertEqual(self.closed, [])
                self.assertEqual((win.x, win.y, win.width, win.height), (220, 160, 920, 680))
                self.assertEqual(state["kind"], "VIDEO")
                self.assertNotIn("popover", state)
                self.assertEqual(state.get("popup_hits"), [])
                self.assertEqual(state["prompt_dialog"], {"enhanced": False})
                self.assertEqual(state["expanded_prompt"], "keep draft when raise unavailable")

                self.studio._enhancement_events.put((area_key, {"enhanced": "still delivered"}))
                self.assertEqual(self.studio.pump(), 0.1)
                live_state = self.studio.view(area_obj)
                self.assertIs(live_state, state)
                self.assertEqual(live_state["enhanced"], "still delivered")
                self.assertFalse(live_state["enhancing"])

    def test_gui_fixture_enforces_native_handles_win32_owned_popup_and_x11_sequence(self):
        src = (Path(__file__).resolve().parent / "test_blender_studio_discoverability.py").read_text(encoding="utf-8")
        # Item 3: missing native handles must fail on supported backends, never pass via `is None or ...`.
        self.assertIn("return native_is_ahead(front_handle, back_handle) is True", src)
        self.assertIn('state.setdefault(\n            "native_stacking_skipped"', src)
        self.assertNotIn("studio_ahead is None or", src)
        self.assertNotIn("ahead is None or ahead", src)
        # Item 2: Win32 owned popup checks activation when docked, sibling stacking when popped, mandatory restore.
        self.assertIn('sys.platform == "win32" or native_order_ok(handles.get("main"), handles.get("studio"))', src)
        self.assertIn('native_order_ok(handles.get("popped"), handles.get("studio"))', src)
        self.assertIn('native_order_ok(handles.get("studio"), handles.get("popped"))', src)
        self.assertIn('raise AssertionError("Missing native Studio HWND on Windows")', src)
        self.assertNotIn('if sys.platform == "win32" and handles.get("studio"):', src)
        # Item 1: X11 maximize -> fullscreen toggle on/off -> minimize -> Chat Media Studio raise covered.
        self.assertIn("x11_raising_minimized_maximized_after_fullscreen_studio_restores_and_activates", src)
        self.assertIn("bpy.ops.wm.window_fullscreen_toggle()", src)


if __name__ == "__main__":
    unittest.main()
