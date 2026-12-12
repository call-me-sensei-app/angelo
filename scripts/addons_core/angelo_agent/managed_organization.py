# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The machine policy combined with an organization's app policy (``managed_policy``'s organization half).

``with_organization`` takes the stricter value of every switch; ``until_signed_in`` is that with the strictest
organization policy, for a required team sign-in with none known; ``with_kept_organization`` combines it with the
copy the window kept, for a process with no sign-in of its own. Re-exported by ``managed_policy``, which
``current`` combines with. Standard library only; no bpy, no text shown.
"""

from dataclasses import replace

ORG_FIELDS = {"allowPersonalConnections": "allow_personal_connections",
              "allowPersonalMediaConnections": "allow_personal_media_connections",
              "allowLocalCliAccess": "allow_local_cli_access",
              "allowAutoApproval": "allow_auto_approval", "allowVoice": "allow_voice", "allowCollaborators": "allow_collaborators",
              "allowExternalApps": "allow_external_apps", "allowExternalAppSteering": "allow_external_app_steering",
              "allowAddOnServers": "allow_add_on_servers"}
ORG_LISTS = {"externalApps": "external_app_kinds"}   # The apps both policies allow (app_policy.narrowest); absent: any.
ORG_REQUIREMENTS = {"requireAskForEdits": "require_ask_for_edits"}  # On when either policy requires it.


def strictest():
    from .team_org_policy import STRICTEST, org_policy   # Here, not at import: team_org_policy's chain reads this.
    return org_policy(STRICTEST)


def with_organization(policy, organization):
    """The stricter of the two for every switch; the machine's admin contact first.

    Only the machine policy pins where to sign in (ConsoleURL, GatewayURL,
    Organization, EmailDomains, RequireTeamSignIn) and adds TLS roots: the
    organization's policy arrives only after a sign-in it could not have chosen.
    """
    stricter = {name: getattr(policy, name) and organization.get(key, True) is True for key, name in ORG_FIELDS.items()}
    stricter.update({name: getattr(policy, name) or organization.get(key) is True
                     for key, name in ORG_REQUIREMENTS.items()})
    from .app_policy import narrowest
    stricter.update({name: narrowest(getattr(policy, name), organization.get(key)) for key, name in ORG_LISTS.items()})
    org_denied = organization.get("deniedReadFolders")
    if org_denied:
        stricter["denied_read_folders"] = tuple(dict.fromkeys((*policy.denied_read_folders, *org_denied)))
    problems = policy.problems
    if organization.get("deniedReadFoldersInvalid") and "DeniedReadFolders" not in problems:
        problems = (*problems, "DeniedReadFolders")
    restricted = frozenset(key for key, name in ORG_FIELDS.items() if not organization.get(key, True)) | frozenset(
        key for key in ORG_REQUIREMENTS if organization.get(key) is True) | frozenset(
        key for key in ORG_LISTS if organization.get(key) is not None) | frozenset(
        ("deniedReadFolders",) if org_denied or organization.get("deniedReadFoldersInvalid") else ())
    return replace(policy, **stricter, admin_contact=policy.admin_contact or organization.get("adminContact", ""),
                   scenario_project_id=organization.get("scenarioProjectId", "") or policy.scenario_project_id,
                   organization_keys=restricted, problems=problems)


def with_kept_organization(policy, directory, environ=None):
    """``policy`` made stricter by the organization policy the window kept (``team_org_policy.read_saved``, the
    console this computer uses), for a process with no sign-in of its own yet: AllowAddOnServers' startup arming and
    the MCP launcher's check before a hidden start. None kept under a required team sign-in counts as the strictest,
    as in ``current``."""
    from . import team_endpoints, team_org_policy
    try:
        console = team_endpoints.console_origin(environ, policy).url
    except ValueError:
        if policy.team_only:   # The window can't sign in there either: no copy of any console counts (delta N3).
            return until_signed_in(policy)
        console = None
    try:
        organization = team_org_policy.read_saved(directory, console)
    except OSError:
        organization = strictest()
    if organization is None and policy.team_only:
        return until_signed_in(policy)
    return with_organization(policy, organization) if organization else policy


def until_signed_in(policy):
    """Under a required team sign-in with no organization policy known: the strictest, noting the fields it changed
    from this computer's ``policy`` (``awaiting_sign_in``), so their refusals say to sign in (``off_reason``)."""
    combined = with_organization(policy, strictest())
    names = tuple(ORG_FIELDS.values()) + tuple(ORG_REQUIREMENTS.values()) + tuple(ORG_LISTS.values())
    return replace(combined, awaiting_sign_in=frozenset(
        name for name in names if getattr(combined, name) != getattr(policy, name)))
