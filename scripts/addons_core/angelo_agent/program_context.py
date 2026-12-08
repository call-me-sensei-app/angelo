# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""How a staged program's bound context changed, and when that is recoverable.

An ``angelo_scene_program`` (and the program an ``angelo_apply_recipe`` expands
to) is bound to an exact context when it is approved: the document generation,
the scene, the view layer, the current frame, every declared input's
revision and fingerprint and, when declared, the scene settings revision
(``ProgramBinding``, built by ``native_programs.precondition``). Staging starts,
and commit happens, only while that binding still holds.

The current frame is the one part of the binding an artist routinely changes
without touching any object: pressing Space starts animation playback, an
arrow key steps the timeline. Before this module the host reported any change
as "The target changed after approval" and ended the request, although nothing
had been staged and no object had changed. Now:

* while animation playback runs, staging waits (the frame keeps moving, so no
  binding could hold); the call's normal expiry still bounds the wait;
* when only the frame differs from the approved binding and every declared
  input's revision and fingerprint (and the frame-free scene settings
  revision) is unchanged, the controller rebinds the same validated program
  once at the current frame and stages it from scratch. Staging and the
  commit's own checks run at that frame, so the "exact context" contract
  still holds for what is committed;
* every other difference (Undo/Redo/load, another scene or view layer, a
  changed input or scene setting) still fails closed, now with the actual
  reason.

Dependency-free: the preconditions are plain tuples, so host tests use this
module without Blender.
"""

import contextlib
from collections import namedtuple

from .program_jobs import ProgramError

# One recovery per approved call: a rebind at staging start or before commit.
MAX_CONTEXT_REBINDS = 1
# Staging restarts after a frame change found while polling or before commit.
MAX_STAGING_RESTARTS = 2
PLAYBACK_WAIT_NOTE = ("Animation playback is running, so the current frame keeps changing. Staging waits until "
                      "playback stops; nothing has been staged or changed.")
_KINDS = ("document", "scene", "view_layer", "inputs", "settings", "verification", "frame")
_REASONS = {
    "document": "Undo, Redo or a file load replaced the document",
    "scene": "The active scene changed",
    "view_layer": "The active view layer changed",
    "inputs": "A declared object or one of its dependencies changed",
    "settings": "The bound scene's settings changed",
    "verification": "The program's required verification changed",
}
_ADVICE = {
    "document": "Observe the scene again before asking for this change.",
    "scene": "Return to the original scene or observe the current one before retrying.",
    "view_layer": "Return to the original view layer or observe again before retrying.",
    "inputs": "Inspect the changed object before retrying.",
    "settings": "Read angelo_scene_settings again before retrying.",
    "verification": "Review and stage the program again with its complete current checks.",
    "frame": "Keep the timeline still (stop playback), then ask again.",
}

# The ``angelo_scene_program`` precondition (``native_programs.precondition``):
# ``inputs`` holds ``(handle, revision, fingerprint)`` for every declared
# object; ``settings`` is ``(scene handle, settings revision)`` when the
# program declares the scene, else None. ``colliders`` binds named collection reads.
# Its producer and both consumers
# (``precondition_change`` and ``native_programs.rebind``) read this one
# definition: a field added on one side only made every frame move unrecoverable.
ProgramBinding = namedtuple("ProgramBinding", ("generation", "scene", "frame", "view_layer", "inputs", "settings",
                                               "checks_digest", "obligations", "colliders"), defaults=("", None, ""))


def program_binding(value):
    """``value`` as a ProgramBinding, or None when it is not a scene-program precondition."""
    if isinstance(value, tuple) and len(value) in (len(ProgramBinding._fields) - 1, len(ProgramBinding._fields)):
        return ProgramBinding(*value)
    return None


def verification_identity(bundle):
    """Verification fields unaffected by a frame-only revision refresh."""
    return tuple(getattr(bundle, name, None) for name in
                 ("checks_digest", "facts_digest", "effects_encoded", "derived_flags", "requires_binding", "unknown_encoded"))


class ProgramFrameChanged(ProgramError):
    """The bound current frame moved; nothing live was written by this program.

    ``frames`` is ``(bound, current)``, each ``(frame_current, frame_subframe)``.
    """

    context_change = "frame"

    def __init__(self, bound, current):
        self.frames = (bound, current)
        super().__init__(frame_reason(bound, current) + "; the staged result was discarded, nothing changed. "
                         + _ADVICE["frame"], code="FRAME_CHANGED")


def _frame_label(frame):
    if isinstance(frame, (tuple, list)) and len(frame) == 2:
        number, subframe = frame
        return str(number) if not subframe else "%s (+%.3g)" % (number, subframe)
    return str(frame)


def frame_reason(bound, current):
    return ("The current frame changed from %s to %s (animation playback or a timeline change)"
            % (_frame_label(bound), _frame_label(current)))


PROGRAM_TOOLS = frozenset({"angelo_scene_program", "angelo_apply_recipe"})   # Their approval binds a program.


def binding_change(name, before, after):
    """``precondition_change`` for a tool whose approval binds a program, else None (``BlenderExecutor``)."""
    return precondition_change(before, after) if name in PROGRAM_TOOLS else None


def precondition_change(before, after):
    """Classify two ``angelo_scene_program`` preconditions; None when equal or not program bindings.

    Both are ProgramBinding values. Only a frame-only difference is
    ``rebindable``: the inputs and scene settings the approval showed are
    byte-for-byte the same.
    """
    before, after = program_binding(before), program_binding(after)
    if before is None or after is None or before == after:
        return None
    if before.generation != after.generation:
        kind = "document"
    elif before.scene != after.scene:
        kind = "scene"
    elif before.view_layer != after.view_layer:
        kind = "view_layer"
    elif before.inputs != after.inputs or before.colliders != after.colliders:
        kind = "inputs"
    elif before.settings != after.settings:
        kind = "settings"
    elif (before.checks_digest != after.checks_digest or
          verification_identity(before.obligations) != verification_identity(after.obligations)):
        kind = "verification"
    else:
        kind = "frame"
    reason = frame_reason(before.frame, after.frame) if kind == "frame" else _REASONS[kind]
    return {"kind": kind, "rebindable": kind == "frame", "reason": reason, "advice": _ADVICE[kind]}


def changed_message(change, moment):
    """The error for a binding that no longer holds, or None to keep the caller's generic text.

    ``moment`` completes the sentence, e.g. "after approval; nothing was staged".
    """
    if not isinstance(change, dict) or change.get("kind") not in _KINDS:
        return None
    return "%s %s. %s" % (change["reason"], moment, change["advice"])


def refusal_message(reason, moment):
    """A frame move that could not be rebound: the reason, when, and the artist action."""
    return "%s %s. %s" % (reason, moment, _ADVICE["frame"])


def change_code(change):
    """A closed refusal class from the structured binding comparison."""
    return {"frame": "FRAME_CHANGED", "inputs": "STALE_REVISION", "settings": "STALE_SETTING"}.get(
        change.get("kind") if isinstance(change, dict) else None, "STALE_CONTEXT")


def settle(window):
    """Evaluate ``window``'s pending scene changes before a binding reads the scene. Blender evaluates a tagged
    depsgraph lazily (at the next operator or redraw; a background Blender has no redraw), and that update moves the
    scene's revision. A binding taken before it went stale at the approve click's own evaluation: every approved edit
    after a staged program a worker refused was STALE_REVISION (pa-p1's live planter, 2026-10-25). Main thread only,
    as every binding is. Nothing to do (``_evaluated``: what a forced update would do, pending notifications
    included): nothing runs, as Blender's own ``evaluated_ensure``, so no handler runs and the caller's exact fence
    stays open. Inside a ``paired_fence`` of the same window with no callback-capable step since its settle, only the
    graph's own work counts (that settle's handlers may have left type-level notifications, and honouring them would
    run the handlers again inside the read-only span, forever in a scene whose handlers write: AUD-W4-12 r6). Every
    other settle, an approval's precondition included, honours pending notifications (AUD-W4-12 r3 M2). Returns
    whether it ran an update."""
    import threading
    if window is not None and threading.current_thread() is threading.main_thread() and not _jobs_run():
        from . import exact_fence
        paired = _paired is not None and _paired == (_window_key(window), exact_fence.ends())
        if _evaluated(window, notifications=not paired):
            return False
        exact_fence.end()   # The update runs drivers and depsgraph handlers: no exact read before it is reused after.
        window.view_layer.update()
        return True
    return False


_paired = None   # (window, exact_fence.ends()) while a paired_fence of that window is open.


@contextlib.contextmanager
def paired_fence(window, settled=None):
    """An exact fence (``exact_fence.fence``) paired with a settle of ``window`` made just before it: inside, a settle
    of the same window with no callback-capable step since asks only about the graph's own work (``settle``).
    ``settled``: the ``exact_fence.ends()`` count right after the caller's own settle (final_checks' last one); None
    settles here first. The pairing lives only inside this synchronous block and only while that count holds: no
    timer or other Blender activity runs between the settle and the reads it serves, and any callback-capable step
    makes every later settle strict again."""
    from . import exact_fence
    global _paired
    if settled is None:
        settle(window)
        settled = exact_fence.ends()
    previous = _paired
    with exact_fence.fence():
        _paired = (_window_key(window), settled) if window is not None else None
        try:
            yield
        finally:
            _paired = previous


def _window_key(window):
    pointer = getattr(window, "as_pointer", None)
    return pointer() if callable(pointer) else id(window)


def _stage_graph(stage):
    import sys
    live = getattr(sys.modules.get("_bpy"), "_angelo_live", None)
    scene, layer = getattr(stage, "scene", None), getattr(stage, "view_layer", None)
    return live, scene, layer


def stage_generation(stage):
    """The evaluation generation of ``stage``'s depsgraph (``_angelo_live.depsgraph_update_count``: a new value at
    each evaluation that had work), or None when unknown."""
    live, scene, layer = _stage_graph(stage)
    query = getattr(live, "depsgraph_update_count", None)
    if not callable(query) or scene is None or layer is None:
        return None
    try:
        return query(scene, layer)
    except (TypeError, RuntimeError, ValueError):
        return None


def stage_unchanged(stage, generation=None):
    """Whether ``stage`` is still as its last evaluation proved it after a live settle: its depsgraph has no work of
    its own (``depsgraph_evaluated`` with ``notifications`` False) and was not evaluated again (its generation is
    still ``generation``, ``stage_generation`` taken right after the proved evaluation): a live handler that changed
    the stage and evaluated it leaves no pending work, only a new generation (AUD-W4-12 r6 review M1). Unknown (no
    native query) counts as unchanged, one evaluation as before; final_checks re-proves the stage only when False."""
    live, scene, layer = _stage_graph(stage)
    query = getattr(live, "depsgraph_evaluated", None)
    if not callable(query) or scene is None or layer is None:
        return True
    try:
        pending = not bool(query(scene, layer, False))
    except (TypeError, RuntimeError, ValueError):
        return True
    return not pending and (generation is None or stage_generation(stage) == generation)


def stage_proof(stage):
    """What proves ``stage`` is still as a validation just proved it: the stage object and its depsgraph's evaluation
    generation (``stage_generation``: a value unique to each evaluation that had work), or None when unknown."""
    generation = stage_generation(stage)
    return (id(stage), generation) if generation else None


def stage_proof_holds(stage, proof):
    """Whether ``proof`` (``stage_proof``, taken right after a validation) still holds for ``stage``: the same
    resident stage object (not suspended and hydrated again since), no work of its own pending and no evaluation since
    (``stage_unchanged``). A stage unchanged since its checks were validated gives them the same outcome, so a commit
    may use them instead of validating again (AUD-W4-12: the reuse the sync token gave, on an exact proof)."""
    return (proof is not None and proof[0] == id(stage) and proof[1] is not None
            and stage_generation(stage) == proof[1] and stage_unchanged(stage, proof[1]))


def _evaluated(window, notifications=True):
    """Whether ``window``'s view-layer depsgraph exists with nothing left to evaluate (relations and every ID tag up to
    date: ``_angelo_live.depsgraph_evaluated``), so an update would evaluate nothing and run no handler. Unknown
    (no native query, a missing scene or view layer) counts as not evaluated: the update runs."""
    import sys
    query = getattr(getattr(sys.modules.get("_bpy"), "_angelo_live", None), "depsgraph_evaluated", None)
    scene, layer = getattr(window, "scene", None), getattr(window, "view_layer", None)
    if not callable(query) or scene is None or layer is None:
        return False
    try:
        return bool(query(scene, layer, notifications))
    except (TypeError, RuntimeError, ValueError):
        return False


def _jobs_run():
    """A job evaluates the document's scene, or writes its data, on its own thread (``scene_jobs``: every job type
    classified natively; a render, a bake, an import, a remesh), or the interface is locked for one: an evaluation
    here would race it, so the scene is left as it is (break-it E2E-20 R2-M-2). Compositing evaluates its own copy
    first, so a binding still settles beside it (R3-L-2); a preview renders the view layer's own depsgraph when it
    shows a scene or a pose, so a binding waits for previews too. Unknown counts as running."""
    try:
        import bpy
        if getattr(bpy.context.window_manager, "is_interface_locked", False):
            return True
        from . import scene_jobs
        return bool(scene_jobs.running(bpy, scene_jobs.settle_fallback))
    except Exception:   # noqa: BLE001 - a check that cannot tell leaves the scene alone.
        return True
