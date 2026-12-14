# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Per-mesh fabric settings shared by drape, refit and animation.

Store the preset and only the changed controls in a small JSON property.
The solver receives physical quantities rather than UI multipliers. A change
of material starts with fresh defaults, even on a sewn pattern.
"""

import json
import math
import re

from .cloth_fabric_library import FABRIC_LIBRARY, PHYSICAL_BOUNDS, get_fabric_spec

FABRIC_PROP = "angelo_fabric_physics"
SCALES = ("stretch_scale", "bend_scale", "hem_support")
TUNABLE = ("gsm", "thickness_mm", "damping", "friction_skin", "friction_cloth")

# A short material label, not an instruction parser. Require a unique
# family instead of guessing which part of a layered outfit to change.
_LABELS = {
    "COTTON_JERSEY": ("jersey",), "COTTON_FLEECE": ("fleece",),
    "COTTON_POPLIN": ("poplin",), "HEAVY_DENIM": ("denim",),
    "WOOL_GABARDINE": ("wool", "gabardine"), "PLEATED_POLY_TWILL": ("twill",),
    "TECHNICAL_NYLON": ("nylon",), "SATIN_WEAVE": ("satin", "charmeuse"),
    "SILK_CHIFFON": ("chiffon",), "RIB_KNIT": ("rib", "ribbed"),
    "FRENCH_TERRY": ("terry",), "JACKET_LEATHER": ("leather", "leatherette"),
}


def match_fabric(label):
    """Resolve a fabric label independently of garment type or scene object names."""
    text = str(label).lower()
    words = set(re.findall("[a-z]+", text))
    if words & {"not", "no", "without", "except", "non"}:
        return None
    keys = [key for key, names in _LABELS.items() if words.intersection(names)]
    if not keys and "silk" in words:
        keys = ["SILK_CHIFFON" if "sheer" in words else "SATIN_WEAVE"]
    if len(keys) != 1 or ("silk" in words and keys[0] not in {"SATIN_WEAVE", "SILK_CHIFFON"}):
        return None
    if "cotton" in words and keys[0] not in {
            "COTTON_JERSEY", "COTTON_FLEECE", "COTTON_POPLIN", "FRENCH_TERRY", "RIB_KNIT", "HEAVY_DENIM"}:
        return None
    if keys[0] == "SATIN_WEAVE" and ("lightweight" in words or re.search(r"\b88\s*gsm\b", text)):
        return "SILK_SATIN_88"
    if keys[0] != "JACKET_LEATHER":
        return keys[0]
    if words & {"faux", "pu", "synthetic", "vegan", "leatherette"}:
        return "FAUX_LEATHER"
    soft = words & {"soft", "light", "lightweight", "supple"}
    heavy = words & {"heavy", "rigid", "stiff", "thick"}
    if soft and heavy:
        return None
    return "LEATHER_SOFT" if soft else "LEATHER_HEAVY" if heavy else "JACKET_LEATHER"


def defaults(key):
    spec = get_fabric_spec(key)
    return {**{name: 1.0 for name in SCALES}, **{name: getattr(spec, name) for name in TUNABLE}}


def control_bounds(name):
    if name == "hem_support":
        return 0.0, 4.0
    return (0.30, 2.0) if name in SCALES else PHYSICAL_BOUNDS[name][:2]


def _validated(key, changes):
    if not isinstance(changes, dict) or changes.keys() - set(SCALES + TUNABLE):
        raise ValueError("Invalid fabric controls")
    values = defaults(key)
    for name, value in changes.items():
        lo, hi = control_bounds(name)
        if type(value) not in (int, float) or not lo <= value <= hi:
            raise ValueError("Invalid fabric value for %s" % name)
        values[name] = float(value)
    return values


def read_settings(garment):
    raw = garment.data.get(FABRIC_PROP)
    if raw is None:
        return None, {}
    try:
        record = json.loads(raw)
        if record["version"] != 1:
            raise ValueError("Unknown fabric version")
        key = get_fabric_spec(record["preset"]).key
        return key, _validated(key, record["controls"])
    except (KeyError, ValueError, TypeError, RecursionError) as error:
        raise ValueError("Invalid garment fabric settings. Reset them in Fabric Physics.") from error


def save_settings(garment, key, controls):
    values = _validated(key, controls)
    changes = {k: round(values[k], 6) for k, v in defaults(key).items()
               if not math.isclose(values[k], v, abs_tol=1e-6)}
    garment.data[FABRIC_PROP] = json.dumps({"version": 1, "preset": key, "controls": changes}, sort_keys=True)


def _studio_key(garment):
    from .garment_studio_spec import PATTERN_META_PROP

    raw = garment.data.get(PATTERN_META_PROP)
    if not raw:
        return None
    try:
        meta = json.loads(raw)
        key = meta.get("fabric_preset") if isinstance(meta, dict) else None
        return key if isinstance(key, str) and key in FABRIC_LIBRARY else None
    except (ValueError, TypeError, RecursionError):
        return None


def garment_controls(garment, preset=None, *, fallback=None):
    """An explicit preset wins. Only reuse settings belonging to that fabric."""
    saved, controls = read_settings(garment)
    key = preset
    if not key or key == "AUTO":
        key = saved or _studio_key(garment) or fallback
    if not key:
        return None, {}
    key = get_fabric_spec(key).key
    return key, controls if key == saved else defaults(key)


def _bending_length_cm(spec, controls):
    return spec.bending_length_cm * controls["bend_scale"] ** (1.0 / 3.0)


def motion_hem(garment, preset):
    """Return bending length in metres and edge support for rest-shape cloth bakes."""
    key, controls = garment_controls(garment, preset)
    if not key:
        return 0.0, 0.0
    return _bending_length_cm(get_fabric_spec(key), controls) * 0.01, controls["hem_support"]


def physical_overrides(key, controls):
    """Preserve tensile anisotropy. Bending rigidity is cubic in bending length."""
    spec = get_fabric_spec(key)
    values = _validated(key, controls)
    raw = {name: values[name] for name in TUNABLE}
    raw["warp_stiffness_nm"] = spec.warp_stiffness_nm * values["stretch_scale"]
    raw["weft_stiffness_nm"] = spec.weft_stiffness_nm * values["stretch_scale"]
    raw["bending_length_cm"] = _bending_length_cm(spec, values)
    return {k: v for k, v in raw.items() if v != getattr(spec, k)}


def resolve_garment_fabric(garment, preset=None, *, fallback=None):
    key, controls = garment_controls(garment, preset, fallback=fallback)
    return key, physical_overrides(key, controls) if key else {}


def motion_fabric(garment, preset):
    """Inherit session-wide contact and damping only from configured garments."""
    key, raw = resolve_garment_fabric(garment, preset)
    if not key:
        return "COTTON_POPLIN", {}
    spec = get_fabric_spec(key)
    for name in ("friction_skin", "damping", "clearance_mm"):
        raw.setdefault(name, getattr(spec, name))
    return key, raw


def refit_overrides(key, overrides, stiffness, bend_stiffness):
    """Legacy refit sliders act relative to their defaults, for this solve only."""
    spec = get_fabric_spec(key)
    raw = dict(overrides)
    if abs(stiffness - 0.82) > 1e-6:
        for name in ("warp_stiffness_nm", "weft_stiffness_nm"):
            value = raw.get(name, getattr(spec, name)) * stiffness / 0.82
            raw[name] = max(PHYSICAL_BOUNDS[name][0], value)
    if abs(bend_stiffness - 0.35) > 1e-6:
        length = raw.get("bending_length_cm", spec.bending_length_cm)
        raw["bending_length_cm"] = max(0.7, length * (bend_stiffness / 0.35) ** (1 / 3))
    return raw


def remember_fabric(garment, key):
    """Call only after a successful explicit material selection in a fit operation."""
    current, _ = read_settings(garment)
    if current != key:
        save_settings(garment, key, {})
