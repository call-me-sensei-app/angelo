# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The scan behind test_native_app_handlers: every place the add-on can write a Blender app-handler list.

A small shape inference over each module tells what a value is: a handler **list** (``<...>handlers.<list>``,
``getattr(<handlers>, ...)`` with ``<handlers>`` Blender's handlers module, ``getattr`` or any name bound to it), a
**collection** of lists (a tuple or list literal of them, ``tuple(<list> for ...)``), or a collection of **pairs**
whose elements hold a list at known positions (``((bpy.app.handlers.load_post, _load_post), ...)``). Names,
attributes, loop targets (unpacked by position), parameters named ``...handlers`` (a list passed in), and calls of
functions that return any of these (resolved through the module's own imports, aliases included) carry the shape on.

A **site** is one of:
* ``direct``: ``append/insert/extend`` on a value known to be a list;
* ``paired``: a pair literal of a list and a callback (``(handlers.load_post, _load_post)``): the callback is what
  whoever walks the pairs registers, so it is checked where it is written;
* ``stored``: an indexed store into a list (``entries[index] = defer(item)``);
* ``helper``: a call of a registration helper (a function that writes its own parameter to a list, as
  ``scene_changes.watch(function)``), anywhere in the add-on, resolved through each caller's imports;
* ``computed``: any other reference to a list reached by name (in a collection, passed to a function, returned,
  walked), except a membership test or a ``remove``: what it registers is decided where it goes.

For every site but ``computed``, ``registered`` resolves what it adds: True when persistent, False when not, None when
the scan can't tell (a loop variable, an attribute of an instance, an iterable built elsewhere). An ``extend`` of a
literal checks each element.
"""

import ast
import re
from pathlib import Path

# The idempotent registration helper (angelo_agent/app_hooks.py): ``add_handler(list, callback)`` writes its callback
# parameter, so each call is a ``helper`` site checked like a direct write; ``remove_handler`` only removes.
REGISTRARS = ("app_hooks.add_handler", "app_hooks.remove_handler")

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
SKIPPED = ("unreal_plugin",)   # Python for Unreal, not Blender.
WRITES = ("append", "insert", "extend")
SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
LIST, COLLECTION = "list", "collection"   # Shapes; a pair collection is the frozenset of positions holding a list.


def blender_lists(root=ROOT):
    """Blender's app-handler lists, read from its own source (``app_cb_info_fields``, bpy_app_handlers.cc)."""
    source = (root / "source/blender/python/intern/bpy_app_handlers.cc").read_text(encoding="utf-8")
    fields = source.split("app_cb_info_fields[] = {", 1)[1].split("{nullptr}", 1)[0]
    return frozenset(name for name in re.findall(r'^\s*\{"(\w+)"', fields, re.MULTILINE) if name != "persistent")


LISTS = blender_lists()


def _last(node):
    """The identifier a name or attribute chain ends in ('' for anything else)."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _is_persistent_call(node):
    return isinstance(node, ast.Call) and _last(node.func) == "persistent"


class Module:
    def __init__(self, path, source=None, name=None, root=None):
        self.path, self.root = path, root or ADDON
        self.name = name or path.relative_to(self.root).with_suffix("").as_posix().replace("/", ".")
        self.tree = ast.parse(path.read_text(encoding="utf-8") if source is None else source)
        self.parents = {child: node for node in ast.walk(self.tree) for child in ast.iter_child_nodes(node)}
        self.persistent, self.imports, self.getattrs = set(), {}, {"getattr"}
        self.functions = {node.name: node for node in self.tree.body
                          if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
        self.modules = None   # The Modules this module is read in (returns of other modules' functions).
        self.parameter_shapes = {}   # (function node, parameter) -> shape callers pass (Modules.sites).
        self.parameter_modules = {}   # (function node, parameter) -> the module callers pass (sys.modules[__name__]).
        self._sites = None
        package = self.name.rsplit(".", 1)[0] if "." in self.name else ""
        self.marked = set()   # The function definitions marked persistent, each by its own scope's name for it.
        self.mark_line = {}   # definition -> the line of its first mark (0: decorated): a return before it hands
                              # the function out unmarked.
        for node in ast.walk(self.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                    _last(d) == "persistent" for d in node.decorator_list):
                self._mark(node, 0)
            elif _is_persistent_call(node) and self._unconditional(node):   # persistent(fn) marks fn itself.
                for arg in node.args:
                    if isinstance(arg, ast.Name) and self.lookup_def(arg) is not None \
                            and self.scope_of(self.lookup_def(arg)) is self.scope_of(node):
                        self._mark(self.lookup_def(arg), node.lineno)
            elif isinstance(node, ast.Assign):
                self._assigned(node)
            elif isinstance(node, ast.ImportFrom) and node.level >= 1 and self.function_node(node) is None:
                base = package.split(".")[:len(package.split(".")) - (node.level - 1)] if package else []
                prefix = ".".join(base + ([node.module] if node.module else []))
                for alias in node.names:
                    local = alias.asname or alias.name
                    if node.module:   # from .x import y [as z]: y in module x
                        self.imports[local] = (prefix, alias.name)
                    else:             # from . import x [as z]: module x
                        self.imports[local] = (".".join(base + [alias.name]), None)
        # By name, for other modules' imports and module-level variables: the module's own marked functions, and names
        # assigned persistent(...) at module level.
        self.persistent.update(node.name for node in self.marked if self.scope_of(node) is None)
        self._bindings = self._collect_bindings()
        self._shapes = None

    def _mark(self, definition, line):
        self.marked.add(definition)
        self.mark_line[definition] = min(line, self.mark_line.get(definition, line))

    def _unconditional(self, node):
        """Whether ``node`` is (in) a statement run every time its scope runs: a direct statement of the function or
        module body, never inside an ``if``, a loop, a ``try`` or a ``with``."""
        statement = node
        while statement in self.parents and not isinstance(statement, ast.stmt):
            statement = self.parents[statement]
        holder = self.parents.get(statement)
        return holder is self.tree or (isinstance(holder, (ast.FunctionDef, ast.AsyncFunctionDef))
                                       and statement in holder.body)

    def _statement(self, node):
        while node in self.parents and not isinstance(node, ast.stmt):
            node = self.parents[node]
        return node

    def runs_before(self, mark, site):
        """Whether the statement of ``mark`` always runs before ``site`` in their function: it is an earlier statement
        of the same block as ``site``'s statement or one enclosing it (a loop's body marks, then appends, each time)."""
        statement = self._statement(mark)
        node = self._statement(site)
        while node in self.parents:
            holder = self.parents[node]
            for field in ("body", "orelse", "finalbody"):
                block = getattr(holder, field, None)
                if isinstance(block, list) and node in block and statement in block:
                    return block.index(statement) < block.index(node)
            if isinstance(holder, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)):
                return False
            node = holder
        return False

    def marked_before(self, site, name):
        """Whether the function ``site`` is in marks the function ``name`` reaches with an unconditional statement
        before ``site`` (sky_preview.register: ``persistent(reloaded)``, then the appends)."""
        scope = self.function_node(site)
        if scope is None:
            return False
        target = self.lookup_def(name)
        line = getattr(site, "lineno", 0)
        for node in ast.walk(scope):
            if getattr(node, "lineno", line) >= line or self.function_node(node) is not scope \
                    or not self.runs_before(node, site):
                continue
            names = []
            if _is_persistent_call(node):
                names = [arg for arg in node.args if isinstance(arg, ast.Name)]
            elif isinstance(node, ast.Assign):
                names = [t.value for t in node.targets if isinstance(t, ast.Attribute)
                         and t.attr == "_bpy_persistent" and isinstance(t.value, ast.Name)]
            if any(n.id == name.id and self.lookup_def(n) is target for n in names):
                return True
        return False

    def import_of(self, node, name, functions_only=False):
        """(module, name or None) that ``name`` is imported as where ``node`` reads it: an import made in its own or an
        enclosing function first, else (unless ``functions_only``) the module's."""
        scope = self.function_node(node)
        while scope is not None:
            found = self._imported_in_scope(scope, name)
            if found is not None:
                return found
            scope = self.function_node(scope)
        return None if functions_only else self.imports.get(name)

    def scope_of(self, node):
        """The function, lambda or comprehension ``node`` is in (None: the module): Python's own scopes."""
        while node in self.parents:
            node = self.parents[node]
            if isinstance(node, SCOPES):
                return node
        return None

    def _defs_in(self, scope, name):
        """The function definitions named ``name`` made directly in ``scope`` (None: the module), not inside a nested
        function or class."""
        found, stack = [], list(ast.iter_child_nodes(scope if scope is not None else self.tree))
        while stack:
            node = stack.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name == name:
                    found.append(node)
                continue
            if isinstance(node, (ast.ClassDef, ast.Lambda)):
                continue
            stack.extend(ast.iter_child_nodes(node))
        return found

    def lookup_def(self, name):
        """The function definition a name refers to where it is read: the innermost enclosing scope that defines a
        function of that name (None when none does)."""
        scope = self.scope_of(name)
        while True:
            found = self._defs_in(scope, name.id)
            if found:
                return found[0]
            if scope is None:
                return None
            scope = self.scope_of(scope)

    def _assigned(self, node):
        for target in node.targets:
            if isinstance(target, ast.Attribute) and target.attr == "_bpy_persistent" \
                    and isinstance(target.value, ast.Name) and isinstance(node.value, ast.Constant):
                found = self.lookup_def(target.value)
                if found is not None and self._unconditional(node) and self.scope_of(found) is self.scope_of(node):
                    self._mark(found, node.lineno)   # Made where the function is, every time; a mark elsewhere is
                    # credited only before the registration in the registering function (marked_before).
            elif isinstance(target, ast.Name) and _is_persistent_call(node.value) and self.scope_of(node) is None:
                self.persistent.add(target.id)
            pairs = [(target, node.value)]
            if isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple) \
                    and len(target.elts) == len(node.value.elts):
                pairs = list(zip(target.elts, node.value.elts))
            for name, value in pairs:   # _getattr = getattr, also unpacked: (a, _getattr) = (x, getattr)
                if isinstance(name, ast.Name) and isinstance(value, ast.Name) and value.id in self.getattrs:
                    self.getattrs.add(name.id)

    def _collect_bindings(self):
        """[(target, value, how)]: assignments ("="), loop and comprehension targets ("in") and the elements an
        ``append``/``insert`` adds to a collection ("+", ``pairs.append((handlers.load_pre, _before_load))``)."""
        found = []
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Assign):
                found += [(target, node.value, "=") for target in node.targets]
            elif isinstance(node, (ast.For, ast.comprehension)):
                found.append((node.target, node.iter, "in"))
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                    and node.func.attr in ("append", "insert") and node.args \
                    and isinstance(node.func.value, (ast.Name, ast.Attribute)):
                found.append((node.func.value, node.args[-1], "+"))
        return found

    def function_of(self, node):
        found = self.function_node(node)
        return found.name if found is not None else "<module>"

    def function_node(self, node):
        while node in self.parents:
            node = self.parents[node]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return node
        return None

    def _getattr_call(self, node):
        return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in self.getattrs \
            and len(node.args) >= 2

    def is_root(self, node):
        """Blender's handlers module: ``<...>.app.handlers``, ``getattr(<...>, "handlers")``, or a name or attribute
        bound to one of those."""
        if isinstance(node, ast.Attribute) and node.attr == "handlers" and _last(node.value) == "app":
            return True
        if self._getattr_call(node) and isinstance(node.args[1], ast.Constant) and node.args[1].value == "handlers":
            return True
        if isinstance(node, (ast.Name, ast.Attribute)):
            shape = self.shape(node)
            return shape == "root" or (shape is None and _last(node) == "handlers")   # Its usual name, imported too.
        return False

    def is_list(self, node):
        """One of Blender's handler lists, reached by name from the handlers module."""
        if isinstance(node, ast.Attribute) and node.attr in LISTS and self.is_root(node.value):
            return True
        if self._getattr_call(node) and self.is_root(node.args[0]):
            name = node.args[1]
            return not isinstance(name, ast.Constant) or name.value in LISTS
        return False

    # Shapes -------------------------------------------------------------------------------------------------------

    def _key(self, node):
        """A name's key in its own scope (a function, a comprehension, or the module), an attribute's across the module
        (``self._handlers``)."""
        if isinstance(node, ast.Name):
            return (self.scope_of(node), node.id)
        return ("attribute", _last(node))

    def shapes(self):
        """{key: shape}: LIST, COLLECTION, a frozenset of list positions (pairs), or "root" (the module); keys from
        ``_key``."""
        if self._shapes is not None:
            return self._shapes
        self._shapes = shapes = dict(self.parameter_shapes)   # What callers pass (Modules.sites).
        for node in ast.walk(self.tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs):
                    if arg.arg.lower().endswith("handlers"):
                        shapes[(node, arg.arg)] = LIST   # A list passed in (change_feed.collecting's handlers).
        while True:
            before = dict(shapes)
            for target, value, how in self._bindings:
                shape = self.value_shape(value)
                if how == "in":
                    shape = self._element(shape)
                elif how == "+":   # An element added: the collection holds lists, or pairs holding them.
                    if self._key(target) in shapes:
                        continue   # Already known (a list itself takes appends of callbacks).
                    shape = self._literal_shape([value])
                    target_value = None
                    self._bind(target, shape, target_value)
                    continue
                self._bind(target, shape, value)
            if shapes == before:
                return shapes

    def _bind(self, target, shape, value):
        if shape is None:
            return
        if isinstance(target, ast.Tuple):
            if isinstance(shape, frozenset):   # A pair unpacked: only its list positions hold lists.
                for index, element in enumerate(target.elts):
                    if index in shape and isinstance(element, (ast.Name, ast.Attribute)):
                        self._shapes[self._key(element)] = LIST
            elif isinstance(value, ast.Tuple) and len(value.elts) == len(target.elts):
                for element, item in zip(target.elts, value.elts):
                    self._bind(element, self.value_shape(item), item)
            return
        if isinstance(target, (ast.Name, ast.Attribute)):
            self._shapes[self._key(target)] = shape

    @staticmethod
    def _element(shape):
        """The shape of one element of a collection."""
        if shape == COLLECTION:
            return LIST
        if isinstance(shape, frozenset):
            return shape
        return None

    def shape(self, node):
        if not isinstance(node, (ast.Name, ast.Attribute)):
            return None
        shapes, key = self.shapes(), self._key(node)
        if key in shapes or not isinstance(node, ast.Name):
            return shapes.get(key)
        scope = key[0]
        while scope is not None:   # Read in an inner scope: the enclosing ones', out to the module's...
            if self._binds(scope, node.id):
                return None   # ...unless this scope binds the name itself (its shape unknown).
            scope = self.scope_of(scope)
            if (scope, node.id) in shapes:
                return shapes[(scope, node.id)]
        return None

    def _binds(self, scope, name):
        return any(isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Store)
                   and self.scope_of(node) is scope for node in ast.walk(scope))

    def value_shape(self, value):
        """The shape of an expression (None: none of ours)."""
        if self.is_list(value):
            return LIST
        if isinstance(value, ast.Attribute) and value.attr == "handlers" and _last(value.value) == "app":
            return "root"
        if self._getattr_call(value) and isinstance(value.args[1], ast.Constant) and value.args[1].value == "handlers":
            return "root"
        if isinstance(value, (ast.Name, ast.Attribute)):
            return self.shape(value)
        if isinstance(value, ast.IfExp):
            return self.value_shape(value.body) or self.value_shape(value.orelse)
        if isinstance(value, ast.Subscript):
            return self._element(self.value_shape(value.value))
        if isinstance(value, (ast.Tuple, ast.List)):
            return self._literal_shape(value.elts)
        if isinstance(value, (ast.ListComp, ast.GeneratorExp, ast.SetComp)):   # noted = [(handlers, fn) for ...]
            return self._literal_shape([value.elt])
        if isinstance(value, ast.Call):
            if isinstance(value.func, ast.Name) and value.func.id == "zip":   # Pairs: lists where an argument's are.
                positions = frozenset(index for index, argument in enumerate(value.args)
                                      if self._element(self.value_shape(argument)) == LIST)
                return positions or None
            if _last(value.func) in ("tuple", "list") and value.args:
                argument = value.args[0]
                if isinstance(argument, (ast.GeneratorExp, ast.ListComp)):
                    return self._literal_shape([argument.elt])
                return self.value_shape(argument)
            return self.returned_shape(value)
        return None

    def _literal_shape(self, elements):
        shapes = [self.value_shape(element) for element in elements]
        if any(shape == LIST for shape in shapes):
            return COLLECTION
        pairs = [element for element in elements if isinstance(element, ast.Tuple)]
        positions = frozenset(index for pair in pairs for index, item in enumerate(pair.elts)
                              if self.value_shape(item) == LIST)
        if positions:
            return positions
        for shape in shapes:
            if shape in (COLLECTION,) or isinstance(shape, frozenset):
                return shape   # A collection of collections walked once: kept as the inner shape.
        return None

    def returned_shape(self, call):
        """The shape a called function returns, resolved through this module's imports (its own functions, an
        imported function, a function of an imported module), or by name when called on something else."""
        func, modules = call.func, self.modules
        owner, name = None, _last(func)
        if isinstance(func, ast.Name):
            local = self.import_of(call, func.id, functions_only=True)
            if local is not None and local[1] is not None and modules is not None:
                owner, name = modules.get_module(local[0]), local[1]
            elif func.id in self.functions:
                owner = self
            elif (self.import_of(call, func.id) or (None, None))[1] is not None and modules is not None:
                target, name = self.import_of(call, func.id)
                owner = modules.get_module(target)
        elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and modules is not None:
            source = self.import_of(call, func.value.id)
            if source and source[1] is None:
                owner = modules.get_module(source[0])
            elif func.value.id == "self":
                owner = self
            else:   # A parameter that is a module (update_restart_handoff's restart): by the name, if unique.
                function = self.function_node(call)
                parameters = {arg.arg for arg in (*function.args.posonlyargs, *function.args.args)} if function else ()
                return modules.returned_by_name(name) if func.value.id in parameters else None
        if owner is None or name not in owner.functions:
            return None
        return owner.function_shape(name)

    def function_shape(self, name):
        """The shape this module's function ``name`` returns (None: none of ours). Guarded across the whole scan:
        functions that return each other's calls recurse no further than once each."""
        node = self.functions.get(name)
        progress = self.modules.in_progress if self.modules is not None else set()
        if node is None or (self.name, name) in progress:
            return None
        progress.add((self.name, name))
        try:
            for ret in ast.walk(node):
                if isinstance(ret, ast.Return) and ret.value is not None:
                    shape = self.value_shape(ret.value)
                    if shape is not None:
                        return shape
            return None
        finally:
            progress.discard((self.name, name))

    # Sites --------------------------------------------------------------------------------------------------------

    def _holds_list(self, node):
        return self.is_list(node) or self.value_shape(node) == LIST

    def _names_list(self, node):
        """A list in a pair: a value that is one, or one named by Blender's name for it (``("load_post", fn)``, a table
        walked with ``getattr(bpy.app.handlers, name)``)."""
        return self._holds_list(node) or (isinstance(node, ast.Constant) and node.value in LISTS)

    def _items(self, node):
        """Whether a value is a collection of items (a display, a comprehension, or a name bound to one in its scope):
        never a pair's callback (restore_load_handlers keeps (a list, the callbacks taken out of it))."""
        if isinstance(node, (ast.List, ast.Tuple, ast.Set, ast.ListComp, ast.GeneratorExp, ast.SetComp)):
            return True
        if isinstance(node, ast.Name):
            scope = self.function_node(node) or self.tree
            return any(isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == node.id for t in n.targets)
                       and isinstance(n.value, (ast.List, ast.Tuple, ast.Set, ast.ListComp, ast.GeneratorExp))
                       for n in ast.walk(scope))
        return False

    def pair_callback(self, node):
        """The callback of a pair literal of one list and one callback, or None when it is no such pair."""
        if not (isinstance(node, ast.Tuple) and len(node.elts) == 2):
            return None
        lists = [self._names_list(item) for item in node.elts]
        if lists.count(True) != 1:
            return None
        callback = node.elts[lists.index(False)]
        if self._items(callback) or isinstance(callback, ast.Constant) or self._only_removed(node):
            return None
        return callback

    def _only_removed(self, pair):
        """Whether every loop that walks a pair's literal collection (inline, or through a name bound to it in the same
        scope) only takes its values out: no write (an append, insert, extend or indexed store) uses one of the loop's
        own names (a teardown: ``for name, fn in (("load_post", f), ...): ... remove(fn)``). A collection whose walker
        is out of sight is a registration."""
        outer = pair
        while isinstance(self.parents.get(outer), (ast.Tuple, ast.List)):
            outer = self.parents[outer]
        holder = self.parents.get(outer)
        if isinstance(holder, ast.For) and holder.iter is outer:
            loops = [holder]
        elif isinstance(holder, ast.Assign) and len(holder.targets) == 1 and isinstance(holder.targets[0], ast.Name):
            name, scope = holder.targets[0].id, self.scope_of(holder)
            loops = [node for node in ast.walk(scope if scope is not None else self.tree) if isinstance(node, ast.For)
                     and isinstance(node.iter, ast.Name) and node.iter.id == name and self.scope_of(node) is scope]
        else:
            return False
        if not loops:
            return False
        def mentions(expression, names):
            return any(isinstance(n, ast.Name) and n.id in names for n in ast.walk(expression))

        for loop in loops:
            names = {node.id for node in ast.walk(loop.target) if isinstance(node, ast.Name)}
            for node in ast.walk(loop):   # Aliases of the loop's own values (h = handlers; h, f = handlers, fn).
                if not isinstance(node, ast.Assign):
                    continue
                for target in node.targets:
                    pairs = list(zip(target.elts, node.value.elts)) if isinstance(target, ast.Tuple) and isinstance(
                        node.value, ast.Tuple) and len(target.elts) == len(node.value.elts) else [(target, node.value)]
                    for name, value in pairs:
                        if mentions(value, names):
                            names |= {n.id for n in ast.walk(name) if isinstance(n, ast.Name)}
            for statement in loop.body:
                for node in ast.walk(statement):
                    receiver = value = None
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                            and node.func.attr in WRITES and node.args:
                        receiver, value = node.func.value, node.args[-1]
                    elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Subscript):
                        receiver, value = node.targets[0].value, node.value
                    # A registration: a list (by its shape, or reached with the loop's names) given the loop's
                    # callback. A removal log (removed.append(fn)) writes to no handler list.
                    if receiver is not None and mentions(value, names) and (
                            self._holds_list(receiver) or self.is_root(receiver) or mentions(receiver, names)):
                        return False
        return True

    def sites(self):
        """[(kind, node, line)]: see the module docstring. ``node`` is the call, pair or assignment of a site."""
        if self._sites is None:
            self._sites = self._find_sites()
        return self._sites

    def callee(self, call):
        """(module, function node) a call reaches among the add-on's module-level functions, or None."""
        func, modules = call.func, self.modules
        if isinstance(func, ast.Name):
            # An import in the calling function or one enclosing it comes before a module-level function of that name
            # (``from .change_feed import collecting`` inside script_after.collecting), as Python reads it.
            local = self.import_of(call, func.id, functions_only=True)
            if local is not None and local[1] is not None and modules is not None:
                owner = modules.get_module(local[0])
                if owner is not None and local[1] in owner.functions:
                    return owner, owner.functions[local[1]]
            if func.id in self.functions:
                return self, self.functions[func.id]
            source = self.import_of(call, func.id)
            if source and source[1] is not None and modules is not None:
                owner = modules.get_module(source[0])
                if owner is not None and source[1] in owner.functions:
                    return owner, owner.functions[source[1]]
        elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and modules is not None:
            source = self.import_of(call, func.value.id)
            if source and source[1] is None:
                owner = modules.get_module(source[0])
                if owner is not None and func.attr in owner.functions:
                    return owner, owner.functions[func.attr]
        return None

    def _imported_in(self, node, name):
        """(module, name) when the function ``node`` is in imports ``name`` itself (a relative ``from`` import)."""
        scope = self.function_node(node)
        return self._imported_in_scope(scope, name) if scope is not None else None

    def _imported_in_scope(self, scope, name):
        package = self.name.rsplit(".", 1)[0] if "." in self.name else ""
        for statement in ast.walk(scope):
            if not isinstance(statement, ast.ImportFrom) or self.function_node(statement) is not scope \
                    or statement.level < 1:
                continue   # A nested function's own import, or not one of the add-on's.
            base = package.split(".")[:len(package.split(".")) - (statement.level - 1)] if package else []
            for alias in statement.names:
                if (alias.asname or alias.name) == name:
                    if statement.module:
                        return ".".join(base + [statement.module]), alias.name
                    return ".".join(base + [alias.name]), None
        return None

    def reset(self):
        self._shapes = self._sites = None

    def _find_sites(self):
        found = []
        for node in ast.walk(self.tree):
            parent = self.parents.get(node)
            if isinstance(node, ast.Tuple) and not isinstance(parent, ast.Compare) \
                    and not (isinstance(parent, (ast.For, ast.comprehension)) and parent.target is node) \
                    and self.pair_callback(node) is not None:
                found.append(("paired", node, node.lineno))
                continue
            if self.is_list(node):
                if isinstance(parent, ast.Compare) or (isinstance(parent, ast.Attribute) and parent.attr == "remove"):
                    continue
                call = self.parents.get(parent)
                if isinstance(parent, ast.Attribute) and parent.attr in WRITES and isinstance(call, ast.Call) \
                        and call.func is parent and call.args:
                    continue   # The call below is its site.
                if self.pair_callback(parent) is not None:
                    continue   # Its pair is the site.
                if isinstance(parent, ast.Call) and parent.args and parent.args[0] is node \
                        and ast.unparse(parent.func).endswith(REGISTRARS):
                    continue   # app_hooks: the list it is handed is the helper call's (a ``helper`` site), or a removal.
                if not self.is_list(parent):   # getattr(<list-ish>, ...) nests: the outer one is the reference.
                    found.append(("computed", node, node.lineno))
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in WRITES \
                    and node.args and (self._holds_list(node.func.value) or (
                        node.func.attr in ("append", "insert") and self.is_root(node.func.value))):
                # Blender's handlers module has no append: a receiver that reads as it (named ``handlers``, its
                # source out of sight: ``for handlers in kept():``) holds a list.
                found.append(("direct", node, node.lineno))
            elif isinstance(node, ast.Assign) and any(
                    isinstance(target, ast.Subscript) and self._holds_list(target.value) for target in node.targets):
                found.append(("stored", node, node.lineno))
        return sorted(found, key=lambda site: (site[2], site[0]))


class Modules(dict):
    """The add-on's modules by dotted name, each parsed when first asked for. ``root``: the add-on folder (a test's
    own package for the self-check)."""

    def __init__(self, root=ADDON):
        super().__init__()
        self.root, self.in_progress, self._texts, self._referring = root, set(), {}, None
        self.paths = {path.relative_to(root).with_suffix("").as_posix().replace("/", "."): path
                      for path in sorted(root.rglob("*.py"))
                      if not any(part in SKIPPED for part in path.relative_to(root).parts)}

    def __contains__(self, name):
        return name in self.paths

    def __missing__(self, name):
        module = self[name] = Module(self.paths[name], source=self.text(name), root=self.root)
        module.modules = self
        return module

    def get_module(self, name):
        return self[name] if name in self.paths else None

    def returned_by_name(self, name):
        """The shape returned by the one module-level function of that name among the modules read so far that
        mention handler lists (None when none, or when two differ)."""
        shapes = {module.function_shape(name) for module in list(self.values()) if name in module.functions}
        shapes.discard(None)
        return shapes.pop() if len(shapes) == 1 else None

    def text(self, name):
        if name not in self._texts:
            self._texts[name] = self.paths[name].read_text(encoding="utf-8")
        return self._texts[name]

    def referring(self):
        """The modules that mention ``handlers``, then those that call one of their list-returning functions or
        registration helpers by name (another module walking ``scene_changes._lists()`` needs no word of it), with
        the shapes callers pass to their functions' parameters (``resume(saved)``: what ``suspend`` returned)."""
        if self._referring is not None:
            return self._referring
        # A caller holds a handler list only if it says handlers; one passing itself (sys.modules[__name__]) need not.
        found = {name: self[name] for name in sorted(self.paths)
                 if "handlers" in self.text(name).lower() or "sys.modules[__name__]" in self.text(name)}
        while True:
            given = {module.name: module for module in self._propagate(found.values()) if module.name not in found}
            found.update(given)   # A module a caller passes a list to is scanned too, and what it forwards.
            names = {function for module in found.values() for function in module.functions
                     if module.function_shape(function) is not None}
            names |= {function for (_owner, function) in self.helpers(found.values())}
            pattern = re.compile(r"\b(%s)\b" % "|".join(sorted(map(re.escape, names)))) if names else None
            more = {name: self[name] for name in sorted(self.paths)
                    if name not in found and pattern is not None and pattern.search(self.text(name))}
            if not more and not given:
                self._referring = [found[name] for name in sorted(found)]
                return self._referring
            found.update(more)

    def _propagate(self, modules):
        """Give each function's parameters the shapes its callers pass, across modules, to a fixpoint; the modules
        that received one."""
        given = set()
        for _round in range(8):
            changed = False
            for module in list(modules):
                for call in ast.walk(module.tree):
                    if not isinstance(call, ast.Call):
                        continue
                    target = module.callee(call)
                    if target is None:
                        continue
                    owner, function = target
                    parameters = [arg.arg for arg in (*function.args.posonlyargs, *function.args.args)]
                    named = [arg.arg for arg in (*function.args.args, *function.args.kwonlyargs)]
                    passed = list(zip(parameters, call.args)) + [(k.arg, k.value) for k in call.keywords
                                                                 if k.arg in named]
                    for parameter, argument in passed:
                        key = (function, parameter)
                        if _this_module(argument) and owner.parameter_modules.get(key) != module.name:
                            owner.parameter_modules[key] = module.name   # The caller passes itself.
                            owner.reset()
                            given.add(owner)
                            changed = True
                        shape = module.value_shape(argument)
                        if shape in (LIST, COLLECTION) or isinstance(shape, frozenset):
                            if owner.parameter_shapes.get(key) != shape:
                                owner.parameter_shapes[key] = shape
                                owner.reset()
                                given.add(owner)
                                changed = True
            if not changed:
                return given
        return given

    def helpers(self, modules):
        """{(module name, function name): (index, parameter name)}: functions whose write registers one of their own
        parameters."""
        helpers = {}
        for module in modules:
            for kind, node, line in module.sites():
                expr = registered_expr(node, kind, module)
                function = module.function_node(node)
                if isinstance(expr, ast.Name) and function is not None:
                    names = [arg.arg for arg in (*function.args.posonlyargs, *function.args.args)]
                    if expr.id in names:
                        helpers[(module.name, function.name)] = (names.index(expr.id), expr.id)
        return helpers

    def sites(self):
        """[(module, kind, node, line)] over the add-on: every referring module's own sites, then a ``helper`` site at
        each call of a registration helper, in any module, resolved through the caller's imports."""
        referring = self.referring()
        found = [(module, kind, node, line) for module in referring for kind, node, line in module.sites()]
        helpers = self.helpers(referring)
        for name in sorted(self.paths):
            text = self.text(name)
            wanted = {key: value for key, value in helpers.items() if re.search(r"\b%s\b" % key[1], text)}
            if not wanted:
                continue
            caller = self[name]
            for node in ast.walk(caller.tree):
                if not isinstance(node, ast.Call):
                    continue
                for (owner, function), (index, parameter) in wanted.items():
                    if _calls(caller, node, owner, function):
                        argument = node.args[index] if len(node.args) > index else next(
                            (k.value for k in node.keywords if k.arg == parameter), None)
                        if argument is not None:
                            found.append((caller, "helper", node, node.lineno))
                            node.registered = argument
        return found


def _this_module(node):
    """``sys.modules[__name__]``: the calling module itself."""
    return isinstance(node, ast.Subscript) and ast.unparse(node.value) == "sys.modules" \
        and isinstance(node.slice, ast.Name) and node.slice.id == "__name__"


def _calls(caller, call, owner, function):
    """Whether ``call`` calls ``owner.function``: through its module imported under any name, the function imported
    under any name, or from inside ``owner`` itself."""
    func = call.func
    if isinstance(func, ast.Attribute) and func.attr == function and isinstance(func.value, ast.Name):
        source = caller.import_of(call, func.value.id)
        return bool(source) and source[1] is None and source[0] == owner
    if isinstance(func, ast.Name):
        source = caller.import_of(call, func.id)
        if source and source[1] is not None:
            return source == (owner, function)
        return caller.name == owner and func.id == function
    return False


def _bound_here(module, name):
    """Whether ``name`` is bound as a variable (assignment, loop or comprehension target, ``with`` or ``except`` name)
    in the function it is read in, not a function of that name the module defines."""
    scope = module.function_node(name)
    if scope is None:
        return False
    for node in ast.walk(scope):
        if isinstance(node, ast.Name) and node.id == name.id and isinstance(node.ctx, ast.Store) \
                and module.function_node(node) is scope:
            return True
    return False


def _marked_here(module, name):
    """Whether the function ``name`` is read in marks what it holds before reading it here: every assignment to it is
    ``persistent(...)``, or an unconditional ``persistent(name)`` statement comes first (never one under a
    condition)."""
    scope = module.function_node(name)
    stores = [node for node in ast.walk(scope) if isinstance(node, ast.Assign) and any(
        isinstance(target, ast.Name) and target.id == name.id for target in node.targets)]
    if stores and all(_is_persistent_call(node.value) for node in stores):
        return True
    return any(_is_persistent_call(node) and module.function_node(node) is scope and module.runs_before(node, name)
               and any(isinstance(arg, ast.Name) and arg.id == name.id for arg in node.args)
               for node in ast.walk(scope))


def _factory_result(module, call):
    """Whether what a factory call returns is persistent (``noting(kind)``: a function of the calling function's, or of
    the module, that returns one of its own nested functions): True / False, or None when it can't tell."""
    if not isinstance(call.func, ast.Name):
        return None
    factory = module.lookup_def(call.func)
    if factory is None:
        return None
    answers = set()
    for ret in ast.walk(factory):
        if isinstance(ret, ast.Return) and ret.value is not None and module.function_node(ret) is factory:
            value = ret.value
            returned = module.lookup_def(value) if isinstance(value, ast.Name) else None
            if _is_persistent_call(value):
                answers.add(True)
            elif returned is not None and module.scope_of(returned) is factory:   # The very closure it returns,
                answers.add(returned in module.marked                               # marked before this return.
                            and module.mark_line.get(returned, ret.lineno) < ret.lineno)
            else:
                return None
    return answers.pop() if len(answers) == 1 else (False if False in answers else None)


def resolves(modules, module, expr):
    """Whether ``expr`` (what a site registers) is persistent: True, False, or None when the scan can't tell."""
    if _is_persistent_call(expr):
        return True
    if isinstance(expr, ast.Call):
        return _factory_result(module, expr)
    if isinstance(expr, ast.Lambda):
        return False
    if isinstance(expr, ast.Name):
        if _bound_here(module, expr):   # A variable of its own function: persistent only as that function makes it.
            return True if _marked_here(module, expr) else None
        found = module.lookup_def(expr)   # The function this name reaches where it is read: marked or not.
        if found is not None:
            return found in module.marked or module.marked_before(expr, expr)
        if expr.id in module.persistent:   # A module-level name assigned persistent(...).
            return True
        source = module.import_of(expr, expr.id)
        if source and source[1] is not None and source[0] in modules:
            return source[1] in modules[source[0]].persistent
        return None   # A variable, a parameter, a name from outside: the scan can't tell.
    if isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name):
        source = module.import_of(expr, expr.value.id)
        passed = module.parameter_modules.get((module.function_node(expr), expr.value.id))
        # A module imported by name, a parameter its callers pass a module to (update_restart_handoff's ``restart``:
        # sys.modules[__name__]), or (a parameter that is one, as headless_main's ``ui``) named as the module.
        name = source[0] if source and source[1] is None else (passed or expr.value.id)
        if name in modules:
            return expr.attr in modules[name].persistent
    return None


def registered_expr(node, kind, module=None):
    """The expression a site registers: a store's value, a pair's callback, a helper call's argument, a write's last
    argument (None for a computed reference)."""
    if kind == "stored":
        return node.value
    if kind == "helper":
        return node.registered
    if kind == "paired":
        return module.pair_callback(node)
    if kind == "computed":
        return None
    return node.args[-1]


def registered(modules, module, node, kind="direct"):
    """What a site registers, resolved: True / False / None (``insert(index, fn)``: its last argument; ``extend`` of a
    literal tuple or list: every element must be persistent)."""
    expr = registered_expr(node, kind, module)
    if kind in ("stored", "helper", "paired"):
        return resolves(modules, module, expr)
    if node.func.attr == "extend":
        if not isinstance(expr, (ast.Tuple, ast.List)):
            return None
        answers = [resolves(modules, module, element) for element in expr.elts]
        return False if False in answers else (None if None in answers else True)
    return resolves(modules, module, expr)
