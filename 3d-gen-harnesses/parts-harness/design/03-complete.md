# Parts Harness — Design 03: Complete

- **Harness:** `parts-harness` (Method 2 — primitives & hard-surface, "shape as program")
- **Level:** Complete (v1.0) — builds on `02-medium.md`
- **Status:** design, not yet implemented
- **Date:** 2026-12-21

Research-grade: dual geometry backends, explicit CAD-IR, learned part abstractions, per-part
parallel authoring, solver tools, hybrid routing with `sculpting-harness`, benchmark adapters,
2×2 matrix, ablations, hardening.

---

## 1. Capability map

| Area | Capability | Concepts |
|---|---|---|
| Backends | bpy (default) + **CadQuery/build123d** backend with STEP export + solid validity | P25 |
| Representation | **CAD-IR**: parameters (units, ranges), ordered ops, dependency DAG, verification rules | P26 |
| Memory | library learning / abstraction discovery + retrieval of issue→fix pairs | P27 |
| Authoring | per-part files, parallel part subagents, merge + conflict resolution | P28 |
| Hybrid | soft-part handoff to/from `sculpting-harness` | P29 |
| Evaluation | benchmark adapters, 2×2 model×harness matrix, ablations | P30–P31 |
| Tools | numeric solvers (scale/pose fit), X-ray + section overlays | P32 |
| Ops | hardening (error taxonomy, replay, sandbox, CI) | P33 |
| Observability | per-part failure heatmap, timeline, cost dashboard | P34 |

---

## 2. Geometry backends (P25)

`backend ∈ {bpy, cadquery}` (task/manifest flag; default `bpy` = Medium).

### 2.1 `cadquery` backend

- Program contract for this backend: `build() -> dict[str, cadquery.Workplane]` (or `cq.Solid`);
  harness runs in a separate interpreter with CadQuery installed (backend process, not Blender).
- Conversion: `shape.val().tessellate(tol)` → mesh → the **same** mesh-based checks
  (manifold/watertight/volume) plus solid-level checks: `Shape.isValid()`, `Shape.Volume()`,
  `Shape.BoundingBox()`.
- Exports: per-part **STEP** (`exports/<part>.step`), assembly STEP (compound), glb (via
  tessellation), render via Blender import of the tessellated meshes.
- Compile-error surface is richer (OCCT exceptions); `result.json` normalizes them into the
  error taxonomy of P33.
- Why: editable/parametric deliverable; exact booleans; sharp edges (the "sharpest edges" argument
  for procedural assembly, Procedura).
- Cross-backend rule: the harness runs the **same audit** on either backend; results rows record
  `backend` so ablations compare bpy vs cadquery.

### 2.2 Backend selection

- Manifest: `"backend": "bpy" | "cadquery"`.
- Hybrid backend (per part) is allowed at this level: `PART_BACKEND = {"helmet": "cadquery", ...}`
  — each part is built by its backend, tessellated, then audited together.

---

## 3. CAD-IR (P26)

An explicit, typed intermediate representation of the assembly — the artifact the agent edits
**first**; code is generated/checked against it.

```jsonc
{
  "units": "m",
  "params": {
    "helmet_r": {"value": 0.36, "range": [0.30, 0.42], "unit": "m"},
    "helmet_wall": {"value": 0.02, "range": [0.01, 0.04]},
    "porthole_r": {"value": 0.07, "range": [0.04, 0.12]},
    "torso_h": {"value": 0.90, "range": [0.70, 1.10]}
  },
  "parts": {
    "helmet": {"kind": "sphere_shell", "params": {"r": "$helmet_r", "wall": "$helmet_wall"},
               "material": "brass", "backend": "cadquery"},
    "porthole_L": {"kind": "porthole", "params": {"r": "$porthole_r"}, "material": "glass"}
  },
  "order": ["torso", "helmet", "collar", "porthole_L", "…"],
  "deps": {"helmet": ["collar"], "porthole_L": ["helmet"]},
  "mates": [ {"id": "m1", "a": "helmet", "b": "collar", "kind": "coaxial", "axis": "z"} ],
  "rules": [
    {"id": "r_helmet", "expr": "helmet.bbox_x == 2 * params.helmet_r", "tol": 1e-3},
    {"id": "r_total",  "expr": "assembly.total_height <= 1.90", "tol": 0.01}
  ]
}
```

- **Params**: values with unit + allowed range — bounds are enforced (a `params.json` write must
  stay in range); expressions reference `$param`.
- **Order/deps**: build DAG; harness builds in `order` and verifies `deps` (part exists before
  dependent part), enables parallel builds of independent parts (P28).
- **Rules**: extra verification rules evaluated by the audit on the resulting scene (a tiny
  expression interpreter over measurement selectors from Medium §8 + `params`); failures are
  `code="rule"` issues.
- **IR ↔ code**: the program either reads `ir.json` (required for the `cadquery` backend templates)
  or is validated against it (`ir_conformance` check: part set/params match). Drift → issue.
- The agent edits `ir.json` via tools (`set_param`, `set_mate`, `add_rule`, …) and/or edits code;
  both are versioned (snapshot hashes of `ir.json` and `program.py`).

Why: maps directly to the CAD-IR evidence (ArtisanCAD: parameters, ordered operations, MCP tool
bindings, dependencies, verification rules; Chamfer 14.83 → 9.88 on Text2CAD) and to the
"verifiable rewards" lineage (CAD-Coder, cadrille, RA-CAD).

---

## 4. Memory and library learning (P27)

### 4.1 Abstraction discovery

- Corpus: all accepted `programs/NNNN.py` + `ir.json` across runs (per task family).
- Mine repeated parametric sub-assemblies (e.g., "porthole ring + 12 bolts + glass disc") and
  frequent parameter patterns → propose new library functions with parameter slots
  (`make_porthole_assembly(r, bolts=12)`), ShapeCoder-style.
- Validation: re-run the tasks that motivated the abstraction with the new library function vs
  the old program; accept the abstraction only if per-part hashes stay unchanged (same geometry)
  and program length / step count shrinks.
- Output: `library/parts_lib/extensions/<name>.py` + `discovery_report.md`; human can prune.

### 4.2 Retrieval memory

- `memory/` — issue→fix pairs keyed by `(part_kind, code)` (e.g., `("porthole","dimension")` →
  "porthole radius is `porthole_r`, check before adding ring");
- retrieval included in the prompt as ≤3 short examples; logged (`retrieval` trace event);
  ablation flag to disable.

---

## 5. Per-part files, parallel authoring, merge (P28)

### 5.1 Layout

```
work/
  ir.json
  assembly.py                 # mates only — owned by the assembler role
  parts/
    helmet.py                 # def build() -> Object ; uses parts_lib + ir params
    collar.py
    porthole_L.py
    …
  program.py                  # thin: imports parts/*, assembles via assembly.py, exports ASSEMBLY
```

- Each part file is independently rebuildable: `build_part(name)` loads only `parts/<name>.py`
  + `ir.json` → object. **Untouched files are not imported**, so hash stability is structural,
  not just checked (Medium's `rebuild_stability` becomes a property of the layout).
- Edit scope = "which part files were written this step" (no separate declaration needed).

### 5.2 Parallel authoring

- Phase `fittings` can spawn N part-writer subagents (one per part), each in its own sandbox
  with only its part spec + shared `ir.json` (read-only) + library.
- Subagent output: a part file + `meta` (`{mates_needed: [...]}`). The **assembler** role then
  writes `assembly.py` mates and runs the full audit.
- Merge: part files are disjoint by construction; conflict = two parts claiming the same mate id
  or contradictory dims → audit `assembly_schema_ok` + dimension issues → assembler fixes.
- Parallel budget accounting: each subagent's LLM/tool time goes in the same trace with `role`.

---

## 6. Hybrid routing with `sculpting-harness` (P29)

The "third model"/fable-style arm.

```
task spec
  → router produces routing plan:
      rigid:  helmet, collar, portholes, bolts, flanges, valve, belt buckles, hose clamps
      soft:   torso, arms, legs, canvas folds, hose (rubber)
  → parts-harness builds rigid parts (P25/P26 IR) and emits sculpt_slots.json:
      {slot: "torso_soft", bbox: [...], seam_rings: [[...]], material: "canvas",
       attach_to: ["collar","belt"], tolerance_m: 0.01}
  → sculpt-harness runs on each slot (S34 hybrid interface), returns glb + trace
  → parts-harness imports: import_sculpt_mesh(slot, glb_path, seam_rings)
      - adds mesh as a part (backend="imported"), material id set
      - seam checks: boundary loop of soft mesh ↔ seam ring distance <= tolerance;
        gap/overlap report; optional boolean union into "suit_body" for export
  → full audit: rigid checks + dims + rules + seam checks + intersections
```

Interfaces (both harnesses share these files):

| File | Producer → Consumer |
|---|---|
| `routing.json` | router → both |
| `sculpt_slots.json` | parts-harness → sculpt-harness |
| `slots/<slot>.glb` + `slots/<slot>.trace.jsonl` | sculpt-harness → parts-harness |
| `hybrid_report.json` | harness merger → report |

Seam checks: `seam_gap(slot)` = max distance from soft boundary loop to seam ring polyline;
`seam_overlap` = BVH overlap between soft mesh and rigid attach surfaces beyond tolerance.
Both are issues (`code="seam"`, severity 4).

One combined `trace.jsonl` with `harness: "parts"|"sculpt"` per event so the 2×2 matrix includes
the hybrid arm.

---

## 7. Numeric solvers and overlays (P32)

Read-only suggestion tools; agent accepts/rejects; logged.

| Tool | What it does |
|---|---|
| `solve_scale_from_silhouette(view, part?)` | uniform scale factor (or per-axis for `part`) so the rendered silhouette height/width matches the reference mask; returns `{suggested_scale: [sx,sy,sz], predicted_iou_gain}` |
| `fit_part_pose(part, target_view_masks)` | small optimization (grid/coordinate descent) over translation ±0.1 m / rotation about z ±30° maximizing mean IoU; returns candidate transform + predicted gain |
| `render_xray(view, part?)` | depth-difference + edge overlay image + `depth_l1` (AHa-3D style) |
| `section_overlay(plane)` | render section polyline over the reference cross-section (if provided) |
| `measure_between(a, b)` | already in Medium; now also returns clearance margin vs tolerance |

Rules: deterministic, time-boxed (≤ 5 s), proposals go through the normal audit; no auto-apply.

---

## 8. Benchmark adapters (P30)

Interface: `load(task) -> TaskSpec` (`spec, expected_parts, dims, refs, budgets`),
`grade(run_dir) -> {metrics, passed, rubric?}`.

| Benchmark | Focus | Adapter duty |
|---|---|---|
| MechBench-36 / P3D-Bench | hard-surface assembly judged quality (Procedura) | task loader; assembly judge wrapper |
| Text2CAD-Bench | text→parametric CAD levels L1–L4 | manifest/dims from benchmark item; grader via its protocol |
| 3DCodeEdit | instruction-guided edits over Blender programs | load 108 programs + edit instructions; check edit survival (untouched-part hashes), success checklist |
| BlenderArena | professional-pipeline stage tasks | task loader + deliverable evaluator hooks (public parts) |
| BlenderWorld | realistic 3D creation with rubrics | loader + rubric grader |
| CADFusion / RA-CAD benchmark | CAD generation+editing | loader for its tasks |

All adapters live in `adapters/<name>.py`, are optional, and are pinned by version.

---

## 9. 2×2 matrix, ablations, statistics (P31)

- **2×2**: {Opus-5.6, Astra} × {parts-harness, sculpt-harness} on `diving_suit` tasks, same
  budgets/camera rig → separates method effect from model effect.
- **Ablations for this harness**: mates on/off, dimension assertions on/off, audit-on-finish
  only (not per step), critic on/off, part library on/off, edit-scope/rebuild gate on/off,
  typed API vs raw bpy, `bpy` vs `cadquery` backend, IR rules on/off, parallel subagents on/off.
- Statistics per cell: mean ± CI over seeds; primary question = time-bucket decomposition.
- Frozen config hash stored with each results row.

Reference metrics: `audit_pass_at_finish`, `iterations_to_first_pass`, `dims_pass_rate`,
`mate_residual_max`, `intersection_pairs`, `rebuild_stability`, `time_to_first_pass`,
`minutes_by_bucket{llm,tool,render,verify}`, `blender_startup_ms`, `tokens`, `part_count`.

---

## 10. Hardening and operations (P33)

- **Error taxonomy** (normalized in `result.json`): `syntax`, `name`, `attribute`, `type`,
  `bpy_runtime`, `occt_error`, `timeout`, `shape_invalid`, `tool_validation`, `llm_tool_format`.
  Retry policy: syntax/name/attribute/type → agent gets the traceback; runtime/timeout → one retry
  with a note; `shape_invalid` → treat as audit issue (need geometry change).
- **Replay / reproducibility**: `parts-harness replay run_dir` re-runs `final_program.py` in a
  fresh Blender and verifies per-part hashes and audit JSON equal to the stored ones.
- **Determinism**: library constructors pure (segments fixed; no randomness); tessellation
  tolerance pinned; hash rounding pinned.
- **Sandbox**: as MVP (factory-startup, path sandbox, static lint) + interpreter-level import
  allowlist for the cadquery backend; per-run wall-clock kill; `/tmp` only.
- **CI**: unit tests for assembly/mates/dims/interpenetration, golden dry-run end-to-end,
  cadquery backend smoke test (skip if not installed).
- **Config**: all flags in `config.yaml`; config hash recorded.

---

## 11. Observability dashboard (P34)

Generated statically from trace (no server required): `dashboard.html` (or `dashboard.md` + PNGs):

- timeline of events (phase / role / tool) with durations;
- **per-part failure heatmap**: parts × failure codes over steps;
- per-part and per-phase time table;
- audit history (pass/fail) sparkline;
- costs: tokens, LLM calls, Blender seconds, solver seconds, critic seconds;
- current `issues` graph (open/resolved/wontfix).

---

## 12. Data model additions

```jsonc
// run_state.json v1.0 additions
{
  "backend": "bpy|cadquery|hybrid",
  "ir": {"path": "work/ir.json", "hash": "…", "param_edits": 12, "rule_failures": 0},
  "parts_layout": {"per_part_files": true, "files": {"helmet": "parts/helmet.py", "…": "…"}},
  "parallel": {"subagents": [{"role":"part_writer","part":"helmet","tokens":..,"minutes":..}]},
  "solvers": [{"id":"sv1","tool":"solve_scale_from_silhouette","accepted":true,"predicted":0.03,"realized":0.02}],
  "hybrid": {"enabled": false, "routing": "routing.json", "slots": [], "seam_checks": []},
  "retrieval": {"enabled": true, "hits": 2}
}
```

Trace additions: `role`, `harness`, `param_edit`, `rule_check`, `solver_call`, `solver_decision`,
`ir_change`, `part_build` (per-part exec time), `seam_check`, `parallel_spawn`, `retrieval`,
`ablation_flag`.

---

## 13. Loop (full)

```
router (if hybrid) → routing.json
Planner → plan.md + initial ir.json draft (parts, params, mates, order, rules)
for phase in [shell, fittings, hoses, detail]:
    if phase allows parallel:
        spawn part_writer subagents (one per part file, read-only ir.json)
        assembler writes assembly.py mates
    else:
        Modeler edits ir.json → part files → assembly.py
    run_program → audit → issues queue
    repeat: pick next_issue → edit (ir/param/part code) → run → audit
    critic → issues; solver proposals → accept/reject → audit
    Reviewer: phase pass? advance : continue within budget
final: full audit (all rules, dims, mates, intersections, seams) → critic → finish
export: scene.blend / scene.glb / per-part STEP (cadquery) / final_program.py / ir.json
write report.md + dashboard + results row
```

---

## 14. Evaluation questions

1. Where did the 14 minutes go? time buckets by harness × model (same as sculpt doc).
2. Does an explicit assembly graph + mates reduce iterations to first pass vs free bpy code?
3. Do dimension assertions change final dimension error and iteration count?
4. Does per-part file layout preserve untouched parts (hash stability) and speed local edits?
5. Is `cadquery` backend worth it (edges sharpness/STEP) vs quality/time?
6. Do solver proposals improve `dimension_error_per_minute` / IoU per minute?
7. Does parallel authoring pay off under fixed wall clock?
8. Hybrid routing vs pure parts vs pure sculpt on the diving suit.
9. Does the typed API / IR reduce program length and error rate (vs raw bpy)?

---

## 15. Non-goals

- No general-purpose CAD GUI; no interactive editing latency requirements.
- No fabrication guarantees (printability/structural analysis out of scope).
- No dataset redistribution; benchmark adapters bring their own data licensing.

---

## 16. Concepts introduced at this level

**P25–P34** (see `concepts-introduction.md`):

| ID | Concept |
|---|---|
| P25 | CAD kernel backend (CadQuery/build123d) + STEP export + solid validity; per-part backend mix |
| P26 | CAD-IR: typed params (unit, range), ordered ops, deps DAG, verification rules, IR conformance |
| P27 | Library learning (abstraction discovery validated by re-runs) + retrieval memory |
| P28 | Per-part files (`parts/<id>.py`), parallel part subagents, assembler role, merge/conflict rules |
| P29 | Hybrid routing with `sculpting-harness` (routing.json → sculpt_slots.json → glb → seam checks) |
| P30 | Benchmark adapters (MechBench-36/P3D-Bench, Text2CAD-Bench, 3DCodeEdit, BlenderArena, BlenderWorld) |
| P31 | 2×2 model×harness matrix + feature ablations |
| P32 | Numeric solvers (scale/pose fit) + X-ray / section overlays with accept-reject logging |
| P33 | Hardening: error taxonomy, replay + hash verification, determinism, sandbox, CI |
| P34 | Dashboard: timeline, per-part failure heatmap, per-part time, cost |

---

## 17. Build order

1. P25 cadquery backend + P33 replay/hash tooling (backend first: everything else is measured on it).
2. P26 CAD-IR + rules (depends on dims/selectors from Medium).
3. P28 per-part files + parallel authoring.
4. P32 solvers + overlays.
5. P29 hybrid (needs sculpt Complete S34 interface).
6. P27 library learning + retrieval (needs eval corpus).
7. P30–P31 adapters + matrix.
8. P34 dashboard; P33 hardening throughout.

## 18. Risks

- OCCT/CadQuery install matrix is fragile → containerize the cadquery backend, feature-flag it.
- IR ↔ code drift: enforce `ir_conformance`; IR is source of truth for params, code is source of
  truth for geometry; on conflict, fail the run with a clear issue.
- Parallel subagents multiply token cost → budget per subagent, kill switch, ablation flag.
- Hybrid seam geometry is the hardest code → ship rigid-only and sculpt-only arms first; hybrid last.
- Benchmark adapters rot → isolated, pinned, optional.
