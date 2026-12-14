# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Category grouping, jump navigation, and Media Studio capability labels for the AI Providers page."""

from .provider_registry import GENAI, PROVIDER_NAMES, is_mcp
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
