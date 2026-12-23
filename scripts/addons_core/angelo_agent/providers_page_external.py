# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The AI Providers page's "External AI apps (MCP)" card, as data (``providers_page_model`` draws it).

Angelo's own MCP server: the access switch (the CLI's) on top, then one row per
app Angelo sets up (Claude Code and Codex), each with a button that names the
app it connects. A connected app works through Angelo's agent: it sends it
messages, follows its progress and sees what it sees; approvals and Stop stay
the person's. Every string is translated here.
"""


from . import external_cli_reasons, external_setup, external_ui, managed_policy, third_party_mcp
from .display_text import Text, shown
from .external_app_names import reported_name
from .external_clients import APP_NAMES, AppRegistry, DEFAULT_CLIENT
from .ui_text import iface_, n_

APP_ORDER = ("claude_code", "codex", "claude_desktop", "cursor", "vscode",
             "deepseek_harness", "qwen_code", "minimax_code", "kimi_code")   # Then each other MCP app, then "other".
# Each other MCP app connected: the name it gives for itself (external_clients.reported), else numbered from 1; then
# the row that adds another (UI audit 2.2.0, MW-5: two rows both read "MCP app").
OTHER_NUMBERED = n_("MCP app {number}")
OTHER_ADD = n_("Other MCP app")
OTHER_APP = n_("Any other app that speaks MCP.")
# Said once, under the card's title, rather than on every row with a Copy setup (UI/UX audit 2.2.0, MP-4).
INTRO = n_("Angelo's own MCP server, so AI apps on this computer can work with Angelo's agent. Copy Setup connects an "
           "app in Angelo and copies what to paste into its MCP settings.")
# AllowAddOnServers false, said on this card (the managed notice's lock leads here; addon_server_notice too).
ADDONS_OFF = n_("Your organization doesn't allow add-ons to accept connections in Angelo, so Blender MCP add-ons and "
                "other bridges can't start their servers. Apps connected here aren't affected.")
# Each row's mark, drawn (app_marks.APP_STROKES): no two apps share one (UI/UX audit 2.2.0, MP-3).
APP_GLYPHS = {"claude_code": "app_prompt", "codex": "app_braces", "claude_desktop": "app_chat", "cursor": "app_pointer",
              "vscode": "app_code", "deepseek_harness": "app_deepseek", "qwen_code": "app_qwen",
              "minimax_code": "app_minimax", "kimi_code": "app_kimi", "other": "app_plug"}
# A generic app's record whose key went missing (Copy setup break-it r2, S5): its row stays, so it can be repaired.
KEY_MISSING = n_("Not connected: its key is missing. Copy Setup connects it again; what you pasted keeps working.")
# Actions providers_page_host.act runs: action -> operator. A row's value is "app" or "app/client".
# An app's entry left by another Angelo build or copy (external_setup.elsewhere): Connect points it here.
ELSEWHERE_CHIP = n_("Starts another Angelo")
ELSEWHERE = n_("{app}'s Angelo entry starts the MCP server in {where}. Connect {app} points it at this Angelo.")
# Angelo has the app's key, but the app isn't on the connection and its settings have no Angelo entry: it can't reach
# Angelo yet, so the row never says Connected beside Connect (UI/UX audit 2.2.0, MP-7).
NOT_SET_UP_CHIP = n_("Not set up in {app}")
# Another Angelo build has access for this user (external_host.holder): this one waits, never takes it.
HELD_CHIP, HELD_CHIP_UNKNOWN = n_("Waiting for Angelo {version}"), n_("Waiting for another Angelo")
# A state that keeps every app from reaching Angelo: a warning notice above the rows, saying why and what to do
# (UI audit 2.2.0, MW-9: it read as the first line of the description, under a switch still on).
BLOCKED = n_("Apps can't reach Angelo right now")
RETRYING = n_("Angelo keeps trying and connects by itself once it can. If another Angelo is open on this computer, "
              "quit it.")
ENVIRONMENT = n_("Remove that setting from the environment Angelo starts in, then restart Angelo.")
THIRD_PARTY_CHIP = n_("Third-party MCP")
THIRD_PARTY_LINE = n_("Runs raw Python outside Angelo's typed tools, Undo checkpoints, and recovery holds. "
                      "Disabling turns it off without deleting its files.")
SWITCH_CONNECT = n_("Disable & Connect {app}")
SWITCH_ENABLE = n_("Disable & Turn On Angelo MCP")
DISABLE_ADDON = n_("Disable")
ACTIONS = {"mcp_connect": "external_app_connect", "mcp_disconnect": "external_app_disconnect",
           "mcp_copy": "external_app_copy_setup",
           "mcp_disable_addon": "external_addon_disable",
           "mcp_switch_addon": "external_addon_switch"}


def _bind_addon_value(target, fingerprint):
    return f"{target}\n{fingerprint}" if fingerprint else target


def _split_addon_value(value):
    target, sep, fp = value.partition("\n")
    return target, (fp if sep else "")


def act(ops, action, value):
    if action == "mcp_disable_addon":
        module, fp = _split_addon_value(value)
        properties = {"module": module}
        if fp:
            properties["fingerprint"] = fp
        getattr(ops, ACTIONS[action])('EXEC_DEFAULT', **properties)
        return
    if action == "mcp_switch_addon":
        target, fp = _split_addon_value(value)
        module, _, app = target.rpartition("/") if "/" in target else (target, "", "")
        properties = {"module": module}
        if app:
            properties["app"] = app
        if fp:
            properties["fingerprint"] = fp
        getattr(ops, ACTIONS[action])('EXEC_DEFAULT', **properties)
        return
    forget_discovery()   # Connect, Copy Setup, or Disconnect changes what the file system would answer.
    app, _, client = value.partition("/")
    properties = {"app": app}
    if client:
        properties["client"] = client
    getattr(ops, ACTIONS[action])('EXEC_DEFAULT', **properties)


def _button(row, label, action, value, style, first=False):
    """At most one button per action on a row (break-it review S4): a second asks for its place and style."""
    row["buttons"] = [button for button in row["buttons"] if button[1] != action]
    row["buttons"].insert(0 if first else len(row["buttons"]), (label, action, value, style))


def _connected(row, client, value):
    row["chip"] = (iface_("Connected"), "teal", False)
    row["lines"].append(iface_("Works through Angelo's agent: sends it messages, follows its progress and sees "
                               "what it sees."))
    _button(row, iface_("Copy Setup"), "mcp_copy", value, "ghost")   # Copies again; no new key.
    _button(row, iface_("Disconnect"), "mcp_disconnect", value, "ghost")


def _result(row, key, value):
    """The last Connect/Disconnect's line: a success under the row's text, a failure as an alert in the error colour
    with Copy setup as its way out (UI audit 2.2.0: a failure read as more of the description)."""
    result = external_ui.line(key)
    if result:
        if external_ui.results[key][0]:
            row["lines"].append(result)
        else:
            row.setdefault("facts", []).append(("alert", result, "coral"))
            _button(row, iface_("Copy Setup"), "mcp_copy", value, "secondary", first=True)
    if key in external_ui._busy:
        row["chip"] = (iface_("Working…"), "muted", True)


def _live_clients():
    """Clients on Angelo's connection now (``ExternalHost.apps``, main thread); none while it isn't listening."""
    from . import external_host
    host = getattr(external_host, "_host", None)
    try:
        return set(host.apps()) if host is not None else set()
    except Exception:  # noqa: BLE001 - the card draws without it: an app then reads as its settings say.
        return set()


# A page build re-reads every app's install and settings: one found CLI costs tens of milliseconds on Windows (an npm
# search), and the page rebuilds at most every 50 ms while it is open, which made scrolling stutter. These answers can
# change outside Angelo too: keep them for at most five seconds, and refresh after setup work changes its busy/result
# state. Clearing only before an asynchronous Connect can cache the old settings while it runs.
DISCOVERY_SECONDS = 5.0
_discovery = {}


def _discovered(kind, app, function, *args):
    """``function(*args)``'s answer, reused for ``DISCOVERY_SECONDS`` (``forget_discovery`` drops it)."""
    import time
    now = time.monotonic()
    key = (kind, app, args)   # elsewhere depends on the interpreter, state directory and default client too.
    busy, result = app in external_ui._busy, external_ui.results.get(app)
    cached = _discovery.get(key)
    if cached is not None and now - cached[0] < DISCOVERY_SECONDS and cached[2] is function \
            and cached[3] == busy and cached[4] is result:
        return cached[1]
    value = function(*args)
    # Expired contexts must not accumulate when the person switches profiles or interpreters.
    for old_key, old in list(_discovery.items()):
        if now - old[0] >= DISCOVERY_SECONDS:
            del _discovery[old_key]
    # external_ui replaces a result on completion (success or failure), even if no build saw the app busy.
    _discovery[key] = (now, value, function, busy, result)
    return value


def forget_discovery():
    """The person acted on a row (Connect, Copy Setup, Disconnect): ask the file system again on the next build."""
    _discovery.clear()


def _installed(app):
    return _discovered("installed", app, external_setup.installed, app)


def _has_entry(app):
    return _discovered("entry", app, external_setup.has_entry, app)


def _elsewhere(app, state):
    return _discovered("elsewhere", app, external_setup.elsewhere, app, external_ui._python(), state,
                       DEFAULT_CLIENT[app])


def _app_rows(state, locked):
    """One row per app Angelo knows, one per other MCP app connected (each its own client), then one to add another.
    Connected means a record with a readable key (``snapshot``: break-it review S1)."""
    from .external_clients import reported
    from .external_copy import generic_clients, number
    registry = AppRegistry(state)
    connected = registry.snapshot()
    live = _live_clients()
    rows = []
    for app in APP_ORDER:
        name = APP_NAMES[app]   # Product names as written (Blender's catalogue has "Cursor": the 3D cursor).
        row = {"kind": "connection", "glyph": APP_GLYPHS[app], "name": name, "lines": [], "buttons": [], "app": app}
        where = (_elsewhere(app, state) if app in external_ui.OFFERED and _installed(app) else "")
        if DEFAULT_CLIENT[app] in connected:
            _connected(row, DEFAULT_CLIENT[app], app)
            if where:   # It would start another build's server: never "Connected" (2.0.1 internal test).
                row["chip"] = (iface_(ELSEWHERE_CHIP), "muted", False)
                row["lines"][-1:] = [iface_(ELSEWHERE, app=name, where=where)]
                _button(row, iface_("Connect {app}", app=name), "mcp_connect", app, "primary", first=True)
            elif DEFAULT_CLIENT[app] not in live and app in external_ui.OFFERED and _installed(app) \
                    and not _has_entry(app):
                # Copied before it was installed, or its settings lost the entry: Connect writes them (S3). An app on
                # the connection right now reached Angelo from wherever its setup was pasted: Connected, nothing to add.
                row["chip"] = (iface_(NOT_SET_UP_CHIP, app=name), "muted", False)
                row["lines"][-1:] = [iface_("Adds Angelo to {app}'s MCP settings for your user.", app=name)]
                _button(row, iface_("Connect {app}", app=name), "mcp_connect", app, "primary", first=True)
        elif app in external_ui.OFFERED and _installed(app):
            row["lines"].append(iface_(ELSEWHERE, app=name, where=where) if where else
                                iface_("Adds Angelo to {app}'s MCP settings for your user.", app=name))
            _button(row, iface_("Connect {app}", app=name), "mcp_connect", app, "primary")
        else:
            if app in external_ui.OFFERED:
                row["lines"].append(iface_("Not found on this computer."))
            _button(row, iface_("Copy Setup"), "mcp_copy", app, "ghost" if app in external_ui.OFFERED else "primary")
        _result(row, app, app)
        rows.append(row)
    for client in generic_clients(registry.load()):
        index = number(client)
        # Its own name, as written; one that reads as an app Angelo sets up says what it is (reported_name).
        name = reported_name(reported(state, client)) or iface_(OTHER_NUMBERED, number=index)
        row = {"kind": "connection", "glyph": APP_GLYPHS["other"], "name": name, "lines": [], "buttons": [],
               "app": "other"}
        if client in connected:
            _connected(row, client, "other/" + client)
        else:   # Its record without a readable key: Copy setup repairs this client, Disconnect removes it.
            row["lines"].append(iface_(KEY_MISSING))
            _button(row, iface_("Copy Setup"), "mcp_copy", "other/" + client, "primary")
            _button(row, iface_("Disconnect"), "mcp_disconnect", "other/" + client, "ghost")
        _result(row, client, "other/" + client)
        rows.append(row)
    name = iface_(OTHER_ADD)
    another = {"kind": "connection", "glyph": APP_GLYPHS["other"], "name": name, "buttons": [], "app": "other",
               "lines": [iface_(OTHER_APP)]}
    _button(another, iface_("Copy Setup"), "mcp_copy", "other", "primary")   # A new client for each app copied.
    rows.append(another)
    if locked:   # No app may connect: each row says so by its chip; one with a setup keeps Disconnect (MP-9).
        from .app_policy import refuse_row
        for row in rows:
            refuse_row(row)
    return one_primary(rows)


def _addon_ops():
    return getattr(external_ui, "third_party_mcp_ops", None) or external_ui


def _third_party_rows(app_rows, prefs, locked, kill_switch=False):
    """Quiet rows for active third-party Blender MCP add-ons (reads only the in-memory cache; zero I/O in draw)."""
    detected = third_party_mcp.cached_detected()
    if not detected:
        return []
    addon_ops = _addon_ops()
    can_connect = getattr(addon_ops, "cached_auto_connect", lambda _app: True)
    switch_blocked = locked or kill_switch
    target_app = "" if switch_blocked else next(
        (row["app"] for row in app_rows
         if row.get("app") in external_ui.OFFERED
         and row["app"] not in external_ui._busy
         and any(btn[1] == "mcp_connect" for btn in row.get("buttons", ()))
         and can_connect(row["app"])),
        "",
    )
    labels = third_party_mcp.display_labels(detected)
    busy_mods = getattr(addon_ops, "pending_modules", lambda: frozenset())()
    rows = []
    for addon in detected:
        fp = third_party_mcp.cached_fingerprint(addon.module) or ""
        disable_val = _bind_addon_value(addon.module, fp)
        pending = addon.module in busy_mods
        row = {"kind": "connection", "glyph": "app_plug", "dot": "amber", "name": labels.get(addon.module, addon.name),
               "chip": (iface_("Working…"), "muted", True) if pending else (iface_(THIRD_PARTY_CHIP), "amber", False),
               "lines": [iface_(THIRD_PARTY_LINE)], "buttons": []}
        if pending:
            pass   # Hide conflicting actions while a queued disable/switch is pending preflight or execution.
        elif switch_blocked:
            _button(row, iface_(DISABLE_ADDON), "mcp_disable_addon", disable_val, "secondary")
        elif target_app:
            _button(row, iface_(SWITCH_CONNECT, app=APP_NAMES[target_app]),
                    "mcp_switch_addon", _bind_addon_value(addon.module + "/" + target_app, fp), "primary")
            _button(row, iface_(DISABLE_ADDON), "mcp_disable_addon", disable_val, "ghost")
        elif not prefs.allow_local_cli:
            _button(row, iface_(SWITCH_ENABLE), "mcp_switch_addon", _bind_addon_value(addon.module + "/", fp), "primary")
            _button(row, iface_(DISABLE_ADDON), "mcp_disable_addon", disable_val, "ghost")
        else:
            _button(row, iface_(DISABLE_ADDON), "mcp_disable_addon", disable_val, "primary")
        error = _addon_ops().addon_error(addon.module)
        if error:
            row.setdefault("facts", []).append(("alert", error, "coral"))
        rows.append(row)
    return rows


def one_primary(rows):
    """At most one primary button on the card, the first; the others read as secondary (UI/UX audit 2.2.0, MP-4)."""
    seen = False
    for row in rows:
        buttons = []
        for label, action, value, style in row.get("buttons", ()):
            if style == "primary":
                style, seen = ("secondary" if seen else "primary"), True
            buttons.append((label, action, value, style))
        row["buttons"] = buttons
    return rows


def addon_row(policy):
    """AllowAddOnServers false, as a row of this card; None while add-on servers are allowed."""
    if policy.allow_add_on_servers:
        return None
    from .app_policy import MANAGED
    return {"kind": "connection", "glyph": "lock", "name": iface_("Add-ons that accept connections"), "buttons": [],
            "chip": (iface_(MANAGED), "managed", False),
            "lines": [shown(managed_policy.off_reason(policy, "allow_add_on_servers", ADDONS_OFF))]}


def section(ui, prefs, policy):
    from . import external_host
    (status, reason), holder = external_host.status_parts(), external_host.holder()
    locked = not policy.allow_local_cli_access or not policy.allow_external_apps
    if holder is not None:   # Another build has access: which, and what to do (never the raw English error).
        version, pid = holder
        status = iface_(HELD_CHIP, version=version) if version else iface_(HELD_CHIP_UNKNOWN)
    access = {"kind": "switch", "name": iface_("Allow apps on this computer to reach Angelo"),
              "chip": (iface_("Status: {status}", status=shown(status)),   # A Text reason translated too (MW-4).
                       "teal" if status.lower().startswith(("on", "listening", "running")) else "muted", False),
              "lines": [iface_("AI apps and coding agents running as you can work with Angelo's agent: they send it "
                               "messages, follow its progress and see what it sees, in their own chat. Approvals "
                               "stay yours; you can stop them and undo as in any chat. Turning this off "
                               "closes the connection.")],
              "on": prefs.allow_local_cli and not locked, "action": "toggle", "value": "allow_local_cli",
              "enabled": not locked,
              "facts": [("shield", iface_("Apps can never approve their own changes."), "muted"),
                        ("terminal", iface_("Private local connection with a key per app. No network port."), "muted")]}
    notices = [] if locked else _blocked(reason, holder)   # Locked, the card's lock line says it.
    if locked:
        name = "allow_local_cli_access" if not policy.allow_local_cli_access else "allow_external_apps"
        access["lock"] = shown(managed_policy.off_reason(policy, name, managed_policy.CLI_OFF))
        if managed_policy.can_sign_in_now(policy, name):   # The way out, on the lock line (MP-11): the page's own.
            from . import team_connections   # The account-aware label every team sign-in control uses.
            label = team_connections.sign_in_short(team_connections.current_view())
            access["buttons"] = [(iface_(label), "team_sign_in", "", "primary")]
    description = iface_(INTRO)
    addons = [row for row in (addon_row(policy),) if row is not None]
    from .app_policy import lock_rows   # ExternalApps and AllowExternalAppSteering, said on the rows they lock.
    app_rows = lock_rows(_app_rows(ui.state_directory(), locked), policy)
    kill_switch = bool(getattr(external_host, "kill_switch_reason", lambda: None)())
    no_apps_allowed = policy.external_app_kinds is not None and not policy.external_app_kinds
    third_party = _third_party_rows(app_rows, prefs, locked or no_apps_allowed, kill_switch=kill_switch)
    addon_ops = _addon_ops()
    detected_mods = {addon.module for addon in third_party_mcp.cached_detected()}
    connected_apps = {row["app"] for row in app_rows
                      if row.get("app") and isinstance(row.get("chip"), tuple) and len(row["chip"]) >= 2 and row["chip"][1] == "teal"}
    effective = getattr(addon_ops, "effective_error", None)
    recovered = getattr(addon_ops, "is_error_recovered", None)
    incomplete_tpl = getattr(addon_ops, "SWITCH_INCOMPLETE", None)
    errors_map = getattr(addon_ops, "addon_errors", {}) or {}
    orphan_errors = [
        line for mod, entry in list(errors_map.items())
        if mod not in detected_mods
        and (line := (effective(entry, prefs, connected_apps, active=False) if effective is not None
                      else ("" if (recovered(entry, prefs, connected_apps) if recovered is not None
                                   else (prefs.allow_local_cli and isinstance(entry, tuple) and entry and entry[0] == incomplete_tpl))
                            else addon_ops.addon_error(mod))))
    ]
    if orphan_errors:
        notices = list(notices) + [{"tone": "coral", "glyph": "alert",
                                    "title": iface_(THIRD_PARTY_CHIP), "lines": orphan_errors}]
    access_rows = lock_rows([access], policy)
    return {"title": iface_("External AI apps (MCP)"), "description": description, "id": "mcp_apps_card",
            "notices": notices,
            "rows": access_rows + one_primary(third_party + app_rows) + addons}


def _blocked(reason, holder):
    """The warning notice for a state that keeps apps out, else none: another Angelo holding the connection (what to
    quit), the listener unavailable (why, and that it retries by itself), stopped (turn access off and on) or turned
    off by the environment (what to remove). Why is never the operating system's own words (MW-4b)."""
    from . import external_host
    if holder is not None:
        version, pid = holder
        lines = [shown(external_cli_reasons.held_by(version, pid))]
    elif reason is None or managed_policy.is_off_reason(reason, managed_policy.CLI_OFF):   # The lock line says it.
        return []
    elif reason.template == external_host.UNAVAILABLE:
        inner = reason.fields.get("reason")
        lines = [shown(inner if isinstance(inner, Text) else Text(n_("Unavailable"))), shown(Text(RETRYING))]
    elif reason.template == external_host.DISABLED_BY:
        lines = [shown(reason), shown(Text(ENVIRONMENT))]
    else:   # Stopped: its sentence says to turn access off and on.
        lines = [shown(reason)]
    return [{"tone": "amber", "glyph": "alert", "title": shown(Text(BLOCKED)), "lines": lines}]   # One lookup path.
