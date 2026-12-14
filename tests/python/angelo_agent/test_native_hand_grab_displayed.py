# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hand Grab's check on the mesh Blender displays (hand_grab_displayed + hand_grab_verify.measure), its millimetres
and the staged time map, off Blender: synthetic tube hands, a subdivision-like display (every vertex plus every edge's
midpoint, rest positions carried as Blender's rest_position is), displacements larger than any distance a by-position
match could bridge, thin sheets, the body itself with the solve's exemptions, and geometry from no mesh vertex.
Found by Codex r5 on fix/v2.3.0-hand-grab-clearance (a Displace after Subdivision, an open sheet at Flush, a
displaced thigh); the cases below are built from the rules, not from those scenes."""

import suite_isolation  # noqa: F401  First: never see a real provider login.

import ast
import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

from host_test_policy import required_skip

ADDON = Path(__file__).resolve().parents[3] / "scripts/addons_core"
sys.path.insert(0, str(ADDON))
sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    import numpy as np
    import hand_fixtures as F
    import hand_grab_placements as G
    from angelo_agent import (
        hand_grab_displayed as HDS, hand_grab_verdict as V, hand_grab_verify as HV, hand_prop_contact as P,
        hand_prop_settle as Z, hand_rig as H, hand_skin as S, stage_time_map as T,
    )
    from angelo_agent.program_jobs import ProgramError
    from angelo_agent.refusal_codes import RefusalError
except ImportError:
    np = F = G = HDS = V = HV = P = Z = H = S = T = ProgramError = RefusalError = None


def _hand(side="Right", roll_seed=2, **kw):
    skel = F.hand_bones(side=side, roll_seed=roll_seed, **kw).skeleton()
    (hand,) = H.set_palm_normals(H.find_hands(skel))
    skin = F.tube_skin(skel, radius=kw.get("middle", 0.06) * 0.125)
    return skel, hand, S.HandSkin(hand, skin), skin


def _subdivided(skin, hs, move=None, extra=None):
    """A Displayed like a Subdivision's: every mesh vertex and every edge's midpoint. Blender carries the ownership
    channels as it carries any float attribute: a midpoint gets the mean of its two vertices' channels. The mesh is
    at rest, so a displayed position is the rest position plus ``move(position)``. ``extra``: [(point, channels
    dict or None)] appended (None: generated geometry, ``known`` 0)."""
    basis, edges = skin.rest, skin.edges
    rest = np.concatenate([basis, 0.5 * (basis[edges[:, 0]] + basis[edges[:, 1]])])
    channels = HDS.channel_values(hs, len(basis))
    shares = {name: np.concatenate([v, 0.5 * (v[edges[:, 0]] + v[edges[:, 1]])]).astype(np.float64)
              for name, v in channels.items()}
    known = np.ones(len(rest))
    for point, given in extra or ():
        rest = np.concatenate([rest, [point]])
        for name in shares:
            shares[name] = np.concatenate([shares[name], [given.get(name, 0.0) if given else 0.0]])
        known = np.concatenate([known, [1.0 if given else 0.0]])
    points = rest + (move(rest) if move is not None else 0.0)
    return HDS.Displayed(points, None, False, "displayed", shares={hs.hand.name: shares}, known=known)


def _shift(offset):
    """A displacement of every displayed vertex by ``offset`` (a Displace after the Subdivision)."""
    return lambda rest: np.tile(offset, (len(rest), 1))


def _res(hs, mode="WRAP", digits=None):
    return {"solver": SimpleNamespace(hs=hs), "mode": mode, "contact": None,
            "digits": [{"role": d.role, "active": digits is None or d.role in digits} for d in hs.hand.digits]}


def _digit(hs, role):
    k = next(i for i, d in enumerate(hs.hand.digits) if d.role == role)
    return k, hs.skin.rest[hs.part_vertices(k)]


def _measure(res, view, surf, is_self=False, clearance=0.02):
    points, source, labels = view.hand(res["solver"].hs)
    HV.measure(res, points, source, surf, is_self, None, clearance, labels=labels)
    return res


def _identity(points):
    return HDS.Displayed(points, None, True, "evaluated mesh")


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class DisplayedMatchTests(unittest.TestCase):
    def test_every_displayed_vertex_keeps_its_part_however_far_it_is_displaced(self):
        skel, hand, hs, skin = _hand()
        _, _, n, _ = G.hand_frame(skel, hand)
        far = 6.0 * hs.finger_radius   # three times the by-position reach the old guard used
        view = _subdivided(skin, hs, _shift(n * far))
        points, _, labels = view.hand(hs)
        n0 = len(skin.rest)
        corner = labels["group"] < n0   # the mesh's own vertices among the displayed ones
        mesh_vertex = labels["group"][corner]
        local = np.full(n0, -1)
        local[hs.mesh_index] = np.arange(len(hs.mesh_index))
        # However far displaced, each of the mesh's own displayed vertices keeps exactly its part, for sure.
        owner = hs.owner[local[mesh_vertex]]
        digit_rows = labels["digit"][corner] >= 0
        self.assertTrue(np.array_equal(labels["digit"][corner][digit_rows], owner[digit_rows]))
        self.assertTrue(labels["sure"][corner][digit_rows].all())
        np.testing.assert_allclose(np.linalg.norm(points[corner] - skin.rest[mesh_vertex], axis=1), far)

    def test_displaced_into_a_prop_is_refused_away_from_it_is_missed(self):
        skel, hand, hs, skin = _hand()
        centre, along, n, across = G.hand_frame(skel, hand)
        k, index = _digit(hs, "index")
        top = float(((index - index.mean(axis=0)) @ n).max())
        r = hs.finger_radius
        # A slab just clear of the index finger on the palm-normal side: the cage is clear of it.
        box = G.box(index.mean(axis=0) + n * (top + 2.5 * r + 1.0 * r), (across, along, n), (3 * r, 3 * r, 1.0 * r))
        surf = P.PropSurface([box], strict=True)
        cage = _measure(_res(hs, digits=("index",)), _subdivided(skin, hs), surf)
        self.assertNotEqual(cage["status"], "penetrating", cage["past_clearance"])
        # Displaced 3 r toward it (a Displace after the Subdivision): the displayed finger enters it.
        shown = _measure(_res(hs, digits=("index",)), _subdivided(skin, hs, _shift(n * 3.0 * r)), surf)
        self.assertEqual(shown["status"], "penetrating")
        self.assertIn("index", [p["role"] for p in shown["past_clearance"]])
        # Touching on the cage, displaced 3 r away: the wrap reaches nothing on the displayed mesh.
        # Over the index finger only, clear of the palm and thumb (a part's depth counts every displayed point that
        # may be its, a palm point near its base too).
        reach = float(np.abs((index - index.mean(axis=0)) @ along).max())
        touch = G.box(index.mean(axis=0) + along * 0.25 * reach + n * (top + 1.01 * r), (across, along, n),
                      (1.5 * r, 0.6 * reach, 1.0 * r))
        surf = P.PropSurface([touch], strict=True)
        on_cage = _measure(_res(hs, digits=("index",)), _subdivided(skin, hs), surf)
        self.assertEqual(on_cage["contacted_digits"], ["index"])
        away = _measure(_res(hs, digits=("index",)), _subdivided(skin, hs, _shift(-n * 3.0 * r)), surf)
        self.assertEqual(away["contacted_digits"], [])
        self.assertEqual(away["status"], "missed")

    def test_a_thin_sheet_uses_the_contact_shell_on_every_read(self):
        skel, hand, hs, skin = _hand(side="Left", roll_seed=5)
        centre, along, n, across = G.hand_frame(skel, hand)
        k, index = _digit(hs, "index")
        r = hs.finger_radius
        top = index.mean(axis=0) + n * float(((index - index.mean(axis=0)) @ n).max())
        c = top + n * 0.08 * r   # the finger's top 0.08 r under an open sheet: 0.095 r inside its 0.35 r shell
        quad = np.array([c - across * 5 * r - along * 5 * r, c + across * 5 * r - along * 5 * r,
                         c + across * 5 * r + along * 5 * r, c - across * 5 * r + along * 5 * r])
        surf = P.PropSurface([(quad, np.array([[0, 1, 2], [0, 2, 3]]))], strict=True)
        for view in (_identity(skin.rest),
                     _subdivided(skin, hs)):
            res = _measure(_res(hs, digits=("index",)), view, surf, clearance=0.0)
            self.assertEqual(res["status"], "penetrating", (view.measured_on, res["digits"]))
            self.assertGreater(res["max_penetration_finger_radii"], Z.allowed_depth(0.0))

    def test_the_body_itself_keeps_the_solves_exemptions_on_every_displayed_vertex(self):
        skel, hand, hs, skin = _hand()
        centre, along, n, across = G.hand_frame(skel, hand)
        k, index = _digit(hs, "index")
        r = hs.finger_radius
        # The body: a slab the index finger rests half inside (a hand modelled against the thigh).
        body = G.box(index.mean(axis=0) - n * 1.0 * r, (across, along, n), (2 * r, 40 * r, 1.0 * r))
        surf = P.PropSurface([(body[0], body[1], True)])
        solved = P.PropContact(hs, surf, exclude_rest_inside=True)
        self.assertFalse(bool(np.all(solved.digit_self_body_mask[k])), "some index skin rests in the body")
        cage = dict(_res(hs, digits=("index",)), contact=solved)
        HV.evaluated_report(cage, skin.rest, surf, True, None, 0.02)
        identity = _identity(skin.rest)
        same = _measure(dict(_res(hs, digits=("index",)), contact=solved), identity, surf, is_self=True)
        self.assertEqual([d["depth_finger_radii"] for d in same["digits"]],
                         [d["depth_finger_radii"] for d in cage["digits"]])
        # On the mesh's own vertices the solve's masks hold exactly: pushing only the exempt vertices 2 r further
        # into the body changes nothing (a grab of the body itself is checked vertex for vertex only).
        exempt_mesh = hs.mesh_index[solved.digit_vertices[k][~solved.digit_self_body_mask[k]]]
        pushed = skin.rest.copy()
        pushed[exempt_mesh] -= n * 2.0 * r
        deeper = _measure(dict(_res(hs, digits=("index",)), contact=solved),
                          _identity(pushed), surf,
                          is_self=True)
        self.assertEqual(deeper["max_penetration_finger_radii"], same["max_penetration_finger_radii"])

    def test_region_mask_and_geometry_from_no_vertex(self):
        skel, hand, hs, skin = _hand()
        view = _subdivided(skin, hs)
        mask = view.region_mask(hs)
        n0 = len(skin.rest)
        self.assertTrue(np.array_equal(mask[:n0], np.isin(np.arange(n0), hs.mesh_index[hs.region])))
        # A vertex a node made from nothing (``known`` 0), near the hand and inside a prop: never certified.
        centre, along, n, across = G.hand_frame(skel, hand)
        k, index = _digit(hs, "index")
        r = hs.finger_radius
        spot = index.mean(axis=0) + n * 6 * r
        surf = P.PropSurface([G.box(spot, (across, along, n), (r, r, r))], strict=True)
        view = _subdivided(skin, hs, extra=[(spot, None)])
        points, _, _ = view.hand(hs)
        contact = P.PropContact(hs, surf)
        self.assertGreater(HV.unknown_inside(view, points, contact, 0.02), 0.0)
        # The same point carrying the mesh's marks (built from its vertices) is not flagged.
        view = _subdivided(skin, hs, extra=[(spot, {"d%d" % k: 1.0})])
        self.assertEqual(HV.unknown_inside(view, points, contact, 0.02), 0.0)


def _copied(skin, hs, place, extra=(), shift=None):
    """A Displayed like a stack that shows the mesh twice (a Mirror, an Array's next copy, a Solidify shell): every
    vertex at rest, then every vertex again at ``place(rest)``. A copy carries its source's channels exactly, and
    where the solve puts its source (``predicted``, the rest pose here); the hand's own copy is told by
    ``hand_grab_displayed.own_hands``, as the read tells it. ``extra``: points the skin shows besides its mesh."""
    rest = skin.rest
    channels = HDS.channel_values(hs, len(rest))
    shares = {name: np.concatenate([v, v]).astype(np.float64) for name, v in channels.items()}
    weight = np.zeros(len(rest))
    weight[hs.mesh_index] = 1.0
    points = np.concatenate([rest, place(rest)]) + (0.0 if shift is None else shift)   # a Displace after both
    predicted = np.concatenate([rest * weight[:, None]] * 2)
    weight = np.concatenate([weight, weight])
    own = HDS.own_hands(points, predicted, weight, [(hs, shares)], "Copy")
    return HDS.Displayed(points, None, False, "displayed", shares={hs.hand.name: shares}, known=np.ones(len(points)),
                         own=own, extra=np.asarray(extra, dtype=np.float64).reshape(-1, 3))


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class CopyTests(unittest.TestCase):
    """The maintainer's 2.3.0 ruling: stacks that build geometry (Mirror, Solidify, Array, Geometry Nodes) are checked,
    each displayed vertex mapped to its source; refused narrowly only where no mapping exists. Built from the rule
    (where a copy lies against where its source is predicted), not from one stack."""

    def test_a_far_copy_of_the_hand_is_the_rest_of_the_body_not_the_hand(self):
        skel, hand, hs, skin = _hand()
        centre, along, n, across = G.hand_frame(skel, hand)
        r = hs.finger_radius
        far = across * 40.0 * r   # an Array's next copy, a Mirror's other side
        view = _copied(skin, hs, lambda rest: rest + far)
        n0 = len(skin.rest)
        points, _, labels = view.hand(hs)
        self.assertTrue((labels["group"] < n0).all())   # only the hand's own copy is the hand
        mask = view.region_mask(hs)
        self.assertFalse(mask[n0:].any())   # the copy's region stays in the body's collider
        self.assertTrue(np.array_equal(mask[:n0], np.isin(np.arange(n0), hs.mesh_index[hs.region])))
        k, index = _digit(hs, "index")
        # A prop pushed into the copy's index finger: not this hand's depth (it is the rest of the body).
        inside_copy = P.PropSurface([G.box(index.mean(axis=0) + far, (across, along, n), (r, r, r))], strict=True)
        self.assertNotEqual(_measure(_res(hs, digits=("index",)), view, inside_copy)["status"], "penetrating")
        inside_own = P.PropSurface([G.box(index.mean(axis=0), (across, along, n), (r, r, r))], strict=True)
        self.assertEqual(_measure(_res(hs, digits=("index",)), view, inside_own)["status"], "penetrating")

    def test_a_displacement_past_a_finger_radius_never_loses_the_hand(self):
        """Codex stacks r1: an Array then a Displace that moves every copy 1.5 finger radii: the hand's own copy is
        still the one nearest where its source is predicted, and a prop inside it is still found."""
        skel, hand, hs, skin = _hand()
        centre, along, n, across = G.hand_frame(skel, hand)
        r = hs.finger_radius
        far, push = across * 40.0 * r, n * 1.5 * r
        view = _copied(skin, hs, lambda rest: rest + far, shift=push)
        n0 = len(skin.rest)
        groups = view.hand(hs)[2]["group"]
        self.assertTrue(len(groups) and (groups < n0).all())   # the displaced original, never the copy
        k, index = _digit(hs, "index")
        inside = P.PropSurface([G.box(index.mean(axis=0) + push, (across, along, n), (r, r, r))], strict=True)
        self.assertEqual(_measure(_res(hs, mode="RESOLVE", digits=("index",)), view, inside)["status"], "penetrating")

    def test_a_small_displacement_never_merges_an_array_copy_into_the_hand(self):
        """Codex stacks r2: Array copies 1.8 finger radii apart, then a 0.6 radii displacement against the offset: the two
        surfaces are still 1.8 radii apart, so the copy is never the hand's shell; it lies against the hand: refused."""
        skel, hand, hs, skin = _hand()
        centre, along, n, across = G.hand_frame(skel, hand)
        r = hs.finger_radius
        with self.assertRaises(HDS.Unverifiable) as caught:
            _copied(skin, hs, lambda rest: rest + across * 1.8 * r, shift=-across * 0.6 * r)   # -0.6 and +1.2 r
        self.assertEqual(caught.exception.kind, "copy")

    def test_a_mirror_plane_through_the_hand_cannot_be_told_apart_and_is_refused_by_name(self):
        skel, hand, hs, skin = _hand()
        centre, along, n, across = G.hand_frame(skel, hand)
        k, index = _digit(hs, "index")
        plane = index.mean(axis=0)   # the mirror plane crosses the index finger: copy and hand overlap
        def mirror(rest):
            return rest - 2.0 * np.outer((rest - plane) @ across, across)
        with self.assertRaises(HDS.Unverifiable) as caught:
            _copied(skin, hs, mirror)
        self.assertEqual((caught.exception.kind, caught.exception.name), ("copy", "Copy"))
        error = HV._unverifiable(caught.exception)
        self.assertIn("Copy", V.person_reason(error))
        # Mirrored about a plane well clear of the hand: checked, the hand its own copy.
        clear = plane + across * 30.0 * hs.finger_radius
        view = _copied(skin, hs, lambda rest: rest - 2.0 * np.outer((rest - clear) @ across, across))
        self.assertTrue((view.hand(hs)[2]["group"] < len(skin.rest)).all())

    def test_a_shell_within_reach_of_the_skin_is_the_hand_and_counts_for_depth(self):
        """Solidify's shell: a copy offset by a thickness under the clearance's reach is the hand's own surface."""
        skel, hand, hs, skin = _hand()
        centre, along, n, across = G.hand_frame(skel, hand)
        r = hs.finger_radius
        view = _copied(skin, hs, lambda rest: rest + n * 0.3 * r)
        n0 = len(skin.rest)
        self.assertTrue((view.hand(hs)[2]["group"] >= n0).any())
        k, index = _digit(hs, "index")
        middle = index.mean(axis=0)
        half_along = 0.6 * float(np.abs((index - middle) @ along).max())
        rel = skin.rest[hs.mesh_index] - middle
        under = (np.abs(rel @ across) < 1.5 * r) & (np.abs(rel @ along) < half_along)
        top = float((rel @ n)[under].max())   # the skin's highest point under the slab
        # A slab the skin clears by 0.1 r but the outward shell (0.3 r) enters: the shell's depth counts.
        slab = P.PropSurface([G.box(middle + n * (top + 1.1 * r), (across, along, n), (1.5 * r, half_along, r))],
                             strict=True)
        skin_only = _copied(skin, hs, lambda rest: rest - n * 40.0 * r)   # the copy far away: the skin alone
        self.assertNotEqual(_measure(_res(hs, digits=("index",)), skin_only, slab)["status"], "penetrating")
        self.assertEqual(_measure(_res(hs, digits=("index",)), view, slab)["status"], "penetrating")

    def test_what_the_skin_shows_besides_its_mesh_is_of_unknown_owner(self):
        """Instances, curves and points on the skin (a Geometry Nodes detail): near the hand inside a prop past the
        clearance they may be the hand's, so the grab is never certified."""
        skel, hand, hs, skin = _hand()
        centre, along, n, across = G.hand_frame(skel, hand)
        r = hs.finger_radius
        k, index = _digit(hs, "index")
        spot = index.mean(axis=0) + n * 6.0 * r
        surf = P.PropSurface([G.box(spot, (across, along, n), (r, r, r))], strict=True)
        bare = HDS.Displayed(skin.rest, None, True, "evaluated mesh")
        studded = HDS.Displayed(skin.rest, None, True, "evaluated mesh", extra=[spot])
        points = skin.rest[hs.mesh_index]
        contact = P.PropContact(hs, surf)
        self.assertEqual(HV.unknown_inside(bare, points, contact, 0.02), 0.0)
        self.assertGreater(HV.unknown_inside(studded, points, contact, 0.02), 0.0)
        self.assertEqual(len(studded.unknown()), 1)


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class ProvenanceTests(unittest.TestCase):
    """Codex r6-r8 (2026-12-04): ownership by nearest rest position lost sources, a fixed shell judged generated
    geometry, the body was left out of it. Rules checked on constructed cases, not on the review's examples."""

    def test_a_vertex_between_two_phalanges_counts_for_both(self):
        """Codex r8-r11: a displayed vertex Subdivision builds between a finger's proximal and distal phalanges has a
        share of each; its depth is that of both phalanges (never an interpolated ordinal's middle phalanx), it is
        still one sample of its digit (a contact check never sees it twice), and a neighbouring digit's phalanx never
        lends it one."""
        skel, hand, hs, skin = _hand()
        k_index, index = _digit(hs, "index")
        k_middle, _ = _digit(hs, "middle")
        spot = index.mean(axis=0)
        blend = {"d%d" % k_index: 0.9, "d%d" % k_middle: 0.1, "d%dp0" % k_index: 0.45, "d%dp2" % k_index: 0.45,
                 "d%dp1" % k_middle: 0.1}
        view = _subdivided(skin, hs, extra=[(spot, blend)])
        _, _, labels = view.hand(hs)
        mine = labels["group"] == len(view.points) - 1
        pairs = list(zip(labels["group"].tolist(), labels["digit"].tolist()))
        self.assertEqual(len(pairs), len(set(pairs)))   # one row per (vertex, digit) on every vertex
        self.assertEqual(sorted(labels["digit"][mine].tolist()), sorted([k_index, k_middle]))
        index_row = mine & (labels["digit"] == k_index)
        self.assertEqual(np.nonzero(labels["in_phalanx"][index_row][0])[0].tolist(), [0, 2])
        middle_row = mine & (labels["digit"] == k_middle)
        self.assertEqual(np.nonzero(labels["in_phalanx"][middle_row][0])[0].tolist(), [1])
        written = HDS.channel_values(hs, len(skin.rest))
        digit_vertices = hs.mesh_index[hs.owner == k_index]
        joints = len(hs.hand.digits[k_index].joints)
        phalanges = np.stack([written["d%dp%d" % (k_index, i)] for i in range(joints)])
        self.assertTrue(np.allclose(phalanges[:, digit_vertices].sum(axis=0), 1.0))   # one phalanx per digit vertex

    def test_a_blended_vertex_counts_for_every_part_and_contacts_for_none(self):
        """A vertex built from two fingers (fingers touching at rest under a Subdivision, an edge between them): its
        depth counts for each finger it has any share of, whichever is grabbing; contact for neither."""
        skel, hand, hs, skin = _hand()
        centre, along, n, across = G.hand_frame(skel, hand)
        r = hs.finger_radius
        k_index, index = _digit(hs, "index")
        k_middle, _ = _digit(hs, "middle")
        spot = index.mean(axis=0) + n * 4.0 * r
        blend = {"d%d" % k_index: 0.97, "d%d" % k_middle: 0.03}
        view = _subdivided(skin, hs, extra=[(spot, blend)])
        points, _, labels = view.hand(hs)
        mine = labels["group"] == len(view.points) - 1
        self.assertEqual(sorted(labels["digit"][mine].tolist()), sorted([k_index, k_middle]))
        self.assertFalse(labels["sure"][mine].any())
        box = P.PropSurface([G.box(spot, (across, along, n), (r, r, r))], strict=True)
        for role in ("index", "middle"):
            res = _measure(_res(hs, digits=(role,)), view, box)
            self.assertEqual(res["status"], "penetrating", (role, res["digits"]))
            self.assertIn(role, [p["role"] for p in res["past_clearance"]])
        # Touching, not inside: a blended vertex lends contact to neither finger.
        touch = P.PropSurface([G.box(spot + n * 1.01 * r, (across, along, n), (r, r, r))], strict=True)
        only = HDS.Displayed(np.array([spot]), None, False, "displayed", shares={hs.hand.name: {
            name: np.array([blend.get(name, 0.0)]) for name in view.shares[hs.hand.name]}}, known=np.ones(1))
        res = _measure(_res(hs, digits=("index", "middle")), only, touch)
        self.assertEqual(res["contacted_digits"], [])

    def test_unknown_geometry_uses_the_callers_shell_and_the_body(self):
        skel, hand, hs, skin = _hand(side="Left", roll_seed=5)
        centre, along, n, across = G.hand_frame(skel, hand)
        k, index = _digit(hs, "index")
        r = hs.finger_radius
        c = index.mean(axis=0) + n * (float(((index - index.mean(axis=0)) @ n).max()) + 0.5 * r)
        quad = np.array([c - across * 5 * r - along * 5 * r, c + across * 5 * r - along * 5 * r,
                         c + across * 5 * r + along * 5 * r, c - across * 5 * r + along * 5 * r])
        sheet = P.PropSurface([(quad, np.array([[0, 1, 2], [0, 2, 3]]))], strict=True)
        # Plus a generated vertex 0.3 r off the sheet, from no vertex of the mesh.
        view = _subdivided(skin, hs, extra=[(c + n * 0.3 * r, None)])
        points, _, _ = view.hand(hs)
        thin = P.PropContact(hs, sheet)
        thick = P.PropContact(hs, sheet, open_shell_thickness=1.0)
        self.assertEqual(HV.unknown_inside(view, points, thin, 0.02), 0.0)   # outside the default 0.35 r shell
        self.assertGreater(HV.unknown_inside(view, points, thick, 0.02), 0.0)   # inside the caller's 1 r shell
        body = G.box(c, (across, along, n), (2 * r, 2 * r, 2 * r))
        own = P.PropContact(hs, P.PropSurface([(body[0], body[1], True)]))
        self.assertGreater(HV.unknown_inside(view, points, own, 0.02), 0.0)   # the body itself is a collider too

    def test_one_rule_says_what_can_be_checked(self):
        """Any stack is checked on what Blender shows (the maintainer's 2.3.0 ruling: no stack class deferred); only
        what has no surface to check, or a collider of unknown shape for a grab of the body itself, is refused before
        solving, by name."""
        def obj(*mods, instance_type="NONE", systems=()):
            return SimpleNamespace(name="Body", instance_type=instance_type, particle_systems=list(systems), modifiers=[
                SimpleNamespace(name=name, type=kind, show_viewport=shown, particle_system=ps)
                for name, kind, shown, ps in mods])
        armature = ("Armature", "ARMATURE", True, None)
        for kind in ("CORRECTIVE_SMOOTH", "SUBSURF", "MULTIRES", "NODES", "MIRROR", "SOLIDIFY", "ARRAY", "BEVEL",
                     "TRIANGULATE", "MASK", "REMESH", "WELD"):
            with self.subTest(kind=kind):
                self.assertIsNone(HDS.blocker(obj(armature, ("It", kind, True, None))))
                self.assertIsNone(HDS.blocker(obj(armature, ("It", kind, True, None)), deform_only=True))
        self.assertEqual(HDS.builds(obj(armature, ("Sub", "SUBSURF", True, None), ("Twin", "MIRROR", True, None))).name,
                         "Twin")
        self.assertIsNone(HDS.builds(obj(armature, ("Sub", "SUBSURF", True, None), ("Off", "MIRROR", False, None))))
        # Object instancing on the skin stays out of 2.3.0 (maintainer ruling): refused by name for every grab.
        for deform_only in (False, True):
            self.assertEqual(HDS.blocker(obj(armature, instance_type="VERTS"), deform_only=deform_only),
                             ("instancing", "Body"))
        as_objects = SimpleNamespace(settings=SimpleNamespace(display_method="RENDER", render_type="OBJECT"))
        self.assertEqual(HDS.blocker(obj(armature, ("Scatter", "PARTICLE_SYSTEM", True, as_objects),
                                         systems=[as_objects])), ("instancing", "Scatter"))
        self.assertIsNone(HDS.blocker(obj(armature, ("Scatter", "PARTICLE_SYSTEM", False, as_objects),
                                          systems=[as_objects])))   # hidden in the viewport: nothing shown
        hair = SimpleNamespace(settings=SimpleNamespace(display_method="RENDER", render_type="PATH"))
        with self.assertRaises(HDS.Unverifiable) as caught:
            HDS.require_checkable(obj(armature, ("Fur", "PARTICLE_SYSTEM", True, hair), systems=[hair]))
        error = HV._unverifiable(caught.exception)
        self.assertEqual((error.details["blocker"], error.details["name"]), ("modifier", "Fur"))
        self.assertIn("Fur", V.person_reason(error))

    def test_the_kept_vertices_set_is_blenders_own_classification(self):
        """Every mesh modifier Blender classifies as deform-only or non-geometrical (the fork's own included: Flesh,
        found refused by the 2.3.0 film corpus scan) keeps the vertices, and nothing else does, but the documented
        exceptions."""
        import re
        root = ADDON.parents[1] / "source/blender"
        rna = (root / "makesrna/intern/rna_modifier.cc").read_text(encoding="utf-8")
        enum = dict(re.findall(r'\{eModifierType_(\w+),\s*"([A-Z_]+)"', rna))
        derived = set()
        for path in sorted((root / "modifiers/intern").glob("MOD_*.cc")):
            text = path.read_text(encoding="utf-8", errors="ignore")
            for name, body in re.findall(r"ModifierTypeInfo\s+modifierType_(\w+)\s*=\s*\{(.*?)\n\};", text, re.S):
                kind = re.search(r"ModifierTypeType::(\w+)", body)
                identifier = enum.get(name)
                if kind and kind.group(1) in ("OnlyDeform", "NonGeometrical") and identifier \
                        and not identifier.startswith("GREASE_PENCIL_"):
                    derived.add(identifier)
        self.assertIn("FLESH", derived)
        self.assertEqual(set(HDS.KEEPS_VERTICES), (derived - HDS.NOT_KEEPING) | HDS.NORMALS_ONLY)

    def test_millimetres_are_read_on_each_evaluated_frame(self):
        source = (ADDON / "angelo_agent/hand_grab_ops.py").read_text(encoding="utf-8")
        grab = next(f for f in ast.walk(ast.parse(source))
                    if isinstance(f, ast.FunctionDef) and f.name == "execute_grab")
        loop = next(node for node in ast.walk(grab) if isinstance(node, ast.For)
                    and "frame" in ast.unparse(node.target))
        inside = ast.unparse(loop)
        self.assertIn("mm_per_unit(", inside)
        self.assertLess(inside.index("frame_set("), inside.index("mm_per_unit("))
        self.assertEqual(ast.unparse(grab).count("mm_per_unit("), inside.count("mm_per_unit("))   # none outside


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class MillimetreTests(unittest.TestCase):
    @staticmethod
    def _arm(*scale):
        return SimpleNamespace(name="Armature", matrix_world=np.diag(list(scale) + [1.0]))

    def test_uneven_armature_refuses_millimetres_and_reports_at_its_largest_scale(self):
        hand = SimpleNamespace(finger_radius=0.01)
        with self.assertRaises(RefusalError) as caught:
            HV.clearance_for({"clearance_mm": 2.0}, hand, self._arm(1, 2, 4), 0.02)
        self.assertEqual(caught.exception.details["grab_status"], "uneven_scale")
        self.assertIn("apply", V.person_reason(caught.exception).lower())
        self.assertEqual(HV.clearance_for({"clearance": 0.3}, hand, self._arm(1, 2, 4), 0.3), 0.3)
        self.assertAlmostEqual(HV.mm_per_unit(1.0, self._arm(1, 2, 4)), 4000.0)
        # A rotated uniform armature is one length in every direction.
        c, s = np.cos(0.7), np.sin(0.7)
        rotated = SimpleNamespace(name="A", matrix_world=np.array([[2 * c, -2 * s, 0, 0], [2 * s, 2 * c, 0, 0],
                                                                   [0, 0, 2, 0], [0, 0, 0, 1.0]]))
        self.assertAlmostEqual(HV.clearance_for({"clearance_mm": 2.0}, hand, rotated, 0.02), 0.1)

    def test_reported_depths_are_scene_millimetres(self):
        res = {"hand": "R", "status": "penetrating", "mm_per_unit": HV.mm_per_unit(0.01, self._arm(1, 1, 1)),
               "past_clearance": [{"role": "index", "depth_finger_radii": 0.4, "depth_meters": 0.002}]}
        error = V.grab_refusal(res, 0.02)
        self.assertAlmostEqual(error.details["depth_mm"], 0.02)
        self.assertIn("index 0.02 mm", str(error))
        self.assertIn("0.02", V.person_reason(error))
        res["mm_per_unit"] = HV.mm_per_unit(1.0, self._arm(2, 2, 2))
        self.assertAlmostEqual(V.grab_refusal(res, 0.02).details["depth_mm"], 4.0)


@unittest.skipIf(T is None, required_skip("NumPy is not installed"))
class StagedTimeMapTests(unittest.TestCase):
    def test_commit_refuses_staged_keys_once_the_scene_stretches_time(self):
        scene = SimpleNamespace(render=SimpleNamespace(frame_map_old=100, frame_map_new=100))
        extras = {}
        T.check(scene, extras)   # nothing keyed: nothing to check
        T.require(extras)
        T.check(scene, extras)
        scene.render.frame_map_new = 200
        with self.assertRaises(ProgramError) as caught:
            T.check(scene, extras)
        self.assertEqual(caught.exception.code, "STALE_SETTING")
        T.check(scene, {})
        with self.assertRaises(ProgramError):
            T.check(None, extras)

    def test_staging_requires_it_and_commit_checks_it_before_writing(self):
        ops = (ADDON / "angelo_agent/hand_grab_ops.py").read_text(encoding="utf-8")
        staged = next(f for f in ast.walk(ast.parse(ops))
                      if isinstance(f, ast.FunctionDef) and f.name == "apply_staged")
        self.assertIn("HD.staged_preflight(", ast.unparse(staged))
        drive = (ADDON / "angelo_agent/hand_grab_drive.py").read_text(encoding="utf-8")
        preflight = next(f for f in ast.walk(ast.parse(drive)) if isinstance(f, ast.FunctionDef)
                         and f.name == "staged_preflight")
        self.assertIn("stage_time_map.require(context.extras)", ast.unparse(preflight))
        # Codex r13: a measured grab's animated props stand at the destination's frames too, keyed or not.
        guard = next(n for n in ast.walk(preflight) if isinstance(n, ast.If)
                     and "stage_time_map.require(context.extras)" in ast.unparse(n))
        self.assertIn("params['mode'] != 'RELEASE'", ast.unparse(guard.test))
        self.assertIn("stage_time_map.require_evaluation(", ast.unparse(preflight))
        checks = (ADDON / "angelo_agent/program_final_checks.py").read_text(encoding="utf-8")
        final = next(f for f in ast.walk(ast.parse(checks)) if isinstance(f, ast.FunctionDef)
                     and f.name == "final_checks")
        self.assertIn("stage_time_map.check(", ast.unparse(final))

    def test_the_stage_measures_at_the_destinations_frame_rate(self):
        """Codex r14-r16: a new scene starts at 24 fps; anything driven by seconds (Scene Time) at a frame of a 30 fps
        project would evaluate elsewhere. The stage takes the rate with the playhead, before its first evaluation (no
        later refresh: that would run frame handlers and re-key unkeyed edits); the grab records it and commit checks
        it."""
        def scene(fps):
            return SimpleNamespace(render=SimpleNamespace(use_simplify=False, fps=fps, fps_base=1.0))
        live, stage = scene(30), scene(24)
        with self.assertRaises(RefusalError):   # a stage at another rate is refused, never rewritten
            T.require_evaluation({}, stage, live)
        extras = {}
        T.require_evaluation(extras, scene(30), live)
        self.assertEqual(extras[T.EVALUATED]["fps"], 30)
        T.check(live, extras, scene(30))
        with self.assertRaises(ProgramError):
            T.check(scene(25), extras, scene(30))
        objects = (ADDON / "angelo_agent/program_objects.py").read_text(encoding="utf-8")
        stage = ast.unparse(next(f for f in ast.walk(ast.parse(objects)) if isinstance(f, ast.FunctionDef)
                                 and "__angelo_stage_" in ast.unparse(f) and "frame_subframe" in ast.unparse(f)))
        finish = re.search(r"\bself\.finish_stage\(stage\)", stage)
        self.assertIsNotNone(finish, "create_stage must call self.finish_stage(stage)")
        # The stage scene's own rate is set before it is finished. Where the value comes from is not read here:
        # the bound scene or its fenced timeline are both correct (review-tk-w10), and what the stage evaluates is
        # checked on a real stage by test_blender_w25_finger_collision (a 30/1.001 fps grab of a Scene Time prop,
        # which a stage at 24 fps would miss by 6.2 cm).
        for field in ("fps", "fps_base"):
            dst = re.search(rf"(?<!self\.)\bscene\.render\.{field}\b", stage)
            self.assertIsNotNone(dst, f"create_stage must assign scene.render.{field}")
            self.assertLess(dst.start(), finish.start())
        drive = (ADDON / "angelo_agent/hand_grab_drive.py").read_text(encoding="utf-8")
        self.assertNotIn("frame_set(", drive)   # no time refresh during staging

    def test_every_simplify_setting_counts_and_an_animated_one_is_refused(self):
        def scene(child, animated=()):
            curves = [SimpleNamespace(data_path=path) for path in animated]
            return SimpleNamespace(render=SimpleNamespace(use_simplify=True, simplify_subdivision=2,
                                                          simplify_child_particles=child),
                                   animation_data=SimpleNamespace(drivers=curves, action=None, nla_tracks=()))
        extras = {}
        T.require_evaluation(extras, scene(1.0), scene(1.0))
        with self.assertRaises(ProgramError):   # Codex r10: child particles that instance colliders, changed after
            T.check(scene(1.0), extras, scene(0.5))
        with self.assertRaises(RefusalError):
            T.require_evaluation({}, scene(1.0), scene(0.5))
        with self.assertRaises(RefusalError) as caught:   # one record cannot stand for every frame of a bake
            T.require_evaluation({}, scene(1.0), scene(1.0, animated=("render.simplify_subdivision",)))
        self.assertIn("render.simplify_subdivision", str(caught.exception))
        T.require_evaluation({}, scene(1.0), scene(1.0, animated=("render.fps",)))   # not a Simplify setting
        with self.assertRaises(ProgramError):
            T.check(scene(1.0, animated=("render.use_simplify",)), extras, scene(1.0))

    def test_a_simplify_curve_inside_an_nla_meta_strip_is_found(self):
        """Codex r11: Blender evaluates a meta strip's children, so their Actions animate the scene too."""
        curve = SimpleNamespace(data_path="render.simplify_subdivision")
        slot = object()
        bag = SimpleNamespace(fcurves=[curve])
        action = SimpleNamespace(layers=[SimpleNamespace(strips=[SimpleNamespace(
            channelbag=lambda s: bag if s is slot else None)])])
        child = SimpleNamespace(action=action, action_slot=slot, strips=[])
        meta = SimpleNamespace(action=None, action_slot=None, strips=[child])
        scene = SimpleNamespace(animation_data=SimpleNamespace(
            drivers=[], action=None, nla_tracks=[SimpleNamespace(strips=[meta])]))
        self.assertEqual(T.animated_settings(scene), ["render.simplify_subdivision"])

    def test_simplify_is_compared_as_it_takes_effect_live_and_on_the_stage(self):
        def scene(on, cap):
            return SimpleNamespace(render=SimpleNamespace(use_simplify=on, simplify_subdivision=cap))
        extras = {}
        T.require_evaluation(extras, scene(False, 6), scene(False, 2))   # off in both: an unused cap is no change
        T.check(scene(False, 3), extras, scene(False, 6))
        with self.assertRaises(RefusalError):
            T.require_evaluation({}, scene(False, 6), scene(True, 2))
        with self.assertRaises(ProgramError):   # the program itself turned Simplify on in its stage
            T.check(scene(False, 6), extras, scene(True, 1))
        with self.assertRaises(ProgramError):   # the live scene changed while the preview waited
            T.check(scene(True, 1), extras, scene(False, 6))

    def test_pending_hand_grab_preview_whose_frame_rate_changes_refuses_in_paired_fence_before_writes(self):
        """A pending Hand Grab preview whose live scene frame rate changes before commit refuses with STALE_SETTING
        from inside final_checks' paired_fence, after program_preimages.check_world and before any live write."""
        from contextlib import contextmanager
        from unittest.mock import patch
        from angelo_agent import (
            exact_fence, hand_grab_drive as HD, program_commit, program_context,
            program_memberships, program_preimages, program_verification, stage_routes,
        )
        self.addCleanup(exact_fence.end)

        def scene(fps):
            return SimpleNamespace(
                render=SimpleNamespace(use_simplify=False, fps=fps, fps_base=1.0,
                                       frame_map_old=100, frame_map_new=100),
                animation_data=None,
                objects=[],
            )

        live_scene, stage_scene = scene(24), scene(24)
        extras = {"preimages": [["obj:arm", "show_in_front", False]]}
        stage_ctx = SimpleNamespace(scene=stage_scene, extras=extras)
        keys_module = SimpleNamespace(
            check_time_map=lambda sc: self.assertEqual(sc.render.frame_map_old, sc.render.frame_map_new))
        with patch.object(HD, "live_scenes", return_value=[live_scene]), \
                patch.object(HD, "require_replayable"):
            HD.staged_preflight(stage_ctx, {"mode": "WRAP", "keyframe": True}, object(), (), keys_module)
        self.assertTrue(extras.get(T.KEYED))
        self.assertEqual(extras[T.EVALUATED]["fps"], 24)

        # While the preview waits, the live scene's frame rate changes from 24 fps to 30 fps.
        live_scene.render.fps = 30

        stage = SimpleNamespace(
            scene=stage_scene,
            view_layer=object(),
            binding={"writes": ["obj:arm"]},
            extras=extras,
            originals={"obj:arm": SimpleNamespace(name="Rig")},
            objects={"obj:arm": SimpleNamespace(name="Rig")},
            changes={"obj:arm": {"pose"}},
        )
        events = []
        fence_ids = {}
        window = SimpleNamespace(scene=live_scene, view_layer=SimpleNamespace(update=lambda: events.append("vl_update")))

        class Backend(program_commit.ProgramCommitMixin, program_verification.ProgramVerificationMixin):
            def __init__(self):
                self.scene = live_scene
                self.window = window
                self.mutation_started = False

            def _update_stage(self, _stage):
                events.append("update_stage")

            def check_stage(self, _stage):
                events.append("check_stage")

            def verify(self, _binding):
                events.append("verify")

            def _live_value(self, _owner, path):
                events.append("preimage_read:" + path)
                return False

        real_paired_fence = program_context.paired_fence
        real_preimages_check = program_preimages.check_world
        real_time_map_check = T.check
        real_validate_collections = program_memberships.validate_planned_collections
        real_disarm = stage_routes.disarm

        @contextmanager
        def traced_paired_fence(win, settled=None):
            with real_paired_fence(win, settled=settled):
                events.append("paired_fence:enter")
                fence_ids["paired"] = exact_fence.current()
                self.assertIsNotNone(fence_ids["paired"])
                self.assertIsNotNone(program_context._paired)
                try:
                    yield
                finally:
                    events.append("paired_fence:exit")

        def traced_preimages(backend_arg, stage_arg):
            events.append("preimages")
            fence_ids["preimages"] = (exact_fence.current(), program_context._paired is not None)
            return real_preimages_check(backend_arg, stage_arg)

        def traced_time_map(scene_arg, extras_arg, stage_scene_arg=None):
            events.append("time_map")
            fence_ids["time_map"] = (exact_fence.current(), program_context._paired is not None)
            return real_time_map_check(scene_arg, extras_arg, stage_scene_arg)

        def traced_collections(backend_arg, stage_arg):
            events.append("planned_collections")
            return real_validate_collections(backend_arg, stage_arg)

        def traced_disarm(stage_arg):
            events.append("disarm")
            return real_disarm(stage_arg)

        backend = Backend()
        backend.pending_before_apply = exact_fence.HandOff(lambda: events.append("before_apply"))
        with patch.object(program_context, "settle", return_value=False), \
                patch.object(program_context, "paired_fence", traced_paired_fence), \
                patch.object(program_preimages, "check_world", traced_preimages), \
                patch.object(T, "check", traced_time_map), \
                patch.object(program_memberships, "validate_planned_collections", traced_collections), \
                patch.object(stage_routes, "disarm", traced_disarm), \
                patch.object(program_commit, "_bpy", side_effect=AssertionError("commit must not start live writes")):
            with self.assertRaises(ProgramError) as caught:
                backend.commit(stage)

        self.assertEqual(caught.exception.code, "STALE_SETTING")
        self.assertIn("frame rate", str(caught.exception))
        self.assertEqual(events, [
            "update_stage",
            "paired_fence:enter",
            "check_stage",
            "before_apply",
            "verify",
            "preimages",
            "time_map",
            "paired_fence:exit",
        ])
        self.assertIs(fence_ids["preimages"][0], fence_ids["paired"])
        self.assertTrue(fence_ids["preimages"][1])
        self.assertIs(fence_ids["time_map"][0], fence_ids["paired"])
        self.assertTrue(fence_ids["time_map"][1])
        self.assertIsNone(backend.final_proof_ends)
        self.assertFalse(backend.mutation_started)
        self.assertIsNone(exact_fence.current())
        self.assertIsNone(program_context._paired)


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class RouteTests(unittest.TestCase):
    """Codex r9 (2026-12-04): the read-only tool and the staged route admit only what they can reproduce."""

    @staticmethod
    def _obj(*mods, systems=(), name="Body", **extra):
        return SimpleNamespace(name=name, modifiers=[SimpleNamespace(name=n, type=t, show_viewport=v,
                                                                     particle_system=ps, node_group=None)
                                                     for n, t, v, ps in mods], particle_systems=list(systems),
                               as_pointer=lambda: id(extra) + hash(name),
                               session_uid=id(extra) + hash(name), **extra)

    def test_read_only_predicts_the_armature_reading_the_mesh_and_non_geometric_modifiers_after_it(self):
        armature = ("Armature", "ARMATURE", True, None)
        def first(*mods):
            obj = self._obj(*mods)
            found = HDS.unpredicted(obj, next(m for m in obj.modifiers if m.name == "Armature"))
            return found.name if found is not None else None
        self.assertIsNone(first(armature, ("UVs", "UV_PROJECT", True, None), ("Mix", "VERTEX_WEIGHT_MIX", True, None)))
        self.assertIsNone(first(("Normals", "WEIGHTED_NORMAL", True, None), armature))
        for kind in ("FLESH", "CORRECTIVE_SMOOTH", "DISPLACE", "CLOTH", "ARMATURE"):
            with self.subTest(after=kind):
                self.assertEqual(first(armature, ("It", kind, True, None)), "It")
        # Codex r10: before the Armature a weight or data modifier changes what it deforms (both agree at rest).
        for kind in ("VERTEX_WEIGHT_MIX", "VERTEX_WEIGHT_EDIT", "VERTEX_WEIGHT_PROXIMITY", "DATA_TRANSFER", "SMOOTH"):
            with self.subTest(before=kind):
                self.assertEqual(first(("It", kind, True, None), armature), "It")
        self.assertIsNone(first(("Off", "VERTEX_WEIGHT_MIX", False, None), armature))
        self.assertTrue(HDS.PREDICTED <= HDS.KEEPS_VERTICES)
        self.assertTrue(HDS.LEAVES_DEFORM_INPUT <= HDS.PREDICTED)

    def _walking(self, reaches):
        """object_dependencies.walk replaced: ``reaches`` {object name: [objects its geometry is built from]}."""
        from unittest import mock
        def walk(obj, limit, roles=()):
            return SimpleNamespace(objects=reaches.get(obj.name, []), complete=True)
        return mock.patch("angelo_agent.object_dependencies.walk", walk)

    def test_the_staged_route_refuses_stateful_modifiers_on_what_the_geometry_is_built_from(self):
        armature = ("Armature", "ARMATURE", True, None)
        baked = self._obj(("Sim", "CLOTH", True, None), name="Baked")
        prop = self._obj(("Wrap", "SHRINKWRAP", True, None), name="Prop")
        with self._walking({"Prop": [baked]}):   # Codex r10: a Shrinkwrap prop reading a baked Cloth target
            found = HDS.staged_blocker([self._obj(armature), prop])
            self.assertEqual((found[0].name, found[1].name), ("Baked", "Sim"))
            self.assertIsNone(HDS.staged_blocker([self._obj(armature, ("Sim", "CLOTH", False, None))]))
            for kind in sorted(HDS.CACHED):
                with self.subTest(kind=kind):
                    self.assertEqual(HDS.staged_blocker([self._obj(("It", kind, True, None))])[1].name, "It")
        node = lambda idname, tree=None: SimpleNamespace(bl_idname=idname, node_tree=tree)
        group = lambda *nodes: SimpleNamespace(nodes=list(nodes), as_pointer=lambda: id(nodes),
                                               session_uid=suite_isolation.next_session_uid())
        nested = group(node("GeometryNodeGroup", group(node("GeometryNodeSimulationOutput"))))
        for tree, kept in ((nested, True), (group(node("GeometryNodeBake")), True),
                           (group(node("GeometryNodeSubdivideMesh")), False)):
            with self.subTest(tree=tree):
                modifier = SimpleNamespace(type="NODES", node_group=tree)
                self.assertEqual(HDS.stateful(modifier), kept)
        with self._walking({}):
            missing = SimpleNamespace(objects=[], complete=False)
            from unittest import mock
            with mock.patch("angelo_agent.object_dependencies.walk", lambda *a, **k: missing):
                found = HDS.staged_blocker([prop])
            self.assertEqual((found[0].name, found[1]), ("Prop", None))   # deeper than followed: not replayable

    def test_every_sampled_frame_of_a_staged_bake_is_checked_for_state(self):
        ops = (ADDON / "angelo_agent/hand_grab_ops.py").read_text(encoding="utf-8")
        grab = next(f for f in ast.walk(ast.parse(ops)) if isinstance(f, ast.FunctionDef) and f.name == "execute_grab")
        loop = next(n for n in ast.walk(grab) if isinstance(n, ast.For) and "frame_set" in ast.unparse(n))
        self.assertIn("HD.require_replayable(mesh_obj, eff_props, frame)", ast.unparse(loop))
        self.assertIn("HV.require_checkable(mesh_obj, has_self)", ast.unparse(loop))

    def test_blender_draws_an_emitter_or_instancer_itself_only_with_show_instancer_on(self):
        geometry = lambda instances: SimpleNamespace(instances_pointcloud=lambda: instances)
        def obj(show, systems=(), instance_type="NONE", instances=None, **components):
            o = SimpleNamespace(show_instancer_for_viewport=show, particle_systems=list(systems),
                                instance_type=instance_type, original=None, type="MESH")
            shown = geometry(instances)
            for kind, value in components.items():
                setattr(shown, kind, value)
            o.evaluated_get = lambda depsgraph: SimpleNamespace(evaluated_geometry=lambda: shown)
            return o
        self.assertTrue(HDS.shows_self(obj(False), None))   # nothing it instances: the flag has no effect
        self.assertTrue(HDS.shows_self(obj(True, systems=[1]), None))
        self.assertFalse(HDS.shows_self(obj(False, systems=[1]), None))   # Codex r10: Show Emitter off
        self.assertFalse(HDS.shows_self(obj(False, instance_type="VERTS"), None))
        self.assertFalse(HDS.shows_self(obj(False, instances=object()), None))   # Geometry Nodes instances
        # Codex stacks r1: a mesh whose node group also outputs a point cloud (or curves...) hides itself too.
        self.assertFalse(HDS.shows_self(obj(False, mesh=object(), pointcloud=object()), None))
        self.assertTrue(HDS.shows_self(obj(False, mesh=object()), None))   # only its own component
        quiet = SimpleNamespace(settings=SimpleNamespace(display_method="NONE", render_type="PATH"))
        self.assertEqual(HDS.blocker(self._obj(("Armature", "ARMATURE", True, None), systems=[quiet],
                                               show_instancer_for_viewport=False)), ("hidden", "Body"))

    def test_particles_are_judged_by_what_the_viewport_draws(self):
        def system(display, render):
            return SimpleNamespace(settings=SimpleNamespace(display_method=display, render_type=render))
        for display, render, drawn in (("RENDER", "PATH", True), ("DOT", "NONE", True), ("RENDER", "NONE", False),
                                       ("RENDER", "OBJECT", False), ("NONE", "PATH", False)):
            with self.subTest(display=display, render=render):
                ps = system(display, render)
                obj = self._obj(("P", "PARTICLE_SYSTEM", True, ps), systems=[ps])
                self.assertEqual(bool(HDS.drawn_particles(obj)), drawn)
        hidden = system("RENDER", "PATH")
        self.assertIsNone(HDS.drawn_particles(self._obj(("P", "PARTICLE_SYSTEM", False, hidden), systems=[hidden])))


if __name__ == "__main__":
    unittest.main()
