# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python contracts, recipe validator & patch engine for Hair Card Studio (NO_NUMPY_OK)."""

import copy
import difflib
import json

from .action_schema_types import ALIAS, NULLABLE_POINTER, array, boolean, enum, integer, nullable, number, obj, text

HAIR_CARD_STUDIO_PROP = "angelo_hair_card_studio_v1"
HAIR_CARD_LAYER_PROP = "angelo_hair_card_layer_id"
HAIR_CARD_ATLAS_PROP = "angelo_hair_card_atlas_hash"
HAIR_CARD_MODE_PROP = "angelo_hair_card_display_mode"

STYLE_PRESETS = ("WAVY_PONYTAIL", "CURLY_FADE", "LAYERED_BOB", "LONG_WAVES", "SHORT_CROP", "SIDE_PART")
SOURCE_MODES = ("PRESET", "FROM_MESH", "FROM_CURVES")
CARD_STYLES = ("STANDARD", "ANIME_BLADES", "REALISTIC_LAYERS")
FLOW_TYPES = ("cap", "fall", "part", "sweep", "gather", "tail", "radial", "guides")
CARD_PROFILES = ("FLAT", "ARCH", "ARCH5", "CROSS")
ATLAS_SLOTS = (
    "DENSE_A", "DENSE_B", "MID_A", "MID_B",
    "SPARSE_A", "SPARSE_B", "WISPY",
    "CURL_A", "CURL_B", "BABY_A", "BABY_B", "STUBBLE", "MIX",
)
DISPLAY_MODES = ("CURVES", "SOLID", "TEXTURED", "TRIPTYCH")
LIGHTING_PRESETS = ("STUDIO", "RIM", "OUTDOOR")
FOCUS_MODES = ("FULL", "HAIRLINE_FRONT", "FADE_L", "TIE", "TIPS")
CAMERA_VIEWS = ("front34", "side_L", "side_R", "back", "top")
SHADER_PROFILES = ("PORTABLE", "BEAUTY")
QUALITY_PRESETS = ("PREVIEW", "GAME", "HERO", "ULTRA")
COLOR_PRESETS = ("ESPRESSO", "CHESTNUT", "AUBURN", "BLONDE", "RAVEN", "SILVER")
BUDGET_PRESETS = {"MOBILE": 6000, "GAME": 15000, "HERO": 28000, "ULTRA": 45000}
FACING_AXES = ("AUTO", "-Y", "+Y", "+X", "-X")

HAIRLINE_KEYS = (
    "forehead", "temple_L", "temple_R", "sideburn_L",
    "sideburn_R", "ear_back_L", "ear_back_R", "nape",
)
MACRO_KEYS = ("length", "volume", "clump", "wave", "frizz", "hairline_softness")
COLOR_KEYS = (
    "preset", "melanin", "redness", "root_darkness", "tip_lightening",
    "streaks_pct", "streaks_shift", "grey_pct", "variation", "root_rgb", "tip_rgb",
)
REGION_KEYS = ("band", "az_range", "el_range", "zones", "fade_start", "fade_end", "drop_behind_ear")
FLOW_KEYS = ("type", "to", "from", "part_x", "part_angle", "comb_az", "lift", "drop", "tuck_ears", "whorl_az", "whorl_el")
SHAPE_KEYS = (
    "length_hu", "tip_stagger", "tip_bevel", "wave_amp", "wave_freq", "wave_coherence",
    "curl_amp", "curl_turns", "frizz", "clump_count", "clump_strength", "bloom", "taper",
)
CARD_KEYS = (
    "slot", "profile", "width_hu", "count", "density", "overlap",
    "segments", "arch_height", "cross_angle_deg", "twist_deg", "root_embed_hu", "rows",
)
LAYER_KEYS = ("id", "name", "intent", "tier", "shell", "visible", "locked", "color_hex", "region", "flow", "shape", "cards")
RECIPE_TOP_KEYS = (
    "version", "preset", "seed", "tri_budget", "atlas_resolution",
    "shader_profile", "asymmetry", "macros", "color", "hairline",
    "anchors", "accessories", "layers",
)

VALID_ZONES = ("forehead", "temple_L", "temple_R", "sideburn_L", "sideburn_R", "ear_L", "ear_R", "nape", "crown", "back", "top", "left", "right")
LAYER_SOLID_PALETTE = ("#F6B092", "#8AD8E6", "#F7DC88", "#E695C2", "#9AD6A5", "#B69FF0", "#F2A56B", "#79B8F3")


def _nearest(key, valid):
    hits = difflib.get_close_matches(str(key), [str(v) for v in valid], n=1, cutoff=0.45)
    return f" (did you mean '{hits[0]}'?)" if hits else ""


def _check_keys(mapping, allowed, path):
    if not isinstance(mapping, dict):
        raise ValueError(f"{path}: expected dict, got {type(mapping).__name__}")
    allowed_set = set(allowed)
    for k in mapping:
        if k not in allowed_set:
            raise ValueError(f"{path}.{k}: unknown key{_nearest(k, allowed)}")


def _check_num(val, lo, hi, path):
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"{path}: expected number in [{lo}, {hi}], got {val!r}")
    fv = float(val)
    if fv != fv or fv < lo or fv > hi:
        raise ValueError(f"{path}: value {fv} outside valid range [{lo}, {hi}]")
    return fv


def _check_enum(val, valid, path, *, upper=False):
    s = str(val).upper() if upper else str(val)
    if s not in valid:
        raise ValueError(f"{path}: invalid value {val!r}{_nearest(s, valid)}; allowed: {', '.join(valid)}")
    return s


def validate_layer_dict(layer, idx=0):
    """Validate and normalize one declarative Hair Card Studio layer dict (reject unknown keys)."""
    path = f"layers[{idx}]"
    _check_keys(layer, LAYER_KEYS, path)
    lid = str(layer.get("id") or "").strip()
    if not lid or "." in lid or lid in RECIPE_TOP_KEYS:
        raise ValueError(f"{path}.id: invalid layer id {lid!r} (must be non-empty, no dots, not a top-level key)")
    out = copy.deepcopy(layer)
    out["id"] = lid
    out.setdefault("name", lid.replace("_", " ").title())
    out.setdefault("intent", "")
    out.setdefault("tier", "structural")
    out["shell"] = int(_check_num(out.get("shell", 1), 0, 12, f"{path}.shell"))
    for bk, df in (("visible", True), ("locked", False)):
        bv = out.get(bk, df)
        if not isinstance(bv, bool):
            raise ValueError(f"{path}.{bk}: expected boolean, got {bv!r}")
        out[bk] = bv
    out.setdefault("color_hex", LAYER_SOLID_PALETTE[idx % len(LAYER_SOLID_PALETTE)])

    region = dict(out.get("region") or {})
    _check_keys(region, REGION_KEYS, f"{path}.region")
    if "band" in region and region["band"] is not None:
        b = region["band"]
        if not isinstance(b, (list, tuple)) or len(b) != 2:
            raise ValueError(f"{path}.region.band: expected [min_h, max_h]")
        b0 = _check_num(b[0], -0.25, 1.5, f"{path}.region.band[0]")
        b1 = None if b[1] is None else _check_num(b[1], b0, 2.0, f"{path}.region.band[1]")
        region["band"] = [b0, b1]
    if "zones" in region and region["zones"] is not None:
        if not isinstance(region["zones"], (list, tuple)):
            raise ValueError(f"{path}.region.zones: expected list of zone names")
        region["zones"] = [_check_enum(z, VALID_ZONES, f"{path}.region.zones") for z in region["zones"]]
    for rk, lo, hi in (("fade_start", -0.1, 1.0), ("fade_end", 0.0, 1.5), ("drop_behind_ear", -0.2, 0.4)):
        if rk in region:
            region[rk] = _check_num(region[rk], lo, hi, f"{path}.region.{rk}")
    out["region"] = region

    flow = dict(out.get("flow") or {"type": "fall"})
    _check_keys(flow, FLOW_KEYS, f"{path}.flow")
    flow["type"] = _check_enum(flow.get("type", "fall"), FLOW_TYPES, f"{path}.flow.type")
    for fk, lo, hi in (("lift", -0.4, 0.8), ("drop", 0.0, 1.5), ("part_x", -0.6, 0.6), ("comb_az", -360.0, 360.0), ("whorl_az", -360.0, 360.0), ("whorl_el", -45.0, 90.0)):
        if fk in flow:
            flow[fk] = _check_num(flow[fk], lo, hi, f"{path}.flow.{fk}")
    out["flow"] = flow

    shape = dict(out.get("shape") or {})
    _check_keys(shape, SHAPE_KEYS, f"{path}.shape")
    for sk, lo, hi in (("length_hu", 0.01, 4.5), ("tip_stagger", 0.0, 0.85), ("tip_bevel", -1.0, 1.0), ("wave_amp", 0.0, 0.35), ("wave_freq", 0.0, 14.0), ("wave_coherence", 0.0, 1.0), ("curl_amp", 0.0, 0.25), ("curl_turns", 0.0, 10.0), ("frizz", 0.0, 0.15), ("clump_strength", 0.0, 1.0), ("bloom", 0.0, 1.0), ("taper", 0.0, 1.0)):
        if sk in shape:
            shape[sk] = _check_num(shape[sk], lo, hi, f"{path}.shape.{sk}")
    if "clump_count" in shape:
        shape["clump_count"] = int(_check_num(shape["clump_count"], 1, 256, f"{path}.shape.clump_count"))
    out["shape"] = shape

    cards = dict(out.get("cards") or {})
    _check_keys(cards, CARD_KEYS, f"{path}.cards")
    cards["slot"] = _check_enum(cards.get("slot", "MID_A"), ATLAS_SLOTS, f"{path}.cards.slot", upper=True)
    cards["profile"] = _check_enum(cards.get("profile", "ARCH"), CARD_PROFILES, f"{path}.cards.profile", upper=True)
    for ck, lo, hi in (("width_hu", 0.008, 0.45), ("density", 0.05, 4.0), ("overlap", 0.0, 0.92), ("arch_height", -0.4, 0.6), ("cross_angle_deg", 0.0, 90.0), ("twist_deg", -360.0, 360.0), ("root_embed_hu", 0.0, 0.04)):
        if ck in cards:
            cards[ck] = _check_num(cards[ck], lo, hi, f"{path}.cards.{ck}")
    for ck, lo, hi in (("count", 1, 2400), ("segments", 2, 32), ("rows", 0, 24)):
        if ck in cards:
            cards[ck] = int(_check_num(cards[ck], lo, hi, f"{path}.cards.{ck}"))
    out["cards"] = cards
    return out


def validate_recipe(recipe):
    """Validate and canonicalize a complete Hair Card Studio recipe dict."""
    _check_keys(recipe, RECIPE_TOP_KEYS, "recipe")
    out = copy.deepcopy(recipe)
    out["version"] = int(out.get("version", 1))
    if out.get("preset"):
        out["preset"] = _check_enum(out["preset"], STYLE_PRESETS, "recipe.preset", upper=True)
    out["seed"] = int(_check_num(out.get("seed", 19), 0, 1000000, "recipe.seed"))
    out["tri_budget"] = int(_check_num(out.get("tri_budget", 25000), 1000, 120000, "recipe.tri_budget"))
    res = int(_check_num(out.get("atlas_resolution", 1024), 256, 4096, "recipe.atlas_resolution"))
    if res not in (256, 512, 1024, 2048, 4096):
        raise ValueError(f"recipe.atlas_resolution: must be one of 256, 512, 1024, 2048, 4096 (got {res})")
    out["atlas_resolution"] = res
    out["shader_profile"] = _check_enum(
        out.get("shader_profile", "PORTABLE"), SHADER_PROFILES, "recipe.shader_profile", upper=True,
    )
    out["asymmetry"] = _check_num(out.get("asymmetry", 0.28), 0.0, 1.0, "recipe.asymmetry")

    macros = dict(out.get("macros") or {})
    _check_keys(macros, MACRO_KEYS, "recipe.macros")
    for k in MACRO_KEYS:
        lo = 0.0 if k in ("wave", "frizz") else 0.15
        macros[k] = _check_num(macros.get(k, 1.0), lo, 2.5, f"recipe.macros.{k}")
    out["macros"] = macros

    color = dict(out.get("color") or {})
    _check_keys(color, COLOR_KEYS, "recipe.color")
    pal_def = {}
    if color.get("preset"):
        color["preset"] = _check_enum(color["preset"], COLOR_PRESETS, "recipe.color.preset", upper=True)
        from .hair_card_studio_presets import COLOR_PALETTES
        pal_def = COLOR_PALETTES.get(color["preset"], {})
    for k, lo, hi, df in (
        ("melanin", 0.0, 1.0, 0.72), ("redness", 0.0, 1.0, 0.25),
        ("root_darkness", 0.0, 0.85, 0.32), ("tip_lightening", 0.0, 0.65, 0.14),
        ("streaks_pct", 0.0, 0.60, 0.08), ("streaks_shift", -0.5, 0.5, 0.18),
        ("grey_pct", 0.0, 1.0, 0.0), ("variation", 0.0, 0.35, 0.12),
    ):
        color[k] = _check_num(color.get(k, pal_def.get(k, df)), lo, hi, f"recipe.color.{k}")
    out["color"] = color

    hl = dict(out.get("hairline") or {})
    _check_keys(hl, HAIRLINE_KEYS, "recipe.hairline")
    for k in HAIRLINE_KEYS:
        hl[k] = _check_num(hl.get(k, 0.0), -0.35, 0.35, f"recipe.hairline.{k}")
    out["hairline"] = hl

    out["anchors"] = dict(out.get("anchors") or {})
    out["accessories"] = list(out.get("accessories") or [])

    raw_layers = out.get("layers")
    if not isinstance(raw_layers, list) or not raw_layers or len(raw_layers) > 24:
        raise ValueError("recipe.layers: must contain 1 to 24 layers")
    seen_ids = set()
    clean_layers = []
    for idx, lay in enumerate(raw_layers):
        cl = validate_layer_dict(lay, idx)
        if cl["id"] in seen_ids:
            raise ValueError(f"recipe.layers[{idx}].id: duplicate layer id '{cl['id']}'")
        seen_ids.add(cl["id"])
        clean_layers.append(cl)
    out["layers"] = clean_layers
    return out


def apply_recipe_patches(recipe, ops, *, preserve_locked=True):
    """Apply typed patch ops (`set`, `mul`, `add`, `add_layer`, `remove_layer`, `move_layer`) to ``recipe``.

    Returns ``(new_recipe, dirty_layer_ids, atlas_dirty)``. Never mutates ``recipe`` in place.
    """
    cur = copy.deepcopy(recipe)
    dirty = set()
    atlas_dirty = False
    layers_by_id = {l["id"]: l for l in cur["layers"]}

    for oi, op in enumerate(ops or ()):
        if not isinstance(op, dict):
            raise ValueError(f"ops[{oi}]: patch entry must be a dict")
        kind = str(op.get("op") or "set").lower()
        if kind == "add_layer":
            new_lay = validate_layer_dict(op.get("layer") or op.get("value") or {}, len(cur["layers"]))
            if new_lay["id"] in layers_by_id:
                raise ValueError(f"ops[{oi}]: layer '{new_lay['id']}' already exists")
            cur["layers"].append(new_lay)
            layers_by_id[new_lay["id"]] = new_lay
            dirty.add(new_lay["id"])
            continue
        if kind == "remove_layer":
            lid = str(op.get("layer_id") or op.get("id") or "")
            if lid not in layers_by_id:
                raise ValueError(f"ops[{oi}]: unknown layer '{lid}'{_nearest(lid, layers_by_id)}")
            if preserve_locked and layers_by_id[lid].get("locked"):
                raise ValueError(f"ops[{oi}]: layer '{lid}' is locked (unlock or pass preserve_locked=False)")
            cur["layers"] = [l for l in cur["layers"] if l["id"] != lid]
            layers_by_id.pop(lid, None)
            dirty.add(lid)
            continue
        if kind == "move_layer":
            lid = str(op.get("layer_id") or op.get("id") or "")
            if lid not in layers_by_id:
                raise ValueError(f"ops[{oi}]: unknown layer '{lid}'{_nearest(lid, layers_by_id)}")
            raw_idx = op.get("index", 0)
            idx = max(0, min(len(cur["layers"]) - 1, 0 if raw_idx is None else int(raw_idx)))
            item = layers_by_id[lid]
            cur["layers"] = [l for l in cur["layers"] if l["id"] != lid]
            cur["layers"].insert(idx, item)
            dirty.add(lid)
            continue

        if kind not in ("set", "mul", "add"):
            raise ValueError(f"ops[{oi}].op: unknown op '{kind}' (allowed: set, mul, add, add_layer, remove_layer, move_layer)")
        raw_path = str(op.get("path") or "").strip()
        if not raw_path:
            raise ValueError(f"ops[{oi}].path: non-empty path required")
        parts = raw_path.split(".")
        if parts == ["layers"]:
            raise ValueError(f"ops[{oi}].path: cannot replace entire 'layers' list (use per-layer paths or add_layer/remove_layer)")
        if parts[0] == "layers" and len(parts) >= 2:
            parts = parts[1:]

        # Resolve target container: layer id OR top-level recipe section
        if parts[0] in layers_by_id:
            lid = parts[0]
            if preserve_locked and layers_by_id[lid].get("locked") and parts[-1] != "locked":
                raise ValueError(f"ops[{oi}]: layer '{lid}' is locked")
            container = layers_by_id[lid]
            sub = parts[1:]
            dirty.add(lid)
        else:
            container = cur
            sub = parts
            if parts[0] in ("color", "atlas_resolution", "shader_profile", "seed"):
                atlas_dirty = True
            if parts[0] not in ("color", "shader_profile", "atlas_resolution"):
                locked_ids = [lid for lid, l in layers_by_id.items() if l.get("locked")]
                if preserve_locked and locked_ids:
                    raise ValueError(f"ops[{oi}]: cannot modify global '{raw_path}' while layer(s) {locked_ids} are locked")
                dirty.update(layers_by_id.keys())

        if not sub:
            raise ValueError(f"ops[{oi}].path: incomplete path '{raw_path}'")
        node = container
        for seg in sub[:-1]:
            if not isinstance(node, dict):
                raise ValueError(f"ops[{oi}].path: '{raw_path}' traverses non-dict at '{seg}'")
            if seg not in node or not isinstance(node[seg], dict):
                node[seg] = {}
            node = node[seg]
        leaf = sub[-1]
        val = op.get("value")
        if kind == "set":
            if parts == ["color", "preset"] and val:
                pk = _check_enum(val, COLOR_PRESETS, f"ops[{oi}].value", upper=True)
                from .hair_card_studio_presets import COLOR_PALETTES
                pal = COLOR_PALETTES.get(pk, {})
                node.pop("root_rgb", None)
                node.pop("tip_rgb", None)
                for ck in ("melanin", "redness", "root_darkness", "tip_lightening", "streaks_pct", "streaks_shift", "grey_pct", "variation"):
                    if ck in pal:
                        node[ck] = pal[ck]
                node[leaf] = pk
            else:
                node[leaf] = val
        elif kind == "mul":
            if leaf not in node or isinstance(node[leaf], bool) or not isinstance(node[leaf], (int, float)):
                raise ValueError(f"ops[{oi}]: cannot mul missing or non-numeric field '{raw_path}'")
            node[leaf] = float(node[leaf]) * float(val)
        elif kind == "add":
            if leaf in node and (isinstance(node[leaf], bool) or not isinstance(node[leaf], (int, float))):
                raise ValueError(f"ops[{oi}]: cannot add to non-numeric field '{raw_path}'")
            node[leaf] = float(node.get(leaf, 0.0)) + float(val)

    validated = validate_recipe(cur)
    return validated, sorted(dirty), atlas_dirty


def parse_recipe_json(raw_json):
    """Parse optional JSON string/dict into a validated dict or raise ValueError."""
    if raw_json is None or raw_json == "":
        return None
    if isinstance(raw_json, dict):
        return raw_json
    try:
        parsed = json.loads(str(raw_json))
    except Exception as exc:
        raise ValueError(f"Invalid recipe_json: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("recipe_json must decode to a JSON object")
    return parsed


# ---------------------------------------------------------------------------
# Typed angelo_scene_program Verb Schemas (4 Lean Orthogonal Verbs)
# ---------------------------------------------------------------------------

CREATE_HAIR_CARDS_SCHEMA = obj({
    "head_object": NULLABLE_POINTER,
    "source_object": NULLABLE_POINTER,
    "source_mode": enum(SOURCE_MODES, "PRESET"),
    "card_style": enum(CARD_STYLES, "STANDARD"),
    "preset": enum(STYLE_PRESETS, "LAYERED_BOB"),
    "recipe_json": nullable(text(65536)),
    "color_preset": nullable(enum(COLOR_PRESETS)),
    "seed": integer(0, 1000000, 19),
    "tri_budget": integer(1000, 120000, 25000),
    "atlas_resolution": integer(256, 4096, 1024),
    "shader_profile": enum(SHADER_PROFILES, "PORTABLE"),
    "facing_axis": enum(FACING_AXES, "AUTO"),
    "hide_source": boolean(True),
    "include_accessories": boolean(True),
    "name": text(64, "Angelo_HairCards"),
    "alias": ALIAS,
})

EDIT_HAIR_CARDS_SCHEMA = obj({
    "ops_json": nullable(text(65536)),
    "ops": array(obj({
        "op": enum(("set", "mul", "add", "add_layer", "remove_layer", "move_layer"), "set"),
        "path": nullable(text(160)),
        "value": nullable(text(4096)),
        "layer_id": nullable(text(64)),
        "index": nullable(integer(0, 64)),
    }), 0, 64, []),
    "expect_rev": nullable(integer(1, 1000000)),
    "preserve_locked": boolean(True),
    "quality": enum(QUALITY_PRESETS, "HERO"),
    "reseed": boolean(False),
})

VIEW_HAIR_CARDS_SCHEMA = obj({
    "mode": enum(DISPLAY_MODES, "TEXTURED"),
    "cameras": array(enum(CAMERA_VIEWS, "front34"), 1, 5, ["front34", "back"]),
    "focus": enum(FOCUS_MODES, "FULL"),
    "lighting": enum(LIGHTING_PRESETS, "STUDIO"),
    "output_path": nullable(text(512)),
    "width": integer(256, 2048, 960),
    "height": integer(256, 2048, 480),
})

INSPECT_HAIR_CARDS_SCHEMA = obj({
    "hair_object": NULLABLE_POINTER,
    "include": array(enum(("audit", "recipe", "presets", "schema", "export_preflight"), "audit"), 1, 5, ["audit", "recipe"]),
    "head_object": NULLABLE_POINTER,
})

HAIR_CARD_STUDIO_SCHEMAS = {
    "create_hair_cards": CREATE_HAIR_CARDS_SCHEMA,
    "edit_hair_cards": EDIT_HAIR_CARDS_SCHEMA,
    "view_hair_cards": VIEW_HAIR_CARDS_SCHEMA,
    "inspect_hair_cards": INSPECT_HAIR_CARDS_SCHEMA,
}
HAIR_CARD_STUDIO_CREATE_KINDS = frozenset({"create_hair_cards"})
HAIR_CARD_STUDIO_SCENE_KINDS = frozenset({"inspect_hair_cards"})
HAIR_CARD_STUDIO_MUTATIONS = {
    "create_hair_cards": ("object", "mesh", "material", "image"),
    "edit_hair_cards": ("object", "mesh", "material", "image"),
    "view_hair_cards": ("object", "material"),
    "inspect_hair_cards": (),
}
HAIR_CARD_STUDIO_CREATES = {"create_hair_cards": ("object", "mesh")}
HAIR_CARD_STUDIO_GEOMETRY_KEEPS = frozenset({"create_hair_cards", "edit_hair_cards"})
HAIR_CARD_STUDIO_NOTES = {
    "create_hair_cards": (
        "create_hair_cards: builds AAA multi-tier game hair cards directly on a head mesh (from presets or "
        "custom layer recipes) or converts an existing hair mesh/curves/Guide Cage, with a baked multi-strip strand atlas, "
        "dome-transferred split normals, optical-depth vertex AO, and verified glTF 2.0 MASK + Clearcoat export."
    ),
    "edit_hair_cards": (
        "edit_hair_cards: patches an existing Hair Card Studio asset by stable layer ID or macro/color path "
        "(set/mul/add/add_layer/remove_layer) with revision checking, locked-layer protection, and audit telemetry."
    ),
    "view_hair_cards": (
        "view_hair_cards: switches a Hair Card Studio asset between Curves, layer-colored Solid, and Textured "
        "modes or captures a synchronized Curves | Solid | Textured diagnostic triptych PNG with layer legend."
    ),
    "inspect_hair_cards": (
        "inspect_hair_cards: read-only inspection returning Hair Card Studio presets, current recipe, spatial "
        "audit telemetry (coverage, penetration, tip stagger, symmetry, budget), machine-applicable hints, and GLB preflight."
    ),
}


def hair_card_studio_references(operation):
    kind, p = operation.get("kind"), operation.get("parameters", {})
    keys = ("head_object", "source_object") if kind == "create_hair_cards" else (("hair_object", "head_object") if kind == "inspect_hair_cards" else ())
    return [p[k] for k in keys if isinstance(p.get(k), str) and p[k].strip()]


def hair_card_studio_written_extra(operation):
    p = (operation.get("parameters") or {}) if operation.get("kind") == "create_hair_cards" else {}
    src = p.get("source_object")
    return [src] if (isinstance(src, str) and src.strip() and bool(p.get("hide_source", True))) else []


from .feature_guide_types import Guide as _Guide, H as _H  # noqa: E402

HAIR_CARD_STUDIO_GUIDE = _Guide(
    "hair_card_studio", "Hair Card Studio (real-time game hair cards, strand atlas & glTF 2.0 export)",
    "Generates game-ready layered hair cards directly on any head mesh (or converts an existing hair mesh/curves/Guide Cage) "
    "with a baked 12-entry multi-density procedural strand atlas, dome-transferred split normals, optical-depth AO, "
    "dual-lobe specular shading (verified glTF 2.0 MASK + Clearcoat), live Curves | Solid | Textured switching, "
    "and synchronized diagnostic triptych renders.",
    "Chat bar §1, View > Angelo > Model > Hair Card Studio, or F3 > Hair Card Studio.",
    "angelo_scene_program operations create_hair_cards, edit_hair_cards, view_hair_cards, and read-only "
    "inspect_hair_cards with the scene handle as target. For a Guide Cage use FROM_CURVES, its root as source_object and its mesh as head_object. "
    "Include source_object in write_set to hide it (default), or set hide_source=false for read-only access. "
    "Operators include bpy.ops.angelo.hair_card_studio_card / hair_card_create / hair_card_view_mode.",
    paths=(('Model', 'Hair Card Studio'),),
    examples=(
        {"operation": {"kind": "create_hair_cards", "target": None, "parameters": {"preset": "WAVY_PONYTAIL", "color_preset": "CHESTNUT", "tri_budget": 24000, "alias": "hair_1"}}},
        {"operation": {"kind": "edit_hair_cards", "target": _H, "parameters": {"ops": [{"op": "set", "path": "macros.length", "value": "1.15"}], "preserve_locked": True}}},
        {"operation": {"kind": "view_hair_cards", "target": _H, "parameters": {"mode": "SOLID"}}},
    ),
    menu=("hair_card_studio",), doc="hair_card_studio", heading="Hair Card Studio",
    requires=("angelo.hair_card_studio_card",),
    suggest="The person wants real-time game-ready hair cards, a ponytail/curly fade/layered bob hairstyle, a baked strand alpha atlas, or Three.js/glTF/Unity/Unreal hair card export.",
)
