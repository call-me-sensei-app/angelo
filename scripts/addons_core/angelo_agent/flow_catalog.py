# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The generation catalog as Generation Flows read it: each kind's accounts and models, connected kinds, and one exact
account/model. Moved out of ``flow_host`` (which re-exports these, so its callers are unchanged) to keep it within the
module size limit."""

from .studio_state import MEDIA_KINDS


def catalog_entries(kind):
    from . import model_routes, studio, ui
    return [dict(entry, kind=kind, **model_routes.catalog_metadata(entry))
            for entry in studio.model_options(kind, ui.generation_connections(), ui.generation_health())]


def connected_kinds():
    """The kinds ("IMAGE", "3D", "VIDEO") with at least one connected generation account and model."""
    return {kind for kind in MEDIA_KINDS if any(entry["ready"] for entry in catalog_entries(kind))}


def catalog(connection_id, model):
    """The catalog entry for an exact account/model, with its kind and reference limit."""
    from .studio_agent import capabilities
    for kind in MEDIA_KINDS:
        for entry in catalog_entries(kind):
            if entry["connection"] == connection_id and entry["id"] == model:
                return dict(entry, references_max=capabilities(entry["mode"], model).get("references_max"))
    return None


def _catalog():
    """The generation catalog as the surfaces here read it (flow nodes, Media Studio, the chat's cards): every kind's
    accounts and models, ready or not. Nobody announces a change in it (a key checked, an account connected or
    signed out), so the refresh compares it."""
    return {kind: catalog_entries(kind) for kind in MEDIA_KINDS}
