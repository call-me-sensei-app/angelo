# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Credential-scoped service bindings shared by Studio and approved chat tools.

Creating a binding NEVER makes a generation request. Both surfaces must show
the billable action before using it; a connection is not approval to generate.

A personal binding holds the connection's API key and the provider's own
base URL. A team binding (``bind_team_generation``) holds the gateway route of
the same provider and asks the signed-in team account for a current access
token for each request, so a long 3D job outlives the 10-minute token; its
request formats are those of the personal counterpart (``service_mode``).
"""

import hashlib
from dataclasses import dataclass, field
from .api_connections import clean_key
from .provider_registry import GENAI, TEAM, is_mcp, service_mode, spec_for
from .ui_text import n_


ENDPOINTS = {
    "openai_images_api": {"image": "/images/generations", "edit": "/images/edits"},
    "gemini_images_api": {"image": "/interactions", "text": "/interactions"},
    "seedream_api": {"image": "/images/generations"},
    "tripo_api": {"text_to_3d": "/generation/text-to-model", "image_to_3d": "/generation/image-to-model"},
    "meshy_api": {"text_to_3d": "/openapi/v2/text-to-3d", "image_to_3d": "/openapi/v1/image-to-3d"},
}
# What each provider's binding runs, by the job's kind (a team binding's service is its personal counterpart's): a
# job on any other pair is refused before anything is sent, never run on another provider's API (which bills that one).
ROUTES = frozenset({("IMAGE", "openai_images_api"), ("IMAGE", "gemini_images_api"), ("IMAGE", "seedream_api"),
                    ("IMAGE", "fal_api"), ("IMAGE", "higgsfield_api"), ("IMAGE", "scenario_api"), ("IMAGE", "magnific_api"),
                    ("3D", "tripo_api"), ("3D", "meshy_api"), ("3D", "fal_api"),
                    ("VIDEO", "seedream_api"), ("VIDEO", "fal_api"), ("VIDEO", "model_studio_api"),
                    ("VIDEO", "higgsfield_api"), ("VIDEO", "kling_api")})


def require_route(kind, binding):
    """Raise ``ValueError`` unless ``binding``'s own provider runs ``kind`` jobs (``ROUTES``)."""
    if (kind, binding.service) not in ROUTES:
        raise ValueError(n_("This operation isn't supported by that generation provider"))


@dataclass(frozen=True)
class GenerationBinding:
    connection_id: str
    mode: str
    model_ids: tuple
    verified: bool
    _credential: str = field(repr=False)
    base_url: str = ""  # Team: the gateway route; personal: "" (the provider's own base URL).
    # Team only: the account's ``access_token(stale="")`` and ``redact``, and the grant/org scope.
    _tokens: object = field(default=None, repr=False, compare=False)
    scope: str = field(default="", repr=False)
    mcp: bool = False

    @property
    def team(self):
        return self._tokens is not None and not self.mcp

    @property
    def service(self):
        """The personal mode whose request formats this binding uses."""
        return service_mode(self.mode)

    def url(self, route):
        return (self.base_url or spec_for(self.mode)["base_url"]) + route

    def storage_url(self, route):
        """A provider storage route (fal uploads on rest.fal.ai); a team binding's gateway route serves both."""
        return (self.base_url or spec_for(self.mode)["storage_url"]) + route

    def endpoint(self, operation, model):
        if model not in self.model_ids:
            raise ValueError(n_("This model is not available on the selected generation connection"))
        try:
            route = ENDPOINTS[self.service][operation]
        except KeyError:
            raise ValueError(n_("This operation isn't supported by that generation provider")) from None
        return self.url(route.format(model=model))

    def request_headers(self, stale=None):
        """Headers for ONE request; a team binding renews the token when ``stale`` holds refused headers."""
        if self.team:
            refused = (stale or {}).get("Authorization", "").removeprefix("Bearer ")
            # Only a token of the account this binding was made for (its scope): never another organization's.
            return {"Authorization": "Bearer " + self._tokens.access_token(stale=refused, owner=self.scope)}
        spec = spec_for(self.mode)
        header = spec.get("auth_header", "Authorization")
        scheme = spec.get("auth_scheme", "Bearer")
        if header == "Authorization" and scheme == "Basic" and (":" in self._credential or self._credential.startswith("Basic ")):
            from . import scenario_models
            return scenario_models.basic_auth_header(self._credential)
        return {header: self._credential if header != "Authorization" else scheme + " " + self._credential}

    def redact(self, text):
        text = str(text)
        if self._credential:
            text = text.replace(self._credential, "[REDACTED]")
            if self.service == "scenario_api":
                from . import scenario_models
                text = scenario_models.redact_text(text, credential=self._credential)
        return self._tokens.redact(text) if self._tokens is not None else text

    def scope_digest(self):
        """Changes when the credential's scope does (a replaced key, another team grant, or MCP session), not per token."""
        return hashlib.sha256((self.scope if (self.team or self.mcp) else self._credential).encode()).hexdigest()


def bind_generation(record, api_key, health):
    spec = spec_for(record["mode"])
    if spec["group"] != GENAI or spec["method"] == TEAM:
        raise ValueError(n_("Choose a media generation connection, not a coding account"))
    credential = clean_key(api_key, mode=record["mode"])
    if not health or health.state not in {"verified", "configured"} or not health.models:
        raise ValueError(n_("Check this API connection in AI Providers before using it"))
    # A Seedream or Model Studio binding is explicitly unverified until the first user-requested
    # generation; it never inherits another provider's key or billing route.
    base_url = ""
    if spec.get("workspace_host"):
        from . import alibaba_models
        base_url = alibaba_models.workspace_base_url(record.get("workspace_id"), record.get("region"))
    return GenerationBinding(record["id"], record["mode"], tuple(m["id"] for m in health.models), health.verified,
                             credential, base_url=base_url)


def bind_team_generation(record, health, gateway_url, tokens, scope):
    """A team connection's binding: ``gateway_url`` is the configured gateway origin.

    ``tokens`` is the signed-in ``TeamAccount``; ``scope`` identifies its grant
    (organization and person) for approval signatures.
    """
    spec = spec_for(record["mode"])
    if spec["group"] != GENAI or spec["method"] != TEAM:
        raise ValueError(n_("Choose a team media generation connection"))
    if not health or health.state not in {"verified", "configured"} or not health.models:
        raise ValueError(n_("This team connection isn't available; open AI Providers"))
    return GenerationBinding(record["id"], record["mode"], tuple(m["id"] for m in health.models), health.verified,
                             "", gateway_url + spec["gateway_path"], tokens, scope)


def bind_mcp_generation(record, health, tokens, scope):
    """An official provider MCP connection's binding (OAuth 2.1 subscription credits over Streamable HTTP)."""
    spec = spec_for(record["mode"])
    if spec["group"] != GENAI or not is_mcp(record["mode"]):
        raise ValueError(n_("Choose an MCP media generation connection"))
    if tokens is None or not health or health.state != "verified" or not health.models:
        raise ValueError(n_("Sign in to this MCP connection in AI Providers before using it"))
    return GenerationBinding(record["id"], record["mode"], tuple(m["id"] for m in health.models), health.verified,
                             "", spec["mcp_url"], tokens, scope, mcp=True)


def gemini_text_binding(record, api_key):
    """A personal Gemini key for AI Enhance text (no model catalog check)."""
    if service_mode(record["mode"]) != "gemini_images_api" or spec_for(record["mode"])["method"] == TEAM:
        raise ValueError(n_("Choose a Gemini connection for AI Enhance"))
    return GenerationBinding(record["id"], record["mode"], (), False, clean_key(api_key, mode=record["mode"]))
