# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Botanical detail tiers, inline placement & Phase 2-C mesh/material instancing for TreeGen Studio (NO_NUMPY_OK)."""

import hashlib
import json
import math

from ... import perf_flags
from . import spec as tg_spec

DETAIL_MODES = tg_spec.DETAIL_MODES
TREEGEN_GEO_HASH_KEY = tg_spec.TREEGEN_GEO_HASH_KEY
TREEGEN_ALIAS_KEY = tg_spec.TREEGEN_ALIAS_KEY
TREEGEN_INSTANCED_FROM_KEY = "angelo_tree_instanced_from"

# Real extern/treegen parametric tier presets (clamped by extern/treegen/src/data/limits.cpp).
# Target per-tree verts: PROXY ~1-4K (128), LOW ~6-18K (256), SCENE ~25-65K (512, default),
# BALANCED / HERO full foreground (512), CLOSEUP macro detail (1024).
TIER_SPECS = {
    "PROXY": {"native_detail": "balanced", "resolution": 128, "target_verts": (1000, 4000),
              "woody_nums": {"curveRes": 0.25, "ringRes": 0.25, "branches": 5.0, "forks": 2.0, "density": 0.16},
              "plant_nums": {"density": 0.25}},
    "LOW": {"native_detail": "balanced", "resolution": 256, "target_verts": (6000, 18000),
            "woody_nums": {"curveRes": 0.35, "ringRes": 0.35, "branches": 8.0, "forks": 3.0, "density": 0.35},
            "plant_nums": {"density": 0.50}},
    "SCENE": {"native_detail": "balanced", "resolution": 512, "target_verts": (25000, 65000),
              "woody_nums": {"curveRes": 0.55, "ringRes": 0.55, "branches": 12.0, "forks": 5.0, "density": 0.62},
              "plant_nums": {"density": 0.78}},
    "BALANCED": {"native_detail": "balanced", "resolution": 512, "target_verts": (120000, 400000), "woody_nums": {}, "plant_nums": {}},
    "HERO": {"native_detail": "balanced", "resolution": 512, "target_verts": (120000, 400000), "woody_nums": {}, "plant_nums": {}},
    "CLOSEUP": {"native_detail": "closeup", "resolution": 1024, "target_verts": (250000, 800000), "woody_nums": {}, "plant_nums": {}},
}
_WOODY_KINDS = frozenset({"tree", "shrub"})
_PLANT_KINDS = frozenset({"flower", "fern", "crop", "grass"})


def default_detail_tier(*, environ=None):
    """Return smart default tier: ``SCENE`` when P1 tiers are enabled, else ``BALANCED``."""
    return "SCENE" if perf_flags.p1_treegen_tiers(environ=environ) else "BALANCED"


def tier_default_resolution(detail, *, fallback=512, environ=None):
    """Return default texture resolution for ``detail`` (respecting ``ANGELO_P1_TREEGEN_TIERS``)."""
    if not perf_flags.p1_treegen_tiers(environ=environ) or not detail:
        return int(fallback)
    spec = TIER_SPECS.get(str(detail).strip().upper())
    return int(spec["resolution"]) if spec is not None else int(fallback)


def resolve_tier_settings(species_kind, raw_detail, explicit_nums, explicit_txts, *,
                          explicit_resolution=None, prev_recipe=None, environ=None):
    """Resolve effective ``(detail_tier, resolution, eff_nums, eff_txts)`` with caller overrides always winning."""
    tiers_on = perf_flags.p1_treegen_tiers(environ=environ)
    tier_changed = raw_detail is not None and str(raw_detail).strip() != ""
    if tier_changed:
        tier = str(raw_detail).strip().upper()
        if tier not in TIER_SPECS:
            raise ValueError(f"Unsupported TreeGen detail tier: {raw_detail!r}")
    elif isinstance(prev_recipe, dict) and prev_recipe:
        prev_tier = str(prev_recipe.get("detail_tier") or "").strip().upper()
        prev_det = str((prev_recipe.get("text_settings") or {}).get("detail", "balanced")).strip().lower()
        tier = prev_tier if prev_tier in TIER_SPECS else ("CLOSEUP" if prev_det == "closeup" else "BALANCED")
    else:
        tier = "SCENE" if tiers_on else "BALANCED"

    spec = TIER_SPECS[tier]
    kind_low = str(species_kind or "tree").strip().lower()
    eff_nums = {}
    if tiers_on:
        eff_nums.update(spec["woody_nums"] if kind_low in _WOODY_KINDS else (spec["plant_nums"] if kind_low in _PLANT_KINDS else {}))
    eff_nums.update(explicit_nums or {})

    eff_txts = dict(explicit_txts or {})
    if tier_changed or "detail" not in eff_txts:
        eff_txts["detail"] = spec["native_detail"]

    if explicit_resolution is not None:
        raw_res = int(explicit_resolution)
    elif "resolution" in (explicit_nums or {}):
        raw_res = int(round(float(explicit_nums["resolution"])))
    elif isinstance(prev_recipe, dict) and not tier_changed and prev_recipe.get("resolution") is not None:
        raw_res = int(prev_recipe["resolution"])
    else:
        raw_res = int(spec["resolution"]) if tiers_on else 512

    resolution = tg_spec.clamp_power_of_two(raw_res, allow_zero=(kind_low == "tree"))
    eff_nums["resolution"] = float(resolution)
    return tier, resolution, eff_nums, eff_txts


def compute_geometry_hash(species, species_kind, effective_num_settings, effective_text_settings, *,
                          shader_mode="PORTABLE", pbr_finish=True, delight=1.0, roughness_scale=1.0):
    """Deterministic 24-hex hash covering every parameter that defines a grown plant's mesh + material."""
    payload = {
        "species": str(species), "kind": str(species_kind or "tree").lower(),
        "num_settings": {k: round(float(v), 6) for k, v in sorted((effective_num_settings or {}).items())},
        "text_settings": {k: str(v) for k, v in sorted((effective_text_settings or {}).items())},
        "shader_mode": str(shader_mode).upper(), "pbr_finish": bool(pbr_finish),
        "delight": round(float(delight), 4), "roughness_scale": round(float(roughness_scale), 4),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:24]


def build_grow_plan(species_name, species_kind, params, *, prev_recipe=None, environ=None):
    """Merge previous recipe (for edits), apply tier defaults, and compute ``tex_hash`` + ``geo_hash``."""
    add_nums, add_txts = tg_spec.extract_recipe_settings(params)
    prev = prev_recipe if isinstance(prev_recipe, dict) and prev_recipe else None
    if prev is not None:
        base_nums = {k: v for k, v in (prev.get("explicit_num_settings") or prev.get("num_settings") or {}).items() if k != "resolution"}
        base_txts = dict(prev.get("explicit_text_settings") or prev.get("text_settings") or {})
        explicit_nums, explicit_txts = {**base_nums, **add_nums}, {**base_txts, **add_txts}
    else:
        explicit_nums, explicit_txts = dict(add_nums), dict(add_txts)

    shader_mode = str(params.get("shader_mode") or (prev or {}).get("shader_mode") or "PORTABLE").upper()
    pbr_finish = bool(params.get("pbr_finish", (prev or {}).get("pbr_finish", True)))
    delight = float(params.get("delight", (prev or {}).get("delight", 1.0)))
    roughness_scale = float(params.get("roughness_scale", (prev or {}).get("roughness_scale", 1.0)))
    detail_tier, resolution, eff_nums, eff_txts = resolve_tier_settings(
        species_kind, params.get("detail"), explicit_nums, explicit_txts,
        explicit_resolution=params.get("resolution"), prev_recipe=prev, environ=environ,
    )
    tex_hash = tg_spec.compute_material_hash(
        species_name, resolution, eff_nums, eff_txts,
        shader_mode=shader_mode, pbr_finish=pbr_finish, delight=delight, roughness_scale=roughness_scale,
    )
    geo_hash = compute_geometry_hash(
        species_name, species_kind, eff_nums, eff_txts,
        shader_mode=shader_mode, pbr_finish=pbr_finish, delight=delight, roughness_scale=roughness_scale,
    )
    recipe_record = {
        "schema": "angelo-treegen-recipe/1", "species": species_name, "kind": species_kind, "detail_tier": detail_tier,
        "resolution": resolution, "shader_mode": shader_mode, "pbr_finish": pbr_finish, "delight": delight,
        "roughness_scale": roughness_scale, "num_settings": eff_nums, "text_settings": eff_txts,
        "explicit_num_settings": explicit_nums, "explicit_text_settings": explicit_txts,
        "tex_hash": tex_hash, "geo_hash": geo_hash,
    }
    return {
        "detail_tier": detail_tier, "resolution": resolution, "shader_mode": shader_mode, "pbr_finish": pbr_finish,
        "delight": delight, "roughness_scale": roughness_scale, "effective_nums": eff_nums, "effective_txts": eff_txts,
        "tex_hash": tex_hash, "geo_hash": geo_hash, "recipe_record": recipe_record,
    }


def plan_from_prototype(proto_obj, params):
    """Build ``(species_name, species_kind, plan)`` inherited from an existing prototype mesh object."""
    raw = proto_obj.get(tg_spec.TREEGEN_RECIPE_KEY)
    rec = json.loads(raw) if isinstance(raw, str) and raw else {}
    sp_name = str(rec.get("species") or params.get("species") or proto_obj.name)
    sp_kind = str(rec.get("kind") or "tree")
    return sp_name, sp_kind, {
        "detail_tier": str(rec.get("detail_tier") or default_detail_tier()),
        "resolution": int(rec.get("resolution", 512)),
        "shader_mode": str(rec.get("shader_mode") or "PORTABLE"),
        "tex_hash": str(rec.get("tex_hash") or proto_obj.get(tg_spec.TREEGEN_TEX_HASH_KEY, "")),
        "geo_hash": str(rec.get("geo_hash") or proto_obj.get(TREEGEN_GEO_HASH_KEY, "")),
        "recipe_record": rec,
    }


def resolve_rotation_euler(params):
    """Return ``[rx, ry, rz]`` radians from ``rotation_deg`` (preferred) or ``rotation``, else ``None``."""
    return ([math.radians(float(a)) for a in params["rotation_deg"]] if params.get("rotation_deg") is not None
            else ([float(a) for a in params["rotation"]] if params.get("rotation") is not None else None))


def _iter_scene_and_data_objects(context):
    import bpy
    seen = set()
    for seq in (getattr(getattr(context, "scene", None), "objects", ()), getattr(bpy.data, "objects", ())):
        for obj in seq:
            key = obj.as_pointer() if hasattr(obj, "as_pointer") else id(obj)
            if key not in seen:
                seen.add(key)
                yield obj


def resolve_object_ref(context, ref):
    """Resolve an object name or ``$alias`` across context aliases, ``bpy.data.objects``, and alias custom props."""
    if not isinstance(ref, str) or not ref.strip():
        return None
    key, bare = ref.strip(), ref.strip().lstrip("$")
    aliases = getattr(context, "aliases", None)
    if isinstance(aliases, dict):
        for cand_k in (key, f"${bare}", bare):
            if aliases.get(cand_k) is not None:
                return aliases[cand_k]
    import bpy
    obj = bpy.data.objects.get(key)
    obj = bpy.data.objects.get(bare) if (obj is None and key.startswith("$")) else obj
    if obj is not None:
        return obj
    if key.startswith("$"):
        return next((c for c in _iter_scene_and_data_objects(context) if c.get(TREEGEN_ALIAS_KEY) == bare), None)
    return None


def find_geometry_prototype(context, geo_hash, *, instance_from=None, allow_instancing=True, environ=None):
    """Find an existing TreeGen mesh prototype by explicit ``instance_from`` or exact ``geo_hash`` match."""
    if not perf_flags.p2_treegen_instancing(environ=environ):
        return None, None
    if instance_from:
        proto = resolve_object_ref(context, instance_from)
        if proto is None or getattr(proto, "type", None) != "MESH" or getattr(proto, "data", None) is None:
            raise ValueError(f"instance_from prototype '{instance_from}' not found or is not a mesh.")
        return proto, "explicit"
    if not allow_instancing or not geo_hash:
        return None, None
    for cand in _iter_scene_and_data_objects(context):
        if (getattr(cand, "type", None) == "MESH" and getattr(cand, "data", None) is not None
                and getattr(cand, "library", None) is None and cand.get(TREEGEN_GEO_HASH_KEY) == geo_hash
                and len(cand.data.vertices) > 0):
            return cand, "hash_match"
    return None, None


def find_shared_materials(context, tex_hash, species_name, *, expected_parts=None, exclude_obj=None, environ=None):
    """Return existing painted ``Material`` datablocks matching ``tex_hash`` & ``species_name``, else ``None``."""
    if not perf_flags.p2_treegen_instancing(environ=environ) or not tex_hash:
        return None
    for cand in _iter_scene_and_data_objects(context):
        if (cand is exclude_obj or getattr(cand, "type", None) != "MESH" or getattr(cand, "data", None) is None
                or cand.get(tg_spec.TREEGEN_TEX_HASH_KEY) != tex_hash):
            continue
        mats = list(cand.data.materials)
        if not mats or any(m is None for m in mats) or (expected_parts is not None and len(mats) != int(expected_parts)):
            continue
        raw_rec = cand.get(tg_spec.TREEGEN_RECIPE_KEY)
        if isinstance(raw_rec, str) and raw_rec:
            try:
                if json.loads(raw_rec).get("species") not in (None, "", species_name):
                    continue
            except Exception:  # noqa: BLE001
                pass
        return mats
    return None


def apply_inline_placement(context, obj, params, *, register_alias=True, environ=None):
    """Apply optional ``location``/``rotation``/``rotation_deg``/``scale``/``parent``/``collection``/``alias``."""
    if not perf_flags.p1_treegen_tiers(environ=environ) or obj is None:
        return {}
    import bpy
    info = {}
    if params.get("location") is not None:
        obj.location = info["location"] = [float(v) for v in params["location"]]
    rot = resolve_rotation_euler(params)
    if rot is not None:
        obj.rotation_mode, obj.rotation_euler = "XYZ", rot
        info["rotation_deg"] = [round(math.degrees(v), 3) for v in rot]
    if params.get("scale") is not None:
        obj.scale = info["scale"] = [float(v) for v in params["scale"]]
    if params.get("parent"):
        parent_obj = resolve_object_ref(context, params["parent"])
        if parent_obj is None:
            raise ValueError(f"Parent object '{params['parent']}' not found.")
        if parent_obj is not obj:
            obj.parent, info["parent"] = parent_obj, parent_obj.name
    if params.get("collection"):
        cname = str(params["collection"]).strip()[:64]
        if cname:
            coll = bpy.data.collections.get(cname)
            coll = bpy.data.collections.new(cname) if coll is None else coll
            if coll != context.scene.collection and coll.name not in context.scene.collection.children:
                context.scene.collection.children.link(coll)
            if obj.name not in coll.objects:
                coll.objects.link(obj)
            if coll != context.scene.collection and obj.name in context.scene.collection.objects:
                context.scene.collection.objects.unlink(obj)
            info["collection"] = coll.name
    if register_alias and params.get("alias"):
        bare = str(params["alias"]).strip().lstrip("$")
        if bare:
            obj[TREEGEN_ALIAS_KEY] = bare
            if isinstance(getattr(context, "aliases", None), dict):
                context.aliases[f"${bare}"] = obj
            info["alias"] = f"${bare}"
    return info
