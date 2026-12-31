# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for v4.1.0 3D Pose Gallery (84 Starter Poses + Duo), Ref Pack & Photo-to-Pose."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts" / "addons_core" / "angelo_agent"

try:
    import numpy as np
    HAS_NUMPY = True
except ImportError:
    HAS_NUMPY = False


class PoseGalleryNoNumpyTests(unittest.TestCase):
    """Data, specs, and card models must stay strictly NO_NUMPY_OK (zero bpy/numpy imports)."""

    def test_no_numpy_or_bpy_imports_in_pure_modules(self):
        pure_files = (
            ADDON / "studios" / "pose_library" / "pose_bank_data.py",
            ADDON / "studios" / "pose_library" / "pose_bank_data_more.py",
            ADDON / "studios" / "pose_library" / "catalog_aliases.py",
            ADDON / "ref_sandbox_spec.py",
            ADDON / "ref_sandbox_card.py",
            ADDON / "photo_drop_choices.py",
        )
        for path in pure_files:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top = alias.name.split(".")[0]
                        self.assertNotIn(top, ("bpy", "numpy", "bmesh", "mathutils"), f"{path.name} imports {top}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    top = node.module.split(".")[0]
                    self.assertNotIn(top, ("bpy", "numpy", "bmesh", "mathutils"), f"{path.name} imports {top}")


class PoseBankCatalogTests(unittest.TestCase):
    """Verify 84-pose catalog integrity, search, category counts, and random seeding."""

    def test_catalog_counts_and_structure(self):
        from angelo_agent.studios.pose_library import pose_bank_data as pbd

        self.assertEqual(len(pbd.STARTER_POSE_BANK), 84)
        counts = pbd.category_counts()
        self.assertEqual(sum(counts.values()), 84)
        self.assertEqual(counts["DUO"], 12)
        self.assertEqual(len(counts), 10)
        for pid, entry in pbd.STARTER_POSE_BANK.items():
            self.assertTrue(pid)
            self.assertTrue(entry["title"])
            self.assertTrue(entry["prompt"])
            self.assertIn(entry["category"], pbd.POSE_BANK_CATEGORIES)
            if entry["category"] == "DUO":
                self.assertTrue(entry.get("is_duo"))
                self.assertIn("actor_a", entry)
                self.assertIn("actor_b", entry)
                self.assertIn("partner_offset", entry)
            else:
                self.assertFalse(entry.get("is_duo"))

    def test_search_and_random_filtering(self):
        from angelo_agent.studios.pose_library import pose_bank_data as pbd

        duo_only = pbd.search_starter_poses(duo_only=True, limit=50)
        self.assertEqual(len(duo_only), 12)
        self.assertTrue(all(item["is_duo"] for item in duo_only))

        fashion = pbd.search_starter_poses(category="FASHION", limit=50)
        self.assertEqual(len(fashion), 10)
        self.assertTrue(all(item["category"] == "FASHION" for item in fashion))

        q_hits = pbd.search_starter_poses(query="arabesque", limit=10)
        self.assertTrue(any(item["pose_id"] == "ballet_arabesque" for item in q_hits))

        r1 = pbd.search_starter_poses(random_seed=42, limit=5)
        r2 = pbd.search_starter_poses(random_seed=42, limit=5)
        self.assertEqual([x["pose_id"] for x in r1], [x["pose_id"] for x in r2])


@unittest.skipUnless(HAS_NUMPY, "NumPy required for biomechanical pose math verification")
class PoseBankBiomechanicsTests(unittest.TestCase):
    """Audit all 84 starter poses for 0 collisions, balance, mirror symmetry, and sub-mm Duo clasps."""

    def test_all_84_poses_audit_clean(self):
        from angelo_agent.studios.pose_library.pose_bank_math import audit_all_starter_poses

        audit = audit_all_starter_poses()
        self.assertEqual(audit["total"], 84)
        self.assertEqual(audit["collision_poses"], [], f"Self/Duo collisions: {audit['collision_poses']}")
        self.assertEqual(audit["duo_collision_poses"], [], f"Duo 14x14 cross-collisions: {audit['duo_collision_poses']}")
        self.assertEqual(audit["unbalanced_standing"], [], f"Unbalanced standing: {audit['unbalanced_standing']}")

    def test_duo_hand_clasps_sub_2mm(self):
        from angelo_agent.studios.pose_library import pose_bank_data as pbd
        from angelo_agent.studios.pose_library.pose_bank_math import (
            ROLE_INDEX,
            _rz,
            solve_starter_pose,
        )

        clasp_checked = 0
        for pid, entry in pbd.STARTER_POSE_BANK.items():
            link = entry.get("shared_hand_link")
            if not entry.get("is_duo") or not link:
                continue
            solved = solve_starter_pose(pid)
            off = np.asarray(solved["partner_offset"], dtype=np.float64)
            rb = _rz(solved["partner_yaw_deg"])
            a_hand, b_hand = link
            ra = "LeftHand" if a_hand == "hand_l" else "RightHand"
            rb_role = "LeftHand" if b_hand == "hand_l" else "RightHand"
            pa = solved["actor_a"]["positions"][ROLE_INDEX[ra]]
            pb = off + rb @ solved["actor_b"]["positions"][ROLE_INDEX[rb_role]]
            err_mm = float(np.linalg.norm(pa - pb) * 1000.0)
            self.assertLessEqual(err_mm, 2.0, f"{pid} hand clasp gap {err_mm:.2f} mm > 2.0 mm")
            clasp_checked += 1
        self.assertGreaterEqual(clasp_checked, 6)

    def test_mirror_symmetry_flips_lateral_asymmetry(self):
        from angelo_agent.studios.pose_library.pose_bank_math import ROLE_INDEX, solve_starter_pose

        a = solve_starter_pose("editorial_s_curve", mirror=False)
        m = solve_starter_pose("editorial_s_curve", mirror=True)
        lh_a = a["positions"][ROLE_INDEX["LeftHand"]]
        rh_m = m["positions"][ROLE_INDEX["RightHand"]]
        self.assertAlmostEqual(float(lh_a[0]), -float(rh_m[0]), places=2)
        self.assertAlmostEqual(float(lh_a[2]), float(rh_m[2]), places=2)


class SchemasDiscoveryAndUiTests(unittest.TestCase):
    """Verify schemas, read-only ops, flow template, Photo Drop, UI cards, and discovery parity."""

    def test_pose_and_mocap_schemas_and_readonly_ops(self):
        from angelo_agent import action_v400_registry as v4r
        from angelo_agent import agent_catalog_examples as ex
        from angelo_agent.studios.mocap_studio import spec as mocap_spec
        from angelo_agent.studios.pose_library import spec as pose_spec

        for op in ("SEARCH_BANK", "APPLY_BANK", "INSPECT_POSE", "SET_LIMITS"):
            self.assertIn(op, pose_spec.POSE_LIB_OPS)
        self.assertTrue(v4r.v400_read_only_target({"kind": "pose_library_ops", "parameters": {"operation": "SEARCH_BANK"}}))
        self.assertTrue(v4r.v400_read_only_target({"kind": "pose_library_ops", "parameters": {"operation": "INSPECT_POSE"}}))
        self.assertFalse(v4r.v400_read_only_target({"kind": "pose_library_ops", "parameters": {"operation": "APPLY_BANK"}}))
        self.assertFalse(v4r.v400_read_only_target({"kind": "pose_library_ops", "parameters": {"operation": "SET_LIMITS"}}))
        self.assertIn("SEARCH_BANK", ex.READ_ONLY_OP_VALUES["pose_library_ops"][1])
        self.assertIn("INSPECT_POSE", ex.READ_ONLY_OP_VALUES["pose_library_ops"][1])

        self.assertIn("PHOTO_TO_POSE", mocap_spec.MOCAP_STUDIO_OPS)
        self.assertIn("PHOTO_TO_POSE", mocap_spec.MOCAP_OP_HELP)
        self.assertFalse(v4r.v400_read_only_target({"kind": "mocap_studio_ops", "parameters": {"operation": "PHOTO_TO_POSE"}}))

    def test_ref_sandbox_spec_preserves_legacy_preset_counts_and_adds_poses_depth(self):
        from angelo_agent import ref_sandbox_presets as rsp
        from angelo_agent import ref_sandbox_spec as rss

        self.assertEqual(len(rsp.HAND_POSE_PRESETS), 16)
        self.assertEqual(len(rsp.BODY_POSE_PRESETS), 11)
        self.assertIn("POSES", rss.SUBJECTS)
        self.assertIn("DEPTH", rss.SHADING_MODES)
        self.assertIn("THREE_QUARTER", rss.CAMERA_VIEWS)
        self.assertIn("SIDE", rss.CAMERA_VIEWS)
        self.assertIn("PASS_PACK", rss.EXPORT_PACK_MODES)
        self.assertIn("MULTI_ANGLE_PACK", rss.EXPORT_PACK_MODES)

    def test_pose_my_character_flow_template(self):
        from angelo_agent import flow_templates

        tmpl = flow_templates.TEMPLATES.get("pose_my_character")
        self.assertIsNotNone(tmpl)
        ids = {n["id"] for n in tmpl["flow"]["nodes"]}
        self.assertIn("Camera", ids)
        self.assertIn("Character image", ids)
        self.assertIn("AI render", ids)
        self.assertTrue(any(l["to"] == "AI render" for l in tmpl["flow"]["links"]))

    def test_photo_drop_pose_rig_row_conditional(self):
        from angelo_agent import photo_drop_choices as pdc

        base_facts = pdc.Facts(name="pose.png", model_photo=True, target="Cube", pose_target="")
        base_actions = [r.action for r in pdc.rows(base_facts)]
        self.assertNotIn(pdc.POSE_RIG, base_actions)

        rig_facts = pdc.Facts(name="pose.png", model_photo=True, target="HeroMesh", pose_target="HeroRig")
        rig_rows = pdc.rows(rig_facts)
        pose_row = next((r for r in rig_rows if r.action == pdc.POSE_RIG), None)
        self.assertIsNotNone(pose_row)
        self.assertTrue(pose_row.enabled)

    def test_discovery_guides_aliases_and_manifest(self):
        from angelo_agent import (
            agent_catalog_data_v410 as cat410,
            agent_discovery_guides_v410 as dg410,
            feature_guide_v410 as fg410,
        )
        from angelo_agent.studios import manifest

        guide_ids = {g.id for g in fg410.V410_GUIDES}
        self.assertIn("pose_gallery_3d", guide_ids)
        for kw in ("pose_gallery", "duo_pose", "depth_pass", "photo_to_pose", "姿势库", "ポーズ集"):
            self.assertIn(kw, dg410.V410_FEATURE_SYNONYMS)
            self.assertIn("pose_gallery_3d", dg410.V410_FEATURE_SYNONYMS[kw])
            self.assertIn(kw, cat410.V410_ACTION_ALIASES)
        self.assertIn("pose_gallery_3d", manifest.V400_STUDIO_IDS)


if __name__ == "__main__":
    unittest.main()
