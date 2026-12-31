# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender operators and Physics Properties Exact IPC panel hook for Unified Deformable & IPC Physics."""

import json

import bpy

from . import card_scene
from .cloth_fabric_library import FABRIC_PRESETS
from .cloth_refit_ops import check_readable_meshes, check_writable_targets
from .deformable_solver_colliders import _resolve_sim_target_and_colliders
from .deformable_solver_spec import (
    DEFORMABLE_BAKE_MODES, DEFORMABLE_MEASURED_FABRICS, DEFORMABLE_META_PROP,
    DEFORMABLE_MODIFIER_KINDS, DEFORMABLE_PRESSURE_PRESETS, DEFORMABLE_ROLES,
    DEFORMABLE_SOLVER_MODES, SOFT_BODY_PRESETS,
)
from .display_text import error_message
from .ui_text import iface_, plural_, rpt_


class ANGELO_OT_deformable_simulate(bpy.types.Operator):
    """Simulate unified cloth or volumetric tetrahedral soft-body physics with DAT collision, plasticity, and tearing"""

    bl_idname = "angelo.deformable_simulate"
    bl_label = "Unified Cloth & Soft-Body Physics"
    bl_description = "Simulate cloth or tetrahedral soft-body physics with DAT collision, plasticity, and tearing"
    bl_options = {"REGISTER", "UNDO"}

    target_name: bpy.props.StringProperty(name="Target Mesh", default="")
    body_name: bpy.props.StringProperty(name="Body", default="", options={"SKIP_SAVE"})
    collider_names: bpy.props.StringProperty(name="Colliders", default="", options={"SKIP_SAVE"},
                                              description="Comma-separated mesh names. Leave blank to use selected meshes")
    pin_group: bpy.props.StringProperty(name="Pin Group", default="")
    stiffness_group: bpy.props.StringProperty(name="Stiffness Group", default="")
    density_group: bpy.props.StringProperty(name="Density Group", default="")
    bending_group: bpy.props.StringProperty(name="Bending Group", default="")
    role: bpy.props.EnumProperty(name="Role", items=[(r, r.replace("_", " ").title(), "") for r in DEFORMABLE_ROLES], default="CLOTH")
    fabric_preset: bpy.props.EnumProperty(name="Fabric", items=[(f, f.replace("_", " ").title(), "") for f in (*FABRIC_PRESETS, *DEFORMABLE_MEASURED_FABRICS, "AUTO")], default="AUTO", options={"SKIP_SAVE"})  # i18n: dynamic preset enum
    soft_body_preset: bpy.props.EnumProperty(name="Soft Body", items=[(s, s.replace("_", " ").title(), "") for s in SOFT_BODY_PRESETS], default="SQUISHY_RUBBER")
    solver_mode: bpy.props.EnumProperty(name="Solver Mode", items=[(m, m.replace("_", " ").title(), "") for m in DEFORMABLE_SOLVER_MODES], default="AUTO")
    pressure_preset: bpy.props.EnumProperty(name="Inflatable Pressure", items=[(p, p.replace("_", " ").title(), "") for p in DEFORMABLE_PRESSURE_PRESETS], default="NONE")
    frames: bpy.props.IntProperty(name="Frames", default=12, min=1, max=240)
    substeps: bpy.props.IntProperty(name="Substeps", default=4, min=1, max=40)
    enable_dat: bpy.props.BoolProperty(name="Penetration-Free DAT", default=True)
    crossing_repair: bpy.props.BoolProperty(name="Repair Self-Crossings", default=False)
    enable_plasticity: bpy.props.BoolProperty(name="Plasticity", default=False)
    enable_tearing: bpy.props.BoolProperty(name="Tearing / Fracture", default=False)
    tear_strength_nm: bpy.props.FloatProperty(name="Tear Strength (N/m)", default=0.0, min=0.0, max=5000.0)
    wind_strength: bpy.props.FloatProperty(name="Wind", default=0.0, min=0.0, max=50.0)
    preserve_rest_shape: bpy.props.BoolProperty(name="Preserve Rest Folds", default=True)
    fold_memory: bpy.props.FloatProperty(name="Fold Memory", default=0.0, min=0.0, max=1.0)
    stiffness_scale: bpy.props.FloatProperty(name="Stiffness Scale", default=1.0, min=0.05, max=20.0)
    bake_mode: bpy.props.EnumProperty(name="Bake Mode", items=[(m, m.replace("_", " ").title(), "") for m in DEFORMABLE_BAKE_MODES], default="APPLY_FRAME")

    def execute(self, context):
        from . import deformable_solver_ops as dops
        try:
            _scope, scene, layer, obj, colliders = _resolve_sim_target_and_colliders(
                context, self.target_name, self.collider_names, self.body_name,
            )
            check_writable_targets([obj])
            check_readable_meshes(colliders)
            res = dops.run_deformable_simulation(
                obj, scene, role=self.role, colliders=colliders, pin_group=self.pin_group,
                stiffness_group=self.stiffness_group, density_group=self.density_group, bending_group=self.bending_group,
                fabric_preset=self.fabric_preset, soft_body_preset=self.soft_body_preset,
                solver_mode=self.solver_mode, pressure_preset=self.pressure_preset,
                frames=self.frames, substeps=self.substeps, enable_dat=self.enable_dat,
                crossing_repair=self.crossing_repair, enable_plasticity=self.enable_plasticity,
                enable_tearing=self.enable_tearing, tear_strength_nm=self.tear_strength_nm,
                wind_strength=self.wind_strength, preserve_rest_shape=self.preserve_rest_shape,
                fold_memory=self.fold_memory, stiffness_scale=self.stiffness_scale,
                bake_mode=self.bake_mode, view_layer=layer,
            )
            if layer is not None:
                layer.update()
        except Exception as err:
            from .ipc_physics_bridge import IpcPhysicsError, IpcPhysicsStopped
            if isinstance(err, (ValueError, OSError, RuntimeError, card_scene.Refused, IpcPhysicsError, IpcPhysicsStopped)):
                self.report({"ERROR"}, error_message(err))
                return {"CANCELLED"}
            raise
        dops._record_deformable_receipt(res)
        if self.role == "CLOTH":
            self.report({"INFO"}, rpt_("Simulated {frames} frames · {count} colliders · Peak stretch {ratio}× at frame {frame}",
                                       frames=res["frames"], count=res["collider_count"],
                                       ratio=res["peak_stretch_ratio"], frame=res["peak_stretch_frame"]))
        else:
            self.report({"INFO"}, rpt_("Simulated {frames} ({role}, {colliders})",
                                       frames=plural_(int(res["frames"]), "{count} frame", "{count} frames"), role=res["role"],
                                       colliders=plural_(int(res["collider_count"]), "{count} collider", "{count} colliders")))
        return {"FINISHED"}


class ANGELO_OT_deformable_reset(bpy.types.Operator):
    """Restore unified cloth or soft-body mesh to its pre-simulation rest shape"""

    bl_idname = "angelo.deformable_reset"
    bl_label = "Reset Deformable Simulation"
    bl_description = "Restore simulated cloth or soft-body mesh to its pre-simulation rest shape"
    bl_options = {"REGISTER", "UNDO"}

    target_name: bpy.props.StringProperty(name="Target Mesh", default="")

    def execute(self, context):
        from . import deformable_solver_ops as dops
        try:
            _scope, _scene, layer, obj, _col = _resolve_sim_target_and_colliders(context, self.target_name)
            check_writable_targets([obj])
            res = dops.reset_deformable_rest(obj)
            if layer is not None:
                layer.update()
        except (ValueError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        dops._record_deformable_receipt(res)
        self.report({"INFO"}, rpt_("Reset deformable mesh '{name}'", name=obj.name))
        return {"FINISHED"}


class ANGELO_OT_ipc_bake_modifier(bpy.types.Operator):
    """Bake Blender's Cloth or Soft Body modifier with Angelo's zero-intersection Exact IPC solver"""

    bl_idname = "angelo.ipc_bake_modifier"
    bl_label = "Bake with Angelo Exact IPC"
    bl_description = "Bake this object's Cloth or Soft Body modifier using Angelo's Exact IPC GPU/CPU solver into Blender's point cache"
    bl_options = {"REGISTER", "UNDO"}

    target_name: bpy.props.StringProperty(name="Target Mesh", default="")
    modifier_kind: bpy.props.EnumProperty(
        name="Modifier",
        items=[(k, k.replace("_", " ").title(), "") for k in DEFORMABLE_MODIFIER_KINDS],
        default="AUTO",
    )
    bake_mode: bpy.props.EnumProperty(
        name="Bake Mode",
        items=[(m, m.replace("_", " ").title(), "") for m in DEFORMABLE_BAKE_MODES],
        default="MODIFIER_CACHE",
    )

    def execute(self, context):
        import ctypes as C
        from . import deformable_solver_ops as dops
        wm = getattr(context, "window_manager", None)
        started_prog = False
        go_flag = C.c_int(1)
        try:
            from . import ipc_physics_ops
            from .ipc_physics_bridge import IpcPhysicsError, IpcPhysicsStopped
            _scope, scene, layer, obj, _col = _resolve_sim_target_and_colliders(context, self.target_name)
            check_writable_targets([obj])

            def _progress(fi, n_tot, _dev):
                nonlocal started_prog
                if wm is not None and hasattr(wm, "progress_begin"):
                    if not started_prog:
                        wm.progress_begin(0, max(1, int(n_tot)))
                        started_prog = True
                    wm.progress_update(int(fi))

            res = ipc_physics_ops.bake_blender_modifier_ipc(
                obj, scene, modifier_kind=self.modifier_kind, bake_mode=self.bake_mode,
                view_layer=layer, go_on_flag=go_flag, progress_cb=_progress,
            )
            if layer is not None:
                layer.update()
        except Exception as err:
            from .ipc_physics_bridge import IpcPhysicsError, IpcPhysicsStopped
            if isinstance(err, (ValueError, OSError, RuntimeError, card_scene.Refused, IpcPhysicsError, IpcPhysicsStopped)):
                self.report({"ERROR"}, error_message(err))
                return {"CANCELLED"}
            raise
        finally:
            if started_prog and wm is not None and hasattr(wm, "progress_end"):
                wm.progress_end()
        dops._record_deformable_receipt(res)
        sev = {"WARNING"} if res.get("status") == "WARNING" else {"INFO"}
        if res.get("cache_is_temporary"):
            msg = rpt_(
                "Exact IPC baked {frames} frames on {dev} · {cross} crossings · {unsolved} unsolved (temp cache — save .blend for portable cache)",
                frames=res["frames"], dev=res.get("ipc_device", "cpu"),
                cross=res.get("ipc_crossing_pairs_final", 0), unsolved=res.get("ipc_unsolved_steps", 0),
            )
        else:
            msg = rpt_(
                "Exact IPC baked {frames} frames on {dev} · {cross} crossings · {unsolved} unsolved",
                frames=res["frames"], dev=res.get("ipc_device", "cpu"),
                cross=res.get("ipc_crossing_pairs_final", 0), unsolved=res.get("ipc_unsolved_steps", 0),
            )
        self.report(sev, msg)
        return {"FINISHED"}


class ANGELO_OT_ipc_free_cache(bpy.types.Operator):
    """Detach and clear the external Exact IPC point cache from a Cloth or Soft Body modifier"""

    bl_idname = "angelo.ipc_free_cache"
    bl_label = "Free Exact IPC Cache"
    bl_description = "Detach Angelo's external Exact IPC point cache from this Cloth or Soft Body modifier"
    bl_options = {"REGISTER", "UNDO"}

    target_name: bpy.props.StringProperty(name="Target Mesh", default="")
    modifier_kind: bpy.props.EnumProperty(
        name="Modifier",
        items=[(k, k.replace("_", " ").title(), "") for k in DEFORMABLE_MODIFIER_KINDS],
        default="AUTO",
    )

    def execute(self, context):
        try:
            from . import ipc_physics_ops
            _scope, _scene, layer, obj, _col = _resolve_sim_target_and_colliders(context, self.target_name)
            check_writable_targets([obj])
            res = ipc_physics_ops.free_ipc_modifier_cache(obj, modifier_kind=self.modifier_kind)
            if layer is not None:
                layer.update()
        except (ValueError, OSError, RuntimeError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Detached Exact IPC cache from '{mod}'", mod=res["modifier"]))
        return {"FINISHED"}


class ANGELO_OT_ipc_restore_cache(bpy.types.Operator):
    """Restore the previous point-cache attachment saved before the last Exact IPC bake"""

    bl_idname = "angelo.ipc_restore_cache"
    bl_label = "Restore Previous IPC Cache"
    bl_description = "Restore the point-cache generation attached before the last Exact IPC modifier bake"
    bl_options = {"REGISTER", "UNDO"}

    target_name: bpy.props.StringProperty(name="Target Mesh", default="")
    modifier_kind: bpy.props.EnumProperty(
        name="Modifier",
        items=[(k, k.replace("_", " ").title(), "") for k in DEFORMABLE_MODIFIER_KINDS],
        default="AUTO",
    )

    def execute(self, context):
        try:
            from . import ipc_physics_ops
            _scope, _scene, layer, obj, _col = _resolve_sim_target_and_colliders(context, self.target_name)
            check_writable_targets([obj])
            res = ipc_physics_ops.restore_previous_ipc_cache(obj, modifier_kind=self.modifier_kind)
            if layer is not None:
                layer.update()
        except (ValueError, OSError, RuntimeError, card_scene.Refused) as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Restored previous cache on '{mod}'", mod=res["modifier"]))
        return {"FINISHED"}


class ANGELO_OT_ipc_inspect_mesh(bpy.types.Operator):
    """Run read-only Exact IPC preflight diagnostics on the active mesh"""

    bl_idname = "angelo.ipc_inspect_mesh"
    bl_label = "Inspect Exact IPC Mesh"
    bl_description = "Check initial self-crossings, watertightness, collider tangles, and recommended subdivision for Exact IPC"
    bl_options = {"REGISTER"}

    target_name: bpy.props.StringProperty(name="Target Mesh", default="")

    def execute(self, context):
        try:
            from . import ipc_physics_ops
            _scope, scene, _layer, obj, colliders = _resolve_sim_target_and_colliders(context, self.target_name)
            res = ipc_physics_ops.inspect_ipc_physics(obj, scene=scene, colliders=colliders)
        except Exception as err:
            self.report({"ERROR"}, error_message(err))
            return {"CANCELLED"}
        diag = res.get("mesh_diagnostics") or {}
        cross = diag.get("initial_self_crossings", 0)
        cuts = diag.get("recommended_subdivisions", 0)
        dev = diag.get("predicted_device", "cpu")
        water = (
            rpt_("closed")
            if diag.get("is_watertight")
            else rpt_("open ({count} boundary edges)", count=diag.get("boundary_edges", 0))
        )
        sev = {"WARNING"} if cross > 0 else {"INFO"}
        self.report(
            sev,
            rpt_(
                "Exact IPC preflight: {cross} self-crossings · {water} · +{cuts} subdivs suggested · {dev}",
                cross=cross, water=water, cuts=cuts, dev=dev,
            ),
        )
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_deformable_simulate,
    ANGELO_OT_deformable_reset,
    ANGELO_OT_ipc_bake_modifier,
    ANGELO_OT_ipc_free_cache,
    ANGELO_OT_ipc_restore_cache,
    ANGELO_OT_ipc_inspect_mesh,
)
_IPC_PANEL_TYPES = ("PHYSICS_PT_cloth", "PHYSICS_PT_softbody")


def _draw_ipc_modifier_bake(self, context):
    obj = getattr(context, "object", None)
    if obj is None or getattr(obj, "type", "") != "MESH":
        return
    has_cloth = any(m.type == "CLOTH" for m in obj.modifiers)
    has_soft = any(m.type == "SOFT_BODY" for m in obj.modifiers)
    if not (has_cloth or has_soft):
        return
    is_cloth_panel = getattr(self, "bl_idname", "") == "PHYSICS_PT_cloth" and has_cloth
    mod_kind = "CLOTH" if is_cloth_panel else ("SOFT_BODY" if has_soft else "AUTO")
    mod = next((m for m in obj.modifiers if m.type == mod_kind), None)
    if mod is None:
        return

    from . import ipc_physics_bridge, ipc_physics_ops
    info = ipc_physics_bridge.ipc_backend_info()
    rec_dev = str(info.get("recommended_device") or "cpu").upper()
    if info.get("preparing"):
        hw_badge = iface_("Compiling GPU shaders...")
    elif rec_dev.startswith("METAL"):
        hw_badge = iface_("Metal GPU")
    elif rec_dev.startswith("CUDA"):
        hw_badge = iface_("CUDA GPU")
    else:
        hw_badge = iface_("CPU SIMD")

    # Keep Angelo Exact IPC box enabled even when Blender marks Cloth/Soft Body point_cache as baked.
    outer = self.layout.column()
    outer.enabled = True
    box = outer.box()
    hdr = box.row(align=True)
    hdr.label(text=iface_("Angelo Exact IPC"), icon="PHYSICS", translate=False)
    hdr.label(text=hw_badge, translate=False)

    pc = mod.point_cache
    sf = int(getattr(pc, "frame_start", 1))
    ef = int(getattr(pc, "frame_end", 250))
    scene = getattr(context, "scene", None)
    col_coll = getattr(mod.collision_settings, "collection", None) if mod_kind == "CLOTH" else getattr(mod.settings, "collision_collection", None)
    n_cols = len(ipc_physics_ops._discover_modifier_colliders(obj, scene, col_coll)) if scene else 0
    sub = box.row(align=True)
    sub.label(text=plural_(n_cols, "Frames {sf}–{ef} · {n} collider", "Frames {sf}–{ef} · {n} colliders", sf=sf, ef=ef, n=n_cols), translate=False)

    if not getattr(bpy.data, "filepath", ""):
        warn = box.row(align=True)
        warn.label(text=iface_("Unsaved .blend — uses temp cache until saved"), icon="INFO", translate=False)

    row = box.row(align=True)
    op = row.operator("angelo.ipc_bake_modifier", text=iface_("Bake with Angelo Exact IPC"), icon="PLAY", translate=False)
    op.target_name, op.modifier_kind = obj.name, mod_kind

    util = box.row(align=True)
    op_ins = util.operator("angelo.ipc_inspect_mesh", text=iface_("Inspect"), icon="VIEWZOOM", translate=False)
    op_ins.target_name = obj.name
    if getattr(pc, "use_external", False):
        op_free = util.operator("angelo.ipc_free_cache", text=iface_("Free Cache"), icon="TRASH", translate=False)
        op_free.target_name, op_free.modifier_kind = obj.name, mod_kind
    if "_angelo_ipc_prev_cache" in obj:
        op_rest = util.operator("angelo.ipc_restore_cache", text=iface_("Restore Prev"), icon="LOOP_BACK", translate=False)
        op_rest.target_name, op_rest.modifier_kind = obj.name, mod_kind

    raw_meta = obj.data.get(DEFORMABLE_META_PROP) if obj.data is not None else None
    if raw_meta:
        try:
            m = json.loads(str(raw_meta))
            if m.get("solver_mode") == "IPC_EXACT":
                cross = m.get("ipc_crossing_pairs_final", 0)
                uns = m.get("ipc_unsolved_steps", 0)
                dev = m.get("ipc_device", "cpu")
                sec = float(m.get("total_ms", 0.0)) / 1000.0
                icon = "ERROR" if (uns or cross) else "CHECKMARK"
                st = box.row(align=True)
                st.label(
                    text=iface_("{cross} crossings · {uns} unsolved · {sec:.2f}s ({dev})",
                                cross=cross, uns=uns, sec=sec, dev=dev),
                    icon=icon, translate=False,
                )
        except Exception:
            pass


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    for pname in _IPC_PANEL_TYPES:
        panel = getattr(bpy.types, pname, None)
        if panel is not None:
            panel.append(_draw_ipc_modifier_bake)


def unregister():
    for pname in _IPC_PANEL_TYPES:
        panel = getattr(bpy.types, pname, None)
        if panel is not None:
            try:
                panel.remove(_draw_ipc_modifier_bake)
            except ValueError:
                pass
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
