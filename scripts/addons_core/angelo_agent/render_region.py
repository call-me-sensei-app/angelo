# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Render a region over the last render (1.0.8). Contract: doc/angelo/render_region.rst.

The native side (``render.render(region_over_last=True)``, RE_angelo_region.hh) renders a region into the render the
Image Editor shows and keeps every pass outside it (compositing runs on the whole frame); ``render.region_revert``
swaps the region's previous pixels back and forth; ``RenderSettings.angelo_region_render`` says which the region
shows. This module is the person's way in:

* ``angelo.render_region``: the chat bar's + menu, the Render menu, the render window's pill and F3. It finds where the
  last render shows (the render window, else a 3D view looking through the camera; it opens the render window when
  neither shows), then lets the person drag the region there (``render_region_draw``) and renders it.
* ``angelo.render_region_again``: the last drawn region again (the scene keeps it as ``angelo_render_region``).
* ``angelo.render_region_revert``: Revert / Show region render, wherever the person is.
* After a region render the person started, a card in the render window says what happened and offers Revert,
  Render again and a new region (``render_region_card``).

Fractions are Blender's render-region convention throughout: (left, bottom, right, top) of the frame, 0 to 1.
Limits: Blender's Python Window API exposes no minimized state, so if the chosen Render Result window is minimized, the tool attaches to it; for a viewer that remains minimized, restore the window to use it.
If separate-window creation fails and AREA fallback picks a non-image area that previously held an inactive Image Editor with a reference image, Blender reactivates that stored Image Editor and assigns Render Result over the reference.
"""

from contextlib import contextmanager

import bpy
from bpy.app.handlers import persistent
from bpy.types import Operator

from . import live_target, live_windows
from .ui_text import iface_, n_, rpt_

TITLE = n_("Render region")
WHY = n_("Re-render one part of the last render; its passes stay exactly as they were outside it")
MENU_LABEL = n_("Render Region Over Last Render")
NO_VIEW = n_("Open an Image Editor to show the image in")
REGION_KEY = "angelo_render_region"   # The scene's last drawn region (saved: a reopened file renders it again).
MIN_PIXELS = 4                        # The smallest region side Angelo renders, in pixels of the frame.
STATES = ("NONE", "APPLIED", "REVERTED")
BLENDER_ERROR = "Error: "             # The prefix of an operator's RuntimeError (Blender's own reason follows).
_started = {"by_person": False}       # A region render the person started here: its end shows the card.
_waiting = {"tries": 0}               # Ticks spent waiting for the render window to show (``_draw_when_shown``).


# -- fractions --------------------------------------------------------------------------------------------------------
def fractions(a, b):
    """The region between two points given as frame fractions (x, y), clamped to the frame:
    (left, bottom, right, top)."""
    def clamp(value):
        return min(1.0, max(0.0, float(value)))
    (ax, ay), (bx, by) = a, b
    return (clamp(min(ax, bx)), clamp(min(ay, by)), clamp(max(ax, bx)), clamp(max(ay, by)))


def frame_point(point, frame_min, frame_max):
    """A region pixel as a fraction of the frame drawn between ``frame_min`` and ``frame_max`` (region pixels)."""
    width, height = frame_max[0] - frame_min[0], frame_max[1] - frame_min[1]
    if width <= 0 or height <= 0:
        return None
    return (point[0] - frame_min[0]) / width, (point[1] - frame_min[1]) / height


def large_enough(region, width, height):
    """Whether ``region`` (fractions) covers at least MIN_PIXELS on each side of a ``width`` x ``height`` frame."""
    left, bottom, right, top = region
    return (right - left) * width >= MIN_PIXELS and (top - bottom) * height >= MIN_PIXELS


def frame_size(scene):
    """The frame's size in pixels as the next render makes it (percentage included, never cropped)."""
    render = scene.render
    return (max(1, int(render.resolution_x * render.resolution_percentage / 100)),
            max(1, int(render.resolution_y * render.resolution_percentage / 100)))


def stored(scene):
    """The scene's last drawn region, or None."""
    value = scene.get(REGION_KEY) if scene is not None else None
    try:
        region = tuple(float(v) for v in value)
    except (TypeError, ValueError):
        return None
    return region if len(region) == 4 and region[2] > region[0] and region[3] > region[1] else None


# -- where the last render shows --------------------------------------------------------------------------------------
def shows_render(area):
    space = area.spaces.active if area.type == 'IMAGE_EDITOR' else None
    image = getattr(space, "image", None)
    return image is not None and image.type == 'RENDER_RESULT'


def through_camera(area, scene):
    space = area.spaces.active if area.type == 'VIEW_3D' else None
    view = getattr(space, "region_3d", None)
    return view is not None and view.view_perspective == 'CAMERA' and scene.camera is not None


def _is_visible_window(window):
    return window is not None and not getattr(window, "minimized", False)


def target(context):
    """``(window, area)`` to draw the region in: the context's own when it shows the render or the camera's view,
    else a visible render window, else a visible 3D view through the camera; None when nothing shows either."""
    scene = context.scene
    if (context.area is not None and _is_visible_window(context.window)
            and (shows_render(context.area) or through_camera(context.area, scene))):
        return context.window, context.area
    return scene_target(scene, context.window_manager, preferred=context.window)


def scene_target(scene, window_manager, *, preferred=None):
    """``(window, area)`` among visible windows showing ``scene``: one showing the render, else a 3D view through the
    camera; None when none does. Never the context's window, which a timer sets to the first one."""
    pairs = [(window, area) for window, area in live_windows.window_areas(window_manager)
             if window.scene == scene and _is_visible_window(window)]
    if preferred is not None:
        pairs.sort(key=lambda pair: pair[0] != preferred)
    found = next(((window, area) for window, area in pairs if shows_render(area)), None)
    return found or next(((window, area) for window, area in pairs if through_camera(area, scene)), None)


def last_render_size(scene):
    """The size of the scene's last render, or None (no render yet). ``Image.size`` reads 0 x 0 for the Render
    Result (it has no image user), so the render itself is asked (``RenderSettings.angelo_last_render_size``)."""
    width, height = tuple(getattr(scene.render, "angelo_last_render_size", (0, 0)))
    return (width, height) if width and height else None


def state(scene):
    """NONE, APPLIED or REVERTED: what the region of the scene's last region render shows."""
    return getattr(scene.render, "angelo_region_render", "NONE") if scene is not None else "NONE"


def blender_reason(error):
    """Blender's own reason from an operator's RuntimeError, as its report said it."""
    return " ".join(str(error).split()).removeprefix(BLENDER_ERROR)


# -- starting -----------------------------------------------------------------------------------------------------
def start_render(window, area, scene, region, by_person=True):
    """Render ``region`` (fractions) over the last render, from ``window``. Returns Blender's result set; raises
    RuntimeError with Blender's own reason when it refuses (no last render, a size change, a running render)."""
    scene[REGION_KEY] = list(region)
    _started["by_person"] = by_person
    with bpy.context.temp_override(window=window, area=area):
        return bpy.ops.render.render('INVOKE_DEFAULT', region_over_last=True, region=region)


def _draw_in(window, area):
    region = next((r for r in area.regions if r.type == 'WINDOW'), None)
    with bpy.context.temp_override(window=window, area=area, region=region):
        return bpy.ops.angelo.render_region_draw('INVOKE_DEFAULT')


def _render_target(scene, window_manager):
    return next(((window, area) for window, area in live_windows.window_areas(window_manager)
                 if window.scene == scene and _is_visible_window(window) and shows_render(area)), None)


def _render_result_image():
    return next((img for img in getattr(bpy.data, "images", ()) if getattr(img, "type", None) == 'RENDER_RESULT'), None)


@contextmanager
def _render_display(context, display):
    """Temporarily use ``display`` for ``render.view_show``, restoring the preference and dirty flag."""
    prefs = getattr(context, "preferences", None) or getattr(bpy.context, "preferences", None)
    view = getattr(prefs, "view", None)
    if view is None or display is None or getattr(view, "render_display_type", None) == display:
        yield
        return
    saved, dirty = view.render_display_type, getattr(prefs, "is_dirty", None)
    props = getattr(getattr(prefs, "bl_rna", None), "properties", None)
    dirty_prop = props.get("is_dirty") if props is not None else None
    restore_dirty = dirty is not None and (dirty_prop is None or not dirty_prop.is_readonly)
    view.render_display_type = display
    try:
        yield
    finally:
        view.render_display_type = saved
        if restore_dirty:
            prefs.is_dirty = dirty


def _invoking_window(context, scene):
    w = context.window
    return w if w is not None and w.screen is not None and not getattr(w.screen, "is_temporary", False) and w.scene == scene else None


def _host_window(context, scene):
    """Non-temporary ``(window, area)`` on ``scene`` for ``render.view_show`` (a temp window only lowers itself)."""
    invoking = _invoking_window(context, scene)
    if invoking is not None:
        return invoking, context.area
    normal = [w for w in live_windows.windows(context.window_manager, temporary=False) if w.scene == scene]
    return (normal[0], None) if normal else (None, None)


def _invoke_view_show(context, host_window, host_area, display):
    override = {"window": host_window}
    if host_area is not None:
        override["area"] = host_area
        region = next((r for r in getattr(host_area, "regions", ()) if r.type == 'WINDOW'), None)
        if region is not None:
            override["region"] = region
    with _render_display(context, display):
        try:
            with bpy.context.temp_override(**override):
                return bpy.ops.render.view_show('INVOKE_DEFAULT')
        except RuntimeError:
            return {'CANCELLED'}


def _is_empty_image_editor(area):
    space = area.spaces.active if area.type == 'IMAGE_EDITOR' else None
    return space is not None and getattr(space, "mode", 'VIEW') == 'VIEW' and getattr(space, "image", None) is None


def _is_dedicated_temp_viewer(window):
    """Visible temporary single-area View Image Editor that is empty or showing Render Result."""
    if not _is_visible_window(window) or window.screen is None or not getattr(window.screen, "is_temporary", False):
        return False
    areas = live_windows.areas(window)
    space = areas[0].spaces.active if len(areas) == 1 and areas[0].type == 'IMAGE_EDITOR' else None
    image = getattr(space, "image", None)
    return space is not None and getattr(space, "mode", 'VIEW') == 'VIEW' and (
        image is None or getattr(image, "type", None) == 'RENDER_RESULT')


def _area_display_is_safe(window):
    """Whether ``AREA`` avoids overwriting an occupied Image Editor (``render_view.cc:249``)."""
    return any(_is_empty_image_editor(a) or (a.type != 'IMAGE_EDITOR' and getattr(a, "width", 0) > 30
               and getattr(a, "height", 0) > 30) for a in live_windows.areas(window))


def _raise_render_target(context, scene, target_window):
    host_window, host_area = _host_window(context, scene)
    if host_window is not None and host_window != target_window and not any(
            shows_render(a) for a in live_windows.areas(host_window)):
        _invoke_view_show(context, host_window, host_area, None)


def _sync_view_layer(window, context, scene):
    view_layer = getattr(context, "view_layer", None) or getattr(_host_window(context, scene)[0], "view_layer", None)
    if view_layer is None or window.scene != scene:
        return
    layers = getattr(scene, "view_layers", None)
    target_layer = layers.get(view_layer.name) if hasattr(layers, "get") else view_layer
    if target_layer is not None:
        try:
            window.view_layer = target_layer
        except (AttributeError, RuntimeError):
            pass


def _show_in_editor(window, area, image):
    space = area.spaces.active if area.type == 'IMAGE_EDITOR' else None
    if space is None or image is None:
        return False
    try:
        with bpy.context.temp_override(window=window, area=area):
            space.image = image
    except (AttributeError, RuntimeError):
        return False
    if hasattr(area, "tag_redraw"):
        area.tag_redraw()
    return shows_render(area)


def _reuse_invoking_empty_editor(context, scene):
    window = _invoking_window(context, scene)
    image = _render_result_image() if window is not None else None
    if image is None:
        return None
    empty = sorted((a for a in live_windows.areas(window) if _is_empty_image_editor(a)),
                   key=lambda a: getattr(a, "width", 0) * getattr(a, "height", 0), reverse=True)
    return "reused" if any(_show_in_editor(window, a, image) for a in empty) else None


def _reuse_safe_viewer(context, scene):
    """Reuse only an empty View editor in the invoking window or a visible empty/Render Result temp viewer."""
    if _reuse_invoking_empty_editor(context, scene) == "reused":
        return "reused"
    image = _render_result_image()
    if image is None:
        return None
    viewers = [w for w in live_windows.windows(context.window_manager) if _is_dedicated_temp_viewer(w)]
    for window in viewers:
        if window.scene == scene and _show_in_editor(window, live_windows.areas(window)[0], image):
            _sync_view_layer(window, context, scene)
            return "reused"
    for window in viewers:   # Stock render.view_show raises an existing temp Image Editor even for another scene.
        if window.scene == scene or getattr(window, "parent", None) is not None:
            continue
        try:
            window.scene = scene
        except (AttributeError, RuntimeError):
            continue
        _sync_view_layer(window, context, scene)
        if _show_in_editor(window, live_windows.areas(window)[0], image):
            return "opened"
    return None


def _open_render_view(context, scene):
    """Open or reuse a visible view showing ``scene``'s Render Result, whatever ``render_display_type`` is set to."""
    wm = context.window_manager
    prefs = getattr(context, "preferences", None) or getattr(bpy.context, "preferences", None)
    current = getattr(getattr(prefs, "view", None), "render_display_type", None)
    if current == 'NONE' and _reuse_invoking_empty_editor(context, scene) == "reused":
        return "reused"
    host_window, host_area = _host_window(context, scene)
    if host_window is not None:
        order = ('AREA',) if current == 'AREA' else ('SCREEN', 'AREA') if current == 'SCREEN' else ('WINDOW', 'AREA')
        wid = lambda w: w.session_uid if hasattr(w, "session_uid") else id(w)
        area_safe = _area_display_is_safe(host_window)
        fullscreen = getattr(getattr(host_window, "screen", None), "show_fullscreen", False)
        tried = False
        for display in order:
            if (display == 'AREA' or (display == 'SCREEN' and fullscreen)) and not area_safe:
                if tried:
                    continue
                display = 'NONE'
            tried = True
            before = {wid(w) for w in live_windows.every_window(wm)}
            result = _invoke_view_show(context, host_window, host_area, display)
            if _render_target(scene, wm) is not None:
                return "opened"
            if 'FINISHED' in result and any(wid(w) not in before and live_windows.screenless(w)
                                            for w in live_windows.every_window(wm)):
                return "opened"
            if 'PASS_THROUGH' in result:
                break
    return _reuse_safe_viewer(context, scene)


def _report_missing_view():
    from . import studio_library_ops
    try:
        studio_library_ops.report('WARNING', rpt_(NO_VIEW))
    except (AttributeError, RuntimeError):
        pass


class ANGELO_OT_render_region(Operator):
    bl_idname = "angelo.render_region"
    bl_label = "Render Region Over Last Render"
    bl_description = ("Drag over the last render (or the camera's view) to re-render only that part; its passes "
                      "stay exactly as they were outside it, and compositing runs again on the whole frame")

    def execute(self, context):
        from . import render_region_card
        scene = context.scene
        if last_render_size(scene) is None:
            render_region_card.show(render_region_card.NO_RENDER_PHASE, scene)   # Its scene, whoever ran it.
            return {'CANCELLED'}
        found = target(context)
        if found is not None and shows_render(found[1]) and found[0] != context.window:
            _raise_render_target(context, scene, found[0])
        if found is None:   # Open or reuse a render view, then draw there once it shows.
            opened = _open_render_view(context, scene)
            if opened is None:
                self.report({'WARNING'}, rpt_(NO_VIEW))
                return {'CANCELLED'}
            if opened == "reused":
                reused = _render_target(scene, context.window_manager)
                if reused is not None:
                    _draw_in(*reused)
                    return {'FINISHED'}
            _waiting["tries"] = 0
            held = live_target.scene_ref(scene)   # By identity: the timer runs later, after it may have gone.
            bpy.app.timers.register(lambda: _draw_when_shown(held), first_interval=0.1)
            return {'FINISHED'}
        _draw_in(*found)
        return {'FINISHED'}

    def invoke(self, context, event):
        return self.execute(context)


def _draw_when_shown(held):
    """A timer: draw in the render window of the held scene once one shows it (in any window: the timer's context is
    the first window, which may show another scene)."""
    scene = held()
    if scene is None:
        _waiting["tries"] = 0
        return None
    found = scene_target(scene, bpy.context.window_manager)
    if found is not None and shows_render(found[1]):
        _waiting["tries"] = 0
        _draw_in(*found)
        return None
    _waiting["tries"] += 1
    if _waiting["tries"] > 20:   # Two seconds: the render window never showed.
        _waiting["tries"] = 0
        _report_missing_view()
        return None
    return 0.1


class ANGELO_OT_render_region_again(Operator):
    bl_idname = "angelo.render_region_again"
    bl_label = "Render Region Again"
    bl_description = "Render the last drawn region over the last render again"

    @classmethod
    def poll(cls, context):
        return stored(context.scene) is not None

    def execute(self, context):
        found = target(context) or (context.window, context.area)
        try:
            start_render(found[0], found[1], context.scene, stored(context.scene))
        except RuntimeError as error:
            self.report({'ERROR'}, blender_reason(error))
            return {'CANCELLED'}
        return {'FINISHED'}


class ANGELO_OT_render_region_revert(Operator):
    bl_idname = "angelo.render_region_revert"
    bl_label = "Revert Region Render"
    bl_description = ("Show the last render's pixels in the region rendered over it again, or the region render "
                      "again")

    @classmethod
    def poll(cls, context):
        return state(context.scene) in {"APPLIED", "REVERTED"}

    def execute(self, context):
        try:
            bpy.ops.render.region_revert()
        except RuntimeError as error:
            self.report({'ERROR'}, blender_reason(error))
            return {'CANCELLED'}
        for _window, area in live_windows.window_areas(context.window_manager):
            if shows_render(area):
                area.tag_redraw()
        return {'FINISHED'}


def render_menu(self, context):
    layout = self.layout
    layout.separator()
    layout.operator("angelo.render_region", text=iface_(MENU_LABEL), translate=False, icon='SELECT_SET')


# -- after a render ---------------------------------------------------------------------------------------------------
@persistent
def _render_ended(scene, _depsgraph=None):
    """The person's region render ended: show its card (after this handler; a card never opens inside one)."""
    if not _started["by_person"]:
        return
    _started["by_person"] = False
    if scene is None:
        return
    held = live_target.scene_ref(scene)   # The rendered scene by identity: renamed or deleted before the timer.

    def show():
        from . import render_region_card
        live = held()
        if live is not None:   # The card is about this scene, never the timer's first window's (card_scene).
            render_region_card.show(render_region_card.phase_for(state(live)), live)
        return None
    bpy.app.timers.register(show, first_interval=0.05)


CLASSES = (ANGELO_OT_render_region, ANGELO_OT_render_region_again, ANGELO_OT_render_region_revert)


def register():
    from . import chat_destinations, render_region_card, render_region_draw, render_region_pills
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    render_region_draw.register()
    render_region_card.register()
    render_region_pills.register()
    bpy.types.TOPBAR_MT_render.append(render_menu)
    for handlers in (bpy.app.handlers.render_complete, bpy.app.handlers.render_cancel):
        if _render_ended not in handlers:
            handlers.append(_render_ended)
    chat_destinations.register(chat_destinations.Feature(   # The chat bar's + menu: Angelo's main navigation.
        "render_region", TITLE, WHY, glyph="region", order=23, section=chat_destinations.CREATE,
        operator="angelo.render_region", owner="render_region", opens=("tool", "window", "card")))


def unregister():
    from . import chat_destinations, render_region_card, render_region_draw, render_region_pills
    chat_destinations.unregister("render_region")
    for handlers in (bpy.app.handlers.render_complete, bpy.app.handlers.render_cancel):
        if _render_ended in handlers:
            handlers.remove(_render_ended)
    bpy.types.TOPBAR_MT_render.remove(render_menu)
    render_region_pills.unregister()
    render_region_card.unregister()
    render_region_draw.unregister()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)

