# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Connections a live evaluation uses without copying a signed-in profile (``eval_live_agent``).

* ``team_connection``: the signed-in team's connection, used in place in a profile dedicated to it;
* ``personal_server``: a personal model server on the person's own network (doc/angelo/ai_providers.rst, "Personal
  model servers"), copied as its one endpoint entry, never with a key.

``Refusal`` is the reason a run must not start; ``eval_live_agent`` re-exports all three.
"""

import json
from pathlib import Path

import eval_live_tasks as live


class Refusal(ValueError):
    """A reason the run must not start; nothing billed has happened."""


def team_connection(source_directory, mode):
    """The signed-in team's connection of ``mode``, used in place in a profile dedicated to it.

    The trial restores the team sign-in from that profile's OS key-store item
    (as at a normal launch), so nothing is copied; the profile must hold no
    stored connection, so the trial can only use the team's.
    """
    from angelo_agent.connections import ConnectionStore
    source = Path(source_directory)
    if not source.is_dir():
        raise Refusal("No team profile at %s" % source)
    if ConnectionStore(source).records:
        raise Refusal("A team run uses its profile in place: --source-connections-dir must hold no stored connection. "
                      "Prepare a dedicated profile (ANGELO_CONNECTIONS_DIR=<it>) and sign in to the team there.")
    return {"id": live.TEAM_PREFIX + mode, "name": "Angelo team", "mode": mode, "reuse_native": False,
            "in_place": str(source.resolve())}


def personal_server(source, connection_id, destination):
    """A personal model server's connection (doc/angelo/ai_providers.rst, "Personal model servers"), copied as its one
    endpoint entry into a new private store, or None when ``connection_id`` names none. A server on the person's own
    network with no key: nothing is billed and no login is read, so the trial needs no real-provider opt-in. A server
    added with a key is refused: keys are never copied, and the trials never read a key store."""
    from angelo_agent import endpoint_connections, personal_endpoints
    endpoints, _left_out, _state = personal_endpoints.load(source)
    found = next(((e, f) for e in endpoints for f, _form in e.formats
                  if endpoint_connections.personal_connection_id(endpoint_connections.mode_for(e.id, f, personal=True))
                  == connection_id), None)
    if found is None:
        return None
    endpoint, format_id = found
    if endpoint.credential != "none":
        raise Refusal("Personal server %s was added with a key; trials never copy keys. Use a server that checks none"
                      % endpoint.name)
    entry = next(e for e in json.loads(personal_endpoints.path_in(source).read_text())["endpoints"]
                 if isinstance(e, dict) and e.get("id") == endpoint.id)
    destination = Path(destination)
    if destination.exists() and any(destination.iterdir()):
        raise Refusal("The isolated connection directory must be new and empty")
    from angelo_agent.connections import MODES, ConnectionStore
    store = ConnectionStore(destination)
    store.ignored_native_modes = set(MODES.values())   # No suggestion reusing the developer's own sign-in.
    store.save()
    personal_endpoints.add(destination, entry)
    return {"id": connection_id, "name": endpoint.name, "mode": endpoint_connections.mode_for(endpoint.id, format_id,
                                                                                              personal=True),
            "reuse_native": False, "personal": endpoint.base_url}
