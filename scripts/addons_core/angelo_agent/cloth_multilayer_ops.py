# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Simultaneous multi-layer garment refit Blender pipeline, Undoable operator, and staged kernel.

Simulates 2+ touching garments together over a target avatar body using cited textile physics,
evaluated body morph shape keys, C++17 ``NativeBvh`` queries, automatic body-distance layer
ordering, Garment Studio metadata awareness, shared ``BodyWeightContext`` across layers, and
atomic ``GarmentTransaction`` rollback across all garments.
"""

import json

import bpy

from . import card_scene
from .action_budget import _modifier_bound, _update_stage
from .action_cloth_refit_ops import clean_staged_receipt, _stage_name_map
from .action_context import _mesh, _readback
from .cloth_aniso_cage import extract_vertex_uvs_from_mesh
from .cloth_body_eval import (
    eval_body_rest_world,
    find_body_armature,
    garment_solidify_inward_m,
    mesh_world_arrays_fast as _mesh_world_arrays,
    score_body_candidate,
)
from .cloth_fabric_library import FABRIC_LIBRARY, FABRIC_PRESETS, LAYER_ORDER_MAX, LAYER_ORDER_MIN
from .cloth_fabric_settings import remember_fabric, resolve_garment_fabric
from .cloth_fit_metrics import infer_layer_orders_from_body
from .cloth_geodesic_weights import compute_spring_bone_overhang, write_spring_hem_group
from .cloth_multilayer_sim import ClothLayerInput, solve_multilayer_cloth
from .cloth_refit_align import align_garment_profile_free, infer_body_frame
from .cloth_refit_pipeline import _effective_pin_groups, _read_pin_weights, _write_world_verts_to_garment
from .cloth_refit_poses import armature_bones_world
from .cloth_refit_query import make_fast_body_query
from .cloth_refit_spec import (
    ALIGN_MODES,
    MAX_BODY_VERTS,
    MAX_BONE_INFLUENCES,
    MAX_GARMENT_VERTS,
    MAX_SIM_SUBSTEPS,
    WEIGHT_TRANSFER_MODES,
)
from .cloth_refit_state import (
    check_invertible_matrix,
    check_mesh_finite_coords,
    effective_garment_local_coords,
    read_mesh_rest_coords,
    read_original_coords,
    write_original_coords,
)
from .cloth_refit_transaction import restore_garment_full, snapshot_garment_full
from .cloth_refit_weights import BodyWeightContext, repaint_garment_weights
from .refusal_codes import RefusalError
from .shape_key_ops import _require_private_keys
from .ui_text import rpt_, n_
from .display_text import Text, error_message

_ROBUST_WEIGHT_KEYS = (
    "inpaint_mode", "anatomy_guard", "transfer_mask", "inpaint_mask",
    "invert_transfer_mask", "invert_inpaint_mask",
    "inpaint_threshold", "max_distance", "max_normal_angle", "smooth_strength",
)
_LAST_MULTI_RECEIPT = {}


def last_multilayer_receipt():
    """Return a copy of the most recent multi-layer refit receipt."""
    return dict(_LAST_MULTI_RECEIPT)


def _check_not_linked(obj, label):
    if obj is None:
        return
    sk = getattr(obj.data, "shape_keys", None) if obj.type == "MESH" else None
    for blk in (obj, obj.data, sk):
        if blk is not None and (blk.library is not None or getattr(blk, "override_library", None) is not None):
            raise RefusalError("%s %r comes from a linked or overridden library" % (label, obj.name), code="UNSUPPORTED")


def _read_garment_studio_meta(g_obj):
    raw = (
        (g_obj.data.get("angelo_garment_pattern") if g_obj.data else None)
        or g_obj.get("angelo_garment_pattern") or g_obj.get("angelo_garment_studio")
    )
    if isinstance(raw, str) and raw.strip():
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except (ValueError, TypeError):
            return {}
    return dict(raw) if isinstance(raw, dict) else {}


def _resolve_layer_spec(idx, garment_count, layer_orders, fabric_presets, studio_meta, auto_order=None):
    preset = fabric_presets[idx] if idx < len(fabric_presets) else None
    if not preset or preset == "AUTO":
        meta_fab = studio_meta.get("fabric_preset")
        if meta_fab and meta_fab in FABRIC_LIBRARY:
            preset = meta_fab
    if preset and preset in FABRIC_LIBRARY:
        default_order = FABRIC_LIBRARY[preset].recommended_layer
    else:
        preset = "COTTON_POPLIN"
        default_order = min(4, 1 + idx)
    if idx < len(layer_orders):
        order = int(layer_orders[idx])
    elif "layer_order" in studio_meta:
        order = max(LAYER_ORDER_MIN, min(LAYER_ORDER_MAX, int(studio_meta["layer_order"])))
    elif auto_order is not None:
        order = int(auto_order)
    elif garment_count > 1:
        order = min(4, max(0, default_order if idx == 0 else max(default_order, min(4, 1 + idx))))
    else:
        order = default_order
    return order, preset


def run_multilayer_refit(
    garment_objs,
    body_obj,
    *,
    source_body=None,
    armature_obj=None,
    layer_orders=(),
    fabric_presets=(),
    align_mode="AUTO",
    match_rest_pose=True,
    layer_gap_mm=1.8,
    clearance_mm=None,
    ease_mm=0.0,
    hem_offset_mm=0.0,
    pin_groups=(),
    sim_steps=24,
    variant_seed=0,
    self_collision=True,
    transfer_weights=True,
    weight_transfer_mode="GEODESIC",
    weight_smooth_iters=4,
    preserve_rigid_islands=True,
    max_bone_influences=4,
    tag_spring_chains=False,
    drape_mode="STANDARD",
    anisotropic_grain=True,
    weight_kwargs=None,
):
    """Run simultaneous multi-layer alignment, coupled XPBD drape, geodesic weights, and spring tagging."""
    import numpy as np

    garments = list(garment_objs)
    if not garments:
        raise ValueError(Text(n_("Select at least one garment mesh to refit")))
    if len(body_obj.data.vertices) > MAX_BODY_VERTS:
        raise OverflowError(Text(n_("Target body vertex count exceeds the {limit} vertex limit"), limit=MAX_BODY_VERTS))
    if len(body_obj.data.vertices) < 4 or len(body_obj.data.polygons) == 0:
        raise ValueError(Text(n_("Garment and body meshes must contain valid geometry")))

    total_verts = 0
    for g in garments:
        nv = len(g.data.vertices)
        if nv < 3:
            raise ValueError(Text(n_("Garment and body meshes must contain valid geometry")))
        total_verts += nv
        if nv > MAX_GARMENT_VERTS:
            raise OverflowError(Text(n_("Garment vertex count exceeds the {limit} vertex limit"), limit=MAX_GARMENT_VERTS))
        check_mesh_finite_coords(g.data, g.name)
        check_invertible_matrix(g.matrix_world, g.name)
    if total_verts > MAX_GARMENT_VERTS * 2:
        raise OverflowError(Text(n_("Combined multi-layer garment vertex count exceeds budget")))

    arm = armature_obj or find_body_armature(body_obj)
    src_arm = find_body_armature(source_body) if source_body is not None else None
    check_mesh_finite_coords(body_obj.data, body_obj.name)
    check_invertible_matrix(body_obj.matrix_world, body_obj.name)
    if source_body is not None:
        check_mesh_finite_coords(source_body.data, source_body.name)
        check_invertible_matrix(source_body.matrix_world, source_body.name)
    if arm is not None:
        check_invertible_matrix(arm.matrix_world, arm.name)

    b_world, _be, b_tris, _bs = eval_body_rest_world(body_obj)
    if len(b_tris) == 0:
        raise ValueError(Text(n_("Garment and body meshes must contain valid geometry")))
    target_frame = infer_body_frame(b_world, armature_bones_world(arm))
    source_frame = None
    if source_body is not None:
        s_world, _se, _st, _ss = eval_body_rest_world(source_body)
        source_frame = infer_body_frame(s_world, armature_bones_world(src_arm))

    body_query = make_fast_body_query(b_world, b_tris, center_xy=(target_frame.center_x, target_frame.center_y))
    try:
        aligned_items = []
        for g_obj in garments:
            cached_orig = read_original_coords(g_obj, check_fingerprint=True)
            cur_eff = effective_garment_local_coords(g_obj)
            orig_to_cache = cached_orig if cached_orig is not None else cur_eff.copy()
            base_local = orig_to_cache if align_mode != "NONE" else cur_eff
            g_world, g_edges, g_tris = _mesh_world_arrays(g_obj, local_override=base_local)
            aligned, align_info, cloth_mask, rigid_islands, rigid_bindings = align_garment_profile_free(
                g_world, g_edges, g_tris, target_frame, source_frame,
                align_mode=align_mode, match_rest_pose=match_rest_pose,
                preserve_rigid_islands=preserve_rigid_islands,
            )
            aligned_items.append((
                g_obj, orig_to_cache, g_world, g_edges, g_tris,
                aligned, align_info, cloth_mask, rigid_islands, rigid_bindings, _read_garment_studio_meta(g_obj),
            ))

        auto_orders = (
            infer_layer_orders_from_body([item[5] for item in aligned_items], body_query)
            if (not layer_orders and len(garments) > 1) else [None] * len(garments)
        )

        layer_inputs = []
        meta = []
        for idx, item in enumerate(aligned_items):
            g_obj, orig_to_cache, g_world, g_edges, g_tris, aligned, align_info, cloth_mask, rigid_islands, rigid_bindings, studio_meta = item
            # Preserve authored and inferred stacking when changing a mesh's fabric.
            order, fallback = _resolve_layer_spec(idx, len(garments), layer_orders, fabric_presets, studio_meta, auto_order=auto_orders[idx])
            explicit = fabric_presets[idx] if idx < len(fabric_presets) else None
            preset, overrides = resolve_garment_fabric(g_obj, explicit, fallback=fallback)
            eff_pins = _effective_pin_groups(g_obj, pin_groups)
            pin_w = _read_pin_weights(g_obj, eff_pins)
            seams_raw = () if studio_meta.get("seams_welded") else studio_meta.get("seam_pairs", ())
            seam_arr = None
            if seams_raw:
                from .garment_darts import normalize_seam_pair_entry
                s_norm = [n[:2] for p in seams_raw for n in (normalize_seam_pair_entry(p),) if n is not None]
                s_np = np.asarray(s_norm, dtype=np.int32).reshape(-1, 2) if s_norm else np.zeros((0, 2), dtype=np.int32)
                seam_arr = s_np[(s_np[:, 0] >= 0) & (s_np[:, 0] < len(g_world)) & (s_np[:, 1] >= 0) & (s_np[:, 1] < len(g_world))]
            solidify_mm = garment_solidify_inward_m(g_obj) * 1000.0
            eff_clear = (float(clearance_mm) + solidify_mm) if clearance_mm is not None else (
                (FABRIC_LIBRARY[preset].clearance_mm + solidify_mm) if solidify_mm > 0.0 else None
            )
            layer_inputs.append(ClothLayerInput(
                name=g_obj.name, verts=aligned, edges=g_edges, tris=g_tris,
                layer_order=order, fabric_preset=preset, fabric_overrides=overrides,
                cloth_mask=cloth_mask, rigid_islands=rigid_islands, rigid_bindings=rigid_bindings,
                pin_weights=pin_w, seam_pairs=seam_arr,
                clearance_mm=eff_clear, ease_mm=ease_mm, hem_offset_mm=hem_offset_mm,
                garment_region=align_info.get("detected_region") or align_info.get("region"),
                pattern_verts=g_world,
                uv_coords=extract_vertex_uvs_from_mesh(g_obj.data),
                drape_mode=drape_mode,
                anisotropic_grain=anisotropic_grain,
            ))
            meta.append((g_obj, orig_to_cache, g_edges, cloth_mask, rigid_islands, eff_pins))

        solved_list, sim_receipt = solve_multilayer_cloth(
            layer_inputs, body_query,
            substeps=sim_steps, variant_seed=variant_seed,
            layer_gap_mm=layer_gap_mm, self_collision=self_collision,
        )

        # Build reusable weight context ONCE and share across all garments (Nx speedup!).
        use_robust_w = str(weight_transfer_mode or "GEODESIC").upper() == "ROBUST_INPAINT"
        shared_wctx = (
            BodyWeightContext(body_obj, arm, k_work=max(8, int(max_bone_influences) * 2))
            if (transfer_weights and len(garments) > 0 and not use_robust_w) else None
        )
        shared_psrc = None
        if transfer_weights and len(garments) > 0 and use_robust_w:
            from .weight_inpaint_blender import PreparedSource
            shared_psrc = PreparedSource(body_obj, armature_obj=arm)

        snaps = [(g_obj, snapshot_garment_full(g_obj)) for g_obj in garments]
        weight_receipts, spring_receipts, w_extra = [], [], dict(weight_kwargs or {})
        try:
            for (g_obj, orig_to_cache, g_edges, cloth_mask, rigid_islands, eff_pins), solved in zip(meta, solved_list):
                _write_world_verts_to_garment(g_obj, solved)
                write_original_coords(g_obj, orig_to_cache, refitted_co=read_mesh_rest_coords(g_obj))
                if transfer_weights:
                    w_res = repaint_garment_weights(
                        body_obj, g_obj, arm,
                        smooth_iters=weight_smooth_iters, preserve_rigid_islands=preserve_rigid_islands,
                        max_influences=max_bone_influences, cloth_mask=cloth_mask, rigid_islands=rigid_islands,
                        garment_world_co=solved, pin_groups=eff_pins, weight_transfer_mode=weight_transfer_mode,
                        body_ctx=shared_wctx, prepared_source=shared_psrc, **w_extra,
                    )
                    weight_receipts.append({"garment": g_obj.name, **w_res})
                if tag_spring_chains:
                    _near, _norm, sd = body_query(solved)
                    sw, s_meta = compute_spring_bone_overhang(solved, g_edges, sd, cloth_mask=cloth_mask)
                    spring_receipts.append({"garment": g_obj.name, **s_meta, **write_spring_hem_group(g_obj, sw)})
            for garment, layer, explicit in zip(garments, layer_inputs, fabric_presets):
                if explicit and explicit != "AUTO":
                    remember_fabric(garment, layer.fabric_preset)
        except Exception:
            for g_obj, snap in snaps:
                restore_garment_full(g_obj, snap)
            raise
    finally:
        body_query.close()

    return {
        **sim_receipt,
        "garment_count": len(garments),
        "weight_transfer_mode": weight_transfer_mode if transfer_weights else "NONE",
        "weight_results": weight_receipts,
        "spring_results": spring_receipts,
    }


def apply_cloth_refit_multilayer(context, obj, operation):
    """Staged kernel for ``cloth_refit_multilayer``: simultaneous multi-layer drape + geodesic weights."""
    params = operation["parameters"]
    _mesh(context, obj)
    _require_private_keys(context, obj)
    _check_not_linked(obj, "cloth_refit_multilayer target")  # i18n: model-facing staged action refusal label

    body_obj = context.resolve(params["body_object"])
    _mesh(context, body_obj, readonly=True)
    src_body = None
    if params["source_body"] is not None:
        src_body = context.resolve(params["source_body"])
        _mesh(context, src_body, readonly=True)
    arm_obj = None
    if params["armature"] is not None:
        arm_obj = context.resolve(params["armature"])
        if arm_obj.type != "ARMATURE":
            raise RefusalError("cloth_refit_multilayer armature must resolve to an ARMATURE object", code="VALIDATION")
    else:
        arm_obj = find_body_armature(body_obj)

    extra_objs = []
    for ref in params["garments"]:
        g_obj = context.resolve(ref)
        _mesh(context, g_obj)
        _require_private_keys(context, g_obj)
        _check_not_linked(g_obj, "cloth_refit_multilayer garment")  # i18n: model-facing staged action refusal label
        extra_objs.append(g_obj)

    all_garments = [obj] + extra_objs
    w_extra = {k: params[k] for k in _ROBUST_WEIGHT_KEYS if k in params}
    for mk in ("transfer_mask", "inpaint_mask"):
        if mk in w_extra and w_extra[mk] is None:
            w_extra[mk] = ""
    try:
        res = run_multilayer_refit(
            all_garments, body_obj, source_body=src_body, armature_obj=arm_obj,
            layer_orders=params["layer_orders"], fabric_presets=params["fabric_presets"],
            align_mode=params["align_mode"], match_rest_pose=params["match_rest_pose"],
            layer_gap_mm=params["layer_gap_mm"], clearance_mm=params.get("clearance_mm"),
            ease_mm=params.get("ease_mm", 0.0), hem_offset_mm=params.get("hem_offset_mm", 0.0),
            pin_groups=params.get("pin_groups") or (), sim_steps=params["sim_steps"],
            variant_seed=params["variant_seed"], self_collision=params["self_collision"],
            transfer_weights=params["transfer_weights"], weight_transfer_mode=params["weight_transfer_mode"],
            weight_smooth_iters=params["weight_smooth_iters"],
            preserve_rigid_islands=params["preserve_rigid_islands"],
            max_bone_influences=params["max_bone_influences"], tag_spring_chains=params["tag_spring_chains"],
            weight_kwargs=w_extra,
        )
    except OverflowError as err:
        raise RefusalError("cloth_refit_multilayer: %s" % err, code="LIMIT_EXCEEDED") from err
    except (ValueError, RuntimeError) as err:
        raise RefusalError("cloth_refit_multilayer: %s" % err, code="VALIDATION") from err

    _update_stage(context)
    writes = {}
    for ref, g_obj in zip(params["garments"], extra_objs):
        _modifier_bound(context, g_obj, prospective=True)
        if not ref.startswith("$"):
            writes[ref] = ["object", "mesh", "modifiers", "vertex_groups", "kind:cloth_refit_multilayer"]  # i18n: staged program mutation token
    _modifier_bound(context, obj, prospective=True)
    extra = {"writes": writes} if writes else {}
    pairs = [
        (operation["target"], obj), (params["body_object"], body_obj),
        (params.get("source_body"), src_body), (params.get("armature"), arm_obj),
        *zip(params["garments"], extra_objs),
    ]
    cleaned = clean_staged_receipt(res, _stage_name_map(context, pairs))
    return _readback(obj, operation, **extra, **cleaned)


def _resolve_multilayer_scene(context, body_name, garment_names):
    scope = card_scene.resolve(context)
    scene, layer = scope.scene, scope.view_layer()
    body = None
    if body_name:
        body = scene.objects.get(body_name)
        if body is None:
            raise ValueError(Text(n_("Target body '{name}' was not found in the active scene"), name=body_name))
    raw_names = (garment_names or "").strip()
    names = []
    if raw_names.startswith("["):
        try:
            parsed = json.loads(raw_names)
            if isinstance(parsed, list):
                names = [str(s) for s in parsed if isinstance(s, str) and s.strip()]
        except ValueError:
            names = []
    if not names and raw_names:
        names = [s.strip() for s in raw_names.split(",") if s.strip()]
    garments = []
    for nm in names:
        go = scene.objects.get(nm)
        if go is None:
            raise ValueError(Text(n_("Garment '{name}' was not found in the active scene"), name=nm))
        garments.append(go)
    if body is None or not garments:
        selected = [o for o in scope.selected() if o.type == "MESH"]
        if body is None and selected:
            body = max(selected, key=score_body_candidate)
        if not garments and body is not None:
            garments = [o for o in selected if o != body]
    if body is None or not garments:
        raise ValueError(Text(n_("Select a target avatar body and at least one garment mesh")))
    scope.take([body] + garments)
    return scope, scene, layer, body, garments


class ANGELO_OT_cloth_refit_multilayer(bpy.types.Operator):
    bl_idname = "angelo.cloth_refit_multilayer"
    bl_label = "Fit Stacked Clothing Layers"
    bl_description = "Simultaneously drape multiple touching garment layers over an avatar with real fabric physics"
    bl_options = {"REGISTER", "UNDO"}

    body_name: bpy.props.StringProperty(name="Target Body", default="")
    garment_names: bpy.props.StringProperty(name="Garments (comma-separated)", default="")
    layer_orders: bpy.props.StringProperty(name="Layer Orders", default="")
    fabric_presets: bpy.props.StringProperty(name="Fabric Presets", default="", options={"SKIP_SAVE"})
    align_mode: bpy.props.StringProperty(name="Placement", default="AUTO")
    match_rest_pose: bpy.props.BoolProperty(name="Match A/T Rest Pose", default=True)
    layer_gap_mm: bpy.props.FloatProperty(name="Layer Gap (mm)", default=1.8, min=0.3, max=12.0)
    sim_steps: bpy.props.IntProperty(name="Physics Steps", default=24, min=0, max=MAX_SIM_SUBSTEPS)
    variant_seed: bpy.props.IntProperty(name="Variant Seed", default=0, min=0, max=999999)
    self_collision: bpy.props.BoolProperty(name="Self-Collision", default=True)
    transfer_weights: bpy.props.BoolProperty(name="Transfer Weights", default=True)
    weight_transfer_mode: bpy.props.StringProperty(name="Weight Mode", default="GEODESIC")
    inpaint_mode: bpy.props.StringProperty(name="Inpaint Mode", default="POINT")
    anatomy_guard: bpy.props.StringProperty(name="Anatomy Guard", default="AUTO")
    weight_smooth_iters: bpy.props.IntProperty(name="Weight Smooth", default=4, min=0, max=20)
    preserve_rigid_islands: bpy.props.BoolProperty(name="Preserve Rigid Trim", default=True)
    max_bone_influences: bpy.props.IntProperty(name="Max Bone Influences", default=4, min=0, max=MAX_BONE_INFLUENCES)
    tag_spring_chains: bpy.props.BoolProperty(name="Tag Spring Hems", default=False)

    def execute(self, context):
        from .cloth_refit_ops import check_readable_meshes, check_writable_targets

        try:
            _scope, _scene, layer, body, garments = _resolve_multilayer_scene(
                context, self.body_name, self.garment_names,
            )
            check_writable_targets(garments)
            check_readable_meshes([body])
            amode = (self.align_mode or "AUTO").strip().upper()
            if amode not in ALIGN_MODES:
                raise ValueError(Text(n_("Unknown align_mode '{mode}'"), mode=amode))
            wmode = (self.weight_transfer_mode or "GEODESIC").strip().upper()
            if wmode not in WEIGHT_TRANSFER_MODES:
                raise ValueError(Text(n_("Unknown weight_transfer_mode '{mode}'"), mode=wmode))
            orders = tuple(int(s.strip()) for s in self.layer_orders.split(",") if s.strip())
            for lo in orders:
                if lo < LAYER_ORDER_MIN or lo > LAYER_ORDER_MAX:
                    raise ValueError(Text(n_("Layer order {lo} out of range [{mn}, {mx}]"), lo=lo, mn=LAYER_ORDER_MIN, mx=LAYER_ORDER_MAX))
            presets = tuple(s.strip().upper() or None for s in self.fabric_presets.split(","))
            for p in presets:
                if p and p != "AUTO" and p not in FABRIC_PRESETS:
                    raise ValueError(Text(n_("Unknown fabric preset '{preset}'"), preset=p))
            w_kw = {"inpaint_mode": self.inpaint_mode, "anatomy_guard": self.anatomy_guard}
            res = run_multilayer_refit(
                garments, body, layer_orders=orders, fabric_presets=presets, align_mode=amode,
                match_rest_pose=self.match_rest_pose, layer_gap_mm=self.layer_gap_mm, sim_steps=self.sim_steps,
                variant_seed=self.variant_seed, self_collision=self.self_collision, transfer_weights=self.transfer_weights,
                weight_transfer_mode=wmode, weight_smooth_iters=self.weight_smooth_iters,
                preserve_rigid_islands=self.preserve_rigid_islands, max_bone_influences=self.max_bone_influences,
                tag_spring_chains=self.tag_spring_chains, weight_kwargs=w_kw,
            )
        except (ValueError, OverflowError, RuntimeError, card_scene.Refused, RefusalError) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_MULTI_RECEIPT.clear()
        _LAST_MULTI_RECEIPT.update(res)
        if layer is not None:
            layer.update()
        prism = res.get("prism") or {}
        prem, pfail = int(prism.get("remaining_intersections", 0)), int(prism.get("failed_layers", 0))
        unverified = (res.get("clearance_verified") is False) or prism.get("status") in ("FAILED", "UNAVAILABLE")
        fb = str(res.get("native_fallback_reason") or "")
        warn = bool(res["post_body_clipped_verts"] > 0 or res["post_inter_layer_clipped_verts"] > 0 or prem > 0 or pfail > 0 or unverified or fb)
        notes = ([rpt_("{count} prism residual", count=prem)] if prem > 0 else []) + ([rpt_("Clearance unverified (failed_layers={count})", count=pfail)] if (unverified or pfail > 0) else []) + ([rpt_("fallback={reason}", reason=fb)] if fb else [])
        msg = rpt_("Fitted {count} layered garments onto '{body}': {b_clip} body clips, {l_clip} inter-layer clips",
                   count=len(garments), body=body.name, b_clip=res["post_body_clipped_verts"], l_clip=res["post_inter_layer_clipped_verts"])
        self.report({"WARNING"} if warn else {"INFO"}, rpt_("{summary} · {details}", summary=msg, details="; ".join(notes)) if notes else msg)
        return {"FINISHED"}


CLASSES = (ANGELO_OT_cloth_refit_multilayer,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
