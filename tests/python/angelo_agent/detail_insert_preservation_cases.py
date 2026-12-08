# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Insert Detail keeps target geometry the detail neither crosses nor encloses, even inside the detail's bounds:
a small closed shell inside a plate, under a ring's empty centre or beside a deep box. Exact's winding
classification can erase such a shell; the insertion must keep it or refuse, never lose it silently."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import bmesh
import bpy
from mathutils import Matrix

from angelo_agent import detail_insert as insert
from test_blender_detail_insert import check, from_bm, fresh, ring_detail, run


def _plate_with_inner_shell(inner_center):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Diagonal((2.0, 2.0, 1.0, 1.0)))
    bmesh.ops.create_cube(bm, size=0.06, matrix=Matrix.Translation(inner_center))
    return from_bm("Plate with an inner shell", bm)


def _deep_box(name, matrix):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Diagonal((0.3, 0.3, 0.9, 1.0)) @ Matrix.Translation((0, 0, 0.0)))
    return from_bm(name, bm, matrix)


def _inner_shell_kept(target, center):
    near = [v.co for v in target.data.vertices if (v.co - center).length < 0.06]   # Its corners are 0.052 out.
    return len(near) >= 8


def inner_shells():
    cases = (
        # A ring through the top, deep enough that its bounds hold the shell under its empty centre.
        ("ring_hole", (0.2, -0.1, 0.38), lambda: ring_detail("Deep ring", Matrix.Translation((0.2, -0.1, 0.2)) @
                                                              Matrix.Diagonal((1.0, 1.0, 6.0, 1.0)))),
        # A deep box through the top whose bounds reach past a shell beside it.
        ("beside_box", (0.0, 0.18, 0.2), lambda: _deep_box("Deep box", Matrix.Translation((0.0, 0.0, 0.3)))),
    )
    for label, center, make in cases:
        fresh()
        target = _plate_with_inner_shell(center)
        detail = make()
        from mathutils import Vector
        status, facts = run(target, detail, conform=False)
        kept = _inner_shell_kept(target, Vector(center))
        check(f"inner_shell_{label}_kept_or_refused", (status == {'FINISHED'} and kept) or
              (status == {'CANCELLED'} and kept), status=sorted(status), kept=kept, facts=facts)


def cut_sheet():
    """Two coplanar triangles that only touch along a cut (separate vertices on the diagonal) are not one sheet:
    a detail across the cut cannot follow the surface over both."""
    fresh()
    bm = bmesh.new()
    a = [bm.verts.new(co) for co in ((-1, -1, 0), (1, -1, 0), (1, 1, 0))]
    b = [bm.verts.new(co) for co in ((-1, -1, 0), (1, 1, 0), (-1, 1, 0))]
    bm.faces.new(a)
    bm.faces.new(b)
    target = from_bm("Cut sheet", bm)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=0.2, matrix=Matrix.Translation((0.0, 0.0, 0.08)))
    detail = from_bm("Across the cut", bm)
    status, facts = run(target, detail, conform=True)
    check("follow_surface_does_not_join_two_sheets_across_a_cut", status == {'CANCELLED'},
          status=sorted(status), facts=facts)
