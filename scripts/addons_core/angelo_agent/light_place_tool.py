# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Light Place: point at a surface and the light goes where it lights that point (doc/angelo/light_tools.rst).

``angelo.light_place`` works on the active light, or on a new area light when no light is active. Invoked in a 3D
View it is a modal tool: the light follows the pointer, placed by the surface under it (``light_spec.place``):
**Highlight** (its reflection on the point as this view sees it), **Direct** (square on to the surface) or
**Shadow** (the selected objects' shadow falls on the point). The wheel moves the light nearer or farther and its
power follows the squared distance, so the light on the point stays the same (Alt: power unchanged); Ctrl+wheel
changes the power by a third of a stop, Shift+wheel its size (softness); Tab changes the mode. A click keeps it;
Esc or a right click puts everything back. Run from its properties alone (EXEC_DEFAULT: the agent's ``light_place``,
``light_sky_ops``) it lights ``object`` (or ``point`` and ``normal``) as the scene's camera sees it.
"""

import math

import bpy
import gpu
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from . import input_policy, launch_view, light_place_card, light_spec, light_system, live_windows, ui_tokens
from .ui_formats import format_significant
from .ui_text import iface_, n_

TITLE = n_("Place Light")
WHY = n_("Point at a surface: the light moves where its highlight, its light or a shadow lands there")
MODE_ITEMS = (("HIGHLIGHT", n_("Highlight", "Angelo"), n_("Its reflection lands on the point, as you see it")),
              ("DIRECT", n_("Direct", "Angelo"), n_("Square on to the surface at the point")),
              ("SHADOW", n_("Shadow", "Angelo"), n_("The selected objects' shadow falls on the point")))
MODE_LABELS = {key: label for key, label, _why in MODE_ITEMS}
POWER, SUN_POWER = n_("{value} W"), n_("{value} W/m²")
STATUS = n_("{mode}: point at a surface | Click keep | {wheel} distance | {ctrl}+{wheel} power | "
            "{shift}+{wheel} size | {alt} keep power | Tab mode | Esc cancel")
STEP_DISTANCE, STEP_STOPS, STEP_SIZE = 1.1, 1.0 / 3.0, 1.1
RING = 24   # Segments of the target ring.
NEW_DISTANCE = 3.0   # Metres from its point, for a new light.


def _ray(context, event):
    region, view = context.region, context.region_data
    xy = (event.mouse_region_x, event.mouse_region_y)
    return (view3d_utils.region_2d_to_origin_3d(region, view, xy),
            view3d_utils.region_2d_to_vector_3d(region, view, xy))


def _casters(context, light):
    from . import card_scene   # The selection of the scene the light is placed in (card_scene.resolve).
    objects = [o for o in card_scene.resolve(context).selected() if o.type != "LIGHT" and o is not light]
    return light_system.bounds(objects)[0] if objects else None


class ANGELO_OT_light_place(bpy.types.Operator):
    bl_idname = "angelo.light_place"
    bl_label = TITLE
    bl_description = WHY
    # No redo panel: the hint card and the Lights card are where a placed light is adjusted (2.2.0 UI/UX audit, LS-10).
    bl_options = {"UNDO"}

    mode: bpy.props.EnumProperty(name="Place By", items=MODE_ITEMS, default="HIGHLIGHT", translation_context="Angelo")
    light: bpy.props.StringProperty(name="Light", default="", description="The light to move (empty: the active "
                                    "light, or a new area light)")
    object: bpy.props.StringProperty(name="Object", default="",
                                     description="What to light: the point of it the camera sees at its middle")
    point: bpy.props.FloatVectorProperty(name="Point", size=3, default=(0.0, 0.0, 0.0), subtype="XYZ")
    normal: bpy.props.FloatVectorProperty(name="Normal", size=3, default=(0.0, 0.0, 0.0), subtype="XYZ",
                                          description="The surface's normal at the point (zero: from the surface)")
    distance: bpy.props.FloatProperty(name="Distance", default=0.0, min=0.0, soft_max=1000.0, unit="LENGTH",
                                      description="From what it lights (0: where the light is now, or 3 m new)")
    keep_light: bpy.props.BoolProperty(name="Keep Brightness", default=True,
                                       description="The power follows the squared distance, so the point stays as lit")
    caster: bpy.props.StringProperty(name="Shadow Caster", default="",
                                     description="Shadow mode: the object whose shadow falls on the point "
                                                 "(empty: the selection)")

    @classmethod
    def poll(cls, context):
        """Object Mode in the launch's view layer (``card_scene.launch_layer``): ``context.mode`` reads the window's
        own layer, which under an override may be another (W-20 review r2 SHOULD)."""
        from . import card_scene
        layer = card_scene.launch_layer(context)
        active = layer.objects.active if layer is not None else None
        return context.scene is not None and (active is None or active.mode == "OBJECT")

    # -- the agent's path: properties alone ------------------------------------------------------------------
    def _target_light(self, context, layer, active):
        """The light to place, and whether it was made now. ``layer`` and ``active``: the view layer whose selected
        active light is the one placed, and that layer's active object: the person's tool's launch
        (``card_scene.resolve``), never the window's own, which shows another scene under an override (W-20 r2); the
        agent's path, its context's."""
        if self.light:
            obj = context.scene.objects.get(self.light)
            if obj is None or obj.type != "LIGHT":
                raise light_spec.LightError("no light %r in this scene" % self.light, code="NOT_FOUND")
            return obj, False
        if active is not None and active.type == "LIGHT" and active.select_get(view_layer=layer):
            return active, False
        # A new light's name follows Blender's rule for new data: translated only with Translate New Data on.
        name = bpy.app.translations.pgettext_data("Light")
        light = light_system.new_light(context.scene, "AREA", name, size=1.0)
        # A new light gives its point a rig key's irradiance from 3 m; the wheel then keeps that as it moves.
        light.data.energy = light_spec.energy_for("AREA", light_spec.KEY_IRRADIANCE, NEW_DISTANCE)
        return light, True

    @staticmethod
    def _resolved(context):
        """The context's one scene and view layer (``card_scene.resolve``): the agent's path reads the active light
        there, never the window's other layer under an override (W-20 review r1 SHOULD); a refusal is a LightError."""
        from . import card_scene
        try:
            return card_scene.resolve(context)
        except card_scene.Refused as why:
            raise light_spec.LightError(str(why)) from None

    def execute(self, context):
        scene = context.scene
        context.view_layer.update()   # World matrices of objects a script just made (the camera, the target).
        camera = scene.camera
        light, made = None, False
        try:
            # Every input is checked before a light is made: a refused call leaves the scene as it was.
            viewer = camera.matrix_world.translation.copy() if camera is not None else None
            if self.object:
                if scene.objects.get(self.object) is None:
                    raise light_spec.LightError("no object %r in this scene" % self.object, code="NOT_FOUND")
                if viewer is None:
                    raise light_spec.LightError("lighting an object as seen needs the scene's camera")
            elif Vector(self.normal).length < 1e-9:
                raise light_spec.LightError("give object, or point with its surface normal")
            scope = self._resolved(context)   # Its own scene's view layer, never the window's other one.
            light, made = self._target_light(context, scope.view_layer(), scope.active())
            if self.object:
                point, normal = light_system.surface_point(scene, context.evaluated_depsgraph_get(),
                                                           scene.objects[self.object], viewer)
            else:
                point, normal = Vector(self.point), Vector(self.normal)
            caster = None
            if self.mode == "SHADOW":
                caster_obj = scene.objects.get(self.caster) if self.caster else None
                caster = light_system.bounds([caster_obj])[0] if caster_obj else _casters(context, light)
            distance = self.distance or ((light.matrix_world.translation - point).length if not made else NEW_DISTANCE)
            receipt = light_system.place(light, self.mode, point, normal, distance, viewer, caster,
                                         keep=self.keep_light and not made)
        except light_spec.LightError as error:
            if made:   # A later refusal (a shadow with no caster): the light it made goes again.
                _remove(light)
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        except Exception:
            if made:   # Any other failure after the light was made: never leave it behind, then let it raise.
                _remove(light)
            raise
        self.report({"INFO"}, iface_("{light} placed by {mode}", light=receipt["light"],
                                     mode=iface_(MODE_LABELS[self.mode], "Angelo")))
        return {"FINISHED"}

    # -- the person's tool ------------------------------------------------------------------------------------
    def invoke(self, context, event):
        if context.area is None or context.area.type != "VIEW_3D":
            # Started from the chat bar's + menu or another editor: the tool runs in the window's largest 3D View.
            views = [a for a in live_windows.areas(context.window) if a.type == "VIEW_3D"]
            if not views:
                self.report({"ERROR"}, iface_("Open a 3D View to place a light"))
                return {"CANCELLED"}
            area = max(views, key=lambda a: a.width * a.height)
            region = next(r for r in area.regions if r.type == "WINDOW")
            try:
                with context.temp_override(area=area, region=region):
                    bpy.ops.angelo.light_place("INVOKE_DEFAULT", mode=self.mode, light=self.light)
            except RuntimeError as error:   # The inner run's own refusal (another scene, no light): said, no traceback.
                self.report({"ERROR"}, " ".join(str(error).split()).removeprefix("Error: "))
            return {"CANCELLED"}   # The tool's own run in the 3D View owns the Undo step.
        from . import card_scene
        try:   # The person's tool places in the scene its 3D View draws: one scene (card_scene.resolve).
            scope = card_scene.resolve(context)
            scope.shown_in(context.window)
            launch_view.require(context.window, scope.view_layer())   # It aims at what that view layer shows.
            self.target, self.made = self._target_light(context, scope.view_layer(), scope.active())
            scope.take([self.target])   # Held by identity: checked in its scene before every write (``_held``).
        except (light_spec.LightError, card_scene.Refused) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        from .card_identity import Ref
        self.scope, self.light_ref = scope, Ref(self.target)   # The tool ends if its view stops drawing its scene.
        data = self.target.data
        self.saved = (self.target.matrix_world.copy(), data.energy, light_system.size_of(data))
        self.caster_point = _casters(context, self.target)
        self.hit = self.placed = None
        self.distance_now = None
        self._handle = bpy.types.SpaceView3D.draw_handler_add(self._draw, (), "WINDOW", "POST_VIEW")
        context.window_manager.modal_handler_add(self)
        from . import card_host
        self.card = light_place_card.PlaceCard(iface_(MODE_LABELS[self.mode], "Angelo"))
        card_host.request(self.card, scope=scope)   # Director has no status bar: the keys are on the card too.
        card_host.pump(lambda: True)
        self._status(context)
        return {"RUNNING_MODAL"}

    def _show(self, context):
        """The hint card's live values: the mode, the distance in the scene's units and the power."""
        from . import card_host
        if not card_host.is_active("light_place"):
            return
        distance = power = ""
        if self.placed is not None:
            units = context.scene.unit_settings
            length = (self.placed[0] - self.placed[1]).length
            distance = bpy.utils.units.to_string(units.system, "LENGTH", length * units.scale_length, precision=2) \
                if units.system != "NONE" else "%.2f" % length
            distance = distance.replace(".", iface_(".", "Decimal separator"))   # "3,25 m" in German (LS-6).
            data = self.target.data
            power = iface_(SUN_POWER if data.type == "SUN" else POWER, value=format_significant(data.energy))
        self.card.show(iface_(MODE_LABELS[self.mode], "Angelo"), distance, power)
        card_host._redraw()

    def _status(self, context, note=""):
        context.workspace.status_text_set(note or iface_(STATUS, mode=iface_(MODE_LABELS[self.mode], "Angelo"),
                                                         **light_place_card.key_names()))

    def modal(self, context, event):
        if input_policy.overlay_passes(event, context.window_manager):
            return {"PASS_THROUGH"}
        if not input_policy.over_region(event, context.area, context.region):
            return {"PASS_THROUGH"}   # Another editor's pointer event (the Outliner, Properties): theirs, never a keep.
        scene = self.scope.scene
        if scene is None or context.window.scene != scene or context.scene != scene \
                or not launch_view.shows(context.window, self.scope.layer_ref()):   # W-20: never B's geometry (or
            return self._cancel(context)                                             # another layer's) aiming A's light.
        if self._held() is None:   # The light deleted, or now only in another scene: never written again.
            return self._let_go(context)
        context.area.tag_redraw()
        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            return self._cancel(context)
        if event.type == "Z" and (event.ctrl or event.oskey):
            return {"PASS_THROUGH"}
        if event.type == "LEFTMOUSE" and event.alt and _emulate_3_button(context):
            return {"PASS_THROUGH"}
        if event.type == "TAB" and event.value == "PRESS":
            order = [key for key, _l, _w in MODE_ITEMS]
            self.mode = order[(order.index(self.mode) + 1) % len(order)]
            self._update(context)
        elif event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE"}:
            self._wheel(context, event, 1 if event.type == "WHEELUPMOUSE" else -1)
        elif event.type == "MOUSEMOVE":
            origin, direction = _ray(context, event)
            hit = light_system.ray_hit(context.scene, context.evaluated_depsgraph_get(), origin, direction)
            self.hit = (hit[1].copy(), hit[2].copy(), origin.copy()) if hit else None
            if self.hit is None:
                self.placed = None   # Off every surface: a click here keeps nothing (review of b84e839c987).
            self._update(context)
        # Only the person's click keeps it: a holding tool takes the window's keys ahead of the chat, so a Return
        # typed for the chat (or sent while an agent's script had opened the tool) must never place a light
        # (test_native_holding_tool_confirms, "pointer only").
        elif event.type == "LEFTMOUSE" and event.value == "PRESS":
            # Placed by the surface under the press itself, never the last hover's (the view may have moved under
            # the pointer since: a trackpad pan): nothing there, nothing kept.
            origin, direction = _ray(context, event)
            hit = light_system.ray_hit(context.scene, context.evaluated_depsgraph_get(), origin, direction)
            self.hit = (hit[1].copy(), hit[2].copy(), origin.copy()) if hit else None
            self.placed = None
            self._update(context)
            if self.placed is None:
                return {"RUNNING_MODAL"}
            self._end(context)
            return {"FINISHED"}
        elif event.type in {"MIDDLEMOUSE", "TRACKPADPAN", "TRACKPADZOOM"} or event.type.startswith(("NUMPAD_", "NDOF_")):
            return {"PASS_THROUGH"}   # The view still turns while placing.
        return {"RUNNING_MODAL"}

    def _wheel(self, context, event, step):
        data = self.target.data
        if event.ctrl:
            data.energy = light_spec.stops(data.energy, step * STEP_STOPS)
        elif event.shift:
            light_system.scale_size(data, STEP_SIZE ** step)
        else:
            current = self.distance_now or (self.target.matrix_world.translation - (self.hit[0] if self.hit
                                                                                   else Vector())).length or 3.0
            self.distance_now = current / STEP_DISTANCE ** step   # Wheel up: nearer, like zooming in.
            if not event.alt and data.type != "SUN":   # The light on the point stays the same (inverse square).
                data.energy = light_spec.keep_irradiance(data.energy, current, self.distance_now)
        self._update(context)

    def _update(self, context):
        """Place by the hover at the current distance. Power changes only by the wheel (``_wheel``): moving over the
        surface keeps the distance, so the light on whatever the pointer is on stays as it was."""
        if self.hit is None:
            self._show(context)   # Tab before the pointer finds a surface still shows the new mode.
            return
        point, normal, viewer = self.hit
        start = NEW_DISTANCE if self.made else (self.saved[0].translation - point).length
        distance = self.distance_now or start or NEW_DISTANCE
        try:
            light_system.place(self.target, self.mode, point, normal, distance, viewer, self.caster_point,
                               keep=False)
        except light_spec.LightError as error:
            self.placed = None   # No valid placement at this point: a click keeps nothing.
            self._status(context, iface_("{why} | Tab mode | Esc cancel", why=str(error)))
            return
        self.distance_now = distance
        self.placed = (self.target.matrix_world.translation.copy(), Vector(point), Vector(normal))
        self._status(context)
        self._show(context)

    def _held(self):
        """The light being placed, by identity, while the launch's scene holds it (``Scope.check``): a light unlinked
        from that scene in the Outliner is another scene's now (W-20 r2 MUST-3). Sets ``target``; else None."""
        light = self.light_ref.get()
        if light is None or self.scope.check() is not None or not self.scope.holds(light):
            return None
        self.target = light
        return light

    def _let_go(self, context):
        """End without writing a light that left the scene or was deleted: the person's own change stands."""
        from .card_identity import ELSEWHERE, GONE
        self.placed = None
        self._end(context)
        gone = self.light_ref.get() is None
        self.report({"WARNING"}, iface_(GONE if gone else ELSEWHERE, name=self.light_ref.name))
        return {"CANCELLED"}

    def cancel(self, context):
        """Blender ends the tool itself (its window closes, a file opens): handler, card and status go, the light it
        made goes and a moved light goes back, as Esc does; data a file load has freed is left alone."""
        try:
            self._cancel(context)
        except ReferenceError:
            pass

    def _cancel(self, context):
        matrix, energy, size = self.saved
        self._end(context)
        if self._held() is None:   # Deleted or now another scene's: nothing to put back here.
            return {"CANCELLED"}
        if self.made:
            _remove(self.target)
        else:
            self.target.matrix_world = matrix
            self.target.data.energy = energy
            light_system.scale_size(self.target.data, size / max(light_system.size_of(self.target.data), 1e-9))
        return {"CANCELLED"}

    def _end(self, context):
        from . import card_host
        if card_host.is_active("light_place"):
            card_host.close("done")
        if self._handle is not None:
            bpy.types.SpaceView3D.draw_handler_remove(self._handle, "WINDOW")
            self._handle = None
        if context.workspace is not None:
            context.workspace.status_text_set(None)
        if context.area is not None:
            context.area.tag_redraw()

    def _draw(self):
        if self.placed is None:
            return
        location, point, normal = self.placed
        shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
        gpu.state.blend_set("ALPHA")
        shader.uniform_float("lineWidth", 1.5)
        shader.uniform_float("color", ui_tokens.TEAL_SOFT)
        batch_for_shader(shader, "LINES", {"pos": [location, point]}).draw(shader)
        radius = max((location - point).length * 0.04, 1e-3)
        side = normal.orthogonal().normalized()
        other = normal.cross(side)
        ring = [point + normal * 1e-3 + (side * math.cos(a) + other * math.sin(a)) * radius
                for a in (2 * math.pi * i / RING for i in range(RING + 1))]
        shader.uniform_float("lineWidth", 2.0)
        shader.uniform_float("color", ui_tokens.TEAL)
        batch_for_shader(shader, "LINE_STRIP", {"pos": ring}).draw(shader)
        gpu.state.blend_set("NONE")


CLASSES = (ANGELO_OT_light_place,)


def _emulate_3_button(context):
    inputs = getattr(getattr(context, "preferences", None), "inputs", None)
    return bool(getattr(inputs, "use_mouse_emulate_3_button", False))


def _remove(light):
    """A light the tool made, object and data."""
    data = light.data
    bpy.data.objects.remove(light)
    if data.users == 0:
        bpy.data.lights.remove(data)
