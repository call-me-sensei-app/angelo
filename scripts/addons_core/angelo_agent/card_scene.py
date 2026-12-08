# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where a card shows and which scene its actions change (``card_host``).

A card is asked for from a window (an operator's ``invoke``), and a window's scene can be switched while the card is
open; ``card_host`` used to show it in the first main window with a 3D view and its actions read that window's scene
at click time, so a card opened over scene A could change scene B. ``bind`` (at ``card_host.request``) keeps, for
every card, the window it was asked from and that window's scene, by identity (``live_target.scene_ref``):

* Placement (``order``, every card): the window it was asked from first, then any window showing its scene, then (a
  card that holds no scene state) the others, as before.
* A card that holds scene-specific state declares the actions that write scene state, ``scene_actions`` (a set of
  action names, or a method ``scene_actions(action)``). It shows only in a window showing its scene, waits while none
  does, and leaves the queue once that scene is gone (``can_show``). One of those actions runs only while its window
  shows its scene (``refused``); otherwise the card says why (``SCENE_CHANGED``, ``SCENE_GONE``) and nothing
  changes. Every other action (folding, menus, fields, closing, stopping) always runs.
* ``scene(card, host)`` is the scene a scene-writing action writes (None while its window shows another);
  ``scene_of(card)`` is the card's own scene wherever it shows, for work that is not a click (a poll, a timer, a
  close).
* The window a card is asked from is the context's only when a person's event asked for it: an operator or a click
  has its window and the area or region it came from. Blender runs a timer with the first window as context and no
  area or region (``wm_event_timers_execute``: ``CTX_wm_window_set`` clears both), as it does for the handlers it
  runs outside an operator (a file load, a render's end), which is not where the card belongs. So a card asked for
  from a timer or a job binds the scene its request belongs to, passed explicitly
  (``card_host.request(card, scene=...)``), and with none binds nothing: both scenes are then its window's scene, or
  the context's, and it shows wherever it fits. A click on a card runs with the card's own window as the asking
  window (``asking``: ``card_host`` shows a card with a window and no area), so a card it asks for binds that window.
* A launcher (an operator that picks objects and opens a card on them) resolves every target against ONE scene before
  its first write: ``resolve(context)`` gives its ``Scope``, the scene it writes (``context.scene``) and that scene's
  view layer, whose selection and active object it reads (``Scope.selected``, ``Scope.active``), never
  ``context.selected_objects``: under ``temp_override(scene=...)`` (Angelo's agent, a parallel scene tab) Blender gives
  the scene and view layer of the override but the selection of the window's own view layer (``screen_context.cc``),
  so a launcher combining them wrote two scenes. Objects named to it (an operator's parameters) are refused unless
  the scene holds them (``Scope.take``, ``Refused``). The card is bound to that scene
  (``card_host.request(card, scope=scope)``), and its scene-writing actions are refused again when a target it took
  has left that scene (``refused``: ``Scope.check``). W-20 (reviews r4 and r5 of the sky star merge).
"""

import contextlib
import weakref

from . import live_target, live_windows
from .ui_text import iface_, n_

_scope_layers = weakref.WeakSet()

SCENE_CHANGED = n_("This card was opened for the scene “{scene}”, which this window no longer shows. Switch back to "
                   "it, or close the card and open it again.")
SCENE_GONE = n_("The scene this card was opened for is gone. Close the card and open it again.")
NOT_SHOWN = n_("This window shows another scene than “{scene}”, the one this was asked for, so nothing was changed.")
NOT_IN_SCENE = n_("“{name}” is not in the scene “{scene}” this was asked for, so nothing was changed.")


class Refused(ValueError):
    """A launch whose targets are not all in its scene (``resolve``, ``Scope.take``): nothing was written; its
    message says which and where."""


class _ScopeLayerRef:
    """A ``Scope``'s view-layer identity: rebinds across Undo/Redo when Blender reconstructs a live layer in place,
    while real deletion or non-undo replacement still reads None (holds no ``bpy.types.ViewLayer`` wrapper)."""

    def __init__(self, scene_ref, layer):
        self._scene_ref = scene_ref
        self._ref = live_target.view_layer_ref(layer)
        self._name = layer.name
        self._pending = None
        _scope_layers.add(self)

    def __call__(self):
        found = self._ref()
        if found is not None:
            self._name = found.name
        return found

    def before_history(self):
        current = self._ref()
        self._pending = current.name if current is not None else None

    def after_history(self):
        name, self._pending = self._pending, None
        if name is None or self._ref() is not None:
            return
        owner = self._scene_ref()
        restored = owner.view_layers.get(name) if owner is not None else None
        if restored is not None:
            self._ref = live_target.view_layer_ref(restored)
            self._name = restored.name


class Scope:
    """The one scene a launch reads its targets from and writes, with the view layer that supplies its selection and
    active object, all held by identity (``live_target``)."""

    def __init__(self, scene, layer, window=None):
        self.scene_ref = live_target.scene_ref(scene)
        is_bl_layer = type(layer).__module__ == "bpy.types" and type(layer).__name__ == "ViewLayer"
        self.layer_ref = (_ScopeLayerRef(self.scene_ref, layer) if is_bl_layer
                          else live_target.view_layer_ref(layer) if layer is not None else (lambda: None))
        self.window = window.session_uid if window is not None and getattr(window, "scene", None) == scene else None
        from .card_identity import Held
        self._taken = Held()   # Its targets, by identity, resolved together (one scan for every miss).

    @property
    def scene(self):
        return self.scene_ref()

    def view_layer(self):
        """The view layer it was resolved with while its scene holds it, else that scene's first."""
        layer = self.layer_ref()
        if layer is not None:
            return layer
        layers = list(getattr(self.scene, "view_layers", ()) or ())
        return layers[0] if layers else None

    def active(self):
        layer = self.view_layer()
        return getattr(layer.objects, "active", None) if layer is not None else None

    def selected(self):
        """Its view layer's selected objects as Blender's ``selected_objects`` gives them (``BASE_SELECTED``):
        selected and visible, in the 3D view the launch came from while its window shows this scene AND this view
        layer (its local view and hidden types), else in the view layer alone (r5: an override's other layer of the
        window's own scene was filtered by the window's view)."""
        layer = self.view_layer()
        if layer is None:
            return []
        viewport = _viewport(self.scene, layer)
        chosen = [obj for obj in layer.objects if obj.select_get(view_layer=layer)]
        if viewport is not None:
            return [obj for obj in chosen if obj.visible_get(view_layer=layer, viewport=viewport)]
        # No 3D view of this scene: Blender's visible_get would take the context's (another scene's, with its type
        # filters and local view), so the layer's own visibility is read with no 3D view in the context (W-20 r3).
        import bpy
        with bpy.context.temp_override(area=None, region=None):
            return [obj for obj in chosen if obj.visible_get(view_layer=layer)]

    def holds(self, obj):
        """Whether its scene holds ``obj`` itself (a linked object and a local one can share a name)."""
        return obj is not None and getattr(obj, "session_uid", None) in self._members()

    def _members(self):
        """The session ids of the objects its scene holds: one pass over the scene per call, so checking a batch of
        targets is linear (r5: one name lookup per target scanned the scene each time)."""
        scene = self.scene
        return set() if scene is None else {getattr(o, "session_uid", None) for o in scene.objects}

    def take(self, objects):
        """``objects`` (None dropped) as this launch's targets, or ``Refused`` before anything is written when its
        scene does not hold one: checked again whenever its card writes (``check``)."""
        objects = [obj for obj in objects if obj is not None]
        members = self._members()
        stray = next((obj for obj in objects if getattr(obj, "session_uid", None) not in members), None)
        if stray is not None:
            raise Refused(iface_(NOT_IN_SCENE, name=stray.name, scene=getattr(self.scene, "name", "")))
        held = set(self._taken.uids.values())   # By identity, once per call: linear in the targets.
        for obj in objects:
            uid = getattr(obj, "session_uid", None)
            if uid is None or uid not in held:
                held.add(uid)
                self._taken.add(obj)
        return objects

    def taken(self):
        """Every object this launch took, by identity, in order: None for one deleted since."""
        found = self._taken.resolve()
        return [found[key] for key in self._taken.keys()]

    def held(self):
        """The objects this launch took, by identity (a rename followed, an object taking an old name never one),
        while its scene still holds them: what a card's action changes (W-20 r1)."""
        taken = [obj for obj in self.taken() if obj is not None]
        members = self._members() if taken else set()   # Read only when something was taken.
        return [obj for obj in taken if getattr(obj, "session_uid", None) in members]

    def objects(self, names):
        """The objects named ``names`` that its scene holds now (a target moved to another scene is never one)."""
        scene = self.scene
        found = (scene.objects.get(name) for name in names) if scene is not None else ()
        return [obj for obj in found if obj is not None]

    def check(self):
        """None, or why a write must not run: its scene is gone, or an object it took is now only in another scene
        (a deleted one is the card's to drop)."""
        return self.problem()[0]

    def problem(self):
        """``(check()'s reason or None, the object it names or None)``, resolving the scene's members once: the
        object is the first one this launch took that its scene no longer holds (still in the file)."""
        scene = self.scene
        if scene is None:
            return iface_(SCENE_GONE), None
        taken = [obj for obj in self.taken() if obj is not None]
        members = self._members() if taken else set()   # Read only when something was taken.
        moved = next((obj for obj in taken if getattr(obj, "session_uid", None) not in members), None)
        return (None, None) if moved is None else (iface_(NOT_IN_SCENE, name=moved.name, scene=scene.name), moved)

    def shown_in(self, window):
        """``window``, or ``Refused`` unless it shows this scene: for a launch that also changes what a window's views
        draw (a viewport overlay), so the views it changes draw the scene its targets came from."""
        scene = self.scene
        if window is None or scene is None or getattr(window, "scene", None) != scene:
            raise Refused(iface_(NOT_SHOWN, scene=getattr(scene, "name", "")))
        return window

    def bind(self, card):
        """``card`` belongs to this scene, shown first in the window it was asked from while that shows it."""
        card.opened_scene, card.opened_window, card.scene_scope = self.scene_ref, self.window, self


def scene_and_layer(card, scope=None, host=None):
    """``(window, scene, view layer)`` a card's live source reads and writes: its launch's ``scope`` (the scene and
    view layer it resolved, from launch through every action) when it has one; else the card's own scene with the
    layer of a window showing it, or that scene's first. The window is the card's (``host``), else the context's."""
    import bpy
    window = host.window() if host is not None else getattr(bpy.context, "window", None)
    if scope is not None:
        found = scope.scene
        return window, found, scope.view_layer() if found is not None else None
    found = scene_of(card) if card is not None else getattr(bpy.context, "scene", None)
    if found is None:
        return window, None, None
    if window is not None and window.scene == found:
        return window, found, window.view_layer
    layers = list(getattr(found, "view_layers", ()))
    return window, found, layers[0] if layers else None


def layer_of(card, window=None):
    """The view layer a card's actions select and act in: its launch's (``Scope.view_layer``) when it has one, else
    ``window``'s while that window shows the card's scene; None otherwise (W-20 r1: actions took the window's layer,
    another than the one the launch picked its targets in)."""
    scope = getattr(card, "scene_scope", None)
    if scope is not None:
        return scope.view_layer()
    held = scene_of(card)
    return window.view_layer if window is not None and held is not None and window.scene == held else None


def _viewport(scene, layer):
    """The context's 3D view while its window shows ``scene`` through ``layer`` (that view's visibility is the
    selection's), else None."""
    import bpy
    context = bpy.context
    space, window = getattr(context, "space_data", None), getattr(context, "window", None)
    if getattr(space, "type", None) != "VIEW_3D" or window is None or getattr(window, "scene", None) != scene \
            or getattr(window, "view_layer", None) != layer:
        return None
    return space


def launch_layer(context):
    """The view layer a launch from ``context`` reads: the context's when it is its scene's; else the window's when
    it shows the scene; else the scene's first (None without a scene)."""
    scene = getattr(context, "scene", None)
    if scene is None:
        return None
    layer, window = getattr(context, "view_layer", None), getattr(context, "window", None)
    if layer is None or getattr(layer, "id_data", None) != scene:
        shown = window is not None and getattr(window, "scene", None) == scene
        layers = list(scene.view_layers)
        layer = window.view_layer if shown else (layers[0] if layers else None)
    return layer


def active_object(context):
    """The active object of the view layer a launch from ``context`` reads (``launch_layer``), for a launcher's
    poll: Blender's ``context.active_object`` is the window's view layer's even under a scene override, so a camera
    active in the window's scene would block a mesh launch in the override's (W-20 r2)."""
    layer = launch_layer(context)
    return getattr(getattr(layer, "objects", None), "active", None) if layer is not None else None


def resolve(context, objects=()):
    """The ``Scope`` of a launch from ``context``: its scene and that scene's view layer (``launch_layer``).
    ``objects``: targets named to the launch, ``Refused`` unless the scene holds every one."""
    scene = getattr(context, "scene", None)
    if scene is None:
        raise Refused(iface_(SCENE_GONE))
    scope = Scope(scene, launch_layer(context), getattr(context, "window", None))
    scope.take(objects)
    return scope


def bind(card, scene=None, scope=None):
    """Keep the scene ``card`` belongs to and the window it is asked from (once): the scene that supplied its targets.
    ``scope``: a launcher's (``resolve``): the scene it resolved its targets in, bound whatever window asks, keeping
    the asking window only while it shows that scene, and bound also when no person's window asks (INVOKE_SCREEN, a
    script). ``scene``: the scene a request from a timer or a job belongs to (no window). Otherwise the scene of the
    window a person's event asked from (``asked_from``), else nothing. Reviews of the sky star merge (e1714b8b216 MUST-2, 8fbef3be9bb
    MUST-1, 1ec68e8969d MUST-1): the scene the host lets a card write is the scene its targets came from."""
    if getattr(card, "opened_scene", None) is not None:
        return
    if scope is not None:   # A launcher's resolved scene (``resolve``).
        scope.bind(card)
        return
    if scene is not None:
        card.opened_scene, card.opened_window = live_target.scene_ref(scene), None
        return
    window = asked_from()
    shows = getattr(window, "scene", None) if window is not None else None
    if shows is None:
        return
    card.opened_scene, card.opened_window = live_target.scene_ref(shows), window.session_uid


_asking = []   # The windows whose card is acting now, innermost last (``asking``).


@contextlib.contextmanager
def asking(window):
    """While a card's own action runs (``card_host``), ``window`` (the card's) is the window cards are asked from.
    Held by identity (``live_target.window_ref``): an action that loads a file frees the window, and a card it asks
    for then has no window, never a freed one."""
    _asking.append(live_target.window_ref(window))
    del window   # Only the identity is kept across the yield.
    try:
        yield
    finally:
        _asking.pop()


def asked_from():
    """The window a person's event asks from: the acting card's (``asking``), else the context's when it has the
    area or region the event came from; else None: a timer runs with the first window and neither, and a stand-in
    context or a script with no window gives none."""
    held = _asking[-1]() if _asking else None
    if held is not None:
        return held
    import bpy
    context = bpy.context
    window = getattr(context, "window", None)
    if window is None or (getattr(context, "area", None) is None and getattr(context, "region", None) is None):
        return None
    return window


def writes(card, action):
    """Whether ``action`` writes scene state on a card that declares its scene-writing actions."""
    declared = getattr(card, "scene_actions", None)
    if callable(declared):
        return bool(declared(action))
    return bool(declared) and action in declared


def holds_scene(card):
    return getattr(card, "scene_actions", None) is not None


def _bound(card):
    held = getattr(card, "opened_scene", None)
    return (True, held()) if held is not None else (False, None)


def scene_of(card):
    """The card's own scene wherever it shows (None once gone); the context's for a card bound to nothing."""
    bound, held = _bound(card)
    if bound:
        return held
    import bpy
    return bpy.context.scene


def scene(card, host):
    """The scene ``card``'s scene-writing actions write: its own while its window shows it, else None; for a card
    bound to nothing, its window's scene."""
    window = host.window()
    bound, held = _bound(card)
    if not bound:
        if window is not None:
            return window.scene
        import bpy
        return bpy.context.scene
    return held if held is not None and window is not None and window.scene == held else None


def order(card, candidates):
    """The windows ``card`` may show in, best first: the one it was asked from, then those showing its scene, then
    (a card holding no scene state, or one bound to nothing) the rest."""
    bound, held = _bound(card)
    opener = getattr(card, "opened_window", None)
    if not bound:
        return list(candidates)
    if holds_scene(card) and held is None:
        return []   # Its scene is gone: nowhere (``can_show`` drops it from the queue).
    own = [w for w in candidates if opener is not None and w.session_uid == opener
           and (held is None or w.scene == held)]
    same = [w for w in candidates if held is not None and w.scene == held and w not in own]
    if holds_scene(card):
        return own + same
    return own + same + [w for w in candidates if w not in own and w not in same]


def can_show(card, window_manager):
    """Whether a queued ``card`` can still show: a card bound to a window needs that window open
    (``bound_window``, scatter_card); a card holding scene state needs its scene."""
    if getattr(card, "bound_window", False) and \
            live_windows.find(window_manager, live_windows.session(getattr(card, "window_pointer", None))) is None:
        return False
    bound, held = _bound(card)
    return not (bound and holds_scene(card) and held is None)


def refused(card, action, host):
    """Whether a scene-writing ``action`` must not run because the card's window doesn't show its scene; the card
    then says why (its ``error``, laid out again) or, without one, closes."""
    if not writes(card, action):
        return False
    bound, held = _bound(card)
    scope = getattr(card, "scene_scope", None)   # Its own field: a card's ``scope`` may be its billing identity.
    message, moved = scope.problem() if scope is not None else (None, None)   # A target it took has left its scene.
    own = getattr(card, "target_left", None)
    # The card's own, more specific reason for that target (Camera Look's "camera gone"; R12 GUI red) replaces the
    # generic one only while its window still shows its scene (else the generic one, naming that scene, stays: the
    # person switched away; review-tk-lookorder MUST) and only for a launch that took that one target (another,
    # deleted target could be the real reason).
    if moved is not None and callable(own) and len(scope.taken()) == 1 and (not bound or scene(card, host) is not None):
        message = own(moved) or message
    if message is None:
        if not bound or scene(card, host) is not None:
            return False
        message = iface_(SCENE_GONE) if held is None else iface_(SCENE_CHANGED, scene=held.name)
    if callable(getattr(card, "refuse", None)):   # A card that keeps its errors its own way says it.
        card.refuse(message)
    elif hasattr(card, "error"):
        card.error = message
        if hasattr(card, "_version"):
            card._version += 1
    else:
        host.close("lost")
    return True


def before_history(*_args):
    for ref in list(_scope_layers):
        ref.before_history()


def after_history(*_args):
    for ref in list(_scope_layers):
        ref.after_history()


def register():
    import bpy
    bpy.app.handlers.persistent(before_history)
    bpy.app.handlers.persistent(after_history)
    if before_history not in bpy.app.handlers.undo_pre:
        bpy.app.handlers.undo_pre.append(before_history)
    if before_history not in bpy.app.handlers.redo_pre:
        bpy.app.handlers.redo_pre.append(before_history)
    if after_history not in bpy.app.handlers.undo_post:
        bpy.app.handlers.undo_post.append(after_history)
    if after_history not in bpy.app.handlers.redo_post:
        bpy.app.handlers.redo_post.append(after_history)


def unregister():
    import bpy
    if before_history in bpy.app.handlers.undo_pre:
        bpy.app.handlers.undo_pre.remove(before_history)
    if before_history in bpy.app.handlers.redo_pre:
        bpy.app.handlers.redo_pre.remove(before_history)
    if after_history in bpy.app.handlers.undo_post:
        bpy.app.handlers.undo_post.remove(after_history)
    if after_history in bpy.app.handlers.redo_post:
        bpy.app.handlers.redo_post.remove(after_history)
