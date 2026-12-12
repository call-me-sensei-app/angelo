# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender Undoable operators and staged transactional kernel for Procedural Body-Shell Garments."""

import bmesh
import bpy

from . import card_scene, garment_procedural_core as core
from .action_budget import _update_stage
from .action_context import _mesh, _readback
from .cloth_refit_ops import check_readable_meshes, check_writable_targets
from .garment_procedural_spec import (
    ATTR_BROKEN_EDGE,
    BODY_MASK_MOD_NAME,
    BODY_OCCLUSION_MODES,
    BODY_SHELL_ZONES,
    OPENING_SIDES,
    POCKET_SIDES,
    PROCEDURAL_GARMENT_OPS,
    STITCH_KINDS,
    ZIPPER_MODES,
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
    _mesh(context, obj)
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
    """Post-commit hook: attach deferred ``Angelo_HideCoveredBody`` GeoNodes modifiers on live meshes."""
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
    target_body_name: bpy.props.StringProperty(name="Target Body Mesh", default="")
    operation: bpy.props.EnumProperty(name="Operation", items=[(o, o.replace("_", " ").title(), "") for o in PROCEDURAL_GARMENT_OPS], default="EXTRACT_BODY_SHELL")
    zone: bpy.props.EnumProperty(name="Body Zone", items=[(z, z.replace("_", " ").title(), "") for z in BODY_SHELL_ZONES], default="TORSO")
    opening: bpy.props.EnumProperty(name="Opening", items=[(s, s.title(), "") for s in OPENING_SIDES], default="BOTTOM")
    zipper_mode: bpy.props.EnumProperty(name="Zipper Mode", items=[(z, z.replace("_", " ").title(), "") for z in ZIPPER_MODES], default="REAL_ZIPPER")
    zipper_open: bpy.props.FloatProperty(name="Zipper Open", default=0.35, min=0.0, max=1.0)
    pocket_side: bpy.props.EnumProperty(name="Pocket Side", items=[(p, p.replace("_", " ").title(), "") for p in POCKET_SIDES], default="LEFT_CHEST")
    stitch_kind: bpy.props.EnumProperty(name="Detail Kind", items=[(s, s.replace("_", " ").title(), "") for s in STITCH_KINDS], default="STITCH")
    occlusion_mode: bpy.props.EnumProperty(name="Occlusion Mode", items=[(m, m.replace("_", " ").title(), "") for m in BODY_OCCLUSION_MODES], default="MASK_GEONODES")
    offset_mm: bpy.props.FloatProperty(name="Offset (mm)", default=5.0, min=0.5, max=40.0)
    iterations: bpy.props.IntProperty(name="Grow Rings", default=4, min=1, max=16)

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
            else:
                check_writable_targets([obj])
                res = core.compute_garment_factor_masks(obj)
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
