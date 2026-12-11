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
import gpu
import numpy as np
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, FloatProperty, FloatVectorProperty,
                       IntProperty, StringProperty)
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader

from . import decal, decal_geometry as geo, decal_images, decal_material, decal_ops, decal_preview, decal_sources
from . import live_target
from . import decal_spec
from . import decal_props, decal_verify
from . import input_policy, ui_tokens, wrapped_op_budget
from .refusal_codes import RefusalError
from .ui_text import iface_, join, n_, plural_

TITLE = n_("Decals")
WHY = n_("Stick labels, panel lines, bolts and wear on any surface, no UVs needed")
NEEDS_MESH = n_("Decals need an active mesh in Object Mode")
STATUS = n_("{item}: click a surface to place | Wheel: size | Ctrl and wheel: rotate | Esc: done")
SHOWN_AS_RENDERED = n_("Material Preview shows the decals as they render")
KEPT_AS_THEY_WERE = n_("Kept as they were (their pictures or materials can't be used now): {names}")
FACES_AWAY = n_("That surface faces away from the decal: place it on the side you see")
SCALE_STEP, TURN_STEP = 1.1, math.radians(15.0)
MIN_SIZE = 1e-5   # Metres: as decal._sizes_ok.
PREVIEW_ALPHA = 0.75
placing = [0]   # Hand tools running now (the GUI suite waits on it; every way a tool ends lowers it).


class _Miss(Exception):
    """A click whose copy projected no face (``decal.make``): its transaction leaves nothing."""


def title(item):
    """An item's name as shown: a library item's translated, a picture's name as it is (the person's own)."""
    return item.title if item.image else iface_(item.title)


def _measure(host, decals):
    graph = bpy.context.evaluated_depsgraph_get()
    return {"host": decal_verify.host_facts(host), "decals": [decal_verify.decal_facts(obj, graph) for obj in decals]}


def run(host, parameters, facing=None):
    """Place what ``parameters`` (the operator's, as plain values) describe on ``host``; returns (decals, checks,
    reasons for copies that found no surface). Raises ``decal_spec.Refused`` (also when no copy found a surface), or
    ``RefusalError`` (LIMIT_EXCEEDED) for more copies on this host than one turn places (``decal_ops.BOUND``); a
    refusal leaves the file as it was (``decal_images.transaction``). ``facing``: a drop's view side
    (``decal.seat``), never an operator parameter."""
    material = parameters.get("material") or ""   # Checked before any picture is read: exactly one of that name.
    if material:
        decal_material.material_named(material)
    with decal_images.transaction():   # A refusal anywhere leaves the file as it was (marks included).
        spec = decal_spec.validate(decal_ops.to_spec(parameters), own=decal_images.own_item)
        spec["facing"] = tuple(facing) if facing is not None and spec["at"] is not None else None
        declaration = decal_ops.WRAPPED_OPS[0]
        if declaration["input_bound"]:
            triangles = decal.triangle_count(host)   # Never a whole surface read just to refuse (review N-4).
            wrapped_op_budget.admit(declaration, decal_ops.measured(decal_spec.copies(spec), triangles), parameters)
        before = {"host": decal_verify.host_facts(host), "decals": []}
        made = decal.place(host, spec)
        if not any(obj is not None for obj, _reason in made):   # Nothing placed is a refusal, never a success.
            raise decal_spec.Refused("no decal found a surface: %s" % made[0][1] if made else "no decal was asked for")
    decals = [obj for obj, _ in made if obj is not None]
    after = _measure(host, decals)
    checks = decal_ops.placement_checks(parameters, before, after)
    for obj, facts in zip(decals, after["decals"]):
        obj.angelo_decal.facts = json.dumps({"facts": facts, "checks": decal_ops.decal_checks(facts)},
                                            sort_keys=True)
    return decals, checks, [reason for _, reason in made if reason]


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

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def _parameters(self):
        values = {name: (list(getattr(self, name)) if isinstance(schema.get("default"), list) else getattr(self, name))
                  for name, schema in decal_ops.PARAMETERS["properties"].items() if name != "images"}
        values["images"] = [entry.name for entry in self.images]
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
        try:   # The picture under the pointer: drawn by the GPU only, made here (never in the draw).
            self.preview = decal_preview.texture(self.item, 256)[0]
        except (ImportError, RuntimeError, ValueError):   # No GPU in a background run: the outline alone.
            self.preview = None
        self._handle = bpy.types.SpaceView3D.draw_handler_add(self._draw, (), "WINDOW", "POST_VIEW")
        context.window_manager.modal_handler_add(self)
        placing[0] += 1
        context.workspace.status_text_set(iface_(STATUS, item=title(self.item)))
        return {"RUNNING_MODAL"}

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
        if self.item.image:   # This very picture (its name may be shared): the item already resolved.
            return decal_spec.validate({"images": [self.item.image]}, own=lambda *_: self.item)
        return decal_spec.validate({"decal": self.item.id})

    def _end(self, context):
        self._teardown(context)
        # Each click already pushed its own Undo step; FINISHED would push one more (the operator's UNDO option),
        # so the first Ctrl+Z would undo nothing a person can see.
        return {"CANCELLED"}

    def cancel(self, context):
        """Blender ends the tool itself (a load, its window or area closing, the add-on unregistering)."""
        self._teardown(context)

    def _restore_shading(self, context, area_uid, prev_shading):
        """Restore the viewport shading mode changed by ``_show_as_rendered`` if still in Material Preview."""
        from . import live_windows
        space = None
        area = getattr(context, "area", None)
        if area is not None and getattr(area, "session_uid", None) == area_uid:
            space = getattr(context, "space_data", None) or getattr(getattr(area, "spaces", None), "active", None)
        if space is None:
            wm = getattr(bpy.context, "window_manager", None)
            for _win, candidate in (live_windows.window_areas(wm) if wm is not None else ()):
                if getattr(candidate, "session_uid", None) == area_uid:
                    space = getattr(getattr(candidate, "spaces", None), "active", None)
                    break
        if space is not None and getattr(space, "type", None) == "VIEW_3D" \
                and getattr(getattr(space, "shading", None), "type", None) == "MATERIAL":
            space.shading.type = prev_shading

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

    def _hover(self, context, event):
        region, view = context.region, context.region_data
        xy = (event.mouse_region_x, event.mouse_region_y)
        origin = view3d_utils.region_2d_to_origin_3d(region, view, xy)
        direction = view3d_utils.region_2d_to_vector_3d(region, view, xy)
        graph = context.evaluated_depsgraph_get()
        start = origin
        for _ in range(16):   # Step past decals (they sit on their hosts) to the surface itself.
            found, location, normal, _index, obj, _matrix = context.scene.ray_cast(graph, start, direction)
            if not found:
                self.hit = None
                return
            if obj.type == "MESH" and not obj.angelo_decal.is_decal:
                if normal.dot(direction) > 0:
                    normal = -normal
                self.hit = (obj, np.array(location), np.array(normal.normalized()))
                if not self.scale:
                    diagonal = decal.surface(obj, graph).diagonal
                    self.scale = self._clamped(decal_spec.default_size(self.item, diagonal)[1])
                return
            start = location + direction * 1e-5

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
            return {"RUNNING_MODAL"}
        if event.type in {"MIDDLEMOUSE", "WHEELUPMOUSE", "WHEELDOWNMOUSE", "TRACKPADPAN", "TRACKPADZOOM"} or \
                event.type.startswith(("NUMPAD_", "NDOF_")):
            return {"PASS_THROUGH"}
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
        region = bpy.context.region
        region_uid = getattr(self, "_region_uid", None)
        if self.hit is None or region is None or (region_uid is not None and getattr(region, "session_uid", None) != region_uid):
            return
        matrix = self._box()
        corners = [matrix[:3, :3] @ np.array((x, y, 0.0)) + matrix[:3, 3]
                   for x, y in ((-0.5, -0.5), (0.5, -0.5), (0.5, 0.5), (-0.5, 0.5), (-0.5, -0.5))]
        lift = matrix[:3, 2] / max(np.linalg.norm(matrix[:3, 2]), 1e-30) * 1e-3 * self.scale
        gpu.state.blend_set("ALPHA")
        if self.preview is not None:   # The decal itself, translucent, flat on the surface's tangent plane.
            image = gpu.shader.from_builtin("IMAGE_COLOR")
            quad = [tuple(c + lift) for c in corners[:4]]
            image.uniform_sampler("image", self.preview)
            image.uniform_float("color", (1.0, 1.0, 1.0, PREVIEW_ALPHA))
            batch_for_shader(image, "TRI_FAN", {"pos": quad,
                                                "texCoord": ((0, 0), (1, 0), (1, 1), (0, 1))}).draw(image)
        shader = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
        shader.uniform_float("viewportSize", (region.width, region.height))
        shader.uniform_float("lineWidth", 2.0)
        shader.uniform_float("color", ui_tokens.TEAL)
        batch_for_shader(shader, "LINE_STRIP", {"pos": [tuple(c + lift) for c in corners]}).draw(shader)
        gpu.state.blend_set("NONE")


class ANGELO_OT_decal_project_again(bpy.types.Operator):
    bl_idname = "angelo.decal_project_again"
    bl_label = "Project Decals Again"
    bl_description = ("Conform the selected decals to their hosts again and take up changes to the hosts' "
                      "materials")
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return any(obj.angelo_decal.is_decal for obj in context.selected_objects)

    def execute(self, context):
        """Rebuild the chosen decals and every decal sharing their hosts' materials from the hosts' current materials.
        The old shared materials are set aside (never reused) and removed only once no decal uses them: a decal whose
        rebuild is refused (its picture's file missing, a named material gone) keeps the materials it had."""
        chosen = [obj for obj in context.selected_objects if obj.angelo_decal.is_decal]
        hosts = {obj.angelo_decal.host for obj in chosen if obj.angelo_decal.host is not None}
        old = []
        for host in hosts:
            decal.forget(host.session_uid)
            for material in bpy.data.materials:   # This host's, by identity (never its name: another may have it),
                key = material.get(decal_material.KEY, "")   # and as made (one the person changed is theirs).
                if key.startswith("host|") and (decal_material._bound(material) or {}).get("host") == host \
                        and decal_material.unchanged(material):
                    old.append(material)
        failed = []
        decal_material.EXCLUDED.update(material.session_uid for material in old)   # Set aside: the rebuild makes its
        try:                                                                       # own; their marks stay as they are.
            for obj in set(chosen) | {d for host in hosts for d in decal.decals_of(host)}:   # All that shared them.
                if obj.angelo_decal.image is not None and decal_images.item_of(obj) is None:
                    failed.append(obj.name)   # Its picture can't be drawn now: it keeps what it has.
                    continue
                try:
                    with decal_images.transaction():
                        decal_props.refit(obj)   # A Host edit not yet applied must land on faces, or it is put back.
                except decal_spec.Refused as error:   # Named with its reason where it has one in the person's language.
                    failed.append("%s (%s)" % (obj.name, error.shown) if getattr(error, "shown", None) else obj.name)
                    print("Angelo decal: %s kept as it was: %s" % (obj.name, error))
        finally:
            decal_material.EXCLUDED.difference_update(material.session_uid for material in old)
        for material in old:   # Removed only once unused and still as made.
            if material.users == 0 and decal_material.unchanged(material):
                bpy.data.materials.remove(material)
        if failed:
            failed_names = ", ".join(sorted(failed))
            self.report({"WARNING"}, iface_(KEPT_AS_THEY_WERE, names=failed_names))
        return {"FINISHED"}


CLASSES = (ANGELO_OT_decal_place, ANGELO_OT_decal_project_again)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
