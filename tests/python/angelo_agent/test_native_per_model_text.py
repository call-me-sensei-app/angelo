# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo ships per-model instruction text: each runtime's text is pinned to its bytes.

A Claude session reads the Claude per-model text (claude_text, claude_plan_guidance) and a Codex thread the
facts-only text (providers.INSTRUCTIONS, codex_plan, agent_guidance). On the facts-only text Opus 5.5 often lost a
closing brace of its StructuredOutput plan, and did not on the Claude text. A change to either text is a change of
what that model was measured on, so it fails here first.

Facts are not per-model: both runtimes' texts include the one shared statement of each (the Blender API facts,
agent_guidance.BLENDER_API_FACTS; the scene settings' paths, codex_reference.scene_settings_line). The per-model split
once left them in the Codex text only, and Opus, never told the version, wrote Blender 4.x names; the parity tests
below keep any split from dropping one.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import hashlib
import itertools
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))

from angelo_agent import providers  # noqa: E402
from angelo_agent.claude_plan_guidance import CLAUDE_PLAN_INSTRUCTIONS  # noqa: E402


def digest(text):
    data = text.encode()
    return hashlib.sha256(data).hexdigest()[:12], len(data)


class PerModelTextTests(unittest.TestCase):
    def test_a_claude_session_reads_rc10_s_bytes(self):
        # The base and plan text a Claude session appends (claude_session).
        # The 1.0 text plus angelo_job_start's arguments as a fact (agent_integration.rst, toolset 34): 12,070 -> 12,728 B.
        # Plus the facts the Codex text already stated: the Blender API facts after the script sentences and the scene
        # settings' paths before the job sentence: 12,728 -> 13,785 B.
        # Plus the Sky Texture's sun_rotation frame and its scattering types' colours in the shared facts: +300 B.
        # Plus the render job's scene format and frame-pattern name (VFX audit A2, job guidance): +21 B, 14,085 -> 14,106.
        # Plus the job's format MP4 in its arguments (long_jobs.rst, "Video output"): +6 B, 14,112.
        # Plus BAKE_MAPS with its packing and material in angelo_job_start's arguments: +80 B, 14,192.
        # Plus RENDER_REGION and its region in the job arguments (render_region.rst): +54 B, 14,246.
        # The job, .blend-file, delegate and Director blocks after the plan text (claude_text.CLAUDE_TAIL), so a lead
        # and its workers, which lack those tools, share the rest byte for byte: the same 14,246 B, reordered. The
        # sculpting and Studio sentence there too (a worker has neither family): the same 14,246 B.
        from angelo_agent.claude_text import claude_tail
        # Plus "angelo_goal holds a goal across turns" after the native goal tools (toolset 51, goal_mode.rst): +39 B,
        # 14,285. Accepted goal-scope correction 0b81c98224d moves that 39B clause to an 82B capability tail: +43B.
        # The release the API facts name, Blender 5.3 (blender_release.RELEASE): +0 B, 14,328.
        # BAKE_MAPS's for_engine and for_link in angelo_job_start's arguments (+61 B; long_jobs.rst, "Texture sets"): 14,389.
        # RETOPOLOGY and its faces and symmetry in the job arguments (toolset 57, retopology.rst): +77 B, 14,466.
        # UV_LAYOUT and its layout in the job arguments (toolset 58, uv_layout.rst): +268 B, 14,734.
        # What the FEATURES family holds, a fact (toolset 62, flesh.rst "The agent"): +85 B, 14,890 -> 15,696 on merged v2.3.0.
        # v2.4.0 opt-r2 lossless prompt tightening: 15,696 -> 12,997 B (-2,699 B).
        # v3.3.0 native-first prompt guidance + angelo.run() shim mention (+381 B -> 13,378 B); Pillars 14-23 +13 B -> 13,391 B.
        # v4.0.0 agent discovery (Unreal 5.9 ANGELO_UNREAL in BLENDER_API_FACTS & scene_settings_line, BUILTIN_STUDIO_SUMMARY
        # covering Anime/4-track Hair/VRoid/VRM/Garments/Unreal 5.9/FEATURES): 13,391 -> 14,618 B (still -1,518 B vs v2.2.0).
        # v4.0.0 Cross-Platform Multi-Person MoCap Studio & multi-cam TTO in BUILTIN_STUDIO_SUMMARY (+62 B): 14,680 B.
        # v4.0.0 merged release/v4.0.0 (concise BUILTIN_STUDIO_SUMMARY w/ puppet_25d_ops + MoCap/TTO, -173 B): 14,507 B.
        # v4.0.0 merged release/v4.0.0 (toolset 84: +twist_corrective_ops, +char_foot_contact, +hair_multiview/dynamics, +cad_bim_remodel_ops, +subd_cage_ops): 14,498 B.
        # v4.0.0 merged release/v4.0.0 (toolset 87: +photo_peel_ops, +vfx_shot_ops, +crowd_studio_ops, +painterly_studio_ops in BUILTIN_STUDIO_SUMMARY): 14,595 B (+97 B).
        self.assertEqual(digest(providers.CLAUDE_INSTRUCTIONS + CLAUDE_PLAN_INSTRUCTIONS + claude_tail(None)),
                         ("92bb1ad29fdc", 14595))
        # Candidate L (12-01): gap-bake's light_maps and node_maps in the job arguments, +215 B: 15,611.
        # BAKE_MAPS's mesh_maps, atlas and pairs in the job arguments (toolset 62, long_jobs.rst): +161 B, 14,966 (pack_files: +21).
        # A pair's objects as pointers, string|{object:string} (test_native_schema_consistency): +55 B, 15,021.
        # BAKE_MAPS's targets in the job arguments (with atlas: one set of objects from their own surfaces): +18 B, 15,039.
        # An array's item bracketed only for a top-level union (codex_reference.needs_brackets): pairs -2 B, 15,037.
        # Toolset 63 (renumbered at integration): the person's other folders reach the chat only when they attach one
        # (agent_chat.rst "Folder as context"), +101 B, 15,138 on the merged tree.
        # 2.2.0's MOTION job kind (ai-motion-220): its line in the job reference with segments, path, reach, poses,
        # between, root_motion and seed, and BAKE_MAPS' targets and pack_files in its kind line: +258 B, 15,396.

    def test_both_runtimes_state_the_job_start_arguments_in_one_form(self):
        from angelo_agent.codex_reference import job_arguments
        from angelo_agent.claude_text import claude_tail
        line = job_arguments()
        self.assertIn(line, claude_tail(None))
        # A fact only: nothing says where or when to call it (a "put it in a plan" wording lowered quality).
        self.assertNotIn("angelo_job_start needs no lookup", providers.CLAUDE_INSTRUCTIONS)
        self.assertNotIn("put it in", providers.CLAUDE_INSTRUCTIONS)
        codex = providers.codex_instructions(short_identifiers=True, deferred=True, plan=True, team=True)
        self.assertIn("angelo_job_start arguments (", codex)
        # Only the job start is stated: the job family's guidance and the media families stay deferred.
        from angelo_agent.agent_guidance import JOB_GUIDANCE
        self.assertNotIn(JOB_GUIDANCE[:80], providers.CLAUDE_INSTRUCTIONS + CLAUDE_PLAN_INSTRUCTIONS)

    def test_a_codex_team_plan_thread_reads_the_facts_bytes(self):
        # The facts text, reference included.
        text = providers.codex_instructions(short_identifiers=True, deferred=True, plan=True, team=True)
        # The sky facts (sun_rotation's frame, the scattering types' colours): 24,958 -> 25,258 B.
        # The render job's scene format and frame-pattern name (VFX audit A2, job guidance): +21 B, 25,258 -> 25,279;
        # the web export among the deferred families: +16 B, 25,295; hand rigging among them (toolset 43): +14 B, 25,309;
        # the job's format MP4 (long_jobs.rst, "Video output"): +6 B, 25,315.
        # Which fields each mode takes, for the reference's marker_edit, camera and light (mode_fields): +480 B, 25,795.
        # The Angelo Library among the deferred families (toolset 45): +20 B, 25,815.
        # BAKE_MAPS with its packing and material in angelo_job_start's arguments: +80 B, 25,895.
        # RENDER_REGION and its region in the job arguments (render_region.rst): +70 B, 25,965.
        # The deferred families' sentence and the job, delegate, .blend-file and Director blocks after the reference
        # (codex_text.codex_tail), shared with workers up to there: the same 25,965 B, reordered.
        # angelo_skeleton_check among the deferred families (toolset 47, engine_skeleton.rst): +23 B, 25,988.
        # The game-ready check too (toolset 48, game_ready_check.rst): +22 B, 26,010.
        # The game-engine preflight among them too (toolset 49, engine_preflight.rst): +27 B, 26,037.
        # The engine live link among them too (toolset 50, engine_link.rst, "The agent"): +22 B, 26,059.
        # angelo_goal among them (+13 B) and named after the native goal tools (+39 B) (toolset 51, goal_mode.rst):
        # 26,111. Accepted goal-scope correction 0b81c98224d replaces 39B universal wording with 82B scoped wording: +43B.
        # The same deferred lookup meaning is phrased47B shorter; all tool names remain.
        # This offsets the43B scope clarification without raising the existing byte budget.
        # Native Sculpt orientation now arrives before lookup (+84B); equivalent delegation prose saves83B.
        # The team plan is26,108B; the existing26,111/26,140B limits are unchanged.
        # The release the API facts name, Blender 5.3 (blender_release.RELEASE): +0 B, 26,108.
        # Downloads among the deferred families (toolset 55, downloads.rst): +11 B, 26,119; the limits rise by 8 B,
        # to 26,119/26,148 (test_native_codex_launch says why).
        # BAKE_MAPS's for_engine and for_link in angelo_job_start's arguments (+61 B; long_jobs.rst, "Texture
        # sets"): 26,180; the limits rise by 61 B, to 26,180/26,209.
        # RETOPOLOGY and its faces and symmetry in the job arguments (toolset 57, retopology.rst): +77 B, 26,257; the
        # limits rise by 77 B, to 26,257/26,286.
        # UV_LAYOUT and its layout in the job arguments (toolset 58, uv_layout.rst): +268 B, 26,525; plan mode (toolset 59):
        # +13 B deferred families, +71 B its clause, 26,609; the limits rise by 84 B, to 26,609/26,638.
        # A pair's objects as pointers (Ref, the short identifiers' alias): -9 B, 26,761.
        # BAKE_MAPS's targets (with atlas): +18 B, 26,779; the limits rise by 18 B, to 26,788/26,817.
        # Toolset 63, Folder as context (agent_chat.rst): +101 B, 26,880 on the merged tree; limits 26,889/26,918.
        # Bake pieces (toolset 62): +161 B. MOTION: +258 B. Lighting/node maps: +215 B -> 27,353 / 27,382.
        # v2.3.0 integrated Wave 2 + 2.5 (toolset 67): region crop rect + deferred kinds/checks/tools -> 27,862 / 27,891.
        # v2.3.0 Wave 4 + Wave 5 (anim_layer + 3 wrapped kinds: 96 kinds): measured 28,198 / 28,227.
        # v2.4.0 Track 1 Stylized Hair Toolkit (4 deferred kinds: 100 kinds): measured 28,285 / 28,314 (+87 B).
        # v2.4.0 Track 2 Clothing Refit (3 deferred kinds: 103 kinds): measured 28,358 / 28,387 (+73 B).
        # v2.4.0 opt-r2 lossless prompt tightening: 28,358 -> 24,863 B (-3,495 B); limit 24,920 / 24,950.
        # v2.5.0 integrated (+25 deferred action kind names -> 128 kinds): measured 25,383 / 25,412 (+520 B; still -2,975 B below pre-R2).
        # With Character Conform, Rig Transfer and Stylized Hair Spec, 131 deferred kinds.
        # Omitting spaces between deferred action and check names saves 141 bytes on both routes.
        # v3.3.0 Pillars 14-23 deferred kinds + restored angelo.typed_node_graphs anchor: 31,423 / 31,452 B.
        # v4.0.0 agent discovery (Unreal 5.9 ANGELO_UNREAL + BUILTIN_STUDIO_SUMMARY + scope=FEATURE/FEATURES): 32,998 / 33,027 B.
        # v4.0.0 Cross-Platform MoCap Studio (+1 deferred verb mocap_studio_ops, +17 B): 33,015 / 33,044 B.
        # v4.0.0 Multi-Person MoCap Studio & multi-cam TTO in BUILTIN_STUDIO_SUMMARY (+62 B): 33,077 / 33,106 B.
        # v4.0.0 Wave 3 Community Studios (+12 deferred verbs, +228 B; +0 B to base INSTRUCTIONS): 33,305 / 33,334 B.
        # v4.0.0 merged release/v4.0.0 (+1 deferred verb puppet_25d_ops, +15 B; concise BUILTIN_STUDIO_SUMMARY, -173 B): 33,147 / 33,176 B.
        # v4.0.0 merged release/v4.0.0 (toolset 84: +5 release/v4.0.0 verbs + cad_bim_remodel_ops + subd_cage_ops): 33,375 / 33,404 B.
        # v4.0.0 merged release/v4.0.0 (toolset 87: +object_shade, +photo_peel_ops, +vfx_shot_ops, +crowd_studio_ops, +painterly_studio_ops): 33,566 / 33,595 B.
        self.assertEqual(digest(text), ("e1633e6b8578", 33566))
        self.assertLessEqual(len(text.encode()), 33700)
        # On a runtime that shows tools' pictures without image() (image_proof.codex_guidance): that sentence only,
        # +29 B. Every other runtime keeps the text above. The release the API facts name (Blender 5.3): +0 B, 26,137.
        forwarded = providers.codex_instructions(short_identifiers=True, deferred=True, plan=True, team=True,
                                                 forwarded=True)
        goal = "angelo_goal holds a goal across turns when the person asks for that continuation.\n"
        self.assertEqual(text.count(goal), 1)
        self.assertEqual(forwarded.count(goal), 1)
        manual = "adds one data:image URL per further line, which image(url) shows you (its second\nargument"
        automatic = ("adds one data:image URL per further line, each shown to you automatically;\n"
                     "image(url) is optional (its second argument")
        self.assertEqual(forwarded, text.replace(manual, automatic))
        self.assertEqual(len(forwarded.encode()), 33595)  # Same native policy, plus only the 29B picture fact.
        self.assertLessEqual(len(forwarded.encode()), 33730)

    def test_deferred_sculpt_policy_arrives_before_any_family_lookup(self):
        from itertools import product
        from angelo_agent.agent_guidance import SCULPT_SENTENCE, SCULPT_GUIDANCE
        from angelo_agent.sculpt_spec import SCULPT_NAMES
        from angelo_agent.codex_text import codex_tail
        from angelo_agent.tool_specs import COLLABORATOR_TOOLS
        for short, plan, team, forwarded in product((False, True), repeat=4):
            with self.subTest(short=short, plan=plan, team=team, forwarded=forwarded):
                text = providers.codex_instructions(short_identifiers=short, deferred=True,
                                                     plan=plan, team=team, forwarded=forwarded)
                self.assertEqual(text.count(SCULPT_SENTENCE), 1)
                self.assertNotIn(SCULPT_GUIDANCE.strip(), text)
                self.assertNotIn("mesh_revision", codex_tail(None, deferred=True, team=team))
                # A non-sculpt lookup receives the same initial policy; no family request is required.
                if plan:
                    self.assertLessEqual(len(text.encode()), 33730 if forwarded else 33700)
        restricted = set(COLLABORATOR_TOOLS) - set(SCULPT_NAMES)
        self.assertNotIn(SCULPT_SENTENCE, codex_tail(restricted, deferred=True, team=False))
        for name in SCULPT_NAMES:
            self.assertIn(SCULPT_SENTENCE, codex_tail({name}, deferred=True, team=False))
        self.assertIn(SCULPT_GUIDANCE, codex_tail(None, deferred=False, team=False))
        from angelo_agent.plan_schema import lookup
        self.assertEqual(lookup("TOOLS", ["angelo_inspect_sculpt"])["guidance"]["SCULPT"], SCULPT_GUIDANCE)
        self.assertNotIn("SCULPT", lookup("TOOLS", ["angelo_inspect_scene"]).get("guidance", {}))

    def test_the_codex_shared_base_keeps_its_bytes(self):
        # Unchanged when the API facts moved into the shared constant: the Codex text includes it in the same place.
        # The sky facts: 15,380 -> 15,680 B.
        # The Studio guidance states video models and multi-view 3D (TRELLIS 2) instead of "do not invent video" and
        # "3D supports one", which contradicted the tools (audit 2026-11-01, features.rst): +177 B, 15,857. Plan
        # threads defer this guidance, so their text is unchanged.
        # Each family's guidance after the shared text (codex_text.codex_tail): the same 15,857 B, reordered.
        # "angelo_goal holds a goal across turns" after the native goal tools (toolset 51, goal_mode.rst): +39 B, 15,896.
        # 0b81c98224d removes the 39B universal goal clause from the no-goal shared base; scoped tails keep it.
        # The equivalent concise delegation policy saves83B; full Sculpt guidance is unchanged.
        # The release the API facts name, Blender 5.3 (blender_release.RELEASE): +0 B, 15,774.
        # 15,774 -> 15,875 (toolset 63, renumbered at integration): the same Folder as context sentence after the file tools' line, +101 B.
        # v2.4.0 opt-r2 lossless prompt tightening: 15,875 -> 13,240 B (-2,635 B).
        # v3.3.0 Wave 2A-2 modernized Tier-0 Codex shared base + restored angelo.typed_node_graphs anchor: 13,628 B.
        # v4.0.0 agent discovery (Unreal 5.9 ANGELO_UNREAL + BUILTIN_STUDIO_SUMMARY + scope=FEATURE/FEATURES): 14,888 B (still -987 B vs v2.2.0).
        # v4.0.0 Multi-Person MoCap Studio & multi-cam TTO in BUILTIN_STUDIO_SUMMARY (+62 B): 14,950 B.
        # v4.0.0 merged release/v4.0.0 (concise BUILTIN_STUDIO_SUMMARY w/ puppet_25d_ops + MoCap/TTO, -173 B): 14,777 B.
        # v4.0.0 merged release/v4.0.0 (toolset 84: +5 B upstream BUILTIN_STUDIO_SUMMARY v3.3 label, +0 B from CAD/SubD/Stability): 14,748 B.
        # v4.0.0 merged release/v4.0.0 (toolset 87: +photo_peel_ops, +vfx_shot_ops, +crowd_studio_ops, +painterly_studio_ops in BUILTIN_STUDIO_SUMMARY): 14,845 B (+97 B).
        self.assertEqual(digest(providers.INSTRUCTIONS), ("50749b90a12a", 14845))

    def test_every_runtime_text_states_each_shared_fact_once(self):
        from angelo_agent.agent_guidance import BLENDER_API_FACTS
        from angelo_agent.codex_reference import SCENE_PATHS, scene_settings_line
        for name, text in assembled_texts():
            with self.subTest(text=name):
                self.assertEqual(text.count(BLENDER_API_FACTS), 1)
                if name == "codex voice" or name.startswith("mcp "):
                    # Voice and external Codex threads read the base without the program reference, so they lack the
                    # scene settings' paths too: a known gap, left while the Codex bytes stay as measured. An MCP
                    # app's typed edits carry the direct-tools schemas instead of the program reference.
                    continue
                self.assertEqual(text.count(scene_settings_line()), 1)
                self.assertEqual([path for path in SCENE_PATHS if path not in text], [])

    def test_an_old_api_name_the_codex_text_states_reaches_every_claude_text(self):
        # The class, not these names: any Blender 4.x name in the host's tables that one runtime's text speaks about,
        # wherever in that text it is written, every other runtime's text states too.
        texts = dict(assembled_texts())
        codex = [text for name, text in texts.items() if name.startswith("codex")]
        stated = {old for old in old_api_names() if any(old in text for text in codex)}
        self.assertTrue(stated)
        for name, text in texts.items():
            with self.subTest(text=name):
                self.assertEqual(sorted(old for old in stated if old not in text), [])


def old_api_names():
    """Every Blender 4.x name the host's script checks know (script_api_notes, script_api_removed)."""
    from angelo_agent import script_api_notes, script_api_removed
    names = {row.get("string") or row.get("attribute") for row in script_api_notes.RENAMED}
    names |= {value for _, value in script_api_removed.VALUES} | set(script_api_removed.ATTRIBUTES)
    return names | set(script_api_removed.OPERATORS)


def assembled_texts():
    """(name, text) for every instruction text a runtime reads: each Claude launch and each Codex thread's text."""
    from angelo_agent.claude_transport import claude_session
    for direct, tools in itertools.product((False, True), (("WebSearch", "WebFetch"), ())):
        context = SimpleNamespace(turn_options=None, state={"provider": "claude_subscription", "options": {}},
                                  native_tools=tools, claude_direct_tools=direct)
        yield "claude direct=%s web=%s" % (direct, bool(tools)), "".join(claude_session("claude", context)[1]["request"]["systemPrompt"])
    yield "codex voice", providers.INSTRUCTIONS
    for flags in itertools.product((False, True), repeat=5):
        options = dict(zip(("short_identifiers", "deferred", "plan", "team", "forwarded"), flags))
        yield "codex %s" % options, providers.codex_instructions(**options)
    # An external app's model works through Angelo's agent and writes no script (2.0.1): its MCP instructions carry
    # none of these facts, so they are not a runtime text here.


if __name__ == "__main__":
    unittest.main()
