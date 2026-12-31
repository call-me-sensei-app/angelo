# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender Undoable operators and staged transactional kernel for Procedural Body-Shell Garments."""

import bmesh
import bpy

from . import card_scene, garment_procedural_core as core, garment_sewing_folds as sewing_folds
from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .cloth_fabric_library import FABRIC_PRESETS
from .cloth_refit_ops import check_readable_meshes, check_writable_targets
from .garment_procedural_spec import (
    ANCHOR_PIN_MODES, ATTR_BROKEN_EDGE, BODY_MASK_MOD_NAME, BODY_OCCLUSION_MODES,
    BODY_SHELL_ZONES, FLOOR_MODES, GATHER_MODES, OPENING_SIDES, POCKET_SIDES,
    PROCEDURAL_GARMENT_OPS, SEAM_FINISH_MODES, STITCH_KINDS, TUCK_PATTERNS,
    TUCK_TARGETS, ZIPPER_MODES,
)
from .refusal_codes import RefusalError
from .ui_text import rpt_, n_
from .display_text import Text, error_message

_LAST_PROCEDURAL_RECEIPT = {}


def last_procedural_receipt():
    return dict(_LAST_PROCEDURAL_RECEIPT)


def _check_not_linked(obj, label):
    if obj is None:
        return
    sk = getattr(obj.data, "shape_keys", None) if obj.type == "MESH" else None
    for blk in (obj, obj.data, sk):
        if blk is not None and (blk.library is not None or getattr(blk, "override_library", None) is not None):
            raise RefusalError("%s %r comes from a linked or overridden library" % (label, obj.name), code="UNSUPPORTED")


def _resolve_proc_objs(context, target_name="", body_name="", second_body_name=""):
    scope = card_scene.resolve(context)
    scene, layer = scope.scene, scope.view_layer()
    obj = scene.objects.get(target_name) if target_name else scope.active()
    if obj is None or obj.type != "MESH":
        raise ValueError(Text(n_("Select a garment or character mesh first")))
    others = [o for o in scope.selected() if o.type == "MESH" and o != obj]
    body = scene.objects.get(body_name) if body_name else (others[0] if others else None)
    body2 = scene.objects.get(second_body_name) if second_body_name else (others[1] if len(others) > 1 else None)
    taken = [o for o in (obj, body, body2) if o is not None]
    scope.take(taken)
    return scope, scene, layer, obj, body, body2


def apply_garment_procedural_shell(context, obj, operation):
    """Staged transactional kernel for ``garment_procedural_shell``."""
    params = operation["parameters"]
    op = params["operation"]
    if op == "YARN_WEAVE_INSPECT":
        _mesh(context, obj, readonly=True)
        from .studios.yarn_tailoring import yarn_weave_blender as ywb
        res = ywb.inspect_yarn_weave(obj, scene=context.scene)
        return _readback(obj, operation, procedural_operation=op, **res)
    if op in ("FINISHED_VIEW_INSPECT", "TAILOR_INSPECT"):
        _mesh(context, obj, readonly=True)
        from .studios.tailor.ops import apply_tailor_procedural_op
        res = apply_tailor_procedural_op(context, obj, operation)
        return _readback(obj, operation, target_read_only=True, procedural_operation=op, **res)
    if op == "COSTUME_TRIM_INSPECT":
        _mesh(context, obj, readonly=True)
        from .studios.parametric_character import anchors as _bary, costume_trims as ctr
        res = ctr.inspect_costume_trims(
            obj, host_name=_bary.resolve_live_name(context, obj),
            scenes=(context.scene, getattr(context, "live_scene", None)),
        )
        return _readback(obj, operation, target_read_only=True, procedural_operation=op, **res)
    _mesh(context, obj, topology=(op == "MULTI_TIER_SKIRT"))
    _check_not_linked(obj, "garment_procedural_shell target")  # i18n: model-facing staged action refusal label
    body = context.resolve(params["body_object"]) if params.get("body_object") is not None else None
    if body is not None:
        _mesh(context, body, readonly=True)
    garment_ref = context.resolve(params["garment_object"]) if params.get("garment_object") is not None else None
    if garment_ref is not None:
        _mesh(context, garment_ref, readonly=True)
    body2 = context.resolve(params["target_body_object"]) if params.get("target_body_object") is not None else None
    if body2 is not None:
        _mesh(context, body2, readonly=True)

    stage_scene = context.scene
    temp_objs = []
    try:
        if op == "EXTRACT_BODY_SHELL":
            if body is None or body == obj:
                raise RefusalError(
                    "EXTRACT_BODY_SHELL requires a separate destination garment target and a distinct body_object so the avatar body mesh is never overwritten in place.",
                    code="VALIDATION",
                )
            res = core.extract_body_shell(body, stage_scene, zones=params["zones"], offset_mm=params["offset_mm"], smooth_iters=params["smooth_iters"])
            sh_obj = res.pop("shell_object")
            temp_objs.append(sh_obj)
            bm_copy = bmesh.new()
            bm_copy.from_mesh(sh_obj.data)
            from . import mesh_transform
            mesh_transform.bake(bm_copy, obj.matrix_world.inverted())
            bm_copy.to_mesh(obj.data)
            bm_copy.free()
            obj.data.update()
        elif op == "RETARGET_BODY_SHAPE":
            res = core.retarget_garment_to_body(obj, body, body2, sample_by=params["sample_by"], blend_factor=params["blend_factor"])
        elif op == "EDGE_GROW":
            res = core.edge_grow_garment(obj, opening=params["opening"], iterations=params["iterations"], extrude_mm=params["extrude_mm"], radial_scale=params["radial_scale"], curve_profile=params["curve_profile"])
        elif op == "RUFFLE_WAVE_HEM":
            res = core.apply_ruffle_wave_hem(obj, opening=params["opening"], frequency=params["frequency"], amplitude_mm=params["amplitude_mm"], squareness=params["squareness"])
        elif op == "SEW_GATHER_FOLDS":
            res = sewing_folds.apply_sew_gather_folds(
                obj, stage_scene, body_obj=body, garment_object=garment_ref,
                gather_mode=params["gather_mode"], opening=params["opening"],
                tuck_target=params.get("tuck_target", "OPENING"),
                tuck_vertex_group=params.get("tuck_vertex_group") or "",
                gather_ratio=params["gather_ratio"], panel_length_mm=params["panel_length_mm"],
                panel_resolution_mm=params.get("panel_resolution_mm"),
                radial_scale=params["radial_scale"], iterations=params["iterations"],
                tuck_pattern=params["tuck_pattern"], tuck_bias=params["tuck_bias"],
                seam_finish=params.get("seam_finish", "AUTO"),
                anchor_pin_mode=params.get("anchor_pin_mode", "ANCHOR_ISLAND"),
                simulate_gather=params["simulate_gather"], sim_frames=params["sim_frames"],
                stitch_stiffness=params.get("stitch_stiffness", 1800.0),
                remove_loose_edges=params.get("remove_loose_edges"),
                has_floor=params.get("has_floor", "AUTO"), fabric_preset=params["fabric_preset"],
                track_id=context.track_id, view_layer=context.view_layer,
            )
            if obj.data.shape_keys is not None:
                context.track_id(obj.data.shape_keys)
        elif op == "ADD_ZIPPER":
            res = core.apply_functional_zipper(
                obj, stage_scene, mode=params["zipper_mode"], zipper_open=params["zipper_open"],
                open_max_width_mm=params["open_max_width_mm"], outward_tilt_deg=params["outward_tilt_deg"],
                join_zipper_mesh=True,
            )
            if obj.data.shape_keys is not None:
                context.track_id(obj.data.shape_keys)
        elif op == "BROKEN_AND_THREAD":
            res = core.apply_broken_and_thread(obj, mode=params["distress_mode"], seed=params["seed"], noise_scale=params["noise_scale"], threshold=params["threshold"], thread_count=params["thread_count"], delete_flying=params["delete_flying"])
        elif op in ("ADD_POCKET", "SEAM_STITCH_ARRAY"):
            res = core.add_procedural_pocket_and_stitches(obj, op_kind=op, side=params["pocket_side"], width_mm=params["pocket_width_mm"], height_mm=params["pocket_height_mm"], spacing_mm=params["spacing_mm"], stitch_kind=params["stitch_kind"])
        elif op == "HIDE_COVERED_BODY":
            cover = garment_ref or body
            if cover is None or cover == obj:
                raise RefusalError(
                    "HIDE_COVERED_BODY requires garment_object (covering clothing mesh) distinct from the target body mesh.",
                    code="VALIDATION",
                )
            res = core.hide_or_push_covered_body(obj, cover, mode=params["occlusion_mode"], margin_mm=params["margin_mm"], track_id=context.track_id)
        elif op == "STORE_MATERIAL_ATTR":
            res = core.store_attribute_for_material(obj, params.get("attr_name") or ATTR_BROKEN_EDGE, blur_iters=params["blur_iters"], track_id=context.track_id)
        elif op == "YARN_WEAVE_ADD":
            from .studios.yarn_tailoring import yarn_weave_blender as ywb
            from .studios.yarn_tailoring.spec import DEFAULT_YARN_SEED
            pub_name = context.public_name(obj) if hasattr(context, "public_name") else obj.name
            res = ywb.attach_yarn_weave_to_object(
                obj, stage_scene, weave_pattern=params.get("weave_pattern", "TWILL_2_2"),
                warp_spacing_mm=params.get("warp_spacing_mm"), weft_spacing_mm=params.get("weft_spacing_mm"),
                yarn_radius_mm=params.get("yarn_radius_mm"), crimp_mm=params.get("crimp_mm"),
                ply_twist=params.get("ply_twist", 0.25), slub_variation=params.get("slub_variation", 0.12),
                coverage=params.get("coverage", "FULL"), roi_uv_center=params.get("roi_uv_center"),
                roi_size_mm=params.get("roi_size_mm", 80.0), warp_color=params.get("warp_color", [0.07, 0.10, 0.22, 1.0]),
                weft_color=params.get("weft_color", [0.09, 0.12, 0.26, 1.0]), hem_stripes=params.get("hem_stripes", 0),
                stripe_width_mm=params.get("stripe_width_mm", 8.0), stripe_offset_mm=params.get("stripe_offset_mm", 18.0),
                stripe_color=params.get("stripe_color", [0.94, 0.94, 0.96, 1.0]), plaid_pitch_mm=params.get("plaid_pitch_mm", 0.0),
                fuzz_density=params.get("fuzz_density", 0.0), fuzz_length_mm=params.get("fuzz_length_mm", 1.2),
                render_mode=params.get("render_mode", "CURVES"), tube_sides=params.get("tube_sides", 6),
                viewport_preview_stride=params.get("viewport_preview_stride", 2), max_points=params.get("max_points", 250000),
                uv_map=params.get("uv_map") or "", seed=params.get("seed", DEFAULT_YARN_SEED),
                track_id=context.track_id, defer_to_commit=True, public_host_name=pub_name,
            )
        elif op == "YARN_WEAVE_REMOVE":
            import json
            from .studios.yarn_tailoring.spec import YARN_WEAVE_META_PROP, YARN_WEAVE_PENDING_PROP
            pub_name = context.public_name(obj) if hasattr(context, "public_name") else obj.name
            had_weave = bool(YARN_WEAVE_META_PROP in obj.data)
            obj.data[YARN_WEAVE_PENDING_PROP] = json.dumps({"_remove": True})
            if YARN_WEAVE_META_PROP in obj.data:
                del obj.data[YARN_WEAVE_META_PROP]
            res = {"host_object": pub_name, "removed": had_weave, "deferred": True}
        elif op in ("MULTI_TIER_SKIRT", "COSTUME_TRIM_ADD", "COSTUME_TRIM_REMOVE"):
            from .studios.parametric_character.ops import dispatch_procedural_parametric_op
            res = dispatch_procedural_parametric_op(context, stage_scene, obj, body, op, params)
        elif op in (
            "FINISHED_VIEW_BUILD", "FINISHED_VIEW_REMOVE", "SEAM_ALLOWANCE_SET",
            "TOPSTITCH_ADD", "TOPSTITCH_REMOVE", "TRIM_TACK_ADD", "TRIM_TACK_REMOVE",
        ):
            from .studios.tailor.ops import apply_tailor_procedural_op
            res = apply_tailor_procedural_op(context, obj, operation, body=body)
        else:
            res = core.compute_garment_factor_masks(obj)
    except ValueError as err:
        raise RefusalError("garment_procedural_shell: %s" % err, code="VALIDATION") from err
    finally:
        for tmp in temp_objs:
            m = tmp.data if tmp is not None else None
            try:
                bpy.data.objects.remove(tmp, do_unlink=True)
            except ReferenceError:
                pass
            if m is not None and m.users == 0:
                try:
                    bpy.data.meshes.remove(m)
                except ReferenceError:
                    pass

    _update_stage(context)
    return _readback(obj, operation, procedural_operation=op, **res)


def install_pending_procedural_modifiers(live_scene, undo_journal=None):
    """Post-commit hook: attach deferred ``Angelo_HideCoveredBody`` GeoNodes with full rollback."""
    installed = []
    for obj in list(live_scene.objects):
        if obj.type != "MESH" or obj.data is None or "_angelo_pending_hide_body_mod" not in obj.data:
            continue
        del obj.data["_angelo_pending_hide_body_mod"]
        prev_ng = obj.modifiers[BODY_MASK_MOD_NAME].node_group if BODY_MASK_MOD_NAME in obj.modifiers else None
        _mod, new_ng = core.attach_hide_body_geonodes(obj)
        installed.append(obj.name)
        if undo_journal is not None:
            def _rollback(target=obj, old_ng=prev_ng, created_ng=new_ng):
                m = target.modifiers.get(BODY_MASK_MOD_NAME)
                if old_ng is not None:
                    if m is None:
                        m = target.modifiers.new(BODY_MASK_MOD_NAME, "NODES")
                    m.node_group = old_ng
                elif m is not None:
                    target.modifiers.remove(m)
                if created_ng is not None and created_ng.users == 0:
                    bpy.data.node_groups.remove(created_ng)
            undo_journal.append(_rollback)
    return installed


class ANGELO_OT_garment_procedural_shell(bpy.types.Operator):
    """Run procedural pattern-free garment authoring (Body Shell, Retarget, Edge Grow, Ruffle, Zipper, Rips, Pockets, Body Occlusion)"""

    bl_idname = "angelo.garment_procedural_shell"
    bl_label = "Procedural Garment Shell & Details"
    bl_description = "Extract procedural body shells, retarget across bodies, grow hems, add zippers, rips, pockets, or hide covered body faces"
    bl_options = {"REGISTER", "UNDO"}

    target_name: bpy.props.StringProperty(name="Target Mesh", default="")
    body_name: bpy.props.StringProperty(name="Body Mesh", default="")
    garment_name: bpy.props.StringProperty(name="Second Garment Mesh", default="", description="Optional second garment/skirt mesh to bridge in BRIDGE_RIMS")
    target_body_name: bpy.props.StringProperty(name="Target Body Mesh", default="")
    operation: bpy.props.EnumProperty(name="Operation", items=[(o, o.replace("_", " ").title(), "Procedural garment step") for o in PROCEDURAL_GARMENT_OPS], default="EXTRACT_BODY_SHELL")
    zone: bpy.props.EnumProperty(name="Body Zone", items=[(z, z.replace("_", " ").title(), "Avatar body shell zone") for z in BODY_SHELL_ZONES], default="TORSO")
    opening: bpy.props.EnumProperty(name="Opening", items=[(s, s.replace("_", " ").title(), "Opening boundary direction in world space") for s in OPENING_SIDES], default="BOTTOM")
    zipper_mode: bpy.props.EnumProperty(name="Zipper Mode", items=[(z, z.replace("_", " ").title(), "Functional or static zipper") for z in ZIPPER_MODES], default="REAL_ZIPPER")
    zipper_open: bpy.props.FloatProperty(name="Zipper Open", default=0.35, min=0.0, max=1.0)
    pocket_side: bpy.props.EnumProperty(name="Pocket Side", items=[(p, p.replace("_", " ").title(), "Garment pocket placement") for p in POCKET_SIDES], default="LEFT_CHEST")
    stitch_kind: bpy.props.EnumProperty(name="Detail Kind", items=[(s, s.replace("_", " ").title(), "Surface stitch detail type") for s in STITCH_KINDS], default="STITCH")
    occlusion_mode: bpy.props.EnumProperty(name="Occlusion Mode", items=[(m, m.replace("_", " ").title(), "Covered-body hiding method") for m in BODY_OCCLUSION_MODES], default="MASK_GEONODES")
    offset_mm: bpy.props.FloatProperty(name="Offset (mm)", default=5.0, min=0.5, max=40.0)
    iterations: bpy.props.IntProperty(name="Grow Rings", default=10, min=1, max=28)
    gather_mode: bpy.props.EnumProperty(name="Gather Mode", items=[
        ("AUTO", "Auto", "Detect 2-island rim bridge, tuck selection, or add gathered skirt"),
        ("SKIRT_GATHER", "Skirt Gather", "Generate wider gathered skirt/panel and sew it to the rim"),
        ("BRIDGE_RIMS", "Bridge Rims", "Sew two detached garment rims together"),
        ("SURFACE_TUCKS", "Surface Tucks", "Insert pinch/ruching sewing tucks along a band or selection"),
    ], default="AUTO")
    tuck_target: bpy.props.EnumProperty(name="Tuck Target", items=[
        ("OPENING", "Opening Rim", "Place tucks around the chosen opening boundary"),
        ("MID_BAND", "Mid Band", "Place tucks around the mid-height ring (waist/sleeve)"),
        ("SELECTION", "Selection", "Place tucks along Edit-Mode selected vertices"),
        ("VERTEX_GROUP", "Vertex Group", "Place tucks along a named vertex group"),
    ], default="OPENING")
    tuck_vertex_group: bpy.props.StringProperty(name="Tuck Vertex Group", default="")
    gather_ratio: bpy.props.FloatProperty(name="Gather Ratio", default=1.8, min=1.05, max=3.0)
    panel_length_mm: bpy.props.FloatProperty(name="Panel Length (mm)", default=340.0, min=30.0, max=1400.0)
    panel_resolution_mm: bpy.props.FloatProperty(name="Resolution (mm, 0=Auto)", default=0.0, min=0.0, max=60.0)
    radial_scale: bpy.props.FloatProperty(name="Hem Flare", default=1.12, min=0.7, max=1.8)
    tuck_pattern: bpy.props.EnumProperty(name="Tuck Pattern", items=[
        ("RADIAL", "Natural Gather", "Even radial rim sewing springs"),
        ("STAGGERED_TUCKS", "Staggered Tucks", "Alternating soft tuck threads for organic pleats"),
        ("DIRECTIONAL_PLEATS", "Directional Pleats", "One-sided fold pulls for knife pleats"),
    ], default="STAGGERED_TUCKS")
    tuck_bias: bpy.props.FloatProperty(name="Tuck Bias", default=0.35, min=0.0, max=1.0)
    seam_finish: bpy.props.EnumProperty(name="Seam Finish", items=[
        ("AUTO", "Auto", "Bridge seam faces on simulated gathers; keep threads if unstaged"),
        ("BRIDGE_FACES", "Bridge Seam Faces", "Stitch gathered rim into one watertight mesh then clean threads"),
        ("KEEP_THREADS", "Keep Threads", "Keep tagged sewing edges for Edit Mode or Live Drape"),
        ("REMOVE", "Remove Threads", "Delete tagged sewing edges without bridging faces"),
    ], default="AUTO")
    anchor_pin_mode: bpy.props.EnumProperty(name="Anchor Pinning", items=[(m, m.replace("_", " ").title(), "Bodice/anchor pin protection mode") for m in ANCHOR_PIN_MODES], default="ANCHOR_ISLAND")
    simulate_gather: bpy.props.BoolProperty(name="Simulate Gather", default=True)
    sim_frames: bpy.props.IntProperty(name="Sim Frames", default=18, min=4, max=120)
    stitch_stiffness: bpy.props.FloatProperty(name="Stitch Stiffness", default=1800.0, min=100.0, max=6000.0)
    has_floor: bpy.props.EnumProperty(name="Floor", items=[(m, m.title(), "World z=0 floor collision") for m in FLOOR_MODES], default="AUTO")
    fabric_preset: bpy.props.EnumProperty(name="Fabric", items=[("AUTO", "Auto", "Saved fabric or Cotton Poplin")] + [(f, f.replace("_", " ").title(), "Real-world fabric preset") for f in FABRIC_PRESETS], default="AUTO", options={"SKIP_SAVE"})  # i18n: dynamic FABRIC_PRESETS enum items
    weave_pattern: bpy.props.EnumProperty(name="Weave Pattern", items=[
        ("TWILL_2_2", "2/2 Twill", "Balanced diagonal uniform twill"),
        ("PLAIN", "Plain Weave", "Classic 1/1 tabby weave"),
        ("TWILL_3_1", "3/1 Twill", "Denim steep twill"),
        ("SATIN_4", "4-Harness Satin", "Smooth 4-end broken-twill satin"),
        ("BASKET_2_2", "2x2 Basket", "Paired warp & weft basketweave"),
        ("JERSEY_KNIT", "Jersey Knit", "Interlocking knitted loop courses"),
        ("RIB_KNIT", "Rib Knit", "Alternating knit/purl rib columns"),
    ], default="TWILL_2_2")
    yarn_coverage: bpy.props.EnumProperty(name="Yarn Coverage", items=[
        ("FULL", "Full Garment", "Cover the full garment UV"),
        ("ROI_PATCH", "Macro ROI Patch", "Sub-millimeter close-up patch"),
    ], default="FULL")
    yarn_render_mode: bpy.props.EnumProperty(name="Yarn Render Mode", items=[
        ("CURVES", "Curves (Hair)", "Lightweight render-time hair curves"),
        ("TUBE_MESH", "3D Tubes", "Real swept 3D tube mesh"),
    ], default="CURVES")
    hem_stripes: bpy.props.IntProperty(name="Hem Stripes", default=0, min=0, max=6)
    fuzz_density: bpy.props.FloatProperty(name="Micro-Fuzz", default=0.0, min=0.0, max=1.0)
    fv_smoothness: bpy.props.IntProperty(name="Smoothness", default=1, min=0, max=3)
    fv_thickness_mm: bpy.props.FloatProperty(name="Thickness (mm)", default=2.0, min=0.0, max=15.0)
    fv_plies: bpy.props.IntProperty(name="Plies", default=1, min=1, max=4)
    fv_seam_lines: bpy.props.BoolProperty(name="Seam Grooves", default=True)
    fv_seam_groove_mm: bpy.props.FloatProperty(name="Groove (mm)", default=0.8, min=0.0, max=4.0)
    fv_piping_mm: bpy.props.FloatProperty(name="Piping (mm)", default=0.0, min=0.0, max=6.0)
    fv_stitch_dents: bpy.props.FloatProperty(name="Stitch Dents", default=0.5, min=0.0, max=1.0)
    fv_handmade: bpy.props.FloatProperty(name="Handmade", default=0.0, min=0.0, max=1.0)
    fv_closure_tol_m: bpy.props.FloatProperty(name="Closure Tol (m)", default=0.015, min=0.0005, max=0.1)
    fv_lining_material: bpy.props.StringProperty(name="Lining Material", default="")
    fv_facing_group: bpy.props.StringProperty(name="Facing Group", default="")
    fv_edge_material: bpy.props.StringProperty(name="Edge Material", default="")
    seam_id: bpy.props.StringProperty(name="Seam ID", default="default")
    allowance_mode: bpy.props.StringProperty(name="Allowance Mode", default="PRESSED_OPEN")
    allowance_width_mm: bpy.props.FloatProperty(name="Allowance Width (mm)", default=12.0, min=2.0, max=45.0)
    allowance_side: bpy.props.StringProperty(name="Allowance Side", default="BOTH")
    topstitch_id: bpy.props.StringProperty(name="Topstitch ID", default="topstitch_1")
    tack_id: bpy.props.StringProperty(name="Tack ID", default="tack_1")
    tack_kind: bpy.props.StringProperty(name="Tack Kind", default="BUTTON")
    tack_anchor_tri: bpy.props.IntProperty(name="Anchor Tri", default=0, min=0)

    def draw(self, _context):
        lay = self.layout
        lay.prop(self, "operation")
        op = self.operation
        if op == "SEW_GATHER_FOLDS":
            for p in ("gather_mode", "opening", "tuck_pattern", "gather_ratio", "tuck_bias", "seam_finish", "anchor_pin_mode", "simulate_gather"):
                lay.prop(self, p)
            if self.gather_mode in ("AUTO", "SKIRT_GATHER"):
                for p in ("panel_length_mm", "panel_resolution_mm", "radial_scale"):
                    lay.prop(self, p)
            elif self.gather_mode == "SURFACE_TUCKS":
                lay.prop(self, "tuck_target")
                if self.tuck_target == "VERTEX_GROUP":
                    lay.prop(self, "tuck_vertex_group")
            if self.simulate_gather:
                for p in ("sim_frames", "stitch_stiffness", "has_floor", "fabric_preset"):
                    lay.prop(self, p)
        elif op == "EXTRACT_BODY_SHELL":
            lay.prop(self, "zone"); lay.prop(self, "offset_mm")
        elif op == "EDGE_GROW":
            lay.prop(self, "opening"); lay.prop(self, "iterations")
        elif op == "RUFFLE_WAVE_HEM":
            lay.prop(self, "opening")
        elif op == "ADD_ZIPPER":
            lay.prop(self, "zipper_mode"); lay.prop(self, "zipper_open")
        elif op in ("ADD_POCKET", "SEAM_STITCH_ARRAY"):
            lay.prop(self, "pocket_side"); lay.prop(self, "stitch_kind")
        elif op == "HIDE_COVERED_BODY":
            lay.prop(self, "occlusion_mode")
        elif op == "YARN_WEAVE_ADD":
            for p in ("weave_pattern", "yarn_coverage", "yarn_render_mode", "hem_stripes", "fuzz_density"):
                lay.prop(self, p)

    def execute(self, context):
        try:
            _scope, scene, layer, obj, body, body2 = _resolve_proc_objs(context, self.target_name, self.body_name, self.target_body_name)
            op = self.operation
            if op == "EXTRACT_BODY_SHELL":
                check_readable_meshes([obj])
                res = core.extract_body_shell(obj, scene, zones=(self.zone,), offset_mm=self.offset_mm)
            elif op == "RETARGET_BODY_SHAPE":
                check_writable_targets([obj])
                check_readable_meshes([o for o in (body, body2) if o is not None])
                res = core.retarget_garment_to_body(obj, body, body2)
            elif op == "EDGE_GROW":
                check_writable_targets([obj])
                res = core.edge_grow_garment(obj, opening=self.opening, iterations=self.iterations)
            elif op == "RUFFLE_WAVE_HEM":
                check_writable_targets([obj])
                res = core.apply_ruffle_wave_hem(obj, opening=self.opening)
            elif op == "SEW_GATHER_FOLDS":
                check_writable_targets([obj])
                g2 = scene.objects.get(self.garment_name) if self.garment_name else None
                if body is not None:
                    check_readable_meshes([body])
                if g2 is not None and g2 != obj:
                    check_readable_meshes([g2])
                res = sewing_folds.apply_sew_gather_folds(
                    obj, scene, body_obj=body, garment_object=g2, gather_mode=self.gather_mode,
                    opening=self.opening, tuck_target=self.tuck_target, tuck_vertex_group=self.tuck_vertex_group,
                    gather_ratio=self.gather_ratio, panel_length_mm=self.panel_length_mm,
                    panel_resolution_mm=(self.panel_resolution_mm if self.panel_resolution_mm > 0.0 else None),
                    radial_scale=self.radial_scale, iterations=self.iterations,
                    tuck_pattern=self.tuck_pattern, tuck_bias=self.tuck_bias, seam_finish=self.seam_finish,
                    anchor_pin_mode=self.anchor_pin_mode, simulate_gather=self.simulate_gather,
                    sim_frames=self.sim_frames, stitch_stiffness=self.stitch_stiffness, has_floor=self.has_floor,
                    fabric_preset=(None if self.fabric_preset == "AUTO" else self.fabric_preset),
                    view_layer=layer,
                )
            elif op == "ADD_ZIPPER":
                check_writable_targets([obj])
                res = core.apply_functional_zipper(obj, scene, mode=self.zipper_mode, zipper_open=self.zipper_open)
            elif op == "BROKEN_AND_THREAD":
                check_writable_targets([obj])
                res = core.apply_broken_and_thread(obj)
            elif op in ("ADD_POCKET", "SEAM_STITCH_ARRAY"):
                check_writable_targets([obj])
                res = core.add_procedural_pocket_and_stitches(obj, op_kind=op, side=self.pocket_side, stitch_kind=self.stitch_kind)
            elif op == "HIDE_COVERED_BODY":
                target_body = body or obj
                cover_garment = obj if body is not None else None
                if cover_garment is None:
                    raise ValueError(Text(n_("Select both body mesh and covering garment mesh")))
                check_writable_targets([target_body])
                check_readable_meshes([cover_garment])
                res = core.hide_or_push_covered_body(target_body, cover_garment, mode=self.occlusion_mode)
            elif op == "STORE_MATERIAL_ATTR":
                check_writable_targets([obj])
                res = core.store_attribute_for_material(obj)
            elif op == "YARN_WEAVE_ADD":
                check_writable_targets([obj])
                from .studios.yarn_tailoring import yarn_weave_blender as ywb
                res = ywb.attach_yarn_weave_to_object(
                    obj, scene, weave_pattern=self.weave_pattern, coverage=self.yarn_coverage,
                    render_mode=self.yarn_render_mode, hem_stripes=self.hem_stripes, fuzz_density=self.fuzz_density,
                )
            elif op == "YARN_WEAVE_REMOVE":
                check_writable_targets([obj])
                from .studios.yarn_tailoring import yarn_weave_blender as ywb
                res = ywb.remove_yarn_weave_from_object(obj, scene=scene)
            elif op == "YARN_WEAVE_INSPECT":
                check_readable_meshes([obj])
                from .studios.yarn_tailoring import yarn_weave_blender as ywb
                res = ywb.inspect_yarn_weave(obj, scene=scene)
            elif op in ("MULTI_TIER_SKIRT", "COSTUME_TRIM_ADD", "COSTUME_TRIM_INSPECT", "COSTUME_TRIM_REMOVE"):
                from .studios.parametric_character.ops import execute_direct_procedural_parametric_op
                res = execute_direct_procedural_parametric_op(op, obj, body, scene, self)
            elif op in (
                "FINISHED_VIEW_BUILD", "FINISHED_VIEW_REMOVE", "FINISHED_VIEW_INSPECT",
                "SEAM_ALLOWANCE_SET", "TOPSTITCH_ADD", "TOPSTITCH_REMOVE",
                "TRIM_TACK_ADD", "TRIM_TACK_REMOVE", "TAILOR_INSPECT",
            ):
                if op in ("FINISHED_VIEW_INSPECT", "TAILOR_INSPECT"):
                    check_readable_meshes([obj])
                else:
                    check_writable_targets([obj])
                from .studios.tailor.ops import apply_tailor_procedural_op
                tp = {
                    "operation": op, "fv_smoothness": self.fv_smoothness, "fv_thickness_mm": self.fv_thickness_mm,
                    "fv_plies": self.fv_plies, "fv_seam_lines": self.fv_seam_lines, "fv_seam_groove_mm": self.fv_seam_groove_mm,
                    "fv_piping_mm": self.fv_piping_mm, "fv_stitch_dents": self.fv_stitch_dents, "fv_handmade": self.fv_handmade,
                    "fv_closure_tol_m": self.fv_closure_tol_m, "fv_lining_material": self.fv_lining_material,
                    "fv_facing_group": self.fv_facing_group, "fv_edge_material": self.fv_edge_material,
                    "seam_id": self.seam_id, "allowance_mode": self.allowance_mode, "allowance_width_mm": self.allowance_width_mm,
                    "allowance_side": self.allowance_side, "topstitch_id": self.topstitch_id,
                    "tack_id": self.tack_id, "tack_kind": self.tack_kind, "tack_anchor_tri": self.tack_anchor_tri,
                }
                res = apply_tailor_procedural_op(context, obj, {"parameters": tp}, body=body)
            elif op == "COMPUTE_FACTORS":
                check_writable_targets([obj])
                res = core.compute_garment_factor_masks(obj)
            else:
                raise ValueError(f"Unsupported procedural garment operation: {op!r}")
            if layer is not None:
                layer.update()
        except (ValueError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        clean = {k: v for k, v in res.items() if not isinstance(v, bpy.types.Object)}
        _LAST_PROCEDURAL_RECEIPT.clear()
        _LAST_PROCEDURAL_RECEIPT.update(clean)
        self.report({"INFO"}, rpt_("Procedural garment '{op}' completed", op=self.operation))
        return {"FINISHED"}


CLASSES = (ANGELO_OT_garment_procedural_shell,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
