# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The skinned mesh as Blender displays it, and which of it is the hand: what ``hand_grab_verify`` judges a grab on.

Any modifier stack is checked on what Blender shows. A mesh whose viewport modifiers all keep its vertices
(Blender's deform modifiers and those that only edit normals, UVs or weights) is the skin vertex for vertex. On any
other stack (Subdivision, Multires, Mirror, Solidify, Array, Geometry Nodes...) Blender itself carries which
displayed vertex is which part of the hand: before the read, each hand's parts are written as temporary float point
attributes on the mesh (``CHANNELS``: one per digit, the palm, the hand's region, the solve's rest exemption on the
body itself, one per phalanx, and ``known`` on every vertex). Modifiers carry attributes with the geometry: a copy keeps
its source's values, a vertex Subdivision or Multires builds gets the blend of the vertices it is built from. So a
displayed vertex belongs to every part with any share of it (its depth counts for each), to one part for sure only
when that part has all of it (contact), is exempt only when all of it is exempt, and comes from no vertex of the
mesh where ``known`` is short of 1 (geometry of unknown owner, ``hand_grab_verify.unknown_inside``).

A stack that may show a vertex more than once or elsewhere (``builds``: anything but deforms, Subdivision and
Multires) also gets where the solve puts each hand vertex (``predicted``): among the copies of one displayed point
(which carry the same prediction), the one nearest it is the hand's own, and so is any copy displayed within
``OWN_RADII`` finger radii of that one (a shell); a copy farther away (the other side of a Mirror, an Array's next
copy) is the rest of the body, a collider for a grab of the body. Where a copy comes that near the hand, which is
which cannot be told and the grab is refused naming the modifier. What the skin shows besides its mesh (curves,
points, Geometry Nodes instances) is geometry of unknown owner; for a grab of the body it would be a collider of
unknown shape, so it is refused there.

What cannot be checked at all is refused before solving (``blocker``): particles drawn on the skin (strands or
points with no surface), a skin Blender draws without itself (``shows_self``: Show Emitter off), and object
instancing on the skin (vertex, face or collection instancing, particles shown as objects: a 2.3.0 limit, named). A
modifier that drops the attributes is refused by name at the read.

The result serves both checks with one rule (``hand_grab_verify.measure``): the hand's displayed vertices by part
for clearance and contact, and the displayed body outside the hand's own region as the collider for a grab of the
body.
"""

import numpy as np

from .hand_grab_stack import (  # noqa: F401  re-exported for callers of hand_grab_displayed
    CACHED, LEAVES_DEFORM_INPUT, OWN_COMPONENT, PREDICTED, RIGID_BODY, STATEFUL_NODES,
    _RigidBody, armature_unpredicted, drawn_particles, particle_sources, shows_self, simulated, staged_blocker,
    stateful, unpredicted,
)
from . import mesh_buffers

# Modifier types that keep the mesh's vertices, their count and order: on top of them the evaluated mesh is the skin,
# vertex for vertex. Blender's own classification decides it (``ModifierTypeType::OnlyDeform`` and
# ``NonGeometrical`` mesh modifiers, the fork's Flesh and Tension included), except the Particle System modifier
# (it shows particles, hair or instances besides the mesh), plus Normal Edit and Weighted Normal (they rewrite
# normals only). ``test_native_hand_grab_displayed`` derives the set from the modifier sources and fails until a new
# modifier type is classified here.
KEEPS_VERTICES = frozenset({
    "ARMATURE", "CAST", "CLOTH", "COLLISION", "CORRECTIVE_SMOOTH", "CURVE", "DATA_TRANSFER", "DISPLACE", "FLESH",
    "HOOK", "LAPLACIANDEFORM", "LAPLACIANSMOOTH", "LATTICE", "MESH_CACHE", "MESH_DEFORM", "SHRINKWRAP",
    "SIMPLE_DEFORM", "SMOOTH", "SOFT_BODY", "SURFACE", "SURFACE_DEFORM", "TENSION", "UV_PROJECT", "UV_WARP",
    "VERTEX_WEIGHT_EDIT", "VERTEX_WEIGHT_MIX", "VERTEX_WEIGHT_PROXIMITY", "VOLUME_DISPLACE", "WARP", "WAVE",
    "NORMAL_EDIT", "WEIGHTED_NORMAL",
})
NOT_KEEPING = frozenset({"PARTICLE_SYSTEM"})   # deform-only by type, but shows more than the mesh
NORMALS_ONLY = frozenset({"NORMAL_EDIT", "WEIGHTED_NORMAL"})   # constructive by type, vertices unchanged
MAX_DISPLAYED_VERTICES = 2_000_000
MAX_DISPLAYED_TRIANGLES = 4_000_000
SMOOTHS = frozenset({"SUBSURF", "MULTIRES"})   # build vertices as blends of the mesh's: the channels say whose
SHARE = 1e-4   # a part's share of a displayed vertex past which it is that part's (blends of float attributes)
CHANNELS = ("palm", "region", "exempt")   # per hand, besides "d<k>" per digit and "d<k>p<i>" per digit phalanx
PREDICTED_CHANNELS = ("px", "py", "pz", "pw")   # predicted armature-space position (times pw) and pw: 1 on hand skin
PREFIX = "__angelo_hand_grab_"   # temporary attribute names, removed after every read
# Finger radii: copies of one displayed point within this of the copy nearest its source's prediction are all the
# hand's own surface (a Solidify shell); a copy farther is elsewhere, and one within twice this of the hand cannot be
# told from it.
OWN_RADII = 1.0


class Unverifiable(Exception):
    """The displayed mesh cannot be checked (``str``: what the agent reads); ``kind`` and ``name`` (when known) say
    what blocks it for the person's message: ``modifier``, ``copy``, ``instancing`` or ``hidden``."""

    def __init__(self, reason, kind=None, name=None):
        super().__init__(reason)
        self.kind, self.name = kind, name


def builds(obj):
    """The first viewport modifier that may show the mesh's vertices more than once or away from where they are
    deformed (neither keeps the vertices nor is Subdivision Surface or Multires), or None."""
    return next((m for m in obj.modifiers if m.show_viewport and m.type not in KEEPS_VERTICES | SMOOTHS), None)


def blocker(obj, deform_only=False):
    """(kind, name) of the first thing on ``obj`` that keeps the mesh Blender shows from being checked at all, or
    None: particles drawn on it (``modifier``: strands or points, no surface to check), its own mesh hidden behind
    its particles (``hidden``: Show Emitter off), and object instancing on it (``instancing``: its vertices or faces
    instancing children, a collection, or particles shown as objects; not checked in 2.3.0, refused by name).
    ``deform_only`` (a grab of the body itself): what else it shows besides its mesh is refused at the read."""
    drawn = drawn_particles(obj)
    if drawn:
        return "modifier", drawn
    if not getattr(obj, "show_instancer_for_viewport", True) and len(getattr(obj, "particle_systems", ())):
        return "hidden", obj.name   # Show Emitter off: Blender draws only its particles (``shows_self``)
    if getattr(obj, "instance_type", "NONE") != "NONE":
        return "instancing", obj.name
    for system in getattr(obj, "particle_systems", ()):
        modifier = next((m for m in obj.modifiers if m.type == "PARTICLE_SYSTEM" and m.particle_system == system),
                        None)
        settings = system.settings
        if (modifier is None or modifier.show_viewport) and settings.display_method == "RENDER" and \
                settings.render_type in ("OBJECT", "COLLECTION"):
            return "instancing", modifier.name if modifier is not None else system.name
    return None


def require_checkable(obj, deform_only=False):
    """Raise ``Unverifiable`` naming ``blocker(obj, deform_only)``, if any."""
    found = blocker(obj, deform_only)
    if found is None:
        return
    kind, name = found
    reason = {"modifier": "its particle system %r draws strands or points, which have no surface to check"
                          % name[:64],
              "instancing": "%r instances objects on the skin, which Hand Grab does not check" % name[:64],
              "hidden": "Blender hides %r's own mesh in the viewport (Show Emitter is off)" % name[:64]}[kind]
    raise Unverifiable(reason, kind, name)


class Displayed:
    """One read of the displayed mesh in armature space: ``points`` (n, 3); ``triangles`` (m, 3) wound as drawn in
    armature space, or None when not asked for; ``identity``: the mesh's own vertices (vertex for vertex: ``hand``
    gives compact skin indices); otherwise ``shares`` {hand name: {channel: (n,) values}} and ``known`` (n,) say
    whose each displayed vertex is, and ``own`` {hand name: (n,) bool} which of them are the hand's own copy (all,
    unless the stack ``builds``); ``extra`` (k, 3): what the skin shows besides its mesh (instances, curves, points),
    of unknown owner; ``measured_on``: what a receipt says."""

    def __init__(self, points, triangles, identity, measured_on, shares=None, known=None, own=None, extra=None):
        self.points, self.triangles = points, triangles
        self.identity, self.measured_on = identity, measured_on
        self.shares = shares or {}
        self.known = np.ones(len(points)) if known is None else np.asarray(known, dtype=np.float64)
        self.own = own or {}
        self.extra = np.zeros((0, 3)) if extra is None else np.asarray(extra, dtype=np.float64).reshape(-1, 3)

    def _own(self, name):
        mask = self.own.get(name)
        return np.ones(len(self.points), dtype=bool) if mask is None else mask

    def hand(self, hs):
        """The displayed vertices of ``hs``'s hand. Vertex for vertex: ``(points, compact skin index, None)``.
        Otherwise ``(points, None, labels)``: one row per (displayed vertex of the hand's own copy, digit it has any
        share of), plus its palm rows, ``labels`` {digit, phalanx, in_phalanx, may_meet_body, sure, palm, group} per
        row (``hand_grab_verify.measure``): depth counts every row, contact only ``sure`` rows (the digit has all of
        the vertex); ``in_phalanx`` (rows, phalanges) says which of that digit's own phalanges have any share of it (a
        vertex between two counts for both phalanges' depth, once for the digit), ``phalanx`` the largest."""
        if self.identity:
            return self.points[hs.mesh_index], np.arange(len(hs.mesh_index), dtype=np.int64), None
        share, own = self.shares[hs.hand.name], self._own(hs.hand.name)
        digits = np.stack([share["d%d" % k] for k in range(len(hs.hand.digits))]) if len(hs.hand.digits) else \
            np.zeros((0, len(self.points)))
        rows_v, rows_k = np.nonzero((digits > SHARE).T & own[:, None])
        count = phalanx_count(hs)
        # (rows, phalanges): each row's own digit's phalanx shares (a neighbour's never lend a phalanx), gathered
        # for the hand's rows only
        shares = np.zeros((len(rows_v), count))
        for k in range(len(hs.hand.digits)):
            mine = rows_k == k
            for i in range(count):
                column = share.get("d%dp%d" % (k, i))
                if column is not None and mine.any():
                    shares[mine, i] = column[rows_v[mine]]
        in_phalanx = shares > SHARE
        rows_p = np.where(in_phalanx.any(axis=1), np.argmax(shares, axis=1), -1) if count else \
            np.full(len(rows_v), -1)
        palm_v = np.nonzero((share["palm"] > SHARE) & own)[0]
        vertex = np.concatenate([rows_v, palm_v])
        digit = np.concatenate([rows_k, np.full(len(palm_v), -1)])
        labels = {
            "digit": digit,
            "phalanx": np.concatenate([rows_p, np.full(len(palm_v), -1)]).astype(np.int64),
            "in_phalanx": np.concatenate([in_phalanx, np.zeros((len(palm_v), count), dtype=bool)]),
            "may_meet_body": share["exempt"][vertex] < 1.0 - SHARE,   # exempt only when all of it rests in the body
            "sure": np.concatenate([digits.T[rows_v, rows_k] >= 1.0 - SHARE, np.zeros(len(palm_v), dtype=bool)]),
            "palm": np.concatenate([np.zeros(len(rows_v), dtype=bool), np.ones(len(palm_v), dtype=bool)]),
            "group": vertex,
        }
        return self.points[vertex], None, labels

    def region_mask(self, hs):
        """Per displayed point: any of it is ``hs``'s own hand region (left out of the body as a collider; a copy of
        it elsewhere stays in)."""
        if self.identity:
            mask = np.zeros(len(self.points), dtype=bool)
            mask[hs.mesh_index[hs.region]] = True
            return mask
        return (self.shares[hs.hand.name]["region"] > SHARE) & self._own(hs.hand.name)

    def unknown(self):
        """Displayed points of unknown owner (k, 3): mesh vertices that come (in part) from no vertex of the mesh,
        and what the skin shows besides its mesh."""
        return np.concatenate([self.points[self.known < 1.0 - SHARE], self.extra])


def own_copies(points, predicted, weight, radius):
    """(own, copies) per displayed point for one hand. Copies of one displayed point carry the same channels, so the
    same predicted position (``predicted`` (n, 3) times ``weight``, the blend of 1 on every hand-skin vertex): points
    are grouped by it (to a thousandth of a finger radius). In each group the member nearest where the solve puts its
    source is the hand's own, and so is every member displayed within ``OWN_RADII`` x ``radius`` of it (a shell);
    a lone member is the hand's own however far a displacement moved it. ``copies``: wholly hand skin and farther
    (the same skin shown again elsewhere: a Mirror's other side, an Array's next copy)."""
    known = weight > SHARE
    own = np.zeros(len(points), dtype=bool)
    if not known.any():
        return own, own.copy()
    index = np.nonzero(known)[0]
    where = predicted[index] / weight[index, None]
    off = np.linalg.norm(points[index] - where, axis=1)
    step = max(1e-3 * radius, 1e-12)
    keys = np.concatenate([np.round(where / step), np.round(weight[index, None] * 1e4)], axis=1)
    _, group = np.unique(keys, axis=0, return_inverse=True)
    group = group.reshape(-1)
    order = np.lexsort((off, group))   # by group, nearest its prediction first
    first = np.ones(len(order), dtype=bool)
    first[1:] = group[order][1:] != group[order][:-1]
    chosen = np.empty(group.max() + 1, dtype=np.int64)
    chosen[group[order][first]] = order[first]
    # A shell: within the reach of the chosen copy's own displayed position (not of its prediction).
    apart = np.linalg.norm(points[index] - points[index[chosen[group]]], axis=1)
    own[index] = apart <= OWN_RADII * radius
    return own, (weight >= 1.0 - SHARE) & known & ~own


def own_hands(points, predicted, weight, hands, copier):
    """{hand name: (n,) bool} each hand's own copy among the displayed points (``own_copies``), for ``hands``
    [(HandSkin, its shares)]. Raises ``Unverifiable`` (``copy``, naming ``copier``, the stack's first modifier that
    builds) where a copy of a hand's region comes within reach of the hand itself (``copy_near``), or where a part
    the mesh shows has no displayed point of its own (which is the hand cannot be told)."""
    out = {}
    for hs, share in hands:
        mine, copies = own_copies(points, predicted, weight, hs.finger_radius)
        parts = [share["palm"] > SHARE] + [share["d%d" % k] > SHARE for k in range(len(hs.hand.digits))]
        hand = mine & np.any(parts, axis=0)
        if any(part.any() and not (part & mine).any() for part in parts) or copy_near(
                points, hand, copies & (share["region"] > SHARE), hs.finger_radius):
            raise Unverifiable("modifier %r shows a copy of the hand next to it, so Hand Grab cannot tell which is "
                               "the hand" % copier[:64], "copy", copier)
        out[hs.hand.name] = mine
    return out


def copy_near(points, hand, copies, radius):
    """Whether a copy of the hand (``copies`` mask) lies within twice ``OWN_RADII`` x ``radius`` of any of its own
    vertices (``hand`` mask): there, a copy and the hand cannot be told apart. A grid of that cell size bounds the
    work: each copy is compared with the hand's vertices in its own and the 26 neighbouring cells only."""
    reach = 2.0 * OWN_RADII * radius
    near, mine = points[copies], points[hand]
    if not len(near) or not len(mine) or reach <= 0.0:
        return False
    lo, hi = mine.min(axis=0) - reach, mine.max(axis=0) + reach
    near = near[np.all((near >= lo) & (near <= hi), axis=1)]
    if not len(near):
        return False
    cells = {}
    for i, key in enumerate(map(tuple, np.floor(mine / reach).astype(np.int64))):
        cells.setdefault(key, []).append(i)
    offsets = [(x, y, z) for x in (-1, 0, 1) for y in (-1, 0, 1) for z in (-1, 0, 1)]
    near_keys = np.floor(near / reach).astype(np.int64)
    unique, inverse = np.unique(near_keys, axis=0, return_inverse=True)
    inverse = inverse.reshape(-1)
    for u, key in enumerate(map(tuple, unique)):
        found = [i for dx, dy, dz in offsets for i in cells.get((key[0] + dx, key[1] + dy, key[2] + dz), ())]
        if not found:
            continue
        block, theirs = near[inverse == u], mine[found]
        for start in range(0, len(block), 256):   # bounded on both sides: 256 copies x 4096 hand vertices
            part = block[start:start + 256]
            for begin in range(0, len(theirs), 4096):
                chunk = theirs[begin:begin + 4096]
                if (((part[:, None, :] - chunk[None, :, :]) ** 2).sum(axis=2) <= reach * reach).any():
                    return True
    return False


def phalanx_count(hs):
    """The most phalanges any digit of ``hs``'s hand has."""
    return max((len(d.joints) for d in hs.hand.digits), default=0)


def keeps_vertices(mesh_obj):
    """Whether every viewport modifier keeps the mesh's vertices (the evaluated mesh is the skin, vertex for vertex)."""
    return {m.type for m in mesh_obj.modifiers if m.show_viewport} <= KEEPS_VERTICES


def channel_values(hs, n, exempt=None):
    """{channel: (n,) float} of one hand on a mesh of ``n`` vertices: 1 on the vertices of each digit (its index in
    ``hs.hand.digits``), the palm and the hand's region; ``exempt``: the solve's rest exemption on the body itself
    (compact mask, True = rests in the body); ``d<k>p<i>``: 1 on digit ``k``'s vertices of its phalanx ``i`` (the
    joint weighting them most), so a blend says which of that digit's phalanges share a displayed vertex."""
    from .hand_skin import PALM
    names = CHANNELS + tuple("d%d" % k for k in range(len(hs.hand.digits))) + tuple(
        "d%dp%d" % (k, i) for k, digit in enumerate(hs.hand.digits) for i in range(len(digit.joints)))
    out = {name: np.zeros(n, dtype=np.float32) for name in names}
    mesh = hs.mesh_index
    for k in range(len(hs.hand.digits)):
        out["d%d" % k][mesh[hs.owner == k]] = 1.0
        joints = hs.hand.digits[k].joints
        if joints:
            mine = np.where(hs.owner == k)[0]
            share = np.stack([hs.skin.weights_of([j])[mine] for j in joints])
            which = np.argmax(share, axis=0)
            for i in range(len(joints)):
                out["d%dp%d" % (k, i)][mesh[mine[which == i]]] = 1.0
    out["palm"][mesh[hs.owner == PALM]] = 1.0
    out["region"][mesh[hs.region]] = 1.0
    if exempt is not None:
        out["exempt"][mesh[np.asarray(exempt, dtype=bool)]] = 1.0
    return out


def read(win, rig, triangles=False, hands=()):
    """The ``Displayed`` mesh of ``rig`` now (the pose written and evaluated). ``triangles``: also its triangles, for
    a grab of the body itself. ``hands``: [(HandSkin, exempt compact mask or None)] to tell apart on a mesh whose
    modifiers build vertices. Raises ``Unverifiable`` when it cannot be checked."""
    from . import mesh_transform
    mesh_obj, armature = rig.mesh, rig.armature
    to_armature = np.linalg.inv(np.array(armature.matrix_world)) @ np.array(mesh_obj.matrix_world)
    flat = mesh_transform.collapsed(mesh_obj) or mesh_transform.collapsed(armature)
    require_checkable(mesh_obj, deform_only=triangles)
    depsgraph = win.view_layer.depsgraph
    if not shows_self(mesh_obj, depsgraph):
        raise Unverifiable("Blender hides %r's own mesh in the viewport (Show Instancer is off)" % mesh_obj.name[:64],
                           "hidden", mesh_obj.name)
    extra = shown_besides(mesh_obj, depsgraph, np.linalg.inv(np.array(armature.matrix_world)))
    if triangles and len(extra):   # a collider of unknown shape for a grab of the body itself
        raise Unverifiable("%r shows instances, curves or points besides its mesh, a collider whose shape Hand Grab "
                           "cannot read for a grab of the body itself" % mesh_obj.name[:64], "instancing",
                           mesh_obj.name)
    if keeps_vertices(mesh_obj) and rig.blender_positions is not None:
        tris = None
        if triangles:   # Blender's own tessellation of the evaluated faces (a deformed n-gon splits by position)
            _, _, tris = _evaluated(win, mesh_obj, (), True)
            tris = mesh_transform.wound(tris, to_armature, flat=flat)
        return Displayed(rig.blender_positions, tris, True, "evaluated mesh", extra=extra)
    data = mesh_obj.data
    n = len(data.vertices)
    written, per_hand = {"known": np.ones(n, dtype=np.float32)}, []
    for j, (hs, exempt) in enumerate(hands):
        values = channel_values(hs, n, exempt)
        per_hand.append((hs, j, tuple(values)))
        for name, column in values.items():
            written["%d_%s" % (j, name)] = column
    copier = builds(mesh_obj)
    if copier is not None and hands:   # where the solve puts every hand-skin vertex, to tell its own copy
        written.update(predicted_values(rig, [hs for hs, _ in hands], n))
    names, assigned = [], {}
    try:
        for key, values in written.items():
            attribute = data.attributes.new(PREFIX + key, "FLOAT", "POINT")
            names.append(attribute.name)   # Blender's own name (it suffixes one already taken)
            assigned[key] = attribute.name
            attribute.data.foreach_set("value", values)
        data.update()
        win.view_layer.update()
        co, found, tris = _evaluated(win, mesh_obj, names, triangles)
    except (AttributeError, RuntimeError, TypeError) as error:   # a linked or overridden mesh: not writable
        raise Unverifiable("Hand Grab cannot mark the mesh's parts to check it (%s)" % str(error)[:120]) from None
    finally:
        for name in names:
            attribute = data.attributes.get(name)
            if attribute is not None:
                data.attributes.remove(attribute)
        if names:
            data.update()
            win.view_layer.update()
    missing = [name for name in names if found.get(name) is None]
    if missing:
        culprit = copier.name if copier is not None else None
        raise Unverifiable("modifier %r drops the marks that tell the displayed hand apart" % (culprit or "?")[:64],
                           "modifier" if culprit else None, culprit)
    value = {key: found[name] for key, name in assigned.items()}
    shares = {hs.hand.name: {name: value["%d_%s" % (j, name)] for name in channels} for hs, j, channels in per_hand}
    points = co @ to_armature[:3, :3].T + to_armature[:3, 3]
    own = {}
    if copier is not None and hands:
        predicted = np.stack([value[c] for c in PREDICTED_CHANNELS[:3]], axis=1)
        own = own_hands(points, predicted, value["pw"], [(hs, shares[hs.hand.name]) for hs, _j, _c in per_hand],
                        copier.name)
    if tris is not None:
        tris = mesh_transform.wound(tris, to_armature, flat=flat)
    return Displayed(points, tris, False, "displayed mesh (parts carried by its modifiers)", shares=shares,
                     known=value["known"], own=own, extra=extra)


def predicted_values(rig, hand_skins, n):
    """{"px", "py", "pz", "pw": (n,) float} where the solve's forward model puts each hand-skin vertex of
    ``hand_skins`` now (armature space, times ``pw``), ``pw`` 1 on those vertices and 0 elsewhere."""
    index = np.unique(np.concatenate([hs.mesh_index for hs in hand_skins]))
    at = rig.skin.deform(rig.skeleton, np.asarray(rig.skeleton.posed, dtype=np.float64), index)
    out = {name: np.zeros(n, dtype=np.float32) for name in PREDICTED_CHANNELS}
    for axis, name in enumerate(PREDICTED_CHANNELS[:3]):
        out[name][index] = at[:, axis]
    out["pw"][index] = 1.0
    return out


def _evaluated(win, mesh_obj, names, with_triangles):
    """(positions, {attribute name: (n,) values or None}, triangles or None) of the evaluated mesh, in the mesh's own
    space."""
    evaluated = mesh_obj.evaluated_get(win.view_layer.depsgraph)
    temporary = evaluated.to_mesh()
    try:
        n = len(temporary.vertices)
        if n > MAX_DISPLAYED_VERTICES:
            raise Unverifiable("the displayed mesh has more than %d vertices" % MAX_DISPLAYED_VERTICES)
        co = np.empty(n * 3)
        mesh_buffers.read_positions(temporary, co)
        found = {}
        for name in names:
            attribute = temporary.attributes.get(name)
            if attribute is None or attribute.domain != "POINT" or attribute.data_type != "FLOAT":
                found[name] = None
                continue
            values = np.empty(n)
            attribute.data.foreach_get("value", values)
            found[name] = values
        tris = None
        if with_triangles:
            from .hand_grab_read import MAX_PROP_TRIANGLES   # the collider's own budget (the body is one)
            if len(temporary.loops) - 2 * len(temporary.polygons) > MAX_PROP_TRIANGLES:   # before tessellating
                raise Unverifiable("the displayed mesh has more than %d triangles" % MAX_PROP_TRIANGLES)
            temporary.calc_loop_triangles()
            m = len(temporary.loop_triangles)
            tris = np.empty(m * 3, dtype=np.int64)
            temporary.loop_triangles.foreach_get("vertices", tris)
            tris = tris.reshape(-1, 3)
    finally:
        evaluated.to_mesh_clear()
    return co.reshape(-1, 3), found, tris


def prop_instances(obj, depsgraph, budget=MAX_DISPLAYED_VERTICES, triangle_budget=MAX_DISPLAYED_TRIANGLES):
    """``hand_grab_instances.prop_instances``: what a prop shows besides its evaluated mesh."""
    from .hand_grab_instances import prop_instances as read_instances
    return read_instances(obj, depsgraph, budget, triangle_budget)


def shown_besides(obj, depsgraph, inv_armature):
    """``hand_grab_instances.shown_besides``: what the skin shows besides its evaluated mesh."""
    from .hand_grab_instances import shown_besides as read_besides
    return read_besides(obj, depsgraph, inv_armature)
