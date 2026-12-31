# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Diagnostic finalization pipeline for ``angelo_view``: raw baseline caching, before/after
and silhouette diffs, hotspot magnification crops, post-diff HUD annotations, contact-sheet
compositing, and atomic provenance-embedded PNG output.
"""

from . import view_cache, view_compare, view_diag_math, view_free_camera
from .view_png import encode_png
from .view_spec import SILHOUETTE, framing_kind


def _tile_label(plan, index):
    item = plan["item"]
    if type(item) is dict and "axis" in item:
        return item["axis"]
    kind = framing_kind(item)
    if kind == "AXIS":
        return item
    if kind == "FIT":
        return "FIT"
    if kind == "SCENE_CAMERA":
        return "CAM"
    return f"V{index + 1}" if kind == "REUSE" else f"CAM{index + 1}"


def _plan_hotspots(plan, width, height):
    for holder in (plan.get("outline"), plan.get("reference_guide_holder")):
        if not isinstance(holder, dict):
            continue
        if isinstance(holder.get("hotspots"), list) and holder["hotspots"]:
            return holder["hotspots"]
        if isinstance(holder.get("gaps"), list) and holder["gaps"]:
            return view_diag_math.gaps_to_hotspots(holder["gaps"], width, height)
    return []


def _write_one(references, label, png_bytes, provenance=None, camera_pub=None, extra_prov=None):
    """Embed optional provenance and derived-layout metadata, then atomically write via ``new_observation``."""
    import json
    from . import review_provenance, view_png
    data = png_bytes
    embedded = False
    if provenance is not None and data:
        try:
            extra = dict(provenance.get("extra") or {})
            if camera_pub is not None:
                extra["view_camera"] = camera_pub
            if extra_prov:
                extra.update(extra_prov)
            data = review_provenance.embed_png_provenance(data, dict(provenance, extra=extra))
            embedded = True
        except ValueError:
            embedded = False
    if extra_prov and data:
        # Always embed a compact (<256 B) layout/ownership chunk so disk fallback stays verifiable even with huge provenance.
        compact_meta = {k: extra_prov[k] for k in ("derived_layout", "document_epoch", "scene_uid") if k in extra_prov}
        if compact_meta:
            try:
                data = view_png.inject_png_text_chunk(data, "angelo_view_meta", json.dumps(compact_meta, separators=(",", ":")))
            except ValueError:
                pass
    return references.new_observation(label, data=data), embedded


def _enrich_hotspots(hotspots, *, tile_index=None, tile_label=None):
    out = []
    for hs in hotspots or ():
        item = dict(hs, crop_hint=f"HOTSPOT:{hs.get('rank', 1)}")
        if tile_index is not None:
            item["tile_index"] = tile_index
        if tile_label is not None:
            item["tile_label"] = tile_label
        out.append(item)
    return out


def finalize_diagnostic_views(references, plans, encoded, checked, *, public_camera_fn,
                              provenance=None, window=None, objects=None, epoch=None, scene_uid=None):
    """Run strict pipeline: raw capture -> diff -> hotspot crop -> annotate -> sheet/encode -> baseline store.

    Returns ``(views_out, sheet_cams_store, any_provenance_embedded)``.
    """
    from . import view_diagnostics, view_isolate
    from .post_review_guide import _decode_png_bytes_rgba

    shading, annotate, crop = checked["shading"], checked.get("annotate"), checked.get("crop")
    sheet, isolate, against_spec = bool(checked.get("sheet")), bool(checked.get("isolate")), checked.get("against")
    is_hotspot_crop = isinstance(crop, dict) and "hotspot" in crop
    baseline = (
        view_isolate._load_against_baseline(references, against_spec, epoch, scene_uid,
                                            want_sheet=sheet, requested_items=[p["item"] for p in plans])
        if against_spec else None
    )

    tile_arrays, tile_metas, tile_records, raw_sheet_tiles = [], [], [], []
    written, views_out, sheet_cameras_store = [], [], {}
    any_prov_embedded = False

    try:
        for index, plan in enumerate(plans):
            raw_png = plan["cached"]["png"] if plan["cached"] else encoded[index]
            lbl = _tile_label(plan, index)
            curr_rgba = _decode_png_bytes_rgba(raw_png) if ((baseline is not None or is_hotspot_crop or sheet) and raw_png) else None
            extra_fields, hotspots = {}, _plan_hotspots(plan, plan["width"], plan["height"])
            before_tile = heat_tile = max_delta_val = derived_layout = None
            tile_hdr, tile_meta = lbl, {"fg": (235, 242, 255)}

            # Stage 1: Quantitative baseline diff on raw pre-composite pixels (before HUD annotations or crops).
            after_disp = curr_rgba
            if annotate and raw_png and (baseline is not None or is_hotspot_crop):
                ann_png = view_diagnostics.apply_annotations_to_png(
                    raw_png, plan["camera"], annotate, window=window, objects=objects, crop=None)
                after_disp = _decode_png_bytes_rgba(ann_png)
            if baseline is not None and curr_rgba is not None:
                if baseline["is_sheet"]:
                    entry = baseline["tiles_by_key"][view_isolate._item_key(plan["item"])]
                    before_tile, b_cam = entry["rgba"], entry["camera"]
                else:
                    before_tile, b_cam = baseline["rgba"], baseline["camera"]
                cam_match = (view_isolate._cam_fingerprint(b_cam) == view_isolate._cam_fingerprint(plan["camera"])) if isinstance(b_cam, dict) else False
                req_mode = baseline["mode"]
                mode = "HEATMAP" if sheet and req_mode in ("STRIP", "PAIR") else req_mode
                is_sil_diff = (shading == SILHOUETTE and baseline.get("shading") == SILHOUETTE)
                status_tag = ("UNMATCHED CAM" if not cam_match else ("ISO" if isolate else ""))

                if is_hotspot_crop:
                    if is_sil_diff:
                        heat_tile, stats, hs, sil_diff = view_diag_math.compute_silhouette_diff(before_tile, curr_rgba, draw_boxes=False)
                        extra_fields["silhouette_diff"] = sil_diff
                    else:
                        heat_tile, stats, hs = view_diag_math.compute_diff_heatmap(before_tile, curr_rgba, draw_boxes=False, label="")
                    composed = None
                elif sheet:
                    if is_sil_diff:
                        composed, stats, hs, sil_diff = view_diag_math.compute_silhouette_diff(before_tile, curr_rgba, draw_boxes=True, box_prefix=f"{lbl} ")
                        extra_fields["silhouette_diff"] = sil_diff
                        tile_hdr = f"{lbl} IOU {sil_diff['iou']:.2f}"
                    else:
                        composed, stats, hs = view_diag_math.compute_diff_heatmap(before_tile, curr_rgba, draw_boxes=True, label="", box_prefix=f"{lbl} ")
                        tile_hdr = f"{lbl} {stats['changed_pct']:.1f}%" if len(plans) > 6 else f"{lbl} | DIFF {stats['changed_pct']:.1f}%"
                        tile_meta["colorbar_max"] = stats["max_abs_diff"]
                    if not cam_match:
                        tile_hdr += " !"
                        tile_meta["fg"] = (255, 190, 90)
                    heat_tile = composed
                else:
                    from .view_diag_render import _compose_strip_panels
                    pw_s, ph_s = int(curr_rgba.shape[1]), int(curr_rgba.shape[0])
                    aft_hdr = f"AFTER | {status_tag}" if (mode == "PAIR" and status_tag) else "AFTER"
                    hm_post = (mode == "HEATMAP") and bool(annotate or (crop and not is_hotspot_crop))
                    if is_sil_diff and (annotate or hm_post):
                        _h_sil, stats, hs, sil_diff = view_diag_math.compute_silhouette_diff(before_tile, curr_rgba, draw_boxes=True)
                        extra_fields["silhouette_diff"] = sil_diff
                        dh = f"DIFF IOU {sil_diff['iou']:.2f}" + (f" | {status_tag}" if status_tag else "")
                        if mode == "HEATMAP":
                            ann_hm = _decode_png_bytes_rgba(view_diagnostics.apply_annotations_to_png(
                                encode_png(_h_sil, pw_s, ph_s, bottom_up=False), plan["camera"], annotate or (),
                                window=window, objects=objects, crop=None if is_hotspot_crop else crop))
                            composed = _compose_strip_panels([(dh, ann_hm, (255, 235, 130), False, False)],
                                                             int(ann_hm.shape[1]), int(ann_hm.shape[0]), nearest=True)
                        else:
                            panels = [("BEFORE", before_tile, (235, 242, 255), False, False),
                                      (aft_hdr, after_disp, (235, 242, 255), False, False)]
                            if mode == "STRIP":
                                panels.append((dh, _h_sil, (255, 235, 130), False, False))
                            composed = _compose_strip_panels(panels, pw_s, ph_s, nearest=True)
                    elif is_sil_diff:
                        composed, stats, hs, sil_diff = view_diag_math.compose_before_after(
                            before_tile, curr_rgba, mode=mode, is_silhouette=True, status_tag=status_tag)
                        extra_fields["silhouette_diff"] = sil_diff
                    elif annotate or hm_post:
                        # Compute pure diff stats on raw pixels, then apply HUD annotations / crops before adding headers.
                        _h_raw, stats, hs = view_diag_math.compute_diff_heatmap(before_tile, curr_rgba, draw_boxes=True, label="")
                        dh = f"DIFF {stats['changed_pct']:.1f}%" + (f" | {status_tag}" if status_tag else "")
                        if mode == "HEATMAP":
                            ann_hm = _decode_png_bytes_rgba(view_diagnostics.apply_annotations_to_png(
                                encode_png(_h_raw, pw_s, ph_s, bottom_up=False), plan["camera"], annotate or (),
                                window=window, objects=objects, crop=None if is_hotspot_crop else crop))
                            composed = _compose_strip_panels([(dh, ann_hm, (255, 235, 130), True, False)],
                                                             int(ann_hm.shape[1]), int(ann_hm.shape[0]),
                                                             max_delta=stats["max_abs_diff"])
                        else:
                            panels = [("BEFORE", before_tile, (235, 242, 255), False, False),
                                      (aft_hdr, after_disp, (235, 242, 255), False, False)]
                            if mode == "STRIP":
                                panels.append((dh, _h_raw, (255, 235, 130), True, False))
                            composed = _compose_strip_panels(panels, pw_s, ph_s, max_delta=stats["max_abs_diff"])
                    else:
                        composed, stats, hs = view_diag_math.compose_before_after(
                            before_tile, curr_rgba, mode=mode, status_tag=status_tag)
                    heat_tile = composed if mode == "HEATMAP" else None
                    derived_layout = mode

                hotspots = _enrich_hotspots(hs, tile_index=index if sheet else None, tile_label=lbl if sheet else None)
                max_delta_val = stats.get("max_abs_diff")
                ag_rec = {"view_id": baseline["view_id"], "mode": mode, "camera_matched": cam_match}
                if mode != req_mode:
                    ag_rec["requested_mode"] = req_mode
                extra_fields.update(against=ag_rec, diff=stats, hotspots=hotspots)
                if composed is not None:
                    curr_rgba = composed
                    raw_for_out = encode_png(curr_rgba, curr_rgba.shape[1], curr_rgba.shape[0], bottom_up=False)
                else:
                    raw_for_out = raw_png
            else:
                raw_for_out = raw_png
                if isolate and sheet:
                    tile_hdr = f"{lbl} | ISO"

            # Stage 2: Hotspot magnification crop (with contiguous PAIR left/right split & post-upscale brackets).
            if is_hotspot_crop and curr_rgba is not None:
                import numpy as np
                crop_rank = int(crop.get("hotspot", 1))
                use_ann_after = bool(annotate and after_disp is not None and plan.get("pair") is None
                                     and hotspots and 1 <= crop_rank <= len(hotspots))
                crop_after, crop_before, crop_heat = (after_disp if use_ann_after else curr_rgba), before_tile, heat_tile
                lbl_bef, lbl_aft = "BEFORE", "AFTER"
                if plan.get("pair") is not None and view_compare._compare(plan) == "PAIR":
                    pw = int(plan["width"])
                    if curr_rgba.shape[1] >= pw * 2 + view_compare.GAP:
                        crop_before = np.ascontiguousarray(curr_rgba[:, :pw])
                        crop_after = np.ascontiguousarray(curr_rgba[:, pw + view_compare.GAP:pw * 2 + view_compare.GAP])
                        lbl_bef, lbl_aft = "REF", "VIEW"
                elif plan.get("pair") is not None and view_compare._compare(plan) == "HEATMAP":
                    holder = plan.get("outline") or plan.get("reference_guide_holder") or {}
                    if holder.get("raw_heatmap") is not None:
                        crop_heat, crop_after, crop_before = holder["raw_heatmap"], holder.get("raw_view", curr_rgba), holder.get("raw_ref")
                        lbl_bef, lbl_aft = "REF", "VIEW"
                        max_delta_val = (holder.get("diff") or {}).get("max_abs_diff")
                has_valid_hs = bool(hotspots and 1 <= crop_rank <= len(hotspots))
                if annotate and has_valid_hs:
                    if plan.get("pair") is not None and crop_after is not None:
                        ca_c = np.ascontiguousarray(crop_after)
                        crop_after = _decode_png_bytes_rgba(view_diagnostics.apply_annotations_to_png(
                            encode_png(ca_c, int(ca_c.shape[1]), int(ca_c.shape[0]), bottom_up=False),
                            plan["camera"], annotate, window=window, objects=objects, crop=None))
                    if sheet and crop_heat is not None:
                        ch_c = np.ascontiguousarray(crop_heat)
                        crop_heat = _decode_png_bytes_rgba(view_diagnostics.apply_annotations_to_png(
                            encode_png(ch_c, int(ch_c.shape[1]), int(ch_c.shape[0]), bottom_up=False),
                            plan["camera"], annotate, window=window, objects=objects, crop=None))
                cropped, cmeta = view_diag_math.crop_hotspot_panel(
                    crop_after, hotspots, before_rgba=crop_before, heatmap_rgba=crop_heat,
                    rank=crop_rank, pad=float(crop.get("pad", 0.10)),
                    single_panel=sheet, nearest=(shading == SILHOUETTE),
                    label_before=lbl_bef, label_after=lbl_aft, max_delta=max_delta_val,
                )
                if not cmeta.get("cropped") and cmeta.get("reason") == "no_significant_difference":
                    if baseline is None and not plan.get("outline") and not plan.get("reference_guide_holder"):
                        cmeta["reason"] = "no_diff_source"
                curr_rgba = np.ascontiguousarray(cropped)
                raw_for_out = encode_png(curr_rgba, curr_rgba.shape[1], curr_rgba.shape[0], bottom_up=False)
                extra_fields["hotspot_crop"] = cmeta
                if cmeta.get("cropped"):
                    derived_layout = "HOTSPOT_CROP"
                    if sheet:
                        tile_hdr = f"{lbl} | HOTSPOT #{cmeta['hotspot_rank']}"
                if hotspots and "hotspots" not in extra_fields:
                    extra_fields["hotspots"] = _enrich_hotspots(
                        hotspots, tile_index=index if sheet else None, tile_label=lbl if sheet else None)

            # Stage 3: HUD annotations & grid/target crops AFTER diffing so overlays never pollute diff heatmaps.
            if (annotate or (crop and not is_hotspot_crop)) and raw_for_out and derived_layout not in ("STRIP", "PAIR", "HEATMAP", "HOTSPOT_CROP"):
                raw_for_out = view_diagnostics.apply_annotations_to_png(
                    raw_for_out, plan["camera"], annotate or (), window=window, objects=objects,
                    crop=None if is_hotspot_crop else crop,
                )
                if derived_layout is None:
                    derived_layout = "CROPPED" if (crop and not is_hotspot_crop) else "ANNOTATED"
                if sheet or curr_rgba is not None:
                    curr_rgba = _decode_png_bytes_rgba(raw_for_out)

            if sheet:
                tile_arrays.append((tile_hdr, curr_rgba))
                tile_metas.append(tile_meta)
                raw_sheet_tiles.append({
                    "item": plan["item"], "item_key": view_isolate._item_key(plan["item"]), "label": lbl,
                    "png": raw_png, "width": plan["width"], "height": plan["height"], "camera": plan["camera"],
                })
                rec = {"index": index, "view": plan["item"], "framing": framing_kind(plan["item"]),
                       "label": lbl, "source_size": [plan["width"], plan["height"]],
                       "camera": public_camera_fn(plan["camera"])}
                for k in ("depth", "silhouette"):
                    if k in plan:
                        rec[k] = plan[k]
                rec = view_compare.with_pair(plan, rec)
                rec.update(extra_fields)
                tile_records.append(rec)
            else:
                kind = framing_kind(plan["item"])
                label = view_free_camera.label(plan) or f"{plan['item'] if kind != 'REUSE' else 'Reused'} view"
                cam_pub = public_camera_fn(plan["camera"])
                if plan.get("pair") is not None and derived_layout is None:
                    derived_layout = view_compare.LAYOUTS.get(view_compare._compare(plan), "PAIR")
                single_prov = {"document_epoch": epoch, "scene_uid": scene_uid}
                if derived_layout is not None:
                    single_prov["derived_layout"] = derived_layout
                ref, emb = _write_one(references, f"{label} · {shading.lower()}", raw_for_out,
                                      provenance=provenance, camera_pub=cam_pub, extra_prov=single_prov)
                any_prov_embedded = any_prov_embedded or emb
                written.append(ref)
                _strip_keys = ("derived_layout", "sheet_rects", "content_rects", "sheet_items", "sheet_cameras")
                cam_base = {k: v for k, v in plan["camera"].items() if k not in _strip_keys}
                if raw_png and plan.get("pair") is None:
                    view_cache.baselines.put(
                        ref["id"], epoch=epoch, scene_uid=scene_uid, shading=shading, is_sheet=False,
                        png=raw_png, width=plan["width"], height=plan["height"], camera=cam_base,
                        isolate=isolate, targets=checked.get("targets") or (),
                    )
                plan["camera"] = dict(cam_base, shading=shading,
                                      **({"derived_layout": derived_layout} if derived_layout else {}))
                view_rec = dict(ref, view_id=ref["id"], view=plan["item"], framing=kind, shading=shading,
                                camera=cam_pub, cache_hit=plan["cached"] is not None)
                for k in ("depth", "silhouette"):
                    if k in plan:
                        view_rec[k] = plan[k]
                view_rec = view_compare.with_pair(plan, view_rec)
                view_rec.update(extra_fields)
                if curr_rgba is not None:
                    view_rec["width"], view_rec["height"] = int(curr_rgba.shape[1]), int(curr_rgba.shape[0])
                elif "width" not in view_rec:
                    view_rec["width"], view_rec["height"] = int(plan["width"]), int(plan["height"])
                views_out.append(view_rec)

        if sheet:
            sheet_rgba, layout = view_diag_math.compose_contact_sheet(
                tile_arrays, nearest=(shading == SILHOUETTE), tile_meta=tile_metas)
            sheet_png = encode_png(sheet_rgba, sheet_rgba.shape[1], sheet_rgba.shape[0], bottom_up=False)
            sheet_derived = ("DIFF_CONTACT_SHEET"
                             if (baseline is not None or is_hotspot_crop or annotate or crop
                                 or any(p.get("pair") is not None for p in plans))
                             else "CONTACT_SHEET")
            extra_prov = {"derived_layout": sheet_derived, "document_epoch": epoch, "scene_uid": scene_uid,
                          "sheet_items": [p["item"] for p in plans], "sheet_rects": layout["rects"],
                          "content_rects": layout["content_rects"], "grid": [layout["columns"], layout["rows"]]}
            ref, emb = _write_one(references, f"Contact sheet ({len(plans)} views) · {shading.lower()}",
                                  sheet_png, provenance=provenance, extra_prov=extra_prov)
            any_prov_embedded = any_prov_embedded or emb
            written.append(ref)
            view_cache.baselines.put(
                ref["id"], epoch=epoch, scene_uid=scene_uid, shading=shading, is_sheet=True,
                tiles=raw_sheet_tiles, isolate=isolate, targets=checked.get("targets") or (),
            )
            sheet_cameras_store[ref["id"]] = {
                "epoch": epoch, "scene_uid": scene_uid, "source": "SHEET", "shading": shading,
                "derived_layout": sheet_derived,
                "projection": plans[0]["camera"]["projection"], "view_matrix": plans[0]["camera"]["view_matrix"],
                "projection_matrix": plans[0]["camera"]["projection_matrix"], "matrix_world": plans[0]["camera"]["matrix_world"],
                "aspect": plans[0]["camera"].get("aspect", 1.0), "details": {"sheet": True, "tile_count": len(plans)},
                "sheet_rects": layout["rects"], "content_rects": layout["content_rects"],
                "sheet_items": [p["item"] for p in plans], "sheet_cameras": [p["camera"] for p in plans],
            }
            for idx, rec in enumerate(tile_records):
                rec["sheet_rect"], rec["content_rect"] = layout["rects"][idx], layout["content_rects"][idx]
            views_out.append(dict(
                ref, view_id=ref["id"], view="CONTACT_SHEET", framing="CONTACT_SHEET", layout="CONTACT_SHEET",
                sheet=True, shading=shading, width=int(sheet_rgba.shape[1]), height=int(sheet_rgba.shape[0]),
                grid=[layout["columns"], layout["rows"]], tile_size=layout["tile_size"],
                tiles=tile_records, cache_hit=all(p["cached"] is not None for p in plans),
            ))
    except Exception:
        for ref in written:
            references.discard_observation(ref)
        raise
    return views_out, sheet_cameras_store, any_prov_embedded
