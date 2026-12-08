# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""UV Layout: unwrap and pack meshes for a texture, in one call (doc/angelo/uv_layout.rst).

``run(objects, spec)`` is the step the game-ready job calls and what ``kit.uv_layout`` runs for the agent: optional
unwrap, texel density (one target in px/m, or even across the meshes), stacking of congruent islands so they share
texels, grouping by material or object into UDIM tiles, padding that survives the mip levels asked for, and Blender's
Pack Islands with its Search, per tile. It returns a receipt of measured facts. Everything goes through Blender's own
operators and the native packer; this module only decides what goes where.
"""

import math
import time

from types import MappingProxyType

import bmesh
import bpy
from bpy_extras import bmesh_utils

from . import live_target, uv_layout_math as uvm
from .uv_layout_snapshot import (edit_lifetime as _edit_lifetime, edit_mode_meshes as _edit_mode_meshes,
                                 mesh_topology as _topology, restore as _restore, snapshot as _snapshot,
                                 verify_sessions as _verify_sessions)
from .uv_layout_stack import copies as _copies, faces_key as _faces_key, stack as _stack
from .uv_layout_refusals import (CHANGED, NOTHING_PACKED, NO_FACES, NO_MESH, NOT_EDITING, OTHER_EDITING,
                                 TOO_MANY_TILES, TOO_WIDE, Refusal)

UNWRAPS = ("KEEP", "SEAMS", "SMART")
GROUPS = ("NONE", "MATERIAL", "OBJECT")
# Read-only: every later layout reads it (an agent script could otherwise change in place what the person's own
# later layouts do).
DEFAULTS = MappingProxyType({"texture_size": 2048, "density": None, "mips": 4, "unwrap": "KEEP", "stack": False,
                             "mirrored": False, "group_by": "NONE", "search": 0, "rotate": True,
                             "packer": uvm.DEFAULT_PACKER})


def validate(spec):
    """The canonical layout; ValueError naming the first thing that is wrong."""
    if not isinstance(spec, dict):
        raise ValueError("a layout must be an object")
    extra = set(spec) - set(DEFAULTS)
    if extra:
        raise ValueError("a layout does not take: " + ", ".join(sorted(extra)))
    out = dict(DEFAULTS, **spec)
    out["mips_auto"] = "mips" not in spec   # Nobody set it: the layout may lower it to leave the islands room.
    uvm.mip_margin(out["texture_size"], out["mips"])   # Checks both.
    density = out["density"]
    if density is not None and (isinstance(density, bool) or not isinstance(density, (int, float)) or
                                not 0 < density <= 1e6):
        raise ValueError("density must be pixels per metre above 0, or None to fill the tiles")
    for key, allowed in (("unwrap", UNWRAPS), ("group_by", GROUPS)):
        if out[key] not in allowed:
            raise ValueError("%s must be one of %s" % (key, ", ".join(allowed)))
    for key in ("stack", "mirrored", "rotate"):
        if not isinstance(out[key], bool):
            raise ValueError("%s must be true or false" % key)
    if out["packer"] not in uvm.PACKERS:
        raise ValueError("packer must be one of %s" % ", ".join(uvm.PACKERS))
    search = out["search"]
    if isinstance(search, bool) or not isinstance(search, int) or not 0 <= search <= 256:
        raise ValueError("search must be a whole number of extra layouts from 0 to 256")
    return out


def _world_area(face, matrix):
    points = [matrix @ loop.vert.co for loop in face.loops]
    total = points[0] * 0.0
    for i in range(1, len(points) - 1):
        total += (points[i] - points[0]).cross(points[i + 1] - points[0])
    return total.length / 2.0


class _Island:
    __slots__ = ("obj", "faces", "uv_area", "world_area", "group", "tile", "stacked_on", "key")

    def __init__(self, obj, faces, layer, matrix, *, uv_area=None, world_area=None):
        self.obj, self.faces = obj, faces
        self.uv_area = (sum(uvm.polygon_area([tuple(l[layer].uv) for l in f.loops]) for f in faces)
                        if uv_area is None else uv_area)
        self.world_area = sum(_world_area(f, matrix) for f in faces) if world_area is None else world_area
        self.group, self.tile, self.stacked_on = 0, 0, None
        self.key = None   # _faces_key, read once: an island's faces never change (_rebind makes new ones).


def _faces_of(islands):
    """Each island as its object's name and face indices, fixed for the rest of the run: moved into tiles, two islands
    of one mesh can meet at a shared vertex with the same UV, and a fresh read by UV connectivity would join them."""
    return [(island.obj.name, [face.index for face in island.faces]) for island in islands]


def _shapes(objects):
    """Each mesh's topology, active UV map and edit-mesh lifetime, as ``steps`` fixes its islands."""
    return [(_topology(obj), bmesh.from_edit_mesh(obj.data).loops.layers.uv.active.name, _edit_lifetime(obj))
            for obj in objects]


def _rebind(objects, fixed, shapes=None):
    """The fixed islands (``_faces_of``) on the meshes' current BMesh faces. With ``shapes`` (``_shapes`` as they were
    fixed), refused when a mesh changed meanwhile: the islands' face numbers would name other faces."""
    if shapes is not None:
        _verify_shapes(objects, shapes)
    meshes, by_name = _open_meshes(objects)
    out = []
    for name, indices in fixed:
        obj = by_name[name]
        bm, uv_layer = meshes[obj]
        out.append(_Island(obj, [bm.faces[k] for k in indices], uv_layer, obj.matrix_world))
    return out, meshes


def _verify_shapes(objects, shapes):
    for obj, (topology, active, lifetime) in zip(objects, shapes):
        if not obj.data.is_editmode or (lifetime is not None and _edit_lifetime(obj) != lifetime):
            raise Refusal(CHANGED, name=obj.name)
        layer = bmesh.from_edit_mesh(obj.data).loops.layers.uv.active
        if _topology(obj) != topology or layer is None or layer.name != active:
            raise Refusal(CHANGED, name=obj.name)


def _open_meshes(objects):
    meshes = {}
    for obj in objects:
        bm = bmesh.from_edit_mesh(obj.data)
        bm.faces.ensure_lookup_table()
        meshes[obj] = (bm, bm.loops.layers.uv.active)
    return meshes, {obj.name: obj for obj in objects}


def _rebind_subset(objects, fixed, subset, world_areas, *, uv_areas=None, shapes=None, meshes=None):
    """Rebind only ``subset`` island indices (active UDIM tile), verifying topology on yield boundaries."""
    if shapes is not None:
        _verify_shapes(objects, shapes)
    if meshes is None:
        meshes, by_name = _open_meshes(objects)
    else:
        by_name = {obj.name: obj for obj in objects}
    out = []
    for k in subset:
        name, indices = fixed[k]
        obj = by_name[name]
        bm, uv_layer = meshes[obj]
        out.append(_Island(obj, [bm.faces[idx] for idx in indices], uv_layer, obj.matrix_world,
                           uv_area=None if uv_areas is None else uv_areas[k], world_area=world_areas[k]))
    return out, meshes


def _islands(objects):
    out, meshes = [], {}
    for obj in objects:
        bm = bmesh.from_edit_mesh(obj.data)
        uv_layer = bm.loops.layers.uv.active or bm.loops.layers.uv.new("UVMap")
        meshes[obj] = (bm, uv_layer)
        for faces in bmesh_utils.bmesh_linked_uv_islands(bm, uv_layer):
            out.append(_Island(obj, faces, uv_layer, obj.matrix_world))
    return out, meshes


def _scale(island, layer, factor, offset=(0.0, 0.0)):
    loops = [l for f in island.faces for l in f.loops]
    cu = sum(l[layer].uv.x for l in loops) / len(loops)
    cv = sum(l[layer].uv.y for l in loops) / len(loops)
    for loop in loops:
        uv = loop[layer].uv
        uv.x = (uv.x - cu) * factor + cu + offset[0]
        uv.y = (uv.y - cv) * factor + cv + offset[1]
    island.uv_area *= factor * factor


def _move_to(island, layer, tile):
    loops = [l for f in island.faces for l in f.loops]
    cu = sum(l[layer].uv.x for l in loops) / len(loops)
    cv = sum(l[layer].uv.y for l in loops) / len(loops)
    u, v = uvm.udim_offset(tile)
    _scale(island, layer, 1.0, (u + 0.5 - cu, v + 0.5 - cv))


def _select(objects, meshes, islands):
    chosen = {id(f) for island in islands for f in island.faces}
    for obj in objects:
        bm = meshes[obj][0]
        for face in bm.faces:
            face.select_set(id(face) in chosen)
        bm.uv_select_sync_valid = False   # UV operators must use our new mesh selection with Sync on.
        bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)


def pack(spec, step, job=False):
    """One of ``steps``' packs. With ``job``, Pack Islands runs as its own window-manager job (progress, Stop; the
    interface keeps drawing) and without an Undo step of its own: the layout's operator pushes one when it ends."""
    options = dict(udim_source="CLOSEST_UDIM", rotate=spec["rotate"], rotate_method="ANY", scale=step["scale"],
                   merge_overlap=step["merge"], margin_method="FRACTION",
                   margin=uvm.mip_margin(spec["texture_size"], spec["mips"]),
                   shape_method=uvm.PACKERS[spec["packer"]], search=spec["search"])
    if job:   # Invoked without its confirm dialog (confirm=False): the pack starts as a job at once.
        result = bpy.ops.uv.pack_islands("INVOKE_DEFAULT", False, confirm=False, **options)
    else:
        result = bpy.ops.uv.pack_islands(**options)
    if "CANCELLED" in result:   # No selected UVs: its context's 3D view skipped the mesh. Refused, the layout rolls
        raise Refusal(NOTHING_PACKED)   # back, the map it made included (W-20 final review MUST).


def _bounds(island, layer):
    us = [l[layer].uv.x for f in island.faces for l in f.loops]
    vs = [l[layer].uv.y for f in island.faces for l in f.loops]
    return min(us), min(vs), max(us), max(vs)


_UNSET = object()


def foreign_edit_meshes(objects, view_layer=None, *, include_hidden=False,
                        viewport=_UNSET, include_shared_data=False):
    """Edit-mode meshes in ``view_layer`` outside ``objects`` (synchronized), or another object editing a requested mesh."""
    ctx = getattr(bpy, "context", None)
    layer = getattr(ctx, "view_layer", None) if view_layer is None else view_layer
    if viewport is _UNSET:
        win = getattr(ctx, "window", None)
        same_view = (win is None or (getattr(win, "scene", None) in (None, getattr(ctx, "scene", None))
                                     and getattr(win, "view_layer", None) in (None, layer)))
        space = getattr(ctx, "space_data", None) if (view_layer is None and same_view) else None
        viewport = space if getattr(space, "type", None) == "VIEW_3D" else None
    elif getattr(viewport, "type", None) != "VIEW_3D":
        viewport = None
    wanted = {getattr(o, "session_uid", id(o)) for o in objects}
    wanted_data = {getattr(o.data, "session_uid", id(o.data)) for o in objects if getattr(o, "data", None) is not None}
    found, seen = [], set()
    if layer is not None:
        for obj in _edit_mode_meshes(layer, include_hidden=include_hidden, viewport=viewport,
                                     include_shared_data=include_shared_data):
            uid = getattr(obj, "session_uid", id(obj))
            if uid not in wanted:
                found.append(obj)
                seen.add(uid)
    if any(getattr(o, "mode", None) != "EDIT" and getattr(getattr(o, "data", None), "is_editmode", False)
           for o in objects):
        for obj in getattr(getattr(bpy, "data", None), "objects", ()):
            uid = getattr(obj, "session_uid", id(obj))
            data_uid = (getattr(obj.data, "session_uid", id(obj.data))
                        if getattr(obj, "data", None) is not None else None)
            if (uid not in wanted and uid not in seen and obj.type == "MESH"
                    and obj.mode == "EDIT" and data_uid in wanted_data):
                found.append(obj)
                seen.add(uid)
    return found


def require_clean_edit_context(objects, view_layer=None, *, include_hidden=False,
                               viewport=_UNSET, include_shared_data=False):
    """Refuse a mixed edit context before Blender's UV operators (or mode cleanup) can touch an unrequested mesh."""
    foreign = foreign_edit_meshes(objects, view_layer, include_hidden=include_hidden,
                                  viewport=viewport, include_shared_data=include_shared_data)
    if foreign:
        raise Refusal(OTHER_EDITING, name=", ".join(o.name for o in foreign))


def unique_edit_owners(objects):
    """One requested mesh per datablock, preferring the edit owner (``object_edit.cc`` keeps Alt+D duplicates in OBJECT)."""
    meshes = [o for o in objects if o is not None and o.type == "MESH" and getattr(o, "data", None) is not None]
    owner, resolved, seen = {}, [], set()
    for obj in meshes:
        key = getattr(obj.data, "session_uid", id(obj.data))
        if getattr(obj, "mode", None) == "EDIT" and getattr(obj.data, "is_editmode", False):
            owner.setdefault(key, obj)
    for obj in meshes:
        key = getattr(obj.data, "session_uid", id(obj.data))
        if key not in seen:
            seen.add(key)
            resolved.append(owner.get(key, obj))
    return resolved


def require_edit_ready(objects):
    """Collapse linked duplicates to one requested edit owner per datablock; refuse if any mesh is not ready."""
    resolved = unique_edit_owners(objects)
    not_editing = [o.name for o in resolved if getattr(o, "mode", None) != "EDIT"
                   or not getattr(getattr(o, "data", None), "is_editmode", False)]
    if not_editing:
        raise Refusal(NOT_EDITING, name=", ".join(not_editing))
    return resolved


def verify_state(state):
    """Refuse before the first write if any layout mesh's identity or edit-mesh lifetime changed since ``begin``."""
    changed = _verify_sessions(state[2])
    if changed is not None:
        raise Refusal(CHANGED, name=changed)


def begin(objects, spec):
    """The checked spec and meshes, plus what ``finish`` needs: the person's UV sync (on while a layout runs), the
    unwrap values Blender remembers without RNA (method, margin, iterations, weights, flags), a mesh snapshot."""
    from _bpy import _angelo_uv_inspect
    spec = validate(spec)
    objects = [o for o in objects if o.type == "MESH"]
    if not objects:
        raise Refusal(NO_MESH)
    require_clean_edit_context(objects)
    objects = require_edit_ready(objects)
    scene = bpy.context.scene
    settings = scene.tool_settings
    sync, native = settings.use_uv_select_sync, _angelo_uv_inspect.unwrap_settings(scene)
    saved = _snapshot(objects)
    # Its own scene by identity: ``finish`` may run from a timer whose context shows another scene (a second window).
    held = live_target.scene_ref(scene)
    settings.use_uv_select_sync = True   # ED_uvedit_select_sync_multi returns early when Sync is on.
    return spec, objects, (sync, native, saved, held)


def finish(state, restore, *, meshes_gone=False):
    """Restore the scene settings and mesh selections. With ``restore``, roll back UVs and return any missed meshes.
    If cleanup after a successful pack fails, roll back UVs too and raise an error carrying ``unrestored``."""
    sync, native, saved, held = state
    try:
        unrestored = [] if meshes_gone else _restore(saved, restore_uvs=restore)
    except BaseException as reason:
        _noted(reason, _settings_back, held(), sync, native)
        if not restore:
            _noted(reason, _restore, saved)
        raise
    try:
        _settings_back(held(), sync, native)
    except Exception as error:
        error.unrestored = unrestored if restore or meshes_gone else _restore(saved)
        raise
    if unrestored and not restore:
        error = Refusal(CHANGED, name=", ".join(unrestored))
        error.unrestored = _restore(saved)
        raise error
    return unrestored


def _settings_back(scene, sync, native):
    """Restore both settings on the original scene without the RNA selection rebuild (ED_uvedit_select_sync_multi)."""
    from _bpy import _angelo_uv_inspect
    if scene is None:
        return
    try:
        _angelo_uv_inspect.set_uv_select_sync(scene, sync)
    finally:
        _angelo_uv_inspect.set_unwrap_settings(scene, native)


def _noted(reason, cleanup, *args):
    """``cleanup(*args)``; its failure is noted on ``reason``, the error being raised, never raised instead of it."""
    try:
        cleanup(*args)
    except Exception as error:
        reason.add_note("cleanup failed: %s" % (str(error) or type(error).__name__))


def run(objects, spec):
    """Unwrap and pack ``objects`` (meshes, already in Edit Mode together) per ``spec``, every pack at once; returns
    the receipt. A refused layout leaves the meshes as they were. ``uv_layout_job`` runs the same steps as jobs."""
    spec, objects, state = begin(objects, spec)
    layout = steps(objects, spec)
    try:
        step = next(layout)
        while True:
            pack(spec, step)
            step = next(layout)
    except StopIteration as done:
        finish(state, restore=False)
        return done.value
    except BaseException as reason:   # The layout's own refusal is what the caller reads (Pixel Art retries on it).
        _noted(reason, finish, state, True)
        raise


def steps(objects, spec):
    """The layout as a generator: it yields each pack it needs, ``{"scale", "merge", "done", "tiles"}`` (tiles packed
    so far and planned), for the caller to run (``pack``), and returns the receipt. ``spec`` comes from ``begin``."""
    started = time.perf_counter()
    if spec["unwrap"] != "KEEP":
        require_clean_edit_context(objects)
        for obj in objects:
            bm = bmesh.from_edit_mesh(obj.data)
            for face in bm.faces:
                face.select_set(True)
            bm.uv_select_sync_valid = False
        if spec["unwrap"] == "SMART":
            bpy.ops.uv.smart_project(angle_limit=math.radians(66.0), island_margin=0.0, scale_to_bounds=False)
        else:
            bpy.ops.uv.unwrap(method="ANGLE_BASED", margin=0.0)
    islands, meshes = _islands(objects)
    if not islands:
        raise Refusal(NO_FACES)
    if spec["density"] is not None:
        for island in islands:
            current = uvm.texel_density(island.uv_area, island.world_area, spec["texture_size"])
            if current > 0:
                _scale(island, meshes[island.obj][1], uvm.density_scale(current, spec["density"]))
        margin = uvm.mip_margin(spec["texture_size"], spec["mips"])
        spans = [uvm.tile_span([tuple(l[meshes[i.obj][1]].uv) for f in i.faces for l in f.loops]) for i in islands]
        wide = [s for s in spans if s > 1.0 - 2.0 * margin + 1e-9]
        if wide:   # Pack Islands keeps a fixed density only inside one tile: say so rather than overlap tiles.
            raise Refusal(TOO_WIDE, count=len(wide), density="%g" % spec["density"], span="%.2f" % max(wide))
    else:
        require_clean_edit_context(objects)
        _select(objects, meshes, islands)
        bpy.ops.uv.average_islands_scale()   # Even density across every mesh before filling the tiles.
        islands, meshes = _islands(objects)
    copied = _stack(objects, meshes, spec["mirrored"]) if spec["stack"] else {}
    if copied:
        islands, meshes = _islands(objects)   # Copied UVs make the copies' islands the masters' islands.
    copies = _copies(islands, copied)
    fixed = _faces_of(islands)   # From here on an island is these faces, whatever its UVs come to touch.
    shapes = _shapes(objects)    # ... on these meshes: each later re-read refuses a mesh changed meanwhile.
    stacked = len(copies)
    key = {"NONE": lambda i: 0, "MATERIAL": lambda i: i.faces[0].material_index,
           "OBJECT": lambda i: objects.index(i.obj)}[spec["group_by"]]
    room, lowered = (None, None) if spec["density"] is not None else uvm.fit_margin(   # Room for the padding?
        [([tuple(l[meshes[i.obj][1]].uv) for f in i.faces for l in f.loops], i.uv_area, key(i)) for i in islands
         if _faces_key(i) not in copies], spec["texture_size"], spec["mips"], spec.get("mips_auto", False))
    if lowered:
        spec["mips"] = lowered["to"]   # Nobody set it: the packs use the most mip levels that leave the islands room.
    tile_of = {}   # Island (by its first face) -> tile index, 0 = UDIM 1001.
    groups = {}    # Tile index -> its group: a spilled island stays in its group's tiles.
    next_tile = 0
    for group in sorted({key(i) for i in islands}):
        members = [i for i in islands if key(i) == group and _faces_key(i) not in copies]
        tiles = uvm.tiles_needed([i.uv_area for i in members]) if spec["density"] is not None else 1
        if next_tile + tiles > uvm.MAX_TILES:
            raise Refusal(TOO_MANY_TILES, tiles=uvm.MAX_TILES)
        for island, tile in zip(members, uvm.assign_tiles([i.uv_area for i in members], tiles)):
            tile_of[_faces_key(island)] = next_tile + tile
        groups.update(dict.fromkeys(range(next_tile, next_tile + tiles), group))
        next_tile += tiles
    for copy, master in copies.items():
        tile_of[copy] = tile_of[master]
    for island in islands:   # Every island into its tile first, so a tile's neighbours never wander in.
        _move_to(island, meshes[island.obj][1], tile_of[_faces_key(island)])
    used = sorted(set(tile_of.values()))
    fixed_keys = [_faces_key(i) for i in islands]
    world_areas = [i.world_area for i in islands]
    for bm, _layer in meshes.values():
        bm.faces.ensure_lookup_table()
    index = 0
    def send_on(tile, moving, meshes):
        """Islands leaving ``tile`` go together to its group's next unpacked tile (spill_tile)."""
        if not moving:
            return
        target = uvm.spill_tile(used, used.index(tile), groups)
        if target >= uvm.MAX_TILES:
            raise Refusal(TOO_MANY_TILES, tiles=uvm.MAX_TILES)
        for island in moving:
            tile_of[_faces_key(island)] = target
            _move_to(island, meshes[island.obj][1], target)
        if target not in groups:
            groups[target] = groups[tile]
            used.append(target)

    while index < len(used):   # Each tile is packed once; at a fixed density, what overflows it moves on together.
        tile = used[index]
        index += 1
        active_idx = [k for k, fk in enumerate(fixed_keys) if tile_of[fk] == tile]
        # Remeasure incoming tile's actual corner UVs before spill decision (accounts for float32 rounding or edits).
        here, meshes = _rebind_subset(objects, fixed, active_idx, world_areas, meshes=meshes)
        if spec["density"] is not None:   # At most the tile's planned fill goes into its pack; the rest moves on.
            early = uvm.over_fill([i.uv_area for i in here],
                                  [_faces_key(i) not in copies and _faces_key(i) not in copies.values() for i in here])
            send_on(tile, [here[k] for k in early], meshes)
            early_set = set(early)
            active_idx = [idx for k, idx in enumerate(active_idx) if k not in early_set]
            here = [i for k, i in enumerate(here) if k not in early_set]
        # Packed at UDIM 1001, then moved to its tile: Pack Islands' closest-UDIM placement kept islands centred on
        # 1001 inside it, but packed those centred on any other tile outside that tile (pool VM, 2026-11-15). Only
        # the selection moves, so the islands 1001 already holds stay where their own pack put them.
        for island in here:
            _move_to(island, meshes[island.obj][1], 0)
        require_clean_edit_context(objects)
        _select(objects, meshes, here)
        yield {"scale": spec["density"] is None, "merge": bool(copies), "done": index - 1, "tiles": len(used)}
        # External/yield boundary: verify full topology and re-measure only the active tile's islands.
        here, meshes = _rebind_subset(objects, fixed, active_idx, world_areas, shapes=shapes)
        leaving = []
        if spec["density"] is not None:
            leaving = uvm.overflowing([_inside(i, meshes[i.obj][1], 0, 0) for i in here],
                                      [_faces_key(i) not in copies and _faces_key(i) not in copies.values()
                                       for i in here],
                                      [i.uv_area for i in here])
        send_on(tile, [here[k] for k in leaving], meshes)   # Those left inside keep the places this pack gave them.
        u, v = uvm.udim_offset(tile)
        if u or v:
            leaving_set = set(leaving)
            for k, island in enumerate(here):
                if k not in leaving_set:
                    _scale(island, meshes[island.obj][1], 1.0, (u, v))
    islands, meshes = _rebind(objects, fixed, shapes)
    for island in islands:
        if _faces_key(island) in copies:
            island.stacked_on = True
    for obj in objects:
        bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)
    return uvm.receipt(spec, objects, islands, sorted(set(tile_of.values())), stacked, started, room, lowered)


def _inside(island, layer, u, v):
    lo_u, lo_v, hi_u, hi_v = _bounds(island, layer)
    return lo_u >= u - 1e-5 and lo_v >= v - 1e-5 and hi_u <= u + 1 + 1e-5 and hi_v <= v + 1 + 1e-5
