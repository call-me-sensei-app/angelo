# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rig from Markers' marker modal (doc/angelo/rigging.rst, "Rig from Markers"): the landmarks found on the character,
shown as markers joined like a stick figure over the 3D view, for the person to check before the rig is built. Its
texts, labels and session are ``rig_auto_session``'s.

* Opens on the active mesh in the front orthographic view, framed whole whatever the view's shape (the view is
  restored after). Every marker the rig needs is shown (``rig_auto_review.complete``). Hollow markers are guessed (not
  found) or to check: ``rig_auto_review.doubtful`` finds them out of proportion, or they are stored markers neither
  found here nor placed by the person (an agent's, or from before the mesh changed; ``rig_auto.placed_by_person``
  reads the C ledger no script can write). The person's own earlier markers come back solid.
* Drag a marker to move it in the view's plane at its own depth; markers on one spot take turns on repeated presses
  (``rig_auto_review.cycle``). Orbit, pan, zoom and the numpad views work as always. **M** mirrors left and right;
  **R** finds them on the mesh again; **Enter** builds; **Esc** or right click leaves with nothing changed. Keys count
  only with the pointer over the view, and Enter only after the person's own pointer moved or pressed there (a key
  typed for the chat never builds); with hollow markers never moved, the first Enter warns and the second builds.
* Each hand shows its thumb, index, ring and little fingertips beside its middle fingertip; an unset one is a small
  ring that follows the hand and is never stored, and **F** frames the hand nearer the pointer (``rig_auto_hands``).
* An agent never opens it (``rig_auto.agent_acting``): the agent proposes markers, the person opens and builds.
* The modal never selects, moves or edits anything until Enter; then "Building the rig…" is drawn, the markers are
  stored, the ones the person moved recorded as theirs, and ``rig_auto.build`` runs in the operator's one Undo step;
  any failure is a translated report, never a Python error. Colours are design-token roles read at draw time
  (``ui_tokens``), every label is translated.
* It ends with its file and its view: ``cancel`` (a file read, New File or a closed window frees the modal) and the
  ``load_pre`` handler ``_forget`` end the session, and a view closed or joined ends it; with the pointer away from
  the view the hint says where the keys work.
"""

import bpy
import numpy as np

from . import input_policy, live_windows, rig_auto, rig_auto_hands as hands, rig_auto_review, rig_auto_skin
from .rig_auto_draw import disc as _disc, label as _label, wrapped as _wrapped
from .rig_edit import RigError, explain
from .ui_text import iface_, rpt_

from .rig_auto_session import (  # noqa: F401  The modal's names, read here by the operators and tests.
    AWAY_HINT, BUILDING, CHECK_HINT, DOT, HINT, HINT_BAND, HINT_Y, LABELS, LINKS, NAVIGATION, OPEN, PICK, TOP_GAP,
    WARN_HINT, Session)


_session = None
_handler = None


def session():
    """The open modal's session, or None (window fixtures read it)."""
    return _session


def screen_points(region, rv3d):
    """{marker: (x, y)} in region pixels, for the markers in front of the view."""
    from bpy_extras import view3d_utils
    out = {}
    if _session is None:
        return out
    for name, world in _session.markers.items():
        p = view3d_utils.location_3d_to_region_2d(region, rv3d, tuple(world))
        if p is not None:
            out[name] = (float(p[0]), float(p[1]))
    return out


def _scale():
    return max(0.5, min(4.0, getattr(bpy.context.preferences.system, "ui_scale", 1.0) or 1.0))


def _bands():
    """(bottom, top) pixels the framing keeps clear: the hint's band, and the Library's search pill that Angelo draws
    centred at the top of the 3D view (``library_overlay_draw``: its margin, its height and a gap), at the UI scale."""
    from . import library_overlay_draw as library
    scale = _scale()
    return HINT_BAND * scale, (2.0 * library.MARGIN + library.PILL_H + TOP_GAP) * scale


def _near(region, rv3d, x, y):
    """The markers within reach of the pointer, nearest first (ties by name)."""
    reach = PICK * _scale()
    found = []
    for name, (px, py) in screen_points(region, rv3d).items():
        d = ((px - x) ** 2 + (py - y) ** 2) ** 0.5
        if d <= reach:
            found.append((round(d, 3), name))
    return [name for _d, name in sorted(found)]


def _nearest(region, rv3d, x, y):
    near = _near(region, rv3d, x, y)
    return near[0] if near else None


def _draw():
    region = bpy.context.region
    if _session is None or region is None or region.session_uid != _session.region:
        return
    rv3d = bpy.context.region_data
    import gpu
    from gpu_extras.batch import batch_for_shader
    from . import chat_view, ui_tokens as tk
    font = getattr(chat_view, "_font", 0)
    scale = _scale()
    if _session.building:   # Enter pressed: the markers go, one line says the build runs (it holds the window).
        import blf
        blf.size(font, tk.TYPE_SMALL * scale)
        text = iface_(BUILDING)
        gpu.state.blend_set('ALPHA')
        _label(text, (region.width - blf.dimensions(font, text)[0]) / 2, region.height / 2, tk.TYPE_SMALL * scale,
               tk, font)
        gpu.state.blend_set('NONE')
        return
    points = screen_points(region, rv3d)
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    gpu.state.blend_set('ALPHA')
    try:
        lines = [p for a, b in LINKS if a in points and b in points for p in (points[a], points[b])]
        if lines:
            gpu.state.line_width_set(2.0 * scale)
            batch = batch_for_shader(shader, 'LINES', {"pos": lines})
            shader.uniform_float("color", tk.TEAL_SOFT)
            batch.draw(shader)
            gpu.state.line_width_set(1.0)
        for name, (x, y) in points.items():
            hot = name in (_session.hover, _session.drag)
            dot = DOT * scale * (hands.TIP if hands.is_tip(name) else 1.0)
            unset = hands.is_tip(name) and name not in _session.tips
            _disc(shader, x, y, dot + 2 * scale, tk.OVERLAY_FILL)
            hollow = name in _session.hollow()
            color = tk.AMBER if hot or hollow else tk.OVERLAY_MUTED if unset else tk.TEAL
            _disc(shader, x, y, dot * (1.3 if hot else 1.0), color)
            if (hollow or unset) and not hot:   # Hollow: guessed or to check; a ring: a fingertip not set.
                _disc(shader, x, y, 0.55 * dot, tk.OVERLAY_FILL)
        shown = _session.drag or _session.hover
        import blf
        if shown in points:
            x, y = points[shown]
            text = iface_(LABELS.get(shown, shown))
            blf.size(font, tk.TYPE_SMALL * scale)
            width = blf.dimensions(font, text)[0]
            # Right of the marker, or left of it where the view's edge would cut the label.
            left = x + 12 * scale if x + 18 * scale + width <= region.width else x - 12 * scale - width
            _label(text, max(6 * scale, left), y + 8 * scale, tk.TYPE_SMALL * scale, tk, font)
        blf.size(font, tk.TYPE_SMALL * scale)
        lines = _wrapped(_hint(), region.width - 32 * scale, lambda text: blf.dimensions(font, text)[0])
        for row, line in enumerate(reversed(lines)):   # The last line lowest, at the band's baseline.
            width = blf.dimensions(font, line)[0]
            _label(line, max(8 * scale, (region.width - width) / 2), (HINT_Y + 24 * row) * scale,
                   tk.TYPE_SMALL * scale, tk, font)
    finally:
        gpu.state.blend_set('NONE')


def _hint():
    if _session.away:
        return iface_(AWAY_HINT)
    mirror = iface_("On") if _session.mirror else iface_("Off")
    hollow = _session.hollow()
    if hollow and _session.warned:
        return iface_(WARN_HINT, count=len(hollow))
    if hollow:
        return iface_(CHECK_HINT, guessed=len(_session.guessed - _session.placed),
                      doubtful=len(_session.check - _session.placed), mirror=mirror)
    return iface_(HINT, mirror=mirror)


def _complete(context, obj, found):
    """Every marker (world space), the guessed ones, the ones to check and the person's own (see the module's text)."""
    body = found.body
    markers, guessed = rig_auto_review.complete(found.points, body)
    world = {name: body.to_world(p) for name, p in markers.items()}
    stored = rig_auto.stored_markers(obj)
    placed = rig_auto.placed_by_person(context, obj, found)
    check = set()
    for name, point in stored.items():
        if hands.is_tip(name):
            continue   # Fingertips: hands.complete.
        if name not in placed and np.linalg.norm(point - world[name]) <= 1e-4 * body.height:
            continue   # The same as found here: shown as found.
        world[name] = point
        if name not in placed:   # Neither found here nor placed by the person (an agent's, or stale): to check.
            check.add(name)
    local = {name: body.from_world(p) for name, p in world.items()}
    check |= set(rig_auto_review.doubtful(local, body))
    _tips, tip_check = hands.complete(stored, placed, body, world)   # Set fingertips, and unset ones following.
    return world, guessed - placed, (check | tip_check) - placed, placed


def _front_view(rv3d, body, region, lens, markers):
    """The character's front, orthographic, centred on it and framed whole in ``region`` (its markers' width and the
    body's height, whichever needs more of the view); returns what to restore."""
    from mathutils import Quaternion, Vector
    saved = (rv3d.view_perspective, rv3d.view_rotation.copy(), rv3d.view_location.copy(), rv3d.view_distance)
    toward = body.direction_to_world([0.0, 1.0, 0.0])   # Looking from the character's front toward its back.
    view = Quaternion((1.0, 0.0, 0.0), np.pi / 2)        # Front view (numpad 1) looks along +Y.
    turn = float(np.arctan2(toward[1], toward[0]) - np.pi / 2)
    rv3d.view_rotation = Quaternion((0.0, 0.0, 1.0), turn) @ view
    rv3d.view_perspective = 'ORTHO'
    across = max([abs(float(body.from_world(p)[0])) for p in markers.values()] + [0.25 * body.height])
    band, top = _bands()
    distance, shift = rig_auto_review.fit_view(2.0 * across, body.height, region.width, region.height, lens,
                                               band=band, top=top)
    rv3d.view_location = Vector(tuple(body.to_world([0.0, 0.0, 0.5 * body.height - shift])))
    rv3d.view_distance = distance
    return saved


def _area(context, pointer):
    for window in live_windows.windows(context.window_manager):   # A window without a screen is skipped.
        for area in live_windows.areas(window):
            if area.session_uid == pointer:
                return area
    return None


def _end(context):
    """Ends the session: its drawing goes, the 3D view it opened in gets its view back (found by pointer: the
    operator may run in another area's context, the chat's for the + menu)."""
    global _session, _handler
    if _handler is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handler, 'WINDOW')
        _handler = None
    if _session is not None:
        area = _area(context, _session.area)
        region = next((r for r in area.regions if r.type == 'WINDOW'), None) if area else None
        if region is not None and region.session_uid == _session.region and region.data is not None:
            rv3d = region.data
            rv3d.view_perspective, rv3d.view_rotation, rv3d.view_location, rv3d.view_distance = _session.view
        if area:
            area.tag_redraw()
    _session = None
    if context.workspace:
        context.workspace.status_text_set(None)


def view3d(context):
    """The 3D view to open on: the context's, or the window's largest (the + menu runs in the chat's own area)."""
    area = context.area
    if area is None or area.type != 'VIEW_3D':
        areas = [a for a in live_windows.areas(context.window) if a.type == 'VIEW_3D']
        area = max(areas, key=lambda a: a.width * a.height) if areas else None
    region = next((r for r in area.regions if r.type == 'WINDOW'), None) if area else None
    return (area, region) if region is not None else (None, None)


def refusal(context, obj):
    """Why the markers cannot open on ``obj`` now (a translated reason), or None."""
    if rig_auto.agent_acting():
        return explain(RigError("review_first"))
    if _session is not None:
        return iface_(OPEN)
    refused = rig_auto_skin.refusal_code(obj)   # The build's own refusals, said before anything opens.
    if refused is not None:
        return explain(refused)
    if view3d(context)[0] is None:
        return rpt_("Run Rig from Markers from a 3D view: it shows the markers to check first")
    return None


class ANGELO_OT_auto_rig_markers(bpy.types.Operator):
    """The modal behind Rig from Markers (``angelo.auto_rig`` opens it; never its own F3 entry)."""
    bl_idname = "angelo.auto_rig_markers"
    bl_label = "Rig from Markers"
    bl_description = ("Find the character's joints, let you correct them as markers in the 3D view, then build a "
                      "Rigify rig and skin the mesh to it")
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    skin: bpy.props.EnumProperty(
        name="Skin", items=(('AUTO', "Automatic", "Automatic weights; a remeshed stand-in where they fail"),
                            ('PROXY', "Remeshed Stand-In", "Weights from a voxel-remeshed copy of the mesh")),
        default='AUTO')

    def invoke(self, context, event):
        """Opens on the active mesh. Its preconditions are said, never raised: an agent, no mesh, a rigged mesh, no
        3D view, markers already open. Edit Mode is left for Object Mode first, as Rig from Markers' build does."""
        global _session, _handler
        obj = context.active_object
        reason = refusal(context, obj)
        if reason:
            self.report({'ERROR'}, reason)
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        try:
            found = rig_auto.find_landmarks(context, obj)
        except (RigError, ValueError) as error:
            reason = explain(error if isinstance(error, RigError) else RigError("no_character"))
            self.report({'ERROR'}, reason)   # Never a code literal inside report(): the extractor would template it.
            return {'CANCELLED'}
        area, region = view3d(context)
        markers, guessed, check, placed = _complete(context, obj, found)
        rv3d = region.data
        lens = getattr(area.spaces.active, "lens", 50.0)
        tips = {n for n in rig_auto.stored_markers(obj) if hands.is_tip(n)}
        _session = Session(obj.name, markers, found.body, region.session_uid,
                           _front_view(rv3d, found.body, region, lens, markers), guessed, check, placed, tips)
        _session.front = (rv3d.view_location.copy(), rv3d.view_distance)
        _session.area = area.session_uid
        _handler = bpy.types.SpaceView3D.draw_handler_add(_draw, (), 'WINDOW', 'POST_PIXEL')
        context.window_manager.modal_handler_add(self)
        self._status(context)
        area.tag_redraw()
        return {'RUNNING_MODAL'}

    def _status(self, context):
        if context.workspace:
            context.workspace.status_text_set(_hint())

    def modal(self, context, event):
        if input_policy.overlay_passes(event, context.window_manager):
            return {'PASS_THROUGH'}   # Not input, or the quit key: every Angelo modal passes those on.
        if _session is None:
            return {'CANCELLED'}
        if rig_auto.agent_acting():   # Opened past the refusal inside an agent's modal: it ends, building nothing.
            _end(context)
            return {'CANCELLED'}
        area = _area(context, _session.area)
        region = next((r for r in area.regions if r.type == 'WINDOW'), None) if area else None
        if region is None or region.session_uid != _session.region:   # Its view was closed or joined: it ends.
            _end(context)
            return {'CANCELLED'}
        x, y = event.mouse_x - region.x, event.mouse_y - region.y
        away = not (0 <= x < region.width and 0 <= y < region.height) and _session.drag is None
        if away != _session.away:   # The hint says where the keys work while the pointer is elsewhere.
            _session.away = away
            self._status(context)
            area.tag_redraw()
        if away:
            return {'PASS_THROUGH'}   # The pointer is elsewhere (the chat): its keys and clicks are not ours.
        rv3d = region.data
        if event.type in NAVIGATION or event.type.startswith('NUMPAD_') and event.type not in ('NUMPAD_ENTER',):
            return {'PASS_THROUGH'}
        if event.type == 'MOUSEMOVE':
            _session.armed = True
            if _session.drag:
                from bpy_extras import view3d_utils
                depth = _session.markers[_session.drag]
                world = view3d_utils.region_2d_to_location_3d(region, rv3d, (x, y), tuple(depth))
                _session.move(_session.drag, np.array(world))
                self._status(context)
            elif _session.hover not in _near(region, rv3d, x, y):
                _session.hover, _session.picked = _nearest(region, rv3d, x, y), None
            area.tag_redraw()
            return {'RUNNING_MODAL'}
        if event.type == 'LEFTMOUSE':
            _session.armed = True
            if event.value == 'PRESS':   # Markers on one spot take turns, press after press.
                _session.drag = rig_auto_review.cycle(_near(region, rv3d, x, y), _session.picked)
                _session.picked = _session.hover = _session.drag
            elif event.value == 'RELEASE':
                _session.drag = None
            area.tag_redraw()
            return {'RUNNING_MODAL'}
        if event.value != 'PRESS':
            return {'RUNNING_MODAL'}
        if event.type == 'M':
            _session.mirror = not _session.mirror
        elif event.type == 'F':   # The hand nearer the pointer fills the view; again, the whole body.
            if _session.framed is None:
                _session.framed = hands.nearer_hand(_session, screen_points(region, rv3d), x, y)
                hands.frame_hand(rv3d, _session, _session.framed, region, getattr(area.spaces.active, "lens", 50.0),
                                 *_bands())
            else:
                _session.framed = None
                rv3d.view_location, rv3d.view_distance = _session.front
        elif event.type == 'R':
            return self._find_again(context, area)
        elif event.type in ('RET', 'NUMPAD_ENTER'):
            if not _session.armed:
                return {'RUNNING_MODAL'}   # Nothing of the person's in the view yet: never a build.
            if _session.hollow() and not _session.warned:
                _session.warned = True
            else:
                return self._build(context)
        elif event.type in ('ESC', 'RIGHTMOUSE'):
            _end(context)
            return {'CANCELLED'}
        self._status(context)
        area.tag_redraw()
        return {'RUNNING_MODAL'}

    def _find_again(self, context, area):
        obj = bpy.data.objects.get(_session.mesh)
        try:
            if obj is None or obj.type != 'MESH':
                raise RigError("no_mesh")
            found = rig_auto.find_landmarks(context, obj)
        except (RigError, ValueError) as error:   # The mesh went or shrank: the session ends, said, never stuck.
            _end(context)
            reason = explain(error if isinstance(error, RigError) else RigError("no_character"))
            self.report({'ERROR'}, reason)
            return {'CANCELLED'}
        markers, guessed = rig_auto_review.complete(found.points, found.body)
        _session.markers = {n: found.body.to_world(p) for n, p in markers.items()}
        _session.guessed, _session.placed, _session.warned, _session.tips = guessed, set(), False, set()
        _session.check = set(rig_auto_review.doubtful(markers, found.body))
        hands.follow(_session)
        self._status(context)
        area.tag_redraw()
        return {'RUNNING_MODAL'}

    def cancel(self, context):
        """A file read, New File or a closed window frees the modal: the session ends with it (never "already open"
        afterwards)."""
        _end(context)

    def _build(self, context):
        obj = bpy.data.objects.get(_session.mesh)
        markers = {n: p for n, p in _session.markers.items() if not hands.is_tip(n) or n in _session.tips}
        unmoved, placed = sorted(_session.hollow()), sorted(_session.placed)
        if obj is None:
            _end(context)
            reason = explain(RigError("mesh_gone"))
            self.report({'ERROR'}, reason)
            return {'CANCELLED'}
        _building(context)
        try:
            rig_auto.store_markers(context, obj, markers)   # Kept even when the build fails: the person's edits stay.
            rig_auto.record_checked(context, obj, placed)
            result = rig_auto.build(context, obj, skin=self.skin, progress=_progress(context))
        except RigError as error:
            self.report({'ERROR'}, explain(error))
            return {'CANCELLED'}
        except Exception as error:   # Never a Python error for the person: what failed, in their language.
            self.report({'ERROR'}, explain(RigError("step_failed", "build", str(error).strip()[:200])))
            return {'CANCELLED'}
        finally:
            context.window_manager.progress_end()
            _end(context)
        from .rig_auto_receipt import extra, rigged
        self.report({'INFO'}, rigged(obj, result, [LABELS.get(name, name) for name in unmoved]))
        for line in extra(obj, result):   # Each its own report: parts left out, the parent kept.
            self.report({'WARNING'}, line)
        return {'FINISHED'}


def _building(context):
    """Show "Building the rig…" now: the build holds the window until it ends."""
    _session.building = True
    area = _area(context, _session.area)
    if area:
        area.tag_redraw()
    if context.workspace:
        context.workspace.status_text_set(iface_(BUILDING))
    context.window_manager.progress_begin(0, rig_auto.STEPS)
    try:
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=1)
    except RuntimeError:
        pass


def _progress(context):
    return lambda step: context.window_manager.progress_update(step)


@bpy.app.handlers.persistent
def _forget(*_args):
    """Before a file loads: the open session and its drawing go (the modal's ``cancel`` runs as the file's windows go;
    this covers a read that never calls it)."""
    global _session, _handler
    _session = None
    if _handler is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handler, 'WINDOW')
        _handler = None


CLASSES = (ANGELO_OT_auto_rig_markers,)


def register():
    rig_auto.define_ledger()   # The person's markers' record, before any agent script can run.
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    if _forget not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(_forget)


def unregister():
    global _session, _handler
    if _forget in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_forget)
    _session = None   # Never a draw handler or session left behind (no bpy data touched: safe at exit).
    if _handler is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handler, 'WINDOW')
        _handler = None
    for cls in reversed([cls for cls in CLASSES if getattr(cls, "is_registered", False)]):   # Part-way too.
        bpy.utils.unregister_class(cls)
