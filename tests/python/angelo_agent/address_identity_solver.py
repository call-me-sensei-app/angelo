# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Schedule the source reader and replay publication order from observed inputs."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from heapq import heappop, heappush

from address_identity_cfg import callable_order, import_order, publication_order_changed
from address_identity_contracts import IdentityDependencies, ScopeRelevance, publishes_identity, reachable_sources
from address_identity_flow import Flow
from address_identity_summary import CONTAINER, CallRead, Summary, SummaryChange, SummaryKeys
from address_identity_values import Shape, join_maps


FIRST = "first run"
GLOBAL = "global changed"
SYMBOLIC = "symbolic inputs changed"
RETENTION = "retention dependency"
REPLAY = "publication replay"
NO_SYMBOLIC = frozenset()


class RunCounts:
    """Optional counts of Flow.run, with the first reason a pending run was queued."""

    def __init__(self):
        self.per_function = defaultdict(Counter)
        self.module_or_class = 0
        self.lint_only = 0
        self.reused = 0
        self.rounds = []

    def record(self, scope, reason, lifetime):
        if scope.module or scope.cls:
            self.module_or_class += 1
        else:
            key = (scope.source.path, scope.qualname, scope.node.lineno, scope.node.col_offset)
            counts = self.per_function[key]
            counts[FIRST if not counts else reason] += 1
            self.lint_only += not lifetime


@dataclass(slots=True)
class Analysis:
    lifetime: bool
    symbolic: frozenset
    calls: dict
    globals: dict
    publications: list
    summary: Summary | None
    findings: set

    def matches(self, solver, scope):
        if self.lifetime != (scope in solver.full) or self.symbolic != solver.symbolic_for(scope):
            return False
        for callee, read in self.calls.items():
            # Argument identities are only tested for formals not already symbolic.
            if not read.assumed_symbolic <= solver.symbolic_for(callee):
                return False
            summary = solver.summaries.get(callee)
            if summary is read.summary or (summary is not None and read.summary is not None
                                           and summary.key is read.summary.key):
                continue
            delta = SummaryChange(read.summary, summary, solver.keys.empty)
            if read.reason(delta, self.lifetime):
                return False
        return all(value == solver.writes.get(path) for path, value in self.globals.items())


class Solver:
    """Worklist operations on the source and scope index owned by the reader."""

    def solve(self, counts=None):
        plan = IdentityDependencies(self.sources)
        producers, sources = plan.producers.copy(), import_order(self.sources)
        self.counts, self.keys = counts, SummaryKeys()
        self.full = {scope for scope in self.scopes if scope.source.path in self.retention}
        self.file_calls = {}
        self.first, self.current = {}, {}
        learned, publications = defaultdict(set), defaultdict(set)
        active = None
        while True:
            consumers, self.active = plan.required(producers)
            if self.active != active:
                active = self.active
                modules = [source.root for source in sources if source.name in active]
                scopes = [*modules, *(scope for module in modules for scope in module.source.scopes[1:])]
                relevance = ScopeRelevance(self, scopes)
            reorder = self._solve(modules, scopes, relevance, learned, publications)
            discovered = {path.rpartition(".")[0] for path, (value, heap) in self.writes.items()
                          if path.rpartition(".")[0] not in consumers and publishes_identity(value, heap)}
            additional = (discovered | self.missing) - producers
            producers.update(additional)
            grows = bool(additional) and plan.required(producers)[1] != self.active
            if counts is not None:
                counts.rounds.append((len(self.active), reorder, grows, self.promoted))
            if not (reorder or grows or self.promoted):
                self.first.clear()
                self.previous.clear()
                self.current.clear()
                return

    def _solve(self, modules, all_scopes, relevance, learned, publications):
        self.empty = relevance.empty
        self.edges, protected, publishers, groups = callable_order(self, all_scopes, learned, publications)
        self.learned, self.publications = learned, publications
        self.priority = {scope: rank for rank, group in enumerate(groups) for scope in group}
        self.recheck = len(groups)
        self.sequence = 0
        # Global writes are a union of intermediate results, so changing their publication order
        # needs a clean ledger. Keep the first and last transfers to reuse at matching inputs.
        self.pending, self.queued = [], {}
        self.previous, self.current = self.current, {}
        self.summaries, self.results, self.symbolic, self.writes = {}, {}, {}, {}
        self.callers, self.readers = defaultdict(dict), defaultdict(set)
        self.missing, self.promoted = set(), 0
        needed = reachable_sources(protected | relevance.roots | set(modules), self.edges)
        for scope in self.priority:
            if scope in needed and scope not in self.empty:
                self.enqueue(scope, REPLAY if scope in self.first else FIRST)
        while self.pending:
            _, _, scope = heappop(self.pending)
            reason = self.queued.pop(scope)
            if scope.module:
                self.priority[scope] = 1 if scope in publishers else self.recheck
            self.transfer(scope, reason)
        return publication_order_changed(all_scopes, self.edges, publications, protected, self.results)

    def enqueue(self, scope, reason):
        if scope not in self.queued and scope not in self.empty and scope.source.name in self.active:
            self.queued[scope] = reason
            heappush(self.pending, (self.priority[scope], self.sequence, scope))
            self.sequence += 1

    def symbolic_for(self, scope):
        return self.symbolic.get(scope, NO_SYMBOLIC)

    def call_read(self, flow, callee):
        read = flow.call_reads.get(callee)
        if read is None:
            read = flow.call_reads[callee] = CallRead(self.summaries.get(callee), self.symbolic_for(callee))
        return read

    def require_full(self, scope):
        if scope not in self.full and scope not in self.empty:
            self.full.add(scope)
            if scope in self.current:
                # Earlier lint-only transfers may have published globals without lifetime facts.
                self.promoted += 1
            self.enqueue(scope, RETENTION)

    def transfer(self, scope, reason):
        current = self.current.get(scope)
        if current is not None and current.matches(self, scope):
            if self.counts is not None:
                self.counts.reused += 1
            return
        previous = self.previous.get(scope)
        first = self.first.get(scope) if previous is not None else None
        for candidate in (previous, first if first is not previous else None):
            if candidate is not None and candidate is not current and candidate.matches(self, scope):
                if self.counts is not None:
                    self.counts.reused += 1
                self.install(scope, candidate)
                return
        flow = Flow(self, scope)
        symbolic = self.symbolic_for(scope)
        if self.counts is not None:
            self.counts.record(scope, reason, flow.lifetime)
        summary, findings = flow.run()
        run = Analysis(flow.lifetime, symbolic, flow.call_reads, flow.global_reads, flow.publications,
                       None if summary is None else self.keys.freeze(summary), findings)
        self.first.setdefault(scope, run)
        self.install(scope, run)

    def install(self, scope, run):
        previous = self.current.get(scope)
        if previous is not None:
            for callee in previous.calls.keys() - run.calls.keys():
                del self.callers[callee][scope]
            for key in previous.globals.keys() - run.globals.keys():
                self.readers[key].discard(scope)
        self.current[scope] = run
        self.results[scope] = run.findings
        for callee, read in run.calls.items():
            self.callers[callee][scope] = read
            self.install_call(scope, callee, read, run.lifetime)
        for key in run.globals:
            self.readers[key].add(scope)
            self.install_global(key, run.lifetime)
        for path, value, heap in run.publications:
            self.publish(path, value, heap)
        self.install_summary(scope, run.summary)

    def install_call(self, caller, callee, read, lifetime):
        if callee.source.name not in self.active:
            self.missing.add(callee.source.name)
        elif callee not in self.empty:
            self.edges[caller].add(callee)
            self.learned[caller].add(callee)
            if read.publishing:
                self.publications[caller].add(callee)
            if lifetime and (read.normal or read.generator):
                self.require_full(callee)
        known = self.symbolic_for(callee)
        if not read.symbolic <= known:
            self.symbolic[callee] = known | read.symbolic
            self.enqueue(callee, SYMBOLIC)
        elif callee is not caller and callee not in self.summaries:
            self.enqueue(callee, REPLAY if callee in self.first else FIRST)

    def install_global(self, path, lifetime):
        module, _, name = path.rpartition(".")
        source = self.sources[module]
        if module not in self.active:
            self.missing.add(module)
        if lifetime:
            if name in source.root.locals or name in source.root.globals:
                self.require_full(source.root)
            for writer in source.global_writers.get(name, ()):
                self.require_full(writer)

    def install_summary(self, scope, summary):
        if summary is None:
            return
        previous = self.summaries.get(scope)
        if previous is not None and summary.key is previous.key:
            return
        self.summaries[scope] = summary
        readers = self.callers.get(scope)
        if readers:
            delta = SummaryChange(previous, summary, self.keys.empty)
            for caller in sorted(readers, key=self.order.__getitem__):
                reason = readers[caller].reason(delta, self.current[caller].lifetime)
                if reason is not None:
                    self.enqueue(caller, reason)

    def publish(self, path, value, heap):
        # Each write supplies only shapes reachable from its own value. Joining writes adds edges,
        # so the merged heap is itself the exact set of shapes every reader of the export observes.
        previous = self.writes.get(path)
        reason = GLOBAL
        if previous is not None:
            old_value, old_heap = previous
            value, heap = old_value | value, join_maps(old_heap, heap, Shape.join)
            if value == old_value:
                if heap is old_heap or heap == old_heap:
                    return
                reason = CONTAINER
        self.writes[path] = value, heap
        for scope in sorted(self.readers.get(path, ()), key=self.order.__getitem__):
            self.enqueue(scope, reason)
