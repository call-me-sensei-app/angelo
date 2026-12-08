# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a decal bake keeps on the host, and Unbake (doc/angelo/decals.rst, "Baking decals down").

Every record holds datablocks by identity, never by name (2.2.0 audits; Codex reviews r1, r2):

* ``UNBAKED`` on the host: each slot's material before the bake, as an ID reference (a real user, so a material no
  slot shows survives save and reopen; a rename is followed), with its name for the message when it is gone, and the
  slot count. Unbake checks the whole layout first: a removed slot or a deleted original refuses, changing nothing
  and keeping the record. Files from before the fix hold a list of names, still read with the same checks, and a
  re-bake upgrades it before anything is written.
* ``OUTPUTS`` on the host and ``BAKED_BY`` / ``ROLE`` on each output: the images and material its bakes made, under
  one token. A re-bake reuses them only with full evidence (``owned``): the token is this host's alone, each output
  carries it and its own role, the four are distinct, nothing but this host and its own decal materials uses them,
  and none changed since the bake (``_shape``); otherwise every output is made new. Unbake removes an output only on
  the same evidence once nothing uses it; one the person edited, adopted or uses elsewhere stays.
* ``HIDDEN_IN`` on each decal: the scene and view layer the bake hid it in and what it changed there (its viewport
  and render visibility before), so Unbake restores exactly that and nothing the person set themselves.
* A host whose material slots another object shares (Alt+D) is refused at every write: setting them would change
  the other object too.
"""

import uuid

import bpy

from . import decal, live_target
from .decal_fingerprint import _same_layout, layout  # noqa: F401  (layout: decal_bake)
from .decal_fingerprint import shape as _shape  # noqa: F401  (decal_bake, decal_material)
from .decal_spec import Refused

PREFIX = "Angelo Decals Baked "
UNBAKED = "angelo_decal_unbaked"
OUTPUTS = "angelo_decal_baked_outputs"
BAKED_BY = "angelo_decal_baked_by"
ROLE = "angelo_decal_baked_role"
HIDDEN_IN = "angelo_decal_hidden_in"
HIDDEN = "angelo_decal_baked_decals"   # On the host: the very decals its bakes hid ({"0": decal, ...}).
LAYER = "angelo_decal_bake_layer"   # On a view layer a bake hid decals in: its token (a rename or a reopen keeps it).
KINDS = ("material", "base", "orm", "normal")   # The material first: removing it frees the images it uses.
MISSING = ("%s's material %s is gone (slot %d): nothing was changed. Undo to before it was deleted, then show its "
           "decals again.")
SLOTS_GONE = ("%s has fewer material slots than before the bake (slot %d is gone): nothing was changed. Add it back, "
              "then show its decals again.")
AMBIGUOUS = ("%s's record from before 2.2.0 names its material %s (slot %d), and more than one material has that name: "
             "nothing was changed. Rename the one that is not its own, then show its decals again.")
CHANGED = ("%s's slot %d no longer shows its baked material: nothing was changed. Give it the baked material again "
           "(or Undo), then show its decals again.")
RELAYOUT = ("%s's material slots changed while it was baked: show its decals again first, then bake.")
FACES = ("%s's faces, or which slot its faces use, changed while it was baked, so Angelo cannot confirm which "
         "slot each face uses: nothing was changed. Undo that edit, then show its decals again (or give its slots "
         "their materials by hand).")
LAYERS = ("More than one view layer carries the mark of the layer %s's decals were hidden in (one was copied with "
          "Copy Settings): nothing was changed. Rename the copy's layer, or delete it, then show its decals again.")
MOVED = ("%s's material slots were moved, added or relinked while it was baked: nothing was changed. Undo that, then "
         "show its decals again.")
SHARED = ("%s shares its mesh and materials with %s: make it single-user first (Object > Relations > Make Single "
          "User > Object & Data)")


def shares_slots(host):
    """Another object with ``host``'s mesh and a slot linked to that mesh, or None."""
    if not any(slot.link == 'DATA' for slot in host.material_slots):
        return None
    return next((obj for obj in bpy.data.objects if obj != host and obj.data == host.data), None)


def refuse_linked(host):
    if host.library is not None or (host.data is not None and host.data.library is not None):
        raise Refused("%s or its mesh is linked from another file: make both local first (Object > Library Override "
                      "or Make Local > Selected Objects and Data)" % host.name)


def refuse_shared(host):
    other = shares_slots(host)
    if other is not None:
        raise Refused(SHARED % (host.name, other.name))


def _token_holders(token):
    return [obj for obj in bpy.data.objects if hasattr(obj.get(OUTPUTS), "get") and obj[OUTPUTS].get("token") == token]


def _own_decal_materials(host):
    """This host's decal materials that only its own decals use (a copy given to another object is not its own)."""
    from . import decal_material
    bound = [material for material in bpy.data.materials
             if (decal_material._bound(material) or {}).get("host") == host]
    decals = {host, host.data}   # Its decals and their meshes (a slot linked to the mesh is the mesh's use), a mesh
    for obj in decal.decals_of(host):   # only while no other object uses it.
        decals.add(obj)
        if obj.data is not None and obj.data.users == 1:
            decals.add(obj.data)
    users = bpy.data.user_map(subset=bound) if bound else {}
    return {material for material in bound if users.get(material, set()) <= decals}


def _evidence(host, record):
    """``{kind: datablock}`` when every output of ``record`` is verifiably this host's bake, unchanged and used only
    by the host and its own decal materials; else None."""
    token = record.get("token") if hasattr(record, "get") else None
    if not isinstance(token, str) or _token_holders(token) != [host]:
        return None
    blocks = {kind: record.get(kind) for kind in KINDS}
    shapes = dict(record.get("shapes") or {})
    if not all(isinstance(block, bpy.types.ID) and block.get(BAKED_BY) == token and block.get(ROLE) == kind
               and shapes.get(kind) and _shape(block) == shapes[kind] for kind, block in blocks.items()):
        return None
    if len({block.session_uid for block in blocks.values()}) != len(blocks):
        return None
    if any(block.asset_data is not None or block.use_fake_user for block in blocks.values()):
        return None   # Adopted by the person (Mark as Asset, a fake user): never rewritten.
    tree = blocks["material"].node_tree
    if any(getattr(owner, "animation_data", None) is not None and owner.animation_data.action is not None
           for owner in (blocks["material"], tree)):
        return None   # Animated by the person: its keys are not in the fingerprint, so it is kept.
    tree = blocks["material"].node_tree   # The graph samples exactly the recorded images (never a copy swapped in).
    sampled = {node.image for node in tree.nodes if node.type == 'TEX_IMAGE'} if tree is not None else set()
    if sampled != {blocks["base"], blocks["orm"], blocks["normal"]}:
        return None
    allowed = {host, host.data, blocks["material"], *_own_decal_materials(host)}
    users = bpy.data.user_map(subset=list(blocks.values()))
    if any(user not in allowed for block in blocks.values() for user in users.get(block, ())):
        return None
    return blocks


def retirable(host):
    """``{kind: datablock}`` of ``host``'s earlier bake that a new one may retire once unused: all four on full
    evidence (its own, unchanged, used only by the host and its own decals), else none: never an output another
    object uses, the person adopted or changed."""
    record = host.get(OUTPUTS)
    return (_evidence(host, record) or {}) if record is not None else {}


def _names(host):
    return {"material": PREFIX + host.name, "base": PREFIX + host.name + " Base Color",
            "orm": PREFIX + host.name + " ORM", "normal": PREFIX + host.name + " Normal"}


def retire(host, earlier, outputs):
    """After a bake is published: the earlier outputs it verified go once nothing uses them, and the new ones take
    their names where those are free (by identity throughout: a namesake of the person's is never touched)."""
    for kind in KINDS:
        block = earlier.get(kind)
        try:
            if block is not None and block.users == 0:
                (bpy.data.materials if kind == "material" else bpy.data.images).remove(block)
        except ReferenceError:
            pass
    for kind, name in _names(host).items() if outputs else ():
        block, data = outputs[kind], bpy.data.materials if kind == "material" else bpy.data.images
        if block.name != name and not any(other.name == name for other in data):
            block.name = name
    record = host.get(OUTPUTS)
    if outputs and hasattr(record, "get") and record.get("material") == outputs["material"]:
        record["material_name"] = outputs["material"].name   # The name it took.


def discard(outputs):
    """A bake that was not published: its own new outputs, by identity."""
    for kind in KINDS:
        try:
            block = outputs.get(kind)
            if block is not None and block.users == 0:
                (bpy.data.materials if kind == "material" else bpy.data.images).remove(block)
        except ReferenceError:
            pass


def record_outputs(host, token, blocks, scene=None):
    """After the outputs are written: each marked with the token and its role, the host's record holding them and
    their shapes."""
    for kind, block in blocks.items():
        block[BAKED_BY], block[ROLE] = token, kind
    host[OUTPUTS] = {"token": token, "shapes": {kind: _shape(block) or "" for kind, block in blocks.items()},
                     "material_name": blocks["material"].name,
                     **({"scene": scene, "scene_name": scene.name} if scene is not None else {}), **blocks}


def _named(name):
    """A legacy record's material: the one with that name, None when there is none, or ``AMBIGUOUS`` when more than
    one has it (a linked one too): never a guess between two."""
    found = [material for material in bpy.data.materials if material.name == name]
    return found[0] if len(found) == 1 else (None if not found else AMBIGUOUS)


def originals(host, now=None):
    """What ``record_originals`` will write, read before any write: the slots' materials now, or (a re-bake over a
    record from before the fix) that record upgraded, each original it still finds held, the rest named; None to
    keep the record a re-bake already has."""
    saved = host.get(UNBAKED)
    if saved is not None and hasattr(saved, "keys"):
        return None
    if saved is not None:
        names = [str(name) for name in saved]
        found = {str(i): _named(name) for i, name in enumerate(names) if name}   # Held only when unambiguous.
        return {"count": len(names), "layout": now or layout(host),
                "names": {str(i): name for i, name in enumerate(names) if name},
                **{key: material for key, material in found.items() if isinstance(material, bpy.types.Material)}}
    slots = list(host.material_slots)
    return {"count": len(slots), "layout": now or layout(host),
            "names": {str(i): slot.material.name for i, slot in enumerate(slots) if slot.material},
            **{str(i): slot.material for i, slot in enumerate(slots) if slot.material is not None}}


def record_originals(host, record):
    if record is not None:
        host[UNBAKED] = record


def hide(host, decals, scene, view_layer):
    """Mark the baked decals and hide them in the bake's view layer, recording exactly what changed, on each decal and
    in the host's list of the decals its bakes hid (a duplicate of a decal, carrying a copy of its mark, is not)."""
    token = view_layer.get(LAYER) or uuid.uuid4().hex   # The layer's own mark: found again after a rename.
    view_layer[LAYER] = token
    if hasattr(host.get(HIDDEN), "to_dict"):
        listed = dict(host[HIDDEN].to_dict())
    else:   # The first list (a bake from before the fix included): its host's decals already baked come first.
        earlier = [obj for obj in decal.decals_of(host) if obj.angelo_decal.baked and obj not in decals]
        listed = {str(i): obj for i, obj in enumerate(earlier)}
    for obj in decals:
        try:
            shown = live_target.holds(view_layer.objects, obj) and not obj.hide_get(view_layer=view_layer)
            obj[HIDDEN_IN] = {"scene": scene, "layer": view_layer.name, "token": token, "host": host, "hid": shown,
                              "render": obj.hide_render}
            obj.angelo_decal.baked = True
            obj.hide_render = True
            if shown:
                obj.hide_set(True, view_layer=view_layer)
        except ReferenceError:   # Deleted during the bake (a handler, an Outliner delete): nothing to hide.
            continue
        listed[str(len(listed))] = obj
    host[HIDDEN] = listed


def check_scene(host, scene):
    """A baked host is re-baked or shown again only from the scene its bake ran in (recorded on its own record, so
    deleting its decals never removes the evidence)."""
    record = host.get(OUTPUTS)
    baked = record.get("scene") if hasattr(record, "get") else None
    if hasattr(record, "get") and record.get("scene_name") and not isinstance(baked, bpy.types.Scene):
        raise Refused("%s was baked in the scene %s, which is gone: nothing was changed (Undo its deletion, or give "
                      "the slots their materials by hand)" % (host.name, record["scene_name"]))
    if isinstance(baked, bpy.types.Scene) and scene is not None and baked != scene:
        raise Refused("%s was baked in the scene %s: show its decals again or bake it from there"
                      % (host.name, baked.name))


def check_rebake(host, now=None):
    """A re-bake of a baked host: its record must still be restorable and its slots as the bake left them."""
    saved = host.get(UNBAKED)
    if saved is None:
        return
    count = int(saved.get("count", 0)) if hasattr(saved, "keys") else len(saved)
    if len(host.material_slots) != count:
        raise Refused(RELAYOUT % host.name)
    _plan(host, now)


def _plan(host, now=None):
    """[(slot, material or None)] Unbake puts back, after checking the whole layout and every original first; or
    Refused naming what is wrong, nothing changed and the record kept."""
    saved, slots = host.get(UNBAKED), list(host.material_slots)
    if saved is None:
        return []
    if hasattr(saved, "keys"):
        count, names = int(saved.get("count", len(slots))), dict(saved.get("names") or {})
        entries = [(names.get(str(i)), saved.get(str(i))) for i in range(count)]
    else:   # A file from before the fix: names, as it saved them.
        count = len(saved)
        entries = [(str(name) or None, _named(str(name)) if name else None) for name in saved]
    if len(slots) < count:   # A slot removed while baked: its original stays held until the layout takes it back.
        raise Refused(SLOTS_GONE % (host.name, len(slots) + 1))
    if not hasattr(saved, "keys") and len(slots) != count:   # A name-only record has no layout to check a slot
        raise Refused(MOVED % host.name)                      # added (and moved) against: never a guess.
    same = _same_layout(saved.get("layout"), now or layout(host)) if hasattr(saved, "keys") else True
    if same is None:   # Never a guess: refused until the faces are as the bake left them.
        raise Refused(FACES % host.name)
    if not same:
        raise Refused(MOVED % host.name)
    record = host.get(OUTPUTS)
    baked = record.get("material") if hasattr(record, "get") else None
    shapes = dict(record.get("shapes") or {}) if hasattr(record, "get") else {}
    if hasattr(record, "get") and isinstance(baked, bpy.types.Material) and (
            baked.get(BAKED_BY) != record.get("token") or baked.get(ROLE) != "material"
            or (record.get("material_name") and baked.name != record["material_name"] and shapes.get("material")
                and _shape(baked) != shapes["material"])):   # An edited copy remapped in (another name, changed).
        raise Refused(CHANGED % (host.name, 1))   # Remap Users put another material in its place everywhere.
    for index in range(count):   # Each recorded slot still shows the baked material (never the person's new choice;
        # a baked material deleted since leaves nothing to check against).
        if hasattr(record, "get") and (not isinstance(baked, bpy.types.Material) or slots[index].material != baked):
            raise Refused(CHANGED % (host.name, index + 1))
    plan = []
    for index, (name, material) in enumerate(entries):
        if material is AMBIGUOUS:
            raise Refused(AMBIGUOUS % (host.name, name, index + 1))
        if name is not None and not isinstance(material, bpy.types.Material):   # Deleted (Outliner) or not found.
            raise Refused(MISSING % (host.name, name, index + 1))
        plan.append((slots[index], material if name is not None else None))
    return plan


def _layer_of(where):
    """The view layer a decal's record names: by the layer's own mark (a rename keeps it); when a copy carries the
    mark too, the one with the recorded name; else Refused. A record from before the mark: by name."""
    scene = where.get("scene")
    layers = list(scene.view_layers) if isinstance(scene, bpy.types.Scene) else []
    token = where.get("token")
    if not token:
        return next((candidate for candidate in layers if candidate.name == where.get("layer")), None)
    holders = [candidate for candidate in layers if candidate.get(LAYER) == token]
    if len(holders) <= 1:
        return holders[0] if holders else None
    named = [candidate for candidate in holders if candidate.name == where.get("layer")]
    if len(named) == 1:
        return named[0]
    raise Refused(LAYERS % where.get("layer"))


def _show(obj, view_layer):
    """Undo what the bake did to a decal's visibility: in the layer it recorded, only what it changed. A decal from
    before the fix (no record) is shown in ``view_layer``."""
    where = obj.get(HIDDEN_IN)
    if hasattr(where, "get"):
        layer = _layer_of(where)
        if where.get("hid") and layer is not None and live_target.holds(layer.objects, obj):
            obj.hide_set(False, view_layer=layer)
        if obj.hide_render:   # Still the bake's value: back to what it was (a later choice of the person's stays).
            obj.hide_render = bool(where.get("render", False))
        del obj[HIDDEN_IN]
    else:
        obj.hide_render = False
        if view_layer is not None and live_target.holds(view_layer.objects, obj):
            obj.hide_set(False, view_layer=view_layer)


def _owned_by(obj, host):
    where = obj.get(HIDDEN_IN)
    owner = where.get("host") if hasattr(where, "get") else None
    return owner == host if owner is not None else obj.angelo_decal.host == host


def baked_in(host):
    """The scenes its bakes hid decals in (by the decals' records)."""
    listed = host.get(HIDDEN)
    scenes = set()
    for obj in listed.values() if hasattr(listed, "values") else ():
        where = obj.get(HIDDEN_IN) if isinstance(obj, bpy.types.Object) else None
        if hasattr(where, "get") and isinstance(where.get("scene"), bpy.types.Scene):
            scenes.add(where["scene"])
    return scenes


def unbake(host, view_layer=None):
    """Give ``host`` its materials back and show its baked decals again; Refused (nothing changed) when an original
    or its slot is gone, the slots changed, the host is linked, or another object shares the slots. In order: slots,
    visibility, then the records, then its own verified outputs once unused. ``view_layer``: where a decal from
    before the fix is shown (default the context's)."""
    refuse_shared(host)
    refuse_linked(host)
    if host.mode != 'OBJECT':   # Edit Mode holds the faces' slots in its own mesh: nothing can be checked.
        raise Refused("%s is in %s: switch to Object Mode, then show its decals again" % (host.name, host.mode))
    scene = getattr(bpy.context, "scene", None)
    check_scene(host, scene)
    elsewhere = sorted(other.name for other in baked_in(host) if other != scene)
    if scene is not None and elsewhere:   # Its decals were hidden in another scene's layer: shown from there only.
        raise Refused("%s was baked in the scene %s: show its decals again from there" % (host.name, elsewhere[0]))
    plan = _plan(host)
    if view_layer is None:
        view_layer = getattr(bpy.context, "view_layer", None)
    made = retirable(host)   # Read before anything changes.
    listed = host.get(HIDDEN)
    if hasattr(listed, "values"):   # The very decals its bakes hid, owned by this host (a Shift+D copy of the host
        hidden = [obj for obj in listed.values()   # carries a copy of the list; a decal whose Host was changed is
                  if isinstance(obj, bpy.types.Object) and _owned_by(obj, host)]   # still this host's).
    else:   # A bake from before the fix: its host's decals marked baked.
        hidden = [obj for obj in decal.decals_of(host) if obj.angelo_decal.baked]
    for obj in hidden:   # Each decal's layer found before anything changes (a copied layer's mark refuses here).
        where = obj.get(HIDDEN_IN)
        if hasattr(where, "get"):
            _layer_of(where)
    for slot, material in plan:
        slot.material = material
    for obj in hidden:
        if obj.angelo_decal.baked:
            obj.angelo_decal.baked = False
            _show(obj, view_layer)
    for key in (UNBAKED, OUTPUTS, HIDDEN):   # Their references go: nothing is held past Unbake.
        if key in host:
            del host[key]
    retire(host, made, {})
