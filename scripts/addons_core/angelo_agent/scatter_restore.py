# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bring Back Scatter: undo Make Editable on a system (doc/angelo/scatter.rst, "Make Editable"; ``scatter_realize``).

It deletes exactly the objects Make Editable made, by the links it recorded, that still come from the system (in one
batch), and the actions it made once unused; its collections and holder empty stay, empty, for the person to delete
(a file can reference them without a counted user: a driver's path, a modifier's or physics setting's pointer, a
script), and Bring Back refuses an arrangement it cannot restore exactly (``_arrangement``); then it gives the system and its wind back their switches (each modifier's by ``persistent_uid``), and when the
wind was deleted meanwhile it shows the system as it was before the wind. ``realize`` uses the same helpers to undo a
conversion that failed.
"""

import json

import bpy

from . import scatter_spec, scatter_wind
from .ui_text import n_

NOT_EDITABLE = n_("{system} was not made editable")
LEFT = n_("The collections {names} stay, emptied: they are safe to delete in the Outliner if you no longer use them")
KEPT = n_("The collections {names} stay with what else is in them")
HOLDER_LEFT = n_("The empty {name} stays with nothing under it: it is safe to delete if you no longer use it")
HOLDER_KEPT = n_("The empty {name} stays with what is parented to it")
ARRANGED = n_("{system} cannot be brought back exactly: {what}. Undo that change or move it back, then bring the "
              "scatter back")
ARRANGED_FIRST = n_("{system} cannot be made editable in a way Bring Back Scatter could undo exactly: {what}. Change "
                    "that first, then make it editable")
LINKED_TWICE = n_("a collection holding it or its wind is linked in more than one place")
DISABLED_APART = n_("it and its wind are not shown through the same collections in every view layer, in the viewport "
                    "and in renders")
OTHER_COPIES = n_("another wind object also sways it")


def _ancestry(obj, parents):
    """Every collection ``obj`` is in and every collection above those, and the scene-collection links among them."""
    out, todo = [], list(obj.users_collection)
    while todo:
        collection = todo.pop()
        if collection in out:
            continue
        out.append(collection)
        todo.extend(parents.get(collection.as_pointer(), ()))
    return out


def _arrangement(system, wind, bound):
    """Why Bring Back could not restore the scatter exactly (a translated reason), or None. Exact restoration needs
    each of the scatter's and its wind's collections linked once, the wind's collections disabled exactly where the
    scatter's are, and its own wind alone swaying it (``scatter_wind.check_place`` covers scenes and view layers)."""
    parents, links = {}, {}
    for parent in list(bpy.data.collections) + [scene.collection for scene in bpy.data.scenes]:
        for child in parent.children:
            parents.setdefault(child.as_pointer(), []).append(parent)
            links[child.as_pointer()] = links.get(child.as_pointer(), 0) + 1
    if any(other is not wind for other in bound):
        return OTHER_COPIES
    for obj in [system] + ([wind] if wind is not None else []):
        if any(links.get(c.as_pointer(), 0) > 1 for c in _ancestry(obj, parents)):
            return LINKED_TWICE
    if wind is not None:   # One check over every scene, view layer and mode, by Blender's own visibility rules.
        for scene in bpy.data.scenes:
            for layer in scene.view_layers:
                for shown in scatter_wind.presence(scene, layer):
                    if (wind.as_pointer() in shown) != (system.as_pointer() in shown):
                        return DISABLED_APART
    return None


def _switches(obj):
    """What Make Editable switches off on ``obj``, to give back: its visibility and each Geometry Nodes modifier's,
    keyed by the modifier's ``persistent_uid`` (a rename keeps it; another modifier given the old name is not it)."""
    return {"hide_viewport": bool(obj.hide_viewport), "hide_render": bool(obj.hide_render),
            "modifiers": {str(mod.persistent_uid): [bool(mod.show_viewport), bool(mod.show_render)]
                          for mod in obj.modifiers if mod.type == "NODES"}}


def _put_back(obj, switches):
    if obj is None or not switches:
        return
    obj.hide_viewport, obj.hide_render = switches["hide_viewport"], switches["hide_render"]
    by_uid = {str(mod.persistent_uid): mod for mod in obj.modifiers}
    for uid, (viewport, render) in switches["modifiers"].items():
        mod = by_uid.get(uid)
        if mod is not None:
            mod.show_viewport, mod.show_render = viewport, render


def _alive(ids):
    out = []
    for item in ids:
        if item is None:
            continue   # Not made yet when a failure stopped the copying.
        try:
            item.name   # A removed ID raises here.
        except ReferenceError:
            continue
        out.append(item)
    return out


def _used_elsewhere(obj, made):
    """Whether any ID besides ``made`` (and the collections that hold ``obj``) uses ``obj``."""
    ours = {item.as_pointer() for item in _alive(made)} | {c.as_pointer() for c in obj.users_collection}
    users = bpy.data.user_map(subset={obj}).get(obj, set())
    return any(user.as_pointer() not in ours for user in users)


def _remove(objects, collections, holder, actions, linked_under=(), containers=True):
    """Delete what Make Editable made. ``containers`` False (Bring Back) deletes only the objects and unused actions,
    leaving its collections and holder empty for the person: a file can reference a collection or an object without
    a counted user (a driver's path, a modifier's or a physics setting's pointer, a script), so no check can show
    that deleting one breaks nothing. A failed conversion (``realize``) removes all it made just now."""
    # One batch: removing objects one by one relinks the file's objects each time (10,000 took 16 s, 100,000 did not
    # finish in 50 minutes); Blender's batch removal frees them together.
    bpy.data.batch_remove(_alive(objects))
    for action in actions:
        try:
            if action.users == 0:
                bpy.data.actions.remove(action)
        except ReferenceError:
            continue
    if not containers:
        return
    try:
        # A person's own objects under it, or anything of theirs that uses it (a constraint's target), keep it.
        if holder is not None and not holder.children and not _used_elsewhere(holder, objects):
            bpy.data.objects.remove(holder)
    except ReferenceError:
        pass
    # ``collections`` keeps each one at the place Make Editable made it (None for one deleted since): the first is
    # the top collection, linked under ``linked_under``; every other is a layer's, linked under the top one only.
    homes = _alive(linked_under)
    top = _alive(collections[:1])
    for index, collection in reversed(list(enumerate(collections))):
        if collection is None:
            continue
        try:
            if collection.all_objects or collection.children or collection.use_fake_user:
                continue
            # Only the links Make Editable made, counted edge by edge, are its own: any other use (a collection or
            # scene the person linked it under, an Empty instancing it, a scene's rigid body world, even from a
            # parent it was also linked under) is one more user, and keeps it.
            parents = homes if index == 0 else top
            owned = sum(1 for parent in parents
                        if collection in (parent.collection if isinstance(parent, bpy.types.Scene) else parent)
                        .children[:])
            if collection.users != owned:
                continue
            bpy.data.collections.remove(collection)
        except ReferenceError:
            continue


def restore(context, system):
    """Bring Back Scatter: delete the objects Make Editable made on ``system`` (by recorded link, those that still come
    from it) and its actions once unused, leave its collections and holder empty in place (with anything else in
    them), and give the system and its wind back their switches. The receipt names what stays: ``left`` the containers
    that hold nothing (safe to delete if unused), ``holding`` those that still hold something; ``holder`` the holder
    empty's name (or None) and ``holder_holds`` whether anything is parented to it. Refuses first an
    arrangement it cannot restore exactly."""
    from .scatter_realize import EDITABLE, MADE, SOURCE, record
    made = record(system) if scatter_wind.system_of(system) is system else None
    if made is None:
        raise scatter_spec.refusal(NOT_EDITABLE, code="UNSUPPORTED", system=system.name)
    links = system.get(MADE)
    objects = [obj for obj in (links.values() if hasattr(links, "values") else ())
               if isinstance(obj, bpy.types.Object) and obj.get(SOURCE["system"]) == system]
    recorded = made.get("collections", {})
    collections = [recorded.get(str(n)) if isinstance(recorded.get(str(n)), bpy.types.Collection) else None
                   for n in range(1 + max((int(k) for k in recorded.keys()), default=-1))]   # A gap, never a shift.
    actions = [a for a in made.get("actions", {}).values() if isinstance(a, bpy.types.Action)]
    holder = made.get("holder") if isinstance(made.get("holder"), bpy.types.Object) else None
    before = json.loads(made.get("before", "{}"))
    linked_under = [h for h in made.get("homes", {}).values() if isinstance(h, (bpy.types.Collection, bpy.types.Scene))]
    # Checked before anything is deleted, so nothing changes on a refusal: its own wind, still bound to it (its
    # switches are off while the scatter is editable), must be where the system is, in every scene and view layer,
    # or giving it back would leave the scatter drawn nowhere there.
    wind = scatter_wind.wind_of(system)
    bound = scatter_wind.drawing(system, switched=False)
    if before.get("wind") and wind in bound:
        scatter_wind.check_place(system, wind)
    why = _arrangement(system, wind if wind in bound else None, bound)
    if why is not None:
        raise scatter_spec.refusal(ARRANGED, code="UNSUPPORTED", system=system.name, what=(why, {}))
    for key in (EDITABLE, MADE):   # The record's own links go first, so unused actions read 0 users.
        del system[key]
    removed = len(objects)
    _remove(objects, collections, holder, actions, linked_under, containers=False)
    _put_back(system, before.get("system"))
    _put_back(wind, before.get("wind"))
    if before.get("wind") and not scatter_wind.drawing(system):   # With its switches given back.
        # Nothing draws it any more (its wind deleted, or its System input cleared, while it was editable): the
        # system shows as it did before the wind, never left hidden with its objects gone. A wind object still there
        # keeps its link, so Off can remove it.
        if wind is None:
            scatter_wind.forget(system)
        else:
            scatter_wind._show_system(system)
    # What Bring Back leaves for the person, by name: the containers that hold nothing any more (safe to delete if
    # unused) apart from those that still hold something (the person's own work: never offered for deletion).
    # Each line names its kind of container, so a collection and the holder sharing a name are never confused.
    left, holding = [], []
    for item in _alive(collections):
        (holding if len(item.all_objects) else left).append(item.name)
    holder = (_alive([holder]) or [None])[0] if holder is not None else None
    return {"system": system.name, "removed": removed, "left": left, "holding": holding,
            "holder": holder.name if holder is not None else None,
            "holder_holds": bool(holder is not None and len(holder.children))}


def left_text(receipt):
    """The translated lines naming what Bring Back left: the empty containers as safe to delete if unused, and the
    ones still holding something as staying with it, with no advice to delete them ("" when nothing was left)."""
    from .ui_text import iface_, join
    parts = [iface_(template, names=", ".join(receipt[key])) for key, template in (("left", LEFT), ("holding", KEPT))
             if receipt.get(key)]
    if receipt.get("holder"):
        parts.append(iface_(HOLDER_KEPT if receipt.get("holder_holds") else HOLDER_LEFT, name=receipt["holder"]))
    return join(parts) if parts else ""
