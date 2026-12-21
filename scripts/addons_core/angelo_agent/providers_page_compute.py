# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""AI Providers page rows for v3.2.0 RNA guardrails, Auto-QA, and Compute Server & GPU Pool.

Split from ``providers_page_model`` (500-line rule). Pure data only — never blocks UI draw on HTTP.
"""

from . import server_offload_prefs
from .ui_text import iface_, join, plural_


def _friendly_error(raw_error):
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


def permission_rows(prefs, describe):
    """Return switch rows for ``strict_rna_guardrails`` and ``auto_qa_enabled`` when present on ``prefs``."""
    props = getattr(getattr(prefs, "bl_rna", None), "properties", {})
    rows = []
    for key in ("strict_rna_guardrails", "auto_qa_enabled"):
        if key in props:
            name, text = describe(key)
            rows.append({
                "kind": "switch",
                "name": name,
                "lines": [text],
                "on": bool(getattr(prefs, key)),
                "action": "toggle",
                "value": key,
            })
    return rows


def compute_server_section():
    """Build the non-blocking Compute Server & GPU Pool section for Preferences > AI Providers."""
    cfg = server_offload_prefs.load_config()
    probe = server_offload_prefs.last_probe()
    url = str(cfg.get("url") or "").strip()
    enabled = bool(cfg.get("enabled"))
    configured = bool(url)
    same_url = bool(probe and configured and str(probe.get("url") or "").rstrip("/") == url.rstrip("/"))

    facts = []
    if not configured:
        chip = (iface_("Not configured"), "muted", False)
        subtitle = iface_("Point Angelo at a studio GPU machine or cloud compute server for remote rendering and offload.")
        buttons = [(iface_("Configure…"), "configure_compute_server", "", "secondary")]
    else:
        in_flight = server_offload_prefs.probe_in_flight()
        if in_flight:
            chip = (iface_("Checking…"), "muted", True)
        elif same_url and probe.get("ok"):
            ms = int(round(float(probe.get("latency_ms") or 0)))
            chip = (iface_("Connected · {ms} ms", ms=ms), "teal", False)
        elif same_url and probe.get("ok") is False:
            chip = (iface_("Offline"), "amber", False)
        else:
            chip = (iface_("Configured") if enabled else iface_("Disabled"), "muted", False)

        subtitle = url if enabled else iface_("{url} · disabled", url=url)
        if same_url and probe.get("ok") and isinstance(probe.get("health"), dict):
            h = probe["health"]
            pool = h.get("gpu_pool") if isinstance(h.get("gpu_pool"), dict) else {}
            if pool:
                warm = int(pool.get("warm_gpu_workers") or pool.get("warm_workers") or 0)
                max_w = int(pool.get("gpu_slots") or pool.get("max_workers") or 0)
                active = int(pool.get("active_gpu_renders") or pool.get("active_leases") or 0)
                facts.append(("spark", iface_("GPU pool: {a}/{m} active · {w} warm", a=active, m=max_w, w=warm), "teal"))
            elif h.get("cpu_author"):
                facts.append(("info", iface_("CPU-only authoring enabled"), "muted"))
            parked = int(h.get("parked_sessions") or 0)
            if parked > 0:
                mb = round(float(h.get("parked_bytes") or 0) / (1024 * 1024), 1)
                facts.append(("info", plural_(parked, "{count} parked session ({mb} MB)",
                                              "{count} parked sessions ({mb} MB)", mb=mb), "muted"))
            fs_entries = int(h.get("frame_store_entries") or 0)
            cas_chunks = int(h.get("cas_chunks") or 0)
            cache_parts = []
            if fs_entries > 0:
                cache_parts.append(plural_(fs_entries, "{count} cached frame", "{count} cached frames"))
            if cas_chunks > 0:
                cache_parts.append(plural_(cas_chunks, "{count} saved chunk", "{count} saved chunks"))
            if cache_parts:
                facts.append(("info", join(cache_parts, " · "), "muted"))
        elif same_url and probe.get("ok") is False:
            facts.append(("alert", _friendly_error(probe.get("error")), "amber"))

        buttons = [
            (iface_("Configure…"), "configure_compute_server", "", "secondary"),
            (iface_("Test / Refresh"), "probe_compute_server", "", "ghost"),
        ]

    row = {
        "kind": "connection",
        "glyph": "spark",
        "name": iface_("Compute server"),
        "lines": [subtitle],
        "facts": facts,
        "chip": chip,
        "buttons": buttons,
    }
    return {
        "title": iface_("Compute server & GPU pool"),
        "description": iface_("Offload Cycles bakes, fluid/cloth sims, and headless GPU renders to a dedicated server."),
        "rows": [row],
    }
