# Parts Harness — Design 02: Medium

- **Harness:** `parts-harness` (Method 2 — primitives & hard-surface, "shape as program")
- **Level:** Medium (v0.5) — builds on `01-mvp.md`
- **Status:** design, not yet implemented
- **Date:** 2026-12-21

---

## 1. What changes vs MVP

MVP proves "write program → run → check → fix". Medium makes the model of an **assembly** explicit
and turns the loop into a **verifiable-reward** system:

1. **Assembly graph** with named parts and **typed mates** whose placement is computed, not guessed.
2. **Part library** + a small typed modeling API (units, validation, auto-naming).
3. **Dimension assertions** from the spec; **connectivity** and **interpenetration** checks.
4. **Rebuild stability**: edits to one part must leave untouched parts bit-identical (edit scope).
5. Structured `audit()` → **issue queue** → **issue ledger**; **critic subagent**.
6. Measurement tools (`measure`, `distance`, `section`), checkpoints/rollback/resume.
7. **Phase budgets** (shell → fittings → hoses → detail) and a 3-task eval.

## 2. Goals and non-goals

### Goals
- Every finish is gated by a deterministic audit; every failure is an issue with an id.
- The agent can edit one part without silently breaking the others.
- Suit-level dimensions are asserted, not eyeballed.
- Time is measurable per phase, per tool, per run.

### Non-goals
- CAD kernel backend / STEP export, CAD-IR, library learning, parallel authoring, hybrid routing,
  benchmark adapters, 2×2 matrix, solvers (all Complete).

---

## 3. Exit criteria

1. `audit()` passes at finish: MVP hard checks + `mates_residual_ok` + `dimension_assertions_ok` +
   `connectivity_ok` + `interpenetration_ok` + `rebuild_stability` (when an edit scope is set).
2. `ASSEMBLY` is exported by the program and mate residuals are within tolerance.
3. Every open issue in `issues.jsonl` is `resolved` or `wontfix` (with reason) at finish.
4. With `set_edit_scope([...])`, every part outside the scope has an identical per-part hash
   after the next run.
5. `report.md` v2 shows per-phase tables, dimensions, mates, intersections, issue summary,
   timeline buckets, and Blender startup vs exec split.
6. `eval/run_eval.py` over 3 tasks × 2 seeds produces a result table.

---

## 4. Architecture additions

```
                  ┌────────────────────────────────────────┐
                  │             orchestrator v0.5           │
                  │ PhaseScheduler · AuditEngine · IssueQueue│
                  │ Checkpoints · EditScope · Eval           │
                  └───────┬───────────────┬─────────────────┘
                          │               │
                ┌─────────▼──────┐  ┌─────▼──────────────┐
                │  Modeler LLM   │  │ Critic LLM          │
                │  (tools)       │  │ (structured JSON)   │
                └───────┬────────┘  └─────┬──────────────┘
                        ▼                 ▼
        ┌──────────────────────────────────────────────────┐
        │ tool layer: write_program · run_program · audit   │
        │ measure · distance · section · render · set_scope │
        │ rollback · set_phase · resolve_issue · finish     │
        └───────────────────────┬──────────────────────────┘
                                ▼
        ┌──────────────────────────────────────────────────┐
        │ blender_exec (fresh process per run_program)      │
        │  program.py → build() → ASSEMBLY → result.json    │
        │  per-part stats + hashes · scene.blend · glb      │
        └──────────────────────────────────────────────────┘
```

New modules: `assembly.py` (schema/validation, mate residuals), `audit.py`, `issues.py`,
`critic.py`, `checkpoint.py`, `library/parts_lib/{parts.py,mates.py,api.py}`,
`eval/run_eval.py`.

---

## 5. State model (v2)

```jsonc
// run_state.json (atomic rewrite after each step)
{
  "run_id": "…",
  "phase": "shell|fittings|hoses|detail",
  "current_snapshot": "0007",
  "snapshots": { "0007": {"sha1":"…","run_ok":true,"part_hashes":{"helmet":"…","collar":"…"}} },
  "edit_scope": ["helmet"],                // or null
  "issues": [ {"id":"is_004","source":"audit","code":"dimension","part":"helmet",
               "message":"helmet.diameter 0.79 vs 0.72±0.015","severity":4,
               "status":"open","created_step":22,"resolved_step":null} ],
  "stats": {"steps":31,"llm_calls":22,"audits":6,"renders":4,
            "time_ms":{"llm":0,"tool":0,"render":0,"verify":0}},
  "phase_stats": {"shell":{"steps":18,"minutes":6.5,"passed":true}},
  "last_audit": { "ok": false, "failed": [ … ], "passed": [ … ] }
}
```

`issues.jsonl` is the durable ledger (append-only; state updates via new lines or rewrite with
event logging). Per-part hashes are stored in `programs/<id>.result.json`.

---

## 6. Assembly graph and typed mates (P11, P12)

The program exports a module-level dict `ASSEMBLY` (or `assembly()` function) in addition to
`build()`:

```python
ASSEMBLY = {
  "root": "torso",
  "parts": {
    "helmet":    {"material": "brass", "params": {"r": 0.36, "wall": 0.02}},
    "porthole_L":{"material": "glass", "params": {"r": 0.07}},
    "collar":    {"material": "brass", "params": {"r_in": 0.18, "r_out": 0.24, "h": 0.06}},
    "torso":     {"material": "canvas","params": {"r": 0.24, "h": 0.80}}
  },
  "mates": [
    {"id": "m_helmet_collar", "a": "helmet",     "b": "collar", "kind": "coaxial", "axis": "z", "offset": 0.0},
    {"id": "m_collar_torso",  "a": "collar",     "b": "torso",  "kind": "planar",  "normal": "z", "offset": 0.0},
    {"id": "m_porthole_L",    "a": "porthole_L", "b": "helmet", "kind": "coaxial", "axis": "x", "angle_deg": 0.0, "offset": 0.30},
    {"id": "m_hose_A",        "a": "hose_A",     "b": "torso",  "kind": "distance", "axis": "x", "offset": 0.20}
  ]
}
```

Mate kinds (Medium):

| kind | Meaning | Residual computed from world transforms |
|---|---|---|
| `coaxial` | child axis coincides with parent axis (same line) | angle between axes ≤ 0.1°; perpendicular distance between axes ≤ 1e-3·D; axial `offset` error ≤ 2e-3 m |
| `planar` | faces/planes coincide at `offset` | normals parallel ≤ 0.1°; plane distance = offset ± 2e-3 m |
| `distance` | anchor-to-anchor distance along `axis` = offset | |measured − offset| ≤ 2e-3 m |
| `angle` | angle between child and parent axes = `angle_deg` | |measured − angle| ≤ 0.1° |
| `parent` | rigid transform relative to parent | transform error ≤ 1e-4 (translation), ≤ 0.05° (rotation) |

Placement is **solved**, not guessed: the library exposes mate helpers (below) that compute
`obj.matrix_world` from the mate and the parent's world matrix; the program calls them. The harness
only verifies the residuals from the exported `ASSEMBLY` + actual objects
(`check_mates(assembly, scene) -> [{id, ok, residual, tolerance}]`).

```python
# parts_lib/mates.py (shipped with the harness)
def mate_coaxial(child, parent, axis="z", offset=0.0, angle_deg=0.0): ...
def mate_planar(child, parent, normal="z", offset=0.0): ...
def mate_distance(child, parent, axis="x", offset=0.0): ...
def mate_angle(child, parent, axis="z", angle_deg=0.0): ...
```

`assembly.py` also validates the graph: `root` exists; every `mate.a` and `mate.b` is a part;
ids are unique; no two mates place the same child in conflicting ways (`conflicting_mate`).

---

## 7. Part library + typed modeling API (P13, P24)

`parts_lib/parts.py` — parametric part constructors returning a `bpy.types.Object` (local frame,
origin at the part's anchor):

| function | params |
|---|---|
| `sphere_shell` | `r, wall, segments=48, rings=32` |
| `cylinder` | `r, h, segments=48` |
| `ring` (hollow cylinder) | `r_in, r_out, h, segments=48` |
| `flange` | `r_in, r_out, h, bolt_count=0` |
| `bolt` | `r, h` |
| `porthole` | `r, ring_w, depth, bolts=12` (glass disc + ring + bolts as one joined mesh) |
| `tube` | `radius, path:[[x,y,z],…], res=16` (polyline sweep) |
| `torus` | `R, r, seg=48` |
| `box` | `size:[x,y,z]` |
| `cone` | `r1, r2, h` |

`parts_lib/api.py` — small typed modeling API on top (the "DSL" layer for Medium):

```python
from parts_lib import api
part = api.PartBuilder("helmet", material="brass")
part.add(P.parts.sphere_shell(r=0.36, wall=0.02))
part.mate(kind="coaxial", to="collar", axis="z")
parts["helmet"] = part.object()
```

- `PartBuilder` auto-registers parts and mates into the `ASSEMBLY` structure, validates names
  against the task's `expected_parts` (warn on extra), and converts units (default meters).
- Using the library is recommended in the prompt but not enforced; audit checks geometry only.

---

## 8. Dimension assertions (P14)

`task/dimensions.json`:

```json
{
  "helmet.diameter": {"value": 0.72, "tol": 0.015},
  "torso.height":    {"value": 0.90, "tol": 0.02},
  "leg_L.height":    {"value": 0.70, "tol": 0.03},
  "hose_A.length":   {"value": 0.80, "tol": 0.03},
  "assembly.total_height": {"value": 1.85, "tol": 0.05}
}
```

Metric selectors:

| selector | meaning |
|---|---|
| `<part>.bbox_x/y/z` | world-space bbox dimension |
| `<part>.max_dim` | largest bbox dimension |
| `<part>.height` | bbox z |
| `<part>.diameter` | max bbox x/y (for shells/cylinders) |
| `<part>.volume` | signed volume |
| `assembly.bbox_x/y/z`, `assembly.total_height` | scene bbox |

`audit` reports `{selector, expected, actual, delta, tol, ok}`. Failure → issue `code="dimension"`,
`severity=4`.

---

## 9. Audit (P15–P18)

`audit()` runs on the last successful `run_program` result:

### Hard checks (gate `finish`)

| code | rule |
|---|---|
| (all MVP checks) | syntax/exec/build_dict/parts_present/per-part manifold, watertight, volume, finite transform, scene_size |
| `mates_residual_ok` | every mate residual within tolerance (tolerance table above) |
| `dimension_assertions_ok` | every assertion in `dimensions.json` passes |
| `connectivity_ok` | mate graph: single connected component from `root`; plus geometric contact: for each mate a,b their bboxes are within `contact_tol` (default 2 cm) |
| `interpenetration_ok` | for every part pair without a `contact_allowed` mate: no mesh overlap (BVHTree overlap count == 0) |
| `rebuild_stability` | if `edit_scope` non-null: parts outside scope have unchanged per-part hash vs previous snapshot |
| `assembly_schema_ok` | `ASSEMBLY` validates (root, parts, mates, unique ids, no conflicting mates) |

### Report-only

- `extra_parts` warning, per-part tri counts, `scene_bbox`, silhouette mask area.

### Output

```json
{
  "ok": false,
  "passed": ["parts_present", "part_manifold", "…"],
  "failed": [
    {"code": "dimension", "part": "helmet", "severity": 4,
     "message": "helmet.diameter 0.79 vs 0.72±0.015"},
    {"code": "mates", "part": "porthole_L", "severity": 3, "message": "coaxial residual 12° > 0.1°"}
  ],
  "stats": {"parts": 16, "verts": 32000, "faces": 64000, "bbox": [0.66, 0.64, 1.84]},
  "issue_ids": ["is_003", "is_004"]
}
```

### Issue queue (P18)

- `next_issue()` → highest-severity open issue (ties: deterministic order).
- Each failed audit code maps to one issue `(code, part)`; re-audits update existing issues and
  auto-resolve those no longer failing.
- Issue fields: `{id, source:"audit"|"critic", code, part, message, severity 1–5, status, created_step, resolved_step, reason?}`.

### Issue ledger (P19)

- `issues.jsonl` — append-only event log (`created|updated|resolved|wontfix` lines); `run_state.issues`
  is the materialized view.
- `resolve_issue(id, "wontfix", reason)` requires a reason; `wontfix` issues are listed in the report
  and block `finish` unless `allow_wontfix: true` in config (default false for severity ≥ 4).

---

## 10. Critic subagent (P20)

- Separate LLM call, structured output, no tools.
- Inputs: spec, current renders (clay + silhouette, all views), audit summary (failed codes + dims
  table), part list, top open issues.
- Output validated JSON:

```json
{"overall": 6,
 "items": [{"part": "helmet", "issue": "porthole ring sits too high on the shell",
            "severity": 3, "evidence": "front render vs spec §2",
            "suggested_change": "lower porthole center z by 0.05"}]}
```

- Items are appended as `source:"critic"` issues, keyed by `(part, issue-slug)` to merge duplicates.
- Call policy: at each phase transition, before a `finish` attempt, and every 3rd audit.

---

## 11. Measurement tools (P21)

| Tool | Args | Returns |
|---|---|---|
| `measure` | `part`, `metric` (see §8 selectors) | `{value, unit}` |
| `distance` | `a`, `b` | `{gap, point_a, point_b}` — min surface distance via BVH nearest |
| `section` | `plane:{axis, offset}`, optional `part` | PNG/SVG polyline + `{area, perimeter}` |
| `report_dims` | — | table of all `dimensions.json` assertions with actuals |

All three are read-only (no state change) and logged.

---

## 12. Checkpoints, rollback, resume, edit scope (P22, P17)

- Every `write_program` creates snapshot `programs/NNNN.py` (+ `NNNN.result.json` after run).
- `rollback(snapshot_id)` → sets `current_snapshot` to that snapshot (program text becomes it);
  requires a `run_program` before `finish`.
- `--resume runs/<id>` → reload `run_state.json` (current snapshot, phase, issues, stats, step) and continue.
- `set_edit_scope(parts: [...] | null)` → sets `run_state.edit_scope`; applies to the **next**
  `run_program`: every part outside scope must have identical `state_hash` to the previous snapshot
  (else check `rebuild_stability` fails and returns per-part diff).
- Per-part hash = sha1 over sorted rounded vertex coords + face indices of the part's evaluated mesh.

---

## 13. Phase budgets (P23)

`task.json` gains:

```json
"phases": [
  {"name": "shell",    "parts": ["helmet","collar","torso","arm_L","arm_R","leg_L","leg_R"], "minutes": 10, "steps": 30},
  {"name": "fittings", "parts": ["porthole_L","porthole_R","porthole_top","belt","valve"],  "minutes": 7,  "steps": 25},
  {"name": "hoses",    "parts": ["hose_A","hose_B","hose_clamp_A","hose_clamp_B"],          "minutes": 5,  "steps": 20},
  {"name": "detail",   "parts": [],                                                           "minutes": 3,  "steps": 10}
]
```

- The prompt shows the current phase and its target parts; the audit still checks all parts that exist.
- Phase exit: all phase parts pass per-part checks + assertions concerning them, or budget hit
  (then advance if any progress else end).
- `set_phase` is a harness op (logged), used when criteria are met.
- Global budgets remain the hard ceiling.

---

## 14. Telemetry v2 and Report v2

New trace events: `audit` (passed/failed codes, duration), `issue_created/resolved`,
`critic_call` (tokens, items), `phase_change`, `checkpoint`, `rollback`, `edit_scope`,
`measure`, `distance`, `section`, `cache_hit` (render cache, same scheme as sculpting).

`report.md` v2:

- run status, model, totals, timeline buckets;
- per-phase table (steps, minutes, audits, pass);
- dimension assertion table (selector, expected, actual, delta, ok);
- mates table (id, kind, a, b, residual, tolerance, ok);
- interpenetration pairs; connectivity result;
- rebuild stability (scope, untouched parts preserved/total);
- issue ledger summary (open/resolved/wontfix counts + details);
- Blender time split (startup vs exec) per run;
- per-part table (verts, faces, volume, bbox, hashes).

---

## 15. Evaluation harness (small)

`eval/run_eval.py --tasks tasks/eval/* --seeds 2 --agents a,b`:

- 3 tasks: `diving_suit`, `brass_valve` (pure hard-surface), `hose_assembly` (tubes + clamps).
- Per run: audit pass, # iterations to first pass, dims pass %, mates residual max, intersections,
  tokens, minutes by bucket, Blender startup vs exec.
- Result table JSON + markdown. Baseline for Complete ablations.

---

## 16. Concepts introduced at this level

**P11–P24** (see `concepts-introduction.md`):

| ID | Concept |
|---|---|
| P11 | Assembly graph data model (parts, materials, mates, root) exported by the program |
| P12 | Typed mates (coaxial/planar/distance/angle/parent) + placement helpers + residual check |
| P13 | Part library (sphere_shell, cylinder, ring, flange, bolt, porthole, tube, torus, box, cone) |
| P14 | Dimension assertions (`dimensions.json`, selectors, tolerances) |
| P15 | Connectivity check (mate graph single component + geometric contact) |
| P16 | Interpenetration check (BVH overlap pairs, contact-allowed exemptions) |
| P17 | Rebuild stability / source preservation (per-part hashes, edit scope gate) |
| P18 | Structured `audit()` report + issue queue |
| P19 | Issue ledger (`issues.jsonl`, resolve / wontfix with reason) |
| P20 | Critic subagent (render vs spec → issues with evidence) |
| P21 | Measurement tools (`measure`, `distance`, `section`, `report_dims`) |
| P22 | Checkpoints / rollback / resume |
| P23 | Phase budgets (shell → fittings → hoses → detail) |
| P24 | Typed modeling API (`PartBuilder`, auto-registration, validation, unit-aware) |

---

## 17. Risks

- **Mates can be over-constrained or conflicting**: `assembly.py` detects conflicts; the agent is
  told to give each part exactly one positioning mate (others can be `angle`/`distance` constraints).
- **Interpenetration false positives** at intentional contact (e.g., hose into fitting): allow via
  `"contact_allowed": true` on the mate; default pairs flagged.
- **BVH overlap** needs a triangulated evaluated mesh; run after modifiers applied/evaluated.
- **Dimension selector ambiguity** (`diameter` vs `bbox_x`): fixed selector table in §8; assertion
  failures always print selector + actual.
- **Critic noise**: evidence must cite a check code or spec section; unparsable output retried once.
- **Edit-scope gate friction**: scope is optional; when set, failures are informative (lists which
  part changed unexpectedly), not fatal to the run.
