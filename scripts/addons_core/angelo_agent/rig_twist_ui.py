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

from . import rig_auto_limits, rig_twist, rig_twist_pose
from .rig_edit import RigError, explain
from .skeleton_facts import MAX_BONES
from .ui_text import iface_, list_join, n_, rpt_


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


def _toe_controls(layout, rig):
    from . import rig_auto_toe_controls as toes

    sides = [side for side in ("L", "R") if toes.key(side) in rig.keys()]
    if not sides:
        return
    labels = (("big", n_("Big toe")), ("second", n_("Second")), ("middle", n_("Middle")),
              ("fourth", n_("Fourth")), ("little", n_("Little")))
    header, panel = layout.panel("angelo_toe_controls", default_closed=False)
    header.label(text="Toe Controls")
    if panel:
        panel.label(text="Negative lifts, positive curls")
        row = panel.row(align=True)
        for side in sides:
            column = row.column(align=True)
            column.label(text="Left" if side == "L" else "Right")
            for digit, label in (("all", n_("All toes")), *labels):
                prop = toes.key(side, digit)
                if prop in rig.keys():
                    column.prop(rig, '["%s"]' % prop, text=label, slider=True)
    for side in sides:
        header, panel = layout.panel("angelo_toe_stops_" + side, default_closed=True)
        header.label(text="Left Toe Limits" if side == "L" else "Right Toe Limits")
        if panel is None:
            continue
        panel.active = bool(rig[rig_auto_limits.SWITCH])
        for digit, label in labels:
            box = panel.box()
            box.label(text=label)
            for (name, _), part in zip(toes.joints(side, digit),
                                       (n_("Base"), n_("Tip")) if digit == "big" else (n_("Base"), n_("Middle"), n_("Tip"))):
                bone = rig.pose.bones.get(name)
                con = bone.constraints.get(rig_auto_limits.NAME) if bone else None
                if con is None or con.type != 'LIMIT_ROTATION':
                    continue
                row = box.row(align=True)
                row.prop(con, "enabled", text=part)
                fields = row.row(align=True)
                fields.active = con.enabled
                fields.prop(con, "min_x", text="Min")
                fields.prop(con, "max_x", text="Max")


class ANGELO_PT_joint_limits(bpy.types.Panel):
    """Direct edits on the rig and native constraints. Blender owns Undo and animation."""
    bl_label = "Joint Limits"
    bl_description = ""
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "data"
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        obj = _armature(context)
        return obj is not None and rig_auto_limits.SWITCH in obj.keys()

    def draw(self, context):
        from . import rig_auto_grip
        layout, obj = self.layout, context.object
        layout.prop(obj, '["%s"]' % rig_auto_limits.SWITCH, text="Use Joint Limits")
        for side, text in (("L", n_("Left Grip")), ("R", n_("Right Grip"))):
            if rig_auto_grip.GRIP + side in obj.keys():
                row = layout.row(align=True)
                row.active = bool(obj[rig_auto_limits.SWITCH])
                row.prop(obj, '["%s"]' % (rig_auto_grip.GRIP + side), text=text, slider=True)
        _toe_controls(layout, obj)
        layout.label(text="Edit body roll in Twist Limits", icon='INFO')
        layout.label(text="Finger master scale controls curl")
        groups = (("body", n_("Torso, Neck and Head")), ("left", n_("Left Arm and Leg")),
                  ("right", n_("Right Arm and Leg")), ("hand_l", n_("Left Hand")), ("hand_r", n_("Right Hand")))
        for key, label in groups:
            header, panel = layout.panel("angelo_joint_limits_" + key, default_closed=True)
            header.label(text=label)
            if panel is None:
                continue
            panel.active = bool(obj[rig_auto_limits.SWITCH])
            if key.startswith("hand_"):
                travel = rig_auto_grip.TRAVEL + key[-1].upper()
                if travel in obj.keys():
                    panel.prop(obj, '["%s"]' % travel, text="Grip Travel", slider=True)
            for name, _bounds in rig_auto_limits.ranges(obj):
                side = name[-1] if name.endswith((".L", ".R")) else None
                finger = name.startswith(("ORG-f_", "ORG-thumb."))
                hand = finger or name.startswith(("palm.", "ORG-hand."))
                group = ("hand_" + side.lower() if hand else
                         {"L": "left", "R": "right", None: "body"}[side])
                if group != key:
                    continue
                pb = obj.pose.bones.get(name)
                con = pb.constraints.get(rig_auto_limits.NAME) if pb else None
                if not con or con.type != 'LIMIT_ROTATION':
                    continue
                title = name.removeprefix("ORG-")
                box = panel.box()
                box.prop(con, "enabled", text=title, translate=False)
                if finger and ".01." in name:
                    master = obj.pose.bones.get(title.replace(".01.", ".01_master."))
                    if master and rig_auto_limits.FOLLOW in master.keys():
                        box.prop(master, '["%s"]' % rig_auto_limits.FOLLOW, text="Tip Follow", slider=True)
                for axis in "xyz":
                    if not getattr(con, "use_limit_" + axis):
                        continue
                    row = box.row(align=True)
                    row.active = con.enabled
                    if finger:
                        row.label(text={"x": "Curl", "y": "Twist", "z": "Spread"}[axis])
                    else:
                        row.label(text=axis.upper(), translate=False)
                    row.prop(con, "min_" + axis, text="Min")
                    row.prop(con, "max_" + axis, text="Max")


CLASSES = (ANGELO_OT_set_twist_limits, ANGELO_OT_twist_limits_posing, ANGELO_PT_twist_limits, ANGELO_PT_joint_limits)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed([cls for cls in CLASSES if getattr(cls, "is_registered", False)]):   # Part-way too.
        bpy.utils.unregister_class(cls)
