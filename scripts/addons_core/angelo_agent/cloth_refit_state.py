# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Preflight validation, coordinate fingerprinting, and shape-key state tracking for cloth refit.

Lazy-imports ``numpy`` so non-simulation callers stay lightweight. Uses zero ``as_pointer()`` calls.
"""

import hashlib
import math

from .cloth_refit_spec import ORIG_COORDS_ATTR, ORIG_FP_PROP, REFIT_KEY_PROP, REFIT_KEYS_MAP_PROP
from . import mesh_buffers

_DEFORM_ONLY_MODIFIERS = frozenset({
    "ARMATURE", "CAST", "CORRECTIVE_SMOOTH", "CURVE", "DISPLACE", "HOOK",
    "LAPLACIANDEFORM", "LAPLACIANSMOOTH", "LATTICE", "MASK", "MESH_DEFORM",
    "SHRINKWRAP", "SIMPLE_DEFORM", "SMOOTH", "SURFACE_DEFORM", "WARP", "WAVE",
})


def check_invertible_matrix(mat, label, det_eps=1e-10):
    """Raise ``ValueError`` if 4x4 or 3x3 matrix ``mat`` is non-finite or singular (scale-aware for cm/mm rigs)."""
    for row in mat:
        for val in row:
            if not math.isfinite(float(val)):
                raise ValueError("'%s' has a non-finite transform matrix" % label)
    m3 = mat.to_3x3() if hasattr(mat, "to_3x3") else mat
    det = float(m3.determinant())
    col_norms = [
        math.sqrt(sum(float(m3[r][c]) ** 2 for r in range(3)))
        for c in range(3)
    ]
    min_col = min(col_norms)
    vol_ref = col_norms[0] * col_norms[1] * col_norms[2]
    eff_eps = min(float(det_eps), max(1e-18, 1e-8 * vol_ref))
    if (not math.isfinite(det)) or min_col <= 1e-7 or abs(det) <= eff_eps:
        raise ValueError("'%s' has a singular transform matrix (zero scale)" % label)
    try:
        inv = mat.inverted()
    except ValueError as err:
        raise ValueError("'%s' has a singular transform matrix" % label) from err
    for row in inv:
        for val in row:
            if not math.isfinite(float(val)):
                raise ValueError("'%s' has a singular transform matrix" % label)


def check_armature_rest_matrices(armature_obj, garment_obj=None):
    """Validate armature world transform and active deform bone rest matrices used by ``garment_obj``."""
    if armature_obj is None:
        return
    check_invertible_matrix(armature_obj.matrix_world, armature_obj.name)
    if garment_obj is None:
        return
    used_indices = {g.group for v in garment_obj.data.vertices for g in v.groups if g.weight > 1e-6}
    g_names = {vg.name for vg in garment_obj.vertex_groups if vg.index in used_indices}
    bones = list(armature_obj.data.bones)
    has_deform = any(b.use_deform for b in bones)
    for rb in bones:
        if (rb.use_deform or not has_deform) and rb.name in g_names:
            check_invertible_matrix(rb.matrix_local, "%s:%s" % (armature_obj.name, rb.name))


def check_mesh_finite_coords(mesh, label):
    """Raise ``ValueError`` if any vertex coordinate in ``mesh`` is NaN or Inf."""
    import numpy as np

    n = len(mesh.vertices)
    if n == 0:
        return
    buf = np.empty(n * 3, dtype=np.float32)
    mesh_buffers.read_positions(mesh, buf)
    if not np.all(np.isfinite(buf)):
        raise ValueError("'%s' contains non-finite vertex coordinates" % label)


def check_mask_modifier_slot(body_obj, mod_name):
    """Refuse preflight if ``mod_name`` already exists on ``body_obj`` with a non-MASK modifier type."""
    mod = body_obj.modifiers.get(mod_name)
    if mod is not None and mod.type != "MASK":
        raise ValueError("Modifier '%s' on '%s' is %s, not MASK" % (mod_name, body_obj.name, mod.type))


def first_topology_modifier(obj):
    """Return the first viewport-enabled modifier on ``obj`` that can alter vertex/face topology, or None."""
    for mod in getattr(obj, "modifiers", ()):
        if mod.show_viewport and mod.type not in _DEFORM_ONLY_MODIFIERS:
            return mod
    return None


def is_garment_skinned_to_armature(garment_obj, armature_obj):
    """True when ``garment_obj`` has an enabled ARMATURE modifier for ``armature_obj`` and nonzero deform weights."""
    if armature_obj is None or armature_obj.type != "ARMATURE":
        return False
    has_mod = any(
        m.type == "ARMATURE" and m.show_viewport and m.object == armature_obj and getattr(m, "use_vertex_groups", True)
        for m in garment_obj.modifiers
    )
    if not has_mod:
        return False
    deform_names = {b.name for b in armature_obj.data.bones if b.use_deform}
    if not deform_names:
        deform_names = {b.name for b in armature_obj.data.bones}
    deform_indices = {vg.index for vg in garment_obj.vertex_groups if vg.name in deform_names}
    if not deform_indices:
        return False
    for v in garment_obj.data.vertices:
        for g in v.groups:
            if g.group in deform_indices and g.weight > 1e-6:
                return True
    return False


def coords_fingerprint(coords):
    """Deterministic 16-hex SHA-256 fingerprint of float32-quantized ``(N, 3)`` coordinates."""
    import numpy as np

    arr = np.round(np.asarray(coords, dtype=np.float32), 5)
    arr = np.where(arr == 0.0, np.float32(0.0), arr)
    return hashlib.sha256(arr.tobytes()).hexdigest()[:16]


def read_key_block_coords(kb, n):
    import numpy as np

    buf = np.empty(n * 3, dtype=np.float32)
    kb.data.foreach_get("co", buf)
    return buf.reshape(n, 3).astype(np.float64)


def write_key_block_coords(kb, coords):
    import numpy as np

    arr = np.asarray(coords, dtype=np.float64)
    flat = arr.astype(np.float32).ravel()
    if not np.all(np.isfinite(arr)) or not np.all(np.isfinite(flat)):
        raise ValueError("Cannot write non-finite coordinates to shape key '%s'" % kb.name)
    kb.data.foreach_set("co", flat)


def read_mesh_rest_coords(garment_obj):
    import numpy as np

    mesh = garment_obj.data
    n = len(mesh.vertices)
    if n == 0:
        return np.zeros((0, 3), dtype=np.float64)
    buf = np.empty(n * 3, dtype=np.float32)
    mesh_buffers.read_positions(mesh, buf)
    return buf.reshape(n, 3).astype(np.float64)


def get_managed_refit_keys(garment_obj):
    """Return set of refit-managed shape key names recorded across avatars on ``garment_obj.data``."""
    raw = garment_obj.data.get(REFIT_KEYS_MAP_PROP)
    names = set()
    if raw:
        names.update(s for s in str(raw).split("\n") if s)
    tracked = garment_obj.data.get(REFIT_KEY_PROP)
    if tracked:
        names.add(str(tracked))
    return names


def is_refit_export_key_name(garment_obj, kb_name):
    """True if ``kb_name`` is a refit-managed export shape key (``Refit_*`` or tracked export key)."""
    if kb_name in get_managed_refit_keys(garment_obj):
        return True
    return kb_name.startswith("Refit_")


def find_active_refit_key(garment_obj, preferred_name=None):
    """Return an active ``Refit_*`` / tracked export shape key block on ``garment_obj``, or None."""
    keys = getattr(garment_obj.data, "shape_keys", None)
    if keys is None or len(keys.key_blocks) <= 1:
        return None
    basis = keys.key_blocks[0]
    candidates = []
    if preferred_name and preferred_name != basis.name:
        kb = keys.key_blocks.get(preferred_name)
        if kb is not None and kb != basis:
            candidates.append(kb)
    tracked = garment_obj.data.get(REFIT_KEY_PROP)
    if tracked and str(tracked) != basis.name:
        kb = keys.key_blocks.get(str(tracked))
        if kb is not None and kb != basis and kb not in candidates:
            candidates.append(kb)
    for kb in keys.key_blocks[1:]:
        if kb.name.startswith("Refit_") and kb not in candidates:
            candidates.append(kb)
    for kb in candidates:
        if float(kb.value) > 0.5:
            return kb
    return None


def effective_garment_local_coords(garment_obj, preferred_key=None):
    """Return the effective refitted local coordinates ``(N, 3)`` (accounting for active ``Refit_*`` key)."""
    n = len(garment_obj.data.vertices)
    if n == 0:
        return read_mesh_rest_coords(garment_obj)
    keys = getattr(garment_obj.data, "shape_keys", None)
    if keys is not None and len(keys.key_blocks) >= 2 and getattr(keys, "use_relative", True):
        kb = find_active_refit_key(garment_obj, preferred_name=preferred_key)
        if kb is not None:
            basis = keys.key_blocks[0]
            rel = kb.relative_key or basis
            b_co = read_key_block_coords(basis, n)
            k_co = read_key_block_coords(kb, n)
            r_co = b_co if rel == basis else read_key_block_coords(rel, n)
            return b_co + float(kb.value) * (k_co - r_co)
    return read_mesh_rest_coords(garment_obj)


def read_original_coords(garment_obj, *, check_fingerprint=False):
    """Read cached pre-refit local coordinates ``(N, 3)`` float64, or None if missing/stale."""
    import numpy as np

    mesh = garment_obj.data
    n = len(mesh.vertices)
    attr = mesh.attributes.get(ORIG_COORDS_ATTR)
    if attr is None or len(attr.data) != n or attr.data_type != "FLOAT_VECTOR":
        return None
    if check_fingerprint:
        stored_fp = mesh.get(ORIG_FP_PROP)
        if not stored_fp:
            return None
        cur_fp = coords_fingerprint(effective_garment_local_coords(garment_obj))
        if str(stored_fp) != cur_fp:
            return None
    buf = np.empty(n * 3, dtype=np.float32)
    attr.data.foreach_get("vector", buf)
    arr = buf.reshape(n, 3).astype(np.float64)
    if not np.all(np.isfinite(arr)):
        return None
    return arr


def write_original_coords(garment_obj, orig_co, *, refitted_co=None):
    """Write ``ORIG_COORDS_ATTR`` and optional coordinate fingerprint after a validated solve succeeds."""
    import numpy as np

    mesh = garment_obj.data
    n = len(mesh.vertices)
    if n == 0 or len(orig_co) != n:
        return
    flat = np.asarray(orig_co, dtype=np.float32).ravel()
    if not np.all(np.isfinite(flat)):
        raise ValueError("Cannot cache non-finite original garment coordinates")
    attr = mesh.attributes.get(ORIG_COORDS_ATTR)
    if attr is not None and (len(attr.data) != n or attr.data_type != "FLOAT_VECTOR" or attr.domain != "POINT"):
        mesh.attributes.remove(attr)
        attr = None
    if attr is None:
        attr = mesh.attributes.new(ORIG_COORDS_ATTR, "FLOAT_VECTOR", "POINT")
    attr.data.foreach_set("vector", flat)
    if refitted_co is not None:
        mesh[ORIG_FP_PROP] = coords_fingerprint(refitted_co)


def refresh_original_coords_fingerprint(garment_obj):
    """Refresh stored refit fingerprint after Angelo's own clipping/export edits so re-refit stays drift-free."""
    mesh = garment_obj.data
    if mesh.attributes.get(ORIG_COORDS_ATTR) is not None and ORIG_FP_PROP in mesh:
        mesh[ORIG_FP_PROP] = coords_fingerprint(effective_garment_local_coords(garment_obj))


def mark_refit_export_key(garment_obj, key_name):
    """Record or clear the active refit-managed export shape key while preserving multi-avatar key history."""
    if key_name:
        k = str(key_name)
        garment_obj.data[REFIT_KEY_PROP] = k
        known = get_managed_refit_keys(garment_obj)
        known.add(k)
        garment_obj.data[REFIT_KEYS_MAP_PROP] = "\n".join(sorted(known))
    elif REFIT_KEY_PROP in garment_obj.data:
        del garment_obj.data[REFIT_KEY_PROP]


def cache_original_coords(garment_obj):
    """Store pre-refit local coordinates once in ``ORIG_COORDS_ATTR`` if not yet cached."""
    mesh = garment_obj.data
    n = len(mesh.vertices)
    if n == 0:
        return
    attr = mesh.attributes.get(ORIG_COORDS_ATTR)
    if attr is not None and len(attr.data) == n and attr.data_type == "FLOAT_VECTOR" and attr.domain == "POINT":
        return
    keys = getattr(mesh, "shape_keys", None)
    if keys is not None and len(keys.key_blocks) >= 1:
        orig_co = read_key_block_coords(keys.key_blocks[0], n)
    else:
        orig_co = read_mesh_rest_coords(garment_obj)
    write_original_coords(garment_obj, orig_co)


def topo_order_shape_keys(key_blocks):
    """Order non-Basis shape keys so each key's ``relative_key`` precedes it (cycle-safe)."""
    basis = key_blocks[0]
    by_name = {kb.name: kb for kb in key_blocks[1:]}
    visited = set()
    visiting = set()
    ordered = []

    def _visit(kb):
        if kb.name in visited or kb.name in visiting or kb == basis:
            return
        visiting.add(kb.name)
        rel = kb.relative_key
        if rel is not None and rel != basis and rel.name in by_name:
            _visit(by_name[rel.name])
        visiting.discard(kb.name)
        visited.add(kb.name)
        ordered.append(kb)

    for kb in key_blocks[1:]:
        _visit(kb)
    return ordered


def resolve_export_coords(garment_obj, kname, original_key):
    """Return ``(orig_co, refitted_co)`` cleanly, staying idempotent across repeated exports and mode switches."""
    import numpy as np

    n = len(garment_obj.data.vertices)
    keys = getattr(garment_obj.data, "shape_keys", None)
    orig_cached = read_original_coords(garment_obj, check_fingerprint=False)
    basis_co = (
        read_key_block_coords(keys.key_blocks[0], n)
        if (keys is not None and len(keys.key_blocks) >= 1)
        else read_mesh_rest_coords(garment_obj)
    )

    refit_kb = find_active_refit_key(garment_obj, preferred_name=(None if original_key else kname))
    if refit_kb is None and keys is not None and len(keys.key_blocks) >= 2 and orig_cached is not None:
        if float(np.max(np.abs(basis_co - orig_cached))) < 1e-4:
            cand_names = ([] if original_key else [kname])
            tracked = garment_obj.data.get(REFIT_KEY_PROP)
            if tracked:
                cand_names.append(str(tracked))
            for cname in cand_names:
                kb = keys.key_blocks.get(cname)
                if kb is not None and kb != keys.key_blocks[0]:
                    refit_kb = kb
                    break

    if refit_kb is not None:
        basis = keys.key_blocks[0]
        rel = refit_kb.relative_key or basis
        r_co = basis_co if rel == basis else read_key_block_coords(rel, n)
        k_co = read_key_block_coords(refit_kb, n)
        refitted_co = basis_co + (k_co - r_co)
    else:
        refitted_co = basis_co.copy()

    if orig_cached is not None:
        orig_co = orig_cached
    elif keys is not None and "Original_Fit" in keys.key_blocks and keys.key_blocks["Original_Fit"] != keys.key_blocks[0]:
        orig_co = read_key_block_coords(keys.key_blocks["Original_Fit"], n)
    else:
        orig_co = basis_co.copy()
    return orig_co, refitted_co


def add_rest_delta_to_garment(garment_obj, delta_local):
    """Apply rest-space displacement cleanly, preserving Basis when an active ``Refit_*`` key is live."""
    import numpy as np

    n = len(garment_obj.data.vertices)
    if len(delta_local) != n or n == 0:
        return
    if not np.all(np.isfinite(delta_local)):
        raise ValueError("Non-finite rest-space clipping correction")

    stored_fp = garment_obj.data.get(ORIG_FP_PROP)
    fp_was_valid = bool(stored_fp) and (str(stored_fp) == coords_fingerprint(effective_garment_local_coords(garment_obj)))

    active_refit = find_active_refit_key(garment_obj)
    if active_refit is not None:
        scale = 1.0 / max(float(active_refit.value), 0.5)
        write_key_block_coords(active_refit, read_key_block_coords(active_refit, n) + delta_local * scale)
        garment_obj.data.update()
        if fp_was_valid:
            garment_obj.data[ORIG_FP_PROP] = coords_fingerprint(effective_garment_local_coords(garment_obj))
        return

    keys = getattr(garment_obj.data, "shape_keys", None)
    if keys is not None and len(keys.key_blocks) >= 1:
        for kb in keys.key_blocks:
            if kb.name == "Original_Fit":
                continue
            write_key_block_coords(kb, read_key_block_coords(kb, n) + delta_local)
    co = np.empty(n * 3, dtype=np.float32)
    mesh_buffers.read_positions(garment_obj.data, co)
    flat = (co.reshape(n, 3).astype(np.float64) + delta_local).astype(np.float32).ravel()
    if not np.all(np.isfinite(flat)):
        raise ValueError("Non-finite garment coordinates after rest-space clipping correction")
    mesh_buffers.write_positions(garment_obj.data, flat)
    garment_obj.data.update()
    if fp_was_valid:
        garment_obj.data[ORIG_FP_PROP] = coords_fingerprint(effective_garment_local_coords(garment_obj))
