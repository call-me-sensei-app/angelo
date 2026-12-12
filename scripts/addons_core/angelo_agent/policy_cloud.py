# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Whether the Codex cloud policy a running runtime holds is one Angelo has read (policy_deny_read; Codex review of
053c0c7c35a, MUST 1).

Codex 0.171 fetches its organization's cloud policy only for a ChatGPT account whose plan gets managed configuration
(cloud-config ``chatgpt.rs`` ``plan_requires_managed_config``: business, enterprise, education and sci plans,
``CLOUD_PLANS``). It holds that policy in memory and caches it in its CODEX_HOME (``cloud-config-bundle-cache.json`` or
``managed-config-<namespace>.json``, an hour's lifetime); a cache write can fail while the runtime still applies what
it fetched, so an absent cache proves nothing. So, once the runtime has started and said its account
(``account/read``), and before any thread opens or any request is sent on it (``policy_gate``): for such an account
Angelo requires a cache for **that account** that hasn't expired, which its startup uses instead of fetching
(``load_valid_cached_bundle``), and whose rules ``policy_sources`` reads. Without one the policy can't be established
and the chat is refused. An API-key account, or a plan that gets no managed configuration (Codex's list, exactly),
has no cloud policy. Standard library only; no bpy.
"""

import base64
import json
from datetime import datetime, timezone
from pathlib import Path

from .ui_text import n_

# Plans Codex 0.171 fetches managed configuration for, exactly (cloud-config chatgpt.rs plan_requires_managed_config:
# is_business_like, is_education_like, Enterprise, Sci, SciPlus; serde names of codex_protocol::account::PlanType).
CLOUD_PLANS = frozenset({"business", "ent26", "enterprise_cbp_automation", "enterprise_cbp_usage_based", "edu",
                         "edu_plus", "edu_pro", "enterprise", "sci", "sci_plus"})
UNCONFIRMED = n_("Angelo couldn't confirm it is current for this account")
READ_LIMIT = 1 << 20


def applies(account):
    """Whether ``account`` (``account/read``'s) holds a cloud policy: a ChatGPT one on a plan in ``CLOUD_PLANS``."""
    if not isinstance(account, dict) or account.get("type") != "chatgpt":
        return False
    return str(account.get("planType") or "").lower() in CLOUD_PLANS


def plan(home):
    """The ChatGPT plan of ``home``'s sign-in (auth.json's id token), "" for a sign-in without one, None when ``home``
    holds no ChatGPT sign-in (none, or an API key)."""
    try:
        with open(Path(home) / "auth.json", "rb") as handle:
            data = json.loads(handle.read(READ_LIMIT))
        tokens = data.get("tokens") if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None
    if not isinstance(tokens, dict):
        return None
    auth = _claims(tokens.get("id_token")).get("https://api.openai.com/auth") or {}
    return str(auth.get("chatgpt_plan_type") or "")


def capable(home):
    """Whether a Codex start with this CODEX_HOME fetches a cloud policy: a ChatGPT sign-in on a plan in
    ``CLOUD_PLANS``. A start whose sign-in Angelo can't read is decided before it starts, as any other; the account
    it then says (``account/read``) decides again before any thread (``policy_gate.note_account``)."""
    found = plan(home)
    return found is not None and found.lower() in CLOUD_PLANS


def _claims(token):
    try:
        payload = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (AttributeError, IndexError, ValueError):
        return {}


def identity(home):
    """``(chatgpt_user_id, account_id)`` of the ChatGPT sign-in in ``home``'s auth.json, or None when unknown."""
    try:
        with open(Path(home) / "auth.json", "rb") as handle:
            data = json.loads(handle.read(READ_LIMIT))
        tokens = data["tokens"]
        account = tokens.get("account_id")
        auth = _claims(tokens.get("id_token")).get("https://api.openai.com/auth") or {}
        user = auth.get("chatgpt_user_id") or auth.get("user_id")
        account = account or auth.get("chatgpt_account_id")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return (user, account) if isinstance(account, str) and account else None


def _current(path, who, now):
    try:
        with open(path, "rb") as handle:
            payload = json.loads(handle.read(READ_LIMIT))["signed_payload"]
        if payload["version"] != 1 or not isinstance(payload["bundle"], dict):
            return False
        expires = datetime.fromisoformat(str(payload["expires_at"]).replace("Z", "+00:00"))
        if expires.tzinfo is None or expires <= now:
            return False
        user, account = who
        return payload.get("account_id") == account and (user is None or payload.get("chatgpt_user_id") in (None, user))
    except (OSError, ValueError, KeyError, TypeError):
        return False


def confirmed(home, now=None):
    """Whether ``home`` holds an unexpired cloud policy cache for its own sign-in."""
    who = identity(home)
    if who is None:
        return False
    now = now or datetime.now(timezone.utc)
    try:
        names = [entry.name for entry in Path(home).iterdir()]
    except OSError:
        return False
    for name in names:
        folded = name.lower()   # Codex opens its fixed name on a case-insensitive volume too (review MUST 7).
        if folded == "cloud-config-bundle-cache.json" or (folded.startswith("managed-config-")
                                                          and folded.endswith(".json")):
            if _current(Path(home) / name, who, now):
                return True
    return False
