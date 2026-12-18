# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fast ``foreach_get`` mesh extraction, shape-key-evaluated rest body reading, and candidate scoring.

Eliminates per-vertex Python RNA loops (15-20x faster on 150k meshes), ensures clothing autofit fits
against active body morph shape keys (not undeformed ``Basis``), reads unapplied ``SOLIDIFY`` thickness,
and scores body vs garment candidates so rigged garments or long coats are not mistaken for the body.
"""

from .cloth_refit_state import read_key_block_coords, topo_order_shape_keys
from . import mesh_buffers


def find_body_armature(body_obj):
    """Auto-detect target armature from ``body_obj``'s ARMATURE modifier or parent."""
    arm_mod = next((m for m in body_obj.modifiers if m.type == "ARMATURE" and m.object is not None), None)
    if arm_mod is not None:
        return arm_mod.object
    if body_obj.parent is not None and body_obj.parent.type == "ARMATURE":
        return body_obj.parent
    return None


def mesh_world_arrays_fast(obj, *, local_override=None):
    """Extract world ``(verts_Nx3_f64, edges_Ex2_i32, tris_Tx3_i32)`` via bulk ``foreach_get``."""
    import numpy as np

    mesh = obj.data
    n = len(mesh.vertices)
    if n == 0:
        return (
            np.zeros((0, 3), dtype=np.float64),
            np.zeros((0, 2), dtype=np.int32),
            np.zeros((0, 3), dtype=np.int32),
        )
    mw = obj.matrix_world
    mw_arr = np.array(mw, dtype=np.float64)
    if local_override is not None and len(local_override) == n:
        local = np.asarray(local_override, dtype=np.float64)
    else:
        buf = np.empty(n * 3, dtype=np.float32)
        mesh_buffers.read_positions(mesh, buf)
        local = buf.reshape(n, 3).astype(np.float64)
    verts = local @ mw_arr[:3, :3].T + mw_arr[:3, 3]

    n_e = len(mesh.edges)
    if n_e:
        ebuf = np.empty(n_e * 2, dtype=np.int32)
        mesh.edges.foreach_get("vertices", ebuf)
        edges = ebuf.reshape(n_e, 2)
    else:
        edges = np.zeros((0, 2), dtype=np.int32)

    n_p = len(mesh.polygons)
    if n_p == 0:
        tris = np.zeros((0, 3), dtype=np.int32)
    else:
        lt = np.empty(n_p, dtype=np.int32)
        ls = np.empty(n_p, dtype=np.int32)
        mesh.polygons.foreach_get("loop_total", lt)
        mesh.polygons.foreach_get("loop_start", ls)
        if int(lt.max()) <= 4:
            # Topology-deterministic quad/tri split (invariant to current vertex deformation during re-refit).
            lv = np.empty(len(mesh.loops), dtype=np.int32)
            mesh.loops.foreach_get("vertex_index", lv)
            chunks = []
            m3 = lt == 3
            if np.any(m3):
                s3 = ls[m3]
                chunks.append(np.column_stack((lv[s3], lv[s3 + 1], lv[s3 + 2])))
            m4 = lt == 4
            if np.any(m4):
                s4 = ls[m4]
                chunks.append(np.column_stack((lv[s4], lv[s4 + 1], lv[s4 + 2])))
                chunks.append(np.column_stack((lv[s4], lv[s4 + 2], lv[s4 + 3])))
            tris = np.vstack(chunks).astype(np.int32, copy=False) if chunks else np.zeros((0, 3), dtype=np.int32)
        else:
            mesh.calc_loop_triangles()
            n_t = len(mesh.loop_triangles)
            if n_t:
                tbuf = np.empty(n_t * 3, dtype=np.int32)
                mesh.loop_triangles.foreach_get("vertices", tbuf)
                tris = tbuf.reshape(n_t, 3)
            else:
                tris = np.zeros((0, 3), dtype=np.int32)
        if len(tris) and float(mw.to_3x3().determinant()) < 0.0:
            tris = tris[:, ::-1].copy()
    return verts, edges, tris


def _vg_weight_array(obj, group_name, n_verts):
    import numpy as np

    out = np.zeros(n_verts, dtype=np.float64)
    if not group_name or n_verts == 0:
        return out
    vg = obj.vertex_groups.get(group_name)
    if vg is None:
        return out
    vgi = vg.index
    for v in obj.data.vertices:
        for g in v.groups:
            if g.group == vgi:
                out[v.index] = float(g.weight)
                break
    return out


def eval_shape_key_rest_local(mesh_obj):
    """Evaluate active relative shape keys on ``mesh_obj`` in rest local space (preserving vertex indices).

    Returns ``(coords_Nx3_f64, used_shape_keys_bool)``. Ignores Armature pose deformation so rest-pose
    fitting and weight transfer match the morphed body surface without shifting into animated pose space.
    """
    import numpy as np

    mesh = mesh_obj.data
    n = len(mesh.vertices)
    if n == 0:
        return np.zeros((0, 3), dtype=np.float64), False
    keys = getattr(mesh, "shape_keys", None)
    if keys is None or len(keys.key_blocks) <= 1 or not getattr(keys, "use_relative", True):
        buf = np.empty(n * 3, dtype=np.float32)
        mesh_buffers.read_positions(mesh, buf)
        return buf.reshape(n, 3).astype(np.float64), False

    basis = keys.key_blocks[0]
    basis_co = read_key_block_coords(basis, n)
    active_blocks = [
        kb for kb in topo_order_shape_keys(keys.key_blocks)
        if (not getattr(kb, "mute", False)) and abs(float(kb.value)) > 1e-6
    ]
    if not active_blocks:
        return basis_co, False

    mixed = basis_co.copy()
    block_cache = {basis.name: basis_co}
    for kb in active_blocks:
        rel = kb.relative_key if (kb.relative_key is not None and kb.relative_key != kb) else basis
        if rel.name not in block_cache:
            block_cache[rel.name] = read_key_block_coords(rel, n)
        if kb.name not in block_cache:
            block_cache[kb.name] = read_key_block_coords(kb, n)
        delta = block_cache[kb.name] - block_cache[rel.name]
        w = float(kb.value)
        vg_name = getattr(kb, "vertex_group", "") or ""
        if vg_name:
            vw = _vg_weight_array(mesh_obj, vg_name, n)
            mixed += delta * (w * vw)[:, None]
        else:
            mixed += delta * w
    return mixed, True


def eval_body_rest_world(body_obj):
    """Return ``(verts, edges, tris, body_source)`` for ``body_obj`` with active body morph shape keys applied."""
    local_co, used_sk = eval_shape_key_rest_local(body_obj)
    verts, edges, tris = mesh_world_arrays_fast(body_obj, local_override=local_co)
    return verts, edges, tris, ("shape_keys_evaluated" if used_sk else "base_mesh")


def garment_solidify_inward_m(garment_obj):
    """Return total inward thickness (world meters) added by viewport-enabled SOLIDIFY modifiers."""
    if garment_obj is None:
        return 0.0
    mods = getattr(garment_obj, "modifiers", ())
    inward = 0.0
    mw = getattr(garment_obj, "matrix_world", None)
    if mw is not None:
        sx = float(mw.col[0].xyz.length) if hasattr(mw, "col") else 1.0
        sy = float(mw.col[1].xyz.length) if hasattr(mw, "col") else 1.0
        sz = float(mw.col[2].xyz.length) if hasattr(mw, "col") else 1.0
        avg_scale = max((sx + sy + sz) / 3.0, 1e-4)
    else:
        avg_scale = 1.0
    for mod in mods:
        if getattr(mod, "type", "") != "SOLIDIFY" or not getattr(mod, "show_viewport", True):
            continue
        thick = float(getattr(mod, "thickness", 0.0)) * avg_scale
        offset = float(getattr(mod, "offset", -1.0))
        # Blender Solidify: offset=-1 extrudes fully inward (against normal); offset=+1 fully outward.
        if thick > 0.0:
            in_frac = max(0.0, min(1.0, (1.0 - offset) * 0.5))
            inward += thick * in_frac
        elif thick < 0.0:
            out_frac = max(0.0, min(1.0, (1.0 + offset) * 0.5))
            inward += (-thick) * out_frac
    return min(inward, 0.030)


def score_body_candidate(obj):
    """Score a mesh object as a humanoid avatar body candidate (higher = more likely the avatar body).

    Prevents a rigged floor-length dress, coat, or cape from being misidentified as the target body
    when multiple rigged meshes are selected together.
    """
    score = 0.0
    arm = find_body_armature(obj)
    mesh = getattr(obj, "data", None)
    n_verts = len(mesh.vertices) if (mesh is not None and hasattr(mesh, "vertices")) else 0
    dims = getattr(obj, "dimensions", (0.0, 0.0, 0.0))
    height = float(dims[2]) if len(dims) >= 3 else 0.0

    if arm is not None:
        score += 30.0
        deform_names = {b.name for b in arm.data.bones if b.use_deform} if getattr(arm, "data", None) else set()
        vgs = getattr(obj, "vertex_groups", ())
        matched = sum(1 for vg in vgs if vg.name in deform_names)
        if deform_names:
            score += 25.0 * min(1.0, matched / max(1.0, min(len(deform_names), 24.0)))

    # A full body typically spans >= 1.0 m (or is taller relative to garments) and has rich vertex density.
    score += min(15.0, height * 8.0)
    score += min(10.0, (n_verts ** 0.5) * 0.08)

    # Gentle semantic tie-breaker (never overrides strong rig/coverage evidence).
    low = str(getattr(obj, "name", "")).lower()
    if any(tok in low for tok in ("body", "avatar", "base_mesh", "character", "skin", "human")):
        score += 8.0
    if any(tok in low for tok in ("shirt", "jacket", "coat", "dress", "skirt", "pants", "trouser", "shorts", "hoodie", "tee", "top", "shoe", "boot", "glove", "hat", "cape")):
        score -= 10.0
    return score


def scene_unit_scale(scene=None):
    """Return Blender scene unit scale_length (meters per Blender unit), defaulting to 1.0."""
    if scene is None:
        return 1.0
    us = getattr(scene, "unit_settings", None)
    val = float(getattr(us, "scale_length", 1.0)) if us is not None else 1.0
    return val if val > 1e-6 else 1.0
