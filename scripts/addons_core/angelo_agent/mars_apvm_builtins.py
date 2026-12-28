# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""APVM-Lite Mars-Shot builtins & VM execution facade (NO_NUMPY_OK; zero bpy).

Single-source adapter wiring MARS-07 (FORGE-JIT kernels & bytecode VM), MARS-01
(CHRONOS parallel DAG), MARS-08 (HYBRID-SOLID), MARS-09 (SILVA-GPU groves/vines),
MARS-10 (DIFF-LOOKDEV auto_camera/fit_mat), and MARS-13 (GRAMMAR-VAULT search/use)
into APVM-Lite scripts. Strictly flag-gated via ``perf_flags`` (zero overhead OFF).
"""

import ast, copy, os, threading
from . import perf_flags

_MESH_KW = frozenset("alias at rot rot_deg scale mat shade uvs uv parent collection base_color smooth_angle_deg".split())
_MARS_BUILDER_BUILTINS = frozenset(
    "gear lathe arch tube loft stair radial_tile heightfield parametric solid grove vine auto_camera fit_mat vault_use "
    "adjoint_match nrc_cache surfel_proxy nanite_lod jit_surface retopo_quad diff_drape world_compile".split()
)
_PARALLEL_TRIGGER_CALLS = frozenset("gear_mesh lathe_mesh arch_mesh tube_mesh loft_mesh stair_mesh radial_tile_mesh heightfield_mesh parametric_mesh".split())
_VAULT_LOCK, _VAULT_CACHE = threading.RLock(), {}


def _quiet_env(environ):
    """Clone ``environ`` with trace telemetry muted so APVM emits one canonical trace line."""
    return {**(os.environ if environ is None else environ), "ANGELO_TRACE_TELEMETRY": "0"}

def _split_mesh_kw(kw):
    mesh_kw, kernel_kw = {}, {}
    for k, v in kw.items():
        if k in _MESH_KW: mesh_kw["uvs" if k == "uv" else k] = v
        else: kernel_kw[k] = v
    return mesh_kw, kernel_kw

def _rewrite_refs(val, alias_map, depth=0):
    if depth > 4: return val
    if isinstance(val, str): return alias_map.get(val, val) if val.startswith("$") else val
    if isinstance(val, list): return [_rewrite_refs(x, alias_map, depth + 1) for x in val]
    if isinstance(val, dict):
        return {k: (v if k == "alias" else _rewrite_refs(v, alias_map, depth + 1)) for k, v in val.items()}
    return val

def _emit_ops_into_builder(builder, ops):
    """Emit pre-compiled ops onto ``builder`` with collision-free aliases and names."""
    alias_map, created = {}, []
    for raw_op in ops:
        op = copy.deepcopy(raw_op)
        kind, tgt = op["kind"], op.get("target")
        if isinstance(tgt, str) and tgt in alias_map: tgt = alias_map[tgt]
        params = _rewrite_refs(op.get("parameters") or {}, alias_map)
        raw_al = params.get("alias")
        if isinstance(raw_al, str) and raw_al.strip():
            old_al = raw_al.strip().lstrip("$")
            if old_al in builder._used:
                new_al = builder._alloc_alias(old_al); alias_map[f"${old_al}"] = f"${new_al}"; params["alias"] = new_al
            else: builder._used.add(old_al); new_al = old_al
            nkey = "object_name" if kind == "treegen_studio" else ("name" if "name" in params else None)
            if nkey and isinstance(params.get(nkey), str) and params[nkey].strip():
                raw_nm = params[nkey].strip()
                if raw_nm in builder._used_names: params[nkey] = builder._alloc_name(raw_nm, new_al)
                else: builder._used_names.add(raw_nm)
            created.append((new_al, str(params.get(nkey) or new_al)))
        builder.emit(kind, tgt, params)
    return created

def _get_vault(environ):
    from . import mars_grammar_vault as _mgv
    explicit = str((os.environ if environ is None else environ).get("ANGELO_VAULT_DB") or "").strip()
    db_key = explicit or (str(p) if (p := _mgv.default_vault_path()).is_file() else ":memory:")
    with _VAULT_LOCK:
        if (vault := _VAULT_CACHE.get(db_key)) is None:
            vault = _mgv.GrammarVault(
                db_path=(None if db_key == ":memory:" else db_key), seed_core=True,
                environ={"ANGELO_MARS_VAULT": "1", "ANGELO_TRACE_TELEMETRY": "0"},
            )
            _VAULT_CACHE[db_key] = vault
        return vault


def attach_mars_builtins(env, builder, environ=None):
    """Attach flag-gated Mars-Shot builtins directly into an APVM-Lite execution ``env``."""
    from . import apvm_lite
    sub_env = None

    def _sub():
        nonlocal sub_env
        if sub_env is None: sub_env = _quiet_env(environ)
        return sub_env

    # MARS-07 FORGE-JIT: native vectorized mesh kernels + 1-call builder mesh wrappers.
    if perf_flags.mars_forge_jit(environ):
        from . import apvm_mesh_kernels as _amk
        env.update(_amk.KERNEL_REGISTRY)

        def _wrap(kernel_fn, default_name):
            def _fn(*args, **kw):
                kw_name = kw.pop("name", None)
                mesh_kw, k_kw = _split_mesh_kw(kw)
                call_args = list(args)
                if kw_name is not None:
                    nm = str(kw_name)
                elif call_args and isinstance(call_args[0], str):
                    nm = call_args.pop(0)
                else:
                    nm = default_name
                verts, faces = kernel_fn(*call_args, environ=_sub(), **k_kw)
                return builder.mesh(nm, verts=verts, faces=faces, **mesh_kw)
            return _fn

        def _heightfield(*args, **kw):
            kw_name = kw.pop("name", None)
            mesh_kw, k_kw = _split_mesh_kw(kw)
            call_args = list(args)
            if kw_name is not None:
                nm = str(kw_name)
            elif call_args and isinstance(call_args[0], str) and len(call_args) == 1 and "expr" not in k_kw and any(c in call_args[0] for c in "()+-*/% "):
                nm = "Heightfield"
            elif call_args and isinstance(call_args[0], str):
                nm = call_args.pop(0)
            else:
                nm = "Heightfield"
            verts, faces = _amk.heightfield_mesh(*call_args, environ=_sub(), **k_kw)
            return builder.mesh(nm, verts=verts, faces=faces, **mesh_kw)

        def _parametric(*args, **kw):
            kw_name = kw.pop("name", None)
            mesh_kw, k_kw = _split_mesh_kw(kw)
            call_args = list(args)
            if kw_name is not None:
                nm = str(kw_name)
            elif len(call_args) == 3 and all(isinstance(a, str) for a in call_args) and not any(k in k_kw for k in ("x_expr", "y_expr", "z_expr")):
                nm = "Parametric"
            elif call_args and isinstance(call_args[0], str):
                nm = call_args.pop(0)
            else:
                nm = "Parametric"
            verts, faces = _amk.parametric_mesh(*call_args, environ=_sub(), **k_kw)
            return builder.mesh(nm, verts=verts, faces=faces, **mesh_kw)

        env.update({
            "gear": _wrap(_amk.gear_mesh, "Gear"), "lathe": _wrap(_amk.lathe_mesh, "Lathe"),
            "arch": _wrap(_amk.arch_mesh, "Arch"), "tube": _wrap(_amk.tube_mesh, "Tube"),
            "loft": _wrap(_amk.loft_mesh, "Loft"), "stair": _wrap(_amk.stair_mesh, "Stair"),
            "radial_tile": _wrap(_amk.radial_tile_mesh, "RadialTile"),
            "heightfield": _heightfield, "parametric": _parametric,
        })

    # MARS-08 HYBRID-SOLID: SolidIR primitives, smooth SDF algebra, & unified solid() builder.
    if perf_flags.mars_hybrid_solid(environ):
        from . import mars_hybrid_solid as _mhs

        def _solid(name, node=None, resolution=36, mat=None, *, padding=0.1, prefer_brep=False,
                   alias=None, at=None, rot=None, rot_deg=None, scale=None, bevel=None, shade=None):
            if node is None and isinstance(name, _mhs.SolidNode): node, name = name, "Solid"
            al, nm = builder._alloc_alias(alias or name or "solid"), builder._alloc_name(name, alias or "solid")
            is_spec = isinstance(mat, apvm_lite.MatSpec) or (isinstance(mat, str) and mat in builder._mats)
            res = _mhs.compile_hybrid_solid_to_ops(
                node, nm, resolution=int(resolution), padding=float(padding),
                mat=(None if is_spec else mat), environ=_sub(), alias=al, prefer_brep=bool(prefer_brep),
            )
            builder._used.discard(al); builder._used_names.discard(nm)
            created = _emit_ops_into_builder(builder, res["operations"])
            ref = apvm_lite.Ref(builder, *(created[0] if created else (res["alias"], res["name"])))
            if at is not None: ref.at(at)
            if rot_deg is not None: ref.rot(rot_deg, deg=True)
            elif rot is not None: ref.rot(rot)
            if scale is not None: ref.scale(scale)
            if bevel is not None: ref.bevel(**bevel) if isinstance(bevel, dict) else ref.bevel(width=bevel)
            if shade is not None: ref.shade(shade)
            if is_spec: builder._bind_mat(ref, mat)
            return ref

        env.update({
            "sdf_box": _mhs.sdf_box, "sdf_sphere": _mhs.sdf_sphere, "sdf_cyl": _mhs.sdf_cyl,
            "sdf_torus": _mhs.sdf_torus, "sdf_capsule": _mhs.sdf_capsule, "sdf_cone": _mhs.sdf_cone,
            "smooth_union": _mhs.smooth_union, "smooth_diff": _mhs.smooth_diff,
            "smooth_intersect": _mhs.smooth_intersect, "sdf_shell": _mhs.shell, "solid": _solid,
        })

    # MARS-09 SILVA-GPU: scene-aware obstacle-avoiding groves & exterior climbing vines.
    if perf_flags.mars_silva_gpu(environ):
        from . import mars_silva_gpu as _msg

        def _grove(species="English Oak", count=6, bounds=((-8.0, -8.0, 0.0), (8.0, 8.0, 0.0)), obstacles=None, **kw):
            plan = _msg.plan_scene_aware_grove(species, int(count), bounds, obstacles=obstacles, scene_target=builder.scene_target, environ=_sub(), **kw)
            return [apvm_lite.Ref(builder, al, nm) for al, nm in _emit_ops_into_builder(builder, plan["operations"])]

        def _vine(target_bbox, strands=4, **kw):
            mat_arg = kw.pop("mat", None)
            is_spec = isinstance(mat_arg, apvm_lite.MatSpec) or (isinstance(mat_arg, str) and mat_arg in builder._mats)
            res = _msg.generate_climbing_vine(target_bbox, strands=int(strands), mat=(None if is_spec else mat_arg), environ=_sub(), **kw)
            ops = copy.deepcopy(res["operations"])
            if is_spec and ops and isinstance(ops[0].get("parameters"), dict):
                ops[0]["parameters"].pop("material", None); ops[0]["parameters"].pop("base_color", None)
            created = _emit_ops_into_builder(builder, ops)
            ref = apvm_lite.Ref(builder, *(created[0] if created else (res["alias"], res["name"])))
            if is_spec: builder._bind_mat(ref, mat_arg)
            return ref

        env.update({"grove": _grove, "vine": _vine})

    # MARS-10 DIFF-LOOKDEV: analytic rule-of-thirds auto_camera() & Principled BRDF fit_mat().
    if perf_flags.mars_diff_lookdev(environ):
        from . import mars_diff_lookdev as _mdl

        def _auto_camera(name="Camera", subject_bbox=None, rule="THIRDS", *, aspect=16.0 / 9.0, lens_mm=50.0,
                         headroom=0.12, fill=0.62, azimuth_deg=20.0, elevation_deg=12.0, sensor_width_mm=36.0, alias=None, **settings):
            if subject_bbox is None and isinstance(name, (dict, list, tuple)): subject_bbox, name = name, "Camera"
            sol = _mdl.solve_camera_composition(subject_bbox, rule=rule, aspect=aspect, lens_mm=lens_mm, headroom=headroom,
                                                fill=fill, azimuth_deg=azimuth_deg, elevation_deg=elevation_deg, sensor_width_mm=sensor_width_mm, environ=_sub())
            return builder.camera(name=str(name), at=sol["location"], look_at=sol["look_at"], lens=sol["lens"], alias=alias, **settings)

        def _fit_mat(name, rgb_or_img, target=None, *, material_hint=None, **extra):
            p = _mdl.fit_principled_material(rgb_or_img, material_hint=material_hint, environ=_sub()).get("params") or {}
            return builder.mat(str(name), target=target, color=p.get("Base Color", (0.5, 0.5, 0.5, 1.0)),
                               rough=p.get("Roughness", 0.45), metal=p.get("Metallic", 0.0), ior=p.get("IOR", 1.45),
                               specular=p.get("Specular IOR Level", 0.5), coat=p.get("Coat Weight", 0.0), **extra)

        env.update({"auto_camera": _auto_camera, "fit_mat": _fit_mat})

    # MARS-13 GRAMMAR-VAULT: read-only vault_search() & verified parametric vault_use().
    if perf_flags.mars_vault(environ):
        def _vault_search(query, limit=6, domain=None):
            return _get_vault(environ).search_macros(str(query), domain=domain, limit=min(16, max(1, int(limit))))

        def _vault_use(macro_name, /, **params):
            inst = _get_vault(environ).instantiate_macro(str(macro_name), compile_ops=True, optimize=False, environ=_sub(), **params)
            refs = [apvm_lite.Ref(builder, al, nm) for al, nm in _emit_ops_into_builder(builder, inst["operations"])]
            return refs[0] if len(refs) == 1 else refs

        env.update({"vault_search": _vault_search, "vault_use": _vault_use})

    # JUPITER-01..09 experimental APVM builtins (individually flag-gated via ANGELO_JUPITER_*).
    from . import jupiter_apvm_builtins as _jab
    _jab.attach_jupiter_builtins(env, builder, environ=environ)


def run_forge_vm(tree, builder, env, *, max_steps, max_seconds, max_depth, environ=None):
    """Execute validated APVM AST via CHRONOS parallel DAG (when profitable) or FORGE-JIT bytecode VM."""
    from . import apvm_bytecode
    vm_env = _quiet_env(environ); vm_env["ANGELO_MARS_FORGE_JIT"] = "1"
    if perf_flags.mars_chronos(environ) and len(tree.body) >= 4:
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        if (names & _PARALLEL_TRIGGER_CALLS) and not (names & _MARS_BUILDER_BUILTINS):
            from . import apvm_stream
            if apvm_stream.analyze_statement_dag(tree)["max_parallelism"] > 1:
                res = apvm_stream.execute_parallel_dag(tree, use_bytecode=True, environ=vm_env, scene_handle=builder.scene_target)
                builder.ops, builder.post = list(res["ops"]), dict(res["post"])
                return res["vm_steps"], res["mode"]
    res = apvm_bytecode.run_bytecode_vm(
        tree, env, max_steps=max_steps, max_seconds=max_seconds, max_depth=max_depth, validate=False, environ=vm_env,
    )
    return res["vm_steps"], res["mode"]
