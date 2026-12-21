# Sculpting Harness — Design 02: Medium

- **Harness:** `sculpting-harness` (Method 1 — digital sculpting, "clay")
- **Level:** Medium (v0.5) — builds on `01-mvp.md`
- **Status:** design, not yet implemented
- **Date:** 2026-12-21

---

## 1. What changes vs MVP

MVP is an open-loop tool-call chat. Medium turns it into a **stateful, gated, critic-driven loop**:

1. explicit state model with phases and checkpoints;
2. enforced resolution ladder (coarse → fine);
3. **compare-before-edit** and **commit-or-revert** gates;
4. a separate **critic subagent** producing structured, prioritized issues from *measured* diffs;
5. rollback / resume, render cache, macro library, symmetry;
6. a small evaluation suite (3 tasks × 2 seeds) with the timeline buckets.

## 2. Goals and non-goals

### Goals

- The agent cannot silently "spam edits": every edit is compared, localized, scored, and
  committed or reverted.
- Time and quality are measurable per phase and per step (metric curves).
- Runs are resumable and reproducible.
- A 3-task eval gives a first comparable number for the "where did the minutes go" question.

### Non-goals

- No learned abstractions, no solvers, no multi-agent beyond critic, no SDF backend,
  no hybrid, no benchmark adapters (all Complete).

---

## 3. Exit criteria

1. Every accepted edit passes: `compare` was called after it, `locality_fraction >= 0.90`,
   and commit score did not regress (or the edit was force-reverted with a recorded reason).
2. A run can be rolled back to any checkpoint and resumed from the trace without recomputing
   the prior steps.
3. `report.md` v2 shows per-phase metrics, metric-per-step curve, issue list, and timeline buckets.
4. The 3-task eval script produces a JSON table: success rate, mean silhouette IoU, mean steps,
   mean minutes by bucket, mean vertices.
5. Render cache hit rate and tool latencies are in the trace.

---

## 4. Architecture additions

```
                     ┌───────────────────────────────┐
                     │        orchestrator v0.5      │
                     │  PhaseScheduler · GateEngine  │
                     │  Checkpoints · Cache · Eval   │
                     └──────┬──────────┬─────────────┘
                            │          │
                 ┌──────────▼───┐  ┌───▼──────────────┐
                 │ Sculptor LLM │  │ Critic LLM        │
                 │ (tools)      │  │ (structured JSON) │
                 └──────┬───────┘  └───┬──────────────┘
                        │ tools        │ critique
                        ▼              ▼
                ┌────────────────────────────────────┐
                │ tool layer + GateEngine             │
                │  before: compare-gate check         │
                │  after: locality + score + commit   │
                └─────────────┬──────────────────────┘
                              ▼
                ┌────────────────────────────────────┐
                │ Blender worker (unchanged API+)     │
                │  mesh state · state_hash · snapshots│
                └────────────────────────────────────┘
```

New modules: `state.py` (RunState, phases, checkpoints), `gates.py`, `critic.py`, `cache.py`,
`macros.py`, `eval/run_eval.py`.

---

## 5. State model (v2)

```jsonc
// run_state.json  (rewritten atomically after each committed step)
{
  "run_id": "…",
  "phase": "blockout|shape|detail",
  "res_n": 64,                       // resolution ladder index, see §6
  "ops": [ { "id": 17, "op": "inflate", "args": {…}, "mask": {…},
             "phase": "shape", "res_n": 128,
             "state_hash_before": "…", "state_hash_after": "…",
             "metrics_after": { "silhouette_iou": {"front":0.63,…}, "mean_iou": 0.64 },
             "locality_fraction": 0.97, "score_before": 0.61, "score_after": 0.64,
             "committed": true, "revert_reason": null } ],
  "checkpoints": { "cp_0007": { "ops_upto": 17, "state_hash": "…", "path": "checkpoints/cp_0007.blend", "metrics": {…} } },
  "issues": [ { "id": "is_03", "region": "helmet", "severity": 4, "text": "…", "suggested_op": {…}, "status": "open|resolved|wontfix" } ],
  "stats": { "steps": 31, "llm_calls": 22, "renders": 9, "time_ms": { "llm": 0, "tool": 0, "render": 0, "verify": 0 } }
}
```

Invariants: `ops` append-only; every committed op has `state_hash_after == checkpoints[cp].state_hash`
of its checkpoint; `issues` never deleted.

---

## 6. Resolution ladder (enforced phases)

Resolution is expressed relative to the object's bounding-box diagonal `D` so it is scale-free:

| Phase | `res_n` | voxel size | allowed ops | exit criteria |
|---|---|---|---|---|
| `blockout` | 64 | `D/64` | `add_blob`, `grab`, `mirror`, `remesh`, `render`, `check` | bbox within ±15% of target; ≤ 15 steps; ≤ 5 min |
| `shape` | 128 | `D/128` | + `inflate`, `deflate`, `carve`, `smooth` | mean IoU not improving for 3 compares **or** budget spent |
| `detail` | 256 | `D/256` | + `smooth`, fine `inflate`, `remesh` | critic `overall >= 7` and no `severity>=4` open issue, or budget |

- `set_phase` is a harness-level op (logged); `res_n` only increases (a `remesh` down is allowed
  only back to the phase's own `res_n`).
- **Per-phase budget:** `{steps, minutes, renders}`; budget exhaustion inside a phase advances
  to the next phase if exit criteria are met, else ends the run (see §11).

---

## 7. Gate engine

### 7.1 Compare-before-edit gate

State flag `needs_compare` set to `true` after any committed/reverted edit and after `set_phase`.
Any mutating op returns `{"ok": false, "error": "must_compare_first", "hint": "call compare"}` while
the flag is set. `compare` clears it and returns:

```json
{
  "views": {
    "front": {"silhouette_iou": 0.71, "area_delta": -0.04, "centroid_delta_px": [3, -1],
              "diff_heatmap": "renders/compare_0021_front.png"}
  },
  "mean_iou": 0.70,
  "changed_since": "op#0032"
}
```

Diff heatmap: XOR of render mask and reference mask, saved as PNG and returned at low resolution.
**Measured deltas** (area, centroid, bbox) matter: models judge "amount" from images poorly
(GoldiBench) — the numbers are supplied, not inferred.

### 7.2 Commit gate (score-based accept/revert)

Commit score (default; all terms in [0,1]):

```
score = 0.70 * mean_silhouette_iou
      + 0.15 * (1 - normalized_bbox_error)      # vs target_size_m if present
      - 0.10 * p_locality                        # fraction of change outside mask (penalty)
      - 0.05 * normalized_tri_count              # favors lean meshes
```

Flow for every mutating op (including `remesh`):

1. snapshot current mesh state (`state_hash`), apply op to **scratch** copy;
2. compute `locality_fraction` (area of changed faces inside mask / area of all changed faces);
3. compute cheap metrics: `state_hash`, verts/faces, bbox; silhouette IoU via cached render;
4. `score_after` vs `score_before`:
   - accept if `score_after >= score_before - 0.001` **and** `locality_fraction >= 0.90`
     (for masked ops);
   - else revert and return `{"reverted": true, "reason": "…", "score_before":…, "score_after":…}`;
5. on accept: append to `ops`, write checkpoint `cp_<n>`, set `needs_compare = true`.
6. `force: true` is **not** a tool argument; override exists only in the config for ablations.

### 7.3 Edit-locality metric

With mask `M` and changed-face set `C` (face centroid or vertex distance > ε, ε = 0.5·voxel):
`locality_fraction = |C ∩ M| / |C|` (area-weighted). Change caused entirely inside the mask = 1.0.

---

## 8. Critic subagent

A **separate** LLM call (not the sculptor) — structured output, no tools.

Inputs: `spec.md` excerpt, current `clay` + `silhouette` renders (all views), per-view measured
deltas from the last `compare`, open issues, phase.

Output (validated JSON):

```json
{
  "overall": 6,
  "items": [
    {"region": "torso", "issue": "waist is wider than the reference by ~15%",
     "severity": 4, "evidence": "front area_delta +0.11",
     "suggested_op": {"op": "deflate", "mask": {"type":"sphere","center":[0,0,1.0],"radius":0.25}, "amount": -0.02}}
  ]
}
```

- Items appended to `run_state.issues` with ids; duplicates (same region+issue kind) are merged
  and severity increments.
- The sculptor sees only the top 3 open issues (severity desc) + a pointer to the list.
- `suggested_op` is a hint, never executed automatically.

Call policy: after every 3rd `compare`, at phase entry, and on `finish` attempt (final acceptance).

---

## 9. Checkpoints, rollback, resume, cache

- **Checkpoint** after each committed op: `checkpoints/cp_<n>.blend` + `state_hash` + metrics.
  Keep last K (default 20) + the best-score checkpoint always.
- `rollback(n)` — restore `checkpoints/cp_<n>.blend`; truncate `ops` to `ops_upto`;
  mark later checkpoints stale; log event.
- **Resume** — `run --resume runs/<id>`: reload `run_state.json`, restore latest checkpoint blend,
  continue from the same step counter. Trace is appended (events get `resumed: true`).
- **Render cache** — key `sha1(state_hash | pass | view | rig_version)` → PNG path + metrics.
  Cache hit is logged (`cache_hit: true`), no render cost.
- **Determinism** — fixed seed in render; op implementations pure functions of mesh+args.

---

## 10. Macro / brush library (small, hand-authored)

`macros.json` — named op sequences with parameters, validated at load:

```json
{"name": "add_fold", "description": "vertical cloth fold", "params": ["center","length","depth"],
 "ops": [ {"op":"inflate","mask":{"type":"box","relative":true,"center":["$center"],"size":["0.04","$length","0.06"]},"amount":"$depth"},
          {"op":"smooth","mask":{"type":"sphere","center":["$center"],"radius":0.08},"iterations":2} ]}
```

MVP-era tools stay; `run_macro(name, center, …)` expands into atomic ops (all go through the
same gate engine). Initial set: `add_fold`, `add_dent`, `add_seam`, `round_region`.

## 11. Symmetry and bounds

- `mirror` op stays; additionally any masked op accepts `"symmetry": "x"` → applied to the mask and
  its mirror image in one op (single commit).
- Stronger bounds than MVP: `amount <= 0.5 * mask.radius`, `iterations 1..10`, `voxel_size >= D/512`.
- Triangle cap is enforced pre-commit: an op that would exceed `max_tris` is reverted.

---

## 12. Budget scheduler

- Global: `max_minutes`, `max_steps`.
- Per phase: `phase_budget = {blockout:{steps:15,minutes:5}, shape:{steps:35,minutes:12}, detail:{steps:30,minutes:13}}`
  (scaled to task).
- On phase budget hit: if phase exit criteria met → `set_phase`; else run ends, finalize with
  **best-score checkpoint** (not merely current).
- Trace records `budget_event: {phase, kind: "steps|minutes", value}`.

---

## 13. Telemetry v2 additions

New event kinds/fields: `compare` (metrics + diff heatmap path), `commit`/`revert`
(`score_before/after`, `locality_fraction`), `critic_call` (tokens, items), `phase_change`,
`checkpoint`, `cache_hit`, `rollback`, `resume`.
`report.md` v2 adds: per-phase table (steps, minutes, renders, mean IoU), metric-per-step curve
(CSV export `metrics.csv`), open/resolved issues, timeline buckets, cache hit rate.

---

## 14. Evaluation harness (small)

`eval/run_eval.py --tasks tasks/eval/* --seeds 2 --agents a,b`:

- 3 tasks: `diving_suit` (the post's object), `boot` (soft+rigid), `helmet_only` (rigid-ish control).
- Per task × seed: run, collect `report.md` json part + trace.
- Result table (JSON + markdown): `success`, `mean_iou`, `min_view_iou`, `steps`, `minutes`,
  `minutes_by_bucket`, `renders`, `verts`, `tokens`.
- Purpose: stable baseline before Complete features; also the ablation reference.

---

## 15. Concepts introduced at this level

**S12–S24** (see `concepts-introduction.md`):

| ID | Concept |
|---|---|
| S12 | Resolution ladder / enforced phases (blockout 64 → shape 128 → detail 256) |
| S13 | Per-phase budgets + phase state machine |
| S14 | Compare-before-edit gate with measured per-view deltas |
| S15 | Commit gate with accept/revert (score-based) |
| S16 | Checkpoints, rollback, resume |
| S17 | Edit-locality metric |
| S18 | Depth/normal passes + depth L1 (reference or self-diff) |
| S19 | Structured critic subagent → issue queue |
| S20 | Render cache (state-hash keyed) |
| S21 | Macro / brush library (named op sequences) |
| S22 | Symmetry flag + tightened parameter bounds |
| S23 | Optional reference-mesh Chamfer (if `refs/reference.glb`) |
| S24 | Report v2: per-phase tables, metric curves, issue list |

---

## 16. Risks

- **Gate over-rejection**: silhouette IoU is a coarse score; a good fold can lower IoU slightly.
  Mitigation: tolerance `0.001` and `locality ≥ 0.90`; log every revert for tuning; the eval
  compares with/without the commit gate.
- **Critic hallucinates measurable claims**: evidence field must cite a measured delta or view
  name; unparsable output → critic call retried once, then dropped (never blocks the loop).
- **Phase ladder may be wrong for non-suit objects**: budgets are manifest-overridable.
- **Score gaming by masks**: locality prevents global "cheating"; per-view floors (`min_view_iou`)
  in report catch one-view wins.
