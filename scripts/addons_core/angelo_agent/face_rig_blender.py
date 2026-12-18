# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Face Expressions' Blender side (doc/angelo/face_expressions.rst): reading a face's meshes into head space, the
landmark markers, and writing shape keys. The math is in the numpy modules (``face_rig_*``); this module only reads
and writes Blender data.

* **Head space** is the face mesh's own object space (the active object). Other meshes chosen with it (eyeballs,
  teeth, a tongue as objects of their own) are read into it through their transforms, so one set of landmarks fits
  them all, and each gets its own shape keys.
* **Markers** are empties parented to the face mesh, one per landmark, in the "Face Markers" collection, each
  tagged with its landmark (``angelo_face_marker``) and how it was found (``angelo_face_status``). The person moves
  them with any transform tool; their positions are read back in head space whatever the empties' own parenting.
* **Shape keys** are added relative to the mesh's reference key and listed on the Key datablock
  (``angelo_face_expressions``) with a digest of each key's points (``angelo_face_digests``). A later run replaces a
  key only while it is Angelo's and unchanged: a key the person made, or one of Angelo's they sculpted since, is kept
  and named as kept. A mesh shared by several chosen objects gets its keys once, and only when every user needs the
  same keys. The checks are measured from the keys on the meshes (``written_offsets``), whatever wrote them.
"""

import json

import bpy
import numpy as np
from mathutils import Matrix, Vector

from . import face_rig_keysig as keysig, face_rig_mesh as mesh_math, mesh_buffers
from .display_text import Text
from .face_rig_spec import NAMES
from .ui_text import n_

COLLECTION = "Face Markers"
TAG, STATUS = "angelo_face_marker", "angelo_face_status"
KEY_LIST = "angelo_face_expressions"
LINK = "angelo_face_controls"   # On a face's (or part's) Key: the control board that drives it (face_rig_controls).
SERVES = "angelo_face_for"      # On a board: the shape-key datablocks it drives ({index: Key}).
HEAD_KEY = "angelo_face_head"   # On a board: the Key of the head it was added for (its parts' Keys are in SERVES).
DIGESTS = "angelo_face_digests"   # {key: its offsets' signature when Angelo wrote it}: unchanged keys are Angelo's.
UNSUPPORTED_MODIFIERS = ("MIRROR",)   # A mirrored half-face would mirror Left shapes onto the Right.
SAME = 1e-6   # Of the head's size: two users of one mesh need the same keys when their offsets agree this closely.
SCALE_SAME = 1e-3   # A head's axes scaled within this share of each other are scaled evenly.


class FaceError(ValueError):
    pass


SHARED = n_("“{name}” is also in the scene “{scene}”, so this would change that scene too; nothing was changed.")


def check_own(scene, objects):
    """``FaceError`` (raised before anything changes) when one of ``objects`` that ``scene`` holds is also in another
    scene: a Linked Copy made after Find shares the face's markers, and a board drives keys both scenes show, so
    moving, removing or rebuilding one would change the other scene too (W-20 review r1 MUST-4)."""
    for obj in objects:
        other = next((s for s in obj.users_scene if s != scene), None) if obj is not None else None
        if other is not None:
            raise FaceError(Text(SHARED, name=obj.name, scene=other.name))


def _reference_co(obj):
    me = obj.data
    n = len(me.vertices)
    co = np.empty(n * 3, dtype=np.float64)
    if me.shape_keys is not None and me.shape_keys.reference_key is not None:
        me.shape_keys.reference_key.data.foreach_get("co", co)
    else:
        mesh_buffers.read_positions(me, co)
    return co.reshape(n, 3)


def _triangles(obj):
    me = obj.data
    me.calc_loop_triangles()
    tris = np.empty(len(me.loop_triangles) * 3, dtype=np.int64)
    me.loop_triangles.foreach_get("vertices", tris)
    return tris.reshape(-1, 3)


def _linked(obj):
    """Whether ``obj``'s mesh or keys come from a library (linked or overridden): they cannot be written here."""
    key = obj.data.shape_keys
    return any(getattr(block, attr, None) is not None for block in (obj, obj.data, key) if block is not None
               for attr in ("library", "override_library"))


def check_writable(objects):
    """Refuses, before anything is written, objects whose data, keys or animation come from a library (linked or
    overridden): each step that writes calls it first (v5 break-it review, S4: the controls and a take wrote half
    their work before the first linked write raised)."""
    for obj in objects:
        if obj is None:
            continue
        data = getattr(obj, "data", None)
        key = getattr(data, "shape_keys", None) if obj.type == "MESH" else None
        blocks = [obj, data, key] + [k.animation_data.action for k in (obj, key) if k is not None
                                      and k.animation_data is not None and k.animation_data.action is not None]
        if any(getattr(b, attr, None) is not None for b in blocks if b is not None
               for attr in ("library", "override_library")):
            raise FaceError(Text(n_("{object} comes from a linked file: make it local first (Object > Relations > "
                                    "Make Local)"), object=obj.name))


def check_meshes(head, others):
    """Refuses, before anything is written, what the tool cannot do right: every message names the object."""
    for obj in (head, *others):
        if obj is None or obj.type != "MESH":
            raise FaceError(Text(n_("Face Expressions needs mesh objects")))
        # Shown in the viewport or only in renders: either way one side is a copy of the other.
        if any(m.type in UNSUPPORTED_MODIFIERS and (m.show_viewport or m.show_render) for m in obj.modifiers):
            raise FaceError(Text(n_("{object} has a Mirror modifier: apply it first, so each side of the face has "
                                    "its own points"), object=obj.name))
        if obj.data.is_editmode:
            raise FaceError(Text(n_("Leave Edit Mode on {object} first"), object=obj.name))
        if _linked(obj):
            raise FaceError(Text(n_("{object} comes from a linked file: make it local first (Object > Relations > "
                                    "Make Local)"), object=obj.name))
        key = obj.data.shape_keys
        if key is not None and not key.use_relative:
            raise FaceError(Text(n_("{object}'s shape keys are absolute: turn on Relative in its Shape Keys first"),
                                 object=obj.name))
    # The head's own space is where left and right are read: a mirrored head would swap them, and uneven scale
    # would shear the eyes' turns.
    axes = np.array(head.matrix_world.to_3x3())
    if np.linalg.det(axes) < 0.0:
        raise FaceError(Text(n_("{object} is mirrored (a negative scale): apply its scale first (Object > Apply > "
                                "Scale)"), object=head.name))
    # Even scale is axes at right angles of one length: AᵀA = s²I. Comparing lengths alone let a shear through (a
    # rotated, unevenly scaled parent gives equal lengths at a slant; v5 break-it review, N7).
    gram = axes.T @ axes
    square = float(np.trace(gram)) / 3.0
    if np.abs(gram - square * np.eye(3)).max() > 2.0 * SCALE_SAME * square:
        raise FaceError(Text(n_("{object} is scaled unevenly: apply its scale first (Object > Apply > Scale)"),
                             object=head.name))


def _alive(key):
    """Whether a Key a board drives is still a face's: its mesh is used by an object (a deleted head's is not)."""
    return key is not None and key.user is not None and key.user.users > 0


def driven(board):
    """The shape-key datablocks ``board`` was made to drive, still in use: None for a board from before boards said."""
    keys = board.get(SERVES)
    if keys is None:
        return None
    return [key for key in keys.values() if _alive(key)]


def serves(board, obj):
    """Whether control board ``board`` drives ``obj``'s shape keys: asked of the Key, never the object (v9 break-it
    review, S2), so an Alt+D instance sharing the mesh and keys shares the board, while a Shift+D copy, its Key
    copied, does not until it gets one of its own (v7 review, S3). A board whose Keys are all gone (its faces deleted)
    and one from before boards said serve whoever links it; so does a board whose head is gone though its eyes remain,
    so a head's copy outliving the original keeps the board and the eyes (v9 break-it review, S2)."""
    keys = driven(board)
    key = obj.data.shape_keys if obj.type == "MESH" else None
    head = board.get(HEAD_KEY)
    gone = head == "" or (isinstance(head, bpy.types.ID) and not _alive(head))   # "": pruned on save (``prune``).
    if not keys or key is None or gone:
        return True
    return any(k.as_pointer() == key.as_pointer() for k in keys)


def prune(board):
    """Drops the Keys ``board`` no longer drives from its lists (a deleted head's: the pointer would keep its whole
    Key in the file; v11 break-it review, SHOULD-5); a gone head is marked "" so its board stays adoptable."""
    keys = board.get(SERVES)
    if keys is not None:
        alive = [key for key in keys.values() if _alive(key)]
        if len(alive) != len(keys):
            board[SERVES] = {str(i): key for i, key in enumerate(alive)}
    head = board.get(HEAD_KEY)
    if isinstance(head, bpy.types.ID) and not _alive(head):
        board[HEAD_KEY] = ""


def board_of(obj):
    """(board, the names of the faces it drives) linked from ``obj``'s Key, or (None, ()) when there is none."""
    key = obj.data.shape_keys if obj.type == "MESH" else None
    board = key.get(LINK) if key is not None else None
    if not isinstance(board, bpy.types.Object) or board.type != "ARMATURE":
        return None, ()
    meshes = {k.user.as_pointer() for k in (driven(board) or ()) if k.user is not None}
    return board, tuple(sorted(o.name for o in bpy.data.objects if o.type == "MESH" and o.data.as_pointer() in meshes))


class Gathered:
    """Every chosen mesh's points and triangles in head space, one block per object."""

    def __init__(self, head, others):
        check_meshes(head, others)
        self.head, self.objects = head, [head, *[o for o in others if o is not head]]
        inverse = head.matrix_world.inverted()
        blocks, tris, self.ranges, self.to_object = [], [], [], []
        start = 0
        for obj in self.objects:
            to_head = np.array(inverse @ obj.matrix_world)
            co = _reference_co(obj)
            blocks.append(co @ to_head[:3, :3].T + to_head[:3, 3])
            tris.append(_triangles(obj) + start)
            self.ranges.append((start, start + len(co)))
            self.to_object.append(np.linalg.inv(to_head[:3, :3]))
            start += len(co)
        self.points = np.concatenate(blocks) if blocks else np.zeros((0, 3))
        # Each object's vertices welded where they share a place (``face_rig_mesh.weld``: seams of imported meshes);
        # ``triangles`` are read through it, so openings and loose parts are the mesh's own.
        self.same = np.concatenate([mesh_math.weld(block) + lo for block, (lo, _hi) in zip(blocks, self.ranges)]) \
            if blocks else np.zeros(0, np.int64)
        self.triangles = self.same[np.concatenate(tris)] if tris else np.zeros((0, 3), np.int64)


def anime_hints(head):
    """Read Angelo's ``angelo_anime_landmarks`` JSON property into head-space face_rig landmark hints, or None."""
    raw = head.get("angelo_anime_landmarks")
    if not isinstance(raw, str):
        return None
    try:
        alm = json.loads(raw)
    except (ValueError, TypeError):
        return None
    req = ("eye_l", "eye_r", "nose_tip", "mouth_center", "chin", "head_center")
    if not isinstance(alm, dict) or not all(k in alm for k in req):
        return None
    eye_l = np.asarray(alm["eye_l"], float)
    eye_r = np.asarray(alm["eye_r"], float)
    spacing = float(np.linalg.norm(eye_l - eye_r))
    if spacing <= 1e-6:
        return None
    eye_mid = 0.5 * (eye_l + eye_r)
    chin = np.asarray(alm["chin"], float)
    nose = np.asarray(alm["nose_tip"], float)
    hc = np.asarray(alm["head_center"], float)
    lat = (eye_l - eye_r) / spacing
    up = (eye_mid - chin) - float(np.dot(eye_mid - chin, lat)) * lat
    up_n = float(np.linalg.norm(up))
    if up_n <= 1e-6:
        return None
    up = up / up_n
    fwd = np.cross(lat, up)
    fwd_n = float(np.linalg.norm(fwd))
    if fwd_n <= 1e-6:
        return None
    fwd = fwd / fwd_n
    if float(np.dot(fwd, nose - hc)) < 0.0:
        fwd = -fwd
    eye_size = alm.get("eye_size") or [0.45 * spacing, 0.35 * spacing]
    eye_rad = 0.5 * float(eye_size[1])
    recess = 0.19 * spacing * fwd
    mc = np.asarray(alm["mouth_center"], float)
    head_rx = float((alm.get("head_radii") or [spacing])[0])
    mouth_half = max(0.155 * head_rx, 0.16 * spacing)
    nose_h = float(np.dot(nose - eye_mid, up))
    lms = {
        "EYE_L": tuple((eye_l - recess).tolist()),
        "EYE_R": tuple((eye_r - recess).tolist()),
        "NOSE_TIP": tuple(nose.tolist()),
        "MOUTH_L": tuple((mc + mouth_half * lat).tolist()),
        "MOUTH_R": tuple((mc - mouth_half * lat).tolist()),
        "LIP_UPPER": tuple((mc + 0.002 * up).tolist()),
        "LIP_LOWER": tuple((mc - 0.004 * up).tolist()),
        "CHIN": tuple(chin.tolist()),
        "JAW": tuple((eye_mid + (nose_h - 0.05 * spacing) * up - 1.15 * spacing * fwd).tolist()),
    }
    if "brow_l" in alm and "brow_r" in alm:
        lms["BROW_L"] = tuple(np.asarray(alm["brow_l"], float).tolist())
        lms["BROW_R"] = tuple(np.asarray(alm["brow_r"], float).tolist())
    return {"landmarks": lms, "forward": fwd.tolist(), "eye_radius": eye_rad, "eyes_by": "anime"}


def anime_kit(gathered):
    """Extract Angelo anime eye-kit vertex index arrays (in ``gathered`` index space) for L/R sides, or None."""
    groups = {"L": {"sclera": [], "iris": [], "lashes": [], "brows": []},
              "R": {"sclera": [], "iris": [], "lashes": [], "brows": []}}
    mapping = (("eye_l", "L", "sclera"), ("eye_r", "R", "sclera"),
               ("iris_l", "L", "iris"), ("iris_r", "R", "iris"),
               ("lashes_l", "L", "lashes"), ("lashes_r", "R", "lashes"),
               ("brows_l", "L", "brows"), ("brows_r", "R", "brows"))
    found = False
    for obj, (lo, _hi) in zip(gathered.objects, gathered.ranges):
        vgs = obj.vertex_groups
        present = [(vgs[name].index, side, role) for name, side, role in mapping if name in vgs]
        if not present:
            continue
        by_gi = {gi: (side, role) for gi, side, role in present}
        for v in obj.data.vertices:
            for g in v.groups:
                hit = by_gi.get(g.group)
                if hit is not None and g.weight > 0.5:
                    groups[hit[0]][hit[1]].append(lo + v.index)
                    found = True
    if not found:
        return None
    return {s: {k: np.array(v, dtype=np.int64) for k, v in d.items()} for s, d in groups.items()}


def within(part, head, margin=0.1):
    """Whether ``part``'s bounds lie inside ``head``'s (grown by ``margin`` of its size): an eyeball, teeth or a tongue
    of this face, never another object that happens to be selected (the default cube swamped a face's proposal)."""
    to_head = head.matrix_world.inverted() @ part.matrix_world
    corners = np.array([tuple(to_head @ Vector(c)) for c in part.bound_box])
    box = np.array([tuple(c) for c in head.bound_box])
    lo, hi = box.min(axis=0), box.max(axis=0)
    grow = margin * (hi - lo).max()
    return bool(np.all(corners >= lo - grow) and np.all(corners <= hi + grow))


# -- markers -------------------------------------------------------------------------------------------------------
COLLECTION_TAG = "angelo_face_markers"


def _collection(scene):
    """This scene's own marker collection (tagged, or by its name, in this scene's hierarchy, and held by no other
    scene: ``scene_homes``), else a new one linked into it: never one another scene also holds (another scene's linked
    in, or one a Linked Copy scene shares), whose markers would then show in both (W-20 r1 MUST-5, r2 MUST-1)."""
    from . import scene_homes
    found = scene_homes.own_collection(scene, lambda c: c.get(COLLECTION_TAG) or c.name == COLLECTION)
    if found is None:
        found = bpy.data.collections.new(COLLECTION)
        found[COLLECTION_TAG] = True
        scene.collection.children.link(found)
    return found


def face_of(context):
    """The face mesh a step acts on: the active mesh, or the face a selected marker belongs to."""
    return face_of_object(context.active_object)


def face_of_object(obj):
    """The face mesh ``obj`` is, or whose marker it is; else None."""
    if obj is not None and obj.type == "EMPTY" and obj.get(TAG) and obj.parent is not None:
        obj = obj.parent
    return obj if obj is not None and obj.type == "MESH" else None


def markers(head, scene):
    """{landmark: empty} of the markers parented to ``head`` that ``scene`` holds. A face linked into two scenes can
    carry markers each scene placed; only the scene's own are read, moved or removed for it, never a marker only
    another scene shows (W-20 r2 MUST-1)."""
    from . import scene_homes
    return {obj[TAG]: obj for obj in head.children
            if obj.type == "EMPTY" and obj.get(TAG) in NAMES and scene_homes.in_scene(scene, obj)}


def place_markers(scene, head, landmarks, status, size):
    """Markers at ``landmarks`` (head space), made or moved; returns {landmark: empty}."""
    existing = markers(head, scene)
    check_own(scene, existing.values())   # Never moves a marker another scene also shows.
    collection = _collection(scene)
    out = {}
    for name in NAMES:
        point = landmarks.get(name)
        if point is None:
            continue
        empty = existing.get(name)
        if empty is None:
            empty = bpy.data.objects.new("%s %s" % (head.name, name.title().replace("_", " ")), None)
            collection.objects.link(empty)
            empty[TAG] = name
            empty.parent = head
            empty.matrix_parent_inverse = Matrix.Identity(4)
            empty.empty_display_type = "SPHERE"
            empty.show_in_front = True
            empty.show_name = True
        empty.empty_display_size = size
        empty[STATUS] = status.get(name, "SET")
        empty.matrix_world = head.matrix_world @ Matrix.Translation(point)
        out[name] = empty
    return out


def read_markers(head, scene):
    """{landmark: head-space point} from ``scene``'s markers of ``head`` (``markers``)."""
    inverse = head.matrix_world.inverted()
    return {name: tuple(inverse @ empty.matrix_world.translation) for name, empty in markers(head, scene).items()}


def remove_markers(head, scene):
    found = list(markers(head, scene).values())
    check_own(scene, found)   # Removing one would take it from the other scene too.
    for empty in found:
        bpy.data.objects.remove(empty, do_unlink=True)


# -- shape keys ----------------------------------------------------------------------------------------------------
def _signature(block, base, shape):
    """What a key is (``face_rig_keysig``): a sketch of its per-vertex offsets from the reference key, and the key it is
    relative to ("" for the reference key itself, so renaming the Basis changes nothing; v9 break-it review, N2). A
    Basis edit Blender carries into the keys, an applied rotation or scale and a moved object leave it the same; any
    sculpt, local or sideways, and a key rebased on another one change it (v7 break-it review, M1, N6). ``shape``: the
    mesh's reference shape sketch, made once per mesh (N3)."""
    co = np.empty(base.size, dtype=np.float64)
    block.data.foreach_get("co", co)
    relative_key, reference = block.relative_key, block.id_data.reference_key
    relative = "" if relative_key is None or relative_key == reference else relative_key.name
    return keysig.signature(co.reshape(-1, 3) - base, relative, base, shape)


def plan_keys(gathered, offsets):
    """{object index: object-space offsets {shape: (n, 3)}} for each mesh to write once, or a FaceError before
    anything is written: a mesh shared by several chosen objects (an eye duplicated with Alt+D, a glTF's two eye nodes)
    whose users need different keys. Also the users of those meshes outside the choice, by mesh name."""
    size = float(np.ptp(gathered.points, axis=0).max()) if len(gathered.points) else 1.0
    by_mesh, plan, outside = {}, {}, {}
    for i, (obj, (lo, hi), to_object) in enumerate(zip(gathered.objects, gathered.ranges, gathered.to_object)):
        local = {name: np.asarray(d[lo:hi], float) @ to_object.T for name, d in offsets.items()}
        first = by_mesh.setdefault(obj.data.as_pointer(), i)
        if first == i:
            plan[i] = local
            continue
        if any(np.abs(local[name] - plan[first][name]).max() > SAME * size for name in local):
            names = ", ".join(o.name for o in gathered.objects if o.data == obj.data)
            raise FaceError(Text(n_("{objects} share one mesh but need different expression keys: make each a single "
                                    "user first (Object > Relations > Make Single User)"), objects=names))
    for i in plan:
        me = gathered.objects[i].data
        chosen = sum(o.data == me for o in gathered.objects)
        if me.users > chosen:
            outside[me.name] = me.users - chosen
    return plan, outside


def write_keys(gathered, plan, replace_own=True, replace_edited=False):
    """Shape keys from ``plan`` (``plan_keys``); returns {object: {"written", "kept", "edited"}}. A key is replaced only
    when Angelo made it (``KEY_LIST``) and, unless ``replace_edited``, nobody changed it since (``DIGESTS``)."""
    report = {}
    for i, local in plan.items():
        obj = gathered.objects[i]
        me = obj.data
        if me.shape_keys is None:
            obj.shape_key_add(name="Basis", from_mix=False)
        key = me.shape_keys
        reference = key.reference_key
        base = _reference_co(obj)
        shape = keysig.shape_sketch(base)
        own = set(key.get(KEY_LIST, ()))
        try:
            digests = json.loads(key.get(DIGESTS, "{}"))
        except ValueError:
            digests = {}
        written, kept, edited = [], [], []
        for name, d in local.items():
            block = key.key_blocks.get(name)
            if block is not None:
                if name not in own or not replace_own:
                    kept.append(name)   # The person's own key of that name stays theirs; so does ours unless replaced.
                    continue
                if not keysig.same(digests.get(name), _signature(block, base, shape)) and not replace_edited:
                    kept.append(name)   # Ours, but changed since (sculpted, or written by something else): kept.
                    edited.append(name)
                    continue
            else:
                block = obj.shape_key_add(name=name, from_mix=False)
                block.value = 0.0
            block.relative_key = reference
            block.slider_min, block.slider_max = 0.0, 1.0
            block.data.foreach_set("co", (base + d).astype(np.float32).ravel())
            digests[name] = _signature(block, base, shape)
            written.append(name)
        key[KEY_LIST] = sorted(own | set(written))
        key[DIGESTS] = json.dumps(digests, sort_keys=True)
        me.update()
        report[obj.name] = {"written": written, "kept": kept, "edited": edited}
    for obj in gathered.objects:   # The other users of a shared mesh: the same keys, said once.
        if obj.name not in report:
            report[obj.name] = {"written": [], "kept": [], "edited": [], "shares": True}
    return report


def key_offsets(obj, names):
    """{shape: (N, 3) object-space offset from the reference key} for keys that exist (for checks)."""
    key = obj.data.shape_keys
    if key is None:
        return {}
    base = _reference_co(obj)
    out = {}
    co = np.empty(base.size, dtype=np.float64)
    for name in names:
        block = key.key_blocks.get(name)
        if block is not None:
            block.data.foreach_get("co", co)
            out[name] = co.reshape(-1, 3) - base
    return out


def written_offsets(gathered, names):
    """{shape: (N, 3) head-space offsets} read back from the keys now on every chosen mesh (zero where a mesh has no
    key of that name): what the checks measure, so a check is true of the file."""
    out = {name: np.zeros_like(gathered.points) for name in names}
    for obj, (lo, hi), to_object in zip(gathered.objects, gathered.ranges, gathered.to_object):
        to_head = np.linalg.inv(to_object)
        for name, d in key_offsets(obj, names).items():
            out[name][lo:hi] = d @ to_head.T
    return out
