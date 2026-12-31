# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live compiled Blender E2E & Cycles render verification for v4.1.0 Anisotropic Micro-Scratches."""

from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import tempfile

import bpy
import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = REPO_ROOT / "scripts" / "addons_core"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))


def _clear_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def _make_mesh_obj(name, *, kind="SPHERE", location=(0.0, 0.0, 0.0), mat=None):
    if kind == "PLANE":
        bpy.ops.mesh.primitive_plane_add(size=2.0, location=location)
    else:
        bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16, radius=0.5, location=location)
    obj = bpy.context.active_object
    obj.name = name
    for p in obj.data.polygons:
        p.use_smooth = True
    if mat is not None:
        obj.data.materials.append(mat)
    return obj


def _make_pbr_mat(name, *, metallic=1.0, roughness=0.06, coat_weight=0.0, transmission=0.0, thin_wall=False):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = next(n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = (0.78, 0.80, 0.84, 1.0)
    bsdf.inputs["Metallic"].default_value = metallic
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Coat Weight"].default_value = coat_weight
    bsdf.inputs["Transmission Weight"].default_value = transmission
    if "Thin Wall" in bsdf.inputs:
        bsdf.inputs["Thin Wall"].default_value = thin_wall
    return mat


def _mat_fingerprint(mat):
    from angelo_agent.studios.material_manager.signature import compute_material_signature
    return compute_material_signature(mat)


def _render_cycles_array(scene, width=96, height=96, samples=8):
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = samples
    scene.cycles.use_denoising = False
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "OPEN_EXR"
    with tempfile.TemporaryDirectory(prefix="angelo-scratches-e2e-") as td:
        out_path = str(Path(td) / "render.exr")
        scene.render.filepath = out_path
        bpy.ops.render.render(write_still=True)
        img = bpy.data.images.load(out_path, check_existing=False)
        px = np.empty(width * height * 4, dtype=np.float32)
        img.pixels.foreach_get(px)
        bpy.data.images.remove(img)
        return px.reshape(height, width, 4)[..., :3]


def _setup_studio_rig(scene, cam_loc=(0.0, 0.0, 2.6), cam_rot=(0.0, 0.0, 0.0), light_loc=(0.0, 0.0, 2.2)):
    world = bpy.data.worlds.new("TestWorld")
    world.use_nodes = True
    bg = next(n for n in world.node_tree.nodes if n.type == "BACKGROUND")
    bg.inputs["Color"].default_value = (0.01, 0.01, 0.015, 1.0)
    bg.inputs["Strength"].default_value = 0.2
    scene.world = world

    cam_data = bpy.data.cameras.new("Cam")
    cam_data.lens = 50.0
    cam_obj = bpy.data.objects.new("Cam", cam_data)
    cam_obj.location = cam_loc
    cam_obj.rotation_euler = cam_rot
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    light_data = bpy.data.lights.new("Spot", type="POINT")
    light_data.energy = 80.0
    light_data.shadow_soft_size = 0.05
    light_obj = bpy.data.objects.new("Spot", light_data)
    light_obj.location = light_loc
    scene.collection.objects.link(light_obj)


def run_all():
    from angelo_agent.studios.weathering.ops import apply_weathering_ops
    from angelo_agent.studios.weathering.props import ensure_registered
    from angelo_agent.studios.weathering.scratches_shader import (
        SCRATCH_SPLICE_PROP,
        native_scratches_node_available,
    )

    ensure_registered()
    report = {}

    # 1. Verify native compiled C++/RNA ShaderNodeTexAngeloScratches node & all 5 patterns + 8 outputs.
    _clear_scene()
    assert native_scratches_node_available(), "ShaderNodeTexAngeloScratches must be compiled in binary"
    mat_probe = _make_pbr_mat("ProbeMat")
    sc_node = mat_probe.node_tree.nodes.new("ShaderNodeTexAngeloScratches")
    expected_outs = {
        "Mask", "Anisotropic", "Tangent", "Anisotropic Rotation",
        "Roughness", "Depth Order", "Normal", "Scratch Direction",
    }
    actual_outs = {s.name for s in sc_node.outputs}
    assert expected_outs.issubset(actual_outs), f"Missing outputs: {expected_outs - actual_outs}"
    for pat in ("FINE_WIPE", "BRUSHED_FINISH", "RANDOM_HANDLING", "CIRCULAR_POLISH", "TURNED_METAL"):
        sc_node.pattern = pat
        assert sc_node.pattern == pat
    report["native_node_ok"] = True

    # 2. Cycles physical directionality test: horizontal grooves (0 deg) spread specular vertically (Y > X),
    #    vertical grooves (90 deg) spread specular horizontally (X > Y)!
    _clear_scene()
    scene = bpy.context.scene
    _setup_studio_rig(scene, cam_loc=(0.0, 0.0, 2.4), cam_rot=(0.0, 0.0, 0.0), light_loc=(0.0, 0.0, 2.2))
    mat_dir = _make_pbr_mat("BrushedPlate", metallic=1.0, roughness=0.05)
    plane = _make_mesh_obj("Plate", kind="PLANE", mat=mat_dir)

    def _lobe_xy_spread(direction_deg):
        rec = apply_weathering_ops(bpy.context, {
            "kind": "weathering_ops",
            "parameters": {
                "operation": "APPLY_SHADER",
                "target_objects": [plane.name],
                "scratches": {
                    "preset": "BRUSHED_FINISH",
                    "surface": "BASE",
                    "coordinates": "OBJECT",
                    "amount": 1.0,
                    "density": 1.0,
                    "width_m": 0.004,
                    "length_m": 0.25,
                    "direction_deg": direction_deg,
                    "spread": 0.0,
                    "curvature": 0.0,
                    "anisotropy": 0.98,
                    "roughness": 0.26,
                    "relief": 0.0,
                    "seed": 11,
                },
            },
        })
        assert rec["ok"], rec
        # Ensure scratches-only path NEVER applied rust/aging defaults!
        assert float(plane.angelo_weathering.strength) == 0.0
        assert float(plane.angelo_weathering.rust) == 0.0

        rgb = _render_cycles_array(scene, width=80, height=80, samples=10)
        lum = 0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]
        assert np.all(np.isfinite(lum)), "Non-finite render pixels!"
        # Measure luminance-weighted second moments along X (cols) vs Y (rows) around center.
        ys, xs = np.mgrid[0:lum.shape[0], 0:lum.shape[1]]
        w = np.maximum(lum - np.percentile(lum, 50), 0.0)
        wsum = float(w.sum())
        assert wsum > 1e-4, f"Render too dark for direction {direction_deg}"
        cx = float((w * xs).sum() / wsum)
        cy = float((w * ys).sum() / wsum)
        var_x = float((w * (xs - cx) ** 2).sum() / wsum)
        var_y = float((w * (ys - cy) ** 2).sum() / wsum)
        return var_x, var_y

    vx_0, vy_0 = _lobe_xy_spread(0.0)    # Horizontal groove (+X) -> vertical highlight spread (var_y > var_x)
    vx_90, vy_90 = _lobe_xy_spread(90.0)  # Vertical groove (+Y) -> horizontal highlight spread (var_x > var_y)
    assert vy_0 > vx_0 * 1.15, f"Horizontal groove must spread highlight vertically: var_x={vx_0:.2f}, var_y={vy_0:.2f}"
    assert vx_90 > vy_90 * 1.15, f"Vertical groove must spread highlight horizontally: var_x={vx_90:.2f}, var_y={vy_90:.2f}"
    report["directionality_check"] = {
        "deg_0_ratio_y_over_x": round(vy_0 / max(vx_0, 1e-6), 3),
        "deg_90_ratio_x_over_y": round(vx_90 / max(vy_90, 1e-6), 3),
    }

    # 3. Shared-material 3-object isolation + independent REMOVE(effect='SCRATCHES') + exact SHA-256 restoration.
    _clear_scene()
    shared_mat = _make_pbr_mat("SharedChrome", metallic=1.0, roughness=0.08)
    orig_fp = _mat_fingerprint(shared_mat)
    o_a = _make_mesh_obj("ObjA", location=(-1.5, 0.0, 0.0), mat=shared_mat)
    o_b = _make_mesh_obj("ObjB", location=(0.0, 0.0, 0.0), mat=shared_mat)
    o_c = _make_mesh_obj("ObjC", location=(1.5, 0.0, 0.0), mat=shared_mat)

    rec_a = apply_weathering_ops(bpy.context, {
        "kind": "weathering_ops",
        "parameters": {
            "operation": "APPLY_SHADER",
            "target_objects": [o_a.name],
            "scratches": {"preset": "CIRCULAR_POLISH", "amount": 0.4},
        },
    })
    assert rec_a["ok"], rec_a
    rec_b = apply_weathering_ops(bpy.context, {
        "kind": "weathering_ops",
        "parameters": {
            "operation": "APPLY_SHADER",
            "target_objects": [o_b.name],
            "scratches": {"preset": "CIRCULAR_POLISH", "amount": 0.9},
        },
    })
    assert rec_b["ok"], rec_b
    assert abs(o_a.angelo_weathering.scratch_amount - 0.4) < 1e-4
    assert abs(o_b.angelo_weathering.scratch_amount - 0.9) < 1e-4
    assert abs(o_c.angelo_weathering.scratch_amount - 0.0) < 1e-6
    assert SCRATCH_SPLICE_PROP in shared_mat

    # Incompatible topology on shared material refuses cleanly with WT_SHARED_MATERIAL_CONFLICT.
    rec_conflict = apply_weathering_ops(bpy.context, {
        "kind": "weathering_ops",
        "parameters": {
            "operation": "APPLY_SHADER",
            "target_objects": [o_c.name],
            "scratches": {"preset": "TURNED_METAL", "amount": 0.7},
        },
    })
    assert not rec_conflict["ok"] and rec_conflict["code"] == "WT_SHARED_MATERIAL_CONFLICT", rec_conflict

    # Removing scratches from ObjA keeps splice alive for ObjB; removing from ObjB restores exact fingerprint!
    rem_a = apply_weathering_ops(bpy.context, {
        "kind": "weathering_ops",
        "parameters": {"operation": "REMOVE", "effect": "SCRATCHES", "target_objects": [o_a.name]},
    })
    assert rem_a["ok"] and SCRATCH_SPLICE_PROP in shared_mat
    rem_b = apply_weathering_ops(bpy.context, {
        "kind": "weathering_ops",
        "parameters": {"operation": "REMOVE", "effect": "SCRATCHES", "target_objects": [o_b.name]},
    })
    assert rem_b["ok"] and SCRATCH_SPLICE_PROP not in shared_mat
    assert _mat_fingerprint(shared_mat) == orig_fp, "Material fingerprint drift after scratch REMOVE!"
    report["shared_isolation_and_restore_ok"] = True

    # 4. Honest Clearcoat refusal (default REFUSE) vs explicit ALLOW_APPROXIMATION + verbatim restore.
    _clear_scene()
    coat_mat = _make_pbr_mat("CarPaint", metallic=0.8, roughness=0.25, coat_weight=1.0)
    coat_orig_fp = _mat_fingerprint(coat_mat)
    car = _make_mesh_obj("CarHood", mat=coat_mat)

    rec_refuse = apply_weathering_ops(bpy.context, {
        "kind": "weathering_ops",
        "parameters": {
            "operation": "APPLY_SHADER",
            "target_objects": [car.name],
            "scratches": {"preset": "CLEARCOAT_SWIRLS", "surface": "COAT"},
        },
    })
    assert not rec_refuse["ok"] and rec_refuse["code"] == "WT_COAT_ANISOTROPY_UNSUPPORTED", rec_refuse

    rec_approx = apply_weathering_ops(bpy.context, {
        "kind": "weathering_ops",
        "parameters": {
            "operation": "APPLY_SHADER",
            "target_objects": [car.name],
            "scratches": {"preset": "CLEARCOAT_SWIRLS", "surface": "COAT", "fallback": "ALLOW_APPROXIMATION"},
        },
    })
    assert rec_approx["ok"], rec_approx
    sc_info = rec_approx["measured"]["targets"][0]["scratches"]
    assert sc_info["surface_resolved"] == "COAT"
    assert sc_info["true_coat_anisotropy"] is False

    rem_coat = apply_weathering_ops(bpy.context, {
        "kind": "weathering_ops",
        "parameters": {"operation": "REMOVE", "effect": "SCRATCHES", "target_objects": [car.name]},
    })
    assert rem_coat["ok"]
    assert _mat_fingerprint(coat_mat) == coat_orig_fp, "Coat approximation REMOVE did not restore original material!"
    report["coat_refusal_approx_and_restore_ok"] = True

    # 5. External RGB EXR double-angle preconversion + EEVEE honesty badge check.
    _clear_scene()
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_EEVEE"
    exr_img = bpy.data.images.new("ScratchTestRGB", width=16, height=16, alpha=True, float_buffer=True, is_data=True)
    px = np.zeros((16, 16, 4), dtype=np.float32)
    px[:, :8, 0] = 0.99  # Wrap boundary left
    px[:, 8:, 0] = 0.01  # Wrap boundary right
    px[..., 1] = 0.22    # Roughness
    px[..., 2] = 0.85    # Mask/depth
    px[..., 3] = 1.0
    exr_img.pixels.foreach_set(px.ravel())

    mat_exr = _make_pbr_mat("ExrMetal")
    sphere = _make_mesh_obj("WatchCase", mat=mat_exr)
    rec_exr = apply_weathering_ops(bpy.context, {
        "kind": "weathering_ops",
        "parameters": {
            "operation": "APPLY_SHADER",
            "target_objects": [sphere.name],
            "scratches": {
                "source": "SCRATCH_RGB",
                "image_source": exr_img.name,
                "preconvert_double_angle": True,
                "amount": 0.75,
                "relief": 0.12,
            },
        },
    })
    assert rec_exr["ok"], rec_exr
    sc_exr = rec_exr["measured"]["targets"][0]["scratches"]
    assert sc_exr["image_info"]["preconverted_double_angle"] is True
    assert sc_exr["image_info"]["wrap_hazard"] is False
    assert sc_exr["viewport_engine"] == "EEVEE"
    assert sc_exr["fidelity"] == "GLINT_PREVIEW"
    assert "WT_EEVEE_GLINT_PREVIEW" in sc_exr["warnings"]

    # INSPECT returns full structured scratches telemetry.
    insp = apply_weathering_ops(bpy.context, {
        "kind": "weathering_ops",
        "parameters": {"operation": "INSPECT", "target_objects": [sphere.name]},
    })
    assert insp["ok"] and insp["measured"]["targets"][0]["scratches"]["installed"] is True
    report["exr_double_angle_and_eevee_honesty_ok"] = True

    print(json.dumps(report, indent=2))
    print("ANGELO_ANISOTROPIC_SCRATCHES_E2E_OK")


if __name__ == "__main__":
    run_all()
