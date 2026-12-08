# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A connection store holding only the connections a billed run uses (no Blender; stdlib only).

A bench machine's store holds every connection its runs might need. A run that uses some of them handed the app the
whole store, so ``provider_isolation.check_billed`` (which checks every subscription in a store, and must) refused it
whenever an unused one was not signed in: on 2026-11-26 a Claude-only live run was refused for a Codex connection
with no ``auth.json``. ``subset(source, identities, destination)`` writes a store with just the named connections, and
the run hands the app, and the check, that store instead. The check itself is unchanged: every connection the run uses
is still verified at its account.

Each subscription connection keeps its CLI profile where it is: its record names that folder (``native_profile``),
as the app's own ``ConnectionStore.import_metadata`` records it, so no credential is copied or moved. The store's other
fields are kept; the app's read-back copies (``connections.json.*``) are not, so it reads only the subset. Each such
folder is also listed in the store's retained-profile list (``private_roots.RETAINED_PROFILES``), as the app leaves it
after an import: C's private folders are named at startup from that list, before the connections are read, and a
runtime starts only with its profile inside them (``storage.private_profile``; hbm-opus, 2026-11-26: "A model runtime
starts only with its profile in Angelo's own folders").
"""

import json
import os
import uuid
from pathlib import Path

CONNECTIONS = "connections.json"
RETAINED = "retained-native-profiles.json"   # private_roots.RETAINED_PROFILES: the profiles kept outside the store.
FAMILIES = {"codex_": "codex-profile", "claude_": "claude-profile"}   # As provider_accounts and the app lay them out.


def _identity(value):
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        return None


def subset(source, identities, destination):
    """Write a store at ``destination`` (a new folder) holding only the connections ``identities`` names from the store
    at ``source``; returns ``destination``. Raises ``ValueError`` when one is not in ``source``."""
    source, destination = Path(source).absolute(), Path(destination)
    stored = json.loads((source / CONNECTIONS).read_text(encoding="utf-8"))
    wanted = {_identity(value) for value in identities}
    if None in wanted:
        raise ValueError("a connection id is not a UUID")
    kept = []
    for record in stored.get("connections", []):
        identity = _identity(record.get("id")) if isinstance(record, dict) else None
        if identity not in wanted:
            continue
        record = dict(record)
        mode = str(record.get("mode", ""))
        family = next((name for prefix, name in FAMILIES.items() if mode.startswith(prefix)), None)
        if family and mode.endswith("_subscription") and not record.get("reuse_native") \
                and not record.get("native_profile"):
            record["native_profile"] = str(source / family / identity)   # Where its sign-in already is.
        kept.append(record)
    missing = wanted - {_identity(record.get("id")) for record in kept}
    if missing:
        raise ValueError("%d connection(s) are not in %s" % (len(missing), source))
    destination.mkdir(parents=True, mode=0o700)
    text = json.dumps(dict(stored, connections=kept), indent=2)
    (destination / CONNECTIONS).write_text(text, encoding="utf-8")
    profiles = [record["native_profile"] for record in kept if record.get("native_profile")]
    (destination / RETAINED).write_text(json.dumps(profiles), encoding="utf-8")
    if os.name != "nt":
        for name in (CONNECTIONS, RETAINED):
            os.chmod(destination / name, 0o600)
    return destination
