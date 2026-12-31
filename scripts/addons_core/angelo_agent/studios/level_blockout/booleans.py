# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Spatial-hash AABB auto-healing multi-solid Boolean engine (clean-room, zero circular depsgraph churn).

Design (Astra 6.3 XHigh reviewed):
- Dynamic 3D spatial hash over pre-Boolean world AABBs + reverse ``operand -> Solid`` adjacency.
- ``depsgraph_update_post`` only appends dirty object names to a queue (never mutates modifiers inside handler!).
- Coalesced main-thread timer diffs overlaps and maintains ONE owned ``MANIFOLD`` ``DIFFERENCE`` modifier
  (``Angelo_LD_Bool``) per ``Solid`` pointing to a private per-Solid cutter collection (with ``EXACT`` fallback
  if any intersecting cutter is non-manifold, and clean healing when cutters move away or are deleted).
"""

import math

VOLUME_ROLE_PROP = "angelo_ld_volume_role"
BOOL_MOD_NAME = "Angelo_LD_Bool"
CUTTER_COL_PREFIX = "_Angelo_LD_Cutters_"

_DIRTY_OBJECTS = set()
_TIMER_SCHEDULED = False
_HANDLER_INSTALLED = False


def aabb_intersects(a_min, a_max, b_min, b_max, eps=1e-4):
    return (
        a_min[0] <= b_max[0] + eps and a_max[0] >= b_min[0] - eps
        and a_min[1] <= b_max[1] + eps and a_max[1] >= b_min[1] - eps
        and a_min[2] <= b_max[2] + eps and a_max[2] >= b_min[2] - eps
    )


class SpatialAABBIndex:
    """Pure-Python 3D spatial hash over world AABBs for O(k) Solid <-> Cutter overlap queries."""

    def __init__(self, cell_size=4.0):
        self.cell_size = max(0.5, float(cell_size))
        self.aabbs = {}          # name -> (lo3, hi3)
        self.roles = {}          # name -> "SOLID" | "CUTTER" | "ROOM"
        self._cells = {}         # (ix, iy, iz) -> set[name]
        self._obj_cells = {}     # name -> list[(ix, iy, iz)]
        self.solid_cutters = {}  # solid_name -> set[cutter_name]
        self.cutter_solids = {}  # cutter_name -> set[solid_name]

    def _cell_keys(self, lo, hi):
        cs = self.cell_size
        x0, x1 = int(math.floor(lo[0] / cs)), int(math.floor(hi[0] / cs))
        y0, y1 = int(math.floor(lo[1] / cs)), int(math.floor(hi[1] / cs))
        z0, z1 = int(math.floor(lo[2] / cs)), int(math.floor(hi[2] / cs))
        # Clamp pathological huge bounds to coarse single-cell span to prevent OOM
        if (x1 - x0 + 1) * (y1 - y0 + 1) * (z1 - z0 + 1) > 4096:
            return [(0, 0, 0)]
        return [(ix, iy, iz) for ix in range(x0, x1 + 1) for iy in range(y0, y1 + 1) for iz in range(z0, z1 + 1)]

    def upsert(self, name, role, lo, hi):
        """Insert or update an object's pre-Boolean AABB and role."""
        self.remove(name)
        role_u = str(role or "NONE").upper()
        if role_u not in ("SOLID", "CUTTER", "ROOM"):
            return
        self.roles[name] = role_u
        self.aabbs[name] = (tuple(map(float, lo)), tuple(map(float, hi)))
        keys = self._cell_keys(lo, hi)
        self._obj_cells[name] = keys
        for k in keys:
            self._cells.setdefault(k, set()).add(name)

    def remove(self, name):
        for k in self._obj_cells.pop(name, ()):
            bucket = self._cells.get(k)
            if bucket is not None:
                bucket.discard(name)
                if not bucket:
                    self._cells.pop(k, None)
        self.aabbs.pop(name, None)
        self.roles.pop(name, None)

    def query_overlaps(self, name, *, wanted_roles=("CUTTER", "ROOM")):
        if name not in self.aabbs:
            return set()
        lo, hi = self.aabbs[name]
        cands = set()
        for k in self._obj_cells.get(name, ()):
            cands.update(self._cells.get(k, ()))
        cands.discard(name)
        hits = set()
        for other in cands:
            if self.roles.get(other) not in wanted_roles:
                continue
            olo, ohi = self.aabbs[other]
            if aabb_intersects(lo, hi, olo, ohi):
                hits.add(other)
        return hits

    def compute_boolean_diff(self):
        """Compute exact ``solid -> sorted[cutter_names]`` and return only solids whose cutter set changed."""
        next_map = {}
        for name, role in self.roles.items():
            if role == "SOLID":
                next_map[name] = self.query_overlaps(name, wanted_roles=("CUTTER", "ROOM"))
        changed = {}
        all_solids = set(next_map.keys()) | set(self.solid_cutters.keys())
        for s_name in sorted(all_solids):
            prev = self.solid_cutters.get(s_name, set())
            curr = next_map.get(s_name, set())
            if prev != curr:
                changed[s_name] = sorted(curr)
        self.solid_cutters = next_map
        self.cutter_solids = {}
        for s_name, c_set in next_map.items():
            for c_name in c_set:
                self.cutter_solids.setdefault(c_name, set()).add(s_name)
        return changed, {k: sorted(v) for k, v in next_map.items()}


_SCENE_INDICES = {}  # scene_name -> SpatialAABBIndex


def _world_pre_boolean_aabb(obj):
    """Compute world AABB from base mesh datablock (pre-Boolean) so cutters never cause cyclic bounds drift."""
    import bpy  # noqa: F401
    from mathutils import Vector

    mw = obj.matrix_world
    if obj.type == "MESH" and obj.data is not None and len(obj.data.vertices) > 0:
        pts = [mw @ v.co for v in obj.data.vertices]
    else:
        pts = [mw @ Vector(c) for c in obj.bound_box]
    lo = (min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts))
    hi = (max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts))
    return lo, hi


def _is_mesh_manifold(mesh):
    import bmesh

    if mesh is None or len(mesh.polygons) == 0:
        return False
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        return all(len(e.link_faces) == 2 for e in bm.edges)
    finally:
        bm.free()


def set_volume_role(obj, role):
    """Tag ``obj`` as ``SOLID``, ``CUTTER``, ``ROOM``, or ``NONE`` and set clean wireframe display for cutters."""
    role_u = str(role or "NONE").upper()
    if role_u == "NONE":
        if VOLUME_ROLE_PROP in obj:
            del obj[VOLUME_ROLE_PROP]
        obj.display_type = "TEXTURED"
        obj.hide_render = False
        return "NONE"
    obj[VOLUME_ROLE_PROP] = role_u
    if role_u in ("CUTTER", "ROOM"):
        obj.display_type = "WIRE"
        obj.hide_render = True
        if hasattr(obj, "visible_camera"):
            obj.visible_camera = False
        if hasattr(obj, "visible_shadow"):
            obj.visible_shadow = False
    else:
        obj.display_type = "TEXTURED"
        obj.hide_render = False
    return role_u


def sync_scene_booleans(scene):
    """Incrementally reconcile Solid <-> Cutter/Room overlaps and maintain one owned MANIFOLD/EXACT modifier per Solid."""
    import bpy

    idx = _SCENE_INDICES.setdefault(scene.name, SpatialAABBIndex())
    live_objs = {}
    for obj in scene.objects:
        if obj.type != "MESH" or obj.data is None:
            continue
        role = str(obj.get(VOLUME_ROLE_PROP) or "").upper()
        if role in ("SOLID", "CUTTER", "ROOM"):
            live_objs[obj.name] = (obj, role)
            lo, hi = _world_pre_boolean_aabb(obj)
            idx.upsert(obj.name, role, lo, hi)
    # Remove deleted/untagged objects cleanly
    for stale in list(idx.roles.keys()):
        if stale not in live_objs:
            idx.remove(stale)

    changed, full_map = idx.compute_boolean_diff()
    updated_solids = []
    healed_solids = []

    for s_name, cutter_names in full_map.items():
        s_obj = live_objs[s_name][0]
        col_name = f"{CUTTER_COL_PREFIX}{s_name}"[:63]
        mod = s_obj.modifiers.get(BOOL_MOD_NAME)
        if not cutter_names:
            # Auto-heal solid when all cutters move away or are deleted!
            if mod is not None:
                s_obj.modifiers.remove(mod)
                healed_solids.append(s_name)
            old_col = bpy.data.collections.get(col_name)
            if old_col is not None and old_col.users <= 1:
                bpy.data.collections.remove(old_col)
            continue

        col = bpy.data.collections.get(col_name)
        if col is None:
            col = bpy.data.collections.new(col_name)
            col.use_fake_user = False
        wanted_set = set(cutter_names)
        for existing in list(col.objects):
            if existing.name not in wanted_set:
                col.objects.unlink(existing)
        all_manifold = True
        for c_name in cutter_names:
            c_obj = live_objs[c_name][0]
            if c_obj.name not in col.objects:
                col.objects.link(c_obj)
            if not _is_mesh_manifold(c_obj.data):
                all_manifold = False

        if mod is None:
            mod = s_obj.modifiers.new(BOOL_MOD_NAME, "BOOLEAN")
        mod.operation = "DIFFERENCE"
        mod.operand_type = "COLLECTION"
        mod.collection = col
        # Prefer Blender 5.3 MANIFOLD solver for speed & cleanliness, automatic EXACT fallback for open cutters!
        target_solver = "MANIFOLD" if all_manifold else "EXACT"
        try:
            mod.solver = target_solver
        except TypeError:
            mod.solver = "EXACT"
        if s_name in changed:
            updated_solids.append(s_name)

    return {
        "solids": len(full_map),
        "cutters": sum(1 for _, (_, r) in live_objs.items() if r in ("CUTTER", "ROOM")),
        "updated_solids": updated_solids,
        "healed_solids": healed_solids,
        "overlaps": full_map,
    }


def _coalesced_sync_timer():
    global _TIMER_SCHEDULED
    import bpy

    _TIMER_SCHEDULED = False
    if not _DIRTY_OBJECTS:
        return None
    _DIRTY_OBJECTS.clear()
    scene = getattr(bpy.context, "scene", None)
    if scene is not None:
        try:
            sync_scene_booleans(scene)
        except Exception:
            pass
    return None


def _on_depsgraph_update(scene, depsgraph):
    global _TIMER_SCHEDULED
    import bpy

    if bpy.app.background:
        return
    touched = False
    for upd in getattr(depsgraph, "updates", ()):
        id_obj = getattr(upd, "id", None)
        if isinstance(id_obj, bpy.types.Object) and id_obj.get(VOLUME_ROLE_PROP):
            _DIRTY_OBJECTS.add(id_obj.name)
            touched = True
    if touched and not _TIMER_SCHEDULED:
        _TIMER_SCHEDULED = True
        bpy.app.timers.register(_coalesced_sync_timer, first_interval=0.05)


_on_depsgraph_update._bpy_persistent = True


def _on_load_pre(*_args):
    _SCENE_INDICES.clear()
    _DIRTY_OBJECTS.clear()


_on_load_pre._bpy_persistent = True


def register():
    global _HANDLER_INSTALLED
    import bpy

    if not _HANDLER_INSTALLED:
        if _on_depsgraph_update not in bpy.app.handlers.depsgraph_update_post:
            bpy.app.handlers.depsgraph_update_post.append(_on_depsgraph_update)
        if _on_load_pre not in bpy.app.handlers.load_pre:
            bpy.app.handlers.load_pre.append(_on_load_pre)
        _HANDLER_INSTALLED = True


def unregister():
    global _HANDLER_INSTALLED
    import bpy

    _SCENE_INDICES.clear()
    _DIRTY_OBJECTS.clear()
    if _on_depsgraph_update in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_on_depsgraph_update)
    if _on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(_on_load_pre)
    _HANDLER_INSTALLED = False
