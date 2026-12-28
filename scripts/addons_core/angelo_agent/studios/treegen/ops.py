# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live execution & Blender operators for Angelo v4.0.0 TreeGen Native Botanical Studio."""

import json
import math
import time

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty

from ... import perf_flags
from ...ui_shell.receipts import make_error_receipt, make_success_receipt
from ...ui_text import iface_
from ...v300_path_guard import require_read_path
from . import builder as tg_builder
from . import materials as tg_materials
from . import native as tg_native
from . import spec as tg_spec
from . import tiers as tg_tiers


def _require_editable_mesh(obj, name):
    if obj is None:
        return make_error_receipt("treegen_studio", "NOT_FOUND", f"Object '{name}' not found.", field="target_object")
    if obj.type != "MESH":
        return make_error_receipt("treegen_studio", "VALIDATION", f"Object '{obj.name}' is not a mesh.", field="target_object")
    if obj.library is not None or (obj.override_library is not None and not getattr(obj, "is_editable", True)):
        return make_error_receipt("treegen_studio", "READ_ONLY", f"Object '{obj.name}' is linked read-only.", field="target_object")
    if obj.data is not None and obj.data.library is not None:
        return make_error_receipt("treegen_studio", "READ_ONLY", f"Mesh data on '{obj.name}' is linked read-only.", field="target_object")
    return None


def _finalize_plant(context, obj, stats, species_name, species_kind, params, plan, *,
                    edit_obj, t0, instanced_from="", reused_textures=False, reused_materials=False, asset_path=""):
    placement = tg_tiers.apply_inline_placement(context, obj, params)
    lods_info = None
    if bool(params.get("add_lods", False)):
        lods_info = tg_builder.build_parametric_lods(
            context, obj, include_impostor=bool(params.get("include_impostor", False)),
            impostor_grid=int(params.get("impostor_grid", 6)), impostor_res=int(params.get("impostor_resolution", 512)),
        )

    pal_sys, pal_idx = None, -1
    if bool(params.get("add_to_palette", False)):
        sys_obj = tg_tiers.resolve_object_ref(context, params["system_object"]) if params.get("system_object") else None
        surf_obj = tg_tiers.resolve_object_ref(context, params["surface_object"]) if params.get("surface_object") else None
        pal_sys, pal_idx = tg_builder.add_plant_to_foliage_palette(context, obj, species_kind, system_obj=sys_obj, surface_obj=surf_obj)
        if pal_sys is not None and edit_obj is None:
            coll = tg_builder._ensure_collection(context)
            if obj.name not in coll.objects:
                coll.objects.link(obj)
            if obj.name in context.scene.collection.objects:
                context.scene.collection.objects.unlink(obj)
            obj.hide_viewport = obj.hide_render = True

    if getattr(context, "view_layer", None) is not None and not obj.hide_viewport:
        try:
            context.view_layer.objects.active = obj
            obj.select_set(True)
        except Exception:  # noqa: BLE001
            pass

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    perf_flags.record_trace("treegen_studio", elapsed_ms, tool="treegen_studio",
                            extra={"tier": plan["detail_tier"], "instanced": bool(instanced_from), "reused_mats": bool(reused_materials)})
    details = {
        "species": species_name, "kind": species_kind, "object": obj.name,
        "verts": stats["verts"], "tris": stats["tris"], "height_m": stats["height_m"], "width_m": stats["width_m"],
        "detail_tier": plan["detail_tier"], "resolution": plan["resolution"], "shader_mode": plan["shader_mode"],
        "reused_textures": bool(reused_textures), "reused_materials": bool(reused_materials),
        "instanced_from": instanced_from, "geo_hash": plan["geo_hash"], "tex_hash": plan["tex_hash"],
        "elapsed_ms": elapsed_ms, "asset_path": asset_path,
        "foliage_system": pal_sys.name if pal_sys is not None else "", "species_index": pal_idx, "lods": lods_info,
    }
    if placement.get("alias"):
        details["alias"] = placement["alias"]
    return make_success_receipt(
        "treegen_studio", changed=[{"name": obj.name, "type": "OBJECT"}],
        artifacts=[asset_path] if asset_path else (), elapsed_ms=elapsed_ms, details=details, scene_changed=True,
    )


def _grow_or_edit(context, params, *, edit_obj=None):
    t0 = time.perf_counter()
    if edit_obj is None and params.get("instance_from") and perf_flags.p2_treegen_instancing():
        proto, _ = tg_tiers.find_geometry_prototype(context, "", instance_from=params["instance_from"])
        sp_name, sp_kind, plan = tg_tiers.plan_from_prototype(proto, params)
        obj, stats = tg_builder.spawn_plant_instance(
            context, proto, plan["recipe_record"], object_name=params.get("object_name") or sp_name,
            add_wind_flutter=bool(params.get("add_wind_flutter", False)),
        )
        return _finalize_plant(context, obj, stats, sp_name, sp_kind, params, plan,
                               edit_obj=None, t0=t0, instanced_from=proto.name, reused_textures=True, reused_materials=True)

    prev_recipe = None
    if edit_obj is not None:
        raw_prev = edit_obj.get(tg_spec.TREEGEN_RECIPE_KEY)
        prev_recipe = json.loads(raw_prev) if isinstance(raw_prev, str) and raw_prev else {}
        species_req = params.get("species") or prev_recipe.get("species") or "English Oak"
    else:
        species_req = params.get("species") or "English Oak"

    sp_entry, suggestions = tg_native.resolve_species_name(species_req)
    if sp_entry is None:
        hint = f" Closest matches: {suggestions}" if suggestions else ""
        return make_error_receipt(
            "treegen_studio", "NOT_FOUND", f"Unknown TreeGen species '{species_req}'.{hint}", field="species",
            suggested_call={"kind": "treegen_studio", "parameters": {"operation": "CATALOG", "query": str(species_req)[:24]}},
            nearest_matches=suggestions[:3],
        )

    species_name, species_kind = sp_entry["name"], sp_entry["kind"]
    plan = tg_tiers.build_grow_plan(species_name, species_kind, params, prev_recipe=prev_recipe)
    allow_inst = bool(params.get("allow_instancing", True))

    if edit_obj is None and allow_inst:
        proto, _ = tg_tiers.find_geometry_prototype(context, plan["geo_hash"], allow_instancing=True)
        if proto is not None:
            obj, stats = tg_builder.spawn_plant_instance(
                context, proto, plan["recipe_record"], object_name=params.get("object_name") or species_name,
                add_wind_flutter=bool(params.get("add_wind_flutter", False)),
            )
            return _finalize_plant(context, obj, stats, species_name, species_kind, params, plan,
                                   edit_obj=None, t0=t0, instanced_from=proto.name, reused_textures=True, reused_materials=True)

    if tg_native.load_native_library() is None:
        st = tg_native.native_status()
        return make_error_receipt("treegen_studio", "NATIVE_UNAVAILABLE", f"TreeGen native library unavailable: {st.get('error', 'not built')}")

    edit_reuse = edit_obj is not None and len(edit_obj.data.materials) > 0 and tg_spec.can_reuse_textures(prev_recipe, plan["recipe_record"], species_kind)
    shared_mats = None if (edit_reuse or not allow_inst) else tg_tiers.find_shared_materials(context, plan["tex_hash"], species_name, exclude_obj=edit_obj)
    skip_paint = edit_reuse or (shared_mats is not None and species_kind == "tree")
    call_nums = dict(plan["effective_nums"], resolution=0.0 if skip_paint else float(plan["resolution"]))
    parts = tg_native.grow_plant(
        species_name, call_nums, plan["effective_txts"],
        pbr_finish=plan["pbr_finish"], delight=plan["delight"], roughness_scale=plan["roughness_scale"],
    )
    if shared_mats is not None and len(shared_mats) != sum(1 for pt in parts if pt["vertex_count"] > 0 and pt["index_count"] >= 3):
        shared_mats = None
        if skip_paint:
            call_nums["resolution"] = float(plan["resolution"])
            parts = tg_native.grow_plant(species_name, call_nums, plan["effective_txts"],
                                         pbr_finish=plan["pbr_finish"], delight=plan["delight"], roughness_scale=plan["roughness_scale"])
            skip_paint = False

    obj, stats, asset_path = tg_builder.build_plant_object(
        context, species_name, species_kind, parts, plan["recipe_record"],
        object_name=params.get("object_name") or species_name, shader_mode=plan["shader_mode"],
        add_wind_flutter=bool(params.get("add_wind_flutter", False)), hide_source=False,
        save_asset=bool(params.get("save_asset", False)), existing_obj=edit_obj,
        reuse_materials=edit_reuse, shared_materials=shared_mats, geo_hash=plan["geo_hash"],
    )
    return _finalize_plant(
        context, obj, stats, species_name, species_kind, params, plan, edit_obj=edit_obj, t0=t0,
        reused_textures=bool(skip_paint), reused_materials=bool(edit_reuse or shared_mats is not None), asset_path=asset_path,
    )


def apply_treegen_studio(context, operation):
    """Execute ``treegen_studio`` v4.0.0 native action."""
    p = dict(operation.get("parameters") or {})
    op = str(p.get("operation", "CATALOG")).upper()

    if op == "CATALOG":
        st = tg_native.native_status()
        hits = tg_native.search_species(query=p.get("query", ""), kind=p.get("kind", "ALL"), limit=int(p.get("limit", 40)))
        kinds_tally = {}
        for item in tg_native.list_species():
            kinds_tally[item["kind"]] = kinds_tally.get(item["kind"], 0) + 1
        return make_success_receipt(
            "treegen_studio",
            scene_changed=False,
            undo_steps=0,
            details={
                "native": st,
                "kinds": kinds_tally,
                "habits": list(tg_spec.TREE_HABITS),
                "detail_modes": list(tg_spec.DETAIL_MODES),
                "default_detail": tg_tiers.default_detail_tier(),
                "ground_presets": list(tg_spec.GROUND_PRESETS),
                "matches": hits,
                "match_count": len(hits),
            },
        )

    can_skip_native = op == "GROW_PLANT" and bool(p.get("instance_from")) and perf_flags.p2_treegen_instancing()
    if not can_skip_native and tg_native.load_native_library() is None:
        st = tg_native.native_status()
        return make_error_receipt(
            "treegen_studio", "NATIVE_UNAVAILABLE",
            f"TreeGen native library unavailable: {st.get('error', 'not built')}",
        )

    try:
        if op == "GROW_PLANT":
            return _grow_or_edit(context, p, edit_obj=None)

        if op in {"EDIT_PLANT", "BAKE_LODS"}:
            tname = p.get("target_object") or p.get("object_name") or (
                context.active_object.name if getattr(context, "active_object", None) else ""
            )
            target = tg_tiers.resolve_object_ref(context, tname) if tname else None
            err = _require_editable_mesh(target, tname)
            if err is not None:
                return err
            if op == "EDIT_PLANT":
                return _grow_or_edit(context, p, edit_obj=target)
            info = tg_builder.build_parametric_lods(
                context, target, include_impostor=bool(p.get("include_impostor", False)),
                impostor_grid=int(p.get("impostor_grid", 6)), impostor_res=int(p.get("impostor_resolution", 512)),
            )
            changed = [{"name": lv["object"], "type": "OBJECT"} for lv in info.get("levels", ())]
            return make_success_receipt("treegen_studio", changed=changed, details={"target": target.name, **info})

        if op == "GROW_GROUND":
            preset = str(p.get("ground_preset", "meadow")).lower()
            quality = {"LIGHT": 0, "BALANCED": 1, "FINE": 2}.get(str(p.get("turf_quality", "BALANCED")).upper(), 1)
            metres = float(p.get("ground_metres", 2.0))
            seed = float(p["seed"]) if p.get("seed") is not None else -1.0
            soil = p.get("ground_soil")
            raw_res = p["resolution"] if p.get("resolution") is not None else tg_tiers.tier_default_resolution(p.get("detail"), fallback=512)
            res = tg_spec.clamp_power_of_two(int(raw_res), allow_zero=False, low=128, high=2048)

            changed = []
            turf_name = p.get("object_name") or f"Turf_{preset.title()}"
            turf_obj, turf_stats = None, {"verts": 0, "tris": 0}
            if preset != "dirt":
                turf_parts = tg_native.grow_turf(
                    preset, quality=quality, is_round=bool(p.get("turf_round", True)),
                    metres=metres, seed=seed, soil=soil, pbr_finish=False,
                )
                turf_obj, turf_stats, _ = tg_builder.build_plant_object(
                    context, f"Turf ({preset})", "grass", turf_parts,
                    {"schema": "angelo-treegen-ground/1", "preset": preset, "metres": metres},
                    object_name=turf_name, shader_mode=str(p.get("shader_mode") or "PORTABLE"),
                    add_wind_flutter=bool(p.get("add_wind_flutter", False)),
                )
                changed.append({"name": turf_obj.name, "type": "OBJECT"})

            soil_obj = None
            if bool(p.get("include_soil_plane", True)) or preset == "dirt":
                soil_parts = tg_native.paint_soil(
                    preset, texels=res, seed=seed, metres=metres, soil=soil,
                    pbr_finish=bool(p.get("pbr_finish", True)),
                    delight=float(p.get("delight", 1.0)),
                    roughness_scale=float(p.get("roughness_scale", 1.0)),
                )
                soil_mat = tg_materials.build_soil_material(
                    f"{turf_name}_Soil", soil_parts[0], wetness=float(p.get("soil_wetness", 0.0)),
                )
                soil_obj = tg_builder.build_textured_plane(context, f"{turf_name}_Ground", metres, soil_mat)
                changed.append({"name": soil_obj.name, "type": "OBJECT"})
            primary = turf_obj if turf_obj is not None else soil_obj
            pl = tg_tiers.apply_inline_placement(context, primary, p, register_alias=True) if primary is not None else {}
            if turf_obj is not None and soil_obj is not None:
                tg_tiers.apply_inline_placement(context, soil_obj, p, register_alias=False)
            g_det = {
                "preset": preset,
                "object": primary.name if primary else "",
                "turf_object": turf_obj.name if turf_obj else "",
                "soil_object": soil_obj.name if soil_obj else "",
                "tris": turf_stats["tris"],
                "resolution": res,
            }
            if pl.get("alias"):
                g_det["alias"] = pl["alias"]
            return make_success_receipt("treegen_studio", changed=changed, details=g_det)

        if op == "GENERATE_WATER":
            raw_res = p["resolution"] if p.get("resolution") is not None else tg_tiers.tier_default_resolution(p.get("detail"), fallback=512)
            res = tg_spec.clamp_power_of_two(int(raw_res), allow_zero=False, low=64, high=2048)
            metres = float(p.get("water_metres", 32.0))
            parts = tg_native.make_water(
                texels=res, metres=metres, wind=float(p.get("water_wind", 10.0)),
                direction=math.radians(float(p.get("water_direction_deg", 0.0))),
                choppiness=float(p.get("water_choppiness", 1.0)), seed=float(p.get("seed") or 0), flip_v=False,
            )
            wname = p.get("object_name") or "Angelo_Ocean_Water"
            mat = tg_materials.build_water_material(wname, parts[0])
            obj = tg_builder.build_textured_plane(context, wname, metres, mat, subdivisions=int(p.get("water_subdivisions", 64)))
            pl = tg_tiers.apply_inline_placement(context, obj, p)
            w_det = {"object": obj.name, "material": mat.name, "resolution": res, "metres": metres, "ior": parts[0]["ior"]}
            if pl.get("alias"):
                w_det["alias"] = pl["alias"]
            return make_success_receipt("treegen_studio", changed=[{"name": obj.name, "type": "OBJECT"}], details=w_det)

        if op == "IMPORT_TREEGEN":
            rpath = p.get("recipe_path")
            if not rpath:
                return make_error_receipt("treegen_studio", "VALIDATION", "IMPORT_TREEGEN requires recipe_path", field="recipe_path")
            resolved = require_read_path(bpy.path.abspath(str(rpath)), forbid_symlinks=True)
            if not resolved.is_file():
                return make_error_receipt("treegen_studio", "NOT_FOUND", f"Recipe file not found: {rpath}", field="recipe_path")
            parsed = tg_spec.parse_treegen_recipe_json(resolved.read_text(encoding="utf-8"))
            merged = dict(p)
            merged["species"] = parsed["species"]
            merged["num_settings"] = {**parsed["num_settings"], **(p.get("num_settings") or {})}
            merged["text_settings"] = {**parsed["text_settings"], **(p.get("text_settings") or {})}
            return _grow_or_edit(context, merged, edit_obj=None)

        return make_error_receipt("treegen_studio", "UNSUPPORTED_OP", f"Unsupported operation: {op}", field="operation")
    except ValueError as err:
        return make_error_receipt("treegen_studio", "VALIDATION", str(err))
    except RuntimeError as err:
        return make_error_receipt("treegen_studio", "INTERNAL", str(err))


class ANGELO_OT_treegen_grow(bpy.types.Operator):
    """Grow a procedural tree, plant, shrub, flower, fern, fungus or rock natively"""
    bl_idname = "angelo.treegen_grow"
    bl_label = "Grow Botanical Asset"
    bl_description = "Generate a procedural botanical mesh and PBR textures from TreeGen Native"
    bl_options = {"REGISTER", "UNDO"}

    update_active: BoolProperty(name="Update Active", default=False, options={"SKIP_SAVE"})
    species: StringProperty(name="Species", default="", options={"SKIP_SAVE"})
    add_to_palette: BoolProperty(name="Add to Palette", default=False, options={"SKIP_SAVE"})
    save_asset: BoolProperty(name="Save to Library", default=False, options={"SKIP_SAVE"})

    def execute(self, context):
        st = getattr(context.window_manager, "angelo_foliage_studio", None)
        species = self.species or (st.tg_species if st else "English Oak")
        params = {
            "operation": "EDIT_PLANT" if self.update_active else "GROW_PLANT",
            "species": species,
            "seed": int(st.tg_seed) if st else 1,
            "habit": st.tg_habit if st else "natural",
            "detail": st.tg_detail if st else "BALANCED",
            "resolution": int(st.tg_resolution) if st else 512,
            "shader_mode": st.tg_shader_mode if st else "PORTABLE",
            "autumn": float(st.tg_autumn) if st else 0.0,
            "density": float(st.tg_density) if st else 1.0,
            "add_lods": bool(st.tg_add_lods) if st else False,
            "include_impostor": bool(st.tg_add_impostor) if st else False,
            "add_wind_flutter": bool(st.tg_wind_flutter) if st else False,
            "add_to_palette": bool(self.add_to_palette or (st.tg_add_to_palette if st else False)),
            "save_asset": bool(self.save_asset),
        }
        if st and float(st.tg_height) > 0.0:
            params["height"] = float(st.tg_height)
        if st and float(st.tg_leaf_size) > 0.0:
            params["leaf_size"] = float(st.tg_leaf_size)
        if st and float(st.tg_droop) > 0.0:
            params["droop"] = float(st.tg_droop)
        res = apply_treegen_studio(context, {"kind": "treegen_studio", "parameters": params})
        if not res.get("ok"):
            self.report({"ERROR"}, str(res.get("message") or "TreeGen failed"))
            return {"CANCELLED"}
        m = res.get("details") or {}
        self.report(
            {"INFO"},
            iface_("{name} ({tris:,} tris · {ms:.0f} ms)",
                   name=m.get("object", species), tris=int(m.get("tris", 0)), ms=float(m.get("elapsed_ms", 0.0))),
        )
        return {"FINISHED"}


class ANGELO_OT_treegen_pick_species(bpy.types.Operator):
    """Select a species from the TreeGen catalog into the active Foliage Studio generator"""
    bl_idname = "angelo.treegen_pick_species"
    bl_label = "Select TreeGen Species"
    bl_description = "Select a species from the TreeGen catalog into the active Foliage Studio generator"
    bl_options = {"INTERNAL"}

    species: StringProperty(name="Species", default="English Oak", options={"SKIP_SAVE"})

    def execute(self, context):
        st = getattr(context.window_manager, "angelo_foliage_studio", None)
        if st is not None:
            st.tg_species = self.species
        return {"FINISHED"}


class ANGELO_OT_treegen_ground(bpy.types.Operator):
    """Generate procedural ground turf and tiling PBR soil"""
    bl_idname = "angelo.treegen_ground"
    bl_label = "Generate Turf & Soil"
    bl_description = "Generate procedural ground turf blades and tiling PBR soil"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        st = getattr(context.window_manager, "angelo_foliage_studio", None)
        params = {
            "operation": "GROW_GROUND",
            "ground_preset": st.tg_ground_preset if st else "meadow",
            "turf_quality": st.tg_turf_quality if st else "BALANCED",
            "ground_metres": float(st.tg_ground_metres) if st else 2.0,
            "soil_wetness": float(st.tg_soil_wetness) if st else 0.0,
            "resolution": int(st.tg_resolution) if st else 512,
            "include_soil_plane": True,
        }
        res = apply_treegen_studio(context, {"kind": "treegen_studio", "parameters": params})
        if not res.get("ok"):
            self.report({"ERROR"}, str(res.get("message") or "Ground generation failed"))
            return {"CANCELLED"}
        return {"FINISHED"}


class ANGELO_OT_treegen_water(bpy.types.Operator):
    """Generate tiling ocean wave PBR plane (Phillips / Tessendorf spectrum)"""
    bl_idname = "angelo.treegen_water"
    bl_label = "Generate Ocean Water PBR"
    bl_description = "Generate a tiling ocean wave PBR water surface using a Phillips wave spectrum"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        st = getattr(context.window_manager, "angelo_foliage_studio", None)
        params = {
            "operation": "GENERATE_WATER",
            "water_metres": float(st.tg_water_metres) if st else 32.0,
            "water_wind": float(st.tg_water_wind) if st else 10.0,
            "water_choppiness": float(st.tg_water_choppiness) if st else 1.0,
            "resolution": int(st.tg_resolution) if st else 512,
            "seed": int(st.tg_seed) if st else 1,
        }
        res = apply_treegen_studio(context, {"kind": "treegen_studio", "parameters": params})
        if not res.get("ok"):
            self.report({"ERROR"}, str(res.get("message") or "Water generation failed"))
            return {"CANCELLED"}
        return {"FINISHED"}


class ANGELO_OT_treegen_bake_lods(bpy.types.Operator):
    """Generate parametric LOD1/LOD2 and optional textured octahedral impostor for the active TreeGen asset"""
    bl_idname = "angelo.treegen_bake_lods"
    bl_label = "Bake Botanical LODs"
    bl_description = "Generate parametric LOD1 and LOD2 meshes and an optional textured octahedral impostor"
    bl_options = {"REGISTER", "UNDO"}

    include_impostor: BoolProperty(name="Include Octahedral Impostor", default=True, options={"SKIP_SAVE"})

    def execute(self, context):
        res = apply_treegen_studio(context, {
            "kind": "treegen_studio",
            "parameters": {"operation": "BAKE_LODS", "include_impostor": bool(self.include_impostor)},
        })
        if not res.get("ok"):
            self.report({"ERROR"}, str(res.get("message") or "LOD bake failed"))
            return {"CANCELLED"}
        return {"FINISHED"}


class ANGELO_OT_treegen_sync_active(bpy.types.Operator):
    """Load the active TreeGen object's stored recipe into Foliage Studio's Botany controls"""
    bl_idname = "angelo.treegen_sync_active"
    bl_label = "Load Active Recipe"
    bl_description = "Load the active botanical asset's recipe settings into the Botany controls"
    bl_options = {"INTERNAL"}

    def execute(self, context):
        st = getattr(context.window_manager, "angelo_foliage_studio", None)
        active = getattr(context, "active_object", None)
        if st is None or active is None:
            return {"CANCELLED"}
        raw = active.get(tg_spec.TREEGEN_RECIPE_KEY)
        if not isinstance(raw, str) or not raw:
            return {"CANCELLED"}
        rec = json.loads(raw)
        if rec.get("species"):
            st.tg_species = str(rec["species"])[:64]
        nums = rec.get("num_settings") or {}
        txts = rec.get("text_settings") or {}
        if "seed" in nums:
            st.tg_seed = max(0, min(1000000, int(round(float(nums["seed"])))))
        st.tg_height = float(nums.get("height", 0.0))
        st.tg_autumn = max(0.0, min(1.0, float(nums.get("autumn", 0.0))))
        st.tg_density = max(0.0, min(1.8, float(nums.get("density", 1.0))))
        st.tg_leaf_size = max(0.0, min(0.8, float(nums.get("leafSize", 0.0))))
        st.tg_droop = max(0.0, min(2.0, float(nums.get("droop", 0.0))))
        if txts.get("habit") in tg_spec.TREE_HABITS:
            st.tg_habit = txts["habit"]
        if txts.get("detail"):
            st.tg_detail = "CLOSEUP" if str(txts["detail"]).lower() == "closeup" else "BALANCED"
        res_str = str(int(rec.get("resolution", 512)))
        if res_str in {"256", "512", "1024", "2048"}:
            st.tg_resolution = res_str
        if rec.get("shader_mode") in tg_spec.SHADER_MODES:
            st.tg_shader_mode = rec["shader_mode"]
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_treegen_grow,
    ANGELO_OT_treegen_pick_species,
    ANGELO_OT_treegen_sync_active,
    ANGELO_OT_treegen_ground,
    ANGELO_OT_treegen_water,
    ANGELO_OT_treegen_bake_lods,
)
