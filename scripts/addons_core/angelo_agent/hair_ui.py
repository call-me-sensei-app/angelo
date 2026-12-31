# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Stylized Hair card launcher, live scene bridge, and add-on registration.

Opens the non-modal ``HairCard`` corner card from the chat bar's + menu (Model group)
and F3 search via ``angelo.stylized_hair_card``. Every button invokes its Undoable
operator inside the card's bound scene and view layer (``card_scene``, ``card_identity``).
"""

import contextlib

import bpy

from . import (
    card_identity, card_keep_clear as keep, hair_card as card_mod,
    hair_hm_ops as hm_ops, hair_multiview_program as mv_ops,
    hair_panel_workflow_ops as panel_wf_ops, hair_pose_lock as pose_lock,
    hair_profile_editor as prof_ed, hair_refit_ops as refit_ops,
    hair_rig_ops as rig_ops, hair_sculpt_artist_ops as artist_ops,
    hair_sculpt_camera_trace as cam_trace, hair_sculpt_inspect as inspect_mod,
    hair_sculpt_live as hlive, hair_sculpt_mesh_brush as mesh_brush,
    hair_sculpt_ops as ops, hair_sculpt_tool as tool,
    hair_strand_gizmo as strand_gizmo, hair_strip_uv_ops as strip_uv_ops,
    hair_texture_ui as texture, hair_texture_v2_ops as tex_v2_ops,
    hair_turnaround_ops as turnaround_ops, hair_vrchat_ops as vrchat_ops,
    live_windows,
)
from .display_text import operator_reason
from .hair_sculpt_spec import HAIR_COLOR_PALETTE, PANEL_TAG, WALL_TAG
from .studios.hair_salon import guide_cage_bl_ops as gc_bl_ops
from .ui_text import iface_, n_, plural_

TITLE = n_("Stylized Hair")
WHY = n_("Draw hair curves, bridge walls, edit 2D profiles, curve-brush tips, inspect, highlight and paint strand textures")
GLYPH = "stylized_hair"
FAILED = n_("That hair action could not run")
NO_VIEW_ERR = n_("Open a 3D Viewport to draw hair guides interactively")
ADDED_PANEL = n_("Added Drawing Panel ({name})")
ADDED_STANDALONE_PANEL = n_("Added standalone Drawing Panel at 3D Cursor ({name})")
BRIDGED_WALL = n_("Bridged hair wall ({name})")
THICKENED_WALL = n_("Thickened {objects}")
MADE_BRAID = n_("Generated braid ({name})")
LOCKED_POSE = n_("Locked pose on {armature}")
BAKED_REST = n_("Mapped {objects} back to rest pose")
CLEARED_LOCK = n_("Cleared Hair Pose Lock")
APPLIED_HIGHLIGHT = n_("Applied anime hair highlight to {objects}")


def _is_hair_target(obj):
    if obj is None or obj.library is not None:
        return False
    if obj.type in {"MESH", "CURVE", "ARMATURE"}:
        return True
    return obj.type == "EMPTY" and bool(obj.get("angelo_hair_guide_cage_v1") or obj.get("angelo_hair_salon_v1"))


def _local_targets(view_layer):
    if view_layer is None:
        return []
    active = getattr(view_layer.objects, "active", None)
    selected = [obj for obj in view_layer.objects if _is_hair_target(obj) and obj.select_get(view_layer=view_layer)]
    if _is_hair_target(active) and active not in selected:
        selected.insert(0, active)
    return [obj for obj in selected if obj == active] + [obj for obj in selected if obj != active]


class Live:
    """Reads live scene state and runs Undoable Stylized Hair operators in the bound scene."""

    def __init__(self, initial_targets, scope=None):
        self._held = card_identity.Held(initial_targets)
        self.card = None
        self.scope = scope   # Launch scene and view layer (card_scene.Scope).

    def _scene_and_layer(self, host=None):
        from . import card_scene
        return card_scene.scene_and_layer(self.card, self.scope, host)

    def _resolve_targets(self, layer):
        live_selected = _local_targets(layer)
        if live_selected:
            self._held = card_identity.Held(live_selected)
            return live_selected
        resolved = [obj for obj in self._held.resolve().values() if _is_hair_target(obj)]
        if layer is not None:
            resolved = [obj for obj in resolved if layer.objects.get(obj.name) == obj]
        return resolved

    def snapshot(self):
        from . import card_scene
        _window, scene, layer = self._scene_and_layer()
        if scene is None:
            scene = card_scene.scene_of(self.card)
        targets = self._resolve_targets(layer)
        if self.card and self.card.pipeline_open and self.card.guide_cage_open:
            from types import SimpleNamespace
            from .studios.hair_salon.card_section import sync_display_state
            ctx = SimpleNamespace(scene=scene, active_object=targets[0] if targets else None, selected_objects=targets)
            sync_display_state(self.card, gc_bl_ops._resolve_active_cage_root(ctx))
        curves = [o for o in targets if o.type == "CURVE"]
        meshes = [o for o in targets if o.type == "MESH" and not o.get(PANEL_TAG)]
        walls = [o for o in meshes if o.get(WALL_TAG)]
        character_only = bool(meshes) and all(ops.is_character_mesh(o) for o in meshes) and not walls
        lock_data = pose_lock.read_pose_lock(scene) if scene is not None else None
        lock_arm, lock_target = pose_lock.resolve_pose_lock_objects(scene, lock_data) if lock_data is not None else (None, None)
        lock_valid = lock_data is not None and lock_arm is not None and lock_target is not None
        lock_id = lock_data.get("lock_id") if lock_valid else None
        bakeable_count = sum(
            1 for o in targets
            if lock_valid and o.type in {"MESH", "CURVE"} and o != lock_target and o != lock_arm
            and not o.get(PANEL_TAG) and not pose_lock.is_already_bound(o, lock_arm, lock_id=lock_id)
        )
        # Live hair telemetry for active wall thumbnail, Live/Mirror badges, and tri budget
        live_wall, mirror_on, prof_root, prof_tip = False, False, None, None
        if walls:
            rec = hlive.read_live_recipe(walls[0])
            if rec is not None:
                live_wall = bool(rec.get("live", False))
                mirror_on = bool(rec.get("mirror_x", False))
                p = rec.get("params") or {}
                prof_root = p.get("custom_profile") or p.get("profile")
                prof_tip = p.get("profile_tip")
        total_tris = 0
        if scene is not None:
            for o in scene.objects:
                if o.type == "MESH" and o.data is not None and o.get(WALL_TAG):
                    total_tris += sum(max(0, len(poly.vertices) - 2) for poly in o.data.polygons)
        screen = keep.view_screen(meshes or targets) if targets else keep.NOTHING
        return card_mod.Snapshot(
            names=tuple(o.name for o in targets),
            curve_count=len(curves),
            mesh_count=len(meshes),
            wall_count=len(walls),
            character_only=character_only,
            pose_locked=lock_valid,
            pose_armature=lock_arm.name if lock_valid else "",
            bakeable_count=bakeable_count,
            keep_clear=screen,
            live_wall=live_wall,
            mirror_on=mirror_on,
            total_tris=total_tris,
            active_profile_root=prof_root,
            active_profile_tip=prof_tip,
            inspect_mode=inspect_mod.active_inspect_mode(),
        )

    def apply(self, action, options, host):
        from . import card_scene, refusal_codes
        window, scene, layer = self._scene_and_layer(host)
        if scene is None or layer is None:
            return False, iface_(card_scene.SCENE_GONE)
        area = (next((a for a in live_windows.areas(window) if a.type == "VIEW_3D"), None)
                if (window is not None and not bpy.app.background) else None)
        if action == "draw_guides":
            if area is None:
                return False, iface_(NO_VIEW_ERR)
            tool.start(window, area, profile=options["profile"], tool_mode="DRAW")
            return True, ""
        if action == "curve_brush" and area is not None:
            tool.start(window, area, profile=options["profile"], tool_mode="CURVE_BRUSH")
            return True, ""
        if action == "hair_panel_sculpt" and area is not None:
            tool.start(window, area, profile=options["profile"], tool_mode="PANEL_SCULPT")
            return True, ""
        if action == "hair_panel_marker" and area is not None:
            tool.start(window, area, profile=options["profile"], tool_mode="PANEL_MARKER")
            return True, ""
        if action == "hair_sketch_draw" and area is not None:
            tool.start(window, area, profile=options["profile"], tool_mode="SKETCH_REF")
            return True, ""
        if action == "edit_profile" and area is not None:
            prof_ed.start(window, area)
            return True, iface_(n_("Opened 2D Hair Profile Editor"))
        if action == "hair_texture":
            if area is None:
                return False, iface_("Open a 3D Viewport to paint hair")
            texture.show(window, area)
            return True, ""

        targets = self._resolve_targets(layer)
        outer = {"window": window} if window is not None else {}
        if area is not None:
            outer["area"] = area
            region = next((r for r in area.regions if r.type == "WINDOW"), None)
            if region is not None:
                outer["region"] = region
        inner = {"scene": scene, "view_layer": layer}
        if targets:
            inner.update(active_object=targets[0], object=targets[0], selected_objects=targets)
        stack = contextlib.ExitStack()
        try:
            stack.enter_context(bpy.context.temp_override(**outer))
            stack.enter_context(bpy.context.temp_override(**inner))
        except TypeError as error:
            stack.close()
            return False, operator_reason(error)
        with stack:
            try:
                if action not in ("pose_lock", "pose_bake_rest", "pose_unlock", "relax_mesh", "snap_surface", "curve_brush"):
                    if getattr(bpy.context, "mode", "OBJECT") == "POSE":
                        bpy.ops.object.mode_set(mode="OBJECT")
                if targets and getattr(bpy.context, "mode", "OBJECT") == "OBJECT":
                    for obj in layer.objects:
                        obj.select_set(obj in targets, view_layer=layer)
                    layer.objects.active = targets[0]
                result = _invoke_op(action, options)
            except (ReferenceError, RuntimeError, ValueError, refusal_codes.RefusalError) as error:
                return False, operator_reason(error)
        if not (result & {"FINISHED", "RUNNING_MODAL"}):
            return False, iface_(FAILED)
        return True, _feedback(action, ops.last_result(), result)


_DIRECT_EXEC_OPS = {
    "mirror_hair": ("stylized_hair_mirror", {}),
    "scissors_split": ("stylized_hair_scissors", {}),
    "branch_split": ("stylized_hair_branch", {"mode": "SPLIT_END"}),
    "merge_trunks": ("stylized_hair_branch", {"mode": "MERGE_TRUNKS"}),
    "fill_gap": ("stylized_hair_fill_gap", {}),
    "add_curl": ("stylized_hair_extras", {"extra_kind": "CURL"}),
    "add_noise": ("stylized_hair_extras", {"extra_kind": "NOISE"}),
    "clear_extras": ("stylized_hair_extras", {"extra_kind": "CLEAR"}),
    "attach_parting": ("stylized_hair_crown", {"action": "ATTACH"}),
    "smooth_guides": ("stylized_hair_brush", {"action": "SMOOTH"}),
    "optimize_guides": ("stylized_hair_brush", {"action": "OPTIMIZE"}),
    "edges_to_curves": ("stylized_hair_edges_to_curves", {}),
    "crown_normals": ("stylized_hair_crown_normals", {}),
    "hair_outline": ("stylized_hair_outline", {}),
    "hair_strip_uv": ("hair_strip_uv", {}),
    "hair_flow_checker": ("hair_flow_checker", {}),
    "hair_optimize_strands": ("hair_optimize_strands", {}),
    "hair_rhythm_vary": ("hair_rhythm_vary", {}),
    "hair_silhouette_split": ("hair_silhouette_split", {}),
    "hair_texture_studio_bake": ("hair_texture_studio_bake", {}),
    "hair_hm_generate_all": ("hair_hm_generate_all", {}),
    "hair_hm_normals": ("hair_hm_normals", {}),
    "hair_hm_light_gizmo": ("hair_hm_light_gizmo", {}),
    "hair_physics_rig": ("hair_physics_rig", {}),
    "hair_sway_test": ("hair_sway_test", {"motion": "TOGGLE"}),
    "hair_refit_avatar": ("hair_refit_avatar", {}),
    "hair_custom_shapekeys": ("hair_custom_shapekeys", {}),
    "hair_sketch_clear": ("hair_sketch_plan", {"clear": True}),
    "hair_panel_sculpt": ("hair_panel_shape", {}),
    "hair_panel_marker": ("hair_panel_paint", {}),
    "hair_panel_compile": ("hair_panel_compile", {}),
}


def _invoke_op(action, options):
    if action in _DIRECT_EXEC_OPS:
        op_name, kwargs = _DIRECT_EXEC_OPS[action]
        return getattr(bpy.ops.angelo, op_name)("EXEC_DEFAULT", True, **kwargs)
    if action == "bridge_wall":
        return bpy.ops.angelo.stylized_hair_bridge("EXEC_DEFAULT", True, profile=options["profile"])
    if action == "thicken_wall":
        return bpy.ops.angelo.stylized_hair_thicken("EXEC_DEFAULT", True, profile=options["profile"])
    if action == "add_panel":
        return bpy.ops.angelo.stylized_hair_panel("EXEC_DEFAULT", True, preset=options["panel_preset"])
    if action == "make_braid":
        return bpy.ops.angelo.stylized_hair_braid("EXEC_DEFAULT", True, profile=options["profile"])
    if action == "pose_lock":
        return bpy.ops.angelo.stylized_hair_pose_lock("EXEC_DEFAULT", True, action="LOCK")
    if action == "pose_bake_rest":
        return bpy.ops.angelo.stylized_hair_pose_lock("EXEC_DEFAULT", True, action="BAKE_REST")
    if action == "pose_unlock":
        return bpy.ops.angelo.stylized_hair_pose_lock("EXEC_DEFAULT", True, action="UNLOCK")
    if action == "edit_profile":
        return bpy.ops.angelo.stylized_hair_profile_editor("EXEC_DEFAULT", True, preset=options.get("custom_profile", "DIAMOND"))
    if action == "apply_custom_profile":
        return bpy.ops.angelo.stylized_hair_profile_editor("EXEC_DEFAULT", True, preset=str(options.get("value") or options.get("custom_profile", "DIAMOND")))
    if action == "curve_brush":
        return bpy.ops.angelo.stylized_hair_mesh_brush("EXEC_DEFAULT", True, mode="CURVE_BRUSH", island_mask=True)
    if action == "relax_mesh":
        return bpy.ops.angelo.stylized_hair_mesh_brush("EXEC_DEFAULT", True, mode="RELAX", island_mask=True)
    if action == "snap_surface":
        return bpy.ops.angelo.stylized_hair_mesh_brush("EXEC_DEFAULT", True, mode="SURFACE_SNAP", island_mask=True)
    if action == "toggle_live":
        return bpy.ops.angelo.stylized_hair_live_toggle("EXEC_DEFAULT", True, mode="TOGGLE")
    if action == "crown_parting":
        return bpy.ops.angelo.stylized_hair_crown("EXEC_DEFAULT", True, action="CREATE_PARTING",
                                                  style=options.get("parting_style", "CENTER"))
    if action == "inspect_mode":
        return bpy.ops.angelo.stylized_hair_inspect("EXEC_DEFAULT", True, mode=str(options.get("value") or "OFF"))
    if action == "hair_colorway_cycle":
        from . import hair_texture_v2_math as t2m
        keys = list(t2m.COLORWAY_PRESETS.keys())
        cur = tex_v2_ops.last_receipt().get("colorway", keys[0])
        nxt = keys[(keys.index(cur) + 1) % len(keys)] if cur in keys else keys[0]
        return bpy.ops.angelo.hair_colorway_switch("EXEC_DEFAULT", True, colorway=nxt)
    if action == "hair_vrchat_export":
        return bpy.ops.angelo.hair_vrchat_export("INVOKE_DEFAULT", True)
    if action in ("hair_sketch_plan", "hair_sketch_draw"):
        return bpy.ops.angelo.hair_sketch_plan("EXEC_DEFAULT", True, preset=options.get("sketch_preset", "ANIME_BOB"))
    if action == "hair_migrate_part":
        return bpy.ops.angelo.hair_migrate_subassembly("EXEC_DEFAULT", True, preset=options.get("migrate_preset", "FLUFFY_TAIL"))
    if action == "hair_migrate_blend":
        return bpy.ops.angelo.hair_migrate_subassembly("INVOKE_DEFAULT", True, browse_blend=True)
    if action == "hair_head_proxy":
        return bpy.ops.angelo.hair_head_proxy("EXEC_DEFAULT", True, shape=options.get("proxy_shape", "ANIME_HEAD"))
    if action in gc_bl_ops.CARD_ACTIONS:
        return gc_bl_ops.invoke_card_action(action, options)
    if action in turnaround_ops.CARD_ACTIONS:
        return turnaround_ops.invoke_card_action(action, options)
    color = HAIR_COLOR_PALETTE.get(options.get("hair_color", "MIDNIGHT"), HAIR_COLOR_PALETTE["MIDNIGHT"])
    return bpy.ops.angelo.stylized_hair_highlight(
        "EXEC_DEFAULT", True, preset=options["highlight_preset"], hair_color=color,
        projection_mode=options.get("projection_mode", "UV"),
    )


_STATIC_FEEDBACK = {
    "pose_unlock": CLEARED_LOCK,
    "edit_profile": n_("Updated 2D hair profile"),
    "apply_custom_profile": n_("Updated 2D hair profile"),
    "mirror_hair": n_("Mirrored hair across X"),
    "scissors_split": n_("Split hair with Scissors"),
    "merge_trunks": n_("Merged upper hair lock trunks"),
    "attach_parting": n_("Attached roots to Crown Parting"),
    "smooth_guides": n_("Refined guide curve anchors"),
    "optimize_guides": n_("Refined guide curve anchors"),
    "crown_normals": n_("Blended smooth anime crown normals"),
    "hair_outline": n_("Added tip-safe anime ink outline"),
    "hair_rhythm_vary": n_("Applied Large/Medium/Small strand rhythm"),
    "hair_refit_avatar": n_("Refitted hair to target head"),
    "hair_vrchat_export": n_("Exported VRChat hair bundle"),
    "hair_sketch_plan": n_("Added 3D hair sketch plan"),
    "hair_sketch_draw": n_("Added 3D hair sketch plan"),
    "hair_sketch_clear": n_("Cleared 3D hair sketch plan"),
}


def _feedback(action, receipt, result_flags=None):
    if action in _STATIC_FEEDBACK:
        return iface_(_STATIC_FEEDBACK[action])
    if action == "add_panel":
        tpl = ADDED_STANDALONE_PANEL if receipt.get("standalone") else ADDED_PANEL
        return iface_(tpl, name=receipt.get("object", "HairPanel"))
    if action == "bridge_wall":
        return iface_(BRIDGED_WALL, name=receipt.get("object", "StylizedHairWall"))
    if action == "thicken_wall":
        objs = plural_(int(receipt.get("count", 1)), "{count} hair wall", "{count} hair walls")
        return iface_(THICKENED_WALL, objects=objs)
    if action == "make_braid":
        return iface_(MADE_BRAID, name=receipt.get("object", "StylizedHairBraid"))
    if action == "pose_lock":
        return iface_(LOCKED_POSE, armature=receipt.get("armature", "Armature"))
    if action == "pose_bake_rest":
        objs = plural_(int(receipt.get("count", 1)), "{count} hair object", "{count} hair objects")
        return iface_(BAKED_REST, objects=objs)
    if action in ("curve_brush", "relax_mesh", "snap_surface"):
        return iface_(n_("Updated {verts} (island auto-masked)"),
                      verts=plural_(int(receipt.get("moved_verts", 0)), "{count} vertex", "{count} vertices"))
    if action == "toggle_live":
        return iface_(n_("Switched hair wall to {state}"), state=receipt.get("state", "live"))
    if action == "branch_split":
        return iface_(n_("Created Y-branch hair lock ({name})"), name=receipt.get("object", "StylizedHairYBranch"))
    if action == "fill_gap":
        return iface_(n_("Filled scalp gap ({name})"), name=receipt.get("object", "HairGapFill"))
    if action in ("add_curl", "add_noise", "clear_extras"):
        return iface_(n_("Updated procedural hair modifiers ({kind})"), kind=receipt.get("extra_kind", action))
    if action == "crown_parting":
        return iface_(n_("Created Crown Parting ({name})"), name=receipt.get("object", "HairParting"))
    if action == "edges_to_curves":
        return iface_(n_("Extracted {count} guide curves"), count=int(receipt.get("count", 1)))
    if action == "inspect_mode":
        return iface_(n_("Hair inspection: {mode}"), mode=receipt.get("mode", "OFF").title().replace("_", " "))
    if action == "hair_strip_uv":
        return iface_(n_("Rectified {count} strands into Strip UVs"), count=int(strip_uv_ops.last_receipt().get("strands_packed", 0)))
    if action == "hair_flow_checker":
        return iface_(n_("Hair Flow Checker ON")) if strip_uv_ops.last_receipt().get("active") else iface_(n_("Hair Flow Checker OFF"))
    if action == "hair_optimize_strands":
        r = strip_uv_ops.last_receipt()
        return iface_(n_("Optimized hair: {pre} → {post} tris"), pre=int(r.get("pre_tris", 0)), post=int(r.get("post_tris", 0)))
    if action == "hair_silhouette_split":
        return iface_(n_("Opened Silhouette Split view")) if strip_uv_ops.last_receipt().get("active") else iface_(n_("Closed Silhouette Split view"))
    if action == "hair_texture_studio_bake":
        return iface_(n_("Baked Hair Texture v2 ({cw})"), cw=tex_v2_ops.last_receipt().get("colorway", "RAINY_BLUE"))
    if action == "hair_hm_generate_all":
        return iface_(n_("Generated Hair HM + Live Ring ({mat})"), mat=hm_ops.last_receipt().get("material", "HairHM"))
    if action == "hair_hm_normals":
        r = hm_ops.last_receipt()
        return iface_(n_("Computed {mode} hair normals ({n} strands)"), mode=r.get("mode", "HYBRID_ANIME"), n=int(r.get("strand_count", 0)))
    if action == "hair_hm_light_gizmo":
        return iface_(n_("HM Light Gizmo ready ({name})"), name=hm_ops.last_receipt().get("light_gizmo", "HM_LightDir"))
    if action == "hair_colorway_cycle":
        return iface_(n_("Switched colorway to {cw}"), cw=tex_v2_ops.last_receipt().get("colorway", ""))
    if action == "hair_physics_rig":
        r = rig_ops.last_receipt()
        return iface_(n_("Auto-rigged {chains} hair chains ({bones} bones)"), chains=int(r.get("chain_count", 0)), bones=int(r.get("total_bones", 0)))
    if action == "hair_sway_test":
        return iface_(n_("Hair Sway Test active")) if rig_ops.last_receipt().get("active") else iface_(n_("Restored rest pose"))
    if action == "hair_custom_shapekeys":
        return iface_(n_("Generated {count} customization shape keys"), count=int(refit_ops.last_receipt().get("generated_count", 0)))
    if action == "hair_panel_sculpt":
        return iface_(n_("Shaped drawing panel ({count} vertices)"), count=int(panel_wf_ops.last_receipt().get("moved_vertices", 0)))
    if action == "hair_panel_marker":
        cnt = int(panel_wf_ops.last_receipt().get("added_count", 0))
        return plural_(cnt, "Painted {count} panel strand", "Painted {count} panel strands", count=cnt)
    if action == "hair_panel_compile":
        cnt = int(panel_wf_ops.last_receipt().get("lock_count", 0))
        return plural_(cnt, "Compiled {count} quad hair lock", "Compiled {count} quad hair locks", count=cnt)
    if action in ("hair_migrate_part", "hair_migrate_blend"):
        cnt = int(panel_wf_ops.last_receipt().get("object_count", 0))
        return plural_(cnt, "Migrated sub-assembly ({count} part)", "Migrated sub-assembly ({count} parts)", count=cnt)
    if action == "hair_head_proxy":
        r = panel_wf_ops.last_receipt()
        return iface_(
            n_("Head proxy: {verdict} ({pct}% patch match)"),
            verdict=panel_wf_ops.verdict_label(r.get("verdict")),
            pct=int(round(float(r.get("patch_match_ratio", 0.0)) * 100)),
        )
    if action in gc_bl_ops.CARD_ACTIONS:
        return gc_bl_ops.feedback_card_action(action, result_flags)
    if action in turnaround_ops.CARD_ACTIONS:
        return turnaround_ops.feedback_card_action(action, result_flags)
    objs = plural_(int(receipt.get("count", 1)), "{count} mesh", "{count} meshes")
    return iface_(APPLIED_HIGHLIGHT, objects=objs)


class ANGELO_OT_stylized_hair_card(bpy.types.Operator):
    bl_idname = "angelo.stylized_hair_card"
    bl_label = "Stylized Hair"
    bl_description = "Open the Stylized Hair card for curve-to-wall drawing, 2D profiles, mesh brushes, inspection, Pose Lock and highlights"
    bl_options = set()

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode in {"OBJECT", "POSE"}

    def execute(self, context):
        from . import card_host, card_scene
        if card_host.is_active(card_mod.KIND):
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
            source = Live(scope.take(_local_targets(scope.view_layer())), scope)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        card = card_mod.HairCard(source)
        source.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (
    *ops.CLASSES, *artist_ops.CLASSES, *mesh_brush.CLASSES,
    *prof_ed.CLASSES, *inspect_mod.CLASSES, *cam_trace.CLASSES, *tool.CLASSES, *texture.CLASSES,
    *strip_uv_ops.CLASSES, *tex_v2_ops.CLASSES, *rig_ops.CLASSES, *refit_ops.CLASSES, *vrchat_ops.CLASSES,
    *mv_ops.CLASSES, *turnaround_ops.CLASSES, *strand_gizmo.CLASSES, *panel_wf_ops.CLASSES,
    *gc_bl_ops.CLASSES, ANGELO_OT_stylized_hair_card,
)


def register():
    from . import chat_destinations
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    hm_ops.register()
    hlive.register()
    inspect_mod.register()
    strand_gizmo.register()
    if strip_uv_ops._on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(strip_uv_ops._on_load_pre)
    if rig_ops._on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(rig_ops._on_load_pre)
    if turnaround_ops._on_load_pre not in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.append(turnaround_ops._on_load_pre)
    bpy.types.WindowManager.angelo_hair_brush = bpy.props.PointerProperty(type=texture.ANGELO_PG_hair_brush)
    chat_destinations.register(chat_destinations.Feature(
        "stylized_hair", TITLE, WHY, glyph=GLYPH, order=48, section=n_("Model"),
        operator="angelo.stylized_hair_card", owner="hair_ui", opens="card",
    ))


def unregister():
    from . import card_host, chat_destinations
    hlive.unregister()
    inspect_mod.unregister()
    strand_gizmo.unregister()
    hm_ops.unregister()
    strip_uv_ops.clear_flow_checker()
    strip_uv_ops.clear_silhouette_split()
    turnaround_ops.clear_turnaround_side_by_side()
    rig_ops.restore_sway_pose()
    if strip_uv_ops._on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(strip_uv_ops._on_load_pre)
    if rig_ops._on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(rig_ops._on_load_pre)
    if turnaround_ops._on_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(turnaround_ops._on_load_pre)
    prof_ed.clear_profile_editor_handlers()
    tool.clear_draw_handlers()
    chat_destinations.unregister("stylized_hair")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    del bpy.types.WindowManager.angelo_hair_brush
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
