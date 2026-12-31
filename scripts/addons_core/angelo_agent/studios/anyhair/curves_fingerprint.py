# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bounded exact BLAKE2b-256 fingerprinting for dense Blender 5.3 Hair CURVES (up to 4.0M points / 288 MB)."""

import hashlib

from ...rna_fields import read_optional
from ...scene_read_values import hash_value, label

MAX_HAIR_CURVES_POINTS = 4_000_000
MAX_HAIR_CURVES_BYTES = 288_000_000

_CURVES_ATTR_SPECS = {
    "FLOAT": ("value", 1, "float32", 4),
    "INT": ("value", 1, "int32", 4),
    "INT8": ("value", 1, "int8", 1),
    "BOOLEAN": ("value", 1, "bool", 1),
    "FLOAT2": ("vector", 2, "float32", 8),
    "FLOAT_VECTOR": ("vector", 3, "float32", 12),
    "FLOAT_COLOR": ("color", 4, "float32", 16),
    "BYTE_COLOR": ("color", 4, "float32", 16),
    "QUATERNION": ("value", 4, "float32", 16),
}


def fingerprint_hair_curves(obj, work, unsupported, shape_keys_fn, resource_fn):
    """Exact bounded BLAKE2b-256 digest of a Blender 5.3 ``CURVES`` datablock (positions, offsets, attrs, surface)."""
    data = getattr(obj, "data", None)
    if data is None:
        unsupported.append("missing_curve_data")
        return hash_value(None)
    n_pts = int(len(getattr(data, "points", ()) or ()))
    n_crv = int(len(getattr(data, "curves", ()) or ()))
    if n_pts > MAX_HAIR_CURVES_POINTS:
        unsupported.append("curve_data_budget")
        return hash_value(None)
    try:
        import numpy as np
    except ImportError:
        unsupported.append("curves_numpy_unavailable")
        return hash_value(None)

    work.take(items=1)
    # Capture curve offsets (n_crv + 1 int32s) so curve topology splits are bound exactly.
    offsets_dig = "empty"
    if n_crv > 0:
        if hasattr(data, "curve_offset_data") and len(data.curve_offset_data) == n_crv + 1:
            off_buf = np.empty(n_crv + 1, dtype=np.int32)
            data.curve_offset_data.foreach_get("value", off_buf)
        else:
            off_buf = np.array([c.first_point_index for c in data.curves] + [n_pts], dtype=np.int32)
        offsets_dig = hashlib.blake2b(memoryview(off_buf).cast("B"), digest_size=32).hexdigest()
        work.take(items=1, packed=(n_crv + 1) * 4)

    rows = []
    total_bytes = (n_crv + 1) * 4 if n_crv > 0 else 0
    for attr in sorted(getattr(data, "attributes", ()) or (), key=lambda a: a.name):
        dom = str(getattr(attr, "domain", "") or "")
        if dom not in {"POINT", "CURVE"}:
            continue
        dt = str(getattr(attr, "data_type", "") or "")
        spec = _CURVES_ATTR_SPECS.get(dt)
        if spec is None:
            unsupported.append("unfingerprinted_curves_attr:" + dt)
            continue
        count = n_pts if dom == "POINT" else n_crv
        field, width, np_dt, stride = spec
        n_bytes = count * stride
        total_bytes += n_bytes
        if total_bytes > MAX_HAIR_CURVES_BYTES:
            unsupported.append("curve_data_budget")
            return hash_value(None)
        work.take(items=1, packed=n_bytes)
        if count == 0:
            dig = "empty"
        else:
            buf = np.empty(count * width, dtype=getattr(np, np_dt))
            attr.data.foreach_get(field, buf)
            if np_dt == "float32" and not bool(np.all(np.isfinite(buf))):
                unsupported.append("non_finite_curve_attribute")
                return hash_value(None)
            dig = hashlib.blake2b(memoryview(buf).cast("B"), digest_size=32).hexdigest()
        rows.append([label(attr.name), dt, dom, count, dig])

    surf = read_optional(data, "surface")
    surf_ref = resource_fn(surf, "OBJECT") if surf is not None else None
    surf_uv = str(read_optional(data, "surface_uv_map", "") or "")
    settings = [
        bool(read_optional(data, "use_mirror_x", False)),
        bool(read_optional(data, "use_mirror_y", False)),
        bool(read_optional(data, "use_mirror_z", False)),
        str(read_optional(data, "selection_domain", "") or ""),
    ]
    skeys = shape_keys_fn(obj, work)
    return hash_value(["curves_v2", n_crv, n_pts, offsets_dig, surf_ref, label(surf_uv), settings, rows, skeys])
