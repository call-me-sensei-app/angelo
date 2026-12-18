# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Measured facts about generated face shapes, and the checks the agent's verifier states
(doc/angelo/face_expressions.rst). numpy only, no Blender; reads, never writes.

Facts are read from the shapes themselves, never from how they were made, and in face units (1 = the eye spacing)
so one tolerance fits every head size:

* ``moved``: points a shape moves, and how far at most;
* ``flipped``: triangles whose facing turns over at full strength (a fold the person would have to sculpt away);
* ``mirror``: each Left shape against its Right twin, by where and how much they move over the surface (each
  point weighted by its share of the surface, so neither a denser side nor a seam's split vertices count twice),
  mirrored across the face's middle, on the part of the surface that mirrors itself (``MIRROR_NEAR``: a lock of
  hair over one eye or a generated mesh's uneven sides are the mesh's, not the shapes'); meshes need not be symmetric
  point for point;
* ``outside``: the farthest any point beyond the face moves (the back of the head and the neck stay put).
"""

import numpy as np

from .face_rig_frame import Frame
from .face_rig_spec import SHAPES, mirror_name, side_of

STILL = 1e-4            # Face units: a point moving less than this has not moved.
FACE_REACH = 2.6        # Face units from the face's centre: beyond this a point is outside the face.
MIRROR_PLACE = 0.08     # Face units: how far a twin's centre of motion may be from the mirror of its own.
MIRROR_AMOUNT = 0.15    # Of the larger: how far a twin's total motion may differ.
MIRROR_NEAR = 0.03      # Face units: a point with a point of the mesh this near its mirror image mirrors itself.
FLIP_LIMIT = 0.002      # Of a mesh's triangles: folds allowed at full strength (a few slivers at lid seams).
WITH_JAW = frozenset({"mouthClose"})
EMPTY_OK = frozenset({"tongueOut", "eyeLookDownLeft", "eyeLookInLeft", "eyeLookOutLeft", "eyeLookUpLeft",
                      "eyeLookDownRight", "eyeLookInRight", "eyeLookOutRight", "eyeLookUpRight"})


def _normals(points, triangles):
    v = points[triangles]
    return np.cross(v[:, 1] - v[:, 0], v[:, 2] - v[:, 0])


def measure(points, triangles, shapes, landmarks):
    """{"shapes": {name: facts}, "pairs": {left: facts}, "scale": eye spacing}."""
    points = np.asarray(points, float)
    triangles = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
    frame = Frame.from_landmarks(landmarks)
    local = frame.to_local(points)
    centre = 0.5 * (frame.to_local(landmarks["CHIN"]) + np.zeros(3))
    reach = np.linalg.norm(local - centre, axis=1)
    outside = reach > FACE_REACH
    base_normals = _normals(points, triangles) if len(triangles) else None
    share = np.zeros(len(points))   # Each point's share of the surface (a third of each triangle it is a corner of).
    if base_normals is not None:
        area = np.linalg.norm(base_normals, axis=1) / (6.0 * frame.scale ** 2)
        for corner in range(3):
            np.add.at(share, triangles[:, corner], area)
    if not share.any():
        share[:] = 1.0
    symmetric = _mirrors_itself(local, ~outside)
    facts = {}
    for name, offsets in shapes.items():
        d = np.linalg.norm(np.asarray(offsets, float), axis=1) / frame.scale
        moved = d > STILL
        entry = {"moved": int(moved.sum()), "max": round(float(d.max(initial=0.0)), 5),
                 "outside_max": round(float(d[outside].max(initial=0.0)), 5), "flipped": 0}
        if base_normals is not None and moved.any():
            touched = moved[triangles].any(axis=1)
            # mouthClose is ARKit's lips-together *while the jaw is open*: alone it presses the lips into each other,
            # so its folds are read with jawOpen at full strength.
            pose = offsets + shapes["jawOpen"] if name in WITH_JAW and "jawOpen" in shapes else offsets
            after = _normals(points + pose, triangles[touched])
            entry["flipped"] = int(((after * base_normals[touched]).sum(axis=1) < 0.0).sum())
        if moved.any() and share[moved].any():
            weights = d[moved] * share[moved]
            entry["centre"] = [round(float(x), 4) for x in (local[moved] * weights[:, None]).sum(0) / weights.sum()]
            entry["amount"] = round(float(weights.sum()), 8)
            mirrored = weights * symmetric[moved]   # The same, on the surface that mirrors itself only.
            if mirrored.sum() > 0.0:
                entry["mirror_centre"] = [round(float(x), 4)
                                          for x in (local[moved] * mirrored[:, None]).sum(0) / mirrored.sum()]
                entry["mirror_amount"] = round(float(mirrored.sum()), 8)
        facts[name] = entry
    pairs = {}
    for name in shapes:
        if side_of(name) != 1 or mirror_name(name) not in facts:
            continue
        left, right = facts[name], facts[mirror_name(name)]
        if "mirror_centre" not in left or "mirror_centre" not in right:
            pairs[name] = {"place": None, "amount": None}
            continue
        mirrored = np.array(right["mirror_centre"]) * np.array([-1.0, 1.0, 1.0])
        place = float(np.linalg.norm(np.array(left["mirror_centre"]) - mirrored))
        amount = abs(left["mirror_amount"] - right["mirror_amount"]) / max(left["mirror_amount"],
                                                                         right["mirror_amount"], 1e-9)
        pairs[name] = {"place": round(place, 4), "amount": round(float(amount), 4)}
    face_share = share[~outside].sum()
    mirrors = float(share[~outside & symmetric].sum() / face_share) if face_share > 0 else 0.0
    return {"shapes": facts, "pairs": pairs, "scale": frame.scale, "triangles": int(len(triangles)),
            "mirrors": round(mirrors, 4)}


def _mirrors_itself(local, inside, near=MIRROR_NEAR):
    """Per point: whether the mirror image (across x = 0) of this point of the face has a point of the face within
    about ``near`` (a grid of that size, the neighbouring cells counted). Points outside the face are False."""
    out = np.zeros(len(local), dtype=bool)
    if not inside.any():
        return out
    cells = np.floor(local[inside] / near).astype(np.int64)
    low = cells.min(axis=0) - 2
    span = cells.max(axis=0) - low + 3
    def code(c):
        return ((c[:, 0] - low[0]) * span[1] + (c[:, 1] - low[1])) * span[2] + (c[:, 2] - low[2])
    taken = np.unique(code(cells))
    image = np.floor(local[inside] * np.array([-1.0, 1.0, 1.0]) / near).astype(np.int64)
    valid = (image[:, 0] >= low[0] + 1) & (image[:, 0] <= low[0] + span[0] - 2)   # Images off the face's side.
    image[:, 0] = np.clip(image[:, 0], low[0] + 1, low[0] + span[0] - 2)
    found = np.zeros(len(image), dtype=bool)
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for dz in (-1, 0, 1):
                found |= np.isin(code(image + np.array([dx, dy, dz])), taken, assume_unique=False)
    out[inside] = found & valid
    return out


def sweep_motion(points, triangles, shapes, landmarks, *, eye_spheres=None, eye_arcs=None,
                 jaw_indices=None, neck_indices=None, intensities=(0.25, 0.5, 1.0), product_pairs=None):
    """Sweep low/medium/full intensities and compound products on both sides and profiles."""
    from . import char_conform_motion_audit
    return char_conform_motion_audit.sweep_facial_motion(
        points, triangles, shapes, landmarks=landmarks, eye_spheres=eye_spheres, eye_arcs=eye_arcs,
        jaw_indices=jaw_indices, neck_indices=neck_indices, intensities=intensities, product_pairs=product_pairs,
    )


def checks(facts, expected=SHAPES):
    """One check per fact, each {"name", "passed", "detail"}."""
    shapes, pairs = facts["shapes"], facts["pairs"]
    missing = [name for name in expected if name not in shapes]
    empty = [name for name in expected if name in shapes and shapes[name]["moved"] == 0 and name not in EMPTY_OK]
    limit = max(1, int(FLIP_LIMIT * facts["triangles"]))
    folded = sorted(name for name, f in shapes.items() if f["flipped"] > limit)
    leaking = sorted(name for name, f in shapes.items() if f["outside_max"] > STILL * 10)
    unmatched = sorted(name for name, p in pairs.items() if p["place"] is not None and
                       (p["place"] > MIRROR_PLACE or p["amount"] > MIRROR_AMOUNT))
    # A pair with no surface that mirrors itself was not compared: when that is most pairs, the check says it could
    # not tell (None, read as not passed), never that the twins mirror.
    unmeasured = [name for name, p in pairs.items() if p["place"] is None]
    measured = bool(pairs) and len(unmeasured) * 2 <= len(pairs)
    return [
        {"name": "all_shapes", "passed": not missing,
         "detail": "%d of %d ARKit shapes%s" % (len(expected) - len(missing), len(expected),
                                                ("; missing " + ", ".join(missing[:6])) if missing else "")},
        {"name": "every_shape_moves", "passed": not empty,
         "detail": ("still: " + ", ".join(empty[:8])) if empty else "each shape moves the face"},
        {"name": "no_folds", "passed": not folded,
         "detail": ("more than %d flipped triangles in: %s" % (limit, ", ".join(folded[:8]))) if folded
         else "no shape turns more than %d triangles over" % limit},
        {"name": "face_only", "passed": not leaking,
         "detail": ("moves beyond the face: " + ", ".join(leaking[:8])) if leaking
         else "nothing beyond %.1f eye spacings of the face moves" % FACE_REACH},
        {"name": "sides_mirror", "passed": not unmatched if measured or unmatched else None,
         "detail": (("Left/Right twins differ: " + ", ".join(unmatched[:8]) + "; ") if unmatched
                    else "every compared Left shape mirrors its Right twin; " if measured else "")
         + "%d of %d twins compared" % (len(pairs) - len(unmeasured), len(pairs))
         + ("" if not unmeasured else "; %d could not be compared: no surface there mirrors itself" % len(unmeasured))
         + ("; compared where the mesh mirrors itself (%d%% of the face)" % round(100 * facts.get("mirrors", 1.0))
            if facts.get("mirrors", 1.0) < 0.95 else "")},
    ]
