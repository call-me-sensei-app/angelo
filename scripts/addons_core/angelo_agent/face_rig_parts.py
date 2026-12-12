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

``MOUTH_OPEN`` covers both an open boundary and lips that turn back into a mouth cavity. A continuous
patch of skin across the mouth gets a wider jaw blend.

Each eye has its own radius. Lid angles come from open boundaries or from the silhouette of a recessed socket.
"""

import numpy as np

from . import face_rig_mesh as mesh
from .face_rig_frame import Frame

CENTRE = 0.45     # Eye radii: how far a part's sphere centre may be from the eye marker.
ROUND = 0.12      # Of the radius: how far a part's points may lie from its sphere.
EYE_SIZE = (0.08, 0.50)   # In eye spacings. Two equally sized spheres touch at half a spacing.
MIN_POINTS = 8


def classify(points, triangles, landmarks, same=None, kit=None):
    """({"EYE_L", "EYE_R", "TONGUE": indices, "RIGID": [indices...]}, eye_radius or None, lids or None, notes).
    ``same`` (``face_rig_mesh.weld``) puts every vertex at a part's places in it (seams of imported meshes)."""
    points = np.asarray(points, float)
    triangles = np.asarray(triangles, dtype=np.int64).reshape(-1, 3)
    frame = Frame.from_landmarks(landmarks)
    local = frame.to_local(points)
    loose = mesh.parts(len(points), triangles, same)
    out = {"EYE_L": np.zeros(0, int), "EYE_R": np.zeros(0, int), "TONGUE": np.zeros(0, int), "RIGID": []}
    notes = []
    radii = {}
    skin = set(range(len(loose)))
    if len(loose):
        skin.discard(0)   # The largest part is the face's skin, whatever is round on it.
    kit_verts = set()
    if kit:
        kit_resolved = {}
        for side_tag, side_data in kit.items():
            if not isinstance(side_data, dict):
                continue
            sd = dict(side_data)
            for arr in sd.values():
                if hasattr(arr, "__len__"):
                    kit_verts.update(int(v) for v in arr)
            # Split anime lash ribbons by whole connected component (never per-vertex height cut) to prevent whiskers.
            lash_arr = np.asarray(sd.get("lashes", ()), dtype=np.int64)
            sc_arr = np.asarray(sd.get("sclera", ()), dtype=np.int64)
            if len(lash_arr) and len(sc_arr):
                lash_set = set(int(v) for v in lash_arr)
                sc_y = local[sc_arr, 1]
                y_lo, y_hi = float(sc_y.min()), float(sc_y.max())
                h_eye = max(y_hi - y_lo, 0.12)
                low_c, up_c, cr_c = [], [], []
                for lp in loose[1:]:
                    if int(lp[0]) not in lash_set:
                        continue
                    ym = float(local[lp, 1].mean())
                    if ym < y_lo + 0.35 * h_eye:
                        low_c.append(lp)
                    elif ym > y_hi + 0.04 * h_eye:
                        cr_c.append(lp)
                    else:
                        up_c.append(lp)
                sd["lash_low"] = np.concatenate(low_c) if low_c else np.zeros(0, dtype=np.int64)
                sd["lash_up"] = np.concatenate(up_c) if up_c else np.zeros(0, dtype=np.int64)
                sd["lash_crease"] = np.concatenate(cr_c) if cr_c else np.zeros(0, dtype=np.int64)
            kit_resolved[side_tag] = sd
        out["ANIME_KIT"] = kit_resolved
    for tag in ("L", "R"):
        eye = frame.to_local(landmarks["EYE_" + tag])
        chosen = []
        caps = []
        for k in sorted(skin):
            part = loose[k]
            if len(part) < MIN_POINTS or (kit_verts and any(int(v) in kit_verts for v in part[:4])):
                continue
            pts_p = local[part]
            centre, radius, roundness = mesh.sphere(pts_p)
            if roundness > ROUND or not EYE_SIZE[0] <= radius <= EYE_SIZE[1]:
                continue
            # Reject shallow curved dishes/ribbons whose centroid sits near the sphere surface (~1.0 r).
            if np.linalg.norm(pts_p.mean(axis=0) - centre) > 0.55 * radius:
                # A separate cornea can be a cap, but a curved sheet alone is no evidence of an eyeball.
                if np.linalg.norm(centre - eye) < 0.12 * radius and np.min(pts_p[:, 2] - eye[2]) > 0.35 * radius:
                    caps.append((k, radius))
                continue
            if np.linalg.norm(centre - eye) <= CENTRE * radius:
                chosen.append((k, radius))
        if chosen:
            ball = max(r for _, r in chosen)
            chosen.extend((k, r) for k, r in caps if 0.90 * ball <= r <= 1.10 * ball)
            out["EYE_" + tag] = np.concatenate([loose[k] for k, _ in chosen])
            radii[tag] = max(r for _, r in chosen)
            skin.difference_update(k for k, _ in chosen)
    out["EYE_RADII"] = radii   # Face units. Keep the scalar in head units for callers with a single measurement.
    eye_radius = float(np.mean(list(radii.values()))) * frame.scale if radii else None
    mouth = 0.5 * (frame.to_local(landmarks["MOUTH_L"]) + frame.to_local(landmarks["MOUTH_R"]))
    half = 0.5 * (frame.to_local(landmarks["MOUTH_L"])[0] - frame.to_local(landmarks["MOUTH_R"])[0])
    chin = frame.to_local(landmarks["CHIN"])
    nose = frame.to_local(landmarks["NOSE_TIP"])
    lip_z = [mouth[2]]
    for lk in ("LIP_UPPER", "LIP_LOWER"):
        if lk in landmarks:
            lip_z.append(float(frame.to_local(landmarks[lk])[2]))
    mouth_front = max(lip_z)
    tongue_marker = landmarks.get("TONGUE")
    if tongue_marker is not None:
        target = frame.to_local(tongue_marker)
        best = None
        for k in sorted(skin):
            pts_k = local[loose[k]]
            lo, hi = pts_k.min(axis=0), pts_k.max(axis=0)
            if np.all(target >= lo) and np.all(target <= hi):   # Inside this part's box: the smallest such box wins.
                score = (-1.0, float(np.prod(hi - lo)))
            else:   # Otherwise the part whose surface is nearest.
                score = (float(np.min(np.linalg.norm(pts_k - target, axis=1))), 0.0)
            if best is None or score < best[0]:
                best = (score, k)
        if best is not None and best[0][0] <= 0.25:
            out["TONGUE"] = loose[best[1]]
            skin.discard(best[1])
        else:
            notes.append("no loose part at the TONGUE marker: tongueOut is left empty")
    for k in sorted(skin):
        part = loose[k]
        if kit_verts and any(int(v) in kit_verts for v in part[:4]):
            continue
        c = local[part].mean(axis=0)
        # Teeth/gums sit recessed behind the front lip plane; surface mouth ribbons stay skin so they smile/pucker.
        inside = (abs(c[0] - mouth[0]) <= 1.6 * half and chin[1] - 0.1 < c[1] < nose[1]
                  and c[2] < mouth_front - 0.04)
        if inside:
            out["RIGID"].append(part)
    skin_tris = triangles
    if len(loose) and len(triangles):
        in_skin = np.zeros(len(points), dtype=bool)
        in_skin[loose[0]] = True
        skin_tris = triangles[in_skin[triangles].all(axis=1)]
    lids = measure_lids(local, skin_tris, frame, landmarks, eye_radius, radii)
    out["MOUTH_OPEN"] = mouth_open(local, skin_tris, mouth, half)
    if not out["MOUTH_OPEN"]:
        folded = mesh.lip_surfaces(local - mouth, skin_tris)
        if folded is not None:
            upper, lower, width = folded
            labels = np.zeros(len(points), dtype=np.int8)
            labels[upper], labels[lower] = 1, -1
            out["LIP_SURFACES"] = (labels[same] if same is not None else labels, width)
            out["MOUTH_OPEN"] = True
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


def _smooth_envelope(xs, ys, is_upper):
    """Outer monotonic-arch envelope across [xs[0], xs[-1]] so jagged grid rim steps still seal to one smooth curve."""
    x0, x1 = float(xs[0]), float(xs[-1])
    span = x1 - x0
    if span <= 1e-12 or len(xs) <= 4:
        return xs, ys
    bins = min(14, max(6, len(xs) // 2))
    bx = [x0]
    by = [float(ys[0])]
    edges = np.linspace(x0, x1, bins + 1)
    for i in range(bins):
        mask = (xs >= edges[i]) & (xs <= edges[i + 1])
        if mask.any():
            bx.append(float(0.5 * (edges[i] + edges[i + 1])))
            by.append(float(ys[mask].max() if is_upper else ys[mask].min()))
    bx.append(x1)
    by.append(float(ys[-1]))
    bx = np.asarray(bx, float)
    by = np.asarray(by, float)
    # 1-pass neighbor smoothing that only expands outward so every rim vertex stays inside [low, up].
    if len(by) >= 4:
        avg = by.copy()
        avg[1:-1] = 0.25 * by[:-2] + 0.5 * by[1:-1] + 0.25 * by[2:]
        by = np.maximum(by, avg) if is_upper else np.minimum(by, avg)
    return bx, by


def _edges(q):
    """The opening's top and bottom edges as smooth outer (across, angle) envelopes from inner to outer corner."""
    across, height, theta = q[:, 0], q[:, 1], np.arctan2(q[:, 1], q[:, 2])
    a, b = int(np.argmin(across)), int(np.argmax(across))
    span = across[b] - across[a]
    line = height[a] + (height[b] - height[a]) * (across - across[a]) / (span if span > 1e-12 else 1.0)
    out = []
    for is_upper, keep in ((True, height >= line), (False, height <= line)):
        keep[[a, b]] = True   # Both edges end at the corners.
        order = np.argsort(across[keep], kind="stable")
        out.append(_smooth_envelope(across[keep][order], theta[keep][order], is_upper))
    return out[0], out[1]


def _section_angle(a, b, x):
    point = a + (b - a) * ((x - a[:, 0]) / (b[:, 0] - a[:, 0]))[:, None]
    return np.arctan2(point[:, 1], point[:, 2])


def _socket_edges(q, triangles, radius):
    """Find the uninterrupted window between folded-back lids on a watertight head.

    Slice near the eye in planes perpendicular to the eye line. Each triangle covers an interval of
    angles from the eye centre. A gap between the merged intervals sees daylight through the lids.
    Discard the back of the socket and require a continuous gap across the iris before trusting it.
    """
    v = q / radius
    d = np.linalg.norm(v, axis=1)
    near = (np.hypot(v[:, 1], v[:, 2]) > 0.45) & (d < 2.2) & (v[:, 2] > -0.25)
    tri = v[triangles[near[triangles].all(axis=1)]]
    if not len(tri):
        return None
    tri = np.take_along_axis(tri, np.argsort(tri[:, :, 0], axis=1, kind="stable")[:, :, None], axis=1)
    windows = []
    for x in np.linspace(-1.5, 1.5, 31):
        hit = (tri[:, 0, 0] <= x) & (tri[:, 2, 0] > x)
        a, b, c = tri[hit].transpose(1, 0, 2)
        left = _section_angle(a, c, x)
        right = _section_angle(b, np.where((b[:, 0] > x)[:, None], a, c), x)
        start, end = np.minimum(left, right), np.maximum(left, right)
        order = np.argsort(start, kind="stable")
        low, up = np.maximum.accumulate(end[order])[:-1], start[order][1:]
        gaps = np.flatnonzero((up - low > 0.04) & (low > -1.6) & (up < 1.2))
        if not len(gaps):
            continue
        i = gaps[np.argmax(up[gaps] - low[gaps])]
        if windows:
            prev, bottom, top = windows[-1][-1]
        if not windows or x - prev > 0.15 or low[i] > top or up[i] < bottom:
            windows.append([])
        windows[-1].append((x, low[i], up[i]))
    window = max((w for w in windows if w[0][0] <= 0.15 and w[-1][0] >= -0.15), key=len, default=[])
    if len(window) < 7:
        return None
    xs, low, up = np.array(window).T
    if not 0.15 < np.median(up - low) < 1.45:
        return None
    # Extend to the corners with zero gap. Soften sampling noise across the section planes.
    middle = (low + up) * 0.5
    xs = np.r_[xs[0] - 0.12, xs, xs[-1] + 0.12] * radius

    def edge(values):
        y = np.r_[middle[0], values, middle[-1]]
        y[1:-1] = 0.25 * (y[:-2] + 2 * y[1:-1] + y[2:])
        return xs, y

    return {"upper": edge(up), "lower": edge(low), "socket": True}


def measure_lids(local, triangles, frame, landmarks, eye_radius, radii=None):
    """{"L"/"R": {"upper": (across, angle), "lower": (across, angle)}}: each eye opening's top and bottom edges as
    profiles across the eye (face units, relative to the eye marker) of the angle above the eye's axis, or None
    when the mesh has no opening around an eye."""
    loops = mesh.open_loops(triangles)
    fallback = (eye_radius / frame.scale) if eye_radius else 0.19
    found = {}
    for tag in ("L", "R"):
        radius = (radii or {}).get(tag, fallback)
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
        else:
            socket = _socket_edges(local - eye, triangles, radius)
            if socket is not None:
                found[tag] = socket
    return found or None
