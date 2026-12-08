# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged action kernels, read-only validation evaluator, and deferred Blender operators for shape keys."""

import bpy

from . import kept_values, shape_key_analyze as analyze, shape_key_sync as sk
from .action_context import _mesh, _readback
from .refusal_codes import RefusalError
from .ui_text import n_, rpt_


def _require_private_keys(context, obj):
    key = getattr(obj.data, "shape_keys", None)
    if key is not None:
        context.require_private(key)
    return key


def _stage_identity_map(context):
    originals = getattr(context, "originals", None)
    if not isinstance(originals, dict):
        return None
    mapping = {}
    for handle, staged in getattr(context, "objects", {}).items():
        live = originals.get(handle)
        if live is None:
            continue
        mapping[staged.session_uid] = (staged, live)
        if getattr(staged, "data", None) is not None and getattr(live, "data", None) is not None:
            mapping[staged.data.session_uid] = (staged.data, live.data)
            s_key = getattr(staged.data, "shape_keys", None)
            l_key = getattr(live.data, "shape_keys", None)
            if s_key is not None and l_key is not None:
                mapping[s_key.session_uid] = (s_key, l_key)
    return mapping


def _scrub_sync_result(context, operation, obj, target_objs, result):
    live = context.extras.get("live_names", {})
    names = {obj.name: live.get(operation["target"], obj.name)}
    for ref, tgt in zip(operation["parameters"]["targets"], target_objs):
        names[tgt.name] = live.get(ref, tgt.name)
    result["source"] = names.get(result["source"], result["source"])
    result["skipped_shared_targets"] = [names.get(n, n) for n in result["skipped_shared_targets"]]
    result["skipped_existing_drivers"] = [
        "%s:%s" % (names.get(item.split(":", 1)[0], item.split(":", 1)[0]), item.split(":", 1)[1])
        if ":" in item else item for item in result["skipped_existing_drivers"]
    ]
    for entry in result["targets"]:
        entry["target"] = names.get(entry["target"], entry["target"])
    for item in result.get("ambiguous_matches", ()):
        item["target"] = names.get(item["target"], item["target"])
    return result


def apply_sync(context, obj, operation):
    """Staged kernel for ``shape_key_sync``: link, scoped unlink, or copy values from source to targets."""
    params = operation["parameters"]
    _mesh(context, obj, readonly=True)
    target_objs = []
    for ref in params["targets"]:
        tgt = context.resolve(ref)
        _mesh(context, tgt)
        _require_private_keys(context, tgt)
        target_objs.append(tgt)
    try:
        result = sk.sync_shape_keys(
            obj, target_objs, action=params["action"], match_mode=params["match_mode"],
            mapping=params["mapping"] or None, categories=params["categories"] or None,
            names=params["names"] or None, prefix=params["prefix"],
            overwrite_drivers=params["overwrite_drivers"], match_ranges=params["match_ranges"],
            keep_values=params["keep_values"], all_drivers=params["all_drivers"],
            depsgraph=context.view_layer.depsgraph, identity_map=_stage_identity_map(context),
        )
    except analyze.ShapeKeyBudgetError as err:
        raise RefusalError("shape_key_sync: %s" % err, code="LIMIT_EXCEEDED") from err
    except ValueError as err:
        raise RefusalError("shape_key_sync: %s" % err, code="VALIDATION") from err
    _scrub_sync_result(context, operation, obj, target_objs, result)
    writes = {
        ref: ["object", "mesh", "kind:shape_key_sync"]  # i18n: internal write tag
        for ref, entry in zip(params["targets"], result["targets"])
        if not ref.startswith("$") and entry.get("changed", 0) > 0
    }
    return _readback(obj, operation, target_read_only=True, writes=writes, **result)


def apply_cleanup(context, obj, operation):
    """Staged kernel for ``shape_key_cleanup``: safe empty/duplicate/broken-driver removal."""
    params = operation["parameters"]
    _mesh(context, obj)
    _require_private_keys(context, obj)
    try:
        result = sk.cleanup_shape_keys(
            obj, dry_run=False, remove_empty=params["remove_empty"],
            remove_duplicates=params["remove_duplicates"],
            remove_broken_drivers=params["remove_broken_drivers"],
            reset_values=params["reset_values"], include_animated=params["include_animated"],
            empty_epsilon=params["empty_epsilon"], dup_epsilon=params["dup_epsilon"],
            categories=params["categories"] or None, exclude_names=params["exclude_names"] or None,
            stage_originals=_stage_identity_map(context),
        )
    except analyze.ShapeKeyBudgetError as err:
        raise RefusalError("shape_key_cleanup: %s" % err, code="LIMIT_EXCEEDED") from err
    except ValueError as err:
        raise RefusalError("shape_key_cleanup: %s" % err, code="VALIDATION") from err
    mutated = result.pop("mutated", True)
    return _readback(obj, operation, **({"target_read_only": True} if not mutated else {}), **result)


def apply_batch(context, obj, operation):
    """Staged kernel for ``shape_key_batch``: set/zero/mute/unmute/solo/sort with optional mirror & keyframe."""
    params = operation["parameters"]
    _mesh(context, obj)
    key = _require_private_keys(context, obj)
    if params["frame"] is not None and key is not None:
        anim = getattr(key, "animation_data", None)
        if anim is not None and anim.action is not None:
            context.require_private(anim.action)
    sync_objs = []
    for ref in params["sync_targets"]:
        tgt = context.resolve(ref)
        _mesh(context, tgt)
        _require_private_keys(context, tgt)
        sync_objs.append(tgt)
    try:
        result = sk.batch_shape_keys(
            obj, params["mode"], values=params["values"] or None,
            categories=params["categories"] or None, query=params["query"],
            names=params["names"] or None, sync_targets=sync_objs or None,
            frame=params["frame"], scene=context.scene, view_layer=context.view_layer,
            stage_originals=_stage_identity_map(context), slot_extras=context.extras,
        )
    except ValueError as err:
        code = "INTERNAL_ERROR" if "Keyframe insertion failed" in str(err) else "VALIDATION"
        raise RefusalError("shape_key_batch: %s" % err, code=code) from err
    primary_mutated = result.pop("mutated", True)
    mutated_uids = set(result.pop("mutated_target_uids", ()))
    keyed_keys = result.pop("keyed_keys", [])
    if params["frame"] is not None and key is not None:
        anim = getattr(key, "animation_data", None)
        action = getattr(anim, "action", None)
        if action is not None and action not in context.owned_ids:
            context.track_id(action)
            live = context.extras.get("live_names", {}).get(operation["target"])
            if live is not None:
                action.name = live + "ShapeKeys"
        if keyed_keys:
            kept_values.follow_paths(
                context.extras, operation["target"],
                ['data.shape_keys.key_blocks["%s"].value' % bpy.utils.escape_identifier(k) for k in keyed_keys],  # i18n: RNA data path
            )
    writes = {
        ref: ["object", "mesh", "kind:shape_key_batch"]  # i18n: internal write tag
        for ref, tgt in zip(params["sync_targets"], sync_objs)
        if not ref.startswith("$") and tgt.session_uid in mutated_uids
    }
    extra = {}
    if not primary_mutated:
        extra["target_read_only"] = True
    if writes:
        extra["writes"] = writes
    return _readback(obj, operation, **extra, **result)


def evaluate_audit(reader, obj, check):
    """Read-only verification predicate for ``shape_key_audit`` with accurate K*N budget charging."""
    from .validation_reader import Inconclusive, context_value, resolve_target
    from .validation_spec import MAX_VERTICES

    if obj.type != "MESH":
        raise Inconclusive("shape_key_audit supports MESH objects only")
    if getattr(obj, "mode", "OBJECT") == "EDIT" or getattr(obj.data, "is_editmode", False):
        raise Inconclusive("Live Edit-mode shape key data is not available through the read-only reader")
    n_verts = len(obj.data.vertices)
    if n_verts > MAX_VERTICES:
        raise Inconclusive("Mesh vertex count exceeds shape_key_audit verification limits")

    key = getattr(obj.data, "shape_keys", None)
    k_non_basis = max(0, len(key.key_blocks) - 1) if key is not None else 0
    wants_geom = "max_empty" in check or "max_duplicates" in check
    if wants_geom and key is not None and not key.use_relative:
        raise Inconclusive("Absolute shape keys cannot be audited for relative empty/duplicate deltas")
    geom_cost = 1 + k_non_basis + (k_non_basis * n_verts)
    general_audit = not any(f in check for f in ("require_synced", "max_broken_drivers", "min_keys"))
    need_geometry = wants_geom or general_audit or (geom_cost <= reader.remaining)
    if need_geometry and key is not None and key.use_relative and k_non_basis > 0:
        reader.spend(geom_cost)
    else:
        reader.spend(1 + (len(key.key_blocks) if key is not None else 0))

    compare_objs = []
    for ref in check.get("compare_targets") or ():
        other = resolve_target(reader.context, ref)
        if other is None or other.type != "MESH":
            return False, {"missing_compare_target": ref, "present": other is not None}
        if len(other.data.vertices) > MAX_VERTICES:
            raise Inconclusive("Compare target vertex count exceeds shape_key_audit limits")
        other_key = getattr(other.data, "shape_keys", None)
        reader.spend(1 + (len(other_key.key_blocks) if other_key is not None else 0))
        compare_objs.append(other)

    source_live_obj_uid = source_live_key_uid = live_key = None
    originals = context_value(reader.context, "originals", None)
    if isinstance(originals, dict):
        live_obj = originals.get(check["target"])
        if live_obj is not None:
            source_live_obj_uid = int(live_obj.session_uid)
            live_key = getattr(getattr(live_obj, "data", None), "shape_keys", None)
            if live_key is not None:
                source_live_key_uid = int(live_key.session_uid)

    stage_orig = {key.session_uid: (key, live_key)} if (key is not None and live_key is not None) else None
    try:
        audit = sk.audit_shape_keys(
            obj, compare_targets=compare_objs,
            empty_epsilon=check.get("empty_epsilon", 1e-5), dup_epsilon=check.get("dup_epsilon", 1e-5),
            source_live_uid=source_live_key_uid, source_live_obj_uid=source_live_obj_uid,
            analyze_geometry=need_geometry, max_work=max(1, reader.remaining + k_non_basis * n_verts),
            stage_originals=stage_orig,
        )
    except analyze.ShapeKeyBudgetError as err:
        raise Inconclusive(str(err)) from err

    if isinstance(originals, dict) and audit.get("compare"):
        for ref, row in zip(check.get("compare_targets") or (), audit["compare"]):
            if ref in originals:
                row["target"] = originals[ref].name
    passed = True
    if "max_empty" in check:
        passed = passed and audit["empty_count"] <= check["max_empty"]
    if "max_duplicates" in check:
        passed = passed and audit["duplicate_count"] <= check["max_duplicates"]
    if "max_broken_drivers" in check:
        passed = passed and audit["broken_driver_count"] <= check["max_broken_drivers"]
    if "min_keys" in check:
        passed = passed and audit["non_basis_keys"] >= check["min_keys"]
    if check.get("require_synced"):
        passed = passed and bool(audit["compare"]) and all(
            row["matched_count"] >= 1 and row["unsynced_matched_count"] == 0 for row in audit["compare"])
    return passed, audit


_CATEGORY_ITEMS = [
    ("ALL", n_("All Categories"), n_("Apply to all shape key categories")),
    ("ARKIT", "ARKit", n_("Only ARKit shape keys")),  # i18n: ecosystem name
    ("VRCHAT", "VRChat", n_("Only VRChat shape keys")),  # i18n: ecosystem name
    ("MMD", "MMD", n_("Only MMD shape keys")),  # i18n: ecosystem name
    ("FACIAL", n_("Facial"), n_("Only facial shape keys")),
    ("BODY", n_("Body"), n_("Only body shape keys")),
    ("CORRECTIVE", n_("Corrective"), n_("Only corrective shape keys")),
    ("OTHER", n_("Other"), n_("Only other shape keys")),
]


class ANGELO_OT_shape_key_sync(bpy.types.Operator):
    bl_idname = "angelo.shape_key_sync"
    bl_label = "Sync Shape Keys"
    bl_description = "Link, unlink, or copy matching shape keys from the active mesh to other selected meshes"
    bl_options = {"REGISTER", "UNDO"}

    action: bpy.props.EnumProperty(
        name="Action",
        items=[("LINK", "Link Drivers", "Drive matching target shape keys from active mesh"),
               ("UNLINK", "Unlink Drivers", "Remove Angelo sync drivers from target meshes"),
               ("COPY_VALUES", "Copy Values", "One-shot copy of current values and mute states")],
        default="LINK",
    )
    match_mode: bpy.props.EnumProperty(
        name="Match Mode",
        items=[("EXACT", "Exact", "Exact name match"),
               ("CASE_INSENSITIVE", "Case-Insensitive", "Case-insensitive name match")],
        default="EXACT",
    )
    overwrite_drivers: bpy.props.BoolProperty(name="Overwrite Existing Drivers", default=False)
    match_ranges: bpy.props.BoolProperty(name="Match Slider Ranges", default=True)
    keep_values: bpy.props.BoolProperty(name="Keep Values on Unlink", default=True)
    all_drivers: bpy.props.BoolProperty(name="Unlink All Drivers", default=False)

    @classmethod
    def poll(cls, context):
        active = context.active_object
        return active is not None and active.type == "MESH" and context.mode == "OBJECT"

    def execute(self, context):
        source = context.active_object
        targets = [o for o in context.selected_objects if o.type == "MESH" and o != source]
        if not targets:
            self.report({"ERROR"}, rpt_("Select at least one target mesh in addition to the active source mesh"))
            return {"CANCELLED"}
        try:
            sk.check_writable_meshes(targets)
        except ValueError as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        snap = sk.snapshot_sync_state(targets)
        try:
            res = sk.sync_shape_keys(
                source, targets, action=self.action, match_mode=self.match_mode,
                overwrite_drivers=self.overwrite_drivers, match_ranges=self.match_ranges,
                keep_values=self.keep_values, all_drivers=self.all_drivers,
                depsgraph=context.evaluated_depsgraph_get(),
            )
        except Exception as err:
            sk.restore_sync_state(snap)
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        context.view_layer.update()
        count = res["linked"] if self.action == "LINK" else res["unlinked"] if self.action == "UNLINK" else res["copied"]
        self.report({"INFO"}, rpt_("Shape key {action} complete: {count} keys updated across {targets} targets",
                                   action=self.action.lower(), count=count, targets=len(targets)))
        return {"FINISHED"}


class ANGELO_OT_shape_key_cleanup(bpy.types.Operator):
    bl_idname = "angelo.shape_key_cleanup"
    bl_label = "Clean Up Shape Keys"
    bl_description = "Remove empty or duplicate shape keys and broken drivers while protecting Basis and animated keys"
    bl_options = {"REGISTER", "UNDO"}

    remove_empty: bpy.props.BoolProperty(name="Remove Empty Keys", default=True)
    remove_duplicates: bpy.props.BoolProperty(name="Remove Exact Duplicates", default=False)
    remove_broken_drivers: bpy.props.BoolProperty(name="Remove Broken Drivers", default=True)
    reset_values: bpy.props.BoolProperty(name="Reset Remaining Values", default=False)
    include_animated: bpy.props.BoolProperty(name="Include Animated/Driven Keys", default=False)
    empty_epsilon: bpy.props.FloatProperty(name="Empty Epsilon", default=1e-5, min=1e-7, max=1e-2, precision=6)
    dup_epsilon: bpy.props.FloatProperty(name="Duplicate Epsilon", default=1e-5, min=1e-7, max=1e-2, precision=6)

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and (
            (context.active_object is not None and context.active_object.type == "MESH")
            or any(o.type == "MESH" for o in context.selected_objects))

    def execute(self, context):
        raw_meshes = [o for o in context.selected_objects if o.type == "MESH"]
        if context.active_object is not None and context.active_object.type == "MESH" and context.active_object not in raw_meshes:
            raw_meshes.insert(0, context.active_object)
        meshes, seen_keys = [], set()
        for obj in raw_meshes:
            key = getattr(obj.data, "shape_keys", None)
            if key is None:
                meshes.append(obj)
            elif key.session_uid not in seen_keys:
                seen_keys.add(key.session_uid)
                meshes.append(obj)
        kwargs = dict(
            remove_empty=self.remove_empty, remove_duplicates=self.remove_duplicates,
            remove_broken_drivers=self.remove_broken_drivers, reset_values=self.reset_values,
            include_animated=self.include_animated, empty_epsilon=self.empty_epsilon, dup_epsilon=self.dup_epsilon,
        )
        try:
            sk.check_writable_meshes(meshes)
            for obj in meshes:
                sk.cleanup_shape_keys(obj, dry_run=True, **kwargs)
        except ValueError as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        tot_empty = tot_dup = tot_drv = tot_prot = 0
        for obj in meshes:
            res = sk.cleanup_shape_keys(obj, dry_run=False, **kwargs)
            tot_empty += len(res["removed_empty"])
            tot_dup += len(res["removed_duplicates"])
            tot_drv += res["removed_broken_drivers"]
            tot_prot += len(res["protected"])
        self.report({"INFO"}, rpt_(
            "Cleaned {meshes} meshes: {empty} empty, {dup} duplicate, {drivers} broken drivers removed ({protected} protected)",
            meshes=len(meshes), empty=tot_empty, dup=tot_dup, drivers=tot_drv, protected=tot_prot))
        return {"FINISHED"}


class ANGELO_OT_shape_key_batch(bpy.types.Operator):
    bl_idname = "angelo.shape_key_batch"
    bl_label = "Batch Shape Keys"
    bl_description = "Zero, mute, unmute, solo, or sort shape keys by category on the active mesh"
    bl_options = {"REGISTER", "UNDO"}

    mode: bpy.props.EnumProperty(
        name="Mode",
        items=[("ZERO", "Zero Values", "Reset matched shape keys to 0"),
               ("MUTE", "Mute", "Mute matched shape keys"),
               ("UNMUTE", "Unmute", "Unmute matched shape keys"),
               ("SOLO", "Solo", "Unmute matched shape keys and mute all others"),
               ("SORT_BY_CATEGORY", "Sort by Category", "Reorder keys by ecosystem category keeping Basis first")],
        default="ZERO",
    )
    category: bpy.props.EnumProperty(name="Category", items=_CATEGORY_ITEMS, default="ALL")
    query: bpy.props.StringProperty(name="Filter", default="")

    @classmethod
    def poll(cls, context):
        active = context.active_object
        return active is not None and active.type == "MESH" and context.mode == "OBJECT"

    def execute(self, context):
        cats = None if self.category == "ALL" else [self.category]
        try:
            sk.check_writable_meshes([context.active_object])
            res = sk.batch_shape_keys(
                context.active_object, self.mode, categories=cats, query=self.query or None,
                scene=context.scene, view_layer=context.view_layer,
            )
        except ValueError as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Shape key batch {mode}: {count} keys affected",
                                   mode=self.mode.lower(), count=res["affected"]))
        return {"FINISHED"}


class ANGELO_OT_shape_key_preset_save(bpy.types.Operator):
    bl_idname = "angelo.shape_key_preset_save"
    bl_label = "Save Shape Key Preset"
    bl_description = "Save the active mesh's shape key values and mute states to a JSON preset file"
    bl_options = {"REGISTER"}

    filepath: bpy.props.StringProperty(subtype="FILE_PATH")
    filter_glob: bpy.props.StringProperty(default="*.json", options={"HIDDEN"})
    check_existing: bpy.props.BoolProperty(default=True, options={"HIDDEN"})
    preset_name: bpy.props.StringProperty(name="Preset Name", default="Shape Key Preset")

    @classmethod
    def poll(cls, context):
        active = context.active_object
        return active is not None and active.type == "MESH" and getattr(active.data, "shape_keys", None) is not None

    def invoke(self, context, _event):
        if not self.filepath:
            self.filepath = "shape_key_preset.json"
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        if not self.filepath:
            self.report({"ERROR"}, rpt_("Choose a JSON file path"))
            return {"CANCELLED"}
        try:
            from . import owned_paths
            with owned_paths.vouched_during([bpy.path.abspath(self.filepath)], folder=False):
                res = sk.save_preset_file(context.active_object, self.filepath, name=self.preset_name or None)
        except (OSError, ValueError) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Saved shape key preset '{name}' ({keys} keys)", name=res["name"], keys=res["keys"]))
        return {"FINISHED"}


class ANGELO_OT_shape_key_preset_load(bpy.types.Operator):
    bl_idname = "angelo.shape_key_preset_load"
    bl_label = "Load Shape Key Preset"
    bl_description = "Load and apply a validated JSON shape key preset file to the active mesh"
    bl_options = {"REGISTER", "UNDO"}

    filepath: bpy.props.StringProperty(subtype="FILE_PATH")
    filter_glob: bpy.props.StringProperty(default="*.json", options={"HIDDEN"})
    apply_mutes: bpy.props.BoolProperty(name="Apply Mute States", default=True)

    @classmethod
    def poll(cls, context):
        active = context.active_object
        return active is not None and active.type == "MESH" and getattr(active.data, "shape_keys", None) is not None

    def invoke(self, context, _event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        if not self.filepath:
            self.report({"ERROR"}, rpt_("Choose a JSON preset file"))
            return {"CANCELLED"}
        try:
            sk.check_writable_meshes([context.active_object])
            res = sk.load_preset_file(context.active_object, self.filepath, apply_mutes=self.apply_mutes)
        except (OSError, ValueError) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(
            "Loaded preset '{name}': {applied} applied, {missing} missing, {skipped} driven skipped",
            name=res["name"], applied=res["applied"], missing=res["missing"], skipped=res["skipped_driven"]))
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_shape_key_sync, ANGELO_OT_shape_key_cleanup, ANGELO_OT_shape_key_batch,
    ANGELO_OT_shape_key_preset_save, ANGELO_OT_shape_key_preset_load,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
