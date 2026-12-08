# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""No Python-declared property has a name RNA reserves, read from the source without Blender.

RNA refuses a property named like a Python keyword or like a mapping's own accessors (``keys``, ``values``, ``items``,
``get``; ``RNA_validate_identifier`` in ``rna_define.cc``). A release build registers such a property silently, so
only an assertion build or test_blender_reserved_property_names (a real Blender, after the add-on is enabled) sees it.
This host check reads every class-level ``name: SomeProperty(...)`` annotation under ``scripts/`` (operators,
property groups, preferences of every add-on and startup module), so the class is caught before any build: the
``angelo.anim_layer`` operator's ``keys`` (2.3.0, found by the native suite) was such a property.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import keyword
import subprocess
import unittest
from pathlib import Path

import own_checkout

ROOT = Path(__file__).resolve().parents[3]
# As rna_define.cc and test_blender_reserved_property_names: every Python keyword except the three constants, and a
# mapping's accessor names.
RESERVED = (set(keyword.kwlist) - {"False", "None", "True"}) | {"keys", "values", "items", "get"}


def _scripts():
    try:
        done = own_checkout.git(ROOT, "ls-files", "scripts", capture_output=True, text=True, check=True)
    except (OSError, subprocess.CalledProcessError):   # A source tree without git (an unpacked archive).
        done = None
    if done is not None:
        return [ROOT / name for name in done.stdout.split() if name.endswith(".py")]
    return sorted((ROOT / "scripts").rglob("*.py"))


def _property_call(annotation):
    """Whether an annotation is a ``bpy.props`` call (``StringProperty(...)``, ``bpy.props.IntProperty(...)``)."""
    if not isinstance(annotation, ast.Call):
        return False
    func = annotation.func
    name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
    return name.endswith("Property")


def reserved_in(source, label):
    """``label:line Class.name`` for every class-level property annotation in ``source`` whose name RNA reserves."""
    found = []
    for cls in (node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.ClassDef)):
        for item in cls.body:
            if (isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name)
                    and item.target.id in RESERVED and _property_call(item.annotation)):
                found.append("%s:%d %s.%s" % (label, item.lineno, cls.name, item.target.id))
    return found


def reserved_properties(paths):
    found, scanned = [], 0
    for path in paths:
        try:
            found += reserved_in(path.read_bytes(), path.relative_to(ROOT).as_posix())
        except (SyntaxError, ValueError, OSError):
            continue   # Not Python this interpreter reads (a template); other suites own its syntax.
        scanned += 1
    return found, scanned


class ReservedPropertyNames(unittest.TestCase):
    def test_no_declared_property_has_a_reserved_name(self):
        found, scanned = reserved_properties(_scripts())
        self.assertGreater(scanned, 100, "a reading that saw (almost) nothing proves nothing")
        self.assertEqual(found, [], "RNA reserves these names (rna_define.cc RNA_validate_identifier): rename the "
                                    "property and map it back where its name is a parameter")

    def test_the_check_sees_a_reserved_name(self):
        source = ("import bpy\nfrom bpy.props import StringProperty\nclass T(bpy.types.Operator):\n"
                  "    keys: StringProperty()\n    items: bpy.props.EnumProperty(items=())\n"
                  "    keys_json: StringProperty()\n    count: int = 0\n")
        found = reserved_in(source, "probe.py")
        self.assertEqual(found, ["probe.py:4 T.keys", "probe.py:5 T.items"])


if __name__ == "__main__":
    unittest.main()
