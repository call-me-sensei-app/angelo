# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A Media Studio item's Details offer the Stop its job's provider honours (2.2.0 final audit, Codex r2 SHOULD).

The rows were chosen from the connection's service and the item's kind alone: an active Seedream image got the
BytePlus video sentence, and a BytePlus video resumed from a saved task with no mode got "Cancel at fal". They now
follow ``studio_state.job_provider`` (a saved task, the recorded mode, a saved fal request) and what the item makes.
The real ``ANGELO_OT_studio_asset.draw`` runs here against ``blender_stand_in``.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import unittest
from types import SimpleNamespace
from unittest import mock

from blender_stand_in import StandIn  # noqa: E402

BYTEPLUS_VIDEO = "BytePlus can't stop a video once it's sent: it finishes, is billed and is saved here."


def rows(asset):
    with StandIn(["studio", "studio_asset_ops"]):   # studio first, as the app loads them.
        from angelo_agent import studio_asset_ops as ops
        said, buttons = [], []
        layout = mock.MagicMock()
        layout.label.side_effect = lambda text="", **kw: said.append(text)
        layout.operator.side_effect = lambda idname, text="", **kw: buttons.append(text) or SimpleNamespace()
        layout.row.return_value = layout
        op = ops.ANGELO_OT_studio_asset()
        op.asset_id, op.area_pointer, op.layout = "a", "0", layout
        record = dict({"id": "a", "model": "m", "prompt": "", "status": "queued", "progress": 5}, **asset)
        with mock.patch.object(ops, "library", lambda: SimpleNamespace(assets={"a": record})), \
                mock.patch.object(ops.core, "_jobs", SimpleNamespace(active={"a": object()})):
            op.draw(None)
        return said, buttons


class StopRows(unittest.TestCase):
    def test_a_seedream_image_is_not_a_byteplus_video(self):
        said, buttons = rows({"kind": "IMAGE", "mode": "seedream_api"})
        self.assertNotIn(BYTEPLUS_VIDEO, said)
        self.assertNotIn("Cancel at fal", buttons)
        self.assertIn("Stop local monitoring", buttons)

    def test_a_mode_less_byteplus_task_is_byteplus(self):
        said, buttons = rows({"kind": "VIDEO", "byteplus_task": "cgt-1"})
        self.assertIn(BYTEPLUS_VIDEO, said)
        self.assertNotIn("Cancel at fal", buttons)

    def test_fal_video_and_3d_offer_fals_cancel(self):
        for asset in ({"kind": "VIDEO", "mode": "fal_api"}, {"kind": "3D", "mode": "fal_team"},
                      {"kind": "VIDEO", "fal": {"request_id": "r"}}):
            with self.subTest(asset=asset):
                self.assertIn("Cancel at fal", rows(asset)[1])

    def test_a_byteplus_video_on_a_team_key_is_byteplus(self):
        said, buttons = rows({"kind": "VIDEO", "mode": "seedream_team"})
        self.assertIn(BYTEPLUS_VIDEO, said)
        self.assertNotIn("Cancel at fal", buttons)

    def test_a_kling_video_uses_kling_non_cancelable_copy(self):
        kling_video = "Kling AI can't stop a video once it's sent: it finishes, is billed and is saved here."
        for asset in ({"kind": "VIDEO", "mode": "kling_api"}, {"kind": "VIDEO", "mode": "kling_team"},
                      {"kind": "VIDEO", "kling_task": "kling-task-1"}):
            with self.subTest(asset=asset):
                said, buttons = rows(asset)
                self.assertIn(kling_video, said)
                self.assertNotIn("Cancel at fal", buttons)


if __name__ == "__main__":
    unittest.main()
