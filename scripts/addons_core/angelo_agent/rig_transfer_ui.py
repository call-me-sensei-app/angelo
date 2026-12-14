# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rig & Skinning Transfer F3 operators, corner card launcher, and + -> Rig registration."""

import json

import bpy
import numpy as np

from . import (
    card_scene,
    rig_edit,
    rig_transfer_card as card_mod,
    rig_transfer_live as live_mod,
    rig_transfer_ops as ops_mod,
    rig_transfer_refit as refit_mod,
    rig_transfer_studio_donor as studio_mod,
)
from .char_conform_spec import MAX_CASCADE_GARMENTS
from .cloth_refit_ops import check_readable_meshes, check_writable_targets
from .cloth_refit_pipeline import _mesh_world_arrays
from .cloth_refit_weights import find_body_armature
from .rig_transfer_live import (  # noqa: F401
    FAILED,
    HANDOFF_ANIM_DONE,
    HANDOFF_CONFORM_DONE,
    JOINTS_STARTED,
    Live,
    NEED_DONOR,
    POSE_ENTER_DONE,
    POSE_EXIT_DONE,
    REFIT_DONE,
    RESTORE_DONE,
    STUDIO_BUILT_DONE,
    SWAPPED_DONE,
    TRANSFER_DONE,
    UNDO_REFIT_DONE,
    detect_rig_transfer_selection as _detect_rig_transfer_selection,
)
from .rig_transfer_spec import RIG_TRANSFER_BACKUP_PROP
from .ui_text import n_, plural_, rpt_
from .display_text import error_message

TITLE = n_("Transfer Rig & Skinning")
WHY = n_("Transfer a donor rig's skin weights, helper bones, and corrective shapes onto a target character mesh")
GLYPH = "rig_transfer"

_LAST_RECEIPT = {}


def last_rig_transfer_receipt():
    return dict(_LAST_RECEIPT)


def _resolve_scope(context):
    return card_scene.resolve(context)


def _resolve_target_scope(context, target_name):
    scope = card_scene.resolve(context)
    scene, layer = scope.scene, scope.view_layer()
    tgt = scene.objects.get(target_name) if target_name else scope.active()
    if tgt is None or tgt.type != "MESH":
        raise ValueError(rpt_("Select a target character mesh first"))
    scope.take([tgt])
    check_writable_targets([tgt])
    return scope, scene, layer, tgt


class ANGELO_OT_rig_transfer_card(bpy.types.Operator):
    bl_idname = "angelo.rig_transfer_card"
    bl_label = "Transfer Rig & Skinning"
    bl_description = "Transfer a donor rig's weights, COR helper bones, and corrective shape keys onto a target body mesh"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from . import card_host
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
            tgt, don, _garms = live_mod.detect_rig_transfer_selection(scope.scene, scope.view_layer())
            scope.take([o for o in (tgt, don) if o is not None])
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        source = Live(tgt, don, scope)
        card = card_mod.RigTransferCard(source)
        tgt_rigged = tgt is not None and (find_body_armature(tgt) is not None or RIG_TRANSFER_BACKUP_PROP in tgt.data)
        if tgt is not None and not tgt_rigged and (don is None or find_body_armature(don) is None):
            card.use_studio_donor = True
        source.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


class ANGELO_OT_rig_transfer_run(bpy.types.Operator):
    bl_idname = "angelo.rig_transfer_run"
    bl_label = "Run Rig & Skinning Transfer"
    bl_description = "Transfer donor rig bones, helpers, weights, corrective shape keys and drivers onto target mesh"
    bl_options = {"REGISTER", "UNDO"}

    target_name: bpy.props.StringProperty(name="Target Mesh", default="")
    donor_name: bpy.props.StringProperty(name="Donor Mesh", default="")
    use_studio_donor: bpy.props.BoolProperty(name="Use Studio Donor", default=False)
    transfer_helpers: bpy.props.BoolProperty(name="Include Helper / COR Bones", default=True)
    transfer_shape_keys: bpy.props.BoolProperty(name="Transfer Corrective Keys", default=True)
    include_fingers: bpy.props.BoolProperty(name="Align 5 Fingers", default=True)
    cross_section_center: bpy.props.BoolProperty(name="Center Joint Pivots", default=True)
    symmetry_x: bpy.props.BoolProperty(name="Mirror L/R", default=True)
    preserve_volume: bpy.props.BoolProperty(name="Preserve Volume (DQS)", default=True)
    max_influences: bpy.props.IntProperty(name="Max Influences", default=0, min=0, max=8)
    smooth_iters: bpy.props.IntProperty(name="Smoothing", default=2, min=0, max=12)
    rig_name: bpy.props.StringProperty(name="Rig Name", default="")
    cascade_garments_json: bpy.props.StringProperty(name="Cascade Garments JSON", default="")

    def execute(self, context):
        try:
            scope = _resolve_scope(context)
            scene, layer = scope.scene, scope.view_layer()
            det_t, det_d, _dg = live_mod.detect_rig_transfer_selection(scene, layer, use_studio_donor=self.use_studio_donor)
            tgt = scene.objects.get(self.target_name) if self.target_name else det_t
            don = scene.objects.get(self.donor_name) if self.donor_name else det_d
            if tgt is None or tgt.type != "MESH":
                raise ValueError(rpt_("Select a target character mesh first"))
            raw_garms = json.loads(self.cascade_garments_json) if self.cascade_garments_json.strip() else ()
            if not isinstance(raw_garms, (list, tuple)) or len(raw_garms) > MAX_CASCADE_GARMENTS:
                raise ValueError(rpt_("At most {n} cascade garments are supported", n=MAX_CASCADE_GARMENTS))
            garments = [go for gn in raw_garms for go in (scene.objects.get(str(gn)),) if go and go.type == "MESH" and go not in (tgt, don)]
            scope.take([tgt] + ([don] if don is not None else []) + garments)
            check_writable_targets([tgt] + garments)
            if don is not None and not self.use_studio_donor:
                check_readable_meshes([don])
            _arm, res = ops_mod.run_rig_transfer(
                tgt, donor_mesh=None if self.use_studio_donor else don, use_studio_donor=self.use_studio_donor,
                scene=scene, view_layer=layer, transfer_helpers=self.transfer_helpers,
                transfer_shape_keys=self.transfer_shape_keys, include_fingers=self.include_fingers,
                cross_section_center=self.cross_section_center, symmetry_x=self.symmetry_x,
                preserve_volume=self.preserve_volume, max_influences=self.max_influences,
                smooth_iters=self.smooth_iters, cascade_garments=garments, rig_name=self.rig_name or None,
                depsgraph=layer.depsgraph if layer is not None else context.evaluated_depsgraph_get(),
            )
        except rig_edit.RigError as err:
            self.report({"ERROR"}, rig_edit.explain(err))
            return {"CANCELLED"}
        except (ValueError, OverflowError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_RECEIPT.clear()
        _LAST_RECEIPT.update(res)
        self.report({"INFO"}, rpt_("Transferred rig '{rig}' onto '{target}'", rig=res["rig_name"], target=tgt.name))
        return {"FINISHED"}


class ANGELO_OT_rig_transfer_refit(bpy.types.Operator):
    bl_idname = "angelo.rig_transfer_refit"
    bl_label = "Refit Transferred Rig Joints"
    bl_description = "Apply saved joint overrides to the transferred rig and refresh affected local weights"
    bl_options = {"REGISTER", "UNDO"}

    target_name: bpy.props.StringProperty(name="Target Mesh", default="")
    symmetry_x: bpy.props.BoolProperty(name="Mirror L/R", default=True)
    reproject_weights: bpy.props.BoolProperty(name="Refresh Local Weights", default=True)
    smooth_iters: bpy.props.IntProperty(name="Smoothing", default=2, min=0, max=12)

    def execute(self, context):
        try:
            _sc, _s, layer, tgt = _resolve_target_scope(context, self.target_name)
            res = refit_mod.run_rig_transfer_refit_joints(
                tgt, symmetry_x=self.symmetry_x, reproject_weights=self.reproject_weights,
                smooth_iters=self.smooth_iters, view_layer=layer,
            )
        except rig_edit.RigError as err:
            self.report({"ERROR"}, rig_edit.explain(err))
            return {"CANCELLED"}
        except (ValueError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_RECEIPT.clear()
        _LAST_RECEIPT.update(res)
        b_txt = plural_(int(res["moved_bones"]), "{count} bone", "{count} bones")
        self.report({"INFO"}, rpt_("Refitted {bones_text} on '{target}'", bones_text=b_txt, target=tgt.name))
        return {"FINISHED"}


class ANGELO_OT_rig_transfer_restore(bpy.types.Operator):
    bl_idname = "angelo.rig_transfer_restore"
    bl_label = "Revert Rig Transfer"
    bl_description = "Revert the target mesh to its pre-transfer state or undo the last joint refit"
    bl_options = {"REGISTER", "UNDO"}

    target_name: bpy.props.StringProperty(name="Target Mesh", default="")
    restore_mode: bpy.props.EnumProperty(
        name="Mode",
        items=(("FULL", n_("Full Revert"), n_("Restore pre-transfer weights, shape keys, and remove transferred rig")),
               ("LAST_REFIT", n_("Undo Last Refit"), n_("Restore bone pivots to before the last joint refit"))),
        default="FULL",
    )

    def execute(self, context):
        try:
            _sc, scene, layer, tgt = _resolve_target_scope(context, self.target_name)
            res = refit_mod.run_rig_transfer_restore(tgt, restore_mode=self.restore_mode, scene=scene, view_layer=layer)
        except rig_edit.RigError as err:
            self.report({"ERROR"}, rig_edit.explain(err))
            return {"CANCELLED"}
        except (ValueError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_RECEIPT.clear()
        _LAST_RECEIPT.update(res)
        self.report({"INFO"}, rpt_("Reverted rig transfer on '{name}'", name=tgt.name))
        return {"FINISHED"}


class ANGELO_OT_rig_transfer_build_studio_donor(bpy.types.Operator):
    bl_idname = "angelo.rig_transfer_build_studio_donor"
    bl_label = "Add Studio Donor Rig"
    bl_description = "Create the clean-room Angelo Studio Humanoid Donor Mesh and Rig with COR helpers and correctives"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        try:
            scope = _resolve_scope(context)
            scene, layer, act = scope.scene, scope.view_layer(), scope.active()
            height, loc = 1.70, (0.0, 0.0, 0.0)
            if act is not None and act.type == "MESH" and len(act.data.vertices) >= 4:
                tv, _e, _t = _mesh_world_arrays(act)
                height, span_x = max(float(np.ptp(tv[:, 2])), 0.4), max(float(np.ptp(tv[:, 0])), 0.5)
                loc = (float(np.median(tv[:, 0])) - span_x * 1.15, float(np.median(tv[:, 1])), float(tv[:, 2].min()))
            _mesh, _arm, res = studio_mod.build_studio_donor(scene.collection, target_height=height, location=loc)
            if layer is not None:
                layer.update()
        except rig_edit.RigError as err:
            self.report({"ERROR"}, rig_edit.explain(err))
            return {"CANCELLED"}
        except (ValueError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_RECEIPT.clear()
        _LAST_RECEIPT.update(res)
        self.report({"INFO"}, rpt_("Added Studio Donor '{rig}'", rig=res["rig_name"]))
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_rig_transfer_card,
    ANGELO_OT_rig_transfer_run,
    ANGELO_OT_rig_transfer_refit,
    ANGELO_OT_rig_transfer_restore,
    ANGELO_OT_rig_transfer_build_studio_donor,
)


def register():
    from . import chat_destinations
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "rig_transfer", TITLE, WHY, glyph=GLYPH, order=56,
        operator="angelo.rig_transfer_card", owner="rig_transfer_ui", opens="card",
        keywords=("rig", "skinning", "weights", "donor", "studio donor", "cor", "helper bones", "corrective", "joints"),  # i18n: search keywords
    ))


def unregister():
    from . import card_host, chat_destinations
    chat_destinations.unregister("rig_transfer")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
