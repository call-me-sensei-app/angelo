# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Interactive Undoable Blender operators for the Anime & Stylized card.

Each operator invokes Angelo's audited Wave 2.5 anime shader and geometry helpers
(``action_anime_shaders``, ``action_anime_helpers``, ``action_camera_light_spec``)
directly on live scene data with ``bl_options = {'REGISTER', 'UNDO'}``.
"""

import math

import bpy
from mathutils import Matrix

from . import action_anime_helpers as helpers, action_anime_shaders as shaders, live_target, material_display_sync
from .action_camera_light_spec import look_at_euler
from .anime_char_card_helpers import (
    assign_cel_material as _assign_cel_material,
    lighting_aim_point,
    resolve_head_ellipsoid,
    sample_object_linear_color,
)
from .anime_char_shaders import default_anime_shadow_srgb, srgb_to_linear_rgba
from .refusal_codes import RefusalError
from .ui_text import n_, plural_, rpt_

STYLE_ITEMS = (
    ("NPR_LIGHT", n_("NPR Light"), n_("Per-light NPR shading for EEVEE")),
    ("EEVEE_CEL", n_("EEVEE Cel"), n_("Stepped cel shading for EEVEE")),
    ("CYCLES_TOON", n_("Cycles Toon"), n_("Toon BSDF shading for Cycles and EEVEE")),
    ("TOUMEIKAN", n_("Translucent Film"), n_("Soft translucent anime film shading with ridge-safe rim & backlit glow")),
)
NORMAL_MODE_ITEMS = (
    ("DATA_TRANSFER", n_("Data Transfer"), n_("Live ellipsoidal normal proxy via Data Transfer")),
    ("BONE_RADIAL", n_("Bone-Radial GN"), n_("Deformation-immune Head-bone radial normals via Geometry Nodes")),
    ("BAKE", n_("Bake Apply"), n_("Bake custom split normals directly onto the mesh")),
)
SDF_PRESET_ITEMS = (
    ("CEL", n_("Anime Cel"), n_("Crisp stepped 3-elevation anime face shadow SDF")),
    ("TOUMEIKAN", n_("Translucent Film"), n_("Soft translucent 3-elevation face shadow SDF with ridge-safe rim")),
)
HAIR_PROFILE_ITEMS = (
    ("DIAMOND", n_("Diamond"), ""),
    ("CRESCENT", n_("Crescent"), ""),
    ("FLAT_RIBBON", n_("Flat Ribbon"), ""),
    ("OVAL", n_("Oval"), ""),
)
NO_MESH_ERR = n_("Select a local mesh in Object Mode first")
EDIT_MODE_ERR = n_("Leave Edit Mode on {name} first")
LINKED_ERR = n_("{name} is linked or overridden; make it local first")
NO_GP_ERR = n_("Grease Pencil is unavailable in this scene")

_LAST_RESULT = {}


def last_result():
    return dict(_LAST_RESULT)


def _set_result(payload):
    _LAST_RESULT.clear()
    _LAST_RESULT.update(payload)


class _LiveContext:
    """Minimal live-scene adapter accepted by ``action_anime_shaders`` and ``action_anime_helpers``. The scene is held
    by identity (``live_target``): a read after a file load or an Undo that freed it is None, never a freed scene."""

    scene = live_target.SceneAttribute()

    def __init__(self, scene):
        self.scene = scene
        self.collection = scene.collection
        self.owned_ids = set()

    def track_id(self, datablock):
        self.owned_ids.add(datablock)
        return datablock


def _target_meshes(context):
    """Active local mesh first, followed by other selected local meshes, deduplicated."""
    active = getattr(context, "active_object", None)
    raw = list(getattr(context, "selected_objects", ()))
    if active is not None and active not in raw:
        raw.insert(0, active)
    ordered = [obj for obj in raw if obj is active] + [obj for obj in raw if obj is not active]
    seen, meshes = set(), []
    for obj in ordered:
        if obj is None or obj.type != "MESH" or obj.session_uid in seen:
            continue
        seen.add(obj.session_uid)
        meshes.append(obj)
    return meshes


def _require_writable_meshes(meshes):
    if not meshes:
        return rpt_(NO_MESH_ERR)
    for obj in meshes:
        if getattr(obj, "mode", "OBJECT") != "OBJECT" or getattr(obj.data, "is_editmode", False):
            return rpt_(EDIT_MODE_ERR, name=obj.name)
        for blk in (obj, obj.data):
            if blk is not None and (blk.library is not None or getattr(blk, "override_library", None) is not None):
                return rpt_(LINKED_ERR, name=obj.name)
    return ""


def _unique_name(collection, base):
    candidate = base[:64]
    if collection.get(candidate) is None:
        return candidate
    for idx in range(1, 999):
        suffix = f".{idx:03d}"
        trial = candidate[: 64 - len(suffix)] + suffix
        if collection.get(trial) is None:
            return trial
    return candidate


def _target_collection(context):
    layer_col = getattr(context, "layer_collection", None)
    if layer_col is not None and getattr(layer_col, "collection", None) is not None:
        col = layer_col.collection
        if col.library is None and getattr(col, "override_library", None) is None:
            return col
    return context.scene.collection


class ANGELO_OT_anime_cel_shader(bpy.types.Operator):
    bl_idname = "angelo.anime_cel_shader"
    bl_label = "Apply Anime Cel Shader"
    bl_description = "Build and assign a stepped cel or toon shader to the selected meshes"
    bl_options = {"REGISTER", "UNDO"}

    style: bpy.props.EnumProperty(name="Style", items=STYLE_ITEMS, default="NPR_LIGHT")
    bands: bpy.props.IntProperty(name="Bands", default=3, min=2, max=4)
    rim_strength: bpy.props.FloatProperty(name="Rim Strength", default=0.35, min=0.0, max=5.0)
    hair_specular: bpy.props.BoolProperty(name="Hair Specular", default=False)

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == "OBJECT"

    def execute(self, context):
        meshes = _target_meshes(context)
        err = _require_writable_meshes(meshes)
        if err:
            self.report({"ERROR"}, err)
            return {"CANCELLED"}
        live = _LiveContext(context.scene)
        eff_style = self.style
        if (eff_style == "EEVEE_CEL" and context.scene.render.engine == "CYCLES"
                and not self.properties.is_property_set("style")):
            eff_style = "CYCLES_TOON"
        sampled = sample_object_linear_color(meshes[0])
        is_toumeikan = eff_style == "TOUMEIKAN"
        if sampled is not None:
            base_col = sampled
            if is_toumeikan:
                sh_col = [sampled[0] * 0.66, sampled[1] * 0.60, min(1.0, sampled[2] * 0.78 + 0.04), sampled[3]]
            else:
                sh_col = [sampled[0] * 0.56, sampled[1] * 0.48, min(1.0, sampled[2] * 0.64 + 0.02), sampled[3]]
        else:
            base_col = list(srgb_to_linear_rgba([0.96, 0.84, 0.78, 1.0]))
            sh_col = (
                list(srgb_to_linear_rgba([0.78, 0.66, 0.74, 1.0]))
                if is_toumeikan else list(srgb_to_linear_rgba(default_anime_shadow_srgb([0.96, 0.84, 0.78, 1.0])))
            )
        params = {
            "style": eff_style, "bands": int(self.bands),
            "base_color": base_col, "shadow_color": sh_col,
            "highlight_color": None, "shadow_threshold": 0.45,
            "shadow_softness": 0.14 if is_toumeikan else 0.02,
            "highlight_threshold": 0.85,
            "highlight_softness": 0.10 if is_toumeikan else 0.03,
            "rim_color": list(srgb_to_linear_rgba([1.0, 0.96, 0.92, 1.0])), "rim_strength": float(self.rim_strength),
            "rim_threshold": 0.62 if is_toumeikan else 0.65,
            "rim_softness": 0.16 if is_toumeikan else 0.05,
            "hair_specular": bool(self.hair_specular), "base_texture": None,
            "ridge_safe_rim": True if is_toumeikan else None,
            "backlit_color": None,
            "backlit_strength": 0.45 if is_toumeikan else None,
        }
        try:
            mat_name = _unique_name(bpy.data.materials, "AnimeCel")
            material = live.track_id(bpy.data.materials.new(mat_name))
            shaders.build_cel_shader(live, material, params)
            material_display_sync.sync(material, material_display_sync.CREATED)
            for obj in meshes:
                _assign_cel_material(obj, material)
        except (RefusalError, ValueError, RuntimeError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _set_result({"action": "cel", "count": len(meshes), "style": eff_style, "bands": int(self.bands),
                     "material": material.name})
        self.report({"INFO"}, rpt_("Applied cel shader to {objects}",
                                   objects=plural_(len(meshes), "{count} mesh", "{count} meshes")))
        return {"FINISHED"}


class ANGELO_OT_anime_outline(bpy.types.Operator):
    bl_idname = "angelo.anime_outline"
    bl_label = "Apply Inverted-Hull Outline"
    bl_description = "Add an inverted-hull ink outline modifier and shadowless ink material for EEVEE and Cycles"
    bl_options = {"REGISTER", "UNDO"}

    thickness: bpy.props.FloatProperty(name="Thickness", default=0.0020, min=0.0005, max=0.5, unit="LENGTH")

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == "OBJECT"

    def execute(self, context):
        meshes = _target_meshes(context)
        err = _require_writable_meshes(meshes)
        if err:
            self.report({"ERROR"}, err)
            return {"CANCELLED"}
        live = _LiveContext(context.scene)
        ink_color = (0.022, 0.015, 0.030, 1.0)
        try:
            for obj in meshes:
                mesh = obj.data
                mod_name = "AnimeOutline"
                existing = obj.modifiers.get(mod_name)
                if existing is not None and existing.type != "SOLIDIFY":
                    raise RefusalError(f"Modifier {mod_name!r} already exists with another type", code="VALIDATION")
                reuse_slot = (
                    existing is not None and existing.material_offset > 0 and len(mesh.materials) >= 2
                    and all(p.material_index != len(mesh.materials) - 1 for p in mesh.polygons)
                )
                if not reuse_slot and max(1, len(mesh.materials)) >= 32:
                    raise RefusalError("Exceeded maximum of 32 material slots", code="VALIDATION")
                ink_name = _unique_name(bpy.data.materials, obj.name[:52] + "_InkOutline")
                ink_mat = shaders.build_ink_outline_material(live, ink_name, ink_color)
                if reuse_slot:
                    ink_slot = len(mesh.materials) - 1
                    mesh.materials[ink_slot] = ink_mat
                else:
                    if len(mesh.materials) == 0:
                        mesh.materials.append(None)
                    ink_slot = len(mesh.materials)
                    mesh.materials.append(ink_mat)
                mod = existing if existing is not None else obj.modifiers.new(mod_name, "SOLIDIFY")
                mod.thickness = -float(self.thickness)
                mod.offset = -1.0
                mod.use_flip_normals = True
                mod.use_even_offset = False
                if hasattr(mod, "thickness_clamp"):
                    mod.thickness_clamp = 0.5
                if hasattr(mod, "use_quality_normals"):
                    mod.use_quality_normals = True
                mod.use_rim = False
                mod.material_offset = ink_slot
                from .studios.puppet_25d.camera_flatten_nodes import keep_flatten_modifier_last
                from .studios.puppet_25d.through_bangs_nodes import keep_through_bangs_modifier_last
                keep_flatten_modifier_last(obj)
                keep_through_bangs_modifier_last(obj)
        except (RefusalError, ValueError, RuntimeError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _set_result({"action": "outline", "count": len(meshes), "thickness": float(self.thickness)})
        self.report({"INFO"}, rpt_("Applied outline to {objects}",
                                   objects=plural_(len(meshes), "{count} mesh", "{count} meshes")))
        return {"FINISHED"}


def _cleanup_owned_normal_proxy(obj, dt_mod):
    """Remove an owned *_NormalProxy helper mesh when switching away from DATA_TRANSFER."""
    if dt_mod is None or dt_mod.type != "DATA_TRANSFER":
        return
    proxy = getattr(dt_mod, "object", None)
    obj.modifiers.remove(dt_mod)
    if (proxy is None or proxy.type != "MESH" or proxy.library is not None
            or proxy.parent != obj or not proxy.name.endswith("_NormalProxy") and "_NormalProxy." not in proxy.name):
        return
    used_elsewhere = any(
        getattr(m, "object", None) == proxy
        for o in bpy.data.objects if o != obj
        for m in o.modifiers if m.type == "DATA_TRANSFER"
    )
    if not used_elsewhere:
        mesh_data = proxy.data
        bpy.data.objects.remove(proxy, do_unlink=True)
        if mesh_data is not None and mesh_data.users == 0:
            bpy.data.meshes.remove(mesh_data)


class ANGELO_OT_anime_face_normals(bpy.types.Operator):
    bl_idname = "angelo.anime_face_normals"
    bl_label = "Apply Ellipsoidal Face Normals"
    bl_description = "Smooth face/hair shading with Data Transfer, Bone-Radial GN normals, or baked normals"
    bl_options = {"REGISTER", "UNDO"}

    normal_mode: bpy.props.EnumProperty(name="Mode", items=NORMAL_MODE_ITEMS, default="DATA_TRANSFER")
    apply_bake: bpy.props.BoolProperty(name="Bake Normals", default=False,
                                       description="Bake custom split normals directly onto the mesh")

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == "OBJECT"

    def execute(self, context):
        meshes = _target_meshes(context)
        err = _require_writable_meshes(meshes)
        if err:
            self.report({"ERROR"}, err)
            return {"CANCELLED"}
        col = _target_collection(context)
        eff_mode = "BAKE" if (self.apply_bake or self.normal_mode == "BAKE") else self.normal_mode
        try:
            from . import anime_bone_normals as bone_norm
            from .studios.puppet_25d.camera_flatten_nodes import keep_flatten_modifier_last
            from .studios.puppet_25d.through_bangs_nodes import keep_through_bangs_modifier_last

            for obj in meshes:
                mesh = obj.data
                mesh.shade_smooth()
                if hasattr(obj, "shadow_terminator_geometry_offset"):
                    obj.shadow_terminator_geometry_offset = max(float(obj.shadow_terminator_geometry_offset), 0.15)
                mod_name = "AnimeFaceNormals"
                existing = obj.modifiers.get(mod_name)
                if eff_mode == "BONE_RADIAL":
                    _ch, _rh, mask_vg, weights = resolve_head_ellipsoid(obj)
                    center, radii = bone_norm.resolve_bone_radial_ellipsoid(
                        obj, mesh, weights=weights, scene=context.scene,
                    )
                    existing_orig = bone_norm.find_owned_bone_normal_origin(obj)
                    origin_obj, _arm_nm, _bone_nm = bone_norm.create_or_update_bone_normal_origin(
                        None, obj, center, existing_origin=existing_orig, collection=col,
                    )
                    bone_norm.configure_bone_radial_modifier(
                        obj,
                        origin_obj=origin_obj,
                        radii=radii,
                        mix_factor=0.88 if mask_vg is not None else 1.0,
                        mask_vg=mask_vg.name if mask_vg is not None else "",
                        store_smooth_rim=True,
                    )
                    if existing is not None and existing.type == "DATA_TRANSFER":
                        _cleanup_owned_normal_proxy(obj, existing)
                    bone_norm.order_bone_radial_modifier(obj)
                    keep_flatten_modifier_last(obj)
                    keep_through_bangs_modifier_last(obj)
                    continue
                center, radii, mask_vg, weights = resolve_head_ellipsoid(obj)
                if obj.modifiers.get(bone_norm.BONE_NORMALS_MOD_NAME) is not None:
                    bone_norm.remove_bone_radial_normals(obj)
                if eff_mode == "BAKE":
                    vert_ellip = [helpers.ellipsoid_normal(v.co, center, radii) for v in mesh.vertices]
                    loop_normals = []
                    for lp in mesh.loops:
                        vi = lp.vertex_index
                        en = vert_ellip[vi]
                        if weights is not None and weights[vi] < 0.999:
                            w = max(0.0, min(1.0, weights[vi])) * 0.90
                            blended = mesh.vertices[vi].normal.lerp(en, w)
                            en = blended.normalized() if blended.length > 1e-6 else en
                        loop_normals.append((float(en.x), float(en.y), float(en.z)))
                    mesh.normals_split_custom_set(loop_normals)
                    if existing is not None and existing.type == "DATA_TRANSFER":
                        _cleanup_owned_normal_proxy(obj, existing)
                    continue
                if existing is not None and existing.type != "DATA_TRANSFER":
                    raise RefusalError(f"Modifier {mod_name!r} already exists with another type", code="VALIDATION")
                old_proxy = existing.object if existing is not None else None
                if old_proxy is not None and old_proxy.type == "MESH" and old_proxy.library is None:
                    helpers.populate_proxy_mesh(old_proxy.data, center, radii)
                    proxy_obj = old_proxy
                else:
                    proxy_name = _unique_name(bpy.data.objects, obj.name[:50] + "_NormalProxy")
                    proxy_mesh = bpy.data.meshes.new(proxy_name)
                    helpers.populate_proxy_mesh(proxy_mesh, center, radii)
                    proxy_obj = bpy.data.objects.new(proxy_name, proxy_mesh)
                    proxy_obj.parent = obj
                    proxy_obj.matrix_parent_inverse = Matrix.Identity(4)
                    proxy_obj.location = (0.0, 0.0, 0.0)
                    proxy_obj.rotation_euler = (0.0, 0.0, 0.0)
                    proxy_obj.scale = (1.0, 1.0, 1.0)
                    proxy_obj.hide_viewport = True
                    proxy_obj.hide_render = True
                    proxy_obj.display_type = "WIRE"
                    col.objects.link(proxy_obj)
                mod = existing if existing is not None else obj.modifiers.new(mod_name, "DATA_TRANSFER")
                mod.object = proxy_obj
                mod.use_object_transform = True
                mod.use_loop_data = True
                mod.data_types_loops = {"CUSTOM_NORMAL"}
                mod.loop_mapping = "POLYINTERP_NEAREST"
                mod.mix_factor = 0.88 if mask_vg is not None else 1.0
                mod.vertex_group = mask_vg.name if mask_vg is not None else ""
                keep_flatten_modifier_last(obj)
                keep_through_bangs_modifier_last(obj)
        except (RefusalError, ValueError, RuntimeError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _set_result({"action": "normals", "count": len(meshes), "baked": eff_mode == "BAKE", "mode": eff_mode})
        self.report({"INFO"}, rpt_("Applied ellipsoidal normals to {objects}",
                                   objects=plural_(len(meshes), "{count} mesh", "{count} meshes")))
        return {"FINISHED"}


class ANGELO_OT_anime_face_sdf(bpy.types.Operator):
    bl_idname = "angelo.anime_face_sdf"
    bl_label = "Apply 3-Elevation Face SDF Shadow"
    bl_description = "Generate a 3-elevation RGB anime face shadow SDF shader (preserving multi-material eye/brow slots)"
    bl_options = {"REGISTER", "UNDO"}

    look_preset: bpy.props.EnumProperty(name="Look Preset", items=SDF_PRESET_ITEMS, default="CEL")
    multi_elevation: bpy.props.BoolProperty(name="3-Elevation RGB SDF", default=True)

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == "OBJECT"

    def execute(self, context):
        meshes = _target_meshes(context)
        err = _require_writable_meshes(meshes)
        if err:
            self.report({"ERROR"}, err)
            return {"CANCELLED"}
        from . import anime_char_sdf
        live = _LiveContext(context.scene)
        target = meshes[0]
        is_toumeikan = self.look_preset == "TOUMEIKAN"
        key_light = next(
            (o for o in context.scene.objects if o.type == "LIGHT" and o.get("angelo_anime_light_role") == "Anime_KeyLight"),
            None,
        ) or next((o for o in context.scene.objects if o.type == "LIGHT" and getattr(o.data, "type", "") == "SUN"), None)
        params = {
            "skin_color": [0.98, 0.85, 0.78, 1.0],
            "shadow_color": [0.78, 0.66, 0.74, 1.0] if is_toumeikan else [0.82, 0.62, 0.62, 1.0],
            "blush_color": [0.96, 0.56, 0.58, 1.0],
            "blush_strength": 0.35,
            "shadow_softness": 0.08 if is_toumeikan else 0.015,
            "rim_color": [1.0, 0.96, 0.92, 1.0],
            "rim_strength": 0.28 if is_toumeikan else 0.25,
            "light_azimuth_deg": 35.0,
            "light_elevation_deg": 25.0,
            "sdf_resolution": 256,
            "multi_elevation": bool(self.multi_elevation),
            "look_preset": self.look_preset,
        }
        try:
            rec = anime_char_sdf.apply_face_sdf_shader(live, target, params, light_obj=key_light)
        except (RefusalError, ValueError, RuntimeError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _set_result({
            "action": "face_sdf", "target": target.name, "look_preset": self.look_preset,
            "multi_elevation": bool(self.multi_elevation), "material": rec.get("face_material", ""),
        })
        self.report({"INFO"}, rpt_("Applied 3-elevation Face SDF to {name}", name=target.name))
        return {"FINISHED"}


class ANGELO_OT_anime_lineart(bpy.types.Operator):
    bl_idname = "angelo.anime_lineart"
    bl_label = "Add GPv3 Line Art"
    bl_description = "Create a Grease Pencil Line Art ink pass for the active mesh or scene"
    bl_options = {"REGISTER", "UNDO"}

    thickness: bpy.props.FloatProperty(name="Thickness", default=8.0, min=1.0, max=100.0)

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == "OBJECT"

    def execute(self, context):
        gp_collection = getattr(bpy.data, "grease_pencils", None)
        if gp_collection is None:
            self.report({"ERROR"}, rpt_(NO_GP_ERR))
            return {"CANCELLED"}
        meshes = _target_meshes(context)
        source_obj = meshes[0] if meshes else None
        col = _target_collection(context)
        try:
            name = _unique_name(bpy.data.objects, "AnimeLineArt")
            gp_data = gp_collection.new(name)
            layer = gp_data.layers.new("Lines", set_active=True)
            layer.frames.new(min(context.scene.frame_start, context.scene.frame_current))
            gp_mat = bpy.data.materials.new(_unique_name(bpy.data.materials, name[:56] + "_Ink"))
            bpy.data.materials.create_gpencil_data(gp_mat)
            gp_mat.grease_pencil.show_stroke = True
            gp_mat.grease_pencil.show_fill = False
            gp_mat.grease_pencil.color = (0.02, 0.02, 0.03, 1.0)
            material_display_sync.sync(gp_mat, material_display_sync.CREATED)
            gp_data.materials.append(gp_mat)
            gp_obj = bpy.data.objects.new(name, gp_data)
            col.objects.link(gp_obj)
            la = gp_obj.modifiers.new("LineArt", "LINEART")
            la.source_type = "OBJECT" if source_obj is not None else "SCENE"
            if source_obj is not None:
                la.source_object = source_obj
            la.target_layer = layer.name
            la.target_material = gp_mat
            la.radius = min(1.0, max(0.0001, float(self.thickness) * 0.0005))
            la.crease_threshold = math.radians(140.0)
            la.use_contour = True
            la.use_crease = True
            la.use_material = True
            la.use_edge_mark = True
        except (ValueError, RuntimeError, AttributeError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _set_result({"action": "lineart", "object": gp_obj.name,
                     "target": source_obj.name if source_obj is not None else ""})
        self.report({"INFO"}, rpt_("Added GPv3 Line Art object {name}", name=gp_obj.name))
        return {"FINISHED"}


class ANGELO_OT_anime_hair_strand(bpy.types.Operator):
    bl_idname = "angelo.anime_hair_strand"
    bl_label = "Add Stylized Hair Strand"
    bl_description = "Generate a tapered all-quad UV-mapped stylized hair strand mesh"
    bl_options = {"REGISTER", "UNDO"}

    profile: bpy.props.EnumProperty(name="Profile", items=HAIR_PROFILE_ITEMS, default="DIAMOND")

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == "OBJECT"

    def execute(self, context):
        live = _LiveContext(context.scene)
        col = _target_collection(context)
        name = _unique_name(bpy.data.objects, "AnimeHairStrand")
        params = {
            "name": name, "profile": self.profile, "length": 0.5, "width": 0.06,
            "thickness": 0.025, "arch": 0.15, "taper_tip": 0.05, "segments": 12,
        }
        try:
            spine, scales = helpers.hair_spine_and_scale(params)
            mesh = helpers.build_hair_mesh(live, params, spine, scales)
            obj = bpy.data.objects.new(name, mesh)
            cursor = getattr(context.scene, "cursor", None)
            if cursor is not None:
                obj.location = tuple(cursor.location)
            col.objects.link(obj)
        except (RefusalError, ValueError, RuntimeError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _set_result({"action": "hair", "object": obj.name})
        self.report({"INFO"}, rpt_("Added stylized hair strand {name}", name=obj.name))
        return {"FINISHED"}


class ANGELO_OT_anime_lighting(bpy.types.Operator):
    bl_idname = "angelo.anime_lighting"
    bl_label = "Add 3-Point Anime Lighting"
    bl_description = "Create or update a crisp 3-point stylized anime sun light rig"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.scene is not None

    def execute(self, context):
        col = _target_collection(context)
        active = getattr(context, "active_object", None)
        aim = lighting_aim_point(active)
        specs = (
            ("Anime_KeyLight", (3.8, -4.2, 4.0), 2.2, (1.0, 0.98, 0.95), math.radians(1.5), True),
            ("Anime_FillLight", (-4.5, -2.5, 2.2), 0.35, (0.76, 0.85, 1.0), math.radians(35.0), False),
            ("Anime_RimLight", (-2.5, 4.5, 3.2), 1.1, (1.0, 0.96, 0.90), math.radians(6.0), False),
        )
        names = []
        try:
            for base_name, loc, energy, color, angle, use_shadow in specs:
                existing = context.scene.objects.get(base_name)
                if existing is None:
                    existing = next((
                        o for o in context.scene.objects
                        if o.type == "LIGHT" and o.get("angelo_anime_light_role") == base_name
                    ), None)
                if (existing is not None and existing.type == "LIGHT"
                        and existing.library is None and getattr(existing, "override_library", None) is None):
                    light_obj, light_data = existing, existing.data
                    if (light_data is None or light_data.library is not None
                            or getattr(light_data, "override_library", None) is not None
                            or getattr(light_data, "users", 1) > 1):
                        light_data = bpy.data.lights.new(_unique_name(bpy.data.lights, base_name), "SUN")
                        light_obj.data = light_data
                else:
                    light_name = _unique_name(bpy.data.objects, base_name)
                    light_data = bpy.data.lights.new(light_name, "SUN")
                    light_obj = bpy.data.objects.new(light_name, light_data)
                    col.objects.link(light_obj)
                light_obj["angelo_anime_light_role"] = base_name
                light_data.type = "SUN"
                light_data.energy = energy
                light_data.color = color
                light_data.angle = angle
                light_data.use_shadow = use_shadow
                light_obj.location = loc
                light_obj.rotation_mode = "XYZ"
                light_obj.rotation_euler = look_at_euler(loc, aim)
                names.append(light_obj.name)
        except (ValueError, RuntimeError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        _set_result({"action": "lighting", "lights": names})
        self.report({"INFO"}, rpt_("Set up 3-point anime lighting"))
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_anime_cel_shader,
    ANGELO_OT_anime_outline,
    ANGELO_OT_anime_face_normals,
    ANGELO_OT_anime_face_sdf,
    ANGELO_OT_anime_lineart,
    ANGELO_OT_anime_hair_strand,
    ANGELO_OT_anime_lighting,
)
