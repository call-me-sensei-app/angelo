# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""GIS/GeoPackage/GeoJSON/KML/GPX source resolution & 3D mesh builders for ``arch_drawing_site_ops``."""

import hashlib
import math
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector

from .refusal_codes import RefusalError
from .v300_path_guard import require_read_path


def materialize_road_ribbons(scene, roads):
    bm = bmesh.new()
    for road in roads:
        pts = road.get("points") or ()
        if len(pts) < 2:
            continue
        hw = float(road.get("width_m", 6.0)) * 0.5
        for i in range(len(pts) - 1):
            x0, y0, z0 = pts[i]
            x1, y1, z1 = pts[i + 1]
            dx, dy = x1 - x0, y1 - y0
            seg_len = math.hypot(dx, dy)
            if seg_len < 1e-4:
                continue
            nx, ny = -dy / seg_len * hw, dx / seg_len * hw
            z_off = 0.05
            v0 = bm.verts.new((x0 + nx, y0 + ny, z0 + z_off))
            v1 = bm.verts.new((x0 - nx, y0 - ny, z0 + z_off))
            v2 = bm.verts.new((x1 - nx, y1 - ny, z1 + z_off))
            v3 = bm.verts.new((x1 + nx, y1 + ny, z1 + z_off))
            try:
                bm.faces.new((v0, v1, v2, v3))
            except ValueError:
                pass
    if not bm.faces:
        bm.free()
        return None
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    me = bpy.data.meshes.new("Angelo_SiteRoads_Mesh")
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new("Angelo_SiteRoads", me)
    ob["angelo_ifc_class"] = "IFCROAD"
    scene.collection.objects.link(ob)
    return ob


def materialize_site_points(scene, points):
    if not points:
        return None
    bm = bmesh.new()
    for pt in points[:2048]:
        x, y, z = pt["pos"]
        bm.verts.new((x, y, z))
    me = bpy.data.meshes.new("Angelo_SitePoints_Mesh")
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new("Angelo_SitePoints", me)
    ob["angelo_ifc_class"] = "IFCSITE"
    ob["angelo_gis_point_count"] = len(points)
    scene.collection.objects.link(ob)
    return ob


def resolve_gis_source(p, controller=None):
    """Resolve GIS bytes from chat attachment ``reference``, granted ``context_path``, or vetted ``gis_path``.

    Returns ``(data_bytes, display_name, sha256_hex, fallback_path_or_None)``. Never leaks host paths for
    chat attachments or context-folder files.
    """
    from . import gis_geopackage

    ref_id = str(p.get("reference") or "").strip()
    ctx_path = str(p.get("context_path") or "").strip()
    raw_path = str(p.get("gis_path") or p.get("geojson_path") or "").strip()
    chosen = sum(bool(x) for x in (ref_id, ctx_path, raw_path))
    if chosen == 0:
        raise RefusalError(
            f"{p.get('operation', 'GIS operation')} requires reference, context_path, gis_path, or geojson_path",
            code="VALIDATION",
        )
    if chosen > 1:
        raise RefusalError("Specify only one GIS source: reference, context_path, or gis_path", code="VALIDATION")

    if ref_id:
        if controller is None:
            raise RefusalError("Chat reference GIS imports require an active chat controller", code="VALIDATION")
        from . import attachment_file
        if getattr(controller, "external_client", ""):
            raise RefusalError(attachment_file.EXTERNAL_REFERENCE_REFUSED, code="UNSUPPORTED")
        record = attachment_file.attached(controller, ref_id)
        if record is None:
            raise RefusalError(attachment_file.NOT_ATTACHED, code="VALIDATION")
        try:
            snap = attachment_file.own_references(controller).checked_path(record)
            data, sha, _fmt = gis_geopackage.read_gis_file_verified(snap)
        except (ValueError, OSError, gis_geopackage.GISError) as err:
            raise RefusalError(f"Unable to read attached GIS reference: {err}", code="VALIDATION") from err
        return data, str(record.get("name") or snap.name), sha, None

    if ctx_path:
        if controller is None:
            raise RefusalError("Context-folder GIS imports require an active chat controller", code="VALIDATION")
        from . import context_folder, context_folder_host
        folder_name = str(p.get("context_folder") or "").strip() or None
        chosen_rec, folder_or_err = context_folder_host.resolve(controller, folder_name)
        if chosen_rec is None:
            raise RefusalError(str(folder_or_err), code="READ_ONLY")
        chat_id = controller.state["id"]
        ws = context_folder.ReadOnlyFolder(folder_or_err, grant=f"{chat_id}/{chosen_rec['id']}")
        suffix = Path(ctx_path).suffix.lower()
        limit = gis_geopackage.MAX_GPKG_BYTES if suffix == ".gpkg" else gis_geopackage.MAX_TEXT_GIS_BYTES
        try:
            data = ws.read_file(ctx_path, limit=limit)
        except (ValueError, OSError) as err:
            raise RefusalError(context_folder.path_free(str(err), folder_or_err), code="VALIDATION") from err
        return data, Path(ctx_path).name, hashlib.sha256(data).hexdigest(), None

    gfp = require_read_path(raw_path, forbid_symlinks=True)
    try:
        data, sha, _fmt = gis_geopackage.read_gis_file_verified(gfp)
    except gis_geopackage.GISError as err:
        raise RefusalError(str(err), code="VALIDATION") from err
    return data, gfp.name, sha, gfp


def add_extruded_footprint(bm, outer, holes, h_m, base_z):
    """Extrude a footprint polygon (with optional interior courtyard holes) into ``bm``.

    Returns ``(ok, holes_used)``; deletes any partially created vertices on failure so no orphan geometry leaks.
    """
    created_vs = []
    created_fs = 0
    try:
        all_rings = [outer, *(holes or ())]
        ring_base, ring_top, flat_base, flat_top = [], [], [], []
        for ring in all_rings:
            bvs = [bm.verts.new((x, y, base_z)) for x, y in ring]
            tvs = [bm.verts.new((x, y, base_z + h_m)) for x, y in ring]
            created_vs.extend(bvs)
            created_vs.extend(tvs)
            ring_base.append(bvs)
            ring_top.append(tvs)
            flat_base.extend(bvs)
            flat_top.extend(tvs)

        if holes:
            from mathutils.geometry import tessellate_polygon
            polys = [[Vector((x, y, 0.0)) for x, y in ring] for ring in all_rings]
            tris = tessellate_polygon(polys)
            if not tris:
                raise ValueError("Polygon with holes produced no tessellated triangles")
            for i0, i1, i2 in tris:
                try:
                    bm.faces.new((flat_base[i2], flat_base[i1], flat_base[i0]))
                    created_fs += 1
                except ValueError:
                    pass
                try:
                    bm.faces.new((flat_top[i0], flat_top[i1], flat_top[i2]))
                    created_fs += 1
                except ValueError:
                    pass
        else:
            bm.faces.new(list(reversed(ring_base[0])))
            bm.faces.new(ring_top[0])
            created_fs += 2

        for r_idx, (bvs, tvs) in enumerate(zip(ring_base, ring_top)):
            n = len(bvs)
            for i in range(n):
                j = (i + 1) % n
                quad = (bvs[i], bvs[j], tvs[j], tvs[i]) if r_idx == 0 else (bvs[j], bvs[i], tvs[i], tvs[j])
                try:
                    bm.faces.new(quad)
                    created_fs += 1
                except ValueError:
                    pass

        if created_fs == 0:
            raise ValueError("Degenerate footprint created no faces")
        return True, len(holes or ())
    except ValueError:
        alive = [v for v in created_vs if getattr(v, "is_valid", True)]
        if alive:
            bmesh.ops.delete(bm, geom=alive, context="VERTS")
        return False, 0


def build_buildings_object(scene, name, blds, gis_meta=None, layer_name=None):
    bm = bmesh.new()
    imported = holes_preserved = skipped_invalid = 0
    for bld in blds:
        ok, h_used = add_extruded_footprint(
            bm, bld["ring"], bld.get("holes") or (), float(bld["height_m"]), float(bld.get("base_z_m", 0.0)),
        )
        if ok:
            imported += 1
            holes_preserved += h_used
        else:
            skipped_invalid += 1
    if not bm.faces:
        bm.free()
        return None, imported, holes_preserved, skipped_invalid
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    me = bpy.data.meshes.new(f"{name}_Mesh")
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(name, me)
    ob["angelo_ifc_class"] = "IFCSITE"
    if layer_name:
        ob["angelo_gis_layer"] = str(layer_name)
    if gis_meta:
        ob["angelo_gis_format"] = str(gis_meta["gis_format"])
        if gis_meta.get("srid") is not None:
            ob["angelo_gis_srid"] = int(gis_meta["srid"])
        if gis_meta.get("crs"):
            ob["angelo_gis_crs"] = str(gis_meta["crs"])
        ob["angelo_gis_origin_x"] = float(gis_meta["origin"][0])
        ob["angelo_gis_origin_y"] = float(gis_meta["origin"][1])
    scene.collection.objects.link(ob)
    return ob, imported, holes_preserved, skipped_invalid


def extract_gis_for_op(p, controller=None):
    from . import gis_geopackage

    data, display_name, sha, fallback_path = resolve_gis_source(p, controller=controller)
    expected_sha = p.get("_source_sha256")
    if expected_sha and sha != expected_sha:
        raise RefusalError("The GIS source file changed after staging; re-run the import", code="STALE_CONTEXT")
    try:
        extracted = gis_geopackage.extract_site_geometry_from_bytes(
            data,
            display_name,
            layer=p.get("layer"),
            height_field=p.get("height_field"),
            default_height_m=float(p.get("default_height_m", 12.0)),
            road_width_m=float(p.get("road_width_m", 6.0)),
            origin=p.get("origin"),
            max_features=int(p.get("max_features", 2048)),
            offset=int(p.get("offset", 0) or 0),
            bbox=p.get("bbox"),
            fallback_path=fallback_path,
        )
    except gis_geopackage.GISError as err:
        raise RefusalError(str(err), code="VALIDATION") from err
    return extracted, sha
