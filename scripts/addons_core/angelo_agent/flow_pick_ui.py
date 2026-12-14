# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A Generation Flow's reference picker: an image from the Media Studio library or a file, wired into a generator's
reference input as an Image node (``flow_ui`` registers these operators with the rest of its own)."""

import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty
from bpy.types import Operator

from . import flow_host, flow_nodes
from .flow_spec import FlowError, REFERENCE_INPUT
from .ui_text import iface_, n_, rpt_

UNREADABLE_IMAGE = n_("Angelo can't read this picture")


def _flow_tree(name):
    from .flow_ui import _tree
    return _tree(name)


def _library_images(self, context):
    images = sorted((a for a in flow_host.library().assets.values()
                     if a.get("kind") == "IMAGE" and a.get("status") == "ready" and a.get("files")),
                    key=lambda a: a.get("created", 0), reverse=True)[:200]
    items = [("FILE", n_("From a file…"), n_("Import an image file into the library"), 'FILEBROWSER', 0)]
    items += [(a["id"], (a.get("prompt") or iface_("Image"))[:60], a.get("model", ""), 'IMAGE_DATA', i + 1) for i, a in enumerate(images)]
    _library_images.cache = items  # Blender requires enum strings to stay referenced.
    return items


_library_images.cache = []


def _use_image(tree, name, socket_name, asset_id):
    """Point an Image node at an asset, or wire a new Image node into a generator's reference input."""
    node = tree.nodes.get(name)
    if node is None:
        raise FlowError(rpt_("That node no longer exists"))
    if node.bl_idname == flow_nodes.ANGELO_FlowImageNode.bl_idname and not socket_name:
        node.asset_id, node.url = asset_id, ""
        return node
    kind = flow_nodes.TYPE_BY_IDNAME.get(node.bl_idname)
    socket = next((s for s in node.inputs if s.identifier == (socket_name or REFERENCE_INPUT.get(kind, ""))), None)
    if socket is None:
        raise FlowError(rpt_("This node has no reference input"))
    image = tree.nodes.new(flow_nodes.ANGELO_FlowImageNode.bl_idname)
    # Below and left of the step it feeds, stacked per existing link, so it
    # doesn't land on the nodes of the previous column.
    image.location = (node.location.x - 240, node.location.y - 320 - 200 * len(socket.links))
    image.asset_id = asset_id
    tree.links.new(image.outputs["output"], socket)
    return image


class ANGELO_OT_flow_pick_image(Operator):
    bl_description = ("Pick a reference image from the Media Studio library or a file. Picking adds an Image node "
                      "wired into the input")
    bl_idname = "angelo.flow_pick_image"
    bl_label = "Pick Image"
    bl_options = {'UNDO', 'INTERNAL'}
    bl_property = "choice"
    tree: StringProperty(options={'SKIP_SAVE'})
    node: StringProperty(options={'SKIP_SAVE'})
    input: StringProperty(options={'SKIP_SAVE'})
    choice: EnumProperty(items=_library_images)

    def invoke(self, context, event):
        context.window_manager.invoke_search_popup(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        if self.choice == "FILE":
            bpy.ops.angelo.flow_pick_image_file('INVOKE_DEFAULT', tree=self.tree, node=self.node, input=self.input)
            return {'FINISHED'}
        try:
            _use_image(_flow_tree(self.tree), self.node, self.input, self.choice)
        except FlowError as error:
            self.report({'ERROR'}, rpt_(str(error)))
            return {'CANCELLED'}
        return {'FINISHED'}


class ANGELO_OT_flow_pick_image_file(Operator):
    bl_description = "Import an image file into the Media Studio library and use it as a reference"
    bl_idname = "angelo.flow_pick_image_file"
    bl_label = "Use Image File"
    bl_options = {'UNDO', 'INTERNAL'}
    tree: StringProperty(options={'SKIP_SAVE'})
    node: StringProperty(options={'SKIP_SAVE'})
    input: StringProperty(options={'SKIP_SAVE'})
    filepath: StringProperty(subtype='FILE_PATH', options={'SKIP_SAVE'})
    filter_image: BoolProperty(default=True, options={'HIDDEN', 'SKIP_SAVE'})
    filter_folder: BoolProperty(default=True, options={'HIDDEN', 'SKIP_SAVE'})

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        try:
            asset = flow_host.library().import_image(self.filepath)
            _use_image(_flow_tree(self.tree), self.node, self.input, asset["id"])
        except (FlowError, ValueError) as error:
            self.report({'ERROR'}, rpt_(str(error)))
            return {'CANCELLED'}
        except OSError:
            self.report({'ERROR'}, rpt_(UNREADABLE_IMAGE))
            return {'CANCELLED'}
        return {'FINISHED'}
