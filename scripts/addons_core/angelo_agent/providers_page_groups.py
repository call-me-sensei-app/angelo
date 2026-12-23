# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Category grouping, jump navigation, and Media Studio capability labels for the AI Providers page."""

from .provider_registry import CODING, GENAI, PROVIDER_NAMES, is_mcp
from .ui_text import iface_, n_

MEDIA_ROLES = {
    "OPENAI": n_("Images"),
    "GOOGLE": n_("Images"),
    "BYTEPLUS": n_("Images & video"),
    "TRIPO": n_("3D models"),
    "MESHY": n_("3D models"),
    "FAL": n_("Images, 3D & video"),
    "ALIBABA": n_("HappyWan video"),
    "HIGGSFIELD": n_("Video & Soul images"),
    "KLING": n_("Kling video"),
    "SCENARIO": n_("Images & LoRAs"),
    "MAGNIFIC": n_("Upscale, Relight & Style"),
}

GROUP_CODING = ("group_coding", n_("Chat & coding"))
GROUP_MEDIA = ("group_media", n_("Media Studio & assets"))
GROUP_AGENT = ("group_agent", n_("Agent & performance"))
GROUP_EXTERNAL = ("group_external", n_("External AI apps"))

NAV_SPECS = (
    ("group_coding", "jump_coding", n_("Chat & coding")),
    ("group_media", "jump_media", n_("Media Studio & assets")),
    ("group_agent", "jump_agent", n_("Agent & performance")),
    ("group_external", "jump_external", n_("External AI apps")),
)

SUBGROUP_MCP = n_("Provider subscriptions (MCP)")
SUBGROUP_KEYS = n_("API keys")


def media_role(provider):
    """Short translated capability label for a Media Studio provider, or empty string."""
    label = MEDIA_ROLES.get(provider)
    return iface_(label) if label else ""


def provider_dropdown_label(group, provider_id, name):
    """Dropdown label in the Add connection sheet: appends the capability role for Media providers."""
    if group != GENAI:
        return name
    role = media_role(provider_id)
    return iface_("{name} — {role}", name=name, role=role) if role else name


def media_status_line(provider_id, status):
    """Status subtitle for a saved Media Studio connection row, naming its capability role."""
    provider = PROVIDER_NAMES.get(provider_id, provider_id)
    role = media_role(provider_id)
    if role:
        return iface_("{provider} · {role} · {status}", provider=provider, role=role, status=status)
    return iface_("{provider} · {status}", provider=provider, status=status)


def group_media_rows(pairs):
    """Sort and group ``[(record, row), ...]`` into MCP subscriptions first, then API keys."""
    if not pairs:
        return []
    mcp_items = sorted(((r, row) for r, row in pairs if is_mcp(r["mode"])),
                       key=lambda item: (PROVIDER_NAMES.get(item[0]["provider"], item[0]["provider"]).lower(),
                                         item[0]["name"].lower()))
    key_items = sorted(((r, row) for r, row in pairs if not is_mcp(r["mode"])),
                       key=lambda item: (PROVIDER_NAMES.get(item[0]["provider"], item[0]["provider"]).lower(),
                                         item[0]["name"].lower()))
    out = []
    if mcp_items:
        out.append({"kind": "divider", "label": iface_(SUBGROUP_MCP)})
        out.extend(row for _, row in mcp_items)
    if key_items:
        out.append({"kind": "divider", "label": iface_(SUBGROUP_KEYS)})
        out.extend(row for _, row in key_items)
    return out


def tag_group(section_list, group_id, group_title):
    """Attach a top-level category header and jump anchor to the first section of a group."""
    if section_list:
        section_list[0]["group_id"] = group_id
        section_list[0]["group_title"] = iface_(group_title)
    return section_list


def nav_for(sections):
    """Quick-jump pills for every category group present on the page."""
    anchors = {s.get("group_id") for s in sections if s.get("group_id")}
    anchors.update(s.get("id") for s in sections if s.get("id"))
    return [(iface_(label), action, "") for anchor, action, label in NAV_SPECS if anchor in anchors]


def _quick_connect():
    import sys
    qc = sys.modules.get(__package__ + ".quick_connect")
    if qc is None:
        try:
            from . import quick_connect as qc
        except ImportError:
            return None
    return qc


def active_connect_flows():
    """Active/failed ``quick_connect`` flows snapshot without forcing a ``bpy`` import on host tests."""
    qc = _quick_connect()
    return qc.active_flows() if qc is not None and hasattr(qc, "active_flows") else {}


def in_flight_record_ids():
    """Temporary records created by a running ``quick_connect`` flow (kept on the Connect row until done)."""
    return {flow["record"] for flow in active_connect_flows().values()
            if flow.get("created") and flow.get("record")
            and flow.get("phase") in {"checking", "signing_in", "loading"}}


def clear_key_form():
    qc = _quick_connect()
    if qc is not None and hasattr(qc, "clear_key_form"):
        qc.clear_key_form()


_PHASE_CHIPS = {
    "checking": n_("Checking…"),
    "signing_in": n_("Waiting for sign-in…"),
    "loading": n_("Loading models…"),
}


def connect_row(mode, offer, spec):
    """One AI Providers Connect row, reflecting any running or failed ``quick_connect`` flow for ``mode``."""
    qc = _quick_connect()
    flow = qc.flow(mode) if qc is not None else None
    phase = flow.get("phase") if isinstance(flow, dict) else None
    if phase in _PHASE_CHIPS:
        return {"kind": "connection", "glyph": "spark", "name": iface_(spec["title"]),
                "chip": (iface_(_PHASE_CHIPS[phase]), "muted", True),
                "lines": [qc.feedback(mode, flow)],
                "buttons": [(iface_("Cancel"), "quick_connect_cancel", (mode, flow["token"]), "secondary")]}
    if phase == "failed":
        message = qc.feedback(mode, flow)
        buttons = [(iface_(spec["connect"]), "quick_connect", mode, "primary")]
        if mode == "gemini_subscription":
            buttons.append((iface_("Use an API key"), "add", (CODING, "GOOGLE"), "secondary"))
        buttons.append((iface_("Dismiss"), "dismiss_suggestion", mode, "ghost"))
        return {"kind": "connection", "glyph": "spark", "name": iface_(spec["title"]),
                "chip": (iface_("Not connected"), "coral", False),
                "lines": [iface_(spec["signed_in"] if offer["signed_in"] else spec["browser"])],
                "facts": [("alert", message or iface_(spec["retry"]), "coral")],
                "buttons": buttons}
    return {"kind": "connection", "glyph": "spark", "name": iface_(spec["title"]),
            "lines": [iface_(spec["signed_in"] if offer["signed_in"] else spec["browser"])],
            "buttons": [(iface_(spec["connect"]), "quick_connect", mode, "primary"),
                        (iface_("Dismiss"), "dismiss_suggestion", mode, "ghost")]}


def gemini_subscription_available(sheet, editing):
    """Whether the Add connection sheet should offer Connect Gemini alongside the Google API key form."""
    import sys
    if editing or sheet.group != CODING or sheet.provider != "GOOGLE":
        return False
    from . import gemini_subscription
    if not gemini_subscription.offerable():
        return False
    flow = active_connect_flows().get(gemini_subscription.MODE)
    if flow is not None and flow.get("phase") in {"checking", "signing_in", "loading"}:
        return False
    ui = sys.modules.get(__package__ + ".ui")
    if ui is None:
        return False
    return not any(r.get("mode") == gemini_subscription.MODE for r in ui.connections().records.values())


def plan_gemini_subscription(sheet, b, editing, busy):
    """Offer Connect Gemini in Add connection for Google so a dismissed Connect Gemini row stays reachable."""
    if not gemini_subscription_available(sheet, editing):
        return
    from . import first_run, gemini_subscription, ui_tokens as tk
    spec = first_run.CONNECT[gemini_subscription.MODE]
    b.gap(12)
    b.paragraph(iface_(spec["title"]), 12.5)
    b.gap(4)
    b.paragraph(iface_(spec["browser"]), 12, tk.MUTED)
    b.gap(6)
    b.buttons([], left=[("connect_gemini", None, iface_(spec["connect"]), "secondary", not busy)],
              size=12.5, height=30)


def restore_gemini_offer(store):
    """Remove a dismissed Gemini subscription from ignored_native_modes and refresh Preferences."""
    import sys
    from . import gemini_subscription
    if gemini_subscription.MODE in store.ignored_native_modes:
        store.ignored_native_modes.discard(gemini_subscription.MODE)
        try:
            store.save()
        except OSError as error:
            print("Angelo: the dismissed Gemini offer could not be restored:", type(error).__name__)
    host = sys.modules.get(__package__ + ".providers_page_host")
    if host is not None and hasattr(host, "_model_cache"):
        host._model_cache[:] = [0.0, None]


def gemini_connected(store):
    restore_gemini_offer(store)
    clear_key_form()


def subscription_note(provider, reuse):
    """The welcome card's words for what Connect does: reuse the sign-in found here, or open the browser."""
    from . import first_run, native_suggestions, ui
    from .provider_registry import CODING, MODE_BY_CONNECTION
    mode = MODE_BY_CONNECTION.get((CODING, provider, "SUBSCRIPTION"))
    if mode not in first_run.CONNECT:
        return ""
    found = native_suggestions.reuse_by_default(provider, ui._authentication.status)
    return iface_(first_run.CONNECT[mode]["signed_in" if found and reuse else "browser"])


def plan_advanced_model(sheet, b):
    """Render the Advanced Model ID field and text-only hint inside a ConnectionSheet."""
    from . import ui_tokens as tk
    from .provider_registry import SPECS
    models = (SPECS.get(sheet._mode()) or {}).get("models", ())
    default_m = next((m for m in models if m.get("default")), models[0] if models else None)
    placeholder = iface_("Default: {model}", model=default_m["name"]) if default_m else iface_("Runtime default")
    b.gap(6)
    b.text_field("field", "model", sheet.model, placeholder=placeholder, label=iface_("Model ID"))
    b.gap(4)
    hint = iface_("Blank uses {model}.", model=default_m["name"]) if default_m else iface_("Blank uses the runtime's default model.")
    b.paragraph(hint, 12, tk.MUTED)
    if any(not m.get("images", True) for m in models) and any(m.get("images") for m in models):
        no_img = ", ".join(m["name"] for m in models if not m.get("images"))
        b.gap(2)
        b.paragraph(iface_("{models} is text-only (no viewport screenshots).", models=no_img), 12, tk.MUTED)
