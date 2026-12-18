# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Non-destructive Blendshape / Shape Key export and avatar garment toggle setup.

Vectorizes body-to-garment shape-key transfer (``np.einsum``), skips zero-delta facial blendshapes
on torso/lower garments, refreshes stale synced keys & covered-body masks on re-export, preserves
multi-avatar ``Refit_*`` keys, and enforces body topology-modifier safety before masking.
"""

from . import shape_key_sync as sk, mesh_buffers
from .cloth_body_eval import find_body_armature, mesh_world_arrays_fast
from .cloth_refit_mask import update_covered_body_mask
from .cloth_refit_rigid import (
    apply_rigid_islands,
    bind_rigid_islands,
    detect_rigid_islands,
    smooth_delta_field,
)
from .cloth_refit_rollback import (
    restore_drivers as _restore_obj_drivers,
    restore_garment_geom,
    restore_mask_group_and_mod,
    snapshot_drivers as _snapshot_obj_drivers,
    snapshot_garment_geom,
    snapshot_mask_group_and_mod,
)
from .cloth_refit_spec import (
    MAX_BODY_VERTS,
    MAX_GARMENT_VERTS,
    mask_group_name,
    mask_modifier_name,
    refit_shape_key_name,
    toggle_property_name,
)
from .cloth_refit_state import (  # noqa: F401
    cache_original_coords,
    check_invertible_matrix,
    check_mask_modifier_slot,
    check_mesh_finite_coords,
    effective_garment_local_coords,
    first_topology_modifier,
    is_refit_export_key_name,
    mark_refit_export_key,
    read_key_block_coords,
    read_original_coords,
    resolve_export_coords,
    topo_order_shape_keys,
    write_key_block_coords,
)
from .cloth_weight_sampling import barycentric_on_tri as _barycentric_on_tri


def _sync_body_shape_keys_to_garment(body_obj, garment_obj, *, ref_coords=None, depsgraph=None, identity_map=None, stage_context=None):
    """Vectorized transfer of active body shape keys (skipping zero-delta facial keys & refreshing stale keys)."""
    import numpy as np
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree
    from mathutils.kdtree import KDTree

    src_keys = getattr(body_obj.data, "shape_keys", None)
    if src_keys is None or len(src_keys.key_blocks) <= 1 or not src_keys.use_relative:
        return 0
    n_b, n_g = len(body_obj.data.vertices), len(garment_obj.data.vertices)
    if not n_b or not n_g:
        return 0

    bmw, gmw = body_obj.matrix_world, garment_obj.matrix_world
    mat_b2g = np.array(gmw.to_3x3().inverted() @ bmw.to_3x3(), dtype=np.float64)
    basis = src_keys.key_blocks[0]
    b_basis_local = read_key_block_coords(basis, n_b)
    b_world, _be, b_tris_np = mesh_world_arrays_fast(body_obj, local_override=b_basis_local)
    b_world_vecs = [Vector((float(p[0]), float(p[1]), float(p[2]))) for p in b_world]
    b_tris = b_tris_np.tolist() if len(b_tris_np) else []
    b_bvh = BVHTree.FromPolygons(b_world_vecs, b_tris, all_triangles=True) if b_tris else None
    kd = KDTree(n_b)
    for i, co in enumerate(b_world_vecs):
        kd.insert(co, i)
    kd.balance()

    if garment_obj.data.shape_keys is None:
        garment_obj.shape_key_add(name="Basis", from_mix=False)
    dst_keys = garment_obj.data.shape_keys
    if stage_context is not None and hasattr(stage_context, "track_id"):
        stage_context.track_id(dst_keys)

    g_ref_co = np.asarray(
        ref_coords if ref_coords is not None else effective_garment_local_coords(garment_obj), dtype=np.float64,
    )
    g_world, g_edges, g_tris = mesh_world_arrays_fast(garment_obj, local_override=g_ref_co)
    cloth_mask, rigid_islands = detect_rigid_islands(g_ref_co, g_edges)
    rigid_bindings = bind_rigid_islands(g_ref_co, g_tris, cloth_mask, rigid_islands)

    # Pack sparse barycentric+IDW sampling weights ONCE into (N_g, K_max) arrays for O(1)-loop einsum transfer!
    k_eff = min(6, n_b)
    k_max = k_eff + 3
    sample_idx = np.zeros((n_g, k_max), dtype=np.int32)
    sample_w = np.zeros((n_g, k_max), dtype=np.float64)
    for gi in range(n_g):
        if not cloth_mask[gi]:
            continue
        p = Vector((float(g_world[gi, 0]), float(g_world[gi, 1]), float(g_world[gi, 2])))
        nbrs = kd.find_n(p, k_eff)
        dmin = nbrs[0][2] if nbrs else 0.0
        sigma = max(dmin * 1.5, 0.018)
        idw = {bi: (2.718281828 ** (-(((dist - dmin) / sigma) ** 2))) / (dist + 1e-5) for _co, bi, dist in nbrs}
        wsum = sum(idw.values())
        if wsum > 1e-12:
            idw = {bi: w / wsum for bi, w in idw.items()}
        atten = 2.718281828 ** (-((max(0.0, dmin - 0.05) / 0.12) ** 2))
        comb = {}
        if b_bvh is not None:
            loc, _no, ti, dist = b_bvh.find_nearest(p)
            if loc is not None and 0 <= ti < len(b_tris):
                t0, t1, t2 = b_tris[ti]
                u, vb, wb = _barycentric_on_tri(loc, b_world_vecs[t0], b_world_vecs[t1], b_world_vecs[t2])
                blend_idw = min(1.0, max(0.0, (dist - 0.012) / 0.045))
                surf_s = 1.0 - blend_idw
                for vi, bw in ((t0, u * surf_s), (t1, vb * surf_s), (t2, wb * surf_s)):
                    if bw > 0.0:
                        comb[vi] = comb.get(vi, 0.0) + bw
                if blend_idw > 0.0:
                    for bi, bw in idw.items():
                        comb[bi] = comb.get(bi, 0.0) + bw * blend_idw
                atten = 2.718281828 ** (-((max(0.0, dist - 0.05) / 0.12) ** 2))
        items = [(bi, bw * atten) for bi, bw in (comb or idw).items() if bw > 1e-7]
        for j, (bi, bw) in enumerate(items[:k_max]):
            sample_idx[gi, j] = bi
            sample_w[gi, j] = bw

    dst_basis = dst_keys.key_blocks[0]
    ref_state = {dst_basis.name: g_ref_co}
    for src_kb in topo_order_shape_keys(src_keys.key_blocks):
        if is_refit_export_key_name(garment_obj, src_kb.name) or src_kb.name == "Original_Fit":
            continue
        src_rel = src_kb.relative_key if (src_kb.relative_key is not None and src_kb.relative_key != src_kb) else basis
        b_delta = (read_key_block_coords(src_kb, n_b) - read_key_block_coords(src_rel, n_b)) @ mat_b2g.T
        g_delta = np.einsum("nk,nkd->nd", sample_w, b_delta[sample_idx])
        max_mag = float(np.max(np.linalg.norm(g_delta, axis=1))) if n_g else 0.0
        # Skip zero-delta keys (e.g. facial ARKit/VRM blendshapes on pants/shirts) unless already present.
        existing_dst = dst_keys.key_blocks.get(src_kb.name)
        if existing_dst is None and max_mag < 1e-4:
            continue
        dst_kb = existing_dst if existing_dst is not None else garment_obj.shape_key_add(name=src_kb.name, from_mix=False)
        dst_kb.slider_min, dst_kb.slider_max, dst_kb.value = src_kb.slider_min, src_kb.slider_max, float(src_kb.value)
        dst_rel = dst_keys.key_blocks.get(src_rel.name) if src_rel != basis else dst_basis
        dst_rel = dst_basis if (dst_rel is None or dst_rel == dst_kb) else dst_rel
        dst_kb.relative_key = dst_rel
        g_delta = smooth_delta_field(g_delta, g_edges, cloth_mask, iterations=3, lam=0.45)
        base_ref = ref_state.get(dst_rel.name, g_ref_co)
        morphed_ref = base_ref + g_delta
        if rigid_bindings:
            apply_rigid_islands(morphed_ref, rigid_bindings)
            g_delta = morphed_ref - base_ref
        ref_state[dst_kb.name] = morphed_ref
        write_key_block_coords(dst_kb, read_key_block_coords(dst_rel, n_g) + g_delta)

    res = sk.sync_shape_keys(
        body_obj, [garment_obj], action="LINK", match_mode="EXACT",
        overwrite_drivers=False, match_ranges=True, keep_values=True,
        depsgraph=depsgraph, identity_map=identity_map,
    )
    return int(res.get("linked", 0))


def export_refit_shape_key(
    garment_obj,
    body_obj,
    *,
    original_key=False,
    shape_key_name=None,
    sync_body_shape_keys=True,
    depsgraph=None,
    identity_map=None,
    stage_context=None,
):
    """Save refitted garment non-destructively as ``Refit_<Avatar>`` (over original Basis) or ``Original_Fit``."""
    import numpy as np

    n = len(garment_obj.data.vertices)
    if n > MAX_GARMENT_VERTS:
        raise OverflowError("Garment vertex count exceeds the %d vertex limit" % MAX_GARMENT_VERTS)
    if len(body_obj.data.vertices) > MAX_BODY_VERTS:
        raise OverflowError("Target body vertex count exceeds the %d vertex limit" % MAX_BODY_VERTS)
    if n == 0:
        return {"shape_key_name": None, "body_keys_synced": 0}

    check_mesh_finite_coords(garment_obj.data, garment_obj.name)
    check_invertible_matrix(garment_obj.matrix_world, garment_obj.name)
    check_invertible_matrix(body_obj.matrix_world, body_obj.name)

    kname = refit_shape_key_name(body_obj.name, shape_key_name, original_key=original_key)
    existing_keys = getattr(garment_obj.data, "shape_keys", None)
    if existing_keys is not None and len(existing_keys.key_blocks) >= 1 and kname == existing_keys.key_blocks[0].name:
        raise ValueError("shape_key_name '%s' cannot match the reference Basis key" % kname)

    orig_co, refitted_co = resolve_export_coords(garment_obj, kname, original_key)
    geom_snap = snapshot_garment_geom(garment_obj)
    try:
        if garment_obj.data.shape_keys is None:
            garment_obj.shape_key_add(name="Basis", from_mix=False)
        dst_keys = garment_obj.data.shape_keys
        if stage_context is not None and hasattr(stage_context, "track_id"):
            stage_context.track_id(dst_keys)

        basis = dst_keys.key_blocks[0]
        if kname == basis.name:
            raise ValueError("shape_key_name '%s' cannot match the reference Basis key" % kname)
        old_basis = read_key_block_coords(basis, n)
        new_basis = refitted_co if original_key else orig_co
        basis_shift = new_basis - old_basis

        kb = dst_keys.key_blocks.get(kname) or garment_obj.shape_key_add(name=kname, from_mix=False)
        kb.slider_min = 0.0
        kb.slider_max = 1.0
        kb.relative_key = basis

        shift_mag = float(np.max(np.abs(basis_shift))) if n else 0.0
        for other in dst_keys.key_blocks[1:]:
            if other == kb:
                continue
            if original_key and is_refit_export_key_name(garment_obj, other.name):
                # Preserve prior avatars' Refit_* absolute shapes relative to new Basis while deactivating them.
                other.value = 0.0
                if shift_mag > 1e-7:
                    write_key_block_coords(other, read_key_block_coords(other, n))
                continue
            if (not original_key) and other.name == "Original_Fit":
                write_key_block_coords(other, new_basis)
                other.value = 0.0
                continue
            if (not original_key) and is_refit_export_key_name(garment_obj, other.name):
                # Preserve previously exported Refit_<OtherAvatar> absolute target coordinates when Basis resets to orig_co!
                other.value = 0.0
                continue
            if shift_mag > 1e-7:
                write_key_block_coords(other, read_key_block_coords(other, n) + basis_shift)

        write_key_block_coords(basis, new_basis)
        mesh_buffers.write_positions(garment_obj.data, new_basis.astype(np.float32).ravel())
        if original_key:
            write_key_block_coords(kb, orig_co)
            kb.value = 0.0
            mark_refit_export_key(garment_obj, None)
        else:
            write_key_block_coords(kb, refitted_co)
            kb.value = 1.0
            mark_refit_export_key(garment_obj, kname)

        garment_obj.data.update()
        synced = (
            _sync_body_shape_keys_to_garment(
                body_obj, garment_obj, ref_coords=refitted_co, depsgraph=depsgraph,
                identity_map=identity_map, stage_context=stage_context,
            )
            if sync_body_shape_keys else 0
        )
    except Exception:
        restore_garment_geom(garment_obj, geom_snap)
        raise
    return {"shape_key_name": kname, "shape_key_value": float(kb.value), "body_keys_synced": synced}


def _set_native_toggle_driver(target_id, data_path, controller_obj, toggle_prop, *, invert=False):
    """Install a 100% native Blender ``AVERAGE`` driver (no Python/autoexec; stage-safe under ``driver_rules``)."""
    import bpy

    anim = getattr(target_id, "animation_data", None)
    if anim is not None:
        for fc in list(anim.drivers):
            if fc.data_path == data_path:
                anim.drivers.remove(fc)
    fc = target_id.driver_add(data_path)
    for mod in list(fc.modifiers):
        fc.modifiers.remove(mod)
    if invert:
        gen = fc.modifiers.new("GENERATOR")
        gen.mode = "POLYNOMIAL"
        gen.poly_order = 1
        gen.coefficients = (1.0, -1.0)
    drv = fc.driver
    drv.type = "AVERAGE"
    drv.use_self = False
    var = drv.variables.new()
    var.name = "tog"
    var.type = "SINGLE_PROP"
    tgt = var.targets[0]
    tgt.id_type = "OBJECT"
    tgt.id = controller_obj
    tgt.data_path = '["%s"]' % bpy.utils.escape_identifier(toggle_prop)
    target_id.update_tag()


def apply_garment_toggle_drivers(
    controller_obj,
    garment_obj,
    body_obj,
    *,
    toggle_prop,
    default_visible=True,
    mask_covered_body=True,
    mask_group=None,
    mask_modifier=None,
):
    """Create custom toggle property on ``controller_obj`` driving garment visibility & per-garment body mask."""
    import bpy

    vis = bool(default_visible)
    eff_group = mask_group_name(garment_obj.name, mask_group)
    mod_name = mask_modifier_name(mask_modifier, garment_name=garment_obj.name)
    if mask_covered_body:
        check_invertible_matrix(body_obj.matrix_world, body_obj.name)
        check_invertible_matrix(garment_obj.matrix_world, garment_obj.name)
        check_mask_modifier_slot(body_obj, mod_name)
        topo_mod = first_topology_modifier(body_obj)
        if topo_mod is not None:
            raise ValueError(
                "Cannot write base-mesh body mask while topology-changing modifier '%s' is active on '%s'"
                % (topo_mod.name, body_obj.name)
            )

    controller_obj[toggle_prop] = 1 if vis else 0
    try:
        ui_mgr = controller_obj.id_properties_ui(toggle_prop)
        ui_mgr.update(min=0, max=1, soft_min=0, soft_max=1, description="Toggle garment visibility and covered-body mask")
    except (TypeError, AttributeError, RuntimeError):
        pass
    controller_obj.update_tag()

    # Always recompute covered-body mask on toggle export so stale pre-refit coverage never persists.
    masked_n = 0
    if mask_covered_body:
        masked_n = update_covered_body_mask(body_obj, garment_obj, mask_group=eff_group, mask_modifier=mod_name)

    garment_obj.hide_viewport = not vis
    garment_obj.hide_render = not vis
    _set_native_toggle_driver(garment_obj, "hide_viewport", controller_obj, toggle_prop, invert=True)
    _set_native_toggle_driver(garment_obj, "hide_render", controller_obj, toggle_prop, invert=True)

    mask_mod = body_obj.modifiers.get(mod_name) if mask_covered_body else None
    mask_driven = False
    if mask_mod is not None:
        mask_mod.show_viewport = vis
        mask_mod.show_render = vis
        esc = bpy.utils.escape_identifier(mod_name)
        _set_native_toggle_driver(body_obj, 'modifiers["%s"].show_viewport' % esc, controller_obj, toggle_prop, invert=False)
        _set_native_toggle_driver(body_obj, 'modifiers["%s"].show_render' % esc, controller_obj, toggle_prop, invert=False)
        mask_driven = True

    return {
        "controller": controller_obj.name,
        "toggle_property": toggle_prop,
        "default_visible": vis,
        "masked_body_vertices": int(masked_n),
        "mask_group": eff_group if mask_driven else None,
        "mask_modifier": mod_name if mask_driven else None,
        "mask_driven": mask_driven,
    }


def export_garment_setup(
    garment_obj,
    body_obj,
    armature_obj=None,
    *,
    export_mode="BOTH",
    shape_key_name=None,
    sync_body_shape_keys=True,
    toggle_property=None,
    default_visible=True,
    mask_covered_body=True,
    mask_group=None,
    mask_modifier=None,
    auto_detect_armature=True,
    depsgraph=None,
    identity_map=None,
    stage_context=None,
):
    """Unified atomic export entry point for ``SHAPE_KEY``, ``ORIGINAL_KEY``, ``TOGGLE``, or ``BOTH``."""
    if len(garment_obj.data.vertices) > MAX_GARMENT_VERTS:
        raise OverflowError("Garment vertex count exceeds the %d vertex limit" % MAX_GARMENT_VERTS)
    if len(body_obj.data.vertices) > MAX_BODY_VERTS:
        raise OverflowError("Target body vertex count exceeds the %d vertex limit" % MAX_BODY_VERTS)

    arm = armature_obj if armature_obj is not None else (find_body_armature(body_obj) if auto_detect_armature else None)
    controller = arm if arm is not None else body_obj
    eff_group = mask_group_name(garment_obj.name, mask_group)
    eff_mod = mask_modifier_name(mask_modifier, garment_name=garment_obj.name)
    tprop = toggle_property_name(garment_obj.name, toggle_property) if export_mode in ("TOGGLE", "BOTH") else None

    check_invertible_matrix(garment_obj.matrix_world, garment_obj.name)
    check_invertible_matrix(body_obj.matrix_world, body_obj.name)
    if export_mode in ("SHAPE_KEY", "ORIGINAL_KEY", "BOTH"):
        eff_kname = refit_shape_key_name(body_obj.name, shape_key_name, original_key=(export_mode == "ORIGINAL_KEY"))
        sk_cur = getattr(garment_obj.data, "shape_keys", None)
        if sk_cur is not None and len(sk_cur.key_blocks) >= 1 and eff_kname == sk_cur.key_blocks[0].name:
            raise ValueError("shape_key_name '%s' cannot match the reference Basis key" % eff_kname)
    if export_mode in ("TOGGLE", "BOTH") and mask_covered_body:
        check_mask_modifier_slot(body_obj, eff_mod)

    geom_snap = snapshot_garment_geom(garment_obj)
    g_paths = {"hide_viewport", "hide_render"}
    g_vis_snap = (bool(garment_obj.hide_viewport), bool(garment_obj.hide_render))
    g_drv_snap = _snapshot_obj_drivers(garment_obj, g_paths)
    had_prop = (tprop in controller) if tprop else False
    old_prop = controller.get(tprop) if had_prop else None
    mask_snap = snapshot_mask_group_and_mod(body_obj, eff_group, eff_mod) if (export_mode in ("TOGGLE", "BOTH") and mask_covered_body) else None

    out = {"export_mode": export_mode}
    try:
        if export_mode in ("SHAPE_KEY", "ORIGINAL_KEY", "BOTH"):
            out.update(export_refit_shape_key(
                garment_obj, body_obj,
                original_key=(export_mode == "ORIGINAL_KEY"),
                shape_key_name=shape_key_name,
                sync_body_shape_keys=sync_body_shape_keys,
                depsgraph=depsgraph, identity_map=identity_map, stage_context=stage_context,
            ))

        if export_mode in ("TOGGLE", "BOTH"):
            out.update(apply_garment_toggle_drivers(
                controller, garment_obj, body_obj,
                toggle_prop=tprop, default_visible=default_visible,
                mask_covered_body=mask_covered_body, mask_group=eff_group, mask_modifier=eff_mod,
            ))
    except Exception:
        restore_garment_geom(garment_obj, geom_snap)
        _restore_obj_drivers(garment_obj, g_paths, g_drv_snap)
        garment_obj.hide_viewport, garment_obj.hide_render = g_vis_snap
        if mask_snap is not None:
            restore_mask_group_and_mod(body_obj, mask_snap)
        if tprop:
            if had_prop:
                controller[tprop] = old_prop
            elif tprop in controller:
                del controller[tprop]
            controller.update_tag()
        raise
    return out


def commit_staged_toggles(stage, source_map, undo_journal):
    """Apply recorded garment toggle intents onto live objects during ``program_commit``, with full rollback."""
    intents = stage.extras.get("cloth_refit_toggles")
    if not intents:
        return
    for item in intents:
        ctrl = stage.originals.get(item["controller_ref"]) or source_map.get(item["controller_uid"])
        garm = stage.originals.get(item["garment_ref"]) or source_map.get(item["garment_uid"])
        body = stage.originals.get(item["body_ref"]) or source_map.get(item["body_uid"])
        if ctrl is None or garm is None or body is None:
            continue
        tprop = item["toggle_prop"]
        eff_group = mask_group_name(garm.name, item["mask_group"])
        mod_name = mask_modifier_name(item["mask_modifier"], garment_name=garm.name)
        if item["mask_covered_body"]:
            check_mask_modifier_slot(body, mod_name)

        g_paths = {"hide_viewport", "hide_render"}
        had_prop = tprop in ctrl
        old_prop = ctrl.get(tprop) if had_prop else None
        old_g_vis = (bool(garm.hide_viewport), bool(garm.hide_render))
        old_g_drv = _snapshot_obj_drivers(garm, g_paths)
        mask_snap = snapshot_mask_group_and_mod(body, eff_group, mod_name)

        def _rollback(c=ctrl, g=garm, b=body, p=tprop, hp=had_prop, op=old_prop,
                      gv=old_g_vis, gd=old_g_drv, gp=g_paths, ms=mask_snap):
            _restore_obj_drivers(g, gp, gd)
            g.hide_viewport, g.hide_render = gv
            restore_mask_group_and_mod(b, ms)
            if hp:
                c[p] = op
            elif p in c:
                del c[p]
            c.update_tag()

        undo_journal.append(_rollback)
        apply_garment_toggle_drivers(
            ctrl, garm, body,
            toggle_prop=tprop, default_visible=item["default_visible"],
            mask_covered_body=item["mask_covered_body"],
            mask_group=eff_group, mask_modifier=mod_name,
        )
