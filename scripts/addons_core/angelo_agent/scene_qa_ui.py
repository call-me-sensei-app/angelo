# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""3D Viewport 'Scene QA & Clearance' sidebar panel for human artists (v3.2.0).

``NO_NUMPY_OK`` at import: lazy-imports ``agent_auto_qa``, ``agent_auto_qa_hooks``,
``action_spatial``, and ``deformable_bvh_bridge`` only when an artist runs an operator.
"""

import bpy
from bpy.props import BoolProperty, IntProperty, StringProperty

from .ui_text import iface_, join as ui_join, n_, plural_, rpt_

PANEL_TITLE = n_("Scene QA & Clearance")

# Volatile in-session QA state (never saved to .blend; cleared on load_pre).
_STATE = {
    "qa": None,
    "sweep": None,
    "clearance": None,
    "has_baseline": False,
}


def _clear_state(*_args):
    _STATE["qa"] = None
    _STATE["sweep"] = None
    _STATE["clearance"] = None
    _STATE["has_baseline"] = False


_clear_state._bpy_persistent = True


def last_scene_qa_state():
    """Return a shallow copy of the current Scene QA panel readout (for tests)."""
    return dict(_STATE)


def _active_session_key():
    """Return the active chat session key if open, else ``'default'``."""
    try:
        from . import ui
        ctrl = getattr(ui, "_controller", None)
        state = getattr(ctrl, "state", None) if ctrl is not None else None
        sid = state.get("id") if isinstance(state, dict) else None
        if sid:
            return str(sid)
    except Exception:  # noqa: BLE001
        pass
    return "default"


def _select_objects(context, names):
    layer = context.view_layer
    found = [layer.objects.get(n) for n in names if n]
    found = [o for o in found if o is not None]
    if not found:
        return False
    for obj in layer.objects:
        if obj.select_get():
            obj.select_set(False)
    for obj in found:
        obj.select_set(True)
    layer.objects.active = found[0]
    return True


def _extract_scene_records(context, qa):
    depsgraph = context.evaluated_depsgraph_get()
    meshes = [o for o in context.scene.objects if o.type == "MESH" and not o.hide_viewport]
    records, siblings = [], []
    for obj in meshes[:32]:
        arrs = qa.extract_mesh_arrays(obj, depsgraph=depsgraph, need_uvs=True)
        if arrs is None:
            continue
        verts, tris, loop_uvs = arrs
        records.append({
            "name": obj.name, "verts": verts, "tris": tris, "loop_uvs": loop_uvs,
        })
        siblings.append((obj.name, verts, tris))
    return records, siblings


def _issue_target_name(issue):
    """Extract primary object name from a QA check record."""
    for key in ("object", "object_a"):
        if issue.get(key):
            return str(issue[key])
    name = str(issue.get("name") or "")
    if ":" in name:
        tail = name.split(":", 1)[1]
        return tail.split("<->", 1)[0].strip()
    return ""


class ANGELO_OT_scene_qa_run(bpy.types.Operator):
    bl_idname = "angelo.scene_qa_run"
    bl_label = "Run Scene QA"
    bl_description = "Run fast BVH4 geometry integrity and inter-mesh clearance checks on the current scene"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from . import agent_auto_qa as qa
        from . import agent_auto_qa_hooks as hooks

        records, siblings = _extract_scene_records(context, qa)
        if not records:
            self.report({"WARNING"}, rpt_("No visible mesh objects in the scene."))
            return {"CANCELLED"}

        report = qa.run_auto_qa_arrays(records, sibling_records=siblings, budget_ms=150.0)
        sk = _active_session_key()
        base_entry = hooks.get_qa_baseline(sk)
        if base_entry is None:
            base_entry = hooks._try_load_project_baseline(sk)
        _STATE["has_baseline"] = base_entry is not None
        diff = (
            qa.diff_qa_report(report, base_entry["baseline"], allowlist=base_entry.get("allowlist") or ())
            if base_entry is not None else None
        )
        issues = list(report.get("issues") or ())
        if diff is not None:
            shown_issues = list(diff.get("regressions") or ())
            suppressed = int(diff.get("unchanged_suppressed") or 0) + int(diff.get("allowlisted_suppressed") or 0)
            ok = bool(diff.get("ok", not shown_issues))
        else:
            shown_issues = issues
            suppressed = 0
            ok = bool(report.get("ok", not issues))

        _STATE["qa"] = {
            "ok": ok,
            "checked": len(records),
            "issue_count": len(shown_issues),
            "total_issues": len(issues),
            "suppressed": suppressed,
            "issues": shown_issues[:8],
            "raw_report": report,
        }
        if ok:
            msg = (rpt_("Scene QA clean ({n} meshes · {s} baseline suppressed)", n=len(records), s=suppressed)
                   if suppressed else rpt_("Scene QA clean ({n} meshes checked)", n=len(records)))
            self.report({"INFO"}, msg)
        else:
            self.report(
                {"WARNING"},
                rpt_(
                    "Scene QA found {issues} across {meshes}",
                    issues=plural_(len(shown_issues), "{count} issue", "{count} issues"),
                    meshes=plural_(len(records), "{count} mesh", "{count} meshes"),
                ),
            )
        return {"FINISHED"}


class ANGELO_OT_scene_qa_sweep(bpy.types.Operator):
    bl_idname = "angelo.scene_qa_sweep"
    bl_label = "Sweep Timeline QA"
    bl_description = "Sample animation frames across the scene range and flag interpenetration or geometry regressions"
    bl_options = {"REGISTER"}

    max_frames: IntProperty(name="Max Sampled Frames", default=12, min=2, max=64)

    def execute(self, context):
        from . import agent_auto_qa as qa
        from . import agent_auto_qa_hooks as hooks

        scene = context.scene
        start, end = int(scene.frame_start), int(scene.frame_end)
        if end <= start:
            frames = [int(scene.frame_current)]
        else:
            span = end - start
            count = min(int(self.max_frames), span + 1)
            frames = sorted({start + round(i * span / max(1, count - 1)) for i in range(count)})

        base_entry = hooks.get_qa_baseline(_active_session_key())
        res = qa.run_auto_qa_frames(
            scene,
            frames=frames,
            baseline=base_entry["baseline"] if base_entry else None,
            allowlist=base_entry.get("allowlist") or () if base_entry else (),
        )
        failing = list(res.get("failing_frames") or ())
        worst_frame = res.get("worst_frame")
        if worst_frame is None and failing:
            worst_frame = failing[0]["frame"] if isinstance(failing[0], dict) else failing[0]
        _STATE["sweep"] = {
            "ok": bool(res.get("ok", not failing)),
            "frames_tested": int(res.get("frames_evaluated") or len(frames)),
            "failing_count": len(failing),
            "worst_frame": worst_frame,
            "issues": list(res.get("issues") or ())[:6],
        }
        if _STATE["sweep"]["ok"]:
            self.report({"INFO"}, rpt_("Timeline QA clean across {n} sampled frames", n=_STATE["sweep"]["frames_tested"]))
        else:
            self.report(
                {"WARNING"},
                rpt_(
                    "Timeline QA: {frames} failed (worst: frame {wf})",
                    frames=plural_(len(failing), "{count} frame", "{count} frames"),
                    wf=worst_frame,
                ),
            )
        return {"FINISHED"}


class ANGELO_OT_scene_qa_clearance(bpy.types.Operator):
    bl_idname = "angelo.scene_qa_clearance"
    bl_label = "Measure 2-Mesh Clearance"
    bl_description = "Measure exact BVH4 surface gap or penetration depth between two selected meshes"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from . import action_spatial, deformable_bvh_bridge

        selected = [o for o in (context.selected_objects or ()) if o.type == "MESH"]
        if len(selected) < 2:
            self.report({"ERROR"}, rpt_("Select two mesh objects to measure clearance."))
            return {"CANCELLED"}
        active = context.active_object if context.active_object in selected else selected[0]
        other = next((o for o in selected if o is not active), selected[1])
        try:
            res = action_spatial.mesh_clearance(active, other, depsgraph=context.evaluated_depsgraph_get())
        except Exception as exc:  # noqa: BLE001
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        _STATE["clearance"] = {
            "a": active.name,
            "b": other.name,
            "state": str(res.get("state") or "UNKNOWN"),
            "gap_mm": float(res.get("gap_mm") or 0.0),
            "penetration_mm": float(res.get("penetration_mm") or 0.0),
            "native_bvh4": bool(deformable_bvh_bridge.bvh4_native_available()),
        }
        st = _STATE["clearance"]
        if st["state"] == "INTERSECTING":
            self.report({"WARNING"}, rpt_("INTERSECTING: {a} ↔ {b} ({mm:.2f} mm penetration)",
                                          a=st["a"], b=st["b"], mm=st["penetration_mm"]))
        else:
            self.report({"INFO"}, rpt_("{state}: {a} ↔ {b} ({mm:.2f} mm gap)",
                                       state=st["state"], a=st["a"], b=st["b"], mm=st["gap_mm"]))
        return {"FINISHED"}


class ANGELO_OT_scene_qa_select(bpy.types.Operator):
    bl_idname = "angelo.scene_qa_select"
    bl_label = "Select QA Object"
    bl_description = "Select the object reported by Scene QA"
    bl_options = {"REGISTER", "INTERNAL"}

    object_name: StringProperty(name="Object Name", default="")

    def execute(self, context):
        if not _select_objects(context, [self.object_name]):
            self.report({"WARNING"}, rpt_("Object not found: {name}", name=self.object_name))
            return {"CANCELLED"}
        return {"FINISHED"}


class ANGELO_OT_scene_qa_jump_frame(bpy.types.Operator):
    bl_idname = "angelo.scene_qa_jump_frame"
    bl_label = "Jump to Failing Frame"
    bl_description = "Move the timeline cursor to the frame flagged by Timeline QA"
    bl_options = {"REGISTER", "INTERNAL"}

    frame: IntProperty(name="Frame", default=1)

    def execute(self, context):
        context.scene.frame_set(int(self.frame))
        return {"FINISHED"}


class ANGELO_OT_scene_qa_baseline_accept(bpy.types.Operator):
    bl_idname = "angelo.scene_qa_baseline_accept"
    bl_label = "Accept as Baseline"
    bl_description = "Accept current QA findings as the known baseline so only new regressions alert"
    bl_options = {"REGISTER"}

    save_sidecar: BoolProperty(
        name="Save to Project Folder",
        default=False,
        description="Write .angelo_qa_baseline.json beside the saved .blend file",
    )

    def execute(self, context):
        from . import agent_auto_qa as qa
        from . import agent_auto_qa_hooks as hooks

        qa_state = _STATE.get("qa")
        report = qa_state.get("raw_report") if isinstance(qa_state, dict) else None
        if report is None:
            records, siblings = _extract_scene_records(context, qa)
            report = qa.run_auto_qa_arrays(records, sibling_records=siblings, budget_ms=150.0)
        sk = _active_session_key()
        hooks.set_qa_baseline(sk, report, save_to_project=bool(self.save_sidecar))
        entry = hooks.get_qa_baseline(sk) or {}
        _STATE["has_baseline"] = True
        if entry.get("path"):
            self.report({"INFO"}, rpt_("Accepted QA baseline and saved to {path}", path=entry["path"]))
        else:
            self.report({"INFO"}, rpt_("Accepted current Scene QA findings as session baseline"))
        return {"FINISHED"}


class ANGELO_OT_scene_qa_baseline_clear(bpy.types.Operator):
    bl_idname = "angelo.scene_qa_baseline_clear"
    bl_label = "Clear Baseline"
    bl_description = "Clear the accepted Scene QA baseline so all findings are reported again"
    bl_options = {"REGISTER"}

    def execute(self, _context):
        from . import agent_auto_qa_hooks as hooks

        hooks.clear_qa_baseline(_active_session_key())
        _STATE["has_baseline"] = False
        self.report({"INFO"}, rpt_("Cleared Scene QA baseline"))
        return {"FINISHED"}


class ANGELO_PT_scene_qa(bpy.types.Panel):
    bl_label = "Scene QA & Clearance"
    bl_idname = "ANGELO_PT_scene_qa"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Angelo"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout

        box = layout.box()
        box.label(text=iface_("Scene QA & Baseline"), icon="CHECKMARK", translate=False)
        box.operator("angelo.scene_qa_run", text=iface_("Run Scene QA"), icon="PLAY", translate=False)
        row = box.row(align=True)
        row.operator("angelo.scene_qa_baseline_accept", text=iface_("Accept Baseline"), translate=False)
        row.operator("angelo.scene_qa_baseline_clear", text=iface_("Clear"), translate=False)
        qa_state = _STATE.get("qa")
        if qa_state:
            icon = "CHECKMARK" if qa_state["ok"] else "ERROR"
            summary = (
                iface_("Clean ({n} meshes · {s} suppressed)", n=qa_state["checked"], s=qa_state["suppressed"])
                if qa_state["ok"] and qa_state["suppressed"]
                else (iface_("Clean ({n} meshes)", n=qa_state["checked"]) if qa_state["ok"]
                      else ui_join([
                          plural_(qa_state["issue_count"], "{count} issue", "{count} issues"),
                          plural_(qa_state["checked"], "{count} mesh", "{count} meshes"),
                      ]))
            )
            box.label(text=summary, icon=icon, translate=False)
            for issue in qa_state["issues"][:6]:
                if not isinstance(issue, dict):
                    continue
                obj_name = _issue_target_name(issue)
                label = str(issue.get("name") or issue.get("kind") or "issue")
                irow = box.row(align=True)
                irow.label(text=label[:48], icon="ERROR", translate=False)
                if obj_name:
                    op = irow.operator("angelo.scene_qa_select", text="", icon="RESTRICT_SELECT_OFF")
                    op.object_name = obj_name

        box = layout.box()
        box.label(text=iface_("Timeline QA Sweep"), icon="TIME", translate=False)
        box.operator("angelo.scene_qa_sweep", text=iface_("Sweep Timeline QA"), icon="PLAY", translate=False)
        sweep = _STATE.get("sweep")
        if sweep:
            icon = "CHECKMARK" if sweep["ok"] else "ERROR"
            box.label(
                text=iface_("{n} frames · {f} failing", n=sweep["frames_tested"], f=sweep["failing_count"]),
                icon=icon, translate=False,
            )
            if sweep.get("worst_frame") is not None:
                op = box.operator(
                    "angelo.scene_qa_jump_frame",
                    text=iface_("Jump to Frame {f}", f=sweep["worst_frame"]),
                    icon="MARKER_HLT", translate=False,
                )
                op.frame = int(sweep["worst_frame"])

        box = layout.box()
        box.label(text=iface_("2-Mesh Clearance"), icon="MOD_BOOLEAN", translate=False)
        box.operator("angelo.scene_qa_clearance", text=iface_("Measure Selected Pair"), translate=False)
        cl = _STATE.get("clearance")
        if cl:
            icon = "ERROR" if cl["state"] == "INTERSECTING" else "CHECKMARK"
            metric = (
                iface_("{mm:.2f} mm penetration", mm=cl["penetration_mm"])
                if cl["state"] == "INTERSECTING"
                else iface_("{mm:.2f} mm gap", mm=cl["gap_mm"])
            )
            state_lbl = {
                "INTERSECTING": iface_("Overlapping"),
                "CONTACT": iface_("Touching"),
                "NEAR": iface_("Close"),
                "CLEAR": iface_("Clear"),
            }.get(cl["state"], str(cl["state"]))
            badge = iface_("Fast 3D check") if cl["native_bvh4"] else iface_("Standard check")
            box.label(text=f"{cl['a']} ↔ {cl['b']}", translate=False)
            box.label(text=f"{state_lbl} · {metric} ({badge})", icon=icon, translate=False)


CLASSES = (
    ANGELO_OT_scene_qa_run,
    ANGELO_OT_scene_qa_sweep,
    ANGELO_OT_scene_qa_clearance,
    ANGELO_OT_scene_qa_select,
    ANGELO_OT_scene_qa_jump_frame,
    ANGELO_OT_scene_qa_baseline_accept,
    ANGELO_OT_scene_qa_baseline_clear,
    ANGELO_PT_scene_qa,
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
