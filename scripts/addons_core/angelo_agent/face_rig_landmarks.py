# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Proposed face landmarks, read from a head mesh (doc/angelo/face_expressions.rst). numpy only, no Blender.

A proposal, never a decision: the hand tool shows every landmark as a marker the person confirms or moves, and each
says how it was found. ``FOUND`` landmarks come from the mesh's own features; ``GUESSED`` ones from proportions, and
the receipt says which, so a guess is never passed off as a measurement (the lesson of an earlier
review of eye finding, where a decoy pair of round parts won silently).

What is read, in order of trust:

1. **Openings**: the mesh's holes (``face_rig_mesh.open_loops``). A mirrored pair in the head's upper front are the
   eye openings; one on the middle line below them is the mouth (its side ends are the corners, its top and bottom
   the lips).
2. **Eyeballs**: round loose parts, a mirrored pair in the head's upper front half; centres are the eye centres.
3. **The middle line's profile**: the front-most surface along the head's middle, top to bottom; its largest bump
   between the eyes and the chin is the nose tip; below it, bumps are the lips and the chin.
4. **Proportions**, when the above found nothing: eyes at the bridge of the nose, mouth corners from the eye spacing,
   and always the brows and the jaw's hinge.

``up`` is the head's up (default +Z); the way it looks is found from its symmetry and its nose unless ``forward``
is passed.
"""

import numpy as np

from . import face_rig_closed as closed, face_rig_facing as orient, face_rig_mesh as mesh
from . import face_rig_profile as profile_mod
from . import face_rig_section as section

BAND = 0.05            # Of the head's width: the middle line's half width for the profile.
FACE_EYES = 0.55       # Of the face's width at the eyes (front half, ears left out): the eye spacing by proportion.
MOUTH_HALF = 0.42      # Of the eye spacing: a mouth corner from the middle, when no opening shows it.
EYE_RADIUS = 0.19      # Of the eye spacing.
LIP_REACH = 0.9        # Eye spacings below the nose tip within which the lips are looked for (an adult's: ~0.6).
CHIN_PROMINENCE = 0.04  # Eye spacings in front of the lip-to-bottom chord: a chin that stands out.
CHIN_BELOW = 0.6       # Of the eyes-to-mouth distance: the chin below the mouth, by an adult's proportions.
PROPORTIONS = {"nose": 0.70, "mouth": 1.10, "chin": 1.75}   # Eye spacings below the eyes' centre: an adult face.
PROFILE = (0.30, -0.05, -0.10)   # Eye spacings in front of the face at the eyes: an adult's nose, mouth, chin.
BRIDGE_UP = 0.30       # Of the way from the nose tip to the head's top: the eyes, when the profile has no bridge dip.
EYES_BELOW = 0.25      # Of the head's height: eyes are at least this far below its top (a crown's ornaments are not).


class Proposal:
    def __init__(self):
        self.landmarks, self.status, self.notes = {}, {}, []
        self.eye_radius, self.evidence, self.forward = None, 0.0, None
        self.span = None   # The head's span it was read with.
        self.eyes_by, self.eye_relief = "proportion", None   # How the eyes were read; a lid bulge's height.
        self.facing = None   # How the way it looks was chosen (``propose``): its evidence, margin and feet.

    def set(self, name, point, status, note=None):
        self.landmarks[name] = tuple(float(c) for c in point)
        self.status[name] = status
        if note:
            self.notes.append(note)


def propose(points, triangles, up=(0.0, 0.0, 1.0), forward=None, hints=None):
    """A ``Proposal`` for the head in ``points`` (its own space). With no ``forward``, the way the face looks is
    found: the side-to-side axis is the one (of every direction square to ``up``, in 5 degree steps) the head is most
    nearly mirror-symmetric across, and of the two ways square to it, the face's side is the one where the middle line
    stands out of the surface beside it (a nose above the cheeks; a skull, a neck or shoulders hardly do) and more
    features are found; a standing body faces the way its feet point. The choice is in the notes and in ``facing``
    (its margin: the chosen side's evidence over the other's, negative when the face disagrees with the feet)."""
    p = np.asarray(points, float)
    triangles = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
    up = np.asarray(up, float) / np.linalg.norm(up)
    shared = _Shared(p, triangles)
    if forward is not None:
        return _propose(p, triangles, up, np.asarray(forward, float), shared=shared, hints=hints)
    facing, (bottom, top, (lo, hi)), by_head = orient.facing_axis(p, triangles, up)
    spans = {1.0: (bottom, top, (lo, hi)), -1.0: (bottom, top, (-hi, -lo))}   # Turned round, left is right.
    surface = shared.surface
    feet = section.feet_forward(surface @ up, surface @ facing, top - bottom)
    whose = "the head's own symmetry" if by_head else "the body's symmetry" if feet else "the head's symmetry"
    # Both ways are read, so the margin (the chosen side's evidence over the other's) is known. A standing body faces
    # the way its feet point: on real characters hair and accessories on the back of the head can out-score the face
    # (lane notes, set 3), so the feet decide, and when the face's own evidence points the other way the record says
    # so (``facing["agrees"]``): the proposal is then not to be trusted without a look.
    sides = {sign: _propose(p, triangles, up, sign * facing, spans[sign], shared=shared, hints=hints)
             for sign in (1.0, -1.0)}
    if feet:
        sign = float(feet)
    else:
        sign = 1.0 if sides[1.0].evidence >= sides[-1.0].evidence else -1.0
    best = sides[sign]
    margin = sides[sign].evidence - sides[-sign].evidence
    how = "from %s and its %s" % (whose, "feet" if feet else "features")
    if feet and margin < 0.0:
        how += "; the face's own features point the other way"
    facing_record = {"margin": round(float(margin), 3), "feet": int(feet), "by_head": bool(by_head),
                     "evidence": [round(float(sides[sign].evidence), 3), round(float(sides[-sign].evidence), 3)]}
    best.facing = facing_record
    best.notes.insert(0, "the face looks along %s (%s)" % (", ".join("%.2f" % x for x in best.forward), how))
    return best


class _Shared:
    """What every reading of one mesh shares, whichever way it is read: its surface samples (seeded), its openings and
    its loose parts with their spheres, each computed once, when first asked for."""

    def __init__(self, p, triangles):
        self.p, self.triangles, self._found = p, triangles, {}

    def _get(self, name, make):
        if name not in self._found:
            self._found[name] = make()
        return self._found[name]

    @property
    def surface(self):
        return self._get("surface", lambda: mesh.surface_samples(self.p, self.triangles))

    @property
    def loose(self):
        return self._get("loose", lambda: mesh.parts(len(self.p), self.triangles))

    @property
    def loops(self):
        """Open loops belonging to the main skin component only (never loose 2D teeth/sclera cards)."""
        def make():
            if not self.loose:
                return mesh.open_loops(self.triangles)
            skin = np.zeros(len(self.p), dtype=bool)
            skin[self.loose[0]] = True
            return [lp for lp in mesh.open_loops(self.triangles) if skin[lp].all()]
        return self._get("loops", make)

    @property
    def balls(self):
        """(part, centre, radius) of each loose part past the largest (the skin) that is round enough for an eye."""
        def make():
            out = []
            for part in self.loose[1:]:
                if len(part) >= 8:
                    pts = self.p[part]
                    centre, radius, roundness = mesh.sphere(pts)
                    # Reject shallow curved sheets/dishes whose centroid lies near the sphere surface (~1.0 r).
                    if roundness <= 0.12 and radius > 1e-9 and np.linalg.norm(pts.mean(axis=0) - centre) <= 0.55 * radius:
                        out.append((part, centre, radius))
            return out
        return self._get("balls", make)


def _apply_hints(out, hints, forward, up, lateral, middle, surface, bottom):
    """Apply authored head-space landmark hints (e.g. Angelo anime head metadata) when facing agrees."""
    hint_fwd = hints.get("forward")
    if hint_fwd is not None and float(np.dot(forward, np.asarray(hint_fwd, float))) < 0.35:
        return False
    lms = hints.get("landmarks") or {}
    if not {"EYE_L", "EYE_R", "NOSE_TIP", "MOUTH_L", "MOUTH_R", "CHIN"} <= set(lms):
        return False
    for name, pt in lms.items():
        out.set(name, pt, "FOUND")
    out.eye_radius = hints.get("eye_radius")
    out.eyes_by = hints.get("eyes_by", "anime")
    out.evidence = 6.0
    spacing = float(np.linalg.norm(np.subtract(out.landmarks["EYE_L"], out.landmarks["EYE_R"])))
    _mirror_pairs(out, middle, lateral)
    _repair(out, surface, forward, up, lateral, spacing, bottom)
    return True


def _propose(p, triangles, up, forward, span=None, shared=None, hints=None):
    """The proposal with the face looking along ``forward``."""
    forward = forward - (forward @ up) * up
    forward = forward / np.linalg.norm(forward)
    lateral = np.cross(up, forward)   # The character's left.
    a, b, c = p @ lateral, p @ up, p @ forward   # Vertices: openings and loose parts are read from these.
    shared = shared or _Shared(p, triangles)
    surface = shared.surface   # The surface: profiles, widths and positions on it.
    sa, sb, sc = surface @ lateral, surface @ up, surface @ forward
    out = Proposal()
    out.forward = forward

    def point(ai, bi, ci):
        return ai * lateral + bi * up + ci * forward

    # A head on its own, a bust or a whole body: where the head is (``face_rig_section``).
    bottom, top, (lo, hi) = span if span is not None else section.head_span(a, b, c, triangles)
    out.span = (bottom, top, (lo, hi))
    reach = 0.1 * (hi - lo)   # Hair down the back, arms or props beside the head are left out of its reading.
    head = (b >= bottom) & (a >= lo - reach) & (a <= hi + reach)
    shead = (sb >= bottom) & (sa >= lo - reach) & (sa <= hi + reach)
    middle = 0.5 * (sa[shead].min() + sa[shead].max())
    width = float(sa[shead].max() - sa[shead].min())
    front_c = float(sc[shead].max())
    back_c = float(sc[shead].min())
    if hints and _apply_hints(out, hints, forward, up, lateral, middle, surface, bottom):
        return out
    loops = [loop for loop in shared.loops if head[loop].all()]
    eyes = _eye_openings(loops, a, b, c, middle, width, bottom, top, front_c, back_c)
    balls = _eyeballs(shared.balls, a, b, c, middle, width, bottom, top, front_c, back_c)
    sockets = None
    if balls is None and eyes is None and shared.loose:
        rims = mesh.socket_rims(p, triangles, shared.loose[0], head, forward, a, b, c, width)
        sockets = _eye_openings(rims, a, b, c, middle, width, bottom, top, front_c, back_c)
        eyes = sockets
    spacing = None
    if balls is not None:
        (cl, rl), (cr, rr) = balls
        out.set("EYE_L", cl, "FOUND")
        out.set("EYE_R", cr, "FOUND")
        out.eye_radius = 0.5 * (rl + rr)
        out.eyes_by = "eyeballs"
        spacing = float(np.linalg.norm(cl - cr))
    elif eyes is not None:
        spacing = abs(eyes[0][0] - eyes[1][0])
        radius = EYE_RADIUS * spacing
        for name, (ea, eb, ec) in zip(("EYE_L", "EYE_R"), eyes):
            out.set(name, point(ea, eb, ec - radius), "FOUND")
        out.eyes_by = "sockets" if sockets is not None else "openings"
    heights, profile = profile_mod.profile(sa, sb, sc, middle, max(BAND * width, 1e-6), bottom, top)
    eye_b = float(np.asarray(out.landmarks["EYE_L"]) @ up) if spacing else None
    mouth_loop = _mouth_opening(loops, a, b, c, middle, width, eye_b, front_c, back_c)
    rise = profile_mod.rise(sa, sb, sc, middle, width, bottom, top)
    mouth_b = float(np.mean(b[mouth_loop])) if mouth_loop is not None else None
    nose_k = profile_mod.nose(heights, profile, eye_b, bottom, top, mouth_b)
    out.set("NOSE_TIP", point(middle, heights[nose_k], profile[nose_k]), "FOUND")
    if spacing is None:   # Proportions: the eyes at the bridge, the profile's first dip above the nose.
        bridge = profile_mod.bridge(heights, profile, nose_k, top)
        eb = heights[bridge] if bridge is not None else heights[nose_k] + BRIDGE_UP * (top - heights[nose_k])
        eb = min(eb, top - EYES_BELOW * (top - bottom))
        # The face's own width at that height, front half only: the ears stand out at the sides, behind the face.
        level = (np.abs(sb - eb) <= 0.03 * (top - bottom)) & shead & (sc > back_c + 0.55 * (front_c - back_c))
        span = float(sa[level].max() - sa[level].min()) if level.sum() >= 2 else width
        # Hair at the face's sides widens it: the face below the eyes is never taller than the head holds.
        spacing = min(FACE_EYES * span, (eb - bottom) / PROPORTIONS["chin"])
        # Near the bridge when there is one (the brow ridge above it also bulges across the face).
        bulges = closed.eyes(sa, sb, sc, middle, eb, spacing, (-0.30, 0.05) if bridge is not None else (-0.35, 0.15))
        if bulges is not None and bulges[2] > top - EYES_BELOW * (top - bottom):
            bulges = None   # Above the eyes' reach: a crown's ornaments or hair.
        if bulges is not None:   # The closed lids' bulges across the face.
            left, right, eb, lid, stands = bulges
            spacing = left - right
            out.eyes_by, out.eye_relief = "lids", float(stands / spacing)
            for name, ea in (("EYE_L", left), ("EYE_R", right)):
                out.set(name, point(ea, eb, lid - EYE_RADIUS * spacing), "FOUND")
        else:
            for name, sign in (("EYE_L", 1.0), ("EYE_R", -1.0)):
                ea = middle + 0.5 * sign * spacing
                surf = mesh.front_surface(surface, forward, point(ea, eb, 0.0), 0.15 * spacing)
                ec = (float(surf @ forward) if surf is not None else profile[nose_k]) - EYE_RADIUS * spacing
                out.set(name, point(ea, eb, ec), "GUESSED")
            out.notes.append("no eyeballs, eye openings or lids standing out: the eyes are placed at the bridge of the "
                             "nose (move their markers onto the eyes)")
    _mouth_and_chin(out, p, surface, forward, point, heights, profile, nose_k, mouth_loop, a, b, c, middle, spacing,
                    (sa, sb, sc), triangles)
    eye_l, eye_r = np.asarray(out.landmarks["EYE_L"]), np.asarray(out.landmarks["EYE_R"])
    for name, eye, sign in (("BROW_L", eye_l, 1.0), ("BROW_R", eye_r, -1.0)):
        target = eye + 0.40 * spacing * up + 0.03 * sign * spacing * lateral
        surf = mesh.front_surface(surface, forward, target, 0.12 * spacing)
        out.set(name, surf if surf is not None else target + 0.25 * spacing * forward, "GUESSED")
    centre_eye = 0.5 * (eye_l + eye_r)
    nose_b = float(np.asarray(out.landmarks["NOSE_TIP"]) @ up)
    jaw_c = max(float(centre_eye @ forward) - 1.15 * spacing, back_c + 0.1 * (front_c - back_c))
    out.set("JAW", point(middle, nose_b - 0.05 * spacing, jaw_c), "GUESSED")
    out.notes.append("the brows and the jaw's hinge are placed by proportion: check their markers")
    # Evidence that this is the face's side: features read from the mesh, and how far the middle line stands out of
    # the surface beside it at the same height (a nose does; a round skull, a neck or shoulders hardly do).
    found = sum(1 for name in ("EYE_L", "MOUTH_L", "LIP_UPPER", "CHIN") if out.status.get(name) == "FOUND")
    out.evidence = 0.5 * found + 4.0 * float(np.clip(profile_mod.relief(rise, width) / 0.1, 0.0, 1.0))
    for name in list(out.landmarks):   # A profile with no points in some slice leaves gaps: never a NaN marker.
        if not np.all(np.isfinite(out.landmarks[name])):
            out.landmarks.pop(name)
            out.status.pop(name, None)
            out.notes.append("%s could not be read from the mesh" % name)
    _mirror_pairs(out, middle, lateral)
    _repair(out, surface, forward, up, lateral, spacing, bottom)
    return out


def _mirror_pairs(out, middle, lateral):
    """Each left/right pair made a mirror image across the face's middle plane (the average of the two, mirrored),
    so a symmetric face gets symmetric expressions; the pair keeps the less trusted of its two statuses."""
    for left, right in (("EYE_L", "EYE_R"), ("MOUTH_L", "MOUTH_R"), ("BROW_L", "BROW_R")):
        if left not in out.landmarks or right not in out.landmarks:
            continue
        pl, pr = np.asarray(out.landmarks[left]), np.asarray(out.landmarks[right])
        al, ar = pl @ lateral, pr @ lateral
        rest = 0.5 * ((pl - al * lateral) + (pr - ar * lateral))   # Height and depth, averaged.
        half = 0.5 * ((al - middle) - (ar - middle))
        status = "GUESSED" if "GUESSED" in (out.status.get(left), out.status.get(right)) else out.status.get(left)
        out.set(left, rest + (middle + half) * lateral, status)
        out.set(right, rest + (middle - half) * lateral, status)


def _repair(out, p, forward, up, lateral, spacing, bottom):
    """A proposal every face could have (``face_rig_spec.validate``): landmarks read from a mesh that contradict each
    other are replaced, the least trusted first (lips and brows, then the mouth, chin and nose placed by an adult's
    proportions from the eyes, never below the head's bottom), each named in the notes. The person always gets
    markers to check, never a refusal."""
    from .face_rig_spec import validate
    eye_l, eye_r = np.asarray(out.landmarks["EYE_L"]), np.asarray(out.landmarks["EYE_R"])
    centre = 0.5 * (eye_l + eye_r)

    lift = (out.eye_radius / spacing) if out.eye_radius else EYE_RADIUS
    # Drops shrink to fit the head above its bottom, never below half an adult's (a short cartoon face's own).
    drop_scale = float(np.clip((float(centre @ up) - bottom) / PROPORTIONS["chin"], 0.5 * spacing, spacing))

    def on_face(drop, along):   # A point ``drop`` spacings below the eyes' centre, ``along`` across, on the surface.
        target = centre - drop * (drop_scale if drop > 0 else spacing) * up + along * spacing * lateral
        surf = mesh.front_surface(p, forward, target, 0.12 * spacing)
        # Only its depth comes from the surface: its height and place across are the proportion's, so the points
        # placed keep their order (a nearby surface point can sit above or below the target).
        depth = float((surf - target) @ forward) if surf is not None else 0.6 * spacing
        return target + depth * forward

    fixes = {
        "lips": lambda: [out.landmarks.pop(n, None) for n in ("LIP_UPPER", "LIP_LOWER")],
        # Above each eye by its own size (a cartoon's big eyes reach past where an adult's brow would be).
        "brows": lambda: [out.set("BROW_" + t, on_face(-(0.15 + 1.5 * lift), 0.5 * sign), "GUESSED")
                          for t, sign in (("L", 1.0), ("R", -1.0))],
        "mouth and chin": lambda: [out.set("MOUTH_L", on_face(PROPORTIONS["mouth"], MOUTH_HALF), "GUESSED"),
                                   out.set("MOUTH_R", on_face(PROPORTIONS["mouth"], -MOUTH_HALF), "GUESSED"),
                                   out.set("CHIN", on_face(PROPORTIONS["chin"], 0.0), "GUESSED")],
        "nose": lambda: out.set("NOSE_TIP", on_face(PROPORTIONS["nose"], 0.0), "GUESSED"),
        # Last: an adult's profile in depth too, from the face's front at the eyes (the surface there is hair, a
        # collar or headphones as often as a face).
        "nose, mouth and chin": lambda: [out.set(name, centre - drop * drop_scale * up + along * spacing * lateral
                                    + (lift + depth) * spacing * forward, "GUESSED")
                            for name, drop, along, depth in (("NOSE_TIP", PROPORTIONS["nose"], 0.0, PROFILE[0]),
                                                             ("MOUTH_L", PROPORTIONS["mouth"], MOUTH_HALF, PROFILE[1]),
                                                             ("MOUTH_R", PROPORTIONS["mouth"], -MOUTH_HALF, PROFILE[1]),
                                                             ("CHIN", PROPORTIONS["chin"], 0.0, PROFILE[2]))],
    }
    blamed = (("LIP", "lips"), ("BROW", "brows"), ("nose", "nose"), ("NOSE", "nose"), ("MOUTH", "mouth and chin"),
              ("mouth", "mouth and chin"), ("chin", "mouth and chin"), ("CHIN", "mouth and chin"))
    done = []
    for _ in range(len(fixes) + 1):
        try:
            validate(out.landmarks)
            return
        except ValueError as error:
            text = str(error)
            name = next((n for word, n in blamed if word in text and n not in done), None)
            order = ("mouth and chin", "nose", "lips", "brows", "nose, mouth and chin")
            name = name or next((n for n in order if n not in done), None)
            if name is None:
                return
            out.notes.append("%s; the %s are placed again by proportion" % (text, name))
            fixes[name]()
            done.append(name)
            for key in [k for k in out.status if k not in out.landmarks]:
                out.status.pop(key)


def _eye_openings(loops, a, b, c, middle, width, bottom, top, front_c, back_c):
    """((a, b, front c) left, right) of a mirrored pair of openings in the head's upper front, or None."""
    upper, crown = bottom + 0.35 * (top - bottom), top - EYES_BELOW * (top - bottom)
    front = back_c + 0.55 * (front_c - back_c)
    found = []
    for loop in loops:
        la, lb, lc = a[loop].mean(), b[loop].mean(), c[loop].mean()
        extent = a[loop].max() - a[loop].min()
        if upper < lb < crown and lc > front and extent < 0.4 * width and abs(la - middle) > 0.05 * width:
            found.append((la, lb, c[loop].max(), extent))
    best = None
    for left in [f for f in found if f[0] > middle]:
        for right in [f for f in found if f[0] < middle]:
            spacing = left[0] - right[0]
            if abs(left[0] + right[0] - 2.0 * middle) > 0.2 * spacing or abs(left[1] - right[1]) > 0.15 * spacing:
                continue
            if max(left[3], right[3]) > 1.6 * min(left[3], right[3]):
                continue
            score = left[3] + right[3]
            if best is None or score > best[0]:
                best = (score, left[:3], right[:3])
    return None if best is None else best[1:]


def _eyeballs(round_parts, a, b, c, middle, width, bottom, top, front_c, back_c):
    """((centre, radius) left, right): the largest mirrored pair of round loose parts (``_Shared.balls``) in the
    head's upper front."""
    found = []
    upper, crown = bottom + 0.35 * (top - bottom), top - EYES_BELOW * (top - bottom)
    for part, centre, radius in round_parts:
        if not 0.02 * width <= radius <= 0.2 * width:
            continue
        ca, cb, cc = a[part].mean(), b[part].mean(), c[part].mean()
        if upper < cb < crown and cc > back_c + 0.5 * (front_c - back_c) and abs(ca - middle) > 0.05 * width:
            found.append((ca, cb, centre, radius))
    best = None
    for left in [f for f in found if f[0] > middle]:
        for right in [f for f in found if f[0] < middle]:
            spacing = left[0] - right[0]
            if abs(left[0] + right[0] - 2.0 * middle) > 0.25 * spacing or abs(left[1] - right[1]) > 0.5 * left[3]:
                continue
            if max(left[3], right[3]) > 1.5 * min(left[3], right[3]):
                continue
            if best is None or left[3] + right[3] > best[0]:
                best = (left[3] + right[3], (left[2], left[3]), (right[2], right[3]))
    return None if best is None else best[1:]


def _mouth_opening(loops, a, b, c, middle, width, eye_b, front_c, back_c):
    best = None
    for loop in loops:
        la, lb, lc = a[loop].mean(), b[loop].mean(), c[loop].mean()
        extent = a[loop].max() - a[loop].min()
        if abs(la - middle) > 0.08 * width or extent > 0.6 * width or extent < 0.05 * width:
            continue
        if eye_b is not None and lb >= eye_b:
            continue
        if lc < back_c + 0.6 * (front_c - back_c):
            continue
        if best is None or lc > best[0]:
            best = (lc, loop)
    return None if best is None else best[1]


def _chin(heights, profile, low_k, spacing):
    """(index, prominence) of the chin: the profile point below the lower lip standing out most in front of the chord
    from the lower lip to below the chin (skipping the lower-lip bump itself and clamping above a long neck)."""
    below_lip = np.flatnonzero(heights <= heights[low_k] - 0.28 * spacing)
    start = int(below_lip[0]) if len(below_lip) else min(low_k + 2, len(heights) - 2)
    start = min(max(start, low_k + 2), len(heights) - 2)
    cap_h = heights[low_k] - 1.15 * spacing
    below_cap = np.flatnonzero(heights <= cap_h)
    end = int(below_cap[0]) if len(below_cap) and int(below_cap[0]) > start + 2 else len(heights) - 1
    if end - start < 2:
        return end, 0.0
    h0, c0, h1, c1 = heights[low_k], profile[low_k], heights[end], profile[end]
    k = np.arange(start, end)
    line = c0 + (heights[k] - h0) * (c1 - c0) / (h1 - h0 if h1 != h0 else -1e-12)
    ahead = profile[k] - line   # How far in front of the chord, at each height.
    best = int(np.argmax(ahead))
    return int(k[best]), float(ahead[best]) / max(spacing, 1e-12)


def _mouth_and_chin(out, p, surface, forward, point, heights, profile, nose_k, mouth_loop, a, b, c, middle, spacing,
                    across, triangles):
    below = np.arange(nose_k + 1, len(heights))
    bumps = [k for k in profile_mod.peaks(profile) if k > nose_k + 1]
    if mouth_loop is not None:
        la = a[mouth_loop]
        left, right = mouth_loop[np.argmax(la)], mouth_loop[np.argmin(la)]
        out.set("MOUTH_L", p[left], "FOUND")
        out.set("MOUTH_R", p[right], "FOUND")
        centre = np.abs(la - middle) <= 0.25 * (la.max() - la.min())
        mid = mouth_loop[centre] if centre.any() else mouth_loop
        tol = 1e-3 * max(spacing, 1e-6)
        top_band = mid[b[mid] >= b[mid].max() - tol]
        bot_band = mid[b[mid] <= b[mid].min() + tol]
        top_v = top_band[np.argmin(np.abs(a[top_band] - middle))]
        bot_v = bot_band[np.argmin(np.abs(a[bot_band] - middle))]
        out.set("LIP_UPPER", point(middle, b[top_v], c[top_v]), "FOUND")
        out.set("LIP_LOWER", point(middle, b[bot_v], c[bot_v]), "FOUND")
        low_k = int(np.argmin(np.abs(heights - b[bot_v])))
    else:
        lips = closed.lips(heights, profile, bumps, nose_k, spacing, LIP_REACH)   # Just below the nose, never the neck.
        if lips is not None:
            up_k, low_k = lips
            seam_k = up_k + int(np.argmin(profile[up_k:low_k + 1]))
            out.set("LIP_UPPER", point(middle, heights[up_k], profile[up_k]), "FOUND")
            out.set("LIP_LOWER", point(middle, heights[low_k], profile[low_k]), "FOUND")
        else:
            seam_k = int(below[len(below) // 3]) if len(below) else nose_k
            low_k = min(seam_k + 2, len(heights) - 1)
            out.notes.append("the lips were not found on the profile: the mouth is placed by proportion")
        seam_b = heights[seam_k]
        q = np.column_stack((a - middle, b - seam_b, c - profile[seam_k])) / max(spacing, 1e-9)
        folded = mesh.lip_surfaces(q, triangles)
        if folded is not None:
            upper, lower, half = folded
            ends = (middle + half * spacing, middle - half * spacing)
            seam_b = 0.5 * (b[upper].min() + b[lower].max())
        else:
            ends = closed.corners(*across, middle, seam_b, spacing)
        status = "FOUND" if ends is not None else "GUESSED"
        ends = ends or (middle + MOUTH_HALF * spacing, middle - MOUTH_HALF * spacing)
        for name, ca in (("MOUTH_L", ends[0]), ("MOUTH_R", ends[1])):
            surf = mesh.front_surface(surface, forward, point(ca, seam_b, 0.0), 0.08 * spacing)
            cc = float(surf @ forward) if surf is not None else profile[seam_k] - 0.15 * spacing
            out.set(name, point(ca, seam_b, cc), status)
        if status == "GUESSED":
            out.notes.append("no mouth opening or lip line: the mouth's corners are placed from the eye spacing (move "
                             "their markers onto the corners)")
    k, prominence = _chin(heights, profile, low_k, spacing)
    found = prominence >= CHIN_PROMINENCE
    if not found:   # By the face's own proportion: as far below the mouth as 0.6 of the eyes-to-mouth distance.
        eye_b = float(np.mean([np.asarray(out.landmarks[n]) @ (point(0.0, 1.0, 0.0) - point(0.0, 0.0, 0.0))
                               for n in ("EYE_L", "EYE_R")]))
        mouth_b = heights[low_k]
        target = mouth_b - CHIN_BELOW * max(eye_b - mouth_b, 0.0)
        k = int(np.clip(np.argmin(np.abs(heights - target)), low_k + 1, len(heights) - 1))
        out.notes.append("the chin does not stand out on the profile: it is placed by the face's proportions")
    out.set("CHIN", point(middle, heights[k], profile[k]), "FOUND" if found else "GUESSED")
