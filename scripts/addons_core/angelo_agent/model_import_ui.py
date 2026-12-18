# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MikuMikuDance PMX model and VMD/VPD motion import & bake-to-VMD export operators.

Exposed under File > Import, File > Export, View3D Angelo menu, Studio Command Palette,
F3 search, and 3D Viewport / Timeline / Dope Sheet / NLA / Outliner drag-and-drop.
"""

import os

import bpy
from bpy_extras.io_utils import ExportHelper, ImportHelper

from . import pmx_import, vmd_import
from .ui_text import iface_, list_join, n_, plural_, rpt_

NOT_CARRIED = {
    "bone_morphs": n_("bone morphs"), "uv_morphs": n_("UV morphs"), "material_morphs": n_("material morphs"),
    "flip_morphs": n_("flip morphs"), "impulse_morphs": n_("impulse morphs"),
    "empty_group_morphs": n_("empty group morphs"), "extra_uvs": n_("extra UV sets"),
    "ik_limits": n_("unapplied IK angle limits"),
    "inherited_motion": n_("unapplied inherited motion"),
    "inherited_motion_clamped": n_("inherited motion ratios over 100% (clamped to 100%)"),
    "invalid_faces_cleaned": n_("duplicate or degenerate faces removed during validation"),
    "sdef_qdef_vertices": n_("SDEF and QDEF skinning (made linear)"), "rigid_bodies": n_("rigid bodies"),
    "joints": n_("joints"), "soft_bodies": n_("soft bodies"),
}


class ANGELO_OT_import_pmx(bpy.types.Operator, ImportHelper):
    bl_idname = "angelo.import_pmx"
    bl_label = "Import MikuMikuDance (.pmx)"
    bl_description = ("Import a MikuMikuDance model: mesh, materials, armature with IK limits & inherited motion, "
                      "weights and morphs as shape keys")
    bl_options = {'REGISTER', 'UNDO', 'PRESET'}
    filename_ext = ".pmx"
    filter_glob: bpy.props.StringProperty(default="*.pmx", options={'HIDDEN'})
    scale: bpy.props.FloatProperty(name="Scale", default=pmx_import.DEFAULT_SCALE, min=0.0001, max=100.0,
                                   description="Metres per MMD unit (0.08: one unit is about 8 cm)")
    english: bpy.props.BoolProperty(name="English Names", default=False,
                                    description="Name bones, morphs and materials by their English names where the "
                                                "file has them")

    def invoke(self, context, event):
        if self.properties.is_property_set("filepath"):
            return self.execute(context)
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        if context.mode != 'OBJECT' and bpy.ops.object.mode_set.poll():
            bpy.ops.object.mode_set(mode='OBJECT')
        try:
            result = pmx_import.import_file(context, self.filepath, scale=self.scale, english=self.english)
        except pmx_import.PmxImportError as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        for obj in context.view_layer.objects:
            obj.select_set(False)
        armature = bpy.data.objects.get(result["armature"])
        mesh = bpy.data.objects.get(result["mesh"])
        for obj in (mesh, armature):
            if obj is not None and obj.name in context.view_layer.objects:
                obj.select_set(True)
        if armature is not None and armature.name in context.view_layer.objects:
            context.view_layer.objects.active = armature
        counts = (plural_(result["vertices"], "{count} vertex", "{count} vertices"),
                  plural_(result["bones"], "{count} bone", "{count} bones"),
                  plural_(result["shape_keys"], "{count} shape key", "{count} shape keys"))
        self.report({'INFO'}, rpt_("Imported {name}: {counts}", name=result["mesh"], counts=list_join(counts)))
        left = [iface_(NOT_CARRIED.get(key, key)) for key, count in sorted(result["not_carried"].items()) if count]
        if left:
            self.report({'WARNING'}, rpt_("Not carried over: {what}", what=list_join(left)))
        if result["missing_textures"]:
            self.report({'WARNING'}, plural_(len(result["missing_textures"]),
                                             "{count} texture wasn't found next to the file",
                                             "{count} textures weren't found next to the file"))
        return {'FINISHED'}


class ANGELO_FH_pmx(bpy.types.FileHandler):
    bl_idname = "ANGELO_FH_pmx"
    bl_label = "MikuMikuDance Model"
    bl_import_operator = ANGELO_OT_import_pmx.bl_idname
    bl_file_extensions = ".pmx"

    @classmethod
    def poll_drop(cls, context):
        return bool(context.area and context.area.type in {'VIEW_3D', 'OUTLINER'})


class ANGELO_OT_import_vmd(bpy.types.Operator, ImportHelper):
    bl_idname = "angelo.import_vmd"
    bl_label = "Import MikuMikuDance Motion (.vmd, .vpd)"
    bl_description = ("Import MikuMikuDance motion (.vmd) or pose (.vpd) for bones, facial/lip morphs, IK switches, "
                      "and orbit camera with non-destructive action stashing and Time Editor layering")
    bl_options = {'REGISTER', 'UNDO', 'PRESET'}
    filename_ext = ".vmd"
    filter_glob: bpy.props.StringProperty(default="*.vmd;*.vpd", options={'HIDDEN'})
    scale: bpy.props.FloatProperty(name="Scale (0 = Auto)", default=0.0, min=0.0, max=100.0,
                                   description="Metres per MMD unit; 0 reuses the imported PMX model's scale or 0.08")
    frame_offset: bpy.props.IntProperty(name="Start Frame", default=1,
                                        description="Scene frame mapped to VMD frame 0")
    fps_mode: bpy.props.EnumProperty(
        name="Frame Rate",
        items=(
            ('RAW_FRAMES', "1:1 Frames", "Map each VMD frame directly to one scene frame"),
            ('RESAMPLE', "Match Scene FPS", "Scale 30 fps VMD timing to preserve real-time duration at scene FPS"),
            ('SET_30FPS', "Set Scene to 30 fps", "Switch the scene frame rate to 30 fps for native MMD playback"),
        ),
        default='RAW_FRAMES',
    )
    import_bones: bpy.props.BoolProperty(name="Import Bone Motion", default=True)
    import_morphs: bpy.props.BoolProperty(name="Import Facial / Lip Morphs", default=True)
    import_camera: bpy.props.BoolProperty(name="Import Camera Motion", default=True)
    layer_in_time_editor: bpy.props.BoolProperty(
        name="Layer in Time Editor",
        default=True,
        description="Combine body, face/lip, and camera clips into a synchronized Blender 5.3 Slotted Action",
    )

    def invoke(self, context, event):
        if self.properties.is_property_set("filepath"):
            return self.execute(context)
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        try:
            result = vmd_import.import_vmd_file(
                context,
                self.filepath,
                scale=self.scale if self.scale > 0.0 else None,
                frame_offset=self.frame_offset,
                fps_mode=self.fps_mode,
                import_bones=self.import_bones,
                import_morphs=self.import_morphs,
                import_camera=self.import_camera,
                layer_in_time_editor=self.layer_in_time_editor,
            )
        except (vmd_import.VmdImportError, ValueError, RuntimeError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        parts = [
            plural_(result["bones_matched"], "{count} bone track", "{count} bone tracks"),
            plural_(result["morphs_matched"], "{count} morph track", "{count} morph tracks"),
        ]
        if result["camera_keys"]:
            parts.append(plural_(result["camera_keys"], "{count} camera key", "{count} camera keys"))
        if result.get("ik_keys"):
            parts.append(plural_(result["ik_keys"], "{count} IK key", "{count} IK keys"))
        self.report({'INFO'}, rpt_(
            "Imported MMD motion ({file}): {summary}",
            file=os.path.basename(self.filepath),
            summary=list_join(parts),
        ))
        unmatched_bones = result.get("bones_unmatched_count", 0)
        unmatched_morphs = result.get("morphs_unmatched_count", 0)
        if unmatched_bones:
            sample = list_join(result.get("bones_unmatched", ())[:5])
            self.report({'WARNING'}, plural_(
                unmatched_bones,
                "{count} bone track did not match ({sample})",
                "{count} bone tracks did not match ({sample})",
                sample=sample,
            ))
        if unmatched_morphs:
            sample = list_join(result.get("morphs_unmatched", ())[:5])
            self.report({'WARNING'}, plural_(
                unmatched_morphs,
                "{count} morph track did not match ({sample})",
                "{count} morph tracks did not match ({sample})",
                sample=sample,
            ))
        if result["bones_matched"] == 0 and result["morphs_matched"] == 0 and result["camera_keys"] == 0 and result.get("ik_keys", 0) == 0:
            self.report({'WARNING'}, rpt_("No matching armature, shape keys, or camera tracks were applied"))
        return {'FINISHED'}


class ANGELO_FH_vmd(bpy.types.FileHandler):
    bl_idname = "ANGELO_FH_vmd"
    bl_label = "MikuMikuDance Motion"
    bl_import_operator = ANGELO_OT_import_vmd.bl_idname
    bl_file_extensions = ".vmd;.vpd"  # i18n: file extensions

    @classmethod
    def poll_drop(cls, context):
        return bool(context.area and context.area.type in {'VIEW_3D', 'DOPESHEET_EDITOR', 'NLA_EDITOR', 'OUTLINER'})


class ANGELO_OT_export_vmd(bpy.types.Operator, ExportHelper):
    bl_idname = "angelo.export_vmd"
    bl_label = "Export MikuMikuDance Motion (.vmd)"
    bl_description = "Bake evaluated armature poses (including IK, layers, and Time Editor clips), IK states, and morphs to VMD"
    bl_options = {'PRESET'}
    filename_ext = ".vmd"
    filter_glob: bpy.props.StringProperty(default="*.vmd", options={'HIDDEN'})

    use_scene_range: bpy.props.BoolProperty(
        name="Use Scene Frame Range",
        default=True,
        description="Bake from Scene Start Frame to Scene End Frame instead of custom Start/End frames",
    )
    frame_start: bpy.props.IntProperty(name="Start Frame", default=1,
                                       description="First frame to bake when Use Scene Frame Range is off")
    frame_end: bpy.props.IntProperty(name="End Frame", default=250,
                                     description="Last frame to bake when Use Scene Frame Range is off")
    frame_step: bpy.props.IntProperty(name="Frame Step", default=1, min=1, max=60)
    fps_mode: bpy.props.EnumProperty(
        name="Frame Rate",
        items=(
            ('RAW_FRAMES', "1:1 Frames", "Write each scene frame index directly as a VMD frame"),
            ('RESAMPLE', "Convert to 30 fps", "Rescale scene frame numbers into 30 fps VMD time"),
        ),
        default='RAW_FRAMES',
    )
    scale: bpy.props.FloatProperty(name="Scale (0 = Auto)", default=0.0, min=0.0, max=100.0)
    export_morphs: bpy.props.BoolProperty(name="Export Shape Key Morphs", default=True)
    export_ik_states: bpy.props.BoolProperty(name="Export IK On/Off Switches", default=True)
    map_japanese_bones: bpy.props.BoolProperty(name="Map Standard Japanese Bone Names", default=True)

    def invoke(self, context, event):
        if not self.properties.is_property_set("frame_start"):
            self.frame_start = int(context.scene.frame_start)
        if not self.properties.is_property_set("frame_end"):
            self.frame_end = int(context.scene.frame_end)
        return super().invoke(context, event)

    def execute(self, context):
        f0 = int(context.scene.frame_start) if self.use_scene_range else int(self.frame_start)
        f1 = int(context.scene.frame_end) if self.use_scene_range else int(self.frame_end)
        try:
            rep = vmd_import.export_vmd_file(
                context,
                self.filepath,
                frame_start=f0,
                frame_end=f1,
                frame_step=self.frame_step,
                scale=self.scale if self.scale > 0.0 else None,
                fps_mode=self.fps_mode,
                export_morphs=self.export_morphs,
                export_ik_states=self.export_ik_states,
                map_japanese_bones=self.map_japanese_bones,
            )
        except Exception as err:
            self.report({'ERROR'}, rpt_("VMD export failed: {reason}", reason=str(err)))
            return {'CANCELLED'}
        if not rep.get("verified"):
            reason = rep.get("error") or rpt_("invalid output")
            self.report({'ERROR'}, rpt_("VMD verification failed for {file}: {reason}",
                                        file=os.path.basename(self.filepath), reason=reason))
            return {'CANCELLED'}
        st = rep["stats"]
        self.report({'INFO'}, rpt_(
            "Exported VMD ({file}): {bones} bone keys, {morphs} morph keys",
            file=os.path.basename(self.filepath),
            bones=st.get("bone_keys", 0),
            morphs=st.get("morph_keys", 0),
        ))
        return {'FINISHED'}


def draw_import_menu(self, context):
    layout = self.layout
    layout.operator(ANGELO_OT_import_pmx.bl_idname, text=iface_("MikuMikuDance Model (.pmx)"), translate=False)
    layout.operator(ANGELO_OT_import_vmd.bl_idname, text=iface_("MikuMikuDance Motion (.vmd, .vpd)"), translate=False)


def draw_export_menu(self, context):
    self.layout.operator(ANGELO_OT_export_vmd.bl_idname, text=iface_("MikuMikuDance Motion (.vmd)"), translate=False)


CLASSES = (
    ANGELO_OT_import_pmx,
    ANGELO_FH_pmx,
    ANGELO_OT_import_vmd,
    ANGELO_FH_vmd,
    ANGELO_OT_export_vmd,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_file_import.append(draw_import_menu)
    bpy.types.TOPBAR_MT_file_export.append(draw_export_menu)


def unregister():
    for mt, fn in ((bpy.types.TOPBAR_MT_file_import, draw_import_menu),
                   (bpy.types.TOPBAR_MT_file_export, draw_export_menu)):
        try:
            mt.remove(fn)
        except ValueError:
            pass
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
