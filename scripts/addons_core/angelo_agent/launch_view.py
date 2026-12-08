# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Whether a viewport still shows what a card's launch acted in (W-20 review r1 MUST-3).

A launch resolves one scene and one of its view layers (``card_scene.resolve``). A tool that then works with what is
under the pointer (Photo Drop's drop point, Place Light's surface, the Decals hand tool's surface) ray casts what the
window's 3D view draws: the window's own scene and view layer. Under an override, or after the window switched layer,
that is another layer than the launch's, with other objects visible, so the tool would pick or place on geometry the
launch never saw. ``require`` refuses then, before anything is written; ``shows`` is the same check for a tool's later
events, which end the tool instead.
"""

from .ui_text import iface_, n_

LAYER_NOT_SHOWN = n_("This view shows another view layer than “{layer}”, the one this was asked for, so nothing was "
                     "changed.")
LAYER_GONE = n_("The view layer this was asked for is gone, so nothing was changed. Close the card and open it again.")
NOT_IN_LAYER = n_("“{name}” is not in the view layer “{layer}” this was asked for, so nothing was changed.")


def layer_of(card, window=None):
    """The view layer a card's action acts in: its launch's own (``Scope.layer_ref``), None once that layer is deleted
    (never the scene's other layer that ``Scope.view_layer`` falls back to: a pointer, a selection or a mode change
    would then act on what the launch never saw; W-20 review r2 MUST-3); a card with no launch scope: its window's
    while that shows its scene (``card_scene.layer_of``)."""
    from . import card_scene
    scope = getattr(card, "scene_scope", None) if card is not None else None
    return scope.layer_ref() if scope is not None else card_scene.layer_of(card, window)


def gone(card):
    """Whether ``card``'s launch view layer was deleted: it has a launch scope whose layer no longer exists. A card
    without one never had a launch layer to lose: ``layer_of`` is None for it only while no window shows its scene,
    which is not a deleted layer (R11 CI: the Decals card's bake in its own scene was refused as one)."""
    scope = getattr(card, "scene_scope", None) if card is not None else None
    return scope is not None and scope.layer_ref() is None


def missing(card):
    """Why ``layer_of`` gave ``card`` no view layer, for the refusal: its launch layer was deleted (``LAYER_GONE``),
    else no window shows its scene (``card_scene.NOT_SHOWN``)."""
    from . import card_scene
    if gone(card):
        return iface_(LAYER_GONE)
    scene = card_scene.scene_of(card)
    return iface_(card_scene.NOT_SHOWN, scene=getattr(scene, "name", ""))


def shows(window, layer):
    """Whether ``window`` draws ``layer`` (in its scene): both present and the same."""
    if window is None or layer is None:
        return False
    return getattr(window, "scene", None) == getattr(layer, "id_data", None) and \
        getattr(window, "view_layer", None) == layer


def require(window, layer):
    """``card_scene.Refused`` (nothing written) unless ``window`` draws ``layer``: another scene says so as
    ``card_scene.NOT_SHOWN`` does, another view layer of that scene names the launch's layer."""
    from . import card_scene
    if shows(window, layer):
        return
    scene = getattr(layer, "id_data", None)
    if layer is None or getattr(window, "scene", None) != scene:
        raise card_scene.Refused(iface_(card_scene.NOT_SHOWN, scene=getattr(scene, "name", "")))
    raise card_scene.Refused(iface_(LAYER_NOT_SHOWN, layer=layer.name))
