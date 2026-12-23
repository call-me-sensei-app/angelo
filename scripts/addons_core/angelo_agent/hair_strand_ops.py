# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender mesh extraction & shared mutation-policy guard for v3.3.0 hair tools."""

import bmesh
import bpy
from mathutils import Vector

from . import hair_sculpt_core as core, hair_strand_math as smath
from .hair_strand_spec import MutationPolicy, STRAND_META_PROP


def check_hair_mutation_policy(obj, policy: MutationPolicy, *, in_place: bool = True, slot_index: int = 0):
    """Validate ``obj`` against ``policy`` before mutating any Blender datablock.

    Raises ``ValueError`` with an actionable English message on any violation.
    """
    if obj is None:
        raise ValueError(f"{policy.operation}: select a hair mesh object first")
    allowed = ("MESH", "ARMATURE") if policy.allow_armature_target else ("MESH",)
    if obj.type not in allowed:
        raise ValueError(f"{policy.operation}: '{obj.name}' must be a {'mesh or armature' if policy.allow_armature_target else 'mesh'} object")
    if getattr(obj, "mode", "OBJECT") != "OBJECT" or (obj.data is not None and getattr(obj.data, "is_editmode", False)):
        raise ValueError(f"{policy.operation}: leave Edit or Pose Mode on '{obj.name}' first")

    mesh = obj.data if obj.type == "MESH" else None
    sk = getattr(mesh, "shape_keys", None) if mesh is not None else None
    for blk in (obj, obj.data, sk):
        if blk is not None and (blk.library is not None or getattr(blk, "override_library", None) is not None):
            raise ValueError(f"{policy.operation}: '{obj.name}' uses a linked or library-overridden datablock; make it local first")

    if mesh is not None:
        if len(mesh.vertices) == 0 or len(mesh.polygons) == 0:
            raise ValueError(f"{policy.operation}: '{obj.name}' has no mesh faces")
        if policy.require_single_user_mesh and in_place and mesh.users > 1:
            raise ValueError(f"{policy.operation}: '{obj.name}' shares mesh data with {mesh.users} objects; make it single-user first")
        if abs(obj.matrix_world.determinant()) < 1e-12:
            raise ValueError(f"{policy.operation}: '{obj.name}' has a singular (zero-scale) transform")
        if policy.forbid_shapekeys_in_place and in_place and sk is not None and len(sk.key_blocks) > 0:
            raise ValueError(
                f"{policy.operation}: '{obj.name}' has {len(sk.key_blocks)} shape key(s); "
                "enable Duplicate output or apply/clear shape keys to avoid silent key loss"
            )
    elif obj.type == "ARMATURE":
        if obj.data is None:
            raise ValueError(f"{policy.operation}: armature '{obj.name}' has no armature data")
        if in_place and obj.data.users > 1:
            raise ValueError(
                f"{policy.operation}: armature '{obj.name}' shares armature data with {obj.data.users} objects; "
                "make it single-user first"
            )
        det = obj.matrix_world.determinant()
        if abs(det) < 1e-12:
            raise ValueError(f"{policy.operation}: armature '{obj.name}' has a singular (zero-scale) transform")
        if det < 0.0:
            raise ValueError(
                f"{policy.operation}: armature '{obj.name}' has a mirrored (negative) scale; apply scale first"
            )
        sc_axes = [abs(v) for v in obj.matrix_world.to_scale()]
        if min(sc_axes) > 1e-6 and (max(sc_axes) / min(sc_axes)) > 1.05:
            raise ValueError(
                f"{policy.operation}: armature '{obj.name}' has non-uniform scale {tuple(round(v, 3) for v in sc_axes)}; "
                "apply scale (Ctrl+A) first so bone roll stays orthogonal"
            )

    if policy.require_single_user_material and mesh is not None and 0 <= slot_index < len(obj.material_slots):
        mat = obj.material_slots[slot_index].material
        if mat is not None and (mat.library is not None or getattr(mat, "override_library", None) is not None):
            raise ValueError(f"{policy.operation}: material '{mat.name}' is linked or overridden; make it local first")


def get_slot_material(obj, slot_index=0):
    """Return ``(material, link_mode)`` honoring object-linked and data-linked material slots."""
    if 0 <= slot_index < len(obj.material_slots):
        slot = obj.material_slots[slot_index]
        return slot.material, slot.link
    mesh = obj.data
    if 0 <= slot_index < len(mesh.materials):
        return mesh.materials[slot_index], "DATA"
    return None, "DATA"


def set_slot_material(obj, slot_index, mat):
    """Assign ``mat`` to ``slot_index`` respecting OBJECT vs DATA slot link mode."""
    if 0 <= slot_index < len(obj.material_slots):
        slot = obj.material_slots[slot_index]
        if slot.link == "OBJECT":
            slot.material = mat
            return
    mesh = obj.data
    if slot_index == len(mesh.materials):
        mesh.materials.append(mat)
    else:
        mesh.materials[slot_index] = mat


def ensure_single_user_material(obj, slot_index=0):
    """Make the material at ``slot_index`` single-user if shared across multiple meshes."""
    mat, _link = get_slot_material(obj, slot_index)
    if mat is None:
        return None
    if mat.users > 1:
        mat = mat.copy()
        set_slot_material(obj, slot_index, mat)
    return mat


def extract_mesh_topology(obj, *, world_space=True, uv_name=None):
    """Extract plain Python ``(verts, faces, face_uvs, root_edges)`` from a Blender mesh object."""
    mesh = obj.data
    mw = obj.matrix_world
    if world_space:
        verts = [tuple(mw @ v.co) for v in mesh.vertices]
    else:
        verts = [tuple(v.co) for v in mesh.vertices]
    faces = [tuple(p.vertices) for p in mesh.polygons]

    uv_layer = None
    if uv_name and uv_name in mesh.uv_layers:
        uv_layer = mesh.uv_layers[uv_name]
    elif mesh.uv_layers.active is not None:
        uv_layer = mesh.uv_layers.active

    face_uvs = None
    if uv_layer is not None:
        uv_data = uv_layer.uv
        face_uvs = [
            tuple((float(uv_data[li].vector[0]), float(uv_data[li].vector[1])) for li in p.loop_indices)
            for p in mesh.polygons
        ]

    # Check if user explicitly marked root edges via a 'angelo_hair_root' vertex group or bevel/seam tag
    root_edges = None
    vg = obj.vertex_groups.get("angelo_hair_root")
    if vg is not None:
        root_verts = set()
        gi = vg.index
        for v in mesh.vertices:
            for g in v.groups:
                if g.group == gi and g.weight >= 0.5:
                    root_verts.add(v.index)
                    break
        if len(root_verts) >= 2:
            root_edges = set()
            for e in mesh.edges:
                a, b = e.vertices[0], e.vertices[1]
                if a in root_verts and b in root_verts:
                    root_edges.add((a, b) if a < b else (b, a))
    return verts, faces, face_uvs, root_edges


def sample_head_context(head_obj, *, max_scalp_points=256):
    """Extract ``(head_center, head_radii, scalp_points, scalp_normals)`` from an optional head mesh."""
    if head_obj is None or head_obj.type != "MESH" or head_obj.data is None:
        return None, None, None, None
    wf = core.head_world_frame(head_obj)
    hc = tuple(float(c) for c in wf["center"])
    hr = tuple(float(r) for r in wf["radii"])
    mw = head_obj.matrix_world
    nmat = mw.to_3x3().inverted().transposed() if abs(mw.determinant()) > 1e-12 else mw.to_3x3()
    verts = head_obj.data.vertices
    step = max(1, len(verts) // max_scalp_points)
    pts, nrms = [], []
    for i in range(0, len(verts), step):
        wp = mw @ verts[i].co
        # Keep upper/cranium half & sides for scalp root matching
        if wp.z >= hc[2] - 0.35 * hr[2]:
            pts.append((float(wp.x), float(wp.y), float(wp.z)))
            wn = (nmat @ verts[i].normal).normalized()
            nrms.append((float(wn.x), float(wn.y), float(wn.z)))
    return hc, hr, pts or None, nrms or None


def analyze_hair_object(obj, head_obj=None, *, world_space=True, uv_name=None):
    """Run canonical Phase 0 strand analysis on a Blender hair mesh object."""
    verts, faces, face_uvs, root_edges = extract_mesh_topology(obj, world_space=world_space, uv_name=uv_name)
    hc, hr, scalp_pts, _scalp_nrms = sample_head_context(head_obj)
    if not world_space and hc is not None:
        inv = obj.matrix_world.inverted()
        hc = tuple(inv @ Vector(hc))
        if hr is not None:
            inv3 = inv.to_3x3()
            hr = (
                max(1e-4, float((inv3 @ Vector((hr[0], 0.0, 0.0))).length)),
                max(1e-4, float((inv3 @ Vector((0.0, hr[1], 0.0))).length)),
                max(1e-4, float((inv3 @ Vector((0.0, 0.0, hr[2]))).length)),
            )
        if scalp_pts:
            scalp_pts = [tuple(inv @ Vector(p)) for p in scalp_pts]
    analysis = smath.analyze_hair_mesh(
        verts, faces,
        face_uvs=face_uvs,
        head_center=hc,
        head_radii=hr,
        scalp_points=scalp_pts,
        root_edges=root_edges,
    )
    return analysis, verts, faces, face_uvs


def duplicate_hair_object(context, obj, suffix="_Optimized"):
    """Create a clean single-user duplicate linked to the same collections as ``obj``."""
    new_mesh = obj.data.copy()
    new_obj = obj.copy()
    new_obj.data = new_mesh
    new_obj.name = f"{obj.name}{suffix}"
    new_mesh.name = f"{obj.data.name}{suffix}"
    # Clear shape keys on the new topology candidate so optimization never silently corrupts keys
    if new_mesh.shape_keys is not None:
        for kb in list(reversed(new_mesh.shape_keys.key_blocks)):
            new_obj.shape_key_remove(kb)
    cols = list(obj.users_collection) or [context.scene.collection]
    for col in cols:
        col.objects.link(new_obj)
    return new_obj


def write_bmesh_normals_clean(mesh):
    """Recalculate smooth normals cleanly after geometry modification."""
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bm.to_mesh(mesh)
    bm.free()
    mesh.update()


def store_strand_receipt(obj, analysis):
    """Persist compact strand analysis metadata on ``obj`` for downstream tools."""
    import json
    obj[STRAND_META_PROP] = json.dumps({
        "strand_count": len(analysis.strands),
        "resolved_count": analysis.resolved_count,
        "head_center": list(analysis.head_center),
        "head_radii": list(analysis.head_radii),
    }, separators=(",", ":"))
