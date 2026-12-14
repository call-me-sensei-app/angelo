# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Check continuous skirt skinning in motion, including yawed and unnamed rigs."""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))

from angelo_agent import cloth_refit_weights as weights  # noqa: E402
from angelo_agent.cloth_refit_frame import infer_body_frame  # noqa: E402
from angelo_agent.cloth_refit_orient import AvatarOrient  # noqa: E402
from host_test_policy import required_skip  # noqa: E402
from test_native_cloth_refit import _make_cylinder_garment, _make_synthetic_humanoid_cloud  # noqa: E402

try:
    import numpy as np
except ImportError:
    np = None


def _repaint(verts, edges, tris, frame, mode):
    """Exercise repaint with the closest thigh as input and capture Blender's group writes."""
    body = SimpleNamespace(modifiers=(), parent=None)
    names = [frame.bone_roles[role] for role in ("hips", "thigh_l", "thigh_r")]
    orient = frame.orient
    world = orient.from_canonical(verts)

    def sample(pt, *_args, **_kw):
        x, _, z = orient.to_canonical([pt])[0]
        return {0: 1.0} if z >= frame.z_hip else {1 if x >= frame.center_x else 2: 1.0}

    ctx = SimpleNamespace(
        body_obj=body, k_work=8, b_world=world, body_frame=frame, bone_names=names,
        bones_info=[], sample_point=sample,
        chains={"trunk": {0}, "leg_l": {1}, "leg_r": {2}, "arm_limb": set(), "arm_all": set()},
    )
    result = np.zeros((len(verts), 3))

    def group(name):
        def add(indices, weight, _mode):
            result[indices, names.index(name)] = weight
        return SimpleNamespace(add=add)

    groups = mock.MagicMock()
    groups.get.side_effect = group
    garment = SimpleNamespace(data=SimpleNamespace(vertices=verts), vertex_groups=groups)
    with mock.patch.object(weights, "mesh_world_arrays_fast", return_value=(world, edges, tris)):
        weights.repaint_garment_weights(
            body, garment, garment_world_co=world, body_ctx=ctx,
            preserve_rigid_islands=False, weight_transfer_mode=mode,
        )
    return result


def _stride(hem, skin, hip_z, offset, radius, angles):
    """Linear blend skinning and clearance to the two rotated cylindrical thighs."""
    posed = hem.copy()
    for i, angle in enumerate(angles):
        c, s = np.cos(angle), np.sin(angle)
        y, z = hem[:, 1], hem[:, 2] - hip_z
        posed[:, 1] += skin[:, 1 + i] * ((c - 1) * y + s * z)
        posed[:, 2] += skin[:, 1 + i] * (-s * y + (c - 1) * z)

    def lengths(points):
        return np.linalg.norm(points - np.roll(points, 1, axis=0), axis=1)

    samples = np.vstack((posed, (posed + np.roll(posed, 1, axis=0)) * 0.5))
    gaps = []
    for cx, angle in zip((offset, -offset), angles):
        y = np.cos(angle) * samples[:, 1] - np.sin(angle) * (samples[:, 2] - hip_z)
        gaps.append(np.min(np.hypot(samples[:, 0] - cx, y)) - radius)
    return np.max(lengths(posed) / lengths(hem)), np.ptp(posed[:, 2]), min(gaps)


class GarmentSkinningTests(unittest.TestCase):
    def test_new_modifier_inherits_matching_active_rig_only_once(self):
        class Modifiers(list):
            def new(self, name, kind):
                mod = SimpleNamespace(name=name, type=kind, use_deform_preserve_volume=False)
                self.append(mod)
                return mod

        rig = object()
        for preserve in (True, False):
            with self.subTest(preserve=preserve):
                body = SimpleNamespace(modifiers=[
                    SimpleNamespace(type="ARMATURE", object=object(), show_viewport=True,
                                    use_deform_preserve_volume=not preserve),
                    SimpleNamespace(type="ARMATURE", object=rig, show_viewport=False,
                                    use_deform_preserve_volume=not preserve),
                    SimpleNamespace(type="ARMATURE", object=rig, show_viewport=True,
                                    use_deform_preserve_volume=preserve),
                ])
                garment = SimpleNamespace(modifiers=Modifiers())
                weights._ensure_armature_modifier(garment, rig, body)
                mod = garment.modifiers[0]
                self.assertEqual(mod.use_deform_preserve_volume, preserve)
                mod.use_deform_preserve_volume = not preserve
                weights._ensure_armature_modifier(garment, rig, body)
                self.assertEqual(len(garment.modifiers), 1)
                self.assertEqual(mod.use_deform_preserve_volume, not preserve)


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class SkirtWeightsTests(unittest.TestCase):
    def test_hem_strain_and_thigh_clearance_in_opposing_steps(self):
        for h, rx, count, angles in (
            (1.74, 0.17, 120, (44, -26)),
            (1.51, 0.145, 66, (-23, 39)),
        ):
            with self.subTest(height=h, segments=count):
                frame = infer_body_frame(*_make_synthetic_humanoid_cloud(height=h, hip_rx=rx))
                v, e, t, _ = _make_cylinder_garment(h * 0.34, h * 0.63, rx * 0.8, rx * 1.5, segs=count)
                v[:, 1] *= 0.78
                metrics = []
                for mode in ("SURFACE", "GEODESIC"):
                    skin = _repaint(v, e, t, frame, mode)
                    np.testing.assert_allclose(skin.sum(axis=1), 1.0, atol=2e-6)
                    metrics.append(_stride(v[:count], skin[:count], 0.48 * h, 0.48 * rx, 0.34 * rx, np.radians(angles)))
                before, after = metrics
                self.assertLess(after[0], before[0])
                self.assertLess(after[1], before[1])
                self.assertGreater(after[2], 0.0)

    def test_rotated_pants_keep_each_leg_and_region(self):
        frame = infer_body_frame(*_make_synthetic_humanoid_cloud())
        v, e, t, _ = _make_cylinder_garment(0.25, 0.95, 0.07, 0.065)
        pair = np.vstack((v + [0.084, 0, 0], v - [0.084, 0, 0]))
        frame.orient = AvatarOrient((0, 0), 0, 1, 90.0, False)
        classify = weights.classify_garment_region
        with mock.patch.object(weights, "classify_garment_region", wraps=classify) as seen:
            skin = _repaint(pair, np.vstack((e, e + len(v))), np.vstack((t, t + len(v))), frame, "GEODESIC")
        self.assertEqual(classify(*seen.call_args.args)["region"], "PANTS")
        np.testing.assert_array_equal(skin[:len(v), 2], 0.0)
        np.testing.assert_array_equal(skin[len(v):, 1], 0.0)

    def test_only_available_leg_pairs_change_below_crotch(self):
        frame = infer_body_frame(*_make_synthetic_humanoid_cloud())
        names = [frame.bone_roles[role] for role in ("hips", "thigh_l", "thigh_r", "shin_l", "shin_r")]
        ctx = SimpleNamespace(body_frame=frame, bone_names=names)
        v, e, _, trim = _make_cylinder_garment(0.48, 0.94, 0.15, 0.24, segs=32, add_button=True)
        # Leave the two panels disconnected, as in Garment Studio before seam welding.
        e = e[(v[e[:, 0], 1] < 0) == (v[e[:, 1], 1] < 0)]
        mask = np.ones(len(v), dtype=bool)
        mask[trim] = False
        parts = np.zeros(len(v), dtype=np.int8)
        idx = np.tile([0, 1, 3, -1, -1], (len(v), 1))
        val = np.tile([0.2, 0.5, 0.3, 0.0, 0.0], (len(v), 1))
        weights._blend_skirt_weights(idx, val, v, mask, parts, e, "DRESS", ctx)
        np.testing.assert_allclose(val[:, 0], 0.2)
        np.testing.assert_allclose(val[:, 1] + val[:, 3], 0.5)
        np.testing.assert_allclose(val[:, 2] + val[:, 4], 0.3)
        np.testing.assert_allclose(val[8], [0.2, 0.25, 0.15, 0.25, 0.15])
        np.testing.assert_array_equal(val[(~mask) | (v[:, 2] >= frame.z_crotch), 3:], 0.0)


if __name__ == "__main__":
    unittest.main()
