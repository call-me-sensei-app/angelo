# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Walk/Fly navigation distance compensation (`ED_view3d_distance_set`): source & math invariants.

Verifies the fix for the Shift+` Walk/Fly Enter-confirm jump regression introduced by #166235
(where `ED_view3d_distance_set` applied `quat_to_mat3(rv3d->viewquat)` directly instead of its
inverse, causing the viewport eye to jump on enter and snap back toward the start position on
Enter/confirm).

`test_blender_walk_fly_confirm_gui.py` proves the end-to-end Shift+` -> move -> Enter confirm flow
in a real Angelo window.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import math
import unittest
from pathlib import Path

from test_native_select_through import function_bodies

ROOT = Path(__file__).resolve().parents[3]
VIEW3D_UTILS = ROOT / "source/blender/editors/space_view3d/view3d_utils.cc"


def _quat_to_mat3(q):
    """Exact replica of Blender's `quat_to_mat3` (returned as row-major 3x3 for standard M @ v)."""
    q0, q1, q2, q3 = (math.sqrt(2.0) * x for x in q)
    qda, qdb, qdc = q0 * q1, q0 * q2, q0 * q3
    qaa, qab, qac = q1 * q1, q1 * q2, q1 * q3
    qbb, qbc, qcc = q2 * q2, q2 * q3, q3 * q3
    return (
        (1.0 - qbb - qcc, -qdc + qab, qdb + qac),
        (qdc + qab, 1.0 - qaa - qcc, -qda + qbc),
        (-qdb + qac, qda + qbc, 1.0 - qaa - qbb),
    )


def _mul_m3_v3(m, v):
    return (
        m[0][0] * v[0] + m[0][1] * v[1] + m[0][2] * v[2],
        m[1][0] * v[0] + m[1][1] * v[1] + m[1][2] * v[2],
        m[2][0] * v[0] + m[2][1] * v[1] + m[2][2] * v[2],
    )


def _det_m3(m):
    a, b, c = m[0]
    d, e, f = m[1]
    g, h, i = m[2]
    return a * (e * i - f * h) - b * (d * i - f * g) + c * (d * h - e * g)


def _inv_m3(m):
    det = _det_m3(m)
    if abs(det) <= 1e-6:
        return None
    a, b, c = m[0]
    d, e, f = m[1]
    g, h, i = m[2]
    return (
        ((e * i - f * h) / det, (c * h - b * i) / det, (b * f - c * e) / det),
        ((f * g - d * i) / det, (a * i - c * g) / det, (c * d - a * f) / det),
        ((d * h - e * g) / det, (b * g - a * h) / det, (a * e - b * d) / det),
    )


def _viewmat_translation(q, ofs, dist):
    """Exact replica of `view3d_viewmatrix_set` translation column in RV3D_PERSP."""
    m = _quat_to_mat3(q)
    t = _mul_m3_v3(m, ofs)
    return (t[0], t[1], t[2] - dist)


def _eye_position(q, ofs, dist):
    """World-space eye position where `viewmat * [eye, 1]^T == [0, 0, 0, 1]^T`."""
    m_inv = _inv_m3(_quat_to_mat3(q))
    assert m_inv is not None
    back = _mul_m3_v3(m_inv, (0.0, 0.0, dist))
    return (back[0] - ofs[0], back[1] - ofs[1], back[2] - ofs[2])


def _distance_set(q, ofs, dist_old, dist_new):
    """Exact replica of fixed `ED_view3d_distance_set`."""
    tvec = (0.0, 0.0, dist_old - dist_new)
    m = _quat_to_mat3(q)
    m_inv = _inv_m3(m)
    if m_inv is not None:
        delta = _mul_m3_v3(m_inv, tvec)
    else:
        n = math.sqrt(sum(c * c for c in q))
        if n > 0.0:
            qn = (q[0] / n, -q[1] / n, -q[2] / n, -q[3] / n)
            delta = _mul_m3_v3(_quat_to_mat3(qn), tvec)
        else:
            delta = tvec
    return (ofs[0] - delta[0], ofs[1] - delta[1], ofs[2] - delta[2]), dist_new


def _vec_dist(a, b):
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)))


class View3DWalkFlyDistanceTests(unittest.TestCase):
    def test_distance_set_inverts_view_matrix_rotation(self):
        bodies = function_bodies(VIEW3D_UTILS.read_text(encoding="utf-8"))
        body = bodies["ED_view3d_distance_set"]
        self.assertIn("quat_to_mat3(mat, rv3d->viewquat);", body)
        self.assertIn("invert_m3_m3(mat_inv, mat)", body)
        self.assertIn("mul_m3_v3(mat_inv, tvec);", body)
        self.assertNotIn("mul_m3_v3(mat, tvec);", body,
                         "Applying un-inverted view rotation teleports eye on Shift+` enter and Enter confirm")
        self.assertIn("normalize_qt_qt(", body, "Singular un-normalized viewquat needs a safe fallback")

    def test_distance_set_keeps_eye_invariant_across_quaternions(self):
        quats = [
            ("default_startup", (0.7124, -0.4411, -0.2874, -0.4641)),
            ("identity", (1.0, 0.0, 0.0, 0.0)),
            ("zero_quat", (0.0, 0.0, 0.0, 0.0)),
            ("tilted_neg_w", (-0.5, 0.5, -0.5, 0.5)),
            ("unnormalized_085", tuple(x * 0.85 for x in (0.7124, -0.4411, -0.2874, -0.4641))),
            ("unnormalized_115", tuple(x * 1.15 for x in (0.7124, -0.4411, -0.2874, -0.4641))),
        ]
        ofs0 = (0.021, 0.046, -0.001)
        dist0 = 18.388
        for name, q in quats:
            with self.subTest(case=name):
                eye0 = _eye_position(q, ofs0, dist0)
                vt0 = _viewmat_translation(q, ofs0, dist0)
                ofs_walk, dist_walk = _distance_set(q, ofs0, dist0, 0.0)
                self.assertLess(_vec_dist(_eye_position(q, ofs_walk, dist_walk), eye0), 1e-12)
                self.assertLess(_vec_dist(_viewmat_translation(q, ofs_walk, dist_walk), vt0), 1e-12)

                # Simulate moving in walk/fly mode (shifting ofs and rotating view) then confirming
                ofs_moved = (ofs_walk[0] + 3.5, ofs_walk[1] - 4.2, ofs_walk[2] + 1.1)
                q_moved = (0.731, -0.508, -0.260, -0.374)
                n = math.sqrt(sum(c * c for c in q_moved))
                q_moved = tuple(c / n for c in q_moved)
                eye_moved = _eye_position(q_moved, ofs_moved, 0.0)
                ofs_final, dist_final = _distance_set(q_moved, ofs_moved, 0.0, dist0)
                self.assertEqual(dist_final, dist0)
                self.assertLess(_vec_dist(_eye_position(q_moved, ofs_final, dist_final), eye_moved), 1e-12)

    def test_singular_unnormalized_quaternion_fallback_is_finite(self):
        # s = 0.5, theta = pi -> det(quat_to_mat3(q)) == 0
        q_singular = (0.0, math.sqrt(0.5), 0.0, 0.0)
        ofs1, dist1 = _distance_set(q_singular, (1.0, 2.0, 3.0), 10.0, 0.0)
        self.assertEqual(dist1, 0.0)
        self.assertTrue(all(math.isfinite(c) for c in ofs1))


if __name__ == "__main__":
    unittest.main()
