# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Standing characters built from known joints, for auto-rig's landmark tests (no Blender): tubes for the limbs and
neck, an elliptical trunk, an ellipsoid head, wedges for the feet (instep to toes) and boxes for the hands.
``build(shape)`` returns ``(vertices, triangles, joints)`` in world space; ``joints`` are the true landmarks.

Proportions start from Drillis & Contini (1966) and each shape changes them (a child's large head, long legs, a
stocky trunk, a cartoon head), its arm angle (0 = T pose, 45 = A pose), its stance and the way it faces.
``DEVELOPMENT`` shapes are the ones the landmark rules were written against; ``SEEN`` shapes were meant to be held
out but ran once before the rules passed, so they only guard against regressions; ``HELD_OUT`` shapes were fixed
after the rules passed on ``DEVELOPMENT`` and before any run, and are never used to tune a rule.
"""

import numpy as np

ADULT = dict(height=1.8, head=0.13, neck=0.05, torso=0.29, shoulder=0.13, hip=0.095, upper_arm=0.186, forearm=0.146,
             hand=0.108, thigh=0.245, shin=0.246, ankle=0.039, foot=0.152, crotch=0.055, arm=45.0, stance=0.0,
             trunk_depth=0.07, thigh_r=0.045, arm_r=0.03, face="-Y", bend=0.0)

DEVELOPMENT = {
    "adult_a": dict(ADULT),
    "adult_t": dict(ADULT, arm=0.0, height=1.75),
    "child_a": dict(ADULT, height=1.1, head=0.2, torso=0.27, thigh=0.215, shin=0.21, upper_arm=0.17, forearm=0.13,
                    hand=0.1, arm=40.0),
    "stocky_t": dict(ADULT, height=1.6, shoulder=0.15, hip=0.11, trunk_depth=0.09, thigh_r=0.055, arm_r=0.038,
                     arm=5.0),
}

# Fixed before the first run, but run once before the rules passed on DEVELOPMENT (2026-11-18): seen, so they are a
# regression set now, never evidence.
SEEN = {
    "tall_a30_px": dict(ADULT, height=2.05, arm=30.0, face="+X", thigh=0.26, shin=0.26, torso=0.27),
    "cartoon_t_py": dict(ADULT, height=1.3, head=0.25, neck=0.04, torso=0.25, thigh=0.2, shin=0.19, upper_arm=0.15,
                         forearm=0.12, hand=0.12, arm=0.0, face="+Y"),
    "wide_stance_a": dict(ADULT, height=1.7, stance=0.06, arm=50.0, bend=0.02, face="-X"),
    "slim_a_bent": dict(ADULT, height=1.85, shoulder=0.115, hip=0.085, thigh_r=0.038, arm_r=0.024, arm=35.0,
                        bend=0.03),
}
# A second held-out set: it also ran once before the rules passed (one of it crashed), so it is seen too.
SEEN.update({
    "small_child_a55_mx": dict(ADULT, height=0.95, head=0.22, neck=0.035, torso=0.26, thigh=0.2, shin=0.2,
                               upper_arm=0.165, forearm=0.125, hand=0.1, arm=55.0, face="-X"),
    "long_legs_t_py": dict(ADULT, height=1.95, torso=0.27, thigh=0.27, shin=0.265, arm=10.0, face="+Y",
                           shoulder=0.125, hip=0.09),
    "broad_a20": dict(ADULT, height=1.82, shoulder=0.16, hip=0.1, trunk_depth=0.085, thigh_r=0.05, arm_r=0.036,
                      arm=20.0, bend=0.015),
    "chibi_a40_px": dict(ADULT, height=1.0, head=0.3, neck=0.03, torso=0.22, thigh=0.17, shin=0.16, ankle=0.045,
                         foot=0.17, upper_arm=0.13, forearm=0.11, hand=0.1, shoulder=0.12, hip=0.09, arm=40.0,
                         face="+X", stance=0.02),
})

# A third held-out set: it ran once (round 10, one miss: giant_t_px) before the rules last changed, so it is seen.
SEEN.update({
    "teen_a45_my": dict(ADULT, height=1.6, head=0.15, torso=0.28, thigh=0.25, shin=0.245, upper_arm=0.18,
                        forearm=0.14, hand=0.105, shoulder=0.12, hip=0.09, arm=45.0, face="-Y", bend=0.01),
    "giant_t_px": dict(ADULT, height=2.4, shoulder=0.17, hip=0.115, trunk_depth=0.09, thigh_r=0.055, arm_r=0.04,
                       arm=0.0, face="+X", neck=0.06),
    "toddler_a35_py": dict(ADULT, height=0.85, head=0.24, neck=0.03, torso=0.27, thigh=0.19, shin=0.185,
                           upper_arm=0.16, forearm=0.12, hand=0.1, shoulder=0.11, hip=0.085, arm=35.0, face="+Y"),
    "dancer_a25_mx": dict(ADULT, height=1.72, shoulder=0.12, hip=0.088, thigh_r=0.04, arm_r=0.026, arm=25.0,
                          stance=0.04, bend=0.02, face="-X", thigh=0.255, shin=0.255, torso=0.28),
})

# Fixed after the rules passed on DEVELOPMENT and every SEEN set (2026-11-18), before any run of them: the evidence.
HELD_OUT = {
    "lanky_a40_my": dict(ADULT, height=1.92, shoulder=0.125, hip=0.09, thigh_r=0.036, arm_r=0.025, arm=40.0,
                         upper_arm=0.19, forearm=0.15, hand=0.11, thigh=0.255, shin=0.25, face="-Y"),
    "kid_t_px": dict(ADULT, height=1.25, head=0.18, neck=0.04, torso=0.27, thigh=0.22, shin=0.215, upper_arm=0.17,
                     forearm=0.13, hand=0.1, shoulder=0.12, hip=0.09, arm=5.0, face="+X"),
    "hero_a50_mx": dict(ADULT, height=1.9, shoulder=0.15, hip=0.1, arm_r=0.035, thigh_r=0.05, arm=50.0, stance=0.03,
                        bend=0.02, face="-X", head=0.12),
}

# Held out until its live run exposed the Hips tie (skeleton_roles.HIPS_TIE, native-autorig 2026-11-26): a rule was
# changed for it, so it is a development case now (the break-it of cbf0cb68986, S4).
SEEN["heavy_a30_py"] = dict(ADULT, height=1.68, shoulder=0.155, hip=0.115, trunk_depth=0.1, thigh_r=0.06, arm_r=0.042,
                            arm=30.0, face="+Y", bend=0.01)

# Fixed 2026-11-27 for the live agent trial (eval_autorig_tasks) and built by nothing else, so the trial's first run is
# its first run: no suite, host test or rule has seen it.
LIVE_HELD_OUT = {
    "athletic_a35_mx": dict(ADULT, height=1.78, head=0.125, shoulder=0.145, hip=0.095, thigh_r=0.05, arm_r=0.034,
                            arm=35.0, stance=0.025, bend=0.015, face="-X"),
}

FACING = {"-Y": 0.0, "+Y": np.pi, "-X": -np.pi / 2, "+X": np.pi / 2}   # turn about Z from facing -Y


def _frame(axis):
    axis = axis / np.linalg.norm(axis)
    helper = np.array([0.0, 0.0, 1.0]) if abs(axis[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
    u = np.cross(axis, helper)
    u /= np.linalg.norm(u)
    return u, np.cross(axis, u)


def tube(a, b, ra, rb, sides=14, rings=8, squash=1.0):
    a, b = np.asarray(a, float), np.asarray(b, float)
    u, v = _frame(b - a)
    angles = np.linspace(0.0, 2 * np.pi, sides, endpoint=False)
    verts, tris = [], []
    for i in range(rings + 1):
        t = i / rings
        c, r = a + t * (b - a), ra + t * (rb - ra)
        for ang in angles:
            verts.append(c + r * np.cos(ang) * u + squash * r * np.sin(ang) * v)
    for i in range(rings):
        for j in range(sides):
            p, q = i * sides + j, i * sides + (j + 1) % sides
            tris += [(p, q, p + sides), (q, q + sides, p + sides)]
    base = len(verts)
    verts += [a, b]
    for j in range(sides):
        tris.append((base, (j + 1) % sides, j))
        top = rings * sides
        tris.append((base + 1, top + j, top + (j + 1) % sides))
    return np.array(verts), np.array(tris)


def ellipsoid(centre, radii, n=20):
    verts, tris = [], []
    for i in range(n + 1):
        th = np.pi * i / n
        for j in range(2 * n):
            ph = np.pi * j / n
            verts.append(np.asarray(centre) + np.asarray(radii) * [np.sin(th) * np.cos(ph), np.sin(th) * np.sin(ph),
                                                                    np.cos(th)])
    for i in range(n):
        for j in range(2 * n):
            p, q = i * 2 * n + j, i * 2 * n + (j + 1) % (2 * n)
            tris += [(p, q, p + 2 * n), (q, q + 2 * n, p + 2 * n)]
    return np.array(verts), np.array(tris)


def box(a, b, across, width, thickness, cells=6):
    """An oriented box from a to b, ``width`` along ``across`` and ``thickness`` square to both."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    axis = (b - a) / np.linalg.norm(b - a)
    w = np.asarray(across, float) - np.dot(across, axis) * axis
    w /= np.linalg.norm(w)
    t = np.cross(axis, w)
    corners = [a + sw * 0.5 * width * w + st * 0.5 * thickness * t for sw in (-1, 1) for st in (-1, 1)]
    verts = [c + f * (b - a) for f in np.linspace(0.0, 1.0, cells + 1) for c in corners]
    tris = []
    for i in range(cells):
        k = 4 * i
        for p, q in ((0, 1), (1, 3), (3, 2), (2, 0)):
            tris += [(k + p, k + q, k + 4 + p), (k + q, k + 4 + q, k + 4 + p)]
    end = 4 * cells
    tris += [(0, 2, 1), (1, 2, 3), (end, end + 1, end + 2), (end + 1, end + 3, end + 2)]
    return np.array(verts), np.array(tris)


def trunk(z0, z1, half_bottom, half_top, depth, sides=32, rings=12):
    """The trunk: elliptical rings from z0 to z1, ``half_bottom`` to ``half_top`` wide across (x) and ``depth`` deep
    (y) from front to middle, closed at both ends."""
    angles = np.linspace(0.0, 2 * np.pi, sides, endpoint=False)
    verts = []
    for i in range(rings + 1):
        f = i / rings
        w, z = half_bottom + f * (half_top - half_bottom), z0 + f * (z1 - z0)
        verts += [(w * np.cos(a), depth * np.sin(a), z) for a in angles]
    tris = []
    for i in range(rings):
        for j in range(sides):
            p, q = i * sides + j, i * sides + (j + 1) % sides
            tris += [(p, q, p + sides), (q, q + sides, p + sides)]
    base = len(verts)
    verts += [(0.0, 0.0, z0), (0.0, 0.0, z1)]
    top = rings * sides
    for j in range(sides):
        tris += [(base, (j + 1) % sides, j), (base + 1, top + j, top + (j + 1) % sides)]
    return np.array(verts), np.array(tris)


def wedge(heel, toe, width, back, front, cells=8):
    """A foot on the floor from heel to toe (both at z = 0), ``width`` across, ``back`` tall at the heel tapering to
    ``front`` at the toe."""
    heel, toe = np.array([heel[0], heel[1], 0.0]), np.array([toe[0], toe[1], 0.0])
    axis = (toe - heel) / np.linalg.norm(toe - heel)
    across = np.cross([0.0, 0.0, 1.0], axis)
    verts = []
    for i in range(cells + 1):
        f = i / cells
        c, h = heel + f * (toe - heel), back + f * (front - back)
        verts += [c + sw * 0.5 * width * across + np.array([0.0, 0.0, z]) for sw in (-1, 1) for z in (0.0, h)]
    tris = []
    for i in range(cells):
        k = 4 * i
        for p, q in ((0, 1), (1, 3), (3, 2), (2, 0)):
            tris += [(k + p, k + q, k + 4 + p), (k + q, k + 4 + q, k + 4 + p)]
    end = 4 * cells
    tris += [(0, 2, 1), (1, 2, 3), (end, end + 1, end + 2), (end + 1, end + 3, end + 2)]
    return np.array(verts), np.array(tris)


def build(shape):
    s = shape
    H = s["height"]
    joints = {}
    hip_z = (s["ankle"] + s["shin"] + s["thigh"]) * H
    neck_base = hip_z + s["torso"] * H
    head_base = neck_base + s["neck"] * H
    top = head_base + s["head"] * H
    parts = []
    joints["HEAD_TOP"] = np.array([0.0, 0.0, top])
    joints["NECK"] = np.array([0.0, 0.0, neck_base])
    joints["HEAD_BASE"] = np.array([0.0, 0.0, head_base])
    head_r = 0.5 * s["head"] * H
    parts.append(ellipsoid([0.0, 0.0, head_base + head_r], [0.75 * head_r, 0.85 * head_r, head_r]))
    parts.append(tube([0, 0, neck_base - 0.02 * H], [0, 0, head_base + 0.3 * head_r], 0.027 * H, 0.027 * H))
    crotch = hip_z - s["crotch"] * H
    joints["GROIN"] = np.array([0.0, 0.0, crotch])
    half_bottom, half_top = (s["hip"] + s["thigh_r"]) * H, (s["shoulder"] + 0.01) * H
    depth = s["trunk_depth"] * H
    parts.append(trunk(crotch, neck_base, half_bottom, half_top, depth))
    for tag, side in (("L", 1), ("R", -1)):
        hip = np.array([side * s["hip"] * H, 0.0, hip_z])
        ankle = np.array([side * (s["hip"] + s["stance"]) * H, 0.0, s["ankle"] * H])
        knee = 0.5 * (hip + ankle) + np.array([0.0, -s["bend"] * H, 0.0])
        knee = hip + (knee - hip) / np.linalg.norm(knee - hip) * s["thigh"] * H
        heel = ankle + np.array([0.0, 0.25 * s["foot"] * H, -ankle[2]])
        toe = heel + np.array([0.0, -s["foot"] * H, 0.0])
        # The foot: a wedge on the floor, as tall as the instep at the heel (1.5 ankle heights) and thin at the toes
        # (0.5); the ball and the toe tip sit half way up it (Rigify's joints inside the foot).
        rise, tip_h = 1.5 * s["ankle"] * H, 0.5 * s["ankle"] * H
        ball = heel + 0.7 * (toe - heel)
        ball[2] = 0.5 * (rise + 0.7 * (tip_h - rise))
        toe[2] = 0.5 * tip_h
        parts.append(tube(hip, knee, s["thigh_r"] * H, 0.8 * s["thigh_r"] * H))
        parts.append(tube(knee, ankle, 0.8 * s["thigh_r"] * H, 0.45 * s["thigh_r"] * H))
        parts.append(wedge(heel, toe, 0.055 * H, rise, tip_h))
        shoulder = np.array([side * s["shoulder"] * H, 0.0, neck_base - 0.035 * H])
        ang = np.radians(s["arm"])
        direction = np.array([side * np.cos(ang), 0.0, -np.sin(ang)])
        elbow = shoulder + s["upper_arm"] * H * direction + np.array([0.0, s["bend"] * H, 0.0])
        wrist = elbow + s["forearm"] * H * direction
        tip = wrist + s["hand"] * H * direction
        r = s["arm_r"] * H
        parts.append(tube(shoulder, elbow, r, 0.9 * r))
        parts.append(tube(elbow, wrist, 0.9 * r, 0.6 * r))
        parts.append(box(wrist, tip, [0, 1, 0], 0.055 * H, 0.022 * H))
        joints.update({"HIP_" + tag: hip, "KNEE_" + tag: knee, "ANKLE_" + tag: ankle, "HEEL_" + tag: heel,
                       "BALL_" + tag: ball, "TOE_" + tag: toe, "SHOULDER_" + tag: shoulder, "ELBOW_" + tag: elbow,
                       "WRIST_" + tag: wrist, "HAND_TIP_" + tag: tip})
    verts, tris, offset = [], [], 0
    for v, t in parts:
        verts.append(v)
        tris.append(t + offset)
        offset += len(v)
    verts, tris = np.concatenate(verts), np.concatenate(tris)
    turn = FACING[s["face"]]
    c, sn = np.cos(turn), np.sin(turn)
    rot = np.array([[c, -sn, 0.0], [sn, c, 0.0], [0.0, 0.0, 1.0]])
    shift = np.array([0.4, -1.2, 0.0])   # Never at the origin: the landmarks must not lean on it.
    return verts @ rot.T + shift, tris, {k: rot @ v + shift for k, v in joints.items()}


# Four-legged bodies for the standing gate, from typical adult proportions (metres): leg length to the belly, the
# trunk's radius, front-to-back and left-to-right leg spacing (centre to centre), leg radius at the top and the hoof
# or paw, neck length and rise (degrees), head radii, tail length. Written before the gate was run on them
# (2026-11-28): a horse, a dog, a deer, a cat, a cow, a giraffe and a bear, so a narrow stance (0.15-0.2 of the height)
# and a body no longer than tall (deer, giraffe) are covered, not only one wide fixture.
QUADRUPEDS = {
    "horse": dict(leg=0.95, body_r=0.32, fb=1.1, across=0.26, leg_r=(0.07, 0.04), neck=0.9, rise=50,
                  head=(0.12, 0.3, 0.12), tail=0.8),
    "dog": dict(leg=0.38, body_r=0.13, fb=0.45, across=0.14, leg_r=(0.035, 0.02), neck=0.2, rise=45,
                head=(0.07, 0.12, 0.07), tail=0.3),
    "deer": dict(leg=0.65, body_r=0.18, fb=0.7, across=0.16, leg_r=(0.04, 0.018), neck=0.55, rise=60,
                 head=(0.06, 0.15, 0.07), tail=0.1),
    "cat": dict(leg=0.17, body_r=0.07, fb=0.28, across=0.07, leg_r=(0.018, 0.012), neck=0.08, rise=40,
                head=(0.045, 0.05, 0.045), tail=0.28),
    "cow": dict(leg=0.7, body_r=0.38, fb=1.25, across=0.4, leg_r=(0.08, 0.05), neck=0.4, rise=20,
                head=(0.15, 0.3, 0.15), tail=0.75),
    "giraffe": dict(leg=1.8, body_r=0.4, fb=1.4, across=0.4, leg_r=(0.08, 0.04), neck=2.0, rise=60,
                    head=(0.1, 0.3, 0.12), tail=1.0),
    "bear": dict(leg=0.5, body_r=0.4, fb=1.0, across=0.44, leg_r=(0.12, 0.1), neck=0.2, rise=20,
                 head=(0.18, 0.25, 0.18), tail=0.05),
}


def build_quadruped(q, face="-Y"):
    """(vertices, triangles) of a four-legged body facing ``face`` (its head toward it), standing on the floor."""
    top = q["leg"] + q["body_r"]
    front, back = np.array([0.0, -0.5 * q["fb"], top]), np.array([0.0, 0.5 * q["fb"], top])
    rise = np.radians(q["rise"])
    neck_end = front + q["neck"] * np.array([0.0, -np.cos(rise), np.sin(rise)])
    droop = np.radians(60.0)
    parts = [tube(front - [0, q["body_r"], 0], back + [0, q["body_r"], 0], q["body_r"], q["body_r"], sides=24),
             tube(front, neck_end, 0.45 * q["body_r"], 0.3 * q["body_r"]),
             ellipsoid(neck_end + [0, -0.5 * q["head"][1], 0], q["head"]),
             tube(back + [0, q["body_r"], 0.5 * q["body_r"]],
                  back + [0, q["body_r"], 0.5 * q["body_r"]] + q["tail"] * np.array([0, np.cos(droop), -np.sin(droop)]),
                  0.12 * q["body_r"], 0.05 * q["body_r"])]
    parts += [tube([x, y, top], [x, y, 0.0], *q["leg_r"], rings=12)
              for x in (-0.5 * q["across"], 0.5 * q["across"]) for y in (-0.5 * q["fb"], 0.5 * q["fb"])]
    out_v, out_t, offset = [], [], 0
    for v, t in parts:
        out_v.append(v)
        out_t.append(t + offset)
        offset += len(v)
    c, s = np.cos(FACING[face]), np.sin(FACING[face])
    rot = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])
    return np.concatenate(out_v) @ rot.T + np.array([0.4, -1.2, 0.0]), np.concatenate(out_t)
