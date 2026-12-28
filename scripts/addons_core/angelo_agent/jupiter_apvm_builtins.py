# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""APVM-Lite Jupitershot builtins adapter (JUPITER-01..10; NO_NUMPY_OK; zero bpy).

Flag-gated via ``perf_flags.jupiter_*`` so disabling any lane leaves APVM-Lite
untouched with zero overhead. Every builtin emits standard Angelo operations.
"""

import os

from . import perf_flags

_JUPITER_BUILDER_BUILTINS = frozenset(
    "adjoint_match nrc_cache surfel_proxy nanite_lod jit_surface retopo_quad diff_drape world_compile".split()
)


def _quiet_env(environ):
    return {**(os.environ if environ is None else environ), "ANGELO_TRACE_TELEMETRY": "0"}


def _py_list(val):
    return val.tolist() if hasattr(val, "tolist") else val


def attach_jupiter_builtins(env, builder, environ=None):
    """Attach flag-gated Jupitershot builtins into an APVM-Lite execution ``env``."""
    from . import apvm_lite, mars_apvm_builtins as _mab
    sub_env = None

    def _sub():
        nonlocal sub_env
        if sub_env is None:
            sub_env = _quiet_env(environ)
        return sub_env

    # JUPITER-01 PHOTON-ADJOINT: solve Principled PBR + lighting from a target RGB/PNG.
    if perf_flags.jupiter_photon_adjoint(environ):
        def _adjoint_match(name, target_rgb_or_png, *, gbuf=None, target=None, steps=40, lr=0.06, **extra):
            from . import jupiter_photon_adjoint as _jpa
            gb = gbuf if gbuf is not None else _jpa.synthesize_sphere_gbuffer(res=24)
            sol = _jpa.solve_adjoint_lookdev(gb, target_rgb_or_png, steps=int(steps), lr=float(lr), environ=_sub())
            pd = sol.get("params_dict") or {}
            alb = pd.get("albedo") or (0.5, 0.5, 0.5)
            return builder.mat(
                str(name), target=target,
                color=(float(alb[0]), float(alb[1]), float(alb[2]), 1.0),
                rough=float(pd.get("roughness", 0.45)),
                metal=float(pd.get("metallic", 0.0)),
                specular=float(pd.get("specular_ior_level", 0.5)),
                **extra,
            )
        env["adjoint_match"] = _adjoint_match

    # JUPITER-02 NEURAL-RADIANCE-CACHE: quick online GI cache query helper.
    if perf_flags.jupiter_nrc(environ):
        def _nrc_cache(samples, query_points, *, train_steps=25):
            from . import jupiter_radiance_cache as _jrc
            res = dict(_jrc.cache_scene_preview_gi(samples, query_points, train_steps=int(train_steps), environ=_sub()))
            if "predicted_rgb" in res:
                res["predicted_rgb"] = _py_list(res["predicted_rgb"])
            return res
        env["nrc_cache"] = _nrc_cache

    # JUPITER-03 GAUSSIAN-HYBRID-PROXY: mesh -> relightable surfels -> optional LOD/reconstruct.
    if perf_flags.jupiter_gaussian_proxy(environ):
        def _surfel_proxy(name, verts, tris, *, target_surfels=1024, reconstruct_res=20, **kw):
            from . import jupiter_gaussian_proxy as _jgp
            mesh_kw, _ = _mab._split_mesh_kw(kw)
            cloud = _jgp.compile_mesh_to_surfels(verts, tris, target_surfels=int(target_surfels), environ=_sub())
            rec = _jgp.reconstruct_mesh_from_surfels(cloud, resolution=int(reconstruct_res), environ=_sub())
            return builder.mesh(str(name), verts=_py_list(rec["verts"]), faces=_py_list(rec["tris"]), **mesh_kw)
        env["surfel_proxy"] = _surfel_proxy

    # JUPITER-04 NANITE-DAG-CORE: crack-free screen-error virtualized LOD mesh cut.
    if perf_flags.jupiter_nanite_dag(environ):
        def _nanite_lod(name, verts, tris, cam_pos=(0.0, -5.0, 2.0), cam_look_at=(0.0, 0.0, 0.0), *, pixel_error=1.5, max_cluster_tris=128, **kw):
            from . import jupiter_nanite_dag as _jnd
            mesh_kw, _ = _mab._split_mesh_kw(kw)
            with _jnd.build_nanite_dag(verts, tris, max_cluster_tris=int(max_cluster_tris), environ=_sub()) as dag:
                cut = dag.select_view_cut(cam_pos, cam_look_at, pixel_error_threshold=float(pixel_error))
            return builder.mesh(str(name), verts=_py_list(cut["verts"]), faces=_py_list(cut["tris"]), **mesh_kw)
        env["nanite_lod"] = _nanite_lod

    # JUPITER-05 NVRTC-METAL-GEOM-JIT: live Metal MSL / NVRTC CUDA / SIMD fused-SSA surface.
    if perf_flags.jupiter_geom_jit(environ):
        def _jit_surface(name, x_expr, y_expr, z_expr, *, nu=48, nv=48, u_range=(0.0, 6.2831853), v_range=(0.0, 3.14159265), backend="AUTO", **kw):
            from . import jupiter_geom_jit as _jgj
            mesh_kw, _ = _mab._split_mesh_kw(kw)
            res = _jgj.jit_parametric_surface(
                str(x_expr), str(y_expr), str(z_expr),
                nu=int(nu), nv=int(nv), u_range=u_range, v_range=v_range, backend=backend, environ=_sub(),
            )
            return builder.mesh(str(name), verts=_py_list(res["verts"]), faces=_py_list(res["faces"]), **mesh_kw)
        env["jit_surface"] = _jit_surface

    # JUPITER-06 NEURAL-QUAD-RETOPO: 4-RoSy field-aligned all-quad retopo + ABF++ UVs.
    if perf_flags.jupiter_quad_retopo(environ):
        def _retopo_quad(name, verts, tris, *, target_edge_len=0.25, crease_angle_deg=35.0, smooth_iters=6, unwrap_uv=True, **kw):
            from . import jupiter_quad_retopo as _jqr
            mesh_kw, _ = _mab._split_mesh_kw(kw)
            if unwrap_uv:
                res = _jqr.retopo_and_unwrap(
                    verts, tris, target_edge_len=float(target_edge_len),
                    crease_angle_deg=float(crease_angle_deg), smooth_iters=int(smooth_iters), environ=_sub(),
                )
                mesh_kw.setdefault("uvs", _py_list(res.get("uvs")))
            else:
                res = _jqr.retopologize_to_quads(
                    verts, tris, target_edge_len=float(target_edge_len),
                    crease_angle_deg=float(crease_angle_deg), smooth_iters=int(smooth_iters), environ=_sub(),
                )
            return builder.mesh(str(name), verts=_py_list(res["verts"]), faces=_py_list(res["quads"]), **mesh_kw)
        env["retopo_quad"] = _retopo_quad

    # JUPITER-07 DIFF-XPBD-ENGINEERING: differentiable cloth drape builder.
    if perf_flags.jupiter_diff_xpbd(environ):
        def _diff_drape(name="DrapeCloth", *, nx=7, ny=7, size=1.0, z0=1.2, pin_mode="TOP_CORNERS", compliance=1e-4, floor_z=0.0, substeps=8, **kw):
            from . import jupiter_diff_xpbd as _jdx
            mesh_kw, _ = _mab._split_mesh_kw(kw)
            grid = _jdx.build_cloth_grid(nx=int(nx), ny=int(ny), size=float(size), z0=float(z0), pin_mode=str(pin_mode))
            sim = _jdx.eval_diff_xpbd(
                grid["init_pos"], grid["inv_mass"], grid["edges"], grid["rest_lengths"],
                compliance=float(compliance), floor_z=float(floor_z), substeps=int(substeps), environ=_sub(),
            )
            return builder.mesh(str(name), verts=_py_list(sim["final_pos"]), faces=_py_list(grid["faces"]), **mesh_kw)
        env["diff_drape"] = _diff_drape

    # JUPITER-09 WORLD-MODEL-TO-APVM: point cloud -> segmented parametric editable scene ops.
    if perf_flags.jupiter_world_apvm(environ):
        def _world_compile(points_or_path, *, colors_rgb=None, scene_name="WorldCapture", tolerance=0.08, cluster_eps=0.35, min_cluster_pts=12, add_ground=True):
            from . import jupiter_world_to_apvm as _jwa
            pts, cols = points_or_path, colors_rgb
            if isinstance(points_or_path, str):
                loaded = _jwa.load_pointcloud_ply_xyz(points_or_path)
                pts, cols = loaded["points"], loaded.get("colors")
            res = _jwa.compile_world_to_apvm(
                pts, colors_rgb=cols, scene_name=str(scene_name), tolerance=float(tolerance),
                cluster_eps=float(cluster_eps), min_cluster_pts=int(min_cluster_pts),
                add_ground=bool(add_ground), environ=_sub(),
            )
            created = _mab._emit_ops_into_builder(builder, res.get("operations") or [])
            return [apvm_lite.Ref(builder, al, nm) for al, nm in created]
        env["world_compile"] = _world_compile
