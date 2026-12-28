# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Thin Undoable Blender Operators for Painterly Foliage (F3 search, 3D View Angelo submenu, Foliage Studio)."""

import bpy

from ...ui_text import iface_
from . import build_ops, gn_builder, look_math, ops, presets
from .ops_helpers import resolve_canopy_object
from .spec import BACKFACE_MODES, BRUSH_STYLES, CARD_MODES, MAX_CARDS_CEILING, MODIFIER_NAME, NORMAL_SOURCES, SHADOW_SOURCES

_PRESET_ITEMS = [(k, v["label"], v["label"]) for k, v in presets.TREE_PRESET_DEFS.items()]
_BRUSH_ITEMS = [(k, k.replace("_", " ").title(), k) for k in BRUSH_STYLES if k != "CUSTOM"]
_PALETTE_ITEMS = [(k, v["label"], v["label"]) for k, v in presets.PALETTE_DEFS.items()]
_CARD_MODE_ITEMS = [(k, k.title(), k) for k in CARD_MODES]
_SHADOW_ITEMS = [(k, k.title(), k) for k in SHADOW_SOURCES]
_NORMAL_SRC_ITEMS = [(k, k.title(), k) for k in NORMAL_SOURCES]
_BACKFACE_ITEMS = [(k, k.replace("_", " ").title(), k) for k in BACKFACE_MODES]


def _err_msg(res):
    return str(res.get("message") or res.get("error") or "Operation failed")


def _scene_recommended_bounces(context):
    """Compute highest recommended Cycles transparent bounce count across scene canopies (min 48)."""
    best = 48
    for o in getattr(context.scene, "objects", ()):
        mod = o.modifiers.get(MODIFIER_NAME)
        if mod is None or mod.type != "NODES" or o.type != "MESH" or o.data is None:
            continue
        vals = gn_builder.read_modifier_inputs(mod)
        meta = build_ops.read_meta(o) or {}
        area = build_ops.mesh_surface_area(o.data)
        radius = build_ops.mesh_bounding_radius(o.data)
        est = look_math.estimate_card_count(area, float(vals.get("Density", 48.0)), meta.get("max_cards", MAX_CARDS_CEILING))
        crossings = look_math.estimate_transparent_crossings(est, float(vals.get("Card Size", 0.46)), radius)
        best = max(best, look_math.recommended_transparent_bounces(crossings))
    return best


class ANGELO_OT_painterly_foliage_quick(bpy.types.Operator):
    """Quick Painterly Tree, Dress Canopy Proxy, or Restyle Existing Tree action."""

    bl_idname = "angelo.painterly_foliage_quick"
    bl_label = "Painterly Foliage Quick Action"
    bl_description = "Create a stylized painterly anime tree, dress a canopy proxy, or restyle an existing tree"
    bl_options = {"REGISTER", "UNDO"}

    action: bpy.props.EnumProperty(
        name="Action",
        items=(
            ("CREATE_TREE", "Create Painterly Tree", "Create a procedural stylized anime tree with smooth canopy normals"),
            ("DRESS_PROXY", "Dress Canopy Proxy", "Scatter painterly brush-cutout leaf cards on the selected proxy mesh"),
            ("RESTYLE_MESH", "Restyle Existing Tree", "Transfer smooth canopy normals and painterly shading onto the active tree"),
            ("BAKE_GAME_READY", "Bake Game-Ready LODs", "Bake custom split normals, UV0..2, Col and LOD0-LOD2 for game engines"),
            ("FIX_BOUNCES", "Fix Cycles Transparent Bounces", "Raise Cycles transparent_max_bounces for dense overlapping leaf cards"),
            ("REMOVE", "Remove Painterly Foliage", "Remove the active painterly foliage tree or canopy modifier"),
        ),
        default="CREATE_TREE",
    )
    preset: bpy.props.StringProperty(default="BROADLEAF")
    brush_style: bpy.props.StringProperty(default="")
    palette: bpy.props.StringProperty(default="")
    card_mode: bpy.props.StringProperty(default="FANNED")
    density_scale: bpy.props.FloatProperty(default=1.0, min=0.2, max=4.0)
    wind_strength: bpy.props.FloatProperty(default=0.28, min=0.0, max=2.0)
    wind_speed: bpy.props.FloatProperty(default=1.2, min=0.0, max=8.0)

    def execute(self, context):
        active = getattr(context, "active_object", None)
        if self.action == "FIX_BOUNCES":
            cycles = getattr(context.scene, "cycles", None)
            if cycles is None or not hasattr(cycles, "transparent_max_bounces"):
                self.report({"ERROR"}, iface_("Cycles render settings are unavailable in this scene"))
                return {"CANCELLED"}
            target_b = _scene_recommended_bounces(context)
            cycles.transparent_max_bounces = max(int(cycles.transparent_max_bounces), target_b)
            self.report({"INFO"}, iface_("Cycles transparent bounces set to {n}", n=cycles.transparent_max_bounces))
            return {"FINISHED"}

        params = {"operation": self.action}
        if self.action == "CREATE_TREE":
            cfg = presets.resolve_tree_preset(self.preset or "BROADLEAF")
            params.update({
                "preset": self.preset or "BROADLEAF",
                "brush_style": self.brush_style or cfg["brush_style"],
                "palette": self.palette or cfg["palette"],
                "card_density": float(cfg["card_density"]) * float(self.density_scale),
                "card_mode": self.card_mode or "FANNED",
                "wind_strength": float(self.wind_strength),
                "wind_speed": float(self.wind_speed),
            })
        elif self.action == "DRESS_PROXY":
            if active is None or active.type != "MESH":
                self.report({"ERROR"}, iface_("Select a mesh proxy object first"))
                return {"CANCELLED"}
            cfg = presets.resolve_tree_preset(self.preset or "BROADLEAF")
            params.update({
                "proxy_object": active.name,
                "brush_style": self.brush_style or cfg["brush_style"],
                "palette": self.palette or cfg["palette"],
                "card_density": float(cfg["card_density"]) * float(self.density_scale),
                "card_mode": self.card_mode or "FANNED",
                "wind_strength": float(self.wind_strength),
                "wind_speed": float(self.wind_speed),
            })
        elif self.action == "RESTYLE_MESH":
            if active is None or active.type != "MESH":
                self.report({"ERROR"}, iface_("Select a tree or foliage mesh first"))
                return {"CANCELLED"}
            params.update({"source_object": active.name, "palette": self.palette or "SUMMER_MEADOW"})
            if self.brush_style:
                params["brush_style"] = self.brush_style
        else:
            if active is None:
                self.report({"ERROR"}, iface_("Select a Painterly Foliage object first"))
                return {"CANCELLED"}
            params["target_object"] = active.name

        res = ops.execute_painterly_foliage(context, params)
        if not res.get("ok"):
            self.report({"ERROR"}, _err_msg(res))
            return {"CANCELLED"}
        self.report({"INFO"}, iface_("Painterly Foliage: {op} complete", op=self.action))
        return {"FINISHED"}


class ANGELO_OT_painterly_foliage_create_tree(bpy.types.Operator):
    """Create a stylized anime/painterly 3D tree with smooth canopy normals and brush-cutout leaves."""

    bl_idname = "angelo.painterly_foliage_create_tree"
    bl_label = "Create Painterly Anime Tree"
    bl_description = "Generate a stylized multi-lobe painterly tree with smooth canopy normal transfer"
    bl_options = {"REGISTER", "UNDO"}

    preset: bpy.props.EnumProperty(name="Preset", items=_PRESET_ITEMS, default="BROADLEAF")
    palette: bpy.props.EnumProperty(name="Palette", items=[("AUTO", "Preset Default", "Use preset palette")] + _PALETTE_ITEMS, default="AUTO")
    brush_style: bpy.props.EnumProperty(name="Brush", items=[("AUTO", "Preset Default", "Use preset brush")] + _BRUSH_ITEMS, default="AUTO")
    card_mode: bpy.props.EnumProperty(name="Card Mode", items=_CARD_MODE_ITEMS, default="FANNED")
    shadow_source: bpy.props.EnumProperty(name="Shadows", items=_SHADOW_ITEMS, default="PROXY")
    height_m: bpy.props.FloatProperty(name="Height (m)", default=0.0, min=0.0, max=40.0, description="0 uses preset default height")
    seed: bpy.props.IntProperty(name="Seed", default=7, min=0, max=1000000)

    def execute(self, context):
        params = {
            "operation": "CREATE_TREE",
            "preset": self.preset,
            "card_mode": self.card_mode,
            "shadow_source": self.shadow_source,
            "seed": int(self.seed),
        }
        if self.palette != "AUTO":
            params["palette"] = self.palette
        if self.brush_style != "AUTO":
            params["brush_style"] = self.brush_style
        if self.height_m >= 0.4:
            params["height_m"] = float(self.height_m)
        res = ops.execute_painterly_foliage(context, params)
        if not res.get("ok"):
            self.report({"ERROR"}, _err_msg(res))
            return {"CANCELLED"}
        self.report({"INFO"}, iface_("Created {name} (~{cards} cards)", name=res.get("root_object") or res.get("object"), cards=res.get("estimated_cards", 0)))
        return {"FINISHED"}


class ANGELO_OT_painterly_foliage_dress_proxy(bpy.types.Operator):
    """Dress the active proxy mesh with painterly brush-cutout leaf cards and smooth canopy normals."""

    bl_idname = "angelo.painterly_foliage_dress_proxy"
    bl_label = "Dress Canopy Proxy (Painterly)"
    bl_description = "Turn any selected mesh volume into a painterly anime canopy, bush or cloud"
    bl_options = {"REGISTER", "UNDO"}

    brush_style: bpy.props.EnumProperty(name="Brush", items=_BRUSH_ITEMS, default="GOUACHE_CLUSTER")
    palette: bpy.props.EnumProperty(name="Palette", items=_PALETTE_ITEMS, default="SUMMER_MEADOW")
    card_mode: bpy.props.EnumProperty(name="Card Mode", items=_CARD_MODE_ITEMS, default="FANNED")
    shadow_source: bpy.props.EnumProperty(name="Shadows", items=_SHADOW_ITEMS, default="PROXY")
    in_place: bpy.props.BoolProperty(name="In Place", default=True)
    seed: bpy.props.IntProperty(name="Seed", default=7, min=0, max=1000000)

    @classmethod
    def poll(cls, context):
        active = getattr(context, "active_object", None)
        if active is None or active.type != "MESH":
            cls.poll_message_set("Select a mesh proxy object first")
            return False
        return True

    def execute(self, context):
        active = context.active_object
        res = ops.execute_painterly_foliage(context, {
            "operation": "DRESS_PROXY",
            "proxy_object": active.name,
            "brush_style": self.brush_style,
            "palette": self.palette,
            "card_mode": self.card_mode,
            "shadow_source": self.shadow_source,
            "in_place": bool(self.in_place),
            "seed": int(self.seed),
        })
        if not res.get("ok"):
            self.report({"ERROR"}, _err_msg(res))
            return {"CANCELLED"}
        self.report({"INFO"}, iface_("Dressed {name} (~{cards} cards)", name=res.get("object"), cards=res.get("estimated_cards", 0)))
        return {"FINISHED"}


class ANGELO_OT_painterly_foliage_restyle_mesh(bpy.types.Operator):
    """Restyle an existing tree or foliage mesh with smooth canopy normals and painterly NPR shading."""

    bl_idname = "angelo.painterly_foliage_restyle_mesh"
    bl_label = "Restyle Tree as Painterly Anime"
    bl_description = "Bake smooth canopy-lobe normals and apply painterly NPR foliage shading to an existing tree"
    bl_options = {"REGISTER", "UNDO"}

    palette: bpy.props.EnumProperty(name="Palette", items=_PALETTE_ITEMS, default="SUMMER_MEADOW")
    normal_source: bpy.props.EnumProperty(name="Normal Source", items=_NORMAL_SRC_ITEMS, default="LOBES")
    in_place: bpy.props.BoolProperty(name="In Place", default=False)

    @classmethod
    def poll(cls, context):
        active = getattr(context, "active_object", None)
        if active is None or active.type != "MESH":
            cls.poll_message_set("Select an existing tree or foliage mesh first")
            return False
        return True

    def execute(self, context):
        active = context.active_object
        res = ops.execute_painterly_foliage(context, {
            "operation": "RESTYLE_MESH",
            "source_object": active.name,
            "palette": self.palette,
            "normal_source": self.normal_source,
            "in_place": bool(self.in_place),
        })
        if not res.get("ok"):
            self.report({"ERROR"}, _err_msg(res))
            return {"CANCELLED"}
        self.report({"INFO"}, iface_("Restyled {name} ({v} verts)", name=res.get("object"), v=res.get("updated_vertices", 0)))
        return {"FINISHED"}


class ANGELO_OT_painterly_foliage_bake_game_ready(bpy.types.Operator):
    """Bake a live painterly canopy into custom-normal game-ready LOD0-LOD2 meshes."""

    bl_idname = "angelo.painterly_foliage_bake_game_ready"
    bl_label = "Bake Painterly Canopy (Game-Ready)"
    bl_description = "Bake realized leaf cards, custom split normals, UV0..2, vertex colors & LOD0-LOD2"
    bl_options = {"REGISTER", "UNDO"}

    lod_count: bpy.props.IntProperty(name="LOD Count", default=3, min=1, max=4)
    backface_mode: bpy.props.EnumProperty(name="Backfaces", items=_BACKFACE_ITEMS, default="DUPLICATE")

    @classmethod
    def poll(cls, context):
        active = getattr(context, "active_object", None)
        canopy = resolve_canopy_object(active) if active is not None else None
        if canopy is None or canopy.modifiers.get(MODIFIER_NAME) is None:
            cls.poll_message_set("Select a live Painterly Foliage tree or canopy first")
            return False
        return True

    def execute(self, context):
        active = context.active_object
        res = ops.execute_painterly_foliage(context, {
            "operation": "BAKE_GAME_READY",
            "target_object": active.name,
            "lod_count": int(self.lod_count),
            "backface_mode": self.backface_mode,
        })
        if not res.get("ok"):
            self.report({"ERROR"}, _err_msg(res))
            return {"CANCELLED"}
        self.report({"INFO"}, iface_("Baked {n} LODs for {name}", n=len(res.get("lod_objects") or ()), name=res.get("object")))
        return {"FINISHED"}


def draw_foliage_studio_box(layout, context):
    """Draw compact Painterly Trees & Canopies quick box in Foliage Studio Biomes tab."""
    active = getattr(context, "active_object", None)
    has_mesh = bool(active is not None and active.type == "MESH")
    pfbox = layout.box()
    pfbox.label(text=iface_("Painterly Trees & Canopies"), icon="BRUSH_DATA", translate=False)
    pfrow = pfbox.row(align=True)
    op_pt = pfrow.operator("angelo.painterly_foliage_quick", text=iface_("New Tree"), translate=False)
    op_pt.action = "CREATE_TREE"
    sub = pfrow.row(align=True)
    sub.enabled = has_mesh
    op_pd = sub.operator("angelo.painterly_foliage_quick", text=iface_("Dress Proxy"), translate=False)
    op_pd.action = "DRESS_PROXY"
    op_pr = sub.operator("angelo.painterly_foliage_quick", text=iface_("Restyle"), translate=False)
    op_pr.action = "RESTYLE_MESH"
    op_card = pfbox.operator("angelo.anime_card", text=iface_("Open Painterly Foliage…"), icon="OUTLINER_OB_CURVES", translate=False)
    op_card.target_tab = "painterly_foliage"


CLASSES = (
    ANGELO_OT_painterly_foliage_quick,
    ANGELO_OT_painterly_foliage_create_tree,
    ANGELO_OT_painterly_foliage_dress_proxy,
    ANGELO_OT_painterly_foliage_restyle_mesh,
    ANGELO_OT_painterly_foliage_bake_game_ready,
)
