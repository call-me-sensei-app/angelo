# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for Flesh 2.4.0 unblocks: contact-free edits, AABB culling, and newly bounded stacks."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login.

import math
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))

from angelo_agent import action_flesh_dependencies as flesh_deps  # noqa: E402
from angelo_agent import flesh_bounds  # noqa: E402
from angelo_agent import program_flesh  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402


_NEXT_UID = 100


def _uid():
    global _NEXT_UID
    _NEXT_UID += 1
    return _NEXT_UID


class _AttrDict(dict):
    pass


def _make_mesh(coords, *, area=6.0, thickness=None, rest_coords=None, shape_keys=None, polygons=1, edges=None):
    verts = [SimpleNamespace(co=tuple(c), groups=()) for c in coords]
    polys = [SimpleNamespace(area=area / max(polygons, 1)) for _ in range(polygons)]
    if edges is None:
        edges = [SimpleNamespace(vertices=(i, (i + 1) % len(coords))) for i in range(len(coords))] if len(coords) >= 2 else []
    attrs = _AttrDict()
    if thickness is not None:
        attrs["flesh_thickness"] = SimpleNamespace(
            domain="POINT",
            data_type="FLOAT",
            data=[SimpleNamespace(value=float(v)) for v in thickness],
        )
    if rest_coords is not None:
        attrs["rest_position"] = SimpleNamespace(
            domain="POINT",
            data_type="FLOAT_VECTOR",
            data=[SimpleNamespace(vector=tuple(c)) for c in rest_coords],
        )
    return SimpleNamespace(
        vertices=verts,
        edges=list(edges),
        polygons=polys,
        loops=[],
        attributes=attrs,
        shape_keys=shape_keys,
    )


def _cube_coords(half=1.0):
    return [(x, y, z) for x in (-half, half) for y in (-half, half) for z in (-half, half)]


class _Stub(SimpleNamespace):
    def __hash__(self):
        return id(self)

    def __eq__(self, other):
        return self is other


def _euler_xyz_basis(location, rotation_euler, scale):
    rx, ry, rz = rotation_euler
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    # XYZ intrinsic = Rz @ Ry @ Rx
    r00, r01, r02 = cy * cz, cz * sx * sy - cx * sz, cx * cz * sy + sx * sz
    r10, r11, r12 = cy * sz, cx * cz + sx * sy * sz, cx * sy * sz - cz * sx
    r20, r21, r22 = -sy, cy * sx, cx * cy
    sx_, sy_, sz_ = scale
    tx, ty, tz = location
    return (
        (r00 * sx_, r01 * sy_, r02 * sz_, tx),
        (r10 * sx_, r11 * sy_, r12 * sz_, ty),
        (r20 * sx_, r21 * sy_, r22 * sz_, tz),
        (0.0, 0.0, 0.0, 1.0),
    )


def _make_object(
    name,
    obj_type="MESH",
    *,
    data=None,
    location=(0.0, 0.0, 0.0),
    rotation_euler=(0.0, 0.0, 0.0),
    rotation_mode="XYZ",
    scale=(1.0, 1.0, 1.0),
    parent=None,
    parent_type="OBJECT",
    matrix_parent_inverse=None,
    modifiers=(),
    constraints=(),
    animation_data=None,
    delta_location=(0.0, 0.0, 0.0),
    delta_rotation_euler=(0.0, 0.0, 0.0),
    delta_rotation_quaternion=(1.0, 0.0, 0.0, 0.0),
    delta_scale=(1.0, 1.0, 1.0),
):
    return _Stub(
        name=name,
        type=obj_type,
        session_uid=_uid(),
        data=data,
        location=location,
        rotation_euler=rotation_euler,
        rotation_mode=rotation_mode,
        scale=scale,
        matrix_basis=_euler_xyz_basis(location, rotation_euler, scale),
        parent=parent,
        parent_type=parent_type,
        matrix_parent_inverse=matrix_parent_inverse,
        modifiers=list(modifiers),
        constraints=list(constraints),
        animation_data=animation_data,
        delta_location=delta_location,
        delta_rotation_euler=delta_rotation_euler,
        delta_rotation_quaternion=delta_rotation_quaternion,
        delta_scale=delta_scale,
    )


def _flesh_mod(
    name="Flesh",
    *,
    collection=None,
    strength=1.0,
    joint_bulge=1.0,
    joint_tighten=0.3,
    collider_influence=1.0,
    contact_bulge=1.0,
    bulge_radius=0.6,
    softness=0.3,
    show_viewport=True,
    show_render=True,
):
    return SimpleNamespace(
        name=name,
        type="FLESH",
        collection=collection,
        strength=strength,
        joint_bulge=joint_bulge,
        joint_tighten=joint_tighten,
        collider_influence=collider_influence,
        contact_bulge=contact_bulge,
        bulge_radius=bulge_radius,
        softness=softness,
        show_viewport=show_viewport,
        show_render=show_render,
    )


def _make_curve(name, splines, *, location=(0.0, 0.0, 0.0), scale=(1.0, 1.0, 1.0),
                rotation_euler=(0.0, 0.0, 0.0), modifiers=(), shape_keys=None, constraints=()):
    data = SimpleNamespace(
        splines=splines,
        shape_keys=shape_keys,
        bevel_depth=0.0,
        extrude=0.0,
        offset=0.0,
        bevel_object=None,
        taper_object=None,
        bevel_mode="ROUND",
    )
    return _make_object(
        name,
        "CURVE",
        data=data,
        location=location,
        scale=scale,
        rotation_euler=rotation_euler,
        modifiers=modifiers,
        constraints=constraints,
    )


def _collection(name, objects=(), children=()):
    return SimpleNamespace(
        name=name,
        session_uid=_uid(),
        objects=list(objects),
        children=list(children),
        library=None,
        override_library=None,
    )


class WorldMatrixTests(unittest.TestCase):
    def test_transforms_and_parent_chain(self):
        parent = _make_object("Parent", "EMPTY", location=(10.0, 0.0, 0.0),
                              rotation_euler=(0.0, 0.0, math.pi / 2.0), scale=(2.0, 2.0, 2.0))
        child = _make_object("Child", "EMPTY", location=(1.0, 0.0, 0.0), parent=parent)
        mw = flesh_bounds.world_matrix(child)
        self.assertIsNotNone(mw)
        # Child local (1,0,0) rotated +90 deg around Z -> (0,1,0), scaled x2 -> (0,2,0), + (10,0,0) = (10,2,0).
        self.assertAlmostEqual(mw[0][3], 10.0, places=6)
        self.assertAlmostEqual(mw[1][3], 2.0, places=6)
        self.assertAlmostEqual(mw[2][3], 0.0, places=6)

    def test_negative_and_non_uniform_scale_invertible(self):
        obj = _make_object("MirrorScaled", "EMPTY", scale=(-1.5, 2.0, 0.5))
        mw = flesh_bounds.world_matrix(obj)
        self.assertIsNotNone(mw)
        self.assertTrue(flesh_bounds.invertible_basis(mw))

    def test_fails_closed_on_constraints_deltas_animation_and_non_object_parent(self):
        constrained = _make_object("Constrained", "EMPTY", constraints=[SimpleNamespace(type="COPY_LOCATION")])
        self.assertIsNone(flesh_bounds.world_matrix(constrained))

        delta_obj = _make_object("Delta", "EMPTY", delta_location=(0.5, 0.0, 0.0))
        self.assertIsNone(flesh_bounds.world_matrix(delta_obj))

        animated = _make_object("Anim", "EMPTY", animation_data=SimpleNamespace(action=object(), drivers=(), nla_tracks=()))
        self.assertIsNone(flesh_bounds.world_matrix(animated))

        parent = _make_object("BoneParent", "ARMATURE")
        bone_child = _make_object("BoneChild", "EMPTY", parent=parent, parent_type="BONE")
        self.assertIsNone(flesh_bounds.world_matrix(bone_child))

        nan_obj = _make_object("NaN", "EMPTY", location=(math.nan, 0.0, 0.0))
        self.assertIsNone(flesh_bounds.world_matrix(nan_obj))

        # Parent cycle fails closed without recursion error.
        a = _make_object("A", "EMPTY")
        b = _make_object("B", "EMPTY", parent=a)
        a.parent = b
        self.assertIsNone(flesh_bounds.world_matrix(a))


class ColliderCullingTests(unittest.TestCase):
    def test_spatially_separated_colliders_cull_to_zero_even_unmeasured(self):
        mod = _flesh_mod()
        body = _make_object("Body", data=_make_mesh(_cube_coords(1.0)), modifiers=[mod])
        # Diagonal of [-1,1]^3 is ~3.464 -> post_joint + pass1 reach = 1 + 0.5*3.464 + 0.5*3.464 = 4.464.
        far = [_make_object(f"Far{i}", data=_make_mesh(_cube_coords(0.2)), location=(10.0 + i * 2.0, 0.0, 0.0))
               for i in range(25)]
        self.assertEqual(flesh_bounds.classify_flesh_colliders(body, mod, far, flesh_deps.COLLIDER_KINDS),
                         (25, 0, 0, 0))

    def test_measured_body_partial_overlap_culls_distant_colliders(self):
        mod = _flesh_mod()
        # Measured cube of side 2 with stored thickness 1.0 -> t_min = t_max = 1.0, area = 24.0.
        body = _make_object("Body", data=_make_mesh(_cube_coords(1.0), area=24.0, thickness=[1.0] * 8), modifiers=[mod])
        near = _make_object("Near", data=_make_mesh(_cube_coords(0.3)), location=(1.0, 0.0, 0.0))
        far = [_make_object(f"Far{i}", data=_make_mesh(_cube_coords(0.2)), location=(50.0 + i * 2.0, 0.0, 0.0))
               for i in range(14)]
        total, k1, kb, k3 = flesh_bounds.classify_flesh_colliders(body, mod, [near, *far], flesh_deps.COLLIDER_KINDS)
        self.assertEqual((total, k1, kb, k3), (15, 1, 1, 1))
        charge = flesh_deps.flesh_contact_checks_culled(50000, total, k1, kb, k3)
        self.assertLess(charge, 6_500_000)

    def test_unmeasured_body_with_overlap_fails_closed_for_pass3(self):
        mod = _flesh_mod()
        body = _make_object("Body", data=_make_mesh(_cube_coords(1.0)), modifiers=[mod])
        near = _make_object("Near", data=_make_mesh(_cube_coords(0.3)), location=(1.0, 0.0, 0.0))
        far = [_make_object(f"Far{i}", data=_make_mesh(_cube_coords(0.2)), location=(50.0 + i * 2.0, 0.0, 0.0))
               for i in range(9)]
        # Pass 1 still knows only 1 overlaps, but Pass 2 bulge is unbounded -> Pass 3 fails closed to total.
        self.assertEqual(flesh_bounds.classify_flesh_colliders(body, mod, [near, *far], flesh_deps.COLLIDER_KINDS),
                         (10, 1, 10, 10))

    def test_custom_rest_position_with_joints_fails_closed_for_pass3_when_overlapping(self):
        mod = _flesh_mod(strength=1.0, joint_bulge=1.0)
        body = _make_object(
            "Body",
            data=_make_mesh(_cube_coords(1.0), area=24.0, thickness=[1.0] * 8, rest_coords=_cube_coords(0.5)),
            modifiers=[mod],
        )
        near = _make_object("Near", data=_make_mesh(_cube_coords(0.3)), location=(1.0, 0.0, 0.0))
        far = _make_object("Far", data=_make_mesh(_cube_coords(0.2)), location=(50.0, 0.0, 0.0))
        # Custom rest_position can trigger deform_joints -> post-joint area is unknown -> Pass 3 fails closed.
        self.assertEqual(flesh_bounds.classify_flesh_colliders(body, mod, [near, far], flesh_deps.COLLIDER_KINDS),
                         (2, 1, 2, 2))
        # When NO collider is in Pass 1 reach, Pass 2/3 still never execute!
        self.assertEqual(flesh_bounds.classify_flesh_colliders(body, mod, [far], flesh_deps.COLLIDER_KINDS),
                         (1, 0, 0, 0))

    def test_unbounded_collider_fails_closed(self):
        mod = _flesh_mod()
        body = _make_object("Body", data=_make_mesh(_cube_coords(1.0), area=24.0, thickness=[1.0] * 8), modifiers=[mod])
        displaced = _make_object(
            "Displaced",
            data=_make_mesh(_cube_coords(0.2)),
            location=(100.0, 0.0, 0.0),
            modifiers=[SimpleNamespace(type="DISPLACE", show_viewport=True, show_render=True)],
        )
        # Unbounded collider enters k1, cannot bound Pass 2 d_max -> fails closed to (1, 1, 1, 1).
        self.assertEqual(flesh_bounds.classify_flesh_colliders(body, mod, [displaced], flesh_deps.COLLIDER_KINDS),
                         (1, 1, 1, 1))

    def test_rotated_and_negatively_scaled_body_and_collider(self):
        mod = _flesh_mod()
        body = _make_object(
            "Body",
            data=_make_mesh(_cube_coords(1.0), area=24.0, thickness=[1.0] * 8),
            location=(5.0, 0.0, 0.0),
            rotation_euler=(0.0, 0.0, math.pi / 4.0),
            scale=(-1.5, 2.0, 0.5),
            modifiers=[mod],
        )
        far = _make_object("Far", data=_make_mesh(_cube_coords(0.5)), location=(-20.0, 0.0, 0.0))
        near = _make_object("Near", data=_make_mesh(_cube_coords(0.5)), location=(5.5, 0.0, 0.0))
        self.assertEqual(flesh_bounds.classify_flesh_colliders(body, mod, [far], flesh_deps.COLLIDER_KINDS), (1, 0, 0, 0))
        self.assertEqual(flesh_bounds.classify_flesh_colliders(body, mod, [near], flesh_deps.COLLIDER_KINDS), (1, 1, 1, 1))


class NewlyBoundedStacksTests(unittest.TestCase):
    def test_propagate_modifier_box_bounded_vs_unbounded(self):
        obj = _make_object("Collider", data=_make_mesh(_cube_coords(1.0)))
        box = ((-1.0, -1.0, -1.0), (1.0, 1.0, 1.0))

        # Exact-preserving modifier keeps exact=True.
        tri = SimpleNamespace(type="TRIANGULATE")
        self.assertEqual(flesh_bounds.propagate_modifier_box(obj, tri, box, True), (box, True))

        # Local Mirror without bisect keeps exact=True; with bisect becomes exact=False.
        asym = ((0.0, 0.0, 0.0), (2.0, 1.0, 1.0))
        mir = SimpleNamespace(type="MIRROR", use_axis=(True, False, False), use_bisect_axis=(False, False, False),
                              mirror_object=None)
        self.assertEqual(flesh_bounds.propagate_modifier_box(obj, mir, asym, True),
                         (((-2.0, 0.0, 0.0), (2.0, 1.0, 1.0)), True))
        mir_bisect = SimpleNamespace(type="MIRROR", use_axis=(True, False, False), use_bisect_axis=(True, False, False),
                                     mirror_object=None)
        self.assertEqual(flesh_bounds.propagate_modifier_box(obj, mir_bisect, asym, True),
                         (((-2.0, 0.0, 0.0), (2.0, 1.0, 1.0)), False))

        # Smooth within [0, 1] stays inside AABB; factor > 1 is unbounded.
        self.assertEqual(flesh_bounds.propagate_modifier_box(obj, SimpleNamespace(type="SMOOTH", factor=0.5), box, True),
                         (box, False))
        self.assertEqual(flesh_bounds.propagate_modifier_box(obj, SimpleNamespace(type="SMOOTH", factor=1.5), box, True),
                         (None, False))

        # Displace / Solidify / Bevel return (None, False).
        for kind in ("DISPLACE", "WAVE", "SOLIDIFY", "BEVEL"):
            self.assertEqual(flesh_bounds.propagate_modifier_box(obj, SimpleNamespace(type=kind), box, True),
                             (None, False))

    def test_array_fit_length_and_fit_curve_bounds_and_refusals(self):
        obj = _make_object("Panel", data=_make_mesh(_cube_coords(0.5)))
        box = ((-0.5, -0.5, -0.5), (0.5, 0.5, 0.5))

        # FIT_LENGTH with constant offset.
        mod_const = SimpleNamespace(
            type="ARRAY", fit_type="FIT_LENGTH", fit_length=10.0, count=2,
            use_constant_offset=True, constant_offset_displace=(1.0, 0.0, 0.0),
            use_relative_offset=False, relative_offset_displace=(1.0, 0.0, 0.0),
            use_object_offset=False, offset_object=None, start_cap=None, end_cap=None,
        )
        bound = flesh_bounds.array_count_bound(obj, mod_const, box, False)
        self.assertGreaterEqual(bound, 11)
        self.assertLessEqual(bound, 13)

        # FIT_LENGTH with relative offset requires exact=True.
        mod_rel = SimpleNamespace(
            type="ARRAY", fit_type="FIT_LENGTH", fit_length=5.0, count=2,
            use_constant_offset=False, constant_offset_displace=(0.0, 0.0, 0.0),
            use_relative_offset=True, relative_offset_displace=(1.0, 0.0, 0.0),
            use_object_offset=False, offset_object=None, start_cap=None, end_cap=None,
        )
        self.assertGreaterEqual(flesh_bounds.array_count_bound(obj, mod_rel, box, True), 6)
        with self.assertRaises(RefusalError) as ctx:
            flesh_bounds.array_count_bound(obj, mod_rel, box, False)
        self.assertEqual(ctx.exception.code, "UNSUPPORTED")

        # FIT_LENGTH with tiny offset refuses LIMIT_EXCEEDED.
        mod_tiny = SimpleNamespace(**{**vars(mod_const), "constant_offset_displace": (1e-7, 0.0, 0.0)})
        with self.assertRaises(RefusalError) as ctx:
            flesh_bounds.array_count_bound(obj, mod_tiny, box, True)
        self.assertEqual(ctx.exception.code, "LIMIT_EXCEEDED")

        # FIT_LENGTH exceeding 1024 refuses LIMIT_EXCEEDED.
        mod_huge = SimpleNamespace(**{**vars(mod_const), "fit_length": 5000.0})
        with self.assertRaises(RefusalError) as ctx:
            flesh_bounds.array_count_bound(obj, mod_huge, box, True)
        self.assertEqual(ctx.exception.code, "LIMIT_EXCEEDED")

        # FIT_CURVE with Bezier and scaled curve object.
        bp0 = SimpleNamespace(co=(0.0, 0.0, 0.0), handle_left=(-1.0, 0.0, 0.0), handle_right=(1.0, 2.0, 0.0))
        bp1 = SimpleNamespace(co=(4.0, 0.0, 0.0), handle_left=(3.0, 2.0, 0.0), handle_right=(5.0, 0.0, 0.0))
        bezier_spline = SimpleNamespace(type="BEZIER", use_cyclic_u=False, bezier_points=[bp0, bp1])
        curve = _make_curve("Path", [bezier_spline], scale=(2.0, 2.0, 2.0))
        mod_curve = SimpleNamespace(
            type="ARRAY", fit_type="FIT_CURVE", fit_length=0.0, curve=curve, count=2,
            use_constant_offset=True, constant_offset_displace=(1.0, 0.0, 0.0),
            use_relative_offset=False, relative_offset_displace=(1.0, 0.0, 0.0),
            use_object_offset=False, offset_object=None, start_cap=None, end_cap=None,
        )
        curve_bound = flesh_bounds.array_count_bound(obj, mod_curve, box, True)
        self.assertGreaterEqual(curve_bound, 14)

        # FIT_CURVE with degenerate spline 0 falls back conservatively to max(fit_length, curve_len).
        degen = SimpleNamespace(type="POLY", use_cyclic_u=False, points=[SimpleNamespace(co=(0.0, 0.0, 0.0, 1.0))])
        curve_degen = _make_curve("DegenPath", [degen, bezier_spline])
        mod_degen = SimpleNamespace(**{**vars(mod_curve), "curve": curve_degen, "fit_length": 30.0})
        self.assertGreaterEqual(flesh_bounds.array_count_bound(obj, mod_degen, box, True), 31)

        # FIT_CURVE with negative NURBS weight refuses UNSUPPORTED.
        bad_nurbs = SimpleNamespace(
            type="NURBS", use_cyclic_u=False,
            points=[SimpleNamespace(co=(0.0, 0.0, 0.0, 1.0)), SimpleNamespace(co=(2.0, 0.0, 0.0, -0.5))],
        )
        mod_bad_nurbs = SimpleNamespace(**{**vars(mod_curve), "curve": _make_curve("BadNurbs", [bad_nurbs])})
        with self.assertRaises(RefusalError) as ctx:
            flesh_bounds.array_count_bound(obj, mod_bad_nurbs, box, True)
        self.assertEqual(ctx.exception.code, "UNSUPPORTED")

        # Caps refuse UNSUPPORTED.
        mod_cap = SimpleNamespace(**{**vars(mod_const), "start_cap": _make_object("Cap")})
        with self.assertRaises(RefusalError) as ctx:
            flesh_bounds.array_count_bound(obj, mod_cap, box, True)
        self.assertEqual(ctx.exception.code, "UNSUPPORTED")

    def test_voxel_remesh_after_mirror_bounded_and_after_displace_refused(self):
        mir = SimpleNamespace(type="MIRROR", use_axis=(True, False, False), use_bisect_axis=(False, False, False),
                              mirror_object=None, show_viewport=True, show_render=True)
        remesh = SimpleNamespace(type="REMESH", mode="VOXEL", voxel_size=0.5, show_viewport=True, show_render=True)
        col_ok = _make_object("MirrorRemesh", data=_make_mesh(_cube_coords(1.0)), modifiers=[mir, remesh])
        bound = flesh_deps.collider_stack_bound(
            col_ok, 24, lambda *_: 1, lambda *_: 1, 500_000, lambda: self.fail("should fit"))
        self.assertGreater(bound, 0)

        disp = SimpleNamespace(type="DISPLACE", show_viewport=True, show_render=True)
        col_bad = _make_object("DisplaceRemesh", data=_make_mesh(_cube_coords(1.0)), modifiers=[disp, remesh])
        with self.assertRaises(RefusalError) as ctx:
            flesh_deps.collider_stack_bound(col_bad, 24, lambda *_: 1, lambda *_: 1, 500_000, lambda: None)
        self.assertEqual(ctx.exception.code, "UNSUPPORTED")


class ContactFreeDetachmentsTests(unittest.TestCase):
    def setUp(self):
        self.other = _make_object("ColliderProp")
        self.child_col = _collection("Nested Colliders", objects=[self.other])
        self.collider_col = _collection("Contact", children=[self.child_col])
        self.mod = _flesh_mod("Flesh", collection=self.collider_col)
        self.body = _make_object("Body", modifiers=[self.mod])
        self.originals = {"obj:body": self.body, "obj:other": self.other}

    def _program(self, *ops, mode="APPLY", checks=()):
        return {"mode": mode, "operations": list(ops), "expected_checks": list(checks)}

    def test_allowlisted_apply_operations_are_contact_free(self):
        allowed_ops = [
            {"kind": "object_rename", "target": "obj:body", "parameters": {"name": "Renamed"}},
            {"kind": "visibility_set", "target": "obj:body", "parameters": {"hidden": True, "collection": None}},
            {"kind": "collection_link", "target": "obj:body", "parameters": {"collection": "Props", "mode": "LINK", "create": True}},
            {"kind": "material_principled", "target": "obj:body", "parameters": {"name": "Skin", "inputs": {"Base Color": [0.8, 0.5, 0.4, 1.0]}}},
            {"kind": "material_assign", "target": "obj:body", "parameters": {"material": "Skin"}},
            {"kind": "material_pbr_preset", "target": "obj:body", "parameters": {"preset": "PLASTIC_MATTE"}},
            {"kind": "node_edit", "target": "obj:body", "parameters": {"material": "Skin", "edits": [{"op": "set", "node": "Principled BSDF", "inputs": {"Roughness": 0.4}}]}},
            {"kind": "property_set", "target": "obj:body", "parameters": {"values": {"show_wire": True, "active_material.roughness": 0.4}}},
        ]
        for op in allowed_ops:
            with self.subTest(kind=op["kind"]):
                detached = program_flesh.contact_free_detachments(None, self.originals, self._program(op))
                self.assertEqual(detached, {self.body: ("Flesh",)})

    def test_preview_mode_always_requires_exact_colliders(self):
        op = {"kind": "object_rename", "target": "obj:body", "parameters": {"name": "Renamed"}}
        self.assertEqual(program_flesh.contact_free_detachments(None, self.originals, self._program(op, mode="PREVIEW")), {})

    def test_contact_dependent_ops_and_properties_fail_closed(self):
        refused_ops = [
            {"kind": "transform", "target": "obj:body", "parameters": {"location": [1.0, 0.0, 0.0]}},
            {"kind": "mesh_subdivide", "target": "obj:body", "parameters": {"face_indices": [0], "cuts": 1}},
            {"kind": "modifier_configure", "target": "obj:body", "parameters": {"type": "FLESH", "modifier": "Flesh", "settings": {"strength": 0.5}}},
            {"kind": "object_place_on_surface", "target": "obj:other", "parameters": {"surface": "obj:body"}},
            {"kind": "node_edit", "target": "obj:body", "parameters": {"modifier": "Geo", "edits": [{"op": "set", "node": "Group Input", "inputs": {}}]}},
            {"kind": "property_set", "target": "obj:body", "parameters": {"values": {"location": [1.0, 0.0, 0.0]}}},
            {"kind": "property_set", "target": "obj:body", "parameters": {"values": {"data.add_rest_position_attribute": True}}},
            {"kind": "property_set", "target": "obj:body", "parameters": {"values": {"parent": {"object": "obj:other"}}}},
        ]
        for op in refused_ops:
            with self.subTest(kind=op["kind"], params=op["parameters"]):
                self.assertEqual(program_flesh.contact_free_detachments(None, self.originals, self._program(op)), {})

    def test_collection_link_touching_collider_collections_or_moving_collider_out_fails_closed(self):
        link_root = {"kind": "collection_link", "target": "obj:other", "parameters": {"collection": "Contact", "mode": "LINK"}}
        link_child = {"kind": "collection_link", "target": "obj:other", "parameters": {"collection": "Nested Colliders", "mode": "LINK"}}
        move_out = {"kind": "collection_link", "target": "obj:other", "parameters": {"collection": "Unrelated", "mode": "MOVE", "create": True}}
        for op in (link_root, link_child, move_out):
            with self.subTest(params=op["parameters"]):
                self.assertEqual(program_flesh.contact_free_detachments(None, self.originals, self._program(op)), {})

    def test_authored_checks_evaluated_geometry_refused_metadata_allowed(self):
        rename = {"kind": "object_rename", "target": "obj:body", "parameters": {"name": "Renamed"}}
        ok_checks = [
            {"kind": "object_name", "target": "obj:body", "expected": "Renamed"},
            {"kind": "visibility", "target": "obj:body", "hidden": False},
            {"kind": "property", "target": "obj:body", "values": {"show_wire": True}},
        ]
        for chk in ok_checks:
            with self.subTest(allowed_check=chk["kind"]):
                self.assertEqual(
                    program_flesh.contact_free_detachments(None, self.originals, self._program(rename, checks=[chk])),
                    {self.body: ("Flesh",)},
                )
        bad_checks = [
            {"kind": "dimensions", "target": "obj:body", "expected": [2.0, 2.0, 2.0]},
            {"kind": "mesh_clearance", "target": "obj:body", "other": "obj:other", "minimum": 0.1},
            {"kind": "mesh_section", "target": "obj:body", "axis": "Z", "position": 0.0, "expected": [1.0, 1.0]},
            {"kind": "aim", "target": "obj:body", "point": [0.0, 0.0, 0.0]},
            {"kind": "modifier_values", "target": "obj:body", "name": "Flesh", "type": "FLESH", "values": {"strength": 1.0}},
            {"kind": "property", "target": "obj:body", "values": {"location": [0.0, 0.0, 0.0]}},
        ]
        for chk in bad_checks:
            with self.subTest(refused_check=chk["kind"]):
                self.assertEqual(
                    program_flesh.contact_free_detachments(None, self.originals, self._program(rename, checks=[chk])),
                    {},
                )

    def test_scene_flesh_evaluation_settings_write_fails_closed(self):
        rename = {"kind": "object_rename", "target": "obj:body", "parameters": {"name": "Renamed"}}
        scene_write = {"kind": "property_set", "target": "scene:0", "parameters": {"values": {"render.use_simplify": True}}}
        self.assertEqual(
            program_flesh.contact_free_detachments(None, self.originals, self._program(rename, scene_write)),
            {},
        )


class L3AuditRegressionTests(unittest.TestCase):
    """Regression suite for all v2.4.0 RC1 L3 Flesh audit findings (L3-01..L3-09, Astra & Neon)."""

    def test_l3_01_decimate_collapse_fails_closed_while_unsubdiv_and_dissolve_admit(self):
        from angelo_agent import flesh_bounds_math
        self.assertNotIn("DECIMATE", flesh_bounds_math._HULL_BOX_MODIFIERS)
        obj = _make_object("Collider", data=_make_mesh(_cube_coords(1.0)))
        box = ((-1.0, -1.0, -1.0), (1.0, 1.0, 1.0))
        self.assertEqual(
            flesh_bounds.propagate_modifier_box(obj, SimpleNamespace(type="DECIMATE", decimate_type="COLLAPSE"), box, True),
            (None, False),
        )
        self.assertEqual(
            flesh_bounds.propagate_modifier_box(obj, SimpleNamespace(type="DECIMATE"), box, True),
            (None, False),
        )
        for mode in ("UNSUBDIV", "DISSOLVE"):
            self.assertEqual(
                flesh_bounds.propagate_modifier_box(obj, SimpleNamespace(type="DECIMATE", decimate_type=mode), box, True),
                (box, False),
            )
        # Voxel Remesh after DECIMATE(COLLAPSE) must refuse UNSUPPORTED.
        remesh = SimpleNamespace(type="REMESH", mode="VOXEL", voxel_size=0.5, show_viewport=True, show_render=True)
        dec = SimpleNamespace(type="DECIMATE", decimate_type="COLLAPSE", ratio=0.5, show_viewport=True, show_render=True)
        col = _make_object("DecRemesh", data=_make_mesh(_cube_coords(1.0)), modifiers=[dec, remesh])
        with self.assertRaises(RefusalError) as ctx:
            flesh_deps.collider_stack_bound(col, 24, lambda *_: 1, lambda *_: 1, 500_000, lambda: None)
        self.assertEqual(ctx.exception.code, "UNSUPPORTED")

    def test_l3_02_mirror_and_array_merge_clear_exact_and_array_guards_float32_cancellation(self):
        # Mirror with merge_threshold able to move extremal vertex clears exact=False.
        obj = _make_object("MirCol", data=_make_mesh(_cube_coords(1.0)))
        box = ((-1.0, -1.0, -1.0), (1.0, 1.0, 1.0))
        mir_big = SimpleNamespace(
            type="MIRROR", use_axis=(True, False, False), use_bisect_axis=(False, False, False),
            mirror_object=None, use_mirror_merge=True, merge_threshold=2.5,
        )
        self.assertFalse(flesh_bounds.propagate_modifier_box(obj, mir_big, box, True)[1])
        # Astra L3-04: sheet at X=0.01 with merge distance 0.1 -> exact=False.
        sheet = ((0.01, -1.0, -1.0), (0.01, 1.0, 1.0))
        mir_sheet = SimpleNamespace(
            type="MIRROR", use_axis=(True, False, False), use_bisect_axis=(False, False, False),
            mirror_object=None, use_mirror_merge=True, merge_threshold=0.1,
        )
        self.assertFalse(flesh_bounds.propagate_modifier_box(obj, mir_sheet, sheet, True)[1])
        # Default Blender Mirror (merge_threshold=0.001) on x in [0.10, 0.60] cannot move extremum -> stays exact!
        half = ((0.10, -0.25, -0.25), (0.60, 0.25, 0.25))
        mir_default = SimpleNamespace(
            type="MIRROR", use_axis=(True, False, False), use_bisect_axis=(False, False, False),
            mirror_object=None, use_mirror_merge=True, merge_threshold=0.001,
        )
        self.assertTrue(flesh_bounds.propagate_modifier_box(obj, mir_default, half, True)[1])
        # Array with use_merge_vertices=True and merge_threshold > 0 clears exact=False.
        arr_merge = SimpleNamespace(
            type="ARRAY", fit_type="FIXED_COUNT", count=3,
            use_constant_offset=False, constant_offset_displace=(0.0, 0.0, 0.0),
            use_relative_offset=True, relative_offset_displace=(1.0, 0.0, 0.0),
            use_object_offset=False, offset_object=None, start_cap=None, end_cap=None,
            use_merge_vertices=True, merge_threshold=0.01,
        )
        self.assertFalse(flesh_bounds.propagate_modifier_box(obj, arr_merge, box, True)[1])
        arr_nomerge = SimpleNamespace(**{**vars(arr_merge), "use_merge_vertices": False})
        self.assertTrue(flesh_bounds.propagate_modifier_box(obj, arr_nomerge, box, True)[1])

        # Astra L3-03: float32 cancellation on X bounds [-1, 16777216], rv=1, cv=-16777214, fit_length=300.
        cancel_box = ((-1.0, 0.0, 0.0), (16777216.0, 1.0, 1.0))
        mod_cancel = SimpleNamespace(
            type="ARRAY", fit_type="FIT_LENGTH", fit_length=300.0, count=2,
            use_constant_offset=True, constant_offset_displace=(-16777214.0, 0.0, 0.0),
            use_relative_offset=True, relative_offset_displace=(1.0, 0.0, 0.0),
            use_object_offset=False, offset_object=None, start_cap=None, end_cap=None,
        )
        bound = flesh_bounds.array_count_bound(obj, mod_cancel, cancel_box, True)
        self.assertGreaterEqual(bound, 151)
        # Near-zero float32 cancellation (cv = -16777217 -> float64=0, float32=-2) must refuse, never return 1!
        mod_zero_cancel = SimpleNamespace(**{**vars(mod_cancel), "constant_offset_displace": (-16777217.0, 0.0, 0.0)})
        with self.assertRaises(RefusalError) as ctx:
            flesh_bounds.array_count_bound(obj, mod_zero_cancel, cancel_box, True)
        self.assertEqual(ctx.exception.code, "LIMIT_EXCEEDED")

    def test_l3_03_fit_curve_invalid_nurbs_fallback_and_blender53_spline_weight(self):
        obj = _make_object("Panel", data=_make_mesh(_cube_coords(0.5)))
        box = ((-0.5, -0.5, -0.5), (0.5, 0.5, 0.5))
        base_mod = dict(
            type="ARRAY", fit_type="FIT_CURVE", fit_length=50.0, count=2,
            use_constant_offset=True, constant_offset_displace=(1.0, 0.0, 0.0),
            use_relative_offset=False, relative_offset_displace=(1.0, 0.0, 0.0),
            use_object_offset=False, offset_object=None, start_cap=None, end_cap=None,
        )
        # 3-point NURBS with default order_u=4 -> invalid anim_path -> keeps fit_length=50.0 (>= 51 copies).
        nurbs_3pt = SimpleNamespace(
            type="NURBS", order_u=4, use_cyclic_u=False, use_bezier_u=False, use_endpoint_u=False,
            points=[SimpleNamespace(co=(i * 0.1, 0.0, 0.0), weight=1.0) for i in range(3)],
        )
        mod_3pt = SimpleNamespace(**base_mod, curve=_make_curve("Nurbs3", [nurbs_3pt]))
        self.assertGreaterEqual(flesh_bounds.array_count_bound(obj, mod_3pt, box, True), 51)
        # Astra L3-05: cyclic 4-point order-4 NURBS with Bézier knots -> 4 % 3 != 0 -> keeps fit_length=50.0.
        nurbs_cyc_bez = SimpleNamespace(
            type="NURBS", order_u=4, use_cyclic_u=True, use_bezier_u=True, use_endpoint_u=False,
            points=[SimpleNamespace(co=(i * 0.1, 0.0, 0.0), weight=1.0) for i in range(4)],
        )
        mod_cb = SimpleNamespace(**base_mod, curve=_make_curve("NurbsCycBez", [nurbs_cyc_bez]))
        self.assertGreaterEqual(flesh_bounds.array_count_bound(obj, mod_cb, box, True), 51)
        # Valid 4-point non-bezier NURBS uses curve_len (~0.3 -> <= 3 copies).
        nurbs_valid = SimpleNamespace(
            type="NURBS", order_u=4, use_cyclic_u=False, use_bezier_u=False, use_endpoint_u=False,
            points=[SimpleNamespace(co=(i * 0.1, 0.0, 0.0), weight=1.0) for i in range(4)],
        )
        mod_ok = SimpleNamespace(**base_mod, curve=_make_curve("NurbsOk", [nurbs_valid]))
        self.assertLessEqual(flesh_bounds.array_count_bound(obj, mod_ok, box, True), 4)
        # Astra L3-02: Blender 5.3 3-float SplinePoint.co + negative/zero/NaN pt.weight fails closed in BOTH bounds!
        for bad_w in (-0.9, 0.0, math.nan):
            bad_sp = SimpleNamespace(
                type="NURBS", order_u=3, use_cyclic_u=False,
                points=[SimpleNamespace(co=(0.0, 0.0, 0.0), weight=1.0),
                        SimpleNamespace(co=(1.0, 1.0, 0.0), weight=bad_w),
                        SimpleNamespace(co=(2.0, 0.0, 0.0), weight=1.0)],
            )
            bad_curve = _make_curve("BadWeight53", [bad_sp])
            self.assertIsNone(flesh_bounds.plain_curve_or_surface_local_box(bad_curve))
            self.assertIsNone(flesh_bounds.curve_path_length_bound(bad_curve))
        # 3-float NURBS point without .weight attribute fails closed.
        missing_w = SimpleNamespace(type="NURBS", order_u=2, points=[SimpleNamespace(co=(0.0, 0.0, 0.0)),
                                                                     SimpleNamespace(co=(1.0, 0.0, 0.0))])
        self.assertIsNone(flesh_bounds.plain_curve_or_surface_local_box(_make_curve("NoWeight", [missing_w])))

    def test_l3_04_armature_fk_fails_closed_on_non_deform_bone_ik_or_spline_ik(self):
        ident = ((1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1))
        upper = SimpleNamespace(name="Upper", use_deform=True, parent=None, matrix_local=ident)
        tip = SimpleNamespace(name="IK_Tip", use_deform=False, parent=upper, matrix_local=ident)
        for kind in ("IK", "SPLINE_IK"):
            ik_con = SimpleNamespace(type=kind, enabled=True, mute=False, influence=1.0)
            pb_upper = SimpleNamespace(name="Upper", constraints=[], matrix_basis=ident)
            pb_tip = SimpleNamespace(name="IK_Tip", constraints=[ik_con], matrix_basis=ident)
            arm = _make_object("Rig", "ARMATURE", data=SimpleNamespace(bones=[upper, tip], pose_position="POSE"))
            arm.pose = SimpleNamespace(bones={"Upper": pb_upper, "IK_Tip": pb_tip})
            self.assertIsNone(flesh_bounds._armature_fk_matrices(arm))
            # Muted or 0-influence IK on non-deform tip does not block FK proof.
            ik_con.mute = True
            self.assertIsNotNone(flesh_bounds._armature_fk_matrices(arm))
            ik_con.mute, ik_con.influence = False, 0.0
            self.assertIsNotNone(flesh_bounds._armature_fk_matrices(arm))

    def test_l3_05_world_matrix_fails_closed_on_rigid_body_and_curve_path_parent(self):
        rb_obj = _make_object("Falling", "MESH")
        rb_obj.rigid_body = SimpleNamespace(type="ACTIVE")
        self.assertIsNone(flesh_bounds.world_matrix(rb_obj))

        curve_path = _make_curve("Rail", [])
        curve_path.data.use_path = True
        child_on_path = _make_object("Rider", "MESH", parent=curve_path, parent_type="OBJECT")
        self.assertIsNone(flesh_bounds.world_matrix(child_on_path))
        curve_path.data.use_path = False
        self.assertIsNotNone(flesh_bounds.world_matrix(child_on_path))

    def test_l3_06_and_l3_09_reverse_deps_undeclared_intermediates_bpy_error_and_rebind(self):
        from unittest import mock
        from angelo_agent import program_flesh_contact
        from angelo_agent.program_jobs import ProgramError

        col = _collection("Contact")
        body = _make_object("Body", modifiers=[_flesh_mod("Flesh", collection=col)])
        garment = _make_object("Garment", modifiers=[SimpleNamespace(type="SHRINKWRAP", target=body)])
        originals = {"obj:body": body, "obj:garment": garment}
        prog = {
            "mode": "APPLY",
            "operations": [{"kind": "object_rename", "target": "obj:garment", "parameters": {"name": "G2"}}],
            "expected_checks": [{"kind": "dimensions", "target": "obj:garment", "expected": [1, 1, 1]}],
        }
        # L3-06 & Astra L3-07: Garment shrinkwrapped to Body -> Body MUST NOT be detached as contact_free!
        self.assertEqual(program_flesh.contact_free_detachments(None, originals, prog), {})

        # L3-09: Forward dependency through undeclared intermediate Mid -> Root (written) excludes Body!
        root = _make_object("Root")
        mid = _make_object("Mid", parent=root)
        body2 = _make_object("Body2", parent=mid, modifiers=[_flesh_mod("Flesh", collection=col)])
        orig2 = {"obj:body": body2, "obj:root": root}
        prog2 = {
            "mode": "APPLY",
            "operations": [{"kind": "transform", "target": "obj:root", "parameters": {"location": [1, 0, 0]}}],
            "expected_checks": [],
        }
        self.assertEqual(program_flesh.contact_free_detachments(None, orig2, prog2), {})

        # L3-09: _bpy() runtime error fails closed (returns all other handles), never empty set!
        with mock.patch.object(program_flesh_contact, "_bpy", side_effect=RuntimeError("no bpy")):
            deps = program_flesh_contact._dependency_handles(orig2, "obj:body", body2)
        self.assertEqual(deps, {"obj:root"})

        # L3-09: rebind_contact_free clears or rejects stale detach_revisions when contact_free shrinks.
        revisions = {"obj:body": "rev_detached"}
        detach_revisions = {"obj:body": ("Flesh",)}
        entries = {"obj:body": "rev_detached"}
        backend = SimpleNamespace(_revision=lambda _o, _h: "rev_full", window=None, store=None)
        with self.assertRaises(ProgramError) as ctx:
            program_flesh.rebind_contact_free(backend, None, orig2, entries, prog2, {}, revisions, detach_revisions)
        self.assertEqual(ctx.exception.code, "STALE_REVISION")
        # When expected matches full revision, stale detach_revisions entry is cleared!
        entries_full = {"obj:body": "rev_full"}
        revisions_full = {"obj:body": "rev_full"}
        detach_full = {"obj:body": ("Flesh",)}
        program_flesh.rebind_contact_free(backend, None, orig2, entries_full, prog2, {}, revisions_full, detach_full)
        self.assertNotIn("obj:body", detach_full)

    def test_l3_07_animated_mesh_shape_keys_and_curve_data_fail_closed(self):
        anim = SimpleNamespace(action=object(), drivers=(), nla_tracks=())
        # Animated mesh data -> local_mesh_extents returns None, _local_extents raises UNSUPPORTED.
        mesh_anim = _make_mesh(_cube_coords(1.0))
        mesh_anim.animation_data = anim
        obj_ma = _make_object("MeshAnim", data=mesh_anim)
        self.assertEqual(flesh_bounds.local_mesh_extents(obj_ma), (None, False))
        with self.assertRaises(RefusalError) as ctx:
            flesh_deps._local_extents(obj_ma)
        self.assertEqual(ctx.exception.code, "UNSUPPORTED")

        # Driven/animated shape_keys -> local_mesh_extents returns None, _local_extents raises UNSUPPORTED.
        basis = SimpleNamespace(data=[SimpleNamespace(co=c) for c in _cube_coords(1.0)], mute=False, value=0.0,
                                relative_key=None, interpolation="KEY_LINEAR")
        sk = SimpleNamespace(use_relative=True, reference_key=basis, key_blocks=[basis], animation_data=anim)
        obj_sk = _make_object("DrivenKey", data=_make_mesh(_cube_coords(1.0), shape_keys=sk))
        self.assertEqual(flesh_bounds.local_mesh_extents(obj_sk), (None, False))
        with self.assertRaises(RefusalError) as ctx:
            flesh_deps._local_extents(obj_sk)
        self.assertEqual(ctx.exception.code, "UNSUPPORTED")

        # Animated curve data -> plain_curve_or_surface_local_box & curve_path_length_bound return None.
        sp = SimpleNamespace(type="POLY", use_cyclic_u=False,
                             points=[SimpleNamespace(co=(0, 0, 0)), SimpleNamespace(co=(2, 0, 0))])
        c_anim = _make_curve("AnimCurve", [sp])
        c_anim.data.animation_data = anim
        self.assertIsNone(flesh_bounds.plain_curve_or_surface_local_box(c_anim))
        self.assertIsNone(flesh_bounds.curve_path_length_bound(c_anim))

    def test_l3_08_non_loose_thickness_lower_bound_and_voxel_remesh_nan_overflow_guards(self):
        # Loose vertex at (10, 0, 0) must not inflate size_rest_min / t_min!
        cube_pts = _cube_coords(0.05)  # Non-loose cube diagonal = 0.1 * sqrt(3) ≈ 0.1732.
        pts_with_loose = [*cube_pts, (10.0, 0.0, 0.0)]
        cube_edges = [SimpleNamespace(vertices=(i, (i + 1) % 8)) for i in range(8)]
        mesh = _make_mesh(pts_with_loose, area=0.06, thickness=[1.0] * 9, edges=cube_edges)
        mod = _flesh_mod()
        body = _make_object("LooseBody", data=mesh, modifiers=[mod])
        info = flesh_bounds.body_flesh_bounds(body, mod)
        self.assertIsNotNone(info)
        self.assertIsNotNone(info["t_min"])
        self.assertLess(info["t_min"], 0.18)

        # Zero-edge (all loose) mesh sets t_min=0 -> overlapping Pass 3 fails closed.
        loose_only = _make_object("AllLoose", data=_make_mesh(_cube_coords(1.0), area=24.0, thickness=[1.0] * 8, edges=[]),
                                  modifiers=[mod])
        near = _make_object("Near", data=_make_mesh(_cube_coords(0.3)), location=(1.0, 0.0, 0.0))
        far = _make_object("Far", data=_make_mesh(_cube_coords(0.2)), location=(50.0, 0.0, 0.0))
        self.assertEqual(flesh_bounds.classify_flesh_colliders(loose_only, mod, [near, far], flesh_deps.COLLIDER_KINDS),
                         (2, 1, 2, 2))

        # Neon L3-02: Voxel Remesh NaN, inf, non-positive, ultra-tiny voxel_size, and NaN vertices refuse cleanly.
        col = _make_object("RemCol", data=_make_mesh(_cube_coords(1.0)))
        for bad_vs in (math.nan, math.inf, -0.1, 0.0):
            rm = SimpleNamespace(type="REMESH", mode="VOXEL", voxel_size=bad_vs, show_viewport=True, show_render=True)
            with self.assertRaises(RefusalError) as ctx:
                flesh_deps._remesh_bound(col, rm, True, {})
            self.assertEqual(ctx.exception.code, "VALIDATION")
        for tiny_vs in (1e-320, 1e-12):
            rm = SimpleNamespace(type="REMESH", mode="VOXEL", voxel_size=tiny_vs, show_viewport=True, show_render=True)
            with self.assertRaises(RefusalError) as ctx:
                flesh_deps._remesh_bound(col, rm, True, {})
            self.assertEqual(ctx.exception.code, "LIMIT_EXCEEDED")
        nan_col = _make_object("NanCol", data=_make_mesh([(math.nan, 0.0, 0.0), (1.0, 1.0, 1.0)]))
        rm_ok = SimpleNamespace(type="REMESH", mode="VOXEL", voxel_size=0.5, show_viewport=True, show_render=True)
        with self.assertRaises(RefusalError) as ctx:
            flesh_deps._remesh_bound(nan_col, rm_ok, True, {})
        self.assertEqual(ctx.exception.code, "VALIDATION")


if __name__ == "__main__":
    unittest.main()
