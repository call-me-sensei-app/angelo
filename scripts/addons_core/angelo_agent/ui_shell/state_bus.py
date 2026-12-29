# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Coalesced reactive scene/app invalidation bus bridging Blender depsgraph to cards and v5.0.0 Studio UI.

Design invariants (host-testable without Blender):
- Blender ``@persistent`` handlers ONLY set dirty flags and collect integer ``session_uid`` values;
  they never write to ``bpy.data``, build UI plans, or invoke subscribers synchronously.
- Dirty marks schedule a single one-shot ``bpy.app.timers`` flush (~30 Hz, 2 ms budget); the timer
  sleeps completely when idle. In background mode (``-b``) or tests, callers invoke ``flush()``.
- Above 256 dirty UIDs, events collapse to ``SCENE_MANY`` so 10K+ MoGraph scenes never stall.
- Events carry only immutable ``(epoch, revision, kind, uids, payload)`` tuples — never RNA pointers.
- Subscribers are weakly referenced (``WeakMethod`` for bound methods, no dangling references) and
  isolated from exceptions (auto-disabled after 3 consecutive errors).
- ``register()`` / ``unregister()`` are 100% idempotent with zero leaked handlers, timers, or tokens.
"""

from dataclasses import dataclass
import time
import weakref

EVENT_KINDS = frozenset({
    "SCENE_DEPSGRAPH",
    "SCENE_MANY",
    "SELECTION",
    "MODE",
    "FRAME",
    "LOAD_RESET",
    "UNDO_RESYNC",
    "REDO_RESYNC",
    "JOB_UPDATE",
    "PREF_UPDATE",
    "UI_MODE_SWITCH",
})

FLUSH_INTERVAL_S = 1.0 / 30.0
DEFAULT_BUDGET_MS = 2.0
MAX_TRACKED_UIDS = 256
MAX_CONSECUTIVE_ERRORS = 3


@dataclass(frozen=True, slots=True)
class BusEvent:
    """Immutable reactive notification (zero Blender RNA references)."""

    epoch: int
    revision: int
    kind: str
    uids: tuple[int, ...] = ()
    payload: tuple[tuple[str, object], ...] = ()


class SubscriptionToken:
    """Disposable subscription handle returned by ``StateBus.subscribe``."""

    __slots__ = ("_bus_ref", "token_id", "_disposed")

    def __init__(self, bus, token_id):
        self._bus_ref = weakref.ref(bus)
        self.token_id = token_id
        self._disposed = False

    @property
    def active(self) -> bool:
        return not self._disposed

    def dispose(self):
        if self._disposed:
            return
        self._disposed = True
        bus = self._bus_ref()
        if bus is not None:
            bus._unsubscribe(self.token_id)

    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc, _tb):
        self.dispose()
        return False


class _Subscriber:
    __slots__ = ("token_id", "owner_ref", "kinds", "cb_ref", "is_bound", "errors", "disabled")

    def __init__(self, token_id, owner, kinds, callback):
        self.token_id = token_id
        self.owner_ref = weakref.ref(owner) if owner is not None else None
        self.kinds = frozenset(kinds)
        if getattr(callback, "__self__", None) is not None:
            self.cb_ref = weakref.WeakMethod(callback)
            self.is_bound = True
        else:
            self.cb_ref = weakref.ref(callback)
            self.is_bound = False
        self.errors = 0
        self.disabled = False

    def resolve(self):
        if self.disabled:
            return None
        if self.owner_ref is not None and self.owner_ref() is None:
            return None
        return self.cb_ref()


class StateBus:
    """Coalesced reactive invalidation bus for Angelo UI cards, editors, and v5.0.0 Studio UI."""

    def __init__(self, *, flush_interval_s=FLUSH_INTERVAL_S, budget_ms=DEFAULT_BUDGET_MS):
        self._flush_interval_s = float(flush_interval_s)
        self._budget_ms = float(budget_ms)
        self._epoch = 1
        self._revision = 0
        self._next_token_id = 1
        self._subscribers = {}
        self._pending_kinds = []
        self._pending_uids = set()
        self._pending_payloads = {}
        self._overflow = False
        self._rendering = False
        self._timer_fn = None
        self._registered_handlers = []
        self._registered = False
        self._ui_mode = "blender_classic"

    @property
    def epoch(self) -> int:
        return self._epoch

    @property
    def revision(self) -> int:
        return self._revision

    @property
    def ui_mode(self) -> str:
        return self._ui_mode

    @property
    def subscriber_count(self) -> int:
        self._prune_dead()
        return len(self._subscribers)

    @property
    def registered(self) -> bool:
        return self._registered

    def set_ui_mode(self, mode):
        """Switch active UI shell mode without touching .blend scene data."""
        if mode not in {"angelo_studio", "blender_classic"}:
            raise ValueError(f"Unsupported UI mode: {mode!r}")
        if mode == self._ui_mode:
            return
        self._ui_mode = mode
        self.mark_dirty("UI_MODE_SWITCH", payload={"mode": mode})

    def subscribe(self, owner, kinds, callback) -> SubscriptionToken:
        """Register a weakly-held subscriber for ``kinds``; rejects anonymous lambdas."""
        if not callable(callback):
            raise TypeError("callback must be callable")
        if getattr(callback, "__name__", "") == "<lambda>":
            raise ValueError("StateBus rejects lambdas to prevent silent GC/leak bugs; use a bound method or def")
        kind_set = frozenset((kinds,) if isinstance(kinds, str) else kinds)
        unknown = kind_set - EVENT_KINDS
        if unknown:
            raise ValueError(f"Unknown StateBus event kinds: {sorted(unknown)}")
        if not kind_set:
            raise ValueError("StateBus.subscribe requires at least one event kind")
        tid = self._next_token_id
        self._next_token_id += 1
        self._subscribers[tid] = _Subscriber(tid, owner, kind_set, callback)
        return SubscriptionToken(self, tid)

    def _unsubscribe(self, token_id):
        self._subscribers.pop(token_id, None)

    def _prune_dead(self):
        dead = [tid for tid, sub in self._subscribers.items() if sub.resolve() is None]
        for tid in dead:
            self._subscribers.pop(tid, None)

    def mark_dirty(self, kind, *, uids=(), payload=None):
        """Record a dirty event without running subscribers synchronously."""
        if kind not in EVENT_KINDS:
            raise ValueError(f"Unknown StateBus event kind: {kind!r}")
        if self._rendering and kind in {"SCENE_DEPSGRAPH", "SCENE_MANY", "FRAME"}:
            return
        if kind == "SCENE_DEPSGRAPH":
            if self._overflow or len(self._pending_uids) + len(uids) > MAX_TRACKED_UIDS:
                self._overflow = True
                self._pending_uids.clear()
                kind = "SCENE_MANY"
            else:
                for uid in uids:
                    if isinstance(uid, int):
                        self._pending_uids.add(uid)
        if kind not in self._pending_kinds:
            self._pending_kinds.append(kind)
        if isinstance(payload, dict) and payload:
            self._pending_payloads[kind] = tuple(sorted((str(k), v) for k, v in payload.items()))
        self._schedule_timer()

    def on_load_pre(self):
        """Bump epoch and discard stale pre-load events."""
        self._epoch += 1
        self._pending_kinds.clear()
        self._pending_uids.clear()
        self._pending_payloads.clear()
        self._overflow = False

    def on_load_post(self):
        self.mark_dirty("LOAD_RESET")

    def on_undo_post(self):
        self._pending_uids.clear()
        self._overflow = False
        self.mark_dirty("UNDO_RESYNC")

    def on_redo_post(self):
        self._pending_uids.clear()
        self._overflow = False
        self.mark_dirty("REDO_RESYNC")

    def on_render_pre(self):
        self._rendering = True

    def on_render_post(self):
        self._rendering = False

    def _schedule_timer(self):
        if self._timer_fn is not None or not self._registered:
            return
        try:
            import bpy
        except ImportError:
            return
        if getattr(getattr(bpy, "app", None), "background", False):
            return
        timers = getattr(getattr(bpy, "app", None), "timers", None)
        if timers is None or not callable(getattr(timers, "register", None)):
            return

        def _tick():
            more = self.flush(max_ms=self._budget_ms)
            if more and self._registered:
                return self._flush_interval_s
            self._timer_fn = None
            return None

        self._timer_fn = _tick
        timers.register(_tick, first_interval=self._flush_interval_s, persistent=True)

    def flush(self, max_ms=None) -> bool:
        """Dispatch coalesced events within ``max_ms`` budget. Returns True if more remain."""
        if not self._pending_kinds:
            return False
        budget_s = (self._budget_ms if max_ms is None else float(max_ms)) / 1000.0
        start = time.perf_counter()
        self._prune_dead()
        while self._pending_kinds:
            kind = self._pending_kinds.pop(0)
            self._revision += 1
            uids = ()
            if kind == "SCENE_DEPSGRAPH":
                uids = tuple(sorted(self._pending_uids))
                self._pending_uids.clear()
            elif kind == "SCENE_MANY":
                self._overflow = False
                self._pending_uids.clear()
            payload = self._pending_payloads.pop(kind, ())
            ev = BusEvent(epoch=self._epoch, revision=self._revision, kind=kind, uids=uids, payload=payload)
            for sub in list(self._subscribers.values()):
                if kind not in sub.kinds:
                    continue
                fn = sub.resolve()
                if fn is None:
                    self._subscribers.pop(sub.token_id, None)
                    continue
                try:
                    fn(ev)
                    sub.errors = 0
                except Exception:
                    sub.errors += 1
                    if sub.errors >= MAX_CONSECUTIVE_ERRORS:
                        sub.disabled = True
            if budget_s > 0.0 and (time.perf_counter() - start) >= budget_s and self._pending_kinds:
                return True
        return False

    def register(self, bpy_mod=None):
        """Attach persistent Blender app handlers idempotently."""
        if self._registered:
            return
        if bpy_mod is None:
            try:
                import bpy as bpy_mod
            except ImportError:
                self._registered = True
                return
        handlers = getattr(getattr(bpy_mod, "app", None), "handlers", None)
        if handlers is None:
            self._registered = True
            return
        persistent = getattr(handlers, "persistent", lambda fn: fn)

        @persistent
        def _depsgraph_cb(_scene, depsgraph=None):
            if not self._subscribers or self._rendering:
                return
            uids = []
            if depsgraph is not None:
                updates = getattr(depsgraph, "updates", ())
                if len(updates) > MAX_TRACKED_UIDS:
                    self.mark_dirty("SCENE_MANY")
                    return
                for upd in updates:
                    uid = getattr(getattr(upd, "id", None), "session_uid", None)
                    if isinstance(uid, int):
                        uids.append(uid)
            self.mark_dirty("SCENE_DEPSGRAPH", uids=uids)

        @persistent
        def _load_pre_cb(*_args):
            self.on_load_pre()

        @persistent
        def _load_post_cb(*_args):
            self.on_load_post()

        @persistent
        def _undo_post_cb(*_args):
            self.on_undo_post()

        @persistent
        def _redo_post_cb(*_args):
            self.on_redo_post()

        @persistent
        def _frame_cb(scene, *_args):
            frame = getattr(scene, "frame_current", None)
            self.mark_dirty("FRAME", payload={"frame": frame} if frame is not None else None)

        @persistent
        def _render_pre_cb(*_args):
            self.on_render_pre()

        @persistent
        def _render_post_cb(*_args):
            self.on_render_post()

        @persistent
        def _render_cancel_cb(*_args):
            self.on_render_post()

        @persistent
        def _render_complete_cb(*_args):
            self.on_render_post()

        bindings = (
            ("depsgraph_update_post", _depsgraph_cb),
            ("load_pre", _load_pre_cb),
            ("load_post", _load_post_cb),
            ("undo_post", _undo_post_cb),
            ("redo_post", _redo_post_cb),
            ("frame_change_post", _frame_cb),
            ("render_pre", _render_pre_cb),
            ("render_post", _render_post_cb),
            ("render_cancel", _render_cancel_cb),
            ("render_complete", _render_complete_cb),
        )
        for attr, fn in bindings:
            lst = getattr(handlers, attr, None)
            if lst is not None:
                lst.append(fn)
                self._registered_handlers.append((attr, fn))
        self._registered = True

    def unregister(self, bpy_mod=None):
        """Remove every handler, timer, pending dirty bit, and subscriber idempotently."""
        if bpy_mod is None:
            try:
                import bpy as bpy_mod
            except ImportError:
                bpy_mod = None
        if bpy_mod is not None:
            timers = getattr(getattr(bpy_mod, "app", None), "timers", None)
            if self._timer_fn is not None and timers is not None:
                try:
                    if timers.is_registered(self._timer_fn):
                        timers.unregister(self._timer_fn)
                except Exception:
                    pass
            handlers = getattr(getattr(bpy_mod, "app", None), "handlers", None)
            if handlers is not None:
                for attr, fn in reversed(self._registered_handlers):
                    lst = getattr(handlers, attr, None)
                    if lst is not None:
                        try:
                            lst.remove(fn)
                        except ValueError:
                            pass
        self._timer_fn = None
        self._registered_handlers.clear()
        self._pending_kinds.clear()
        self._pending_uids.clear()
        self._pending_payloads.clear()
        self._overflow = False
        self._rendering = False
        self._subscribers.clear()
        self._registered = False


_DEFAULT_BUS = StateBus()


def default_bus() -> StateBus:
    return _DEFAULT_BUS


def register(bpy_mod=None):
    _DEFAULT_BUS.register(bpy_mod=bpy_mod)


def unregister(bpy_mod=None):
    _DEFAULT_BUS.unregister(bpy_mod=bpy_mod)
