# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Render a region over the last render (doc/angelo/render_region.rst). No Blender.

On a stand-in ``bpy``: the region's fractions from a drag (clamped, ordered, from the camera's frame), the smallest
region, the scene's kept region, the agent's region converted to Blender's convention, and the RENDER_REGION job
contract (region required and checked, no other field). Then the native side, read from its sources: the render
pipeline composes a region render where a border render inserts into black, a tile lands on the shown last render,
a new render drops a finished region render's kept pixels, the display shows the last render during a region render,
the operator checks the last render before taking it and gives the scene's render region back however the render
ends, and the external engine draws a region render over the last render without clearing it. The pixels themselves
are checked in Blender by ``test_blender_render_region_pixels``; the window by ``test_blender_render_region``.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import contextlib
import ctypes
import importlib.util
import os
import re
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "source/blender"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))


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
    bpy.data = SimpleNamespace(images=[])
    return bpy, {"bpy": bpy, "bpy.types": bpy.types, "bpy.app": bpy.app, "bpy.app.handlers": handlers}


BPY, MODULES = fake_bpy()
with mock.patch.dict(sys.modules, MODULES):
    from angelo_agent import job_render_region, job_spec, product_env, render_region, ui_text  # noqa: F401


def read(path):
    return (SOURCE / path).read_text(encoding="utf-8")


def body(text, signature):
    """The brace-matched body of the first function whose definition starts with ``signature``."""
    start = text.index(signature)
    open_brace = text.index("{", start)
    depth = 0
    for index in range(open_brace, len(text)):
        depth += {"{": 1, "}": -1}.get(text[index], 0)
        if depth == 0:
            return text[open_brace:index + 1]
    raise AssertionError("unbalanced " + signature)


class FractionTests(unittest.TestCase):
    def test_a_drag_in_any_direction_is_one_ordered_region_clamped_to_the_frame(self):
        self.assertEqual(render_region.fractions((0.8, 0.9), (0.2, 0.1)), (0.2, 0.1, 0.8, 0.9))
        self.assertEqual(render_region.fractions((-0.3, 0.5), (1.4, 0.6)), (0.0, 0.5, 1.0, 0.6))

    def test_a_camera_view_point_is_read_against_the_camera_frame(self):
        self.assertEqual(render_region.frame_point((150, 100), (100, 50), (300, 250)), (0.25, 0.25))
        self.assertIsNone(render_region.frame_point((1, 1), (5, 5), (5, 9)))   # A frame with no width.

    def test_the_smallest_region_is_a_few_pixels_of_the_frame_whatever_its_size(self):
        for width, height in ((320, 240), (1920, 1080), (4096, 4096)):
            side = render_region.MIN_PIXELS
            self.assertTrue(render_region.large_enough((0, 0, side / width, side / height), width, height))
            self.assertFalse(render_region.large_enough((0, 0, (side - 1) / width, 1), width, height))

    def test_the_kept_region_is_read_only_when_it_is_a_region(self):
        self.assertEqual(render_region.stored({"angelo_render_region": [0.1, 0.2, 0.3, 0.4]}), (0.1, 0.2, 0.3, 0.4))
        for value in (None, "x", [0.1, 0.2], [0.3, 0.2, 0.1, 0.4]):
            self.assertIsNone(render_region.stored({"angelo_render_region": value}))

    def test_the_frame_size_is_the_next_render_s(self):
        scene = SimpleNamespace(render=SimpleNamespace(resolution_x=1920, resolution_y=1080, resolution_percentage=50))
        self.assertEqual(render_region.frame_size(scene), (960, 540))

    def test_the_agent_s_region_from_the_top_left_becomes_blender_s_from_the_bottom_left(self):
        for got, want in zip(job_render_region.blender_region([0.1, 0.2, 0.5, 0.9]), (0.1, 0.1, 0.5, 0.8)):
            self.assertAlmostEqual(got, want)


class JobContractTests(unittest.TestCase):
    def start(self, **args):
        return job_spec.validate_job("angelo_job_start", dict(kind="RENDER_REGION", **args))

    def test_a_region_job_takes_its_region_and_nothing_else(self):
        request = self.start(region=[0.25, 0.25, 0.75, 0.75])
        self.assertEqual(request["region"], [0.25, 0.25, 0.75, 0.75])
        self.assertNotIn("output", request)
        with self.assertRaisesRegex(job_spec.JobRequestError, "needs: region"):
            self.start()
        with self.assertRaisesRegex(job_spec.JobRequestError, "does not take: output"):
            self.start(region=[0.25, 0.25, 0.75, 0.75], output="x.png")

    def test_a_region_is_checked_as_angelo_view_s(self):
        for region in ([0.5, 0.2, 0.4, 0.9], [0, 0, 1], [0, 0, 1.2, 1], [0.1, 0.1, 0.11, 0.9]):
            with self.assertRaises(job_spec.JobRequestError):
                self.start(region=region)

    def test_the_declaration_offers_the_kind_and_states_its_field(self):
        tool = job_spec.JOB_TOOLS[0]
        self.assertIn("RENDER_REGION", tool["inputSchema"]["properties"]["kind"]["enum"])
        self.assertIn("RENDER_REGION: region*", tool["description"])
        self.assertIn("RENDER_REGION", job_spec.RENDERS)   # Reads the scene; never a scene change (request_recovery).


class NativeSourceTests(unittest.TestCase):
    def test_the_pipeline_composes_a_region_render_where_a_border_render_inserts_into_black(self):
        pipeline = read("render/intern/pipeline.cc")
        uncrop = body(pipeline, "static void render_result_uncrop(Render *re)")
        self.assertLess(uncrop.index("region_render_compose(re, cancelled)"), uncrop.index("render_result_new("))
        self.assertIn("re->display->test_break()", uncrop)
        self.assertIn("render::angelo::region_render_new_render(re)", body(pipeline, "void RE_InitState("))
        shown = body(pipeline, "void RE_AcquireResultImage(Render *re, RenderResult *rr, const int view_id)")
        self.assertIn("region_render_display_result(re)", shown)
        self.assertNotIn("re->result->", shown)

    def test_every_merged_tile_also_lands_on_the_shown_last_render(self):
        engine = read("render/intern/engine.cc")
        for function in ("void RE_engine_update_result(", "void RE_engine_end_result("):
            text = body(engine, function)
            self.assertLess(text.index("render_result_merge(re->result, result)"),
                            text.index("region_render_merge_tile(re, result)"), function)

    def test_a_cancelled_or_stopped_region_render_puts_the_last_render_back(self):
        region = read("render/intern/angelo_region_render.cc")
        compose = body(region, "bool region_render_compose(Render *re, const bool cancelled)")
        self.assertIn("apply_kept_passes(*state, base, false)", compose)
        finish = body(region, "RegionOutcome region_render_finish(Render *re)")
        self.assertIn("apply_kept_passes(*state, state->base, false)", finish)
        self.assertIn("RegionOutcome::Restored", finish)

    def test_the_operator_checks_the_last_render_before_taking_it(self):
        operator = read("editors/render/render_region.cc")
        begin = body(operator, "bool render_region_begin(")
        self.assertLess(begin.index("region_render_base_usable("), begin.index("take_base(re, ima)"))
        self.assertLess(begin.index("region_render_arm("), begin.index("scene->r.mode = "))
        end = body(operator, "void render_region_end(")
        self.assertIn("scene->r.border = job->border", end)

    def test_the_operator_its_poll_and_the_rna_read_one_render_by_one_rule(self):
        # An agent's look renders into its own slot and puts the person's back: what a region goes over (the shown
        # slot's own render, else the last render) must be what the RNA reports, or the job refuses a fine region
        # as STALE_SETTING and a look changes the person's values.
        operator = read("editors/render/render_region.cc")
        self.assertIn("region_render_shown_result(re, ima)", body(operator, "bool render_region_begin("))
        self.assertIn("region_render_shows_last(ima)", body(operator, "static RenderResult *take_base("))
        self.assertIn("region_render_shows_last(ima)", body(operator, "static bool region_revert_poll("))
        rna = read("makesrna/intern/rna_scene.cc")
        size = body(rna, "static void rna_RenderSettings_angelo_last_render_size_get(")
        self.assertIn("region_render_shown_size(", size)
        self.assertNotIn("RE_AcquireResultRead", size)
        self.assertIn("region_render_shows_last(", body(rna, "static int rna_RenderSettings_angelo_region_render_get("))
        slots = read("render/intern/angelo_region_slots.cc")
        self.assertIn("ima->render_slot == ima->last_render_slot",
                      body(slots, "bool region_render_shows_last(const Image *ima)"))
        self.assertIn("THREAD_LOCK_READ", body(slots, "bool region_render_shown_size("))

    def test_what_a_region_cannot_keep_exact_is_refused_before_anything_changes(self):
        begin = body(read("editors/render/render_region.cc"), "bool render_region_begin(")
        taken = begin.index("take_base(re, ima)")
        for refusal in ("G.is_rendering", "R_STAMP_DRAW", "compositor_renders_other_scenes(scene)",
                        "RE_seq_render_active(", "is_animation"):
            self.assertLess(begin.index(refusal), taken, refusal)

    def test_a_region_render_shows_its_passes_not_the_last_render_s_composite(self):
        shown = body(read("render/intern/pipeline.cc"),
                     "void RE_AcquireResultImage(Render *re, RenderResult *rr, const int view_id)")
        self.assertIn("rv->ibuf != nullptr && shown == re->result", shown)

    def test_main_thread_reads_of_the_state_hold_the_result_lock(self):
        region = read("render/intern/angelo_region_render.cc")
        for function in ("bool region_render_can_revert(", "bool region_render_is_reverted(",
                         "bool region_render_last_region("):
            self.assertIn("THREAD_LOCK_READ", body(region, function), function)
        self.assertIn("region_render_new_render(re)", body(read("render/intern/pipeline.cc"), "void RE_InitState("))

    def test_region_renders_keep_the_engine_and_ordinary_renders_start_without_it(self):
        begin = body(read("editors/render/render_region.cc"), "bool render_region_begin(")
        ordinary, region = begin.split('RNA_boolean_get(op->ptr, "region_over_last")', 1)[1].split("return true;", 1)
        self.assertIn("RE_FreePersistentData(scene)", ordinary)   # Nothing a region render kept leaks into F12.
        self.assertIn("R_PERSISTENT_DATA", ordinary)               # Unless the person keeps Persistent Data.
        self.assertIn("| R_PERSISTENT_DATA", region)
        self.assertIn("R_PERSISTENT_DATA", read("editors/render/render_region.cc").split("REGION_MODE_BITS =", 1)[1][:80])

    def test_every_way_a_render_ends_gives_the_scene_s_render_region_back(self):
        internal = read("editors/render/render_internal.cc")
        self.assertIn("render_region_end(rj->scene, rj->re, &rj->angelo_region, rj->reports)",
                      body(internal, "static void render_endjob(void *rjv)"))
        self.assertIn("render_region_end(rj->scene, rj->re, &rj->angelo_region, nullptr)",
                      body(internal, "static void render_freejob(void *rjv)"))
        execute = body(internal, "static wmOperatorStatus screen_render_exec(bContext *C, wmOperator *op)")
        self.assertLess(execute.index("render_region_begin("), execute.index("BKE_image_backup_render("))
        self.assertIn("render_region_end(scene, re, &region_job, op->reports)", execute)
        invoke = body(internal, "static wmOperatorStatus screen_render_invoke(")
        self.assertLess(invoke.index("render_region_begin("), invoke.index("BKE_image_backup_render("))

    def test_the_engine_draws_a_region_render_over_the_last_render(self):
        external = read("draw/engines/external/external_engine.cc")
        for clear in ("GPU_framebuffer_clear_color(dfbl->default_fb", "GPU_framebuffer_clear_depth(dfbl->default_fb"):
            start = external.index(clear)
            self.assertIn("DRW_engine_external_region_underlay(draw_ctx)", external[start - 300:start], clear)
        order = read("draw/intern/draw_view_data.hh")
        self.assertLess(order.index("callback(image);"), order.index("callback(external);"))

    def test_the_new_files_stay_under_the_size_limit(self):
        for path in ("render/intern/angelo_region_render.cc", "render/intern/angelo_region_pixels.cc",
                     "render/intern/angelo_region_slots.cc",
                     "editors/render/render_region.cc", "render/RE_angelo_region.hh"):
            self.assertLess(len(read(path).splitlines()), 500, path)


class AddonSourceTests(unittest.TestCase):
    def test_the_person_reaches_it_from_the_plus_menu_the_render_menu_and_the_render_window(self):
        source = (ROOT / "scripts/addons_core/angelo_agent/render_region.py").read_text()
        self.assertIn('"render_region", TITLE, WHY', source)
        self.assertIn("TOPBAR_MT_render.append(render_menu)", source)
        pills = (ROOT / "scripts/addons_core/angelo_agent/render_region_pills.py").read_text()
        self.assertIn("SpaceImageEditor", pills)
        self.assertTrue(re.search(r'bl_idname = "angelo\.render_region_input"', pills))

    def test_the_card_is_about_the_rendered_scene_never_the_timers_window(self):
        """A render's end is a handler and the card opens from a timer: neither has a window of its own (Blender's
        context is its first window), so the rendered scene is held by identity and passed to the card, which holds
        it (shown only where that scene shows; its choices refused elsewhere, saying why). 2.2.0 audit."""
        source = (ROOT / "scripts/addons_core/angelo_agent/render_region.py").read_text()
        ended = source[source.index("def _render_ended"):source.index("CLASSES = (")]
        self.assertIn("live_target.scene_ref(scene)", ended)
        self.assertIn("render_region_card.show(render_region_card.phase_for(state(live)), live)", ended)
        self.assertNotIn("scenes.get(", ended)
        self.assertIn("render_region_card.show(render_region_card.NO_RENDER_PHASE, scene)", source)
        card = (ROOT / "scripts/addons_core/angelo_agent/render_region_card.py").read_text()
        self.assertIn('scene_actions = frozenset({"revert", "again", "new", "render_full"})', card)
        self.assertIn("card_host.request(RegionRenderCard(phase), scene=scene)", card)
        self.assertIn("b.notice(ERROR_KIND, self.error)", card)
        waiting = source[source.index("def _draw_when_shown"):source.index("class ANGELO_OT_render_region_again")]
        self.assertIn("scene_target(scene, bpy.context.window_manager)", waiting)   # Any window showing it.
        self.assertNotIn("context.scene", waiting)


EXPECTED_NO_VIEW = "Open an Image Editor to show the image in"


@contextlib.contextmanager
def _patch_addon_submodules(**submodules):
    """Patch ``angelo_agent.<name>`` in both ``sys.modules`` and the package attribute.

    ``from . import <name>`` reads the attribute on ``angelo_agent`` first when another suite in the same host
    process already imported that submodule, bypassing ``sys.modules``.
    """
    import angelo_agent
    with contextlib.ExitStack() as stack:
        stack.enter_context(
            mock.patch.dict(sys.modules, {f"angelo_agent.{name}": mod for name, mod in submodules.items()}))
        for name, mod in submodules.items():
            stack.enter_context(mock.patch.object(angelo_agent, name, mod, create=True))
        yield


class _FakeImageSpace:
    """Stand-in ``SpaceImageEditor`` modelling ``source/blender/editors/space_image/image_edit.cc:59``."""

    def __init__(self, image=None, mode='VIEW'):
        self._image = image
        self.mode = mode

    @property
    def image(self):
        return self._image

    @image.setter
    def image(self, value):
        self._image = value
        if (value is None or getattr(value, "type", None) in ('RENDER_RESULT', 'COMPOSITING')) and self.mode == 'PAINT':
            self.mode = 'VIEW'


class _FakeWindow:
    """Stand-in ``wmWindow`` modelling ``WM_window_ensure_active_view_layer`` (``wm_window.cc:3517``) and visibility."""

    def __init__(self, scene, screen, pointer, *, view_layer=None, minimized=False, parent=None):
        self._scene = scene
        self.screen = screen
        self._pointer = pointer
        self.session_uid = pointer
        self.view_layer = view_layer or (next(iter(scene.view_layers.values())) if scene.view_layers else None)
        self.minimized = minimized
        self.parent = parent

    def as_pointer(self):
        return self._pointer

    @property
    def scene(self):
        return self._scene

    @scene.setter
    def scene(self, new_scene):
        self._scene = new_scene
        # wm_window.cc:3517: keeps the active view layer name when the new scene has a layer with that name.
        current_name = getattr(self.view_layer, "name", None)
        if current_name in new_scene.view_layers:
            self.view_layer = new_scene.view_layers[current_name]
        elif new_scene.view_layers:
            self.view_layer = next(iter(new_scene.view_layers.values()))


class _RenderViewHarness:
    """Stand-in Blender modelling ``render_view.cc``, ``image_edit.cc:59``, ``wm_window.cc:3517`` and preferences."""

    def __init__(self, display='WINDOW', *, last_size=(640, 360), is_dirty=False, can_open_window=True,
                 can_open_area=True, can_open_screen=True, view_show_result=None, view_show_error=None,
                 has_render_result=True, camera=True, layers=("ViewLayer",)):
        self.can_open_window = can_open_window
        self.can_open_area = can_open_area
        self.can_open_screen = can_open_screen
        self.view_show_result = view_show_result
        self.view_show_error = view_show_error
        self.view_show_calls = []
        self.raised = []
        self.drawn = []
        self.timers = []
        self.cards = []
        self.reports = []
        self.timer_reports = []
        self._next_pointer = 100
        self.render_result = SimpleNamespace(name="Render Result", type='RENDER_RESULT') if has_render_result else None
        self.images = [self.render_result] if self.render_result is not None else []
        self.scene = self.make_scene("Scene", last_size=last_size, camera=camera, layers=layers)
        self.prefs = self._make_prefs(display, is_dirty)
        self.main_view = self.make_area('VIEW_3D', perspective='PERSP')
        self.main_window = self.make_window(self.scene, [self.main_view])
        self.wm = SimpleNamespace(windows=[self.main_window])
        self._override = {}
        self.context = self._make_context(self.main_window, self.main_view)
        self.bpy = self._make_bpy()

    def _pointer(self):
        self._next_pointer += 1
        return self._next_pointer

    def make_scene(self, name, *, last_size=(640, 360), camera=True, layers=("ViewLayer",)):
        view_layers = {layer_name: SimpleNamespace(name=layer_name) for layer_name in layers}
        return SimpleNamespace(name=name, camera=object() if camera else None, view_layers=view_layers,
                               render=SimpleNamespace(angelo_last_render_size=last_size))

    def make_area(self, kind, *, image=None, mode='VIEW', perspective='PERSP', width=800, height=600):
        space = (_FakeImageSpace(image=image, mode=mode) if kind == 'IMAGE_EDITOR'
                 else SimpleNamespace(region_3d=SimpleNamespace(view_perspective=perspective)) if kind == 'VIEW_3D'
                 else SimpleNamespace())
        area = SimpleNamespace(type=kind, spaces=SimpleNamespace(active=space), width=width, height=height,
                               regions=[SimpleNamespace(type='WINDOW')], redraws=0)
        area.tag_redraw = lambda: setattr(area, "redraws", area.redraws + 1)
        return area

    def make_window(self, scene, areas, *, temporary=False, screen=True, view_layer=None, minimized=False,
                    parent=None, show_fullscreen=False):
        shown = (SimpleNamespace(areas=list(areas), is_temporary=temporary, show_fullscreen=show_fullscreen)
                 if screen else None)
        return _FakeWindow(scene, shown, self._pointer(), view_layer=view_layer, minimized=minimized, parent=parent)

    def _make_prefs(self, display, is_dirty):
        harness = self

        class _View:
            def __init__(self, initial):
                self._value = initial

            @property
            def render_display_type(self):
                return self._value

            @render_display_type.setter
            def render_display_type(self, value):
                self._value = value
                harness.prefs.is_dirty = True

        dirty_prop = SimpleNamespace(is_readonly=False)
        return SimpleNamespace(view=_View(display), is_dirty=is_dirty,
                               bl_rna=SimpleNamespace(properties={"is_dirty": dirty_prop}))

    def _make_context(self, window, area, *, view_layer=None):
        harness = self

        @contextlib.contextmanager
        def temp_override(**kwargs):
            previous = dict(harness._override)
            harness._override.update(kwargs)
            try:
                yield
            finally:
                harness._override = previous

        layer = view_layer or (window.view_layer if window else None)
        return SimpleNamespace(scene=window.scene if window else self.scene, window=window, area=area,
                               view_layer=layer, window_manager=self.wm, preferences=self.prefs,
                               temp_override=temp_override)

    def _active(self, key, default):
        return self._override.get(key, default)

    def _view_show(self, mode='INVOKE_DEFAULT'):
        window = self._active("window", self.context.window)
        display = self.prefs.view.render_display_type
        self.view_show_calls.append((display, window))
        if self.view_show_error is not None:
            raise self.view_show_error
        if self.view_show_result is not None:
            return self.view_show_result
        # render_view.cc:357: temporary window gets lowered, never opens a render view.
        if window is None or window.screen is None or window.screen.is_temporary:
            return {'FINISHED'}
        # render_view.cc:362: find first window on current scene showing Render Result.
        win_show = next((c for c in self.wm.windows if c.scene == window.scene and c.screen is not None
                         and any(render_region.shows_render(a) for a in c.screen.areas)), None)
        # render_view.cc:368-374: raise an existing temporary IMAGE_EDITOR window or another window showing Render Result.
        for candidate in self.wm.windows:
            if candidate.screen is None or not candidate.screen.areas:
                continue
            if ((candidate.screen.is_temporary and candidate.screen.areas[0].type == 'IMAGE_EDITOR')
                    or (candidate is win_show and win_show is not window)):
                candidate.minimized = False
                self.raised.append(candidate)
                return {'FINISHED'}
        # render_view.cc:141: Keep User Interface does nothing.
        if display == 'NONE':
            return {'FINISHED'}
        result_image = self.render_result or SimpleNamespace(name="Render Result", type='RENDER_RESULT')
        if self.render_result is None:
            self.render_result = result_image
            self.images.append(result_image)
        if display == 'WINDOW':
            if not self.can_open_window:
                return {'FINISHED'}
            render_area = self.make_area('IMAGE_EDITOR', image=result_image, mode='VIEW')
            self.wm.windows.append(self.make_window(window.scene, [render_area], temporary=True,
                                                    view_layer=window.view_layer))
            return {'FINISHED'}
        if display == 'SCREEN':
            if getattr(window.screen, "show_fullscreen", False):
                # render_view.cc:206: already full-screen falls through into the AREA selection below.
                display = 'AREA'
            else:
                if not self.can_open_screen:
                    return {'FINISHED'}
                render_area = self.make_area('IMAGE_EDITOR', image=result_image, mode='VIEW')
                window.screen = SimpleNamespace(areas=[render_area], is_temporary=False, show_fullscreen=True)
                return {'FINISHED'}
        if display == 'AREA':
            if not self.can_open_area or not window.screen.areas:
                return {'FINISHED'}
            empty = next((a for a in window.screen.areas if a.type == 'IMAGE_EDITOR'
                          and a.spaces.active.mode == 'VIEW' and a.spaces.active.image is None), None)
            if empty is not None:
                empty.spaces.active.image = result_image
                return {'FINISHED'}
            non_image = [a for a in window.screen.areas
                         if a.type != 'IMAGE_EDITOR' and a.width > 30 and a.height > 30]
            chosen = max(non_image or window.screen.areas, key=lambda a: a.width * a.height)
            chosen.type = 'IMAGE_EDITOR'
            chosen.spaces = SimpleNamespace(active=_FakeImageSpace(image=result_image, mode='VIEW'))
            return {'FINISHED'}
        return {'FINISHED'}

    def _render_region_draw(self, mode='INVOKE_DEFAULT'):
        window = self._active("window", self.context.window)
        area = self._active("area", self.context.area)
        region = self._active("region", None)
        self.drawn.append((window, area, region))
        return {'RUNNING_MODAL'}

    def _make_bpy(self):
        timers = SimpleNamespace(register=lambda fn, first_interval=0.0: self.timers.append((fn, first_interval)))
        ops = SimpleNamespace(
            render=SimpleNamespace(view_show=self._view_show),
            angelo=SimpleNamespace(render_region_draw=self._render_region_draw),
        )
        return SimpleNamespace(context=self.context, ops=ops, data=SimpleNamespace(images=self.images),
                               app=SimpleNamespace(timers=timers))

    def run(self, context=None):
        ctx = context or self.context
        card = SimpleNamespace(NO_RENDER_PHASE="no_render",
                               show=lambda phase, scene=None: self.cards.append((phase, scene)))
        studio_ops = SimpleNamespace(report=lambda level, message: self.timer_reports.append((level, message)))
        import qa_operator
        op = qa_operator.stand_in(render_region.ANGELO_OT_render_region,
                                  report=lambda level, message: self.reports.append((set(level), message)))
        with (mock.patch.object(render_region, "bpy", self.bpy),
              _patch_addon_submodules(render_region_card=card, studio_library_ops=studio_ops)):
            result = render_region.ANGELO_OT_render_region.execute(op, ctx)
        return result

    def pump_timers(self, max_ticks=30):
        card = SimpleNamespace(NO_RENDER_PHASE="no_render",
                               show=lambda phase, scene=None: self.cards.append((phase, scene)))
        studio_ops = SimpleNamespace(report=lambda level, message: self.timer_reports.append((level, message)))
        with (mock.patch.object(render_region, "bpy", self.bpy),
              _patch_addon_submodules(render_region_card=card, studio_library_ops=studio_ops)):
            for fn, _interval in list(self.timers):
                for _ in range(max_ticks):
                    if fn() is None:
                        break


class RenderViewOpeningTests(unittest.TestCase):
    def setUp(self):
        render_region._waiting["tries"] = 0

    def tearDown(self):
        render_region._waiting["tries"] = 0

    def test_all_four_render_in_preferences_open_a_drawable_view_and_keep_the_preference(self):
        for display in ('WINDOW', 'AREA', 'SCREEN', 'NONE'):
            with self.subTest(render_display_type=display):
                harness = _RenderViewHarness(display=display, is_dirty=False)
                result = harness.run()
                harness.pump_timers()
                self.assertEqual(result, {'FINISHED'})
                self.assertEqual(len(harness.drawn), 1, f"draw tool must start under {display}")
                window, area, region = harness.drawn[0]
                self.assertFalse(window.minimized)
                self.assertIs(window.scene, harness.scene)
                self.assertTrue(render_region.shows_render(area))
                self.assertEqual(region.type, 'WINDOW')
                self.assertEqual(harness.prefs.view.render_display_type, display)
                self.assertFalse(harness.prefs.is_dirty)
                self.assertEqual(harness.reports, [])
                if display == 'NONE':
                    self.assertEqual(harness.main_view.type, 'VIEW_3D', "Keep User Interface keeps main layout")

    def test_keep_ui_preserves_an_already_dirty_preferences_flag(self):
        harness = _RenderViewHarness(display='NONE', is_dirty=True)
        self.assertEqual(harness.run(), {'FINISHED'})
        harness.pump_timers()
        self.assertEqual(len(harness.drawn), 1)
        self.assertEqual(harness.prefs.view.render_display_type, 'NONE')
        self.assertTrue(harness.prefs.is_dirty)

    def test_keep_ui_reuses_an_empty_image_editor_in_invoking_window_without_spawning_a_window(self):
        harness = _RenderViewHarness(display='NONE')
        empty = harness.make_area('IMAGE_EDITOR', image=None, mode='VIEW')
        harness.main_window.screen.areas.append(empty)
        self.assertEqual(harness.run(), {'FINISHED'})
        self.assertEqual(len(harness.wm.windows), 1)
        self.assertTrue(render_region.shows_render(empty))
        self.assertEqual(len(harness.drawn), 1)
        self.assertIs(harness.drawn[0][0], harness.main_window)
        self.assertIs(harness.drawn[0][1], empty)
        self.assertEqual(harness.prefs.view.render_display_type, 'NONE')
        self.assertFalse(harness.prefs.is_dirty)

    def test_keep_ui_never_reuses_an_empty_image_editor_in_a_minimized_second_window(self):
        # MUST-1: a minimized second window containing an empty Image Editor must not receive the modal draw tool.
        harness = _RenderViewHarness(display='NONE')
        hidden_empty = harness.make_area('IMAGE_EDITOR', image=None, mode='VIEW')
        minimized_window = harness.make_window(harness.scene, [hidden_empty], minimized=True)
        harness.wm.windows.append(minimized_window)
        self.assertEqual(harness.run(), {'FINISHED'})
        harness.pump_timers()
        self.assertEqual(len(harness.drawn), 1)
        window, area, _region = harness.drawn[0]
        self.assertFalse(window.minimized)
        self.assertIsNot(window, minimized_window)
        self.assertTrue(render_region.shows_render(area))
        self.assertIsNone(hidden_empty.spaces.active.image)
        self.assertEqual(harness.prefs.view.render_display_type, 'NONE')
        self.assertFalse(harness.prefs.is_dirty)
        # Even when view_show cannot open any view, refuse cleanly instead of drawing in the minimized window.
        blocked = _RenderViewHarness(display='NONE', can_open_window=False, can_open_area=False)
        blocked_empty = blocked.make_area('IMAGE_EDITOR', image=None, mode='VIEW')
        blocked.wm.windows.append(blocked.make_window(blocked.scene, [blocked_empty], minimized=True))
        self.assertEqual(blocked.run(), {'CANCELLED'})
        self.assertEqual(blocked.drawn, [])
        self.assertIsNone(blocked_empty.spaces.active.image)
        self.assertEqual(blocked.reports, [({'WARNING'}, EXPECTED_NO_VIEW)])

    def test_existing_render_result_and_camera_views_are_reused_directly_under_every_preference(self):
        for display in ('WINDOW', 'AREA', 'SCREEN', 'NONE'):
            with self.subTest(case="existing_render_result", display=display):
                harness = _RenderViewHarness(display=display)
                existing = harness.make_area('IMAGE_EDITOR', image=harness.render_result, mode='VIEW')
                harness.main_window.screen.areas.append(existing)
                self.assertEqual(harness.run(), {'FINISHED'})
                self.assertEqual(len(harness.wm.windows), 1)
                self.assertEqual(len(harness.drawn), 1)
                self.assertIs(harness.drawn[0][1], existing)
            with self.subTest(case="existing_camera_view", display=display):
                harness = _RenderViewHarness(display=display)
                harness.main_view.spaces.active.region_3d.view_perspective = 'CAMERA'
                self.assertEqual(harness.run(), {'FINISHED'})
                self.assertEqual(len(harness.wm.windows), 1)
                self.assertEqual(len(harness.drawn), 1)
                self.assertIs(harness.drawn[0][1], harness.main_view)

    def test_no_last_render_shows_card_and_never_opens_a_view(self):
        for display in ('WINDOW', 'NONE'):
            with self.subTest(display=display):
                harness = _RenderViewHarness(display=display, last_size=(0, 0), camera=False)
                self.assertEqual(harness.run(), {'CANCELLED'})
                self.assertEqual(harness.cards, [("no_render", harness.scene)])
                self.assertEqual(harness.drawn, [])
                self.assertEqual(harness.prefs.view.render_display_type, display)
                self.assertFalse(harness.prefs.is_dirty)

    def test_fallback_never_takes_over_occupied_paint_or_other_image_editor(self):
        # MUST-2: Scene A's Render window is open while Scene B has a Texture Paint editor (mode='PAINT').
        # view_show raises Scene A's window and returns early; the fallback must reuse Scene A's dedicated Render
        # viewer and keep Scene B's Texture Paint editor's image and PAINT mode completely untouched.
        albedo = SimpleNamespace(name="albedo.png", type='IMAGE')
        harness = _RenderViewHarness(display='NONE')
        paint_editor = harness.make_area('IMAGE_EDITOR', image=albedo, mode='PAINT')
        harness.main_window.screen.areas.append(paint_editor)
        scene_a = harness.make_scene("Scene A")
        temp_render_area = harness.make_area('IMAGE_EDITOR', image=harness.render_result, mode='VIEW')
        temp_render_win = harness.make_window(scene_a, [temp_render_area], temporary=True, minimized=True)
        harness.wm.windows.append(temp_render_win)
        self.assertEqual(harness.run(), {'FINISHED'})
        harness.pump_timers()
        self.assertIs(paint_editor.spaces.active.image, albedo)
        self.assertEqual(paint_editor.spaces.active.mode, 'PAINT')
        self.assertEqual(len(harness.drawn), 1)
        window, area, _region = harness.drawn[0]
        self.assertIs(window, temp_render_win)
        self.assertFalse(window.minimized)
        self.assertTrue(render_region.shows_render(area))
        # When no safe target exists at all (headless/blocked) and only occupied editors exist, refuse cleanly.
        for mode in ('PAINT', 'VIEW', 'UV', 'MASK'):
            with self.subTest(occupied_mode=mode):
                blocked = _RenderViewHarness(display='NONE', view_show_result={'PASS_THROUGH'})
                occupied = blocked.make_area('IMAGE_EDITOR', image=albedo, mode=mode)
                blocked.main_window.screen.areas.append(occupied)
                self.assertEqual(blocked.run(), {'CANCELLED'})
                self.assertIs(occupied.spaces.active.image, albedo)
                self.assertEqual(occupied.spaces.active.mode, mode)
                self.assertEqual(blocked.drawn, [])
                self.assertEqual(blocked.reports, [({'WARNING'}, EXPECTED_NO_VIEW)])
        # Even a temporary Image Editor window in Paint mode is never overwritten.
        blocked_temp = _RenderViewHarness(display='NONE', can_open_window=False, can_open_area=False)
        temp_paint_area = blocked_temp.make_area('IMAGE_EDITOR', image=albedo, mode='PAINT')
        blocked_temp.wm.windows.append(blocked_temp.make_window(blocked_temp.scene, [temp_paint_area], temporary=True))
        self.assertEqual(blocked_temp.run(), {'CANCELLED'})
        self.assertIs(temp_paint_area.spaces.active.image, albedo)
        self.assertEqual(temp_paint_area.spaces.active.mode, 'PAINT')
        self.assertEqual(blocked_temp.drawn, [])
        self.assertEqual(blocked_temp.reports, [({'WARNING'}, EXPECTED_NO_VIEW)])

    def test_existing_image_editor_showing_another_image_stays_intact_when_render_window_opens(self):
        other = SimpleNamespace(name="albedo.png", type='IMAGE')
        harness = _RenderViewHarness(display='NONE')
        editor = harness.make_area('IMAGE_EDITOR', image=other, mode='VIEW')
        harness.main_window.screen.areas.append(editor)
        self.assertEqual(harness.run(), {'FINISHED'})
        harness.pump_timers()
        self.assertIs(editor.spaces.active.image, other)
        self.assertEqual(editor.spaces.active.mode, 'VIEW')
        self.assertEqual(len(harness.drawn), 1)
        self.assertTrue(render_region.shows_render(harness.drawn[0][1]))
        self.assertIsNot(harness.drawn[0][1], editor)

    def test_window_open_failure_falls_back_to_area_and_restores_preferences(self):
        for display in ('NONE', 'WINDOW'):
            with self.subTest(display=display):
                harness = _RenderViewHarness(display=display, can_open_window=False, can_open_area=True)
                self.assertEqual(harness.run(), {'FINISHED'})
                harness.pump_timers()
                self.assertEqual(len(harness.drawn), 1)
                window, area, _region = harness.drawn[0]
                self.assertFalse(window.minimized)
                self.assertTrue(render_region.shows_render(area))
                self.assertEqual(harness.prefs.view.render_display_type, display)
                self.assertFalse(harness.prefs.is_dirty)

    def test_invoked_from_temporary_window_uses_main_window(self):
        harness = _RenderViewHarness(display='NONE')
        prefs_area = harness.make_area('PREFERENCES')
        prefs_win = harness.make_window(harness.scene, [prefs_area], temporary=True)
        harness.wm.windows.append(prefs_win)
        ctx = harness._make_context(prefs_win, prefs_area)
        self.assertEqual(harness.run(ctx), {'FINISHED'})
        harness.pump_timers()
        self.assertEqual(len(harness.drawn), 1)
        window, area, _region = harness.drawn[0]
        self.assertFalse(window.minimized)
        self.assertIsNot(window, prefs_win)
        self.assertTrue(render_region.shows_render(area))

    def test_existing_temp_viewer_preserves_reference_image_and_syncs_view_layer_across_scenes(self):
        # MUST-2: a temporary Render window displaying a user reference image must never be overwritten.
        ref_img = SimpleNamespace(name="ref.png", type='IMAGE')
        harness = _RenderViewHarness(display='NONE')
        temp_area = harness.make_area('IMAGE_EDITOR', image=ref_img, mode='VIEW')
        temp_win = harness.make_window(harness.scene, [temp_area], temporary=True)
        harness.wm.windows.append(temp_win)
        self.assertEqual(harness.run(), {'CANCELLED'})
        self.assertIs(temp_area.spaces.active.image, ref_img)
        self.assertFalse(render_region.shows_render(temp_area))
        self.assertEqual(harness.drawn, [])
        self.assertEqual(harness.reports, [({'WARNING'}, EXPECTED_NO_VIEW)])
        self.assertEqual(harness.prefs.view.render_display_type, 'NONE')
        self.assertFalse(harness.prefs.is_dirty)
        # Cross-scene temporary View-mode Image Editor showing a reference image must also be preserved.
        harness_ref_other = _RenderViewHarness(display='NONE')
        scene_ref = harness_ref_other.make_scene("Scene Ref")
        temp_ref_area = harness_ref_other.make_area('IMAGE_EDITOR', image=ref_img, mode='VIEW')
        temp_ref_win = harness_ref_other.make_window(scene_ref, [temp_ref_area], temporary=True)
        harness_ref_other.wm.windows.append(temp_ref_win)
        self.assertEqual(harness_ref_other.run(), {'CANCELLED'})
        self.assertIs(temp_ref_win.scene, scene_ref)
        self.assertIs(temp_ref_area.spaces.active.image, ref_img)
        self.assertEqual(harness_ref_other.drawn, [])
        self.assertEqual(harness_ref_other.reports, [({'WARNING'}, EXPECTED_NO_VIEW)])
        # An empty temporary View-mode Image Editor on the same scene IS safe to reuse.
        harness_empty = _RenderViewHarness(display='NONE')
        empty_temp_area = harness_empty.make_area('IMAGE_EDITOR', image=None, mode='VIEW')
        empty_temp_win = harness_empty.make_window(harness_empty.scene, [empty_temp_area], temporary=True)
        harness_empty.wm.windows.append(empty_temp_win)
        self.assertEqual(harness_empty.run(), {'FINISHED'})
        self.assertTrue(render_region.shows_render(empty_temp_area))
        self.assertEqual(len(harness_empty.drawn), 1)
        self.assertIs(harness_empty.drawn[0][1], empty_temp_area)
        # SHOULD-1: cross-scene temporary Render window must sync view_layer to the invoking window's layer
        # even when both scenes share the viewer's previous view layer name.
        layers = ("Foreground", "Background")
        harness2 = _RenderViewHarness(display='NONE', layers=layers)
        harness2.main_window.view_layer = harness2.scene.view_layers["Background"]
        harness2.context.view_layer = harness2.scene.view_layers["Background"]
        scene_a = harness2.make_scene("Scene A", layers=layers)
        temp_area2 = harness2.make_area('IMAGE_EDITOR', image=harness2.render_result, mode='VIEW')
        temp_win2 = harness2.make_window(scene_a, [temp_area2], temporary=True,
                                         view_layer=scene_a.view_layers["Foreground"])
        harness2.wm.windows.append(temp_win2)
        self.assertEqual(harness2.run(), {'FINISHED'})
        harness2.pump_timers()
        self.assertIs(temp_win2.scene, harness2.scene)
        self.assertIs(temp_win2.view_layer, harness2.scene.view_layers["Background"])
        self.assertEqual(len(harness2.drawn), 1)
        self.assertIs(harness2.drawn[0][0], temp_win2)
        # A child temporary window (parent != None) must not be rebound across scenes.
        harness3 = _RenderViewHarness(display='NONE', can_open_window=False, can_open_area=False)
        scene_other = harness3.make_scene("Scene Other")
        parent_win = harness3.make_window(scene_other, [harness3.make_area('VIEW_3D')])
        child_temp = harness3.make_window(scene_other, [harness3.make_area('IMAGE_EDITOR', mode='VIEW')],
                                          temporary=True, parent=parent_win)
        harness3.wm.windows.extend([parent_win, child_temp])
        self.assertEqual(harness3.run(), {'CANCELLED'})
        self.assertIs(child_temp.scene, scene_other)
        self.assertEqual(harness3.reports, [({'WARNING'}, EXPECTED_NO_VIEW)])

    def test_minimized_render_window_is_restored_or_refused_for_immediate_and_deferred_draws(self):
        # MUST-1: minimized Render window showing current scene's Render Result under Keep User Interface must be
        # restored and raised visibly, never attached while still minimized.
        harness = _RenderViewHarness(display='NONE')
        render_area = harness.make_area('IMAGE_EDITOR', image=harness.render_result, mode='VIEW')
        render_win = harness.make_window(harness.scene, [render_area], temporary=True, minimized=True)
        harness.wm.windows.append(render_win)
        result = harness.run()
        self.assertEqual(result, {'FINISHED'})
        for drawn_win, _drawn_area, _drawn_region in harness.drawn:
            self.assertFalse(drawn_win.minimized, "modal draw tool attached to a minimized window")
        harness.pump_timers()
        self.assertEqual(len(harness.drawn), 1)
        window, area, _region = harness.drawn[0]
        self.assertIs(window, render_win)
        self.assertFalse(window.minimized)
        self.assertIn(render_win, harness.raised)
        self.assertTrue(render_region.shows_render(area))
        self.assertEqual(harness.prefs.view.render_display_type, 'NONE')
        self.assertFalse(harness.prefs.is_dirty)
        # Real Blender wmWindow lacks a Python .minimized attribute: invoking from another window still calls
        # render.view_show to restore/raise the Render window via wm_window_raise before attaching the tool.
        native = _RenderViewHarness(display='NONE')
        native_area = native.make_area('IMAGE_EDITOR', image=native.render_result, mode='VIEW')
        native_win = native.make_window(native.scene, [native_area], temporary=True)
        del native_win.minimized
        native.wm.windows.append(native_win)
        self.assertEqual(native.run(), {'FINISHED'})
        native.pump_timers()
        self.assertIn(native_win, native.raised)
        self.assertEqual(len(native.drawn), 1)
        self.assertIs(native.drawn[0][0], native_win)
        self.assertEqual(native.prefs.view.render_display_type, 'NONE')
        self.assertFalse(native.prefs.is_dirty)
        # If the minimized Render window cannot be restored, refuse cleanly instead of drawing while minimized.
        blocked = _RenderViewHarness(display='NONE', view_show_result={'PASS_THROUGH'})
        blocked_area = blocked.make_area('IMAGE_EDITOR', image=blocked.render_result, mode='VIEW')
        blocked_win = blocked.make_window(blocked.scene, [blocked_area], temporary=True, minimized=True)
        blocked.wm.windows.append(blocked_win)
        self.assertEqual(blocked.run(), {'CANCELLED'})
        self.assertEqual(blocked.drawn, [])
        self.assertTrue(blocked_win.minimized)
        self.assertEqual(blocked.reports, [({'WARNING'}, EXPECTED_NO_VIEW)])
        # Deferred draw timer (_draw_when_shown) must also wait until the target window is visible.
        deferred = _RenderViewHarness(display='WINDOW')
        deferred_area = deferred.make_area('IMAGE_EDITOR', image=deferred.render_result, mode='VIEW')
        deferred_win = deferred.make_window(deferred.scene, [deferred_area], temporary=True, minimized=True)
        deferred.wm.windows.append(deferred_win)
        with mock.patch.object(render_region, "bpy", deferred.bpy):
            self.assertEqual(render_region._draw_when_shown(lambda: deferred.scene), 0.1)
            self.assertEqual(deferred.drawn, [])
            deferred_win.minimized = False
            self.assertIsNone(render_region._draw_when_shown(lambda: deferred.scene))
        self.assertEqual(len(deferred.drawn), 1)
        self.assertIs(deferred.drawn[0][0], deferred_win)

    def test_area_retry_never_overwrites_a_maximized_occupied_image_editor(self):
        # SHOULD-2: when separate-window creation fails in a screen with only a maximized, occupied Image Editor,
        # the AREA fallback must not invoke render_view.cc:249 and overwrite that editor's image.
        albedo = SimpleNamespace(name="albedo.png", type='IMAGE')
        for display in ('NONE', 'WINDOW', 'AREA', 'SCREEN'):
            for mode in ('PAINT', 'VIEW'):
                with self.subTest(display=display, mode=mode):
                    harness = _RenderViewHarness(display=display, can_open_window=False,
                                                 can_open_area=True, can_open_screen=False)
                    maximized = harness.make_area('IMAGE_EDITOR', image=albedo, mode=mode)
                    harness.main_window.screen = SimpleNamespace(areas=[maximized], is_temporary=False,
                                                                 show_fullscreen=True)
                    harness.context = harness._make_context(harness.main_window, maximized)
                    self.assertEqual(harness.run(), {'CANCELLED'})
                    self.assertIs(maximized.spaces.active.image, albedo)
                    self.assertEqual(maximized.spaces.active.mode, mode)
                    self.assertEqual(harness.drawn, [])
                    self.assertEqual(harness.reports, [({'WARNING'}, EXPECTED_NO_VIEW)])
                    self.assertEqual(harness.prefs.view.render_display_type, display)
                    self.assertFalse(harness.prefs.is_dirty)

    def test_unopenable_view_refuses_cleanly_with_translated_message(self):
        translated = "[translated] " + EXPECTED_NO_VIEW
        with mock.patch.dict(ui_text._pgettext, {"rpt": lambda text, context=None: translated if text == EXPECTED_NO_VIEW else text}):
            for display in ('WINDOW', 'AREA', 'SCREEN', 'NONE'):
                with self.subTest(display=display):
                    harness = _RenderViewHarness(display=display, can_open_window=False, can_open_area=False,
                                                 can_open_screen=False)
                    self.assertEqual(harness.run(), {'CANCELLED'})
                    self.assertEqual(harness.reports, [({'WARNING'}, translated)])
                    self.assertEqual(harness.timers, [])
                    self.assertEqual(harness.drawn, [])
                    self.assertEqual(harness.prefs.view.render_display_type, display)
                    self.assertFalse(harness.prefs.is_dirty)

    def test_timer_timeout_reports_translated_message_and_deleted_scene_stops_quietly(self):
        translated = "[translated] " + EXPECTED_NO_VIEW
        harness = _RenderViewHarness(display='WINDOW')
        # Simulate a window opened between screens that never gets a screen showing Render Result.
        opening = harness.make_window(harness.scene, [], temporary=True, screen=False)
        harness.bpy.ops.render.view_show = lambda _mode='INVOKE_DEFAULT': (
            harness.wm.windows.append(opening) or {'FINISHED'})
        with mock.patch.dict(ui_text._pgettext, {"rpt": lambda text, context=None: translated if text == EXPECTED_NO_VIEW else text}):
            self.assertEqual(harness.run(), {'FINISHED'})
            self.assertEqual(len(harness.timers), 1)
            harness.pump_timers(max_ticks=25)
        self.assertEqual(harness.drawn, [])
        self.assertEqual(harness.timer_reports, [('WARNING', translated)])
        # Deleted scene stops cleanly without reporting.
        gone_reports = []
        studio_ops = SimpleNamespace(report=lambda level, message: gone_reports.append((level, message)))
        with (mock.patch.object(render_region, "bpy", harness.bpy),
              _patch_addon_submodules(studio_library_ops=studio_ops)):
            self.assertIsNone(render_region._draw_when_shown(lambda: None))
        self.assertEqual(gone_reports, [])

    def test_timer_timeout_overrides_prebound_package_attribute(self):
        # Another suite in the same host process (e.g. test_native_studio_library_cards) may already have bound
        # angelo_agent.studio_library_ops as a package attribute; the timeout must still reach the harness reporter.
        import angelo_agent
        translated = "[translated] " + EXPECTED_NO_VIEW
        harness = _RenderViewHarness(display='WINDOW')
        opening = harness.make_window(harness.scene, [], temporary=True, screen=False)
        harness.bpy.ops.render.view_show = lambda _mode='INVOKE_DEFAULT': (
            harness.wm.windows.append(opening) or {'FINISHED'})
        stale_pkg_attr = SimpleNamespace()   # Lacks .report(), mirroring a foreign stand-in bpy module.
        with (mock.patch.object(angelo_agent, "studio_library_ops", stale_pkg_attr, create=True),
              mock.patch.dict(ui_text._pgettext, {"rpt": lambda text, context=None: translated if text == EXPECTED_NO_VIEW else text})):
            self.assertEqual(harness.run(), {'FINISHED'})
            harness.pump_timers(max_ticks=25)
        self.assertEqual(harness.drawn, [])
        self.assertEqual(harness.timer_reports, [('WARNING', translated)])

    def test_preference_is_restored_even_if_view_show_raises(self):
        harness = _RenderViewHarness(display='NONE', is_dirty=False, view_show_error=RuntimeError("boom"))
        self.assertEqual(harness.run(), {'CANCELLED'})
        self.assertEqual(harness.prefs.view.render_display_type, 'NONE')
        self.assertFalse(harness.prefs.is_dirty)
        self.assertEqual(harness.reports, [({'WARNING'}, EXPECTED_NO_VIEW)])


def _load_gui_suite_module():
    """Load ``test_blender_render_region`` under stand-in ``bpy`` without triggering Blender startup side effects."""
    spec = importlib.util.spec_from_file_location(
        "_test_blender_render_region_probe", Path(__file__).resolve().parent / "test_blender_render_region.py")
    module = importlib.util.module_from_spec(spec)
    stubs = {**MODULES, "qa_boot": SimpleNamespace(), "qa_input": SimpleNamespace(),
             "render_region_scenes": SimpleNamespace(), "qa_hit": SimpleNamespace()}
    with mock.patch.dict(sys.modules, stubs):
        spec.loader.exec_module(module)
    return module


class _FakeX11:
    """Stand-in libX11 modelling recursive ``XQueryTree``, typed ``XGetWindowProperty``, and iconify/lower calls."""

    def __init__(self, root, tree, titles, attrs, props):
        self.root = root
        self.tree = tree
        self.titles = titles
        self.attrs = attrs
        self.props = props
        self.atoms = {
            b"_NET_SUPPORTING_WM_CHECK": 101, b"WM_STATE": 102, b"_NET_WM_STATE": 103,
            b"_NET_WM_STATE_HIDDEN": 104, b"_NET_WM_NAME": 105, b"UTF8_STRING": 106, b"_NET_WM_PID": 107,
        }
        self.prop_requests = []
        self.open_display_calls = 0
        self.iconified = []
        self.lowered = []
        self._allocs = {}

    def _keep(self, buf):
        addr = ctypes.addressof(buf)
        self._allocs[addr] = buf
        return addr

    def XOpenDisplay(self, _name):
        self.open_display_calls += 1
        return 0x1

    def XCloseDisplay(self, _dpy):
        return 0

    def XFree(self, ptr):
        addr = ptr.value if isinstance(ptr, ctypes.c_void_p) else ctypes.cast(ptr, ctypes.c_void_p).value
        self._allocs.pop(addr, None)
        return 0

    def XDefaultRootWindow(self, _dpy):
        return self.root

    def XDefaultScreen(self, _dpy):
        return 0

    def XInternAtom(self, _dpy, name, _only_if_exists):
        return self.atoms.get(name, 0)

    def XQueryTree(self, _dpy, parent, r_p, p_p, ch_p, n_p):
        children = self.tree.get(parent, [])
        r_p._obj.value = self.root
        p_p._obj.value = 0
        n_p._obj.value = len(children)
        if children:
            arr = (ctypes.c_ulong * len(children))(*children)
            self._keep(arr)
            ptr = ctypes.cast(arr, ctypes.POINTER(ctypes.c_ulong))
        else:
            ptr = ctypes.POINTER(ctypes.c_ulong)()
        ctypes.memmove(ctypes.addressof(ch_p._obj), ctypes.byref(ptr), ctypes.sizeof(ptr))
        return 1

    def XFetchName(self, _dpy, xwin, name_p):
        title = self.titles.get(xwin)
        if not title:
            name_p._obj.value = None
            return 0
        buf = ctypes.create_string_buffer(title.encode("utf-8"))
        name_p._obj.value = self._keep(buf)
        return 1

    def XGetWindowAttributes(self, _dpy, xwin, wa_p):
        info = self.attrs.get(xwin)
        if info is None:
            return 0
        wa_p._obj.width = info.get("width", 640)
        wa_p._obj.height = info.get("height", 360)
        wa_p._obj.map_state = info.get("map_state", 2)
        return 1

    def XGetWindowProperty(self, _dpy, xwin, atom, _offset, _length, _delete, req_type,
                           t_p, f_p, n_p, b_p, prop_p):
        self.prop_requests.append((xwin, atom, req_type))
        entry = self.props.get((xwin, atom))
        if entry is None:
            t_p._obj.value = 0
            f_p._obj.value = 0
            n_p._obj.value = 0
            b_p._obj.value = 0
            prop_p._obj.value = None
            return 0
        actual_type, fmt, values = entry
        t_p._obj.value = actual_type
        f_p._obj.value = fmt
        b_p._obj.value = 0
        if req_type != 0 and req_type != actual_type:
            n_p._obj.value = 0
            prop_p._obj.value = None
            return 0
        arr = (ctypes.c_ulong * len(values))(*values)
        n_p._obj.value = len(values)
        prop_p._obj.value = self._keep(arr)
        return 0

    def XIconifyWindow(self, _dpy, xwin, screen):
        self.iconified.append((xwin, screen))
        return 1

    def XLowerWindow(self, _dpy, xwin):
        self.lowered.append(xwin)
        for children in self.tree.values():
            if xwin in children:
                children.remove(xwin)
                children.insert(0, xwin)
                break
        return 1

    def XSync(self, _dpy, _discard):
        return 0


class NativeWindowProbeTests(unittest.TestCase):
    def test_no_probe_platforms_explicitly_skip_only_native_window_checks(self):
        gui = _load_gui_suite_module()
        for platform, env_patch, backend in (("win32", {}, "DEFAULT"), ("linux", {"DISPLAY": ""}, "X11"),
                                             ("linux", {"DISPLAY": ":0"}, "WAYLAND"),
                                             ("linux", {"DISPLAY": ":0"}, "NONE")):
            with self.subTest(platform=platform, backend=backend):
                pid = os.getpid()
                root, foreign_render = 1, 20
                fake_x11 = _FakeX11(
                    root, {root: [foreign_render]}, {foreign_render: "Render"},
                    {foreign_render: {"map_state": 2}},
                    {(foreign_render, 107): (gui._XA_CARDINAL, 32, [pid + 999])})
                x11_lib_calls = []

                def _fake_x11_lib():
                    x11_lib_calls.append(1)
                    return fake_x11 if env_patch.get("DISPLAY") else None

                with (mock.patch.object(gui.sys, "platform", platform),
                      mock.patch.dict(os.environ, env_patch),
                      mock.patch.dict(sys.modules, {"_bpy": SimpleNamespace(_ghost_backend=lambda: backend)}),
                      mock.patch.object(gui, "_x11_lib", _fake_x11_lib)):
                    win_state = gui.native_render_window_state()
                    hide_info = gui.hide_render_window_natively()
                self.assertFalse(win_state["probed"])
                self.assertIsNone(win_state["visible_and_raised"])
                self.assertTrue(win_state.get("reason"))
                self.assertFalse(hide_info["probed"])
                self.assertFalse(hide_info["hidden_requested"])
                self.assertTrue(hide_info.get("reason"))
                if backend == "WAYLAND":
                    self.assertEqual(win_state.get("ghost_backend"), "WAYLAND")
                    self.assertEqual(hide_info.get("ghost_backend"), "WAYLAND")
                    self.assertIn("wayland", win_state["reason"].lower())
                    self.assertIn("wayland", hide_info["reason"].lower())
                    self.assertEqual(x11_lib_calls, [])
                    self.assertEqual(fake_x11.open_display_calls, 0)
                    self.assertEqual(fake_x11.iconified, [])
                    self.assertEqual(fake_x11.lowered, [])
                checks_dict = {"keep_ui_rebinds_open_render_window_to_scene_b": True}
                skipped_dict = {}
                for check_name, probe in (
                        ("keep_ui_render_window_visible_before_input", win_state),
                        ("keep_ui_render_window_hidden_before_invoke", hide_info),
                        ("keep_ui_hidden_render_window_restored_before_input", hide_info)):
                    self.assertEqual(
                        gui.record_native_window_check(checks_dict, skipped_dict, check_name, probe, False),
                        "skipped")
                    self.assertNotIn(check_name, checks_dict)
                    self.assertEqual(skipped_dict[check_name], probe["reason"])
                self.assertTrue(checks_dict["keep_ui_rebinds_open_render_window_to_scene_b"])
        # When a probe IS present, failures are recorded in checks and never silently skipped.
        checks_dict, skipped_dict = {}, {}
        self.assertEqual(
            gui.record_native_window_check(
                checks_dict, skipped_dict, "keep_ui_render_window_hidden_before_invoke",
                {"probed": True, "found": True}, False),
            "checked")
        self.assertIs(checks_dict["keep_ui_render_window_hidden_before_invoke"], False)
        self.assertEqual(skipped_dict, {})

    def test_x11_probe_traverses_reparenting_wm_and_queries_ewmh_with_xa_window(self):
        gui = _load_gui_suite_module()
        pid = os.getpid()
        root, wm_win, other_win, main_frame, main_client, render_frame, render_client = (
            1, 10, 20, 30, 31, 40, 41)
        tree = {
            root: [wm_win, main_frame, render_frame, other_win],
            main_frame: [main_client],
            render_frame: [render_client],
        }
        titles = {other_win: "Desktop Panel", main_client: "Angelo", render_client: "Render"}
        attrs = {
            main_frame: {"map_state": 2}, main_client: {"map_state": 2, "width": 1280, "height": 720},
            render_frame: {"map_state": 2}, render_client: {"map_state": 2, "width": 640, "height": 360},
            other_win: {"map_state": 2},
        }
        props = {
            (root, 101): (gui._XA_WINDOW, 32, [wm_win]),
            (wm_win, 101): (gui._XA_WINDOW, 32, [wm_win]),
            (main_client, 102): (102, 32, [1]),
            (render_client, 102): (102, 32, [1]),
            (main_client, 107): (gui._XA_CARDINAL, 32, [pid]),
            (render_client, 107): (gui._XA_CARDINAL, 32, [pid]),
            (other_win, 107): (gui._XA_CARDINAL, 32, [pid + 999]),
        }
        fake_x11 = _FakeX11(root, tree, titles, attrs, props)
        with (mock.patch.object(gui.sys, "platform", "linux"),
              mock.patch.dict(sys.modules, {"_bpy": SimpleNamespace(_ghost_backend=lambda: "X11")}),
              mock.patch.object(gui, "_x11_lib", lambda: fake_x11)):
            before = gui.native_render_window_state()
            self.assertTrue(before["probed"])
            self.assertTrue(before["found"])
            self.assertTrue(before["has_wm"])
            self.assertEqual(before["raw_xid"], render_client)
            self.assertTrue(before["visible_and_raised"])
            # _NET_SUPPORTING_WM_CHECK (atom 101) must be queried with XA_WINDOW (33), never atom 101 itself.
            ewmh_req_types = {req_type for _xwin, atom, req_type in fake_x11.prop_requests if atom == 101}
            self.assertEqual(ewmh_req_types, {gui._XA_WINDOW})
            # Under EWMH WM, hide_render_window_natively iconifies the reparented client window XID.
            hide_info = gui.hide_render_window_natively(target_xid=render_client)
            self.assertTrue(hide_info["probed"])
            self.assertTrue(hide_info["hidden_requested"])
            self.assertEqual(hide_info["action"], "iconify")
            self.assertEqual(fake_x11.iconified, [(render_client, 0)])
            self.assertEqual(fake_x11.lowered, [])
            # Once the WM marks the client iconic/unmapped, native_render_window_state observes hidden.
            props[(render_client, 102)] = (102, 32, [3])
            attrs[render_client]["map_state"] = 0
            hidden = gui.native_render_window_state(target_xid=render_client)
            self.assertTrue(hidden["found"])
            self.assertTrue(hidden["iconic"])
            self.assertFalse(hidden["visible_and_raised"])

    def test_x11_probe_bare_xvfb_uses_root_level_windows_and_observes_lower_and_restore(self):
        gui = _load_gui_suite_module()
        pid = os.getpid()
        root, main_win, render_win, other_win = 1, 31, 41, 51
        tree = {root: [main_win, render_win, other_win]}
        titles = {main_win: "Angelo", render_win: "Render", other_win: "Foreign Panel"}
        attrs = {
            main_win: {"map_state": 2, "width": 1280, "height": 720},
            render_win: {"map_state": 2, "width": 640, "height": 360},
            other_win: {"map_state": 2, "width": 400, "height": 40},
        }
        props = {
            (main_win, 107): (gui._XA_CARDINAL, 32, [pid]),
            (render_win, 107): (gui._XA_CARDINAL, 32, [pid]),
            (other_win, 107): (gui._XA_CARDINAL, 32, [pid + 999]),
        }
        fake_x11 = _FakeX11(root, tree, titles, attrs, props)
        with (mock.patch.object(gui.sys, "platform", "linux"),
              mock.patch.dict(sys.modules, {"_bpy": SimpleNamespace(_ghost_backend=lambda: "X11")}),
              mock.patch.object(gui, "_x11_lib", lambda: fake_x11)):
            before = gui.native_render_window_state()
            self.assertTrue(before["probed"])
            self.assertTrue(before["found"])
            self.assertFalse(before["has_wm"])
            self.assertEqual(before["raw_xid"], render_win)
            self.assertEqual(before["top_xid"], before["xid"])
            self.assertTrue(before["raised"])
            self.assertTrue(before["visible_and_raised"])
            hide_bare = gui.hide_render_window_natively(target_xid=render_win)
            self.assertTrue(hide_bare["probed"])
            self.assertTrue(hide_bare["hidden_requested"])
            self.assertFalse(hide_bare["has_wm"])
            self.assertEqual(hide_bare["action"], "lower")
            self.assertEqual(fake_x11.lowered, [render_win])
            self.assertEqual(fake_x11.iconified, [])
            self.assertEqual(tree[root], [render_win, main_win, other_win])
            lowered_state = gui.native_render_window_state(target_xid=render_win)
            self.assertTrue(lowered_state["found"])
            self.assertTrue(lowered_state["viewable"])
            self.assertFalse(lowered_state["iconic"])
            self.assertFalse(lowered_state["raised"])
            self.assertFalse(lowered_state["visible_and_raised"])
            tree[root].remove(render_win)
            tree[root].append(render_win)
            restored_state = gui.native_render_window_state(target_xid=render_win)
            self.assertTrue(restored_state["found"])
            self.assertTrue(restored_state["raised"])
            self.assertTrue(restored_state["visible_and_raised"])

    def test_x11_probe_requires_pid_ownership_for_new_and_cached_window_ids(self):
        gui = _load_gui_suite_module()
        pid = os.getpid()
        root, own_main, foreign_render, no_pid_render, own_render = 1, 10, 20, 30, 40
        cases = (
            ("own_main_plus_foreign_and_nopid_render",
             {root: [own_main, foreign_render, no_pid_render]},
             {own_main: "Angelo", foreign_render: "Render", no_pid_render: "Render"},
             {(own_main, 107): (gui._XA_CARDINAL, 32, [pid]),
              (foreign_render, 107): (gui._XA_CARDINAL, 32, [pid + 999])}),
            ("no_own_windows_only_foreign_render",
             {root: [foreign_render, no_pid_render]},
             {foreign_render: "Render", no_pid_render: "Render"},
             {(foreign_render, 107): (gui._XA_CARDINAL, 32, [pid + 999])}),
        )
        for label, tree, titles, props in cases:
            with self.subTest(case=label):
                attrs = {xid: {"map_state": 2} for xid in tree[root]}
                fake_x11 = _FakeX11(root, {k: list(v) for k, v in tree.items()}, titles, attrs, dict(props))
                with (mock.patch.object(gui.sys, "platform", "linux"),
                      mock.patch.dict(sys.modules, {"_bpy": SimpleNamespace(_ghost_backend=lambda: "X11")}),
                      mock.patch.object(gui, "_x11_lib", lambda: fake_x11)):
                    st_new = gui.native_render_window_state()
                    hi_new = gui.hide_render_window_natively()
                    self.assertTrue(st_new["probed"])
                    self.assertFalse(st_new["found"])
                    self.assertFalse(st_new["visible_and_raised"])
                    self.assertTrue(hi_new["probed"])
                    self.assertFalse(hi_new["hidden_requested"])
                    for bad_xid in (foreign_render, no_pid_render):
                        st_cached = gui.native_render_window_state(target_xid=bad_xid)
                        hi_cached = gui.hide_render_window_natively(target_xid=bad_xid)
                        self.assertTrue(st_cached["probed"])
                        self.assertFalse(st_cached["found"])
                        self.assertFalse(st_cached["visible_and_raised"])
                        self.assertTrue(hi_cached["probed"])
                        self.assertFalse(hi_cached["hidden_requested"])
                self.assertEqual(fake_x11.iconified, [])
                self.assertEqual(fake_x11.lowered, [])
        # A cached XID owned by our PID still matches (even if its title changed), while a foreign XID is rejected.
        own_tree = {root: [own_main, own_render, foreign_render]}
        own_titles = {own_main: "Angelo", own_render: "Render (Slot 2)", foreign_render: "Render"}
        own_attrs = {xid: {"map_state": 2} for xid in own_tree[root]}
        own_props = {
            (own_main, 107): (gui._XA_CARDINAL, 32, [pid]),
            (own_render, 107): (gui._XA_CARDINAL, 32, [pid]),
            (foreign_render, 107): (gui._XA_CARDINAL, 32, [pid + 999]),
        }
        fake_x11 = _FakeX11(root, own_tree, own_titles, own_attrs, own_props)
        with (mock.patch.object(gui.sys, "platform", "linux"),
              mock.patch.dict(sys.modules, {"_bpy": SimpleNamespace(_ghost_backend=lambda: "X11")}),
              mock.patch.object(gui, "_x11_lib", lambda: fake_x11)):
            st_own = gui.native_render_window_state(target_xid=own_render)
            hi_own = gui.hide_render_window_natively(target_xid=own_render)
            self.assertTrue(st_own["found"])
            self.assertEqual(st_own["raw_xid"], own_render)
            self.assertTrue(hi_own["hidden_requested"])
            self.assertEqual(fake_x11.lowered, [own_render])


if __name__ == "__main__":
    unittest.main()
