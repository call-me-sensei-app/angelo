# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise the real fabric operator, fitting and animation on a studio jacket."""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
from pathlib import Path
from time import perf_counter

import addon_utils
import bpy
import numpy as np

from angelo_agent import (
    cloth_fabric_settings as settings,
    cloth_multilayer_ops,
    cloth_refit_pipeline,
    garment_studio_pipeline as studio,
    rig_transfer_studio_donor,
    ui,
)
from cloth_fabric_motion_checks import check_motion, check_native_drape, check_prop_contact
from cloth_fabric_swatch import check_swatch

out = Path(os.environ["ANGELO_QA_DIR"])
ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False
report = {"success": False, "refits": {}}


def configure(garment, **options):
    result = bpy.ops.angelo.fabric_physics("EXEC_DEFAULT", garment_name=garment.name, **options)
    assert result == {"FINISHED"}, (options, result)


def coords(obj):
    vertices = np.empty(len(obj.data.vertices) * 3, dtype=np.float32)
    obj.data.vertices.foreach_get("co", vertices)
    return vertices.reshape(-1, 3)


def refit(source, body, label, **controls):
    obj = source.copy()
    obj.data = source.data.copy()
    bpy.context.scene.collection.objects.link(obj)
    try:
        configure(obj, **controls)
        np.testing.assert_array_equal(coords(obj), coords(source))
        start = perf_counter()
        info = cloth_refit_pipeline.run_avatar_refit(obj, body, align_mode="NONE", transfer_weights=False)
        report["refits"][label] = {
            "seconds": perf_counter() - start,
            **{k: info[k] for k in ("fabric_preset", "fabric_gsm", "fabric_overrides",
                                    "stretch_compliance", "bend_compliance", "post_clipped_verts")},
        }
        assert info["fabric_preset"] == settings.read_settings(obj)[0]
        assert np.isfinite(coords(obj)).all()
        return coords(obj)
    finally:
        mesh = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(mesh)


def run():
    report["native_drape"] = check_native_drape()
    body, rig, _ = rig_transfer_studio_donor.build_studio_donor(bpy.context.scene.collection, target_height=1.74)
    bpy.context.view_layer.update()
    jacket, _ = studio.create_pattern_garment_obj(
        body, name="Jacket", block="TAILORED_BLAZER", armature_obj=rig, quad_density_cm=2.3,
    )
    lining, _ = studio.create_pattern_garment_obj(
        body, name="Lining", block="FITTED_TEE", armature_obj=rig, quad_density_cm=2.3,
    )
    assert settings.resolve_garment_fabric(jacket)[0] == "WOOL_GABARDINE"
    original = bpy.data.materials.new("Hand painted")
    trim = bpy.data.materials.new("Hardware")
    jacket.data.materials.append(original)
    jacket.data.materials.append(trim)
    jacket.active_material_index = len(jacket.material_slots) - 2
    configure(jacket, fabric_label="this is a leather jacket")
    assert jacket.active_material == original and settings.resolve_garment_fabric(jacket) == ("JACKET_LEATHER", {})
    configure(lining, fabric_preset="SATIN_WEAVE", gsm=119)
    sewn = studio.sew_and_drape_garment(
        jacket, body, armature_obj=rig, stacked_garments=(lining,), transfer_weights=False,
    )
    assert [entry["gsm"] for entry in sewn["layers"]] == [119, 620]
    for piece in (jacket, lining):
        studio.finalize_garment_quads(piece, body)
    assert settings.resolve_garment_fabric(jacket) == ("JACKET_LEATHER", {})
    assert settings.resolve_garment_fabric(lining) == ("SATIN_WEAVE", {"gsm": 119})

    baseline = refit(jacket, body, "default")
    for label, changes in (("bend", {"bend_scale": 0.4}), ("stretch", {"stretch_scale": 0.45}),
                           ("chiffon", {"fabric_preset": "SILK_CHIFFON"})):
        result = refit(jacket, body, label, **changes)
        delta = np.linalg.norm(result - baseline, axis=1) * 1000
        report["refits"][label].update(mean_change_mm=float(delta.mean()), max_change_mm=float(delta.max()))
        assert delta.mean() > 0.001, (label, delta.mean())
    assert report["refits"]["bend"]["bend_compliance"] > report["refits"]["default"]["bend_compliance"]
    assert report["refits"]["stretch"]["stretch_compliance"] > report["refits"]["default"]["stretch_compliance"]

    configure(jacket, bend_scale=1.4, stretch_scale=0.8, hem_support=2.5, friction_skin=0.64,
              gsm=540, thickness_mm=1.38, friction_cloth=0.41, damping=0.45)
    assert settings.motion_hem(jacket, "AUTO")[1] == 2.5
    assert "hem_support" not in settings.motion_fabric(jacket, "AUTO")[1]
    report["motion"] = check_motion(jacket, body)
    info = cloth_multilayer_ops.run_multilayer_refit(
        [lining, jacket], body, align_mode="NONE", layer_orders=(1, 3), transfer_weights=False,
    )
    report["layers"] = info["layers"]
    inner, outer = info["layers"]
    assert (inner["fabric_preset"], inner["gsm"]) == ("SATIN_WEAVE", 119)
    assert (outer["fabric_preset"], outer["gsm"]) == ("JACKET_LEATHER", 540)
    np.testing.assert_allclose([outer["thickness_mm"], outer["friction_cloth"], outer["damping"]], [1.38, .41, .45])

    finish = dict(realistic_finish=True, color=(.34, .09, .055))
    configure(jacket, **finish)
    material = jacket.active_material
    assert material != original and jacket.material_slots[-1].material == trim
    assert material.node_tree.nodes.get("LeatherPebble")
    assert material.node_tree.nodes["Principled BSDF"].inputs["Normal"].is_linked
    configure(jacket, **finish)
    assert jacket.active_material == material
    assert settings.read_settings(jacket)[1]["gsm"] == 540

    name = jacket.name
    hardware_name = trim.name
    file = str(out / "tuned.blend")
    bpy.ops.wm.save_as_mainfile(filepath=file)
    bpy.ops.wm.open_mainfile(filepath=file, use_scripts=False)
    jacket = bpy.context.scene.objects[name]
    trim = bpy.data.materials[hardware_name]
    assert settings.read_settings(jacket)[1]["bend_scale"] == 1.4
    assert settings.motion_hem(jacket, None)[1] == 2.5
    configure(jacket, hem_support=0.)
    assert settings.motion_hem(jacket, None)[1] == 0.
    assert settings.read_settings(jacket)[1]["bend_scale"] == 1.4
    assert jacket.active_material.node_tree.nodes.get("LeatherPebble")
    configure(jacket, reset=True)
    assert settings.motion_hem(jacket, None)[1] == 1.
    assert settings.resolve_garment_fabric(jacket) == ("JACKET_LEATHER", {})
    for description, key in (("silk", "SATIN_WEAVE"), ("lightweight silk", "SILK_SATIN_88"),
                             ("sheer silk", "SILK_CHIFFON")):
        configure(jacket, fabric_label=description, **finish)
        assert settings.resolve_garment_fabric(jacket) == (key, {})
        nodes = jacket.active_material.node_tree.nodes
        assert nodes["Principled BSDF"].inputs["Tangent"].is_linked
        assert nodes["Principled BSDF"].inputs["Anisotropic Rotation"].default_value == 0.
        if key != "SILK_CHIFFON":
            assert nodes["Principled BSDF"].inputs["Normal"].links[0].from_node == nodes["SatinBundleRelief"]
            assert nodes["PBR_Bump"].inputs["Height"].links[0].from_node == nodes["SatinFloat"]
            assert nodes["FabricRough"].inputs["Value"].links[0].from_node == nodes["SatinYarns"]
            assert nodes["SatinRepeat"].inputs[1].default_value == 5.
            finish_material = jacket.active_material
            configure(jacket, fabric_label=description, **finish)
            assert jacket.active_material == finish_material
        if key == "SATIN_WEAVE":
            satin_lustre = nodes["Principled BSDF"].inputs["Anisotropic"].default_value
            satin_specular = nodes["Principled BSDF"].inputs["Specular IOR Level"].default_value
            satin_roughness = nodes["FabricRough"].inputs["To Min"].default_value
        elif key == "SILK_SATIN_88":
            assert settings.read_settings(jacket)[1]["gsm"] == 88
            assert nodes["Principled BSDF"].inputs["Anisotropic"].default_value == satin_lustre
            assert 0 < nodes["Principled BSDF"].inputs["Specular IOR Level"].default_value < satin_specular
            assert nodes["FabricRough"].inputs["To Min"].default_value > satin_roughness
        assert bool(nodes.get("ChiffonTransparency")) == (key == "SILK_CHIFFON")
        assert jacket.material_slots[-1].material == trim
    report["swatches"] = check_swatch()
    report["prop_contact"] = check_prop_contact()
    report["success"] = True


try:
    run()
finally:
    (out / "cloth-fabric.json").write_text(json.dumps(report, indent=2))
print("ANGELO_FABRIC_TEST_OK")
