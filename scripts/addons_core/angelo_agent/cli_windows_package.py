# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The package tree an npm CLI's script belongs to: the folder Angelo's preload keeps its Node to
(``cli_windows._scoped``), re-exported by ``cli_windows`` (doc/angelo/ai_providers.rst, "npm shims never run")."""

import json
import os
from pathlib import Path


def package_root(script):
    """The folder holding ``script``'s package tree, as narrow as its layout allows (NIT-R3-4, and the final-head
    review of d4bc8a7db11, NIT-2: the whole npm prefix made every global tool beside the CLI "the CLI's own"):

    * in pnpm's ``.pnpm`` store, the folder holding the store: pnpm's global folder (``global/5``, the store beside
      its ``node_modules`` of links) or a project's ``node_modules``. A package's dependencies are links to other
      store entries, which Node loads by their real paths (final-head review of b62dfc4c7b7, SHOULD-1: the store's
      ``<pkg>@<version>`` folder held none of them). It holds every package pnpm installed there, as pnpm's default
      hoisting (``.pnpm/node_modules``) lets each load (NIT-6 of ae43d0016b2). A path through pnpm's links is
      followed into the store first;
    * else under a ``node_modules``, the package's own folder (``node_modules/<name>`` or
      ``node_modules/@scope/<name>``) when it keeps its dependencies nested, as ``npm install -g`` does; the folder
      above the outermost ``node_modules`` when one of them sits beside it instead (hoisted, as Yarn classic's
      global folder);
    * else the folder of the nearest ``package.json`` above it (a CLI cloned with git, its dependencies in its own
      ``node_modules``), else the script's own folder."""
    script = Path(script)
    store = next((folder for folder in reversed(script.parents) if folder.name.lower() == ".pnpm"), None)
    if store is not None:
        return store.parent
    real = Path(os.path.realpath(script))
    if real != script and any(part.lower() == ".pnpm" for part in real.parts):
        return package_root(real)   # pnpm's node_modules/<pkg> is a link into the store.
    outermost = next((folder for folder in reversed(script.parents) if folder.name.lower() == "node_modules"), None)
    if outermost is None:
        return next((folder for folder in script.parents if (folder / "package.json").is_file()), script.parent)
    inside = script.relative_to(outermost).parts
    depth = 2 if inside[0].startswith("@") and len(inside) > 2 else 1
    if len(inside) <= depth:
        return outermost.parent
    package = outermost.joinpath(*inside[:depth])
    return package if _nests_dependencies(package, outermost) else outermost.parent


def _nests_dependencies(package, outermost):
    """Whether no dependency ``package`` names is installed beside it rather than in its own ``node_modules``. One
    installed nowhere (an optional one for another platform) says nothing; an unreadable ``package.json`` keeps the
    wider root, which loads what Node itself would."""
    try:
        manifest = json.loads((package / "package.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return True   # Nothing it names, so nothing it could need from beside it.
    except (OSError, ValueError):
        return False
    names = {name for field in ("dependencies", "optionalDependencies", "peerDependencies")
             for name in (manifest.get(field) or {} if isinstance(manifest, dict) else {})}
    return not any(not (package / "node_modules" / name).exists() and (outermost / name).exists() for name in names)
