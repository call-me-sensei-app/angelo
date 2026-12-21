# Sculpting Harness — Concept Introduction Matrix

Every concept in `sculpting-harness`, numbered, with **the level where it is introduced**.
"Introduced" = first level at which the concept is **required** (it may exist as a no-op stub
earlier). Levels: **MVP** (`design/01-mvp.md`) → **Medium** (`design/02-medium.md`) → **Complete**
(`design/03-complete.md`).

## Level definitions

| Level | One-liner |
|---|---|
| **MVP** | One task, one agent, structured ops, basic checks, telemetry, budget, report. Proves the loop. |
| **Medium** | Stateful, gated, critic-driven loop; phases; checkpoints; library; small eval. Trustworthy and reusable. |
| **Complete** | Multiple backends, 3D feedback tools, solvers, multi-agent, learned libraries, best-of-N, hybrid, benchmarks, ablations. Research-grade. |

---

## Matrix

### MVP — introduced in `01-mvp.md`

| ID | Concept | What it is | Why here (not later/earlier) | Depends on |
|---|---|---|---|---|
| S1 | Headless Blender worker (JSON-lines RPC) | Long-lived `blender --background` subprocess; one request per line | Every op/render needs a fixed execution context; per-call startup is too slow | — |
| S2 | Structured sculpt op API | `add_blob`, `carve`, `inflate`, `deflate`, `grab`, `smooth`, `mirror`, `remesh` with semantic args | Without a stable op vocabulary there is no harness to design | S1 |
| S3 | Region masks + smooth falloff | Sphere/box mask required by every deforming op; smoothstep falloff | Localization of every edit; the precondition for locality metrics later | S2 |
| S4 | Append-only op log (`ops.jsonl`) | Every mutating op + `state_hash` + post-op stats | Cheap now; makes replay/rollback possible later without changing the API | S2 |
| S5 | Camera rig v1 + clay/silhouette passes | 4 fixed ortho views; flat grey and alpha renders | Deterministic images are required to compare runs and to feed the agent | S1 |
| S6 | Basic mesh checks | manifold, watertight, volume, bbox, tri budget, NaN | Defines "the result is a valid mesh"; needed for any finish gate | S1 |
| S7 | Silhouette IoU vs reference masks (+ mask prep helper) | Binary mask IoU per view; `prep_refs.py` derives masks from reference images | First objective quality signal; needed before any gate can exist | S5 |
| S8 | Multimodal tool results | Render tool returns image paths; loop attaches them to the next model turn | The agent must *see* the clay to sculpt it; required from day one | S5 |
| S9 | JSONL trace v1 + timeline buckets | Event log (`run_start`, `llm_call`, `tool_call`, `render`, `check`, `finish`, `run_end`) with timings | The "where did the minutes go" question is answered from this file; must exist from the first run | — |
| S10 | Budgets + `finish` gate | `max_steps`, `max_minutes`, `max_tris`, `max_render_calls`; `finish` refuses while checks fail | Without a stop rule the loop never terminates; gate gives "done" a meaning | S6 |
| S11 | Blob blockout start, prompt-guided coarse→fine | Initial clay from a few blobs; system prompt says blockout → proportions → details | Cheap way to get a sane starting point before the ladder is enforced (S12) | S2, S5 |

### Medium — introduced in `02-medium.md`

| ID | Concept | What it is | Why here (not earlier/later) | Depends on |
|---|---|---|---|---|
| S12 | Resolution ladder / enforced phases | `blockout(64) → shape(128) → detail(256)` with voxel size = `D/res_n`; allowed ops per phase | MVP fails if the agent works at detail resolution from the start; enforcement needs state (S12's own `phase`) | S2, S11 |
| S13 | Per-phase budgets + phase state machine | `{steps, minutes, renders}` per phase; advance on exit criteria else finish/best checkpoint | Requires S12's phases; prevents one phase from eating the whole run | S12, S9 |
| S14 | Compare-before-edit gate + measured deltas | Flag `needs_compare`; after any edit the next edit is refused until `compare` returns per-view IoU/area/centroid/bbox deltas and diff heatmaps | The MVP agent can spam edits unseen; measured deltas address "amount judgment" errors (GoldiBench) | S7, S9 |
| S15 | Commit gate (accept/revert, score) | Apply op to scratch; score = 0.70·mean IoU + 0.15·bbox + penalties; accept if not worse and locality ≥ 0.90, else revert | Needs S7 + S14 metrics; prevents edits that silently degrade the state; also gives checkpoint granularity | S7, S14 |
| S16 | Checkpoints, rollback, resume | `checkpoints/cp_<n>.blend` per committed op; `rollback(n)`; `--resume` from state + trace | Needs commit boundaries (S15); needed to recover from a bad phase or crash | S4, S15 |
| S17 | Edit-locality metric | Area-weighted fraction of changed faces inside the mask (≥ 0.90 target) | Cheap to compute once masks are ops args (S3); enforced in the commit gate | S3, S15 |
| S18 | Depth/normal passes + depth L1 | Optional `depth` and `normal` render passes; L1 vs reference depth or vs previous state | Silhouette alone is coarse; needs the render module from S5; not needed to prove the loop | S5, S7 |
| S19 | Structured critic subagent | Separate LLM call → validated JSON `{overall, items[{region, issue, severity, evidence, suggested_op}]}` appended to `issues` | The sculptor cannot reliably critique itself; needs measured deltas (S14) as evidence | S14, S7 |
| S20 | Render cache | `sha1(state_hash|pass|view|rig_version)` → PNG + metrics; cache hits logged | Rendering dominates cost once compare is called every edit; state_hash already exists (S4) | S4, S5 |
| S21 | Macro / brush library | Named op sequences (`add_fold`, `add_dent`, `add_seam`) expanded to atomic ops via the same gate | Reuse only makes sense once gates ensure a macro's steps are safe; needs op log (S4) | S2, S15 |
| S22 | Symmetry flag + tightened bounds | `symmetry: "x"` on masked ops; `amount <= 0.5·r`, voxel floor | With the gate present a bad mirrored op gets reverted; bounds learned from MVP failures | S2, S15 |
| S23 | Optional reference-mesh Chamfer | If `refs/reference.glb` exists, sample-to-sample Chamfer (bidirectional) | Extra metric only when GT mesh exists; not needed for image-only tasks | S7 |
| S24 | Report v2 | Per-phase tables, `metrics.csv` curve, issue list, cache hit rate, timeline buckets | MVP report has flat numbers; v2 needs phase/gate/critic data | S9, S12, S15, S19 |

### Complete — introduced in `03-complete.md`

| ID | Concept | What it is | Why now (not earlier) | Depends on |
|---|---|---|---|---|
| S25 | SDF field backend + local residual strokes | `F(p)=F_base(p)+Σr_k(p)`; analytic recent strokes, sparse displacement cache; editable after bake (RT-Sculpt) | Only worthwhile once the mesh backend is a working baseline to compare against | S2, S12 |
| S26 | 3DGS backend (optional) | Splat-based representation behind the same op API | Niche; needs S25's backend abstraction pattern | S25 |
| S27 | 3D error-priority map | Project per-view diff pixels into a coarse voxel grid → ranked regions with mass/direction | Requires diff masks + camera calibration from Medium (S14, S5) and is only valuable when issues are numerous | S14, S5 |
| S28 | X-ray depth overlay | Composite depth-difference/edge overlay for the critic; returns `depth_l1` | Needs S18 depth passes; complements S27 | S18, S27 |
| S29 | Section slice tool | 2D cross-section polyline + scalars from a plane | A measurement tool; useful only after the loop is stable | S1, S7 |
| S30 | Numeric solvers in the loop | `fit_blob_to_silhouette`, `fit_global_scale`, `fit_landmarks`, `fit_surface_to_ref`; agent accepts/rejects; logged | Needs stable gates (S15) so a solver proposal is just another edit; needs S27/S14 metrics as objective | S15, S14 |
| S31 | Multi-agent roles | Planner → Sculptor → Critic → Reviewer/Arbiter on shared `RunState`, compact state digest per call | The Medium critic is already a second role; adding planner/reviewer only pays off with milestones and eval data | S19, S13, S24 |
| S32 | Library learning + retrieval memory | Offline macro discovery from accepted op sequences (validated by re-runs); retrieval of past issue→fix pairs | Requires a corpus of Medium-level runs and the macro format | S21, S24 |
| S33 | Best-of-N / beam rollouts | N parallel candidates, shared budget, selector by score+critic; beam variant | Only meaningful under fixed budgets and with a reliable score (S15) | S15, S24 |
| S34 | Hybrid routing with `parts-harness` | Import locked rigid parts; sculpt soft regions; seam checks; one trace with `harness` field | Needs the parts-harness to exist (its Complete-level interface) and a working sculpt loop | S1, S15, S25 |
| S35 | Benchmark adapters | `adapters/<name>.py` for BlenderGym, 3DHarnessBench, BlenderArena, 3DCodeEdit, BlenderWorld, BlenderFaceBench: `load(task)`, `grade(run_dir)` | Only after the harness has a stable interface and local eval | S24 |
| S36 | 2×2 model×harness matrix + ablations | {Opus-5.6, Astra} × {sculpt, parts} + feature toggles (critic, gates, deltas, solvers, library, backend, best-of-N) | Needs both harnesses + all flags in config | S35, S24 |
| S37 | Eval runner v2 + statistics | Suite runner, per-run rows, CIs over seeds, frozen configs, computed metrics (`iou_gain_per_minute`, …) | Needs S35 adapters and S36 matrix definition | S35, S36 |
| S38 | Hardening | Error taxonomy, retries, idempotence, `replay`, sandbox, CI, config hash | Continuous; formalized once everything else exists | all |

---

## Quick "introduced at" lookup

| Level | Concept IDs |
|---|---|
| **MVP** | S1 S2 S3 S4 S5 S6 S7 S8 S9 S10 S11 |
| **Medium** | S12 S13 S14 S15 S16 S17 S18 S19 S20 S21 S22 S23 S24 |
| **Complete** | S25 S26 S27 S28 S29 S30 S31 S32 S33 S34 S35 S36 S37 S38 |

## Why the ordering is what it is (rules of thumb)

1. **Nothing that needs a metric exists before the metric** — gates (S14/S15) come after IoU (S7);
   critic (S19) after deltas (S14).
2. **Nothing that needs a stable state exists before commit boundaries** — rollback (S16),
   macros (S21), solvers (S30), best-of-N (S33) all sit on S15.
3. **Representation upgrades (S25, S26) come late** — they must be measured against the mesh
   baseline, not replace it.
4. **Benchmarks/adapters (S35–S37) come last** — they are the most perishable code and depend on
   a frozen harness interface.
5. **Telemetry (S9) is MVP** — every later decision ("where did the time go", ablation results)
   is computed from traces, so it cannot be retrofitted.
