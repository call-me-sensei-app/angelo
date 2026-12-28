# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""First-class typed ``object_shade`` action (SMOOTH / FLAT / AUTO_SMOOTH) without ``operator_run`` (NO_NUMPY_OK).

Avoids forcing agents into raw ``operator_run(object.shade_smooth)`` and eliminates
settings-vs-operator program splits across macOS, Windows, and Linux.
"""

import math

from .action_schema_types import INDICES, boolean, enum, nullable, number, obj
from .action_selectors import FACE_SELECTOR
from .refusal_codes import RefusalError

SHADE_MODES = ("SMOOTH", "FLAT", "AUTO_SMOOTH")

OBJECT_SHADE_SCHEMA = obj({
    "mode": enum(SHADE_MODES, "SMOOTH"),
    "angle_deg": number(0.0, 180.0, 30.0),
    "keep_sharp_edges": boolean(True),
    "face_indices": nullable(INDICES),
    "face_selector": FACE_SELECTOR,
}, required=("mode",))

OBJECT_SHADE_NOTE = (
    "Set mesh shading natively (mode: SMOOTH, FLAT, or AUTO_SMOOTH with angle_deg) on all faces or a face subset "
    "without operator_run."
)


def apply_object_shade(context, obj_target, operation):
    """Apply SMOOTH, FLAT, or AUTO_SMOOTH shading to a staged mesh object."""
    import bmesh
    from .action_context import _face_selection, _mesh, _readback

    mesh = _mesh(context, obj_target)
    params = operation["parameters"]
    mode = str(params.get("mode") or "SMOOTH").upper()
    angle_deg = float(params.get("angle_deg", 30.0))
    if mode not in SHADE_MODES:
        raise RefusalError(f"object_shade mode must be one of {', '.join(SHADE_MODES)}", code="VALIDATION")
    if not math.isfinite(angle_deg) or not (0.0 <= angle_deg <= 180.0):
        raise RefusalError("object_shade angle_deg must be between 0 and 180", code="VALIDATION")

    poly_count = len(mesh.polygons)
    if poly_count == 0:
        return _readback(obj_target, operation, mode=mode, shaded_faces=0, sharp_edges=0)

    has_subset = params.get("face_indices") is not None or params.get("face_selector") is not None
    selected_indices = None
    if has_subset:
        selected_indices = set(_face_selection(mesh, {
            "face_indices": params.get("face_indices") or [],
            "face_selector": params.get("face_selector"),
        }))
        if not selected_indices:
            raise RefusalError("object_shade face selection matched zero faces", code="VALIDATION")

    sharp_edges = 0
    if mode in ("SMOOTH", "FLAT"):
        smooth_val = (mode == "SMOOTH")
        keep_sharp = bool(params.get("keep_sharp_edges", True))
        if selected_indices is None:
            mesh.polygons.foreach_set("use_smooth", [smooth_val] * poly_count)
            if (not keep_sharp) and len(mesh.edges) > 0 and hasattr(mesh.edges, "foreach_set"):
                try:
                    mesh.edges.foreach_set("use_edge_sharp", [False] * len(mesh.edges))
                except (RuntimeError, TypeError, AttributeError):
                    pass
            shaded_faces = poly_count
        else:
            for idx in selected_indices:
                mesh.polygons[idx].use_smooth = smooth_val
            shaded_faces = len(selected_indices)
        mesh.update()
        return _readback(obj_target, operation, mode=mode, shaded_faces=shaded_faces, sharp_edges=0)

    # AUTO_SMOOTH: set target faces smooth and mark boundary/dihedral edges sharper than angle_deg as sharp.
    threshold_rad = math.radians(angle_deg)
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.faces.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        target_faces = [bm.faces[i] for i in selected_indices] if selected_indices is not None else list(bm.faces)
        target_set = set(target_faces)
        for face in target_faces:
            face.smooth = True
        touched_edges = set()
        for face in target_faces:
            for edge in face.edges:
                touched_edges.add(edge)
        for edge in touched_edges:
            linked = [f for f in edge.link_faces if f in target_set]
            if len(edge.link_faces) == 2 and len(linked) >= 1:
                try:
                    dihedral = edge.calc_face_angle(0.0)
                except ValueError:
                    dihedral = 0.0
                is_sharp = dihedral > threshold_rad
                edge.smooth = not is_sharp
                if is_sharp:
                    sharp_edges += 1
            elif len(edge.link_faces) != 2:
                edge.smooth = True
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()
    return _readback(
        obj_target, operation,
        mode=mode, angle_deg=angle_deg,
        shaded_faces=len(selected_indices) if selected_indices is not None else poly_count,
        sharp_edges=sharp_edges,
    )
