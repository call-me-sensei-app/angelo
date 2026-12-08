# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A job's output is published once, and what a failed publication leaves is named; split from ``job_outputs``
(500-line rule). Pure.

Maintainer's second audit of F5final16: a Bake Maps set with a baked material published from its poll; when that
raised, finish published it again under the next free name, with only the files left in staging, and reported it
whole. And a failed move's empty claim (``ClaimLeft``) knew only its basename, while ``Staging.unpublish`` reported
"all gone" with the folder holding it still there.
"""

import errno
from pathlib import Path, PurePosixPath

from . import checkpoint_filesystem as cf
from .job_output_links import ClaimLeft

ONCE = "This output was already published, or a publication of it failed; Angelo publishes it only once"


def begin(staging):
    """Before a publication of ``staging``: refused after any earlier one, a success or a failure (whose rollback may
    have left files published or an empty claim at a name, ``left_published``)."""
    if staging.attempted or staging.left_published:
        raise OSError(errno.EALREADY, ONCE, ", ".join(staging.left_published) or None)
    staging.attempted = True


def unpublish_named(staging, error):
    """Unpublish after a failed publication; a ``ClaimLeft`` then names its claim by its workspace-relative path
    (``error.place``, set by ``job_output_links.publish_entry``, also at a flat output name, which no made entry
    records), in ``left_published`` too unless a folder named there holds it: for the receipt, the card, recovery."""
    staging.unpublish()
    place = getattr(error, "place", None) if isinstance(error, ClaimLeft) else None
    if place:
        path = PurePosixPath(*(staging.output.parent / Path(*place)).relative_to(staging.root).parts).as_posix()
        if not any(path == entry or path.startswith(entry + "/") for entry in staging.left_published):
            staging.left_published.append(path)
        error.filename = path


def still_there(folder, name):
    """Whether ``name`` is still an entry of ``folder`` (a rollback that met a vanished entry rechecks the top one);
    unknown counts as there."""
    try:
        cf.entry_info(folder, name)
    except FileNotFoundError:
        return False
    except (ValueError, OSError):
        return True
    return True
