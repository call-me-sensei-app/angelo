# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Main-thread runtime for Generation Flows: evaluation cache, previews, captures and runs.

Everything here runs on Blender's main thread (a persistent timer and
operators). Provider work goes through the existing Media Studio jobs, whose
workers never touch ``bpy``. Node draw functions read only what ``pump``
prepared: node states and preview icon IDs.

Runs are not saved. After a restart or file load, a run that was in progress
is gone; its started generations remain Studio assets, and the flow shows
their steps as RUNNING, READY or FAILED from the library. Nothing is resubmitted.

Subflow nodes are expanded (``flow_subflows``) before evaluation, so states,
plans and runs name a recipe's steps ``<subflow>/<step>``. Their per-use state
(chosen output, last key, capture) lives on the Subflow node; ``flow_steps``
resolves a step name to where its settings and state are kept.
"""

import sys
import time

import bpy
from bpy.utils import previews as bpy_previews

from . import flow_capture, flow_nodes, flow_split_host, flow_tree, edit_tool_hold, app_hooks
from .studio_state import MEDIA_KINDS
from .flow_fanout import expand_parts, part_summaries
from .flow_graph import LibraryIndex, connection_needs, evaluate, request_for
from .flow_redraw import redraw as _redraw, shown as _shown   # When its surfaces are redrawn, and what they show.
from .flow_runner import DONE, FlowRun, advance
from .flow_spec import GENERATOR_KINDS, GENERATOR_TYPES, RUNS_AS, FlowError
from .flow_steps import flow_trees, per_step, recipe_trees, slot_get, slot_set, step_slot, subflow_summaries
from .flow_subflows import expand
from . import grant_guard as _grant_guard  # noqa: E402  (the entry behind a grant: grant_guard.entry)

PUMP_SECONDS = 0.25
# Every flow is evaluated again this often, for what nobody announces (a library another Angelo wrote to). It is a
# read: it asks for a redraw only when an evaluation differs from the last, or while work is in progress (``pump``).
IDLE_REFRESH_SECONDS = 2.0
MAX_PREVIEWS = 256

_cache = {}        # tree name -> {"definition", "flow" (expanded), "states", "subflows", "error", "at"}
_dirty = set()
_runs = {}         # run id -> {"run", "tree", "owner", "flow_id"}
_previews = None
_preview_ids = {}  # asset id -> icon id
_last_refresh = 0.0
_catalog_seen = None  # The generation catalog at the last refresh (``_catalog``): a change in it is shown.
last_placement = {}  # tree name -> the last Place Character receipt (fixtures and the sidebar read it)


# --- Catalog and library -----------------------------------------------------

from .flow_catalog import _catalog, catalog, catalog_entries, connected_kinds  # noqa: E402,F401


def library():
    from . import studio
    return studio.library()


def jobs():
    from . import studio
    library()
    return studio._jobs


def asset_title(identity):
    asset = library().assets.get(identity)
    return (asset.get("prompt") or asset.get("model") or "Image")[:60] if asset else "Missing library image"


# --- Evaluation cache --------------------------------------------------------

def evaluate_tree(tree, index=None, definition=None):
    """(expanded flow, states) of a tree now. Raises FlowError for a tree that can't be read."""
    definition = definition or flow_tree.tree_flow(tree)
    recipes = {}
    for node in tree.nodes:
        if node.bl_idname == flow_tree.SUBFLOW_NODE and node.recipe and node.recipe.name not in recipes:
            try:
                recipe = flow_tree.tree_flow(node.recipe)
            except FlowError:
                continue  # Expansion reports the use as blocked.
            # Without a usable interface, expansion explains what's missing.
            recipes[node.recipe.name] = recipe if flow_tree.recipe_interface(node.recipe) else dict(recipe, recipe=None)
    flow = expand(definition, recipes)
    index = index or LibraryIndex(library().assets)
    context = dict(catalog=catalog, captures=per_step(tree, "capture_asset", ("SCENE_CAPTURE",)),
                   last_keys=per_step(tree, "last_key", GENERATOR_TYPES), splits=flow_split_host.stored_splits(tree))
    states = evaluate(flow, index, **context)
    # Per-part steps expand once their sheet is split (flow_fanout); evaluate again with their parts.
    expanded = expand_parts(flow, states)
    if expanded is not flow:
        flow, states = expanded, evaluate(expanded, index, **context)
    return flow, states


def refresh(tree, index=None):
    try:
        definition = flow_tree.tree_flow(tree)
        flow, states = evaluate_tree(tree, index, definition)
        _cache[tree.name] = {"definition": definition, "flow": flow, "states": states,
                             "subflows": subflow_summaries(flow, states), "parts": part_summaries(flow, states),
                             "error": None, "at": time.monotonic(),
                             "recipe_problem": flow_tree.recipe_problem(tree),
                             "needs": connection_needs(flow, catalog, connected=connected_kinds())}
    except FlowError as error:
        _cache[tree.name] = {"definition": None, "flow": None, "states": {}, "subflows": {}, "parts": {},
                             "error": str(error), "at": time.monotonic()}
    _dirty.discard(tree.name)
    return _cache[tree.name]


def cached(name):
    """The last evaluation of a flow by name (definition, flow, states, ...), or None. Draw-safe."""
    return _cache.get(name)


def _working():
    """Whether work of the person's is in progress here: a Studio job, or a run that has not finished. Its row
    shows time passing, so its surfaces are redrawn at the refresh's pace until it ends."""
    return bool(jobs().active) or any(not record["run"].finished for record in _runs.values())


def node_state(tree, name):
    """A node's state; for a Subflow node, its summary. Draw-safe: reads the prepared cache."""
    entry = _cache.get(tree.name)
    if not entry:
        return None
    return entry["states"].get(name) or entry["subflows"].get(name)


def part_summary(tree, name):
    """A per-part node's parts and chosen models, or None before its sheet is split. Draw-safe."""
    entry = _cache.get(tree.name)
    return entry["parts"].get(name) if entry else None


def subflow_summary(tree, name):
    entry = _cache.get(tree.name)
    return entry["subflows"].get(name) if entry else None


def set_chosen(tree, name, asset_id):
    """Set a generator step's chosen output (only its current outputs are allowed)."""
    entry = refresh(tree)
    state = entry["states"].get(name)
    if not state or "outputs" not in state:
        raise FlowError(f"'{name}' isn't a generator step in this flow")
    if asset_id not in state["outputs"]:
        raise FlowError(f"That asset isn't a current output of '{name}'; inspect the flow for its outputs")
    slot_set(step_slot(tree, entry["flow"], name), "chosen", asset_id)
    tree_changed(tree)


def tree_changed(tree):
    """Called from NodeTree.update; the next pump re-evaluates. Never heavy work here."""
    _dirty.add(tree.name)


from .flow_state_text import ICONS, LABELS, reason_lines, state_icon, state_label  # noqa: E402,F401


# --- Previews ----------------------------------------------------------------

def preview_icon(identity):
    """Icon ID of a prepared preview, or 0. Draw-safe: only reads the prepared table."""
    return _preview_ids.get(identity, 0)


def _prepare_previews(identities):
    global _previews
    if bpy.app.background:
        return
    if _previews is None:
        _previews = bpy_previews.new()
    store = library()
    for identity in identities:
        if not identity or identity in _preview_ids:
            continue
        asset = store.assets.get(identity)
        if not asset or asset.get("status") != "ready":
            continue
        # 3D outputs preview their provider thumbnail; images preview themselves.
        filename = asset.get("thumbnail") or ((asset.get("files") or [""])[0] if asset.get("kind") == "IMAGE" else "")
        if not filename:
            continue
        if len(_preview_ids) >= MAX_PREVIEWS:
            _previews.clear()
            _preview_ids.clear()
        try:
            path = store.checked_file(asset, filename)
            _preview_ids[identity] = _previews.load(identity, str(path), 'IMAGE').icon_id
        except (ValueError, OSError, KeyError, RuntimeError):
            continue


def _visible_assets(entry, tree):
    identities = []
    for state in entry["states"].values():
        identities.extend(state.get("outputs") or [])
        value = state.get("value")
        if isinstance(value, dict) and value.get("parts"):
            identities.extend(part.get("asset") for part in value["parts"])
    for node in tree.nodes:
        identities.extend(filter(None, (getattr(node, "asset_id", ""), getattr(node, "capture_asset", ""))))
        if node.bl_idname == flow_tree.SUBFLOW_NODE:
            identities.extend(node.inner("capture_asset").values())
    return identities


# --- Runs --------------------------------------------------------------------

from . import flow_binding   # noqa: E402  (the binding a run may bill: approved scopes, checks, refusals)

binding_scopes, BINDING_REFUSED = flow_binding.binding_scopes, flow_binding.BINDING_REFUSED


class StudioFlowHost:
    """``FlowRun`` adapter over the Media Studio library and jobs."""

    def __init__(self, tree_name):
        self.tree_name = tree_name

    def tree(self):
        tree = bpy.data.node_groups.get(self.tree_name)
        if tree is None or tree.bl_idname != flow_nodes.TREE:
            raise FlowError("The flow was renamed, deleted or replaced by a file load; nothing more was started")
        return tree

    def refusal_text(self):
        return flow_binding.BINDING_REFUSED

    def check_binding(self, line):
        flow_binding.check(line)   # Before anything else about a ready step (flow_binding.check).

    def request(self, line):
        flow, states = evaluate_tree(self.tree())
        return request_for(flow, states, line["node"])

    def next_variant(self, key):
        records = LibraryIndex(library().assets).by_key.get(key, [])
        return 1 + max(((r.get("lineage") or {}).get("variant", -1) for r in records), default=-1)

    def start(self, line, spec, key, variant):
        from .studio_agent import StudioAgent
        from . import ui
        store, workers = library(), jobs()
        agent = StudioAgent(store, workers, lambda: [e for k in MEDIA_KINDS for e in catalog_entries(k)],
                            ui.generation_binding, None, None, None)
        references = [{"source": "ASSET" if kind == "asset" else "URL", "id": value} for kind, value in spec["references"]]
        args = {"connection_id": spec["connection_id"], "model": spec["model"], "prompt": spec["prompt"],
                "options": spec["options"], "references": references}
        if line["type"] == "GENERATE_VIDEO":   # Its frames input: the first frame, then the last (link order).
            from . import fal_models   # Values its model doesn't take (a model changed after them) use its defaults.
            mode = fal_models.mode_for(bool(references), len(references) > 1)
            args.update(frames=references, references=[],
                        options=fal_models.fitted_options(spec["model"], mode, spec["options"]))
        choice, binding, options, refs = agent.generation(args)
        flow_binding.check_sent(line, binding)   # The very binding the job gets: the approved one, or nothing.
        if workers.closed or len(workers.active) >= 4:
            raise FlowError("Media Studio is already running four generations; wait for one to finish")
        tree = self.tree()
        from .studio_agent_video import reference_list, video_price
        kind = GENERATOR_KINDS[RUNS_AS[line["type"]]]
        from .studio_agent_3d import model_price
        extra = ({"price": video_price(choice, options, refs)} if kind == "VIDEO"
                 else {"price": model_price(choice, options, refs)} if kind == "3D" else {})
        asset = store.add(kind, spec["prompt"], choice["name"], choice["connection"], flow_folder(store, tree.name), mode=choice["mode"],
                          model_id=choice["id"], options=options, reference_names=[r["name"] for r in reference_list(refs)], **extra,
                          lineage={"source": "flow", "flow_id": flow_tree.flow_id(tree), "flow": tree.name,
                                   "node": line["node"], "key": key, "variant": variant,
                                   "reference_ids": [value for kind_, value in spec["references"] if kind_ == "asset"]})
        try:
            workers.start(asset, binding, options, refs)
        except Exception:
            store.update(dict(asset, status="failed", error="Job could not start; no automatic retry"))
            raise
        return asset["id"]

    def asset(self, identity):
        return library().assets.get(identity)

    def capacity(self):
        workers = jobs()
        return 0 if workers.closed else 4 - len(workers.active)

    def chosen(self, node, key):
        _, states = evaluate_tree(self.tree())
        state = states.get(node) or {}
        return state.get("chosen") if state.get("key") == key else None

    def stop(self, identity, person=True):
        jobs().stop(identity, remote=person)


def flow_folder(store, flow_name):
    """The Studio folder a flow's outputs go to, so they can be found again in the library."""
    name = ("Flow · " + flow_name)[:100]
    existing = next((f["id"] for f in store.folders.values() if f.get("name") == name), None)
    return existing or store.folder(name)["id"]


def start_run(tree, selection, owner, scopes=None):
    """Start the approved ``now`` lines of a selection. The caller has the user's consent. ``scopes``: each line's
    binding scope when the person approved it (``binding_scopes``); taken now when the start is the approval itself."""
    if scopes is None:
        scopes = binding_scopes(selection["now"])

    run = FlowRun(tree.name, selection["now"], StudioFlowHost(tree.name), later=selection["later"],
                  stops=selection["stops"], scopes=scopes)
    _runs[run.id] = {"run": run, "tree": tree.name, "owner": owner, "flow_id": flow_tree.flow_id(tree)}
    flow_binding.started(_runs[run.id]["flow_id"], run.id)
    run.tick()
    _after_tick(run)
    _dirty.add(tree.name)
    return run


def refusal(tree_name):
    """The binding refusal that stopped this flow's latest run, or "" (English: ``flow_approvals.step_error`` shows
    it). Found by the flow's id, so a flow of the same name in another document never shows it."""
    tree = bpy.data.node_groups.get(tree_name)
    if tree is None or tree.bl_idname != flow_nodes.TREE or not tree.angelo_flow_id:   # Read only: drawn here.
        return ""
    return flow_binding.refused(tree.angelo_flow_id)


start_run = _grant_guard.entry(start_run)


def run_for(run_id):
    record = _runs.get(run_id)
    return record["run"] if record else None


def active_runs(tree_name=None):
    return [r["run"] for r in _runs.values() if not r["run"].finished and (tree_name is None or r["tree"] == tree_name)]


def stop_run(run_id, person=True):
    """``person``: the person's Stop (a fal video is asked to cancel); otherwise only this run stops following.
    Returns whether a Stop was asked of a run not yet finished: its active steps may still settle after it, and a
    Stop asked again before they do (the person's, after an agent's that only stopped following) asks again."""
    run = run_for(run_id)
    if run and not run.finished:
        run.stop(person=person)
        _dirty.add(_runs[run_id]["tree"])
        return True
    return False


def _after_tick(run):
    """Record finished steps on their nodes: the key they ran with, and a valid choice; and a binding refusal."""
    record = _runs.get(run.id)
    if record:
        flow_binding.settled(record["flow_id"], run)
    tree = bpy.data.node_groups.get(run.flow_name)
    if tree is None:
        return
    flow = None
    for name, step in run.steps.items():
        if step["state"] != DONE or not step["key"]:
            continue
        try:
            flow = flow or evaluate_tree(tree)[0]
        except FlowError:
            return
        slot = step_slot(tree, flow, name)
        if slot is None:
            continue
        slot_set(slot, "last_key", step["key"])
        chosen = slot_get(slot, "chosen")
        if step["chosen"] and chosen != step["chosen"] and chosen not in step["assets"]:
            slot_set(slot, "chosen", step["chosen"])


# --- Timer -------------------------------------------------------------------

@edit_tool_hold.guarded(waiting=lambda: any(not record["run"].finished for record in _runs.values()))   # A run waits.
def pump():
    """Jobs, runs and the flows' evaluations, every ``PUMP_SECONDS``. A surface is redrawn when what it shows changed:
    a job's event (Media Studio and the chat follow their jobs here, flow or no flow), a run's step, an edit or a
    started or stopped run (``_dirty``), a finished split, an evaluation or a generation catalog that differs from
    the last, a flow gone; and at the refresh's pace while work is in progress (``_working``). Left alone it asks for nothing: a redraw at
    every refresh kept an idle chat drawing every 2 s, each time taking about 130 MB of graphics memory that Metal
    released a second later (an-blender53, 2026-11-16; ``test_native_flow_idle_redraw``,
    ``test_blender_idle_redraw``)."""
    global _last_refresh, _catalog_seen
    try:
        changed = False
        if jobs().pump():   # Its results landed (StudioJobs.pump notes it).
            _dirty.update(t.name for t in flow_trees())
            changed = True
        for record in list(_runs.values()):
            run = record["run"]
            if run.finished:
                continue
            if advance(run):   # A step that finished lands its output (flow_runner.advance); a start lands nothing.
                _after_tick(run)
                _dirty.add(record["tree"])
        # Before the refresh marks anything of its own (the recipes' sync below): what an edit, a run or a job asked.
        changed = changed or bool(_dirty)
        now = time.monotonic()
        trees = flow_trees()
        due = now - _last_refresh >= IDLE_REFRESH_SECONDS
        if trees:
            if due or _dirty & {tree.name for tree in recipe_trees()}:
                # A recipe may have changed: Subflow uses elsewhere need matching sockets and new states.
                for tree in trees:
                    if any(node.bl_idname == flow_tree.SUBFLOW_NODE for node in tree.nodes):
                        flow_tree.sync_subflows(tree)
                        _dirty.add(tree.name)
            for tree in trees:
                if flow_split_host.collect(tree, library(), flow_tree.flow_id(tree)):
                    _dirty.add(tree.name)
                    changed = True
        if due:
            catalog_now = _catalog()
            changed = changed or catalog_now != _catalog_seen
            _catalog_seen = catalog_now
        if _dirty or due:
            if trees:
                index = LibraryIndex(library().assets)
                for tree in trees:
                    if due or tree.name in _dirty:
                        before = _shown(_cache.get(tree.name))
                        entry = refresh(tree, index)
                        changed = changed or _shown(entry) != before
                        _prepare_previews(_visible_assets(entry, tree))
                        flow_split_host.start(tree, entry["states"], library())
            _last_refresh = now
        if _cache:
            live_trees = {t.name for t in trees}
            for name in [n for n in _cache if n not in live_trees]:
                _cache.pop(name, None)
                changed = True
        if changed or (due and _working()):
            _redraw()
    except Exception as error:  # A timer that raises is unregistered; keep flows alive.
        print("Angelo: Generation Flow update failed:", error)
    return PUMP_SECONDS


@bpy.app.handlers.persistent   # Every load, not only the first: Blender drops the others on load.
def _load_pre(*_):
    """A file load replaces Main: drop runs and caches that pointed into the old one."""
    for record in _runs.values():
        if not record["run"].finished:
            record["run"].stop(person=False)   # A video keeps going into the library; nothing is cancelled at fal.
    _runs.clear()
    flow_binding.clear()
    _cache.clear()
    flow_capture.clear()
    split_mod = sys.modules.get(__package__ + ".flow_split_host")
    if split_mod is not None:
        split_mod.clear()


_registered = globals().get("_registered", [None])   # The pump registered (kept across reload: the same namespace).


def register():   # Idempotent: a second register is nothing (Flow's node classes, handler and timer are once).
    if _registered[0] is not None:
        return
    flow_nodes.register()
    flow_capture.register()
    app_hooks.add_handler(bpy.app.handlers.load_pre, _load_pre)
    if not bpy.app.timers.is_registered(pump):   # Once: Blender would keep a second registration beside it.
        bpy.app.timers.register(pump, first_interval=PUMP_SECONDS, persistent=True)
    _registered[0] = pump


def unregister():   # Nothing before a register, or twice; the pump registered, even a reloaded module's earlier one.
    global _previews
    if _registered[0] is None:
        return
    registered, _registered[0] = _registered[0], None
    app_hooks.remove_timer(bpy.app.timers, registered)
    flow_capture.unregister()
    app_hooks.remove_handler(bpy.app.handlers.load_pre, _load_pre)
    _load_pre()
    if _previews is not None:
        bpy_previews.remove(_previews)
        _previews = None
    _preview_ids.clear()
    flow_nodes.unregister()
