# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo v4.0.0 Stream 2 regression tests:
- Live Web Preview texture fidelity on connected-app session pages (Item 4)
- Automatic phone/device export budget warnings across GLB, VRM, FBX & asset_export (Item 11)
- Side-by-side Angelo builds across macOS, Windows, and Linux (Item 6b)
- Admin-only PreapprovedExternalApps managed policy + expiring pairing code connect (Item 3)
"""

import suite_isolation  # noqa: F401  First: never see a real provider login.

import io
import json
import os
import plistlib
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts/addons_core"
LAUNCHER = ROOT / "scripts/angelo/angelo_mcp.py"
if str(ADDON_PARENT) not in sys.path:
    sys.path.insert(0, str(ADDON_PARENT))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from angelo_agent import (  # noqa: E402
    app_policy,
    cli_client,
    device_budget,
    device_budget_eval,
    engine_export,
    external_clients,
    external_pairing,
    external_setup,
    grant_guard,
    managed_policy,
    session_page,
    state_paths,
    team_lock,
    v300_path_guard as path_guard,
    v330_asset_io_commit as io_commit,
    web_export_spec,
)
from angelo_agent.managed_policy import Policy  # noqa: E402
from test_native_device_budget import Asset, figure, prop  # noqa: E402


def _team_profile_json(pid="studio-phone-60", **budgets):
    return {
        "schema": 1,
        "id": pid,
        "name": "Studio Phone 60 fps",
        "fps": 60,
        "basis": "Studio target device measurement",
        "texture_formats": {"default": "ASTC_6x6", "normal": "ASTC_4x4"},
        "passes_per_primitive": 1,
        "max_texture_size": budgets.pop("max_texture_size", 1024),
        "budgets": {
            "triangles": budgets.get("triangles", 15000),
            "vertices": budgets.get("vertices"),
            "draw_calls": budgets.get("draw_calls", 4),
            "texture_memory_mb": budgets.get("texture_memory_mb", 4.0),
            "bones": budgets.get("bones", 64),
            "influences": budgets.get("influences", 4),
            "morph_targets": budgets.get("morph_targets", 8),
            "file_mb": budgets.get("file_mb"),
        },
    }


def _mock_scene_rig():
    """Duck-typed Blender scene objects (skinned mesh + armature + shader textures + shape keys + action)."""
    # Shader node graph: albedo -> Base Color, normal_img -> Normal Map -> Normal.
    bsdf = SimpleNamespace(type="BSDF_PRINCIPLED", outputs=[])
    nmap = SimpleNamespace(
        type="NORMAL_MAP",
        outputs=[SimpleNamespace(links=[SimpleNamespace(to_node=bsdf, to_socket=SimpleNamespace(name="Normal"))])],
    )
    tex_albedo = SimpleNamespace(
        type="TEX_IMAGE",
        image=SimpleNamespace(name="Body_Albedo.png", size=(2048, 2048), packed_file=SimpleNamespace(size=512_000)),
        outputs=[SimpleNamespace(links=[SimpleNamespace(to_node=bsdf, to_socket=SimpleNamespace(name="Base Color"))])],
    )
    tex_normal = SimpleNamespace(
        type="TEX_IMAGE",
        image=SimpleNamespace(name="Body_Normal.png", size=(2048, 2048), packed_file=SimpleNamespace(size=600_000)),
        outputs=[SimpleNamespace(links=[SimpleNamespace(to_node=nmap, to_socket=SimpleNamespace(name="Color"))])],
    )
    mat_body = SimpleNamespace(name="BodyMat", node_tree=SimpleNamespace(nodes=[tex_albedo, tex_normal, nmap, bsdf]))
    mat_cloth = SimpleNamespace(name="ClothMat", node_tree=SimpleNamespace(nodes=[tex_albedo, bsdf]))

    arm_bones = [SimpleNamespace(name=f"Bone_{i}", use_deform=True) for i in range(72)]
    arm_obj = SimpleNamespace(
        name="HeroRig", type="ARMATURE", session_uid=10,
        data=SimpleNamespace(bones=arm_bones), animation_data=None,
    )
    # 9000 quads = 18000 triangles; 6 influences on vertex 0; 10 non-Basis shape keys.
    verts = [
        SimpleNamespace(groups=[SimpleNamespace(group=g, weight=0.16) for g in range(6 if i == 0 else 2)])
        for i in range(100)
    ]
    polys = [SimpleNamespace(loop_total=4, material_index=(i % 2)) for i in range(9000)]
    key_blocks = [SimpleNamespace(name="Basis")] + [SimpleNamespace(name=f"Expr_{i}") for i in range(10)]
    fcurves = [SimpleNamespace(keyframe_points=[object()] * 60) for _ in range(12)]
    action = SimpleNamespace(fcurves=fcurves)
    mesh_obj = SimpleNamespace(
        name="HeroBody", type="MESH", session_uid=11,
        location=(0.0, 0.0, 0.0), rotation_euler=(0.0, 0.0, 0.0), scale=(1.0, 1.0, 1.0),
        hide_viewport=False, hide_select=False,
        hide_get=lambda view_layer=None: False, visible_get=lambda view_layer=None: True,
        modifiers=[SimpleNamespace(type="ARMATURE", object=arm_obj)],
        parent=arm_obj,
        vertex_groups=[SimpleNamespace(index=i, name=f"Bone_{i}") for i in range(72)],
        material_slots=[SimpleNamespace(material=mat_body), SimpleNamespace(material=mat_cloth)],
        data=SimpleNamespace(
            vertices=verts, polygons=polys, loop_triangles=None,
            materials=[mat_body, mat_cloth],
            shape_keys=SimpleNamespace(key_blocks=key_blocks),
        ),
        animation_data=SimpleNamespace(action=action, nla_tracks=[]),
    )
    return [arm_obj, mesh_obj]


class SessionPageTextureFidelityTests(unittest.TestCase):
    def test_session_page_preview_request_keeps_uncompressed_textures(self):
        self.assertEqual(session_page.PREVIEW_REQUEST, web_export_spec.PREVIEW_REQUEST)
        self.assertEqual(session_page.PREVIEW_REQUEST["textures"], "KEEP")


class DeviceBudgetEvalAndWiringTests(unittest.TestCase):
    def test_profile_folders_cross_platform_precedence(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            proj = home / "proj"
            for plat, env, expected_fragment in (
                ("darwin", {}, "Library/Application Support"),
                ("win32", {"APPDATA": str(home / "Roaming")}, "Roaming"),
                ("linux", {"XDG_CONFIG_HOME": str(home / "xdg")}, "xdg"),
            ):
                with self.subTest(platform=plat):
                    folders = device_budget_eval.profile_folders(
                        project_dir=proj, environ=env, platform=plat, home=home,
                    )
                    self.assertEqual(len(folders), 3)
                    self.assertTrue(folders[0].endswith("device_profiles"))
                    self.assertIn(expected_fragment.replace("/", os.sep), folders[1])
                    self.assertTrue(folders[1].endswith("device_profiles"))
                    self.assertEqual(Path(folders[2]), proj / "device_profiles")

    def test_shipped_profiles_never_pretend_pass_and_project_overrides_config(self):
        with tempfile.TemporaryDirectory() as cfg, tempfile.TemporaryDirectory() as proj:
            # No custom profile -> shipped profile has null budgets -> no_budget_set with info note.
            res_unset = device_budget_eval.evaluate_glb_export(prop(), project_dir=proj, config_dir=cfg)
            self.assertEqual(res_unset["status"], "no_budget_set")
            self.assertIsNone(res_unset["passed"])
            self.assertEqual(res_unset["findings"][0]["code"], "device_budget_unset")
            self.assertEqual(res_unset["findings"][0]["severity"], "info")
            self.assertEqual(device_budget_eval.warning_findings(res_unset), [])

            # Add user config profile (strict triangles=5000) and project profile override (triangles=10000).
            (Path(cfg) / "device_profiles").mkdir()
            (Path(proj) / "device_profiles").mkdir()
            (Path(cfg) / "device_profiles" / "studio.json").write_text(
                json.dumps(_team_profile_json("studio-phone", triangles=5000, draw_calls=10, texture_memory_mb=64, max_texture_size=2048)),
                encoding="utf-8",
            )
            res_cfg = device_budget_eval.evaluate_glb_export(prop(), project_dir=proj, config_dir=cfg)
            self.assertEqual(res_cfg["profile_id"], "studio-phone")
            self.assertEqual(res_cfg["status"], "over_budget")
            self.assertFalse(res_cfg["passed"])
            self.assertEqual(res_cfg["findings"][0]["code"], "device_budget_exceeded")
            self.assertIn("triangles", res_cfg["findings"][0]["message"])

            (Path(proj) / "device_profiles" / "studio.json").write_text(
                json.dumps(_team_profile_json("studio-phone", triangles=10000, draw_calls=10, texture_memory_mb=64, max_texture_size=2048)),
                encoding="utf-8",
            )
            res_proj = device_budget_eval.evaluate_glb_export(prop(), project_dir=proj, config_dir=cfg)
            self.assertEqual(res_proj["status"], "pass")
            self.assertTrue(res_proj["passed"])
            self.assertEqual(res_proj["findings"], [])

    def test_measure_scene_objects_evaluates_fbx_against_device_profile(self):
        objs = _mock_scene_rig()
        measured = device_budget_eval.measure_scene_objects(objs, file_bytes=2 * 2 ** 20)
        self.assertEqual(measured["triangles"], 18000)
        self.assertEqual(measured["vertices"], 100)
        self.assertEqual(measured["draw_calls"], 2)
        self.assertEqual(measured["bones"], {"largest_skin": 72, "skins": 1})
        self.assertEqual(measured["influences"], 6)
        self.assertEqual(measured["morph_targets"]["largest_mesh"], 10)
        self.assertEqual(measured["textures"]["count"], 2)
        roles = {img["name"]: img["roles"] for img in measured["textures"]["images"]}
        self.assertEqual(roles["Body_Albedo.png"], ["base_color"])
        self.assertEqual(roles["Body_Normal.png"], ["normal"])
        self.assertEqual(measured["animation_memory"]["clips"], 1)

        with tempfile.TemporaryDirectory() as cfg, tempfile.TemporaryDirectory() as proj:
            (Path(proj) / "device_profiles").mkdir()
            (Path(proj) / "device_profiles" / "phone.json").write_text(
                json.dumps(_team_profile_json("studio-phone-60")), encoding="utf-8",
            )
            ev = device_budget_eval.evaluate_scene_export(objs, file_bytes=2 * 2 ** 20, project_dir=proj, config_dir=cfg)
        self.assertEqual(ev["status"], "over_budget")
        self.assertFalse(ev["passed"])
        subjects = {f["subject"] for f in ev["findings"]}
        self.assertTrue({"triangles", "bones", "influences", "morph_targets", "texture_memory_mb", "max_texture_size"} <= subjects)
        tex_warn = next(f for f in ev["findings"] if f["subject"] == "texture_memory_mb")
        self.assertIn("Body_Normal.png", tex_warn["message"])
        self.assertIn("ASTC_4x4", tex_warn["message"])

    def test_asset_io_commit_attaches_budget_and_warnings_for_glb_and_fbx(self):
        with tempfile.TemporaryDirectory() as td:
            job = Path(td).resolve()
            (job / "device_profiles").mkdir()
            (job / "device_profiles" / "phone.json").write_text(
                json.dumps(_team_profile_json("studio-phone-60")), encoding="utf-8",
            )
            objs = _mock_scene_rig()
            mesh_obj = objs[1]
            scene = SimpleNamespace(objects=objs, view_layers=[SimpleNamespace()])
            vl = SimpleNamespace()

            glb_path = job / "hero.glb"
            with path_guard.server_confinement(job):
                glb_receipt = io_commit.run_export_now(
                    scene, vl, [mesh_obj],
                    {"path": str(glb_path), "format": "GLTF", "selection_only": True,
                     "project_dir": str(job), "config_dir": str(job / "no_cfg")},
                    exporter_fn=lambda fmt, p, sel, par: (p.write_bytes(figure()) and None) or {"FINISHED"},
                )
            self.assertEqual(glb_receipt["device_budget"]["status"], "over_budget")
            self.assertTrue(glb_receipt["warnings"])
            self.assertTrue(all(w["code"] == "device_budget_exceeded" for w in glb_receipt["warnings"]))

            fbx_path = job / "hero.fbx"
            with path_guard.server_confinement(job):
                fbx_receipt = io_commit.run_export_now(
                    scene, vl, objs,
                    {"path": str(fbx_path), "format": "FBX", "selection_only": True,
                     "project_dir": str(job), "config_dir": str(job / "no_cfg")},
                    exporter_fn=lambda fmt, p, sel, par: (p.write_bytes(b"Kaydara FBX" * 200) and None) or {"FINISHED"},
                )
            self.assertEqual(fbx_receipt["device_budget"]["status"], "over_budget")
            self.assertTrue(any(w["subject"] == "triangles" for w in fbx_receipt["warnings"]))

    def test_engine_export_wires_device_budget_into_glb_and_fbx_reports(self):
        import contextlib
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "device_profiles").mkdir()
            (root / "device_profiles" / "phone.json").write_text(
                json.dumps(_team_profile_json("studio-phone-60")), encoding="utf-8",
            )
            objs = _mock_scene_rig()
            fake_bpy = SimpleNamespace(
                data=SimpleNamespace(
                    filepath=str(root / "hero.blend"),
                    objects={o.name: o for o in objs},
                )
            )
            fake_ctx = SimpleNamespace(scene=SimpleNamespace(), evaluated_depsgraph_get=lambda: None)
            @contextlib.contextmanager
            def _preserve(*_a, **_k):
                yield fake_ctx
            @contextlib.contextmanager
            def _witness(_p, _s):
                yield

            for fmt, payload in (("GLB", figure()), ("FBX", b"Kaydara FBX" * 100)):
                out_path = str(root / f"out.{fmt.lower()}")
                def _fake_write(_w, p, _f, _o, _s, data=payload):
                    Path(p).write_bytes(data)
                    return len(data), []
                with self.subTest(fmt=fmt), \
                        mock.patch.dict(sys.modules, {"bpy": fake_bpy}), \
                        mock.patch.object(engine_export, "preserve", _preserve), \
                        mock.patch.object(engine_export, "_write", _fake_write), \
                        mock.patch.object(engine_export, "_source", lambda *a, **k: SimpleNamespace()), \
                        mock.patch.object(engine_export, "readback",
                                          lambda *a, **k: {"verified": True, "findings": [], "importer": fmt, "clips": [], "ms": 1.0}), \
                        mock.patch.object(engine_export.engine_preflight, "resolve_format", lambda t, f: fmt), \
                        mock.patch.object(engine_export.engine_preflight, "run",
                                          lambda *a, **k: ({"findings": [], "target": "UNITY", "format": fmt},
                                                           {"exported": [o.name for o in objs]}, {})), \
                        mock.patch("angelo_agent.engine_export_files.witness_readback", _witness):
                    rep = engine_export.export(None, out_path, {"target": "UNITY", "format": fmt,
                                                                "config_dir": str(root / "empty_cfg")})
                self.assertEqual(rep["verdict"], "warnings")
                self.assertEqual(rep["device_budget"]["status"], "over_budget")
                self.assertTrue(any(f["code"] == "device_budget_exceeded" for f in rep["readback"]["findings"]))
                agent_rep = engine_export.for_agent(rep)
                self.assertEqual(agent_rep["device_budget"]["status"], "over_budget")
                self.assertTrue(any(r["code"] == "device_budget_exceeded" for r in agent_rep["readback"]["rules"]))

    def test_vrm_export_surfaces_device_budget_warnings(self):
        import contextlib
        from test_native_vrm_export import _build_synthetic_glb
        raw_glb, payload = _build_synthetic_glb()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            out_vrm = str(root / "avatar.vrm")
            fake_arm = SimpleNamespace(name="Rig", data=SimpleNamespace(pose_position="REST"))
            payload = dict(payload, armature=fake_arm, facing_y=-1.0)
            fake_bpy = SimpleNamespace(
                types=SimpleNamespace(EXPORT_SCENE_OT_gltf=object),
                data=SimpleNamespace(filepath=str(root / "avatar.blend")),
                ops=SimpleNamespace(),
            )
            fake_ctx = SimpleNamespace(view_layer=SimpleNamespace(update=lambda: None))
            @contextlib.contextmanager
            def _preserve(*_a, **_k):
                yield fake_ctx
            @contextlib.contextmanager
            def _bridged(*_a, **_k):
                yield

            with mock.patch.dict(sys.modules, {"bpy": fake_bpy}):
                sys.modules.pop("angelo_agent.vrm_export", None)
                from angelo_agent import vrm_export
                with mock.patch.object(vrm_export, "preserve", _preserve), \
                        mock.patch.object(vrm_export, "bridged_toon_materials", _bridged), \
                        mock.patch.object(vrm_export, "gather_vrm_payload",
                                          lambda *a, **k: ({"armature": "Rig"}, payload, [])), \
                        mock.patch.object(vrm_export, "validate_vrm_facts",
                                          lambda *a, **k: {"valid": True, "verdict": "clean", "findings": []}), \
                        mock.patch.object(vrm_export, "_run_gltf_stage", lambda *a, **k: raw_glb):
                    rep = vrm_export.export_vrm(
                        None, out_vrm, spec_version="1.0",
                        device_profile="phone-ios-60fps",
                        budget_overrides={"bones": 5},
                        project_dir=str(root), config_dir=str(root / "no_cfg"),
                    )
            self.assertTrue(rep["verified"])
            self.assertEqual(rep["verdict"], "warnings")
            self.assertEqual(rep["device_budget"]["status"], "over_budget")
            self.assertTrue(any(f["code"] == "device_budget_exceeded" and f["subject"] == "bones"
                                for f in rep["readback"]["findings"]))


class SideBySideBuildsTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="angelo-sbs-"))
        self.addCleanup(shutil.rmtree, self.home, True)

    def test_server_name_validation_and_env_resolution(self):
        self.assertEqual(external_setup.resolve_server_name(None, {}), "angelo")
        self.assertEqual(external_setup.resolve_server_name("angelo-v4", {}), "angelo-v4")
        self.assertEqual(external_setup.resolve_server_name(None, {"ANGELO_MCP_SERVER_NAME": "angelo-beta"}), "angelo-beta")
        self.assertEqual(external_setup.resolve_server_name(None, {"ANGELO_PROFILE": "v4"}), "angelo-v4")
        self.assertEqual(external_setup.resolve_server_name(None, {"ANGELO_PROFILE": "angelo-rc1"}), "angelo-rc1")
        for bad in ("../evil", "angelo v4", "-leading", "[table]", "a.b", "a" * 33):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                external_setup.resolve_server_name(bad, {})

    def test_coexistence_across_all_clients_and_platforms(self):
        py_v3 = "/opt/angelo-3.3.2/python3"
        py_v4 = "/opt/angelo-4.0.0/python3"
        st_v3 = self.home / "state-v332"
        st_v4 = self.home / "state-v400"
        for plat, env in (
            ("darwin", {}),
            ("win32", {"APPDATA": str(self.home / "AppData/Roaming"), "LOCALAPPDATA": str(self.home / "AppData/Local")}),
            ("linux", {"XDG_CONFIG_HOME": str(self.home / ".config")}),
        ):
            for app in ("codex", "cursor", "vscode", "claude_desktop"):
                with self.subTest(platform=plat, app=app):
                    external_setup.connect(app, py_v3, st_v3, server_name="angelo", home=self.home, environ=env, platform=plat)
                    external_setup.connect(app, py_v4, st_v4, server_name="angelo-v4", home=self.home, environ=env, platform=plat)
                    self.assertTrue(external_setup.has_entry(app, home=self.home, environ=env, platform=plat, server_name="angelo"))
                    self.assertTrue(external_setup.has_entry(app, home=self.home, environ=env, platform=plat, server_name="angelo-v4"))
                    self.assertEqual(external_setup.elsewhere(app, py_v3, st_v3, home=self.home, environ=env, platform=plat, server_name="angelo"), "")
                    self.assertEqual(external_setup.elsewhere(app, py_v4, st_v4, home=self.home, environ=env, platform=plat, server_name="angelo-v4"), "")
                    # Disconnect v4 only; v3 remains untouched.
                    self.assertTrue(external_setup.disconnect(app, server_name="angelo-v4", home=self.home, environ=env, platform=plat))
                    self.assertTrue(external_setup.has_entry(app, home=self.home, environ=env, platform=plat, server_name="angelo"))
                    self.assertFalse(external_setup.has_entry(app, home=self.home, environ=env, platform=plat, server_name="angelo-v4"))

        # Claude Code uses custom server_name on user scope.
        calls = []
        def _fake_run(argv, **_k):
            calls.append(argv)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        external_setup.connect("claude_code", py_v4, st_v4, server_name="angelo-v4", home=self.home,
                               environ={}, platform="darwin", run=_fake_run,
                               which=lambda n: "/usr/local/bin/claude" if n == "claude" else None)
        self.assertEqual(calls[0][1:], ["mcp", "remove", "--scope", "user", "angelo-v4"])
        self.assertEqual(calls[1][1:6], ["mcp", "add", "--scope", "user", "angelo-v4"])
        # Snippet honors server_name for DeepSeek YAML & generic JSON too.
        dsh = external_setup.snippet("deepseek_harness", py_v4, st_v4, server_name="angelo-v4")
        self.assertIn("id: mcp-angelo-v4", dsh)
        self.assertIn("serverName: angelo-v4", dsh)


class ManagedPolicyPreapprovalAndPairingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="angelo-pair-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.state = self.tmp / "state"
        managed_policy.reset(Policy())
        self.addCleanup(managed_policy.reset)

    def test_preapproved_apps_only_from_machine_wide_admin_policy_all_os(self):
        # 1. macOS: device plist allowed; user plist ignored for PreapprovedExternalApps.
        mac_dir = self.tmp / "mac_prefs"
        mac_dir.mkdir()
        (mac_dir / (managed_policy.DOMAIN + ".plist")).write_bytes(plistlib.dumps({"AllowVoice": True}))
        (mac_dir / "alice").mkdir()
        (mac_dir / "alice" / (managed_policy.DOMAIN + ".plist")).write_bytes(
            plistlib.dumps({"PreapprovedExternalApps": ["codex"]})
        )
        with mock.patch.object(managed_policy, "MAC_DIRECTORY", str(mac_dir)):
            pol_user = managed_policy.load("darwin", {}, mac=lambda: managed_policy.mac_sources(user="alice"))
        self.assertEqual(pol_user.preapproved_external_apps, (), "per-user macOS plist must NOT preapprove apps")

        (mac_dir / (managed_policy.DOMAIN + ".plist")).write_bytes(
            plistlib.dumps({"PreapprovedExternalApps": ["claude_code", "Codex"]})
        )
        with mock.patch.object(managed_policy, "MAC_DIRECTORY", str(mac_dir)):
            pol_dev = managed_policy.load("darwin", {}, mac=lambda: managed_policy.mac_sources(user="alice"))
        self.assertEqual(pol_dev.preapproved_external_apps, ("claude_code", "codex"))
        self.assertEqual(pol_dev.problems, ())

        # 2. Windows: HKLM allowed; HKCU rejected for PreapprovedExternalApps.
        class _FakeReg:
            HKEY_LOCAL_MACHINE, HKEY_CURRENT_USER = "HKLM", "HKCU"
            KEY_READ, KEY_WOW64_64KEY = 1, 2
            REG_SZ, REG_EXPAND_SZ, REG_DWORD, REG_MULTI_SZ = 1, 2, 4, 7
            def __init__(self, values):
                self.values = values
            def OpenKey(self, hive, path, _r, _a):  # noqa: N802
                if hive not in self.values:
                    raise FileNotFoundError(2, path)
                return hive
            def EnumValue(self, key, index):  # noqa: N802
                try:
                    return self.values[key][index]
                except IndexError:
                    raise OSError("done") from None
            def CloseKey(self, _k):  # noqa: N802
                pass

        reg_hkcu = _FakeReg({"HKCU": [("PreapprovedExternalApps", ["codex"], 7)]})
        pol_hkcu = managed_policy.load("win32", {}, windows=lambda: managed_policy.windows_sources(reg_hkcu))
        self.assertEqual(pol_hkcu.preapproved_external_apps, (), "Windows HKCU must NOT preapprove apps")

        reg_hklm = _FakeReg({"HKLM": [("PreapprovedExternalApps", ["codex", "cursor"], 7)],
                             "HKCU": [("PreapprovedExternalApps", ["claude_code"], 7)]})
        pol_hklm = managed_policy.load("win32", {}, windows=lambda: managed_policy.windows_sources(reg_hklm))
        self.assertEqual(pol_hklm.preapproved_external_apps, ("codex", "cursor"))

        # 3. Linux /etc/angelo/policy.json allowed; ANGELO_POLICY_FILE rejected into ignored!
        user_file = self.tmp / "user_policy.json"
        user_file.write_text(json.dumps({"PreapprovedExternalApps": ["claude_code"]}), encoding="utf-8")
        pol_env = managed_policy.load(
            "linux", {"ANGELO_POLICY_FILE": str(user_file)},
            read_json=lambda p: None if p == managed_policy.LINUX_FILE else managed_policy._read_json(p),
        )
        self.assertEqual(pol_env.preapproved_external_apps, ())
        self.assertIn("PreapprovedExternalApps", pol_env.ignored)
        self.assertEqual(pol_env.problems, ())

        pol_linux = managed_policy.load(
            "linux", {},
            read_json=lambda p: {"PreapprovedExternalApps": ["claude_code"]} if p == managed_policy.LINUX_FILE else None,
        )
        self.assertEqual(pol_linux.preapproved_external_apps, ("claude_code",))

        # 4. Invalid values fail closed: admit NO apps and report in Policy.problems.
        for bad in (["codex", "bogus_app"], 42, "", [123], {"codex": True}):
            with self.subTest(bad=bad):
                pol_bad = managed_policy.combine([(managed_policy.LINUX_FILE, {"PreapprovedExternalApps": bad})])
                self.assertEqual(pol_bad.preapproved_external_apps, ())
                self.assertIn("PreapprovedExternalApps", pol_bad.problems)
                self.assertFalse(external_pairing.auto_connect_allowed(pol_bad, "codex"))

    def test_admin_preapproved_connect_honors_trust_floors_and_audit(self):
        pol = managed_policy.combine([(managed_policy.LINUX_FILE, {
            "PreapprovedExternalApps": ["codex"],
            "RequireAskForEdits": True,
        })])
        self.assertTrue(external_pairing.auto_connect_allowed(pol, "codex"))
        self.assertFalse(external_pairing.auto_connect_allowed(pol, "claude_code"))

        # auto_bounded is never allowed for unattended connect.
        with self.assertRaises(ValueError):
            external_pairing.connect_preapproved(self.state, "codex", mode="auto_bounded", policy=pol)

        res = external_pairing.connect_preapproved(self.state, "codex", mode="ask", policy=pol)
        self.assertTrue(res["ok"])
        self.assertEqual(res["approval"], "ASK")
        loaded = external_clients.AppRegistry(self.state).load()
        self.assertEqual(loaded["codex"]["approval"], "ASK")
        self.assertIsNotNone(external_clients.AppRegistry(self.state).key("codex"))

        # AllowExternalAppSteering=False clamps even "ask" down to READ_ONLY.
        pol_look = managed_policy.combine([(managed_policy.LINUX_FILE, {
            "PreapprovedExternalApps": ["codex"],
            "AllowExternalAppSteering": False,
        })])
        res_look = external_pairing.connect_preapproved(self.state, "codex", mode="ask", policy=pol_look)
        self.assertEqual(res_look["approval"], "READ_ONLY")
        self.assertEqual(external_clients.AppRegistry(self.state).load()["codex"]["approval"], "READ_ONLY")

        # Non-preapproved app is refused and audited.
        with self.assertRaises(external_pairing.PairingError):
            external_pairing.connect_preapproved(self.state, "claude_code", mode="ask", policy=pol)
        audit_lines = (self.state / "mcp" / external_pairing.AUDIT_FILE).read_text(encoding="utf-8").splitlines()
        events = [json.loads(line)["event"] for line in audit_lines]
        self.assertIn("preapproved_connect", events)
        self.assertIn("preapproved_connect_refused", events)

    def test_expiring_single_use_pairing_code_security_and_cli(self):
        # 1. create_pairing_code is guarded by grant_guard.entry; agent scripts are refused!
        self.assertIn("angelo_agent.external_pairing.create_pairing_code", grant_guard.ENTRIES)
        with grant_guard.agent_script():
            with self.assertRaises(grant_guard.Refused):
                external_pairing.create_pairing_code(self.state, "codex")
            with self.assertRaises(grant_guard.Refused):
                external_pairing.redeem_pairing_code(self.state, "ANG-fake", "codex")
            with self.assertRaises(grant_guard.Refused):
                external_pairing.connect_preapproved(self.state, "codex")

        # 2. Mint a code; verify plaintext code is NOT stored on disk and file is owner-only.
        created = external_pairing.create_pairing_code(self.state, "codex", ttl_seconds=60, mode="ask", now=1000.0)
        code = created["code"]
        store_path = self.state / "mcp" / external_pairing.PAIRING_FILE
        raw_store = store_path.read_text(encoding="utf-8")
        self.assertNotIn(code, raw_store, "plaintext pairing code must NEVER be stored on disk")
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(store_path.stat().st_mode), 0o600)

        # 3. Wrong app fails without burning valid app's code.
        with self.assertRaises(external_pairing.PairingError):
            external_pairing.redeem_pairing_code(self.state, code, "claude_code", now=1010.0)

        # 4. Expired code fails.
        expired = external_pairing.create_pairing_code(self.state, "cursor", ttl_seconds=10, mode="read_only", now=1000.0)
        with self.assertRaises(external_pairing.PairingError):
            external_pairing.redeem_pairing_code(self.state, expired["code"], "cursor", now=1015.0)

        # 5. Valid single-use redemption via CLI launcher (angelo_mcp.py --pair) succeeds once, fails on replay!
        proc1 = subprocess.run(
            [sys.executable, "-I", str(LAUNCHER), "--pair", code, "--app", "codex", "--state-dir", str(self.state)],
            capture_output=True, text=True, check=False,
        )
        # Note: created used now=1000.0 (past wall clock), so mint a live wall-clock code for real subprocess test.
        self.assertNotEqual(proc1.returncode, 0, "past-timestamped code must fail wall-clock expiry check")

        live = external_pairing.create_pairing_code(self.state, "codex", ttl_seconds=300, mode="ask")
        proc_ok = subprocess.run(
            [sys.executable, "-I", str(LAUNCHER), "--pair", live["code"], "--app", "codex", "--state-dir", str(self.state)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc_ok.returncode, 0, proc_ok.stderr)
        out = json.loads(proc_ok.stdout)
        self.assertTrue(out["ok"])
        self.assertEqual(out["approval"], "ASK")
        self.assertEqual(external_clients.AppRegistry(self.state).load()["codex"]["approval"], "ASK")

        # Replay of exact same code MUST fail!
        proc_replay = subprocess.run(
            [sys.executable, "-I", str(LAUNCHER), "--pair", live["code"], "--app", "codex", "--state-dir", str(self.state)],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc_replay.returncode, 4)

        # --yes MUST be strictly forbidden!
        for flag in ("--yes", "-y"):
            proc_yes = subprocess.run(
                [sys.executable, "-I", str(LAUNCHER), flag, "--auto-connect", "--app", "codex", "--state-dir", str(self.state)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(proc_yes.returncode, 2)

        # World-readable pairing store is refused on POSIX.
        if os.name != "nt":
            live2 = external_pairing.create_pairing_code(self.state, "cursor", ttl_seconds=300, mode="read_only")
            os.chmod(store_path, 0o644)
            with self.assertRaises(external_pairing.PairingError):
                external_pairing.redeem_pairing_code(self.state, live2["code"], "cursor")

    def test_p1_5_label_hijack_refused_and_reconnect_keeps_stricter_floor_and_goal_ended(self):
        registry = external_clients.AppRegistry(self.state)
        registry.connect("claude_code", name="claude-code", approval="READ_ONLY")
        registry.record_end("claude-code", "READ_ONLY", goal_ended=True)
        original_key = registry.key("claude-code")

        # Direct AppRegistry.connect for a different app kind with existing label MUST refuse and not rotate key.
        with self.assertRaises(PermissionError):
            registry.connect("codex", name="claude-code", approval="ASK")
        self.assertEqual(registry.key("claude-code"), original_key)
        self.assertEqual(registry.load()["claude-code"]["app"], "claude_code")

        # Unattended --auto-connect for codex targeting claude-code label MUST refuse.
        pol = managed_policy.combine([(managed_policy.LINUX_FILE, {"PreapprovedExternalApps": ["codex", "claude_code"]})])
        with self.assertRaises(external_pairing.PairingError):
            external_pairing.connect_preapproved(self.state, "codex", mode="ask", client="claude-code", policy=pol)
        self.assertEqual(registry.key("claude-code"), original_key)
        self.assertEqual(registry.load()["claude-code"]["app"], "claude_code")

        # Pairing code creation targeting another app's label refuses early; late conflict refuses before consuming.
        with self.assertRaises(external_pairing.PairingError):
            external_pairing.create_pairing_code(self.state, "codex", client="claude-code")
        late = external_pairing.create_pairing_code(self.state, "codex", client="shared-slot", ttl_seconds=300)
        registry.connect("cursor", name="shared-slot")
        cursor_key = registry.key("shared-slot")
        with self.assertRaises(external_pairing.PairingError):
            external_pairing.redeem_pairing_code(self.state, late["code"], "codex")
        self.assertEqual(registry.load()["shared-slot"]["app"], "cursor")
        self.assertEqual(registry.key("shared-slot"), cursor_key)

        # Same-app reconnect keeps stricter READ_ONLY floor (never weakens to ASK) and preserves goal_ended!
        res = external_pairing.connect_preapproved(self.state, "claude_code", mode="ask", client="claude-code", policy=pol)
        self.assertEqual(res["approval"], "READ_ONLY")
        rec = registry.load()["claude-code"]
        self.assertEqual(rec["approval"], "READ_ONLY")
        self.assertTrue(rec.get("goal_ended"))

        # Even interactive reconnect (approval=None) retains stricter READ_ONLY floor and goal_ended.
        registry.connect("claude_code", name="claude-code")
        rec2 = registry.load()["claude-code"]
        self.assertEqual(rec2["approval"], "READ_ONLY")
        self.assertTrue(rec2.get("goal_ended"))

    def test_p2_4_clients_json_mutations_hold_cross_platform_file_lock(self):
        import threading
        registry = external_clients.AppRegistry(self.state)
        registry.connect("codex")
        registry.connect("claude_code")

        # Holding clients.lock blocks concurrent mutating calls until timeout.
        with team_lock.held(self.state / "mcp", timeout=2.0, name=external_clients.CLIENTS_LOCK):
            with mock.patch.object(external_clients, "LOCK_TIMEOUT", 0.15):
                with self.assertRaises(team_lock.LockTimeout):
                    registry.connect("cursor")
                with self.assertRaises(team_lock.LockTimeout):
                    registry.disconnect("codex")
                with self.assertRaises(team_lock.LockTimeout):
                    registry.record_end("codex", "READ_ONLY", goal_ended=True)

        # Concurrent connect + disconnect across threads never loses either update.
        errors = []
        def _do_connect():
            try:
                registry.connect("cursor")
            except BaseException as exc:
                errors.append(exc)
        def _do_disconnect():
            try:
                registry.disconnect("codex")
            except BaseException as exc:
                errors.append(exc)
        t1, t2 = threading.Thread(target=_do_connect), threading.Thread(target=_do_disconnect)
        t1.start(); t2.start(); t1.join(5); t2.join(5)
        self.assertEqual(errors, [])
        loaded = registry.load()
        self.assertIn("cursor", loaded)
        self.assertNotIn("codex", loaded)
        self.assertIn("claude-code", loaded)

    def test_p1_6_separate_hmac_secret_prevents_forging_codes_json_alone(self):
        import hashlib, hmac
        created = external_pairing.create_pairing_code(self.state, "codex", ttl_seconds=300, mode="ask")
        secret_path = self.state / "mcp" / external_pairing.PAIRING_SECRET_FILE
        store_path = self.state / "mcp" / external_pairing.PAIRING_FILE
        self.assertTrue(secret_path.is_file())
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(secret_path.stat().st_mode), 0o600)

        # Forging a record in pairing_codes.json using only the salt (without server secret) MUST fail!
        forged_code = "ANG-forged-no-secret"
        salt_hex = "ab" * 32
        naive_digest = hmac.new(
            bytes.fromhex(salt_hex), f"angelo-pair/1\n{forged_code}".encode("utf-8"), hashlib.sha256,
        ).hexdigest()
        data = json.loads(store_path.read_text(encoding="utf-8"))
        data["codes"].append({
            "id": "forged1234", "app": "codex", "client": "codex", "mode": "ask",
            "salt": salt_hex, "digest": naive_digest, "created_at": 1.0, "expires_at": 9999999999.0, "used": False,
        })
        store_path.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(external_pairing.PairingError):
            external_pairing.redeem_pairing_code(self.state, forged_code, "codex")

        # World-readable secret file fails closed on POSIX.
        if os.name != "nt":
            os.chmod(secret_path, 0o644)
            with self.assertRaises(external_pairing.PairingError):
                external_pairing.redeem_pairing_code(self.state, created["code"], "codex")
            os.chmod(secret_path, 0o600)

        # Missing secret file fails closed.
        secret_path.unlink()
        with self.assertRaises(external_pairing.PairingError):
            external_pairing.redeem_pairing_code(self.state, created["code"], "codex")

    def test_p2_1_guarded_pair_code_operator_requires_person_click_and_copies_command(self):
        import angelo_guard_twin
        from blender_stand_in import StandIn
        with StandIn(["ui", "external_pairing_ui"]) as mods:
            ep_ui = mods["external_pairing_ui"]
            op_cls = ep_ui.ANGELO_OT_external_app_pair_code
            guard = sys.modules["angelo_agent.grant_guard"]
            self.assertEqual(op_cls.bl_idname, "angelo.external_app_pair_code")
            self.assertIn("angelo.external_app_pair_code", guard.REGISTRY)
            self.assertFalse(guard.REGISTRY["angelo.external_app_pair_code"])
            self.assertTrue(op_cls.bl_label and op_cls.bl_description)

            angelo_guard_twin.strict()
            self.addCleanup(angelo_guard_twin.strict, False)
            angelo_guard_twin.reset()
            self.addCleanup(angelo_guard_twin.reset)

            reports = []
            ctx = SimpleNamespace(window_manager=SimpleNamespace(clipboard=""))
            op = op_cls()
            op.app, op.mode, op.client, op.ttl_seconds = "codex", "ask", "", 120
            op.report = lambda kind, msg: reports.append((set(kind), msg))

            with mock.patch.object(ep_ui, "_state", lambda: str(self.state)):
                # Unclicked direct call is refused!
                self.assertEqual(op_cls.execute(op, ctx), {'CANCELLED'})
                self.assertEqual(ctx.window_manager.clipboard, "")
                # Person's click ticket succeeds and copies --pair command.
                angelo_guard_twin.press("angelo.external_app_pair_code", guard.UI_TICKET)
                reports.clear()
                self.assertEqual(op_cls.execute(op, ctx), {'FINISHED'})
                clip = ctx.window_manager.clipboard
                self.assertIn("--pair ", clip)
                self.assertIn("--app codex", clip)
                self.assertTrue(any({'INFO'} == k and "ANG-" in m for k, m in reports))

    def test_p2_2_listener_status_honesty_when_listener_off_or_live(self):
        pol = managed_policy.combine([(managed_policy.LINUX_FILE, {"PreapprovedExternalApps": ["codex"]})])
        # No endpoint.json -> listening is False with actionable reason.
        res_off = external_pairing.connect_preapproved(self.state, "codex", mode="ask", policy=pol, environ={})
        self.assertTrue(res_off["ok"])
        self.assertFalse(res_off["listening"])
        self.assertIn("Preferences", res_off["listening_reason"])

        # Kill switch disables listener.
        res_kill = external_pairing.connect_preapproved(
            self.state, "codex", mode="ask", policy=pol, environ={"ANGELO_DISABLE_LOCAL_CLI": "1"},
        )
        self.assertFalse(res_kill["listening"])
        self.assertIn("ANGELO_DISABLE_LOCAL_CLI=1", res_kill["listening_reason"])

        # Policy AllowLocalCLIAccess=False -> listener_status reports organization policy.
        pol_off = managed_policy.combine([(managed_policy.LINUX_FILE, {"AllowLocalCLIAccess": False})])
        is_on, why = external_pairing.listener_status(self.state, policy=pol_off, environ={})
        self.assertFalse(is_on)
        self.assertIn("organization policy", why)

        # Valid private endpoint.json with dead PID -> listening False (stale).
        cli_dir = self.state / "cli"
        cli_dir.mkdir(parents=True, mode=0o700)
        ep_path = cli_dir / "endpoint.json"
        fake_sock = cli_dir / "angelo.sock"
        fake_sock.write_text("", encoding="utf-8")
        ep_rec = {
            "cli_protocol": 2, "pid": os.getpid(), "instance": "inst1", "token": "ab" * 32,
            **({"pipe": r"\\.\pipe\angelo-cli-" + "cd" * 16} if sys.platform == "win32" else {"socket": str(fake_sock)}),
        }
        ep_path.write_text(json.dumps(ep_rec), encoding="utf-8")
        if os.name != "nt":
            os.chmod(ep_path, 0o600)
        with mock.patch.object(external_pairing.engine_link_protocol, "process_alive", return_value=False):
            is_dead, dead_why = external_pairing.listener_status(self.state, policy=pol, environ={})
            self.assertFalse(is_dead)
            self.assertIn("not running", dead_why)

        # Live PID + valid transport -> listening True, empty reason!
        with mock.patch.object(external_pairing.engine_link_protocol, "process_alive", return_value=True), \
                mock.patch.object(external_pairing.stat, "S_ISSOCK", return_value=True):
            res_live = external_pairing.connect_preapproved(self.state, "codex", mode="ask", policy=pol, environ={})
            self.assertTrue(res_live["listening"])
            self.assertEqual(res_live["listening_reason"], "")

    def test_p2_3_unified_profile_state_dir_across_app_cli_setup_and_launcher(self):
        home = self.tmp / "home"
        for plat, base_env in (
            ("darwin", {}),
            ("win32", {"APPDATA": str(home / "AppData" / "Roaming")}),
            ("linux", {"XDG_CONFIG_HOME": str(home / ".config")}),
        ):
            with self.subTest(platform=plat):
                env_prof = dict(base_env, ANGELO_PROFILE="v4")
                ov_path, ov_var = state_paths.state_override(env_prof, platform=plat, home=home)
                setup_path = external_setup.resolve_state_directory(None, environ=env_prof, platform=plat, home=home)
                slug_path = external_setup.resolve_state_directory(
                    None, server_name="angelo-v4", environ=base_env, platform=plat, home=home,
                )
                self.assertEqual(ov_var, "ANGELO_PROFILE")
                self.assertEqual(ov_path, setup_path)
                self.assertEqual(ov_path, slug_path)
                self.assertTrue(ov_path.name == "angelo-agent-angelo-v4")

                # Explicit ANGELO_STATE_DIR always wins over ANGELO_PROFILE.
                explicit = self.tmp / "explicit-state"
                env_exp = dict(env_prof, ANGELO_STATE_DIR=str(explicit))
                self.assertEqual(state_paths.state_override(env_exp, platform=plat, home=home)[0], explicit)
                self.assertEqual(external_setup.resolve_state_directory(None, environ=env_exp, platform=plat, home=home), explicit)

        # BLENDER_USER_CONFIG + ANGELO_PROFILE agrees across state_override, cli_client, external_setup, and --pair!
        cfg = self.tmp / "cfg"
        cfg.mkdir()
        env_cfg = {"BLENDER_USER_CONFIG": str(cfg), "ANGELO_PROFILE": "v4"}
        expected = cfg / "angelo-agent-angelo-v4"
        self.assertEqual(state_paths.state_override(env_cfg)[0], expected)
        self.assertEqual(cli_client.default_state_directory(env_cfg), expected)
        self.assertEqual(external_setup.resolve_state_directory(None, server_name="angelo-v4",
                                                                environ={"BLENDER_USER_CONFIG": str(cfg)}), expected)
        created = external_pairing.create_pairing_code(expected, "codex", ttl_seconds=300)
        proc = subprocess.run(
            [sys.executable, "-I", str(LAUNCHER), "--pair", created["code"], "--app", "codex", "--server-name", "angelo-v4"],
            env=dict(os.environ, BLENDER_USER_CONFIG=str(cfg)),
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        parsed = json.loads(proc.stdout)
        self.assertEqual(Path(parsed["state_dir"]), expected)
        self.assertIn("codex", external_clients.AppRegistry(expected).load())

    def test_p3_audit_log_capped_atomically_to_max_bytes_and_lines(self):
        root = self.state / "mcp"
        root.mkdir(parents=True, mode=0o700)
        audit_path = root / external_pairing.AUDIT_FILE
        filler = "x" * 450
        with open(audit_path, "wb") as handle:
            for i in range(1400):
                handle.write((json.dumps({"seq": i, "pad": filler}) + "\n").encode("utf-8"))
        self.assertGreater(audit_path.stat().st_size, external_pairing.MAX_AUDIT_BYTES)

        external_pairing._append_audit(self.state, "newest_event", ok=True, seq=9999)
        final_bytes = audit_path.read_bytes()
        self.assertLessEqual(len(final_bytes), external_pairing.MAX_AUDIT_BYTES)
        lines = final_bytes.decode("utf-8").splitlines()
        self.assertLessEqual(len(lines), external_pairing.MAX_AUDIT_LINES)
        self.assertEqual(json.loads(lines[-1])["event"], "newest_event")
        self.assertEqual(json.loads(lines[-1])["seq"], 9999)
        self.assertGreater(json.loads(lines[0])["seq"], 0, "oldest lines were trimmed")

    def test_p2_b_settings_import_excludes_side_by_side_profile_state_folders(self):
        from angelo_agent import settings_import
        old_root = self.tmp / "prev_version"
        cfg = old_root / "config"
        cfg.mkdir(parents=True)
        ignore = settings_import.previous_ignore(str(old_root))
        names = ["userpref.blend", "angelo-agent", "angelo-agent-angelo-v4", "toonlab-agent-old", "bookmarks.txt"]
        skipped = ignore(str(cfg), names)
        self.assertIn("angelo-agent", skipped)
        self.assertIn("angelo-agent-angelo-v4", skipped)
        self.assertIn("toonlab-agent-old", skipped)
        self.assertNotIn("userpref.blend", skipped)
        self.assertNotIn("bookmarks.txt", skipped)


if __name__ == "__main__":
    unittest.main()
