# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Operators powering Angelo Foliage Studio (interactive sidebar + headless/agent execution)."""

import json

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty

from . import (
    foliage_approval, foliage_brush, foliage_gen_ops, foliage_gen_spec, foliage_library,
    foliage_props, foliage_spec, foliage_stroke, foliage_system, grant_guard, live_windows,
    scatter_card, scatter_realize, scatter_spec, scatter_system, scatter_wind, sidebar_tab,
)
from .foliage_approval import (  # noqa: F401
    _PAID_APPROVALS, _PAID_APPROVAL_TTL_S, _paid_approval_binding, _provider_key, clear_paid_approvals,
)
from .foliage_props import ANGELO_PG_foliage_studio, MASK_ITEMS, SYNC_FIELDS, TAB_ITEMS  # noqa: F401
from .ui_text import iface_, n_

BAD_ACTION = n_("Unknown foliage action: {action}")
PAID_SCRIPT_REFUSAL = n_("AI Foliage generation requires your own click in Angelo to confirm provider cost")
PAID_APPROVAL_REQUIRED = n_("Paid AI Foliage generation requires confirming the cost dialog for this photo, provider, and detail budget")


class ANGELO_OT_foliage_studio(bpy.types.Operator):
    """Open the Angelo Foliage Studio sidebar in the 3D Viewport"""
    bl_idname = "angelo.foliage_studio"
    bl_label = "Foliage Studio"
    bl_description = "Open Angelo Foliage Studio to paint multi-species foliage or generate plants from photos"
    bl_options = {"REGISTER"}

    tab: StringProperty(name="Tab", default="", options={"SKIP_SAVE"})
    photo_path: StringProperty(name="Photo", default="", options={"SKIP_SAVE"})
    start_paint: BoolProperty(name="Start Painting", default=False, options={"SKIP_SAVE"})

    def execute(self, context):
        settings = getattr(context.window_manager, "angelo_foliage_studio", None)
        if settings is not None:
            tab_u = str(self.tab or "").strip().upper()
            if tab_u in {"PAINT", "BOTANY", "GENERATE", "BIOMES"}:
                settings.tab = tab_u
            elif tab_u in {"GROWTH", "BOTANICAL"}:
                settings.tab = "BIOMES"
            if self.photo_path:
                settings.gen_photo_path = self.photo_path
                settings.tab = "GENERATE"
        area = (context.area if context.area and context.area.type == "VIEW_3D"
                else live_windows.largest_area(context.window))
        if area is not None:
            sidebar_tab.show(context.window, area, "Foliage")
            if self.start_paint and not foliage_brush.is_painting() and not bpy.app.background:
                system = foliage_system.find_target_system(context)
                if system is not None:
                    region = next((r for r in area.regions if r.type == "WINDOW"), None)
                    if region is not None:
                        with context.temp_override(window=context.window, area=area, region=region):
                            bpy.ops.angelo.foliage_brush("INVOKE_DEFAULT", system=system.name)
        return {"FINISHED"}


class ANGELO_OT_foliage_object_mode(bpy.types.Operator):
    """Switch to Object Mode so Foliage Studio can paint"""
    bl_idname = "angelo.foliage_object_mode"
    bl_label = "Switch to Object Mode"
    bl_description = "Return to Object Mode to paint or edit foliage"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        if context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        return {"FINISHED"}


class ANGELO_OT_foliage_toggle_paint(bpy.types.Operator):
    """Start or stop the interactive Foliage Brush"""
    bl_idname = "angelo.foliage_toggle_paint"
    bl_label = "Toggle Foliage Paint"
    bl_description = "Start painting foliage in the 3D Viewport, or stop the active Foliage Brush"
    bl_options = {"REGISTER"}

    system: StringProperty(name="System", default="", options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT"

    def execute(self, context):
        if foliage_brush.is_painting():
            foliage_brush.request_stop()
            if context.area:
                context.area.tag_redraw()
            return {"FINISHED"}
        system = foliage_props.resolve_system(context, self.system)
        if system is None:
            selected = [o for o in context.selected_objects if o.type in {"MESH", "CURVES", "EMPTY"}
                        and scatter_wind.system_of(o) is None]
            active = context.active_object
            plants = [o for o in selected if o != active] if len(selected) >= 2 else selected
            surf = foliage_props.auto_ground_surface(context, plants)
            if surf is not None and plants:
                try:
                    system, _idx = foliage_system.add_species(context, None, plants, name=plants[0].name, surface=surf)
                    bpy.ops.ed.undo_push(message="Create Foliage System")  # i18n: undo history entry, named in English
                except scatter_spec.ScatterError as err:
                    self.report({"ERROR"}, scatter_spec.shown(err))
                    return {"CANCELLED"}
            else:
                self.report({"WARNING"}, iface_("Add at least one plant to the palette or generate one from a photo"))
                return {"CANCELLED"}
        if bpy.app.background:
            return {"FINISHED"}
        area = (context.area if context.area and context.area.type == "VIEW_3D"
                else live_windows.largest_area(context.window))
        region = next((r for r in area.regions if r.type == "WINDOW"), None) if area else None
        if region is None:
            self.report({"WARNING"}, iface_("Open a 3D Viewport to paint foliage"))
            return {"CANCELLED"}
        with context.temp_override(window=context.window, area=area, region=region):
            if bpy.ops.angelo.foliage_brush.poll():
                bpy.ops.angelo.foliage_brush("INVOKE_DEFAULT", system=system.name)
        return {"FINISHED"}


class ANGELO_OT_foliage_species_op(bpy.types.Operator):
    """Manage species in the active Foliage Palette or My Foliage Library"""
    bl_idname = "angelo.foliage_species_op"
    bl_label = "Edit Foliage Palette"
    bl_description = "Add, remove, toggle, solo, mix, save or import species in the Foliage palette"
    bl_options = {"REGISTER", "UNDO"}

    action: StringProperty(name="Action", default="ADD_SELECTION", options={"SKIP_SAVE"})
    system: StringProperty(name="System", default="", options={"SKIP_SAVE"})
    surface: StringProperty(name="Surface", default="", options={"SKIP_SAVE"})
    objects: StringProperty(name="Objects JSON", default="", options={"SKIP_SAVE"})
    species: StringProperty(name="Species", default="", options={"SKIP_SAVE"})
    index: IntProperty(name="Index", default=-1, options={"SKIP_SAVE"})
    delta: FloatProperty(name="Delta", default=0.0, options={"SKIP_SAVE"})
    field: StringProperty(name="Field", default="", options={"SKIP_SAVE"})
    value_float: FloatProperty(name="Value", default=0.0, options={"SKIP_SAVE"})
    value_bool: BoolProperty(name="Flag", default=False, options={"SKIP_SAVE"})
    value_str: StringProperty(name="Text", default="", options={"SKIP_SAVE"})
    fields_json: StringProperty(name="Fields JSON", default="", options={"SKIP_SAVE"})

    def execute(self, context):
        settings = getattr(context.window_manager, "angelo_foliage_studio", None)
        system = foliage_props.resolve_system(context, self.system)
        try:
            if self.action == "ADD_LIBRARY":
                plant = foliage_library.import_library_plant(context, self.value_str)
                surf = bpy.data.objects.get(self.surface) if self.surface else (
                    None if system is not None else foliage_props.auto_ground_surface(context, [plant]))
                if system is None and surf is None:
                    self.report({"INFO"}, iface_("Imported {name} into scene", name=plant.name))
                    return {"FINISHED"}
                system, idx = foliage_system.add_species(context, system, [plant], name=plant.name, surface=surf)
                if settings is not None:
                    settings.active_species = idx
                return {"FINISHED"}
            if self.action == "DELETE_LIBRARY":
                return {"FINISHED"} if foliage_library.delete_library_plant(self.value_str) else {"CANCELLED"}
            if self.action == "SAVE_TO_LIBRARY":
                target = None
                if system is not None:
                    pal = foliage_system.read_palette(system)
                    idx = self.index if 0 <= self.index < len(pal) else (
                        min(settings.active_species, len(pal) - 1) if settings and pal else 0)
                    if 0 <= idx < len(pal):
                        objs = [bpy.data.objects.get(n) for n in pal[idx].get("objects", ())]
                        target = next((o for o in objs if o is not None and o.type == "MESH"), None)
                if target is None and context.active_object and context.active_object.type == "MESH":
                    target = context.active_object
                if target is None:
                    self.report({"WARNING"}, iface_("Select a mesh plant to save to My Library"))
                    return {"CANCELLED"}
                saved = foliage_library.save_plant_asset(target)
                self.report({"INFO"}, iface_("Saved {name} to Foliage Library", name=target.name))
                return {"FINISHED"} if saved.get("blend_path") else {"CANCELLED"}
            if self.action == "ADD_SELECTION":
                explicit_objs = [bpy.data.objects.get(n) for n in (json.loads(self.objects) if self.objects else [])]
                explicit_objs = [o for o in explicit_objs if o is not None]
                surf_explicit = bpy.data.objects.get(self.surface) if self.surface else None
                if explicit_objs:
                    plants = explicit_objs
                else:
                    selected = [o for o in context.selected_objects if o.type in {"MESH", "CURVES", "EMPTY"}
                                and scatter_wind.system_of(o) is None]
                    if system is None:
                        active = context.active_object
                        plants = ([o for o in selected if o != active]
                                  if (surf_explicit is None and len(selected) >= 2) else selected)
                    else:
                        cur_surf = scatter_system.get_input(system, "Surface")
                        plants = [o for o in selected if o != cur_surf]
                if not plants:
                    raise scatter_spec.refusal(foliage_system.SELECT_PLANTS, code="VALIDATION")
                surf = surf_explicit or (None if system is not None else foliage_props.auto_ground_surface(context, plants))
                if system is None and surf is None:
                    raise scatter_spec.refusal(foliage_system.NO_SURFACE, code="VALIDATION")
                system, idx = foliage_system.add_species(
                    context, system, plants, name=self.species or plants[0].name, surface=surf)
                if settings is not None:
                    settings.active_species = idx
                return {"FINISHED"}
            if system is None:
                return {"CANCELLED"}
            palette = foliage_system.read_palette(system)
            if self.species:
                idx = foliage_spec.resolve_species_index(palette, self.species)
                idx = -1 if idx is None else idx
            else:
                idx = self.index if 0 <= self.index < len(palette) else (
                    min(settings.active_species, len(palette) - 1) if settings else 0)
            if self.action == "REMOVE" and 0 <= idx < len(palette):
                foliage_system.remove_species(context, system, idx)
                if settings is not None:
                    settings.active_species = max(0, min(settings.active_species, len(palette) - 2))
            elif self.action == "SELECT" and 0 <= idx < len(palette):
                if settings is not None:
                    settings.active_species = idx
            elif self.action == "TOGGLE_ENABLE" and 0 <= idx < len(palette):
                palette[idx]["enabled"] = not palette[idx].get("enabled", True)
                foliage_system.save_palette(system, palette)
            elif self.action == "SOLO" and 0 <= idx < len(palette):
                for i, sp in enumerate(palette):
                    sp["enabled"] = (i == idx)
                foliage_system.save_palette(system, palette)
                if settings is not None:
                    settings.active_species = idx
            elif self.action == "CHECK_ALL":
                for sp in palette:
                    sp["enabled"] = True
                foliage_system.save_palette(system, palette)
            elif self.action == "UNCHECK_ALL":
                for sp in palette:
                    sp["enabled"] = False
                foliage_system.save_palette(system, palette)
            elif self.action == "ADJUST_MIX" and 0 <= idx < len(palette):
                palette[idx]["mix_weight"] = max(0.1, min(100.0, float(palette[idx].get("mix_weight", 1.0)) + float(self.delta)))
                foliage_system.save_palette(system, palette)
            elif self.action == "SET_FIELD" and 0 <= idx < len(palette):
                updates = json.loads(self.fields_json) if self.fields_json else (
                    {self.field: (bool(self.value_bool) if self.field in {"yaw", "use_height", "enabled"}
                                  else (self.value_str if self.field in {"group", "name"} else float(self.value_float)))}
                    if self.field else {})
                if not updates:
                    return {"CANCELLED"}
                palette[idx] = foliage_spec.normalize_species({**palette[idx], **updates}, idx)
                if any(k in SYNC_FIELDS for k in updates):
                    foliage_system.sync_palette(context, system, palette, old_to_new={i: i for i in range(len(palette))})
                else:
                    foliage_system.save_palette(system, palette)
            else:
                self.report({"ERROR"}, iface_(BAD_ACTION, action=self.action))
                return {"CANCELLED"}
        except (scatter_spec.ScatterError, ValueError, OSError) as err:
            self.report({"ERROR"}, scatter_spec.shown(err) if isinstance(err, scatter_spec.ScatterError) else str(err))
            return {"CANCELLED"}
        return {"FINISHED"}


class ANGELO_OT_foliage_edit_op(bpy.types.Operator):
    """Run one-click Foliage Fill, Biome preset, Selection edit, Wind preset, or Viewport action"""
    bl_idname = "angelo.foliage_edit_op"
    bl_label = "Foliage Action"
    bl_description = "Fill surface or mask, apply biome rules, edit selected instances, set wind, or realize foliage"
    bl_options = {"REGISTER", "UNDO"}

    action: StringProperty(name="Action", default="FILL_SURFACE", options={"SKIP_SAVE"})
    system: StringProperty(name="System", default="", options={"SKIP_SAVE"})
    value: StringProperty(name="Value", default="", options={"SKIP_SAVE"})
    density: FloatProperty(name="Density", default=-1.0, min=-1.0, max=500.0, options={"SKIP_SAVE"})
    seed: IntProperty(name="Seed", default=0, min=0, options={"SKIP_SAVE"})
    confirm: BoolProperty(name="Confirm Large Realize", default=False, options={"SKIP_SAVE"})

    def invoke(self, context, event):
        if self.action == "REALIZE" and not self.confirm:
            system = foliage_props.resolve_system(context, self.system)
            if system is not None and scatter_realize.record(system) is None:
                try:
                    if scatter_realize.estimate(context, system) > scatter_realize.ASK_ABOVE:
                        return context.window_manager.invoke_confirm(self, event)
                except Exception:
                    pass
        return self.execute(context)

    def execute(self, context):
        settings = getattr(context.window_manager, "angelo_foliage_studio", None)
        system = foliage_props.resolve_system(context, self.system)
        if system is None:
            self.report({"WARNING"}, iface_("No active foliage system"))
            return {"CANCELLED"}
        try:
            if self.action == "FILL_SURFACE":
                surface = scatter_system.get_input(system, "Surface")
                dens = (float(self.density) if self.density > 0.0 else
                        (float(settings.density) if (settings and settings.use_brush_density) else None))
                res = foliage_system.fill_surface(
                    context, system, surface, density_override=dens, mask_attr=self.value or "", seed=int(self.seed),
                    keep_apart=bool(settings.keep_apart) if settings else True,
                    spacing_pct=float(settings.spacing_pct) if settings else 100.0,
                    strength=float(settings.strength) if settings else 1.0)
                self.report({"INFO"}, iface_("Filled {count} instances", count=res["placed"]))
            elif self.action == "APPLY_BIOME":
                biomes = scatter_card.presets()
                preset_key = self.value or (settings.biome_preset if settings else "")
                if preset_key not in biomes:
                    self.report({"ERROR"}, iface_("Unknown biome preset: {name}", name=preset_key))
                    return {"CANCELLED"}
                palette = foliage_system.read_palette(system)
                foliage_approval.apply_biome_layers_to_palette(palette, biomes[preset_key].get("layers", []))
                foliage_system.sync_palette(context, system, palette, old_to_new={i: i for i in range(len(palette))})
                self.report({"INFO"}, iface_("Applied biome preset {name}", name=preset_key))
            elif self.action == "DELETE_SELECTED":
                self.report({"INFO"}, iface_("Deleted {count} instances", count=foliage_system.delete_selected_points(system)))
            elif self.action == "SNAP_SELECTED":
                self.report({"INFO"}, iface_("Snapped {count} instances", count=foliage_system.snap_selected_to_surface(context, system)))
            elif self.action == "CLEAR_SELECTION":
                foliage_system.set_selected_indices(system, (), mode="CLEAR")
            elif self.action == "SELECT_ALL":
                foliage_system.set_selected_indices(system, range(len(system.data.vertices)), mode="REPLACE")
            elif self.action == "WIND_PRESET":
                presets_deg = {"off": 0.0, "gentle": 3.0, "moderate": 7.0, "strong": 14.0}
                if self.value not in presets_deg:
                    self.report({"ERROR"}, iface_("Unknown wind preset: {name}", name=self.value))
                    return {"CANCELLED"}
                scatter_wind.apply(context, system, strength=presets_deg[self.value])
            elif self.action == "TOGGLE_PROXY":
                scatter_system.set_inputs(system, {"Proxy": not bool(scatter_system.get_input(system, "Proxy"))})
            elif self.action == "REALIZE":
                if scatter_realize.record(system) is not None:
                    scatter_realize.restore(context, system)
                else:
                    scatter_realize.realize(context, system, confirm=True)
            else:
                self.report({"ERROR"}, iface_(BAD_ACTION, action=self.action))
                return {"CANCELLED"}
        except scatter_spec.ScatterError as err:
            self.report({"ERROR"}, scatter_spec.shown(err))
            return {"CANCELLED"}
        return {"FINISHED"}


class ANGELO_OT_foliage_generate(bpy.types.Operator):
    """Turn one plant photo into a game-ready paintable foliage asset"""
    bl_idname = "angelo.foliage_generate"
    bl_label = "Generate Foliage from Photo"
    bl_description = "Analyze a plant photo, cut out parts, build curved quad foliage with PBR & wind mask, and add to palette"
    bl_options = {"REGISTER", "UNDO"}

    filepath: StringProperty(name="Photo", default="", subtype="FILE_PATH", options={"SKIP_SAVE"})
    name: StringProperty(name="Name", default="", options={"SKIP_SAVE"})
    shape: EnumProperty(name="Shape", items=foliage_gen_spec.PLANT_SHAPES, default="AUTO", options={"SKIP_SAVE"})
    budget: EnumProperty(name="Detail", items=foliage_gen_spec.POLY_BUDGETS, default="MEDIUM", options={"SKIP_SAVE"})
    use_ai: BoolProperty(name="Use AI Atlas", default=False, options={"SKIP_SAVE"})
    use_volumetric: BoolProperty(name="Volumetric Buds", default=False, options={"SKIP_SAVE"})
    add_lods: BoolProperty(name="Auto-LODs", default=False, options={"SKIP_SAVE"})
    add_to_palette: BoolProperty(name="Add to Palette", default=True, options={"SKIP_SAVE"})
    save_asset: BoolProperty(name="Save to Library", default=True, options={"SKIP_SAVE"})
    seed: IntProperty(name="Seed", default=0, min=0, options={"SKIP_SAVE"})
    sync: BoolProperty(name="Synchronous", default=True, options={"SKIP_SAVE"})
    approval: StringProperty(name="Approval", default="", options={"SKIP_SAVE", "HIDDEN"})

    def _effective_params(self, context, from_ui=False):
        settings = getattr(context.window_manager, "angelo_foliage_studio", None)
        path = self.filepath or (settings.gen_photo_path if settings else "")
        name = self.name or (settings.gen_name if settings else "")
        shape = self.shape if self.properties.is_property_set("shape") else (settings.gen_shape if settings else "AUTO")
        budget = self.budget if self.properties.is_property_set("budget") else (settings.gen_budget if settings else "MEDIUM")
        use_ai = (self.use_ai if self.properties.is_property_set("use_ai")
                  else (bool(settings.gen_use_ai) if (from_ui and settings) else False))
        use_vol = (self.use_volumetric if self.properties.is_property_set("use_volumetric")
                   else (bool(settings.gen_use_volumetric) if (from_ui and settings) else False))
        add_lods = (self.add_lods if self.properties.is_property_set("add_lods")
                    else (bool(settings.gen_add_lods) if (from_ui and settings) else False))
        return path, name, shape, budget, use_ai, use_vol, add_lods

    def invoke(self, context, event):
        path, _name, shape, budget, use_ai, use_vol, add_lods = self._effective_params(context, from_ui=True)
        self.use_ai, self.use_volumetric, self.add_lods = use_ai, use_vol, add_lods
        self.approval = ""
        if not path:
            self.report({"ERROR"}, iface_("Choose a plant photo first"))
            return {"CANCELLED"}
        img_m, mesh_m = foliage_gen_ops.discover_providers() if use_ai else (None, None)
        want_vol = bool(use_vol and shape in {"AUTO", "FLOWER"} and mesh_m is not None)
        if use_ai and (img_m is not None or want_vol):
            if grant_guard.script_running():
                self.report({"ERROR"}, iface_(PAID_SCRIPT_REFUSAL))
                return {"CANCELLED"}
            self.sync = False
            self._cost_usd, self._cost_desc = foliage_gen_spec.estimate_foliage_cost(
                img_m, mesh_m, use_volumetric=want_vol, local_only=False, budget=budget)
            self.approval = foliage_approval.issue_paid_approval(
                path, img_m, mesh_m, want_vol, budget, self._cost_usd, self._cost_desc)
            return context.window_manager.invoke_props_dialog(self, width=360)
        return self.execute(context)

    def cancel(self, _context):
        foliage_approval.revoke_paid_approval(getattr(self, "approval", ""))
        self.approval = ""

    def draw(self, _context):
        col = self.layout.column(align=True)
        col.label(text=iface_("This will run a paid AI generation:"), icon="INFO", translate=False)
        col.label(text=getattr(self, "_cost_desc", ""), translate=False)

    def execute(self, context):
        path, name, shape, budget, use_ai, use_vol, add_lods = self._effective_params(context, from_ui=False)
        token = str(getattr(self, "approval", "") or "")
        self.approval = ""
        if not path:
            foliage_approval.revoke_paid_approval(token)
            self.report({"ERROR"}, iface_("Choose a plant photo first"))
            return {"CANCELLED"}
        if use_ai and grant_guard.script_running():
            foliage_approval.revoke_paid_approval(token)
            self.report({"ERROR"}, iface_(PAID_SCRIPT_REFUSAL))
            return {"CANCELLED"}
        img_m, mesh_m = foliage_gen_ops.discover_providers() if use_ai else (None, None)
        want_vol = bool(use_vol and shape in {"AUTO", "FLOWER"} and mesh_m is not None)
        if use_ai and (img_m is not None or want_vol):
            cost_usd, _ = foliage_gen_spec.estimate_foliage_cost(
                img_m, mesh_m, use_volumetric=want_vol, local_only=False, budget=budget)
            if not foliage_approval.consume_paid_approval(
                    token, path, img_m, mesh_m, want_vol, budget, cost_usd=cost_usd):
                self.report({"ERROR"}, iface_(PAID_APPROVAL_REQUIRED))
                return {"CANCELLED"}
        try:
            receipt = foliage_gen_ops.start_generation(
                context, path, name=name, shape_hint=shape, budget=budget, use_ai=use_ai, use_volumetric=use_vol,
                add_to_palette=self.add_to_palette, add_lods=add_lods, save_asset=self.save_asset,
                seed=int(self.seed), sync=bool(self.sync), providers=(img_m, mesh_m) if use_ai else None)
            self.report({"INFO"}, json.dumps(receipt, sort_keys=True))
            return {"FINISHED"}
        except (scatter_spec.ScatterError, OSError, RuntimeError, ValueError) as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}


class ANGELO_OT_foliage_cancel_generate(bpy.types.Operator):
    """Cancel an in-progress AI Photo-to-Foliage generation"""
    bl_idname = "angelo.foliage_cancel_generate"
    bl_label = "Cancel Foliage Generation"
    bl_description = "Stop the running Photo-to-Foliage AI job"
    bl_options = {"REGISTER"}

    def execute(self, _context):
        foliage_gen_ops.cancel_generation()
        return {"FINISHED"}


class ANGELO_OT_foliage_paint_generated(bpy.types.Operator):
    """Switch to the Paint tab with the newly generated plant selected and arm the brush"""
    bl_idname = "angelo.foliage_paint_generated"
    bl_label = "Paint With Generated Plant"
    bl_description = "Select the newly generated plant in the Foliage palette and start painting immediately"
    bl_options = {"REGISTER"}

    def execute(self, context):
        settings = getattr(context.window_manager, "angelo_foliage_studio", None)
        snap = foliage_gen_ops.job_snapshot()
        obj_name, system = snap.get("result_object", ""), foliage_system.find_target_system(context)
        if system is not None and obj_name:
            palette = foliage_system.read_palette(system)
            found = next((i for i, sp in enumerate(palette) if obj_name in sp.get("objects", ())), -1)
            if found >= 0:
                for i, sp in enumerate(palette):
                    sp["enabled"] = (i == found)
                foliage_system.save_palette(system, palette)
                if settings is not None:
                    settings.active_species = found
        if settings is not None:
            settings.tab, settings.tool = "PAINT", "PAINT"
        if not foliage_brush.is_painting():
            bpy.ops.angelo.foliage_toggle_paint("EXEC_DEFAULT")
        return {"FINISHED"}


HEADLESS_CLASSES = (
    ANGELO_PG_foliage_studio,
    *foliage_stroke.CLASSES,
    ANGELO_OT_foliage_species_op,
    ANGELO_OT_foliage_edit_op,
    ANGELO_OT_foliage_generate,
)

CLASSES = (
    ANGELO_PG_foliage_studio,
    *foliage_stroke.CLASSES,
    *foliage_brush.CLASSES,
    ANGELO_OT_foliage_studio,
    ANGELO_OT_foliage_object_mode,
    ANGELO_OT_foliage_toggle_paint,
    ANGELO_OT_foliage_species_op,
    ANGELO_OT_foliage_edit_op,
    ANGELO_OT_foliage_generate,
    ANGELO_OT_foliage_cancel_generate,
    ANGELO_OT_foliage_paint_generated,
)
