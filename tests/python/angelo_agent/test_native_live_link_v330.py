# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-engine Live Link v2 tests (P0-P3): Material IR, MaterialX 1.39, Godot/Unity/Unreal/Web, and Hull Auto-Refit."""

import suite_isolation  # noqa: F401  First: never touch real user logins or policy files.

import json
from pathlib import Path
import struct
import sys
import tempfile
import types
import unittest

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    collision_fit_auto as cfa,
    engine_link_bidirectional as elb,
    engine_link_material_ir as mir,
    engine_link_materials as elm,
    export_baked_channels as ebc,
    materialx_io as mtlx,
    shader_emit_godot as seg,
    shader_emit_hlsl as seh,
)


class _Sock:
    def __init__(self, name, value=0.0, links=()):
        self.name = name
        self.default_value = value
        self.links = list(links)

    @property
    def is_linked(self):
        return bool(self.links)


class _Link:
    def __init__(self, from_node, from_sock="Color"):
        self.from_node = from_node
        self.from_socket = types.SimpleNamespace(name=from_sock)


class _InputMap(list):
    def __init__(self, socks):
        super().__init__(socks)
        self._by = {s.name: s for s in socks}

    def get(self, name, default=None):
        return self._by.get(name, default)

    def __contains__(self, key):
        return key in self._by if isinstance(key, str) else super().__contains__(key)

    def __getitem__(self, key):
        return self._by[key] if isinstance(key, str) else super().__getitem__(key)


class _Node:
    def __init__(self, name, ntype, inputs=(), outputs=(), **attrs):
        self.name = name
        self.type = ntype
        self.inputs = _InputMap(list(inputs))
        self.outputs = list(outputs)
        for k, v in attrs.items():
            setattr(self, k, v)


def _principled(name="Principled", *, base_color=(0.2, 0.4, 0.8, 1.0), base_links=(),
                roughness=0.3, rough_links=(), metallic=0.1, coat=0.0, thin_film=0.0, sheen=0.0):
    return _Node(name, "BSDF_PRINCIPLED", inputs=[
        _Sock("Base Color", list(base_color), base_links),
        _Sock("Roughness", roughness, rough_links),
        _Sock("Metallic", metallic),
        _Sock("IOR", 1.5),
        _Sock("Specular IOR Level", 0.5),
        _Sock("Coat Weight", coat),
        _Sock("Coat Roughness", 0.05),
        _Sock("Sheen Weight", sheen),
        _Sock("Sheen Roughness", 0.4),
        _Sock("Sheen Tint", [1.0, 0.8, 0.9, 1.0]),
        _Sock("Thin Film Thickness", thin_film),
        _Sock("Thin Film IOR", 1.38),
        _Sock("Subsurface Weight", 0.0),
        _Sock("Subsurface Scale", 0.02),
        _Sock("Anisotropic", 0.0),
        _Sock("Transmission Weight", 0.0),
        _Sock("Emission Color", [0.0, 0.0, 0.0, 1.0]),
        _Sock("Emission Strength", 0.0),
        _Sock("Alpha", 1.0),
        _Sock("Thin Wall", False),
        _Sock("Normal", [0.0, 0.0, 1.0]),
    ])


def _material(name, nodes, uid=101):
    mat = types.SimpleNamespace(
        name=name, session_uid=uid, use_nodes=True, library=None,
        node_tree=types.SimpleNamespace(nodes=list(nodes)),
        get=lambda _k, d=None: d,
    )
    return mat


class MaterialIRAndCodegenTests(unittest.TestCase):
    def test_active_output_bsdf_selected_and_linked_defaults_omitted(self):
        orphan = _principled("Orphan", base_color=(1.0, 0.0, 0.0, 1.0), roughness=0.9)
        tex = _Node("AlbedoTex", "TEX_IMAGE", inputs=[_Sock("Vector", [0, 0, 0])],
                    image=types.SimpleNamespace(name="brick.png", filepath="//brick.png",
                                                colorspace_settings=types.SimpleNamespace(name="sRGB")))
        active_bsdf = _principled("ActiveBSDF", base_color=(0.1, 0.2, 0.3, 1.0),
                                  base_links=[_Link(tex, "Color")], roughness=0.25, metallic=0.8)
        out = _Node("Output", "OUTPUT_MATERIAL", inputs=[_Sock("Surface", 0.0, [_Link(active_bsdf, "BSDF")])],
                    is_active_output=True)
        mat = _material("WallMat", [orphan, tex, active_bsdf, out], uid=42)
        ir = mir.extract_material_ir(mat)
        self.assertEqual(ir["uid"], "mat_42")
        self.assertNotIn("base_color", ir["parameters"], "linked socket default must NOT be emitted")
        self.assertIn("base_color", ir["linked_sockets"])
        self.assertAlmostEqual(ir["parameters"]["roughness"], 0.25, places=4)
        self.assertAlmostEqual(ir["parameters"]["metallic"], 0.8, places=4)
        self.assertEqual(ir["socket_fidelity"]["base_color"], "native")
        self.assertFalse(mir.needs_custom_shader(ir, "godot"))

    def test_procedural_noise_ramp_compiles_to_mit_godot_and_hlsl_and_fixes_mtlx_scale(self):
        noise = _Node("Noise", "TEX_NOISE", inputs=[_Sock("Vector", [0, 0, 0]), _Sock("Scale", 12.0),
                                                    _Sock("Detail", 4.0), _Sock("Roughness", 0.6)])
        ramp = _Node("Ramp", "VALTORGB", inputs=[_Sock("Fac", 0.5, [_Link(noise, "Fac")])],
                     color_ramp=types.SimpleNamespace(interpolation="LINEAR", elements=[
                         types.SimpleNamespace(position=0.1, color=(0.1, 0.2, 0.3, 1.0)),
                         types.SimpleNamespace(position=0.9, color=(0.9, 0.8, 0.7, 1.0)),
                     ]))
        bsdf = _principled("BSDF", base_links=[_Link(ramp, "Color")], thin_film=420.0, sheen=0.5)
        out = _Node("Out", "OUTPUT_MATERIAL", inputs=[_Sock("Surface", 0.0, [_Link(bsdf, "BSDF")])], is_active_output=True)
        mat = _material("SoapProc", [noise, ramp, bsdf, out], uid=77)
        ir = mir.extract_material_ir(mat)
        self.assertEqual(ir["socket_fidelity"]["base_color"], "compiled")
        self.assertIn("thin_film", ir["advanced_lobes"])
        self.assertIn("sheen", ir["advanced_lobes"])

        gd = seg.emit_godot_spatial_shader(ir)
        self.assertIsNotNone(gd)
        self.assertIn("SPDX-License-Identifier: MIT", gd["code"])
        self.assertIn("shader_type spatial;", gd["code"])
        self.assertIn("void fragment() {", gd["code"])
        self.assertNotIn("void light()", gd["code"])
        self.assertIn("_ang_fbm(", gd["code"])
        self.assertIn("_ang_thin_film(", gd["code"])
        self.assertIn("uniform float u_roughness", gd["code"])

        hlsl = seh.emit_unity_hlsl(ir)
        self.assertIsNotNone(hlsl)
        self.assertIn("AngeloFbm(", hlsl["code"])
        self.assertIn("AngeloThinFilm(", hlsl["code"])

        three = seh.emit_threejs_material_spec(ir)
        self.assertEqual(three["properties"]["iridescence"], 1.0)
        self.assertEqual(three["properties"]["iridescenceThicknessRange"], [0.0, 420.0])

        # MaterialX Noise bug fix: Scale multiplies position, amplitude stays 1.0 (NOT Scale!).
        diags = []
        xml = mtlx.openpbr_to_mtlx_xml("SoapProc", mtlx.read_openpbr_from_material(mat), node_tree=mat.node_tree, diagnostics=diags)
        self.assertIn('<input name="amplitude" type="float" value="1.000000"', xml)
        self.assertIn('<input name="in2" type="float" value="12.000000"', xml)
        sdk = mtlx.validate_mtlx_with_sdk(xml)
        if sdk["sdk_available"]:
            self.assertTrue(sdk["valid"], sdk["messages"])

    def test_cycles_only_nodes_classify_for_selective_auto_bake_and_view_dep_warns(self):
        ao = _Node("AO", "AMBIENT_OCCLUSION", inputs=[_Sock("Color", [1, 1, 1, 1])])
        fres = _Node("Fres", "FRESNEL", inputs=[_Sock("IOR", 1.45)])
        mix = _Node("Mix", "MIX", data_type="FLOAT", inputs=[_Sock("Factor", 0.5, [_Link(fres, "Fac")]),
                                                             _Sock("A", 0.0, [_Link(ao, "AO")]), _Sock("B", 1.0)])
        bsdf = _principled("BSDF", base_links=[_Link(ao, "Color")], rough_links=[_Link(mix, "Result")])
        out = _Node("Out", "OUTPUT_MATERIAL", inputs=[_Sock("Surface", 0.0, [_Link(bsdf, "BSDF")])], is_active_output=True)
        mat = _material("Weathered", [ao, fres, mix, bsdf, out], uid=88)
        ir = mir.extract_material_ir(mat)
        self.assertEqual(ir["socket_fidelity"]["base_color"], "baked")
        self.assertEqual(ir["socket_fidelity"]["roughness"], "approx")
        obj = types.SimpleNamespace(name="Door", type="MESH", session_uid=9,
                                    material_slots=[types.SimpleNamespace(material=mat)])
        plan = ebc.selective_bake_plan([obj])
        self.assertEqual(len(plan["tasks"]), 1)
        self.assertEqual(plan["tasks"][0]["channel"], "base_color")
        self.assertEqual(len(plan["skipped_view_dependent"]), 1)
        notice = ebc.blend_save_parity_notice(".blend", {"used": [("Door", "Door_Baked")]})
        self.assertIsNotNone(notice)
        self.assertEqual(notice[0], "baked_blend_parity")

    def test_bidirectional_baseline_and_linked_socket_guard_and_srgb_conversion(self):
        elb.clear_sync_state()
        tex = _Node("Tex", "TEX_IMAGE", image=types.SimpleNamespace(name="a.png", filepath="//a.png"))
        bsdf = _principled("BSDF", base_links=[_Link(tex)], roughness=0.4, metallic=0.2)
        out = _Node("Out", "OUTPUT_MATERIAL", inputs=[_Sock("Surface", 0.0, [_Link(bsdf, "BSDF")])], is_active_output=True)
        mat = _material("HeroMat", [tex, bsdf, out], uid=55)
        obj = types.SimpleNamespace(name="Cube", type="EMPTY", location=(0, 0, 0), scale=(1, 1, 1),
                                    hide_viewport=False, parent=None,
                                    material_slots=[types.SimpleNamespace(material=mat)])
        sc = types.SimpleNamespace(objects=[obj])
        h1, _ = elb.build_outbound_delta_frame(sc, "c_mat", "godot", include_mesh_deltas=False)
        self.assertEqual(h1["materials"], [], "first pass must baseline materials silently without spurious push")
        bsdf.inputs["Roughness"].default_value = 0.75
        h2, _ = elb.build_outbound_delta_frame(sc, "c_mat", "godot", include_mesh_deltas=False)
        self.assertEqual(len(h2["materials"]), 1)
        self.assertEqual(h2["materials"][0]["uid"], "mat_55")
        self.assertEqual(h2["materials"][0]["color_space"], "linear")
        self.assertNotIn("base_color", h2["materials"][0]["parameters"])

        # Inbound sRGB write updates unlinked Roughness but refuses to overwrite linked Base Color unless force=True.
        bpy_stub = types.SimpleNamespace(data=types.SimpleNamespace(materials={"HeroMat": mat}),
                                         app=types.SimpleNamespace(background=True))
        res = elb.apply_inbound_message(bpy_stub, "godot", {
            "type": "material_params", "material": "HeroMat", "color_space": "srgb",
            "parameters": {"base_color": [0.5, 0.5, 0.5, 1.0], "roughness": 0.15},
        }, scene=sc)
        self.assertEqual(res["materials"], 1)
        self.assertAlmostEqual(bsdf.inputs["Roughness"].default_value, 0.15, places=4)
        self.assertEqual(bsdf.inputs["Base Color"].default_value, [0.2, 0.4, 0.8, 1.0])
        elb.clear_sync_state()

    def test_unreal_mtlx_sidecar_ownership_guard_preserves_user_edits(self):
        bsdf = _principled("BSDF", roughness=0.35, coat=0.5)
        out = _Node("Out", "OUTPUT_MATERIAL", inputs=[_Sock("Surface", 0.0, [_Link(bsdf, "BSDF")])], is_active_output=True)
        mat = _material("Porcelain", [bsdf, out], uid=99)
        obj = types.SimpleNamespace(name="Vase", type="MESH", material_slots=[types.SimpleNamespace(material=mat)])
        sc = types.SimpleNamespace(objects=[obj])
        with tempfile.TemporaryDirectory() as td:
            glb = Path(td) / "vase.glb"
            glb.write_bytes(b"glTF")
            written = elm.write_unreal_mtlx_sidecars(sc, str(glb))
            self.assertEqual(len(written), 1)
            mtlx_file = Path(written[0])
            self.assertTrue(mtlx_file.is_file())
            # Artist edits the .mtlx manually in Unreal/text editor -> second save must NOT overwrite it.
            mtlx_file.write_text("<!-- user edited -->\n", encoding="utf-8")
            written2 = elm.write_unreal_mtlx_sidecars(sc, str(glb))
            self.assertEqual(written2, [])
            self.assertEqual(mtlx_file.read_text(encoding="utf-8"), "<!-- user edited -->\n")


class CollisionAutoRefitTests(unittest.TestCase):
    def _door_obj(self, width=1.0):
        verts = [types.SimpleNamespace(co=(x, 0.0, z)) for x in (-width, width) for z in (0.0, 2.0)]
        polys = [types.SimpleNamespace(vertices=(0, 1, 3, 2))]
        hull = {"angelo_collision_fit": True}
        class _Obj(dict):
            pass
        obj = _Obj()
        obj.name = "Doorway"
        obj.type = "MESH"
        obj.scale = (1.0, 1.0, 1.0)
        obj.modifiers = ()
        obj.data = types.SimpleNamespace(vertices=verts, polygons=polys, shape_keys=None)
        obj.children = [hull]
        return obj

    def test_widening_doorway_detects_stale_hulls_and_auto_refits(self):
        door = self._door_obj(width=1.0)
        cfa.record_hull_fit(door, "DECOMPOSE", 8, 64)
        self.assertFalse(cfa.is_hull_stale(door))
        # Widen doorway from 1.0 to 1.6 -> digest changes immediately!
        door.data.vertices = [types.SimpleNamespace(co=(x, 0.0, z)) for x in (-1.6, 1.6) for z in (0.0, 2.0)]
        self.assertTrue(cfa.is_hull_stale(door))
        calls = []
        notices = []
        def _fake_fit(obj, method, max_hulls, max_verts):
            calls.append((obj.name, method, max_hulls, max_verts))
            cfa.record_hull_fit(obj, method, max_hulls, max_verts)
        sc = types.SimpleNamespace(objects=[door])
        report = cfa.auto_refit_stale_hulls(sc, fit_fn=_fake_fit, say=lambda c, m: notices.append((c, m)))
        self.assertEqual(report["refitted"], ["Doorway"])
        self.assertEqual(calls, [("Doorway", "DECOMPOSE", 8, 64)])
        self.assertFalse(cfa.is_hull_stale(door))
        self.assertEqual(notices[0][0], "collision_hulls_refitted")

        # When auto-refit is disabled, widening emits a stale-hull warning instead of silently leaving old hulls.
        door[cfa.AUTO_REFIT_PROP] = False
        door.data.vertices = [types.SimpleNamespace(co=(x, 0.0, z)) for x in (-2.0, 2.0) for z in (0.0, 2.0)]
        notices.clear()
        report2 = cfa.auto_refit_stale_hulls(sc, fit_fn=_fake_fit, say=lambda c, m: notices.append((c, m)))
        self.assertEqual(report2["stale_manual"], ["Doorway"])
        self.assertEqual(notices[0][0], "collision_hulls_stale")


class CrossEnginePluginContractTests(unittest.TestCase):
    def test_unity_plugin_has_meta_files_preview_registry_omi_physics_and_play_sync(self):
        ed = ADDON / "unity_package/com.hyperbond.angelo-link/Editor"
        for name in ("OmiPhysicsApplier.cs", "PreviewMaterialRegistry.cs"):
            self.assertTrue((ed / name).is_file())
            self.assertTrue((ed / (name + ".meta")).is_file())
            self.assertIn("SPDX-License-Identifier: MIT", (ed / name).read_text(encoding="utf-8"))
        reg = (ed / "PreviewMaterialRegistry.cs").read_text(encoding="utf-8")
        self.assertIn("baseColorFactor", reg)
        self.assertIn("HideFlags.HideAndDontSave", reg)
        self.assertIn(".gamma", reg)
        lp = (ed / "LivePreview.cs").read_text(encoding="utf-8")
        self.assertIn("OmiPhysicsApplier.ApplyToPreviewRoot", lp)
        self.assertIn("PlayModeSync", lp)

    def test_unreal_cpp_and_python_plugins_load_images_uvs_pie_collision_mtlx_and_omi(self):
        glb_cpp = (ADDON / "unreal_plugin/AngeloLinkLive/Source/AngeloLinkLive/Private/AngeloLinkGlb.cpp").read_text(encoding="utf-8")
        self.assertIn("/*bInLoadImageData=*/true", glb_cpp)
        self.assertIn("PrimaryUV()", glb_cpp)
        prev_cpp = (ADDON / "unreal_plugin/AngeloLinkLive/Source/AngeloLinkLive/Private/AngeloLinkPreviews.cpp").read_text(encoding="utf-8")
        self.assertIn("SetMaterialParams", prev_cpp)
        self.assertIn("SetComplexAsSimpleCollisionEnabled", prev_cpp)
        py_dir = ADDON / "unreal_plugin/AngeloLink/Content/Python/angelo_link"
        self.assertIn("UInterchangeManager" if False else "InterchangeManager", (py_dir / "materialx_import.py").read_text(encoding="utf-8"))
        self.assertIn("OMI_physics_shape", (py_dir / "omi_physics.py").read_text(encoding="utf-8"))
        self.assertIn("_ORIG_MAT_NAMES", (py_dir / "bidirectional.py").read_text(encoding="utf-8"))

    def test_web_preview_handles_material_params_in_place(self):
        app_js = (ADDON / "web_preview/app.js").read_text(encoding="utf-8")
        self.assertIn("function applyMaterialParams(", app_js)
        self.assertIn("iridescenceThicknessRange", app_js)

    def test_unreal_omi_glb_parser_counts_doorway_trimesh(self):
        sys.path.insert(0, str(ADDON / "unreal_plugin/AngeloLink/Content/Python"))
        sys.modules.setdefault("unreal", types.ModuleType("unreal"))
        from angelo_link import omi_physics
        doc = json.dumps({"extensions": {"OMI_physics_shape": {"shapes": [{"type": "trimesh"}]}}}).encode("utf-8")
        while len(doc) % 4:
            doc += b" "
        glb = b"glTF" + struct.pack("<IIII", 2, 20 + len(doc), len(doc), 0x4E4F534A) + doc
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "door.glb"
            p.write_bytes(glb)
            parsed = omi_physics.parse_glb_json(str(p))
            self.assertEqual(omi_physics.summarize_omi_shapes(parsed), {"trimesh": 1, "convex": 0, "primitive": 0})


if __name__ == "__main__":
    unittest.main()
