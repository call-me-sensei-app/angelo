# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for ``angelo_agent.mesh_buffers``."""

import suite_isolation  # noqa: F401  First: no real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = str(ROOT / "scripts/addons_core")
if ADDON_PARENT not in sys.path:
    sys.path.insert(0, ADDON_PARENT)

from angelo_agent import mesh_buffers  # noqa: E402


class _FakeCollection:
    def __init__(self, expected_attr, values):
        self.expected_attr = expected_attr
        self.values = list(values)
        self.gets = 0
        self.sets = 0

    def foreach_get(self, attr, out):
        assert attr == self.expected_attr, f"unexpected attr {attr!r}"
        self.gets += 1
        for i, v in enumerate(self.values):
            out[i] = v

    def foreach_set(self, attr, values):
        assert attr == self.expected_attr, f"unexpected attr {attr!r}"
        self.sets += 1
        self.values = list(values)


class MeshBuffersTests(unittest.TestCase):
    def test_uses_position_attribute_vector_when_present(self):
        pos_data = _FakeCollection("vector", [1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
        verts = _FakeCollection("co", [0.0] * 6)
        mesh = SimpleNamespace(
            attributes={"position": SimpleNamespace(data=pos_data)},
            vertices=verts,
        )
        out = [0.0] * 6
        ret = mesh_buffers.read_positions(mesh, out)
        self.assertIs(ret, out)
        self.assertEqual(out, [1.0, 2.0, 3.0, 4.0, 5.0, 6.0])
        self.assertEqual((pos_data.gets, verts.gets), (1, 0))

        mesh_buffers.write_positions(mesh, [7.0, 8.0, 9.0, 10.0, 11.0, 12.0])
        self.assertEqual(pos_data.values, [7.0, 8.0, 9.0, 10.0, 11.0, 12.0])
        self.assertEqual((pos_data.sets, verts.sets), (1, 0))

    def test_falls_back_to_vertices_co_when_position_attr_missing(self):
        verts = _FakeCollection("co", [1.5, 2.5, 3.5])
        mesh_empty_attrs = SimpleNamespace(attributes={}, vertices=verts)
        mesh_no_attrs = SimpleNamespace(vertices=verts)

        for mesh in (mesh_empty_attrs, mesh_no_attrs):
            out = [0.0, 0.0, 0.0]
            mesh_buffers.read_positions(mesh, out)
            self.assertEqual(out, [1.5, 2.5, 3.5])
            mesh_buffers.write_positions(mesh, [9.0, 8.0, 7.0])
            self.assertEqual(verts.values, [9.0, 8.0, 7.0])
            verts.values = [1.5, 2.5, 3.5]


if __name__ == "__main__":
    unittest.main()
