# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Closed dependency edges and bound-scene incoming native object users."""

from itertools import islice
import bpy
from .scene_read_fields import MODIFIER_FIELDS
from .scene_read_values import BudgetExceeded, dump, label, session_uid


_DATA_VALUE_TYPES = frozenset({
    "OBJECT", "MESH", "CURVE", "CURVES", "META", "GREASEPENCIL", "GREASEPENCIL_V3", "POINTCLOUD", "VOLUME",
})


class RelationshipReader:
    """Bounded semantic edges/native users; never stores IDs or cache state."""
    def __init__(self, object_ref, resource, object_handle, max_list):
        self.object_ref = object_ref
        self.resource = resource
        self.object_handle = object_handle
        self.max_list = max_list

    def edges(self, obj, work):
        source = self.object_ref(obj)
        result = []

        def add(kind, target, owner=None):
            if target is None:
                return
            work.take(items=1)
            resource = self.object_ref(target) if isinstance(target, bpy.types.Object) else self.resource(target)
            result.append({"kind": kind, "from": source, "to": resource, "owner": owner})

        add("PARENT", obj.parent)
        add("DATA", obj.data)
        if obj.type == "CAMERA":
            add("DATA", obj.data.dof.focus_object, {"field": "dof.focus_object"})
        add("INSTANCE_COLLECTION", obj.instance_collection)
        for slot in obj.material_slots:
            add("MATERIAL", slot.material)
        for modifier in obj.modifiers:
            for field in MODIFIER_FIELDS.get(modifier.type, ("object", "target")):
                value = getattr(modifier, field, None)
                if hasattr(value, "session_uid"):
                    add("RIG" if modifier.type == "ARMATURE" else "MODIFIER", value, {"name": label(modifier.name), "type": modifier.type, "field": field})
        for constraint in obj.constraints:
            for field in ("target", "pole_target", "space_object"):
                add("CONSTRAINT", getattr(constraint, field, None), {"name": label(constraint.name), "type": constraint.type, "field": field})
            for target in getattr(constraint, "targets", ()):
                add("CONSTRAINT", getattr(target, "target", None), {"name": label(constraint.name), "type": constraint.type})
        if obj.pose:
            for bone in obj.pose.bones:
                for constraint in bone.constraints:
                    for field in ("target", "pole_target", "space_object"):
                        add("CONSTRAINT", getattr(constraint, field, None), {"bone": label(bone.name), "name": label(constraint.name), "type": constraint.type, "field": field})
        animation = obj.animation_data
        if animation:
            add("ANIMATION", animation.action)
            for track in animation.nla_tracks:
                for strip in track.strips:
                    add("ANIMATION", strip.action, {"track": label(track.name), "strip": label(strip.name)})
        return result

    def read(self, window, obj, direction, kinds, work, scan_limit):
        result = []
        complete = True
        try:
            if direction in {"DEPENDENCIES", "BOTH"} and any(m.type not in MODIFIER_FIELDS for m in obj.modifiers):
                # Native incoming ID users are broad, but the outgoing field reader
                # remains deliberately closed. Do not claim complete RNA coverage.
                complete = False
            if direction in {"DEPENDENCIES", "BOTH"}:
                result.extend(dict(edge, direction="DEPENDENCY") for edge in self.edges(obj, work))
            if direction in {"USES", "BOTH"}:
                materials = {session_uid(s.material): s.material for s in obj.material_slots if s.material}
                native = getattr(bpy.data, "user_map", None)
                if native and len(bpy.data.objects) <= self.max_list:
                    complete = complete and self._read_uses_native(window, obj, materials, native, work, scan_limit, result)
                else:
                    complete = complete and self._read_uses_scan(window, obj, materials, work, scan_limit, result)
                    if native:
                        complete = False
        except BudgetExceeded:
            complete = False
        unique = {dump(edge): edge for edge in result if kinds is None or edge["kind"] in kinds}
        return [unique[k] for k in sorted(unique)], complete

    def _read_uses_native(self, window, obj, materials, native, work, scan_limit, result):
        """O(1) incoming-user resolution via `bpy.data.user_map` (avoids O(N_scene) full scan)."""
        in_scene = {session_uid(o): o for o in islice(window.scene.objects, scan_limit)}
        complete = len(window.scene.objects) <= scan_limit
        work.take(items=max(1, len(bpy.data.objects)))
        target_handle = self.object_handle(obj)
        target_ref = self.object_ref(obj)

        # 1. Incoming users of `obj` (Objects + Cameras for `dof.focus_object`).
        direct_users = native(subset=[obj], value_types={"OBJECT", "CAMERA"}).get(obj, ())
        work.take(items=1)
        obj_candidates = {}
        cam_users = []
        for user in direct_users:
            if isinstance(user, bpy.types.Object):
                uid = session_uid(user)
                if user != obj and uid in in_scene:
                    obj_candidates[uid] = user
            elif isinstance(user, bpy.types.Camera):
                cam_users.append(user)
        if cam_users:
            cam_map = native(subset=cam_users, value_types={"OBJECT"})
            work.take(items=1)
            for cam in cam_users:
                for user in cam_map.get(cam, ()):
                    uid = session_uid(user)
                    if user != obj and uid in in_scene:
                        obj_candidates[uid] = user

        known = set()
        for other in obj_candidates.values():
            work.take(items=1)
            for edge in self.edges(other, work):
                if edge["to"].get("object") == target_handle:
                    result.append(dict(edge, direction="USE"))
                    known.add(edge["from"].get("object"))
        for user in direct_users:
            if isinstance(user, bpy.types.Object) and user != obj and session_uid(user) in in_scene:
                work.take(items=1)
                if self.object_handle(user) not in known:
                    result.append({"kind": "ID_USER", "direction": "USE",
                                   "from": self.object_ref(user), "to": target_ref})

        # 2. SHARED_DATA: skip immediately when data has <= 1 user.
        data_peers = {}
        if obj.data is not None and getattr(obj.data, "users", 2) > 1:
            data_users = native(subset=[obj.data], value_types={"OBJECT"}).get(obj.data, ())
            work.take(items=1)
            data_res = self.resource(obj.data)
            for other in data_users:
                if other != obj and session_uid(other) in in_scene and other.data == obj.data:
                    work.take(items=1)
                    data_peers[session_uid(other)] = other
                    result.append({"kind": "SHARED_DATA", "direction": "USE",
                                   "from": self.object_ref(other), "to": target_ref, "resource": data_res})

        # 3. SHARED_MATERIAL: resolve both OBJECT and DATA-linked slots. A material with one user can still be shared:
        # when that user is this object's shared data, every object on the data shows its data-linked slots (the scan
        # path compares each object's effective slots). Those objects are the data peers step 2 found, so they are
        # candidates without another user_map pass; only a material with more users is resolved through user_map.
        shared_mats = [m for m in materials.values() if getattr(m, "users", 2) > 1]
        mat_obj_candidates = dict(data_peers) if materials else {}   # No material of its own: nothing to share.
        if shared_mats:
            mat_map = native(subset=shared_mats, value_types=set(_DATA_VALUE_TYPES))
            work.take(items=1)
            data_holders = []
            for mat in shared_mats:
                for user in mat_map.get(mat, ()):
                    if isinstance(user, bpy.types.Object):
                        uid = session_uid(user)
                        if user != obj and uid in in_scene:
                            mat_obj_candidates[uid] = user
                    else:
                        data_holders.append(user)
            if data_holders:
                data_obj_map = native(subset=data_holders, value_types={"OBJECT"})
                work.take(items=1)
                for holder in data_holders:
                    for other in data_obj_map.get(holder, ()):
                        uid = session_uid(other)
                        if other != obj and uid in in_scene:
                            mat_obj_candidates[uid] = other
        for other in mat_obj_candidates.values():
            work.take(items=1)
            shared = {session_uid(s.material): s.material for s in other.material_slots
                      if s.material and session_uid(s.material) in materials}
            for material in shared.values():
                result.append({"kind": "SHARED_MATERIAL", "direction": "USE",
                               "from": self.object_ref(other), "to": target_ref,
                               "resource": self.resource(material, "MATERIAL")})
        return complete

    def _read_uses_scan(self, window, obj, materials, work, scan_limit, result):
        target_handle = self.object_handle(obj)
        for other in islice(window.scene.objects, scan_limit):
            work.take(items=1)
            if other == obj:
                continue
            for edge in self.edges(other, work):
                if edge["to"].get("object") == target_handle:
                    result.append(dict(edge, direction="USE"))
            if obj.data and other.data == obj.data:
                result.append({"kind": "SHARED_DATA", "direction": "USE", "from": self.object_ref(other),
                               "to": self.object_ref(obj), "resource": self.resource(obj.data)})
            shared = {session_uid(s.material): s.material for s in other.material_slots
                      if s.material and session_uid(s.material) in materials}
            for material in shared.values():
                result.append({"kind": "SHARED_MATERIAL", "direction": "USE", "from": self.object_ref(other),
                               "to": self.object_ref(obj), "resource": self.resource(material, "MATERIAL")})
        return len(window.scene.objects) <= scan_limit
