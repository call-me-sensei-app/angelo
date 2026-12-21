# Parts Harness — Concept Introduction Matrix

Every concept in `parts-harness`, numbered, with **the level where it is introduced**.
"Introduced" = first level at which the concept is **required**. Levels: **MVP**
(`design/01-mvp.md`) → **Medium** (`design/02-medium.md`) → **Complete** (`design/03-complete.md`).

## Level definitions

| Level | One-liner |
|---|---|
| **MVP** | One task, one agent writes a Blender program, execute → check → fix → finish, trace + report. |
| **Medium** | Assembly graph + typed mates, part library, dimension assertions, connectivity/interpenetration, rebuild stability, audit → issue ledger, critic, checkpoints, phases, small eval. |
| **Complete** | CAD kernel backend, CAD-IR, library learning, per-part parallel authoring, solvers, hybrid with sculpt, benchmark adapters, 2×2 matrix, dashboard, hardening. |

---

## Matrix

### MVP — introduced in `01-mvp.md`

| ID | Concept | What it is | Why here (not later/earlier) | Depends on |
|---|---|---|---|---|
| P1 | Sandboxed headless Blender program executor | Fresh `blender --background --factory-startup` process per `run_program`; imports `program.py`, calls `build()`, dumps `result.json` | The only way to turn "shape as code" into an observable artifact; fresh process = crash isolation + reproducibility | — |
| P2 | Task manifest with expected part list | `task.json`: `spec`, `expected_parts`, optional refs/`target_size_m`, budgets | The part-name contract is the first machine-checkable requirement | — |
| P3 | Program-as-artifact + snapshot history | `programs/NNNN.py` per `write_program`; `programs/index.json` (sha1, chars, syntax_ok, run outcome) | Program is the single source of truth; snapshots make edits diffable and rollback possible later without changing the API | P1 |
| P4 | Build protocol | `build() -> dict[str, bpy.types.Object]`; names must match `expected_parts` | Gives the harness a fixed interface to inspect geometry | P1, P2 |
| P5 | Compile/exec check + structured error capture | `ast.parse` before writing; `result.json` with `ok`, `error.type`, traceback, duration | Agent needs fast, structured failure text to repair; Blender traceback is noisy | P4 |
| P6 | Basic per-part geometry checks | manifold, watertight, signed volume > 0, finite transform, bbox | Defines "a valid solid part"; needed for any finish gate | P4 |
| P7 | Part presence check | `missing` / `extra` vs `expected_parts` | Cheap, exact gate; catches forgetting a part or naming mistakes | P2, P4 |
| P8 | Render rig v1 (`clay` + `silhouette`) | Same 4 ortho views as sculpt harness | Agent must see the object; needed for any visual critique | P1 |
| P9 | JSONL trace v1 + snapshot index | Events (`run_start`, `llm_call`, `tool_call`, `check`, `render`, `finish`, `run_end`) with timings | "Where did the minutes go" needs the trace from run #1 | — |
| P10 | Budgets + `finish` gate + report | `max_steps`, `max_minutes`, `max_runtime_s`, `max_program_chars`; `finish` fails while checks fail; `report.md` | Without a stop rule and a finish gate, the loop has no semantics | P5, P6 |

### Medium — introduced in `02-medium.md`

| ID | Concept | What it is | Why here (not earlier/later) | Depends on |
|---|---|---|---|---|
| P11 | Assembly graph data model | Program exports `ASSEMBLY` = `{root, parts: {id: {material, params}}, mates: [...]}`; schema validated | MVP is a flat dict; positions/relations need a graph once more than one part exists | P4 |
| P12 | Typed mates + placement helpers + residual check | Mate kinds `coaxial/planar/distance/angle/parent`; `parts_lib/mates.py` computes transforms; harness verifies residuals to tolerance | Placement should be solved from constraints, not guessed coordinates (Procedura); needs P11 | P11 |
| P13 | Part library | `parts_lib/parts.py`: `sphere_shell, cylinder, ring, flange, bolt, porthole, tube, torus, box, cone` | Removes repetitive primitive boilerplate; needed to spend tokens on design | P1 |
| P14 | Dimension assertions | `dimensions.json` (`selector`: value ± tol); selectors `<part>.bbox_x/y/z/max_dim/height/diameter/volume`, `assembly.*` | Turns "looks right sized" into an exact check; needs per-part measurements (P6) | P6 |
| P15 | Connectivity check | Mate graph = single connected component from `root`; geometric contact within `contact_tol` | Catches floating parts; needs P11/P12 | P11, P12 |
| P16 | Interpenetration check | BVH overlap per part pair, minus pairs with an allowed contact mate | Catches parts passing through each other (classic "primitives without booleans" failure) | P11 |
| P17 | Rebuild stability / source preservation | Per-part `state_hash`; `set_edit_scope([...])`; parts outside scope must keep identical hash | The parts approach's key claim ("easy to edit one part"); needs per-part hashes | P3, P4 |
| P18 | Structured `audit()` + issue queue | All checks in one JSON `{ok, passed, failed:[{code, part, severity, message}], issue_ids}`; `next_issue()` | MVP separates `check`/dims; Medium needs one prioritized failure list | P6, P14, P15, P16 |
| P19 | Issue ledger | `issues.jsonl` durable; resolve/wontfix with reason; auto-resolve on re-audit | Prevents re-thinking the same failure and makes `finish` meaningful | P18 |
| P20 | Critic subagent | Structured JSON critique from renders + audit summary → issues with evidence | Needs renders (P8) and audit (P18); catches non-checkable flaws (looks wrong vs spec) | P8, P18 |
| P21 | Measurement tools | `measure`, `distance` (BVH), `section` (slice), `report_dims` | Gives the agent numeric answers instead of pixel guesses; cheap once checks exist | P14 |
| P22 | Checkpoints / rollback / resume | `rollback(snapshot_id)`; `--resume` from `run_state.json` | Needs snapshots (P3) + state (P18/19); prevents dead ends | P3, P19 |
| P23 | Phase budgets | `phases`: shell → fittings → hoses → detail, each with parts + minutes + steps | MVP's single budget lets the agent polish a helmet forever; needs audit per phase | P10, P18 |
| P24 | Typed modeling API | `PartBuilder` (auto-register parts/mates, names vs expected, units); thin layer over P13 | Only worth it when the assembly/mate schema exists | P11, P12, P13 |

### Complete — introduced in `03-complete.md`

| ID | Concept | What it is | Why now (not earlier) | Depends on |
|---|---|---|---|---|
| P25 | CAD kernel backend | CadQuery/build123d backend; tessellate → same checks; `Shape.isValid()`; per-part STEP export; per-part backend mix | Only meaningful once bpy baseline exists to compare quality/time; enables exact booleans + STEP deliverable | P4, P18 |
| P26 | CAD-IR | `ir.json`: typed params (unit, range), ordered parts, deps DAG, rules (expressions), conformance check | Needs dims/selectors (P14) + mates (P12) as its vocabulary | P11, P12, P14 |
| P27 | Library learning + retrieval memory | Offline abstraction discovery over accepted programs (validated by re-runs: hashes unchanged, program shorter); issue→fix retrieval | Needs a corpus from Medium-level eval runs and the library format (P13) | P13, P18 |
| P28 | Per-part files + parallel authoring | `parts/<id>.py`; untouched files not imported → structural hash stability; part-writer subagents; assembler role writes mates | Needs the assembly schema (P11/P12) and edit-scope (P17); parallel only pays with phases (P23) | P11, P12, P17, P23 |
| P29 | Hybrid routing with `sculpting-harness` | `routing.json` → `sculpt_slots.json` → `slots/*.glb` → import + seam checks | Needs sculpt harness Complete S34 interface and both harnesses stable | P11, P25 |
| P30 | Benchmark adapters | `load(task)` / `grade(run_dir)` for MechBench-36/P3D-Bench, Text2CAD-Bench, 3DCodeEdit, BlenderArena, BlenderWorld | Needs frozen task/result interfaces and report formats | P18 |
| P31 | 2×2 matrix + ablations | {Opus-5.6, Astra} × {parts, sculpt}; toggles for mates, dims, critic, library, scope gate, backend, IR, parallel | Needs all flags/config and adapters | P30 |
| P32 | Numeric solvers + overlays | `solve_scale_from_silhouette`, `fit_part_pose`, `render_xray`, `section_overlay`, clearance margins; accept/reject logged | Add-ons on top of stable audit; not needed to prove the loop | P14, P21 |
| P33 | Hardening | Error taxonomy (syntax/name/type/bpy_runtime/occt/timeout/shape_invalid), retry policy, `replay` with hash verification, sandbox, CI | Formalized once the surface stops changing | all |
| P34 | Dashboard | Static `dashboard.html`: timeline, per-part failure heatmap, per-part time, cost | Needs trace fields from all levels | P9, P18 |

---

## Quick "introduced at" lookup

| Level | Concept IDs |
|---|---|
| **MVP** | P1 P2 P3 P4 P5 P6 P7 P8 P9 P10 |
| **Medium** | P11 P12 P13 P14 P15 P16 P17 P18 P19 P20 P21 P22 P23 P24 |
| **Complete** | P25 P26 P27 P28 P29 P30 P31 P32 P33 P34 |

## Why the ordering is what it is (rules of thumb)

1. **Contract first** — the `build()` dict and expected part names (P2/P4/P7) exist before any
   check; every later check is expressed over that contract.
2. **Deterministic checks before visual ones** — audit (P18) and dims (P14) precede the critic
   (P20); the critic only sees what checks cannot see.
3. **Relations before quantities** — assembly graph + mates (P11/P12) before dims (P14) and
   connectivity (P15), because mates define what "connected" means.
4. **Editability is a structural property** — hash stability (P17) before per-part files (P28);
   the latter turns the former from a check into a consequence of layout.
5. **Backend/IR (P25/P26) come late** — they replace/extend the baseline and must be measured
   against it.
6. **Adapters/matrix (P30/P31) last** — most perishable; need a frozen harness interface.
7. **Trace (P9) is MVP** — every budget/diagnostic answer is computed from traces, never retrofitted.
