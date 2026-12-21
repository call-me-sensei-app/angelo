# Parts Harness — Design 01: MVP

- **Harness:** `parts-harness` (Method 2 — primitives & hard-surface, "shape as program")
- **Level:** MVP (v0.1)
- **Status:** design, not yet implemented
- **Date:** 2026-12-21
- **Reference context:** the post describes ChatGPT-6.2 Astra building a vintage diving suit from
  cylinders and separate parts (helmet, torso, hoses, fittings) in 25 min. This harness replicates
  that approach: **an agent writes a parametric Blender Python program that builds named parts**,
  executes it, checks the result, and repairs.

---

## 1. Goal and scope

Prove one end-to-end loop on one task:

> `spec + expected part list (+ optional reference images)` → **single LLM agent** →
> writes/edits `program.py` → headless Blender executes → deterministic checks + renders →
> agent fixes → final `program.py` + `scene.blend` + trace + report.

### In scope (MVP)

- Single process, single run, single task directory.
- **Program-as-artifact**: `program.py` is the single source of truth; snapshots on every write.
- Execution wrapper: `blender --background --factory-startup --python -m parts_harness.blender_exec`.
- Build protocol: `program.py` defines `build() -> dict[str, bpy.types.Object]`.
- Tools: `write_program`, `read_program`, `run_program`, `check`, `render`, `finish`.
- Checks: syntax/compile, exec, expected part names present, per-part manifold/watertight/volume,
  finite transforms, scene bbox vs target size (if given).
- Trace v1 + program snapshot index.
- Budgets (steps, minutes, per-run timeout, program size) and `finish` gate.
- Dry-run (scripted agent) + fixture.

### Out of scope (deferred — see `concepts-introduction.md`)

- Assembly graph data model, typed mates + placement solver, part library, dimension assertions,
  connectivity, interpenetration, rebuild-hash stability, issue ledger, critic subagent, measure/
  section tools, rollback → **Medium**
- CAD kernel backend, CAD-IR, library learning, parallel part authoring, hybrid routing with
  `sculpting-harness`, benchmark adapters, 2×2 matrix, hardening → **Complete**

---

## 2. Success criteria (definition of done for MVP)

1. `parts-harness run --task tasks/diving_suit_mvp --out runs/<id>` runs without manual steps, exit 0.
2. Final `program.py` executes; every name in `expected_parts` is present in the dict returned by `build()`.
3. Every part passes `manifold`, `watertight`, `volume > 0`; scene bbox within tolerance of
   `target_size_m` when provided.
4. `trace.jsonl` contains every event with timing; buckets `llm / tool / render / verify` computable.
5. Snapshot index exists with one entry per `write_program` call (hash + length + run outcome).
6. Dry-run re-run gives identical metrics; budget-exhausted runs still write `report.md`.

---

## 3. Architecture

```
 spec.md  ─────►  ┌──────────────────────────┐
 task.json        │        orchestrator      │
 refs/            │  manifest · budgets ·    │
                  │  trace · snapshots ·     │
                  │  report                  │
                  └───────┬─────────┬────────┘
                          │         │
                  tool defs│        │ tool calls (JSON schema)
                          ▼         ▼
                  ┌──────────────┐   ┌───────────────────────────┐
                  │  LLM agent   │──►│        tool layer         │
                  │ (chat+tools) │◄──│ validate · dispatch · log │
                  └──────────────┘   └────────────┬──────────────┘
                                                  │ spawn (fresh process per run_program)
                                                  ▼
                                   ┌────────────────────────────────┐
                                   │ blender_exec (background)       │
                                   │  import program.py → build()    │
                                   │  per-part stats → result.json   │
                                   │  scene.blend · scene.glb        │
                                   └────────────┬───────────────────┘
                                                ▼
                          runs/<id>/programs/0001.py …
                          runs/<id>/renders/*.png
                          runs/<id>/trace.jsonl · report.md
                          runs/<id>/final_program.py · scene.blend · scene.glb
```

Design choice: unlike the sculpting worker (persistent process), each `run_program` is a **fresh
Blender process** — the program itself is the persistent state, so a fresh process is the
strongest reproducibility guarantee and a crash cannot poison later runs.

---

## 4. Components and suggested files

```
parts_harness/
  cli.py             # `run`, `--dry-run`, `--model`, `--max-steps`
  manifest.py        # task.json load/validate
  trace.py           # Trace v1 + snapshots index
  runner.py          # spawn blender_exec, capture result.json / stderr / timing
  blender_exec.py    # runs inside Blender: exec program, collect stats, export
  checks.py          # check functions (pure where possible, unit-testable)
  render.py          # camera rig v1 (same convention as sculpting-harness)
  tools.py           # tool JSON schemas, validation, dispatcher
  agent.py           # LLM loop
  report.py          # report.md generator
  tasks/diving_suit_mvp/{task.json, spec.md, refs/…}
  tests/test_checks.py, tests/test_runner.py, tests/test_dry_run.py
```

Blender binary configured via `BLENDER_BIN` (default `blender`). Harness Python never imports `bpy`.

---

## 5. Task manifest v1

`task.json`:

```json
{
  "id": "diving_suit_mvp",
  "spec": "spec.md",
  "expected_parts": [
    "helmet", "collar", "torso", "arm_L", "arm_R", "leg_L", "leg_R",
    "porthole_L", "porthole_R", "porthole_top",
    "hose_A", "hose_B", "hose_clamp_A", "hose_clamp_B",
    "belt", "valve"
  ],
  "reference_images": ["refs/front.png", "refs/right.png", "refs/back.png", "refs/three_quarter.png"],
  "views": ["front", "right", "back", "three_quarter"],
  "units": "meters",
  "target_size_m": [0.65, 0.65, 1.85],
  "budgets": {"max_steps": 80, "max_minutes": 25, "max_runtime_s": 120, "max_program_chars": 60000}
}
```

Notes:
- `expected_parts` is the **contract**; names are exact (case-sensitive), order irrelevant.
- `reference_images` optional in MVP (render-only comparison; no IoU gate in MVP — silhouette
  metrics arrive in Medium).
- No `dimensions.json` in MVP (dimension assertions are Medium, P14).

---

## 6. The program contract (MVP)

`program.py` must:

```python
import bpy, bmesh, math

def build() -> dict:
    """Create and return {part_name: bpy.types.Object} for every expected part."""
    parts = {}
    # ... create objects (primitives, modifiers, bmesh) ...
    return parts
```

Rules enforced by the harness:
- `program.py` must not read files, write files, or make network calls (MVP: static check for
  `open(`, `os.`, `socket`, `subprocess`, `urllib`/`requests`; worker runs with `--factory-startup`).
- Each returned value must be a `bpy.types.Object` (mesh).
- Returned names are compared with `expected_parts`: `missing` and `extra` lists are reported.
- All objects must have finite transforms; objects are assumed placed in world coordinates.
- `build()` must not raise.

`blender_exec` flow: reset scene → import `program.py` (via `importlib.util.spec_from_file_location`)
→ `parts = build()` → per part stats → `result.json` → save `scene.blend` → export `scene.glb`
→ exit 0. Any exception → `result.json` with `ok:false`, `error.type="program_error"`, traceback
string, exit code 1 (the tool result is still `ok:true` at the RPC level — the agent sees the
program error message).

---

## 7. Tool API (MVP)

| Tool | Args | Does | Returns |
|---|---|---|---|
| `write_program` | `code: string` | validates length/syntax (ast.parse), writes `programs/NNNN.py`, updates `programs/index.json` | `{snapshot_id, syntax_ok, syntax_error?}` |
| `read_program` | — | returns current program text | `{code}` |
| `run_program` | — | spawn blender_exec on latest snapshot | `{ok, error?, duration_ms, parts: {name: stats}, missing, extra}` |
| `check` | — | run checks on last run result | `{passed: [...], failed: [{code, part?, message}], stats}` |
| `render` | `pass: clay\|silhouette`, `views?` | render rig v1 from the last successful scene | images + `{renders: [...]}` |
| `finish` | `summary: string` | final check on the last run; if pass → export `final_program.py`, `scene.blend`, `scene.glb`, render copy; else returns failures | `{ok, report_path, failures}` |

Per-part `stats`: `{verts, faces, volume, bbox, manifold, watertight, finite_transform}`.
`render` requires a previous successful `run_program` (else error `no_scene`).

**Argument validation:** `code` length ≤ `max_program_chars`; `pass` ∈ {clay, silhouette}; views ⊆ rig views.

---

## 8. State model (MVP)

- **Program**: `programs/NNNN.py` (monotonic id), `programs/index.json`:
  ```json
  [{"id": "0001", "sha1": "…", "chars": 4200, "syntax_ok": true, "run": {"ok": false, "error_type": "program_error"}}]
  ```
- **Last execution result**: `result.json` (overwritten by each `run_program`; also copied to
  `programs/0001.result.json` for history).
- **Trace**: `trace.jsonl` (Trace v1: `run_start`, `llm_call`, `tool_call`, `check`, `render`, `finish`, `run_end`).
- No rollback/checkpoint in MVP (re-write an earlier snapshot via `write_program` if needed).

---

## 9. Loop

```
run_start
  load manifest, create run dir
  initial prompt: spec + expected_parts + program contract + tools + budgets
  while not finished and budget not exhausted:
      assistant turn (text + tool_calls)
      for each tool_call: execute → trace
      (render images attached to next turn if render called)
      finish → check → export → break
  budget exhausted → final check → report (status = budget_exhausted | ok | unfinished)
run_end
```

System prompt (MVP content):
- "You write one Blender Python program. `build()` returns a dict of named parts exactly matching
  the expected list."
- "Use parametric dimensions (`r = 0.36`, etc.), keep constants at the top."
- "After every `run_program`, call `check` and fix the highest-severity failure."
- "Look at renders before declaring done."
- "Call `finish` only after `check` passes."
- Tool list + budget numbers.

---

## 10. Checks and metrics (MVP)

### 10.1 Hard checks (gate `finish`)

| Code | Rule |
|---|---|
| `syntax_ok` | `ast.parse(code)` succeeds (checked at `write_program`) |
| `exec_ok` | `build()` returned without exception |
| `build_dict_ok` | return value is a dict of `bpy.types.Object` |
| `parts_present` | `missing == []` (all `expected_parts` returned) |
| `part_manifold` | per part: non-manifold edges == 0 |
| `part_watertight` | per part: boundary edges == 0 |
| `part_volume` | per part: signed volume > 0 |
| `transform_finite` | per part: matrix_world finite, scale > 0 |
| `scene_size` | if `target_size_m`: bbox max dims within ±15% per axis |

### 10.2 Non-gating reports

- `extra_part_names` (returned but not expected) → warning.
- `per_part_stats` table (verts/faces/volume/bbox).
- `scene_bbox`.
- Optionally: **silhouette coverage** (render mask area) — reported in MVP, not gated.
  (Silhouette IoU vs references is Medium; it needs the metric module shared with sculpting.)

### 10.3 Render

Rig v1 identical to sculpting: 4 ortho views, `clay` + `silhouette`, 512². Renders are for the
agent, not for gating in MVP.

---

## 11. Budgets and guardrails (MVP)

| Guardrail | Rule |
|---|---|
| Steps | `max_steps` LLM turns |
| Wall clock | `max_minutes` from `run_start` |
| Program runtime | `max_runtime_s` (default 120 s) per `run_program`; kill on timeout |
| Program size | `max_program_chars` |
| Program lint | reject `open(`, `os`, `sys`, `socket`, `subprocess`, `requests`, `urllib`, `__import__`, `eval`, `exec` at `write_program` (static) |
| Path sandbox | writes only inside `runs/<id>/`; `--factory-startup`; no network |
| Validation | tool args validated; invalid call → `ok:false` result (agent may retry) |
| Exit codes | harness exit 0 on `status=ok` or `budget_exhausted` (with report); nonzero on internal crash |

---

## 12. Telemetry

Trace v1 (root README). MVP emits: `run_start`, `llm_call` (tokens, model), `tool_call`
(`write_program`, `run_program`, `check`, `render`, `finish` with duration, ok, error_type),
`check` (passed/failed codes), `render` (paths), `finish`, `run_end` (status, totals).

Per `run_program`: `duration_ms` includes Blender startup; log `blender_startup_ms` separately
if easy (worker prints a timestamp at import). Report buckets: `llm`, `tool`, `render`, `verify`, `other`.

---

## 13. Outputs

```
runs/<run_id>/
  trace.jsonl
  programs/0001.py … index.json, 0001.result.json …
  result.json
  renders/…
  final_program.py
  scene.blend
  scene.glb
  report.md
```

---

## 14. Concepts introduced at this level

See `concepts-introduction.md`. Introduced in MVP: **P1–P10**.

| ID | Concept |
|---|---|
| P1 | Sandboxed headless Blender program executor (fresh process per run) |
| P2 | Task manifest with expected part list (`expected_parts`) |
| P3 | Program-as-artifact + snapshot history (`programs/NNNN.py`, index with sha1) |
| P4 | Build protocol: `build() -> dict[str, bpy.types.Object]` |
| P5 | Compile/exec check with structured error capture (`result.json`) |
| P6 | Basic geometry checks per part (manifold, watertight, volume, finite transform) |
| P7 | Part presence check (`missing`/`extra` vs expected list) |
| P8 | Render rig v1 (clay + silhouette) |
| P9 | JSONL trace v1 + timeline buckets |
| P10 | Budgets + `finish` gate + report |

---

## 15. Risks / open questions

- **Blender startup per `run_program`** (~1–3 s) — acceptable in MVP; the Medium design keeps it
  (fresh process is a feature). If it becomes slow, add a "warm compile" mode later.
- **Program length**: agents often write long `bpy` code; MVP accepts up to 60k chars; a compact
  typed DSL is Medium (P24) / Complete.
- **`build()` return contract** is easy for the agent to break (returning list, names with
  suffixes). MVP reports `build_dict_ok` / `parts_present` clearly; do not auto-fix names.
- **Static lint false positives** (`os` in a comment). Lint is a warning-blocker for `write_program`
  only when the pattern is a call (`os.` / `open(`) outside comments — implement conservative
  token scan, document.
- **No dimension assertions in MVP** → the agent may build a valid but wrong-scale suit; the
  `scene_size` gate catches gross scale errors only.

---

## 16. Upgrade triggers (when MVP is done → Medium)

- ≥ 3 inspected runs show the loop works and program/check output is understandable.
- Observed any of: parts collide/float (→ mates + interpenetration, P12/P16);
  edits to one part break others (→ rebuild hashes, P17); duplicate primitive code
  (→ part library, P13); agent guesses wrong sizes (→ dimension assertions, P14);
  no structured failure queue (→ audit + issue ledger, P18/P19).
