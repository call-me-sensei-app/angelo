# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Persistent PNG worker pool, bounded cross-call GPUOffScreen pool, and native framing points."""

import atexit
from collections import OrderedDict
import concurrent.futures
import contextlib
import sys

MAX_PNG_WORKERS = 3
MAX_OFFSCREEN_POOL = 2

_png_pool = None
# (GPU context, window session_uid, scene session_uid, width, height) -> offscreen, in a background Blender only
# (``pool_key``). An offscreen keeps the draw state of the view it drew (its GPUViewport: framebuffers of the GPU
# context it drew in, EEVEE's warm engine data: a pooled MATERIAL view draws in about half the time of a fresh one).
# It is drawn, reused and freed only inside a draw scope (``draw_context``): the draw manager's viewport context,
# bound without waiting or nesting, so a render or a draw already holding the draw lock (its callbacks, another
# thread) is never waited on or unlocked; outside one (refused, or a GUI Blender, whose windows each have their own
# context) every capture batch gets fresh offscreens, never pooled.
_offscreens = OrderedDict()
# (key, offscreen) no longer reusable (a file load, a broken draw, the app's exit, unregister) but not yet freed:
# freed by the next drain that can bind their context. Never dropped before: an offscreen's last reference frees its
# GPU objects at once, under whatever context is bound then.
_retained = []
_offscreen_cls = None
_closed = False   # Set at the app's exit (exit_pre): from then on nothing is pooled.
_loading = False   # A file load runs (load_pre until load_post or load_post_fail): nothing drawn then is pooled.
_scope_depth = 0   # Draw scopes of this module entered on the main thread (``draw_context``).

# Main-thread ownership: acquire, draw, release and every free run on Blender's main thread (view_capture._draw_all,
# the worker request loop); the PNG threads get copied pixel bytes, never an offscreen.


def _live():
    return getattr(sys.modules.get("_bpy"), "_angelo_live", None)


def _ensure_hooks():
    """Drain the pool at the Blender events that end its GPU objects' use while Blender (its GPU and draw state) is
    alive: a file load (``load_pre``), the app's exit (``exit_pre``, which also closes the pool), and once more after
    the exit stopped every job (``set_exit_drain``: ``exit_pre`` runs before that, and a job may hold the draw lock
    then, or a script may have cleared ``exit_pre``). Persistent, since Blender drops every other handler at a file
    load, and re-checked on each use, since a script may clear the lists; the add-on's unregister drains it too.

    Never at Python's exit (``atexit``): ``BPY_python_end`` runs late in ``WM_exit_ex``, after Blender's data, render
    engines and draw caches are freed; a pooled ``GPUOffScreen`` freed there crashed (SIGSEGV) every process that had
    drawn a picture (2.3.0 R1, test_blender_parallel_workers / worker_python). ``GPUOffScreen`` itself leaves its GPU
    objects once teardown began (gpu_py_offscreen.cc), the last resort should both drains be bypassed.
    Returns whether the load hook had to be added: then a load may have happened unseen, and nothing pooled before
    may be reused."""
    global _loading
    bpy = sys.modules.get("bpy")
    handlers = getattr(getattr(bpy, "app", None), "handlers", None)
    persistent = getattr(handlers, "persistent", None)
    missing = False
    for name, hook in _hooks():
        found = getattr(handlers, name, None)
        if isinstance(found, list) and hook not in found:
            missing = missing or name == "load_pre"
            _loading = _loading and name not in {"load_post", "load_post_fail"}   # Its end can't be seen: not loading.
            found.append(persistent(hook) if callable(persistent) else hook)
    setter = getattr(_live(), "set_exit_drain", None)
    if callable(setter):
        setter(_on_exit_drain)
    return missing


def _hooks():
    return (("load_pre", _on_load_pre), ("load_post", _on_load_post), ("load_post_fail", _on_load_post),
            ("exit_pre", _on_exit_pre))


def _on_load_pre(*_args):
    global _loading
    _loading = True   # Before the drain: a later load_pre handler's draw is freed, never pooled.
    drain()


def _on_load_post(*_args):
    global _loading
    _loading = False


def _on_exit_pre(*_args):
    global _closed
    _closed = True   # Before the drain: nothing drawn after this point is pooled.
    drain()


def _on_exit_drain():
    """The app's exit, after it stopped every job: what ``exit_pre`` could not free (or never saw) is freed now.
    Returns whether nothing is left: a pooled offscreen kept here would outlive Blender's teardown (a debug build
    asserts on it, ``BPY_angelo_exit_drain``)."""
    global _closed
    _closed = True
    return drain()


def png_pool():
    """Return the bounded module-level PNG worker pool (created lazily)."""
    global _png_pool
    if _png_pool is None:
        _png_pool = concurrent.futures.ThreadPoolExecutor(
            max_workers=MAX_PNG_WORKERS, thread_name_prefix="AngeloViewPNG")
    return _png_pool


@contextlib.contextmanager
def draw_context(allow_init=True):
    """A draw scope: in a background Blender's main thread, the draw manager's viewport GPU context bound for the block
    (a capture's allocation, draw, read-back and release; a drain), and the binding found at entry restored after it.
    Yields whether the block runs in such a scope (this one, or an enclosing one of this module). It is refused, and
    the block runs as it is (nothing pooled), when any thread holds or awaits the draw lock (a render and its
    callbacks, a draw in progress), when another GPU context is bound, in a GUI Blender, and, with ``allow_init``
    False (a drain), when the GPU was never started."""
    global _scope_depth
    live = _live()
    enter, leave = getattr(live, "draw_context_enter", None), getattr(live, "draw_context_exit", None)
    entered = callable(enter) and callable(leave) and bool(enter(allow_init))
    _scope_depth += entered
    try:
        yield _scope_depth > 0
    finally:
        if entered:
            _scope_depth -= 1
            leave()


def gpu_context():
    """The GPU context active on this thread as an integer identity, or None (none active, or no native query)."""
    query = getattr(_live(), "gpu_context", None)
    if not callable(query):
        return None
    return query() or None


def pool_key(window, width, height):
    """The pool key of a ``width`` x ``height`` draw through ``window``: the active GPU context, its window and scene
    (``_offscreens``); None (never pooled) outside a draw scope (``draw_context``: a GUI Blender, or a refused scope),
    with no active GPU context, or for a window or scene without an identity."""
    if _scope_depth <= 0:
        return None
    context = gpu_context()
    window_uid, scene = getattr(window, "session_uid", None), getattr(window, "scene", None)
    uid = getattr(scene, "session_uid", None)
    if context is None or not isinstance(window_uid, int) or uid is None:
        return None
    return (context, window_uid, uid, width, height)


def _free(offscreen):
    try:
        offscreen.free()
    except (ReferenceError, RuntimeError, AttributeError):
        pass


def _retire(key, offscreen):
    """No longer reusable: freed now when this is a draw scope of its context, else kept until a drain can."""
    if _scope_depth > 0 and key[0] == gpu_context():
        _free(offscreen)
    else:
        _retained.append((key, offscreen))


def _retire_all():
    global _offscreen_cls
    while _offscreens:
        _retire(*_offscreens.popitem(last=False))
    _offscreen_cls = None


def _free_retained():
    """In a draw scope: free the retained offscreens of its context."""
    context = gpu_context()
    kept = [(key, offscreen) for key, offscreen in _retained if key[0] != context]
    for key, offscreen in _retained:
        if key[0] == context:
            _free(offscreen)
    _retained[:] = kept


def drain(allow_init=False):
    """Retire the pool and free every offscreen that a draw scope of its context can free now; the rest stays
    retained (never dropped). Returns whether nothing is left. Nothing pooled: no GPU work at all."""
    if not _offscreens and not _retained:
        return True
    with draw_context(allow_init) as scoped:
        _retire_all()
        if scoped:
            _free_retained()
    return not _offscreens and not _retained


def clear_offscreens():
    """Retire every pooled offscreen and free what a draw scope can (context loss, file load, unload, exit)."""
    drain()


def acquire_offscreen(gpu_module, width, height, *, fresh=False, key=None):
    """Return an offscreen for ``(width, height)``: the pooled one for ``key`` (``pool_key``) when there is one, else a
    new one. ``fresh``, no ``key`` or a closed pool (the app is exiting) always give a new one, never pooled."""
    global _offscreen_cls
    cls = gpu_module.types.GPUOffScreen
    if fresh or key is None or _closed or _loading:
        return cls(width, height)
    if _ensure_hooks():
        _retire_all()   # The load hook was gone: a load may have passed unseen; reuse nothing from before it.
    if _offscreen_cls is not None and _offscreen_cls is not cls:
        _retire_all()
    if _retained:
        _free_retained()   # In this draw scope (a key needs one): free what earlier drains could not.
    _offscreen_cls = cls
    cached = _offscreens.pop(key, None)
    if cached is not None:
        if type(cached) is cls and not getattr(cached, "freed", False):
            return cached
        _retire(key, cached)
    return cls(width, height)


def release_offscreen(offscreen, width, height, *, fresh=False, broken=False, key=None):
    """Return ``offscreen`` to the bounded pool (``MAX_OFFSCREEN_POOL`` keys) under ``key``, or free it at once when
    fresh, broken, unkeyed or the pool is closed."""
    if offscreen is None:
        return
    if fresh or broken or key is None or _closed or _loading:
        if broken:
            _retire_all()
        _free(offscreen)   # Drawn in this call, under the active context.
        return
    existing = _offscreens.pop(key, None)
    if existing is not None and existing is not offscreen:
        _retire(key, existing)
    _offscreens[key] = offscreen
    while len(_offscreens) > MAX_OFFSCREEN_POOL:
        _retire(*_offscreens.popitem(last=False))


def cleanup():
    """Unregister: drain the pool, shut down the PNG threads and remove the hooks. Offscreens a drain cannot free now
    (the draw lock is held) stay retained, and the exit drain stays registered to free them."""
    drained = drain()
    _shutdown_png_pool()
    bpy = sys.modules.get("bpy")
    handlers = getattr(getattr(bpy, "app", None), "handlers", None)
    for name, hook in _hooks():
        found = getattr(handlers, name, None)
        if isinstance(found, list) and hook in found:
            found.remove(hook)
    setter = getattr(_live(), "set_exit_drain", None)
    if drained and callable(setter):
        setter(None)


def _shutdown_png_pool():
    """Python's exit: only the PNG threads end here. Pooled offscreens were freed by the exit drains
    (``_ensure_hooks`` says why a GPU object is never freed from ``atexit``)."""
    global _png_pool
    pool, _png_pool = _png_pool, None
    if pool is not None:
        pool.shutdown(wait=False, cancel_futures=True)


atexit.register(_shutdown_png_pool)


def native_framing_points(layer, target_uids, max_instances):
    """Call `_bpy._angelo_live.framing_points` when present, returning tuple or None."""
    module = sys.modules.get("_bpy")
    if module is None:
        try:
            import _bpy as module
        except ImportError:
            return None
    live = getattr(module, "_angelo_live", None)
    fn = getattr(live, "framing_points", None)
    if fn is None:
        return None
    depsgraph = getattr(layer, "depsgraph", None)
    if depsgraph is None:
        return None
    try:
        return fn(depsgraph, layer, target_uids or None, int(max_instances))
    except (TypeError, RuntimeError, AttributeError):
        return None
