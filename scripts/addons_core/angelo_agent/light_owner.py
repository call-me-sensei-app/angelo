# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Whether Light Rig may replace a role's light in one scene, and taking it out (doc/angelo/light_tools.rst, "Light
Rig"; the maintainer's audit of 6f6289c471a, #290, and the coordinator's decision on its review: a shared rig light is
changed where it is owned).

A light this scene owns is replaced here: it leaves this scene's collections, and the file once nothing references
it. One reachable through anything else is refused before anything changes, naming what shares it and the way out.
Everything is judged by the data-blocks themselves (Blender's user map and pointers), never by names.
"""

import bpy

from .light_spec import LightError
from .ui_text import n_
from .rna_fields import property_declarations

# The refusals (translated where reported: light_ui.shown; str(error) is the English sentence).
SHARED_SCENE = n_("{light} is also in scene {scene} through collection {collection}; to change it here alone, move it "
                  "to a collection only this scene uses, or set its Type in the Light properties to change it in both")
SHARED_INSTANCE = n_("{light} is also shown by the collection instance {instance} through collection {collection}; to "
                     "change it here alone, move it to a collection only this scene uses")
SHARED_DATA = n_("{light} is in collection {collection}, which {user} also uses; to change it here alone, move it to "
                 "a collection only this scene uses")
FROM_BACKGROUND = n_("{light} comes from scene {scene}, this scene's background set; change it in {scene}, or clear "
                     "this scene's background set first")
SHOWN_AS_BACKGROUND = n_("{light} is also shown in scene {scene}, which uses this scene as its background set; to "
                         "change it here alone, clear that scene's background set first")
LINKED = n_("{light} comes from the linked file {file}; change its type in that file, or make it local first")
USED_BY = n_("{light} is used by {user}; to replace it, remove that use first, or set its Type in the Light "
             "properties")
LOCKED = n_("{light} can't be taken out of collection {collection} here; set its Type in the Light properties instead")


def _refuse(template, **fields):
    raise LightError(template.format(**fields), code="SHARED", template=template, fields=fields)


def _same(a, b):
    """The same data-block (``==`` on bpy structs compares pointers)."""
    return a is not None and b is not None and a == b


def _holds(collection, obj):
    return any(_same(member, obj) for member in collection.objects)


def _tree(scene):
    """The scene's root collection and every collection under it, through Blender's own ``children`` links (never the
    Python ``children_recursive`` accessor, which an add-on property can shadow)."""
    found, seen, stack = [], set(), [scene.collection]
    while stack:
        collection = stack.pop()
        if _STRUCT.as_pointer(collection) not in seen:
            seen.add(_STRUCT.as_pointer(collection))
            found.append(collection)
            stack.extend(reversed(list(collection.children)))
    return found


def _scene_showing(collection):
    return next((s for s in bpy.data.scenes if any(_same(c, collection) for c in _tree(s))), None)


def _points_to(value, target):
    """Whether an ID property ``value`` (groups and lists nested at any depth) points at ``target``."""
    stack = [value]
    while stack:
        item = stack.pop()
        if _same(item, target):
            return True
        if isinstance(item, (str, bytes, int, float, bpy.types.ID)) or item is None:
            continue
        if hasattr(item, "keys") and hasattr(item, "get"):
            stack.extend(item.get(key) for key in item.keys())
        elif hasattr(item, "__iter__"):
            try:
                stack.extend(iter(item))
            except TypeError:
                continue
    return False


_STRUCT = bpy.types.bpy_struct   # Its methods, called on the class: an add-on property named like one never shadows it.


def _stored(owner):
    """``owner``'s property storage, read without creating any: its custom properties, and the system properties that
    keep what add-ons and node groups define at run time (only when no property shadows that accessor's name)."""
    groups = []
    try:
        _STRUCT.keys(owner)
        groups.append(owner)
    except TypeError:   # A type without custom properties.
        pass
    rna = type(owner).bl_rna
    if "bl_system_properties_get" in rna.functions and "bl_system_properties_get" not in property_declarations(rna):
        groups.append(owner.bl_system_properties_get())   # do_create is False: never creates the group.
    return [group for group in groups if group is not None]


def _owns_pointer(owner, target):
    """Whether ``owner``'s stored properties point at ``target`` (custom and add-on, at any depth): references Blender
    counts against it. Read with the base class's methods, never the instance's attributes."""
    for group in _stored(owner):
        reader = _STRUCT if isinstance(group, _STRUCT) else type(group)
        if any(_points_to(reader.get(group, key), target) for key in reader.keys(group)):
            return True
    return False


_BASE_NAMES = frozenset(name for name in dir(_STRUCT) if not name.startswith("__"))


def _python_names():
    """{class name: names its body defines} for Blender's own Python classes (``_bpy_types``), read from its source:
    an add-on property registered under one of these names replaces it on the class itself, so after registration the
    class no longer shows it (Collection.children_recursive)."""
    import ast
    import _bpy_types
    found = {}
    with open(_bpy_types.__file__, encoding="utf-8") as source:
        for node in ast.parse(source.read()).body:
            if isinstance(node, ast.ClassDef):
                found[node.name] = {item.name for item in node.body
                                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))}
    return found


try:
    _PYTHON_NAMES = _python_names()
except (ImportError, OSError, SyntaxError):   # No source to read: the classes' own attributes still count.
    _PYTHON_NAMES = {}


class _Shadowed(Exception):
    """A run-time property takes a name Blender's own property, function or method answers to (``Type.name``)."""


def _shadow(cls):
    """``Type.name`` of a run-time (add-on) property on RNA type ``cls`` that takes a name Blender's own property,
    function or a bpy_struct method of that type answers to, else None. Instance lookup finds the run-time one first,
    so reading the native value would read it instead (and an unset group read is created, and saved)."""
    rna = getattr(cls, "bl_rna", None)
    if not isinstance(rna, bpy.types.Struct):
        return "%s.bl_rna" % cls.__name__
    # Iterate rna.properties directly: property_declarations() maps by identifier, so a shadowing runtime property
    # overwrites the native declaration of the same name and would hide the collision (Collection.users, Scene.name).
    runtime = {prop.identifier for prop in rna.properties if prop.is_runtime}
    native = {prop.identifier for prop in rna.properties if not prop.is_runtime}
    native |= {function.identifier for function in rna.functions} | _BASE_NAMES
    deferred = getattr(bpy.props, "_PropertyDeferred", ())
    for base in cls.__mro__:   # Blender's Python classes add accessors too (Collection.children_recursive);
        native |= _PYTHON_NAMES.get(base.__name__, set())   # an add-on's registration on a base is not one.
        native |= {name for name, value in vars(base).items()
                   if not name.startswith("__") and not isinstance(value, deferred) and base is not cls}
    taken = sorted(runtime & native)
    return "%s.%s" % (cls.__name__, taken[0]) if taken else None


def _native_name(data_block, collection):
    """A data-block's name read from its ``bpy.data`` collection's keys (never its own attributes)."""
    pointer = _STRUCT.as_pointer(data_block)
    return next((key for key, item in collection.items() if _STRUCT.as_pointer(item) == pointer), "?")


def guard(scene, obj=None):
    """Refuse (LightError, nothing read through a shadowed name, nothing changed) when an add-on property on a type
    Light Rig reads takes a name Blender's own answers to (``Collection.users``, ``Scene.name``, ...): the rig would
    read the add-on's value, or create its storage, instead of Blender's. Light Rig's own types are checked here; the
    ownership walk checks each type it meets the same way."""
    kinds = [getattr(bpy.types, kind) for kind in (
        "Scene", "Collection", "Object", "ViewLayer", "LayerObjects", "World", "Light", "BlendDataObjects",
        "BlendDataLights", "CollectionObjects", "CollectionChildren", "SceneObjects") if hasattr(bpy.types, kind)]
    kinds += list(bpy.types.Light.__subclasses__())   # And the methods of the data lists the rig calls.
    taken = next((found for found in map(_shadow, kinds) if found), None)
    if taken is not None:
        light = _native_name(obj, bpy.data.objects) if obj is not None else _native_name(scene, bpy.data.scenes)
        _refuse(USED_BY, light=light, user=taken)
    if not _editable(scene):   # A linked scene's collections take no new light: refused before anything is made.
        _refuse(LINKED, light=scene.name, file=_linked_file(scene))


def _parent_links(collections):
    """How many tree links each of ``collections`` has: a parent collection's child, or a scene root's child."""
    counts = {_STRUCT.as_pointer(c): 0 for c in collections}
    for parent in list(bpy.data.collections) + [scene.collection for scene in bpy.data.scenes]:
        for child in parent.children:
            key = _STRUCT.as_pointer(child)
            if key in counts:
                counts[key] += 1
    return counts


# What the walk never follows: lists of objects (never a collection), computed views of the tree, the keying sets
# every scene sees (scene.keying_sets_all adds the global ones, not this scene's), the view layers' reads of the tree
# (LayerCollection), the evaluated scene (Depsgraph) and a strip's per-frame file names (StripElement: no pointers,
# as many as the sequence has frames).
_UNFOLLOWED = frozenset({"rna_type", "objects", "all_objects", "children_recursive", "users_collection",
                         "users_scene", "keying_sets_all"})
_UNFOLLOWED_TYPES = frozenset({"LayerCollection", "LayerObjects", "Depsgraph", "DepsgraphObjectInstance",
                               "StripElement"})
_NAMED = tuple(getattr(bpy.types, kind) for kind in ("ID", "ViewLayer", "FreestyleLineSet", "KeyingSet",
                                                     "TimelineMarker", "Strip", "SceneCompositorEffect")
               if hasattr(bpy.types, kind))


def _holder(owner, targets):
    """(target, name) for the first of the collections ``targets`` that something in ``owner`` (a scene or a
    collection: its own data, embedded data-blocks included, never another data-block's) points at, with the name of
    what holds it; or None. Its own tree links are not references here: a collection's ``children``, and for a scene
    its root collection's children and its view layers' reads of the tree. Everything else is walked generically
    through RNA, every pointer and list at any depth with every custom and add-on property on the way, so any slot
    Blender attributes to ``owner`` in its user map is seen without naming it (a line set, a keying set path, a
    driver's target, rigid body or effector collections, a marker's or a compositor effect's property).

    Read only, never written: a struct is one (address, type) pair, since a struct and its settings can share an
    address (a compositor effect and its ``properties``). Properties an add-on or a node group defines at run time are
    never read through RNA, which creates an unset group's storage on first read (and a save keeps it); their stored
    values are read where they are kept (``_owns_pointer``: custom and system properties), so nothing is missed. A type
    whose Blender names a run-time property shadows is never read: ``_Shadowed`` (the caller refuses)."""
    targets = list(targets)
    root = owner.collection if isinstance(owner, bpy.types.Scene) else owner
    shadows = {}   # Type -> its shadowed name or None, once per walk.
    stack, seen = [(owner, None)], set()
    while stack:
        item, name = stack.pop()
        if type(item) not in shadows:
            shadows[type(item)] = _shadow(type(item))
        if shadows[type(item)] is not None:
            raise _Shadowed(shadows[type(item)])
        rna = type(item).bl_rna
        key = (_STRUCT.as_pointer(item), rna.identifier)
        if key in seen:
            continue
        seen.add(key)
        if isinstance(item, _NAMED):   # Named for the report where the person sees that name; inner data reports it.
            field = "bl_label" if isinstance(item, bpy.types.KeyingSet) else "name"
            prop = property_declarations(rna).get(field)
            if prop is not None and not prop.is_runtime:
                name = getattr(item, field) or name
        hit = next((target for target in targets if _owns_pointer(item, target)), None)
        if hit is not None:
            return hit, name
        for prop in property_declarations(rna).values():
            if prop.type not in {"POINTER", "COLLECTION"} or prop.is_runtime or prop.identifier in _UNFOLLOWED or (
                    prop.identifier == "children" and _same(item, root)):
                continue
            if prop.fixed_type is not None and prop.fixed_type.identifier in _UNFOLLOWED_TYPES:
                continue
            try:
                value = getattr(item, prop.identifier)
                values = [value] if prop.type == "POINTER" else list(value)
            except Exception:   # noqa: BLE001  A property this build can't read here holds nothing to follow.
                continue
            for value in values:
                if value is None or not isinstance(value, _STRUCT):
                    continue
                if isinstance(value, bpy.types.ID):
                    if type(value) not in shadows:   # Checked before any of its names is read.
                        shadows[type(value)] = _shadow(type(value))
                    if shadows[type(value)] is not None:
                        raise _Shadowed(shadows[type(value)])
                    hit = next((target for target in targets if _same(value, target)), None)
                    if hit is not None:
                        return hit, name
                    if not value.is_embedded_data:
                        continue   # Another data-block's data is its own, judged as a user on its own.
                stack.append((value, name))
    return None


def _editable(owner):
    return owner.library is None and owner.override_library is None


editable = _editable   # For the rig's rollback: a linked file's scene takes no active object from us.


def _linked_file(owner):
    linked = owner.library
    if linked is None and owner.override_library is not None and owner.override_library.reference is not None:
        linked = owner.override_library.reference.library
    return linked.filepath if linked is not None else owner.name


def writable(obj):
    """Refuse a role light the rig would write but can't: linked from a file or a library override (the object or its
    light data)."""
    for owner in (obj, obj.data):
        if owner is not None and not _editable(owner):
            _refuse(LINKED, light=obj.name, file=_linked_file(owner))


def from_background(scene, tag, role_key):
    """Refuse a role (``tag``) this scene shows only through its background set: that scene's light."""
    shown, seen = scene.background_set, set()
    while shown is not None and shown.session_uid not in seen:
        seen.add(shown.session_uid)
        found = next((o for o in shown.objects if o.type == "LIGHT" and o.get(role_key) == tag), None)
        if found is not None:
            _refuse(FROM_BACKGROUND, light=found.name, scene=shown.name)
        shown = shown.background_set


def replaceable(scene, obj):
    """``_replaceable``, refusing (nothing changed) when the walk meets a type whose Blender names an add-on property
    shadows (``guard``)."""
    guard(scene, obj)
    try:
        _replaceable(scene, obj)
    except _Shadowed as taken:
        _refuse(USED_BY, light=_native_name(obj, bpy.data.objects), user=str(taken))


def _replaceable(scene, obj):
    """Refuse (LightError, nothing changed) a role light (already ``writable``) this scene can't replace alone.

    * A scene showing this one through its background set would lose it (named: the scene whose own background set
      is this one; any chain passes through it).
    * The light itself: anything referencing it but collections and scenes (a parent, a constraint, a modifier, a
      driver) refuses. A scene's references (another scene's collection, a keying set) keep it in the file.
    * Each collection in this scene holding it, or holding one that does (by pointer), must be this scene's alone in
      Blender's user map: users only this scene's tree links and its parent on this scene's tree. Nothing else this
      scene holds may point at it (``_holder``: everything the scene holds through RNA besides its tree's links), nor
      that parent (``_holder`` of the parent, besides its children). Another scene (in its tree, or anything it
      holds), a collection instance, another collection, any other data, a linked file, a library override or an
      importer (Blender refuses to unlink from those) refuses.
    """
    for other in bpy.data.scenes:   # Any scene showing this one through a chain shows it through the one whose own
        if _same(other.background_set, scene) and not _same(other, scene):   # background set is this scene: named.
            _refuse(SHOWN_AS_BACKGROUND, light=obj.name, scene=other.name)
    tree = _tree(scene)
    path = [c for c in tree[1:] if any(_same(member, obj) for member in c.all_objects)]
    users = bpy.data.user_map(subset=set([obj] + path))
    for user in users.get(obj, ()):
        if not isinstance(user, (bpy.types.Collection, bpy.types.Scene)):
            taken = _shadow(type(user))
            if taken is not None:
                raise _Shadowed(taken)
            _refuse(USED_BY, light=obj.name, user=user.name)
    for collection in [c for c in tree if _holds(c, obj)]:
        if not _editable(collection):
            _refuse(LINKED, light=obj.name, file=_linked_file(collection))
        if collection.importer is not None:
            _refuse(LOCKED, light=obj.name, collection=collection.name)
    for collection in path:
        if not _editable(collection):
            _refuse(LINKED, light=obj.name, file=_linked_file(collection))
    held = _holder(scene, path) if path else None   # This scene's tree links are its own; anything else it holds.
    if held is not None:
        _refuse(SHARED_DATA, light=obj.name, collection=held[0].name, user=held[1])
    for collection in path:
        for user in users.get(collection, set()):
            taken = _shadow(type(user))   # Its names are read below (a report names it): checked first.
            if taken is not None:
                raise _Shadowed(taken)
            if _same(user, scene):
                continue   # Judged above.
            parent = isinstance(user, bpy.types.Collection) and any(_same(user, c) for c in tree) and any(
                _same(child, collection) for child in user.children)
            if parent and _holder(user, [collection]) is None:
                continue
            if isinstance(user, bpy.types.Scene):
                if any(_same(child, collection) for child in user.collection.children):
                    _refuse(SHARED_SCENE, light=obj.name, scene=user.name, collection=collection.name)
                held = _holder(user, [collection])
                _refuse(SHARED_DATA, light=obj.name, collection=collection.name, user=held[1] if held else user.name)
            if isinstance(user, bpy.types.Object) and _same(user.instance_collection, collection):
                _refuse(SHARED_INSTANCE, light=obj.name, instance=user.name, collection=collection.name)
            linked = isinstance(user, bpy.types.Collection) and any(_same(c, collection) for c in user.children)
            showing = _scene_showing(user) if linked and not parent else None   # A real child link, not a pointer.
            if showing is not None and not _same(showing, scene):
                _refuse(SHARED_SCENE, light=obj.name, scene=showing.name, collection=collection.name)
            _refuse(SHARED_DATA, light=obj.name, collection=collection.name, user=user.name)
    links = _parent_links(path) if path else {}
    for collection in path:   # A counted user beyond its tree links is a reference nothing above saw: refused too.
        if collection.users > links[_STRUCT.as_pointer(collection)] + int(collection.use_fake_user):
            _refuse(SHARED_DATA, light=obj.name, collection=collection.name, user=scene.name)


def take_out(scene, olds, done=None):
    """Take every light of ``olds`` (each ``replaceable``) out of this scene's own collections, all or none: when
    anything stops it (Blender refusing one unlink, a collection an importer manages, say, or any other failure),
    every unlink so far is put back; Blender's refusal refuses the rig, anything else is raised. Returns the (light,
    collection) links taken out (``done``, the rig's own list when given, holds each before it is unlinked, so the
    rig's rollback sees every one)."""
    done, current = ([] if done is None else done), None
    try:
        for obj in olds:
            for collection in _tree(scene):
                if _holds(collection, obj):
                    current = (obj, collection)
                    done.append(current)   # Recorded first: whatever fails next, this link is checked back.
                    collection.objects.unlink(obj)
                    current = None
    except BaseException as failure:
        for held, back in reversed(done):
            if not _holds(back, held):
                back.objects.link(held)
        if current is None or not isinstance(failure, RuntimeError):
            raise
        done.remove(current)
        _refuse(LOCKED, light=current[0].name, collection=current[1].name)
    return done


def release(scene, obj):
    """After ``obj`` left ``scene``: removed from the file when nothing references it any more; kept with a Fake User
    when a scene names it other than by holding it in its collections (a keying set path, which Blender saves but
    never counts, a property), whatever else still counts it: a counted user can itself leave the file on save (a
    collection no scene uses), and the next reopen would then drop the light and that scene's reference with it.

    ``scene``'s view layers are synced first (the same narrow sync ``ViewLayer.objects.active`` does, never a
    dependency-graph evaluation, so no handler runs between the take-out and here), so their lists of the scene's
    objects no longer read as references."""
    for view_layer in scene.view_layers:
        view_layer.objects.active   # noqa: B018  The getter syncs the layer with its collections.
    users = bpy.data.user_map(subset={obj}).get(obj, set())
    stale = [user for user in users if isinstance(user, bpy.types.Scene) and not _same(user, scene)]
    if stale:   # Another scene's layers may still list it from before it left there too: synced, then read again.
        for view_layer in [layer for user in stale for layer in user.view_layers]:
            view_layer.objects.active   # noqa: B018
        users = bpy.data.user_map(subset={obj}).get(obj, set())
    if any(isinstance(user, bpy.types.Scene) and not any(_same(o, obj) for o in user.objects) for user in users):
        obj.use_fake_user = True
    elif obj.users:
        return
    elif users:
        obj.use_fake_user = True
    else:
        bpy.data.objects.remove(obj)
