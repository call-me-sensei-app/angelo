# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Locked CLI builder, per-layer IoU auditor, and review-sheet renderer for Hair Spec JSON.

Invoke headless via Angelo/Blender:
    Angelo -b --factory-startup -P hair_sculpt_spec_review.py -- path/to/hair_spec.json
"""

import hashlib
import importlib
import json
import math
import os
import pkgutil
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

# Allow direct `-P hair_sculpt_spec_review.py` invocation without external PYTHONPATH boilerplate.
_ADDONS_CORE = str(Path(__file__).resolve().parent.parent)
if _ADDONS_CORE not in sys.path:
    sys.path.insert(0, _ADDONS_CORE)


def _preload_pkg(pkg_name):
    try:
        pkg = importlib.import_module(pkg_name)
    except Exception:
        return
    for _mod_info in pkgutil.walk_packages(getattr(pkg, '__path__', ()), pkg_name + '.'):
        try:
            importlib.import_module(_mod_info.name)
        except Exception:
            pass


# Eagerly import bundled Angelo hair & Cycles render-device submodules before opening .blend files with drivers.
_preload_pkg('angelo_render_device')
_preload_pkg('cycles')
from angelo_agent import (  # noqa: E402,F401
    hair_sculpt_camera_trace as _ctrace,
    hair_sculpt_collision as _hcoll,
    hair_sculpt_core as _core,
    hair_sculpt_depth_fit as dfit,
    hair_sculpt_inspect as _hinspect,
    hair_sculpt_spec_geom as _sgeom,
    hair_sculpt_spec_parting as _spart,
    hair_sculpt_spec_refs as _srefs,
    hair_sculpt_spec_runner as runner,
    hair_sculpt_spec_visuals as _svis,
    owned_paths,
)


def _load_rgba(path):
    im = bpy.data.images.load(str(path), check_existing=False)
    w, h = im.size
    arr = np.empty(w * h * 4, dtype=np.float32)
    im.pixels.foreach_get(arr)
    arr = arr.reshape((h, w, 4))[::-1].copy()
    bpy.data.images.remove(im)
    return arr


def _save_rgba(arr, path):
    target = owned_paths.require_writable(Path(path))
    h, w, _ = arr.shape
    im = bpy.data.images.new('_spec_out', width=w, height=h, alpha=True)
    im.pixels.foreach_set(np.ascontiguousarray(np.clip(arr[::-1], 0.0, 1.0), dtype=np.float32).ravel())
    im.filepath_raw = str(target)
    im.file_format = 'PNG'
    im.save()
    bpy.data.images.remove(im)


def _resize_nn(arr, new_h, new_w):
    h, w, _ = arr.shape
    if h == new_h and w == new_w:
        return arr
    ys = np.clip(np.round(np.linspace(0, h - 1, new_h)).astype(int), 0, h - 1)
    xs = np.clip(np.round(np.linspace(0, w - 1, new_w)).astype(int), 0, w - 1)
    return arr[ys][:, xs]


def _over_white(rgba):
    rgb = rgba[:, :, :3] * rgba[:, :, 3:4] + (1.0 - rgba[:, :, 3:4])
    return np.concatenate([rgb, np.ones_like(rgba[:, :, 3:4])], axis=2)


def _configure_cycles(scene, res=512, samples=24):
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    scene.cycles.samples = int(samples)
    scene.cycles.use_denoising = True
    scene.render.resolution_x = int(res)
    scene.render.resolution_y = int(res)
    scene.render.resolution_percentage = 100
    scene.render.film_transparent = True
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGBA'


def _ensure_top_camera(scene, head_frame, spec, ref_ortho=0.330):
    top_name = spec['cameras'].get('top')
    if top_name and top_name in bpy.data.objects:
        return bpy.data.objects[top_name]
    cam_data = bpy.data.cameras.new('_Spec_Top_Cam')
    cam_data.type = 'ORTHO'
    cam_data.ortho_scale = float(ref_ortho or 0.330)
    cam_obj = bpy.data.objects.new('_Spec_Top_Cam', cam_data)
    scene.collection.objects.link(cam_obj)
    c = head_frame['center']
    cam_obj.location = (c[0], c[1] + 0.006, c[2] + 0.72)
    cam_obj.rotation_euler = (0.0, 0.0, 0.0)
    return cam_obj


def _render_cam(scene, cam_obj, out_path):
    scene.camera = cam_obj
    scene.render.filepath = str(out_path)
    bpy.ops.render.render(write_still=True)
    return _load_rgba(out_path)


def _set_vis(objs, visible):
    for o in objs:
        o.hide_render = not visible
        o.hide_viewport = not visible


def _set_mat(objs, mat, outline_mat=None):
    for o in objs:
        if o.type == 'MESH' and o.data is not None:
            o.data.materials.clear()
            o.data.materials.append(mat)
            if outline_mat is not None and o.modifiers.get(_svis.OUTLINE_MOD_NAME) is not None:
                o.data.materials.append(outline_mat)


def _draw_polyline(canvas, pts, color, thickness=1):
    h, w, _ = canvas.shape
    c = np.array(color, dtype=np.float32)
    for i in range(len(pts) - 1):
        x0, y0 = float(pts[i][0]), float(pts[i][1])
        x1, y1 = float(pts[i + 1][0]), float(pts[i + 1][1])
        steps = max(2, int(math.ceil(math.hypot(x1 - x0, y1 - y0) * 1.5)))
        for s in range(steps + 1):
            t = s / float(steps)
            px = int(round(x0 + (x1 - x0) * t))
            py = int(round(y0 + (y1 - y0) * t))
            for dy in range(-thickness, thickness + 1):
                for dx in range(-thickness, thickness + 1):
                    yy, xx = py + dy, px + dx
                    if 0 <= yy < h and 0 <= xx < w:
                        canvas[yy, xx, :3] = c
                        canvas[yy, xx, 3] = 1.0


def _mask_iou(pred_alpha, ref_mask_bool):
    pred = pred_alpha > 0.45
    inter = int(np.logical_and(pred, ref_mask_bool).sum())
    union = int(np.logical_or(pred, ref_mask_bool).sum())
    return round(inter / float(union), 4) if union > 0 else 1.0


def _orig_hair_bool(orig_rgba, bare_rgba=None, map_rgba=None):
    from angelo_agent import hair_sculpt_spec_compile as _scomp
    return _scomp.extract_orig_hair_mask(orig_rgba, bare_rgba=bare_rgba, map_rgba=map_rgba)


def _render_crown_closeup(scene, result, orig_mesh_objs, tmp_dir, out_path, cell=256):
    _svis.render_crown_closeup(
        scene, result, orig_mesh_objs, tmp_dir, out_path,
        render_fn=_render_cam, resize_fn=_resize_nn, over_white_fn=_over_white,
        save_fn=_save_rgba, set_vis_fn=_set_vis, set_mat_fn=_set_mat, cell=cell,
    )


def run_spec_cli(spec_path, mode='full'):
    # Every build renders the complete full review suite (exploded cumulative + isolated, crown close-up,
    # signed silhouette diff with 64px grid, ID matte, and both-sides individual locks) — no stripped quick mode.
    effective_mode = 'full'
    spec_file = Path(spec_path).resolve()
    base_dir = spec_file.parent
    spec_text = spec_file.read_text(encoding='utf-8')
    spec_sha256 = hashlib.sha256(spec_text.encode('utf-8')).hexdigest()
    spec = json.loads(spec_text)

    src_blend = (base_dir / spec['source_blend']).resolve()
    # Warm up Cycles CPU device initialization on the factory startup scene before opening user .blend drivers.
    _configure_cycles(bpy.context.scene, res=8, samples=1)
    tmp_dir = owned_paths.require_writable(base_dir / '.spec_renders')
    bpy.context.scene.render.filepath = str(tmp_dir / '_warmup.png')
    tmp_dir.mkdir(exist_ok=True)
    try:
        bpy.ops.render.render(write_still=False)
    except Exception:
        pass
    bpy.ops.wm.open_mainfile(filepath=str(src_blend), use_scripts=False)
    scene = bpy.context.scene
    orig_mesh_objs = [o for o in bpy.data.objects if o.type == 'MESH']
    preflight = runner.preflight_spec_widths(spec)
    result = runner.build_hair_from_spec(spec, base_dir, scene)
    audit = runner.audit_spec_build(scene, result)
    audit['preflight_widths'] = preflight

    out_blend = owned_paths.require_writable((base_dir / spec.get('output_blend', 'Character - Angelo Spec.blend')).resolve())

    # Render setup (full quality on every pass)
    tmp_dir.mkdir(exist_ok=True)
    res = int(spec.get('render_res', 512))
    samples = int(spec.get('render_samples', 24))
    _configure_cycles(scene, res=res, samples=samples)

    cams = {k: bpy.data.objects[v] for k, v in spec['cameras'].items() if v in bpy.data.objects}
    cams['top'] = _ensure_top_camera(scene, result['head_frame'], spec, ref_ortho=result.get('ref_ortho_scale', 0.330))
    views_4 = ['000', '090', '180', '270']
    views_5 = ['000', '090', '180', '270', 'top']
    all_hair = [o for objs in result['built_by_layer'].values() for o in objs]
    acc_objs = list(result.get('accessory_objs') or ())
    acc_mats = [list(o.data.materials) for o in acc_objs]
    layer_names = list(result['built_by_layer'].keys())
    refs = spec.get('review_references', {})
    cell = 384

    # 1. Full 5-view Cel (with optional 3D inverted-hull outlines) & Warm Clay (outlines OFF for clean sculpt shading)!
    cel_5, clay_5 = {}, {}
    orig_iou = {}
    outline_cfg = result.get('outline_cfg') or {'enabled': False, 'mode': 'none'}
    outline_mat = result.get('outline_mat')
    _set_vis(orig_mesh_objs, True); _set_vis(all_hair, True); _set_vis(acc_objs, True)
    _set_mat(all_hair, result['cel_mat'], outline_mat=outline_mat)
    _svis.set_outlines_enabled(all_hair, outline_cfg.get('enabled') and outline_cfg.get('mode') in ('inverted_hull', 'both'))
    for v in views_5:
        raw_cel = _render_cam(scene, cams[v], tmp_dir / f'cel_{v}.png')
        if v == '000' and float(raw_cel[:, :, 3].max()) < 0.05:
            raise RuntimeError('Cycles rendered an empty frame on 000 | Front — aborting instead of publishing blank sheets')
        cel_5[v] = _over_white(raw_cel)

    _svis.set_outlines_enabled(all_hair, False)
    _set_mat(all_hair + acc_objs, result['clay_mat'])
    for v in views_5:
        clay_5[v] = _over_white(_render_cam(scene, cams[v], tmp_dir / f'clay_{v}.png'))

    # Holdout matte render for exact visible-hair IoU + signed diff (Red missing / Cyan excess, 64px grid) + Color ID!
    diff_tiles, diff_stats = [], {}
    for o in orig_mesh_objs + acc_objs:
        o.is_holdout = True
    for v in views_4:
        matte = _render_cam(scene, cams[v], tmp_dir / f'matte_{v}.png')
        orig_p = refs.get('orig_views', {}).get(v)
        if orig_p and (base_dir / orig_p).exists():
            orig_im = _resize_nn(_load_rgba(base_dir / orig_p), res, res)
            bare_p = refs.get('bare_views', {}).get(v)
            bare_im = _resize_nn(_load_rgba(base_dir / bare_p), res, res) if (bare_p and (base_dir / bare_p).exists()) else None
            map_p = refs.get('map_views', {}).get(v)
            map_im = _resize_nn(_load_rgba(base_dir / map_p), res, res) if (map_p and (base_dir / map_p).exists()) else None
            o_bool = _orig_hair_bool(orig_im, bare_im, map_im)
            dtile, dstat = _srefs.compose_silhouette_diff_tile(matte[:, :, 3], o_bool, grid_step_px=max(32, res // 8))
            orig_iou[v], diff_stats[v] = dstat['iou'], dstat
            diff_tiles.append(_resize_nn(dtile, cell, cell))
        else:
            diff_tiles.append(np.ones((cell, cell, 4), np.float32))
    _save_rgba(np.hstack(diff_tiles), base_dir / 'silhouette_diff_4view.png')

    id_mat = _sgeom.build_id_matte_material()
    id_legend = _sgeom.assign_lock_id_colors(result['built_by_layer'])
    _set_mat(all_hair, id_mat)
    from angelo_agent import hair_sculpt_spec_map_audit as _smaudit
    id_raw = _smaudit.render_id_mattes_standard(scene, cams, views_4, tmp_dir, _render_cam, _over_white)
    id_row = [_resize_nn(id_raw[v], cell, cell) for v in views_4]
    _save_rgba(np.hstack(id_row), base_dir / 'id_matte_4view.png')
    if outline_cfg.get('enabled') and outline_cfg.get('mode') in ('id_edge', 'both'):
        for v in views_4:
            cel_5[v] = _svis.composite_id_outlines(
                cel_5[v], id_raw[v], color_rgb=outline_cfg['color_rgb'],
                strength=outline_cfg['id_edge_strength'], inner_ratio=outline_cfg.get('inner_edge_ratio', 0.58),
            )
            _save_rgba(cel_5[v], tmp_dir / f'cel_outlined_{v}.png')
    owned_paths.require_writable(base_dir / 'id_matte_legend.json').write_text(json.dumps(id_legend, indent=2), encoding='utf-8')
    frag, struct = _smaudit.run_review_id_audits(id_raw, id_legend, spec, base_dir, _load_rgba)
    audit['id_matte_fragments'] = frag
    if struct is not None:
        audit['map_structure_fidelity'] = struct
    from angelo_agent import hair_sculpt_spec_deep_audit as _sdeep
    audit.update(_sdeep.audit_built_hair_geometry(result, spec))
    _sdeep.annotate_observed_and_viewport_links(audit, result['built_by_layer'], inferred_locks=audit.get('inferred_locks', ()))
    audit['hard_gates'] = _srefs.evaluate_spec_hard_gates(audit)

    for o in orig_mesh_objs + acc_objs:
        o.is_holdout = False
    for o, ms in zip(acc_objs, acc_mats):
        o.data.materials.clear()
        for m in ms: o.data.materials.append(m)

    # Restore cel material (+ outlines for saved .blend), render close-up crown parting + rear nape check, and save .blend.
    _set_mat(all_hair, result['cel_mat'], outline_mat=outline_mat)
    _svis.set_outlines_enabled(all_hair, outline_cfg.get('enabled') and outline_cfg.get('mode') in ('inverted_hull', 'both'))
    _render_crown_closeup(scene, result, orig_mesh_objs, tmp_dir, base_dir / 'crown_parting_closeup.png', cell=cell)
    if spec.get('render_turntable_8view'):
        from angelo_agent import hair_sculpt_spec_sheets as _ssheets
        _ssheets.render_turntable_8view(
            scene, result, orig_mesh_objs, tmp_dir, base_dir / 'turntable_8view.png',
            render_fn=_render_cam, resize_fn=_resize_nn, over_white_fn=_over_white,
            save_fn=_save_rgba, set_vis_fn=_set_vis, set_mat_fn=_set_mat, cell=256,
        )
    _svis.set_outlines_enabled(all_hair, False)
    audit['orig_silhouette_iou'] = orig_iou
    _sgeom.store_spec_in_blend(spec, spec_sha256, audit_summary=audit)
    _svis.set_outlines_enabled(all_hair, outline_cfg.get('enabled') and outline_cfg.get('mode') in ('inverted_hull', 'both'))
    bpy.ops.wm.save_as_mainfile(filepath=str(out_blend))
    _svis.set_outlines_enabled(all_hair, False)

    # Compose five_view_comparison.png (Orig | Sheet1 Row6 | Cel | Warm Clay) with explicit INFERRED badge on Overhead!
    orig_row, s1_row, cel_row, clay_row = [], [], [], []
    for v in views_5:
        op = refs.get('orig_views', {}).get(v)
        otile = _resize_nn(_over_white(_load_rgba(base_dir / op)), cell, cell) if (op and (base_dir / op).exists()) else np.ones((cell, cell, 4), np.float32)
        if v == 'top' and op and (base_dir / op).exists():
            otile = _svis.stamp_inferred_badge(otile, 'INFERRED')
        orig_row.append(otile)
        s1p = refs.get('sheet1_row6_views', {}).get(v) or refs.get('map_views', {}).get(v)
        s1_row.append(_resize_nn(_over_white(_load_rgba(base_dir / s1p)), cell, cell) if (s1p and (base_dir / s1p).exists()) else np.ones((cell, cell, 4), np.float32))
        cel_row.append(_resize_nn(cel_5[v], cell, cell))
        clay_row.append(_resize_nn(clay_5[v], cell, cell))
    _save_rgba(np.vstack([np.hstack(orig_row), np.hstack(s1_row), np.hstack(cel_row), np.hstack(clay_row)]),
               base_dir / 'five_view_comparison.png')

    # 2. Isolated per-layer renders with bare-head holdout occlusion + signed per-layer 64px-grid Sheet-2 diff!
    iso_iou, iso_diff_stats, side_rows, iso_5_rows, iso_diff_rows = {}, {}, [], [], []
    _set_vis(orig_mesh_objs, True)
    for o in orig_mesh_objs:
        o.is_holdout = True
    _set_mat(all_hair, result['clay_mat'])
    bare_ghosts = {}
    for v in views_4:
        bp = refs.get('bare_views', {}).get(v)
        bare_ghosts[v] = (0.78 + 0.22 * _over_white(_resize_nn(_load_rgba(base_dir / bp), cell, cell))[:, :, :3]) if (bp and (base_dir / bp).exists()) else np.ones((cell, cell, 3), np.float32)

    for lname in layer_names:
        _set_vis(all_hair, False)
        _set_vis(result['built_by_layer'][lname], True)
        iso_iou[lname], iso_diff_stats[lname] = {}, {}
        pair_cells, five_cells, diff_cells = [], [], []
        for v in views_5:
            ren = _render_cam(scene, cams[v], tmp_dir / f'iso_{lname}_{v}.png')
            ren_c = _resize_nn(ren, cell, cell)
            bg = bare_ghosts.get(v, np.ones((cell, cell, 3), np.float32))
            a = ren_c[:, :, 3:4]
            comp = np.concatenate([ren_c[:, :, :3] * a + bg * (1.0 - a), np.ones_like(a)], axis=2)
            five_cells.append(comp)
            if v in views_4:
                mp = refs.get('isolated_masks', {}).get(lname, {}).get(v)
                if mp and (base_dir / mp).exists():
                    ref_m = _resize_nn(_load_rgba(base_dir / mp), res, res)
                    ref_bool = ref_m[:, :, 3] > 0.35
                    dtile, dstat = _srefs.compose_silhouette_diff_tile(ren[:, :, 3], ref_bool, grid_step_px=max(32, res // 8))
                    if int(ref_bool.sum()) > 10:
                        iso_iou[lname][v] = dstat['iou']
                        iso_diff_stats[lname][v] = dstat
                    diff_cells.append(_resize_nn(dtile, cell, cell))
                    ref_c = _resize_nn(ref_m, cell, cell)
                    ra = ref_c[:, :, 3:4]
                    ref_comp = np.concatenate([ref_c[:, :, :3] * ra + bg * (1.0 - ra), np.ones_like(ra)], axis=2)
                    pair_cells.extend([ref_comp, comp])
                else:
                    pair_cells.extend([np.ones((cell, cell, 4), np.float32), comp])
                    diff_cells.append(np.ones((cell, cell, 4), np.float32))
        side_rows.append(np.hstack(pair_cells))
        iso_5_rows.append(np.hstack(five_cells))
        iso_diff_rows.append(np.hstack(diff_cells))
    _save_rgba(np.vstack(side_rows), base_dir / 'isolated_vs_sheet2_side_by_side.png')
    _save_rgba(np.vstack(iso_5_rows), base_dir / 'exploded_6_layers_isolated.png')
    _save_rgba(np.vstack(iso_diff_rows), base_dir / 'isolated_diff_6layer.png')
    for o in orig_mesh_objs:
        o.is_holdout = False

    # 3. Traced 3D lock rails projected onto Original Turnaround (verifying true traced fine locks!)
    palette = [
        (0.95, 0.20, 0.20), (0.15, 0.85, 0.30), (0.15, 0.55, 0.98),
        (0.98, 0.72, 0.10), (0.90, 0.25, 0.85), (0.10, 0.88, 0.88),
    ]
    rail_cells = []
    img_w, img_h = int(spec.get('img_w', 512)), int(spec.get('img_h', 512))
    for v in views_4:
        op = refs.get('orig_views', {}).get(v)
        bg = _resize_nn(_over_white(_load_rgba(base_dir / op)), img_h, img_w) if (op and (base_dir / op).exists()) else np.ones((img_h, img_w, 4), np.float32)
        bg[:, :, :3] = 0.45 + 0.55 * bg[:, :, :3]
        for idx, rec in enumerate(result['lock_records']):
            if rec['view'] != v:
                continue
            col = palette[idx % len(palette)]
            _draw_polyline(bg, rec['traced_left_px'], col, thickness=1)
            _draw_polyline(bg, rec['traced_right_px'], col, thickness=1)
        rail_cells.append(_resize_nn(bg, cell, cell))
    # 5th column: Top Overhead view projecting actual 3D lock spines + yellow parting line!
    top_op = refs.get('orig_views', {}).get('top')
    top_bg = _resize_nn(_over_white(_load_rgba(base_dir / top_op)), img_h, img_w) if (top_op and (base_dir / top_op).exists()) else np.ones((img_h, img_w, 4), np.float32)
    top_bg[:, :, :3] = 0.50 + 0.50 * top_bg[:, :, :3]
    for idx, o in enumerate(all_hair):
        if o.name.startswith('L1 |') or 'Fitted scalp' in o.name:
            continue
        parsed = _spart._read_lock_rings(o)
        if not parsed:
            continue
        rings, nu, _nv, _tip = parsed
        sub = rings[:max(3, len(rings) // 2)]
        l_pxs = [dfit.world_to_camera_px(cams['top'], scene, f[0], img_w, img_h) for f, _b in sub]
        r_pxs = [dfit.world_to_camera_px(cams['top'], scene, f[-1], img_w, img_h) for f, _b in sub]
        _draw_polyline(top_bg, l_pxs, palette[idx % len(palette)], thickness=1)
        _draw_polyline(top_bg, r_pxs, palette[idx % len(palette)], thickness=1)
    if isinstance(spec.get('parting'), dict) and spec['parting'].get('line_xyz'):
        p_pxs = [dfit.world_to_camera_px(cams['top'], scene, Vector(p), img_w, img_h) for p in spec['parting']['line_xyz']]
        _draw_polyline(top_bg, p_pxs, (1.0, 0.92, 0.05), thickness=2)
    rail_cells.append(_resize_nn(top_bg, cell, cell))
    _save_rgba(np.hstack(rail_cells), base_dir / 'traced_rails_overlay.png')

    # 4. Always render cumulative 6-layer assembly + both-sides individual locks + benchmark strip (no quick skip!)
    _set_vis(orig_mesh_objs, True)
    _set_mat(all_hair, result['cel_mat'], outline_mat=outline_mat)
    _svis.set_outlines_enabled(all_hair, outline_cfg.get('enabled') and outline_cfg.get('mode') in ('inverted_hull', 'both'))
    cum_rows, shown = [], []
    for lname in layer_names:
        shown.extend(result['built_by_layer'][lname])
        _set_vis(all_hair, False)
        _set_vis(shown, True)
        row_c = [_resize_nn(_over_white(_render_cam(scene, cams[v], tmp_dir / f'cum_{lname}_{v}.png')), cell, cell) for v in views_5]
        cum_rows.append(np.hstack(row_c))
    _save_rgba(np.vstack(cum_rows), base_dir / 'exploded_6_layers_assembly.png')

    _svis.set_outlines_enabled(all_hair, False)
    _set_vis(orig_mesh_objs, False)
    _set_vis(all_hair, False)
    _set_mat(all_hair, result['clay_mat'])
    det_cam_d = bpy.data.cameras.new('_Spec_Det_Cam'); det_cam_d.type = 'ORTHO'
    det_cam = bpy.data.objects.new('_Spec_Det_Cam', det_cam_d)
    scene.collection.objects.link(det_cam)
    _configure_cycles(scene, res=192, samples=16)
    non_scalp_layers = [ln for ln in layer_names if result['built_by_layer'][ln] and ln != 'L1_Scalp']
    per_l = max(1, 24 // max(len(non_scalp_layers), 1))
    sample_locks = [o for ln in non_scalp_layers for o in result['built_by_layer'][ln][::max(1, len(result['built_by_layer'][ln]) // per_l)][:per_l]][:24]
    det_tiles, rc = [], Vector(result['head_frame']['center'])
    for o in sample_locks:
        _set_vis([o], True)
        pts = [o.matrix_world @ v.co for v in o.data.vertices]
        ctr = sum(pts, Vector((0, 0, 0))) / float(max(len(pts), 1))
        span = max((p - ctr).length for p in pts) if pts else 0.05
        det_cam_d.ortho_scale = max(0.05, 2.35 * span)
        rad = Vector((ctr.x - rc.x, ctr.y - rc.y, 0.15 * (ctr.z - rc.z)))
        rad = rad.normalized() if rad.length > 1e-4 else Vector((0, -1, 0))
        pair = []
        for sgn in (1.0, -1.0):
            det_cam.location = ctr + rad * (0.55 * sgn)
            det_cam.rotation_euler = (ctr - det_cam.location).to_track_quat('-Z', 'Y').to_euler()
            pair.append(_over_white(_render_cam(scene, det_cam, tmp_dir / f"det_{''.join(c if c.isalnum() or c in '._-' else '_' for c in o.name)}_{sgn}.png")))
        det_tiles.append(np.hstack(pair))
        _set_vis([o], False)
    if det_tiles:
        while len(det_tiles) % 4 != 0:
            det_tiles.append(np.ones_like(det_tiles[0]))
        _save_rgba(np.vstack([np.hstack(det_tiles[i:i + 4]) for i in range(0, len(det_tiles), 4)]), base_dir / 'individual_locks_both_sides.png')
    bpy.data.objects.remove(det_cam, do_unlink=True)
    _save_rgba(np.vstack([np.hstack(r) for r in (orig_row[:3], cel_row[:3], clay_row[:3])]), base_dir / 'benchmark_spec_run.png')

    review_sheets = [s for s in _srefs.SPEC_REVIEW_REQUIRED_SHEETS if (base_dir / s).exists()]
    audit['orig_silhouette_iou'] = orig_iou
    audit['silhouette_diff_stats'] = diff_stats
    audit['isolated_sheet2_iou'] = iso_iou
    audit['isolated_sheet2_diff_stats'] = iso_diff_stats
    audit['review_sheets'] = review_sheets
    audit['spec_path'] = str(spec_file)
    audit['spec_sha256'] = spec_sha256
    audit['output_blend'] = str(out_blend)
    audit['mode'] = effective_mode
    owned_paths.require_writable(base_dir / 'audit_spec.json').write_text(json.dumps(audit, indent=2), encoding='utf-8')
    print(json.dumps({
        'spec_sha256': spec_sha256[:16], 'mode': effective_mode, 'review_sheets': review_sheets,
        'total_locks': audit['total_locks'], 'total_tris': audit['total_tris'], 'layer_tris': audit['layer_tris'],
        'layer_width_stats': audit['layer_width_stats'], 'anatomy_intersecting_locks': audit['anatomy_intersecting_locks'],
        'anatomy_intersecting_names': audit['anatomy_intersecting_names'], 'bare_head_preserved': audit['bare_head_preserved'],
        'lock_median_width_px': audit['lock_median_width_px'], 'lock_max_width_px': audit['lock_max_width_px'],
        'orig_silhouette_iou': orig_iou, 'silhouette_diff_stats': diff_stats, 'isolated_sheet2_iou': iso_iou,
        'root_hygiene': audit.get('root_hygiene'), 'parting_dip': audit.get('parting_dip'),
        'mirror_audit': audit.get('mirror_audit'), 'id_matte_fragments': audit.get('id_matte_fragments'),
        'map_structure_fidelity': audit.get('map_structure_fidelity'),
        'hard_gates': audit.get('hard_gates'), 'native_audit': audit['native'],
        'silhouette_fairing': audit.get('silhouette_fairing'), 'mask_warnings': audit.get('mask_warnings'),
    }, indent=2))
    hg = audit.get('hard_gates') or {}
    print('HARD_GATES:', 'PASS' if hg.get('passed') else f"FAIL {hg.get('failures')}")


if __name__ == '__main__':
    argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
    if not argv:
        raise SystemExit('Usage: Angelo -b --factory-startup -P hair_sculpt_spec_review.py -- <hair_spec.json>')
    run_spec_cli(argv[0], mode='full')
