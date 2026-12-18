# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Custom model endpoints as coding connections: one virtual connection per endpoint and request format.

Contract: doc/angelo/ai_providers.rst, "Custom model endpoints". An organization's
own model server (``custom_endpoints``) reaches AI Providers as one connection per
format it speaks ("Example proxy · OpenAI", "… · Gemini"). Each is a mode of its
own, ``endpoint_<format>_<endpoint id>`` (``mode_for``), with method ``ENDPOINT``:
not a team connection (no grant key, no Angelo gateway in the path) and not a
personal one (never stored, allowed while the policy turns personal connections
off). ``provider_registry.spec_for`` resolves such a mode here, from the current
endpoints, into a spec shaped like the registry's, whose ``personal`` is the
format's own personal mode, so request rules follow that mode
(``provider_registry.service_mode``).

* **Where endpoints come from** (``effective``): the machine policy's
  ``CustomEndpoints`` when it sets the key (it wins, even empty), else the
  signed-in organization's ``customEndpoints`` (``team_reads``).
* **Who may use them** (``account_admits``): a signed-in team member with a seat
  and model use, for both sources. This is the one place that decides it.
* **Ids**: a connection's id is derived from the console, organization, person and
  mode (as ``team_connections.connection_id``), so a chat finds its connection
  again after a restart or a new sign-in. Each endpoint has one key slot
  (``key_identity``) shared by its formats.
* **A removed endpoint** still resolves, to a spec marked ``removed`` with no
  models, so a saved chat on it reports ``REMOVED`` instead of failing to load.
* **Worker chats** (another Blender process) have no account: ``spec`` asks Angelo
  for the chat's own spec over the relay (``runtime_probes``), never a key.
* **Personal endpoints** (doc/angelo/ai_providers.rst, "Personal model servers"):
  a server the person added themself (``personal_endpoints``), on their own
  network. Its modes are ``endpoint_personal_<format>_<endpoint id>``, so whether
  a mode is personal is read from the mode alone (``is_personal``), in a worker
  too. It needs no team and no seat; the policy's ``AllowPersonalConnections``
  decides it, as for every personal connection (``admits``,
  ``provider_registry.organization_mode``). Its connection and key-slot ids are
  over the mode and endpoint alone (``personal_connection_id``,
  ``personal_key_identity``): the endpoint's id is random and its file is the
  person's own.

Standard library only; no bpy.
"""

import re
import time
import uuid

from .custom_endpoints import FORMATS, RUNTIMES
from .ui_text import n_

METHOD = "ENDPOINT"
PROVIDER = "ENDPOINT"
ENV_KEY = "ANGELO_ENDPOINT_KEY"   # Set by the app in an endpoint's Codex child only; never read from the person.
REMOVED = n_("Your organization no longer offers this model server. Choose another connection in AI Providers.")
PERSONAL_REMOVED = n_("This model server was removed from AI Providers. Choose another connection.")
# A custom or personal endpoint's model that maps to no Angelo model: Angelo has not measured its reliability. Not
# "untested": beside Test connection that reads as "the test didn't run" (UI/UX audit 2.2.0, PE-2).
MODEL_UNRATED = n_("{model} · not rated by Angelo")
NO_SEAT = n_("Your organization's model server needs a seat in your Angelo team. Contact your admin for access.")
MODE_PREFIX = "endpoint_"
PERSONAL_PREFIX = "endpoint_personal_"
# The context a personal server's models must hold, per agent runtime (doc/angelo/ai_providers.rst, "The context
# check"): Test connection checks the server keeps a request that long (``endpoint_check_context``), and the runtime is
# told it is the model's window (``build_spec``, ``claude_context_environment``), so it compacts the conversation
# before the server would cut or refuse it. A local model's name says nothing of the window its server gives it, and
# each runtime's guess for a name it doesn't know (Codex 272K, Claude Code 200K) is far past a local default.
# Measured 2026-11-26 (qwen3:8b, doc/angelo/ai_providers.rst, "Measured on real servers"): servers count the same
# request differently (Codex's first request was 19,525 tokens by Ollama's count and 32,965 by LM Studio's, which
# refused every request at 32,768), and a conversation grows from there. Claude Code's first request is about 35K
# tokens (performance.rst, "Fixed opening of a new chat") and it keeps room for its reply before it compacts, so at
# 32,768 it compacted after every turn. Each value is the next standard window above what was measured.
PERSONAL_CONTEXT = {"codex": 65536, "claude": 131072}
CLAUDE_CONTEXT_VARIABLE = "CLAUDE_CODE_MAX_CONTEXT_TOKENS"   # Claude Code's window for a model it doesn't recognize.
_MODE = re.compile(r"endpoint_(personal_)?([a-z_]+)_([0-9a-f]{32})")
_FORMAT_BY_TOKEN = {name.replace("-", "_"): name for name in FORMATS}
_NAMESPACE = uuid.UUID("ab6773c2-8f23-4356-8b18-c71f01e265ab")  # Angelo custom endpoint connections.
# A mapped model the registry doesn't list (no coding connection offers it): the efforts every Codex model accepts.
_PROFILE_EFFORTS = ("low", "medium", "high")

_endpoints = ()       # The effective endpoints in this (Angelo's) process, set by ``set_current``.
_admitted = False     # Whether this process's account may use them (``account_admits``), set with them.
_personal = ()        # The person's own endpoints in this (Angelo's) process, set by ``set_personal``.
_personal_allowed = False   # Whether the policy lets personal connections be used now, set with them.
_relayed = {}         # A worker's specs, by mode, as Angelo answered them.


def mode_for(endpoint_id, format_id, personal=False):
    return "%s%s_%s" % (PERSONAL_PREFIX if personal else MODE_PREFIX, format_id.replace("-", "_"), endpoint_id)


def parse_mode(mode):
    """``(format id, endpoint id)`` of an endpoint mode (an organization's or a personal one), or None for any other
    string."""
    found = _MODE.fullmatch(mode) if isinstance(mode, str) else None
    if not found or found.group(2) not in _FORMAT_BY_TOKEN:
        return None
    return _FORMAT_BY_TOKEN[found.group(2)], found.group(3)


def is_endpoint(mode):
    return parse_mode(mode) is not None


def is_personal(mode):
    """Whether ``mode`` is a personal endpoint's (``mode_for(..., personal=True)``): read from the mode alone."""
    return is_endpoint(mode) and mode.startswith(PERSONAL_PREFIX)


def removed_message(mode):
    """What a chat on an endpoint that is no longer offered says (English; shown translated)."""
    return PERSONAL_REMOVED if is_personal(mode) else REMOVED


def runtime_of(mode):
    """"codex" or "claude": the runtime an endpoint mode's format runs on, read from the mode alone."""
    return RUNTIMES[parse_mode(mode)[0]]


def needs_key(credential):
    """Whether a credential kind gives the runtime a key (every kind but ``none``)."""
    return credential != "none"


OFFLINE_GRACE = 600.0   # Seconds a seat confirmed before the console became unreachable still counts.


def account_admits(view, now=None):
    """Whether this account may use custom endpoints: signed in with a seat and model use (``AccountView``).

    The one seat check for both sources (the policy's and the console's), so a decision to admit people without a
    seat changes only this function. An account that is only offline (the console unreachable, ``OFFLINE``) keeps
    the seat it last had for ``OFFLINE_GRACE`` after the last token that confirmed it (``seat_confirmed_at``,
    monotonic): the console's own bound for a seat removal to apply (its 10-minute access token), and no longer,
    however late the app noticed it was offline.
    """
    if view is None:
        return False
    if view.signed_in:
        return view.can_generate
    from .team_view import OFFLINE
    confirmed = getattr(view, "seat_confirmed_at", None)
    if view.status != OFFLINE or confirmed is None or not view.org_id:
        return False
    now = time.monotonic() if now is None else now
    return view.seat and "generate" in view.scopes and 0 <= now - confirmed < OFFLINE_GRACE


def account_known(view):
    """Whether the account's organization and person are known now: signed in, or only offline (``OFFLINE``)."""
    from .team_view import OFFLINE
    return view is not None and bool(view.org_id) and (view.signed_in or view.status == OFFLINE)


def effective(view, policy):
    """``(endpoints, source, left_out)``: the policy's when it sets ``CustomEndpoints`` ("policy"), else the
    signed-in organization's ("console"). ``left_out`` counts the console's unusable entries; the policy reports
    its own in ``Policy.problems``."""
    if policy.custom_endpoints is not None:   # Only for the policy's own organization (managed_policy requires it).
        tied = bool(policy.organization) and view is not None and view.org_id == policy.organization
        return (policy.custom_endpoints if tied else ()), "policy", 0
    if not account_known(view):
        return (), "console", 0
    return view.custom_endpoints, "console", view.endpoints_left_out


def set_current(endpoints, admitted=False):
    """The effective endpoints of Angelo's own process (``endpoint_ui``), and whether its account may use them; a
    spec is resolved from these, and a launch refuses while ``admitted`` is False (``team_runtime``)."""
    global _endpoints, _admitted
    from . import endpoint_capabilities
    _endpoints, _admitted = tuple(endpoints), bool(admitted)
    endpoint_capabilities.prune_detected({e.id for e in _endpoints} | {e.id for e in _personal})


def admitted():
    return _admitted


def set_personal(endpoints, allowed=False):
    """The person's own endpoints in Angelo's process (``personal_endpoint_ui``), and whether the policy lets
    personal connections be used now; a launch refuses while ``allowed`` is False (``team_runtime``)."""
    global _personal, _personal_allowed
    from . import endpoint_capabilities
    _personal, _personal_allowed = tuple(endpoints), bool(allowed)
    endpoint_capabilities.prune_detected({e.id for e in _endpoints} | {e.id for e in _personal})


def admits(mode):
    """Whether a request may start on endpoint ``mode`` in Angelo's process: the account's seat for an
    organization's endpoint (``account_admits``), the policy for a personal one."""
    return _personal_allowed if is_personal(mode) else _admitted


def current():
    return _endpoints


def personal():
    return _personal


def find(endpoint_id):
    """An organization's current endpoint by id, or None."""
    return next((e for e in _endpoints if e.id == endpoint_id), None)


def find_personal(endpoint_id):
    """One of the person's own endpoints by id, or None."""
    return next((e for e in _personal if e.id == endpoint_id), None)


def endpoint_for(mode):
    """The current endpoint ``mode`` is on, from the pool its mode names, or None."""
    parsed = parse_mode(mode)
    if parsed is None:
        return None
    return (find_personal if is_personal(mode) else find)(parsed[1])


def connection_id(console_url, org_id, user_id, mode):
    return str(uuid.uuid5(_NAMESPACE, "|".join(("connection", console_url, org_id, user_id, mode))))


def personal_connection_id(mode):
    """A personal endpoint format's connection id: stable over restarts, from its mode (whose endpoint id is random)."""
    return str(uuid.uuid5(_NAMESPACE, "|".join(("personal-connection", mode))))


def personal_key_identity(endpoint_id):
    """The key slot (a UUID for ``saved_keys``) of the person's own key for their own endpoint."""
    return str(uuid.uuid5(_NAMESPACE, "|".join(("personal-key", endpoint_id))))


def claude_model_overrides(mode):
    """Claude Code's ``modelOverrides`` for an endpoint's Messages connection: each mapped model's Anthropic id to the
    server's own name, so Claude Code treats that name as the model it is, with its context window, instead of
    assuming 200K for a name it doesn't know (code.claude.com/docs/en/model-config, "Correct the window for a
    gateway or custom model ID"). Unmapped models and other modes: none."""
    if not is_endpoint(mode) or runtime_of(mode) != "claude":
        return {}
    found = spec(mode)
    if not found or found.get("removed"):
        return {}
    from .model_profiles import MODELS
    overrides = {}
    for model in found["models"]:
        profile = model.get("profile")
        if profile and profile != model["id"] and (MODELS.get(profile) or {}).get("runtime") == "claude":
            overrides.setdefault(profile, model["id"])   # One name per Anthropic model: the first the server lists.
    return overrides


# Names Claude Code places itself (code.claude.com/docs/en/model-config): its model aliases, and Anthropic's model
# IDs, which name one of Claude's families after "claude-" (claude-opus-4-8, claude-sonnet-5,
# claude-3-5-sonnet-20241022). A name ending in "[1m]" states a 1M window. A name of a family Claude Code does not
# know falls to the 200K rule below, the safe side.
_CLAUDE_CODE_ALIASES = frozenset({"opus", "sonnet", "haiku", "fable", "opusplan"})
_CLAUDE_MODEL_ID = re.compile(r"claude-(?:[0-9]+(?:-[0-9]+)*-)?(?:opus|sonnet|haiku|fable)(?:-[0-9a-z.]+)*")


def claude_code_places(model):
    """Whether Claude Code knows ``model``'s context window by its own name: an alias, an Anthropic model ID, or any
    name with the ``[1m]`` suffix. Angelo's price table plays no part (it lists only the models Angelo prices)."""
    name = model.strip().lower()
    if name.endswith("[1m]"):
        return True
    return name in _CLAUDE_CODE_ALIASES or _CLAUDE_MODEL_ID.fullmatch(name) is not None


def claude_window_unknown(mode, model):
    """Whether Claude Code would have to guess the context window of ``model`` on connection ``mode``: an endpoint's
    Messages model that Claude Code cannot place by its own name (``claude_code_places``) and that is not mapped to
    a Claude model (``claude_model_overrides``), or the server's default (no model). Claude Code 2.1.323 and later
    assume 1M for such a name (earlier ones 200K), so a smaller model would fill and fail every turn; the launch
    then keeps 200K (``claude_transport``)."""
    if not is_endpoint(mode) or runtime_of(mode) != "claude":
        return False
    if not model:
        return True
    if claude_code_places(model):
        return False
    return model not in claude_model_overrides(mode).values()


def key_identity(console_url, org_id, user_id, endpoint_id):
    """The key slot (a UUID for ``saved_keys``) of one person's key for one endpoint, shared by its formats."""
    return str(uuid.uuid5(_NAMESPACE, "|".join(("key", console_url, org_id, user_id, endpoint_id))))


def _profile_model(profile):
    """The registry's model entry for an Angelo model id (its efforts, images, context), or None."""
    from .provider_registry import profile_model
    return profile_model(profile)


def _model(entry, default, *, detected=None):
    """An endpoint model as a connection's model entry (``provider_registry._model``'s shape)."""
    known = _profile_model(entry.profile) if entry.profile else None
    if known is None and entry.profile:   # A model_profiles model no coding connection lists (its facts only).
        from .model_profiles import MODELS
        facts = MODELS[entry.profile]
        known = {"efforts": list(_PROFILE_EFFORTS), "images": facts["images"],
                 "context_window": facts["context_window"]}
    if detected is not None:
        images = bool(detected)
    elif entry.images is not None:
        images = entry.images
    elif known is not None:
        images = bool(known["images"])
    else:
        images = True   # Unknown capability: never clip a multimodal server model (codex_text.model_allows_images).
    return {"id": entry.id, "name": entry.id, "description": "",
            "efforts": list(known["efforts"]) if known else [],
            "images": images, "fast_tier": None,
            "context_window": known.get("context_window", 0) if known else 0, "default": default,
            "runtime_default_alias": False, "profile": entry.profile, "untested": entry.profile is None}


def _openai_service(endpoint, format_id):
    """Whether this format's thread may use OpenAI-only request features (deferred tools, typed plans, code mode):
    only an OpenAI-format endpoint whose every model is mapped to an OpenAI model. Any other model may sit behind a
    translating server, so it gets the function-calling request every Responses server accepts."""
    if format_id != "openai-responses":
        return False
    from .model_profiles import MODELS
    models = endpoint.models_in(format_id)
    return bool(models) and all(m.profile and MODELS[m.profile].get("source") == "openai" for m in models)


def build_spec(endpoint, format_id):
    """The registry-shaped spec of one endpoint format."""
    from . import endpoint_capabilities
    from .provider_registry import CODING
    wire, personal, label = FORMATS[format_id]
    form = endpoint.format(format_id)
    models = endpoint.models_in(format_id)
    runtime = RUNTIMES[format_id]
    # A person's own server with one format is named as they named it; otherwise each format's connection says which.
    name = endpoint.name if endpoint.personal and len(endpoint.formats) == 1 else "%s · %s" % (endpoint.name, label)
    spec = {"group": CODING, "provider": PROVIDER, "method": METHOD, "runtime": runtime, "personal": personal,
            "personal_endpoint": endpoint.personal, "name": name[:64], "endpoint": endpoint.id, "format": format_id,
            "server": endpoint.server, "base_url": endpoint.url(format_id), "host": endpoint.host,
            "credential": endpoint.credential, "env_key": ENV_KEY, "auth_header": form.header,
            "auth_scheme": form.scheme, "extra_headers": dict(endpoint.extra_headers),
            "web_search": False,   # Codex's web search is a hosted OpenAI tool; a server may not pass it through.
            "openai_service": _openai_service(endpoint, format_id),
            "models": [_model(m, index == 0, detected=endpoint_capabilities.detected(endpoint.id, m.id))
                       for index, m in enumerate(models)], "removed": False}
    if endpoint.personal:   # The window Test connection checks the server holds (PERSONAL_CONTEXT).
        for model in spec["models"]:
            model["context_window"] = PERSONAL_CONTEXT[runtime]
    if runtime == "codex":   # Claude Code speaks Messages itself: no Codex wire.
        spec["wire_api"] = wire
    return spec


def removed_spec(mode):
    """What an endpoint mode that is no longer offered resolves to: a coding Codex mode with no models."""
    from .provider_registry import CODING
    format_id, endpoint_id = parse_mode(mode)
    wire, personal, label = FORMATS[format_id]
    spec = {"group": CODING, "provider": PROVIDER, "method": METHOD, "runtime": RUNTIMES[format_id],
            "personal": personal, "personal_endpoint": is_personal(mode), "name": label, "endpoint": endpoint_id,
            "format": format_id, "env_key": ENV_KEY,
            "credential": "none", "web_search": False, "openai_service": False, "models": [], "removed": True}
    if RUNTIMES[format_id] == "codex":
        spec["wire_api"] = wire
    return spec


def spec(mode):
    """The spec of endpoint ``mode`` (None for any other string): from the current endpoints, from Angelo when this
    is a worker chat, or ``removed_spec``. Never raises: ``provider_registry.spec_for`` owns the unknown-mode error."""
    parsed = parse_mode(mode)
    if parsed is None:
        return None
    format_id, endpoint_id = parsed
    endpoint = endpoint_for(mode)
    if endpoint is not None and endpoint.format(format_id) is not None:
        return build_spec(endpoint, format_id)
    if mode in _relayed:
        return _relayed[mode]
    from . import runtime_relay
    if runtime_relay.relayed():   # A worker chat: Angelo holds the account and resolves its chat's mode (C5).
        from .protocol import RpcError
        try:
            found = runtime_relay.probe("endpoint_spec").get("spec")
        except RpcError:
            found = None   # Angelo couldn't answer: the chat reads its connection as gone, never a crash.
        if (isinstance(found, dict) and found.get("method") == METHOD
                and parse_mode(mode) == (found.get("format"), found.get("endpoint"))
                and bool(found.get("personal_endpoint")) == is_personal(mode)):
            _relayed[mode] = found
            return found
    return removed_spec(mode)


def records(view, console_url, endpoints):
    """``{id: record}``: a coding connection per endpoint and format; empty unless the account is known (signed in,
    or only offline: ``account_known``)."""
    if not account_known(view):
        return {}
    output = {}
    for endpoint in endpoints:
        for format_id, _form in endpoint.formats:
            if not endpoint.models_in(format_id):
                continue   # A format with no models offers nothing to choose.
            mode = mode_for(endpoint.id, format_id)
            identity = connection_id(console_url, view.org_id, view.user_id, mode)
            spec_entry = build_spec(endpoint, format_id)
            output[identity] = {"id": identity, "name": spec_entry["name"], "provider": PROVIDER, "method": METHOD,
                                "mode": mode, "model": "", "reuse_native": False, "group": spec_entry["group"],
                                "native_profile": None, "endpoint": endpoint.id}
    return output


def personal_records(endpoints):
    """``{id: record}``: a coding connection per format of each of the person's own endpoints (``personal``)."""
    output = {}
    for endpoint in endpoints:
        for format_id, _form in endpoint.formats:
            if not endpoint.models_in(format_id):
                continue
            mode = mode_for(endpoint.id, format_id, personal=True)
            identity = personal_connection_id(mode)
            spec_entry = build_spec(endpoint, format_id)
            output[identity] = {"id": identity, "name": spec_entry["name"], "provider": PROVIDER, "method": METHOD,
                                "mode": mode, "model": "", "reuse_native": False, "group": spec_entry["group"],
                                "native_profile": None, "endpoint": endpoint.id, "personal_endpoint": True}
    return output


def key_value(spec_entry, key):
    """The value the child's key variable holds: ``Bearer <key>`` or the key alone (``auth_scheme``)."""
    if spec_entry["auth_header"] == "authorization" and spec_entry["auth_scheme"] == "bearer":
        return key   # Codex's own ``env_key`` path writes "Authorization: Bearer <key>".
    return "Bearer " + key if spec_entry["auth_scheme"] == "bearer" else key


# Claude Code's own credential variables: ``x-api-key`` from ANTHROPIC_API_KEY, ``Authorization: Bearer`` from
# ANTHROPIC_AUTH_TOKEN. Any other header (and the fixed ones) goes in ANTHROPIC_CUSTOM_HEADERS, one "Name: value" per
# line. Claude Code needs one of the two to start; a key carried in another header (or no key at all) leaves a
# placeholder in ANTHROPIC_API_KEY that is never a secret, so no other header of the request ever carries the key.
NO_KEY = "angelo-no-key"   # i18n: a protocol placeholder, never shown


def claude_environment(spec_entry, key):
    """The variables a Claude Code child on an endpoint's ``anthropic-messages`` format gets."""
    env = {"ANTHROPIC_BASE_URL": spec_entry["base_url"]}
    header, scheme = spec_entry["auth_header"], spec_entry["auth_scheme"]
    custom = ["%s: %s" % (name, value) for name, value in spec_entry["extra_headers"].items()]
    if needs_key(spec_entry["credential"]) and key and header == "authorization" and scheme == "bearer":
        env["ANTHROPIC_AUTH_TOKEN"] = key
    elif needs_key(spec_entry["credential"]) and key and header == "x-api-key" and scheme == "none":
        env["ANTHROPIC_API_KEY"] = key
    else:
        env["ANTHROPIC_API_KEY"] = NO_KEY
        if needs_key(spec_entry["credential"]) and key:
            custom.append("%s: %s" % (header, ("Bearer " + key) if scheme == "bearer" else key))
    if custom:
        env["ANTHROPIC_CUSTOM_HEADERS"] = "\n".join(custom)
    return env


def claude_context_environment(spec_entry):
    """The variables that tell Claude Code a personal server's model window (``PERSONAL_CONTEXT``), or none."""
    if not spec_entry.get("personal_endpoint") or not spec_entry["models"]:
        return {}
    return {CLAUDE_CONTEXT_VARIABLE: str(spec_entry["models"][0]["context_window"])}


def provider_entry(spec_entry):
    """The ``model_providers.<mode>`` fields of an endpoint format, before ``team_runtime`` quotes them."""
    entry = {"name": spec_entry["name"], "base_url": spec_entry["base_url"], "wire_api": spec_entry["wire_api"],
             "requires_openai_auth": False, "supports_websockets": False}
    if not needs_key(spec_entry["credential"]):
        pass   # A server that checks no key: no key header at all.
    elif spec_entry["auth_header"] == "authorization" and spec_entry["auth_scheme"] == "bearer":
        entry["env_key"] = ENV_KEY
    else:   # A header of the server's own (api-key, x-goog-api-key, …), or a key with no scheme.
        entry["env_http_headers." + spec_entry["auth_header"]] = ENV_KEY
    for name, value in spec_entry["extra_headers"].items():
        entry["http_headers." + name] = value
    from .provider_registry import stream_settings
    entry.update(stream_settings(spec_entry["wire_api"], endpoint=True))   # An organization's own server's rules.
    entry.update(spec_entry.get("provider_settings", {}))
    return entry
