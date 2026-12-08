# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""FBX fixes to existing behaviour, without Blender (doc/angelo/fbx_io.rst and engine_preflight.rst):

* Angelo's own FBX imports choose the importer that reads the file: ASCII FBX and FBX older than 7.1 go to the
  native importer (the Python one refuses them);
* the engine preflight reads the exporter options it is given: no leaf-bone finding when leaf bones are off, no
  image-path finding with Strip Path, no one-take finding with a take per action, and a finding (with a
  typed fix) when a one-take profile cuts an animation at the scene's frame range;
* the re-import comparison pairs same-named objects without geometry by their place, not their name order.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import io
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import engine_rules  # noqa: E402
from angelo_agent.unity_link_assets import UNITY_FBX  # noqa: E402
from host_test_policy import environment_skip  # noqa: E402


def facts(objects=(), armatures=(), actions=(), images=(), frame_range=(1, 250)):
    return {"scene": {"unit_scale": 1.0, "unit_system": "METRIC", "frame_start": frame_range[0],
                      "frame_end": frame_range[1]},
            "exported": [o["name"] for o in objects], "objects": list(objects), "armatures": list(armatures),
            "actions": list(actions), "images": list(images), "influences": []}


def obj(name, kind="MESH", **fields):
    return dict({"name": name, "type": kind, "data": name + "Data", "parent": None, "hidden": False,
                 "rotation_deg": [0.0, 0.0, 0.0], "scale": [1.0, 1.0, 1.0], "constraints": [],
                 "bone_constraints": [], "animated": False, "actions": [], "modifiers": [],
                 "faces": None, "geometry_key": None, "link_safe": True, "apply_scale_safe": True,
                 "empty_display": None, "path_properties": [], "play_range": None}, **fields)


def codes(scene, target, fmt, options):
    return {finding["code"] for finding in engine_rules.evaluate(scene, target, fmt, options)}


class ImportRouteTests(unittest.TestCase):
    def write(self, data):
        handle = tempfile.NamedTemporaryFile(suffix=".fbx", delete=False)
        handle.write(data)
        handle.close()
        self.addCleanup(Path(handle.name).unlink)
        return handle.name

    def test_ascii_and_old_binary_fbx_go_to_the_native_importer(self):
        from angelo_agent import fbx_import
        magic = b"Kaydara FBX Binary  \x00\x1a\x00"
        cases = {self.write(magic + struct.pack("<I", 7400) + b"\0" * 64): "PYTHON",
                 self.write(magic + struct.pack("<I", 7500) + b"\0" * 64): "PYTHON",
                 self.write(magic + struct.pack("<I", 6100) + b"\0" * 64): "NATIVE",
                 self.write(magic + struct.pack("<I", 5000) + b"\0" * 64): "NATIVE",
                 self.write(magic[:-1] + b"\1" + struct.pack(">I", 7500)): "NATIVE",
                 self.write(b"; FBX 7.3.0 project file\nFBXHeaderExtension:  {\n}\n"): "NATIVE",
                 self.write(b"\xef\xbb\xbf\n\t;FBX 6.1.0 project file\nObjects: {}\n"): "NATIVE",
                 self.write(b"not an fbx at all"): "PYTHON"}   # The importer says what it is.
        for path, wanted in cases.items():
            self.assertEqual(fbx_import.importer_for(path), wanted, path)

    def test_header_version_comes_from_the_first_version_comment(self):
        from angelo_agent import fbx_import

        leading = b'\n ' * 3000 + b';\tFBX\t7.6.0 project file\n'
        handle = self.write(leading + b'Objects: {}\n')
        self.assertEqual(fbx_import.header_version(handle), ('ascii', 7600))
        self.assertEqual(fbx_import.header_version(self.write(b'Text: "FBXHeaderExtension:"')), (None, None))

    def test_policy_is_required(self):
        from angelo_agent import fbx_import

        with self.assertRaises(TypeError):
            fbx_import.import_fbx("model.fbx")

    def test_both_operators_receive_the_policy_root_and_their_options(self):
        from angelo_agent import fbx_import

        native = mock.Mock(return_value={"FINISHED"})
        python = mock.Mock(return_value={"FINISHED"})
        enable = mock.Mock()
        bpy = SimpleNamespace(types=SimpleNamespace(), ops=SimpleNamespace(
            wm=SimpleNamespace(fbx_import=native), import_scene=SimpleNamespace(fbx=python)))
        with mock.patch.dict(sys.modules, bpy=bpy, addon_utils=SimpleNamespace(enable=enable)):
            ascii_path = self.write(b"; FBX 6.1.0 project file\nFBXHeaderExtension: {}\n")
            self.assertEqual(fbx_import.import_fbx(Path(ascii_path), "EMBEDDED"), {"FINISHED"})
            native.assert_called_once_with(filepath=ascii_path, angelo_texture_access="EMBEDDED",
                                           angelo_texture_root="")
            enable.assert_not_called()

            header = b"Kaydara FBX Binary  \x00\x1a\x00"
            binary_path = self.write(header + struct.pack("<I", 7500))
            root = Path(binary_path).parent
            fbx_import.import_fbx(binary_path, "FOLDER", root=root, use_image_search=False)
            python.assert_called_once_with(filepath=binary_path, angelo_texture_access="FOLDER",
                                           angelo_texture_root=str(root), use_image_search=False)
            enable.assert_called_once_with("io_scene_fbx", default_set=False, persistent=False)

            with mock.patch.object(fbx_import, "importer_for", side_effect=AssertionError("Unexpected header read")):
                fbx_import.import_fbx(binary_path, "REFERENCES", importer="NATIVE", bone_orientation="NODE")
                native.assert_called_with(filepath=binary_path, angelo_texture_access="REFERENCES",
                                          angelo_texture_root="", bone_orientation="NODE")
                fbx_import.import_fbx(ascii_path, "ALL", importer="PYTHON", use_anim=False)
                python.assert_called_with(filepath=ascii_path, angelo_texture_access="ALL",
                                          angelo_texture_root="", use_anim=False)

    def test_angelo_callers_choose_their_texture_policy(self):
        addon = ROOT / "scripts/addons_core/angelo_agent"
        sources = {"engine_link_import.py": ["FOLDER"], "team_library_import.py": ["EMBEDDED"],
                   "fab_convert_child.py": ["FOLDER"], "engine_reimport.py": ["REFERENCES", "REFERENCES"]}
        options = {}
        for name, policies in sources.items():
            source = (addon / name).read_text(encoding="utf-8")
            self.assertNotIn("import_scene.fbx(", source, name)
            self.assertNotIn("wm.fbx_import(", source, name)
            calls = [call for call in ast.walk(ast.parse(source)) if isinstance(call, ast.Call)
                     and (getattr(call.func, "id", None) or getattr(call.func, "attr", None)) == "import_fbx"]
            options[name] = [
                {key.arg: ast.unparse(key.value) for key in call.keywords if key.arg is not None} for call in calls
            ]
            self.assertCountEqual([ast.literal_eval(call["textures"]) for call in options[name]], policies)
        self.assertEqual(options["fab_convert_child.py"][0]["root"], "folder")
        # The file opened is engine_link_import.source_file's (resolved): test_blender_fbx_texture_access imports
        # through an in-project folder link with both importers.
        self.assertEqual((options["engine_link_import.py"][0]["root"], options["engine_link_import.py"][0]["base"],
                          options["engine_link_import.py"][0]["identity"]),
                         ("folder", "folder", "identity"))   # A held copy: the checked folder, its base and identity.
        functions = {node.name: ast.unparse(node) for node in ast.walk(ast.parse(
            (addon / "engine_link_import.py").read_text(encoding="utf-8"))) if isinstance(node, ast.FunctionDef)}
        # Open checks the asset again (by identity, on the timed path) and reads only the checked FBX source.
        self.assertIn("source, checked = recheck(asset)", functions["working_file"])
        self.assertIn("source_file(asset)", functions["_checked"])   # The FBX source: the held folder's.
        self.assertIn("held.folder_holding(folder, Path(source).name, info)", functions["_checked"])   # One handle.
        self.assertIn("held.held_copy(source, checked, private)", functions["working_file"])
        self.assertIn("import_file(copy, asset.kind, base=str(checked.folder), identity=identity)",
                      functions["working_file"])
        body = functions["working_file"]   # The folder checked again before the document is replaced.
        self.assertLess(body.index("held.verify_folder(checked)"), body.index("bpy.ops.wm.read_homefile("))
        self.assertCountEqual(
            [(ast.literal_eval(call["importer"]), ast.literal_eval(call.get("bone_orientation", "None")))
             for call in options["engine_reimport.py"]],
            [("NATIVE", "NODE"), ("PYTHON", None)],
        )
        attachment = (addon / "attachment_import.py").read_text(encoding="utf-8")
        self.assertIn("return team_library_import.import_into_scene(", attachment)
        self.assertNotIn("import_scene.fbx(", attachment)
        self.assertNotIn("wm.fbx_import(", attachment)

    def test_native_diffuse_alpha_probe_requires_an_image(self):
        # The runtime fixture checks the node graph. With no image, an uninitialized lock can
        # happen to be null, so also pin the guard independently of the compiler's stack behavior.
        path = ROOT / "source/blender/io/fbx/importer/fbx_import_material.cc"
        texture = path.read_text(encoding="utf-8").split("static void add_image_texture(", 1)[1]
        texture = texture.split("static void add_image_textures(", 1)[0]
        self.assertRegex(texture, r'if \(image != nullptr && STREQ\(socket_name, "Base Color"\) &&\s*'
                                   r'!done_bsdf_inputs\.contains\("Alpha"\)\)\s*\{[^{}]*BKE_image_acquire_ibuf\(image')


class FolderMountTests(unittest.TestCase):
    def statx(self, result, mask, mount_id):
        def query(descriptor, path, flags, request, buffer):
            self.assertEqual((descriptor, path, flags, request), (37, b"", 0x1000, 0x1000))
            # Write at the Linux UAPI offsets to check the ctypes layout as well as the fallback.
            data = memoryview(buffer._obj)
            self.assertEqual(data.nbytes, 256)
            struct.pack_into("=I", data, 0x00, mask)
            struct.pack_into("=Q", data, 0x90, mount_id)
            return result

        return query

    def test_linux_statx_supplies_mount_id_without_procfs(self):
        from angelo_agent import fbx_textures

        mount_id = (1 << 34) + 19
        statx = self.statx(0, 0x1000, mount_id)
        with (mock.patch.object(fbx_textures, "sys", SimpleNamespace(platform="linux")),
              mock.patch.object(fbx_textures, "_linux_statx", return_value=statx, create=True),
              mock.patch.object(fbx_textures, "open", side_effect=FileNotFoundError, create=True) as fdinfo):
            self.assertEqual(fbx_textures._mount_identity(37), mount_id)
            fdinfo.assert_not_called()

    def test_linux_uses_fdinfo_when_statx_cannot_supply_a_mount_id(self):
        from angelo_agent import fbx_textures

        cases = {"missing symbol": None, "failed call": self.statx(-1, 0x1000, 83),
                 "missing mask bit": self.statx(0, 0, 83)}
        for case, statx in cases.items():
            with (self.subTest(case=case),
                  mock.patch.object(fbx_textures, "sys", SimpleNamespace(platform="linux")),
                  mock.patch.object(fbx_textures, "_linux_statx", return_value=statx, create=True),
                  mock.patch.object(fbx_textures, "open", return_value=io.BytesIO(b"pos:\t0\nmnt_id:\t211\n"),
                                    create=True) as fdinfo):
                self.assertEqual(fbx_textures._mount_identity(37), 211)
                fdinfo.assert_called_once_with("/proc/self/fdinfo/37", "rb")

    def test_linux_mount_identity_requires_metadata(self):
        from angelo_agent import fbx_textures

        with (mock.patch.object(fbx_textures, "sys", SimpleNamespace(platform="linux")),
              mock.patch.object(fbx_textures, "_linux_statx", return_value=None, create=True),
              mock.patch.object(fbx_textures, "open", return_value=io.BytesIO(b"pos:\t0\n"), create=True)):
            with self.assertRaises(OSError):
                fbx_textures._mount_identity(37)

    def test_native_linux_fdinfo_fallback_is_outside_the_statx_guard(self):
        path = ROOT / "source/blender/io/fbx/importer/fbx_import_texture_folder.cc"
        source = path.read_text(encoding="utf-8")
        function = source.split("static std::optional<uint64_t> mount_identity(", 1)[1].split("\n}\n", 1)[0]
        linux = function.split("#  ifdef __linux__", 1)[1].split("#  else", 1)[0]
        statx, fdinfo = linux.split("#    endif", 1)
        self.assertIn("defined(STATX_MNT_ID) && defined(AT_EMPTY_PATH)", statx)
        self.assertRegex(statx, r'if \(statx\(fd, "", AT_EMPTY_PATH, STATX_MNT_ID, &info\) == 0 &&\s*'
                                r'\(info\.stx_mask & STATX_MNT_ID\)\) \{\s*return info\.stx_mnt_id;\s*\}\s*$')
        self.assertIn('"/proc/self/fdinfo/%d", fd', fdinfo)
        self.assertRegex(fdinfo, r'if \(std::sscanf\(line, "mnt_id: %" SCNu64, &id\) == 1\) \{\s*return id;')
        self.assertIn("return std::nullopt;", function)


WINDOWS_HANDLES = environment_skip("Windows holds the folder through its handle API")


class HeldFolderTests(unittest.TestCase):
    """The FOLDER policy holds the download folder before reading a texture the FBX names. The Fab converter's macOS
    sandbox lets it look up the folders above that one but not open them, so a walk that opens each ancestor held
    nothing there and every texture the FBX names was left out (2.2.0 candidate, test_blender_fab_formats' Vine FBX
    on macOS). macOS opens the folder in one lookup that refuses a link anywhere in it instead."""

    def setUp(self):
        import os
        self.os = os
        # Resolved: macOS keeps temporary folders under /var, a link the one-lookup open refuses.
        self.top = Path(tempfile.mkdtemp(prefix="angelo-held-folder-")).resolve()
        self.addCleanup(__import__("shutil").rmtree, self.top, True)
        self.root = self.top / "fab" / "cache" / "02" / "download"
        (self.root / "maps").mkdir(parents=True)
        (self.root / "Vine_LOD0.fbx").write_bytes(b"model")
        (self.root / "vine_BaseColor.png").write_bytes(b"colour")
        (self.root / "maps" / "vine_Mask.png").write_bytes(b"mask")

    def sandboxed(self):
        """os.open as the Fab converter's macOS profile answers it (fab_convert.py): "/" and the folder's own tree open;
        every folder between them can be looked up but not opened, by path or relative to a descriptor."""
        os = self.os
        real_open, opened = os.open, {}
        protected = {str(folder) for folder in self.root.parents} - {os.sep}

        def guarded_open(path, flags, mode=0o777, *, dir_fd=None):
            name = os.fsdecode(path)
            full = os.path.normpath(os.path.join(opened[dir_fd], name) if dir_fd in opened else name)
            if full in protected:
                raise PermissionError(1, "Operation not permitted", full)
            descriptor = real_open(path, flags, mode, dir_fd=dir_fd)
            opened[descriptor] = full
            return descriptor
        stack = __import__("contextlib").ExitStack()
        stack.enter_context(mock.patch.object(self.os, "open", guarded_open))
        # Still a descriptor-relative open, as held() requires before it holds anything.
        stack.enter_context(mock.patch.object(self.os, "supports_dir_fd", self.os.supports_dir_fd | {guarded_open}))
        return stack

    def read(self, reference, recursive=False):
        from angelo_agent import fbx_textures
        folder = fbx_textures.TextureFolder(str(self.root), str(self.root), recursive)
        with folder.held() as held:
            return held.read(reference)

    @unittest.skipIf(sys.platform == "win32", WINDOWS_HANDLES)
    def test_a_sandbox_that_only_looks_up_the_ancestors_still_gives_the_folder_s_textures(self):
        from angelo_agent import fbx_textures
        # O_NOFOLLOW stands in for macOS's O_NOFOLLOW_ANY on a host (or a Python) without it.
        stand_in = fbx_textures._NOFOLLOW_ANY or self.os.O_NOFOLLOW
        author = "/Users/author/textures/vine_BaseColor.png"   # An author's path: read by its name beside the FBX.
        with mock.patch.object(fbx_textures, "_NOFOLLOW_ANY", stand_in, create=True), self.sandboxed():
            self.assertEqual(self.read(author), ("vine_BaseColor.png", b"colour"))
            self.assertEqual(self.read("vine_Mask.png", recursive=True), ("vine_Mask.png", b"mask"))
            self.assertIsNone(self.read("/Users/author/textures/absent.png"))

    @unittest.skipIf(sys.platform == "win32", WINDOWS_HANDLES)
    def test_other_systems_keep_the_walk_and_its_answers(self):
        from angelo_agent import fbx_textures
        with mock.patch.object(fbx_textures, "_NOFOLLOW_ANY", 0, create=True):
            self.assertEqual(self.read("C:/author/vine_BaseColor.png"), ("vine_BaseColor.png", b"colour"))
            self.assertEqual(self.read(str(self.root / "maps" / "vine_Mask.png")), ("vine_Mask.png", b"mask"))
            with self.sandboxed():   # The walk opens each ancestor: a host that denies that holds nothing.
                self.assertIsNone(self.read("vine_BaseColor.png"))

    @unittest.skipUnless(sys.platform == "darwin" and hasattr(__import__("os"), "O_NOFOLLOW_ANY"),
                         environment_skip("macOS's own one-lookup open: a Python with O_NOFOLLOW_ANY"))
    def test_macos_refuses_a_folder_reached_through_a_link(self):
        from angelo_agent import fbx_textures
        self.assertEqual(fbx_textures._NOFOLLOW_ANY, self.os.O_NOFOLLOW_ANY)
        (self.top / "linked").symlink_to(self.root.parent, target_is_directory=True)   # A link above the folder.
        (self.top / "alias").symlink_to(self.root, target_is_directory=True)           # The folder itself a link.
        for root in (self.top / "linked" / "download", self.top / "alias"):
            with self.subTest(root=root.name):
                folder = fbx_textures.TextureFolder(str(root), str(root), False)
                with folder.held() as held:
                    self.assertIsNone(held.read("vine_BaseColor.png"))
        self.assertEqual(self.read("vine_BaseColor.png"), ("vine_BaseColor.png", b"colour"))

    def test_the_native_importer_opens_the_folder_in_one_lookup_on_macos(self):
        source = (ROOT / "source/blender/io/fbx/importer/fbx_import_texture_folder.cc").read_text(encoding="utf-8")
        constructor = source.split("TextureFolder::TextureFolder(", 1)[1].split("\n}\n", 1)[0]
        apple, rest = constructor.split("#ifdef __APPLE__", 1)[1].split("#else", 1)
        self.assertIn("open(root_path.c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW_ANY | O_CLOEXEC)", apple)
        self.assertNotIn("open_anchor", apple)
        self.assertIn("open_anchor(root_path.root_path())", rest.split("#endif", 1)[0])


class PreflightOptionTests(unittest.TestCase):
    def rig(self):
        arm = {"name": "Rig", "roots": ["Root"], "leaves": 3, "at_root": True, "rename_safe": True,
               "transform_fix_safe": True}
        return facts([obj("Rig", "ARMATURE")], armatures=[arm])

    def test_leaf_bones_follow_the_exporter_option(self):
        self.assertIn("leaf_bones", codes(self.rig(), "UNREAL", "FBX", {}))
        self.assertNotIn("leaf_bones", codes(self.rig(), "UNREAL", "FBX", {"add_leaf_bones": False}))

    def test_strip_path_writes_no_local_image_path(self):
        image = {"name": "Albedo", "packed": False, "used_by_export": True, "file": True, "roles": ["colour"],
                 "colorspace": "sRGB", "colorspace_kind": "sRGB"}
        scene = facts([obj("Box")], images=[image])
        self.assertIn("absolute_paths", codes(scene, "UNITY", "FBX", {}))
        self.assertNotIn("absolute_paths", codes(scene, "UNITY", "FBX", {"path_mode": "STRIP"}))

    def test_one_take_profile_cuts_animation_outside_the_scene_range(self):
        arm = {"name": "Rig", "roots": ["Root"], "leaves": 0, "at_root": True, "rename_safe": True,
               "transform_fix_safe": True}

        def scene(play_range, frames=(1, 250)):
            return facts([obj("Rig", "ARMATURE", animated=True, actions=["Samba"], play_range=play_range)],
                         armatures=[arm], frame_range=frames)
        found = [f for f in engine_rules.evaluate(scene([1.0, 547.0]), "UNITY", "FBX", UNITY_FBX)
                 if f["code"] == "clip_outside_range"]
        self.assertEqual(len(found), 1)
        self.assertEqual((found[0]["subject"], found[0]["fixable"]), ("Rig", "fit_scene_range"))
        self.assertIn("547", found[0]["message"])
        self.assertIn("clip_outside_range", codes(scene([-12.0, 40.0]), "UNITY", "FBX", UNITY_FBX))   # Before.
        self.assertNotIn("clip_outside_range", codes(scene([1.0, 547.0], (1, 547)), "UNITY", "FBX", UNITY_FBX))
        self.assertNotIn("clip_outside_range", codes(scene(None), "UNITY", "FBX", UNITY_FBX))   # Not animated.
        # A take per action or per NLA strip writes each over its own frames; no take at all cuts nothing.
        for changed in ({"bake_anim_use_all_actions": True}, {"bake_anim_use_nla_strips": True},
                        {"bake_anim": False}):
            self.assertNotIn("clip_outside_range", codes(scene([1.0, 547.0]), "UNITY", "FBX",
                                                         dict(UNITY_FBX, **changed)), changed)
        self.assertNotIn("clip_outside_range", codes(scene([1.0, 547.0]), "UNREAL", "FBX", {}))   # Defaults.
        self.assertNotIn("clip_outside_range", codes(scene([1.0, 547.0]), "UNITY", "GLB", {}))

    def test_actions_one_take_follows_all_actions(self):
        many = facts([obj("Rig", "ARMATURE", animated=True, actions=["Walk", "Run"])])
        self.assertIn("actions_one_take", codes(many, "UNITY", "FBX", UNITY_FBX))
        self.assertNotIn("actions_one_take", codes(many, "UNITY", "FBX",
                                                   dict(UNITY_FBX, bake_anim_use_all_actions=True)))


class PairingTests(unittest.TestCase):
    def test_same_named_empties_pair_by_place(self):
        with mock.patch.dict(sys.modules, {"bpy": ModuleType("bpy")}):
            sys.modules.pop("angelo_agent.engine_reimport", None)
            from angelo_agent import engine_reimport

        def empty(origin):
            return {"type": "EMPTY", "bounds": None, "origin": origin, "parent": None}
        source = {"Untitled": empty([0, 0, 0]), "Untitled.001": empty([5, 0, 0])}
        arrived = {"Untitled.002": empty([5, 0, 0]), "Untitled.003": empty([0, 0, 0])}
        self.assertEqual(engine_reimport.match(source, arrived),
                         {"Untitled.002": "Untitled.001", "Untitled.003": "Untitled"})


class FixStepWordingTests(unittest.TestCase):
    """The engine fix card and its finished step say what happens (2.2.0 UI/UX audit FX-5, FX-7)."""

    def test_a_finished_fix_step_counts_what_it_applied(self):
        from angelo_agent import activity_text, engine_fix_approvals as approvals
        row = {"role": "activity", "tool": "angelo_engine_fix", "status": "completed", "arguments": {"target": "UNITY"},
               "result": {"applied": [{"fix": "apply_transform"}, {"fix": "link_data"}, {"fix": "fit_scene_range"}],
                          "failed": []}}
        self.assertEqual(approvals.done_title(row), "Applied 3 fixes for Unity")
        self.assertEqual(activity_text.step_title(row), "Applied 3 fixes for Unity")
        one = dict(row, result={"applied": [{"fix": "link_data"}], "failed": []})
        self.assertEqual(approvals.done_title(one), "Applied 1 fix for Unity")
        partly = dict(row, result={"applied": [{"fix": "link_data"}], "failed": [{"fix": "apply_scale"}]})
        self.assertEqual(approvals.done_title(partly), "Applied 1 of 2 fixes for Unity")
        waiting = dict(row, status="approval", result={})
        self.assertIsNone(approvals.done_title(waiting))
        self.assertNotIn("Applied", activity_text.step_title(waiting), "only once it has finished")

    def test_the_card_says_what_happens_when_a_finding_is_gone(self):
        """The host refuses the whole call when any finding is gone (engine_check_host: STALE_REVISION)."""
        from angelo_agent import engine_fix_approvals as approvals
        warning = approvals.message("angelo_engine_fix", {"target": "UNITY", "fixes": []})["warning"]
        self.assertIn("nothing changes and the agent checks the scene again", warning)
        self.assertNotIn("refused", warning)
        addon = Path(__file__).resolve().parents[3] / "scripts/addons_core/angelo_agent"
        host = (addon / "engine_check_host.py").read_text(encoding="utf-8")
        self.assertIn('code="STALE_REVISION"', host, "the wording follows what the host does")


if __name__ == "__main__":
    unittest.main()
