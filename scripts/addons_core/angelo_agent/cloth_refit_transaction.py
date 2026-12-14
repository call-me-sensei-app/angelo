# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Atomic full-garment transaction & rollback covering geometry, shape keys, vertex groups, and modifiers.

Fixes partial-rollback leaks where an exception after weight repainting, spring-hem tagging, or
Armature modifier creation left live vertex groups or modifiers mutated on the artist's garment.
"""

from .cloth_fabric_settings import FABRIC_PROP
from .cloth_refit_rollback import restore_garment_geom, snapshot_garment_geom
from .garment_studio_spec import PATTERN_META_PROP


def _snapshot_vertex_groups(obj):
    n = len(obj.data.vertices)
    groups = []
    idx_to_slot = {}
    for slot, vg in enumerate(obj.vertex_groups):
        groups.append({
            "name": vg.name,
            "lock_weight": bool(getattr(vg, "lock_weight", False)),
            "buckets": {},
        })
        idx_to_slot[vg.index] = slot
    if not groups or n == 0:
        return groups
    for v in obj.data.vertices:
        vi = v.index
        for g in v.groups:
            slot = idx_to_slot.get(g.group)
            if slot is not None:
                groups[slot]["buckets"].setdefault(round(float(g.weight), 6), []).append(vi)
    return groups


def _restore_vertex_groups(obj, snap_groups):
    while len(obj.vertex_groups) > 0:
        obj.vertex_groups.remove(obj.vertex_groups[-1])
    for item in snap_groups:
        vg = obj.vertex_groups.new(name=item["name"])
        if hasattr(vg, "lock_weight"):
            vg.lock_weight = item["lock_weight"]
        for w, vlist in item["buckets"].items():
            vg.add(vlist, w, "REPLACE")


def _snapshot_armature_mods(obj):
    mods = []
    for idx, m in enumerate(obj.modifiers):
        if m.type != "ARMATURE":
            continue
        mods.append({
            "name": m.name,
            "index": idx,
            "object": m.object,
            "use_vertex_groups": bool(getattr(m, "use_vertex_groups", True)),
            "use_bone_envelopes": bool(getattr(m, "use_bone_envelopes", False)),
            "use_deform_preserve_volume": bool(getattr(m, "use_deform_preserve_volume", False)),
            "vertex_group": getattr(m, "vertex_group", ""),
            "invert_vertex_group": bool(getattr(m, "invert_vertex_group", False)),
            "show_viewport": bool(m.show_viewport),
            "show_render": bool(m.show_render),
        })
    return mods


def _restore_armature_mods(obj, snap_mods):
    for m in list(obj.modifiers):
        if m.type == "ARMATURE":
            obj.modifiers.remove(m)
    for item in snap_mods:
        mod = obj.modifiers.new(item["name"], "ARMATURE")
        mod.object = item["object"]
        mod.use_vertex_groups = item["use_vertex_groups"]
        mod.use_bone_envelopes = item["use_bone_envelopes"]
        mod.use_deform_preserve_volume = item["use_deform_preserve_volume"]
        if hasattr(mod, "vertex_group"):
            mod.vertex_group = item["vertex_group"]
        if hasattr(mod, "invert_vertex_group"):
            mod.invert_vertex_group = item["invert_vertex_group"]
        mod.show_viewport = item["show_viewport"]
        mod.show_render = item["show_render"]
        cur_idx = list(obj.modifiers).index(mod)
        target_idx = min(item["index"], len(obj.modifiers) - 1)
        if cur_idx != target_idx:
            obj.modifiers.move(cur_idx, target_idx)


def snapshot_garment_full(garment_obj):
    """Capture geometry, shape keys, drivers, vertex groups, Armature mods and garment settings."""
    return {
        "geom": snapshot_garment_geom(garment_obj),
        "vgroups": _snapshot_vertex_groups(garment_obj),
        "arm_mods": _snapshot_armature_mods(garment_obj),
        "settings": {key: garment_obj.data.get(key) for key in (FABRIC_PROP, PATTERN_META_PROP)},
    }


def restore_garment_full(garment_obj, snap):
    """Restore the pre-fit mesh, rigging and saved fabric and pattern metadata."""
    mesh = garment_obj.data
    for key, value in snap.get("settings", {}).items():
        if value is None:
            if key in mesh:
                del mesh[key]
        elif mesh.get(key) != value:
            mesh[key] = value
    restore_garment_geom(garment_obj, snap["geom"])
    _restore_vertex_groups(garment_obj, snap["vgroups"])
    _restore_armature_mods(garment_obj, snap["arm_mods"])
    garment_obj.data.update()
    garment_obj.update_tag()


class GarmentTransaction:
    """Context manager guaranteeing all-or-nothing mutation across 1..N garment objects."""

    def __init__(self, garment_objs):
        if isinstance(garment_objs, (list, tuple, set)):
            self._objs = [o for o in garment_objs if o is not None]
        else:
            self._objs = [garment_objs] if garment_objs is not None else []
        self._snaps = []

    def __enter__(self):
        self._snaps = [(obj, snapshot_garment_full(obj)) for obj in self._objs]
        return self

    def __exit__(self, exc_type, _exc, _tb):
        if exc_type is not None:
            for obj, snap in self._snaps:
                restore_garment_full(obj, snap)
        return False
