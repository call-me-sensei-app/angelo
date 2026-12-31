# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every Angelo canvas surface reads right to left in Arabic (and any right-to-left language), new ones included.

A surface is a pixel-space draw handler an add-on module registers (``draw_handler_add(..., 'POST_PIXEL')``). Each one
is listed in ``SURFACES`` with how it handles a right-to-left interface, and a handler that is not listed fails here,
so a new overlay can't ship drawn left to right only (2.2.0: the Library overlay, Angelo and Fab sources, wasn't
mirrored while the chat and its cards were; found by fab-linux-220).

* ``mirrors``: its draw runs between ``canvas_rtl.begin`` and ``canvas_rtl.end`` (in ``finally``) in the named module,
  and its input maps the pointer back (``pointer_x``, ``layout_x`` or ``layout_point``) in the named input module.
* ``blender``: drawn inside a region Blender places and does not mirror (the Asset Shelf, the Asset Browser, the render
  window's header strip, a corner of the 3D view beside the chat's area): it follows Blender's own layout, as Blender's
  widgets beside it do; its text is still shaped (``chat_view.text`` / ``canvas_rtl.visual``).
* ``anchored``: drawn at a point that is not a layout (a scene position, the pointer's drag, a control C recorded).
* ``nothing``: registered for its timing; it draws nothing.
* ``pending``: a known gap with the branch that closes it; listed, never silent (none now).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import canvas_rtl, library_overlay_draw as look  # noqa: E402

M, B, A, N, P = "mirrors", "blender", "anchored", "nothing", "pending"
# (registering module, draw callable as written) -> (kind, drawing module, input module or reason)
SURFACES = {
    ("card_host.py", "_draw"): (M, "card_host.py", "card_host.py"),
    ("card_host_area.py", "card_host._draw"): (M, "card_host.py", "card_host.py"),   # The card, moved to an area with room.
    ("chat_view.py", "draw"): (M, "chat_view.py", "chat_view.py"),
    ("connect_hero.py", "_draw"): (M, "connect_hero.py", "connect_hero.py"),
    ("flow_menu.py", "_draw"): (M, "flow_menu.py", "flow_menu.py"),
    ("flow_window.py", "_draw"): (M, "flow_window.py", "flow_window.py"),
    ("intro.py", "_draw"): (M, "intro.py", "intro.py"),
    ("library_overlay.py", "_draw"): (M, "library_overlay.py", "library_overlay.py"),
    ("markup_overlay.py", "_draw"): (M, "markup_draw.py", "markup_overlay.py"),
    ("lasso_target_select.py", "_draw"): (M, "lasso_target_select.py", None),
    ("providers_page_host.py", "_draw"): (M, "providers_page_host.py", "providers_page_host.py"),
    ("studio.py", "draw"): (M, "studio.py", "studio_input.py"),
    # The live view's label chips: centred, so what keeps clear of them (chip_rect) is the same either way; no input.
    ("session_rail_input.py", "live_view_draw.draw"): (M, "live_view_draw.py", None),
    ("grant_hints.py", "_draw"): (A, "canvas_controls.py", "a hint bubble on the control C recorded, drawn by "
                                                            "canvas_controls.tip mirrored about the region"),
    ("asset_browser_entry.py", "_draw"): (B, None, "a row in Blender's Asset Browser region"),
    ("asset_shelf_add.py", "_draw"): (B, None, "a button in Blender's Asset Shelf region"),
    ("shelf_empty.py", "_draw"): (B, None, "the empty Asset Shelf's message and button"),
    ("render_region_pills.py", "_draw"): (B, None, "pills in the render window's Image editor"),
    ("chat_launcher.py", "_draw"): (B, None, "the raven in the 3D view's corner beside the chat's (unmirrored) area"),
    ("photo_drop_jobs.py", "_draw"): (A, None, "a marker at the scene point a photo landed on"),
    ("render_region_draw.py", "_draw"): (A, None, "the rectangle the person drags, where they drag it"),
    ("rig_auto_markers.py", "_draw"): (A, None, "Rig from Markers: each marker and its name at its joint's scene "
                                                 "position; the hint and the building line are centred"),
    ("preview_preparing.py", "_draw"): (A, None, "a centred one-line note placed on screen, clear of the rects the "
                                                 "Library drew (recorded as on screen): it reads the same either way"),
    ("pixel_art_cursor.py", "_draw"): (A, None, "the Pixel Pencil's outline on the texels under the pointer"),
    ("scatter_paint_ui.py", "self._draw"): (A, None, "Scatter Paint: the brush circles and centred HUD anchored at "
                                                     "the pointer; text shaped through chat_view"),
    ("foliage_brush.py", "foliage_brush_draw.draw_pixel_2d"): (
        A, None, "Foliage Brush: the lasso polyline, screen circle fallback and centred cursor HUD anchored at "
                 "the pointer; text shaped through chat_view"),
    ("helper_wheel.py", "session.draw"): (A, None, "the Quick Helpers radial wheel anchored at the pointer; each pill orders "
                                                   "its badge, label and chevron right to left via is_rtl() in "
                                                   "helper_wheel_draw.py"),
    ("chat_paint.py", "_record"): (N, None, "records that the chat drew"),
    ("headless_window_busy.py", "_frame"): (N, None, "counts the busy card's frames in its view (card_host draws it)"),
    ("media_shelf.py", "_sample"): (N, None, "samples the shelf's visibility"),
    # The Sessions panel: its start side (the column) is the screen's right; its round button keeps Blender's top right.
    ("session_rail_input.py", "session_rail_draw.draw"): (M, "session_rail_draw.py", "session_rail_input.py"),
    ("playback_cache_live.py", "_draw_timeline_cache_bar"): (A, None, "cached frames follow time on the timeline"),
    ("shader_node_previews.py", "_draw_shader_node_previews"): (A, None, "thumbnails follow each node in editor space"),
    # Stylized Hair corner HUD pill: display-only status pill mirrored to the opposite corner in RTL.
    ("hair_sculpt_tool.py", "draw_mod.draw_hud"): (M, "hair_sculpt_draw.py", None),
    # Stylized Hair 2D cross-section profile editor & inspection HUD: centred overlays whose text shapes via chat_view.
    ("hair_profile_editor.py", "_draw_editor_overlay"): (A, None, "centred 2D cross-section profile canvas anchored in the 3D view; text shaped through chat_view"),
    ("hair_sculpt_inspect.py", "_draw_inspect_hud"): (A, None, "centred one-line inspection HUD pill at the top of the 3D view; text shaped through chat_view"),
    ("hair_texture_tool.py", "_overlay"): (A, None, "the freehand stroke follows the pointer in viewport space"),
    # 3D Viewport Trace Guide step HUD pill: display-only overlay mirrored in RTL via canvas_rtl.begin/end.
    ("learn_viewport_guide.py", "_draw_2d"): (M, "learn_viewport_guide.py", None),
    # Garment Studio 3D panel & stylized fold draw HUD pills: display-only overlays mirrored in RTL via canvas_rtl.begin/end.
    ("garment_draw_panel.py", "draw_panel_hud"): (M, "garment_draw_panel.py", None),
    ("garment_fold_draw.py", "draw_fold_hud"): (M, "garment_fold_draw.py", None),
    # Character Precision Pack HUD pills: display-only overlays mirrored in RTL via canvas_rtl.begin/end.
    ("retopo_surface_draw.py", "draw_retopo_hud"): (M, "retopo_surface_draw.py", None),
    ("ref_board_overlay.py", "draw_ref_audit_hud"): (M, "ref_board_overlay.py", None),
    # Character Conform Landmark Pin modal & Error Heatmap HUD pills: display-only overlays mirrored in RTL via canvas_rtl.begin/end.
    ("char_conform_pin_modal.py", "_draw_pin_hud"): (M, "char_conform_pin_modal.py", None),
    ("char_conform_overlay.py", "_draw_conform_hud"): (M, "char_conform_overlay.py", None),
    ("rig_transfer_joints_modal.py", "_draw_joints_hud"): (M, "rig_transfer_joints_draw.py", None),
    # v2.5.0 Live Drape, Puppet Pose, Pose Tween, Tactile Hand Feel & Motion Trail Edit HUD pills: display-only mirrored in RTL.
    ("garment_live_drape.py", "_draw_drape_hud"): (M, "garment_live_drape.py", None),
    ("puppet_pose_modal.py", "_draw_puppet_hud"): (M, "puppet_pose_modal.py", None),
    ("puppet_pose_modal.py", "_draw_tween_hud"): (M, "puppet_pose_modal.py", None),
    ("tactile_hand_feel_modal.py", "_draw_hand_feel_hud"): (M, "tactile_hand_feel_modal.py", None),
    ("animator_trails_ghost.py", "_draw_trail_edit_hud"): (M, "animator_trails_ghost.py", None),
    ("animator_trails_ghost.py", "_draw_overlay_2d"): (M, "animator_trails_ghost.py", None),
    ("animator_sliders.py", "self._draw_hud"): (M, "animator_sliders.py", None),
    ("animator_limb_hud.py", "_draw_pixel_callback"): (
        A, None, "limb reach percentage badges anchored at projected 3D knee/elbow joints"),
    ("animator_pivot_bank_modal.py", "self._draw_pixel_labels"): (
        A, None, "numbered pivot labels and angle readouts anchored at projected 3D pivot markers"),
    ("motion_combo_ops.py", "_draw_drag_strip_hud"): (M, "motion_combo_ops.py", None),
    ("garment_pattern_editor_modal.py", "draw_pattern_editor_overlay"): (
        A, None, "split-pane 2D Pattern CAD canvas and controls anchored in viewport coordinates; labels shaped through "
                 "chat_view and ordered via is_rtl() in garment_pattern_editor_draw.py"),
    ("garment_tailor_seam_modal.py", "self._draw_2d_hud"): (M, "garment_tailor_seam_modal.py", None),
}


def registered():
    """{(module, callable)} of every POST_PIXEL draw handler the add-on registers."""
    found = set()
    for path in sorted(ADDON.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        if "draw_handler_add" not in source:
            continue
        for node in ast.walk(ast.parse(source)):
            if (isinstance(node, ast.Call) and ast.unparse(node.func).endswith("draw_handler_add") and node.args
                    and any(isinstance(a, ast.Constant) and a.value == "POST_PIXEL" for a in node.args)):
                found.add((path.name, ast.unparse(node.args[0])))
    return found


class EverySurfaceTests(unittest.TestCase):
    def test_every_pixel_surface_is_classified(self):
        missing = sorted(registered() - set(SURFACES))
        self.assertEqual(missing, [], "a new canvas surface must say how it reads right to left (SURFACES above)")
        self.assertEqual(sorted(set(SURFACES) - registered()), [], "a listed surface no longer exists: remove it")

    def test_mirrored_surfaces_pair_begin_and_end_and_map_their_pointer(self):
        for key, (kind, drawing, input_module) in SURFACES.items():
            if kind != M:
                continue
            with self.subTest(surface=key):
                source = (ADDON / drawing).read_text(encoding="utf-8")
                begin, end = source.find("canvas_rtl.begin("), source.find("canvas_rtl.end()")
                self.assertTrue(begin >= 0 and end > begin, "begin ... end in the drawing module")
                self.assertIn("finally:", source[begin:end], "end() in finally, so a failed draw pops the mirror")
                if input_module:
                    text = (ADDON / input_module).read_text(encoding="utf-8")
                    self.assertTrue(any("canvas_rtl." + name in text for name in ("pointer_x", "layout_x", "layout_point")),
                                    "its input maps the pointer back to the layout")

    def test_every_other_kind_gives_its_reason(self):
        for key, (kind, _drawing, reason) in SURFACES.items():
            if kind != M:
                with self.subTest(surface=key):
                    self.assertIn(kind, {B, A, N, P})
                    self.assertTrue(reason)

    def test_a_hint_drawn_for_another_surface_is_mirrored_about_its_region(self):
        self.assertIn("canvas_rtl.about(", (ADDON / "canvas_controls.py").read_text(encoding="utf-8"))


class LibraryOverlayTests(unittest.TestCase):
    """The Library overlay (Angelo and Fab sources): mirrored as a whole, pictures and text upright, input matching."""

    def source(self, name):
        return (ADDON / name).read_text(encoding="utf-8")

    def test_pictures_and_scissors_go_through_the_painter(self):
        for name in ("library_overlay_draw.py", "fab_overlay.py", "library_overlay.py"):
            tree = ast.parse(self.source(name))
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef) and node.name in {"picture", "clip"}:
                    continue
                if isinstance(node, ast.FunctionDef):
                    calls = {ast.unparse(c.func) for c in ast.walk(node) if isinstance(c, ast.Call)}
                    with self.subTest(module=name, function=node.name):
                        self.assertFalse({c for c in calls if c.endswith("draw_texture_2d")},
                                         "pictures through Painter.picture (upright)")
                        self.assertFalse({c for c in calls if c.endswith("scissor_set")},
                                         "scissors through Painter.clip (mirrored)")

    def test_the_brand_mark_and_text_stay_upright(self):
        self.assertIn("canvas_rtl.upright(cx - size / 2, size)", self.source("fab_overlay.py"))
        self.assertIn("canvas_rtl.upright(x, self.measure(shown, size)", self.source("library_overlay_draw.py"))

    def test_the_span_beside_toolbar_and_sidebar_mirrors(self):
        region = SimpleNamespace(x=100, y=0, width=1000, height=800)
        tools = SimpleNamespace(type='TOOLS', x=100, y=0, width=60, height=800)
        sidebar = SimpleNamespace(type='UI', x=850, y=0, width=250, height=800)
        area = SimpleNamespace(regions=[region, tools, sidebar])
        self.assertEqual(look.free_span(area, region), (800, 60.0, 750))
        # Mirrored about the region: the sidebar's 250 px are now the layout's left, the toolbar's 60 its right.
        self.assertEqual(look.free_span(area, region, 1000), (800, 250, 940.0))

    def test_a_click_lands_on_what_was_drawn_under_it(self):
        region = SimpleNamespace(x=100, y=20)
        event = SimpleNamespace(mouse_x=130, mouse_y=70)
        self.assertEqual(canvas_rtl.layout_point(event, region, None), (30, 50))
        self.assertEqual(canvas_rtl.layout_point(event, region, 1000), (970, 50))   # Drawn mirrored about 1000.
        self.assertEqual(canvas_rtl.layout_point(event, None, 1000), (0, 0))
        overlay = self.source("library_overlay.py")
        self.assertIn('state["mirror"] = canvas_rtl.axis()', overlay)
        self.assertIn('state["mirror"] is not None, "library.")', overlay, "C's consent regions know they are mirrored")
        # Hit-tests take the layout point; only the drop's scene spot (actions.add's ``at``) stays in screen pixels.
        self.assertIn("x, y = _layout_point(state, region, event)", overlay)
        self.assertIn("_inside_panel(state, *_layout_point(state, region, event))", overlay)

    def test_the_docked_browser_keeps_above_the_shelf_pills_it_would_cover(self):
        """Audit LR-1 (narrow 1024 x 700): the docked panel sat over the Generation Flows pill."""
        rects = look.layout(1000, 700, 680, 0, 1000, "browse", 1.0)
        pill = (20, 10, 140, 30)   # Bottom left, under the docked panel.
        bottom = look.clear_of(rects, [pill], 1.0)
        self.assertEqual(bottom, 44)
        raised = look.layout(1000, 700, 680, 0, 1000, "browse", 1.0, bottom)
        panel = raised["panel"]
        self.assertGreaterEqual(panel[1], pill[1] + pill[3], "the panel's foot is above the pill")
        self.assertEqual(panel[1] + panel[3], rects["panel"][1] + rects["panel"][3], "its top stays where it was")
        self.assertEqual(look.clear_of(rects, [(800, 10, 140, 30)], 1.0), 0.0, "a pill beside it moves nothing")
        self.assertIsNone(look.layout(1000, 700, 300, 0, 1000, "browse", 1.0, 60), "too short above the pills")

    def test_a_footer_hint_that_does_not_fit_wraps_to_two_lines(self):
        """Audit LR-1: in a narrow window the hint was cut with an ellipsis; now it takes two rows."""
        from unittest.mock import patch
        paint = SimpleNamespace(s=1.0, measure=lambda value, size: len(value) * 6.0)
        library = SimpleNamespace(catalog=SimpleNamespace(items=list(range(63))), get=lambda identity: None)
        with patch.object(look, "iface_", lambda message, *args, **fields: message.format(**fields) if fields else message):
            wide = look.footer_rows(paint, {}, (0, 0, 900, 52), library)
            narrow = look.footer_rows(paint, {}, (0, 0, 380, 52), library)
            busy = look.footer_rows(paint, {}, (0, 0, 380, 52), library, status=(0.5, "Downloading"))
        self.assertIsNone(wide, "one line fits: unchanged")
        self.assertEqual(len(narrow), 2)
        self.assertEqual(" ".join(narrow), "63 free assets. Drag one into the scene, or double-click to add it.")
        self.assertIsNone(busy, "a download's progress keeps the footer's one row")

    def test_the_caret_follows_the_reading_direction(self):
        self.assertIn("canvas_rtl.caret_offset(query, before", self.source("library_overlay_draw.py"))


class SessionRailTests(unittest.TestCase):
    """The Sessions panel in a right-to-left language: its placement means start and end, not left and right."""

    def source(self, name):
        return (ADDON / name).read_text(encoding="utf-8")

    def test_obstacles_are_seen_as_the_mirrored_layout_sees_them(self):
        from angelo_agent import session_rail_place as place
        self.assertEqual(place.mirrored((900, 40, 60, 80), 1000), (40, 40, 60, 80))   # The gizmo at the right: start.
        self.assertEqual(place.mirrored(place.mirrored((12, 3, 4, 5), 640), 640), (12, 3, 4, 5))
        source = self.source("session_rail_place.py")
        self.assertIn("left, right = right, left", source, "the sidebar is the mirrored layout's start side")

    def test_a_mirrored_plan_is_read_where_it_was_drawn(self):
        from angelo_agent import session_rail as rail, session_rail_place as place
        tile = rail.Tile(session="a", title="Main", role="Main", status="", rect=(10, 100, 200, 80),
                         picture=(16, 120, 188, 54), title_at=(16, 108))
        plan = rail.Layout(panel=(4, 90, 212, 300), header_at=(16, 370), tiles=[tile],
                           hits=[((10, 100, 200, 80), "switch", "a")], arrows=((150, 360, 20, 20), (180, 360, 20, 20)),
                           minimize=(196, 360, 16, 16), more=(None, (10, 60, 200, 20)), header_end=190.0)
        self.assertIs(place.on_screen(plan, None), plan)
        shown = place.on_screen(plan, 1000)
        self.assertEqual(shown.panel, (784, 90, 212, 300))       # The column at the screen's right (start side).
        self.assertEqual(shown.tiles[0].rect, (790, 100, 200, 80))
        self.assertEqual(shown.hits[0][0], (790, 100, 200, 80))
        self.assertEqual(shown.arrows, ((830, 360, 20, 20), (800, 360, 20, 20)))   # "Earlier" now on the right.
        self.assertEqual(shown.more, (None, (790, 60, 200, 20)))
        self.assertEqual(shown.tiles[0].title_at, (984, 108))
        self.assertEqual(plan.panel, (4, 90, 212, 300), "the drawn plan itself is left as laid out")

    def test_a_strip_swipe_moves_toward_later_sessions_in_either_direction(self):
        from unittest.mock import patch
        from angelo_agent import scroll_input, session_rail_controls as controls
        plan = SimpleNamespace(scale=1.0, step=120.0)
        with patch.object(scroll_input, "content_travel", lambda event, scale: (-30.0, 2.0)):   # Content moves left.
            self.assertEqual(controls.along(None, plan), (30.0, 120.0))
            self.assertEqual(controls.along(None, plan, mirrored=True), (-30.0, 120.0))

    def test_the_setting_names_the_side_the_column_is_drawn_on(self):
        from unittest.mock import patch
        from angelo_agent import ui_text
        from test_native_parallel_setting import rail as page   # Imported with its stand-in ``bpy.props``.
        with patch.object(ui_text, "iface_", lambda message, context=None, **fields: message), \
                patch.object(page, "iface_", lambda message, context=None, **fields: message):
            self.assertEqual([page.label(p, rtl=False) for p in ("LEFT", "TOP", "BOTTOM")], ["Left", "Top", "Bottom"])
            self.assertEqual([page.label(p, rtl=True) for p in ("LEFT", "TOP", "BOTTOM")], ["Right", "Top", "Bottom"])

    def test_pictures_read_upright_and_the_round_button_keeps_its_corner(self):
        draw = self.source("session_rail_draw.py")
        self.assertIn("(x + w - px) / w if flip", draw, "a mirrored picture's coordinates are mirrored back")
        self.assertIn("with canvas_rtl.unmirrored():", draw, "the minimized button stays at Blender's top right")
        self.assertIn("with canvas_rtl.upright(x, w) as left:", draw, "the minimize arrow points to that corner")
        self.assertIn("last[key] = (area.session_uid, plan, mirror)", draw)
        self.assertIn("canvas_rtl.layout_point(event, main, mirror)", self.source("session_rail_input.py"))


if __name__ == "__main__":
    unittest.main()
