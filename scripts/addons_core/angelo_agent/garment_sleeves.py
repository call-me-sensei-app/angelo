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
    style: str = "FITTED"
    is_cuffed: bool = True


def measure_sleeves(frame, short, ease_m, layer_off_m, *, style=None, loose=None):
    """Use the available arm landmarks independently on each side."""
    import numpy as np

    st_u = str(style or "").strip().upper()
    is_loose = bool(loose) or st_u in ("LOOSE", "WIDE", "KIMONO") or (not short and float(ease_m) >= 0.032)
    eff_style = st_u if st_u else ("KIMONO" if (is_loose and float(ease_m) >= 0.035) else ("LOOSE" if is_loose else "FITTED"))
    is_cuffed = (not short) and (not is_loose)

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
        allowance = 0.45 * ease_m + layer_off_m
        if eff_style == "KIMONO":
            base_r = max(float(arm_r[0]) + allowance * 1.15, float(arm_r[0]) * 1.45)
            finished = np.array([base_r, base_r * 1.04, base_r * 1.08], dtype=np.float64)
        else:
            finished = arm_r + allowance * np.array([0.62, 0.56, 0.42])
            if not short and not is_loose:
                # Tailored sleeve taper: keep wrist cuff crisp while honoring minimum forearm slope.
                extra = max(0.0, 0.78 * finished[1] - finished[2])
                finished[2] += min(extra, 0.42 * allowance, 0.25 * arm_r[2])
        sleeves.append(Sleeve(path, finished, upper, upper + fore, length, style=eff_style, is_cuffed=is_cuffed))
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


def compute_sleeve_row_count(sleeve, ring_len, dens_m):
    """Compute length-proportional near-square quad row count (no cramped 14/26 cap)."""
    import numpy as np

    circ_step = (math.tau * float(np.mean(sleeve.radii))) / max(int(ring_len), 4)
    row_step = min(max(float(dens_m), 0.008), max(0.014, circ_step * 1.15))
    return max(6, min(64, int(round(float(sleeve.length) / max(row_step, 1e-4))) + 1))


def append_sleeves(acc, sleeves, armholes, dens_m, u_start, append_fn, *, loose=None):
    """Add mirrored, outward-facing panels with a one-to-one cap seam and near-square rows."""
    import numpy as np

    bodice = np.vstack(acc["verts"])
    for name, sign, sleeve, ring in zip(("Sleeve_Left", "Sleeve_Right"), (1.0, -1.0), sleeves, armholes):
        n_rows = compute_sleeve_row_count(sleeve, len(ring), dens_m)
        pos, radius, dist = _sweep(sleeve, sign, bodice[ring], n_rows)
        uv = np.empty((*pos.shape[:2], 2), dtype=np.float64)
        width = math.tau * float(radius.max())
        uv[:, :, 0] = u_start + 0.5 * width + radius[:, None] * np.linspace(-math.pi, math.pi, len(ring) + 1)
        uv[:, :, 1] = sleeve.length - dist
        u_start += width + 0.05
        if sign < 0.0:
            pos, uv = pos[:, ::-1, :].copy(), uv[:, ::-1, :].copy()
            ring = np.concatenate([ring[:1], ring[:0:-1]])
        # Pin only the cap on loose/wide/kimono/short sleeves; keep soft wrist pin only on fitted cuffed sleeves.
        is_cuffed = bool(getattr(sleeve, "is_cuffed", True)) and not bool(loose)
        wrist_pin = 0.35 if (is_cuffed and sleeve.length > sleeve.upper_len) else 0.0
        grid = append_fn(acc, name, uv, pos, pin_top=0.45, pin_bottom=wrist_pin)
        acc["cuff_verts"].extend(int(v) for v in grid[0])
        for a, b in chain(zip(grid[:, 0], grid[:, -1]), zip(grid[-1, :-1], ring)):
            acc["seam_pairs"].append((int(a), int(b)))
            acc["seam_verts"].extend((int(a), int(b)))


def draft_kimono_jacket(
    body_frame,
    *,
    fabric_preset=None,
    layer_order=None,
    ease_mm=None,
    hem_offset_mm=0.0,
    quad_density_cm=2.8,
    open_front=True,
):
    """Draft an all-quad kimono jacket with flat dropped shoulder cap, open miyatsukuchi vent & wide hanging sleeves."""
    import numpy as np
    from .cloth_fabric_library import FABRIC_LIBRARY
    from .garment_patterns_2d import DraftedPattern, _append_panel_grid, _orient_panel_outward
    from .garment_studio_spec import get_block_spec

    spec = get_block_spec("KIMONO_JACKET")
    eff_fabric = fabric_preset if (fabric_preset and fabric_preset in FABRIC_LIBRARY) else spec.default_fabric
    eff_layer = spec.default_layer if layer_order is None else int(layer_order)
    eff_ease_m = (spec.default_ease_mm if ease_mm is None else float(ease_mm)) * 0.001
    eff_hem_m = float(hem_offset_mm) * 0.001
    dens_m = max(0.012, float(quad_density_cm) * 0.01)
    layer_off_m = 0.004 + max(0, eff_layer - 1) * 0.0065

    h, cx, cy = float(body_frame.height), float(body_frame.center_x), float(body_frame.center_y)
    z_bot = max(body_frame.z_min + 0.08 * h, body_frame.z_min + spec.hem_ratio * h + eff_hem_m)
    z_top = min(body_frame.z_neck + 0.01 * h, body_frame.z_min + spec.top_ratio * h)
    if z_top - z_bot < 0.16 * h:
        z_bot = z_top - 0.20 * h
    z_span = z_top - z_bot

    n_rows = max(9, min(32, int(round(z_span / dens_m)) + 1))
    z_vals = np.linspace(z_bot, z_top, n_rows)
    _scx, _scy, srx, sry = body_frame.sample_slice(z_vals)
    rx = np.minimum(srx, body_frame.shoulder_half_x * 1.05) + eff_ease_m + layer_off_m
    ry = np.minimum(sry, body_frame.shoulder_half_x * 0.88) + eff_ease_m * 0.92 + layer_off_m
    half_arc = float(np.median(np.pi * 0.5 * (rx + ry)))
    n_cols = max(8, min(24, int(round(half_arc / dens_m)) + 1))

    sleeves = measure_sleeves(body_frame, False, eff_ease_m, layer_off_m, style="KIMONO", loose=True)
    # Split bodice side boundary into 3 zones:
    #   [0 .. side_end_r - 1]       : sewn lower side seam
    #   [side_end_r .. attach_r - 1]: OPEN underarm miyatsukuchi vent (prevents arm-raise torso yank!)
    #   [attach_r .. n_rows - 1]    : flat kimono sleeve shoulder attach
    attach_r = max(3, min(n_rows - 4, int(round(n_rows * 0.66))))
    vent_rows = max(2, min(attach_r - 2, int(round(0.11 / max(z_span / max(n_rows - 1, 1), 1e-4)))))
    side_end_r = max(2, attach_r - vent_rows)

    acc = {
        "n_verts": 0, "verts": [], "uvs": [], "pins": [], "quads": [], "panel_ids": [],
        "panel_names": [], "seam_pairs": [], "seam_verts": [], "hem_verts": [],
        "cuff_verts": [], "collar_verts": [], "pleat_verts": [], "vent_verts": [],
    }

    def _fill_kimono_bodice(th_arr, u0, u_w):
        nc = len(th_arr)
        pos = np.zeros((n_rows, nc, 3), dtype=np.float64)
        uv = np.zeros((n_rows, nc, 2), dtype=np.float64)
        su = np.clip((np.abs(np.cos(th_arr)) - 0.34) / 0.30, 0.0, 1.0)
        su = su * su * (3.0 - 2.0 * su)
        cth, sth = np.cos(th_arr), np.sin(th_arr)
        u_row = u0 + np.linspace(0.0, u_w, nc)
        for r in range(n_rows):
            t = r / float(n_rows - 1)
            top_u = max(0.0, (r - (n_rows - 3)) / 2.0)
            tu = top_u ** 1.35 if top_u > 0.0 else 0.0
            y_tap = 1.0 - 0.84 * tu * su
            pos[r, :, 0] = cx + rx[r] * cth
            pos[r, :, 1] = cy + ry[r] * y_tap * sth
            pos[r, :, 2] = z_vals[r] + 0.006 * tu * su
            uv[r, :, 0] = u_row
            uv[r, :, 1] = t * z_span
        pos, fl = _orient_panel_outward(pos, (cx, cy))
        if fl:
            uv = uv[:, ::-1, :].copy()
        return pos, uv, fl

    th_back = np.linspace(0.05 * math.pi, 0.95 * math.pi, n_cols)
    pos_b, uv_b, fl_b = _fill_kimono_bodice(th_back, 0.0, half_arc)
    g_back = _append_panel_grid(acc, "Back_Panel", uv_b, pos_b, pin_top=0.88)
    acc["hem_verts"].extend(int(v) for v in g_back[0, :])
    acc["collar_verts"].extend(int(v) for v in g_back[-1, :])

    u_off = half_arc + 0.05
    n_half = max(5, n_cols // 2 + 1)
    w_half = 0.50 * half_arc
    front_grids = []
    for si, (pname, a0, a1) in enumerate((
        ("Front_Left_Panel", -0.45 * math.pi, -0.05 * math.pi),
        ("Front_Right_Panel", -0.95 * math.pi, -0.55 * math.pi),
    )):
        th_f = np.linspace(a0, a1, n_half)
        pos_f, uv_f, fl_f = _fill_kimono_bodice(th_f, u_off + si * (w_half + 0.04), w_half)
        gf = _append_panel_grid(acc, pname, uv_f, pos_f, pin_top=0.88)
        acc["hem_verts"].extend(int(v) for v in gf[0, :])
        acc["collar_verts"].extend(int(v) for v in gf[-1, :])
        front_grids.append((gf, fl_f))

    b_px = g_back[:, -1 if fl_b else 0]
    b_nx = g_back[:, 0 if fl_b else -1]
    fl_grid, fl_flip = front_grids[0]
    fr_grid, fr_flip = front_grids[1]
    fl_side = fl_grid[:, 0 if fl_flip else -1]
    fr_side = fr_grid[:, -1 if fr_flip else 0]
    # Lower side seam strictly BELOW the open miyatsukuchi vent!
    for r in range(side_end_r):
        acc["seam_pairs"].append((int(fl_side[r]), int(b_px[r])))
        acc["seam_pairs"].append((int(fr_side[r]), int(b_nx[r])))
        acc["seam_verts"].extend((int(fl_side[r]), int(b_px[r]), int(fr_side[r]), int(b_nx[r])))
    # Record open underarm vent vertices (intentionally unsewn!).
    for r in range(side_end_r, attach_r):
        acc["vent_verts"].extend((int(fl_side[r]), int(b_px[r]), int(fr_side[r]), int(b_nx[r])))
    # Flat kimono shoulder seams (outer half of top edge).
    sh_n = max(2, n_half // 2)
    for k in range(sh_n):
        acc["seam_pairs"].append((int(fl_grid[-1, (-1 - k) if not fl_flip else k]), int(g_back[-1, (-1 - k) if fl_b else k])))
        acc["seam_pairs"].append((int(fr_grid[-1, k if not fr_flip else (-1 - k)]), int(g_back[-1, k if fl_b else (-1 - k)])))

    # Flat kimono armhole rings strictly above the open vent!
    arm_l = np.concatenate([[fl_side[attach_r - 1]], fl_side[attach_r:-1], [fl_side[-1]], b_px[attach_r:-1][::-1]])
    arm_r = np.concatenate([[fr_side[attach_r - 1]], fr_side[attach_r:-1], [fr_side[-1]], b_nx[attach_r:-1][::-1]])

    # Build wide hanging kimono sleeves (wrist_pin = 0.0, deep hanging tamoto drop, near-square rows).
    bodice_v = np.vstack(acc["verts"])
    u_cur = u_off + 2.0 * (w_half + 0.04) + 0.04
    for sname, sign, sleeve, ring in zip(("Kimono_Sleeve_Left", "Kimono_Sleeve_Right"), (1.0, -1.0), sleeves, (arm_l, arm_r)):
        n_sr = compute_sleeve_row_count(sleeve, len(ring), dens_m)
        pos_s, rad_s, dist_s = _sweep(sleeve, sign, bodice_v[ring], n_sr)
        # Deep hanging rectangular kimono bag (tamoto) beneath the arm axis!
        ang = np.linspace(0.0, math.tau, len(ring) + 1)
        hang_profile = np.maximum(0.0, np.cos(ang)) ** 1.4  # peaks at bottom (-up) of sleeve
        bag_drop = np.clip(dist_s[:, 0] / max(sleeve.length, 0.1), 0.12, 1.0) * min(0.16, 0.095 * h)
        pos_s[:, :, 2] -= bag_drop[:, None] * hang_profile[None, :]
        uv_s = np.empty((*pos_s.shape[:2], 2), dtype=np.float64)
        w_s = math.tau * float(rad_s.max()) + 0.12
        uv_s[:, :, 0] = u_cur + np.linspace(0.0, w_s, len(ring) + 1)[None, :]
        uv_s[:, :, 1] = sleeve.length - dist_s
        u_cur += w_s + 0.05
        if sign < 0.0:
            pos_s, uv_s = pos_s[:, ::-1, :].copy(), uv_s[:, ::-1, :].copy()
            ring_s = np.concatenate([ring[:1], ring[:0:-1]])
        else:
            ring_s = ring
        # Pin ONLY the shoulder cap (pin_bottom = 0.0 so wide kimono cuff drapes freely!).
        g_slv = _append_panel_grid(acc, sname, uv_s, pos_s, pin_top=0.45, pin_bottom=0.0)
        acc["cuff_verts"].extend(int(v) for v in g_slv[0])
        for a, b in chain(zip(g_slv[:, 0], g_slv[:, -1]), zip(g_slv[-1, :-1], ring_s)):
            acc["seam_pairs"].append((int(a), int(b)))
            acc["seam_verts"].extend((int(a), int(b)))

    verts_3d = np.vstack(acc["verts"]).astype(np.float64)
    orient = getattr(body_frame, "orient", None)
    if orient is not None and not orient.is_canonical:
        verts_3d = orient.from_canonical(verts_3d)
    draft = DraftedPattern(
        block=spec.key, fabric_preset=eff_fabric, layer_order=eff_layer,
        verts_3d=verts_3d, uv_2d_metric=np.vstack(acc["uvs"]).astype(np.float64),
        quads=np.asarray(acc["quads"], dtype=np.int32).reshape(-1, 4),
        panel_ids=np.asarray(acc["panel_ids"], dtype=np.int32),
        panel_names=tuple(acc["panel_names"]),
        seam_pairs=np.asarray(acc["seam_pairs"], dtype=np.int32).reshape(-1, 2),
        seam_verts=sorted(set(acc["seam_verts"])),
        hem_verts=sorted(set(acc["hem_verts"])),
        cuff_verts=sorted(set(acc["cuff_verts"])),
        collar_verts=sorted(set(acc["collar_verts"])),
        pleat_verts=sorted(set(acc["pleat_verts"])),
        pin_weights=np.concatenate(acc["pins"]).astype(np.float64),
    )
    draft.vent_verts = sorted(set(acc["vent_verts"]))
    return draft
