#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Launcher for Angelo's MCP server (stdio) for external AI apps.

An MCP client starts it with Angelo's bundled Python in isolated mode, so
PYTHONPATH and user site-packages cannot change what runs::

    <bundled python3.13> -I scripts/angelo/angelo_mcp.py --client claude-code

Angelo writes this command into an app's MCP settings when the person clicks
Connect (Preferences > AI Providers > External AI apps). The server talks to
the running Angelo over its private local socket; it opens no network port.
See doc/angelo/external_mcp.rst.
"""

import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "addons_core"))


def _wants_lite(args):
    i = 0
    while i < len(args):
        token = args[i]
        if token == "--":
            break
        if token == "--lite":
            return True
        if token in ("--client", "--state-dir"):
            i += 2
            continue
        i += 1
    return False


def _main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if _wants_lite(args):
        from angelo_agent.cli_client import find_angelo_lite  # noqa: E402
        lite_bin = find_angelo_lite()
        if lite_bin is None:
            sys.stderr.write("angelo-lite binary not found\n")
            return 1
        cmd = [str(lite_bin), "mcp"]
        if sys.platform == "win32":
            # On Windows os.execv spawns asynchronously and terminates the parent
            # immediately, disconnecting MCP hosts; run synchronously instead.
            return int(subprocess.run(cmd).returncode)
        os.execv(str(lite_bin), cmd)

    from angelo_agent.external_mcp import main  # noqa: E402
    return main(args)


if __name__ == "__main__":
    sys.exit(_main())
