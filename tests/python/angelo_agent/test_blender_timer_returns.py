# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""An Angelo timer callback that returns a bool or a negative delay is reported and ended; Blender's own registration
rules stay as they are (``bpy_app_timers.cc``, ``handle_returned_value``; doc/angelo/performance.rst).

Blender reads a callback's return as the delay to its next run: ``False`` (and a negative delay, clamped to 0) re-runs
it on every event-loop pass, ``True`` once a second, for ever. For a callback whose module is Angelo's the native timer
code ends it instead and prints why, naming it and the value. In Blender's own event loop, checked once enough passes
were observed (never on a fixed wait, so a stalled loop cannot fail a correct build), with a deadline that reports
what never happened:
* Angelo callbacks returning False, True and -0.5 run once each and are no longer registered; a tuple ends as before;
  each refusal's line names the callback's qualified name and the value it returned;
* one returning delays runs until it returns None; a delay given by an object's ``__float__`` is converted once per
  run; a callback of another module returning False keeps running (Blender's behaviour, unchanged) until this suite
  unregisters it;
* a callable registered twice holds two timers: ``unregister`` removes one at a time and ``is_registered`` follows;
* a callback reached through ``functools.partial``, a bound method, a confined script's trampoline (``defer``), or
  those composed in any order, counts as its function's module; a callable object as its class's;
* reading which module a callback is runs none of its code: objects whose ``__getattribute__`` and ``__getattr__``
  count every call are never asked, and a negative delay given by ``__float__`` is reported from its value, its
  ``__repr__`` never run;
* the check holds ``functools.partial``'s genuine type from startup: with ``_functools.partial`` replaced while the
  timers run, a genuine partial still counts as its function's module and the replacing class is never read as one.
Every refusal line names its own callback; judging waits for every pass it needs, and missing ones fail it.

Factory-startup GUI, isolated state; no provider, account or network. ``run_native_suites.py --gui --include
test_blender_timer_returns``; ``timer-returns.json`` has ``success`` and ``phase == "complete"``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import functools
import json
import tempfile
import time
import traceback
from pathlib import Path

import _bpy
import _functools
import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-timer-returns-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "timer-returns.json"
state = {"phase": "startup", "checks": {}, "counts": {}}
counts = state["counts"]


def angelo(function):
    """``function`` as an Angelo module's (the native check reads ``__module__``)."""
    function.__module__ = "angelo_agent.timer_returns_suite"
    return function


def counted(name, value):
    def callback():
        counts[name] = counts.get(name, 0) + 1
        return value() if callable(value) else value
    callback.__qualname__ = name
    return callback


class Ticker:
    def step(self):
        counts["bound"] = counts.get("bound", 0) + 1
        return True


Ticker.step.__module__ = "angelo_agent.timer_returns_suite"


class Composed:
    def step(self):
        counts["composed_method"] = counts.get("composed_method", 0) + 1
        return False


Composed.step.__module__ = "angelo_agent.timer_returns_suite"
CALLBACKS = {
    "false": angelo(counted("false", False)),
    "true": angelo(counted("true", True)),
    "negative": angelo(counted("negative", -0.5)),
    "tuple": angelo(counted("tuple", (None, None))),
    "delays": angelo(counted("delays", lambda: 0.05 if counts.get("delays", 0) < 4 else None)),
    "outside": counted("outside", False),   # This suite's own module: Blender's rule, unchanged.
    "twice": angelo(counted("twice", 0.2)),
}
def named(name):
    """An Angelo function ``name`` taking the value it returns, counted under ``name`` (distinct refusal lines)."""
    def function(flag):
        counts[name] = counts.get(name, 0) + 1
        return flag
    function.__qualname__ = name
    return angelo(function)


PARTIAL = functools.partial(named("partial"), False)
STEP = Ticker().step   # One bound-method object: Blender keys a timer by the object registered.
hooks = {"asked": 0, "repr": 0, "eq": 0}


class Hooked:
    """A callable object whose attribute hooks count: the native check must never run them."""

    def __init__(self, name, value):
        self.name, self.value = name, value

    def __getattribute__(self, key):
        hooks["asked"] += 1
        return object.__getattribute__(self, key)

    def __getattr__(self, key):
        hooks["asked"] += 1
        raise AttributeError(key)

    def __call__(self):
        name = object.__getattribute__(self, "name")
        counts[name] = counts.get(name, 0) + 1
        return object.__getattribute__(self, "value")


class AngeloHooked(Hooked):
    __module__ = "angelo_agent.timer_returns_suite"   # Its class's module is Angelo's.


class Delay:
    """A delay given by ``__float__``: Blender converts it once per run."""

    def __float__(self):
        counts["float_conversions"] = counts.get("float_conversions", 0) + 1
        return 0.05


class NegativeDelay:
    """A negative delay given by ``__float__``: refused from the converted value, its ``__repr__`` never run."""

    def __float__(self):
        return -0.25

    def __repr__(self):
        hooks["repr"] += 1
        return "NegativeDelay()"


class FakePartial:
    """Put in ``_functools.partial``'s place: a class only named so must never be read as a partial."""

    def __getattribute__(self, key):
        hooks["asked"] += 1
        return object.__getattribute__(self, key)

    def __call__(self):
        counts["fake_partial"] = counts.get("fake_partial", 0) + 1
        return False


defer = _bpy._angelo_guard.defer   # A confined script's trampoline, as its timers get.
WRAPPED = {
    # A partial around a trampoline around an Angelo function: the r3 check stopped at the trampoline.
    "partial_deferred": functools.partial(defer(named("partial_deferred")), False),
    # A trampoline around a partial around a bound method.
    "deferred_partial_method": defer(functools.partial(Composed().step)),
    "angelo_object": AngeloHooked("angelo_object", False),
}
OUTSIDE_OBJECT = Hooked("outside_object", False)   # Not Angelo's: Blender's rule, and still never asked.
FLOATED = angelo(counted("floated", lambda: Delay() if counts.get("floated", 0) < 3 else None))
NEGATIVE_FLOAT = angelo(counted("negative_float", lambda: NegativeDelay()))
# A genuine partial made before the export is replaced (the check holds the genuine type from startup), and an
# object of the class put in its place (another module's: Blender's rule; its hooks never asked).
SURVIVOR = functools.partial(named("survivor"), False)
FAKE = FakePartial()


class CollidingKey(str):
    """A class-dictionary key hashing as ``__module__``: a hashed lookup would run its ``__eq__`` (review r6)."""

    def __hash__(self):
        return hash("__module__")

    def __eq__(self, other):
        hooks["eq"] += 1
        return str.__eq__(self, other)


def _collider_call(self):
    counts["collider"] = counts.get("collider", 0) + 1
    return False


# The colliding key first, so a hashed lookup of "__module__" meets it before the real entry.
Collider = type("Collider", (), {CollidingKey("collide"): 1, "__module__": "angelo_agent.timer_returns_suite",
                                 "__call__": _collider_call})
COLLIDER = Collider()
hooks["eq"] = 0   # Making the class compared its keys; from here only the timer check could.
PASSES_NEEDED = 6     # Passes of the other module's False callback seen before judging (it runs every pass).
DEADLINE_S = 60.0


def finish():
    if "saved_fd" in state:
        read_log()
    state["success"] = state["phase"] == "complete" and bool(state["checks"]) and all(state["checks"].values())
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_TIMER_RETURNS", json.dumps(state, default=str), flush=True)
    bpy.ops.wm.quit_blender()


def capture_log():
    """The app's stdout (where the native check prints) into a file, from here on."""
    sys.stdout.flush()
    state["saved_fd"] = os.dup(1)
    log = open(OUT / "timer-returns-stdout.log", "wb")   # .log: the native runner scans it.
    os.dup2(log.fileno(), 1)
    log.close()


def read_log():
    sys.stdout.flush()
    if "saved_fd" in state:
        saved = state.pop("saved_fd")
        os.dup2(saved, 1)
        os.close(saved)
    return (OUT / "timer-returns-stdout.log").read_text(encoding="utf-8", errors="replace")


def ready():
    """Enough event-loop passes observed to judge: every finite callback done, the repeaters seen often."""
    return (counts.get("delays") == 4 and counts.get("floated") == 3 and counts.get("outside", 0) >= PASSES_NEEDED
            and counts.get("outside_object", 0) >= PASSES_NEEDED
            and counts.get("fake_partial", 0) >= PASSES_NEEDED
            and all(counts.get(name) for name in ("false", "true", "negative", "tuple", "partial", "bound",
                                                  "partial_deferred", "composed_method", "angelo_object",
                                                  "negative_float", "survivor", "collider")))


def check():
    if not ready() and time.monotonic() - state["started"] < DEADLINE_S:
        return 0.05
    timers, checks = bpy.app.timers, state["checks"]
    try:
        state["ready"] = ready()   # False: the deadline passed; the checks below say what never happened.
        checks["every_pass_it_needs_was_observed"] = state["ready"]
        _functools.partial = state.pop("export", _functools.partial)   # The genuine export back.
        log = read_log()
        state["log"] = [line for line in log.splitlines() if line.startswith("Angelo: the timer callback")]
        module = "angelo_agent.timer_returns_suite."
        for name, shown in (("false", "False (bool)"), ("true", "True (bool)"), ("negative", "-0.5 (float)")):
            checks["angelo_%s_runs_once_and_ends" % name] = (counts.get(name) == 1
                                                              and not timers.is_registered(CALLBACKS[name]))
            checks["angelo_%s_refusal_names_it_and_its_value" % name] = (
                "Angelo: the timer callback %s%s returned %s;" % (module, name, shown) in log)
        checks["angelo_tuple_runs_once_and_ends"] = (counts.get("tuple") == 1
                                                     and not timers.is_registered(CALLBACKS["tuple"]))
        checks["delays_run_until_none"] = counts.get("delays") == 4 and not timers.is_registered(CALLBACKS["delays"])
        checks["a_float_delay_converts_once_per_run"] = (counts.get("floated") == 3
                                                         and counts.get("float_conversions") == 2)
        checks["partial_and_bound_method_are_their_functions_module"] = (
            counts.get("partial") == 1 and counts.get("bound") == 1 and not timers.is_registered(STEP)
            and not timers.is_registered(PARTIAL)
            and "%sTicker.step returned True (bool)" % module in log
            and "%spartial returned False (bool)" % module in log)
        checks["a_negative_float_delay_is_refused_from_its_value"] = (
            counts.get("negative_float") == 1 and not timers.is_registered(NEGATIVE_FLOAT)
            and "%snegative_float returned -0.25 (NegativeDelay)" % module in log and hooks["repr"] == 0)
        checks["a_genuine_partial_survives_a_replaced_export"] = (
            counts.get("survivor") == 1 and not timers.is_registered(SURVIVOR)
            and "%ssurvivor returned False (bool)" % module in log)
        checks["a_class_put_in_partials_place_is_not_read_as_one"] = (
            counts.get("fake_partial", 0) >= PASSES_NEEDED and timers.is_registered(FAKE))
        checks["composed_wrappers_are_their_functions_module"] = (
            counts.get("partial_deferred") == 1 and counts.get("composed_method") == 1
            and "%sComposed.step returned False (bool)" % module in log
            and "%spartial_deferred returned False (bool)" % module in log
            and not any(timers.is_registered(item) for item in WRAPPED.values()))
        checks["a_callable_object_is_its_class_module"] = counts.get("angelo_object") == 1 and \
            "%sAngeloHooked returned False (bool)" % module in log
        checks["reading_the_module_runs_no_hook"] = hooks["asked"] == 0
        checks["a_colliding_class_key_is_never_compared"] = (hooks["eq"] == 0 and counts.get("collider") == 1
                                                             and not timers.is_registered(COLLIDER))
        outside = CALLBACKS["outside"]
        checks["another_modules_false_keeps_running"] = (counts.get("outside", 0) >= PASSES_NEEDED
                                                         and timers.is_registered(outside)
                                                         and timers.is_registered(OUTSIDE_OBJECT))
        timers.unregister(outside)
        timers.unregister(OUTSIDE_OBJECT)
        timers.unregister(FAKE)
        checks["unregister_still_takes_the_callable"] = not timers.is_registered(outside)
        twice = CALLBACKS["twice"]
        first = timers.is_registered(twice)
        timers.unregister(twice)
        second = timers.is_registered(twice)
        timers.unregister(twice)
        checks["a_callable_registered_twice_holds_two_timers"] = first and second and not timers.is_registered(twice)
        state["phase"] = "complete"
    except Exception as error:   # noqa: BLE001 - the report says why.
        state.update(error=repr(error), traceback=traceback.format_exc())
    finish()
    return None


def start():
    timers = bpy.app.timers
    for name, callback in CALLBACKS.items():
        timers.register(callback, first_interval=0.1)
    timers.register(CALLBACKS["twice"], first_interval=0.1)   # Two timers of one callable.
    timers.register(PARTIAL, first_interval=0.1)
    timers.register(function=STEP, first_interval=0.1)
    for item in (*WRAPPED.values(), OUTSIDE_OBJECT, FLOATED, NEGATIVE_FLOAT, SURVIVOR, FAKE, COLLIDER):
        timers.register(item, first_interval=0.1)
    state["export"] = _functools.partial
    _functools.partial = FakePartial   # Replaced while the timers run; the check holds the genuine type.
    capture_log()
    state["phase"], state["started"] = "running", time.monotonic()
    timers.register(check, first_interval=0.5)


bpy.app.timers.register(start, first_interval=0.5)
