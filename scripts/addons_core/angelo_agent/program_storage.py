# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Private native Main/bundle ownership, hydration and deterministic cleanup.

ProgramStorageMixin writes only its dedicated private temporary directories; hydration rebinds topology and audited node
provenance before evaluation; successful staging keeps temporary Main IDs out of UI ticks while failed cleanup retains
explicit protected residue instead of claiming isolation."""

import os
import shutil
from pathlib import Path

from . import owned_paths, program_cleanup
from .legacy_names import PROGRAM_STAGE
from .program_dependencies import Stage, SuspendedStage, MAX_STAGE_IDS, _bpy, _main_ids, _data_collections
from .program_jobs import ProgramError
from .program_stage_bundle import ProgramStageBundleMixin

# Compression remains the fallback. The native writer buffers at most 16 MiB
# and uses a plain file below that threshold; larger files use zstd. A failed
# plain write retries the buffered bytes compressed in the same temporary file.
STAGE_BUNDLE_COMPRESSION = True
STAGE_BUNDLE_COMPRESSION_MIN_SIZE = 16 * 1024 * 1024

# Main collection for each ID type, so removal never searches every collection.
_ID_COLLECTIONS = {"OBJECT": "objects", "MESH": "meshes", "MATERIAL": "materials", "NODETREE": "node_groups",
                   "SCENE": "scenes", "COLLECTION": "collections", "ACTION": "actions", "IMAGE": "images",
                   "TEXTURE": "textures", "CAMERA": "cameras", "LIGHT": "lights", "LIGHT_PROBE": "lightprobes",
                   "CURVE": "curves", "CURVES": "hair_curves", "ARMATURE": "armatures", "LATTICE": "lattices",
                   "WORLD": "worlds", "GREASEPENCIL": "annotations", "GREASEPENCIL_V3": "grease_pencils",
                   "POINTCLOUD": "pointclouds", "VOLUME": "volumes", "PARTICLE": "particles"}
_BATCH_ONLY_TYPES = frozenset({"CACHEFILE", "PAINTCURVE"})


def _spared_live(stage, identities):
    """The live stage IDs its teardown keeps as the document's (``stage_recheck``); all when its recheck cannot run."""
    from . import stage_recheck
    if not identities or not stage_recheck.eligible(stage):   # An ordinary stage never pays the inventory (r9).
        return set()
    try:   # Validated live IDs: the captured session number and type.
        return stage_recheck.spared(stage, program_cleanup._owned_cleanup_ids(identities))
    except Exception as error:   # noqa: BLE001
        stage_recheck.unproven(stage, error, identities)
        return set(identities)


def _main_collection(block):
    """The Main collection that owns this block, or None for an embedded ID."""
    data = _bpy().data
    name = _ID_COLLECTIONS.get(getattr(block, "id_type", None))
    collection = getattr(data, name, None) if name else None
    if collection is not None:
        found = collection.get(block.name)
        if found is not None and found == block:
            return collection
    for collection in _data_collections():
        if any(candidate == block for candidate in collection):
            return collection
    return None


class ProgramStorageMixin(ProgramStageBundleMixin):
    memory_staging = True

    def _remove_bundle(self, bundle):
        if not owned_paths.may_write(bundle):
            return   # A cleanup: only what C says Angelo may remove, never raised.
        path = Path(bundle)
        # Only locally-created dedicated directories are removed; no caller
        # supplied path ever enters this private cleanup boundary.
        from . import private_cleanup, private_roots, stage_bundle_folder
        if stage_bundle_folder.remove(path):   # One of this process's bundles: its shared folder stays.
            return
        # An earlier layout's or process's folder of its own, wherever Angelo made it (the scratch root).
        if private_cleanup.owns(path.parent, "angelo-native-preview-"):
            shutil.rmtree(path.parent, ignore_errors=True)
            private_roots.prune()   # Its handle goes with it.

    def _remove_ids(self, ids):
        """Remove exactly these blocks under one guard; returns VERIFIED_REMOVAL.

        Identities are captured from the given blocks, so the remover takes
        them directly; the guard's post-removal check proves none remain.
        """
        from .exact_fence import end
        end()  # Deleting IDs changes Main.
        identities = program_cleanup.cleanup_identities(ids)
        from .program_commit_scope import for_backend
        scope = for_backend(self)
        return program_cleanup._remove_owned(
            identities, lambda: scope.delete_stage(tuple(ids)) if scope else self._remove_ids_unchecked(ids))

    def _remove_ids_unchecked(self, ids):
        from .exact_fence import end
        end()  # Deleting IDs changes Main.
        from .program_commit_scope import for_backend
        scope = for_backend(self)
        if scope is not None:
            return scope.delete_stage(tuple(ids))
        bpy = _bpy()
        unique = {}
        for block in ids:
            try:
                if block is not None:
                    unique[block.session_uid] = block
            except ReferenceError:
                continue  # Freed by an earlier attempt; never dereference it again.
        # Each individual removal scans Main and remaps users. A batch pays for
        # that once, useful in object/collection-heavy scenes or large stages.
        # Keep the cheaper individual path for small scenes, as measured.
        if (len(getattr(bpy.data, "objects", ())) >= 1024 or
                len(getattr(bpy.data, "collections", ())) >= 256 or len(unique) >= 32):
            owned = [block for block in unique.values()
                     if _main_collection(block) is not None or getattr(block, "id_type", None) in _BATCH_ONLY_TYPES]
            if owned:
                bpy.data.batch_remove(ids=owned)
            return  # The enclosing immutable-identity guard still verifies removal.
        # Objects and scenes first release dependent mesh/material/action users.
        ordered = sorted(unique.values(), key=lambda block: 0 if isinstance(block, bpy.types.Object) else 1 if isinstance(block, bpy.types.Scene) else 2)
        batch_only = []
        for block in ordered:
            try:
                collection = _main_collection(block)
                if collection is not None:
                    collection.remove(block, do_unlink=True)
                elif getattr(block, "id_type", None) in _BATCH_ONLY_TYPES:
                    batch_only.append(block)
            except ReferenceError:
                continue  # Embedded IDs may have been freed with their owner.
        if batch_only:
            bpy.data.batch_remove(ids=batch_only)

    def _remove_stage_ids(self, stage, keep):
        from .exact_fence import end
        end()  # Deleting IDs changes Main.
        from . import stage_recheck, stage_routes
        # Its last check's allowance never outlives its IDs; a pending refusal is kept for discard to report.
        stage._pending_violation = stage_routes.forget(stage) or getattr(stage, "_pending_violation", None)
        try:   # An inventory that cannot run removes nothing: the stage's IDs are kept and the teardown says so.
            ids = list(stage.owned_ids) + (list(stage.context.created_ids) if stage.context else [])
            stage._cleanup_identities = program_cleanup.cleanup_identities(ids, getattr(stage, "_cleanup_identities", None))
        except Exception as error:   # noqa: BLE001
            stage_recheck.unproven(stage, error, getattr(stage, "_cleanup_identities", None) or ())
            raise stage_recheck.unproven_error(stage) from error
        identities = {uid: kind for uid, kind in stage._cleanup_identities.items() if uid not in keep}
        (getattr(stage, "extras", None) or {}).pop("cleanup_unproven", None)   # This teardown's recheck decides afresh.
        spared = _spared_live(stage, identities)
        if spared:   # Kept as the document's: out of the removal, native or ordinary, like any kept ID.
            keep = set(keep) | spared
            identities = {uid: kind for uid, kind in identities.items() if uid not in spared}
        from .program_commit_scope import for_backend
        scope = for_backend(self)
        if scope is not None:
            live = program_cleanup._owned_cleanup_ids(stage._cleanup_identities)
            roots = tuple(block for uid, block in live.items() if uid not in keep)
            retained = tuple(block for uid, block in live.items() if uid in keep)
            program_cleanup._remove_owned(identities, lambda: scope.delete_stage(roots, retained))
        elif identities:   # Everything spared: no second inventory for an empty removal.
            program_cleanup._remove_owned(
                identities, lambda: self._remove_ids(list(program_cleanup._owned_cleanup_ids(identities).values())))
        if (getattr(stage, "extras", None) or {}).get("cleanup_unproven"):
            raise stage_recheck.unproven_error(stage)

    def discard(self, stage):
        self.ensure_main_thread()
        from .exact_fence import end
        end()  # Deleting IDs changes Main.
        if isinstance(stage, SuspendedStage):
            if stage.native_owner is not None:
                from _bpy import _angelo_stage
                _angelo_stage.discard(stage.native_owner)
            elif stage.bundle:
                self._remove_bundle(stage.bundle)
        else:
            try:
                self._remove_stage_ids(stage, keep=set())
            finally:
                if stage.bundle:
                    self._remove_bundle(stage.bundle)
            pending = getattr(stage, "_pending_violation", None)
            stage._pending_violation = None
            if pending is not None and pending[2]:
                # Tripwire: evaluation built artist data (partial_changes_possible); stopped evaluation changed nothing.
                error = ProgramError(pending[0], code=pending[1])
                error.partial_changes_possible = True
                raise error
