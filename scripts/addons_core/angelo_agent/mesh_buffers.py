# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fast bulk mesh vertex-position buffer reads and writes.

In Blender 5.x, ``mesh.attributes["position"].data.foreach_get/set("vector", ...)``
copies the contiguous float32 position array directly in C (~1,900x faster than
``mesh.vertices.foreach_get/set("co", ...)`` on dense meshes, where the legacy
vertex RNA wrapper routes per-element reads/writes through callbacks).

Empty meshes (0 vertices) have no ``"position"`` attribute, and lightweight host
test mocks may expose only ``mesh.vertices``; both fall back transparently to
``mesh.vertices.foreach_get/set("co", ...)``.
"""


def _position_data(mesh):
    attrs = getattr(mesh, "attributes", None)
    if attrs is None:
        return None
    getter = getattr(attrs, "get", None)
    pos = getter("position") if callable(getter) else None
    if pos is None:
        return None
    return getattr(pos, "data", None)


def read_positions(mesh, out):
    """Fill flat buffer ``out`` (length 3*N) with ``mesh`` vertex positions."""
    data = _position_data(mesh)
    if data is not None:
        data.foreach_get("vector", out)
    else:
        mesh.vertices.foreach_get("co", out)
    return out


def write_positions(mesh, flat):
    """Write flat buffer ``flat`` (length 3*N) into ``mesh`` vertex positions."""
    data = _position_data(mesh)
    if data is not None:
        data.foreach_set("vector", flat)
    else:
        mesh.vertices.foreach_set("co", flat)
