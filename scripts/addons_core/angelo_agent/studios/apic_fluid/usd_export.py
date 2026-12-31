# SPDX-FileCopyrightText: 2026 espresso-pour-sim contributors (MIT reference math)
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Animated USD (.usdc) mesh sequence exporter/importer & physically grounded liquid/bubble/steam lookdev."""

import os
from pathlib import Path
import re
import numpy as np

from .presets import resolve_liquid_preset


def sanitize_usd_prim_path(prim_path, fallback="Liquid"):
    """Ensure a valid USD Sdf.Path identifier (letters/digits/underscores, no leading digit)."""
    raw = str(prim_path or "").strip()
    parts = [p for p in raw.split("/") if p]
    if not parts:
        parts = [fallback]
    clean = []
    for seg in parts:
        s = re.sub(r"[^A-Za-z0-9_]", "_", seg)
        if not s or s[0].isdigit():
            s = f"_{s}" if s else fallback
        clean.append(s)
    return "/" + "/".join(clean)


def write_animated_mesh_usdc(out_path, frames_data, *, prim_path="/Liquid", fps=24.0, frame_start=1):
    """Atomically write a time-sampled binary USD (.usdc) mesh sequence with standard velocities & vertex primvars."""
    try:
        from pxr import Gf, Sdf, Usd, UsdGeom, Vt
    except ImportError:
        return None

    fpath = Path(out_path)
    fpath.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = fpath.with_name(f".{fpath.name}.{os.getpid()}.tmp.usdc")
    if tmp_path.exists():
        try:
            tmp_path.unlink()
        except OSError:
            pass

    safe_prim = sanitize_usd_prim_path(prim_path, fallback="Liquid")
    try:
        stage = Usd.Stage.CreateNew(str(tmp_path))
        UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
        UsdGeom.SetStageMetersPerUnit(stage, 1.0)
        stage.SetFramesPerSecond(float(fps))
        stage.SetTimeCodesPerSecond(float(fps))
        f0 = int(frame_start)
        f1 = f0 + max(0, len(frames_data) - 1)
        stage.SetStartTimeCode(float(f0))
        stage.SetEndTimeCode(float(f1))

        mesh = UsdGeom.Mesh.Define(stage, safe_prim)
        mesh.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
        pts_attr = mesh.CreatePointsAttr()
        fvc_attr = mesh.CreateFaceVertexCountsAttr()
        fvi_attr = mesh.CreateFaceVertexIndicesAttr()
        ext_attr = mesh.CreateExtentAttr()
        pv_api = UsdGeom.PrimvarsAPI(mesh)

        # Discover float & int primvars + standard PointBased velocities (for native Cycles motion blur!).
        float_keys = ("age", "pool", "pour", "fresh", "rad", "tone", "dark")
        int_keys = ("part",)
        pv_attrs = {}
        vel_attr = None
        sample0 = next((fr for fr in frames_data if len(fr.get("verts", ())) > 0), None)
        if sample0 is not None:
            for k in float_keys:
                if k in sample0:
                    pv_attrs[k] = ("f", pv_api.CreatePrimvar(k, Sdf.ValueTypeNames.FloatArray, UsdGeom.Tokens.vertex))
            for k in int_keys:
                if k in sample0:
                    pv_attrs[k] = ("i", pv_api.CreatePrimvar(k, Sdf.ValueTypeNames.IntArray, UsdGeom.Tokens.vertex))
            if "vel" in sample0:
                vel_attr = mesh.CreateVelocitiesAttr()

        total_tris = 0
        for idx, fr in enumerate(frames_data):
            tc = float(f0 + idx)
            verts = np.asarray(fr.get("verts", ()), dtype=np.float32).reshape((-1, 3))
            tris = np.asarray(fr.get("tris", ()), dtype=np.int32).reshape((-1, 3))
            nt = int(tris.shape[0])
            total_tris += nt
            if len(verts) == 0 or nt == 0:
                # Keep a degenerate placeholder so Blender's MeshSequenceCache never drops topology slots.
                pts_attr.Set(Vt.Vec3fArray([Gf.Vec3f(0.0, 0.0, 0.0)] * 3), tc)
                fvc_attr.Set(Vt.IntArray([3]), tc)
                fvi_attr.Set(Vt.IntArray([0, 1, 2]), tc)
                ext_attr.Set(Vt.Vec3fArray([Gf.Vec3f(0.0, 0.0, 0.0), Gf.Vec3f(0.0, 0.0, 0.0)]), tc)
                if vel_attr is not None:
                    vel_attr.Set(Vt.Vec3fArray([Gf.Vec3f(0.0, 0.0, 0.0)] * 3), tc)
                for _k, (kind, pv) in pv_attrs.items():
                    if kind == "f":
                        pv.Set(Vt.FloatArray([0.0, 0.0, 0.0]), tc)
                    else:
                        pv.Set(Vt.IntArray([0, 0, 0]), tc)
                continue

            pts_attr.Set(Vt.Vec3fArray.FromNumpy(verts), tc)
            fvc_attr.Set(Vt.IntArray.FromNumpy(np.full(nt, 3, dtype=np.int32)), tc)
            fvi_attr.Set(Vt.IntArray.FromNumpy(tris.ravel()), tc)
            vmin = verts.min(axis=0)
            vmax = verts.max(axis=0)
            ext_attr.Set(Vt.Vec3fArray([
                Gf.Vec3f(float(vmin[0]), float(vmin[1]), float(vmin[2])),
                Gf.Vec3f(float(vmax[0]), float(vmax[1]), float(vmax[2])),
            ]), tc)
            if vel_attr is not None:
                v_arr = fr.get("vel")
                if v_arr is not None and len(v_arr) == len(verts):
                    vel_attr.Set(Vt.Vec3fArray.FromNumpy(np.ascontiguousarray(v_arr, dtype=np.float32).reshape((-1, 3))), tc)
                else:
                    vel_attr.Set(Vt.Vec3fArray.FromNumpy(np.zeros((len(verts), 3), dtype=np.float32)), tc)
            for k, (kind, pv) in pv_attrs.items():
                arr = fr.get(k)
                if arr is None:
                    continue
                if kind == "f":
                    pv.Set(Vt.FloatArray.FromNumpy(np.ascontiguousarray(arr, dtype=np.float32).ravel()), tc)
                else:
                    pv.Set(Vt.IntArray.FromNumpy(np.ascontiguousarray(arr, dtype=np.int32).ravel()), tc)

        stage.GetRootLayer().Save()
        del stage
        os.replace(str(tmp_path), str(fpath))
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise
    return {
        "usdc_path": str(fpath),
        "prim_path": safe_prim,
        "bytes": int(fpath.stat().st_size) if fpath.is_file() else 0,
        "frames": len(frames_data),
        "sample_count": len(frames_data),
        "total_tris": int(total_tris),
    }


def build_liquid_preset_material(name, preset_name="WATER_SPLASH"):
    """Create EEVEE Next = Cycles shader for Water, Espresso Crema (SSS + 3-scale Voronoi pores), Honey, Milk, Champagne."""
    import bpy

    spec = resolve_liquid_preset(preset_name)
    mat = bpy.data.materials.new(f"{name}_{str(preset_name).title()}Mat")
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (640, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (320, 0)
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    skind = spec.get("shader_kind", "WATER")
    bsdf.inputs["Roughness"].default_value = float(spec.get("roughness", 0.04))
    bsdf.inputs["IOR"].default_value = float(spec.get("ior", 1.333))
    if "Transmission Weight" in bsdf.inputs:
        bsdf.inputs["Transmission Weight"].default_value = float(spec.get("transmission", 0.0))
    if "Subsurface Weight" in bsdf.inputs:
        bsdf.inputs["Subsurface Weight"].default_value = float(spec.get("sss_weight", 0.0))
    if "Subsurface Scale" in bsdf.inputs and spec.get("sss_scale_m", 0.0) > 0.0:
        bsdf.inputs["Subsurface Scale"].default_value = float(spec["sss_scale_m"])

    if skind == "ESPRESSO_CREMA":
        # Rich espresso crema: fresh/pool amber-to-crema gradient + 3-scale Voronoi micro-foam pores + gentle warm glow.
        attr_fresh = nt.nodes.new("ShaderNodeAttribute")
        attr_fresh.attribute_name = "fresh"
        attr_fresh.location = (-460, 180)
        tex_coord = nt.nodes.new("ShaderNodeTexCoord")
        tex_coord.location = (-680, -140)

        vor1 = nt.nodes.new("ShaderNodeTexVoronoi")
        vor1.inputs["Scale"].default_value = 950.0
        vor1.location = (-420, -40)
        vor2 = nt.nodes.new("ShaderNodeTexVoronoi")
        vor2.inputs["Scale"].default_value = 2400.0
        vor2.location = (-420, -200)
        vor3 = nt.nodes.new("ShaderNodeTexVoronoi")
        vor3.inputs["Scale"].default_value = 5600.0
        vor3.location = (-420, -360)
        nt.links.new(tex_coord.outputs["Object"], vor1.inputs["Vector"])
        nt.links.new(tex_coord.outputs["Object"], vor2.inputs["Vector"])
        nt.links.new(tex_coord.outputs["Object"], vor3.inputs["Vector"])

        mix_pore12 = nt.nodes.new("ShaderNodeMath")
        mix_pore12.operation = "MULTIPLY_ADD"
        mix_pore12.inputs[1].default_value = 0.60
        mix_pore12.location = (-210, -120)
        nt.links.new(vor1.outputs["Distance"], mix_pore12.inputs[0])
        nt.links.new(vor2.outputs["Distance"], mix_pore12.inputs[2])

        mix_pore = nt.nodes.new("ShaderNodeMath")
        mix_pore.operation = "MULTIPLY_ADD"
        mix_pore.inputs[1].default_value = 0.25
        mix_pore.location = (-60, -180)
        nt.links.new(vor3.outputs["Distance"], mix_pore.inputs[0])
        nt.links.new(mix_pore12.outputs["Value"], mix_pore.inputs[2])

        bump = nt.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.14
        bump.inputs["Distance"].default_value = 0.0003
        bump.location = (90, -160)
        nt.links.new(mix_pore.outputs["Value"], bump.inputs["Height"])
        nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

        mix_col = nt.nodes.new("ShaderNodeMix")
        mix_col.data_type = "RGBA"
        mix_col.inputs["A"].default_value = (0.58, 0.34, 0.14, 1.0)  # golden hazelnut crema
        mix_col.inputs["B"].default_value = (0.16, 0.06, 0.02, 1.0)  # deep espresso stream/center
        mix_col.location = (60, 180)
        nt.links.new(attr_fresh.outputs["Fac"], mix_col.inputs["Factor"])
        nt.links.new(mix_col.outputs["Result"], bsdf.inputs["Base Color"])
        if "Coat Weight" in bsdf.inputs:
            bsdf.inputs["Coat Weight"].default_value = 0.65
        if "Coat Roughness" in bsdf.inputs:
            bsdf.inputs["Coat Roughness"].default_value = 0.05
    else:
        col = spec.get("base_color", (0.78, 0.92, 0.99))
        bsdf.inputs["Base Color"].default_value = (float(col[0]), float(col[1]), float(col[2]), 1.0)

    return mat


def build_surface_bubbles_material(name, preset_name="ESPRESSO_POUR"):
    """Dual-part surface bubble shader: crema/foam SSS collar (part 0/1) + Fresnel Transparent/Glossy dome (part 2)."""
    import bpy

    is_espresso = str(preset_name or "").upper() == "ESPRESSO_POUR"
    mat = bpy.data.materials.new(f"{name}_SurfaceBubblesMat")
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (680, 0)
    mix_sh = nt.nodes.new("ShaderNodeMixShader")
    mix_sh.location = (460, 0)
    nt.links.new(mix_sh.outputs["Shader"], out.inputs["Surface"])

    # Collar / bowl SSS Principled BSDF (part 0 / 1) modulated by tone, dark & fresh point attributes
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (120, 160)
    attr_tone = nt.nodes.new("ShaderNodeAttribute")
    attr_tone.attribute_name = "tone"
    attr_tone.location = (-420, 200)
    attr_dark = nt.nodes.new("ShaderNodeAttribute")
    attr_dark.attribute_name = "dark"
    attr_dark.location = (-420, 60)
    attr_fresh = nt.nodes.new("ShaderNodeAttribute")
    attr_fresh.attribute_name = "fresh"
    attr_fresh.location = (-420, -60)

    col_mix1 = nt.nodes.new("ShaderNodeMix")
    col_mix1.data_type = "RGBA"
    col_mix1.location = (-180, 180)
    col_mix1.inputs["A"].default_value = (0.48, 0.26, 0.10, 1.0) if is_espresso else (0.86, 0.91, 0.97, 1.0)
    col_mix1.inputs["B"].default_value = (0.74, 0.50, 0.25, 1.0) if is_espresso else (0.98, 0.99, 1.0, 1.0)
    nt.links.new(attr_tone.outputs["Fac"], col_mix1.inputs["Factor"])

    col_mix2 = nt.nodes.new("ShaderNodeMix")
    col_mix2.data_type = "RGBA"
    col_mix2.location = (-40, 160)
    col_mix2.inputs["B"].default_value = (0.18, 0.08, 0.03, 1.0) if is_espresso else (0.72, 0.80, 0.88, 1.0)
    dark_mul = nt.nodes.new("ShaderNodeMath")
    dark_mul.operation = "MULTIPLY"
    dark_mul.location = (-220, 40)
    nt.links.new(attr_dark.outputs["Fac"], dark_mul.inputs[0])
    nt.links.new(attr_fresh.outputs["Fac"], dark_mul.inputs[1])
    nt.links.new(dark_mul.outputs["Value"], col_mix2.inputs["Factor"])
    nt.links.new(col_mix1.outputs["Result"], col_mix2.inputs["A"])
    nt.links.new(col_mix2.outputs["Result"], bsdf.inputs["Base Color"])

    bsdf.inputs["Roughness"].default_value = 0.16 if is_espresso else 0.12
    if "Subsurface Weight" in bsdf.inputs:
        bsdf.inputs["Subsurface Weight"].default_value = 0.75
    if "Subsurface Scale" in bsdf.inputs:
        bsdf.inputs["Subsurface Scale"].default_value = 0.0004

    # Translucent Fresnel thin-film dome (part 2): Transparent + Glossy mixed by Fresnel
    fresnel = nt.nodes.new("ShaderNodeFresnel")
    fresnel.inputs["IOR"].default_value = 1.34
    fresnel.location = (-120, -80)
    transp = nt.nodes.new("ShaderNodeBsdfTransparent")
    transp.inputs["Color"].default_value = (0.94, 0.88, 0.80, 1.0) if is_espresso else (0.97, 0.99, 1.0, 1.0)
    transp.location = (-120, -220)
    glossy = nt.nodes.new("ShaderNodeBsdfGlossy")
    glossy.inputs["Color"].default_value = (1.0, 0.96, 0.90, 1.0)
    glossy.inputs["Roughness"].default_value = 0.025
    glossy.location = (-120, -340)
    film_mix = nt.nodes.new("ShaderNodeMixShader")
    film_mix.location = (160, -200)
    nt.links.new(fresnel.outputs["Fac"], film_mix.inputs["Fac"])
    nt.links.new(transp.outputs["BSDF"], film_mix.inputs[1])
    nt.links.new(glossy.outputs["BSDF"], film_mix.inputs[2])

    # Select dome shader where attribute `part >= 1.5` (part == 2)
    attr_part = nt.nodes.new("ShaderNodeAttribute")
    attr_part.attribute_name = "part"
    attr_part.location = (-160, 320)
    gt = nt.nodes.new("ShaderNodeMath")
    gt.operation = "GREATER_THAN"
    gt.inputs[1].default_value = 1.5
    gt.location = (160, 320)
    nt.links.new(attr_part.outputs["Fac"], gt.inputs[0])
    nt.links.new(gt.outputs["Value"], mix_sh.inputs["Fac"])
    nt.links.new(bsdf.outputs["BSDF"], mix_sh.inputs[1])
    nt.links.new(film_mix.outputs["Shader"], mix_sh.inputs[2])
    return mat


def build_vessel_material(name, profile_name="ESPRESSO_CUP"):
    """Create a realistic porcelain/glass/ceramic material for spawned container vessels."""
    import bpy

    key = str(profile_name or "ESPRESSO_CUP").upper()
    mat = bpy.data.materials.new(f"{name}_{key.title()}Mat")
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (420, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (120, 0)
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    if key == "TUMBLER_GLASS":
        bsdf.inputs["Base Color"].default_value = (0.96, 0.99, 1.0, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.02
        bsdf.inputs["IOR"].default_value = 1.47
        if "Transmission Weight" in bsdf.inputs:
            bsdf.inputs["Transmission Weight"].default_value = 0.98
    elif key == "BOWL":
        bsdf.inputs["Base Color"].default_value = (0.86, 0.83, 0.78, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.24
        if "Coat Weight" in bsdf.inputs:
            bsdf.inputs["Coat Weight"].default_value = 0.35
    else:  # ESPRESSO_CUP glazed ceramic porcelain
        bsdf.inputs["Base Color"].default_value = (0.93, 0.91, 0.87, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.12
        if "Coat Weight" in bsdf.inputs:
            bsdf.inputs["Coat Weight"].default_value = 0.85
        if "Coat Roughness" in bsdf.inputs:
            bsdf.inputs["Coat Roughness"].default_value = 0.04
    return mat


def attach_smooth_shade_gn(obj):
    """Attach a lightweight GN SetShadeSmooth modifier for animated .usdc meshes (e.g. bubbles)."""
    import bpy

    ng = bpy.data.node_groups.new(f"{obj.name}_SmoothShadeGN", "GeometryNodeTree")
    ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    ni, no = ng.nodes.new("NodeGroupInput"), ng.nodes.new("NodeGroupOutput")
    smooth = ng.nodes.new("GeometryNodeSetShadeSmooth")
    smooth.inputs["Shade Smooth"].default_value = True
    ng.links.new(ni.outputs["Geometry"], smooth.inputs["Geometry"])
    ng.links.new(smooth.outputs["Geometry"], no.inputs["Geometry"])
    mod = obj.modifiers.new("Angelo_SmoothShade", "NODES")
    mod.node_group = ng
    return mod


def attach_pool_smooth_gn(obj, iterations=3):
    """Attach a non-destructive GN BlurAttribute modifier weighted by ``pool`` (keeps falling stream crisp)."""
    import bpy

    ng = bpy.data.node_groups.new(f"{obj.name}_PoolSmoothGN", "GeometryNodeTree")
    ng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    ni, no = ng.nodes.new("NodeGroupInput"), ng.nodes.new("NodeGroupOutput")
    pos = ng.nodes.new("GeometryNodeInputPosition")
    pool = ng.nodes.new("GeometryNodeInputNamedAttribute")
    pool.data_type = "FLOAT"
    pool.inputs["Name"].default_value = "pool"
    blur = ng.nodes.new("GeometryNodeBlurAttribute")
    blur.data_type = "FLOAT_VECTOR"
    blur.inputs["Iterations"].default_value = int(max(1, min(6, iterations)))
    set_p = ng.nodes.new("GeometryNodeSetPosition")
    smooth = ng.nodes.new("GeometryNodeSetShadeSmooth")
    smooth.inputs["Shade Smooth"].default_value = True

    ng.links.new(pos.outputs["Position"], blur.inputs["Value"])
    ng.links.new(pool.outputs["Attribute"], blur.inputs["Weight"])
    ng.links.new(ni.outputs["Geometry"], set_p.inputs["Geometry"])
    ng.links.new(blur.outputs["Value"], set_p.inputs["Position"])
    ng.links.new(set_p.outputs["Geometry"], smooth.inputs["Geometry"])
    ng.links.new(smooth.outputs["Geometry"], no.inputs["Geometry"])

    mod = obj.modifiers.new("Angelo_PoolSmooth", "NODES")
    mod.node_group = ng
    return mod


def materialize_usdc_animated_mesh(
    scene,
    name,
    usdc_path,
    material,
    *,
    attach_pool_smooth=False,
    attach_smooth_shade=False,
    expect_sequence=True,
    parent=None,
):
    """Import an animated .usdc sequence with MeshSequenceCache + vertex attributes into ``scene``."""
    import bpy

    before = set(bpy.data.objects.keys())
    try:
        res = bpy.ops.wm.usd_import(
            filepath=str(usdc_path),
            import_meshes=True,
            import_materials=False,
            import_cameras=False,
            import_lights=False,
            read_mesh_attributes=True,
            set_frame_range=False,
        )
    except Exception:
        return None
    if not res or "FINISHED" not in res:
        return None
    added = [bpy.data.objects[k] for k in bpy.data.objects.keys() if k not in before]
    mesh_objs = [o for o in added if o.type == "MESH"]
    if not mesh_objs:
        return None
    obj = mesh_objs[0]
    if expect_sequence and not any(m.type == "MESH_SEQUENCE_CACHE" for m in obj.modifiers):
        # Clean up non-animated fallback if caller strictly expected a live sequence cache.
        for extra in added:
            bpy.data.objects.remove(extra, do_unlink=True)
        return None
    obj.name = name
    if obj.name not in scene.collection.objects:
        scene.collection.objects.link(obj)
    for extra in added:
        if extra is not obj and extra.type == "EMPTY":
            bpy.data.objects.remove(extra, do_unlink=True)
    if parent is not None:
        obj.parent = parent
        try:
            obj.matrix_parent_inverse = parent.matrix_world.inverted()
        except Exception:
            pass
    if material is not None:
        obj.data.materials.clear()
        obj.data.materials.append(material)
    if attach_pool_smooth:
        attach_pool_smooth_gn(obj, iterations=3)
    elif attach_smooth_shade:
        attach_smooth_shade_gn(obj)
    return obj


def materialize_static_mesh_frame(scene, name, frame_dict, material, *, attach_pool_smooth=False, parent=None):
    """Fallback/single-frame direct Blender mesh materializer with all primvars as point attributes."""
    import bpy

    verts = np.asarray(frame_dict.get("verts", ()), dtype=np.float32).reshape((-1, 3))
    tris = np.asarray(frame_dict.get("tris", ()), dtype=np.int32).reshape((-1, 3))
    me = bpy.data.meshes.new(f"{name}_Mesh")
    me.from_pydata(verts.tolist(), [], tris.tolist())
    me.update()
    if len(verts) > 0:
        for k in ("age", "pool", "pour", "fresh", "rad", "tone", "dark"):
            arr = frame_dict.get(k)
            if arr is not None and len(arr) == len(verts):
                attr = me.attributes.new(k, "FLOAT", "POINT")
                attr.data.foreach_set("value", np.ascontiguousarray(arr, dtype=np.float32))
        if frame_dict.get("part") is not None and len(frame_dict["part"]) == len(verts):
            attr = me.attributes.new("part", "INT", "POINT")
            attr.data.foreach_set("value", np.ascontiguousarray(frame_dict["part"], dtype=np.int32))
        if frame_dict.get("vel") is not None and len(frame_dict["vel"]) == len(verts):
            attr = me.attributes.new("velocity", "FLOAT_VECTOR", "POINT")
            attr.data.foreach_set("vector", np.ascontiguousarray(frame_dict["vel"], dtype=np.float32).ravel())
    obj = bpy.data.objects.new(name, me)
    if parent is not None:
        obj.parent = parent
        try:
            obj.matrix_parent_inverse = parent.matrix_world.inverted()
        except Exception:
            pass
    scene.collection.objects.link(obj)
    if material is not None:
        obj.data.materials.append(material)
    if attach_pool_smooth and len(verts) > 0:
        attach_pool_smooth_gn(obj, iterations=3)
    elif len(me.polygons) > 0:
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    return obj
