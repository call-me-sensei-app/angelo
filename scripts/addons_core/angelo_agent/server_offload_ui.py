# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""1-Click Desktop Offload to ``angelo-server`` (Bake, Fluid, Cloth, Batch Export) (v3.1.0).

Packages the scene safely on the main thread, streams it to the configured studio GPU box or
cloud burst ``angelo-server`` on a background thread so the artist keeps modeling smoothly,
and downloads + imports results on completion.
"""

import json
from pathlib import Path
import threading
import time
import uuid

import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty
from bpy.types import Operator

from . import (
    grant_guard,
    private_roots,
    server_offload_client as client,
    server_offload_panel,
    server_offload_prefs as prefs,
    studio_command_palette as pal,
)
from .ui_text import iface_, n_, plural_, rpt_

_JOB_KIND_ITEMS = (
    ("BAKE", n_("Bake Maps"), n_("Offload Cycles texture-set baking to the compute server")),
    ("FLUID_SMOKE", n_("Fluid Smoke/Fire"), n_("Offload 3D smoke and fire simulation to the compute server")),
    ("FLUID_LIQUID", n_("Fluid Liquid"), n_("Offload liquid simulation and meshing to the compute server")),
    ("CLOTH", n_("Cloth Simulation"), n_("Offload cloth draping and simulation to the compute server")),
    ("BATCH_EXPORT", n_("Batch Export"), n_("Offload multi-asset batch pipeline to the compute server")),
)
_MAX_RETAINED_JOBS = 32

_LOCK = threading.RLock()
_ACTIVE_JOBS = {}  # local_id -> {"job_kind", "cancel_event", "status", "started", "result", "error"}
_SESSIONS_CACHE = []  # Non-blocking cached list of remote sessions from /v1/sessions.


def _tag_ui_redraw():
    try:
        from . import preferences_ui
        preferences_ui.redraw()
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import live_windows
        for _win, area in live_windows.window_areas(getattr(bpy.context, "window_manager", None)):
            if area.type in {"VIEW_3D", "PREFERENCES"}:
                area.tag_redraw()
    except Exception:  # noqa: BLE001
        pass


def _refresh_sessions_async(cfg):
    url = str(cfg.get("url") or "").strip()
    if not url:
        return
    token = prefs.load_token()
    allow_http = bool(cfg.get("allow_insecure_http", False))

    def _run():
        try:
            snap = client.list_sessions(url, token, timeout=5.0, allow_insecure_http=allow_http)
            items = snap.get("sessions") if isinstance(snap, dict) else []
            with _LOCK:
                _SESSIONS_CACHE[:] = list(items) if isinstance(items, list) else []
        except Exception:  # noqa: BLE001
            pass
        timers = getattr(bpy.app, "timers", None)
        if timers is not None and not getattr(bpy.app, "background", False):
            timers.register(lambda: (_tag_ui_redraw(), None)[1], first_interval=0.0)

    threading.Thread(target=_run, daemon=True, name="AngeloComputeSessionsRefresh").start()


def cached_remote_sessions():
    with _LOCK:
        return list(_SESSIONS_CACHE)


def active_offload_jobs():
    with _LOCK:
        return {k: {kk: vv for kk, vv in v.items() if kk != "cancel_event"} for k, v in _ACTIVE_JOBS.items()}


def cancel_all_offloads():
    with _LOCK:
        for rec in _ACTIVE_JOBS.values():
            ev = rec.get("cancel_event")
            if ev is not None:
                ev.set()
        return len(_ACTIVE_JOBS)


def _map_job_kind(job_kind, params, bpy_mod=None):
    kind = str(job_kind or "BAKE").upper()
    p = dict(params or {})
    if kind == "BAKE":
        return "bake_maps", p
    if kind == "FLUID_SMOKE":
        return "fluid_sim", {"sim_kind": "SMOKE_FIRE", "parameters": p, "export_vdb": bool(p.get("export_vdb", True)), "export_format": "BLEND"}
    if kind == "FLUID_LIQUID":
        return "fluid_sim", {"sim_kind": "LIQUID", "parameters": p, "export_format": "BLEND"}
    if kind == "CLOTH":
        if bpy_mod is not None and not p.get("target_name"):
            ctx = getattr(bpy_mod, "context", None)
            act = getattr(ctx, "active_object", None)
            if act is not None and getattr(act, "type", "") == "MESH":
                p["target_name"] = act.name
            if not p.get("collider_names") and ctx is not None:
                cols = [
                    o.name for o in (getattr(ctx, "selected_objects", None) or ())
                    if getattr(o, "type", "") == "MESH" and o.name != p.get("target_name")
                ]
                if cols:
                    p["collider_names"] = cols
        p.setdefault("export_format", "BLEND")
        return "cloth_sim", p
    if kind == "BATCH_EXPORT":
        return "scene_program", {"program": {"mode": "APPLY", "operations": [{"kind": "batch_pipeline_flow", "parameters": p}]}}
    raise ValueError(f"Unsupported offload job kind: {kind!r}")


@grant_guard.entry
def configure_compute_server(url, *, token=None, enabled=True, default_offload=False, allow_insecure_http=False):
    cfg = prefs.save_config(
        url=url, enabled=enabled, default_offload=default_offload, allow_insecure_http=allow_insecure_http
    )
    if token is not None and str(token).strip():
        prefs.save_token(str(token).strip())
    return cfg


@grant_guard.entry
def start_desktop_offload(bpy_mod, job_kind, *, params=None, output_dir="", on_complete=None, block=False):
    """Package active scene and launch non-blocking remote compute job on configured ``angelo-server``."""
    if not getattr(bpy_mod.app, "online_access", True):
        raise RuntimeError("Server offload is disabled in --offline-mode")
    cfg = prefs.load_config()
    if not cfg.get("enabled") or not cfg.get("url"):
        raise RuntimeError("No angelo-server configured. Run Configure Compute Server first.")
    allow_http = bool(cfg.get("allow_insecure_http", False))
    server_url = prefs.normalize_server_url(cfg["url"], allow_insecure_http=allow_http)
    token = prefs.load_token()
    timeout_s = float(cfg.get("timeout_s") or prefs.DEFAULT_TIMEOUT_S)
    op, op_payload = _map_job_kind(job_kind, params, bpy_mod=bpy_mod)

    from . import owned_paths
    out_folder = Path(owned_paths.require_writable(
        Path(output_dir or pal.resolve_project_output_dir(f"Exports/ServerOffload/{str(job_kind).lower()}")).expanduser()
    ))
    out_folder.mkdir(parents=True, exist_ok=True)

    tmp_dir = private_roots.TemporaryDirectory("angelo-offload-")
    scene_blend = Path(tmp_dir.name) / "offload_scene.blend"
    client.package_scene_for_offload(bpy_mod, scene_blend)

    local_id = f"offload_{uuid.uuid4().hex[:10]}"
    cancel_ev = threading.Event()
    rec = {
        "local_id": local_id,
        "job_kind": str(job_kind).upper(),
        "op": op,
        "server_url": server_url,
        "output_dir": str(out_folder),
        "status": "uploading",
        "started": time.time(),
        "cancel_event": cancel_ev,
        "result": None,
        "error": "",
    }
    with _LOCK:
        _ACTIVE_JOBS[local_id] = rec
        if len(_ACTIVE_JOBS) > _MAX_RETAINED_JOBS:
            terminal = [k for k, v in _ACTIVE_JOBS.items() if v.get("status") in {"completed", "failed", "cancelled"}]
            for old_k in terminal[: max(0, len(_ACTIVE_JOBS) - _MAX_RETAINED_JOBS)]:
                _ACTIVE_JOBS.pop(old_k, None)

    def _worker():
        try:
            def _prog(snap):
                with _LOCK:
                    rec["status"] = str(snap.get("status") or snap.get("state") or "running")
                    rec["server_job_id"] = str(snap.get("job_id") or snap.get("id") or "")

            res = client.run_offload_to_completion(
                server_url, token, op, op_payload,
                scene_file=scene_blend, dest_dir=out_folder,
                timeout=timeout_s, cancel_event=cancel_ev, on_progress=_prog,
                allow_insecure_http=allow_http,
            )
            with _LOCK:
                rec["status"] = "completed" if res.get("ok") else ("cancelled" if res.get("cancelled") else "failed")
                rec["result"] = res
                rec["error"] = str(res.get("error") or "")
        except Exception as exc:
            with _LOCK:
                rec["status"] = "failed"
                rec["error"] = str(exc)
        finally:
            try:
                tmp_dir.cleanup()
            except Exception:
                pass
            if callable(on_complete):
                def _notify():
                    try:
                        on_complete(dict(rec))
                    except Exception:
                        pass
                    return None
                timers = getattr(bpy_mod.app, "timers", None)
                if timers is not None and not getattr(bpy_mod.app, "background", False):
                    timers.register(_notify, first_interval=0.0)
                else:
                    _notify()

    if block:
        _worker()
        with _LOCK:
            return dict(rec)

    th = threading.Thread(target=_worker, daemon=True, name=f"AngeloOffload-{local_id}")
    th.start()
    return {"ok": True, "local_id": local_id, "status": "uploading", "server_url": server_url, "output_dir": str(out_folder)}


class ANGELO_OT_server_offload_config(Operator):
    """Configure studio GPU or cloud compute server connection for 1-click desktop offload"""
    bl_idname = "angelo.server_offload_config"
    bl_label = "Configure Compute Server"
    bl_description = "Configure studio GPU or cloud compute server connection for one-click desktop offload"
    bl_options = {"REGISTER"}

    server_url: StringProperty(name="Server URL", default="http://127.0.0.1:8420")
    auth_token: StringProperty(name="Bearer Token (Keychain)", default="", subtype="PASSWORD", options={"SKIP_SAVE"})
    enabled: BoolProperty(name="Enable Server Offload", default=True)
    default_offload: BoolProperty(name="Default Heavy Jobs to Server", default=False)
    allow_insecure_http: BoolProperty(
        name="Allow Insecure HTTP (LAN only)", default=False,
        description="Permit plaintext http:// for non-loopback studio LAN servers",
    )
    test_connection: BoolProperty(name="Test Connection", default=True)

    def consent_target(self, _context):
        return {"server_url": str(self.server_url or "")}

    def invoke(self, context, _event):
        cfg = prefs.load_config()
        if cfg.get("url"):
            self.server_url = cfg["url"]
        elif prefs.env_suggested_url():
            self.server_url = prefs.env_suggested_url()
        self.enabled = bool(cfg.get("enabled", True))
        self.default_offload = bool(cfg.get("default_offload", False))
        self.allow_insecure_http = bool(cfg.get("allow_insecure_http", False))
        return context.window_manager.invoke_props_dialog(self, width=460, confirm_text=iface_("Save Server"))

    def execute(self, _context):
        try:
            cfg = configure_compute_server(
                self.server_url,
                token=self.auth_token or None,
                enabled=self.enabled,
                default_offload=self.default_offload,
                allow_insecure_http=self.allow_insecure_http,
            )
        except Exception as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        if self.test_connection and cfg.get("url"):
            def _done(_res):
                _refresh_sessions_async(cfg)
                timers = getattr(bpy.app, "timers", None)
                if timers is not None and not getattr(bpy.app, "background", False):
                    timers.register(lambda: (_tag_ui_redraw(), None)[1], first_interval=0.0)

            prefs.probe_server_async(
                url=cfg["url"],
                token=self.auth_token or None,
                allow_insecure_http=bool(cfg.get("allow_insecure_http", False)),
                on_done=_done,
            )
            self.report({"INFO"}, rpt_("Saved compute server settings — checking connection…"))
            return {"FINISHED"}
        self.report({"INFO"}, rpt_("Saved compute server settings"))
        return {"FINISHED"}


class ANGELO_OT_server_offload_run(Operator):
    """Send Bake, Fluid, Cloth, or Batch Export job to the compute server in the background"""
    bl_idname = "angelo.server_offload_run"
    bl_label = "Send Job to Compute Server"
    bl_description = "Send a Bake, Fluid, Cloth, or Batch Export job to the compute server in the background"
    bl_options = {"REGISTER"}

    job_kind: EnumProperty(name="Job Type", items=_JOB_KIND_ITEMS, default="BAKE")
    output_dir: StringProperty(name="Output Folder", default="", subtype="DIR_PATH", options={"SKIP_SAVE"})
    params_json: StringProperty(name="Parameters JSON", default="{}", options={"SKIP_SAVE"})

    def consent_target(self, _context):
        return {"server_url": prefs.configured_origin(), "job_kind": str(self.job_kind)}

    def invoke(self, context, _event):
        return context.window_manager.invoke_props_dialog(self, width=440, confirm_text=iface_("Send to Server"))

    def execute(self, _context):
        try:
            params = json.loads(self.params_json or "{}")
            if not isinstance(params, dict):
                params = {}
            info = start_desktop_offload(bpy, self.job_kind, params=params, output_dir=self.output_dir)
        except Exception as err:
            self.report({"ERROR"}, str(err))
            return {"CANCELLED"}
        self.report(
            {"INFO"},
            rpt_("Offloaded {kind} to {url} — keep modeling while server runs (output: {out})",
                 kind=self.job_kind, url=info["server_url"], out=info["output_dir"]),
        )
        return {"FINISHED"}


class ANGELO_OT_server_offload_cancel(Operator):
    """Cancel active background jobs running on the compute server"""
    bl_idname = "angelo.server_offload_cancel"
    bl_label = "Cancel Server Offload"
    bl_description = "Cancel active background jobs running on the compute server"
    bl_options = {"REGISTER"}

    def execute(self, _context):
        n = cancel_all_offloads()
        self.report(
            {"INFO"},
            plural_(n, "Requested cancellation for {count} server job", "Requested cancellation for {count} server jobs"),
        )
        return {"FINISHED"}


class ANGELO_OT_server_offload_probe(Operator):
    """Refresh health, GPU pool, and remote session status from the configured compute server"""
    bl_idname = "angelo.server_offload_probe"
    bl_label = "Refresh Compute Server"
    bl_description = "Refresh health, GPU pool, and remote session status from the configured compute server"
    bl_options = {"REGISTER"}

    def execute(self, _context):
        cfg = prefs.load_config()
        if not cfg.get("url"):
            self.report({"WARNING"}, rpt_("No compute server URL configured."))
            return {"CANCELLED"}

        def _done(_res):
            _refresh_sessions_async(cfg)
            timers = getattr(bpy.app, "timers", None)
            if timers is not None and not getattr(bpy.app, "background", False):
                timers.register(lambda: (_tag_ui_redraw(), None)[1], first_interval=0.0)

        prefs.probe_server_async(
            url=cfg["url"],
            allow_insecure_http=bool(cfg.get("allow_insecure_http", False)),
            on_done=_done,
        )
        self.report({"INFO"}, rpt_("Checking compute server status…"))
        return {"FINISHED"}


CLASSES = (
    ANGELO_OT_server_offload_config,
    ANGELO_OT_server_offload_run,
    ANGELO_OT_server_offload_cancel,
    ANGELO_OT_server_offload_probe,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    server_offload_panel.register()


def unregister():
    cancel_all_offloads()
    with _LOCK:
        _SESSIONS_CACHE.clear()
    server_offload_panel.unregister()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


grant_guard.guard(ANGELO_OT_server_offload_config)
grant_guard.guard(ANGELO_OT_server_offload_run)
