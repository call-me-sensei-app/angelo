# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""3D Manufacturing Format (.3mf) exporter and read-back verifier (NO_NUMPY_OK for pure writer/verifier).

Implements the 3MF Core Specification + Materials & Properties Extension (base materials and deduplicated
POINT/CORNER vertex color groups) for modern 3D printing slicers (Bambu Studio, PrusaSlicer, OrcaSlicer, Cura).
"""

import datetime
import os
import time
import xml.etree.ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from . import app_version
from .extra_exports_common import atomic_write_and_verify, fmt_float, resolve_export_path, xml_escape
from .vrm_spec import linear_to_srgb

NS_CORE = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
NS_MAT = "http://schemas.microsoft.com/3dmanufacturing/material/2015/02"
NS_RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
NS_TYPES = "http://schemas.openxmlformats.org/package/2006/content-types"

UNIT_SCALES = {
    "millimeter": 1000.0,
    "centimeter": 100.0,
    "meter": 1.0,
    "inch": 1.0 / 0.0254,
}


def _rgba_hex(rgba):
    r = max(0, min(255, int(round(linear_to_srgb(rgba[0]) * 255.0))))
    g = max(0, min(255, int(round(linear_to_srgb(rgba[1]) * 255.0))))
    b = max(0, min(255, int(round(linear_to_srgb(rgba[2]) * 255.0))))
    a = max(0, min(255, int(round(max(0.0, min(1.0, float(rgba[3] if len(rgba) > 3 else 1.0))) * 255.0))))
    return f"#{r:02X}{g:02X}{b:02X}{a:02X}"


def _count_non_manifold_edges(triangles):
    """Count boundary, non-manifold, or inconsistently wound directed half-edges."""
    undir, directed = {}, {}
    for a, b, c in triangles:
        for u, v in ((a, b), (b, c), (c, a)):
            key = (u, v) if u < v else (v, u)
            undir[key] = undir.get(key, 0) + 1
            directed[(u, v)] = directed.get((u, v), 0) + 1
    bad = 0
    for (u, v), cnt in undir.items():
        if cnt != 2 or directed.get((u, v), 0) != 1 or directed.get((v, u), 0) != 1:
            bad += 1
    return bad


def build_3mf_model_xml(objects, materials, *, unit="millimeter", title="Angelo Model"):
    """Build ``3D/3dmodel.model`` UTF-8 XML bytes from plain mesh dictionaries.

    Each item in ``objects``: ``{name, vertices: [(x,y,z)], triangles: [(i0,i1,i2, mat_idx)],
    vertex_colors?: [(r,g,b,a)], corner_colors?: [(c0,c1,c2)], transform?: [12 floats]}``.
    """
    has_vcol = any(o.get("vertex_colors") or o.get("corner_colors") for o in objects)
    mat_ns = f' xmlns:m="{NS_MAT}"' if has_vcol else ""
    today = datetime.date.today().isoformat()
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<model unit="{xml_escape(unit)}" xml:lang="en-US" xmlns="{NS_CORE}"{mat_ns}>',
        f'  <metadata name="Title">{xml_escape(title)}</metadata>',
        f'  <metadata name="Application">Angelo {xml_escape(app_version.current())}</metadata>',
        f'  <metadata name="CreationDate">{today}</metadata>',
        '  <resources>',
    ]
    next_id = 1
    base_mat_id = None
    if materials:
        base_mat_id = next_id
        next_id += 1
        lines.append(f'    <basematerials id="{base_mat_id}">')
        for mat in materials:
            lines.append(f'      <base name="{xml_escape(mat["name"])}" displaycolor="{_rgba_hex(mat["color"])}" />')
        lines.append('    </basematerials>')

    build_items = []
    for obj in objects:
        verts = obj.get("vertices") or ()
        raw_tris = obj.get("triangles") or ()
        if not verts or not raw_tris:
            continue
        raw_ccols = obj.get("corner_colors")
        vcols = obj.get("vertex_colors")
        use_ccols = bool(raw_ccols and len(raw_ccols) == len(raw_tris))
        use_vcols = bool(not use_ccols and vcols and len(vcols) == len(verts))

        # Filter degenerate triangles while preserving aligned corner colors.
        tris, tri_color_idx = [], []
        palette, pal_map = [], {}

        def intern_col(rgba):
            hx = _rgba_hex(rgba)
            ci = pal_map.get(hx)
            if ci is None:
                ci = len(palette)
                pal_map[hx] = ci
                palette.append(hx)
            return ci

        for ti, tri in enumerate(raw_tris):
            i0, i1, i2 = int(tri[0]), int(tri[1]), int(tri[2])
            if i0 == i1 or i1 == i2 or i2 == i0:
                continue
            mi = int(tri[3]) if len(tri) > 3 else -1
            tris.append((i0, i1, i2, mi))
            if use_ccols:
                c0, c1, c2 = raw_ccols[ti]
                tri_color_idx.append((intern_col(c0), intern_col(c1), intern_col(c2)))
            elif use_vcols:
                tri_color_idx.append((intern_col(vcols[i0]), intern_col(vcols[i1]), intern_col(vcols[i2])))
        if not tris:
            continue

        col_grp_id = None
        if palette:
            col_grp_id = next_id
            next_id += 1
            lines.append(f'    <m:colorgroup id="{col_grp_id}">')
            for hx in palette:
                lines.append(f'      <m:color color="{hx}" />')
            lines.append('    </m:colorgroup>')

        obj_id = next_id
        next_id += 1
        default_pid = col_grp_id if col_grp_id is not None else base_mat_id
        pid_attr = f' pid="{default_pid}" pindex="0"' if default_pid is not None else ""
        lines.append(f'    <object id="{obj_id}" name="{xml_escape(obj["name"])}" type="model"{pid_attr}>')
        lines.append('      <mesh>')
        lines.append('        <vertices>')
        for x, y, z in verts:
            lines.append(f'          <vertex x="{fmt_float(x)}" y="{fmt_float(y)}" z="{fmt_float(z)}" />')
        lines.append('        </vertices>')
        lines.append('        <triangles>')
        for ti, (i0, i1, i2, mi) in enumerate(tris):
            if col_grp_id is not None:
                c0, c1, c2 = tri_color_idx[ti]
                lines.append(f'          <triangle v1="{i0}" v2="{i1}" v3="{i2}" pid="{col_grp_id}" p1="{c0}" p2="{c1}" p3="{c2}" />')
            elif base_mat_id is not None and 0 <= mi < len(materials):
                lines.append(f'          <triangle v1="{i0}" v2="{i1}" v3="{i2}" pid="{base_mat_id}" p1="{mi}" />')
            else:
                lines.append(f'          <triangle v1="{i0}" v2="{i1}" v3="{i2}" />')
        lines.append('        </triangles>')
        lines.append('      </mesh>')
        lines.append('    </object>')
        build_items.append((obj_id, obj.get("transform")))

    lines.append('  </resources>')
    lines.append('  <build>')
    for oid, xform in build_items:
        if xform and len(xform) == 12:
            t_str = " ".join(fmt_float(v) for v in xform)
            lines.append(f'    <item objectid="{oid}" transform="{t_str}" />')
        else:
            lines.append(f'    <item objectid="{oid}" />')
    lines.append('  </build>')
    lines.append('</model>')
    return "\n".join(lines).encode("utf-8")


def write_3mf_archive(filepath, objects, materials, *, unit="millimeter", title="Angelo Model"):
    """Write a complete 3MF OPC ZIP package to ``filepath``."""
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<Types xmlns="{NS_TYPES}">\n'
        '  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml" />\n'
        '  <Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml" />\n'
        '</Types>\n'
    ).encode("utf-8")
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<Relationships xmlns="{NS_RELS}">\n'
        '  <Relationship Target="/3D/3dmodel.model" Id="rel0" '
        'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel" />\n'
        '</Relationships>\n'
    ).encode("utf-8")
    model_xml = build_3mf_model_xml(objects, materials, unit=unit, title=title)
    os.makedirs(os.path.dirname(os.path.abspath(filepath)), exist_ok=True)
    with ZipFile(filepath, "w", compression=ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("3D/3dmodel.model", model_xml)
    return os.path.getsize(filepath)


def verify_3mf_file(filepath):
    """Read back a written ``.3mf`` ZIP and verify OPC parts, XML schema, property refs, indices, and build items."""
    issues = []
    stats = {"objects": 0, "vertices": 0, "triangles": 0, "materials": 0, "unit": ""}
    try:
        with ZipFile(filepath, "r") as zf:
            names = set(zf.namelist())
            for req in ("[Content_Types].xml", "_rels/.rels", "3D/3dmodel.model"):
                if req not in names:
                    issues.append({"code": "3mf_missing_part", "severity": "error", "message": f"Missing {req}"})
            if "[Content_Types].xml" in names:
                ct_root = ET.fromstring(zf.read("[Content_Types].xml"))
                if not ct_root.tag.endswith("Types"):
                    issues.append({"code": "3mf_bad_content_types", "severity": "error", "message": "Invalid [Content_Types].xml"})
            if "_rels/.rels" in names:
                rel_root = ET.fromstring(zf.read("_rels/.rels"))
                targets = {r.attrib.get("Target", "").lstrip("/") for r in rel_root.findall(f"{{{NS_RELS}}}Relationship")}
                if "3D/3dmodel.model" not in targets:
                    issues.append({"code": "3mf_bad_rels", "severity": "error", "message": "Missing 3D/3dmodel.model relationship"})
            if "3D/3dmodel.model" in names:
                root = ET.fromstring(zf.read("3D/3dmodel.model"))
                stats["unit"] = root.attrib.get("unit", "")
                res = root.find(f"{{{NS_CORE}}}resources")
                bld = root.find(f"{{{NS_CORE}}}build")
                if res is None or bld is None:
                    issues.append({"code": "3mf_missing_sections", "severity": "error", "message": "Missing resources or build"})
                else:
                    prop_sizes = {}
                    for bm in res.findall(f"{{{NS_CORE}}}basematerials"):
                        cnt = len(bm.findall(f"{{{NS_CORE}}}base"))
                        stats["materials"] += cnt
                        prop_sizes[bm.attrib.get("id")] = cnt
                    for cg in res.findall(f"{{{NS_MAT}}}colorgroup"):
                        prop_sizes[cg.attrib.get("id")] = len(cg.findall(f"{{{NS_MAT}}}color"))
                    obj_ids = set()
                    for obj in res.findall(f"{{{NS_CORE}}}object"):
                        oid = obj.attrib.get("id")
                        obj_ids.add(oid)
                        opid = obj.attrib.get("pid")
                        if opid is not None and opid not in prop_sizes:
                            issues.append({"code": "3mf_bad_pid", "severity": "error", "message": f"Object pid {opid} not defined"})
                        mesh = obj.find(f"{{{NS_CORE}}}mesh")
                        if mesh is None:
                            continue
                        verts = mesh.find(f"{{{NS_CORE}}}vertices")
                        tris = mesh.find(f"{{{NS_CORE}}}triangles")
                        nv = len(verts) if verts is not None else 0
                        nt = len(tris) if tris is not None else 0
                        stats["objects"] += 1
                        stats["vertices"] += nv
                        stats["triangles"] += nt
                        if tris is not None:
                            for tri in tris:
                                v1, v2, v3 = int(tri.attrib["v1"]), int(tri.attrib["v2"]), int(tri.attrib["v3"])
                                if not (0 <= v1 < nv and 0 <= v2 < nv and 0 <= v3 < nv):
                                    issues.append({"code": "3mf_tri_oob", "severity": "error", "message": "Triangle index OOB"})
                                    break
                                if v1 == v2 or v2 == v3 or v3 == v1:
                                    issues.append({"code": "3mf_degen_tri", "severity": "error", "message": "Degenerate triangle"})
                                    break
                                tpid = tri.attrib.get("pid") or opid
                                if tpid is not None and any(a in tri.attrib for a in ("p1", "p2", "p3")):
                                    lim = prop_sizes.get(tpid, 0)
                                    for a in ("p1", "p2", "p3"):
                                        if a in tri.attrib and not (0 <= int(tri.attrib[a]) < lim):
                                            issues.append({"code": "3mf_prop_oob", "severity": "error", "message": f"Triangle {a} out of range"})
                                            break
                    items = bld.findall(f"{{{NS_CORE}}}item")
                    if not items:
                        issues.append({"code": "3mf_empty_build", "severity": "error", "message": "No build items"})
                    for item in items:
                        if item.attrib.get("objectid") not in obj_ids:
                            issues.append({"code": "3mf_bad_build_ref", "severity": "error", "message": "Build item references missing object"})
    except Exception as exc:
        issues.append({"code": "3mf_readback_error", "severity": "error", "message": str(exc)})
    errors = sum(1 for i in issues if i["severity"] == "error")
    return {"verified": errors == 0, "verdict": "clean" if not issues else ("errors" if errors else "warnings"),
            "bytes": os.path.getsize(filepath) if os.path.isfile(filepath) else 0, "issues": issues, "stats": stats}


def _material_color(mat):
    if mat is None:
        return (0.8, 0.8, 0.8, 1.0)
    tree = getattr(mat, "node_tree", None)
    if tree is not None:
        for nd in tree.nodes:
            if nd.type == "BSDF_PRINCIPLED":
                bc = nd.inputs["Base Color"].default_value
                alp = float(nd.inputs["Alpha"].default_value) if "Alpha" in nd.inputs else 1.0
                return (float(bc[0]), float(bc[1]), float(bc[2]), alp)
            if nd.type in ("BSDF_TOON", "EMISSION"):
                return tuple(float(c) for c in nd.inputs["Color"].default_value[:4])
    return tuple(float(c) for c in mat.diffuse_color[:4])


def export_3mf(window, filepath, *, unit="millimeter", selection_only=False, apply_modifiers=True,
               export_vertex_colors=False, global_scale=1.0, objects=None, scene=None):
    """Export scene meshes to a verified 3MF file without modifying the Angelo scene."""
    from .engine_export_state import preserve
    from .v300_path_guard import require_write_path

    filepath = str(require_write_path(resolve_export_path(filepath)))
    started = time.perf_counter()
    if unit not in UNIT_SCALES:
        raise ValueError(f"Unsupported 3MF unit: {unit}")

    with preserve(window, object_mode=True) as context:
        scn = scene if scene is not None else context.scene
        layer = scn.view_layers[0] if (scene is not None and scn.view_layers) else context.view_layer
        unit_factor = float(scn.unit_settings.scale_length if scn.unit_settings.system != "NONE" else 1.0)
        scale = UNIT_SCALES[unit] * unit_factor * float(global_scale)
        if apply_modifiers:
            layer.update()
            depsgraph = layer.depsgraph
            depsgraph.update()
        else:
            depsgraph = None
        selected = set(getattr(context, "selected_objects", None) or ())

        materials, mat_idx_map, out_objects = [], {}, []
        non_manifold_total = 0

        pool = list(objects) if objects is not None else list(scn.objects)
        for obj in pool:
            if obj.type != "MESH":
                continue
            if objects is None and not obj.visible_get(view_layer=layer):
                continue
            if objects is None and selection_only and obj not in selected:
                continue
            eval_obj = obj.evaluated_get(depsgraph) if depsgraph is not None else obj
            mesh = eval_obj.to_mesh() if apply_modifiers else obj.data
            try:
                mesh.calc_loop_triangles()
                if not mesh.loop_triangles:
                    continue
                slot_mats = [s.material for s in obj.material_slots] if obj.material_slots else list(mesh.materials)
                slot_map = []
                for mat in slot_mats:
                    if mat is None:
                        slot_map.append(-1)
                        continue
                    if mat.name not in mat_idx_map:
                        mat_idx_map[mat.name] = len(materials)
                        materials.append({"name": mat.name, "color": _material_color(mat)})
                    slot_map.append(mat_idx_map[mat.name])

                wmat = obj.matrix_world
                verts = [(p.x * scale, p.y * scale, p.z * scale) for v in mesh.vertices for p in (wmat @ v.co,)]
                flip = wmat.determinant() < 0.0
                order = (0, 2, 1) if flip else (0, 1, 2)

                ca = None
                if export_vertex_colors and mesh.color_attributes:
                    ca = mesh.color_attributes.active_color or mesh.color_attributes[0]
                is_corner_ca = bool(ca is not None and ca.domain == "CORNER" and len(ca.data) == len(mesh.loops))
                is_point_ca = bool(ca is not None and ca.domain == "POINT" and len(ca.data) == len(mesh.vertices))
                vcols = [tuple(float(c) for c in d.color[:4]) for d in ca.data] if is_point_ca else None
                ccols = [] if is_corner_ca else None

                tris = []
                for lt in mesh.loop_triangles:
                    i0, i1, i2 = int(lt.vertices[order[0]]), int(lt.vertices[order[1]]), int(lt.vertices[order[2]])
                    if i0 == i1 or i1 == i2 or i2 == i0:
                        continue
                    mi = slot_map[lt.material_index] if 0 <= lt.material_index < len(slot_map) else -1
                    tris.append((i0, i1, i2, mi))
                    if is_corner_ca:
                        l0, l1, l2 = int(lt.loops[order[0]]), int(lt.loops[order[1]]), int(lt.loops[order[2]])
                        ccols.append((tuple(float(c) for c in ca.data[l0].color[:4]),
                                      tuple(float(c) for c in ca.data[l1].color[:4]),
                                      tuple(float(c) for c in ca.data[l2].color[:4])))
                if not tris:
                    continue
                non_manifold_total += _count_non_manifold_edges([(t[0], t[1], t[2]) for t in tris])
                out_objects.append({
                    "name": obj.name, "vertices": verts, "triangles": tris,
                    "vertex_colors": vcols, "corner_colors": ccols,
                })
            finally:
                if apply_modifiers:
                    eval_obj.to_mesh_clear()

        if not out_objects:
            raise ValueError("No visible mesh geometry to export as 3MF.")
        title = os.path.splitext(os.path.basename(filepath))[0] or scn.name
        readback, size = atomic_write_and_verify(
            filepath,
            lambda p: write_3mf_archive(p, out_objects, materials, unit=unit, title=title),
            verify_3mf_file,
            label="3MF",
        )

    readback["stats"]["non_manifold_edges"] = non_manifold_total
    if non_manifold_total > 0:
        readback["issues"].append({
            "code": "3mf_non_manifold", "severity": "warn",
            "message": f"Mesh contains {non_manifold_total} non-manifold or open boundary edges.",
        })
        if readback["verdict"] == "clean":
            readback["verdict"] = "warnings"
    return {
        "format": "3MF", "verified": readback["verified"], "verdict": readback["verdict"],
        "bytes": size, "export_ms": round((time.perf_counter() - started) * 1000.0, 1),
        "readback": readback, "stats": readback["stats"],
    }
