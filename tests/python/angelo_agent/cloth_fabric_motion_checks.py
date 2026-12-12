# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native fabric checks shared by the clothing integration suite."""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

from unittest.mock import patch

import bpy
import numpy as np

from angelo_agent.cloth_fabric_library import resolve_fabric_physics
from angelo_agent.cloth_fabric_settings import physical_overrides, resolve_garment_fabric, save_settings
from angelo_agent.cloth_multilayer_sim import ClothLayerInput, _prepare_layer_state
from angelo_agent.deformable_bvh_bridge import NativeBvh
from angelo_agent.deformable_multilayer_bridge import solve_multilayer_native
from angelo_agent.deformable_solver_core import DeformableSimSession
from angelo_agent.deformable_solver_ops import run_deformable_simulation
from angelo_agent.garment_live_drape import LiveDrapeSession


def _drape_strip(floor, *, horizontal, bend_scale=1.0):
    """Hang a panel from its top edge or clamp two rows to fix the cantilever angle."""
    rows, cols = (7 if horizontal else 21), 5
    grid = np.arange(rows * cols).reshape(rows, cols)
    # Author at the same precision as native positions so even an exact pin check is meaningful.
    vertices = np.array([(c * .025, r * .025 if horizontal else 0., 1. if horizontal else 1. - r * .025)
                         for r, c in np.ndindex(rows, cols)], dtype=np.float32)
    tris = []
    for r, c in np.ndindex(rows - 1, cols - 1):
        a, b = grid[r, c:c + 2]
        d, e = grid[r + 1, c:c + 2]
        tris.extend(((a, b, e), (a, e, d)))
    edges = sorted({tuple(sorted((a, b))) for tri in tris for a, b in zip(tri, tri[1:] + tri[:1])})
    pinned = grid[:2 if horizontal else 1].ravel()
    weights = np.zeros(len(vertices))
    weights[pinned] = 1.
    layer = ClothLayerInput(
        "Strip", vertices, edges, tris, pin_weights=weights, fabric_preset="JACKET_LEATHER",
        fabric_overrides=physical_overrides("JACKET_LEATHER", {"bend_scale": bend_scale}),
    )
    state = _prepare_layer_state(0, layer, floor.query, variant_seed=0, self_collision=False)
    # Disable early exit at the native boundary to compare identical durations without a fallback.
    # During the initial drop, a stiffer strip can tip down farther as a unit while
    # bending less near the clamp. Compare the free tips after that transient.
    steps = 240 if horizontal else 60
    result = solve_multilayer_native([state], floor, substeps=steps, convergence_eps_m=0., enable_self_vt_ee=False)
    assert result is not None, "Missing native multilayer solver"
    (solved,), stats = result
    assert stats["substeps_run"] == steps, stats
    np.testing.assert_array_equal(solved[pinned], vertices[pinned])
    return vertices[grid], solved[grid], stats["backend"]


def check_native_drape():
    """Isolate gravitational stretch and bending from contact, mass and damping changes."""
    with NativeBvh([(-2, -2, 0), (2, -2, 0), (0, 2, 0)], [(0, 1, 2)]) as floor:
        initial, hanging, backend = _drape_strip(floor, horizontal=False)

        def length(panel):
            return np.linalg.norm(np.diff(panel, axis=0), axis=2).sum(axis=0).mean()

        extension = float(length(hanging) / length(initial) - 1.)
        assert abs(extension) < .01, extension
        drops = []
        for scale in (.3, 2.):
            initial, bent, _ = _drape_strip(floor, horizontal=True, bend_scale=scale)
            drops.append(float((initial[-1, :, 2] - bent[-1, :, 2]).mean()) * 1000.)
        assert 0 < drops[1] < drops[0], drops
        return {"backend": backend, "extension_pct": extension * 100,
                "soft_tip_drop_mm": drops[0], "stiff_tip_drop_mm": drops[1]}


def _check_material(sim, vertices, fabric):
    assert sim.native is not None and sim.enable_dat, "Expected a native DAT session"
    np.testing.assert_allclose(sim.cloth_k * sim.stiff_scale[vertices], 120 * fabric["stiffness"])
    np.testing.assert_allclose(sim.bend_k * sim.bend_scale[vertices], 18 * fabric["bend_stiffness"])
    # The same pattern must weigh the same after a change in mesh density.
    mask = np.zeros(len(sim.mass), dtype=bool)
    mask[vertices] = True
    faces = sim.tris[mask[sim.tris].all(axis=1)]
    a, b, c = sim.rest_pos[faces].transpose(1, 0, 2)
    area = 0.5 * np.linalg.norm(np.cross(b - a, c - a), axis=1).sum()
    assert area > 0 and np.all(sim.mass[vertices] > 0)
    np.testing.assert_allclose(sim.mass[vertices].sum(), area * .001 * fabric["gsm"], rtol=1e-5)


def check_motion(garment, body):
    """Inspect live and coupled bake coefficients before advancing or writing any frame."""
    preset, overrides = resolve_garment_fabric(garment)
    assert preset == "JACKET_LEATHER" and overrides
    leather = resolve_fabric_physics(preset, overrides=overrides)
    count = len(garment.data.vertices)

    def check_leather(sim):
        _check_material(sim, slice(0, count), leather)
        np.testing.assert_allclose(sim.air_damping, leather["damping"])
        np.testing.assert_allclose(sim.body_friction, leather["friction_skin"])
        np.testing.assert_allclose(sim.body_thickness, leather["clearance_mm"] * 0.001)

    live = LiveDrapeSession(garment, body)
    try:
        assert live.fabric_preset == preset and live.phys == leather
        assert live._gpu_sim is not None, "Live drape fell back to NumPy"
        check_leather(live._gpu_sim)
        report = {"live": live.engine_label, "stretch": live._gpu_sim.cloth_k, "bend": live._gpu_sim.bend_k}
    finally:
        live.close()

    # Inspect the initialized bake solver with a second, separately tuned lining.
    # Stopping at this boundary lets the real bake's finally block release the native handle.
    class Checked(Exception):
        pass

    lining_tuning = {"gsm": 117.0}
    lining_fabric = resolve_fabric_physics("SATIN_WEAVE", overrides=lining_tuning)

    def inspect(sim, **kwargs):
        assert len(sim.mass) == count + 4
        check_leather(sim)
        _check_material(sim, slice(count, None), lining_fabric)
        report.update(dat=sim.active_backend, lining_gsm=lining_fabric["gsm"])
        raise Checked

    mesh = bpy.data.meshes.new("MotionLining")
    lining = bpy.data.objects.new("MotionLining", mesh)
    try:
        mesh.from_pydata([(0, 0, 2), (0.1, 0, 2), (0.1, 0.1, 2), (0, 0.1, 2)], [], [(0, 1, 2, 3)])
        mesh.update()
        save_settings(lining, "SATIN_WEAVE", lining_tuning)
        with patch.object(DeformableSimSession, "step_frame", inspect):
            run_deformable_simulation(garment, bpy.context.scene, coupled_targets=(lining,), frames=1)
    except Checked:
        return report
    finally:
        bpy.data.objects.remove(lining, do_unlink=True)
        bpy.data.meshes.remove(mesh)
    raise AssertionError("Bake did not initialize a DAT frame")


def check_prop_contact():
    """A reflected, beveled prop crosses a sheet completely between two scene frames."""
    from angelo_agent.deformable_solver_colliders import _resolve_sim_target_and_colliders
    from angelo_agent.garment_studio_ui import _detect_body_and_garment

    context, scene = bpy.context, bpy.context.scene
    scene.frame_set(scene.frame_start)
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=16, y_subdivisions=16, size=.4, location=(0, 0, .52))
    sheet = context.object
    bpy.ops.mesh.primitive_cube_add(size=.2, location=(.6, 0, .52))
    body = context.object
    body.name = "Body, posed"
    bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 0, .47))
    prop = context.object
    prop.scale = (-.064, .06, .006)
    bevel = prop.modifiers.new("Rounded prop", "BEVEL")
    bevel.width, bevel.segments = .1, 3
    prop.keyframe_insert("location", frame=scene.frame_start)
    prop.location.z += .1
    prop.keyframe_insert("location", frame=scene.frame_start + 1)
    scene.frame_set(scene.frame_start)
    sheet.select_set(True)
    context.view_layer.objects.active = sheet
    resolve = _resolve_sim_target_and_colliders
    assert resolve(context, body_name=body.name)[-1] == [body, prop]
    body.select_set(True)
    assert _detect_body_and_garment(context.view_layer)[1] == sheet
    assert resolve(context, body_name=body.name)[-1] == [body, prop]
    assert resolve(context, collider_names=prop.name)[-1] == [prop]
    try:
        resolve(context, collider_names="Missing collision surface")
    except ValueError:
        pass
    else:
        raise AssertionError("A missing explicit collider was silently skipped")
    live = LiveDrapeSession(sheet, body, obstacles=(prop,))
    try:
        points = np.array([[0., 0., .48], [.6, 0., .64], [.064, .06, .476]])
        _, normals, distance = live.body_query(points)
        np.testing.assert_allclose(distance[:2], [.004, .02], atol=1e-6)
        assert distance[2] > 0.0001, "Live Drape ignored the bevel"
        assert normals[0, 2] > .99 and live._gpu_sim is not None
    finally:
        live.close()
    result = run_deformable_simulation(
        sheet, scene, colliders=(body, prop), frames=2, substeps=4, gravity_z=0., self_collision=False,
        bake_mode="SHAPE_KEYS", view_layer=context.view_layer,
    )
    assert result["collider_count"] == 2 and result["peak_substeps"] > 4, result
    keys = sheet.data.shape_keys.key_blocks
    points = np.array([p.co[:] for p in keys["AngeloSim_F0002"].data])
    center = points[(np.abs(points[:, :2]) < .045).all(axis=1), 2]
    assert len(center) and .056 <= center.min() < .10, center
    a, b = np.array([e.vertices[:] for e in sheet.data.edges]).T

    def lengths(key):
        x = np.array([p.co[:] for p in key.data])
        return np.linalg.norm(x[b] - x[a], axis=1)

    rest = lengths(keys[0])
    ratios = [np.max(lengths(keys[f"AngeloSim_F{i:04d}"]) / rest) for i in (1, 2)]
    assert result["peak_stretch_frame"] == scene.frame_start + int(np.argmax(ratios)), result
    np.testing.assert_allclose(result["peak_stretch_ratio"], max(ratios), atol=.0001)
    assert scene.frame_current == scene.frame_start
    _check_peak_receipt()
    return {"backend": result["compute_backend"], "min_lift_mm": float(center.min() * 1000)}


def _check_peak_receipt():
    """Exercise both operator and card reporting when strain has subsided by the final frame."""
    from angelo_agent.deformable_solver_ops import last_deformable_receipt
    from angelo_agent.garment_studio_ui import Live

    bpy.ops.mesh.primitive_plane_add(size=.25, location=(0., 0., .7))
    plane = bpy.context.object
    scene = bpy.context.scene
    scales = iter((1., 1.12, 1.02))

    def step(sim, **kwargs):
        factor = next(scales)
        sim.pos[:, 0] = factor * sim.rest_pos[:, 0]
        return {"dat_truncations": 0, "max_stretch_ratio": factor}

    with patch.object(DeformableSimSession, "step_frame", step):
        status = bpy.ops.angelo.deformable_simulate("EXEC_DEFAULT", target_name=plane.name,
                                                    frames=3, role="CLOTH", bake_mode="SHAPE_KEYS")
    assert status == {"FINISHED"}
    result = last_deformable_receipt()
    assert result["max_stretch_ratio"] == 1.02 and result["peak_stretch_ratio"] == 1.12, result
    assert result["peak_stretch_frame"] == scene.frame_start + 1
    _, _, message, _ = Live._pattern_status("dat_physics", plane, {})
    assert "1.12" in message, message
