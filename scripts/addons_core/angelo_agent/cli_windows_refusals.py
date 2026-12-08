# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Why Angelo won't start a CLI on Windows, in words the person can act on (re-exported by ``cli_windows``).

Each refusal carries a ``display_text.Text`` built from an n_ template as its first argument, so the setup flow, the
AI Providers page and a chat's error row show Angelo's sentence translated where they draw it, never a generic
"unexpected problem" (final-head review of b62dfc4c7b7, NIT-3: the batch-file refusal's advice reached the console
only)."""

from .ui_text import n_   # No bpy at import: the message is translated where it is shown.

NODE_TOO_OLD = n_("{node} is older than Node.js 20.6, which Angelo needs to keep a CLI to the packages it installed. "
                  "Update Node.js (https://nodejs.org), then reconnect.")
NODE_UNCHECKED = n_("Angelo could not ask {node} which version of Node.js it is, so it didn't start the CLI. Try "
                    "again; if this keeps happening, reinstall Node.js (https://nodejs.org).")
BATCH_UNSAFE = n_("Angelo can't pass its arguments safely through the batch file {path}. Choose the CLI's .exe (or, "
                  "for an npm install, run where.exe on it and choose the .cmd npm created) as the connection's "
                  "Executable, then reconnect.")


def _text(template, **fields):
    from .display_text import Text
    return Text(template, **fields)


class NodeTooOld(PermissionError):
    """A Node without ``module.register``: ``import`` could not be kept to the package tree (NIT-R3-2)."""

    def __init__(self, node):
        super().__init__(_text(NODE_TOO_OLD, node=node))
        self.refusal_code = "READ_ONLY"


class NodeUnchecked(PermissionError):
    """A Node that did not say whether it has ``module.register`` (timed out, failed to start or failed): never
    started unguarded on a guess (the final-head review of d4bc8a7db11, NIT-3)."""

    def __init__(self, node):
        super().__init__(_text(NODE_UNCHECKED, node=node))
        self.refusal_code = "CHECK_FAILED"


class UnsafeBatchArguments(ValueError):
    """A plain batch file (not an npm shim) whose path or arguments cmd.exe could re-read: never started."""

    def __init__(self, path):
        super().__init__(_text(BATCH_UNSAFE, path=path))
        self.program_path = path
