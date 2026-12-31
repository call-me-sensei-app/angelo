# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-stdlib schema, presets, region specs & bone matchers for Body Jiggle Studio (NO_NUMPY_OK)."""

import re

from ...action_schema_types import array, boolean, enum, integer, nullable, number, obj, stated, text

BODY_JIGGLE_OPS = (
    "INSPECT",
    "SETUP",
    "UPDATE",
    "ADJUST_REGIONS",
    "TEST_BOUNCE",
    "EXPORT_PHYSICS",
    "REMOVE",
)

JIGGLE_MODES = ("AUTO", "MESH", "BONE", "COUPLED_IPC")
JIGGLE_PRESETS = ("FIRM", "NATURAL", "SOFT", "STYLIZED")
SUPPORT_LEVELS = ("NONE", "LIGHT", "FITTED", "TIGHT")
EXPORT_TARGETS = ("VRM", "VRCHAT", "GODOT", "UNREAL", "ALL")
EXPORT_MODES = ("BAKED", "RUNTIME")
COUPLED_IPC_FABRICS = (
    "AUTO",
    "SILK_CHIFFON",
    "COTTON_POPLIN",
    "MEASURED_SILK",
    "MEASURED_JERSEY",
    "MEASURED_COTTON",
    "HEAVY_DENIM",
    "MEASURED_LEATHER",
)
FABRIC_ZONE_MODES = ("UNIFORM", "ANATOMICAL")
IPC_DEVICES = ("AUTO", "CPU", "METAL", "CUDA")

REGION_KEYS = ("BREAST_L", "BREAST_R", "GLUTE_L", "GLUTE_R")
BREAST_REGIONS = ("BREAST_L", "BREAST_R")
GLUTE_REGIONS = ("GLUTE_L", "GLUTE_R")

STATE_PROP = "angelo_body_jiggle"
STATE_VERSION = 2

JIGGLE_MODIFIER_NAME = "Angelo_BodyJiggle"
JIGGLE_NODE_GROUP_NAME = "Angelo_BodyJiggle_GN"
JIGGLE_LAYER_NAME = "Angelo_Jiggle"
JIGGLE_BASE_LAYER_NAME = "Base"
JIGGLE_MESH_ACTION_SUFFIX = "_Angelo_JiggleMesh"
JIGGLE_COLLECTION_SUFFIX = "_JiggleProxies"
JIGGLE_EMPTY_PREFIX = "AngeloJig_"
JIGGLE_BACKUP_ATTR = "_angelo_jiggle_wbackup"
JIGGLE_SETUP_UID_PROP = "_angelo_jiggle_uid"
JIGGLE_MESH_UID_PROP = "_angelo_jiggle_mesh_uid"

# Canonical per-region descriptors: names intentionally avoid all _SPRING_EXCLUDED_TOKENS in vrm_mapping.py.
REGION_SPECS = {
    "BREAST_L": {
        "kind": "BREAST",
        "side": "L",
        "anchor_role": "Chest",
        "bone_name": "jiggle_breast.L",
        "attr_name": "angelo_jiggle_breast_l",
        "anchor_socket": "Anchor Breast L",
        "jiggle_socket": "Jiggle Breast L",
        "dmax_socket": "DMax Breast L",
        "asym_factor": 1.03,
    },
    "BREAST_R": {
        "kind": "BREAST",
        "side": "R",
        "anchor_role": "Chest",
        "bone_name": "jiggle_breast.R",
        "attr_name": "angelo_jiggle_breast_r",
        "anchor_socket": "Anchor Breast R",
        "jiggle_socket": "Jiggle Breast R",
        "dmax_socket": "DMax Breast R",
        "asym_factor": 0.97,
    },
    "GLUTE_L": {
        "kind": "GLUTE",
        "side": "L",
        "anchor_role": "Hips",
        "bone_name": "jiggle_glute.L",
        "attr_name": "angelo_jiggle_glute_l",
        "anchor_socket": "Anchor Glute L",
        "jiggle_socket": "Jiggle Glute L",
        "dmax_socket": "DMax Glute L",
        "asym_factor": 1.03,
    },
    "GLUTE_R": {
        "kind": "GLUTE",
        "side": "R",
        "anchor_role": "Hips",
        "bone_name": "jiggle_glute.R",
        "attr_name": "angelo_jiggle_glute_r",
        "anchor_socket": "Anchor Glute R",
        "jiggle_socket": "Jiggle Glute R",
        "dmax_socket": "DMax Glute R",
        "asym_factor": 0.97,
    },
}

JIGGLE_OBJ_SOCKETS = frozenset(
    sock
    for meta in REGION_SPECS.values()
    for sock in (meta["anchor_socket"], meta["jiggle_socket"])
)

# Calibrated starting presets for breast tissue (grounded in Scurr 2009 / Cai 2018); glutes derive via GLUTE_MODIFIERS.
PRESET_PARAMS = {
    "FIRM": {
        "frequency_hz": 3.8,
        "damping_ratio": 0.38,
        "mass_gain": 0.58,
        "limit_out": 0.18,
        "limit_in": 0.06,
        "limit_up": 0.15,
        "limit_down": 0.20,
        "limit_lat": 0.15,
        "tilt_share": 0.50,
        "squash_strength": 0.38,
    },
    "NATURAL": {
        "frequency_hz": 2.7,
        "damping_ratio": 0.25,
        "mass_gain": 0.75,
        "limit_out": 0.30,
        "limit_in": 0.09,
        "limit_up": 0.24,
        "limit_down": 0.32,
        "limit_lat": 0.22,
        "tilt_share": 0.55,
        "squash_strength": 0.52,
    },
    "SOFT": {
        "frequency_hz": 2.2,
        "damping_ratio": 0.18,
        "mass_gain": 0.88,
        "limit_out": 0.40,
        "limit_in": 0.11,
        "limit_up": 0.30,
        "limit_down": 0.40,
        "limit_lat": 0.28,
        "tilt_share": 0.58,
        "squash_strength": 0.62,
    },
    "STYLIZED": {
        "frequency_hz": 1.95,
        "damping_ratio": 0.13,
        "mass_gain": 1.00,
        "limit_out": 0.48,
        "limit_in": 0.13,
        "limit_up": 0.36,
        "limit_down": 0.46,
        "limit_lat": 0.34,
        "tilt_share": 0.62,
        "squash_strength": 0.72,
    },
}

# Anatomical glute modifiers applied over base breast preset values.
GLUTE_MODIFIERS = {
    "freq_mult": 1.15,
    "damping_add": 0.05,
    "limit_mult": 0.78,
    "tilt_mult": 0.72,
    "squash_mult": 1.00,
}

# Clothing / garment support modifiers.
SUPPORT_MODIFIERS = {
    "NONE": {"freq_mult": 1.00, "damping_add": 0.00, "limit_mult": 1.00, "gain_mult": 1.00},
    "LIGHT": {"freq_mult": 1.12, "damping_add": 0.05, "limit_mult": 0.85, "gain_mult": 0.92},
    "FITTED": {"freq_mult": 1.38, "damping_add": 0.14, "limit_mult": 0.55, "gain_mult": 0.72},
    "TIGHT": {"freq_mult": 1.85, "damping_add": 0.30, "limit_mult": 0.25, "gain_mult": 0.45},
}

# Whole-token bone recognition tables (never substring match 'butt' inside 'button').
_BREAST_TOKENS = frozenset({"breast", "breasts", "bust", "boob", "boobs", "pectoral", "pec", "oppai", "mune"})
_GLUTE_TOKENS = frozenset({"glute", "glutes", "gluteus", "butt", "buttock", "buttocks", "booty", "oshiri", "siri"})
_CJK_BREAST = ("左胸", "右胸", "胸")
_CJK_GLUTE = ("左尻", "右尻", "尻", "お尻")
_LEFT_TOKENS = frozenset({"l", "left", "lt"})
_RIGHT_TOKENS = frozenset({"r", "right", "rt"})
_EXCLUDED_HELPER_TOKENS = frozenset({"mch", "org", "ik", "pole", "target", "twist", "roll", "mech"})
_MAX_BAKE_KEYS = 7800


def resolve_region_params(region_key, preset="NATURAL", support="NONE", overrides=None):
    """Compute effective per-region physics parameters from preset + support + optional user overrides."""
    rkey = str(region_key or "BREAST_L").upper()
    meta = REGION_SPECS.get(rkey, REGION_SPECS["BREAST_L"])
    p_key = str(preset or "NATURAL").upper()
    s_key = str(support or "NONE").upper()
    base = dict(PRESET_PARAMS.get(p_key, PRESET_PARAMS["NATURAL"]))
    sup = SUPPORT_MODIFIERS.get(s_key, SUPPORT_MODIFIERS["NONE"])
    ov = overrides if isinstance(overrides, dict) else {}

    is_glute = meta["kind"] == "GLUTE"
    freq = base["frequency_hz"] * (GLUTE_MODIFIERS["freq_mult"] if is_glute else 1.0) * sup["freq_mult"]
    zeta = base["damping_ratio"] + (GLUTE_MODIFIERS["damping_add"] if is_glute else 0.0) + sup["damping_add"]
    gain = base["mass_gain"] * sup["gain_mult"]
    lim_scale = (GLUTE_MODIFIERS["limit_mult"] if is_glute else 1.0) * sup["limit_mult"]
    tilt = base["tilt_share"] * (GLUTE_MODIFIERS["tilt_mult"] if is_glute else 1.0)
    squash = base["squash_strength"] * (GLUTE_MODIFIERS["squash_mult"] if is_glute else 1.0)

    amount = float(ov.get("amount", 1.0))
    amount = max(0.0, min(2.0, amount))
    asym = bool(ov.get("asymmetry", True))
    if asym:
        freq *= meta["asym_factor"]

    if ov.get("frequency_hz") is not None:
        freq = float(ov["frequency_hz"]) * (meta["asym_factor"] if asym else 1.0)
    if ov.get("damping_ratio") is not None:
        zeta = float(ov["damping_ratio"])
    if ov.get("gravity_scale") is not None:
        grav_scale = max(0.0, min(2.0, float(ov["gravity_scale"])))
    else:
        grav_scale = 1.0
    if ov.get("tilt_share") is not None:
        tilt = max(0.0, min(1.0, float(ov["tilt_share"])))
    if ov.get("squash_strength") is not None:
        squash = max(0.0, min(1.0, float(ov["squash_strength"])))
    if ov.get("limit_scale") is not None:
        lim_scale *= max(0.05, min(2.5, float(ov["limit_scale"])))

    return {
        "region": rkey,
        "kind": meta["kind"],
        "side": meta["side"],
        "frequency_hz": max(0.3, min(15.0, float(freq))),
        "damping_ratio": max(0.02, min(3.0, float(zeta))),
        "mass_gain": max(0.0, min(2.0, float(gain) * amount)),
        "gravity_scale": grav_scale,
        "amount": amount,
        "limit_out": max(0.01, float(base["limit_out"]) * lim_scale * max(0.25, amount)),
        "limit_in": max(0.005, float(base["limit_in"]) * lim_scale * max(0.25, amount)),
        "limit_up": max(0.01, float(base["limit_up"]) * lim_scale * max(0.25, amount)),
        "limit_down": max(0.01, float(base["limit_down"]) * lim_scale * max(0.25, amount)),
        "limit_lat": max(0.01, float(base["limit_lat"]) * lim_scale * max(0.25, amount)),
        "tilt_share": max(0.0, min(1.0, float(tilt))),
        "squash_strength": max(0.0, min(1.0, float(squash) * min(1.25, amount))),
    }


def tokenize_bone_name(name):
    """Split bone name into lowercase whole tokens (CamelCase, dots, underscores, hyphens, digits)."""
    s = str(name or "")
    s = re.sub(r"([a-z])([A-Z])", r"\1_\2", s)
    s = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", s)
    s = re.sub(r"([a-zA-Z])(\d)", r"\1_\2", s)
    s = re.sub(r"(\d)([a-zA-Z])", r"\1_\2", s)
    return [tok for tok in re.split(r"[^a-z0-9]+", s.lower()) if tok]


def _detect_side(raw_name, tokens, head_x=None):
    raw = str(raw_name or "")
    if "左" in raw:
        return "L"
    if "右" in raw:
        return "R"
    # DAZ/CC4 prefix convention: lPectoral / rPectoral / lGlute / rGlute
    if len(raw) >= 2 and raw[0] in ("l", "r") and raw[1].isupper():
        return "L" if raw[0] == "l" else "R"
    # Check boundary tokens (first/last) before interior tokens so 'l_breast' or 'breast.R' resolves cleanly
    for tok in (tokens[-1:] + tokens[:1] + tokens[1:-1]):
        if tok in _LEFT_TOKENS:
            return "L"
        if tok in _RIGHT_TOKENS:
            return "R"
    if head_x is not None and abs(float(head_x)) > 1e-4:
        return "L" if float(head_x) > 0.0 else "R"
    return None


def match_existing_jiggle_bones(bone_names, bone_heads=None, deform_flags=None):
    """Find existing breast/glute bones by whole-token match, preferring Rigify controls over DEF- mirrors."""
    bnames = list(bone_names or ())
    bset = set(bnames)
    heads = bone_heads or {}
    deforms = deform_flags or {}
    candidates = {k: [] for k in REGION_KEYS}

    for name in bnames:
        toks = tokenize_bone_name(name)
        tset = set(toks)
        if tset & _EXCLUDED_HELPER_TOKENS:
            continue

        # Classify region kind using strict whole tokens (or exact CJK anatomy terms).
        kind = None
        if tset & _BREAST_TOKENS or any(cjk in name for cjk in _CJK_BREAST):
            kind = "BREAST"
        elif tset & _GLUTE_TOKENS or any(cjk in name for cjk in _CJK_GLUTE):
            kind = "GLUTE"
        if kind is None:
            continue

        hx = None
        if name in heads and heads[name] is not None:
            hx = heads[name][0]
        side = _detect_side(name, toks, head_x=hx)
        if side is None:
            continue
        rkey = f"{kind}_{side}"

        # Scoring priority:
        # 1. Angelo's own injected jiggle bones first (for idempotent updates).
        # 2. Rigify control bone (breast.L when DEF-breast.L also exists) over DEF- mirror.
        # 3. Direct deforming bones (VRoid J_Sec_L_Bust1, DAZ lPectoral, MMD 左胸).
        # 4. Shorter / root-level chain bones over tip/sub-bones (Bust1 over Bust2).
        score = 0
        if name.lower().startswith("jiggle_"):
            score += 200
        is_def_prefix = name.startswith("DEF-")
        ctrl_counterpart = name[4:] if is_def_prefix else None
        if not is_def_prefix and f"DEF-{name}" in bset:
            score += 120  # Rigify control bone driving DEF-breast.L/R
        elif is_def_prefix and ctrl_counterpart in bset:
            score -= 80   # Prefer the control bone so Rigify constraints don't fight
        if deforms.get(name, True):
            score += 30
        if any(t in ("end", "tip", "02", "2", "001") for t in toks[-2:]):
            score -= 25
        if any(t in ("1", "01", "base", "root") for t in toks[-2:]):
            score += 10
        candidates[rkey].append((score, len(name), name))

    out = {}
    for rkey, rows in candidates.items():
        if rows:
            rows.sort(key=lambda r: (-r[0], r[1], r[2]))
            out[rkey] = rows[0][2]
    return out


_REGION_OVERRIDE_SCHEMA = obj({
    "region": enum(REGION_KEYS, "BREAST_L"),
    "enabled": nullable(boolean(True)),
    "center_offset": nullable(array(number(-1.0, 1.0), 3, 3)),
    "radii": nullable(array(number(0.005, 1.0), 3, 3)),
    "radius_scale": nullable(number(0.25, 3.0)),
}, required=("region",))

_FABRIC_ZONE_SCHEMA = obj({
    "vertex_group": text(128),
    "fabric_preset": nullable(enum(COUPLED_IPC_FABRICS, "SILK_CHIFFON")),
    "stiffness_scale": number(0.05, 10.0, 1.0),
    "bend_scale": number(0.05, 10.0, 1.0),
    "friction": nullable(number(0.01, 1.5)),
}, required=("vertex_group",))

BODY_JIGGLE_SCHEMA = stated(obj({
    "operation": enum(BODY_JIGGLE_OPS, "INSPECT"),
    "target_object": nullable(text(128)),
    "armature": nullable(text(128)),
    "garments": array(text(128), 0, 32, []),
    "mode": enum(JIGGLE_MODES, "AUTO"),
    "preset": enum(JIGGLE_PRESETS, "NATURAL"),
    "support": enum(SUPPORT_LEVELS, "NONE"),
    "enable_breast": boolean(True),
    "enable_glute": boolean(True),
    "force_enable": boolean(False),
    "redetect": boolean(False),
    "amount": number(0.0, 2.0, 1.0),
    "frequency_hz": nullable(number(0.3, 15.0)),
    "damping_ratio": nullable(number(0.02, 3.0)),
    "gravity_scale": number(0.0, 2.0, 1.0),
    "squash_strength": nullable(number(0.0, 1.0)),
    "tilt_share": nullable(number(0.0, 1.0)),
    "limit_scale": number(0.05, 2.5, 1.0),
    "asymmetry": boolean(True),
    "frame_start": nullable(integer(-100000, 100000)),
    "frame_end": nullable(integer(-100000, 100000)),
    "loop": boolean(False),
    "max_influences": integer(4, 8, 4),
    "region_overrides": array(_REGION_OVERRIDE_SCHEMA, 0, 4, []),
    "cloth_fabric": enum(COUPLED_IPC_FABRICS, "SILK_CHIFFON"),
    "fabric_zone_mode": enum(FABRIC_ZONE_MODES, "UNIFORM"),
    "fabric_zones": array(_FABRIC_ZONE_SCHEMA, 0, 16, []),
    "ipc_substeps": integer(1, 16, 4),
    "ipc_device": enum(IPC_DEVICES, "AUTO"),
    "measure_cushioning": boolean(True),
    "export_target": enum(EXPORT_TARGETS, "VRM"),
    "export_mode": enum(EXPORT_MODES, "RUNTIME"),
    "output_dir": nullable(text(512)),
    "overwrite": boolean(False),
    "dry_run": boolean(False),
    "flesh_attenuation": number(0.0, 1.0, 0.35),
    "test_hops": integer(1, 6, 2),
    "test_period_s": number(0.2, 2.0, 0.5),
}, required=("operation",)), keep=("operation",))

BODY_JIGGLE_SCHEMAS = {"body_jiggle_ops": BODY_JIGGLE_SCHEMA}
BODY_JIGGLE_SCENE_KINDS = frozenset({"body_jiggle_ops"})
BODY_JIGGLE_GEOMETRY_KEEPS = ("body_jiggle_ops",)
BODY_JIGGLE_MUTATIONS = {"body_jiggle_ops": ("creates", "object", "mesh", "armature", "modifier", "action")}

BODY_JIGGLE_NOTES = {
    "body_jiggle_ops": (
        "Body Jiggle Studio — simple, anatomically grounded soft-tissue secondary motion for breasts and glutes "
        "(cross-platform macOS/Windows/Linux, zero Python per-frame handlers, deterministic scrubbing & Cycles/EEVEE "
        "motion blur). Supports three unified modes: MESH mode (default AUTO; zero skeleton/weight edits via "
        "anisotropic piecewise oscillator, bone-parented Empties + Geometry Nodes local-frame deformer keeping fitted "
        "garments in lockstep), BONE mode (reuses existing Rigify/VRM/VRoid/MMD/DAZ/CC4 bones or injects leaf bones "
        "with zero-drift anchor weight stealing, 4-bone cap, and Blender 5.3 Action OFFSET-layer baking + runtime "
        "export to VRM 1.0, VRChat PhysBone v1.1, Godot 4.6+, Unreal 5), and COUPLED_IPC mode (two-way Exact IPC "
        "frictional contact between volumetric FLESH_TISSUE soft tissue and loose/multi-zone garments on Metal/CUDA/"
        "CPU, letting sides hug the torso while center necklines drape freely and returning side/center gap and "
        "vertical cushioning telemetry). Operations: INSPECT, SETUP, UPDATE, ADJUST_REGIONS, TEST_BOUNCE, "
        "EXPORT_PHYSICS, and REMOVE."
    ),
}
