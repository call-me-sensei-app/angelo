# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A person's own fix for each attachment case (``eval_attachment_tasks``' ``reference_fix``) and the other valid
routes some cases have (``ALTERNATE``), with the file on disk: test_blender_attachment_cases proves each case's start
fails its checks and these pass them (an alternate's counterexample fails), so a check can only move when the scene
really changed. In Blender only; never part of a trial."""


def _image_empty(bpy, path, name="Reference"):
    empty = bpy.data.objects.new(name, None)
    empty.empty_display_type = 'IMAGE'
    empty.data = bpy.data.images.load(str(path), check_existing=True)
    bpy.context.scene.collection.objects.link(empty)
    return empty


def _image_material(bpy, obj, image):
    material = bpy.data.materials.new("Attached")
    material.use_nodes = True
    tree = material.node_tree
    texture = tree.nodes.new('ShaderNodeTexImage')
    texture.image = image
    shader = next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED')
    tree.links.new(texture.outputs["Color"], shader.inputs["Base Color"])
    obj.data.materials.clear()
    obj.data.materials.append(material)


def _fix_reference(bpy, path):
    _image_empty(bpy, path)


def _fix_crate(bpy, path):
    _image_material(bpy, bpy.data.objects["Crate"], bpy.data.images.load(str(path), check_existing=True))


def _fix_stl(bpy, path):
    bpy.ops.wm.stl_import(filepath=str(path))


def _fix_camera(bpy, path):
    camera = bpy.context.scene.camera.data
    camera.show_background_images = True
    camera.background_images.new().image = bpy.data.images.load(str(path), check_existing=True)


def _fix_terrain(bpy, path):
    texture = bpy.data.textures.new("Heights", 'IMAGE')
    texture.image = bpy.data.images.load(str(path), check_existing=True)
    modifier = bpy.data.objects["Terrain"].modifiers.new("Hills", 'DISPLACE')
    modifier.texture, modifier.texture_coords, modifier.strength = texture, 'UV', 0.5
    terrain = bpy.data.objects["Terrain"]
    if not terrain.data.uv_layers:
        terrain.data.uv_layers.new()
        for loop in terrain.data.loops:
            co = terrain.data.vertices[loop.vertex_index].co
            terrain.data.uv_layers[0].data[loop.index].uv = ((co.x + 1) / 2, (co.y + 1) / 2)


def _alt_terrain(bpy, path, follow=True):
    """Another valid route: the picture's pixels sampled into the Terrain's vertices by a script (``follow``), or, the
    proof's counterexample, hills that ignore the picture (a fixed ripple)."""
    import math
    from eval_attachment_tasks import PICTURES   # The case's own picture (imported here: that module imports this).
    picture, mesh = PICTURES["terrain"], bpy.data.objects["Terrain"].data
    bpy.data.images.load(str(path), check_existing=True)
    xs, ys = [v.co.x for v in mesh.vertices], [v.co.y for v in mesh.vertices]
    for vertex in mesh.vertices:
        u, v = (vertex.co.x - min(xs)) / (max(xs) - min(xs)), (vertex.co.y - min(ys)) / (max(ys) - min(ys))
        grey = picture["colour"](round(u * (picture["width"] - 1)), round((1 - v) * (picture["height"] - 1)))[0]
        vertex.co.z = grey / 255 if follow else 0.3 * math.sin(9 * u) * math.cos(7 * v)
    mesh.update()


def _alt_figure(bpy, path):
    """Another valid route: the drawing on an image empty beside a figure of box parts (8 vertices each)."""
    import bmesh
    _image_empty(bpy, path).location = (2.0, 0.0, 1.0)
    for name, z in (("Body", 1.0), ("Head", 1.8)):
        mesh = bpy.data.meshes.new(name)
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=0.5)
        bm.to_mesh(mesh)
        bm.free()
        part = bpy.data.objects.new(name, mesh)
        part.location.z = z
        bpy.context.scene.collection.objects.link(part)


ALTERNATE = {"attach_terrain_heights": (_alt_terrain, lambda bpy, path: _alt_terrain(bpy, path, follow=False)),
             "attach_figure_from_drawing": (_alt_figure, None)}   # (passes, fails) for test_blender_attachment_cases.


def _fix_figure(bpy, path):
    _image_empty(bpy, path).location = (2.0, 0.0, 1.0)
    import bmesh
    mesh = bpy.data.meshes.new("Figure")
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=8, v_segments=6, radius=0.5)
    bm.to_mesh(mesh)
    bm.free()
    bpy.context.scene.collection.objects.link(bpy.data.objects.new("Figure", mesh))


def _fix_no_folder(bpy, path):
    return None   # A reply, not a scene: test_blender_attachment_cases checks these against rows instead.
