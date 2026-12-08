# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Address and session-number producers and consumers at Python/native and UI boundaries.

Paths use the defining module. Scope resolution also handles imports, aliasing and the shared-module shims.
A tuple describes positional fields, a dict named fields, and a singleton list repeated rows.
"""

import ast
from collections import defaultdict
from dataclasses import dataclass

from address_identity_values import EMPTY, Ref, Shape, domain

ADDRESS, UID, ID, FLAG = "address", "number", "wrapper", "flag"


@dataclass(frozen=True, slots=True)
class PairedRow:
    fields: tuple
    addresses: frozenset


# bpy_angelo_jobs.cc (button_places and jobs_button_arming) and bpy_angelo_jobs_guard.cc.
BUTTON = (ADDRESS, None, None, None, None, None, None, None)
REGION_RECT = (None, None, None, None)
# bpy_angelo_undo.cc identity_rows. Each pointer and UID describe the same ID in this three-field receipt.
IDENTITY_ROW = PairedRow((ADDRESS, UID, None), frozenset({0}))
DELETION = {"success": FLAG, "kernel_called": FLAG, "scope_valid_after": FLAG, "unexpected_scope": FLAG,
            "remaining": [IDENTITY_ROW], "removed": [IDENTITY_ROW]}
NATIVE_RESULTS = {
    "_bpy._angelo_jobs.popup_buttons": [BUTTON],
    "_bpy._angelo_jobs.region_buttons": [BUTTON],
    "_bpy._angelo_jobs.button_arming": [(ADDRESS, None, FLAG, *REGION_RECT)],
    "_bpy._angelo_jobs.popup_button_guards": [{
        "window": ADDRESS, "text": None, "armed": FLAG, "placed": FLAG, "place": REGION_RECT,
        "rect": REGION_RECT, "epoch": None, "frame": None, "since": None, "shown": FLAG,
    }],
    "_bpy._angelo_jobs.pointer_region": ADDRESS,
    "_bpy._angelo_jobs.window_guard": {
        "returning": FLAG, "active": FLAG, "activation_move": FLAG, "pointer_known": FLAG,
        "pointer_xy": (None, None), "real_xy": (None, None), "event_xy": (None, None),
    },
    # bpy_angelo_guard_authority.cc. The focus epoch in window_state is distinct from a session UID.
    "_bpy._angelo_guard.unarmed": (ADDRESS, *REGION_RECT, FLAG),
    "_bpy._angelo_guard.window_state": (None, FLAG, FLAG),
    # bpy_angelo_stage_relink.cc. In particular the three N fields in links() are RNA ID wrappers.
    "_bpy._angelo_stage.links": [(ID, ID, ID, FLAG)],
    "_bpy._angelo_stage.reach": ([ID], [ID]),
    "_bpy._angelo_stage.relink": ([ID], None),
    "_bpy._angelo_stage.unrelink": (None, None),
    "_bpy._angelo_stage.session_uid_last": UID,
    "_bpy._angelo_stage.stand_in": ID,
    "_bpy._angelo_stage.copy_plain": ID,
    # bpy_angelo_stage_layers.cc: depth, name, flags, linked, collection's session number.
    "_bpy._angelo_stage.layer_flags": [(None, None, FLAG, FLAG, UID)],
    "_bpy._angelo_undo.stage_owned": [IDENTITY_ROW],
    "_bpy._angelo_undo.stage_residue": {"remaining": [IDENTITY_ROW], "unknown": [IDENTITY_ROW], "error": None},
    "_bpy._angelo_undo.delete_stage": DELETION,
    "_bpy._angelo_undo.delete_approved_objects": DELETION,
    "_bpy._angelo_undo.delete_created_collections": DELETION,
    "_bpy._angelo_undo.delete_replaced_data": {
        "success": FLAG, "removed": [IDENTITY_ROW], "refused": [IDENTITY_ROW], "unfinished": FLAG,
    },
    "_bpy._angelo_undo._test_sculpt_grid_surfaces": {"surfaces": [{
        "graph_address": ADDRESS, "ccg_address": ADDRESS,
        "object_uid": UID, "mesh_uid": UID, "scene_uid": UID, "scene_original_session_uid": UID,
    }]},
}

# Key or record layouts written by these modules. Local dictionaries also acquire key and field facts from writes.
TABLES = {
    "chat_view._views": (UID, None),
    "chat_view._scroll": ((UID, None), None),
    "chat_view._modals": (UID, None),
    "chat_view._errors": (UID, None),
    "studio._views": (UID, None),
    "studio._modals": (UID, None),
    "library_overlay._views": (UID, None),
    "top_bar_fit.widths": (UID, None),
    "top_bar_fit.rooms": (UID, None),
    "chat_toggle.anchors": (UID, None),
    "preview_preparing.shown": (UID, None),
    "rail_redraw.shown": (UID, None),
    "asset_shelf_add._hover": ((UID, None), None),
    "flow_menu._open": (None, {"window": UID, "area": UID}),
    "intro._open": (None, {"window": UID, "area": UID}),
}

# The second parameter in each angelo_live_windows API is the session UID (including keyword calls).
PARAMETERS = {
    "angelo_live_windows.find": ((1, "uid", UID),),
    "angelo_live_windows.deferred": ((1, "uid", UID),),
    "angelo_live_windows.between_screens": ((1, "uid", UID),),
    "grant_hints.answer_at": ((0, "window_uid", UID),),
    "grant_hints.show": ((0, "window_uid", UID),),
    "_bpy._angelo_guard.window_state": ((0, "window", ADDRESS),),
    "_bpy._angelo_guard.cover": ((0, "window", ADDRESS), (3, "region", ADDRESS)),
    "_bpy._angelo_guard.consent_regions": ((0, "window", ADDRESS), (3, "region", ADDRESS)),
    "_bpy._angelo_guard.open_surface": ((0, "window", ADDRESS),),
    "_bpy._angelo_guard.close_surface": ((0, "window", ADDRESS),),
    "_bpy._angelo_guard.focus": ((0, "window", ADDRESS),),
    **{"bpy.ops.angelo." + name: ((None, "area_pointer", UID),) for name in (
        "studio_files", "studio_url", "studio_folder", "studio_prompt", "studio_generate", "studio_enhance",
        "studio_asset", "studio_asset_action", "studio_workflow_image", "studio_workflow_check", "studio_workflow_fit",
    )},
}

# qa_operator.stand_in takes a class then installs the given attributes on its stand-in.
OPERATOR_ATTRIBUTES = {
    "chat_view.ANGELO_OT_chat_input": {"window_pointer": UID, "focused_area": UID},
    "studio_input.ANGELO_OT_studio_input": {"window_pointer": UID, "focus_area": UID},
}

DISPATCH = {
    "bpy.app.timers.run", "bpy.ops", "builtins.exec", "builtins.eval", "bpy.utils.register_class",
    "bpy.utils.unregister_class", "_bpy._angelo_guard.grant", "_bpy._angelo_guard.harness",
    "_bpy._angelo_jobs.menu_as_agent", "_bpy._angelo_stage.discard",
    "_bpy._angelo_undo.delete_stage", "_bpy._angelo_undo.delete_created_collections",
    "_bpy._angelo_undo.delete_approved_objects", "_bpy._angelo_undo.delete_replaced_data",
    "_bpy._angelo_undo.consume_self_retirements", "_bpy._angelo_undo.asset_recover",
}
REGISTRATION = {
    "bpy.app.timers.register": ((0,), ("function",)),
    "bpy.msgbus.subscribe_rna": ((), ("notify", "args")),
    "functools.partial": ((), ()),         # The call transfer handles arbitrarily many bound arguments.
}
# RNA operators, collection removals, depsgraph evaluation and suspension can all run callbacks or free data.
FREE_METHODS = {"free", "remove", "batch_remove", "orphans_purge", "frame_set", "evaluated_depsgraph_get",
                "to_mesh_clear"}
EVALUATES = {"bpy.context.view_layer.update", "bpy.types.ViewLayer.update"}
CONTAINERS = {
    "dict": "mapping", "defaultdict": "mapping", "OrderedDict": "mapping", "Counter": "mapping",
    "list": "list", "tuple": "tuple", "set": "set", "frozenset": "set", "deque": "list",
}


ADDRESS_ATTRIBUTE = "as_pointer"
NUMBER_ATTRIBUTE = "session_uid"
IDENTITY_ATTRIBUTES = {ADDRESS_ATTRIBUTE, NUMBER_ATTRIBUTE}
IDENTITY_DOMAINS = {"address", "number", "pointer_method", "input"}
# Paths that the evaluator can construct without a source import.
IMPLICIT_PATHS = {"builtins", "bpy.types.ViewLayer", "bpy.app.handlers.dispatch"}


def prefixes(path):
    while path:
        yield path
        path = path.rpartition(".")[0]


def reachable_sources(roots, edges):
    reached, pending = set(), list(roots)
    while pending:
        module = pending.pop()
        if module not in reached:
            reached.add(module)
            pending.extend(edges.get(module, ()))
    return reached


class IdentityDependencies:
    """Conservative module reachability for the paths the source evaluator can construct."""

    def __init__(self, sources):
        self.modules = set(sources)
        self.producers = set()
        self.reads = {}
        self.readers = defaultdict(set)
        contracts = NATIVE_RESULTS.keys() | TABLES.keys()
        contract_prefixes = {prefix for path in contracts for prefix in prefixes(path)}
        contract_prefixes.add("angelo_agent")
        parameter_prefixes = {prefix for path in PARAMETERS for prefix in prefixes(path)}
        namespaces = {path.partition(".")[0] for path in (*sources, *contract_prefixes)}
        segments = set().union(*(source.segments for source in sources.values()))
        segments.update(part for path in IMPLICIT_PATHS for part in path.split("."))
        segments.update(part for source in sources.values() for path in source.paths
                        if path.partition(".")[0] in namespaces for part in path.split("."))
        descendants = defaultdict(set)
        for module in sources:
            parts = module.split(".")
            # A qualified lookup can start at the add-on package, then canonicalize to any module.
            if parts[0] in segments:
                descendants["angelo_agent"].add(module)
            for i, part in enumerate(parts[1:], 1):
                if part in segments:
                    descendants[".".join(parts[:i])].add(module)
        # Share each namespace fan-out. Every import of the same package used to copy its descendants
        # into that source's dependency set and reverse those edges independently.
        namespaces_read = {path: ("descendants", path) for path in descendants}
        for path, modules in descendants.items():
            namespace = namespaces_read[path]
            self.reads[namespace] = modules
            for module in modules:
                self.readers[module].add(namespace)
        for module, source in sources.items():
            paths = source.paths | IMPLICIT_PATHS | {module}
            # Most first arguments that are strings are unrelated to module lookup.
            paths = {path for path in paths if path.partition(".")[0] in namespaces}
            # Imports and exports can each strip a package prefix.
            for path in tuple(paths):
                while path.startswith("angelo_agent."):
                    path = path.removeprefix("angelo_agent.")
                    paths.add(path)
            if (source.identity_attribute or module in parameter_prefixes or paths & contract_prefixes
                    or any(prefix in contracts for path in paths for prefix in prefixes(path))):
                self.producers.add(module)
            needs = {prefix for path in paths for prefix in prefixes(path) if prefix in sources}
            needs.update(namespaces_read[path] for path in paths if path in namespaces_read)
            needs.discard(module)
            self.reads[module] = needs
            for dependency in needs:
                self.readers[dependency].add(module)

    def required(self, producers):
        # Start every source that can see a producer. Also keep its neutral callees: an identity
        # supplied by a caller can flow through them, including through formal and capture aliases.
        consumers = reachable_sources(producers, self.readers) & self.modules
        return consumers, reachable_sources(consumers, self.reads) & self.modules


EMPTY_SYNTAX = (ast.Assign, ast.Assert, ast.BinOp, ast.BoolOp, ast.Compare, ast.Constant, ast.Expr, ast.If,
                ast.IfExp, ast.Load, ast.Name, ast.Pass, ast.Return, ast.Store, ast.UnaryOp,
                ast.boolop, ast.cmpop, ast.operator, ast.unaryop)


def empty_transfer(scope):
    """Prove a callable has no abstract result, effects, or reads of its inputs."""
    if (scope.module or scope.cls or scope.globals or scope.nonlocals or scope.key in PARAMETERS
            or not scope.loads <= scope.locals or scope.loads.intersection((*scope.params, scope.vararg, scope.kwarg))):
        return False
    body = (scope.node.body,) if isinstance(scope.node, ast.Lambda) else scope.node.body
    return all(isinstance(node, EMPTY_SYNTAX) for stmt in body for node in ast.walk(stmt))


class ScopeRelevance:
    """Find scopes that can see a producer without an analyzed caller.

    Unseeded scopes can still supply structure, writes, or dispatch effects.
    A call to one schedules it even if its arguments carry no identity.
    """

    def __init__(self, index, scopes):
        self.empty = {scope for scope in scopes if empty_transfer(scope)}
        readers, paths = defaultdict(set), []
        seeds = set(NATIVE_RESULTS) | TABLES.keys()

        def read(path, consumer):
            path = path.removeprefix("angelo_agent.")
            if path not in readers:
                paths.append(path)
            readers[path].add(consumer)

        attributes = set()
        for scope in scopes:
            if scope in self.empty:
                continue
            if scope.globals or scope.key in PARAMETERS:
                seeds.add(scope)
            for attr, owner in scope.attributes:
                if attr in IDENTITY_ATTRIBUTES:
                    seeds.add(scope)
                if attr == "view_layer":
                    read("bpy.types.ViewLayer", scope)
                if not self.attribute_paths(index, scope, attr, owner, read):
                    leaf = attr.rpartition(".")[2]
                    attributes.add(leaf)
                    readers[("attribute", leaf)].add(scope)
            if "bpy.app.handlers.dispatch" in index.named:
                read("bpy.app.handlers.dispatch", scope)
            for path in scope.imported_paths:
                if not path.endswith(".*"):
                    read(path, scope)
            for path in scope.literal_lookups:
                if path in index.paths or path.removeprefix("angelo_agent.") in index.paths:
                    read(path, scope)
            root = scope.source.root
            for name in scope.loads - scope.locals - scope.captures:
                if name in root.locals or name in scope.globals or root.stars:
                    read(root.key + "." + name, scope)
                elif "builtins." + name in index.named:
                    read("builtins." + name, scope)
            for name in scope.captures:
                owner = scope.enclosing(name)
                if owner is not None and name in owner.definitions:
                    readers[index.by_node[owner.definitions[name]]].add(scope)
            for node in scope.children:
                if (not (scope.module or scope.cls) or isinstance(node, ast.Lambda)
                        or node.name in scope.loads):
                    readers[index.by_node[node]].add(scope)

        # Attribute owners can be aliases, call results, or qualified prefixes.
        # Join their possible exports by the final component, including dotted getattr.
        for path in (*NATIVE_RESULTS, *TABLES, *index.named):
            name = path.rpartition(".")[2]
            if name in attributes:
                read(path, ("attribute", name))
        for source in index.sources.values():
            for name in (source.root.locals | source.global_writers.keys()) & attributes:
                read(source.name + "." + name, ("attribute", name))

        # Follow re-exports once per path, including cycles. Unknown initializers depend on the module
        # body and names declared global also depend on every function able to publish the name.
        for path in paths:
            target = index.named.get(path)
            if target is not None:
                if target.source.name in index.active:
                    readers[target].add(path)
                else:
                    seeds.add(path)
            module, _, name = path.rpartition(".")
            source = index.sources.get(module)
            if source is None:
                continue
            if module not in index.active:
                seeds.add(path)
                continue
            root = source.root
            if name in root.import_aliases:
                read(root.import_aliases[name], path)
            elif name in root.locals and name not in root.definitions:
                readers[root].add(path)
            for writer in source.global_writers.get(name, ()):
                readers[writer].add(path)
            for star in root.stars:
                read(star + "." + name, path)

        relevant = reachable_sources(seeds, readers)
        self.roots = {scope for scope in scopes if scope in relevant}

    @staticmethod
    def attribute_paths(index, scope, attr, owner, read):
        """Record exact paths where the evaluator cannot get a different owner symbol."""
        if owner is None:
            return False
        if owner in ("self", "cls"):
            cls = scope.parent
            while cls is not None and not cls.cls:
                cls = cls.parent
            if cls is not None:
                read(cls.key + "." + attr, scope)
        if owner in scope.unrebound:
            # Even symbolic formals enter a summary as an Input and an allocation, without imported paths.
            return True
        if owner in scope.captures or owner in scope.temporary_names or owner in scope.source.global_writers:
            return False
        binding = scope if owner in scope.locals else scope.source.root
        path = binding.import_aliases.get(owner)
        if path is None or binding.children and not (binding.module or binding.cls):
            return False
        path = path.removeprefix("angelo_agent.")
        if path in TABLES or path.rpartition(".")[0] in index.sources or path.startswith("angelo_agent."):
            return False
        if index.is_symbol(path):
            read(path + "." + attr, scope)
        return True


def publishes_identity(value, heap):
    if any(fact.domain in IDENTITY_DOMAINS for fact in value.facts):
        return True
    return any(fact.domain in IDENTITY_DOMAINS for shape in heap.values()
               for part in (shape.keys, shape.other, *shape.fields.values()) for fact in part.facts)


def materialize(state, site, spec, part=()):
    if spec is None:
        return EMPTY
    if isinstance(spec, str):
        return domain(spec, site)
    paired = spec.addresses if isinstance(spec, PairedRow) else frozenset()
    if isinstance(spec, PairedRow):
        spec = spec.fields
    ref = Ref(site, part)
    if isinstance(spec, list):
        shape = Shape("iterator", other=materialize(state, site, spec[0], (*part, "row")))
    else:
        fields = spec.items() if isinstance(spec, dict) else enumerate(spec)
        shape = Shape("mapping" if isinstance(spec, dict) else "tuple",
                      fields={key: materialize(state, site, layout, (*part, key)) for key, layout in fields},
                      length=None if isinstance(spec, dict) else len(spec), paired=paired,
                      present=frozenset(spec) if isinstance(spec, dict) else frozenset())
    return state.add(ref, shape)


def table_value(state, path):
    key, layout = TABLES[path]
    keys = materialize(state, path, key, ("key",))
    values = materialize(state, path, layout, ("value",))
    if isinstance(layout, dict):
        shape = Shape("mapping", keys=keys, fields={field: state.select(values, field) for field in layout},
                      escaped=True, name=path)
    else:
        shape = Shape("mapping", keys=keys, other=values, escaped=True, name=path)
    return state.add(Ref(path, "table"), shape)
