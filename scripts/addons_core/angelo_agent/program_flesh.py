# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bind Flesh's read collections to the artist scene and snapshot them for private evaluation."""

from dataclasses import dataclass, field

from .action_flesh_dependencies import (COLLIDER_KINDS, EVALUATION_SETTINGS, collider_scene_settings,
                                        collection_membership, object_collection_pointers, scene_default_reads)
from .program_dependencies import MAX_STAGE_IDS, _bpy, _embedded_links, _fingerprint, _mutable_dependencies, _uid, fingerprint_budget
from .program_jobs import ProgramError
from .refusal_codes import RefusalError, refusal_code
from .scene_read_values import SceneQueryError, hash_value

COPIED_TYPES = ("MESH", "CURVE", "SURFACE")   # Colliders the stage evaluates (a Curve or Surface as its mesh).
STALE = "FLESH collider collection, geometry or evaluation settings changed in the bound scene. Observe again."

from .program_flesh_contact import (
    CONTACT_FREE_CHECK_KINDS, CONTACT_FREE_KINDS, CONTACT_FREE_OBJECT_PROPERTIES,
    _FLESH_SCENE_PATHS, _check_mentions_handle, _dependency_handles,
    _edits_body_collider_collections, _is_contact_free_check, _is_contact_free_operation,
    _is_contact_free_property_path, _program_writes_flesh_scene_settings,
    contact_free_detachments, initial_detachments,
)

@dataclass(frozen=True)
class ColliderBinding:
    scene: object
    roots: dict
    memberships: tuple
    sources: dict
    geometry: tuple
    evaluation_settings: tuple
    detached: dict
    contact_free: dict = field(default_factory=dict)

    @property
    def digest(self):
        return hash_value([self.memberships, self.geometry, self.evaluation_settings,
                           tuple(sorted((int(getattr(obj, "session_uid", 0)), names)
                                        for obj, names in self.contact_free.items()))])

    def _skipped(self, obj, modifier):
        return (modifier.name in self.detached.get(obj, ())
                or modifier.name in self.contact_free.get(obj, ()))

    def is_contact_free(self, obj):
        return bool(self.contact_free.get(obj))

    def members_for(self, obj, modifier):
        if self._skipped(obj, modifier):
            return ()
        return self.sources[modifier.collection]


def _scene_roots(scene):
    from .program_objects import _scene_collections

    return {collection.name: collection for collection in _scene_collections(scene) if collection.library is None}


def _read_collections(scene, roots, scene_roots):
    """Check each root by identity, then walk the closure its staged collider geometry needs."""
    from .stage_routes import _reach, _moving, _never_types
    bpy = _bpy()
    memberships, sources = [], {}
    scene_objects = None
    remaining = MAX_STAGE_IDS

    def take(items):
        nonlocal remaining
        remaining -= items
        if remaining < 0:
            raise ProgramError("FLESH colliders exceed the stage dependency budget", code="LIMIT_EXCEEDED")

    for collection, owner in roots.items():
        name = collection.name
        if owner is None:
            admitted = scene_roots.get(name) == collection
        else:
            body, modifier_name = owner
            admitted = _owns_collection(body.modifiers.get(modifier_name), collection)
        if not admitted:
            raise ProgramError("FLESH colliders must use a local collection of the bound scene", code="VALIDATION")
        rows, members = collection_membership(collection, take)
        if owner is not None:
            if scene_objects is None:
                scene_objects = set(scene.objects)
            members = tuple(member for member in members if member != body and member in scene_objects)
        direct = set(members)
        # A card-made root can keep objects alive after Delete. Neither those IDs nor their dependencies
        # belong in the stage or in the checks for still, self-contained geometry.
        # What the colliders read: only the members MOD_flesh presses with (COLLIDER_KINDS); an armature, lattice,
        # guide or instancing Empty in the collection is read only through a collider's evaluation link.
        readers = [member for member in members if member.type in COLLIDER_KINDS]
        reached, animated = _reach(readers, {}, limit=MAX_STAGE_IDS, provenance=False) if readers else ((), ())
        if reached is None:
            raise ProgramError("FLESH colliders exceed the stage dependency budget", code="LIMIT_EXCEEDED")
        indirect = [block for block in reached if isinstance(block, bpy.types.Object) and block not in direct]
        if indirect and scene_objects is None:
            scene_objects = set(scene.objects)
        for obj in indirect:
            # Blender builds an object no scene holds through the link that reads it (a linked prop's pivot): the
            # copy reads its copy. One that another scene holds but this one does not is evaluated in that scene.
            if obj not in scene_objects and len(obj.users_scene):
                raise ProgramError("FLESH collider dependency %r is outside the bound scene" % obj.name[:64],
                                   code="VALIDATION")
        if animated or any(isinstance(block, _never_types()) or _moving(block) for block in reached):
            raise ProgramError("FLESH colliders need still, self-contained geometry", code="UNSUPPORTED")
        for obj in reached:
            implicit = scene_default_reads(obj) if isinstance(obj, bpy.types.Object) else None
            if implicit is not None:
                raise ProgramError("FLESH collider input %r has a %s constraint that reads the scene's active clip, camera "
                                   "or output frame, which the collider's private copy does not have in this version"
                                   % (obj.name[:64], implicit.type), code="UNSUPPORTED")
        memberships.append((name, int(collection.session_uid), rows, tuple(int(obj.session_uid) for obj in members)))
        sources[collection] = members
    return tuple(memberships), sources


def _owns_collection(modifier, collection):
    """A private card collection belongs to the one modifier that actually uses it."""
    from .flesh_logic import OWNER_PROPERTY

    return (modifier is not None and modifier.type == "FLESH" and modifier.collection == collection
            and not collection.is_embedded_data and collection.library is None and collection.override_library is None
            and collection.users == 1 and bool(collection.get(OWNER_PROPERTY)))


def _dependencies(members):
    """The objects the colliders read besides themselves (a Mirror's pivot, an Array's offset object, a deform
    target), each once: still and in the bound scene (``_read_collections``), staged as private copies."""
    from .stage_routes import _reach
    bpy = _bpy()
    members = list(dict.fromkeys(members))
    reached, _animated = _reach(members, {}, limit=MAX_STAGE_IDS, provenance=False) if members else ((), ())
    if reached is None:
        raise ProgramError("FLESH colliders exceed the stage dependency budget", code="LIMIT_EXCEEDED")
    direct = set(members)
    return tuple(block for block in reached if isinstance(block, bpy.types.Object) and block not in direct)


def _admit_read(obj):
    """A collider or what it reads is a read-only input: its mode and size are checked, never its editability (a
    linked or library-override collider in a local collection is read as Blender shows it; its copy is local)."""
    from .action_schema_types import MAX_VERTICES, MAX_EDGES, MAX_FACES, mesh_over_limits
    from .program_admission import mode_refusal
    refusal = mode_refusal(obj, None, True)
    if refusal is not None:
        raise refusal
    if obj.type == "MESH" and mesh_over_limits(obj.data, (MAX_VERTICES, MAX_EDGES, MAX_FACES)) is not None:
        raise ProgramError("FLESH collider %r is over the typed programs' mesh limits" % obj.name[:64],
                           code="LIMIT_EXCEEDED")


def _geometry(scene, sources, budget):
    """Budget before hashing or cloning geometry, and hash each collider and everything it reads (parents,
    constraint and modifier targets) once per pass: each object's fingerprint covers its own transform, settings
    and data, so a moved parent or pivot after preview is stale at commit. The textures their modifiers sample are
    hashed by their settings and the image pixels or files they read (``collider_textures``), which the object
    fingerprint names only by identity (tk-flesh4 MUST 1)."""
    from .collider_textures import textures_state
    from .action_budget import flesh_collider_work, flesh_dependency_work
    from .program_admission import assert_supported_custom_links

    members = dict.fromkeys(obj for objects in sources.values() for obj in objects)
    total, _count = flesh_collider_work(members)   # Refuses member kinds it cannot bound (Text, Metaball).
    objects = [obj for obj in members if obj.type in COPIED_TYPES]
    for obj in objects:
        _admit_read(obj)
        assert_supported_custom_links(obj)
    dependencies = _dependencies(objects)
    for obj in dependencies:
        _admit_read(obj)
    flesh_dependency_work(dependencies, total)
    read = (*objects, *dependencies)
    return (*((int(obj.session_uid), _fingerprint(obj, budget)) for obj in read),
            ("textures", textures_state(read, scene, budget)))


def bind_revision(backend, obj, handle, expected, detaching):
    """Prefer the opening detachments' scope, while accepting ordinary exact observations too. The agent observed
    some scope (the assignments that blocked its observation then; ``scene_fingerprints`` records it with the
    revision it offered), and the opening operations may detach more: the observed scope binds when they cover it,
    rehashed once, whatever is readable today."""
    if not detaching:
        try:
            return backend._revision(obj, handle), ()
        except SceneQueryError as error:
            raise revision_refusal(backend.window, obj, error) from error
    from . import scene_queries
    from .scene_fingerprints import observed_detach_scope, require_exact

    if getattr(backend.store, "object_revision", None) not in (None, scene_queries.object_revision):
        return backend._revision(obj, handle), ()
    observed = observed_detach_scope(expected)
    scopes = [tuple(observed)] if observed and set(observed) <= set(detaching) else []
    scopes += [tuple(detaching)] if tuple(detaching) not in scopes else []
    for scope in scopes:
        try:
            if scene_queries.object_revision(backend.window, obj, detaching=scope) == expected:
                return expected, scope
        except SceneQueryError as error:
            if refusal_code(error) not in {"UNSUPPORTED", "LIMIT_EXCEEDED"}:
                raise
    # A regular observation can cover all inputs, or omit only some of the colliders the program drops.
    state = scene_queries._fingerprints.capture(backend.window, obj, scene_queries._read_budget())
    summary = state["summary"]
    proof = summary.get("flesh_detach")
    if proof is not None and set(proof["modifiers"]).issubset(detaching):
        return proof["revision"], tuple(proof["modifiers"])
    try:
        return require_exact(state)["summary"]["object_revision"], ()
    except SceneQueryError as error:
        raise revision_refusal(backend.window, obj, error, state) from error


def rebind_contact_free(backend, scene, originals, entries, program, detached, revisions, detach_revisions):
    """Recompute contact-free detachments after inferred dependencies; re-bind any narrowed ``detach_revisions``."""
    contact_free = contact_free_detachments(scene, originals, program)
    for handle, scope in list(detach_revisions.items()):
        obj = originals[handle]
        allowed = set(detached.get(obj, ())) | set(contact_free.get(obj, ()))
        if set(scope).issubset(allowed):
            continue
        actual, new_scope = bind_revision(backend, obj, handle, entries[handle], tuple(sorted(allowed)))
        if actual != entries[handle]:
            raise ProgramError("An exact object revision changed; inspect the target before retrying",
                               code="STALE_REVISION", details={"handles": [handle]})
        revisions[handle] = actual
        if new_scope:
            detach_revisions[handle] = new_scope
        else:
            detach_revisions.pop(handle, None)
    return contact_free


def revision_refusal(window, obj, error, state=None):
    """``error`` (a body with no exact revision) naming the Flesh collider input that stopped it, its reason and the
    way out, when one did (``scene_dependency_revisions``: ``flesh_blockers``); else ``error`` itself. Whichever layer
    refuses first, the agent learns the same three things (review tk-flesh6 MUST 5)."""
    code = refusal_code(error)
    if code not in {"UNSUPPORTED", "LIMIT_EXCEEDED"} or not any(True for _ in object_collection_pointers(obj)):
        return error
    if state is None:
        from . import scene_queries
        try:
            state = scene_queries._fingerprints.capture(window, obj, scene_queries._read_budget())
        except Exception:   # The original refusal stands; this only explains it.
            return error
    blockers = (state.get("captured") or {}).get("flesh_blockers") or []
    if not blockers:
        return error
    first = blockers[0]
    others = len({row["object"] for row in blockers}) - 1
    return ProgramError(
        "%s. FLESH collider input %r (read by Flesh %r through collection %r) cannot be read exactly (%s)%s. A typed "
        "edit of this body reads its colliders: remove that collider from the collection, observe the body again and "
        "detach that Flesh first (its flesh_detach revision), or make this change with a script."
        % (str(error).rstrip("."), first["object"][:64], first["modifier"][:64], first["collection"][:64],
           ", ".join(first["limitations"]), " and %d more" % others if others > 0 else ""), code=code)


def bind(scene, originals, program, budget, detached, contact_free=None):
    """Bind named scene roots and retained assignments before creating any private IDs."""
    from .action_object_management import MASTER_COLLECTION
    from .stage_links import available

    contact_free = {} if contact_free is None else contact_free
    operations = program["operations"]
    skipped = {obj: set(detached.get(obj, ())) | set(contact_free.get(obj, ()))
               for obj in set(detached) | set(contact_free)}
    existing = {collection: (obj, modifier.name) for obj in originals.values()
                for modifier, _, collection in object_collection_pointers(obj)
                if modifier.name not in skipped.get(obj, ())}
    edits = [op["parameters"]["settings"] for op in operations
             if op["kind"] in {"modifier_add", "modifier_configure"} and op["parameters"]["type"] == "FLESH"]
    names = {settings.get("colliders") for settings in edits}
    names.discard(None)
    if not (names or existing):
        if not edits and not any(mod.type == "FLESH" for obj in originals.values() for mod in obj.modifiers):
            return None
        return ColliderBinding(scene, {}, (), {}, (), collider_scene_settings(scene), detached, contact_free)
    if not available():
        raise ProgramError("FLESH colliders require native stage links", code="UNSUPPORTED")
    if MASTER_COLLECTION in names or scene.collection in existing:
        raise ProgramError("FLESH colliders cannot use the Scene Collection", code="VALIDATION")
    links = [op["parameters"] for op in operations if op["kind"] == "collection_link"]
    if any(link["create"] and link["collection"] in names for link in links):
        raise ProgramError("This program creates the FLESH collider collection. Create it in an earlier program.",
                           code="VALIDATION")

    scene_roots = _scene_roots(scene)
    roots = {}
    for name in sorted(names):
        collection = scene_roots.get(name)
        if collection is None:
            raise ProgramError("FLESH colliders: no local collection of the bound scene is named %r" % name[:64],
                               code="VALIDATION")
        roots[collection] = None
    for collection, owner in existing.items():
        roots[collection] = None if scene_roots.get(collection.name) == collection else owner
    # Every contact-dependent program (or PREVIEW) staging a Flesh body evaluates its contact exactly; one whose
    # existing colliders the route cannot stage is refused, naming the collider and what unblocks the edit.
    # Strictly contact-free APPLY programs are handled via ``contact_free`` above (doc/angelo/flesh.rst).
    try:
        memberships, sources = _read_collections(scene, roots, scene_roots)
        geometry = _geometry(scene, sources, budget)
    except (ProgramError, RefusalError) as error:
        if edits:
            raise
        raise ProgramError(staging_refusal(error, existing), code=refusal_code(error) or "UNSUPPORTED") from error
    protected_uids = {uid for _name, uid, _rows, _members in memberships}
    protected_uids |= {uid for _name, _uid, rows, _members in memberships for uid, _row in rows}
    descendants = {row[0] for _, _, rows, _ in memberships for _, row in rows}
    # Only what the program writes (its write set) can change the snapshot used for contact; an object it binds only
    # to read (a shared rig declared in read_set) is read by both paths from one private copy (``stage_copies``;
    # review tk-flesh6 MUST 3). Incoming links resolve destinations by UID when the scene is live (review tk-flesh10).
    bound_objects = {originals[entry["handle"]] for entry in program.get("write_set", ())
                     if entry.get("handle") in originals}
    readers = [obj for members in sources.values() for obj in members if obj.type in COPIED_TYPES]
    if links and getattr(scene, "collection", None) is not None:
        from .program_collection_guard import live_collection_lookup
        _, local_by_name, _, resolve_dest = live_collection_lookup(scene)
        created = {link["collection"] for link in links
                   if link.get("create") and link["collection"] not in local_by_name}
        linked_protected = any(
            link["collection"] not in created
            and (resolved := resolve_dest(link["collection"])) is not None
            and int(getattr(resolved, "session_uid", 0)) in protected_uids
            for link in links)
    else:
        linked_protected = any(link["collection"] in descendants for link in links)
    if (linked_protected
            or any(not bound_objects.isdisjoint(members) for members in sources.values())
            or not bound_objects.isdisjoint(_dependencies(readers))):   # A copy would read its stale self.
        raise ProgramError("FLESH colliders are read-only within the program. Edit their collection separately.",
                           code="VALIDATION")
    return ColliderBinding(scene, roots, memberships, sources, geometry, collider_scene_settings(scene),
                           detached, contact_free)


def guard_new_memberships(stage):
    """Refuse a program whose new object (a duplicate, batch copy, conversion or separated part takes its source's
    collections) would join a bound collider collection or one nested in it: the stage presses with the private
    snapshot only, so commit would add a collider no preview pressed with (review tk-flesh8 MUST 1). Resolves
    destinations the same way commit does and compares collection UIDs so an unrelated local collection with the
    same name as a linked collider child is not falsely refused (review tk-flesh9 SHOULD 1)."""
    from .program_collection_guard import PLANNED_COLLECTION, live_collection_lookup, staged_alias_membership
    from .program_names import NAMED
    binding = stage.binding.get("colliders")
    if binding is None or not binding.memberships:
        return
    aliases = getattr(getattr(stage, "context", None), "aliases", None) or {}
    joined = [name for alias in aliases for name in staged_alias_membership(stage.extras, "$" + alias.lstrip("$"))]
    joined += [name for members in stage.extras.get(NAMED, {}).values() for name in members]
    if not joined:
        return
    protected_uids = {uid for _name, uid, _rows, _members in binding.memberships}
    protected_uids |= {uid for _name, _uid, rows, _members in binding.memberships for uid, _row in rows}
    protected_names = {name for name, _uid, _rows, _members in binding.memberships}
    protected_names |= {row[0] for _name, _uid, rows, _members in binding.memberships for _key, row in rows}
    scene = getattr(binding, "scene", None)
    if scene is not None and getattr(scene, "collection", None) is not None:
        _, _, _, resolve_dest = live_collection_lookup(
            scene, created_collections=stage.extras.get("created_collections", ()))
        hit = []
        for name in sorted(set(joined)):
            resolved = resolve_dest(name)
            if resolved is not None and resolved is not PLANNED_COLLECTION:
                if int(getattr(resolved, "session_uid", 0)) in protected_uids:
                    hit.append(name)
    else:
        hit = sorted(protected_names.intersection(joined))
    if hit:
        raise ProgramError("FLESH colliders are read-only within the program: a new object (a duplicate, copy or "
                           "conversion keeps its source's collections) would join the collider collection %r. Move "
                           "the copy to another collection in the same program, or make it in a separate program."
                           % hit[0][:64],
                           code="VALIDATION")


def staging_refusal(error, existing):
    """A refusal of a program that edits no Flesh but stages a body whose existing colliders the route cannot stage:
    the collider's own reason, then what unblocks the edit."""
    collections = ", ".join(sorted(repr(collection.name[:64]) for collection in existing))
    return ("%s. This program does not edit Flesh, but a typed edit of a Flesh body evaluates its contact with "
            "the colliders in %s exactly: remove that collider from the collection, or make this change with a "
            "script." % (str(error).rstrip("."), collections or "its collider collection"))


def verify(binding, *, geometry=False):
    """Recheck before evaluation, and compare exact geometry too at the commit fence."""
    if binding is None:
        return {}
    try:
        scene = binding.scene
        if collider_scene_settings(scene) == binding.evaluation_settings:
            if not binding.roots:
                return {}
            scene_roots = _scene_roots(scene) if any(owner is None for owner in binding.roots.values()) else {}
            memberships, sources = _read_collections(scene, binding.roots, scene_roots)
            if memberships == binding.memberships and (
                    not geometry or _geometry(scene, sources, fingerprint_budget()) == binding.geometry):
                return sources
    except (RefusalError, ReferenceError) as error:
        raise ProgramError(STALE, code="STALE_DEPENDENCY") from error
    raise ProgramError(STALE, code="STALE_DEPENDENCY")


def stage_copies(backend, stage, sources):
    """Keep a read-only collider copy in the scene being evaluated, with the original collection for commit."""
    from .program_objects import stage_scene_context
    from . import stage_links

    binding = stage.binding.get("colliders")
    if binding is None:
        return
    meshes = {collection: [obj for obj in members if obj.type in COPIED_TYPES] for collection, members in sources.items()}
    dependencies = _dependencies(obj for members in meshes.values() for obj in members)
    # A dependency the program also binds (a rig it only reads) is the stage's own copy: one private snapshot.
    shared = {int(stage.originals[handle].session_uid): copy for handle, copy in stage.objects.items()
              if handle in stage.originals}
    copies = stage_links.copy_read_collections(backend, stage, meshes, dependencies, shared) if meshes else {}
    contact_free_cols = {}
    for handle, obj in stage.objects.items():
        orig = stage.originals[handle]
        for modifier, field, collection in object_collection_pointers(obj):
            if modifier.name in binding.detached.get(orig, ()):
                setattr(modifier, field, None)
            elif modifier.name in binding.contact_free.get(orig, ()):
                # Empty reference collection: evaluates zero colliders on stage while preserving the live
                # collection's identity for settings_storage parity (property_set commits).
                if collection not in contact_free_cols:
                    contact_free_cols.update(stage_links.copy_read_collections(backend, stage, {collection: ()}))
                setattr(modifier, field, contact_free_cols[collection])
            else:
                setattr(modifier, field, copies[collection])
    if not stage.binding.get("scene"):
        with stage_scene_context(stage.scene):
            for name, value in zip(EVALUATION_SETTINGS, binding.evaluation_settings):
                if getattr(stage.scene.render, name) != value:
                    setattr(stage.scene.render, name, value)
        if collider_scene_settings(stage.scene) != binding.evaluation_settings:
            raise ProgramError("FLESH evaluation settings could not be staged exactly", code="INTERNAL_ERROR")


def resolve(context, name):
    """Resolve only an admitted private collider collection (or an explicit clear)."""
    from .stage_links import REFERENCE

    if name is None:
        return None
    binding = getattr(context, "collider_binding", None)
    uid = next((uid for source, uid, _, _ in binding.memberships if source == name), None) if binding else None
    if uid is not None:
        for collection in context.collection.children:
            if collection.get(REFERENCE) == uid:
                return collection
    raise ProgramError("FLESH lost its bound stage collection", code="INTERNAL_ERROR")
