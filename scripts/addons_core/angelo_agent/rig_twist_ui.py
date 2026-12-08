# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Twist limits for the person (doc/angelo/rigging.rst, "Twist limits"): Properties > Armature > Twist Limits lists
each marked joint's switch and range (its pose bone's own properties, ``rig_twist``) to edit in place, and Set Twist
Limits (``angelo.set_twist_limits``; the panel's button, F3, the chat bar's + > Rig) gives every joint of a humanoid
its body's range. Edits are Blender's own property edits: one Undo step each, saved with the file. Registered by
``rigging_ops``.
"""

import bpy
from bpy.props import BoolProperty, StringProperty

from . import rig_twist, rig_twist_pose
from .rig_edit import RigError, explain
from .skeleton_facts import MAX_BONES
from .ui_text import iface_, list_join, rpt_


def _armature(context, name=""):
    obj = bpy.data.objects.get(name) if name else context.object
    return obj if obj is not None and obj.type == 'ARMATURE' else None


def unclear(obj, roles):
    """The report naming the pronating bones whose rest showed no neutral (rig_twist._forearm)."""
    names = [name for name, role in rig_twist.marked(obj) if role in roles]
    return rpt_("These bones' twist ranges are a provisional whole arc, since the forearm's rest shows no neutral (a "
                "straight elbow, or no thumb or forearm found): {bones}; set them in the Twist Limits panel (marked "
                "with a question mark)", bones=list_join(names))


def limited(obj):
    """[(bone name, role)] of the bones Set Twist Limits marked, in the armature's order."""
    return rig_twist.marked(obj)


class ANGELO_OT_set_twist_limits(bpy.types.Operator):
    bl_idname = "angelo.set_twist_limits"
    bl_label = "Set Twist Limits"
    bl_description = ("Give each joint of the active humanoid armature a body's range of twist about its own length, "
                      "found by role, for posing and retargeting to use")
    bl_options = {'REGISTER', 'UNDO'}

    armature: StringProperty(name="Armature", description="The armature (the active object when empty)",
                             options={'SKIP_SAVE'})

    def execute(self, context):
        obj = _armature(context, self.armature)
        if obj is None:
            self.report({'ERROR'}, rpt_("Choose an armature"))
            return {'CANCELLED'}
        try:
            ranges, check, cleared = rig_twist.write(obj)
        except RigError as error:
            self.report({'ERROR'}, explain(error))
            return {'CANCELLED'}
        if not ranges and not cleared and len(obj.data.bones) > MAX_BONES:
            self.report({'ERROR'}, rpt_("{rig} has more bones than Angelo reads roles from", rig=obj.name))
            return {'CANCELLED'}
        if not ranges:
            cleared += rig_twist_pose.remove(obj)   # Posing limits with no range left to drive them go too.
            if cleared:   # Settings removed: a change, so it finishes (and is one Undo step).
                self.report({'WARNING'}, rpt_("{rig} has no joint a twist limit applies to: its old twist limits were "
                                              "removed", rig=obj.name))
                return {'FINISHED'}
            self.report({'ERROR'}, rpt_("{rig} has no joint a twist limit applies to", rig=obj.name))
            return {'CANCELLED'}
        self.report({'INFO'}, rpt_("Each joint of {rig} now has a body's twist range, which posing and retargeting "
                                   "use: edit the ranges in the armature's Twist Limits panel", rig=obj.name))
        if check:
            self.report({'WARNING'}, unclear(obj, check))
        rig_twist_pose.sync(obj)   # The posing limits, when on, follow the bones that are marked now.
        return {'FINISHED'}


class ANGELO_OT_twist_limits_posing(bpy.types.Operator):
    bl_idname = "angelo.twist_limits_posing"
    bl_label = "Limit Twist While Posing"
    bl_description = ("Hold each joint's twist within its range while the armature is posed by hand, with a Limit "
                      "Rotation in its Swing Twist (Y) mode on each bone that hangs from the joint it turns from")
    bl_options = {'REGISTER', 'UNDO'}

    armature: StringProperty(name="Armature", description="The armature (the active object when empty)",
                             options={'SKIP_SAVE'})
    # Never remembered: a click (F3, the panel's toggle) says on or off itself, never an earlier call's Off.
    enable: BoolProperty(name="Enable", description="On to add the limits, off to remove them", default=True,
                         options={'SKIP_SAVE'})

    def execute(self, context):
        obj = _armature(context, self.armature)
        if obj is None:
            self.report({'ERROR'}, rpt_("Choose an armature"))
            return {'CANCELLED'}
        if obj.library is not None or obj.override_library is not None:
            self.report({'ERROR'}, explain(RigError("twist_not_local", obj.name)))
            return {'CANCELLED'}
        if not self.enable:
            rig_twist_pose.remove(obj)
            self.report({'INFO'}, rpt_("{rig} is no longer limited while posed by hand", rig=obj.name))
            return {'FINISHED'}
        from .skeleton_facts import FactsError
        try:
            bones, skipped = rig_twist_pose.add(obj)
        except RigError as error:
            self.report({'ERROR'}, explain(error))
            return {'CANCELLED'}
        except FactsError:   # No roles read: nothing changes (a failed scan is not an empty rig).
            self.report({'ERROR'}, rpt_("{rig} has more bones than Angelo reads roles from", rig=obj.name))
            return {'CANCELLED'}
        if skipped:   # Named whether or not any bone is limited.
            self.report({'WARNING'}, rpt_("Not limited while posed by hand, since each does not turn in its range's "
                                          "frame (it hangs from another bone than its joint's, or does not inherit "
                                          "its rotation): {bones}", bones=list_join(skipped)))
        if not bones:
            self.report({'ERROR'}, rpt_("{rig} has no joint a twist limit applies to", rig=obj.name))
            return {'CANCELLED'}
        self.report({'INFO'}, rpt_("Twist limits now hold while {rig} is posed by hand", rig=obj.name))
        return {'FINISHED'}


class ANGELO_PT_twist_limits(bpy.types.Panel):
    bl_label = "Twist Limits"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "data"
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        return _armature(context) is not None

    def draw(self, context):
        layout, obj = self.layout, context.object
        bones = limited(obj)
        if not bones:
            layout.label(text=iface_("No joint has its own range: the poses Angelo writes use a body's"), icon='INFO',
                         translate=False)
        else:
            grid = layout.grid_flow(row_major=True, columns=4, even_columns=False, align=True)
            for name in (iface_("Bone"), iface_("On"), iface_("Minimum"), iface_("Maximum")):
                grid.label(text=name, translate=False)
            for name, _role in bones:
                pb = obj.pose.bones[name]   # A question mark: the rest showed no neutral, the range is the arc.
                grid.label(text=name, translate=False, icon='QUESTION' if pb.get(rig_twist.CHECK_KEY) else 'NONE')
                grid.prop(pb, '["%s"]' % rig_twist.ON_KEY, text="")
                for key in (rig_twist.MIN_KEY, rig_twist.MAX_KEY):
                    sub = grid.row(align=True)
                    sub.active = bool(pb.get(rig_twist.ON_KEY))
                    sub.prop(pb, '["%s"]' % key, text="")
        on = rig_twist_pose.enabled(obj)
        if bones or on:   # While any posing limit is on, it can be turned off here.
            op = layout.operator(ANGELO_OT_twist_limits_posing.bl_idname, text=iface_("Limit While Posing"),
                                 translate=False, depress=on, icon='CHECKBOX_HLT' if on else 'CHECKBOX_DEHLT')
            op.armature, op.enable = obj.name, not on
        if bones:
            layout.operator(ANGELO_OT_set_twist_limits.bl_idname, text=iface_("Reset to a Body's Ranges"),
                            translate=False)
        else:
            layout.operator(ANGELO_OT_set_twist_limits.bl_idname)


CLASSES = (ANGELO_OT_set_twist_limits, ANGELO_OT_twist_limits_posing, ANGELO_PT_twist_limits)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed([cls for cls in CLASSES if getattr(cls, "is_registered", False)]):   # Part-way too.
        bpy.utils.unregister_class(cls)
