# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The UV editor's inspection overlay (doc/angelo/uv_inspect.rst), read from the sources and run on fakes.

No Blender here. Covered: the DNA struct and its versioning defaults, the RNA settings and read-only counts, the
overlay pass (nothing analysed or drawn while off, its shader registered, drawn under the UV edges), the editor
cache's key and worker, the free on editor close, Select Inspected and its menus, the Python module and its public
wrapper, the + menu row and its operator, the agent guide entry, and the catalogues. The analysis is pinned by
``GEO_uv_inspect_test.cc``; the app proves the overlay and counts (``test_blender_uv_inspect.py``).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import contextlib
import re
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
import angelo_agent  # noqa: E402
from angelo_agent import chat_destinations, feature_guide_scene  # noqa: E402
from test_native_select_through import function_bodies, untranslated  # noqa: E402


def fake_bpy():
    bpy = types.ModuleType("bpy")
    bpy.types = SimpleNamespace(Operator=object)
    bpy.props = types.ModuleType("bpy.props")
    bpy.utils = SimpleNamespace(register_class=lambda cls: None, unregister_class=lambda cls: None)
    bpy.app = SimpleNamespace(translations=SimpleNamespace(pgettext_iface=lambda text, context=None: text),
                              background=True)
    return {"bpy": bpy, "bpy.types": bpy.types, "bpy.props": bpy.props, "bpy.app": bpy.app}


with mock.patch.dict(sys.modules, fake_bpy()):
    from angelo_agent import uv_inspect  # noqa: E402
sys.modules["angelo_agent.uv_inspect"] = uv_inspect   # The import block's restore dropped it.

SOURCE = ROOT / "source/blender"
OVERLAY = SOURCE / "draw/engines/overlay"
UVEDIT = SOURCE / "editors/uvedit"
DNA_SIZES = {"char": 1, "float": 4, "int": 4}


def squash(text):
    return " ".join(text.split())


class NativeSources(unittest.TestCase):
    def test_dna_struct_is_8_byte_aligned_and_last_in_space_image(self):
        text = (SOURCE / "makesdna/DNA_space_types.h").read_text()
        body = re.search(r"struct SpaceImageUVInspect \{(.*?)\n\};", text, re.S).group(1)
        size = 0
        for kind, name, count in re.findall(r"^\s+(\w+) (\w+)(?:\[(\d+)\])? =", body, re.M):
            unit = 1 if kind == "eSpaceImageUVInspectFlag" else DNA_SIZES[kind]
            self.assertEqual(size % unit, 0, f"{name} is not aligned")
            size += unit * int(count or 1)
        self.assertEqual(size % 8, 0, "DNA needs the struct's size to be a multiple of 8")
        self.assertIn("enum eSpaceImageUVInspectFlag : char", text)
        space = text[text.index("struct SpaceImage {"):]
        self.assertIn("SpaceImageOverlay overlay;\n  SpaceImageUVInspect uv_inspect;\n};", space)
        # Every problem on and the overlay off by default.
        self.assertIn("SI_UV_INSPECT_OVERLAP | SI_UV_INSPECT_PADDING |", body)
        self.assertNotIn("SI_UV_INSPECT_SHOW", body)

    def test_versioning_gives_older_files_the_defaults(self):
        text = (SOURCE / "blenloader/intern/versioning_502.cc").read_text()
        helper = squash(function_bodies(text)["version_angelo_uv_inspect_defaults"])
        self.assertIn('DNA_struct_member_exists_with_alias( fd.filesdna.get(), "SpaceImage", "SpaceImageUVInspect", '
                      '"uv_inspect")', helper)
        self.assertIn("->uv_inspect = defaults;", helper)
        self.assertIn("SPACE_IMAGE", helper)
        main = text[text.index("void blo_do_versions_502("):]
        call = main.index("version_angelo_uv_inspect_defaults(*fd, *bmain);")
        self.assertGreater(call, main.rindex("if (!MAIN_VERSION_FILE_ATLEAST("), "not gated by a file version")

    def test_rna_settings_and_read_only_counts(self):
        rna = (SOURCE / "makesrna/intern/rna_space.cc").read_text()
        uv = rna[rna.index("static void rna_def_space_image_uv("):]
        uv = uv[:uv.index("\n}\n")]
        for name, bit in (("show_inspect", "SI_UV_INSPECT_SHOW"), ("inspect_overlap", "SI_UV_INSPECT_OVERLAP"),
                          ("inspect_padding", "SI_UV_INSPECT_PADDING"), ("inspect_flipped", "SI_UV_INSPECT_FLIPPED"),
                          ("inspect_bounds", "SI_UV_INSPECT_BOUNDS")):
            self.assertIn(f'"{name}", PROP_BOOLEAN', uv)
            self.assertIn(f'"uv_inspect.flag", {bit}', uv)
        for name, member in (("inspect_texture_size", "texture_size"), ("inspect_mips", "mips"),
                             ("inspect_opacity", "opacity")):
            self.assertIn(f'"{name}"', uv)
            self.assertIn(f'"uv_inspect.{member}"', uv)
        counts = ("faces", "islands", "stacked_islands", "overlap_faces", "padding_faces", "flipped_faces",
                  "bounds_faces", "overlap_islands", "padding_islands", "flipped_islands", "bounds_islands")
        for count in counts:
            self.assertIn(f'"inspect_{count}"', uv)
            self.assertIn(f'"rna_SpaceUVEditor_inspect_{count}_get"', uv)
            self.assertIn(f"RNA_UV_INSPECT_COUNT_GETTER({count})", rna)
        self.assertIn("RNA_def_property_clear_flag(prop, PROP_EDITABLE);\n    RNA_def_property_int_funcs", uv)
        self.assertIn("ed::uv_inspect::counts_for_space(", rna)
        # Counts read the cache; they never run an analysis from a getter.
        getters = rna[rna.index("rna_SpaceUVEditor_inspect_count("):rna.index("rna_SpaceUVEditor_inspect_is_current_get")]
        self.assertNotIn("uv_inspect::for_space(", getters)
        self.assertNotIn("inspect_objects(", getters)

    def test_overlay_does_nothing_while_off_and_draws_under_the_edges(self):
        text = (OVERLAY / "overlay_uv_inspect.hh").read_text()
        begin = text[text.index("void begin_sync("):text.index("void edit_object_sync(")]
        self.assertIn("SI_UV_INSPECT_SHOW", begin)
        self.assertIn("res.is_selection()", begin)
        self.assertNotIn("for_space(", begin)
        end = text[text.index("void end_sync("):text.index("void draw(")]
        self.assertLess(end.index("if (!enabled_) {\n      return;"), end.index("for_space("),
                        "off: no analysis is asked for")
        # A pending result reaches an idle editor through the cache's timer, not a 3D-only viewport flag.
        self.assertNotIn("DRW_viewport_request_redraw", end)
        self.assertIn("batch_generation_ != result->generation", end, "uploads once per result")
        self.assertIn('push_constant("show_mask"', end)
        instance = (OVERLAY / "overlay_instance.cc").read_text()
        v2d = instance[instance.index("void Instance::draw_v2d("):]
        self.assertLess(v2d.index("  uv_inspect.draw("), v2d.index("regular.mesh_uvs.draw(resources.overlay_output_fb"))
        # One per editor, not per layer: an in-front object joins the same analysis (two would thrash the cache).
        for call in ("  uv_inspect.begin_sync(", "  uv_inspect.edit_object_sync(", "  uv_inspect.end_sync("):
            self.assertIn(call, instance)
        self.assertNotIn("layer.uv_inspect", instance)
        self.assertIn("  UVInspect uv_inspect;", (OVERLAY / "overlay_instance.hh").read_text())
        self.assertIn("object_meshes_.contains(mesh_orig)", text, "objects sharing a mesh read it once")

    def test_shader_is_registered_and_lists_its_sources(self):
        infos = (OVERLAY / "shaders/infos/overlay_edit_mode_infos.hh").read_text()
        info = infos[infos.index("GPU_SHADER_CREATE_INFO(overlay_edit_uv_inspect)"):]
        info = info[:info.index("GPU_SHADER_CREATE_END()")]
        for line in ("VERTEX_IN(0, float2, au)", "VERTEX_IN(1, uint, flag)", "PUSH_CONSTANT(int, show_mask)",
                     "PUSH_CONSTANT(float, opacity)", "DO_STATIC_COMPILATION()"):
            self.assertIn(line, info)
        self.assertIn('StaticShader uv_inspect = {"overlay_edit_uv_inspect"};',
                      (OVERLAY / "overlay_private.hh").read_text())
        for cmake in (SOURCE / "draw/CMakeLists.txt", OVERLAY / "shaders/CMakeLists.txt"):
            for name in ("overlay_edit_uv_inspect_vert.glsl", "overlay_edit_uv_inspect_frag.glsl"):
                self.assertIn(name, cmake.read_text(), cmake)
        vert = (OVERLAY / "shaders/overlay_edit_uv_inspect_vert.glsl").read_text()
        # Bits in the analysis' order: overlap 1, padding 2, flipped 4, bounds 8 (UVInspectFlag).
        header = (SOURCE / "geometry/GEO_uv_inspect.hh").read_text()
        for name, value in (("OVERLAP", 0), ("PADDING", 1), ("FLIPPED", 2), ("BOUNDS", 3)):
            self.assertIn(f"UV_INSPECT_{name} = 1 << {value},", header)
            self.assertIn(f"(shown & {1 << value}u)", vert)
        dna = (SOURCE / "makesdna/DNA_space_types.h").read_text()
        for name, value in (("OVERLAP", 1), ("PADDING", 2), ("FLIPPED", 3), ("BOUNDS", 4)):
            self.assertIn(f"SI_UV_INSPECT_{name} = 1 << {value},", dna, "show_mask is the DNA flag >> 1")
        self.assertIn("(sima->uv_inspect.flag >> 1) & 0xF", (OVERLAY / "overlay_uv_inspect.hh").read_text())

    def test_cache_reanalyses_only_new_layouts_off_the_drawing_thread(self):
        text = (UVEDIT / "uvedit_inspect_cache.cc").read_text()
        self.assertIn("last_update_geometry", text)
        # Its key also holds the UV map and, without UV Sync Selection, the mesh selection updates.
        self.assertIn("object_key.uv_map = object_uv_map(", text)
        self.assertIn("key.select_updates = BKE_mesh_select_update_count();", text)
        update = (SOURCE / "blenkernel/intern/object_update.cc").read_text()
        body = function_bodies(update)["BKE_object_data_select_update"]
        self.assertIn("mesh_select_updates.fetch_add(1", body)
        # The worker's end is noticed on the main thread by a timer that publishes and redraws the image editors.
        poll = function_bodies(text)["worker_poll"]
        self.assertIn("collect_finished()", poll)
        self.assertIn("WM_main_add_notifier(NC_SPACE | ND_SPACE_IMAGE, nullptr);", poll)
        self.assertIn("BLI_timer_register(timer_id(sima),", text)
        self.assertIn("BLI_timer_unregister(timer_id(sima));", function_bodies(text)["free_space"])
        # Persistent, and re-registered whenever a worker runs: a file load that keeps the editor keeps it watched.
        ensure = function_bodies(text)["ensure_poll"]
        self.assertIn("WORKER_POLL_SECONDS,\n                       true);", ensure)
        self.assertIn("if (cache.job) {\n    ensure_poll(sima);", text)
        # Results belong to the open document: a kept editor drops the previous one's result, counts and worker.
        self.assertIn("key.document = current_document();", text)
        self.assertIn("finished->key.document == current_document()", collect_src := text[text.index("bool collect_finished()"):text.index("void publish(")])
        self.assertIn("cache.ready_key.document != key.document", function_bodies(text)["for_space"])
        self.assertIn("cache.ready_key.document != current_document()", function_bodies(text)["counts_for_space"])
        overlay = (OVERLAY / "overlay_uv_inspect.hh").read_text()
        self.assertNotIn("OB_MODE_EDIT", overlay[overlay.index("void begin_sync("):overlay.index("void edit_object_sync(")],
                         "outside Edit Mode the editor still asks, so its counts become current zeros")
        # No edit mesh: the empty result is made in the same frame, never an older layout's drawn meanwhile.
        self.assertIn("const bool now = wait || objects.is_empty();", function_bodies(text)["for_space"])
        # A cancelled analysis returns before any result array is read.
        analyse = function_bodies((UVEDIT / "uvedit_inspect.cc").read_text())["analyse"]
        self.assertLess(analyse.index("if (analysis.cancelled) {"), analyse.index("analysis.face_flags"))
        # One join owner; a newer key cancels without waiting; a cancelled result is never published.
        collect = text[text.index("bool collect_finished()"):text.index("void publish(")]
        self.assertIn("if (worker.joinable()) {", collect)
        self.assertIn("!finished->result->cancelled && !finished->cancel.load()", collect)
        self.assertIn("cache.job->cancel = true;", text)
        # Counts are read only, and only on the main thread.
        counts = function_bodies(text)["counts_for_space"]
        self.assertIn("BLI_thread_is_main()", counts)
        self.assertNotIn("collect_finished", counts)
        self.assertIn("cache.ready_key == cache.requested_key", counts)
        # The Too Close switch only chooses what is drawn: the gap is always measured.
        settings = function_bodies((UVEDIT / "uvedit_inspect.cc").read_text())["settings_from_space"]
        self.assertNotIn("SI_UV_INSPECT_PADDING", settings)
        self.assertIn("settings.editor_visibility = true;", settings)
        self.assertIn("job->hash == cache.ready_hash", text, "an unchanged layout is never analysed again")
        self.assertIn("std::thread([job_ptr]()", text)
        self.assertIn("G.moving && cache.last_read_ms > READ_BUDGET_WHILE_MOVING_MS", text)
        destructor = text[text.index("~SpaceCache()"):text.index("bool collect_finished()")]
        self.assertIn("worker.join();", destructor)
        worker = text[text.index("std::thread([job_ptr]()"):]
        worker = worker[:worker.index("});")]
        for forbidden in ("Object", "BMesh", "bm", "read_object", "DEG_"):
            self.assertNotIn(forbidden, worker, "the worker touches only its own snapshot")
        image = (SOURCE / "editors/space_image/space_image.cc").read_text()
        self.assertIn("ed::uv_inspect::free_space(*simage);", function_bodies(image)["image_free"])

    def test_select_operator_and_menus(self):
        ops = (UVEDIT / "uvedit_inspect_ops.cc").read_text()
        self.assertIn('ot->idname = "UV_OT_inspect_select";', ops)
        self.assertIn("ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO;", ops)
        self.assertIn("uvedit_face_visible_test(scene, efa)", ops, "only faces the editor shows are selected")
        self.assertIn("RNA_def_enum_flag(", ops)
        for kind in ("OVERLAP", "PADDING", "FLIPPED", "BOUNDS"):
            self.assertIn(f'"{kind}",', ops)
        self.assertIn("WM_operatortype_append(UV_OT_inspect_select);", (UVEDIT / "uvedit_ops.cc").read_text())
        select = (UVEDIT / "uvedit_select.cc").read_text()
        self.assertIn("void uvedit_select_faces_by_tag_multi(", select)
        ui = (ROOT / "scripts/startup/bl_ui/space_image.py").read_text()
        self.assertIn('layout.operator_menu_enum("uv.inspect_select", "type", text="Inspection")', ui)
        self.assertIn("    IMAGE_PT_overlay_uv_inspect,\n", ui)
        panel = ui[ui.index("class IMAGE_PT_overlay_uv_inspect("):ui.index("class IMAGE_PT_overlay_uv_edit_geometry(")]
        self.assertIn('bl_parent_id = "IMAGE_PT_overlay"', panel)
        self.assertIn('"uv.inspect_select"', panel)
        self.assertNotIn("bpy.ops", panel)

    def test_python_module_and_its_public_wrapper(self):
        bpy_cc = (SOURCE / "python/intern/bpy.cc").read_text()
        self.assertIn('PyModule_AddObject(mod, "_angelo_uv_inspect", BPY_angelo_uv_inspect_module());', bpy_cc)
        module = (SOURCE / "python/intern/bpy_angelo_uv_inspect.cc").read_text()
        for key in ("faces", "islands", "stacked_islands", "objects_without_uv_map", "gap_px", "overlap", "padding",
                    "flipped", "out_of_bounds", "milliseconds"):
            self.assertIn(f'"{key}"', module)
        self.assertIn("pyrna_struct_as_ptr(value, RNA_Object)", module)
        self.assertIn("BLI_thread_is_main()", module)
        self.assertLess(module.index("PySequence_Fast(py_tiles"), module.index("PySequence_Fast(py_objects"),
                        "tiles are converted before any object pointer is taken")
        # The materialized sequence holds the objects' wrappers until the native read has finished with them.
        self.assertLess(module.index("ed::uv_inspect::inspect_objects(objects, settings)"),
                        module.index("Py_DECREF(sequence);\n  return build_result("))
        cmake = (SOURCE / "python/intern/CMakeLists.txt").read_text()
        self.assertIn("bpy_angelo_uv_inspect.cc", cmake)
        wrapper = (ROOT / "scripts/modules/bpy_extras/uv_inspect.py").read_text()
        tree = ast.parse(wrapper)
        inspect_fn = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "inspect")
        keywords = [arg.arg for arg in inspect_fn.args.kwonlyargs]
        self.assertEqual(keywords, ["uv_map", "texture_size", "mips", "tiles", "include_hidden", "face_limit"])
        native_kwlist = re.search(r"kwlist\[\] = \{(.*?)nullptr\}", module, re.S).group(1)
        self.assertEqual(re.findall(r'"(\w+)"', native_kwlist), ["objects"] + keywords)


class FakeArea(SimpleNamespace):
    pass


def uv_area(width, height):
    space = SimpleNamespace(mode='UV', uv_editor=SimpleNamespace(show_inspect=False),
                            overlay=SimpleNamespace(show_overlays=False))
    return FakeArea(type='IMAGE_EDITOR', width=width, height=height, spaces=SimpleNamespace(active=space))


class AddonReach(unittest.TestCase):
    def setUp(self):
        self.in_director = False
        self.operator = uv_inspect.ANGELO_OT_uv_inspect.__new__(uv_inspect.ANGELO_OT_uv_inspect)
        self.reports = []
        self.operator.report = lambda kind, text: self.reports.append((kind, text))
        self.areas = []
        self.open_windows = {}
        self.messages = []
        test = self

        class Director(SimpleNamespace):
            def request_mode(self, window, mode, *, persist=True):
                self.requested.append((mode, persist))
                self._timer = "restoring"   # Director's own job runs until its restore finishes.
        self.director = Director(is_director=lambda _window: test.in_director, requested=[], _timer=None)
        # live_windows.deferred: the step gets the live window for the pointer, or None once it is gone.
        self.live_windows = SimpleNamespace(
            areas=lambda _window: self.areas,
            session=lambda value: value,
            deferred=lambda manager, pointer, step, **_kw: (lambda: step(self.open_windows.get(pointer))))
        controller = SimpleNamespace(emit=lambda kind, message: self.messages.append((kind, message)))
        self.ui = SimpleNamespace(get_controller=lambda: controller)
        self.dock_moving = False   # ui._layout_timer: a chat dock (Director's restore may start one) is moving.
        self.layout_after = SimpleNamespace(busy=lambda: self.director._timer is not None or self.dock_moving)

    def patched(self):
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.dict(sys.modules, {"angelo_agent.live_windows": self.live_windows,
                                                          "angelo_agent.director": self.director,
                                                          "angelo_agent.ui": self.ui,
                                                          "angelo_agent.layout_after": self.layout_after}))
        stack.enter_context(mock.patch.object(angelo_agent, "live_windows", self.live_windows, create=True))
        stack.enter_context(mock.patch.object(angelo_agent, "director", self.director, create=True))
        stack.enter_context(mock.patch.object(angelo_agent, "ui", self.ui, create=True))
        stack.enter_context(mock.patch.object(angelo_agent, "layout_after", self.layout_after, create=True))
        stack.enter_context(mock.patch.object(uv_inspect, "bpy", self.fake_bpy))
        return stack

    def run_with(self, workspaces=None, timers=None, window=None):
        window = window or SimpleNamespace(workspace=None, as_pointer=lambda: 7, session_uid=7)
        self.open_windows[7] = window
        context = SimpleNamespace(window=window, window_manager=SimpleNamespace())
        self.fake_bpy = SimpleNamespace(data=SimpleNamespace(workspaces={} if workspaces is None else workspaces),
                                        context=context,
                                        app=SimpleNamespace(timers=SimpleNamespace(
                                            register=lambda fn, first_interval=0.0: (timers if timers is not None else []).append(fn))))
        with self.patched():
            return self.operator.execute(context), window

    def test_turns_it_on_in_the_largest_uv_editor(self):
        small, large = uv_area(200, 200), uv_area(800, 600)
        image_view = uv_area(1600, 900)
        image_view.spaces.active.mode = 'VIEW'
        self.areas[:] = [small, large, image_view]
        result, _window = self.run_with()
        self.assertEqual(result, {'FINISHED'})
        self.assertTrue(large.spaces.active.uv_editor.show_inspect)
        self.assertTrue(large.spaces.active.overlay.show_overlays)
        self.assertFalse(small.spaces.active.uv_editor.show_inspect)
        self.assertFalse(image_view.spaces.active.uv_editor.show_inspect)

    def test_without_a_uv_editor_it_opens_uv_editing_once_the_switch_shows(self):
        workspace = SimpleNamespace(name="UV Editing")
        layout = SimpleNamespace(name="Layout")
        timers = []
        window = SimpleNamespace(workspace=layout, as_pointer=lambda: 7, session_uid=7)
        result, window = self.run_with({"UV Editing": workspace}, timers, window=window)
        self.assertEqual(result, {'FINISHED'})
        self.assertIs(window.workspace, layout, "the switch is asked for from the timer")
        self.assertEqual(len(timers), 1)
        step = timers[0]
        with self.patched():
            self.assertEqual(step(), uv_inspect.SWITCH_POLL)
            self.assertIs(window.workspace, workspace, "asked for once")
            # The switch is a queued notifier: the old screen is still shown, so it waits and does not ask again.
            window.workspace = layout
            self.assertEqual(step(), uv_inspect.SWITCH_POLL)
            self.assertIs(window.workspace, layout)
            window.workspace = workspace
            self.assertEqual(step(), uv_inspect.SWITCH_POLL, "no UV editor on screen yet")
            editor = uv_area(800, 600)
            self.areas.append(editor)
            self.assertIsNone(step())
            self.assertTrue(editor.spaces.active.uv_editor.show_inspect)
            self.assertEqual(self.messages, [])

    def test_a_closed_window_ends_it_and_a_missing_editor_is_said(self):
        workspace = SimpleNamespace(name="UV Editing")
        timers = []
        result, window = self.run_with({"UV Editing": workspace}, timers)
        self.assertEqual(result, {'FINISHED'})
        with self.patched():
            del self.open_windows[7]
            self.assertIsNone(timers[0]())
            self.assertEqual(self.messages, [], "a closed window is not a failure to report")
            self.open_windows[7] = window
            gives_up = self.live_windows.deferred(None, 7, uv_inspect.open_uv_editing("UV Editing", tries=3))
            self.assertEqual(gives_up(), uv_inspect.SWITCH_POLL)
            self.assertEqual(gives_up(), uv_inspect.SWITCH_POLL)
            self.assertIsNone(gives_up(), "the workspace never shows a UV editor")
        self.assertEqual(len(self.messages), 1)
        kind, message = self.messages[0]
        self.assertEqual((kind, message["role"]), ("message", "error"))
        self.assertEqual(message["text"], uv_inspect.UV_EDITOR_MISSING)

    def test_from_director_it_waits_for_the_restore_then_opens_uv_editing(self):
        """Director keeps its own workspace: the operator asks for Manual mode the way the mode menu does, without
        saving the startup preference, and asks for UV Editing only once the layout has settled
        (``layout_after.busy``): Director's restore job and the chat dock it may start both read the window's areas
        until they finish."""
        self.in_director = True
        workspace = SimpleNamespace(name="UV Editing")
        director_workspace = SimpleNamespace(name="Director")
        timers = []
        window = SimpleNamespace(workspace=director_workspace, as_pointer=lambda: 7, session_uid=7)
        result, window = self.run_with({"UV Editing": workspace}, timers, window=window)
        self.assertEqual(result, {'FINISHED'})
        self.assertEqual(self.director.requested, [("MANUAL", False)])
        self.assertIs(window.workspace, director_workspace, "no direct switch away from Director")
        step = timers[0]
        with self.patched():
            self.assertEqual(step(), uv_inspect.SWITCH_POLL)
            self.assertIs(window.workspace, director_workspace, "still in Director: wait")
            # Manual's workspace is set but the restore is still running: still wait.
            self.in_director = False
            manual = SimpleNamespace(name="Layout")
            window.workspace = manual
            self.assertEqual(step(), uv_inspect.SWITCH_POLL)
            self.assertIs(window.workspace, manual, "Director's restore still runs: no switch under it")
            # Director's job is done but the chat dock it started for Manual still moves areas: still wait.
            self.director._timer = None
            self.dock_moving = True
            self.assertEqual(step(), uv_inspect.SWITCH_POLL)
            self.assertIs(window.workspace, manual, "the chat dock still moves: no switch under it")
            self.dock_moving = False
            self.assertEqual(step(), uv_inspect.SWITCH_POLL)
            self.assertIs(window.workspace, workspace, "layout settled: UV Editing is asked for, once")

    def test_a_refused_mode_change_is_reported(self):
        self.in_director = True

        def refuse(window, mode, *, persist=True):
            raise RuntimeError(uv_inspect.Text("The workspace mode is already changing"))
        self.director.request_mode = refuse
        timers = []
        result, _window = self.run_with({"UV Editing": SimpleNamespace(name="UV Editing")}, timers)
        self.assertEqual(result, {'CANCELLED'})
        self.assertEqual(timers, [])
        self.assertEqual(self.reports[0][0], {'WARNING'})

    def test_without_either_it_says_what_to_open(self):
        result, _window = self.run_with()
        self.assertEqual(result, {'CANCELLED'})
        self.assertEqual(self.reports[0][0], {'WARNING'})

    def test_plus_menu_row_is_in_the_inspect_group(self):
        self.assertEqual(chat_destinations.PARENTS["uv_inspect"], chat_destinations.INSPECT_GROUP)
        source = (ROOT / "scripts/addons_core/angelo_agent/uv_inspect.py").read_text()
        self.assertIn("operator=ANGELO_OT_uv_inspect.bl_idname", source)
        self.assertIn('glyph == "uv_inspect"', (ROOT / "scripts/addons_core/angelo_agent/chat_add_menu.py").read_text())

    def test_agent_guide_teaches_the_read(self):
        entry = next(guide for guide in feature_guide_scene.SCENE_GUIDES if guide.id == "uv_inspect")
        self.assertEqual(entry.requires, ("angelo.uv_inspect",))
        self.assertEqual(entry.doc, "uv_inspect")
        self.assertIn("bpy_extras.uv_inspect.inspect(", entry.agent)
        code = entry.examples[0]["arguments"]["code"]
        self.assertIn("from bpy_extras import uv_inspect", code)
        ast.parse(code)
        self.assertTrue((ROOT / "doc/angelo/uv_inspect.rst").is_file())


class Catalogues(unittest.TestCase):
    def test_interface_text_is_in_every_catalogue(self):
        keys = []
        for node in ast.walk(ast.parse((ROOT / "scripts/addons_core/angelo_agent/uv_inspect.py").read_text())):
            if (isinstance(node, ast.Call) and getattr(node.func, "id", "") in {"n_", "rpt_", "iface_"}
                    and node.args and isinstance(node.args[0], ast.Constant)):
                keys.append(("", node.args[0].value))
        panel = (ROOT / "scripts/startup/bl_ui/space_image.py").read_text()
        panel = panel[panel.index("class IMAGE_PT_overlay_uv_inspect("):]
        panel = panel[:panel.index("\n\n\nclass ")]
        keys += [("", text) for text in re.findall(r'iface_\("([^"]+)"\)', panel)]
        keys += [("Operator", "UV Inspection")]
        # The native settings, counts, operator and panel text, listed for Angelo's catalogue in sources.EXTRA_MSGIDS.
        sys.path.insert(0, str(ROOT / "scripts/angelo"))
        from i18n import sources
        mine = {"source/blender/makesrna/intern/rna_space.cc", "source/blender/editors/uvedit/uvedit_inspect_ops.cc",
                "scripts/startup/bl_ui/space_image.py"}
        extra = [(context, msgid) for context, msgid, origin in sources.EXTRA_MSGIDS if origin in mine]
        self.assertGreater(len(extra), 30)
        for context, msgid in (("Operator", "Select Inspected"), ("", "Faces selected: %d"),
                               ("", "Gap: {pixels} px"), ("", "Inspect UVs")):
            self.assertIn((context, msgid), extra)
        # Every RNA name and description in the panel's struct definition is listed.
        rna = (SOURCE / "makesrna/intern/rna_space.cc").read_text()
        block = rna[rna.index("/* Angelo: UV inspection overlay"):rna.index('"Inspection Current",')]
        for text in re.findall(r'"([A-Z][^"]{3,})"', block):
            if not text.startswith(("rna_", "uv_inspect")):
                self.assertTrue(any(text in msgid for _, msgid in extra), text)
        keys += extra
        self.assertGreater(len(keys), 40)
        self.assertEqual(untranslated(tuple(sorted(set(keys)))), [])


if __name__ == "__main__":
    unittest.main()
