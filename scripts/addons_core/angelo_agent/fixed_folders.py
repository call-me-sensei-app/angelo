# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The folders outside Angelo's private ones that its own writers use by default, in one registry
(doc/angelo/script_confinement.rst, "Angelo's own I/O": a folder named before any script region).

C answers "writable" for every path until the first script region begins in the process; from then on Angelo's own
writers may write only inside its private folders, what it made, what the person chose, and the folders named here
(``owned_paths.register_writable``, refused once a region began). A folder missing from this registry works until a
script runs and is refused from then on, by timing: the Media Studio library beside a named account store, the
external CLI's socket folder, Blender's online Essentials cache and an unsaved document's downloads folder each were
(the break-it of bf9e33456ea). So:

* every such folder is an entry of ``ENTRIES`` (a name and a resolver that reads only the environment and Blender's
  own paths, which no script changes); ``register_all`` resolves and registers each at startup
  (``script_confinement_blender.register_fixed_folders``, before any script region);
* each writer takes its folder through ``register`` (normalized: C refuses a ``..`` part; once per path per process:
  draws call some of these), so a folder resolved later than startup is still named the same way, and a refusal is
  logged once instead of failing silently;
* this module is the only caller of ``owned_paths.register_writable`` (pinned by test_native_fixed_folders), and
  ``test_blender_fixed_folders`` runs a script first, then writes into every entry.
"""

import logging
import os
from pathlib import Path

from . import owned_paths

_LOG = logging.getLogger(__name__)
_registered = {}   # Normalized path -> whether C took it (once per path per process).
at_startup = {}    # Entry name -> the path ``register_all`` registered, or None when it resolves to nothing here.


def register(path):
    """``path`` normalized, named for C once per process (``register_writable``); returns the normalized Path. A
    refusal is logged once: from then on Angelo's own writes there are refused after a script ran."""
    path = Path(os.path.normpath(os.fspath(path)))
    if path not in _registered:
        _registered[path] = bool(owned_paths.register_writable(path))
        if not _registered[path]:
            _LOG.warning("Angelo: the folder %s could not be named for Angelo's own writes (%s); writing there is "
                         "refused once a script ran", path.name, _why_refused())
    return path


def _why_refused():
    """The cause of a refused registration, for the log: C refuses all of them while its change record can't be read
    (the review of 9533c52a698, NIT-2), else one of the folder's own causes."""
    if owned_paths.changes_unreadable():
        return ("Angelo's record of what scripts changed can't be read, so no folder is named; check that "
                "angelo_agent_changed.txt in Angelo's state folder is readable and writable")
    return "a link a script made on the way, a folder too wide, or a script already ran in this session"


def registered(path):
    """Whether ``path`` (normalized) was named for C in this process."""
    return _registered.get(Path(os.path.normpath(os.fspath(path))), False)


def _library():
    from . import studio_state
    return studio_state.library_directory()


def _updates():
    from . import update_ready
    return update_ready.directory()


def _cli_runtime():
    from . import external_cli
    return external_cli.runtime_directory()


def _motion():
    from . import motion_install
    return motion_install.root()


def _base_meshes():
    from . import base_mesh_downloads
    return base_mesh_downloads.root()


def _components():
    from . import component_packs_spec
    return component_packs_spec.root()


def _essentials_cache():
    import bpy
    return Path(bpy.types.AssetLibrary.online_assets_cache_path())


def _unsaved_downloads():
    import bpy
    from . import download_folders
    return download_folders.unsaved_base(bpy)


# name -> resolver: a Path, or None when this build or platform has no such folder.
ENTRIES = {
    "library": _library,                      # Media Studio's records, assets, flow recipes (studio_state).
    "updates": _updates,                      # What Restart to update stages (update_ready).
    "cli_runtime": _cli_runtime,              # The external CLI/MCP socket folder (external_cli).
    "motion": _motion,                        # Generated motion's models and runtime (motion_install).
    "base_meshes": _base_meshes,              # Optional Human Base Meshes cache (base_mesh_downloads).
    "components": _components,                # Optional UI language & Cycles GPU kernel packs (component_packs_download).
    "essentials_cache": _essentials_cache,    # Blender's online Essentials listing (blender_assets).
    "unsaved_downloads": _unsaved_downloads,  # An unsaved document's downloads (download_folders).
}


def resolve(name):
    """The entry's folder now (registered), or None when it has none here."""
    try:
        found = ENTRIES[name]()
    except Exception:   # noqa: BLE001 - not set up in this build or environment: nothing to register.
        _LOG.debug("Angelo: the fixed folder %s does not resolve here", name, exc_info=True)
        return None
    return register(found) if found else None


def register_all():
    """Every entry, at startup, before any script region (C refuses a registration after one)."""
    for name in ENTRIES:
        at_startup[name] = resolve(name)
