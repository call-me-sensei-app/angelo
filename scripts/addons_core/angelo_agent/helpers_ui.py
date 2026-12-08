# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Quick Helpers' operators, their + menu row and the wheel's key (doc/angelo/helpers.rst).

The scene operators are Undo-enabled and shared with reviewed scripts: ``helpers_system`` (Set Down, Place Origin,
Line Up, Distribute, Mirror Across), ``helpers_tidy`` (Tidy Mesh) and ``helpers_files`` (Save Version, New Collection,
Solo Collection). The wheel opens on Shift+Q over the 3D view, from Model > Quick Helpers in the chat bar, or from F3.
"""

import bpy

from . import helpers_files, helpers_origin, helpers_save_continue, helpers_scene, helpers_set_down, helpers_system
from . import helpers_tidy, script_confinement
from . import helpers_spec as spec
from .helpers_reports import refusal_text
from .helpers_spec import HelperError
from .input_policy import modal_options
from .ui_text import iface_, list_join, n_, plural_, rpt_

TITLE = n_("Quick Helpers")
WHY = n_("Set down, origin, line up, tidy, mirror, modifiers and more, on a wheel (Shift+Q)")
GLYPH = "helpers"

AXIS_ITEMS = tuple((axis, axis, "") for axis in spec.AXES)
ANCHOR_ITEMS = (("MIN", n_("Lowest"), n_("The side toward minus")), ("CENTER", n_("Center"), ""),
                ("MAX", n_("Highest"), n_("The side toward plus")), ("ORIGIN", n_("Origin"), ""))
# Each list whole, as the translation scanner reads enum items (a literal per item, never a sum of tuples).
TO_SIDE_ITEMS = (("SAME", n_("Same Side"), ""), ("MIN", n_("Lowest"), n_("The side toward minus")),
                 ("CENTER", n_("Center"), ""), ("MAX", n_("Highest"), n_("The side toward plus")),
                 ("ORIGIN", n_("Origin"), ""))
SPACING_ITEMS = (("GAPS", n_("Equal Gaps"), n_("The same empty space between neighbors")),
                 ("MIN", n_("Lowest"), n_("The side toward minus")), ("CENTER", n_("Center"), ""),
                 ("MAX", n_("Highest"), n_("The side toward plus")), ("ORIGIN", n_("Origin"), ""))


def _chosen(operator, context, selection=None):
    """Resolve the complete set of explicit names and the active target through the current scene."""
    names = spec.object_names(operator.objects)
    active = getattr(operator, "active", "")
    wanted = {name: [] for name in names}
    if active:
        wanted.setdefault(active, [])
    if wanted:
        for obj in context.scene.objects:
            if obj.name in wanted:
                wanted[obj.name].append(obj)
        for name, matches in wanted.items():
            if not matches:
                raise HelperError("object_not_in_scene", code="NOT_FOUND", name=name)
            if len(matches) != 1:
                raise HelperError("object_ambiguous", name=name)
    objects = ([wanted[name][0] for name in names] if names else
               list(dict.fromkeys(context.selected_objects if selection is None else selection)))
    target = wanted[active][0] if active else context.active_object
    targets = [*objects, target] if target is not None and hasattr(operator, "active") else objects
    helpers_scene.require_scene_objects(context, targets)
    return objects, target


def _selected(context):
    return list(context.selected_objects)


OBJECTS = bpy.props.StringProperty(name="Objects", default="", options={"SKIP_SAVE", "HIDDEN"},
                                   description=n_("JSON array of names in the current scene. Omit or use [] for the selection"))
ACTIVE = bpy.props.StringProperty(name="Active", default="", options={"SKIP_SAVE", "HIDDEN"},
                                  description="The object to line up with or mirror across (empty: the active one)")


def _done(operator, message):
    operator.report({'INFO'}, message)
    return {'FINISHED'}


def _refused(operator, error):
    operator.report({'ERROR'}, refusal_text(error, report=True))
    return {'CANCELLED'}


class _Helper:
    bl_options = {'REGISTER', 'UNDO'}
    modes = {'OBJECT', 'EDIT_MESH'}

    @classmethod
    def poll(cls, context):
        if context.mode in cls.modes and context.view_layer is not None:
            return True
        cls.poll_message_set(refusal_text(HelperError("helper_context")))
        return False

    def execute(self, context):
        try:
            return self.run(context)
        except HelperError as error:
            return _refused(self, error)
        except RuntimeError as error:
            return _refused(self, HelperError("helper_failed", detail=str(error).strip()))


class ANGELO_OT_set_down(_Helper, bpy.types.Operator):
    bl_idname = "angelo.set_down"
    bl_label = "Set Down"
    bl_description = "Bring each selected object straight down onto the surface below it, or the floor"

    support: bpy.props.EnumProperty(name="Rest On", default="SURFACE", items=(
        ("SURFACE", n_("What Is Below"), n_("The first surface under it; the floor where nothing is")),
        ("FLOOR", n_("Floor"), n_("The floor at Z 0, whatever is between"))))
    origin_to_bottom: bpy.props.BoolProperty(
        name="Origin to Bottom", default=False,
        description="Put each origin at its bottom first, so it sits on the surface")
    objects: OBJECTS

    modes = {'OBJECT'}

    def run(self, context):
        objects, _active = _chosen(self, context)
        receipt = helpers_system.set_down(context, objects, self.support, self.origin_to_bottom)
        if receipt["skipped_supports"]:
            self.report({'WARNING'}, rpt_("Skipped geometry without an evaluated surface from {names}",
                                          names=list_join(receipt["skipped_supports"])))
        items = receipt["objects"]
        if len(items) == 1:
            item = items[0]
            message = n_("{name} rests on the surface below") if item["rests_on"] == "surface" else \
                n_("{name} rests on the floor")
            return _done(self, iface_(message, name=item["object"]))
        return _done(self, plural_(len(items), "{count} object set down", "{count} objects set down"))


class ANGELO_OT_place_origin(_Helper, bpy.types.Operator):
    bl_idname = "angelo.place_origin"
    bl_label = "Place Origin"
    bl_description = "Move each selected object's origin without moving its geometry"

    where: bpy.props.EnumProperty(name="To", default="BOTTOM", items=(
        ("BOTTOM", n_("Bottom"), n_("The middle of its underside")), ("CENTER", n_("Center"), n_("Its bounds' center")),
        ("SELECTION", n_("Selected Points"), n_("The selected points' center (Edit Mode)")),
        ("CURSOR", n_("3D Cursor"), ""), ("WORLD", n_("World Origin"), "")))
    objects: OBJECTS

    def run(self, context):
        selection = context.objects_in_mode if context.mode == "EDIT_MESH" else None
        objects, _active = _chosen(self, context, selection=selection)
        receipt = helpers_system.place_origin(context, objects, self.where)
        return _done(self, plural_(len(receipt["objects"]), "Origin moved on {count} object",
                                   "Origin moved on {count} objects"))


class ANGELO_OT_line_up(_Helper, bpy.types.Operator):
    bl_idname = "angelo.line_up"
    bl_label = "Line Up"
    bl_description = "Line the selected objects up with the active object, the 3D cursor or the world origin"

    target: bpy.props.EnumProperty(name="With", default="ACTIVE", items=(
        ("ACTIVE", n_("Active Object"), ""), ("CURSOR", n_("3D Cursor"), ""), ("WORLD", n_("World Origin"), "")))
    axis_x: bpy.props.BoolProperty(name="X", default=True)
    axis_y: bpy.props.BoolProperty(name="Y", default=True)
    axis_z: bpy.props.BoolProperty(name="Z", default=True)
    anchor: bpy.props.EnumProperty(name="Side", items=ANCHOR_ITEMS, default="CENTER",
                                   description="Which side of each object lines up")
    anchor_to: bpy.props.EnumProperty(name="To Side", default="SAME", items=TO_SIDE_ITEMS,
                                      description="The target's side it lines up with")
    rotation: bpy.props.BoolProperty(name="Match Rotation", default=False)
    scale: bpy.props.BoolProperty(name="Match Scale", default=False)
    objects: OBJECTS
    active: ACTIVE

    modes = {'OBJECT'}

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.prop(self, "target")
        row = layout.row(align=True, heading=iface_("Axes"))
        for name in ("axis_x", "axis_y", "axis_z"):
            row.prop(self, name, toggle=True)
        layout.prop(self, "anchor")
        layout.prop(self, "anchor_to")
        layout.prop(self, "rotation")
        layout.prop(self, "scale")

    def run(self, context):
        axes = [axis for axis, on in zip(spec.AXES, (self.axis_x, self.axis_y, self.axis_z)) if on]
        objects, active = _chosen(self, context)
        receipt = helpers_system.line_up(context, objects, active, self.target, axes,
                                         self.anchor, None if self.anchor_to == "SAME" else self.anchor_to,
                                         self.rotation, self.scale)
        return _done(self, plural_(len(receipt["objects"]), "{count} object lined up", "{count} objects lined up"))


class ANGELO_OT_distribute(_Helper, bpy.types.Operator):
    bl_idname = "angelo.distribute"
    bl_label = "Distribute"
    bl_description = "Spread the selected objects evenly between the outermost two"

    axis: bpy.props.EnumProperty(name="Axis", items=AXIS_ITEMS, default="X")
    anchor: bpy.props.EnumProperty(name="Spacing", default="GAPS", items=SPACING_ITEMS)
    objects: OBJECTS

    modes = {'OBJECT'}

    def run(self, context):
        receipt = helpers_system.distribute(context, _chosen(self, context)[0], self.axis, self.anchor)
        if receipt["anchor"] != receipt["requested_anchor"]:
            return _done(self, rpt_("The span is too crowded for equal gaps. Spaced the centers evenly"))
        return _done(self, plural_(len(receipt["objects"]), "{count} object spread", "{count} objects spread"))


class ANGELO_OT_mirror_across(_Helper, bpy.types.Operator):
    bl_idname = "angelo.mirror_across"
    bl_label = "Mirror Across"
    bl_description = "Mirror the selected objects across the active object, the 3D cursor or the world origin"

    axis: bpy.props.EnumProperty(name="Axis", items=AXIS_ITEMS, default="X")
    centre: bpy.props.EnumProperty(name="Across", default="AUTO", items=(
        ("AUTO", n_("Automatic"), n_("The active object when others are selected, else the world origin")),
        ("ACTIVE", n_("Active Object"), ""), ("CURSOR", n_("3D Cursor"), ""), ("WORLD", n_("World Origin"), "")))
    method: bpy.props.EnumProperty(name="As", default="LIVE", items=(
        ("LIVE", n_("Live Mirror"), n_("A Mirror modifier: edits show on both sides")),
        ("COPY", n_("Mirrored Copy"), n_("A separate mirrored object"))))
    objects: OBJECTS
    active: ACTIVE

    modes = {'OBJECT'}

    def run(self, context):
        objects, active = _chosen(self, context)
        receipt = helpers_system.mirror_across(context, objects, self.axis, self.centre, self.method, active)
        return _done(self, plural_(len(receipt["objects"]), "{count} object mirrored", "{count} objects mirrored"))


class ANGELO_OT_tidy_mesh(_Helper, bpy.types.Operator):
    bl_idname = "angelo.tidy_mesh"
    bl_label = "Tidy Mesh"
    bl_description = ("Clean up redundant points and faces, keep authored mesh data and turn faces outward")

    merge: bpy.props.BoolProperty(name="Merge Doubled Points", default=True)
    degenerate: bpy.props.BoolProperty(name="Dissolve Degenerate", default=True)
    duplicate_faces: bpy.props.BoolProperty(name="Remove Duplicate Faces", default=True)
    loose: bpy.props.BoolProperty(name="Remove Loose Parts", default=False)
    straight: bpy.props.BoolProperty(name="Dissolve Straight-Line Points", default=True)
    normals: bpy.props.BoolProperty(name="Faces Outward", default=True)
    distance: bpy.props.FloatProperty(name=n_("Distance (m)"), default=spec.MERGE_DISTANCE, min=1e-7, max=1.0,
                                      precision=5, step=0.001,
                                      description="Points closer than this merge")
    objects: OBJECTS

    def run(self, context):
        steps = [step for step in spec.TIDY_STEPS if getattr(self, step)]
        selection = context.objects_in_mode if context.mode == 'EDIT_MESH' else None
        receipt = helpers_tidy.tidy(context, _chosen(self, context, selection=selection)[0], steps, self.distance)
        tidied = receipt["meshes"]
        removed = sum(mesh["before"]["points"] - mesh["after"]["points"] for mesh in tidied)
        faces = sum(mesh["before"]["faces"] - mesh["after"]["faces"] for mesh in tidied)
        return _done(self, iface_("Tidied {meshes}: {points} points and {faces} faces fewer",
                                  meshes=plural_(len(tidied), "{count} mesh", "{count} meshes"),
                                  points=removed, faces=faces))


class ANGELO_OT_save_version(bpy.types.Operator):
    bl_idname = "angelo.save_version"
    bl_label = "Save Version"
    bl_description = "Save, and keep a numbered copy of what was saved in a versions folder beside the file"

    def invoke(self, context, event):
        return self._save(invoke=True)

    def execute(self, context):
        return self._save(invoke=False)

    def _save(self, *, invoke):
        try:
            receipt = helpers_files.save_version(invoke=invoke)
        except HelperError as error:
            return _refused(self, error)
        except OSError as error:
            return _refused(self, HelperError("save_version_io", detail=error.strerror or str(error)))
        if receipt.get("cleanup_error"):
            self.report({'WARNING'}, rpt_("Version saved. Could not remove the temporary file. {detail}",
                                          detail=receipt["cleanup_error"]))
        import os
        return _done(self, iface_("Saved, and kept {name}", name=os.path.basename(receipt["version"])))


class ANGELO_OT_save_version_publish(bpy.types.Operator):
    """Report Save Version's numbered copy once Blender's own question was answered with a save
    (helpers_save_continue); internal: modal for one tick, so its report reaches the status bar."""
    bl_description = ""   # No tooltip. Blender shows a class docstring as one; this one is a note for developers.
    bl_idname = "angelo.save_version_publish"
    bl_label = "Save Version"
    bl_options = {'INTERNAL'} | modal_options(bl_idname)   # Auto-save never waits for it (input_policy).

    def invoke(self, context, event):
        if script_confinement.confined() or script_confinement.agent_modal():
            return {'CANCELLED'}
        self._timer = context.window_manager.event_timer_add(0.01, window=context.window)
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context, event):
        if event.type != 'TIMER':   # Event RNA has no .timer (review r9 MUST 1); pass every other event on.
            return {'PASS_THROUGH'}
        self._remove_timer(context)
        if script_confinement.confined() or script_confinement.agent_modal():
            return {'CANCELLED'}
        outcome = helpers_save_continue.take_outcome()
        if outcome is None:
            return {'CANCELLED'}
        kind, value = outcome
        if kind == "error":
            failure = value if isinstance(value, HelperError) else HelperError(
                "save_version_io", detail=value.strerror or str(value))
            return _refused(self, failure)
        if value.get("cleanup_error"):
            self.report({'WARNING'}, rpt_("Version saved. Could not remove the temporary file. {detail}",
                                          detail=value["cleanup_error"]))
        import os
        return _done(self, iface_("Saved, and kept {name}", name=os.path.basename(value["version"])))

    def cancel(self, context):
        self._remove_timer(context)

    def _remove_timer(self, context):
        timer = getattr(self, "_timer", None)
        if timer is not None:
            self._timer = None
            try:
                context.window_manager.event_timer_remove(timer)
            except Exception:   # Freed with its window already.
                pass


class ANGELO_OT_collect(_Helper, bpy.types.Operator):
    bl_idname = "angelo.collect"
    bl_label = "New Collection"
    bl_description = "Move the selected objects into a new collection, named after the active object"

    name: bpy.props.StringProperty(name="Name", default="", description="Empty: the active object's name")

    modes = {'OBJECT'}

    def run(self, context):
        receipt = helpers_files.collect(context, _selected(context), context.active_object, self.name)
        return _done(self, iface_("Moved into {collection}", collection=receipt["collection"]))


class ANGELO_OT_solo_collection(bpy.types.Operator):
    bl_idname = "angelo.solo_collection"
    bl_label = "Solo Collection"
    bl_description = "Show only the active object's collection; again, show everything it hid"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.view_layer is not None

    def execute(self, context):
        try:
            receipt = helpers_files.solo(context)
        except HelperError as error:
            return _refused(self, error)
        if receipt["solo"] is None:
            return _done(self, iface_("Every collection shown again"))
        return _done(self, iface_("Only {collection} shown", collection=receipt["solo"]))


MODIFIERS = {   # kind: (Blender type, name, settings; a size is a share of the object's largest dimension).
    "BEVEL": ("BEVEL", "Bevel", {"width": ("size", 0.01), "segments": 2, "limit_method": "ANGLE",
                                 "harden_normals": True}),
    "SUBSURF": ("SUBSURF", "Subdivision", {"levels": 2, "render_levels": 2}),
    "MIRROR": ("MIRROR", "Mirror", {"use_clip": True}),
    "SOLIDIFY": ("SOLIDIFY", "Solidify", {"thickness": ("size", 0.02), "offset": -1.0}),
    "ARRAY": ("ARRAY", "Array", {"count": 3}),
    "WEIGHTED_NORMAL": ("WEIGHTED_NORMAL", "Weighted Normal", {"keep_sharp": True}),   # i18n: data name, as Blender's
    "TRIANGULATE": ("TRIANGULATE", "Triangulate", {}),
}


def _modifier_inputs(context, kind):
    meshes = [obj for obj in _selected(context) if obj.type == 'MESH']
    if not meshes:
        raise HelperError("modifier_no_meshes")
    for obj in meshes:
        helpers_scene.require_local(obj)
        if kind == "SOLIDIFY":
            helpers_system.require_solidify_frame(obj)
    if kind == "SMOOTH_BY_ANGLE":
        for obj in meshes:
            helpers_scene.require_local(obj.data)
        with context.temp_override(selected_editable_objects=meshes):
            if not bpy.ops.object.shade_auto_smooth.poll():
                raise HelperError("smooth_by_angle_unavailable")
    return meshes


class ANGELO_OT_add_modifier(_Helper, bpy.types.Operator):
    bl_idname = "angelo.add_modifier"
    bl_label = "Add Modifier"
    bl_description = "Add a modifier to every selected mesh, sized to each object"

    kind: bpy.props.EnumProperty(name="Modifier", default="BEVEL", items=(
        ("BEVEL", n_("Bevel"), ""), ("SUBSURF", n_("Subdivision"), ""), ("MIRROR", n_("Mirror"), ""),
        ("SOLIDIFY", n_("Solidify"), ""), ("ARRAY", n_("Array"), ""), ("WEIGHTED_NORMAL", n_("Weighted Normal"), ""),
        ("TRIANGULATE", n_("Triangulate"), ""), ("SMOOTH_BY_ANGLE", n_("Smooth by Angle"), "")))

    def run(self, context):
        context.view_layer.update()
        meshes = _modifier_inputs(context, self.kind)
        if self.kind == "SMOOTH_BY_ANGLE":   # Blender's own operator: its node-group modifier, on every selected.
            shade = bpy.ops.object.shade_auto_smooth
            with context.temp_override(selected_editable_objects=meshes):
                if shade() != {"FINISHED"}:
                    raise HelperError("smooth_by_angle_unavailable")
            return _done(self, plural_(len(meshes), "Smooth by Angle on {count} mesh",
                                       "Smooth by Angle on {count} meshes"))
        kind, name, settings = MODIFIERS[self.kind]
        depsgraph = context.evaluated_depsgraph_get()
        sizes = {obj: helpers_system.local_modifier_size(obj, depsgraph) for obj in meshes} \
            if any(isinstance(value, tuple) for value in settings.values()) else {}
        added = []
        try:
            for obj in meshes:
                modifier = obj.modifiers.new(name, kind)
                if modifier is None:
                    raise HelperError("modifier_add_failed", name=obj.name)
                added.append((obj, modifier))
                for key, value in settings.items():
                    setattr(modifier, key, value[1] * sizes[obj] if isinstance(value, tuple) else value)
        except Exception:
            for obj, modifier in reversed(added):
                obj.modifiers.remove(modifier)
            raise
        return _done(self, plural_(len(meshes), "Added to {count} mesh", "Added to {count} meshes"))


def wheel_preflight(context, idname, options):
    """Run the operator's input checks for its wheel shortcut. Evaluation and write checks stay in the operator."""
    objects, active = _selected(context), context.active_object
    if idname == "angelo.set_down":
        helpers_set_down.placement_inputs(context, objects)
    elif idname == "angelo.place_origin":
        chosen = context.objects_in_mode if context.mode == 'EDIT_MESH' else objects
        helpers_origin.origin_inputs(context, chosen, options["where"])
    elif idname == "angelo.line_up":
        axes = [axis for axis in spec.AXES if options.get("axis_" + axis.lower(), True)]
        helpers_system.alignment_inputs(objects, active, "ACTIVE", axes, options.get("rotation", False), False)
    elif idname == "angelo.distribute":
        helpers_system.distribution_inputs(objects)
    elif idname == "angelo.mirror_across":
        helpers_system.mirror_inputs(context, objects, options["axis"], "AUTO", options.get("method", "LIVE"), active)
    elif idname == "angelo.tidy_mesh":
        chosen = context.objects_in_mode if context.mode == 'EDIT_MESH' else objects
        helpers_tidy.mesh_targets(context, chosen)
    elif idname == "angelo.collect":
        helpers_files.collect_plan(context, objects, active)
    elif idname == "angelo.save_version" and not bpy.data.filepath:
        raise HelperError("save_version_unsaved", code="NOT_SAVED")
    elif idname == "angelo.solo_collection":
        helpers_files.solo_available(context)
    elif idname == "angelo.add_modifier":
        _modifier_inputs(context, options["kind"])


CLASSES = (ANGELO_OT_set_down, ANGELO_OT_place_origin, ANGELO_OT_line_up, ANGELO_OT_distribute,
           ANGELO_OT_mirror_across, ANGELO_OT_tidy_mesh, ANGELO_OT_save_version, ANGELO_OT_save_version_publish,
           ANGELO_OT_collect,
           ANGELO_OT_solo_collection, ANGELO_OT_add_modifier)
_keymaps = []


def register():
    from . import chat_destinations, helper_wheel, shortcuts
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    helper_wheel.register()
    helpers_save_continue.register()
    keyconfig = bpy.context.window_manager.keyconfigs.addon
    if keyconfig is not None:   # Background runs have no add-on keyconfig. Never in C: a preset reload keeps it.
        _keymaps.append(shortcuts.add(keyconfig, shortcuts.HELPER_WHEEL))
    chat_destinations.register(chat_destinations.Feature(   # The chat bar's + menu: Angelo's main navigation.
        "helpers", TITLE, WHY, glyph=GLYPH, order=34,   # In the Model group, after Shape Cut and UV Layout.
        operator=helper_wheel.ANGELO_OT_helper_wheel.bl_idname, owner="helpers_ui", opens="tool"))


def unregister():
    from . import chat_destinations, helper_wheel
    chat_destinations.unregister("helpers")
    for keymap, item in _keymaps:
        keymap.keymap_items.remove(item)
    _keymaps.clear()
    helper_wheel.unregister()
    helpers_save_continue.unregister()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
