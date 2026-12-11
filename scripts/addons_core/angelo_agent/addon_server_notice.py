# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The person's notice when ``AllowAddOnServers`` stops an add-on's server (UI/UX audit 2.2.0, MP-2).

The add-on itself gets ``PermissionError`` (``addon_servers``) and reports it its own way, often as a bare line in the
status bar. Angelo also says, in its own corner card: which add-on it was (the first enabled add-on whose code was on
the refused stack, else "An add-on"), what was blocked, that it is the organization's policy, whom to ask, and a
button to the policy on AI Providers. One card at a time; refusals while it shows only update it.

Main thread (``external_host.ExternalHost.follow_policy`` calls ``pump`` every tick: a length check while nothing was
refused and no card waits). Not in a background run. A layout change that takes the card's 3D view (Manual to
Director, for example) does not lose it: it waits (``retry_when_lost``) and shows again once the new layout has
settled (``app_notices.ready``), until the person closes it or presses Show Policy (UI/UX audit 2.2.0, MP-8).
"""

from .ui_text import iface_, n_

TITLE = n_("An add-on's server was blocked")
# What the add-on tried, then the policy as the reason its server didn't start (UI/UX audit 2.2.0, MP-10: "so" after
# the attempt made the attempt read as the cause).
BODY = n_("{addon} tried to accept connections from other programs. Your organization doesn't allow add-ons to do "
          "this in Angelo, so its server didn't start.")
# The same while it is only because a required team sign-in hasn't happened yet (delta review S3): sign in, not ask.
BODY_SIGN_IN = n_("{addon} tried to accept connections from other programs. Add-ons can do this in Angelo only once "
                  "you're signed in to your organization's Angelo team, so its server didn't start.")
SOMEONE = n_("An add-on")
SHOW = n_("Show Policy")
OWN = "angelo_agent"
KIND = "addon_server_refused"

shown = None   # (title, body) of the last card, for fixtures.
_card = None   # The card while it shows or waits to show again.


def addon_of(modules, enabled):
    """The enabled add-on (module name) whose code is in ``modules`` (innermost first), or None; never Angelo's."""
    for name in modules:
        parts = name.split(".")
        for size in (3, 1) if parts[0] == "bl_ext" else (1,):   # An extension is bl_ext.<repository>.<package>.
            candidate = ".".join(parts[:size])
            if candidate in enabled and candidate != OWN:
                return candidate
    return None


def text(modules, enabled, contact, sign_in=False):
    """``(title, body)``: which add-on, what was blocked, whose policy, whom to ask (``sign_in``: that signing in to
    the organization's team is what's missing, so no one to ask)."""
    module = addon_of(modules, enabled)
    if module is None:
        addon = iface_(SOMEONE)
    else:
        from .safe_start_notice import display_names
        addon = display_names([module])[0]
    if sign_in:
        return iface_(TITLE), iface_(BODY_SIGN_IN, addon=addon)
    contact = (contact or "").strip()
    return iface_(TITLE), iface_(BODY, addon=addon) + ("\n" + contact if contact else "")


def pump():
    """Show the card for the refusals made since the last tick, or again where a layout change took it (main
    thread)."""
    global shown, _card
    from .addon_servers import refusals
    if not refusals:
        if _card is not None:
            _follow()
        return
    import bpy
    batch = []
    while refusals:
        batch.append(refusals.popleft())
    if bpy.app.background:
        return
    from . import card_host, managed_policy
    from .display_text import shown as said
    enabled = set(bpy.context.preferences.addons.keys())
    policy = managed_policy.current()
    title, body = text(batch[-1], enabled, said(managed_policy.contact(policy)),
                       "allow_add_on_servers" in policy.awaiting_sign_in)
    buttons = [("show", iface_(SHOW), "secondary")]
    if managed_policy.can_sign_in_now(policy, "allow_add_on_servers"):   # Its way out (UI/UX audit MP-11).
        from . import team_connections   # The account-aware label every team sign-in control uses.
        label = team_connections.sign_in_label(team_connections.current_view())
        buttons.insert(0, ("sign_in", iface_(label), "primary"))
    if (card_host.is_active(KIND) and _card is not None and shown == (title, body)
            and getattr(_card, "buttons", None) == buttons):
        return
    shown = (title, body)
    _card = card_class()("alert", title, body, buttons=buttons, on_action=_act)
    card_host.request(_card)
    card_host.pump(lambda: True)


def card_class():
    """The notice's card class (``update_card.NoticeCard``, imported when a notice shows)."""
    from .update_card import NoticeCard

    class AddOnServerCard(NoticeCard):
        kind = KIND
        retry_when_lost = True   # Its 3D view gone (a layout change): shown again in the new layout, not dropped.
    return AddOnServerCard


def _follow():
    """The card's own tick: closed as lost when its area went away (``card_host.check_area``), shown again once the
    window has settled; forgotten once the person closed it."""
    global _card
    from . import app_notices, card_host
    if card_host.is_active(KIND):
        card_host.check_area()
    if card_host.queued(KIND):
        card_host.pump(app_notices.ready)
    elif not card_host.is_active(KIND):
        _card = None


def _act(action, host):
    if action == "sign_in":   # Team sign-in in the browser, as AI Providers' Sign in starts it.
        import bpy
        bpy.ops.angelo.team_sign_in('INVOKE_DEFAULT')
        host.close("done")
    elif action == "show":
        from . import providers_page_host
        providers_page_host.open_at("mcp_apps_card")
        host.close("done")
