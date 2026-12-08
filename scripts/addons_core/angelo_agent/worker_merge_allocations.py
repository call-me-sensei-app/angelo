# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Ownership of one worker merge's allocations across Blender callbacks."""

from contextlib import contextmanager, suppress

from . import live_windows, worker_material_check as ids
from .display_text import Text
from .id_session import original_uid
from .refusal_codes import RefusalError


class MergeAllocations:
    def __init__(self, window):
        from .scene_queries import document_epoch
        self.epoch = document_epoch()
        self.window_uid = window.session_uid
        self.scene_uid = original_uid(window.scene)
        self.view_uid = window.view_layer.angelo_lifetime
        self.uids = set()
        self.complete = True

    def same_document(self):
        from .scene_queries import document_epoch
        return document_epoch() == self.epoch

    def window(self):
        import bpy
        window = live_windows.find(bpy.context.window_manager, live_windows.session(self.window_uid)) if self.same_document() else None
        if (window is None or original_uid(window.scene) != self.scene_uid
                or window.view_layer.angelo_lifetime != self.view_uid):
            raise RefusalError(Text("The document, scene or view layer changed during the worker merge."),
                               code="STALE_CONTEXT")
        return window

    def own(self, block):
        """Record the result of a successful allocation before editing or linking it."""
        self.uids.add(original_uid(block))
        return block

    def make_local(self, block, introduced):
        """Track both outcomes of ID.make_local in the append that owns the linked ID."""
        key = getattr(block, "shape_keys", None)
        sources = (block,) if key is None else (block, key)
        before = [(item, original_uid(item)) for item in sources]
        try:
            local = block.make_local()
        finally:
            # Blender renews the numbers of IDs localized in place, including their owned shape keys.
            for item, previous in before:
                current = original_uid(item)
                if current != previous and previous in self.uids:
                    self.uids.remove(previous)
                    self.uids.add(current)
                    if previous in introduced:
                        introduced.remove(previous)
                        introduced.add(current)
        if local is not None and original_uid(local) != original_uid(block):
            introduced.add(original_uid(self.own(local)))
            local_key = getattr(local, "shape_keys", None)
            if local_key is not None and (key is None or original_uid(local_key) != original_uid(key)):
                introduced.add(original_uid(self.own(local_key)))
        return local

    @contextmanager
    def importing(self):
        """Record the native loader's allocations, including indirect IDs and temporary libraries.

        Blender calls the pre handlers before allocating and the post handlers after finalizing the native
        append. Take both snapshots next to that native work, so IDs made by the public handlers on either
        side (including a nested import) do not join this merge's ownership.
        """
        import bpy
        handlers = bpy.app.handlers
        before, depth, captured = None, 0, False
        introduced = set()

        def enter(_context):
            nonlocal depth
            depth += 1

        def snapshot(_context):
            nonlocal before
            if depth == 1 and not captured and self.same_document():
                before = ids.ids()

        def capture(_context):
            nonlocal depth, captured
            depth -= 1
            if depth == 0 and before is not None and not captured and self.same_document():
                introduced.update(ids.ids() - before)
                self.uids.update(introduced)
                captured = True

        handlers.blend_import_pre.insert(0, enter)
        handlers.blend_import_pre.append(snapshot)
        handlers.blend_import_post.insert(0, capture)
        try:
            yield introduced
        finally:
            if before is not None and not captured:
                self.complete = False
            for callbacks, callback in ((handlers.blend_import_pre, enter), (handlers.blend_import_pre, snapshot),
                                        (handlers.blend_import_post, capture)):
                with suppress(ValueError):
                    callbacks.remove(callback)
        if not captured:
            raise RefusalError(Text("Angelo could not confirm which data the worker part added."), code="CLEANUP_FAILED")
        self.window()

    def discard(self, blocks):
        import bpy
        removed = {original_uid(block) for block in blocks}
        bpy.data.batch_remove(blocks)
        self.uids.difference_update(removed)

    def _ownership(self):
        import bpy
        for scene in getattr(bpy.data, "scenes", ()):
            for layer in getattr(scene, "view_layers", ()):
                getattr(layer, "active_layer_collection", None)
        blocks = ids.main_ids(self.uids)
        if len(blocks) != len(self.uids):
            raise self._ownership_changed()
        return {original_uid(block): {original_uid(user) for user in users}
                for block, users in bpy.data.user_map(subset=list(blocks.values())).items()}

    @staticmethod
    def _ownership_changed():
        return RefusalError(Text("A worker merge datablock or one of its users changed before the merge finished."),
                           code="STALE_DEPENDENCY")

    def evaluate(self, view_layer):
        from .worker_placement import evaluated
        before = self._ownership()

        def revalidate():
            window = self.window()
            if self._ownership() != before:
                raise self._ownership_changed()
            return window.view_layer

        return evaluated(view_layer, revalidate)

    def rollback(self):
        """The current Main can only be cleaned while it still has the captured document epoch."""
        if not self.same_document():
            return False
        ids.remove_owned(self.uids)
        return self.complete
