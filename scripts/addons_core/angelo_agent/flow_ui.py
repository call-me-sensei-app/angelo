# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Node Editor operators and sidebar for Generation Flows.

A manual run asks for consent in a dialog that lists every paid generation,
like Media Studio's Generate button: confirming it is the approval. Unticking
a step leaves out the steps after it; a review stop defers them. The agent's
runs use the chat approval card instead (``flow_tools``); both start the same
``flow_runner.FlowRun``.
"""

import json
import uuid

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, StringProperty
from bpy.types import Operator, Panel, PropertyGroup

from . import grant_guard  # noqa: E402  (only the person grants: grant_guard.grant)
from . import dialog_disclosure, flow_capture, flow_host, flow_nodes, flow_prices, flow_tree, text_layout
from .studio_state import MEDIA_KINDS
from .flow_approvals import STOP, price_text, step_cost, step_error, step_transfer
from .flow_setup import step_label
from .flow_graph import check_selection, connect_steps, connection_needs, plan, scope_nodes, select
from .flow_spec import FlowError
from .flow_pick_ui import ANGELO_OT_flow_pick_image, ANGELO_OT_flow_pick_image_file, _use_image  # noqa: F401
from .ui_text import iface_, n_, plural_, rpt_

_dialog = {}  # The open run dialog's plan and its one-time approval token, re-checked on confirm.
connect_notices = []  # Steps each "Connect a provider to generate" popup named, newest last: fixtures assert on them.
NEEDS_ACCOUNT = n_("Nothing ran. These steps need a connected generation account:")
LEFT_OUT = n_("Left out until a generation account is connected: {steps}")
REPLACED = n_("A newer Run Generation Flow replaced this review. Run the flow again to review it.")


def show_connect_notice(context, lines):
    """A run attempt that can't start for want of an account: say which steps, and offer AI Providers."""
    labels = [step_label(line["label"]) for line in lines]
    connect_notices.append(labels)
    del connect_notices[:-8]

    def draw(menu, _context):
        layout = menu.layout
        layout.label(text=iface_(NEEDS_ACCOUNT), translate=False)
        for label in labels[:6]:
            layout.label(text=label, icon='DOT', translate=False)
        layout.separator()
        layout.operator("angelo.flow_connect", text=iface_("Connect in AI Providers"), icon='PREFERENCES', translate=False)
    context.window_manager.popup_menu(draw, title=iface_("Connect a provider to generate"), icon='ERROR')


class ANGELO_OT_flow_connect(Operator):
    bl_description = "Open AI Providers to connect an image or 3D generation account"
    bl_idname = "angelo.flow_connect"
    bl_label = "Connect in AI Providers"
    bl_options = {'INTERNAL'}

    def execute(self, context):
        try:
            return bpy.ops.angelo.settings('INVOKE_DEFAULT')
        except RuntimeError as error:  # Preferences couldn't open; angelo.settings says why.
            self.report({'ERROR'}, str(error).partition(": ")[2] or str(error))
            return {'CANCELLED'}


def _shown(selection):
    """What a Flow Run dialog's draw showed for ``selection``: the steps run now (with their review stops) and after
    review, and the total."""
    return (tuple(sorted(l["node"] for l in selection["now"])), tuple(sorted(l["node"] for l in selection["later"])),
            tuple(sorted((node, bool(stop)) for node, stop in (selection.get("stops") or {}).items())),
            round(float(selection["total"] or 0.0), 6), bool(selection["unknown_prices"]))


def _tree(name):
    tree = bpy.data.node_groups.get(name)
    if tree is None or tree.bl_idname != flow_nodes.TREE:
        raise FlowError(rpt_("This Generation Flow no longer exists"))
    return tree


def _accounts():
    from .provider_registry import PROVIDER_NAMES, SPECS   # Two accounts may share a name and a model: say whose.
    return {(e["connection"], e["id"]): " · ".join(filter(None, (
        e["name"], PROVIDER_NAMES.get(SPECS.get(e.get("mode") or "", {}).get("provider"), ""), e["account"])))
            for kind in MEDIA_KINDS for e in flow_host.catalog_entries(kind)}


def build_plan(tree, window, scope, node):
    """Capture the scene inputs a run needs, then plan it. Shared by the dialog and the agent."""
    flow, _ = flow_host.evaluate_tree(tree)
    flow_capture.capture_inputs(tree, window, flow_capture.needed_captures(flow, scope_nodes(flow, scope, node or None)))
    flow, states = flow_host.evaluate_tree(tree)
    return flow, plan(flow, states, scope=scope, node=node or None, price=flow_prices.price, accounts=_accounts())


def _advance_take(tree, name):
    """Advance step ``name``'s take by one (a new paid generation of the same request); the node, or None."""
    if not name:
        return None
    node = tree.nodes.get(name)
    if node is None or not hasattr(node, "take"):
        raise FlowError(rpt_("There's no step named '{name}' to make again", name=name))
    node.take += 1
    return node


class _retaken:
    """Plan as if step ``name`` were made again, then put its take back: the dialog alone changes nothing."""

    def __init__(self, tree, name):
        self.tree, self.name, self.node = tree, name, None

    def __enter__(self):
        self.node = _advance_take(self.tree, self.name)

    def __exit__(self, *_):
        if self.node is not None:
            self.node.take -= 1


class ANGELO_FlowRunLine(PropertyGroup):
    node: StringProperty()
    label: StringProperty()
    detail: StringProperty()
    include: BoolProperty(name="Include", translation_context="Angelo", default=True)
    stop: BoolProperty(name="Stop for review", description="Pause after this step so you can choose a variant")


class ANGELO_OT_flow_run(Operator):
    bl_description = "Run this flow's stale or missing steps after you confirm every paid generation"
    bl_idname = "angelo.flow_run"
    bl_label = "Run Generation Flow"
    # Not REGISTER: Repeat Last and Repeat History re-ran execute with the last properties and no dialog, starting
    # paid generations, the steps the person unticked included (1.0.5 break-it review). A run starts only from the
    # dialog that showed it: invoke issues a one-time approval token, and execute starts nothing without it.
    bl_options = {'INTERNAL'}
    tree: StringProperty(options={'SKIP_SAVE'})
    approval: StringProperty(options={'SKIP_SAVE', 'HIDDEN'})
    node: StringProperty(options={'SKIP_SAVE'})
    scope: EnumProperty(items=[(s, s.title(), "") for s in ("ALL", "NODE", "DOWNSTREAM", "UPSTREAM")], options={'SKIP_SAVE'})
    exclude: StringProperty(options={'SKIP_SAVE', 'HIDDEN'})  # JSON list of steps to start unticked (Media Studio)
    # A step to make again (a new take of an unchanged request): planned as such, applied only once the run is approved,
    # so declining the dialog leaves the flow exactly as it was (Media Studio's Redo sheet).
    retake: StringProperty(options={'SKIP_SAVE', 'HIDDEN'})

    def consent_target(self, context):
        """The flow's selected nodes: a run of the selection reads them (the plan's digest is checked at execute too)."""
        tree = bpy.data.node_groups.get(self.tree)
        return sorted(node.name for node in tree.nodes if node.select) if tree is not None else None

    def invoke(self, context, event):
        try:
            tree = _tree(self.tree or context.space_data.edit_tree.name)
            self.tree = tree.name
            with _retaken(tree, self.retake):
                flow, run_plan = build_plan(tree, context.window, self.scope, self.node)
        except (FlowError, ValueError, RuntimeError, AttributeError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        needs_account = connect_steps(run_plan, connection_needs(flow, flow_host.catalog, connected=flow_host.connected_kinds()))
        lines = context.window_manager.angelo_flow_run_lines
        lines.clear()
        excluded = set(json.loads(self.exclude or "[]"))
        for line in run_plan["lines"]:
            if line["action"] != "GENERATE":
                continue
            item = lines.add()
            item.node, item.label = line["node"], step_label(line["label"])
            detail = iface_("{count} × {account} · {cost} · {reason}", count=line["count"], account=line["account"],
                            cost=step_cost(line), reason=line["reason"])
            item.detail = " · ".join((detail, *step_transfer(line)))   # Who receives its images (media_disclosure).
            item.stop = line["review"]
            item.include = line["node"] not in excluded
        if not lines:   # The shared rows are gone: an older dialog's review is void now (Codex r2 MUST 2).
            _dialog.clear()
        if not lines and needs_account:
            show_connect_notice(context, needs_account)
            return {'CANCELLED'}
        if not lines:
            blocked = [l for l in run_plan["lines"] if l["action"] == "BLOCKED"]
            self.report({'INFO'}, rpt_("Nothing to generate. {blocked}", blocked="; ".join(f"{l['node']}: {l['reason']}" for l in blocked[:3]))
                        if blocked else rpt_("Nothing to generate: every step in this run is up to date"))
            return {'CANCELLED'}
        self.approval = uuid.uuid4().hex
        _dialog.clear()
        _dialog.update(tree=tree.name, flow=flow, plan=run_plan, left_out=[step_label(line["label"]) for line in needs_account],
                       approval=self.approval, rows=tuple(item.node for item in lines),
                       # The bindings the dialog shows: a key replaced before Run must not bill another account.
                       scopes=flow_host.binding_scopes([l for l in run_plan["lines"] if l["action"] == "GENERATE"]))
        return context.window_manager.invoke_props_dialog(self, width=520, title=iface_("Run Generation Flow"),
                                                          confirm_text=iface_("Run"))

    def cancel(self, context):   # Escape: only this dialog's own review goes (Codex r2 NIT); a newer one stays.
        if self.approval and self.approval == _dialog.get("approval"):
            _dialog.clear()
            context.window_manager.angelo_flow_run_lines.clear()

    def _selection(self, context):
        lines = context.window_manager.angelo_flow_run_lines
        return select(_dialog["plan"], _dialog["flow"], excluded=[l.node for l in lines if not l.include],
                      stops={l.node: l.stop for l in lines})

    def draw(self, context):
        layout = self.layout
        lines = context.window_manager.angelo_flow_run_lines
        if (not self.approval or self.approval != _dialog.get("approval")
                or tuple(item.node for item in lines) != _dialog.get("rows")):
            # A newer Run Generation Flow replaced this review's plan or rows: it shows and certifies nothing.
            layout.label(text=iface_(REPLACED), icon='ERROR', translate=False)
            return
        selection = self._selection(context)
        now = {l["node"] for l in selection["now"]}
        later = {l["node"] for l in selection["later"]}
        # Run runs only after a pass that drew every account, cost and billing row whole, in a dialog its window can
        # hold (dialog_disclosure; 2.2.0 audit of F5final16: they were fixed-width labels, cut in longer translations,
        # beside Run). The steps' own rows are measured first, then drawn between the checkboxes.
        dialog = dialog_disclosure.Dialog('flow_run', 520)
        details = [dialog.add(item.detail if item.node in now else
                              iface_("{detail} (after review: next card)", detail=item.detail) if item.node in later else
                              iface_("{detail} (left out)", detail=item.detail)) for item in lines]
        dialog.extra(len(details))   # Each step's checkbox row...
        dialog.boxes(len(details))   # ...in its own box.
        left_out = dialog.add(iface_(LEFT_OUT, steps=", ".join(_dialog["left_out"][:6])), 'ERROR') \
            if _dialog.get("left_out") else None
        if left_out is not None:   # Its own box with the Connect button.
            dialog.extra(1)
            dialog.boxes(1)
        dialog.extra(0.5)   # The separator above the totals.
        total = price_text(selection["total"], selection["unknown_prices"], selection["now"])
        footer = [dialog.add(plural_(selection["count"], "Runs {count} paid generation now · {total}",
                                     "Runs {count} paid generations now · {total}", total=total), 'FUND'),
                  dialog.add(iface_("Billed to these API accounts, not a coding subscription. No automatic retries.")),
                  dialog.add(iface_("Unchanged steps are reused for free.")),
                  dialog.add(iface_(STOP))]   # What the person's Stop does and what may still be billed.
        offered = dialog.fit(context, layout)
        if self.approval and self.approval == _dialog.get("approval"):   # Only this dialog certifies its own plan.
            _dialog["offered"] = offered
            _dialog["shown"] = _shown(selection)
        if not offered:
            dialog.hint(layout)
            return
        for item, index in zip(lines, details):
            box = layout.box()
            row = box.row()
            row.prop(item, "include", text=item.label, translate=False)
            row.prop(item, "stop", text="Stop for review", toggle=True)
            dialog.line(box, index)
        if left_out is not None:
            box = layout.box()
            dialog.line(box, left_out)
            box.operator("angelo.flow_connect", text=iface_("Connect in AI Providers"), icon='PREFERENCES', translate=False)
        layout.separator()
        for index in footer:
            dialog.line(layout, index)

    def execute(self, context):
        if not self.approval or self.approval != _dialog.get("approval"):
            # Not the confirm of the dialog that showed the current plan (a repeat, a script, a dialog already used or
            # replaced by a newer one): nothing runs, and the newer dialog's plan and rows are left as they are.
            self.report({'WARNING'}, rpt_("Nothing ran. Run the flow again to review and confirm its generations"))
            return {'CANCELLED'}
        _dialog.pop("approval")
        if (not dialog_disclosure.still_fits(context, _dialog.get("offered"))
                or _dialog.get("shown") != _shown(self._selection(context))):
            # Its last draw couldn't show all it bills, or the choices changed after it did (disclosure_gate).
            context.window_manager.angelo_flow_run_lines.clear()
            self.report({'WARNING'}, rpt_(dialog_disclosure.WITHHELD))
            return {'CANCELLED'}
        retaken = None
        try:
            tree = _tree(self.tree)
            retaken = _advance_take(tree, self.retake)
            flow, current = build_plan(tree, context.window, self.scope, self.node)
            if current["digest"] != _dialog.get("plan", {}).get("digest"):
                raise FlowError(rpt_("The flow changed while this dialog was open; nothing ran. Run it again to review the new plan"))
            selection = self._selection(context)
            check_selection(selection)
        except (FlowError, ValueError, RuntimeError) as error:
            if retaken is not None:
                retaken.take -= 1   # Nothing ran: the step is as it was.
            self.report({'ERROR'}, str(error))
            _dialog.clear()
            return {'CANCELLED'}
        except BaseException:
            if retaken is not None:
                retaken.take -= 1
            raise
        finally:
            context.window_manager.angelo_flow_run_lines.clear()
        scopes = _dialog.get("scopes")
        _dialog.clear()
        try:
            run = flow_host.start_run(tree, selection, owner="ui", scopes=scopes)
        except BaseException:
            if retaken is not None:
                retaken.take -= 1   # The run never started: the request stays the one already made.
            raise
        if getattr(run, "refusal", ""):   # It stopped itself at once: say why, never that it started.
            if retaken is not None and not run.result()["generations_started"]:
                retaken.take -= 1   # Nothing started: the step is as it was.
            self.report({'WARNING'}, step_error(run.refusal))  # i18n: step_error translates Angelo's own refusal
            return {'FINISHED'}
        self.report({'INFO'}, plural_(selection["count"], "Started {count} generation", "Started {count} generations"))
        return {'FINISHED'}


class ANGELO_OT_flow_choose(Operator):
    bl_description = "Pass this output to the steps after it"
    bl_idname = "angelo.flow_choose"
    bl_label = "Choose Output"
    bl_options = {'UNDO', 'INTERNAL'}
    tree: StringProperty(options={'SKIP_SAVE'})
    node: StringProperty(options={'SKIP_SAVE'})
    asset_id: StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        try:
            choose(_tree(self.tree), self.node, self.asset_id)
        except FlowError as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        return {'FINISHED'}


def choose(tree, name, asset_id):
    """Set a generator step's chosen output (a Subflow's inner step: on that use only)."""
    flow_host.set_chosen(tree, name, asset_id)


class ANGELO_OT_flow_place(Operator):
    bl_description = "Import the chosen 3D output into the scene (undoable)"
    bl_idname = "angelo.flow_place"
    bl_label = "Place in Scene"
    bl_options = {'UNDO', 'INTERNAL'}
    tree: StringProperty(options={'SKIP_SAVE'})
    node: StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        from .studio_host import _import_model
        try:
            tree = _tree(self.tree)
            state = flow_host.refresh(tree)["states"].get(self.node) or {}
            asset = flow_host.library().assets.get(state.get("value") or "")
            if state.get("state") != "READY" or not asset:
                raise FlowError(rpt_("Run the Generate 3D step first; there's no chosen model to place"))
            path = flow_host.library().checked_file(asset, asset["files"][0])
            result = _import_model(context.window, path)
        except (FlowError, ValueError, RuntimeError, OSError) as error:
            self.report({'ERROR'}, str(error))
            return {'CANCELLED'}
        if not result.get("success"):
            self.report({'ERROR'}, result.get("error", rpt_("Nothing was imported")))
            return {'CANCELLED'}
        self.report({'INFO'}, plural_(result["object_count"], "Placed {count} object", "Placed {count} objects"))
        return {'FINISHED'}


class ANGELO_OT_flow_stop(Operator):
    bl_description = "Stop this flow's runs. Submitted provider work may still finish and be billed"
    bl_idname = "angelo.flow_stop"
    bl_label = "Stop Flow Runs"
    bl_options = {'INTERNAL'}
    tree: StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        for run in flow_host.active_runs(self.tree):
            flow_host.stop_run(run.id)
        return {'FINISHED'}


class ANGELO_OT_flow_new(Operator):
    bl_description = "Create a Generation Flow and show it in this Node Editor"
    bl_idname = "angelo.flow_new"
    bl_label = "New Generation Flow"
    bl_options = {'UNDO'}

    def execute(self, context):
        tree = bpy.data.node_groups.new("Generation Flow", flow_nodes.TREE)  # i18n: datablock name the agent and saved files refer to
        flow_tree.flow_id(tree)
        space = context.space_data
        if space and space.type == 'NODE_EDITOR':
            space.tree_type = flow_nodes.TREE
            space.node_tree = tree
        return {'FINISHED'}


class ANGELO_PT_flow(Panel):
    bl_space_type = 'NODE_EDITOR'
    bl_region_type = 'UI'
    bl_category = "Flow"
    bl_label = "Generation Flow"

    @classmethod
    def poll(cls, context):
        return getattr(context.space_data, "tree_type", "") == flow_nodes.TREE

    def draw(self, context):
        layout = self.layout
        tree = context.space_data.edit_tree
        if tree is None:
            layout.operator("angelo.flow_new", icon='ADD')
            return
        entry = flow_host._cache.get(tree.name)
        if entry and entry["error"]:
            layout.label(text=entry["error"], icon='ERROR')
        refused = flow_host.refusal(tree.name)
        if refused and not flow_host.active_runs(tree.name):   # Its last run's refusal, whole and wrapped.
            column = layout.column(align=True)
            width = max(24, int(context.region.width / (7 * context.preferences.system.ui_scale)))
            for index, text in enumerate(text_layout.label_rows(step_error(refused), width)):
                column.label(text=text, icon='ERROR' if index == 0 else 'BLANK1', translate=False)
        flow_nodes.connect_notice(layout, tree, width=max(16, int(context.region.width / (8 * context.preferences.system.ui_scale))))
        runs = flow_host.active_runs(tree.name)
        if runs:
            started = sum(len(s["assets"]) for run in runs for s in run.steps.values())
            layout.label(text=plural_(started, "Running · {count} generation started", "Running · {count} generations started"),
                         icon='SORTTIME', translate=False)
            layout.operator("angelo.flow_stop", icon='CANCEL').tree = tree.name
        op = layout.operator("angelo.flow_run", text="Run flow", icon='PLAY')
        op.tree, op.scope = tree.name, "ALL"
        layout.label(text="Unchanged steps are reused; you confirm every paid generation.")


CLASSES = (ANGELO_FlowRunLine, ANGELO_OT_flow_connect, ANGELO_OT_flow_run, ANGELO_OT_flow_choose, ANGELO_OT_flow_pick_image,
           ANGELO_OT_flow_pick_image_file, ANGELO_OT_flow_place, ANGELO_OT_flow_stop, ANGELO_OT_flow_new, ANGELO_PT_flow)


def register():
    from . import flow_character_ui, flow_drop, flow_recipe_ui
    flow_host.register()
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.angelo_flow_run_lines = CollectionProperty(type=ANGELO_FlowRunLine)
    flow_recipe_ui.register()
    flow_drop.register()
    flow_character_ui.register()


def unregister():
    from . import flow_character_ui, flow_drop, flow_recipe_ui
    flow_character_ui.unregister()
    flow_drop.unregister()
    flow_recipe_ui.unregister()
    del bpy.types.WindowManager.angelo_flow_run_lines
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    flow_host.unregister()
    _dialog.clear()


grant_guard.guard(ANGELO_OT_flow_run)   # Only the person's click grants (grant_guard).
