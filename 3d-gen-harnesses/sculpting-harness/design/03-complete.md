# Sculpting Harness — Design 03: Complete

- **Harness:** `sculpting-harness` (Method 1 — digital sculpting, "clay")
- **Level:** Complete (v1.0) — builds on `02-medium.md`
- **Status:** design, not yet implemented
- **Date:** 2026-12-21

Research-grade version: multiple representation backends, solver-in-the-loop, multi-agent roles,
learned libraries, best-of-N, hybrid routing with `parts-harness`, benchmark adapters and an
experiment framework.

---

## 1. Scope and capability map

| Area | Capability | Concepts |
|---|---|---|
| Representation | mesh/voxel backend (default), **SDF field with local residual strokes** (RT-Sculpt style), optional 3DGS backend | S25–S26 |
| Feedback | 3D error-priority map, X-ray depth overlay, section slices, measured deltas, critic checklist | S27–S29 |
| Solvers | fit blob/scale/pose to silhouette or landmarks; agent accepts/rejects deterministic solver output | S30 |
| Multi-agent | Planner, Sculptor, Critic, Reviewer/Arbiter on a shared `RunState` | S31 |
| Memory | library learning (macro abstraction discovery) + retrieval of critiques/exemplars | S32 |
| Search | best-of-N / beam of candidate rolls, selector by measured score + critic | S33 |
| Hybrid | import rigid parts from `parts-harness`, sculpt soft regions on top, seam checks | S34 |
| Evaluation | benchmark adapters + graded runner + 2×2 model×harness matrix + ablations | S35–S37 |
| Ops | retries, error taxonomy, idempotent tools, resumable, sandboxed, CI | S38 |

---

## 2. Representation backends (pluggable behind the same op API)

`backend ∈ {mesh, sdf, gs}` (default `mesh` = Medium's Blender voxel mesh).

### 2.1 `sdf` backend — SDF field + local residuals (S25)

Follows RT-Sculpt: the base field is never re-fit per stroke. A stroke is an explicit local
residual evaluated on top of the unchanged implicit representation:

```
F(p) = F_base(p) + Σ_k r_k(p),   r_k supported in the stroke's local neighbourhood
```

- Strokes stored as `{op, center, radius, profile, magnitude, grad_scale}` — analytic while recent;
  old residuals accumulated into a sparse displacement cache to bound evaluation cost.
- Why: per-stroke neural retraining is slow (RT-Sculpt reports >1000× latency reduction);
  residuals keep strokes individually editable/undoable after baking.
- Extracted mesh by marching cubes/dual contouring at the current ladder resolution.
- Use when: many small strokes / strict edit-latency requirements / experiments needing
  "editable after bake".

### 2.2 `gs` backend — 3D Gaussian Splatting (optional, S26)

For tasks where the reference is multi-view imagery and the deliverable can be a splat
(SuGaR / Gaussian Sculpting lineage). Exposes the same `blob/carve/grab/...` ops by editing
splat centers/opacities, with mesh extraction for final export.

### 2.3 Op API contract

The op API is **backend-independent** (same JSON schemas as Medium). Each op returns:
`{ok, state_hash_before/after, verts, faces, metrics}`. Backend is a `--backend` flag +
`task.manifest.backend`.

---

## 3. Feedback tools (3D-aware, not just RGB)

### 3.1 Error-priority map (S27)

Per view, `diff = render_mask XOR ref_mask`. Project diffs to 3D by raycasting the diff pixels
onto the object (first hit) → vote into a coarse voxel grid (e.g., 16³) → produce
`error_priority`: ranked list of regions with mass and dominant view.

```json
{"error_priority": [
  {"rank": 1, "region_box": [[-0.2,0.1,1.2],[0.2,0.3,1.6]], "mass": 0.42, "views": {"front":0.3,"right":0.12}, "direction": "too_wide"}
]}
```

Tool `get_error_priority(n)` returns the top n; the sculptor prompt gets the top 3 at each phase.

### 3.2 X-ray depth overlay (S28)

Render a composite for the critic: reference depth (if available) or silhouette edge + rendered
depth difference, coloured, so a few-pixel misalignment is visible (AHa-3D style).
Tool `render_xray(view)` → image path + `depth_l1` scalar.

### 3.3 Section slices (S29)

`section(plane={axis, offset})` → 2D cross-section polyline PNG/SVG + perimeter/area scalars.
Useful for "is the helmet really a sphere?" checks and for critic evidence.

### 3.4 Measured deltas

Everything in Medium §7.1 stays. Complete adds **target-start deltas** supplied explicitly:
`compare` returns `{"ref_minus_render": {"area": ±, "centroid": [dx,dy], "bbox": …}}` so the agent
does not have to read "amount" from pixels (GoldiBench finding).

---

## 4. Solvers in the loop (S30)

Numeric tools **suggest** parameter changes; the agent accepts or rejects; nothing is silently
applied.

| Solver | Input | Method | Output |
|---|---|---|---|
| `fit_blob_to_silhouette` | view masks, current blob set, target region | small coordinate-descent/Nelder–Mead over center/size (4–7 params), objective = mean IoU gain | `[{op:"grab"|"inflate", …}]` candidate list + predicted score delta |
| `fit_global_scale` | bbox target, current bbox | closed form | `scale(dx,dy,dz)` |
| `fit_landmarks` | 2D landmark points in ≥2 views, 3D model | triangulation / PnP-like least squares | translation/rotation correction |
| `fit_surface_to_ref` (if ref mesh) | current mesh, ref mesh | ICP-lite (rigid) or per-region scale | transform suggestion |

Rules:
- Solvers are deterministic (fixed seeds) and time-boxed (≤ 5 s default).
- Every solver call logs inputs/outputs and the agent's accept/reject decision → ablations can
  measure their value.
- Solver proposals go through the same gates (compare, locality, commit).

---

## 5. Multi-agent architecture (S31)

Roles (all on the shared `RunState`; every call is a `llm_call` trace event with `role`):

| Role | Responsibilities | Tools |
|---|---|---|
| **Planner** | read spec + refs, produce `plan.md`: object decomposition into regions, phase targets, checkpoints ("milestones") | none (text/JSON only) |
| **Sculptor** | emit atomic ops / macros, respond to issues | all ops, render, compare, check |
| **Critic** | structured issues & `overall` from renders + measured deltas (Medium §8) | none |
| **Reviewer / Arbiter** | at milestones and at finish: accept/reject; resolves Planner–Sculptor conflict; triggers rollback if score regressed; final "ship" decision | read-only state |

Message protocol: each role = one LLM call with a role-specific system prompt + a compact state
digest (`phase`, `stats`, top-3 issues, last 5 ops, last compare). Context never dumps history.

Milestone loop:

```
Planner → plan.md
repeat by Sculptor (gates active)
   at milestone: Critic → Reviewer: if "blocked": issues created; if "regress": rollback
finish attempt: check passes → Critic → Reviewer ship/reject
```

---

## 6. Memory and library learning (S32)

### 6.1 Macro library v2 + abstraction discovery

- Library entries are `Macro{name, params, body:[ops], preconditions, postconditions, stats}`
  with usage counters and success stats (from trace: accepted vs reverted).
- **Discovery**: at eval time (offline, not in the live loop), cluster accepted op sequences
  across runs → propose candidate macros (common subsequences with parameter slots); validate
  candidates by re-running the original tasks with/without the macro and comparing step count
  and score (ShapeCoder-style abstraction discovery, but over op traces).
- Discovery output is a patch to `macros.json` + a report; humans can prune.

### 6.2 Retrieval memory

- `memory/` — past critiques, per-region issue frequencies, successful masks for "fold", "dent".
- `retrieve(task, region, issue_kind)` → top-k past issue→fix pairs shown to Sculptor as
  few-shot examples (short).
- All retrieval is logged; disabling it is an ablation flag.

---

## 7. Best-of-N and parallel candidates (S33)

- `--rollouts N` (default 1): N independent runs from the same seed state with different
  sampling seeds / planner plans (e.g., different blockout decompositions).
- **Selector**: at phase boundaries and at finish, rank candidates by
  `score` (Medium commit score) with a tiebreak from the Critic; pick best, discard others
  (kept in `runs/<id>/candidates/<k>/`).
- Resource caps: global `max_minutes` shared; rollouts stop when the shared budget is exhausted.
- Alternative "beam": keep top-K per milestone and continue only the best.
- This is the direct analogue of BlenderGym's "spend compute on verification vs generation"
  finding: the harness logs how much budget went to selection vs generation.

---

## 8. Hybrid routing with `parts-harness` (S34)

The "third model" / fable-style arm from the research memo.

```
task spec → router (LLM or rules)
   ├─ rigid regions  → parts-harness → program → glb + part metadata (names, materials)
   └─ soft regions   → sculpt-harness (this) → SDF/mesh
   merge: import rigid glb as non-deforming parts (masks = part ids),
          sculpt only on soft regions; seam/correspondence checks
   final: assemble, checks (watertight per part, no interpenetration in overlaps, material ids)
```

Interfaces:
- `import_part(path: glb|blend|program, name, material, locked: true)` — locked parts are
  excluded from sculpt masks and are restored bit-identically after any remesh (they are kept
  in a separate collection and joined only at export).
- `sculpt_on_implicit_region(...)` — optional field-based union with the soft volume.
- Seam check: boundary-edge count between soft mesh and rigid part opening; a gap > tolerance →
  issue "seam_gap(helmet, neck)".
- Router output is a `plan.md` with `routing: [{region, harness, why}]`; the whole hybrid run
  produces **one** trace with `harness: "sculpt"|"parts"` on events so the 2×2 comparison includes it.

---

## 9. Benchmark adapters and evaluation (S35–S37)

### 9.1 Adapters (S35)

| Benchmark | What it measures | Adapter duties |
|---|---|---|
| BlenderGym | code-based 3D reconstruction, VLM systems | load task refs, map to task manifest, grader via its metric (silhouette/IoU etc.) |
| 3DHarnessBench | 4 harness access levels via Blender MCP | run at each level, report per-level deltas |
| BlenderArena | professional-pipeline tasks (structure/semantic/visual/usability contracts) | wrap task → deliverable dir + rubric hooks (where public) |
| 3DCodeEdit | instruction-guided edits over Blender programs | (parts-harness primary; sculpt uses for edit-stability comparison) |
| BlenderWorld | realistic 3D creation tasks with rubrics | task loader + rubric grader (VLM rubric or deterministic checks) |
| BlenderFaceBench | fine-grained reconstruction with harness/model matrix | task loader; init-state controlled runs |

Adapters implement one interface: `load(task) -> Task`, `grade(run_dir) -> {metrics, passed}`.
Each adapter lives under `adapters/<name>.py`; none are required for local runs.

### 9.2 Runner (S37)

`eval/run_suite.py --suite <name> --models m1,m2 --harnesses sculpt,parts --repeats 2` →
`results/<suite>/<timestamp>/{results.json, results.md, traces/…}`.

Per-run row: `task, model, harness, seed, success, score, mean_iou, min_view_iou, chamfer?, steps,
tokens, minutes_total, minutes_by_bucket{llm,tool,render,verify,other}, renders, verts,
reverts, rollbacks, cache_hits`.

### 9.3 The 2×2 matrix and ablations (S36)

- **2×2**: {Opus-5.6, Astra} × {sculpt-harness, parts-harness} on the same `diving_suit` task set,
  same budgets, same camera rig → answers "is 39 vs 25 minutes the method or the model?".
- **Ablations** (toggle flags): critic on/off, commit gate on/off, compare gate on/off,
  measured deltas on/off, solver tools on/off, macro library on/off, retrieval on/off,
  backend mesh/sdf, best-of-N 1 vs 2.
- Statistics: per-cell mean ± CI over seeds; report the time buckets decomposition as the primary
  answer to "where did the 14 minutes go".
- Keep a frozen config file per suite run (hash into results) for reproducibility.

### 9.4 Reference numbers to report

- `time_to_first_pass` (first time all hard checks pass)
- `time_to_best_score`
- `iterations_to_pass`, `reverts`, `critic_calls`, `solver_accept_rate`
- `iou_gain_per_minute`, `iou_gain_per_1k_tokens`
- `render_cache_hit_rate`, `mean_tool_latency_ms` by tool

---

## 10. Robustness and operations (S38)

- **Error taxonomy** on every failed tool call: `validation`, `blender_error`, `timeout`,
  `worker_crash`, `gate_reject`, `llm_tool_format`. Report counts; retries: validation/format →
  ask model again (max 2); blender/timeout → state unchanged, one retry with coarser params.
- **Idempotence**: all ops are computed from the last committed state, so replay from
  `ops.jsonl` reproduces the mesh (hash check at resume).
- **Resume** from any checkpoint + trace; **replay** command: `sculpt-harness replay run_dir`
  re-applies `ops.jsonl` and verifies `state_hash`.
- **Sandbox**: worker subprocess with a temp workspace, `--factory-startup`, no network,
  file writes restricted to run dir; global wall-clock kill.
- **CI**: unit tests for metrics/checks/gates; golden trace for a dry-run; 1 task end-to-end in CI
  with the dry-run agent (no LLM keys); lint.
- **Config**: `config.yaml` with every flag defaulted; manifest overrides; config hash in trace.

---

## 11. Data model additions (schema fragments)

```jsonc
// run_state.json v1.0 additions
{
  "backends": {"field": "mesh|sdf|gs"},
  "plan": "plan.md",
  "milestones": [{"id": "m1", "after_phase": "blockout", "criteria": {"mean_iou": 0.55}, "status": "…"}],
  "error_priority": [ … ],          // latest map
  "solver_calls": [{"id": "sv1", "solver": "fit_blob_to_silhouette", "accepted": true, "score_pred": 0.05, "score_real": 0.04}],
  "rollout": {"n": 2, "candidate": 1, "selected": true},
  "roles": {"planner": "model", "sculptor": "model", "critic": "model", "reviewer": "model"},
  "hybrid": {"enabled": false, "parts_program": null, "locked_parts": []}
}
```

Trace additions: `role`, `harness`, `solver_call`, `solver_decision`, `rollout`, `milestone`,
`reviewer_decision`, `xray`, `section`, `priority_map`, `retrieval`, `ablation_flag`.

---

## 12. Loop (full, pseudocode)

```
Planner → plan.md (regions, phases, milestones, routing)
for rollout in 1..N:
  blockout → shape → detail   (phase ladder from Medium, gates always on)
      each edit: validate → apply to scratch → locality → score → commit|revert → needs_compare
      compare: per-view deltas + diff heatmap + error_priority update
      every 3 compares / phase entry: Critic → issues
      solve (optional): solver suggests → Sculptor accept/reject → gates
      milestone: Reviewer decides continue | rollback | advance
  final: check → Critic(final) → Reviewer ship/reject
select best rollout (score + critic)
export asset + report + results row
```

---

## 13. Evaluation / research questions this level answers

1. **Where did the 14 minutes go?** time-bucket decomposition by harness × model; `reverts`,
   `critic_calls`, `renders`, `tool` latencies distinguish "more iterations" from "slower ops".
2. Does a measured-delta + compare gate reduce "amount error" iterations? (GoldiBench hypothesis)
3. Does the commit gate help or hurt final IoU per minute? (ablation)
4. Is the SDF residual backend faster per edit than voxel remesh at the same quality?
5. Do solver proposals get accepted, and do they improve `iou_gain_per_minute`?
6. Does best-of-N pay for itself under a fixed wall-clock budget?
7. Hybrid routing vs pure sculpt vs pure parts on the diving suit.

---

## 14. Non-goals

- Not a general graphics-editor benchmark; not a replacement for Blender.
- No real-time interactive UI (headless only); no mouse/GUI manipulation (that is `ViSculpt`-style,
  a different regime).
- No network access during runs; no dataset redistribution.

---

## 15. Concepts introduced at this level

**S25–S38** (see `concepts-introduction.md`):

| ID | Concept |
|---|---|
| S25 | SDF field backend with local residual strokes (editable after bake) |
| S26 | Optional 3DGS backend |
| S27 | 3D error-priority map from projected silhouette diffs |
| S28 | X-ray depth overlay (`render_xray`) |
| S29 | Section slice tool |
| S30 | Numeric solvers (fit blob / scale / pose / ICP-lite) with accept-reject logging |
| S31 | Multi-agent roles: Planner, Sculptor, Critic, Reviewer on shared state |
| S32 | Library learning (macro abstraction discovery) + retrieval memory |
| S33 | Best-of-N / beam rollouts + selector |
| S34 | Hybrid routing with `parts-harness` (import locked parts, sculpt soft regions, seam checks) |
| S35 | Benchmark adapters (BlenderGym, 3DHarnessBench, BlenderArena, 3DCodeEdit, BlenderWorld, BlenderFaceBench) |
| S36 | 2×2 model×harness matrix + feature ablations |
| S37 | Eval runner v2 + statistics (CI, query-level metrics, frozen configs) |
| S38 | Hardening: error taxonomy, retries, idempotence, replay, sandbox, CI |

---

## 16. Build order (suggested)

1. S25 SDF backend + S12 ladder integration (representation first — it changes nothing else).
2. S27–S29 feedback tools (cheap, high value).
3. S30 solvers.
4. S31 multi-agent (needs Medium's critic).
5. S32 memory + discovery (offline; needs eval corpus from Medium).
6. S33 best-of-N.
7. S34 hybrid (needs parts-harness complete-level interface).
8. S35–S37 benchmark adapters + matrix + ablations.
9. S38 hardening continuously from the start.

## 17. Risks

- Multi-agent adds tokens/time without automatic quality gain → gate each role behind an ablation
  flag and keep single-agent default.
- Solver tool can pull the search into a local optimum → proposals are accepted/rejected by the
  agent and never auto-applied.
- Benchmark adapters are the most perishable code → isolate behind one interface, pin versions.
- Hybrid merge (SDF ↔ mesh ↔ rigid parts) is the hardest geometry code → ship pure endpoints
  first; hybrid is the last milestone.
