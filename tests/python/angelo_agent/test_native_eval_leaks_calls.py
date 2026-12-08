# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The leak scan's reading of operator calls and odd values (``eval_leaks_calls``, ``eval_leaks_values``; split from
test_native_eval_leaks by the 500-line rule): a call stating a keyword its operator lacks, or one twice, answers
nothing; brackets in string literals are the strings'; a number too big for a float never stops the scan.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
import eval_leaks as scan  # noqa: E402
import eval_leaks_values as values  # noqa: E402

GUIDE = "scripts/addons_core/angelo_agent/feature_guide_scene.py"


class CallTests(unittest.TestCase):
    def test_an_operators_keywords_come_from_its_class_and_bases(self):
        """Review of aa1179b1679: a call stating a keyword its operator lacks raises in Blender (``runs``)."""
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "ops.py").write_text(
                "class Base:\n    city: str\n"
                "class A(Base, bpy.types.Operator):\n    bl_idname = 'angelo.a'\n    haze: str\n"
                "class B(Missing):\n    bl_idname = 'angelo.b'\n    x: int\n"
                "class C:\n    bl_idname = 'angelo.c'\n", encoding="utf-8")
            known = scan.operator_keywords(folder)
        self.assertEqual(known, {"a": frozenset({"city", "haze"})})   # B's base unknown, C states none: unknown.
        (_op, arguments), = scan.calls("bpy.ops.angelo.a(city='Oslo', haze='FOG')")
        self.assertTrue(scan.runs("a", arguments, known))
        (_op, arguments), = scan.calls("bpy.ops.angelo.a(city='Oslo', fog=1)")
        self.assertFalse(scan.runs("a", arguments, known))
        (_op, arguments), = scan.calls("bpy.ops.angelo.b(anything=1)")
        self.assertTrue(scan.runs("b", arguments, known))
        # Reviews of ae23e374ffb and 6f6289c471a: a bracket inside a string is the string's, unmatched or in a
        # triple-quoted one, and a graded argument after it is read; a module's mixin is unknown.
        (_op, arguments), = scan.calls("""bpy.ops.angelo.a(city='Oslo ) note=1', haze='FOG')""")
        self.assertTrue(scan.runs("a", arguments, known))
        self.assertEqual((arguments["city"], arguments["haze"]), ("Oslo ) note=1", "FOG"))
        (_op, arguments), = scan.calls('bpy.ops.angelo.a(city="""Oslo )""", haze="FOG")')
        self.assertEqual((arguments["city"], arguments["haze"]), ("Oslo )", "FOG"))
        # Review of 6603257e3b5: a call spread over lines inside a block.
        block = "if ready:\n    bpy.ops.angelo.a(\n        city='Oslo )',\n        haze='FOG',\n    )"
        (_op, arguments), = scan.calls(block)
        self.assertEqual((arguments["city"], arguments["haze"]), ("Oslo )", "FOG"))
        (_op, arguments), = scan.calls("bpy.ops.angelo.a(city='Oslo', **extra)")   # Unpacked from no literal.
        self.assertTrue(scan.runs("a", arguments, known))
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "ops.py").write_text("class D(shared.Fields, bpy.types.Operator):\n"
                                              "    bl_idname = 'angelo.d'\n    x: int\n", encoding="utf-8")
            self.assertEqual(scan.operator_keywords(folder), {})

    @classmethod
    def setUpClass(cls):
        cls.tasks, _unread = scan.every_task()

    def test_no_entry_ever_stops_the_scan(self):
        """Reviews of 6603257e3b5, cb44b13b9b4 and aa38b13a50d: a 310-digit literal, a 4000-digit hex one, a nested
        unpack giving a list of objects, a lone surrogate in quoted code, a null byte; each checked through
        ``leaks`` against every task's declaration (the numeric and parameter ones included), and read as no
        answer."""
        for entry in ("bpy.ops.angelo.sky(clouds='OVERCAST', haze='FOG', visibility=%s)\nx = %s" % ("9" * 310,
                                                                                                    "9" * 310),
                      "bpy.ops.angelo.sky(haze='FOG', **{**{}, 'clouds': [{'cover': 0.9}]})",
                      'primitive_cylinder_add(radius=0.5, depth=2)\nsnippet = "tank.location.x = \\ud800"',
                      "tank.location.y = 3\x00 = 1",
                      "bpy.ops.angelo.sky(clouds=%s)" % ("[" * 200 + "]" * 200),   # Held out: nesting.
                      # Review of aa38b13a50d: a literal Python reads but cannot write back in decimal.
                      "primitive_cylinder_add(radius=0.5, depth=2)\ntank.location.x = 0x" + "f" * 4000,
                      # Held out: the same past the limit as an index and a keyword.
                      "objects[0x%s].location.x = 3" % ("f" * 4000),
                      "bpy.ops.angelo.sky(clouds='OVERCAST', haze='FOG', north=0x%s)" % ("f" * 4000)):
            self.assertEqual(scan.leaks(self.tasks, {GUIDE: [entry]}, []), [], entry[:60])
        self.assertEqual(values.numbers("visibility=%s" % ("9" * 310)), set())
        # Review of c3d5a01ab3e: a call cut where Python's tokenizer would never cut ("\v" in a string); and an
        # index past the digit limit beside a valid coordinate, which is still read.
        self.assertEqual(scan.leaks(self.tasks, {GUIDE: ['bpy.ops.angelo.sky(city="(\x0b"\n) + (1)']}, []), [])
        beside = ("primitive_cylinder_add(radius=0.5, depth=2)\nobjects[0x%s].location.x = 9\n"
                  "tank.location.x = 3" % ("f" * 4000))
        self.assertTrue(any("oneshot-decals-tank" in line for line in scan.leaks(self.tasks, {GUIDE: [beside]}, [])))
        # Review of ac89ea4db73: a JSON request nested past Python's recursion limit when compared, then a known leak
        # in a later entry, which is still reported.
        nested = "bpy.ops.angelo.sky(request='{\"clouds\": %s\"OVERCAST\"%s, \"haze\": \"FOG\"}')" % ("[" * 600,
                                                                                                    "]" * 600)
        known = "primitive_cylinder_add(radius=0.5, depth=2)\ntank.location.x = 3"
        found = scan.leaks(self.tasks, {GUIDE: [nested, known]}, [])
        self.assertTrue(any("oneshot-decals-tank" in line for line in found), found)

    def test_an_unpacked_key_that_is_no_string_raises(self):
        """Review of cb44b13b9b4: Python refuses ``**{..., 1: None}`` before the operator runs."""
        known = scan.operator_keywords(str(scan.ADDON))
        (_op, arguments), = scan.calls("bpy.ops.angelo.sky(**{'clouds': 'OVERCAST', 'haze': 'FOG', 1: None})")
        self.assertFalse(scan.runs("sky", arguments, known))
        (_op, arguments), = scan.calls("bpy.ops.angelo.sky(**{'clouds': 'OVERCAST', 'haze': 'FOG'})")
        self.assertTrue(scan.runs("sky", arguments, known))

if __name__ == "__main__":
    unittest.main()
