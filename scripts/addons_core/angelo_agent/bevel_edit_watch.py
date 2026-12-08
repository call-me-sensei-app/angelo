# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Edit Bevels card across Undo, Redo and mode changes (``doc/angelo/bevel_edit.rst``, "The card").

Undo and Redo close the card before loading a step. A mode entered while the card is open uses the original
mesh and Blender's selection state for that mode.
"""

import bpy
from bpy.app.handlers import persistent

from .bevel_edit_view import HIDDEN_VIEW


_pending = None       # The card to revalidate outside drawing or dependency-graph updates.
_lost_source = None   # The opening Edit Mode session if the host closed the card first.
_timer = None         # The guarded watcher, active only while a card or a view loss is pending.


def _open_card():
    from . import bevel_edit_card, card_host
    card = card_host.active_card()
    return (card if isinstance(card, bevel_edit_card.BevelEditCard) and card.source is not None and
            not card.source.closed else None)


@persistent
def _undo_pre(*_args):
    global _lost_source
    if _lost_source is not None:
        _lost_source.lost()
        _lost_source = None
    card = _open_card()
    if card is None:
        return
    from . import card_host
    card.source.lost()
    card_host.close("lost", wake=False)


def monitor():
    global _timer, _lost_source
    from . import edit_tool_hold

    if _timer is None or not bpy.app.timers.is_registered(_timer):
        # Load drops non-persistent timers. A new card owns a new watch.
        _lost_source = None
        _timer = edit_tool_hold.guarded(_revalidate)
        bpy.app.timers.register(_timer, first_interval=0.0)


def schedule(card):
    global _pending
    _pending = card
    monitor()


def defer_view_loss(source):
    global _lost_source
    # The host can also close during load_pre. Retire the draw lease now and leave mode changes to the timer.
    source._clear_preview()
    monitor()
    _lost_source = source


@persistent
def _depsgraph_post(_scene, depsgraph):
    """Use evaluation as a hint to check the revision. Preview's own geometry tag may produce this hint."""
    card = _open_card()
    if card is None:
        return
    source = card.source
    obj = source.object()
    if source.mesh_identity is None:
        return
    if obj is None or source.revision is not None and (obj.mode != 'OBJECT' or obj.data.is_editmode):
        schedule(card)
    elif source.changed and (depsgraph.view_layer != source.layer or any(
            update.id.original in {obj, obj.data} or update.id.id_type in {'OBJECT', 'COLLECTION', 'NODETREE', 'SCENE'}
            for update in depsgraph.updates)):
        schedule(card)


def _revalidate():
    global _pending, _timer, _lost_source
    from . import card_host

    lost, _lost_source = _lost_source, None
    if lost is not None:
        lost.view_lost()
    pending, _pending = _pending, None
    card = _open_card()
    if card is not None:
        source = card.source
        if card_host._active.area != card.launch.area_pointer:
            source.view_lost()
        elif not source.close_if_stale():
            obj = source.object()
            hidden = source.admission == HIDDEN_VIEW
            if pending is card or (obj is not None and (hidden or source.revision is not None) and
                                   card.launch.visible(obj) == hidden):
                admission = source.admission
                source.revalidate()
                if source.admission != admission:
                    if not source.admission and not card.width_field.editing:
                        card.width_field.text = card._width_text()
                    card_host.refresh(card.kind)
    if _open_card() is not None or _lost_source is not None:
        return 0.15   # A changed editor may stop drawing without posting a dependency-graph update.
    _timer = None
    return None


def register():
    handlers = bpy.app.handlers
    if _undo_pre not in handlers.undo_pre:
        handlers.undo_pre.append(_undo_pre)
    if _undo_pre not in handlers.redo_pre:
        handlers.redo_pre.append(_undo_pre)
    if _depsgraph_post not in handlers.depsgraph_update_post:
        handlers.depsgraph_update_post.append(_depsgraph_post)


def unregister():
    global _pending, _timer, _lost_source
    handlers = bpy.app.handlers
    for handler_list, handler in ((handlers.undo_pre, _undo_pre), (handlers.redo_pre, _undo_pre),
                                  (handlers.depsgraph_update_post, _depsgraph_post)):
        if handler in handler_list:
            handler_list.remove(handler)
    if _timer is not None and bpy.app.timers.is_registered(_timer):
        bpy.app.timers.unregister(_timer)
    _pending = _timer = _lost_source = None
