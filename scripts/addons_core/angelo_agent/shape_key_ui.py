# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shape Key Toolkit card launcher, ``ANGELO_OT_shape_key_sort``, live bridge, and registration.

Opens the non-modal ``ShapeKeyCard`` corner card from the chat bar's + menu (Rig group) and F3
search via ``angelo.shape_key_card``. Actions invoke the audited ``shape_key_ops`` operators and
``ANGELO_OT_shape_key_sort`` inside the card's bound scene and view layer.
"""

import contextlib

import bpy

from . import (card_identity, card_keep_clear as keep, live_windows, shape_key_card as card_mod,
               shape_key_classify as classify, shape_key_drivers as drv, shape_key_sync as sk)
from .display_text import operator_reason
from .ui_text import iface_, n_, plural_, rpt_

TITLE = n_("Shape Key Toolkit")
WHY = n_("Sync shape keys across meshes, preview and clean up unused keys, sort by category, and manage presets")
GLYPH = "shape_keys"
FAILED = n_("Shape key action could not run")
SYNCED_LINK = n_("Linked shape key drivers to {targets}")
SYNCED_COPY = n_("Copied shape key values to {targets}")
SYNCED_UNLINK = n_("Unlinked shape key drivers on {targets}")
PREVIEW_LINE = n_("Preview: {removable} removable ({empty} empty, {dup} duplicate, {drivers} broken drivers), {protected} protected")
CLEANUP_NONE = n_("No removable shape keys or broken drivers found ({protected} protected)")
CLEANUP_DONE = n_("Cleaned up {name}: {empty} empty, {dup} duplicate, {drivers} broken drivers removed")
SORTED_DONE = n_("Sorted shape keys by category on {name}")
ZEROED_DONE = n_("Reset shape key values to zero on {name}")
PRESET_OPENED = n_("Choose a preset file in the browser")


def _detect_meshes(view_layer):
    if view_layer is None:
        return None, []
    active = getattr(view_layer.objects, "active", None)
    selected = [obj for obj in view_layer.objects if obj.type == "MESH" and obj.library is None
                and obj.select_get(view_layer=view_layer)]
    if active is None or active.type != "MESH" or active.library is not None:
        active = selected[0] if selected else None
    targets = [obj for obj in selected if obj != active]
    return active, targets


def _mesh_stats(obj):
    if obj is None or obj.type != "MESH":
        return 0, (), 0, 0
    key = getattr(obj.data, "shape_keys", None)
    if key is None or len(key.key_blocks) <= 1:
        return 0, (), 0, 0
    non_basis = list(key.key_blocks)[1:]
    names = [blk.name for blk in non_basis]
    counts = classify.category_counts(names)
    cats = tuple((cat, counts[cat]) for cat in classify.CATEGORIES if counts.get(cat, 0) > 0)
    driven_names, _keyframed = drv.animated_key_names(key)
    locked = sum(1 for blk in non_basis if getattr(blk, "lock_shape", False))
    return len(non_basis), cats, len(driven_names), locked


class Live:
    """Reads live shape key metrics and runs Undoable shape key operators in the card's bound scene."""

    def __init__(self, active, targets, scope=None):
        self._active = card_identity.Ref(active)
        self._targets = card_identity.Held(targets)
        self.card = None
        self.scope = scope   # The launch's one scene and view layer (card_scene.Scope), from launch through Apply.

    def _scene_and_layer(self, host=None):
        from . import card_scene
        return card_scene.scene_and_layer(self.card, self.scope, host)

    def _resolve(self, layer):
        live_active, live_targets = _detect_meshes(layer)
        if live_active is not None:
            self._active = card_identity.Ref(live_active)
            self._targets = card_identity.Held(live_targets)
        active = self._active.get()
        if active is not None and (active.type != "MESH" or (layer is not None and layer.objects.get(active.name) != active)):
            active = None
        targets = [obj for obj in self._targets.resolve().values()
                   if obj is not None and obj.type == "MESH" and obj != active]
        if layer is not None:
            targets = [obj for obj in targets if layer.objects.get(obj.name) == obj]
        return active, targets

    def snapshot(self):
        _window, _scene, layer = self._scene_and_layer()
        active, targets = self._resolve(layer)
        key_count, cats, driven, locked = _mesh_stats(active)
        tracked = ([active] if active is not None else []) + targets
        screen = keep.view_screen(tracked) if tracked else keep.NOTHING
        return card_mod.Snapshot(
            active_name=active.name if active is not None else "",
            target_names=tuple(obj.name for obj in targets),
            key_count=key_count, categories=cats, driven_count=driven, locked_count=locked,
            keep_clear=screen,
        )

    def apply(self, action, options, host):
        from . import card_scene
        window, scene, layer = self._scene_and_layer(host)
        if scene is None or layer is None:
            return False, iface_(card_scene.SCENE_GONE)
        active, targets = self._resolve(layer)
        if active is None:
            return False, iface_(card_mod.NO_MESH)
        if action == "preview_cleanup":
            return self._preview_cleanup(active, options)
        if action == "apply_mods_keep_keys":
            from . import v260_card_ctx as card_ctx
            from .studios.dcc_parity.ops import apply_modifiers_keeping_shape_keys
            try:
                res = apply_modifiers_keeping_shape_keys(scene, active)
            except (ValueError, RuntimeError) as err:
                return False, str(err)
            applied = len(res["applied_modifiers"])
            kept = int(res["preserved_keys"])
            if applied > 0:
                card_ctx.push_undo(iface_(TITLE))
            return True, iface_("Applied {applied} modifiers on {name} ({kept} shape keys kept)", applied=applied, name=active.name, kept=kept)
        selected = [active] + (targets if action == "sync" else [])
        outer = {"window": window} if window is not None else {}
        area = next((a for a in live_windows.areas(window) if a.type == "VIEW_3D"), None) if window else None
        if area is not None:
            outer["area"] = area
        inner = {"scene": scene, "view_layer": layer, "active_object": active, "object": active,
                 "selected_objects": selected}
        dry_before = None
        if action == "cleanup":
            try:
                dry_before = sk.cleanup_shape_keys(
                    active, dry_run=True,
                    remove_empty=bool(options["remove_empty"]),
                    remove_duplicates=bool(options["remove_duplicates"]),
                    remove_broken_drivers=bool(options["remove_broken_drivers"]),
                )
            except ValueError as error:
                return False, str(error)
        stack = contextlib.ExitStack()
        try:
            stack.enter_context(bpy.context.temp_override(**outer))
            stack.enter_context(bpy.context.temp_override(**inner))
        except TypeError as error:
            stack.close()
            return False, operator_reason(error)
        with stack:
            try:
                for obj in layer.objects:
                    obj.select_set(obj in selected, view_layer=layer)
                layer.objects.active = active
                result = _invoke_op(action, options)
            except (ReferenceError, RuntimeError) as error:
                return False, operator_reason(error)
        if not (result & {"FINISHED", "RUNNING_MODAL"}):
            return False, iface_(FAILED)
        return True, _feedback(action, options, active, targets, dry_before)

    @staticmethod
    def _preview_cleanup(active, options):
        try:
            res = sk.cleanup_shape_keys(
                active, dry_run=True,
                remove_empty=bool(options["remove_empty"]),
                remove_duplicates=bool(options["remove_duplicates"]),
                remove_broken_drivers=bool(options["remove_broken_drivers"]),
            )
        except ValueError as error:
            return False, str(error)
        empty = len(res["removed_empty"])
        dup = len(res["removed_duplicates"])
        drivers = int(res["removed_broken_drivers"])
        protected = len(res["protected"])
        total = empty + dup + drivers
        if total == 0:
            return True, iface_(CLEANUP_NONE, protected=protected)
        return True, iface_(PREVIEW_LINE, removable=total, empty=empty, dup=dup, drivers=drivers, protected=protected)


def _invoke_op(action, options):
    if action == "sync":
        return bpy.ops.angelo.shape_key_sync("EXEC_DEFAULT", True, action=options["sync_mode"])
    if action == "cleanup":
        return bpy.ops.angelo.shape_key_cleanup(
            "EXEC_DEFAULT", True,
            remove_empty=bool(options["remove_empty"]),
            remove_duplicates=bool(options["remove_duplicates"]),
            remove_broken_drivers=bool(options["remove_broken_drivers"]),
        )
    if action == "sort":
        return bpy.ops.angelo.shape_key_sort("EXEC_DEFAULT", True)
    if action == "zero_all":
        return bpy.ops.angelo.shape_key_batch("EXEC_DEFAULT", True, mode="ZERO")
    if action == "save_preset":
        return bpy.ops.angelo.shape_key_preset_save("INVOKE_DEFAULT")
    return bpy.ops.angelo.shape_key_preset_load("INVOKE_DEFAULT")


def _feedback(action, options, active, targets, dry_before):
    if action == "sync":
        tgt_text = plural_(len(targets), "{count} target", "{count} targets")
        mode = options["sync_mode"]
        tpl = SYNCED_LINK if mode == "LINK" else SYNCED_COPY if mode == "COPY_VALUES" else SYNCED_UNLINK
        return iface_(tpl, targets=tgt_text)
    if action == "cleanup" and dry_before is not None:
        return iface_(CLEANUP_DONE, name=active.name, empty=len(dry_before["removed_empty"]),
                      dup=len(dry_before["removed_duplicates"]), drivers=int(dry_before["removed_broken_drivers"]))
    if action == "sort":
        return iface_(SORTED_DONE, name=active.name)
    if action == "zero_all":
        return iface_(ZEROED_DONE, name=active.name)
    return iface_(PRESET_OPENED)


class ANGELO_OT_shape_key_sort(bpy.types.Operator):
    bl_idname = "angelo.shape_key_sort"
    bl_label = "Sort Shape Keys by Category"
    bl_description = "Reorder shape keys by category on the active mesh while keeping Basis first"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        active = getattr(context, "active_object", None)
        return active is not None and active.type == "MESH" and context.mode == "OBJECT"

    def execute(self, context):
        try:
            sk.check_writable_meshes([context.active_object])
            res = sk.batch_shape_keys(
                context.active_object, "SORT_BY_CATEGORY",
                scene=context.scene, view_layer=context.view_layer,
            )
        except ValueError as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Sorted {keys} by category",
                                   keys=plural_(res["affected"], "{count} shape key", "{count} shape keys")))
        return {"FINISHED"}


class ANGELO_OT_shape_key_card(bpy.types.Operator):
    bl_idname = "angelo.shape_key_card"
    bl_label = "Shape Key Toolkit"
    bl_description = "Sync shape keys across meshes, preview and clean up unused keys, sort by category, and manage presets"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from . import card_host, card_scene
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:   # Its meshes from one scene's view layer, the scene its card then writes.
            scope = card_scene.resolve(context)
            active, targets = _detect_meshes(scope.view_layer())
            scope.take([active, *targets])
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        source = Live(active, targets, scope)
        card = card_mod.ShapeKeyCard(source)
        source.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (ANGELO_OT_shape_key_sort, ANGELO_OT_shape_key_card)


def register():
    from . import chat_destinations
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "shape_keys", TITLE, WHY, glyph=GLYPH, order=55,
        operator="angelo.shape_key_card", owner="shape_key_ui", opens="card"))


def unregister():
    from . import card_host, chat_destinations
    chat_destinations.unregister("shape_keys")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
