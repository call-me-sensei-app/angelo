# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native operators, scene settings & Properties panel integration for Angelo Jolt 5.6.0 Rigid-Body Physics."""

import json

import bpy

from . import jolt_physics_bridge as jbridge
from . import jolt_physics_ops as jops
from .ui_text import iface_, plural_, rpt_

_UI_CACHE = {}


def _err_msg(err):
    return rpt_("Jolt physics error: {reason}", reason=str(err))


def _panel_summary_cached(scene, rbw):
    """O(1) cached summary for 60 Hz panel redraws; refreshes only when scene/world signature changes."""
    pc = getattr(rbw, "point_cache", None)
    col = getattr(rbw, "collection", None)
    cons = getattr(rbw, "constraints", None)
    sig = (
        scene.as_pointer(),
        int(scene.frame_current),
        len(scene.objects),
        len(col.all_objects) if col is not None else 0,
        len(cons.all_objects) if cons is not None else 0,
        int(getattr(pc, "frame_start", 1)) if pc is not None else 1,
        int(getattr(pc, "frame_end", 250)) if pc is not None else 250,
        bool(getattr(pc, "use_external", False)) if pc is not None else False,
        str(getattr(pc, "name", "")) if pc is not None else "",
        bool(getattr(scene, "use_gravity", True)),
        str(scene.get(jops.JOLT_META_PROP, "")),
        jops.JOLT_PREV_CACHE_PROP in scene,
    )
    hit = _UI_CACHE.get(scene.as_pointer())
    if hit is not None and hit[0] == sig:
        return hit[1]
    diag = jops.inspect_jolt_world(scene)
    has_rest = any(jops.JOLT_REST_PROP in o for o in jops.collect_rbw_objects(rbw))
    if not has_rest:
        has_rest = any(jops.JOLT_REST_PROP in o for o in list(scene.objects)[:256])
    val = (diag, has_rest)
    if len(_UI_CACHE) > 8:
        _UI_CACHE.clear()
    _UI_CACHE[scene.as_pointer()] = (sig, val)
    return val


def invalidate_jolt_ui_cache():
    _UI_CACHE.clear()


class ANGELO_PG_jolt_settings(bpy.types.PropertyGroup):
    """Per-scene artist configuration for Angelo Jolt 5.6.0 Rigid-Body baking."""

    bake_mode: bpy.props.EnumProperty(
        name="Bake Mode",
        items=(
            ("POINT_CACHE", "Point Cache (.bphys)", "Write native .bphys external rigid-body cache"),
            ("KEYFRAMES", "Playable Keyframes", "Bake 6-DOF location & rotation keyframes onto objects"),
            ("APPLY_FRAME", "Apply Final Frame", "Apply settled final-frame poses directly to objects"),
        ),
        default="POINT_CACHE",
    )
    use_ccd: bpy.props.BoolProperty(
        name="Continuous Collision Detection (CCD)",
        description="Prevent fast-moving bodies from tunneling through thin walls",
        default=False,
    )
    decompose_concave: bpy.props.BoolProperty(
        name="Auto-Decompose Concave Meshes",
        description="Split concave dynamic Mesh shapes into convex hull compounds automatically",
        default=True,
    )
    bonded_destruction: bpy.props.BoolProperty(
        name="Bonded Structural Destruction",
        description="Glue adjacent dynamic bodies with impact-breakable tensile/shear bonds",
        default=False,
    )
    glue_strength_mpa: bpy.props.FloatProperty(
        name="Glue Strength (MPa)",
        description="Notched-interface fracture tensile strength for bonded destruction",
        default=3.2, min=0.01, max=200.0,
    )
    show_advanced: bpy.props.BoolProperty(
        name="Jolt Options",
        description="Show CCD, concave decomposition, and bonded destruction controls",
        default=False,
    )


class ANGELO_OT_jolt_bake_world(bpy.types.Operator):
    """Bake the active scene's Rigid Body World with Angelo's multi-threaded Jolt 5.6.0 solver"""

    bl_idname = "angelo.jolt_bake_world"
    bl_label = "Bake Rigid Body World with Angelo Jolt"
    bl_description = (
        "Bake all rigid bodies, constraints, and optional bonded fracture with Angelo's "
        "multi-threaded double-precision Jolt 5.6.0 engine (macOS/Windows/Linux)"
    )
    bl_options = {"REGISTER", "UNDO"}

    bake_mode: bpy.props.EnumProperty(
        name="Bake Mode",
        items=(
            ("POINT_CACHE", "Rigid Body Point Cache (.bphys)", "Write native .bphys external rigid-body cache"),
            ("KEYFRAMES", "Playable Keyframes", "Bake 6-DOF location & rotation keyframes directly onto objects"),
            ("APPLY_FRAME", "Apply Final Frame", "Apply settled final-frame poses to objects"),
        ),
        default="POINT_CACHE",
    )
    use_ccd: bpy.props.BoolProperty(name="Continuous Collision Detection (CCD)", default=False)
    decompose_concave: bpy.props.BoolProperty(name="Auto-Decompose Concave Dynamic Meshes", default=True)
    bonded_destruction: bpy.props.BoolProperty(name="Bonded Structural Destruction", default=False)
    glue_strength_mpa: bpy.props.FloatProperty(name="Glue Strength (MPa)", default=3.2, min=0.01, max=200.0)
    frames: bpy.props.IntProperty(name="Frames (0 = World Range)", default=0, min=0, max=10000)
    substeps: bpy.props.IntProperty(name="Substeps (0 = World Default)", default=0, min=0, max=16)
    use_scene_settings: bpy.props.BoolProperty(name="Use Scene Jolt Settings", default=False, options={"HIDDEN"})

    def execute(self, context):
        scene = getattr(context, "scene", None)
        if scene is None:
            self.report({"ERROR"}, rpt_("No active scene"))
            return {"CANCELLED"}
        bm = self.bake_mode
        use_ccd = bool(self.use_ccd)
        decomp = bool(self.decompose_concave)
        bonded = bool(self.bonded_destruction)
        glue_mpa = float(self.glue_strength_mpa)
        if self.use_scene_settings and hasattr(scene, "angelo_jolt"):
            cfg = scene.angelo_jolt
            if not self.properties.is_property_set("bake_mode"):
                bm = cfg.bake_mode
            use_ccd = bool(cfg.use_ccd)
            decomp = bool(cfg.decompose_concave)
            bonded = bool(cfg.bonded_destruction)
            glue_mpa = float(cfg.glue_strength_mpa)

        wm = getattr(context, "window_manager", None)
        prog_started = False

        def _prog(frame_idx, total_f):
            nonlocal prog_started
            if wm is not None and total_f > 0:
                if not prog_started:
                    wm.progress_begin(0, int(total_f))
                    prog_started = True
                wm.progress_update(int(frame_idx))
            return 0

        try:
            res = jops.bake_jolt_rigid_body_world(
                scene,
                bake_mode=bm,
                use_ccd=use_ccd,
                decompose_concave=decomp,
                bonded_destruction=bonded,
                glue_strength_mpa=glue_mpa,
                frames=int(self.frames) if int(self.frames) > 0 else None,
                substeps=int(self.substeps) if int(self.substeps) > 0 else None,
                progress_cb=_prog if wm is not None else None,
            )
        except Exception as err:
            self.report({"ERROR"}, _err_msg(err))
            return {"CANCELLED"}
        finally:
            if prog_started and wm is not None:
                wm.progress_end()
            invalidate_jolt_ui_cache()

        self.report(
            {"INFO"},
            rpt_(
                "Jolt baked {n} bodies × {f} frames in {ms} ms ({mode})",
                n=res.get("rigid_count", 0),
                f=res.get("frames_simulated", 0),
                ms=res.get("solve_ms", 0.0),
                mode=res.get("bake_mode", bm),
            ),
        )
        return {"FINISHED"}


class ANGELO_OT_jolt_inspect_world(bpy.types.Operator):
    """Inspect active scene Rigid Body World readiness for Angelo Jolt 5.6.0"""

    bl_idname = "angelo.jolt_inspect_world"
    bl_label = "Inspect Jolt Rigid Body World"
    bl_description = "Check Jolt thread count, active/passive bodies, constraints, warnings, and cache estimate"
    bl_options = {"REGISTER"}

    def execute(self, context):
        scene = getattr(context, "scene", None)
        if scene is None:
            self.report({"ERROR"}, rpt_("No active scene"))
            return {"CANCELLED"}
        info = jops.inspect_jolt_world(scene)
        be = info.get("backend") or {}
        if not be.get("available"):
            self.report({"WARNING"}, rpt_("Jolt backend unavailable: {err}", err=be.get("error", "not_loaded")))
            return {"CANCELLED"}
        warns = info.get("warnings") or ()
        if warns:
            self.report({"WARNING"}, rpt_("Jolt preflight notes: {notes}", notes=", ".join(warns)))
        self.report(
            {"INFO"},
            rpt_(
                "Jolt {ver} ({t}T) · {a} active / {p} passive / {k} kinematic · {c} constraints · {cc} concave auto-decompose",
                ver=be.get("version", "5.6"),
                t=be.get("cpu_threads", 1),
                a=info.get("active_bodies", 0),
                p=info.get("passive_bodies", 0),
                k=info.get("kinematic_bodies", 0),
                c=info.get("constraints", 0),
                cc=info.get("concave_dynamic_auto_decompose", 0),
            ),
        )
        return {"FINISHED"}


class ANGELO_OT_jolt_free_cache(bpy.types.Operator):
    """Clear Angelo Jolt external .bphys cache binding on Rigid Body World"""

    bl_idname = "angelo.jolt_free_cache"
    bl_label = "Free Jolt Rigid Body Cache"
    bl_options = {"REGISTER", "UNDO"}

    delete_files: bpy.props.BoolProperty(
        name="Delete Jolt Cache Files",
        description="Also remove Angelo Jolt-generated .bphys cache directory on disk",
        default=False,
    )

    def execute(self, context):
        try:
            jops.free_jolt_cache(context.scene, delete_files=bool(self.delete_files))
        except Exception as err:
            self.report({"ERROR"}, _err_msg(err))
            return {"CANCELLED"}
        finally:
            invalidate_jolt_ui_cache()
        self.report({"INFO"}, rpt_("Freed Angelo Jolt Rigid Body cache"))
        return {"FINISHED"}


class ANGELO_OT_jolt_restore_cache(bpy.types.Operator):
    """Restore previous Rigid Body World cache settings from before Jolt bake"""

    bl_idname = "angelo.jolt_restore_cache"
    bl_label = "Restore Previous Rigid Body Cache"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        try:
            jops.restore_jolt_cache(context.scene)
        except Exception as err:
            self.report({"ERROR"}, _err_msg(err))
            return {"CANCELLED"}
        finally:
            invalidate_jolt_ui_cache()
        self.report({"INFO"}, rpt_("Restored previous Rigid Body World cache"))
        return {"FINISHED"}


class ANGELO_OT_jolt_reset_rest(bpy.types.Operator):
    """Restore pre-simulation rest transforms saved before Jolt keyframe bake"""

    bl_idname = "angelo.jolt_reset_rest"
    bl_label = "Reset Jolt Rest Poses"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        try:
            res = jops.reset_jolt_rest_poses(context.scene)
        except Exception as err:
            self.report({"ERROR"}, _err_msg(err))
            return {"CANCELLED"}
        finally:
            invalidate_jolt_ui_cache()
        n_rst = int(res.get("restored_objects", 0))
        self.report({"INFO"}, plural_(n_rst, "Restored {n} object rest pose", "Restored {n} object rest poses", n=n_rst))
        return {"FINISHED"}


CLASSES = (
    ANGELO_PG_jolt_settings,
    ANGELO_OT_jolt_bake_world,
    ANGELO_OT_jolt_inspect_world,
    ANGELO_OT_jolt_free_cache,
    ANGELO_OT_jolt_restore_cache,
    ANGELO_OT_jolt_reset_rest,
)

_JOLT_PANEL_TYPES = ("SCENE_PT_rigid_body_world", "PHYSICS_PT_rigid_body")


def _draw_jolt_rigid_body_box(self, context):
    scene = getattr(context, "scene", None)
    rbw = getattr(scene, "rigidbody_world", None) if scene is not None else None
    if scene is None or rbw is None:
        return
    is_obj_panel = getattr(self, "bl_idname", "") == "PHYSICS_PT_rigid_body"
    obj = getattr(context, "object", None) if is_obj_panel else None
    if is_obj_panel and (obj is None or getattr(obj, "rigid_body", None) is None):
        return

    be = jbridge.jolt_backend_public_info()
    hw_badge = (
        iface_("Jolt {ver} · {t}T", ver=be.get("version", "5.6"), t=be.get("cpu_threads", 1))
        if be.get("available") else iface_("Unavailable")
    )

    outer = self.layout.column()
    outer.enabled = True
    box = outer.box()
    hdr = box.row(align=True)
    hdr.label(text=iface_("Angelo Jolt Physics"), icon="RIGID_BODY", translate=False)
    hdr.label(text=hw_badge, translate=False)

    diag, has_rest = _panel_summary_cached(scene, rbw)
    sub = box.row(align=True)
    sub.label(
        text=iface_(
            "Frames {sf}–{ef} · {a} active · {p} passive · {c} constraints",
            sf=diag["frame_start"], ef=diag["frame_end"],
            a=diag["active_bodies"], p=diag["passive_bodies"], c=diag["constraints"],
        ),
        translate=False,
    )

    if is_obj_panel and obj is not None:
        rbo = obj.rigid_body
        role = iface_("Passive") if rbo.type == "PASSIVE" else (
            iface_("Disabled") if not getattr(rbo, "enabled", True) else (
                iface_("Kinematic") if getattr(rbo, "kinematic", False) else iface_("Active")
            )
        )
        obj_row = box.row(align=True)
        obj_row.label(
            text=iface_("Object: {role} · Shape: {shape}", role=role, shape=str(getattr(rbo, "collision_shape", "CONVEX_HULL"))),
            translate=False,
        )
        if obj.matrix_world.determinant() < 0.0:
            box.label(text=iface_("Mirrored scale detected (auto-winding corrected)"), icon="INFO", translate=False)

    warns = diag.get("warnings") or ()
    if "scene_gravity_disabled" in warns:
        box.label(text=iface_("Scene gravity is disabled (0 m/s²)"), icon="INFO", translate=False)
    if "frame_start_below_1_use_keyframes_or_shift_start" in warns:
        box.label(text=iface_("Frame start < 1: use Keyframes mode"), icon="ERROR", translate=False)

    cfg = getattr(scene, "angelo_jolt", None)
    row = box.row(align=True)
    row.enabled = bool(be.get("available"))
    op_pc = row.operator("angelo.jolt_bake_world", text=iface_("Bake with Angelo Jolt"), icon="PLAY", translate=False)
    op_pc.use_scene_settings = True
    if cfg is not None:
        op_pc.bake_mode = cfg.bake_mode
    else:
        op_pc.bake_mode = "POINT_CACHE"
    op_kf = row.operator("angelo.jolt_bake_world", text=iface_("Keyframes"), icon="KEY_HLT", translate=False)
    op_kf.use_scene_settings = True
    op_kf.bake_mode = "KEYFRAMES"

    if cfg is not None:
        opt_row = box.row(align=True)
        opt_row.prop(
            cfg, "show_advanced",
            text=iface_("Options"),
            icon="TRIA_DOWN" if cfg.show_advanced else "TRIA_RIGHT",
            emboss=False,
            translate=False,
        )
        opt_row.prop(cfg, "bake_mode", text="")
        if cfg.show_advanced:
            col = box.column(align=True)
            col.prop(cfg, "use_ccd", text=iface_("Continuous Collision Detection (CCD)"), translate=False)
            col.prop(cfg, "decompose_concave", text=iface_("Auto-Decompose Concave Meshes"), translate=False)
            col.prop(cfg, "bonded_destruction", text=iface_("Bonded Structural Destruction"), translate=False)
            if cfg.bonded_destruction:
                col.prop(cfg, "glue_strength_mpa", text=iface_("Glue Strength (MPa)"), translate=False)

    util = box.row(align=True)
    util.operator("angelo.jolt_inspect_world", text=iface_("Inspect"), icon="VIEWZOOM", translate=False)
    if diag.get("cache_external"):
        util.operator("angelo.jolt_free_cache", text=iface_("Free Cache"), icon="TRASH", translate=False)
    if jops.JOLT_PREV_CACHE_PROP in scene:
        util.operator("angelo.jolt_restore_cache", text=iface_("Restore Prev"), icon="LOOP_BACK", translate=False)
    if has_rest:
        util.operator("angelo.jolt_reset_rest", text=iface_("Reset Rest"), icon="LOOP_BACK", translate=False)

    raw_meta = scene.get(jops.JOLT_META_PROP)
    if raw_meta:
        try:
            m = json.loads(str(raw_meta))
            if m.get("solver_mode") == "JOLT":
                meta_row = box.row(align=True)
                if int(m.get("bonds_created", 0)) > 0:
                    meta_row.label(
                        text=iface_(
                            "Last bake: {ms} ms · {b}/{tot} bonds broken · {sl} sleeping",
                            ms=m.get("solve_ms", 0.0),
                            b=m.get("broken_bonds_total", 0),
                            tot=m.get("bonds_created", 0),
                            sl=m.get("sleeping_bodies_final", 0),
                        ),
                        translate=False,
                    )
                else:
                    meta_row.label(
                        text=iface_(
                            "Last bake: {ms} ms · {n} bodies · {sl} sleeping",
                            ms=m.get("solve_ms", 0.0),
                            n=m.get("rigid_count", 0),
                            sl=m.get("sleeping_bodies_final", 0),
                        ),
                        translate=False,
                    )
        except Exception:
            pass


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.angelo_jolt = bpy.props.PointerProperty(type=ANGELO_PG_jolt_settings)
    for panel_name in _JOLT_PANEL_TYPES:
        panel_cls = getattr(bpy.types, panel_name, None)
        if panel_cls is not None:
            panel_cls.append(_draw_jolt_rigid_body_box)


def unregister():
    invalidate_jolt_ui_cache()
    for panel_name in _JOLT_PANEL_TYPES:
        panel_cls = getattr(bpy.types, panel_name, None)
        if panel_cls is not None:
            try:
                panel_cls.remove(_draw_jolt_rigid_body_box)
            except ValueError:
                pass
    if hasattr(bpy.types.Scene, "angelo_jolt"):
        del bpy.types.Scene.angelo_jolt
    for cls in reversed(CLASSES):
        try:
            bpy.utils.unregister_class(cls)
        except RuntimeError:
            pass
