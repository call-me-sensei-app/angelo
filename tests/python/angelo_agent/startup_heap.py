# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A migration test's collections walk only what the test made, as at Angelo's start (``startup_heap``).

Right before a startup migration renames a folder, ``session_lease.release_for_migration`` runs a full
``gc.collect()``. At Angelo's start that walks the objects registration has made so far. In a host run it walks every
object every earlier test left in the process, so its cost grows with the run, not with the test: on VM CI's Linux
leg, 7-26 s for each rename late in the run, about 35 minutes over the migration suites, which pushed the leg past
its 240-minute hang guard (2.3.0's trial R10, 2026-12-05).

In the product the sweep is one full collection per migration rename: at a version upgrade's startup it walks what
registration has made, and an add-on re-enable that migrates late in a long session pays a collection over everything
that session holds (``doc/angelo/app_identity.rst``, "Run once per process"). The growth across a host run is the test
process's, not the product's.

``startup_heap(test)`` freezes the objects that exist when the test starts (``gc.freeze``: no collection walks them)
and unfreezes them when it ends. A collection during the test walks the test's own objects and still collects every
cycle the test makes, so what the test proves about the sweep is unchanged.
"""

import gc


def startup_heap(test):
    """Freeze the process's objects for ``test`` (a ``unittest.TestCase``, from its ``setUp``) until it ends."""
    gc.freeze()
    test.addCleanup(gc.unfreeze)
