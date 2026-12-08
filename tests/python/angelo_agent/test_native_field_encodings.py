# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests: field digests from the native fast pass and the Python capture compare only on shared fields.

2.3.0 W-26 r6 review: a disabled Bevel added to a plain mesh moved it from the native fast pass to the Python capture,
whose geometry (and most other) digests use another encoding, and the delta reported an exact geometry change. The
compiled cases are in test_blender_scene_delta_producers.py."""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT / "scripts/addons_core"), str(Path(__file__).resolve().parent)]

from angelo_agent import field_encodings, recovery_evidence  # noqa: E402
from angelo_agent.request_recovery import RecoveryBarrier  # noqa: E402
from angelo_agent.scene_query_results import delta_changes  # noqa: E402

F = field_encodings
FAST = {"encoding": F.NATIVE_FAST, "encodings": dict(F.FAST_ENCODINGS)}
PY = {"encoding": F.PYTHON, "encodings": {"transform": F.NATIVE_TRANSFORM, "context": F.CONTEXT,
                                          "geometry": "mesh:native"}}
PY_OWN_TRANSFORM = {"encoding": F.PYTHON, "encodings": {"context": F.CONTEXT, "geometry": "mesh:native"}}
PY_EDIT = {"encoding": F.PYTHON, "encodings": dict(PY["encodings"], geometry="mesh:edit")}
PY_INEXACT = {"encoding": F.PYTHON, "encodings": dict(PY["encodings"], context="context:unproven")}


def row(fields, tag, exact=True, handle="scn:e:1"):
    return dict({"summary": {"object": handle}, "fields": dict(fields), "exact": exact}, **tag)


def snapshot(*rows):
    return {"objects": {r["summary"]["object"]: r for r in rows}, "membership_complete": True}


def delta(before, after):
    return delta_changes(snapshot(before), snapshot(after))


BASE = {"name": "n1", "geometry": "g-fast", "modifiers": "m-fast", "transform": "t", "context": "c"}
SWITCHED = {"name": "n-py", "geometry": "g-py", "modifiers": "m-py", "transform": "t", "context": "c",
            "operator_state": "o"}
OBJECT = {"name": "n", "geometry": "xxh3:g", "modifiers": "m", "transform": "t", "context": "c", "mode": "OBJECT"}


class LabelTests(unittest.TestCase):
    def test_each_geometry_reader_has_its_own_label(self):
        self.assertEqual(F.mesh_encoding(None), "mesh:none")
        self.assertEqual(F.mesh_encoding({"source": "LIVE_EDIT_MESH", "geometry_revision": "ab"}), "mesh:edit")
        self.assertEqual(F.mesh_encoding({"source": "ORIGINAL_MESH", "geometry_revision": "xxh3:ab"}), "mesh:native")
        self.assertEqual(F.mesh_encoding({"source": "ORIGINAL_MESH", "geometry_revision": "ab"}), "mesh:python")

    def test_labels_default_to_the_reader_and_tagging_copies_them(self):
        self.assertEqual(F.label({}, "geometry"), "python")
        self.assertEqual(F.label(FAST, "geometry"), "native_fast")
        self.assertEqual(F.label(FAST, "transform"), F.label(PY, "transform"))
        tagged = F.tagged({"fields": {}}, FAST)
        self.assertEqual((tagged["encoding"], tagged["encodings"]), ("native_fast", F.FAST_ENCODINGS))
        self.assertIsNot(tagged["encodings"], FAST["encodings"])
        self.assertEqual(F.tagged({}, {})["encoding"], "python")


class DeltaAcrossReadersTests(unittest.TestCase):
    def test_a_reader_switch_names_no_uncompared_field(self):
        changes, unchanged, uncertain = delta(row(BASE, FAST), row(SWITCHED, PY))
        self.assertEqual(changes, [{"change": "UNCERTAIN", "object": {"object": "scn:e:1"},
                                    "reason": "revision_source_changed"}])
        self.assertEqual((unchanged, uncertain), (0, 1))
        changes, _, uncertain = delta(row(SWITCHED, PY), row(BASE, FAST))   # Either direction.
        self.assertEqual(([c["change"] for c in changes], uncertain), (["UNCERTAIN"], 1))

    def test_a_shared_field_that_differs_is_named_but_not_exact(self):
        changes, _, uncertain = delta(row(BASE, FAST), row(dict(SWITCHED, transform="t2", context="c2"), PY))
        self.assertEqual(changes, [{"change": "MODIFIED", "object": {"object": "scn:e:1"},
                                    "fields": ["context", "transform"], "exact": False}])
        self.assertEqual(uncertain, 1)

    def test_a_python_transform_of_its_own_encoding_is_not_compared(self):
        changes, _, _ = delta(row(BASE, FAST), row(dict(SWITCHED, transform="t-own"), PY_OWN_TRANSFORM))
        self.assertEqual([c["change"] for c in changes], ["UNCERTAIN"])

    def test_entering_edit_mode_never_reads_as_a_geometry_change(self):
        """r7 review MUST 2: one Python reader, but the geometry digest is a BMesh one in Edit Mode."""
        editing = dict(OBJECT, geometry="b2:edit", mode="EDIT")
        changes, _, uncertain = delta(row(OBJECT, PY), row(editing, PY_EDIT))
        self.assertEqual(changes, [{"change": "MODIFIED", "object": {"object": "scn:e:1"}, "fields": ["mode"],
                                    "exact": False}])
        self.assertEqual(uncertain, 1)
        changes, _, _ = delta(row(editing, PY_EDIT), row(dict(editing, geometry="b2:edit2"), PY_EDIT))
        self.assertEqual(changes[0]["fields"], ["geometry"])   # Edit Mode to Edit Mode still compares, exactly.
        self.assertTrue(changes[0]["exact"])

    def test_an_inexact_capture_never_compares_its_context(self):
        """r7 review SHOULD: a budget-limited capture hashed the frame without proving the object depends on it."""
        changes, _, _ = delta(row(OBJECT, PY), row(dict(OBJECT, context="c-frame"), PY_INEXACT, exact=False))
        self.assertEqual(changes, [{"change": "UNCERTAIN", "object": {"object": "scn:e:1"},
                                    "reason": "baseline_or_current_work_budget"}])

    def test_adding_or_clearing_a_dependency_target_is_an_exact_change(self):
        """r8 review MUST: a target assigned or cleared changes the dependency digest itself; the shared targets'
        readers decide comparability, so the delta stays exact. A retained target switching geometry readers (into
        Edit Mode) is what leaves the field uncompared."""
        none = dict(PY["encodings"], dependencies=F.dependencies_label({}))
        one = dict(PY["encodings"], dependencies=F.dependencies_label({"scn:e:9": "mesh:none"}))
        edited = dict(PY["encodings"], dependencies=F.dependencies_label({"scn:e:9": "mesh:edit"}))
        before = dict(OBJECT, dependencies="d0")
        for old, new in ((none, one), (one, none)):
            changes, _, uncertain = delta(row(before, {"encoding": "python", "encodings": old}),
                                          row(dict(before, dependencies="d1"), {"encoding": "python", "encodings": new}))
            self.assertEqual(changes, [{"change": "MODIFIED", "object": {"object": "scn:e:1"},
                                        "fields": ["dependencies"], "exact": True}])
            self.assertEqual(uncertain, 0)
        changes, _, uncertain = delta(row(before, {"encoding": "python", "encodings": one}),
                                      row(dict(before, dependencies="d1"), {"encoding": "python", "encodings": edited}))
        self.assertEqual([c["change"] for c in changes], ["UNCERTAIN"])
        self.assertEqual(uncertain, 1)
        label = one["dependencies"]
        self.assertTrue(F._targets_agree(label, F.dependencies_label({"scn:e:9": "mesh:none", "scn:e:8": "mesh:native"})))
        self.assertFalse(F._targets_agree(label, edited["dependencies"]))
        self.assertFalse(F._targets_agree(label, "dependencies:not json"))

    def test_one_reader_on_both_sides_stays_exact(self):
        for tag in (FAST, PY, {}):   # {}: an untagged row counts as a Python one.
            changes, unchanged, uncertain = delta(row(BASE, tag), row(dict(BASE, geometry="g2"), tag))
            self.assertEqual(changes, [{"change": "MODIFIED", "object": {"object": "scn:e:1"}, "fields": ["geometry"],
                                        "exact": True}])
            self.assertEqual((unchanged, uncertain), (0, 0))
            self.assertEqual(delta(row(BASE, tag), row(BASE, tag)), ([], 1, 0))


class RecoveryAcrossReadersTests(unittest.TestCase):
    def _barrier(self, before):
        barrier = RecoveryBarrier.__new__(RecoveryBarrier)
        barrier.pending = {"before": {"scn:e:1": before}, "not_captured": [], "unexplained": [], "changes": [],
                           "current": [], "bytes": 0}
        return barrier

    def _record(self, fields, tag, revision, values=None):
        with recovery_evidence.collect() as records:
            recovery_evidence.object_capture(dict(
                {"summary": {"object": "scn:e:1", "object_revision": revision}, "fields": dict(fields),
                 "captured": dict(values or {}), "exact": True}, **tag))
        return records["scn:e:1"]

    def test_records_carry_the_labels_and_merge_keeps_them(self):
        record = self._record(BASE, FAST, "r1")
        self.assertEqual((record["encoding"], record["encodings"]), ("native_fast", F.FAST_ENCODINGS))
        with recovery_evidence.collect() as records:
            recovery_evidence.merge({"scn:e:1": record})
        self.assertEqual(records["scn:e:1"]["encodings"], F.FAST_ENCODINGS)
        self.assertNotIn("encoding", self._record(BASE, {}, "r1"))

    def test_a_switch_is_unexplained_and_names_the_uncompared_fields(self):
        values = {"transform": {"location": [0, 0, 0]}}
        barrier = self._barrier(self._record(BASE, FAST, "r1", values))
        barrier._explain("scn:e:1", self._record(SWITCHED, PY, "r2", values))
        self.assertEqual(barrier.pending["unexplained"], [{"handle": "scn:e:1", "fields": [], "uncompared": [
            "geometry", "modifiers", "name", "operator_state"]}])
        self.assertEqual(barrier.pending["changes"], [])

    def test_an_explained_transform_keeps_the_partial_comparison_explicit(self):
        """r7 review MUST 1: a transform the values explain never hides the fields that were not compared."""
        barrier = self._barrier(self._record(BASE, FAST, "r1", {"transform": {"location": [0, 0, 0]}}))
        barrier._explain("scn:e:1", self._record(dict(SWITCHED, transform="t2"), PY, "r2",
                                                 {"transform": {"location": [1, 0, 0]}}))
        self.assertEqual([r["field"] for r in barrier.pending["changes"]], ["transform"])
        self.assertEqual(barrier.pending["unexplained"], [{"handle": "scn:e:1", "fields": [], "uncompared": [
            "geometry", "modifiers", "name", "operator_state"]}])

    def test_a_large_dependency_set_keeps_the_record_and_compares_only_when_equal(self):
        """r9 review MUST: 300 targets made a 17 KB label and recovery dropped the whole record. Past LABEL_TARGETS
        the label is a small digest: the record (with its transform values) is kept, equal digests compare, and a
        changed big set is uncompared, never a wrong exact claim."""
        many = {"scn:e:%d" % index: "mesh:none" for index in range(300)}
        label = F.dependencies_label(many)
        self.assertTrue(label.startswith(F.DIGESTED))
        self.assertLess(len(label), 80)
        self.assertEqual(label, F.dependencies_label(dict(many)))
        grown = F.dependencies_label(dict(many, **{"scn:e:999": "mesh:none"}))
        self.assertFalse(F._comparable(label, grown))
        self.assertTrue(F._comparable(label, label))
        small = F.dependencies_label({"scn:e:1": "mesh:none"})
        self.assertFalse(F._comparable(small, label))
        tag = {"encoding": "python", "encodings": dict(PY["encodings"], dependencies=label)}
        record = self._record(BASE, tag, "r1", {"transform": {"location": [0, 0, 0]}})
        self.assertEqual(record["encodings"]["dependencies"], label)
        self.assertEqual(record["values"], {"transform": {"location": [0, 0, 0]}})

    def test_one_reader_still_names_every_changed_field(self):
        barrier = self._barrier(self._record(BASE, FAST, "r1"))
        with patch.object(barrier, "_keep_rows"):
            barrier._explain("scn:e:1", self._record(dict(BASE, geometry="g2", name="n2"), FAST, "r2"))
        self.assertEqual(barrier.pending["unexplained"], [{"handle": "scn:e:1", "fields": ["geometry", "name"]}])


class TransformReadersAgreeTests(unittest.TestCase):
    def test_both_native_transform_readers_hash_the_same_sequence(self):
        """The shared transform label rests on the bulk pass and the standalone digest emitting the same bytes; the
        compiled suite compares their digests on varied objects. Here: the same tag and field order in both."""
        def calls(body):
            import re
            return re.findall(r"update_(?:floats(?:_finite)?|float(?:_finite)?|pod|str)\(([^,)]+)", body)
        read = (ROOT / "source/blender/python/intern/bpy_angelo_read.cc").read_text(encoding="utf-8")
        bulk = read[read.index('"angelo:transform:v1"'):]
        bulk = bulk[:bulk.index("return true;")]
        finger = (ROOT / "source/blender/python/intern/bpy_angelo_fingerprint.cc").read_text(encoding="utf-8")
        alone = finger[finger.index('"angelo:transform:v1"'):]
        alone = alone[:alone.index("hexdigest_py")]
        normalise = [c.replace("uint32_t(0", "parent_uid").strip() for c in calls(bulk)]
        self.assertEqual(normalise, [c.strip() for c in calls(alone) if not c.startswith("ob->parent->")])


if __name__ == "__main__":
    unittest.main()
