# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Face Expressions' operators (doc/angelo/face_expressions.rst): the hand tool's steps and the agent's route share
them (EXEC_DEFAULT runs every one without a viewport).

1. ``angelo.face_markers``: propose the landmarks on the active face mesh and show them as markers to check.
2. ``angelo.face_expressions``: the 52 ARKit shape keys from the markers (or ``landmarks`` given as JSON), on the
   face mesh and every other mesh chosen with it (eyeballs, teeth, tongue); facts and checks are stored on each
   Key (``angelo_face_checks``) and reported.
3. ``angelo.face_capture``: a recorded face-tracking take as keys on those shape keys, by ARKit name in any spelling,
   so it drives a face made here or any face whose keys carry those names.

``angelo.face_markers_confirm`` (Markers Look Right, ``face_rig_confirm``) is the person's own vouching for the
markers: the landmark check trusts only what the proposal found or the person confirmed (face_rig_trust).
"""

import json
import os
import uuid

import bpy
import numpy as np
from bpy_extras.io_utils import ImportHelper

from . import (face_rig_blender as fb, face_rig_capture as capture, face_rig_facts as facts,
               face_rig_landmarks as finder, face_rig_parts as parts, face_rig_shapes as shapes, face_rig_spec as spec,
               face_rig_trust as trust, grant_guard)
from .display_text import Text, error_message
from .ui_text import iface_, list_join, n_, plural_

FORWARD = (("AUTO", n_("Automatic"), n_("Found from the head's symmetry and its nose")),
           ("-Y", n_("-Y (Front View)"), ""), ("+Y", n_("+Y"), ""), ("-X", n_("-X"), ""), ("+X", n_("+X"), ""),
           ("-Z", n_("-Z"), ""), ("+Z", n_("+Z"), ""))
UP = (("+Z", n_("+Z (World Up)"), ""), ("-Z", n_("-Z"), ""), ("+Y", n_("+Y"), ""), ("-Y", n_("-Y"), ""),
      ("+X", n_("+X"), ""), ("-X", n_("-X"), ""))
AXES = {"AUTO": None, "-Y": (0.0, -1.0, 0.0), "+Y": (0.0, 1.0, 0.0), "-X": (-1.0, 0.0, 0.0), "+X": (1.0, 0.0, 0.0),
        "-Z": (0.0, 0.0, -1.0), "+Z": (0.0, 0.0, 1.0)}
CHECKS = "angelo_face_checks"
GROUP = "Face capture"   # i18n: a data name (the F-curve group of a take's own curves: what a later take replaces)
LINEAR = 1   # Keyframe.interpolation's LINEAR, as foreach_set takes it (BEZT_IPO_LIN).


ALLOW_LARGE = n_("Allow Large Meshes")
ALLOW_LARGE_TIP = n_("Run on meshes past the size this step finishes within ten seconds at (it may freeze Angelo "
                     "for longer)")


LARGE_ASK = n_("These meshes have {count} vertices: this step may freeze Angelo for many seconds")
RUN_ANYWAY = n_("Run Anyway")
PERSON_ONLY = n_("Only the person can turn on Remake Edited or Allow Large Meshes: ask them")
EDITED_ASK = n_("Kept the expressions the person edited ({names}): ask them whether to remake them")


def _vertices(context):
    """The vertices a step would read: the face and the meshes chosen with it inside its bounds (``_chosen``), as the
    size refusal counts them (v7 break-it review, N3)."""
    try:
        head, others = _chosen(context)
    except fb.FaceError:
        return 0
    return sum(len(o.data.vertices) for o in (head, *others))


def _persons_switches(operator):
    """The switches only the person turns on (v7 break-it review, S1): refused while agent code runs, so an agent that
    reads "turn on Remake Edited" asks the person instead of overwriting their sculpts or freezing Angelo."""
    wanted = operator.allow_large or getattr(operator, "replace_edited", False)
    if wanted and grant_guard.inside_agent_code():
        raise fb.FaceError(Text(PERSON_ONLY))


def _large_invoke(operator, context):
    """F3 and Blender's own buttons: past the size bound, the person is asked (Allow Large Meshes ticked, Run Anyway)
    instead of refused with a switch they could not reach (v5 break-it review, S3)."""
    try:   # A script's INVOKE with a person's switch preset never reaches the person's click (v9 break-it, S3).
        _persons_switches(operator)
    except fb.FaceError as error:
        operator.report({"ERROR"}, error_message(error))
        return {"CANCELLED"}
    count = _vertices(context)
    if count > spec.MAX_VERTICES and not operator.allow_large:
        operator.allow_large = True
        operator.asking_size = True   # The dialog shows only the size question (``draw``).
        return context.window_manager.invoke_props_dialog(operator, title=iface_(LARGE_ASK, count=count),
                                                          confirm_text=iface_(RUN_ANYWAY))
    return operator.execute(context)


def _within_size(objects, allow_large):
    """Refuses, before any work, chosen meshes whose vertices together pass ``spec.MAX_VERTICES``."""
    count = sum(len(o.data.vertices) for o in objects)
    if count > spec.MAX_VERTICES and not allow_large:
        raise fb.FaceError(Text(n_("The chosen meshes have {count} vertices, past {limit}: this step would freeze "
                                   "Angelo for many seconds. Use a lighter copy, or turn on Allow Large Meshes"),
                                count=count, limit=spec.MAX_VERTICES))


def _chosen(context):
    head = fb.face_of(context)
    if head is None:
        raise fb.FaceError(iface_("Select the face mesh (make it active) first"))
    others = [o for o in context.selected_objects if o.type == "MESH" and o is not head]   # Eyes, teeth, tongue.
    return head, [o for o in others if fb.within(o, head)]


def _left_out(context, head, others):
    """Selected meshes outside the face's bounds, left out of the face (never given keys): said, never silent."""
    chosen = {o.as_pointer() for o in (head, *others)}
    return sorted(o.name for o in context.selected_objects if o.type == "MESH" and o.as_pointer() not in chosen)


class ANGELO_OT_face_markers(bpy.types.Operator):
    bl_idname = "angelo.face_markers"
    bl_label = n_("Find Face Landmarks")
    bl_description = n_("Place markers on the face's eyes, nose, mouth, chin, brows and jaw hinge to check before "
                        "making expressions")
    bl_options = {"REGISTER", "UNDO"}

    forward: bpy.props.EnumProperty(name="Face Looks Toward", items=FORWARD, default="AUTO",
                                    description="The world axis the face looks along")
    up: bpy.props.EnumProperty(name="Head's Up", items=UP, default="+Z",
                               description="The world axis the top of the head points along (a head lying on its back: "
                                           "the way it looks)")
    allow_large: bpy.props.BoolProperty(name=ALLOW_LARGE, description=ALLOW_LARGE_TIP, default=False,
                                         options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def invoke(self, context, _event):
        return _large_invoke(self, context)

    def draw(self, _context):
        for name in ("allow_large",) if getattr(self, "asking_size", False) else ("forward", "up", "allow_large"):
            self.layout.prop(self, name)

    def execute(self, context):
        try:
            _persons_switches(self)
            head, others = _chosen(context)
            _within_size((head, *others), self.allow_large)
            fb.check_own(context.scene, fb.markers(head, context.scene).values())   # Before anything is found.
            gathered = fb.Gathered(head, others)
            # The world's up and chosen front, in the face mesh's own space: an imported head often carries a
            # rotation (a Y-up file's), so its own +Z need not be up.
            to_head = np.array(head.matrix_world.to_3x3().inverted())
            up = to_head @ np.array(AXES[self.up])
            front = AXES[self.forward]
            if front is not None and abs(float(np.dot(front, AXES[self.up]))) > 0.5:
                raise fb.FaceError(Text(n_("The face cannot look along the head's up: choose another axis for one "
                                           "of them")))
            found = finder.propose(gathered.points, gathered.triangles, up / np.linalg.norm(up),
                                   None if front is None else to_head @ np.array(front),
                                   hints=fb.anime_hints(head))
        except (fb.FaceError, ValueError) as error:
            self.report({"ERROR"}, error_message(error))
            return {"CANCELLED"}
        spacing = float(np.linalg.norm(np.subtract(found.landmarks["EYE_L"], found.landmarks["EYE_R"])))
        fb.place_markers(context.scene, head, found.landmarks, found.status, 0.06 * spacing)
        left_out = _left_out(context, head, others)
        if left_out:
            self.report({"WARNING"}, iface_("Left out, outside the face: {names}", names=list_join(left_out)))
        guessed = sorted(n for n, s in found.status.items() if s == "GUESSED")
        # The evidence, for anyone reading the record without looking (face_rig_trust): where each landmark was
        # proposed and how it was found, how the way it looks was chosen (None: given), how the eyes were read.
        head[fb.STATUS] = json.dumps({"notes": found.notes, "guessed": guessed,
                                      "forward": [round(float(x), 6) for x in found.forward],
                                      "proposed": {k: [round(float(c), 7) for c in v]
                                                   for k, v in found.landmarks.items()},
                                      "status": found.status, "facing": found.facing,
                                      "eyes": {"by": found.eyes_by, "relief": found.eye_relief}})
        head[fb.STATUS] = json.dumps(dict(json.loads(head[fb.STATUS]),
                                          doubts=trust.check(json.loads(head[fb.STATUS]), found.landmarks)["doubts"]))
        if guessed:
            self.report({"WARNING"}, plural_(len(guessed), "Check {count} marker placed by proportion: {names}",
                                             "Check {count} markers placed by proportion: {names}",
                                             names=list_join(iface_(spec.LANDMARK_NAMES[n]) for n in guessed)))
        else:
            self.report({"INFO"}, iface_("Markers placed on the face's features; check them"))
        return {"FINISHED"}


class ANGELO_OT_face_expressions(bpy.types.Operator):
    bl_idname = "angelo.face_expressions"
    bl_label = n_("Make Face Expressions")
    bl_description = n_("Make the 52 standard expression shape keys (ARKit names) from the face's markers")
    bl_options = {"REGISTER", "UNDO"}

    landmarks: bpy.props.StringProperty(name="Landmarks", default="", options={"SKIP_SAVE"},
                                        description="JSON (name: [x, y, z]) in the face mesh's space; empty reads "
                                                    "the markers")
    replace_own: bpy.props.BoolProperty(name="Replace Earlier", default=True,
                                    description="Replace the expression keys made here before (keys made by hand "
                                                "with the same names are always kept)")
    allow_large: bpy.props.BoolProperty(name=ALLOW_LARGE, description=ALLOW_LARGE_TIP, default=False,
                                         options={"SKIP_SAVE"})
    replace_edited: bpy.props.BoolProperty(name="Remake Edited", default=False, options={"SKIP_SAVE"},
                                           description="Also remake expression keys made here that were changed "
                                                       "since, such as sculpted ones (kept unless this is on)")

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def invoke(self, context, _event):
        return _large_invoke(self, context)

    def draw(self, _context):   # The landmarks JSON is a script's parameter, never a field to fill in (N9).
        names = ("allow_large",) if getattr(self, "asking_size", False) else ("replace_own", "replace_edited",
                                                                                 "allow_large")
        for name in names:
            self.layout.prop(self, name)

    def execute(self, context):
        try:
            _persons_switches(self)
            head, others = _chosen(context)
            _within_size((head, *others), self.allow_large)
            if self.landmarks:
                raw = json.loads(self.landmarks)
                marks = spec.validate(raw)
            else:
                read = fb.read_markers(head, context.scene)
                if not read:
                    raise fb.FaceError(iface_("No face markers: run Find Face Landmarks first"))
                marks = spec.validate(read)
            gathered = fb.Gathered(head, others)
            found, radius, lids, part_notes = parts.classify(
                gathered.points, gathered.triangles, marks, gathered.same, kit=fb.anime_kit(gathered))
            offsets, notes = shapes.generate(gathered.points, marks, found, radius, lids)
            plan, outside = fb.plan_keys(gathered, offsets)
        except (fb.FaceError, ValueError) as error:
            self.report({"ERROR"}, error_message(error))
            return {"CANCELLED"}
        written = fb.write_keys(gathered, plan, self.replace_own, self.replace_edited)
        # Measured from the keys now on the meshes, kept ones included: a check is true of the file.
        written_off = fb.written_offsets(gathered, list(offsets))
        measured = facts.measure(gathered.points, gathered.triangles, written_off, marks)
        try:
            motion_sweep = facts.sweep_motion(gathered.points, gathered.triangles, written_off, marks)
            motion_sweep_summary = {
                "ok": motion_sweep["ok"], "poses_tested": motion_sweep["poses_tested"],
                "issue_count": motion_sweep["issue_count"], "issues": motion_sweep["issues"][:8],
            }
        except Exception:  # noqa: BLE001
            motion_sweep_summary = None
        try:
            proposal = json.loads(head.get(fb.STATUS, "{}"))
        except ValueError:
            proposal = {}
        results = facts.checks(measured) + [trust.check(proposal, marks)]
        kept = sorted({name for entry in written.values() for name in entry["kept"]})
        edited = sorted({name for entry in written.values() for name in entry["edited"]})
        if outside:
            note = "mesh %s has %d user(s) outside the choice: they get the same keys"   # i18n: an agent record's note
            notes = notes + [note % (m, n) for m, n in sorted(outside.items())]
        left_out = _left_out(context, head, others)
        if left_out:
            notes = notes + ["left out, outside the face: " + ", ".join(left_out)]   # i18n: an agent record's note
        if edited:   # The agent reads the record: these keys are the person's sculpts, theirs to remake.
            note = "the person's edited keys, theirs to remake (ask them): "   # i18n: an agent record's note
            notes = notes + [note + ", ".join(edited)]
        # ``run`` ties the head and its parts' records together whatever they are renamed to (v7 break-it review, S2);
        # ``own`` is each object's own written/kept lists, so nothing is looked up by name.
        record = {"checks": results, "motion_sweep": motion_sweep_summary, "notes": notes + part_notes, "written": written, "kept": kept,
                  "run": uuid.uuid4().hex,
                  "landmarks_from": "parameter" if self.landmarks else "markers",
                  "landmarks": {k: [round(float(c), 7) for c in v] for k, v in marks.items()},
                  "edited": edited, "parts": {k: (v if isinstance(v, bool) else len(v)) for k, v in found.items()}}
        seen = set()
        for obj in gathered.objects:   # Each Key once, with its first user's lists (a shared mesh: v9 review, N8).
            key = obj.data.shape_keys
            if key.as_pointer() not in seen:
                seen.add(key.as_pointer())
                key[CHECKS] = json.dumps(dict(record, own=written.get(obj.name, {}), head=obj == head))
        failed = [c["name"] for c in results if not c["passed"]]
        count = len(written.get(head.name, {}).get("written", ()))
        if left_out:
            self.report({"WARNING"}, iface_("Left out, outside the face: {names}", names=list_join(left_out)))
        if edited and grant_guard.inside_agent_code():   # The agent reads reports too: it asks, never remakes.
            self.report({"WARNING"}, iface_(EDITED_ASK, names=list_join(edited)))
        elif edited:
            self.report({"WARNING"}, plural_(len(edited),
                                             "Kept {count} expression you edited: {names}. Turn on Remake Edited to "
                                             "remake it", "Kept {count} expressions you edited: {names}. Turn on "
                                             "Remake Edited to remake them", names=list_join(edited)))
        if failed:
            self.report({"WARNING"}, iface_("{expressions} made; check: {names}",
                                            names=list_join(iface_(spec.CHECK_NAMES.get(n, n)) for n in failed),
                                            expressions=plural_(count, "{count} expression", "{count} expressions")))
        else:
            self.report({"INFO"}, iface_("{expressions} made on {objects}",
                                         expressions=plural_(count, "{count} expression", "{count} expressions"),
                                         objects=plural_(len(gathered.objects), "{count} object", "{count} objects")))
        return {"FINISHED"}


BOARD_ELSEWHERE = n_("{object}'s controls belong to {other}: add controls to {object} first")
BOARD_DELETED = n_("{object}'s face controls were deleted, and their drivers still hold its expressions: add Face "
                   "Controls again")


def _board_gone(key):
    """Whether ``key`` still carries a deleted board's drivers (its ``cap`` variable, every target gone): they hold
    each shape at 0, so a take keyed onto the shapes would never show (v11 break-it review, N4)."""
    drivers = key.animation_data.drivers if key.animation_data is not None else ()
    for curve in drivers:
        variables = list(curve.driver.variables)
        if any(v.name == "cap" for v in variables) and all(t.id is None for v in variables for t in v.targets):
            return True
    return False


def _paths(obj):
    """(owner ID, its Blender type, {shape: data path}) a take keys for face ``obj``: its control board's capture
    properties when it has one made for it (face_rig_controls), else its shape keys found by ARKit name in any
    spelling. A Key still linked to a board made for another face (a head copied alone) is refused, never keyed onto
    the other face's board (v7 break-it review, S3)."""
    key = obj.data.shape_keys
    controls, faces = fb.board_of(obj)
    if controls is not None:
        if not fb.serves(controls, obj):
            raise capture.CaptureError(Text(BOARD_ELSEWHERE, object=obj.name, other=list_join(faces) or controls.name))
        return controls, "OBJECT", {shape: '["%s"]' % shape for shape in spec.SHAPES if shape in controls}
    if _board_gone(key):
        raise capture.CaptureError(Text(BOARD_DELETED, object=obj.name))
    paths = {}
    for block in key.key_blocks:
        shape = spec.canonical(block.name)
        if shape is not None and shape not in paths:
            paths[shape] = 'key_blocks["%s"].value' % bpy.utils.escape_identifier(block.name)   # i18n: an RNA data path
    return key, "KEY", paths


def _linked_action(owner):
    """Refuses, before anything is written, an owner whose animation is a linked file's, or one whose Action plays
    from more than its bottom layer: a take is absolute shape values, written into the bottom layer only while it
    alone plays (anim_channels.absolute_check; doc/angelo/animation_layers.rst). Every owner is checked before the
    first is written."""
    from . import anim_channels
    animation = owner.animation_data
    action = animation.action if animation is not None else None
    if action is not None and not anim_channels.action_editable(action):
        raise capture.CaptureError(Text(n_("{object}'s animation comes from a linked file: make it local first"),
                                        object=owner.name))
    try:
        anim_channels.absolute_check(action, animation.action_slot if animation is not None else None)
    except anim_channels.AnimationError as error:
        silent = (error.details or {}).get("bottom") == "silent"
        raise capture.CaptureError(Text(n_(
            "The action {names} has a curve baked to samples: convert it to keyframes first (Graph Editor: Key > "
            "Samples to Keys)") if error.code == "CURVE_SAMPLED" else n_(
            "The action {names}'s bottom animation layer is muted or has no influence, so keys written into it would "
            "not play: unmute it or raise its influence first") if silent else n_(
            "The action {names} plays from more than its bottom animation layer: merge its layers first (Merge All "
            "in the Animation Layers panel)"), names=action.name)) from None


def _plan_write_curves(owner, paths, curves):
    """Read-only dry plan: return ``(writable_dict, theirs_list)`` without deleting any existing take curves."""
    used = {shape: paths[shape] for shape in curves if shape in paths}
    if not used:
        return {}, []
    from . import anim_channels
    bag = anim_channels.bottom_channelbag(owner, ensure=False)
    theirs = []
    if bag is not None:
        for shape, path in list(used.items()):
            existing = bag.fcurves.find(path, index=0)
            if existing is not None and not (existing.group is not None and existing.group.name == GROUP):
                theirs.append(shape)
                del used[shape]
    return used, theirs


def _write_curves(owner, id_type, paths, curves, name):
    """(shapes keyed, earlier take's curves replaced, shapes left to the person's own keys): a linear curve per shape
    the take has and ``paths`` names, added to the owner's current Action and slot when it has one, else to a new
    Action ``name``. Only replaces an earlier take once at least one incoming shape is writable (never deletes a
    previous performance if all incoming channels conflict with artist keys)."""
    used, theirs = _plan_write_curves(owner, paths, curves)
    if not used:
        return 0, 0, theirs
    animation = owner.animation_data or owner.animation_data_create()
    action = animation.action
    if action is None:
        action = bpy.data.actions.new(name)
        animation.action = action
    slot = animation.action_slot
    if slot is None:
        slot = action.slots.new(id_type=id_type, name=owner.name)
        animation.action_slot = slot
    from . import anim_channels
    bag = anim_channels.bottom_channelbag(owner, ensure=True)   # _linked_action admitted it for every owner first.
    earlier = [curve for curve in bag.fcurves if curve.group is not None and curve.group.name == GROUP]
    for curve in earlier:
        bag.fcurves.remove(curve)
    replaced = len(earlier)
    # After the removals: Blender deletes a group whose last curve goes, so it is looked up (or made) only now.
    group = next((g for g in bag.groups if g.name == GROUP), None) or bag.groups.new(GROUP)
    for shape, path in used.items():
        frames, values = curves[shape]
        curve = bag.fcurves.new(path, index=0)
        curve.group = group
        curve.keyframe_points.add(len(frames))
        curve.keyframe_points.foreach_set("co", np.column_stack([frames, values]).astype(np.float32).ravel())
        # A take's rows are samples: straight lines, never overshooting curves (one call, not one per key).
        curve.keyframe_points.foreach_set("interpolation", np.full(len(frames), LINEAR, np.int32))
        curve.update()
    return len(used), replaced, theirs


class ANGELO_OT_face_capture(bpy.types.Operator, ImportHelper):
    bl_idname = "angelo.face_capture"
    bl_label = n_("Import Face Capture")
    bl_description = n_("Key a recorded face-tracking take (CSV with ARKit shape names) onto the chosen faces")
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".csv"
    filter_glob: bpy.props.StringProperty(default="*.csv;*.txt", options={"HIDDEN"})
    start_frame: bpy.props.IntProperty(name="Start Frame", default=1, description="The take's first row's frame")
    rate: bpy.props.FloatProperty(name="Take Rate", default=0.0, min=0.0, max=1000.0,
                                  description="Rows per second when the take does not say; 0 reads it")
    smoothing: bpy.props.FloatProperty(name="Smoothing", default=0.02, min=0.0, max=1.0, unit="TIME_ABSOLUTE",
                                       description="Seconds of smoothing (no lag): steadies tracking jitter")
    smoothing_mode: bpy.props.EnumProperty(
        name="Smoothing Mode",
        items=(
            ("ADAPTIVE", "Adaptive (Blink-Safe)", "Zero-phase region-adaptive smoothing that keeps fast blinks and speech crisp"),
            ("GAUSSIAN", "Uniform Gaussian", "Uniform zero-phase Gaussian smoothing across all channels"),
            ("NONE", "None", "Keep raw sampled values without temporal smoothing"),
        ),
        default="ADAPTIVE",
        description="Temporal smoothing strategy applied to imported facial capture curves",
    )
    strength: bpy.props.FloatProperty(name="Expression Scale", default=1.0, min=0.0, max=4.0,
                                      description="Multiplier on every imported expression weight (clamped to 0..1; not smoothing strength)")

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def execute(self, context):
        targets = [o for o in context.selected_objects if o.type == "MESH" and o.data.shape_keys is not None]
        if context.active_object is not None and context.active_object not in targets \
                and context.active_object.type == "MESH" and context.active_object.data.shape_keys is not None:
            targets.append(context.active_object)
        if not targets:
            self.report({"ERROR"}, iface_("Select a face with expression shape keys first"))
            return {"CANCELLED"}
        try:
            if os.path.getsize(self.filepath) > capture.MAX_BYTES:
                raise capture.CaptureError(iface_("The take is too large"))
            with open(self.filepath, encoding="utf-8-sig", errors="strict") as handle:
                take = capture.read(handle.read(), self.rate or None)
            scene = context.scene
            fps = scene.render.fps / scene.render.fps_base
            strength = {shape: self.strength for shape in take.values}
            curves = capture.curves(take, fps, self.start_frame, self.smoothing, strength, smoothing_mode=self.smoothing_mode)
        except (OSError, UnicodeDecodeError, MemoryError, capture.CaptureError) as error:
            self.report({"ERROR"}, error_message(error))
            return {"CANCELLED"}
        title = os.path.splitext(os.path.basename(self.filepath))[0]
        owners = {}
        try:   # Every refusal before anything is written: another face's board, linked data or animation.
            for obj in targets:
                owner, id_type, paths = _paths(obj)
                owners.setdefault(int(owner.session_uid), (owner, id_type, paths))   # A board shared by many faces: once.
            fb.check_writable(targets + [owner for owner, kind, _ in owners.values() if kind == "OBJECT"])
            for owner, _kind, _paths_ in owners.values():
                _linked_action(owner)
            # Preflight writable channels across ALL owners before deleting any earlier take curves
            plans = [_plan_write_curves(owner, paths, curves) for owner, _kind, paths in owners.values()]
            if not any(writable for writable, _theirs in plans):
                theirs_all = sorted({s for _w, th in plans for s in th})
                if theirs_all:
                    self.report({"ERROR"}, kept_message(theirs_all))
                else:
                    self.report({"ERROR"}, iface_("None of the chosen faces has shape keys the take names"))
                return {"CANCELLED"}
            results = [_write_curves(owner, kind, paths, curves, title) for owner, kind, paths in owners.values()]
        except (fb.FaceError, capture.CaptureError) as error:
            self.report({"ERROR"}, error_message(error))
            return {"CANCELLED"}
        keyed = sum(count > 0 for count, _replaced, _theirs in results)
        replaced = sum(replaced for _count, replaced, _theirs in results)
        theirs = sorted({shape for _count, _replaced, shapes_ in results for shape in shapes_})
        if not keyed:
            if theirs:
                self.report({"ERROR"}, kept_message(theirs))
                return {"CANCELLED"}
            self.report({"ERROR"}, iface_("None of the chosen faces has shape keys the take names"))
            return {"CANCELLED"}
        last = self.start_frame + int(round(take.duration * fps))
        if scene.frame_end < last:
            scene.frame_end = last
        self.report({"WARNING"} if theirs else {"INFO"},
                    keyed_message(len(curves) - len(theirs), keyed, take.duration, replaced, theirs))
        return {"FINISHED"}


def kept_message(theirs):
    """Shapes the person keyed themselves, left out of a take: named, so they can delete theirs to take it there."""
    return iface_("Your own keys on {shapes} were kept, so the take left them out: {names}", names=list_join(theirs),
                  shapes=plural_(len(theirs), "{count} shape", "{count} shapes"))


def keyed_message(shapes, objects, seconds, replaced, theirs=()):
    """The report after a take is keyed: what was keyed, the earlier take's curves it replaced on the same shapes,
    and the shapes it left to the person's own keys."""
    text = iface_("{shapes} keyed on {objects}, {seconds} s", seconds="%.1f" % seconds,
                  shapes=plural_(shapes, "{count} shape", "{count} shapes"),
                  objects=plural_(objects, "{count} object", "{count} objects"))
    if replaced:
        text = iface_("{keyed}; replaced the earlier take on {curves}", keyed=text,
                      curves=plural_(replaced, "{count} shape", "{count} shapes"))
    if theirs:
        text = iface_("{keyed}. {kept}", keyed=text, kept=kept_message(theirs))
    return text


CLASSES = (ANGELO_OT_face_markers, ANGELO_OT_face_expressions, ANGELO_OT_face_capture)
