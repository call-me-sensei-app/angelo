# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""New Detail Kit node groups as copies of a template built once per session (doc/angelo/detail_kit.rst, "Cost").

Writing a group node by node through Python costs about 1.7 ms a node (a panels group of 194 nodes took 340 ms on
the Linux pool VM), while ``NodeTree.copy`` of the same group takes about 2 ms. ``new_group`` keeps one template per
builder and key (``.Angelo Detail <key>``, hidden by its leading dot, with no user, so Blender never writes it into a
saved file; tagged ``blend_file.INTERNAL``, so Angelo's file inspector and the scenario orphan count do not list it as
the file's unused data, though Blender's Outliner Unused Data view does) and returns a fresh copy under the asked
name: every call still gets a new group of its own, and no existing group is edited. A template is rebuilt when it
is gone (Undo past its creation, a file load) or was built by
another version of the builders (``VERSION``).
"""

import bpy

from .blend_file import INTERNAL

VERSION = 2   # Bumped whenever a builder changes what it writes.
# Panels: degenerate panels (2.3.0), strips along each quad's own edges. Fasteners: boolean-free screw heads (2.3.0).
VERSIONS = {"panels": 5, "kit panels": 4, "fasteners": 3, "kit fasteners": 3}
PROPERTY = "angelo_detail_template"
_names = {}   # key -> template name, for this session.


def _template(key, build):
    group = bpy.data.node_groups.get(_names.get(key, ""))
    version = "%s/%d" % (key, VERSIONS.get(key, VERSION))
    if group is None or group.get(PROPERTY) != version or group.users:
        group = build(".Angelo Detail %s" % key)
        group[PROPERTY] = version
        group[INTERNAL] = True
        group.use_fake_user = False
        _names[key] = group.name
    return group


def new_group(key, build, name):
    """A new node group named ``name`` (Blender adds .001 on a clash) with what ``build(name)`` would write."""
    copy = _template(key, build).copy()
    del copy[PROPERTY]
    del copy[INTERNAL]
    copy.name = name
    return copy
