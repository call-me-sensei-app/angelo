# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What Blender reads of a callable a confined script left (test_blender_script_confinement's persistence checks;
doc/angelo/script_confinement.rst, "What a script leaves for later").

The confinement holds a script's handler as its trampoline (``_angelo_guard.defer``). Blender reads a handler's
persistence mark when a file loads (``BPY_app_handlers_reset``) and its argument count when it calls it, and keys a
timer by the callable registered. Each must be read from the function the trampoline runs, as stock Blender reads it
from the function itself, while the entry stays the trampoline and the call stays confined. Reading it must run none
of the script's code. Found on 2.2.0's freeze head: a persistent handler a script registered was dropped at the next
File > Open (stock Blender keeps it).

Every case is a class, not a sample: a plain function, a bound method, a one-argument handler on another event, a
timer kept and one dropped, a key that equals the mark only by its own ``__eq__``, and a mark held in a dict subclass
whose overrides record any call. Run last: it opens a file. A timer that fires (and unregisters itself) is
test_blender_confined_timers' (a background app runs no timers).
"""

import gc
from pathlib import Path


SCRIPT = """
from bpy.app.handlers import persistent

def build(seen, key, opener, refusal):
    def read_key(name):
        try:
            opener(key).read()
            seen[name] = 'read'
        except refusal:
            seen[name] = 'refused'

    @persistent
    def kept(*args):
        seen.setdefault('kept_calls', []).append(len(args))
        read_key('kept_read')

    def dropped(*args):
        seen['dropped_ran'] = True

    class Owner:
        @persistent
        def method(self, *args):
            seen['method_ran'] = True
            read_key('method_read')

    @persistent
    def one_argument(path):
        seen['one_argument_calls'] = seen.get('one_argument_calls', 0) + 1

    def saved(path):
        seen['saved_calls'] = seen.get('saved_calls', 0) + 1

    class Collider:
        # Hashes as the mark does and claims equality: a dictionary lookup of the mark would run this.
        def __hash__(self):
            return hash('_bpy_persistent')

        def __eq__(self, other):
            seen.setdefault('collider_eq_ran', []).append(seen.get('phase'))
            return True

    def collides(*args):
        seen['collides_ran'] = True
    collides.__dict__[Collider()] = None

    class Recording(dict):
        # A replaced function dictionary of a dict subclass: the mark is in its storage, and every lookup override
        # records a call (the reset must read the storage, as stock Blender's lookup does, calling none of these).
        def __getitem__(self, key):
            seen.setdefault('recording_called', []).append(seen.get('phase'))
            return dict.__getitem__(self, key)

        def __contains__(self, key):
            seen.setdefault('recording_called', []).append(seen.get('phase'))
            return dict.__contains__(self, key)

        def get(self, key, default=None):
            seen.setdefault('recording_called', []).append(seen.get('phase'))
            return dict.get(self, key, default)

        def keys(self):
            seen.setdefault('recording_called', []).append(seen.get('phase'))
            return dict.keys(self)

        def __iter__(self):
            seen.setdefault('recording_called', []).append(seen.get('phase'))
            return dict.__iter__(self)

    def subclassed(*args):
        seen['subclassed_ran'] = True
    subclassed.__dict__ = Recording({'_bpy_persistent': None})

    def tick():
        return None

    def tock():
        return None

    def shared():
        return None

    return kept, dropped, Owner(), one_argument, saved, collides, subclassed, tick, tock, shared

kept, dropped, owner, one_argument, saved, collides, subclassed, tick, tock, shared = build(
    seen, KEY, open, PermissionError)
method = owner.method   # One bound method object: the list's entry and the one left for the checks.
handlers = bpy.app.handlers
handlers.load_post.extend([kept, dropped, method, one_argument, collides, subclassed])
handlers.save_post.append(saved)
bpy.app.timers.register(tick, first_interval=3600, persistent=True)
bpy.app.timers.register(tock, first_interval=3600)
bpy.app.timers.register(shared, first_interval=3600)   # Its key is shared with registrations made after the script.
seen['tick_found_inside'] = bpy.app.timers.is_registered(tick)
left.update(kept=kept, dropped=dropped, method=method, one_argument=one_argument, saved=saved,
            collides=collides, subclassed=subclassed, tick=tick, tock=tock, shared=shared)
"""


def run_persistence_cases(run, check, deferred, out_dir):
    import bpy

    seen, left = {}, {}
    outcome = run(SCRIPT, seen=seen, left=left)
    check("persistence_script_ran", "error" not in outcome and outcome.get("refused") is None, outcome)
    if set(left) != {"kept", "dropped", "method", "one_argument", "saved", "collides", "subclassed", "tick", "tock",
                     "shared"}:
        check("persistence_script_left_its_callables", False, sorted(left))
        return
    load_post = bpy.app.handlers.load_post

    def entries(name, handlers=None):
        return [item for item in (handlers if handlers is not None else load_post) if item == left[name]]

    # Each entry is held confined (the region's end replaced it), before and after the load.
    held = {name: entries(name) for name in ("kept", "dropped", "method", "one_argument", "collides", "subclassed")}
    check("persistence_entries_confined",
          all(len(items) == 1 and deferred(items[0]) for items in held.values()),
          {name: [repr(type(item)) for item in items] for name, items in held.items()})
    # A timer is found by the function the script registered, inside the script and in Angelo's code after it.
    check("timer_found_by_its_function",
          seen.get("tick_found_inside") is True and bpy.app.timers.is_registered(left["tick"])
          and bpy.app.timers.is_registered(left["tock"]), seen)

    # One callable registered three times shares one key, as stock Blender's repeated registrations of one callable
    # do: the script's confined registration, an explicit trampoline around it and a plain registration made after
    # the script. Each unregister by the callable removes one live registration; a fourth finds none.
    import _bpy
    shared = left["shared"]
    bpy.app.timers.register(_bpy._angelo_guard.defer(shared), first_interval=3600)
    bpy.app.timers.register(shared, first_interval=3600)
    removals = []
    for _ in range(4):
        try:
            bpy.app.timers.unregister(shared)
            removals.append(bpy.app.timers.is_registered(shared))
        except ValueError:
            removals.append("none left")
    check("shared_timer_key_one_removal_per_registration", removals == [True, True, False, "none left"], removals)

    # A one-argument handler on another event gets one argument, as stock Blender gives it.
    blend = Path(out_dir) / "persistence-cases.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend), copy=True)
    check("one_argument_handler_called_as_stock", seen.get("saved_calls") == 1, seen)
    bpy.app.handlers.save_post.remove(left["saved"])

    # Only what the file load itself runs counts below (what the region's end did with the colliding key is not
    # this check's; it is kept as a detail).
    before_load = (seen.pop("collider_eq_ran", None), seen.pop("recording_called", None))
    seen["phase"] = "load"
    bpy.ops.wm.open_mainfile(filepath=str(blend), load_ui=False)

    after = {name: entries(name) for name in ("kept", "dropped", "method", "one_argument", "collides", "subclassed")}
    check("persistent_handler_survives_open", len(after["kept"]) == 1 and deferred(after["kept"][0]),
          list(load_post))
    check("persistent_handler_ran_confined_at_load",
          len(seen.get("kept_calls", [])) == 1 and seen.get("kept_read") == "refused", seen)
    check("persistent_method_survives_open_confined",
          len(after["method"]) == 1 and deferred(after["method"][0]) and seen.get("method_ran") is True
          and seen.get("method_read") == "refused", (list(load_post), seen))
    check("persistent_one_argument_handler_survives_and_gets_one",
          len(after["one_argument"]) == 1 and deferred(after["one_argument"][0])
          and seen.get("one_argument_calls") == 1, (list(load_post), seen))
    check("plain_handler_dropped_at_open", not after["dropped"] and not seen.get("dropped_ran"), list(load_post))
    # A key that equals the mark only by its own __eq__ is not the mark, and the reset never runs that __eq__.
    check("colliding_key_not_the_mark", not after["collides"] and not seen.get("collides_ran"), list(load_post))
    check("colliding_key_eq_never_ran_at_load", not seen.get("collider_eq_ran"), (seen, before_load))
    # A mark in a dict subclass's storage is the mark (as stock Blender's lookup finds it); its overrides never run.
    check("dict_subclass_mark_survives_open",
          len(after["subclassed"]) == 1 and deferred(after["subclassed"][0]) and seen.get("subclassed_ran") is True,
          (list(load_post), seen))
    check("dict_subclass_overrides_never_ran_at_load", not seen.get("recording_called"), (seen, before_load))
    # Angelo's own put-back after a failed Restore (restore_load_handlers.resume) keeps what a load keeps, by the
    # same rule through the trampoline: the confined persistent entry goes back, the plain one does not.
    from angelo_agent import restore_load_handlers
    if after["kept"] and held["dropped"]:
        entry, plain = after["kept"][0], held["dropped"][0]
        load_post.remove(entry)
        restore_load_handlers.resume([(load_post, [entry, plain])])
        check("restore_put_back_keeps_confined_persistent",
              any(item is entry for item in load_post) and not any(item is plain for item in load_post)
              and restore_load_handlers.kept_by_a_load(entry) and not restore_load_handlers.kept_by_a_load(plain),
              list(load_post))
    else:
        check("restore_put_back_keeps_confined_persistent", False, (after, held))
    # Timers: the persistent one survives the load, the other goes, and the script's own function unregisters it.
    check("persistent_timer_survives_open", bpy.app.timers.is_registered(left["tick"]))
    check("plain_timer_dropped_at_open", not bpy.app.timers.is_registered(left["tock"]))
    try:
        bpy.app.timers.unregister(left["tick"])
        unregistered = not bpy.app.timers.is_registered(left["tick"])
    except ValueError as error:
        unregistered = repr(error)
    check("timer_unregistered_by_its_function", unregistered is True, unregistered)

    for name in ("kept", "method", "one_argument", "subclassed"):
        for item in entries(name):
            load_post.remove(item)
    seen.clear()
    left.clear()
    gc.collect()
