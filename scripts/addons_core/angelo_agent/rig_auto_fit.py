# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rigify's human metarig fitted to a character's landmarks (``rig_auto_landmarks``): every bone's head, tail and
roll axis. numpy only, no Blender; the metarig is read in Blender and passed in as plain data.

Each bone moves with the part of the body it belongs to. A part is mapped from the metarig onto the character by the
similarity (turn, uniform scale, move) that takes two of the metarig's own joints onto the measured ones:

========================  =====================================================================================
torso (spine to spine.003, ``PELVIS`` -> ``NECK``; the metarig's spine curve kept, scaled
pelvis, breasts)
neck (spine.004, .005)    ``NECK`` -> head base
head (spine.006)          head base -> ``HEAD_TOP``
face (the face bone and   the head's mapping, then stretched across and front-to-back so the metarig's ears and
everything under it)      nose tip land on the measured head's sides and front (a stylized head is wider or flatter)
shoulder                  ``NECK`` -> ``SHOULDER``
upper arm, forearm,       joint to joint: ``SHOULDER`` -> ``ELBOW`` -> ``WRIST``; ``HIP`` -> ``KNEE`` -> ``ANKLE`` ->
thigh, shin, foot, toe    ``BALL`` -> ``TOE``
hand, palm, fingers       ``WRIST`` -> ``HAND_TIP`` (the metarig's middle fingertip); a finger whose fingertip
                          marker is set: its knuckle -> that marker (``rig_auto_fingers``)
heel                      the foot's mapping, centred on ``HEEL``
========================  =====================================================================================

``PELVIS`` is not measured: it is the hips' midpoint plus the metarig's own pelvis offset, scaled by height, moved up or
down as far as the ``GROIN`` marker was moved from the groin found (``measures["groin"]``); the head base moves with
the ``CHIN`` marker the same way (``measures["chin"]``), so every marker the person sees drives the fit. Rigify
reads which way an elbow or knee bends from the bend the chain has, so a measured limb straighter than the metarig's
keeps the metarig's bend (``MIN_BEND``), scaled. Roll axes turn with the bone's own turn.
"""

import numpy as np

MIN_BEND = 0.5    # of the metarig's own bend at the elbow and knee, scaled: Rigify needs a bend to know the direction
SIDES = ("L", "R")
REQUIRED = ("HEAD_TOP", "NECK") + tuple("%s_%s" % (j, s) for s in SIDES for j in (
    "HIP", "KNEE", "ANKLE", "BALL", "TOE", "HEEL", "SHOULDER", "ELBOW", "WRIST", "HAND_TIP"))


def _arc(a, b):
    """The rotation matrix turning unit direction a onto b by the shortest arc."""
    a, b = a / np.linalg.norm(a), b / np.linalg.norm(b)
    v, c = np.cross(a, b), float(np.dot(a, b))
    if c < -1.0 + 1e-9:
        axis = np.cross(a, [1.0, 0.0, 0.0])
        if np.linalg.norm(axis) < 1e-6:
            axis = np.cross(a, [0.0, 1.0, 0.0])
        axis /= np.linalg.norm(axis)
        return 2.0 * np.outer(axis, axis) - np.eye(3)
    k = np.array([[0.0, -v[2], v[1]], [v[2], 0.0, -v[0]], [-v[1], v[0], 0.0]])
    return np.eye(3) + k + k @ k / (1.0 + c)


class Map:
    """p -> a1 + stretch @ (scale * R @ (p - a0)); axes turn by ``R`` (then the stretch, renormalized)."""

    def __init__(self, a0, b0, a1, b1, stretch=None):
        self.a0, self.a1 = np.asarray(a0, float), np.asarray(a1, float)
        d0, d1 = np.asarray(b0, float) - self.a0, np.asarray(b1, float) - self.a1
        n0, n1 = np.linalg.norm(d0), np.linalg.norm(d1)
        if n0 < 1e-12 or n1 < 1e-12:
            raise ValueError("a part with no length")
        self.rotation, self.scale = _arc(d0, d1), n1 / n0
        self.stretch = np.eye(3) if stretch is None else np.asarray(stretch, float)

    def point(self, p):
        return self.a1 + self.stretch @ (self.scale * (self.rotation @ (np.asarray(p, float) - self.a0)))

    def axis(self, v):
        w = self.stretch @ (self.rotation @ np.asarray(v, float))
        n = np.linalg.norm(w)
        return w / n if n else w


def _descendants(bones, root):
    children = {}
    for name, bone in bones.items():
        children.setdefault(bone["parent"], []).append(name)
    out, stack = [], [root]
    while stack:
        name = stack.pop()
        out.append(name)
        stack.extend(children.get(name, ()))
    return out


def reference(bones):
    """The metarig's own landmarks, read from its bones (the same names ``rig_auto_landmarks`` measures)."""
    p = {name: (np.asarray(b["head"], float), np.asarray(b["tail"], float)) for name, b in bones.items()}
    ref = {"PELVIS": p["spine"][0], "NECK": p["spine.004"][0], "HEAD_BASE": p["spine.006"][0],
           "HEAD_TOP": p["spine.006"][1]}
    for s in SIDES:
        ref.update({"HIP_" + s: p["thigh." + s][0], "KNEE_" + s: p["shin." + s][0], "ANKLE_" + s: p["foot." + s][0],
                    "BALL_" + s: p["toe." + s][0], "TOE_" + s: p["toe." + s][1],
                    "HEEL_" + s: 0.5 * (p["heel.02." + s][0] + p["heel.02." + s][1]),
                    "SHOULDER_" + s: p["upper_arm." + s][0], "ELBOW_" + s: p["forearm." + s][0],
                    "WRIST_" + s: p["hand." + s][0]})
        hand = [n for n in _descendants(bones, "hand." + s)]
        wrist = ref["WRIST_" + s]
        ref["HAND_TIP_" + s] = max((p[n][1] for n in hand), key=lambda t: float(np.linalg.norm(t - wrist)))
    face = [n for n in _descendants(bones, "face")] if "face" in bones else []
    ends = np.array([e for n in face for e in p[n]]) if face else np.zeros((0, 3))
    ref["head_half_width"] = float(np.abs(ends[:, 0]).max()) if len(ends) else None
    ref["head_front"] = float(ends[:, 1].min()) if len(ends) else None
    ref["face_z_min"] = float(ends[:, 2].min()) if len(ends) else None
    ref["face_z_max"] = float(ends[:, 2].max()) if len(ends) else None
    floor = min(float(min(h[2], t[2])) for h, t in p.values())
    ref["height"] = float(ref["HEAD_TOP"][2]) - floor
    return ref


def _bent(hip, knee, ankle, ref_hip, ref_knee, ref_ankle, scale):
    """The middle joint, moved out along the metarig's own bend direction when the limb is straighter than
    ``MIN_BEND`` of the metarig's bend (scaled)."""
    def offset(a, m, b):
        d = (b - a) / np.linalg.norm(b - a)
        foot = a + np.dot(m - a, d) * d
        return m - foot, foot, d
    ref_off, _, ref_d = offset(ref_hip, ref_knee, ref_ankle)
    off, foot, d = offset(hip, knee, ankle)
    want = MIN_BEND * scale * float(np.linalg.norm(ref_off))
    turned = _arc(ref_d, d) @ ref_off
    turned -= np.dot(turned, d) * d
    n = np.linalg.norm(turned)
    if n < 1e-12 or float(np.dot(off, turned / n)) >= want:
        return knee
    return foot + (off - np.dot(off, turned / n) * turned / n) + want * turned / n


def fit(bones, measured, measures=None):
    """``{bone: (head, tail, z_axis)}`` for every metarig bone, in the landmarks' frame, and a list of notes.

    ``bones``: {name: {"head", "tail", "parent", "z_axis"}} (the metarig's rest bones, armature space, facing -Y);
    ``measured``: the landmark points; ``measures``: the head's sizes from ``rig_auto_landmarks``."""
    measures = measures or {}
    missing = [name for name in REQUIRED if name not in measured]
    if missing:
        raise ValueError("landmarks missing: %s" % ", ".join(missing))
    ref = reference(bones)
    notes = []
    m = {k: np.asarray(v, float) for k, v in measured.items()}
    scale = float(m["HEAD_TOP"][2]) / ref["height"]
    hips_ref = 0.5 * (ref["HIP_L"] + ref["HIP_R"])
    m["PELVIS"] = 0.5 * (m["HIP_L"] + m["HIP_R"]) + scale * (ref["PELVIS"] - hips_ref)
    head_base = np.asarray(measures.get("head_base", ref["HEAD_BASE"] * scale), float)
    # Every marker shown drives the fit (the break-it of 187375ca829, S2): the chin's marker moves the head's base and
    # the groin's the pelvis, as far up or down as each was moved from where it was found ("chin", "groin").
    span = float(m["HEAD_TOP"][2] - m["NECK"][2])
    if "CHIN" in m and "chin" in measures and span > 0:
        z = head_base[2] + float(m["CHIN"][2] - np.asarray(measures["chin"], float)[2])
        head_base = np.array([head_base[0], head_base[1], np.clip(z, m["NECK"][2] + 0.1 * span,
                                                                   m["HEAD_TOP"][2] - 0.3 * span)])
    if "GROIN" in m and "groin" in measures:
        z = m["PELVIS"][2] + float(m["GROIN"][2] - np.asarray(measures["groin"], float)[2])
        m["PELVIS"] = np.array([m["PELVIS"][0], m["PELVIS"][1], min(z, float(m["NECK"][2]) - 0.1 * span)])
    for s in SIDES:
        m["KNEE_" + s] = _bent(m["HIP_" + s], m["KNEE_" + s], m["ANKLE_" + s], ref["HIP_" + s], ref["KNEE_" + s],
                               ref["ANKLE_" + s], scale)
        m["ELBOW_" + s] = _bent(m["SHOULDER_" + s], m["ELBOW_" + s], m["WRIST_" + s], ref["SHOULDER_" + s],
                                ref["ELBOW_" + s], ref["WRIST_" + s], scale)
    maps = {"torso": Map(ref["PELVIS"], ref["NECK"], m["PELVIS"], m["NECK"]),
            "neck": Map(ref["NECK"], ref["HEAD_BASE"], m["NECK"], head_base),
            "head": Map(ref["HEAD_BASE"], ref["HEAD_TOP"], head_base, m["HEAD_TOP"])}
    stretch = np.eye(3)
    head_map = maps["head"]
    if ref["face_z_min"] is not None and "CHIN" in m and "chin" in measures and span > 0:
        # Seat Rigify's face cage cleanly inside [chin_z .. head_top_z] so jaw/chin bones never hang into the neck.
        chin_z = max(float(m["CHIN"][2]), float(m["NECK"][2]) + 0.08 * span)
        top_z = float(m["HEAD_TOP"][2]) - 0.015 * max(float(m["HEAD_TOP"][2]) - chin_z, 1e-6)
        if top_z > chin_z + 1e-4:
            ref_bot = np.array([0.0, ref["HEAD_BASE"][1], ref["face_z_min"]])
            ref_top = np.array([0.0, ref["HEAD_BASE"][1], ref["face_z_max"]])
            tgt_bot = np.array([head_base[0], head_base[1], chin_z])
            # The line from the upper neck to the crown is not the gaze axis.
            # Keep the facial cage upright in the fitted body's frame so a
            # sloped neck does not engage Rigify's eyelid follow at rest.
            tgt_top = np.array([head_base[0], head_base[1], top_z])
            face_base_map = Map(ref_bot, ref_top, tgt_bot, tgt_top)
            if ref["head_half_width"] and "head_half_width" in measures:
                stretch[0, 0] = min(0.90 * measures["head_half_width"] / (face_base_map.scale * ref["head_half_width"]),
                                    1.35)
            if ref["head_front"] is not None and "head_front" in measures:
                depth_ref = face_base_map.scale * (ref["HEAD_BASE"][1] - ref["head_front"])
                depth = head_base[1] - measures["head_front"]
                if depth_ref > 1e-9 and depth > 1e-9:
                    stretch[1, 1] = min(0.92 * depth / depth_ref, 1.35)
            maps["face"] = Map(ref_bot, ref_top, tgt_bot, tgt_top, stretch)
        else:
            maps["face"] = head_map
    else:
        if ref["head_half_width"] and "head_half_width" in measures:
            stretch[0, 0] = measures["head_half_width"] / (head_map.scale * ref["head_half_width"])
        if ref["head_front"] is not None and "head_front" in measures:
            depth_ref = head_map.scale * (ref["HEAD_BASE"][1] - ref["head_front"])
            depth = head_base[1] - measures["head_front"]
            if depth_ref > 1e-9 and depth > 1e-9:
                stretch[1, 1] = depth / depth_ref
        maps["face"] = Map(ref["HEAD_BASE"], ref["HEAD_TOP"], head_base, m["HEAD_TOP"], stretch)
    part = {}
    for name in ("spine", "spine.001", "spine.002", "spine.003", "pelvis.L", "pelvis.R", "breast.L", "breast.R"):
        part[name] = "torso"
    part.update({"spine.004": "neck", "spine.005": "neck", "spine.006": "head"})
    if "face" in bones:
        for name in _descendants(bones, "face"):
            part[name] = "face"
    chains = {}
    for s in SIDES:
        maps["shoulder." + s] = Map(ref["NECK"], ref["SHOULDER_" + s], m["NECK"], m["SHOULDER_" + s])
        part["shoulder." + s] = "shoulder." + s
        for bone, a, b in (("upper_arm", "SHOULDER_", "ELBOW_"), ("forearm", "ELBOW_", "WRIST_"),
                           ("thigh", "HIP_", "KNEE_"), ("shin", "KNEE_", "ANKLE_"), ("foot", "ANKLE_", "BALL_"),
                           ("toe", "BALL_", "TOE_")):
            name = "%s.%s" % (bone, s)
            maps[name] = Map(ref[a + s], ref[b + s], m[a + s], m[b + s])
            part[name] = name
            chains[name] = (m[a + s], m[b + s])
        maps["hand." + s] = Map(ref["WRIST_" + s], ref["HAND_TIP_" + s], m["WRIST_" + s], m["HAND_TIP_" + s])
        for name in _descendants(bones, "hand." + s):
            part[name] = "hand." + s
        foot = maps["foot." + s]
        shift = m["HEEL_" + s] - foot.point(ref["HEEL_" + s])
        maps["heel." + s] = Map(ref["ANKLE_" + s], ref["BALL_" + s], m["ANKLE_" + s] + shift, m["BALL_" + s] + shift)
        part["heel.02." + s] = "heel." + s
    from . import rig_auto_fingers
    rig_auto_fingers.fit(bones, maps, part, m)   # A finger with a set fingertip turns onto it, from its knuckle.
    body = Map(hips_ref, ref["NECK"], m["PELVIS"] - scale * (ref["PELVIS"] - hips_ref), m["NECK"])
    out = {}
    for name, bone in bones.items():
        key = part.get(name)
        if key is None:
            notes.append("%s moved with the whole body (no part claims it)" % name)
            mapping = body
        else:
            mapping = maps[key]
        if name in chains:
            head, tail = chains[name]
        else:
            head, tail = mapping.point(bone["head"]), mapping.point(bone["tail"])
        out[name] = (head, tail, mapping.axis(bone["z_axis"]))
    _seat_hands(bones, out, m, measures)
    # Connected children start where their parent ends (Rigify chains are connected).
    for name, bone in bones.items():
        parent = bone["parent"]
        if bone.get("connect") and parent in out:
            head, tail, axis = out[name]
            out[name] = (out[parent][1], tail, axis)
    return out, notes


def _chain_ratios(bones, names):
    lens = [float(np.linalg.norm(np.asarray(bones[n]["tail"], float) - np.asarray(bones[n]["head"], float)))
            for n in names]
    total = sum(lens)
    return [l / total for l in lens] if total > 1e-9 else [1.0 / len(names)] * len(names)


def _seat_hands(bones, out, m, measures):
    """Seat palm, knuckles, and finger phalanges onto the measured mesh palm plane / separated 5-finger shafts
    so curved Rigify metarig knuckles never float above flat hands (even when fingertip markers are set)."""
    from . import rig_auto_fingers as F
    palm_digits = (("INDEX", "palm.01"), ("MIDDLE", "palm.02"), ("RING", "palm.03"), ("PINKY", "palm.04"))
    for s in SIDES:
        hf = measures.get("hand_fit_" + s)
        if not hf or ("hand." + s) not in out:
            continue
        wrist, hand_tip = m["WRIST_" + s], m["HAND_TIP_" + s]
        vec = hand_tip - wrist
        length = float(np.linalg.norm(vec))
        if length < 1e-6:
            continue
        along = vec / length
        if "wrist" in hf:
            from .rig_auto_digits import fit_to_markers
            hf = fit_to_markers(hf, wrist, hand_tip)
        across = np.asarray(hf["across"], float)
        dorsal = np.asarray(hf["dorsal"], float)
        arch = float(hf["arch"])
        f_det = hf.get("fingers")
        if f_det:
            palm_z = -dorsal   # Rigify fingers & palms curl toward +Z = palm normal (-dorsal).
            hand_z = -across   # Rigify hand.L/R +Z points toward thumb side (-across).
            mid_k = f_det["MIDDLE"][0] if "MIDDLE" in f_det else wrist + 0.48 * length * along
            out["hand." + s] = (wrist, wrist + 0.45 * (mid_k - wrist), hand_z)
            for digit, palm_base in palm_digits:
                if digit not in f_det:
                    continue
                k_pt, t_det = np.asarray(f_det[digit][0], float), np.asarray(f_det[digit][1], float)
                tip_key = ("HAND_TIP_" + s) if digit == "MIDDLE" else ("%s_TIP_%s" % (digit, s))
                t_pt = np.asarray(m[tip_key], float) if (digit != "MIDDLE" and tip_key in m) else t_det
                if digit == "MIDDLE" and np.linalg.norm(hand_tip - t_det) > 0.015 * length:
                    # Respect explicitly moved HAND_TIP marker.
                    t_pt = hand_tip
                palm_name = "%s.%s" % (palm_base, s)
                if palm_name in out:
                    out[palm_name] = (wrist + 0.30 * (k_pt - wrist), k_pt, palm_z)
                chain = ["%s.%02d.%s" % (F.CHAINS[digit], k, s) for k in (1, 2, 3)]
                if all(c in out for c in chain):
                    ratios = _chain_ratios(bones, chain)
                    flen = float(np.linalg.norm(t_pt - k_pt))
                    # Subtle 0.4% dorsal arch keeps bones dead-center while deterministically orienting
                    # Rigify super_finger's automatic +X curl axis palmward (-dorsal).
                    bend = (0.0, 0.005 * flen, 0.003 * flen, 0.0)
                    pts = [k_pt]
                    acc = 0.0
                    for idx_r, r in enumerate(ratios, 1):
                        acc += r
                        pts.append(k_pt + acc * (t_pt - k_pt) + bend[idx_r] * dorsal)
                    for c, a, b in zip(chain, pts, pts[1:]):
                        out[c] = (a, b, palm_z)
            if "THUMB" in f_det:
                t_base, t_det = np.asarray(f_det["THUMB"][0], float), np.asarray(f_det["THUMB"][1], float)
                t_key = "THUMB_TIP_" + s
                t_tip = np.asarray(m[t_key], float) if t_key in m else t_det
                chain = ["thumb.%02d.%s" % (k, s) for k in (1, 2, 3)]
                if all(c in out for c in chain):
                    ratios = _chain_ratios(bones, chain)
                    tz = 0.75 * across - 0.55 * dorsal
                    tz /= max(float(np.linalg.norm(tz)), 1e-12)
                    tlen = float(np.linalg.norm(t_tip - t_base))
                    bend = (0.0, 0.005 * tlen, 0.003 * tlen, 0.0)
                    pts = [t_base]
                    acc = 0.0
                    for idx_r, r in enumerate(ratios, 1):
                        acc += r
                        pts.append(t_base + acc * (t_tip - t_base) - bend[idx_r] * tz)
                    for c, a, b in zip(chain, pts, pts[1:]):
                        out[c] = (a, b, tz)
        else:
            # Mitten/box hand without separated fingers: smoothly remove excess metarig dorsal arch with sin(pi*t)
            # per-chain so knuckles seat inside the hand mesh while wrist (t=0) and EVERY fingertip (t=1) stay exact.
            knuckle_names = ["%s.01.%s" % (F.CHAINS[d], s) for d in ("INDEX", "MIDDLE", "RING", "PINKY")
                             if ("%s.01.%s" % (F.CHAINS[d], s)) in out]
            if not knuckle_names:
                continue
            ref_arch = float(np.median([float((out[n][0] - wrist) @ dorsal) for n in knuckle_names]))
            delta = arch - ref_arch
            if abs(delta) < 1e-4:
                continue
            # Per-finger tip projection along the hand axis so each chain's own tip hits t = 1 (zero shift).
            chain_len = {}
            for d, base in F.CHAINS.items():
                if d == "THUMB":
                    continue
                tip_bone = "%s.03.%s" % (base, s)
                if tip_bone in out:
                    cl = max(float((out[tip_bone][1] - wrist) @ along), 1e-6)
                    for k in (1, 2, 3):
                        chain_len["%s.%02d.%s" % (base, k, s)] = cl
            for d, pb in palm_digits:
                pn = "%s.%s" % (pb, s)
                fn = "%s.01.%s" % (F.CHAINS[d], s)
                if pn in out and fn in chain_len:
                    chain_len[pn] = chain_len[fn]

            def _shift(pt, span):
                t = float(np.clip((pt - wrist) @ along / span, 0.0, 1.0))
                return pt + np.sin(np.pi * t) * delta * dorsal

            for name in _descendants(bones, "hand." + s):
                if name in out and not name.startswith("thumb."):
                    span = chain_len.get(name, length)
                    h_pt, t_pt, ax = out[name]
                    out[name] = (_shift(h_pt, span), _shift(t_pt, span), ax)
