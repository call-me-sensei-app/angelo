# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""No holding tool commits on a key an agent's opening or a key typed for something else could send (the break-it of
187375ca829, M1): a holding tool (``input_policy.HOLDING_TOOLS``) takes the window's input ahead of the chat, so a
modal an agent script opened would take the person's chat Return as its own confirm.

Every holding tool is classified here, so a new one is classified when it is written, and each class is checked in
the tool's source (no Blender):

* ``pointer only``: its modal commits on no key (Return or Enter appear nowhere in it);
* ``ends only``: Return or Enter only ends the modal returning ``{'CANCELLED'}`` (each stroke commits on pointer
  release, never on a key);
* ``grant``: it is a grant-guarded operator (``grant_guard.guard``), so its commit needs the person's own ticket;
* ``drawn points``: it opens hovering, its hover handler takes no key, and only the person's own press on the mesh
  leaves it, so every Return it takes after that commits a shape the person drew;
* ``refuses agents, armed``: its invoke refuses agent code first (``rig_auto.agent_acting``, which counts a modal an
  agent started), and its Return builds only after the person's own pointer moved or pressed in its view;
* ``refuses agents, hover``: its invoke refuses agent code first (``agent_tool_scope.agent_acting``), it opens with
  no choice hovered (``'hover': None``), and choosing ``None`` stays modal without running any choice.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import input_policy  # noqa: E402

CLASSES = {"angelo.accept_native_preview": "grant", "angelo.flow_menu": "pointer only",
           "angelo.render_region_draw": "pointer only", "angelo.shape_cut": "drawn points",
           "angelo.lasso_target_select": "pointer only",
           "angelo.auto_rig_markers": "refuses agents, armed",
           "angelo.uv_layout_run": "pointer only",   # UV Layout by hand: Esc stops it; it commits on no key.
           "angelo.decal_place": "pointer only",   # Decals by hand: clicks place, Esc ends; it commits on no key.
           "angelo.light_place": "pointer only",   # Light Positioning: a click keeps it, Esc puts it back.
           "angelo.pixel_paint": "pointer only",   # Pixel Pencil: pointer paints/releases, Esc/RMB end; no key commits.
           "angelo.scatter_paint": "ends only",    # Scatter Paint: strokes commit on release; Return/Enter only end it.
           "angelo.stylized_hair_draw": "pointer only",  # Stylized Hair Draw: LMB/hotkeys draw/bridge/thicken; no Return/Enter.
           "angelo.stylized_hair_profile_editor": "pointer only",  # 2D Hair Profile Editor: Apply/Cancel buttons; no Return/Enter.
           "angelo.helper_wheel": "refuses agents, hover",   # Quick Helpers wheel: agent invoke refused; hover starts None.
           "angelo.pose_tween_slider": "refuses agents, pointer armed",
           "angelo.char_conform_pin_modal": "refuses agents, pointer armed",
           "angelo.puppet_pose_modal": "refuses agents, pointer armed",
           "angelo.garment_sketch_folds": "refuses agents, pointer armed",
           "angelo.retopo_surface_draw": "refuses agents, pointer armed",
           "angelo.rig_transfer_joints_modal": "refuses agents, pointer armed",
           "angelo.anim_motion_trail_edit": "refuses agents, pointer armed",
           "angelo.garment_live_drape": "refuses agents, pointer armed",
           "angelo.garment_draw_panel": "refuses agents, pointer armed",
           "angelo.tactile_hand_feel": "refuses agents, pointer armed"}
KEYS = ("'RET'", "'NUMPAD_ENTER'", '"RET"', '"NUMPAD_ENTER"')


def operator(idname):
    """(module source, class node) of the operator registered as ``idname``."""
    for path in sorted(ADDON.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        if idname not in text:
            continue
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.ClassDef) and any(
                    isinstance(item, ast.Assign) and ast.unparse(item.targets[0]) == "bl_idname"
                    and getattr(item.value, "value", None) == idname for item in node.body):
                return text, node
    raise AssertionError("no operator registers %s" % idname)


def method(cls, name):
    return next((n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == name), None)


class HoldingToolConfirms(unittest.TestCase):
    def test_every_holding_tool_is_classified(self):
        self.assertEqual(set(CLASSES), set(input_policy.HOLDING_TOOLS))

    def test_each_keeps_its_class(self):
        for idname, kind in CLASSES.items():
            with self.subTest(tool=idname, kind=kind):
                text, cls = operator(idname)
                modal = ast.unparse(method(cls, "modal") or cls)
                keys = [k for k in KEYS if k in modal]
                if kind == "pointer only":
                    self.assertEqual(keys, [], "its modal must commit on no key")
                elif kind == "ends only":
                    modal_node = method(cls, "modal")
                    ret_ifs = [n for n in ast.walk(modal_node) if isinstance(n, ast.If)
                               and any(k in ast.unparse(n.test) for k in KEYS)]
                    self.assertTrue(ret_ifs, "expected Return/Enter branch to end the modal")
                    for branch in ret_ifs:
                        self.assertEqual([ast.unparse(stmt) for stmt in branch.body], ["return self._end(context)"])
                    end_src = ast.unparse(method(cls, "_end"))
                    self.assertIn("return {'CANCELLED'}", end_src)
                    self.assertNotIn("_start_stroke", end_src)
                    self.assertNotIn("_dab", end_src)
                elif kind == "grant":
                    self.assertIn("grant_guard.guard(%s" % cls.name, text)
                elif kind == "drawn points":
                    self.assertIn("self.state, ", ast.unparse(method(cls, "invoke")))
                    self.assertIn("'HOVER', ", ast.unparse(method(cls, "invoke")))
                    self.assertIn("'HOVER': self._hover", modal)
                    hover = method(cls, "_hover")
                    self.assertEqual([k for k in KEYS if k in ast.unparse(hover)], [])
                    leaves = [n for n in ast.walk(hover) if isinstance(n, ast.If) and "self.state =" in ast.unparse(n)
                              and not any("self.state =" in ast.unparse(c) for c in ast.iter_child_nodes(n)
                                          if isinstance(c, ast.If))]
                    self.assertTrue(leaves and all("'LEFTMOUSE'" in ast.unparse(n.test) for n in leaves))
                elif kind == "refuses agents, hover":
                    invoke = ast.unparse(method(cls, "invoke"))
                    self.assertLess(invoke.index("agent_tool_scope.agent_acting()"),
                                    invoke.index("modal_handler_add"))
                    self.assertIn("'hover': None", text.replace('"', "'"))
                    choose = ast.unparse(method(cls, "_choose"))
                    self.assertIn("if index is None", choose)
                    self.assertLess(choose.index("if index is None"), choose.index("_operator("))
                elif kind == "refuses agents, pointer armed":
                    inv_node = method(cls, "invoke")
                    invoke = ast.unparse(inv_node)
                    self.assertLess(invoke.index("agent_tool_scope.agent_acting()"),
                                    invoke.index("modal_handler_add"))
                    armed_init = False
                    for stmt in ast.walk(inv_node):
                        if not isinstance(stmt, ast.Assign):
                            continue
                        for tgt in stmt.targets:
                            if ast.unparse(tgt) == "self._armed" and isinstance(stmt.value, ast.Constant) and stmt.value.value is False:
                                armed_init = True
                            elif isinstance(tgt, ast.Tuple) and isinstance(stmt.value, ast.Tuple) and len(tgt.elts) == len(stmt.value.elts):
                                for te, ve in zip(tgt.elts, stmt.value.elts):
                                    if ast.unparse(te) == "self._armed" and isinstance(ve, ast.Constant) and ve.value is False:
                                        armed_init = True
                    self.assertTrue(armed_init, "invoke must initialize self._armed = False")
                    step = ast.unparse(method(cls, "_modal_step") or method(cls, "modal"))
                    self.assertIn("self._armed = True", step)
                    enter_idx = min(step.index(k) for k in KEYS if k in step)
                    enter = step[enter_idx:]
                    self.assertIn("_armed", enter)
                    self.assertLess(enter.index("_armed"), enter.index("return {'FINISHED'}"))
                else:
                    invoke = ast.unparse(method(cls, "invoke"))
                    self.assertLess(invoke.index("refusal(context, obj)"), invoke.index("modal_handler_add"))
                    refusal = ast.unparse(next(n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef)
                                               and n.name == "refusal"))
                    self.assertIn("rig_auto.agent_acting()", refusal)
                    enter = modal[modal.index("('RET', 'NUMPAD_ENTER')"):]
                    self.assertLess(enter.index("armed"), enter.index("_build"))


if __name__ == "__main__":
    unittest.main()
