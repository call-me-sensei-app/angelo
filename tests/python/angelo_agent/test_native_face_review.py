# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Face Expressions' safeguards without Blender (doc/angelo/face_expressions.rst): each test fails when its
safeguard is taken out.

* ``face_rig_trust``: guessed required landmarks, feet that disagree with the face, an unclear side and a faint lid
  bulge are doubts; trust is by who vouched (v5 break-it M1): a landmark moved off its proposal or given, and a given
  way the face looks, are unchecked (unknown, never True) until the person confirms them; a confirmed landmark moved
  again is unchecked again; no proposal is unknown, never passed, unless the person confirmed every landmark.
* ``face_rig_facts``: the mirror check says it could not tell when most twins had nothing to compare, and always
  how many twins it compared.
* ``face_rig_stream``: a packet that breaks the parser never kills the receiver; the first sender is pinned and
  others are counted and left out until switched to (the device the card showed, its units decided again); percent
  or fraction is the stream's; a recording is float32 rows capped at ``MAX_RECORDED``, said when full; its take holds
  each shape's last value as the list form does.
* ``face_rig_capture``: a time column in milliseconds, a broken row out of order, a take past an hour and a rate that
  disagrees with the rows are refused naming what was found; a long pause forward is held, never refused; a timecode
  across midnight stays in order.
* ``face_rig_spec``: a landmark far off the face is refused; a millimetre face far from its origin is not; a refusal
  names the landmark by its ID for the agent and by its name where the person reads it.
* ``face_rig_wrapped_ops``: the receipt carries ``landmarks_trusted`` and counts an unknown check as not passed;
  a board added again is one board, renamed or not.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import socket
import sys
import unittest
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
from angelo_agent import (face_rig_capture as capture, face_rig_facts as facts, face_rig_spec as spec,  # noqa: E402
                          face_rig_stream as stream, face_rig_trust as trust, face_rig_wrapped_ops as wrapped)
from angelo_agent.display_text import shown  # noqa: E402
import face_rig_heads as heads  # noqa: E402
import host_waits  # noqa: E402

TRUTH = {k: np.asarray(v, float) for k, v in heads.head(rings=20, segments=24)[2].items()}


def proposal(status=None, facing=None, eyes=None):
    return {"proposed": {k: v.tolist() for k, v in TRUTH.items()},
            "status": status or {k: "FOUND" for k in TRUTH}, "facing": facing, "eyes": eyes or {"by": "openings"}}


class Trust(unittest.TestCase):
    def test_found_landmarks_and_a_clear_side_are_trusted(self):
        found = trust.check(proposal(facing={"margin": 2.0, "feet": 0}), TRUTH)
        self.assertIs(found["passed"], True)

    def test_each_doubt_fails_the_check(self):
        for record, word in ((proposal(status=dict({k: "FOUND" for k in TRUTH}, CHIN="GUESSED")), "CHIN"),
                             (proposal(facing={"margin": -1.5, "feet": 1}), "feet"),
                             (proposal(facing={"margin": 0.1, "feet": 0}), "unclear"),
                             (proposal(eyes={"by": "lids", "relief": 0.01}), "lid")):
            found = trust.check(record, TRUTH)
            self.assertIs(found["passed"], False, word)
            self.assertIn(word, found["detail"])

    def test_a_landmark_set_by_a_caller_is_never_trusted(self):
        record = proposal(status=dict({k: "FOUND" for k in TRUTH}, CHIN="GUESSED"), facing={"margin": 2.0, "feet": 0})
        moved = dict(TRUTH, CHIN=TRUTH["CHIN"] + np.array([0.0, -0.005, 0.0]))   # Given, or its marker moved.
        found = trust.check(record, moved)
        self.assertIsNot(found["passed"], True)
        self.assertIn("CHIN", found["detail"])
        self.assertEqual([item["kind"] for item in found["items"]], ["set"])

    def test_a_given_way_the_face_looks_is_unchecked(self):
        found = trust.check(proposal(facing=None), TRUTH)
        self.assertIsNone(found["passed"])
        self.assertIn("given", found["detail"])

    def test_only_the_persons_confirmation_vouches(self):
        record = proposal(status=dict({k: "FOUND" for k in TRUTH}, CHIN="GUESSED"), facing=None)
        moved = dict(TRUTH, CHIN=TRUTH["CHIN"] + np.array([0.0, -0.005, 0.0]))
        confirmed = trust.confirm(record, moved)
        self.assertIs(trust.check(confirmed, moved)["passed"], True)   # Moved and guessed, but theirs.
        self.assertIs(trust.check(trust.confirm(record, TRUTH), TRUTH)["passed"], True)   # Agreed without a nudge.
        again = dict(moved, NOSE_TIP=TRUTH["NOSE_TIP"] + np.array([0.0, 0.0, 0.01]))
        self.assertIsNot(trust.check(confirmed, again)["passed"], True)   # Moved after confirming: not theirs now.

    def test_the_cards_rows_and_notice_share_one_list(self):
        status = {k: "FOUND" for k in TRUTH}
        status.update(BROW_L="GUESSED", CHIN="GUESSED")   # An optional landmark placed by proportion is listed too.
        record = dict(proposal(status=status), proposed=dict(proposal()["proposed"], BROW_L=[0.0, 0.0, 0.0]))
        now = dict(TRUTH, NOSE_TIP=TRUTH["NOSE_TIP"] + np.array([0.0, 0.0, 0.01]), BROW_L=np.zeros(3))
        self.assertEqual(trust.to_check(record, now, status),
                         {"CHIN": "guessed", "NOSE_TIP": "set", "BROW_L": "guessed"})
        self.assertEqual(trust.to_check(trust.confirm(record, now), now, status), {})   # Confirmed: nothing to check.

    def test_no_proposal_is_unknown(self):
        self.assertIsNone(trust.check({}, TRUTH)["passed"])
        self.assertIs(trust.check(trust.confirm({}, TRUTH), TRUTH)["passed"], True)


class Mirror(unittest.TestCase):
    def test_nothing_compared_is_not_a_pass(self):
        shapes = {name: {"moved": 1, "flipped": 0, "outside_max": 0.0} for name in spec.SHAPES}
        pairs = {"eyeBlinkLeft": {"place": None, "amount": 0.0}, "mouthSmileLeft": {"place": None, "amount": 0.0},
                 "browDownLeft": {"place": 0.01, "amount": 0.01}}
        found = {c["name"]: c for c in facts.checks({"shapes": shapes, "pairs": pairs, "triangles": 1000})}
        self.assertIsNone(found["sides_mirror"]["passed"])
        self.assertIn("could not be compared", found["sides_mirror"]["detail"])
        self.assertIn("1 of 3 twins compared", found["sides_mirror"]["detail"])
        pairs["eyeBlinkLeft"]["place"] = 0.01   # Two of three compared and mirrored: passed, and the count said.
        found = {c["name"]: c for c in facts.checks({"shapes": shapes, "pairs": pairs, "triangles": 1000})}
        self.assertIs(found["sides_mirror"]["passed"], True)
        self.assertIn("2 of 3 twins compared", found["sides_mirror"]["detail"])


class Receiver(unittest.TestCase):
    def test_a_breaking_packet_never_kills_the_receiver(self):
        self.assertEqual(stream.read_packet(b'{"a":' + b"[" * 50000), (None, None))
        receiver = stream.Receiver(0, host="127.0.0.1")
        receiver.start()
        real = stream.read_packet
        calls = []

        def breaking(data, units=None):
            calls.append(data)
            if len(calls) == 1:
                raise MemoryError("a packet that breaks the reader")
            return real(data, units)
        stream.read_packet = breaking
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                for _ in range(2):
                    sock.sendto(b"jawOpen=0.5", ("127.0.0.1", receiver.port))
                host_waits.until(lambda: receiver.status()["packets"] >= 1, what="the packet after a breaking one")
            state = receiver.status()
            self.assertTrue(state["running"])
            self.assertEqual(state["unreadable"], 1)
        finally:
            stream.read_packet = real
            receiver.stop()

    def test_the_first_sender_is_pinned_until_switched(self):
        receiver = stream.Receiver(0)
        receiver.accept(b"jawOpen=0.5", sender="10.0.0.2", now=1.0)
        receiver.accept(b"jawOpen=0.9", sender="10.0.0.7", now=1.1)
        self.assertEqual(receiver.latest()[1]["jawOpen"], 0.5)
        state = receiver.status(now=1.2)
        self.assertEqual((state["pinned"], state["other"], state["others"]), ("10.0.0.2", "10.0.0.7", 1))
        receiver.accept(b"jawOpen=0.3", sender="10.0.0.9", now=1.25)   # A third device, after the card drew.
        receiver.switch("10.0.0.7")   # The device the card showed.
        receiver.accept(b"jawOpen=0.9", sender="10.0.0.7", now=1.3)
        self.assertEqual(receiver.latest()[1]["jawOpen"], 0.9)
        self.assertEqual(receiver.status(now=1.4)["pinned"], "10.0.0.7")

    def test_a_switched_sender_decides_its_own_units(self):
        receiver = stream.Receiver(0)
        receiver.accept(b"eyeBlink_L-50|jawOpen-20", sender="10.0.0.2", now=1.0)   # Percent.
        receiver.accept(b"jawOpen=0.4", sender="10.0.0.7", now=1.1)
        receiver.switch("10.0.0.7")
        receiver.accept(b"jawOpen=0.4", sender="10.0.0.7", now=1.2)   # A fraction sender, never read as percent.
        self.assertAlmostEqual(receiver.latest()[1]["jawOpen"], 0.4)

    def test_percent_is_the_streams(self):
        receiver = stream.Receiver(0)
        receiver.accept(b"eyeBlink_L-50|jawOpen-20", now=1.0)
        receiver.accept(b"eyeBlink_L-1|jawOpen-0", now=1.1)   # A relaxed frame from a percent sender.
        self.assertAlmostEqual(receiver.latest()[1]["eyeBlinkLeft"], 0.01)
        first = stream.Receiver(0)
        first.accept(b"eyeBlink_L-1|jawOpen-0", now=1.0)   # Whole numbers only, undecided: percent.
        self.assertAlmostEqual(first.latest()[1]["eyeBlinkLeft"], 0.01)
        fractions = stream.Receiver(0)
        fractions.accept(b"jawOpen=0.4", now=1.0)
        fractions.accept(b"jawOpen=1", now=1.1)   # A fraction stream's full value stays full.
        self.assertAlmostEqual(fractions.latest()[1]["jawOpen"], 1.0)

    def test_a_recording_is_compact_capped_and_held_like_the_list_form(self):
        receiver = stream.Receiver(0)
        receiver.record()
        sent = []
        for k in range(40):
            values = {"jawOpen": k / 40.0} if k % 3 else {"eyeBlinkLeft": 0.5, "jawOpen": k / 40.0}
            if k % 5 == 0:
                values = {"eyeBlinkLeft": k / 80.0}
            receiver.accept(json.dumps(values).encode(), now=k / 30.0)
            sent.append((k / 30.0, values))
        times, rows = receiver.stop_recording()
        self.assertEqual(rows.dtype, np.float32)
        self.assertEqual(rows.shape, (40, len(spec.SHAPES)))
        compact, listed = stream.take((times, rows)), stream.take(sent)
        self.assertEqual(set(compact.values), set(listed.values))
        for shape in listed.values:
            self.assertTrue(np.allclose(compact.values[shape], listed.values[shape], atol=1e-6), shape)
        blink, jaw = compact.values["eyeBlinkLeft"], compact.values["jawOpen"]
        self.assertEqual((blink[1], blink[3], blink[4]), (0.0, 0.5, 0.5))   # Held from the frame that last sent it.
        self.assertAlmostEqual(jaw[0], 1 / 40.0)   # Before its first value, the first value stands.
        old = stream.MAX_RECORDED
        stream.MAX_RECORDED = 10
        try:
            receiver.record()
            for k in range(25):
                receiver.accept(b"jawOpen=0.5", now=100.0 + k)
            self.assertEqual(receiver.status(now=200.0)["recorded"], 10)
            self.assertTrue(receiver.status(now=200.0)["full"])   # Said on the card.
        finally:
            stream.MAX_RECORDED = old


class Capture(unittest.TestCase):
    def rows(self, times, column="time"):
        return column + ",jawOpen\n" + "".join("%s,%.2f\n" % (t, 0.5) for t in times)

    def test_times_that_cannot_be_a_trackers_are_refused(self):
        spike = [k / 60.0 for k in range(30)] + [9999.0] + [k / 60.0 for k in range(30, 60)]
        for text, rate, cause in ((self.rows([k * 16.7 for k in range(60)], "timestamp"), None, "timestamp"),
                                  (self.rows(spike), None, "Row 32's time is .* out of order"),
                                  (self.rows([k / 60.0 for k in range(59)] + [9999.0]), None, "hours"),
                                  (self.rows([k * 0.9 for k in range(4100)]), None, "hours"),
                                  (self.rows([k / 60.0 for k in range(60)]), 5.0, "not the 5")):
            with self.assertRaisesRegex(capture.CaptureError, cause):
                capture.read(text, rate)

    def test_a_pause_is_held_not_refused(self):
        times = [k / 60.0 for k in range(60)] + [3.0 + k / 60.0 for k in range(60)]   # The face lost for two seconds.
        rows = "time,jawOpen\n" + "".join("%s,%.2f\n" % (t, 0.2 if t < 2.0 else 0.8) for t in times)
        take = capture.read(rows)
        self.assertAlmostEqual(take.duration, 3.0 + 59 / 60.0, places=3)
        during = np.interp(2.5, take.times, take.values["jawOpen"])   # Held through the pause, never blended.
        self.assertAlmostEqual(during, 0.2)

    def test_a_row_cut_off_at_either_end_is_broken(self):   # v9 break-it review, N4.
        body = [k / 60.0 for k in range(60)]
        for times, row in ((body + [40.0], 62), ([-40.0] + body, 2)):   # A stray last or first row.
            with self.assertRaisesRegex(capture.CaptureError, "Row %d stands alone" % row):
                capture.read(self.rows(times))
        seen_once = body + [5.0] + [10.0 + k / 60.0 for k in range(30)]   # A face seen for one frame between losses.
        self.assertAlmostEqual(capture.read(self.rows(seen_once)).duration, 10.0 + 29 / 60.0, places=3)

    def test_a_broken_row_is_named_by_its_file_line(self):   # Blank lines counted (N5).
        text = self.rows([k / 60.0 for k in range(60)] + [40.0]).replace("\n", "\n\n", 3)
        with self.assertRaisesRegex(capture.CaptureError, "Row 65 stands alone"):
            capture.read(text)

    def test_a_timecode_across_midnight_stays_in_order(self):
        rows = ["Timecode,JawOpen"] + ["23:59:59:%02d.000,%.4f" % (f, f / 120.0) for f in range(30, 60)] + \
               ["00:00:00:%02d.000,%.4f" % (f, 0.5 + f / 120.0) for f in range(30)]
        take = capture.read("\n".join(rows) + "\n", rate=60.0)
        self.assertTrue(np.all(np.diff(take.values["jawOpen"]) > 0.0))
        self.assertAlmostEqual(take.duration, 59 / 60.0, places=3)


class Landmarks(unittest.TestCase):
    def test_reach_is_the_faces_own(self):
        far = {k: v * 1000.0 + 20000.0 for k, v in TRUTH.items()}   # Millimetres, 20 m from the origin.
        spec.validate({k: v.tolist() for k, v in far.items()})
        stray = dict(TRUTH, CHIN=TRUTH["CHIN"] + np.array([0.0, 0.0, -10.0]))
        with self.assertRaisesRegex(ValueError, "far off the face") as caught:
            spec.validate({k: v.tolist() for k, v in stray.items()})
        message = caught.exception.args[0]
        self.assertTrue(str(message).startswith("CHIN "))   # The agent reads the landmark's ID ...
        self.assertTrue(shown(message).startswith("Chin "))   # ... the person its name, in their language.


class Lists(unittest.TestCase):
    def test_a_list_of_translated_names_reads_in_order_in_arabic(self):   # UI audit FR-13.
        from angelo_agent import rtl_text, ui_text
        names = ["الحاجب الأيسر", "الحاجب الأيمن", "مفصل الفك"]   # Left brow, right brow, jaw hinge (logical).
        shown = [rtl_text.to_visual(name) for name in names]   # As the Arabic catalogue holds them (visual).
        real = ui_text.language
        ui_text.language = lambda: "ar"
        try:
            joined = ui_text.list_join(shown)
        finally:
            ui_text.language = real
        self.assertEqual(rtl_text.to_logical(joined), "\u060c ".join(names))   # First name first, Arabic comma after it.
        ui_text.language = lambda: "ja"
        try:
            self.assertEqual(ui_text.list_join(["A", "B"]), "A\u3001B")
        finally:
            ui_text.language = real
        self.assertEqual(ui_text.list_join(["Left brow", "Chin"]), "Left brow, Chin")


class Receipt(unittest.TestCase):
    def test_trust_and_unknown_checks_reach_the_receipt(self):
        checks = [{"name": "no_folds", "passed": True}, {"name": "sides_mirror", "passed": None},
                  {"name": "landmarks_trusted", "passed": False}]
        receipt = wrapped.face_expressions_receipt({"target": {"shape_keys": list(spec.SHAPES), "face_checks": checks}})
        self.assertIs(receipt["landmarks_trusted"], False)
        self.assertEqual(sorted(receipt["failed_checks"]), ["landmarks_trusted", "sides_mirror"])

    def test_a_board_added_again_is_one_board(self):
        target = {"drivers": list(spec.SHAPES), "shape_keys": list(spec.SHAPES), "base": {}}
        for board in ("Face Face Controls", "Hero rig"):   # Renamed by the person: still the one board.
            objects = {"Face": {"type": "MESH"}, board: {"type": "ARMATURE"}}
            found = wrapped.face_controls_checks({}, {"objects": objects, "target": target},
                                                 {"objects": objects, "target": target})
            self.assertIs(next(c for c in found if c["name"] == "one_board")["passed"], True, board)
        two = {"Face": {"type": "MESH"}, "A": {"type": "ARMATURE"}, "B": {"type": "ARMATURE"}}
        found = wrapped.face_controls_checks({}, {"objects": {"Face": {"type": "MESH"}}, "target": target},
                                             {"objects": two, "target": target})
        self.assertIs(next(c for c in found if c["name"] == "one_board")["passed"], False)


if __name__ == "__main__":
    unittest.main()
