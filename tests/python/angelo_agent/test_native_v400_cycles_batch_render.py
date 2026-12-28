# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform unit tests for Pillar V (Phase 2-B): Cycles GPU prewarm & multi-camera batch renderer."""

import contextlib
import json
import struct
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import cycles_batch_render, job_spec  # noqa: E402


def _minimal_png_bytes(width=16, height=12):
    """Build a minimal PNG header + IHDR chunk valid for ``_image_dimensions`` (24-byte header read)."""
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr_data = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    ihdr = struct.pack(">I", len(ihdr_data)) + b"IHDR" + ihdr_data + b"\x00\x00\x00\x00"
    iend = struct.pack(">I", 0) + b"IEND" + b"\x00\x00\x00\x00"
    return sig + ihdr + iend


class _FakeDevice:
    def __init__(self, name, dtype, *, use=False, meets=True, dev_id=None):
        self.name = name
        self.type = dtype
        self.use = use
        self.meets_driver_requirement = meets
        self.id = dev_id or f"{dtype}_{name}"


class _FakeCyclesPrefs:
    def __init__(self, devices, *, rejected_types=(), use_refresh=False):
        self._initial_devices = list(devices)
        self.devices = []
        self._compute_device_type = "NONE"
        self.rejected_types = set(rejected_types)
        self.refresh_calls = 0
        self.get_devices_calls = 0
        if use_refresh:
            self.refresh_devices = self._refresh_devices
        else:
            self.get_devices = self._get_devices

    @property
    def compute_device_type(self):
        return self._compute_device_type

    @compute_device_type.setter
    def compute_device_type(self, value):
        if value in self.rejected_types:
            raise TypeError(f"Unsupported backend {value}")
        self._compute_device_type = value

    def _refresh_devices(self):
        self.refresh_calls += 1
        self.devices = list(self._initial_devices)

    def _get_devices(self):
        self.get_devices_calls += 1
        self.devices = list(self._initial_devices)


def _make_fake_bpy_for_prewarm(prefs, *, is_dirty=False, dirty_readonly=False):
    is_dirty_prop = types.SimpleNamespace(is_readonly=dirty_readonly)
    bl_rna = types.SimpleNamespace(properties={"is_dirty": is_dirty_prop})
    preferences = types.SimpleNamespace(
        addons={"cycles": types.SimpleNamespace(preferences=prefs)},
        is_dirty=is_dirty,
        bl_rna=bl_rna,
        view=types.SimpleNamespace(render_display_type="WINDOW"),
    )
    return types.SimpleNamespace(context=types.SimpleNamespace(preferences=preferences))


class _FakeObj:
    def __init__(self, name, obj_type="CAMERA", *, session_uid=1, handle=None):
        self.name = name
        self.type = obj_type
        self.session_uid = session_uid
        self.handle = handle


class _FakeObjects(list):
    def get(self, name, default=None):
        return next((o for o in self if o.name == name), default)


class _FakeScene(dict):
    def __init__(self, objects, active_camera):
        super().__init__()
        self.name = "Scene"
        self.session_uid = 42
        self.objects = _FakeObjects(objects)
        self.camera = active_camera
        self.frame_current = 5
        self.use_nodes = False
        self.compositing_node_group = None
        self.node_tree = None
        self.sequence_editor = None
        self.animation_data = None
        self.view_layers = [types.SimpleNamespace(name="ViewLayer", use=True, samples=0, path_from_id=lambda: 'view_layers["ViewLayer"]')]

        img_props = [types.SimpleNamespace(identifier=n, type="ENUM", is_readonly=False, is_runtime=False, is_array=False)
                     for n in ("file_format", "color_mode", "color_depth", "media_type")]
        img_settings = types.SimpleNamespace(
            media_type="IMAGE", file_format="PNG", color_mode="RGBA", color_depth="8", use_preview=True,
            bl_rna=types.SimpleNamespace(identifier="ImageFormatSettings", properties=img_props),
        )
        ffmpeg = types.SimpleNamespace(bl_rna=types.SimpleNamespace(identifier="FFmpegSettings", properties=[]))
        self.render = types.SimpleNamespace(
            engine="CYCLES", resolution_x=800, resolution_y=600, resolution_percentage=100,
            filepath="", use_file_extension=True, use_multiview=False, use_single_layer=False,
            use_render_cache=True, use_auto_generate_texture_cache=True,
            use_compositing=False, use_sequencer=False, image_settings=img_settings, ffmpeg=ffmpeg,
            bl_rna=types.SimpleNamespace(identifier="RenderSettings", properties=[]),
        )
        self.cycles = types.SimpleNamespace(
            samples=32, device="GPU", time_limit=0.0, use_layer_samples="USE",
            use_denoise_early_stop=True,
            bl_rna=types.SimpleNamespace(identifier="CyclesRenderSettings", properties=[]),
        )

    def frame_set(self, frame):
        self.frame_current = int(frame)

    def path_resolve(self, expr):
        if expr == 'view_layers["ViewLayer"]':
            return self.view_layers[0]
        raise ValueError(expr)


def _install_fake_bpy_module(scene, prefs, render_callback):
    """Create a fake ``bpy`` module sufficient for ``job_settings``, ``view_render_runner``, and ``cycles_batch_render``."""
    is_dirty_prop = types.SimpleNamespace(is_readonly=False)
    bl_rna = types.SimpleNamespace(properties={"is_dirty": is_dirty_prop})
    preferences = types.SimpleNamespace(
        addons={"cycles": types.SimpleNamespace(preferences=prefs)},
        is_dirty=False,
        bl_rna=bl_rna,
        view=types.SimpleNamespace(render_display_type="WINDOW"),
    )

    @contextlib.contextmanager
    def _temp_override(**_kw):
        yield

    context = types.SimpleNamespace(preferences=preferences, scene=scene, temp_override=_temp_override)
    render_ops = types.SimpleNamespace(render=render_callback)
    ops = types.SimpleNamespace(render=render_ops)
    data = types.SimpleNamespace(scenes=[scene], images={})
    types_ns = types.SimpleNamespace(ID=type("_FakeID", (), {}))
    app = types.SimpleNamespace(background=True, timers=None, is_job_running=lambda _k: False)
    fake_bpy = types.ModuleType("bpy")
    fake_bpy.context = context
    fake_bpy.ops = ops
    fake_bpy.data = data
    fake_bpy.types = types_ns
    fake_bpy.app = app
    return fake_bpy


class _FakeResultSlot:
    def __init__(self):
        self.entered = 0
        self.left = 0

    def enter(self):
        self.entered += 1

    def leave(self):
        self.left += 1


class _FakeHost:
    def __init__(self, bpy_mod, scene, part_path, state_dir):
        self.bpy = bpy_mod
        self.part = str(part_path)
        self.gpu_verdict = (True, "")
        self.gpu_calls = 0
        win = types.SimpleNamespace(scene=scene, view_layer=scene.view_layers[0])
        self.ui = types.SimpleNamespace(
            main_window=lambda: win,
            state_directory=lambda: str(state_dir),
        )

    def gpu(self, _request):
        self.gpu_calls += 1


class CyclesPrewarmTests(unittest.TestCase):
    def setUp(self):
        cycles_batch_render.reset_prewarm_cache()

    def tearDown(self):
        cycles_batch_render.reset_prewarm_cache()

    def test_macos_selects_metal_disables_cpu_and_caches(self):
        prefs = _FakeCyclesPrefs([
            _FakeDevice("Apple M3 Max", "METAL", use=False),
            _FakeDevice("Apple M3 CPU", "CPU", use=True),
        ], use_refresh=True)
        fbpy = _make_fake_bpy_for_prewarm(prefs, is_dirty=False)
        with tempfile.TemporaryDirectory() as td:
            trace_log = Path(td) / "trace.jsonl"
            env = {"ANGELO_P2_CYCLES_PREWARM": "1", "ANGELO_TRACE_LOG": str(trace_log)}
            r1 = cycles_batch_render.prewarm_cycles_gpu(fbpy, environ=env, platform="darwin")
            r2 = cycles_batch_render.prewarm_cycles_gpu(fbpy, environ=env, platform="darwin")
            self.assertTrue(r1["ready"])
            self.assertTrue(r1["gpu"])
            self.assertEqual(r1["backend"], "METAL")
            self.assertEqual(r1["devices"], ["Apple M3 Max"])
            self.assertEqual(prefs.compute_device_type, "METAL")
            self.assertTrue(prefs.devices[0].use)
            self.assertFalse(prefs.devices[1].use)
            self.assertFalse(fbpy.context.preferences.is_dirty)
            # Second call hits cache without re-probing!
            self.assertTrue(r2["cached"])
            self.assertEqual(r2["backend"], "METAL")
            self.assertEqual(prefs.refresh_calls, 1)
            events = [json.loads(line) for line in trace_log.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["stage"], "cycles_prewarm")
            self.assertEqual(events[0]["extra"]["backend"], "METAL")

    def test_windows_linux_priority_optix_cuda_hip_oneapi(self):
        for plat in ("win32", "linux"):
            # OPTIX beats CUDA and disables CPU.
            cycles_batch_render.reset_prewarm_cache()
            prefs = _FakeCyclesPrefs([
                _FakeDevice("RTX 4090 (CUDA)", "CUDA"),
                _FakeDevice("RTX 4090 (OptiX)", "OPTIX"),
                _FakeDevice("Threadripper", "CPU", use=True),
            ])
            res = cycles_batch_render.prewarm_cycles_gpu(_make_fake_bpy_for_prewarm(prefs), platform=plat)
            self.assertEqual(res["backend"], "OPTIX")
            self.assertEqual(prefs.get_devices_calls, 1)
            self.assertTrue(prefs.devices[1].use)
            self.assertFalse(prefs.devices[0].use)
            self.assertFalse(prefs.devices[2].use)

            # Rejected OPTIX falls through to CUDA.
            cycles_batch_render.reset_prewarm_cache()
            prefs_cuda = _FakeCyclesPrefs([
                _FakeDevice("RTX 4090 (OptiX)", "OPTIX"),
                _FakeDevice("RTX 4090 (CUDA)", "CUDA"),
                _FakeDevice("CPU", "CPU", use=True),
            ], rejected_types={"OPTIX"})
            res_cuda = cycles_batch_render.prewarm_cycles_gpu(_make_fake_bpy_for_prewarm(prefs_cuda), platform=plat)
            self.assertEqual(res_cuda["backend"], "CUDA")

            # HIP beats ONEAPI.
            cycles_batch_render.reset_prewarm_cache()
            prefs_hip = _FakeCyclesPrefs([
                _FakeDevice("Arc A770", "ONEAPI"),
                _FakeDevice("RX 7900 XTX", "HIP"),
                _FakeDevice("CPU", "CPU", use=True),
            ])
            res_hip = cycles_batch_render.prewarm_cycles_gpu(_make_fake_bpy_for_prewarm(prefs_hip), platform=plat)
            self.assertEqual(res_hip["backend"], "HIP")

            # ONEAPI fallback when only Intel GPU present.
            cycles_batch_render.reset_prewarm_cache()
            prefs_one = _FakeCyclesPrefs([
                _FakeDevice("Old GPU", "HIP", meets=False),
                _FakeDevice("Arc A770", "ONEAPI"),
                _FakeDevice("CPU", "CPU", use=True),
            ])
            res_one = cycles_batch_render.prewarm_cycles_gpu(_make_fake_bpy_for_prewarm(prefs_one), platform=plat)
            self.assertEqual(res_one["backend"], "ONEAPI")

    def test_cpu_fallback_and_flag_disabled_and_never_raises(self):
        # Headless CPU-only host
        prefs = _FakeCyclesPrefs([_FakeDevice("EPYC 9654", "CPU", use=False)])
        res = cycles_batch_render.prewarm_cycles_gpu(_make_fake_bpy_for_prewarm(prefs), platform="linux")
        self.assertTrue(res["ready"])
        self.assertFalse(res["gpu"])
        self.assertEqual(res["backend"], "CPU")
        self.assertTrue(prefs.devices[0].use)

        # ANGELO_CPU_ONLY=1 forces CPU even if GPU present
        cycles_batch_render.reset_prewarm_cache()
        prefs_gpu = _FakeCyclesPrefs([_FakeDevice("RTX", "OPTIX"), _FakeDevice("CPU", "CPU")])
        res_cpu_env = cycles_batch_render.prewarm_cycles_gpu(
            _make_fake_bpy_for_prewarm(prefs_gpu), environ={"ANGELO_CPU_ONLY": "1"}, platform="linux",
        )
        self.assertEqual(res_cpu_env["backend"], "CPU")
        self.assertFalse(res_cpu_env["gpu"])

        # ANGELO_P2_CYCLES_PREWARM=0 short-circuits without probing
        prefs_off = _FakeCyclesPrefs([_FakeDevice("RTX", "OPTIX")])
        res_off = cycles_batch_render.prewarm_cycles_gpu(
            _make_fake_bpy_for_prewarm(prefs_off), environ={"ANGELO_P2_CYCLES_PREWARM": "0"}, platform="linux",
        )
        self.assertFalse(res_off["ready"])
        self.assertTrue(res_off["disabled"])
        self.assertEqual(prefs_off.get_devices_calls, 0)

        # Broken/mock bpy without cycles addon never raises
        broken_bpy = types.SimpleNamespace(context=types.SimpleNamespace(preferences=types.SimpleNamespace(addons={})))
        res_missing = cycles_batch_render.prewarm_cycles_gpu(broken_bpy, platform="linux")
        self.assertFalse(res_missing["ready"])
        self.assertEqual(res_missing["backend"], "CPU")


class CyclesBatchRenderTests(unittest.TestCase):
    def setUp(self):
        cycles_batch_render.reset_prewarm_cache()

    def tearDown(self):
        cycles_batch_render.reset_prewarm_cache()

    def _run_with_mock_blender(self, scene, prefs, render_cb, fn):
        fake_bpy = _install_fake_bpy_module(scene, prefs, render_cb)
        arm_calls, disarm_calls, release_calls = [], [], []
        slot_instances = []

        def _make_slot():
            s = _FakeResultSlot()
            slot_instances.append(s)
            return s

        fake_vrr = types.SimpleNamespace(
            OTHER_WRITES=frozenset(),
            arm_cycles_fast_session=lambda sc: (arm_calls.append(sc) or (True, True)),
            disarm_cycles_fast_session=lambda sc, h, p, succeeded=True: disarm_calls.append((sc, h, p, succeeded)),
            release_look_persistent=lambda sc=None: release_calls.append(sc) or 1,
        )
        fake_render_ext = types.SimpleNamespace(
            refuse_headless=lambda _sc: None,
            refuse_look=lambda _sc, _mode, _written: None,
        )
        fake_render_reach = types.SimpleNamespace(admit_look=lambda _sc: None)
        fake_rds = types.SimpleNamespace(count=lambda: 1, used_since=lambda _m, _u=None: ({"device": "GPU:OPTIX"}, None))
        fake_rd = types.SimpleNamespace(describe=lambda _sc, facts: facts.setdefault("device", "GPU"))
        fake_owned = types.SimpleNamespace(
            vouch=lambda _p, persist=False: None,
            unvouch=lambda _p, transient_only=True: None,
            require_writable=lambda _p: None,
            angelo_writes=lambda _d: contextlib.nullcontext(),
        )
        fake_jrs = types.SimpleNamespace(
            FORMAT_DEPENDENTS=("render.image_settings.color_depth", "render.image_settings.color_mode"),
            escape=lambda p: str(p),
            scene_format=lambda _sc: ("PNG", ".png"),
        )
        fake_jsamp = types.SimpleNamespace(
            scene_samples=lambda w: w.scene.cycles.samples,
            settings=lambda _w, _cap, look=False: {},
        )
        fake_jrun = types.SimpleNamespace(SAMPLES={"CYCLES": "cycles.samples", "BLENDER_EEVEE": "eevee.taa_render_samples"})
        fake_vrr_restore = types.SimpleNamespace(ResultSlot=_make_slot, written_keys=lambda _sc, vals: set(vals.keys()))
        fake_scene_settings = types.SimpleNamespace(settings_revision=lambda _sc: "rev-deadbeef")
        fake_pictures = types.SimpleNamespace(encode_jpeg_bytes=lambda _p, max_side=512, quality=85: (b"\xff\xd8\xffTHUMB", 256, 256))

        class _FakeOverrides:
            def __init__(self, sc, _ident):
                self.scene = sc
                self.originals = {}

            def _resolve(self, path):
                parts = path.split(".")
                obj = self.scene
                for part in parts[:-1]:
                    obj = getattr(obj, part)
                return obj, parts[-1]

            def apply(self, values, also_record=()):
                for path in (*also_record, *values):
                    if path not in self.originals:
                        o, attr = self._resolve(path)
                        self.originals[path] = getattr(o, attr)
                for path, val in values.items():
                    o, attr = self._resolve(path)
                    setattr(o, attr, val)

            def restore(self):
                for path, val in reversed(list(self.originals.items())):
                    o, attr = self._resolve(path)
                    setattr(o, attr, val)
                self.originals.clear()
                return []

        class _FakeDisplayNone:
            def __enter__(self): return self
            def __exit__(self, *_a): return False

        fake_jsettings = types.SimpleNamespace(Overrides=_FakeOverrides, DisplayNone=_FakeDisplayNone)

        patched_modules = {
            "bpy": fake_bpy,
            "angelo_agent.view_render_runner": fake_vrr,
            "angelo_agent.view_render_restore": fake_vrr_restore,
            "angelo_agent.render_extensions": fake_render_ext,
            "angelo_agent.render_reach": fake_render_reach,
            "angelo_agent.render_device_session": fake_rds,
            "angelo_agent.render_device": fake_rd,
            "angelo_agent.owned_paths": fake_owned,
            "angelo_agent.job_render_scene": fake_jrs,
            "angelo_agent.job_render_samples": fake_jsamp,
            "angelo_agent.job_runners": fake_jrun,
            "angelo_agent.job_settings": fake_jsettings,
            "angelo_agent.scene_settings": fake_scene_settings,
            "angelo_agent.worker_pictures": fake_pictures,
        }
        import angelo_agent
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.dict(sys.modules, patched_modules))
            for full_name, fake_mod in patched_modules.items():
                if full_name.startswith("angelo_agent."):
                    stack.enter_context(mock.patch.object(angelo_agent, full_name.split(".", 1)[1], fake_mod, create=True))
            return fn(fake_bpy, arm_calls, disarm_calls, release_calls, slot_instances)

    def test_multi_camera_single_arm_strict_sample_integrity_and_restore(self):
        cam_main = _FakeObj("Camera_Main", "CAMERA", session_uid=10)
        cam_hero = _FakeObj("Camera_Hero", "CAMERA", session_uid=101, handle="scn:0123456789abcdef0123456789abcdef:101")
        cam_close = _FakeObj("Camera_Closeup", "CAMERA", session_uid=102)
        cube = _FakeObj("Cube", "MESH", session_uid=200)
        scene = _FakeScene([cam_main, cam_hero, cam_close, cube], active_camera=cam_main)
        prefs = _FakeCyclesPrefs([_FakeDevice("RTX 4090", "OPTIX"), _FakeDevice("CPU", "CPU", use=True)])
        snapshots = []

        def _fake_render(_mode, write_still=True, use_viewport=False):
            self.assertTrue(write_still)
            self.assertFalse(use_viewport)
            snapshots.append({
                "camera": scene.camera.name,
                "res": (scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage),
                "samples": scene.cycles.samples,
                "early_stop": scene.cycles.use_denoise_early_stop,
                "frame": scene.frame_current,
                "fmt": scene.render.image_settings.file_format,
            })
            out = Path(scene.render.filepath)
            out.write_bytes(_minimal_png_bytes(scene.render.resolution_x, scene.render.resolution_y)
                            if out.suffix.lower() == ".png" else b"\xff\xd8\xffJPEGDATA")
            return {"FINISHED"}

        def _body(fake_bpy, arm_calls, disarm_calls, _release_calls, slots):
            with tempfile.TemporaryDirectory() as td:
                ws = Path(td) / "workspace"
                state_dir = Path(td) / "state"
                ws.mkdir(); state_dir.mkdir()
                part = ws / "scene.blend"
                part.write_bytes(b"BLENDER")
                host = _FakeHost(fake_bpy, scene, part, state_dir)
                trace_log = Path(td) / "trace.jsonl"
                env = {"ANGELO_P2_CYCLES_PREWARM": "1", "ANGELO_TRACE_LOG": str(trace_log)}

                res = cycles_batch_render.render_stills_batch_in_worker(host, {
                    "shots": [
                        {"relative_output": "renders/hero.png", "camera": "scn:0123456789abcdef0123456789abcdef:101",
                         "resolution": [1024, 1024], "samples": 128, "frame_start": 12, "attach_thumbnail": True},
                        {"relative_output": "renders/closeup.jpg", "camera": "Camera_Closeup",
                         "resolution": [512, 512], "samples": 16, "format": "JPEG", "frame_start": 1},
                        {"relative_output": "renders/main.png", "samples": 32, "exact_samples": True},
                    ],
                }, environ=env)

                # Single persistent arm/disarm across all 3 cameras!
                self.assertEqual(len(arm_calls), 1)
                self.assertEqual(len(disarm_calls), 1)
                self.assertEqual(disarm_calls[0], (scene, True, True, True))
                self.assertTrue(res["persistent_reused"])
                self.assertEqual(res["gpu_verdict"], [True, ""])
                self.assertEqual(res["scene_revision"], "rev-deadbeef")
                self.assertEqual(len(res["renders"]), 3)
                self.assertEqual(slots[0].entered, 1)
                self.assertEqual(slots[0].left, 1)

                # Verify per-shot switching + strict sample integrity!
                self.assertEqual([s["camera"] for s in snapshots], ["Camera_Hero", "Camera_Closeup", "Camera_Main"])
                self.assertEqual([s["res"] for s in snapshots], [(1024, 1024, 100), (512, 512, 100), (800, 600, 100)])
                self.assertEqual([s["samples"] for s in snapshots], [128, 16, 32])
                self.assertEqual([s["early_stop"] for s in snapshots], [False, True, False])
                self.assertEqual([s["frame"] for s in snapshots], [12, 1, 5])
                self.assertEqual([s["fmt"] for s in snapshots], ["PNG", "JPEG", "PNG"])

                # Verify reports, thumbnails, files on disk, and zero staging residue!
                self.assertTrue(res["renders"][0]["exact_samples"])
                self.assertIn("thumbnail_jpeg_b64", res["renders"][0])
                self.assertEqual(res["renders"][0]["width"], 1024)
                self.assertNotIn("exact_samples", res["renders"][1])
                self.assertTrue(res["renders"][2]["exact_samples"])
                for rep in res["renders"]:
                    self.assertTrue(Path(rep["output_path"]).is_file())
                self.assertEqual(list((state_dir / "_bg_render_stage").iterdir()), [])

                # Verify complete scene state restoration!
                self.assertIs(scene.camera, cam_main)
                self.assertEqual(scene.frame_current, 5)
                self.assertEqual((scene.render.resolution_x, scene.render.resolution_y), (800, 600))
                self.assertEqual(scene.cycles.samples, 32)
                self.assertTrue(scene.cycles.use_denoise_early_stop)

                # Verify trace telemetry recorded prewarm + all 3 shots.
                stages = [json.loads(ln)["stage"] for ln in trace_log.read_text(encoding="utf-8").splitlines()]
                self.assertEqual(stages.count("cycles_batch_shot"), 3)
                self.assertEqual(stages.count("cycles_prewarm"), 1)

        self._run_with_mock_blender(scene, prefs, _fake_render, _body)

    def test_camera_and_settings_restored_on_mid_batch_error(self):
        cam_main = _FakeObj("Camera_Main", "CAMERA", session_uid=10)
        cam_b = _FakeObj("Camera_B", "CAMERA", session_uid=11)
        scene = _FakeScene([cam_main, cam_b], active_camera=cam_main)
        prefs = _FakeCyclesPrefs([_FakeDevice("Apple M3", "METAL")])
        calls = [0]

        def _failing_render(_mode, **_kw):
            calls[0] += 1
            if calls[0] == 2:
                raise RuntimeError("Simulated GPU OOM on shot 1")
            Path(scene.render.filepath).write_bytes(_minimal_png_bytes(64, 64))
            return {"FINISHED"}

        def _body(fake_bpy, arm_calls, disarm_calls, _release_calls, _slots):
            with tempfile.TemporaryDirectory() as td:
                ws, st = Path(td) / "ws", Path(td) / "st"
                ws.mkdir(); st.mkdir()
                part = ws / "doc.blend"
                part.write_bytes(b"BLENDER")
                host = _FakeHost(fake_bpy, scene, part, st)
                with self.assertRaisesRegex(RuntimeError, "Simulated GPU OOM"):
                    cycles_batch_render.render_stills_batch_in_worker(host, {
                        "shots": [
                            {"relative_output": "s0.png", "camera": "Camera_Main", "samples": 128, "frame_start": 9},
                            {"relative_output": "s1.png", "camera": "Camera_B", "resolution": [256, 256], "samples": 64},
                        ],
                    }, environ={"ANGELO_P2_CYCLES_PREWARM": "1"})
                self.assertEqual(len(arm_calls), 1)
                self.assertEqual(disarm_calls, [(scene, True, True, False)])
                self.assertIs(scene.camera, cam_main)
                self.assertEqual(scene.frame_current, 5)
                self.assertEqual(scene.render.resolution_x, 800)
                self.assertEqual(scene.cycles.samples, 32)
                self.assertTrue(scene.cycles.use_denoise_early_stop)
                self.assertEqual(list((st / "_bg_render_stage").iterdir()), [])

        self._run_with_mock_blender(scene, prefs, _failing_render, _body)

    def test_fail_fast_path_confinement_and_camera_validation_before_shot_0(self):
        cam_a = _FakeObj("CamA", "CAMERA", session_uid=1)
        cube = _FakeObj("Cube", "MESH", session_uid=2)
        scene = _FakeScene([cam_a, cube], active_camera=cam_a)
        prefs = _FakeCyclesPrefs([])
        render_calls = [0]

        def _never_called(_mode, **_kw):
            render_calls[0] += 1
            return {"FINISHED"}

        def _body(fake_bpy, arm_calls, _disarm_calls, _release_calls, _slots):
            with tempfile.TemporaryDirectory() as td:
                ws, st = Path(td) / "ws", Path(td) / "st"
                ws.mkdir(); st.mkdir()
                part = ws / "doc.blend"
                part.write_bytes(b"BLENDER")
                host = _FakeHost(fake_bpy, scene, part, st)

                # Invalid shot 2 path escapes workspace -> fails BEFORE shot 0!
                with self.assertRaises(ValueError):
                    cycles_batch_render.render_stills_batch_in_worker(host, {
                        "shots": [
                            {"relative_output": "ok0.png", "camera": "CamA"},
                            {"relative_output": "../escape.png", "camera": "CamA"},
                        ],
                    })
                # Missing camera on shot 1 -> fails BEFORE shot 0 with JobRequestError(VALIDATION)!
                with self.assertRaises(job_spec.JobRequestError) as cm_miss:
                    cycles_batch_render.render_stills_batch_in_worker(host, {
                        "shots": [
                            {"relative_output": "ok0.png", "camera": "CamA"},
                            {"relative_output": "ok1.png", "camera": "NoSuchCamera"},
                        ],
                    })
                self.assertEqual(cm_miss.exception.code, "VALIDATION")

                # Non-CAMERA object on shot 1 -> fails BEFORE shot 0 with JobRequestError(VALIDATION)!
                with self.assertRaises(job_spec.JobRequestError) as cm_mesh:
                    cycles_batch_render.render_stills_batch_in_worker(host, {
                        "shots": [
                            {"relative_output": "ok0.png", "camera": "CamA"},
                            {"relative_output": "ok1.png", "camera": "Cube"},
                        ],
                    })
                self.assertEqual(cm_mesh.exception.code, "VALIDATION")

                # Shot count bounds (0 and 9 shots)
                for bad_shots in ([], [{"relative_output": f"s{i}.png"} for i in range(9)]):
                    with self.assertRaises(job_spec.JobRequestError) as cm_cnt:
                        cycles_batch_render.render_stills_batch_in_worker(host, {"shots": bad_shots})
                    self.assertEqual(cm_cnt.exception.code, "VALIDATION")

                # Multiview scene refused BEFORE shot 0!
                scene.render.use_multiview = True
                try:
                    with self.assertRaises(job_spec.JobRequestError) as cm_mv:
                        cycles_batch_render.render_stills_batch_in_worker(host, {"shots": [{"relative_output": "ok0.png"}]})
                    self.assertEqual(cm_mv.exception.code, "UNSUPPORTED")
                finally:
                    scene.render.use_multiview = False

                # Zero renders executed, zero files created, zero persistent arming!
                self.assertEqual(render_calls[0], 0)
                self.assertEqual(arm_calls, [])
                self.assertFalse((ws / "ok0.png").exists())

        self._run_with_mock_blender(scene, prefs, _never_called, _body)

    def test_prepare_batch_shots_pure_python_host_confinement(self):
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "workspace"
            ws.mkdir()
            prepared = cycles_batch_render.prepare_batch_shots(ws, [
                {"output": "renders/hero", "camera": "CamA", "resolution": [1024, 1024], "samples": 128},
                {"relative_output": "renders/close.jpg", "camera": "CamB", "format": "JPEG"},
            ])
            self.assertEqual(len(prepared), 2)
            self.assertEqual(prepared[0]["relative_output"], "renders/hero.png")
            self.assertEqual(prepared[0]["format"], "PNG")
            self.assertEqual(prepared[1]["relative_output"], "renders/close.jpg")
            self.assertEqual(prepared[1]["format"], "JPEG")
            with self.assertRaises(ValueError):
                cycles_batch_render.prepare_batch_shots(ws, [{"output": "ok.png"}, {"output": "../bad.png"}])
            with self.assertRaises(job_spec.JobRequestError) as cm:
                cycles_batch_render.prepare_batch_shots(ws, [])
            self.assertEqual(cm.exception.code, "VALIDATION")

    def test_scene_camera_none_allows_explicit_camera_shots_and_restores_none(self):
        cam_a = _FakeObj("CamA", "CAMERA", session_uid=1)
        scene = _FakeScene([cam_a], active_camera=None)
        prefs = _FakeCyclesPrefs([_FakeDevice("M3", "METAL")])

        def _fake_render(_mode, **_kw):
            self.assertIs(scene.camera, cam_a)
            Path(scene.render.filepath).write_bytes(_minimal_png_bytes(64, 64))
            return {"FINISHED"}

        def _body(fake_bpy, _arm, _disarm, _rel, _slots):
            with tempfile.TemporaryDirectory() as td:
                ws, st = Path(td) / "ws", Path(td) / "st"
                ws.mkdir(); st.mkdir()
                part = ws / "doc.blend"
                part.write_bytes(b"BLENDER")
                host = _FakeHost(fake_bpy, scene, part, st)
                # Omitting camera when scene.camera is None fails fast
                with self.assertRaises(job_spec.JobRequestError) as cm:
                    cycles_batch_render.render_stills_batch_in_worker(host, {"shots": [{"relative_output": "x.png"}]})
                self.assertEqual(cm.exception.code, "VALIDATION")
                # Providing explicit camera succeeds and restores scene.camera = None
                res = cycles_batch_render.render_stills_batch_in_worker(host, {
                    "shots": [{"relative_output": "x.png", "camera": "CamA"}],
                })
                self.assertEqual(len(res["renders"]), 1)
                self.assertIsNone(scene.camera)

        self._run_with_mock_blender(scene, prefs, _fake_render, _body)

    def test_scene_format_restored_after_jpeg_shot_in_single_overrides(self):
        cam_a = _FakeObj("CamA", "CAMERA", session_uid=1)
        scene = _FakeScene([cam_a], active_camera=cam_a)
        scene.render.image_settings.file_format = "PNG"
        scene.render.image_settings.color_mode = "RGBA"
        prefs = _FakeCyclesPrefs([_FakeDevice("RTX 4090", "OPTIX")])
        seen_formats = []

        def _fake_render(_mode, **_kw):
            seen_formats.append((scene.render.image_settings.file_format, scene.render.image_settings.color_mode))
            out = Path(scene.render.filepath)
            out.write_bytes(_minimal_png_bytes(32, 32) if out.suffix.lower() == ".png" else b"\xff\xd8\xffJPG")
            return {"FINISHED"}

        def _body(fake_bpy, _arm, _disarm, _rel, _slots):
            with tempfile.TemporaryDirectory() as td:
                ws, st = Path(td) / "ws", Path(td) / "st"
                ws.mkdir(); st.mkdir()
                part = ws / "doc.blend"
                part.write_bytes(b"BLENDER")
                host = _FakeHost(fake_bpy, scene, part, st)
                res = cycles_batch_render.render_stills_batch_in_worker(host, {
                    "shots": [
                        {"relative_output": "s0.jpg", "format": "JPEG"},
                        {"relative_output": "s1", "format": "SCENE"},
                    ],
                })
                self.assertEqual(seen_formats, [("JPEG", "RGB"), ("PNG", "RGBA")])
                self.assertEqual(res["renders"][1]["format"], "SCENE")
                self.assertTrue(res["renders"][1]["relative_path"].endswith(".png"))

        self._run_with_mock_blender(scene, prefs, _fake_render, _body)

    def test_flag_off_fallback_disables_prewarm_and_persistent_reuse(self):
        cam_a = _FakeObj("CamA", "CAMERA", session_uid=1)
        cam_b = _FakeObj("CamB", "CAMERA", session_uid=2)
        scene = _FakeScene([cam_a, cam_b], active_camera=cam_a)
        prefs = _FakeCyclesPrefs([_FakeDevice("RTX 4090", "OPTIX")])
        seen = []

        def _fake_render(_mode, **_kw):
            seen.append((scene.camera.name, scene.cycles.use_denoise_early_stop))
            Path(scene.render.filepath).write_bytes(_minimal_png_bytes(64, 64))
            return {"FINISHED"}

        def _body(fake_bpy, _arm_calls, _disarm_calls, release_calls, _slots):
            with tempfile.TemporaryDirectory() as td:
                ws, st = Path(td) / "ws", Path(td) / "st"
                ws.mkdir(); st.mkdir()
                part = ws / "doc.blend"
                part.write_bytes(b"BLENDER")
                host = _FakeHost(fake_bpy, scene, part, st)
                res = cycles_batch_render.render_stills_batch_in_worker(host, {
                    "shots": [
                        {"relative_output": "a.png", "camera": "CamA", "samples": 64},
                        {"relative_output": "b.png", "camera": "CamB", "samples": 16},
                    ],
                }, environ={"ANGELO_P2_CYCLES_PREWARM": "0"})
                self.assertFalse(res["persistent_reused"])
                self.assertNotIn("prewarm", res)
                self.assertEqual(prefs.get_devices_calls, 0)
                self.assertEqual(len(res["renders"]), 2)
                self.assertEqual(seen, [("CamA", False), ("CamB", True)])
                self.assertEqual(len(release_calls), 2)
                self.assertIs(scene.camera, cam_a)
                self.assertTrue(scene.cycles.use_denoise_early_stop)

        self._run_with_mock_blender(scene, prefs, _fake_render, _body)


if __name__ == "__main__":
    unittest.main()
