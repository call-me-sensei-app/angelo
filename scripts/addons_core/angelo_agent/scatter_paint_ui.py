# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``angelo.scatter_paint``: Scatter's foliage paint brush, by hand and by program (doc/angelo/scatter.rst, "Paint";
the stroke itself is ``scatter_paint``).

* **By hand** (INVOKE in a 3D viewport, Object Mode; the Scatter card's **Paint** on a system): a circle follows the
  pointer; a drag paints the chosen layer (Ctrl erases, Shift smooths), one Undo step per stroke, and the tool stays
  for the next. ``[`` and ``]`` size the brush, Shift with them sets its strength, Tab picks the next layer, 1, 2
  and 3 the mode; Esc, Return or right click end. The view still orbits, pans and zooms, and Ctrl+Z undoes a
  stroke. The brush's settings (``ANGELO_PG_scatter_brush`` on the window manager) last for the session.
* **By program** (EXEC_DEFAULT: scripts and the agent's reviewed script route; the typed ``scatter_paint`` kind is
  declared in ``scatter_ops`` but not yet in ``AGENT_KINDS``): a stroke of ``radius`` (scene units) along ``path``
  (world points as JSON), rays cast along ``direction``; the receipt is reported and stored on the system as JSON
  (``RECEIPT``).
"""

import json
import math

import bpy
import gpu
import numpy as np
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty
from gpu_extras.batch import batch_for_shader

from . import input_policy, scatter_paint, scatter_spec, ui_tokens
from .ui_text import iface_, n_

RECEIPT = "angelo_scatter_paint"   # On a system: its last program stroke's receipt, as JSON.
STATUS = n_("{layer}: drag to {mode} | Ctrl: erase | Shift: smooth | [ ]: size | Shift [ ]: strength | Tab: next "
            "layer | 1 2 3: mode | Esc: done")
MODE_WORDS = {"PAINT": n_("paint"), "ERASE": n_("erase"), "SMOOTH": n_("smooth")}
HUD = n_("{layer} · {mode} · strength {strength}%")
MODE_ITEMS = (("PAINT", n_("Paint"), n_("Place instances of the layer where the brush passes")),
              ("ERASE", n_("Erase"), n_("Remove painted instances under the brush")),
              ("SMOOTH", n_("Smooth"), n_("Thin clumps of painted instances under the brush")))
MODE_COLOURS = {"PAINT": "TEAL", "ERASE": "CORAL", "SMOOTH": "AMBER"}
RADIUS_STEP, STRENGTH_STEP = 1.15, 0.1
CIRCLE_SEGMENTS = 64
CLIPPED_SHADING = ("WIREFRAME", "SOLID")   # DNA_view3d_types.h (RV3D_CLIPPING_ENABLED): other modes draw unclipped.
painting = [0]   # Hand brushes running now (the GUI suite waits on it; every way one ends lowers it).


class ANGELO_PG_scatter_brush(bpy.types.PropertyGroup):
    mode: EnumProperty(name="Mode", items=MODE_ITEMS, default="PAINT")
    radius: IntProperty(name="Radius", description="The brush's radius on screen, in pixels", default=60, min=4,
                        max=1000, subtype="PIXEL")
    strength: FloatProperty(name="Strength", description="Each sample's chance under the brush's centre",
                            default=0.5, min=0.0, max=1.0, subtype="FACTOR")
    hardness: FloatProperty(name="Hardness", description="The share of the radius kept at full strength",
                            default=0.5, min=0.0, max=1.0, subtype="FACTOR")
    relax: FloatProperty(name="Relax", description="Smooth thins points closer than this many times their spacing",
                         default=1.5, min=1.0, max=10.0)
    every_layer: BoolProperty(name="Every Layer", description="Erase and Smooth reach every layer's points",
                              default=False)
    slope_min: FloatProperty(name="Slope Min", default=0.0, min=0.0, max=180.0)
    slope_max: FloatProperty(name="Slope Max", default=180.0, min=0.0, max=180.0)
    use_height: BoolProperty(name="Limit Height", default=False)
    height_min: FloatProperty(name="Height Min", default=-1e4, subtype="DISTANCE")
    height_max: FloatProperty(name="Height Max", default=1e4, subtype="DISTANCE")


def brush_of(settings, mode=None):
    """A ``scatter_paint.Brush`` from the window manager's settings (or an operator's), ``mode`` overriding."""
    return scatter_paint.Brush(
        mode or settings.mode, settings.strength, settings.hardness, settings.relax, settings.every_layer,
        (settings.slope_min, settings.slope_max),
        (settings.height_min, settings.height_max) if settings.use_height else None)


def rays(region, view, pixels, lengths=False, space=None):
    """World rays (origins, directions) through region ``pixels`` (N x 2), for perspective and orthographic views:
    each pixel's points on the near and far clip planes, through the inverse of the view's projection. With
    ``lengths``, each ray's length from the near to the far clip plane too (a stroke hits nothing beyond it, and
    respects Alt+B clipping when effective for ``space``)."""
    inverse = np.linalg.inv(np.array(view.perspective_matrix, dtype=np.float64))
    ndc = np.c_[2.0 * pixels[:, 0] / region.width - 1.0, 2.0 * pixels[:, 1] / region.height - 1.0]
    ends = []
    for depth in (-1.0, 1.0):
        clip = np.c_[ndc, np.full(len(ndc), depth), np.ones(len(ndc))] @ inverse.T
        ends.append(clip[:, :3] / clip[:, 3:4])
    direction = ends[1] - ends[0]
    length = np.linalg.norm(direction, axis=1)
    unit = direction / np.maximum(length, 1e-30)[:, None]
    if not lengths:
        return ends[0], unit
    origins, length = clipped(view, ends[0], unit, length, space)
    return origins, unit, length


def clipping_enabled(view, space=None):
    """Whether Blender clips geometry in this 3D View (``DNA_view3d_types.h``, ``RV3D_CLIPPING_ENABLED``): Alt+B
    active, planes set, and shading Wireframe or Solid (Material Preview and Rendered draw unclipped geometry)."""
    if view is None or not getattr(view, "use_clip_planes", False):
        return False
    if space is not None and getattr(getattr(space, "shading", None), "type", None) not in CLIPPED_SHADING:
        return False
    planes = np.array(view.clip_planes, dtype=np.float64)[:4]
    return bool(np.any(planes[:, :3]))


def clipped(view, origins, unit, length, space=None):
    """Each ray's segment inside the view's clipping region (Alt+B), when effective for ``space``: a point is kept
    where it lies on the positive side of the first four planes (``view3d_clipping_test``). Review r2 MUST 3 & r3
    MUST 1: a clipped-away surface takes no paint, while Material Preview and Rendered stay unclipped. Returns the
    moved origins and the lengths left (0: the ray misses the region)."""
    if not clipping_enabled(view, space):
        return origins, length
    start, end = np.zeros(len(origins)), np.array(length, dtype=np.float64)
    for plane in np.array(view.clip_planes, dtype=np.float64)[:4]:
        side = origins @ plane[:3] + plane[3]   # At the ray's start; it grows by ``slope`` per unit along it.
        slope = unit @ plane[:3]
        with np.errstate(divide="ignore", invalid="ignore"):
            cross = -side / slope
        start = np.where(slope > 0.0, np.maximum(start, cross), start)
        end = np.where(slope < 0.0, np.minimum(end, cross), end)
        end = np.where((slope == 0.0) & (side <= 0.0), -1.0, end)   # Parallel and outside: no segment.
    return origins + unit * start[:, None], np.maximum(end - start, 0.0)


def surface_radius(region, view, pixel_radius, centre):
    """The brush's radius in world units at ``centre``'s viewport depth: unprojects a ``pixel_radius`` step on
    ``centre``'s constant-depth plane (independent of off-axis perspective slant and Alt+B ray clipping)."""
    pmat = np.array(view.perspective_matrix, dtype=np.float64)
    clip = pmat @ np.append(np.asarray(centre, dtype=np.float64), 1.0)
    if abs(clip[3]) < 1e-12:
        return 0.0
    ndc = clip[:3] / clip[3]
    edge_clip = np.linalg.inv(pmat) @ np.array((ndc[0] + 2.0 * pixel_radius / region.width, ndc[1], ndc[2], 1.0))
    return float(np.linalg.norm(edge_clip[:3] / edge_clip[3] - centre)) if abs(edge_clip[3]) > 1e-12 else 0.0


def _in_view_layer(system, view_layer):
    """Whether ``system`` belongs to ``view_layer`` (by identity, never by name)."""
    return system is not None and view_layer is not None and any(obj == system for obj in view_layer.objects)


def _json(text, refusal):
    try:
        return json.loads(text)
    except ValueError:
        raise scatter_spec.refusal(refusal) from None


class ANGELO_OT_scatter_paint(bpy.types.Operator):
    """Paint, erase or thin a scatter system's instances by hand"""
    bl_idname = "angelo.scatter_paint"   # IDENTITY: a literal, as every Angelo operator.
    bl_label = "Paint Scatter"
    bl_description = ("Paint instances of a layer by hand, erase them or thin clumps; the scatter keeps placing "
                      "its own around them.")
    bl_options = {"REGISTER", "UNDO"}

    system: StringProperty(name="System", description="The scatter system (empty: the active object)", default="")
    layer: StringProperty(name="Layer", description="The layer painted (empty: the first)", default="")
    mode: EnumProperty(name="Mode", items=MODE_ITEMS, default="PAINT")
    path: StringProperty(name="Path", description="By program: the stroke's world points, as JSON [[x, y, z], ...]")
    radius: FloatProperty(name="Radius", description="By program: the brush's radius in scene units", default=1.0,
                          min=1e-4, max=1e5, subtype="DISTANCE")
    strength: FloatProperty(name="Strength", default=0.5, min=0.0, max=1.0, subtype="FACTOR")
    hardness: FloatProperty(name="Hardness", default=0.5, min=0.0, max=1.0, subtype="FACTOR")
    relax: FloatProperty(name="Relax", default=1.5, min=1.0, max=10.0)
    every_layer: BoolProperty(name="Every Layer", default=False)
    slope_min: FloatProperty(name="Slope Min", default=0.0, min=0.0, max=180.0)
    slope_max: FloatProperty(name="Slope Max", default=180.0, min=0.0, max=180.0)
    use_height: BoolProperty(name="Limit Height", default=False)
    height_min: FloatProperty(name="Height Min", default=-1e4, subtype="DISTANCE")
    height_max: FloatProperty(name="Height Max", default=1e4, subtype="DISTANCE")
    direction: StringProperty(name="Direction", description="By program: the way Paint's rays are cast, as JSON "
                              "[x, y, z] (empty: down)")
    seed: IntProperty(name="Seed", default=0, min=0)

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def _system(self, context):
        from .scatter_ui import find_system
        return find_system(context, self.system)

    def execute(self, context):
        try:
            system = self._system(context)
            if not _in_view_layer(system, context.view_layer):
                from . import scatter_card_system
                raise scatter_spec.refusal(scatter_card_system.GONE, code="STALE_CONTEXT")
            layer = scatter_paint.layer_index(system, self.layer)
            path = _json(self.path, scatter_paint.BAD_PATH)
            direction = _json(self.direction, scatter_paint.BAD_DIRECTION) if self.direction else (0.0, 0.0, -1.0)
            receipt = scatter_paint.stroke(context, system, layer, path, self.radius, brush_of(self, self.mode),
                                           direction, self.seed)
        except scatter_spec.ScatterError as error:
            self.report({"ERROR"}, str(error))   # A program reads the English.
            return {"CANCELLED"}
        system[RECEIPT] = json.dumps(receipt, sort_keys=True)
        self.report({"INFO"}, json.dumps(receipt, sort_keys=True))
        return {"FINISHED"}

    # -- by hand ------------------------------------------------------------------------------------------------
    def invoke(self, context, event):
        if context.area is None or context.area.type != "VIEW_3D":
            return self.execute(context)
        try:
            system = self._system(context)
            if not _in_view_layer(system, context.view_layer):
                from . import scatter_card_system
                raise scatter_spec.refusal(scatter_card_system.GONE, code="STALE_CONTEXT")
            scatter_paint.check(system)
            self.layer_at = scatter_paint.layer_index(system, self.layer)
        except scatter_spec.ScatterError as error:
            self.report({"ERROR"}, scatter_spec.shown(error))   # The person's own tool: in their language.
            return {"CANCELLED"}
        # Review r1 SHOULD 8 & r3 MUST 2: follow the system by session id and stay bound to the invoking region,
        # scene (session id survives Undo) and view layer.
        self.system_uid, self.stroke, self.pointer, self.last = system.session_uid, None, None, None
        self.region_pointer = context.region.session_uid if context.region is not None else 0
        self.scene_uid = context.scene.session_uid if context.scene is not None else 0
        self.view_layer_name = context.view_layer.name if context.view_layer is not None else ""
        self.held_mode, self.rng, self.depsgraph = None, np.random.default_rng(), None
        self._handle = bpy.types.SpaceView3D.draw_handler_add(self._draw, (), "WINDOW", "POST_PIXEL")
        context.window_manager.modal_handler_add(self)
        painting[0] += 1
        self._status(context)
        return {"RUNNING_MODAL"}

    def _settings(self, context):
        return context.window_manager.angelo_scatter_brush

    def _system_now(self, view_layer=None):
        pool = view_layer.objects if view_layer is not None else bpy.data.objects
        return next((obj for obj in pool if obj.session_uid == self.system_uid), None)

    def _layers(self, view_layer=None):
        system = self._system_now(view_layer)
        return scatter_paint.scatter_system._layers(system) if system is not None else []

    def _status(self, context):
        layers = self._layers(context.view_layer)
        name = layers[self.layer_at]["name"] if self.layer_at < len(layers) else ""
        settings = self._settings(context)
        context.workspace.status_text_set(iface_(STATUS, layer=name, mode=iface_(MODE_WORDS[settings.mode])))

    def _end(self, context):
        self._finish_stroke(context)
        self._teardown(context)
        return {"CANCELLED"}   # Each stroke pushed its own Undo step.

    def cancel(self, context):
        self._teardown(context)

    def _teardown(self, context):
        handle, self._handle = getattr(self, "_handle", None), None
        if handle is None:
            return
        if self.stroke is not None:
            self.stroke.end()
            self.stroke = None
        bpy.types.SpaceView3D.draw_handler_remove(handle, "WINDOW")
        painting[0] = max(0, painting[0] - 1)
        workspace = getattr(context, "workspace", None)
        if workspace is not None:
            workspace.status_text_set(None)
        area = getattr(context, "area", None)
        if area is not None:
            area.tag_redraw()

    def _start_stroke(self, context, event):
        if self._context_gone(context):
            return False
        system = self._system_now(context.view_layer)
        if system is None:
            from . import scatter_card_system
            self.report({"ERROR"}, scatter_spec.shown(
                scatter_spec.refusal(scatter_card_system.GONE, code="STALE_CONTEXT")))
            return False
        mode = "ERASE" if event.ctrl else "SMOOTH" if event.shift else None
        try:
            self.stroke = scatter_paint.Stroke(system, self.layer_at, int(self.rng.integers(0, 2 ** 31)))
        except scatter_spec.ScatterError as error:
            self.report({"ERROR"}, scatter_spec.shown(error))
            return False
        self.stroke.view = context.space_data   # Review r1 MUST 4: only what this viewport shows is painted on.
        self.held_mode, self.depsgraph = mode, context.evaluated_depsgraph_get()
        self._dab(context, fresh=True)
        return True

    def _finish_stroke(self, context):
        if self.stroke is None:
            return
        changed = self.stroke.placed or self.stroke.removed
        self.stroke.end()
        self.stroke, self.held_mode, self.last = None, None, None
        if changed:
            bpy.ops.ed.undo_push(message="Scatter Paint")   # i18n: undo history entry, named in English

    def _dab(self, context, fresh=False):
        settings = self._settings(context)
        brush = brush_of(settings, self.held_mode)
        region, view, space = context.region, context.region_data, context.space_data
        xy = np.array(self.pointer, dtype=np.float64)
        origins, directions, lengths = rays(region, view, xy[None, :], lengths=True, space=space)
        positions, _normals, found = self.stroke.cast(context.scene, self.depsgraph, origins, directions, lengths)
        self.last = xy
        if not found[0]:
            return
        centre = positions[0]
        # The brush's radius in the scene, at the hit's viewport depth (independent of off-axis slant & Alt+B).
        radius = surface_radius(region, view, settings.radius, centre)
        if brush.mode != "PAINT":
            planes = np.array(view.clip_planes, dtype=np.float64)[:4] if clipping_enabled(view, space) else None
            screen = (view.perspective_matrix, region.width, region.height, xy[0], xy[1], settings.radius)
            self.stroke.remove(centre, radius, brush, clip_planes=planes, screen_circle=screen)
            return
        count = self.stroke.samples(radius, self.rng, fresh=fresh)
        if not count:
            return
        offsets, distance = scatter_paint.disc(count, self.rng)
        origins, directions, lengths = rays(region, view, xy + offsets * settings.radius, lengths=True, space=space)
        self.stroke.paint(context.scene, self.depsgraph, origins, directions,
                          scatter_paint.falloff(distance, brush.hardness), brush, lengths)

    def _dabs_to_pointer(self, context):
        """Dabs along the segment from the last dab to the pointer, one every brush interval (review r1 MUST 6: one
        dab at the new pointer left gaps when the pointer moved farther than that between two events); what is left
        of the segment carries over to the next move."""
        step = max(self._settings(context).radius * scatter_paint.DAB_SPACING, 1.0)
        target = np.array(self.pointer, dtype=np.float64)
        start = self.last
        gap = float(np.linalg.norm(target - start))
        for index in range(1, int(gap // step) + 1):
            self.pointer = tuple(start + (target - start) * (index * step / gap))
            self._dab(context)
            if self.stroke is None:
                break
        self.pointer = (float(target[0]), float(target[1]))

    def _key(self, context, event):
        """A key the brush takes; True when it took it."""
        settings = self._settings(context)
        if event.type in {"LEFT_BRACKET", "RIGHT_BRACKET"}:
            up = event.type == "RIGHT_BRACKET"
            if event.shift:
                settings.strength = min(max(settings.strength + (STRENGTH_STEP if up else -STRENGTH_STEP), 0.0), 1.0)
            else:
                settings.radius = int(round(settings.radius * (RADIUS_STEP if up else 1.0 / RADIUS_STEP)))
        elif event.type == "TAB":
            self.layer_at = (self.layer_at + 1) % max(len(self._layers(context.view_layer)), 1)
        elif event.type in {"ONE", "TWO", "THREE"}:
            settings.mode = {"ONE": "PAINT", "TWO": "ERASE", "THREE": "SMOOTH"}[event.type]
        else:
            return False
        self._status(context)
        return True

    def _context_gone(self, context):
        """Whether the 3D view, scene or view layer the brush started in is no longer its context (a workspace,
        screen, scene or view-layer switch). Known limit: view layers lack a session UID, so Undo-compatible
        binding matches by name and accepts a scripted replacement with a new view layer of the same name."""
        if context.area is None or context.region is None or context.region.session_uid != self.region_pointer:
            return True
        if context.scene is None or context.scene.session_uid != self.scene_uid:
            return True
        return context.view_layer is None or context.view_layer.name != self.view_layer_name

    def modal(self, context, event):
        if self._context_gone(context):   # Review r2 MUST 4 & r3 MUST 2: the brush ends with its view/scene/layer.
            self._finish_stroke(context)
            self._teardown(context)
            return {"CANCELLED", "PASS_THROUGH"}
        # Review r1 MUST 3: a stroke ends on its button's release wherever it happens (over the sidebar, another
        # editor) or when the window loses focus, before anything filters events by region.
        if self.stroke is not None and (event.type == "WINDOW_DEACTIVATE" or
                                        (event.type == "LEFTMOUSE" and event.value == "RELEASE")):
            self._finish_stroke(context)
            if event.type == "WINDOW_DEACTIVATE" or \
                    not input_policy.over_region(event, context.area, context.region):
                return {"PASS_THROUGH"}
            return {"RUNNING_MODAL"}
        if input_policy.overlay_passes(event, context.window_manager):
            return {"PASS_THROUGH"}
        if not input_policy.over_region(event, context.area, context.region):
            if self.stroke is not None:
                self.last = None   # Review r2 MUST 2: a held stroke that leaves the view starts afresh on return.
            elif self.pointer is not None:
                self.pointer = None
                context.area.tag_redraw()
            return {"PASS_THROUGH"}
        context.area.tag_redraw()
        if event.type in {"ESC", "RIGHTMOUSE", "RET", "NUMPAD_ENTER"} and event.value == "PRESS":
            return self._end(context)   # Closes active stroke cleanly with Undo (no native rollback API).
        if event.type == "Z" and (event.ctrl or event.oskey) and self.stroke is None:
            return {"PASS_THROUGH"}   # Undo and Redo between strokes: the tool holds nothing of the file then.
        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE", "TRACKPADPAN", "TRACKPADZOOM"} or \
                event.type.startswith(("NUMPAD_", "NDOF_")):
            return {"PASS_THROUGH"}
        if event.type == "LEFTMOUSE" and event.alt and self.stroke is None and getattr(
                getattr(getattr(context, "preferences", None), "inputs", None), "use_mouse_emulate_3_button", False):
            return {"PASS_THROUGH"}
        if event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
            self.pointer = (event.mouse_region_x, event.mouse_region_y)
            if self.stroke is not None:
                if self.last is None:
                    self._dab(context, fresh=True)   # Back over the view: a full dab where it lands, no line across.
                else:
                    self._dabs_to_pointer(context)
            return {"RUNNING_MODAL"}
        if event.type == "LEFTMOUSE":
            self.pointer = (event.mouse_region_x, event.mouse_region_y)
            if event.value == "PRESS" and self.stroke is None:
                if not self._start_stroke(context, event) and self._system_now(context.view_layer) is None:
                    return self._end(context)
            elif event.value == "RELEASE":
                self._finish_stroke(context)
            return {"RUNNING_MODAL"}
        if event.value == "PRESS" and self._key(context, event):
            return {"RUNNING_MODAL"}
        return {"RUNNING_MODAL"}

    def _draw(self):
        context = bpy.context
        region = context.region
        if (self.pointer is None or region is None or region.session_uid != self.region_pointer
                or context.scene is None or context.scene.session_uid != self.scene_uid
                or context.view_layer is None or context.view_layer.name != self.view_layer_name):
            return
        from . import chat_view
        settings = self._settings(context)
        mode, (x, y), radius = self.held_mode or settings.mode, self.pointer, settings.radius
        angles = np.linspace(0.0, 2.0 * math.pi, CIRCLE_SEGMENTS + 1)
        points = [(x + radius * math.cos(a), y + radius * math.sin(a)) for a in angles]
        inner = [(x + radius * settings.hardness * math.cos(a), y + radius * settings.hardness * math.sin(a)) for a in angles]
        with ui_tokens.themed():
            colour = getattr(ui_tokens, MODE_COLOURS[mode])
            shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
            gpu.state.blend_set("ALPHA")
            try:
                shader.uniform_float("viewportSize", (region.width, region.height))
                for width_px, col, pos in ((2.0, colour, points), (1.0, ui_tokens.alpha(colour, 0.45), inner)):
                    shader.uniform_float("lineWidth", width_px)
                    shader.uniform_float("color", col)
                    batch_for_shader(shader, "LINE_STRIP", {"pos": pos}).draw(shader)
                layers = self._layers(context.view_layer)
                name = layers[self.layer_at]["name"] if self.layer_at < len(layers) else ""
                raw_scale = getattr(getattr(getattr(context, "preferences", None), "system", None), "ui_scale", None)
                scale = (float(raw_scale) if isinstance(raw_scale, (int, float)) and not isinstance(raw_scale, bool)
                         and math.isfinite(raw_scale) and raw_scale > 0 else 1.0)
                size = ui_tokens.TYPE_SMALL * scale
                text = iface_(HUD, layer=name, mode=iface_(dict((k, lbl) for k, lbl, _t in MODE_ITEMS)[mode]),
                              strength=int(round(settings.strength * 100)))
                width = chat_view.measure(text, size, font=0, scale=1.0)
                pad_x, pad_y, margin = 8.0 * scale, 4.0 * scale, 8.0 * scale
                box_w, box_h = width + 2.0 * pad_x, size * 1.35 + 2.0 * pad_y
                bx = min(max(x - box_w / 2.0, margin), max(margin, region.width - box_w - margin))
                by = y + radius + 8.0 * scale
                if by + box_h > region.height - margin:
                    by = y - radius - 8.0 * scale - box_h
                by = min(max(by, margin), max(margin, region.height - box_h - margin))
                chat_view.shape(bx, by, box_w, box_h, ui_tokens.OVERLAY_FILL, box_h * 0.5)
                chat_view.text(text, bx + pad_x, by + pad_y + size * 0.15, size, ui_tokens.OVERLAY_TEXT, font=0)
            finally:
                gpu.state.blend_set("NONE")


def start(window, area, system):
    """The hand brush on ``system`` in ``area`` of ``window`` (the Scatter card's Paint), once the card's own event
    has finished (resolved live by window/area session number, scene UID, and view-layer name; same-name replacement is
    a known limit of the Undo-compatible layer binding)."""
    from . import live_windows
    window_uid, area_uid = window.session_uid, area.session_uid
    scene_uid = window.scene.session_uid if window.scene is not None else 0
    view_layer_name = window.view_layer.name if window.view_layer is not None else ""

    def run(target):
        if target is None or target.scene is None or target.scene.session_uid != scene_uid or \
                target.view_layer is None or target.view_layer.name != view_layer_name:
            return None
        found = next((a for a in live_windows.areas(target) if a.session_uid == area_uid
                      and a.type == "VIEW_3D"), None)
        region = next((r for r in found.regions if r.type == "WINDOW"), None) if found is not None else None
        if region is None:
            return None
        with bpy.context.temp_override(window=target, area=found, region=region):
            bpy.ops.angelo.scatter_paint("INVOKE_DEFAULT", system=system)
        return None
    bpy.app.timers.register(live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(window_uid), run),
                            first_interval=0.0)


CLASSES = (ANGELO_PG_scatter_brush, ANGELO_OT_scatter_paint)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.angelo_scatter_brush = bpy.props.PointerProperty(type=ANGELO_PG_scatter_brush)


def unregister():
    del bpy.types.WindowManager.angelo_scatter_brush
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
