# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Angelo v4.0.0 CAD/BIM Remodeling+Sync, Low-LoD SubD Cages & Massive-Scene Stability."""

import suite_isolation  # noqa: F401

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
import unittest.mock

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts/addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

from angelo_agent import (  # noqa: E402
    action_catalog,
    action_signature_card as asc,
    action_v400_registry as v400,
    agent_discovery_guides as guides,
    arch_ifc_ops,
    arch_ifc_parse,
    cad_assembly_parse,
    cad_occt_backend,
    checkpoint_policy,
    fal_3d,
    feature_guide,
    gui_memory_guard,
    light_mixer_engine,
    mesh_profile_math,
    studio_spec,
    system_readiness,
    v330_asset_io_spec,
    v330_mesh_pipeline_spec,
)
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.studios.cad_bim_remodel import spec as cad_spec  # noqa: E402
from angelo_agent.studios.subd_cage import spec as subd_spec  # noqa: E402
from angelo_agent.studios.vram_relink import spec as vram_spec  # noqa: E402


SCN_H = "scn:" + "a" * 32 + ":0"
OBJ_H = "doc:object:mesh1"


class Track1CadBimRemodelHostTests(unittest.TestCase):
    def test_cad_bim_remodel_schema_canonicalization_and_readonly_rules(self):
        self.assertIn("cad_bim_remodel_ops", action_catalog.ACTION_SCHEMAS)
        diag = validate_operation({"kind": "cad_bim_remodel_ops", "target": SCN_H, "parameters": {"operation": "DIAGNOSE"}})
        self.assertEqual(diag["parameters"]["operation"], "DIAGNOSE")
        self.assertTrue(v400.v400_read_only_target(diag))

        # INSPECT_REVISION_DIFF requires source_path or staging_collection
        with self.assertRaises(ValueError):
            validate_operation({"kind": "cad_bim_remodel_ops", "target": SCN_H, "parameters": {"operation": "INSPECT_REVISION_DIFF"}})

        # Default show_overlay=False is strictly read-only; show_overlay=True mutates obj.color so NOT read-only
        diff_ro = validate_operation({
            "kind": "cad_bim_remodel_ops", "target": SCN_H,
            "parameters": {"operation": "INSPECT_REVISION_DIFF", "source_path": "rev2.ifc"},
        })
        self.assertFalse(diff_ro["parameters"]["show_overlay"])
        self.assertTrue(v400.v400_read_only_target(diff_ro))

        diff_ov = validate_operation({
            "kind": "cad_bim_remodel_ops", "target": SCN_H,
            "parameters": {"operation": "INSPECT_REVISION_DIFF", "source_path": "rev2.ifc", "show_overlay": True},
        })
        self.assertFalse(v400.v400_read_only_target(diff_ov))

        sync_op = validate_operation({
            "kind": "cad_bim_remodel_ops", "target": SCN_H,
            "parameters": {"operation": "APPLY_REVISION_SYNC", "source_path": "rev2.ifc", "dry_run": False},
        })
        self.assertFalse(v400.v400_read_only_target(sync_op))

    def test_arch_assembly_import_profile_and_ifc_mep_and_512mib_limit(self):
        self.assertEqual(arch_ifc_ops.MAX_IFC_BYTES, 512 * 1024 * 1024)
        for cls in ("IFCSPACE", "IFCDUCTSEGMENT", "IFCPIPESEGMENT", "IFCCABLECARRIERSEGMENT"):
            self.assertIn(cls, arch_ifc_parse._BIM_ELEMENT_CLASSES)

        arch = validate_operation({
            "kind": "asset_import", "target": None,
            "parameters": {"path": "client/tower.fbx", "profile": "ARCH_ASSEMBLY"},
        })
        self.assertEqual(arch["parameters"]["max_objects"], 8192)
        self.assertEqual(arch["parameters"]["max_vertices"], 10_000_000)

        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "asset_import", "target": None,
                "parameters": {"path": "client/prop.fbx", "profile": "STANDARD", "max_objects": 500},
            })

    def test_dxf_assembly_parser_preserves_layers_and_block_inserts(self):
        dxf = "\n".join([
            "0", "SECTION", "2", "BLOCKS",
            "0", "BLOCK", "2", "WIN_STD", "8", "A-GLAZ",
            "0", "3DFACE", "8", "A-GLAZ",
            "10", "0", "20", "0", "30", "0",
            "11", "1000", "21", "0", "31", "0",
            "12", "1000", "22", "0", "32", "2000",
            "13", "0", "23", "0", "33", "2000",
            "0", "ENDBLK",
            "0", "ENDSEC",
            "0", "SECTION", "2", "ENTITIES",
            "0", "INSERT", "2", "WIN_STD", "8", "A-GLAZ", "10", "1000", "20", "0", "30", "0", "50", "0",
            "0", "INSERT", "2", "WIN_STD", "8", "A-GLAZ", "10", "5000", "20", "0", "30", "0", "50", "90",
            "0", "LINE", "8", "A-WALL", "10", "0", "20", "0", "30", "0", "11", "6000", "21", "0", "31", "0",
            "0", "ENDSEC", "0", "EOF",
        ])
        parts = cad_assembly_parse.parse_dxf_assembly(dxf, scale=0.001)
        self.assertIsNotNone(parts)
        inserts = [p for p in parts if p["block"] == "WIN_STD"]
        self.assertEqual(len(inserts), 2)
        self.assertAlmostEqual(inserts[0]["location"][0], 1.0, places=4)
        self.assertAlmostEqual(inserts[1]["location"][0], 5.0, places=4)
        self.assertAlmostEqual(inserts[1]["rotation_z"], 1.570796, places=3)
        layers = {p["layer"] for p in parts}
        self.assertIn("A-WALL", layers)
        self.assertIn("A-GLAZ", layers)

    def test_cross_platform_occt_backend_library_resolution(self):
        name = cad_occt_backend._native_occt_lib_name()
        self.assertTrue(name.endswith((".dylib", ".so", ".dll")), name)
        cands = list(cad_occt_backend._native_occt_candidates())
        # Candidates must NEVER escape to filesystem root (/lib/occt or C:\lib\occt)
        for c in cands:
            self.assertNotEqual(str(c), f"/lib/occt/{name}")
            self.assertNotEqual(str(c).lower(), f"c:\\lib\\occt\\{name}")
        # Cross-platform OCCT helper build scripts exist for macOS, Linux, and Windows
        for rel in (
            "scripts/angelo/macos/build_occt_helper.sh",
            "scripts/angelo/build_occt_helper_linux.sh",
            "scripts/angelo/build_occt_helper_windows.ps1",
        ):
            self.assertTrue((ROOT / rel).is_file(), f"Missing cross-platform OCCT helper: {rel}")

    def test_dxf_block_base_point_nested_array_and_anonymous_blocks(self):
        dxf = "\n".join([
            "0", "SECTION", "2", "BLOCKS",
            "0", "BLOCK", "2", "*U1", "8", "0", "10", "1000", "20", "0", "30", "0",
            "0", "LINE", "8", "0", "10", "1000", "20", "0", "30", "0", "11", "2000", "21", "0", "31", "0",
            "0", "ENDBLK",
            "0", "BLOCK", "2", "PARENT", "8", "0", "10", "0", "20", "0", "30", "0",
            "0", "INSERT", "2", "*U1", "8", "0", "10", "500", "20", "0", "30", "0", "50", "0",
            "0", "ENDBLK",
            "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES",
            "0", "INSERT", "2", "PARENT", "8", "A-EQP", "10", "0", "20", "0", "30", "0",
            "70", "2", "71", "2", "44", "1000", "45", "2000",
            "0", "ENDSEC", "0", "EOF",
        ])
        parts = cad_assembly_parse.parse_dxf_assembly(dxf, scale=0.001)
        parent_parts = [p for p in parts if p["block"] == "PARENT"]
        self.assertEqual(len(parent_parts), 4, f"Expected 2x2 array INSERT -> 4 parts, got {len(parent_parts)}")
        # Base point (1000,0,0) subtracted from *U1, then placed at +500 inside PARENT -> local x in [0.5, 1.5]
        xs = sorted(v[0] for v in parent_parts[0]["verts"])
        self.assertAlmostEqual(xs[0], 0.5, places=4)
        self.assertAlmostEqual(xs[1], 1.5, places=4)

    def test_ifc_two_hop_material_layer_set_usage_and_standard_import_cap_and_mcp_upload(self):
        ifc = "\n".join([
            "ISO-10303-21;",
            "HEADER;",
            "FILE_SCHEMA(('IFC4'));",
            "ENDSEC;",
            "DATA;",
            "#1=IFCSIUNIT(*,.LENGTHUNIT.,$,.METRE.);",
            "#2=IFCUNITASSIGNMENT((#1));",
            "#3=IFCPROJECT('0P',$,'P',$,$,$,$,$,#2);",
            "#10=IFCMATERIAL('Concrete_CastInPlace');",
            "#11=IFCMATERIALLAYER(#10,0.25,.F.);",
            "#12=IFCMATERIALLAYERSET((#11),'WallLayers');",
            "#13=IFCMATERIALLAYERSETUSAGE(#12,.AXIS2.,.POSITIVE.,0.0);",
            "#20=IFCDIRECTION((0.,0.,1.));",
            "#21=IFCDIRECTION((1.,0.,0.));",
            "#22=IFCCARTESIANPOINT((0.,0.,0.));",
            "#23=IFCAXIS2PLACEMENT3D(#22,#20,#21);",
            "#24=IFCLOCALPLACEMENT($,#23);",
            "#25=IFCRECTANGLEPROFILEDEF(.AREA.,$,$,2.0,0.25);",
            "#26=IFCEXTRUDEDAREASOLID(#25,#23,#20,3.0);",
            "#27=IFCSHAPEREPRESENTATION($,'Body','SweptSolid',(#26));",
            "#28=IFCPRODUCTDEFINITIONSHAPE($,$,(#27));",
            "#29=IFCWALL('1W',$,'Wall1',$,$,#24,#28,'101',.STANDARD.);",
            "#30=IFCRELASSOCIATESMATERIAL('1M',$,$,$,(#29),#13);",
            "ENDSEC;", "END-ISO-10303-21;",
        ])
        parsed = arch_ifc_ops.parse_ifc_step(ifc)
        self.assertEqual(parsed["elements"][0]["material_name"], "Concrete_CastInPlace")

        # STANDARD asset_import profile restores 2,000,000 max_vertices cap
        std = validate_operation({
            "kind": "asset_import", "target": None,
            "parameters": {"path": "client/prop.fbx", "profile": "STANDARD", "max_vertices": 1_500_000},
        })
        self.assertEqual(std["parameters"]["max_vertices"], 1_500_000)

        # Headless MCP upload allows .ifc and .dwg
        sys.path.insert(0, str(ROOT / "scripts/angelo"))
        import angelo_server_mcp  # type: ignore
        self.assertIn(".ifc", angelo_server_mcp._ALLOWED_UPLOAD_EXTS)
        self.assertIn(".dwg", angelo_server_mcp._ALLOWED_UPLOAD_EXTS)

        # CAD/BIM remodel schema safety flags & default offset_m > plane_tol_m
        self.assertGreater(cad_spec.CAD_BIM_REMODEL_SCHEMA["properties"]["offset_m"]["default"],
                           cad_spec.CAD_BIM_REMODEL_SCHEMA["properties"]["plane_tol_m"]["default"])
        for k in ("replace_baseline", "allow_mass_delete", "force"):
            self.assertIn(k, cad_spec.CAD_BIM_REMODEL_SCHEMA["properties"])


class Track2SubdCageHostTests(unittest.TestCase):
    def test_subd_cage_schema_canonicalization_and_readonly_audit(self):
        self.assertIn("subd_cage_ops", action_catalog.ACTION_SCHEMAS)
        aud = validate_operation({"kind": "subd_cage_ops", "target": SCN_H, "parameters": {"operation": "AUDIT"}})
        self.assertTrue(v400.v400_read_only_target(aud))

        # Canonicalizer clamps viewport_levels <= render_levels when render_levels > 0
        rec = validate_operation({
            "kind": "subd_cage_ops", "target": SCN_H,
            "parameters": {"operation": "RECONSTRUCT_CAGE", "viewport_levels": 4, "render_levels": 2, "dry_run": False},
        })
        self.assertEqual(rec["parameters"]["viewport_levels"], 2)
        self.assertFalse(v400.v400_read_only_target(rec))

    def test_mesh_remesh_retopology_and_mesh_profile_subd_caps_and_ai_controls(self):
        self.assertIn("RETOPOLOGY", v330_mesh_pipeline_spec.REMESH_MODES)
        rem = validate_operation({
            "kind": "mesh_remesh", "target": OBJ_H,
            "parameters": {"mode": "RETOPOLOGY", "target_faces": 1200, "sharp_angle_deg": 35.0, "pure_quads": True},
        })
        self.assertEqual(rem["parameters"]["mode"], "RETOPOLOGY")

        # Pure-Python mesh_profile EXTRUDE with subd_caps=True emits all-quad caps (no n-gons or pole fans)
        verts, faces, _uvs = mesh_profile_math.build_profile_mesh({
            "op": "EXTRUDE",
            "profile": {"kind": "CIRCLE", "radius": 1.0, "segments": 16},
            "depth": 2.0,
            "subd_caps": True,
        })
        self.assertGreater(len(verts), 32)
        self.assertTrue(all(len(f) == 4 for f in faces), f"Expected all-quad mesh with subd_caps=True, got sizes {set(len(f) for f in faces)}")

        # Unbacked AI topology="quad" option is cleanly withheld (Angelo's Studio pipeline imports GLB; use subd_cage_ops after import)
        from angelo_agent import studio_controls
        self.assertNotIn("topology", studio_controls.capabilities("tripo_api", "v2.5"))
        self.assertNotIn("topology", studio_controls.capabilities("meshy_api", "meshy-5"))
        self.assertNotIn("topology", fal_3d.controls("tripo-h3.1"))
        self.assertNotIn("topology", fal_3d.controls("meshy-7.1"))
        with self.assertRaises(ValueError):
            studio_controls.generation_options("tripo_api", "v2.5", {"topology": "quad"})

    def test_mesh_profile_subd_caps_concave_l_shape_and_beveled_end_ring(self):
        # Concave L-shape (6 verts -> even m!) must NOT use convex quad ladder that bridges across notch!
        l_pts = [[0.0, 0.0], [2.0, 0.0], [2.0, 0.5], [0.5, 0.5], [0.5, 2.0], [0.0, 2.0]]
        expected_area = 2.0 * 0.5 + 1.5 * 0.5  # 1.75 m^2
        verts, faces, _uvs = mesh_profile_math.build_profile_mesh({
            "op": "EXTRUDE",
            "profile": {"kind": "POLYGON", "points": l_pts},
            "depth": 1.0,
            "subd_caps": True,
        })
        # Sum area of top cap faces (all verts at z == 1.0)
        top_area = 0.0
        for f in faces:
            if all(abs(verts[vi][2] - 1.0) < 1e-5 for vi in f):
                p0 = verts[f[0]]
                for k in range(1, len(f) - 1):
                    pa, pb = verts[f[k]], verts[f[k + 1]]
                    cross_z = (pa[0] - p0[0]) * (pb[1] - p0[1]) - (pa[1] - p0[1]) * (pb[0] - p0[0])
                    self.assertGreater(cross_z, 0.0, "Concave subd_cap produced inverted/self-intersecting face!")
                    top_area += 0.5 * cross_z
        self.assertAlmostEqual(top_area, expected_area, places=3)

        # Beveled circle with subd_caps=True must match beveled cap radius cleanly
        b_verts, b_faces, _ = mesh_profile_math.build_profile_mesh({
            "op": "EXTRUDE",
            "profile": {"kind": "CIRCLE", "radius": 1.0, "segments": 12},
            "depth": 2.0,
            "bevel": 0.15,
            "subd_caps": True,
        })
        top_radii = [
            (v[0] * v[0] + v[1] * v[1]) ** 0.5
            for v in b_verts if abs(v[2] - 2.0) < 1e-5
        ]
        self.assertLessEqual(max(top_radii), 0.86, f"Beveled subd_cap leaked un-beveled radius: {max(top_radii)}")


class Track3HeavySceneStabilityHostTests(unittest.TestCase):
    def test_vram_relink_stabilizer_operations_and_readonly_light_audit(self):
        for op_name in ("LIGHT_AUDIT", "STABILIZE_LIGHTS", "DEDUPE_IMAGES", "CONFIGURE_TEXTURE_CACHE", "VIEWPORT_LOD_PROXY", "STABILIZE_SCENE"):
            self.assertIn(op_name, vram_spec.VRAM_RELINK_OPS)
        la = validate_operation({"kind": "vram_relink_ops", "target": SCN_H, "parameters": {"operation": "LIGHT_AUDIT"}})
        self.assertTrue(v400.v400_read_only_target(la))
        st = validate_operation({"kind": "vram_relink_ops", "target": SCN_H, "parameters": {"operation": "STABILIZE_SCENE", "dry_run": False}})
        self.assertFalse(v400.v400_read_only_target(st))

    def test_gui_memory_guard_checkpoint_policy_light_cap_and_incu2_codec(self):
        self.assertEqual(gui_memory_guard.recommended_undo_memory_mb(4 * 1024**3), 1024)
        self.assertEqual(gui_memory_guard.recommended_undo_memory_mb(16 * 1024**3), 4096)
        self.assertEqual(gui_memory_guard.recommended_undo_memory_mb(128 * 1024**3), 8192)
        snap = gui_memory_guard.memory_pressure_snapshot()
        self.assertIn(snap["pressure"], ("OK", "ELEVATED", "HIGH", "CRITICAL"))
        self.assertGreaterEqual(snap["recommended_undo_memory_mb"], 1024)

        fake_prefs = SimpleNamespace(edit=SimpleNamespace(undo_memory_limit=0))
        res = gui_memory_guard.apply_safe_gui_undo_budget(fake_prefs, undo_memory_mb=2048)
        self.assertTrue(res["applied"])
        self.assertEqual(fake_prefs.edit.undo_memory_limit, 2048)
        # Respects user's existing non-zero choice unless force=True
        res2 = gui_memory_guard.apply_safe_gui_undo_budget(fake_prefs, undo_memory_mb=4096, force=False)
        self.assertFalse(res2["applied"])
        self.assertEqual(fake_prefs.edit.undo_memory_limit, 2048)
        # Startup register() must never silently mutate carried-over user preferences
        gui_memory_guard._STARTUP_UNDO_APPLIED = False
        untouched_prefs = SimpleNamespace(edit=SimpleNamespace(undo_memory_limit=0))
        fake_bpy = SimpleNamespace(
            app=SimpleNamespace(background=False),
            context=SimpleNamespace(preferences=untouched_prefs),
        )
        with unittest.mock.patch.dict(sys.modules, {"bpy": fake_bpy}):
            gui_memory_guard.register()
        self.assertEqual(untouched_prefs.edit.undo_memory_limit, 0)

        self.assertEqual(
            checkpoint_policy.recommended_capture_mode({"capture_mode": "EVERY_REQUEST"}, estimated_scene_bytes=200 * 1024 * 1024),
            checkpoint_policy.BEFORE_FIRST_EDIT,
        )
        self.assertEqual(
            checkpoint_policy.recommended_capture_mode({"capture_mode": "EVERY_REQUEST"}, estimated_scene_bytes=50 * 1024 * 1024),
            checkpoint_policy.EVERY_REQUEST,
        )
        self.assertEqual(light_mixer_engine.MAX_SAFE_LIGHT_GROUPS, 16)

        try:
            import numpy as np
            from angelo_agent import perf_deep_exr_helpers as pexr
            base = np.arange(300, dtype=np.float32).reshape((100, 3))
            deltas = [[[0, 0.1, -0.2, 0.3], [5, 1.0, 2.0, 3.0]], []]
            packed = pexr.pack_inc_undo_state(base, deltas)
            self.assertTrue(packed.startswith("ANGELO_INCU2:"))
            u_base, u_deltas = pexr.unpack_inc_undo_state(packed)
            self.assertTrue(np.allclose(base, u_base))
            self.assertEqual(len(u_deltas), 2)
            self.assertEqual(u_deltas[0][1][0], 5)
            # Legacy v1 JSON backward compatibility
            v1_base, v1_deltas = pexr.unpack_inc_undo_state(json.dumps({"base": base.tolist(), "deltas": deltas}))
            self.assertTrue(np.allclose(base, v1_base))
            self.assertEqual(len(v1_deltas), 2)
            # Corrupt / out-of-bounds INCU2 payload rejected cleanly
            import base64, struct, zlib
            bad = "ANGELO_INCU2:" + base64.b64encode(zlib.compress(struct.pack("<II", 2, 1) + b"\x00" * 24 + struct.pack("<IIfff", 1, 99, 0.0, 0.0, 0.0))).decode("ascii")
            with self.assertRaises(ValueError):
                pexr.unpack_inc_undo_state(bad)
        except ImportError:
            pass

    def test_eevee_shadow_tilemap_costs_and_heavy_scene_guide(self):
        import math
        from angelo_agent.studios.vram_relink import lighting_guard as lg
        self.assertEqual(lg._tilemaps_for_light(SimpleNamespace(type="POINT", use_shadow=True)), 6)
        self.assertEqual(lg._tilemaps_for_light(SimpleNamespace(type="AREA", use_shadow=True)), 5)
        self.assertEqual(lg._tilemaps_for_light(SimpleNamespace(type="SPOT", use_shadow=True, spot_size=math.radians(60.0))), 1)
        self.assertEqual(lg._tilemaps_for_light(SimpleNamespace(type="SPOT", use_shadow=True, spot_size=math.radians(120.0))), 5)
        self.assertEqual(lg._tilemaps_for_light(SimpleNamespace(type="SUN", use_shadow=True)), 8)
        self.assertEqual(lg._tilemaps_for_light(SimpleNamespace(type="AREA", use_shadow=False)), 0)

        self.assertIn("STABILIZE_SCENE", guides.render_guide("heavy-scene"))
        self.assertIn("STABILIZE_SCENE", guides.render_guide("oom"))
        uris = {r["uri"] for r in guides.list_resources()}
        self.assertIn("angelo://guides/heavy-scene", uris)

    def test_artist_ui_cards_render_cleanly_and_register_all_scene_actions(self):
        """Regression guard: 0 NameErrors (e.g. INFO_KIND) & 100% emitted buttons present in scene_actions."""
        from angelo_agent import arch_cad_card, pro_scene_card, takes_card, card_kit as kit

        emitted_actions = []

        class _StubBuilder:
            def __init__(self, *_a, **_kw):
                self.s = 1.0
                self.width = 430.0
                self.pad = 16.0
                self.inner = 398.0
                self.y = 0.0
                self.header_bottom = 34.0
            def __getattr__(self, name):
                if name == "buttons":
                    def _btns(items, **_kw):
                        for row in items:
                            emitted_actions.append(row[0])
                    return _btns
                return lambda *_a, **_kw: None

        orig_builder = kit.Builder
        kit.Builder = _StubBuilder
        try:
            # 1. ArchCadCard across ALL tabs including REMODEL
            arch_src = SimpleNamespace(snapshot=lambda: arch_cad_card.Snapshot("Wall_1", 2, "", (), False, "", 12, "rev_1", 10, 4))
            ac = arch_cad_card.ArchCadCard(arch_src)
            ac.select_target_tab("CAD_BIM_REMODEL")
            self.assertEqual(ac.tab, "REMODEL")
            emitted_actions.clear()
            for tab_id, _lbl in arch_cad_card.TABS:
                ac.tab = tab_id
                ac._build(None, 1.0, 1200, None, arch_src.snapshot(), folded=False)
            non_scene = {"done", "browse_file"}
            for act in emitted_actions:
                if act not in non_scene:
                    self.assertIn(act, ac.scene_actions, f"ArchCadCard button {act!r} missing from scene_actions!")

            # 2. TakesCard DOCTOR tab
            takes_src = SimpleNamespace(snapshot=lambda: takes_card.Snapshot(camera_name="Cam"))
            tc = takes_card.TakesCard(takes_src)
            tc.select_target_tab("HEAVY_SCENE")
            self.assertEqual(tc.active_tab, "DOCTOR")
            emitted_actions.clear()
            tc._build(None, 1.0, 1200, None, takes_src.snapshot(), folded=False)
            for act in emitted_actions:
                if act != "done":
                    self.assertIn(act, tc.scene_actions, f"TakesCard DOCTOR button {act!r} missing from scene_actions!")

            # 3. ProSceneCard with SubD disclosure open
            ps_src = SimpleNamespace(snapshot=lambda: pro_scene_card.Snapshot("Asset", "MESH", 1))
            pc = pro_scene_card.ProSceneCard(ps_src)
            pc.select_target_tab("SUBD_CAGE")
            self.assertTrue(pc.subd_open)
            self.assertAlmostEqual(pc.subd_bevel_width, 0.008, places=5)
            emitted_actions.clear()
            pc._build(None, 1.0, 1200, None, ps_src.snapshot(), folded=False)
            for act in emitted_actions:
                if act != "done":
                    self.assertIn(act, pc.scene_actions, f"ProSceneCard button {act!r} missing from scene_actions!")
        finally:
            kit.Builder = orig_builder

    def test_system_readiness_cad_bim_memory_and_no_numpy_imports(self):
        sr = system_readiness.snapshot()
        comp = sr["components"]
        self.assertIn("optional_backends", comp)
        self.assertIn("memory_pressure", comp)
        self.assertIn("occt_step_iges", comp["optional_backends"])
        self.assertIn("ifc_bim", comp["optional_backends"])
        self.assertIn("dwg_converters", comp["optional_backends"])
        self.assertIn("rhino_3dm", comp["optional_backends"])

        by_id = {g.id for g in feature_guide.GUIDES}
        self.assertIn("cad_bim_remodel", by_id)
        self.assertIn("subd_cage", by_id)
        self.assertNotEqual(asc.classify_domain("cad_bim_remodel_ops"), "Scene, Pipeline & Utility")
        self.assertNotEqual(asc.classify_domain("subd_cage_ops"), "Scene, Pipeline & Utility")
        self.assertIn("cad_bim_remodel_ops", guides.render_guide("revit"))
        self.assertIn("subd_cage_ops", guides.render_guide("subd"))

        code = (
            "import sys\n"
            "for banned in ('bpy', 'bmesh', 'mathutils', 'numpy'):\n"
            "    sys.modules[banned] = None\n"
            f"sys.path.insert(0, {str(ADDON_PARENT)!r})\n"
            "import angelo_agent.studios.cad_bim_remodel\n"
            "import angelo_agent.studios.subd_cage\n"
            "import angelo_agent.gui_memory_guard\n"
            "import angelo_agent.cad_assembly_parse\n"
            "import angelo_agent.agent_discovery_guides_v400\n"
            "print('ALL_PURE_PYTHON_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("ALL_PURE_PYTHON_OK", proc.stdout)

    def test_audit_regressions_dxf_ocs_bomb_headers_uploads_guides_and_launcher(self):
        import re
        import struct
        from angelo_agent import (
            agent_discovery_guides_v400 as g400,
            cad_assembly_parse as cap,
            server_v320_routes,
            worker_import,
        )
        from angelo_agent.action_schemas import ACTION_SCHEMAS
        from angelo_agent.studios.vram_relink import solver as vsolver
        from angelo_agent.ui_shell.registry import default_registry

        # 1. DXF OCS mirrored extrusion (0, 0, -1) places block on mirrored X side + tracks missing_blocks
        mirrored_dxf = "\n".join([
            "0", "SECTION", "2", "BLOCKS",
            "0", "BLOCK", "2", "WING", "8", "ARCH", "10", "0", "20", "0", "30", "0",
            "0", "3DFACE", "8", "ARCH",
            "10", "0", "20", "0", "30", "0", "11", "1000", "21", "0", "31", "0",
            "12", "1000", "22", "1000", "32", "0", "13", "0", "23", "1000", "33", "0",
            "0", "ENDBLK", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES",
            "0", "INSERT", "2", "WING", "8", "ARCH", "10", "2000", "20", "0", "30", "0",
            "210", "0", "220", "0", "230", "-1",
            "0", "INSERT", "2", "MISSING_BLK", "8", "ARCH", "10", "0", "20", "0", "30", "0",
            "0", "ENDSEC", "0", "EOF",
        ])
        parts = cap.parse_dxf_assembly(mirrored_dxf, 0.001)
        self.assertEqual(len(parts), 1)
        mw = parts[0].get("matrix_world")
        self.assertIsNotNone(mw, "Mirrored DXF extrusion (0,0,-1) must emit OCS matrix_world!")
        self.assertAlmostEqual(mw[0][0], -1.0, places=5)
        self.assertAlmostEqual(mw[0][3], -2.0, places=5)
        self.assertIn("MISSING_BLK", parts[0].get("missing_blocks") or [])

        # 2. Nested/array DXF zip-bomb must be rejected before exhausting RAM!
        bomb_lines = ["0", "SECTION", "2", "BLOCKS",
                      "0", "BLOCK", "2", "B0", "8", "0", "0", "3DFACE", "8", "0",
                      "10", "0", "20", "0", "30", "0", "11", "1", "21", "0", "31", "0",
                      "12", "1", "22", "1", "32", "0", "13", "0", "23", "1", "33", "0", "0", "ENDBLK"]
        for k in range(1, 5):
            bomb_lines.extend([
                "0", "BLOCK", "2", f"B{k}", "8", "0",
                "0", "INSERT", "2", f"B{k-1}", "8", "0", "70", "32", "71", "32", "44", "1", "45", "1",
                "0", "ENDBLK",
            ])
        bomb_lines.extend(["0", "ENDSEC", "0", "SECTION", "2", "ENTITIES",
                           "0", "INSERT", "2", "B4", "8", "0", "0", "ENDSEC", "0", "EOF"])
        with self.assertRaises(ValueError):
            cap.parse_dxf_assembly("\n".join(bomb_lines), 1.0)

        # 3. Packed header byte reader (PNG without pixel decode!)
        png_hdr = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">IIBBBBB", 2048, 1024, 8, 6, 0, 0, 0)
        info = vsolver.read_image_header_bytes(png_hdr)
        self.assertIsNotNone(info)
        self.assertEqual((info["width"], info["height"], info["channels"], info["is_float"]), (2048, 1024, 4, False))

        # 4. .ifc & .dwg allowed across ALL server upload & worker import allowlists
        self.assertIn(".ifc", server_v320_routes._ALLOWED_UPLOAD_EXTS)
        self.assertIn(".dwg", server_v320_routes._ALLOWED_UPLOAD_EXTS)
        self.assertIn(".ifc", worker_import.IMPORT_EXT_TO_FORMAT)
        self.assertIn(".dwg", worker_import.IMPORT_EXT_TO_FORMAT)
        srv_txt = (ROOT / "scripts/angelo/angelo_server.py").read_text(encoding="utf-8")
        pool_txt = (ROOT / "scripts/addons_core/angelo_agent/server_pool_worker.py").read_text(encoding="utf-8")
        self.assertIn('".ifc"', srv_txt)
        self.assertIn('".dwg"', srv_txt)
        self.assertIn('".ifc"', pool_txt)
        self.assertIn('".dwg"', pool_txt)

        # 5. Every action(operation='...') example in our v4.0.0 guides must exist in ACTION_SCHEMAS with valid enum!
        guide_blobs = [g400.guide_cad_bim_remodeling(), g400.guide_subd_lowlod_modeling(), g400.guide_heavy_scene()]
        op_pat = re.compile(r"`([a-z0-9_]+)\(([^`]*)\)`")
        for blob in guide_blobs:
            for kind, arg_str in op_pat.findall(blob):
                if kind not in ACTION_SCHEMAS:
                    continue
                m_op = re.search(r"operation='([A-Z0-9_]+)'", arg_str)
                if m_op:
                    op_val = m_op.group(1)
                    op_schema = (ACTION_SCHEMAS[kind].get("properties") or {}).get("operation") or {}
                    allowed = op_schema.get("enum") or ()
                    if allowed:
                        self.assertIn(op_val, allowed, f"Guide example {kind}(operation={op_val!r}) not in enum {allowed}")

        # 6. Studio Launcher cad_bim_remodel target_tab routes cleanly to REMODEL tab
        reg = default_registry()
        ext = reg.get("cad_bim_remodel")
        self.assertIsNotNone(ext)
        self.assertEqual(ext.target_tab, "remodel")

        # 7. Round 3 & 4 regressions: DXF $INSUNITS, group-5 handles, OCS ARC/CIRCLE/LWPOLYLINE,
        # nested mirrored non-zero base_pt, CAD_IMPORT_SCHEMA auto_detect_units, and studio_spec.OPTIONS omitting "topology"
        self.assertNotIn("topology", studio_spec.OPTIONS["properties"])
        cad_auto = validate_operation({"kind": "cad_import_ops", "target": SCN_H, "parameters": {"format": "AUTO", "filepath": "plan_m.dxf"}})
        self.assertTrue(cad_auto["parameters"]["auto_detect_units"])
        cad_exp = validate_operation({"kind": "cad_import_ops", "target": SCN_H, "parameters": {"format": "AUTO", "filepath": "plan_mm.dxf", "unit_scale_m": 0.001}})
        self.assertFalse(cad_exp["parameters"]["auto_detect_units"])
        cad_both = validate_operation({"kind": "cad_import_ops", "target": SCN_H, "parameters": {"format": "AUTO", "filepath": "plan_m.dxf", "unit_scale_m": 0.001, "auto_detect_units": True}})
        self.assertTrue(cad_both["parameters"]["auto_detect_units"])
        self.assertAlmostEqual(cap.detect_dxf_unit_scale_m("0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\n6\n0\nENDSEC\n0\nEOF"), 1.0, places=6)
        self.assertAlmostEqual(cap.detect_dxf_unit_scale_m("0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n0\nEOF"), 0.001, places=6)
        self.assertAlmostEqual(cap.detect_dxf_unit_scale_m("0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\n1\n0\nENDSEC\n0\nEOF"), 0.0254, places=6)
        self.assertIsNone(cap.detect_dxf_unit_scale_m("0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\n0\n0\nENDSEC\n0\nEOF"))

        dxf_r3 = "\n".join([
            "0", "SECTION", "2", "BLOCKS",
            "0", "BLOCK", "2", "SUB", "8", "A", "10", "1", "20", "0", "30", "0",
            "0", "ARC", "8", "A", "10", "1", "20", "0", "30", "0", "40", "1.0", "50", "0", "51", "90",
            "210", "0", "220", "0", "230", "-1",
            "0", "ENDBLK",
            "0", "BLOCK", "2", "TOP", "8", "A", "10", "2", "20", "0", "30", "0",
            "0", "INSERT", "2", "SUB", "8", "A", "10", "2", "20", "0", "30", "0", "210", "0", "220", "0", "230", "-1",
            "0", "ENDBLK", "0", "ENDSEC",
            "0", "SECTION", "2", "ENTITIES",
            "0", "INSERT", "5", "H9F1", "2", "SUB", "8", "A", "10", "5", "20", "0", "30", "0",
            "0", "INSERT", "5", "H9F2", "2", "TOP", "8", "A", "10", "10", "20", "0", "30", "0",
            "0", "ENDSEC", "0", "EOF",
        ])
        r3_parts = cap.parse_dxf_assembly(dxf_r3, 1.0)
        by_h = {p.get("dxf_handle"): p for p in r3_parts}
        self.assertIn("H9F1", by_h)
        self.assertIn("H9F2", by_h)
        # ARC with OCS (0,0,-1) centered at (1,0,0) in SUB -> OCS (-1,0,0) -> minus base (1,0,0) -> mirrored X < -1.5
        self.assertLess(min(v[0] for v in by_h["H9F1"]["verts"]), -1.5)
        # Nested mirrored SUB inside TOP with base_pt (2,0,0) must subtract base_pt AFTER transform (not collapse to 0)
        self.assertTrue(len(by_h["H9F2"]["verts"]) > 2)


if __name__ == "__main__":
    unittest.main()
