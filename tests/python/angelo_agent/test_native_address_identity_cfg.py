# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exact source locations for the reaching-definition and allocation-site guarantees."""

import suite_isolation  # noqa: F401  First: never use a real provider login.

import unittest

from test_native_address_identity import check_sites


class ReachingValues(unittest.TestCase):
    check = check_sites

    def test_free_before_conditional_clear(self):
        self.check({"branches": """
            import bpy
            def maybe_cleared(obj, clear):
                held = obj.as_pointer()
                bpy.ops.wm.read_homefile()
                if clear:
                    held = None
                return held == 7  # expect across

            def always_cleared(obj, clear):
                held = obj.as_pointer()
                bpy.ops.wm.read_homefile()
                if clear:
                    held = None
                else:
                    held = obj.as_pointer()
                return held == 7
        """})

    def test_every_raising_statement_reaches_handlers_and_finally(self):
        self.check({"exceptions": """
            import bpy
            def handler(obj):
                try:
                    held = obj.as_pointer()
                    bpy.ops.wm.read_homefile()
                    held = None
                except RuntimeError:
                    return held == 7  # expect across

            def finalizer(obj):
                try:
                    held = obj.as_pointer()
                    bpy.ops.wm.read_homefile()
                    held = None
                finally:
                    assert held != 7  # expect across

            def clearing_before_dispatch(obj):
                try:
                    held = obj.as_pointer()
                    held = None
                    bpy.ops.wm.read_homefile()
                except RuntimeError:
                    assert held != 7
                else:
                    assert held != 7
                finally:
                    assert held != 7

            def fault_between_acquisition_and_clear(obj, might_raise):
                parked = None
                try:
                    parked = obj.as_pointer()
                    might_raise()
                    parked = None
                except ValueError:
                    return parked == 7  # expect across
        """})

    def test_loop_carried_definition_reaches_a_use_after_the_initializer(self):
        self.check({"loop": """
            import bpy
            def retained(items):
                carry = None
                for item in items:
                    incoming = carry
                    carry = None
                    bpy.ops.wm.read_homefile()
                    assert incoming != 7  # expect across
                    carry = item.as_pointer()

            def reset(items):
                carry = None
                for item in items:
                    carry = None
                    incoming = carry
                    bpy.ops.wm.read_homefile()
                    assert incoming != 7
                    carry = item.as_pointer()
        """})

    def test_break_continue_and_return_have_their_own_successors(self):
        self.check({"jumps": """
            import bpy
            def break_skips_else(items):
                for item in items:
                    saved = item.as_pointer()
                    bpy.ops.wm.read_homefile()
                    break
                else:
                    saved = None
                return saved == 7  # expect across

            def continue_skips_clear(items):
                saved = None
                for item in items:
                    assert saved != 7  # expect across
                    saved = item.as_pointer()
                    bpy.ops.wm.read_homefile()
                    continue
                    saved = None

            def return_runs_finally(obj):
                saved = obj.as_pointer()
                bpy.ops.wm.read_homefile()
                try:
                    return False
                finally:
                    assert saved != 7  # expect across

            def break_can_clear(items):
                for item in items:
                    saved = item.as_pointer()
                    bpy.ops.wm.read_homefile()
                    saved = None
                    break
                else:
                    saved = None
                return saved == 7

            def continue_prevents_fall_through(items):
                for item in items:
                    saved = item.as_pointer()
                    bpy.ops.wm.read_homefile()
                    continue
                    assert saved != 7

            def return_cannot_join_the_following_statement(obj, flag):
                saved = None
                if flag:
                    saved = obj.as_pointer()
                    bpy.ops.wm.read_homefile()
                    return False
                return saved == 7
        """})

    def test_closures_use_lexical_cells_at_each_escape(self):
        self.check({"closures": """
            import bpy
            def early(obj, flag):
                saved = obj.as_pointer()
                def compare():
                    return saved == 7
                alias = compare
                if flag:
                    return alias  # expect closure
                saved = None
                return alias

            def shadowed(obj):
                saved = obj.as_pointer()
                return lambda saved: saved == 7

            def newly_registered(obj):
                saved = None
                callback = lambda: saved == 7
                register = bpy.app.timers.register
                saved = obj.as_pointer()
                register(callback)  # expect closure

            def clean_before_export(obj):
                saved = obj.as_pointer()
                callback = lambda: saved == 7
                saved = None
                return callback

            def retain_callback(callback):
                bpy.app.timers.register(callback)

            def relayed_registration(obj):
                saved = obj.as_pointer()
                compare = lambda: saved == 7
                callback = lambda: compare()
                relay = retain_callback
                relay(callback=callback)  # expect closure

            def overridden_return(obj):
                saved = obj.as_pointer()
                try:
                    return lambda: saved == 7
                finally:
                    return False
        """})

    def test_alias_slots_and_ownership(self):
        self.check({"containers": """
            retired = []

            def key_only_gains_a_value(obj):
                cache = {obj.as_pointer(): 1}
                second = cache
                third = second
                third["last"] = obj.as_pointer()
                for value in cache.values():
                    retired.append(value)  # expect stored

            def keys_stay_separate(obj):
                cache = {obj.as_pointer(): 1}
                second = cache
                second[obj.as_pointer()] = 2
                for value in cache.values():
                    retired.append(value)

            def rebind_does_not_write_to_alias(obj):
                original = []
                alias = original
                original = [obj.as_pointer()]
                retired.append(alias)

            def old_alias_survives_rebind(obj):
                original = [obj.as_pointer()]
                alias = original
                original = []
                retired.append(alias)  # expect stored

            def tuple_slots_survive_aliases(obj):
                pair = (obj.as_pointer(), obj.session_uid)
                copy = pair
                alias = copy
                address, uid = alias
                retired.append(address)  # expect stored
                retired.append(uid)
                retired.append(alias)
        """})

    def test_held_out_while_else_and_nested_finally_on_continue(self):
        self.check({"unwind": """
            import bpy
            def exhausted(obj, count):
                held = None
                while count:
                    held = obj.as_pointer()
                    bpy.ops.wm.read_homefile()
                    count -= 1
                else:
                    assert held != 7  # expect across

            def refreshed(obj, count):
                held = None
                while count:
                    held = obj.as_pointer()
                    bpy.ops.wm.read_homefile()
                    count -= 1
                else:
                    held = obj.as_pointer()
                    assert held != 7

            def nested(obj, flags):
                for flag in flags:
                    token = obj.as_pointer()
                    try:
                        try:
                            if flag:
                                continue
                            token = None
                        finally:
                            bpy.ops.wm.read_homefile()
                    finally:
                        assert token != 7  # expect across

            def nested_clean(obj, flags):
                for flag in flags:
                    token = obj.as_pointer()
                    try:
                        try:
                            if flag:
                                continue
                        finally:
                            token = None
                            bpy.ops.wm.read_homefile()
                    finally:
                        assert token != 7
        """})

    def test_held_out_generator_capture_container_writes_and_starred_unpacking(self):
        self.check({"components": """
            import bpy
            kept = []

            def lazy(obj, things):
                token = obj.as_pointer()
                return (item == token for item in things)  # expect closure

            def lazy_uid(obj, things):
                token = obj.session_uid
                return (item == token for item in things)

            def queued(obj):
                records = {}
                alias = records
                row = alias.setdefault("queued", [])
                row.extend([obj.as_pointer()])
                bpy.ops.wm.read_homefile()
                return records["queued"][0] == 7  # expect across

            def clean_row(obj):
                records = {}
                row = records.setdefault("queued", [])
                row.extend([obj.session_uid])
                row.extend([5])
                bpy.ops.wm.read_homefile()
                return records["queued"][0] == 7

            def existing_default(obj):
                records = {"queued": 1}
                records.setdefault("queued", obj.as_pointer())
                kept.append(records["queued"])

            def middle(obj):
                row = ("meta", obj.as_pointer(), obj.session_uid, False)
                alias = row
                _, *body, _last = alias
                kept.append(body[0])  # expect stored
                kept.append(body[1])

            def middle_clean(obj):
                row = (obj.as_pointer(), obj.session_uid, "meta", False)
                alias = row
                _first, *body, _last = alias
                kept.append(body)
        """})

    def test_held_out_generator_resumption_is_a_loop_boundary(self):
        self.check({"stream": """
            def stream(items):
                for item in items:
                    yield item

            def carried(items):
                token = None
                for item in stream(items):
                    assert token != 7  # expect across
                    token = item.as_pointer()

            def current(items):
                for item in stream(items):
                    token = item.as_pointer()
                    assert token != 7
        """})

    def test_held_out_repeated_allocations_keep_only_live_aliases(self):
        self.check({"allocation": """
            import bpy

            def earlier_alias(items):
                previous = ()
                for item in items:
                    current = [item.as_pointer()]
                    if previous:
                        assert previous[0] != 7  # expect across
                    previous = current
                    bpy.ops.wm.read_homefile()

            def rebuilt(items):
                for item in items:
                    current = [item.as_pointer()]
                    assert current[0] != 7
                    bpy.ops.wm.read_homefile()
        """})

    def test_with_cleanup_on_normal_and_abrupt_exit(self):
        self.check({"manager": """
            def normal(obj, manager):
                held = obj.as_pointer()
                with manager:
                    pass
                return held == 7  # expect across

            def breaking(obj, managers):
                for manager in managers:
                    with manager:
                        held = obj.as_pointer()
                        break
                else:
                    held = None
                return held == 7  # expect across

            def refreshed(obj, manager):
                with manager:
                    held = obj.as_pointer()
                held = obj.as_pointer()
                return held == 7
        """})


if __name__ == "__main__":
    unittest.main()
