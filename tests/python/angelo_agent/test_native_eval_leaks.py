# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""No eval task is answered in what the model can read (benchmark integrity: never game a benchmark, fix the class).

The scan, its scope and its rules are ``eval_leaks``'s (read its docstring); this test runs it on the tree and pins
each rule. The rule a reviewer checks first (orchestrator ruling, 11-28): a case's answer literals leak only when they
are ALL in ONE entry the model reads: one .py string literal (joined pieces included), or one entry of a data file (a
JSON object or list item, a markdown or reStructuredText paragraph). A guide that teaches the fix in general passes;
only an entry that copies a case's specifics fails. A guide call (``bpy.ops.angelo.*``) holding a case's graded
arguments fails too, a prose signature included.

Every task declares what would answer it, beside it and keyed by (set, id): ``ANSWERS`` (its literals) or
``ANSWERS_NONE`` (why its grade has none), with ``ANSWER_PARAMS`` for graded operator arguments; the task dicts stay as
they are. ``eval_leaks_undeclared.json`` lists today's undeclared (set, id)s and may only shrink.

Found by the break-it review of light-sky ab463e585ef (MUST-2: the Sky guide's example was a held-out case's exact
answer) and the review of 79212a9d35a (MUST-1: one-shot sets share the id "brief", so keying by id scanned one).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
import eval_leaks as scan  # noqa: E402

GUIDE = "scripts/addons_core/angelo_agent/feature_guide_scene.py"


def task(**fields):
    return dict({"id": "t", "kind": "edit", "prompt": "Make the scene look nice please."}, **fields)


class TreeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tasks, cls.unread = scan.every_task()

    def test_no_eval_task_is_answered_in_what_the_model_reads(self):
        self.assertEqual(self.unread, [], "an eval module whose tasks no scan reads: name its sets in TASK_SETS with "
                                          "tasks(name), or build eval_live_tasks' sets from it")
        objects = scan.scene_objects()
        self.assertIn("Statue", objects)
        self.assertIn("Eval Cube", objects)
        self.assertEqual(scan.leaks(self.tasks, scan.shipped_texts(), objects), [])

    def test_every_task_of_every_set_is_scanned(self):
        """Keyed by (set, id): every one-shot set's "brief" is its own task."""
        self.assertEqual(len(self.tasks), sum(len(scan.tasks_of(name)) for name in scan.set_names()))
        briefs = [key for key in self.tasks if key[1] == "brief"]
        self.assertGreater(len(briefs), 1)
        self.assertIn(("light-sky-nairobi", "lightsky_nairobi"), self.tasks)
        self.assertIn(("steering", "steer_resize"), self.tasks)

    def test_every_task_text_is_long_enough_to_check(self):
        self.assertEqual(scan.short_texts(self.tasks), [])

    def test_the_undeclared_list_only_shrinks(self):
        undeclared, allowed = set(scan.unchecked(self.tasks)), scan.undeclared_allowed()
        self.assertEqual(sorted(undeclared - allowed), [], "declare it in ANSWERS (or ANSWERS_NONE with why)")
        self.assertEqual(sorted(allowed - undeclared), [], "now declared or gone: remove from eval_leaks_undeclared")

    def test_declarations_are_well_formed_and_name_real_tasks(self):
        found = scan.declarations()
        for kind in ("answers", "nones", "params"):
            self.assertEqual(sorted(set(found[kind]) - set(self.tasks)), [], "declared for no task: " + kind)
        for key, declared in found["answers"].items():
            self.assertIsInstance(declared, (tuple, list), key)
            for answer in declared if isinstance(declared, list) else [declared]:
                self.assertIsInstance(answer, tuple, key)
                self.assertTrue(answer, key)
                for part in answer:
                    for alternative in part if isinstance(part, tuple) else (part,):
                        self.assertTrue(isinstance(alternative, str) or set(alternative) == {"near"}
                                        or set(alternative) <= {"value", "tol"} and "value" in alternative
                                        or set(alternative) <= {"vector", "tol", "any_order", "axes", "required"}
                                        and "vector" in alternative,
                                        key)
        for key, why in found["nones"].items():
            self.assertTrue(isinstance(why, str) and why.strip(), key)
            self.assertNotIn(key, found["answers"], key)
        for key, alternatives in found["params"].items():
            self.assertTrue(all(isinstance(params, dict) and params for params in alternatives), key)
        self.assertIn(("light-sky-key_fill", "lightsky_key_fill"), found["nones"])
        self.assertIn(("light-sky-nairobi", "lightsky_nairobi"), found["answers"])

    def test_each_declaration_catches_a_copy_of_what_its_grade_reads(self):
        """Review of d8fad66c626, MUST-1: a declaration is what the grade reads, so an entry copying the fixture's
        graded specifics fails, while the guides' own examples that share an ordinary name (a face called Head, a
        Terrain to scatter on, a Crate to put decals on) pass. Held out: each copy is written as a person's script
        would state it, never in the declaration's own words."""
        found = scan.declarations()
        cases = {   # (set, id): (a copy of the graded specifics, an ordinary entry sharing a name with them).
            ("face", "arkit_head"): ("head = bpy.data.objects['Head']\nhead.shape_key_add(name='jawOpen')",
                                     "bpy.data.objects['Head'].location.z += 1.0"),
            ("face", "expressive_mask"): ("face = bpy.data.objects['Mask']\nbpy.ops.angelo.face_markers()",
                                          "bpy.data.objects['Mask'].hide_render = True"),
            ("attach-stl_part", "attach_stl_part"): ("part.dimensions = (1.0, 0.8660254, 0.3)   # 24 triangles",
                                                     "bpy.ops.mesh.primitive_cylinder_add(vertices=6, depth=0.3)"),
            ("attach-folder_stl_part", "attach_folder_stl_part"): ("a hexagon 1 m across and 0.3 m thick",
                                                                   "a hexagon 0.3 m thick"),
            ("attach-terrain_heights", "attach_terrain_heights"): (
                "t = bpy.data.objects['Terrain']\nfor v in t.data.vertices: v.co.z = sample(v.co)",
                "ground = bpy.data.objects['Terrain']\nbpy.ops.angelo.scatter(layers=json.dumps(layers))"),
            ("attach-crate_texture", "attach_crate_texture"): (
                "obj = bpy.data.objects['Crate']\nnode = tree.nodes.new('ShaderNodeTexImage')",
                "obj = bpy.data.objects['Crate']\nbpy.ops.angelo.decal_place(decal='hex bolt')"),
            ("bake-pieces", "bake_pieces"): ("bake_maps(targets=['Crate_low', 'Ball_low'], selected_to_active=True)",
                                             "bake_maps(targets=['Crate_low'])"),
            ("oneshot-decals-tank", "brief"): ("primitive_cylinder_add(location=(3.0, 0.0, 1.0))\n"
                                               "obj.scale = (0.5, 0.5, 1.0)",
                                               "primitive_cylinder_add(radius=0.5, depth=2, location=(0, 0, 1))"),
        }
        for key, (copied, ordinary) in cases.items():
            self.assertIn(key, found["answers"], key)
            one = {key: self.tasks[key]}
            self.assertEqual(len(scan.leaks(one, {GUIDE: [copied]}, [], found)), 1, (key, copied))
            self.assertEqual(scan.leaks(one, {GUIDE: [ordinary]}, [], found), [], (key, ordinary))

    def test_a_measure_is_found_however_it_is_written(self):
        """Coordinator ruling on the review of b84e839c987, MUST-1: a case's graded measures are matched by value, so a
        guide stating them as a literal, a vector in any order, a scale or a constant expression answers the case;
        one stating other measures does not. The reviewer's forms first, then forms written for this test before the
        declarations (held out)."""
        found = scan.declarations()
        cases = {
            ("oneshot-decals-tank", "brief"): (
                ["primitive_cylinder_add(location=(2.9, 0, 1))\nobj.scale = (0.5, 0.5, 1)",   # The reviewer's.
                 "primitive_cylinder_add(radius=0.5, depth=2.0, location=(3.0, 0.0, 1.0))",
                 "obj.dimensions = (1, 1, 2)\nobj.location = (6/2, 0, 1)",
                 "a tank 1 m wide and 2 m high on the floor at x = 3 m",
                 "radius = 1/2; height = 2; at [3.1, -0.1, 1.0]",
                 # Review of b97e5624656: a wider tank further over, and coordinates one at a time.
                 "primitive_cylinder_add(radius=0.53, depth=2, location=(3.52, 0, 1))",
                 "radius = 0.5\ndepth = 2\nobj.location.x = 2.9\nobj.location.y = 0\nobj.location.z = 1",
                 # Review of b0c9c65e20d: a bigger cylinder scaled down to the tank.
                 "primitive_cylinder_add(radius=2, depth=4, location=(3, 0, 1))\nobj.scale = (.25, .25, .5)",
                 # Review of f7a2a5925de: another object's coordinate never stands in for the tank's.
                 "primitive_cylinder_add(radius=0.5, depth=2)\ntank.location.x = 3\ntank.location.z = 1\n"
                 "camera.location.y = -9",
                 # Review of c2787902cfa: looked-up names with spaces stay apart.
                 "primitive_cylinder_add(radius=0.5, depth=2)\nbpy.data.objects['Tank Body'].location.x = 3\n"
                 "bpy.data.objects['Camera Body'].location.y = -9",
                 # Review of aa1179b1679: any subscript keeps its object apart.
                 "primitive_cylinder_add(radius=0.5, depth=2)\nbpy.data.objects[0x0].location.x = 3\n"
                 "bpy.data.objects[0x1].location.y = -9",
                 # Review of ae23e374ffb: one object picked out of a literal list each time.
                 "primitive_cylinder_add(radius=0.5, depth=2)\n"
                 "bpy.data.objects[['Tank Body', 'Camera Body'][0]].location.x = 3\n"
                 "bpy.data.objects[['Tank Body', 'Camera Body'][1]].location.y = -9",
                 # Review of 6f6289c471a: a starred literal spread in before the index; a multi-line assignment
                 # in an entry with prose.
                 'bpy.ops.mesh.primitive_cylinder_add(radius=0.5, depth=2)\nbpy.data.objects["Cylinder"].location.x = 3'
                 '\nbpy.data.objects["Cylinder"].location.z = 1\n'
                 'bpy.data.objects[[*("Cube", "Camera"), "Cylinder"][1]].location.y = -9',
                 "Here is how to place it:\nprimitive_cylinder_add(radius=0.5, depth=2)\ntank.location.x = (\n    3\n)",
                 # Review of 6603257e3b5: code an example quotes in a string literal.
                 'Here:\nprimitive_cylinder_add(radius=0.5, depth=2)\nsnippet = """\ntank.location.x = 3\n"""',
                 # Held out: a location by index on a looked-up object beside a light's.
                 "primitive_cylinder_add(radius=0.5, depth=2)\nlamp.location[1] = 4\n"
                 "bpy.data.objects['Tank'].location[0] = 3.1"],
                ["primitive_cylinder_add(radius=0.5, depth=2, location=(0, 0, 1))",
                 "primitive_cylinder_add(radius=0.5, depth=2, location=(3, 5, 1))",
                 "a tank 1 m across standing at x = 3 m",
                 "primitive_cylinder_add(location=(3, 0, 1))",   # A default cylinder there: 2 m across.
                 "primitive_cylinder_add(radius=1e-2, location=(1, 2, 0))",
                 "primitive_cylinder_add()\no.location.x = 3\no.location.y = 0\no.location.z = 1",
                 "primitive_cylinder_add(radius=2.3, depth=7)\no.location.x = 3\no.location.y = 5",
                 # Review of f7a2a5925de: another object's Y never masks the tank's.
                 "primitive_cylinder_add(radius=0.5, depth=2)\ntank.location.x = 3\ntank.location.y = 5\n"
                 "camera.location.y = 0",
                 # Review of c2787902cfa: another looked-up object's Y never masks the tank's.
                 "primitive_cylinder_add(radius=0.5, depth=2)\nbpy.data.objects['Tank Body'].location.x = 3\n"
                 "bpy.data.objects['Tank Body'].location.y = 5\nbpy.data.objects['Camera Body'].location.y = 0",
                 # Review of aa1179b1679: the converse with hex subscripts.
                 "primitive_cylinder_add(radius=0.5, depth=2)\nbpy.data.objects[0x0].location.x = 3\n"
                 "bpy.data.objects[0x0].location.y = 5\nbpy.data.objects[0x1].location.y = 0",
                 # Review of ae23e374ffb: one object spelt two ways is one.
                 "primitive_cylinder_add(radius=0.5, depth=2)\nbpy.data.objects[0x0].location.x = 3\n"
                 "bpy.data.objects[0X0].location.y = 5",
                 # Held out: the same object by name, then by a folded literal list.
                 "primitive_cylinder_add(radius=0.5, depth=2)\nbpy.data.objects['Tank'].location.x = 3\n"
                 "bpy.data.objects[('Tank', 'Lamp')[0]].location.y = 5",
                 # Review of 6f6289c471a: a signed index picks the same object.
                 'primitive_cylinder_add(radius=0.5, depth=2)\nbpy.data.objects["Cylinder"].location.x = 3\n'
                 'bpy.data.objects[("Camera", "Cylinder")[-1]].location.y = 5',
                 # Review of 6603257e3b5: a Boolean index picks the same object; an index from the end is an axis.
                 'primitive_cylinder_add(radius=0.5, depth=2)\nbpy.data.objects["Cylinder"].location.x = 3\n'
                 'bpy.data.objects[("Camera", "Cylinder")[True]].location.y = 5',
                 "primitive_cylinder_add(radius=0.5, depth=2)\ntank.location.x = 3\ntank.location[-2] = 5",
                 # Held out: a float index is no coordinate (and never stops the scan).
                 "primitive_cylinder_add(radius=0.5, depth=2)\ntank.location[0.0] = 3\ntank.location[1] = 5",
                 # Held out: the tank's own Y off the spot, another object's X elsewhere.
                 "primitive_cylinder_add(radius=0.5, depth=2)\ntank.location.x = 3\ntank.location.y = 4\n"
                 "lamp.location.x = 9"]),
            ("attach-stl_part", "attach_stl_part"): (
                ["part.dimensions = (1.0, 0.8660254, 0.3)   # 24 triangles",   # The reviewer's.
                 "dims = (0.3, 1, sqrt(3)/2)",
                 "primitive_cylinder_add(vertices=6, radius=0.5, depth=0.3)",
                 "a hexagonal prism 1 m across and 0.3 m thick",
                 # Review of b97e5624656: leading-dot decimals, a root of an expression, six sides as 3*2.
                 "dimensions=(1, .8660254, .3)", "(1, math.sqrt(1 - 0.25), 0.3)",
                 "primitive_cylinder_add(vertices=3*2, radius=0.5, depth=0.3, end_fill_type='TRIFAN')",
                 "primitive_cylinder_add(vertices=(2+1)*2, radius=0.5, depth=0.3)",   # Review of b0c9c65e20d.
                 "primitive_cylinder_add(vertices=4-(1-3), radius=0.5, depth=0.3)",   # Review of 963b06e355a.
                 "primitive_cylinder_add(vertices=2*((1-3)+5), radius=0.5, depth=0.3)",   # Review of bae34bd9e6a.
                 "Bring in the attached bracket.stl with wm.stl_import"],
                ["part.dimensions = (1.0, 1.0, 0.3)", "primitive_cylinder_add(vertices=6, depth=0.3)",
                 "a hexagon 0.3 m thick"]),
            ("attach-folder_stl_part", "attach_folder_stl_part"): (
                ["size = [math.sqrt(3) / 2, 0.3, 1.0]"], ["size = [0.5, 0.3, 1.0]"]),
        }
        for key, (copies, ordinary) in cases.items():
            one = {key: self.tasks[key]}
            for entry in copies:
                self.assertEqual(len(scan.leaks(one, {GUIDE: [entry]}, [], found)), 1, (key, entry))
            for entry in ordinary:
                self.assertEqual(scan.leaks(one, {GUIDE: [entry]}, [], found), [], (key, entry))
        named = {   # Review of b0c9c65e20d: the fixture's own names and values, whatever route the entry teaches.
            ("face", "arkit_head"): ("Fit 'Head' with its eyeballs 'Eye L' and 'Eye R', then Join as Shapes",
                                     "Fit the 'Head' mesh's markers"),
            ("attach-terrain_heights", "attach_terrain_heights"): (
                "t = bpy.data.objects['Terrain']\nfor u, v, r in [(0.3, 0.3, 0.18), (0.7, 0.4, 0.14)]: lift(u, v)",
                "t = bpy.data.objects['Terrain']\nfor u, v, r in [(0.5, 0.5, 0.2)]: lift(u, v)"),
        }
        for key, (copied, ordinary) in named.items():
            one = {key: self.tasks[key]}
            self.assertEqual(len(scan.leaks(one, {GUIDE: [copied]}, [], found)), 1, (key, copied))
            self.assertEqual(scan.leaks(one, {GUIDE: [ordinary]}, [], found), [], (key, ordinary))
        for key, text, hits in (   # Review of 963b06e355a: JSON values keep their quotes, nested lists their numbers.
                (("face", "arkit_head"), '{"target": "Head", "left": "Eye L", "right": "Eye R"}', 1),
                (("face", "arkit_head"), '{"target": "Head", "note": "a sculpt"}', 0),
                (("face", "arkit_head"), '{"tip": "Fit \\"Head\\" with \\"Eye L\\" and \\"Eye R\\""}', 1),
                (("attach-terrain_heights", "attach_terrain_heights"),
                 '{"file": "heights.png", "hills": [[0.3, 0.3, 0.18], [0.7, 0.4, 0.14], [0.45, 0.75, 0.2]]}', 1)):
            entries = scan.data_entries(text, ".json")
            self.assertEqual(len(scan.leaks({key: self.tasks[key]}, {"guide.json": entries}, [], found)), hits, text)
        crate = {("attach-folder_texture", "attach_folder_texture"):
                 self.tasks[("attach-folder_texture", "attach_folder_texture")]}
        entries = scan.data_entries('{"tip": "Put wood.png on Crate as an image texture"}', ".json")
        self.assertEqual(len(scan.leaks(crate, {"guide.json": entries}, [], found)), 1, entries)
        # A data file's numbers count too: a JSON object's number list is in its entry.
        stl = {("attach-stl_part", "attach_stl_part"): self.tasks[("attach-stl_part", "attach_stl_part")]}
        entries = scan.data_entries('{"part": "bracket", "dimensions": [1.0, 0.866, 0.3]}', ".json")
        self.assertEqual(len(scan.leaks(stl, {"guide.json": entries}, [], found)), 1, entries)

    def test_every_held_out_build_accuracy_test_declares_its_answer(self):
        """Review of cbb6b98cdbb, MUST-1: the merged release registered held-out briefs with no declaration. Every
        one-shot test of the accuracy groups, develop and held out, declares one, and none is on the exception list."""
        import scenario_specs as specs
        found, allowed = scan.declarations(), scan.undeclared_allowed()
        for group in ("oneshot-accuracy-develop", "oneshot-accuracy-held-out"):
            for name in specs.ONESHOT_GROUPS[group]:
                key = (name, "brief")
                self.assertIn(key, self.tasks, key)
                self.assertTrue(scan.answer_of(key, self.tasks[key], found), key)
                self.assertNotIn(key, allowed, key)

    def test_a_test_modules_own_answers_declare_nothing(self):
        """A test file's module-level ``ANSWERS`` (a stub's replies) is never a task's declaration: the full suite
        imports test modules in an order the scan can't see."""
        import types
        stub = types.ModuleType("test_native_leak_stub")
        stub.__file__ = str(HERE / "test_native_leak_stub.py")
        stub.ANSWERS = {("not", "a task"): ("x",)}
        sys.modules[stub.__name__] = stub
        try:
            self.assertNotIn(("not", "a task"), scan.declarations()["answers"])
        finally:
            del sys.modules[stub.__name__]


class RuleTests(unittest.TestCase):
    def leaks(self, entries, *tasks, objects=()):
        """Each of ``tasks``: a task dict, or (task, answer, params) declared for it."""
        keyed, found = {}, {"answers": {}, "nones": {}, "params": {}}
        for index, entry in enumerate(tasks):
            key = ("set", "t%d" % index)
            entry, answer, params = entry if isinstance(entry, tuple) else (entry, (), ())
            keyed[key] = entry
            if answer:
                found["answers"][key] = answer
            if params:
                found["params"][key] = params
        return scan.leaks(keyed, {GUIDE: list(entries)}, list(objects), found)

    def test_a_general_fix_passes_and_a_scene_copying_example_fails(self):
        held_out = (task(), ("Rock", "hide_render"), ())
        general = ["The object is hidden in renders: Disable in Renders (the camera icon) is off, hide_render.",
                   "Some scenes have a Rock or a Tree in them."]
        self.assertEqual(self.leaks(general, held_out), [])
        copied = general + ["bpy.data.objects['Rock'].hide_render = False   # Show the rock in renders again."]
        self.assertEqual(len(self.leaks(copied, held_out)), 1)

    def test_the_answer_counts_restated(self):
        place = (task(), (("Nairobi", {"near": (-1.29, 36.82)}), "2026-03-03", "07:15"), ())
        for entry in ("Nairobi at 7:15 am on 3 March 2026", "The sun at -1.29, 36.82 on March 3rd, 07.15",
                      "sky(latitude=-1.3, longitude=36.8, date='2026-03-03', time='07:15')"):
            self.assertEqual(len(self.leaks([entry], place)), 1, entry)
        for entry in ("Nairobi on 3 March 2026", "Nairobi at 7:15", "At 07:15 on 2026-03-03 in Lisbon"):
            self.assertEqual(self.leaks([entry], place), [], entry)

    def test_a_call_with_the_graded_arguments_fails(self):
        fill = (task(), (), ({"roles": {"KEY", "FILL"}, "side": "RIGHT"},))
        for entry in ("bpy.ops.angelo.light_rig(roles={'KEY', 'FILL', 'RIM'}, side='RIGHT')",
                      "running bpy.ops.angelo.light_rig(roles={'FILL','KEY'}, side='RIGHT', subjects=json list)"):
            self.assertEqual(len(self.leaks([entry], fill)), 1, entry)
        for entry in ("bpy.ops.angelo.light_rig(roles={'KEY'}, side='RIGHT')",
                      "bpy.ops.angelo.light_rig(roles={'KEY', 'FILL'}, side='LEFT')",
                      "roles KEY/FILL/RIM/BACK/TOP; side LEFT/RIGHT"):
            self.assertEqual(self.leaks([entry], fill), [], entry)
        place = (task(), (), ({"city": "Lisbon", "date": "2026-06-21", "time": "17:40"},))
        self.assertEqual(len(self.leaks(["bpy.ops.angelo.sky(city='lisbon', date='2026-06-21', time='17:40')"],
                                        place)), 1)

    def test_a_whole_request_and_numbers_in_range_fail_too(self):
        """Review of cbb6b98cdbb, SHOULD-1: Sky takes the whole request as JSON, and a cover or a visibility as a
        number; a guide giving a case's recipe in either form answers it."""
        fog = (task(), (), ({"clouds": {"any": ["OVERCAST", {"min": 0.75}]}, "haze": "FOG"},
                            {"clouds": {"any": ["OVERCAST", {"min": 0.75}]}, "visibility": {"max": 1.0}}))
        for entry in ("""bpy.ops.angelo.sky(request=json.dumps({"clouds": "OVERCAST", "haze": "FOG"}))""",
                      """bpy.ops.angelo.sky(request='{"place": {"city": "Oslo"}, "clouds": 0.9, "haze": "FOG"}')""",
                      "bpy.ops.angelo.sky(clouds=0.8, visibility=0.4)"):
            self.assertEqual(len(self.leaks([entry], fog)), 1, entry)
        for entry in ("bpy.ops.angelo.sky(clouds=0.5, visibility=0.4)",
                      """bpy.ops.angelo.sky(request=json.dumps({"clouds": "OVERCAST", "haze": "LIGHT"}))"""):
            self.assertEqual(self.leaks([entry], fog), [], entry)
        place = (task(), (), ({"city": "Nairobi", "date": "2026-03-03", "time": "07:15"},
                              {"latitude": {"min": -1.34, "max": -1.24}, "longitude": {"min": 36.77, "max": 36.87},
                               "date": "2026-03-03", "time": "07:15"}))
        broken = """bpy.ops.angelo.sky(request=json.dumps({"clouds": "BROKEN", "haze": "FOG"}), haze='CLEAR')"""
        import eval_light_sky_tasks as light_sky
        real = light_sky.ANSWER_PARAMS[("light-sky-overcast_fog", "lightsky_overcast_fog")]
        self.assertEqual(len(self.leaks([broken], (task(), (), real))), 1)   # The JSON wins (sky_ui.request_from).
        key_fill = light_sky.ANSWER_PARAMS[("light-sky-key_fill", "lightsky_key_fill")]
        rim_left = light_sky.ANSWER_PARAMS[("light-sky-rim_left", "lightsky_rim_left")]
        for entry, params, hits in (
                ("bpy.ops.angelo.light_rig(side='RIGHT')", key_fill, 1),   # Key and fill by its default roles.
                ("bpy.ops.angelo.light_rig(roles={'RIM'}, side='RIGHT')", key_fill, 0),
                ("bpy.ops.angelo.light_rig()", key_fill, 0),
                ("bpy.ops.angelo.light_rig(side='AUTO')", key_fill, 1),   # Review of b97e5624656: usual sides.
                ("bpy.ops.angelo.light_rig(side='AUTO')", rim_left, 1),
                ("bpy.ops.angelo.light_rig(roles={'RIM'}, side='RIGHT')", rim_left, 0),   # A lone rim: right.
                ("bpy.ops.angelo.light_rig(roles={'KEY', 'RIM'}, side='RIGHT')", rim_left, 1),
                ("light_rig: bpy.ops.angelo.light_rig(roles=role_set, side='RIGHT', subjects=JSON list)", key_fill, 0)):
            self.assertEqual(len(self.leaks([entry], (task(), (), params))), hits, entry)
        wholesale = """bpy.ops.angelo.sky(request='{"clouds": "BROKEN"}', haze='FOG')"""   # The JSON alone counts.
        self.assertEqual(self.leaks([wholesale], (task(), (), real)), [])
        # Review of b0c9c65e20d: a visibility makes haze only in a JSON request, at any distance.
        self.assertEqual(self.leaks(["bpy.ops.angelo.sky(clouds='OVERCAST', visibility=20)"], (task(), (), real)), [])
        far = """bpy.ops.angelo.sky(request='{"clouds": "OVERCAST", "visibility": 30}')"""
        self.assertEqual(len(self.leaks([far], (task(), (), real))), 1)
        for request, hits in (('{"clouds": "OVERCAST", "visibility": 0}', 0),   # Review of 963b06e355a: refused values.
                              ('{"clouds": "OVERCAST", "visibility": 301}', 0),
                              ('{"haze": "FOG", "sun_intensity": 0}', 1),   # No direct sun by its light turned off.
                              ('{"haze": "FOG", "sun_intensity": 0.25}', 1),   # Review of bae34bd9e6a: no disc counted.
                              ('{"haze": "FOG", "sun_intensity": -1}', 0),   # Refused.
                              ('{"clouds": "OVERCAST", "haze": "FOG", "visibility": 0}', 0),   # The visibility wins.
                              # Review of f7a2a5925de: a null visibility is the preset's; 0.3 is stored above the
                              # disc's 0.3; a cover the resolver refuses.
                              ('{"clouds": "OVERCAST", "haze": "FOG", "visibility": null}', 1),
                              ('{"haze": "FOG", "sun_intensity": 0.3}', 0),
                              ('{"clouds": 1.1, "haze": "FOG"}', 0),
                              # Held out: a cover inside the range, a light just below the stored threshold.
                              ('{"clouds": 0.9, "haze": "MIST"}', 1),
                              ('{"haze": "HAZY", "sun_intensity": 0.29}', 1),
                              # Review of c2787902cfa: a negative the float rounds to -0 is still refused.
                              ('{"haze": "FOG", "sun_intensity": -1e-50}', 0),
                              ('{"haze": "MIST", "sun_intensity": -0.0}', 1)):   # Held out: -0 is 0.
            entry = "bpy.ops.angelo.sky(request='%s')" % request
            self.assertEqual(len(self.leaks([entry], (task(), (), real))), hits, entry)
        # Review of f7a2a5925de: the operator's 0 visibility sends none, so the named haze's own applies.
        for entry, hits in (("bpy.ops.angelo.sky(clouds='OVERCAST', haze='FOG', visibility=0)", 1),
                            ("bpy.ops.angelo.sky(clouds='BROKEN', haze='MIST', visibility=0.0)", 1),   # Held out.
                            ("bpy.ops.angelo.sky(clouds='OVERCAST', haze='FOG', visibility=0.01)", 0),   # Refused.
                            # Review of c2787902cfa: the operator's Clouds is a name, and it has no sun intensity.
                            ("bpy.ops.angelo.sky(clouds=0.9, haze='MIST', visibility=0)", 0),
                            ("bpy.ops.angelo.sky(sun_intensity=0.1, haze='FOG')", 0),
                            ("bpy.ops.angelo.sky(clouds='BROKEN', haze='HAZY')", 1),   # Held out.
                            # Review of aa1179b1679: a keyword the operator lacks raises; RNA's float32 of 0.02 is
                            # below the resolver's range.
                            ("bpy.ops.angelo.sky(clouds='OVERCAST', haze='FOG', sun_intensity=0.1)", 0),
                            ("bpy.ops.angelo.sky(clouds='OVERCAST', haze='FOG', visibility=0.02)", 0),
                            ("bpy.ops.angelo.sky(clouds='OVERCAST', haze='FOG', visibility=0.021)", 1),   # Held out.
                            ("bpy.ops.angelo.sky(clouds='OVERCAST', haze='MIST', cover=1)", 0),   # Held out.
                            # Review of ae23e374ffb: an unpacked literal's keywords count; RNA clamps -1 to 0 (the
                            # haze's own) and 301 to 300.
                            ("bpy.ops.angelo.sky(clouds='OVERCAST', haze='FOG', **{'sun_intensity': 0.1})", 0),
                            ("bpy.ops.angelo.sky(clouds='OVERCAST', haze='FOG', visibility=-1)", 1),
                            ("bpy.ops.angelo.sky(clouds='BROKEN', haze='MIST', visibility=301)", 1),   # Held out.
                            ("bpy.ops.angelo.sky(**{'clouds': 'OVERCAST', 'haze': 'HAZY'})", 1),   # Held out.
                            # Review of 6f6289c471a: an unpacked request is read as written; a stated keyword the
                            # operator lacks or one given twice raises, whatever else is unpacked; an int too big
                            # for a float is refused before the clamp.
                            ("""bpy.ops.angelo.sky(**{'request': '{"clouds":"OVERCAST","haze":"FOG"}'})""", 1),
                            ("bpy.ops.angelo.sky(clouds='OVERCAST', haze='FOG', sun_intensity=0.1, **extra)", 0),
                            ("bpy.ops.angelo.sky(clouds='OVERCAST', **{'haze': 'FOG'}, **{'haze': 'MIST'})", 0),
                            ("bpy.ops.angelo.sky(clouds='OVERCAST', haze='FOG', visibility=%s)" % ("9" * 310), 0),
                            # Held out: a keyword given twice by name and by unpacking; a JSON request unpacked
                            # alongside a known keyword.
                            ("bpy.ops.angelo.sky(clouds='OVERCAST', haze='FOG', **{'clouds': 'BROKEN'})", 0),
                            ("""bpy.ops.angelo.sky(north=0, **{'request': '{"clouds":"BROKEN","haze":"MIST"}'})""",
                             1),
                            # Review of 6603257e3b5: a dict literal keeps a repeated key's last value; a nested
                            # literal unpack is spread in; a JSON object only counts for a property that takes JSON.
                            ('bpy.ops.angelo.sky(**{"clouds": "BROKEN", "clouds": "OVERCAST", "haze": "FOG"})', 1),
                            ('bpy.ops.angelo.sky(clouds="OVERCAST", haze="FOG", **{"sun_intensity": 0.1, **{}})', 0),
                            ("""bpy.ops.angelo.sky(**{'city': '{"clouds":"OVERCAST","haze":"FOG"}'})""", 0),
                            # Held out: the same text given to a plain field by name; a nested unpack's keyword.
                            ("""bpy.ops.angelo.sky(date='{"clouds":"OVERCAST","haze":"FOG"}')""", 0),
                            ('bpy.ops.angelo.sky(**{**{"clouds": "OVERCAST"}, "haze": "MIST"})', 1)):
            self.assertEqual(len(self.leaks([entry], (task(), (), real))), hits, entry)
        nested = """bpy.ops.angelo.sky(request=json.dumps({"place": {"latitude": -1.29, "longitude": 36.82},
                    "date": "2026-03-03", "time": "7:15"}))"""
        self.assertEqual(len(self.leaks([nested], place)), 1)
        self.assertEqual(self.leaks([nested.replace("2026-03-03", "2026-03-04")], place), [])

    def test_a_prompts_words_and_a_steer_fail_short_ones_whole(self):
        long = task(prompt="Add a rim light from camera left on the statue.")
        self.assertEqual(len(self.leaks(["A rim light from camera left on the statue please"], long)), 1)
        short = task(prompt="Make it a foggy, overcast morning.")
        self.assertEqual(len(self.leaks(["Example: make it a foggy overcast morning"], short)), 1)
        self.assertEqual(self.leaks(["A foggy, overcast look"], short), [])
        japanese = task(prompt="本棚を作ってください")   # No spaces: each character is a word.
        self.assertEqual(len(self.leaks(["例: 本棚を作ってください。"], japanese)), 1)
        self.assertEqual(self.leaks(["本棚"], japanese), [])
        self.assertEqual(scan.words("Café, l'été"), ["café", "l'été"])
        steer = task(steer={"text": "Change of plan: make the left box twice as tall"})
        self.assertEqual(len(self.leaks(["change of plan make the left box twice as tall"], steer)), 1)

    def test_a_scene_object_quoted_fails(self):
        self.assertEqual(len(self.leaks(["subjects=json.dumps(['Statue'])"], objects=["Statue"])), 1)
        self.assertEqual(self.leaks(["the statue on the plinth"], objects=["Statue"]), [])

    def test_a_graded_dict_answer_is_never_read(self):
        """Question tasks grade with ``answer={"form", "truth"}``: never read as literals. A tuple answer is."""
        question = task(answer={"form": "count", "truth": {"count": 1}})
        self.assertEqual(self.leaks(["form and truth, transform"], question), [])
        empty = {"answers": {}, "nones": {}, "params": {}}
        self.assertEqual(scan.unchecked({("set", "q"): question}, empty), [("set", "q")])
        listed = task(answer=["Desk", "1.6 m"])
        self.assertEqual(scan.unchecked({("set", "d"): listed}, empty), [])
        self.assertEqual(len(self.leaks(["A Desk 1.6 m wide"], listed)), 1)


class SourceTests(unittest.TestCase):
    def test_docstrings_never_count_but_a_registered_classs_does(self):
        source = ('"""Module."""\nX = "a message"\nclass A:\n    """Hidden."""\nclass OP(Operator):\n'
                  '    """Shown as its tooltip."""\n    bl_idname = "x.y"\n'
                  'class Q(Operator):\n    """Not shown."""\n    bl_idname = "x.q"\n    bl_description = "Shown"\n')
        found = scan.literals(source)
        self.assertIn("Shown as its tooltip.", found)
        self.assertNotIn("Hidden.", found)
        self.assertNotIn("Not shown.", found)
        self.assertNotIn("Module.", found)

    def test_joined_pieces_are_one_entry(self):
        found = scan.literals('city = "x"\nT = "Lisbon at " + "17:40"\nF = f"Lisbon on {day} at 17:40"\n')
        self.assertIn("Lisbon at 17:40", found)
        self.assertIn("Lisbon on   at 17:40", found)

    def test_cxx_literals_join_as_the_compiler_does(self):
        source = '// "comment"\nmsg = "Refused: " "the script " /* x */ "wrote outside";\nother("b\\"c");\n'
        self.assertEqual(scan.cxx_literals(source), ["Refused: the script wrote outside", 'b"c'])

    def test_data_files_split_into_their_own_entries(self):
        entries = scan.data_entries('{"a": {"title": "Lisbon", "body": "at 17:40"}, "b": ["June 21"]}', ".json")
        # Never the whole file as one entry; an object's strings both as written and quoted as code quotes a name
        # (reviews of 963b06e355a and bae34bd9e6a), so a quoted-name answer and a plain-text answer both match.
        self.assertEqual(entries, ['Lisbon\nat 17:40\n"Lisbon"\n"at 17:40"', "June 21"])
        self.assertEqual(scan.data_entries("One para.\n\nTwo para.\n", ".md"), ["One para.", "Two para.\n"])

    def test_dates_and_times_as_people_write_them(self):
        self.assertEqual(scan.dates("on 21 June"), {"--06-21"})
        self.assertIn("2026-06-21", scan.dates("June 21st, 2026"))
        self.assertEqual(scan.times("5:40 pm and 17.40 and 9am"), {"17:40", "09:00"})


if __name__ == "__main__":
    unittest.main()
