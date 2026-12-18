# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rig from Markers on Rigify in Blender (doc/angelo/rigging.rst, "Rig from Markers"): a standing character's mesh
gets Rigify's human metarig fitted to its landmarks, Rigify generates the rig, and the mesh is skinned to it.

1. **Landmarks** from the evaluated mesh in world space (``rig_auto_landmarks``), or the markers stored on the mesh
   (``MARKERS_KEY``, in the mesh object's own space, so they move with it; written by the marker modal and by the
   agent's proposal). Which of them the person placed is recorded in the grant authority's ledger in C (``CHECKED``),
   which no script can write: a stored marker is the person's only when that record matches it on the same mesh. One
   evaluation serves the landmarks and the mesh's signature; a body that is not standing is refused
   (``Body.lying``).
2. **Metarig**: Rigify's own human metarig, added with its operator and fitted bone by bone (``rig_auto_fit``); roll
   axes are aligned with ``EditBone.align_roll``. The metarig is kept (hidden), so the person can adjust it and
   generate again, Rigify's own workflow.
3. **Generate**: ``pose.rigify_generate``. The rig has Rigify's IK/FK switches and snapping in its own panel.
4. **Skin** (``rig_auto_skin``): Blender's automatic weights, or where they leave vertices unweighted a voxel-remeshed
   stand-in of the evaluated mesh through Data Transfer, onto the deform bones' groups only. All built-in operators;
   a failure of one is a translated ``RigError`` naming the step.
5. **Joint limits** (``rig_auto_limits``): editable rotation limits and finger coupling, with twist ranges
   stored by ``rig_twist.write`` for posing and retargeting too.

What a build refuses, and what it keeps (the mesh's place and parent, the person's groups and weights, the objects
that exist), is ``rig_auto_skin``'s: the mesh never moves, and a failed build puts everything back. Separate meshes
inside the character's bounds are named as left out (``left_out``). Main thread, inside the operator's one Undo step.
Nothing here runs inside agent code (``build`` and ``_build`` are ``grant_guard.entry`` points): an agent proposes
markers and the person builds.
"""

import hashlib

import bpy
import numpy as np

from . import rig_auto_fingers, rig_auto_fit, rig_auto_landmarks, mesh_buffers
from . import rig_auto_skin as skinning
from .rig_edit import RigError

MARKERS_KEY = "angelo_rig_markers"   # on the mesh object: {marker: [x, y, z]} in the object's own space
MESH_KEY = "angelo_rig_markers_mesh"   # on the mesh object: the evaluated mesh they were placed on (``signature``)
STEPS = 4                            # the build's steps for ``progress``: landmarks, metarig, generate, skin
CHECKED = "rig_markers_checked"      # the C ledger: "<mesh session uid>/<marker>" -> the person's placed marker
ALL_MARKERS = rig_auto_landmarks.MARKERS + rig_auto_fingers.MARKERS   # the body's and the set fingertips
METARIG_OF = "angelo_metarig_of"     # on the metarig and the rig: the mesh they were made for


def mesh_arrays(obj, depsgraph, local=False):
    """World-space (or, ``local``, object-space) vertices (n, 3) and triangles (m, 3) of ``obj`` as evaluated."""
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        mesh.calc_loop_triangles()
        co = np.empty(len(mesh.vertices) * 3)
        mesh_buffers.read_positions(mesh, co)
        tris = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int64)
        mesh.loop_triangles.foreach_get("vertices", tris)
    finally:
        evaluated.to_mesh_clear()
    co = co.reshape(-1, 3)
    if not local:
        matrix = np.array(obj.matrix_world)
        co = co @ matrix[:3, :3].T + matrix[:3, 3]
    return co, tris.reshape(-1, 3)


def find_landmarks(context, obj):
    """The landmarks of ``obj`` as evaluated, from one evaluation that also gives its ``signature`` (``found.mesh``)."""
    local, triangles = mesh_arrays(obj, context.evaluated_depsgraph_get(), local=True)
    matrix = np.array(obj.matrix_world)
    found = rig_auto_landmarks.find(local @ matrix[:3, :3].T + matrix[:3, 3], triangles)
    depth = found.body.lying()
    if depth is not None:   # Lying along Y or X (four legs stand: doubted, never refused): no joints to find.
        raise RigError("not_standing", "%d%%" % round(100 * depth))
    found.mesh = _signature(local)
    return found


def _signature(co):
    if not len(co):
        return "0"
    low, high = co.min(axis=0), co.max(axis=0)
    step = max(float(np.linalg.norm(high - low)), 1e-9) * 1e-4
    return "%d:%s" % (len(co), ",".join(str(int(round(c / step))) for c in np.concatenate([low, high])))


def signature(context, obj, found=None):
    """The evaluated mesh in the object's own space, as text: its vertex count and bounds (to a ten-thousandth of
    its size). Markers placed on another mesh, or before the mesh was edited, are shown "to check". ``found`` (from
    ``find_landmarks`` on this mesh, just now) saves evaluating the mesh again."""
    if found is not None and getattr(found, "mesh", None):
        return found.mesh
    return _signature(mesh_arrays(obj, context.evaluated_depsgraph_get(), local=True)[0])


def _local(obj, world):
    inverse = np.linalg.inv(np.array(obj.matrix_world))
    return np.asarray(world, dtype=np.float64) @ inverse[:3, :3].T + inverse[:3, 3]


def stored_local(obj):
    raw = obj.get(MARKERS_KEY)
    if not raw or not hasattr(raw, "items"):
        return {}
    return {str(k): np.array([float(c) for c in v][:3]) for k, v in raw.items()
            if str(k) in ALL_MARKERS and len(v) >= 3}


def stored_markers(obj):
    """The stored markers in world space, where the object is now."""
    matrix = np.array(obj.matrix_world)
    return {name: p @ matrix[:3, :3].T + matrix[:3, 3] for name, p in stored_local(obj).items()}


def store_markers(context, obj, world, found=None):
    obj[MARKERS_KEY] = {name: [float(c) for c in _local(obj, point)] for name, point in world.items()
                        if name in ALL_MARKERS}
    obj[MESH_KEY] = signature(context, obj, found)


def _digest(mesh, name, local):
    text = "%s|%s|%s" % (mesh, name, ",".join("%.6f" % float(c) for c in local))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _key(obj, name):
    return "%d/%s" % (obj.session_uid, name)


def define_ledger():
    """The ledger's namespace for the person's markers (once, before any agent script: at register)."""
    from . import grant_authority
    if grant_authority.GUARD is not None:
        try:
            grant_authority.GUARD.define(CHECKED, "")
        except PermissionError:
            pass


def record_checked(context, obj, names):
    """The person placed ``names`` (the marker modal, on their own Enter): their stored places go into the ledger. An
    agent script, or a modal one started, cannot write it (C refuses), so it can never make a marker look placed."""
    from . import grant_authority
    guard, mesh, local = grant_authority.GUARD, obj.get(MESH_KEY, ""), stored_local(obj)
    if guard is None or agent_acting():
        return False
    pairs = [(_key(obj, n), _digest(mesh, n, local[n])) for n in names if n in local]
    try:
        guard.automatic(lambda: [guard.set(CHECKED, key, value) for key, value in pairs])
    except PermissionError:
        return False
    return True


def placed_by_person(context, obj, found=None):
    """The stored markers the person placed, on this same mesh, where they left them."""
    from . import grant_authority
    mesh, local = obj.get(MESH_KEY, ""), stored_local(obj)
    if not local or mesh != signature(context, obj, found):
        return set()
    return {name for name, point in local.items()
            if grant_authority.value(CHECKED, _key(obj, name)) == _digest(mesh, name, point)}


def agent_acting():
    """Agent code runs here now (``grant_guard.inside_agent_code``: an agent script, a timer or handler it left, or
    the modal of an operator one started): Rig from Markers neither opens nor builds then. The agent proposes; only the
    person opens the markers and builds."""
    from . import grant_guard
    return grant_guard.inside_agent_code()


def _ensure_rigify():
    """Rigify on, as Preferences turns it on: its ``register`` reads its own entry in ``preferences.addons`` and
    stops before registering its rig types' parameters without one (then generating fails on a missing parameter).
    True when this call turned it on. Turning an add-on on changes the person's preferences, so an agent script's
    Rig from Markers never does it (``grant_guard.script_running``): it is refused, saying Rigify must be on."""
    import addon_utils
    from . import grant_guard
    if "rigify" in bpy.context.preferences.addons and _rigify_ready():
        return False
    if grant_guard.script_running():
        raise RigError("rigify_off")
    if "rigify" not in bpy.context.preferences.addons:
        if addon_utils.check("rigify")[1]:
            addon_utils.disable("rigify")
        addon_utils.enable("rigify", default_set=True, persistent=True)
    if not _rigify_ready():
        raise RigError("no_rigify")
    return True


def _rigify_ready():
    """Rigify's operators registered (``bpy.ops`` answers any name, so the classes are looked up)."""
    return all(hasattr(bpy.types, name) for name in ("OBJECT_OT_armature_human_metarig_add", "POSE_OT_rigify_generate"))


def _order(bones):
    """Parents before children."""
    done, out = set(), []

    def visit(name):
        if name in done:
            return
        parent = bones[name]["parent"]
        if parent in bones:
            visit(parent)
        done.add(name)
        out.append(name)
    for name in bones:
        visit(name)
    return out


def _fit_metarig(context, metarig, body, points, measures):
    skinning.op("mode", bpy.ops.object.mode_set, mode='EDIT')
    edit = metarig.data.edit_bones
    bones = {b.name: {"head": np.array(b.head), "tail": np.array(b.tail), "z_axis": np.array(b.z_axis),
                      "parent": b.parent.name if b.parent else None, "connect": b.use_connect} for b in edit}
    fitted, notes = rig_auto_fit.fit(bones, points, measures)
    for name in _order(bones):
        head, tail, axis = fitted[name]
        bone = edit[name]
        bone.head = tuple(body.to_world(head))
        bone.tail = tuple(body.to_world(tail))
        bone.align_roll(tuple(body.direction_to_world(axis)))
    skinning.op("mode", bpy.ops.object.mode_set, mode='OBJECT')
    return notes


def left_out(context, obj):
    """Visible meshes beside ``obj`` that are not rigged with it: a separate head, hands, eyes, hair or clothes (their
    bounds' centre inside the character's bounds, and no larger than the character along any axis, so a floor or a
    backdrop is never one). The receipt names them, so a part left behind is never a surprise."""
    def bounds(o):
        corners = np.array([list(c) + [1.0] for c in o.bound_box]) @ np.array(o.matrix_world).T
        return corners[:, :3].min(axis=0), corners[:, :3].max(axis=0)
    low, high = bounds(obj)
    margin = 0.02 * float(max(high - low))
    out = []
    for other in context.view_layer.objects:
        if other is obj or other.type != 'MESH' or not other.visible_get():
            continue
        if any(m.type == 'ARMATURE' and m.object for m in other.modifiers) or (
                other.parent is not None and other.parent.type == 'ARMATURE'):
            continue
        a, b = bounds(other)
        centre = 0.5 * (a + b)
        if np.all(centre >= low - margin) and np.all(centre <= high + margin) and np.all(b - a <= high - low + margin):
            out.append(other.name)
    return sorted(out)


def build(context, obj, skin='AUTO', use_markers=True, progress=None):
    """Rig ``obj`` (a mesh object): returns ``{"rig", "metarig", "skin", "notes", "markers", "left_out", ...}``.
    ``progress(step)`` hears each of ``STEPS`` begin (the person's build shows it)."""
    tell = progress or (lambda _step: None)
    refused = skinning.refusal_code(obj)
    if refused is not None:
        raise refused
    if context.mode != 'OBJECT':
        skinning.op("mode", bpy.ops.object.mode_set, mode='OBJECT')
    tell(0)
    try:
        found = find_landmarks(context, obj)
    except ValueError:
        raise RigError("no_character") from None
    body = found.body
    points = dict(found.points)
    placed = stored_markers(obj) if use_markers else {}
    for name, world in placed.items():
        if name in ALL_MARKERS:
            points[name] = body.from_world(world)
    missing = [n for n in rig_auto_fit.REQUIRED if n not in points]
    if missing:
        raise RigError("no_landmarks", *missing)
    turned_on = _ensure_rigify()
    kept = skinning.Snapshot(obj, body.height)
    try:
        result = _build(context, obj, found, points, skin, kept, tell)
        result["rigify_turned_on"] = turned_on
        result["left_out"] = left_out(context, obj)
        return result
    except BaseException:
        kept.restore()   # A cancelled operator gets no Undo step: never leave half a rig behind.
        raise


def _polish_rigify(rig):
    """Post-generation Rigify ergonomics: lock forearm_fk Y (routing pronation cleanly through hand_fk where
    B-bone/segment twist distribution operates) and add a leaf-only soft auto-clavicle follow on DEF-shoulder."""
    for s in ("L", "R"):
        fk = rig.pose.bones.get("forearm_fk." + s)
        if fk is not None:
            fk.lock_rotation[1] = True
        sh = rig.pose.bones.get("DEF-shoulder." + s)
        ua = rig.pose.bones.get("ORG-upper_arm." + s)
        if sh is not None and ua is not None and not sh.bone.children:
            con = sh.constraints.new('COPY_ROTATION')
            con.name = "Angelo Auto Clavicle"
            con.target = rig
            con.subtarget = ua.name
            con.owner_space = 'LOCAL'
            con.target_space = 'LOCAL'
            con.mix_mode = 'AFTER'
            con.use_x, con.use_y, con.use_z = True, False, True
            con.influence = 0.22


def _attach_children(context, obj, rig, body, points, kept):
    """Attach direct child meshes parented to ``obj`` (e.g. anime eye kits, hair, garments) so they follow the rig:
    head-region attachments bone-parent to DEF-spine.006; body-spanning garments get Data-Transfer skinning."""
    head_bone = "DEF-spine.006" if "DEF-spine.006" in rig.data.bones else None
    neck_z = float(body.to_world(points["NECK"])[2]) if "NECK" in points else (body.floor + 0.80 * body.height)
    children = [o for o in bpy.data.objects if o.parent is obj and o.type == 'MESH' and o.visible_get()
                and not any(m.type == 'ARMATURE' and m.object for m in o.modifiers)]
    for child in children:
        kept.watch_child(child)
        corners = np.array([list(c) + [1.0] for c in child.bound_box]) @ np.array(child.matrix_world).T
        lo_z, hi_z = float(corners[:, 2].min()), float(corners[:, 2].max())
        if head_bone is not None and lo_z >= neck_z - 0.03 * body.height:
            world = child.matrix_world.copy()
            child.parent = rig
            child.parent_type = 'BONE'
            child.parent_bone = head_bone
            bone_m = rig.matrix_world @ rig.pose.bones[head_bone].matrix
            child.matrix_parent_inverse = bone_m.inverted()
            child.matrix_world = world
        else:
            transfer = child.modifiers.new("Weights", 'DATA_TRANSFER')
            transfer.object = obj
            transfer.use_vert_data = True
            transfer.data_types_verts = {'VGROUP_WEIGHTS'}
            transfer.vert_mapping = 'POLYINTERP_NEAREST'
            skinning.select_only(context, child)
            skinning.op("stand_in", bpy.ops.object.datalayout_transfer, modifier=transfer.name)
            skinning.op("stand_in", bpy.ops.object.modifier_apply, modifier=transfer.name)
            arm_mod = child.modifiers.new("Armature", 'ARMATURE')
            arm_mod.object = rig
            arm_mod.use_deform_preserve_volume = True
            world = child.matrix_world.copy()
            child.parent = rig
            child.parent_type = 'OBJECT'
            child.matrix_parent_inverse = rig.matrix_world.inverted()
            child.matrix_world = world


def _build(context, obj, found, points, skin, kept, tell):
    body = found.body
    tell(1)
    skinning.select_only(context, obj)
    skinning.op("metarig", bpy.ops.object.armature_human_metarig_add)
    metarig = context.view_layer.objects.active
    if metarig is None or metarig.type != 'ARMATURE' or metarig in kept.objects:
        raise RigError("step_failed", "metarig", "")
    metarig.name = obj.name + "_metarig"
    metarig.location, metarig.rotation_euler, metarig.scale = (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), (1.0, 1.0, 1.0)
    metarig[METARIG_OF] = obj.name
    # The chin and groin found, so the fit moves the head's base and the pelvis as far as their markers were moved.
    measures = dict(found.measures, **{k.lower(): found.points[k] for k in ("CHIN", "GROIN") if k in found.points})
    notes = list(found.notes) + _fit_metarig(context, metarig, body, points, measures)
    before = {o.name for o in bpy.data.objects}
    tell(2)
    skinning.select_only(context, metarig)
    try:
        bpy.ops.pose.rigify_generate()
    except RuntimeError as error:
        raise RigError("generate_failed", str(error).strip().splitlines()[-1][:200]) from None
    rig = getattr(metarig.data, "rigify_target_rig", None)
    if rig is None:
        rig = next((o for o in bpy.data.objects if o.name not in before and o.type == 'ARMATURE'), None)
    if rig is None:
        raise RigError("generate_failed", "no rig")
    rig[METARIG_OF] = obj.name
    _polish_rigify(rig)
    metarig.hide_set(True)
    tell(3)
    kept.keep_groups(skinning.deform_names(rig))   # A group of the person's a deform bone's name would overwrite.
    how = skinning.skin(context, obj, rig, skin, body.height)
    left = skinning.unweighted(obj, rig)
    if left:
        raise RigError("unweighted", left)
    skinning.keep_parent(context, kept, rig, metarig)
    _attach_children(context, obj, rig, body, points, kept)
    from . import rig_auto_grip, rig_auto_limits, rig_auto_toe_controls, rig_twist
    try:   # Each joint's twist range, on the rig for the person to edit (rig_twist); never fails the build.
        twisted, unclear, _ = rig_twist.write(rig)
    except (RigError, ValueError) as error:   # The receipt says so in the person's language (rig_auto_receipt).
        twisted, unclear = None, set()
        notes.append("twist limits not set: %s" % error)
    surfaces = rig_auto_grip.prepare(obj, body.hands)
    joint_limits = rig_auto_limits.install(rig, surfaces)
    joint_limits["toes"] = rig_auto_toe_controls.install(context, obj, rig)
    joint_limits["grip"] = rig_auto_grip.calibrate(context, obj, rig, surfaces)
    skinning.select_only(context, rig)
    world = {name: [float(c) for c in body.to_world(p)] for name, p in points.items()
             if name in ALL_MARKERS}
    return {"rig": rig.name, "metarig": metarig.name, "skin": how, "notes": notes, "markers": world,
            "facing": body.facing, "height": body.height, "parent": kept.parent.name if kept.parent else None,
            "twist_limits": sorted(twisted) if twisted is not None else None, "twist_check": sorted(unclear),
            "joint_limits": joint_limits, "measured_hands": sorted(body.hands)}


from . import grant_guard  # noqa: E402  Last: the entries wrap the functions above.

# Refused inside agent code, a script calling them past the operator included (the break-it of 187375ca829, M2).
build = grant_guard.entry(build)
_build = grant_guard.entry(_build)
