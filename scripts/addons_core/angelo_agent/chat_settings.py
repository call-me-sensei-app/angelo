# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Non-secret, per-conversation controls and runtime-advertised capabilities."""

from . import managed_policy, reviewed_scripts
from .model_profiles import migrate_model
from .ui_text import n_

# Ask's tooltip names Always run this exact script only while it is offered (reviewed_scripts.OFFERED; off in 2.1.0):
# shipped text never offers a feature its flag keeps off (test_native_switched_off_claims).
ASK_TIP = n_("Review each change to the scene. Python asks unless you explicitly trust scripts for this open chat.")
ASK_TIP_REVIEWED = n_("Review each change to the scene. Python asks unless you trust scripts for this open chat or "
                      "chose to always run that exact script in this project.")
APPROVALS = {
    "ASK": (n_("Ask before changes"), ASK_TIP_REVIEWED if reviewed_scripts.OFFERED else ASK_TIP),
    # Library imports run in Auto (auto_reasons, maintainer 2026-11-09): a free Fab asset's licence is accepted then,
    # with no card, so the mode says so (Codex review of 6a7d3ba4f72).
    "AUTO_BOUNDED": (n_("Auto · bounded edits"), n_(
        "Auto-approve validated object edits, native sculpt passes and library imports: a free Fab asset is added to "
        "your Fab library and its license accepted. Python trust is separate.")),
    "READ_ONLY": (n_("Read only"), n_("Inspect and discuss the scene; reject every change, including Python.")),
}
# Every reasoning effort a runtime may advertise, weakest first (the order ``default_effort`` ranks by).
# ``"persistent"`` enables Codex persistent long-horizon execution (e.g. GPT Astra 6.3) and is opt-in only.
PERSISTENT_EFFORT = "persistent"
EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", PERSISTENT_EFFORT)
# Adaptive per-turn reasoning effort mode (opt-in via options["effort"] = "auto" or Controller.adaptive_effort).
# Concrete effort levels remain owned exclusively by this module (test_native_default_effort.py).
ADAPTIVE_EFFORT = "auto"
COMPLEXITY_EFFORTS = {
    "simple": "low",
    "standard": "medium",
    "complex": "high",
}
# What Claude Code's --effort accepts; a chat's choice outside it is no choice there (``request_effort``).
CLAUDE_EFFORTS = ("low", "medium", "high", "xhigh", "max")
# The default reasoning effort (maintainer's ruling, 2026-11-12): this level wherever a model offers it, else the
# highest level the model offers. ``default_effort`` is the only place that decides it; a chat stores an effort
# only when its person chose one (``stored_options``), so the default follows the model the chat runs.
DEFAULT_EFFORT = "high"
# Models whose default is another level, ``{model ID: effort}``, used only where the model offers that level.
# The one place a model's adapter states such an exception; a catalog's own default is never read.
DEFAULT_EFFORT_EXCEPTIONS = {
    # Gemini 4 Carbon: medium, its highest-but-one level (maintainer ruling 2026-11-12: "default effort for
    # everything should be high with exception of Carbon, which can be Medium since High is the highest").
    "gemini-4-carbon": "medium",
}
# A new chat, and a saved one with no approval choice, starts in Auto (doc/angelo/agent_chat.rst, "Approvals").
# A saved choice is kept. Python still asks in Auto unless the person opts in (always_allow, trusted_scripts).
DEFAULT_APPROVAL = "AUTO_BOUNDED"
# A saved chat's ``approval_version``: 2 since Auto became the default. Without it, a saved Ask was only the old
# default, so loading moves it to Auto once (``migrate_saved_approval``); a later Ask is the person's and stays.
# A build from before the marker drops it when it saves the chat (its save whitelist), so such a save makes a
# deliberate Ask look like the old default again: accepted, since every 1.0 build writes the marker.
APPROVAL_VERSION = 2
# Plan mode (doc/angelo/plan_mode.rst): a planning chat is a Read only chat with ``planning`` set, and the setting it
# builds in after the person's Go preselected (``plan_return``). Planning holds only in Read only (``stored_options``),
# so every Read only refusal applies to it and the flag can never weaken one.
PLAN_RETURNS = ("ASK", "AUTO_BOUNDED")


def stored_options(value, mode=None):
    """A chat's options as the person chose them, valid and complete: what a chat keeps and saves.

    Only a missing approval takes the default (Auto); any other value outside
    ``APPROVALS`` (a typo, a mode a later build adds) reads as Ask, the
    restrictive reading. ``effort`` is the person's choice, or ``""`` when they
    made none (or it is no level any runtime knows): the request then runs at
    its model's default (``chat_effort``). A build from before the default
    moved saved "low" in every chat, so a saved "low" stays "low": it cannot be
    told from a choice. ``mode`` scopes retired-model migration strictly to
    Angelo's own MiniMax connections; custom endpoints keep literal wire IDs.
    """
    value = value if isinstance(value, dict) else {}
    approval = value.get("approval")
    if approval is None:
        approval = DEFAULT_APPROVAL
    elif not isinstance(approval, str) or approval not in APPROVALS:
        approval = "ASK"
    chosen_effort = value.get("effort")
    options = {"model": migrate_model(str(value.get("model") or "")[:128], mode),
               "effort": chosen_effort if (_level(chosen_effort) or chosen_effort == ADAPTIVE_EFFORT) else "",
               "fast": value.get("fast") is True,
               "approval": approval}
    from .planning_state import clean_mark
    mark = clean_mark(value.get("plan_draft"))   # Edit's mark on the draft, kept with the chat (plan_mode.rst, N2b).
    if mark is not None:
        options["plan_draft"] = mark
    if value.get("planning") is True and approval == "READ_ONLY":   # Only a Read only chat plans (plan_mode.rst).
        options["planning"] = True
        options["plan_return"] = value["plan_return"] if value.get("plan_return") in PLAN_RETURNS else "ASK"
    return options


def planning(value):
    """Whether a chat with these options is in plan mode: Read only with ``planning`` set (``stored_options``)."""
    return stored_options(value).get("planning") is True


NARROWING_APPROVALS = frozenset({"ASK", "READ_ONLY"})   # Anything may choose them (doc/angelo/grant_operators.rst).


def options_widen(arguments):
    """Whether a chat's ``set_options(**changes)`` widens (``grant_guard.entry``; ``arguments`` bound, plain values),
    read from the call alone, never from the chat's state, which a script could write (the C guard review, SHOULD-3):
    Ask, Read only and Fast off narrow; anything else widens, a model or effort choice and an unknown key included
    (Copy setup break-it r2, S2: narrowing was refused to agent code). Plan mode: starting it narrows, ending it
    widens, and only Ask as its build setting narrows (doc/angelo/plan_mode.rst, "State")."""
    for key, value in arguments["changes"].items():
        if key == "approval":
            if value not in NARROWING_APPROVALS:
                return True
        elif key == "planning":
            if value is not True:
                return True
        elif key == "plan_return":
            if value != "ASK":
                return True
        elif key == "plan_draft":   # Edit's provenance mark: setting it is the person's Edit; clearing it narrows.
            if value is not None:
                return True
        elif key != "fast" or value is not False:
            return True
    return False

def clean_options(value, mode=None):
    """A chat's effective options, for every reader: dispatch, views and the composer.

    ``RequireAskForEdits`` (managed or organization policy) reads Auto as Ask
    here, never in what the chat saves (``stored_options``), so the chat is
    back in the person's mode when the policy lifts.
    """
    options = stored_options(value, mode)
    if options["approval"] == "AUTO_BOUNDED" and managed_policy.current().require_ask_for_edits:
        options["approval"] = "ASK"
    return options


def migrated(version):
    """Whether a saved chat's ``approval_version`` marks its approval as the person's (this version or later)."""
    return type(version) is int and version >= APPROVAL_VERSION


def migrate_saved_approval(options, version, *, external=False):
    """``(options, version)`` for a chat read from disk: an old default Ask becomes Auto, once.

    A chat saved before ``APPROVAL_VERSION`` holds "ASK" only because Ask was
    the default then. It becomes Auto and is marked, so an Ask chosen later
    survives reloads. Under ``RequireAskForEdits`` it still reads as Ask
    (``clean_options``) until the policy lifts. Read only is never changed, nor
    an External CLI conversation (``external``), which stays in Ask.
    """
    if migrated(version):
        return options, version
    if external or not isinstance(options, dict) or options.get("approval") != "ASK":
        return options, APPROVAL_VERSION
    return dict(options, approval=DEFAULT_APPROVAL), APPROVAL_VERSION


def normalize_models(models, provider="codex"):
    output = []
    for model in models[:100]:
        if not isinstance(model, dict) or model.get("hidden"):
            continue
        identity = model.get("model") or model.get("value") or model.get("id")
        if not isinstance(identity, str) or not identity or len(identity) > 128:
            continue
        efforts = model.get("supportedReasoningEfforts", model.get("supportedEffortLevels", []))
        efforts = [item.get("reasoningEffort") if isinstance(item, dict) else item for item in efforts]
        efforts = [item for item in efforts if item in EFFORTS]
        tiers = model.get("serviceTiers", [])
        tier = next((t["id"] for t in tiers if isinstance(t, dict) and t.get("id") in {"fast", "priority"}), None)
        # Claude's native runtime owns eligibility/org checks. Fast on a
        # subscription draws paid usage credits, not included plan usage.
        if provider == "claude" and (identity.split("[", 1)[0] == "opus" or any(x in identity for x in ("opus-5", "opus-4-8"))):
            tier = "native-fast"
        output.append({"id": identity, "name": str(model.get("displayName") or model.get("name") or identity)[:100],
                       "description": str(model.get("description") or "")[:500],
                       "default": bool(model.get("isDefault")) or (provider == "claude" and identity == "default"), "efforts": efforts,
                       "runtime_default_alias": provider == "claude" and identity == "default", "fast_tier": tier,
                       "images": "image" in model.get("inputModalities", []) or provider == "claude"})
    return output


def selected_model(controller, options=None):
    from .provider_registry import is_endpoint
    displaying = options is None
    mode = getattr(controller, "selection_provider", None) if displaying else None
    if mode is None:
        state = getattr(controller, "state", None)
        mode = state.get("provider") if isinstance(state, dict) else None
    options = clean_options(controller.state.get("options") if options is None else options, mode)
    settings = getattr(controller, "selection_settings", controller.settings) if displaying else controller.settings
    models = getattr(controller, "selection_models", controller.models) if displaying else controller.models
    identity = migrate_model(options["model"] or settings.get("model") or "", mode)
    if not identity:
        # The catalog's default; a connection offering exactly one model has that one, chosen for the person.
        return next((m for m in models if m["default"]), models[0] if len(models) == 1 else None)
    found = next((m for m in models if m["id"] == identity), None)
    if found is None and not is_endpoint(mode):
        # A full model ID that this catalog lists under its alias ("claude-opus-5-5" as "opus"):
        # the chip then shows the model's name instead of the raw ID. An unknown ID is never guessed.
        from .model_profiles import catalog_ids, resolve
        canonical = resolve(identity, family_fallback=False)
        alias = catalog_ids(models).get(canonical) if canonical else None
        found = next((m for m in models if m["id"] == alias), None)
    return found


def codex_turn_options(controller, options=None):
    state = getattr(controller, "state", None)
    mode = state.get("provider") if isinstance(state, dict) else None
    options = clean_options(controller.state.get("options") if options is None else options, mode)
    model = selected_model(controller, options)
    parameters = {}
    identity = migrate_model(options["model"] or controller.settings.get("model") or "", mode) or (model["id"] if model else "")
    if identity:
        if controller.models and not any(m["id"] == identity for m in controller.models):
            raise ValueError("The selected model is no longer available on this connection. Choose another model.")
        parameters["model"] = identity
    if not (model and model.get("untested")):
        # An unmapped model of a custom endpoint (endpoint_connections) gets none: its server's own default, never
        # a reasoning level the model may refuse.
        parameters["effort"] = chat_effort(options, model)
    # A per-turn override prevents sticky Fast billing when the toggle is off.
    # null would inherit the previous/native profile tier in newer runtimes.
    parameters["serviceTierForTurn"] = "default"
    if options["fast"]:
        if not model or not model["fast_tier"]:
            raise ValueError("Fast mode isn't advertised for this model/account. Turn it off or select a supported model.")
        parameters["serviceTierForTurn"] = model["fast_tier"]
    return parameters


def _level(value, accepted=EFFORTS):
    """Whether ``value`` is one of the ``accepted`` effort levels (any other type or text is not)."""
    return type(value) is str and value in accepted


def is_persistent_effort(value):
    """Whether ``value`` is the Codex opt-in persistent execution effort level."""
    return type(value) is str and value == PERSISTENT_EFFORT


def default_effort(efforts=(), identity=""):
    """The effort a chat runs at when its person chose none, on a model that offers ``efforts``.

    ``DEFAULT_EFFORT`` where the model offers it, else the highest standard level it
    offers (``EFFORTS`` order, never auto-selecting opt-in ``persistent`` unless it is the only level),
    never merely the first one it lists. A model in ``DEFAULT_EFFORT_EXCEPTIONS`` takes its own level
    where it offers that one. A model that advertises no level (its catalog not read yet, or no such
    control) is taken to offer them all. Every caller asks here, so the defaults cannot drift apart
    (``test_native_default_effort.py``).
    """
    offered = [level for level in EFFORTS if level in (efforts or ())] or list(EFFORTS)
    exception = DEFAULT_EFFORT_EXCEPTIONS.get(identity) if type(identity) is str else None
    if _level(exception, offered):
        return exception
    if DEFAULT_EFFORT in offered:
        return DEFAULT_EFFORT
    non_persistent = [level for level in offered if level != PERSISTENT_EFFORT]
    return non_persistent[-1] if non_persistent else offered[-1]


def chat_effort(options, model=None, accepted=EFFORTS):
    """The effort a chat's request runs at on ``model``: its person's choice where it holds, else the default.

    The choice (``options["effort"]``; ``""`` is none) holds while the model
    offers it, or advertises no level at all. ``accepted`` narrows the model's
    levels and the choice to what the runtime takes (``request_effort``). What
    the chip and the reasoning card show is this same value
    (``chat_popovers.effective_effort``).
    """
    options = options if isinstance(options, dict) else {}
    model = model if isinstance(model, dict) else {}
    offered = [level for level in accepted if level in (model.get("efforts") or ())]
    chosen = options.get("effort")
    if _level(chosen, offered or accepted):
        return chosen
    return default_effort(offered or accepted, model.get("id") or options.get("model") or "")


def carried_effort(options, model):
    """The effort choice a chat keeps when its model becomes ``model``: its own while that model offers it, else none.

    A choice the new model lacks is dropped (``""``), never replaced by a level
    written into the chat: the chat then follows its model's default, also
    after a later model change. Adaptive mode (``"auto"``) carries across models.
    """
    chosen = stored_options(options)["effort"]
    if chosen == ADAPTIVE_EFFORT:
        return ADAPTIVE_EFFORT
    return chosen if chosen and chat_effort({"effort": chosen}, model) == chosen else ""


def adaptive_effort(complexity, model=None, accepted=EFFORTS):
    """Resolve a turn complexity tier (``effort_routing.COMPLEXITIES``) to a concrete effort offered by ``model``."""
    model = model if isinstance(model, dict) else {}
    offered = [level for level in accepted if level in (model.get("efforts") or ())] or list(accepted)
    non_persistent = [level for level in offered if level != PERSISTENT_EFFORT]
    pool = non_persistent or offered
    target = COMPLEXITY_EFFORTS.get(complexity, DEFAULT_EFFORT)
    if target in pool:
        return target
    # Nearest offered standard effort in EFFORTS rank order (preferring stronger on tie).
    target_rank = EFFORTS.index(target)
    return min(pool, key=lambda level: (abs(EFFORTS.index(level) - target_rank), -EFFORTS.index(level)))


def adaptive_enabled(controller, options=None):
    """Whether adaptive per-turn reasoning effort is active for ``controller`` and ``options``.

    Default ON in v2.3.0 unless the user pinned a concrete effort level, ``controller.adaptive_effort`` is
    explicitly ``False``, or ``ANGELO_ADAPTIVE_EFFORT=0`` is set. Both kill-switches override persisted ``"auto"``.
    """
    from . import product_env
    options = clean_options(controller.state.get("options") if options is None else options)
    chosen = options.get("effort")
    if _level(chosen):
        return False  # Explicit user pin always wins.
    if getattr(controller, "adaptive_effort", None) is False:
        return False
    if product_env.current("ADAPTIVE_EFFORT") == "0":
        return False
    if chosen == ADAPTIVE_EFFORT:
        return True
    return True


def turn_classification(controller, options, *, text="", attachments=(), escalated=False, observation=None):
    """Classify turn complexity when adaptive effort is enabled, else None."""
    opts = clean_options(options)
    if not adaptive_enabled(controller, opts):
        return None
    from . import effort_routing
    return effort_routing.classify_turn(
        text, approval=opts.get("approval", DEFAULT_APPROVAL), attachments=attachments,
        escalated=escalated, planning=planning(opts), observation=observation,
    )


def resolved_turn_effort(controller, options, runtime, *, complexity=None):
    """Concrete effort for ``options`` on ``runtime``, honoring adaptive ``complexity`` per candidate model."""
    opts = clean_options(options)
    model = selected_model(controller, opts) if getattr(controller, "models", None) and hasattr(controller, "settings") else None
    accepted = CLAUDE_EFFORTS if runtime == "claude" else EFFORTS
    if complexity is not None and adaptive_enabled(controller, opts):
        return adaptive_effort(complexity, model, accepted)
    if opts.get("effort") == ADAPTIVE_EFFORT:
        opts = dict(opts, effort="")
    return chat_effort(opts, model, accepted)


def apply_adaptive_effort(controller, options, runtime, *, text="", attachments=(), escalated=False, observation=None,
                          classification=None):
    """Return turn options with adaptive effort resolved to a concrete level when enabled, else unchanged.

    Respects any concrete effort pinned by the person. Stores the last classification on
    ``controller._last_effort_classification`` for diagnostics/telemetry.
    """
    options = dict(clean_options(options))
    if not adaptive_enabled(controller, options):
        if options.get("effort") == ADAPTIVE_EFFORT:
            options["effort"] = ""
        return options
    if classification is None:
        classification = turn_classification(
            controller, options, text=text, attachments=attachments, escalated=escalated, observation=observation)
    model = selected_model(controller, options) if getattr(controller, "models", None) and hasattr(controller, "settings") else None
    accepted = CLAUDE_EFFORTS if runtime == "claude" else EFFORTS
    resolved = adaptive_effort(classification.complexity, model, accepted)
    controller._last_effort_classification = classification
    options["effort"] = resolved
    return options


def pinned_effort(options):
    """The person's explicitly pinned concrete effort level, or ``""`` when unpinned/adaptive."""
    chosen = clean_options(options).get("effort")
    return chosen if _level(chosen) else ""


def last_turn_effort(controller):
    """The concrete effort resolved for ``controller``'s latest turn, or ``""``."""
    opts = getattr(controller, "turn_options", None)
    chosen = opts.get("effort") if isinstance(opts, dict) else ""
    return chosen if _level(chosen) else ""


def prepare_turn_options(controller, options, runtime, *, text="", observation=None):
    """Apply admitted Auto route effort or adaptive turn effort onto ``options``."""
    route, escalated = getattr(controller, "_turn_route", None), getattr(controller, "_turn_escalations", 0) > 0
    classification = getattr(controller, "_turn_classification", None)
    if route is not None and not escalated:
        options["effort"] = route.effort
        if classification is not None:
            controller._last_effort_classification = classification
        return options
    return apply_adaptive_effort(
        controller, options, runtime, text=text, attachments=getattr(controller, "turn_attachments", None),
        escalated=escalated, observation=observation, classification=None if escalated else classification)


def request_effort(context, options, runtime):
    """The effort ``context``'s request sends on ``runtime`` ("claude" or "codex"), as its receipt records it.

    The model is the one the request runs (``selected_model``); a context with
    no catalog has none, and the default is then the runtime's own. Claude Code
    accepts ``CLAUDE_EFFORTS`` only (its ``--effort``). ``codex_turn_options``
    sends the same value for a Codex turn.
    """
    options = clean_options(options)
    model = selected_model(context, options) if getattr(context, "models", None) and hasattr(context, "settings") else None
    return chat_effort(options, model, CLAUDE_EFFORTS if runtime == "claude" else EFFORTS)
