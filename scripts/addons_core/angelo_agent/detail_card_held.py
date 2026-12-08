# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Detail Kit card's mesh and cable objects, held by identity (split from ``detail_card``, 500-line rule).

``card_identity``; doc/angelo/ui_kit.rst, "Cards hold user data by identity": a rename is followed, a deleted one
refuses Add with its name (``card_identity.GONE``), and another object that takes an old name, in any scene, is
never used.
"""

from .card_identity import GONE  # noqa: F401  (detail_card shows it)
from .launch_view import LAYER_GONE  # noqa: F401  (detail_card shows it)


class HeldTargets:
    def hold_targets(self, mesh, anchors):
        """``mesh`` and ``anchors``: objects (a name is a host test's stand-in: shown, never found later)."""
        from .card_identity import Held, Ref
        self._mesh, self._anchors = Ref(mesh), Held()
        self._anchor_keys = [self._anchors.add(item) for item in anchors]

    @property
    def mesh(self):
        """The mesh's name now, or None."""
        return self._mesh.name or None

    @property
    def anchors(self):
        """The cable objects' names now (their last names once deleted: ``gone`` refuses Add then)."""
        self._anchors.resolve(self._anchor_keys)
        return [self._anchors.label(key) for key in self._anchor_keys]

    def mesh_object(self):
        return self._mesh.get()

    def in_launch(self, bpy, window):
        """The card's window outside; its launch's scene and view layer, with that layer's active and edit object,
        inside (Blender reads them from the window's own layer; W-20 review r2 MUST-5). The Add then lays out, links
        and selects in that layer; ``DetailError`` (layer_gone) once it is deleted, before anything changes."""
        import contextlib
        from . import detail_system, launch_view
        layer = launch_view.layer_of(self, window)
        if layer is None and launch_view.gone(self):
            raise detail_system.refuse("the card's view layer is gone", "layer_gone")
        if layer is None:   # No launch layer to lose (a card without a launch): no window shows its scene.
            raise detail_system.refuse("no window shows the card's scene", "not_in_scene")
        active = layer.objects.active
        stack = contextlib.ExitStack()
        stack.enter_context(bpy.context.temp_override(window=window))
        stack.enter_context(bpy.context.temp_override(
            scene=layer.id_data, view_layer=layer, active_object=active, object=active,
            edit_object=active if active is not None and active.mode == "EDIT" else None))
        return stack

    def anchors_shown(self, bpy):
        """The cable objects themselves, each in the context's view layer, checked before any mode change: one it
        does not show refuses (not_in_scene)."""
        from . import detail_system
        found = self._anchors.resolve(self._anchor_keys)
        objects = [found[key] for key in self._anchor_keys if found.get(key) is not None]
        shown = bpy.context.view_layer.objects
        if any(shown.get(obj.name) != obj for obj in objects):
            raise detail_system.refuse("an anchor is not in this view layer", "not_in_scene")
        return objects

    def gone(self, page):
        """The name of a held object ``page``'s Add would use that was deleted since, else None."""
        if page in {"panels", "pieces"} and self._mesh and self._mesh.get() is None:
            return self._mesh.last
        if page == "cables":
            gone = self._anchors.names_now(self._anchor_keys)[1]
            return gone[0] if gone else None
        return None
