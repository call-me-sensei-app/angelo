# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Own the native card's scratch Main and its viewport mesh."""

from contextlib import ExitStack, contextmanager


@contextmanager
def scratch_object(source):
    """Yield the work object and a scope that can transfer the mesh to the card with pop_all()."""
    import bpy

    with ExitStack() as scope:
        data = scope.enter_context(bpy.data.temp_data())
        with bpy.context.temp_override(blend_data=data, view_layer=None):
            mesh = source.data.copy()
            # Release referenced IDs explicitly before temp_data's bulk free.
            scope.callback(data.meshes.remove, mesh, do_unlink=False)
            obj = data.objects.new("Edit Bevels", mesh)  # i18n: a private datablock name, data
            try:
                with bpy.context.temp_override(active_object=obj, object=obj, bevel_edit_source=source):
                    yield obj, scope
            finally:
                data.objects.remove(obj, do_unlink=False)


def detach_document_ids(mesh):
    """The retained draw mesh carries geometry and slot indices. Shading takes IDs from the real object."""
    if mesh.animation_data is not None:
        mesh.animation_data_clear()
    mesh.id_properties_clear()
    if mesh.texco_mesh is not None:
        mesh.texco_mesh = None
    if mesh.materials:
        import numpy as np

        indices = np.zeros(len(mesh.polygons), dtype=np.int32)
        mesh.polygons.foreach_get("material_index", indices)
        mesh.materials.clear()
        if indices.any():
            mesh.attributes.new("material_index", 'INT', 'FACE').data.foreach_set("value", indices)
