# Sculpting Harness — Design 01: MVP

- **Harness:** `sculpting-harness` (Method 1 — digital sculpting, "clay")
- **Level:** MVP (v0.1)
- **Status:** design, not yet implemented
- **Date:** 2026-12-21
- **Reference context:** the post describes Claude Opus 5.6 sculpting a vintage diving suit in 39 min
  (rough blobs → pushed/shaped). This harness replicates that approach as an agent loop.

---

## 1. Goal and scope

Prove one end-to-end loop on one task:

> `spec + reference images` → **single LLM agent** → structured sculpt operations on a Blender mesh
> → renders + numeric checks → final asset + trace + report.

The agent treats the object as clay: start from a blockout, add blobs, carve, inflate/deflate,
grab, smooth, mirror, remesh, look at renders, repeat, finish.

### In scope (MVP)

- One process, one run, one task directory.
- Headless Blender worker (subprocess, JSON-lines RPC on stdio).
- Structured op API with semantic parameters (no raw brush strokes, no mouse/GUI simulation).
- Fixed camera rig, `clay` and `silhouette` render passes.
- Deterministic mesh checks + silhouette IoU against reference masks (if provided).
- JSONL trace (all events) and `ops.jsonl` (mutating ops only).
- Hard budgets (steps, minutes, triangles), `finish` gate, report.
- Dry-run mode with a scripted fake agent for testing without an LLM.

### Out of scope (deferred — see `concepts-introduction.md`)

- Resolution ladder / phase machine, compare-before-edit gate, commit/rollback → **Medium**
- Critic subagent, checkpoints/resume, render cache, macro library → **Medium**
- Error priority maps, X-ray overlays, numeric solvers, multi-agent, SDF backend, library learning,
  best-of-N, hybrid routing, benchmark adapters, 2×2 matrix → **Complete**

---

## 2. Success criteria (definition of done for MVP)

1. `sculpt-harness run --task tasks/diving_suit_mvp --out runs/<id>` runs without manual steps and
   exits 0.
2. The produced mesh passes: `non_manifold_edges == 0`, `boundary_edges == 0`, `volume > 0`,
   `faces <= budget.max_tris`.
3. `trace.jsonl` contains every event with timing; a reporter can compute
   `llm / tool / render / verify` time buckets unambiguously.
4. Silhouette IoU is computed for every view and written to the report + trace.
5. The same task re-run with the dry-run agent produces identical metrics (determinism smoke test).
6. A run that exhausts the budget still writes `report.md` and leaves the best/current `.blend`.

---

## 3. Architecture

```
                 ┌──────────────────────────┐
 spec.md  ─────► │        orchestrator      │
 task.json       │  manifest · budgets ·    │
 refs/           │  trace · report          │
                 └───────┬─────────┬────────┘
                         │         │
                 tool defs│        │tool calls (JSON schema)
                         ▼         ▼
                 ┌──────────────┐   ┌───────────────────────────┐
                 │  LLM agent   │──►│        tool layer         │
                 │ (chat+tools) │◄──│ validate · dispatch · log │
                 └──────────────┘   └────────────┬──────────────┘
                                                 │ JSON-lines RPC (stdin/stdout)
                                                 ▼
                                     ┌───────────────────────────┐
                                     │  Blender worker (background)│
                                     │  mesh state: clay object   │
                                     │  bmesh ops · remesh · render│
                                     └────────────┬──────────────┘
                                                  │ files
                                                  ▼
                        runs/<id>/renders/*.png  final.blend  final.glb
                        runs/<id>/trace.jsonl    ops.jsonl   report.md
```

Why a persistent worker: one Blender startup (~1–3 s) per run, not per tool call. The worker
keeps the clay mesh in memory and answers one request per line.

---

## 4. Components and suggested files

```
sculpt_harness/
  cli.py              # `run`, `--dry-run`, `--model`, `--max-steps`
  manifest.py         # load/validate task.json
  trace.py            # JSONL writer + timeline buckets
  tools.py            # tool JSON schemas, arg validation, dispatcher
  agent.py            # LLM loop (chat + tool calls + image attachments)
  report.py           # report.md generator
  metrics.py          # silhouette IoU, mesh checks (pure functions, unit-testable)
  render.py           # camera rig v1 + passes (inside worker)
  blender_worker.py   # runs under `blender --background --python ...`
  blender_ops.py      # bmesh/mesh operations used by worker
  tasks/diving_suit_mvp/{task.json, spec.md, refs/…}
  tests/test_metrics.py, tests/test_manifest.py, tests/test_dry_run.py
```

Blender binary is configurable (`BLENDER_BIN`, default `blender`); the harness Python is plain
Python 3.11+ and never imports `bpy` itself.

---

## 5. Task manifest v1

`task.json`:

```json
{
  "id": "diving_suit_mvp",
  "spec": "spec.md",
  "reference_images": ["refs/front.png", "refs/right.png", "refs/back.png", "refs/three_quarter.png"],
  "reference_masks": ["refs/front_mask.png", "refs/right_mask.png", "refs/back_mask.png", "refs/three_quarter_mask.png"],
  "views": ["front", "right", "back", "three_quarter"],
  "units": "meters",
  "target_size_m": [0.65, 0.65, 1.85],
  "budgets": {"max_steps": 80, "max_minutes": 30, "max_tris": 400000, "max_render_calls": 30}
}
```

- `reference_masks` is optional. If absent, silhouette IoU is reported as `null` and only mesh
  checks + bbox remain (harness still runs).
- A helper `prep_refs.py` derives masks from `reference_images` by background thresholding
  (writes `refs/*_mask.png`); mask/photo pairing is by view name.

---

## 6. Tool API (MVP)

All tools return JSON. Image-producing tools return `{ "images": [ {"view": "...", "pass": "...", "path": "..."} ] }`
and the agent loop attaches those image files to the next model turn (multimodal).

| Tool | Args | Does | Returns |
|---|---|---|---|
| `add_blob` | `shape`: `sphere\|capsule\|box\|ellipsoid`, `center:[x,y,z]`, `size:[rx,ry,rz]` | add primitive, join into clay, voxel-remesh union | `mesh_stats` |
| `carve` | `shape`, `center`, `size` | boolean difference, voxel remesh | `mesh_stats` |
| `inflate` | `mask`, `amount` (m, signed) | displace masked vertices along normals with smooth falloff | `mesh_stats` |
| `deflate` | `mask`, `amount` | same, negative | `mesh_stats` |
| `grab` | `mask`, `delta:[dx,dy,dz]` | translate masked vertices, smooth falloff | `mesh_stats` |
| `smooth` | `mask`, `iterations` (1–10) | Laplacian smooth on masked vertices | `mesh_stats` |
| `mirror` | `axis`: `x\|y\|z` | symmetrize mesh across plane through object center | `mesh_stats` |
| `remesh` | `voxel_size` (m) | voxel remesh whole mesh | `mesh_stats` |
| `render` | `pass`: `clay\|silhouette`, `views?` | render views with rig v1; on `silhouette`, also compute IoU per view | images + `silhouette_iou` |
| `check` | — | run mesh checks | `{passed, failed, stats}` |
| `finish` | `summary` (string) | validate + export + write report | `{ok, report_path, failures}` |

`mask` (mandatory for all deforming/carving ops):

```json
{"type": "sphere", "center": [x, y, z], "radius": 0.2}
{"type": "box", "min": [x0, y0, z0], "max": [x1, y1, z1]}
```

Falloff: `w = smoothstep(1 - d/r)` inside the mask, 0 outside.

**Argument validation (hard):** `radius > 0`; `|amount| <= 2 * mask.radius`; `iterations` in 1..10;
`voxel_size` in [0.002, 0.05]; all coordinates finite and within a generous ±10 m box.

---

## 7. State model (MVP)

- **Mesh state** lives in the Blender worker (`clay` object, single mesh).
- **`ops.jsonl`** — append-only record of every mutating op:
  ```json
  {"seq": 4, "op": "inflate", "args": {...}, "state_hash": "sha1(verts|faces)", "verts": 51000, "faces": 102000, "metrics": {"silhouette_iou.front": 0.68}}
  ```
- **`trace.jsonl`** — all events per Trace v1 (see root README).
- **Renders** — `renders/<seq>_<pass>_<view>.png`.
- No checkpoints, no rollback in MVP (budget exhaustion keeps current mesh).

`state_hash` is a hash of the mesh geometry after the op. Used in MVP only for logging/reproducibility.

---

## 8. Loop

```
run_start
  load manifest, init worker, create blockout mesh (unit-size sphere; or empty if task says so)
  render(clay) + render(silhouette)   # initial observation
  while not finished and budget not exhausted:
      assistant turn (text + tool_calls)
      for each tool_call: execute → trace → append images to next turn
      if finish called: run finish flow → break
  budget exhausted (or finish failed too often) → final check → report (status: budget_exhausted|ok)
run_end
```

System prompt (MVP content):
- state the object, the reference view names and the units;
- "work coarse to fine: blockout first, then proportions, then details";
- "before making another edit, look at the renders you got";
- "call `finish` only after `check` passes";
- the exact tool list and budget numbers.

No scripted phases in MVP: coarse→fine is prompt guidance only (see Medium S12 for the enforced ladder).

---

## 9. Checks and metrics (MVP)

### 9.1 Mesh checks (`check`)

| Check | Rule |
|---|---|
| `manifold` | non-manifold edge count == 0 (`len(e.link_faces) == 2` for all edges) |
| `watertight` | boundary edge count == 0 |
| `volume` | signed volume > 0 (orientation correct) |
| `degenerate` | no zero-area faces / NaN coordinates |
| `tri_budget` | faces <= `budgets.max_tris` |
| `bbox` | finite, non-zero, within ±10 m |

### 9.2 Metrics

- **Silhouette IoU** per view: render the object as a binary mask (alpha>0.5), resize both masks to
  the same grid (nearest/area), `IoU = |A∩B| / |A∪B|`. Reported per view and as mean.
- **BBox** dims vs `target_size_m` (reported, not gated in MVP).
- **Mesh stats** after every op: `verts`, `faces`, `state_hash`.

Report also includes `silhouette_iou` at finish, plus `status`.

---

## 10. Budgets and guardrails (MVP)

| Guardrail | Rule |
|---|---|
| Steps | `max_steps` LLM turns; on hit → stop, finalize with `status=budget_exhausted` |
| Wall clock | `max_minutes` from `run_start`; checked before each LLM call and before each tool |
| Tool timeout | per tool call: soft 120 s, hard kill at 300 s (remesh allowed 300 s) |
| Triangles | `check.tri_budget` fails if over; `finish` refuses while failed |
| Renders | `max_render_calls` |
| Path sandbox | tools may only write inside `runs/<id>/` |
| Validation | arguments validated before dispatch; invalid tool call is an `ok:false` tool result (agent may retry) |
| Crash | worker crash → trace `error`, report `status=worker_crash`, exit != 0 |

---

## 11. Telemetry

Trace v1 (root README). MVP must emit: `run_start`, `llm_call` (with tokens), `tool_call`
(with `t_start/t_end/duration_ms`, `ok`, `state` after op), `render` (with metrics), `check`,
`finish`, `run_end`.

Timeline buckets computed in `report.md`:
`llm_call` → `llm`; `render` → `render`; `check` → `verify`; other `tool_call` → `tool`; rest → `other`.

---

## 12. Outputs

```
runs/<run_id>/
  trace.jsonl
  ops.jsonl
  renders/…
  final.blend        # exported by worker at finish
  final.glb          # glTF export
  report.md          # totals, timeline buckets, metrics, check table, paths
```

---

## 13. Concepts introduced at this level

See `concepts-introduction.md` for the full matrix. Introduced in MVP: **S1–S11**.

| ID | Concept |
|---|---|
| S1 | Headless Blender worker over JSON-lines RPC |
| S2 | Structured sculpt op API (blob/carve/inflate/deflate/grab/smooth/mirror/remesh) |
| S3 | Region masks (sphere/box) with smooth falloff |
| S4 | Append-only op log (`ops.jsonl`) |
| S5 | Multi-view clay + silhouette render rig v1 |
| S6 | Basic mesh checks (manifold, watertight, volume, bbox, tri budget) |
| S7 | Silhouette IoU vs reference masks (+ mask prep helper) |
| S8 | Multimodal tool results (render images returned to the agent) |
| S9 | JSONL trace v1 + timeline buckets |
| S10 | Budgets + `finish` gate |
| S11 | Blob blockout start, prompt-guided coarse→fine |

---

## 14. Risks / open questions

- **Voxel remesh cost** on every `add_blob`/`carve`: keep voxel size coarse at MVP; give
  `remesh` an explicit tool so the agent can coarsen when slow.
- **Silhouette mask quality** from photos: thresholding may include shadows; masks are task
  fixtures and human-checkable; IoU is a signal, not ground truth.
- **Model tool-calling variance**: a non-multimodal model can still run but loses images;
  MVP requires an image-capable model (report records model + capabilities).
- **Silhouette IoU can be gamed** (thicker object raises IoU in one view, loses another):
  MVP reports mean over 4 views only, no gate; Medium adds per-view floors + locality.

---

## 15. Upgrade triggers (when MVP is done → Medium)

- Manually inspected ≥ 3 runs: the loop works, checks are meaningful, report buckets are plausible.
- Observed at least one of: agent edits repeatedly without looking (→ compare gate S14);
  edits that hurt silhouettes (→ commit gate S15); long stalls from re-rendering same state
  (→ render cache S20); mesh corrupted by a bad op with no way back (→ checkpoints S16).
