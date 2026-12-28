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


def _wants_flag(args, flags):
    i = 0
    while i < len(args):
        token = args[i]
        if token == "--":
            break
        if token in flags or any(token.startswith(f + "=") for f in flags):
            return True
        if token in ("--client", "--state-dir", "--mode", "--server-name", "--app", "--pair"):
            i += 2
            continue
        i += 1
    return False


def _extract_server_name(args):
    """Strip optional ``--server-name <slug>`` (returning ``(slug_or_None, remaining_args)``)."""
    out, server_name, i = [], None, 0
    while i < len(args):
        token = args[i]
        if token == "--":
            out.extend(args[i:])
            break
        if token == "--server-name":
            if i + 1 >= len(args):
                raise ValueError("--server-name requires a value")
            server_name = args[i + 1]
            i += 2
            continue
        if token.startswith("--server-name="):
            server_name = token.split("=", 1)[1]
            i += 1
            continue
        out.append(token)
        i += 1
    return server_name, out


def _has_state_dir(args):
    i = 0
    while i < len(args):
        token = args[i]
        if token == "--":
            break
        if token == "--state-dir" or token.startswith("--state-dir="):
            return True
        i += 1
    return False


def _main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if _wants_flag(args, ("--yes", "-y")):
        sys.stderr.write("angelo-mcp: --yes is not permitted; use an expiring --pair code or admin-managed policy.\n")
        return 2
    if _wants_flag(args, ("--pair", "--auto-connect")):
        from angelo_agent.external_pairing import main as pairing_main  # noqa: E402
        return pairing_main(args)
    if _wants_flag(args, ("--lite",)):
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

    try:
        server_name, mcp_args = _extract_server_name(args)
        from angelo_agent import state_paths  # noqa: E402
        resolved_server = state_paths.resolve_server_name(server_name, os.environ)
        if resolved_server != state_paths.DEFAULT_SERVER and not _has_state_dir(mcp_args):
            isolated = state_paths.resolve_state_directory(None, server_name=resolved_server, environ=os.environ)
            mcp_args = [*mcp_args, "--state-dir", str(isolated)]
    except ValueError as error:
        sys.stderr.write(f"angelo-mcp: {error}\n")
        return 2

    from angelo_agent.external_mcp import main  # noqa: E402
    return main(mcp_args)


if __name__ == "__main__":
    sys.exit(_main())
