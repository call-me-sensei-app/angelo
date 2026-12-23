# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Explicit account roles, official endpoints and pinned model capabilities.

Metadata checked against primary documentation on 2026-10-06. A documented
model is not an entitlement: only a credential-scoped catalog can enable it.
Never infer a billing route from a model-name prefix or an inherited API key.
"""

from .display_text import Text
from .model_profiles import MODELS as _PROFILES
from .provider_specs import BASE_SPECS, CODING, GENAI, _model
from .ui_text import n_

# Section titles and descriptions in Preferences > AI Providers (marked for translation, translated where drawn).
GROUPS = ((CODING, n_("Coding agents"), n_("Models that operate Angelo through the native agent runtime")),
          (GENAI, n_("Media generation"), n_("Image, 3D and video providers used by Media Studio and Generation Flows")))
PROVIDER_NAMES = {"OPENCODE": "OpenCode", "OPENAI": "OpenAI", "ANTHROPIC": "Anthropic", "XAI": "Grok / xAI",
                  "MINIMAX": "MiniMax", "KIMI": "Kimi / Moonshot", "DEEPSEEK": "DeepSeek",
                  "QWEN": "Qwen / Alibaba", "GOOGLE": "Google Gemini",
                  "BYTEPLUS": "BytePlus", "TRIPO": "Tripo", "MESHY": "Meshy", "FAL": "fal",
                  "ALIBABA": "Alibaba Model Studio", "HIGGSFIELD": "Higgsfield",
                  "SCENARIO": "Scenario", "MAGNIFIC": "Magnific", "KLING": "Kling AI",
                  "ENDPOINT": "Organization endpoint"}

SPECS = dict(BASE_SPECS)
# Coding models the pinned agent runtime's own catalog for their wire does not list, each with the listed model it runs
# like (``endpoint_catalog.entry``): the launch gives Codex that model's entry under this one's name, efforts and
# default, so it never runs on Codex's generic fallback (10 KB of tool output, generic shell and patch tools). Gemini 4
# Neon: the same Gemini 4 API as Carbon, "no request schema changes" (Google, 2026-11-23); the pinned runtime's
# Gemini wire lists Carbon alone (fork 6077550be47, model-provider/src/gemini/models.json).
# Both Astra versions use code mode and Responses Lite with the same text/image tool layout and window.
# This copies runtime metadata only. The model ID sent to the provider always stays the selected one.
RUNTIME_ENTRY_LIKE = {"gemini-4-neon": "gemini-4-carbon", "gpt-6.3-astra": "gpt-6.2-astra"}


def registry_model(identity):
    """The coding registry's entry for model ``identity``, or None."""
    return next((model for spec in SPECS.values() if spec["group"] == CODING
                 for model in spec.get("models", ()) if model["id"] == identity), None)


def registry_wire(identity):
    """The model-provider wire of the coding connection whose registry entry lists model ``identity`` (``gemini``),
    or None: Codex's own Responses wire, for every other model (the catalog-driven GPT connections among them)."""
    spec = next((spec for spec in SPECS.values() if spec["group"] == CODING
                 and any(model["id"] == identity for model in spec.get("models", ()))), None)
    return spec.get("wire_api") if spec else None


# Interactions image controls each Gemini model documents (image-generation
# guide, "Aspect ratios and image size" tables, checked 2026-10-07). A request
# never sends a value outside its model's list; Studio offers a subset of them.
_GEMINI_ASPECTS = ("1:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "9:16", "16:9", "21:9")
_GEMINI_PANORAMIC = ("1:4", "4:1", "1:8", "8:1")
GEMINI_IMAGE_CONTROLS = {
    "gemini-nano-banana-2.1": {"aspect": _GEMINI_ASPECTS + _GEMINI_PANORAMIC, "resolution": ("1K", "2K", "4K")},
    "gemini-3.1-flash-image": {"aspect": _GEMINI_ASPECTS + _GEMINI_PANORAMIC, "resolution": ("512", "1K", "2K", "4K")},
    "gemini-3-pro-image": {"aspect": _GEMINI_ASPECTS, "resolution": ("1K", "2K", "4K")},
}
SEEDREAM_IMAGE_CONTROLS = {
    "dola-seedream-5-5-261028": {"resolution": ("1K", "2K", "4K"), "min_pixels": 921600, "max_pixels": 8294400},
    "dola-seedream-5-0-pro-260628": {"resolution": ("1K", "2K"), "min_pixels": 921600, "max_pixels": 4624220},
    "dola-seedream-5-0-flash-260915": {"resolution": ("1K", "2K"), "min_pixels": 921600, "max_pixels": 4624220},
}
# Team connections (method TEAM): the same services through the signed-in
# organization's Angelo gateway, which applies the org's own provider key
# (doc/angelo/ai_providers.rst, "Team account and team connections"). Each is
# derived from its personal counterpart. ``gateway_path`` is the provider's own
# base path under the configured gateway origin (contract of 2026-10-08), so
# the URL is resolved at run time and a team spec has no ``base_url``,
# ``probe`` or ``auth_header``: the gateway takes ``Authorization: Bearer``.
# Team connections are derived from the account at run time and are never
# written to connections.json (``team_connections.py``).
TEAM = "TEAM"
TEAM_ENV_KEY = "ANGELO_TEAM_GRANT_KEY"  # Set by the app in a Codex child only; never read from the user.
_TEAM_ROUTES = (
    # personal mode, team mode, display name, gateway provider id, gateway path
    ("claude_api", "claude_team", "Claude", "anthropic", "/v1/anthropic"),
    ("codex_api", "codex_team", "OpenAI", "openai", "/v1/openai/v1"),
    ("grok_api", "grok_team", "Grok", "xai", "/v1/xai/v1"),
    ("minimax_api", "minimax_team", "MiniMax", "minimax", "/v1/minimax/v1"),
    ("kimi_api", "kimi_team", "Kimi", "moonshot", "/v1/moonshot/v1"),
    ("openai_images_api", "openai_images_team", "OpenAI Images", "openai", "/v1/openai/v1"),
    ("gemini_images_api", "gemini_images_team", "Gemini Images", "google", "/v1/google/v1beta"),
    ("seedream_api", "seedream_team", "BytePlus ModelArk", "byteplus", "/v1/byteplus/api/v3"),
    ("tripo_api", "tripo_team", "Tripo 3D", "tripo", "/v1/tripo/v3"),
    ("meshy_api", "meshy_team", "Meshy 3D", "meshy", "/v1/meshy"),
    # fal's queue and storage paths both live under /v1/fal (the gateway's contract).
    ("fal_api", "fal_team", "fal Video", "fal", "/v1/fal"),
    ("model_studio_api", "model_studio_team", "Alibaba Model Studio", "alibaba", "/v1/alibaba"),
    ("higgsfield_api", "higgsfield_team", "Higgsfield", "higgsfield", "/v1/higgsfield"),
    ("scenario_api", "scenario_team", "Scenario", "scenario", "/v1/scenario"),
    ("magnific_api", "magnific_team", "Magnific", "magnific", "/v1/magnific"),
    ("kling_api", "kling_team", "Kling AI", "kling", "/v1/kling"),
)
# The personal OpenAI coding mode lists models from Codex's own account
# catalog; a team connection has no such catalog, so its models are pinned:
# the launch models (doc/angelo/gpt_launch.rst) with a conservative effort set. The first is the connection's own
# model, and its context window becomes the process's model_context_window (runtime_launch.codex_command): each
# model's input budget from model_profiles (922,000 for every GPT-6 model). Codex caps it at its catalog's
# max_context_window (872,000 for every GPT-6 model in codex-cli 0.171.0's models-manager/models.json, as in
# 0.169.1), so it compacts before the API's input limit.
# The team route uses RUNTIME_ENTRY_LIKE when the bundled catalog lacks a newer model.
_CODEX_TEAM_MODELS = (
    _model("gpt-6.2-sol", "GPT-6.2 Sol", efforts=("low", "medium", "high"), images=True,
           context=_PROFILES["gpt-6.2-sol"]["context_window"], default=True),
    _model("gpt-6.3-astra", "GPT-6.3 Astra", efforts=("low", "medium", "high", "xhigh", "max"), images=True,
           context=_PROFILES["gpt-6.3-astra"]["context_window"]),
    _model("gpt-6.2-astra", "GPT-6.2 Astra", efforts=("low", "medium", "high"), images=True,
           context=_PROFILES["gpt-6.2-astra"]["context_window"]),
    _model("gpt-6.1-sol", "GPT-6.1 Sol", efforts=("low", "medium", "high"), images=True,
           context=_PROFILES["gpt-6.1-sol"]["context_window"]),
    _model("gpt-6-astra", "GPT-6 Astra", efforts=("low", "medium", "high"), images=True,
           context=_PROFILES["gpt-6-astra"]["context_window"]),
)


def _team_spec(personal, name, provider_id, path):
    source = SPECS[personal]
    spec = {key: value for key, value in source.items()
            if key not in {"base_url", "probe", "env_key", "auth_header", "auth_scheme", "docs", "name", "method", "models",
                           "service_hosts", "storage_url", "key_url"}}
    spec.update(method=TEAM, name=name, personal=personal, team_provider=provider_id, gateway_path=path,
                models=[dict(m) for m in (_CODEX_TEAM_MODELS if personal == "codex_api" else source.get("models", ()))])
    if source["runtime"] == "codex":
        spec["env_key"] = TEAM_ENV_KEY
    if personal == "codex_api":
        spec["web_search"] = True  # As the personal OpenAI mode: Codex's native web search.
    return spec


SPECS.update({team: _team_spec(personal, name, provider_id, path)
              for personal, team, name, provider_id, path in _TEAM_ROUTES})

# Official provider MCP servers (method SUBSCRIPTION, OAuth 2.1 PKCE over Streamable HTTP):
# lets people sign in with their provider subscription credits instead of separate developer API keys.
_MCP_ROUTES = (
    # personal mode, mcp mode, display name, official MCP endpoint, allowlisted OAuth/MCP hosts
    ("tripo_api", "tripo_mcp", "Tripo Studio (MCP)", "https://msapi.tripo3d.ai/mcp",
     ("msapi.tripo3d.ai", "oauth.tripo3d.ai")),
    ("meshy_api", "meshy_mcp", "Meshy Studio (MCP)", "https://mcp.meshy.ai/mcp",
     ("mcp.meshy.ai", "api.meshy.ai", "www.meshy.ai")),
    ("magnific_api", "magnific_mcp", "Magnific (MCP)", "https://mcp.magnific.com",
     ("mcp.magnific.com", "auth.magnific.com")),
    ("higgsfield_api", "higgsfield_mcp", "Higgsfield (MCP)", "https://mcp.higgsfield.ai/mcp",
     ("mcp.higgsfield.ai", "higgsfield.ai", "clerk.higgsfield.ai", "auth.higgsfield.ai")),
    ("scenario_api", "scenario_mcp", "Scenario (MCP)", "https://mcp.scenario.com/mcp",
     ("mcp.scenario.com", "clerk.scenario.com")),
    ("fal_api", "fal_mcp", "fal (MCP)", "https://mcp.fal.ai/mcp-relay",
     ("mcp.fal.ai", "authkit.fal.ai")),
    ("kling_api", "kling_mcp", "Kling AI (MCP)", "https://kling.ai/mcp",
     ("kling.ai",)),
)


def _mcp_spec(personal, name, mcp_url, mcp_hosts):
    source = SPECS[personal]
    spec = {key: value for key, value in source.items()
            if key not in {"base_url", "probe", "env_key", "auth_header", "auth_scheme", "docs", "name", "method",
                           "models", "service_hosts", "storage_url", "key_url"}}
    spec.update(method="SUBSCRIPTION", name=name, personal=personal, mcp_provider=True, mcp_url=mcp_url,
                mcp_hosts=tuple(mcp_hosts), models=[dict(m) for m in source.get("models", ())])
    return spec


SPECS.update({mcp: _mcp_spec(personal, name, url, hosts)
              for personal, mcp, name, url, hosts in _MCP_ROUTES})

MODE_BY_CONNECTION = {(s["group"], s["provider"], s["method"]): mode for mode, s in SPECS.items()}
CODING_MODES = frozenset(m for m, s in SPECS.items() if s["group"] == CODING)
EXTERNAL_CODEX_MODES = frozenset(m for m, s in SPECS.items() if s.get("base_url") and s["group"] == CODING)
HTTP_MODES = frozenset(m for m, s in SPECS.items() if "probe" in s)
TEAM_MODES = frozenset(m for m, s in SPECS.items() if s["method"] == TEAM)
MCP_MODES = frozenset(m for m, s in SPECS.items() if s.get("mcp_provider"))
TEAM_PROVIDERS = frozenset(s["team_provider"] for s in SPECS.values() if s["method"] == TEAM)
# Codex modes that run through a process-local ``model_providers`` entry whose
# key is in the child's environment (no OpenAI login): personal third-party
# APIs and every team Codex mode.
CUSTOM_PROVIDER_MODES = EXTERNAL_CODEX_MODES | frozenset(m for m in TEAM_MODES if SPECS[m]["runtime"] == "codex")

# How the agent runtime treats a failed or silent model request, per model-provider wire (``wire_api``): a request with
# nothing for ``stream_idle_timeout_ms`` has failed, whether its response never started (no headers: the fork bounds
# that wait too since the 2.1.0 pin, on every HTTP streaming wire) or its stream went quiet, and a failed request (silent, broken partway, a dropped
# connection, a 5xx, a 429 or 503 with a retry delay) is re-sent up to ``stream_max_retries`` times. A re-send repeats
# the turn's recorded history, a finished tool call and its output included, so no tool runs twice. The runtime tells
# the host (``error`` with ``willRetry``), which keeps the host waiting and rules out its own resend (codex_retry). Every provider entry Angelo writes carries its
# wire's rules (``team_runtime.model_provider_entry``, ``endpoint_connections.provider_entry``), so no entry falls back
# to a runtime default the host cannot see. Each limit stays under the host's own give-up (turn_activity.IDLE_SECONDS,
# 600 s), or the runtime would re-send only after the host had ended the turn (tests: test_native_stream_silence). It
# bounds each window on its own: a response that starts just before the limit and then goes silent can pass the host's
# limit in all, and then the host gives up first, with its own message.
# doc/angelo/ai_providers.rst, "Silent model streams".
STREAM_SETTINGS = {
    # The runtime's own Responses rules, written out: no change for these providers.
    "responses": {"stream_idle_timeout_ms": 300000, "stream_max_retries": 5},
    # Gemini thinks without streaming anything for long stretches. The longest quiet stretch of a healthy turn in the
    # 2.0.0 and 2.1.0 gate records was 168 s (697 completed Gemini turns, p99 102 s); its longest healthy wait for a
    # response to start (its headers come with its first output) was 179.8 s (688 requests, p99 83.5 s). It is time with nothing visible in
    # the chat; a runtime event the chat does not show ends a stream's silence but not the stretch, so no healthy
    # stream was silent longer. 360 s is about twice that and stays 240 s under the host's limit. One re-send: each
    # repeats the whole prompt (mostly cached) and its thinking. Before this the wire waited 900 s with no re-send,
    # longer than the host, so a request that went silent after a tool was never re-sent (9 of 742 gate turns).
    "gemini": {"stream_idle_timeout_ms": 360000, "stream_max_retries": 1},
}


# An organization's own model server (a custom endpoint: often self-hosted, llama.cpp, vLLM or Ollama, or behind a
# buffering proxy) may hold its response headers through a prompt prefill whose length Angelo cannot know, on any wire.
# Before the fork's 2.1.0 pin only the host's 600 s bounded that wait. Its limit therefore stays just under the host's
# (570 s: 30 s for the runtime's error to reach the host), so no wait the host would have waited out is cut sooner
# by more than that, and it is re-sent once: a re-send repeats the whole prefill, so more cannot help a slow server
# and would only multiply its cost. The limit outlasts every hosted wire's.
ENDPOINT_STREAM_SETTINGS = {"stream_idle_timeout_ms": 570000, "stream_max_retries": 1}


def stream_settings(wire, endpoint=False):
    """The provider entry fields of ``wire``'s silent-stream rules (``STREAM_SETTINGS``), or an organization's own
    server's (``ENDPOINT_STREAM_SETTINGS``) with ``endpoint``. A wire without rules raises ``KeyError``: a provider on
    it would otherwise run on a limit the host never checked."""
    rules = dict(STREAM_SETTINGS[wire])
    return dict(ENDPOINT_STREAM_SETTINGS) if endpoint else rules


# Custom model endpoints (method ENDPOINT, doc/angelo/ai_providers.rst "Custom model endpoints"): an organization's
# own model server, a mode per endpoint and format (``endpoint_connections``). They are resolved at run time and are
# in none of the sets above, which list only the registry's own modes: a caller that must include them asks
# ``is_coding_mode``, ``custom_provider`` or ``organization_mode`` instead.
ENDPOINT = "ENDPOINT"


def is_endpoint(mode):
    """Whether ``mode`` names a custom endpoint format (``endpoint_connections.mode_for``)."""
    from .endpoint_connections import is_endpoint as matches
    return matches(mode)


def is_coding_mode(mode):
    """A coding connection's mode: the registry's own, or a custom endpoint's (removed endpoints included, so a
    saved chat on one keeps its connection and reports why it can't run)."""
    return mode in CODING_MODES or is_endpoint(mode)


def custom_provider(mode):
    """Whether a Codex mode runs through a process-local ``model_providers`` entry with its key in the child's
    environment (``CUSTOM_PROVIDER_MODES``, or a custom endpoint)."""
    if mode in CUSTOM_PROVIDER_MODES:
        return True
    from .endpoint_connections import runtime_of
    return is_endpoint(mode) and runtime_of(mode) == "codex"   # anthropic-messages runs on Claude Code instead.


def organization_mode(mode):
    """A connection the organization provides (a team one through the gateway, or its own endpoint): never a
    personal one, so the policy's ``AllowPersonalConnections`` doesn't refuse it. A personal endpoint (one the
    person added, ``endpoint_connections.is_personal``) is a personal connection."""
    if mode in TEAM_MODES:
        return True
    from .endpoint_connections import is_personal
    return is_endpoint(mode) and not is_personal(mode)


def profile_model(profile):
    """The registry's coding model entry for an Angelo model id (``model_profiles.MODELS``), or None: what a custom
    endpoint's model mapped to it inherits (efforts, images, context)."""
    for entry in list(_CODEX_TEAM_MODELS) + [m for s in SPECS.values() if s["group"] == CODING for m in s.get("models", ())]:
        if entry["id"] == profile:
            return entry
    return None


# A flat-rate coding-plan key (for example Kimi Code or MiniMax M Plan) is a
# connection spec with "plan_terms": {"note": <one short line>, "url": <the
# plan's terms page>}. People may connect their own plan; AI Providers shows the
# note, and automated benchmarks refuse such connections and use the provider's
# pay-per-token API instead (doc/angelo/model_routing.rst).


def model_kind(mode, model):
    """IMAGE, 3D or VIDEO: what ``model`` makes on connection ``mode`` (its own ``kind``, else its connection's)."""
    spec = spec_for(mode)
    found = next((m for m in spec.get("models", ()) if m["id"] == model), {})
    return found.get("kind") or spec.get("kind")


def plan_terms(mode):
    """The flat plan's usage-terms note of a connection mode, or None."""
    return spec_for(mode).get("plan_terms")


def runtime_wire(mode):
    """The model-provider wire a coding mode needs beyond Codex's own Responses wire (``agent_runtime.json``
    ``wire_apis``: Gemini's), or None."""
    from . import agent_runtime
    wire = spec_for(mode).get("wire_api")
    return wire if wire and wire != agent_runtime.DEFAULT_WIRE else None


def available(mode):
    """Whether this build can run ``mode``: a mode on a wire only Angelo's agent runtime adds is offered only when
    the pinned runtime declares that wire, so no build lists a connection its runtime would fail on at the first
    turn."""
    spec = spec_for(mode)
    if spec.get("unavailable"):
        return False
    if not enabled_in_feed(mode):
        return False
    wire = runtime_wire(mode)
    if not wire:
        return True
    from . import agent_runtime
    return agent_runtime.supports_wire(wire)


def enabled_in_feed(mode, directory=None):
    """Whether the signed update feed allows this mode's UI to be shown."""
    spec = spec_for(mode)
    switch = spec.get("remote_switch")
    if switch:   # One a release manager can turn off without a release (remote_features).
        from . import remote_features
        return remote_features.enabled(switch, directory)
    return True


def key_family(mode):
    """The account family whose one API key serves several connection modes (a Google AI Studio key: Gemini
    Images and the Gemini coding agent), or None: such connections may share one key (``shared_keys``)."""
    return spec_for(mode).get("key_family")


def spec_for(mode):
    try:
        return SPECS[mode]
    except KeyError:
        pass
    from .endpoint_connections import spec
    found = spec(mode)
    if found is not None:
        return found
    raise ValueError("Unknown AI connection type")


def person_turns_only(mode):
    """Whether ``mode`` runs only the person's own chat messages: never a helper consultation, a collaborator, AI
    Enhance, a connected app's task or a request Angelo sends by itself (``gemini_subscription``: Google's terms)."""
    try:
        return bool(spec_for(mode).get("person_turns_only"))
    except ValueError:
        return False


def runtime_kind(mode):
    spec = spec_for(mode)
    if spec.get("unavailable"):
        raise ValueError(Text(spec["unavailable"]))
    runtime = spec["runtime"]
    if not runtime:
        raise ValueError("Media generation connections cannot run coding agents")
    return runtime


def provider_items(group):
    providers = dict.fromkeys(s["provider"] for m, s in SPECS.items()
                              if s["group"] == group and s["method"] != TEAM and not s.get("connect_only")
                              and available(m))
    return [(p, PROVIDER_NAMES[p], "Connect to " + PROVIDER_NAMES[p]) for p in providers]


_CHOICE_ITEMS = {}


def provider_choice_items(group):
    """``provider_items`` for a Blender enum, computed whenever the form asks: a provider's availability changes
    while the app runs (a remote switch the signed feed turns off or back on, ``remote_features``; the runtime's
    wires). Blender needs the strings of the enum items it shows to stay alive, so each distinct list is kept (a
    handful per group) and an unchanged one is the same object."""
    items = provider_items(group)
    return _CHOICE_ITEMS.setdefault((group, tuple(items)), items)


def methods(group, provider):
    """Methods a person can add in the New connection form; team connections come from signing in."""
    return tuple(s["method"] for m, s in SPECS.items()
                 if s["group"] == group and s["provider"] == provider and s["method"] != TEAM
                 and not s.get("connect_only") and available(m))


def is_coding(record):
    return spec_for(record["mode"])["group"] == CODING


def is_team(mode):
    return spec_for(mode)["method"] == TEAM


def is_mcp(mode):
    """Whether ``mode`` connects to an official provider MCP server over OAuth 2.1 + Streamable HTTP."""
    return bool(spec_for(mode).get("mcp_provider"))


def uses_key(mode):
    """Whether ``mode`` authenticates with a user-supplied key (pay-per-token API key or key-authenticated plan)."""
    spec = spec_for(mode)
    return spec["method"] == "API_KEY" or bool(spec.get("key_auth"))


def is_native_signin(mode):
    """Whether ``mode`` authenticates through browser sign-in (official CLI or provider MCP OAuth; no key field)."""
    spec = spec_for(mode)
    return spec["method"] == "SUBSCRIPTION" and not spec.get("key_auth")


def service_mode(mode):
    """The personal mode whose request formats a mode uses (itself for a personal mode)."""
    return spec_for(mode).get("personal", mode)


def team_mode(mode):
    """The team counterpart of a personal mode, or None."""
    return next((m for m, s in SPECS.items() if s["method"] == TEAM and s.get("personal") == mode), None)


def mcp_mode(mode):
    """The official MCP subscription counterpart of a personal mode, or None."""
    return next((m for m, s in SPECS.items() if s.get("mcp_provider") and s.get("personal") == mode), None)


def billing_kind(mode):
    """``API_KEY`` for pay-per-token connections (an org's keys included), else ``SUBSCRIPTION``."""
    return "API_KEY" if spec_for(mode)["method"] in {"API_KEY", TEAM, ENDPOINT} else "SUBSCRIPTION"


# The words of a usage label (``account · model · billing · ...``): English on the call, in logs and in the worker
# mirror; an approval card translates each where it draws the label (``studio_approvals.usage_line``).
USAGE_SEPARATOR = " · "
API_BILLING, TEAM_BILLING, SUBSCRIPTION = n_("API billing"), n_("Angelo team"), n_("Subscription")
UNVERIFIED, STANDING_CONSENT, PRICE_UNKNOWN = n_("unverified access"), n_("standing consent"), n_("price unknown")
SUBSCRIPTION_USAGE = n_("subscription usage")   # The AI Enhance label's (studio_host.enhancer).
LOCAL_ACCOUNT = n_("OpenCode account")
LOCAL_CLI_ACCOUNT = n_("Local CLI account")
USAGE_WORDS = frozenset({LOCAL_ACCOUNT, LOCAL_CLI_ACCOUNT, API_BILLING, TEAM_BILLING, SUBSCRIPTION, UNVERIFIED,
                         STANDING_CONSENT, PRICE_UNKNOWN, SUBSCRIPTION_USAGE})


def billing_label(mode):
    method = spec_for(mode)["method"]
    if method == "LOCAL":
        return LOCAL_ACCOUNT if mode == "opencode" else LOCAL_CLI_ACCOUNT
    return {"API_KEY": API_BILLING, TEAM: TEAM_BILLING, ENDPOINT: API_BILLING}.get(method, SUBSCRIPTION)
