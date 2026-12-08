# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which parts of a head are eyeballs, tongue or rigid inner parts, read from confirmed landmarks
(doc/angelo/face_expressions.rst). numpy only, no Blender.

Run after the person (or the agent) has confirmed the markers, so a part is an eyeball only when it is round about
the eye marker's own place, never because some round pair was found somewhere on the head:

* **Eyeball**: a loose part whose least-squares sphere is centred within ``CENTRE`` eye radii of an eye marker and
  whose points lie within ``ROUND`` of that sphere (an iris or cornea shell around the same centre joins it).
* **Tongue**: the loose part the TONGUE marker is inside (the smallest whose box holds it), else the nearest one.
* **Rigid**: any other loose part inside the mouth (teeth, gums), moved whole with the jaw when below the mouth line.
* Everything else is skin (lashes and brows that are loose parts follow the skin's weights).

``MOUTH_OPEN`` says whether the lips are parted by an opening in the mesh: the jaw then parts them at their meeting
line; joined lips are stretched over a wider band instead (a crisp split of joined lips makes a flat panel).

The eye's radius is the eyeballs' mean when measured. Lid edges are measured from the eye openings when the face
mesh has them: the angle of the opening's top and bottom above the eye's axis.
"""

import numpy as np

from . import face_rig_mesh as mesh
from .face_rig_frame import Frame

CENTRE = 0.45     # Eye radii: how far a part's sphere centre may be from the eye marker.
ROUND = 0.12      # Of the radius: how far a part's points may lie from its sphere.
EYE_SIZE = (0.08, 0.45)   # An eyeball's radius in eye spacings (a 63 mm spacing: 5 to 28 mm).
MIN_POINTS = 8


def classify(points, triangles, landmarks, same=None):
    """({"EYE_L", "EYE_R", "TONGUE": indices, "RIGID": [indices...]}, eye_radius or None, lids or None, notes).
    ``same`` (``face_rig_mesh.weld``) puts every vertex at a part's places in it (seams of imported meshes)."""
    points = np.asarray(points, float)
    frame = Frame.from_landmarks(landmarks)
    local = frame.to_local(points)
    loose = mesh.parts(len(points), triangles, same)
    out = {"EYE_L": np.zeros(0, int), "EYE_R": np.zeros(0, int), "TONGUE": np.zeros(0, int), "RIGID": []}
    notes = []
    radii = []
    skin = set(range(len(loose)))
    if len(loose):
        skin.discard(0)   # The largest part is the face's skin, whatever is round on it.
    for tag in ("L", "R"):
        eye = frame.to_local(landmarks["EYE_" + tag])
        chosen = []
        for k in sorted(skin):
            part = loose[k]
            if len(part) < MIN_POINTS:
                continue
            centre, radius, roundness = mesh.sphere(local[part])
            if roundness > ROUND or not EYE_SIZE[0] <= radius <= EYE_SIZE[1]:
                continue
            if np.linalg.norm(centre - eye) <= CENTRE * radius:
                chosen.append((k, radius))
        if chosen:
            outer = max(r for _, r in chosen)   # The eyeball is the largest; an iris or cornea shell shares it.
            out["EYE_" + tag] = np.concatenate([loose[k] for k, _ in chosen])
            radii.append(outer)
            skin.difference_update(k for k, _ in chosen)
    eye_radius = float(np.mean(radii)) * frame.scale if radii else None
    mouth = 0.5 * (frame.to_local(landmarks["MOUTH_L"]) + frame.to_local(landmarks["MOUTH_R"]))
    half = 0.5 * (frame.to_local(landmarks["MOUTH_L"])[0] - frame.to_local(landmarks["MOUTH_R"])[0])
    chin = frame.to_local(landmarks["CHIN"])
    nose = frame.to_local(landmarks["NOSE_TIP"])
    tongue_marker = landmarks.get("TONGUE")
    if tongue_marker is not None:
        target = frame.to_local(tongue_marker)
        best = None
        for k in sorted(skin):
            points = local[loose[k]]
            lo, hi = points.min(axis=0), points.max(axis=0)
            if np.all(target >= lo) and np.all(target <= hi):   # Inside this part's box: the smallest such box wins.
                score = (-1.0, float(np.prod(hi - lo)))
            else:   # Otherwise the part whose surface is nearest.
                score = (float(np.min(np.linalg.norm(points - target, axis=1))), 0.0)
            if best is None or score < best[0]:
                best = (score, k)
        if best is not None and best[0][0] <= 0.25:
            out["TONGUE"] = loose[best[1]]
            skin.discard(best[1])
        else:
            notes.append("no loose part at the TONGUE marker: tongueOut is left empty")
    for k in sorted(skin):
        c = local[loose[k]].mean(axis=0)
        inside = (abs(c[0] - mouth[0]) <= 1.6 * half and chin[1] - 0.1 < c[1] < nose[1]
                  and c[2] < max(mouth[2], chin[2]) + 0.05)
        if inside:
            out["RIGID"].append(loose[k])
    lids = measure_lids(local, triangles, frame, landmarks, eye_radius)
    out["MOUTH_OPEN"] = mouth_open(local, triangles, mouth, half)
    if not out["MOUTH_OPEN"]:
        notes.append("the lips are joined (no mouth opening): opening the jaw stretches them rather than parting them")
    return out, eye_radius, lids, notes


def mouth_open(local, triangles, mouth, half):
    """Whether the mesh has a mouth opening: an open loop around the mouth's middle at least half its width."""
    for loop in mesh.open_loops(triangles):
        q = local[loop]
        centre = q.mean(axis=0)
        if abs(centre[0] - mouth[0]) <= 0.5 * half and abs(centre[1] - mouth[1]) <= 0.5 * half \
                and np.ptp(q[:, 0]) >= half:
            return True
    return False


def _edges(q):
    """The opening's top and bottom edges as (across, angle) profiles: the loop's points above and below the line
    between its two side-most points (the eye's corners) in height, each sorted across the eye. Read by height, not
    by walking the loop or by angle (the outer corner sits far back on a rounded face, where angles about the eye
    swing), so a jagged loop on any face still splits cleanly."""
    across, height, theta = q[:, 0], q[:, 1], np.arctan2(q[:, 1], q[:, 2])
    a, b = int(np.argmin(across)), int(np.argmax(across))
    span = across[b] - across[a]
    line = height[a] + (height[b] - height[a]) * (across - across[a]) / (span if span > 1e-12 else 1.0)
    out = []
    for keep in (height >= line, height <= line):
        keep[[a, b]] = True   # Both edges end at the corners.
        order = np.argsort(across[keep], kind="stable")
        out.append((across[keep][order], theta[keep][order]))
    return out[0], out[1]


def measure_lids(local, triangles, frame, landmarks, eye_radius):
    """{"L"/"R": {"upper": (across, angle), "lower": (across, angle)}}: each eye opening's top and bottom edges as
    profiles across the eye (face units, relative to the eye marker) of the angle above the eye's axis, or None
    when the mesh has no opening around an eye."""
    loops = mesh.open_loops(triangles)
    if not loops:
        return None
    radius = (eye_radius / frame.scale) if eye_radius else 0.19
    found = {}
    for tag in ("L", "R"):
        eye = frame.to_local(landmarks["EYE_" + tag])
        best = None
        for loop in loops:
            q = local[loop] - eye
            d = np.linalg.norm(q, axis=1)
            if not (d.max() <= 2.6 * radius and q[:, 2].mean() > 0.0) or len(loop) < 6:
                continue
            theta = np.arctan2(q[:, 1], q[:, 2])
            if float(np.percentile(theta, 92) - np.percentile(theta, 8)) < 0.15:
                continue
            score = abs(float(np.mean(d)) - 1.1 * radius)
            if best is None or score < best[0]:
                upper, lower = _edges(q)
                best = (score, {"upper": upper, "lower": lower})
        if best is not None:
            found[tag] = best[1]
    return found or None
