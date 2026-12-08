# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""An exact revision reads every field of the constraint types it knows (scene_read_fields.CONSTRAINT_TYPE_FIELDS).

A type the table knows is part of an object's exact revision; one it does not know makes the revision inexact, and
no typed program binds the object. IK was unknown, so no typed program could bind an IK rig, Angelo's own IK
controls included (found by the wrapped-ops runner lane, 2026-11-27). Its fields are now listed, and this test reads
Blender's RNA definition (``rna_def_constraint_kinematic`` and the target fields it shares) so a field Blender adds
cannot go unread: every property the definition declares is in the table's IK row.

Expected to fail on release/v2.2.0 4d1412d0760: the table has no IK row.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import scene_read_fields  # noqa: E402

SOURCE = ROOT / "source/blender/makesrna/intern/rna_constraint.cc"


def defined(function):
    """The property names ``function`` defines with ``RNA_def_property(srna, "...")``."""
    text = SOURCE.read_text(encoding="utf-8")
    body = re.search(r"^static void %s\(.*?^}" % re.escape(function), text, re.S | re.M).group(0)
    return set(re.findall(r'RNA_def_property\(srna, "([a-z_]+)"', body))


class IKRevisionFields(unittest.TestCase):
    def test_ik_is_a_known_constraint(self):
        self.assertIn("IK", scene_read_fields.KNOWN_CONSTRAINTS)

    def test_every_field_blender_defines_is_read(self):
        expected = defined("rna_def_constraint_kinematic") | defined("rna_def_constraint_target_common")
        self.assertGreaterEqual(len(expected), 20, expected)
        fields = set(scene_read_fields.CONSTRAINT_COMMON_FIELDS) | set(scene_read_fields.CONSTRAINT_TYPE_FIELDS["IK"])
        self.assertEqual(sorted(expected - fields), [])


if __name__ == "__main__":
    unittest.main()
