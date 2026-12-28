# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Decals by hand and by program: ``angelo.decal_place`` (doc/angelo/decals.rst).

* **By hand** (INVOKE, 3D viewport, Object Mode; started from the Decals card): the chosen library item follows the
  pointer over any mesh, outlined on the surface; click places it (one Undo step each) and stays for the next;
  the wheel scales it, Ctrl+wheel turns it; Esc or right click ends. The view still orbits and pans.
* **By program** (EXEC_DEFAULT: scripts and the agent's ``decal_place``): the properties describe a placement on
  the active mesh (``decal_ops.PARAMETERS``, ``decal_spec.validate``); each decal is measured and checked
  (``decal_verify``, ``decal_ops``) and the checks are stored on it as JSON (``angelo_decal.facts``), so a script
  reads what was verified. A refused placement makes nothing.

``angelo.decal_project_again`` re-conforms the selected decals and refreshes their materials from the hosts' (after
the host's material was edited). Moving, turning and scaling a decal with Blender's own tools needs neither.
"""

import json
import math

import bpy
import numpy as np
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, FloatProperty, FloatVectorProperty,
                       IntProperty, StringProperty)

from . import (decal, decal_edit_ops, decal_geometry as geo, decal_images, decal_material, decal_ops, decal_preview,
               decal_props, decal_sources, decal_spec, decal_tool_draw, decal_verify, input_policy,
               live_target, wrapped_op_budget)
from .decal_edit_ops import ANGELO_OT_decal_project_again, _measure, run  # noqa: F401  Split for 500-line budget.
from .decal_tool_draw import CONFORM_BORDER_COLOR, PREVIEW_ALPHA  # noqa: F401  Re-exported for callers.
from .refusal_codes import RefusalError
from .ui_text import iface_, join, n_, plural_

TITLE = n_("Decals")
WHY = n_("Stick labels, panel lines, bolts and wear on any surface, no UVs needed")
NEEDS_MESH = n_("Decals need an active mesh in Object Mode")
STATUS = n_("{item} ({mode}): click to place | Wheel: size | Ctrl+Wheel: rotate | C/W: Planar/Conform | [/]: Angle | Shift+[/]: Crease | Alt+[/]: Fade | Esc: done")
SHOWN_AS_RENDERED = n_("Material Preview shows the decals as they render")
FACES_AWAY = n_("That surface faces away from the decal: place it on the side you see")
SCALE_STEP, TURN_STEP = 1.1, math.radians(15.0)
MIN_SIZE = 1e-5   # Metres: as decal._sizes_ok.
placing = [0]   # Hand tools running now (the GUI suite waits on it; every way a tool ends lowers it).


class _Miss(Exception):
    """A click whose copy projected no face (``decal.make``): its transaction leaves nothing."""


def title(item):
    """An item's name as shown: a library item's translated, a picture's name as it is (the person's own)."""
    return item.title if item.image else iface_(item.title)


def _emulate_3_button(context):
    inputs = getattr(getattr(context, "preferences", None), "inputs", None)
    return bool(getattr(inputs, "use_mouse_emulate_3_button", False))


def _show_as_rendered(operator, context):
    """A Solid or Wireframe 3D view draws no images: it shows the decals as they will render (Material Preview) while
    placing and says so; the hand tool restores the prior shading on exit."""
    if show_as_rendered(getattr(context, "space_data", None)):
        operator.report({"INFO"}, iface_(SHOWN_AS_RENDERED))


def show_as_rendered(space):
    """Switch a Solid or Wireframe 3D view to Material Preview; whether it did."""
    if space is not None and space.type == 'VIEW_3D' and space.shading.type in {'SOLID', 'WIREFRAME'}:
        space.shading.type = 'MATERIAL'
        return True
    return False


class ANGELO_OT_decal_place(bpy.types.Operator):
    bl_idname = "angelo.decal_place"   # IDENTITY: a literal, as every Angelo operator.
    bl_label = "Place Decal"
    bl_description = "Place a decal from the library on the active mesh's surface; it conforms, no UVs needed"
    bl_options = {"REGISTER", "UNDO"}

    decal: StringProperty(name="Decal", default="warning_sign",
                          description="A library id or a few words naming one")
    towards: FloatVectorProperty(name="Towards", size=3, default=(0.0, 0.0, 1.0),
                                 description="Place on the surface seen from this direction")
    use_at: BoolProperty(name="Use Point", default=False)
    at: FloatVectorProperty(name="At", size=3, subtype='XYZ', unit='LENGTH')
    offset: FloatVectorProperty(name="Offset", size=2, unit='LENGTH',
                                description="Along the surface: level, then up")
    rotation: FloatProperty(name="Rotation", subtype='ANGLE')
    size: FloatVectorProperty(name="Size", size=2, min=0.0, unit='LENGTH',
                              description="Width and height; 0 uses the item's shape at a tenth of the host")
    depth: FloatProperty(name="Depth", min=0.0, unit='LENGTH',
                         description="How far through curvature it reaches; 0 is half its larger side")
    opacity: FloatProperty(name="Opacity", min=0.0, max=1.0, default=1.0, subtype='FACTOR')
    finish: EnumProperty(name="Finish", items=(('AUTO', "Item's Own", ""), ('HOST', "Host's Finish", ""),
                                               ('OWN', "Own Finish", "")), default='AUTO')
    material: StringProperty(name="Material", description="Material decals: a material in this file")
    columns: IntProperty(name="Columns", min=1, max=decal_spec.MAX_COPIES, default=1)
    rows: IntProperty(name="Rows", min=1, max=decal_spec.MAX_COPIES, default=1)
    spacing: FloatVectorProperty(name="Spacing", size=2, min=0.0, unit='LENGTH')
    images: CollectionProperty(type=bpy.types.OperatorFileListElement, name="Pictures",
                               description="Pictures in this file used instead of a library decal, by name")
    use: EnumProperty(name="Use", items=decal_props.USE_CHOICES, default='AUTO')
    mask: EnumProperty(name="Mask", items=decal_props.MASKS, default='AUTO')
    density: FloatProperty(name="Pixel Density", min=0.0, max=1e7, default=0.0,
                           description="Pictures: pixels a metre; 0 sizes them from the host")
    projection: EnumProperty(
        name="Projection",
        items=getattr(decal_props, "PROJECTIONS", (
            ('PLANAR', "Planar", "Box projection onto flat or gently curved surfaces"),
            ('CONFORM', "Conform Wrap", "Isometric surface unfolding for pipes, bottles and corrugated walls"),
        )),
        default='PLANAR',
        description="Planar box projection or Conform isometric surface unfolding",
    )
    angle: FloatProperty(name="Wrap Angle", min=0.0, max=180.0, soft_min=15.0, default=0.0,
                         precision=1, step=100,
                         description="Faces turned further than this are left out (0 = auto: 80° Planar, 175° Conform)")
    crease: FloatProperty(name="Crease Stop", min=0.0, max=180.0, default=75.0, precision=1, step=100,
                          description="Conform Wrap: stop wrapping across edges sharper than this angle (degrees)")
    fade: FloatProperty(name="Facing Fade", min=0.0, max=180.0, soft_max=60.0, default=0.0,
                        precision=1, step=100,
                        description="Softly fade out over the last N degrees before the angle limit (0 = crisp)")
    roughness: FloatProperty(name="Roughness", min=0.0, max=1.0, default=decal_spec.DEFAULT_ROUGHNESS,
                             subtype='FACTOR', precision=2,
                             description="Own Finish image decals: surface roughness override (0..1)")
    normal_strength: FloatProperty(name="Normal Strength", min=0.0, max=10.0, soft_max=2.0,
                                   default=decal_spec.DEFAULT_NORMAL_STRENGTH, precision=2,
                                   description="Relief decals: normal-map intensity (0..10)")

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.prop(self, "decal")
        try:
            item = self._chosen()
        except (decal_spec.Refused, ValueError, RuntimeError):
            item = None
        if len(self.images) or self.decal.startswith("image:"):
            layout.prop(self, "use")
            layout.prop(self, "mask")
        layout.prop(self, "projection", expand=True)
        ang_lbl = iface_("Wrap Angle") if self.projection == 'CONFORM' else iface_("Max Facing Angle")
        layout.prop(self, "angle", text=ang_lbl, translate=False)
        if self.projection == 'CONFORM':
            layout.prop(self, "crease")
        layout.prop(self, "fade")
        layout.prop(self, "size")
        layout.prop(self, "rotation")
        layout.prop(self, "opacity", slider=True)
        if item is None or item.kind == "IMAGE":
            layout.prop(self, "finish")
            if self.finish == 'OWN':
                layout.prop(self, "roughness", slider=True)
        if item is not None and item.kind == "NORMAL":
            layout.prop(self, "normal_strength")
        if item is not None and item.kind == "MATERIAL":
            layout.prop(self, "material")
        layout.prop(self, "columns")
        layout.prop(self, "rows")

    def _parameters(self):
        values = {name: (list(getattr(self, name)) if isinstance(schema.get("default"), list) else getattr(self, name))
                  for name, schema in decal_ops.PARAMETERS["properties"].items() if name != "images"}
        values["images"] = [entry.name for entry in self.images]
        if self.angle <= 0.0 or not self.properties.is_property_set("angle"):
            values.pop("angle", None)
        if not self.properties.is_property_set("roughness"):
            values.pop("roughness", None)
        if not self.properties.is_property_set("normal_strength"):
            values.pop("normal_strength", None)
        return values

    def execute(self, context):
        host = context.active_object
        if host is not None and host.angelo_decal.is_decal:
            host = host.angelo_decal.host
        if host is None or host.type != "MESH" or host.mode != "OBJECT" \
                or not live_target.holds(context.view_layer.objects, host):   # In this view layer, as placed.
            self.report({"ERROR"}, iface_(NEEDS_MESH))
            return {"CANCELLED"}
        try:
            decals, checks, missed = run(host, self._parameters())
        except (decal_spec.Refused, RefusalError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        for obj in context.selected_objects:
            obj.select_set(False, view_layer=context.view_layer)
        for obj in decals:
            if live_target.holds(context.view_layer.objects, obj):
                obj.select_set(True, view_layer=context.view_layer)
        if decals:
            if live_target.holds(context.view_layer.objects, decals[-1]):
                context.view_layer.objects.active = decals[-1]
        failed = [c for c in checks if not c["passed"]]
        for reason in missed:
            self.report({"WARNING"}, reason)
        self.report({"WARNING"} if failed else {"INFO"},
                    join([plural_(len(decals), "{count} decal placed", "{count} decals placed")]
                         + ([plural_(len(failed), "{count} check failed", "{count} checks failed")]
                            if failed else [])))
        return {"FINISHED"}

    # -- by hand ---------------------------------------------------------------------------------------------
    def invoke(self, context, event):
        if context.area is None or context.area.type != "VIEW_3D":
            return self.execute(context)
        from . import card_scene, launch_view
        try:   # It places on what its view draws: never under an override to another scene or view layer.
            launch_view.require(context.window, context.view_layer)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        try:
            if self.use != "AUTO" and decal_sources.check_choice(self.use, self.mask):   # Before any picture is read.
                raise decal_spec.Refused(decal_sources.check_choice(self.use, self.mask))
            with decal_images.transaction():   # Marks a refused choice wrote are put back.
                self.item = self._chosen()
                if self.item.image:
                    decal_images.check(decal_images.image_of(self.item))   # A missing picture stops here.
        except decal_spec.Refused as error:
            self.report({"ERROR"}, decal_spec.shown_text(error))   # The person's own tool: in their language.
            return {"CANCELLED"}
        space = getattr(context, "space_data", None)
        prev_shading = getattr(getattr(space, "shading", None), "type", None)
        _show_as_rendered(self, context)
        switched = prev_shading in {"SOLID", "WIREFRAME"} and getattr(getattr(space, "shading", None), "type", None) == "MATERIAL"
        self._shading_restore = (context.area.session_uid, prev_shading) if switched else None
        # The scene and view layer the tool started in, by identity: it hovers and places only there, on what its
        # view draws (W-20 r2 MUST-3, r1 MUST-3). A window switched to another scene or view layer, or that scene
        # deleted, ends the tool before any ray cast or placement.
        self._scene = live_target.scene_ref(context.scene)
        self._layer = live_target.view_layer_ref(context.view_layer)
        self._region_uid = getattr(context.region, "session_uid", None)
        self.hit = None              # (host, point, normal)
        self.scale = 0.0             # The decal's height in metres; 0 until the first surface sets it.
        self.turn = self.rotation
        self.count = 0
        if self.angle <= 0.0:
            self.angle = decal_spec.DEFAULT_CONFORM_ANGLE if self.projection == "CONFORM" else decal_spec.DEFAULT_ANGLE
        self._preview_cache = decal_tool_draw.HoverPreviewCache()
        self._preview_data = (None, None, None)
        try:   # The picture under the pointer: drawn by the GPU only, made here (never in the draw).
            self.preview = decal_preview.texture(self.item, 256)[0]
        except (ImportError, RuntimeError, ValueError):   # No GPU in a background run: the outline alone.
            self.preview = None
        self._handle = bpy.types.SpaceView3D.draw_handler_add(self._draw, (), "WINDOW", "POST_VIEW")
        context.window_manager.modal_handler_add(self)
        placing[0] += 1
        self._update_status(context)
        return {"RUNNING_MODAL"}

    def _sync_session(self):
        from . import decal_card
        decal_card.SESSION["projection"] = self.projection
        decal_card.SESSION["angle"] = float(self.angle)
        decal_card.SESSION["crease"] = float(self.crease)
        decal_card.SESSION["fade"] = float(self.fade)

    def _update_status(self, context):
        fade_part = f" · {iface_('Fade')} {int(round(self.fade))}°" if self.fade > 0.5 else ""
        if self.projection == "CONFORM":
            mode = f"{iface_('Conform')} {int(round(self.angle))}° / {iface_('Crease')} {int(round(self.crease))}°{fade_part}"
        else:
            mode = f"{iface_('Planar')} {int(round(min(self.angle, 89.9)))}°{fade_part}"
        context.workspace.status_text_set(iface_(STATUS, item=title(self.item), mode=mode))

    def _chosen(self):
        """The item the hand tool places: the first picture named, a picture id (``image:<id>``, the card's), a
        library id or words (the first library item when the words match none). A picture that cannot be drawn
        (missing, too large, deleted) raises ``Refused``: the tool never places something else instead."""
        if len(self.images):
            item = decal_images.own_item(self.images[0].name, self.use, self.mask)
            if item is None:
                raise decal_spec.Refused("no image named %r in this file" % self.images[0].name)
            return item
        if self.decal.startswith("image:"):
            item = decal_images.item_for(self.decal)
            if item is None:
                raise decal_spec.Refused("that picture is no longer in this file")
            return item
        return decal_spec.resolve(self.decal) or decal_spec.LIBRARY[0]

    def _spec(self):
        cap = 89.9 if self.projection == "PLANAR" else 180.0
        raw = float(self.angle) if self.angle > 0.0 else (175.0 if self.projection == "CONFORM" else 80.0)
        ang = min(raw, cap)
        extra = {
            "projection": self.projection,
            "angle": ang,
            "crease": float(self.crease),
            "fade": min(float(self.fade), ang),
            "opacity": float(self.opacity),
            "finish": None if self.finish == "AUTO" else self.finish,
            "material": self.material,
        }
        if self.properties.is_property_set("roughness"):
            extra["roughness"] = float(self.roughness)
        if self.properties.is_property_set("normal_strength"):
            extra["normal_strength"] = float(self.normal_strength)
        if self.item.image:   # This very picture (its name may be shared): the item already resolved.
            return decal_spec.validate({"images": [self.item.image], **extra}, own=lambda *_: self.item)
        return decal_spec.validate({"decal": self.item.id, **extra})

    def _end(self, context):
        self._teardown(context)
        # Each click already pushed its own Undo step; FINISHED would push one more (the operator's UNDO option),
        # so the first Ctrl+Z would undo nothing a person can see.
        return {"CANCELLED"}

    def cancel(self, context):
        """Blender ends the tool itself (a load, its window or area closing, the add-on unregistering)."""
        self._teardown(context)

    def _restore_shading(self, context, area_uid, prev_shading):
        decal_tool_draw.restore_shading(context, area_uid, prev_shading)

    def _teardown(self, context):
        """Remove what ``invoke`` added, once, whatever ended the tool; a window or area that has gone is fine."""
        handle, self._handle = getattr(self, "_handle", None), None
        if handle is None:
            return
        bpy.types.SpaceView3D.draw_handler_remove(handle, "WINDOW")
        placing[0] = max(0, placing[0] - 1)
        restore, self._shading_restore = getattr(self, "_shading_restore", None), None
        if restore is not None:
            self._restore_shading(context, *restore)
        workspace = getattr(context, "workspace", None)
        if workspace is not None:
            workspace.status_text_set(None)
        area = getattr(context, "area", None)
        if area is not None:
            area.tag_redraw()

    def _refresh_preview(self, force=False):
        if self.hit is None or self.projection != "CONFORM" or not self.scale:
            self._preview_data = (None, None, None)
            return
        host = self.hit[0]
        if len(host.data.polygons) > decal_tool_draw._PREVIEW_MAX_HOST_TRIS:
            self._preview_data = (None, None, None)
            return
        self._preview_data = self._preview_cache.get(host, self._box(), self.angle, self.crease, self.scale, force=force)

    def _hover(self, context, event):
        hit = decal_tool_draw.hover_raycast(context, event, self.projection)
        if hit is None:
            self.hit = None
            self._preview_data = (None, None, None)
            return
        obj, loc, nrm, diagonal = hit
        self.hit = (obj, loc, nrm)
        if not self.scale:
            self.scale = self._clamped(decal_spec.default_size(self.item, diagonal)[1])
        self._refresh_preview(force=False)

    def _clamped(self, height):
        """``height`` within the sizes every placement takes (``decal._sizes_ok``), on both sides of the picture."""
        aspect = max(self.item.aspect, 1e-9)
        low = max(MIN_SIZE, MIN_SIZE / aspect)
        high = min(decal_spec.MAX_SIZE, decal_spec.MAX_SIZE / aspect)
        return min(max(height, low), high)

    def _box(self):
        _host, point, normal = self.hit
        width, height = self.scale * self.item.aspect, self.scale
        return geo.box_matrix(point, geo.frame(point, normal, angle=self.turn), (width, height, max(width, height) / 2))

    def _left_scene(self, context):
        """Why the tool stops, or '': the scene it started in is gone, or its window shows another scene or view
        layer now (``launch_view``)."""
        from . import card_scene, launch_view
        held = self._scene()
        if held is None:
            return iface_(card_scene.SCENE_GONE)
        if context.scene != held:
            return iface_(card_scene.NOT_SHOWN, scene=held.name)
        layer = self._layer()
        try:
            launch_view.require(getattr(context, "window", None), layer)
        except card_scene.Refused as why:
            return str(why)
        return ""

    def modal(self, context, event):
        if input_policy.overlay_passes(event, context.window_manager):
            return {"PASS_THROUGH"}
        left = self._left_scene(context)
        if left:   # Before any hover or placement: never a ray cast into, or a decal on, another scene.
            self.hit = None
            self.report({"WARNING"}, left)
            return self._end(context)
        if not input_policy.over_region(event, context.area, context.region):
            if self.hit is not None:   # The pointer left the view: no outline, and the click is the other editor's.
                self.hit = None
                self._preview_data = (None, None, None)
                context.area.tag_redraw()
            return {"PASS_THROUGH"}
        context.area.tag_redraw()
        if event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS":
            return self._end(context)
        if event.type == "Z" and (event.ctrl or event.oskey):
            return {"PASS_THROUGH"}
        if event.type == "LEFTMOUSE" and event.alt and _emulate_3_button(context):
            return {"PASS_THROUGH"}
        if event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE"} and (event.ctrl or self.hit is not None):
            up = event.type == "WHEELUPMOUSE"
            if event.ctrl:
                self.turn += TURN_STEP if up else -TURN_STEP
            else:
                self.scale = self._clamped(self.scale * (SCALE_STEP if up else 1 / SCALE_STEP))
            self._refresh_preview(force=True)
            return {"RUNNING_MODAL"}
        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE", "TRACKPADPAN", "TRACKPADZOOM"} or \
                event.type.startswith(("NUMPAD_", "NDOF_")):
            return {"PASS_THROUGH"}
        if event.type in {"C", "W"} and event.value == "PRESS" and not (event.ctrl or event.alt or event.oskey or event.shift):
            self.projection = "CONFORM" if self.projection == "PLANAR" else "PLANAR"
            if self.projection == "CONFORM" and abs(self.angle - 80.0) < 1e-3:
                self.angle = 175.0
            elif self.projection == "PLANAR" and self.angle > 89.9:
                self.angle = 80.0
            self.fade = min(self.fade, self.angle)
            self._preview_cache.clear()
            self._refresh_preview(force=True)
            self._sync_session()
            self._update_status(context)
            return {"RUNNING_MODAL"}
        if event.type in {"LEFT_BRACKET", "RIGHT_BRACKET"} and event.value == "PRESS" and not (event.ctrl or event.oskey):
            step_deg = 5.0 if event.alt else 15.0
            delta = step_deg if event.type == "RIGHT_BRACKET" else -step_deg
            if event.alt:
                cap = 180.0 if self.projection == "CONFORM" else 89.9
                self.fade = max(0.0, min(min(self.angle, cap), round(self.fade + delta, 1)))
            elif event.shift and self.projection == "CONFORM":
                self.crease = max(0.0, min(180.0, round(self.crease + delta, 1)))
            else:
                cap = 180.0 if self.projection == "CONFORM" else 89.9
                self.angle = max(1.0, min(cap, round(self.angle + delta, 1)))
                self.fade = min(self.fade, self.angle)
            self._preview_cache.clear()
            self._refresh_preview(force=True)
            self._sync_session()
            self._update_status(context)
            return {"RUNNING_MODAL"}
        if event.type == "MOUSEMOVE":
            self._hover(context, event)
        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            self._hover(context, event)
            if self.hit is not None:
                host = self.hit[0]
                try:
                    with decal_images.transaction():   # Refused or a miss: nothing is left half made.
                        if self.item.image:   # Its picture gone since the tool started: the relink refusal.
                            decal_images.check(decal_images.image_of(self.item))
                        obj = decal.make(host, self.item, self._box(), self._spec())
                        if not len(obj.data.polygons):
                            raise _Miss
                except _Miss:   # The surface faces away from the decal there: nothing placed, nothing kept.
                    self.report({"WARNING"}, iface_(FACES_AWAY))
                    return {"RUNNING_MODAL"}
                except decal_spec.Refused as error:
                    self.report({"ERROR"}, decal_spec.shown_text(error))
                    return self._end(context)
                facts = decal_verify.decal_facts(obj)
                obj.angelo_decal.facts = json.dumps({"facts": facts, "checks": decal_ops.decal_checks(facts)},
                                                    sort_keys=True)
                self.count += 1
                bpy.ops.ed.undo_push(message="Place Decal")   # i18n: undo history entry, named in English
        return {"RUNNING_MODAL"}

    def _draw(self):
        decal_tool_draw.draw_hover_preview(self, getattr(self, "_preview_data", None))


CLASSES = (ANGELO_OT_decal_place, ANGELO_OT_decal_project_again)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
