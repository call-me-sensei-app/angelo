# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Garment Studio Undoable Blender operators (thin wrappers over ``garment_studio_pipeline``)."""

import bpy

from . import card_scene
from .cloth_fabric_library import FABRIC_PRESETS
from .cloth_refit_ops import check_readable_meshes, check_writable_targets
from .cloth_refit_spec import MAX_SIM_SUBSTEPS
from .cloth_refit_weights import find_body_armature
from .garment_studio_pipeline import (  # noqa: F401
    apply_garment_trim_and_shade,
    create_pattern_garment_obj,
    finalize_garment_quads,
    sew_and_drape_garment,
)
from .garment_studio_spec import (
    DEFAULT_STUDIO_SIM_STEPS,
    GARMENT_BLOCKS,
    HARDWARE_MODES,
    SIZE_GRADING_PRESETS,
    STYLIZED_FOLD_MODES,
)
from .garment_stylized_folds import apply_stylized_folds
from .garment_undersleeve import bake_arm_raise_sleeve_correctives, generate_undersleeve
from .ui_text import rpt_, n_
from .display_text import Text, error_message

_LAST_STUDIO_RECEIPT = {}


def last_studio_receipt():
    """Return a copy of the most recent Garment Studio operator receipt."""
    return dict(_LAST_STUDIO_RECEIPT)


def _resolve_body(context, body_name):
    scope = card_scene.resolve(context)
    scene, layer = scope.scene, scope.view_layer()
    body = scene.objects.get(body_name) if body_name else None
    if body is None:
        sel = [o for o in scope.selected() if o.type == "MESH"]
        if sel:
            rigged = [o for o in sel if find_body_armature(o) is not None]
            body = rigged[0] if rigged else max(sel, key=lambda o: float(o.dimensions[2]))
    if body is None or body.type != "MESH":
        raise ValueError(Text(n_("Select an avatar body mesh in the active scene")))
    scope.take([body])
    return scope, scene, layer, body


class ANGELO_OT_garment_pattern_create(bpy.types.Operator):
    bl_idname = "angelo.garment_pattern_create"
    bl_label = "Draft Tailored Garment Pattern"
    bl_description = "Generate a clean all-quad 2D+3D tailored garment pattern around the selected avatar body"
    bl_options = {"REGISTER", "UNDO"}

    body_name: bpy.props.StringProperty(name="Target Body", default="")
    garment_name: bpy.props.StringProperty(name="Garment Name", default="Tailored Garment")
    block: bpy.props.StringProperty(name="Pattern Block", default="FITTED_TEE")
    fabric_preset: bpy.props.StringProperty(name="Fabric Preset", default="")
    pleat_count: bpy.props.IntProperty(name="Pleat Count", default=0, min=0, max=32)
    pleat_style: bpy.props.StringProperty(name="Pleat Style", default="AUTO")
    pleat_depth_ratio: bpy.props.FloatProperty(name="Pleat Depth Ratio", default=0.55, min=0.15, max=0.95)
    quad_density_cm: bpy.props.FloatProperty(name="Quad Density (cm)", default=2.8, min=0.5, max=6.0)
    size_preset: bpy.props.StringProperty(name="Size Preset", default="AVATAR_FIT")
    tier_preset: bpy.props.StringProperty(name="Tier Preset", default="NONE")
    tier_count: bpy.props.IntProperty(name="Tier Count", default=0, min=0, max=5)
    tier_radial_gap_mm: bpy.props.FloatProperty(name="Tier Gap (mm)", default=8.0, min=3.0, max=25.0)

    def execute(self, context):
        try:
            _scope, scene, layer, body = _resolve_body(context, self.body_name)
            check_readable_meshes([body])
            blk = self.block.strip().upper() or "FITTED_TEE"
            if blk not in GARMENT_BLOCKS:
                raise ValueError("Unknown block %r" % blk)
            fab = self.fabric_preset.strip().upper() or None
            if fab is not None and fab not in FABRIC_PRESETS:
                raise ValueError("Unknown fabric_preset %r" % fab)
            sz = self.size_preset.strip().upper() or "AVATAR_FIT"
            if sz not in SIZE_GRADING_PRESETS:
                raise ValueError("Unknown size_preset %r" % sz)
            tp = self.tier_preset.strip().upper() or "NONE"
            if blk == "PLEATED_SKIRT" and (tp != "NONE" or self.tier_count > 1):
                from .studios.parametric_character.multitier_skirt import build_multitier_skirt_object
                obj, rec = build_multitier_skirt_object(
                    body, scene, name=self.garment_name or "MultiTier_Pleated_Skirt",
                    tier_preset=tp, tier_count=(self.tier_count if self.tier_count > 1 else None),
                    pleat_count=(self.pleat_count if self.pleat_count > 0 else 12),
                    pleat_style=("KNIFE" if self.pleat_style in ("", "AUTO") else self.pleat_style),
                    pleat_depth_ratio=self.pleat_depth_ratio,
                    tier_radial_gap_mm=self.tier_radial_gap_mm, fabric_preset=fab,
                )
                rec.setdefault("quads", rec.get("faces", 0))
                rec.setdefault("tri_count", rec.get("faces", 0) * 2)
            else:
                obj, rec = create_pattern_garment_obj(
                    body, name=self.garment_name or blk.title(), block=blk,
                    fabric_preset=fab,
                    pleat_count=(self.pleat_count if self.pleat_count > 0 else None),
                    pleat_style=self.pleat_style or "AUTO",
                    pleat_depth_ratio=self.pleat_depth_ratio,
                    quad_density_cm=self.quad_density_cm, size_preset=sz, collection=scene.collection,
                )
            if layer is not None:
                layer.objects.active = obj
                layer.update()
        except (ValueError, OverflowError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_STUDIO_RECEIPT.clear()
        _LAST_STUDIO_RECEIPT.update(rec)
        self.report({"INFO"}, rpt_("Drafted '{name}' ({quads} quads, {tris} tris)", name=obj.name, quads=rec["quads"], tris=rec["tri_count"]))
        return {"FINISHED"}


class ANGELO_OT_garment_sew_drape(bpy.types.Operator):
    bl_idname = "angelo.garment_sew_drape"
    bl_label = "Sew & Drape Garment"
    bl_description = "Sew pattern seam pairs and drape garment with real textile physics and anti-leak weights"
    bl_options = {"REGISTER", "UNDO"}

    garment_name: bpy.props.StringProperty(name="Garment", default="")
    body_name: bpy.props.StringProperty(name="Target Body", default="")
    fabric_preset: bpy.props.StringProperty(name="Fabric Preset", default="")
    sim_steps: bpy.props.IntProperty(name="Physics Steps", default=DEFAULT_STUDIO_SIM_STEPS, min=0, max=MAX_SIM_SUBSTEPS)
    tag_spring_chains: bpy.props.BoolProperty(name="Tag Spring Hems", default=False)

    def execute(self, context):
        try:
            scope, scene, layer, body = _resolve_body(context, self.body_name)
            garment = scene.objects.get(self.garment_name) if self.garment_name else None
            if garment is None:
                garment = next((o for o in scope.selected() if o.type == "MESH" and o != body), None)
            if garment is None:
                raise ValueError(Text(n_("Select a garment mesh and an avatar body mesh")))
            scope.take([garment])
            check_writable_targets([garment])
            check_readable_meshes([body])
            fab = self.fabric_preset.strip().upper() or None
            if fab is not None and fab not in FABRIC_PRESETS:
                raise ValueError("Unknown fabric_preset %r" % fab)
            rec = sew_and_drape_garment(
                garment, body, fabric_preset=fab,
                sim_steps=self.sim_steps, tag_spring_chains=self.tag_spring_chains,
            )
            if layer is not None:
                layer.update()
        except (ValueError, OverflowError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_STUDIO_RECEIPT.clear()
        _LAST_STUDIO_RECEIPT.update(rec)
        prism = rec.get("prism") or {}
        prem, pfail = int(prism.get("remaining_intersections", 0)), int(prism.get("failed_layers", 0))
        unverified = (rec.get("clearance_verified") is False) or prism.get("status") in ("FAILED", "UNAVAILABLE")
        fb = str(rec.get("native_fallback_reason") or "")
        unclosed = list(rec.get("unclosed_seams") or ())
        spikes = int(rec.get("spike_count", 0))
        not_conv = (rec.get("converged") is False)
        warn = bool(rec["post_body_clipped_verts"] > 0 or rec["post_inter_layer_clipped_verts"] > 0 or prem > 0 or pfail > 0 or unverified or fb or unclosed or spikes > 0 or not_conv)
        lvl = {"WARNING"} if warn else {"INFO"}
        notes = []
        if unclosed:
            notes.append(rpt_("unclosed seams: {seams}", seams=", ".join(f"{u['id']}={u['max_gap_mm']:.1f}mm" for u in unclosed[:4])))
        if spikes > 0:
            notes.append(rpt_("{count} mesh spikes", count=spikes))
        if not_conv:
            notes.append(rpt_("did not settle"))
        if unverified or pfail > 0:
            notes.append(rpt_("Clearance unverified (failed_layers={count})", count=pfail))
        if fb:
            notes.append(rpt_("fallback={reason}", reason=fb))
        details = "; ".join(notes)
        if len(rec.get("layers") or ()) > 1 or int(prism.get("moved_verts", 0)) > 0 or prem > 0 or pfail > 0:
            base = rpt_(
                "Draped '{name}': {clips} body clips, {lclips} inter-layer clips ({pmoved} prism lifts, {prem} residual)",
                name=garment.name, clips=rec["post_body_clipped_verts"],
                lclips=rec["post_inter_layer_clipped_verts"], pmoved=int(prism.get("moved_verts", 0)), prem=prem,
            )
        else:
            base = rpt_("Draped '{name}': {clips} body clips", name=garment.name, clips=rec["post_body_clipped_verts"])
        self.report(lvl, rpt_("{summary} · {details}", summary=base, details=details) if details else base)
        return {"FINISHED"}


class ANGELO_OT_garment_quad_finalize(bpy.types.Operator):
    bl_idname = "angelo.garment_quad_finalize"
    bl_label = "Finalize Clean Quads & Normals"
    bl_description = "Apply clean-fold micro-noise filter, weld seams, verify metric UVs, and blend smooth garment normals"
    bl_options = {"REGISTER", "UNDO"}

    garment_name: bpy.props.StringProperty(name="Garment", default="")
    body_name: bpy.props.StringProperty(name="Target Body", default="")
    clean_fold_strength: bpy.props.FloatProperty(name="Clean-Fold Strength", default=0.45, min=0.0, max=1.0)
    proxy_normal_blend: bpy.props.FloatProperty(name="Proxy Normal Blend", default=0.45, min=0.0, max=0.85)

    def execute(self, context):
        try:
            scope, scene, layer, body = _resolve_body(context, self.body_name)
            garment = scene.objects.get(self.garment_name) if self.garment_name else None
            if garment is None:
                garment = next((o for o in scope.selected() if o.type == "MESH" and o != body), None)
            if garment is None:
                raise ValueError(Text(n_("Select a garment mesh and an avatar body mesh")))
            scope.take([garment])
            check_writable_targets([garment])
            check_readable_meshes([body])
            rec = finalize_garment_quads(
                garment, body, clean_fold_strength=self.clean_fold_strength, proxy_normal_blend=self.proxy_normal_blend,
            )
            if layer is not None:
                layer.update()
        except (ValueError, OverflowError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_STUDIO_RECEIPT.clear()
        _LAST_STUDIO_RECEIPT.update(rec)
        unw = int(rec.get("unwelded_seam_pairs", 0))
        dmg = rec.get("damage_report") or {}
        sp_c = int((dmg.get("spikes") or {}).get("spike_count", 0))
        lvl = {"WARNING"} if (unw > 0 or sp_c > 0) else {"INFO"}
        extra_parts = []
        if unw > 0:
            extra_parts.append(rpt_("{count} unwelded seam pairs (max {gap} mm)", count=unw, gap=f"{rec.get('max_unwelded_gap_mm', 0.0):.1f}"))
        if sp_c > 0:
            extra_parts.append(rpt_("{count} mesh spikes", count=sp_c))
        base = rpt_("Finalized '{name}': {quads} quads, {tris} tris", name=garment.name, quads=rec["quads"], tris=rec["tri_count"])
        self.report(lvl, rpt_("{summary} · {details}", summary=base, details=" · ".join(extra_parts)) if extra_parts else base)
        return {"FINISHED"}


def _resolve_garment(context, garment_name):
    scope = card_scene.resolve(context)
    scene, layer = scope.scene, scope.view_layer()
    garment = scene.objects.get(garment_name) if garment_name else scope.active()
    if garment is None or garment.type != "MESH":
        raise ValueError(Text(n_("Select a garment mesh first")))
    scope.take([garment])
    return scope, scene, layer, garment


class ANGELO_OT_garment_trim_shade(bpy.types.Operator):
    bl_idname = "angelo.garment_trim_shade"
    bl_label = "Apply Tailored Trim & Stylized Fabric"
    bl_description = "Add clamped rolled hems, collar, seam piping, rigid hardware, stylized fabric shader, and weighted outline"
    bl_options = {"REGISTER", "UNDO"}

    garment_name: bpy.props.StringProperty(name="Garment", default="")
    fabric_preset: bpy.props.StringProperty(name="Fabric Preset", default="")
    rolled_hem_mm: bpy.props.FloatProperty(name="Rolled Hem (mm)", default=2.4, min=0.0, max=8.0)
    seam_piping_mm: bpy.props.FloatProperty(name="Seam Piping (mm)", default=1.4, min=0.0, max=5.0)
    add_collar: bpy.props.BoolProperty(name="Structured Collar", default=False)
    add_hardware: bpy.props.StringProperty(name="Hardware", default="NONE")
    outline_mm: bpy.props.FloatProperty(name="Outline (mm)", default=1.2, min=0.0, max=5.0)

    def execute(self, context):
        try:
            _scope, _scene, layer, garment = _resolve_garment(context, self.garment_name)
            check_writable_targets([garment])
            hw = self.add_hardware.strip().upper() or "NONE"
            if hw not in HARDWARE_MODES:
                raise ValueError("Unknown hardware mode %r" % hw)
            rec = apply_garment_trim_and_shade(
                garment, fabric_preset=self.fabric_preset.strip().upper() or None,
                rolled_hem_mm=self.rolled_hem_mm, seam_piping_mm=self.seam_piping_mm,
                add_collar=self.add_collar, add_hardware=hw, outline_mm=self.outline_mm,
            )
            if layer is not None:
                layer.update()
        except (ValueError, OverflowError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_STUDIO_RECEIPT.clear()
        _LAST_STUDIO_RECEIPT.update(rec)
        self.report({"INFO"}, rpt_("Styled '{name}' ({tris} tris, {mat})", name=garment.name, tris=rec["tri_count"], mat=rec["material"]))
        return {"FINISHED"}


class ANGELO_OT_garment_stylized_folds(bpy.types.Operator):
    bl_idname = "angelo.garment_stylized_folds"
    bl_label = "Apply Stylized Planar Cloth Folds"
    bl_description = "Bevel draped or sketched fold creases with auto-clean junctions and WeightedNormal -> Subdivision shading"
    bl_options = {"REGISTER", "UNDO"}

    garment_name: bpy.props.StringProperty(name="Garment", default="")
    body_name: bpy.props.StringProperty(name="Target Body", default="")
    mode: bpy.props.StringProperty(name="Fold Mode", default="PHYSICS_PLANAR_FINISH")
    bevel_width_mm: bpy.props.FloatProperty(name="Bevel Width (mm)", default=4.5, min=0.0, max=25.0)
    crease_angle_deg: bpy.props.FloatProperty(name="Crease Angle (deg)", default=14.0, min=4.0, max=60.0)
    viewport_levels: bpy.props.IntProperty(name="Viewport Subdiv", default=1, min=0, max=3)
    render_levels: bpy.props.IntProperty(name="Render Subdiv", default=2, min=0, max=4)
    bake_game_normals: bpy.props.BoolProperty(name="Bake Game Normals", default=False)
    apply_subdiv_for_game: bpy.props.BoolProperty(name="Apply Subdiv for Game", default=False)

    def execute(self, context):
        try:
            _scope, scene, layer, garment = _resolve_garment(context, self.garment_name)
            check_writable_targets([garment])
            body = scene.objects.get(self.body_name) if self.body_name else None
            if body is not None and body != garment and body.type == "MESH":
                check_readable_meshes([body])
            else:
                body = None
            mode_u = self.mode.strip().upper() or "PHYSICS_PLANAR_FINISH"
            if mode_u not in STYLIZED_FOLD_MODES:
                raise ValueError("Unknown fold mode %r" % mode_u)
            rec = apply_stylized_folds(
                garment,
                mode=mode_u,
                body_obj=body,
                bevel_width_mm=self.bevel_width_mm,
                crease_angle_deg=self.crease_angle_deg,
                viewport_levels=self.viewport_levels,
                render_levels=self.render_levels,
                bake_game_normals=self.bake_game_normals,
                apply_subdiv_for_game=self.apply_subdiv_for_game,
                scene=scene,
                view_layer=layer,
            )
            if layer is not None:
                layer.update()
        except (ValueError, OverflowError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_STUDIO_RECEIPT.clear()
        _LAST_STUDIO_RECEIPT.update(rec)
        self.report(
            {"INFO"},
            rpt_(
                "Stylized folds on '{name}': {bevels} beveled faces, {nm} non-manifold",
                name=garment.name, bevels=rec["beveled_faces"], nm=rec["non_manifold_edges"],
            ),
        )
        return {"FINISHED"}


class ANGELO_OT_garment_generate_undersleeve(bpy.types.Operator):
    bl_idname = "angelo.garment_generate_undersleeve"
    bl_label = "Generate Close-Fitting Undersleeve"
    bl_description = "Extract close-fitting skin-weighted juban under-sleeve from body upper arms (zero cloth sim)"
    bl_options = {"REGISTER", "UNDO"}

    body_name: bpy.props.StringProperty(name="Target Body", default="")
    garment_name: bpy.props.StringProperty(name="Undersleeve Name", default="Kimono_Undersleeve")
    side: bpy.props.StringProperty(name="Side", default="BOTH")
    offset_mm: bpy.props.FloatProperty(name="Offset (mm)", default=2.5, min=0.5, max=12.0)
    upper_ratio: bpy.props.FloatProperty(name="Upper Ratio", default=0.0, min=0.0, max=0.85)
    lower_ratio: bpy.props.FloatProperty(name="Lower Ratio", default=0.68, min=0.15, max=1.0)
    mask_skin: bpy.props.BoolProperty(name="Mask Covered Skin", default=True)

    def execute(self, context):
        try:
            _scope, scene, layer, body = _resolve_body(context, self.body_name)
            check_readable_meshes([body])
            if self.mask_skin:
                check_writable_targets([body])
            obj, rec = generate_undersleeve(
                body, side=self.side, offset_mm=self.offset_mm,
                upper_ratio=self.upper_ratio, lower_ratio=self.lower_ratio,
                mask_skin=self.mask_skin, name=self.garment_name or "Kimono_Undersleeve",
                collection=scene.collection,
            )
            if layer is not None:
                layer.objects.active = obj
                layer.update()
        except (ValueError, OverflowError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_STUDIO_RECEIPT.clear()
        _LAST_STUDIO_RECEIPT.update(rec)
        self.report({"INFO"}, rpt_("Created undersleeve '{name}' ({verts} verts)", name=obj.name, verts=rec["verts"]))
        return {"FINISHED"}


class ANGELO_OT_garment_bake_arm_correctives(bpy.types.Operator):
    bl_idname = "angelo.garment_bake_arm_correctives"
    bl_label = "Bake Arm-Raise Sleeve Correctives"
    bl_description = "Run progressive arm-raise drape and bake pose-driven sleeve corrective shape keys (value 0 at rest)"
    bl_options = {"REGISTER", "UNDO"}

    garment_name: bpy.props.StringProperty(name="Garment", default="")
    body_name: bpy.props.StringProperty(name="Target Body", default="")
    sim_steps: bpy.props.IntProperty(name="Physics Steps", default=24, min=4, max=MAX_SIM_SUBSTEPS)
    clearance_mm: bpy.props.FloatProperty(name="Clearance (mm)", default=3.0, min=0.5, max=20.0)

    def execute(self, context):
        try:
            scope, scene, layer, body = _resolve_body(context, self.body_name)
            garment = scene.objects.get(self.garment_name) if self.garment_name else None
            if garment is None:
                garment = next((o for o in scope.selected() if o.type == "MESH" and o != body), None)
            if garment is None:
                raise ValueError(Text(n_("Select a garment mesh and an avatar body mesh")))
            scope.take([garment])
            check_writable_targets([garment])
            check_readable_meshes([body])
            rec = bake_arm_raise_sleeve_correctives(
                garment, body, sim_steps=self.sim_steps, clearance_mm=self.clearance_mm,
                scene=scene, view_layer=layer,
            )
            if layer is not None:
                layer.update()
        except (ValueError, OverflowError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_STUDIO_RECEIPT.clear()
        _LAST_STUDIO_RECEIPT.update(rec)
        self.report({"INFO"}, rpt_("Baked {count} sleeve corrective keys on '{name}'", count=len(rec["shape_keys"]), name=garment.name))
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_garment_pattern_create,
    ANGELO_OT_garment_sew_drape,
    ANGELO_OT_garment_quad_finalize,
    ANGELO_OT_garment_trim_shade,
    ANGELO_OT_garment_stylized_folds,
    ANGELO_OT_garment_generate_undersleeve,
    ANGELO_OT_garment_bake_arm_correctives,
)


def register():
    from . import (
        deformable_solver_ops, garment_flat_retopo_ops, garment_pattern_editor_modal,
        garment_pattern_graph_ops, garment_pattern_ops, garment_procedural_ops,
    )
    from .studios.parametric_character import ops as param_char_ops
    from .studios.yarn_tailoring import cloth_sweep as yarn_cloth_sweep
    from .studios.yarn_tailoring import yarn_weave_blender as yarn_weave_ops

    for cls in CLASSES:
        bpy.utils.register_class(cls)
    for cls in (*yarn_weave_ops.CLASSES, *yarn_cloth_sweep.get_operator_classes()):
        bpy.utils.register_class(cls)
    param_char_ops.register()
    garment_pattern_ops.register()
    garment_flat_retopo_ops.register()
    deformable_solver_ops.register()
    garment_procedural_ops.register()
    garment_pattern_graph_ops.register()
    garment_pattern_editor_modal.register()


def unregister():
    from . import (
        deformable_solver_ops, garment_flat_retopo_ops, garment_pattern_editor_modal,
        garment_pattern_graph_ops, garment_pattern_ops, garment_procedural_ops,
    )
    from .studios.parametric_character import ops as param_char_ops
    from .studios.yarn_tailoring import cloth_sweep as yarn_cloth_sweep
    from .studios.yarn_tailoring import yarn_weave_blender as yarn_weave_ops

    garment_pattern_editor_modal.unregister()
    garment_pattern_graph_ops.unregister()
    garment_procedural_ops.unregister()
    deformable_solver_ops.unregister()
    garment_flat_retopo_ops.unregister()
    garment_pattern_ops.unregister()
    param_char_ops.unregister()
    for cls in reversed((*yarn_weave_ops.CLASSES, *yarn_cloth_sweep.get_operator_classes())):
        bpy.utils.unregister_class(cls)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
