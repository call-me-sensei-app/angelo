# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Meshes whose bevels Edit Bevels finds but refuses to change (doc/angelo/bevel_edit.rst, "The card").

A beveled crate whose top face was warped afterwards (one corner lifted by a quarter of its size): the planes around
its bevels no longer meet at one edge, so the whole crate's bevel group is refused. ``warped_bm`` is that crate
alone (every bevel refused); ``mixed_bm`` adds a second, untouched crate beside it in the same mesh (some refused,
the rest still change). Found by measuring, on the built app, which simple changes make the supports disagree
(bevel-edit v6 probe, 2026-11-27): a lift of 0.05 is still one clear edge, 0.3 is not.
"""

import bmesh

LIFT = 0.3


def crate(offset=(0.0, 0.0, 0.0), lift=0.0):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    bmesh.ops.bevel(bm, geom=list(bm.edges), offset=0.12, offset_type="OFFSET", segments=3, profile=0.5,
                    affect="EDGES", clamp_overlap=True)
    if lift:
        bm.faces.ensure_lookup_table()
        top = max(bm.faces, key=lambda f: (f.normal.z > 0.99) * f.calc_area())
        max(top.verts, key=lambda v: v.co.x + v.co.y).co.z += lift
    bmesh.ops.translate(bm, vec=offset, verts=bm.verts)
    bm.normal_update()
    return bm


def warped_bm():
    return crate(lift=LIFT)


def mixed_bm():
    bm = crate(lift=LIFT)
    other = crate(offset=(3.0, 0.0, 0.0))
    import bpy
    mesh = bpy.data.meshes.new("_mixed_part")
    other.to_mesh(mesh)
    other.free()
    bm.from_mesh(mesh)
    bpy.data.meshes.remove(mesh)
    return bm
