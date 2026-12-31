# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live execution context adapter for v2.6-v3.0 corner cards (NO_NUMPY_OK)."""

import bpy


_ACTIVE_LIVE_NODE_KEYS = None


class LiveCardContext:
    """Minimal live-scene context matching the surface native kernels expect outside staged programs."""

    def __init__(self, scene, view_layer=None):
        global _ACTIVE_LIVE_NODE_KEYS
        self.scene = scene
        self.collection = scene.collection
        self.view_layer = view_layer or (scene.view_layers[0] if scene.view_layers else bpy.context.view_layer)
        self.objects = {}
        self.aliases = {}
        self.owned_ids = set()
        self.is_live_card = True
        try:
            from . import node_graph_auto_layout as _ng_auto
            _ACTIVE_LIVE_NODE_KEYS = {_ng_auto._tree_key(t) for t in _ng_auto.iter_local_node_trees(bpy)}
        except Exception:  # noqa: BLE001
            _ACTIVE_LIVE_NODE_KEYS = None

    def assert_staged(self, staged=None, *_args, **_kwargs):
        return staged

    def require_private(self, block):
        return block

    def require_owned(self, block):
        return block

    def require_group_slots(self, block):
        return block

    def resolve(self, reference):
        if isinstance(reference, str):
            obj = self.scene.objects.get(reference) or bpy.data.objects.get(reference)
            if obj is not None:
                return obj
        return self.objects.get(reference) or self.aliases.get(reference)


def make_live_context(card, scope, host=None):
    """Build a ``LiveCardContext`` bound to the card's resolved scene and view layer."""
    from . import card_scene
    _win, scene, layer = card_scene.scene_and_layer(card, scope, host)
    if scene is None:
        return None
    return LiveCardContext(scene, layer)


def scope_selected(scope):
    """Return objects selected in the card's bound scope view layer (never another window's selection)."""
    if scope is not None:
        return list(scope.selected())
    return list(getattr(bpy.context, "selected_objects", ()))


def scope_active_mesh(scope):
    """Return the active MESH in ``scope``, or the first selected MESH in ``scope``."""
    active = scope.active() if scope is not None else getattr(bpy.context, "active_object", None)
    if active is not None and active.type == "MESH":
        return active
    return next((o for o in scope_selected(scope) if o.type == "MESH"), None)


def push_undo(label):
    """Auto-arrange newly created stacked card node graphs synchronously, then record one Undo step."""
    global _ACTIVE_LIVE_NODE_KEYS
    prior_keys, _ACTIVE_LIVE_NODE_KEYS = _ACTIVE_LIVE_NODE_KEYS, None
    try:
        from . import node_graph_auto_layout as _ng_auto
        _ng_auto.auto_layout_live_trees(bpy, prior_keys)
    except Exception:  # noqa: BLE001
        pass
    try:
        bpy.ops.ed.undo_push(message=str(label))
    except RuntimeError:
        pass
