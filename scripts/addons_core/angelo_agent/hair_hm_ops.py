# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender operators, dynamic HM cel shader, 3D light gizmo, and Live Ring controllers for Angelo v3.3.0.

Unifies Angelo's Hair Texture (v1) paint + HM shadow layers, Hair Texture Studio (v2) fiber/normal maps,
proxy-free arbitrary-mesh hair normals, multi-channel HM maps, and interactive Live Ring highlight layers
driven by an autoexec-safe native 3D light direction gizmo (EEVEE Next + Cycles + Unity/lilToon export).
"""

from pathlib import Path

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, FloatVectorProperty, IntProperty, StringProperty

from . import (
    hair_sculpt_curve_ops as curve_ops,
    hair_strand_ops as sops,
)
from .hair_hm_gizmo import (
    _LAST_RECEIPT,
    _attach_hm_light_drivers,
    _direction_to_euler_z,
    _find_owned_hm_image,
    _light_obj_direction,
    _read_existing_hm_overlay,
    _set_receipt,
    _strand_uv_boxes,
    _write_hm_recipe,
    _write_packed_hm_image,
    ensure_hm_light_gizmo,
    last_receipt,
    read_hm_recipe,
)
from .hair_hm_pipeline import (
    run_hair_hm_fix_strands,
    run_hair_hm_generate_all,
    run_hair_hm_normals,
)
from .hair_hm_rings import (
    run_hair_hm_export_maps,
    run_hair_hm_set_light_gizmo,
    run_hair_hm_update_ring,
)
from .hair_hm_shader import (
    _acquire_hm_material,
    _add_group_socket,
    _build_hair_hm_node_group,
    _ng_math,
    _ng_mix_rgba,
    _ng_vmath,
    _wire_hm_shader,
)
from .ui_text import n_, rpt_

_SYNCING_PROPS = False


# ---------------------------------------------------------------------------
# Live Sidebar Property Group & Real-Time Slider Callback
# ---------------------------------------------------------------------------

def sync_live_props_from_material(wm, mat):
    """Sync sidebar Live Ring & HM controls from ``mat[HM_PROP]`` without re-triggering updates."""
    global _SYNCING_PROPS
    if wm is None or not hasattr(wm, "angelo_hair_hm"):
        return
    recipe = read_hm_recipe(mat)
    if recipe is None:
        return
    pg = wm.angelo_hair_hm
    active = next((l for l in recipe["ring_layers"] if l["name"] == recipe["active_ring_layer"]), recipe["ring_layers"][0])
    _SYNCING_PROPS = True
    try:
        pg.normal_mode = recipe["normal_mode"]
        pg.shader_mode = recipe["shader_mode"]
        pg.shadow_threshold = float(recipe["shadow_threshold"])
        pg.shadow_softness = float(recipe["shadow_softness"])
        pg.hm_influence = float(recipe["hm_influence"])
        pg.shape = active["shape"]
        pg.blend = active["blend"]
        pg.band_v = float(active["band_v"])
        pg.thickness = float(active["thickness"])
        pg.wave = float(active["wave"])
        pg.round_angle = float(active["round_angle"])
        pg.jagged = float(active["jagged"])
        pg.sections = int(active["sections"])
        pg.top_length = float(active["top_length"])
        pg.bottom_length = float(active["bottom_length"])
        pg.sharpness = float(active["sharpness"])
        pg.fade_top = float(active["fade_top"])
        pg.fade_bottom = float(active["fade_bottom"])
        pg.tip_taper = float(active["tip_taper"])
        pg.intensity = float(active["intensity"])
        pg.light_follow = float(active["light_follow"])
        pg.ring_color = tuple(active["color"][:4])
    finally:
        _SYNCING_PROPS = False


def _on_live_hm_prop_change(self, context):
    if _SYNCING_PROPS or context is None:
        return
    obj = getattr(context, "active_object", None)
    if obj is None or obj.type != "MESH" or obj.mode != "OBJECT":
        return
    mat, _ = sops.get_slot_material(obj, obj.active_material_index)
    if read_hm_recipe(mat) is None:
        return
    patch = {
        "shape": self.shape,
        "blend": self.blend,
        "band_v": float(self.band_v),
        "thickness": float(self.thickness),
        "wave": float(self.wave),
        "round_angle": float(self.round_angle),
        "jagged": float(self.jagged),
        "sections": int(self.sections),
        "top_length": float(self.top_length),
        "bottom_length": float(self.bottom_length),
        "sharpness": float(self.sharpness),
        "fade_top": float(self.fade_top),
        "fade_bottom": float(self.fade_bottom),
        "tip_taper": float(self.tip_taper),
        "intensity": float(self.intensity),
        "light_follow": float(self.light_follow),
        "color": list(self.ring_color),
    }
    hm_patch = {
        "shadow_threshold": float(self.shadow_threshold),
        "shadow_softness": float(self.shadow_softness),
        "hm_influence": float(self.hm_influence),
    }
    try:
        run_hair_hm_update_ring(
            obj, slot_index=obj.active_material_index, action="UPDATE", patch=patch, hm_patch=hm_patch,
        )
    except (ValueError, RuntimeError):
        pass


NORMAL_MODE_ITEMS = (
    ("HYBRID_ANIME", n_("Hybrid Anime"), n_("Smooth crown dome blended with strand-guided tips")),
    ("SPHERICAL_DOME", n_("Spherical Dome"), n_("Uniform ellipsoidal head normals")),
    ("CYLINDER_FLOW", n_("Cylinder Flow"), n_("Smooth cylindrical normals along strand tangents")),
    ("STRAND_SMOOTH", n_("Strand Smooth"), n_("Smooth outward normals per individual lock")),
)
STRAND_FIX_ITEMS = (
    ("RECOMPUTE", n_("Recompute"), n_("Align selected strands to outward strand frame")),
    ("SMOOTH", n_("Smooth"), n_("Average loop normals across selected strands")),
    ("FLIP", n_("Flip"), n_("Invert custom normals on selected strands")),
    ("DOME_PUSH", n_("Dome Push"), n_("Blend selected strands toward head dome")),
)
RING_SHAPE_ITEMS = (
    ("ZIGZAG", n_("Zig-Zag"), n_("Crisp Wuthering Waves style zig-zag anime ring")),
    ("WAVE", n_("Wave"), n_("Flowing sinusoidal anime highlight ribbon")),
    ("SOFT_ARC", n_("Soft Arc"), n_("Smooth arched halo across the upper dome")),
    ("DOUBLE_BAND", n_("Double Band"), n_("Primary zig-zag ring with slim echo glint")),
    ("CRYSTAL", n_("Crystal"), n_("Faceted angular anime diamond petals")),
)
RING_BLEND_ITEMS = (
    ("MAX", n_("Max"), n_("Take brighter ring value")),
    ("ADD", n_("Add"), n_("Add glow intensity across ring layers")),
    ("MIX", n_("Mix"), n_("Alpha-blend over lower ring layers")),
)
HM_SHADER_ITEMS = (
    ("EEVEE_HM_CEL", n_("HM Cel"), n_("Crisp light-reactive anime cel hair shader")),
    ("HYBRID_BSDF", n_("Hybrid BSDF"), n_("Cel HM shading mixed with Principled lighting")),
    ("VRM_MTOON", n_("VRM MToon"), n_("HM Cel preview synced with VRM MToon metadata")),
)
RING_PRESET_ITEMS = (
    ("DEFAULT", n_("Default"), n_("Crisp anime zig-zag ring")),
    ("STRONGER", n_("Stronger"), n_("Bold high-contrast zig-zag ring")),
    ("SOFT_HALO", n_("Soft Halo"), n_("Gentle silky arched halo")),
    ("DOUBLE_HALO", n_("Double Halo"), n_("Dual-band halo ring")),
    ("CRYSTAL", n_("Crystal"), n_("Sharp faceted crystal petals")),
)


class ANGELO_PG_hair_hm_controls(bpy.types.PropertyGroup):
    bl_description = ""
    normal_mode: EnumProperty(name="Normals", items=NORMAL_MODE_ITEMS, default="HYBRID_ANIME")
    shader_mode: EnumProperty(name="Shader", items=HM_SHADER_ITEMS, default="EEVEE_HM_CEL")
    resolution: EnumProperty(name="HM Size", items=(("256", "256", ""), ("512", "512", ""), ("1024", "1024", "")), default="512")
    shadow_threshold: FloatProperty(name="Shadow Cut", min=0.05, max=0.95, default=0.48, subtype="FACTOR", update=_on_live_hm_prop_change)
    shadow_softness: FloatProperty(name="Feather", min=0.002, max=0.45, default=0.06, subtype="FACTOR", update=_on_live_hm_prop_change)
    hm_influence: FloatProperty(name="HM Strength", min=0.0, max=1.5, default=0.68, update=_on_live_hm_prop_change)
    # Live Ring controls
    shape: EnumProperty(name="Shape", items=RING_SHAPE_ITEMS, default="ZIGZAG", update=_on_live_hm_prop_change)
    blend: EnumProperty(name="Blend", items=RING_BLEND_ITEMS, default="MAX", update=_on_live_hm_prop_change)
    band_v: FloatProperty(name="Height", min=0.05, max=0.95, default=0.34, subtype="FACTOR", update=_on_live_hm_prop_change)
    thickness: FloatProperty(name="Thickness", min=0.02, max=0.45, default=0.14, subtype="FACTOR", update=_on_live_hm_prop_change)
    wave: FloatProperty(name="Wave", min=0.0, max=1.0, default=0.22, subtype="FACTOR", update=_on_live_hm_prop_change)
    round_angle: FloatProperty(name="Round Angle", min=0.0, max=1.0, default=0.25, subtype="FACTOR", update=_on_live_hm_prop_change)
    jagged: FloatProperty(name="Jagged", min=0.0, max=1.0, default=0.45, subtype="FACTOR", update=_on_live_hm_prop_change)
    sections: IntProperty(name="Sections", min=2, max=24, default=10, update=_on_live_hm_prop_change)
    top_length: FloatProperty(name="Top Length", min=0.0, max=1.0, default=0.55, subtype="FACTOR", update=_on_live_hm_prop_change)
    bottom_length: FloatProperty(name="Bottom Length", min=0.0, max=1.0, default=0.45, subtype="FACTOR", update=_on_live_hm_prop_change)
    sharpness: FloatProperty(name="Sharpness", min=0.0, max=1.0, default=0.82, subtype="FACTOR", update=_on_live_hm_prop_change)
    fade_top: FloatProperty(name="Fade Top", min=0.0, max=1.0, default=0.14, subtype="FACTOR", update=_on_live_hm_prop_change)
    fade_bottom: FloatProperty(name="Fade Bottom", min=0.0, max=1.0, default=0.22, subtype="FACTOR", update=_on_live_hm_prop_change)
    tip_taper: FloatProperty(name="Tip Taper", min=0.0, max=1.0, default=0.35, subtype="FACTOR", update=_on_live_hm_prop_change)
    intensity: FloatProperty(name="Intensity", min=0.0, max=2.0, default=0.92, update=_on_live_hm_prop_change)
    light_follow: FloatProperty(name="Light Follow", min=0.0, max=1.0, default=0.55, subtype="FACTOR", update=_on_live_hm_prop_change)
    ring_color: FloatVectorProperty(name="Ring Color", subtype="COLOR", size=4, min=0.0, max=1.0, default=(0.96, 0.88, 1.0, 1.0), update=_on_live_hm_prop_change)


# ---------------------------------------------------------------------------
# Blender Operators
# ---------------------------------------------------------------------------

class ANGELO_OT_hair_hm_normals(bpy.types.Operator):
    bl_idname = "angelo.hair_hm_normals"
    bl_label = "Compute Hair Normals (Proxy-Free)"
    bl_description = "Generate proxy-free custom anime hair normals on any hair mesh (walls, cards, solid strips, or imported)"
    bl_options = {"REGISTER", "UNDO"}

    mode: EnumProperty(name="Mode", items=NORMAL_MODE_ITEMS, default="HYBRID_ANIME")
    dome_mix: FloatProperty(name="Dome Mix", min=0.0, max=1.0, default=0.72)
    strand_smooth: FloatProperty(name="Strand Smooth", min=0.0, max=1.0, default=0.55)
    tip_preserve: FloatProperty(name="Tip Preserve", min=0.0, max=1.0, default=0.40)

    @classmethod
    def poll(cls, context):
        return context.active_object is not None and context.active_object.type == "MESH"

    def execute(self, context):
        obj = context.active_object
        head = curve_ops.find_head_ref(context, exclude=[obj])
        try:
            rec = run_hair_hm_normals(
                obj, head_obj=head, mode=self.mode, dome_mix=self.dome_mix,
                strand_smooth=self.strand_smooth, tip_preserve=self.tip_preserve,
            )
        except (ValueError, RuntimeError) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Computed {mode} hair normals on {n} strands", mode=rec["mode"], n=rec["strand_count"]))
        return {"FINISHED"}


class ANGELO_OT_hair_hm_fix_strands(bpy.types.Operator):
    bl_idname = "angelo.hair_hm_fix_strands"
    bl_label = "Fix Selected Strand Normals"
    bl_description = "Recompute, smooth, flip, or dome-push custom normals on selected hair faces/strands"
    bl_options = {"REGISTER", "UNDO"}

    action: EnumProperty(name="Action", items=STRAND_FIX_ITEMS, default="RECOMPUTE")
    strength: FloatProperty(name="Strength", min=0.0, max=1.0, default=0.75)

    @classmethod
    def poll(cls, context):
        return context.active_object is not None and context.active_object.type == "MESH"

    def execute(self, context):
        obj = context.active_object
        head = curve_ops.find_head_ref(context, exclude=[obj])
        try:
            rec = run_hair_hm_fix_strands(obj, head_obj=head, action=self.action, strength=self.strength)
        except (ValueError, RuntimeError) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Fixed hair normals ({act}) on {n} faces", act=rec["action"], n=rec["affected_faces"]))
        return {"FINISHED"}


class ANGELO_OT_hair_hm_generate_all(bpy.types.Operator):
    bl_idname = "angelo.hair_hm_generate_all"
    bl_label = "Generate All (Hair HM + Live Ring)"
    bl_description = "Generate proxy-free hair normals, multi-channel HM shadow map, Live Ring, 3D light gizmo, and light-reactive cel shader in one step"
    bl_options = {"REGISTER", "UNDO"}

    resolution: EnumProperty(name="Resolution", items=(("256", "256", ""), ("512", "512", ""), ("1024", "1024", "")), default="512")
    normal_mode: EnumProperty(name="Normals", items=NORMAL_MODE_ITEMS, default="HYBRID_ANIME")
    shader_mode: EnumProperty(name="Shader", items=HM_SHADER_ITEMS, default="EEVEE_HM_CEL")
    ring_preset: EnumProperty(name="Ring Preset", items=RING_PRESET_ITEMS, default="DEFAULT")

    @classmethod
    def poll(cls, context):
        return context.active_object is not None and context.active_object.type == "MESH"

    def execute(self, context):
        obj = context.active_object
        head = curve_ops.find_head_ref(context, exclude=[obj])
        pg = getattr(context.window_manager, "angelo_hair_hm", None)
        res = int(pg.resolution if pg is not None else self.resolution)
        nmode = pg.normal_mode if pg is not None else self.normal_mode
        smode = pg.shader_mode if pg is not None else self.shader_mode
        try:
            rec = run_hair_hm_generate_all(
                context, obj, head_obj=head, slot_index=obj.active_material_index,
                resolution=res, normal_mode=nmode, shader_mode=smode, ring_preset=self.ring_preset,
            )
            mat, _ = sops.get_slot_material(obj, obj.active_material_index)
            sync_live_props_from_material(context.window_manager, mat)
        except (ValueError, RuntimeError) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Generated Hair HM + Live Ring on {mat} (light: {lg})", mat=rec["material"], lg=rec["light_gizmo"] or "static"))
        return {"FINISHED"}


class ANGELO_OT_hair_hm_ring_layer(bpy.types.Operator):
    bl_idname = "angelo.hair_hm_ring_layer"
    bl_label = "Edit Hair Ring Layer"
    bl_description = "Add, select, toggle visibility, or remove Live Ring comparison layers"
    bl_options = {"REGISTER", "UNDO"}

    action: StringProperty(default="ADD")
    layer_name: StringProperty(default="")
    preset: EnumProperty(name="Preset", items=RING_PRESET_ITEMS, default="STRONGER")

    @classmethod
    def poll(cls, context):
        return context.active_object is not None and context.active_object.type == "MESH"

    def execute(self, context):
        obj = context.active_object
        try:
            rec = run_hair_hm_update_ring(
                obj, slot_index=obj.active_material_index,
                action=self.action, layer_name=self.layer_name, preset=self.preset,
            )
            mat, _ = sops.get_slot_material(obj, obj.active_material_index)
            sync_live_props_from_material(context.window_manager, mat)
        except (ValueError, RuntimeError) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Ring layer {op}: active '{name}'", op=rec["op"], name=rec["active_ring_layer"]))
        return {"FINISHED"}


class ANGELO_OT_hair_hm_light_gizmo(bpy.types.Operator):
    bl_idname = "angelo.hair_hm_light_gizmo"
    bl_label = "Select / Create HM Light Gizmo"
    bl_description = "Create or select the 3D light direction cone gizmo driving Hair HM shadows and Live Ring"
    bl_options = {"REGISTER", "UNDO"}

    select_gizmo: BoolProperty(name="Select Gizmo", default=True)

    @classmethod
    def poll(cls, context):
        return context.active_object is not None and context.active_object.type == "MESH"

    def execute(self, context):
        obj = context.active_object
        try:
            rec = run_hair_hm_set_light_gizmo(context, obj, slot_index=obj.active_material_index)
        except (ValueError, RuntimeError) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        if self.select_gizmo and rec["light_gizmo"]:
            gizmo = bpy.data.objects.get(rec["light_gizmo"])
            if gizmo is not None:
                for o in context.selected_objects:
                    o.select_set(False)
                gizmo.select_set(True)
                context.view_layer.objects.active = gizmo
        self.report({"INFO"}, rpt_("HM Light Gizmo ready: {name}", name=rec["light_gizmo"]))
        return {"FINISHED"}


class ANGELO_OT_hair_hm_export_maps(bpy.types.Operator):
    bl_idname = "angelo.hair_hm_export_maps"
    bl_label = "Export Hair HM & Ring Maps"
    bl_description = "Export Hair HM Map, grayscale lilToon shadow mask, and Live Ring PNGs with manifest"
    bl_options = {"REGISTER"}

    directory: StringProperty(name="Export Folder", subtype="DIR_PATH", default="")

    @classmethod
    def poll(cls, context):
        return context.active_object is not None and context.active_object.type == "MESH"

    def invoke(self, context, _event):
        if not self.directory:
            context.window_manager.fileselect_add(self)
            return {"RUNNING_MODAL"}
        return self.execute(context)

    def execute(self, context):
        obj = context.active_object
        out_dir = bpy.path.abspath(self.directory) if self.directory else str(Path(bpy.app.tempdir) / f"{obj.name}_hm_maps")
        try:
            rec = run_hair_hm_export_maps(obj, out_dir, slot_index=obj.active_material_index)
        except (ValueError, RuntimeError) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Exported {n} Hair HM maps to {path}", n=len(rec["files"]), path=rec["export_dir"]))
        return {"FINISHED"}


CLASSES = (
    ANGELO_PG_hair_hm_controls,
    ANGELO_OT_hair_hm_normals,
    ANGELO_OT_hair_hm_fix_strands,
    ANGELO_OT_hair_hm_generate_all,
    ANGELO_OT_hair_hm_ring_layer,
    ANGELO_OT_hair_hm_light_gizmo,
    ANGELO_OT_hair_hm_export_maps,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.angelo_hair_hm = bpy.props.PointerProperty(type=ANGELO_PG_hair_hm_controls)


def unregister():
    if hasattr(bpy.types.WindowManager, "angelo_hair_hm"):
        del bpy.types.WindowManager.angelo_hair_hm
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
