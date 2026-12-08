# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Face Expressions on a whole character and on imported meshes, without Blender (doc/angelo/face_expressions.rst,
"Finding the head"): the head found above its neck on a body with arms out, a collar and hair down its back; the
way it faces from its feet; meshes split at their seams read as one surface; authored coincident vertices kept; and
the mirror check on a mesh whose two sides differ.

The bodies are built here from boxes and rings around ``face_rig_heads``' head, at sizes and turns that vary, so no
rule fits one figure; real characters are the held-out sets' (``test_blender_face_rig.py`` and the lane's notes).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
from angelo_agent import (face_rig_facts as facts, face_rig_landmarks as landmarks, face_rig_mesh as mesh,  # noqa: E402
                          face_rig_parts as parts_mod, face_rig_section as section, face_rig_shapes as shapes,
                          face_rig_spec as spec)
import face_rig_heads as heads  # noqa: E402


def box(centre, half, cuts=1):
    """A closed box, each face a ``cuts`` x ``cuts`` grid (a limb as densely meshed as a character's)."""
    corners = np.array([[x, y, z] for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)], float) * half + centre
    faces = ((0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3))
    if cuts == 1:
        return corners, np.array([t for a, b, c, d in faces for t in ((a, b, c), (a, c, d))])
    pts, tris = [], []
    u = np.linspace(0.0, 1.0, cuts + 1)
    for a, b, c, d in faces:
        start = len(pts)
        for i in u:
            for j in u:
                pts.append(corners[a] + i * (corners[b] - corners[a]) + j * (corners[d] - corners[a]))
        for i in range(cuts):
            for j in range(cuts):
                q = start + i * (cuts + 1) + j
                tris += [(q, q + cuts + 1, q + cuts + 2), (q, q + cuts + 2, q + 1)]
    # One vertex per place: the faces share their edges, as a modelled box's do.
    unique, index = np.unique(np.round(np.array(pts), 12), axis=0, return_inverse=True)
    return unique, index.reshape(-1)[np.array(tris)]


def ring(centre, radius, z0, z1, segments=24, rows=8, sweep=2.0 * np.pi, start=0.0):
    """A tube's side (open ends), or with ``sweep`` under a turn a shell open at its sides (a curtain of hair)."""
    closed = sweep >= 2.0 * np.pi - 1e-9
    count = segments if closed else segments + 1
    angle = start + np.linspace(0.0, sweep, count, endpoint=not closed)
    z = np.linspace(z0, z1, rows)
    pts = np.array([[centre[0] + radius * np.cos(a), centre[1] + radius * np.sin(a), h] for h in z for a in angle])
    tris = []
    for r in range(rows - 1):
        for s in range(segments):
            a, b = r * count + s, r * count + (s + 1) % count
            tris += [(a, b, b + count), (a, b + count, a + count)]
    return pts, np.array(tris)


def body(size=1.0, turn=None, offset=(0.0, 0.0, 0.0), hair=True, collar=True, pose=0.0, head_turn=0.0, cuts=1):
    """(points, triangles, truth landmarks): a standing figure facing -Y, +Z up (before ``turn`` and ``offset``).
    ``pose`` (0 to 1) breaks the body's symmetry as a stance does: the right arm swings forward and up, the left leg
    steps forward, the left arm hangs; ``head_turn`` (radians, about +Z) turns the head on its shoulders, so the
    truth faces ``rotation(+Z, head_turn) @ -Y``. ``cuts`` grids each box's faces (dense limbs, as a character's)."""
    pts, tris, truth, _parts = heads.head()
    head_blocks = [(pts, tris)]
    head_blocks.append(ring((0.0, 0.0), 0.04, -0.20, -0.09))                  # The neck, into the head.
    if hair:
        head_blocks.append(ring((0.0, 0.0), 0.09, -0.45, 0.0, sweep=np.pi - 0.3, start=0.15))   # Hair down the back.
    spin = heads.rotation((0, 0, 1), head_turn)
    blocks = [(q @ spin.T, t) for q, t in head_blocks]
    truth = {k: v @ spin.T for k, v in truth.items()}
    if collar:
        blocks.append(ring((0.0, 0.0), 0.055, -0.20, -0.16))                  # A collar round the neck.
    arm_r = ((0.30 - 0.12 * pose, -0.25 * pose, -0.40 + 0.20 * pose), (0.14, 0.04, 0.04))
    arm_l = ((-0.30 + 0.09 * pose, 0.0, -0.40 - 0.10 * pose), (0.14 - 0.10 * pose, 0.04, 0.04 + 0.12 * pose))
    step = -0.12 * pose
    for part in (((0.0, 0.0, -0.45), (0.17, 0.10, 0.25)),                     # Torso,
                 arm_r, arm_l,                                                 # arms,
                 ((0.08, 0.0, -0.84), (0.05, 0.05, 0.14)), ((-0.08, step, -0.84), (0.05, 0.05, 0.14)),   # legs,
                 ((0.08, -0.05, -0.985), (0.05, 0.08, 0.015)), ((-0.08, step - 0.05, -0.985), (0.05, 0.08, 0.015))):
        blocks.append(box(np.array(part[0]), np.array(part[1]), cuts))        # feet.
    out_pts, out_tris, start = [], [], 0
    for p, t in blocks:
        out_pts.append(p)
        out_tris.append(t + start)
        start += len(p)
    p = np.concatenate(out_pts)
    turn = np.eye(3) if turn is None else turn
    place = lambda q: (np.asarray(q, float) @ turn.T) * size + np.asarray(offset)   # noqa: E731
    return place(p), np.concatenate(out_tris), {k: place(v) for k, v in truth.items()}


def split(points, triangles, chosen):
    """The chosen triangles get vertices of their own, as an importer splits a mesh along a seam."""
    points, triangles = points.copy(), triangles.copy()
    used = np.unique(triangles[chosen])
    copies = np.arange(len(points), len(points) + len(used))
    remap = np.arange(len(points))
    remap[used] = copies
    triangles[chosen] = remap[triangles[chosen]]
    return np.concatenate([points, points[used]]), triangles


TURNS = (None, heads.rotation((0, 0, 1), 1.1), heads.rotation((0, 0, 1), -2.5))


class Bodies(unittest.TestCase):
    def test_the_head_ends_at_its_neck_on_a_whole_body(self):
        for turn in TURNS:
            for size, hair, collar in ((1.0, True, True), (0.01, False, True), (180.0, True, False)):
                pts, tris, truth = body(size, turn, (3.0, -1.0, 0.5), hair, collar)
                up = np.array([0.0, 0.0, 1.0])
                b = pts @ up
                facing = turn @ np.array([0.0, -1.0, 0.0]) if turn is not None else np.array([0.0, -1.0, 0.0])
                lateral = np.cross(up, facing)
                bottom, top, (lo, hi) = section.head_span(pts @ lateral, b, pts @ facing, tris)
                chin = truth["CHIN"] @ up
                self.assertLess(bottom, chin, (turn is None, size))
                self.assertGreater(bottom, 0.5 * size + float(b.min()), (turn is None, size))   # Above the torso.
                self.assertLess(hi - lo, 0.25 * size)   # The head's width, never the arms'.
                surface = mesh.surface_samples(pts, tris)
                self.assertEqual(section.feet_forward(surface @ up, surface @ facing, top - bottom), 1)
                self.assertEqual(section.feet_forward(surface @ up, -(surface @ facing), top - bottom), -1)

    def test_markers_land_on_the_face_and_it_faces_its_feet(self):
        for turn in TURNS:
            pts, tris, truth = body(2.0, turn)
            found = landmarks.propose(pts, tris)
            facing = turn @ np.array([0.0, -1.0, 0.0]) if turn is not None else np.array([0.0, -1.0, 0.0])
            self.assertGreater(float(np.asarray(found.forward) @ facing), 0.99)
            spacing = np.linalg.norm(truth["EYE_L"] - truth["EYE_R"])
            for name in ("EYE_L", "EYE_R", "NOSE_TIP", "MOUTH_L", "MOUTH_R"):
                self.assertLess(np.linalg.norm(np.asarray(found.landmarks[name]) - truth[name]), 0.3 * spacing, name)
            spec.validate(found.landmarks)

    def test_a_head_on_its_own_still_reads_to_its_bottom(self):
        pts, tris, _truth, _parts = heads.head()
        bottom, top, _across = section.head_span(pts[:, 0], pts[:, 2], -pts[:, 1], tris)
        self.assertAlmostEqual(bottom, float(pts[:, 2].min()))
        self.assertEqual(section.feet_forward(pts[:, 2], -pts[:, 1], top - bottom), 0)


class Seams(unittest.TestCase):
    def test_a_mesh_split_at_its_seams_reads_as_one_surface(self):
        pts, tris, truth, parts = heads.head(rings=72, segments=96)
        split_pts, split_tris = split(pts, tris, pts[tris].mean(axis=1)[:, 0] > 0.0)   # Its left half apart.
        split_pts, split_tris = split(split_pts, split_tris, split_pts[split_tris].mean(axis=1)[:, 2] > 0.05)
        same = mesh.weld(split_pts)
        self.assertGreater(len(mesh.parts(len(split_pts), split_tris)), len(mesh.parts(len(pts), tris)))
        self.assertEqual(len(mesh.parts(len(split_pts), split_tris, same)), len(mesh.parts(len(pts), tris)))
        whole_same = mesh.weld(pts, share=0.0)   # The original's own coincident vertices, welded alike.
        self.assertEqual(len(mesh.open_loops(same[split_tris])), len(mesh.open_loops(whole_same[tris])))
        whole = landmarks.propose(pts, tris, forward=(0.0, -1.0, 0.0))
        seamed = landmarks.propose(split_pts, same[split_tris], forward=(0.0, -1.0, 0.0))
        self.assertEqual(whole.status, seamed.status)
        found, _radius, _lids, _notes = parts_mod.classify(split_pts, same[split_tris], spec.validate(truth), same)
        copies = same[found["EYE_L"]]
        self.assertTrue(np.isin(np.flatnonzero(np.isin(same, copies)), found["EYE_L"]).all())   # Every copy too.

    def test_authored_coincident_vertices_are_kept(self):
        pts, tris, _truth, _parts = heads.head(rings=72, segments=96)
        few = np.flatnonzero(np.abs(pts[:, 0]) < 0.004)[:20]   # A few vertices doubled, as lips split to part.
        doubled = np.concatenate([pts, pts[few]])
        self.assertTrue(np.array_equal(mesh.weld(doubled), np.arange(len(doubled))))


class Mirror(unittest.TestCase):
    def test_twins_are_compared_where_the_mesh_mirrors_itself(self):
        pts, tris, truth, _parts = heads.head(eyeballs=False)
        lock = ring((0.045, -0.11), 0.012, -0.01, 0.07, segments=32, rows=24)   # A lock of hair over the left eye.
        pts = np.concatenate([pts, lock[0]])
        tris = np.concatenate([tris, lock[1] + len(pts) - len(lock[0])])
        marks = spec.validate(truth)
        found, radius, lids, _ = parts_mod.classify(pts, tris, marks)
        out, _notes = shapes.generate(pts, marks, found, radius, lids)
        measured = facts.measure(pts, tris, out, marks)
        self.assertLess(measured["mirrors"], 1.0)
        check = next(c for c in facts.checks(measured) if c["name"] == "sides_mirror")
        self.assertTrue(check["passed"], check["detail"])


if __name__ == "__main__":
    unittest.main()
