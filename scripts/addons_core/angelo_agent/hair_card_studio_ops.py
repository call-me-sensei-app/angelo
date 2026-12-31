# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged & live Blender 5.3 kernels for Hair Card Studio (create, edit, view, read-only inspect)."""

import json
import os
import tempfile

import bpy
import numpy as np

from .action_budget import _update_stage
from .action_context import _readback
from .hair_card_audit_math import audit_hair_card_build
from .hair_card_build import (
    _xform_pts,
    build_guide_curve_data,
    build_guide_preview_obj,
    extract_external_guides,
    hide_source_targets,
    load_external_guides,
    read_studio_meta,
    require_editable,
    resolve_head_verts_tris,
    resolve_obj,
    stage_new_obj,
    store_external_guides,
    store_studio_meta,
    sync_accessories,
    write_card_mesh_data,
)
from .hair_card_geom_math import build_hair_card_mesh
from .hair_card_groom_math import solve_hair_card_layers
from .hair_card_scalp_math import build_scalp_chart, pack_scalp_chart, unpack_scalp_chart
from .hair_card_shader import build_hair_card_material
from .hair_card_studio_presets import build_preset_recipe, preset_catalog_summary
from .hair_card_studio_spec import (
    ATLAS_SLOTS,
    CARD_PROFILES,
    COLOR_PRESETS,
    FLOW_TYPES,
    HAIR_CARD_MODE_PROP,
    HAIR_CARD_STUDIO_PROP,
    STYLE_PRESETS,
    apply_recipe_patches,
    parse_recipe_json,
    validate_recipe,
)
from .hair_card_studio_view import render_hair_card_triptych, set_hair_card_display_mode
from .refusal_codes import RefusalError
from .v300_path_guard import require_write_path


def _is_staged(context):
    return hasattr(context, "track_id") and hasattr(context, "extras")


def apply_create_hair_cards(context, obj, operation):
    """Staged / live kernel for ``create_hair_cards``: builds AAA procedural or converted hair cards."""
    p = operation["parameters"]
    scene = context.scene
    staged = _is_staged(context)
    stage = context if staged else None

    head_ref = p.get("head_object")
    if head_ref is not None:
        head_obj = resolve_obj(context, scene, head_ref)
        if head_obj is None or head_obj.type != "MESH" or head_obj.data is None:
            raise RefusalError(f"create_hair_cards: head_object '{head_ref}' was not found or is not a MESH", code="VALIDATION")
    else:
        head_obj = obj if (obj is not None and obj.type == "MESH") else None
    raw_src = p.get("source_object")
    src_obj = resolve_obj(context, scene, raw_src)
    if raw_src and (src_obj is None or (not staged and scene.objects.get(src_obj.name) != src_obj)):
        raise RefusalError(f"create_hair_cards: source_object '{raw_src}' was not found in scene", code="VALIDATION")
    src_mode = str(p.get("source_mode") or "PRESET").upper()
    if src_mode == "PRESET" and src_obj is not None:
        src_mode = "FROM_CURVES" if (src_obj.type in ("CURVE", "CURVES") or (src_obj.type == "EMPTY" and "angelo_hair_guide_cage_v1" in src_obj)) else "FROM_MESH"
    facing_axis = str(p.get("facing_axis") or "AUTO")

    hide_source = src_obj is not None and p.get("hide_source", True)
    hide_targets = hide_source_targets(src_obj, scene) if hide_source and not staged else []
    if hide_source and staged:
        original = (getattr(context, "originals", None) or {}).get(raw_src)
        live_scene = getattr(context, "live_scene", None)
        if original is not None and live_scene is not None:
            hide_source_targets(original, live_scene)

    card_style = str(p.get("card_style") or "STANDARD").upper()
    if card_style in ("ANIME_BLADES", "REALISTIC_LAYERS"):
        if src_mode == "PRESET":
            raise RefusalError(
                f"create_hair_cards: card_style='{card_style}' requires source_mode='FROM_MESH' (or 'FROM_CURVES' for ANIME_BLADES) with source_object",
                code="VALIDATION",
            )
        if src_mode == "FROM_CURVES" and card_style == "REALISTIC_LAYERS":
            raise RefusalError(
                "create_hair_cards: card_style='REALISTIC_LAYERS' requires source_mode='FROM_MESH' (for FROM_CURVES use 'ANIME_BLADES' or 'STANDARD')",
                code="VALIDATION",
            )
        from .studios.anyhair.pipeline_dispatch import run_hair_card_studio_v2
        return run_hair_card_studio_v2(
            context, head_obj, src_obj, src_mode, card_style, operation,
            staged=staged, stage=stage, hide_source=hide_source,
            hide_targets=hide_targets, raw_src=raw_src,
        )

    hv, ht, head_name = resolve_head_verts_tris(head_obj)
    try:
        raw_rec = parse_recipe_json(p.get("recipe_json"))
        if raw_rec is not None:
            recipe = validate_recipe(raw_rec)
        else:
            recipe = build_preset_recipe(
                p.get("preset", "LAYERED_BOB"),
                color_preset=p.get("color_preset"),
                seed=p.get("seed"),
                tri_budget=p.get("tri_budget"),
                atlas_resolution=p.get("atlas_resolution"),
                shader_profile=p.get("shader_profile"),
                include_accessories=bool(p.get("include_accessories", True)),
            )
    except (ValueError, TypeError) as exc:
        raise RefusalError(f"create_hair_cards: {exc}", code="VALIDATION") from exc

    ext_guides = None
    if src_mode in ("FROM_MESH", "FROM_CURVES"):
        if src_obj is None:
            raise RefusalError(f"create_hair_cards: source_mode='{src_mode}' requires source_object", code="VALIDATION")
        try:
            ext_guides = extract_external_guides(src_obj, hv, ht, facing_axis=facing_axis, seed=recipe["seed"], scene=scene)
            if staged and src_obj.type == "EMPTY" and (ext_guides is None or len(ext_guides) == 0):
                live_sc = getattr(context, "live_scene", None)
                orig_src = (getattr(context, "originals", None) or {}).get(p.get("source_object"))
                if orig_src is None and live_sc is not None:
                    from .studios.hair_salon.guide_cage_tx import logical_root_name as _lrn
                    orig_src = live_sc.objects.get(_lrn(src_obj.name))
                if orig_src is not None:
                    ext_guides = extract_external_guides(orig_src, hv, ht, facing_axis=facing_axis, seed=recipe["seed"], scene=live_sc)
        except (ValueError, TypeError, OverflowError, json.JSONDecodeError) as exc:
            raise RefusalError(f"create_hair_cards: {exc}", code="VALIDATION") from exc
        if ext_guides is None or len(ext_guides) == 0:
            raise RefusalError(f"create_hair_cards: could not extract hair guides from '{src_obj.name}'", code="VALIDATION")
        recipe["layers"] = [
            {
                "id": "scalp_cap", "name": "Scalp Cap", "tier": "cap", "shell": 0, "color_hex": "#72C8F0",
                "intent": "Scalp underlay for converted guides.",
                "region": {"band": [0.0, None], "fade_start": 0.0, "fade_end": 0.05},
                "flow": {"type": "cap"}, "shape": {"length_hu": 0.05},
                "cards": {"slot": "STUBBLE", "profile": "FLAT", "width_hu": 0.05, "density": 1.0},
            },
            {
                "id": "converted_cards", "name": "Converted Hair Cards", "tier": "structural", "shell": 1, "color_hex": "#F7D982",
                "intent": f"Converted from {src_obj.name} ({src_mode}).",
                "region": {"band": [0.0, None]}, "flow": {"type": "guides"},
                "shape": {"length_hu": 0.6, "clump_count": 20},
                "cards": {"slot": "MIX", "profile": "ARCH", "width_hu": 0.075, "count": min(900, max(32, len(ext_guides))), "segments": 11, "arch_height": 0.12},
            },
        ]
        try:
            recipe = validate_recipe(recipe)
        except (ValueError, TypeError) as exc:
            raise RefusalError(f"create_hair_cards: {exc}", code="VALIDATION") from exc

    chart = build_scalp_chart(hv, ht, facing_axis=facing_axis, hairline_cfg=recipe["hairline"])
    solved = solve_hair_card_layers(chart, recipe, external_guides=ext_guides)
    build_res = build_hair_card_mesh(chart, solved, recipe)

    gname = str(p.get("name") or "Angelo_HairCards")
    me = bpy.data.meshes.new(f"{gname}_Mesh")
    if stage is not None:
        stage.track_id(me)
    write_card_mesh_data(me, build_res)

    keep_imgs = context.extras.setdefault("v330_keep_images", []) if staged else None
    tex_mat, atlas = build_hair_card_material(f"{gname}_Mat", recipe, stage=stage, keep_images=keep_imgs)
    me.materials.append(tex_mat)

    hair_obj = bpy.data.objects.new(gname, me)
    hair_obj["angelo_hc_textured_mat"] = tex_mat.name
    hair_obj[HAIR_CARD_MODE_PROP] = "TEXTURED"
    hair_obj["angelo_hc_scalp_cache"] = pack_scalp_chart(chart)
    if ext_guides is not None:
        store_external_guides(hair_obj, ext_guides)
    alias_raw = str(p["alias"]).lstrip("$") if p.get("alias") else None
    if stage is not None and hasattr(stage, "add_object"):
        stage_new_obj(stage, hair_obj, gname, alias_raw)
    else:
        scene.collection.objects.link(hair_obj)
        if alias_raw and hasattr(context, "aliases"):
            context.aliases["$" + alias_raw] = hair_obj

    build_guide_preview_obj(scene, hair_obj, solved, stage=stage, hu=chart["hu"])
    sync_accessories(scene, hair_obj, build_res["accessories"], stage=stage)
    audit = audit_hair_card_build(chart, solved, build_res, recipe, atlas, revision=1)
    store_studio_meta(
        hair_obj, recipe=recipe, revision=1, head_name=head_name, chart=chart,
        audit=audit, atlas_meta=atlas, source_mode=src_mode,
        facing_axis=facing_axis, source_object=src_obj.name if src_obj else "",
    )
    _update_stage(context)
    result = _readback(hair_obj, operation, hair_cards={
        "object": hair_obj.name, "revision": 1, "preset": recipe.get("preset"),
        "source_mode": src_mode, "audit": audit, "solid_legend": audit["solid_legend"],
    })
    if hide_source and staged:
        context.extras.setdefault("v330_hair_card_commits", []).append({"kind": "hide_source", "target": raw_src})
    elif hide_targets:
        # Apply only after metadata and readback succeeded. Blender visibility is per object.
        before = [(ob, ob.hide_viewport, ob.hide_render) for ob in hide_targets]
        try:
            for ob in hide_targets:
                ob.hide_viewport = ob.hide_render = True
        except Exception:
            for ob, viewport, render in reversed(before):
                ob.hide_viewport, ob.hide_render = viewport, render
            raise
    return result


def apply_edit_hair_cards(context, obj, operation):
    """Staged / live kernel for ``edit_hair_cards``: revision-checked layer/macro patching + incremental rebuild."""
    require_editable(obj, "edit_hair_cards")
    p = operation["parameters"]
    scene = context.scene
    staged = _is_staged(context)
    stage = context if staged else None

    meta = read_studio_meta(obj)
    cur_rev = int(meta.get("revision", 1))
    if p.get("expect_rev") is not None and int(p["expect_rev"]) != cur_rev:
        raise RefusalError(
            f"edit_hair_cards: revision mismatch (expected {p['expect_rev']}, current is {cur_rev})",
            code="STALE_REVISION",
        )

    ops = list(p.get("ops") or ())
    if p.get("ops_json"):
        try:
            extra = json.loads(str(p["ops_json"]))
        except Exception as exc:
            raise RefusalError(f"edit_hair_cards: invalid ops_json: {exc}", code="VALIDATION") from exc
        if not isinstance(extra, list):
            raise RefusalError("edit_hair_cards: ops_json must decode to a JSON array", code="VALIDATION")
        ops.extend(extra)
    clean_ops = []
    for o in ops:
        co = dict(o)
        if isinstance(co.get("value"), str):
            raw_v = co["value"].strip()
            low_v = raw_v.lower()
            if low_v == "true":
                co["value"] = True
            elif low_v == "false":
                co["value"] = False
            else:
                try:
                    co["value"] = json.loads(raw_v)
                except Exception:
                    pass
        clean_ops.append(co)

    if bool(p.get("reseed", False)):
        clean_ops.append({"op": "add", "path": "seed", "value": 1})

    if obj.get("angelo_hc_conversion_v2"):
        # Never overwrite converted Cards v2 / Curves-to-Anime assets with a procedural preset recipe!
        raise RefusalError(
            "edit_hair_cards: converted Cards v2 / Curves-to-Anime assets cannot use procedural preset layer patches; "
            "re-run create_hair_cards with updated source_object, card_style, tri_budget, or seed.",
            code="VALIDATION",
        )

    try:
        new_recipe, dirty_layers, atlas_dirty = apply_recipe_patches(
            meta["recipe"], clean_ops, preserve_locked=bool(p.get("preserve_locked", True)),
        )
    except (ValueError, TypeError) as exc:
        raise RefusalError(f"edit_hair_cards: {exc}", code="VALIDATION") from exc

    prev_audit = meta.get("audit") or {}
    bound_head = str(meta.get("head_object") or "").strip()
    head_obj = resolve_obj(context, scene, bound_head, allow_live_read=True) if bound_head else None
    facing_axis = str(meta.get("facing_axis") or "AUTO")
    scalp_cache = obj.get("angelo_hc_scalp_cache")
    if head_obj is not None and head_obj.type == "MESH" and head_obj.data is not None:
        hv, ht, head_name = resolve_head_verts_tris(head_obj)
        chart = build_scalp_chart(hv, ht, facing_axis=facing_axis, hairline_cfg=new_recipe["hairline"])
    elif scalp_cache:
        head_name = bound_head
        chart = unpack_scalp_chart(scalp_cache, world_matrix=obj.matrix_world, hairline_cfg=new_recipe["hairline"])
        hv, ht = chart["head_verts"], chart["head_tris"]
    elif bound_head:
        raise RefusalError(
            f"edit_hair_cards: bound head mesh '{bound_head}' was not found in the scene (cannot safely refit)",
            code="VALIDATION",
        )
    else:
        hv, ht, head_name = resolve_head_verts_tris(None)
        chart = build_scalp_chart(hv, ht, facing_axis=facing_axis, hairline_cfg=new_recipe["hairline"])

    needs_guides = any((l.get("flow") or {}).get("type") == "guides" for l in new_recipe["layers"])
    ext_guides = None
    if needs_guides:
        ext_guides = load_external_guides(obj)
        if (ext_guides is None or len(ext_guides) == 0) and meta.get("source_object"):
            s_obj = resolve_obj(context, scene, meta["source_object"], allow_live_read=True)
            if s_obj is not None:
                ext_guides = extract_external_guides(s_obj, hv, ht, facing_axis=facing_axis, seed=new_recipe["seed"])
        if ext_guides is None or len(ext_guides) == 0:
            raise RefusalError("edit_hair_cards: converted hair guides are unavailable; cannot rebuild 'guides' layer", code="VALIDATION")

    preview_scale = 0.35 if str(p.get("quality", "HERO")).upper() == "PREVIEW" else 1.0
    solved = solve_hair_card_layers(chart, new_recipe, external_guides=ext_guides, preview_scale=preview_scale)
    build_res = build_hair_card_mesh(chart, solved, new_recipe)

    # Transform world geometry into hair_obj local space so moved/parented hair NEVER double-transforms!
    inv_mw = np.asarray(obj.matrix_world.inverted(), dtype=np.float64)
    keep_imgs = context.extras.setdefault("v330_keep_images", []) if staged else None
    atlas_meta = {"alpha_cutoff": meta.get("alpha_cutoff", 0.36), "mip_stats": {"max_mip_drift_pct": prev_audit.get("mip_drift_pct", 0.0)}}
    cur_mode = str(obj.get(HAIR_CARD_MODE_PROP) or "TEXTURED").upper()
    old_tex_name = str(obj.get("angelo_hc_textured_mat") or "")
    tex_mat_name = old_tex_name
    new_tex_mat = None
    if atlas_dirty or not tex_mat_name:
        new_tex_mat, atlas_meta = build_hair_card_material(f"{obj.name}_Mat", new_recipe, stage=stage, keep_images=keep_imgs)
        tex_mat_name = new_tex_mat.name

    # Apply mesh + material atomically AFTER material build succeeds!
    write_card_mesh_data(obj.data, build_res, world_to_local=inv_mw)
    if new_tex_mat is not None:
        if not staged and old_tex_name and old_tex_name != tex_mat_name:
            old_m = bpy.data.materials.get(old_tex_name)
            if old_m is not None:
                old_m.use_fake_user = False
        obj["angelo_hc_textured_mat"] = tex_mat_name
        if cur_mode == "TEXTURED":
            if len(obj.data.materials) == 0:
                obj.data.materials.append(new_tex_mat)
            else:
                obj.data.materials[0] = new_tex_mat

    new_rev = cur_rev + 1
    audit = audit_hair_card_build(chart, solved, build_res, new_recipe, atlas_meta, revision=new_rev)
    store_studio_meta(
        obj, recipe=new_recipe, revision=new_rev, head_name=head_name, chart=chart,
        audit=audit, atlas_meta=atlas_meta, source_mode=meta.get("source_mode", "PRESET"),
        facing_axis=facing_axis, source_object=meta.get("source_object", ""), world_to_local=inv_mw,
    )

    if staged:
        new_cu = build_guide_curve_data(obj.name, solved, stage=stage, world_to_local=inv_mw, hu=chart["hu"])
        ser_accs = [
            {"name": a["name"], "verts": _xform_pts(a["verts"], inv_mw).tolist(), "faces": a["faces"], "color_hex": a["color_hex"]}
            for a in (build_res["accessories"] or ())
        ]
        context.extras.setdefault("v330_hair_card_commits", []).append({
            "kind": "edit_sync",
            "target": operation.get("target") or obj.name,
            "meta_json": obj[HAIR_CARD_STUDIO_PROP],
            "textured_mat_name": tex_mat_name,
            "guide_curve_data_name": new_cu.name,
            "accessories": ser_accs,
            "display_mode": cur_mode,
        })
    else:
        build_guide_preview_obj(scene, obj, solved, world_to_local=inv_mw, hu=chart["hu"])
        sync_accessories(scene, obj, build_res["accessories"], world_to_local=inv_mw)
        set_hair_card_display_mode(obj, cur_mode)

    _update_stage(context)
    delta = {
        "tris_delta": audit["tris"] - int(prev_audit.get("tris", 0)),
        "cards_delta": audit["cards"] - int(prev_audit.get("cards", 0)),
        "penetration_delta": audit["penetration"]["verts"] - int((prev_audit.get("penetration") or {}).get("verts", 0)),
    }
    return _readback(obj, operation, hair_cards={
        "object": obj.name, "revision": new_rev, "dirty_layers": dirty_layers,
        "atlas_rebuilt": bool(atlas_dirty), "delta": delta, "audit": audit,
    })


def apply_view_hair_cards(context, obj, operation):
    """Switch live display mode (`CURVES|SOLID|TEXTURED`) or capture diagnostic `TRIPTYCH` PNG."""
    require_editable(obj, "view_hair_cards")
    meta = read_studio_meta(obj)
    p = operation["parameters"]
    mode = str(p.get("mode") or "TEXTURED").upper()
    staged = _is_staged(context)

    if mode == "TRIPTYCH":
        raw_out = p.get("output_path")
        if raw_out:
            out_p = str(require_write_path(raw_out, forbid_symlinks=True))
            if not out_p.lower().endswith(".png"):
                raise RefusalError("view_hair_cards: TRIPTYCH output_path must end with '.png'", code="VALIDATION")
        else:
            safe_n = "".join(c if (c.isalnum() or c in ("_", "-")) else "_" for c in obj.name).strip("_") or "hair_cards"
            out_p = os.path.join(tempfile.gettempdir(), f"angelo_hair_triptych_{safe_n}.png")
        cams = list(p.get("cameras") or ("front34", "back"))[:5]
        w, h = int(p.get("width", 960)), int(p.get("height", 480))
        if staged:
            context.extras.setdefault("v330_hair_card_renders", []).append({
                "target": operation.get("target") or obj.name,
                "cameras": cams, "focus": p.get("focus", "FULL"), "lighting": p.get("lighting", "STUDIO"),
                "output_path": out_p, "width": w, "height": h,
            })
            return _readback(obj, operation, hair_cards_view={
                "mode": "TRIPTYCH", "output_path": out_p, "width": (max(96, w // 3)) * 3,
                "height": (max(96, h // max(1, len(cams)))) * len(cams),
                "columns": ["CURVES", "SOLID", "TEXTURED"], "rows": cams,
                "solid_legend": meta.get("solid_legend") or {},
            })
        res = render_hair_card_triptych(
            context.scene, obj, cameras=cams, focus=p.get("focus", "FULL"),
            lighting=p.get("lighting", "STUDIO"), output_path=out_p, width=w, height=h,
        )
        return _readback(obj, operation, hair_cards_view={"mode": "TRIPTYCH", **res})

    if staged:
        applied = "TEXTURED" if mode == "TRIPTYCH" else mode
        obj[HAIR_CARD_MODE_PROP] = applied
        context.extras.setdefault("v330_hair_card_commits", []).append({
            "kind": "view_mode", "target": operation.get("target") or obj.name, "mode": applied,
        })
    else:
        applied = set_hair_card_display_mode(obj, mode)
    _update_stage(context)
    return _readback(obj, operation, hair_cards_view={
        "mode": applied, "object": obj.name, "solid_legend": meta.get("solid_legend") or {},
    })


def run_inspect_hair_cards(ro_ctx, operation):
    """Strictly read-only inspection returning presets catalog, recipe, audit telemetry & GLB export preflight."""
    p = operation.get("parameters") or {}
    include = set(p.get("include") or ("audit", "recipe"))
    hair_ref = p.get("hair_object")
    target_ref = hair_ref or operation.get("target")
    obj = None
    if target_ref and hasattr(ro_ctx, "resolve"):
        scene_uid = str(getattr(getattr(ro_ctx, "scene", None), "session_uid", ""))
        is_scene_handle = (
            not hair_ref
            and isinstance(target_ref, str)
            and target_ref.startswith("scn:")
            and scene_uid
            and target_ref.rsplit(":", 1)[-1] == scene_uid
        )
        if not is_scene_handle:
            obj = ro_ctx.resolve(target_ref)
    out = {}

    if obj is None or not obj.get(HAIR_CARD_STUDIO_PROP):
        out["presets"] = preset_catalog_summary()
        if "schema" in include:
            out["schema"] = {
                "presets": list(STYLE_PRESETS), "flows": list(FLOW_TYPES),
                "profiles": list(CARD_PROFILES), "slots": list(ATLAS_SLOTS), "colors": list(COLOR_PRESETS),
            }
        return out

    meta = read_studio_meta(obj)
    out["object"] = obj.name
    out["revision"] = int(meta.get("revision", 1))
    out["display_mode"] = str(obj.get(HAIR_CARD_MODE_PROP) or "TEXTURED")
    if "audit" in include:
        out["audit"] = meta.get("audit") or {}
    if "recipe" in include:
        out["recipe"] = meta.get("recipe") or {}
    if "export_preflight" in include:
        out["export_preflight"] = (meta.get("audit") or {}).get("export_preflight") or {}
    if "presets" in include:
        out["presets"] = preset_catalog_summary()
    if "schema" in include:
        out["schema"] = {
            "presets": list(STYLE_PRESETS), "flows": list(FLOW_TYPES),
            "profiles": list(CARD_PROFILES), "slots": list(ATLAS_SLOTS), "colors": list(COLOR_PRESETS),
        }
    return out
