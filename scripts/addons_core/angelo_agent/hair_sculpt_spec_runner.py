# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compile and audit declarative, multi-layer hair specs via Angelo's native lofts and tracers."""

import math
from pathlib import Path

from . import hair_sculpt_mask_trace as mtrace, hair_sculpt_spec_refs as srefs, hair_sculpt_spec_fairing as fairing
from . import hair_sculpt_spec_prongs as prongs, hair_sculpt_spec_facing as facing, hair_sculpt_spec_shader as shader
from .hair_sculpt_spec import HAIR_PROFILES, construction_method_preset
from .refusal_codes import RefusalError

ALLOWED_LOCK_MODES = frozenset({'mask', 'rails', 'stroke', 'spline_3d', 'sculpted_sheet'})


def catmull_rom_2d(pts, samples, *, tip_bias=0.0, curvature_adapt=0.0, centripetal=False):
    """2D Catmull-Rom spline with arc-length and optional centripetal / curvature-adaptive resampling."""
    from . import hair_sculpt_spec_smooth as ssmooth

    pts = [(float(p[0]), float(p[1])) for p in pts]
    if len(pts) < 2 or samples <= 2:
        return mtrace.resample_polyline_2d(pts, max(2, samples), tip_bias=tip_bias)
    if centripetal or float(curvature_adapt) > 1e-6:
        return ssmooth.centripetal_catmull_rom_nd(pts, samples=samples, tip_bias=tip_bias, curvature_adapt=curvature_adapt)
    return ssmooth.uniform_catmull_rom_nd(pts, samples=samples, tip_bias=tip_bias)


def stroke_to_rails_2d(center_px, widths_px, samples=20, tip_taper=True, *, tip_bias=0.0):
    """Expand a smooth 2D drawn centerline + width profile into curvature-safe left/right camera rails."""
    bias = max(0.0, min(0.85, float(tip_bias)))
    c_rs = catmull_rom_2d(center_px, samples, tip_bias=bias)
    w_src = [float(w) for w in widths_px] if widths_px else [16.0, 12.0, 2.0]
    n = len(c_rs)
    left_px, right_px = [], []
    for i in range(n):
        u = i / float(max(n - 1, 1))
        s_frac = (1.0 - ((1.0 - u) ** (1.0 + bias))) if bias > 1e-6 else u
        pos = s_frac * (len(w_src) - 1)
        lo = int(math.floor(pos))
        hi = min(len(w_src) - 1, lo + 1)
        f = pos - lo
        hw = 0.5 * (w_src[lo] * (1.0 - f) + w_src[hi] * f)
        if tip_taper and i == n - 1:
            hw = 0.0
        p_prev = c_rs[max(0, i - 1)]
        p_next = c_rs[min(n - 1, i + 1)]
        tx, ty = p_next[0] - p_prev[0], p_next[1] - p_prev[1]
        tl = math.hypot(tx, ty)
        nx, ny = (-ty / tl, tx / tl) if tl > 1e-6 else (1.0, 0.0)
        cx, cy = c_rs[i]
        hw_l, hw_r = hw, hw
        # Prevent inner rail self-folding on tight 180-deg C-curls while keeping outer curve crisp!
        if 0 < i < n - 1 and hw > 1.0:
            v1x, v1y = cx - p_prev[0], cy - p_prev[1]
            v2x, v2y = p_next[0] - cx, p_next[1] - cy
            l1, l2 = math.hypot(v1x, v1y), math.hypot(v2x, v2y)
            cross = v1x * v2y - v1y * v2x
            chord = math.hypot(p_next[0] - p_prev[0], p_next[1] - p_prev[1])
            if abs(cross) > 1e-4 and l1 > 1e-3 and l2 > 1e-3 and chord > 1e-3:
                rad_curv = (l1 * l2 * chord) / (2.0 * abs(cross))
                cap_in = max(1.0, 0.82 * rad_curv)
                # Left rail is (cx - nx*hw, cy - ny*hw); positive cross bends toward +normal (right), negative toward -normal (left).
                if cross > 0.0:
                    hw_r = min(hw_r, cap_in)
                else:
                    hw_l = min(hw_l, cap_in)
        left_px.append((cx - nx * hw_l, cy - ny * hw_l))
        right_px.append((cx + nx * hw_r, cy + ny * hw_r))
    return left_px, right_px, c_rs


def preflight_spec_widths(spec):
    """Pure-Python width preflight after Catmull-Rom expansion (reports worst lock per layer)."""
    report = {}
    for lay in spec.get('layers', ()):
        lname = lay.get('name', '')
        max_w = lay.get('max_width_px')
        sv = int(lay.get('samples_v', 18))
        entries = []
        for lk in lay.get('locks', ()):
            mode = infer_lock_mode(lk)
            l_sv = int(lk.get('samples_v', sv))
            l_tb = float(lk.get('tip_density_bias', lay.get('tip_density_bias', 0.0)))
            if mode == 'stroke':
                lp, rp, _ = stroke_to_rails_2d(lk['center_px'], lk['widths_px'], samples=l_sv, tip_bias=l_tb)
                st = lock_px_width_stats(lp, rp)
                entries.append({'id': lk['id'], 'max_px': st['max_px'], 'over_cap': max_w is not None and st['max_px'] > float(max_w) + 1e-4})
            elif mode == 'rails':
                lp = catmull_rom_2d(lk['left_px'], l_sv, tip_bias=l_tb)
                rp = catmull_rom_2d(lk['right_px'], l_sv, tip_bias=l_tb)
                st = lock_px_width_stats(lp, rp)
                entries.append({'id': lk['id'], 'max_px': st['max_px'], 'over_cap': max_w is not None and st['max_px'] > float(max_w) + 1e-4})
            elif mode == 'spline_3d':
                ws_px = [float(w) for w in lk.get('widths_px', ())]
                if not ws_px and lk.get('left_px') and lk.get('right_px'):
                    wmax = lock_px_width_stats(catmull_rom_2d(lk['left_px'], l_sv, tip_bias=l_tb), catmull_rom_2d(lk['right_px'], l_sv, tip_bias=l_tb))['max_px']
                else:
                    wmax = max(ws_px) if ws_px else max((float(w) / 0.6445 for w in lk.get('widths_mm', ())), default=0.0)
                entries.append({'id': lk['id'], 'max_px': round(wmax, 2), 'over_cap': max_w is not None and wmax > float(max_w) + 1e-4})
        report[lname] = {
            'cap_px': max_w,
            'worst_px': round(max((e['max_px'] for e in entries), default=0.0), 2),
            'violations': [e for e in entries if e['over_cap']],
        }
    return report


def lock_px_width_stats(left_px, right_px):
    ws = [math.hypot(l[0] - r[0], l[1] - r[1]) for l, r in zip(left_px, right_px)]
    if not ws:
        return {'median_px': 0.0, 'max_px': 0.0}
    ws_s = sorted(ws)
    return {'median_px': round(ws_s[len(ws_s) // 2], 2), 'max_px': round(max(ws_s), 2)}


def infer_lock_mode(lk):
    if lk.get('mode'): return str(lk['mode'])
    if lk.get('strands'): return 'sculpted_sheet'
    if lk.get('points_xyz') or lk.get('reference_traces'): return 'spline_3d'
    return 'mask' if lk.get('mask_png') else ('stroke' if lk.get('center_px') else 'rails')


def validate_hair_spec(spec):
    """Validate declarative Hair Spec JSON; rejects malformed specs, bad profiles, and slab widths."""
    if not isinstance(spec, dict):
        raise RefusalError('Hair spec must be a JSON object', code='VALIDATION')
    if not spec.get('head_object'):
        raise RefusalError('Hair spec requires head_object', code='VALIDATION')
    if not isinstance(spec.get('cameras'), dict) or not spec['cameras']:
        raise RefusalError('Hair spec requires cameras mapping', code='VALIDATION')
    layers = spec.get('layers')
    if not isinstance(layers, list) or not layers:
        raise RefusalError('Hair spec requires non-empty layers list', code='VALIDATION')
    srefs.normalize_construction_method(spec.get('construction_method'))

    parting = spec.get('parting')
    if parting is not None:
        if not isinstance(parting, dict):
            raise RefusalError('parting must be a JSON object', code='VALIDATION')
        p_style = str(parting.get('style', 'PARTING_AND_WHORL')).upper()
        if p_style not in ('PARTING_LINE', 'WHORL', 'PARTING_AND_WHORL'):
            raise RefusalError(f'Unsupported parting style {p_style!r}', code='VALIDATION')

    seen_ids = set()
    total_locks = 0
    for lay in layers:
        if not isinstance(lay, dict) or not lay.get('name'):
            raise RefusalError('Each layer requires a name', code='VALIDATION')
        lay_prof = str(lay.get('profile', 'DIAMOND')).upper()
        if lay_prof not in HAIR_PROFILES:
            raise RefusalError(f'Unsupported profile {lay_prof!r} on layer {lay["name"]!r}', code='VALIDATION')
        max_w = lay.get('max_width_px')
        locks = lay.get('locks', ())
        for lk in locks:
            lid = lk.get('id')
            if not lid or lid in seen_ids:
                raise RefusalError(f'Lock id missing or duplicate: {lid!r}', code='VALIDATION')
            seen_ids.add(lid)
            mode = infer_lock_mode(lk)
            if mode not in ALLOWED_LOCK_MODES:
                raise RefusalError(f'Unsupported lock mode {mode!r} on {lid!r}', code='VALIDATION')
            if mode not in ('spline_3d', 'sculpted_sheet') and lk.get('view') not in spec['cameras']:
                raise RefusalError(f'Lock {lid!r} references unknown view {lk.get("view")!r}', code='VALIDATION')
            prongs.validate_lock(lk, mode)
            facing.validate_lock(lk, mode, spec['cameras'])
            if mode == 'spline_3d':
                if lk.get('view') and lk.get('view') not in spec['cameras']:
                    raise RefusalError(f'Lock {lid!r} references unknown view {lk.get("view")!r}', code='VALIDATION')
                has_rails = len(lk.get('left_px', ())) >= 2 and len(lk.get('right_px', ())) >= 2
                ref_tr = lk.get('reference_traces') or ()
                if ref_tr and any(t.get('view') not in spec['cameras'] for t in ref_tr):
                    raise RefusalError(f'Lock {lid!r} reference_traces references an unknown camera view', code='VALIDATION')
                if not (len(lk.get('points_xyz', ())) >= 2 or len(lk.get('center_px', ())) >= 2 or has_rails or len(ref_tr) >= 2):
                    raise RefusalError(f'spline_3d lock {lid!r} requires >=2 points_xyz, center_px, left_px/right_px, or reference_traces', code='VALIDATION')
                ws_px = [float(w) for w in lk.get('widths_px', ())]
                if max_w is not None and ws_px and max(ws_px) > float(max_w) + 1e-4:
                    raise RefusalError(f'Lock {lid!r} max width {max(ws_px):.1f}px exceeds {lay["name"]!r} max_width_px={max_w}', code='VALIDATION')
            prof = str(lk.get('profile', lay_prof)).upper()
            if prof not in HAIR_PROFILES:
                raise RefusalError(f'Unsupported profile {prof!r} on lock {lid!r}', code='VALIDATION')
            if mode == 'mask' and not lk.get('mask_png'):
                raise RefusalError(f'Mask lock {lid!r} requires mask_png', code='VALIDATION')
            r_anchor = str(lk.get('root_anchor', lay.get('root_anchor', 'none'))).lower()
            if r_anchor not in ('none', 'parting', 'whorl', 'hairline', 'tie'):
                raise RefusalError(f'Unsupported root_anchor {r_anchor!r} on lock {lid!r}', code='VALIDATION')
            if lk.get('part_t_range') is not None:
                ptr = lk['part_t_range']
                if not isinstance(ptr, (list, tuple)) or len(ptr) != 2 or not (0.0 <= float(ptr[0]) <= 1.0 and 0.0 <= float(ptr[1]) <= 1.0):
                    raise RefusalError(f'Lock {lid!r} part_t_range must be [t0, t1] in [0, 1]', code='VALIDATION')
            if mode == 'stroke':
                if len(lk.get('center_px', ())) < 2:
                    raise RefusalError(f'Stroke lock {lid!r} requires >=2 center_px points', code='VALIDATION')
                ws = [float(w) for w in lk.get('widths_px', ())]
                if max_w is not None and ws and max(ws) > float(max_w) + 1e-4:
                    raise RefusalError(
                        f'Lock {lid!r} max width {max(ws):.1f}px exceeds layer {lay["name"]!r} max_width_px={max_w}; '
                        'split into narrower fine locks!',
                        code='VALIDATION',
                    )
            if mode == 'rails':
                lp, rp = lk.get('left_px', ()), lk.get('right_px', ())
                if len(lp) < 2 or len(rp) < 2:
                    raise RefusalError(f'Rails lock {lid!r} requires >=2 left_px and right_px points', code='VALIDATION')
                if max_w is not None:
                    w_m = lock_px_width_stats(catmull_rom_2d(lp, 12), catmull_rom_2d(rp, 12))['max_px']
                    if w_m > float(max_w) + 1e-4:
                        raise RefusalError(
                            f'Lock {lid!r} max width {w_m:.1f}px exceeds layer {lay["name"]!r} max_width_px={max_w}; '
                            'split into narrower fine locks!',
                            code='VALIDATION',
                        )
            total_locks += 1
    shader.validate_edge_ink(spec.get('material'))
    fairing.validate_scope(spec, infer_lock_mode)
    return {'layers': len(layers), 'locks': total_locks}


def build_hair_from_spec(spec, base_dir, scene, *, depsgraph=None, track_id=None, link_collections=True):
    """Execute a declarative hair spec through Angelo’s native hair tracing APIs."""
    import bmesh
    import bpy
    from mathutils import Vector

    from . import (
        hair_sculpt_camera_trace as ctrace, hair_sculpt_collision as hcoll, hair_sculpt_core as core,
        hair_sculpt_depth_fit as dfit, hair_sculpt_spec_geom as sgeom, hair_sculpt_spec_parting as spart,
        hair_sculpt_spec_shell as sshell, hair_sculpt_spec_spline3d as s3d, hair_sculpt_spec_visuals as svis,
    )

    validate_hair_spec(spec)
    spec = srefs.apply_construction_method_defaults(spec)
    base = Path(base_dir)
    dg = depsgraph if depsgraph is not None else bpy.context.evaluated_depsgraph_get()
    head_obj = bpy.data.objects.get(spec['head_object'])
    if head_obj is None:
        raise RefusalError(f'Head object {spec["head_object"]!r} not found', code='VALIDATION')

    orig_sigs = {o.name: sgeom.object_mesh_signature(o) for o in bpy.data.objects}
    collider_names = spec.get('anatomy_colliders') or [spec['head_object']]
    anatomy_objs = [bpy.data.objects[n] for n in collider_names if n in bpy.data.objects and bpy.data.objects[n].type == 'MESH']
    anatomy_bvh = hcoll.build_combined_world_bvh(anatomy_objs, dg)
    head_frame = core.head_world_frame(head_obj, dg)
    ref_center = Vector(head_frame['center'])
    img_w = int(spec.get('img_w', 512))
    img_h = int(spec.get('img_h', 512))
    cams = {k: bpy.data.objects[v] for k, v in spec['cameras'].items() if v in bpy.data.objects}
    facing.check_cameras(spec['layers'], cams)
    use_strand_mat = str((spec.get('material') or {}).get('highlight_mode', 'world_z')).lower() in ('strand_uv', 'anime_comb', 'dome_comb')
    cel_mat, clay_mat = sgeom.build_hair_materials(
        head_frame, spec.get('material'), track_id=track_id, create_clay_mat=link_collections, create_cel_mat=not use_strand_mat,
    )
    if use_strand_mat:
        cel_mat = svis.build_strand_cel_material(head_frame, spec.get('material'), track_id=track_id)
    outline_cfg = svis.parse_outline_cfg(spec)
    built_by_layer, lock_records, prev_hair_objs, prev_layer_trees = {}, [], [], []
    scalp_bvh, mask_warnings = None, []
    if spec.get('scalp_cap'):
        sc_cfg = spec['scalp_cap']
        if str(sc_cfg.get('mode', '')).lower() == 'silhouette_shell':
            sc_obj = sshell.build_silhouette_scalp_shell(
                head_obj, sc_cfg, spec, base, cams, scene, dg, anatomy_bvh=anatomy_bvh,
                track_id=track_id, link_to_scene=link_collections, mask_warnings=mask_warnings,
            )
        else:
            sc_obj = sgeom.build_fitted_scalp_cap(
                head_obj, sc_cfg, scene, dg, anatomy_bvh=anatomy_bvh, track_id=track_id, link_to_scene=link_collections,
            )
        sc_obj.data.materials.append(cel_mat)
        lname = sc_cfg.get('layer', 'L1_Scalp')
        built_by_layer[lname] = [sc_obj]
        prev_hair_objs.append(sc_obj)
        prev_layer_trees.append((lname, hcoll.world_bvh_from_object(sc_obj)))
        if depsgraph is None:
            bpy.context.view_layer.update()
        scalp_bvh = hcoll.build_combined_world_bvh([sc_obj], depsgraph if depsgraph is not None else bpy.context.evaluated_depsgraph_get())
    parting_guide = spart.build_parting_guide(
        spec, scalp_bvh if scalp_bvh is not None else anatomy_bvh, head_frame, cams=cams, scene=scene,
    )

    default_fairing = fairing.settings(spec)
    for lay in spec['layers']:
        layer_fairing = fairing.settings(lay, default_fairing)
        lname = lay['name']
        coll = sgeom.ensure_collection(scene, lname) if link_collections else None
        is_crown_lay = not any(k in lname.lower() for k in ('nape', 'mid1', 'l2'))
        part_pts = parting_guide['line_pts'] if (parting_guide and is_crown_lay) else None
        guide_bvh = sgeom.build_concentric_guide_bvh(
            head_frame, lay, parting_pts=part_pts,
            groove_sigma_m=(parting_guide.get('groove_sigma_m', 0.020) if parting_guide else 0.020),
            groove_depth_m=(parting_guide.get('groove_depth_m', 0.0085) if parting_guide else 0.0085),
            valley_clear_m=(parting_guide.get('valley_clear_m', 0.003) if parting_guide else 0.003),
            pillow_lift_m=(parting_guide.get('pillow_lift_m', 0.0) if parting_guide else 0.0),
        )
        if prev_hair_objs:
            if depsgraph is None:
                bpy.context.view_layer.update()
                seat_dg = bpy.context.evaluated_depsgraph_get()
            else:
                seat_dg = depsgraph
            seat_bvh = hcoll.build_combined_world_bvh(prev_hair_objs, seat_dg)
        else:
            seat_bvh = anatomy_bvh
        max_w, layer_objs, same_layer_trees = lay.get('max_width_px'), [], []
        if isinstance(lay.get('shell'), dict):
            sh_obj = sshell.build_silhouette_volume_shell(
                head_obj, lay, lay['shell'], spec, base, cams, scene, dg, mask_warnings=mask_warnings,
                anatomy_bvh=anatomy_bvh, track_id=track_id, link_to_scene=link_collections,
            )
            if sh_obj is not None:
                sh_obj.data.materials.append(cel_mat)
                layer_objs.append(sh_obj)
                same_layer_trees.append(hcoll.world_bvh_from_object(sh_obj))
        for lk in lay.get('locks', ()):
            lid = lk['id']
            mode = infer_lock_mode(lk)
            config = fairing.settings(lk, layer_fairing)
            view = lk.get('view') or next(iter(cams))
            cam = cams[view]
            samples_v = int(lk.get('samples_v', lay.get('samples_v', 18)))
            thick_m = float(lk.get('thickness_mm', lay.get('thickness_mm', 3.5))) * 0.001
            offset_m = float(lk.get('offset_mm', 0.0)) * 0.001
            profile = str(lk.get('profile', lay.get('profile', 'DIAMOND'))).upper()
            crown_mix = float(lk.get('crown_normal_mix', lay.get('crown_normal_mix', 0.85)))
            root_anchor = spart.infer_root_anchor(lk, lay)
            use_seat = bool(lk.get('seat_root', lay.get('seat_root', True))) and root_anchor == 'none'
            seat_off = float(lk.get('seat_shell_offset_mm', lay.get('seat_shell_offset_mm', 0.6))) * 0.001
            seat_pull = float(lk.get('seat_max_pull_mm', lay.get('seat_max_pull_mm', 3.0))) * 0.001
            clearance_m = float(lk.get('anatomy_clearance_mm', lay.get('anatomy_clearance_mm', 1.4))) * 0.001
            common_kw = dict(
                samples_v=samples_v, extrude_thickness=thick_m, profile=profile,
                offset_m=offset_m, scalp_bvh=anatomy_bvh, clearance_m=clearance_m,
                ref_center=ref_center, tip_collapse=True, compact_profile=True,
                flush_root_taper=bool(lk.get('flush_root_taper', lay.get('flush_root_taper', True))),
                root_exempt_v=float(lk.get('root_exempt_v', 0.14)),
                rigid_ring_clearance=True, crown_normal_mix=crown_mix,
                layer_name=lname,
                seat_bvh=(seat_bvh if use_seat else None),
                seat_shell_offset_m=seat_off, seat_max_pull_m=seat_pull,
                track_id=track_id,
            )
            if mode == 'sculpted_sheet':
                from . import hair_sculpt_spec_sheets as ssheets
                obj, info = ssheets.build_sculpted_sheet_object(
                    lid, lk, lay, cams, scene, img_w, img_h, anatomy_bvh, ref_center, head_frame, common_kw,
                    include_strips=config is not None,
                )
            elif mode == 'spline_3d':
                obj, info = s3d.build_spline3d_lock_object(
                    lid, lk, lay, cams, scene, img_w, img_h, guide_bvh, parting_guide,
                    scalp_bvh if scalp_bvh is not None else anatomy_bvh, anatomy_bvh, ref_center, common_kw, base_dir=base,
                )
            elif mode == 'mask':
                mpath = str((base / lk['mask_png']).resolve())
                obj, info = ctrace.paint_mask_to_lock(
                    lid, cam, scene, mpath, guide_bvh, img_w=img_w, img_h=img_h,
                    seed_px=tuple(lk['seed_px']) if lk.get('seed_px') else None,
                    root_px=tuple(lk['root_px']) if lk.get('root_px') else None,
                    tip_px=tuple(lk['tip_px']) if lk.get('tip_px') else None,
                    root_width_px=lk.get('root_width_px'),
                    smooth_passes=int(lk.get('smooth_passes', 2)),
                    **common_kw,
                )
            elif mode == 'stroke':
                tip_bias = float(lk.get('tip_density_bias', lay.get('tip_density_bias', 0.0)))
                l_px, r_px, c_px = stroke_to_rails_2d(lk['center_px'], lk['widths_px'], samples=samples_v, tip_bias=tip_bias)
                obj, info = ctrace.trace_lock_from_camera(
                    lid, cam, scene, l_px, r_px, img_w, img_h, guide_bvh, center_px=c_px,
                    preserve_rail_pairing=True, **common_kw,
                )
            else:
                tip_bias = float(lk.get('tip_density_bias', lay.get('tip_density_bias', 0.0)))
                l_px = catmull_rom_2d(lk['left_px'], samples_v, tip_bias=tip_bias)
                r_px = catmull_rom_2d(lk['right_px'], samples_v, tip_bias=tip_bias)
                obj, info = ctrace.trace_lock_from_camera(
                    lid, cam, scene, l_px, r_px, img_w, img_h, guide_bvh,
                    preserve_rail_pairing=(tip_bias > 1e-4), **common_kw,
                )

            w_stats = lock_px_width_stats(info.get('traced_left_px', []), info.get('traced_right_px', []))
            if mode != 'sculpted_sheet' and max_w is not None and w_stats['max_px'] > float(max_w) + 1.0:
                bpy.data.objects.remove(obj, do_unlink=True)
                raise RefusalError(
                    f'Traced lock {lid!r} width {w_stats["max_px"]:.1f}px exceeds layer {lname!r} max_width_px={max_w}; '
                    'trace individual fine locks instead of merging a slab!', code='VALIDATION',
                )
            if mode not in ('spline_3d', 'sculpted_sheet'):
                if lk.get('side_view') in cams and lk.get('side_profile_px'):
                    s_cam = cams[lk['side_view']]
                    s_pts = catmull_rom_2d(lk['side_profile_px'], samples_v)
                    dfit.fit_lock_depth_from_camera(
                        obj, cam, s_cam, scene, s_pts, img_w, img_h,
                        strength=float(lk.get('side_strength', 0.85)),
                        pin_root_frac=float(lk.get('pin_root_frac', 0.16)),
                        smooth_passes=int(lk.get('depth_smooth_passes', 3)),
                    )
                spart.apply_root_anchor(
                    obj, parting_guide, scalp_bvh if scalp_bvh is not None else anatomy_bvh, anatomy_bvh, ref_center, lk, lay,
                    guide_bvh=guide_bvh,
                )
            if mode != 'sculpted_sheet':
                curl_lay = dict(lay, root_tuck_mm=0.0) if root_anchor != 'none' else lay
                curl_lk = dict(lk, root_tuck_mm=0.0) if root_anchor != 'none' else lk
                sgeom.apply_lock_tip_curl(obj, ref_center, curl_lk, layer_cfg=curl_lay)
            # Apply final constraints in world space.
            bm_c = bmesh.new()
            try:
                from . import mesh_transform
                mw = obj.matrix_world.copy()
                bm_c.from_mesh(obj.data); mesh_transform.bake(bm_c, mw)
                raw_groups = [] if mode == 'sculpted_sheet' else dfit._lock_ring_groups(obj, bm_c)
                ring_tuples = [(gi / float(max(len(raw_groups) - 1, 1)), idxs) for gi, idxs in enumerate(raw_groups)] if raw_groups else None
                l_clear_m = float(lk.get('layer_clearance_mm', lay.get('layer_clearance_mm', spec.get('layer_clearance_mm', 0.0)))) * 0.001
                if l_clear_m > 1e-6:
                    c_same = bool(lk.get('clear_same_layer', lay.get('clear_same_layer', spec.get('clear_same_layer', False))))
                    c_filt = lk.get('clear_layers', lay.get('clear_layers'))
                    l_trees = [t for ln, t in prev_layer_trees if c_filt is None or ln in c_filt] + (same_layer_trees if c_same else [])
                    if l_trees:
                        l_ex = float(lk.get('layer_root_exempt_v', lay.get('layer_root_exempt_v', spec.get('layer_root_exempt_v', 0.12))))
                        hcoll.enforce_radial_layer_clearance(bm_c, hcoll.MultiColliderBVH(l_trees), l_clear_m, ref_center, root_exempt_v=l_ex, ring_groups=ring_tuples)
                hcoll.enforce_mesh_bvh_clearance_ex(bm_c, anatomy_bvh, clearance_m, ref_center, root_exempt_v=0.0, ring_groups=ring_tuples)
                sgeom.resolve_face_overlaps(bm_c, anatomy_bvh, ref_center, step_m=0.0008, max_passes=8)
                if config:
                    strips = info.get('strips') or [fairing.lock_strip(raw_groups)]
                    report = fairing.finish(bm_c, config, strips, anatomy_bvh, clearance_m)
                mesh_transform.bake(bm_c, mw.inverted()); bm_c.to_mesh(obj.data); obj.data.update()
            finally:
                bm_c.free()
            same_layer_trees.append(hcoll.world_bvh_from_object(obj))
            hcoll.apply_crown_dome_normals(obj.data, ref_center, head_frame['radii'], mix_factor=crown_mix)

            if coll is not None:
                sgeom.move_to_collection(obj, coll)
            obj.data.materials.clear(); obj.data.materials.append(cel_mat)
            obj['angelo_spec_mode'], obj['angelo_spec_view'] = mode, view
            if root_anchor == 'tie':
                from . import hair_sculpt_spec_accessory as sacc
                sacc.stamp_tie_anchor_metadata(obj, spec, lk, lay)
            layer_objs.append(obj)
            reproj = dfit.measure_mesh_reprojection_px(obj, cam, scene, info['traced_left_px'], info['traced_right_px'], img_w, img_h)
            mv_reproj = svis.measure_multiview_reproj_px(
                obj, lk, cams, scene, img_w, img_h,
                tip_bias=float(lk.get('tip_density_bias', lay.get('tip_density_bias', 0.0))),
            )
            lock_records.append({
                'id': lid, 'layer': lname, 'mode': mode, 'view': view,
                **({'fairing': report} if config else {}),
                'tris': sum(max(0, len(p.vertices) - 2) for p in obj.data.polygons),
                'width_px': w_stats, 'reproj_px': reproj, 'multiview_reproj_px': mv_reproj,
                'traced_left_px': info['traced_left_px'], 'traced_right_px': info['traced_right_px'],
            })
        built_by_layer[lname] = layer_objs
        prev_hair_objs.extend(layer_objs)
        prev_layer_trees.extend((lname, t) for t in same_layer_trees)

    from . import hair_sculpt_spec_accessory as sacc
    accessory_objs = sacc.build_spec_accessories_blender(spec, scene, head_frame, track_id=track_id, link_to_scene=link_collections)
    cam0 = cams.get('000') or next(iter(cams.values()), None)
    ref_ortho = float(cam0.data.ortho_scale) if (cam0 and getattr(cam0.data, 'type', '') == 'ORTHO') else 0.330
    outline_mat = svis.apply_hair_outlines(built_by_layer, outline_cfg, track_id=track_id)
    method = srefs.normalize_construction_method(spec.get('construction_method'))
    return {
        'spec': spec, 'parting_guide': parting_guide, 'outline_cfg': outline_cfg, 'outline_mat': outline_mat,
        'construction_method': method, 'accessory_objs': accessory_objs, 'ref_ortho_scale': ref_ortho,
        'paint_over_ready': bool(method and construction_method_preset(method)['paint_over_ready']),
        'built_by_layer': built_by_layer, 'lock_records': lock_records,
        'orig_sigs': orig_sigs, 'anatomy_objs': anatomy_objs, 'mask_warnings': mask_warnings,
        'cel_mat': cel_mat, 'clay_mat': clay_mat, 'head_frame': head_frame,
    }


def audit_spec_build(scene, result, depsgraph=None):
    """Audit topology, UV quality, anatomy-only clearance, parting dip, bare-head preservation & widths."""
    import bpy
    from . import hair_sculpt_inspect as hinspect, hair_sculpt_spec_parting as spart
    from . import hair_sculpt_spec_smooth as ssmooth, hair_sculpt_spec_visuals as svis

    dg = depsgraph if depsgraph is not None else bpy.context.evaluated_depsgraph_get()
    root_hygiene = spart.audit_crown_and_roots(result, dg)
    silhouette_smoothness = ssmooth.audit_scene_silhouette_smoothness(result)
    pguide = result.get('parting_guide')
    crown_pts = [tuple(o.matrix_world @ v.co) for ln, objs in result['built_by_layer'].items()
                 if ln != 'L1_Scalp' for o in objs for v in o.data.vertices]
    parting_dip = svis.measure_parting_dip_from_points(
        crown_pts, (pguide or {}).get('line_pts') or [], result['head_frame']['center'], result['head_frame']['radii'],
    )
    mirror_audit = srefs.audit_left_right_mirroring(result.get('spec') or {})
    native_metrics, *_ = hinspect.audit_hair_scene(scene)
    audit = {
        'native': native_metrics, 'total_locks': len(result['lock_records']), **svis.compute_anatomy_and_layer_stats(result, dg),
        'construction_method': result.get('construction_method'), 'paint_over_ready': bool(result.get('paint_over_ready', False)),
        'root_hygiene': root_hygiene, 'silhouette_smoothness': silhouette_smoothness, 'parting_dip': parting_dip,
        'mirror_audit': mirror_audit, 'mask_warnings': result.get('mask_warnings', []),
        'locks': [{k: v for k, v in r.items() if not k.startswith('traced_')} for r in result['lock_records']],
    }
    if summary := fairing.summarize(result['lock_records']):
        audit['silhouette_fairing'] = summary
    sp = result.get('spec') or {}
    audit['hard_gates'] = srefs.evaluate_spec_hard_gates(audit, max_tris=int(sp.get('max_tris', 15000)), allow_mirroring=bool(sp.get('allow_mirroring', False)))
    return audit
