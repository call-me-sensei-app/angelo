# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A class call Blender rejects releases what it made, for every class, and the release can't remove the class
(``bpy_class_call``, bpy_rna.cc; doc/angelo/script_confinement.rst, "Work that outlives the script").

Blender reads a registered class's function again at each call. When the function no longer fits the call (its
argument count changed after registration) or is no longer a function, the call is refused; the instance Blender made
for it and the method it read must still be released. 2.2.0's freeze head released them only for an agent script's
class: an ordinary add-on's panel kept one instance (and one method reference) on every rejected redraw.

Cases, each a 3D view sidebar panel drawn again and again by the real draw loop after its ``draw`` was replaced:
* an ordinary add-on's panel whose ``draw`` takes more arguments than a draw passes;
* an ordinary add-on's panel whose ``draw`` is no longer a function;
* an agent script's panel (registered by a confined script) whose ``draw`` takes more arguments, the case 2.2.0
  already released, unchanged;
* an ordinary add-on's panel whose ``poll`` (a class method: no instance, the method alone) takes more arguments.
For each draw case: every instance Blender made is freed, each ``__del__``'s attempt to unregister its own class is
refused while Blender is still in that call ("cannot run while Blender is calling a class's read-only function"), the
class is still registered. For every case the method read for the call is released: the replaced functions' reference
counts stay as they were across the redraws, and the object that replaced ``draw`` is freed once the class lets go of
it. Each rejection is reported once.

Factory-startup GUI, isolated state; no provider, account, network or paid call. Run through
``run_native_suites.py --gui --include test_blender_class_call_refs``; ``class-call-refs.json`` has ``success`` and
``phase == "complete"``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import gc
import json
import weakref
import tempfile
import time
import traceback
from pathlib import Path

import addon_utils
import bpy

import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-class-call-refs-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ANGELO_STATE_DIR", str(OUT / "state"))
os.environ.setdefault("ANGELO_CONNECTIONS_DIR", str(OUT / "accounts"))
os.environ["ANGELO_DISABLE_KEYCHAIN"] = "1"
REPORT = OUT / "class-call-refs.json"
REFUSED = "cannot run while Blender is calling a class's read-only function"
CYCLES = 6   # Rejected redraws per panel before the counts are read.
state = {"phase": "startup", "checks": {}, "details": {}}
counts, errors, left = {}, {}, {}
live = {}   # kind -> ids of the instances alive now.


def bump(name):
    counts[name] = counts.get(name, 0) + 1


def made(kind, instance):
    """An instance's ``__init__``. Blender runs it twice on one instance (wrapping the struct, then calling the class
    with that wrapper), so an instance is counted once, by identity, while it is alive."""
    ids = live.setdefault(kind, set())
    if id(instance) not in ids:
        ids.add(id(instance))
        bump(kind + "_made")


def freed(kind, instance):
    """An instance's ``__del__``: counted, then tries to unregister its own class (refused inside Blender's call)."""
    live.setdefault(kind, set()).discard(id(instance))
    bump(kind + "_freed")
    cls = type(instance)
    try:
        bpy.utils.unregister_class(cls)
        bump(kind + "_unregistered")
    except Exception as error:   # noqa: BLE001 - recorded for the check.
        bump(kind + "_refused")
        errors[kind + "_refusal"] = str(error)[:200]


def draw_too_many(self, context, extra, more):
    """More arguments than a panel's draw is given: refused at every call."""


def poll_too_many(cls, context, extra):
    """More arguments than a panel's poll is given: refused at every call."""
    return True


class NotAFunction:
    """What replaces a panel's draw: not callable, and freed once nothing holds it (``42`` is immortal)."""


class ANGELO_PT_refs_arity(bpy.types.Panel):
    """An ordinary add-on's panel (the suite's own code); its draw is replaced below."""
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Item'
    bl_label = 'Refs arity'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        made("arity", self)

    def __del__(self):
        freed("arity", self)

    def draw(self, context):
        pass


class ANGELO_PT_refs_missing(bpy.types.Panel):
    """An ordinary add-on's panel whose draw stops being a function."""
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Item'
    bl_label = 'Refs missing'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        made("missing", self)

    def __del__(self):
        freed("missing", self)

    def draw(self, context):
        pass


class ANGELO_PT_refs_poll(bpy.types.Panel):
    """An ordinary add-on's panel whose poll is replaced below (its draw never runs: the poll is refused)."""
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Item'
    bl_label = 'Refs poll'

    @classmethod
    def poll(cls, context):
        return True

    def draw(self, context):
        pass


SCRIPT = """
class ANGELO_PT_refs_agent(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = 'Item'
    bl_label = 'Refs agent'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        made('agent', self)

    def __del__(self):
        freed('agent', self)

    def draw(self, context):
        pass

bpy.utils.register_class(ANGELO_PT_refs_agent)
ANGELO_PT_refs_agent.draw = draw_too_many   # After registration (which checks it): refused at each call.
left['agent'] = ANGELO_PT_refs_agent
"""


def registered(cls):
    return "bl_rna" in cls.__dict__


def report_hook(kind, value, trace):
    """Blender reports each rejected call through ``PyErr_Print``: recorded by panel, not printed (the log stays
    clean)."""
    text = str(value)
    for name in ("arity", "missing", "agent", "poll"):
        expected = "could not find function" if name == "missing" else "more than this call can pass"
        if f"ANGELO_PT_refs_{name}" in text and expected in text:
            bump("reported_" + name)
            return
    errors.setdefault("other_reports", []).append(f"{kind.__name__}: {text[:200]}")


def finish():
    state["details"].update(counts=dict(counts), errors=dict(errors))
    state["success"] = state["phase"] == "complete" and bool(state["checks"]) and all(state["checks"].values())
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_CLASS_CALL_REFS", json.dumps(state, default=str), flush=True)
    for cls in (left.get("agent"), ANGELO_PT_refs_arity, ANGELO_PT_refs_missing, ANGELO_PT_refs_poll):
        if cls is not None and registered(cls):
            try:
                bpy.utils.unregister_class(cls)
            except RuntimeError:
                pass
    sys.excepthook = sys.__excepthook__
    left.clear()
    bpy.ops.wm.quit_blender()


def view3d():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                return window, area
    return None, None


def redraw():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            area.tag_redraw()


def start():
    from angelo_agent import script_confinement
    from confinement_attacks_admit import admit
    _window, area = view3d()
    area.spaces.active.show_region_ui = True
    for cls in (ANGELO_PT_refs_arity, ANGELO_PT_refs_missing, ANGELO_PT_refs_poll):
        bpy.utils.register_class(cls)
    ANGELO_PT_refs_arity.draw = draw_too_many   # Registered with a fitting draw; it changed afterwards.
    ANGELO_PT_refs_missing.draw = NotAFunction()   # Held by the class alone.
    left["not_a_function"] = weakref.ref(ANGELO_PT_refs_missing.__dict__["draw"])
    ANGELO_PT_refs_poll.poll = classmethod(poll_too_many)
    admit("suite", SCRIPT)
    script_confinement.run_confined(SCRIPT, {"__name__": "__angelo_script__", "bpy": bpy, "made": made,
                                             "freed": freed, "draw_too_many": draw_too_many, "left": left},
                                    None, "suite", finish=dict)
    state["checks"]["script_registered_its_panel"] = "agent" in left and registered(left["agent"])
    # Every reference the classes hold is in place now: a call that kept the method it read would add one per call.
    state["details"]["refcounts_before"] = {"draw_too_many": sys.getrefcount(draw_too_many),
                                            "poll_too_many": sys.getrefcount(poll_too_many)}
    sys.excepthook = report_hook


started = time.monotonic()
KINDS = ("arity", "missing", "agent")   # The draw cases; "poll" makes no instance.


def tick():
    global started
    try:
        redraw()
        if state["phase"] == "startup":
            start()
            state["phase"], started = "drawing", time.monotonic()
            return 0.2
        if state["phase"] != "drawing":
            return None
        if ((any(counts.get(kind + "_made", 0) < CYCLES for kind in KINDS) or counts.get("reported_poll", 0) < CYCLES)
                and time.monotonic() - started < 30):
            return 0.2
        gc.collect()
        checks = state["checks"]
        classes = {"arity": ANGELO_PT_refs_arity, "missing": ANGELO_PT_refs_missing, "agent": left.get("agent")}
        for kind in KINDS:
            made_count, freed_count = counts.get(kind + "_made", 0), counts.get(kind + "_freed", 0)
            checks[kind + "_rejected_redraws_happened"] = made_count >= CYCLES
            checks[kind + "_every_instance_freed"] = (made_count >= CYCLES and freed_count == made_count
                                                      and not live.get(kind))
            checks[kind + "_del_unregister_refused_class_kept"] = (
                counts.get(kind + "_refused", 0) == freed_count and freed_count > 0
                and not counts.get(kind + "_unregistered") and REFUSED in errors.get(kind + "_refusal", "")
                and registered(classes[kind]))
        # One report per rejected call, and one instance per draw call (read between redraws, so the counts agree).
        checks["rejections_reported"] = (
            all(counts.get("reported_" + kind, 0) == counts.get(kind + "_made", 0) for kind in KINDS)
            and counts.get("reported_poll", 0) >= CYCLES and not errors.get("other_reports"))
        # The method each rejected call read was released: no reference gained across the redraws.
        after = {"draw_too_many": sys.getrefcount(draw_too_many), "poll_too_many": sys.getrefcount(poll_too_many)}
        state["details"]["refcounts_after"] = after
        checks["rejected_methods_released"] = after == state["details"]["refcounts_before"]
        # The object that replaced draw: freed once the class lets go of it (a kept reference would hold it).
        ANGELO_PT_refs_missing.draw = NotAFunction()
        gc.collect()
        checks["rejected_non_function_released"] = left["not_a_function"]() is None
        state["phase"] = "complete"
        finish()
        return None
    except Exception as error:   # noqa: BLE001 - the report says why.
        state.update(error=repr(error), traceback=traceback.format_exc())
        finish()
        return None


addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.app.timers.register(qa_boot.gated(tick), first_interval=0.5, persistent=True)
