# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The composer's + menu as one registry: every place Angelo's chat bar leads to (1.0.5). No Blender here.

The chat input bar is Angelo's main navigation, in Director and in Manual (maintainer, 1.0.5): from its + button a
person reaches attachments, Media Studio, Generation Flows, the base meshes and every later feature. A feature adds a
``Feature`` with ``register`` instead of a button somewhere else; ``chat_add_menu`` draws whatever is registered.

A feature is either one row that runs an operator (Media Studio), or a **group** whose rows (``children``) the menu
shows as a page of their own (Generation Flows, the base meshes): a group never opens inside the list, so no group, open
or long (21 base meshes, every saved flow), can push another feature out of view (1.0.8; inline groups remembered
open across launches left 6 of 19 features in view). ``placement`` says where the launcher draws a feature: a tile in
the grid, beside the search field (``bar``: Attach) or as a text button in the footer (Report a bug).
``TOP_LEVEL`` names the features Angelo ships; host tests check each is registered by its module and is in view, with
no scrolling, at the common laptop sizes in every language (``chat_add_layout``).

Row dicts (drawn by ``chat_add_menu``): ``kind`` ``section`` / ``note`` / ``toggle`` / ``row`` / ``group``;
``action`` ``popup_add_open`` (run ``operator`` with ``properties``), ``popup_add_group`` (open or close ``value``),
or a feature's own (``popup_add_attach``, ``popup_add_pick``, ``popup_add_fit``, ``popup_add_choose``: a tool
with one option, chosen in one click); ``label`` / ``subtitle`` are ``n_``
constants or (template, fields) pairs, translated where drawn, except a label whose ``translate`` is False (a
flow's or an asset's name); ``glyph`` names the tile; ``depth`` 1 for a group's rows.
"""

from dataclasses import dataclass, field

from .ui_text import n_

# The features Angelo ships, in menu order. A module that adds one registers it at its own register(); a feature
# from another branch adds its id here with its registration (test_native_chat_destinations checks both).
TOP_LEVEL = ("attach", "goal", "markup", "plan", "learn", "media_studio", "photo_to_3d", "library", "video_tools", "flows", "render_engine", "render_tools",
             "workflows", "scatter", "base_mesh", "rig", "model", "inspect", "web_export", "web_preview",
             "godot_link", "apps_settings", "context_folder", "rules", "report_bug", "request_feature")
# Features drawn inside a built-in group rather than as rows of their own (1.0.8: six Create rows for video and
# rendering pushed the base meshes and Workflows below the fold). A member whose group is not registered is drawn at
# the top level, so a feature is never hidden; a built-in group with no member yet is left out.
# 2.1.0 (coordinator ruling, 2026-11-15): the top level was full at 1280 x 800 (ROW_BUDGET) while five lanes added
# tools, so the four inspection tools became one Inspect tile and modelling tools share one Model tile. A lane maps
# its own tool into a group here, alongside the tool; it never takes a new tile while the grid is at its budget.
VIDEO_GROUP, RENDER_GROUP, INSPECT_GROUP, MODEL_GROUP = "video_tools", "render_tools", "inspect", "model"
RIG_GROUP = "rig"   # 2.1.0 (v210-features, 2026-11-18): hands and the rigging tools share the hands tile's place.
GROUPS = (VIDEO_GROUP, RENDER_GROUP, INSPECT_GROUP, MODEL_GROUP, RIG_GROUP)
PARENTS = {
    "video": VIDEO_GROUP, "shot_to_video": VIDEO_GROUP, "shot_motion": VIDEO_GROUP,
    "ai_render": RENDER_GROUP, "render_region": RENDER_GROUP, "bake_maps": RENDER_GROUP,
    "camera_look": RENDER_GROUP, "camera_autofocus": RENDER_GROUP, "camera_autofocus_bake": RENDER_GROUP,
    "sky": RENDER_GROUP, "light_place": RENDER_GROUP, "light_list": RENDER_GROUP, "anime_toolkit": RENDER_GROUP, "takes": RENDER_GROUP, "blockout_video": RENDER_GROUP, "openpbr_fx": RENDER_GROUP, "light_mixer": RENDER_GROUP, "v30_pipeline": RENDER_GROUP, "agent_macros": RENDER_GROUP,
    "select_through": INSPECT_GROUP, "tension_map": INSPECT_GROUP, "uv_checker": INSPECT_GROUP,
    "uv_inspect": INSPECT_GROUP, "engine_skeleton": INSPECT_GROUP, "engine_export": INSPECT_GROUP,
    "vrm_export": INSPECT_GROUP, "game_dev": INSPECT_GROUP, "project_folder": INSPECT_GROUP, "lasso_target": INSPECT_GROUP,
    "splat_mesh": MODEL_GROUP, "collision_hulls": MODEL_GROUP, "retopology": MODEL_GROUP,
    "shape_cut": MODEL_GROUP, "bevel_edit": MODEL_GROUP, "insert_detail": MODEL_GROUP,
    "uv_layout": MODEL_GROUP, "detail_kit": MODEL_GROUP, "decals": MODEL_GROUP,
    "helpers": MODEL_GROUP, "pixel_art": MODEL_GROUP, "stylized_hair": MODEL_GROUP, "hair_card_studio": MODEL_GROUP, "ref_sandbox": MODEL_GROUP, "garment_studio": MODEL_GROUP, "char_conform": MODEL_GROUP, "char_precision": MODEL_GROUP, "volume_array": MODEL_GROUP, "shelves_migrator": MODEL_GROUP,
    "pbr_paint": MODEL_GROUP, "image_to_pbr": MODEL_GROUP, "char_studio": MODEL_GROUP, "fracture_damage": MODEL_GROUP, "mograph_fields": MODEL_GROUP, "pro_scene": MODEL_GROUP, "v27_physics": MODEL_GROUP, "v30_fluids": MODEL_GROUP, "foliage_studio": MODEL_GROUP, "jewelry_studio": MODEL_GROUP, "arch_cad": MODEL_GROUP,
    "hands": RIG_GROUP, "rig_auto": RIG_GROUP, "rig_pose_body": RIG_GROUP, "rig_retarget": RIG_GROUP,
    "rig_game_rig": RIG_GROUP, "rig_root_motion": RIG_GROUP, "rig_clips": RIG_GROUP,
    "rig_ik_controls": RIG_GROUP, "rig_ik_fk": RIG_GROUP, "rig_twist": RIG_GROUP,
    "ai_motion": RIG_GROUP, "ai_inbetween": RIG_GROUP, "motion_combo": RIG_GROUP,
    "face_expressions": RIG_GROUP, "face_controls": RIG_GROUP, "face_capture": RIG_GROUP, "face_live": RIG_GROUP, "face_eye_motion": RIG_GROUP,
    "hand_grab": RIG_GROUP, "hand_motion_library": RIG_GROUP, "shape_keys": RIG_GROUP, "cloth_refit": RIG_GROUP, "rig_transfer": RIG_GROUP, "rig_flesh": RIG_GROUP, "anim_layers": RIG_GROUP, "animator_pack": RIG_GROUP,
    "skin_voxel": RIG_GROUP, "v27_char": RIG_GROUP,
}
# The most rows of grid tiles the top level shows without scrolling at a 1280 x 800 screen in every language
# (test_native_chat_add_layout keeps it exact). Rows, not tiles: the grid has two columns, so a tile joining a section
# with an odd count fills its half-row for free. A tool past it goes into a group.
ROW_BUDGET = 9
# Every feature Angelo ships, whether it is a row of its own or a group's member.
SHIPPED = TOP_LEVEL + tuple(PARENTS)

ATTACH = n_("Attach")
CREATE = n_("Create")
TOOLS = n_("Tools")   # The heading over the Model and Inspect groups (2.1.0).
START_FROM = n_("Start from")
PLACEMENTS = ("grid", "bar", "footer")
# The first surface a row's click reaches (it runs INVOKE_DEFAULT), declared by every Angelo row (``Feature.opens``,
# ``leaf(opens=)``) so the paths Angelo tells people are checked against it (test_native_feature_reach_paths): "card"
# (an Angelo card or overlay: card_host, the library, the rules sheet), "dialog" (a popup that asks first: a props
# dialog or popup menu), "files" (a file or folder browser), "tool" (a modal tool in the view), "window" (a window or
# workspace: Media Studio, a flow, Preferences, the render window), "sidebar" (an editor's sidebar tab), "web" (a page
# in the system browser) or "done" (the click does or starts the job, and reports). A state-dependent row declares the
# tuple of them; a group's click shows its page: "". "" on a row means undeclared: accepted at run time (an add-on
# outside Angelo), refused for Angelo's own rows by the host test, which reads every call.
OPENS = ("card", "dialog", "files", "tool", "window", "sidebar", "web", "done")


def valid_opens(opens, group=False):
    """Whether ``opens`` is a valid declaration: a group's "", a row's "", one of OPENS, or a tuple of distinct ones."""
    if group or opens == "":
        return opens == ""
    if isinstance(opens, tuple):
        return len(opens) > 1 and len(set(opens)) == len(opens) and all(kind in OPENS for kind in opens)
    return opens in OPENS


@dataclass(frozen=True)
class Feature:
    id: str
    title: str                 # n_: what the row says.
    why: str = ""              # n_: what the person gets, one line.
    glyph: str = "dot"         # The tile drawn beside it (chat_add_menu.draw_glyph).
    order: int = 100           # Menu position; built-ins use 0-40.
    section: str = ""          # n_: a heading drawn above it when it differs from the previous feature's.
    operator: str = ""         # A single row: the operator its click runs (INVOKE_DEFAULT) ...
    properties: tuple = ()     # ... with these ((name, value), ...).
    action: str = ""           # Or a feature-owned action instead of an operator (attach).
    children: object = None    # A group: callable(chosen, fit_target) -> its rows while open.
    lead_only: bool = False    # A tool performed at Send on Angelo's own scene: never offered in a worker's chat.
    placement: str = "grid"    # Where the launcher draws it: a grid tile, beside search ("bar") or in the footer.
    owner: str = field(default="", compare=False)   # The registering module, for the coverage test.
    opens: object = ""         # A row: its click's first surface (OPENS, or a tuple when it depends). A group: "".
    keywords: tuple = ()       # Optional extra search keywords for the + menu launcher.


_features = {}


def register(feature):
    """Add or replace ``feature`` (by id)."""
    if not feature.id or (feature.children is None) == (not (feature.operator or feature.action)):
        raise ValueError("A feature is one row with an operator or action, or a group with children")
    if feature.placement not in PLACEMENTS or (feature.placement != "grid" and feature.children is not None):
        raise ValueError("A group is a grid tile; a feature is placed in the grid, the bar or the footer")
    if not valid_opens(feature.opens, group=feature.children is not None):
        raise ValueError("A row opens one of %s (or a tuple of them); a group opens its page" % (OPENS,))
    _features[feature.id] = feature


def unregister(feature_id):
    _features.pop(feature_id, None)


def features():
    return sorted(_features.values(), key=lambda item: (item.order, item.id))


def feature(feature_id):
    return _features.get(feature_id)


def _row(item):
    return {"kind": "row", "action": item.action or "popup_add_open", "value": item.id, "label": item.title,
            "subtitle": item.why, "glyph": item.glyph, "feature": item.id, "operator": item.operator,
            "properties": item.properties, "placement": item.placement, "opens": item.opens,
            "keywords": item.keywords}


def _offered(item, worker):
    return not (worker and item.lead_only)


def members(group_id, worker=False):
    """The registered features drawn inside ``group_id`` (PARENTS), in menu order."""
    return [item for item in features() if PARENTS.get(item.id) == group_id and _offered(item, worker)]


def _members_of(group_id):
    return lambda chosen, fit_target, worker=False: [_row(item) for item in members(group_id, worker)]


def shown(worker=False):
    """The ``TOP_LEVEL`` ids the menu offers at its top level, in its order: a built-in group with no member to offer
    is left out, as ``entries`` leaves it out. What a check of the top level in view expects (never ``TOP_LEVEL``
    itself: test_native_chat_destinations)."""
    return tuple(feature_id for feature_id in TOP_LEVEL
                 if not (feature_id in GROUPS and not members(feature_id, worker)))


# The composer's toolbar controls a chat too narrow for them folds away (chat_composer.footer_fit), in the order they
# fold, as rows at the top of the menu: each opens what its toolbar control opens, its line naming the current choice
# (2.2.0, uiux CW-6: at 1024 x 700 and Resolution Scale 2 the model chip covered + and the approval control).
THIS_CHAT = n_("This chat")
FOLDED = {"approval": n_("Approvals"), "voice": n_("Voice"), "model": n_("AI Model"),
          "send": n_("Send")}   # A turn's typed message, where its arrow has no room beside Stop (review C-S1).
FOLD_PREFIX = "composer_"


def folded_rows(folded, send_value=None):
    """Folded toolbar rows carry the value their toolbar action would have had on this draw."""
    return [{"kind": "row", "action": "popup_add_composer", "label": FOLDED[control],
             "value": (control, send_value) if control == "send" and send_value is not None else control,
             "subtitle": shown, "shown_subtitle": True, "glyph": FOLD_PREFIX + control, "feature": FOLD_PREFIX + control,
             "operator": "", "properties": (), "placement": "grid", "section": THIS_CHAT, "lead": True,
             "value_line": True}
            for control, shown in folded if control in FOLDED]


def entries(worker=False, folded=(), *, send_value=None):
    """The menu's top level, in order: one dict per feature (a row, or a ``group`` whose rows ``group_rows`` gives),
    each with the ``section`` heading it is drawn under (a feature with none stays under the one before it). A
    worker's chat (``worker``) works on its worker's document, so it is offered no ``lead_only`` tool: Send would not
    run it. A built-in group with no member to offer is left out; a member whose group is not registered is a row of
    its own, so no feature is ever hidden. The composer's ``folded`` controls come first (``folded_rows``)."""
    found, section = folded_rows(folded, send_value), ""
    for item in features():
        if not _offered(item, worker) or PARENTS.get(item.id) in _features:
            continue
        if item.id in GROUPS and not members(item.id, worker):
            continue
        if item.placement == "grid":   # Only the grid's headings carry over: the bar and footer have none.
            section = item.section or section
        if item.children is None:
            found.append(dict(_row(item), section=section if item.placement == "grid" else item.section))
        else:
            found.append({"kind": "group", "action": "popup_add_group", "value": item.id, "label": item.title,
                          "subtitle": item.why, "glyph": item.glyph, "feature": item.id, "section": section,
                          "placement": "grid"})
    return found


# A section the top level shows as one tile (chat_add_layout.fit: a window too small for its tiles) opens as a page
# whose id is this prefix and the section's name; its rows are the section's own tiles.
SECTION_PAGE = "section:"
MORE_PAGE = "more"   # The footer's links folded into one (chat_add_layout.fit): its page lists them.
MORE, MORE_TITLE = n_("More…"), n_("More")


def section_page(section):
    return SECTION_PAGE + section


def section_rows(page, worker=False, folded=()):
    """A collapsed section's page: its tiles as rows (a group's row opens that group's page); the More page: the
    footer's links."""
    if page == MORE_PAGE:
        return [dict(entry, open=False) for entry in entries(worker, folded) if entry.get("placement") == "footer"]
    section = page[len(SECTION_PAGE):]   # A grid section's tiles, or the bar's buttons (Attach) when it is a tile.
    return [dict(entry, open=False) for entry in entries(worker, folded)
            if entry.get("placement", "grid") != "footer" and entry["section"] == section]


def page_title(page):
    """The page's heading: its group's title, or a collapsed section's name (``n_`` constants, translated where drawn)."""
    if page.startswith(SECTION_PAGE):
        return page[len(SECTION_PAGE):]
    if page == MORE_PAGE:
        return MORE_TITLE
    item = _features.get(page)
    return item.title if item else ""


def group_rows(group_id, chosen=(), fit_target="", worker=False, folded=()):
    """The rows of one group's page (``children``), each knowing its feature: a built-in group's members are features
    of their own, any other group's rows belong to the group; a collapsed section's are its tiles."""
    if group_id.startswith(SECTION_PAGE) or group_id == MORE_PAGE:
        return section_rows(group_id, worker, folded)
    item = _features.get(group_id)
    if item is None or item.children is None or not _offered(item, worker):
        return []
    if group_id in GROUPS:
        return [dict(row, feature=row.get("feature", group_id)) for row in item.children(chosen, fit_target, worker)]
    return [dict(row, feature=group_id) for row in item.children(chosen, fit_target)]


def menu_rows(chosen=(), fit_target="", open_groups=(), worker=False):
    """Every registered feature's rows top to bottom, a section heading where it changes, and a group's rows after it
    while ``open_groups`` has it: the whole menu as one list, which search reads (every group open). The launcher
    draws the top level (``entries``) and each group as a page of its own (``group_rows``)."""
    rows, section = [], None
    for entry in entries(worker):
        if entry["section"] and entry["section"] != section:
            rows.append({"kind": "section", "label": entry["section"]})
            section = entry["section"]
        if entry["kind"] != "group":
            rows.append(entry)
            continue
        rows.append(dict(entry, open=entry["value"] in open_groups))
        if entry["value"] in open_groups:
            rows += [dict(row, depth=1) for row in group_rows(entry["value"], chosen, fit_target, worker)]
    return rows


# The built-in groups (PARENTS), registered with the registry itself.
register(Feature("video_tools", n_("Video"), n_("Generate a clip, or make one from a camera's shot or move"),
                 glyph="video", order=15, section=CREATE, children=_members_of(VIDEO_GROUP), owner="chat_destinations"))
register(Feature("render_tools", n_("Render"),
                 n_("AI render, light mixer & gobos, takes & overrides, maps, sky and camera look"),
                 glyph="render_tools", order=22, section=CREATE, children=_members_of(RENDER_GROUP),
                 owner="chat_destinations"))
register(Feature("rig", n_("Rig"),
                 n_("Auto-rig, rig transfer, hands, animator pack, motion trails, clothing refit, IK and flesh"), glyph="rig_tools",
                 order=45, children=_members_of(RIG_GROUP), owner="chat_destinations"))   # Where hands was.
register(Feature("model", n_("Model"),
                 n_("Garment studio, precision retopo, volume & array, custom shelves, UVs and cuts"),
                 glyph="model_tools",
                 order=46, section=TOOLS, children=_members_of(MODEL_GROUP), owner="chat_destinations"))
register(Feature("inspect", n_("Inspect"),
                 n_("Select through, see stretch, check UVs, check or export for a game engine"),
                 glyph="inspect_tools", order=48, section=TOOLS, children=_members_of(INSPECT_GROUP),
                 owner="chat_destinations"))


def leaf(feature_id, row_id, title, subtitle="", glyph="dot", operator="", properties=(), translate=True, opens=""):
    """A group's row running an operator (a flow, a template); ``row_id`` unique in the menu; ``opens`` as a Feature's."""
    if not valid_opens(opens):
        raise ValueError("A row opens one of %s (or a tuple of them)" % (OPENS,))
    return {"kind": "row", "action": "popup_add_open", "value": row_id, "label": title, "subtitle": subtitle,
            "glyph": glyph, "operator": operator, "properties": tuple(properties), "translate": translate,
            "feature": feature_id, "opens": opens}


def _attach_feature():
    return Feature("attach", n_("Image or file…"), n_("Show the agent a reference picture or model"), glyph="attach",
                   order=0, section=ATTACH, action="popup_add_attach", placement="bar", owner="chat_destinations",
                   opens="files")


def _base_mesh_feature():
    from . import chosen_tools
    item = chosen_tools.tool("base_mesh")
    return Feature("base_mesh", n_("Base meshes"), item.why, glyph="base_mesh", order=40, section=START_FROM,
                   children=chosen_tools.base_mesh_rows, lead_only=True, owner="chosen_tools")


def _hands_feature():
    from . import chosen_tools
    item = chosen_tools.tool("hands")
    return Feature("hands", item.title, item.why, glyph="hand", order=45, action="popup_add_choose",
                   lead_only=True, owner="chosen_tools", opens="done")


# Apps and settings (1.0.10): connecting an AI app to Angelo, team sign-in and the snapshot settings were reachable
# only from Preferences, the status bar and the chat header's settings menu. One Share tile (it fills Share's empty
# half-row, so the menu grows by nothing) opens their rows; each row shows the state its click changes.
APPS_SETTINGS = n_("Apps and settings")
APPS_SETTINGS_WHY = n_("Connect Claude Code or Codex, sign in to your team, and set AI providers, approvals and "
                       "snapshots")
CONNECT_APP = n_("Connect {app}")   # The AI Providers card's button.
CONNECT_APP_WHY = n_("{app} can then read and edit your scene; you approve its changes")
APP_CONNECTED = n_("{app} is connected")
APP_CONNECTED_WHY = n_("Disconnect it, or see the script files it may run, in AI Providers")
APP_MISSING_WHY = n_("Not found on this computer; AI Providers has its setup to copy")
TEAM_SIGN_IN = n_("Sign In to Angelo Team")   # The sign-in operator's own label (team_account_ui), word for word.
TEAM_SIGN_IN_WHY = n_("Use the AI providers and library your organization shares")
PROVIDERS = n_("AI Providers…")
PROVIDERS_WHY = n_("See what is connected, and change it")
APPROVAL_POLICY = n_("Approval policy…")   # The chat's Approval Policy menu (trusted_scripts_ui): its only way in.
APPROVAL_POLICY_WHY = n_("When the agent asks before changes, and whether this chat's scripts are trusted")
FORGET_CHANGES = n_("Forget Agent Changes in a Folder…")   # The operator's own label (agent_changes_forget).
# What the click does: the operator's own description, one string for every way in (a consent surface says what
# the action does, never the protection it lifts). Written out, not imported: this module stays bpy-free.
FORGET_CHANGES_DOES = n_("Load the code in a folder you choose as your own again: Angelo forgets which of its files "
                         "agent scripts wrote, moved or linked. Only your own click can do this")
SNAPSHOT_SETTINGS = n_("Snapshot settings…")
SNAPSHOT_SETTINGS_WHY = n_("Choose when snapshots are taken and how much disk space they may use")
SNAPSHOT_REVIEW = n_("Remove old snapshots…")
SNAPSHOT_REVIEW_WHY = n_("See which snapshots your limits would remove; nothing goes until you confirm")
CONTINUE_NEW_CHAT = n_("Continue in new chat")
CONTINUE_NEW_CHAT_WHY = n_("Start a fresh chat on the open file carrying a summary of this chat")
CONNECTED_APPS = ("claude_code", "codex")   # The apps Angelo sets up itself (external_ui.OFFERED).
_registry_seen = {}   # The apps' states (``_app_states``), kept between draws.
_INSTALL_CHECK = 2.0


def _team_sign_in_label():
    """The team sign-in row's label while the person is signed out of their Angelo team, the one state its sign-in
    button is offered in (not while signed in, waiting for the browser, restoring or offline), else "". Unlike the
    status bar, which shows no team item on a first launch, the + menu offers it then too: the + menu is where every
    feature is found. After an end the same account can't come back from, it offers another (audit TS-3)."""
    try:
        from . import team_account_ui, team_connections
        from .team_view import SIGNED_OUT
    except ImportError:   # Outside Blender (host tests): no team account.
        return ""
    account = team_account_ui.account()
    view = account.view() if account is not None else None
    if view is None or view.status != SIGNED_OUT:
        return ""
    return team_connections.SIGN_IN_OTHER if team_connections.other_account(view) else TEAM_SIGN_IN


def _app_states(now=None):
    """{app: (state, last result)} for ``CONNECTED_APPS`` as the AI Providers card reads them: ``"connected"`` (in
    the app registry), ``"found"`` (installed, so Connect can set it up) or ``"missing"`` (the card offers its setup
    to copy instead); the result is the card's last Connect/Disconnect line, ``(ok, template, fields)``, or None.
    Presentation only: actions re-admit their own connection state. A settled file witness may be reused until
    the next install poll; coarse/racy witnesses are read afresh without waiting on the UI thread."""
    try:
        import os
        import sys
        import time
        from . import change_clock, external_setup, external_ui, ui
        from .external_clients import AppRegistry, DEFAULT_CLIENT
    except ImportError:   # Outside Blender (host tests): nothing is connected.
        return {app: ("found", None) for app in CONNECTED_APPS}
    now = time.monotonic() if now is None else now
    registry = AppRegistry(ui.state_directory())
    stat = None
    try:
        stat = os.stat(registry.path)
        key = change_clock.cache_key(stat, (str(registry.path), stat.st_dev, stat.st_ino,
                                           stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size), change=True)
    except OSError:
        key = (str(registry.path), None)
    polled = _registry_seen.get("when", -_INSTALL_CHECK)
    poll_due = now - polled >= _INSTALL_CHECK
    if _registry_seen.get("key") != key or poll_due:
        records = registry.load() if stat is not None else {}
        installed = {} if poll_due else dict(_registry_seen.get("installed", {}))
        states = {}
        for app in CONNECTED_APPS:
            if app not in installed:
                installed[app] = external_setup.installed(app)
            # Connected in Angelo but installed without Angelo's entry (copied before it was installed): its Connect
            # writes the entry (Copy setup break-it review S3), never "connected" for an app that can't reach Angelo.
            # An entry that starts another Angelo build's server reaches that build, so it is not connected here.
            reaches = installed[app] and external_setup.has_entry(app) and not external_setup.elsewhere(
                app, sys.executable, ui.state_directory(), DEFAULT_CLIENT[app])   # As external_ui._python().
            if DEFAULT_CLIENT[app] in records and (reaches or not installed[app]):
                states[app] = "connected"
            else:
                states[app] = "found" if installed[app] else "missing"
        _registry_seen.update(key=key, when=now if poll_due else polled, installed=installed, states=states)
    return {app: (_registry_seen["states"][app], external_ui.results.get(app)) for app in CONNECTED_APPS}


def _app_row(app, state, result):
    from .external_clients import APP_NAMES
    name = {"app": APP_NAMES[app]}
    failed = (result[1], result[2]) if result and not result[0] else None   # Why its settings were not changed.
    row_id, label = "connect_" + app, (CONNECT_APP, name)
    if state == "connected":   # Disconnecting, and the setup to copy after a failure, are on its card.
        return leaf("apps_settings", row_id, (APP_CONNECTED, name), failed or APP_CONNECTED_WHY, glyph="apps",
                    operator="angelo.settings", opens="window")
    if state == "missing":
        return leaf("apps_settings", row_id, label, APP_MISSING_WHY, glyph="apps", operator="angelo.settings",
                    opens="window")
    return leaf("apps_settings", row_id, label, failed or (CONNECT_APP_WHY, name), glyph="apps",   # Set up in the
                operator="angelo.external_app_connect", properties=(("app", app),), opens="done")    # background.


def _apps_settings_rows(chosen, fit_target, platform=None, states=None):
    """Connect Claude Code / Codex (or, once connected, where to disconnect), team sign-in while signed out, AI
    Providers (where each connection's details show), the chat's approval policy (and Trust scripts for this chat),
    Forget Agent Changes in a Folder, then the snapshot settings and their review."""
    if states is None:   # Every platform's (Windows connects over its named pipe since 2.2.0, external_cli.rst).
        states = _app_states()
    rows = [_app_row(app, *states[app]) for app in CONNECTED_APPS]
    team_sign_in = _team_sign_in_label()
    if team_sign_in:
        rows.append(leaf("apps_settings", "team_sign_in", team_sign_in, TEAM_SIGN_IN_WHY, glyph="team", opens="web",
                         operator="angelo.team_sign_in"))
    rows.append(leaf("apps_settings", "ai_providers", PROVIDERS, PROVIDERS_WHY, glyph="providers", opens="window",
                     operator="angelo.settings"))
    rows.append(leaf("apps_settings", "approval_policy", APPROVAL_POLICY, APPROVAL_POLICY_WHY, glyph="approval",
                     operator="angelo.approval_policy", opens="dialog"))   # Its popup menu.
    # Forget Agent Changes (a grant: the click on this row is the person's, grant_guard.clicked in chat_add_nav).
    rows.append(leaf("apps_settings", "forget_agent_changes", FORGET_CHANGES, FORGET_CHANGES_DOES, glyph="forget",
                     operator="angelo.forget_agent_changes", opens="files"))
    rows.append(leaf("apps_settings", "snapshot_settings", SNAPSHOT_SETTINGS, SNAPSHOT_SETTINGS_WHY, opens="dialog",
                     glyph="snapshot_settings", operator="angelo.checkpoint_settings"))
    rows.append(leaf("apps_settings", "snapshot_review", SNAPSHOT_REVIEW, SNAPSHOT_REVIEW_WHY, glyph="snapshot_review",
                     operator="angelo.checkpoint_retention", opens=("dialog", "done")))   # Nothing to remove: done.
    rows.append(leaf("apps_settings", "inherit_chat", CONTINUE_NEW_CHAT, CONTINUE_NEW_CHAT_WHY, glyph="inherit_chat",
                     operator="angelo.inherit_chat", opens="done"))
    return rows


def _goal_feature():
    """A goal Angelo holds across turns (goal_mode.rst): a chip in the composer, started by the message it goes with.
    Beside Attach (both are added to the message), so the grid gains no row in any language (chat_add_layout)."""
    return Feature("goal", n_("Goal", "Angelo"), n_("Keep going until it's done: measured after every turn"), glyph="goal",
                   order=1, section=ATTACH, action="popup_add_goal", placement="bar", lead_only=True,
                   owner="goal_loop", opens="done")


def _plan_feature():
    """Plan mode (plan_mode.rst): the chat researches and proposes approaches, read only, until the person's Go. Beside
    Attach and Goal (each shapes what the next message does), so the grid gains no row in any language."""
    from .planning_text import MENU_TITLE, MENU_WHY
    return Feature("plan", MENU_TITLE, MENU_WHY, glyph="plan", order=2, section=ATTACH, action="popup_add_plan",
                   placement="bar", lead_only=True, owner="planning_controls", opens="done")


def _apps_settings_feature():
    return Feature("apps_settings", APPS_SETTINGS, APPS_SETTINGS_WHY, glyph="app_settings", order=53, section=n_("Share"),
                   children=_apps_settings_rows, owner="chat_destinations")


def register_builtins():
    """The features this module, ``chosen_tools``, ``goal_loop`` and ``planning_controls`` own (Blender-free); the rest
    register from their modules."""
    register(_attach_feature())
    register(_base_mesh_feature())
    register(_goal_feature())
    register(_plan_feature())
    register(_hands_feature())
    register(_apps_settings_feature())


register_builtins()
