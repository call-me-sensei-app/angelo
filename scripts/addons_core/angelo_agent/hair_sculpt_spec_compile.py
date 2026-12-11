# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Character-agnostic NB3 clump-map starter-spec compiler, palette sampler, hair mask & accessory builders.

Pure Python + NumPy at module load (zero top-level ``bpy`` import) so every analysis, mask, palette,
topology, scrunchie-mesh, and spec-compilation function is fast and unit-tested outside Blender.
"""

import math


def _clamp(val, lo, hi):
    return lo if val < lo else (hi if val > hi else val)


def _srgb_to_linear(c):
    c = _clamp(float(c), 0.0, 1.0)
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _rgb_srgb_to_linear(rgb):
    return [round(_srgb_to_linear(v), 4) for v in rgb[:3]]


def _dilate_bool(mask, radius):
    from .hair_sculpt_spec_map_audit import _dilate_bool_box

    return _dilate_bool_box(mask, radius)


def _to_float_rgba(arr):
    import numpy as np

    a = np.asarray(arr)
    if a.dtype.kind != 'f':
        a = a.astype(np.float32) / 255.0
    else:
        a = a.astype(np.float32)
    if a.ndim == 2:
        a = np.stack([a, a, a, np.ones_like(a)], axis=2)
    elif a.shape[2] == 3:
        a = np.concatenate([a, np.ones((a.shape[0], a.shape[1], 1), dtype=np.float32)], axis=2)
    return a


def extract_orig_hair_mask(orig_rgba, bare_rgba=None, map_rgba=None):
    """Character-agnostic visible hair mask working across dark, warm, pastel, blonde, and silver hair.

    Priority:
    1. When ``map_rgba`` (flat saturated Color-ID clump map with neutral grey head/accessories) is given,
       extract saturated hair clump pixels (dilated across thin 2px black borders) intersected with non-white
       ``orig_rgba`` foreground. Automatically excludes bare skin, ears, eyes, and neutral-grey accessories.
    2. Else when ``bare_rgba`` is given, combine hair outside bare-head silhouette plus hair pixels covering
       the bare cranium/forehead whose color diverges cleanly from the bare head.
    3. Legacy fallback (neither ``bare_rgba`` nor ``map_rgba``): dark-hair luminance mask.
    """
    import numpy as np
    from .hair_sculpt_spec_map_audit import _resize_nn

    orig = _to_float_rgba(orig_rgba)
    h, w = orig.shape[:2]
    rgb = orig[:, :, :3]
    orig_fg = (orig[:, :, 3] > 0.35) & (~((rgb[:, :, 0] > 0.96) & (rgb[:, :, 1] > 0.96) & (rgb[:, :, 2] > 0.96)))

    if map_rgba is not None:
        m = _resize_nn(_to_float_rgba(map_rgba), h, w)
        m_rgb = m[:, :, :3]
        mx = m_rgb.max(axis=2)
        mn = m_rgb.min(axis=2)
        sat = np.where(mx > 1e-4, (mx - mn) / np.maximum(mx, 1e-4), 0.0)
        m_sat = (m[:, :, 3] > 0.35) & (sat >= 0.16) & (mx >= 0.14)
        # Bridge 2px black clump divider lines inside hair without spilling into grey head/bg.
        m_hair = _dilate_bool(m_sat, 2) & orig_fg
        if bare_rgba is not None:
            bare = _resize_nn(_to_float_rgba(bare_rgba), h, w)
            b_rgb = bare[:, :, :3]
            b_fg = (bare[:, :, 3] > 0.35) & (~((b_rgb[:, :, 0] > 0.96) & (b_rgb[:, :, 1] > 0.96) & (b_rgb[:, :, 2] > 0.96)))
            bare_same = b_fg & (np.abs(rgb - b_rgb).max(axis=2) < 0.075)
            m_hair = m_hair & (~bare_same)
        if int(m_hair.sum()) >= 64:
            return m_hair

    if bare_rgba is not None:
        bare = _resize_nn(_to_float_rgba(bare_rgba), h, w)
        b_rgb = bare[:, :, :3]
        b_fg = (bare[:, :, 3] > 0.35) & (~((b_rgb[:, :, 0] > 0.96) & (b_rgb[:, :, 1] > 0.96) & (b_rgb[:, :, 2] > 0.96)))
        outside_bare = orig_fg & (~b_fg)
        diff = np.abs(rgb - b_rgb).max(axis=2)
        over_bare = orig_fg & b_fg & (diff > 0.13)
        mask = outside_bare | over_bare
        if int(mask.sum()) >= 64:
            return mask

    lum = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
    return (lum < 0.46) & (rgb[:, :, 0] < 0.56)


def sample_hair_palette_from_plates(orig_rgbas, bare_rgbas=None, map_rgbas=None):
    """Sample a character-agnostic ``anime_comb`` shader palette directly from masked 4-view hair pixels."""
    import numpy as np

    samples = []
    for vk, orig_raw in (orig_rgbas or {}).items():
        orig = _to_float_rgba(orig_raw)
        bare = (bare_rgbas or {}).get(vk)
        mp = (map_rgbas or {}).get(vk)
        mask = extract_orig_hair_mask(orig, bare_rgba=bare, map_rgba=mp)
        px = orig[mask, :3]
        if len(px) >= 32:
            # Exclude very dark ink lines (< 0.08 lum) and specular clipping (> 0.96 lum) before percentiles.
            lum = 0.299 * px[:, 0] + 0.587 * px[:, 1] + 0.114 * px[:, 2]
            keep = (lum > 0.07) & (lum < 0.95)
            if int(keep.sum()) >= 32:
                px = px[keep]
            samples.append(px[::max(1, len(px) // 6000)])

    if not samples:
        return {
            'highlight_mode': 'anime_comb',
            'base_rgb': [0.056, 0.033, 0.029],
            'shadow_rgb': [0.025, 0.014, 0.012],
            'highlight_rgb': [0.34, 0.19, 0.17],
            'secondary_highlight_rgb': [0.145, 0.082, 0.072],
            'rim_rgb': [0.23, 0.13, 0.115],
            'outline': {'enabled': True, 'mode': 'id_edge', 'color_rgb': [0.145, 0.088, 0.08], 'id_edge_strength': 0.72, 'inner_edge_ratio': 0.36},
        }

    all_px = np.concatenate(samples, axis=0)
    lum = 0.299 * all_px[:, 0] + 0.587 * all_px[:, 1] + 0.114 * all_px[:, 2]
    order = np.argsort(lum, kind="stable")
    n = len(order)

    def _band_srgb(p_lo, p_hi):
        i0 = int(_clamp(p_lo * n, 0, n - 1))
        i1 = max(i0 + 1, int(_clamp(p_hi * n, i0 + 1, n)))
        return np.median(all_px[order[i0:i1]], axis=0)

    sh_s = _band_srgb(0.10, 0.24)
    base_s = _band_srgb(0.42, 0.56)
    sec_s = _band_srgb(0.64, 0.74)
    hi_s = _band_srgb(0.78, 0.88)
    rim_s = _band_srgb(0.72, 0.82)

    # Darken shadow slightly for anime contrast & keep highlights velvety cel (never harsh blown-out white).
    base_lum_s = float(0.299 * base_s[0] + 0.587 * base_s[1] + 0.114 * base_s[2])
    sh_lin = _rgb_srgb_to_linear(np.clip(sh_s * 0.84, 0.02, 0.88))
    base_lin = _rgb_srgb_to_linear(np.clip(base_s, 0.04, 0.92))
    sec_lin = _rgb_srgb_to_linear(np.clip(sec_s * 0.98, 0.06, 0.92))
    hi_lin = _rgb_srgb_to_linear(np.clip(hi_s * 0.96, 0.10, 0.94))
    rim_lin = _rgb_srgb_to_linear(np.clip(rim_s * 0.96, 0.08, 0.92))
    # Outline ink is sRGB composited in `composite_id_outlines` -> keep in sRGB!
    ink_srgb = [round(float(_clamp(c * (0.42 if base_lum_s < 0.45 else 0.36), 0.05, 0.38)), 4) for c in sh_s]

    return {
        'highlight_mode': 'anime_comb', 'base_rgb': base_lin, 'shadow_rgb': sh_lin, 'highlight_rgb': hi_lin,
        'secondary_highlight_rgb': sec_lin, 'rim_rgb': rim_lin,
        'cel_emission_mix': 0.82 if base_lum_s >= 0.48 else 0.80,
        'bsdf_albedo_scale': 0.62 if base_lum_s >= 0.48 else 0.56,
        'ao_distance_mm': 30.0, 'ao_strength': 0.85, 'root_ao_strength': 0.62, 'tip_shadow_strength': 0.25,
        'fiber_strength': 0.18, 'fiber_scale_u': 12.0, 'comb_scale_u': 1.45, 'comb_amplitude': 0.14,
        'half_vec_up': 1.05, 'highlight_z_center': 0.72, 'highlight_z_width': 0.14, 'parting_cutout_z': 0.905,
        'secondary_highlight_strength': 0.66, 'curl_sheen_strength': 0.58, 'rim_strength': 0.34,
        'outline': {'enabled': True, 'mode': 'id_edge', 'color_rgb': ink_srgb, 'id_edge_strength': 0.72, 'inner_edge_ratio': 0.34},
    }


def detect_hair_topology(orig_rgbas, bare_rgbas=None, map_rgbas=None):
    """Classify hairstyle topology (``ponytail``, ``short``, or ``bob_long``) and detect tie/scrunchie zone."""
    import numpy as np
    from .hair_sculpt_spec_map_audit import _resize_nn

    tie_px = {}
    rear_ext_frac = 0.0
    low_drop_frac = 0.0
    bare_bounds = {}

    for vk in ('000', '090', '180', '270'):
        orig_raw = (orig_rgbas or {}).get(vk)
        if orig_raw is None:
            continue
        orig = _to_float_rgba(orig_raw)
        h, w = orig.shape[:2]
        bare_raw = (bare_rgbas or {}).get(vk)
        map_raw = (map_rgbas or {}).get(vk)
        hmask = extract_orig_hair_mask(orig, bare_rgba=bare_raw, map_rgba=map_raw)
        hys, hxs = np.nonzero(hmask)
        if len(hys) < 40:
            continue
        if bare_raw is not None:
            bare = _resize_nn(_to_float_rgba(bare_raw), h, w)
            brgb = bare[:, :, :3]
            bfg = (bare[:, :, 3] > 0.35) & (~((brgb[:, :, 0] > 0.96) & (brgb[:, :, 1] > 0.96) & (brgb[:, :, 2] > 0.96)))
            bys, bxs = np.nonzero(bfg)
            if len(bys) >= 40:
                bx0, by0, bx1, by1 = int(bxs.min()), int(bys.min()), int(bxs.max()), int(bys.max())
                bh = max(1.0, float(by1 - by0))
                bw = max(1.0, float(bx1 - bx0))
                bare_bounds[vk] = [bx0, by0, bx1, by1]
                if vk == '090':
                    # Left profile faces left (-X); rear of head is +X (right side of image).
                    ext = max(0.0, float(hxs.max() - bx1)) / bw
                    rear_ext_frac = max(rear_ext_frac, ext)
                elif vk == '270':
                    # Right profile faces right (+X); rear of head is -X (left side of image).
                    ext = max(0.0, float(bx0 - hxs.min())) / bw
                    rear_ext_frac = max(rear_ext_frac, ext)
                if vk == '000':
                    low_drop_frac = float(int(hys.max()) - by0) / bh
        # Detect solid neutral medium-grey hair-tie/scrunchie region (eroded by 2px to ignore thin ink borders).
        if map_raw is not None:
            from .hair_sculpt_spec_map_audit import _erode_bool_box
            m = _resize_nn(_to_float_rgba(map_raw), h, w)
            mrgb = m[:, :, :3]
            mx = mrgb.max(axis=2)
            mn = mrgb.min(axis=2)
            sat = np.where(mx > 1e-4, (mx - mn) / np.maximum(mx, 1e-4), 0.0)
            mid_grey = (sat < 0.10) & (mx >= 0.30) & (mx <= 0.64) & (m[:, :, 3] > 0.5)
            solid_grey = _erode_bool_box(mid_grey, 2)
            upper = np.zeros((h, w), dtype=bool)
            upper[:int(h * 0.55), :] = True
            sat_hair = (sat >= 0.16) & (mx >= 0.14)
            tie_m = solid_grey & upper & _dilate_bool(sat_hair, 8)
            if int(tie_m.sum()) >= 60:
                tys, txs = np.nonzero(tie_m)
                tie_px[vk] = {
                    'cx': round(float(txs.mean()), 1),
                    'cy': round(float(tys.mean()), 1),
                    'area_px': int(tie_m.sum()),
                    'bbox_px': [int(txs.min()), int(tys.min()), int(txs.max()), int(tys.max())],
                }

    has_tie = ('090' in tie_px or '270' in tie_px)
    is_ponytail = has_tie or rear_ext_frac >= 0.24
    is_short = (not is_ponytail) and (low_drop_frac > 0.0 and low_drop_frac < 0.96) and (rear_ext_frac < 0.16)
    kind = 'ponytail' if is_ponytail else ('short' if is_short else 'bob_long')
    return {
        'kind': kind,
        'is_ponytail': bool(is_ponytail),
        'is_short': bool(is_short),
        'rear_ext_frac': round(rear_ext_frac, 3),
        'low_drop_frac': round(low_drop_frac, 3),
        'tie_px': tie_px,
        'bare_bounds': bare_bounds,
    }


from .hair_sculpt_spec_accessory import (  # noqa: E402,F401
    build_scrunchie_mesh_data,
    build_spec_accessories_blender,
)


def _subsample_pts_2d(pts, target_n=7):
    if not pts or len(pts) <= target_n:
        return [[round(float(p[0]), 1), round(float(p[1]), 1)] for p in (pts or ())]
    n = len(pts)
    out = []
    for i in range(target_n):
        idx = int(round(i * (n - 1) / float(target_n - 1)))
        out.append([round(float(pts[idx][0]), 1), round(float(pts[idx][1]), 1)])
    return out


def _estimate_lock_tris(nu, sv):
    # Closed manifold lock mesh: front+back strips across (nu-1) quads + 2 side walls + root cap + tip fan.
    return max(24, 4 * (max(3, int(nu)) - 1) * max(4, int(sv) - 1) + 4 * max(4, int(sv) - 1))


def compile_starter_spec_from_maps(
    view_map_rgbas,
    *,
    source_blend,
    output_blend,
    head_object,
    anatomy_colliders,
    cameras,
    head_frame,
    orig_rgbas=None,
    bare_rgbas=None,
    review_references=None,
    max_tris=15000,
    img_w=512,
    img_h=512,
    min_area_px=380,
):
    """Deterministically compile a ready-to-build, character-agnostic 8-layer Hair Spec JSON from 4-view maps.

    Consumes any character's 4-view Color-ID clump maps (e.g. Nano Banana 3 8K ``edit_mode``), pairs
    orthogonal cross-view clumps via ``pair_cross_view_map_locks``, samples real hair colors from the
    original turnaround, classifies topology (ponytail / short / bob), and budgets tris within ``max_tris``.
    """
    from . import hair_sculpt_spec_map as smap, hair_sculpt_spec_map_audit as smaudit

    rc = [float(v) for v in head_frame['center']]
    rx, ry, rz = (float(v) for v in head_frame['radii'])
    topo = detect_hair_topology(orig_rgbas or {}, bare_rgbas=bare_rgbas, map_rgbas=view_map_rgbas)
    material = sample_hair_palette_from_plates(orig_rgbas or {}, bare_rgbas=bare_rgbas, map_rgbas=view_map_rgbas)

    # 1. Segment all 4 cardinal clump maps and pair orthogonal cross-view clumps.
    guides = {
        vk: smap.extract_map_lock_guides(rgba, min_area_px=min_area_px, samples=7)
        for vk, rgba in (view_map_rgbas or {}).items()
        if vk in ('000', '090', '180', '270')
    }
    paired = smaudit.pair_cross_view_map_locks(guides, max_rgb_dist=36, min_y_overlap=0.38, min_area_px=min_area_px)

    # 2. Deduplicate orthogonal cross-view twins into single dual-view blueprints.
    consumed = set()
    kept_bps = []
    # Sort largest area first so dominant view owns the dual-view spline lock.
    for bp in sorted(paired['blueprints'], key=lambda b: b['area_px'], reverse=True):
        key = (bp['primary_view'], bp['ref_id'])
        if key in consumed:
            continue
        consumed.add(key)
        if bp.get('side_view') and bp.get('side_ref_id'):
            consumed.add((bp['side_view'], bp['side_ref_id']))
        kept_bps.append(bp)

    # Cap total starter locks cleanly so tri budget stays comfortable (<= 46 locks).
    kept_bps = kept_bps[:44]

    # 3. Build head-frame-relative scalp cap, parting, and optional ponytail tie anchor.
    is_pony = topo['is_ponytail']
    is_short = topo['is_short']
    scalp_cap = {
        'name': 'L1 | Fitted scalp', 'layer': 'L1_Scalp', 'clearance_mm': 1.8, 'thickness_mm': 1.2,
        'hairline_front_z': round(rc[2] + rz * (0.44 if is_pony else 0.48), 4),
        'hairline_temple_z': round(rc[2] + rz * (0.14 if is_pony else 0.20), 4),
        'hairline_ear_z': round(rc[2] - rz * 0.06, 4),
        'hairline_nape_z': round(rc[2] - rz * (0.58 if is_pony else 0.66), 4),
        'ear_arch_mm': 16.0, 'segments_u': 24, 'segments_v': 9,
    }
    parting = {
        'style': 'WHORL' if is_pony else 'PARTING_AND_WHORL',
        'line_xyz': [
            [round(rc[0] + rx * 0.14, 4), round(rc[1] - ry * 0.52, 4), round(rc[2] + rz * 0.84, 4)],
            [round(rc[0] + rx * 0.06, 4), round(rc[1] + ry * 0.08, 4), round(rc[2] + rz * 0.99, 4)],
            [round(rc[0], 4), round(rc[1] + ry * 0.48, 4), round(rc[2] + rz * 0.92, 4)],
        ],
        'whorl_xyz': [round(rc[0], 4), round(rc[1] + ry * (0.62 if is_pony else 0.48), 4), round(rc[2] + rz * (0.86 if is_pony else 0.92), 4)],
        'seat_mode': 'layered', 'groove_depth_mm': 0.0 if is_pony else (3.5 if is_short else 5.0),
        'groove_width_mm': 12.0, 'pillow_lift_mm': 0.0 if is_pony else (2.0 if is_short else 3.2),
        'valley_clearance_mm': 1.8, 'clearance_mm': 1.8, 'part_offset_mm': 1.2, 'default_arch_mm': 5.5, 'blend_end_v': 0.30,
    }
    tie_anchors = []
    if is_pony:
        tie_anchors.append({
            'id': 'high_ponytail', 'center_xyz': [round(rc[0], 4), round(rc[1] + ry * 0.96, 4), round(rc[2] + rz * 0.78, 4)],
            'axis_xyz': [0.0, 0.76, 0.65], 'radius_mm': 20.0,
            'accessory': {
                'type': 'scrunchie', 'id': 'Accessory | Ponytail Scrunchie',
                'major_radius_mm': 22.0, 'minor_radius_mm': 9.0, 'ruffle_count': 14, 'ruffle_amp_mm': 3.2,
                'base_rgb': [0.055, 0.22, 0.58], 'shadow_rgb': [0.022, 0.10, 0.32], 'highlight_rgb': [0.22, 0.48, 0.88],
            },
        })

    # 4. Route compiled locks into ordered concentric layers (L2..L8) and guarantee tri budget.
    base_off = 5.0 if is_short else 7.0
    layer_defs = [
        ('L2_InnerBase', base_off, 2.6, 'hairline'),
        ('L3_CrownBack', base_off + 3.5, 3.0, 'none'),
        ('L4_MidSides', base_off + 6.5, 3.0, 'none'),
        ('L5_OuterFront', base_off + 9.0, 3.2, 'none'),
        ('L6_OuterHero', base_off + 12.0, 3.2, 'none'),
        ('L7_CrossingAccents', base_off + 15.0, 3.0, 'none'),
        ('L8_OuterAiryWisps', base_off + 16.5, 2.2, 'none'),
    ]
    buckets = {name: [] for name, *_ in layer_defs}
    bare_090 = topo['bare_bounds'].get('090')
    bare_270 = topo['bare_bounds'].get('270')

    for idx, bp in enumerate(kept_bps):
        vk = bp['primary_view']
        med_w = float(bp.get('median_width_px', 16.0))
        rank = int(bp.get('suggested_layer_rank', 0))
        l_px = _subsample_pts_2d(bp['left_px'], 7)
        r_px = _subsample_pts_2d(bp['right_px'], 7)
        c_px = _subsample_pts_2d(bp['center_px'], 7)
        root_y = float(c_px[0][1]) if c_px else 120.0
        root_x = float(c_px[0][0]) if c_px else 256.0
        in_pony_tail = False
        if is_pony:
            if vk == '090' and bare_090 and root_x > bare_090[2] - 18:
                in_pony_tail = True
            elif vk == '270' and bare_270 and root_x < bare_270[0] + 18:
                in_pony_tail = True
            elif vk == '180' and root_y > 90:
                in_pony_tail = True

        if med_w < 14.5:
            lname = 'L8_OuterAiryWisps'
        elif rank >= 2:
            lname = 'L7_CrossingAccents'
        elif rank == 1:
            lname = 'L6_OuterHero'
        elif vk == '000':
            lname = 'L5_OuterFront'
        elif vk in ('090', '270'):
            lname = 'L6_OuterHero' if in_pony_tail else 'L4_MidSides'
        elif root_y > img_h * 0.56:
            lname = 'L2_InnerBase'
        else:
            lname = 'L3_CrownBack'

        nu = 5 if med_w >= 26.0 else 3
        lk = {
            'id': f'Lock_{vk}_{idx:02d}',
            'mode': 'spline_3d',
            'view': vk,
            'left_px': l_px,
            'right_px': r_px,
            'cross_sections': nu,
            'samples_v': 14 if med_w >= 18.0 else 12,
            'smooth_curve': True,
            'curvature_adapt': 0.55,
            'spline_smooth_passes': 4,
            'smooth_spine_max_turn_deg': 24.0,
            'tip_density_bias': 0.30,
        }
        if bp.get('side_view') and bp.get('side_profile_px'):
            lk['side_view'] = bp['side_view']
            lk['side_profile_px'] = _subsample_pts_2d(bp['side_profile_px'], 7)
            lk['side_strength'] = 0.78
        if in_pony_tail and tie_anchors:
            lk['root_anchor'] = 'tie'
            lk['tie_id'] = 'high_ponytail'
        buckets[lname].append(lk)

    # 5. Enforce triangle budget cleanly by adjusting samples_v / cross_sections if needed.
    fixed_tris = 750 + (550 if tie_anchors else 0)
    avail_tris = max(2000, int(max_tris) - fixed_tris - 500)
    all_locks = [lk for lst in buckets.values() for lk in lst]
    est = sum(_estimate_lock_tris(lk['cross_sections'], lk['samples_v']) for lk in all_locks)
    if est > avail_tris and all_locks:
        ratio = avail_tris / float(est)
        for lk in all_locks:
            if ratio < 0.75 and lk['cross_sections'] == 5:
                lk['cross_sections'] = 3
            lk['samples_v'] = max(8, int(round(lk['samples_v'] * min(1.0, max(0.55, ratio)))))

    hem_z = round(rc[2] - rz * (0.95 if is_short else 1.45), 4)
    layers = []
    for lname, dome_off, thick_mm, r_anc in layer_defs:
        lks = buckets[lname]
        if not lks:
            continue
        layers.append({
            'name': lname,
            'dome_offset_mm': round(dome_off, 1),
            'hem_flare_mm': 4.0 if is_short else 11.0,
            'hem_tuck_mm': 2.0 if is_short else 4.0,
            'hem_z_m': hem_z,
            'thickness_mm': thick_mm,
            'profile': 'DIAMOND',
            'max_width_px': 72,
            'samples_v': 13,
            'root_anchor': r_anc,
            'seat_root': r_anc == 'none',
            'smooth_curve': True,
            'curvature_adapt': 0.55,
            'spline_smooth_passes': 4,
            'smooth_spine_max_turn_deg': 24.0,
            'locks': lks,
        })

    spec = {
        'source_blend': str(source_blend),
        'output_blend': str(output_blend),
        'head_object': str(head_object),
        'anatomy_colliders': list(anatomy_colliders),
        'cameras': dict(cameras),
        'img_w': int(img_w),
        'img_h': int(img_h),
        'max_tris': int(max_tris),
        'construction_method': 'HYBRID_SHEETS',
        'render_turntable_8view': True,
        'topology_hint': topo['kind'],
        'material': material,
        'review_references': dict(review_references or {}),
        'scalp_cap': scalp_cap,
        'parting': parting,
        'layers': layers,
    }
    if tie_anchors:
        spec['tie_anchors'] = tie_anchors
    return spec
