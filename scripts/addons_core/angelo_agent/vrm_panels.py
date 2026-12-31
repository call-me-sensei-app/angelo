# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""3D Viewport 'VRM' sidebar panel and Material Properties 'VRM MToon' panel."""

import textwrap

import bpy

from . import vrm_export, vrm_gather, vrm_validate
from .ui_text import iface_
from .vrm_spec import HUMANOID_BONE_NAMES, HUMANOID_REQUIRED, required_humanoid_bones

_ALL_OPTIONAL_BODY = (
    "chest", "upperChest", "neck", "leftShoulder", "rightShoulder",
    "leftToes", "rightToes", "leftEye", "rightEye", "jaw",
)
_FINGER_BONES = tuple(
    b for b in HUMANOID_BONE_NAMES if b not in set(HUMANOID_REQUIRED) and b not in set(_ALL_OPTIONAL_BODY)
)


def _draw_wrapped_lines(col, text, *, icon='NONE', width=44):
    lines = textwrap.wrap(str(text or ""), width=width) or [""]
    for idx, line in enumerate(lines):
        col.label(text=line, icon=(icon if idx == 0 else 'BLANK1'), translate=False)


class ANGELO_PT_vrm_export(bpy.types.Panel):
    bl_label = "VRM Avatar Studio"
    bl_idname = "ANGELO_PT_vrm_export"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "VRM"

    def draw(self, context):
        layout = self.layout
        arm = vrm_export.find_target_armature(context)
        if arm is None:
            intro = layout.box()
            intro.label(text=iface_("Start a VRM Avatar or Animation"), icon='ARMATURE_DATA', translate=False)
            intro.label(text=iface_("1. Create or Import -> 2. Bind Meshes -> 3. Validate -> 4. Export"), translate=False)
            create_row = layout.row()
            create_row.scale_y = 1.25
            create_row.operator("angelo.vrm_create_humanoid", text=iface_("Create VRM Humanoid"), icon='OUTLINER_OB_ARMATURE', translate=False)
            layout.operator("angelo.import_vrm", text=iface_("Import VRM (.vrm)"), icon='IMPORT', translate=False)
            layout.operator("angelo.import_vrma", text=iface_("Import VRM Animation (.vrma)"), icon='ACTION', translate=False)
            return

        cfg = arm.data.angelo_vrm
        hdr = layout.row(align=True)
        hdr.label(text=iface_("Armature: {name}", name=arm.name), icon='ARMATURE_DATA', translate=False)
        hdr.operator("angelo.vrm_create_humanoid", text="", icon='ADD')

        # Readiness badge: clearly separates Animation-ready (VRMA) from Avatar-ready (VRM).
        req_bones = required_humanoid_bones(cfg.spec_version)
        mapped_req = sum(1 for b in req_bones if getattr(cfg.humanoid, b, ""))
        meshes = vrm_gather._export_meshes(context.scene, context.view_layer, arm, False, set())
        badge = layout.row(align=True)
        if mapped_req == len(req_bones) and len(meshes) > 0:
            badge.label(text=iface_("VRM & VRMA Ready ({m} mesh)", m=len(meshes)), icon='CHECKMARK', translate=False)
        elif mapped_req == len(req_bones):
            badge.label(text=iface_("VRMA Ready (bind mesh to export VRM)"), icon='INFO', translate=False)
        else:
            badge.label(text=iface_("Needs {n} required bones", n=(len(req_bones) - mapped_req)), icon='ERROR', translate=False)

        layout.prop(cfg, "spec_version")

        row = layout.row(align=True)
        row.operator("angelo.vrm_auto_setup", text=iface_("Auto-Setup"), icon='AUTO', translate=False)
        row.operator("angelo.vrm_validate", text=iface_("Validate"), icon='CHECKMARK', translate=False)

        exp_row = layout.row(align=True)
        exp_row.scale_y = 1.25
        exp_row.operator("angelo.import_vrm", text=iface_("Import VRM"), icon='IMPORT', translate=False)
        exp_sub = exp_row.row(align=True)
        exp_sub.enabled = len(meshes) > 0
        exp_sub.operator("angelo.export_vrm", text=iface_("Export VRM (.vrm)"), icon='EXPORT', translate=False)
        vrma_row = layout.row(align=True)
        vrma_row.operator("angelo.import_vrma", text=iface_("Import VRMA"), icon='IMPORT', translate=False)
        vrma_row.operator("angelo.export_vrma", text=iface_("Export VRMA (.vrma)"), icon='ACTION', translate=False)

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
        # Two legible rows instead of one cramped 5-button row.
        stream_row1 = sb_box.row(align=True)
        for src_id, lbl in (("vmc", "VMC"), ("rokoko", "Rokoko"), ("openseeface_udp", "OpenSeeFace")):  # i18n: protocol names
            op_s = stream_row1.operator("angelo.vrm_sandbox_toggle", text=lbl, translate=False)
            op_s.use_webcam = False
            op_s.mocap_source = src_id
        stream_row2 = sb_box.row(align=True)
        for src_id, lbl in (("livelink", "Live Link"), ("ifacialmocap", "iFacialMocap")):  # i18n: protocol names
            op_s = stream_row2.operator("angelo.vrm_sandbox_toggle", text=lbl, translate=False)
            op_s.use_webcam = False
            op_s.mocap_source = src_id
        if st["active"]:
            if st["last_error"]:
                _draw_wrapped_lines(sb_box, iface_("Error: {err}", err=st["last_error"]), icon='ERROR')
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
            vhdr = vbox.row(align=True)
            vhdr.label(text=iface_("Validation: {e} errors, {w} warnings", e=c["error"], w=c["warn"]),
                       icon=icon, translate=False)
            findings = rep.get("findings") or ()
            if len(findings) > 6:
                vhdr.prop(cfg, "show_all_validation", text=iface_("All ({n})", n=len(findings)), toggle=True, translate=False)
            shown = findings if cfg.show_all_validation else findings[:6]
            for item in shown:
                ic = 'CANCEL' if item["severity"] == "error" else ('ERROR' if item["severity"] == "warn" else 'INFO')
                fcol = vbox.column(align=True)
                _draw_wrapped_lines(fcol, item["message"], icon=ic)
                fix = vrm_validate.VRM_CARD_FIXES.get(item.get("code", ""))
                if fix and item["severity"] in ("error", "warn"):
                    _draw_wrapped_lines(fcol, iface_("Fix: {fix}", fix=iface_(fix)), icon='BLANK1')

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
    col.prop(cfg, "references")
    col.prop(cfg, "third_party_licenses")
    col.prop(cfg, "thumbnail")
    col.prop(cfg, "avatar_permission")
    col.prop(cfg, "commercial_usage")
    if cfg.spec_version == "1.0":
        col.prop(cfg, "license_url")
        col.prop(cfg, "other_license_url")
        col.prop(cfg, "credit_notation")
        col.prop(cfg, "modification")
        col.prop(cfg, "allow_redistribution")
        col.prop(cfg, "allow_political_religious")
        col.prop(cfg, "allow_antisocial_hate")
    else:
        col.prop(cfg, "vrm0_license_name")
        col.prop(cfg, "other_license_url")
        col.prop(cfg, "other_permission_url")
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
    op_rst = row.operator("angelo.vrm_list_op", text="", icon='LOOP_BACK', emboss=False)
    op_rst.action = "RESET_EXPR_PREVIEW"
    row.operator("angelo.vrm_list_op", text="", icon='ADD', emboss=False).action = "ADD_EXPR"
    if not cfg.show_expressions:
        return
    for ei, ex in enumerate(cfg.expressions):
        erow = box.row(align=True)
        erow.prop(ex, "expanded", icon='TRIA_DOWN' if ex.expanded else 'TRIA_RIGHT', text="", emboss=False)
        erow.prop(ex, "name", text="")
        erow.prop(ex, "preview_weight", text="", slider=True)
        op_solo = erow.operator("angelo.vrm_list_op", text="", icon='SOLO_ON' if ex.preview_weight >= 0.99 else 'SOLO_OFF', emboss=False)
        op_solo.action, op_solo.index = "SOLO_EXPR", ei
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
                brow.prop_search(bnd, "mesh_name", bpy.data, "objects", text="")
                m_obj = bpy.data.objects.get(bnd.mesh_name)
                if m_obj is not None and m_obj.type == "MESH" and m_obj.data and m_obj.data.shape_keys:
                    brow.prop_search(bnd, "shape_key", m_obj.data.shape_keys, "key_blocks", text="")
                else:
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
    col.prop(cfg, "look_at_h_inner_in")
    col.prop(cfg, "look_at_h_outer")
    col.prop(cfg, "look_at_h_outer_in")
    col.prop(cfg, "look_at_v_down")
    col.prop(cfg, "look_at_v_down_in")
    col.prop(cfg, "look_at_v_up")
    col.prop(cfg, "look_at_v_up_in")
    for item in cfg.first_person_meshes:
        mrow = box.row(align=True)
        mrow.label(text=item.mesh_name, translate=False)
        mrow.prop(item, "annotation", text="")


def _draw_springs(layout, cfg, arm):
    box = layout.box()
    row = box.row(align=True)
    row.prop(cfg, "show_springs", icon='TRIA_DOWN' if cfg.show_springs else 'TRIA_RIGHT', emboss=False)
    row.prop(cfg, "show_gizmos", text="", icon='GIZMO', toggle=True)
    if cfg.show_gizmos:
        row.prop(cfg, "show_gizmos_xray", text="", icon='XRAY', toggle=True)
    row.operator("angelo.vrm_list_op", text="", icon='ADD', emboss=False).action = "ADD_SPRING"
    if not cfg.show_springs:
        return
    act_row = box.row(align=True)
    act_row.operator("angelo.vrm_bake_springs", text=iface_("Bake SpringBones"), icon='PHYSICS', translate=False)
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
        jrow = sbox.row(align=True)
        jrow.prop(sp, "show_joints", icon='TRIA_DOWN' if sp.show_joints else 'TRIA_RIGHT', emboss=False)
        jrow.label(text=f"({len(sp.joints)})", translate=False)
        op_pop = jrow.operator("angelo.vrm_list_op", text=iface_("Split Joints"), icon='BONE_DATA', translate=False)
        op_pop.action, op_pop.index = "POPULATE_SPRING_JOINTS", si
        if len(sp.joints) >= 2:
            op_tap = jrow.operator("angelo.vrm_list_op", text="", icon='SMOOTHCURVE', emboss=False)
            op_tap.action, op_tap.index = "TAPER_SPRING_JOINTS", si
        if len(sp.joints) > 0:
            op_clr = jrow.operator("angelo.vrm_list_op", text="", icon='X', emboss=False)
            op_clr.action, op_clr.index = "CLEAR_SPRING_JOINTS", si
        if sp.show_joints:
            for ji_idx, ji in enumerate(sp.joints):
                jbox = sbox.box()
                jhdr = jbox.row(align=True)
                jhdr.prop_search(ji, "bone", arm.data, "bones", text="")
                op_up = jhdr.operator("angelo.vrm_list_op", text="", icon='TRIA_UP', emboss=False)
                op_up.action, op_up.index, op_up.sub_index = "MOVE_SPRING_JOINT_UP", si, ji_idx
                op_dn = jhdr.operator("angelo.vrm_list_op", text="", icon='TRIA_DOWN', emboss=False)
                op_dn.action, op_dn.index, op_dn.sub_index = "MOVE_SPRING_JOINT_DOWN", si, ji_idx
                op_jd = jhdr.operator("angelo.vrm_list_op", text="", icon='X', emboss=False)
                op_jd.action, op_jd.index, op_jd.sub_index = "DEL_SPRING_JOINT", si, ji_idx
                jcol = jbox.row(align=True)
                jcol.prop(ji, "stiffness")
                jcol.prop(ji, "drag_force")
                jcol2 = jbox.row(align=True)
                jcol2.prop(ji, "gravity_power")
                jcol2.prop(ji, "hit_radius")
                jbox.prop(ji, "gravity_dir")
            op_ja = sbox.operator("angelo.vrm_list_op", text=iface_("Add Joint"), icon='ADD', translate=False)
            op_ja.action, op_ja.index = "ADD_SPRING_JOINT", si
    crow = box.row(align=True)
    crow.label(text=iface_("Colliders ({n}) — VRM Y-Up", n=len(cfg.colliders)), translate=False)
    op_mir = crow.operator("angelo.vrm_list_op", text="", icon='MOD_MIRROR', emboss=False)
    op_mir.action = "MIRROR_COLLIDERS"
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
        mat = context.material
        if getattr(mat, "library", None) is not None or getattr(mat, "override_library", None) is not None:
            layout.label(text=iface_("Linked library material (read-only). Make local to edit."), icon='LOCKED', translate=False)
            return
        cfg = mat.angelo_vrm_mtoon
        setup_row = layout.row(align=True)
        op_mk = setup_row.operator("angelo.vrm_make_mtoon", text=iface_("Setup MToon Shader"), icon='SHADING_RENDERED', translate=False)
        op_mk.make_single_user = False
        if mat.users > 1:
            op_su = setup_row.operator("angelo.vrm_make_mtoon", text="", icon='DUPLICATE')
            op_su.make_single_user = True
        layout.prop(cfg, "use_custom")
        if not cfg.use_custom:
            layout.label(text=iface_("Auto-extracts MToon from Angelo Toon / Principled nodes."), translate=False)
            return
        col = layout.column(align=True)
        col.use_property_split = True
        col.prop(cfg, "enabled")
        col.prop(cfg, "unlit")
        col.separator()
        col.prop(cfg, "base_color_factor")
        col.prop(cfg, "alpha_mode")
        if cfg.alpha_mode == "MASK":
            col.prop(cfg, "alpha_cutoff")
        col.prop(cfg, "double_sided")
        col.separator()
        col.prop(cfg, "emissive_color")
        col.prop(cfg, "emissive_strength")
        col.prop(cfg, "emissive_texture")
        if cfg.enabled and not cfg.unlit:
            col.separator()
            for p in ("shade_color", "shade_texture", "shade_uses_base_tex", "shading_shift",
                      "shading_shift_texture", "shading_shift_texture_scale", "shading_toony", "gi_equalization"):
                col.prop(cfg, p)
            col.separator()
            for p in ("rim_color", "rim_fresnel_power", "rim_lift", "rim_lighting_mix", "rim_texture"):
                col.prop(cfg, p)
            col.separator()
            col.label(text=iface_("Exported to VRM (MatCap, Outlines & UV Anim)"), icon='EXPORT', translate=False)
            for p in ("matcap_color", "matcap_texture"):
                col.prop(cfg, p)
            col.prop(cfg, "outline_mode")
            if cfg.outline_mode != "none":
                for p in ("outline_width", "outline_color", "outline_lighting_mix", "outline_texture"):
                    col.prop(cfg, p)
            for p in ("uv_anim_mask_texture", "uv_anim_scroll_x", "uv_anim_scroll_y", "uv_anim_rotation"):
                col.prop(cfg, p)
            col.separator()
            col.prop(cfg, "transparent_with_z_write")
            col.prop(cfg, "render_queue_offset")


PANEL_CLASSES = (ANGELO_PT_vrm_export, ANGELO_PT_vrm_mtoon_material)
