# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Private stage serialization and hydration using the storage owner's cleanup rights.

``program_cleanup`` retains shared cleanup state and ``program_storage`` retains patchable dependencies.
Methods resolve those named dependencies at call time; this base owns no resources.
"""


import contextlib
import copy

from . import owned_paths, stage_bundle_folder
from .program_jobs import ProgramError

_BUNDLE_LINKS = "_angelo_bundle_link_counts"
_BUNDLE_NLA_TWEAK = "_angelo_bundle_nla_tweak"
# Non-persisted IDWALK_CB_* bitmask from BKE_lib_query.hh for older binaries without persisted_link_counts.
_BLENDER_NON_PERSISTED_MASK = (1 << 4) | (1 << 5) | (1 << 6) | (1 << 9) | (1 << 10) | (1 << 11) | (1 << 20)


def _has_nla_tweak_mode(blocks):
    """True when any staged ID, owned Key, or embedded node tree is in NLA tweak mode."""
    seen = set()
    for block in blocks:
        for candidate in (block, getattr(block, "shape_keys", None), getattr(block, "node_tree", None)):
            if candidate is None:
                continue
            ptr = candidate.as_pointer()
            if ptr in seen:
                continue
            seen.add(ptr)
            if getattr(candidate, "is_nla_tweakmode", False):
                return True
            anim = getattr(candidate, "animation_data", None)
            if anim is not None and getattr(anim, "use_tweak_mode", False):
                return True
    return False


def _link_counts(root, blocks, *, renamed=None):
    """Forward-reachable persisted ID pointer counts across ``blocks`` from ``root`` for bundle parity."""
    from . import stage_links
    if root is None or not stage_links.available():
        return None
    mod = stage_links._module()
    holders = stage_links._holders(blocks)
    by_ptr = {block.as_pointer(): block for block in holders}
    if root.as_pointer() not in by_ptr:
        holders.append(root)
        by_ptr[root.as_pointer()] = root
    native_count = getattr(mod, "persisted_link_counts", None)
    if callable(native_count):
        totals, raw_per_id = native_count(root, holders)
        per_id = {}
        for ptr, bucket in raw_per_id.items():
            owner = by_ptr.get(ptr)
            if owner is not None:
                name = renamed.get(ptr, owner.name) if renamed else owner.name
                per_id[owner.id_type + ":" + name] = dict(bucket)
        return {"totals": dict(totals), "per_id": per_id}
    non_persisted = 0
    for attr in ("LINK_LOOPBACK", "LINK_EMBEDDED", "LINK_EMBEDDED_NOT_OWNING",
                 "LINK_INTERNAL", "LINK_READFILE_IGNORE", "LINK_WRITEFILE_IGNORE", "LINK_HASH_IGNORE"):
        non_persisted |= int(getattr(mod, attr, 0))
    if int(getattr(mod, "LINK_LOOPBACK", 0)) == (1 << 6):
        non_persisted |= _BLENDER_NON_PERSISTED_MASK
    owned = set(by_ptr)
    by_owner = {}
    for owner, _holder, target, flags in mod.links(holders):
        if flags & non_persisted:
            continue
        by_owner.setdefault(owner.as_pointer(), []).append((owner, target))
    seen, queue = {root.as_pointer()}, [root.as_pointer()]
    while queue:
        cur = queue.pop()
        for _owner, target in by_owner.get(cur, ()):
            tp = target.as_pointer()
            if tp in owned and tp not in seen:
                seen.add(tp)
                queue.append(tp)
    totals, per_id = {}, {}
    for ptr in seen:
        for owner, target in by_owner.get(ptr, ()):
            o_kind, t_kind = owner.id_type, target.id_type
            t_key = o_kind + ":" + t_kind
            totals[t_key] = totals.get(t_key, 0) + 1
            name = renamed.get(ptr, owner.name) if renamed else owner.name
            bucket = per_id.setdefault(o_kind + ":" + name, {})
            bucket[t_kind] = bucket.get(t_kind, 0) + 1
    return {"totals": totals, "per_id": per_id}


def _verify_hydrated_links(scene, ids, held, expected):
    """Fail closed when bundle write/load silently dropped any staged ID pointer."""
    if not expected:
        return
    renamed = {block.as_pointer(): old for (_kind, old), block in (held or {}).items()}
    actual = _link_counts(scene, ids, renamed=renamed)
    if actual is None:
        return
    a_totals, a_per_id = actual["totals"], actual["per_id"]
    for key, before_count in expected.get("totals", {}).items():
        if a_totals.get(key, 0) < before_count:
            raise ProgramError(
                "The hydrated preview lost a staged datablock reference (%s: %d -> %d)"
                % (key, before_count, a_totals.get(key, 0)),
                code="INTERNAL_ERROR",
            )
    for id_key, before_map in expected.get("per_id", {}).items():
        after_map = a_per_id.get(id_key)
        if after_map is None:
            continue  # Concurrent preview hydration may suffix names (.001); totals above still enforce parity.
        for t_kind, before_count in before_map.items():
            if after_map.get(t_kind, 0) < before_count:
                raise ProgramError(
                    "The hydrated preview lost a staged datablock reference (%s -> %s: %d -> %d)"
                    % (id_key, t_kind, before_count, after_map.get(t_kind, 0)),
                    code="INTERNAL_ERROR",
                )


class ProgramStageBundleMixin:
    __slots__ = ()

    def retain_stage(self, stage):
        """File-backed immutable snapshot for previews and temporary inspection.

        Inspection callers must never mutate the active job's retained graph.
        Materialize it once, then use the existing independent hydration path.
        """
        from . import program_storage as storage
        from .stage_borrowing import borrows_any
        if isinstance(stage, storage.SuspendedStage) and stage.native_owner is None and not borrows_any(stage):
            return stage
        resident = self.resume_stage(stage)
        try:
            self.unborrow(resident)  # Inspected or accepted later: no live material in it.
            return self.suspend_stage(resident, use_memory=False)
        except Exception:
            self.discard(resident)
            raise

    def suspend_stage(self, stage, *, use_memory=True):
        from .exact_fence import end
        end()  # Evaluation, transfer of ownership or serialization follows.
        from . import program_storage as storage
        if isinstance(stage, storage.SuspendedStage):
            return stage
        self.ensure_main_thread()
        from .program_material_facts import snapshot_provenance
        snapshot_provenance(stage)
        # libraries.write copies view-layer bases; a newly-created alias must
        # be synced first, but only AFTER a conservative topology preflight.
        if stage.context is not None:
            self._update_stage(stage)
            from .program_preimages import verify_stage
            verify_stage(self, stage)
        metadata = {}
        if stage.context is not None:
            from .action_kernels import node_metadata
            metadata = node_metadata(stage.context)
        from . import stage_new_objects
        made = stage_new_objects.remember(stage)  # Their names are free in Main while suspended (stage_new_objects).
        from . import stage_links, stage_routes
        stage_routes.audit(stage)  # Whatever evaluated it since its last check stayed private (else refused).
        stage_routes.forget(stage)  # A resumed stage is checked afresh (its IDs may move).
        from .stage_borrowing import release, restore
        try:
            released = release(stage)  # Clear just the proved material slots.
            stage_links.stand_in(self, stage, released)  # Substitute any other edges before writing the bundle.
            return self._suspend(stage, storage, made, metadata, use_memory)
        except Exception:
            with contextlib.suppress(Exception):  # The suspension's own failure is the one reported.
                restore(stage)
            with contextlib.suppress(Exception):
                stage_links.live(stage)  # Still resident: it reads the live data again.
            raise

    def _suspend(self, stage, storage, made, metadata, use_memory):
        from . import program_cleanup as cleanup, stage_new_objects
        extras_copy = dict(getattr(stage, "extras", {}))
        if "program_operations" not in extras_copy:
            raw_ops = (getattr(getattr(stage, "context", None), "operations", None)
                       or ((getattr(stage, "binding", None) or {}).get("program") or {}).get("operations") or ())
            if raw_ops:
                extras_copy["program_operations"] = [copy.deepcopy(op) for op in raw_ops]
        descriptor = storage.SuspendedStage("", stage.scene.name, stage.binding,
                                    {handle: obj.name for handle, obj in stage.objects.items()},
                                    {alias: obj.name for alias, obj in stage.context.aliases.items()} if stage.context else {},
                                    {key: sorted(value) for key, value in stage.changes.items()}, dict(stage.logical_names),
                                    {obj.name: value for obj, value in stage.context.topology_versions.items()} if stage.context else {},
                                    {group.name: value for group, value in stage.context.node_bounds.items()} if stage.context else {},
                                    metadata, extras=extras_copy)
        if use_memory and self.memory_staging:
            from _bpy import _angelo_stage
            ids = list(stage.owned_ids) + (list(stage.context.created_ids) if stage.context else [])
            owned = list(cleanup._owned_cleanup_ids(cleanup.cleanup_identities(ids)).values())
            owner = _angelo_stage.detach(stage.scene, owned, self.scene)
            if owner is not None:
                from .card_identity import stage_membership_changed
                stage_membership_changed()
                descriptor.native_owner, descriptor.resident = owner, stage
                if stage.bundle:
                    self._remove_bundle(stage.bundle)
                    stage.bundle = ""
                return descriptor
        bundle = stage_bundle_folder.new_bundle()   # One private folder per process (stage_bundle_folder).
        try:
            from . import stage_links
            blocks = stage_links._blocks(stage)
            link_snap = _link_counts(stage.scene, blocks)
            if link_snap is not None:
                descriptor.extras[_BUNDLE_LINKS] = link_snap
            if _has_nla_tweak_mode(blocks):
                descriptor.extras[_BUNDLE_NLA_TWEAK] = True
            stage_new_objects.mark(made)  # Only the private bundle holds the marker; loading removes it.
            storage._bpy().data.libraries.write(str(bundle), {stage.scene}, path_remap="ABSOLUTE", fake_user=False,
                                       compress=storage.STAGE_BUNDLE_COMPRESSION,
                                       _compression_min_size=storage.STAGE_BUNDLE_COMPRESSION_MIN_SIZE)
            storage.os.chmod(owned_paths.require_writable(bundle), 0o600)
            descriptor.bundle = str(bundle)
            self._remove_stage_ids(stage, keep=set())
            descriptor.extras.update(stage.extras)   # What its teardown kept as the document's (stage_recheck).
            if stage.bundle:
                self._remove_bundle(stage.bundle)
            return descriptor
        except Exception:
            stage_new_objects.unmark(made)
            stage_bundle_folder.remove(bundle)
            raise

    def can_commit_resident(self, stage, *, fresh=False):
        """Whether a single-poll resident stage can commit directly without suspend->rehydrate.

        Requires a fresh stage created in this poll, <=2048 owned IDs, no Sculpt/Edit objects in
        Main, and a passing native `register_resident(..., None)` ownership/isolation preflight
        BEFORE `commit_started` is journaled so ineligible stages cleanly fall back to suspend/rehydrate.
        """
        from . import program_cleanup as cleanup, program_storage as storage, program_undo
        from .program_preimages import BEFORE
        if not fresh or isinstance(stage, storage.SuspendedStage) or BEFORE in getattr(stage, "binding", {}):
            return False
        try:
            bpy = storage._bpy()
            for obj in getattr(bpy.data, "objects", ()):
                mode = getattr(obj, "mode", "OBJECT")
                if mode == "SCULPT" or (isinstance(mode, str) and mode.startswith("EDIT")):
                    return False
            ids = list(stage.owned_ids) + (list(stage.context.created_ids) if stage.context else [])
            owned = list(cleanup._owned_cleanup_ids(cleanup.cleanup_identities(ids)).values())
            if not (1 <= len(owned) <= 2048):
                return False
        except Exception:
            return False
        if program_undo.native_bridge() is not None:
            try:
                from _bpy import _angelo_stage
            except ImportError:
                return False
            register_fn = getattr(_angelo_stage, "register_resident", None)
            if not callable(register_fn):
                return False
            try:
                if not register_fn(stage.scene, owned, self.scene, None):
                    return False
            except Exception:
                return False
        return True

    def _register_resident_stage(self, stage, scope):
        """Bind native Undo cleanup authority for a resident stage without detach/attach."""
        from _bpy import _angelo_stage
        from . import program_cleanup as cleanup
        ids = list(stage.owned_ids) + (list(stage.context.created_ids) if stage.context else [])
        owned = list(cleanup._owned_cleanup_ids(cleanup.cleanup_identities(ids)).values())
        return bool(_angelo_stage.register_resident(stage.scene, owned, self.scene, scope.native_scope))

    def resume_stage(self, stage):
        from .exact_fence import end
        end()  # Hydration adds IDs, and validation evaluates them.
        from . import program_cleanup as cleanup, program_storage as storage
        if not isinstance(stage, storage.SuspendedStage):
            from .program_commit_scope import for_backend
            scope = for_backend(self)
            if scope is not None and not self._register_resident_stage(stage, scope):
                raise ProgramError("The resident stage could not prove native commit ownership", code='INTERNAL_ERROR')
            return stage
        self.check_context(stage.binding)
        cleanup.require_cleanup_complete()
        from .program_commit_scope import for_backend
        from .program_preimages import verify_stage
        scope = for_backend(self)
        if stage.native_owner is not None:
            from _bpy import _angelo_stage
            try:
                if scope is None:
                    _angelo_stage.attach(stage.native_owner)
                else:
                    _angelo_stage.attach(stage.native_owner, scope.native_scope)
                from .card_identity import stage_membership_changed
                stage_membership_changed()
                from .stage_borrowing import restore
                restore(stage.resident)  # The live materials it reads, back in their slots (or STALE).
                from . import stage_links
                stage_links.live(stage.resident)  # Its links to live data, from the stand-ins (or STALE).
                from .program_material_facts import snapshot_provenance
                from . import stage_new_objects
                stage_new_objects.reattached(stage.resident)  # Blender renames one whose name was taken meanwhile.
                snapshot_provenance(stage.resident)
                if stage.resident.context is not None:
                    stage.resident.context.live_scene = self.scene
                    stage.resident.context._stage_owned_ids = stage.resident.owned_ids
                    if not getattr(stage.resident.context, "operations", ()):
                        raw_ops = (stage.extras.get("program_operations")
                                   or ((stage.binding or {}).get("program") or {}).get("operations") or ())
                        stage.resident.context.operations = tuple(copy.deepcopy(op) for op in raw_ops)
                # The same originals, RNA values and kernel authority survive;
                # the preflight and exact validity checks still precede evaluation.
                self.validate_stage(stage.resident)
                verify_stage(self, stage.resident)
                return stage.resident
            except Exception as error:
                ids = list(stage.resident.owned_ids) + (list(stage.resident.context.created_ids)
                                                       if stage.resident.context else [])
                identities = cleanup.cleanup_identities(ids)
                try:
                    roots = tuple(cleanup._owned_cleanup_ids(identities).values())
                    cleanup._remove_owned(identities, lambda: scope.delete_stage(roots) if scope else self._remove_ids(roots))
                except ProgramError as cleanup_error:
                    raise cleanup._hydration_cleanup_error(error, cleanup_error) from error
                raise
        path = storage.Path(stage.bundle)
        if path.is_symlink() or not path.is_file() or path.parent.is_symlink():
            raise ProgramError("The private staged preview bundle is unavailable", code='INTERNAL_ERROR')
        bpy = storage._bpy()
        before = set(storage._main_ids()) if scope is None else None
        try:
            load_kwargs = {"link": False}
            if scope:
                load_kwargs["_angelo_capture"] = scope.native_scope
            if stage.extras.get(_BUNDLE_NLA_TWEAK):
                load_kwargs["_angelo_preserve_nla_tweakmode"] = True
            with bpy.data.libraries.load(str(path), **load_kwargs) as (source, destination):
                if source.scenes != [stage.scene_name]:
                    raise ProgramError("A retained bundle does not contain its exact private scene", code='INTERNAL_ERROR')
                destination.scenes = [stage.scene_name]
            scene = destination.scenes[0]
            if scene is None or not scene.get(storage.PROGRAM_STAGE[0]):
                raise ProgramError("A retained preview is not an admitted native stage", code='INTERNAL_ERROR')
            ids = (list(scope.stage_owned_ids()) if scope else
                   [block for uid, block in storage._main_ids().items() if uid not in before])
            # bpy.data.shape_keys has no remove(), so Main scans skip it: a Key
            # is owned through its mesh, curve or lattice, as when it was staged.
            if scope is None:
                ids += [block.shape_keys for block in ids if getattr(block, "shape_keys", None) is not None]
            if len(ids) > storage.MAX_STAGE_IDS:
                raise ProgramError("The hydrated preview exceeds its owned ID budget", code='LIMIT_EXCEEDED')
            collection = scene.collection.children[0]
            from . import stage_new_objects
            held = stage_new_objects.loaded(ids)  # Created IDs by the name they had, whatever name they hold now.
            objects = {handle: scene.objects.get(name) for handle, name in stage.object_names.items()}
            aliases = {alias: held.get(("OBJECT", name)) or scene.objects.get(name) for alias, name in stage.aliases.items()}
            if any(obj is None for obj in list(objects.values()) + list(aliases.values())):
                raise ProgramError("The retained preview lost an exact staged target", code='INTERNAL_ERROR')
            from .action_kernels import StagedActionContext, restore_node_metadata
            bound_scene = stage.binding.get("scene")
            extras = dict(stage.extras)
            expected_links = extras.pop(_BUNDLE_LINKS, None)
            extras.pop(_BUNDLE_NLA_TWEAK, None)
            _verify_hydrated_links(scene, ids, held, expected_links)
            moved = {}
            for (kind, old), block in held.items():
                if block.name != old:
                    moved.setdefault(kind, {})[old] = block.name
            stage_new_objects.reloaded(extras, held)  # New objects keep their stage-local numbers (settings seal).
            stage_new_objects.follow(extras, moved)
            suspended = {block.as_pointer(): old for (kind, old), block in held.items() if kind == "OBJECT"}
            raw_ops = extras.get("program_operations") or ((stage.binding or {}).get("program") or {}).get("operations") or ()
            program_ops = tuple(copy.deepcopy(op) for op in raw_ops)
            context = StagedActionContext(scene, collection, objects=objects, aliases=aliases,
                                          owned_ids=ids, view_layer=scene.view_layers[0],
                                          scene_handles=(bound_scene["handle"],) if bound_scene else (), extras=extras,
                                          operations=program_ops)
            context._stage_owned_ids = ids
            context.live_scene = self.scene
            for obj in scene.objects:
                context.topology_versions[obj] = stage.topology_versions.get(suspended.get(obj.as_pointer(), obj.name), 0)
            for group in ids:
                if isinstance(group, bpy.types.NodeTree) and group.name in stage.node_bounds:
                    context.node_bounds[group] = stage.node_bounds[group.name]
            restore_node_metadata(context, stage.node_metadata)
            context.originals = stage.binding["originals"]  # Kernel-side route checks know the bound objects too.
            context.collider_binding = stage.binding.get("colliders")
            hydrated = storage.Stage(scene, collection, scene.view_layers[0], stage.binding, context=context,
                             objects=objects, originals=stage.binding["originals"], owned_ids=ids,
                             changes={key: set(value) for key, value in stage.changes.items()},
                             logical_names=dict(stage.logical_names), bundle=stage.bundle, extras=extras)
            from .program_material_facts import restore_provenance
            restore_provenance(hydrated)
            from .stage_borrowing import restore
            restore(hydrated)  # The live materials it reads, back in their slots (or STALE).
            from . import stage_links
            stage_links.live(hydrated)  # Its links to live data, from the stand-ins (or STALE).
            # Admission/preflight precedes every evaluated update, including a
            # hydrated scene with persisted kernel authority.
            self.validate_stage(hydrated)
            verify_stage(self, hydrated)
            return hydrated
        except Exception as error:
            new = (list(scope.stage_owned_ids()) if scope else
                   [block for uid, block in storage._main_ids().items() if uid not in before])
            identities = cleanup.cleanup_identities(new)
            try:
                cleanup._remove_owned(identities, lambda: scope.delete_stage(tuple(new)) if scope else self._remove_ids(new))
            except ProgramError as cleanup_error:
                raise cleanup._hydration_cleanup_error(error, cleanup_error) from error
            raise
