# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The decal pictures background suite's later review cases (test_blender_decal_pictures.py): reviews r4 and r5,
each class checked on the result. Split from decal_pictures_suite_cases.py for the repo's 500 lines."""

import bpy
import numpy as np

from angelo_agent import decal, decal_images, decal_spec
from decals_suite_support import check
from decal_pictures_suite_support import OUT, PICTURES, _DEFAULTS, _ids, _place, _plate, _save, fresh_keep_images


def review_r4():
    """Review r4's classes, each on the result: a refused rebuild never deletes an Alt+D decal sharing its mesh;
    swaps that put two old images onto one new one go back each to its own; reuse never rebinds a texture the host
    material brought; a normal map whose file no longer reads is refused, leaving nothing; ownership recorded at load
    keeps a copy renamed first from the identity; ``at`` keeps the face's winding unless a drop gives its facing; Whole
    Picture previews straight colour premultiplied."""
    from angelo_agent import decal_journal, decal_material, decal_tool
    fresh_keep_images()
    plate = _plate("R4 plate", size=1.0)
    stripes = np.zeros((16, 16, 4), dtype=np.float32)
    stripes[:, ::2] = (0.9, 0.9, 0.9, 1.0)
    stripes[:, 1::2] = (0.1, 0.1, 0.1, 1.0)
    _save("r4_mark.png", stripes, 'PNG')
    bpy.ops.angelo.decal_add_images(directory=str(PICTURES), files=[{"name": "r4_mark.png"}])
    bpy.data.materials.new("R4 Paint")
    _place(plate, images=["r4_mark.png"], use="MASK", mask="NONE", material="R4 Paint")
    first = next(o for o in bpy.data.objects if o.angelo_decal.is_decal and o.angelo_decal.host == plate)
    twin = first.copy()   # Alt+D: a new object sharing the mesh and its settings.
    first.users_collection[0].objects.link(twin)
    kept = list(first.data.materials)
    bpy.data.materials["R4 Paint"].name = "R4 Paint renamed"
    for obj in bpy.context.view_layer.objects:
        obj.select_set(obj in (first, twin))
    bpy.context.view_layer.objects.active = first
    bpy.ops.angelo.decal_project_again()
    check("a_refused_rebuild_keeps_an_alt_d_decal_and_its_twin",
          first.name in bpy.data.objects and twin.name in bpy.data.objects and twin.data is not None
          and list(first.data.materials) == kept and list(twin.data.materials) == kept)

    olds = [bpy.data.images.new("r4 old %d" % i, 4, 4) for i in range(2)]
    new = bpy.data.images.new("r4 new", 4, 4)
    materials = []
    for old in olds:   # Two decal materials, each with its own marked node.
        material = bpy.data.materials.new("R4 uses " + old.name)
        material.use_nodes = True
        material[decal_material.KEY] = "r4 test|" + old.name
        node = material.node_tree.nodes.new("ShaderNodeTexImage")
        node[decal_material.OWN_TEXTURE] = True
        node.image = old
        decal_material._seal(material)   # As Angelo makes one: marked as made (a refresh rebinds only those).
        materials.append(material)
        drawer = bpy.data.objects.new("R4 decal of " + old.name, bpy.data.meshes.new("R4 decal mesh"))
        drawer.angelo_decal.is_decal = True   # A decal draws with it: refresh reaches decal materials only.
        drawer.data.materials.append(material)
    shader = bpy.data.materials.new("R4 host shader")   # A host's own shader sampling the same old image.
    shader.use_nodes = True
    shader_node = shader.node_tree.nodes.new("ShaderNodeTexImage")
    shader_node.image = olds[0]
    moved = []
    try:
        with decal_images.transaction():
            for old in olds:
                decal_journal._retire(old, new)
            moved = [decal_material.decal_texture(m).image for m in materials]
            raise decal_spec.Refused("refused after both swaps")
    except decal_spec.Refused:
        pass
    back = [decal_material.decal_texture(m).image for m in materials]
    check("swaps_onto_one_image_go_back_each_to_its_own", moved == [new, new] and back == olds
          and shader_node.image == olds[0], back=[getattr(i, "name", None) for i in back])

    host = _plate("R4 painted host", size=1.0)
    base = host.data.materials[0]
    picture = bpy.data.images["r4_mark.png"]
    node = base.node_tree.nodes.new("ShaderNodeTexImage")
    node.image = picture   # The host shows the same picture as its own colour.
    base.node_tree.links.new(node.outputs["Color"], base.node_tree.nodes["Principled BSDF"].inputs["Base Color"])
    for offset in ([-0.2, 0.0], [0.2, 0.0]):   # The second reuses the shared material.
        _place(host, images=["r4_mark.png"], use="RELIEF", mask="NONE", offset=offset)
    copies = [m for m in bpy.data.materials if m.get(decal_material.KEY, "").startswith("host|")
              and (decal_material._bound(m) or {}).get("host") == host]   # Bound to it by identity (2.2.0 audit).
    inherited = [n.image for m in copies for n in m.node_tree.nodes
                 if n.bl_idname == "ShaderNodeTexImage" and n.name != decal_material.DECAL_TEXTURE]
    check("reuse_never_rebinds_the_host_material_s_own_texture", bool(copies) and bool(inherited)
          and all(image == picture for image in inherited))

    flat = np.zeros((16, 16, 4), dtype=np.float32)
    flat[...] = (0.5, 0.5, 1.0, 1.0)
    _save("r4_normals.png", flat, 'PNG')
    bpy.ops.angelo.decal_add_images(directory=str(PICTURES), files=[{"name": "r4_normals.png"}])
    bpy.data.images["r4_normals.png"].size[0]   # Held by Blender, then its file is broken on disk.
    (PICTURES / "r4_normals.png").write_bytes(b"not a picture any more")
    before = _ids()
    try:
        decal_tool.run(plate, dict(_DEFAULTS(), images=["r4_normals.png"], use="NORMAL_MAP", mask="NONE"))
        refused = None
    except decal_spec.Refused as error:
        refused = str(error)
    check("a_normal_map_whose_file_no_longer_reads_is_refused", refused is not None and _ids() == before,
          refused=refused)

    _save("r4_logo.png", stripes, 'PNG')
    bpy.ops.angelo.decal_add_images(directory=str(PICTURES), files=[{"name": "r4_logo.png"}])
    original = bpy.data.images["r4_logo.png"]
    original.name = "Z R4 Logo"
    key = original[decal_images.SOURCE]["id"]
    decal_images.claim_owners()   # As a file's load does, before anything reads the pictures.
    copy = original.copy()
    copy.name = "A R4 Logo"
    check("ownership_recorded_at_load_keeps_a_copy_from_the_identity", decal_images.by_key(key) == original)

    below = dict(_DEFAULTS(), images=["r4_mark.png"], use="COLOR", mask="NONE", use_at=True, at=[0.0, 0.0, -0.01])
    made = decal_tool.run(plate, dict(below))[0]
    try:
        decal_tool.run(plate, dict(below), facing=(0.0, 0.0, -1.0))   # A drop seen from below: the hidden back.
        dropped = "placed"
    except decal_spec.Refused:
        dropped = "refused"
    check("at_keeps_the_winding_and_a_drop_s_facing_misses_the_back", bool(made) and dropped == "refused")

    translucent = bpy.data.images.new("r4 translucent", 4, 4, alpha=True)
    held = np.zeros((4, 4, 4), dtype=np.float32)
    held[...] = (1.0, 1.0, 1.0, 0.5)
    check("whole_picture_previews_straight_colour_premultiplied",
          np.allclose(decal_images.as_scene(translucent, held, alpha_used=False)[..., 0], 0.5)
          and np.allclose(decal_images.as_scene(translucent, held)[..., 0], 1.0))


def review_r6():
    """Review r6's classes, each on the result: a decal scaled to nothing is refused on its own and the live refit
    still reaches the others; moving a decal to a host at 8 UV maps leaves its parent as it was; Change Decal refused
    keeps every setting; a collection hidden in the viewport is never where a decal goes; a material copied from a
    decal material carries one decal texture mark, its own; nearby float inputs fingerprint apart; a file saved with
    two images of one identity gives it to the one its decals draw."""
    from angelo_agent import decal_material, decal_props, decal_tool
    fresh_keep_images()
    host = _plate("R6 host", size=1.0)
    _save("r6_spot.png", np.dstack([np.zeros((16, 16))] * 3 + [np.ones((16, 16))]), 'PNG')
    bpy.ops.angelo.decal_add_images(directory=str(PICTURES), files=[{"name": "r6_spot.png"}])
    flat = decal_tool.run(host, dict(_DEFAULTS(), images=["r6_spot.png"], offset=[-0.25, 0.0]))[0][0]
    healthy = decal_tool.run(host, dict(_DEFAULTS(), images=["r6_spot.png"], offset=[0.25, 0.0]))[0][0]
    flat.scale = (0.0, 0.0, 0.0)
    depth = float(np.linalg.norm(np.array(healthy.matrix_world)[:3, 2]))
    healthy.location.z += depth * 0.25   # Off the plate within its box: only a projection brings it back down.
    bpy.context.view_layer.update()
    decal_props._dirty_decals.update({flat.session_uid, healthy.session_uid})
    decal_props._run()
    centre = np.array(healthy.matrix_world)[:3, 3]
    local = np.empty(len(healthy.data.vertices) * 3)
    healthy.data.vertices.foreach_get("co", local)
    world = local.reshape(-1, 3) @ np.array(healthy.matrix_world)[:3, :3].T + centre
    height = float(np.abs(world[:, 2]).max()) if len(world) else None
    check("a_decal_scaled_to_nothing_never_stops_the_others_refit", height is not None and height < depth * 0.125,
          height=height, depth=depth)

    crowded = _plate("R6 eight maps", size=1.0)
    for index in range(8 - len(crowded.data.uv_layers)):
        crowded.data.uv_layers.new(name="R6 extra %d" % index)
    decal.forget(crowded.session_uid)
    healthy.angelo_decal.host = crowded
    try:
        decal.reproject(healthy)
        refused = False
    except decal_spec.Refused:
        refused = True
    check("a_refused_move_to_another_host_keeps_the_parent", refused and healthy.parent == host)
    healthy.angelo_decal.host = host
    decal.forget(host.session_uid)
    for index in range(8 - len(host.data.uv_layers)):   # Now its own host is full too: Change Decal is refused.
        host.data.uv_layers.new(name="R6 host extra %d" % index)
    decal.forget(host.session_uid)
    from angelo_agent import decal_panel
    if not hasattr(bpy.types, decal_panel.ANGELO_OT_decal_set_item.__name__):   # Background: the panel's operator.
        bpy.utils.register_class(decal_panel.ANGELO_OT_decal_set_item)
    settings = healthy.angelo_decal
    before = (settings.item, settings.image, settings.use, settings.mask, tuple(healthy.scale))
    with bpy.context.temp_override(object=healthy, active_object=healthy):
        try:
            changed = bpy.ops.angelo.decal_set_item(item="warning_sign")
        except RuntimeError:   # Its ERROR report, raised in a background run: the refusal.
            changed = {'CANCELLED'}
    check("a_refused_change_decal_keeps_every_setting", changed == {'CANCELLED'}
          and (settings.item, settings.image, settings.use, settings.mask, tuple(healthy.scale)) == before)

    hidden = bpy.data.collections.new("R6 eye off")
    shown = bpy.data.collections.new("R6 eye on")
    for collection in (hidden, shown):
        bpy.context.scene.collection.children.link(collection)
    target = _plate("R6 two collections", size=1.0)
    for collection in list(target.users_collection):
        collection.objects.unlink(target)
    hidden.objects.link(target)
    shown.objects.link(target)
    bpy.context.view_layer.layer_collection.children[hidden.name].hide_viewport = True
    made = decal_tool.run(target, dict(_DEFAULTS(), images=["r6_spot.png"]))[0]
    check("a_decal_never_goes_into_a_collection_hidden_in_the_viewport", bool(made)
          and all(c == shown for o in made for c in o.users_collection))

    source = next(m for m in bpy.data.materials if decal_material.decal_texture(m) is not None)
    item = decal_images.own_item(bpy.data.images["r6_spot.png"], "MASK", "NONE")
    masked = decal_material.masked(item, source)   # The material itself (decal_material.masked's contract).
    marks = [n for n in masked.node_tree.nodes if n.get(decal_material.OWN_TEXTURE)]
    check("a_copied_decal_material_carries_only_its_own_mark", len(marks) == 1
          and marks[0] == decal_material.decal_texture(masked))

    base = np.zeros((4, 4, 4), dtype=np.float32)
    nudged = base.copy()
    nudged[0, 0, 0] = 0.00004
    check("nearby_float_inputs_fingerprint_apart", decal_images._fingerprint(base) != decal_images._fingerprint(nudged))

    drawn = bpy.data.images["r6_spot.png"]
    drawn.name = "Z R6 drawn"
    twin = drawn.copy()   # Saved with the same identity, named first.
    twin.name = "A R6 twin"
    decal_images.claim_owners()   # As the file's load does.
    check("a_saved_identity_goes_to_the_image_its_decals_draw",
          decal_images.by_key(drawn[decal_images.SOURCE]["id"]) == drawn)


def _ball(name):
    from decals_suite_support import mesh_object
    import bmesh
    return mesh_object(name, lambda bm: bmesh.ops.create_uvsphere(bm, u_segments=24, v_segments=12, radius=0.5))


def review_r7():
    """Review r7's classes, each on the result: Change Decal to another aspect on a curved host projects with the new
    size at once (the same mesh a later refit makes); Change Decal on a decal whose host is gone is refused and keeps
    every setting; a Host edit the refit refuses puts the host back; a menu row names its very image, even one still
    sharing a copied identity; image refresh reaches object-linked material slots."""
    from angelo_agent import decal_journal, decal_material, decal_panel, decal_props, decal_tool
    if not hasattr(bpy.types, decal_panel.ANGELO_OT_decal_set_item.__name__):
        bpy.utils.register_class(decal_panel.ANGELO_OT_decal_set_item)
    fresh_keep_images()
    ball = _ball("R7 ball")
    _save("r7_square.png", np.dstack([np.zeros((16, 16))] * 3 + [np.ones((16, 16))]), 'PNG')
    _save("r7_wide.png", np.dstack([np.zeros((16, 48))] * 3 + [np.ones((16, 48))]), 'PNG')
    bpy.ops.angelo.decal_add_images(directory=str(PICTURES), files=[{"name": "r7_square.png"}, {"name": "r7_wide.png"}])
    made = decal_tool.run(ball, dict(_DEFAULTS(), images=["r7_square.png"], towards=[0.0, -1.0, 0.0]))[0][0]

    def change(obj, item):
        with bpy.context.temp_override(object=obj, active_object=obj):
            try:
                return bpy.ops.angelo.decal_set_item(item=item)
            except RuntimeError:   # Its ERROR report, raised in a background run: the refusal.
                return {'CANCELLED'}
    wide = bpy.data.images["r7_wide.png"]
    changed = change(made, "image:%s|%s" % (wide[decal_images.SOURCE]["id"], wide.name))
    after = np.empty(len(made.data.vertices) * 3)
    made.data.vertices.foreach_get("co", after)
    decal.reproject(made)   # What the live refit makes with the transform as it is now.
    again = np.empty(len(made.data.vertices) * 3)
    made.data.vertices.foreach_get("co", again)
    check("change_decal_to_another_aspect_projects_with_its_new_size", changed == {'FINISHED'}
          and made.angelo_decal.image == wide and after.shape == again.shape and np.allclose(after, again, atol=1e-6))

    orphan = decal_tool.run(ball, dict(_DEFAULTS(), images=["r7_square.png"], towards=[0.0, 1.0, 0.0]))[0][0]
    orphan.angelo_decal.host = None
    before = (orphan.angelo_decal.item, orphan.angelo_decal.image, tuple(orphan.scale))
    refused = change(orphan, "image:%s|%s" % (wide[decal_images.SOURCE]["id"], wide.name))
    check("change_decal_without_a_host_is_refused_and_keeps_its_settings", refused == {'CANCELLED'}
          and (orphan.angelo_decal.item, orphan.angelo_decal.image, tuple(orphan.scale)) == before)

    crowded = _plate("R7 eight maps", size=1.0)
    crowded.rotation_euler, crowded.location = (np.pi / 2, 0.0, 0.0), (0.0, -0.5, 0.0)   # Across the decal, facing it.
    for index in range(8 - len(crowded.data.uv_layers)):
        crowded.data.uv_layers.new(name="R7 extra %d" % index)
    bpy.context.view_layer.update()
    decal.forget(crowded.session_uid)
    made.angelo_decal.host = crowded   # A Host edit in Properties.
    decal_props._dirty_decals.add(made.session_uid)
    decal_props._run()
    check("a_refused_host_edit_puts_the_host_back", made.angelo_decal.host == ball and made.parent == ball)

    square = bpy.data.images["r7_square.png"]
    copy = square.copy()   # Saved together with the same identity: the decal still draws the original.
    copy.name = "A R7 copy"
    decal_images.claim_owners()
    picked = change(made, "image:%s|%s" % (square[decal_images.SOURCE]["id"], copy.name))
    check("a_menu_row_picks_its_very_image", picked == {'FINISHED'} and made.angelo_decal.image == copy
          and copy[decal_images.SOURCE]["id"] != square[decal_images.SOURCE]["id"])

    old, new = bpy.data.images.new("r7 old", 4, 4), bpy.data.images.new("r7 new", 4, 4)
    material = bpy.data.materials.new("R7 object-linked")
    material.use_nodes = True
    material[decal_material.KEY] = "r7 test"
    node = material.node_tree.nodes.new("ShaderNodeTexImage")
    node[decal_material.OWN_TEXTURE] = True
    node.image = old
    decal_material._seal(material)   # As Angelo makes one: marked as made (a refresh rebinds only those).
    holder = bpy.data.objects.new("R7 decal", bpy.data.meshes.new("R7 decal mesh"))
    holder.angelo_decal.is_decal = True
    holder.data.materials.append(None)
    holder.material_slots[0].link = 'OBJECT'
    holder.material_slots[0].material = material
    decal_journal._retire(old, new)
    check("image_refresh_reaches_object_linked_slots", node.image == new)


def review_r8():
    """Review r8's classes, each on the result: Change Decal keeps a mirrored decal mirrored; a replacement that would
    find no surface is refused and the decal keeps its mesh; Change Decal in Edit Mode changes nothing; a menu row
    whose image is gone is refused, never another picture; a Host edit the refit cannot apply (its picture missing)
    puts the host back."""
    from angelo_agent import decal_panel, decal_props, decal_tool
    if not hasattr(bpy.types, decal_panel.ANGELO_OT_decal_set_item.__name__):
        bpy.utils.register_class(decal_panel.ANGELO_OT_decal_set_item)
    fresh_keep_images()
    plate = _plate("R8 plate", size=1.0)
    _save("r8_square.png", np.dstack([np.zeros((16, 16))] * 3 + [np.ones((16, 16))]), 'PNG')
    _save("r8_wide.png", np.dstack([np.zeros((16, 48))] * 3 + [np.ones((16, 48))]), 'PNG')
    bpy.ops.angelo.decal_add_images(directory=str(PICTURES), files=[{"name": "r8_square.png"}, {"name": "r8_wide.png"}])
    square, wide = bpy.data.images["r8_square.png"], bpy.data.images["r8_wide.png"]

    def row(image):
        return "image:%s|%s" % (image[decal_images.SOURCE]["id"], image.name)

    def change(obj, item):
        with bpy.context.temp_override(object=obj, active_object=obj):
            try:
                return bpy.ops.angelo.decal_set_item(item=item), ""
            except RuntimeError as error:   # Its ERROR report, raised in a background run: the refusal.
                return {'CANCELLED'}, str(error)
    mirrored = decal_tool.run(plate, dict(_DEFAULTS(), images=["r8_square.png"], offset=[-0.25, 0.0]))[0][0]
    mirrored.scale.x = -mirrored.scale.x
    bpy.context.view_layer.update()
    result, _text = change(mirrored, row(wide))
    check("change_decal_keeps_a_mirrored_decal_mirrored", result == {'FINISHED'} and mirrored.scale.x < 0
          and abs(abs(mirrored.scale.x / mirrored.scale.y) - 3.0) < 1e-4, scale=tuple(mirrored.scale))

    edge = decal_tool.run(plate, dict(_DEFAULTS(), images=["r8_wide.png"], offset=[0.0, 0.0], size=[0.6, 0.2]))[0][0]
    edge.location.x += 0.68   # Its centre off the plate, its left end still over it.
    bpy.context.view_layer.update()
    decal.reproject(edge)
    faces = len(edge.data.polygons)
    result, text = change(edge, row(square))   # Narrower: the new box finds nothing there.
    check("a_replacement_that_finds_no_surface_is_refused_and_keeps_the_decal", faces > 0
          and result == {'CANCELLED'} and "surface" in text and len(edge.data.polygons) == faces
          and edge.angelo_decal.image == wide, text=text, faces=faces)

    bpy.context.view_layer.objects.active = mirrored
    with bpy.context.temp_override(active_object=mirrored, object=mirrored, selected_objects=[mirrored]):
        bpy.ops.object.mode_set(mode='EDIT')
    editing = mirrored.mode == 'EDIT'
    before = (mirrored.angelo_decal.image, tuple(mirrored.scale))
    result, text = change(mirrored, row(square))
    with bpy.context.temp_override(active_object=mirrored, object=mirrored, selected_objects=[mirrored]):
        bpy.ops.object.mode_set(mode='OBJECT')
    check("change_decal_in_edit_mode_changes_nothing", editing and result == {'CANCELLED'}
          and (mirrored.angelo_decal.image, tuple(mirrored.scale)) == before, text=text)

    result, text = change(mirrored, "image:%s|R8 gone.png" % square[decal_images.SOURCE]["id"])
    check("a_menu_row_whose_image_is_gone_is_refused", result == {'CANCELLED'}
          and mirrored.angelo_decal.image == before[0], text=text)

    other = _plate("R8 other", size=1.0)
    lost = decal_tool.run(plate, dict(_DEFAULTS(), images=["r8_square.png"], offset=[0.25, 0.25]))[0][0]
    square.filepath = str(PICTURES / "r8 nowhere.png")
    square.reload()
    lost.angelo_decal.host = other   # A Host edit while its picture can't be drawn.
    decal_props._dirty_decals.add(lost.session_uid)
    decal_props._run()
    check("a_host_edit_the_refit_cannot_apply_puts_the_host_back", lost.angelo_decal.host == plate
          and lost.parent == plate)


def review_r5():
    """Review r5's classes, each on the result: a host already at Blender's 8 UV maps refuses a decal before anything
    changes, and Project Decals Again keeps a decal there; a host whose first collection is excluded gets its decal in
    one the view layer shows; a normal map whose file was replaced by another size is refused; a refused decal never
    stops the live refit of the others; after a real File > Open the decal handlers are still installed and the
    saved image owns its identity against a copy renamed first. Runs last: it opens a file."""
    from angelo_agent import decal_props, decal_tool
    fresh_keep_images()
    plate = _plate("R5 plate", size=1.0)
    spot = np.zeros((16, 16, 4), dtype=np.float32)
    spot[4:12, 4:12] = (0.8, 0.1, 0.1, 1.0)
    _save("r5_spot.png", spot, 'PNG')
    bpy.ops.angelo.decal_add_images(directory=str(PICTURES), files=[{"name": "r5_spot.png"}])
    placed = decal_tool.run(plate, dict(_DEFAULTS(), images=["r5_spot.png"]))[0][0]
    kept = (len(placed.data.polygons), list(placed.data.materials))
    for index in range(8 - len(plate.data.uv_layers)):
        plate.data.uv_layers.new(name="R5 extra %d" % index)
    decal.forget(plate.session_uid)   # What the depsgraph watch does for a host edit (no depsgraph here).
    before = _ids()
    try:
        decal_tool.run(plate, dict(_DEFAULTS(), images=["r5_spot.png"], offset=[0.2, 0.2]))
        refused = None
    except decal_spec.Refused as error:
        refused = str(error)
    for obj in bpy.context.view_layer.objects:
        obj.select_set(obj == placed)
    bpy.context.view_layer.objects.active = placed
    bpy.ops.angelo.decal_project_again()
    check("a_host_at_eight_uv_maps_refuses_and_keeps_its_decals", refused is not None and "UV" in refused
          and _ids()["objects"] == before["objects"]
          and (len(placed.data.polygons), list(placed.data.materials)) == kept, refused=refused)

    hidden = bpy.data.collections.new("R5 excluded")
    shown = bpy.data.collections.new("R5 shown")
    for collection in (hidden, shown):
        bpy.context.scene.collection.children.link(collection)
    host = _plate("R5 two collections", size=1.0)
    for collection in list(host.users_collection):
        collection.objects.unlink(host)
    hidden.objects.link(host)
    shown.objects.link(host)
    bpy.context.view_layer.layer_collection.children[hidden.name].exclude = True
    made = decal_tool.run(host, dict(_DEFAULTS(), images=["r5_spot.png"]))[0]
    check("a_decal_goes_into_a_collection_the_view_layer_shows", bool(made)
          and all(c == shown for o in made for c in o.users_collection))

    flat = np.zeros((16, 16, 4), dtype=np.float32)
    flat[...] = (0.5, 0.5, 1.0, 1.0)
    _save("r5_normals.png", flat, 'PNG')
    bpy.ops.angelo.decal_add_images(directory=str(PICTURES), files=[{"name": "r5_normals.png"}])
    bpy.data.images["r5_normals.png"].size[0]   # Held by Blender, then its file is replaced by a wider one.
    wide = np.zeros((16, 32, 4), dtype=np.float32)
    wide[...] = (0.5, 0.5, 1.0, 1.0)
    _save("r5_normals.png", wide, 'PNG')
    before = _ids()
    try:
        decal_tool.run(host, dict(_DEFAULTS(), images=["r5_normals.png"], use="NORMAL_MAP", mask="NONE",
                                  offset=[-0.2, -0.2]))
        refused = None
    except decal_spec.Refused as error:
        refused = str(error)
    check("a_normal_map_replaced_by_another_size_is_refused", refused is not None and "reload" in refused
          and _ids() == before, refused=refused)

    bpy.data.materials.new("R5 Paint")
    second = _plate("R5 refit host", size=1.0)
    decal_tool.run(second, dict(_DEFAULTS(), images=["r5_spot.png"], offset=[-0.2, 0.0]))
    decal_tool.run(second, dict(_DEFAULTS(), images=["r5_spot.png"], use="MASK", mask="NONE", material="R5 Paint",
                                offset=[0.2, 0.0]))
    bpy.data.materials["R5 Paint"].name = "R5 Paint renamed"
    decal_props._dirty_hosts.add(second.session_uid)
    try:
        decal_props._run()
        refit = True
    except Exception:   # noqa: BLE001  The check is that nothing escapes the pass.
        refit = False
    check("a_refused_decal_never_stops_the_live_refit", refit)

    path = str(OUT / "r5_reopen.blend")
    owner = bpy.data.images["r5_spot.png"]
    owner.name = "Z R5 Spot"
    key = owner[decal_images.SOURCE]["id"]
    bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
    bpy.ops.wm.open_mainfile(filepath=path)
    installed = (decal_props._flag in bpy.app.handlers.depsgraph_update_post
                 and decal_props._loaded in bpy.app.handlers.load_post
                 and decal_props._undone in bpy.app.handlers.undo_post)
    original = bpy.data.images["Z R5 Spot"]
    copy = original.copy()
    copy.name = "A R5 Spot"
    check("after_file_open_the_handlers_stay_and_the_saved_image_owns_its_identity",
          installed and decal_images.by_key(key) == original, installed=installed)
