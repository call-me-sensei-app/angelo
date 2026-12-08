# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Why a chat that looks ready can't start yet, as the kit's inline notice with the one action that fixes it.

Never a dead click (doc/angelo/agent_chat.rst, "When the chat can't start"). Two cases, each a card dict for
``ui_kit_status.notice`` (kind, title, body, actions, details):

* ``model_card``: the account is connected but the chat has no models of its own. They are loading (no action: it
  ends by itself; while its own connection's models load, the chat waits rather than asking), failed to load
  (Retry, the provider's text under Details) or loaded empty (Retry); or other ready connections offer models
  (Choose a model, which opens the model list). With models of its own and none
  chosen, the connection's default runs and the model button says Default, as the list's checked row does
  (``default_label``). Drawn on the empty chat's welcome, between the subtitle and the example prompts
  (``chat_welcome.draw_empty``).
* ``blocked_card``: a click reached the chat while another tool holds this window's input
  (``input_policy.canvas_blocking``). It names the tool and says how to end it (Esc, or turning off an add-on
  that keeps running); it has no button, since the chat's
  clicks are exactly what that tool holds. Drawn above the composer for ``BLOCKED_SECONDS`` after the click, and gone
  with the chat's first event after the tool ends (``chat_view``).

Pure: no Blender module, so the host tests drive every state. Every string is translated where it is built.
"""

from .ui_text import iface_, n_

LOADING, FAILED, EMPTY, CHOOSE = "loading", "failed", "empty", "choose"
BLOCKED_SECONDS = 12.0
CHOOSE_MODEL, RETRY_MODELS = "welcome_choose_model", "welcome_retry_models"
DETAILS = "model_details"   # The card's Details disclosure: chat_welcome maps it to the chat's expand action.
EXPANDED = ("notice", "models")

_MODEL_TEXT = {
    LOADING: ("info", n_("Loading your models…"), n_("Your account is connected. The chat is ready as soon as its "
                                                      "models arrive.")),
    FAILED: ("error", n_("Couldn't load your models"), n_("Your account is connected, but its list of models didn't "
                                                          "load. Try again.")),
    EMPTY: ("warn", n_("No models available"), n_("Your account is connected, but it offered this chat no models. "
                                                  "Try again, or check your plan with the provider.")),
    CHOOSE: ("info", n_("Choose a model to start"), n_("Your account is connected. Pick the model this chat uses; "
                                                       "you can change it at any time from the model button below.")),
}
_ACTIONS = {FAILED: (RETRY_MODELS, n_("Retry")), EMPTY: (RETRY_MODELS, n_("Retry")),
            CHOOSE: (CHOOSE_MODEL, n_("Choose a model"))}


def needs_model(model, explicit_model, team_named):
    """True when the composer's model button would read "Choose model": no model resolved, no model ID typed in,
    and not a team connection (which names itself and serves its own models)."""
    return not (model or explicit_model or team_named)


def route_error(controller, loading=()):
    """The chat's own model-list error: its current route's last attempt's, so none while another connection is
    chosen for its next request (r10) or while its own list loads again (Retry, Refresh models: the new attempt
    decides, r12). ``loading``: the catalogue's loading connections."""
    if getattr(controller, "_next_binding", None) or own_models_loading(controller, loading):
        return ""
    return controller.models_error


def model_problem(own, choices, loading, error, own_loading=False):
    """Which state an unchosen model is in, or None when nothing needs the person. ``own`` are the models of the
    chat's connection: with them and no explicit choice, that connection's default runs (the model list's checked
    Default row), so the model button reads Default and no card shows. ``own_loading``: they are still arriving,
    so the chat waits for them rather than asking for a choice it may not need. ``choices`` are every ready
    connection's models: with none of its own, the chat picks one there. Else its models are loading (anywhere:
    ``loading``), failed or empty."""
    if own:
        return None
    if own_loading:
        return LOADING
    if choices:
        return CHOOSE
    if loading:
        return LOADING
    if error:
        return FAILED
    return EMPTY


def bind_models(controller, settings, models, refresh=False):
    """A chat on a ready connection: that connection's ``settings``, and its ``models`` (the catalogue's entries
    for it, or None) as soon as Angelo knows them; it loads them itself when there are none (its card says loading
    meanwhile), or always with ``refresh``. ``ui.get_controller`` and ``ui.create_session`` call it.

    The chat's own models decide whether its welcome asks for one (``model_problem``). Evidence: a New Chat on the
    only connected account asked "Choose a model to start" (release-1.0.6 bug sweep): ``create_session`` bound the
    connection but not its models, while the catalogue offered that same connection's models as choices."""
    controller.settings = settings
    if models and not controller.models:
        controller.models = list(models)
    if refresh or not models:
        controller.refresh_models()


def own_models_loading(controller, loading_connections):
    """Are the models of the chat's own connection loading? Its current one's (``controller.models_loading``), or
    the next one's when a choice waits for the turn to end: ``loading_connections`` are the catalogue's."""
    pending = controller.selection_connection_id != controller.state.get("connection_id")
    return bool(controller.models_loading and not pending) or controller.selection_connection_id in loading_connections


def model_card(problem, error="", expanded=False):
    kind, title, body = _MODEL_TEXT[problem]
    actions = ()
    if problem in _ACTIONS:
        action, label = _ACTIONS[problem]
        actions = ((action, None, iface_(label), "primary"),)
    from .gemini_subscription import own_refusal
    own = own_refusal(str(error).strip()) if problem == FAILED and error else None
    if own:   # Angelo's own sentence (a Gemini refusal the person must read whole): the body, translated.
        body, error = own, ""
    details = str(error).strip() if problem == FAILED and error else None   # The provider's text, never translated.
    return dict(kind=kind, title=iface_(title), body=iface_(body), actions=actions, details=details,
                expanded=bool(details and expanded), details_action=DETAILS if details else None)


def default_label(own):
    """The model button's text when nothing is chosen: Default while the chat's connection has models (its default
    runs, as the model list's checked Default row says), else Choose model."""
    return iface_("Default") if own else iface_("Choose a model")


def blocked_card(tools):
    """The card for a click the chat could not take because ``tools`` (names as the person sees them) hold it."""
    names = ", ".join(str(tool) for tool in tools if tool) or iface_("Another tool")
    return dict(kind="warn", title=iface_("The chat is waiting for another tool"),
                body=iface_("“{tool}” is running in this window and is holding its clicks. Finish it or press Esc. "
                            "If it is an add-on that keeps running, turn it off in Preferences > Add-ons.",
                            tool=names),
                actions=(), details=None, expanded=False, details_action=None)


def blocked_shown(blocked, now):
    """The tool names of a recent blocked click (``(tools, time)`` as ``chat_view`` stores it), else None."""
    if not blocked:
        return None
    tools, at = blocked
    return tools if 0 <= now - at <= BLOCKED_SECONDS else None


def blocked_layout(view, state, width, bottom):
    """``(card, rect)`` of the notice for a click another tool held (``blocked_card``) resting on ``bottom``, or None
    when none shows; its rectangle is a cover over the transcript known before the transcript draws (``chat_covers``)."""
    import time
    tools = blocked_shown(state.get("blocked"), time.monotonic())
    if not tools:
        return None
    import bpy
    from . import ui_kit_status
    names = [bpy.app.translations.pgettext_iface(tool, "Operator") for tool in tools]  # Blender's own names.
    card = blocked_card(names)
    inner = max(120, width - 32)
    height, _ = ui_kit_status.notice(view, 16, 0, inner, 1.0, None, False, **card)
    return card, (16, bottom, inner, height)


def draw_blocked(view, state, width, bottom):
    """The notice for a click another tool held (``blocked_card``), resting on ``bottom`` (``view``: chat_view)."""
    import time
    from . import ui_kit_status
    state["drawn_blocked"] = blocked_shown(state.get("blocked"), time.monotonic())  # For window fixtures.
    layout = blocked_layout(view, state, width, bottom)
    if layout is None:
        return
    card, (x, y, inner, height) = layout
    ui_kit_status.notice(view, x, y + height, inner, 1.0, None, True, **card)
    from .chat_covers import cover   # Over the pills: a press on it lands on it (even the one that ends the tool, which
    cover(state, (x, y, inner, height))   # reads this frame's hits), never on a pill or a C region beneath.
