# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Track 3A — Co-Parameterized Multi-Tier Pleated Bell Skirt Generator (pure NumPy + lazy bpy).

Constructs 2–5 coaxial nested skirt tiers with verified zero 3D inter-tier triangle intersections,
continuous per-row metric UVs (including closed-ring seam continuity), distinct per-tier materials,
and full Garment Studio metadata (``angelo_multitier_skirt_v1`` + ``angelo_garment_pattern``).
"""

import json
import math

from .anchors import ensure_param_uid, resolve_live_name
from .multitier_clearance import (  # noqa: F401
    _tri_tri_intersect_3d,
    verify_multitier_clearance_3d,
)
from .spec import MULTITIER_SKIRT_META_PROP, resolve_skirt_tiers
from ..yarn_tailoring.pleats import _cell_profile, _orient_folded_panel_outward


def _sample_body_waist_hip(body_verts):
    """Extract upright waist/hip elliptical bell reference frame from world-space ``body_verts``."""
    import numpy as np

    v = np.asarray(body_verts, dtype=np.float64)
    z_min, z_max = float(v[:, 2].min()), float(v[:, 2].max())
    h = max(z_max - z_min, 0.25)
    cx, cy = float(np.median(v[:, 0])), float(np.median(v[:, 1]))

    def _slice_radii(zr, fallback_rx, fallback_ry):
        zc = z_min + zr * h
        band = v[np.abs(v[:, 2] - zc) <= 0.03 * h]
        core = band[np.abs(band[:, 0] - cx) <= 0.24 * h]
        pts = core if len(core) >= 6 else band
        if len(pts) < 4:
            return cx, cy, fallback_rx, fallback_ry
        rx = max(0.04 * h, 0.5 * float(np.ptp(pts[:, 0])))
        ry = max(0.035 * h, 0.5 * float(np.ptp(pts[:, 1])))
        return (
            float(0.5 * (pts[:, 0].min() + pts[:, 0].max())),
            float(0.5 * (pts[:, 1].min() + pts[:, 1].max())),
            rx, ry,
        )

    wx, wy, rx_w, ry_w = _slice_radii(0.625, 0.075 * h, 0.058 * h)
    hx, hy, rx_h, ry_h = _slice_radii(0.535, 0.105 * h, 0.076 * h)
    return {
        "z_min": z_min, "z_max": z_max, "height": h,
        "z_waist": z_min + 0.625 * h, "z_hip": z_min + 0.535 * h,
        "wx": wx, "wy": wy, "hx": hx, "hy": hy,
        "rx_waist": rx_w, "ry_waist": ry_w,
        "rx_hip": max(rx_w + 0.012, rx_h), "ry_hip": max(ry_w + 0.010, ry_h),
    }


def _tier_profile_cols(p_style, n_cells, a0, d_theta, arc_rad, depth, closed_ring):
    """Return circumferential ``(th_arr, lr_arr)`` subdividing wide angular steps to eliminate chord sag."""
    import numpy as np

    th_cols, lr_cols = [], []
    if str(p_style).upper() == "WAVE":
        n_steps = max(24, n_cells * 6)
        for i in range(n_steps if closed_ring else n_steps + 1):
            t = i / float(n_steps)
            th = a0 + t * arc_rad
            th_cols.append(th)
            lr_cols.append(0.5 + 0.5 * math.cos(2.0 * math.pi * n_cells * t))
        return np.asarray(th_cols, dtype=np.float64), np.asarray(lr_cols, dtype=np.float64)

    for ci in range(n_cells):
        ths, lrs, _crs = _cell_profile(p_style, ci, a0 + ci * d_theta, d_theta, depth, 0.0, 0.5, 1.0)
        th_cols.extend(ths)
        lr_cols.extend(lrs)
    if not closed_ring:
        th_cols.append(a0 + arc_rad)
        lr_cols.append(lr_cols[-1])

    max_step = math.radians(16.0)
    sub_th, sub_lr = [], []
    n_raw = len(th_cols)
    for i in range(n_raw):
        t0, l0 = th_cols[i], lr_cols[i]
        sub_th.append(t0)
        sub_lr.append(l0)
        if i + 1 < n_raw:
            t1, l1 = th_cols[i + 1], lr_cols[i + 1]
        elif closed_ring:
            t1, l1 = th_cols[0] + arc_rad, lr_cols[0]
        else:
            continue
        dt = abs(t1 - t0)
        if dt > max_step:
            n_sub = int(math.ceil(dt / max_step))
            for k in range(1, n_sub):
                u = k / float(n_sub)
                sub_th.append(t0 + (t1 - t0) * u)
                sub_lr.append(l0 + (l1 - l0) * u)
    return np.asarray(sub_th, dtype=np.float64), np.asarray(sub_lr, dtype=np.float64)


def _build_tiers_pass(frame, tiers, base_len_m, ease_m, gap_m, extra_gap_m=0.0):
    """Build all tier arrays with per-row radial clearance & continuous per-row metric UVs."""
    import numpy as np

    h, z_waist, z_hip = frame["height"], frame["z_waist"], frame["z_hip"]
    all_verts, all_faces, all_face_uvs, all_face_mats = [], [], [], []
    waist_pins, spring_weights, tier_reports, tier_meshes = [], [], [], []
    u_cursor, v_offset = 0.0, 0
    prev_outer_profile = None

    for t_idx, tier in enumerate(tiers):
        t_len = max(0.10, base_len_m * float(tier["length_scale"]))
        z_bot = max(frame["z_min"] + 0.06 * h, z_waist - t_len)
        z_span = max(0.08, z_waist - z_bot)
        n_rows = max(7, min(14, int(round(z_span / 0.032)) + 1))
        z_vals = np.linspace(z_bot, z_waist, n_rows)

        hip_t = np.clip((z_waist - z_vals) / max(1e-5, z_waist - z_hip), 0.0, 1.0)
        hip_t = hip_t * hip_t * (3.0 - 2.0 * hip_t)
        cx_row = frame["wx"] + (frame["hx"] - frame["wx"]) * hip_t
        cy_row = frame["wy"] + (frame["hy"] - frame["wy"]) * hip_t

        p_style = tier["pleat_style"]
        p_count = int(tier["pleat_count"])
        depth = float(tier["pleat_depth_ratio"])
        arc_deg = float(tier["arc_deg"])
        flare_m = (0.085 + 0.018 * t_idx) * float(tier["flare_scale"])

        arc_rad = math.radians(max(60.0, min(360.0, arc_deg)))
        closed_ring = arc_deg >= 359.5
        n_cells = max(3, int(round(p_count * (arc_rad / (2.0 * math.pi)))))
        d_theta = arc_rad / float(n_cells)
        a0 = -math.pi if closed_ring else -0.75 * math.pi

        th_arr, lr_arr = _tier_profile_cols(p_style, n_cells, a0, d_theta, arc_rad, depth, closed_ring)
        n_cols = len(th_arr)
        if n_cols >= 2:
            dths = np.abs(np.diff(th_arr))
            if closed_ring:
                dths = np.append(dths, abs((th_arr[0] + arc_rad) - th_arr[-1]))
            max_edge_dth = float(dths.max())
        else:
            max_edge_dth = d_theta

        pleat_h_waist = max(0.008 + 0.005 * depth, 0.010)
        pleat_h_hem = max(0.016 + 0.014 * depth, pleat_h_waist + 0.008)

        pos = np.zeros((n_rows, n_cols, 3), dtype=np.float64)
        outer_extra_row = np.zeros(n_rows, dtype=np.float64)
        eff_gap = gap_m + extra_gap_m

        for r in range(n_rows):
            t_v = r / float(n_rows - 1)
            below = float(np.clip((z_hip - z_vals[r]) / max(1e-5, z_hip - z_bot), 0.0, 1.0))
            body_rx = frame["rx_waist"] + hip_t[r] * (frame["rx_hip"] - frame["rx_waist"])
            body_ry = frame["ry_waist"] + hip_t[r] * (frame["ry_hip"] - frame["ry_waist"])
            base_extra = ease_m + 0.005 + (0.007 * (1.0 - t_v)) + flare_m * below
            if prev_outer_profile is not None:
                prev_z, prev_out = prev_outer_profile
                prev_r_at_z = float(np.interp(z_vals[r], prev_z, prev_out))
                max_est_r = max(body_rx, body_ry) + max(base_extra, prev_r_at_z + eff_gap)
                chord_sag = max_est_r * (1.0 - math.cos(0.5 * max_edge_dth))
                base_extra = max(base_extra, prev_r_at_z + eff_gap + chord_sag + 0.0015)

            ph = pleat_h_waist + (pleat_h_hem - pleat_h_waist) * ((1.0 - t_v) ** 0.85)
            rad_off = lr_arr * ph
            rx_r = body_rx + base_extra
            ry_r = body_ry + base_extra
            pos[r, :, 0] = cx_row[r] + (rx_r + rad_off) * np.cos(th_arr)
            pos[r, :, 1] = cy_row[r] + (ry_r + rad_off) * np.sin(th_arr)
            pos[r, :, 2] = z_vals[r]
            outer_extra_row[r] = base_extra + float(rad_off.max())

        pos, _fl = _orient_folded_panel_outward(pos, (frame["wx"], frame["wy"]))

        uv_cols = n_cols + (1 if closed_ring else 0)
        uv = np.zeros((n_rows, uv_cols, 2), dtype=np.float64)
        v_arc = np.zeros(n_rows, dtype=np.float64)
        for r in range(1, n_rows):
            v_arc[r] = v_arc[r - 1] + float(np.mean(np.linalg.norm(pos[r] - pos[r - 1], axis=1)))
        max_u_span = 0.0
        for r in range(n_rows):
            segs = np.linalg.norm(pos[r, 1:, :2] - pos[r, :-1, :2], axis=1)
            u_row = np.concatenate([[0.0], np.cumsum(segs)])
            if closed_ring:
                seg_close = float(np.linalg.norm(pos[r, 0, :2] - pos[r, -1, :2]))
                u_row = np.append(u_row, u_row[-1] + seg_close)
            uv[r, :, 0] = u_cursor + u_row
            uv[r, :, 1] = v_arc[r]
            max_u_span = max(max_u_span, float(u_row[-1]))
        u_cursor += max_u_span + 0.04

        flat_v = pos.reshape(-1, 3)
        all_verts.append(flat_v)
        for r in range(n_rows):
            t_v = r / float(n_rows - 1)
            pin_w = 1.0 if r == n_rows - 1 else (0.45 if r == n_rows - 2 else 0.0)
            spr_w = max(0.0, min(1.0, (1.0 - t_v) ** 1.15))
            for _c in range(n_cols):
                waist_pins.append(pin_w)
                spring_weights.append(spr_w)

        tier_local_quads = []
        c_limit = n_cols if closed_ring else (n_cols - 1)
        for r in range(n_rows - 1):
            for c in range(c_limit):
                cn = (c + 1) % n_cols
                u_next = c + 1
                i00 = v_offset + r * n_cols + c
                i01 = v_offset + r * n_cols + cn
                i11 = v_offset + (r + 1) * n_cols + cn
                i10 = v_offset + (r + 1) * n_cols + c
                all_faces.append((i00, i01, i11, i10))
                tier_local_quads.append((r * n_cols + c, r * n_cols + cn, (r + 1) * n_cols + cn, (r + 1) * n_cols + c))
                all_face_uvs.append((
                    (float(uv[r, c, 0]), float(uv[r, c, 1])),
                    (float(uv[r, u_next, 0]), float(uv[r, u_next, 1])),
                    (float(uv[r + 1, u_next, 0]), float(uv[r + 1, u_next, 1])),
                    (float(uv[r + 1, c, 0]), float(uv[r + 1, c, 1])),
                ))
                all_face_mats.append(t_idx)

        tier_meshes.append((flat_v, tier_local_quads))
        tier_reports.append({
            "index": t_idx,
            "name": tier["name"],
            "pleat_style": p_style,
            "pleat_count": n_cells,
            "arc_deg": arc_deg,
            "length_mm": round(z_span * 1000.0, 1),
            "inner_radius_hem_mm": round((frame["rx_hip"] + outer_extra_row[0] - pleat_h_hem) * 1000.0, 1),
            "outer_radius_hem_mm": round((frame["rx_hip"] + outer_extra_row[0]) * 1000.0, 1),
            "color": list(tier["color"]),
        })
        prev_outer_profile = (z_vals, outer_extra_row)
        v_offset += n_rows * n_cols

    verts_arr = np.vstack(all_verts) if all_verts else np.zeros((0, 3), dtype=np.float64)
    return {
        "verts": verts_arr, "faces": all_faces, "face_uvs": all_face_uvs,
        "face_mat_indices": all_face_mats, "waist_pins": waist_pins,
        "spring_hem_weights": spring_weights, "tier_reports": tier_reports,
        "tier_meshes": tier_meshes,
    }


def generate_multitier_skirt_geometry(
    body_verts, *, tier_preset="IDOL_4_TIER", tier_count=None, pleat_count=12,
    pleat_style="KNIFE", pleat_depth_ratio=None, tier_radial_gap_mm=8.0,
    base_length_mm=340.0, ease_mm=12.0, tier_colors=None,
):
    """Build multi-tier skirt arrays verified free of 3D inter-tier triangle intersections."""
    tiers = resolve_skirt_tiers(
        tier_preset=tier_preset, tier_count=tier_count, pleat_count=pleat_count,
        pleat_style=pleat_style, tier_colors=tier_colors,
    )
    if not tiers:
        raise ValueError("resolve_skirt_tiers produced 0 tiers; pass a tier_preset or tier_count >= 2")
    if pleat_depth_ratio is not None:
        pd = max(0.15, min(0.95, float(pleat_depth_ratio)))
        for t in tiers:
            t["pleat_depth_ratio"] = pd

    frame = _sample_body_waist_hip(body_verts)
    h = frame["height"]
    base_len_m = max(0.10, min(0.85 * h, float(340.0 if base_length_mm is None else base_length_mm) * 0.001))
    ease_m = max(0.0, float(12.0 if ease_mm is None else ease_mm) * 0.001)
    gap_m = max(0.003, min(0.030, float(8.0 if tier_radial_gap_mm is None else tier_radial_gap_mm) * 0.001))

    best = None
    for extra_mm in (0.0, 2.0, 5.0):
        cand = _build_tiers_pass(frame, tiers, base_len_m, ease_m, gap_m, extra_gap_m=extra_mm * 0.001)
        check = verify_multitier_clearance_3d(cand["tier_meshes"])
        cand["inter_tier_intersections"] = check["inter_tier_intersections"]
        cand["min_inter_tier_gap_mm"] = check["min_inter_tier_gap_mm"] if check["min_inter_tier_gap_mm"] is not None else round(gap_m * 1000.0, 2)
        best = cand
        if check["inter_tier_intersections"] == 0:
            break
    if best["inter_tier_intersections"] > 0:
        raise ValueError(
            f"Multi-tier skirt failed 3D crossing check ({best['inter_tier_intersections']} intersections); increase tier_radial_gap_mm"
        )
    best.pop("tier_meshes", None)
    return best


def _create_tier_material(name, rgba, *, context=None):
    import bpy

    mat = bpy.data.materials.new(name=name[:63])
    if context is not None and hasattr(context, "track_id"):
        context.track_id(mat)
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None) if nt is not None else None
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = tuple(rgba[:4])
        if "Roughness" in bsdf.inputs:
            bsdf.inputs["Roughness"].default_value = 0.58
        if "Sheen Weight" in bsdf.inputs:
            bsdf.inputs["Sheen Weight"].default_value = 0.35
    mat.diffuse_color = tuple(rgba[:4])
    return mat


def build_multitier_skirt_object(
    body_obj, scene, *, target_obj=None, name="MultiTier_Pleated_Skirt",
    tier_preset="IDOL_4_TIER", tier_count=None, pleat_count=12, pleat_style="KNIFE",
    pleat_depth_ratio=None, tier_radial_gap_mm=8.0, base_length_mm=340.0,
    ease_mm=12.0, tier_colors=None, fabric_preset=None, layer_order=0, context=None,
):
    """Build or update a Blender multi-tier pleated bell skirt fitted around ``body_obj``."""
    import bmesh
    import bpy
    import numpy as np

    if body_obj is None or body_obj.type != "MESH" or body_obj.data is None:
        raise ValueError("Multi-tier skirt requires a valid MESH body_object")

    n_b = len(body_obj.data.vertices)
    co = np.empty(n_b * 3, dtype=np.float64)
    body_obj.data.vertices.foreach_get("co", co)
    mw = np.asarray(body_obj.matrix_world, dtype=np.float64)
    body_w = co.reshape(n_b, 3) @ mw[:3, :3].T + mw[:3, 3]

    geom = generate_multitier_skirt_geometry(
        body_w, tier_preset=tier_preset, tier_count=tier_count, pleat_count=pleat_count,
        pleat_style=pleat_style, pleat_depth_ratio=pleat_depth_ratio,
        tier_radial_gap_mm=tier_radial_gap_mm, base_length_mm=base_length_mm,
        ease_mm=ease_mm, tier_colors=tier_colors,
    )

    old_mats = []
    if target_obj is None:
        mesh = bpy.data.meshes.new(name[:63])
        if context is not None and hasattr(context, "track_id"):
            context.track_id(mesh)
        obj = bpy.data.objects.new(name[:63], mesh)
        if context is not None and hasattr(context, "track_id"):
            context.track_id(obj)
        elif scene is not None:
            scene.collection.objects.link(obj)
    else:
        obj = target_obj
        mesh = obj.data
        old_mats = [m for m in mesh.materials if m is not None]
        mesh.materials.clear()

    inv_mw = np.asarray(obj.matrix_world.inverted(), dtype=np.float64)
    local_v = geom["verts"] @ inv_mw[:3, :3].T + inv_mw[:3, 3]

    bm = bmesh.new()
    try:
        uv_layer = bm.loops.layers.uv.new("UVMap")
        bverts = [bm.verts.new(tuple(pt)) for pt in local_v]
        for f_ids, f_uvs, mat_idx in zip(geom["faces"], geom["face_uvs"], geom["face_mat_indices"]):
            f = bm.faces.new((bverts[f_ids[0]], bverts[f_ids[1]], bverts[f_ids[2]], bverts[f_ids[3]]))
            f.material_index = int(mat_idx)
            for lp, uvp in zip(f.loops, f_uvs):
                lp[uv_layer].uv = uvp
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.to_mesh(mesh)
    finally:
        bm.free()

    mesh.shade_smooth()
    for t_rep in geom["tier_reports"]:
        mat = _create_tier_material(f"{obj.name[:42]}_{t_rep['name']}", t_rep["color"], context=context)
        mesh.materials.append(mat)
    for om in old_mats:
        if om.users == 0:
            try:
                bpy.data.materials.remove(om)
            except Exception:
                pass

    for vg_name in ("angelo_pin", "angelo_spring_hem", "angelo_hem"):
        existing_vg = obj.vertex_groups.get(vg_name)
        if existing_vg is not None:
            obj.vertex_groups.remove(existing_vg)
    vg_pin = obj.vertex_groups.new(name="angelo_pin")
    vg_hem = obj.vertex_groups.new(name="angelo_spring_hem")
    vg_edge_hem = obj.vertex_groups.new(name="angelo_hem")
    for idx, (pw, sw) in enumerate(zip(geom["waist_pins"], geom["spring_hem_weights"])):
        if pw > 0.01:
            vg_pin.add([idx], float(pw), "REPLACE")
        if sw > 0.01:
            vg_hem.add([idx], float(sw), "REPLACE")
        if sw >= 0.85:
            vg_edge_hem.add([idx], 1.0, "REPLACE")

    body_name = resolve_live_name(context, body_obj)
    body_uid = ensure_param_uid(body_obj)
    ensure_param_uid(obj)
    meta = {
        "schema": "angelo_multitier_skirt_v1",
        "body_object": body_name,
        "body_uid": body_uid,
        "tier_preset": str(tier_preset),
        "tier_count": len(geom["tier_reports"]),
        "min_inter_tier_gap_mm": geom["min_inter_tier_gap_mm"],
        "inter_tier_intersections": geom["inter_tier_intersections"],
        "layer_order": int(layer_order or 0),
        "fabric_preset": str(fabric_preset) if fabric_preset else None,
        "tiers": geom["tier_reports"],
    }
    meta_str = json.dumps(meta, separators=(",", ":"))
    pat_str = json.dumps({
        "block": "PLEATED_SKIRT", "body_object": body_name, "multi_tier": True,
        "tier_preset": str(tier_preset), "fabric_preset": str(fabric_preset or "COTTON_POPLIN"),
        "layer_order": int(layer_order or 0),
    }, separators=(",", ":"))
    for blk in (obj, mesh):
        blk[MULTITIER_SKIRT_META_PROP] = meta_str
        blk["angelo_garment_pattern"] = pat_str
        blk["angelo_body_owner"] = body_name
        blk["angelo_body_owner_uid"] = body_uid

    return obj, {
        "object": obj.name,
        "tier_preset": str(tier_preset),
        "tier_count": len(geom["tier_reports"]),
        "vertices": len(mesh.vertices),
        "faces": len(mesh.polygons),
        "quad_ratio": round(sum(1 for p in mesh.polygons if len(p.vertices) == 4) / max(1, len(mesh.polygons)), 5),
        "min_inter_tier_gap_mm": geom["min_inter_tier_gap_mm"],
        "inter_tier_intersections": geom["inter_tier_intersections"],
        "tiers": geom["tier_reports"],
        "material_slots": len(mesh.materials),
    }
