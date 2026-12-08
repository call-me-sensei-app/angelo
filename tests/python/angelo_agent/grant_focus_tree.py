# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The syntax-tree reading behind ``test_native_grant_focus_surfaces``: which add-on code is an act (reaches
``grant_guard.ticketed``), which names carry one, and where a key module uses one outside the hint route.

* **Modules** are parsed once per process (``addon``); names resolve through each module's imports (``from . import
  grant_guard as _gg``, ``from .grant_guard import by_click``) and ``getattr`` with a constant.
* **Scopes**: every function, every module-level ``name = lambda``, and each module's and class's own statements
  (``<module>``, ``<class Name>``), so a binding is judged where it is made.
* **Acts**, by closure: a function whose body calls an act or a name that carries one; one decorated by a function
  that is, or defines, an act; a module-level or class-level name, or an attribute of ``self``/``cls``, bound to a
  value that carries an act.
* **Carrying**, by flow, never by name (Claude review of bbbb8729d75, SHOULD-1): a parameter is act-carrying when an
  add-on call passes it an act, or a carrying name, in its position or keyword (``**`` a dict literal or a name bound
  to one included); a function handed to a call is taken to be called with the arguments after it (``key_answer(...,
  _dispatch, state, owner, result, dispatch)``, ``partial(f, ...)``). A nested function sees its enclosing one's.
  Inside a function, a name bound to (or a container given) a carrying value carries too, and so does a loop over it.
"""

import ast
import functools
import re
from pathlib import Path

ADDON = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"
HINT_CALLS = {"key_answer", "key_refused", "focus_lost", "answer_at"}
EXITS = (ast.Return, ast.Raise, ast.Continue, ast.Break)
BUTTONS = frozenset({"LEFTMOUSE", "MIDDLEMOUSE", "RIGHTMOUSE", "BUTTON4MOUSE", "BUTTON5MOUSE", "BUTTON6MOUSE",
                     "BUTTON7MOUSE", "ESC"})   # Pointer buttons and Escape; never a wheel or a key.
DYNAMIC = {"methodcaller", "eval", "exec", "__import__", "attrgetter"}   # A name built at run time: fail closed.
ROUTE = "grant_hints"   # The route: calls the act it is handed only where C holds the focus. Never an act itself.
WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
STORING = {"append", "add", "extend", "insert", "setdefault", "update", "appendleft"}


class Module:
    """One add-on module's tree, with the names its imports bind: a module alias, or a function of another module."""

    def __init__(self, name, source):
        self.name, self.source, self.tree = name, source, ast.parse(source)
        self.short = name.split(".")[-1]
        self.aliases, self.imported, self.sets = {}, {}, {}
        for node in ast.walk(self.tree):
            if isinstance(node, ast.ImportFrom) and (node.level or (node.module or "").startswith("angelo_agent")):
                module = (node.module or "").split(".")[-1]
                for alias in node.names:
                    if not node.module or node.module == "angelo_agent":
                        self.aliases[alias.asname or alias.name] = alias.name.split(".")[-1]
                    else:
                        self.imported[alias.asname or alias.name] = (module, alias.name)
        for node in self.tree.body:   # Module constants that are sets of key names (BUTTONS = frozenset({...})).
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                literal = node.value.args[0] if isinstance(node.value, ast.Call) and node.value.args else node.value
                if isinstance(literal, (ast.Set, ast.Tuple, ast.List)) and all(
                        isinstance(e, ast.Constant) and isinstance(e.value, str) for e in literal.elts):
                    self.sets[node.targets[0].id] = {e.value for e in literal.elts}
        self.scopes = scopes(self.tree)

    def resolve(self, node):
        """``(module, name)`` a Name, Attribute or ``getattr(x, "name")`` refers to; ``("?", name)`` for an attribute
        of a receiver this test cannot name; None for anything else (a module alias, a literal)."""
        if isinstance(node, ast.Call) and name_of(node.func) == "getattr" and len(node.args) >= 2 \
                and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str):
            return self.resolve(ast.Attribute(value=node.args[0], attr=node.args[1].value, ctx=ast.Load()))
        if isinstance(node, ast.Name):
            if node.id in self.imported:
                return self.imported[node.id]
            return None if node.id in self.aliases else (self.short, node.id)
        if isinstance(node, ast.Attribute):
            if isinstance(node.value, ast.Name) and node.value.id in self.aliases:
                return self.aliases[node.value.id], node.attr
            if isinstance(node.value, ast.Name) and node.value.id in ("self", "cls"):
                return self.short, node.attr
            return "?", node.attr
        return None

    def is_alias(self, node):
        """Whether ``node`` names one of the add-on's modules (an import alias)."""
        return isinstance(node, ast.Name) and node.id in self.aliases


def name_of(func):
    return func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else None


def inert(node, parent):
    """Whether ``node``'s place hands nothing on: a test, a comparison, an operation, a format, a loop's iterable (its
    items are followed by ``Flow.carried``), a subscript's index."""
    if isinstance(parent, (ast.Compare, ast.BoolOp, ast.UnaryOp, ast.BinOp, ast.FormattedValue, ast.Assert)):
        return True
    if isinstance(parent, (ast.If, ast.While, ast.IfExp)) and parent.test is node:
        return True
    if isinstance(parent, (ast.For, ast.comprehension)) and parent.iter is node:
        return True
    return isinstance(parent, ast.Subscript) and parent.slice is node


def label(node):
    return ast.unparse(node.func if isinstance(node, ast.Call) else node)


def _pseudo(name, body):
    arguments = ast.arguments(posonlyargs=[], args=[], vararg=None, kwonlyargs=[], kw_defaults=[], kwarg=None,
                              defaults=[])
    return ast.FunctionDef(name=name, args=arguments, body=body, decorator_list=[], returns=None, type_comment=None,
                           type_params=[])


FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def scopes(tree):
    """Every function, every module-level ``name = lambda ...`` (a function named ``name``), and the module's and each
    class's own statements as ``<module>`` and ``<class Name>``: in one pass, each node goes to the innermost scope it
    runs in (``own_nodes``), and each function learns its nested ones (``_inner``) and its enclosing one
    (``_outer``)."""
    found, module_scope = [], _pseudo("<module>", [])
    module_scope._own, module_scope._inner, module_scope._outer = [], [], None
    found.append(module_scope)

    def open_scope(node, outer):
        node._own, node._inner, node._outer = [], [], outer
        found.append(node)
        if outer is not None:
            outer._inner.append(node)
        return node

    def visit(node, scope, outer):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, FUNCTIONS):
                for part in child.decorator_list + child.args.defaults + [d for d in child.args.kw_defaults if d]:
                    _add_node(part, scope, outer)
                inner = open_scope(child, outer)
                for statement in child.body:
                    _add_node(statement, inner, inner)
            elif isinstance(child, ast.ClassDef):
                for part in child.decorator_list + child.bases + [k.value for k in child.keywords]:
                    _add_node(part, scope, outer)
                body = open_scope(_pseudo("<class %s>" % child.name, [
                    s for s in child.body if not isinstance(s, (FUNCTIONS, ast.ClassDef))]), outer)
                body.lineno, body.col_offset = child.lineno, child.col_offset
                for statement in child.body:
                    _add_node(statement, body, outer)
            else:
                _add_node(child, scope, outer)

    def _add_node(node, scope, outer):
        if isinstance(node, (FUNCTIONS, ast.ClassDef)):
            holder = ast.Module(body=[node], type_ignores=[])
            visit(holder, scope, outer)
            return
        if hasattr(node, "lineno"):
            scope._own.append(node)
        visit(node, scope, outer)

    for statement in getattr(tree, "body", []):
        if isinstance(statement, ast.Assign) and isinstance(statement.value, ast.Lambda) \
                and any(isinstance(t, ast.Name) for t in statement.targets):
            lam = statement.value
            lam.name = next(t.id for t in statement.targets if isinstance(t, ast.Name))
            open_scope(lam, None)
            lam._own.append(lam)
            _add_node(lam.body, lam, None)
            for target in statement.targets:
                _add_node(target, module_scope, None)
            continue
        _add_node(statement, module_scope, None)
    module_scope.body = [s for s in getattr(tree, "body", []) if not isinstance(s, (FUNCTIONS, ast.ClassDef))]
    for scope in found:
        scope._own.sort(key=lambda n: (n.lineno, n.col_offset))
    return found


def own_nodes(function):
    """The nodes of ``function``'s own body (lambdas included), not of functions or classes defined inside it."""
    cached = getattr(function, "_own", None)
    if cached is None:   # A scope ``scopes`` did not lay out: walk it.
        nested = {id(n) for inner in ast.walk(function) if inner is not function
                  and isinstance(inner, (FUNCTIONS, ast.ClassDef)) for n in ast.walk(inner)}
        cached = function._own = sorted((n for n in ast.walk(function) if id(n) not in nested and hasattr(n, "lineno")),
                                        key=lambda n: (n.lineno, n.col_offset))
    return cached


def params(function):
    args = getattr(function, "args", None)
    if args is None:
        return []
    return [a.arg for a in args.posonlyargs + args.args]


def all_params(function):
    args = getattr(function, "args", None)
    if args is None:
        return set()
    named = args.posonlyargs + args.args + args.kwonlyargs + [a for a in (args.vararg, args.kwarg) if a]
    return {a.arg for a in named}


def parents_of(nodes):
    return {id(child): parent for parent in nodes for child in ast.iter_child_nodes(parent)}


@functools.lru_cache(maxsize=1)
def sources():
    """``{module name: (source, the words in it)}`` of every add-on module, read once per process. A module is parsed
    only when it is needed (``module``): parsing all ~2000 took 10 s (Claude review of bbbb8729d75, NIT-4)."""
    out = {}
    for path in sorted(ADDON.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        out[".".join(path.relative_to(ADDON).with_suffix("").parts)] = (text, frozenset(WORD.findall(text)))
    return out


@functools.lru_cache(maxsize=None)
def module(name):
    """The add-on module ``name``, parsed once per process."""
    return Module(name, sources()[name][0])


def mentioning(*any_of, every=()):
    """The add-on modules whose text has one of the words ``any_of`` and every word of ``every``."""
    return [name for name, (_text, words) in sources().items()
            if any(w in words for w in any_of) and all(w in words for w in every)]


def local_names(function):
    """Names ``function`` binds itself (parameters and stores): they shadow the module's functions of those names. A
    module's or class's own statements bind the module's names: none shadow."""
    cached = getattr(function, "_local", None)
    if cached is None:
        cached = function._local = set() if function.name.startswith("<") else all_params(function) | {
            n.id for n in own_nodes(function) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    return cached


def is_hint_call(mod, node, names=HINT_CALLS):
    """A ``grant_hints.<name>`` call, the module's import alias of grant_hints or a function imported from it
    included; a module's own helper that shares a name is not the route."""
    if not isinstance(node, ast.Call):
        return False
    target = mod.resolve(node.func)
    return target is not None and target[0] == "grant_hints" and target[1] in names


def hint_calls(mod):
    return [node for node in ast.walk(mod.tree) if is_hint_call(mod, node)]
