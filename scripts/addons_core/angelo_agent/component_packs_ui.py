# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender Preferences UI and operators for on-demand component packs (v3.3.0).

Provides:
- Inline Language Pack controls inside ``Preferences → Interface → Language`` (with live reload).
- Inline Cycles GPU Kernel controls inside ``Preferences → System → Cycles Render Devices``
  (including the ``NONE`` tab when a slim build lacks GPU kernels, with live device activation).
- Central ``Optional Components`` panel inside ``Preferences → System`` showing all downloaded
  and available packs, disk usage, Offline status, and Download / Cancel / Remove controls.
- Deferred OS-locale auto-fetch (respects offline mode, online access, and Automatic language).
"""

import sys
import bpy
from bpy.props import StringProperty
from bpy.types import Operator, Panel

from . import component_packs_download as dl, component_packs_spec as spec, update_feed
from .ui_text import iface_, rpt_

_gpu_restart_needed = set()


def _fmt_mb(num_bytes):
    mb = max(0.1, float(num_bytes or 0) / (1024 * 1024))
    return f"{mb:.1f} MB" if mb < 10.0 else f"{int(round(mb))} MB"


def _error_label(code):
    return {
        "offline": iface_("Offline mode is active"),
        "disk_space": iface_("Not enough free disk space"),
        "digest": iface_("Verification failed — please retry"),
        "protocol": iface_("Archive error — please retry"),
        "bad_url": iface_("Invalid download URL"),
        "timeout": iface_("Connection timed out"),
        "tls": iface_("Secure connection failed"),
    }.get(str(code or ""), iface_("Download failed"))


def _tag_all_areas_redraw():
    try:
        from . import live_windows
        for _win, area in live_windows.window_areas(getattr(bpy.context, "window_manager", None)):
            area.tag_redraw()
    except Exception:  # noqa: BLE001
        pass


def _reload_translations_main_thread():
    try:
        bpy.ops.ui.reloadtranslation()
    except Exception:  # noqa: BLE001
        pass
    _tag_all_areas_redraw()
    return None


def _refresh_cycles_devices_main_thread(pack_id):
    live_reset = False
    try:
        import _cycles
        if hasattr(_cycles, "reset_devices"):
            _cycles.reset_devices()
            live_reset = True
    except Exception:  # noqa: BLE001
        live_reset = False
    try:
        addons = getattr(getattr(bpy.context, "preferences", None), "addons", None)
        cycles_addon = addons.get("cycles") if addons is not None else None
        cprefs = getattr(cycles_addon, "preferences", None)
        if cprefs is not None and hasattr(cprefs, "refresh_devices"):
            cprefs.refresh_devices()
    except Exception:  # noqa: BLE001
        pass
    try:
        from angelo_render_device import device as render_dev
        render_dev.invalidate_for_component_pack()
    except Exception:  # noqa: BLE001
        pass
    if not live_reset and pack_id:
        _gpu_restart_needed.add(pack_id)
    else:
        _gpu_restart_needed.discard(pack_id)
    _tag_all_areas_redraw()
    return None


def _on_pack_installed(kind, pack_id):
    if kind == "locales":
        try:
            bpy.app.timers.register(_reload_translations_main_thread, first_interval=0.05)
        except Exception:  # noqa: BLE001
            pass
    elif kind == "gpu":
        try:
            bpy.app.timers.register(lambda: _refresh_cycles_devices_main_thread(pack_id), first_interval=0.05)
        except Exception:  # noqa: BLE001
            pass


def maybe_ensure_os_locale():
    """Fetch the OS locale pack once on launch when UI is Automatic (and online)."""
    if spec.offline_mode():
        return False
    try:
        view = getattr(getattr(bpy.context, "preferences", None), "view", None)
        selected = str(getattr(view, "language", "DEFAULT") or "DEFAULT")
        if selected not in {"DEFAULT", "AUTOMATIC"}:
            return False
    except Exception:  # noqa: BLE001
        return False
    os_loc = spec.detect_os_locale()
    if os_loc == spec.BUNDLED_LOCALE or spec.locale_installed(os_loc):
        return False
    try:
        manifest = spec.load_local_manifest()
    except Exception:  # noqa: BLE001
        return False
    canonical = spec.resolve_manifest_locale(os_loc, manifest.get("locales") or {})
    if not canonical:
        return False
    try:
        dl.start("locales", canonical, manifest=manifest, on_complete=_on_pack_installed)
        return True
    except Exception:  # noqa: BLE001
        return False


def is_gpu_pack_missing(compute_device_type):
    """True when Cycles ``compute_device_type`` needs a GPU kernel pack that is not yet installed."""
    if sys.platform == "darwin":
        return False
    pack_id = spec.gpu_pack_for_device(compute_device_type)
    if not pack_id:
        return False
    try:
        manifest = spec.load_local_manifest()
    except Exception:  # noqa: BLE001
        return False
    pkey = update_feed.platform_key()
    if pack_id not in ((manifest.get("gpu") or {}).get(pkey) or {}):
        return False
    return not spec.gpu_pack_installed(pack_id, manifest=manifest, platform_key=pkey)


def draw_locale_pack_controls(layout, selected_language):
    """Draw compact inline UI Language pack controls in ``Preferences → Interface → Language``."""
    raw = str(selected_language or "DEFAULT")
    target = spec.detect_os_locale() if raw == "DEFAULT" else spec.normalize_locale_code(raw)
    try:
        manifest = spec.load_local_manifest()
    except Exception:  # noqa: BLE001
        return
    locales_map = manifest.get("locales") or {}
    if not locales_map:
        return
    canonical = spec.resolve_manifest_locale(target, locales_map)
    if not canonical and target == spec.BUNDLED_LOCALE:
        return
    lookup_id = canonical or target
    state = dl.status("locales", lookup_id, manifest=manifest)
    phase = state["phase"]
    if phase in {"bundled", "ready", "unavailable", "unknown"}:
        return

    box = layout.box()
    if phase == "downloading":
        pct = int(round(100.0 * state["done"] / max(1, state["total"])))
        row = box.row(align=True)
        row.label(text=iface_("Downloading language pack ({lang})... {pct}%", lang=lookup_id, pct=pct),
                  icon='IMPORT', translate=False)
        op = row.operator("angelo.cancel_component_pack", text="", icon='CANCEL')
        op.kind, op.pack_id = "locales", lookup_id
        return
    if phase == "failed":
        row = box.row(align=True)
        row.label(text=iface_("Language pack ({lang}): {reason}", lang=lookup_id,
                              reason=_error_label(state.get("error_code"))), icon='ERROR', translate=False)
        op = row.operator("angelo.download_component_pack", text=iface_("Retry"), icon='FILE_REFRESH', translate=False)
        op.kind, op.pack_id = "locales", lookup_id
        return
    if spec.offline_mode():
        box.label(text=iface_("Language pack ({lang}) not installed — offline mode active", lang=lookup_id),
                  icon='INFO', translate=False)
        return

    row = box.row(align=True)
    op = row.operator(
        "angelo.download_component_pack",
        text=iface_("Download {lang} ({size})", lang=lookup_id, size=_fmt_mb(state["total"])),
        icon='IMPORT', translate=False,
    )
    op.kind, op.pack_id = "locales", lookup_id
    op_all = row.operator("angelo.download_component_pack", text=iface_("Download All"),
                          icon='WORLD', translate=False)
    op_all.kind, op_all.pack_id = "locales", "all"


def _draw_one_gpu_pack(layout, pack_id, manifest, pkey):
    state = dl.status("gpu", pack_id, manifest=manifest, platform_key=pkey)
    phase = state["phase"]
    meta = spec.GPU_PACK_META.get(pack_id, {})
    label = meta.get("label", pack_id.upper())
    if phase == "ready" and pack_id in _gpu_restart_needed:
        box = layout.box()
        box.label(text=iface_("{label} installed — restart Angelo to activate GPU rendering", label=label),
                  icon='INFO', translate=False)
        return
    if phase in {"bundled", "ready", "unavailable", "unknown"}:
        return
    box = layout.box()
    if phase == "downloading":
        pct = int(round(100.0 * state["done"] / max(1, state["total"])))
        row = box.row(align=True)
        row.label(text=iface_("Downloading {label}... {pct}%", label=label, pct=pct),
                  icon='IMPORT', translate=False)
        op = row.operator("angelo.cancel_component_pack", text="", icon='CANCEL')
        op.kind, op.pack_id = "gpu", pack_id
        return
    if phase == "failed":
        row = box.row(align=True)
        row.label(text=iface_("{label}: {reason}", label=label, reason=_error_label(state.get("error_code"))),
                  icon='ERROR', translate=False)
        op = row.operator("angelo.download_component_pack", text=iface_("Retry"), icon='FILE_REFRESH', translate=False)
        op.kind, op.pack_id = "gpu", pack_id
        return
    if spec.offline_mode():
        box.label(text=iface_("{label} not installed — offline mode active", label=label),
                  icon='INFO', translate=False)
        return
    row = box.row(align=True)
    op = row.operator(
        "angelo.download_component_pack",
        text=iface_("Download {label} ({size})", label=label, size=_fmt_mb(state["total"])),
        icon='IMPORT', translate=False,
    )
    op.kind, op.pack_id = "gpu", pack_id


def draw_cycles_gpu_pack_controls(layout, compute_device_type):
    """Draw Cycles GPU kernel pack controls in ``Preferences → System → Cycles Render Devices``."""
    if sys.platform == "darwin":
        return
    try:
        manifest = spec.load_local_manifest()
    except Exception:  # noqa: BLE001
        return
    pkey = update_feed.platform_key()
    vendors = (manifest.get("gpu") or {}).get(pkey) or {}
    if not vendors:
        return
    dev = str(compute_device_type or "NONE").upper()
    if dev == "NONE":
        for pack_id in ("cuda", "hip"):
            if pack_id in vendors:
                _draw_one_gpu_pack(layout, pack_id, manifest, pkey)
        return
    pack_id = spec.gpu_pack_for_device(dev)
    if pack_id and pack_id in vendors:
        _draw_one_gpu_pack(layout, pack_id, manifest, pkey)


def _installed_disk_bytes(folder, kind, pack_id):
    receipt = spec._read_receipt(folder, kind, pack_id)
    if not receipt:
        return 0
    troot = spec.locales_dir(base=folder) if kind == "locales" else spec.cycles_lib_dir(
        base=folder, series=receipt.get("blender_series") or None,
    )
    total = 0
    for rel in receipt.get("files") or ():
        safe = spec.safe_archive_member(rel, kind)
        if safe and troot:
            try:
                total += (troot / safe).stat().st_size
            except OSError:
                pass
    return total


class USERPREF_PT_angelo_optional_components(Panel):
    """Central Preferences → System panel for inspecting, installing, and removing optional packs."""

    bl_label = "Optional Components"
    bl_description = ""
    bl_space_type = 'PREFERENCES'
    bl_region_type = 'WINDOW'
    bl_context = "system"
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, _context):
        try:
            manifest = spec.load_local_manifest()
        except Exception:  # noqa: BLE001
            return False
        pkey = update_feed.platform_key()
        has_locales = bool(manifest.get("locales"))
        has_gpu = bool((manifest.get("gpu") or {}).get(pkey)) and sys.platform != "darwin"
        return has_locales or has_gpu

    def draw(self, _context):
        layout = self.layout
        try:
            manifest = spec.load_local_manifest()
        except Exception:  # noqa: BLE001
            layout.label(text=iface_("Component manifest unavailable"), icon='ERROR', translate=False)
            return
        if spec.offline_mode():
            layout.label(text=iface_("Offline mode is active — downloads are disabled"), icon='INFO', translate=False)
        folder = spec.root()
        pkey = update_feed.platform_key()
        gpu_vendors = (manifest.get("gpu") or {}).get(pkey) or {}
        if sys.platform != "darwin" and gpu_vendors:
            box = layout.box()
            box.label(text=iface_("Cycles GPU Kernels (Intel oneAPI is included)"), icon='SHADING_RENDERED',
                      translate=False)
            for pid, entry in sorted(gpu_vendors.items()):
                state = dl.status("gpu", pid, manifest=manifest, platform_key=pkey)
                label = spec.GPU_PACK_META.get(pid, {}).get("short_label", pid.upper())
                row = box.row(align=True)
                if state["phase"] == "ready":
                    disk_b = _installed_disk_bytes(folder, "gpu", pid) or entry["size"]
                    row.label(text=iface_("{label}: Installed ({size})", label=label, size=_fmt_mb(disk_b)),
                              icon='CHECKMARK', translate=False)
                    op = row.operator("angelo.remove_component_pack", text=iface_("Remove"), icon='TRASH',
                                      translate=False)
                    op.kind, op.pack_id = "gpu", pid
                elif state["phase"] == "downloading":
                    pct = int(round(100.0 * state["done"] / max(1, state["total"])))
                    row.label(text=iface_("{label}: Downloading {pct}%", label=label, pct=pct),
                              icon='IMPORT', translate=False)
                    op = row.operator("angelo.cancel_component_pack", text="", icon='CANCEL')
                    op.kind, op.pack_id = "gpu", pid
                else:
                    row.label(text=iface_("{label}: Not installed ({size})", label=label,
                                          size=_fmt_mb(entry["size"])), icon='IMPORT', translate=False)
                    op = row.operator("angelo.download_component_pack", text=iface_("Download"), icon='IMPORT',
                                      translate=False)
                    op.kind, op.pack_id = "gpu", pid

        locales = manifest.get("locales") or {}
        if locales:
            box = layout.box()
            installed_codes = [c for c in sorted(locales) if dl.status("locales", c, manifest=manifest)["phase"] == "ready"]
            total_disk = sum(_installed_disk_bytes(folder, "locales", c) for c in installed_codes)
            hdr = box.row(align=True)
            hdr.label(
                text=iface_("UI Languages (English included · {n} extra installed, {size})",
                            n=len(installed_codes), size=_fmt_mb(total_disk)),
                icon='WORLD', translate=False,
            )
            op_all = hdr.operator("angelo.download_component_pack", text=iface_("Download All"),
                                  icon='IMPORT', translate=False)
            op_all.kind, op_all.pack_id = "locales", "all"
            for code in installed_codes[:12]:
                row = box.row(align=True)
                row.label(text=iface_("{code} ({size})", code=code,
                                      size=_fmt_mb(_installed_disk_bytes(folder, "locales", code) or locales[code]["size"])),
                          icon='CHECKMARK', translate=False)
                op = row.operator("angelo.remove_component_pack", text=iface_("Remove"), icon='TRASH',
                                  translate=False)
                op.kind, op.pack_id = "locales", code


class ANGELO_OT_download_component_pack(Operator):
    bl_idname = "angelo.download_component_pack"
    bl_label = "Download Optional Component Pack"
    bl_description = "Download and verify an optional language or Cycles GPU kernel pack"

    kind: StringProperty(name="Component Kind", default="locales")
    pack_id: StringProperty(name="Pack ID", default="")

    def consent_target(self, _context):
        return f"optional component pack {self.kind}:{self.pack_id}"  # i18n: internal grant consent id

    def execute(self, _context):
        if spec.offline_mode():
            self.report({'WARNING'}, rpt_("Offline mode is active; component downloads are disabled."))
            return {'CANCELLED'}
        try:
            manifest = spec.load_local_manifest()
        except Exception as exc:  # noqa: BLE001
            self.report({'ERROR'}, rpt_("Cannot read component manifest: {err}", err=str(exc)))
            return {'CANCELLED'}
        kind = self.kind.strip().lower()
        pid = self.pack_id.strip()
        if kind == "locales" and pid == "all":
            started = 0
            for code in sorted((manifest.get("locales") or {}).keys()):
                if not spec.locale_installed(code, manifest=manifest):
                    dl.start("locales", code, manifest=manifest, on_complete=_on_pack_installed)
                    started += 1
            self.report({'INFO'}, rpt_("Queued {n} language packs for download.", n=started))
            return {'FINISHED'}
        try:
            dl.start(kind, pid, manifest=manifest, on_complete=_on_pack_installed)
        except Exception as exc:  # noqa: BLE001
            self.report({'ERROR'}, rpt_("Cannot download component pack: {err}", err=str(exc)))
            return {'CANCELLED'}
        self.report({'INFO'}, rpt_("Downloading optional pack {kind}:{pack_id}...", kind=kind, pack_id=pid))
        return {'FINISHED'}


class ANGELO_OT_cancel_component_pack(Operator):
    bl_idname = "angelo.cancel_component_pack"
    bl_label = "Cancel Component Download"
    bl_description = "Cancel an in-progress optional component pack download (resumable)"

    kind: StringProperty(name="Component Kind", default="locales")
    pack_id: StringProperty(name="Pack ID", default="")

    def execute(self, _context):
        dl.cancel(self.kind.strip().lower(), self.pack_id.strip())
        return {'FINISHED'}


class ANGELO_OT_remove_component_pack(Operator):
    bl_idname = "angelo.remove_component_pack"
    bl_label = "Remove Component Pack"
    bl_description = "Remove a previously downloaded optional component pack from the local cache"

    kind: StringProperty(name="Component Kind", default="locales")
    pack_id: StringProperty(name="Pack ID", default="")

    def consent_target(self, _context):
        return f"remove optional component pack {self.kind}:{self.pack_id}"  # i18n: internal grant consent id

    def execute(self, _context):
        kind = self.kind.strip().lower()
        pid = self.pack_id.strip()
        try:
            manifest = spec.load_local_manifest()
        except Exception:  # noqa: BLE001
            manifest = None
        try:
            freed = dl.remove(kind, pid, manifest=manifest)
        except Exception as exc:  # noqa: BLE001
            self.report({'ERROR'}, rpt_("Cannot remove component pack: {err}", err=str(exc)))
            return {'CANCELLED'}
        if kind == "locales":
            _reload_translations_main_thread()
        elif kind == "gpu":
            _refresh_cycles_devices_main_thread(pid)
        if freed <= 0:
            self.report({'INFO'}, rpt_("No cached files found for {kind}:{pack_id}.", kind=kind, pack_id=pid))
        else:
            self.report({'INFO'}, rpt_("Removed optional pack ({size} freed).", size=_fmt_mb(freed)))
        return {'FINISHED'}


_CLASSES = (
    ANGELO_OT_download_component_pack,
    ANGELO_OT_cancel_component_pack,
    ANGELO_OT_remove_component_pack,
    USERPREF_PT_angelo_optional_components,
)


def _startup_locale_timer():
    maybe_ensure_os_locale()
    return None


def register():
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    try:
        bpy.app.timers.register(_startup_locale_timer, first_interval=2.0)
    except Exception:  # noqa: BLE001
        pass


def unregister():
    dl.reset()
    _gpu_restart_needed.clear()
    for cls in reversed(_CLASSES):
        try:
            bpy.utils.unregister_class(cls)
        except RuntimeError:
            pass


from . import grant_guard as _grant_guard  # noqa: E402
_grant_guard.guard(ANGELO_OT_download_component_pack)
_grant_guard.guard(ANGELO_OT_remove_component_pack)
