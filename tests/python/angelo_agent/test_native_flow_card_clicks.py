# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A Generation Flow card's five buttons run through the chat's refusal wrapper say a refusal only when they did nothing.
No Blender.

2.3.0 defect this pins (shipped since 1.0.10; found by review of the flows GUI fix, 12-04): the chat runs a flow
card's tick, review stop, Choose, Attach and Stop through ``chat_cards.perform``, which says a falsy result in the
chat as a refusal (``chat_cards.REFUSED``), and ``flow_chat.dispatch`` returned nothing for any action, so each tick, review stop, Choose, Attach and Stop on a flow
card that worked was answered with "This run's steps can't be changed now…" or "…nothing to stop".

Covered, through the chat's own wrapper (``chat_cards.perform`` of ``chat_cards.dispatch``) and the real
``flow_chat.dispatch``: every flow action that does its job says nothing, and each way it does not (no pending call, a
call that is not a run review, an image not ready, a run already finished, an operator that cancelled, an attachment
refused, the message already full) says its refusal. Stand-ins only where the module needs Blender: the run-review test (``flow_tools``), the
chat's view table, the flow host and the operator.

Coverage limit (review ag1-0301, constructed): the overlap fixture resolves the hit itself, as the chat's mouse handler
would, so move, press and release on the thumbnail's Attach and Choose are not driven through the real handler here.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import chat_cards, flow_chat  # noqa: E402

PLAN = {"digest": "d", "lines": [{"node": "Sheet", "review": True}, {"node": "Mesh", "review": False}]}


class Chat:
    """The chat's controller as a card click sees it: its pending calls, attachments and what it says. ``imported``:
    what the reference store returns for a picture, or an exception it raises (the four-file limit)."""

    def __init__(self, pending=(), imported=("photo.png",)):
        self.pending = {call.id: call for call in pending}
        self.attachments, self.said = [], []

        def import_images(paths, existing):
            if isinstance(imported, Exception):
                raise imported
            return list(imported)
        self.references = SimpleNamespace(import_images=import_images)

    def emit(self, kind, message):
        self.said.append((kind, message))


def run_call(identity="call-1", approval=True):
    return SimpleNamespace(id=identity, name="angelo_flow_run", precondition=SimpleNamespace(plan=PLAN),
                           approval=approval)


class FlowCardClicks(unittest.TestCase):
    def setUp(self):
        self.views = {}
        self.host = SimpleNamespace(stopped=True, asset={"status": "ready", "kind": "IMAGE", "files": ["a.png"]})
        library = SimpleNamespace(assets={"asset-1": self.host.asset}, checked_file=lambda asset, name: Path(name))
        host = SimpleNamespace(stop_run=lambda run_id: self.host.stopped, library=lambda: library,
                               run_for=lambda run_id: None, node_state=lambda tree, node: None)
        self.library, self.flows = library, host
        self.operator = {'FINISHED'}
        bpy = SimpleNamespace(ops=SimpleNamespace(angelo=SimpleNamespace(
            flow_choose=lambda **properties: self.operator)))
        self.bpy = bpy
        view = SimpleNamespace(_views=self.views)
        patches = [mock.patch.dict(sys.modules, {"bpy": bpy, "angelo_agent.chat_view": view,
                                                 "angelo_agent.flow_host": host}),
                   mock.patch.object(flow_chat, "is_run_review", lambda call: call.name == "angelo_flow_run")]
        # ``from . import flow_host`` takes the package's attribute first: a real flow_host an earlier file imported in
        # the same process (the whole host suite) would otherwise answer instead of this stand-in.
        package = sys.modules["angelo_agent"]
        patches += [mock.patch.object(package, "flow_host", host, create=True),
                    mock.patch.object(package, "chat_view", view, create=True)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.context = SimpleNamespace(area=SimpleNamespace(as_pointer=lambda: 7, session_uid=7))

    def click(self, chat, action, value):
        """As chat_view.dispatch_action runs a card click: perform of chat_cards.dispatch. (done, what was said)."""
        done = chat_cards.perform(chat, action, lambda: chat_cards.dispatch(self.context, chat, {}, action, value))
        return done, [message for kind, message in chat.said if kind == "message"]

    def test_every_click_that_works_says_nothing(self):
        call = run_call()
        for action, value in (("flow_toggle", (call.id, "Mesh")), ("flow_stop", (call.id, "Sheet")),
                              ("flow_choose", ("Hero", "Sheet", "asset-1")), ("flow_attach", "asset-1"),
                              ("flow_stop_run", "run-1")):
            chat = Chat([call])
            with self.subTest(action=action):
                self.assertEqual(self.click(chat, action, value), (True, []))
        chat = Chat([call])
        self.click(chat, "flow_attach", "asset-1")
        self.assertEqual(chat.attachments, ["photo.png"], "the attached picture is in the message")
        picked = flow_chat.choices(call, self.views[7])
        self.assertEqual(picked, {"excluded": {"Mesh"}, "stops": {"Sheet": False}}, "the clicks landed in the view")

    def test_every_click_that_does_nothing_says_why(self):
        reviewless = SimpleNamespace(id="call-2", name="angelo_studio_generate", approval=True)
        cases = [(Chat(), "flow_toggle", ("call-1", "Mesh")),               # No longer pending.
                 (Chat([run_call(approval=False)]), "flow_stop", ("call-1", "Sheet")),   # Not awaiting approval.
                 (Chat([reviewless]), "flow_toggle", ("call-2", "Mesh")),     # Not a run review.
                 (Chat(imported=()), "flow_attach", "asset-1"),                # The message took nothing.
                 (Chat(imported=ValueError("Attach up to four files per message")), "flow_attach", "asset-1")]
        for chat, action, value in cases:
            with self.subTest(action=action, value=value):
                done, said = self.click(chat, action, value)
                self.assertFalse(done)
                self.assertEqual(len(said), 1, said)
                self.assertEqual(chat.attachments, [], "a refused Attach adds nothing")
        self.host.asset["status"] = "running"   # Not ready yet.
        self.host.stopped = False               # Already finished.
        self.operator = {'CANCELLED'}           # The flow changed since it ran.
        for action, value in (("flow_attach", "asset-1"), ("flow_stop_run", "run-1"),
                              ("flow_choose", ("Hero", "Sheet", "asset-1"))):
            with self.subTest(action=action):
                done, said = self.click(Chat([run_call()]), action, value)
                self.assertFalse(done)
                self.assertEqual(len(said), 1, said)

    def test_attach_at_the_messages_limit_keeps_the_message_and_says_why(self):
        """The real store with a real picture: with one slot free it attaches; with the message full the same picture
        is refused by the limit (not by a missing file), every held reference stays, and Attach's own refusal is said."""
        import struct
        import tempfile
        import uuid
        import zlib
        from angelo_agent.references import MAX_IMAGES, ReferenceStore

        def chunk(kind, data):
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0))
               + chunk(b"IDAT", zlib.compress(b"".join(b"\x00" + b"\xc8\x28\x28" * 8 for _ in range(8))))
               + chunk(b"IEND", b""))   # An 8 x 8 red PNG, written without an imaging library.
        with tempfile.TemporaryDirectory() as folder:
            picture = Path(folder, "a.png")
            picture.write_bytes(png)
            self.host.asset["files"] = [str(picture)]
            store = ReferenceStore(Path(folder, "refs"), str(uuid.uuid4()))
            room = Chat([run_call()])
            room.references = store
            room.attachments = store.import_images([str(picture)]) * (MAX_IMAGES - 1)
            done, said = self.click(room, "flow_attach", "asset-1")
            self.assertTrue(done)
            self.assertEqual((len(room.attachments), said), (MAX_IMAGES, []), "one slot free: it attaches")
            full = Chat([run_call()])
            full.references = store
            held = list(room.attachments)
            full.attachments = list(held)
            done, said = self.click(full, "flow_attach", "asset-1")
        expected = Chat()
        chat_cards.refuse(expected, "flow_attach")
        self.assertFalse(done)
        self.assertEqual(full.attachments, held, "nothing lost")
        self.assertEqual(said, [message for _, message in expected.said], "Attach's own refusal")

    def test_a_click_on_an_outputs_plus_attaches_and_elsewhere_chooses(self):
        """Resolved as the chat resolves a click (chat_view's mouse handler: the first hit that holds the point)."""
        tree = SimpleNamespace(name="Hero")
        self.bpy.data = SimpleNamespace(node_groups={"Hero": tree})
        self.library.assets["asset-1"] = self.host.asset
        self.flows.node_state = lambda tree, node: {"outputs": ["asset-1"], "chosen": None}
        message = {"role": "activity", "tool": "angelo_flow_run", "result": {
            "run_id": "run-1", "flow": "Hero", "status": "DONE",
            "steps": [{"node": "Sheet", "state": "DONE", "outputs": ["asset-1"]}]}}
        ops, _ = flow_chat.run_layout(message, 0, 400, 360, lambda text, width, size: [text], 16)
        hits = [op[1:] for op in ops if op[0] == "hit"]
        thumb = next(op[2:6] for op in ops if op[0] == "thumb")
        plus = next(rect for rect, action, value in hits if action == "flow_attach")

        def clicked(x, y):
            return next((action for rect, action, value in hits
                         if rect[0] <= x < rect[0] + rect[2] and rect[1] <= y < rect[1] + rect[3]), None)
        self.assertEqual(clicked(plus[0] + plus[2] / 2, plus[1] + plus[3] / 2), "flow_attach")
        self.assertEqual(clicked(thumb[0] + 4, thumb[1] + 4), "flow_choose")

    def test_each_flow_action_has_its_own_refusal(self):
        for action in ("flow_toggle", "flow_stop", "flow_choose", "flow_attach", "flow_stop_run"):
            self.assertIn(action, chat_cards.REFUSED)


if __name__ == "__main__":
    unittest.main()
