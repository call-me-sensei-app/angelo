# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.0.0 Strand Hair Dynamics & Deforming-Mesh Collision (NO_NUMPY_OK)."""

import suite_isolation  # noqa: F401

import ast
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts" / "addons_core" / "angelo_agent"
ADDON_PARENT = ROOT / "scripts" / "addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

from angelo_agent import (  # noqa: E402
    action_catalog,
    action_v400_registry as v400,
    agent_catalog_examples as cat_ex,
    agent_catalog_ux as cat_ux,
    v27_char_card as char_card,
)
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from angelo_agent.studios import V400_STUDIO_EXTENSIONS  # noqa: E402
from angelo_agent.studios.hair_dynamics import (  # noqa: E402
    card_section as hd_sec,
    math as hd_math,
    spec as hd_spec,
)
from angelo_agent.studios.sim_cache.store import SimCacheStore  # noqa: E402
from angelo_agent.ui_shell.registry import default_registry  # noqa: E402


class _FakeHost:
    def __init__(self):
        self.redraws = 0

    def redraw(self):
        self.redraws += 1

    def close(self, _reason):
        pass


class _FakeCharSource:
    def __init__(self, snap=None):
        self.snap = snap or char_card.Snapshot(
            mesh_name="Head",
            groom_name="BlondeHair",
            groom_guides=160,
            hair_dyn_configured=True,
            hair_dyn_surface="Head",
            hair_dyn_colliders=1,
            hair_dyn_substeps=14,
            hair_dyn_baked_frames=0,
            hair_dyn_stale=False,
            hair_dyn_has_extra_sel=True,
        )
        self.calls = []

    def snapshot(self):
        return self.snap

    def apply(self, action, creature_type, _host, params=None):
        self.calls.append((action, creature_type, dict(params or {})))
        return (True, "success", f"OK {action}", "")


class TestHairDynamicsHygieneAndI18n(unittest.TestCase):
    def test_no_numpy_and_no_blender_in_pure_modules(self):
        hd_dir = ADDON / "studios" / "hair_dynamics"
        for fname in ("spec.py", "math.py", "card_section.py"):
            src = (hd_dir / fname).read_text(encoding="utf-8")
            tree = ast.parse(src, filename=fname)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotIn(alias.name.split(".")[0], {"bpy", "bmesh", "mathutils", "numpy"})
                elif isinstance(node, ast.ImportFrom):
                    mod = (node.module or "").split(".")[0]
                    self.assertNotIn(mod, {"bpy", "bmesh", "mathutils", "numpy"})
                    self.assertNotIn("*", [a.name for a in node.names])

    def test_spdx_headers_no_star_imports_and_500_line_cap(self):
        hd_dir = ADDON / "studios" / "hair_dynamics"
        paths = list(sorted(hd_dir.glob("*.py"))) + [
            ADDON / "v27_char_card.py",
            ADDON / "v27_char_ui.py",
            ADDON / "action_budget.py",
            ADDON / "scene_catalog_graphs.py",
            ADDON / "v300_ext_commit_hooks.py",
        ]
        for p in paths:
            txt = p.read_text(encoding="utf-8")
            lines = txt.splitlines()
            with self.subTest(file=p.relative_to(ADDON).as_posix()):
                self.assertIn("SPDX-License-Identifier:", txt[:200])
                self.assertLessEqual(len(lines), 500, f"{p.name} has {len(lines)} lines (> 500)")
                for node in ast.walk(ast.parse(txt, filename=p.name)):
                    if isinstance(node, ast.ImportFrom):
                        self.assertNotIn("*", [a.name for a in node.names])

    def test_i18n_scanner_and_operator_descriptions(self):
        i18n_root = ROOT / "scripts/angelo"
        if str(i18n_root) not in sys.path:
            sys.path.insert(0, str(i18n_root))
        from i18n import scan as i18n_scan  # noqa: E402

        hd_dir = ADDON / "studios" / "hair_dynamics"
        for fname in ("card_section.py", "card_bridge.py", "ui.py"):
            txt = (hd_dir / fname).read_text(encoding="utf-8")
            findings, marked = i18n_scan.scan(txt, f"studios/hair_dynamics/{fname}", net=True)
            self.assertEqual(findings, [], f"Untranslated UI literals in {fname}: {findings}")
            self.assertTrue(len(marked) > 0, f"Expected marked UI strings in {fname}")
        ui_txt = (hd_dir / "ui.py").read_text(encoding="utf-8")
        self.assertEqual(ui_txt.count("bl_description = "), 5)


class TestHairDynamicsMathAndPresets(unittest.TestCase):
    def test_required_substeps_anti_tunneling(self):
        self.assertEqual(hd_math.required_substeps(0.0, 0.01, fps=24.0), 8)
        self.assertEqual(hd_math.required_substeps(0.2, 0.05, fps=24.0), 8)
        # Fast thin finger (1.5 m/s, 8 mm radius @ 24 fps): v / (fps * 0.5 * r) = 1.5 / 0.096 = 15.625 -> 16
        self.assertEqual(hd_math.required_substeps(1.5, 0.008, fps=24.0), 16)
        self.assertEqual(hd_math.required_substeps(50.0, 0.005, fps=24.0), 64)

    def test_feel_presets_monotonicity_and_quality_override(self):
        bends = [hd_spec.FEEL_PRESET_PARAMS[k]["bendiness"] for k in ("SILK", "NATURAL", "COARSE", "STYLED")]
        damps = [hd_spec.FEEL_PRESET_PARAMS[k]["linear_damping"] for k in ("SILK", "NATURAL", "COARSE", "STYLED")]
        self.assertEqual(bends, sorted(bends, reverse=True))
        self.assertEqual(damps, sorted(damps))

        cfg = hd_math.resolve_preset_params("NATURAL", "GOOD", overrides={}, required_sub=24)
        self.assertEqual(cfg["substeps"], 24)
        self.assertTrue(cfg["substeps_auto"])
        self.assertTrue(cfg["edge_contacts"])

        cfg_exp = hd_math.resolve_preset_params("SILK", "DRAFT", overrides={"substeps": 10}, required_sub=24)
        self.assertEqual(cfg_exp["substeps"], 10)
        self.assertFalse(cfg_exp["substeps_auto"])

    def test_uv_overlap_detection_positive_and_negative(self):
        clean = [
            ((0.0, 0.0), (0.45, 0.0), (0.45, 0.45)),
            ((0.0, 0.0), (0.45, 0.45), (0.0, 0.45)),
            ((0.55, 0.0), (1.0, 0.0), (1.0, 0.45)),
            ((0.55, 0.0), (1.0, 0.45), (0.55, 0.45)),
        ]
        samples_clean = [(0.2, 0.1), (0.1, 0.3), (0.8, 0.1), (0.65, 0.3)]
        has_ov, ov_cnt, checked = hd_math.detect_uv_overlap(clean, samples_clean)
        self.assertFalse(has_ov)
        self.assertEqual(ov_cnt, 0)
        self.assertEqual(checked, 4)

        mirrored = [
            ((0.1, 0.1), (0.6, 0.1), (0.6, 0.6)),
            ((0.15, 0.15), (0.55, 0.15), (0.55, 0.55)),
        ]
        samples_ov = [(0.35, 0.25), (0.45, 0.30)]
        has_ov2, ov_cnt2, _ = hd_math.detect_uv_overlap(mirrored, samples_ov)
        self.assertTrue(has_ov2)
        self.assertEqual(ov_cnt2, 2)

    def test_mesh_closure_predicate(self):
        self.assertTrue(hd_math.is_hair_collider_closed(0, 0))
        self.assertFalse(hd_math.is_hair_collider_closed(4, 0))
        self.assertFalse(hd_math.is_hair_collider_closed(0, 2))

    def test_cache_hash_determinism_and_sensitivity(self):
        h1 = hd_math.compute_hair_cache_hash({"a": 1, "b": [2.0, 3.0]})
        h2 = hd_math.compute_hair_cache_hash({"b": [2.0, 3.0], "a": 1})
        h3 = hd_math.compute_hair_cache_hash({"a": 1, "b": [2.0, 3.1]})
        self.assertEqual(h1, h2)
        self.assertNotEqual(h1, h3)


class TestSimCacheBlobAndRefusalFix(unittest.TestCase):
    def test_sim_cache_store_verifies_nested_blob_and_json_files(self):
        with tempfile.TemporaryDirectory(prefix="angelo_hd_cache_") as td:
            store = SimCacheStore(td)
            bdir = store.domain_dir("HAIR", "HeroHair")
            sub = bdir / "blobs"
            sub.mkdir(parents=True)
            f_blob = sub / "frame_0001.blob"
            f_meta = bdir / "meta_0001.json"
            f_blob.write_bytes(b"BLENDER_SIM_BLOB_V1")
            f_meta.write_text('{"frame":1}', encoding="utf-8")

            manifest = store.write_manifest(
                "HAIR", "HeroHair",
                params={"preset": "NATURAL", "substeps": 14},
                frame_files=[f_blob, f_meta],
                frame_start=1,
                fps=24.0,
                backend="BLENDER_XPBD",
                params_hash="deadbeef12345678",
            )
            self.assertEqual(manifest["params_hash"], "deadbeef12345678")
            self.assertIn("blobs/frame_0001.blob", manifest["files"])
            self.assertIn("meta_0001.json", manifest["files"])

            insp = store.inspect("HAIR")
            self.assertEqual(len(insp["entries"]), 1)
            ent = insp["entries"][0]
            self.assertEqual(ent["missing_files"], 0)
            self.assertEqual(ent["file_count"], 2)
            self.assertFalse(ent["stale"])

            # Removing a nested .blob file flags missing_files and stale!
            f_blob.unlink()
            insp_missing = store.inspect("HAIR")
            self.assertEqual(insp_missing["entries"][0]["missing_files"], 1)
            self.assertTrue(insp_missing["entries"][0]["stale"])


class TestHairDynamicsCatalogStagingAndCard(unittest.TestCase):
    def test_action_catalog_schema_readonly_and_search(self):
        self.assertIn("hair_dynamics_sim", action_catalog.ACTION_SCHEMAS)
        self.assertIn("hair_dynamics_sim", v400.V400_SCHEMAS)
        self.assertIn("hair_dynamics_sim", cat_ex._MINIMAL_PARAM_OVERRIDES)
        self.assertEqual(cat_ex.READ_ONLY_OP_VALUES.get("hair_dynamics_sim"), ("operation", frozenset({"INSPECT"})))

        op_insp = {"kind": "hair_dynamics_sim", "target": None, "parameters": {"operation": "INSPECT", "groom_object": "Hair"}}
        op_setup = {"kind": "hair_dynamics_sim", "target": None, "parameters": {"operation": "SETUP", "groom_object": "Hair", "surface_object": "Head", "collider_objects": ["HandRig"]}}
        self.assertTrue(v400.v400_read_only_target(op_insp))
        self.assertFalse(v400.v400_read_only_target(op_setup))
        self.assertTrue(cat_ex.is_read_only_program({"operations": [op_insp]}))
        self.assertFalse(cat_ex.is_read_only_program({"operations": [op_setup]}))
        self.assertEqual(v400.v400_references(op_setup), ["Hair", "Head", "HandRig"])
        self.assertEqual(v400.v400_written_extra(op_setup), ["Hair", "Head"])

        # Canonicalization rejects invalid payloads
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({"kind": "hair_dynamics_sim", "target": None, "parameters": {"operation": "ADD_COLLIDER", "groom_object": "Hair"}})
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({"kind": "hair_dynamics_sim", "target": None, "parameters": {"operation": "SETUP", "groom_object": "Hair", "frame_start": 50, "frame_end": 10}})
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({"kind": "hair_dynamics_sim", "target": None, "parameters": {"operation": "SETUP", "groom_object": "Hair", "unknown_flag": True}})

        res = cat_ux.search_action_catalog(query="hand hair collision", limit=6)
        found_kinds = [m["kind"] for m in res["matches"]]
        self.assertIn("hair_dynamics_sim", found_kinds)

    def test_staged_validator_rules_mesh_refusal_and_linked_collider_allowance(self):
        fake_poly_mesh = SimpleNamespace(name="StylizedMeshHair", type="MESH", particle_systems=[], library=None, data=SimpleNamespace(library=None))
        fake_curves = SimpleNamespace(name="RealGroom", type="CURVES", library=None, data=SimpleNamespace(library=None))
        fake_linked_col = SimpleNamespace(name="LinkedHand", type="ARMATURE", library=object(), data=SimpleNamespace(library=object()))
        fake_head = SimpleNamespace(name="Head", type="MESH", library=None, data=SimpleNamespace(library=None))
        pool = {o.name: o for o in (fake_poly_mesh, fake_curves, fake_linked_col, fake_head)}

        def _resolve(_ctx, ref, label, *, expected_type=None, require_editable=True):
            o = pool.get(ref)
            if o is None:
                raise RefusalError(f"missing {ref}", code="STALE_DEPENDENCY")
            if expected_type and o.type != expected_type:
                raise RefusalError("bad type", code="VALIDATION")
            if require_editable and o.library is not None:
                raise RefusalError(f"{label} is linked", code="READ_ONLY")
            return o

        # Polygon MESH without HAIR particle system refused with hair_physics_rig guidance
        with self.assertRaises(RefusalError) as cm:
            hd_spec.validate_staged_hair_dynamics(None, {"groom_object": "StylizedMeshHair"}, "SETUP", [], set(), _resolve)
        self.assertEqual(cm.exception.code, "UNSUPPORTED")
        self.assertIn("hair_physics_rig", str(cm.exception))

        # Linked collider IS allowed (local proxies will be created instead of mutating linked data)
        hd_spec.validate_staged_hair_dynamics(
            None,
            {"groom_object": "RealGroom", "surface_object": "Head", "collider_objects": ["LinkedHand"]},
            "SETUP", [], set(), _resolve,
        )

    def test_v27_char_card_hair_sim_tab_and_registry_invariants(self):
        # Zero net-new floating cards & at least 8 v4.0.0 extensions (including hair_dynamics)
        self.assertGreaterEqual(len(V400_STUDIO_EXTENSIONS), 8)
        reg = default_registry()
        v27 = reg.get("v27_char")
        self.assertIsNotNone(v27)
        self.assertIn("hair dynamics", v27.keywords)
        self.assertIn(("houdini", "Vellum Hair"), v27.dcc_aliases)
        self.assertIn("hair_dynamics", {t.id for t in v27.tabs})

        src = _FakeCharSource()
        card = char_card.V27CharCard(src)
        host = _FakeHost()
        # Backward compatible default tab
        self.assertEqual(card.tab, "CHAR")
        self.assertIn("HAIR_DYNAMICS", [k for k, _ in char_card.TABS])

        card.act("tab", "HAIR_DYNAMICS", host)
        self.assertEqual(card.tab, "HAIR_DYNAMICS")
        card.act("hd_preset", "SILK", host)
        card.act("hd_quality", "FINAL", host)
        card.act("hd_collider_role", "HEAD", host)
        self.assertEqual(card.hd_margin_mm, 2.0)
        self.assertFalse(card.hd_edge_contacts)
        card.act("hd_collider_role", "HAND", host)
        self.assertEqual(card.hd_margin_mm, 4.0)
        self.assertTrue(card.hd_edge_contacts)

        for act_name in ("hair_dyn_setup", "hair_dyn_add_collider", "hair_dyn_bake", "hair_dyn_hand_sweep", "hair_dyn_remove"):
            card.act(act_name, None, host)
            self.assertEqual(src.calls[-1][0], act_name)
            self.assertEqual(src.calls[-1][2]["hd_preset"], "SILK")
            self.assertEqual(src.calls[-1][2]["hd_quality"], "FINAL")


if __name__ == "__main__":
    unittest.main()
