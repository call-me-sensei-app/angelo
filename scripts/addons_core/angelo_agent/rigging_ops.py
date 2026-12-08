# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The rigging operators a person runs from F3 (doc/angelo/rigging.rst): retarget, game rig, root motion, clips, pose.

Each wraps one module's function and reports its receipt in one line (errors: ``rig_edit.explain``); ``ik_controls``
registers its own. A name left empty means the active object, so it is never carried into the next call (SKIP_SAVE)."""

import os

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatVectorProperty, StringProperty

from . import action_clips, body_pose, clip_paths, export_names, game_rig, retarget, rig_twist, root_motion, skeleton_profiles, wrapped_op_cost
from .rig_auto_receipt import (hollow_markers as _hollow, prefill_pose_targets as _prefill_pose_targets,
                               proposal, proposed_mesh as _proposed, rigged)  # noqa: F401
from .rig_edit import RigError, explain, report_lines, switched_report
from .ui_text import iface_, list_join, n_, plural_, rpt_

ENGINES = tuple((key, profile.display, "") for key, profile in skeleton_profiles.PROFILES.items())


def _armature(name, context=None):
    obj = bpy.data.objects.get(name) if name else (context.active_object if context else None)
    return obj if obj and obj.type == 'ARMATURE' else None


class _RigOperator:
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        try:
            message = self.run(context)
        except RigError as error:
            self.report({'ERROR'}, explain(error))
            return {'CANCELLED'}
        except wrapped_op_cost.DeadlinePassed as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        if message is None:
            return {'CANCELLED'}
        report_lines(self, message)   # Notes and the outcome as information; each further sentence its own warning.
        return {'FINISHED'}


class ANGELO_OT_retarget_animation(_RigOperator, bpy.types.Operator):
    bl_idname = "angelo.retarget_animation"
    bl_label = "Retarget Animation"
    bl_description = "Bake the source armature's animation onto the target, pairing bones by the role each plays"

    source: StringProperty(name="Source", description="The armature whose animation is copied", options={'SKIP_SAVE'})
    target: StringProperty(name="Target", description="The armature that receives it", options={'SKIP_SAVE'})
    root_motion: EnumProperty(name="Root Motion", items=(
        ('KEEP', "Keep", "The hips travel as the source's do, scaled"),
        ('IN_PLACE', "In Place", "The hips stay over the origin"),
        ('ROOT', "On the Root", "The bone above the hips carries the travel"),
    ), default='KEEP')
    limbs: EnumProperty(name="Limbs", items=(
        ('FK', "FK", "Arms and legs are keyed bone by bone; IK controls are switched off"),
        ('IK', "IK", "Hand and foot effectors are keyed where the retargeted hands and feet are"),
    ), default='FK')
    plant_feet: BoolProperty(name="Plant Feet", default=False,
                             description="Hold each foot still while the source's foot is on the floor (legs in IK)")
    limits: BoolProperty(name="Twist Limits", default=True,
                         description="Hold each joint's twist about its own length within its range in the pose asked "
                                     "for; what the rig still turns past it on sampled baked frames is reported")

    def invoke(self, context, event):
        """The person's run (F3, the chat bar's + > Rig) shows the options first; a script's runs at once."""
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        for name in ("root_motion", "limbs", "plant_feet", "limits"):
            self.layout.prop(self, name)

    def run(self, context):
        source, target = _armature(self.source), _armature(self.target)
        if not (self.source or self.target):   # Menu or F3: the active armature takes the other selected one's.
            target = _armature("", context)
            others = [o for o in context.selected_objects if o.type == 'ARMATURE' and o is not target]
            source = others[0] if len(others) == 1 else None
        if not (source and target):
            self.report({'ERROR'}, rpt_("Choose a source and a target armature"))
            return None
        receipt = retarget.retarget(source, target, self.root_motion, self.limbs, self.plant_feet, limits=self.limits)
        said = [rpt_("Retargeted onto {target} as {action}", target=target.name, action=receipt["action"].name)]
        read, skipped = len(receipt["twist_checked"]), len(receipt["twist_skipped"])
        if receipt["twist_out_of_time"]:   # An agent's turn had no room left for it; else not in the view layer,
            said.append(rpt_("Twist was not read back: this turn had no time left for it"))   # or hidden on samples.
        elif receipt["twist_unverified"]:
            said.append(rpt_("Twist read back on {read} of {sampled} sampled frames: {rig} was not evaluated on the "
                             "others", read=read, sampled=read + skipped, rig=target.name) if read else rpt_(
                "{rig} is not evaluated in this view layer, so what it does was not read back", rig=target.name))
        if receipt["twist_left_bones"]:
            said.append(rpt_("Twist past its range on the baked frames read back: {bones}",
                             bones=list_join(rig_twist.named(receipt["twist_left_degrees"]))))
        said += rig_twist.unmeasured_lines(receipt["twist_unmeasured_bones"])
        said += rig_twist.read_note(target, receipt["twist_read"])   # A note: reported first, as information.
        return said if len(said) > 1 else said[0]   # Only what the evaluated rig showed, or could not be checked.


class ANGELO_OT_make_game_rig(_RigOperator, bpy.types.Operator):
    bl_idname = "angelo.make_game_rig"
    bl_label = "Make Game Rig"
    bl_description = "Make a deform-only, engine-named copy of a control rig with each of its actions baked"

    source: StringProperty(name="Control Rig", options={'SKIP_SAVE'})
    target_engine: EnumProperty(name="Engine", items=ENGINES, default="UNREAL")

    def run(self, context):
        control = _armature(self.source, context)
        if control is None:
            self.report({'ERROR'}, rpt_("Choose a control rig"))
            return None
        receipt = game_rig.make_game_rig(control, self.target_engine)
        from .skeleton_report_card import VERDICT   # The rig check card's own verdict words.
        return plural_(len(receipt["actions"]), "{rig}: {count} action baked; rig check: {verdict}",
                       "{rig}: {count} actions baked; rig check: {verdict}", rig=receipt["game_rig"].name,
                       verdict=iface_(VERDICT[receipt["check"]["verdict"]][1]))


class ANGELO_OT_extract_root_motion(_RigOperator, bpy.types.Operator):
    bl_idname = "angelo.extract_root_motion"
    bl_label = "Extract Root Motion"
    bl_description = "Move the hips' travel to the root bone, or keep the animation in place"

    armature: StringProperty(name="Armature", options={'SKIP_SAVE'})
    mode: EnumProperty(name="Mode", items=(
        ('ROOT', "To the Root", "The root bone carries the travel"),
        ('IN_PLACE', "In Place", "The travel is removed"),
    ), default='ROOT')
    yaw: BoolProperty(name="Turn", description="Also move the hips' turn about the vertical", default=False)

    def run(self, context):
        obj = _armature(self.armature, context)
        if obj is None:
            self.report({'ERROR'}, rpt_("Choose an armature"))
            return None
        receipt = root_motion.extract_root_motion(obj, self.mode, self.yaw)
        return plural_(len(receipt["actions"]), "Root motion in {count} action", "Root motion in {count} actions")


_SHOWN = {}   # Each open browser's offer, keyed by its operator properties pointer.
SHOWN_NAMES = 8   # Names the box lists before it counts the rest.

class ANGELO_OT_export_action_clips(_RigOperator, bpy.types.Operator):
    bl_idname = "angelo.export_action_clips"
    bl_label = "Export Action Clips"
    bl_description = "Write the armature and its meshes with one animation clip per action"
    bl_options = {'REGISTER'}
    def cancel(self, _context): _SHOWN.pop(self.properties.as_pointer(), None)
    armature: StringProperty(name="Armature", options={'SKIP_SAVE'})
    filepath: StringProperty(subtype='FILE_PATH', update=lambda props, _ctx: clip_paths.invalidate(_SHOWN, props))
    check_existing: BoolProperty(default=True, options={'HIDDEN', 'SKIP_SAVE'})   # The browser asks before replacing.
    filter_glob: StringProperty(default="*.glb;*.fbx", options={'HIDDEN'})
    format: EnumProperty(name="Format", items=(
        ('GLB', "glTF Binary", "One file, one animation per action (Godot, Unreal, the web)"),
        ('FBX', "FBX", "A model file and one model@clip file per action (Unity)"),
    ), default='GLB', update=lambda props, _ctx: clip_paths.invalidate(_SHOWN, props))
    replace_existing: BoolProperty(
        name="Replace Existing Clip Files", default=False, options={'SKIP_SAVE'},
        description="Replace the clip files already beside the picked file (listed above), in this export only",
        **clip_paths.replace_checkbox(_SHOWN))

    def _extension(self):
        return ".fbx" if self.format == 'FBX' else ".glb"

    def check(self, context):
        stem, ext = os.path.splitext(self.filepath)
        if self.filepath and ext.lower() != self._extension():
            self.filepath = (stem if ext.lower() in (".glb", ".fbx") else self.filepath) + self._extension()
            return True
        return False

    def _theirs(self, context):
        from . import clip_set
        obj = _armature(self.armature, context)
        if obj is None or self.format != 'FBX' or not self.filepath:
            return []
        try:
            names = [clip.name for clip in clip_set.clips(obj)]
            model = clip_paths.model_file(bpy.path.abspath(self.filepath))
            return clip_paths.to_replace(list(clip_paths.clip_files(model, names).values()))
        except (RigError, ValueError):
            return []

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "format")
        key = self.properties.as_pointer()
        if key not in _SHOWN:
            return
        offer = _SHOWN[key] = clip_paths.show_offer(_SHOWN[key], self.properties, self._theirs(context), "filepath", "format")
        if offer.entries:
            box = layout.box()
            box.label(text=iface_("Already there:"), icon='ERROR', translate=False)
            names = [os.path.basename(entry.path) for entry in offer.entries]
            for name in names[:SHOWN_NAMES - 1] if len(names) > SHOWN_NAMES else names:
                box.label(text=name, translate=False)
            if len(names) > SHOWN_NAMES:   # The last line names one more and counts the rest.
                box.label(text=iface_("{names} and {count} more", names=names[SHOWN_NAMES - 1],
                                      count=len(names) - SHOWN_NAMES), translate=False)
            box.prop(self, "replace_existing")

    def invoke(self, context, event):
        obj = _armature(self.armature, context)
        _SHOWN[self.properties.as_pointer()] = None
        self.replace_existing = False
        if not self.filepath:   # One clean name in the document's folder: never a path from an object's name.
            self.filepath = export_names.default_export_path(obj.name if obj else "clips", self._extension(),
                                                             bpy.data.filepath)
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def run(self, context):
        from . import grant_guard
        shown = _SHOWN.pop(self.properties.as_pointer(), None)
        obj = _armature(self.armature, context)
        if obj is None:
            self.report({'ERROR'}, rpt_("Choose an animated armature"))
            return None
        filepath = bpy.path.abspath(self.filepath)
        try:
            replace = clip_paths.confirmed(shown, self._theirs(context), self.properties) if (
                shown and not grant_guard.script_running()) else ()
            receipt = action_clips.export_action_clips(obj, filepath, self.format, replace)
        except clip_paths.ClipNameClash as error:
            self.report({'ERROR'}, rpt_("These actions would write one clip file; rename one of them ({names})",
                                        names=", ".join(error.names)))
            return None
        except clip_paths.NotAFile as error:
            self.report({'ERROR'}, rpt_("A folder or a link is where these clip files would go, and Angelo never "
                                        "replaces one: move or rename it ({names})",
                                        names=", ".join(os.path.basename(p) for p in error.paths)))
            return None
        except clip_paths.ReplaceUnconfirmed as error:
            self.report({'ERROR'}, rpt_("These clip files are already there; tick Replace Existing Clip Files in the "
                                        "export browser to replace them ({names})",
                                        names=", ".join(os.path.basename(p) for p in error.paths)))
            return None
        except (clip_paths.EntryChanged, PermissionError) as error:
            message = (n_("The export destination changed. Review the files and try again ({name}).") if
                       isinstance(error, clip_paths.EntryChanged) else n_("Angelo writes only where you chose or where it made the file: {name}"))
            self.report({'ERROR'}, rpt_(message, name=os.path.basename(error.filename) if error.filename else
                                        str(error).rsplit(": ", 1)[-1]))
            return None
        return plural_(len(receipt["clips"]), "Wrote {count} clip", "Wrote {count} clips")


# The pose targets: (enum item, role, property).
POSE_TARGETS = (("HIPS", "Hips", "hips"), ("HEAD", "Head", "head"), ("LEFT_HAND", "LeftHand", "left_hand"),
                ("RIGHT_HAND", "RightHand", "right_hand"), ("LEFT_FOOT", "LeftFoot", "left_foot"),
                ("RIGHT_FOOT", "RightFoot", "right_foot"))


class ANGELO_OT_pose_body(_RigOperator, bpy.types.Operator):
    bl_idname = "angelo.pose_body"
    bl_label = "Pose Body"
    bl_description = ("Pose the whole body from where the hands, feet, head or hips should be, by role; planted "
                      "feet stay, joints keep a human range of motion and the body its balance")

    armature: StringProperty(name="Armature", options={'SKIP_SAVE'})
    targets: EnumProperty(name="Targets", options={'ENUM_FLAG'}, items=(
        ('HIPS', "Hips", ""), ('HEAD', "Head", ""), ('LEFT_HAND', "Left Hand", ""), ('RIGHT_HAND', "Right Hand", ""),
        ('LEFT_FOOT', "Left Foot", ""), ('RIGHT_FOOT', "Right Foot", "")))
    hips: FloatVectorProperty(name="Hips", subtype='TRANSLATION', size=3, description="Where it goes, in world space")
    head: FloatVectorProperty(name="Head", subtype='TRANSLATION', size=3, description="Where it goes, in world space")
    left_hand: FloatVectorProperty(name="Left Hand", subtype='TRANSLATION', size=3, description="Where it goes, in world space")
    right_hand: FloatVectorProperty(name="Right Hand", subtype='TRANSLATION', size=3, description="Where it goes, in world space")
    left_foot: FloatVectorProperty(name="Left Foot", subtype='TRANSLATION', size=3, description="Where it goes, in world space")
    right_foot: FloatVectorProperty(name="Right Foot", subtype='TRANSLATION', size=3, description="Where it goes, in world space")
    pin_feet: BoolProperty(name="Plant Feet", default=True, description="Feet with no target stay where they are")
    limits: BoolProperty(name="Range of Motion", default=True, description="Joints bend no further than a body's")
    balance: BoolProperty(name="Balance", default=True,
                          description="Keep the centre of mass over the planted feet")

    def invoke(self, context, event):
        """Pre-fill each role's current world position and open a dialog so a person can set targets directly."""
        obj = _armature(self.armature, context)
        if obj is None:
            self.report({'ERROR'}, rpt_("Choose an armature"))
            return {'CANCELLED'}
        _prefill_pose_targets(self, obj, POSE_TARGETS)
        return context.window_manager.invoke_props_dialog(self)

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "targets")
        for item, _role, prop in POSE_TARGETS:
            if item in self.targets:
                layout.prop(self, prop)
        for name in ("pin_feet", "limits", "balance"):
            layout.prop(self, name)

    def run(self, context):
        obj = _armature(self.armature, context)
        if obj is None:
            self.report({'ERROR'}, rpt_("Choose an armature"))
            return None
        if not self.targets:
            self.report({'ERROR'}, rpt_("Choose where a hand, foot, the head or the hips should go"))
            return None
        targets = {role: tuple(getattr(self, prop)) for item, role, prop in POSE_TARGETS if item in self.targets}
        solved = body_pose.pose_body(obj, targets, self.pin_feet, limits=self.limits, balance=self.balance)
        body_pose.apply(obj, solved)
        if solved["unverified"]:   # Nothing about the evaluated rig can be claimed.
            return switched_report(solved, rpt_("{rig} is not evaluated in this view layer, so what it does was "
                                                "not read back", rig=obj.name))
        tolerance = solved["tolerance"] + 1e-6   # On the evaluated rig: what the rig did, not what the solve asked.
        missed = {name for name, left in solved["evaluated_errors"].items() if left > tolerance}
        moved = sorted(missed & set(solved["pins"]))
        # Per target: past the solve's reach, or reached by the solve and held elsewhere by the rig (its constraints).
        unreached = sorted(n for n in missed & set(solved["goals"])
                           if solved["errors"].get(solved["goal_roles"][n], tolerance + 1.0) > tolerance)
        held_away = sorted(n for n in missed & set(solved["goals"]) if n not in unreached)
        said = []
        if unreached:
            said.append(plural_(len(unreached), "Posed; {count} target out of reach",
                                "Posed; {count} targets out of reach"))
        if held_away:
            said.append(rpt_("Posed, but the rig holds these away from their targets: {bones}",
                             bones=list_join(held_away)))
        if not said:
            said.append(rpt_("Posed; every target reached"))
        said[0] = switched_report(solved, said[0])
        if moved:
            said.append(rpt_("Planted feet moved: {bones}", bones=list_join(moved)))
        if solved.get("twist_left"):
            past = {solved["twist"].roles[r]: d for r, d in solved["twist_left_degrees"].items()}
            said.append(rpt_("Twist still past its range on: {bones}", bones=list_join(rig_twist.named(past))))
        said += rig_twist.unmeasured_lines(solved["twist_unmeasured_bones"])
        said += rig_twist.read_note(obj, solved["twist_read"])   # A note: reported first, as information.
        return said if len(said) > 1 else said[0]


def _mesh(context, name):
    return bpy.data.objects.get(name) if name else context.active_object


class ANGELO_OT_auto_rig(_RigOperator, bpy.types.Operator):
    bl_idname = "angelo.auto_rig"
    bl_label = "Rig from Markers"
    bl_description = ("Check the joints found on the selected standing character (A or T pose) as markers, then "
                      "build a Rigify rig from them and skin the mesh to it")

    mesh: StringProperty(name="Mesh", description="The character's mesh object (the active object when empty)",
                         options={'SKIP_SAVE'})
    skin: EnumProperty(name="Skin", default='AUTO', items=(
        ('AUTO', "Automatic", "Automatic weights; a remeshed stand-in where they fail"),
        ('PROXY', "Remeshed Stand-In", "Weights from a voxel-remeshed copy of the mesh")))
    use_markers: BoolProperty(name="Use Placed Markers", default=True,
                              description="Use the markers placed with Rig from Markers, where there are some")

    def invoke(self, context, event):
        """The person's Rig from Markers (F3, the chat bar's + menu) always opens the markers first, on the mesh
        named, the active one, or (the active object not a mesh) the one mesh an agent proposed markers for, in the
        window's 3D view; nothing is rigged until the person builds from them. Its own status is
        never the markers' modal one (that would leave this operator alive as a handler with no modal); a refusal is
        said, never raised (``rig_auto_markers.refusal``)."""
        from . import rig_auto_markers
        obj = _mesh(context, self.mesh)
        if not self.mesh and (obj is None or obj.type != 'MESH'):
            obj = _proposed(context) or obj
        reason = rig_auto_markers.refusal(context, obj)
        if reason:
            self.report({'ERROR'}, reason)
            return {'CANCELLED'}
        if context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        if context.view_layer.objects.active is not obj or not obj.select_get():
            for other in context.selected_objects:
                other.select_set(False)
            obj.select_set(True)
            context.view_layer.objects.active = obj
        area, region = rig_auto_markers.view3d(context)
        with context.temp_override(area=area, region=region, active_object=obj, object=obj):
            result = bpy.ops.angelo.auto_rig_markers('INVOKE_DEFAULT', skin=self.skin)
        # INTERFACE: handled, never registered (no Repeat Last or F9 that would build without the markers).
        return {'INTERFACE'} if 'RUNNING_MODAL' in result else {'CANCELLED'}

    def run(self, context):
        from . import grant_guard, rig_auto
        if grant_guard.script_running():
            # Never rigged from what Rig from Markers finds alone: the agent proposes markers (angelo.auto_rig_propose) and
            # the person checks them and builds in the marker modal.
            raise RigError("review_first")
        obj = _mesh(context, self.mesh)
        hollow = _hollow(context, obj, self.use_markers)
        result = rig_auto.build(context, obj, skin=self.skin, use_markers=self.use_markers)
        from .rig_auto_receipt import extra
        return [rigged(obj, result, hollow)] + extra(obj, result)


class ANGELO_OT_auto_rig_propose(_RigOperator, bpy.types.Operator):
    bl_idname = "angelo.auto_rig_propose"
    bl_label = "Propose Rig Markers"
    bl_description = ("Find the joints of the selected standing character and store them as markers for the person "
                      "to check in Rig from Markers (nothing is rigged)")

    mesh: StringProperty(name="Mesh", description="The character's mesh object (the active object when empty)",
                         options={'SKIP_SAVE'})
    markers: StringProperty(name="Markers", options={'HIDDEN', 'SKIP_SAVE'},
                            description="JSON: marker name to a world position [x, y, z], where the agent saw a joint "
                                        "(the person checks them all)")

    def run(self, context):
        """Stores the markers found, keeping every one the person placed, and says which are guesses or look
        doubtful by name (marker ids, for the agent to relay). The agent's own ``markers`` (where it saw a joint on a
        render) take the place of what was found or guessed, never of a marker the person placed; the modal shows
        them to check like any marker it did not find. The selection is the person's and stays as it is (Rig from
        Markers opens on the one proposed mesh when no mesh is active). Nothing is rigged."""
        from . import rig_auto, rig_auto_fingers, rig_auto_review
        obj = _mesh(context, self.mesh)
        if obj is None or obj.type != 'MESH':
            raise RigError("no_mesh")
        try:
            given = rig_auto_review.given_markers(self.markers)
        except ValueError as error:
            raise RigError(*error.args) from None
        try:
            found = rig_auto.find_landmarks(context, obj)
        except ValueError:
            raise RigError("no_character") from None
        far = rig_auto_review.far_off(given, found.body)
        if far:   # A point nowhere near the character (a typo, another unit): refused by name, nothing stored.
            raise RigError("markers_far", *far)
        fresh, guessed = rig_auto_review.complete(found.points, found.body)
        placed = rig_auto.placed_by_person(context, obj, found)
        kept = {name: point for name, point in rig_auto.stored_markers(obj).items() if name in placed}
        given = {name: point for name, point in given.items() if name not in kept}
        world = {name: kept.get(name, given.get(name, found.body.to_world(point))) for name, point in fresh.items()}
        tips = {name: point for name, point in {**given, **kept}.items() if name in rig_auto_fingers.MARKERS}
        world.update(tips)   # Set fingertips only: an unset one follows its hand (rig_auto_fingers).
        rig_auto.store_markers(context, obj, world, found)
        local = {name: found.body.from_world(point) for name, point in world.items()}
        doubt = (set(rig_auto_review.doubtful(local, found.body))
                 | set(rig_auto_fingers.doubtful(local, set(tips)))) - set(kept)
        from .rig_auto_receipt import found_notes
        said = proposal(obj.name, sorted(given), sorted(guessed - set(kept) - set(given)), sorted(doubt), len(kept))
        notes = found_notes(found.notes)
        return [said, notes] if notes else said


CLASSES = (ANGELO_OT_retarget_animation, ANGELO_OT_make_game_rig, ANGELO_OT_extract_root_motion,
           ANGELO_OT_export_action_clips, ANGELO_OT_pose_body, ANGELO_OT_auto_rig, ANGELO_OT_auto_rig_propose)


# The Rig group's rows (RIG_GROUP).
MENU_IDS = ("rig_auto", "rig_pose_body", "rig_retarget", "rig_game_rig", "rig_root_motion", "rig_clips", "rig_twist")


def register():
    from . import chat_destinations, rig_auto_markers, rig_twist_ui
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    rig_auto_markers.register()   # The marker modal: Rig from Markers' one new piece of UI.
    rig_twist_ui.register()   # Set Twist Limits and the armature's Twist Limits panel.
    # The chat bar's + menu: the person's way to each operator.
    menu = (
        chat_destinations.Feature(
            "rig_auto", n_("Rig from Markers"),
            n_("Rig a standing character: correct the joints found on it as markers, then build a Rigify rig"),
            glyph="rig_markers", order=46, operator="angelo.auto_rig", owner="rigging_ops", opens="tool"),
        chat_destinations.Feature(
            "rig_pose_body", n_("Pose Body"),
            n_("Pose the whole body from hand, foot, head or hip targets with balance and joint limits"),
            glyph="rig_pose", order=46, operator="angelo.pose_body", owner="rigging_ops", opens="dialog"),
        chat_destinations.Feature(
            "rig_retarget", n_("Retarget animation"), n_("Copy the other selected rig's animation onto the active one"),
            glyph="rig_retarget", order=47, operator="angelo.retarget_animation", owner="rigging_ops", opens="dialog"),
        chat_destinations.Feature(
            "rig_game_rig", n_("Make game rig"),
            n_("A deform-only copy named for Unreal, Unity or Godot, actions baked"), glyph="rig_game", order=48,
            operator="angelo.make_game_rig", owner="rigging_ops", opens="done"),
        chat_destinations.Feature(
            "rig_root_motion", n_("Root motion"), n_("Move the hips' travel to the root bone, or keep it in place"),
            glyph="rig_root", order=49, operator="angelo.extract_root_motion", owner="rigging_ops", opens="done"),
        chat_destinations.Feature(
            "rig_clips", n_("Export clips"), n_("One animation clip per action, the way each engine imports them"),
            glyph="rig_clips", order=50, operator="angelo.export_action_clips", owner="rigging_ops", opens="files"),
        chat_destinations.Feature(
            "rig_twist", n_("Twist limits"), n_("How far each joint may turn about its own length, as a body's"),
            glyph="rig_twist", order=53, operator="angelo.set_twist_limits", owner="rigging_ops", opens="done"))
    for item in menu:
        chat_destinations.register(item)


def unregister():
    from . import chat_destinations, rig_auto_markers, rig_twist_ui
    for feature_id in MENU_IDS:
        chat_destinations.unregister(feature_id)
    rig_twist_ui.unregister()
    rig_auto_markers.unregister()
    for cls in reversed([cls for cls in CLASSES if getattr(cls, "is_registered", False)]):   # Part-way too.
        bpy.utils.unregister_class(cls)
