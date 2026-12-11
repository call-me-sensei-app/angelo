# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender source capture and return-path routing for Magnific image finishing.

Importable without ``bpy`` at module top level so host unit tests exercise every
capture and delivery helper against stub Blender objects. Never reads raw object
pointer integers. ``ANGELO_OT_magnific_finish`` is built lazily when ``bpy`` is
present and gated with ``dialog_disclosure``.
"""

from pathlib import Path
import shutil
from . import dialog_disclosure, magnific_models, owned_paths
from .ui_text import iface_, n_

_OPERATOR_CLS = None
DEFAULT_IMAGE_NAME, DEFAULT_MATERIAL_NAME = n_("Magnific Result"), n_("Magnific Material")


def _require_file(image_path):
    path = Path(image_path)
    if not path.is_file() or path.is_symlink():
        raise ValueError(n_("Magnific result image file is missing"))
    return path


def _try_set(obj, **attrs):
    for key, val in attrs.items():
        try:
            setattr(obj, key, val)
        except (AttributeError, TypeError):
            pass


def _load_packed_image(bpy_mod, image_path, name=DEFAULT_IMAGE_NAME):
    image = bpy_mod.data.images.load(str(_require_file(image_path).resolve()), check_existing=False)
    name and _try_set(image, name=name)
    callable(pack := getattr(image, "pack", None)) and getattr(image, "packed_file", None) is None and pack()
    return image


def _node_is(node, ntype, idname):
    return node is not None and (getattr(node, "type", None) == ntype or getattr(node, "bl_idname", None) == idname)


def _base_color_input(node):
    if (inputs := getattr(node, "inputs", None)) is None:
        return None
    try:
        return inputs["Base Color"]
    except (KeyError, IndexError, TypeError):
        return next((s for s in inputs if getattr(s, "name", None) == "Base Color"), None)


def _find_tex_node(tree, node_name=""):
    nodes = list(getattr(tree, "nodes", ()) or ())
    tex = lambda n: _node_is(n, "TEX_IMAGE", "ShaderNodeTexImage")  # noqa: E731
    if node_name and (named := next((n for n in nodes if getattr(n, "name", "") == node_name and tex(n)), None)):
        return named
    if tex(active := getattr(getattr(tree, "nodes", None), "active", None)):
        return active
    bsdf = next((n for n in nodes if _node_is(n, "BSDF_PRINCIPLED", "ShaderNodeBsdfPrincipled")), None)
    base_in = _base_color_input(bsdf) if bsdf is not None else None
    links = list(getattr(base_in, "links", ()) or ()) + [
        lk for lk in (getattr(tree, "links", ()) or ())
        if bsdf is not None and getattr(lk, "to_node", None) is bsdf
        and (base_in is None or getattr(lk, "to_socket", None) is base_in)]
    return next((lk.from_node for lk in links if tex(getattr(lk, "from_node", None))), None)


def _from_ctx(bpy_mod, context, *attrs):
    for holder in (context, getattr(bpy_mod, "context", None)):
        for attr in attrs:
            if holder is not None and (val := getattr(holder, attr, None)) is not None:
                return val
    return None


def _sync_display(material, before=None):
    try:
        from . import material_display_sync as display
        return (display, display.derived(material)) if before is None else (
            display.sync(material, display.EDITED, before=before, images=display.LOAD), None)
    except (ImportError, AttributeError, TypeError, ValueError, RuntimeError):
        return None, None


def _save_png_render(image, out, scene):
    settings = getattr(getattr(scene, "render", None), "image_settings", None)
    prev = getattr(settings, "file_format", None)
    try:
        if prev is not None:
            settings.file_format = "PNG"
        with owned_paths.angelo_writes(out):
            try:
                image.save_render(str(out), scene=scene) if scene is not None else image.save_render(str(out))
            except TypeError:
                image.save_render(str(out))
    finally:
        if prev is not None:
            settings.file_format = prev


def _resolve_material(bpy_mod, obj, image_path, slot_index=0, create=False):
    slots = getattr(obj, "material_slots", None)
    has_slots = slots is not None and len(slots) > 0
    if has_slots and not 0 <= slot_index < len(slots):
        raise ValueError(n_("Material slot index is out of range"))
    mat = slots[slot_index].material if has_slots else getattr(obj, "active_material", None)
    if mat is None and create:
        mat = bpy_mod.data.materials.new(name=Path(image_path).stem or DEFAULT_MATERIAL_NAME)
        if has_slots:
            slots[slot_index].material = mat
        elif hasattr(getattr(obj, "data", None), "materials"):
            obj.data.materials.append(mat)
        else:
            obj.active_material = mat
    return mat


def apply_to_image_editor(bpy_mod, image_path, name=DEFAULT_IMAGE_NAME):
    """Load and pack ``image_path``, then assign it to any open ``IMAGE_EDITOR`` space."""
    from . import live_windows
    image, assigned = _load_packed_image(bpy_mod, image_path, name=name), 0
    wm = getattr(getattr(bpy_mod, "context", None), "window_manager", None)
    for _win, area in live_windows.window_areas(wm) if wm is not None else ():
        if getattr(area, "type", None) != "IMAGE_EDITOR":
            continue
        for space in getattr(area, "spaces", None) or ():
            if getattr(space, "type", None) == "IMAGE_EDITOR":
                space.image, assigned = image, assigned + 1
        if callable(redraw := getattr(area, "tag_redraw", None)):
            redraw()
    space = getattr(getattr(bpy_mod, "context", None), "space_data", None)
    if not assigned and getattr(space, "type", None) == "IMAGE_EDITOR":
        space.image = image
    return image


def apply_to_material(bpy_mod, obj, image_path, node_name="", slot_index=0):
    """Assign packed ``image_path`` to a target ``TEX_IMAGE`` node on ``obj``'s material."""
    if obj is None or getattr(obj, "library", None) is not None:
        raise ValueError(n_("Select a local object to receive the Magnific material texture"))
    material = _resolve_material(bpy_mod, obj, image_path, slot_index=slot_index, create=True)
    if getattr(material, "library", None) is not None:
        raise ValueError(n_("Cannot edit a linked material"))
    if getattr(material, "node_tree", None) is None and hasattr(material, "use_nodes"):
        material.use_nodes = True
    if (tree := getattr(material, "node_tree", None)) is None:
        raise ValueError(n_("Material has no shader node tree"))
    display, before = _sync_display(material)
    node = _find_tex_node(tree, node_name=node_name)
    if node is None:
        node = tree.nodes.new("ShaderNodeTexImage")
        if node_name:
            _try_set(node, name=node_name)
        bsdf = next((n for n in (getattr(tree, "nodes", ()) or ())
                     if _node_is(n, "BSDF_PRINCIPLED", "ShaderNodeBsdfPrincipled")), None)
        base_in = _base_color_input(bsdf) if bsdf is not None else None
        if base_in is not None and not getattr(base_in, "is_linked", False) and hasattr(tree, "links"):
            try:
                tree.links.new(node.outputs["Color"], base_in)
            except (KeyError, IndexError, TypeError, AttributeError):
                pass
    node.image = _load_packed_image(bpy_mod, image_path, name=Path(image_path).stem or DEFAULT_IMAGE_NAME)
    if display is not None:
        _sync_display(material, before=before)
    return node


def apply_to_compositor(bpy_mod, scene, image_path, name=DEFAULT_IMAGE_NAME):
    """Enable compositing and add/update a ``CompositorNodeImage`` named ``name`` with packed ``image_path``."""
    if scene is None:
        raise ValueError(n_("No active scene available for compositor output"))
    tree = getattr(scene, "compositing_node_group", None) if hasattr(scene, "compositing_node_group") else None
    if hasattr(scene, "compositing_node_group") and tree is None and hasattr(getattr(bpy_mod, "data", None), "node_groups"):
        tree = scene.compositing_node_group = bpy_mod.data.node_groups.new("Compositing", "CompositorNodeTree")
    _try_set(scene, use_nodes=True)
    if (tree := tree if tree is not None else getattr(scene, "node_tree", None)) is None:
        raise ValueError(n_("Scene has no compositor node tree"))
    if hasattr(getattr(scene, "render", None), "use_compositing"):
        scene.render.use_compositing = True
    image = _load_packed_image(bpy_mod, image_path, name=name)
    node = next((n for n in (getattr(tree, "nodes", ()) or ())
                 if getattr(n, "name", "") == name and _node_is(n, "IMAGE", "CompositorNodeImage")), None)
    if node is None:
        node = tree.nodes.new("CompositorNodeImage")
        _try_set(node, name=name, label=name)
    node.image = image
    return node


def capture_source_image(bpy_mod, context, source, output_path, *, node_name=""):
    """Capture ``VIEWPORT``, ``RENDER_RESULT``, or ``MATERIAL_TEXTURE`` into ``output_path``."""
    out = owned_paths.require_writable(Path(output_path))
    out.parent.mkdir(parents=True, exist_ok=True)
    scene = _from_ctx(bpy_mod, context, "scene")
    if source == "VIEWPORT":
        if scene is None or getattr(scene, "render", None) is None:
            raise ValueError(n_("No active scene available for viewport capture"))
        prev, img_settings = scene.render.filepath, getattr(scene.render, "image_settings", None)
        prev_fmt = getattr(img_settings, "file_format", None)
        try:
            scene.render.filepath = str(out)
            prev_fmt is not None and setattr(img_settings, "file_format", "PNG")
            bpy_mod.ops.render.opengl(write_still=True)
        finally:
            prev_fmt is not None and setattr(img_settings, "file_format", prev_fmt)
            scene.render.filepath = prev
        return str(out)
    if source == "RENDER_RESULT":
        if (image := bpy_mod.data.images.get("Render Result")) is None or getattr(image, "has_data", True) is False:
            raise ValueError(n_("No Render Result available; render the scene (F12) first"))
        _save_png_render(image, out, scene)
        return str(out)
    if source == "MATERIAL_TEXTURE":
        obj = _from_ctx(bpy_mod, context, "active_object", "object")
        tree = getattr(_resolve_material(bpy_mod, obj, output_path) if obj is not None else None, "node_tree", None)
        node = (_find_tex_node(tree, node_name=node_name) if tree is not None else None) or next(
            (n for n in (getattr(tree, "nodes", ()) or ())
             if _node_is(n, "TEX_IMAGE", "ShaderNodeTexImage") and getattr(n, "image", None)), None)
        if (img := getattr(node, "image", None)) is None:
            raise ValueError(n_("Active material has no image texture to capture"))
        if (packed := getattr(getattr(img, "packed_file", None), "data", None)) is not None:
            out.write_bytes(bytes(packed))
        elif (raw := getattr(img, "filepath_raw", "") or getattr(img, "filepath", "")) and (
                src := Path(getattr(getattr(bpy_mod, "path", None), "abspath", lambda p: p)(raw))).is_file() and not src.is_symlink():
            shutil.copyfile(src, out)
        else:
            _save_png_render(img, out, scene)
        return str(out)
    raise ValueError(n_("Choose a supported Magnific capture source"))


def deliver_result(bpy_mod, context, target, image_path, *, obj=None, node_name="", name=DEFAULT_IMAGE_NAME):
    """Dispatch a finished Magnific image to ``IMAGE_EDITOR``, ``MATERIAL``, ``COMPOSITOR``, or ``STUDIO_LIBRARY``."""
    magnific_models.valid_target(target)
    if target == "IMAGE_EDITOR":
        return apply_to_image_editor(bpy_mod, image_path, name=name)
    if target == "MATERIAL":
        return apply_to_material(bpy_mod, obj if obj is not None else _from_ctx(bpy_mod, context, "active_object", "object"),
                                 image_path, node_name=node_name)
    if target == "COMPOSITOR":
        return apply_to_compositor(bpy_mod, _from_ctx(bpy_mod, context, "scene"), image_path, name=name)
    return str(_require_file(image_path))


def operator_classes():
    """Build and cache ``(ANGELO_OT_magnific_finish,)`` lazily when ``bpy`` is available."""
    global _OPERATOR_CLS
    if _OPERATOR_CLS is not None:
        return (_OPERATOR_CLS,)
    try:
        import bpy
        from bpy.props import EnumProperty, StringProperty
        from bpy.types import Operator
    except ImportError:
        return ()
    from . import grant_guard, magnific_run

    class ANGELO_OT_magnific_finish(Operator):
        bl_idname = "angelo.magnific_finish"
        bl_label = "Finish with Magnific"
        bl_description = "Send an Angelo capture or texture to Magnific and return the finished image"
        model: EnumProperty(name="Model", items=[(k, s["name"], "") for k, s in magnific_models.MODELS.items()], default=magnific_models.DEFAULT_MODEL)
        source: EnumProperty(name="Source", items=[(x, x.replace("_", " ").title(), "") for x in magnific_models.SOURCES], default="VIEWPORT")
        target: EnumProperty(name="Target", items=[(x, x.replace("_", " ").title(), "") for x in magnific_models.TARGETS], default="IMAGE_EDITOR")
        prompt: StringProperty(name="Prompt", default="")
        node_name: StringProperty(name="Texture Node", default="")
        asset_id: StringProperty(name="Studio Asset", default="", options={'SKIP_SAVE'})
        reference_path: StringProperty(name="Style / Light Reference", subtype='FILE_PATH', default="", options={'SKIP_SAVE'})
        image_path: StringProperty(name="Result Image", subtype='FILE_PATH', default="", options={'SKIP_SAVE'})

        def consent_target(self, context):
            return (self.model, self.source, self.target, self.prompt, self.node_name, self.asset_id, self.image_path)

        def invoke(self, context, event):
            try:
                magnific_run.prepare_invoke(self, context)
                return context.window_manager.invoke_props_dialog(self, width=440, confirm_text=iface_("Run Magnific"))
            except ValueError as error:
                self.report({'ERROR'}, iface_(error.args[0]) if error.args else str(error))
                return {'CANCELLED'}

        def draw(self, context):
            magnific_run.draw_fields(self, context)
            dialog = dialog_disclosure.Dialog("magnific_finish", 440)
            [dialog.add(text, icon) for text, icon in magnific_run.disclosure_lines(self)]
            self._offered = dialog.draw(self.layout, context)

        def execute(self, context):
            if not dialog_disclosure.still_fits(context, getattr(self, "_offered", False)):
                self.report({'ERROR'}, iface_(dialog_disclosure.WITHHELD))
                return {'CANCELLED'}
            try:
                magnific_run.start_finish(self, bpy, context)
                return {'FINISHED'}
            except (OSError, ValueError) as error:
                self.report({'ERROR'}, str(error))
                return {'CANCELLED'}

    grant_guard.guard(ANGELO_OT_magnific_finish)
    _OPERATOR_CLS = ANGELO_OT_magnific_finish
    return (_OPERATOR_CLS,)


def get_operator_class():
    return next(iter(operator_classes()), None)


def _toggle_reg(add):
    from . import magnific_run
    if (cls := get_operator_class()) is not None:
        import bpy
        (bpy.utils.register_class if add else bpy.utils.unregister_class)(cls)
        (magnific_run.register_menus if add else magnific_run.unregister_menus)()


register, unregister = lambda: _toggle_reg(True), lambda: _toggle_reg(False)  # noqa: E731
