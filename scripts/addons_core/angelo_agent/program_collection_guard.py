# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Collection content-editability validation matching Blender's ``BKE_collection_is_content_editable``.

Blender refuses ``Collection.objects.link``, ``Collection.objects.unlink`` and
``Collection.children.link`` whenever a collection is a library override, is linked / not editable,
or belongs to a collection importer (``collection.cc:1586``, ``rna_collection.cc:243``).
Validate planned destinations, planned creations (whose parent is the scene's master collection) and
membership mutations at bind time, before publishing a preview, and immediately before Apply's live
writes so uncommittable previews never publish and commit never starts live mutations doomed to fail.

Known limit: Blender's native ``BKE_collection_is_content_editable`` predicate is not exposed to
Python. For a reopened file containing a library-overridden ``Scene`` whose master collection was
made local/editable by Blender's load validator (``blend_validate.cc:237``), this guard conservatively
refuses edits to the overridden Scene's master collection.
"""

from . import exact_fence
from .program_jobs import ProgramError
from .program_names import NAMED, committed_name

MASTER_COLLECTION = "Scene Collection"
PLANNED_COLLECTION = object()  # Sentinel for a collection created earlier by the same program.
_CREATED_OBJECT_KINDS = frozenset({
    "create_primitive", "create_object", "camera_create", "light_create",
    "armature_create", "create_lathe", "create_sweep", "anime_character_base", "scene_studio_setup",
    "stylized_hair_panel", "stylized_hair_wall", "stylized_hair_braid", "stylized_hair_spec",
    "hair_multiview_trace", "garment_pattern_create", "rig_transfer",
})


def staged_alias_membership(extras, reference):
    """The collection names ``reference`` holds on the stage after every staged edit (program order)."""
    memberships = extras.get("memberships", {})
    if reference in memberships:
        return list(memberships[reference])
    if reference.startswith("$"):
        source = extras.get("duplicate_sources", {}).get(reference)
        return staged_alias_membership(extras, source) if source else [MASTER_COLLECTION]
    return list(extras.get("live_memberships", {}).get(reference, [MASTER_COLLECTION]))


def staged_membership(stage, obj, alias):
    """The collection names a new object holds on the stage after every staged edit (program order); None when
    staging recorded none, which commit treats as a fault rather than guessing the Scene Collection."""
    if alias is not None:
        return staged_alias_membership(stage.extras, alias)
    # No alias: a separated part (its target's collections when it was separated) or an unaliased create, by the
    # name commit gives it, followed across suspensions (program_names._unaliased, stage_new_objects.follow).
    named = stage.extras.get(NAMED, {})
    public = committed_name(stage.extras, obj)
    members = named.get(public, named.get(obj.name))
    return list(members) if members is not None else None


def collection_content_uneditable_reason(collection, *, scene=None):
    """Match Blender's ``BKE_collection_is_content_editable`` (``collection.cc:1586``), or None if editable.

    Known limit: an overridden ``Scene`` whose master collection became local on reload
    (``blend_validate.cc:237``) is conservatively refused because the native predicate is not exposed to Python.
    """
    if getattr(collection, "override_library", None) is not None:
        return "is a library override"
    if scene is not None and collection == getattr(scene, "collection", None):
        if getattr(scene, "override_library", None) is not None:
            return "belongs to a library-overridden scene"
        if getattr(scene, "library", None) is not None or not getattr(scene, "is_editable", True):
            return "belongs to a linked or non-editable scene"
    if getattr(collection, "library", None) is not None or not getattr(collection, "is_editable", True):
        return "is linked or not editable"
    if getattr(collection, "importer", None) is not None:
        return "belongs to a collection importer"
    return None


def local_collection_name_taken(name, *, collections=None):
    """Whether Main already holds a local (non-library) collection named ``name``.

    Blender's local ``ID_GR`` name table is Main-wide across all scenes, whereas a linked library
    collection of the same name is a separate ``(name, library)`` ID. Shared by staging
    (``action_object_management.link_collection``), pre-write validation
    (``_validate_planned_collections``), and commit creation (``_create_collections``).
    """
    if collections is None:
        try:
            import bpy
        except ImportError:
            return False
        collections = getattr(getattr(bpy, "data", None), "collections", None)
    if collections is None:
        return False
    getter = getattr(collections, "get", None)
    if callable(getter):
        if isinstance(collections, dict):
            if (name, None) in collections:
                return collections[(name, None)] is not None
            found = collections.get(name)
            return found is not None and getattr(found, "library", None) is None
        return getter((name, None)) is not None
    return any(col.name == name and getattr(col, "library", None) is None for col in collections)


def live_collection_lookup(scene, *, created_collections=()):
    """Return ``(collections, local_by_name, linked_by_name, resolve)`` for ``scene``.

    When ``created_collections`` is given, ``resolve(name)`` matches commit's state after
    ``_create_collections`` (``program_commit.py:261``): planned collections resolve to
    ``PLANNED_COLLECTION`` ahead of live collections.
    """
    from .program_objects import _scene_collections
    collections = list(_scene_collections(scene))
    local_by_name = {col.name: col for col in collections if getattr(col, "library", None) is None}
    linked_by_name = {col.name: col for col in collections if getattr(col, "library", None) is not None}
    planned = frozenset(created_collections)

    def resolve(name):
        if name in planned:
            return PLANNED_COLLECTION
        if name == MASTER_COLLECTION:
            return scene.collection
        if name in local_by_name:
            return local_by_name[name]
        return linked_by_name.get(name)

    return collections, local_by_name, linked_by_name, resolve


def _object_memberships(collections, objects):
    """Map object pointer -> [collections containing it] in a single pass over ``collections``."""
    buckets = {obj.as_pointer(): [] for obj in objects}
    if not buckets or not collections:
        return buckets
    for col in collections:
        for item in col.objects:
            bucket = buckets.get(item.as_pointer())
            if bucket is not None:
                bucket.append(col)
    return buckets


def record_collections(scene, stage):
    """Record the bound scene's collection names, editability and each declared object's memberships."""
    collections, local_by_name, _linked, _resolve = live_collection_lookup(scene)
    stage.extras["scene_collections"] = [col.name for col in collections]
    # A library collection cannot hold a local object, and never stands for a local one of its name.
    stage.extras["linked_collections"] = sorted({
        col.name for col in collections if getattr(col, "library", None) is not None and col.name not in local_by_name})
    uneditable = {}
    for col in collections:
        if getattr(col, "library", None) is not None and col.name in local_by_name:
            continue
        reason = collection_content_uneditable_reason(col)
        if reason is not None:
            uneditable[col.name] = reason
    master_reason = collection_content_uneditable_reason(scene.collection, scene=scene)
    if master_reason is not None:
        uneditable[MASTER_COLLECTION] = master_reason
    stage.extras["uneditable_collections"] = uneditable
    by_ptr = _object_memberships([scene.collection] + collections, stage.originals.values())
    stage.extras["live_memberships"] = {
        handle: [MASTER_COLLECTION if col == scene.collection else col.name
                 for col in by_ptr.get(original.as_pointer(), ())]
        for handle, original in stage.originals.items()}


def require_editable_creation_parent(scene, name):
    """Validate ``scene.collection`` as the parent of every planned collection creation (``program_memberships.py:153``)."""
    reason = collection_content_uneditable_reason(scene.collection, scene=scene)
    if reason is not None:
        raise ProgramError(
            "COLLECTION_UNEDITABLE: cannot create collection %r under %r because it %s; "
            "make the scene local first" % (name[:64], MASTER_COLLECTION, reason),
            code="UNSUPPORTED")


def require_editable_destination(scene, resolve, name, subject, *, verb="link"):
    col = resolve(name)
    if col is None or col is PLANNED_COLLECTION:
        return col
    reason = collection_content_uneditable_reason(col, scene=scene)
    if reason is not None:
        raise ProgramError(
            "COLLECTION_UNEDITABLE: cannot %s %s %s collection %r because it %s; move or link into a local "
            "editable collection, or make the collection local first"
            % (verb, subject, "from" if verb == "unlink" else "into", name[:64], reason),
            code="UNSUPPORTED")
    return col


def check_planned_collections(scene, originals, program):
    """Validate planned collection creations, links and unlinks at bind time."""
    if getattr(scene, "collection", None) is None:
        return
    collections, local_by_name, _linked, resolve_live = live_collection_lookup(scene)
    all_live = [scene.collection] + collections
    if all(collection_content_uneditable_reason(col, scene=scene) is None for col in all_live):
        return  # Fast path: every live collection in the scene is content-editable.
    from . import batch_spec
    from .action_placement_spec import arrange_instance_count

    live_by_ptr = None
    memberships = {}
    new_aliases, unaliased_dests, created_cols, deleted = set(), [], set(), set()
    batch_serial = 0

    def resolve(name):
        return PLANNED_COLLECTION if name in created_cols else resolve_live(name)

    def live_memberships():
        nonlocal live_by_ptr
        if live_by_ptr is None:
            live_by_ptr = _object_memberships(all_live, originals.values())
        return live_by_ptr

    def get_members(reference):
        if reference in memberships:
            return list(memberships[reference])
        if reference in originals:
            cols = live_memberships().get(originals[reference].as_pointer(), ())
            found = [MASTER_COLLECTION if col == scene.collection else col.name for col in cols]
            memberships[reference] = found or [MASTER_COLLECTION]
            return list(memberships[reference])
        return [MASTER_COLLECTION]

    for op in program.get("operations", ()):
        kind, params, target = op["kind"], op.get("parameters") or {}, op.get("target")
        if kind == "object_duplicate":
            alias = "$" + params["alias"]
            memberships[alias] = get_members(params["source"])
            new_aliases.add(alias)
        elif kind == "object_convert":
            alias = "$" + params["alias"]
            memberships[alias] = get_members(params["source"])
            new_aliases.add(alias)
            if not params.get("keep_original", True):
                if params["source"] in originals:
                    deleted.add(params["source"])
                else:
                    new_aliases.discard(params["source"])
        elif kind == "batch":
            batch_serial += 1
            total = batch_spec.instance_count(params)
            for part, src in enumerate(params["sources"]):
                src_members = get_members(src)
                for alias in batch_spec.copy_aliases(src, batch_serial, part, total):
                    memberships[alias] = list(src_members)
                    new_aliases.add(alias)
        elif kind == "object_arrange":
            if not (params.get("mode") == "MIRROR_GEOMETRY" and params.get("merge_into_target")):
                batch_serial += 1
                total = 2 if params.get("mode") == "MIRROR_GEOMETRY" else arrange_instance_count(params)
                for part, src in enumerate(params["sources"]):
                    src_members = get_members(src)
                    for alias in batch_spec.copy_aliases(src, batch_serial, part, total):
                        memberships[alias] = list(src_members)
                        new_aliases.add(alias)
        elif kind == "mesh_separate" and target is not None:
            unaliased_dests.append((target, get_members(target)))
        elif kind == "collection_link" and target is not None:
            col_name, mode = params["collection"], params["mode"]
            creating = bool(params.get("create"))
            if creating:
                require_editable_creation_parent(scene, col_name)
                created_cols.add(col_name)
            cur = get_members(target)
            if target in originals:
                if mode in {"LINK", "MOVE"} and not creating and col_name not in created_cols:
                    # Keep library-only collection_link refusal on its existing VALIDATION LINKED path.
                    if col_name == MASTER_COLLECTION or col_name in local_by_name:
                        require_editable_destination(scene, resolve, col_name, repr(originals[target].name[:64]))
                if mode == "UNLINK" and col_name in cur:
                    require_editable_destination(scene, resolve, col_name, repr(originals[target].name[:64]),
                                                 verb="unlink")
                elif mode == "MOVE":
                    for member in cur:
                        if member != col_name:
                            require_editable_destination(scene, resolve, member, repr(originals[target].name[:64]),
                                                         verb="unlink")
            if mode == "LINK":
                memberships[target] = cur + ([col_name] if col_name not in cur else [])
            elif mode == "MOVE":
                memberships[target] = [col_name]
            else:
                memberships[target] = [member for member in cur if member != col_name]
        elif kind == "object_delete" and target is not None:
            if target in originals:
                deleted.add(target)
            else:
                new_aliases.discard(target)
        elif kind == "object_join":
            for src in params.get("sources", ()):
                if src in originals:
                    deleted.add(src)
                else:
                    new_aliases.discard(src)
        elif params.get("alias"):
            alias = "$" + str(params["alias"]).lstrip("$")
            memberships[alias] = [MASTER_COLLECTION]
            new_aliases.add(alias)
        elif kind in _CREATED_OBJECT_KINDS:
            unaliased_dests.append((kind, [MASTER_COLLECTION]))

    for alias in sorted(new_aliases):
        for col_name in memberships.get(alias, [MASTER_COLLECTION]):
            require_editable_destination(scene, resolve, col_name, alias)
    for src_ref, dests in unaliased_dests:
        for col_name in dests:
            require_editable_destination(scene, resolve, col_name, "created object for " + src_ref)
    if deleted:
        del_by_ptr = (live_by_ptr if live_by_ptr is not None else _object_memberships(
            [col for col in all_live if collection_content_uneditable_reason(col, scene=scene) is not None],
            [originals[h] for h in deleted]))
        for handle in deleted:
            original = originals[handle]
            for col in del_by_ptr.get(original.as_pointer(), ()):
                reason = collection_content_uneditable_reason(col, scene=scene)
                if reason is not None:
                    cname = MASTER_COLLECTION if col == scene.collection else col.name
                    raise ProgramError(
                        "COLLECTION_UNEDITABLE: cannot delete %r because collection %r %s and cannot be unlinked; "
                        "make the collection local first" % (original.name[:64], cname[:64], reason),
                        code="UNSUPPORTED")


def validate_planned_collections(backend, stage):
    """Validate staged collection creations, links and unlinks against live editability rules.

    Called from ``check_stage`` (before publishing a preview or entering Apply's commit) and ``final_checks``
    (immediately before commit's first live write); runs at most once per read-only ``exact_fence``.
    """
    scene = getattr(backend, "scene", None)
    if (scene is None or getattr(scene, "collection", None) is None
            or getattr(stage, "scene", None) is None or getattr(stage, "context", None) is None):
        return True
    key = (
        scene.session_uid if hasattr(scene, "session_uid") else id(scene),
        stage.scene.session_uid if hasattr(stage.scene, "session_uid") else id(stage.scene),
        id(stage),
    )
    return exact_fence.check("planned_collections", key, lambda: _validate_planned_collections(scene, stage))


def _validate_planned_collections(scene, stage):
    created_cols = list(stage.extras.get("created_collections", ()))
    created_seen = set(created_cols)
    for edits in stage.extras.get("collections", {}).values():
        for edit in edits:
            if edit.get("create") and edit["collection"] not in created_seen:
                created_cols.append(edit["collection"])
                created_seen.add(edit["collection"])
    collections, local_by_name, _linked, resolve = live_collection_lookup(scene, created_collections=created_cols)

    # 1. Planned creations: commit creates and links each under scene.collection (_create_collections).
    for name in created_cols:
        require_editable_creation_parent(scene, name)
        if name == MASTER_COLLECTION or name in local_by_name or local_collection_name_taken(name):
            raise ProgramError("collection_link NAME_TAKEN: a collection named %r was added before commit"
                               % name[:64], code="STALE_DEPENDENCY")

    # 2. New objects: commit links each into its staged_membership (link_new_objects).
    source_pointers = {obj.as_pointer() for obj in stage.objects.values()}
    new_objects = [obj for obj in stage.scene.objects if obj.as_pointer() not in source_pointers]
    aliases = {obj.as_pointer(): "$" + alias.lstrip("$") for alias, obj in stage.context.aliases.items()}
    for obj in new_objects:
        wanted = staged_membership(stage, obj, aliases.get(obj.as_pointer()))
        if wanted is None:
            continue
        for name in wanted:
            target = require_editable_destination(scene, resolve, name, repr(obj.name[:64]))
            if target is None:
                raise ProgramError("COLLECTION_NOT_FOUND: %r, which the new object %r joins, is no longer in the bound "
                                   "scene" % (name[:64], obj.name[:64]), code="STALE_DEPENDENCY")

    # 3. Single-pass uneditable live membership index (0 object visits in an all-editable scene).
    all_live = [scene.collection] + collections
    uneditable_live = [col for col in all_live if collection_content_uneditable_reason(col, scene=scene) is not None]
    declared_edits = {ref: edits for ref, edits in stage.extras.get("collections", {}).items()
                      if ref in stage.originals}
    deleted_originals = [stage.originals[h] for h in stage.extras.get("deleted", ()) if h in stage.originals]
    needed_objs = [stage.originals[ref] for ref in declared_edits] + deleted_originals
    uneditable_by_obj = _object_memberships(uneditable_live, needed_objs) if (uneditable_live and needed_objs) else {}

    # 4. Declared object edits: resolve each destination through the same planned-plus-live lookup commit uses.
    for reference, edits in declared_edits.items():
        obj = stage.originals[reference]
        held_uneditable = uneditable_by_obj.get(obj.as_pointer(), ())
        for edit in edits:
            name, mode = edit["collection"], edit["mode"]
            target = resolve(name)
            if target is None:
                raise ProgramError("collection_link COLLECTION_NOT_FOUND: " + name[:64], code="STALE_DEPENDENCY")
            if mode in {"LINK", "MOVE"}:
                require_editable_destination(scene, resolve, name, repr(obj.name[:64]))
            for col in held_uneditable:
                if (mode == "UNLINK" and col == target) or (mode == "MOVE" and col != target):
                    reason = collection_content_uneditable_reason(col, scene=scene)
                    cname = MASTER_COLLECTION if col == scene.collection else col.name
                    raise ProgramError(
                        "COLLECTION_UNEDITABLE: cannot unlink %r from collection %r because it %s; make the "
                        "collection local first" % (obj.name[:64], cname[:64], reason),
                        code="UNSUPPORTED")

    # 5. Deletions: commit unlinks each deleted object from every live collection holding it.
    for original in deleted_originals:
        for col in uneditable_by_obj.get(original.as_pointer(), ()):
            reason = collection_content_uneditable_reason(col, scene=scene)
            cname = MASTER_COLLECTION if col == scene.collection else col.name
            raise ProgramError(
                "COLLECTION_UNEDITABLE: cannot delete %r because collection %r %s and cannot be unlinked; "
                "make the collection local first" % (original.name[:64], cname[:64], reason),
                code="UNSUPPORTED")
    return True
