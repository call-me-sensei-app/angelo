# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Combine exact supported object/dependency state into immutable field hashes."""

from itertools import islice
import time
import bpy
from . import exact_fence, field_encodings, native_fingerprint, native_scene_pass
from .id_session import original_id, original_uid
from .scene_read_fields import MODIFIER_FIELDS, MODIFIER_OBJECT_COLLECTIONS, KNOWN_CONSTRAINTS
from .action_flesh_dependencies import collider_scene_settings
from .scene_dependency_revisions import capture_dependencies, nested_limitations as _nested_limitations
from .scene_read_values import (BudgetExceeded, SceneQueryError, hash_value, label,
                                vector, session_uid, unreadable_revision)
from .action_properties import OBJECT as _OBJECT_OWNER, PROPERTY_PATHS, plain
from .generic_settings import foreign_ids, object_pointers
from .refusal_codes import coded
from .rna_fields import read_optional

# Object settings property_set can write, so the observed revision binds them.
OBJECT_SETTING_PATHS = tuple(path for path, spec in PROPERTY_PATHS.items() if spec[0] == _OBJECT_OWNER and spec[1] is None)
# Curve and text data are covered by their complete exact RNA (splines, points,
# body and formatting), bounded by this many recursive items.
MAX_CURVE_DATA_ITEMS = 200000
MAX_POINTCLOUD_POINTS = 2_000_000
MAX_POINTCLOUD_BYTES = 64 * 1024 * 1024
_PC_ATTR_SPECS = {
    "FLOAT": ("value", 1, "float32", 4),
    "INT": ("value", 1, "int32", 4),
    "BOOLEAN": ("value", 1, "bool", 1),
    "FLOAT2": ("vector", 2, "float32", 8),
    "FLOAT_VECTOR": ("vector", 3, "float32", 12),
    "FLOAT_COLOR": ("color", 4, "float32", 16),
    "BYTE_COLOR": ("color", 4, "float32", 16),
    "QUATERNION": ("value", 4, "float32", 16),
}

# The detach scope of each scoped revision an observation offered (``flesh_detach``), by that revision: binding
# rehashes exactly the scope the agent observed (``program_flesh.bind_revision``), whatever is readable by then. A
# bounded record, oldest first out; a revision it no longer holds binds as an ordinary observation would.
MAX_DETACH_SCOPES = 512
_detach_scopes = {}


def remember_detach_scope(revision, modifiers):
    _detach_scopes.pop(revision, None)
    _detach_scopes[revision] = tuple(modifiers)
    while len(_detach_scopes) > MAX_DETACH_SCOPES:
        oldest = next(iter(_detach_scopes), None)
        if oldest is None:
            break
        del _detach_scopes[oldest]


def observed_detach_scope(revision):
    return _detach_scopes.get(revision)


def _object_setting(obj, path):
    """Walk an admitted path by declaration, including registered PropertyGroups."""
    value = obj
    for name in path.split("."):
        value = read_optional(value, name)
    return plain(value)


@exact_fence.reads_only
def collection_memberships(wanted, deadline, max_links):
    """Session_uid -> linking collections for the objects in `wanted`, or None.

    Matches Object.users_collection membership and order: Main collections in
    bpy.data order, then each scene's master collection in bpy.data.scenes order.
    That property is implemented in Python and rescans every collection's object
    list on each call, so per-object reads made whole-scene passes quadratic in
    the object count. This index visits every collection link once per pass but
    records only the pass's own objects, so its memory follows the bound scene
    even when other scenes or linked libraries hold many more links.

    The index is all-or-nothing: it returns None once the pass deadline passes
    (checked every 4,096 links) or the recorded links exceed max_links, and
    callers then read users_collection per object as before. A partial index is
    never returned or retained.
    """
    native = native_fingerprint.collection_memberships(bpy, wanted, max_links, deadline)
    if native is not native_fingerprint.FALLBACK:
        return native
    memberships = {}
    links = 0
    for owner in [*bpy.data.collections, *(scene.collection for scene in bpy.data.scenes)]:
        for index, member in enumerate(owner.objects):
            if index % 4096 == 0 and time.monotonic() > deadline:
                return None
            identity = original_uid(member)
            if identity in wanted:
                links += 1
                if links > max_links:
                    return None
                memberships.setdefault(identity, []).append(owner)
    return memberships


class MembershipReader:
    """obj -> tuple of its linking collections, from a complete index when there is one; without it each object's
    ``users_collection`` walks the file's collection links, so a caller reading many objects asks ``ensure_index``
    and stops at ``deadline`` (scene_query_results.matching_objects)."""

    def __init__(self, memberships, deadline=None):
        self.memberships, self.deadline = memberships, deadline

    def ensure_index(self):
        return self.memberships is not None

    def __call__(self, obj):
        if self.memberships is None:
            return tuple(obj.users_collection)
        return tuple(self.memberships.get(original_uid(obj), ()))


def membership_reader(memberships, deadline=None):
    """Return obj -> tuple of its linking collections, preferring a complete index (``MembershipReader``)."""
    return MembershipReader(memberships, deadline)


def _dependency_targets(obj, unsupported):
    """UID -> (object, exclusively Mirror origin), with ordinary roles dominant.

    Mirror reads its origin's object transform, not its evaluated geometry.
    Retain every edge's role before deduplication: another use of the same
    object must keep the ordinary nested-modifier guard, in either order.
    """
    constraints = list(obj.constraints) + ([c for b in obj.pose.bones for c in b.constraints] if obj.pose else [])
    edges = [(obj.parent, False), *([(obj.data.dof.focus_object, False)] if obj.type == "CAMERA" else []),
             *[(read_optional(m, f), f == "mirror_object" and m.type == "MIRROR")
               for m in obj.modifiers for f in MODIFIER_FIELDS.get(m.type, ())
               if f not in MODIFIER_OBJECT_COLLECTIONS.get(m.type, ())],
             *[(target, False) for m in obj.modifiers if m.type not in MODIFIER_FIELDS for target in object_pointers(m)],
             *[(target, False) for p in read_optional(obj, "particle_systems", ()) if p.settings for target in object_pointers(p.settings)],
             *[(read_optional(c, f), False) for c in constraints for f in ("target", "pole_target", "space_object")],
             *[(read_optional(t, "target"), False) for c in constraints for t in read_optional(c, "targets", ())],
             *[(target, False) for c in obj.constraints if c.type not in KNOWN_CONSTRAINTS for target in object_pointers(c)]]
    targets = {}
    for value, mirror_only in edges:
        if isinstance(value, bpy.types.Object) and value != obj:
            uid = session_uid(value)
            if uid in targets:
                mirror_only = mirror_only and targets[uid][1]
            targets[uid] = value, mirror_only
        elif isinstance(value, bpy.types.Collection):
            unsupported.append("collection_instance_or_modifier_dependency")
    return targets


class ObjectFingerprinter:
    """Combine fresh readers with explicitly supplied identity/metric services.

    Identity and cache state remain owned by scene_queries. Only callbacks,
    reader services, bounds and the owner's counters are retained here.
    """
    def __init__(self, metadata, geometry, object_handle, object_ref, resource,
                 current_epoch, selection, visibility, counters, max_list):
        self.metadata = metadata
        self.geometry = geometry
        self.object_handle = object_handle
        self.object_ref = object_ref
        self.resource = resource
        self.current_epoch = current_epoch
        self.selection = selection
        self.visibility = visibility
        self.counters = counters
        self.max_list = max_list

    def curve_data(self, obj, work, unsupported, objects_are_rows=False):
        """Exact digest of a curve or text datablock, or a stated limitation. ``objects_are_rows``: its bevel and taper
        objects are rows of the same revision (a Flesh collider's closure), so they limit nothing."""
        from .program_dependencies import _rna_values
        from .program_jobs import ProgramError
        from .exact_fence import current
        data = obj.data
        if data is None:
            unsupported.append("missing_curve_data")
            return hash_value(None)
        if not objects_are_rows and (read_optional(data, "bevel_object") is not None
                                     or read_optional(data, "taper_object") is not None):
            unsupported.append("curve_object_dependency")
        budget = [MAX_CURVE_DATA_ITEMS, MAX_CURVE_DATA_ITEMS * 8]
        try:
            value = _rna_values(data, budget=budget)
        except ProgramError as error:
            if current() is not None and "rna_type" in error.details:
                raise
            unsupported.append("curve_data_budget")
            return hash_value(None)
        work.take(items=MAX_CURVE_DATA_ITEMS - budget[0])
        return hash_value([value, self.shape_keys(obj, work)])

    def pointcloud_data(self, obj, work, unsupported):
        """Exact bounded digest of a Blender 5.3 PointCloud (including 3DGS splat clouds and binding attributes)."""
        import hashlib
        data = obj.data
        if data is None:
            unsupported.append("missing_pointcloud_data")
            return hash_value(None)
        n_pts = int(len(getattr(data, "points", ()) or ()))
        if n_pts > MAX_POINTCLOUD_POINTS:
            unsupported.append("pointcloud_data_budget")
            return hash_value(None)
        pc_type = str(read_optional(data, "type", "POINTCLOUD") or "POINTCLOUD")
        work.take(items=1)
        try:
            import numpy as np
        except ImportError:
            np = None
        rows = []
        total_bytes = 0
        for attr in sorted(getattr(data, "attributes", ()) or (), key=lambda a: a.name):
            dom = str(getattr(attr, "domain", "") or "")
            if dom != "POINT":
                continue
            dt = str(getattr(attr, "data_type", "") or "")
            spec = _PC_ATTR_SPECS.get(dt)
            if spec is None:
                unsupported.append("unfingerprinted_pointcloud_attr:" + dt)
                continue
            field, width, np_dt, stride = spec
            n_bytes = n_pts * stride
            total_bytes += n_bytes
            if total_bytes > MAX_POINTCLOUD_BYTES:
                unsupported.append("pointcloud_data_budget")
                return hash_value(None)
            work.take(items=1, packed=n_bytes)
            if n_pts == 0:
                dig = "empty"
            elif np is not None:
                buf = np.empty(n_pts * width, dtype=getattr(np, np_dt))
                attr.data.foreach_get(field, buf)
                dig = hashlib.sha256(memoryview(buf).cast("B")).hexdigest()
            else:
                unsupported.append("pointcloud_numpy_unavailable")
                continue
            rows.append([label(attr.name), dt, dom, dig])
        return hash_value([pc_type, n_pts, rows])

    def shape_keys(self, obj, work):
        """A lattice's or curve's shape keys and its shape-key display settings (``shape_key_state``); None with
        no keys. The data's own RNA names its Key only by identity, so without this a key's value, mute or pin
        changed what the object (and every mesh it deforms) evaluates to under one exact revision (recorded
        2026-11-05). A mesh's keys are read with its geometry (scene_geometry)."""
        from .shape_key_state import key_digest, owner_settings
        key = read_optional(obj.data, "shape_keys")
        if key is None:
            return None
        return hash_value([owner_settings(obj), key_digest(key, obj.type, work)])

    def _transform_dict(self, obj):
        axis_angle = read_optional(obj, "rotation_axis_angle")
        return {"location": vector(obj.location), "rotation_mode": obj.rotation_mode,
                "rotation_euler": vector(obj.rotation_euler), "rotation_quaternion": vector(obj.rotation_quaternion),
                "rotation_axis_angle": vector(axis_angle) if axis_angle is not None else None,
                "scale": vector(obj.scale), "matrix_world": [vector(row) for row in obj.matrix_world],
                "matrix_parent_inverse": [vector(row) for row in obj.matrix_parent_inverse],
                "delta_location": vector(obj.delta_location), "delta_rotation_euler": vector(obj.delta_rotation_euler),
                "delta_rotation_quaternion": vector(obj.delta_rotation_quaternion), "delta_scale": vector(obj.delta_scale),
                "parent": self.object_ref(obj.parent) if obj.parent else None, "parent_type": obj.parent_type,
                "parent_bone": label(obj.parent_bone), "lock_location": list(obj.lock_location),
                "lock_rotation": list(obj.lock_rotation), "lock_scale": list(obj.lock_scale)}

    @exact_fence.reads_only
    def capture(self, window, obj, work, collections_of=None, *, include_transform=False,
                detaching=(), offer_detach=True, native=True):
        """Small immutable field hashes plus allowlisted metadata; all mutable deps.

        Whole-scene passes supply collections_of from membership_reader(); a
        single-object capture reads Object.users_collection once instead.
        A scoped capture skips geometry reached through the named Flesh modifier assignments.
        Their settings and pointer identities still contribute to the scoped hash.
        ``native`` False: a bulk native pass already declined this object, so it is not asked again.
        """
        from . import recovery_evidence
        obj = original_id(obj)
        epoch = self.current_epoch()
        native_state = (native_scene_pass.capture_single_object(
            window, obj, work, epoch, self.object_handle, context_hash,
            self.counters, self.max_list, 80000) if native and not detaching else None)
        if native_state is not None:
            if epoch != self.current_epoch():
                raise coded(SceneQueryError("Document IDs were replaced during observation; search again"),
                            "STALE_REVISION")
            if include_transform or recovery_evidence.active():
                native_state["captured"]["transform"] = self._transform_dict(obj)
            recovery_evidence.object_capture(native_state)
            return native_state
        self.counters["exact_checks"] += 1
        handle = self.object_handle(obj)
        users = collections_of(obj) if collections_of is not None else tuple(obj.users_collection)
        summary = dict(self.object_ref(obj), data=self.resource(obj.data) if obj.data else None,
                       selected=self.selection(window, obj), visible=self.visibility(window, obj), mode=obj.mode,
                       collections=[label(c.name) for c in islice(users, 32)],
                       collection_count=len(users), active=window.view_layer.objects.active == obj,
                       asset=self.resource(obj, "OBJECT").get("asset"))
        fields = {"name": hash_value(summary["name"]), "selection": hash_value([summary["selected"], summary["active"]]),
                  "visibility": hash_value([summary["visible"], obj.hide_viewport, obj.hide_render, obj.hide_select]),
                  "collections": hash_value([len(users), [[session_uid(c), label(c.name)] for c in islice(users, self.max_list)]]), "mode": hash_value(obj.mode),
                  "data": hash_value(summary["data"]), "asset": hash_value(summary["asset"])}
        complete, blocked = True, ()
        unsupported = []
        captured = {}
        native_transform = None
        encodings = {}   # Labels of fields whose reader varies (field_encodings); the rest take PYTHON.
        try:
            work.take(items=1)
            if len(users) > self.max_list:
                raise BudgetExceeded()
            captured["invalidation_ids"] = [session_uid(window.scene), *[session_uid(c) for c in users]]
            if obj.mode == "SCULPT":
                unsupported.append("live_sculpt_surface_requires_exact_sculpt_observation")
            if read_optional(obj, "rigid_body") or read_optional(obj, "rigid_body_constraint"):
                unsupported.append("physics_or_particle_dependency")
            if len(read_optional(obj, "particle_systems", ())):
                # Each system's ParticleSettings (per-system settings are the modifier's generic paths).
                from .action_particles import systems_revision
                fields["particles"] = systems_revision(obj, work, unsupported)
            field = read_optional(obj, "field")
            if read_optional(field, "type", "NONE") != "NONE":
                # A force field (property_set field.* paths): its writable settings, unless it uses a datablock.
                from .generic_settings import values as generic_values
                if foreign_ids(field):
                    unsupported.append("force_field_configuration")
                else:
                    fields["force_field"] = hash_value(generic_values(field, lambda value: label(value.name)))
            if read_optional(obj, "instance_type", "NONE") != "NONE" or (obj.type == "EMPTY" and obj.data is not None):
                unsupported.append("instancing_or_empty_image_dependency")
            native_transform = native_fingerprint.transform_digest(obj)
            if native_transform is None or include_transform or recovery_evidence.active():
                captured["transform"] = self._transform_dict(obj)
            fields["transform"] = native_transform if native_transform is not None else hash_value(captured["transform"])
            if obj.type in {"CURVE", "FONT"}:
                fields["curve_data"] = self.curve_data(obj, work, unsupported)
            if obj.type == "GREASEPENCIL":  # Layers, frames and drawings: its complete exact RNA, as for curves.
                fields["grease_pencil_data"] = self.curve_data(obj, work, unsupported)
            if obj.type == "CURVES":  # Hair curves: bounded exact BLAKE2b-256 over offsets, attributes, surface & shape keys.
                from .studios.anyhair.curves_fingerprint import fingerprint_hair_curves
                fields["curves_data"] = fingerprint_hair_curves(obj, work, unsupported, self.shape_keys, self.resource)
            if obj.type == "POINTCLOUD":  # Native PointCloud / 3DGS splat clouds: bounded exact attribute SHA-256.
                fields["pointcloud_data"] = self.pointcloud_data(obj, work, unsupported)
            camera_light = self.metadata.camera_light(obj, work)
            if camera_light is not None:
                # Only camera/light revisions gain this field; others are unchanged.
                captured["camera_light"] = camera_light
                fields["camera_light"] = hash_value(camera_light)
            mesh = self.geometry.mesh(obj, work)
            encodings["geometry"] = field_encodings.mesh_encoding(mesh)
            captured["mesh"] = mesh
            fields["geometry"] = mesh["geometry_revision"] if mesh else hash_value(None)
            modifiers, unsupported_modifiers = self.metadata.modifiers(obj, work)
            captured["modifiers"] = modifiers
            fields["modifiers"] = hash_value(modifiers)
            unsupported.extend(unsupported_modifiers)
            settings = [_object_setting(obj, path) for path in OBJECT_SETTING_PATHS]
            if obj.type == "MESH":
                # Blender's generated rest_position can replace a stored one in what the modifiers read: every mesh,
                # so a program that adds the first Flesh is fenced against the flag changing before it binds.
                settings.append(bool(read_optional(obj, "add_rest_position_attribute", False)))
            if any(modifier["type"] == "FLESH" for modifier in modifiers):
                fields["collider_scene_settings"] = hash_value(collider_scene_settings(window.scene))
            fields["settings"] = hash_value(settings)
            native_mats = native_fingerprint.materials_digest(obj, work, self.resource, self.max_list)
            if native_mats is not None:
                encodings["materials"] = "materials:native"
                mat_rows, mat_uids = native_mats
                captured["invalidation_ids"].extend(mat_uids)
                fields["materials"] = hash_value(mat_rows)
            else:
                materials = self.metadata.materials(obj, work)
                captured["materials"] = materials
                fields["materials"] = hash_value(materials)
            rig = self.metadata.rig(obj, work)
            captured["rig"] = rig
            fields["rig"] = hash_value(rig)
            if obj.type == "ARMATURE" and obj.data is not None:
                # Every value bone_set writes (and the armature data's settings), B-Bone handles included.
                from .bone_state import armature_state
                fields["bones"] = hash_value(armature_state(obj, work, lambda value: label(value.name)))
            unsupported.extend("constraint:" + c.type for c in obj.constraints
                               if c.type not in KNOWN_CONSTRAINTS and foreign_ids(c))
            if obj.pose:
                unsupported.extend("constraint:" + c.type for b in obj.pose.bones for c in b.constraints if c.type not in KNOWN_CONSTRAINTS)
            animation = {"object": self.metadata.animation(obj, work), "data": self.metadata.animation(obj.data, work) if obj.data else None,
                         "shape_keys": self.metadata.animation(key, work) if (key := read_optional(obj.data, "shape_keys")) else None,
                         "materials": [self.metadata.animation(s.material, work) for s in obj.material_slots if s.material]}
            captured["animation"] = animation
            fields["animation"] = hash_value(animation)
            if any(a and any(not d["native"] for d in a["drivers"])
                   for a in [animation["object"], animation["data"], animation["shape_keys"], *animation["materials"]]):
                unsupported.append("animation_driver_expressions")  # Only a driver Blender cannot evaluate natively.
            if obj.type == "LATTICE":
                fields["lattice_data"] = self.lattice_data(obj, work, unsupported)
            from .node_graph_check import trees_revision  # Every node setting and frame node_edit can write.
            trees = trees_revision(obj, work, unsupported)
            if trees is not None:
                fields["node_trees"] = trees
            from .operator_state import revision_state  # What operator_run can change beyond the fields above.
            fields["operator_state"] = hash_value(revision_state(obj, work))
            if obj.type not in {"MESH", "EMPTY", "ARMATURE", "CAMERA", "LIGHT", "CURVE", "FONT", "LATTICE", "GREASEPENCIL",
                                "CURVES", "POINTCLOUD"}:
                # Descriptive queries remain available. Do not use incomplete data
                # coverage to authorize arbitrary native edits to another ID type.
                unsupported.append("unfingerprinted_data:" + obj.type)
            # Modifiers/constraints can depend on other geometry. Hash those original
            # targets too, but never recurse cycles or produce evaluated pointers.
            targets = _dependency_targets(obj, unsupported)
            if obj.instance_collection:
                unsupported.append("collection_instance_or_modifier_dependency")
            complete, blocked = capture_dependencies(self, window.scene, obj, work, targets, fields, captured,
                                                     unsupported, detaching, offer_detach and not detaching, encodings)
        except BudgetExceeded:
            complete = False
        unsupported.extend(_nested_limitations([captured, summary]))
        if epoch != self.current_epoch():
            raise coded(SceneQueryError("Document IDs were replaced during observation; search again"),
                        "STALE_REVISION")
        exact = complete and not unsupported
        # Stillness only where a revision is given: a capture that is not exact keeps the frame.
        state_still = exact and _still(obj, work)
        fields["context"] = context_hash(window, state_still, window.scene.frame_current,
                                         read_optional(window.scene, "frame_subframe", 0.0))
        revision_parts = [handle, fields, detaching] if detaching else [handle, fields]
        summary.update(revision_exact=exact, object_revision=hash_value(revision_parts) if exact else None,
                       program_revision_supported=exact,
                       revision_limitations=sorted(set(unsupported)))
        if not complete:
            summary["uncertain_reason"] = "original_state_work_budget"
        elif unsupported:
            summary["uncertain_reason"] = "untracked_mutable_configuration"
        if not exact and captured.get("flesh_blockers"):
            # Which Flesh collider input stopped the revision, why, and the way out (review tk-flesh6 MUST 5).
            summary["flesh_blockers"] = {
                "inputs": captured["flesh_blockers"],
                "note": ("A contact-dependent typed edit of this body reads these collider inputs: remove the "
                         "collider from its collection, detach that Flesh first (flesh_detach), use flesh_detach "
                         "for a contact-free APPLY edit (materials, rename, visibility, collections, display "
                         "properties), or make the change with a script.")}
        if not exact and blocked:
            # Skipping one collider edge never excuses a limitation on the body itself or on a dependency
            # still reached by another edge. Recheck that portion in the same observation budget.
            projected = self.capture(window, obj, work, lambda _: users, detaching=blocked, offer_detach=False,
                                     native=False)
            if projected["exact"]:
                remember_detach_scope(projected["summary"]["object_revision"], blocked)
                summary["flesh_detach"] = {
                    "handle": handle, "revision": projected["summary"]["object_revision"], "modifiers": list(blocked),
                    "note": ("Use in write_set with leading modifier_configure (colliders set to null) or "
                             "modifier_remove for every listed modifier, or with a contact-free APPLY edit "
                             "(materials, rename, visibility, collections, display/material properties).")}
        if native_transform is not None:
            encodings["transform"] = field_encodings.NATIVE_TRANSFORM   # As the native fast pass's.
        # An inexact capture never proved the object frame-independent: its context holds the frame regardless.
        encodings["context"] = field_encodings.CONTEXT if exact else "context:unproven"
        state = {"summary": summary, "fields": fields, "captured": captured, "exact": exact, "still": state_still,
                 "encoding": field_encodings.PYTHON, "encodings": encodings}
        if not detaching:
            recovery_evidence.object_capture(state)
        return state

    def lattice_data(self, obj, work, unsupported):
        """A lattice cage: its writable settings, every point's deformed position and its shape keys (bounded)."""
        points = obj.data.points
        if len(points) > 4096:
            unsupported.append("lattice_size")
            return None
        work.take(items=len(points) + 8)
        from .generic_settings import values as generic_values
        return hash_value([generic_values(obj.data, lambda value: label(value.name)), [vector(p.co_deform) for p in points],
                           self.shape_keys(obj, work)])

    def revision(self, window, obj, work, *, detaching=()):
        """The exact object_revision, or the ``SceneQueryError`` naming why it is not exact."""
        state = self.capture(window, obj, work, detaching=detaching, offer_detach=False)
        return require_exact(state)["summary"]["object_revision"]

    def revision_at_frame(self, window, obj, work, frame_current):
        """The object_revision with only the context field's frame replaced by ``frame_current``.

        Equal to a declared revision observed at that frame exactly when every
        other field is unchanged, so a frame-only move is provable (program_context).
        For an object nothing moves in time it is the frame-free revision (``context_field``).
        One capture both gates exactness and is hashed: an incomplete (over
        budget) or untracked one raises ``SceneQueryError``, never a partial hash.
        """
        state = require_exact(self.capture(window, obj, work, offer_detach=False))
        fields = dict(state["fields"], context=context_hash(window, state["still"], frame_current, 0.0))
        if state.get("native_fast"):
            return native_scene_pass.fast_object_revision(state["summary"]["object"], fields)
        return hash_value([state["summary"]["object"], fields])


def _still(obj, work):
    """``revision_time.still``, remembered for the pass in its budget's shared reads and charged one item."""
    from .revision_time import still, still_in_pass
    try:
        work.take(items=1)
    except BudgetExceeded:
        return False  # Out of work: the frame stays in, as before.
    memo = getattr(work, "shared", None)
    return still_in_pass(obj, memo) if isinstance(memo, dict) else still(obj)


def context_hash(window, still, frame_current, frame_subframe=0.0):
    """The ``context`` field: the view layer, with the frame (and a subframe that is not 0) unless ``still``.

    The subframe joins only when it is not 0, so every revision observed on a whole frame keeps its value; a
    Wave or other time-dependent result at frame 10.5 is not the one at frame 10.
    """
    layer_uid = window.view_layer.angelo_lifetime
    if still:
        return hash_value([None, layer_uid])
    frame = [frame_current, float(frame_subframe)] if frame_subframe else frame_current
    return hash_value([frame, layer_uid])


def context_field(window, obj, frame_current):
    """The revision's context: the view layer, and the frame only where the object's state can depend on it.

    Fields above hash original data; an object's evaluated state (a Wave or
    geometry-nodes result, an animated or driven value, a constraint, a parent,
    physics) can change with the frame without any of them changing, so the
    frame guards that. An object nothing can move in time
    (``revision_time.still``) observed at one frame is exactly what it is at
    another, so its revision leaves the frame out: a script's or the person's
    frame change does not stale bindings it cannot affect. Whether the frame
    is in is itself hashed (None versus a number), so an object that gains
    animation or a time-dependent modifier changes revision.
    """
    from .revision_time import still
    return context_hash(window, still(obj), frame_current)


def require_exact(state):
    """A capture whose revision is exact, else the ``SceneQueryError`` naming why it is not."""
    if not state["exact"]:
        summary = state["summary"]
        budget = ["original_state_work_budget"] if summary.get("uncertain_reason") == "original_state_work_budget" else []
        raise unreadable_revision(sorted(set(summary.get("revision_limitations") or []) | set(budget))
                                  or ["original_state_work_budget"])
    return state


def dependency_ids(state):
    ids, stack = set(), [state]
    while stack:  # An explicit stack: the same set as a recursive walk, without a call per container.
        value = stack.pop()
        if isinstance(value, dict):
            ids.update(value.get("invalidation_ids", ()))
            for field in ("object", "id"):
                item = value.get(field)
                if type(item) is str and (item.startswith("scn:") or item.startswith("dat:")):
                    ids.add(int(item.rsplit(":", 1)[1]))
            stack.extend(value.values())
        elif isinstance(value, list):
            stack.extend(value)
    return frozenset(ids)
