# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The "Preparing the preview…" note in a 3D view that hides Blender's info text while EEVEE compiles (preview_preparing,
doc/angelo/render_engines.rst). No Blender.

On a stand-in ``bpy``: which views show the note (views without info text whose last draw showed a stand-in while the
engine prepares, from the first such frame, for at least a moment, then gone with a redraw of their own), which never
do (a view showing Blender's own "Compiling …" line, a view that is ready while background work goes on), where it
sits (centred in the free span, under the Library's search pill, never above the view), that the add-on registers it
and classifies it as interface text, and that the native chain feeding ``Region.angelo_engine_preparing`` counts what
the view waits for and never optimized shader variants (PN-1). The drawing in a real window is
``test_blender_preview_preparing``.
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
sys.path.insert(0, str(ROOT / "scripts/angelo"))


def fake_bpy():
    bpy = types.ModuleType("bpy")
    bpy.types = types.ModuleType("bpy.types")
    bpy.types.__getattr__ = lambda name: type(name, (), {})
    handlers = types.ModuleType("bpy.app.handlers")
    handlers.persistent = lambda function: function
    same = lambda text, context=None: text
    bpy.app = SimpleNamespace(translations=SimpleNamespace(pgettext_iface=same, pgettext_rpt=same, pgettext_tip=same,
                                                           locale="en_US"),
                              handlers=handlers, background=True)
    bpy.utils = SimpleNamespace(register_class=lambda cls: None, unregister_class=lambda cls: None)
    bpy.props = types.ModuleType("bpy.props")
    bpy.props.__getattr__ = lambda name: (lambda *args, **kwargs: None)
    return bpy, {"bpy": bpy, "bpy.types": bpy.types, "bpy.app": bpy.app, "bpy.app.handlers": handlers,
                 "bpy.props": bpy.props}


BPY, MODULES = fake_bpy()
with mock.patch.dict(sys.modules, MODULES):
    from angelo_agent import library_overlay_draw as lod, preview_preparing as note


def space(kind="MATERIAL", overlays=True, text=False):
    return SimpleNamespace(shading=SimpleNamespace(type=kind),
                           overlay=SimpleNamespace(show_overlays=overlays, show_text=text))


def scene(engine="BLENDER_EEVEE"):
    return SimpleNamespace(render=SimpleNamespace(engine=engine))


class WhenTests(unittest.TestCase):
    def test_a_view_hides_blenders_line_when_overlays_or_text_info_are_off(self):
        self.assertTrue(note.hides_info_text(space(overlays=True, text=False)))    # Director.
        self.assertTrue(note.hides_info_text(space(overlays=False, text=True)))
        self.assertFalse(note.hides_info_text(space(overlays=True, text=True)))    # Blender says it itself.

    def test_the_note_shows_on_the_first_preparing_frame_of_a_view_without_info_text(self):
        """No delay: where the driver compiles inside the draw, the first preparing frame is the one left on screen."""
        director = space("MATERIAL", overlays=True, text=False)
        self.assertTrue(note.wanted(director, True, None))
        self.assertTrue(note.wanted(director, True, 30.0))                        # Still preparing.
        self.assertFalse(note.wanted(director, False, None))                      # A ready view: nothing shown.
        self.assertFalse(note.wanted(space("MATERIAL", text=True), True, None))   # Blender's own line is there.

    def test_a_shown_note_stays_its_minimum_time_then_goes(self):
        director = space("MATERIAL", overlays=True, text=False)
        self.assertTrue(note.wanted(director, False, note.MIN_SHOWN / 2))          # A quick compile: no flicker.
        self.assertFalse(note.wanted(director, False, note.MIN_SHOWN))
        self.assertFalse(note.wanted(director, False, 30.0))                       # Ready, whatever else compiles.


class DrawTests(unittest.TestCase):
    """``_draw`` on a stand-in context: what it records, and the redraw it asks for so a note never outstays."""

    def setUp(self):
        self.view = mock.Mock()
        self.view.measure.return_value = 120.0
        self.region = SimpleNamespace(type='WINDOW', width=900, height=700, x=0, y=0, angelo_engine_preparing=True,
                                      as_pointer=lambda: 42, session_uid=42)
        self.area = SimpleNamespace(as_pointer=lambda: 7, session_uid=7, regions=[])   # Only the view: its whole width is free.
        self.context = SimpleNamespace(area=self.area, region=self.region,
                                       space_data=SimpleNamespace(type='VIEW_3D', **vars(space(text=False))),
                                       preferences=SimpleNamespace(system=SimpleNamespace(ui_scale=1.0)),
                                       scene=SimpleNamespace(render=SimpleNamespace(engine='BLENDER_EEVEE')))
        overlay = types.ModuleType("angelo_agent.library_overlay")
        overlay.free_span = lambda area, region, scale: (700.0, 40.0, 840.0)
        overlay._views = self.library = {}
        self.patches = [mock.patch.dict(sys.modules, dict(MODULES, **{"angelo_agent.library_overlay": overlay})),
                        mock.patch.object(note.bpy, "context", self.context, create=True),
                        mock.patch.dict(note._view, {"view": self.view}),
                        mock.patch.object(note.ui_kit, "outline"),
                        mock.patch.object(note.bpy, "app", self.app(), create=True)]
        for patch in self.patches:
            patch.start()
        self.clock = [100.0]
        self.patches.append(mock.patch.object(note.time, "monotonic", lambda: self.clock[0]))
        self.patches[-1].start()
        note.shown.clear()
        note._since.clear()
        note._seen.clear()

    def app(self):
        """Blender's timers, as far as the note uses them: one registration per function."""
        self.timers = {}
        timers = SimpleNamespace(
            is_registered=lambda function: function in self.timers,
            register=lambda function, first_interval: self.timers.__setitem__(function, first_interval),
            unregister=lambda function: self.timers.pop(function))
        return SimpleNamespace(background=False, timers=timers)

    def tearDown(self):
        for patch in reversed(self.patches):
            patch.stop()
        note.shown.clear()
        note._since.clear()
        note._seen.clear()
        note._tagged.clear()

    def test_a_first_note_asks_for_a_redraw_when_its_minimum_is_up(self):
        note._draw()
        self.assertTrue(note.shown[42])
        self.assertEqual(self.timers, {note._redraw_due: note.MIN_SHOWN})
        self.clock[0] += 0.1
        note._draw()                                   # Still preparing: no second timer.
        self.assertEqual(len(self.timers), 1)

    def test_a_note_drawn_only_for_its_minimum_arms_the_timer_again(self):
        """N4 (break-it 2026-11-27): the timer's redraw may land inside the minimum, or not come; a note drawn only
        to fill its minimum always has a timer waiting to take it away."""
        note._draw()
        self.timers.clear()                            # The first timer has fired.
        self.region.angelo_engine_preparing = False
        self.clock[0] += note.MIN_SHOWN / 2
        note._draw()
        self.assertTrue(note.shown[42])
        self.assertIn(note._redraw_due, self.timers)

    def test_no_clear_spot_draws_no_note_but_keeps_its_time(self):
        self.library[7] = {"rects": {"pill": (0.0, 0.0, 900.0, 700.0)}, "region_x": 0, "region_y": 0,
                           "paint": SimpleNamespace(drawn=[(0.0, 0.0, 900.0, 700.0)])}   # A panel over the whole view.
        note._draw()
        self.assertNotIn(42, note.shown)
        self.assertIn(42, note._since)                 # The minimum still counts from its first frame.
        self.view.shape.assert_not_called()

    def test_the_timer_comes_back_while_a_note_shows_and_forgets_freed_views(self):
        """N-a (break-it of v6): a view freed after its note fell due is forgotten on the next tick, and a due view
        is asked to redraw once, not every tick (a hidden window)."""
        tagged = []
        regions = [SimpleNamespace(as_pointer=lambda: 1, session_uid=1, tag_redraw=lambda: tagged.append(1))]
        note._since.update({1: 0.0, 2: 0.0})          # Both due; region 2 is gone.
        self.clock[0] = 5.0
        with mock.patch.object(note.live_windows, "window_areas", lambda manager: [(None, SimpleNamespace(regions=regions))]), \
                mock.patch.object(note.bpy.context, "window_manager", None, create=True):
            self.assertEqual(note._redraw_due(), note.PRUNE)
            self.assertEqual(note._redraw_due(), note.PRUNE)
            regions.clear()                            # Region 1 is freed too.
            self.assertIsNone(note._redraw_due())
        self.assertEqual(tagged, [1])
        self.assertEqual(note._since, {})

    def test_an_engine_outside_the_draw_waits_its_show_delay(self):
        """N2: Cycles Rendered shows the note only after SHOW_DELAY of preparing frames; a result within it never
        flashes it. The first preparing frame asks for a redraw when the delay is up."""
        self.context.space_data.shading = SimpleNamespace(type='RENDERED')
        self.context.scene = SimpleNamespace(render=SimpleNamespace(engine='CYCLES'))
        note._draw()
        self.assertNotIn(42, note.shown)
        self.assertEqual(self.timers, {note._redraw_due: note.SHOW_DELAY})
        self.clock[0] += note.SHOW_DELAY / 2
        note._draw()
        self.assertNotIn(42, note.shown)
        self.clock[0] += note.SHOW_DELAY
        note._draw()
        self.assertTrue(note.shown[42])
        self.assertEqual(note._seen, {})               # Shown: its wait is over; its minimum counts from now.

    def test_a_result_within_the_delay_never_shows_the_note(self):
        self.context.space_data.shading = SimpleNamespace(type='RENDERED')
        self.context.scene = SimpleNamespace(render=SimpleNamespace(engine='CYCLES'))
        note._draw()
        self.region.angelo_engine_preparing = False
        self.clock[0] += note.SHOW_DELAY / 3
        note._draw()
        self.assertEqual((note.shown, note._seen, note._since), ({}, {}, {}))
        self.view.text.assert_not_called()

    def test_eevee_shows_it_on_the_first_preparing_frame(self):
        for shading, engine in (('MATERIAL', 'CYCLES'), ('RENDERED', 'BLENDER_EEVEE'), ('RENDERED', 'BLENDER_EEVEE_NEXT')):
            with self.subTest(shading=shading, engine=engine):
                self.assertTrue(note.shows_at_once(SimpleNamespace(shading=SimpleNamespace(type=shading)), engine))
        self.assertFalse(note.shows_at_once(SimpleNamespace(shading=SimpleNamespace(type='RENDERED')), 'CYCLES'))

    def test_state_is_per_region_and_a_file_load_clears_it(self):
        note._draw()
        self.assertEqual(set(note._since), {42})       # The region's own, not the area's (a quad view has four).
        note._load_pre(None)
        self.assertEqual((note.shown, note._since), ({}, {}))

    def test_it_keeps_clear_of_what_the_library_drew_over_this_view(self):
        panel = (40.0, 10.0, 360.0, 680.0)            # An open browse panel down the left of the view.
        self.library[7] = {"rects": {"pill": (56.0, 640.0, 328.0, 36.0)}, "region_x": 0, "region_y": 0,
                           "paint": SimpleNamespace(drawn=[panel])}
        note._draw()
        x, y, w, h = self.view.shape.call_args[0][:4]
        self.assertFalse(note.overlaps((x, y, w, h), panel))
        self.library[7]["region_x"] = 300              # Drawn over another region: not this view's.
        self.assertEqual(note.library_drawn(self.area, self.region), ())

    def test_the_timer_redraws_each_due_view_and_waits_for_the_next(self):
        """One timer for every view: it redraws the views whose note has stayed its minimum (through live_windows,
        holding no window) and returns the wait until the next note is due, or None."""
        since = {1: 0.0, 2: note.MIN_SHOWN / 2}
        pointers, wait = note.due(since, note.MIN_SHOWN)
        self.assertEqual(pointers, {1})
        self.assertAlmostEqual(wait, note.MIN_SHOWN / 2)
        self.assertEqual(note.due(since, 2 * note.MIN_SHOWN), ({1, 2}, None))
        self.assertEqual(note.due({}, 100.0), (set(), None))
        tagged = []
        regions = [SimpleNamespace(as_pointer=lambda p=p: p, session_uid=p, tag_redraw=lambda p=p: tagged.append(p)) for p in (1, 2, 3)]
        areas = [(None, SimpleNamespace(regions=regions))]
        note._since.update(since)
        note._since[9] = 0.0                           # A view that went away while its note showed.
        self.clock[0] = note.MIN_SHOWN
        with mock.patch.object(note.live_windows, "window_areas", lambda manager: areas), \
                mock.patch.object(note.bpy.context, "window_manager", None, create=True):
            self.assertAlmostEqual(note._redraw_due(), note.MIN_SHOWN / 2)
        self.assertEqual(tagged, [1])
        self.assertNotIn(9, note._since)               # Forgotten, so no new view at its address inherits it.

    def test_the_redraw_after_the_minimum_of_a_ready_view_takes_the_note_away(self):
        """PN-1: the view is ready; the timer's redraw (the only one) finds the minimum up and draws no note."""
        note._draw()
        self.region.angelo_engine_preparing = False
        self.clock[0] += note.MIN_SHOWN / 2
        note._draw()
        self.assertTrue(note.shown[42])                # Its minimum time.
        self.clock[0] += note.MIN_SHOWN
        drawn = self.view.text.call_count
        note._draw()                                   # The redraw _redraw_due asked for.
        self.assertNotIn(42, note.shown)
        self.assertEqual(self.view.text.call_count, drawn)

    def test_it_reads_the_views_own_state_never_the_global_compiler_queue(self):
        source = (ADDON / "preview_preparing.py").read_text(encoding="utf-8")
        code = "\n".join(line for line in source.splitlines() if not line.lstrip().startswith(("#", "*", "``")))
        self.assertIn("region.angelo_engine_preparing", source)
        self.assertNotIn("is_job_running(", code.split('"""', 2)[-1])


class NativeChainTests(unittest.TestCase):
    """``Region.angelo_engine_preparing`` from the engines to RNA: what the view waits for, never optimized variants."""

    def read(self, path):
        return (ROOT / path).read_text(encoding="utf-8")

    def test_eevee_counts_its_own_shaders_and_textures_and_never_optimization(self):
        eevee = self.read("source/blender/draw/engines/eevee/eevee_instance.cc")
        assignments = [line.strip() for line in eevee.splitlines() if line.strip().startswith("angelo_preparing =")]
        self.assertEqual(len(assignments), 3, assignments)
        self.assertIn("angelo_preparing = !is_loaded(needed_shaders);", assignments)
        self.assertIn("angelo_preparing = materials.queued_shaders_count > 0 || "
                      "materials.queued_textures_count > 0;", assignments)
        self.assertFalse(any("optimize" in line for line in assignments))

    def test_cycles_says_so_until_its_first_result_and_the_external_engine_passes_it_on(self):
        """The first result only (a reset while navigating never counts), set on the main thread, cleared on an error."""
        header = self.read("source/blender/render/RE_engine.h")
        self.assertIn("bool angelo_first_result_pending;", header)
        driver = self.read("intern/cycles/blender/display_driver.cpp")
        self.assertIn("b_engine_.angelo_first_result_pending = true;", driver)          # Created: nothing yet.
        self.assertIn("b_engine_.angelo_first_result_pending = !has_result_;", driver)  # Each draw, main thread.
        self.assertEqual(driver.count("has_result_ = true;"), 1)                         # The first upload.
        self.assertNotIn("has_result_ = false", driver)                                 # Never again.
        self.assertIn("std::atomic<bool> has_result_ = false;", self.read("intern/cycles/blender/display_driver.h"))
        session = self.read("intern/cycles/blender/session.cpp")
        self.assertIn("b_engine.angelo_first_result_pending = false;", session)          # A failed session.
        external = self.read("source/blender/draw/engines/external/external_engine.cc")
        self.assertIn("angelo_preparing = render_engine->angelo_first_result_pending &&\n"
                      "                       !(render_engine->flag & (RE_ENGINE_VIEW_PAUSED | RE_ENGINE_VIEW_PAUSED_AUTO));",
                      external)                                                          # A paused view waits on purpose.
        self.assertIn("angelo_preparing = false;", external)                             # Reset at each draw.

    def test_the_cycles_copy_is_guarded_locked_and_before_the_early_return(self):
        """N5 (break-it of the Cycles note): the viewport-only guard, the copy under the lock uploads take and before
        the clear's early return, and the error clear after the session's draw."""
        driver = self.read("intern/cycles/blender/display_driver.cpp")
        body = driver[driver.index("void BlenderDisplayDriver::draw(const Params &params)"):]
        body = body[:body.index("\n}\n")]
        copy = body.index("  if (b_rv3d_ && !background_) {\n    b_engine_.angelo_first_result_pending = !has_result_;")
        self.assertLess(body.index("gpu_context_lock();"), copy)
        self.assertLess(copy, body.index("if (need_zero_) {"))
        self.assertIn("  if (b_rv3d_ && !background_) {\n    b_engine_.angelo_first_result_pending = true;", driver)
        session = self.read("intern/cycles/blender/session.cpp")
        view_draw = session[session.index("void BlenderSession::view_draw"):]
        self.assertLess(view_draw.index("session->draw();"), view_draw.index("b_engine.angelo_first_result_pending = false;"))

    def test_the_draw_manager_copies_it_to_the_region_and_rna_reads_it(self):
        self.assertIn("bool angelo_preparing = false;", self.read("source/blender/draw/intern/DRW_render.hh"))
        self.assertIn("ANGELO_ENGINE_PREPARING = (1 << 1)", self.read("source/blender/blenkernel/BKE_screen.hh"))
        draw = self.read("source/blender/draw/intern/draw_context.cc")
        self.assertIn("preparing = preparing || instance.angelo_preparing;", draw)
        self.assertIn("SET_FLAG_FROM_TEST(region->runtime->flag, preparing, "
                      "bke::ARegionRuntimeFlag::ANGELO_ENGINE_PREPARING);", draw)
        rna = self.read("source/blender/makesrna/intern/rna_screen.cc")
        self.assertIn('RNA_def_property(srna, "angelo_engine_preparing", PROP_BOOLEAN, PROP_NONE);', rna)
        self.assertIn('"rna_Region_angelo_engine_preparing_get", nullptr', rna)


class WhereTests(unittest.TestCase):
    def test_centred_in_the_free_span_under_the_library_search_pill(self):
        for scale in (1.0, 2.0):
            top, left, right, width = 700.0 * scale, 40.0 * scale, 840.0 * scale, 180.0 * scale
            x, y, w, h = note.place(900 * scale, 700 * scale, top, left, right, width, scale)
            self.assertAlmostEqual(x + w / 2, (left + right) / 2)
            pill_bottom = top - (lod.MARGIN + lod.PILL_H) * scale
            self.assertLess(y + h, pill_bottom)                                    # Never over the search pill.
            self.assertAlmostEqual(pill_bottom - (y + h), note.GAP * scale)
            self.assertEqual(h, note.HEIGHT * scale)

    def test_it_keeps_clear_of_the_librarys_open_panels_and_its_progress_bar(self):
        """S2 (break-it 2026-11-27): whatever the Library drew this frame, at 1x and 2x and narrow and wide spans."""
        for scale in (1.0, 2.0):
            s = scale
            for right in (700.0 * s, 1200.0 * s, 1800.0 * s):
                top, left, width = 700.0 * s, 40.0 * s, 180.0 * s
                for mode in ("search", "browse", None):
                    rects = lod.layout(right + 60 * s, top, top, left, right, mode, s)
                    avoid = [rects[key] for key in ("pill", "panel") if key in rects]
                    if mode is None:
                        avoid.append(lod.progress_rect(rects["pill"], s))   # A download under the pill.
                    with self.subTest(scale=scale, right=right, mode=mode):
                        spot = note.place(right + 60 * s, top, top, left, right, width, s, avoid)
                        self.assertFalse(any(note.overlaps(spot, rect) for rect in avoid), (spot, avoid))
                        self.assertGreaterEqual(spot[0], left)
                        self.assertLessEqual(spot[0] + spot[2], right)
                        self.assertGreaterEqual(spot[1], 0.0)

    def test_it_never_covers_an_open_panel_in_narrow_short_or_odd_scaled_views(self):
        """SHOULD-2 (break-it of v6): a clear spot or none, never one over the Library, over the reviewer's fuzz ranges
        (narrow spans, short views, odd scales, English to German widths of the note)."""
        drawn = 0
        for s in (0.75, 1.0, 1.25, 1.5, 2.0, 3.0):
            for span in range(420, 2000, 60):
                for top_pt in range(260, 1200, 80):
                    for note_w in (170.0, 207.0, 240.0):
                        left, top, width = 40.0 * s, top_pt * s, note_w * s
                        right = left + span * s
                        for mode in ("search", "browse", None):
                            rects = lod.layout(right + 60 * s, top, top, left, right, mode, s)
                            if not rects:
                                continue
                            avoid = [rects[key] for key in ("pill", "panel") if key in rects]
                            if mode is None:
                                avoid.append(lod.progress_rect(rects["pill"], s))
                            spot = note.place(right + 60 * s, top, top, left, right, width, s, avoid)
                            if spot is None:
                                continue
                            drawn += 1
                            with self.subTest(s=s, span=span, top=top_pt, w=note_w, mode=mode):
                                self.assertFalse(any(note.overlaps(spot, rect) for rect in avoid))
                                self.assertTrue(left <= spot[0] and spot[0] + spot[2] <= right and spot[1] >= 0.0)
        self.assertGreater(drawn, 0)

    def test_a_narrow_view_with_the_browse_panel_open_shows_no_note_over_it(self):
        s, left, top = 1.0, 40.0, 700.0
        right = left + 500.0                            # Under the ~600 pt a German note needs beside the panel.
        rects = lod.layout(right + 60, top, top, left, right, "browse", s)
        self.assertIsNone(note.place(right + 60, top, top, left, right, 207.0, s, [rects["pill"], rects["panel"]]))

    def test_nothing_drawn_leaves_it_under_the_pill(self):
        args = (900.0, 700.0, 700.0, 40.0, 840.0, 180.0, 1.0)
        self.assertEqual(note.place(*args, ()), note.place(*args))

    def test_a_note_wider_than_the_span_starts_at_its_left_edge_and_a_short_view_keeps_it_inside(self):
        x, y, _w, _h = note.place(300, 60, 60.0, 50.0, 250.0, 400.0, 1.0)
        self.assertEqual(x, 50.0)
        self.assertGreaterEqual(y, 0.0)


class PainterTests(unittest.TestCase):
    """What the Library's Painter records for the note: shapes clipped to the scrolled grid, never the drag ghost."""

    def painter(self):
        view = types.ModuleType("angelo_agent.chat_view")
        view.shape, view._font = (lambda *args: None), 0
        view.measure = lambda value, size=14, font=None, scale=None, shaped=True: len(value) * size * 0.5   # The ghost.
        with mock.patch.dict(sys.modules, dict(MODULES, **{"angelo_agent.chat_view": view})):
            return lod.Painter(1.0)

    def test_a_scrolled_tile_counts_only_where_the_grid_shows_it(self):
        paint = self.painter()
        paint.clipped = (100.0, 100.0, 300.0, 200.0)   # As Painter.clip leaves it (its scissor needs gpu).
        paint.shape((120.0, 40.0, 140.0, 142.0), (0, 0, 0, 1))   # Half scrolled out at the bottom.
        paint.shape((120.0, 400.0, 140.0, 142.0), (0, 0, 0, 1))  # Scrolled out entirely.
        self.assertEqual(paint.drawn, [(120.0, 100.0, 140.0, 82.0)])

    def test_the_drag_ghost_is_not_recorded(self):
        paint = self.painter()
        paint.text = lambda *args, **kwargs: None
        gpu = types.ModuleType("gpu")
        presets = types.ModuleType("gpu_extras.presets")
        presets.draw_texture_2d = lambda *args: None
        with mock.patch.dict(sys.modules, {"gpu": gpu, "gpu_extras": types.ModuleType("gpu_extras"),
                                           "gpu_extras.presets": presets}):
            paint.shape((0.0, 0.0, 10.0, 10.0), (0, 0, 0, 1))
            lod.draw_ghost(paint, 300.0, 300.0, None, "Crate")
        self.assertEqual(paint.drawn, [(0.0, 0.0, 10.0, 10.0)])


class WiringTests(unittest.TestCase):
    def test_the_add_on_registers_and_unregisters_it(self):
        text = (ADDON / "__init__.py").read_text(encoding="utf-8")
        self.assertIn("preview_preparing.register()", text)
        self.assertIn("preview_preparing.unregister()", text)

    def test_it_is_interface_text(self):
        from i18n import sources
        self.assertIn("preview_preparing", sources.UI_MODULES)

    def test_the_message_is_one_translatable_sentence(self):
        self.assertEqual(note.MESSAGE, "Preparing the preview…")


if __name__ == "__main__":
    unittest.main()
