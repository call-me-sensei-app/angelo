# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Undoable Blender operators for Dynamic Flex Folds Garment Studio UI actions."""

from __future__ import annotations

import json
from types import SimpleNamespace

import bpy

from ... import card_scene
from ...cloth_refit_ops import check_writable_targets
from ...display_text import Text, error_message
from ...ui_text import n_, rpt_
from .ops import apply_flex_folds_ops

_LAST_CARD_RECEIPT = {}


def last_card_receipt():
    """Return a copy of the most recent Flex Folds UI operator receipt."""
    return dict(_LAST_CARD_RECEIPT)


def _resolve_flex_target(context, target_name):
    scope = card_scene.resolve(context)
    scene, layer = scope.scene, scope.view_layer()
    obj = scene.objects.get(target_name) if target_name else scope.active()
    if obj is None or obj.type != "MESH":
        raise ValueError(Text(n_("Select a garment or character mesh first")))
    scope.take([obj])
    return scope, scene, layer, obj


class ANGELO_OT_flex_folds_action(bpy.types.Operator):
    """Undoable wrapper executing any non-modal Dynamic Flex Folds action from the Garment Studio card."""

    bl_idname = "angelo.flex_folds_action"
    bl_label = "Dynamic Flex Folds Action"
    bl_description = "Run a Dynamic Flex Folds setup, tuning, preview, wrinkle-suppression, or removal action with full Undo"
    bl_options = {"REGISTER", "UNDO"}

    target_name: bpy.props.StringProperty(name="Target Mesh", default="")
    payload_json: bpy.props.StringProperty(name="Parameters JSON", default="{}")

    def execute(self, context):
        try:
            _scope, scene, layer, obj = _resolve_flex_target(context, self.target_name)
            params = json.loads(self.payload_json or "{}")
            if not isinstance(params, dict):
                raise ValueError("Invalid Flex Folds payload")
            op_name = str(params.get("operation") or "INSPECT").upper()
            if op_name not in {"INSPECT", "LIST_PRESETS"}:
                check_writable_targets([obj])
            params.setdefault("target_object", obj.name)
            ctx = SimpleNamespace(scene=scene, view_layer=layer, objects={}, aliases={}, is_live_card=True)
            rec = apply_flex_folds_ops(ctx, {"kind": "flex_folds_ops", "target": obj.name, "parameters": params})
            if layer is not None:
                layer.update()
        except (ValueError, RuntimeError, OSError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_CARD_RECEIPT.clear()
        _LAST_CARD_RECEIPT.update(rec if isinstance(rec, dict) else {})
        return {"FINISHED"}


class ANGELO_OT_flex_folds_export_runtime(bpy.types.Operator):
    """Folder-picker operator exporting MIT Dynamic Flex Folds shaders & Quest fallback maps."""

    bl_idname = "angelo.flex_folds_export_runtime"
    bl_label = "Export Flex Folds Engine Shaders"
    bl_description = "Export MIT-licensed Flex Folds shaders (VRChat, Unity URP, UE5, Godot 4, Three.js TSL) and Quest fallback maps"
    bl_options = {"REGISTER"}

    directory: bpy.props.StringProperty(subtype="DIR_PATH")
    target_name: bpy.props.StringProperty(name="Target Mesh", default="")
    runtime_target: bpy.props.StringProperty(name="Runtime Target", default="ALL")
    overwrite: bpy.props.BoolProperty(name="Overwrite Existing Files", default=True)

    def invoke(self, context, _event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        if not self.directory:
            self.report({"ERROR"}, rpt_("Choose an export folder for Flex Folds engine shaders"))
            return {"CANCELLED"}
        try:
            from ... import owned_paths

            _scope, scene, layer, obj = _resolve_flex_target(context, self.target_name)
            out_dir = bpy.path.abspath(self.directory)
            ctx = SimpleNamespace(scene=scene, view_layer=layer, objects={}, aliases={}, is_live_card=True)
            with owned_paths.vouched_during([out_dir], folder=True):
                rec = apply_flex_folds_ops(
                    ctx,
                    {
                        "kind": "flex_folds_ops",
                        "target": obj.name,
                        "parameters": {
                            "operation": "EXPORT_RUNTIME",
                            "target_object": obj.name,
                            "runtime_target": str(self.runtime_target or "ALL").upper(),
                            "output_dir": out_dir,
                            "overwrite": bool(self.overwrite),
                        },
                    },
                )
        except (OSError, ValueError, RuntimeError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        _LAST_CARD_RECEIPT.clear()
        _LAST_CARD_RECEIPT.update(rec if isinstance(rec, dict) else {})
        n_files = len(rec.get("written_paths") or ())
        self.report(
            {"INFO"},
            rpt_("Exported {count} MIT Flex Folds runtime files to {folder}", count=n_files, folder=rec.get("output_dir", out_dir)),
        )
        return {"FINISHED"}


CLASSES = (ANGELO_OT_flex_folds_action, ANGELO_OT_flex_folds_export_runtime)
