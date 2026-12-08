# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Decals' generated datablocks are found by identity, never by name (2.2.0 audit, decal_material, decal_tool,
bake_maps_emit), in Blender, each with its negative control:

* A shared decal material is bound to its host and the host's material by identity: rename both and give their old
  names to another host and material, and the other host gets a material of its own; Project Decals Again sets aside
  only its own host's materials.
* A library decal's drawn image is found by its mark: an image of the person's with its name is never used or drawn
  over, and a copy carrying the mark (Duplicate) never becomes the image decals sample.
* The bake's temporary Emit graph is removed by identity: a temporary node renamed mid-bake is still removed, and a
  node of the person's that takes its name stays.

No provider, account, network or GPU. Writes results.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

from pathlib import Path  # noqa: E402
from unittest.mock import patch  # noqa: E402

import bpy  # noqa: E402

assert bpy.app.background and "--factory-startup" in sys.argv
OUT = Path(os.environ["ANGELO_QA_DIR"])
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
from angelo_agent import bake_maps_emit, decal, decal_material, decal_props  # noqa: E402

if not hasattr(bpy.types.Object, "angelo_decal"):   # The add-on is not enabled in a factory-startup background run.
    from angelo_agent import decal_tool
    decal_props.register()
    decal_tool.register()

from decals_suite_support import check, fresh, place  # noqa: E402
from decal_audit_support import keeps, painted, run, uv_plane  # noqa: E402


def _materials(objects):
    return {slot.material for obj in objects for slot in obj.material_slots if slot.material is not None}


def _images(objects):
    return {node.image for material in _materials(objects) if material.node_tree
            for node in material.node_tree.nodes if node.type == 'TEX_IMAGE' and node.image is not None}


def host_materials_follow_their_host():
    fresh()
    first, paint = uv_plane("Plate")
    made = place(first, decal="arrow", size=[0.3, 0.3])
    theirs = _materials(made)
    first.name, paint.name = "Plate Old", "Plate Old Paint"   # Renamed; another host and material take the names.
    second, _ = uv_plane("Plate")
    other = place(second, decal="arrow", size=[0.3, 0.3])
    check("another_host_taking_the_old_names_gets_its_own_decal_material", theirs and not _materials(other) & theirs
          and _materials(made) == theirs, first=sorted(m.name for m in theirs),
          second=sorted(m.name for m in _materials(other)))
    shared = next(iter(_materials(other)))   # A copy of the second host's decal material, edited and named to
    copy = shared.copy()                     # sort first: it carries the same marks, so only "as made" tells.
    copy.name = "AAA their edited copy"
    copy.node_tree.nodes.new("ShaderNodeRGB").name = "Their edit"
    again = place(second, decal="arrow", size=[0.2, 0.2], offset=[0.3, 0.0])
    check("an_edited_copy_carrying_the_marks_is_never_reused", copy not in _materials(again)
          and _materials(again) == {shared}, used=sorted(m.name for m in _materials(again)))
    muted = shared.copy()   # A copy differing only in a muted link: changed all the same.
    muted.name = "AAA their muted copy"
    muted.node_tree.links[0].is_muted = True
    again2 = place(second, decal="arrow", size=[0.2, 0.2], offset=[-0.3, 0.0])
    check("a_copy_with_only_a_muted_link_is_never_reused", muted not in _materials(again2),
          used=sorted(m.name for m in _materials(again2)))
    second_before = _materials(other)
    for obj in bpy.data.objects:
        obj.select_set(obj in other)
    with bpy.context.temp_override(selected_objects=list(other)):
        bpy.ops.angelo.decal_project_again()   # Project Decals Again on the second host only.
    check("project_again_rebuilds_only_its_own_hosts_materials", _materials(made) == theirs
          and all(m.get(decal_material.KEY) for m in theirs) and _materials(other) != second_before,
          first=sorted(m.name for m in _materials(made)), second=sorted(m.name for m in _materials(other)))
    check("project_again_keeps_an_edited_unused_copy", copy.name in bpy.data.materials
          and "Their edit" in copy.node_tree.nodes)


def library_images_by_their_mark():
    fresh()
    item_id = "no_entry"
    taken = painted(decal_material.IMAGE_PREFIX + item_id, 8, 0.5)   # The person's, like a library image.
    host, _ = uv_plane("Sign")
    made = place(host, decal=item_id, size=[0.3, 0.3])
    used = _images(made)
    check("an_existing_image_named_like_a_library_image_is_never_used_or_written", keeps(taken, 8, 0.5)
          and used and taken not in used, used=sorted(image.name for image in used))
    drawn = next(iter(used), None)
    copy = drawn.copy() if drawn is not None else None   # Duplicate: the copy carries the mark.
    if copy is not None:
        copy.name = "My edited sign"
        copy.pixels.foreach_set([0.9] * len(copy.pixels))
    more = place(host, decal=item_id, size=[0.2, 0.2], offset=[0.3, 0.0])
    check("a_copy_carrying_the_mark_never_becomes_the_image_decals_sample", copy is not None
          and copy not in _images(more) and _images(more), used=sorted(image.name for image in _images(more)))
    if drawn is not None:   # A setting of the drawn image changed (its alpha): no longer the library's own.
        drawn.alpha_mode = 'PREMUL' if drawn.alpha_mode != 'PREMUL' else 'STRAIGHT'
        edited = place(host, decal=item_id, size=[0.2, 0.2], offset=[0.0, 0.3])
        check("a_library_image_with_a_changed_setting_is_never_taken_for_it", drawn not in _images(edited)
              and _images(edited), used=sorted(image.name for image in _images(edited)))
        more = more + edited
    if drawn is not None:   # Only the edited copy survives: it is still never taken for the library's image.
        for obj in made + more:
            bpy.data.objects.remove(obj, do_unlink=True)
        for material in [m for m in bpy.data.materials if m.users == 0]:
            bpy.data.materials.remove(material)
        for image in [i for i in bpy.data.images if i.get(decal_material.LIBRARY_IMAGE) and i != copy]:
            bpy.data.images.remove(image)
        last = place(host, decal=item_id, size=[0.2, 0.2], offset=[-0.3, 0.0])
        check("a_sole_surviving_edited_copy_is_never_taken_for_the_library_image", copy not in _images(last)
              and _images(last), used=sorted(image.name for image in _images(last)))


def _marked(name, mark):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    material.node_tree.nodes.new("ShaderNodeRGB").name = mark
    return material


def _shows(obj, mark):
    return any(mark in slot.material.node_tree.nodes for slot in obj.material_slots
               if slot.material and slot.material.node_tree)


def mask_source_by_identity():
    fresh()
    host, _ = uv_plane("Hatch")
    steel = _marked("Steel", "Steel's own node")
    [made] = place(host, decal="rust_patch", material="Steel", size=[0.4, 0.4])
    steel.name = "Steel Old"   # Renamed; another material takes the name the decal's field still shows.
    _marked("Steel", "The namesake's node")
    for material in [slot.material for slot in made.material_slots if slot.material]:   # The shared material set
        material[decal_material.KEY] = ""   # aside (as Project Decals Again does): the decal's own is made again.
    projected = decal.reproject(made) is not None
    check("a_material_decal_follows_its_renamed_source_not_a_namesake", projected
          and _shows(made, "Steel's own node") and not _shows(made, "The namesake's node"),
          materials=[slot.material.name for slot in made.material_slots if slot.material])
    _marked("Brass", "Brass's own node")
    made.angelo_decal.material = "Brass"   # The person picks another material in the Material field: now that one.
    decal.reproject(made)
    check("choosing_another_material_in_the_field_rebinds_the_decal", _shows(made, "Brass's own node")
          and not _shows(made, "Steel's own node"),
          materials=[slot.material.name for slot in made.material_slots if slot.material])


def emit_graph_by_identity():
    fresh()
    _host, material = uv_plane("Crate")
    tree = material.node_tree
    record = bake_maps_emit.new_record(material)
    bake_maps_emit.emit(material, "BASE_COLOR", record)
    added = set(record["nodes"])
    renamed = next(node for node in tree.nodes if node.angelo_identifier in added)
    old = renamed.name
    renamed.name = "Renamed by a handler"
    person = tree.nodes.new("ShaderNodeRGB")
    person.name = old   # The person's node takes the temporary node's name.
    person_name = person.name
    bake_maps_emit.restore(record)
    names = {node.name for node in tree.nodes}
    check("a_renamed_temporary_node_is_removed_and_the_persons_namesake_stays", person_name == old
          and "Renamed by a handler" not in names and old in names
          and not added.intersection(node.angelo_identifier for node in tree.nodes), names=sorted(names))


def card_layout_holds_its_host_in_main():
    from angelo_agent import card_keep_clear, decal_card, live_target

    fresh()
    original, _ = uv_plane("Shared Backplate")
    path = OUT / "layout-namesake.blend"
    bpy.data.libraries.write(str(path), {original})
    with bpy.data.libraries.load(str(path), link=True) as (_source, loaded):
        loaded.objects = [original.name]
    linked, = loaded.objects
    bpy.context.scene.collection.objects.link(linked)
    bpy.context.view_layer.update()
    check("decals_layout_fixture_has_a_local_and_linked_namesake", linked.name == original.name and linked.library)
    card = decal_card.DecalCard(original.name, 1, False, None, None, None, host=original)
    with patch.object(card_keep_clear, "view_screen", return_value=card_keep_clear.NOTHING) as screen:
        card.version()
        check("decals_version_projects_only_the_held_object", screen.call_args.args[0] == (original,)
              and card_keep_clear._shows(bpy.context.view_layer, original))
        evaluated = original.evaluated_get(bpy.context.evaluated_depsgraph_get())
        check("object_ref_refuses_an_evaluated_object", evaluated.is_evaluated and live_target.object_ref(evaluated)() is None)
        with bpy.data.temp_data() as temporary:
            outside = temporary.objects.new(original.name, None)
            check("object_ref_refuses_a_temporary_main_object", live_target.object_ref(outside)() is None)
        bpy.data.objects.remove(original)
        card.version()
        check("decals_version_leaves_the_target_empty_after_host_deletion", screen.call_args.args[0] == ())


run("DECAL IDENTITY", (host_materials_follow_their_host, library_images_by_their_mark, mask_source_by_identity,
                       emit_graph_by_identity, card_layout_holds_its_host_in_main))
