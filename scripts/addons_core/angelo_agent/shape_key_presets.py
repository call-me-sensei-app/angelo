# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python shape key category constants and versioned JSON preset helpers (zero bpy/numpy)."""

import json
import math

CATEGORIES = ("ARKIT", "VRCHAT", "MMD", "FACIAL", "BODY", "CORRECTIVE", "OTHER")
CATEGORY_ORDER = {cat: idx for idx, cat in enumerate(CATEGORIES)}

PRESET_SCHEMA = "angelo.shape_key_preset.v1"
MAX_PRESET_KEYS = 512
MAX_PRESET_BYTES = 2 * 1024 * 1024
PRESET_MIN_VALUE = -10.0
PRESET_MAX_VALUE = 10.0


def _ensure_utf8(text, label):
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as err:
        raise ValueError("%s must be valid UTF-8 without lone surrogates" % label) from err


def _validate_key_name(key):
    if type(key) is not str or not key.strip() or len(key) > 64 or any(ord(c) < 32 or ord(c) == 127 for c in key):
        raise ValueError("Preset shape key names must be 1..64 printable characters")
    _ensure_utf8(key, "Preset shape key name")


def _validate_preset_number(val, key, *, clamp=False):
    if type(val) not in (int, float):
        raise ValueError("Preset value for %r must be a finite number" % key)
    try:
        num = float(val)
    except OverflowError as err:
        raise ValueError("Preset value for %r overflows finite float range" % key) from err
    if not math.isfinite(num):
        raise ValueError("Preset value for %r must be a finite number" % key)
    if clamp:
        return max(PRESET_MIN_VALUE, min(PRESET_MAX_VALUE, num))
    if not PRESET_MIN_VALUE <= num <= PRESET_MAX_VALUE:
        raise ValueError("Preset value for %r (%g) outside [%g, %g]" % (key, num, PRESET_MIN_VALUE, PRESET_MAX_VALUE))
    return num


def _validate_name(name):
    if type(name) is not str or not name.strip() or len(name) > 128 or any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise ValueError("Preset name must be 1..128 printable characters")
    _ensure_utf8(name, "Preset name")
    return name.strip()


def _validate_maps(values, mutes, *, clamp=False):
    if type(values) is not dict or len(values) > MAX_PRESET_KEYS:
        raise ValueError("Preset values must be an object with at most %d entries" % MAX_PRESET_KEYS)
    clean_values = {}
    for k, v in values.items():
        _validate_key_name(k)
        clean_values[k] = _validate_preset_number(v, k, clamp=clamp)
    clean_mutes = {}
    if mutes is not None:
        if type(mutes) is not dict or len(mutes) > MAX_PRESET_KEYS:
            raise ValueError("Preset mutes must be an object with at most %d entries" % MAX_PRESET_KEYS)
        for k, v in mutes.items():
            _validate_key_name(k)
            if type(v) is not bool:
                raise ValueError("Preset mute for %r must be a boolean" % k)
            clean_mutes[k] = v
    return clean_values, clean_mutes


def _no_duplicate_keys(pairs):
    out = {}
    for key, val in pairs:
        if key in out:
            raise ValueError("Duplicate JSON key in preset: %r" % key)
        out[key] = val
    return out


def _reject_constant(token):
    raise ValueError("Non-standard JSON numeric constant in preset: %r" % token)


def serialize_preset(name, values, mutes=None, *, clamp=False):
    """Serialize a shape key preset into strict versioned UTF-8 JSON."""
    clean_name = _validate_name(name)
    clean_values, clean_mutes = _validate_maps(values, mutes, clamp=clamp)
    payload = {"schema": PRESET_SCHEMA, "name": clean_name, "values": clean_values, "mutes": clean_mutes}
    encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True)
    if len(encoded.encode("utf-8")) > MAX_PRESET_BYTES:
        raise ValueError("Preset JSON exceeds maximum size of %d bytes" % MAX_PRESET_BYTES)
    return encoded


def parse_preset(raw):
    """Parse and strictly validate a shape key preset from JSON text, bytes, or dict."""
    if isinstance(raw, bytes):
        if len(raw) > MAX_PRESET_BYTES:
            raise ValueError("Preset payload exceeds maximum size of %d bytes" % MAX_PRESET_BYTES)
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError as err:
            raise ValueError("Preset must be valid UTF-8 JSON") from err
    if isinstance(raw, str):
        _ensure_utf8(raw, "Preset payload")
        if len(raw.encode("utf-8")) > MAX_PRESET_BYTES:
            raise ValueError("Preset payload exceeds maximum size of %d bytes" % MAX_PRESET_BYTES)
        try:
            data = json.loads(raw, object_pairs_hook=_no_duplicate_keys, parse_constant=_reject_constant)
        except (json.JSONDecodeError, RecursionError, OverflowError) as err:
            raise ValueError("Invalid preset JSON: %s" % err) from err
    elif isinstance(raw, dict):
        data = raw
    else:
        raise ValueError("Preset must be a JSON string, bytes, or dict")
    if type(data) is not dict:
        raise ValueError("Preset root must be a JSON object")
    extra = set(data) - {"schema", "name", "values", "mutes"}
    if extra:
        raise ValueError("Unexpected preset fields: %s" % ", ".join(sorted(map(str, extra))))
    if data.get("schema") != PRESET_SCHEMA:
        raise ValueError("Unsupported preset schema: %r (expected %r)" % (data.get("schema"), PRESET_SCHEMA))
    clean_name = _validate_name(data.get("name"))
    clean_values, clean_mutes = _validate_maps(data.get("values"), data.get("mutes", {}), clamp=False)
    return {"schema": PRESET_SCHEMA, "name": clean_name, "values": clean_values, "mutes": clean_mutes}


def diff_preset(preset, current_values, current_mutes=None, *, epsilon=1e-5):
    """Compute value/mute differences between a validated preset and current mesh key state."""
    parsed = parse_preset(preset)
    curr_mutes = current_mutes or {}
    changed_values, changed_mutes, missing_keys = {}, {}, []
    unchanged_count = 0
    for key, target_val in parsed["values"].items():
        if key not in current_values:
            missing_keys.append(key)
            continue
        cur_val = float(current_values[key])
        if abs(cur_val - target_val) > epsilon:
            changed_values[key] = {"before": cur_val, "after": target_val}
        else:
            unchanged_count += 1
    for key, target_mute in parsed["mutes"].items():
        if key not in current_values and key not in curr_mutes:
            if key not in missing_keys:
                missing_keys.append(key)
            continue
        cur_mute = bool(curr_mutes.get(key, False))
        if cur_mute != target_mute:
            changed_mutes[key] = {"before": cur_mute, "after": target_mute}
    return {
        "changed_values": changed_values,
        "changed_mutes": changed_mutes,
        "missing_keys": missing_keys,
        "unchanged_count": unchanged_count,
    }
