# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo's own add-on registers everything in a window and nothing in a background Angelo child.

A background process started with ``ANGELO_HEADLESS=1`` (a worker Blender, ``worker_process``) may list
``angelo_agent`` in the person's preferences, so Blender enables it at startup; the add-on's early return keeps the full
add-on from running there. Without Blender: the add-on's ``register()``/``unregister()`` against stubbed modules.
Kept from ``test_native_headless_preferences.py`` (removed with the headless MCP child in 2.0.1) because the early
return still guards every worker.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).
import platform_env

import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
import angelo_agent  # noqa: E402
import angelo_agent.guard_work  # noqa: E402,F401  Keep one WorkItem type & atexit hook across patch.dict(sys.modules).


class Recorder:
    """Every module ``register()``/``unregister()`` reaches, recording each call (``name.function``)."""

    def __init__(self, calls, name):
        self._calls, self._name = calls, name

    def __getattr__(self, attribute):
        if attribute.startswith("__"):
            raise AttributeError(attribute)
        return lambda *arguments, **options: self._calls.append(self._name + "." + attribute)


class OwnAddonTests(unittest.TestCase):
    """Break-it HIGH (2026-10-23): a person's preferences list ``angelo_agent``, so Blender enables it at a background
    child's startup; the full add-on must not run there. The early return is inert in a window: pinned for every
    branch."""

    MODULES = ("qa_environment", "tls_distrust", "data_migration", "product_env", "state_migration", "console", "studio", "ui",
               "about_card", "app_notices", "font_watch", "job_ui", "edit_tool_status", "refused_saves", "prefs_reload",
               "pycache_retention",
               "settings_import_ui", "studio_assets_host", "asset_shelf_add", "chat_launcher", "chat_toggle",
               "media_shelf", "studio_toggle", "shelf_empty", "export_baked", "web_export_ui", "web_shader_ui",
               "engine_export_ui", "engine_link_ui", "game_physics_ui", "media_shelf_cover",
               "vrm_props", "vrm_ui", "extra_exports_ui",
               "shot_capture_ui", "codex_runtime", "session_rail_input", "timer_jobs", "layout_hold", "document_identity",
               "render_engines", "unreal_render_engine", "ai_render_card", "bake_maps_card", "render_region", "photo_drop", "library_ui", "magnific_ops", "model_catalog_sync",
               "tension_map", "flesh", "look_ui", "scatter_ui", "scatter_paint_ui", "foliage_ui", "detail_ui", "uv_checker", "uv_inspect", "retopology_ui", "skeleton_check_ui", "engine_suggest_ui", "director_select_through",
               "feedback_ui", "change_clock", "restored_document", "tool_specs", "write_turn", "fab_convert",
               "version_carry_over", "learn_ui", "learn_viewport_guide", "learn_guide_presets", "script_confinement_blender", "write_roots", "grant_hints", "markup_ui", "lasso_target_select", "rigging_ops",
               "hand_grab_ops", "hand_grab_ui", "shape_key_ops", "shape_key_ui", "cloth_refit_ops", "cloth_refit_ui",
               "cloth_multilayer_ops", "garment_draw_panel", "garment_fold_draw", "wrinkle_maps_ops",
               "garment_studio_ops", "garment_studio_ui", "poly_flow_extrude", "retopo_surface_draw",
               "ref_board_overlay", "char_precision_ui", "char_conform_ops", "char_conform_ui",
               "rig_transfer_joints_modal", "rig_transfer_ui", "volume_array_ui", "shelves_migrator_ui",
               "animator_pack_ui", "takes_ui", "light_mixer_ui",
               "ik_controls", "anim_layers_ui", "face_rig_ui", "loops_menu", "uv_layout_ui", "shape_cut_tool", "planning_ui", "context_folder_ui", "rules_ui",
               "splat_mesh", "collision_fit", "wrapped_ops", "wrapped_op_runner", "sky_ui", "light_ui", "light_place_tool", "anime_ui", "hair_ui",
               "bevel_edit_tool", "detail_insert_tool", "decal_ui", "helpers_ui", "pixel_art_ui", "preview_preparing", "fbx_textures",
               "headless_window", "headless_window_app", "headless_window_lock", "headless_window_busy",
               "headless_window_reveal", "desktop_linux",
               "linux_apps_menu", "motion_card", "motion_between_card", "motion_combo_card", "view3d_angelo_menu",
               "blockout_video_ui", "pbr_paint_ui", "mograph_fields_ui", "pro_scene_ui", "skin_voxel_ui",
               "v27_physics_ui", "v27_char_ui", "v30_fluids_ui", "v30_pipeline_ui", "agent_macro_ui", "server_offload_ui", "openpbr_ui", "studio_command_palette",
               "diagnostics_panel_ui", "arch_cad_ui", "game_dev_ui", "jewelry_ui", "model_import_ui", "places_card",
               "surface_effects_ui",
               "wrapped_op_seal")   # Unregister releases the wrapped operations' seal (AUD-PB-01).

    def run_add_on(self, background, environ):
        calls = []
        fake = SimpleNamespace(app=SimpleNamespace(background=background),
                               utils=SimpleNamespace(user_resource=lambda kind: "/config"))
        stubs = {name: Recorder(calls, name) for name in self.MODULES}
        stubs["product_env"].deprecated_in_use = lambda: []
        saved = dict(os.environ)
        with patch.dict(sys.modules, {"bpy": fake, "_console_angelo": None, "_console_angelo_genai": None,
                                      **{"angelo_agent." + name: stub for name, stub in stubs.items()}}), \
                platform_env.cleared(environ):
            missing = object()
            before = {name: getattr(angelo_agent, name, missing) for name in stubs}
            for name, stub in stubs.items():
                setattr(angelo_agent, name, stub)
            try:
                angelo_agent.register()
                registered = list(calls)
                del calls[:]
                angelo_agent.unregister()
            finally:
                for name, value in before.items():
                    if value is missing:
                        delattr(angelo_agent, name)
                    else:
                        setattr(angelo_agent, name, value)
        self.assertEqual(dict(os.environ), saved)
        return registered, list(calls)

    def test_a_window_registers_everything_whatever_the_variable_says(self):
        for environ in ({}, {"ANGELO_HEADLESS": "1"}):
            registered, unregistered = self.run_add_on(False, environ)
            for expected in ("tls_distrust.install", "timer_jobs.register", "layout_hold.register", "ui.register",
                             "write_roots.register", "document_identity.register",
                             "app_notices.register",
                             "job_ui.register", "edit_tool_status.register", "refused_saves.register",
                             "pycache_retention.schedule", "studio_assets_host.register",
                             "shelf_empty.register", "export_baked.register", "web_shader_ui.register",
                             "web_export_ui.register", "engine_export_ui.register",
                             "vrm_props.register", "vrm_ui.register", "extra_exports_ui.register",
                             "shot_capture_ui.register", "photo_drop.register", "tension_map.register", "flesh.register", "look_ui.register", "scatter_ui.register", "scatter_paint_ui.register", "foliage_ui.register", "detail_ui.register",
                             "uv_checker.register", "uv_inspect.register", "retopology_ui.register",
                             "skeleton_check_ui.register", "engine_suggest_ui.register",
                             "director_select_through.register", "fab_convert.register", "learn_ui.register",
                             "learn_viewport_guide.register", "learn_guide_presets.register",
                             "planning_ui.register", "rigging_ops.register", "ik_controls.register",
                             "context_folder_ui.register", "rules_ui.register", "helpers_ui.register",
                             "decal_ui.register", "anime_ui.register", "hand_grab_ui.register", "shape_key_ui.register",
                             "preview_preparing.register", "unreal_render_engine.register", "motion_card.register", "motion_between_card.register",
                             "motion_combo_card.register",
                             "version_carry_over.carry_over_on_startup", "wrapped_ops.registry",
                             "wrapped_op_runner.seal"):
                self.assertIn(expected, registered, environ)
            for expected in ("shelf_empty.unregister", "web_export_ui.unregister", "engine_export_ui.unregister",
                             "vrm_props.unregister", "vrm_ui.unregister", "extra_exports_ui.unregister",
                             "shot_capture_ui.unregister",
                             "ui.unregister", "write_roots.unregister", "refused_saves.unregister", "photo_drop.unregister",
                             "tension_map.unregister", "flesh.unregister", "look_ui.unregister", "scatter_ui.unregister", "scatter_paint_ui.unregister", "foliage_ui.unregister", "detail_ui.unregister", "uv_checker.unregister", "uv_inspect.unregister",
                             "retopology_ui.unregister", "edit_tool_status.unregister",
                             "skeleton_check_ui.unregister",
                             "codex_runtime.close_all", "layout_hold.unregister", "timer_jobs.unregister",
                             "engine_suggest_ui.unregister", "director_select_through.unregister",
                             "learn_ui.unregister", "planning_ui.unregister", "rigging_ops.unregister", "ik_controls.unregister",
                             "context_folder_ui.unregister", "rules_ui.unregister", "helpers_ui.unregister",
                             "decal_ui.unregister", "anime_ui.unregister", "hand_grab_ui.unregister",
                             "shape_key_ui.unregister", "preview_preparing.unregister", "unreal_render_engine.unregister", "motion_card.unregister",
                             "motion_between_card.unregister", "motion_combo_card.unregister", "app_notices.unregister"):
                self.assertIn(expected, unregistered, environ)

    def test_the_library_draws_before_the_preview_note(self):
        """preview_preparing reads the shapes the Library drew in the same frame, so the Library's draw handler is
        added first (handlers of one region run in the order they were added)."""
        registered, _unregistered = self.run_add_on(False, {})
        self.assertLess(registered.index("library_ui.register"), registered.index("preview_preparing.register"))

    def test_startup_migrations_precede_ui_registration(self):
        """The three startup migrations precede ui.register (stubbed here: only their order; the lease sweep they run
        before a rename is tested with the real migrations in ``test_native_version_carry_over``)."""
        registered, _unregistered = self.run_add_on(False, {})
        ui_at = registered.index("ui.register")
        for call in ("data_migration.migrate_on_startup", "version_carry_over.carry_over_on_startup",
                     "state_migration.migrate_on_startup"):
            self.assertLess(registered.index(call), ui_at)

    def test_a_background_process_without_the_variable_registers_normally(self):
        registered, unregistered = self.run_add_on(True, {"ANGELO_HEADLESS": "0"})
        self.assertIn("ui.register", registered)
        self.assertIn("ui.unregister", unregistered)

    def test_every_module_register_reaches_is_stubbed(self):
        """A module register() imports (eagerly or via deferred ``_mod_pair``) that this list misses runs for real
        against the stub bpy (VM CI 6d0728a: fab_convert read bpy.app.binary_path; R4s5: scatter_paint_ui)."""
        import ast
        tree = ast.parse((Path(angelo_agent.__file__)).read_text(encoding="utf-8"))
        functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                     and node.name in ("register", "unregister")]
        reached = {alias.name for function in functions for node in ast.walk(function)
                   if isinstance(node, ast.ImportFrom) and node.level == 1 and node.module is None
                   for alias in node.names}
        reached |= {node.args[0].value for function in functions for node in ast.walk(function)
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == "_mod_pair" and node.args
                    and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)}
        self.assertEqual(sorted(reached - set(self.MODULES)), [])

    def test_the_headless_child_registers_nothing(self):
        self.assertEqual(self.run_add_on(True, {"ANGELO_HEADLESS": "1"}), ([], []))


class RegistrationAttemptTests(unittest.TestCase):
    """SHOULD-3 (AUD-PB-01 r10): failed install, failed attribute restore during _uninstall, and inner rollback."""

    def setUp(self):
        from angelo_agent import registration_attempt as attempt
        self.addCleanup(attempt._stack.clear)
        self.addCleanup(attempt._real.clear)

    def test_failed_install_restores_patched_attributes_and_clears_stack(self):
        from angelo_agent import registration_attempt as attempt

        def real_register(cls):
            pass

        class GenericUI:
            @classmethod
            def append(cls, fn):
                pass

            @classmethod
            def prepend(cls, fn):
                pass

            @classmethod
            def remove(cls, fn):
                pass

        class FailPrependMeta(type):
            def __setattr__(cls, name, value):
                if name == "prepend":
                    raise RuntimeError("prepend unwritable")
                super().__setattr__(name, value)

        class LockedUI(GenericUI, metaclass=FailPrependMeta):
            @classmethod
            def append(cls, fn):
                pass

            @classmethod
            def prepend(cls, fn):
                pass

            @classmethod
            def remove(cls, fn):
                pass

        class Menu(LockedUI):
            pass

        orig_append = LockedUI.__dict__["append"]
        utils = SimpleNamespace(register_class=real_register)
        fake = SimpleNamespace(app=SimpleNamespace(handlers=SimpleNamespace()),
                               utils=utils, types=SimpleNamespace(Menu=Menu))
        with patch.dict(sys.modules, {"bpy": fake}):
            with self.assertRaisesRegex(RuntimeError, "prepend unwritable"):
                with attempt.recording([]):
                    pass
        self.assertIs(utils.register_class, real_register)
        self.assertIs(LockedUI.__dict__["append"], orig_append)
        self.assertEqual(attempt._stack, [])
        self.assertEqual(attempt._real, {})

    def test_uninstall_attribute_error_still_clears_stack_and_restores_other_patches(self):
        from angelo_agent import registration_attempt as attempt

        registered = []

        def real_register(cls):
            registered.append(cls)

        class StickyUtils:
            def __init__(self):
                self._writes = 0
                object.__setattr__(self, "register_class", real_register)

            def __setattr__(self, name, value):
                if name == "register_class":
                    self._writes += 1
                    if self._writes > 1:
                        raise RuntimeError("restore blocked")
                object.__setattr__(self, name, value)

        class FailPrependMeta(type):
            def __setattr__(cls, name, value):
                if name == "prepend":
                    raise RuntimeError("prepend unwritable")
                super().__setattr__(name, value)

        class LockedUI(metaclass=FailPrependMeta):
            @classmethod
            def append(cls, fn):
                pass

            @classmethod
            def prepend(cls, fn):
                pass

            @classmethod
            def remove(cls, fn):
                pass

        class Menu(LockedUI):
            pass

        orig_append = LockedUI.__dict__["append"]
        utils = StickyUtils()
        fake = SimpleNamespace(app=SimpleNamespace(handlers=SimpleNamespace()),
                               utils=utils, types=SimpleNamespace(Menu=Menu))
        with patch.dict(sys.modules, {"bpy": fake}):
            with self.assertRaises(RuntimeError):
                with attempt.recording([]):
                    pass
            self.assertEqual(attempt._stack, [], "_stack must be popped even when _uninstall raises")
            self.assertEqual(attempt._real, {})
            self.assertIs(LockedUI.__dict__["append"], orig_append)

            # SHOULD 4: stranded registrar proxy must delegate cleanly without IndexError.
            class Later:
                is_registered = False

            utils.register_class(Later)
            self.assertEqual(registered, [Later])

            # Even if a later recording wraps the stranded proxy, it records Later once, not twice.
            class FailOnceUtils:
                def __init__(self):
                    self._writes = 0
                    object.__setattr__(self, "register_class", real_register)

                def __setattr__(self, name, value):
                    if name == "register_class":
                        self._writes += 1
                        if self._writes == 2:
                            raise RuntimeError("restore blocked once")
                    object.__setattr__(self, name, value)

            once = FailOnceUtils()
            fake_once = SimpleNamespace(app=SimpleNamespace(handlers=SimpleNamespace()),
                                        utils=once, types=SimpleNamespace(Menu=Menu))
            with patch.dict(sys.modules, {"bpy": fake_once}):
                with self.assertRaises(RuntimeError):
                    with attempt.recording([]):
                        pass
                fake_once.types = SimpleNamespace()
                later = []
                with attempt.recording(later):
                    once.register_class(Later)
                recorded_classes = [entry[1] for entry in later if entry[0] == "class"]
                self.assertEqual(recorded_classes, [Later])

    def test_inner_rollback_restores_replaced_class_without_outer_recording_it(self):
        from angelo_agent import registration_attempt as attempt

        registry = {}

        class Operator:
            bl_rna = object()

            @classmethod
            def bl_rna_get_subclass_py(cls, identifier):
                return registry.get(identifier)

        def register_class(cls):
            key = attempt._rna_identifier(fake, cls)
            previous = registry.get(key)
            if previous is not None and previous is not cls:
                previous.is_registered = False
            cls.is_registered = True
            registry[key] = cls

        def unregister_class(cls):
            key = attempt._rna_identifier(fake, cls)
            cls.is_registered = False
            if registry.get(key) is cls:
                del registry[key]

        fake = SimpleNamespace(app=SimpleNamespace(handlers=SimpleNamespace(load_post=[])),
                               utils=SimpleNamespace(register_class=register_class, unregister_class=unregister_class),
                               types=SimpleNamespace(Operator=Operator))

        class Pre(Operator):
            bl_idname = "qa.pre"

        class Replacer(Operator):
            bl_idname = "qa.pre"

        class OuterOnly(Operator):
            bl_idname = "qa.outer"

        with patch.dict(sys.modules, {"bpy": fake}):
            register_class(Pre)
            outer, inner = [], []
            with attempt.recording(outer):
                fake.utils.register_class(OuterOnly)
                with attempt.recording(inner):
                    fake.utils.register_class(Replacer)
                attempt.undo_part_way("inner", None, inner)
                self.assertIs(registry.get("QA_OT_pre"), Pre)
                self.assertTrue(Pre.is_registered)
                self.assertFalse(Replacer.is_registered)
            attempt.undo_part_way("outer", None, outer)
            self.assertIs(registry.get("QA_OT_pre"), Pre)
            self.assertTrue(Pre.is_registered)
            self.assertFalse(Replacer.is_registered)
            self.assertFalse(OuterOnly.is_registered)
            self.assertEqual(attempt._stack, [])
            self.assertEqual(attempt._real, {})


if __name__ == "__main__":
    unittest.main()
