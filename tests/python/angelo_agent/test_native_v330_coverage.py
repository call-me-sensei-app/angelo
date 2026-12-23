# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host test suite for Angelo v3.3.0 WS-3 selectors v2, ops, RNA & domain specs (NO_NUMPY_OK)."""

import suite_isolation  # noqa: F401

import ast
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts" / "addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))

from angelo_agent import (  # noqa: E402
    action_operator_families,
    action_operator_spec,
    action_selectors_v2 as sel2,
    operator_run_v330_families as ops330,
    rna_rules,
    rna_v330_paths as rna330,
    v330_domain_nodes_scene_spec as ns_spec,
    v330_domain_rig_anim_spec as rig_spec,
)
from angelo_agent.action_schema_types import _validate  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402

PURE_MODULES = (
    "angelo_agent.action_selectors_v2",
    "angelo_agent.operator_run_v330_families",
    "angelo_agent.rna_v330_paths",
    "angelo_agent.v330_domain_rig_anim_spec",
    "angelo_agent.v330_domain_nodes_scene_spec",
)
ALL_WS3_FILES = (
    ADDON_PARENT / "angelo_agent" / "action_selectors_v2.py",
    ADDON_PARENT / "angelo_agent" / "operator_run_v330_families.py",
    ADDON_PARENT / "angelo_agent" / "rna_v330_paths.py",
    ADDON_PARENT / "angelo_agent" / "v330_domain_rig_anim_spec.py",
    ADDON_PARENT / "angelo_agent" / "v330_domain_rig_anim_ops.py",
    ADDON_PARENT / "angelo_agent" / "v330_domain_nodes_scene_spec.py",
    ADDON_PARENT / "angelo_agent" / "v330_domain_nodes_scene_ops.py",
    Path(__file__).resolve(),
)


def _cube_fixture():
    """Duck-typed 8-vert, 12-edge, 6-face unit cube mesh fixture for pure-Python tests."""
    coords = [(-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1),
              (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)]
    verts = [SimpleNamespace(index=i, co=c, normal=(c[0] * 0.577, c[1] * 0.577, c[2] * 0.577),
                             is_boundary=(i in (0, 1)), is_manifold=True, crease=(1.0 if i == 4 else 0.0),
                             link_edges=[]) for i, c in enumerate(coords)]
    epairs = [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7)]
    edges = []
    for i, (a, b) in enumerate(epairs):
        e = SimpleNamespace(index=i, verts=(verts[a], verts[b]), is_boundary=(i == 0), smooth=(i != 4),
                            seam=(i in (4, 5)), crease=(0.8 if i == 4 else 0.0), bevel_weight=(0.5 if i == 5 else 0.0),
                            is_manifold=(i != 11), freestyle=(i == 6), angle_deg=90.0, link_faces=[])
        verts[a].link_edges.append(e)
        verts[b].link_edges.append(e)
        edges.append(e)
    fdefs = [
        ((0, 1, 2, 3), (0, 0, -1), (0, 0, -1), 0, (0, 1, 2, 3)),
        ((4, 5, 6, 7), (0, 0, 1), (0, 0, 1), 1, (4, 5, 6, 7)),
        ((0, 1, 5, 4), (0, -1, 0), (0, -1, 0), 0, (0, 9, 4, 8)),
        ((1, 2, 6, 5), (1, 0, 0), (1, 0, 0), 0, (1, 10, 5, 9)),
        ((2, 3, 7, 6), (0, 1, 0), (0, 1, 0), 0, (2, 11, 6, 10)),
        ((3, 0, 4, 7), (-1, 0, 0), (-1, 0, 0), 0, (3, 8, 7, 11)),
    ]
    faces = []
    for i, (vids, ctr, nrm, mid, eids) in enumerate(fdefs):
        f = SimpleNamespace(index=i, verts=[verts[v] for v in vids], edges=[edges[e] for e in eids],
                            center=ctr, normal=nrm, area=4.0, material_index=mid, smooth=True, freestyle=(i == 1))
        for e in f.edges:
            e.link_faces.append(f)
        faces.append(f)
    return SimpleNamespace(
        verts=verts, edges=edges, faces=faces,
        materials=[SimpleNamespace(name="MatBody"), SimpleNamespace(name="MatTop")],
        vertex_group_weights={"Spine": {4: 0.9, 5: 0.8, 6: 0.85, 7: 0.95}},
        attributes={"zone": SimpleNamespace(data=[SimpleNamespace(value=i) for i in range(8)])},
    )


class TestHygieneAndIsolation(unittest.TestCase):
    def test_no_numpy_and_no_blender_in_pure_modules(self):
        code = (
            "import sys\n"
            "for banned in ('bpy', 'bmesh', 'mathutils', 'numpy'):\n"
            "    sys.modules[banned] = None\n"
            f"sys.path.insert(0, {str(ADDON_PARENT)!r})\n"
            + "".join(f"import {m}\n" for m in PURE_MODULES)
            + "print('NO_NUMPY_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, f"NO_NUMPY_OK failed:\n{proc.stderr}")
        self.assertIn("NO_NUMPY_OK", proc.stdout)

    def test_spdx_line_limits_and_no_star_imports(self):
        for path in ALL_WS3_FILES:
            text = path.read_text(encoding="utf-8")
            lines = text.splitlines()
            self.assertLessEqual(len(lines), 450, f"{path.name} has {len(lines)} lines (>450)")
            self.assertIn("SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.", lines[0])
            self.assertIn("SPDX-License-Identifier: GPL-2.0-or-later", lines[1])
            tree = ast.parse(text, filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    self.assertFalse(any(a.name == "*" for a in node.names), f"star import in {path.name}")


class TestSelectorsV2(unittest.TestCase):
    def setUp(self):
        self.mesh = _cube_fixture()

    def test_vertex_and_face_predicates(self):
        top_v = sel2.select_vertices_v2(self.mesh, {"extreme": {"axis": "Z", "side": "MAX"}})
        self.assertEqual([v.index for v in top_v], [4, 5, 6, 7])
        vg_v = sel2.select_vertices_v2(self.mesh, {"vertex_group": {"name": "Spine", "min_weight": 0.85}})
        self.assertEqual([v.index for v in vg_v], [4, 6, 7])
        near_v = sel2.select_vertices_v2(self.mesh, {"near": {"point": [1, 1, 1], "radius": 0.1}})
        self.assertEqual([v.index for v in near_v], [6])
        attr_v = sel2.select_vertices_v2(self.mesh, {"attribute": {"name": "zone", "op": "GE", "value": 6}})
        self.assertEqual([v.index for v in attr_v], [6, 7])
        top_f = sel2.select_faces_v2(self.mesh, {"normal": {"dir": [0, 0, 1], "max_angle_deg": 5}, "material": "MatTop",
                                                  "area": {"min": 3.5, "max": 4.5}, "sides": {"op": "EQ", "n": 4}})
        self.assertEqual([f.index for f in top_f], [1])
        rset_f = sel2.select_faces_v2(self.mesh, {"result_set": "$extrude1.new_faces"},
                                      result_sets={"$extrude1.new_faces": [1, 2]})
        self.assertEqual([f.index for f in rset_f], [1, 2])

    def test_edges_flags_topology_and_combinators(self):
        seam_e = sel2.select_edges_v2(self.mesh, {"flag": "SEAM", "length": {"min": 1.9, "max": 2.1},
                                                  "angle": {"min_deg": 80.0, "max_deg": 100.0}})
        self.assertEqual([e.index for e in seam_e], [4, 5])
        grown = sel2.select_vertices_v2(self.mesh, {"near": {"point": [-1, -1, -1], "radius": 0.1}, "grow": 1})
        self.assertEqual({v.index for v in grown}, {0, 1, 3, 4})
        combo = sel2.select_faces_v2(self.mesh, {"all_of": [
            {"any_of": [{"material": "MatTop"}, {"range": {"axis": "Z", "max": -0.5}}]},
            {"not": {"material_index": 1}},
        ], "expect": {"exactly": 1}})
        self.assertEqual([f.index for f in combo], [0])
        # Depth > 2 combinator must fail validation
        with self.assertRaises(ValueError):
            sel2.validate_selector_v2({"not": {"not": {"not": {"material": 0}}}})

    def test_nearest_miss_diagnostics_and_object_set(self):
        with self.assertRaises(RefusalError) as ctx:
            sel2.select_faces_v2(self.mesh, {"range": {"axis": "Z", "min": 5.0, "max": 10.0}})
        self.assertIn("nearest miss", str(ctx.exception))
        self.assertIn("Z in [-1.000, 1.000]", str(ctx.exception))
        objs = [
            SimpleNamespace(name="Chair_01", type="MESH", location=(0, 0, 0), parent=None,
                            users_collection=[SimpleNamespace(name="Props")],
                            data=SimpleNamespace(materials=[SimpleNamespace(name="Wood")]),
                            modifiers=[SimpleNamespace(name="Bevel", type="BEVEL")]),
            SimpleNamespace(name="KeyLight", type="LIGHT", location=(5, 5, 5), parent=None,
                            users_collection=[SimpleNamespace(name="Lights")], data=None, modifiers=[]),
        ]
        found = sel2.select_objects(objs, {"name_glob": "Chair_*", "type": "MESH", "collection": "Props",
                                           "material": "Wood", "has_modifier": "BEVEL",
                                           "in_bbox": {"min": [-1, -1, -1], "max": [1, 1, 1]}, "expect": {"exactly": 1}})
        self.assertEqual([o.name for o in found], ["Chair_01"])


class TestOperatorRunV330AndRna(unittest.TestCase):
    def test_operator_families_disjoint_and_contracts_complete(self):
        base_denied = set(action_operator_spec.DENIED)
        v330 = set(ops330.ALLOWED_V330)
        self.assertGreaterEqual(len(v330), 310)
        self.assertTrue(v330 <= set(action_operator_spec.ALLOWED))
        self.assertEqual(v330 & set(action_operator_families.ALLOWED), set())
        self.assertEqual(v330 & base_denied, set())
        self.assertEqual(set(ops330.CONTEXT_CONTRACTS_V330), v330)
        for idn, c in ops330.CONTEXT_CONTRACTS_V330.items():
            self.assertIn("mode", c)
            self.assertIn("target_types", c)
            self.assertIn("families", c)
            self.assertTrue(c["undo"], f"{idn} must be undoable")

    def test_rna_v330_paths_clamps_and_safe_enum(self):
        self.assertEqual(rna330.SCENE_ROOTS_V330, frozenset({"cycles_curves"}))
        self.assertFalse({"display", "rigidbody_world", "tool_settings"} & rna330.SCENE_ROOTS_V330)
        self.assertIn("motion_path", rna330.UNBLOCKED_SEGMENTS_V330)
        self.assertTrue(50 <= len(rna330.TOOL_SETTINGS_ALLOWLIST_V330) <= 70)
        for p in rna330.TOOL_SETTINGS_ALLOWLIST_V330:
            self.assertTrue(p.startswith("tool_settings."))
            self.assertNotIn("filepath", p)
        self.assertEqual(rna330.clamp_cycles_value("cycles.samples", 99999), 4096)
        self.assertEqual(rna330.clamp_cycles_value("cycles.max_bounces", 500), 128)
        self.assertTrue(rna330.is_v330_admitted_path("Object", "animation_visualization.motion_path.frame_start"))
        self.assertFalse(rna330.is_v330_admitted_path("Scene", "rigidbody_world.point_cache.filepath"))
        with self.assertRaises(TypeError):
            ops330.ALLOWED_V330["mesh.fake"] = (1, {})
        with self.assertRaises(TypeError):
            rna330.SAFE_CYCLES_CLAMPS["cycles.fake"] = (0, 1)
        for bad_op in ("ptcache.bake", "image.pack", "image.unpack", "image.new", "node.new_node_tree",
                       "rigidbody.world_add", "object.duplicates_make_real", "sculpt.paint_mask_extract",
                       "anim.replace_action_new"):
            self.assertNotIn(bad_op, ops330.ALLOWED_V330)
        fake_prop = SimpleNamespace(type="INT", is_array=False, array_length=0, hard_min=1, hard_max=1000000)
        with self.assertRaises(rna_rules.PropertyPathError):
            rna_rules.check_value(fake_prop, "cycles.samples", 99999)

        class _BrokenEnumProp:
            @property
            def enum_items(self):
                raise ReferenceError("StructRNA of type Cycles has been removed")

        self.assertEqual(rna330.safe_enum_items(_BrokenEnumProp()), [])


class TestV330DomainSpecs(unittest.TestCase):
    def test_rig_anim_specs_parity_and_validation(self):
        self.assertEqual(len(rig_spec.ALL_CONSTRAINT_TYPES), 29)
        self.assertEqual(set(rig_spec.V330_RIG_ANIM_SCHEMAS), {
            "bone_constraint_manage", "ik_setup", "bones_from_data", "skin_bind",
            "weights_op", "driver_set", "keyframes_set",
        })
        self.assertEqual(set(rig_spec.V330_RIG_ANIM_MUTATIONS), set(rig_spec.V330_RIG_ANIM_SCHEMAS))
        self.assertEqual(set(rig_spec.V330_RIG_ANIM_NOTES), set(rig_spec.V330_RIG_ANIM_SCHEMAS))
        rules = rig_spec.v330_rig_anim_spec_rules()
        # Native AVERAGE driver passes; SCRIPTED driver and arbitrary Python are refused
        ok = {"kind": "driver_set", "parameters": _validate({
            "operation": "SET", "data_path": "location", "index": 2,
            "driver_type": "AVERAGE", "variables": [{"name": "amp", "target": "$ctrl"}],
        }, rig_spec.DRIVER_SET_SCHEMA, "p")}
        rules["driver_set"](ok, ok)
        self.assertEqual(ok["parameters"]["driver_type"], "AVERAGE")
        # Wave 2B-3: safe simple-expression SCRIPTED driver passes; arbitrary Python & non-simple ops are refused
        scripted = {"kind": "driver_set", "parameters": _validate({
            "operation": "SET", "data_path": "location", "index": 2,
            "expression": "sin(frame * 0.1) * amp", "variables": [{"name": "amp", "target": "$ctrl"}],
        }, rig_spec.DRIVER_SET_SCHEMA, "p")}
        rules["driver_set"](scripted, scripted)
        unsafe_scripted = {"kind": "driver_set", "parameters": _validate({
            "operation": "SET", "data_path": "location", "index": 2,
            "expression": "__import__('os').system('id')", "variables": [],
        }, rig_spec.DRIVER_SET_SCHEMA, "p")}
        with self.assertRaises(ValueError):
            rules["driver_set"](unsafe_scripted, unsafe_scripted)
        with self.assertRaises(ValueError):
            rig_spec.validate_simple_driver_expr("__import__('os').system('id')", [])
        with self.assertRaises(ValueError):
            rig_spec.validate_simple_driver_expr("noise(frame, 1.0)", [])
        self.assertIn("vertex_groups", rig_spec.V330_RIG_ANIM_MUTATIONS["skin_bind"])
        self.assertIn("vertex_groups", rig_spec.V330_RIG_ANIM_MUTATIONS["weights_op"])
        # Zero-length bone rejected
        bad_bones = {"kind": "bones_from_data", "parameters": _validate({
            "bones": [{"name": "B0", "head": [0, 0, 0], "tail": [0, 0, 0]}],
        }, rig_spec.BONES_FROM_DATA_SCHEMA, "p")}
        with self.assertRaises(ValueError):
            rules["bones_from_data"](bad_bones, bad_bones)

    def test_nodes_scene_specs_parity_and_sandboxing(self):
        self.assertEqual(set(ns_spec.V330_NODES_SCENE_SCHEMAS), {
            "modifier_input_set", "node_graph_patch", "material_pbr_setup", "image_manage",
            "attribute_fill", "rigidbody_setup", "gp_draw", "scene_hygiene_ops",
        })
        self.assertEqual(set(ns_spec.V330_NODES_SCENE_MUTATIONS), set(ns_spec.V330_NODES_SCENE_SCHEMAS))
        self.assertEqual(set(ns_spec.V330_NODES_SCENE_NOTES), set(ns_spec.V330_NODES_SCENE_SCHEMAS))
        # orphans_purge defaults dry_run=True; image_manage defaults overwrite=False
        purge_p = _validate({"operation": "ORPHANS_PURGE"}, ns_spec.SCENE_HYGIENE_OPS_SCHEMA, "p")
        self.assertTrue(purge_p["dry_run"])
        save_p = _validate({"operation": "SAVE_AS", "image_name": "Tex", "filepath": "out.png"}, ns_spec.IMAGE_MANAGE_SCHEMA, "p")
        self.assertFalse(save_p["overwrite"])
        # Path traversal and missing workspace_root rejected; workspace_root removed from schemas
        with self.assertRaises(ValueError):
            ns_spec.validate_workspace_path("../../etc/passwd", "/tmp/ws")
        with self.assertRaises(ValueError):
            ns_spec.validate_workspace_path("out.png", None)
        for sch in (ns_spec.MATERIAL_PBR_SETUP_SCHEMA, ns_spec.IMAGE_MANAGE_SCHEMA, ns_spec.SCENE_HYGIENE_OPS_SCHEMA):
            self.assertNotIn("workspace_root", sch["properties"])
        # Dangerous node types denied in node_graph_patch
        for bad_node in ("ShaderNodeScript", "ShaderNodeTexIES", "CompositorNodeOutputFile", "GeometryNodeImportOBJ"):
            bad_p = _validate({"domain": "MATERIAL", "steps": [{"op": "add", "type": bad_node}]}, ns_spec.NODE_GRAPH_PATCH_SCHEMA, "p")
            with self.assertRaises(ValueError):
                ns_spec.v330_nodes_scene_spec_rules()["node_graph_patch"]({"kind": "node_graph_patch", "parameters": bad_p}, {})
        # Compositor node_graph_patch valid
        comp_p = _validate({
            "domain": "COMPOSITOR",
            "steps": [{"op": "add", "id": "Glare", "type": "CompositorNodeGlare"}],
        }, ns_spec.NODE_GRAPH_PATCH_SCHEMA, "p")
        ns_spec.v330_nodes_scene_spec_rules()["node_graph_patch"]({"kind": "node_graph_patch", "parameters": comp_p}, {})
        # References extraction & written_extra
        from angelo_agent import action_v330_registry as reg330
        self.assertEqual(reg330.v330_written_extra({"kind": "skin_bind", "parameters": {"armature": "$arm"}}), [])
        self.assertEqual(reg330.v330_written_extra({"kind": "scene_hygiene_ops", "parameters": {"operation": "DATA_TRANSFER", "target_object": "$dst"}}), ["$dst"])
        refs = ns_spec.v330_nodes_scene_references({
            "kind": "rigidbody_setup", "parameters": {"object1": "$a", "object2": "$b"},
        })
        self.assertEqual(refs, ["$a", "$b"])

    def test_selectors_v2_blender_mesh_shape(self):
        vs = [SimpleNamespace(index=i, co=c, normal=(0, 0, 1), groups=[SimpleNamespace(group=0, weight=0.9 if i >= 2 else 0.0)])
              for i, c in enumerate([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)])]
        es = [SimpleNamespace(index=i, vertices=ab, use_seam=(i == 1)) for i, ab in enumerate([(0, 1), (1, 2), (2, 3), (3, 0)])]
        ps = [SimpleNamespace(index=0, vertices=(0, 1, 2, 3), center=(0.5, 0.5, 0), normal=(0, 0, 1), area=1.0, material_index=0, use_smooth=False)]
        mesh = SimpleNamespace(vertices=vs, edges=es, polygons=ps, materials=[SimpleNamespace(name="M0")],
                               attributes={"sharp_edge": SimpleNamespace(data=[SimpleNamespace(value=(i == 2)) for i in range(4)])})
        bobj = SimpleNamespace(vertex_groups={"Top": SimpleNamespace(index=0)}, data=mesh)
        self.assertEqual([e.index for e in sel2.select_edges_v2(mesh, {"flag": "SEAM"}, obj=bobj)], [1])
        self.assertEqual([e.index for e in sel2.select_edges_v2(mesh, {"flag": "SHARP"}, obj=bobj)], [2])
        self.assertEqual([v.index for v in sel2.select_vertices_v2(mesh, {"vertex_group": {"name": "Top", "min_weight": 0.5}}, obj=bobj)], [2, 3])
        self.assertEqual([f.index for f in sel2.select_faces_v2(mesh, {"flag": "SHARP", "material": "M0"}, obj=bobj)], [0])


if __name__ == "__main__":
    unittest.main()
