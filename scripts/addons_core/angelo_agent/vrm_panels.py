# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""3D Viewport 'VRM' sidebar panel and Material Properties 'VRM MToon' panel."""

import bpy

from . import vrm_export
from .ui_text import iface_
from .vrm_spec import HUMANOID_BONE_NAMES, HUMANOID_REQUIRED, required_humanoid_bones

_ALL_OPTIONAL_BODY = (
    "chest", "upperChest", "neck", "leftShoulder", "rightShoulder",
    "leftToes", "rightToes", "leftEye", "rightEye", "jaw",
)
_FINGER_BONES = tuple(
    b for b in HUMANOID_BONE_NAMES if b not in set(HUMANOID_REQUIRED) and b not in set(_ALL_OPTIONAL_BODY)
)


class ANGELO_PT_vrm_export(bpy.types.Panel):
    bl_label = "VRM Avatar Export"
    bl_idname = "ANGELO_PT_vrm_export"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "VRM"

    def draw(self, context):
        layout = self.layout
        arm = vrm_export.find_target_armature(context)
        if arm is None:
            layout.label(text=iface_("Select or add a humanoid armature."), icon='ARMATURE_DATA', translate=False)
            layout.operator("angelo.import_vrm", text=iface_("Import VRM (.vrm)"), icon='IMPORT', translate=False)
            layout.operator("angelo.export_vrm", text=iface_("Export VRM (.vrm)"), icon='EXPORT', translate=False)
            return

        cfg = arm.data.angelo_vrm
        layout.label(text=iface_("Armature: {name}", name=arm.name), icon='ARMATURE_DATA', translate=False)
        layout.prop(cfg, "spec_version")

        row = layout.row(align=True)
        row.operator("angelo.vrm_auto_setup", text=iface_("Auto-Setup"), icon='AUTO', translate=False)
        row.operator("angelo.vrm_validate", text=iface_("Validate"), icon='CHECKMARK', translate=False)

        exp_row = layout.row(align=True)
        exp_row.scale_y = 1.25
        exp_row.operator("angelo.import_vrm", text=iface_("Import VRM"), icon='IMPORT', translate=False)
        exp_row.operator("angelo.export_vrm", text=iface_("Export VRM (.vrm)"), icon='EXPORT', translate=False)
        layout.operator("angelo.export_vrma", text=iface_("Export VRM Animation (.vrma)"), icon='ACTION', translate=False)
        from . import vrm_sandbox
        st = vrm_sandbox.sandbox_status()
        sb_box = layout.box()
        sb_box.label(text=iface_("Live VTuber & MoCap"), icon='OUTLINER_OB_ARMATURE', translate=False)
        sb_row = sb_box.row(align=True)
        if st["active"]:
            op_stop = sb_row.operator("angelo.vrm_sandbox_toggle", text=iface_("Stop ({src})", src=st["source"]),
                                      icon='PAUSE', translate=False)
            op_stop.stop_only = True
        else:
            op_sb = sb_row.operator("angelo.vrm_sandbox_toggle", text=iface_("SpringBone Preview"),
                                    icon='PLAY', translate=False)
            op_sb.use_webcam = False
            op_sb.mocap_source = "none"
        op_cam = sb_row.operator("angelo.vrm_sandbox_toggle", text=iface_("Webcam"), icon='CAMERA_DATA', translate=False)
        op_cam.use_webcam = True
        op_cam.mocap_source = "auto"
        stream_row = sb_box.row(align=True)
        for src_id, lbl in (("vmc", "VMC"), ("rokoko", "Rokoko"), ("openseeface_udp", "OpenSeeFace"),  # i18n: protocol names
                            ("livelink", "Live Link"), ("ifacialmocap", "iFacial")):  # i18n: protocol names
            op_s = stream_row.operator("angelo.vrm_sandbox_toggle", text=lbl, translate=False)
            op_s.use_webcam = False
            op_s.mocap_source = src_id
        if st["active"]:
            if st["last_error"]:
                sb_box.label(text=iface_("Error: {err}", err=st["last_error"][:80]), icon='ERROR', translate=False)
            elif st["endpoint"]:
                sb_box.label(
                    text=iface_("Active: {ep} · {n} frames", ep=st["endpoint"], n=st["packets"]),
                    icon='CHECKMARK' if st["packets"] > 0 else 'INFO', translate=False,
                )
        layout.operator("angelo.face_audio_lipsync", text=iface_("Audio Lip-Sync (WAV/VSE)"), icon='SPEAKER', translate=False)
        op_jig = layout.operator("angelo.animator_pack_card", text=iface_("Body Jiggle (Breast & Butt)"), icon='PHYSICS', translate=False)
        op_jig.target_tab = "jiggle"

        rep = vrm_export.last_validation(arm.name)
        if rep is not None:
            vbox = layout.box()
            c = rep["counts"]
            icon = 'CHECKMARK' if rep["verdict"] == "clean" else ('ERROR' if not rep["valid"] else 'INFO')
            vbox.label(text=iface_("Validation: {e} errors, {w} warnings", e=c["error"], w=c["warn"]),
                       icon=icon, translate=False)
            for item in rep["findings"][:6]:
                ic = 'CANCEL' if item["severity"] == "error" else ('ERROR' if item["severity"] == "warn" else 'INFO')
                vbox.label(text=item["message"][:72], icon=ic, translate=False)

        from . import vrm_ui
        tele = vrm_ui.last_export_telemetry(arm.name)
        if tele and isinstance(tele.get("decoded_budget"), dict):
            db = tele["decoded_budget"]
            anim_mb = (db.get("animation_memory") or {}).get("decoded_mb", 0.0)
            tbox = layout.box()
            tbox.label(
                text=iface_("Last Export: {tris} tris · {anim} MiB anim · #{sha}",
                            tris=int(db.get("triangles", 0)), anim=anim_mb,
                            sha=str(tele.get("artifact_sha256") or "")[:8]),
                icon='INFO', translate=False,
            )

        _draw_meta(layout, cfg)
        _draw_humanoid(layout, cfg, arm)
        _draw_expressions(layout, cfg)
        _draw_first_person(layout, cfg)
        _draw_springs(layout, cfg, arm)


def _draw_meta(layout, cfg):
    box = layout.box()
    box.prop(cfg, "show_meta", icon='TRIA_DOWN' if cfg.show_meta else 'TRIA_RIGHT', emboss=False)
    if not cfg.show_meta:
        return
    col = box.column(align=True)
    col.use_property_split = True
    col.prop(cfg, "model_name")
    col.prop(cfg, "version")
    col.prop(cfg, "authors")
    col.prop(cfg, "copyright_info")
    col.prop(cfg, "contact_info")
    col.prop(cfg, "thumbnail")
    col.prop(cfg, "avatar_permission")
    col.prop(cfg, "commercial_usage")
    if cfg.spec_version == "1.0":
        col.prop(cfg, "license_url")
        col.prop(cfg, "credit_notation")
        col.prop(cfg, "modification")
        col.prop(cfg, "allow_redistribution")
    else:
        col.prop(cfg, "vrm0_license_name")
    col.prop(cfg, "allow_violent")
    col.prop(cfg, "allow_sexual")


def _draw_humanoid(layout, cfg, arm):
    box = layout.box()
    req_bones = required_humanoid_bones(cfg.spec_version)
    opt_bones = tuple(b for b in _ALL_OPTIONAL_BODY if b not in set(req_bones))
    mapped_req = sum(1 for b in req_bones if getattr(cfg.humanoid, b, ""))
    row = box.row(align=True)
    row.prop(cfg, "show_humanoid", icon='TRIA_DOWN' if cfg.show_humanoid else 'TRIA_RIGHT', emboss=False)
    row.label(text=f"{mapped_req}/{len(req_bones)}", translate=False)
    if not cfg.show_humanoid:
        return
    col = box.column(align=True)
    col.use_property_split = True
    for b in req_bones:
        col.prop_search(cfg.humanoid, b, arm.data, "bones", text=b)
    box.prop(cfg, "show_optional_bones", icon='TRIA_DOWN' if cfg.show_optional_bones else 'TRIA_RIGHT', emboss=False)
    if cfg.show_optional_bones:
        ocol = box.column(align=True)
        ocol.use_property_split = True
        for b in opt_bones:
            ocol.prop_search(cfg.humanoid, b, arm.data, "bones", text=b)
    box.prop(cfg, "show_finger_bones", icon='TRIA_DOWN' if cfg.show_finger_bones else 'TRIA_RIGHT', emboss=False)
    if cfg.show_finger_bones:
        fcol = box.column(align=True)
        fcol.use_property_split = True
        for b in _FINGER_BONES:
            fcol.prop_search(cfg.humanoid, b, arm.data, "bones", text=b)


def _draw_expressions(layout, cfg):
    box = layout.box()
    row = box.row(align=True)
    row.prop(cfg, "show_expressions", icon='TRIA_DOWN' if cfg.show_expressions else 'TRIA_RIGHT', emboss=False)
    row.operator("angelo.vrm_list_op", text="", icon='ADD', emboss=False).action = "ADD_EXPR"
    if not cfg.show_expressions:
        return
    for ei, ex in enumerate(cfg.expressions):
        erow = box.row(align=True)
        erow.prop(ex, "expanded", icon='TRIA_DOWN' if ex.expanded else 'TRIA_RIGHT', text="", emboss=False)
        erow.prop(ex, "name", text="")
        erow.label(text=f"({len(ex.binds)})", translate=False)
        op_d = erow.operator("angelo.vrm_list_op", text="", icon='X', emboss=False)
        op_d.action, op_d.index = "DEL_EXPR", ei
        if ex.expanded:
            sub = box.box()
            sub.prop(ex, "is_binary")
            if cfg.spec_version == "1.0":
                sub.prop(ex, "override_blink")
                sub.prop(ex, "override_look_at")
                sub.prop(ex, "override_mouth")
            for bi, bnd in enumerate(ex.binds):
                brow = sub.row(align=True)
                brow.prop(bnd, "mesh_name", text="")
                brow.prop(bnd, "shape_key", text="")
                brow.prop(bnd, "weight", text="", slider=True)
                op_bd = brow.operator("angelo.vrm_list_op", text="", icon='X', emboss=False)
                op_bd.action, op_bd.index, op_bd.sub_index = "DEL_BIND", ei, bi
            op_ba = sub.operator("angelo.vrm_list_op", text=iface_("Add Shape Key Bind"), icon='ADD', translate=False)
            op_ba.action, op_ba.index = "ADD_BIND", ei


def _draw_first_person(layout, cfg):
    box = layout.box()
    box.prop(cfg, "show_first_person", icon='TRIA_DOWN' if cfg.show_first_person else 'TRIA_RIGHT', emboss=False)
    if not cfg.show_first_person:
        return
    col = box.column(align=True)
    col.use_property_split = True
    col.prop(cfg, "look_at_type")
    col.prop(cfg, "first_person_offset")
    col.prop(cfg, "look_at_h_inner")
    col.prop(cfg, "look_at_h_outer")
    col.prop(cfg, "look_at_v_down")
    col.prop(cfg, "look_at_v_up")
    for item in cfg.first_person_meshes:
        mrow = box.row(align=True)
        mrow.label(text=item.mesh_name, translate=False)
        mrow.prop(item, "annotation", text="")


def _draw_springs(layout, cfg, arm):
    box = layout.box()
    row = box.row(align=True)
    row.prop(cfg, "show_springs", icon='TRIA_DOWN' if cfg.show_springs else 'TRIA_RIGHT', emboss=False)
    row.operator("angelo.vrm_list_op", text="", icon='ADD', emboss=False).action = "ADD_SPRING"
    if not cfg.show_springs:
        return
    for si, sp in enumerate(cfg.springs):
        sbox = box.box()
        srow = sbox.row(align=True)
        srow.prop(sp, "name", text="")
        op_sd = srow.operator("angelo.vrm_list_op", text="", icon='X', emboss=False)
        op_sd.action, op_sd.index = "DEL_SPRING", si
        sbox.prop_search(sp, "root_bone", arm.data, "bones")
        sbox.prop_search(sp, "center_bone", arm.data, "bones")
        sbox.prop(sp, "stiffness")
        sbox.prop(sp, "drag_force")
        sbox.prop(sp, "gravity_power")
        sbox.prop(sp, "gravity_dir")
        sbox.prop(sp, "hit_radius")
        sbox.prop(sp, "collider_groups")
    crow = box.row(align=True)
    crow.label(text=iface_("Colliders ({n})", n=len(cfg.colliders)), translate=False)
    crow.operator("angelo.vrm_list_op", text="", icon='ADD', emboss=False).action = "ADD_COLLIDER"
    for ci, col_item in enumerate(cfg.colliders):
        cbox = box.box()
        ch = cbox.row(align=True)
        ch.prop(col_item, "group", text="")
        ch.prop(col_item, "shape", text="")
        op_cd = ch.operator("angelo.vrm_list_op", text="", icon='X', emboss=False)
        op_cd.action, op_cd.index = "DEL_COLLIDER", ci
        cbox.prop_search(col_item, "bone", arm.data, "bones")
        cbox.prop(col_item, "radius")
        cbox.prop(col_item, "offset")
        if col_item.shape == "capsule":
            cbox.prop(col_item, "tail")


class ANGELO_PT_vrm_mtoon_material(bpy.types.Panel):
    bl_label = "VRM MToon"
    bl_idname = "ANGELO_PT_vrm_mtoon_material"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "material"

    @classmethod
    def poll(cls, context):
        return getattr(context, "material", None) is not None

    def draw(self, context):
        layout = self.layout
        cfg = context.material.angelo_vrm_mtoon
        layout.operator("angelo.vrm_make_mtoon", text=iface_("Setup MToon Shader"), icon='SHADING_RENDERED', translate=False)
        layout.prop(cfg, "use_custom")
        if not cfg.use_custom:
            layout.label(text=iface_("Auto-extracts MToon from Angelo Toon / Principled nodes."), translate=False)
            return
        col = layout.column(align=True)
        col.use_property_split = True
        col.prop(cfg, "enabled")
        col.prop(cfg, "unlit")
        if cfg.enabled and not cfg.unlit:
            for p in ("shade_color", "shade_texture", "shading_shift", "shading_toony", "gi_equalization"):
                col.prop(cfg, p)
            col.separator()
            for p in ("rim_color", "rim_fresnel_power", "rim_lift", "rim_lighting_mix", "rim_texture", "matcap_color", "matcap_texture"):
                col.prop(cfg, p)
            col.separator()
            col.prop(cfg, "outline_mode")
            if cfg.outline_mode != "none":
                for p in ("outline_width", "outline_color", "outline_lighting_mix", "outline_texture"):
                    col.prop(cfg, p)
            col.separator()
            col.prop(cfg, "transparent_with_z_write")
            col.prop(cfg, "render_queue_offset")


PANEL_CLASSES = (ANGELO_PT_vrm_export, ANGELO_PT_vrm_mtoon_material)
