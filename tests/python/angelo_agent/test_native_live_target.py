# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""No held Blender window, scene or view layer is read after it is gone, and none resolves to the one that replaced it
(``live_target``).

Evidence: on Windows the C2 build (2026-10-25) faulted with NTSTATUS 0xC0000005 in ``document_scene.shown_scene``
(``executor.window.scene`` after an approved script replaced the document: test_blender_script_document_replaced)
and in ``BlenderExecutor.precondition`` (a load in test_blender_parallel_lead); macOS read the freed memory and went
on, so no macOS run can show it. Break-it SW-H-2: a window's address alone is no lifetime (a new window can take a
closed one's address). Here a held object is poisoned (any read of it fails the test), and the source scan finds held
windows, scenes and view layers in attributes of any name, dictionaries and deferred closures. test_blender_parallel
_scene_switch S14 frees real ones (a deleted scene and view layer, a load that may reuse the window's address).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import document_scene, live_target  # noqa: E402


def blender_type(name):
    """A stand-in whose type reads as Blender's own (``bpy.types.<name>``)."""
    return type(name, (), {"__module__": "bpy.types"})


Window, Scene, ViewLayer = (blender_type(kind) for kind in ("Window", "Scene", "ViewLayer"))


class Freed(AssertionError):
    pass


IDENTITY = {"as_pointer", "session_uid", "__dict__", "__class__"}


def poison(held):
    """From now on any read of ``held`` but its identity fails, a field it has (``.scene``, ``.screen``) included
    (break-it SW2-M-2: a ``__getattr__`` trap never ran for those)."""
    kind = type(held)

    def read(self, name):
        if name in IDENTITY or self is not held:
            return object.__getattribute__(self, name)
        raise Freed("freed %s read: .%s" % (kind.__name__, name))
    kind.__getattribute__ = read
    return held


_window_uids = iter(range(100, 10**6))


def window(pointer, screen, workspace=1, scene_uid=9, name="Layout"):
    """A window Blender made: a new struct, so a new session number (Window.session_uid), whatever its address."""
    held = Window()
    held.as_pointer, held.session_uid = (lambda: pointer), next(_window_uids)
    held.screen = SimpleNamespace(as_pointer=lambda: screen, name=name, show_fullscreen=name.endswith("-nonnormal"))
    held.workspace = SimpleNamespace(as_pointer=lambda: workspace)
    held.scene = SimpleNamespace(session_uid=scene_uid, name="Live")
    return held


class HeldWindowTests(unittest.TestCase):
    def setUp(self):
        self.manager = SimpleNamespace(windows=[], session_uid=40)
        handlers = SimpleNamespace(load_pre=[], load_post=[], persistent=lambda function: function)
        self.bpy = SimpleNamespace(context=SimpleNamespace(window_manager=self.manager),
                                   data=SimpleNamespace(scenes=[]), app=SimpleNamespace(handlers=handlers))
        patcher = mock.patch.dict(sys.modules, {"bpy": self.bpy})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(lambda: [delattr(kind, "__getattribute__") for kind in (Window, Scene, ViewLayer)
                                 if "__getattribute__" in kind.__dict__])

    def holder(self, value):
        holder = type("Holder", (), {"window": live_target.WindowAttribute()})()
        holder.window = value
        return holder

    def test_a_closed_window_reads_as_none_and_is_never_dereferenced(self):
        first = window(0xA0, 1)
        self.manager.windows.append(first)
        executor = self.holder(first)
        self.manager.windows.clear()   # Closed, or a load freed it.
        poison(first)
        self.assertIsNone(executor.window)
        self.assertIsNone(document_scene.shown_scene(executor))
        chat = SimpleNamespace(document=(1, 5))
        with mock.patch.object(document_scene, "scene_of", lambda chat: SimpleNamespace(name="Mine")):
            self.assertIsNone(document_scene.keep_shown(chat, executor, 5))   # Never executor.window.scene.

    def test_a_poisoned_object_fails_on_every_field(self):
        held = poison(window(0xA0, 1))
        for field in ("scene", "screen", "workspace", "view_layer"):
            with self.assertRaises(Freed, msg=field):
                getattr(held, field)
        self.assertEqual(held.as_pointer(), 0xA0)   # Its identity is all a holder keeps.

    def test_windows_are_read_on_the_main_thread_only(self):
        """Break-it SW2-H-2: a worker lane read Blender's windows."""
        import threading
        self.manager.windows.append(window(0xA0, 1))
        live, errors = live_target.window_ref(self.manager.windows[0]), []

        def lane():
            try:
                live()
            except RuntimeError as error:
                errors.append(str(error))
        thread = threading.Thread(target=lane)
        thread.start()
        thread.join()
        self.assertEqual(len(errors), 1, errors)
        source = (ADDON / "worker_routing.py").read_text(encoding="utf-8")
        self.assertIn("worker_dispatch.submit(controller, lambda: run(None), on_error)", source)

    def test_a_window_at_a_reused_address_is_another_window(self):
        """Break-it SW-H-2: window B takes closed A's address; a holder of A refuses, now and later."""
        self.manager.windows.append(window(0xA0, 1))
        executor = self.holder(self.manager.windows[0])
        self.manager.windows[:] = [window(0xA0, 2)]   # B: the same address, its own screen, the same workspace.
        self.assertIsNone(executor.window)
        self.manager.windows[:] = [window(0xA0, 1)]
        self.assertIsNone(executor.window)   # Expired stays expired.

    def test_a_load_ends_every_binding_made_before_it(self):
        self.manager.windows.append(window(0xA0, 1))
        executor = self.holder(self.manager.windows[0])
        self.manager.session_uid = 41   # A load replaced the window manager and every window: new structs, new numbers,
        self.manager.windows[:] = [window(0xA0, 1)]   # at the same address, the same screen, the same workspace.
        self.assertIsNone(executor.window)   # A session uid is never given twice: it stays expired.

    def test_a_load_that_keeps_the_window_still_ends_the_binding(self):
        """Load UI off: Blender keeps the wmWindow (same number) but renews the window manager: another document."""
        kept = window(0xA0, 1)
        self.manager.windows.append(kept)
        executor = self.holder(kept)
        self.manager.session_uid = 41
        self.assertIsNone(executor.window)

    def test_the_same_window_follows_its_workspace_and_a_maximized_area(self):
        held = window(0xA0, 1)
        self.manager.windows.append(held)
        executor = self.holder(held)
        for screen, workspace, name in ((3, 1, "Layout-nonnormal"), (1, 1, "Layout"), (5, 2, "Shading")):
            # Ctrl+Space and back; another workspace's screen: the same window struct shows another screen.
            held.screen = SimpleNamespace(as_pointer=lambda: screen, name=name, show_fullscreen=False)
            held.workspace = SimpleNamespace(as_pointer=lambda: workspace)
            self.assertIs(executor.window, held)
        self.assertEqual(document_scene.shown_scene(executor), 9)

    def test_a_maximized_window_closed_and_replaced_is_another_window(self):
        """Break-it SW2-H-3: a maximized screen is no evidence by itself; only its own "-nonnormal" pair is."""
        self.manager.windows.append(window(0xA0, 3, name="Layout-nonnormal"))
        executor = self.holder(self.manager.windows[0])
        self.manager.windows[:] = [window(0xA0, 7, name="Layout.001")]   # B: same address and workspace.
        self.assertIsNone(executor.window)

    def test_a_deleted_scene_reads_as_none_a_live_one_by_its_session_uid(self):
        holder = type("Holder", (), {"scene": live_target.SceneAttribute()})()
        held = Scene()
        held.session_uid = 7
        holder.scene = poison(held)
        self.assertIsNone(holder.scene)
        live = SimpleNamespace(session_uid=7)
        self.bpy.data.scenes.extend([SimpleNamespace(session_uid=3), live])
        self.assertIs(holder.scene, live)

    def test_anything_else_is_kept_as_it_is(self):
        stand_in, executor = SimpleNamespace(scene=None), self.holder(None)
        self.assertIsNone(executor.window)
        executor.window = stand_in   # A host test's window, a worker's remote window.
        self.assertIs(executor.window, stand_in)

    def test_view_layer_replacement_between_surveys_rejects_same_name_and_address(self):
        scene = Scene()
        scene.session_uid = 11
        original, replacement = ViewLayer(), ViewLayer()
        for layer, lifetime in ((original, "01"), (replacement, "02")):
            layer.id_data, layer.name, layer.angelo_lifetime = scene, "Layer", lifetime
            layer.as_pointer = lambda: 0xA0
        scene.view_layers = [original]
        self.bpy.data.scenes.append(scene)
        live = live_target.view_layer_ref(original)
        self.assertIs(live(), original)
        scene.view_layers[:] = [replacement]
        poison(original)
        self.assertIsNone(live())
        self.assertIs(live_target.view_layer_ref(replacement)(), replacement)

    def test_team_import_refuses_a_layer_replaced_by_the_preimage_update(self):
        import angelo_agent
        from angelo_agent import blender_asset_commit, scene_signature, team_library_import
        from angelo_agent.one_file_target import ImportTarget
        from angelo_agent.refusal_codes import refusal_code
        from angelo_agent.team_library_files import NotImported

        active = window(0xA0, 1)
        scene = active.scene
        original, replacement = ViewLayer(), ViewLayer()
        for layer, lifetime in ((original, "01"), (replacement, "02")):
            layer.id_data, layer.name, layer.angelo_lifetime = scene, "Layer", lifetime
        self.manager.windows.append(active)
        self.bpy.data.scenes.append(scene)
        context = self.bpy.context
        context.window, context.scene, context.workspace = active, scene, active.workspace
        context.view_layer = active.view_layer = original
        scene.view_layers = [original]
        context.temp_override = lambda **_: nullcontext()

        def replace_layer():
            context.view_layer = active.view_layer = replacement
            scene.view_layers[:] = [replacement]
            poison(original)

        update = original.update = mock.Mock(side_effect=replace_layer)
        ui = SimpleNamespace(document_key=lambda: (7, scene.session_uid))
        with mock.patch.object(angelo_agent, "ui", ui, create=True), \
             mock.patch.object(team_library_import, "bpy", self.bpy), \
             mock.patch.object(team_library_import, "_view3d", return_value=(None, None)), \
             mock.patch.object(team_library_import, "require_import_undo"), \
             mock.patch.object(team_library_import, "importer_available", return_value=True), \
             mock.patch.object(scene_signature, "scene_signature") as signature, \
             mock.patch.object(blender_asset_commit, "one_file") as transaction:
            target = ImportTarget(active, ui.document_key())
            with self.assertRaises(NotImported) as refusal:
                team_library_import.import_into_scene(target, "fixture.obj", {"format": "obj", "kind": "model"}, {})
        self.assertEqual(refusal_code(refusal.exception), "STALE_CONTEXT")
        update.assert_called_once_with()
        signature.assert_not_called()
        transaction.assert_not_called()

    def test_a_deleted_scene_ends_a_jobs_restore_without_an_error(self):
        """Break-it SW-M-1: a look's (and any job's) settings restore with its scene gone, and its slot comes back."""
        source = (ADDON / "view_render_restore.py").read_text(encoding="utf-8")
        self.assertIn("class LookSettings(Overrides):", source)
        self.assertNotIn("def restore(", source)
        settings = (ADDON / "job_settings.py").read_text(encoding="utf-8")
        self.assertIn("if (scene := self.scene) is not None:", settings)
        render = (ADDON / "view_render_runner.py").read_text(encoding="utf-8")
        self.assertIn("finally:   # The person's render slot comes back whatever the settings did", render)


# Kept for a reason stated here: everything else held must use live_target, a pointer or a worker's remote window.
HELD_FOR_A_REASON = {
    ("native_programs.py", "BlenderProgramBackend", "scene"):
        "read only after check_context matched the load generation, the live window's scene uid and view layer",
    ("native_programs.py", "BlenderProgramBackend", "view_layer"): "same: behind check_context",
    ("action_context.py", "StagedActionContext", "scene"): "the private stage scene, rebuilt at each resume",
    ("action_visibility.py", "BaseHidden", "view_layer"): "within one stage operation",
    ("chosen_tools_host.py", "_SceneSink", "scene"): "within one asset start call",
    ("helpers_scene.py", "MeshEditSession", "layer"): "within one synchronous helper execute call",
    ("program_transfers.py", "SettingsReplay", "scene"): "within one commit call, behind check_context",
    ("scatter_paint.py", "Stroke", "layer"): "integer layer index into self.layers, not a Blender ViewLayer",
    ("view_layer_exclusion.py", "LayerFlags", "view_layer"): "within one call",
    ("worker_material_swaps.py", "Swaps", "view_layer"): "within one merge call (worker_merge creates and uses it)",
    ("visibility_facts.py", "Pass", "_layer"): "within one read-back (script_after.attach)",
}
# Dictionary entries holding one only for the statement after it (a temp_override's keywords).
DICTIONARIES = {("character_compose.py", "override['window'] = window"),
                # The pills' modal holds its window's session number (``self.window = context.window.session_uid``),
                # never the window: the hover and pressed maps key a number to a number.
                ("asset_shelf_add.py", "_hover[over] = self.window"),
                ("asset_shelf_add.py", "_pressed[over] = self.window"),
                # Integer LLM token context window count, not a Blender Window.
                ("endpoint_catalog.py", "row['context_window'] = window"),
                # temp_override dict built by CardActions._context and consumed synchronously in the same call.
                ("pixel_art_ui.py", "override['view_layer'] = layer"),
                # An ID property of a made World, haze or moon, not a Python holder: Blender's own pointer, saved,
                # remapped by a scene copy and cleared when the scene goes (sky_system.OWNER).
                ("sky_system.py", "datablock[OWNER] = scene"),
                # temp_override keywords for the reorder that follows in the same call
                # (shape_key_tools._sort_keys_by_category).
                ("shape_key_tools.py", "override['scene'] = scene"),
                ("shape_key_tools.py", "override['view_layer'] = view_layer"),
                # temp_override keywords for learn_hair_guide invoked synchronously in the same call.
                ("hair_card.py", "override['window'] = window"),
                ("hair_card.py", "override['scene'] = scene"),
                ("hair_card.py", "override['view_layer'] = layer"),
                # temp_override keywords for stylized_hair_card invoked synchronously in anime_ui._open_hair_card.
                ("anime_ui.py", "inner['scene'] = scene"),
                ("anime_ui.py", "inner['view_layer'] = view_layer"),
                # temp_override dict built by animator_pack_ui._invoke_view3d_modal and consumed synchronously.
                ("animator_pack_ui.py", "override['window'] = window")}
# Closures over a window, scene or view layer that run within the call that made them (sort keys, draw and read
# helpers, an operator's own import): never deferred to a timer, a lane or a callback.
SYNCHRONOUS = {
    ("anim_markers.py", "transfer"), ("asset_shelf_add.py", "_clear_window"), ("asset_shelf_add.py", "click"),
    ("asset_shelf_add.py", "modal"), ("docking.py", "join_column"), ("flow_character_ui.py", "execute"),
    ("helpers_system.py", "line_up"),
    ("job_render_samples.py", "reader"), ("job_render_samples.py", "settings"), ("motion_facts.py", "after_edit"),
    ("motion_facts.py", "at_frames"), ("motion_facts.py", "_sample"),
    ("program_collection_guard.py", "live_collection_lookup"),
    ("program_collection_guard.py", "check_planned_collections"),
    ("program_collection_guard.py", "validate_planned_collections"),
    ("scene_binding.py", "implicit_targets"), ("scene_geometry.py", "_mesh"), ("scene_geometry.py", "uv_details"),
    ("scene_validation.py", "execute"),
    ("script_kit_support.py", "scene_support"), ("ui.py", "pump"), ("uv_layout_ui.py", "invoke"),
    ("view_motion.py", "execute"),
    ("visibility_facts.py", "staged"), ("window_tips.py", "_rows"), ("object_dependencies.py", "walk"),
    ("live_target.py", "window_ref"),
    ("node_edit_commit.py", "transfer_world"), ("parallel_sessions.py", "parts_merged"),   # Rollbacks within the call.
    ("live_target.py", "scene_ref"),
    ("live_target.py", "view_layer_ref"),
    ("providers_page_host.py", "_menu_event"),   # The menu's act runs within the event (providers_menu_input.event).
    ("providers_page_host.py", "_sheet_event"),   # The sheet's key/popover acts run within the event.
    ("scene_queries.py", "object_revision"),   # exact_fence.check runs it at once; the fence keeps results only.
    ("root_motion.py", "extract_root_motion"),   # keyed_snapshot.restore_after_rewrite calls its evaluate at once.
    ("cloth_refit_clipping.py", "detect_and_fix_clipping"),   # _run_rest_push runs synchronously within the call.
    ("cloth_refit_clipping.py", "_sweep_poses"),   # _eval_one runs synchronously within _sweep_poses.
    ("action_light_mixer_ops.py", "_exec_mixer_op"),   # _finish runs synchronously within _exec_mixer_op.
    ("deformable_solver_ops.py", "run_deformable_simulation"),   # _sync_frame_colliders runs synchronously in the frame loop.
    ("garment_flat_retopo_ops.py", "apply_garment_flat_retopo"),   # _get_guide/_get_retopo run synchronously in the call.
}
# Generators holding one in their frame, and why that is safe.
GENERATORS = {
    **{("docking.py", name): "resumed only by live_windows.deferred once it found the window live at its address"
       for name in ("join_column", "slice_column", "fill_rows", "transfer_strip", "collapse_chat", "relocate_chat")},
    ("director_layout.py", "build"): "resumed only by live_windows.deferred (director.py) once the window is live",
    ("director_layout.py", "restore"): "same: director.py's live_windows.deferred",
    ("action_operator_modes.py", "call_override"): "a context manager, within one call",
    ("change_feed.py", "collecting"): "a context manager, within one script run",
    ("native_programs.py", "preview_context"): "a context manager, within one call",
    ("live_view_draw.py", "hidden"): "a context manager, within one draw",
    ("job_animated_settings.py", "_sources"): "consumed at once by its caller",
    ("program_objects.py", "_scene_collections"): "consumed at once by its caller",
    ("bevel_edit_view.py", "_mode_context"): "a context manager, within one call",
    ("bevel_edit_view.py", "_mode_views"): "consumed at once by its caller (EditSession.restore)",
    ("helpers_files.py", "_walk"): "recursive LayerCollection walker consumed at once by its caller",
    ("photo_drop.py", "_in_drop"): "a context manager, within one drop call",
    ("program_context.py", "paired_fence"): "a context manager, within one synchronous fence span",
    ("decal_bake.py", "_settings"): "a context manager, within one bake call",
    ("pixel_art_bake.py", "_scene_settings"): "a context manager, within one bake call (bake_colour's with block: "
                                              "EXEC_DEFAULT bakes, nothing deferred)",
    ("decal_bake.py", "bake_steps"): "handed before its first yield to _Bake, which holds them by identity "
                                     "(live_target attributes); never read after",
    ("card_scene.py", "asking"): "a context manager within one card action; it keeps live_target.window_ref and "
                                 "deletes its argument before the yield",
    ("write_roots_scan.py", "_iter_output_file_nodes"): "consumed synchronously within one scene write-roots scan",
}
NAMES = {"window", "scene", "view_layer", "layer"}
FIELDS = {"window", "scene", "view_layer", "screen"}


def holds(value):
    """Whether ``value`` is (or is a tuple holding) a window, scene or view layer by a name that says so."""
    parts = value.elts if isinstance(value, ast.Tuple) else [value]
    return any(isinstance(part, ast.Name) and part.id in NAMES or isinstance(part, ast.Attribute)
               and part.attr in FIELDS for part in parts)


def declared(body):
    """The class attributes ``body`` declares through ``live_target``."""
    return {target.id for node in body if isinstance(node, ast.Assign)
            and any(kind in ast.unparse(node.value) for kind in ("WindowAttribute", "SceneAttribute",
                                                                  "ViewLayerAttribute"))
            for target in node.targets if isinstance(target, ast.Name)}


def scan(source, name="module.py"):
    """A heuristic, not a proof of completeness: (kind, file, owner, what) for each window, scene or view layer kept
    past its statement that it can see by name: a ``self`` attribute of any name, a dictionary entry, a free variable
    of a nested function or lambda (a direct alias included), or a generator's argument. A value reached through a
    call, a container or an attribute of another name is not seen (break-it SW2-M-1)."""
    found, tree = [], ast.parse(source)
    for cls in (node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)):
        kept = declared(cls.body)
        for node in ast.walk(cls):
            if not isinstance(node, ast.Assign):
                continue
            pairs = []
            for target in node.targets:
                if isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple):
                    pairs += zip(target.elts, node.value.elts)
                else:
                    pairs.append((target, node.value))
            for target, value in pairs:
                if (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == "self"
                        and target.attr not in kept and holds(value) and "as_pointer()" not in ast.unparse(value)
                        and "RemoteWindow" not in ast.unparse(value)):
                    found.append(("attribute", name, cls.name, target.attr))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Subscript) for t in node.targets) and holds(node.value):
            found.append(("dictionary", name, "", ast.unparse(node)[:80]))
    for function in (node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))):
        held = NAMES | aliases(function)
        if any(isinstance(node, (ast.Yield, ast.YieldFrom)) for node in own_nodes(function)):
            kept = sorted({a.arg for a in function.args.args + function.args.kwonlyargs} & held)
            if kept:   # A generator's frame holds its arguments across every yield.
                found.append(("generator", name, function.name, ",".join(kept)))
        for inner in ast.walk(function):
            if inner is function or not isinstance(inner, (ast.FunctionDef, ast.Lambda)):
                continue
            bound = {a.arg for a in inner.args.args + inner.args.kwonlyargs}
            bound |= {t.id for node in ast.walk(inner) if isinstance(node, ast.Assign) for target in node.targets
                      for t in (target.elts if isinstance(target, ast.Tuple) else [target]) if isinstance(t, ast.Name)}
            free = {n.id for n in ast.walk(inner) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
                    and n.id in held} - bound
            if free:
                found.append(("closure", name, function.name, ",".join(sorted(free))))
    return found


def own_nodes(function):
    """``function``'s own statements and expressions, not those of functions or lambdas nested in it."""
    stack = list(ast.iter_child_nodes(function))
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            continue
        yield node
        stack.extend(ast.iter_child_nodes(node))


def aliases(function):
    """Names ``function`` binds straight to a window, scene or view layer (``w = window``, ``s = context.scene``)."""
    return {target.id for node in own_nodes(function) if isinstance(node, ast.Assign) and holds(node.value)
            and not isinstance(node.value, ast.Tuple) for target in node.targets if isinstance(target, ast.Name)}


def addon_findings():
    return [finding for path in sorted(ADDON.rglob("*.py")) for finding in scan(path.read_text(encoding="utf-8"),
                                                                               path.name)]


class NoHeldObjectTests(unittest.TestCase):
    def test_the_scan_sees_its_known_blind_spots(self):
        """Break-it SW-M-2: an attribute of another name, a dictionary entry and a deferred closure are found."""
        source = '''
class Holder:
    def __init__(self, context, view_layer):
        self.target, self._layer = context.window, view_layer
        self.pointer = context.window.as_pointer()
def later(window, scene, cache):
    cache["w"] = window
    bpy.app.timers.register(lambda: frame(window))
    def finish(value):
        return place(scene, value)
    return finish
def aliased(window):
    shown = window
    bpy.app.timers.register(lambda: shown.scene)
def steps(window, kinds):
    yield 0.0
    window.workspace = kinds
def assigned_through(window):
    def step():
        window.workspace = 1
    return step
'''
        kinds = {(kind, owner, what) for kind, _, owner, what in scan(source)}
        self.assertEqual(kinds, {("attribute", "Holder", "target"), ("attribute", "Holder", "_layer"),
                                 ("dictionary", "", "cache['w'] = window"), ("closure", "later", "window"),
                                 ("closure", "later", "scene"), ("closure", "aliased", "shown"),
                                 ("generator", "steps", "window"), ("closure", "assigned_through", "window")})

    def test_every_held_window_scene_or_view_layer_goes_through_live_target(self):
        loose = [finding for finding in addon_findings()
                 if not (finding[0] == "attribute" and finding[1:] in HELD_FOR_A_REASON)
                 and not (finding[0] == "closure" and finding[1:3] in SYNCHRONOUS)
                 and not (finding[0] == "dictionary" and (finding[1], finding[3]) in DICTIONARIES)
                 and not (finding[0] == "generator" and finding[1:3] in GENERATORS)]
        self.assertEqual(loose, [], "hold these by identity: live_target (attributes, window_ref/scene_ref)")

    def test_the_reason_lists_name_only_what_exists(self):
        findings = addon_findings()
        attributes = {finding[1:] for finding in findings if finding[0] == "attribute"}
        closures = {finding[1:3] for finding in findings if finding[0] == "closure"}
        self.assertEqual(sorted(set(HELD_FOR_A_REASON) - attributes), [])
        self.assertEqual(sorted(SYNCHRONOUS - closures), [])
        generators = {finding[1:3] for finding in findings if finding[0] == "generator"}
        self.assertEqual(sorted(set(GENERATORS) - generators), [])

    def test_every_ticking_holder_declares_it(self):
        """The executor (an approved script may load mid-call), the program backend and a job (across ticks)."""
        for name, cls, attributes in (("blender_tools.py", "BlenderExecutor", {"window"}),
                                      ("native_programs.py", "BlenderProgramBackend", {"window"}),
                                      ("job_runners.py", "Runner", {"window", "scene"}),
                                      ("job_settings.py", "Overrides", {"scene"}),
                                      ("team_library_host.py", "TeamLibraryService", {"window"}),
                                      ("script_kit.py", "ScriptKit", {"_scene"}),
                                      ("script_prepare.py", "Prepared", {"_layer"})):
            tree = ast.parse((ADDON / name).read_text(encoding="utf-8"))
            body = next(node for node in ast.walk(tree) if isinstance(node, ast.ClassDef) and node.name == cls).body
            self.assertTrue(attributes <= declared(body), (name, cls))


if __name__ == "__main__":
    unittest.main()
