# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every change a decal picture call makes to the file, undone when the call is refused (doc/angelo/decals.rst, "Your
own pictures"): new objects, meshes, materials and images are removed, the pictures' marks and fake users put back,
materials a refreshed relief or normal-map copy took over use the earlier image again, and reused materials bound to
a picture's new texture are bound back. Replaced images go only when the outermost call commits. ``decal_images``
re-exports ``transaction`` and ``bind``. Main thread only."""

import contextlib

import bpy

SOURCE = "angelo_decal_source"      # On an image: its decal marks (a dict).


_active = []


class _Changes:
    def __init__(self):
        self.before = {name: {block.session_uid for block in getattr(bpy.data, name)}
                       for name in ("objects", "meshes", "materials", "images")}
        self.touched = {}
        self.retired = []   # Derived images replaced (their nodes moved, in ``bound``): removed on commit.
        self.bound = []     # (node tree, node identifier, earlier image), in order: every image node it rebound.
        self.swapped = []   # (object, earlier mesh): objects this call gave a mesh of their own (an Alt+D copy).
        self.properties = []   # (datablock, key, earlier value or None): custom properties this call set.

    def touch(self, image):
        if image.session_uid not in self.before["images"] or image.session_uid in self.touched:
            return
        prior = image.get(SOURCE)
        self.touched[image.session_uid] = (image, prior.to_dict() if prior is not None else None,
                                           image.use_fake_user)

    def undo(self):
        for tree, node, image in reversed(self.bound):   # The very node (its identifier in its tree), never a name.
            try:
                found = next((n for n in tree.nodes if n.angelo_identifier == node), None)
                if found is not None:
                    found.image = image
            except ReferenceError:
                pass
        for block, key, value in reversed(self.properties):
            try:
                if value is None:
                    block.pop(key, None)
                else:
                    block[key] = value
            except ReferenceError:
                pass
        for obj, mesh in reversed(self.swapped):   # Back to the shared mesh before new meshes go (never their objects).
            try:
                obj.data = mesh
            except ReferenceError:
                pass
        for name in ("objects", "meshes", "materials", "images"):   # Objects first: they use the rest.
            data = getattr(bpy.data, name)
            for block in [b for b in data if b.session_uid not in self.before[name]]:
                data.remove(block)
        for image, prior, fake in self.touched.values():
            try:
                if prior is None:
                    image.pop(SOURCE, None)
                else:
                    image[SOURCE] = prior
                image.use_fake_user = fake
            except ReferenceError:
                pass

    def commit(self, outer):
        """Done: replaced derived images go once nothing can undo the swap (an enclosing call may still refuse)."""
        if outer is not None:
            outer.retired.extend(self.retired)
            outer.bound.extend(self.bound)
            outer.swapped.extend(self.swapped)
            outer.properties.extend(self.properties)
            return
        for old, _new in self.retired:
            try:
                if old.users == 0:
                    bpy.data.images.remove(old)
            except ReferenceError:
                pass


@contextlib.contextmanager
def transaction():
    """Run a load or a placement so that, should it raise, the file is as it was: new objects, meshes, materials
    and images are removed, the pictures' marks and fake users put back, and materials that a refreshed relief or
    normal-map copy took over use the earlier image again."""
    changes = _Changes()
    _active.append(changes)
    try:
        yield changes
    except BaseException:
        changes.undo()
        raise
    finally:
        _active.remove(changes)
    changes.commit(_active[-1] if _active else None)


def bind(node, image):
    """Set an image node of a decal material to ``image``, put back should the enclosing call be refused."""
    if _active:
        _active[-1].bound.append((node.id_data, node.angelo_identifier, node.image))
    node.image = image


def set_property(block, key, value):
    """Set a custom property of a datablock, put back should the enclosing call be refused."""
    if _active:
        _active[-1].properties.append((block, key, block.get(key)))
    block[key] = value


def own_mesh(obj):
    """Give ``obj`` a copy of a mesh it shares (an Alt+D duplicate), put back should the enclosing call be refused:
    a rollback then removes the copy, never the object."""
    old = obj.data
    if _active:
        _active[-1].swapped.append((obj, old))
    obj.data = old.copy()


def _retire(old, new):
    """Move every decal material's own image node that samples ``old`` to ``new``, each node journalled (``bind``: a
    refusal puts each back on the image it had, however many old images one new one replaced); ``old`` itself goes
    when the enclosing call commits (at once outside one), unless something else still uses it."""
    from .decal_material import _seal, decal_texture, unchanged
    used = {slot.material for obj in bpy.data.objects if getattr(obj, "angelo_decal", None) is not None
            and obj.angelo_decal.is_decal for slot in obj.material_slots}   # Object-linked slots too.
    used.discard(None)   # An empty decal slot: no material to look at.
    for material in used:   # Materials decals draw with, their own node only: a host shader using ``old`` keeps it.
        if not only_decals_use(material):   # Used by another object or host too: what it shows stays.
            continue
        node = decal_texture(material)
        if node is not None and node.image == old and unchanged(material):   # One the person changed keeps its own.
            bind(node, new)
            _seal(material)
    if _active:
        _active[-1].retired.append((old, new))
    elif old.users == 0:
        bpy.data.images.remove(old)


def only_decals_use(material):
    """Whether nothing but decals of the material's own host (or meshes only they use) uses ``material``: one an
    ordinary object, or a decal on another host, also shows is never changed in place for a decal."""
    from .decal_material import _bound
    host = (_bound(material) or {}).get("host")
    decals = {obj for obj in bpy.data.objects if getattr(obj, "angelo_decal", None) is not None
              and obj.angelo_decal.is_decal and (host is None or obj.angelo_decal.host == host)}
    if material.use_fake_user or material.asset_data is not None:   # Adopted by the person: theirs.
        return False
    return all(user in decals or (isinstance(user, bpy.types.Mesh) and all(o in decals for o in _owners(user)))
               for user in bpy.data.user_map(subset=[material]).get(material, ()))


def _owners(mesh):
    return [obj for obj in bpy.data.objects if obj.data == mesh]


def _touch(image):
    for changes in _active:
        changes.touch(image)
