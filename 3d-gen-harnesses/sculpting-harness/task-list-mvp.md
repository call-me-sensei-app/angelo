# Sculpting Harness — MVP Task List

- **Level:** MVP only (implements `design/01-mvp.md`)
- **Not covered here:** anything from Medium/Complete (`design/02-medium.md`, `design/03-complete.md`)
- **Date:** 2026-12-21

Task IDs: `SH-M-nn`. Estimate: **S** ≤ 2 h, **M** ≤ half-day, **L** ≤ 1 day (single engineer,
familiar with Blender Python).

## Summary

| ID | Title | Depends on | Concepts | Est |
|---|---|---|---|---|
| SH-M-01 | Repo scaffold, CLI, config | — | — | S |
| SH-M-02 | Task manifest schema + validator + fixture | 01 | — | S |
| SH-M-03 | Reference image → silhouette mask helper | 01 | S7 | S |
| SH-M-04 | Blender worker process + JSON-lines RPC | 01 | S1 | M |
| SH-M-05 | Worker scene core: clay object, units, save/load, state_hash | 04 | S1, S2 | M |
| SH-M-06 | Ops: add_blob / add_capsule / add_box + voxel-remesh union | 05 | S2 | M |
| SH-M-07 | Op: carve (boolean difference + remesh) | 06 | S2 | M |
| SH-M-08 | Masked deform ops: inflate / deflate / grab / smooth + masks | 06 | S2, S3 | L |
| SH-M-09 | Op: mirror | 06 | S2 | S |
| SH-M-10 | Mesh check module | 05 | S6 | M |
| SH-M-11 | Render rig v1: 4 ortho views, clay + silhouette | 05 | S5 | M |
| SH-M-12 | Metrics: silhouette IoU + bbox error | 11, 03 | S7 | S |
| SH-M-13 | Tool layer: JSON schemas, validation, dispatch | 06–12 | S2, S3, S10 | M |
| SH-M-14 | Agent loop + system prompt + multimodal tool results | 13 | S8, S10, S11 | M |
| SH-M-15 | Trace + ops-log writers | 01 | S4, S9 | S |
| SH-M-16 | Budgets & guardrails | 13, 14 | S10 | M |
| SH-M-17 | Finish flow + export | 10, 11, 16 | S6, S10 | S |
| SH-M-18 | Report generator | 15, 12 | S9 | S |
| SH-M-19 | Dry-run agent + smoke tests (pytest) | 14 | — | M |
| SH-M-20 | README, usage, fixture docs | all | — | S |

---

## Tasks

### SH-M-01 — Repo scaffold, CLI, config

- **Depends on:** —
- **Estimate:** S
- **Files:** `sculpt_harness/__init__.py`, `cli.py`, `config.py`, `pyproject.toml`, `.gitignore`
- **Description**
  - CLI: `sculpt-harness run --task <dir> --out <dir> [--model M] [--max-steps N] [--dry-run] [--resume]`.
  - Config loader: defaults + env (`BLENDER_BIN`, provider key), `config.yaml` optional.
  - Run directory creation: `runs/<run_id>/{renders,traces…}`; run id = UTC timestamp + short hash.
- **Acceptance criteria**
  - `python -m sculpt_harness.cli --help` exits 0 and lists subcommands.
  - Missing `--task` path → exit code 2 with a one-line error.
  - `BLENDER_BIN` not found → clear error before any run starts.

### SH-M-02 — Task manifest schema + validator + fixture

- **Depends on:** SH-M-01
- **Estimate:** S
- **Files:** `manifest.py`, `tests/test_manifest.py`, `tasks/diving_suit_mvp/{task.json,spec.md}`
- **Description**
  - `task.json` schema per design §5 (`id`, `spec`, `reference_images`, optional `reference_masks`,
    `views`, `units`, `target_size_m`, `budgets`).
  - Validator: required keys, view names ⊆ rig views, finite numbers, budget ints > 0.
  - Fixture: the vintage diving suit spec (one paragraph), 4 reference images + matching masks.
- **Acceptance criteria**
  - Valid fixture passes; missing budget key / bad view / negative number → validation error listing all problems.
  - `tests/test_manifest.py` covers valid, invalid, unknown view.

### SH-M-03 — Reference image → silhouette mask helper

- **Depends on:** SH-M-01
- **Estimate:** S
- **Files:** `prep_refs.py`, `tasks/diving_suit_mvp/refs/`, `tests/test_prep_refs.py`
- **Description**
  - Read `task.json` `reference_images`; threshold background (near-white/near-black → transparent) to a binary mask.
  - Write `<view>_mask.png` (same dimensions as source); optional contact-sheet preview `refs/_contact.png`.
  - Do not overwrite existing masks unless `--force`.
- **Acceptance criteria**
  - Running on the fixture produces 4 masks with same size as inputs.
  - A synthetic test image (white bg, grey blob) yields mask area ≈ blob area ±2%.
  - Missing image file → actionable error naming the file.

### SH-M-04 — Blender worker process + JSON-lines RPC

- **Depends on:** SH-M-01
- **Estimate:** M
- **Files:** `blender_worker.py`, `rpc.py`
- **Description**
  - Spawn `blender --background --factory-startup --python -m sculpt_harness.blender_worker`.
  - Protocol: one JSON object per line on stdin/stdout: `{id, method, params}` →
    `{id, ok, result}` / `{id, ok:false, error:{type,message}}`.
  - Per-request timeout, kill on timeout, crash detection (nonzero exit), shutdown method.
  - Worker stderr → `worker.log` in run dir.
- **Acceptance criteria**
  - Round-trip `ping` and `create_box` in < 10 s in a fresh environment.
  - Artificial `sleep` > timeout → timeout error with kill.
  - Killing the worker process yields a structured worker-crash error, not a hung harness.

### SH-M-05 — Worker scene core: clay object, units, save/load, `state_hash`

- **Depends on:** SH-M-04
- **Estimate:** M
- **Files:** `blender_ops.py`, `blender_worker.py`
- **Description**
  - `reset_scene()` → metric units, empty scene; `create_clay()` → mesh object named `clay`.
  - `save_blend(path)`, `load_blend(path)`, `export_glb(path)`.
  - `state_hash(obj)` = sha1 over rounded vertex coords (1e-5) + face indices.
  - `mesh_stats(obj)` = `{verts, faces, state_hash}`.
- **Acceptance criteria**
  - Create → stats; save → load → same `state_hash`.
  - `export_glb` creates a non-empty file that loads back (or at least file size > 0).
  - `state_hash` differs after any vertex change.

### SH-M-06 — Ops: `add_blob` / `add_capsule` / `add_box` + voxel-remesh union

- **Depends on:** SH-M-05
- **Estimate:** M
- **Files:** `blender_ops.py`
- **Description**
  - Create UV sphere / capsule (cylinder + caps) / box at `center` with `size`;
    join into `clay`; set `mesh.remesh_voxel_size`; `bpy.ops.object.voxel_remesh()` (OpenVDB union).
  - Voxel size source: `params.voxel_size` or `bbox_diag / 64` default.
  - Return `mesh_stats`.
- **Acceptance criteria**
  - Single blob → watertight, manifold, volume within 5% of analytic sphere volume.
  - Two overlapping blobs → one surface; union volume > either single volume; still watertight.
  - Recorded in `ops.jsonl` by the dispatcher (SH-M-15 hook).

### SH-M-07 — Op: `carve` (boolean difference + remesh)

- **Depends on:** SH-M-06
- **Estimate:** M
- **Files:** `blender_ops.py`
- **Description**
  - Build cutter primitive (sphere/box/capsule), BOOLEAN DIFFERENCE modifier, apply, voxel remesh,
    return stats. Catch Blender boolean failures → structured error, leave mesh unchanged.
- **Acceptance criteria**
  - Sphere cut from cube: still manifold/watertight; volume decreases by ≈ sphere volume.
  - Boolean failure case (test) leaves previous `state_hash` unchanged.

### SH-M-08 — Masked deform ops + masks module

- **Depends on:** SH-M-06
- **Estimate:** L
- **Files:** `masks.py`, `blender_ops.py`, `tests/test_masks.py`
- **Description**
  - `masks.py`: `mask_weight(vert, mask)` for `sphere`/`box`, smoothstep falloff to 0 at boundary.
  - `inflate/deflate(mask, amount)`: `v += normal * amount * w`.
  - `grab(mask, delta)`: `v += delta * w`.
  - `smooth(mask, iterations 1..10)`: Laplacian smooth weighted by `w`.
  - Recompute normals afterward; return stats.
- **Acceptance criteria**
  - Falloff: w=1 at center, 0 at boundary, monotone; unit tests.
  - Inflate: center vertex displacement ≈ `amount` along normal (±5%); vertices outside mask unchanged
    exactly (max displacement 0.0).
  - Grab: displacement equals `delta * w`; smooth reduces mean local curvature (test metric).

### SH-M-09 — Op: `mirror`

- **Depends on:** SH-M-06
- **Estimate:** S
- **Files:** `blender_ops.py`
- **Description**
  - bmesh `symmetrize` across the plane through object bbox center, axis `x|y|z`, keep positive side.
- **Acceptance criteria**
  - Asymmetric test mesh becomes symmetric (vertex-set mirror check).
  - Idempotent: `mirror` twice has same `state_hash` as once; resulting mesh passes manifold check.

### SH-M-10 — Mesh check module

- **Depends on:** SH-M-05
- **Estimate:** M
- **Files:** `metrics.py`, `tests/test_metrics.py`
- **Description**
  - `check_mesh(obj) -> {ok, checks:{manifold, watertight, volume_positive, no_degenerate, bbox_ok, tri_budget}, stats:{…}, failures:[…]}`.
  - Manifold: every edge has exactly 2 link faces. Watertight: no boundary edges.
  - Volume via bmesh `calc_volume(signed=True)`. Degenerate: any face area < 1e-12 or NaN.
  - `tri_budget` compares `faces` with `budgets.max_tris`.
- **Acceptance criteria**
  - Unit cube: all pass, volume 1.0 ± 1e-6. Open plane: watertight fails.
  - NaN injected vertex → degenerate fails. Over-budget fake count → tri_budget fails.

### SH-M-11 — Render rig v1 (4 ortho views, `clay` + `silhouette`)

- **Depends on:** SH-M-05
- **Estimate:** M
- **Files:** `render.py`, `blender_worker.py`
- **Description**
  - Views: `front`, `right`, `back`, `three_quarter` (orthographic, framing the bbox with margin).
  - `clay`: workbench engine, flat grey single material, fixed lighting off/on as available.
  - `silhouette`: white emission on black (or `film_transparent` alpha), 512×512, no AA randomness.
  - Save `renders/<seq>_<pass>_<view>.png`; return paths + image dims; deterministic settings.
- **Acceptance criteria**
  - 4 views render, object framed identically across passes (same camera).
  - Re-render of same `state_hash` → byte-identical PNG (hash equal).
  - Silhouette mask has both foreground and background pixels.

### SH-M-12 — Metrics: silhouette IoU + bbox error

- **Depends on:** SH-M-11, SH-M-03
- **Estimate:** S
- **Files:** `metrics.py`, `tests/test_metrics.py`
- **Description**
  - Load rendered silhouette + reference mask, resize to a common grid (256²), binarize at 0.5.
  - `IoU = |A∩B| / |A∪B|` per view + mean. `bbox_error` from mesh bbox vs `target_size_m` (normalized L1).
  - If `reference_masks` absent → `None` (no crash).
- **Acceptance criteria**
  - Identical masks → 1.0; disjoint → 0.0; half-overlap square → 1/3 (±1e-6).
  - Works on different-size inputs (resize path); returns `None` cleanly when no masks.

### SH-M-13 — Tool layer: JSON schemas, validation, dispatch

- **Depends on:** SH-M-06 … SH-M-12
- **Estimate:** M
- **Files:** `tools.py`
- **Description**
  - Tool schema list (name, JSON schema, handler) for: `add_blob`, `carve`, `inflate`, `deflate`,
    `grab`, `smooth`, `mirror`, `remesh`, `render`, `check`, `finish`.
  - Validation: finite numbers, `radius > 0`, `|amount| <= 2*radius`, `iterations 1..10`,
    `voxel_size 0.002..0.05`, mask required for deform ops, coordinates within ±10 m.
  - Dispatch to worker over RPC; wrap errors as `{ok:false, error:{type,message}}`.
  - `render` and `check` compose metrics from SH-M-10/12.
- **Acceptance criteria**
  - Table-driven tests: valid args accepted; negative radius rejected; missing mask rejected;
    unknown tool → structured error (loop continues).
  - Invalid call never reaches the worker (assert no RPC emitted).

### SH-M-14 — Agent loop + system prompt + multimodal tool results

- **Depends on:** SH-M-13
- **Estimate:** M
- **Files:** `agent.py`, `prompts/sculptor_mvp.md`
- **Description**
  - Minimal provider adapter: chat completion with tools, tool role messages, token accounting.
  - After a `render` result, attach the produced PNGs to the following user message (image content).
  - Loop until `finish` or budget; per-turn step counting; log `llm_call` events.
  - System prompt: object, views, units, "coarse → fine", "look at renders before another edit",
    "call finish only after check passes", tool list, budgets.
- **Acceptance criteria**
  - Dry-run agent path executes the full loop (SH-M-19).
  - One real run on the fixture either completes or stops on budget without uncaught exceptions.
  - Trace contains `llm_call` events with token counts, and renders are attached (assert message has image part).

### SH-M-15 — Trace + ops-log writers

- **Depends on:** SH-M-01
- **Estimate:** S
- **Files:** `trace.py`
- **Description**
  - `TraceWriter(path)`: `emit(kind, name, **fields)`; monotonic `seq`; ISO timestamps; flush per line.
  - `OpLogWriter(path)`: one line per mutating op (`seq, op, args, state_hash, verts, faces`).
  - `summarize_buckets(trace_path) -> {llm, tool, render, verify, other}` (durations from `t_start/t_end`).
  - Helper timer context manager.
- **Acceptance criteria**
  - Round-trip read events; seq strictly increasing.
  - Bucket sums ≤ wall total; synthetic trace test computes known buckets.
  - ops.jsonl gets exactly one line per mutating op.

### SH-M-16 — Budgets & guardrails

- **Depends on:** SH-M-13, SH-M-14
- **Estimate:** M
- **Files:** `config.py`, `agent.py`, `tools.py`, `blender_worker.py`
- **Description**
  - Enforce `max_steps`, `max_minutes`, `max_render_calls`, per-call timeouts (120 s soft / 300 s kill).
  - Path sandbox: all tool writes inside `runs/<id>/`; task dir read-only.
  - Argument bounds from SH-M-13; tri cap via check.
  - On budget hit: stop cleanly, set `status = budget_exhausted` in trace `run_end`.
- **Acceptance criteria**
  - Tiny-budget test stops at step limit exactly.
  - Timeout simulation → error tool result, run continues.
  - Attempted write outside run dir → rejected with error.

### SH-M-17 — Finish flow + export

- **Depends on:** SH-M-10, SH-M-11, SH-M-16
- **Estimate:** S
- **Files:** `orchestrator.py`, `blender_worker.py`
- **Description**
  - `finish(summary)` → run `check`; if ok → `final.blend`, `final.glb`, final renders,
    `status=ok`; if not → return failures to agent (no export, loop continues).
  - After 3 failed finish attempts → end with `status=unfinished`.
- **Acceptance criteria**
  - Bad mesh: finish returns `{ok:false, failures}` and does not write final files.
  - Good mesh: final files exist and report exists; process exit code 0.

### SH-M-18 — `report.md` generator

- **Depends on:** SH-M-15, SH-M-12
- **Estimate:** S
- **Files:** `report.py`
- **Description**
  - From `trace.jsonl` + `ops.jsonl`: run status, model/tokens, totals, timeline bucket table,
    final check table, per-view silhouette IoU + mean, bbox, file paths.
- **Acceptance criteria**
  - Generated for dry run; numbers equal an independent recomputation from trace (test).
  - Markdown renders without missing sections.

### SH-M-19 — Dry-run agent + smoke tests (`pytest`)

- **Depends on:** SH-M-14
- **Estimate:** M
- **Files:** `agent.py` (`--dry-run`), `tests/test_dry_run.py`
- **Description**
  - Scripted agent: 2–3 blobs → remesh → check → finish; no LLM/network.
  - Pytest suite: metrics, masks, manifest, trace, dry-run end-to-end (subprocess, `BLENDER_BIN` from env).
- **Acceptance criteria**
  - `pytest` green in CI container; dry-run produces trace/ops/report/final files.
  - Two consecutive dry runs give identical metrics (determinism).

### SH-M-20 — README, usage, fixture documentation

- **Depends on:** all
- **Estimate:** S
- **Files:** `sculpting-harness/README.md`
- **Description**
  - What it is, install (Python deps, Blender version), env vars, task layout, CLI, outputs,
    known limits (item 14 of the design), how to run dry-run vs real.
- **Acceptance criteria**
  - Following README from a clean checkout reproduces the dry run and one real run.

---

## Suggested milestones (implementation order)

| Milestone | Tasks | Outcome |
|---|---|---|
| **M1 — core** | 01, 02, 03, 04, 05, 06, 10, 11 | Worker can add blobs, remesh, check, render 4 views |
| **M2 — sculpt ops** | 07, 08, 09, 12, 13 | Full op API + validation + IoU available as tools |
| **M3 — agent** | 14, 15, 16 | One LLM agent can run a task under budget with a trace |
| **M4 — finish/report** | 17, 18 | Run produces final assets + report |
| **M5 — tests/docs** | 19, 20 | Deterministic CI smoke test + README |

## Definition of done (copied from design §2)

1. `sculpt-harness run --task tasks/diving_suit_mvp --out runs/<id>` runs without manual steps, exit 0.
2. Final mesh passes manifold/watertight/volume/tri-budget checks.
3. `trace.jsonl` yields timeline buckets `llm / tool / render / verify`.
4. Silhouette IoU computed for every view, written to trace + report.
5. Dry-run re-run gives identical metrics.
6. Budget-exhausted runs still produce `report.md` and leave the `.blend`.
