# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender scene/mesh builders for Painterly Foliage trees, metaball proxies & shadow casters (bpy)."""

import json
import uuid

import bmesh
import bpy
import numpy as np
from mathutils import Matrix

from .bark_game_shaders import get_owned_material, tag_owned_material
from .spec import META_KEY, SCHEMA_VERSION

SHADOW_INSET_FACTOR = -0.22


def get_depsgraph(context):
    """Return an evaluated depsgraph cleanly across both real ``bpy.context`` and ``_LiveV400Context``."""
    if context is not None and hasattr(context, "evaluated_depsgraph_get"):
        return context.evaluated_depsgraph_get()
    if context is not None and getattr(context, "view_layer", None) is not None:
        context.view_layer.update()
    return bpy.context.evaluated_depsgraph_get()


def editable_collection_for(context, obj=None):
    """Return the first local editable collection containing ``obj``, or ``context.scene.collection``."""
    if obj is not None:
        for coll in getattr(obj, "users_collection", ()) or ():
            if coll.library is None and coll.override_library is None:
                return coll
    return context.scene.collection


def _ensure_shadow_proxy_material():
    """Return a tagged opaque shadow-caster material (camera visibility is disabled via object ray flags)."""
    name = "Angelo_PF_ShadowProxyMat"
    mat = get_owned_material(name, role="shadow_proxy")
    if mat is None:
        mat = bpy.data.materials.new(name)
        tag_owned_material(mat, "shadow_proxy")
        mat.use_nodes = True
        nt = mat.node_tree
        nt.nodes.clear()
        diff = nt.nodes.new("ShaderNodeBsdfDiffuse")
        diff.inputs["Color"].default_value = (0.05, 0.05, 0.05, 1.0)
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        nt.links.new(diff.outputs["BSDF"], out.inputs["Surface"])
    return mat


def ensure_tree_collection(context, name):
    """Create a dedicated local collection for one painterly tree assembly."""
    coll = bpy.data.collections.new(name)
    context.scene.collection.children.link(coll)
    return coll


def build_metaball_proxy_mesh(context, lobes, mesh_name, *, max_grid_axis=48):
    """Smooth-union canopy lobes via a scale-normalized UUID-isolated metaball datablock.

    Normalizing lobes into a canonical span guarantees bounded voxel counts (<= ~48^3) across
    0.1m bonsai plants, 40m giant trees, and centimeter-scale imports without floor collapse.
    """
    if not lobes:
        return bpy.data.meshes.new(mesh_name)
    centers = np.array([lb["center"] for lb in lobes], dtype=np.float64)
    radii = np.array([lb["radii"] for lb in lobes], dtype=np.float64)
    lo = (centers - radii).min(axis=0)
    hi = (centers + radii).max(axis=0)
    origin = 0.5 * (lo + hi)
    span = max(float(np.max(hi - lo)), 1e-4)
    scale_to_unit = 4.0 / span

    uid = uuid.uuid4().hex[:10]
    mb_name = f"__pf_mb_{uid}"
    mb = bpy.data.metaballs.new(mb_name)
    scaled_min_r = max(0.08, float(np.min(radii)) * scale_to_unit)
    # Bounded voxel step in canonical 4.0-unit box: never finer than 4.0 / max_grid_axis.
    mb.resolution = max(4.0 / float(max_grid_axis), min(0.16, scaled_min_r * 0.24))
    mb.render_resolution = mb.resolution
    mb.threshold = 0.55

    for c_pt, r_vec in zip(centers, radii):
        el = mb.elements.new(type="ELLIPSOID")
        sc_c = (c_pt - origin) * scale_to_unit
        sc_r = np.maximum(r_vec * scale_to_unit, 0.06)
        el.co = (float(sc_c[0]), float(sc_c[1]), float(sc_c[2]))
        base_r = float(np.max(sc_r))
        el.radius = base_r * 1.38
        el.size_x = float(sc_r[0]) / base_r
        el.size_y = float(sc_r[1]) / base_r
        el.size_z = float(sc_r[2]) / base_r
        el.stiffness = 2.0

    mb_obj = bpy.data.objects.new(mb_name, mb)
    context.scene.collection.objects.link(mb_obj)
    try:
        dg = get_depsgraph(context)
        dg.update()
        eval_mb = mb_obj.evaluated_get(dg)
        mesh = bpy.data.meshes.new_from_object(eval_mb)
        mesh.name = mesh_name
    finally:
        bpy.data.objects.remove(mb_obj, do_unlink=True)
        if mb.users == 0:
            bpy.data.metaballs.remove(mb)

    # Transform back from canonical frame to exact world/local lobe coordinates.
    inv_s = 1.0 / scale_to_unit
    back_mat = Matrix.Translation((float(origin[0]), float(origin[1]), float(origin[2]))) @ Matrix.Diagonal((inv_s, inv_s, inv_s, 1.0))
    mesh.transform(back_mat)

    if len(mesh.polygons) > 0:
        mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
        bm = bmesh.new()
        try:
            bm.from_mesh(mesh)
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
            bm.to_mesh(mesh)
        finally:
            bm.free()
        mesh.polygons.foreach_set("use_smooth", [True] * len(mesh.polygons))
    mesh.update(calc_edges=True)
    return mesh


def build_trunk_mesh(mesh_name, swept, bark_material=None):
    """Build trunk & branch mesh from ``trunk_sweep.sweep_skeleton_mesh`` dict via foreach_set."""
    mesh = bpy.data.meshes.new(mesh_name)
    verts = swept["verts"]
    faces = swept["faces"]
    uvs = swept["uvs"]
    wind = swept["wind_mask"]
    ao = swept["pf_ao"]
    if len(verts) == 0 or not faces:
        return mesh

    n_v = len(verts)
    n_f = len(faces)
    loop_totals = np.array([len(f) for f in faces], dtype=np.int32)
    loop_starts = np.zeros((n_f,), dtype=np.int32)
    if n_f > 1:
        np.cumsum(loop_totals[:-1], out=loop_starts[1:])
    loops_v = np.array([vi for f in faces for vi in f], dtype=np.int32)

    mesh.vertices.add(n_v)
    mesh.vertices.foreach_set("co", np.asarray(verts, dtype=np.float32).reshape(-1))
    mesh.loops.add(len(loops_v))
    mesh.loops.foreach_set("vertex_index", loops_v)
    mesh.polygons.add(n_f)
    mesh.polygons.foreach_set("loop_start", loop_starts)
    mesh.polygons.foreach_set("loop_total", loop_totals)
    mesh.polygons.foreach_set("use_smooth", np.ones((n_f,), dtype=bool))

    uv_layer = mesh.uv_layers.new(name="UVMap")
    uv_layer.data.foreach_set("uv", np.asarray(uvs, dtype=np.float32)[loops_v].reshape(-1))

    w_attr = mesh.attributes.new(name="wind_mask", type="FLOAT", domain="POINT")
    w_attr.data.foreach_set("value", np.asarray(wind, dtype=np.float32))
    ao_attr = mesh.attributes.new(name="pf_ao", type="FLOAT", domain="POINT")
    ao_attr.data.foreach_set("value", np.asarray(ao, dtype=np.float32))

    if bark_material is not None:
        mesh.materials.append(bark_material)
    mesh.update(calc_edges=True)
    return mesh


def apply_object_scale_into_mesh(obj):
    """Bake non-unit object scale into a single-user mesh (flips normals on neg det, compensates children)."""
    if obj is None or obj.type != "MESH" or obj.data is None:
        return False, (1.0, 1.0, 1.0)
    sx, sy, sz = (float(c) for c in obj.scale)
    orig_scale = (sx, sy, sz)
    if abs(sx - 1.0) < 1e-4 and abs(sy - 1.0) < 1e-4 and abs(sz - 1.0) < 1e-4:
        return False, orig_scale
    if obj.data.users > 1:
        obj.data = obj.data.copy()
    smat = Matrix.Diagonal((sx, sy, sz, 1.0))
    obj.data.transform(smat)
    if (sx * sy * sz) < 0.0:
        bm = bmesh.new()
        try:
            bm.from_mesh(obj.data)
            bmesh.ops.reverse_faces(bm, faces=bm.faces)
            bm.to_mesh(obj.data)
        finally:
            bm.free()
    # Compensate direct children so baking parent scale does not deform child transforms.
    for ch in list(obj.children):
        ch.matrix_basis = smat @ ch.matrix_basis
    obj.scale = (1.0, 1.0, 1.0)
    obj.data.update()
    return True, orig_scale


def build_shadow_proxy(canopy_obj, coll, *, card_size_m=0.46, shadow_source="PROXY", owner_uid=""):
    """Create a shrunk shadow-only sibling visible to shadow rays in BOTH 3D Viewport and F12 renders."""
    sh_name = f"{canopy_obj.name}_ShadowProxy"
    old = bpy.data.objects.get(sh_name)
    if old is not None and (read_meta(old) or {}).get("role") == "shadow_proxy":
        if not owner_uid or (read_meta(old) or {}).get("owner_uid", owner_uid) == owner_uid:
            old_data = old.data if isinstance(old.data, bpy.types.Mesh) else None
            bpy.data.objects.remove(old, do_unlink=True)
            if old_data is not None and old_data != canopy_obj.data and old_data.users == 0:
                bpy.data.meshes.remove(old_data)

    sh_mat = _ensure_shadow_proxy_material()
    if len(canopy_obj.data.materials) > 0:
        sh_data = canopy_obj.data
    else:
        sh_data = canopy_obj.data.copy()
        sh_data.name = f"{sh_name}_Mesh"
        sh_data.materials.append(sh_mat)
    sh_obj = bpy.data.objects.new(sh_name, sh_data)
    coll.objects.link(sh_obj)
    sh_obj.parent = canopy_obj
    sh_obj.matrix_parent_inverse = Matrix.Identity(4)
    sh_obj.location = (0.0, 0.0, 0.0)
    sh_obj.rotation_euler = (0.0, 0.0, 0.0)
    sh_obj.scale = (1.0, 1.0, 1.0)

    disp = sh_obj.modifiers.new("PF_ShadowInset", "DISPLACE")
    disp.direction, disp.mid_level = "NORMAL", 0.0
    disp.strength = SHADOW_INSET_FACTOR * max(0.04, float(card_size_m))

    for slot in sh_obj.material_slots:
        slot.link = "OBJECT"
        slot.material = sh_mat

    use_proxy_shadow = str(shadow_source or "PROXY").upper() in ("PROXY", "BOTH")
    use_card_shadow = str(shadow_source or "PROXY").upper() in ("CARDS", "BOTH")
    # Blender 5.3 EEVEE Next & Cycles both cast crisp shadows with visible_camera=False & hide_viewport=False,
    # keeping interactive 3D Viewport Rendered shadows working with zero extra camera-ray transparent bounces.
    for attr in ("visible_camera", "visible_diffuse", "visible_glossy", "visible_transmission", "visible_volume_scatter"):
        if hasattr(sh_obj, attr):
            setattr(sh_obj, attr, False)
    if hasattr(sh_obj, "visible_shadow"):
        sh_obj.visible_shadow = use_proxy_shadow
    sh_obj.display_type = "BOUNDS"
    sh_obj.hide_select = True
    sh_obj.hide_viewport = not use_proxy_shadow
    sh_obj.hide_render = not use_proxy_shadow
    write_meta(sh_obj, {"role": "shadow_proxy", "canopy_object": canopy_obj.name, "owner_uid": owner_uid})
    if hasattr(canopy_obj, "visible_shadow"):
        canopy_obj.visible_shadow = use_card_shadow
    return sh_obj


def update_shadow_proxy_mode(canopy_obj, sh_obj, *, card_size_m=None, shadow_source="PROXY"):
    """Update shadow visibility flags (viewport + render) and inset displacement for PROXY/CARDS/BOTH."""
    mode = str(shadow_source or "PROXY").upper()
    use_proxy = mode in ("PROXY", "BOTH")
    use_cards = mode in ("CARDS", "BOTH")
    if hasattr(canopy_obj, "visible_shadow"):
        canopy_obj.visible_shadow = use_cards
    if sh_obj is not None:
        if hasattr(sh_obj, "visible_shadow"):
            sh_obj.visible_shadow = use_proxy
        sh_obj.hide_viewport = not use_proxy
        sh_obj.hide_render = not use_proxy
        disp = sh_obj.modifiers.get("PF_ShadowInset")
        if disp is not None and card_size_m is not None:
            disp.strength = SHADOW_INSET_FACTOR * max(0.04, float(card_size_m))


def mesh_surface_area(mesh):
    if mesh is None or len(mesh.polygons) == 0:
        return 0.0
    mesh.calc_loop_triangles()
    tris = mesh.loop_triangles
    if not len(tris):
        return 0.0
    areas = np.empty(len(tris), dtype=np.float64)
    tris.foreach_get("area", areas)
    return float(areas.sum())


def mesh_bounding_radius(mesh):
    if mesh is None or len(mesh.vertices) == 0:
        return 1.0
    coords = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
    mesh.vertices.foreach_get("co", coords)
    pts = coords.reshape(-1, 3)
    return max(0.2, float(np.linalg.norm(pts.max(axis=0) - pts.min(axis=0))) * 0.5)


def check_mesh_manifold_closed(mesh):
    if mesh is None or len(mesh.polygons) == 0:
        return False, 0, 0
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        open_e = sum(1 for e in bm.edges if len(e.link_faces) == 1)
        nonm_e = sum(1 for e in bm.edges if len(e.link_faces) > 2)
        return (open_e == 0 and nonm_e == 0), open_e, nonm_e
    finally:
        bm.free()


def write_meta(obj, payload):
    rec = dict(payload)
    rec["schema"] = SCHEMA_VERSION
    obj[META_KEY] = json.dumps(rec, sort_keys=True)
    return rec


def _parse_meta(obj):
    if obj is None:
        return None
    raw = obj.get(META_KEY)
    if isinstance(raw, str) and raw:
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                return data
        except (ValueError, TypeError):
            pass
    return None


def read_meta(obj):
    """Read structured JSON metadata on ``obj``, falling back to ``obj.parent`` ONLY for listed assembly members."""
    if obj is None:
        return None
    direct = _parse_meta(obj)
    if direct is not None:
        return direct
    parent = getattr(obj, "parent", None)
    pmeta = _parse_meta(parent)
    if pmeta is not None:
        owned_names = {
            pmeta.get(k) for k in ("root_object", "trunk_object", "canopy_object", "shadow_proxy_object") if pmeta.get(k)
        }
        if obj.name in owned_names:
            return pmeta
    return None
