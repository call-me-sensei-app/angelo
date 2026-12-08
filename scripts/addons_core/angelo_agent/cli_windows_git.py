# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Git for Windows as Angelo finds it: ``git.exe`` and Claude Code's Git Bash, each found and judged as a CLI is
(``cli_windows.which_trusted``), re-exported by ``cli_windows`` (the break-it delta review of c3d6a15188e,
SHOULD-R2-3; doc/angelo/ai_providers.rst, "Git Bash")."""

import os
from pathlib import Path

from . import cli_windows


_GIT_FOLDERS = (("ProgramFiles", ("Git",)), ("ProgramW6432", ("Git",)), ("ProgramFiles(x86)", ("Git",)),
                ("LOCALAPPDATA", ("Programs", "Git")))


def find_git(environ=None, path=None, trusted=None):
    """``git.exe`` as a CLI is found (``which_trusted``): on ``path`` (default: ``environ``'s PATH), then in Git for
    Windows' standard folders; None when no copy passes (the break-it delta review of c3d6a15188e, SHOULD-R2-3)."""
    environ = os.environ if environ is None else environ
    path = cli_windows._variable(environ, "PATH") if path is None else path
    standard = [str(Path(cli_windows._variable(environ, name), *relative, "cmd")) for name, relative in _GIT_FOLDERS
                if cli_windows._variable(environ, name)]
    if cli_windows._variable(environ, "USERPROFILE"):
        standard.append(str(Path(cli_windows._variable(environ, "USERPROFILE"), "scoop", "apps", "git", "current",
                                 "cmd")))
    return cli_windows.which_trusted("git.exe", [*(path or "").split(os.pathsep), *standard], trusted)


def git_bash(environ, path=None, trusted=None):
    """Git Bash for Claude Code: CLAUDE_CODE_GIT_BASH_PATH (the person's choice), else beside the ``git`` found as a
    CLI is (``find_git``, on ``path``), then Git's standard folders, each copy judged where it lies and returned as
    judged (SHOULD-R2-3)."""
    configured = cli_windows._variable(environ, "CLAUDE_CODE_GIT_BASH_PATH")
    if configured:
        return configured if Path(configured).is_file() else None
    candidates = []
    git = find_git(environ, path, trusted)
    if git:
        folder = Path(git).parent   # <Git>\cmd\git.exe or <Git>\bin\git.exe
        candidates += [folder.parent / "bin" / "bash.exe", folder / "bash.exe"]
    for name, relative in _GIT_FOLDERS:
        if cli_windows._variable(environ, name):
            candidates.append(Path(cli_windows._variable(environ, name), *relative, "bin", "bash.exe"))
    if cli_windows._variable(environ, "USERPROFILE"):
        scoop = Path(cli_windows._variable(environ, "USERPROFILE"), "scoop", "apps", "git", "current")
        candidates.append(scoop / "bin" / "bash.exe")
    place = cli_windows._placer(trusted)
    return next((judged for judged in (cli_windows._judge(str(candidate), place, None, None) for candidate in candidates
                                       if candidate.is_file()) if judged), None)
