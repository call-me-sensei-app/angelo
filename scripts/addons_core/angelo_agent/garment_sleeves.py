# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Draft sleeve panels along the arm, joined to an open, shaped bodice armhole.

All coordinates are in the avatar's canonical frame, in meters. NumPy stays
local to execution so the pattern catalog remains usable on a bare host.
"""

from dataclasses import dataclass
from itertools import chain
import math


@dataclass
class Sleeve:
    path: object        # Shoulder, elbow, wrist in the canonical avatar frame.
    radii: object       # Finished radii at the three stations, including ease.
    upper_len: float
    total_len: float
    length: float       # Shoulder to the chosen cuff, measured along the arm.


def measure_sleeves(frame, short, ease_m, layer_off_m):
    """Use the available arm landmarks independently on each side."""
    import numpy as np

    paths = getattr(frame, "arm_paths", None) or {}
    radii = getattr(frame, "arm_radii", None) or {}
    sleeves = []
    for side, sign in (("l", 1.0), ("r", -1.0)):
        path = paths.get(side)
        if path is None:
            # Without a rig, start at the inferred shoulder, never the lower
            # center of a bodice armhole (which also varies with hem length).
            angle = getattr(frame, "arm_angle_" + side)
            origin = np.array([frame.center_x + sign * frame.shoulder_half_x,
                               getattr(frame, "arm_y_" + side, frame.center_y), frame.z_shoulder])
            direction = np.array([sign * math.cos(angle), 0.0, -math.sin(angle)])
            path = origin + np.array([0.0, 0.16, 0.29])[:, None] * frame.height * direction
        upper, fore = np.linalg.norm(np.diff(path, axis=0), axis=1)
        length = 0.875 * upper if short else upper + fore
        arm_r = radii.get(side)
        if arm_r is None:
            arm_r = np.array([1.0, 0.83, 0.62]) * max(0.03 * frame.height, 0.34 * frame.shoulder_half_x)
        allowance = 0.60 * ease_m + layer_off_m
        finished = arm_r + allowance * np.array([0.70, 0.65, 0.50])
        if not short:
            # A straight-cut sleeve needn't follow the full elbow-to-wrist
            # taper. Limit extra ease on fitted cuts and very slender wrists.
            extra = max(0.0, 0.80 * finished[1] - finished[2])
            finished[2] += min(extra, 0.50 * allowance, 0.30 * arm_r[2])
        sleeves.append(Sleeve(path, finished, upper, upper + fore, length))
    return sleeves


def armhole_start(z_vals, sleeves):
    """Pick the first unsewn row. Keep at least eight edges around each cap."""
    import numpy as np

    if not sleeves:
        return min(len(z_vals) - 2, int(round(0.9 * len(z_vals))))
    underarm_z = min(s.path[0, 2] - 1.25 * s.radii[0] for s in sleeves)
    return max(1, min(len(z_vals) - 4, int(np.searchsorted(z_vals, underarm_z))))


def shape_armholes(pos, cth, sth, su, first_open, sleeves, frame):
    """Curve the sides of each bodice panel around the arm before sewing.

    The side boundaries run from a common underarm to a common shoulder.
    Distribute the depth of the opening over the panel so the adjacent
    quads don't double back. Leave the center-front and neckline untouched.
    """
    import numpy as np

    rows = pos[first_open - 1:]
    u = np.linspace(0.0, 1.0, len(rows))[:, None]
    edge_sine = math.sin(0.05 * math.pi)
    edge_cosine = math.cos(0.05 * math.pi)
    for sign, sleeve in zip((1.0, -1.0), sleeves):
        side = sign * cth > 0.0
        if not np.any(side):
            continue
        x, y, z = sleeve.path[0]
        radius = sleeve.radii[0]
        shoulder = su[side]
        reach = np.abs(cth[side]) / edge_cosine
        # A steep arm needs the underside of the opening medial to the
        # shoulder. Otherwise the first rings fold back through the side.
        down = max(0.0, (z - sleeve.path[1, 2]) / sleeve.upper_len)
        shoulder_x = frame.center_x + (x - frame.center_x) * reach
        underarm = shoulder_x - sign * 0.25 * down * radius * reach
        # A loose chest can be wider than the shoulder. In that case
        # distribute the reduction across the row to keep X monotone:
        # pinching just the side would fold quads over at the neckline.
        target_x = underarm + u * (shoulder_x - underarm)
        blend = np.where(sign * (rows[:, side, 0] - target_x) > 0.0, 1.0, shoulder)
        rows[:, side, 0] += blend * (target_x - rows[:, side, 0])
        lower = pos[:first_open - 1]
        fade = np.clip(1.0 - (rows[0, side, 2] - lower[:, side, 2]) / radius, 0.0, 1.0)
        lower[:, side, 0] += fade * (underarm - lower[:, side, 0])
        # The neck can be higher than the shoulder. Keep a small crown
        # above the arm and distribute any downward slope over the whole
        # opening, so the last row can't fold over the penultimate row.
        top = float(rows[-1, side, 2].max())
        lift = np.clip(top, z + radius, z + 1.25 * radius) - top
        rows[:, side, 2] += (u ** 2 if lift > 0.0 else u) * shoulder * lift
        depth = np.abs(sth[side])
        spread = (depth - edge_sine) / (1.0 - edge_sine)
        full_depth = (rows[:, side, 1] - frame.center_y) / depth
        armhole_y = y - frame.center_y + np.sign(sth[side]) * radius * np.sin(math.pi * u)
        rows[:, side, 1] = frame.center_y + spread * full_depth + (1.0 - spread) * armhole_y


def _sweep(sleeve, sign, ring, n_rows):
    """Sweep circular cross sections to the cuff, following the elbow in 3D."""
    import numpy as np

    shoulder, elbow, wrist = sleeve.path
    upper = (elbow - shoulder) / sleeve.upper_len
    fore = (wrist - elbow) / (sleeve.total_len - sleeve.upper_len)
    # Rows run from cuff to cap. The cuff normal stays parallel to the
    # forearm, with the bend shared by rings on either side of the elbow.
    dist = np.linspace(sleeve.length, 0.0, n_rows)[:, None]
    centers = shoulder + dist * upper + np.maximum(dist - sleeve.upper_len, 0.0) * (fore - upper)
    blend = np.clip(0.5 + (dist - sleeve.upper_len) / (2.0 * sleeve.radii[1]), 0.0, 1.0)
    if sleeve.length <= sleeve.upper_len:
        blend.fill(0.0)
    axes = upper + blend * (fore - upper)
    axes /= np.linalg.norm(axes, axis=1, keepdims=True)
    # Transport one cross-section basis along the arm without twisting a
    # sleeve whose forearm turns forward in the avatar's rest pose.
    back = np.empty_like(axes)
    ref = np.array([0.0, 1.0, 0.0])
    for i in reversed(range(n_rows)):
        normal = ref - axes[i] * float(ref @ axes[i])
        if np.linalg.norm(normal) < 1e-6:
            normal = np.cross(axes[i], [1.0, 0.0, 0.0])
        ref = back[i] = normal / np.linalg.norm(normal)
    up = sign * np.cross(axes, back)
    # Ease out the taper to a cylindrical cuff. This cubic keeps the
    # original slope at the elbow and reaches zero slope at the wrist.
    forearm_len = sleeve.total_len - sleeve.upper_len
    t = np.maximum(dist[:, 0] - sleeve.upper_len, 0.0) / forearm_len
    stations = dist[:, 0] + forearm_len * t * t * (1.0 - t)
    radius = np.interp(stations, [0.0, sleeve.upper_len, sleeve.total_len], sleeve.radii)
    # The bodice ring travels underarm -> front -> shoulder -> back, and
    # the last column duplicates the first for the longitudinal seam.
    angle = np.linspace(0.0, math.tau, len(ring) + 1)
    radial = -np.sin(angle)[:, None] * back[:, None, :] - np.cos(angle)[:, None] * up[:, None, :]
    pos = centers[:, None, :] + radius[:, None, None] * radial
    # Match the actual bodice edge, fading its offset before the elbow.
    t = np.minimum(dist / min(sleeve.upper_len, sleeve.length), 1.0)
    cap_offset = np.vstack([ring, ring[0]]) - pos[-1]
    pos += ((1.0 - t) * (1.0 - t * t))[:, :, None] * cap_offset
    return pos, radius, dist


def append_sleeves(acc, sleeves, armholes, dens_m, u_start, append_fn):
    """Add mirrored, outward-facing panels with a one-to-one cap seam."""
    import numpy as np

    bodice = np.vstack(acc["verts"])
    for name, sign, sleeve, ring in zip(("Sleeve_Left", "Sleeve_Right"), (1.0, -1.0), sleeves, armholes):
        n_rows = max(5, min(14, int(round(sleeve.length / dens_m)) + 1))
        pos, radius, dist = _sweep(sleeve, sign, bodice[ring], n_rows)
        uv = np.empty((*pos.shape[:2], 2), dtype=np.float64)
        width = math.tau * float(radius.max())
        uv[:, :, 0] = u_start + 0.5 * width + radius[:, None] * np.linspace(-math.pi, math.pi, len(ring) + 1)
        uv[:, :, 1] = sleeve.length - dist
        u_start += width + 0.05
        if sign < 0.0:
            pos, uv = pos[:, ::-1, :].copy(), uv[:, ::-1, :].copy()
            ring = np.concatenate([ring[:1], ring[:0:-1]])
        # A tailored wrist resists gravity and sleeve shortening. Keep
        # short sleeves free to drape, and let collisions move both cuffs.
        wrist_pin = 0.5 if sleeve.length > sleeve.upper_len else 0.0
        grid = append_fn(acc, name, uv, pos, pin_top=0.45, pin_bottom=wrist_pin)
        acc["cuff_verts"].extend(int(v) for v in grid[0])
        for a, b in chain(zip(grid[:, 0], grid[:, -1]), zip(grid[-1, :-1], ring)):
            acc["seam_pairs"].append((int(a), int(b)))
            acc["seam_verts"].extend((int(a), int(b)))
