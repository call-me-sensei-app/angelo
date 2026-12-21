# 3d-gen-harnesses

Agent-harness designs for the two 3D modeling approaches compared in the Nov 30 2026 post
(Claude Opus 5.6 sculpting, 39 min, vs ChatGPT-6.2 Astra primitives, 25 min).

| Harness | Approach | State (source of truth) | Verification |
|---|---|---|---|
| `sculpting-harness/` | Method 1 — digital sculpting ("clay") | SDF/voxel field (or mesh) + append-only stroke stack | visual metrics: silhouette IoU, depth/normal, locality |
| `parts-harness/` | Method 2 — primitives & hard-surface | parametric program + assembly graph with typed mates | deterministic checks: compile, manifold, mates, dimensions, intersection, rebuild hashes |

Each harness is documented at three levels:

| Level | Doc | Intent |
|---|---|---|
| **MVP** | `design/01-mvp.md` | Smallest end-to-end loop: one task in, final asset + trace out. Single agent, structured tools, basic checks, telemetry, budget, report. |
| **Medium** | `design/02-medium.md` | Trustworthy, reusable harness: explicit state model, staged phases, gates (compare / commit / rollback), critic subagent, library, resume, small eval. |
| **Complete** | `design/03-complete.md` | Research-grade: multiple representations, solvers, multi-agent, learned abstractions, best-of-N, hybrid routing, benchmark adapters, 2×2 model×harness matrix, ablations, hardening. |

Per harness you will also find:

- `concepts-introduction.md` — every concept in that harness, numbered, with the **exact level where it is introduced** and why.
- `task-list-mvp.md` — implementation task list for the **MVP level only** (IDs, dependencies, files, acceptance criteria, estimate).

## Folder layout

```
3d-gen-harnesses/
├── README.md
├── sculpting-harness/
│   ├── design/
│   │   ├── 01-mvp.md
│   │   ├── 02-medium.md
│   │   └── 03-complete.md
│   ├── concepts-introduction.md
│   └── task-list-mvp.md
└── parts-harness/
    ├── design/
    │   ├── 01-mvp.md
    │   ├── 02-medium.md
    │   └── 03-complete.md
    ├── concepts-introduction.md
    └── task-list-mvp.md
```

## Shared conventions

These conventions are **repeated inside each harness doc on purpose** (the harnesses are specified
independently and can be implemented independently); they are identical so results are comparable.

### Trace v1 (JSONL, one event per line)

```json
{"seq": 12, "ts": "2026-12-21T22:15:03.123Z", "kind": "tool_call", "name": "inflate",
 "t_start": "...", "t_end": "...", "duration_ms": 412, "ok": true, "error": null,
 "phase": "shape", "step": 7,
 "tokens": {"in": 1200, "out": 80, "model": "..."},
 "state": {"verts": 51234, "faces": 102400, "watertight": true},
 "metrics": {"silhouette_iou.front": 0.71}}
```

Event `kind`s: `run_start`, `llm_call`, `tool_call`, `check`, `render`, `finish`, `run_end`.
Every event carries `seq`, `ts`, `kind`, `name`, `ok`, `duration_ms`.
Timeline buckets are computed from this file: `llm`, `tool`, `render`, `verify`, `other`.

### Camera rig v1

Four fixed orthographic views — `front`, `right`, `back`, `three_quarter` — normalized to the task's
bounding box. Passes: `clay` (flat grey), `silhouette` (alpha), optional `depth`, `normal`.
Deterministic settings (no random dithering, fixed resolution, fixed light if any).

### Time accounting

Wall clock from `run_start` to `run_end`. Every event has `t_start`/`t_end`.
Model time (`llm_call`) and tool time (`tool_call`, `render`, `check`) are never mixed.
This is what answers "where did the 14 minutes go".

### The 2×2 question

Both harnesses log the same schema so the four cells {Opus-5.6, Astra} × {sculpt harness, parts harness}
can be compared cell-by-cell at the Complete level (see `03-complete.md`, "Experiment framework").
