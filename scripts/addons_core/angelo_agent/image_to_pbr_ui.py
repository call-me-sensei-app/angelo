# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Image to PBR Studio Blender operators, Material panel, card adapter & + menu registration."""

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    image_to_pbr_card as card_mod,
    image_to_pbr_ops as eng,
    studio_command_palette as pal,
    v260_card_ctx as card_ctx,
)
from .refusal_codes import RefusalError
from .ui_text import iface_, n_, rpt_

TITLE = n_("Image to PBR")
WHY = n_("Turn a single surface photo into Base Color, Roughness, Normal, Height & AO maps locally")
GLYPH = "image_to_pbr"
_MSG_NO_MESH = n_("Select a mesh object first.")
_MSG_NO_PBR_MAT = n_("Active mesh has no Image to PBR material yet.")
_MSG_NO_PHOTO = n_("Pick a source photo first.")
_MSG_OK = n_("Built {count}-map PBR material '{mat}' ({surface}) on '{name}'.")
_MSG_EXPORT_OK = n_("Exported {count} PBR maps to {path}.")
_MSG_ERR = n_("Image to PBR failed: {reason}")

# Static literal EnumProperty tuples wrapped with n_() so Blender's i18n extractor translates every item cleanly.
_SURFACE_ENUM = (
    ("AUTO", n_("Auto Detect"), n_("Automatically classify the surface profile")),
    ("CERAMIC_TILE", n_("Ceramic Tile & Glaze"), n_("Glossy glazed tiles with recessed matte grout")),
    ("BRICK_STONE", n_("Brick, Masonry & Stone"), n_("Rough stone or brickwork with deep mortar joints")),
    ("WOOD", n_("Wood & Planks"), n_("Directional wood grain and plank seams")),
    ("FABRIC", n_("Fabric & Weave"), n_("Matte woven cloth and textile micro-texture")),
    ("CONCRETE_PLASTER", n_("Concrete & Plaster"), n_("Matte mineral plaster, stucco, or concrete")),
    ("METAL", n_("Metal & Patina"), n_("Conductive metal with rust/oxide roughness and metallic map")),
    ("LEATHER", n_("Leather & Hide"), n_("Supple satin leather grain and creases")),
    ("ORGANIC", n_("Bark, Soil & Organic"), n_("Organic bark, soil, foliage, or moss relief")),
)

_DISP_ENUM = (
    ("DISPLACEMENT", n_("True Displacement + Normal"), n_("Wire Height to Displacement and Normal Map")),
    ("POM", n_("Parallax Occlusion (POM)"), n_("Ray-marched Parallax Occlusion Mapping with Self Shadow")),
    ("BUMP_ONLY", n_("Normal Map Only"), n_("Tangent-space Normal Map without displacement")),
)

_NORM_FMT_ENUM = (
    ("OPENGL", n_("OpenGL (+Y)"), n_("Blender / glTF / Unity OpenGL normal convention")),
    ("DIRECTX", n_("DirectX (-Y)"), n_("Unreal / DirectX inverted-green normal convention")),
)

_PREVIEW_ENUM = (
    ("FINAL", n_("Final PBR"), n_("Full Principled BSDF material")),
    ("BASE_COLOR", n_("Base Color"), n_("Delighted Base Color map")),
    ("ROUGHNESS", n_("Roughness"), n_("Roughness map")),
    ("NORMAL", n_("Normal"), n_("Tangent-space Normal map")),
    ("HEIGHT", n_("Height"), n_("Height / Displacement map")),
    ("AO", n_("Ambient Occlusion"), n_("Ambient Occlusion map")),
    ("METALLIC", n_("Metallic"), n_("Metallic map")),
)


def _find_view3d_space(scope=None):
    """Return the active 3D Viewport space_data for shading checks/toggles, or None."""
    area = getattr(scope, "area", None)
    if area is not None and getattr(area, "type", "") == "VIEW_3D":
        return area.spaces.active
    win = getattr(scope, "window", None) or getattr(bpy.context, "window", None)
    if win is not None and getattr(win, "screen", None) is not None:
        from . import live_windows
        for a in live_windows.areas(win):
            if a.type == "VIEW_3D":
                return a.spaces.active
    return None


def _run_in_object_mode(obj, fn):
    """Ensure ``obj`` is in Object Mode while ``fn()`` runs, restoring prior mode on error."""
    prev_mode = getattr(obj, "mode", "OBJECT") if obj is not None else "OBJECT"
    switched = False
    if obj is not None and prev_mode != "OBJECT":
        try:
            bpy.ops.object.mode_set(mode="OBJECT")
            switched = True
        except RuntimeError:
            pass
    win = getattr(bpy.context, "window", None)
    if win is not None:
        try:
            win.cursor_modal_set("WAIT")
        except Exception:  # noqa: BLE001
            pass
    try:
        return fn()
    except Exception:
        if switched and obj is not None:
            try:
                bpy.ops.object.mode_set(mode=prev_mode)
            except RuntimeError:
                pass
        raise
    finally:
        if win is not None:
            try:
                win.cursor_modal_restore()
            except Exception:  # noqa: BLE001
                pass


def _recipe_snapshot_items(rec):
    """Build hashable tuple of recipe values for live card hydration."""
    if not rec:
        return "", ()
    rp = rec.get("params") or {}
    cfg = rec.get("resolved") or {}
    uv = cfg.get("uv_scale") or [1.0, 1.0]
    items = (
        ("requested_surface", str(cfg.get("requested_surface") or rp.get("surface_type") or "AUTO")),
        ("surface_type", str(cfg.get("surface_type") or "AUTO")),
        ("resolution", int(cfg.get("resolution", 1024))),
        ("displacement_mode", str(cfg.get("displacement_mode") or "DISPLACEMENT")),
        ("normal_format", str(cfg.get("normal_format") or "OPENGL")),
        ("delight_strength", round(float(cfg.get("delight_strength", 0.65)), 3)),
        ("shadow_removal", round(float(cfg.get("shadow_removal", 0.55)), 3)),
        ("specular_removal", round(float(cfg.get("specular_removal", 0.60)), 3)),
        ("normal_strength", round(float(cfg.get("normal_strength", 1.25)), 3)),
        ("displacement_scale", round(float(cfg.get("displacement_scale", 0.025)), 3)),
        ("height_contrast", round(float(cfg.get("height_contrast", 1.0)), 3)),
        ("crevice_depth", round(float(cfg.get("crevice_depth", 0.55)), 3)),
        ("roughness_base", round(float(cfg.get("roughness_base", 0.50)), 3)),
        ("has_roughness_base", rp.get("roughness_base") is not None),
        ("roughness_contrast", round(float(cfg.get("roughness_contrast", 1.0)), 3)),
        ("ao_strength", round(float(cfg.get("ao_strength", 1.0)), 3)),
        ("uv_scale_x", round(float(uv[0]), 3)),
        ("make_seamless", bool(cfg.get("make_seamless", False))),
        ("invert_height", bool(cfg.get("invert_height", False))),
        ("generate_metallic", bool(cfg.get("generate_metallic", False))),
    )
    sig = "|".join(f"{k}={v}" for k, v in items) + f"|src={rec.get('source_filepath', '')}"
    return sig, items


class _ImageToPbrSource:
    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def snapshot(self):
        _w, scene, _l = card_scene.scene_and_layer(self.card, self.scope)
        obj = card_ctx.scope_active_mesh(self.scope)
        out_dir = pal.resolve_project_output_dir("Exports/PBR")
        space = _find_view3d_space(self.scope)
        is_solid = bool(space is not None and getattr(space.shading, "type", "") == "SOLID")
        from .studios.photo_peel.card_bridge import snapshot_peel_state
        peel_sw, act_sw, ai_ready, ai_lbl = snapshot_peel_state(scene)
        if obj is None:
            return card_mod.Snapshot(
                is_solid_shading=is_solid, default_output_dir=out_dir,
                peel_swatches=peel_sw, active_swatch=act_sw,
                ai_image_gen_ready=ai_ready, ai_image_gen_label=ai_lbl,
            )
        mat = obj.active_material
        rec = eng.load_recipe(mat)
        sig, items = _recipe_snapshot_items(rec)
        return card_mod.Snapshot(
            object_name=obj.name,
            material_name=mat.name if mat else "",
            has_recipe=rec is not None,
            detected_surface=str((rec or {}).get("diagnostics", {}).get("detected_surface", "")),
            source_filepath=str((rec or {}).get("source_filepath", "")),
            recipe_sig=sig,
            recipe_items=items,
            preview_channel=eng.get_preview_channel(mat) if rec is not None else "FINAL",
            has_metallic=bool((rec or {}).get("maps", {}).get("METALLIC")),
            is_solid_shading=is_solid,
            keep_clear=card_keep_clear.view_screen([obj]),
            default_output_dir=out_dir,
            peel_swatches=peel_sw,
            active_swatch=act_sw,
            ai_image_gen_ready=ai_ready,
            ai_image_gen_label=ai_lbl,
        )

    def apply(self, action, host=None, params=None):
        p = dict(params or {})
        from .studios.photo_peel.card_bridge import handle_peel_card_action
        handled = handle_peel_card_action(action, p, self.scope)
        if handled is not None:
            return handled
        if action == "pick_photo":
            if hasattr(bpy.ops, "angelo") and hasattr(bpy.ops.angelo, "image_to_pbr_pick"):
                bpy.ops.angelo.image_to_pbr_pick("INVOKE_DEFAULT")
            return (True, "info", "", "")
        if action == "material_preview":
            space = _find_view3d_space(self.scope)
            if space is not None and hasattr(space, "shading"):
                space.shading.type = "MATERIAL"
            return (True, "info", "", "")
        obj = card_ctx.scope_active_mesh(self.scope)
        if obj is None:
            return (False, "warn", rpt_(_MSG_NO_MESH), "")
        if action == "live_shader":
            mat = obj.active_material
            if mat is not None and eng.load_recipe(mat) is not None:
                eng.update_live_shader_params(mat, p)
            return (True, "info", "", "")
        if action == "preview_channel":
            try:
                eng.set_preview_channel(obj.active_material, p.get("channel", "FINAL"))
                return (True, "info", "", "")
            except (RefusalError, ValueError, RuntimeError) as exc:
                return (False, "warn", rpt_(_MSG_ERR, reason=str(exc)), "")
        try:
            if action == "export_maps":
                mat = obj.active_material
                if mat is None or eng.load_recipe(mat) is None:
                    return (False, "warn", rpt_(_MSG_NO_PBR_MAT), "")
                out_dir = pal.resolve_project_output_dir("Exports/PBR", custom_path=p.get("output_dir", ""))
                res = eng.export_pbr_maps(mat, out_dir, pack_orm=True)
                return (True, "success", rpt_(_MSG_EXPORT_OK, count=res["count"], path=res["output_dir"]), "")
            op = "RETUNE" if action == "retune" else "GENERATE"
            if op == "GENERATE" and not p.get("filepath") and eng.load_recipe(obj.active_material) is None:
                return (False, "warn", rpt_(_MSG_NO_PHOTO), "")
            if op == "GENERATE" and not p.get("filepath"):
                op = "RETUNE"
            p["operation"] = op
            res = _run_in_object_mode(obj, lambda: eng.run_image_to_pbr(obj, p))
        except (RefusalError, OSError, ValueError, RuntimeError) as exc:
            return (False, "warn", rpt_(_MSG_ERR, reason=str(exc)), "")
        card_ctx.push_undo(iface_(TITLE))
        surf_lbl = card_mod.surface_display_name(res["surface_type"])
        return (
            True, "success",
            rpt_(_MSG_OK, count=len(res["maps"]), mat=res["material"], surface=surf_lbl, name=obj.name), "",
        )


def _active_i2pbr_card():
    card = card_host.active_card() if hasattr(card_host, "active_card") else None
    return card if (card is not None and getattr(card, "kind", "") == card_mod.KIND) else None


class ANGELO_OT_image_to_pbr_card(bpy.types.Operator):
    """Open the Image to PBR Studio corner card"""

    bl_idname = "angelo.image_to_pbr_card"
    bl_label = "Image to PBR"
    bl_description = "Turn a single surface photo into Base Color, Roughness, Normal, Height and AO maps"
    bl_options = {"REGISTER"}

    filepath: StringProperty(subtype="FILE_PATH", default="", options={"SKIP_SAVE"})
    target_tab: StringProperty(default="", options={"SKIP_SAVE"})

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            card = _active_i2pbr_card()
            if card is not None:
                if self.filepath:
                    card.set_photo_path(self.filepath)
                if self.target_tab:
                    card.select_target_tab(self.target_tab)
                card_host.refresh(card_mod.KIND)
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        src = _ImageToPbrSource(scope)
        card = card_mod.ImageToPbrCard(src, initial_filepath=self.filepath, target_tab=self.target_tab or "PBR")
        src.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


class ANGELO_OT_image_to_pbr_pick(bpy.types.Operator):
    """Pick a surface photo file for the Image to PBR card"""

    bl_idname = "angelo.image_to_pbr_pick"
    bl_label = "Pick Surface Photo"
    bl_description = "Choose a photo to convert into PBR material maps"
    bl_options = {"INTERNAL"}

    filepath: StringProperty(subtype="FILE_PATH", options={"SKIP_SAVE"})
    filter_glob: StringProperty(
        default="*.png;*.jpg;*.jpeg;*.webp;*.tif;*.tiff;*.bmp;*.exr",
        options={"HIDDEN", "SKIP_SAVE"},
    )

    def invoke(self, context, _event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, _context):
        if not self.filepath:
            return {"CANCELLED"}
        card = _active_i2pbr_card()
        if card is not None:
            card.set_photo_path(self.filepath)
            card_host.refresh(card_mod.KIND)
        return {"FINISHED"}


class ANGELO_OT_image_to_pbr_generate(bpy.types.Operator):
    """Generate a 5-map PBR material from a single surface photo on the active mesh"""

    bl_idname = "angelo.image_to_pbr_generate"
    bl_label = "Image to PBR: Generate Material"
    bl_description = "Generate Base Color, Roughness, Normal, Height and AO maps from one photo locally"
    bl_options = {"REGISTER", "UNDO"}

    filepath: StringProperty(subtype="FILE_PATH", default="", options={"SKIP_SAVE"})
    filter_glob: StringProperty(
        default="*.png;*.jpg;*.jpeg;*.webp;*.tif;*.tiff;*.bmp;*.exr",
        options={"HIDDEN", "SKIP_SAVE"},
    )
    surface_type: EnumProperty(name="Surface", items=_SURFACE_ENUM, default="AUTO")
    resolution: IntProperty(name="Resolution", default=1024, min=0, max=4096)
    displacement_mode: EnumProperty(name="Relief Mode", items=_DISP_ENUM, default="DISPLACEMENT")
    normal_format: EnumProperty(name="Normal Format", items=_NORM_FMT_ENUM, default="OPENGL")
    delight_strength: FloatProperty(name="Delight", default=-1.0, min=-1.0, max=1.0)
    normal_strength: FloatProperty(name="Normal Strength", default=-1.0, min=-1.0, max=5.0)
    displacement_scale: FloatProperty(name="Relief Depth", default=-1.0, min=-1.0, max=0.25)
    make_seamless: BoolProperty(name="Make Seamless", default=False)
    invert_height: BoolProperty(name="Invert Height", default=False)
    generate_metallic: BoolProperty(name="Metallic Map", default=False)

    def invoke(self, context, _event):
        if not self.filepath:
            context.window_manager.fileselect_add(self)
            return {"RUNNING_MODAL"}
        return self.execute(context)

    def execute(self, context):
        obj = context.active_object
        if obj is None or obj.type != "MESH":
            self.report({"WARNING"}, rpt_(_MSG_NO_MESH))
            return {"CANCELLED"}
        params = {
            "operation": "GENERATE",
            "filepath": self.filepath,
            "surface_type": self.surface_type,
            "resolution": self.resolution,
            "displacement_mode": self.displacement_mode,
            "normal_format": self.normal_format,
            "make_seamless": self.make_seamless,
            "invert_height": self.invert_height,
        }
        if self.delight_strength >= 0.0:
            params["delight_strength"] = self.delight_strength
        if self.normal_strength >= 0.0:
            params["normal_strength"] = self.normal_strength
        if self.displacement_scale >= 0.0:
            params["displacement_scale"] = self.displacement_scale
        if self.generate_metallic:
            params["generate_metallic"] = True
        try:
            res = _run_in_object_mode(obj, lambda: eng.run_image_to_pbr(obj, params))
        except (RefusalError, OSError, ValueError, RuntimeError) as exc:
            self.report({"ERROR"}, rpt_(_MSG_ERR, reason=str(exc)))
            return {"CANCELLED"}
        surf_lbl = card_mod.surface_display_name(res["surface_type"])
        self.report({"INFO"}, rpt_(_MSG_OK, count=len(res["maps"]), mat=res["material"], surface=surf_lbl, name=obj.name))
        return {"FINISHED"}


class ANGELO_OT_image_to_pbr_export(bpy.types.Operator):
    """Export all generated Image to PBR maps (including ORM) as PNG files"""

    bl_idname = "angelo.image_to_pbr_export"
    bl_label = "Image to PBR: Export Maps"
    bl_description = "Write Base Color, Roughness, Normal, Height, AO and ORM PNG maps to disk"
    bl_options = {"REGISTER"}

    directory: StringProperty(subtype="DIR_PATH", default="", options={"SKIP_SAVE"})
    pack_orm: BoolProperty(name="Pack ORM Map", default=True)

    def invoke(self, context, _event):
        if not self.directory:
            context.window_manager.fileselect_add(self)
            return {"RUNNING_MODAL"}
        return self.execute(context)

    def execute(self, context):
        obj = context.active_object
        if obj is None or obj.type != "MESH":
            self.report({"WARNING"}, rpt_(_MSG_NO_MESH))
            return {"CANCELLED"}
        mat = obj.active_material
        if mat is None or eng.load_recipe(mat) is None:
            self.report({"WARNING"}, rpt_(_MSG_NO_PBR_MAT))
            return {"CANCELLED"}
        try:
            out_dir = self.directory or pal.resolve_project_output_dir("Exports/PBR")
            res = eng.export_pbr_maps(mat, out_dir, pack_orm=self.pack_orm)
        except (RefusalError, OSError, ValueError, RuntimeError) as exc:
            self.report({"ERROR"}, rpt_(_MSG_ERR, reason=str(exc)))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_(_MSG_EXPORT_OK, count=res["count"], path=res["output_dir"]))
        return {"FINISHED"}


class ANGELO_OT_image_to_pbr_preview(bpy.types.Operator):
    """Preview an individual Image to PBR map channel in the 3D Viewport"""

    bl_idname = "angelo.image_to_pbr_preview"
    bl_label = "Image to PBR: Preview Channel"
    bl_description = "Switch the active material output between Final PBR and individual texture maps"
    bl_options = {"INTERNAL"}

    channel: EnumProperty(name="Channel", items=_PREVIEW_ENUM, default="FINAL")

    def execute(self, context):
        obj = context.active_object
        mat = obj.active_material if obj is not None else None
        try:
            eng.set_preview_channel(mat, self.channel)
        except (RefusalError, ValueError, RuntimeError) as exc:
            self.report({"ERROR"}, rpt_(_MSG_ERR, reason=str(exc)))
            return {"CANCELLED"}
        return {"FINISHED"}


class ANGELO_PT_image_to_pbr(bpy.types.Panel):
    """Material Properties quick access panel for Image to PBR Studio"""

    bl_label = "Image to PBR"
    bl_description = ""
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "material"
    bl_order = 2

    @classmethod
    def poll(cls, context):
        return context.object is not None and context.object.type == "MESH"

    def draw(self, context):
        layout = self.layout
        mat = context.object.active_material
        rec = eng.load_recipe(mat)
        if rec is None:
            layout.operator("angelo.image_to_pbr_card", text="Open Image to PBR Studio", icon="IMAGE_DATA")
            layout.operator("angelo.image_to_pbr_generate", text="Generate PBR from Photo…", icon="FILE_IMAGE")
            return
        surf = card_mod.surface_display_name((rec.get("diagnostics") or {}).get("detected_surface", "AUTO"))
        layout.label(text=surf, translate=False, icon="MATERIAL")
        cur = eng.get_preview_channel(mat)
        row = layout.row(align=True)
        for ch, lbl in card_mod.PREVIEW_ITEMS:
            op = row.operator("angelo.image_to_pbr_preview", text=iface_(lbl), translate=False, depress=(cur == ch))
            op.channel = ch
        row2 = layout.row(align=True)
        row2.operator("angelo.image_to_pbr_card", text="Open Studio Card", icon="PREFERENCES")
        row2.operator("angelo.image_to_pbr_export", text="Export Maps", icon="EXPORT")


CLASSES = (
    ANGELO_OT_image_to_pbr_card,
    ANGELO_OT_image_to_pbr_pick,
    ANGELO_OT_image_to_pbr_generate,
    ANGELO_OT_image_to_pbr_export,
    ANGELO_OT_image_to_pbr_preview,
    ANGELO_PT_image_to_pbr,
)


def register():
    from .studios.photo_peel.interactive_ops import INTERACTIVE_CLASSES
    for cls in (*CLASSES, *INTERACTIVE_CLASSES):
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "image_to_pbr", TITLE, WHY, glyph=GLYPH, order=65,
        operator="angelo.image_to_pbr_card", owner="image_to_pbr_ui", opens="card",
        keywords=("pbr", "photo", "peel", "perspective", "quad", "stitch", "stamp", "seamless", "paint model", "atlas", "albedo", "delight", "roughness", "normal", "height", "displacement", "ao", "material"),  # i18n: search keywords
    ))


def unregister():
    from .studios.photo_peel.interactive_ops import INTERACTIVE_CLASSES
    chat_destinations.unregister("image_to_pbr")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed((*CLASSES, *INTERACTIVE_CLASSES)):
        bpy.utils.unregister_class(cls)
