# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Control-flow blocks and callee-first ordering for the address reader."""

import ast
from collections import Counter, defaultdict
from dataclasses import dataclass, replace


@dataclass(slots=True, eq=False)
class Block:
    operation: str
    node: ast.AST
    next: tuple = ()
    raises: object = None


@dataclass(frozen=True, slots=True)
class Exits:
    normal: Block
    returned: Block
    raised: Block
    broken: Block | None = None
    continued: Block | None = None


class Graph:
    """Lower structured statements to blocks. Cleanup has a continuation for each way out of its body."""

    def __init__(self, node):
        self.done = Block("done", node)
        self.returned = Block("done", node)
        self.unhandled = Block("done", node)
        exits = Exits(self.done, self.returned, self.unhandled)
        if isinstance(node, ast.Lambda):
            self.entry = Block("return", node.body, (self.returned,), self.unhandled)
        else:
            self.entry = self.sequence(node.body, exits)

    def predecessors(self):
        counts = Counter({self.entry: 1})
        pending, seen = [self.entry], set()
        while pending:
            block = pending.pop()
            if block in seen:
                continue
            seen.add(block)
            for target in (*block.next, block.raises):
                if target is not None:
                    counts[target] += 1
                    if target not in seen:
                        pending.append(target)
        return counts

    def sequence(self, statements, exits):
        following = exits.normal
        for node in reversed(statements):
            following = self.statement(node, replace(exits, normal=following))
        return following

    def statement(self, node, exits):
        if isinstance(node, ast.If):
            yes = self.sequence(node.body, exits)
            no = self.sequence(node.orelse, exits)
            return self.test(node.test, yes, no, exits.raised)
        if isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
            return self.loop(node, exits)
        if isinstance(node, (ast.Try, ast.TryStar)):
            return self.protected(node, exits)
        if isinstance(node, (ast.With, ast.AsyncWith)):
            return self.with_items(node, exits, 0)
        if isinstance(node, ast.Match):
            following = exits.normal
            for case in reversed(node.cases):
                body = self.sequence(case.body, exits)
                if case.guard is not None:
                    body = self.test(case.guard, body, following, exits.raised)
                matched = (body, following)
                if isinstance(case.pattern, ast.MatchAs) and case.pattern.pattern is None:
                    matched = (body,)
                following = Block("pattern", case.pattern, matched, exits.raised)
            return Block("evaluate", node.subject, (following,), exits.raised)
        if isinstance(node, ast.Return):
            return Block("return", node, (exits.returned,), exits.raised)
        if isinstance(node, ast.Raise):
            return Block("raise", node, (), exits.raised)
        if isinstance(node, ast.Break):
            return Block("jump", node, (exits.broken,))
        if isinstance(node, ast.Continue):
            return Block("jump", node, (exits.continued,))
        return Block("statement", node, (exits.normal,), exits.raised)

    @staticmethod
    def test(expression, yes, no, raised):
        if isinstance(expression, ast.Constant):
            return yes if expression.value else no
        return Block("evaluate", expression, (yes, no), raised)

    def loop(self, node, exits):
        exhausted = self.sequence(node.orelse, exits)
        header = Block("jump", node)
        # The back-edge carries the actual loop state. A synchronous Python jump itself cannot free an RNA
        # struct. Calls and suspensions on the path (including async iteration below) invalidate addresses.
        loop_exits = replace(exits, normal=header, broken=exits.normal, continued=header)
        body = self.sequence(node.body, loop_exits)
        if isinstance(node, ast.While):
            header.next = (self.test(node.test, body, exhausted, exits.raised),)
            return header
        assign = Block("for_target", node, (body,), exits.raised)
        header.operation = "for_next"
        header.next = (assign, exhausted)
        header.raises = exits.raised
        return Block("for_iter", node, (header,), exits.raised)

    def protected(self, node, exits):
        # A finally can override the pending exit. Its own return/raise/break/continue use the outer exits.
        continuations = {}

        def clean(destination):
            if destination is not None and destination not in continuations:
                continuations[destination] = self.sequence(node.finalbody, replace(exits, normal=destination))
            return continuations.get(destination)

        after = Exits(*(clean(dst) for dst in (exits.normal, exits.returned, exits.raised,
                                               exits.broken, exits.continued)))
        successful = self.sequence(node.orelse, after)
        handlers = []
        for handler in node.handlers:
            if handler.name:
                # The exception target is deleted on every way out of the handler.
                cleared = Exits(*(Block("except_name", handler, (dst,)) if dst is not None else None
                                  for dst in (after.normal, after.returned, after.raised, after.broken,
                                              after.continued)))
            else:
                cleared = after
            handled = self.sequence(handler.body, cleared)
            if handler.name:
                handled = Block("except_name", handler, (handled,))
            if handler.type is not None:
                handled = Block("evaluate", handler.type, (handled,), after.raised)
            handlers.append(handled)
        catches_all = any(handler.type is None for handler in node.handlers)
        # The exception type is generally unknown. Every handler is possible, as is unwinding when no
        # handler necessarily catches it. The else suite runs outside these handlers.
        choices = tuple(handlers) if catches_all else (*handlers, after.raised)
        dispatch = Block("jump", node, choices)
        return self.sequence(node.body, replace(after, normal=successful, raised=dispatch))

    def with_items(self, node, exits, i):
        if i == len(node.items):
            return self.sequence(node.body, exits)
        item = node.items[i]

        def leave(*destinations):
            return Block("async_exit" if isinstance(node, ast.AsyncWith) else "with_exit",
                         item.context_expr, destinations, exits.raised)

        # __exit__ runs on every departure; it can also suppress an exception from the body.
        inner = Exits(leave(exits.normal), leave(exits.returned), leave(exits.raised, exits.normal),
                      leave(exits.broken) if exits.broken else None,
                      leave(exits.continued) if exits.continued else None)
        body = self.with_items(node, inner, i + 1)
        if item.optional_vars is not None:
            body = Block("with_target", item, (body,), inner.raised)
        return Block("async_enter" if isinstance(node, ast.AsyncWith) else "with_enter", item, (body,), exits.raised)


def import_order(sources):
    """Visit imported modules before their consumers where import cycles permit."""
    ordered, seen = [], set()

    def visit(source):
        if source.name in seen:
            return
        seen.add(source.name)
        paths = set(source.root.stars)
        for scope in source.scopes:
            paths.update(scope.imported_paths)
        for path in sorted(paths):
            while path and path not in sources:
                path = path.rpartition(".")[0]
            if path:
                visit(sources[path])
        ordered.append(source)

    for source in sources.values():
        visit(source)
    return ordered


def lexical_callees(index, scope, *, publishing_only=False):
    """Find the direct call edges we can order before running the value analysis."""
    if not publishing_only:
        for node in scope.children:
            if isinstance(node, ast.Lambda) or node.name in scope.loads:
                yield index.by_node[node]
    for call in scope.calls:
        if publishing_only and call in scope.discarded_calls:
            continue
        expr = call.func
        attrs = []
        while isinstance(expr, ast.Attribute):
            attrs.append(expr.attr)
            expr = expr.value
        if isinstance(expr, ast.Lambda) and not attrs:
            yield index.by_node[expr]
        if not isinstance(expr, ast.Name):
            continue
        name = expr.id
        owner = scope if name in scope.locals else scope.enclosing(name) or scope.source.root
        path = owner.import_aliases.get(name)
        if attrs and name in ("self", "cls"):
            cls = scope.parent
            while cls is not None and not cls.cls:
                cls = cls.parent
            if cls is not None:
                path = cls.key
        if path is not None:
            path = ".".join((path, *reversed(attrs))).removeprefix("angelo_agent.")
            if path in index.named:
                yield index.named[path]
        elif not attrs and name in owner.definitions:
            yield index.by_node[owner.definitions[name]]


def publication_scopes(edges, publications):
    """Keep the original order where a provisional summary can affect a global write."""
    protected = {scope for scope in edges if scope.globals}
    protected.update(callee for callees in publications.values() for callee in callees if callee in edges)
    pending = list(protected)
    while pending:
        current = pending.pop()
        new = edges[current] - protected
        protected.update(new)
        pending.extend(new)
    return protected


def publication_order_changed(scopes, edges, publications, protected, results):
    expanded = publication_scopes(edges, publications)
    if expanded <= protected:
        return False
    original = {scope: i for i, scope in enumerate(scopes)}
    observed = {scope: i for i, scope in enumerate(results)}
    return any((original[callee] < original[caller]) != (observed[callee] < observed[caller])
               for caller in expanded if caller in observed
               for callee in edges[caller] if callee in observed)


def callable_order(index, scopes, learned, publications):
    """Condense recursive calls, then visit callee components before their callers.

    Edges through runtime values are subscribed to when resolved. The static
    edges only set the priority; they never suppress a later notification.
    """
    universe = set(scopes)
    modules = [scope for scope in scopes if scope.module]
    edges, publishing = {}, {}
    for root in modules:
        source = root.source
        if source not in index.file_calls:
            index.file_calls[source] = (
                {scope: set(lexical_callees(index, scope)) for scope in source.scopes},
                set(lexical_callees(index, root, publishing_only=True)),
            )
        calls, publishing_calls = index.file_calls[source]
        edges.update((scope, (callees | learned.get(scope, frozenset())) & universe)
                     for scope, callees in calls.items())
        publishing[root] = (publishing_calls | publications.get(root, frozenset())) & universe
    protected = publication_scopes(edges, publishing)
    ordered = [scope for scope in scopes if not scope.module and scope not in protected]
    callees_first = components_in_call_order(index, edges, ordered)
    legacy = [scope for scope in scopes if not scope.module and scope in protected]
    return edges, protected, {module for module, callees in publishing.items() if callees}, [
        modules, legacy, *callees_first]


def components_in_call_order(index, edges, scopes):
    universe = set(scopes)
    edges = {scope: sorted(edges[scope] & universe, key=index.order.__getitem__) for scope in scopes}
    reverse = defaultdict(list)
    for caller, callees in edges.items():
        for callee in callees:
            reverse[callee].append(caller)
    # Iterative Kosaraju passes also work when a call chain exceeds Python's recursion limit.
    finished, seen = [], set()
    for scope in scopes:
        if scope in seen:
            continue
        seen.add(scope)
        stack = [(scope, iter(edges[scope]))]
        while stack:
            current, callees = stack[-1]
            callee = next(callees, None)
            if callee is None:
                finished.append(current)
                stack.pop()
            elif callee not in seen:
                seen.add(callee)
                stack.append((callee, iter(edges[callee])))
    components, seen = [], set()
    for scope in reversed(finished):
        if scope in seen:
            continue
        component, pending = [], [scope]
        seen.add(scope)
        while pending:
            current = pending.pop()
            component.append(current)
            for caller in reverse[current]:
                if caller not in seen:
                    pending.append(caller)
                    seen.add(caller)
        components.append(sorted(component, key=index.order.__getitem__))
    return list(reversed(components))
