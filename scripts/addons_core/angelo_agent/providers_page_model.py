# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The AI Providers page as data: every section, row, chip and action, read from the existing owners.

``build(ui)`` returns the model ``providers_page_layout.layout`` draws; every string is translated here
(``iface_`` / ``display_text.shown``), the provider's status line verbatim. ``readiness`` is the pure
status-to-chip table. Actions are ``(action, value)`` pairs that ``providers_page_host.act`` runs through
the same operators the stock page used.
"""

import sys

from . import gemini_subscription, managed_policy, providers_page_groups as page_groups
from .display_text import Text, shown
from .provider_registry import (CODING, GENAI, PROVIDER_NAMES, billing_label, enabled_in_feed, is_mcp, is_native_signin,
                                plan_terms, spec_for)
from .ui_text import iface_, join, n_, plural_
from .rna_fields import property_declarations

EDIT_TIP = n_("Edit this connection")   # Its icon-only buttons' tooltips (card_tips).
MORE_TIP = n_("More for this connection: refresh, sign in again, replace the key or remove it")
# RequireAskForEdits' lock on the Auto row (managed_policy.off_reason: to sign in while a team sign-in is awaited).
ASK_EVERY_CHAT = n_("Turned off by your organization. Every chat uses Ask before changes.")

_was_ready = set()   # Connection ids seen ready this session: a later "Not connected" reads as an expired sign-in.

TITLES = {CODING: n_("Coding agents"), GENAI: n_("Media generation")}
DESCRIPTIONS = {CODING: n_("Models that work in Angelo with you. Every connected account is a choice in the chat "
                           "and can be a collaborator."),
                GENAI: n_("Image, 3D and video providers used by Media Studio and Generation Flows")}
CLAUDE_ROUTE_TITLE = n_("Claude Code follows your administrator's network settings")
CLAUDE_ROUTE_LINE = n_("This computer's Claude Code policy sets {names}. On team connections Claude Code's traffic then "
                       "follows those settings instead of going only to your organization's gateway.")
FORGET_CHANGES = n_("Forget Agent Changes in a Folder…", "Operator")   # agent_changes_forget's operator label.
# What its Browse does: the operator's own description (chat_destinations.FORGET_CHANGES_DOES; bpy-free here too).
FORGET_CHANGES_DOES = n_("Load the code in a folder you choose as your own again: Angelo forgets which of its files "
                         "agent scripts wrote, moved or linked. Only your own click can do this")
DESCRIPTION_NO_COLLABORATORS = n_("Models that work in Angelo with you. Every connected account is a choice in the chat.")


def readiness(ready, status, group, was_ready=False, mode=None):
    """``(label, tone, spinner)`` for a connection's chip, from data the page already holds."""
    if ready:
        if group == CODING:
            return n_("Available in chat"), "teal", False
        return (n_("Connected (MCP)") if mode and is_mcp(mode) else n_("Key verified")), "teal", False
    low = status.lower()
    if "checking" in low or "signing in" in low or "verifying" in low or "complete sign-in" in low:
        return n_("Checking…"), "muted", True
    if "expired" in low or (was_ready and low.startswith("not connected")):
        return n_("Sign-in expired"), "amber", False
    if "rejected" in low or "invalid" in low or "unauthorized" in low or "401" in low:
        if mode and is_mcp(mode):
            return n_("Sign-in expired"), "amber", False
        return n_("Key rejected"), "coral", False
    if "credit" in low or "quota" in low or "balance" in low:
        return n_("Needs credits"), "amber", False
    if "approval" in low or "approve" in low:
        return n_("Needs approval"), "amber", False
    if "not verified" in low or "deferred" in low or "configured" in low:
        return n_("Not checked yet"), "muted", False
    return n_("Not connected"), "muted", False


def _fix(chip, record, ui):
    if record["mode"] == "opencode":
        return iface_("Configure…"), "connect_opencode", record["id"]
    label = chip[0]
    if label == n_("Sign-in expired") or (label == n_("Not connected") and is_native_signin(record["mode"])):
        return iface_("Sign in again"), "reconnect", record["id"]
    if label in {n_("Key rejected"), n_("Not connected")}:
        return iface_("Replace key…"), "edit", record["id"]
    return None


def _connection_row(ui, record, group):
    from . import saved_keys_ui
    ready = ui.connection_ready(record)
    status = shown(ui.connection_status(record))
    if ready:
        _was_ready.add(record["id"])
    label, tone, spin = readiness(ready, str(ui.connection_status(record)), group, record["id"] in _was_ready, record["mode"])
    facts = []
    if group == CODING:
        catalogs = ui.catalogs()
        models = catalogs.entries.get(record["id"], [])
        default = record.get("model") or ""
        name = next((m.get("name") for m in models if m.get("id") == default), default)
        facts.append(("model", iface_("{model} by default", model=name) if name else iface_("Runtime default"), "muted"))
        if models:
            facts.append(("list", iface_("1 model in chat") if len(models) == 1 else
                          iface_("{count} models in chat", count=len(models)), "muted"))
        cat_error = getattr(catalogs, "errors", {}).get(record["id"]) if ready else None
        if cat_error:
            facts.append(("alert", iface_("Models couldn't load: {error}", error=str(cat_error)[:140]), "amber"))
    storage = saved_keys_ui.storage_label(record, bool(ui._memory_keys.get(record["id"])))
    if storage:
        text = shown(storage)
        facts.append(("lock", text, "amber" if "memory" in str(storage).lower() or "fail" in str(storage).lower() else "muted"))
    result = ui._api_connections.results.get(record["id"])
    if result and result.balance is not None:
        currency = getattr(result, "currency", "")
        if currency == "USD":
            facts.append(("coins", iface_("${balance} available", balance=f"{result.balance:,.2f}"), "teal"))
        elif currency:
            facts.append(("coins", iface_("{currency} {balance} available", currency=currency,
                                          balance=f"{result.balance:,.2f}"), "teal"))
        else:
            facts.append(("coins", iface_("{balance} credits available", balance=f"{result.balance:,.0f}"
                                          if float(result.balance).is_integer() else format(result.balance, "g")), "teal"))
    terms = plan_terms(record["mode"])
    if terms:
        facts.append(("info", iface_(terms["note"]), "muted"))
    chip = (iface_(label), tone, spin)
    subtitle = (page_groups.media_status_line(record["provider"], status) if group == GENAI
                else iface_("{provider} · {status}", provider=PROVIDER_NAMES[record["provider"]], status=status))
    buttons = [(iface_("Configure…"), "connect_opencode", record["id"], "secondary")] if ready and record["mode"] == "opencode" else []
    if ready and group == CODING and getattr(ui.catalogs(), "errors", {}).get(record["id"]):
        buttons.append((iface_("Retry loading models"), "menu_check", record["id"], "secondary"))
    return {"kind": "connection", "tile": PROVIDER_NAMES[record["provider"]][:1].upper(), "dot": tone if tone != "muted" or not ready else "teal",
            "name": record["name"], "tag": iface_(billing_label(record["mode"])),
            "lines": [subtitle], "buttons": buttons,
            "facts": facts, "chip": chip, "fix": None if ready else _fix((label, tone), record, ui),
            "icons": ([] if spec_for(record["mode"]).get("connect_only") else [("pencil", "edit", record["id"], EDIT_TIP)])
            + [("more", "menu", record["id"], MORE_TIP)]}   # A Connect-only subscription has no form to edit.


def connect_rows(ui, store):
    """One row per subscription the chat's welcome card offers, with its words: Connect Claude / Connect ChatGPT /
    Connect Gemini, and any running or failed Connect flow's live status, Cancel button or refusal reason."""
    from . import first_run, native_suggestions
    statuses = ui._authentication.status
    offers = {o["mode"]: o for o in native_suggestions.connect_offers(store, statuses)}
    for mode, flow in page_groups.active_connect_flows().items():
        if (mode in first_run.CONNECT and mode not in offers
                and flow.get("phase") in {"checking", "signing_in", "loading", "failed"}
                and (flow.get("created") or not any(r["mode"] == mode and ui.connection_ready(r)
                                                    for r in store.records.values()))):
            offers[mode] = {"mode": mode, "signed_in": native_suggestions.signed_in(statuses.get(mode))}
    return [page_groups.connect_row(mode, offers[mode], first_run.CONNECT[mode])
            for mode in first_run.CONNECT if mode in offers]


def visible_records(ui, store):
    """The saved connections AI Providers shows (the canvas and its native fallback alike): a Gemini subscription only
    while the feed offers it (hiding saved ones too), and excluding temporary in-flight ``quick_connect`` records."""
    gemini_shown = enabled_in_feed(gemini_subscription.MODE, ui.state_directory())
    in_flight = page_groups.in_flight_record_ids()
    return [r for r in store.records.values()
            if r.get("id") not in in_flight and (gemini_shown or r["mode"] != gemini_subscription.MODE)]


def gemini_row(ui, policy, account):
    """The Gemini subscription's notice when it can't be connected here (``gemini_subscription.notice_reasons``):
    why, in one translated line each. None when the feed hides it, or when it can be connected (``connect_rows``
    offers Connect Gemini, or its connection has its own row)."""
    if not enabled_in_feed(gemini_subscription.MODE, ui.state_directory()):
        return None
    reasons = gemini_subscription.notice_reasons(policy, account.view() if account is not None else None,
                                                  gemini_subscription.installed())
    if not reasons:
        return None
    return {"kind": "connection", "glyph": "lock", "name": iface_(gemini_subscription.NAME),
            "chip": (iface_("Unavailable"), "muted", False), "lines": [iface_(reason) for reason in reasons]}


def _attention(ui, policy):
    from . import policy_deny_read, saved_keys_ui, version_carry_over
    notices = []
    rule_count, rule_sources = policy_deny_read.active_summary()
    sources_text = join([iface_(name) if name == "Angelo policy" else name for name in rule_sources], separator=", ")
    if policy.managed:
        from . import policy_notes
        lines = [shown(note) for note in policy_notes.organization(policy)]
        if not policy.allow_personal_connections:
            lines.append(shown(managed_policy.off_reason(policy, "allow_personal_connections", managed_policy.PERSONAL_OFF)))
        if rule_count:
            lines.append(plural_(rule_count, "{count} file access rule active ({sources}).",
                                 "{count} file access rules active ({sources}).", sources=sources_text))
        lines.append(shown(managed_policy.contact(policy)))
        locks = [label for flag, label in (
            (not policy.allow_auto_approval, iface_("Always allow scripts")),
            (policy.require_ask_for_edits, iface_("Auto · bounded edits")),
            (not (policy.allow_local_cli_access and policy.allow_external_apps and policy.allow_external_app_steering)
             or policy.external_app_kinds is not None, iface_("External AI apps")),
            (not policy.allow_add_on_servers, iface_("Add-ons that accept connections")),
            (not policy.allow_collaborators, iface_("Collaborators")),
            (not policy.allow_personal_connections, iface_("Personal connections")),
            (not policy.allow_personal_media_connections, iface_("Personal media connections")),
            (not policy.allow_voice, iface_("Voice")),
            (bool(policy.denied_read_folders) or "DeniedReadFolders" in policy.keys
             or "deniedReadFolders" in policy.organization_keys or rule_count > 0, iface_("File access rules"))) if flag]
        from . import team_account_ui
        # The policies the External AI apps card explains are buttons to it (providers_page_jump); the rest say where.
        jumps = {iface_("External AI apps"): "jump_external_apps", iface_("Add-ons that accept connections"):
                 "jump_external_apps"}
        notices.append({"title": shown(Text(team_account_ui.MANAGED)), "lines": lines, "locks": locks, "glyph": "lock",
                        "lock_actions": {label: jumps[label] for label in locks if label in jumps}})
    elif rule_count:
        notices.append({
            "title": iface_("File access rules are active"),
            "lines": [plural_(rule_count,
                              "{count} file access rule keeps Angelo out of protected folders ({sources}).",
                              "{count} file access rules keep Angelo out of protected folders ({sources}).",
                              sources=sources_text)],
            "locks": [iface_("File access rules")], "glyph": "lock"})
    from . import policy_notes
    for note in policy_notes.own_file(policy):   # The person's own policy file, managed policy or not (its sentence).
        notices.append({"title": shown(note), "lines": [], "glyph": "lock"})
    for title, notice in version_carry_over.attention_notices():
        notices.append({"title": iface_(title), "lines": [shown(notice)]})   # A Text keeps its fields.
    for problem in saved_keys_ui.notices():
        notices.append({"title": shown(problem), "lines": []})
    from . import claude_managed, connection_access
    routes = claude_managed.env_overrides() if connection_access._team().signed_in() else []
    if routes:   # The administrator's own Claude Code policy overrides the team fence (team_network).
        notices.append({"title": iface_(CLAUDE_ROUTE_TITLE), "lines": [iface_(CLAUDE_ROUTE_LINE, names=join(routes))],
                        "tone": "muted", "glyph": "info"})
    from . import agent_runtime
    if agent_runtime.override() is not None:
        notices.append({"title": iface_("Agent runtime override: ANGELO_AGENT_RUNTIME={value}", value=agent_runtime.override()),
                        "lines": [], "tone": "muted", "glyph": "info"})
    return notices


def _permissions(prefs, policy):
    def describe(name):
        prop = property_declarations(prefs.bl_rna)[name]
        return iface_(prop.name), sentence(iface_(prop.description))
    rows = []
    name, text = describe("helper_standing_consent")
    rows.append({"kind": "switch", "name": name, "lines": [text], "on": prefs.helper_standing_consent,
                 "action": "toggle", "value": "helper_standing_consent"})
    name, text = describe("always_allow_scripts")
    locked = not policy.allow_auto_approval
    from . import script_access   # The switch's text holds SENTENCE; its button opens the limits (script_limits).
    row = {"kind": "switch", "name": name, "lines": [text], "on": prefs.always_allow_scripts and not locked,
           "action": "toggle", "value": "always_allow_scripts", "enabled": not locked,
           "buttons": [(iface_(script_access.LINK), "script_limits", "", "ghost")]}
    if locked:
        row["lock"] = shown(managed_policy.off_reason(policy, "allow_auto_approval", managed_policy.AUTO_APPROVAL_OFF))
    elif prefs.always_allow_scripts:   # A consent from before 2.0.1 does not cover connected apps' chats yet.
        from . import always_allow
        row["warning"] = (iface_("On: scripts in Auto chats run without asking.") if always_allow.covers_external()
                          else iface_("On for Angelo's own chats. Connected apps' chats still ask until you press "
                                      "Always allow on one of their script cards."))
    rows.append(row)
    # Forget Agent Changes in a Folder (agent_changes_forget): its operator's label and what its click does; Browse
    # runs it in the press's grant scope (providers_page_host.act), as its Preferences button does.
    rows.append({"kind": "connection", "glyph": "info", "name": iface_(FORGET_CHANGES, "Operator"),
                 "lines": [iface_(FORGET_CHANGES_DOES)],
                 "buttons": [(iface_("Browse"), "forget_agent_changes", "", "ghost")]})
    if "strict_script_protection" in prefs.bl_rna.properties:   # Off by default: it can slow agent scripts (Ruling 17).
        name, text = describe("strict_script_protection")
        rows.append({"kind": "switch", "name": name, "lines": [text], "on": prefs.strict_script_protection,
                     "action": "toggle", "value": "strict_script_protection"})
    from . import providers_page_compute
    rows.extend(providers_page_compute.permission_rows(prefs, describe))
    if policy.require_ask_for_edits:   # Before a required team sign-in: to sign in (delta review S1).
        lock = shown(managed_policy.off_reason(policy, "require_ask_for_edits", ASK_EVERY_CHAT))
        rows.append({"kind": "switch", "name": iface_("Auto · bounded edits"), "on": False, "enabled": False,
                     "action": "noop", "value": "", "lock": lock})
    return {"title": iface_("Agent permissions"), "description": iface_("What the agent may do without asking you first."),
            "rows": rows}


def _background_jobs(prefs):
    """The ``job_desktop`` preferences (``job_desktop_prefs``): the computer kept awake, a long job's end announced."""
    from .job_desktop import PREFERENCES
    rows = []
    properties = getattr(getattr(prefs, "bl_rna", None), "properties", {})
    for value in PREFERENCES:
        prop = properties.get(value)
        if prop is None:   # Preferences without them (an older add-on build): no row rather than an error.
            continue
        rows.append({"kind": "switch", "name": iface_(prop.name), "lines": [sentence(iface_(prop.description))],
                     "on": bool(getattr(prefs, value)), "action": "toggle", "value": value})
    from . import project_folder
    rows.append(project_folder.preferences_row(prefs))
    override_path, blend_path = "", ""
    if "bpy" in sys.modules:
        try:
            from . import project_folder_ui
            override_path = project_folder_ui.active_override_path()
            blend_path = str(getattr(getattr(sys.modules["bpy"], "data", None), "filepath", "") or "")
        except Exception:  # noqa: BLE001
            pass
    rows.append(project_folder.project_override_row(override_path, blend_path=blend_path))
    return {"title": iface_("Background jobs"),
            "description": iface_("While a render, bake or export runs, also when you are away."), "rows": rows}


WORKER_CHOICES = (1, 2, 4, 8, 16)   # Workers at once beside Suggested; 16 is parallel_capability.MAX_WORKERS.


def _parallel_edit(prefs):
    """Whether this computer runs parallel edit (``parallel_capability``): how many workers at once, chosen by the person
    (``parallel_setting``: Suggested follows the machine) except in a forced launch, which keeps its own; or what it
    needs. Whenever parallel edit runs, the row after it sets where the Sessions panel stands (``providers_page_rail``)."""
    from . import parallel_access, parallel_capability
    machine = parallel_capability.current()
    row = {"kind": "connection", "glyph": "info", "lines": []}
    rows = [row]
    if parallel_access.enabled():
        row["name"] = plural_(parallel_access.worker_limit(), "Up to {count} worker agent at once on this computer.",
                              "Up to {count} worker agents at once on this computer.")
        if prefs is not None and parallel_access._forced() != "1":
            chosen = parallel_access.chosen()
            row["lines"], row["name"] = [row["name"]], iface_("Workers at once")
            if chosen > machine.workers:
                row["facts"] = [("alert", iface_("More than this computer suggests: other apps may slow down, or "
                                                 "workers may fail to start."), "amber")]
            offered = sorted(set(WORKER_CHOICES) | ({chosen} if chosen else set()))   # A stored 3 shows, chosen.
            row["choices"] = [(iface_("Suggested ({count})", count=machine.workers) if count == 0 else str(count),
                               "pref", ("parallel_workers", count), count == chosen)
                              for count in [0] + offered]
        if prefs is not None:   # Beside it, the Sessions panel's place: the person's, in a forced launch too.
            from . import providers_page_rail
            rows.append(providers_page_rail.row())
    elif machine.capable:
        row["name"] = iface_("Turned off for this launch (ANGELO_ENABLE_PARALLEL_AGENTS=0).")
    else:   # What this computer lacks, and only that.
        needs = {"gpu": iface_("a GPU"),
                 "memory": iface_("{memory} GB of memory", memory=parallel_capability.required_memory_gb()),
                 "cores": iface_("{cores} processor cores", cores=parallel_capability.MIN_CORES)}
        row["name"] = iface_("Parallel edit needs {what}, which this computer doesn't have.",
                             what=join([needs[name] for name in machine.missing], separator=", "))
    return {"title": iface_("Parallel edit"),
            "description": iface_("The agent can split a large job into parts that worker agents build at the same "
                                  "time, each shown live in the Sessions panel."),
            "rows": rows}


def _enhance(ui):
    from . import studio
    config = studio.library().enhancer
    missing = False
    if config["connection"] == "AUTO_GEMINI":
        name = iface_("Gemini · shared Nano Banana key")
    else:
        found = ui.find_connection(config["connection"])
        missing = found is None
        name = (found or {}).get("name", iface_("Reconnect selected account"))
    row = {"kind": "connection", "glyph": "spark", "name": name, "lines": [config["model"]],
           "facts": [("info", iface_("Prompt enhancement only. API keys stay in their existing connections."), "muted")],
           "buttons": [(iface_("Configure…"), "enhancer", "", "secondary")]}
    if missing: row["chip"] = (iface_("Account removed"), "amber", False)
    return {"title": iface_("AI Enhance"), "description": iface_("Rewrites image and 3D prompts for you to review before they are used."), "rows": [row]}


def build(ui, prefs):
    """The whole page. ``prefs`` is None when the add-on is disabled (one card with Enable)."""
    if prefs is None:
        return {"hero": {"title": iface_("AI Providers"), "purpose": iface_("Enable Angelo's agent to manage AI connections."),
                         "add": iface_("Enable"), "add_action": "enable"}, "sections": []}
    from . import team_account_ui
    policy = managed_policy.current()
    store = ui.connections()
    team = __import__(f"{__package__}.providers_page_team", fromlist=["model"]).model()
    # ONE rule for every personal coding-agent row (Connect offers, saved subscriptions and keys, the Gemini
    # notice): shown only while personal connections are allowed here; otherwise the Attention banner says why.
    from . import connection_access
    refusal = connection_access.personal_refusal_now()
    personal = refusal is None
    records = visible_records(ui, store)
    coding = [r for r in records if spec_for(r["mode"])["group"] == CODING]
    gemini = gemini_row(ui, policy, team_account_ui.account()) if personal else None
    coding_sections, media_sections = [], []
    from .providers_page_endpoints import section as endpoint_section   # The organization's own servers first.
    endpoints = endpoint_section()
    if endpoints:
        coding_sections.append(endpoints)
    from .providers_page_personal import section as personal_section
    from .providers_page_personal import locked as personal_locked
    # The person's own model servers count as coding connections; while a policy keeps them off, the section says so.
    own = personal_section() if personal else personal_locked(refusal) if refusal else None
    first_run = personal and not coding and not endpoints and not (own and own["rows"])
    if personal:
        suggestions = connect_rows(ui, store)
        if first_run:
            rows = suggestions + [{"kind": "connection", "glyph": "plus", "name": iface_("Use an API key"),
                                   "lines": [iface_("Anthropic, OpenAI, Gemini, Grok and more. API usage is billed to your API account.")],
                                   "buttons": [(iface_("Add a key…"), "add", CODING, "secondary")]}]
            coding_sections.append({"title": iface_("Get started"), "description": iface_("Connect an account to start chatting. "
                                    "Nothing is added until you choose."), "rows": rows})
        coding_rows = ([] if first_run else list(suggestions)) + [_connection_row(ui, r, CODING) for r in coding]
        if not any(record["mode"] == "opencode" for record in coding):
            coding_rows.append({"kind": "connection", "glyph": "spark", "name": iface_("OpenCode"),
                                "lines": [iface_("Use the models configured in your local OpenCode CLI.")],
                                "buttons": [(iface_("Connect OpenCode"), "connect_opencode", "", "primary")]})
        c_desc = DESCRIPTIONS[CODING] if policy.allow_collaborators else DESCRIPTION_NO_COLLABORATORS
        c_sec = {"title": iface_(TITLES[CODING]), "description": iface_(c_desc), "rows": coding_rows,
                 "add": (iface_("Add"), "add", CODING)}
        if not coding_rows and not (own and own["rows"]):
            c_sec["empty"] = iface_("No coding agent yet. Connect one above, or add an API key.")
        if gemini:
            coding_rows.append(gemini)
        coding_sections.append(c_sec)
        if own:   # The person's own model servers, beside their other coding connections.
            coding_sections.append(own)
        if connection_access.personal_media_allowed():
            media_pairs = [(r, _connection_row(ui, r, GENAI)) for r in records if spec_for(r["mode"])["group"] == GENAI]
            m_rows = page_groups.group_media_rows(media_pairs)
            m_sec = {"title": iface_(TITLES[GENAI]), "description": iface_(DESCRIPTIONS[GENAI]), "rows": m_rows,
                     "add": (iface_("Add"), "add", GENAI)}
            if not m_rows:
                m_sec["chips"] = [(iface_("Add a key for {service}", service=name), "add", GENAI)
                                  for name in ("Gemini", "Tripo", "Meshy")]
            media_sections.append(m_sec)
    elif own:
        coding_sections.append(own)
    media_sections.append(_enhance(ui))
    from . import fab_ui
    media_sections.append(fab_ui.preferences_section(prefs))
    from . import providers_page_compute
    agent_sections = [_permissions(prefs, policy), _background_jobs(prefs), _parallel_edit(prefs),
                      providers_page_compute.compute_server_section()]
    from . import providers_page_external
    ext_sections = [providers_page_external.section(ui, prefs, policy)]
    sections = (
        page_groups.tag_group(coding_sections, *page_groups.GROUP_CODING)
        + page_groups.tag_group(media_sections, *page_groups.GROUP_MEDIA)
        + page_groups.tag_group(agent_sections, *page_groups.GROUP_AGENT)
        + page_groups.tag_group(ext_sections, *page_groups.GROUP_EXTERNAL)
    )
    hero = {"title": iface_("AI Providers"), "banner": banner_ready(),
            "purpose": iface_("The accounts Angelo's agent works with. Each chat uses the one you choose, never a fallback.")}
    if personal:
        hero["add"] = iface_("Add connection")
        hero["add_style"] = "secondary" if first_run else "primary"
    return {"hero": hero, "nav": page_groups.nav_for(sections), "attention": _attention(ui, policy), "team": team,
            "sections": sections, "trust": iface_("Keys are never written to preferences, .blend files, logs or chats. Removing a connection erases its saved key, not your provider account.")}


def banner_ready():
    """The hero keeps the raven banner's place unless the art is missing (an undownloaded asset: the drawn mark).
    The page shows the welcome screen's picture while its input runs (``providers_page_host``): read then, outside
    drawing and with no image datablock (``brand_picture``), so nothing closes a dialog over Preferences, and let go
    when the page is left; the art is drawn as soon as it is read."""
    from . import welcome_screen
    return not welcome_screen.BANNER_PICTURE.failed


PAGE = "ai_providers_page"   # The page's name among the surfaces that show the banner (brand_picture.Picture.show).


def show_art(window):
    """The page's input started (outside drawing): read the art unless another surface holds it, and redraw the
    page once if its first draw went without it. Only here: no dialog is open over the page before its input runs,
    and a later catch-up redraw would close one (providers_page_host.draw_panel)."""
    from . import live_windows, providers_page_host, third_party_mcp, third_party_mcp_ops, welcome_screen
    before_addons = third_party_mcp.cached_detected()
    after_addons = third_party_mcp.refresh()
    addons_changed = after_addons != before_addons
    if after_addons: third_party_mcp_ops.refresh_auto_connect_later()
    if addons_changed: providers_page_host._model_cache[:] = [0.0, None]
    ui = ui_module()
    if ui is not None and enabled_in_feed(gemini_subscription.MODE, ui.state_directory()):
        # Off this thread (its search and signature check take time); the page's next draw shows the answer.
        gemini_subscription.refresh_installed_later(ui.state_directory(), ui.connection_directory())
    picture = welcome_screen.BANNER_PICTURE
    drawn = picture.ready
    picture.show(PAGE)
    if addons_changed or (picture.ready and not drawn):
        for area in live_windows.areas(window):
            if area.type == 'PREFERENCES':
                area.tag_redraw()


def art_settled():
    """The page's art is read and held while the page shows it, or is missing (the drawn mark stands in)."""
    from . import welcome_screen
    picture = welcome_screen.BANNER_PICTURE
    return picture.failed or (picture.ready and PAGE in picture.shown_by())


def hide_art():
    """The page was left (its input ended): its texture goes with the last surface that shows the art."""
    from . import welcome_screen
    welcome_screen.BANNER_PICTURE.hide(PAGE)


def sentence(text):
    """A property description (a Blender tooltip, no final stop) as a sentence on the page."""
    text = text.strip()
    return text if not text or text[-1] in ".!?…:" else text + "."


def ui_module():
    return sys.modules.get(f"{__package__}.ui")


def summary(model):
    """Closed page facts retained by the host for UI inspection; no connection objects or state mutation."""
    return {"sections": [s["title"] for s in model.get("sections", ())],
            "rows": [r.get("name") for s in model.get("sections", ()) for r in s.get("rows", ()) if r.get("kind") != "divider"],
            "chips": [r["chip"][0] for s in model.get("sections", ()) for r in s.get("rows", ()) if r.get("chip")],
            "team": (model.get("team") or {}).get("title"), "slim_team": bool((model.get("team") or {}).get("slim")),
            "attention": [n["title"] for n in model.get("attention", ())], "add": model["hero"].get("add")}
