# Parts Harness — MVP Task List

- **Level:** MVP only (implements `design/01-mvp.md`)
- **Not covered here:** anything from Medium/Complete (`design/02-medium.md`, `design/03-complete.md`)
- **Date:** 2026-12-21

Task IDs: `PH-M-nn`. Estimate: **S** ≤ 2 h, **M** ≤ half-day, **L** ≤ 1 day (single engineer,
familiar with Blender Python).

## Summary

| ID | Title | Depends on | Concepts | Est |
|---|---|---|---|---|
| PH-M-01 | Repo scaffold, CLI, config | — | — | S |
| PH-M-02 | Task manifest schema + validator + fixture | 01 | P2 | S |
| PH-M-03 | `blender_exec`: run program, `result.json`, error capture | 01 | P1, P5 | M |
| PH-M-04 | Program contract: import `program.py`, call `build()`, validate dict | 03 | P4 | M |
| PH-M-05 | Per-part stats + per-part `state_hash` | 04 | P4 | M |
| PH-M-06 | Per-part geometry checks | 05 | P6 | M |
| PH-M-07 | Parts presence + scene size checks | 02, 06 | P7 | S |
| PH-M-08 | Render rig v1 (clay + silhouette) from the built scene | 04 | P8 | M |
| PH-M-09 | Program snapshots, snapshot index, static lint | 01 | P3 | M |
| PH-M-10 | Tool layer: schemas, validation, dispatch | 05–09 | P4, P7, P10 | M |
| PH-M-11 | Agent loop + system prompt + multimodal | 10 | P10 | M |
| PH-M-12 | Trace v1 writer + bucket summary | 01 | P9 | S |
| PH-M-13 | Budgets & guardrails | 10, 11 | P10 | M |
| PH-M-14 | Finish flow + export | 06, 07, 13 | P10 | S |
| PH-M-15 | `report.md` generator | 12, 06, 07 | P9 | S |
| PH-M-16 | Dry-run agent + smoke tests (pytest) | 11 | — | M |
| PH-M-17 | README, usage, fixture docs | all | — | S |

---

## Tasks

### PH-M-01 — Repo scaffold, CLI, config

- **Depends on:** —
- **Estimate:** S
- **Files:** `parts_harness/__init__.py`, `cli.py`, `config.py`, `pyproject.toml`, `.gitignore`
- **Description**
  - CLI: `parts-harness run --task <dir> --out <dir> [--model M] [--max-steps N] [--dry-run] [--resume]`.
  - Config loader: defaults + env (`BLENDER_BIN`, provider key), optional `config.yaml`.
  - Run directory creation: `runs/<run_id>/{programs,renders,…}`; run id = UTC timestamp + short hash.
- **Acceptance criteria**
  - `python -m parts_harness.cli --help` exits 0 and lists subcommands.
  - Missing `--task` path → exit code 2 with a one-line error.
  - `BLENDER_BIN` not found → clear error before any run starts.

### PH-M-02 — Task manifest schema + validator + fixture

- **Depends on:** PH-M-01
- **Estimate:** S
- **Files:** `manifest.py`, `tests/test_manifest.py`, `tasks/diving_suit_mvp/{task.json,spec.md,refs/}`
- **Description**
  - Schema per design §5: `id`, `spec`, `expected_parts` (non-empty list of unique names),
    optional `reference_images`, `views`, `units`, `target_size_m`, `budgets`
    (`max_steps`, `max_minutes`, `max_runtime_s`, `max_program_chars`).
  - Fixture: diving suit spec (describe helmet, collar, torso, arms, legs, portholes, hoses,
    clamps, belt, valve), `expected_parts` list of 16 names, 4 reference images.
- **Acceptance criteria**
  - Valid fixture passes; duplicate part names / missing budget key / bad view → validation error listing all problems.
  - `tests/test_manifest.py` covers valid, invalid, duplicate names, unknown view.

### PH-M-03 — `blender_exec`: run program, `result.json`, error capture

- **Depends on:** PH-M-01
- **Estimate:** M
- **Files:** `runner.py`, `blender_exec.py`
- **Description**
  - Runner spawns `blender --background --factory-startup --python -m parts_harness.blender_exec -- <program.py> <out_dir>`; returns exit code, stdout/stderr (truncated), duration.
  - `blender_exec`: reset scene, import `program.py` via importlib, call `build()`;
    on exception write `result.json` `{ok:false, error:{type, message, traceback}}` and exit 1;
    on success write `result.json` `{ok:true, …}` and exit 0.
  - Per-run timeout from budget (`max_runtime_s`) enforced by runner (kill process group).
- **Acceptance criteria**
  - A program returning two cubes produces `result.json` with `ok:true` and 2 part entries.
  - A program raising `NameError` yields `ok:false` with `error.type="name"` (or `"program_error"`) and a traceback the agent can read.
  - A program with `time.sleep(999)` is killed at timeout; `result.json` records `timeout`.

### PH-M-04 — Program contract: import `program.py`, call `build()`, validate dict

- **Depends on:** PH-M-03
- **Estimate:** M
- **Files:** `blender_exec.py`
- **Description**
  - Import via `importlib.util.spec_from_file_location`; call `build()`.
  - Validate: return is a `dict`; all keys `str`; all values `bpy.types.Object` with `type == 'MESH'`.
  - Compute `missing` (= expected − returned) and `extra` (= returned − expected).
  - Record in `result.json`: `parts: {name: {...}}`, `missing`, `extra`, `build_dict_ok`.
- **Acceptance criteria**
  - Non-dict return → `build_dict_ok=false`, `error.type="build_contract"`, message says what was returned.
  - Non-mesh object (light/camera/empty) → `error.type="build_contract"` naming the part.
  - Missing/extra computation unit-tested.

### PH-M-05 — Per-part stats + per-part `state_hash`

- **Depends on:** PH-M-04
- **Estimate:** M
- **Files:** `blender_exec.py` (helper module `stats.py`)
- **Description**
  - Per part: `verts`, `faces`, `volume` (signed, bmesh), `bbox` (world-space min/max), `matrix_finite` (all finite, scale > 0), `state_hash` (sha1 over rounded world-space vertex coords 1e-5 + face indices).
  - Also scene-level `scene_bbox`.
- **Acceptance criteria**
  - Unit cube part: volume 1.0 ± 1e-6, bbox [1,1,1], hash stable across two runs.
  - Moving a part changes its bbox and hash; two identical parts have equal hashes (hash is geometry-only — document if name included: exclude name).
  - NaN in transform → `matrix_finite=false`.

### PH-M-06 — Per-part geometry checks

- **Depends on:** PH-M-05
- **Estimate:** M
- **Files:** `checks.py`, `tests/test_checks.py`
- **Description**
  - `check_part(stats) -> {manifold, watertight, volume_ok, finite_transform}` using bmesh:
    non-manifold edge count (edges with != 2 link faces), boundary edges, signed volume > 0.
  - Pure function over the stats dict where possible; the bmesh-dependent part runs in `blender_exec`
    and its booleans are stored in `result.json` (`manifold_ok`, `watertight_ok`, `volume_ok`).
- **Acceptance criteria**
  - Closed cube passes all; open plane fails `watertight`; inverted normals fail `volume_ok`;
    two joined-but-overlapping shells (non-manifold) fail `manifold`.
  - Unit tests over synthetic stats dicts + one Blender-side test.

### PH-M-07 — Parts presence + scene size checks

- **Depends on:** PH-M-02, PH-M-06
- **Estimate:** S
- **Files:** `checks.py`, `tests/test_checks.py`
- **Description**
  - `check_presence(result)`: `missing == []` (else failed code `parts_missing` with names);
    `extra` → warning `extra_parts`.
  - `check_scene_size(result, target_size_m, tol=0.15)`: per axis, `|bbox_i − target_i| / target_i <= tol`.
- **Acceptance criteria**
  - Missing name → failure lists it; extra name → warning only.
  - Scene 10% off → pass; 25% off → fail with actual/expected per axis.
  - When `target_size_m` absent → check skipped (not failed).

### PH-M-08 — Render rig v1 (clay + silhouette)

- **Depends on:** PH-M-04
- **Estimate:** M
- **Files:** `render.py`, `blender_exec.py` (or a `render_worker` mode)
- **Description**
  - Same rig convention as sculpting harness: 4 ortho views (`front`, `right`, `back`, `three_quarter`)
    framing the scene bbox; `clay` (workbench flat grey) and `silhouette` (white on black/alpha), 512².
  - Implemented as a separate Blender invocation that opens `scene.blend` and renders given view/pass;
    returns file paths + image sizes.
  - Deterministic settings.
- **Acceptance criteria**
  - 4 views rendered for a test scene; object framed consistently across passes.
  - Re-render same scene → identical PNG hash.
  - `render` before any successful run → tool error `no_scene`.

### PH-M-09 — Program snapshots, snapshot index, static lint

- **Depends on:** PH-M-01
- **Estimate:** M
- **Files:** `snapshots.py`, `tests/test_snapshots.py`
- **Description**
  - `write_program(code)` → `ast.parse` check; size check (`<= max_program_chars`);
    static lint: reject tokens `open(`, `os.`, `sys.`, `socket`, `subprocess`, `requests`, `urllib`,
    `eval(`, `exec(`, `__import__` outside comments/strings (conservative token scan);
    write `programs/NNNN.py`; update `programs/index.json` with `{id, sha1, chars, syntax_ok, lint_ok}`.
  - `read_program()` → current code; `current_snapshot_id`.
- **Acceptance criteria**
  - Syntax error → `syntax_ok=false`, message, **no snapshot written**.
  - Lint hit → rejected with the matched token and line (no snapshot).
  - Valid write increments id and appends index entry (sha1 matches file bytes).

### PH-M-10 — Tool layer: schemas, validation, dispatch

- **Depends on:** PH-M-05 … PH-M-09
- **Estimate:** M
- **Files:** `tools.py`
- **Description**
  - Tools: `write_program(code)`, `read_program()`, `run_program()`, `check()`, `render(pass, views?)`, `finish(summary)`.
  - `run_program`: snapshot latest → run blender_exec → merge `result.json` into tool result → attach per-part stats.
  - `check`: run all MVP checks (PH-M-06/07), return `{passed, failed:[{code, part?, message}], stats}`.
  - Validation for all args; errors as `{ok:false, error:{type,message}}`.
  - `finish` handled by orchestrator hook (PH-M-14).
- **Acceptance criteria**
  - Table-driven tests: valid args accepted; wrong pass name rejected; `write_program` oversize rejected.
  - `run_program` with no snapshot → structured error.
  - `check` after failed run reports `exec_ok` failure.

### PH-M-11 — Agent loop + system prompt + multimodal

- **Depends on:** PH-M-10
- **Estimate:** M
- **Files:** `agent.py`, `prompts/modeler_mvp.md`
- **Description**
  - Minimal provider adapter (chat + tools + tool results); `write_program` result on failure is a normal tool result the model can retry.
  - Attach render PNGs to the next model turn.
  - Loop until `finish` succeeds or budget exhausted; count steps; log `llm_call` with tokens.
  - System prompt: spec + expected parts + program contract (`build() -> dict`) + tool list +
    "keep constants at the top", "after run_program call check and fix the highest-severity failure",
    "look at renders before finish", budgets.
- **Acceptance criteria**
  - Dry-run path executes the full loop (PH-M-16).
  - One real run on the fixture completes or stops on budget without uncaught exceptions.
  - Trace contains `llm_call` events with token counts; render images attached (assert message contains image part).

### PH-M-12 — Trace v1 writer + bucket summary

- **Depends on:** PH-M-01
- **Estimate:** S
- **Files:** `trace.py`
- **Description**
  - `TraceWriter(path)`: `emit(kind, name, **fields)`; monotonic `seq`; ISO timestamps; flush per line.
  - `summarize_buckets(trace_path) -> {llm, tool, render, verify, other}`.
  - Optional: log `blender_startup_ms` in `run_program` events (worker timestamp at import vs subprocess start).
- **Acceptance criteria**
  - Round-trip read; seq strictly increasing; synthetic trace test computes known buckets.
  - `summarize_buckets` sums ≤ wall total.

### PH-M-13 — Budgets & guardrails

- **Depends on:** PH-M-10, PH-M-11
- **Estimate:** M
- **Files:** `config.py`, `agent.py`, `runner.py`, `tools.py`
- **Description**
  - Enforce `max_steps`, `max_minutes`, `max_runtime_s` (per run), `max_program_chars`.
  - Path sandbox: writes only inside `runs/<id>/`; task dir read-only.
  - Static lint block (from PH-M-09) is part of `write_program`, not a guardrail after the fact.
  - On budget hit: clean stop, `run_end.status = "budget_exhausted"`.
- **Acceptance criteria**
  - Tiny-budget test stops at step limit exactly.
  - Timeout test (sleep program) yields `run_program` timeout error result; loop continues.
  - Write outside run dir rejected.

### PH-M-14 — Finish flow + export

- **Depends on:** PH-M-06, PH-M-07, PH-M-13
- **Estimate:** S
- **Files:** `orchestrator.py`, `blender_exec.py`
- **Description**
  - `finish(summary)` → run `check` on last run; if pass → copy `final_program.py`, keep `scene.blend`,
    `scene.glb`, final renders, `status=ok`, exit 0.
  - If fail → return failures to agent (loop continues); after 3 failed finishes → `status=unfinished`.
  - Requires a successful `run_program` after the latest `write_program`.
- **Acceptance criteria**
  - Finish on a failing run returns `{ok:false, failures}` and writes no final files.
  - Finish after a passing run writes `final_program.py`, `scene.blend`, `scene.glb` and report.

### PH-M-15 — `report.md` generator

- **Depends on:** PH-M-12, PH-M-06, PH-M-07
- **Estimate:** S
- **Files:** `report.py`
- **Description**
  - From `trace.jsonl` + `result.json` + checks: status, model/tokens, totals, timeline buckets,
    check table (passed/failed), per-part stats table, scene bbox vs target, snapshot count,
    file paths.
- **Acceptance criteria**
  - Generated for dry run; numbers equal independent recomputation from trace/result (test).
  - Markdown renders with all sections present.

### PH-M-16 — Dry-run agent + smoke tests (`pytest`)

- **Depends on:** PH-M-11
- **Estimate:** M
- **Files:** `agent.py` (`--dry-run`), `tests/test_dry_run.py`, `tests/test_runner.py`
- **Description**
  - Scripted agent: writes a small program (2 named parts: cube + cylinder from `expected_parts` subset
    fixture or the full fixture program), `run_program` → `check` → `finish`; no LLM/network.
  - Test fixture: a tiny `tasks/smoke_two_parts/` so CI doesn't need the full suit.
  - Pytest: checks, snaps, manifest, runner error paths, dry-run end-to-end.
- **Acceptance criteria**
  - `pytest` green in CI (requires `BLENDER_BIN`); dry-run produces run dir with trace/report/final files.
  - Two consecutive dry runs give identical metrics and per-part hashes.

### PH-M-17 — README, usage, fixture documentation

- **Depends on:** all
- **Estimate:** S
- **Files:** `parts-harness/README.md`
- **Description**
  - What it is, install (Python deps, Blender version), env vars, task layout, program contract,
    CLI, outputs, known limits (design §15), dry-run vs real.
- **Acceptance criteria**
  - Following README from a clean checkout reproduces the dry run and one real run.

---

## Suggested milestones (implementation order)

| Milestone | Tasks | Outcome |
|---|---|---|
| **M1 — executor + checks** | 01, 02, 03, 04, 05, 06, 07 | A program runs in Blender; parts get stats; checks work |
| **M2 — render + tools** | 08, 09, 10 | Snapshots, renders, and the full tool layer |
| **M3 — agent** | 11, 12, 13 | One LLM agent can run a task under budget with a trace |
| **M4 — finish/report** | 14, 15 | Final assets + report |
| **M5 — tests/docs** | 16, 17 | Deterministic CI smoke test + README |

## Definition of done (copied from design §2)

1. `parts-harness run --task tasks/diving_suit_mvp --out runs/<id>` runs without manual steps, exit 0.
2. Final `program.py` executes; every `expected_parts` name present; per-part manifold/watertight/volume pass; scene size within tolerance.
3. `trace.jsonl` yields timeline buckets `llm / tool / render / verify`.
4. Snapshot index has one entry per `write_program`; run result per snapshot stored.
5. Dry-run re-run gives identical metrics; budget-exhausted runs still write `report.md`.
