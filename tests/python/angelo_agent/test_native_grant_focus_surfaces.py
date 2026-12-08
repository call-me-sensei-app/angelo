"""Every surface that reports a keyboard focus to C answers a key on a focus C no longer holds with the hint, never
"Only your own click…" (grant_focus; Claude reviews of 05bcc65efe9 S2, 0f143cd8ea6 MUST-1/SHOULD-2, 50c4356acce
MUST-2 and 72ebe387242 SHOULD-2).

Read from the add-on's syntax trees, every module at any depth (``grant_focus_tree``, ``grant_focus_flow`` and ``grant_focus_judge`` hold the reading):

* every way to report a focus to C is found: ``grant_guard.canvas_regions`` given a focus (by keyword, by position or
  through ``**``), ``grant_focus.report`` and a direct ``GUARD.focus``; each module that does is in ``KEY_PATHS``;
* a surface's key modules are its reporting module itself plus those listed; every ``key_answer``, ``key_refused`` and
  ``focus_lost`` call there asks C through ``grant_hints`` only (a local helper of the same name is not the route),
  naming the surface and a prefix its report uses (``answer_at`` takes a prebuilt spot and is skipped by that check);
* names are resolved through each module's imports (``from . import grant_guard as _grant_guard``, ``from
  .grant_guard import by_click``) and ``getattr`` with a constant; the acts are found by closure: every function (a
  module-level lambda included) whose body reaches ``grant_guard.ticketed`` directly, through another act or through
  a name that carries one, a function an act-reaching decorator wraps, and a module-level, class-level or ``self``
  name bound to one; act-carrying parameters are found by flow, from what the add-on's calls pass them, never by
  their names (Claude review of bbbb8729d75, SHOULD-1);
* in each key module every USE of an act is judged, in every function and in the module's and each class's own
  statements: a call (of an act, or of a carrying parameter, free variable, local or container item), a load that
  hands one on (a dict, ``partial``, a lambda's body, a callback argument, a binding, an attribute named like an act
  on a receiver the test cannot name), and a name built at run time on an add-on module (``getattr`` with a
  computed name, ``vars``, ``__dict__``, ``methodcaller``, ``eval``), except as an argument of a ``grant_hints``
  call or of an act call judged itself. A use passes when it is a call on the branch where C still holds the focus
  on that control as a ``grant_hints.focus_lost`` answer decides (read from the tree: ``if not lost`` / ``if
  lost is None`` bodies, the ``else`` of ``if lost`` / ``if lost is not None``, code after an early way out whose
  test is true when lost; ``lost`` bound once, to the route's own focus_lost; same-control matching compares the
  value expression with each name in it bound at most once, and checks the control ID only when both sides are
  string literals — computed control IDs are outside this static check), on a branch every key it admits is a pointer
  button or Escape (the event's own type ``==`` or ``in``
  literals or a module constant set of them; never a wheel, never under ``not``, ``not in`` or an ``or`` with
  another term), or when ``EXEMPT`` counts it with its reason (reviewed like code; no comment counts);
* a surface with no Tab of its own never offers "Press Tab" (every ``key_answer``, ``key_refused`` and ``focus_lost``
  call there passes ``hint=None``; ``answer_at`` is skipped by that check).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import unittest

from grant_focus_flow import Flow, addon_flow
from grant_focus_judge import branch_guarded, reports_focus, uses
from grant_focus_tree import Module, hint_calls, mentioning, module, name_of

ROUTE = {"grant_guard", "grant_focus", "grant_hints"}   # The route itself: where focus reports and hints are made.
# Reporting module -> (its other key modules, the surface name as both write it, the prefixes its keys use, takes Tab).
KEY_PATHS = {
    "chat_view": (("chat_key_arming", "chat_popovers"), '"chat:%d"', ('"canvas.',), True),
    "card_host_input": ((), '"card"', ("PREFIX",), True),
    "providers_page_actions": (("providers_page_host", "providers_menu_input"), '"providers"', ('"page.', '"sheet.'),
                               True),
    "studio": (("studio_input",), '"studio:%d"', ('"studio.',), True),
    "flow_menu_guard": (("flow_menu",), "SURFACE", ('"flowmenu.',), False),
}
# (module, function, callee) -> (how many such calls, why none is a key on a reported focus). Reviewed like code: a
# new call in a listed function fails until it is routed or counted here with its reason.
EXEMPT = {
    ("card_host_input", "act", "grant_guard.ticketed"):
        (1, "the card's act itself; its keys reach it only through grant_hints.key_answer"),
    ("providers_page_host", "act", "grant_guard.ticketed"):
        (1, "the page's act itself; its keys reach it only through grant_hints.key_answer"),
    ("providers_page_host", "_sheet_event", "card_list_input.popover_route"):
        (1, "the open list's key handler, handed _pop_act which runs only through grant_hints.key_answer"),
    ("providers_page_actions", "sheet_key", "grant_guard.ticketed"):
        (1, "the sheet's key_event wrapper itself; its keys reach it only through grant_hints.key_answer"),
    ("providers_page_host", "modal", "self._sheet_event"): (1, "the page's modal hands an event to its open sheet"),
    ("providers_page_host", "modal", "self._menu_event"): (1, "the page's modal hands an event to its open ⋯ menu"),
    ("providers_page_host", "_menu_event", "act"):
        (1, "the ⋯ menu's act handed to providers_menu_input, whose calls of it are checked there"),
    ("studio_input", "activate", "grant_guard.ticketed"):
        (1, "Studio's activate itself; its keys reach it only through grant_hints.key_answer or answer_at"),
    ("studio_input", "studio_click", "grant_guard.ticketed"):
        (1, "an item's pointer release (a drag that ended as a click)"),
    ("chat_view", "_clicked", "grant_guard.by_click"):
        (1, "the chat's act itself; keys reach it through activate_control, run by grant_hints.key_answer"),
    ("chat_view", "activate_control", "_clicked"):
        (1, "the chat's act, handed to chat_key_arming as dispatch and run there only through grant_hints.key_answer"),
    ("chat_view", "kept", "modal"): (1, "the chat's modal handler re-entered for the same event, not an activation"),
    ("chat_view", "_kept_alive", "kept"): (1, "the handler kept alive across a restart, not an activation"),
    ("chat_view", "invoke", "self.modal"): (1, "the chat's modal handler started, not an activation"),
    ("chat_view", "modal", "activate_control"):
        (1, "the chat's act handed to chat_key_arming.key, which runs it only through grant_hints.key_answer"),
    ("chat_view", "modal", "chat_cover_input.popover_event"):
        (1, "the open popover's events go to its handler (popover_event, handed here), whose keys act only through "
            "chat_popovers.by_key"),
    ("chat_key_arming", "_dispatch", "dispatch"):
        (2, "the chat's act, which chat_key_arming.key hands to grant_hints.key_answer with _dispatch: never on a key"),
    ("providers_page_host", "_menu_event", "providers_menu_input.event"):
        (1, "the open ⋯ menu's own handler, handed the page's act: its calls of it are judged in providers_menu_input"),
    ("studio_input", "activate", "refusable"):
        (1, "runs the ticketed lambda counted above with Studio's refusal handling (refusable calls what it is handed)"),
    ("studio_input", "studio_click", "refusable"):
        (1, "runs the ticketed lambda counted above with Studio's refusal handling (refusable calls what it is handed)"),
}


class EverySurfaceReportingFocusAnswersTheKey(unittest.TestCase):
    def test_every_reporting_surface_is_listed(self):
        candidates = set(mentioning("canvas_regions")) | set(mentioning("report", every=("grant_focus",))) \
            | set(mentioning("GUARD", "guard", every=("focus",)))   # Only these can report (reports_focus).
        reporting = {name for name in candidates if name not in ROUTE
                     and any(reports_focus(module(name), node) for node in ast.walk(module(name).tree))}
        self.assertEqual(sorted(reporting), sorted(KEY_PATHS), "a surface reporting focus to C: list its key path")

    def test_the_enumeration_finds_every_way_to_report(self):
        mod = Module("fixture", "from . import grant_focus as gf\n")
        for case in ("grant_guard.canvas_regions(w, r, s, hits, 1.0, rtl, prefix=p, focus=f)",
                     "grant_guard.canvas_regions(w, r, s, hits, 1.0, rtl, p, True, f)",
                     "grant_guard.canvas_regions(w, r, s, hits, **extra)",
                     "grant_guard.canvas_regions(*args)",
                     "gf.report(guard, w, s, i, d, regions, False)",
                     "grant_authority.GUARD.focus(w, s, i, d, False)"):
            with self.subTest(case=case):
                self.assertTrue(reports_focus(mod, ast.parse(case).body[0].value))
        self.assertFalse(reports_focus(mod, ast.parse("grant_guard.canvas_regions(w, r, s, hits, 1.0, rtl)").body[0].value))
        self.assertFalse(reports_focus(mod, ast.parse("ui.focus(x)").body[0].value))

    def test_each_key_path_asks_about_the_surface_and_prefix_it_reported(self):
        for reporter, (keys, surface, prefixes, takes_tab) in KEY_PATHS.items():
            self.assertIn(surface, module(reporter).source, "its report's name")
            for name in (reporter,) + keys:
                mod = module(name)
                bound = {target.id for assign in ast.walk(mod.tree) if isinstance(assign, ast.Assign)
                         and surface in (ast.get_source_segment(mod.source, assign.value) or "")
                         for target in assign.targets if isinstance(target, ast.Name)}
                for node in hint_calls(mod):
                    if name_of(node.func) == "answer_at":   # A spot already made: no surface or prefix in it.
                        continue
                    text = ast.get_source_segment(mod.source, node)
                    with self.subTest(surface=reporter, keys=name, line=node.lineno):
                        self.assertTrue(surface in text or any(isinstance(sub, ast.Name) and sub.id in bound
                                                               for sub in ast.walk(node)), "no surface name: " + text)
                        self.assertTrue(any(prefix in text for prefix in prefixes), "no prefix: " + text)
                        if not takes_tab:
                            self.assertTrue(any(k.arg == "hint" and isinstance(k.value, ast.Constant)
                                                and k.value.value is None for k in node.keywords),
                                            "a surface with no Tab offers Tab: " + text)

    def test_every_use_of_an_act_a_key_reaches_takes_the_route_or_is_exempt(self):
        flow, used = addon_flow(), {}
        for reporter, (keys, _surface, _prefixes, _tab) in KEY_PATHS.items():
            for name in (reporter,) + keys:
                mod = module(name)
                for function in mod.scopes:
                    for node, label in uses(mod, function, flow):
                        if branch_guarded(mod, function, node):
                            continue
                        key = (name, function.name, label)
                        if key in EXEMPT:
                            used[key] = used.get(key, 0) + 1
                            continue
                        with self.subTest(module=name, function=function.name, line=node.lineno, use=label):
                            self.fail("%s:%d %s uses the act %s outside grant_hints: route it, or count it in "
                                      "EXEMPT with why it is not a key on a reported focus"
                                      % (name, node.lineno, function.name, label))
        wrong = {k: (used.get(k, 0), v[0]) for k, v in EXEMPT.items() if used.get(k, 0) != v[0]}
        self.assertEqual(wrong, {}, "EXEMPT counts the uses it names exactly (found, listed): a new one is routed or "
                                    "counted with its reason")

    def test_acts_and_carrying_parameters_are_found_by_closure_and_flow(self):
        flow = addon_flow()
        for key in (("grant_guard", "by_click"), ("card_host_input", "act"), ("providers_page_host", "act")):
            self.assertIn(key, flow.found)
        # The chat's act reaches chat_key_arming.key as ``dispatch`` and _dispatch through grant_hints.key_answer.
        self.assertIn("dispatch", flow.carrying.get(("chat_key_arming", "key"), ()))
        self.assertIn("dispatch", flow.carrying.get(("chat_key_arming", "_dispatch"), ()))


def judge(source, function_name="key", name="fixture"):
    """The unguarded uses of an act in ``function_name`` of a fixture module (acts and carrying parameters: the
    add-on's, plus the fixture's own by closure and flow)."""
    mod, addon_wide = Module(name, source), addon_flow()
    flow = Flow([mod], addon_wide.found, addon_wide.carrying)   # Copies: the fixture's own never join the add-on's.
    function = next(f for f in mod.scopes if f.name == function_name)
    return [label for node, label in uses(mod, function, flow) if not branch_guarded(mod, function, node)]


IMPORTS = "from . import grant_guard, grant_hints\n"
LOST = "    lost = grant_hints.focus_lost(w, s, i, v)\n"


class GuardFixtures(unittest.TestCase):
    """One fixture per way to fool the guard (Claude reviews of 72ebe387242, SHOULD-2, and of bbbb8729d75, SHOULD-1
    and NIT-1), and the shapes it accepts."""

    def assert_caught(self, body, *labels, function="key"):
        self.assertEqual(judge(IMPORTS + body, function), list(labels))

    def test_branch_polarity_is_read_from_the_tree(self):
        act = "        grant_guard.ticketed(p, a, v, f)\n"
        self.assert_caught("def key(e):\n" + LOST + "    if lost is None:\n" + act)
        self.assert_caught("def key(e):\n" + LOST + "    if not lost:\n" + act)
        self.assert_caught("def key(e):\n" + LOST + "    if lost:\n        return\n" + act[4:])
        self.assert_caught("def key(e):\n" + LOST + "    if lost is not None:\n        grant_guard.show(lost)\n"
                           "    else:\n" + act)
        self.assert_caught("def key(e):\n" + LOST + "    if lost is not None:\n" + act, "grant_guard.ticketed")
        self.assert_caught("def key(e):\n" + LOST + "    if lost is None:\n        return\n" + act[4:],
                           "grant_guard.ticketed")
        self.assert_caught("def key(e):\n" + LOST + act[4:], "grant_guard.ticketed")

    def test_the_answer_must_be_the_routes_own_once_and_about_the_same_control(self):
        act = "    if lost is None:\n        grant_guard.ticketed(p, a, v, f)\n"
        self.assert_caught("def focus_lost(*a):\n    return None\ndef key(e):\n    lost = focus_lost(w, s, i, v)\n"
                           + act, "grant_guard.ticketed")
        self.assert_caught("def key(e):\n" + LOST + "    lost = None\n" + act, "grant_guard.ticketed")
        self.assert_caught("def key(e, other):\n" + LOST + "    if lost is None:\n"
                           "        grant_guard.ticketed(p, a, other, f)\n", "grant_guard.ticketed")
        self.assert_caught("def key(e):\n    lost = grant_hints.focus_lost(w, s, 'menu.row', v)\n"
                           "    if lost is None:\n        grant_guard.ticketed('menu.', 'other', v, f)\n",
                           "grant_guard.ticketed")
        self.assert_caught("def key(e):\n    lost = grant_hints.focus_lost(w, s, 'menu.row', v)\n"
                           "    if lost is None:\n        grant_guard.ticketed('menu.', 'row', v, f)\n")

    def test_pointer_and_escape_branches_are_read_from_the_tree(self):
        consts = "BUTTONS = frozenset({'LEFTMOUSE', 'RIGHTMOUSE'})\n"
        for test, caught in (("e.type == 'LEFTMOUSE'", False), ("e.type in {'LEFTMOUSE', 'ESC'}", False),
                             ("kind in BUTTONS and e.value == 'RELEASE'", False), ("kind not in BUTTONS", True),
                             ("e.type in {'RET', 'ESC'}", True), ("not mouse or e.type == 'RIGHTMOUSE'", True),
                             ("e.type == 'LEFTMOUSE' or e.type == 'RET'", True), ("last.type == 'LEFTMOUSE'", True),
                             ("e.type == 'WHEELUPMOUSE'", True), ("mouse in BUTTONS", True)):
            with self.subTest(test=test):
                body = consts + ("def key(e, mouse):\n    kind = e.type\n    last = self.last\n    if %s:\n"
                                 "        grant_guard.ticketed(p, a, v, f)\n" % test)
                self.assertEqual(judge(IMPORTS + body), ["grant_guard.ticketed"] if caught else [])

    def test_imports_and_indirect_uses_are_resolved(self):
        for body, labels in (
                ("from . import grant_guard as _grant_guard\ndef key(e):\n    _grant_guard.ticketed(p, a, v, f)\n",
                 ["_grant_guard.ticketed"]),
                ("from .grant_guard import by_click\ndef key(e):\n    by_click(a, v, f)\n", ["by_click"]),
                ("def key(e):\n    getattr(grant_guard, 'ticketed')(p, a, v, f)\n",
                 ["getattr(grant_guard, 'ticketed')"]),
                ("def key(e):\n    ACTS = {'go': grant_guard.ticketed}\n    ACTS['go'](p, a, v, f)\n",
                 ["grant_guard.ticketed", "ACTS['go']"]),
                ("import functools\ndef key(e):\n    functools.partial(grant_guard.ticketed, p)(a, v, f)\n",
                 ["grant_guard.ticketed"]),
                ("GO = lambda: grant_guard.ticketed(p, a, v, f)\ndef key(e):\n    GO()\n", ["GO"]),
                ("def key(self, e):\n    self.host.act(a, v)\n", ["self.host.act"]),
                ("def key(e, card, host):\n    host.after(0, card.act)\n", ["card.act"]),
                ("def key(e, card):\n    fn = card.act\n    fn(a, v)\n", ["card.act", "fn"])):
            with self.subTest(labels=labels):
                self.assertEqual(judge(IMPORTS + body), labels)

    def test_carrying_parameters_are_found_by_flow(self):
        call = "def outer(e):\n    key(e, %s)\n"
        for passed in ("dispatch=grant_guard.ticketed", "grant_guard.ticketed", "**{'dispatch': grant_guard.ticketed}"):
            with self.subTest(passed=passed):
                self.assert_caught("def key(e, dispatch):\n    if e.type == 'RET':\n        dispatch(1)\n"
                                   + call % passed, "dispatch")
        self.assert_caught("def key(e, **kwargs):\n    kwargs['dispatch'](1)\n" + call % "dispatch=grant_guard.ticketed",
                           "kwargs['dispatch']")
        self.assert_caught("def key(e, dispatch):\n    dispatch(1)\n" + call % "dispatch=print")
        handed = ("def run(state, dispatch):\n    dispatch(state)\n"
                  "def key(e, dispatch):\n    grant_hints.key_answer(w, s, i, v, run, e, dispatch)\n"
                  + call % "dispatch=grant_guard.ticketed")
        self.assert_caught(handed, "dispatch", function="run")
        self.assert_caught(handed)
        nested = "def key(e, dispatch):\n    def run():\n        dispatch(1)\n    run()\n" + call % "grant_guard.ticketed"
        self.assert_caught(nested, "dispatch", function="run")
        self.assert_caught(nested, "run")

    def test_module_and_class_bindings_are_judged_where_they_are_made(self):
        self.assert_caught("go = grant_guard.ticketed\ndef key(e):\n    go(1)\n", "go")
        self.assert_caught("go = grant_guard.ticketed\n", "grant_guard.ticketed", function="<module>")
        self.assert_caught("import functools\nGO = functools.partial(grant_guard.ticketed, 1)\n",
                           "grant_guard.ticketed", function="<module>")
        fire = "class H:\n    fire = staticmethod(grant_guard.ticketed)\n    def key(self, e):\n        self.fire(1)\n"
        self.assert_caught(fire, "self.fire")
        self.assert_caught(fire, "grant_guard.ticketed", function="<class H>")

    def test_a_callable_stored_on_a_pointer_branch_and_called_on_a_key_is_caught(self):
        self.assert_caught("def key(self, e):\n    if e.type == 'LEFTMOUSE':\n"
                           "        self.pending = lambda: grant_guard.ticketed(1)\n    if e.type == 'RET':\n"
                           "        self.pending()\n", "self.pending")
        self.assert_caught("def key(e, todo):\n    if e.type == 'LEFTMOUSE':\n        todo.append(grant_guard.ticketed)\n"
                           "    for fn in todo:\n        fn(1)\n", "fn")

    def test_a_decorator_that_injects_the_ticket_makes_an_act(self):
        self.assert_caught("def ticketing(f):\n    def wrapper(*a):\n        grant_guard.ticketed(1)\n"
                           "        return f(*a)\n    return wrapper\n@ticketing\ndef go():\n    pass\n"
                           "def key(e):\n    go()\n", "go")

    def test_names_built_at_run_time_fail_closed(self):
        for expression in ("getattr(grant_guard, NAME)(1)", "vars(grant_guard)['ticketed'](1)",
                           "grant_guard.__dict__['ticketed'](1)", "operator.methodcaller('ticketed', 1)(grant_guard)",
                           "eval('grant_guard.ticketed')(1)"):
            with self.subTest(expression=expression):
                self.assertTrue(judge(IMPORTS + "import operator\ndef key(e):\n    %s\n" % expression))

    def test_a_route_or_a_hint_argument_is_not_a_use(self):
        self.assert_caught("def key(e):\n    grant_hints.key_answer(w, s, i, v, grant_guard.ticketed, p, a, v, f)\n")
        self.assert_caught("from .grant_hints import key_answer as ask\n"
                           "def key(e):\n    ask(w, s, i, v, grant_guard.by_click, a, v, f)\n")

    def test_a_local_helper_named_like_a_hint_is_not_the_route(self):
        mod = Module("fixture", IMPORTS + "def key_refused(a, b):\n    pass\nkey_refused(1, 2)\n"
                     "grant_hints.key_refused(1, 2)\n")
        self.assertEqual(len(hint_calls(mod)), 1)


if __name__ == "__main__":
    unittest.main()
