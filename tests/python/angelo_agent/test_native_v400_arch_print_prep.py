# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.0.0 Milestone 6: Arch/Interior Suite, IFC Round-Trip & Maker 3D Print Prep."""

import suite_isolation  # noqa: F401

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    action_v300_registry as v300,
    action_v400_registry as v400,
    arch_cad_card as ac_card,
    arch_ifc_ops as ifc_ops,
)
from angelo_agent.action_catalog import validate_operation  # noqa: E402

SCENE = "scn:" + "a" * 32 + ":0"


class _FakeHost:
    def __init__(self):
        self.redraws = 0
        self.closed = None

    def redraw(self):
        self.redraws += 1

    def close(self, reason):
        self.closed = reason


class Milestone6HostTests(unittest.TestCase):
    def test_milestone6_schemas_and_validation(self):
        for kind in ("arch_interior_suite", "print_prep_ops"):
            self.assertIn(kind, v400.V400_SCHEMAS)
            self.assertIn(kind, v300.V300_SCHEMAS)
            self.assertIn(kind, v300.V300_SCENE_KINDS)
            self.assertIsNotNone(v300.v300_work_counts(kind, {}, (10, 10, 10)))

        op_i = validate_operation({
            "kind": "arch_interior_suite", "target": SCENE,
            "parameters": {"operation": "FLOOR_GENERATOR", "floor_pattern": "HERRINGBONE", "room_width_m": 5.0},
        })
        self.assertEqual(op_i["parameters"]["floor_pattern"], "HERRINGBONE")

        op_p = validate_operation({
            "kind": "print_prep_ops", "target": SCENE,
            "parameters": {"operation": "KEYED_CUT_SPLIT", "key_type": "DOVETAIL", "clearance_mm": 0.25},
        })
        self.assertEqual(op_p["parameters"]["key_type"], "DOVETAIL")

    def test_ifc_step_parser_preserves_global_id_and_opening_host_links(self):
        sample_ifc = """ISO-10303-21;
HEADER;
FILE_SCHEMA(('IFC4X3_ADD2'));
ENDSEC;
DATA;
#1=IFCCARTESIANPOINT((0.,0.,0.));
#2=IFCDIRECTION((0.,0.,1.));
#3=IFCDIRECTION((1.,0.,0.));
#4=IFCAXIS2PLACEMENT3D(#1,#2,#3);
#5=IFCLOCALPLACEMENT($,#4);
#10=IFCWALL('2O2Fr$t4X7Zf8NOew3FNr2',$,'LivingWall_01',$,$,#5,$,$,$);
#11=IFCOPENINGELEMENT('3A9Km$p8W2Yx5QRst1ABc9',$,'DoorOpening_01',$,$,#5,$,$,.OPENING.);
#12=IFCDOOR('1X7Vb$n3Q9Lm4JKop8DEf5',$,'EntryDoor_01',$,$,#5,$,$,2.1,0.9,$,$,$);
#13=IFCRELVOIDSELEMENT('0V1Ab$c2D3Ef4Gh5Ij6Kl7',$,$,$,#10,#11);
#14=IFCRELFILLSELEMENT('0F1Ab$c2D3Ef4Gh5Ij6Kl8',$,$,$,#11,#12);
ENDSEC;
END-ISO-10303-21;
"""
        parsed = ifc_ops.parse_ifc_step(sample_ifc)
        by_name = {e["name"]: e for e in parsed["elements"]}
        self.assertEqual(by_name["LivingWall_01"]["global_id"], "2O2Fr$t4X7Zf8NOew3FNr2")
        self.assertEqual(by_name["EntryDoor_01"]["global_id"], "1X7Vb$n3Q9Lm4JKop8DEf5")
        self.assertEqual(by_name["EntryDoor_01"]["host_wall_name"], "LivingWall_01")
        self.assertEqual(by_name["EntryDoor_01"]["opening_global_id"], "3A9Km$p8W2Yx5QRst1ABc9")

    def test_arch_cad_card_hosts_interior_and_print_prep_tabs(self):
        calls = []

        class _Src:
            def snapshot(self):
                return ac_card.Snapshot(mesh_name="PrintFigurine", selected_meshes=1)

            def apply(self, action, params, host):
                calls.append((action, params.get("floor_pattern"), params.get("print_key_type")))
                return (True, "done", "OK", "")

        card = ac_card.ArchCadCard(_Src())
        host = _FakeHost()
        card.act("tab", "INTERIOR", host)
        card.act("floor_pattern", "CHEVRON", host)
        card.act("floor_gen", None, host)
        card.act("ffe_schedule", None, host)
        card.act("tab", "PRINT_PREP", host)
        card.act("print_key_type", "DOVETAIL", host)
        card.act("print_split", None, host)
        card.act("print_3mf", None, host)
        self.assertEqual([c[0] for c in calls], ["floor_gen", "ffe_schedule", "print_split", "print_3mf"])
        self.assertEqual(calls[0][1], "CHEVRON")
        self.assertEqual(calls[2][2], "DOVETAIL")


if __name__ == "__main__":
    unittest.main()
