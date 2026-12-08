# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Whether a shape key is still the one Angelo wrote (doc/angelo/face_expressions.rst, "Ownership"). numpy only.

A key's signature is a sketch of its per-vertex offsets from its reference key: ``K`` sums of every vertex's offset
VECTOR, each vertex weighted +1 or -1 by a fixed pseudo-random sign per sketch. Comparing two signatures first takes
out the one rotation and uniform scale that best maps the stored sketch onto the current one (Procrustes, proper
rotations only), then measures what is left against the sketch's size.

* Unchanged by what is not an edit to the key: a Basis edit Blender carries into the keys (offsets stay the same), an
  applied rotation or uniform scale, a moved object (offsets are differences, in the mesh's own space).
* Changed by any edit to the key, local or not, along or across its motion: a vertex's change adds +-its change to
  every sketch, so it shows unless it cancels in all ``K`` sketches at once (zero-mean signs; the v7 break-it review,
  M1, showed a summary of offset lengths missed 30-vertex brushes and sideways pushes). A mirror is not a rotation and
  shows too, as does a different vertex count.
* A key whose whole motion was turned or flipped is a rotation of its offsets alone, so the reference shape is
  sketched with the same signs. The shape's rotation and scale (always well determined: a head spans three
  dimensions, a key's motion may not) must also map the stored offsets onto the current ones, within ``ALIGN``. An
  applied transform moves shape and offsets together; a turned key moves only its offsets (off by about 100%). A
  Basis edit moves the shape's fit far less than that.

What is left is compared with the larger of two bounds. ``SAME`` of the sketch's size; and the float32 noise an
applied transform leaves (``noise``), which follows the moving vertices' distance from the mesh's origin, not the
key's size: each stored coordinate is rounded to 2^-24 of itself, so a key moving 2 mm on a head 1.65 m up (a full
body's mesh, its origin at the feet) carries noise near 1e-4 of its sketch, five times ``SAME`` (v9 break-it review,
SHOULD-1). That allowance is granted only when the coordinates were rewritten (the reference shape's sketch changed)
and is the stored record's (v11 break-it review, SHOULD-1): an untouched mesh allows nothing for noise, so any sculpt
past ``SAME`` shows however large or far off the mesh is. After a transform, what a sculpt must exceed grows with
sqrt(moving vertices) x their distance from the origin: measured in ``test_native_face_keysig``. The record keeps the
moving vertices' count, spread and centre and the mesh's centre, so the allowance is today's distance as the shape's
fit maps them: an applied translation (a head modelled at the origin, placed on a body, Apply All Transforms) moves it
(v12 delta check, SHOULD-1). Blender applies a transform in float32 (``mul_m4_v3``), each product rounded at the
coordinate it reads, so the vertices' distance BEFORE the transform bounds the rounding too: the stored noise, in
today's units, is the floor (a head 1.65 m up turned and parked at the origin; v13 delta check, SHOULD-1). Neither
bound is widened by an edit (it changes neither the stored vertices nor the shape). A non-uniform or negative scale is
not a rotation and uniform scale, so its key reads as edited (kept; Remake Edited replaces it).

Not proof against a crafted edit: the signs are fixed and public, so two vertices with the same 16 signs pushed
opposite ways, or noise shaped off every sketch, go unseen; an accidental sculpt cannot do that (the threat model is
the honest mistake; doc/angelo/face_expressions.rst). ``ALIGN`` is looser than ``SAME``: a whole key's strength
changed by under 1%, or its motion turned by under half a degree, reads the same.
"""

import functools

import numpy as np

K = 16           # Sketches per key.
SAME = 2e-5      # Of the sketch's size: what is left after the best rotation and scale, for the same key.
SEED = 52        # Fixed: the same mesh gets the same signs in every session and on every machine.
ALIGN = 0.01     # Of the sketch's size: the shape's rotation and scale map the stored offsets this closely.
NOISE = 3.0      # Times the float32 bound (``noise``): measured residuals reached 0.71 of it (v11 break-it review).
ROUND = 2.0 ** -23   # A float32 coordinate's rounding, as a share of its size (both key and reference rounded).


@functools.lru_cache(maxsize=4)
def _cached(count):   # int8: 4.8 MB for 300,000 vertices, cast per product (v11 break-it review, N1).
    signs = (np.random.default_rng(SEED).integers(0, 2, size=(K, count)) * 2 - 1).astype(np.int8)
    signs.setflags(write=False)
    return signs


def _signs(count):   # The same signs for a vertex count, made once (v9 break-it review, N3: 2.8 s to 0.3 s).
    return _cached(int(count))


def sketch(offsets):
    """(K, 3) sketch of ``offsets`` (N, 3), as a flat list for a record."""
    offsets = np.asarray(offsets, dtype=np.float64).reshape(-1, 3)
    return [float("%.10g" % v) for v in (_signs(len(offsets)).astype(np.float64) @ offsets).ravel()]


def shape_sketch(base):
    """The reference shape's sketch about its centre: the same for every key of one mesh (made once per mesh)."""
    base = np.asarray(base, dtype=np.float64).reshape(-1, 3)
    return sketch(base - base.mean(axis=0))


def signature(offsets, relative="", base=None, shape=None):
    """What a record keeps for a key: its vertex count, its relative key (``""`` for the mesh's reference key, else its
    name), its sketch, the float32 noise its moving vertices can carry and (``base``, the reference shape's points,
    or ``shape``, their sketch) the shape's sketch."""
    offsets = np.asarray(offsets, dtype=np.float64).reshape(-1, 3)
    out = {"n": int(len(offsets)), "relative": relative, "sketch": sketch(offsets), "noise": 0.0}
    if base is not None:
        base = np.asarray(base, dtype=np.float64).reshape(-1, 3)
        moving = base[np.any(offsets != 0.0, axis=1)]
        out["noise"] = float("%.6g" % (np.sqrt(K) * ROUND * float(np.linalg.norm(moving))))
        out["shape"] = shape if shape is not None else shape_sketch(base)
        out["centre"] = _point(base.mean(axis=0)) if len(base) else [0.0, 0.0, 0.0]
        at = moving.mean(axis=0) if len(moving) else np.zeros(3)
        spread = float(np.sqrt(((moving - at) ** 2).sum(axis=1).mean())) if len(moving) else 0.0
        out["moving"] = {"m": int(len(moving)), "spread": float("%.6g" % spread), "at": _point(at)}
    return out


def _point(p):
    return [float("%.10g" % v) for v in p]


def _allowance(stored, now, rotation, scale):
    """The float32 noise bound for today's coordinates of the stored moving vertices (``noise``'s formula at their
    spread times ``scale`` about their centre, mapped by the shape's fit from the mesh's centre then to now), or None
    for a record without them."""
    try:
        moving = stored["moving"]
        m, spread = int(moving["m"]), float(moving["spread"])
        at = np.asarray(moving["at"], dtype=np.float64).reshape(3)
        then, today = (np.asarray(x["centre"], dtype=np.float64).reshape(3) for x in (stored, now))
    except (KeyError, TypeError, ValueError):
        return None
    centre = today + scale * (at - then) @ rotation
    return float(np.sqrt(K) * ROUND * np.sqrt(m * ((spread * scale) ** 2 + float(centre @ centre))))


def _fit(a, b):
    """(rotation, scale, what is left) of the proper rotation and uniform scale best mapping ``a`` onto ``b``."""
    u, sigma, vt = np.linalg.svd(a.T @ b)
    flip = np.ones(3)
    flip[2] = np.sign(np.linalg.det(u @ vt)) or 1.0   # A proper rotation: a mirror is an edit, not a pose.
    rotation = u @ np.diag(flip) @ vt
    scale = float((sigma * flip).sum()) / float(np.linalg.norm(a)) ** 2
    return rotation, scale, float(np.linalg.norm(b - scale * a @ rotation))


def same(stored, now):
    """Whether signature ``now`` is the key ``stored`` described: same vertex count and relative key, and the sketches
    equal up to one rotation and uniform scale. Anything unreadable is not the same (the key is then kept)."""
    if not isinstance(stored, dict) or not isinstance(now, dict):
        return False
    if stored.get("n") != now.get("n") or stored.get("relative") != now.get("relative"):
        return False
    try:
        a = np.asarray(stored["sketch"], dtype=np.float64).reshape(K, 3)
        b = np.asarray(now["sketch"], dtype=np.float64).reshape(K, 3)
    except (KeyError, TypeError, ValueError):
        return False
    size_a, size_b = float(np.linalg.norm(a)), float(np.linalg.norm(b))
    if size_a == 0.0 or size_b == 0.0:
        return size_a == size_b
    _rotation, _scale, left = _fit(a, b)
    if "shape" not in stored or "shape" not in now:
        return "shape" not in stored and "shape" not in now and left <= SAME * size_b
    try:
        shape_rotation, shape_scale, _left = _fit(np.asarray(stored["shape"], dtype=np.float64).reshape(K, 3),
                                                  np.asarray(now["shape"], dtype=np.float64).reshape(K, 3))
    except (TypeError, ValueError, ZeroDivisionError):
        return False
    # Float32 rounding exists only when the coordinates were rewritten (an applied transform, a Basis edit): the
    # reference shape's sketch then differs. Untouched, the residual is exactly 0 and nothing is allowed for it
    # (v11 break-it review, SHOULD-1). Rewritten, the larger of where the stored moving vertices are today (a
    # translation included; v12 delta check, SHOULD-1) and where they were (float32 products round at the coordinate
    # they read; v13 delta check, SHOULD-1) bounds it; the edit itself cannot widen either.
    noise = 0.0
    if stored["shape"] != now["shape"]:
        then = float(stored.get("noise") or 0.0) * abs(shape_scale)
        bound = _allowance(stored, now, shape_rotation, abs(shape_scale))
        if bound is None:   # A record without them: the smaller of the stored noise in today's units and today's;
            # with the floor below it gets the stored noise in today's units, or today's when none is stored (v14 NIT).
            bound = min(then, float(now.get("noise") or 0.0)) if then else float(now.get("noise") or 0.0)
        noise = NOISE * max(bound, then)
    if left > max(SAME * size_b, noise):
        return False
    return float(np.linalg.norm(b - shape_scale * a @ shape_rotation)) <= max(ALIGN * size_b, noise)
