# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo v4.0.0 Agent Discoverability, Unreal 5.9 visibility, Hair/Anime/VRoid routing & MCP guides tests."""

import suite_isolation  # noqa: F401

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
ADDON_PARENT = ROOT / "scripts/addons_core"
SCRIPTS_ANGELO = ROOT / "scripts/angelo"
for _p in (str(ADDON_PARENT), str(SCRIPTS_ANGELO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from angelo_agent import (  # noqa: E402
    action_signature_card as asc,
    agent_catalog_ux,
    agent_discovery_guides as guides,
    agent_guidance,
    antigravity_turns,
    claude_direct_text,
    claude_text,
    cli_client,
    codex_reference,
    codex_text,
    external_mcp,
    external_mcp_tools,
    feature_guide,
    headless_mcp_contract,
    job_chat,
    scene_settings,
    system_readiness,
    v330_tools_registry,
)
from angelo_agent.external_clients import AppRegistry  # noqa: E402
from angelo_agent.studios.render_queue import spec as render_queue_spec  # noqa: E402
import angelo_server_mcp  # noqa: E402


class UnrealVisibilityAndReadinessTests(unittest.TestCase):
    def test_unreal_59_visible_across_all_runtime_prompts_and_registries(self):
        self.assertIn("ANGELO_UNREAL", agent_guidance.BLENDER_API_FACTS)
        self.assertIn("no Epic binaries bundled", agent_guidance.BLENDER_API_FACTS)
        self.assertIn("ANGELO_UNREAL", codex_reference.scene_settings_line())
        self.assertIn("ANGELO_UNREAL", render_queue_spec.RENDER_ENGINE_OVERRIDES)
        self.assertEqual(job_chat.ENGINE_NAMES["ANGELO_UNREAL"], "Unreal 5.9")

        acp_ctx = SimpleNamespace(
            base_instructions=None, allowed_tools=None, instructions="",
            state={"messages": []}, settings={}, models=[],
        )
        runtime_texts = {
            "claude_base": claude_text.CLAUDE_BASE_INSTRUCTIONS,
            "claude_direct": claude_text.CLAUDE_BASE_INSTRUCTIONS + claude_direct_text.for_tools(None),
            "codex_code_mode": codex_text.codex_instructions(short_identifiers=True, deferred=True, plan=False, team=True),
            "codex_plan_mode": codex_text.codex_instructions(short_identifiers=True, deferred=True, plan=True, team=True),
            "codex_voice": codex_text.INSTRUCTIONS,
            "antigravity_acp": antigravity_turns.instructions(acp_ctx),
            "mcp_compact": external_mcp_tools.app_tools("compact")["instructions"],
            "mcp_deferred": external_mcp_tools.app_tools("deferred")["instructions"],
            "mcp_full": external_mcp_tools.app_tools("full")["instructions"],
            "mcp_headless": external_mcp_tools.app_tools("headless")["instructions"],
            "server_mcp_legacy": angelo_server_mcp.dispatch_rpc(
                {"jsonrpc": "2.0", "id": 91, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                "http://127.0.0.1:8420", mode="legacy",
            )["result"]["instructions"],
            "server_mcp_unified": angelo_server_mcp.dispatch_rpc(
                {"jsonrpc": "2.0", "id": 92, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                "http://127.0.0.1:8420", mode="unified",
            )["result"]["instructions"],
        }
        for name, text in runtime_texts.items():
            with self.subTest(runtime=name):
                self.assertIn("ANGELO_UNREAL", text)
                self.assertIn("Angelo Studios beyond stock Blender", text)
                self.assertIn("stylized_hair_", text)
                self.assertIn("VRoid/VRM", text)
                self.assertIn("FEATURES", text)
                self.assertNotIn("Blender MCP", text)
                self.assertNotIn("Claude Code", text)
                self.assertNotIn("angelo_server_catalog_search", text)
        self.assertIn("angelo_server_catalog", runtime_texts["server_mcp_legacy"])
        self.assertIn("angelo_server_catalog", {t["name"] for t in angelo_server_mcp.TOOLS})
        # Tier-1 headless core card returned on angelo_open_file also surfaces Angelo studios <= 4 KB.
        core_card = headless_mcp_contract.build_core_signature_card()
        self.assertLessEqual(len(core_card.encode("utf-8")), 4096)
        for marker in ("anime_character_base", "stylized_hair_spec", "hair_analyze_strands",
                       "garment_pattern_graph", "ANGELO_UNREAL", "FEATURE"):
            self.assertIn(marker, core_card)

    def test_unreal_readiness_cross_platform_detection_and_compact_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cases = (
                ("darwin", "Engine/Binaries/Mac/AgentEditor", "METAL"),
                ("win32", "Engine/Binaries/Win64/AgentEditor.exe", "D3D12"),
                ("linux", "Engine/Binaries/Linux/AgentEditor", "VULKAN"),
            )
            for plat, rel, expected_rhi in cases:
                with self.subTest(platform=plat):
                    exe = root / plat / rel
                    exe.parent.mkdir(parents=True, exist_ok=True)
                    exe.write_text("stub", encoding="utf-8")
                    ready = system_readiness.unreal_render_readiness(
                        platform=plat, environ={"ANGELO_UNREAL_ROOT": str(root / plat)}, home=str(root / "empty"),
                    )
                    self.assertTrue(ready["ready"])
                    self.assertTrue(ready["shipped_in_angelo"])
                    self.assertFalse(ready["bundles_epic_binaries"])
                    self.assertEqual(ready["engine_id"], "ANGELO_UNREAL")
                    self.assertEqual(ready["source"], "ANGELO_UNREAL_ROOT")
                    self.assertEqual(ready["default_rhi"], expected_rhi)
                    self.assertEqual(ready["reason_code"], "READY")

                    missing = system_readiness.unreal_render_readiness(
                        platform=plat, environ={}, home=str(root / "empty"),
                    )
                    self.assertEqual(missing["engine_id"], "ANGELO_UNREAL")
                    self.assertTrue(missing["shipped_in_angelo"])
                    self.assertEqual(missing["default_rhi"], expected_rhi)

            rb = system_readiness.render_backends_readiness(
                platform="linux", environ={"ANGELO_UNREAL_ROOT": str(root / "linux")},
            )
            self.assertIn("unreal_render", rb)
            self.assertTrue(rb["unreal_render"]["ready"])

            with mock.patch.dict(os.environ, {"ANGELO_UNREAL_ROOT": str(root / "linux")}, clear=False):
                summary = system_readiness.compact_capabilities_summary()
                self.assertIn("unreal_render_engine", summary)
                self.assertEqual(summary["unreal_render_engine"]["engine_id"], "ANGELO_UNREAL")

            avail = scene_settings._available_engines(SimpleNamespace())
            ids = [e["id"] for e in avail["available_engines"]]
            self.assertEqual(ids, ["BLENDER_EEVEE", "CYCLES", "BLENDER_WORKBENCH", "ANGELO_UNREAL"])

    def test_unreal_render_and_stylized_hair_feature_guides(self):
        by_id = {g.id: g for g in feature_guide.GUIDES}
        self.assertIn("unreal_render", by_id)
        ur = by_id["unreal_render"]
        self.assertIn("ANGELO_UNREAL", ur.what)
        self.assertIn("zero Epic binaries bundled", ur.what)
        self.assertEqual(ur.examples[0]["operation"]["parameters"]["values"]["render.engine"], "ANGELO_UNREAL")
        self.assertIn("ANGELO_UNREAL", by_id["render_engine"].agent)

        hair_v330 = (
            "hair_analyze_strands", "hair_strip_uv", "hair_optimize_strands", "hair_rhythm_vary",
            "hair_texture_studio", "hair_physics_rig", "hair_refit_avatar", "hair_custom_shapekeys",
            "hair_hm_studio",
        )
        for verb in hair_v330:
            self.assertIn(verb, by_id["stylized_hair"].agent, f"stylized_hair missing {verb}")


class HairAnimeVroidRoutingAndCatalogTests(unittest.TestCase):
    def test_signature_card_domains_and_chooser_cover_anime_hair_vroid_unreal(self):
        for kind in ("anime_eye_kit", "anime_face_normals", "anime_face_sdf_shader",
                     "anime_outline", "anime_character_base", "anime_hair_style", "anime_garment_fit"):
            self.assertNotEqual(asc.classify_domain(kind), "Scene, Pipeline & Utility", kind)
        card = asc.render_signature_card(include_mcp=False)
        for marker in ("Hair Track 1", "Hair Track 2", "hair_analyze_strands", "hair_hm_studio",
                       "anime_face_sdf_shader", "character_conform", "ANGELO_UNREAL"):
            self.assertIn(marker, card)

    def test_scope_feature_and_action_aliases_surface_studios(self):
        for query, expected in (
            ("unreal", "unreal_render"),
            ("lumen", "unreal_render"),
            ("vroid", "anime_toolkit"),
            ("hair", "stylized_hair"),
            ("garment", "garment_studio"),
            ("mocap", "animator_pack"),
            ("tto", "animator_pack"),
            ("revit", "cad_bim_remodel"),
            ("bim_sync", "cad_bim_remodel"),
            ("subd", "subd_cage"),
            ("holding_loops", "subd_cage"),
            ("heavy_scene", "takes"),
            ("light_audit", "takes"),
            ("vfx", "vfx_shot_studio"),
            ("stmap", "vfx_shot_studio"),
            ("nuke", "vfx_shot_studio"),
        ):
            with self.subTest(feature_query=query):
                res = v330_tools_registry.execute_catalog_search({"query": query, "scope": "FEATURE", "limit": 5})
                self.assertTrue(res["ok"])
                self.assertEqual(res["scope"], "FEATURE")
                ids = [m["id"] for m in res["matches"]]
                self.assertIn(expected, ids, f"FEATURE search {query!r} returned {ids}")
                via_ux = agent_catalog_ux.search_action_catalog(query, scope="FEATURE", limit=5)
                self.assertEqual(via_ux["matches"][0]["id"], res["matches"][0]["id"])

        for query, expected in (
            ("vroid hair", "hair_analyze_strands"),
            ("angel ring", "hair_hm_studio"),
            ("hair physics", "hair_physics_rig"),
            ("anime", "anime_character_base"),
            ("unreal render", "property_set"),
            ("bundle adjustment", "mocap_studio_ops"),
            ("multi person mocap", "mocap_studio_ops"),
            ("revit sync", "cad_bim_remodel_ops"),
            ("z fighting", "cad_bim_remodel_ops"),
            ("subd cage", "subd_cage_ops"),
            ("holding loops", "subd_cage_ops"),
            ("light audit", "vram_relink_ops"),
            ("stmap", "vfx_shot_ops"),
            ("shadow catcher pro", "vfx_shot_ops"),
            ("nuke script", "vfx_shot_ops"),
        ):
            with self.subTest(action_query=query):
                res = agent_catalog_ux.search_action_catalog(query, scope="ACTION", limit=6)
                kinds = [m["kind"] for m in res["matches"]]
                self.assertIn(expected, kinds, f"ACTION search {query!r} returned {kinds}")

        fi = v330_tools_registry.execute_catalog_search({"family_index": True})
        self.assertLess(len(json.dumps(fi, separators=(",", ":")).encode("utf-8")), 2048)
        by_domain = {d["domain"]: d["verbs"] for d in fi["domains"]}
        self.assertIn("stylized_hair_spec", by_domain["Cloth, Garment & Hair"])
        self.assertIn("hair_analyze_strands", by_domain["Cloth, Garment & Hair"])
        self.assertIn("character_conform", by_domain["Rigging, Bones & Weights"])


class McpResourcesAndOfflineGuideCliTests(unittest.TestCase):
    def test_external_mcp_and_server_mcp_serve_read_only_guide_resources(self):
        root = Path(tempfile.mkdtemp(prefix="smcp-guides-"))
        self.addCleanup(shutil.rmtree, root, True)
        state = root / "state"
        # Disconnected client receives empty resources list.
        srv_off = external_mcp.Server("claude-code", state, stdout=io.StringIO())
        self.assertEqual(srv_off.answer("resources/list", {})["resources"], [])

        if sys.platform != "win32":
            name = AppRegistry(state).connect("claude_code")
            for mode_name in ("compact", "headless"):
                srv = external_mcp.Server(name, state, stdout=io.StringIO(), mode=mode_name)
                init = srv.answer("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
                self.assertIn("resources", init["capabilities"], mode_name)
                self.assertIn("angelo://guides/beyond-blender", init["instructions"], mode_name)
                res_list = srv.answer("resources/list", {})["resources"]
                uris = [r["uri"] for r in res_list]
                self.assertEqual(len(uris), 13, mode_name)
                self.assertIn("angelo://guides/cad-bim-remodeling", uris)
                self.assertIn("angelo://guides/subd-lowlod-modeling", uris)
                self.assertIn("angelo://guides/heavy-scene", uris)
                self.assertIn("angelo://guides/sparse-apic-fluid", uris)
                self.assertIn("angelo://guides/tailor-airflow-ipc", uris)
                self.assertIn("angelo://guides/vrm-vrma", uris)
                self.assertIn("angelo://guides/jolt-physics", uris)
                self.assertIn("angelo://guides/visual-diagnostics", uris)
                for uri in uris:
                    read = srv.answer("resources/read", {"uri": uri})
                    self.assertEqual(read["contents"][0]["uri"], uri)
                    self.assertTrue(len(read["contents"][0]["text"]) > 100)
                with self.assertRaises(ValueError):
                    srv.answer("resources/read", {"uri": "angelo://guides/does-not-exist"})

        # Headless server MCP (both legacy and unified modes) initializes with studio instructions,
        # serves all 8 guide resources, and supports scope='FEATURE' + family_index=true.
        for smode in ("legacy", "unified"):
            s_init = angelo_server_mcp.dispatch_rpc(
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                "http://127.0.0.1:8420", mode=smode,
            )["result"]
            self.assertIn("Angelo Studios beyond stock Blender", s_init["instructions"], smode)
            self.assertIn("ANGELO_UNREAL", s_init["instructions"], smode)
            self.assertIn("resources", s_init["capabilities"], smode)
            s_list = angelo_server_mcp.dispatch_rpc(
                {"jsonrpc": "2.0", "id": 2, "method": "resources/list"}, "http://127.0.0.1:8420", mode=smode,
            )["result"]["resources"]
            self.assertEqual(len(s_list), 13, smode)
            s_jolt = angelo_server_mcp.dispatch_rpc(
                {"jsonrpc": "2.0", "id": 23, "method": "resources/read", "params": {"uri": "angelo://guides/jolt-physics"}},
                "http://127.0.0.1:8420", mode=smode,
            )["result"]
            self.assertIn("Jolt 5.6", s_jolt["contents"][0]["text"])
            s_tailor = angelo_server_mcp.dispatch_rpc(
                {"jsonrpc": "2.0", "id": 24, "method": "resources/read", "params": {"uri": "angelo://guides/tailor-airflow-ipc"}},
                "http://127.0.0.1:8420", mode=smode,
            )["result"]
            self.assertIn("Two-Way Coupled Airflow", s_tailor["contents"][0]["text"])
            s_vd = angelo_server_mcp.dispatch_rpc(
                {"jsonrpc": "2.0", "id": 25, "method": "resources/read", "params": {"uri": "angelo://guides/visual-diagnostics"}},
                "http://127.0.0.1:8420", mode=smode,
            )["result"]
            self.assertIn("SILHOUETTE", s_vd["contents"][0]["text"])
            s_vrm = angelo_server_mcp.dispatch_rpc(
                {"jsonrpc": "2.0", "id": 22, "method": "resources/read", "params": {"uri": "angelo://guides/vrm-vrma"}},
                "http://127.0.0.1:8420", mode=smode,
            )["result"]
            self.assertIn("vrm_studio_ops", s_vrm["contents"][0]["text"])
            s_read = angelo_server_mcp.dispatch_rpc(
                {"jsonrpc": "2.0", "id": 3, "method": "resources/read", "params": {"uri": "angelo://guides/hair-studio"}},
                "http://127.0.0.1:8420", mode=smode,
            )["result"]
            self.assertIn("hair_analyze_strands", s_read["contents"][0]["text"])
            s_cad = angelo_server_mcp.dispatch_rpc(
                {"jsonrpc": "2.0", "id": 5, "method": "resources/read", "params": {"uri": "angelo://guides/cad-bim-remodeling"}},
                "http://127.0.0.1:8420", mode=smode,
            )["result"]
            self.assertIn("cad_bim_remodel_ops", s_cad["contents"][0]["text"])
            s_subd = angelo_server_mcp.dispatch_rpc(
                {"jsonrpc": "2.0", "id": 6, "method": "resources/read", "params": {"uri": "angelo://guides/subd-lowlod-modeling"}},
                "http://127.0.0.1:8420", mode=smode,
            )["result"]
            self.assertIn("subd_cage_ops", s_subd["contents"][0]["text"])
            s_bad = angelo_server_mcp.dispatch_rpc(
                {"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": "angelo://guides/nope"}},
                "http://127.0.0.1:8420", mode=smode,
            )
            self.assertEqual(s_bad["error"]["code"], -32602)

        # Unified server mode resolves scope='FEATURE' & family_index=true without hitting remote HTTP.
        u_feat = angelo_server_mcp.dispatch_rpc(
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {
                "name": "angelo_action_catalog_search",
                "arguments": {"query": "unreal", "scope": "FEATURE", "limit": 4},
            }},
            "http://127.0.0.1:8420", mode="unified",
        )["result"]["structuredContent"]
        self.assertTrue(u_feat["ok"])
        self.assertEqual(u_feat["scope"], "FEATURE")
        self.assertIn("unreal_render", [m["id"] for m in u_feat["matches"]])

        u_fi = angelo_server_mcp.dispatch_rpc(
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {
                "name": "angelo_action_catalog_search",
                "arguments": {"family_index": True},
            }},
            "http://127.0.0.1:8420", mode="unified",
        )["result"]["structuredContent"]
        self.assertTrue(u_fi["family_index"])
        self.assertGreaterEqual(u_fi["total_actions"], 314)

        # Legacy server catalog forwards scope=FEATURE and family_index=1 over /v1/catalog.
        seen_urls = []
        def _fake_http(base, path, method="GET", **_kw):
            seen_urls.append(path)
            return {"ok": True, "scope": "FEATURE", "matches": []}
        with mock.patch.object(angelo_server_mcp, "_http_json", side_effect=_fake_http):
            angelo_server_mcp.handle_tool_call(
                "angelo_server_catalog",
                {"query": "unreal", "scope": "FEATURE", "family_index": True, "limit": 5},
                "http://127.0.0.1:8420",
            )
        self.assertEqual(len(seen_urls), 1)
        self.assertIn("/v1/catalog?", seen_urls[0])
        self.assertIn("scope=FEATURE", seen_urls[0])
        self.assertIn("family_index=1", seen_urls[0])

    def test_offline_cli_guide_and_no_numpy_line_caps(self):
        for argv, needle in (
            (["--format", "text", "guide", "list"], "angelo://guides/beyond-blender"),
            (["--format", "text", "guide", "unreal"], "ANGELO_UNREAL"),
            (["--format", "text", "guide", "hair"], "hair_hm_studio"),
            (["--format", "text", "guide", "anime"], "anime_face_sdf_shader"),
            (["--format", "text", "guide", "revit"], "cad_bim_remodel_ops"),
            (["--format", "text", "guide", "subd"], "subd_cage_ops"),
            (["guide", "readiness"], "unreal_render"),
            (["--format", "text", "guide", "vfx"], "vfx_shot_ops"),
            (["--format", "text", "guide", "apic"], "fluid_liquid_sim"),
        ):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_client.main(argv, environ={})
            self.assertEqual(rc, 0, argv)
            self.assertIn(needle, buf.getvalue())

        code = (
            "import sys\n"
            "for banned in ('bpy', 'bmesh', 'mathutils', 'numpy'):\n"
            "    sys.modules[banned] = None\n"
            f"sys.path.insert(0, {str(ADDON_PARENT)!r})\n"
            "import angelo_agent.agent_discovery_guides\n"
            "import angelo_agent.agent_catalog_data_v400\n"
            "import angelo_agent.feature_guide_v400\n"
            "print('NO_NUMPY_OK')\n"
        )
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("NO_NUMPY_OK", proc.stdout)
        for mod in ("agent_discovery_guides.py", "agent_catalog_data_v400.py", "feature_guide_v400.py",
                    "feature_guide.py", "feature_guide_v230.py", "agent_catalog_data.py",
                    "v330_tools_registry.py", "external_mcp.py", "external_mcp_tools.py"):
            lines = len((ADDON_PARENT / "angelo_agent" / mod).read_text(encoding="utf-8").splitlines())
            self.assertLessEqual(lines, 500, f"{mod} has {lines} lines")


if __name__ == "__main__":
    unittest.main()
