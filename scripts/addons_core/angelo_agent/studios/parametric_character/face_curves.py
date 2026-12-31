# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Track 2 — Art-Traced Parametric 2D Face Curves & Idol Pupil Shapes (pure NumPy + lazy bpy).

Projects millimeter 2D polylines onto a clean-quad anime head BVH as twist-free, skin-cleared
all-quad 3D ribbons, plus all-quad emissive stylized pupil accents (``STAR``, ``HEART``,
``DIAMOND``) — bound strictly to surface-projected curve vertices with exact world transforms.
"""

import math

from . import anchors as bary_anchors
from .spec import generate_face_curve_preset


def sample_pupil_polygon_2d(pupil_shape, radius, n_pts=20):
    """Return even-count closed 2D ``[(u, v), ...]`` polygon points for ``CIRCLE``/``STAR``/``HEART``/``DIAMOND``."""
    shape = str(pupil_shape or "CIRCLE").strip().upper()
    r = max(1e-4, float(radius))
    if shape == "STAR":
        pts = []
        for i in range(10):
            ang = math.pi * 0.5 + (2.0 * math.pi * i) / 10.0
            rad = r if (i % 2 == 0) else 0.44 * r
            pts.append((rad * math.cos(ang), rad * math.sin(ang)))
        return pts
    if shape == "HEART":
        pts = []
        steps = max(16, int(n_pts) + (int(n_pts) % 2))
        for i in range(steps):
            t = (2.0 * math.pi * i) / steps
            hx = 16.0 * (math.sin(t) ** 3)
            hz = 13.0 * math.cos(t) - 5.0 * math.cos(2.0 * t) - 2.0 * math.cos(3.0 * t) - math.cos(4.0 * t)
            pts.append((r * (hx / 16.5), r * ((hz + 2.0) / 16.5)))
        return pts
    if shape == "DIAMOND":
        return [(0.0, r * 1.15), (r * 0.78, 0.0), (0.0, -r * 1.15), (-r * 0.78, 0.0)]
    steps = max(12, int(n_pts) + (int(n_pts) % 2))
    return [(r * math.cos(2.0 * math.pi * i / steps), r * math.sin(2.0 * math.pi * i / steps)) for i in range(steps)]


def _catmull_rom_resample(pts_2d, subdivs_per_seg=4):
    """Smoothly resample a 2D millimeter polyline with clamped Catmull-Rom interpolation."""
    dedup = []
    for p in pts_2d:
        pt = (float(p[0]), float(p[1]))
        if not dedup or math.hypot(pt[0] - dedup[-1][0], pt[1] - dedup[-1][1]) > 1e-6:
            dedup.append(pt)
    n = len(dedup)
    if n <= 2:
        if n < 2:
            return dedup
        p0, p1 = dedup[0], dedup[1]
        return [
            (p0[0] + (p1[0] - p0[0]) * (k / subdivs_per_seg), p0[1] + (p1[1] - p0[1]) * (k / subdivs_per_seg))
            for k in range(subdivs_per_seg + 1)
        ]
    out = []
    for i in range(n - 1):
        p0 = dedup[max(0, i - 1)]
        p1 = dedup[i]
        p2 = dedup[i + 1]
        p3 = dedup[min(n - 1, i + 2)]
        for k in range(subdivs_per_seg):
            t = k / float(subdivs_per_seg)
            t2, t3 = t * t, t * t * t
            x = 0.5 * (
                (2.0 * p1[0]) + (-p0[0] + p2[0]) * t
                + (2.0 * p0[0] - 5.0 * p1[0] + 4.0 * p2[0] - p3[0]) * t2
                + (-p0[0] + 3.0 * p1[0] - 3.0 * p2[0] + p3[0]) * t3
            )
            z = 0.5 * (
                (2.0 * p1[1]) + (-p0[1] + p2[1]) * t
                + (2.0 * p0[1] - 5.0 * p1[1] + 4.0 * p2[1] - p3[1]) * t2
                + (-p0[1] + 3.0 * p1[1] - 3.0 * p2[1] + p3[1]) * t3
            )
            out.append((x, z))
    out.append(dedup[-1])
    return out


def resolve_face_curves(params):
    """Merge optional ``face_curve_preset`` (landmark-anchored) with custom ``face_curves_mm``."""
    preset = str(params.get("face_curve_preset") or "NONE").strip().upper()
    eye_scale = float(params.get("eye_scale", 1.0))
    curves = [dict(c, _from_preset=True) for c in generate_face_curve_preset(preset, eye_scale=eye_scale)]
    custom = params.get("face_curves_mm") or ()
    if custom:
        curves.extend(dict(c, _from_preset=False) for c in custom)
    return curves


def overridden_face_roles(params):
    """Return set of procedural roles replaced by ``face_curve_preset`` or custom ``face_curves_mm``."""
    return {str(c.get("role") or "").upper() for c in resolve_face_curves(params) if len(c.get("points_mm") or ()) >= 2}


def _add_continuous_ribbon(bm, bvh, head_c, head_ry, pts_xz, widths, depth_t, offset_m, uv_layer, mat_idx, vset):
    """All-quad face ribbon with parallel-transported frame (no twist) and skin-safe depth clamp."""
    from ...anime_char_eyes import _project_face_with_normal

    n = len(pts_xz)
    if n < 2:
        return 0
    # Clamp back extrusion strictly <= 85% of offset_m so the back face never dips inside the skin.
    safe_depth = max(1e-5, min(float(depth_t), float(offset_m) * 0.85))
    front_top, front_bot, back_top, back_bot = [], [], [], []
    prev_n = None
    for i, ((x, z), w) in enumerate(zip(pts_xz, widths)):
        if i == 0:
            dx, dz = pts_xz[1][0] - x, pts_xz[1][1] - z
        elif i == n - 1:
            dx, dz = x - pts_xz[i - 1][0], z - pts_xz[i - 1][1]
        else:
            dx, dz = pts_xz[i + 1][0] - pts_xz[i - 1][0], pts_xz[i + 1][1] - pts_xz[i - 1][1]
        seg_l = max(math.hypot(dx, dz), 1e-6)
        nx, nz = -dz / seg_l, dx / seg_l
        if prev_n is None:
            if nz < 0.0:
                nx, nz = -nx, -nz
        elif nx * prev_n[0] + nz * prev_n[1] < 0.0:
            nx, nz = -nx, -nz
        prev_n = (nx, nz)
        hw = max(0.5 * w, 5e-5)
        p_t, out_t = _project_face_with_normal(bvh, x + nx * hw, z + nz * hw, head_c, head_ry, offset_m)
        p_b, out_b = _project_face_with_normal(bvh, x - nx * hw, z - nz * hw, head_c, head_ry, offset_m)
        vt, vb = bm.verts.new(p_t), bm.verts.new(p_b)
        vtb, vbb = bm.verts.new(p_t - out_t * safe_depth), bm.verts.new(p_b - out_b * safe_depth)
        vset.update((vt, vb, vtb, vbb))
        front_top.append(vt)
        front_bot.append(vb)
        back_top.append(vtb)
        back_bot.append(vbb)

    faces_added = 0
    for i in range(n - 1):
        u0, u1 = i / float(n - 1), (i + 1) / float(n - 1)
        for q in (
            (front_bot[i], front_bot[i + 1], front_top[i + 1], front_top[i]),
            (front_top[i], front_top[i + 1], back_top[i + 1], back_top[i]),
            (back_bot[i + 1], back_bot[i], front_bot[i], front_bot[i + 1]),
            (back_top[i], back_top[i + 1], back_bot[i + 1], back_bot[i]),
        ):
            f = bm.faces.new(q)
            f.material_index = mat_idx
            for lp, uv in zip(f.loops, ((u0, 0.0), (u1, 0.0), (u1, 1.0), (u0, 1.0))):
                lp[uv_layer].uv = uv
            faces_added += 1
    for q in ((front_bot[0], front_top[0], back_top[0], back_bot[0]),
              (front_top[-1], front_bot[-1], back_bot[-1], back_top[-1])):
        f = bm.faces.new(q)
        f.material_index = mat_idx
        for lp in f.loops:
            lp[uv_layer].uv = (0.5, 0.5)
        faces_added += 1
    return faces_added


def _preset_anchor_xz(role, lm, head_c, scale_m):
    """Compute landmark-aligned anchor offset ``(dx, dz)`` so presets seat on Chibi/Shonen/Shojo heads."""
    el = lm.get("eye_l") or [head_c.x + 0.031 * scale_m, head_c.y, head_c.z]
    bl = lm.get("brow_l") or [el[0], el[1], el[2] + 0.025 * scale_m]
    mc = lm.get("mouth_center") or [head_c.x, head_c.y, head_c.z - 0.052 * scale_m]
    # Canonical preset anchor centers (in meters at scale_m=1.0) from spec.generate_face_curve_preset:
    if role in ("UPPER_LASH", "LOWER_LASH", "CREASE", "IRIS_RING"):
        return (float(el[0]) - head_c.x) - 0.032 * scale_m, (float(el[2]) - head_c.z) - 0.002 * scale_m
    if role == "BROW":
        return (float(bl[0]) - head_c.x) - 0.033 * scale_m, (float(bl[2]) - head_c.z) - 0.028 * scale_m
    if role == "MOUTH":
        return (float(mc[0]) - head_c.x), (float(mc[2]) - head_c.z) + 0.052 * scale_m
    if role == "BLUSH_ARC":
        return (float(el[0]) - head_c.x) - 0.032 * scale_m, (0.55 * float(el[2]) + 0.45 * float(mc[2]) - head_c.z) + 0.024 * scale_m
    return 0.0, 0.0


def _add_quad_pupil_accent(bm, bvh, head_c, head_ry, cx_e, cz_e, poly_2d, offset_m, uv_layer, mat_idx, vset):
    """Tessellate a closed 2D pupil polygon into 100% ALL-QUAD rings (0 triangles) with full UVs."""
    from ...anime_char_eyes import _project_face_with_normal

    n_r = len(poly_2d)
    if n_r < 4:
        return 0
    if n_r % 2 == 1:
        poly_2d = list(poly_2d) + [poly_2d[-1]]
        n_r = len(poly_2d)
    r_max = max(max(math.hypot(px, pz) for px, pz in poly_2d), 1e-5)
    outer_v, inner_v = [], []
    for px, pz in poly_2d:
        po, _no = _project_face_with_normal(bvh, cx_e + px, cz_e + pz, head_c, head_ry, offset_m)
        pi, _ni = _project_face_with_normal(bvh, cx_e + 0.35 * px, cz_e + 0.35 * pz, head_c, head_ry, offset_m)
        vo, vi = bm.verts.new(po), bm.verts.new(pi)
        vset.update((vo, vi))
        outer_v.append(vo)
        inner_v.append(vi)

    faces = 0
    # Outer ring quads.
    for i in range(n_r):
        j = (i + 1) % n_r
        f = bm.faces.new((inner_v[i], outer_v[i], outer_v[j], inner_v[j]))
        f.material_index = mat_idx
        for lp, (px, pz) in zip(f.loops, (
            (0.35 * poly_2d[i][0], 0.35 * poly_2d[i][1]), poly_2d[i], poly_2d[j],
            (0.35 * poly_2d[j][0], 0.35 * poly_2d[j][1]),
        )):
            lp[uv_layer].uv = (0.5 + 0.45 * px / r_max, 0.5 + 0.45 * pz / r_max)
        faces += 1
    # Inner cap: stitch opposing pairs of the even inner ring into quads (100% quad core!).
    if n_r == 4:
        f = bm.faces.new((inner_v[0], inner_v[1], inner_v[2], inner_v[3]))
        f.material_index = mat_idx
        for lp in f.loops:
            lp[uv_layer].uv = (0.5, 0.5)
        faces += 1
    else:
        half = n_r // 2
        # Fan of quads from inner_v[0]..inner_v[half] paired across the center.
        for k in range(half - 1):
            a = inner_v[k]
            b = inner_v[k + 1]
            c = inner_v[(n_r - 1 - k) % n_r]
            d = inner_v[(n_r - k) % n_r]
            if len({a, b, c, d}) == 4:
                f = bm.faces.new((a, b, c, d))
                f.material_index = mat_idx
                for lp in f.loops:
                    lp[uv_layer].uv = (0.5, 0.5)
                faces += 1
    return faces


def add_art_traced_face_curves_to_bmesh(
    bm, bvh, lm, params, uv_layer, vgroups, role_mat_indices, *, custom_color_slot_fn=None,
):
    """Project art-traced 2D face curves & all-quad emissive stylized pupils onto ``bm``."""
    from mathutils import Vector

    curves = resolve_face_curves(params)
    head_c = Vector(lm["head_center"])
    head_radii = lm.get("head_radii", [0.10, 0.11, 0.12])
    head_ry = float(head_radii[1])
    scale_m = float(head_radii[0]) / 0.100

    curves_built = 0
    for c in curves:
        role = str(c.get("role") or "UPPER_LASH").upper()
        pts_mm = c.get("points_mm") or ()
        if len(pts_mm) < 2:
            continue
        dense = _catmull_rom_resample([(float(p[0]), float(p[1])) for p in pts_mm], subdivs_per_seg=4)
        if len(dense) < 2:
            continue
        is_preset = bool(c.get("_from_preset", False))
        unit_scale = scale_m if is_preset else (head_ry / 0.110)
        w_m = max(0.0002 * unit_scale, float(c.get("width_mm", 2.2)) * 0.001 * unit_scale)
        taper = max(0.0, min(0.92, float(c.get("taper", 0.72))))
        d_m = max(0.00015 * unit_scale, float(c.get("depth_mm", 1.4)) * 0.001 * unit_scale)
        off_m = max(0.0002 * unit_scale, float(c.get("offset_mm", 1.8)) * 0.001 * unit_scale)
        mirror = bool(c.get("mirror_x", True))
        if c.get("color") is not None and custom_color_slot_fn is not None:
            mat_idx = int(custom_color_slot_fn(role, c["color"]))
        else:
            mat_idx = int(role_mat_indices.get(role, role_mat_indices.get("DEFAULT", 2)))
        vset = vgroups.setdefault("angelo_face_curves", set())
        anc_dx, anc_dz = _preset_anchor_xz(role, lm, head_c, scale_m) if is_preset else (0.0, 0.0)

        for sgn in ((1.0, -1.0) if mirror else (1.0,)):
            pts_xz = [
                (head_c.x + sgn * (px * 0.001 * unit_scale + anc_dx), head_c.z + (pz * 0.001 * unit_scale + anc_dz))
                for px, pz in dense
            ]
            n_p = len(pts_xz)
            widths = [
                w_m * (1.0 - taper + taper * math.sin(math.pi * (i / float(max(1, n_p - 1)))))
                for i in range(n_p)
            ]
            _add_continuous_ribbon(bm, bvh, head_c, head_ry, pts_xz, widths, d_m, off_m, uv_layer, mat_idx, vset)
            curves_built += 1

    pupil_shape = str(params.get("pupil_shape") or "CIRCLE").strip().upper()
    pupil_accents = 0
    if pupil_shape in ("STAR", "HEART", "DIAMOND"):
        scale = float(params.get("eye_scale", 1.0))
        eye_h = float(lm["eye_size"][1]) * scale
        poly_2d = sample_pupil_polygon_2d(pupil_shape, eye_h * 0.22)
        mat_idx = int(role_mat_indices.get("PUPIL_STAR", 9))
        vset = vgroups.setdefault("angelo_face_curves", set())
        pupil_off = 0.0018 * (head_ry / 0.110)
        for side in (1, -1):
            ec = Vector(lm["eye_l"] if side == 1 else lm["eye_r"])
            cx_e = ec.x
            cz_e = ec.z + 0.065 * eye_h  # Exact iris center matching anime_char_eyes._add_eye_pair!
            _add_quad_pupil_accent(bm, bvh, head_c, head_ry, cx_e, cz_e, poly_2d, pupil_off, uv_layer, mat_idx, vset)
            pupil_accents += 1

    return {"face_curves_built": int(curves_built), "pupil_shape": pupil_shape, "pupil_accents": int(pupil_accents)}


def anchor_eye_kit_to_head(kit_obj, head_obj, *, host_name=None, subset_indices=None):
    """Bind surface-projected face curve vertices of ``kit_obj`` using exact committed world matrix."""
    if kit_obj is None or head_obj is None or kit_obj.type != "MESH" or head_obj.type != "MESH":
        return None
    # kit_obj is parented to head_obj with identity local transform -> its committed world matrix equals head_obj.matrix_world.
    return bary_anchors.bind_object_to_host_triangles(
        kit_obj, head_obj, rigid_group=False, role="FACE_CURVES",
        host_name=host_name, anchored_world_matrix=head_obj.matrix_world, subset_indices=subset_indices,
    )
