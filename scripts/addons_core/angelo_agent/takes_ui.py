# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Takes & Render Overrides Blender operators, card source, and chat + menu registration.

Reachable from ``+ -> Render -> Takes & Overrides`` and F3 search via ``angelo.takes_card``.
"""

from pathlib import Path

import bpy

from . import (
    card_host,
    card_keep_clear,
    card_scene,
    chat_destinations,
    takes_card as card_mod,
    takes_engine as eng,
    takes_review as rev,
)
from .takes_spec import (
    CLAY_MATERIAL_TOKEN,
    COLOR_PRESETS,
    RENDER_ENGINES,
    RULE_PRESET_SPECS,
    TAKE_ACTIONS,
    confine_batch_output_dir,
    plan_batch_render,
)
from .ui_text import iface_, n_, plural_, rpt_

TITLE = n_("Takes & Render Queue")
WHY = n_("Switch non-destructive scene takes (camera, lighting, visibility, clay override), batch render, and run background render queues")
GLYPH = "takes"

_MSG_CAPTURED = n_("Captured take '{name}'.")
_MSG_UPDATED = n_("Updated active take '{name}' from current scene.")
_MSG_RENAMED = n_("Renamed take '{old}' to '{name}'.")
_MSG_RENAME_EMPTY = n_("Enter a new take name first.")
_MSG_CLAY = n_("Created clay take '{name}' and activated it.")
_MSG_RULE = n_("Created rule take '{name}' and activated it.")
_MSG_RULE_NONE = n_("Choose a rule override preset first.")
_MSG_ACTIVATED = n_("Activated take '{name}'.")
_MSG_RESTORED = n_("Restored Base scene.")
_MSG_DELETED = n_("Deleted take '{name}'.")
_MSG_MARKED = n_("Updated batch mark on '{name}'.")
_MSG_BATCH_NONE = n_("No marked takes to render.")
_MSG_REVIEW_MISSING = n_("Render takes first to generate a review sheet.")
_MSG_REVIEW_OPENED = n_("Opened take review sheet.")
_MSG_REVIEW_OPEN_FAILED = n_("Could not open take review sheet.")
_MSG_LINKED = n_("Cannot edit takes on a linked scene.")
_MSG_NO_ACTIVE = n_("Activate a take before updating it.")
_MSG_RQ_ENQUEUED = n_("Enqueued {count} background render jobs.")
_MSG_RQ_STARTED = n_("Render queue started in background.")
_MSG_RQ_PAUSED = n_("Render queue will pause after the current frame.")
_MSG_RQ_RESUMED = n_("Resumed render queue in background.")
_MSG_RQ_CANCELLED = n_("Cancelled active render queue job.")
_MSG_RQ_SHEET = n_("Generated Director HTML review sheet.")
_MSG_RQ_CLEARED = n_("Cleared finished render queue jobs.")

_TAG_CLAY = n_("Clay")
_TAG_CYCLES = n_("Cycles")
_TAG_EEVEE = n_("EEVEE")
_TAG_WORKBENCH = n_("Workbench")


def _engine_tag(engine_name):
    eng_id = str(engine_name or "").upper()
    if eng_id == "CYCLES":
        return iface_(_TAG_CYCLES)
    if eng_id in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
        return iface_(_TAG_EEVEE)
    if eng_id == "BLENDER_WORKBENCH":
        return iface_(_TAG_WORKBENCH)
    return str(engine_name or "").replace("_", " ").strip().title()


def _take_summary(take):
    parts = []
    if take.get("camera"):
        parts.append(take["camera"])
    if take.get("override_material") == CLAY_MATERIAL_TOKEN:
        parts.append(iface_(_TAG_CLAY))
    elif take.get("override_material"):
        parts.append(take["override_material"])
    if take.get("render_engine") and take["render_engine"] != "KEEP":
        parts.append(_engine_tag(take["render_engine"]))
    if take.get("frame_start") is not None or take.get("frame_end") is not None:
        parts.append(f"{take.get('frame_start', '')}-{take.get('frame_end', '')}")
    return ", ".join(parts[:2])


def _next_take_name(scene, prefix="Take"):
    store = eng.load_store(scene)
    existing = set(store["takes"])
    idx = len(existing) + 1
    while f"{prefix}_{idx:02d}" in existing:
        idx += 1
    return f"{prefix}_{idx:02d}"


class _TakesSource:
    """Undo-safe adapter binding ``TakesCard`` to live Blender scene takes via ``card_scene``."""

    def __init__(self, scope=None):
        self.scope = scope
        self.card = None

    def clipboard(self):
        wm = getattr(bpy.context, "window_manager", None)
        return getattr(wm, "clipboard", "") if wm is not None else ""

    def _scene(self, host=None):
        _window, scene, _layer = card_scene.scene_and_layer(self.card, self.scope, host)
        return scene

    def snapshot(self):
        scene = self._scene()
        if scene is None:
            return card_mod.Snapshot()
        store = eng.load_store(scene)
        active = store.get("active_take") or ""
        items = tuple(
            card_mod.TakeItem(
                name=name,
                marked=bool(store["takes"][name].get("marked", True)),
                active=(name == active),
                summary=_take_summary(store["takes"][name]),
            )
            for name in store["order"]
        )
        tracked = [scene.camera] if scene.camera is not None else []
        queue_jobs = ()
        review_sheet_path = ""
        try:
            from pathlib import Path
            from .studio_command_palette import resolve_project_output_dir
            from .studios.render_queue.state import RenderQueueStore
            q_root = resolve_project_output_dir("Exports/RenderQueue")
            st = RenderQueueStore(q_root, create=False)
            queue_jobs = tuple(
                card_mod.QueueJobItem(
                    job_id=str(j.get("job_id") or ""),
                    label=str(j.get("label") or j.get("job_id") or ""),
                    state=str(j.get("state") or "QUEUED"),
                    frames_done=int(j.get("frames_done", 0)),
                    total_frames=max(1, int(j.get("total_frames", 1))),
                    eta_s=float(j["eta_s"]) if j.get("eta_s") is not None else -1.0,
                )
                for j in st.summarize_jobs()
            )
            sheet_p = Path(q_root) / "director_review_sheet.html"
            if sheet_p.is_file():
                review_sheet_path = str(sheet_p)
        except Exception:
            queue_jobs = ()
        review_html = self._valid_review_html(store)
        import os
        ang_src = str(scene.get("angelo_source_path", "") or "").strip()
        vfx_passes = 0
        vfx_shot = "SH010"
        try:
            from .studios.vfx_shot.ops import SHOT_META_PROP, _collect_enabled_pass_flags, _read_scene_json
            vfx_passes = len(_collect_enabled_pass_flags(scene.view_layers[0])) if scene.view_layers else 0
            sm = _read_scene_json(scene, SHOT_META_PROP, {}) or {}
            vfx_shot = str(sm.get("shot") or "SH010")
        except Exception:
            pass
        return card_mod.Snapshot(
            active_take=active,
            takes=items,
            camera_name=scene.camera.name if scene.camera is not None else "",
            render_engine=str(scene.render.engine),
            keep_clear=card_keep_clear.view_screen(tracked) if tracked else card_keep_clear.NOTHING,
            queue_jobs=queue_jobs,
            review_sheet_path=review_sheet_path,
            last_review_html=review_html,
            angelo_source_name=os.path.basename(ang_src) if ang_src else "",
            vfx_view_layers=len(scene.view_layers),
            vfx_pass_count=vfx_passes,
            vfx_shot_label=vfx_shot,
        )

    @staticmethod
    def _valid_review_html(store):
        last = store.get("last_review") if isinstance(store, dict) else None
        if not isinstance(last, dict) or not last.get("html") or not last.get("output_dir"):
            return ""
        try:
            blend_fp = getattr(bpy.data, "filepath", "")
            confined_dir = confine_batch_output_dir(
                last["output_dir"], blend_filepath=blend_fp, default_root=eng.default_batch_output_root(),
            )
            resolved = rev._is_confined_regular_file(last["html"], confined_dir)
            if resolved is not None and resolved.suffix.lower() == ".html":
                return str(resolved)
        except (OSError, ValueError):
            pass
        return ""

    def _guard_local(self, host=None):
        scene = self._scene(host)
        if scene is None:
            return None, iface_(card_scene.SCENE_GONE)
        if getattr(scene, "library", None) is not None:
            return None, iface_(_MSG_LINKED)
        return scene, ""

    def apply(self, action, value, options, host=None):
        opts = options or {}
        eng_choice = opts.get("engine_choice", "KEEP")
        color_preset = opts.get("color_preset", "KEEP")
        custom_name = str(opts.get("take_name") or "").strip()
        if action == "capture_take":
            ok, msg = self.capture_take(
                engine_choice=eng_choice, color_preset=color_preset, take_name=custom_name, host=host,
            )
        elif action == "update_active_take":
            ok, msg = self.update_active_take(engine_choice=eng_choice, color_preset=color_preset, host=host)
        elif action == "rename_take":
            ok, msg = self.rename_active_take(custom_name, host=host)
        elif action == "add_clay_take":
            ok, msg = self.add_clay_take(
                engine_choice=eng_choice, color_preset=color_preset, take_name=custom_name, host=host,
            )
        elif action == "add_rule_take":
            rule_preset = value or opts.get("rule_preset", "NONE")
            ok, msg = self.add_rule_take(
                rule_preset, engine_choice=eng_choice, color_preset=color_preset, take_name=custom_name, host=host,
            )
        elif action == "restore_base":
            ok, msg = self.restore_base(host=host)
        elif action == "batch_render":
            ok, msg = self.batch_render(host=host)
        elif action == "open_review":
            ok, msg = self.open_review(host=host)
        elif action == "activate_take":
            ok, msg = self.activate_take(value, host=host)
        elif action == "toggle_mark":
            ok, msg = self.toggle_mark(value, host=host)
        elif action == "delete_take":
            ok, msg = self.delete_take(value, host=host)
        elif action in ("queue_enqueue", "queue_enqueue_takes", "queue_start", "queue_pause", "queue_resume", "queue_cancel", "queue_review_sheet", "queue_clear"):
            scene, err = self._guard_local(host)
            if err:
                return False, "error", err, ""
            from types import SimpleNamespace
            from .studios.render_queue.ops import apply_render_queue_ops
            op_map = {
                "queue_enqueue": "ENQUEUE", "queue_enqueue_takes": "ENQUEUE", "queue_start": "START",
                "queue_pause": "PAUSE", "queue_resume": "RESUME", "queue_cancel": "CANCEL",
                "queue_review_sheet": "REVIEW_SHEET", "queue_clear": "CLEAR_DONE",
            }
            req_params = {
                "operation": op_map[action],
                "keep_viewport_smooth": bool(opts.get("keep_viewport_smooth", True)),
            }
            if action == "queue_enqueue_takes":
                plan = plan_batch_render(eng.load_store(scene))
                if not plan:
                    return False, "error", iface_(_MSG_BATCH_NONE), ""
                req_params["jobs"] = [
                    {
                        "label": t["name"],
                        "take_name": t["name"],
                        "frame_start": int(t.get("frame_start") if t.get("frame_start") is not None else scene.frame_current),
                        "frame_end": int(t.get("frame_end") if t.get("frame_end") is not None else scene.frame_current),
                    }
                    for t in plan
                ]
            live_ctx = SimpleNamespace(scene=scene, is_live_card=True)
            rec = apply_render_queue_ops(live_ctx, {"kind": "render_queue_ops", "target": None, "parameters": req_params})
            ok = bool(rec.get("ok"))
            m = rec.get("measured") or {}
            if not ok:
                msg = str(rec.get("message") or rec.get("error") or action)
            elif action in ("queue_enqueue", "queue_enqueue_takes"):
                msg = iface_(_MSG_RQ_ENQUEUED, count=len(m.get("enqueued") or ()))
            elif action == "queue_start":
                msg = iface_(_MSG_RQ_STARTED)
            elif action == "queue_pause":
                msg = iface_(_MSG_RQ_PAUSED)
            elif action == "queue_resume":
                msg = iface_(_MSG_RQ_RESUMED)
            elif action == "queue_cancel":
                msg = iface_(_MSG_RQ_CANCELLED)
            elif action == "queue_review_sheet":
                msg = iface_(_MSG_RQ_SHEET)
            else:
                msg = iface_(_MSG_RQ_CLEARED)
        elif action in ("sb_inspect", "sb_add_shot", "sb_bind_cams", "sb_build_vse"):
            scene, err = self._guard_local(host)
            if err:
                return False, "error", err, ""
            from types import SimpleNamespace
            from .studios.storyboard_previs.ops import apply_storyboard_previs_ops

            op_map = {
                "sb_inspect": {"operation": "INSPECT"},
                "sb_add_shot": {"operation": "SHOT", "shot_action": "ADD", "duration_frames": 48},
                "sb_bind_cams": {"operation": "BIND_CAMERAS"},
                "sb_build_vse": {"operation": "ASSEMBLE_TIMELINE"},
            }
            live_ctx = SimpleNamespace(scene=scene, is_live_card=True)
            rec = apply_storyboard_previs_ops(live_ctx, {"kind": "storyboard_previs_ops", "target": None, "parameters": op_map[action]})
            ok = bool(rec.get("ok"))
            if ok and rec.get("scene_changed"):
                bpy.ops.ed.undo_push(message=f"Storyboard {op_map[action]['operation']}")  # i18n: Blender undo step label
            m = rec.get("measured") or {}
            warns = rec.get("warnings") or []
            warn_body = str(warns[0].get("message") or warns[0].get("code") or "") if (warns and isinstance(warns[0], dict)) else (str(warns[0]) if warns else "")
            if not ok:
                return False, "error", str(rec.get("message") or rec.get("error") or action), ""
            if action == "sb_inspect":
                msg = iface_("Storyboard: {n} shots · {tc}", n=int(m.get("shot_count", 0)), tc=str(m.get("end_tc") or "00:00:00:00"))
            elif action == "sb_add_shot":
                msg = iface_("Added shot '{sid}' ({n} total · {tc}).", sid=str(m.get("shot_id") or ""), n=int(m.get("shot_count", 0)), tc=str(m.get("end_tc") or ""))
            elif action == "sb_bind_cams":
                msg = iface_("Bound {n} camera markers on timeline.", n=int(m.get("bound_shots", 0)))
            else:
                msg = iface_("Assembled VSE cut ({n} strips).", n=int(m.get("strips_built", 0)))
            return True, ("warn" if warn_body else "success"), msg, warn_body
        elif action in ("vram_stabilize", "vram_profile", "vram_lights", "vram_fit", "vram_dedupe", "vram_dedupe_imgs", "vram_tx_cache", "vram_restore", "vram_relink"):
            scene, err = self._guard_local(host)
            if err:
                return False, "error", err, ""
            from types import SimpleNamespace
            from .studios.vram_relink.ops import apply_vram_relink_ops

            op_map = {
                "vram_stabilize": {"operation": "STABILIZE_SCENE", "gl_texture_limit": "2048", "max_subsurf_level": 1, "max_texture_px": 2048, "dry_run": False},
                "vram_profile": {"operation": "INSPECT"},
                "vram_lights": {"operation": "LIGHT_AUDIT"},
                "vram_fit": {"operation": "FIT_BUDGET", "dry_run": False},
                "vram_dedupe": {"operation": "DEDUPE_MESHES", "dry_run": False},
                "vram_dedupe_imgs": {"operation": "DEDUPE_IMAGES", "dry_run": False},
                "vram_tx_cache": {"operation": "CONFIGURE_TEXTURE_CACHE", "enable_tx_cache": True, "gl_texture_limit": "2048", "dry_run": False},
                "vram_relink": {"operation": "AUDIT_DEPS"},
                "vram_restore": {"operation": "RESTORE", "dry_run": False},
            }
            live_ctx = SimpleNamespace(scene=scene, is_live_card=True)
            rec = apply_vram_relink_ops(live_ctx, {"kind": "vram_relink_ops", "target": None, "parameters": op_map[action]})
            ok = bool(rec.get("ok"))
            if ok and rec.get("scene_changed"):
                bpy.ops.ed.undo_push(message=f"Scene Doctor {op_map[action]['operation']}")  # i18n: Blender undo step label
            m = rec.get("measured") or {}
            warns = rec.get("warnings") or []
            warn_body = str(warns[0].get("msg") or warns[0].get("message") or warns[0].get("code") or "") if (warns and isinstance(warns[0], dict)) else (str(warns[0]) if warns else "")
            if not ok:
                return False, "error", str(rec.get("message") or rec.get("error") or action), ""
            if action == "vram_stabilize":
                msg = iface_(
                    "Stabilized scene: {b:.1f} -> {a:.1f} MB · {msh} meshes & {img} imgs deduped · {sh} shadows triaged.",
                    b=float(m.get("total_before_mb", 0.0)), a=float(m.get("total_after_mb", 0.0)),
                    msh=int(m.get("meshes_deduped", 0)), img=int(m.get("images_deduped", 0)), sh=int(m.get("shadows_disabled", 0)),
                )
            elif action == "vram_profile":
                hm = m.get("host_memory") or {}
                msg = iface_(
                    "Est. VRAM: {mb:.1f} MB ({imgs} top imgs, {meshes} top meshes) · Host RAM: {pr}",
                    mb=float(m.get("total_mb", 0.0)), imgs=len(m.get("top_images") or ()),
                    meshes=len(m.get("top_meshes") or ()), pr=str(hm.get("pressure") or "OK"),
                )
            elif action == "vram_lights":
                msg = iface_(
                    "Lights: {tot} ({sh} shadow-casting) · EEVEE tilemaps {pct:.1f}% ({tm}/{lim})",
                    tot=int(m.get("total_lights", 0)), sh=int(m.get("shadow_casting_lights", 0)),
                    pct=float(m.get("eevee_shadow_tilemap_pct", 0.0)),
                    tm=int(m.get("eevee_shadow_tilemaps", 0)), lim=int(m.get("eevee_shadow_tilemap_limit", 4096)),
                )
            elif action == "vram_fit":
                acts = m.get("plan") or ()
                msg = iface_("Fit VRAM budget: {n} actions, est. {mb:.1f} MB.", n=len(acts), mb=float(m.get("total_after_mb", m.get("total_before_mb", 0.0))))
            elif action == "vram_dedupe":
                msg = iface_("Deduped {n} duplicate mesh datablocks.", n=int(m.get("deduped_count", 0)))
            elif action == "vram_dedupe_imgs":
                msg = iface_("Deduped {n} duplicate image datablocks.", n=int(m.get("deduped_count", 0)))
            elif action == "vram_tx_cache":
                msg = iface_("Configured texture cache & safe undo limit ({n} settings).", n=len(m.get("plan") or ()))
            elif action == "vram_relink":
                msg = iface_("Dependency audit: {miss} missing of {tot} files.", miss=int(m.get("missing_count", 0)), tot=int(m.get("total", 0)))
            else:
                rst = m.get("restored", 0)
                rst_n = len(rst) if isinstance(rst, (list, tuple)) else int(rst or 0)
                msg = iface_("Restored {n} original assets & settings.", n=rst_n)
            return True, ("warn" if warn_body else "success"), msg, warn_body
        elif action in ("compact_analyze", "compact_save_angelo", "compact_save_blend", "compact_open_angelo", "compact_save_back"):
            scene = self._scene(host)
            if scene is None:
                return False, "error", iface_(card_scene.SCENE_GONE), ""
            if action == "compact_analyze":
                from types import SimpleNamespace
                from .studios.blend_compact.ops import apply_blend_compact_ops

                live_ctx = SimpleNamespace(scene=scene, is_live_card=True)
                rec = apply_blend_compact_ops(
                    live_ctx, {"kind": "blend_compact_ops", "target": None, "parameters": {"operation": "ANALYZE"}}
                )
                if not rec.get("ok"):
                    return False, "error", str(rec.get("message") or rec.get("error") or action), ""
                m = rec.get("measured") or {}
                owners = m.get("by_owner_bytes") or {}
                raw_tot = max(1, int(m.get("raw_bytes") or sum(owners.values()) or 1))
                owner_labels = {
                    "IM": iface_("Textures"),
                    "ME": iface_("Meshes"),
                    "KE": iface_("Shape Keys"),
                    "AC": iface_("Animation"),
                    "OB": iface_("Objects"),
                    "MA": iface_("Materials"),
                }
                rows = []
                for k, v in list(owners.items())[:4]:
                    if v > 0:
                        pct = 100.0 * v / raw_tot
                        rows.append(f"{owner_labels.get(k, k)}: {v / 1e6:.2f} MB ({pct:.0f}%)")
                top_assets = m.get("top_assets") or ()
                if top_assets:
                    a0 = top_assets[0]
                    rows.append(
                        iface_(
                            "Largest: {name} ({mb:.2f} MB)",
                            name=str(a0.get("name") or ""),
                            mb=float(a0.get("mb", 0.0)),
                        )
                    )
                est = m.get("estimated_presets_mb") or {}
                if est:
                    rows.append(
                        iface_(
                            "Est. .angelo {ang:.1f} MB · Smart .blend {bld:.1f} MB",
                            ang=float(est.get("angelo_bit_exact", 0.0)),
                            bld=float(est.get("blend_perceptual", 0.0)),
                        )
                    )
                if self.card is not None:
                    self.card.compact_rows = tuple(rows)
                top = ", ".join(
                    f"{owner_labels.get(k, k)} {v / 1e6:.1f} MB" for k, v in list(owners.items())[:3] if v > 0
                )
                recs = m.get("recommendations") or ()
                msg = iface_(
                    "Scene est. raw: {raw:.2f} MB (disk {disk:.2f} MB) · {top}",
                    raw=float(m.get("raw_mb", 0.0)),
                    disk=float(m.get("disk_mb", 0.0)),
                    top=top or iface_("empty"),
                )
                return True, "info", msg, str(recs[0] if recs else "")
            if action == "compact_save_back":
                res = bpy.ops.angelo.save_back_to_angelo("EXEC_DEFAULT")
                if "FINISHED" in res:
                    return True, "success", iface_("Saved changes back to source .angelo (SHA-256 verified)."), ""
                return False, "error", iface_("Could not save back to .angelo — check Info banner for details."), ""
            if action == "compact_save_angelo":
                bpy.ops.angelo.save_compact_blend("INVOKE_DEFAULT", output_format="ANGELO")
                return True, "info", "", ""
            if action == "compact_save_blend":
                bpy.ops.angelo.save_compact_blend("INVOKE_DEFAULT", output_format="BLEND")
                return True, "info", "", ""
            bpy.ops.angelo.open_angelo_scene("INVOKE_DEFAULT")
            return True, "info", "", ""
        elif action in (
            "vfx_apply_aovs", "vfx_validate_aovs", "vfx_export_comp",
            "vfx_add_layer", "vfx_ingest_timeline", "vfx_export_dailies",
            "vfx_export_html", "vfx_vram_preflight",
        ):
            scene, err = self._guard_local(host)
            if err:
                return False, "error", err, ""
            from types import SimpleNamespace
            from .refusal_codes import RefusalError
            from .studios.vfx_shot.ops import apply_vfx_shot_ops

            _w, _s, vl = card_scene.scene_and_layer(self.card, self.scope, host)
            live_ctx = SimpleNamespace(scene=scene, view_layer=vl or scene.view_layers[0], is_live_card=True)
            layer_nm = custom_name if (custom_name and "/" not in custom_name and "\\" not in custom_name) else "HERO_CG"
            op_map = {
                "vfx_apply_aovs": ("APPLY_AOV_PRESET", {"aov_preset": opts.get("vfx_aov_preset", "VFX_COMP_STANDARD")}, iface_("Applied VFX Multi-Layer EXR AOV preset.")),
                "vfx_validate_aovs": ("VALIDATE_AOVS", {}, iface_("Validated AOV passes & beauty readiness.")),
                "vfx_export_comp": ("EXPORT_COMP_SCRIPT", {"comp_target": opts.get("vfx_comp_target", "NUKE")}, iface_("Exported VFX AOV comp rebuild script.")),
                "vfx_add_layer": ("MANAGE_LAYERS", {"layer_name": layer_nm, "layer_action": "CREATE_OR_UPDATE"}, iface_("Created/updated VFX View Layer.")),
                "vfx_ingest_timeline": ("INGEST_TIMELINE", {"timeline_path": custom_name}, iface_("Ingested OTIO / EDL shot timing.")),
                "vfx_export_dailies": ("EXPORT_DAILIES", {"dailies_format": "PNG_SLATE"}, iface_("Exported VFX Slate, Burn-In & Publish Manifest.")),
                "vfx_export_html": ("EXPORT_DAILIES", {"dailies_format": "REVIEW_HTML"}, iface_("Exported self-contained VFX HTML Review Sheet.")),
                "vfx_vram_preflight": ("PREFLIGHT_VFX_QUEUE", {}, iface_("Completed VFX VRAM & queue chunk preflight.")),
            }
            vfx_op, extra, ok_msg = op_map[action]
            try:
                rec = apply_vfx_shot_ops(live_ctx, {"kind": "vfx_shot_ops", "target": None, "parameters": {"operation": vfx_op, **extra}})
            except (RefusalError, ValueError, OSError, PermissionError) as exc:
                return False, "error", str(exc), ""
            ok = bool(rec.get("ok"))
            msg = ok_msg if ok else str(rec.get("message") or rec.get("error") or action)
            if ok and rec.get("scene_changed"):
                bpy.ops.ed.undo_push(message=f"VFX {vfx_op}")  # i18n: Blender undo step label
            m = rec.get("measured") or {}
            warns = rec.get("warnings") or []
            detail = ""
            if ok:
                if vfx_op == "EXPORT_COMP_SCRIPT":
                    detail = str(m.get("script_path") or m.get("compositor_group") or "")
                elif vfx_op == "PREFLIGHT_VFX_QUEUE":
                    detail = iface_(
                        "Peak {peak} GB / {budget} GB · Chunks: {chunks}",
                        peak=m.get("estimated_peak_vram_gb", 0),
                        budget=m.get("vram_budget_gb", 16),
                        chunks=m.get("recommended_chunks", 1),
                    )
                elif vfx_op == "VALIDATE_AOVS":
                    mem = m.get("memory") or {}
                    detail = f"Channels: {mem.get('total_channels', 0)} · DWAA ~{mem.get('estimated_dwaa_exr_mb', 0)} MB/f"
                elif vfx_op == "EXPORT_DAILIES":
                    detail = str(m.get("review_html") or (m.get("slate_png") or {}).get("path") or "")
                elif vfx_op == "MANAGE_LAYERS":
                    detail = str(m.get("layer") or "")
                elif warns:
                    detail = str(warns[0])
            kind = "error" if not ok else ("warn" if (warns or any(not c.get("passed", True) for c in (rec.get("checks") or ()))) else "success")
            return ok, kind, msg, detail
        else:
            return False, "error", str(action), ""
        return ok, ("success" if ok else "error"), msg, ""

    def capture_take(self, engine_choice="KEEP", color_preset="KEEP", take_name="", host=None):
        scene, err = self._guard_local(host)
        if err:
            return False, err
        name = take_name.strip() or _next_take_name(scene, "Take")
        try:
            res = eng.capture_current_as_take(scene, name, marked=True)
        except ValueError as exc:
            return False, str(exc)
        overrides = {}
        if engine_choice and engine_choice != "KEEP":
            overrides["render_engine"] = engine_choice
        if color_preset and color_preset != "KEEP":
            overrides["color_preset"] = color_preset
        if overrides:
            eng.create_or_update_take(scene, res["take"]["name"], overrides=overrides)
        bpy.ops.ed.undo_push(message=f"Capture Take {res['take']['name']}")  # i18n: Blender undo step label
        return True, iface_(_MSG_CAPTURED).format(name=res["take"]["name"])

    def rename_active_take(self, new_name, host=None):
        scene, err = self._guard_local(host)
        if err:
            return False, err
        store = eng.load_store(scene)
        active = store.get("active_take") or ""
        if not active or active not in store["takes"]:
            return False, iface_(_MSG_NO_ACTIVE)
        if not str(new_name or "").strip():
            return False, iface_(_MSG_RENAME_EMPTY)
        try:
            res = eng.rename_take(scene, active, new_name)
        except (KeyError, ValueError) as exc:
            return False, str(exc.args[0] if exc.args else exc)
        bpy.ops.ed.undo_push(message=f"Rename Take {active}")  # i18n: Blender undo step label
        return True, iface_(_MSG_RENAMED).format(old=active, name=res["name"])

    def update_active_take(self, engine_choice="KEEP", color_preset="KEEP", host=None):
        scene, err = self._guard_local(host)
        if err:
            return False, err
        store = eng.load_store(scene)
        active = store.get("active_take") or ""
        if not active or active not in store["takes"]:
            return False, iface_(_MSG_NO_ACTIVE)
        marked = bool(store["takes"][active].get("marked", True))
        eng.capture_current_as_take(scene, active, marked=marked)
        overrides = {}
        if engine_choice and engine_choice != "KEEP":
            overrides["render_engine"] = engine_choice
        if color_preset and color_preset != "KEEP":
            overrides["color_preset"] = color_preset
        if overrides:
            eng.create_or_update_take(scene, active, overrides=overrides, activate=True)
        bpy.ops.ed.undo_push(message=f"Update Take {active}")  # i18n: Blender undo step label
        return True, iface_(_MSG_UPDATED).format(name=active)

    def add_clay_take(self, engine_choice="KEEP", color_preset="KEEP", take_name="", host=None):
        scene, err = self._guard_local(host)
        if err:
            return False, err
        name = take_name.strip() or _next_take_name(scene, "Clay")
        overrides = {"override_material": CLAY_MATERIAL_TOKEN}
        if engine_choice and engine_choice != "KEEP":
            overrides["render_engine"] = engine_choice
        if color_preset and color_preset != "KEEP":
            overrides["color_preset"] = color_preset
        try:
            res = eng.create_or_update_take(scene, name, overrides=overrides, marked=True, activate=True)
        except ValueError as exc:
            return False, str(exc)
        final_name = res.get("active_take") or name
        bpy.ops.ed.undo_push(message=f"Add Clay Take {final_name}")  # i18n: Blender undo step label
        return True, iface_(_MSG_CLAY).format(name=final_name)

    def add_rule_take(self, rule_preset, engine_choice="KEEP", color_preset="KEEP", take_name="", host=None):
        scene, err = self._guard_local(host)
        if err:
            return False, err
        rules = RULE_PRESET_SPECS.get(str(rule_preset or "").upper())
        if not rules:
            return False, iface_(_MSG_RULE_NONE)
        name = take_name.strip() or _next_take_name(scene, "Rule")
        overrides = {"override_rules": [dict(r) for r in rules]}
        if engine_choice and engine_choice != "KEEP":
            overrides["render_engine"] = engine_choice
        if color_preset and color_preset != "KEEP":
            overrides["color_preset"] = color_preset
        try:
            res = eng.create_or_update_take(scene, name, overrides=overrides, marked=True, activate=True)
        except ValueError as exc:
            return False, str(exc)
        final_name = res.get("active_take") or name
        bpy.ops.ed.undo_push(message=f"Add Rule Take {final_name}")  # i18n: Blender undo step label
        return True, iface_(_MSG_RULE).format(name=final_name)

    def activate_take(self, name, host=None):
        scene, err = self._guard_local(host)
        if err:
            return False, err
        try:
            eng.apply_take(scene, name)
        except KeyError as exc:
            return False, str(exc)
        bpy.ops.ed.undo_push(message=f"Activate Take {name}")  # i18n: Blender undo step label
        return True, iface_(_MSG_ACTIVATED).format(name=name)

    def restore_base(self, host=None):
        scene, err = self._guard_local(host)
        if err:
            return False, err
        eng.restore_base_state(scene)
        bpy.ops.ed.undo_push(message="Restore Base Take")  # i18n: Blender undo step label
        return True, iface_(_MSG_RESTORED)

    def toggle_mark(self, name, host=None):
        scene, err = self._guard_local(host)
        if err:
            return False, err
        store = eng.load_store(scene)
        if name not in store["takes"]:
            return False, str(name)
        cur = bool(store["takes"][name].get("marked", True))
        eng.set_take_marked(scene, name, not cur)
        bpy.ops.ed.undo_push(message=f"Mark Take {name}")  # i18n: Blender undo step label
        return True, iface_(_MSG_MARKED).format(name=name)

    def delete_take(self, name, host=None):
        scene, err = self._guard_local(host)
        if err:
            return False, err
        try:
            eng.delete_take(scene, name)
        except KeyError as exc:
            return False, str(exc)
        bpy.ops.ed.undo_push(message=f"Delete Take {name}")  # i18n: Blender undo step label
        return True, iface_(_MSG_DELETED).format(name=name)

    def batch_render(self, host=None):
        scene, err = self._guard_local(host)
        if err:
            return False, err
        plan = plan_batch_render(eng.load_store(scene))
        if not plan:
            return False, iface_(_MSG_BATCH_NONE)
        try:
            res = eng.batch_render_marked(scene, animation=False, dry_run=False, write_review=True)
        except (ValueError, OSError) as exc:
            return False, str(exc)
        return True, plural_(
            len(res["rendered"]),
            "Batch rendered {count} marked take to {folder}.",
            "Batch rendered {count} marked takes to {folder}.",
            folder=res.get("output_dir", ""),
        )

    def open_review(self, host=None):
        scene = self._scene(host)
        if scene is None:
            return False, iface_(card_scene.SCENE_GONE)
        review_html = self._valid_review_html(eng.load_store(scene))
        if not review_html:
            return False, iface_(_MSG_REVIEW_MISSING)
        try:
            status = bpy.ops.wm.url_open(url=Path(review_html).as_uri())
        except RuntimeError:
            return False, iface_(_MSG_REVIEW_OPEN_FAILED)
        if "FINISHED" not in status:
            return False, iface_(_MSG_REVIEW_OPEN_FAILED)
        return True, iface_(_MSG_REVIEW_OPENED)


class ANGELO_OT_take_manage(bpy.types.Operator):
    """Create, activate, mark, delete, or restore a non-destructive scene take"""

    bl_idname = "angelo.take_manage"
    bl_label = "Manage Scene Take"
    bl_description = "Create, activate, mark, delete, or restore a non-destructive scene take"
    bl_options = {"REGISTER", "UNDO"}

    action: bpy.props.EnumProperty(
        name="Action",
        items=[(a, a.replace("_", " ").title(), "") for a in TAKE_ACTIONS],
        default="CAPTURE_CURRENT",
    )
    take_name: bpy.props.StringProperty(name="Take Name", default="")
    render_engine: bpy.props.EnumProperty(
        name="Render Engine",
        items=[(e, e.replace("_", " ").title(), "") for e in RENDER_ENGINES],
        default="KEEP",
    )
    color_preset: bpy.props.EnumProperty(
        name="Color Preset",
        items=[(c, c.replace("_", " ").title(), "") for c in COLOR_PRESETS],
        default="KEEP",
    )
    override_material: bpy.props.StringProperty(name="Override Material", default="")
    marked: bpy.props.BoolProperty(name="Marked for Batch Render", default=True)
    activate: bpy.props.BoolProperty(name="Activate Immediately", default=False)

    def execute(self, context):
        scene = context.scene
        if getattr(scene, "library", None) is not None:
            self.report({"ERROR"}, rpt_(_MSG_LINKED))
            return {"CANCELLED"}
        name = self.take_name.strip() or _next_take_name(scene, "Take")
        try:
            if self.action == "RESTORE_BASE":
                eng.restore_base_state(scene)
                self.report({"INFO"}, rpt_(_MSG_RESTORED))
            elif self.action == "CAPTURE_CURRENT":
                eng.capture_current_as_take(scene, name, marked=self.marked)
                if self.activate:
                    eng.apply_take(scene, name)
                self.report({"INFO"}, rpt_(_MSG_CAPTURED).format(name=name))
            elif self.action in ("CREATE", "UPDATE"):
                ov = {}
                if self.render_engine != "KEEP":
                    ov["render_engine"] = self.render_engine
                if self.color_preset != "KEEP":
                    ov["color_preset"] = self.color_preset
                if self.override_material.strip():
                    ov["override_material"] = self.override_material.strip()
                eng.create_or_update_take(scene, name, overrides=ov, marked=self.marked, activate=self.activate)
                self.report({"INFO"}, rpt_(_MSG_CAPTURED).format(name=name))
            elif self.action == "ACTIVATE":
                eng.apply_take(scene, name)
                self.report({"INFO"}, rpt_(_MSG_ACTIVATED).format(name=name))
            elif self.action == "DELETE":
                eng.delete_take(scene, name)
                self.report({"INFO"}, rpt_(_MSG_DELETED).format(name=name))
            elif self.action == "MARK":
                eng.set_take_marked(scene, name, self.marked)
                self.report({"INFO"}, rpt_(_MSG_MARKED).format(name=name))
        except (KeyError, ValueError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class ANGELO_OT_take_batch_render(bpy.types.Operator):
    """Batch render all marked scene takes sequentially and restore the active take"""

    bl_idname = "angelo.take_batch_render"
    bl_label = "Batch Render Marked Takes"
    bl_description = "Batch render all marked scene takes sequentially into a confined folder and restore the active take"
    bl_options = {"REGISTER"}

    output_dir: bpy.props.StringProperty(name="Output Folder", default="", subtype="DIR_PATH")
    animation: bpy.props.BoolProperty(name="Render Animation", default=False)
    dry_run: bpy.props.BoolProperty(name="Dry Run Plan Only", default=False)
    write_review: bpy.props.BoolProperty(name="Build Review Sheet", default=True)

    def execute(self, context):
        scene = context.scene
        try:
            res = eng.batch_render_marked(
                scene,
                output_dir=self.output_dir.strip(),
                animation=self.animation,
                dry_run=self.dry_run,
                write_review=bool(getattr(self, "write_review", True)),
            )
        except (ValueError, OSError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        count = len(res["plan"]) if self.dry_run else len(res["rendered"])
        if res.get("cancelled"):
            self.report({"WARNING"}, rpt_("Batch render stopped before finishing '{take}' ({count} rendered)",
                                          take=res.get("cancelled_take") or "", count=count))
            return {"CANCELLED"}
        if count == 0:
            self.report({"WARNING"}, rpt_(_MSG_BATCH_NONE))
            return {"CANCELLED"}
        self.report({"INFO"}, plural_(
            count,
            "Batch rendered {count} marked take to {folder}.",
            "Batch rendered {count} marked takes to {folder}.",
            folder=res.get("output_dir", ""),
        ))
        return {"FINISHED"}


class ANGELO_OT_takes_card(bpy.types.Operator):
    """Open the Angelo Takes & Render Queue card"""

    bl_idname = "angelo.takes_card"
    bl_label = "Takes & Render Queue"
    bl_description = "Open the Takes & Background Render Queue corner card"
    bl_options = {"REGISTER"}

    target_tab: bpy.props.StringProperty(default="", options={"SKIP_SAVE"})

    def execute(self, context):
        if card_host.is_active(card_mod.KIND):
            active = card_host.active_card()
            if active is not None and self.target_tab:
                active.select_target_tab(self.target_tab)
                card_host.refresh(card_mod.KIND)
            return {"FINISHED"}
        try:
            scope = card_scene.resolve(context)
        except card_scene.Refused as why:
            self.report({"ERROR"}, str(why))
            return {"CANCELLED"}
        source = _TakesSource(scope)
        card = card_mod.TakesCard(source)
        from . import workspace_focus
        wanted_tab = self.target_tab or workspace_focus.preferred_tab_for("takes")
        if wanted_tab:
            card.select_target_tab(wanted_tab)
        source.card = card
        card_host.request(card, scope=scope)
        card_host.pump(lambda: True)
        return {"FINISHED"}


CLASSES = (ANGELO_OT_take_manage, ANGELO_OT_take_batch_render, ANGELO_OT_takes_card)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    chat_destinations.register(chat_destinations.Feature(
        "takes", TITLE, WHY, glyph=GLYPH, order=60,
        operator="angelo.takes_card", owner="takes_ui", opens="card",
        keywords=("takes", "overrides", "render layers", "variations", "clay", "batch render", "vram", "doctor", "stabilize", "heavy scene", "lights", "oom"),  # i18n: search keywords
    ))


def unregister():
    chat_destinations.unregister("takes")
    if card_host.is_active(card_mod.KIND):
        card_host.close("done")
    card_host.withdraw(card_mod.KIND)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
