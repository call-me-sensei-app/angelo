# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests (NO_NUMPY_OK + optional NumPy) for Angelo v3.3.0 Motion Studio improvements:
- Universal GGML (kimodo.cpp) capability routing, installed-disk separation, bundle validation (fail-closed SHA-256,
  explicit licence consent, symlink/library-only/banned-model refusal, kmd-generate + tokenizer.gguf support);
- Incremental Prompt Timeline slots, content-addressed caching, omission-preserving EDIT schema, read-only dispatch
  declarations, chain invalidation, continuous resize, reorder, failure state & NLA sync;
- Canonical NVIDIA SOMA30 skeleton parity against motion_walk_fixture.json, rigid FK stitching/constraints (0% stretch,
  exact frame count, 180-deg slerp, root2d precedence, airborne foot contacts, unrecognized GLB refusal, f32 streams)
  all verified through the REAL motion_clip.from_data / motion_clip.read validator;
- GGML worker JSON-lines protocol, GPU->CPU retry, proxy-env stripping & real motion_clip.read() validation.
"""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import hashlib
import json
import os
from pathlib import Path
import stat
import struct
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

from host_test_policy import required_skip

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    action_catalog,
    agent_catalog_examples as ACE,
    job_spec,
    motion_capability as Cap,
    motion_combo_timeline as TL,
    motion_engine as E,
    motion_ggml as G,
    motion_install as I,
    motion_models as M,
    motion_prompt_timeline as PT,
)

try:
    import numpy as np
    from angelo_agent import motion_clip as Clip
    from angelo_agent.motion_worker import kimodo_ggml_math as GM
except ImportError:
    np = Clip = GM = None

FIXTURE_PATH = Path(__file__).resolve().parent / "motion_walk_fixture.json"
ALL_ACCEPTED = {lid: "2026-12-22T00:00:00Z" for lid in M.LICENCES}


def _write_gguf(path, payload=b"\x00" * 32):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"GGUF" + payload)


def _make_fake_bundle(
    folder, *, include_manifest=True, banned=False, bad_hash=False,
    script_body=None, cli_name=None, tok_name="tokenizer.json",
    omit_cli=False, incomplete_manifest=False,
):
    root = Path(folder)
    root.mkdir(parents=True, exist_ok=True)
    if cli_name is None:
        cli_name = "kimodo-cli.exe" if sys.platform == "win32" else "kimodo-cli"
    cli = root / cli_name
    if not omit_cli:
        if script_body is None:
            script_body = "#!/usr/bin/env python3\nimport sys; sys.exit(0)\n"
        cli.write_text(script_body, encoding="utf-8")
        os.chmod(cli, cli.stat().st_mode | stat.S_IXUSR)
    enc = root / "llama3-kimodo-q4_k.gguf"
    mot = root / ("kimodo-smplx-rp.gguf" if banned else "kimodo-soma-rp-v1.2.gguf")
    tok = root / tok_name
    _write_gguf(enc, b"A" * 64)
    _write_gguf(mot, b"B" * 32)
    if tok_name.endswith(".gguf"):
        _write_gguf(tok, b"T" * 32)
    else:
        tok.write_text('{"version":"1.0"}', encoding="utf-8")
    (root / "LICENSE").write_text("Apache-2.0\n", encoding="utf-8")
    (root / "NOTICE").write_text("Built with Meta Llama 3\n", encoding="utf-8")
    if include_manifest:
        files = {}
        tracked = [p for p in (None if omit_cli else cli, enc, mot, tok) if p is not None]
        if incomplete_manifest:
            tracked = [p for p in tracked if p != tok]
        for p in tracked:
            h = hashlib.sha256(p.read_bytes()).hexdigest()
            if bad_hash and p == enc:
                h = "0" * 64
            files[p.name] = {"size": p.stat().st_size, "sha256": h}
        (root / G.GGML_MANIFEST).write_text(json.dumps({
            "engine": "kimodo_ggml", "backend": "cpu", "files": files,
        }), encoding="utf-8")
    return root


class GGMLBackendTests(unittest.TestCase):
    def test_ggml_capability_supports_mac_arm64_and_non_nvidia_pcs(self):
        sizes = {"kimodo": 17.6, "kimodo_ggml": 5.6, "motionbricks": 0.8}
        mac = Cap.Facts("darwin", "arm64", 16.0, 40.0, (), (15, 0))
        v_mac = Cap.assess("kimodo_ggml", mac, sizes)
        self.assertTrue(v_mac.ok, v_mac.missing)
        self.assertEqual(v_mac.encoder_on, "metal")
        self.assertEqual(G.recommended_chunk_layers(0.0, "darwin", 16.0), 8)
        self.assertEqual(G.recommended_chunk_layers(0.0, "darwin", 8.0), 4)

        amd_pc = Cap.Facts("linux", "x86_64", 16.0, 30.0, ())
        v_pc = Cap.assess("kimodo_ggml", amd_pc, sizes)
        self.assertTrue(v_pc.ok, v_pc.missing)
        self.assertIn(v_pc.encoder_on, ("vulkan", "cpu"))

        low_ram = Cap.Facts("darwin", "arm64", 4.0, 40.0, (), (15, 0))
        self.assertEqual(Cap.assess("kimodo_ggml", low_ram, sizes).codes(), ["ram"])
        old_mac = Cap.Facts("darwin", "arm64", 16.0, 40.0, (), (13, 5))
        self.assertEqual(Cap.assess("kimodo_ggml", old_mac, sizes).codes(), ["macos"])

        chosen, verdict = Cap.choose_motion_engine(None, mac, sizes)
        self.assertEqual(chosen, "kimodo_ggml")
        self.assertTrue(verdict.ok)

        # Already-installed GGML on a Mac with only 6 GB free stays runnable (does NOT demand fresh install headroom).
        low_disk_mac = Cap.Facts("darwin", "arm64", 16.0, 6.0, (), (15, 0))
        self.assertEqual(Cap.assess("kimodo_ggml", low_disk_mac, sizes, already_installed=False).codes(), ["disk"])
        self.assertTrue(Cap.assess("kimodo_ggml", low_disk_mac, sizes, already_installed=True).ok)
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "motion"
            base.mkdir()
            src = _make_fake_bundle(Path(tmp) / "src")
            with mock.patch.object(G.owned_paths, "vouch_program", return_value=True):
                G.import_ggml_bundle(src, base, accepted=ALL_ACCEPTED)
            chosen_inst, v_inst = Cap.choose_motion_engine(base, low_disk_mac, sizes)
            self.assertEqual(chosen_inst, "kimodo_ggml")
            self.assertTrue(v_inst.ok)

    def test_bundle_inspection_fail_closed_security_and_kmd_generate(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = _make_fake_bundle(Path(tmp) / "good")
            b_good = G.inspect_ggml_bundle(good, verify_hashes=True)
            self.assertTrue(b_good.ok, b_good.errors)
            self.assertTrue(b_good.text_encoder.endswith("llama3-kimodo-q4_k.gguf"))
            self.assertTrue(b_good.motion_model.endswith("kimodo-soma-rp-v1.2.gguf"))

            # Upstream kimodo.cpp kmd-generate + tokenizer.gguf layout is supported cleanly.
            kmd = _make_fake_bundle(Path(tmp) / "kmd", cli_name="kmd-generate", tok_name="tokenizer.gguf")
            b_kmd = G.inspect_ggml_bundle(kmd, verify_hashes=True)
            self.assertTrue(b_kmd.ok, b_kmd.errors)
            self.assertTrue(b_kmd.binary.endswith("kmd-generate"))
            self.assertTrue(b_kmd.tokenizer.endswith("tokenizer.gguf"))

            # Library-only bundle (no executable binary) is refused.
            lib_only = _make_fake_bundle(Path(tmp) / "libonly", omit_cli=True)
            (lib_only / "libkimodo.dylib").write_bytes(b"fake-lib")
            b_lib = G.inspect_ggml_bundle(lib_only, verify_hashes=False)
            self.assertFalse(b_lib.ok)
            self.assertIn("missing_runtime_binary", b_lib.errors)

            # Missing manifest fails closed when verify_hashes=True.
            no_man = _make_fake_bundle(Path(tmp) / "noman", include_manifest=False)
            b_noman = G.inspect_ggml_bundle(no_man, verify_hashes=True)
            self.assertFalse(b_noman.ok)
            self.assertIn("missing_manifest", b_noman.errors)

            # Incomplete manifest (omitting tokenizer) fails closed.
            inc_man = _make_fake_bundle(Path(tmp) / "incman", incomplete_manifest=True)
            b_inc = G.inspect_ggml_bundle(inc_man, verify_hashes=True)
            self.assertFalse(b_inc.ok)
            self.assertTrue(any("manifest_missing_required" in e for e in b_inc.errors), b_inc.errors)

            banned = _make_fake_bundle(Path(tmp) / "banned", banned=True)
            b_ban = G.inspect_ggml_bundle(banned, verify_hashes=True)
            self.assertFalse(b_ban.ok)
            self.assertTrue(any("banned_model" in e for e in b_ban.errors))

            corrupt = _make_fake_bundle(Path(tmp) / "corrupt", bad_hash=True)
            b_bad = G.inspect_ggml_bundle(corrupt, verify_hashes=True)
            self.assertFalse(b_bad.ok)
            self.assertTrue(any("digest_mismatch" in e for e in b_bad.errors))

    def test_import_ggml_bundle_requires_licence_rejects_symlinks_and_roundtrips(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = _make_fake_bundle(Path(tmp) / "src")
            base = Path(tmp) / "motion"
            base.mkdir()

            # Refused without explicit licence consent.
            with self.assertRaises(G.GGMLImportError) as no_lic:
                G.import_ggml_bundle(src, base)
            self.assertEqual(no_lic.exception.code, "licence_not_accepted")

            # Refused when bundle contains a symlink.
            sym_src = _make_fake_bundle(Path(tmp) / "sym_src")
            outside = Path(tmp) / "secret.txt"
            outside.write_text("secret", encoding="utf-8")
            os.symlink(outside, sym_src / "escape.txt")
            with self.assertRaises(G.GGMLImportError) as sym_err:
                G.import_ggml_bundle(sym_src, base, accepted=ALL_ACCEPTED)
            self.assertIn("symlink", str(sym_err.exception).lower())

            # Clean import with explicit licence consent + remove roundtrip.
            with mock.patch.object(G.owned_paths, "vouch_program", return_value=True):
                res = G.import_ggml_bundle(src, base, accepted=ALL_ACCEPTED)
            self.assertTrue(res["ok"])
            self.assertTrue(G.ggml_installed(base))
            self.assertTrue((base / G.GGML_INSTALL_RECORD).is_file())
            freed = G.remove_ggml(base)
            self.assertGreater(freed, 0)
            self.assertFalse(G.ggml_installed(base))

    def test_import_local_pack_verifies_sha256_and_requires_licence(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "local_mb"
            base = Path(tmp) / "motion"
            src.mkdir()
            base.mkdir()
            payload = b"hello-verified-motion-pack"
            digest = hashlib.sha256(payload).hexdigest()
            fake_model = M.Model("fake-mb", "Fake MB", "NVlabs/fake", "a" * 40, "nvidia-open-model-agreement",
                                 (M.File("graph.onnx", len(payload), digest),), kind="github")
            fake_pack = M.Pack("fake_mb", ("fake-mb",))
            (src / "graph.onnx").write_bytes(payload)
            with mock.patch.dict(M.MODELS, {"fake-mb": fake_model}), mock.patch.dict(M.PACKS, {"fake_mb": fake_pack}):
                with self.assertRaises(G.GGMLImportError) as lic_err:
                    G.import_local_pack(src, base, "fake_mb")
                self.assertEqual(lic_err.exception.code, "licence_not_accepted")

                res = G.import_local_pack(src, base, "fake_mb", accepted=ALL_ACCEPTED)
                self.assertEqual(res["verified_files"], 1)
                self.assertTrue(I.installed(base, "fake_mb"))

                (src / "graph.onnx").write_bytes(b"X" * len(payload))
                with self.assertRaises(G.GGMLImportError) as caught:
                    G.import_local_pack(src, base, "fake_mb", accepted=ALL_ACCEPTED)
                self.assertEqual(caught.exception.code, "digest_mismatch")


class PromptTimelineTests(unittest.TestCase):
    def test_incremental_caching_chain_invalidation_reorder_and_nla_status_gating(self):
        items, i0 = PT.add_prompt_slot([], "A person walks forward", 3.5, fps=30.0, seed=10, use_global_seed=False)
        items, i1 = PT.add_prompt_slot(items, "Then bows deeply", 2.5, fps=30.0, chain_from_previous=True)
        items, i2 = PT.add_prompt_slot(items, "Then jumps in place", 2.0, fps=30.0, chain_from_previous=False)
        self.assertEqual((i0, i1, i2), (0, 1, 2))
        self.assertEqual(items[0]["duration"], 105)
        self.assertEqual(items[1]["start"], items[0]["end"] + 1)

        plan0 = PT.plan_incremental_generation(items, global_seed=42)
        self.assertEqual(len(plan0["to_generate"]), 3)
        self.assertEqual(len(plan0["reused"]), 0)

        # Uncached prompt strips MUST NOT enter NLA sync plan before generation.
        self.assertEqual(TL.build_nla_sync_plan(items), [])

        for entry in plan0["to_generate"]:
            items = PT.mark_prompt_generated(
                items, entry["index"], "Act_%d" % entry["index"], global_seed=42,
                end_pose={"location": (float(entry["index"]), 0.0, 0.0)},
                source_frame_start=1, source_frame_end=1 + items[entry["index"]]["duration"] - 1,
                action_slot_handle=7 + entry["index"],
            )
        plan1 = PT.plan_incremental_generation(items, global_seed=42, existing_actions={"Act_0", "Act_1", "Act_2"})
        self.assertEqual(len(plan1["to_generate"]), 0)
        self.assertEqual(len(plan1["reused"]), 3)
        nla_all = TL.build_nla_sync_plan(items)
        self.assertEqual(len(nla_all), 3)
        self.assertEqual(nla_all[0]["action_slot_handle"], 7)

        # Edit strip 0 -> strip 0 & chained strip 1 mark NEEDS_GENERATE (dropped from NLA); strip 2 STAYS CACHED!
        items = PT.edit_prompt_slot(items, 0, text="A person jogs forward")
        self.assertEqual(items[0]["status"], "NEEDS_GENERATE")
        self.assertEqual(items[1]["status"], "NEEDS_GENERATE")
        self.assertEqual(items[2]["status"], "CACHED")
        plan2 = PT.plan_incremental_generation(items, global_seed=42, existing_actions={"Act_0", "Act_1", "Act_2"})
        self.assertEqual([e["index"] for e in plan2["to_generate"]], [0, 1])
        self.assertEqual([e["index"] for e in plan2["reused"]], [2])
        self.assertEqual([e["action_name"] for e in TL.build_nla_sync_plan(items)], ["Act_2"])

        # Continuous resize of strip 2 reflows cleanly and invalidates strip 2.
        old_end2 = items[2]["end"]
        items = PT.resize_prompt_slot(items, 2, 4.5, fps=30.0)
        self.assertGreater(items[2]["end"], old_end2)
        self.assertEqual(items[2]["seconds"], 4.5)
        self.assertEqual(items[2]["status"], "NEEDS_GENERATE")

        # Reorder and failure state marking.
        items = PT.reorder_prompt_slot(items, 2, 0)
        self.assertIn("jumps", items[0]["text"].lower())
        items = PT.mark_prompt_failed(items, 0, "Worker timed out")
        self.assertEqual(items[0]["status"], "FAILED")
        self.assertEqual(items[0]["error_note"], "Worker timed out")

    def test_job_motion_spec_and_v330_schemas_omission_safe_and_read_only(self):
        req = job_spec.validate_job("angelo_job_start", {
            "kind": "MOTION",
            "target": "scn:" + "a" * 32 + ":1",
            "seed": 7,
            "segments": [
                {"text": "Walk forward", "seconds": 3.5, "seed": 42},
                {"text": "Wave right hand", "seconds": 2.25},
            ],
        })
        self.assertEqual(req["segments"][0]["seed"], 42)
        self.assertEqual(req["segments"][0]["seconds"], 3.5)
        self.assertNotIn("seed", req["segments"][1])

        # EDIT with only text MUST preserve None for omitted booleans (never overwrite False with True!).
        ed = action_catalog.validate_operation({
            "kind": "motion_prompt_timeline",
            "target": "o1",
            "parameters": {"operation": "EDIT", "item_index": 0, "text": "Jog briskly"},
        })
        for flag in ("use_global_seed", "include_in_generation", "chain_from_previous", "blend_to_next"):
            self.assertIsNone(ed["parameters"].get(flag))

        # APPLY_TO_RIG requires target_object; MARK_GENERATED requires action_name and item_index.
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "motion_preview_mannequin", "parameters": {"operation": "APPLY_TO_RIG"},
            })
        with self.assertRaises(ValueError):
            action_catalog.validate_operation({
                "kind": "motion_prompt_timeline", "target": "o1",
                "parameters": {"operation": "MARK_GENERATED", "item_index": 0},
            })

        # Both motion_backend_inspect and motion_prompt_timeline(PLAN_INCREMENTAL) are strictly read-only.
        self.assertTrue(ACE.is_read_only_program({
            "operations": [{"kind": "motion_backend_inspect", "target": "scn:" + "a" * 32, "parameters": {"engine": "AUTO"}}],
        }))
        self.assertTrue(ACE.is_read_only_program({
            "operations": [{"kind": "motion_prompt_timeline", "target": "o1", "parameters": {"operation": "PLAN_INCREMENTAL"}}],
        }))
        self.assertFalse(ACE.is_read_only_program({
            "operations": [{"kind": "motion_prompt_timeline", "target": "o1", "parameters": {"operation": "ADD", "text": "Walk"}}],
        }))


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class GGMLWorkerMathTests(unittest.TestCase):
    def _build_minimal_glb(self, path, frames=10, *, bone_names=("Hips", "Spine1")):
        """Write a valid skeleton-only GLB with root translation + second-bone rotation."""
        trans = np.zeros((frames, 3), dtype=np.float32)
        trans[:, 1] = float(GM.SOMA30_REST[0][1])
        trans[:, 2] = np.linspace(0.0, 1.0, frames, dtype=np.float32)
        quats = np.tile(np.array([[0.0, 0.0, 0.0, 1.0]], dtype=np.float32), (frames, 1))
        times = (np.arange(frames, dtype=np.float32) / 30.0)
        blob = times.tobytes() + trans.tobytes() + quats.tobytes()
        while len(blob) % 4:
            blob += b"\x00"
        gltf = {
            "asset": {"version": "2.0"},
            "nodes": [{"name": bone_names[0]}, {"name": bone_names[1]}],
            "buffers": [{"byteLength": len(blob)}],
            "bufferViews": [
                {"buffer": 0, "byteOffset": 0, "byteLength": times.nbytes},
                {"buffer": 0, "byteOffset": times.nbytes, "byteLength": trans.nbytes},
                {"buffer": 0, "byteOffset": times.nbytes + trans.nbytes, "byteLength": quats.nbytes},
            ],
            "accessors": [
                {"bufferView": 0, "componentType": 5126, "count": frames, "type": "SCALAR"},
                {"bufferView": 1, "componentType": 5126, "count": frames, "type": "VEC3"},
                {"bufferView": 2, "componentType": 5126, "count": frames, "type": "VEC4"},
            ],
            "animations": [{
                "samplers": [
                    {"input": 0, "output": 1},
                    {"input": 0, "output": 2},
                ],
                "channels": [
                    {"sampler": 0, "target": {"node": 0, "path": "translation"}},
                    {"sampler": 1, "target": {"node": 1, "path": "rotation"}},
                ],
            }],
        }
        jbytes = json.dumps(gltf).encode("utf-8")
        while len(jbytes) % 4:
            jbytes += b" "
        total = 12 + 8 + len(jbytes) + 8 + len(blob)
        with open(path, "wb") as handle:
            handle.write(struct.pack("<4sII", b"glTF", 2, total))
            handle.write(struct.pack("<II", len(jbytes), 0x4E4F534A) + jbytes)
            handle.write(struct.pack("<II", len(blob), 0x004E4942) + blob)

    def _rigid_clip(self, frames=30, yaw=0.0, dz=0.8):
        """Generate a valid rigid SOMA30 clip moving forward with constant yaw."""
        c, s = float(np.cos(yaw)), float(np.sin(yaw))
        ry = np.array([[c, 0.0, s], [0.0, 1.0, 0.0], [-s, 0.0, c]], dtype=np.float32)
        local_r = np.broadcast_to(np.eye(3, dtype=np.float32), (frames, 30, 3, 3)).copy()
        local_r[:, 0] = ry
        root = np.zeros((frames, 3), dtype=np.float32)
        root[:, 1] = float(GM.SOMA30_REST[0][1])
        step = np.linspace(0.0, dz, frames, dtype=np.float32)
        root[:, 0] = step * s
        root[:, 2] = step * c
        return GM.fk_from_local(root, local_r, GM.SOMA30_PARENTS, GM.SOMA30_OFFSETS)

    def _assert_valid_motion_clip(self, pos, rot, *, fps=30.0):
        foot_idx = [GM.SOMA30_JOINTS.index(n) for n in GM.SOMA30_LEFT_FOOT + GM.SOMA30_RIGHT_FOOT]
        contacts = GM.detect_foot_contacts(pos, foot_idx, fps=fps)
        meta = {
            "format": Clip.FORMAT, "version": Clip.VERSION, "fps": fps,
            "up": "Y", "forward": "+Z", "units_per_meter": 1.0,
            "joints": list(GM.SOMA30_JOINTS), "parents": list(GM.SOMA30_PARENTS),
            "left_foot": list(GM.SOMA30_LEFT_FOOT), "right_foot": list(GM.SOMA30_RIGHT_FOOT),
        }
        return Clip.from_data(meta, {"positions": pos, "rotations": rot, "foot_contacts": contacts})

    def _fixture_clip(self):
        fix = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        aa = np.asarray(fix["local_axis_angle"], dtype=np.float64)
        t_n, j_n, _ = aa.shape
        local_r = np.zeros((t_n, j_n, 3, 3), dtype=np.float64)
        for t in range(t_n):
            for j in range(j_n):
                v = aa[t, j]
                ang = float(np.linalg.norm(v))
                if ang < 1e-8:
                    local_r[t, j] = np.eye(3)
                else:
                    k = v / ang
                    K = np.array([[0.0, -k[2], k[1]], [k[2], 0.0, -k[0]], [-k[1], k[0], 0.0]])
                    local_r[t, j] = np.eye(3) + np.sin(ang) * K + (1.0 - np.cos(ang)) * (K @ K)
        pos, rot = GM.fk_from_local(np.asarray(fix["root"], dtype=np.float64), local_r, fix["parents"], fix["offsets"])
        return fix, pos.astype(np.float32), rot.astype(np.float32)

    def test_canonical_soma30_matches_motion_walk_fixture_and_slerp_half_turn(self):
        fix, fp, fr = self._fixture_clip()
        self.assertEqual(list(GM.SOMA30_JOINTS), fix["joints"])
        self.assertEqual(list(GM.SOMA30_PARENTS), fix["parents"])
        for j, p in enumerate(GM.SOMA30_PARENTS):
            if p >= 0:
                fix_len = float(np.linalg.norm(fix["offsets"][j]))
                rest_len = float(np.linalg.norm(GM.SOMA30_OFFSETS[j]))
                self.assertAlmostEqual(fix_len, rest_len, places=3, msg=f"Bone length mismatch for {GM.SOMA30_JOINTS[j]}")
        self._assert_valid_motion_clip(fp, fr)

        # 180-degree _slerp_mat at weight 1.0 must reach target rotation (never collapse to identity!).
        eye = np.eye(3, dtype=np.float32)
        rot_180_y = np.array([[-1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, -1.0]], dtype=np.float32)
        at_one = GM._slerp_mat(eye, rot_180_y, 1.0)
        self.assertTrue(np.allclose(at_one, rot_180_y, atol=1e-4), at_one)
        at_half = GM._slerp_mat(eye, rot_180_y, 0.5)
        self.assertAlmostEqual(float(np.linalg.det(at_half)), 1.0, places=4)
        self.assertAlmostEqual(float(np.trace(at_half)), 1.0, places=3)  # 90-deg rotation has trace 1 + 2*cos(90)=1

    def test_rigid_stitching_90deg_turn_arm_constraint_root2d_and_airborne_contacts(self):
        # 1. Two 30-frame rigid segments joined across a 90-degree turn: exact 60 frames + passes motion_clip.from_data!
        seg_a = self._rigid_clip(30, yaw=0.0, dz=0.8)
        seg_b = self._rigid_clip(30, yaw=float(np.pi / 2.0), dz=0.8)
        stitched_p, stitched_r = GM.stitch_segments([seg_a, seg_b], blend_frames=6)
        self.assertEqual(stitched_p.shape, (60, 30, 3))
        self.assertEqual(stitched_r.shape, (60, 30, 3, 3))
        clip = self._assert_valid_motion_clip(stitched_p, stitched_r)
        self.assertEqual(clip.positions.shape[0], 60)

        # 2. Real motion_walk_fixture.json stitched to itself passes motion_clip.from_data (0% bone stretch).
        _, fp, fr = self._fixture_clip()
        fix_p, fix_r = GM.stitch_segments([(fp, fr), (fp, fr)], blend_frames=4)
        self.assertEqual(fix_p.shape[0], 2 * fp.shape[0])
        self._assert_valid_motion_clip(fix_p, fix_r)

        # 3. 90-degree upper-arm endpoint constraint preserves rigid bone lengths (passes motion_clip.from_data).
        arm_idx = GM.SOMA30_JOINTS.index("RightArm")
        local_t = np.broadcast_to(np.eye(3, dtype=np.float32), (1, 30, 3, 3)).copy()
        local_t[0, arm_idx] = np.array([[0.0, -1.0, 0.0], [1.0, 0.0, 0.0], [0.0, 0.0, 1.0]], dtype=np.float32)
        target_p, target_r = GM.fk_from_local(
            np.array([[0.0, float(GM.SOMA30_REST[0][1]), 0.0]], dtype=np.float32),
            local_t, GM.SOMA30_PARENTS, GM.SOMA30_OFFSETS,
        )
        ep_p, ep_r = GM.apply_pose_endpoints(
            seg_a[0].copy(), seg_a[1].copy(), GM.SOMA30_PARENTS,
            [{"type": "fullbody", "frame_indices": [0], "positions": target_p.tolist(), "rotations": target_r.tolist()}],
            window_frames=6,
        )
        self._assert_valid_motion_clip(ep_p, ep_r)

        # 4. 4 m root2d waypoint + conflicting endpoint: worker runs apply_pose_endpoints BEFORE pin_root -> root XZ stays at 4 m!
        both_constraints = [
            {"type": "fullbody", "frame_indices": [29], "positions": target_p.tolist(), "rotations": target_r.tolist()},
            {"type": "root2d", "frame_indices": [29], "smooth_root_2d": [[0.0, 4.0]]},
        ]
        root2d_p, root2d_r = GM.apply_pose_endpoints(seg_a[0].copy(), seg_a[1].copy(), GM.SOMA30_PARENTS, both_constraints, window_frames=6)
        root2d_p = GM.pin_root(root2d_p, 0, both_constraints)
        self._assert_valid_motion_clip(root2d_p, root2d_r)
        self.assertAlmostEqual(float(root2d_p[-1, 0, 2]), 4.0, places=2)

        # 5. Airborne 0.6 m feet return 0 contacts!
        airborne = np.tile(np.asarray(GM.SOMA30_REST, dtype=np.float32)[None, :, :], (12, 1, 1))
        airborne[:, :, 1] += 0.6
        foot_idx = [GM.SOMA30_JOINTS.index(n) for n in GM.SOMA30_LEFT_FOOT + GM.SOMA30_RIGHT_FOOT]
        self.assertFalse(bool(GM.detect_foot_contacts(airborne, foot_idx).any()))

        # 6. Static grounded clip marks feet planted.
        grounded = np.tile(np.asarray(GM.SOMA30_REST, dtype=np.float32)[None, :, :], (12, 1, 1))
        self.assertTrue(bool(GM.detect_foot_contacts(grounded, foot_idx).all()))

    def test_glb_parser_refuses_unrecognized_skeleton_and_f32_streams_load_rigid_clip(self):
        with tempfile.TemporaryDirectory() as tmp:
            good_glb = Path(tmp) / "clip.glb"
            self._build_minimal_glb(good_glb, frames=15)
            pos, rot = GM.parse_glb_skeleton_animation(good_glb)
            self.assertEqual(pos.shape, (15, 30, 3))
            self.assertAlmostEqual(float(pos[-1, 0, 2]), 1.0, places=5)
            self._assert_valid_motion_clip(pos, rot)

            bad_glb = Path(tmp) / "alien.glb"
            self._build_minimal_glb(bad_glb, frames=10, bone_names=("AlienTentacle0", "AlienTentacle1"))
            with self.assertRaises(ValueError) as caught:
                GM.parse_glb_skeleton_animation(bad_glb)
            self.assertIn("unrecognized_skeleton", str(caught.exception))

            # Upstream kimodo.cpp kmd-generate float32 streams.
            f32_dir = Path(tmp) / "kmd_out"
            f32_dir.mkdir()
            frames = 12
            roots = np.zeros((frames, 3), dtype=np.float32)
            roots[:, 1] = float(GM.SOMA30_REST[0][1])
            roots[:, 2] = np.linspace(0.0, 0.6, frames, dtype=np.float32)
            quats = np.zeros((frames, 30, 4), dtype=np.float32)
            quats[:, :, 3] = 1.0
            (f32_dir / "root_positions.f32").write_bytes(roots.tobytes())
            (f32_dir / "local_rotations_xyzw.f32").write_bytes(quats.tobytes())
            fp, fr = GM.parse_f32_streams(f32_dir / "root_positions.f32", f32_dir / "local_rotations_xyzw.f32")
            self.assertEqual(fp.shape, (frames, 30, 3))
            self.assertAlmostEqual(float(fp[-1, 0, 2]), 0.6, places=5)
            self._assert_valid_motion_clip(fp, fr)

    def test_ggml_worker_gpu_to_cpu_retry_proxy_strip_and_real_clip_read(self):
        """End-to-end test of kimodo_ggml_worker.py through motion_engine.Engine with manifest, proxy strip & Clip.read."""
        with tempfile.TemporaryDirectory() as tmp:
            env_dump = Path(tmp) / "child_env.json"
            cli_script = textwrap.dedent(f"""\
                #!{sys.executable}
                import json, os, sys, numpy as np
                from pathlib import Path
                Path({str(env_dump)!r}).write_text(json.dumps({{
                    "HTTP_PROXY": os.environ.get("HTTP_PROXY", ""),
                    "HTTPS_PROXY": os.environ.get("HTTPS_PROXY", ""),
                    "ALL_PROXY": os.environ.get("ALL_PROXY", ""),
                }}), encoding="utf-8")
                args = sys.argv[1:]
                backend = args[args.index("--backend") + 1]
                out = args[args.index("--output") + 1]
                frames = int(args[args.index("--frames") + 1])
                if backend != "cpu":
                    sys.stderr.write("Vulkan/Metal out of memory\\n")
                    sys.exit(2)
                rest = np.asarray({[list(r) for r in GM.SOMA30_REST]!r}, dtype=np.float32)
                pos = np.tile(rest[None, :, :], (frames, 1, 1))
                pos[:, :, 2] += np.linspace(0.0, 0.5, frames, dtype=np.float32)[:, None]
                rot = np.broadcast_to(np.eye(3, dtype=np.float32), (frames, 30, 3, 3)).copy()
                np.savez(out.replace(".glb", ".npz"), positions=pos, rotations=rot)
            """)
            bundle = _make_fake_bundle(Path(tmp) / "ggml", include_manifest=True, script_body=cli_script)
            out_stem = str(Path(tmp) / "out" / "clip1")
            with mock.patch.dict(os.environ, {"HTTPS_PROXY": "http://127.0.0.1:9", "ALL_PROXY": "socks5://127.0.0.1:9"}):
                engine = E.Engine(
                    "kimodo_ggml",
                    sys.executable,
                    {"ANGELO_KIMODO_GGML_DIR": str(bundle), "GGML_BACKEND": "metal", "KIMODO_TEXT_LAYER_CHUNK": "8"},
                )
                try:
                    skel = engine.wait(engine.request("skeleton"), 20)
                    self.assertTrue(skel["ok"])
                    self.assertEqual(len(skel["joints"]), 30)
                    gen = engine.wait(engine.request(
                        "generate",
                        segments=[{"text": "A person walks", "seconds": 1.0, "seed": 7}],
                        seed=7,
                        out=out_stem,
                        units="hips",
                    ), 30)
                    self.assertTrue(gen["ok"], gen)
                    self.assertEqual(gen["backend"], "cpu")
                    self.assertEqual(gen["engine"], "kimodo_ggml")
                    # Validate generated output through the REAL motion_clip.read() production loader!
                    loaded = Clip.read(out_stem)
                    self.assertEqual(loaded.positions.shape, (30, 30, 3))
                    # Verify offline proxy vars were stripped.
                    seen_env = json.loads(env_dump.read_text(encoding="utf-8"))
                    self.assertEqual(seen_env["HTTPS_PROXY"], "")
                    self.assertEqual(seen_env["ALL_PROXY"], "")
                finally:
                    engine.stop()


if __name__ == "__main__":
    unittest.main()
