# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Track 1 — Coupled Character Parameter Graph & Lockstep Cascade Blender Orchestrator.

Maintains an owned immutable ``_Angelo_ParamBase`` rest key so iterative edits and neutral resets
never compound, isolates shared/staged hair materials via ``action_materials.derived_material``,
snapshots armature rest bones/rolls before refitting deform bones only, and enforces strict staged
ownership & write contracts.
"""

import json

from . import anchors as bary_anchors
from .coupled_cascade import (  # noqa: F401
    ARM_BASE_META_PROP,
    HAIR_HUE_NODE_NAME,
    HAIR_REST_RGB_PROP,
    PARAM_BASE_META_PROP,
    _NON_DEFORM_TOKENS,
    _apply_bvh_clearance,
    _apply_hair_hue_to_mat,
    _cascade_armature,
    _cascade_garment,
    _cascade_hair,
    _derive_private_hair_mat,
    _is_eligible_deform_bone,
    _is_linked_or_shared_data,
    _is_skirt_object,
    ensure_param_base,
    has_owned_param_base,
)
from .cross_section_math import (  # noqa: F401
    expand_body_fat_controls,
    extract_cross_section_table_mm,
    fit_cross_section_table_mm,
    transfer_displacement_knn,
)
from .spec import CHAR_RECIPE_PROP, MULTITIER_SKIRT_META_PROP


def _owner_matches_body(cand, body_obj, body_uid):
    """Exact ownership match via UID (or exact name when UID absent — never substring match)."""
    if cand is None or cand == body_obj:
        return False
    c_uid = cand.get("angelo_body_owner_uid") or (cand.data.get("angelo_body_owner_uid") if cand.data is not None else None)
    if isinstance(c_uid, str) and c_uid and body_uid:
        return c_uid == body_uid
    owner = cand.get("angelo_body_owner") or (cand.data.get("angelo_body_owner") if cand.data is not None else None)
    if isinstance(owner, str) and owner:
        return owner == body_obj.name
    raw_mt = cand.get(MULTITIER_SKIRT_META_PROP) or (cand.data.get(MULTITIER_SKIRT_META_PROP) if cand.data is not None else None)
    if isinstance(raw_mt, str) and raw_mt:
        try:
            mt = json.loads(raw_mt)
            if isinstance(mt, dict):
                if mt.get("body_uid") and body_uid:
                    return mt["body_uid"] == body_uid
                return mt.get("body_object") == body_obj.name
        except ValueError:
            pass
    raw_pat = cand.get("angelo_garment_pattern") or (cand.data.get("angelo_garment_pattern") if cand.data is not None else None)
    if isinstance(raw_pat, str) and raw_pat:
        try:
            pm = json.loads(raw_pat)
            if isinstance(pm, dict) and pm.get("body_object") == body_obj.name:
                return True
        except ValueError:
            pass
    return False


def _discover_direct_children(body_obj, scene, explicit_garments=None, explicit_trims=None, hair_obj=None):
    """Two-pass exact ownership discovery for direct/UI mode (NEVER runs in staged mode)."""
    garments, trims = [], []
    seen_g, seen_t = set(), set()
    body_uid = bary_anchors.read_param_uid(body_obj)
    for g in (explicit_garments or ()):
        if g is not None and g != body_obj and g.name not in seen_g:
            garments.append(g)
            seen_g.add(g.name)
    for t in (explicit_trims or ()):
        if t is not None and t != body_obj and t.name not in seen_t:
            trims.append(t)
            seen_t.add(t.name)
    found_hair = hair_obj
    if scene is not None:
        saved_hair_name = None
        raw_rec = body_obj.get(CHAR_RECIPE_PROP) or (body_obj.data.get(CHAR_RECIPE_PROP) if body_obj.data is not None else None)
        if isinstance(raw_rec, str) and raw_rec:
            try:
                saved_hair_name = (json.loads(raw_rec) or {}).get("hair")
            except ValueError:
                pass
        if found_hair is None and isinstance(saved_hair_name, str) and saved_hair_name in scene.objects:
            cand_h = scene.objects[saved_hair_name]
            if cand_h.type == "MESH" and cand_h != body_obj:
                found_hair = cand_h
        for cand in scene.objects:
            if cand.type != "MESH" or cand == body_obj:
                continue
            if bary_anchors.read_anchor_payload(cand) is not None:
                continue
            if cand.name not in seen_g and _owner_matches_body(cand, body_obj, body_uid):
                garments.append(cand)
                seen_g.add(cand.name)
            elif found_hair is None and cand.name not in seen_g:
                is_hair_meta = any(k.startswith("angelo_hair") for k in (*cand.keys(), *(cand.data.keys() if cand.data else ())))
                is_hair_child = (cand.parent == body_obj) and any(tok in cand.name.lower() for tok in ("hair", "bangs", "ponytail", "locks"))
                if is_hair_meta or is_hair_child:
                    found_hair = cand
        valid_uids = {u for u in (body_uid, *(bary_anchors.read_param_uid(g) for g in garments), bary_anchors.read_param_uid(found_hair)) if u}
        valid_names = {body_obj.name, *(g.name for g in garments)}
        if found_hair is not None:
            valid_names.add(found_hair.name)
        for cand in scene.objects:
            if cand.type != "MESH" or cand == body_obj or cand.name in seen_t:
                continue
            ap = bary_anchors.read_anchor_payload(cand)
            if ap is None:
                continue
            h_uid = ap.get("host_uid") or ""
            h_name = ap.get("host_object") or ""
            if (h_uid and h_uid in valid_uids) or (not h_uid and h_name in valid_names):
                trims.append(cand)
                seen_t.add(cand.name)
    return garments, trims, found_hair


def has_coupled_options(params, obj=None):
    """Return True when coupled recipe options are active OR ``obj`` already owns ``_Angelo_ParamBase``."""
    if obj is not None and has_owned_param_base(obj):
        return True
    if not isinstance(params, dict):
        return False
    return bool(
        abs(float(params.get("body_fat") or 0.0)) > 1e-6
        or params.get("cross_section_table_mm")
        or params.get("cascade_garments")
        or params.get("cascade_trims")
        or params.get("cascade_hair") is not None
        or abs(float(params.get("skirt_length_scale", 1.0)) - 1.0) > 1e-4
        or abs(float(params.get("hair_length_scale", 1.0)) - 1.0) > 1e-4
        or abs(float(params.get("hair_hue_shift", 0.0))) > 1e-4
        or bool(params.get("cascade_armature", False))
        or params.get("save_recipe") is True
    )


def run_coupled_cascade(
    body_obj, body_old_world, body_new_world, params, *,
    body_tris=None, scene=None, armature=None,
    explicit_garments=None, explicit_trims=None, hair_obj=None, stage=None,
):
    """Cascade deformed body geometry strictly onto declared (staged) or owned (direct) children."""
    if stage is not None:
        garments = [g for g in (explicit_garments or ()) if g is not None and g != body_obj]
        trims = [t for t in (explicit_trims or ()) if t is not None and t != body_obj]
        eff_hair = hair_obj if hair_obj != body_obj else None
    else:
        garments, trims, eff_hair = _discover_direct_children(
            body_obj, scene, explicit_garments=explicit_garments, explicit_trims=explicit_trims, hair_obj=hair_obj,
        )

    garment_res = []
    for g_obj in garments:
        rec = _cascade_garment(
            g_obj, body_old_world, body_new_world, body_tris=body_tris,
            skirt_length_scale=float(params.get("skirt_length_scale", 1.0)),
            clearance_mm=float(params.get("garment_clearance_mm", 3.0)),
            stage=stage,
        )
        if rec is not None:
            garment_res.append(rec)

    hair_res = None
    if eff_hair is not None:
        hair_res = _cascade_hair(
            eff_hair, body_old_world, body_new_world,
            hair_length_scale=float(params.get("hair_length_scale", 1.0)),
            hair_hue_shift=float(params.get("hair_hue_shift", 0.0)),
            stage=stage,
        )

    def _cname(o):
        return bary_anchors.resolve_live_name(stage, o)

    host_by_uid, host_by_name = {}, {}
    for h_cand in (body_obj, *garments, *([eff_hair] if eff_hair is not None else ())):
        uid = bary_anchors.read_param_uid(h_cand)
        if uid:
            host_by_uid[uid] = h_cand
        host_by_name[h_cand.name] = h_cand
        host_by_name[_cname(h_cand)] = h_cand

    trim_res, unresolved = [], []
    for t_obj in trims:
        ap = bary_anchors.read_anchor_payload(t_obj)
        if ap is None:
            unresolved.append({"object": _cname(t_obj), "reason": "NO_ANCHOR_PAYLOAD"})
            continue
        host = host_by_uid.get(ap.get("host_uid") or "") or host_by_name.get(ap.get("host_object") or "")
        if host is None:
            unresolved.append({"object": _cname(t_obj), "reason": "UNRESOLVED_HOST", "host_object": ap.get("host_object")})
            continue
        trim_res.append(bary_anchors.update_anchored_object_from_host(t_obj, host))

    arm_res = _cascade_armature(armature, body_old_world, body_new_world, stage=stage) if (
        armature is not None and bool(params.get("cascade_armature", False))
    ) else None

    save_flag = params.get("save_recipe")
    do_save = True if save_flag is None else bool(save_flag)
    if do_save:
        recipe_json = json.dumps({
            "schema": "angelo_char_recipe_v1",
            "body_object": _cname(body_obj),
            "body_uid": bary_anchors.ensure_param_uid(body_obj),
            "body_fat": round(float(params.get("body_fat", 0.0)), 4),
            "hair_length_scale": round(float(params.get("hair_length_scale", 1.0)), 4),
            "skirt_length_scale": round(float(params.get("skirt_length_scale", 1.0)), 4),
            "hair_hue_shift": round(float(params.get("hair_hue_shift", 0.0)), 4),
            "garment_clearance_mm": round(float(params.get("garment_clearance_mm", 3.0)), 2),
            "garments": [_cname(g) for g in garments],
            "trims": [_cname(t) for t in trims],
            "hair": _cname(eff_hair) if eff_hair is not None else None,
            "armature": _cname(armature) if armature is not None else None,
            "cross_section_rows": len(params.get("cross_section_table_mm") or ()),
        }, sort_keys=True)
        body_obj[CHAR_RECIPE_PROP] = recipe_json
        if body_obj.data is not None and getattr(body_obj.data, "users", 1) == 1:
            body_obj.data[CHAR_RECIPE_PROP] = recipe_json
    return {
        "recipe_saved": do_save,
        "garments_cascaded": garment_res,
        "trims_cascaded": trim_res,
        "unresolved_trims": unresolved,
        "hair_cascaded": hair_res,
        "armature_refit": arm_res,
    }


def apply_measure_extras(obj, verts, report, *, tris=None, include_cross_sections=False, cross_section_rings=48):
    """Attach optional millimeter cross-section table & active recipe metadata to ``char_measure`` report."""
    if include_cross_sections:
        facing = report.get("facing_axis") or "-Y"
        rows = extract_cross_section_table_mm(verts, tris=tris, n_rings=cross_section_rings, facing_axis=facing)
        report["cross_sections_mm"] = rows
        report["cross_section_count"] = len(rows)
    raw = obj.get(CHAR_RECIPE_PROP) or (obj.data.get(CHAR_RECIPE_PROP) if getattr(obj, "data", None) is not None else None)
    if isinstance(raw, str) and raw:
        try:
            report["char_recipe"] = json.loads(raw)
        except ValueError:
            pass
    return report


def prepare_coupled_sculpt(obj, verts, params, *, stage=None):
    """Expand ``body_fat`` and return ``(eff_params, base_verts_world)`` using owned ``_Angelo_ParamBase``."""
    eff = expand_body_fat_controls(params)
    if has_coupled_options(params, obj=obj) and not bool(params.get("write_as_shape_key", False)):
        return eff, ensure_param_base(obj, stage=stage)
    return eff, verts


def apply_cross_section_fit(verts, params, *, facing_axis="-Y"):
    """Apply optional ``cross_section_table_mm`` fitting BEFORE writing host mesh vertices."""
    if params.get("cross_section_table_mm"):
        return fit_cross_section_table_mm(
            verts, params["cross_section_table_mm"],
            symmetry_x=bool(params.get("symmetry_x", True)), facing_axis=facing_axis,
        )
    return verts, None


def resolve_staged_cascade_targets(context, p, mesh_guard):
    """Resolve & guard explicit cascade targets + return ``(garments, trims, hair, writes_map)``."""
    cg_refs = [r for r in (p.get("cascade_garments") or ()) if isinstance(r, str) and r]
    ct_refs = [r for r in (p.get("cascade_trims") or ()) if isinstance(r, str) and r]
    ch_ref = p.get("cascade_hair") if isinstance(p.get("cascade_hair"), str) else None
    arm_ref = p.get("armature") if isinstance(p.get("armature"), str) else None
    cg = [context.resolve(r) for r in cg_refs]
    ct = [context.resolve(r) for r in ct_refs]
    ch = context.resolve(ch_ref) if ch_ref else None
    for extra_o in (*cg, *ct, *([ch] if ch is not None else ())):
        mesh_guard(context, extra_o)
    writes = {r: ("object", "mesh") for r in (*cg_refs, *ct_refs) if not r.startswith("$")}
    if ch_ref and not ch_ref.startswith("$"):
        has_hue = abs(float(p.get("hair_hue_shift") or 0.0)) > 1e-4 or (
            ch is not None and any(
                s.material is not None and HAIR_REST_RGB_PROP in s.material for s in ch.material_slots
            )
        )
        writes[ch_ref] = ("object", "mesh", "materials") if has_hue else ("object", "mesh")
    if arm_ref and p.get("cascade_armature") and not arm_ref.startswith("$"):
        writes[arm_ref] = ("object", "armature")
    return cg, ct, ch, writes


def finalize_coupled_sculpt(obj, base_verts, new_verts, params, *, body_tris=None, scene=None, armature=None,
                            explicit_garments=None, explicit_trims=None, hair_obj=None, stage=None):
    """Run lockstep cascade AFTER host mesh vertices are written (never mutates during shape-key-only sculpt)."""
    if bool(params.get("write_as_shape_key", False)):
        return None
    if not has_coupled_options(params, obj=obj):
        return None
    return run_coupled_cascade(
        obj, base_verts, new_verts, params, body_tris=body_tris, scene=scene, armature=armature,
        explicit_garments=explicit_garments, explicit_trims=explicit_trims, hair_obj=hair_obj, stage=stage,
    )
