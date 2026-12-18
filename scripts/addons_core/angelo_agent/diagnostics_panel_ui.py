# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sensei-style 3D Viewport 'Fit & Rig Diagnostics' sidebar panel for artists (v3.0.0).

Exposes one-click Rest Bind A/B, Shape-Key Diff + Facial Motion Sweep, Paper Seam A/B + Draped Paper_mm/KES/Crossings
+ Playback Extension Scan, Review Provenance Pin/Drift, and Hair Root/Underside audits.
"""

import json

import bpy
import numpy as np

from .ui_text import iface_, n_, rpt_

PANEL_TITLE = n_("Fit & Rig Diagnostics")
SEC_BIND = n_("Rest Bind A/B")
SEC_SHAPE = n_("Shape Keys & Facial Sweep")
SEC_CLOTH = n_("Garment Pattern, Stretch & Motion")
SEC_PROV = n_("Provenance & Hair Audit")

# Volatile in-session diagnostic state (never saved to .blend; cleared on load_pre).
_STATE = {
    "bind_a": None,
    "bind_cmp": None,
    "sk_a": None,
    "sk_cmp": None,
    "face_sweep": None,
    "cloth_check": None,
    "cloth_scan": None,
    "prov_pin": None,
    "prov_cmp": None,
    "hair_audit": None,
}


def _clear_state(*_args):
    for k in _STATE:
        _STATE[k] = None


_clear_state._bpy_persistent = True


def last_diagnostics_state():
    """Return a shallow copy of the current diagnostic panel readout (for host/Blender tests)."""
    return dict(_STATE)


class ANGELO_OT_diag_bind_snap(bpy.types.Operator):
    bl_idname = "angelo.diag_bind_snap"
    bl_label = "Snapshot Bind A"
    bl_description = "Capture exact rest-armature bind fingerprint from the active armature or bound mesh"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from . import rig_bind_audit
        try:
            _STATE["bind_a"] = rig_bind_audit.read_armature_bind(context.active_object, scene=context.scene)
            _STATE["bind_cmp"] = None
        except Exception as exc:  # noqa: BLE001
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Pinned Bind A: {name} ({bones} bones)",
                                   name=_STATE["bind_a"]["name"], bones=_STATE["bind_a"]["bones"]))
        return {"FINISHED"}


class ANGELO_OT_diag_bind_compare(bpy.types.Operator):
    bl_idname = "angelo.diag_bind_compare"
    bl_label = "Compare Bind vs A"
    bl_description = "Compare the active armature or bound mesh against pinned Bind A"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from . import rig_bind_audit
        if _STATE["bind_a"] is None:
            self.report({"ERROR"}, rpt_("Snapshot Bind A first."))
            return {"CANCELLED"}
        try:
            bind_b = rig_bind_audit.read_armature_bind(context.active_object, scene=context.scene)
            _STATE["bind_cmp"] = rig_bind_audit.compare_armature_binds(_STATE["bind_a"], bind_b)
        except Exception as exc:  # noqa: BLE001
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        cmp = _STATE["bind_cmp"]
        self.report({"INFO"} if cmp["match"] else {"WARNING"}, rpt_("Bind A/B: {status}", status=cmp["status"]))
        return {"FINISHED"}


class ANGELO_OT_diag_sk_snap(bpy.types.Operator):
    bl_idname = "angelo.diag_sk_snap"
    bl_label = "Snapshot Shape Keys A"
    bl_description = "Capture exact relative shape-key library fingerprint from the active mesh"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from . import rig_bind_audit
        try:
            _STATE["sk_a"] = rig_bind_audit.read_shape_key_library(context.active_object, scene=context.scene)
            _STATE["sk_cmp"] = None
        except Exception as exc:  # noqa: BLE001
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Pinned Shape Keys A: {name} ({count} keys)",
                                   name=_STATE["sk_a"]["name"], count=len(_STATE["sk_a"]["keys"])))
        return {"FINISHED"}


class ANGELO_OT_diag_sk_compare(bpy.types.Operator):
    bl_idname = "angelo.diag_sk_compare"
    bl_label = "Compare Shape Keys vs A"
    bl_description = "Diff the active mesh's relative shape-key library against Snapshot A"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from . import rig_bind_audit
        if _STATE["sk_a"] is None:
            self.report({"ERROR"}, rpt_("Snapshot Shape Keys A first."))
            return {"CANCELLED"}
        try:
            sk_b = rig_bind_audit.read_shape_key_library(context.active_object, scene=context.scene)
            _STATE["sk_cmp"] = rig_bind_audit.compare_shape_key_libraries(_STATE["sk_a"], sk_b)
        except Exception as exc:  # noqa: BLE001
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        cmp = _STATE["sk_cmp"]
        msg = rpt_("Shape keys match.") if cmp["match"] else rpt_(
            "Shape key diff: {c} changed, {m} missing, {a} added",
            c=len(cmp["channels"]), m=len(cmp["missing"]), a=len(cmp["added"]),
        )
        self.report({"INFO"} if cmp["match"] else {"WARNING"}, msg)
        return {"FINISHED"}


class ANGELO_OT_diag_face_sweep(bpy.types.Operator):
    bl_idname = "angelo.diag_face_sweep"
    bl_label = "Run Facial Motion Sweep"
    bl_description = "Sweep single and compound facial shape keys across low/med/full intensities on both profiles"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from . import face_rig_facts
        obj = context.active_object
        if obj is None or obj.type != "MESH" or not getattr(obj.data, "shape_keys", None):
            self.report({"ERROR"}, rpt_("Select a mesh with shape keys."))
            return {"CANCELLED"}
        me = obj.data
        kbs = list(me.shape_keys.key_blocks)
        if len(kbs) < 2:
            self.report({"ERROR"}, rpt_("Mesh needs at least one expression shape key."))
            return {"CANCELLED"}
        me.calc_loop_triangles()
        nv, nt = len(me.vertices), len(me.loop_triangles)
        base = np.empty(nv * 3, dtype=np.float32)
        kbs[0].data.foreach_get("co", base)
        b3 = base.reshape(nv, 3).astype(np.float64)
        tb = np.empty(nt * 3, dtype=np.int32)
        me.loop_triangles.foreach_get("vertices", tb)
        shapes = {}
        buf = np.empty(nv * 3, dtype=np.float32)
        for kb in kbs[1:]:
            if len(kb.data) == nv:
                kb.data.foreach_get("co", buf)
                shapes[kb.name] = buf.reshape(nv, 3).astype(np.float64) - b3
        rep = face_rig_facts.sweep_motion(b3, tb.reshape(nt, 3), shapes, landmarks=None)
        _STATE["face_sweep"] = {
            "object": obj.name, "ok": rep["ok"], "poses_tested": rep["poses_tested"],
            "issue_count": rep["issue_count"], "issues": rep["issues"][:5],
        }
        self.report({"INFO"} if rep["ok"] else {"WARNING"},
                    rpt_("Facial sweep ({poses} poses): {issues} issues",
                         poses=rep["poses_tested"], issues=rep["issue_count"]))
        return {"FINISHED"}


class ANGELO_OT_diag_cloth_check(bpy.types.Operator):
    bl_idname = "angelo.diag_cloth_check"
    bl_label = "Audit Paper_mm, KES & Crossings"
    bl_description = "Measure Paper_mm grain stretch, KES range compliance, and display-surface crossings on active garment"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from .garment_pattern_editor_audit import extra_cloth_diagnosis
        from .garment_pattern_templates import validate_pattern_graph_structure
        obj = context.active_object
        if obj is None or obj.type != "MESH":
            self.report({"ERROR"}, rpt_("Select a garment mesh."))
            return {"CANCELLED"}
        extra = extra_cloth_diagnosis(obj)
        pat_warns = pat_errs = 0
        if "angelo_pattern_graph" in obj.data:
            try:
                val = validate_pattern_graph_structure(json.loads(str(obj.data["angelo_pattern_graph"])))
                pat_warns, pat_errs = len(val["warnings"]), len(val["errors"])
            except Exception:  # noqa: BLE001
                pass
        dc = extra.get("display_crossings") or {}
        kc = extra.get("kes_check") or {}
        _STATE["cloth_check"] = {
            "object": obj.name,
            "display_crossings": int(dc.get("crossing_count", 0)),
            "kes_ok": kc.get("ok", True) if kc else None,
            "kes_extrap": int(kc.get("extrapolated_faces", 0)) if kc else 0,
            "pattern_warnings": pat_warns,
            "pattern_errors": pat_errs,
            "has_paper_uv": extra.get("paper_uv_stretch") is not None,
        }
        ok = (_STATE["cloth_check"]["display_crossings"] == 0 and pat_errs == 0 and _STATE["cloth_check"]["kes_ok"] is not False)
        self.report({"INFO"} if ok else {"WARNING"},
                    rpt_("Garment audit: {x} crossings, {k} KES extrap, {w} pattern warnings",
                         x=_STATE["cloth_check"]["display_crossings"],
                         k=_STATE["cloth_check"]["kes_extrap"], w=pat_warns))
        return {"FINISHED"}


class ANGELO_OT_diag_cloth_playback_scan(bpy.types.Operator):
    bl_idname = "angelo.diag_cloth_playback_scan"
    bl_label = "Scan Playback Stretch Range"
    bl_description = "Scan Paper_mm U/V cloth extension across the scene frame range for excursion runs and persistent faces"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from . import cloth_motion_audit
        obj = context.active_object
        if obj is None or obj.type != "MESH":
            self.report({"ERROR"}, rpt_("Select a garment mesh with a Paper_mm UV layer."))
            return {"CANCELLED"}
        try:
            res = cloth_motion_audit.audit_playback_extension_range(obj, scene=context.scene)
            _STATE["cloth_scan"] = res
        except Exception as exc:  # noqa: BLE001
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"} if res["ok"] else {"WARNING"},
                    rpt_("Playback scan ({frames}f): {runs} excursion runs, max {area} cm2",
                         frames=res["frames"], runs=len(res["excursion_runs"]),
                         area=res["max_simultaneous_area_cm2"]))
        return {"FINISHED"}


class ANGELO_OT_diag_prov_pin(bpy.types.Operator):
    bl_idname = "angelo.diag_prov_pin"
    bl_label = "Pin Scene Provenance"
    bl_description = "Hash current meshes, UVs, atlases, shaders, lighting, and bind to detect silent asset drift"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from . import review_provenance
        _STATE["prov_pin"] = review_provenance.capture_scene_provenance(context.scene)
        _STATE["prov_cmp"] = None
        self.report({"INFO"}, rpt_("Pinned scene provenance #{dig}", dig=_STATE["prov_pin"]["input_digest"][:12]))
        return {"FINISHED"}


class ANGELO_OT_diag_prov_check(bpy.types.Operator):
    bl_idname = "angelo.diag_prov_check"
    bl_label = "Check Provenance Drift"
    bl_description = "Compare live scene against the pinned provenance digest and list stale input categories"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from . import review_provenance
        if _STATE["prov_pin"] is None:
            self.report({"ERROR"}, rpt_("Pin Scene Provenance first."))
            return {"CANCELLED"}
        now = review_provenance.capture_scene_provenance(context.scene)
        _STATE["prov_cmp"] = review_provenance.verify_provenance(_STATE["prov_pin"], now)
        cmp = _STATE["prov_cmp"]
        if cmp["ok"]:
            self.report({"INFO"}, rpt_("Scene provenance matches pinned digest."))
        else:
            self.report({"WARNING"}, rpt_("Provenance drift in: {fields}", fields=", ".join(cmp["stale_fields"])))
        return {"FINISHED"}


class ANGELO_OT_diag_hair_audit(bpy.types.Operator):
    bl_idname = "angelo.diag_hair_audit"
    bl_label = "Audit Hair Roots & Undersides"
    bl_description = "Check selected hair meshes for pinched 3D root chord widths and hollow open undersides"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from . import hair_sculpt_spec_deep_audit as hdeep
        meshes = [o for o in (context.selected_objects or ()) if o.type == "MESH"]
        if not meshes and context.active_object and context.active_object.type == "MESH":
            meshes = [context.active_object]
        if not meshes:
            self.report({"ERROR"}, rpt_("Select one or more hair lock meshes."))
            return {"CANCELLED"}
        res = hdeep.audit_built_hair_geometry({"built_by_layer": {"Selected": meshes}}, {})
        _STATE["hair_audit"] = {
            "checked": res["all_layer_root_widths"]["checked_locks"],
            "pinched": res["all_layer_root_widths"]["pinched_count"],
            "min_root_mm": res["all_layer_root_widths"]["min_root_width_mm"],
            "hollow": res["hidden_undersides"]["hollow_underside_count"],
        }
        ok = (_STATE["hair_audit"]["pinched"] == 0 and _STATE["hair_audit"]["hollow"] == 0)
        self.report({"INFO"} if ok else {"WARNING"},
                    rpt_("Hair audit ({n} locks): {p} pinched roots, {h} hollow undersides",
                         n=_STATE["hair_audit"]["checked"], p=_STATE["hair_audit"]["pinched"],
                         h=_STATE["hair_audit"]["hollow"]))
        return {"FINISHED"}


class ANGELO_PT_fit_rig_diagnostics(bpy.types.Panel):
    bl_label = "Fit & Rig Diagnostics"
    bl_idname = "ANGELO_PT_fit_rig_diagnostics"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Angelo"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout

        # 1. Rest Bind A/B
        box = layout.box()
        box.label(text=iface_(SEC_BIND), icon="ARMATURE_DATA", translate=False)
        row = box.row(align=True)
        row.operator("angelo.diag_bind_snap", text=iface_("Snap Bind A"), translate=False)
        row.operator("angelo.diag_bind_compare", text=iface_("Compare vs A"), translate=False)
        if _STATE["bind_cmp"]:
            c = _STATE["bind_cmp"]
            box.label(text=c["status"], icon="CHECKMARK" if c["match"] else "ERROR", translate=False)
        elif _STATE["bind_a"]:
            box.label(text=iface_("A: {name} ({bones}b)", name=_STATE["bind_a"]["name"], bones=_STATE["bind_a"]["bones"]),
                      translate=False)

        # 2. Shape Keys & Facial Sweep
        box = layout.box()
        box.label(text=iface_(SEC_SHAPE), icon="SHAPEKEY_DATA", translate=False)
        row = box.row(align=True)
        row.operator("angelo.diag_sk_snap", text=iface_("Snap Keys A"), translate=False)
        row.operator("angelo.diag_sk_compare", text=iface_("Diff vs A"), translate=False)
        box.operator("angelo.diag_face_sweep", text=iface_("Facial Motion Sweep"), icon="PLAY", translate=False)
        if _STATE["sk_cmp"]:
            sc = _STATE["sk_cmp"]
            box.label(text=iface_("Match") if sc["match"] else iface_("{c} changed · {m} missing",
                                                                      c=len(sc["channels"]), m=len(sc["missing"])),
                      icon="CHECKMARK" if sc["match"] else "ERROR", translate=False)
        if _STATE["face_sweep"]:
            fs = _STATE["face_sweep"]
            box.label(text=iface_("Sweep: {p} poses · {i} issues", p=fs["poses_tested"], i=fs["issue_count"]),
                      icon="CHECKMARK" if fs["ok"] else "ERROR", translate=False)

        # 3. Cloth Pattern, KES, Crossings & Playback Scan
        box = layout.box()
        box.label(text=iface_(SEC_CLOTH), icon="MOD_CLOTH", translate=False)
        box.operator("angelo.diag_cloth_check", text=iface_("Audit Paper_mm, KES & Crossings"), translate=False)
        box.operator("angelo.diag_cloth_playback_scan", text=iface_("Scan Playback Stretch"), translate=False)
        if _STATE["cloth_check"]:
            cc = _STATE["cloth_check"]
            box.label(text=iface_("{x} crossings · {k} KES extrap · {w} pat warn",
                                  x=cc["display_crossings"], k=cc["kes_extrap"], w=cc["pattern_warnings"]),
                      icon="CHECKMARK" if (cc["display_crossings"] == 0 and cc["kes_ok"] is not False) else "ERROR",
                      translate=False)
        if _STATE["cloth_scan"]:
            cs = _STATE["cloth_scan"]
            box.label(text=iface_("Scan {f}f: {r} runs · {a} cm2 peak",
                                  f=cs["frames"], r=len(cs["excursion_runs"]), a=cs["max_simultaneous_area_cm2"]),
                      icon="CHECKMARK" if cs["ok"] else "ERROR", translate=False)

        # 4. Provenance & Hair Deep Audit
        box = layout.box()
        box.label(text=iface_(SEC_PROV), icon="CHECKED", translate=False)
        row = box.row(align=True)
        row.operator("angelo.diag_prov_pin", text=iface_("Pin Provenance"), translate=False)
        row.operator("angelo.diag_prov_check", text=iface_("Check Drift"), translate=False)
        box.operator("angelo.diag_hair_audit", text=iface_("Audit Hair Roots & Undersides"), translate=False)
        if _STATE["prov_cmp"]:
            pc = _STATE["prov_cmp"]
            txt = iface_("Provenance clean") if pc["ok"] else iface_("Drift: {f}", f=", ".join(pc["stale_fields"][:3]))
            box.label(text=txt, icon="CHECKMARK" if pc["ok"] else "ERROR", translate=False)
        elif _STATE["prov_pin"]:
            box.label(text=iface_("Pinned #{d}", d=_STATE["prov_pin"]["input_digest"][:10]), translate=False)
        if _STATE["hair_audit"]:
            ha = _STATE["hair_audit"]
            box.label(text=iface_("Hair: {p} pinched · {h} hollow ({m} mm min)",
                                  p=ha["pinched"], h=ha["hollow"], m=ha["min_root_mm"]),
                      icon="CHECKMARK" if (ha["pinched"] == 0 and ha["hollow"] == 0) else "ERROR", translate=False)


CLASSES = (
    ANGELO_OT_diag_bind_snap,
    ANGELO_OT_diag_bind_compare,
    ANGELO_OT_diag_sk_snap,
    ANGELO_OT_diag_sk_compare,
    ANGELO_OT_diag_face_sweep,
    ANGELO_OT_diag_cloth_check,
    ANGELO_OT_diag_cloth_playback_scan,
    ANGELO_OT_diag_prov_pin,
    ANGELO_OT_diag_prov_check,
    ANGELO_OT_diag_hair_audit,
    ANGELO_PT_fit_rig_diagnostics,
)


def register():
    from . import app_hooks
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    app_hooks.add_handler(bpy.app.handlers.load_pre, _clear_state)


def unregister():
    from . import app_hooks
    app_hooks.remove_handler(bpy.app.handlers.load_pre, _clear_state)
    _clear_state()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
