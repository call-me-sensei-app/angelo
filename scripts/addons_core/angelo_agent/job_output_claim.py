# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A failed publication's empty claim on an output name, split from ``job_output_links`` (500-line rule). Pure.

Where a volume has no exclusive rename, ``job_output_links._move`` claims the output name with an empty file before
it renames the staged file over it. After a failure the claim is removed only while it is still that empty file and
no metadata companion sits beside it (unlinking the file can take a companion along, and none is ever proven the
move's own); when its removal cannot be confirmed, the move raises ``ClaimLeft`` naming it, never guessing.
"""

import stat

from . import checkpoint_filesystem as cf


class ClaimLeft(OSError):
    """A failed publication's empty claim whose removal is unconfirmed: named (``filename``), never guessed at."""


def remove(target, name, claimed, remove_entry):
    """True once ``name`` holds no claim of this move's (``claimed``: the claim's stat, None when it could not be
    read). ``remove_entry(folder, name, owned_metadata)``: ``job_output_links.remove_entry``, which refuses while a
    companion it does not own is present."""
    if claimed is None:
        return False

    def at_name():   # The claimed file still at the name (any links, any size); FileNotFoundError when none is.
        info = cf.entry_info(target, name)
        return (info.st_dev, info.st_ino) == (claimed.st_dev, claimed.st_ino), info

    def removable():   # Still this move's claim: a plain empty file of one link (another link: not only ours).
        here, info = at_name()
        return here and not info.st_size and stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    try:
        if removable():
            remove_entry(target, name, set())
    except FileNotFoundError:
        pass   # Gone already, or a companion vanished mid-removal: the check below decides.
    except (ValueError, OSError):
        return False
    try:
        return not at_name()[0]   # The claimed file absent at the name (another file may stand there now).
    except FileNotFoundError:
        return True
    except (ValueError, OSError):
        return False
