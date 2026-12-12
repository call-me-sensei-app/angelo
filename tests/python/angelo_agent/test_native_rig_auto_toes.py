# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Topology, weight continuity and conservative fitting on independent foot shapes."""

import suite_isolation  # noqa: F401  First, isolated provider profile.

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import rig_auto_toes as toes  # noqa: E402

UP = np.array([0., 0., 1.])


def forefoot(lengths, *, fused=False):
    """Five tubes with shared webbing, or a closed shoe with the same silhouette."""
    points, edges, caps = [], [], []
    ring, steps = 8, 20
    for k, length in enumerate(lengths):
        for i in range(steps + 1):
            start = len(points)
            u = i / steps
            for j in range(ring):
                angle = 2 * np.pi * j / ring
                radius = (0.116 if k == 0 else 0.092) * (1. - 0.5 * u ** 8)
                x = (k - 2.) * 0.23 + radius * np.cos(angle)
                points.append([x, -length * u, radius * np.sin(angle)])
                edges.append([start + j, start + (j + 1) % ring])
                if i:
                    edges.append([start + j - ring, start + j])
            if k and (fused or i <= steps // 4):
                edges.append([start + ring // 2, start - (steps + 1) * ring])
        caps.append(list(range(start, start + ring)))
    return np.array(points), np.array(edges), np.array(caps)


def fit(points, edges, side="L", rotation=np.eye(3), scale=1.0):
    ball = np.array([3., 5., 1.])
    transform = np.diag([1 if side == "L" else -1, 1, 1]) @ rotation * scale
    tip = ball + np.array([0., -1., 0.]) @ transform
    return toes.measure(ball + points @ transform, edges, ball, tip, UP @ rotation, side)


class ToeTests(unittest.TestCase):
    def test_order_length_and_normalisation(self):
        for lengths in ((1, 1.1, 1, .88, .7), (1.13, 1, .87, .77, .61), (1, 1, 1, 1, 1)):
            p, edges, caps = forefoot(lengths)
            a = 1.1
            turn = np.array([[np.cos(a), np.sin(a), 0.], [-np.sin(a), np.cos(a), 0.], [0., 0., 1.]])
            for side, scale in (("R", 100.), ("L", .01)):
                with self.subTest(side=side, lengths=lengths):
                    digits = fit(p, edges, side, turn, scale)
                    self.assertEqual(tuple(digits), ("big", "second", "middle", "fourth", "little"))
                    owner = np.full(len(p), -1)
                    for k, digit in enumerate(digits.values()):
                        self.assertEqual(len(digit.joints), 3 if k == 0 else 4)
                        self.assertTrue(np.all(np.linalg.norm(np.diff(digit.joints, axis=0), axis=1) > 0))
                        self.assertTrue((owner[digit.indices] == -1).all())
                        owner[digit.indices] = k
                        self.assertTrue((owner[caps[k]] == k).all())
                        self.assertTrue((digit.shares >= 0.).all())
                        np.testing.assert_allclose(digit.shares.sum(axis=1), 1.)
                    a, b = owner[edges.T]
                    self.assertFalse(np.any((a != b) & (a >= 0) & (b >= 0)))

    def test_reordered_vertices_and_disconnected_trim(self):
        p, edges, _ = forefoot((1., 1., .93, .84, .8))
        order = np.random.default_rng(143).permutation(len(p))
        permuted = np.vstack([p[order], p[:32] + (0, 0, .2)])
        other = np.vstack([np.argsort(order)[edges[::-1]], len(p) + edges[(edges < 32).all(axis=1)]])
        actual = fit(permuted, other)
        self.assertEqual(tuple(actual), toes.DIGITS)
        for key, ref in fit(p, edges).items():
            self.assertTrue((actual[key].indices < len(p)).all())
            np.testing.assert_allclose(actual[key].joints, ref.joints, atol=1e-8)

    def test_no_guess_on_shoes_missing_islands_or_bad_markers(self):
        for count, fused in ((5, True), (4, False), (1, False)):
            p, edges, _ = forefoot([1.] * count, fused=fused)
            self.assertEqual(fit(p, edges), {})
        p, edges, _ = forefoot([1.] * 5)
        self.assertFalse(toes.measure(p, edges, np.zeros(3), UP, UP, "L"))
        self.assertFalse(fit(p, edges[:0]))
        self.assertFalse(fit(np.zeros((toes.MAX_VERTICES + 1, 3)), edges))


if __name__ == "__main__":
    unittest.main()
