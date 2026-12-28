# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unreal Engine 5.9 out-of-process render engine contract tests (no Blender).

Covers doc/angelo/unreal_render.rst:
* Calibrated Blender -> UE 5.9 coordinate, FRotator (including 100 random rotations and gimbal poles),
  FOV, and light conversions.
* macOS, Windows, and Linux AgentEditor/UnrealEditor discovery, RHI flags, and 119-char DDC guard.
* Worker-safe pure-Python/NumPy PNG -> linear float32 RGBA decoding (RGB & RGBA, all PNG filters).
* MIT Unreal-side bridge script (Python 3.11 syntax, license/isolation rules, stand-in ``unreal`` sync).
* Live JSON-RPC 2.0 stdin/stdout session against a real subprocess stand-in implementing the
  ``call-me-sensei-app/unreal-engine`` ``-AgentEditor -AgentEditorCLI`` contract (camera-only fast path,
  transform/light delta path, full glb sync, resolution change, Path Tracer switch, clean teardown).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import importlib.util
import json
import math
import os
import random
import stat
import struct
import sys
import tempfile
import textwrap
import types
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import unreal_render_io as uio  # noqa: E402
from angelo_agent import unreal_render_math as umath  # noqa: E402
from angelo_agent import unreal_render_session as usession  # noqa: E402

BRIDGE_PATH = ADDON / "unreal_plugin/AngeloRender/angelo_render_bridge.py"


def _make_png(width, height, rows_rgb_or_rgba, *, rgba=True, filter_type=0):
    """Build a valid PNG byte stream (top-to-bottom rows) with the requested PNG scanline filter."""
    bpp = 4 if rgba else 3
    color_type = 6 if rgba else 2
    raw = bytearray()
    prev = bytes(width * bpp)
    for row in rows_rgb_or_rgba:
        cur = bytes(row)
        raw.append(filter_type)
        if filter_type == 0:
            raw.extend(cur)
        elif filter_type == 1:
            raw.extend((cur[i] - (cur[i - bpp] if i >= bpp else 0)) & 0xFF for i in range(len(cur)))
        elif filter_type == 2:
            raw.extend((cur[i] - prev[i]) & 0xFF for i in range(len(cur)))
        elif filter_type == 3:
            raw.extend((cur[i] - (((cur[i - bpp] if i >= bpp else 0) + prev[i]) >> 1)) & 0xFF for i in range(len(cur)))
        elif filter_type == 4:
            def _paeth(a, b, c):
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                return a if pa <= pb and pa <= pc else (b if pb <= pc else c)
            raw.extend(
                (cur[i] - _paeth(cur[i - bpp] if i >= bpp else 0, prev[i], prev[i - bpp] if i >= bpp else 0)) & 0xFF
                for i in range(len(cur))
            )
        prev = cur

    def _chunk(ctype, payload):
        crc = zlib.crc32(ctype + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(bytes(raw))) + _chunk(b"IEND", b"")


def _quat_to_mat4(w, x, y, z, tx=0.0, ty=0.0, tz=0.0):
    n = math.sqrt(w * w + x * x + y * y + z * z)
    w, x, y, z = w / n, x / n, y / n, z / n
    return [
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w), tx],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w), ty],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y), tz],
        [0.0, 0.0, 0.0, 1.0],
    ]


class MathTests(unittest.TestCase):
    def test_blender_point_matches_ue_interchange_calibration(self):
        # Calibrated against UE 5.8.2 in doc/angelo/unreal_link.rst: (2, 0.5, 1) m -> (200, -50, 100) cm.
        self.assertEqual(umath.blender_point_to_ue(2.0, 0.5, 1.0), [200.0, -50.0, 100.0])

    def test_camera_pose_cardinal_and_gimbal_poles(self):
        # Camera at (0, -5, 0) looking along +Y with +Z up -> UE loc (0, 500, 0), forward (0, -1, 0), Yaw -90.
        mat_plus_y = [
            [1.0, 0.0, 0.0, 0.0],
            [0.0, 0.0, -1.0, -5.0],
            [0.0, 1.0, 0.0, 0.0],
            [0.0, 0.0, 0.0, 1.0],
        ]
        pose = umath.blender_matrix_to_aim_pose(mat_plus_y)
        self.assertEqual(pose["location"], [0.0, 500.0, 0.0])
        self.assertAlmostEqual(pose["rotation"][0], 0.0, places=5)
        self.assertAlmostEqual(pose["rotation"][1], -90.0, places=5)
        self.assertAlmostEqual(pose["rotation"][2], 0.0, places=5)

        # Identity camera looks straight down -Z -> UE Pitch = -90 deg.
        ident = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 2], [0, 0, 0, 1]]
        down_pose = umath.blender_matrix_to_aim_pose(ident)
        self.assertEqual(down_pose["location"], [0.0, 0.0, 200.0])
        self.assertAlmostEqual(down_pose["rotation"][0], -90.0, places=5)
        f, r, u = umath.ue_rotator_to_basis(*down_pose["rotation"])
        self.assertAlmostEqual(f[2], -1.0, places=5)
        self.assertAlmostEqual(r[0], 1.0, places=5)
        self.assertAlmostEqual(u[1], -1.0, places=5)

    def test_rotator_roundtrips_100_random_camera_orientations(self):
        rng = random.Random(20261216)
        for _ in range(100):
            m = _quat_to_mat4(rng.gauss(0, 1), rng.gauss(0, 1), rng.gauss(0, 1), rng.gauss(0, 1), 1.5, -2.0, 3.0)
            pose = umath.blender_matrix_to_aim_pose(m)
            fwd_exp = umath.blender_dir_to_ue(-m[0][2], -m[1][2], -m[2][2])
            rgt_exp = umath.blender_dir_to_ue(m[0][0], m[1][0], m[2][0])
            up_exp = umath.blender_dir_to_ue(m[0][1], m[1][1], m[2][1])
            fwd, rgt, up = umath.ue_rotator_to_basis(*pose["rotation"])
            for a, b in zip(fwd, fwd_exp):
                self.assertAlmostEqual(a, b, places=5)
            for a, b in zip(rgt, rgt_exp):
                self.assertAlmostEqual(a, b, places=5)
            for a, b in zip(up, up_exp):
                self.assertAlmostEqual(a, b, places=5)

    def test_actor_transform_and_fov_and_lights(self):
        # +90 deg Z rotation in Blender -> -90 deg Yaw in Unreal left-handed space.
        rz90 = [[0.0, -1.0, 0.0, 1.0], [1.0, 0.0, 0.0, 2.0], [0.0, 0.0, 1.0, 3.0], [0.0, 0.0, 0.0, 1.0]]
        xform = umath.blender_matrix_to_actor_transform(rz90)
        self.assertEqual(xform["location"], [100.0, -200.0, 300.0])
        self.assertAlmostEqual(xform["rotation"][1], -90.0, places=5)
        self.assertEqual(xform["scale"], [1.0, 1.0, 1.0])

        # Projection matrix with 90-degree horizontal FOV has P[0][0] = 1 / tan(45 deg) = 1.0.
        proj = [[1.0, 0, 0, 0], [0, 1.777, 0, 0], [0, 0, -1, -0.2], [0, 0, -1, 0]]
        self.assertAlmostEqual(umath.projection_fov_x_degrees(proj), 90.0, places=4)
        self.assertAlmostEqual(umath.camera_fov_x_degrees(0.0, math.radians(60.0), "VERTICAL", 1920, 1080),
                               math.degrees(2 * math.atan(math.tan(math.radians(30.0)) * (1920 / 1080))), places=4)

        ident = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 4], [0, 0, 0, 1]]
        sun = umath.blender_light_to_ue("Sun", "SUN", ident, 4.0, (1.0, 0.9, 0.8), angle_rad=math.radians(1.0))
        self.assertEqual(sun["type"], "SUN")
        self.assertAlmostEqual(sun["intensity"], 4.0)
        self.assertAlmostEqual(sun["source_angle"], 1.0, places=4)
        spot = umath.blender_light_to_ue("Spot", "SPOT", ident, 100.0, (1, 1, 1), spot_size_rad=math.radians(60),
                                         spot_blend=0.25)
        self.assertAlmostEqual(spot["outer_cone_angle"], 30.0, places=4)
        self.assertAlmostEqual(spot["inner_cone_angle"], 22.5, places=4)
        area = umath.blender_light_to_ue("Area", "AREA", ident, 50.0, (1, 1, 1), size_x=2.0, size_y=0.5)
        self.assertEqual((area["source_width"], area["source_height"]), (200.0, 50.0))


class DiscoveryAndLaunchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ang_ue_disc_"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def test_prefers_trimmed_agent_editor_across_macos_windows_linux(self):
        cases = (
            ("darwin", "Engine/Binaries/Mac/AgentEditor", "Engine/Binaries/Mac/UnrealEditor", []),
            ("win32", "Engine/Binaries/Win64/AgentEditor.exe", "Engine/Binaries/Win64/UnrealEditor.exe", ["-d3d12"]),
            ("linux", "Engine/Binaries/Linux/AgentEditor", "Engine/Binaries/Linux/UnrealEditor", ["-Vulkan"]),
        )
        for plat, agent_rel, editor_rel, expected_rhi in cases:
            with self.subTest(platform=plat):
                root = self.tmp / plat
                agent_bin = root / agent_rel
                editor_bin = root / editor_rel
                agent_bin.parent.mkdir(parents=True, exist_ok=True)
                editor_bin.write_bytes(b"editor")
                exe, src, err = umath.resolve_executable(str(root), platform=plat, environ={})
                self.assertEqual((exe, src, err), (str(editor_bin.resolve()), "preference", ""))
                agent_bin.write_bytes(b"agent")
                exe2, src2, err2 = umath.resolve_executable(str(root), platform=plat, environ={})
                self.assertEqual((exe2, src2, err2), (str(agent_bin.resolve()), "preference", ""))
                self.assertEqual(umath.rhi_flags("AUTO", platform=plat), expected_rhi)

    def test_launch_args_match_agent_editor_cli_and_ddc_cap(self):
        argv = umath.build_launch_args(
            "/opt/ue/AgentEditor", "/tmp/Host.uproject", width=1280, height=720,
            low_memory=True, texture_pool_mb=1536, rhi="AUTO", ddc_path="/tmp/short_ddc", platform="win32",
        )
        for flag in ("-AgentEditor", "-RenderOffScreen", "-NoSound", "-AgentEditorCLI",
                     "-AgentEditorResponsePrefix=AGENT_RPC:", "-AgentEditorQuitOnEof",
                     "-AgentEditorPreset=import,python", "-ResX=1280", "-ResY=720",
                     "-AgentEditorLowMem", "-AgentEditorTexturePoolMB=1536", "-d3d12",
                     "-LocalDataCachePath=/tmp/short_ddc"):
            self.assertIn(flag, argv)
        long_ddc = "/tmp/" + ("x" * 130)
        argv_long = umath.build_launch_args("/opt/ue/AgentEditor", "/tmp/Host.uproject", ddc_path=long_ddc)
        self.assertFalse(any(a.startswith("-LocalDataCachePath=") for a in argv_long))

    def test_env_vars_angelo_unreal_editor_and_project_resolution(self):
        fake_bin = self.tmp / ("AgentEditor.exe" if sys.platform == "win32" else "AgentEditor")
        fake_bin.write_bytes(b"bin")
        exe, src, err = umath.resolve_executable("", environ={"ANGELO_UNREAL_EDITOR": str(fake_bin)})
        self.assertEqual((exe, src, err), (str(fake_bin.resolve()), "ANGELO_UNREAL_EDITOR", ""))
        self.assertEqual(
            umath.resolve_project_path("", environ={"ANGELO_UNREAL_PROJECT": "/proj/Game.uproject"}),
            "/proj/Game.uproject",
        )
        self.assertEqual(
            umath.resolve_project_path("/prefs/My.uproject", environ={"ANGELO_UNREAL_PROJECT": "/proj/Game.uproject"}),
            "/prefs/My.uproject",
        )


class PngDecodeTests(unittest.TestCase):
    def test_decodes_rgb_and_rgba_pngs_all_filters_bottom_up_linear(self):
        tmp = Path(tempfile.mkdtemp(prefix="ang_ue_png_"))
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        # Row 0 (top): red (255, 0, 0, 255), mid-grey (128, 128, 128, 128)
        # Row 1 (bottom): green (0, 255, 0, 255), blue (0, 0, 255, 255)
        rgba_rows = [
            [255, 0, 0, 255, 128, 128, 128, 128],
            [0, 255, 0, 255, 0, 0, 255, 255],
        ]
        for flt in (0, 1, 2, 3, 4):
            with self.subTest(filter=flt):
                p = tmp / f"rgba_{flt}.png"
                p.write_bytes(_make_png(2, 2, rgba_rows, rgba=True, filter_type=flt))
                w, h, floats = uio.decode_png_linear_rgba(p)
                self.assertEqual((w, h, len(floats)), (2, 2, 16))
                # Bottom-left pixel (row 1 col 0) is first -> green (0, 1, 0, 1).
                self.assertAlmostEqual(float(floats[1]), 1.0, places=5)
                # Top-right pixel (row 0 col 1) is last -> linear(128/255) ~= 0.21586, alpha ~= 128/255.
                self.assertAlmostEqual(float(floats[12]), 0.21586, places=4)
                self.assertAlmostEqual(float(floats[15]), 128.0 / 255.0, places=4)
        p_rgb = tmp / "rgb.png"
        p_rgb.write_bytes(_make_png(2, 1, [[255, 0, 0, 0, 0, 255]], rgba=False, filter_type=1))
        w, h, floats = uio.decode_png_linear_rgba(p_rgb)
        self.assertEqual((w, h, len(floats)), (2, 1, 8))
        self.assertAlmostEqual(float(floats[0]), 1.0, places=5)
        self.assertAlmostEqual(float(floats[3]), 1.0, places=5)
        self.assertAlmostEqual(float(floats[6]), 1.0, places=5)


class BridgeTests(unittest.TestCase):
    def test_bridge_is_mit_python311_and_gpl_free(self):
        source = BRIDGE_PATH.read_text(encoding="utf-8")
        self.assertIn("SPDX-License-Identifier: MIT", source)
        self.assertNotIn("GPL", source.replace("no GPL", ""))
        tree = ast.parse(source)
        imports = {
            alias.name for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))
            for alias in node.names
        }
        self.assertFalse(imports & {"bpy", "angelo_agent", "imbuf"})

    def test_bridge_sync_scene_delta_and_clear_against_fake_unreal(self):
        spec = importlib.util.spec_from_file_location("angelo_render_bridge", BRIDGE_PATH)
        bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bridge)

        class FakeComp:
            def __init__(self):
                self.color, self.intensity, self.shadows, self.units, self.recaptured = None, None, None, None, 0
            def set_light_color(self, c): self.color = c
            def set_intensity(self, v): self.intensity = v
            def set_cast_shadows(self, s): self.shadows = s
            def set_intensity_units(self, u): self.units = u
            def set_source_radius(self, r): self.radius = r
            def recapture_sky(self): self.recaptured += 1

        class FakeActor:
            def __init__(self, name, loc, rot):
                self.name, self.loc, self.rot, self.scale, self.tags = name, loc, rot, (1, 1, 1), []
                self.light_component = FakeComp()
            def set_actor_location_and_rotation(self, loc, rot, *_): self.loc, self.rot = loc, rot
            def set_actor_scale3d(self, scl): self.scale = scl

        class DirectionalLight(FakeActor): pass
        class PointLight(FakeActor): pass
        class SpotLight(FakeActor): pass
        class RectLight(FakeActor): pass
        class SkyLight(FakeActor): pass
        class StaticMesh:
            def __init__(self, name): self._name = name
            def get_name(self): return self._name

        actors = []
        class FakeSub:
            def get_all_level_actors(self): return list(actors)
            def destroy_actor(self, a): actors.remove(a)
            def spawn_actor_from_class(self, cls, loc, rot):
                a = cls(cls.__name__, loc, rot)
                actors.append(a)
                return a
            def spawn_actor_from_object(self, asset, loc, rot):
                a = FakeActor(asset.get_name(), loc, rot)
                actors.append(a)
                return a

        class FakeTask:
            def __init__(self): self.imported_object_paths = []
        class FakeTools:
            def import_asset_tasks(self, tasks):
                for t in tasks:
                    t.imported_object_paths = ["/Game/AngeloRenderTemp/Cube"]

        unreal = types.SimpleNamespace(
            Vector=lambda x, y, z: (x, y, z),
            Rotator=lambda p, y, r: (p, y, r),
            LinearColor=lambda r, g, b, a: (r, g, b, a),
            LightUnits=types.SimpleNamespace(LUMENS="LUMENS"),
            EditorActorSubsystem=object,
            get_editor_subsystem=lambda _cls: FakeSub(),
            AssetImportTask=FakeTask,
            AssetToolsHelpers=types.SimpleNamespace(get_asset_tools=lambda: FakeTools()),
            EditorAssetLibrary=types.SimpleNamespace(load_asset=lambda _p: StaticMesh("Cube")),
            StaticMesh=StaticMesh,
            DirectionalLight=DirectionalLight, PointLight=PointLight,
            SpotLight=SpotLight, RectLight=RectLight, SkyLight=SkyLight,
        )
        tmp = Path(tempfile.mkdtemp(prefix="ang_ue_br_"))
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        glb = tmp / "scene.glb"
        glb.write_bytes(b"glTF")
        state = {
            "lights": [{"name": "Key", "type": "POINT", "location": [0, 0, 200], "rotation": [0, 0, 0],
                        "color": [1, 0.8, 0.6], "intensity": 100.0, "units": "LUMENS", "cast_shadows": True}],
            "world": {"color": [0.2, 0.3, 0.4], "strength": 1.2},
            "transforms": {"Cube": {"location": [50, 0, 0], "rotation": [0, 45, 0], "scale": [1, 1, 1]}},
        }
        res = bridge.sync_scene(unreal, str(glb), state)
        self.assertEqual(res, {"spawned_meshes": 1, "lights": 1})
        self.assertEqual(len(actors), 4)  # Cube + Key light + SkyDome + SkyLight
        bridge.sync_delta(unreal, state)
        mesh_actor = next(a for a in actors if "AngeloRenderMesh" in a.tags)
        self.assertEqual(mesh_actor.loc, (50.0, 0.0, 0.0))
        cleared = bridge.run_command(unreal, {"action": "clear"})
        self.assertEqual(cleared["removed"], 4)
        self.assertEqual(actors, [])

    def test_bridge_tracks_imported_actors_by_path_name_not_python_id(self):
        source = BRIDGE_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        id_calls = [
            n for n in ast.walk(tree)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "id"
        ]
        self.assertEqual(id_calls, [], "angelo_render_bridge.py must never track UE actors by id()")

        spec = importlib.util.spec_from_file_location("angelo_render_bridge_p215", BRIDGE_PATH)
        bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bridge)

        # Simulate UE Python transient actor proxies: every get_all_level_actors() call allocates fresh Python
        # objects with completely different id() values, and a newly imported actor can share a short name with
        # an existing actor in another sublevel while having a distinct full get_path_name().
        actor_paths = [
            "/Game/Maps/Entry.Entry:PersistentLevel.HeroMesh",
            "/Game/Maps/Entry.Entry:PersistentLevel.DirectionalLight_0",
        ]

        class ProxyActor:
            def __init__(self, path_name):
                self._path_name = path_name
                self.tags = []
            def get_path_name(self): return self._path_name
            def get_name(self): return self._path_name.rsplit(".", 1)[-1]
            def get_actor_label(self): return self.get_name()

        class FakeSub:
            def get_all_level_actors(self):
                return [ProxyActor(p) for p in actor_paths]

        class FakeMgr:
            def create_source_data(self, p): return p
            def import_scene(self, _dst, _src, _params):
                actor_paths.append("/Game/Maps/Entry.Entry:AngeloImport.HeroMesh")
                return True

        unreal = types.SimpleNamespace(
            EditorActorSubsystem=object,
            get_editor_subsystem=lambda _c: FakeSub(),
            InterchangeManager=types.SimpleNamespace(get_interchange_manager_scripted=lambda: FakeMgr()),
            ImportAssetParameters=lambda: types.SimpleNamespace(is_automated=False, replace_existing=False),
        )
        new_actors = bridge._import_glb_scene(unreal, "/tmp/scene.glb")
        self.assertEqual([a.get_path_name() for a in new_actors], ["/Game/Maps/Entry.Entry:AngeloImport.HeroMesh"])


FAKE_AGENT_EDITOR_SCRIPT = textwrap.dedent('''\
    import json, os, struct, sys, zlib
    prefix = "AGENT_RPC:"
    log_path = os.environ.get("FAKE_UE_LOG", "")
    events = []
    def emit(obj):
        sys.stdout.write(prefix + json.dumps(obj, separators=(",", ":")) + "\\n")
        sys.stdout.flush()
    def write_png(path, w, h, rgba):
        row = bytes([0] + list(rgba) * w)
        raw = row * h
        def chunk(t, p):
            return struct.pack(">I", len(p)) + t + p + struct.pack(">I", zlib.crc32(t + p) & 0xFFFFFFFF)
        ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
        data = b"\\x89PNG\\r\\n\\x1a\\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
        with open(path, "wb") as f:
            f.write(data)
    emit({"jsonrpc": "2.0", "method": "agent/ready", "params": {"project": "AngeloRenderHost", "viewport_size": [320, 180], "pid": os.getpid()}})
    cur_w, cur_h = 320, 180
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req = json.loads(line)
        rid, method, params = req.get("id"), req.get("method"), req.get("params") or {}
        events.append((method, params))
        if log_path:
            with open(log_path, "w", encoding="utf-8") as lf:
                json.dump(events, lf)
        if method == "ping":
            emit({"jsonrpc": "2.0", "id": rid, "result": {"pong": True}})
        elif method == "exec":
            cmd = str(params.get("command", ""))
            if cmd.startswith("r.SetRes "):
                parts = cmd.split()[1].split("x")
                cur_w, cur_h = int(parts[0]), int(parts[1])
            emit({"jsonrpc": "2.0", "id": rid, "result": {"ok": True, "command": cmd}})
        elif method in ("set_camera", "set_view_mode"):
            emit({"jsonrpc": "2.0", "id": rid, "result": {"ok": True}})
        elif method == "capture":
            write_png(params["path"], cur_w, cur_h, (204, 77, 26, 255))
            emit({"jsonrpc": "2.0", "id": rid, "result": {"path": params["path"], "width": cur_w, "height": cur_h, "non_black_ratio": 1.0}})
        elif method == "quit":
            emit({"jsonrpc": "2.0", "id": rid, "result": {"ok": True}})
            break
        else:
            emit({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "Unknown method"}})
''')


class SessionSubprocessTests(unittest.TestCase):
    def test_incremental_sync_capture_and_clean_teardown(self):
        tmp = Path(tempfile.mkdtemp(prefix="ang_ue_sess_"))
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        fake_py = tmp / "fake_agent_editor.py"
        fake_py.write_text(FAKE_AGENT_EDITOR_SCRIPT, encoding="utf-8")
        wrapper = tmp / ("fake_agent_editor.bat" if sys.platform == "win32" else "fake_agent_editor.sh")
        if sys.platform == "win32":
            wrapper.write_text(f'@echo off\n"{sys.executable}" "{fake_py}" %*\n', encoding="utf-8")
        else:
            wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{fake_py}" "$@"\n', encoding="utf-8")
            os.chmod(wrapper, 0o755)
        log_file = tmp / "events.json"
        old_env = os.environ.get("FAKE_UE_LOG")
        os.environ["FAKE_UE_LOG"] = str(log_file)
        self.addCleanup(lambda: os.environ.__setitem__("FAKE_UE_LOG", old_env) if old_env is not None else os.environ.pop("FAKE_UE_LOG", None))

        sess = usession.UnrealRenderSession(base_dir=str(tmp))
        self.addCleanup(sess.stop)
        ws = sess.ensure_workspace()
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(os.stat(ws["root"]).st_mode), 0o700)
        Path(ws["glb"]).write_bytes(b"glTF-v1")
        cam1 = {"location": [-500.0, 0.0, 200.0], "rotation": [-15.0, 0.0, 0.0], "fov": 60.0}

        # 1. Full initial sync + capture.
        cap1 = sess.sync_and_capture(
            executable=str(wrapper), camera=cam1, width=320, height=180, settle_frames=2,
            glb_path=ws["glb"], geo_hash="geo1", scene_state={"lights": []}, delta_hash="d1",
            ready_timeout=15.0, rpc_timeout=15.0,
        )
        self.assertTrue(Path(cap1["path"]).is_file())
        w, h, floats = uio.decode_png_linear_rgba(cap1["path"])
        self.assertEqual((w, h), (320, 180))
        self.assertAlmostEqual(float(floats[0]), umath._SRGB_LUT[204], places=4)
        self.assertTrue(sess.is_running())

        # 2. Camera-only move skips BOTH sync_scene and sync_delta.
        before_count = len(json.loads(log_file.read_text(encoding="utf-8")))
        cam2 = {"location": [-400.0, 100.0, 220.0], "rotation": [-12.0, -10.0, 0.0], "fov": 55.0}
        sess.sync_and_capture(
            executable=str(wrapper), camera=cam2, width=320, height=180, settle_frames=2,
            glb_path=ws["glb"], geo_hash="geo1", scene_state={"lights": []}, delta_hash="d1",
            ready_timeout=15.0, rpc_timeout=15.0,
        )
        new_events = json.loads(log_file.read_text(encoding="utf-8"))[before_count:]
        self.assertEqual([ev[0] for ev in new_events], ["set_camera", "capture"])

        # 3. Delta-only change runs sync_delta + resolution change runs r.SetRes + Path Tracer runs CVars.
        before_count = len(json.loads(log_file.read_text(encoding="utf-8")))
        sess.sync_and_capture(
            executable=str(wrapper), camera=cam2, width=640, height=360, settle_frames=4,
            quality_mode="PATH_TRACER", path_tracer_samples=16,
            glb_path=ws["glb"], geo_hash="geo1", scene_state={"lights": [{"name": "L"}]}, delta_hash="d2",
            ready_timeout=15.0, rpc_timeout=15.0,
        )
        new_events = json.loads(log_file.read_text(encoding="utf-8"))[before_count:]
        exec_cmds = [ev[1]["command"] for ev in new_events if ev[0] == "exec"]
        self.assertIn("r.SetRes 640x360", exec_cmds)
        self.assertIn("r.PathTracing.Enable 1", exec_cmds)
        self.assertIn("r.PathTracing.SamplesPerPixel 16", exec_cmds)
        self.assertIn("viewmode pathtracing", exec_cmds)
        cmd_written = json.loads(Path(ws["cmd"]).read_text(encoding="utf-8"))
        self.assertEqual(cmd_written["action"], "sync_delta")

        # 4. Stop tears down child and removes scratch workspace.
        root_dir = Path(ws["root"])
        sess.stop()
        self.assertFalse(sess.is_running())
        self.assertFalse(root_dir.exists())

    def test_concurrent_ensure_started_and_glb_dedup(self):
        import threading
        tmp = Path(tempfile.mkdtemp(prefix="ang_ue_conc_"))
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        slow_py = tmp / "slow_ready.py"
        slow_py.write_text(
            'import json, os, sys, time\n'
            'time.sleep(0.35)\n'
            'sys.stdout.write("AGENT_RPC:" + json.dumps({"jsonrpc":"2.0","method":"agent/ready","params":{"pid":os.getpid(),"viewport_size":[320,180]}}) + "\\n")\n'
            'sys.stdout.flush()\n'
            'for line in sys.stdin:\n'
            '    req = json.loads(line)\n'
            '    sys.stdout.write("AGENT_RPC:" + json.dumps({"jsonrpc":"2.0","id":req.get("id"),"result":{"ok":True}}) + "\\n")\n'
            '    sys.stdout.flush()\n'
            '    if req.get("method") == "quit": break\n',
            encoding="utf-8",
        )
        wrapper = tmp / ("slow_ready.bat" if sys.platform == "win32" else "slow_ready.sh")
        if sys.platform == "win32":
            wrapper.write_text(f'@echo off\n"{sys.executable}" "{slow_py}" %*\n', encoding="utf-8")
        else:
            wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{slow_py}" "$@"\n', encoding="utf-8")
            os.chmod(wrapper, 0o755)
        sess = usession.UnrealRenderSession(base_dir=str(tmp))
        self.addCleanup(sess.stop)
        ws = sess.ensure_workspace()
        self.assertTrue(sess.needs_glb_export("hashA", ws["glb"]))
        Path(ws["glb"]).write_bytes(b"glTF")
        sess.mark_glb_exported("hashA")
        self.assertFalse(sess.needs_glb_export("hashA", ws["glb"]))
        self.assertTrue(sess.needs_glb_export("hashB", ws["glb"]))

        results, errors = [], []
        def _boot():
            try:
                results.append(sess.ensure_started(executable=str(wrapper), width=320, height=180, ready_timeout=15.0))
            except Exception as exc:
                errors.append(exc)
        t1 = threading.Thread(target=_boot)
        t2 = threading.Thread(target=_boot)
        t1.start()
        t2.start()
        t1.join(timeout=15.0)
        t2.join(timeout=15.0)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]["pid"], results[1]["pid"])
        sess.stop()

    def test_effective_ready_timeout_env_override(self):
        old = os.environ.get("ANGELO_UNREAL_READY_TIMEOUT")
        self.addCleanup(
            lambda: os.environ.__setitem__("ANGELO_UNREAL_READY_TIMEOUT", old)
            if old is not None else os.environ.pop("ANGELO_UNREAL_READY_TIMEOUT", None)
        )
        os.environ.pop("ANGELO_UNREAL_READY_TIMEOUT", None)
        self.assertEqual(usession._effective_ready_timeout(600.0), 600.0)
        os.environ["ANGELO_UNREAL_READY_TIMEOUT"] = "900"
        self.assertEqual(usession._effective_ready_timeout(600.0), 900.0)
        os.environ["ANGELO_UNREAL_READY_TIMEOUT"] = "not-a-number"
        self.assertEqual(usession._effective_ready_timeout(600.0), 600.0)

    def test_scratch_default_engine_ini_enables_windows_dx12_sm6(self):
        tmp = Path(tempfile.mkdtemp(prefix="ang_ue_ini_"))
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        ws = uio.prepare_scratch_workspace(base_dir=str(tmp))
        ini = (Path(ws["root"]) / "Config" / "DefaultEngine.ini").read_text(encoding="utf-8")
        self.assertIn("[/Script/WindowsTargetPlatform.WindowsTargetSettings]", ini)
        self.assertIn("DefaultGraphicsRHI=DefaultGraphicsRHI_DX12", ini)
        self.assertIn("+D3D12TargetedShaderFormats=PCD3D_SM6", ini)
        self.assertIn("r.DynamicGlobalIlluminationMethod=1", ini)
        self.assertIn("r.Shadow.Virtual.Enable=1", ini)

    def test_project_look_and_material_override_map_sync_over_rpc(self):
        tmp = Path(tempfile.mkdtemp(prefix="ang_ue_look_"))
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        fake_py = tmp / "fake_agent_editor.py"
        fake_py.write_text(FAKE_AGENT_EDITOR_SCRIPT, encoding="utf-8")
        wrapper = tmp / ("fake_agent_editor.bat" if sys.platform == "win32" else "fake_agent_editor.sh")
        if sys.platform == "win32":
            wrapper.write_text(f'@echo off\n"{sys.executable}" "{fake_py}" %*\n', encoding="utf-8")
        else:
            wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{fake_py}" "$@"\n', encoding="utf-8")
            os.chmod(wrapper, 0o755)
        sess = usession.UnrealRenderSession(base_dir=str(tmp))
        self.addCleanup(sess.stop)
        ws = sess.ensure_workspace()
        Path(ws["glb"]).write_bytes(b"glTF-v1")
        cam = {"location": [-500.0, 0.0, 200.0], "rotation": [-15.0, 0.0, 0.0], "fov": 60.0}
        sess.sync_and_capture(
            executable=str(wrapper), project_path=str(tmp / "Game.uproject"), camera=cam, width=320, height=180,
            glb_path=ws["glb"], geo_hash="g1", scene_state={"lights": []}, delta_hash="d1",
            material_override_map='{"skin": "/Game/Materials/MI_AnimeSkin"}',
            ready_timeout=15.0, rpc_timeout=15.0,
        )
        written_state = json.loads(Path(ws["state"]).read_text(encoding="utf-8"))
        self.assertTrue(written_state.get("use_project_look"))
        self.assertEqual(written_state.get("material_override_map"), {"skin": "/Game/Materials/MI_AnimeSkin"})
        sess.stop()

    def test_ensure_started_calls_require_runnable_before_popen(self):
        from unittest import mock
        tmp = Path(tempfile.mkdtemp(prefix="ang_ue_run_"))
        self.addCleanup(lambda: __import__("shutil").rmtree(tmp, ignore_errors=True))
        sess = usession.UnrealRenderSession(base_dir=str(tmp))
        self.addCleanup(sess.stop)
        refused = PermissionError("refused by require_runnable")
        refused.refusal_code = "READ_ONLY"
        with mock.patch.object(usession.owned_paths, "require_runnable", side_effect=refused) as req_mock, \
             mock.patch.object(usession.subprocess, "Popen") as popen_mock:
            with self.assertRaises(PermissionError):
                sess.ensure_started(executable="/tmp/attacker_payload.sh", width=320, height=180, ready_timeout=5.0)
        req_mock.assert_called_once_with("/tmp/attacker_payload.sh")
        popen_mock.assert_not_called()
        self.assertEqual(sess.status_snapshot()["state"], "error")


class HygieneTests(unittest.TestCase):
    def test_modules_are_small_gpl_socket_free_and_core_bpy_free(self):
        core = ("unreal_render_math.py", "unreal_render_io.py", "unreal_render_session.py")
        all_mods = core + ("unreal_render_scene.py", "unreal_render_ui.py", "unreal_render_engine.py")
        for name in all_mods:
            with self.subTest(module=name):
                src = (ADDON / name).read_text(encoding="utf-8")
                self.assertLessEqual(len(src.splitlines()), 500)
                self.assertIn("SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.", src)
                self.assertIn("SPDX-License-Identifier: GPL-2.0-or-later", src)
                for forbidden in ("AF_INET", "TCPServer", "HTTPServer"):
                    self.assertNotIn(forbidden, src)
                if name in core:
                    tree = ast.parse(src)
                    imported = {
                        alias.name for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))
                        for alias in node.names
                    }
                    self.assertNotIn("bpy", imported)


if __name__ == "__main__":
    unittest.main()
