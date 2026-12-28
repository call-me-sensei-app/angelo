# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""3D View Compute Server & GPU Pool sidebar panel and async session/cache operators (v3.2.0)."""

import threading

import bpy
from bpy.props import StringProperty
from bpy.types import Operator, Panel

from . import grant_guard, server_offload_client as client, server_offload_prefs as prefs
from .ui_text import iface_, join, n_, plural_, rpt_

_JOB_STATUS_LABELS = {
    "uploading": n_("Uploading"),
    "queued": n_("Queued"),
    "running": n_("Running"),
    "cancelling": n_("Cancelling"),
    "completed": n_("Done"),
    "succeeded": n_("Done"),
    "failed": n_("Failed"),
    "cancelled": n_("Cancelled"),
}


def friendly_probe_error(raw_error):
    """Translate raw HTTP/network probe errors into concise artist-friendly messages."""
    text = str(raw_error or "").strip()
    low = text.lower()
    if not text:
        return iface_("Server unreachable")
    if "401" in low or "unauthorized" in low:
        return iface_("Authentication token rejected")
    if "403" in low or "forbidden" in low:
        return iface_("Access denied by server")
    if "timed out" in low or "timeout" in low:
        return iface_("Connection timed out")
    if "connection refused" in low or "refused" in low:
        return iface_("Server is not listening at this address")
    if "nodename" in low or "name or service not known" in low or "getaddrinfo" in low:
        return iface_("Server address could not be resolved")
    if "ssl" in low or "certificate" in low:
        return iface_("Secure connection (HTTPS) verification failed")
    return iface_("Could not reach compute server")


def format_cache_summary(frames_count, chunks_count):
    parts = []
    if frames_count > 0:
        parts.append(plural_(frames_count, "{count} cached frame", "{count} cached frames"))
    if chunks_count > 0:
        parts.append(plural_(chunks_count, "{count} saved chunk", "{count} saved chunks"))
    return join(parts, " · ")


def _schedule_redraw():
    from . import server_offload_ui
    timers = getattr(bpy.app, "timers", None)
    if timers is not None and not getattr(bpy.app, "background", False):
        timers.register(lambda: (server_offload_ui._tag_ui_redraw(), None)[1], first_interval=0.0)


def _run_server_action_async(cfg, fn, *, refresh_probe=False):
    from . import server_offload_ui

    def _bg():
        try:
            fn()
        except Exception:  # noqa: BLE001
            pass
        if refresh_probe and cfg.get("url"):
            prefs.probe_server(
                url=cfg["url"],
                allow_insecure_http=bool(cfg.get("allow_insecure_http", False)),
            )
        server_offload_ui._refresh_sessions_async(cfg)
        _schedule_redraw()

    threading.Thread(target=_bg, daemon=True, name="AngeloComputeServerAction").start()


class ANGELO_OT_server_session_park(Operator):
    """Park an active remote session on the compute server to free GPU and CPU memory"""
    bl_idname = "angelo.server_session_park"
    bl_label = "Park Remote Session"
    bl_description = "Park an active remote session on the compute server to free GPU and CPU memory"
    bl_options = {"REGISTER", "INTERNAL"}

    session_id: StringProperty(name="Session ID", default="")

    def consent_target(self, _context):
        return {"server_url": prefs.configured_origin(), "session_id": str(self.session_id or "")}

    def execute(self, _context):
        cfg = prefs.load_config()
        url = str(cfg.get("url") or "").strip()
        sid = str(self.session_id or "").strip()
        if not url or not sid:
            return {"CANCELLED"}
        token = prefs.load_token()
        allow_http = bool(cfg.get("allow_insecure_http", False))
        _run_server_action_async(
            cfg,
            lambda: client.park_session(url, token, sid, timeout=15.0, allow_insecure_http=allow_http),
            refresh_probe=True,
        )
        self.report({"INFO"}, rpt_("Parking remote session {sid}…", sid=sid))
        return {"FINISHED"}


class ANGELO_OT_server_session_wake(Operator):
    """Wake a parked remote session on the compute server"""
    bl_idname = "angelo.server_session_wake"
    bl_label = "Wake Remote Session"
    bl_description = "Wake a parked remote session on the compute server"
    bl_options = {"REGISTER", "INTERNAL"}

    session_id: StringProperty(name="Session ID", default="")

    def consent_target(self, _context):
        return {"server_url": prefs.configured_origin(), "session_id": str(self.session_id or "")}

    def execute(self, _context):
        cfg = prefs.load_config()
        url = str(cfg.get("url") or "").strip()
        sid = str(self.session_id or "").strip()
        if not url or not sid:
            return {"CANCELLED"}
        token = prefs.load_token()
        allow_http = bool(cfg.get("allow_insecure_http", False))
        _run_server_action_async(
            cfg,
            lambda: client.wake_session(url, token, sid, timeout=20.0, allow_insecure_http=allow_http),
            refresh_probe=True,
        )
        self.report({"INFO"}, rpt_("Waking remote session {sid}…", sid=sid))
        return {"FINISHED"}


class ANGELO_OT_server_frame_store_clear(Operator):
    """Clear cached sequence frames stored on the compute server"""
    bl_idname = "angelo.server_frame_store_clear"
    bl_label = "Clear Server Frame Cache"
    bl_description = "Clear cached sequence frames stored on the compute server"
    bl_options = {"REGISTER"}

    def consent_target(self, _context):
        return {"server_url": prefs.configured_origin()}

    def execute(self, _context):
        cfg = prefs.load_config()
        url = str(cfg.get("url") or "").strip()
        if not url:
            self.report({"WARNING"}, rpt_("No compute server URL configured."))
            return {"CANCELLED"}
        token = prefs.load_token()
        allow_http = bool(cfg.get("allow_insecure_http", False))
        _run_server_action_async(
            cfg,
            lambda: client.clear_frame_store(url, token, timeout=15.0, allow_insecure_http=allow_http),
            refresh_probe=True,
        )
        self.report({"INFO"}, rpt_("Clearing compute server frame cache…"))
        return {"FINISHED"}


class ANGELO_PT_compute_server(Panel):
    bl_label = "Compute Server & GPU Pool"
    bl_idname = "ANGELO_PT_compute_server"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Angelo"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, _context):
        from . import server_offload_ui

        layout = self.layout
        cfg = prefs.load_config()
        probe = prefs.last_probe()
        url = str(cfg.get("url") or "").strip()
        same_url = bool(probe and url and str(probe.get("url") or "").rstrip("/") == url.rstrip("/"))

        box = layout.box()
        row = box.row(align=True)
        row.operator("angelo.server_offload_config", text=iface_("Configure…"), icon="PREFERENCES", translate=False)
        if url:
            row.operator("angelo.server_offload_probe", text=iface_("Refresh"), icon="FILE_REFRESH", translate=False)
        if not url:
            box.label(text=iface_("No compute server configured"), icon="INFO", translate=False)
        elif prefs.probe_in_flight():
            box.label(text=iface_("Checking compute server…"), icon="TIME", translate=False)
        elif same_url and probe.get("ok"):
            ms = int(round(float(probe.get("latency_ms") or 0)))
            box.label(text=iface_("Connected · {ms} ms", ms=ms), icon="CHECKMARK", translate=False)
            h = probe.get("health") if isinstance(probe.get("health"), dict) else {}
            pool = h.get("gpu_pool") if isinstance(h.get("gpu_pool"), dict) else {}
            if pool:
                a = int(pool.get("active_gpu_renders") or pool.get("active_leases") or 0)
                m = int(pool.get("gpu_slots") or pool.get("max_workers") or 0)
                w = int(pool.get("warm_gpu_workers") or pool.get("warm_workers") or 0)
                box.label(text=iface_("GPU pool: {a}/{m} active · {w} warm", a=a, m=m, w=w), icon="SHADERFX", translate=False)
            f_n = int(h.get("frame_store_entries") or 0)
            c_n = int(h.get("cas_chunks") or 0)
            if f_n or c_n:
                crow = box.row(align=True)
                crow.label(text=format_cache_summary(f_n, c_n), icon="DISK_DRIVE", translate=False)
                if f_n > 0:
                    crow.operator("angelo.server_frame_store_clear", text=iface_("Clear"), icon="TRASH", translate=False)
            parked = int(h.get("parked_sessions") or 0)
            if parked:
                mb = round(float(h.get("parked_bytes") or 0) / (1024 * 1024), 1)
                box.label(
                    text=plural_(parked, "{count} parked session ({mb} MB)", "{count} parked sessions ({mb} MB)", mb=mb),
                    icon="PAUSE", translate=False,
                )
        elif same_url and probe.get("ok") is False:
            box.label(text=friendly_probe_error(probe.get("error")), icon="ERROR", translate=False)
        else:
            box.label(text=url[:46], icon="WORLD", translate=False)

        sessions = server_offload_ui.cached_remote_sessions()
        if sessions:
            sbox = layout.box()
            sbox.label(
                text=plural_(len(sessions), "{count} Remote Session", "{count} Remote Sessions"),
                icon="NETWORK_DRIVE", translate=False,
            )
            for item in sessions[:6]:
                if not isinstance(item, dict):
                    continue
                sid = str(item.get("session_id") or item.get("id") or "")
                parked_flag = bool(item.get("parked"))
                state_lbl = iface_("Parked") if parked_flag else iface_("Awake")
                srow = sbox.row(align=True)
                srow.label(text=join([sid[:18], state_lbl], " · "), translate=False)
                if sid:
                    op_id = "angelo.server_session_wake" if parked_flag else "angelo.server_session_park"
                    lbl = iface_("Wake") if parked_flag else iface_("Park")
                    op = srow.operator(op_id, text=lbl, translate=False)
                    op.session_id = sid

        jbox = layout.box()
        jbox.label(text=iface_("Desktop Offload"), icon="RENDER_STILL", translate=False)
        jrow = jbox.row(align=True)
        jrow.operator("angelo.server_offload_run", text=iface_("Send Job…"), icon="EXPORT", translate=False)
        jobs = server_offload_ui.active_offload_jobs()
        if jobs:
            jrow.operator("angelo.server_offload_cancel", text=iface_("Cancel"), icon="CANCEL", translate=False)
            for rec in list(jobs.values())[-4:]:
                raw_st = str(rec.get("status") or "").lower()
                st_lbl = iface_(_JOB_STATUS_LABELS.get(raw_st, raw_st or n_("Running")))
                jbox.label(text=join([str(rec.get("job_kind") or ""), st_lbl], ": "), translate=False)


CLASSES = (
    ANGELO_OT_server_session_park,
    ANGELO_OT_server_session_wake,
    ANGELO_OT_server_frame_store_clear,
    ANGELO_PT_compute_server,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


grant_guard.guard(ANGELO_OT_server_session_park)
grant_guard.guard(ANGELO_OT_server_session_wake)
grant_guard.guard(ANGELO_OT_server_frame_store_clear)
