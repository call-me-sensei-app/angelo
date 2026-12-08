# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Stand-in modules for one import or one test that leave ``sys.modules`` AND the ``angelo_agent`` package as they were.

``mock.patch.dict(sys.modules, stand_ins)`` puts ``sys.modules`` back, but an add-on module imported under it stays an
attribute of the ``angelo_agent`` package whenever an earlier test of the same process had imported that package. A later
``from angelo_agent import x`` then gets the module bound to this test's stand-in ``bpy``, not a fresh one: in a 2.2.0
host shard, test_native_flow_drop's ``flow_host`` (its ``bpy.data.node_groups`` a plain list) broke
test_native_flow_step_binding, which passed alone. ``stubbed_modules`` is that patch plus the package put back: every
attribute the block added is removed and every one it replaced is restored.
"""

import contextlib
import sys
from unittest import mock

_MISSING = object()


@contextlib.contextmanager
def stubbed_modules(modules):
    package = sys.modules.get("angelo_agent")
    before = dict(vars(package)) if package is not None else None
    with mock.patch.dict(sys.modules, modules):
        try:
            yield
        finally:
            if package is not None:   # A package first imported here leaves with sys.modules (patch.dict).
                for name in [name for name in vars(package) if name not in before]:
                    delattr(package, name)
                for name, value in before.items():
                    if vars(package).get(name, _MISSING) is not value:
                        setattr(package, name, value)
