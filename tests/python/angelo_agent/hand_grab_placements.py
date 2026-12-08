# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Placement tables for Hand Grab WRAP: synthetic hands x prop shapes x ordinary placements (numpy only).

Each trial places a prop in the hand's own frame (knuckle line, finger direction, palm normal) at an offset off the
palm and down the fingers, sized in the hand's own units, and runs the solver from rest. A trial records what the
solver reports: digits contacted, the deepest exact vertex depth (finger radii and metres), and whether the result
was offered as applicable. The same grid runs on hands that differ in side, size, rest curl, roll and pose, and on
cylinders, boxes, spheres and a tilted rod, so a rule tuned to one hand or prop shows up as a miss on another.

Run as a script for the table: ``python hand_grab_placements.py [--quick]`` (prints JSON lines and a summary).
"""

import json
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import hand_fixtures as F  # noqa: E402
from angelo_agent import hand_prop_contact as P, hand_prop_pose as HP, hand_rig as H, hand_skin as S  # noqa: E402

# The F5 grid in the hand's own units: off the palm and down the fingers as shares of the middle finger's length,
# prop radius as multiples of the finger radius (F5's statue: 0.016 / 0.022 m on a ~0.0117 m finger radius).
OFFS = (0.33, 0.44, 0.56, 0.67)
ALONGS = (0.22, 0.39, 0.56)
RADII = (1.37, 1.88)


def _basis(axis):
    axis = axis / np.linalg.norm(axis)
    helper = np.array([1.0, 0, 0]) if abs(axis[0]) < 0.9 else np.array([0, 1.0, 0])
    u = np.cross(axis, helper)
    u /= np.linalg.norm(u)
    return u, np.cross(axis, u), axis


def cylinder(center, axis, radius, length, segments=32):
    """Watertight capped cylinder along ``axis`` with outward winding."""
    u, v, w = _basis(np.asarray(axis, float))
    c = np.asarray(center, float)
    ring = [c + radius * (math.cos(a) * u + math.sin(a) * v) for a in np.linspace(0, 2 * math.pi, segments,
                                                                                  endpoint=False)]
    verts = [p - w * length / 2 for p in ring] + [p + w * length / 2 for p in ring]
    verts += [c - w * length / 2, c + w * length / 2]
    n = segments
    tris = []
    for i in range(n):
        j = (i + 1) % n
        tris += [(i, j, n + j), (i, n + j, n + i), (2 * n, j, i), (2 * n + 1, n + i, n + j)]
    return np.array(verts), np.array(tris, dtype=np.int64)


def box(center, axes, half):
    """Watertight box with its edges along the three ``axes`` (columns) and half extents ``half``."""
    c = np.asarray(center, float)
    corners = []
    for sx in (-1, 1):
        for sy in (-1, 1):
            for sz in (-1, 1):
                corners.append(c + axes[0] * sx * half[0] + axes[1] * sy * half[1] + axes[2] * sz * half[2])
    quads = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    tris = []
    for a, b, cc, d in quads:
        tris += [(a, b, cc), (a, cc, d)]
    verts, tris = np.array(corners), np.array(tris, dtype=np.int64)
    # Outward winding whatever the handedness of ``axes``.
    centre = verts.mean(axis=0)
    for t in tris:
        p0, p1, p2 = verts[t]
        if np.dot(np.cross(p1 - p0, p2 - p0), p0 - centre) < 0:
            t[1], t[2] = t[2], t[1]
    return verts, tris


def sphere(center, radius, segs=24, rings=16):
    c = np.asarray(center, float)
    verts = [c + [0, 0, radius]]
    for r_i in range(1, rings):
        phi = math.pi * r_i / rings
        for s_i in range(segs):
            th = 2 * math.pi * s_i / segs
            verts.append(c + radius * np.array([math.sin(phi) * math.cos(th), math.sin(phi) * math.sin(th),
                                                math.cos(phi)]))
    verts.append(c - [0, 0, radius])
    tris = []
    for s in range(segs):
        tris.append((0, 1 + s, 1 + (s + 1) % segs))
    for r_i in range(rings - 2):
        a0, a1 = 1 + r_i * segs, 1 + (r_i + 1) * segs
        for s in range(segs):
            s2 = (s + 1) % segs
            tris += [(a0 + s, a1 + s, a1 + s2), (a0 + s, a1 + s2, a0 + s2)]
    south, last = len(verts) - 1, 1 + (rings - 2) * segs
    for s in range(segs):
        tris.append((south, last + (s + 1) % segs, last + s))
    return np.array(verts), np.array(tris, dtype=np.int64)


HANDS = {
    # name: hand_bones kwargs
    "left": dict(side="Left"),
    "right": dict(side="Right", roll_seed=3),
    "right_large_curled": dict(side="Right", middle=0.09, palm=0.095, rest_curl=35.0, roll_seed=5),
    "left_small_tpose": dict(side="Left", middle=0.045, palm=0.055, t_pose=True, roll_seed=7),
    "right_metacarpals": dict(side="Right", metacarpals=True, rest_curl=20.0, roll_seed=11),
    # A sculpted statue's hand rigged where it stands: fingers half closed in the rest pose.
    "right_statue_curl": dict(side="Right", middle=0.085, palm=0.09, rest_curl=70.0, roll_seed=13),
    "left_statue_curl": dict(side="Left", middle=0.08, palm=0.085, rest_curl=55.0, roll_seed=17),
}


def build_hand(name, finger_radius_share=0.125):
    kw = HANDS[name]
    skel = F.hand_bones(**kw).skeleton()
    (hand,) = H.set_palm_normals(H.find_hands(skel))
    middle = kw.get("middle", 0.06)
    hs = S.HandSkin(hand, F.tube_skin(skel, radius=middle * finger_radius_share))
    return skel, hand, hs, middle


def hand_frame(skel, hand):
    """(knuckle centre, finger direction, palm normal, across) in armature space."""
    knuckles = [skel.heads[f.joints[0]] for f in hand.fingers]
    centre = np.mean(knuckles, axis=0)
    across = knuckles[-1] - knuckles[0]
    across /= np.linalg.norm(across)
    n = hand.palm_normal / np.linalg.norm(hand.palm_normal)
    along = hand.axis()
    along = along - n * float(along @ n)
    along /= np.linalg.norm(along)
    return centre, along, n, across


def prop_mesh(shape, skel, hand, hs, middle, off, along_share, radius_mult):
    centre, along, n, across = hand_frame(skel, hand)
    r = hs.finger_radius * radius_mult
    c = centre + n * (off * middle) + along * (along_share * middle)
    if shape == "cylinder":
        return cylinder(c, across, r, 4.0 * middle)
    if shape == "box":
        return box(c, (across, along, n), (2.0 * middle, r, r))
    if shape == "sphere":
        return sphere(centre + n * (off * middle + r) + along * (along_share * middle), r * 1.6)
    if shape == "tilted_rod":
        axis = across + 0.45 * along
        return cylinder(c, axis / np.linalg.norm(axis), r * 0.8, 4.0 * middle)
    raise ValueError(shape)


def trial(hand_name, shape, off, along_share, radius_mult, clearance=0.02, built=None):
    skel, hand, hs, middle = built or build_hand(hand_name)
    verts, tris = prop_mesh(shape, skel, hand, hs, middle, off, along_share, radius_mult)
    prop = P.PropSurface([(verts, tris)], strict=True)
    res = HP.solve_hand_grab(hs, prop, mode="WRAP", clearance=clearance, armature_handle="arm")
    active = [d for d in res["digits"] if d["active"]]
    depth_m = max((d["depth_meters"] for d in active), default=0.0)
    return {
        "hand": hand_name, "shape": shape, "off": off, "along": along_share, "radius": radius_mult,
        "contacted": len(res["contacted_digits"]),
        "depth_r": res["max_penetration_finger_radii"],
        "depth_mm": round(depth_m * 1000.0, 2),
        "allowed_r": round(max(0.0, -clearance), 4),
        "applicable": bool(res["operations"]) and res["complete"],
        "status": res.get("status"),
        "past": [(p["role"], p["depth_finger_radii"]) for p in res.get("past_clearance", ())],
        "palm_r": res.get("palm_depth_finger_radii"),
        "stops": {d["role"]: d["stopped_by"] for d in active},
        "seconds": res["seconds"],
    }


SHAPES = ("cylinder", "box", "sphere", "tilted_rod")


def cases(hands=tuple(HANDS), shapes=SHAPES, quick=False):
    offs, alongs, radii = (OFFS[::2], ALONGS[::2], RADII[:1]) if quick else (OFFS, ALONGS, RADII)
    return [(h, s, o, a, r) for h in hands for s in shapes for r in radii for o in offs for a in alongs]


def _run(case):
    return trial(*case)


def grid(hands=tuple(HANDS), shapes=SHAPES, quick=False, jobs=1):
    todo = cases(hands, shapes, quick)
    if jobs <= 1:
        for case in todo:
            yield trial(*case)
        return
    import multiprocessing
    with multiprocessing.get_context("fork").Pool(jobs) as pool:
        yield from pool.imap(_run, todo)


def violates(row, tolerance=0.05):
    """A result offered as applicable whose deepest finger goes past the clearance it was asked for."""
    return row["applicable"] and row["depth_r"] > row["allowed_r"] + tolerance


def main(argv):
    def opt(name, default):
        return argv[argv.index(name) + 1] if name in argv else default
    hands = tuple(opt("--hands", ",".join(HANDS)).split(","))
    shapes = tuple(opt("--shapes", ",".join(SHAPES)).split(","))
    rows = []
    for row in grid(hands, shapes, quick="--quick" in argv, jobs=int(opt("--jobs", "1"))):
        rows.append(row)
        print(json.dumps(row), flush=True)
    bad = [r for r in rows if violates(r)]
    clean = [r for r in rows if r["applicable"] and not violates(r) and r["contacted"] >= 2]
    refused = [r for r in rows if not r["applicable"]]
    print(json.dumps({"trials": len(rows), "applicable_past_clearance": len(bad), "clean_wrapped_2plus": len(clean),
                      "not_applied": len(refused),
                      "worst_applicable_depth_r": max((r["depth_r"] for r in rows if r["applicable"]), default=0)}))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
