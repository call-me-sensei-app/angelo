# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""test_blender_decal_bake_audit's sections on what the bake must leave as it was: the slot layout, the paint
texture mark, a duplicated host, adopted and edited outputs, the UV map the material samples. Imported by the suite
after it set its environment and registered the decal properties. Split from it for the repo's 500 lines."""

import bpy
import numpy as np

from angelo_agent import decal_bake
from decals_suite_support import check, fresh, place
from decal_audit_support import painted, uv_plane


def _refused(call):
    try:
        call()
    except Exception as error:   # Refused, or (before the fix) whatever the call raised.
        return str(error)
    return None


def slots_and_marks_as_the_bake_left_them():
    fresh()
    host, own = uv_plane("Boom")
    tree = own.node_tree
    picture = tree.nodes.new("ShaderNodeTexImage")   # The person's paint texture: its active-texture mark.
    picture.image = painted("Boom paint", 16, 0.4)
    tree.nodes.active = picture
    principled = tree.nodes["Principled BSDF"]
    tree.nodes.active = principled   # The active node is the BSDF; the paint texture keeps its mark.
    marked = picture.show_texture
    decals = place(host, decal="vent", size=[0.4, 0.2])
    decal_bake.bake(bpy.context, host, 512)
    check("a_bake_keeps_the_materials_active_node_and_paint_texture_mark", marked and picture.show_texture
          and tree.nodes.active == principled, marked=marked, after=picture.show_texture,
          active=tree.nodes.active.name if tree.nodes.active else None)
    baked = host.material_slots[0].material
    copy = decals[0].copy()   # A duplicate of a baked decal carries its marks; it was never baked.
    bpy.context.scene.collection.objects.link(copy)
    host.data.materials.append(bpy.data.materials.new("Boom Extra"))   # A slot added while baked.
    place(host, decal="arrow", size=[0.3, 0.3])
    refused = _refused(lambda: decal_bake.bake(bpy.context, host, 512))
    check("a_rebake_refuses_when_slots_changed_while_baked", refused is not None
          and host.material_slots[0].material == baked, refused=refused)
    host.data.materials.pop()
    host.material_slots[0].material = bpy.data.materials.new("Boom Choice")   # The person's choice while baked.
    refused = _refused(lambda: decal_bake.unbake(host))
    check("unbake_refuses_when_a_recorded_slot_no_longer_shows_the_baked_material", refused is not None
          and host.material_slots[0].material.name.startswith("Boom Choice") and decal_bake.UNBAKED in host,
          refused=refused)
    host.material_slots[0].material = baked
    decal_bake.unbake(host)
    check("unbake_leaves_a_duplicated_decal_as_it_is", copy.hide_render and copy.angelo_decal.baked,
          render=copy.hide_render)


def layouts_owners_and_maps():
    fresh()
    host, own = uv_plane("Keelboard")
    trim = bpy.data.materials.new("Keelboard Trim")
    host.data.materials.append(trim)
    for polygon in host.data.polygons:   # Half the faces on each slot.
        polygon.material_index = 0 if polygon.index % 2 == 0 else 1
    place(host, decal="vent", size=[0.4, 0.2])
    decal_bake.bake(bpy.context, host, 512)
    with bpy.context.temp_override(object=host, active_object=host):
        host.active_material_index = 0
        bpy.ops.object.material_slot_move(direction='DOWN')   # Moved while baked: faces renumbered.
    slots = [slot.material for slot in host.material_slots]
    refused = _refused(lambda: decal_bake.unbake(host))
    check("unbake_refuses_when_a_slot_was_moved_while_baked", refused is not None
          and [slot.material for slot in host.material_slots] == slots and decal_bake.UNBAKED in host,
          refused=refused)

    fresh()
    grown, _ = uv_plane("Grown")   # Faces added while baked: which slot each face uses can't be confirmed.
    grown.data.materials.append(bpy.data.materials.new("Grown Trim"))
    place(grown, decal="vent", size=[0.4, 0.2])
    decal_bake.bake(bpy.context, grown, 512)
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(grown.data)
    bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=1, use_grid_fill=True)
    bm.to_mesh(grown.data)
    bm.free()
    slots = [slot.material for slot in grown.material_slots]
    refused = _refused(lambda: decal_bake.unbake(grown))
    place(grown, decal="arrow", size=[0.3, 0.3])
    rebake = _refused(lambda: decal_bake.bake(bpy.context, grown, 512))
    check("unbake_and_rebake_refuse_when_the_faces_changed_while_baked", refused is not None and rebake is not None
          and "faces" in refused and "nothing was changed" in refused
          and [slot.material for slot in grown.material_slots] == slots
          and decal_bake.UNBAKED in grown, refused=refused, rebake=rebake)

    fresh()
    twin, paint = uv_plane("Twin")
    twin.data.materials.append(paint)   # The same material in two slots: one scratch node, one snapshot.
    tree = paint.node_tree
    picture = tree.nodes.new("ShaderNodeTexImage")
    picture.image = painted("Twin paint", 16, 0.4)
    tree.nodes.active = picture
    tree.nodes.active = tree.nodes["Principled BSDF"]
    decals = place(twin, decal="vent", size=[0.4, 0.2])
    decal_bake.bake(bpy.context, twin, 512)
    check("a_material_in_two_slots_keeps_its_paint_texture_mark", picture.show_texture
          and not any(n.bl_idname == "ShaderNodeTexImage" and n != picture for n in tree.nodes),
          nodes=sorted(n.name for n in tree.nodes))
    copy = twin.copy()   # Shift+D of the baked host: it carries copies of its records.
    copy.data = twin.data.copy()
    bpy.context.scene.collection.objects.link(copy)
    decal_bake.unbake(copy)
    check("unbake_of_a_duplicated_host_never_shows_the_originals_decals",
          all(obj.hide_get(view_layer=bpy.context.view_layer) and obj.angelo_decal.baked for obj in decals))
    baked = twin.material_slots[0].material
    nodes = sorted(n.name for n in baked.node_tree.nodes)
    baked.asset_mark()   # Adopted by the person.
    place(twin, decal="arrow", size=[0.3, 0.3])
    rebaked = decal_bake.bake(bpy.context, twin, 512)
    check("a_rebake_never_rewrites_an_output_marked_as_an_asset", rebaked["material"] != baked.name
          and sorted(n.name for n in baked.node_tree.nodes) == nodes, rebaked=rebaked)

    fresh()
    results = []
    for name, flipped in (("Plain", False), ("Flipped", True)):   # Bakes onto the map its material samples.
        plate, _ = uv_plane(name)
        if flipped:
            other = plate.data.uv_layers.new(name="Edit")
            for loop in plate.data.loops:
                u, v = plate.data.uv_layers["UVMap"].data[loop.index].uv
                other.data[loop.index].uv = (1.0 - u, v)
            plate.data.uv_layers.active = other   # The edited map, not the render one.
            plate.data.uv_layers["UVMap"].active_render = True
        place(plate, decal="arrow", size=[0.4, 0.3], offset=[0.2, 0.1])
        decal_bake.bake(bpy.context, plate, 512)
        image = next(n.image for n in plate.material_slots[0].material.node_tree.nodes if n.type == 'TEX_IMAGE')
        results.append(np.array(image.pixels[:]))
    check("a_bake_uses_the_uv_map_its_material_samples", np.allclose(results[0], results[1], atol=0.02),
          difference=float(np.abs(results[0] - results[1]).max()))


def an_edited_output_is_never_written():
    fresh()
    host, _ = uv_plane("Spar")
    place(host, decal="vent", size=[0.4, 0.2])
    first = decal_bake.bake(bpy.context, host, 512)
    base = host[decal_bake.OUTPUTS]["base"]
    base.colorspace_settings.name = 'Non-Color'   # A setting of the person's on the baked image.
    digest = sum(base.pixels[:])
    place(host, decal="arrow", size=[0.3, 0.3])
    again = decal_bake.bake(bpy.context, host, 512)
    check("a_rebake_never_writes_an_output_the_person_changed", abs(sum(base.pixels[:]) - digest) < 1e-3
          and base.colorspace_settings.name == 'Non-Color' and again["images"][0] != base.name,
          first=first, again=again)


def revisions_and_provenance():
    fresh()
    host, own = uv_plane("Davit")
    place(host, decal="vent", size=[0.4, 0.2])
    steps = decal_bake.bake_steps(bpy.context, host, 512)
    next(steps)
    next(steps)   # One pass done; the person tweaks the host's material before the next.
    own.node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.123
    refused = _refused(lambda: [None for _ in steps])
    check("a_host_material_edited_mid_bake_refuses_the_bake", refused is not None
          and host.material_slots[0].material == own and decal_bake.UNBAKED not in host, refused=refused)

    decal_bake.bake(bpy.context, host, 512)
    baked = host.material_slots[0].material
    node = next(n for n in baked.node_tree.nodes if n.type == 'TEX_IMAGE')
    copy = node.image.copy()   # The person's edited copy swapped into the baked material.
    copy.pixels.foreach_set(np.full(len(copy.pixels), 0.9, dtype=np.float32))
    node.image = copy
    decal_bake.unbake(host)
    check("unbake_never_retires_a_baked_material_sampling_another_image", baked.name in bpy.data.materials
          and node.image == copy)

    fresh()
    shared, _ = uv_plane("Gantry")
    decals = place(shared, decal="vent", size=[0.4, 0.2])
    other = bpy.data.scenes.new("Dock")
    for obj in (shared, *decals):   # Link Objects to Scene: the same objects in two scenes.
        other.collection.objects.link(obj)
    decal_bake.bake(bpy.context, shared, 512)
    with bpy.context.temp_override(scene=other, view_layer=other.view_layers[0]):
        refused = _refused(lambda: decal_bake.unbake(shared))
    check("unbake_from_another_scene_than_the_bakes_is_refused", refused is not None
          and decal_bake.UNBAKED in shared, refused=refused)
    decal_bake.unbake(shared)
    check("unbake_from_the_bakes_scene_works", decal_bake.UNBAKED not in shared)
    bpy.data.scenes.remove(other)


def faces_remaps_and_copied_layers():
    fresh()
    host, own = uv_plane("Hatch")   # Two slots, two faces each, in order: a slot move then a sort by material gives
    host.data.materials.append(bpy.data.materials.new("Hatch Trim"))   # the very same index sequence back.
    for polygon in host.data.polygons:
        polygon.material_index = 0 if polygon.index < 2 else 1
    place(host, decal="vent", size=[0.4, 0.2])
    decal_bake.bake(bpy.context, host, 512)
    layer = bpy.context.view_layer
    layer.objects.active = host
    with bpy.context.temp_override(object=host, active_object=host):
        host.active_material_index = 0
        bpy.ops.object.material_slot_move(direction='DOWN')
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.select_all(action='SELECT')
        bpy.ops.mesh.sort_elements(type='MATERIAL', elements={'FACE'})
        bpy.ops.object.mode_set(mode='OBJECT')
    sequence = [polygon.material_index for polygon in host.data.polygons]
    slots = [slot.material for slot in host.material_slots]
    refused = _refused(lambda: decal_bake.unbake(host))
    check("unbake_refuses_a_slot_move_hidden_by_a_sort_by_material", refused is not None
          and [slot.material for slot in host.material_slots] == slots and decal_bake.UNBAKED in host,
          refused=refused, sequence=sequence)

    fresh()
    remapped, _ = uv_plane("Hatch Two")
    place(remapped, decal="vent", size=[0.4, 0.2])
    decal_bake.bake(bpy.context, remapped, 512)
    baked = remapped.material_slots[0].material
    replacement = bpy.data.materials.new("Their replacement")
    baked.user_remap(replacement)   # Remap Users: the baked material replaced everywhere, records included.
    refused = _refused(lambda: decal_bake.unbake(remapped))
    check("unbake_refuses_after_remap_users_on_the_baked_material", refused is not None
          and remapped.material_slots[0].material == replacement, refused=refused)

    fresh()
    copied, _ = uv_plane("Hatch Three")
    decals = place(copied, decal="vent", size=[0.4, 0.2])
    decal_bake.bake(bpy.context, copied, 512)
    original = bpy.context.view_layer
    with bpy.context.temp_override(scene=bpy.context.scene):
        bpy.ops.scene.view_layer_add(type='COPY')   # Copy Settings: the copy carries the layer's mark.
    copy = next(layer for layer in bpy.context.scene.view_layers if layer != original)
    decal_bake.unbake(copied)
    check("a_copied_view_layer_never_takes_the_bakes_place",
          not any(o.hide_get(view_layer=original) for o in decals) and all(o.hide_get(view_layer=copy) for o in decals),
          original=[o.hide_get(view_layer=original) for o in decals],
          copy=[o.hide_get(view_layer=copy) for o in decals])
    bpy.context.scene.view_layers.remove(copy)


def one_revision_and_its_scene():
    fresh()
    host, _ = uv_plane("Capstan")
    place(host, decal="vent", size=[0.4, 0.2])
    host.modifiers.new("Smooth", 'SUBSURF').render_levels = 1
    steps = decal_bake.bake_steps(bpy.context, host, 512)
    next(steps)
    next(steps)
    host.modifiers["Smooth"].render_levels = 2   # A modifier setting changed between passes.
    refused = _refused(lambda: [None for _ in steps])
    check("a_modifier_changed_mid_bake_refuses_the_bake", refused is not None and decal_bake.UNBAKED not in host,
          refused=refused)
    host.modifiers.remove(host.modifiers["Smooth"])
    steps = decal_bake.bake_steps(bpy.context, host, 512)
    next(steps)
    next(steps)
    place(host, decal="arrow", size=[0.3, 0.3])   # A decal added between passes.
    refused = _refused(lambda: [None for _ in steps])
    check("a_decal_added_mid_bake_refuses_the_bake", refused is not None and decal_bake.UNBAKED not in host,
          refused=refused)

    decal_bake.bake(bpy.context, host, 512)
    with bpy.context.temp_override(object=host, active_object=host):
        bpy.context.view_layer.objects.active = host
        bpy.ops.object.mode_set(mode='EDIT')
    refused = _refused(lambda: decal_bake.unbake(host))
    with bpy.context.temp_override(object=host, active_object=host):
        bpy.ops.object.mode_set(mode='OBJECT')
    check("unbake_refuses_in_edit_mode", refused is not None and decal_bake.UNBAKED in host, refused=refused)

    other = bpy.data.scenes.new("Quay")
    other.collection.objects.link(host)
    for obj in [o for o in bpy.data.objects if o.angelo_decal.is_decal]:   # Its decals deleted: the record keeps
        bpy.data.objects.remove(obj, do_unlink=True)                          # the scene all the same.
    with bpy.context.temp_override(scene=other, view_layer=other.view_layers[0]):
        unbake = _refused(lambda: decal_bake.unbake(host))
    check("unbake_from_another_scene_refuses_even_with_its_decals_gone", unbake is not None
          and decal_bake.UNBAKED in host, refused=unbake)
    bpy.data.scenes.remove(other)


def retirement_touches_only_unused_outputs():
    fresh()
    host, _ = uv_plane("Bollard")
    place(host, decal="vent", size=[0.4, 0.2])
    decal_bake.bake(bpy.context, host, 512)
    baked = host.material_slots[0].material
    images = [node.image for node in baked.node_tree.nodes if node.type == 'TEX_IMAGE']
    theirs = bpy.data.materials.new("Their material")   # The person reuses a baked image in a material of theirs.
    theirs.use_nodes = True
    theirs.node_tree.nodes.new("ShaderNodeTexImage").image = images[0]
    twin = host.copy()   # A duplicate with its own mesh, still showing the baked material.
    twin.data = host.data.copy()
    bpy.context.scene.collection.objects.link(twin)
    decal_bake.unbake(host)
    check("retirement_keeps_outputs_a_duplicate_or_the_person_still_uses", baked.name in bpy.data.materials
          and all(image.name in bpy.data.images for image in images)
          and twin.material_slots[0].material == baked, materials=[m.name for m in bpy.data.materials])


def animated_and_legacy_layouts():
    fresh()
    host, _ = uv_plane("Cleat")
    place(host, decal="vent", size=[0.4, 0.2])
    decal_bake.bake(bpy.context, host, 512)
    baked = host.material_slots[0].material
    strength = next(n for n in baked.node_tree.nodes if n.bl_idname == "ShaderNodeNormalMap").inputs["Strength"]
    strength.keyframe_insert("default_value", frame=1)   # The person animates the baked material.
    decal_bake.unbake(host)
    check("unbake_keeps_an_animated_baked_material", baked.name in bpy.data.materials)

    fresh()
    legacy, own = uv_plane("Cleat Two")
    place(legacy, decal="vent", size=[0.4, 0.2])
    decal_bake.bake(bpy.context, legacy, 512)
    legacy[decal_bake.UNBAKED] = [own.name]   # A name-only record, then a slot added while baked.
    legacy.data.materials.append(bpy.data.materials.new("Their new slot"))
    slots = [slot.material for slot in legacy.material_slots]
    refused = _refused(lambda: decal_bake.unbake(legacy))
    check("legacy_unbake_refuses_an_added_slot", refused is not None
          and [slot.material for slot in legacy.material_slots] == slots, refused=refused)
