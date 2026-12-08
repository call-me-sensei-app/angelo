# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where a key module uses an act outside the hint route, and which branches C's focus or a pointer guards
(``test_native_grant_focus_surfaces``; ``grant_focus_tree`` reads the trees, ``grant_focus_flow`` settles the acts)."""

import ast

from grant_focus_tree import (BUTTONS, DYNAMIC, EXITS, all_params, inert, is_hint_call, label, local_names, name_of,
                              own_nodes, parents_of)


def _dynamic(mod, node):
    """A name built at run time on an add-on module (fail closed): ``getattr(alias, NAME)``, ``vars(alias)``,
    ``alias.__dict__``, ``methodcaller``/``attrgetter``/``eval``/``exec``/``__import__`` (Claude review of
    bbbb8729d75, NIT-1)."""
    if isinstance(node, ast.Call):
        name = name_of(node.func)
        if name in DYNAMIC:   # A constant ``__import__`` names its module: resolved like any import.
            return name != "__import__" or not (node.args and isinstance(node.args[0], ast.Constant))
        if name in ("getattr", "vars") and node.args and mod.is_alias(node.args[0]):
            return name == "vars" or len(node.args) < 2 or not isinstance(node.args[1], ast.Constant)
    return isinstance(node, ast.Attribute) and node.attr == "__dict__" and mod.is_alias(node.value)


def uses(mod, function, flow):
    """Each use of an act in ``function``: ``(node, label)``, in source order. A call of an act or of a carrying
    name (a parameter, a free variable or a local bound to one, a container's item); a load handing one on (not as
    the called function, nor as an argument of a grant_hints call or of an act call judged itself), an attribute
    named like an act on a receiver this test cannot name included; a name built at run time on an add-on module."""
    nodes, local = own_nodes(function), local_names(function)
    names = flow.carried(mod, function, loose=True)
    parents = parents_of(nodes)
    judged, out = set(), []
    for node in nodes:
        if isinstance(node, ast.Call) and flow.is_act(mod, node.func, names, local, loose=True):
            judged.add(id(node))
            out.append((node, label(node)))
        elif _dynamic(mod, node):
            out.append((node, "dynamic: " + ast.unparse(node)))
    for node in nodes:
        getter = isinstance(node, ast.Call) and name_of(node.func) == "getattr"
        if not getter and (not isinstance(node, (ast.Name, ast.Attribute))
                           or not isinstance(getattr(node, "ctx", None), ast.Load)):
            continue
        parent = parents.get(id(node))
        if isinstance(parent, ast.Call) and parent.func is node or isinstance(parent, (ast.Attribute, ast.Subscript)) \
                and getattr(parent, "value", None) is node:
            continue
        if inert(node, parent) or not flow.is_act(mod, node, names, local, loose=True):
            continue
        up, handed = parent, False
        while up is not None:   # An argument of a grant_hints call, or of an act call judged itself: not a use.
            if isinstance(up, ast.Call) and (is_hint_call(mod, up) or id(up) in judged):
                handed = True
                break
            up = parents.get(id(up))
        if not handed:
            out.append((node, label(node)))
    return sorted(out, key=lambda pair: (pair[0].lineno, pair[0].col_offset))


def _assigned(function, name):
    return [n for n in ast.walk(function) if isinstance(n, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.For,
                                                            ast.NamedExpr))
            and any(isinstance(t, ast.Name) and t.id == name and isinstance(t.ctx, ast.Store)
                    for t in ast.walk(n.target if not isinstance(n, ast.Assign) else ast.Tuple(n.targets)))] + \
        [a for a in ast.walk(function) if isinstance(a, ast.arg) and a.arg == name]


def asked(mod, function):
    """``{name: the grant_hints.focus_lost call}`` for each name bound once, and only, to such an answer."""
    out = {}
    for node in ast.walk(function):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) \
                and is_hint_call(mod, node.value, {"focus_lost"}) and len(_assigned(function, node.targets[0].id)) == 1:
            out[node.targets[0].id] = node.value
    return out


def held_branch(mod, test, lost):
    """``(branch, focus_lost call)``: which branch of an ``if`` on ``test`` runs while C still holds the focus ("body"
    or "orelse"), from a grant_hints.focus_lost answer; None when ``test`` is not such a question."""
    def named(node):
        if isinstance(node, ast.Name) and node.id in lost:
            return lost[node.id]
        return node if is_hint_call(mod, node, {"focus_lost"}) else None
    if named(test) is not None:
        return "orelse", named(test)
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not) and named(test.operand) is not None:
        return "body", named(test.operand)
    if isinstance(test, ast.Compare) and len(test.ops) == 1 and named(test.left) is not None \
            and isinstance(test.comparators[0], ast.Constant) and test.comparators[0].value is None:
        branch = "body" if isinstance(test.ops[0], ast.Is) else "orelse" if isinstance(test.ops[0], ast.IsNot) else None
        return (branch, named(test.left)) if branch else None
    return None


def same_control(function, question, node):
    """Whether the use ``node`` acts on the control ``question`` (a focus_lost call) asked about: a call whose
    arguments include the same value expression (each name in it bound at most once in ``function``), and, only when
    both sides are string literals, the same idname (``"flowmenu.row"`` = ``"flowmenu."`` + ``"row"``); computed
    control IDs are not matched statically."""
    if not isinstance(node, ast.Call) or len(question.args) < 4:
        return False
    idname, value = question.args[2], question.args[3]
    if any(len(_assigned(function, n.id)) > 1 for n in ast.walk(value) if isinstance(n, ast.Name)):
        return False
    dumped = ast.dump(value)
    if not any(ast.dump(a) == dumped for a in list(node.args) + [k.value for k in node.keywords]):
        return False
    literal = []
    for arg in node.args:
        if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str)):
            break
        literal.append(arg.value)
    return not (isinstance(idname, ast.Constant) and literal) or "".join(literal) == idname.value


def _event_type(function, node):
    """Whether ``node`` is the event's type: ``<a parameter>.type``, or a name bound once to one."""
    if isinstance(node, ast.Attribute) and node.attr == "type" and isinstance(node.value, ast.Name):
        return node.value.id in all_params(function) and len(_assigned(function, node.value.id)) == 1
    if isinstance(node, ast.Name):
        bound = _assigned(function, node.id)
        if len(bound) != 1 or not isinstance(bound[0], ast.Assign) or len(bound[0].targets) != 1:
            return False
        target, value = bound[0].targets[0], bound[0].value
        if isinstance(target, ast.Tuple) and isinstance(value, ast.Tuple) and len(target.elts) == len(value.elts):
            value = next((v for t, v in zip(target.elts, value.elts)   # kind, value = event.type, event.value
                          if isinstance(t, ast.Name) and t.id == node.id), None)
        elif not isinstance(target, ast.Name):
            return False
        return value is not None and _event_type(function, value)
    return False


def pointer_only(mod, function, test):
    """Whether every key ``test`` admits is a pointer button or Escape: the event's type ``==`` such a literal or
    ``in`` a literal set or module constant set of them; an ``and`` with one such term; an ``or`` of only such terms.
    Never under ``not``; never a wheel; never another value's type."""
    def keys(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return {node.value}
        if isinstance(node, (ast.Set, ast.Tuple, ast.List)) and all(isinstance(e, ast.Constant) for e in node.elts):
            return {e.value for e in node.elts}
        if isinstance(node, ast.Name) and node.id in mod.sets:
            return mod.sets[node.id]
        return None
    if isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], (ast.Eq, ast.In)):
        values = keys(test.comparators[0])
        return bool(values) and values <= BUTTONS and _event_type(function, test.left)
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.And):
        return any(pointer_only(mod, function, value) for value in test.values)
    if isinstance(test, ast.BoolOp) and isinstance(test.op, ast.Or):
        return all(pointer_only(mod, function, value) for value in test.values)
    return False


def branch_guarded(mod, function, node):
    """Whether ``node`` sits where C still holds the focus on the control it acts on (a focus_lost answer decides it,
    read from the tree), or on a branch only pointer buttons or Escape reach."""
    lost = asked(mod, function)

    def within(branch):
        return any(sub is node for part in (branch if isinstance(branch, list) else [branch]) for sub in ast.walk(part))
    for n in ast.walk(function):
        if not isinstance(n, (ast.If, ast.IfExp)):
            continue
        held = held_branch(mod, n.test, lost)
        if held is not None and within(getattr(n, held[0])) and same_control(function, held[1], node):
            return True
        if pointer_only(mod, function, n.test) and within(n.body):
            return True
    for block in (b for b in ast.walk(function) if isinstance(getattr(b, "body", None), list)):
        for statements in (block.body, getattr(block, "orelse", None) or []):   # An early way out when lost.
            for index, statement in enumerate(statements):
                held = held_branch(mod, statement.test, lost) if isinstance(statement, ast.If) else None
                if held is not None and held[0] == "orelse" and statement.body \
                        and isinstance(statement.body[-1], EXITS) and same_control(function, held[1], node):
                    if any(within(after) for after in statements[index + 1:]):
                        return True
    return False


def reports_focus(mod, node, focus_position=8):
    """Whether ``node`` reports a focus to C: ``grant_guard.canvas_regions`` given a focus (by keyword, at
    ``focus_position`` or through ``*``/``**``), ``grant_focus.report`` however imported, or a ``GUARD.focus``."""
    if not isinstance(node, ast.Call):
        return False
    name = name_of(node.func)
    if name == "canvas_regions":
        return (any(k.arg in ("focus", None) for k in node.keywords) or len(node.args) > focus_position
                or any(isinstance(a, ast.Starred) for a in node.args))
    owner = node.func.value if isinstance(node.func, ast.Attribute) else None
    return mod.resolve(node.func) == ("grant_focus", "report") or (
        name == "focus" and name_of(owner) in ("GUARD", "guard"))
