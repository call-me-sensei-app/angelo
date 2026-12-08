# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
UV inspection (Angelo, doc/angelo/uv_inspect.rst): count the faces whose UVs overlap, sit closer to another island
than a padding, are mirrored, or belong to an island outside its UDIM tile, over mesh objects checked together.
"""

__all__ = (
    "inspect",
)


def inspect(objects, *, uv_map="", texture_size=1024, mips=4, tiles=None, include_hidden=True, face_limit=0):
    """
    Inspect the UVs of mesh objects as one texture set (an object in Edit Mode is read from its edit mesh). Read
    only; main thread.

    :arg objects: Mesh objects; others are skipped.
    :arg uv_map: The UV map to read; empty for each mesh's active one.
    :arg texture_size: Texture width in pixels the padding is measured for.
    :arg mips: Mip levels the padding must survive: islands closer than 2^(mips+1) texels are too close
       (-1 skips the padding check).
    :arg tiles: Allowed UDIM tile numbers; None for 1001 (the 0 to 1 square).
    :arg include_hidden: Inspect hidden faces too (they are still in the texture).
    :arg face_limit: When above 0, add ``objects``: per object its name and up to that many face indices per
       problem.
    :return: ``faces``, ``islands``, ``stacked_islands`` (islands lying exactly on another, never overlaps),
       ``objects_without_uv_map``, ``gap_px``, ``milliseconds``, and ``overlap``, ``padding``, ``flipped``,
       ``out_of_bounds``, each ``{"faces": int, "islands": int}``.
    :rtype: dict
    """
    from _bpy import _angelo_uv_inspect
    return _angelo_uv_inspect.inspect(
        list(objects), uv_map=uv_map, texture_size=texture_size, mips=mips,
        tiles=None if tiles is None else list(tiles), include_hidden=include_hidden, face_limit=face_limit)
