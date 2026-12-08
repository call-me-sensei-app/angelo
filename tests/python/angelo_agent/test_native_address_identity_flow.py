# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Regression cases for the original lifetime-reader requirements."""

import suite_isolation  # noqa: F401  First: never use a real provider login.

import ast
from types import SimpleNamespace
import unittest

from address_identity_flow import Flow
from address_identity_heap import State
from address_identity_summary import ReturnApplication, Substitution
from address_identity_values import EMPTY, Input, Ref, Shape, domain, reference
from test_native_address_identity import scan_sources, scan_sources_with_lines


class PlantedCases(unittest.TestCase):
    def test_return_projection_before_an_alias_keeps_the_return_finding(self):
        early = Input("first").project("field", "key")
        alias = Input("aliased").project("field", "key")
        allocation = Ref("callee allocation")
        returned = domain("address") | reference(allocation)
        heap = {allocation: Shape("dict", fields={"a": domain("input", early), "b": domain("input", alias)})}
        application = ReturnApplication(returned, heap)
        self.assertEqual(set(application.sources), {(early, False), (alias, False)})
        application.sources = ((early, False), (alias, False))
        site = ast.parse("saved = result").body[0]
        scope = type("Scope", (), {"source": SimpleNamespace(path=None)})
        index = SimpleNamespace(full={scope}, retention={None})

        for bound in ({"first": EMPTY, "aliased": EMPTY},
                      {"first": EMPTY, "aliased": reference(allocation)}):
            findings = []
            for cached in (False, True, True):
                flow = Flow(index, scope)
                flow.state = State()
                value = (application.apply(flow.state, bound, returned, heap) if cached else
                         Substitution(flow.state, bound, heap).value(returned))
                flow.retained(site, "module name saved", value)
                findings.append(flow.findings)
            self.assertEqual(findings, [{("stored", site, "module name saved")}] * 3)

    def kinds(self, sources, outside=None):
        return sorted((module, function, kind) for module, function, kind in scan_sources(sources, outside))

    def test_each_kind_is_found(self):
        found = self.kinds({
            "held": """
                import bpy
                _seen = {}
                _held = set()
                _cache = {}

                def stored_in_module(obj):
                    _seen[obj.as_pointer()] = obj.name

                class Watch:
                    def invoke(self, context, event):
                        self.window = context.window.as_pointer()

                def kept_by_a_timer(area):
                    pointer = area.as_pointer()
                    bpy.app.timers.register(lambda: pointer == 0)

                def keep(value):
                    _held.add(value)

                def handed_to_a_keeper(area):
                    keep(area.as_pointer())

                def key(block):
                    return block.as_pointer()

                def through_a_helper(block):
                    _cache[key(block)] = True

                def collect(out, block):
                    out.add(block.as_pointer())

                def filled_through_a_parameter(block):
                    collect(_held, block)

                def before_and_after_an_operator():
                    before = {obj.as_pointer() for obj in bpy.data.objects}
                    bpy.ops.wm.append(filename="x")
                    return [obj for obj in bpy.data.objects if obj.as_pointer() not in before]

                def before_and_after_a_removal(mesh):
                    pointer = mesh.as_pointer()
                    bpy.data.meshes.remove(mesh)
                    made = bpy.data.meshes.new("again")
                    return made.as_pointer() == pointer
            """})
        self.assertEqual(found, sorted([
            ("held", "stored_in_module", "stored"),
            ("held", "Watch.invoke", "stored"),
            ("held", "kept_by_a_timer", "closure"),
            ("held", "handed_to_a_keeper", "passed"),
            ("held", "through_a_helper", "stored"),
            ("held", "filled_through_a_parameter", "stored"),
            ("held", "before_and_after_an_operator", "across"),
            ("held", "before_and_after_a_removal", "across"),
        ]))

    def test_a_later_turn_a_resumed_generator_and_an_append_separate_a_read_from_its_use(self):
        found = self.kinds({
            "turns": """
                import bpy

                def kept_from_before_a_loop_that_closes_areas(window, keep):
                    pointer = keep.as_pointer()
                    for area in list(window.screen.areas):
                        if area.as_pointer() != pointer:
                            bpy.ops.screen.area_close()

                def kept_across_a_yield(obj):
                    pointer = obj.as_pointer()
                    yield
                    return pointer

                def kept_across_an_append(path):
                    before = {item.as_pointer() for item in bpy.data.objects}
                    with bpy.data.libraries.load(path) as (source, target):
                        target.objects = list(source.objects)
                    return [item for item in bpy.data.objects if item.as_pointer() not in before]
            """})
        self.assertEqual(found, [("turns", "kept_across_a_yield", "across"),
                                 ("turns", "kept_across_an_append", "across"),
                                 ("turns", "kept_from_before_a_loop_that_closes_areas", "across")])

    def test_a_returned_callback_and_a_shims_implementation_are_followed(self):
        outside = {"angelo_planted_windows": """
            def deferred(manager, pointer, advance):
                def tick():
                    found = next((w for w in manager.windows if w.as_pointer() == pointer), None)
                    return advance(found)
                return tick
        """}
        found = self.kinds({
            "planted_windows": "from angelo_planted_windows import *  # noqa: F403\n",
            "user": """
                import bpy
                from . import planted_windows

                def start(window):
                    bpy.app.timers.register(planted_windows.deferred(bpy.context.window_manager,
                                                                     window.as_pointer(), print))

                def builds_its_own(window):
                    pointer = window.as_pointer()

                    def tick():
                        return pointer
                    return tick
            """}, outside)
        self.assertEqual(found, [("user", "builds_its_own", "closure"), ("user", "start", "passed")])

    def test_a_nested_walks_container_is_followed_out_and_pairs_need_the_same_receiver(self):
        found = self.kinds({
            "walks": """
                _kept = set()
                _owners = {}

                def walk_escaping(tree):
                    seen = set()

                    def visit(node_tree):
                        seen.add(node_tree.as_pointer())
                    visit(tree)
                    return seen

                def keeps_a_walk(tree):
                    _kept.update(walk_escaping(tree))

                def pairs_two_different_blocks(items):
                    _owners[(items[0].as_pointer(), items[1].session_uid)] = True

                def pairs_with_another_blocks_number(a, b):
                    _owners[(a.as_pointer(), b.session_uid)] = True

                def number_of(block):
                    return int(block.session_uid)

                def label_uid(block):   # Named like a session-number helper; returns something else.
                    return block.name

                def pairs_through_a_helper(block):
                    _owners[(block.as_pointer(), number_of(block))] = True

                def pairs_with_a_helper_named_like_one(block):
                    _owners[(block.as_pointer(), label_uid(block))] = True

                def rebinding_uid(block):   # Returns a session number, but of another block than its argument.
                    block = block.parent
                    return int(block.session_uid)

                def pairs_through_a_rebinding_helper(block):
                    _owners[(block.as_pointer(), rebinding_uid(block))] = True

                def takes_the_address_back_out(block):
                    pair = (block.as_pointer(), block.session_uid)
                    _owners[pair[0]] = True

                def unpacks_the_address(block):
                    pointer, number = (block.as_pointer(), block.session_uid)
                    _owners[pointer] = number
            """})
        self.assertEqual(found, [("walks", "keeps_a_walk", "stored"),
                                 ("walks", "pairs_through_a_rebinding_helper", "stored"),
                                 ("walks", "pairs_two_different_blocks", "stored"),
                                 ("walks", "pairs_with_a_helper_named_like_one", "stored"),
                                 ("walks", "pairs_with_another_blocks_number", "stored"),
                                 ("walks", "takes_the_address_back_out", "stored"),
                                 ("walks", "unpacks_the_address", "stored")])

    def test_each_use_is_judged_by_the_binding_that_reaches_it(self):
        source = """
            import bpy
            _kept = set()

            async def kept_across_an_await(obj, step):
                pointer = obj.as_pointer()
                await step()
                return pointer == 0

            def compared_after_a_yield_then_cleared(obj):
                pointer = obj.as_pointer()
                yield
                same = pointer == 0
                pointer = None
                return same

            def registered_through_a_local_name(area):
                pointer = area.as_pointer()
                check = lambda: pointer == 0
                bpy.app.timers.register(check)

            def a_local_alias_of_a_module_set(obj):
                seen = _kept
                seen.add(obj.as_pointer())

            def rebound_before_the_free(obj):
                pointer = obj.as_pointer()
                pointer = obj.name
                bpy.ops.wm.save_mainfile()
                return pointer
        """
        found = scan_sources_with_lines({"uses": source})
        self.assertEqual(found, [
            ("uses", "a_local_alias_of_a_module_set", "stored", 23),
            ("uses", "compared_after_a_yield_then_cleared", "across", 12),
            ("uses", "kept_across_an_await", "across", 7),
            ("uses", "registered_through_a_local_name", "closure", 19),
        ])

    def test_parallel_assignment_reads_every_value_first_and_a_dict_once_valued_stays_so(self):
        """Codex r3: ``a, b = clean, a`` rebound ``a`` before reading the second value, and a later clean value made a
        dict that had held an address as a value read as address-keyed only."""
        found = scan_sources_with_lines({"held": """
            _kept = []

            def swap(objects):
                a = objects[0].as_pointer()
                a, b = 0, a
                _kept.append(b)

            def mixed(obj, other):
                table = {}
                table[obj.as_pointer()] = obj.as_pointer()
                table[other.as_pointer()] = 1
                for value in table.values():
                    _kept.append(value)

            def keyed_only(obj, other):
                table = {}
                table[obj.as_pointer()] = 1
                for value in table.values():
                    _kept.append(value)
            """})
        self.assertEqual([(row[1], row[2], row[3]) for row in found],
                         [("mixed", "stored", 13), ("swap", "stored", 6)])

    def test_a_branch_joins_and_aliases_and_literals_keep_what_they_hold(self):
        """Codex r4: a clear on one path erased the address on the other; a container filled through an alias, and a
        dict literal holding an address as a value, read as clean. Negative controls: a clear before the use in the
        same block, and on both branches, leaves nothing."""
        found = scan_sources_with_lines({"held": """
            _kept = []

            def one_path(obj, flag):
                key = obj.as_pointer()
                if flag:
                    key = 0
                _kept.append(key)

            def through_an_alias(obj):
                local = []
                alias = local
                alias.append(obj.as_pointer())
                _kept.append(local)

            def a_literal(obj, other):
                table = {other.as_pointer(): obj.as_pointer()}
                table[obj.as_pointer()] = 1
                for value in table.values():
                    _kept.append(value)

            def cleared_first(obj, flag):
                key = obj.as_pointer()
                if flag:
                    key = 0
                    _kept.append(key)

            def both_paths(obj, flag):
                key = obj.as_pointer()
                if flag:
                    key = 0
                else:
                    key = 1
                _kept.append(key)
            """})
        rows = [(row[1], row[2], row[3]) for row in found]
        self.assertIn(("one_path", "stored", 7), rows)
        self.assertIn(("through_an_alias", "stored", 13), rows)
        self.assertIn(("a_literal", "stored", 19), rows)
        self.assertNotIn("cleared_first", [row[0] for row in rows])

    def test_reads_within_one_moment_are_left_alone(self):
        found = self.kinds({
            "fine": """
                import bpy
                _views = {}
                _owners = {}

                def compare(area, pointer):
                    return area.as_pointer() == pointer

                def look_up(area):
                    return _views.get(area.as_pointer())

                def walk(tree):
                    seen = set()

                    def visit(node_tree):
                        if node_tree.as_pointer() in seen:
                            return
                        seen.add(node_tree.as_pointer())
                        for node in node_tree.nodes:
                            if node.node_tree is not None:
                                visit(node.node_tree)
                    visit(tree)
                    return len(seen)

                def paired_with_its_session_number(block):
                    _owners[(block.as_pointer(), block.session_uid)] = block.name

                def no_free_in_between(objects):
                    before = {obj.as_pointer() for obj in objects}
                    return [obj for obj in bpy.data.objects if obj.as_pointer() not in before]

                def by_session_number(block):
                    _owners[block.session_uid] = block.name

                def a_copy_or_a_python_removal_frees_no_block(obj, names):
                    seen = set(names)
                    before = {item.as_pointer() for item in bpy.data.objects}
                    matrix = obj.matrix_world.copy()
                    seen.remove(obj.name)
                    made = bpy.data.meshes.new("made")
                    return [item for item in bpy.data.objects if item.as_pointer() not in before], matrix, made
            """})
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
