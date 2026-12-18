# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Persistent Custom Selection Sets for Angelo Animator Pack (stored natively on armature data, zero external deps)."""

import bpy
from bpy.props import EnumProperty, StringProperty

from . import (
    animator_pack_spec as ap_spec,
    animator_pivot_xform as px,
    animator_tools_math as tmath,
)
from .ui_text import n_, plural_, rpt_

_MSG_NEED_RIG = n_("Select an armature first.")
_MSG_NEED_SET_NAME = n_("Provide a selection set name.")
_MSG_SET_SAVED = n_("Saved selection set '{name}' ({count} bones).")
_MSG_SET_DELETED = n_("Deleted selection set '{name}'.")
_MSG_SET_SELECTED = n_("Selected {count} bones from '{name}'.")
_MSG_SET_KEYED = n_("Keyframed {count} bones in '{name}' at frame {frame}.")
_MSG_SET_RESET = n_("Reset {count} bones in '{name}' to rest pose.")
_MSG_SET_AUTO = n_("Created {count} humanoid selection sets on {rig}.")


def read_selection_sets(armature):
    """Return parsed custom selection sets mapping ``{name: {"bones": [...], "color": str}}``."""
    if armature is None or armature.type != "ARMATURE" or armature.data is None:
        return {}
    return tmath.parse_selection_sets(armature.data.get(tmath.SELECTION_SETS_PROP, ""))


def _write_selection_sets(armature, sets_dict):
    px._check_not_linked(armature)
    armature.data[tmath.SELECTION_SETS_PROP] = tmath.serialize_selection_sets(sets_dict)


def _selected_bone_names(armature):
    if armature.pose is not None:
        sel = [pb.name for pb in armature.pose.bones if getattr(pb, "select", False)]
        if sel:
            return sel
    return [b.name for b in armature.data.bones if getattr(b, "select", False)]


def _set_bone_selected(armature, bone_name, selected):
    if armature.pose is not None:
        pb = armature.pose.bones.get(bone_name)
        if pb is not None and hasattr(pb, "select"):
            pb.select = bool(selected)
    b = armature.data.bones.get(bone_name)
    if b is not None and hasattr(b, "select"):
        b.select = bool(selected)


def _is_bone_selected(armature, bone_name):
    if armature.pose is not None:
        pb = armature.pose.bones.get(bone_name)
        if pb is not None and hasattr(pb, "select"):
            return bool(pb.select)
    b = armature.data.bones.get(bone_name)
    return bool(getattr(b, "select", False)) if b is not None else False


def save_selection_set(armature, name, bones=None, color="BLUE"):
    """Create or update a named selection set from ``bones`` or currently selected pose bones."""
    if armature is None or armature.type != "ARMATURE":
        raise ValueError("Selection set requires an ARMATURE object")
    px._check_not_linked(armature)
    clean_name = str(name or "").strip()[:48]
    if not clean_name:
        raise ValueError("Selection set name cannot be empty")
    valid = {b.name for b in armature.data.bones}
    if bones is not None:
        chosen = [b for b in bones if b in valid]
    else:
        chosen = _selected_bone_names(armature)
        if not chosen and armature.data.bones.active is not None:
            chosen = [armature.data.bones.active.name]
    if not chosen:
        raise ValueError("Select at least one bone before saving a selection set")
    sets = read_selection_sets(armature)
    sets[clean_name] = {"bones": chosen, "color": str(color or "BLUE").upper()}
    _write_selection_sets(armature, sets)
    return {"armature": armature.name, "set_name": clean_name, "bones": chosen, "bone_count": len(chosen)}


def delete_selection_set(armature, name):
    if armature is None or armature.type != "ARMATURE":
        raise ValueError("Selection set requires an ARMATURE object")
    px._check_not_linked(armature)
    sets = read_selection_sets(armature)
    if name not in sets:
        raise ValueError(f"Selection set {name!r} not found")
    del sets[name]
    _write_selection_sets(armature, sets)
    return {"armature": armature.name, "set_name": name, "remaining_sets": len(sets)}


def select_selection_set(armature, name, mode="REPLACE"):
    """Select bones belonging to ``name`` with ``REPLACE``, ``ADD``, or ``TOGGLE`` semantics."""
    if armature is None or armature.type != "ARMATURE":
        raise ValueError("Selection set requires an ARMATURE object")
    sets = read_selection_sets(armature)
    if name not in sets:
        raise ValueError(f"Selection set {name!r} not found")
    wanted = set(sets[name]["bones"])
    mode_u = str(mode or "REPLACE").upper()
    if mode_u not in ("REPLACE", "ADD", "TOGGLE"):
        raise ValueError(f"Unsupported selection mode: {mode!r}")

    if mode_u == "REPLACE":
        for b in armature.data.bones:
            _set_bone_selected(armature, b.name, b.name in wanted)
    elif mode_u == "ADD":
        for bn in wanted:
            _set_bone_selected(armature, bn, True)
    else:
        all_selected = all(_is_bone_selected(armature, bn) for bn in wanted if bn in armature.data.bones)
        for bn in wanted:
            _set_bone_selected(armature, bn, not all_selected)

    selected_now = [bn for bn in sets[name]["bones"] if _is_bone_selected(armature, bn)]
    if selected_now:
        armature.data.bones.active = armature.data.bones[selected_now[0]]
    return {"armature": armature.name, "set_name": name, "mode": mode_u, "selected_bones": selected_now, "selected_count": len(selected_now)}


def key_selection_set(scene, armature, name, frame=None):
    """Insert location, rotation, and scale keyframes on every bone in ``name`` without changing selection."""
    if armature is None or armature.type != "ARMATURE":
        raise ValueError("Selection set requires an ARMATURE object")
    px._check_not_linked(armature)
    sets = read_selection_sets(armature)
    if name not in sets:
        raise ValueError(f"Selection set {name!r} not found")
    f = int(scene.frame_current if frame is None else frame)
    _action, created_action = px._ensure_action_slot(armature)
    keyed = []
    for bn in sets[name]["bones"]:
        pb = armature.pose.bones.get(bn)
        if pb is None:
            continue
        pb.keyframe_insert(data_path="location", frame=f)
        pb.keyframe_insert(data_path=px._rot_data_path(pb), frame=f)
        pb.keyframe_insert(data_path="scale", frame=f)
        keyed.append(bn)
    return {"armature": armature.name, "set_name": name, "frame": f, "keyed_bones": keyed, "keyed_count": len(keyed), "created_action": created_action}


def reset_selection_set(armature, name, view_layer=None):
    """Reset every bone in ``name`` to rest pose (zero location, identity rotation, unit scale)."""
    if armature is None or armature.type != "ARMATURE":
        raise ValueError("Selection set requires an ARMATURE object")
    px._check_not_linked(armature)
    sets = read_selection_sets(armature)
    if name not in sets:
        raise ValueError(f"Selection set {name!r} not found")
    reset = []
    for bn in sets[name]["bones"]:
        pb = armature.pose.bones.get(bn)
        if pb is None:
            continue
        pb.location = (0.0, 0.0, 0.0)
        pb.scale = (1.0, 1.0, 1.0)
        pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        pb.rotation_euler = (0.0, 0.0, 0.0)
        pb.rotation_axis_angle = (0.0, 0.0, 1.0, 0.0)
        reset.append(bn)
    if view_layer is not None:
        view_layer.update()
    return {"armature": armature.name, "set_name": name, "reset_bones": reset, "reset_count": len(reset)}


def auto_create_humanoid_sets(armature):
    """Populate standard animator selection sets automatically from semantic bone classification."""
    if armature is None or armature.type != "ARMATURE":
        raise ValueError("Selection set requires an ARMATURE object")
    px._check_not_linked(armature)
    all_bones = [b.name for b in armature.data.bones]
    if not all_bones:
        raise ValueError("Armature has no bones")

    from . import animator_trails_ghost as _tg
    roles = _tg._picker_bone_roles(armature)
    buckets = {
        "Spine & Hips": ([], "BLUE"),
        "Head & Face": ([], "VIOLET"),
        "Left Arm": ([], "TEAL"),
        "Right Arm": ([], "CORAL"),
        "Left Leg": ([], "GREEN"),
        "Right Leg": ([], "AMBER"),
        "IK Controls": ([], "AMBER"),
    }
    for bn in all_bones:
        reg = ap_spec.classify_bone_region(bn, role=roles.get(bn))
        pb = armature.pose.bones.get(bn)
        is_ik = (pb is not None and any(c.type == "IK" for c in pb.constraints)) or ("ik" in bn.lower())
        if is_ik:
            buckets["IK Controls"][0].append(bn)
        if reg == "SPINE":
            buckets["Spine & Hips"][0].append(bn)
        elif reg == "HEAD":
            buckets["Head & Face"][0].append(bn)
        elif reg in ("ARM_L", "HAND_L"):
            buckets["Left Arm"][0].append(bn)
        elif reg in ("ARM_R", "HAND_R"):
            buckets["Right Arm"][0].append(bn)
        elif reg == "LEG_L":
            buckets["Left Leg"][0].append(bn)
        elif reg == "LEG_R":
            buckets["Right Leg"][0].append(bn)

    sets = read_selection_sets(armature)
    created = []
    for sname, (bones, color) in buckets.items():
        if bones:
            sets[sname] = {"bones": bones, "color": color}
            created.append(sname)
    if not created:
        fallback_name = "All Bones"  # i18n: default selection set key
        sets[fallback_name] = {"bones": all_bones, "color": "BLUE"}
        created.append(fallback_name)
    _write_selection_sets(armature, sets)
    return {"armature": armature.name, "created_sets": created, "set_count": len(sets)}


class ANGELO_OT_anim_selection_set(bpy.types.Operator):
    """Manage persistent custom Selection Sets on the active armature (create, select, key, reset, auto-build)"""

    bl_idname = "angelo.anim_selection_set"
    bl_label = "Manage Bone Selection Sets"
    bl_description = "Save, select, keyframe, reset, or auto-build named bone selection sets on the active armature"
    bl_options = {"REGISTER", "UNDO"}

    operation: EnumProperty(
        name="Operation",
        items=(
            ("SAVE", n_("Save Selected Bones"), n_("Create or update a named selection set from selected bones")),
            ("SELECT", n_("Select Set"), n_("Replace bone selection with the named set")),
            ("ADD", n_("Add Set to Selection"), n_("Add the named set's bones to the current selection")),
            ("TOGGLE", n_("Toggle Set Selection"), n_("Toggle selection of the named set's bones")),
            ("KEY", n_("Key Set"), n_("Insert keyframes on every bone in the named set")),
            ("RESET", n_("Reset Set"), n_("Reset every bone in the named set to rest pose")),
            ("DELETE", n_("Delete Set"), n_("Delete the named selection set")),
            ("AUTO_HUMANOID", n_("Auto-Create Humanoid Sets"), n_("Automatically build Spine, Head, Arms, Legs, and IK sets")),
        ),
        default="SELECT",
    )
    set_name: StringProperty(name="Set Name", default="Controls")
    color: EnumProperty(
        name="Color",
        items=(
            ("BLUE", n_("Blue"), ""),
            ("TEAL", n_("Teal"), ""),
            ("AMBER", n_("Amber"), ""),
            ("CORAL", n_("Coral"), ""),
            ("VIOLET", n_("Violet"), ""),
            ("GREEN", n_("Green"), ""),
        ),
        default="BLUE",
    )

    def execute(self, context):
        arm = context.active_object if (context.active_object and context.active_object.type == "ARMATURE") else None
        if arm is None:
            self.report({"ERROR"}, rpt_(_MSG_NEED_RIG))
            return {"CANCELLED"}
        try:
            if self.operation == "AUTO_HUMANOID":
                res = auto_create_humanoid_sets(arm)
                self.report({"INFO"}, rpt_(_MSG_SET_AUTO).format(count=len(res["created_sets"]), rig=arm.name))
            elif self.operation == "SAVE":
                res = save_selection_set(arm, self.set_name, color=self.color)
                self.report({"INFO"}, rpt_(_MSG_SET_SAVED).format(name=res["set_name"], count=res["bone_count"]))
            elif self.operation in ("SELECT", "ADD", "TOGGLE"):
                mode = "REPLACE" if self.operation == "SELECT" else self.operation
                res = select_selection_set(arm, self.set_name, mode=mode)
                self.report({"INFO"}, rpt_(_MSG_SET_SELECTED).format(count=res["selected_count"], name=res["set_name"]))
            elif self.operation == "KEY":
                res = key_selection_set(context.scene, arm, self.set_name)
                self.report({"INFO"}, rpt_(_MSG_SET_KEYED).format(count=res["keyed_count"], name=res["set_name"], frame=res["frame"]))
            elif self.operation == "RESET":
                res = reset_selection_set(arm, self.set_name, view_layer=context.view_layer)
                self.report({"INFO"}, rpt_(_MSG_SET_RESET).format(count=res["reset_count"], name=res["set_name"]))
            elif self.operation == "DELETE":
                res = delete_selection_set(arm, self.set_name)
                self.report({"INFO"}, rpt_(_MSG_SET_DELETED).format(name=res["set_name"]))
        except ValueError as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


CLASSES = (ANGELO_OT_anim_selection_set,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
