# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Mesh shape-key local extents and Curve/Surface collider work bounds for Flesh."""

def _coordinates(points):
    import numpy
    if hasattr(points, "foreach_get"):   # Blender's own float buffer, copied once.
        values = numpy.empty(len(points) * 3, dtype=numpy.float32)
        points.foreach_get("co", values)
        return values.reshape(-1, 3).astype(numpy.float64)
    return numpy.array([tuple(point.co) for point in points], dtype=numpy.float64).reshape(-1, 3)


def _vertex_group_weights(obj, name, count):
    """Blender's ``get_weights_array`` (key.cc:791): ``("full", None)`` when unnamed or missing on ``obj``;
    ``("weights", col)`` from vertex weights; ``("uniform_0_or_1", None)`` when named group exists with no vertex
    entries (dvert may be null -> 1 or empty -> 0); ``("hull", None)`` for stand-ins without ``vertex_groups``."""
    import numpy
    if not name:
        return "full", None
    groups = getattr(obj, "vertex_groups", None)
    if groups is None:
        return "hull", None
    group = (groups.get(name) if hasattr(groups, "get")
             else next((item for item in groups if getattr(item, "name", None) == name), None))
    if group is None:
        return "full", None
    group_index, weights, has_any = group.index, numpy.zeros(count, dtype=numpy.float64), False
    for index, vertex in enumerate(obj.data.vertices):
        for item in getattr(vertex, "groups", ()):
            has_any = True
            if item.group == group_index:
                weights[index] = item.weight
                break
    return ("weights", weights.reshape(-1, 1)) if has_any else ("uniform_0_or_1", None)


def _local_extents(obj):
    """``(low, high)`` per axis of the mesh a first Voxel Remesh receives in local space (key.cc), or ``(None, None)``.
    Applies actual vertex group weights and Blender's missing-group full-weight fallback (tk-flesh9 MUST 2)."""
    import numpy
    from .flesh_bounds_math import _has_animation
    from .refusal_codes import RefusalError
    mesh = obj.data
    if _has_animation(mesh):
        raise RefusalError("FLESH collider %r: animated mesh data cannot bound Voxel Remesh before evaluation"
                           % obj.name[:64], code="UNSUPPORTED")
    count = len(mesh.vertices)
    if not count:
        return None, None
    key = getattr(mesh, "shape_keys", None)
    if key is not None and _has_animation(key):
        raise RefusalError("FLESH collider %r: animated shape keys cannot bound Voxel Remesh before evaluation"
                           % obj.name[:64], code="UNSUPPORTED")
    blocks = list(getattr(key, "key_blocks", None) or ()) if key is not None else []
    if not blocks:
        low = high = _coordinates(mesh.vertices)
    elif getattr(obj, "show_only_shape_key", False):
        locked = getattr(obj, "active_shape_key", None)
        locked = key.reference_key if (locked is None or locked.mute) else locked
        points = _coordinates(locked.data)
        if getattr(locked, "vertex_group", "") and locked != key.reference_key:
            kind, weights = _vertex_group_weights(obj, locked.vertex_group, count)
            if kind == "full":
                low = high = points
            else:
                base = _coordinates(key.reference_key.data)
                if kind == "weights" and len(weights) == len(points):
                    low = high = base + weights * (points - base)
                elif kind == "uniform_0_or_1":
                    span = numpy.maximum(points.max(axis=0) - points.min(axis=0), base.max(axis=0) - base.min(axis=0))
                    return [0.0, 0.0, 0.0], span.tolist()
                else:
                    low, high = numpy.minimum(points, base), numpy.maximum(points, base)
        else:
            low = high = points
    elif not key.use_relative:
        if any(block.interpolation != "KEY_LINEAR" for block in blocks):
            raise RefusalError("FLESH collider %r: a Voxel Remesh over absolute shape keys with curved "
                               "interpolation is not supported in this version" % obj.name[:64], code="UNSUPPORTED")
        low = high = _coordinates(blocks[0].data)
        for block in blocks[1:]:
            points = _coordinates(block.data)
            low, high = numpy.minimum(low, points), numpy.maximum(high, points)
    else:
        reference = key.reference_key
        base = _coordinates(reference.data)
        low, high, uniform_terms, weight_cache = base.copy(), base.copy(), [], {}
        for block in blocks:
            if block == reference or block.mute or not block.value or block.relative_key is None:
                continue
            term = block.value * (_coordinates(block.data) - _coordinates(block.relative_key.data))
            vg_name = getattr(block, "vertex_group", "")
            if vg_name not in weight_cache:
                weight_cache[vg_name] = _vertex_group_weights(obj, vg_name, count)
            kind, weights = weight_cache[vg_name]
            if kind == "full" or (kind == "weights" and len(weights) == len(term)):
                delta = term if kind == "full" else weights * term
                low, high = low + delta, high + delta
            elif kind == "uniform_0_or_1":
                uniform_terms.append(term)
            else:
                low, high = low + numpy.minimum(term, 0.0), high + numpy.maximum(term, 0.0)
        if uniform_terms:
            delta = sum(uniform_terms)
            if not (numpy.isfinite(low).all() and numpy.isfinite(high).all() and numpy.isfinite(delta).all()):
                raise RefusalError("FLESH collider %r: mesh coordinates are not finite" % obj.name[:64],
                                   code="VALIDATION")
            span = numpy.maximum(high.max(axis=0) - low.min(axis=0),
                                 (high + delta).max(axis=0) - (low + delta).min(axis=0))
            if not numpy.isfinite(span).all():
                raise RefusalError("FLESH collider %r: mesh extents are not finite" % obj.name[:64], code="VALIDATION")
            return [0.0, 0.0, 0.0], span.tolist()
    if not (numpy.isfinite(low).all() and numpy.isfinite(high).all()):
        raise RefusalError("FLESH collider %r: mesh coordinates are not finite" % obj.name[:64], code="VALIDATION")
    return low.min(axis=0).tolist(), high.max(axis=0).tolist()



def curve_collider_work(obj):
    """Modifier-free Curve collider loop-scale mesh bound from spline positions, ring points, caps, and emitted fills."""
    from .refusal_codes import RefusalError
    data, name = obj.data, obj.name[:64]
    mode = getattr(data, "bevel_mode", "ROUND")
    profile = data.bevel_object if mode == "OBJECT" else None
    helpers = [helper for helper in (profile, data.taper_object) if helper is not None]
    unsupported = ("its modifiers" if len(obj.modifiers) else
                   "a profile bevel" if mode == "PROFILE" else
                   "a bevel or taper object that is not a modifier-free Curve"
                   if any(helper.type != "CURVE" or len(helper.modifiers) for helper in helpers) else None)
    fill_mode = getattr(data, "fill_mode", "NONE")
    two_d = getattr(data, "dimensions", "3D") == "2D" and fill_mode != "NONE"
    if unsupported:
        raise RefusalError("FLESH collider %r: a Curve collider with %s is not supported in this version"
                           % (name, unsupported), code="UNSUPPORTED")
    delaunay = getattr(data, "fill_solver", "CDT") != "SWEEP_LINE"
    fill_side = lambda outline: 12 * (outline + (outline * (outline - 1) // 2 if delaunay else 0))
    fill = lambda outline: 2 * fill_side(outline)
    if profile is not None:   # Its outline's samples are each ring's points (curve_bevel_make_from_object); a
        ring = max(1, sum(_spline_positions(profile.data, spline) for spline in profile.data.splines))   # taper
        swept = (getattr(profile.data, "extrude", 0.0) == 0.0 and getattr(profile.data, "bevel_depth", 0.0) == 0.0
                 and len(profile.data.splines) > 0)
    else:   # object scales the rings it makes without adding any (tk-flesh4 MUST 6).
        ring = 4 * (data.bevel_resolution + 1) + 2 if data.bevel_depth > 0 else (2 if data.extrude > 0 else 1)
        swept = data.bevel_depth != 0.0 or data.extrude != 0.0
    total, groups, cyclic_groups = 0, {}, {}
    for spline in data.splines:
        positions = _spline_positions(data, spline)
        group = getattr(spline, "material_index", 0)
        groups[group] = groups.get(group, 0) + positions
        if getattr(spline, "use_cyclic_u", False):
            cyclic_groups[group] = cyclic_groups.get(group, 0) + positions
        total += 4 * positions * (ring + 2) + 10 * ring + 8   # Caps: two ring n-gons and their corners (Fable).
        if profile is not None and getattr(data, "use_fill_caps", False) and not getattr(spline, "use_cyclic_u", False):
            # Fill Caps fills the profile's outlines at each end of an open path, each end its own fill (displist.cc
            # curve_to_displist), so a crossing profile is charged per end (review tk-flesh7 MUST 2).
            total += 2 * fill(ring)
    if two_d:
        if swept:
            # Sweep branch (displist.cc:170,247,1563): open profiles (and 2-sample cyclic Poly/Bezier -> DL_SEGM) fill.
            def _open_profile(s):
                if not getattr(s, "use_cyclic_u", False) or (getattr(s, "type", "") == "POLY" and len(s.points) == 2):
                    return True
                if getattr(s, "type", "") == "BEZIER" and len(s.bezier_points) == 2:
                    r0 = max(getattr(s, "resolution_u", 1), 1)
                    r = min(r0, getattr(profile.data, "render_resolution_u", 0) or r0)
                    a, b = s.bezier_points
                    return (1 if getattr(a, "handle_right_type", "") == "VECTOR" and getattr(b, "handle_left_type", "") == "VECTOR" else r) + (
                        1 if getattr(b, "handle_right_type", "") == "VECTOR" and getattr(a, "handle_left_type", "") == "VECTOR" else r) == 2
                return False
            open_parts = sum(_open_profile(s) for s in profile.data.splines) if profile is not None else 1
            sides = 2 if fill_mode == "BOTH" else (1 if fill_mode in ("FRONT", "BACK") else 0)
            if open_parts and sides:
                for outline in cyclic_groups.values():
                    total += sides * fill_side(open_parts * outline)
        else:
            for outline in groups.values():
                total += fill(outline)
    return total


def _spline_positions(data, spline):
    """The points Blender samples along a curve spline: a Bezier's or NURBS's points times the larger of its viewport
    and render resolutions (A4), plus one; a Poly's points."""
    points = len(spline.bezier_points) if spline.type == "BEZIER" else len(spline.points)
    if spline.type == "POLY":
        return points
    return points * max(spline.resolution_u, getattr(data, "render_resolution_u", 0) or 0, 1) + 1


def surface_collider_work(obj):
    """A modifier-free NURBS Surface collider's mesh bound: per spline a grid of ``nu × nv`` points (points times
    the resolution along each direction, plus one), quads between them: ``4·nu·nv + 2·(nu + nv) + 8``."""
    from .refusal_codes import RefusalError
    if len(obj.modifiers):
        raise RefusalError("FLESH collider %r: a Surface collider with modifiers is not supported in this version"
                           % obj.name[:64], code="UNSUPPORTED")
    total = 0
    for spline in obj.data.splines:
        data = obj.data   # Held at the larger of the viewport and render resolutions (A4).
        nu = spline.point_count_u * max(1, spline.resolution_u, getattr(data, "render_resolution_u", 0) or 0) + 1
        nv = spline.point_count_v * max(1, spline.resolution_v, getattr(data, "render_resolution_v", 0) or 0) + 1
        total += 4 * nu * nv + 2 * (nu + nv) + 8
    return total


