# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A link's editors hear it ended only after its write-backs ended and reached them as its own saves
(``engine_link_announce``; doc/angelo/engine_link.rst, "Saving").

Covered (R2 Mac GUI red test_blender_godot_link_busy, 2026-12-04): Godot switched the link from crate.glb to
crate.blend 1.2 s after Angelo's save 5 of crate.glb; that save's write-back wrote crate.glb about 2 s later, after the
switch, and its "saved" was dropped with the link, so Godot kept save 4 while the file held save 5. Now the link ends
at once in Angelo, but its "ended" (and the next link's "opened", and that link's news) waits until the write-back
ended: the editors hear "saved" (or why it wasn't written) while the asset is still theirs, then "ended". Held out:
Stop Editing and a failed write the same way; two switches in a row; an end already finished but not yet taken; the
link turned off (no wait); the next link's live scene held until its "opened"; and the writer's queue: one waiting
write per file and link, a replaced one says so, an exception never leaves it running. The real ``WriteBack`` runs, with only
its child stood in (held until the test lets it end).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
from host_waits import CAP_S  # noqa: E402  A completion wait's cap: only a hang reaches it.

import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_native_engine_link_state as base  # noqa: E402  (its stand-in bpy and harness)

engine_link, assets, godot_link_assets = base.engine_link, base.assets, base.godot_link_assets
from angelo_agent import engine_link_writeback  # noqa: E402  (imported under the stand-in by engine_link_saves)

WriteBack = engine_link_writeback.WriteBack


class HeldChildren:
    """Stands in for ``WriteBack._run``: each write waits until ``end(key_part, error)`` lets it end."""

    def __init__(self):
        self.gates, self.errors, self.ran, self.lock = {}, {}, [], threading.Lock()

    def gate(self, target):
        with self.lock:
            return self.gates.setdefault(target, threading.Event())

    def run(self, writer, key, blend, target, *args, **kwargs):
        self.ran.append(target)
        if not self.gate(target).wait(CAP_S):
            return "held past the cap"
        error = self.errors.get(target)
        if isinstance(error, BaseException):
            raise error
        return error

    def end(self, target, error=None):
        self.errors[target] = error
        self.gate(target).set()


class EndAfterWriteBackTests(unittest.TestCase):
    setUp_base = base.LinkStateTests.setUp
    link_base = base.LinkStateTests.link
    open = base.LinkStateTests.open

    def setUp(self):
        self.setUp_base()
        self.children = HeldChildren()
        self.enterContext(mock.patch.object(WriteBack, "_run", lambda writer, *a, **k: self.children.run(writer, *a, **k)))
        self.writer = WriteBack()
        engine_link._state.update(writeback=self.writer, announce=[], links=0)
        self.published = []   # The live export (its own tests: test_native_engine_link_cadence) stood in.
        self.real_publish = engine_link.publish
        self.enterContext(mock.patch.object(engine_link, "publish", lambda window: self.published.append(window)))
        self.addCleanup(self.release_all)

    def release_all(self):
        for gate in list(self.children.gates.values()):
            gate.set()

    def link(self, ident="res://crate.glb", client=1):
        """Link ``ident`` as accepting a request does (``accept``: the link before ends, then ``_begin``)."""
        asset = godot_link_assets.resolve({"project": str(self.project), "asset": ident})
        if engine_link._state["session"] is not None:
            engine_link._end("replaced")
        engine_link._state["opening"] = {"asset": asset, "client": client, "id": "7"}
        engine_link._begin(None)
        return asset

    def save(self, asset):
        base.BPY.data.filepath = asset.editable
        engine_link._save_post(asset.editable)

    def headers(self, kind=None):
        return [(client, header) for client, header in self.server.sent if kind is None or header["type"] == kind]

    def ended_writing(self, target):
        """Let ``target``'s write end and wait for the writer to report it (not yet taken)."""
        self.children.end(target)
        deadline = time.monotonic() + CAP_S
        while self.writer.busy(target) and time.monotonic() < deadline:
            time.sleep(0.01)

    def flow(self):
        """What the asking editor (client 1) heard after the first "opened", as (type, asset): broadcasts reach
        every editor of the project, replies only it."""
        sent = [(header["type"], header.get("asset")) for client, header in self.server.sent if client == 1]
        return sent[sent.index(("opened", "res://crate.glb")) + 1:]

    def test_a_switch_while_the_asset_is_written_ends_after_its_saved(self):
        glb = self.link()
        self.save(glb)   # Save 1 of crate.glb: its write-back runs (held).
        blend = self.link("res://crate.blend")   # The switch: the link ends here at once.
        self.assertEqual(engine_link.session(), blend)
        engine_link._tick()
        self.assertEqual(self.flow(), [], "nothing about the switch while crate.glb is being written")
        self.ended_writing(glb.path)
        engine_link._tick()
        self.assertEqual(self.flow(), [("saved", "res://crate.glb"), ("ended", "res://crate.glb"),
                                       ("opened", "res://crate.blend")])
        saved = self.headers("saved")[0][1]
        self.assertEqual(saved["save"], 1)
        self.assertIsNone(engine_link._state["facts"]["save"], "the new link's facts never take the old save")

    def test_stop_editing_and_a_failed_write_end_after_they_are_said(self):
        glb = self.link()
        self.save(glb)
        engine_link.end()   # Stop Editing while it is written.
        self.assertEqual(self.flow(), [])
        self.children.end(glb.path, "RuntimeError: disk full")
        deadline = time.monotonic() + CAP_S
        while self.writer.busy() and time.monotonic() < deadline:
            time.sleep(0.01)
        engine_link._tick()
        kinds = [kind for kind, _asset in self.flow()]
        self.assertEqual(kinds, ["status", "ended"], "why, then the end")
        status = self.headers("status")[0][1]
        self.assertEqual(status["code"], "write_failed")
        self.assertNotIn("saved", kinds)

    def test_two_switches_keep_every_announcement_in_order(self):
        glb = self.link()
        self.save(glb)
        self.link("res://crate.blend")
        self.link("res://other.glb")   # A second switch before crate.glb is written.
        engine_link._tick()
        self.assertEqual(self.flow(), [])
        self.ended_writing(glb.path)
        engine_link._tick()
        order = [entry for entry in self.flow() if entry[0] != "saved"]
        self.assertEqual(order, [("ended", "res://crate.glb"), ("opened", "res://crate.blend"),
                                 ("ended", "res://crate.blend"), ("opened", "res://other.glb")])
        sent = self.flow()
        self.assertLess(sent.index(("saved", "res://crate.glb")), sent.index(("ended", "res://crate.glb")))

    def test_an_end_already_finished_but_not_taken_still_comes_first(self):
        """The write ended between two ticks: its end is not taken yet when the link ends, and must not be lost."""
        glb = self.link()
        self.save(glb)
        self.ended_writing(glb.path)   # Ended, reported, not yet taken (``finished`` not called).
        self.assertTrue(engine_link.announce.in_flight(engine_link._state, 1))
        self.link("res://crate.blend")
        self.assertEqual(self.flow(), [])
        engine_link._tick()
        kinds = self.flow()
        self.assertLess(kinds.index(("saved", "res://crate.glb")), kinds.index(("ended", "res://crate.glb")))

    def test_turning_the_link_off_says_it_ended_at_once(self):
        glb = self.link()
        self.save(glb)
        engine_link.end()
        self.server.close = lambda: None
        with mock.patch.object(engine_link.protocol, "remove_record"), mock.patch.object(engine_link, "_unlisten"):
            engine_link.stop()
        self.assertIn(("ended", "res://crate.glb"), [(h["type"], h.get("asset")) for _c, h in self.server.sent])
        self.assertEqual(engine_link._state["announce"], [])

    def test_the_next_link_s_scene_waits_for_its_opened(self):
        glb = self.link()
        self.save(glb)
        self.link("res://crate.blend")
        self.published.clear()
        with mock.patch.object(engine_link, "_window", lambda: None), \
                mock.patch.object(engine_link.cadence, "due", lambda *args: True):
            engine_link._tick()
            self.assertEqual(self.published, [], "no scene before its link is announced")
            self.ended_writing(glb.path)
            engine_link._tick()   # The announcements go out, then its scene.
        self.assertEqual(self.published, [None])
        self.assertEqual(self.flow()[-1], ("opened", "res://crate.blend"))


    def all_written(self, *targets):
        for target in targets:
            self.children.end(target)
        deadline = time.monotonic() + CAP_S
        while self.writer.busy() and time.monotonic() < deadline:
            time.sleep(0.01)

    def test_a_batch_of_ends_is_staged_whole_before_any_end_goes_out(self):
        """Review r1 MUST 1: save A twice while its first write runs, switch to B and save, switch back to A and save
        (since review r2 it waits behind B: one waiting write per file and link). Every end in one tick: each link's editors
        hear its saves before its "ended"."""
        glb = self.link()
        self.save(glb)
        self.save(glb)   # Waits; written after the first (one waiting write per file and link).
        other = self.link("res://other.glb")
        self.save(other)
        self.link("res://crate.glb")
        self.save(glb)
        self.all_written(glb.path, other.path)   # Every end reported before the tick takes them.
        engine_link._tick()
        self.assertEqual(self.flow(), [("saved", "res://crate.glb"), ("saved", "res://crate.glb"),
                                       ("ended", "res://crate.glb"), ("opened", "res://other.glb"),
                                       ("saved", "res://other.glb"), ("ended", "res://other.glb"),
                                       ("opened", "res://crate.glb"), ("saved", "res://crate.glb")])
        self.assertEqual([header["save"] for _client, header in self.headers("saved") if _client == 1], [1, 2, 3, 4])
        self.assertEqual(self.children.ran, [glb.path, glb.path, other.path, glb.path], "crate.glb's newest last")

    def test_replies_never_overtake_a_waiting_announcement(self):
        """Review r1 MUST 3: the editor that asked for B asks for another asset before B's "opened" went out: its
        "pending" follows "opened", so the plugin never clears the newer card's wait."""
        glb = self.link()
        self.save(glb)
        self.link("res://crate.blend")
        self.open(asset="res://other.glb")
        self.assertEqual(self.flow(), [])
        self.ended_writing(glb.path)
        engine_link._tick()
        self.assertEqual(self.flow(), [("saved", "res://crate.glb"), ("ended", "res://crate.glb"),
                                       ("opened", "res://crate.blend"), ("pending", "res://other.glb")])

    def test_a_stalled_write_holds_the_end_only_so_long(self):
        """Review r1 MUST 5: a write that never ends (a hung mount) must not hold every later transition. The
        announcements' clock is the test's own, moved past ``WAIT_S`` by hand: with real time, a loaded runner
        (Windows CI, 2.3.0 R11) spent the whole short wait between the switch and the first tick."""
        clock = [1000.0]
        with mock.patch.object(engine_link.announce, "time", SimpleNamespace(monotonic=lambda: clock[0])), \
                mock.patch.object(engine_link.announce, "WAIT_S", 120.0):
            glb = self.link()
            self.save(glb)
            self.link("res://crate.blend")
            engine_link._tick()
            self.assertEqual(self.flow(), [])
            clock[0] += 119.0   # Still inside the wait: the stalled write holds the end.
            engine_link._tick()
            self.assertEqual(self.flow(), [])
            clock[0] += 2.0   # Past it: the end and the next link go out without the write.
            engine_link._tick()
        self.assertEqual(self.flow(), [("ended", "res://crate.glb"), ("opened", "res://crate.blend")])
        self.ended_writing(glb.path)
        engine_link._tick()
        self.assertNotIn(("saved", "res://crate.glb"), self.flow(), "its news went with the link (as before 2.3.0)")

    def test_no_live_scene_while_an_announcement_waits(self):
        """Review r1 MUST 2: the agent's PUSH calls ``publish`` directly; nothing is exported or sent then."""
        glb = self.link()
        self.save(glb)
        self.link("res://crate.blend")
        from angelo_agent import engine_link_live
        with mock.patch.object(engine_link_live, "publish", side_effect=AssertionError("exported")):
            self.assertEqual(self.real_publish(None), 0)

    def test_the_writer_and_its_file_order_outlive_turning_the_link_off(self):
        """Review r1 MUST 4: a new writer at each start could finish a newer save before the old one's child
        replaced the file. One writer per process keeps each file's order."""
        import inspect
        source = inspect.getsource(engine_link.start)
        self.assertIn('writeback=_state["writeback"] or WriteBack()', source)
        stop = inspect.getsource(engine_link.stop)
        self.assertLess(stop.index("_written()"), stop.index("announce.flush(_state, force=True)"),
                        "ends already reported reach the editors before the link is off")


    def test_a_relinked_asset_s_save_waits_behind_the_old_link_s_last_one(self):
        """Review r2 MUST 1: save A twice while its first write runs, Stop Editing, link A again and save: the new
        link's save waits behind the old link's (never replaces it), and the old link's editors hear both its saves
        before its "ended"."""
        glb = self.link()
        self.save(glb)
        self.save(glb)
        engine_link.end()
        self.link()
        self.save(glb)
        self.all_written(glb.path)
        engine_link._tick()
        self.assertEqual(self.flow(), [("saved", "res://crate.glb"), ("saved", "res://crate.glb"),
                                       ("ended", "res://crate.glb"), ("opened", "res://crate.glb"),
                                       ("saved", "res://crate.glb")])
        self.assertEqual([header["save"] for client, header in self.headers("saved") if client == 1], [1, 2, 3])
        self.assertEqual(self.children.ran, [glb.path] * 3, "every save written, the newest last")


    def test_a_held_save_is_answered_only_after_its_saved_went_out(self):
        """Review r3 MUST 3: an editor's own re-import report (unnumbered, as Godot's scan sends) received while a
        save's "saved" still waits must never confirm that save."""
        facts = base.engine_link_facts
        glb = self.link()
        self.save(glb)
        blend = self.link("res://crate.blend")
        self.save(blend)   # A .blend: its "saved" goes at once, unless an announcement waits, as now.
        number = engine_link._state["facts"]["save"]["save"]
        report = {"type": "status", "code": "reimported", "asset": "res://crate.blend"}
        engine_link._handle(1, dict(report))
        self.assertIsNone(facts.save_ack(engine_link._state["facts"], 1, number), "its saved is still waiting")
        self.ended_writing(glb.path)
        engine_link._tick()
        self.assertIn(("saved", "res://crate.blend"), self.flow())
        self.assertIsNone(facts.save_ack(engine_link._state["facts"], 1, number), "a report from before it went out")
        engine_link._handle(1, dict(report))
        self.assertIsNotNone(facts.save_ack(engine_link._state["facts"], 1, number))


class PluginSourceTests(unittest.TestCase):
    """Review r2 MUSTs 2 and 3 in the shipped Godot and Unity plugins (their editors aren't on the host): only a
    request's own answer ends its wait, and an asset the editor stopped still re-imports its last save until Angelo's
    "ended" or "closed" (doc/angelo/engine_link.rst). Unreal's wait is exercised through its handler
    (test_native_unreal_link_live)."""

    ADDON = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"

    def test_godot(self):
        text = (self.ADDON / "godot_addon/angelo_link/plugin.gd").read_text(encoding="utf-8")
        handler = text[text.index("func _on_message"):text.index("## The connection's state")]
        opened = handler[handler.index('"opened":'):handler.index('"refused":')]
        self.assertIn('answer == _waiting_id if answer != "" else waiting == asset', opened)
        refused = handler[handler.index('"refused":'):handler.index('"scene":')]
        self.assertIn('header.get("id")) == _waiting_id', refused)
        saved = handler[handler.index('"saved":'):handler.index('"closed":')]
        self.assertIn("asset == _closing", saved)
        stop = text[text.index("func stop_link"):]
        self.assertLess(stop.index('"type": "close"'), stop.index("_closing = linked"))

    def test_unity(self):
        text = (self.ADDON / "unity_package/com.hyperbond.angelo-link/Editor/AngeloLink.cs").read_text(encoding="utf-8")
        handler = text[text.index("static void OnMessage"):]
        self.assertIn('answer != "" ? answer == _waitingId : Waiting == asset',
                      handler[handler.index('case "opened":'):handler.index('case "refused":')])
        self.assertIn('LinkProtocol.Text(header, "id") == _waitingId',
                      handler[handler.index('case "refused":'):handler.index('case "scene":')])
        self.assertIn("asset == _closing", handler[handler.index('case "saved":'):handler.index('case "closed":')])
        self.assertIn("_closing = Linked;", text[text.index("public static void StopLink"):])
        # Review r3 MUSTs 1 and 2: the stopped asset keeps its placement repair; each model's root is its own.
        imported = text[text.index("internal static void OnImported"):text.index("static void OnShown")]
        self.assertLess(imported.index("Placements(closing)"), imported.index("if (Linked == \"\""))
        self.assertNotIn("_modelRoot ", text)
        self.assertIn("_modelRoots[asset] = after;", text)


class WriterQueueTests(unittest.TestCase):
    def setUp(self):
        self.children = HeldChildren()
        self.enterContext(mock.patch.object(WriteBack, "_run", lambda writer, *a, **k: self.children.run(writer, *a, **k)))
        self.writer = WriteBack()
        self.addCleanup(lambda: [gate.set() for gate in self.children.gates.values()])

    def ends(self, count):
        done, deadline = [], time.monotonic() + CAP_S
        while len(done) < count and time.monotonic() < deadline:
            done += self.writer.finished()
            time.sleep(0.01)
        return done

    def test_one_waiting_write_per_file_in_the_order_files_were_asked(self):
        self.writer.request(("a", 1, 1), "/p/a.blend", "/p/a.glb", "gltf", {})
        self.writer.request(("a", 2, 1), "/p/a.blend", "/p/a.glb", "gltf", {})
        self.writer.request(("b", 1, 1), "/p/b.blend", "/p/b.glb", "gltf", {})
        self.writer.request(("a", 3, 1), "/p/a.blend", "/p/a.glb", "gltf", {})
        self.assertEqual(self.writer.finished(), [(("a", 2, 1), engine_link_writeback.REPLACED)])
        self.assertEqual(self.writer.pending(), [("a", 1, 1), ("a", 3, 1), ("b", 1, 1)])
        self.assertTrue(self.writer.busy("/p/b.glb"))
        self.assertFalse(self.writer.busy("/p/c.glb"))
        for target in ("/p/a.glb", "/p/a.glb", "/p/b.glb"):
            self.children.end(target)
        done = self.ends(3)
        self.assertEqual([key for key, _error in done], [("a", 1, 1), ("a", 3, 1), ("b", 1, 1)])
        self.assertEqual(self.children.ran, ["/p/a.glb", "/p/a.glb", "/p/b.glb"], "a.glb's newest kept its turn")
        self.assertFalse(self.writer.busy())

    def test_a_later_link_s_save_of_a_file_never_replaces_an_earlier_link_s(self):
        self.writer.request(("a", 1, 1), "/p/a.blend", "/p/a.glb", "gltf", {}, link=1)
        self.writer.request(("a", 2, 1), "/p/a.blend", "/p/a.glb", "gltf", {}, link=1)
        self.writer.request(("a", 3, 2), "/p/a.blend", "/p/a.glb", "gltf", {}, link=2)
        self.assertEqual(self.writer.finished(), [])
        self.assertEqual(self.writer.pending(), [("a", 1, 1), ("a", 2, 1), ("a", 3, 2)])
        self.children.end("/p/a.glb")
        self.assertEqual([key for key, error in self.ends(3)], [("a", 1, 1), ("a", 2, 1), ("a", 3, 2)])

    def test_an_end_not_yet_taken_is_still_pending(self):
        self.writer.request("k", "/p/a.blend", "/p/a.glb", "gltf", {})
        self.children.end("/p/a.glb")
        deadline = time.monotonic() + CAP_S
        while self.writer.busy() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.writer.pending(), ["k"])
        self.assertEqual(self.writer.finished(), [("k", None)])
        self.assertEqual(self.writer.pending(), [])

    def test_an_exception_in_a_write_ends_it_and_the_next_runs(self):
        self.children.errors["/p/a.glb"] = ValueError("bad")
        self.writer.request("a", "/p/a.blend", "/p/a.glb", "gltf", {})
        self.writer.request("b", "/p/b.blend", "/p/b.glb", "gltf", {})
        self.children.end("/p/a.glb", ValueError("bad"))
        self.children.end("/p/b.glb")
        self.assertEqual(self.ends(2), [("a", "ValueError"), ("b", None)])
        self.assertFalse(self.writer.busy())


if __name__ == "__main__":
    unittest.main()
