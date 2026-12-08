# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the file tools (``files.FileWorkspace``) say when pointed outside the chat's file workspace (2.2.0).

A model asked to "read my Documents folder" tried a workspace path and got a bare OS error, then asked the person to
copy files around; it never learned that the person can attach the folder (Folder as context…). A missing path or one
that isn't relative to the workspace is answered with where the person's other files come from (``outside``).
Model-facing English, never translated.
"""

NOT_RELATIVE = "Use a non-hidden relative path inside this chat's file workspace"   # files.relative_path's own words
ELSEWHERE = ("These tools reach only this chat's file workspace. A folder elsewhere on the person's computer reaches "
             "the chat only when they attach it themselves (chat bar + menu > Folder as context…), a single file with "
             "Image or file…; tell them so rather than guessing a path.")   # i18n: model-facing
MISSING = "Nothing of that name is in this chat's file workspace. "   # i18n: model-facing


def execute(workspace, *arguments):
    """``workspace.execute(*arguments)`` (``files.FileWorkspace``), its outside-the-workspace errors said as ``outside``
    says them (``Controller._execute_tool``'s file tools)."""
    try:
        return workspace.execute(*arguments)
    except (FileNotFoundError, ValueError) as error:
        raise outside(error) from None


def outside(error):
    """The error a file tool raises for ``error``: a missing path or a non-relative one says ``ELSEWHERE``; any other
    error is itself."""
    if isinstance(error, FileNotFoundError):
        return ValueError(MISSING + ELSEWHERE)
    if isinstance(error, ValueError) and str(error) == NOT_RELATIVE:
        return ValueError(NOT_RELATIVE + ". " + ELSEWHERE)
    return error
