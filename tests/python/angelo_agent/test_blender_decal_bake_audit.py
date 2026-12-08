# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Decal bake-down, the maintainer's 2.2.0 audits (decal_bake, decal_bake_records, decal_ui, decal_card), in
Blender, each class with its negative control:

* Originals: a bake holds the host's own materials by identity, so a material in no other use survives save and
  reopen, a renamed one is followed (not a decoy with its old name), an empty slot stays empty, a legacy name receipt
  is read and upgraded by a re-bake, and Unbake refuses, changing nothing, when an original is gone or its slot was
  removed.
* Outputs: everything a bake makes is new and held by identity under a token on host and outputs: existing images
  of each output's would-be name (same and different size) and a material of its name are never written; a re-bake
  while baked writes its own outputs again; a second host taking a renamed host's name, or a duplicate carrying a
  copy of the record, never writes another host's outputs; a mesh shared with another object (Alt+D) is refused;
  Unbake removes only its own unused, unchanged outputs.
* Scene: the card holds its host by identity (renamed, its old name taken) and bakes in its own scene and view
  layer (here not the first) with other scenes current at the click, between passes, at Cancel and at Show Decals
  Again; the scene holds the bake's engine and samples only during each pass, so the person's edits between passes
  stay theirs.

No provider, account, network or GPU (Cycles on the CPU). Writes results.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import bpy  # noqa: E402

assert bpy.app.background and "--factory-startup" in sys.argv
OUT = Path(os.environ["ANGELO_QA_DIR"])
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
from angelo_agent import decal, decal_bake, decal_props, live_target  # noqa: E402

if not hasattr(bpy.types.Object, "angelo_decal"):   # The add-on is not enabled in a factory-startup background run.
    from angelo_agent import decal_tool
    decal_props.register()
    decal_tool.register()

from decals_suite_support import check, fresh, place, report  # noqa: E402
from decal_audit_support import keeps, painted, run, uv_plane  # noqa: E402
from decal_bake_audit_layouts import (  # noqa: E402
    an_edited_output_is_never_written, animated_and_legacy_layouts, faces_remaps_and_copied_layers,
    layouts_owners_and_maps,
    one_revision_and_its_scene, retirement_touches_only_unused_outputs, revisions_and_provenance,
    slots_and_marks_as_the_bake_left_them)


def _scratch_left():
    """Scratch images a bake left in the file (each pass's own is removed by identity, so a save never holds one)."""
    return [image.name for image in bpy.data.images if image.name.startswith("Angelo Decal Bake Scratch")]


def _refused(call):
    try:
        call()
    except Exception as error:   # Refused, or (before the fix) whatever the call raised.
        return str(error)
    return None


def originals_survive_save_and_reopen():
    fresh()
    plane, material = uv_plane("Keel")   # A material in no other use: the case that broke. Its decal shades
    place(plane, decal="no_entry", finish="OWN", size=[0.3, 0.3])   # on its own: nothing else holds the material.
    fin, renamed = uv_plane("Fin")
    place(fin, decal="vent", size=[0.4, 0.2])
    decal_bake.bake(bpy.context, plane, 512)
    decal_bake.bake(bpy.context, fin, 512)
    renamed.name = "Fin Lacquer"   # Renamed after the bake; a decoy takes its old name.
    decoy = bpy.data.materials.new("Fin Paint")
    decoy.use_fake_user = True
    name, users = material.name, material.users
    path = str(OUT / "baked.blend")
    saved = bpy.ops.wm.save_as_mainfile(filepath=path)
    opened = bpy.ops.wm.open_mainfile(filepath=path)
    plane, fin = bpy.data.objects["Keel"], bpy.data.objects["Fin"]
    kept = bpy.data.materials.get(name)
    errors = [_refused(lambda host=host: decal_bake.unbake(host)) for host in (plane, fin)]
    back, fin_back = plane.material_slots[0].material, fin.material_slots[0].material
    check("a_bake_holds_the_hosts_own_material", users == 1, users=users)   # The bake's record alone.
    check("unbake_after_save_and_reopen_gives_the_material_back", saved == opened == {'FINISHED'} and kept is not None
          and back == kept and errors[0] is None, kept=kept is not None, back=back.name if back else None,
          error=errors[0])
    check("unbake_after_save_and_reopen_follows_a_renamed_original_not_a_decoy", fin_back is not None
          and fin_back.name == "Fin Lacquer" and errors[1] is None, back=fin_back.name if fin_back else None,
          error=errors[1])


def missing_and_legacy_originals():
    fresh()
    plane, material = uv_plane("Rudder")
    plane.data.materials.append(None)   # An empty slot: it stays empty.
    place(plane, decal="vent", size=[0.4, 0.2])
    decal_bake.bake(bpy.context, plane, 512)
    baked = plane.material_slots[0].material
    bpy.data.materials.remove(material)   # The original deleted while baked.
    refused = _refused(lambda: decal_bake.unbake(plane))
    still = [slot.material for slot in plane.material_slots]
    check("unbake_refuses_a_missing_original_before_changing_any_slot", refused is not None
          and "Rudder Paint" in refused and still == [baked, baked]
          and all(obj.angelo_decal.baked for obj in decal.decals_of(plane)),
          refused=refused, slots=[m.name if m else None for m in still])

    fresh()
    keel, first_paint = uv_plane("Stem")
    second_paint = bpy.data.materials.new("Stem Second")
    keel.data.materials.append(second_paint)
    place(keel, decal="vent", size=[0.4, 0.2])
    decal_bake.bake(bpy.context, keel, 512)
    stem_baked = keel.material_slots[0].material
    bpy.data.materials.remove(second_paint)   # A later original deleted: the earlier slot is not restored either.
    refused = _refused(lambda: decal_bake.unbake(keel))
    check("unbake_refuses_a_later_missing_original_changing_no_slot", refused is not None
          and [slot.material for slot in keel.material_slots] == [stem_baked, stem_baked], refused=refused)

    fresh()
    plane, material = uv_plane("Rudder")
    plane.data.materials.append(None)
    place(plane, decal="vent", size=[0.4, 0.2])
    decal_bake.bake(bpy.context, plane, 512)
    bpy.data.materials.remove(material)
    primer = bpy.data.materials.new("Rudder Primer")
    plane[decal_bake.UNBAKED] = ["Rudder Primer", ""]   # A receipt from before the fix: names.
    place(plane, decal="arrow", size=[0.3, 0.3])
    decal_bake.bake(bpy.context, plane, 512)   # A re-bake over it holds the original it finds.
    record = plane.get(decal_bake.UNBAKED)
    upgraded = hasattr(record, "keys") and record.get("0") == primer
    decal_bake.unbake(plane)
    slots = [slot.material for slot in plane.material_slots]
    check("a_rebake_upgrades_a_legacy_receipt_and_unbake_keeps_an_empty_slot", upgraded and slots == [primer, None],
          upgraded=upgraded, slots=[m.name if m else None for m in slots])

    fresh()
    host, own = uv_plane("Strut")
    host.data.materials.append(bpy.data.materials.new("Strut Trim"))
    place(host, decal="vent", size=[0.4, 0.2])
    decal_bake.bake(bpy.context, host, 512)
    host.active_material_index = 1
    with bpy.context.temp_override(object=host, active_object=host):
        bpy.ops.object.material_slot_remove()   # A slot removed while baked.
    refused = _refused(lambda: decal_bake.unbake(host))
    check("unbake_refuses_while_a_recorded_slot_is_gone_and_keeps_the_record", refused is not None
          and decal_bake.UNBAKED in host and len(host.material_slots) == 1, refused=refused)

    fresh()
    tail, _ = uv_plane("Tail")
    tail.data.materials.append(None)   # A trailing empty slot, removed while baked: the layout changed.
    place(tail, decal="vent", size=[0.4, 0.2])
    decal_bake.bake(bpy.context, tail, 512)
    tail.active_material_index = 1
    with bpy.context.temp_override(object=tail, active_object=tail):
        bpy.ops.object.material_slot_remove()
    refused = _refused(lambda: decal_bake.unbake(tail))
    check("unbake_refuses_when_a_trailing_empty_slot_is_gone", refused is not None and decal_bake.UNBAKED in tail,
          refused=refused)
    fin, _ = uv_plane("Fin")
    fin.data.materials.append(bpy.data.materials.new("Fin Trim"))
    place(fin, decal="vent", size=[0.4, 0.2])
    decal_bake.bake(bpy.context, fin, 512)
    fin[decal_bake.UNBAKED] = ["Fin Paint", "Fin Trim"]   # A legacy receipt, then its trailing slot removed.
    fin.active_material_index = 1
    with bpy.context.temp_override(object=fin, active_object=fin):
        bpy.ops.object.material_slot_remove()
    slots = [slot.material for slot in fin.material_slots]
    refused = _refused(lambda: decal_bake.unbake(fin))
    check("legacy_unbake_refuses_a_removed_slot_instead_of_dropping_its_original", refused is not None
          and [slot.material for slot in fin.material_slots] == slots and decal_bake.UNBAKED in fin, refused=refused)


def a_refused_pass_leaves_the_earlier_bake():
    fresh()
    host, _ = uv_plane("Mast")
    place(host, decal="vent", size=[0.4, 0.2])
    decal_bake.bake(bpy.context, host, 512)
    before = (host.material_slots[0].material, host[decal_bake.OUTPUTS]["token"])
    place(host, decal="arrow", size=[0.3, 0.3])
    steps = decal_bake.bake_steps(bpy.context, host, 512)
    next(steps)
    layer = bpy.context.view_layer
    layer.material_override = bpy.data.materials.new("Clay")   # An ordinary refusal between passes.
    refused = _refused(lambda: [None for _ in steps])
    layer.material_override = None
    check("a_refused_pass_leaves_the_earlier_bake_as_it_was", refused is not None
          and (host.material_slots[0].material, host[decal_bake.OUTPUTS]["token"]) == before, refused=refused)


def visibility_and_shared_slots():
    fresh()
    scene = bpy.context.scene
    hull, _ = uv_plane("Keelson")
    decals = place(hull, decal="vent", size=[0.4, 0.2])
    other = scene.view_layers.new("Their layer")
    for obj in decals:
        obj.hide_set(True, view_layer=other)   # The person's own choice in another layer.
    decal_bake.bake(bpy.context, hull, 512)
    decal_bake.unbake(hull)
    check("unbake_restores_only_the_visibility_the_bake_changed",
          all(obj.hide_get(view_layer=other) for obj in decals)
          and not any(obj.hide_get(view_layer=bpy.context.view_layer) for obj in decals),
          other=[obj.hide_get(view_layer=other) for obj in decals])
    bpy.context.view_layer.name = "Renamed while baked"   # Found again by its own mark, not its name.
    decal_bake.unbake(hull)
    check("unbake_finds_a_renamed_view_layer", not any(obj.hide_get(view_layer=bpy.context.view_layer)
                                                        for obj in decals))
    second, _ = uv_plane("Keelson Two")
    decal_bake.bake(bpy.context, hull, 512)
    decals[0].angelo_decal.host = second   # Its Host field changed while baked: still the first host's to show.
    decal_bake.unbake(hull)
    check("unbake_shows_a_decal_whose_host_was_changed", not decals[0].hide_get(view_layer=bpy.context.view_layer)
          and not decals[0].angelo_decal.baked)
    decals[0].angelo_decal.host = hull
    decal_bake.bake(bpy.context, hull, 512)
    linked = hull.copy()   # Alt+D after the bake: Unbake would change the copy's slots too.
    scene.collection.objects.link(linked)
    slots = [slot.material for slot in hull.material_slots]
    refused = _refused(lambda: decal_bake.unbake(hull))
    check("unbake_of_a_mesh_shared_after_the_bake_is_refused_changing_nothing", refused is not None
          and "shares its mesh" in refused and [slot.material for slot in hull.material_slots] == slots
          and decal_bake.UNBAKED in hull, refused=refused)
    scene.view_layers.remove(other)


def namesakes_are_never_written():
    fresh()
    plane, _material = uv_plane("Hull")
    place(plane, decal="vent", size=[0.4, 0.2])
    artwork = bpy.data.materials.new(decal_bake.PREFIX + "Hull")   # The person's, named like the bake's.
    artwork.use_nodes = True
    artwork.node_tree.nodes.new("ShaderNodeRGB").name = "Artist's colour"
    nodes_before = sorted(node.name for node in artwork.node_tree.nodes)
    pictures = {"Base Color": (16, 0.25), "ORM": (512, 0.5), "Normal": (512, 0.75)}   # Different and same size.
    images = {role: painted(decal_bake.PREFIX + "Hull " + role, size, value) for role, (size, value) in
              pictures.items()}
    error = _refused(lambda: report.setdefault("_facts", decal_bake.bake(bpy.context, plane, 512)))
    facts = report.pop("_facts", {"images": [], "material": None})
    check("an_existing_material_named_like_the_bakes_keeps_its_nodes", error is None
          and sorted(node.name for node in artwork.node_tree.nodes) == nodes_before
          and plane.material_slots[0].material != artwork, error=error, baked=facts["material"],
          nodes=sorted(n.name for n in artwork.node_tree.nodes))
    check("existing_images_named_like_each_output_keep_their_pixels", error is None
          and all(keeps(images[role], size, value) for role, (size, value) in pictures.items())
          and not set(facts["images"]) & {image.name for image in images.values()}, baked=facts["images"])
    deck, _ = uv_plane("Deck")   # Every role at the other size relationship too.
    place(deck, decal="vent", size=[0.4, 0.2])
    opposite = {"Base Color": (512, 0.3), "ORM": (16, 0.6), "Normal": (16, 0.9)}
    theirs = {role: painted(decal_bake.PREFIX + "Deck " + role, size, value) for role, (size, value) in
              opposite.items()}
    deck_error = _refused(lambda: report.setdefault("_deck", decal_bake.bake(bpy.context, deck, 512)))
    deck_facts = report.pop("_deck", {"images": []})
    check("existing_images_named_like_each_output_keep_their_pixels_at_the_other_sizes", deck_error is None
          and all(keeps(theirs[role], size, value) for role, (size, value) in opposite.items())
          and not set(deck_facts["images"]) & {image.name for image in theirs.values()}, error=deck_error,
          baked=deck_facts["images"])
    if error is not None:
        return
    first = facts
    decal_bake.unbake(plane)
    third = decal_bake.bake(bpy.context, plane, 512)   # Unbake freed its own unused, unchanged outputs only.
    check("a_bake_after_unbake_keeps_its_names_and_the_namesakes", third["material"] == first["material"]
          and third["images"] == first["images"] and artwork.name == decal_bake.PREFIX + "Hull"
          and all(keeps(images[role], size, value) for role, (size, value) in pictures.items()),
          first=first, third=third)
    place(plane, decal="arrow", size=[0.3, 0.3])   # Re-bake while baked: never its earlier outputs rewritten.
    material = plane.material_slots[0].material
    nodes = sorted(node.name for node in material.node_tree.nodes)
    again = decal_bake.bake(bpy.context, plane, 512)
    check("a_rebake_while_baked_never_rewrites_its_earlier_outputs", plane.material_slots[0].material != material
          and sorted(node.name for node in material.node_tree.nodes) == nodes, first=first, second=again)
    edited = plane.material_slots[0].material
    uv_node = next(node for node in edited.node_tree.nodes if node.bl_idname == "ShaderNodeUVMap")
    uv_node.uv_map = "Their own UVs"   # A setting only: no node added or removed.
    decal_bake.unbake(plane)
    check("unbake_keeps_an_output_the_person_edited", edited.name in bpy.data.materials
          and edited.node_tree.nodes[uv_node.name].uv_map == "Their own UVs", material=edited.name)


def outputs_belong_to_their_host():
    fresh()
    first, _ = uv_plane("Panel")
    place(first, decal="vent", size=[0.4, 0.2])
    made = decal_bake.bake(bpy.context, first, 512)
    theirs = first.material_slots[0].material
    their_image = next(n.image for n in theirs.node_tree.nodes if n.type == 'TEX_IMAGE')
    digest = sum(their_image.pixels[:])
    nodes = sorted(node.name for node in theirs.node_tree.nodes)
    first.name = "Panel Old"   # Renamed; another host takes its old name and is baked.
    second, _ = uv_plane("Panel", colour=(0.8, 0.1, 0.1, 1.0))
    place(second, decal="arrow", size=[0.3, 0.3])
    again = decal_bake.bake(bpy.context, second, 512)

    def untouched():
        return (first.material_slots[0].material == theirs and sorted(n.name for n in theirs.node_tree.nodes) == nodes
                and abs(sum(their_image.pixels[:]) - digest) < 1e-3)
    check("a_second_host_with_the_name_never_writes_the_firsts_outputs", untouched()
          and second.material_slots[0].material != theirs and not set(again["images"]) & set(made["images"]),
          first=made, second=again)
    copy = first.copy()   # Shift+D: the record is copied with it.
    copy.data = first.data.copy()
    bpy.context.scene.collection.objects.link(copy)
    place(copy, decal="arrow", size=[0.3, 0.3])
    third = decal_bake.bake(bpy.context, copy, 512)
    check("a_duplicated_host_never_writes_the_originals_outputs", untouched()
          and copy.material_slots[0].material != theirs and not set(third["images"]) & set(made["images"]),
          copy=third)
    gate, _ = uv_plane("Gate")   # The baked material given to another object: it is that object's now too.
    gate.material_slots[0].material = theirs
    place(first, decal="arrow", size=[0.3, 0.3], offset=[0.3, 0.0])
    rebaked = decal_bake.bake(bpy.context, first, 512)
    check("a_rebake_never_writes_outputs_another_object_uses", gate.material_slots[0].material == theirs
          and sorted(n.name for n in theirs.node_tree.nodes) == nodes
          and abs(sum(their_image.pixels[:]) - digest) < 1e-3 and first.material_slots[0].material != theirs
          and not set(rebaked["images"]) & set(made["images"]),
          rebaked=rebaked)
    swapped, _ = uv_plane("Swapped")
    place(swapped, decal="vent", size=[0.4, 0.2])
    decal_bake.bake(bpy.context, swapped, 512)
    record = swapped[decal_bake.OUTPUTS]
    base, orm = record["base"], record["orm"]
    record["base"], record["orm"] = orm, base   # Remapped roles (Remap Users, a script): neither is trusted.
    sums = {image.name: sum(image.pixels[:]) for image in (base, orm)}
    place(swapped, decal="arrow", size=[0.3, 0.3])
    remapped = decal_bake.bake(bpy.context, swapped, 512)
    check("a_rebake_never_reuses_remapped_outputs", all(abs(sum(image.pixels[:]) - sums[image.name]) < 1e-3
                                                        for image in (base, orm))
          and not {base.name, orm.name} & set(remapped["images"]), remapped=remapped)
    linked = first.copy()   # Alt+D: the same mesh, so the same slots.
    bpy.context.scene.collection.objects.link(linked)
    place(linked, decal="arrow", size=[0.3, 0.3])
    slots = [slot.material for slot in first.material_slots]
    refused = _refused(lambda: decal_bake.bake(bpy.context, linked, 512))
    check("a_bake_of_a_mesh_shared_with_another_object_is_refused_changing_nothing", refused is not None
          and "shares its mesh" in refused and [slot.material for slot in first.material_slots] == slots,
          refused=refused)


def _scene(name, engine, samples):
    scene = bpy.data.scenes.new(name)
    scene.render.engine, scene.cycles.samples = engine, samples
    return scene


def the_card_bakes_in_its_own_scene():
    fresh()
    a = bpy.context.scene
    a.render.engine, a.cycles.samples = 'BLENDER_WORKBENCH', 37
    plane, own = uv_plane("Wing")
    decals = place(plane, decal="vent", size=[0.4, 0.2])
    eevee = {e.identifier for e in a.render.bl_rna.properties["engine"].enum_items}
    b = _scene("Hangar", 'BLENDER_EEVEE_NEXT' if 'BLENDER_EEVEE_NEXT' in eevee else 'BLENDER_EEVEE', 21)
    shelf = bpy.data.collections.new("Wing parts")
    b.collection.children.link(shelf)
    for obj in (plane, *decals):   # In B only, and only in its second view layer.
        shelf.objects.link(obj)
        for users in list(obj.users_collection):
            if users != shelf:
                users.objects.unlink(obj)
    b.view_layers.new("Lit")
    with bpy.context.temp_override(scene=b, view_layer=b.view_layers[0]):
        b.view_layers[0].update()   # Its layer collections are made on first use.
    b.view_layers[0].layer_collection.children[shelf.name].exclude = True
    layer = b.view_layers["Lit"]
    c = _scene("Elsewhere", 'BLENDER_WORKBENCH', 11)
    from angelo_agent import decal_card, decal_ui
    stand = SimpleNamespace(close=lambda how=None: None, redraw=lambda: None, window=lambda: None)
    kwargs = {"host": plane} if "host" in decal_card.DecalCard.__init__.__code__.co_varnames else {}
    card = decal_card.DecalCard(plane.name, len(decals), False, lambda item, *_: None, decal_ui._bake, decal_ui._unbake,
                                cancel_bake=decal_ui._cancel_bake, **kwargs)
    card.opened_scene, card.opened_window = live_target.scene_ref(b), 0
    plane.name = "Wing Renamed"   # After the card opened: another object takes the old name.
    impostor, impostor_paint = uv_plane("Wing")
    place(impostor, decal="arrow", size=[0.3, 0.3])

    def settings():
        return [(s.name, s.render.engine, s.cycles.samples) for s in (a, b, c)]
    before = settings()

    def current(scene):
        return bpy.context.temp_override(scene=scene, view_layer=scene.view_layers[0])
    with current(a):   # Another scene current at the click.
        card.act("bake", None, stand)
    steps = decal_ui._baking["steps"]
    check("the_cards_bake_starts_on_its_own_host_in_its_own_scene", steps is not None and not card.error
          and settings() == before, error=card.error, settings=settings())
    if steps is None:
        return
    with current(a):   # Between passes: A, then C current; the person edits B's samples between them.
        next(steps)
    b.cycles.samples = 400
    with current(c):
        next(steps)
    check("between_passes_every_scene_holds_its_own_settings", settings() == [before[0], (b.name, before[1][1], 400),
                                                                              before[2]], settings=settings())
    b.cycles.samples = 77
    with current(c):   # Cancelled with C current.
        card.act("cancel_bake", None, stand)
    check("cancel_keeps_the_persons_edit_and_every_scene", settings() == [before[0], (b.name, before[1][1], 77),
                                                                         before[2]], settings=settings())
    check("no_scratch_image_is_left_after_a_cancel", not _scratch_left(), left=_scratch_left())

    with current(a):
        card.act("bake", None, stand)
    steps, done = decal_ui._baking["steps"], False
    for index in range(100):
        with current((c, a)[index % 2]):
            try:
                next(steps)
            except StopIteration:
                done = True
                break
    decal_ui._baking["steps"] = None
    check("a_bake_finished_under_other_scenes_bakes_the_cards_host_in_its_layer", done
          and plane.material_slots[0].material != own and impostor.material_slots[0].material == impostor_paint
          and all(obj.hide_get(view_layer=layer) for obj in decals) and settings()[0] == before[0]
          and settings()[2] == before[2] and b.render.engine == before[1][1], done=done, error=card.error,
          settings=settings())
    check("no_scratch_image_is_left_after_a_bake", not _scratch_left(), left=_scratch_left())
    with current(a):   # Show Decals Again with A current (its mesh only in B): refused, nothing changed.
        card.act("unbake", None, stand)
    check("unbake_with_a_scene_its_mesh_is_not_in_is_refused", bool(card.error)
          and plane.material_slots[0].material != own and all(obj.hide_get(view_layer=layer) for obj in decals),
          error=card.error)
    card.error = ""
    with current(b):   # B current, its first view layer (not the bake's): shown again where the bake hid them.
        card.act("unbake", None, stand)
    check("unbake_from_another_view_layer_shows_the_decals_where_the_bake_hid_them", not card.error
          and plane.material_slots[0].material == own and not any(obj.hide_get(view_layer=layer) for obj in decals),
          error=card.error, hidden=[obj.hide_get(view_layer=layer) for obj in decals])
    for scene in (b, c):
        bpy.data.scenes.remove(scene)


run("DECAL BAKE AUDIT", (namesakes_are_never_written, outputs_belong_to_their_host, missing_and_legacy_originals,
                         slots_and_marks_as_the_bake_left_them, layouts_owners_and_maps,
                         a_refused_pass_leaves_the_earlier_bake, revisions_and_provenance,
                         faces_remaps_and_copied_layers, one_revision_and_its_scene,
                         retirement_touches_only_unused_outputs, animated_and_legacy_layouts,
                         an_edited_output_is_never_written,
                         visibility_and_shared_slots, the_card_bakes_in_its_own_scene,
                         originals_survive_save_and_reopen))   # The last opens a file.
