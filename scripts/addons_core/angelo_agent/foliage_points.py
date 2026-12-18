# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Direct point-cloud operations on a Foliage/Scatter system: Single-stamp, Fill, Select/Edit, Reapply.

Fixed-count edits write in-place via ``foreach_set`` (preserving shape keys, drivers, and custom attributes).
Count-changing edits run ``scatter_paint.check()`` first and keep shape-key vertex counts synchronized.
"""

import math

import bpy
import numpy as np

from . import foliage_spec, mesh_buffers, scatter_nodes, scatter_paint, scatter_spec, scatter_system, scatter_wind
from .ui_text import n_

_SELECTED = {}   # Transient per-system painted point selection (cleared on undo/redo/load).
SINGULAR_SYSTEM = n_("{system} has a zero-scale transform; apply or reset scale before editing foliage")
MISSING_MASK = n_("Surface {surface} has no float attribute or vertex group named {mask}")


def clear_all_selections(_dummy=None):
    _SELECTED.clear()


def selected_indices(system):
    """Sorted numpy int64 array of currently selected painted point indices on ``system``."""
    if system is None or system.data is None:
        return np.zeros(0, dtype=np.int64)
    count = len(system.data.vertices)
    raw = _SELECTED.get(system.session_uid)
    if not raw or not count:
        return np.zeros(0, dtype=np.int64)
    valid = sorted(i for i in raw if 0 <= i < count)
    if len(valid) != len(raw):
        _SELECTED[system.session_uid] = set(valid)
    return np.asarray(valid, dtype=np.int64)


def set_selected_indices(system, indices, mode="REPLACE"):
    """Update painted point selection on ``system`` (``REPLACE``, ``ADD``, ``SUBTRACT``, ``TOGGLE``, ``CLEAR``)."""
    if system is None or system.data is None:
        return np.zeros(0, dtype=np.int64)
    count = len(system.data.vertices)
    cur = set(_SELECTED.get(system.session_uid, ()))
    incoming = {int(i) for i in indices if 0 <= int(i) < count}
    if mode == "CLEAR":
        cur.clear()
    elif mode == "REPLACE":
        cur = incoming
    elif mode == "ADD":
        cur |= incoming
    elif mode == "SUBTRACT":
        cur -= incoming
    elif mode == "TOGGLE":
        cur ^= incoming
    _SELECTED[system.session_uid] = cur
    return selected_indices(system)


def _system_transforms(system):
    """Return ``(world, to_local, normal_to_local, unit)``; refuses singular transforms."""
    world = np.array(system.matrix_world, dtype=np.float64)
    det = float(np.linalg.det(world[:3, :3]))
    if abs(det) <= 1e-30:
        raise scatter_spec.refusal(SINGULAR_SYSTEM, code="UNSUPPORTED", system=system.name)
    return world, np.linalg.inv(world), world[:3, :3].T, abs(det) ** (1.0 / 3.0)


def read_point_cloud(mesh):
    """Read all painted point positions and attributes from ``mesh`` into NumPy arrays."""
    n = len(mesh.vertices)
    pos = np.zeros((n, 3), dtype=np.float32)
    layer = np.zeros(n, dtype=np.int32)
    asset = np.zeros(n, dtype=np.int32)
    rot = np.zeros((n, 4), dtype=np.float32)
    rot[:, 0] = 1.0
    scale = np.ones(n, dtype=np.float32)
    pid = np.arange(n, dtype=np.int32)
    if not n:
        return pos, layer, asset, rot, scale, pid
    flat_p = np.zeros(n * 3, dtype=np.float32)
    mesh_buffers.read_positions(mesh, flat_p)
    pos = flat_p.reshape(n, 3)
    attrs = mesh.attributes
    for name, target in ((scatter_nodes.LAYER_ATTRIBUTE, layer), (scatter_nodes.ASSET_ATTRIBUTE, asset),
                         (scatter_nodes.SCALE_ATTRIBUTE, scale), ("id", pid)):
        if name in attrs:
            attrs[name].data.foreach_get("value", target)
    if scatter_nodes.ROTATION_ATTRIBUTE in attrs:
        flat_r = np.zeros(n * 4, dtype=np.float32)
        attrs[scatter_nodes.ROTATION_ATTRIBUTE].data.foreach_get("value", flat_r)
        rot = flat_r.reshape(n, 4)
    return pos, layer, asset, rot, scale, pid


def _ensure_attr(mesh, name, data_type):
    attr = mesh.attributes.get(name)
    if attr is None or attr.domain != "POINT" or attr.data_type != data_type:
        if attr is not None:
            mesh.attributes.remove(attr)
        attr = mesh.attributes.new(name=name, type=data_type, domain="POINT")
    return attr


def _sync_shape_keys(mesh, pos_flat):
    key = getattr(mesh, "shape_keys", None)
    if key is None:
        return
    n = len(mesh.vertices)
    for block in key.key_blocks:
        if len(block.data) == n:
            block.data.foreach_set("co", pos_flat)


def write_in_place(mesh, pos=None, rot=None, scale=None):
    """Mutate existing painted point coordinates/attributes in-place without clearing mesh geometry."""
    if len(mesh.vertices) == 0:
        return
    if pos is not None:
        flat_p = np.asarray(pos, dtype=np.float32).reshape(-1)
        mesh_buffers.write_positions(mesh, flat_p)
        _sync_shape_keys(mesh, flat_p)
    if rot is not None:
        _ensure_attr(mesh, scatter_nodes.ROTATION_ATTRIBUTE, "QUATERNION").data.foreach_set(
            "value", np.asarray(rot, dtype=np.float32).reshape(-1))
    if scale is not None:
        _ensure_attr(mesh, scatter_nodes.SCALE_ATTRIBUTE, "FLOAT").data.foreach_set(
            "value", np.asarray(scale, dtype=np.float32))
    mesh.update()


def _set_attrs(mesh, pairs):
    for name, dtype, vals in pairs:
        _ensure_attr(mesh, name, dtype).data.foreach_set("value", vals)


def write_point_cloud(mesh, pos, layer, asset, rot, scale, pid):
    """Rewrite a point-only scatter mesh from NumPy arrays (used only when point count changes)."""
    n = int(len(pos))
    int_pairs = ((scatter_nodes.LAYER_ATTRIBUTE, "INT", np.asarray(layer, dtype=np.int32)),
                 (scatter_nodes.ASSET_ATTRIBUTE, "INT", np.asarray(asset, dtype=np.int32)),
                 ("id", "INT", np.asarray(pid, dtype=np.int32)))
    if n == len(mesh.vertices) and n > 0:
        write_in_place(mesh, pos=pos, rot=rot, scale=scale)
        _set_attrs(mesh, int_pairs)
        mesh.update()
        return
    if getattr(mesh, "shape_keys", None) is not None:
        for obj in bpy.data.objects:
            if obj.data == mesh:
                for b_name in reversed([b.name for b in mesh.shape_keys.key_blocks]):
                    blk = mesh.shape_keys.key_blocks.get(b_name) if mesh.shape_keys else None
                    if blk is not None:
                        obj.shape_key_remove(blk)
                break
    mesh.clear_geometry()
    if n > 0:
        mesh.vertices.add(n)
        mesh_buffers.write_positions(mesh, np.asarray(pos, dtype=np.float32).reshape(-1))
        _set_attrs(mesh, int_pairs + (
            (scatter_nodes.ROTATION_ATTRIBUTE, "QUATERNION", np.asarray(rot, dtype=np.float32).reshape(-1)),
            (scatter_nodes.SCALE_ATTRIBUTE, "FLOAT", np.asarray(scale, dtype=np.float32))))
    mesh.update()


def painted_world_positions(system):
    """Return ``(world_positions [N, 3], layer_indices [N])`` reading only ``co`` and ``angelo_layer``."""
    mesh = system.data
    n = len(mesh.vertices)
    layer = np.zeros(n, dtype=np.int32)
    if not n:
        return np.zeros((0, 3), dtype=np.float64), layer
    flat_p = np.zeros(n * 3, dtype=np.float32)
    mesh_buffers.read_positions(mesh, flat_p)
    attr = mesh.attributes.get(scatter_nodes.LAYER_ATTRIBUTE)
    if attr is not None and attr.domain == "POINT" and attr.data_type == "INT":
        attr.data.foreach_get("value", layer)
    world = np.array(system.matrix_world, dtype=np.float64)
    return (np.c_[flat_p.reshape(n, 3).astype(np.float64), np.ones(n)] @ world.T)[:, :3], layer


def selected_world_positions(system):
    """Fast O(K) world positions for only the selected painted vertices (for 60 FPS overlay draw)."""
    sel = selected_indices(system)
    if not len(sel):
        return np.zeros((0, 3), dtype=np.float32)
    verts = system.data.vertices
    n = len(verts)
    valid = sel[sel < n]
    if not len(valid):
        return np.zeros((0, 3), dtype=np.float32)
    world = np.array(system.matrix_world, dtype=np.float64)
    if len(valid) <= 512:
        pts = np.array([tuple(verts[int(i)].co) for i in valid], dtype=np.float64)
    else:
        flat_p = np.zeros(n * 3, dtype=np.float32)
        mesh_buffers.read_positions(system.data, flat_p)
        pts = flat_p.reshape(n, 3)[valid].astype(np.float64)
    return ((np.c_[pts, np.ones(len(pts))] @ world.T)[:, :3]).astype(np.float32)


def snapshot_selected(system):
    """Capture pre-transform ``(indices, pos, rot, scale)`` for atomic G/R/S cancel & drift-free dragging."""
    sel = selected_indices(system)
    if not len(sel):
        return None
    pos, _lay, _ass, rot, scl, _pid = read_point_cloud(system.data)
    return {"indices": sel.copy(), "pos": pos[sel].copy(), "rot": rot[sel].copy(), "scale": scl[sel].copy()}


def apply_snapshot_transform(system, snap, delta_world=(0.0, 0.0, 0.0), total_yaw=0.0, total_scale=1.0):
    """Apply total transform from ``snap`` in-place (zero drift, exact scale, normalized quaternions)."""
    if snap is None or not len(snap["indices"]):
        return 0
    scatter_paint.check(system)
    world, _to_local, _nrm, _unit = _system_transforms(system)
    sel = snap["indices"]
    pos, _lay, _ass, rot, scl, _pid = read_point_cloud(system.data)
    if len(pos) <= int(sel.max()):
        return 0
    new_pos = snap["pos"].copy()
    if any(abs(float(v)) > 1e-9 for v in delta_world):
        new_pos += (np.linalg.inv(world[:3, :3]) @ np.asarray(delta_world, dtype=np.float64)).astype(np.float32)
    pos[sel] = new_pos
    new_rot = snap["rot"].astype(np.float64)
    if abs(float(total_yaw)) > 1e-9:
        half = float(total_yaw) * 0.5
        qy = np.zeros((len(sel), 4), dtype=np.float64)
        qy[:, 0], qy[:, 3] = math.cos(half), math.sin(half)
        new_rot = foliage_spec.quat_mul_np(new_rot, qy)
        new_rot /= np.maximum(np.linalg.norm(new_rot, axis=1, keepdims=True), 1e-12)
    rot[sel] = new_rot.astype(np.float32)
    scl[sel] = np.clip(snap["scale"].astype(np.float64) * max(1e-4, float(total_scale)), 0.01, 100.0).astype(np.float32)
    write_in_place(system.data, pos=pos, rot=rot, scale=scl)
    system.update_tag()
    return int(len(sel))


def restore_snapshot(system, snap):
    """Restore ``snap`` in-place when user cancels G/R/S with ESC/RMB."""
    if snap is None or not len(snap["indices"]):
        return 0
    sel = snap["indices"]
    pos, _lay, _ass, rot, scl, _pid = read_point_cloud(system.data)
    if len(pos) <= int(sel.max()):
        return 0
    pos[sel], rot[sel], scl[sel] = snap["pos"], snap["rot"], snap["scale"]
    write_in_place(system.data, pos=pos, rot=rot, scale=scl)
    system.update_tag()
    return int(len(sel))


def place_single(system, layer_idx, world_pos, world_normal, scale=1.0, yaw_rad=0.0, tilt_x=0.0, tilt_y=0.0,
                 z_offset=0.0, align=0.0, asset_idx=0, seed=0):
    """Stamp one exact hero instance in system-local space (align + local Z-offset) and return its index."""
    scatter_paint.check(system)
    _world, to_local, nrm_to_local, unit = _system_transforms(system)
    wp = np.asarray(world_pos, dtype=np.float64).reshape(1, 3)
    wn = np.asarray(world_normal, dtype=np.float64).reshape(1, 3)
    wn /= np.maximum(np.linalg.norm(wn, axis=1, keepdims=True), 1e-12)
    lp = (np.c_[wp, np.ones(1)] @ to_local.T)[:, :3]
    ln = wn @ nrm_to_local.T
    ln /= np.maximum(np.linalg.norm(ln, axis=1, keepdims=True), 1e-12)
    lp = foliage_spec.apply_z_offset(lp, ln, float(z_offset) / max(unit, 1e-9), align=align)[0]
    q = foliage_spec.make_instance_rotations(ln, align, [yaw_rad], [tilt_x], [tilt_y])[0]
    pos, lay, ass, rot, scl, pid = read_point_cloud(system.data)
    new_id = int((int(seed) * 1103515245 + len(pos) * 2654435761 + 12345) & 0x7FFFFFFF)
    pos = np.vstack([pos, lp.astype(np.float32).reshape(1, 3)]) if len(pos) else lp.astype(np.float32).reshape(1, 3)
    lay = np.append(lay, np.int32(layer_idx))
    ass = np.append(ass, np.int32(max(0, int(asset_idx))))
    rot = np.vstack([rot, q.astype(np.float32).reshape(1, 4)]) if len(rot) else q.astype(np.float32).reshape(1, 4)
    scl = np.append(scl, np.float32(min(100.0, max(0.01, float(scale)))))
    pid = np.append(pid, np.int32(new_id))
    write_point_cloud(system.data, pos, lay, ass, rot, scl, pid)
    system.update_tag()
    return len(pos) - 1


def surface_mask_names(surface):
    """Return sorted float point attribute and vertex group names available on ``surface``."""
    if surface is None or surface.type != "MESH" or surface.data is None:
        return []
    names = {a.name for a in surface.data.attributes
             if a.domain == "POINT" and a.data_type == "FLOAT" and not a.name.startswith(".")}
    if getattr(surface, "vertex_groups", None):
        names.update(vg.name for vg in surface.vertex_groups)
    return sorted(names)


def _read_surface_mask(surface, mesh, mask_attr, n_verts):
    """Read float point attribute or vertex group ``mask_attr`` on ``mesh``; raises if requested but absent."""
    if not mask_attr:
        return None
    if mask_attr in mesh.attributes:
        attr = mesh.attributes[mask_attr]
        if attr.domain == "POINT" and attr.data_type == "FLOAT":
            mv = np.zeros(n_verts, dtype=np.float64)
            attr.data.foreach_get("value", mv)
            return np.clip(np.nan_to_num(mv, nan=0.0, posinf=1.0, neginf=0.0), 0.0, 1.0)
    vg = surface.vertex_groups.get(mask_attr) if getattr(surface, "vertex_groups", None) else None
    if vg is not None:
        mv = np.zeros(n_verts, dtype=np.float64)
        idx = vg.index
        for vi, v in enumerate(mesh.vertices):
            for g in v.groups:
                if g.group == idx:
                    mv[vi] = g.weight
                    break
        return np.clip(np.nan_to_num(mv, nan=0.0, posinf=1.0, neginf=0.0), 0.0, 1.0)
    raise scatter_spec.refusal(MISSING_MASK, code="VALIDATION", surface=surface.name, mask=mask_attr)


def _configure_fill_stroke(system, stroke, keep_apart, spacing_pct):
    if not keep_apart:
        scatter_paint._core().end(system.data)
        scatter_paint._core().begin(system.data, [0.0] * len(stroke.radii))
    elif abs(float(spacing_pct) - 100.0) > 1e-3:
        factor = max(0.0, float(spacing_pct) / 100.0)
        scatter_paint._core().end(system.data)
        scatter_paint._core().begin(system.data, [r * factor for r in stroke.radii])


def fill_surface(context, system, surface, palette, density_override=None, mask_attr="", seed=0, max_samples=50000,
                 keep_apart=True, spacing_pct=100.0, strength=1.0):
    """Fill ``surface`` with checked palette species honoring mask interpolation, negative scale, slope/height & Z-offset."""
    scatter_paint.check(system)
    _world, to_local, nrm_to_local, unit = _system_transforms(system)
    shares = foliage_spec.mix_shares(palette)
    empty = {"placed": 0, "per_layer": {}, "capped": False, "requested_samples": 0}
    if not shares or surface is None or surface.type != "MESH":
        return empty
    eval_obj = surface.evaluated_get(context.evaluated_depsgraph_get())
    try:
        mesh = eval_obj.to_mesh()
    except RuntimeError:
        return empty
    if mesh is None:
        return empty
    try:
        mesh.calc_loop_triangles()
        tris = mesh.loop_triangles
        if not len(tris):
            return empty
        n_verts = len(mesh.vertices)
        verts = np.zeros(n_verts * 3, dtype=np.float32)
        mesh_buffers.read_positions(mesh, verts)
        mat = np.array(eval_obj.matrix_world, dtype=np.float64)
        w_verts = (np.c_[verts.reshape(n_verts, 3).astype(np.float64), np.ones(n_verts)] @ mat.T)[:, :3]
        tri_idx = np.zeros(len(tris) * 3, dtype=np.int32)
        tris.foreach_get("vertices", tri_idx)
        tri_idx = tri_idx.reshape(-1, 3)
        v0, v1, v2 = w_verts[tri_idx[:, 0]], w_verts[tri_idx[:, 1]], w_verts[tri_idx[:, 2]]
        cross = np.cross(v1 - v0, v2 - v0)
        areas = 0.5 * np.linalg.norm(cross, axis=1)
        normals_tri = cross / np.maximum(2.0 * areas[:, None], 1e-12)
        if np.linalg.det(mat[:3, :3]) < 0.0:
            normals_tri = -normals_tri
        vert_mask = _read_surface_mask(surface, mesh, mask_attr, n_verts)
        tri_mask = vert_mask[tri_idx].mean(axis=1) if vert_mask is not None else np.ones(len(tris), dtype=np.float64)
        eff_areas = np.nan_to_num(areas * tri_mask, nan=0.0, posinf=0.0, neginf=0.0)
        total_area = float(eff_areas.sum())
    finally:
        eval_obj.to_mesh_clear()
    if total_area <= 1e-9:
        return empty
    rng = np.random.default_rng(int(seed))
    use_override = density_override is not None and float(density_override) > 0.0
    alloc, capped, requested = foliage_spec.species_sample_counts(
        palette, shares, total_area / max(unit * unit, 1e-9), density_override, use_override, rng, max_total=max_samples)
    total_samples = sum(c for _, c in alloc)
    if total_samples <= 0:
        return {"placed": 0, "per_layer": {}, "capped": capped, "requested_samples": requested}
    picked = rng.choice(len(eff_areas), size=total_samples, p=eff_areas / total_area)
    r1, r2 = np.sqrt(rng.random(total_samples)), rng.random(total_samples)
    b0, b1, b2 = 1.0 - r1, r1 * (1.0 - r2), r1 * r2
    w_pos = b0[:, None] * v0[picked] + b1[:, None] * v1[picked] + b2[:, None] * v2[picked]
    w_nrm = normals_tri[picked]
    mask_keep = (rng.random(total_samples) <= (
        b0 * vert_mask[tri_idx[picked, 0]] + b1 * vert_mask[tri_idx[picked, 1]] + b2 * vert_mask[tri_idx[picked, 2]]
    )) if vert_mask is not None else np.ones(total_samples, dtype=bool)
    placed_total, per_layer, offset = 0, {}, 0
    with scatter_paint.Stroke(system, shares[0][0], int(seed)) as stroke:
        _configure_fill_stroke(system, stroke, keep_apart, spacing_pct)
        for layer_idx, count in alloc:
            sp = palette[layer_idx]
            sl_p, sl_n, sl_m = w_pos[offset:offset + count], w_nrm[offset:offset + count], mask_keep[offset:offset + count]
            offset += count
            local = (np.c_[sl_p, np.ones(len(sl_p))] @ to_local.T)[:, :3]
            turned = sl_n @ nrm_to_local.T
            turned /= np.maximum(np.linalg.norm(turned, axis=1, keepdims=True), 1e-12)
            slope_deg = np.degrees(np.arccos(np.clip(turned[:, 2], -1.0, 1.0)))
            keep = sl_m & (slope_deg >= sp["slope_min"]) & (slope_deg <= sp["slope_max"])
            if sp["use_height"]:
                keep &= (local[:, 2] >= sp["height_min"]) & (local[:, 2] <= sp["height_max"])
            if not keep.any():
                continue
            final_local = foliage_spec.apply_z_offset(
                local[keep], turned[keep], float(sp["z_offset"]) / max(unit, 1e-9), align=sp["align"])
            samples = np.c_[final_local, turned[keep], np.ones(int(keep.sum()), dtype=np.float64)].astype(np.float32)
            w_assets = scatter_paint.normalized_weights(stroke.layers[layer_idx]["assets"])
            inst_cfg = {"scale_min": float(sp["scale_min"]), "scale_max": float(sp["scale_max"]),
                        "align": float(sp["align"]), "yaw": 2.0 * math.pi if sp["yaw"] else 0.0,
                        "tilt": math.radians(float(sp["tilt"]))}
            n_placed = scatter_paint._core().paint(
                system.data, samples.ravel().tolist(), layer_idx, float(strength), w_assets,
                seed=stroke._dab_seed(), **inst_cfg)
            placed_total += n_placed
            per_layer[sp["name"]] = per_layer.get(sp["name"], 0) + n_placed
    system.update_tag()
    return {"placed": placed_total, "per_layer": per_layer, "capped": capped, "requested_samples": requested}


def delete_selected_points(system):
    """Delete currently selected painted points on ``system``; returns number deleted."""
    scatter_paint.check(system)
    sel = selected_indices(system)
    if not len(sel):
        return 0
    pos, lay, ass, rot, scl, pid = read_point_cloud(system.data)
    keep = np.ones(len(pos), dtype=bool)
    keep[sel] = False
    write_point_cloud(system.data, pos[keep], lay[keep], ass[keep], rot[keep], scl[keep], pid[keep])
    set_selected_indices(system, (), mode="CLEAR")
    system.update_tag()
    return int(len(sel))


def transform_selected_points(system, delta_world=(0.0, 0.0, 0.0), delta_yaw=0.0, scale_factor=1.0):
    """Move, rotate (local Z yaw), or scale selected painted points in-place."""
    return apply_snapshot_transform(system, snapshot_selected(system), delta_world=delta_world,
                                    total_yaw=delta_yaw, total_scale=scale_factor)


def _cast_local_surface(context, system, origins, dirs, depths=None, view=None, surface_filter="ALL_VISIBLE"):
    depsgraph = context.evaluated_depsgraph_get()
    excluded = {obj for obj in depsgraph.view_layer.objects
                if scatter_system.modifier(obj) is not None or scatter_wind.modifier(obj) is not None}
    if surface_filter == "ACTIVE_ONLY":
        surface = scatter_system.get_input(system, "Surface")
        excluded.update(obj for obj in depsgraph.view_layer.objects if obj != surface)
    hits, nrms, found = scatter_paint._core().cast(
        depsgraph, origins.ravel().tolist(), dirs.ravel().tolist(), list(excluded), view,
        None if depths is None else depths.ravel().tolist())
    hits = np.asarray(hits, dtype=np.float64).reshape(-1, 3)
    nrms = np.asarray(nrms, dtype=np.float64).reshape(-1, 3)
    facing = np.einsum("ij,ij->i", nrms, dirs) > 0.0  # i18n: numpy einsum subscript
    nrms[facing] *= -1.0
    return hits, nrms, np.asarray(found, dtype=bool)


def snap_selected_to_surface(context, system, palette, view=None, surface_filter="ALL_VISIBLE"):
    """Snap selected painted points back onto the nearest visible surface below/around them."""
    scatter_paint.check(system)
    world, to_local, nrm_to_local, unit = _system_transforms(system)
    sel = selected_indices(system)
    if not len(sel):
        return 0
    pos, lay, _ass, _rot, _scl, _pid = read_point_cloud(system.data)
    w_sel = (np.c_[pos[sel].astype(np.float64), np.ones(len(sel))] @ world.T)[:, :3]
    dirs = np.tile(np.array((0.0, 0.0, -1.0)), (len(sel), 1))
    hits, nrms, found = _cast_local_surface(
        context, system, w_sel + np.array((0.0, 0.0, 2.0)), dirs, view=view, surface_filter=surface_filter)
    snapped = 0
    for k, pt_idx in enumerate(sel):
        if not found[k]:
            continue
        sp = palette[lay[pt_idx]] if 0 <= lay[pt_idx] < len(palette) else foliage_spec.DEFAULT_SPECIES
        lp = (np.c_[hits[k:k + 1], np.ones(1)] @ to_local.T)[:, :3]
        ln = nrms[k:k + 1] @ nrm_to_local.T
        ln /= np.maximum(np.linalg.norm(ln, axis=1, keepdims=True), 1e-12)
        pos[pt_idx] = foliage_spec.apply_z_offset(
            lp, ln, float(sp["z_offset"]) / max(unit, 1e-9), align=sp["align"])[0].astype(np.float32)
        snapped += 1
    if snapped:
        write_in_place(system.data, pos=pos)
        system.update_tag()
    return snapped


def reapply_in_sphere(context, system, palette, world_center, world_radius, strength=0.6, do_scale=True,
                      do_rotation=True, do_z_offset=False, target_layers=None, seed=0,
                      view=None, surface_filter="ALL_VISIBLE", clip_planes=None):
    """Delegate to ``foliage_stroke.reapply_in_sphere`` (keeps both modules concise)."""
    from . import foliage_stroke
    return foliage_stroke.reapply_in_sphere(
        context, system, palette, world_center, world_radius, strength=strength, do_scale=do_scale,
        do_rotation=do_rotation, do_z_offset=do_z_offset, target_layers=target_layers, seed=seed,
        view=view, surface_filter=surface_filter, clip_planes=clip_planes)
