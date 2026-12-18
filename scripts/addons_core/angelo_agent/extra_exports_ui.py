# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""File > Export operators for common 3D formats missing from stock Blender 5.x:

* 3MF (.3mf) — 3D Manufacturing Format for modern 3D printing slicers
* COLLADA (.dae) — COLLADA 1.4.1 with materials, skinning, and animation (removed in Blender 5.0)
* AutoCAD DXF (.dxf) — 3D faces, curves, wireframe, and 2D CAD orthographic projections
* X3D (.x3d) — X3D 3.3 with vertex colors, lights, and viewpoints (removed after Blender 4.1)
* MikuMikuDance (.pmx) — PMX 2.0 rigged anime/VTuber binary models with morphs
"""

import os

import bpy
from bpy_extras.io_utils import ExportHelper, ImportHelper

from . import (
    extra_exports_3mf,
    extra_exports_dae,
    extra_exports_dxf,
    extra_exports_pmx,
    extra_exports_x3d,
)
from .ui_text import iface_, rpt_

UNIT_3MF_ITEMS = (
    ("millimeter", "Millimeters (mm)", "Standard 3D printing slicer unit (1 Blender m = 1000 mm)"),  # i18n: Blender EnumProperty items
    ("centimeter", "Centimeters (cm)", "Centimeters (1 Blender m = 100 cm)"),  # i18n: Blender EnumProperty items
    ("meter", "Meters (m)", "Meters (1:1 Blender scale)"),  # i18n: Blender EnumProperty items
    ("inch", "Inches (in)", "Inches"),  # i18n: Blender EnumProperty items
)
UP_AXIS_ITEMS = (
    ("Z_UP", "Z-Up (Blender / Second Life / ROS)", "Keep Z-up orientation"),  # i18n: Blender EnumProperty items
    ("Y_UP", "Y-Up (Maya / SceneKit / Web)", "Convert to Y-up orientation"),  # i18n: Blender EnumProperty items
)
DXF_UNIT_ITEMS = (
    ("MILLIMETERS", "Millimeters", ""),
    ("CENTIMETERS", "Centimeters", ""),
    ("METERS", "Meters", ""),
    ("INCHES", "Inches", ""),
    ("FEET", "Feet", ""),
)
DXF_PROJ_ITEMS = (
    ("3D", "3D (Full Coordinates)", "Preserve 3D coordinates"),  # i18n: Blender EnumProperty items
    ("TOP_XY", "2D Top (XY Plan)", "Flatten onto XY plane for plans / laser cutting"),  # i18n: Blender EnumProperty items
    ("FRONT_XZ", "2D Front (XZ Elevation)", "Flatten onto XZ plane"),  # i18n: Blender EnumProperty items
    ("SIDE_YZ", "2D Side (YZ Elevation)", "Flatten onto YZ plane"),  # i18n: Blender EnumProperty items
)
DXF_ENTITY_ITEMS = (
    ("FACES", "3DFACE (Surfaces)", "Export mesh faces as 3DFACE entities"),  # i18n: Blender EnumProperty items
    ("WIREFRAME", "LINE (Wireframe Edges)", "Export mesh edges as LINE entities"),  # i18n: Blender EnumProperty items
)


class ANGELO_OT_export_3mf(bpy.types.Operator, ExportHelper):
    bl_idname = "angelo.export_3mf"
    bl_label = "Export 3MF (.3mf)"
    bl_description = "Export 3D Manufacturing Format (.3mf) with units, multi-object plates, and material colors"
    bl_options = {'PRESET'}
    filename_ext = ".3mf"
    filter_glob: bpy.props.StringProperty(default="*.3mf", options={'HIDDEN'})

    unit: bpy.props.EnumProperty(name="Unit", items=UNIT_3MF_ITEMS, default="millimeter")
    selection_only: bpy.props.BoolProperty(name="Selected Only", default=False)
    apply_modifiers: bpy.props.BoolProperty(name="Apply Modifiers", default=True)
    export_vertex_colors: bpy.props.BoolProperty(name="Vertex Colors", default=False)
    global_scale: bpy.props.FloatProperty(name="Scale", default=1.0, min=0.0001, max=10000.0)
    shrinkage_pct: bpy.props.FloatProperty(
        name="Casting Shrinkage (%)",
        description="Optional wax-to-metal casting shrinkage compensation (e.g. 2.5% scales export by 1.025x)",
        default=0.0, min=0.0, max=10.0, precision=2,
    )

    def execute(self, context):
        try:
            s = max(0.0, min(0.25, float(self.shrinkage_pct) / 100.0))
            scale_eff = float(self.global_scale) / (1.0 - s)
            rep = extra_exports_3mf.export_3mf(
                context.window, self.filepath, unit=self.unit, selection_only=self.selection_only,
                apply_modifiers=self.apply_modifiers, export_vertex_colors=self.export_vertex_colors,
                global_scale=scale_eff,
            )
        except Exception as err:
            self.report({'ERROR'}, rpt_("3MF export failed: {reason}", reason=str(err)))
            return {'CANCELLED'}
        if not rep.get("verified"):
            self.report({'ERROR'}, rpt_("3MF verification failed for {file}", file=os.path.basename(self.filepath)))
            return {'CANCELLED'}
        st = rep["stats"]
        self.report({'INFO'} if rep.get("verdict") == "clean" else {'WARNING'}, rpt_(
            "Exported 3MF ({file}): {objs} objects, {tris} triangles ({unit})",
            file=os.path.basename(self.filepath), objs=st["objects"], tris=st["triangles"], unit=st["unit"],
        ))
        return {'FINISHED'}


class ANGELO_OT_export_dae(bpy.types.Operator, ExportHelper):
    bl_idname = "angelo.export_dae"
    bl_label = "Export COLLADA (.dae)"
    bl_description = "Export COLLADA 1.4.1 (.dae) with meshes, materials, skeletal skinning, and optional animation"
    bl_options = {'PRESET'}
    filename_ext = ".dae"
    filter_glob: bpy.props.StringProperty(default="*.dae", options={'HIDDEN'})

    selection_only: bpy.props.BoolProperty(name="Selected Only", default=False)
    apply_modifiers: bpy.props.BoolProperty(name="Apply Modifiers", default=True)
    export_armatures: bpy.props.BoolProperty(name="Export Armatures & Skinning", default=True)
    export_animations: bpy.props.BoolProperty(name="Export Animations", default=False)
    up_axis: bpy.props.EnumProperty(name="Up Axis", items=UP_AXIS_ITEMS, default="Z_UP")

    def execute(self, context):
        try:
            rep = extra_exports_dae.export_dae(
                context.window, self.filepath, selection_only=self.selection_only,
                apply_modifiers=self.apply_modifiers, export_armatures=self.export_armatures,
                export_animations=self.export_animations, up_axis=self.up_axis,
            )
        except Exception as err:
            self.report({'ERROR'}, rpt_("COLLADA export failed: {reason}", reason=str(err)))
            return {'CANCELLED'}
        if not rep.get("verified"):
            self.report({'ERROR'}, rpt_("COLLADA verification failed for {file}", file=os.path.basename(self.filepath)))
            return {'CANCELLED'}
        st = rep["stats"]
        self.report({'INFO'} if rep.get("verdict") == "clean" else {'WARNING'}, rpt_(
            "Exported COLLADA ({file}): {geoms} meshes, {ctrls} skins, {anims} animations",
            file=os.path.basename(self.filepath), geoms=st["geometries"], ctrls=st["controllers"], anims=st["animations"],
        ))
        return {'FINISHED'}


class ANGELO_OT_export_dxf(bpy.types.Operator, ExportHelper):
    bl_idname = "angelo.export_dxf"
    bl_label = "Export AutoCAD DXF (.dxf)"
    bl_description = "Export AutoCAD DXF (.dxf) with layered 3D faces, wireframe edges, curves, or 2D CAD projections"
    bl_options = {'PRESET'}
    filename_ext = ".dxf"
    filter_glob: bpy.props.StringProperty(default="*.dxf", options={'HIDDEN'})

    selection_only: bpy.props.BoolProperty(name="Selected Only", default=False)
    apply_modifiers: bpy.props.BoolProperty(name="Apply Modifiers", default=True)
    units: bpy.props.EnumProperty(name="Units", items=DXF_UNIT_ITEMS, default="MILLIMETERS")
    projection: bpy.props.EnumProperty(name="Projection", items=DXF_PROJ_ITEMS, default="3D")
    entity_mode: bpy.props.EnumProperty(name="Mesh Entities", items=DXF_ENTITY_ITEMS, default="FACES")

    def execute(self, context):
        try:
            rep = extra_exports_dxf.export_dxf(
                context.window, self.filepath, selection_only=self.selection_only,
                apply_modifiers=self.apply_modifiers, units=self.units,
                projection=self.projection, entity_mode=self.entity_mode,
            )
        except Exception as err:
            self.report({'ERROR'}, rpt_("DXF export failed: {reason}", reason=str(err)))
            return {'CANCELLED'}
        if not rep.get("verified"):
            self.report({'ERROR'}, rpt_("DXF verification failed for {file}", file=os.path.basename(self.filepath)))
            return {'CANCELLED'}
        st = rep["stats"]
        self.report({'INFO'} if rep.get("verdict") == "clean" else {'WARNING'}, rpt_(
            "Exported DXF ({file}): {faces} faces, {lines} lines, {polys} polylines",
            file=os.path.basename(self.filepath), faces=st["faces"], lines=st["lines"], polys=st["polylines"],
        ))
        return {'FINISHED'}


class ANGELO_OT_export_x3d(bpy.types.Operator, ExportHelper):
    bl_idname = "angelo.export_x3d"
    bl_label = "Export X3D (.x3d)"
    bl_description = "Export X3D 3.3 (.x3d) with materials, vertex colors, lights, and viewpoints"
    bl_options = {'PRESET'}
    filename_ext = ".x3d"
    filter_glob: bpy.props.StringProperty(default="*.x3d", options={'HIDDEN'})

    selection_only: bpy.props.BoolProperty(name="Selected Only", default=False)
    apply_modifiers: bpy.props.BoolProperty(name="Apply Modifiers", default=True)
    y_up: bpy.props.BoolProperty(name="Convert to Y-Up", default=True)
    export_vertex_colors: bpy.props.BoolProperty(name="Vertex Colors", default=True)
    export_lights: bpy.props.BoolProperty(name="Export Lights", default=True)
    export_cameras: bpy.props.BoolProperty(name="Export Cameras", default=True)

    def execute(self, context):
        try:
            rep = extra_exports_x3d.export_x3d(
                context.window, self.filepath, selection_only=self.selection_only,
                apply_modifiers=self.apply_modifiers, y_up=self.y_up,
                export_vertex_colors=self.export_vertex_colors,
                export_lights=self.export_lights, export_cameras=self.export_cameras,
            )
        except Exception as err:
            self.report({'ERROR'}, rpt_("X3D export failed: {reason}", reason=str(err)))
            return {'CANCELLED'}
        if not rep.get("verified"):
            self.report({'ERROR'}, rpt_("X3D verification failed for {file}", file=os.path.basename(self.filepath)))
            return {'CANCELLED'}
        st = rep["stats"]
        self.report({'INFO'} if rep.get("verdict") == "clean" else {'WARNING'}, rpt_(
            "Exported X3D ({file}): {shapes} shapes, {verts} vertices",
            file=os.path.basename(self.filepath), shapes=st["shapes"], verts=st["vertices"],
        ))
        return {'FINISHED'}


class ANGELO_OT_export_pmx(bpy.types.Operator, ExportHelper):
    bl_idname = "angelo.export_pmx"
    bl_label = "Export MikuMikuDance (.pmx)"
    bl_description = "Export PMX 2.0 (.pmx) binary model with MMD skeleton, skinning, materials, and shape-key morphs"
    bl_options = {'PRESET'}
    filename_ext = ".pmx"
    filter_glob: bpy.props.StringProperty(default="*.pmx", options={'HIDDEN'})

    selection_only: bpy.props.BoolProperty(name="Selected Only", default=False)
    mmd_scale: bpy.props.FloatProperty(name="MMD Scale", default=12.5, min=0.01, max=100.0)
    export_morphs: bpy.props.BoolProperty(name="Export Shape Key Morphs", default=True)
    map_japanese_bones: bpy.props.BoolProperty(name="Map Standard Japanese Bone Names", default=True)

    def execute(self, context):
        try:
            rep = extra_exports_pmx.export_pmx(
                context.window, self.filepath, selection_only=self.selection_only,
                mmd_scale=self.mmd_scale, export_morphs=self.export_morphs,
                map_japanese_bones=self.map_japanese_bones,
            )
        except Exception as err:
            self.report({'ERROR'}, rpt_("PMX export failed: {reason}", reason=str(err)))
            return {'CANCELLED'}
        if not rep.get("verified"):
            self.report({'ERROR'}, rpt_("PMX verification failed for {file}", file=os.path.basename(self.filepath)))
            return {'CANCELLED'}
        st = rep["stats"]
        self.report({'INFO'} if rep.get("verdict") == "clean" else {'WARNING'}, rpt_(
            "Exported PMX ({file}): {verts} vertices, {bones} bones, {morphs} morphs",
            file=os.path.basename(self.filepath), verts=st["vertices"], bones=st["bones"], morphs=st["morphs"],
        ))
        return {'FINISHED'}


class ANGELO_OT_export_casting_stl(bpy.types.Operator, ExportHelper):
    bl_idname = "angelo.export_casting_stl"
    bl_label = "Export Casting STL (.stl)"
    bl_description = "Export millimeter binary STL with optional wax-to-metal casting shrinkage compensation"
    bl_options = {'PRESET'}
    filename_ext = ".stl"
    filter_glob: bpy.props.StringProperty(default="*.stl", options={'HIDDEN'})

    selection_only: bpy.props.BoolProperty(name="Selected Only", default=False)
    shrinkage_pct: bpy.props.FloatProperty(
        name="Casting Shrinkage (%)",
        description="Wax-to-metal shrinkage compensation using exact 1/(1-s) linear scaling",
        default=2.5, min=0.0, max=10.0, precision=2,
    )
    boolean_union_metals: bpy.props.BoolProperty(name="Union Overlapping Shells", default=True)

    def execute(self, context):
        from . import jewelry_preflight_ops as jpre
        targets = [o for o in context.selected_objects if o.type == "MESH"] if self.selection_only else None
        try:
            rep = jpre.export_casting_mesh(
                context.window, context.scene, targets, self.filepath, fmt="STL",
                shrinkage_pct=float(self.shrinkage_pct), boolean_union_metals=bool(self.boolean_union_metals),
            )
        except Exception as err:
            self.report({'ERROR'}, rpt_("Casting STL export failed: {reason}", reason=str(err)))
            return {'CANCELLED'}
        self.report({'INFO'}, rpt_(
            "Exported Casting STL ({file}): {tris} triangles ({shrink:.2f}% shrinkage)",
            file=os.path.basename(self.filepath), tris=rep["triangles"], shrink=rep["shrinkage_pct"],
        ))
        return {'FINISHED'}


class ANGELO_OT_import_cad(bpy.types.Operator, ImportHelper):
    bl_idname = "angelo.import_cad"
    bl_label = "Import Rhino / CAD (.3dm, .step, .iges, .dxf)"
    bl_description = "Import Rhino OpenNURBS .3dm (v2-v8), STEP, IGES, or DXF geometry with live dimension calipers"
    bl_options = {'REGISTER', 'UNDO'}
    filename_ext = ".3dm"
    filter_glob: bpy.props.StringProperty(default="*.3dm;*.stp;*.step;*.igs;*.iges;*.dxf", options={'HIDDEN'})

    unit_scale_m: bpy.props.FloatProperty(name="Unit Scale (m)", default=0.001, min=0.00001, max=100.0, precision=4)
    tessellation_segments: bpy.props.IntProperty(name="Curve/NURBS Segments", default=32, min=8, max=128)
    create_live_dimensions: bpy.props.BoolProperty(name="Create Live Calipers", default=True)

    def execute(self, context):
        from .cad_import_ops import apply_cad_import_ops
        stem = os.path.splitext(os.path.basename(self.filepath))[0] or "CAD_Import"
        try:
            apply_cad_import_ops(context, {"parameters": {
                "filepath": self.filepath, "format": "AUTO", "object_name": stem,
                "unit_scale_m": float(self.unit_scale_m),
                "tessellation_segments": int(self.tessellation_segments),
                "create_live_dimensions": bool(self.create_live_dimensions),
            }})
        except Exception as err:
            self.report({'ERROR'}, rpt_("CAD import failed: {reason}", reason=str(err)))
            return {'CANCELLED'}
        self.report({'INFO'}, rpt_("Imported CAD model '{name}'.", name=stem))
        return {'FINISHED'}


def draw_export_menu(self, context):
    layout = self.layout
    layout.operator(ANGELO_OT_export_3mf.bl_idname, text=iface_("3MF (.3mf)"), translate=False)
    layout.operator(ANGELO_OT_export_casting_stl.bl_idname, text=iface_("Casting STL (.stl)"), translate=False)
    layout.operator(ANGELO_OT_export_dae.bl_idname, text=iface_("COLLADA (.dae)"), translate=False)
    layout.operator(ANGELO_OT_export_dxf.bl_idname, text=iface_("AutoCAD DXF (.dxf)"), translate=False)
    layout.operator(ANGELO_OT_export_x3d.bl_idname, text=iface_("X3D (.x3d)"), translate=False)
    layout.operator(ANGELO_OT_export_pmx.bl_idname, text=iface_("MikuMikuDance (.pmx)"), translate=False)


def draw_import_menu(self, context):
    self.layout.operator(ANGELO_OT_import_cad.bl_idname, text=iface_("Rhino / CAD (.3dm, .step, .iges, .dxf)"), translate=False)


CLASSES = (
    ANGELO_OT_export_3mf,
    ANGELO_OT_export_casting_stl,
    ANGELO_OT_import_cad,
    ANGELO_OT_export_dae,
    ANGELO_OT_export_dxf,
    ANGELO_OT_export_x3d,
    ANGELO_OT_export_pmx,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_file_export.append(draw_export_menu)
    bpy.types.TOPBAR_MT_file_import.append(draw_import_menu)


def unregister():
    for mt, fn in ((bpy.types.TOPBAR_MT_file_import, draw_import_menu),
                   (bpy.types.TOPBAR_MT_file_export, draw_export_menu)):
        try:
            mt.remove(fn)
        except ValueError:
            pass
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
