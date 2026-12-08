# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Capture the mesh data and object bindings the native bevel commit can replace."""

from contextlib import contextmanager
from hashlib import blake2b


def identity(data):
    return int(data.session_uid) if data is not None else None   # Never the address: a later block can have it.


@contextmanager
def mesh_backup(mesh):
    import bmesh

    backup = bmesh.new()
    try:
        backup.from_mesh(mesh)
        yield backup
    finally:
        backup.free()


def mesh_revision(mesh):
    """Ordered topology, authored attributes and BMesh data that lives outside RNA attributes."""
    import bmesh
    import numpy as np

    digest = blake2b(digest_size=16)

    def record(value):
        digest.update(repr(value).encode())
        digest.update(b'\0')

    def read(collection, field, width, dtype):
        buffer = np.empty(len(collection) * width, dtype=dtype)
        if len(buffer):
            collection.foreach_get(field, buffer)
            digest.update(buffer)

    for collection, field, width, dtype in (
        (mesh.vertices, "co", 3, np.float32),
        (mesh.edges, "vertices", 2, np.int32),
        (mesh.loops, "vertex_index", 1, np.int32),
        (mesh.loops, "edge_index", 1, np.int32),
        (mesh.polygons, "loop_total", 1, np.int32),
    ):
        record(len(collection))
        read(collection, field, width, dtype)

    for attr in mesh.attributes:
        data = attr.data
        record((attr.name, attr.domain, attr.data_type, len(data)))
        if not len(data):
            continue
        if attr.data_type == 'STRING':
            for item in data:
                record(item.value)
            continue
        properties = data[0].bl_rna.properties
        field = ("color_srgb" if attr.data_type == 'BYTE_COLOR' else
                 next(name for name in ("vector", "color", "value") if name in properties))
        prop = properties[field]
        dtype = {'FLOAT': np.float32, 'INT': np.int32, 'BOOLEAN': np.bool_}[prop.type]
        read(data, field, prop.array_length or 1, dtype)

    record(tuple(identity(material) for material in mesh.materials))
    record(tuple((uv.name, uv.active, uv.active_render, uv.active_clone) for uv in mesh.uv_layers))
    record((mesh.attributes.active_index, mesh.color_attributes.active_color_name,
            mesh.color_attributes.default_color_name))
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        for domain in (bm.verts, bm.edges, bm.faces):
            domain.index_update()
        record((bm.uv_select_sync_valid, bm.faces.active.index if bm.faces.active is not None else None))
        record(tuple((type(elem).__name__, elem.index) for elem in bm.select_history))
        layer = bm.verts.layers.deform.active
        if layer is not None:
            for vert in bm.verts:
                record(tuple(vert[layer].items()))
    finally:
        bm.free()
    return digest.digest()


class BindingState:
    """Binding values and IDs, including vertex parents attached to any user of the mesh."""

    def __init__(self, mesh):
        import bpy

        self.hooks, self.parents, self.slots = {}, {}, {}
        for user in bpy.data.objects:
            if user.data == mesh:
                key = identity(user)
                self.slots[key] = tuple((slot.link, identity(slot.material)) for slot in user.material_slots)
                # By Modifier.session_uid: persistent_uid comes from the name and a same-named Hook made in its place
                # gets it again (Codex r3), so a rollback would write the old indices into the replacement.
                hooks = {mod.session_uid: (tuple(mod.vertex_indices), tuple(mod.center),
                                              identity(mod.object), mod.subtarget, mod.vertex_group)
                         for mod in user.modifiers if mod.type == 'HOOK'}
                if hooks:
                    self.hooks[key] = hooks
            parent = user.parent
            if parent is not None and parent.data == mesh and user.parent_type in {'VERTEX', 'VERTEX_3'}:
                self.parents[identity(user)] = (identity(parent), user.parent_type, tuple(user.parent_vertices))

    def revision(self):
        return self.hooks, self.parents, self.slots

    def matches(self, mesh, revision):
        return mesh_revision(mesh) == revision and BindingState(mesh).revision() == self.revision()

    def restore(self, mesh):
        import bpy

        for user in bpy.data.objects:
            key = identity(user)
            if user.data == mesh and (hooks := self.hooks.get(key)):
                for mod in user.modifiers:
                    state = hooks.get(mod.session_uid)
                    if state is not None and tuple(mod.vertex_indices) != state[0]:
                        mod.vertex_indices_set(state[0])
                        user.update_tag(refresh={'DATA'})
            if binding := self.parents.get(key):
                parent, parent_type, indices = binding
                if (identity(user.parent) == parent and user.parent_type == parent_type and
                        tuple(user.parent_vertices) != indices):
                    user.parent_vertices = indices

    def tag_users(self):
        """Include remapped object-side data when the card returns to Edit Mesh Undo."""
        import bpy

        for user in bpy.data.objects:
            key = identity(user)
            if key in self.hooks or key in self.parents:
                user.update_tag(refresh={'OBJECT'})


def hooks_at_rest(obj, render=True):
    """Whether ``obj``'s active modifiers (viewport, and render when ``render``) are only Hooks that move nothing on
    any geometry, whatever an edit adds (new bevel vertices inherit vertex groups): each Hook's mesh-local transform
    ``object⁻¹ · target · inverse`` is the identity. Its linear part is compared relatively; its translation per
    mesh-local axis within the float32 spacing of the world terms it is composed from, each carried into that axis
    by the object's inverse, so a mesh far from the origin along X keeps a tight bound along Y. A Hook with no
    target or no strength is disabled."""
    active = [mod for mod in obj.modifiers if mod.show_viewport or (render and mod.show_render)]
    if any(mod.type != 'HOOK' for mod in active):
        return False
    spacing = 2.0 ** -23
    own = obj.matrix_world
    # Into each mesh-local axis through the inverse: a thin, unapplied scale on one axis must not loosen the others.
    to_local = own.inverted_safe().to_3x3()
    for mod in active:
        target = mod.object
        if target is None or mod.strength == 0.0:
            continue
        world = target.matrix_world
        # Blender's own rule: the bone only when the target is an armature that has it, else the object itself.
        bone = target.pose.bones.get(mod.subtarget) if mod.subtarget and target.pose is not None else None
        if bone is not None:
            world = world @ bone.matrix
        effect = own.inverted_safe() @ world @ mod.matrix_inverse
        if any(abs(effect[i][j] - (i == j)) > 64 * spacing for i in range(3) for j in range(3)):
            return False
        # The world terms of the translation (the target's, the handle offset it carries, the object's) round at the
        # largest magnitude along each world axis; one unit keeps a floor near the origin.
        carried = world.to_3x3() @ mod.matrix_inverse.translation
        terms = [max(1.0, abs(own[k][3]), abs(world[k][3]), abs(carried[k])) for k in range(3)]
        if any(abs(effect[i][3]) > 4 * spacing * sum(abs(to_local[i][k]) * terms[k] for k in range(3))
               for i in range(3)):
            return False
    return True


# Modifier kinds that never move, add, remove or flip geometry, only shading data. Every other kind can deform (an
# Armature at rest still moves the surface once posed, and geometry added later has none of its weights); Normal Edit
# can reverse faces whose new normals point against their winding.
SHADING_KINDS = {'WEIGHTED_NORMAL'}
# Geometry Nodes that read anything but the modified mesh and constants: other data, time, the camera, cached state.
OUTSIDE_NODES = {'GeometryNodeInputSceneTime', 'GeometryNodeSelfObject', 'GeometryNodeInputActiveCamera',
                 'GeometryNodeSimulationInput', 'GeometryNodeSimulationOutput', 'GeometryNodeBake',
                 'GeometryNodeIsViewport'}
# The only nodes a shading-only group may pass its geometry through: any other geometry node can change what it gets
# (delete faces by area, for one), and the joined detail would meet it after the check.
GEOMETRY_PASS_NODES = {'NodeGroupInput', 'NodeGroupOutput', 'NodeReroute', 'GeometryNodeSetShadeSmooth',
                       'GeometryNodeGroup'}
OUTSIDE_SOCKETS = {'OBJECT', 'COLLECTION', 'IMAGE'}


def _own_mesh_only(tree, seen=None):
    """Whether a node tree's result depends on nothing but its input geometry and constants."""
    seen = set() if seen is None else seen
    if tree is None or tree in seen:
        return tree is not None
    seen.add(tree)
    # An input the modifier sets to another object, collection or image.
    if any(getattr(item, "socket_type", "") in ("NodeSocketObject", "NodeSocketCollection", "NodeSocketImage")
           for item in tree.interface.items_tree):
        return False
    for node in tree.nodes:
        if node.bl_idname in OUTSIDE_NODES or any(socket.type in OUTSIDE_SOCKETS for socket in node.inputs):
            return False
        if node.bl_idname not in GEOMETRY_PASS_NODES and any(
                socket.type == 'GEOMETRY' for socket in (*node.inputs, *node.outputs)):
            return False
        if node.bl_idname == 'GeometryNodeGroup' and not _own_mesh_only(node.node_tree, seen):
            return False
    return True


def _outputs_only_geometry(tree):
    """A modifier's group outputs nothing but its geometry: any other output can be written to the mesh through
    the modifier's Output Attributes (``position`` among them) after the graph has run."""
    return all(item.socket_type == 'NodeSocketGeometry' for item in tree.interface.items_tree
               if item.item_type == 'SOCKET' and item.in_out == 'OUTPUT')


def _animated(obj, mod):
    """Whether a driver or the object's Action reaches the modifier's settings (a value that changes later)."""
    from .anim_channels import owner_curves   # Every layer's: a curve below the active layer animates it too.

    path = 'modifiers["%s"]' % mod.name.replace('"', '\\"')
    data = obj.animation_data
    if data is None:
        return False
    curves = [*data.drivers, *owner_curves(obj)]
    return any(curve.data_path.startswith(path) for curve in curves)


def modifiers_keep_geometry(obj):
    """Whether ``obj``'s active modifiers can only change its shading: each is a shading-only kind, or a node group
    that reads nothing but this mesh and constants, none animated or driven, and Blender's evaluated mesh has the same
    vertices, edges and faces in the same order, at the same positions (Smooth by Angle only marks sharp edges). A
    modifier enabled only for render cannot be read from the viewport graph, so it never qualifies."""
    import bpy
    import numpy as np

    active = [mod for mod in obj.modifiers if mod.show_viewport or mod.show_render]
    if not active:
        return True
    if any(mod.show_render and not mod.show_viewport for mod in active):
        return False
    for mod in active:
        if mod.type not in SHADING_KINDS and not (mod.type == 'NODES' and _own_mesh_only(mod.node_group) and
                                                  _outputs_only_geometry(mod.node_group)):
            return False
        if _animated(obj, mod):
            return False
    evaluated = obj.evaluated_get(bpy.context.view_layer.depsgraph)
    if not evaluated.is_evaluated or evaluated.type != 'MESH':
        return False
    base, result = obj.data, evaluated.data
    for collection, field, width in (("vertices", "co", 3), ("edges", "vertices", 2), ("loops", "vertex_index", 1),
                                     ("polygons", "loop_total", 1)):
        a, b = getattr(base, collection), getattr(result, collection)
        if len(a) != len(b):
            return False
        dtype = np.float32 if field == "co" else np.int32
        left, right = np.empty(len(a) * width, dtype=dtype), np.empty(len(b) * width, dtype=dtype)
        a.foreach_get(field, left)
        b.foreach_get(field, right)
        if field == "co":
            bound = 16 * float(np.finfo(np.float32).eps) * max(float(np.abs(left).max()) if len(left) else 0.0, 1e-30)
            if len(left) and float(np.abs(left - right).max()) > bound:
                return False
        elif not np.array_equal(left, right):
            return False
    return True
