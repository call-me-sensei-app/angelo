# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later

"""Pose Connector through the agent validator, timing rules and saved action metadata."""

import suite_isolation  # noqa: F401  First, before loading the add-on.

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import job_spec, motion_combo_spec as spec  # noqa: E402


def request(value, **options):
    return job_spec.validate_job("angelo_job_start", {
        "kind": "MOTION", "target": "scn:" + "a" * 32 + ":1", "combo": value, **options})


class ConnectorTests(unittest.TestCase):
    def test_connect_order_timing_and_holds(self):
        raw = {"start": -3, "poses": [{"frame": 40, "hold": 5}, {"frame": 4, "gap": 9, "ease": "EASE"},
                                     {"frame": 8, "hold": 2, "ease": "LINEAR"}, {"frame": 40, "ease": "STEP"}]}
        recipe = request(raw)["combo"]
        self.assertEqual(list(spec.timing(recipe["poses"], recipe["start"])), [(-3, 2), (11, 11), (15, 17), (49, 49)])
        self.assertEqual(list(spec.keys(recipe["poses"], recipe["start"])),
                         [(-3, 0, "STEP"), (2, 0, "EASE"), (11, 1, "LINEAR"), (15, 2, "STEP"),
                          (17, 2, "STEP"), (49, 3, "FLOW")])
        raw["poses"][0]["hold"] = 0
        self.assertEqual(recipe["poses"][0]["hold"], 5)

    def test_source_frames_can_repeat_and_reverse(self):
        frames = [6, 12, 7, 7, 25, 80, 65, 120, 44, 6]
        value = request({"poses": [{"frame": f} for f in frames]})["combo"]
        self.assertEqual(value["start"], 6)
        self.assertEqual([p["frame"] for p in value["poses"]], frames)
        self.assertEqual([p["gap"] for p in value["poses"]][1:4], [6, 12, 12])
        self.assertFalse(value["effects"])

    def test_reopen_uses_output_frames(self):
        value = request({"poses": [{"frame": 2, "hold": 3}, {"frame": 1, "gap": 12, "ease": "LINEAR"}],
                         "start": 9, "effects": ["TRAILS"]})["combo"]
        restored = spec.saved({spec.PROPERTY: spec.stored(value)})
        self.assertEqual(restored["poses"], [spec.pose(9, hold=3), spec.pose(24, ease="LINEAR")])
        self.assertEqual(restored["effects"], ["TRAILS"])
        self.assertEqual(value["poses"][1]["frame"], 1)
        for raw in (True, "?", "null", "[]", json.dumps(dict(version=1, combo=value)),
                    json.dumps(dict(version=2, combo={"poses": []}))):
            self.assertIsNone(spec.saved({spec.PROPERTY: raw}))

    def test_insert_inside_travel_keeps_holds_arrivals_and_other_gaps(self):
        poses = [spec.pose(82, hold=3), spec.pose(9, gap=36, hold=6, ease="LINEAR"), spec.pose(9, gap=24)]
        copied = [entry.copy() for entry in poses]
        middle, after = spec.split(poses, -10, 1, 5)
        self.assertEqual(middle, spec.pose(5, 12, ease="LINEAR"))
        self.assertEqual(after, spec.pose(9, gap=24, hold=6, ease="LINEAR"))
        result = [poses[0], middle, after, poses[2]]
        self.assertEqual(list(spec.timing(result, -10)), [(-10, -7), (5, 5), (29, 35), (59, 59)])
        self.assertEqual(poses, copied)
        for index, frame in ((0, 0), (-1, 36), (1, -9), (1, -7), (1, 29), (1, 30), (1, 4.5),
                             (2, 35), (2, 34), (3, 65)):
            with self.subTest(index=index, frame=frame), self.assertRaises(ValueError):
                spec.split(poses, -10, index, frame)

    def test_no_space_in_a_single_frame_and_no_pose_limit(self):
        for count in (2, 3, 7, 24, 68):
            poses = [spec.pose(1, gap=1) for _ in range(count)]
            with self.assertRaises(ValueError):
                spec.split(poses, 1, count - 1, count - 1)
            poses[-1]["gap"] = 2
            poses[-1:] = spec.split(poses, 1, count - 1, count)
            result = request({"poses": poses})["combo"]
            self.assertEqual([a for a, _ in spec.timing(result["poses"], 1)], list(range(1, count + 2)))

    def test_refuse_invalid_inputs_and_unknown_fields(self):
        valid = {"poses": [{"frame": 0}, {"frame": 2}]}
        for key in ("segments", "path", "reach", "between", "poses", "seed", "root_motion"):
            with self.subTest(key=key), self.assertRaises(job_spec.JobRequestError):
                request(valid, **{key: 0})
        for value in (None, [], {}, {"moves": ["SWEEP"]}, {"poses": [{}]}, dict(valid, start=True),
                      dict(valid, effects=["CAMERA", "CAMERA"]), dict(valid, effects=["FLY"]),
                      dict(valid, start=spec.LIMIT - 1), dict(valid, moves=[])):
            with self.subTest(value=value), self.assertRaises(job_spec.JobRequestError):
                request(value)
        for entry in ({"gap": 0}, {"ease": "ARC"}, {"hold": -1}, {"frame": False}, {"angle": 1}, {"frame": 1.4}):
            with self.subTest(entry=entry), self.assertRaises(job_spec.JobRequestError):
                request({"poses": [{"frame": 0}, dict({"frame": 10}, **entry)]})

    def test_equivalent_quaternions_stay_continuous(self):
        values = [(1, 0, 0, 0), (-1, 0, 0, 0), (-.6, -.8, 0, 0), (-.6, .8, 0, 0)]
        self.assertEqual(spec.continuous(values), [values[0], values[0], (.6, .8, 0, 0), values[3]])


if __name__ == "__main__":
    unittest.main()
