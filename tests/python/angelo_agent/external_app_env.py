# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The private environment the external-MCP drivers launch Angelo with (no Blender; standard library only).

The same folders as ``test_blender_external_cli.isolated_environment`` (which cannot be imported: that driver
exits on import outside Blender): HOME, TMPDIR, user resources and config, state, accounts and a runtime
directory short enough for a Unix socket path.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
sys.path.insert(1, str(Path(__file__).resolve().parent))
from angelo_agent import product_env  # noqa: E402  (standard library only)
import native_suite_paths  # noqa: E402
import local_endpoint  # noqa: E402  (Windows' home and temp variables)

XDG_BASE_DIRECTORIES = ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_CONFIG_DIRS",
                        "XDG_DATA_DIRS")


def runtime_directory(root):
    return native_suite_paths.cli_runtime_directory(root / "run", root)


def isolated_environment(root, run=None):
    folders = {name: root / name for name in ("home", "tmp", "config", "resources", "state", "accounts")}
    folders["run"] = Path(run) if run else runtime_directory(root)
    for folder in folders.values():
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    # The XDG base directories go too, so on Linux they default under the private HOME (a runner that sets them
    # would otherwise point the app at the real user's config, data, cache and state); XDG_RUNTIME_DIR stays, since
    # the display's socket lives there.
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("BLENDER_", product_env.PREFIX, *product_env.LEGACY_PREFIXES, "PYTHON"))
           and key not in XDG_BASE_DIRECTORIES}
    env.update(HOME=str(folders["home"]), CFFIXED_USER_HOME=str(folders["home"]), TMPDIR=str(folders["tmp"]) + "/",
               BLENDER_USER_RESOURCES=str(folders["resources"]), BLENDER_USER_CONFIG=str(folders["config"]),
               ANGELO_STATE_DIR=str(folders["state"]), ANGELO_CONNECTIONS_DIR=str(folders["accounts"]),
               ANGELO_CLI_RUNTIME_DIR=str(folders["run"]), ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_QA_DIR=str(root),
               **local_endpoint.private_home(folders))   # Windows: USERPROFILE, APPDATA, LOCALAPPDATA, TEMP, TMP.
    return env
