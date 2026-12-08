# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A Generation Flow run starts only from the dialog that showed it, once (1.0.5 break-it review, part A).

Blender's Repeat Last (Shift+R) and Repeat History call an operator's ``execute`` again with its last properties and
no dialog. ``angelo.flow_run`` compared only the plan's digest with the last dialog's, which a failed or stopped run
leaves unchanged, and the dialog's ticks were already cleared, so a repeat started every paid generation again, the
steps the person had unticked included. The real ``flow_ui`` and ``flow_graph`` run here; ``bpy``, the plan builder and
``start_run`` are stand-ins. Reproduction: notes flow-chrome-105/repro_repeat_last_run.py.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
import angelo_guard_twin  # noqa: E402  C's authority, as the app's (strict: no scope but the one a test opens).

import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))


def _bpy_modules():
    bpy = types.ModuleType("bpy")
    bpy.types = types.ModuleType("bpy.types")
    bpy.types.__getattr__ = lambda name: type(name, (), {})
    bpy.props = types.ModuleType("bpy.props")
    bpy.props.__getattr__ = lambda name: (lambda *args, **kwargs: None)
    handlers = types.ModuleType("bpy.app.handlers")
    handlers.persistent = lambda function: function
    identity = lambda text, context=None: text  # noqa: E731
    bpy.app = SimpleNamespace(translations=SimpleNamespace(pgettext_iface=identity, pgettext_tip=identity,
                                                           pgettext_rpt=identity, pgettext=identity, locale="en_US"),
                              handlers=handlers, background=True)
    bpy.utils = types.ModuleType("bpy.utils")
    bpy.utils.register_class = bpy.utils.unregister_class = lambda cls: None
    previews = types.ModuleType("bpy.utils.previews")
    previews.new = lambda: {}
    bpy.utils.previews = previews
    collection = type("Collection", (list,), {   # As bpy_prop_collection: iterable, and ``get`` by name.
        "get": lambda self, name, default=None: next((item for item in self if item.name == name), default)})
    bpy.data = SimpleNamespace(node_groups=collection())
    return {"bpy": bpy, "bpy.types": bpy.types, "bpy.props": bpy.props, "bpy.app": bpy.app,
            "bpy.app.handlers": handlers, "bpy.utils": bpy.utils, "bpy.utils.previews": previews}


MODULES = _bpy_modules()
with mock.patch.dict(sys.modules, MODULES):
    from angelo_agent import flow_ui  # noqa: E402

FLOW = {"nodes": [{"id": "Cheap", "type": "GENERATE_IMAGE"}, {"id": "Expensive", "type": "GENERATE_3D"}], "links": []}


def _line(node, price):
    return {"node": node, "label": node, "action": "GENERATE", "count": 1, "review": False, "price_each": price,
            "reason": "retry after failure", "account": "acct", "approval_digest": node}


PLAN = {"scope": "ALL", "node": "", "lines": [_line("Cheap", 0.04), _line("Expensive", 0.50)], "digest": "same-plan"}


class Lines(list):
    def clear(self):
        del self[:]

    def add(self):
        item = SimpleNamespace(node="", label="", detail="", include=True, stop=False)
        self.append(item)
        return item


class RunApprovalTests(unittest.TestCase):
    def setUp(self):
        self.started = []
        self.lines = Lines()
        self.context = SimpleNamespace(window=SimpleNamespace(screen=SimpleNamespace(areas=[SimpleNamespace(x=0, y=0, width=2000, height=2000)])), window_manager=SimpleNamespace(
            angelo_flow_run_lines=self.lines, invoke_props_dialog=lambda op, **kwargs: {'RUNNING_MODAL'}))
        flow_ui._dialog.clear()
        self.patches = [mock.patch.dict(sys.modules, MODULES),
                        mock.patch.object(flow_ui, "_tree", lambda name: SimpleNamespace(name=name)),
                        mock.patch.object(flow_ui, "build_plan", lambda tree, window, scope, node: (FLOW, PLAN)),
                        mock.patch.object(flow_ui, "connection_needs", lambda *args, **kwargs: {}),
                        mock.patch.object(flow_ui.flow_host, "connected_kinds", lambda: set()),
                        mock.patch.object(flow_ui.dialog_disclosure, "_metrics", lambda: (20, 2, 5)),
                        mock.patch.object(flow_ui.flow_host, "start_run", lambda tree, selection, owner, scopes=None:
                                          self.started.append(sorted(l["node"] for l in selection["now"])))]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in reversed(self.patches):
            patch.stop()
        flow_ui._dialog.clear()

    def operator(self):
        op = flow_ui.ANGELO_OT_flow_run()
        op.tree, op.scope, op.node, op.approval, op.exclude, op.retake = "Flow", "ALL", "", "", "", ""
        op.reports = []
        op.report = lambda kind, text: op.reports.append((sorted(kind), text))
        return op

    def confirm_cheap_only(self, op, whole=True):
        self.assertEqual(angelo_guard_twin.harness(op.invoke, self.context, None), {'RUNNING_MODAL'})   # The person's click.
        for item in self.lines:
            item.include = item.node == "Cheap"   # The person unticks Expensive.
        self.draw(op, whole)
        return op.execute(self.context)

    def test_escape_drops_only_its_own_dialog(self):
        """Codex r2 NIT: Escape left the dismissed dialog's plan and rows until the next invoke."""
        first, second = self.operator(), self.operator()
        angelo_guard_twin.harness(first.invoke, self.context, None)
        first.cancel(self.context)
        self.assertEqual(flow_ui._dialog, {})
        self.assertEqual(list(self.lines), [])
        angelo_guard_twin.harness(first.invoke, self.context, None)
        angelo_guard_twin.harness(second.invoke, self.context, None)
        first.cancel(self.context)   # The replaced dialog's Escape leaves the newer one's review as it is.
        self.assertEqual(flow_ui._dialog.get("approval"), second.approval)
        self.assertTrue(list(self.lines))

    def draw(self, op, whole=True):
        """The dialog's draw pass before its confirm, each row drawn whole (``whole``) or not (ui_kit.paragraph)."""
        class Layout:
            def __getattr__(self, name):
                return lambda *args, **kwargs: self
        op.layout = Layout()
        self.drawn = []
        rows = lambda text, width: self.drawn.append(text) or ([text] if whole else None)   # noqa: E731
        with mock.patch.object(flow_ui.dialog_disclosure, "rows", rows), \
                mock.patch.object(flow_ui.dialog_disclosure, "_scale", lambda: 1.0), \
                mock.patch.object(flow_ui.dialog_disclosure, "_metrics", lambda: (20, 2, 5)):
            op.draw(self.context)

    def test_the_dialog_starts_what_the_person_confirmed(self):
        self.assertEqual(self.confirm_cheap_only(self.operator()), {'FINISHED'})
        self.assertEqual(self.started, [["Cheap"]])

    def test_a_dialog_that_could_not_show_its_bill_starts_nothing(self):
        op = self.operator()
        self.assertEqual(self.confirm_cheap_only(op, whole=False), {'CANCELLED'})
        self.assertEqual(self.started, [])
        self.assertEqual(op.reports[-1][1], flow_ui.dialog_disclosure.WITHHELD)
        self.assertTrue(any("Billed to these API accounts" in text for text in self.drawn))

    def test_repeating_the_confirmed_run_starts_nothing(self):
        op = self.operator()
        self.confirm_cheap_only(op)
        self.assertEqual(op.execute(self.context), {'CANCELLED'}, "Repeat Last calls execute with the same properties")
        self.assertEqual(self.started, [["Cheap"]], "nothing more started, and never the unticked step")

    def test_a_run_without_its_dialog_starts_nothing(self):
        op = self.operator()
        self.assertEqual(op.execute(self.context), {'CANCELLED'})
        flow_ui._dialog.update(plan=PLAN, flow=FLOW, approval="a-token-from-another-dialog")
        self.assertEqual(op.execute(self.context), {'CANCELLED'}, "a dialog's token is not this operator's")
        self.assertEqual(self.started, [])

    def test_a_newer_dialog_voids_an_older_one(self):
        first, second = self.operator(), self.operator()
        self.assertEqual(angelo_guard_twin.harness(first.invoke, self.context, None), {'RUNNING_MODAL'})
        self.assertEqual(angelo_guard_twin.harness(second.invoke, self.context, None), {'RUNNING_MODAL'})
        for item in self.lines:
            item.include = item.node == "Cheap"
        self.draw(first)   # The older dialog redraws: it certifies nothing for the newer one's plan.
        self.assertNotIn("offered", flow_ui._dialog)
        self.assertEqual(first.execute(self.context), {'CANCELLED'})
        self.assertEqual(self.started, [])
        self.draw(second)   # The newer dialog's plan and rows survived the older one's confirm.
        self.assertEqual(second.execute(self.context), {'FINISHED'})
        self.assertEqual(self.started, [["Cheap"]])

    def test_choices_changed_after_the_draw_run_nothing(self):
        op = self.operator()
        self.assertEqual(angelo_guard_twin.harness(op.invoke, self.context, None), {'RUNNING_MODAL'})
        self.draw(op)   # Drawn with both steps ticked...
        for item in self.lines:
            item.include = item.node == "Cheap"   # ...then one unticked with no redraw: its total was never shown.
        self.assertEqual(op.execute(self.context), {'CANCELLED'})
        self.assertEqual(self.started, [])

    def test_a_window_shrunk_after_the_draw_runs_nothing(self):
        # Codex r2 MUST 2: Blender doesn't rebuild an open dialog when its window shrinks, so the draw's offer in the
        # larger window no longer holds; Return and Numpad Enter press the same confirm, both through execute.
        op = self.operator()
        self.assertEqual(angelo_guard_twin.harness(op.invoke, self.context, None), {'RUNNING_MODAL'})
        for item in self.lines:
            item.include = item.node == "Cheap"
        self.draw(op)
        self.context.window.screen.areas[0].height = 200
        self.assertEqual(op.execute(self.context), {'CANCELLED'})
        self.assertEqual(op.reports[-1][1], flow_ui.dialog_disclosure.WITHHELD)
        self.assertEqual(self.started, [])

    def test_the_run_bills_the_bindings_the_dialog_showed(self):
        """The binding scopes taken when the dialog opened go with the run; a key replaced before Run then stops its
        step at submit (``test_native_flow_step_binding``) instead of billing the new key's account."""
        scopes = iter([{"Cheap": "scope-shown"}, {"Cheap": "scope-after-a-key-change"}])
        received = []
        with mock.patch.object(flow_ui.flow_host, "binding_scopes", lambda lines: next(scopes)), \
                mock.patch.object(flow_ui.flow_host, "start_run",
                                  lambda tree, selection, owner, scopes=None: received.append(scopes)):
            self.assertEqual(self.confirm_cheap_only(self.operator()), {'FINISHED'})
        self.assertEqual(received, [{"Cheap": "scope-shown"}])

    def test_a_run_that_refused_at_once_never_says_it_started(self):
        """A step whose connection binds another key than shown stops the run before anything is sent: the dialog says
        why (translated by ``flow_approvals.step_error``), never "Started"."""
        from angelo_agent import flow_approvals
        refused = SimpleNamespace(refusal=flow_approvals.BINDING_REFUSED)
        with mock.patch.object(flow_ui.flow_host, "start_run", lambda tree, selection, owner, scopes=None: refused):
            op = self.operator()
            self.assertEqual(self.confirm_cheap_only(op), {'FINISHED'})
        self.assertEqual(op.reports, [(["WARNING"], flow_approvals.BINDING_REFUSED)])

    def test_the_operator_is_never_in_repeat_history(self):
        self.assertNotIn('REGISTER', flow_ui.ANGELO_OT_flow_run.bl_options)


class AccountLabels(unittest.TestCase):
    def test_each_account_names_its_provider(self):
        """Codex r1 MUST 4 (display): two connections can share a name and offer the same model; each row says whose."""
        entries = [{"connection": "a", "id": "m", "name": "Seedance 2.0 Fast", "account": "Production", "mode": "fal_api"},
                   {"connection": "b", "id": "m", "name": "Seedance 2.0 Fast", "account": "Production",
                    "mode": "seedream_team"}]
        with mock.patch.dict(sys.modules, MODULES), \
                mock.patch.object(flow_ui.flow_host, "catalog_entries", lambda kind: entries if kind == "VIDEO" else []):
            labels = flow_ui._accounts()
        self.assertEqual(labels[("a", "m")], "Seedance 2.0 Fast · fal · Production")
        self.assertEqual(labels[("b", "m")], "Seedance 2.0 Fast · BytePlus · Production")


if __name__ == "__main__":
    unittest.main()
