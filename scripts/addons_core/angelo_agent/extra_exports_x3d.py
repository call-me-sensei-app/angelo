# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""X3D 3.3 (.x3d) exporter and read-back verifier (restores X3D export removed after Blender 4.1).

Supports IndexedFaceSet with compacted per-slot coordinates, per-corner normals, UV coordinates, POINT/CORNER
sRGB vertex colors, PBR-to-Appearance Material & ImageTexture mapping, lights, and perspective/orthographic
camera viewpoints. Pure-Python XML writer/verifier is NO_NUMPY_OK.
"""

import math
import os
import re
import time
import xml.etree.ElementTree as ET

from .extra_exports_common import (
    IdAllocator,
    atomic_write_and_verify,
    fmt_float,
    resolve_export_path,
    safe_texture_basename,
    xml_escape,
)
from .vrm_spec import linear_to_srgb
from .vrm_verify import default_forbidden_paths


def build_x3d_xml(shapes, *, lights=(), viewpoints=(), title="Angelo Scene"):
    """Build X3D 3.3 XML bytes from plain shape/light/viewpoint dictionaries."""
    needs_immersive = any(lt.get("kind") in ("POINT", "SPOT") for lt in lights) or any(
        vp.get("ortho") for vp in viewpoints
    )
    profile = "Immersive" if needs_immersive else "Interchange"
    defs = IdAllocator(allow_hyphen=False)

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<!DOCTYPE X3D PUBLIC "ISO//Web3D//DTD X3D 3.3//EN" "http://www.web3d.org/specifications/x3d-3.3.dtd">',
        f'<X3D profile="{profile}" version="3.3">',
        '  <head>',
        f'    <meta name="title" content="{xml_escape(title)}"/>',
        '    <meta name="generator" content="Angelo 3.0.0"/>',
        '  </head>',
        '  <Scene>',
    ]

    for vp in viewpoints:
        dname = defs.alloc(vp["name"], "VP")
        pos, ori = vp["position"], vp["orientation"]
        if vp.get("ortho"):
            hw = max(0.001, float(vp.get("ortho_half_w", 2.0)))
            hh = max(0.001, float(vp.get("ortho_half_h", 2.0)))
            lines.append(
                f'    <OrthoViewpoint DEF="{xml_escape(dname)}" description="{xml_escape(vp["name"])}" '
                f'position="{fmt_float(pos[0])} {fmt_float(pos[1])} {fmt_float(pos[2])}" '
                f'orientation="{fmt_float(ori[0])} {fmt_float(ori[1])} {fmt_float(ori[2])} {fmt_float(ori[3])}" '
                f'fieldOfView="{fmt_float(-hw)} {fmt_float(-hh)} {fmt_float(hw)} {fmt_float(hh)}"/>'
            )
        else:
            fov = max(0.01, min(math.pi - 0.01, float(vp.get("fov", 0.785398))))
            lines.append(
                f'    <Viewpoint DEF="{xml_escape(dname)}" description="{xml_escape(vp["name"])}" '
                f'position="{fmt_float(pos[0])} {fmt_float(pos[1])} {fmt_float(pos[2])}" '
                f'orientation="{fmt_float(ori[0])} {fmt_float(ori[1])} {fmt_float(ori[2])} {fmt_float(ori[3])}" '
                f'fieldOfView="{fmt_float(fov)}"/>'
            )

    for lt in lights:
        kind, col = lt["kind"], lt["color"]
        inten = max(0.0, min(1.0, float(lt.get("intensity", 1.0))))
        if kind == "SUN":
            d = lt["direction"]
            lines.append(
                f'    <DirectionalLight color="{fmt_float(col[0])} {fmt_float(col[1])} {fmt_float(col[2])}" '
                f'intensity="{fmt_float(inten)}" direction="{fmt_float(d[0])} {fmt_float(d[1])} {fmt_float(d[2])}"/>'
            )
        elif kind == "SPOT":
            p, d = lt["location"], lt["direction"]
            cutoff = max(0.01, min(math.pi * 0.5, float(lt.get("cutoff", 0.785))))
            lines.append(
                f'    <SpotLight color="{fmt_float(col[0])} {fmt_float(col[1])} {fmt_float(col[2])}" '
                f'intensity="{fmt_float(inten)}" location="{fmt_float(p[0])} {fmt_float(p[1])} {fmt_float(p[2])}" '
                f'direction="{fmt_float(d[0])} {fmt_float(d[1])} {fmt_float(d[2])}" cutOffAngle="{fmt_float(cutoff)}"/>'
            )
        else:
            p = lt["location"]
            lines.append(
                f'    <PointLight color="{fmt_float(col[0])} {fmt_float(col[1])} {fmt_float(col[2])}" '
                f'intensity="{fmt_float(inten)}" location="{fmt_float(p[0])} {fmt_float(p[1])} {fmt_float(p[2])}"/>'
            )

    for sh in shapes:
        dname = defs.alloc(sh["name"], "Shape")
        mat = sh.get("material") or {}
        diff = mat.get("diffuse", (0.8, 0.8, 0.8))
        spec = mat.get("specular", (0.2, 0.2, 0.2))
        emis = mat.get("emissive", (0.0, 0.0, 0.0))
        shin = max(0.0, min(1.0, float(mat.get("shininess", 0.2))))
        trans = max(0.0, min(1.0, float(mat.get("transparency", 0.0))))
        tex = mat.get("texture")

        lines.append(f'    <Transform DEF="{xml_escape(dname)}">')
        lines.append('      <Shape>')
        lines.append('        <Appearance>')
        lines.append(
            f'          <Material diffuseColor="{fmt_float(diff[0])} {fmt_float(diff[1])} {fmt_float(diff[2])}" '
            f'specularColor="{fmt_float(spec[0])} {fmt_float(spec[1])} {fmt_float(spec[2])}" '
            f'emissiveColor="{fmt_float(emis[0])} {fmt_float(emis[1])} {fmt_float(emis[2])}" '
            f'shininess="{fmt_float(shin)}" transparency="{fmt_float(trans)}"/>'
        )
        if tex:
            lines.append(f'          <ImageTexture url="&quot;{xml_escape(tex)}&quot;"/>')
        lines.append('        </Appearance>')

        coords, coord_idx = sh["coords"], sh["coord_index"]
        normals, norm_idx = sh.get("normals") or [], sh.get("normal_index") or []
        uvs, uv_idx = sh.get("uvs") or [], sh.get("uv_index") or []
        colors, col_idx = sh.get("colors") or [], sh.get("color_index") or []

        idx_str = " ".join(str(i) for i in coord_idx)
        n_attr = f' normalIndex="{" ".join(str(i) for i in norm_idx)}"' if norm_idx else ""
        t_attr = f' texCoordIndex="{" ".join(str(i) for i in uv_idx)}"' if uv_idx else ""
        c_attr = f' colorIndex="{" ".join(str(i) for i in col_idx)}"' if col_idx else ""
        cpv = ' colorPerVertex="true"' if colors else ""
        lines.append(f'        <IndexedFaceSet solid="false"{cpv} coordIndex="{idx_str}"{n_attr}{t_attr}{c_attr}>')
        lines.append('          <Coordinate point="' + " ".join(f"{fmt_float(x)} {fmt_float(y)} {fmt_float(z)}" for x, y, z in coords) + '"/>')
        if normals:
            lines.append('          <Normal vector="' + " ".join(f"{fmt_float(x)} {fmt_float(y)} {fmt_float(z)}" for x, y, z in normals) + '"/>')
        if uvs:
            lines.append('          <TextureCoordinate point="' + " ".join(f"{fmt_float(u)} {fmt_float(v)}" for u, v in uvs) + '"/>')
        if colors:
            lines.append('          <Color color="' + " ".join(f"{fmt_float(r)} {fmt_float(g)} {fmt_float(b)}" for r, g, b in colors) + '"/>')
        lines.append('        </IndexedFaceSet>')
        lines.append('      </Shape>')
        lines.append('    </Transform>')

    lines.append('  </Scene>')
    lines.append('</X3D>')
    return "\n".join(lines).encode("utf-8")


def _check_idx_list(attr_val, limit, code, issues):
    for tok in (attr_val or "").split():
        iv = int(tok)
        if iv >= limit or iv < -1:
            issues.append({"code": code, "severity": "error", "message": f"{code}: index {iv} out of range [0, {limit})"})
            return


def verify_x3d_file(filepath, *, forbidden_paths=()):
    """Read back a written ``.x3d`` XML file and verify structure, unique DEFs, all index lists, and paths."""
    issues = []
    stats = {"shapes": 0, "lights": 0, "viewpoints": 0, "vertices": 0}
    try:
        with open(filepath, "rb") as fh:
            raw = fh.read()
        cleaned = re.sub(rb"<!DOCTYPE[^>]*>", b"", raw, count=1)
        root = ET.fromstring(cleaned)
        if root.tag != "X3D":
            issues.append({"code": "x3d_root", "severity": "error", "message": "Root element is not X3D"})
        scene = root.find("Scene")
        if scene is None:
            issues.append({"code": "x3d_no_scene", "severity": "error", "message": "Missing Scene element"})
        else:
            seen_defs = set()
            for elem in scene.iter():
                dn = elem.attrib.get("DEF")
                if dn is not None:
                    if dn in seen_defs:
                        issues.append({"code": "x3d_duplicate_def", "severity": "error", "message": f"Duplicate DEF '{dn}'"})
                    seen_defs.add(dn)
            stats["shapes"] = len(scene.findall(".//Shape"))
            stats["viewpoints"] = len(scene.findall(".//Viewpoint")) + len(scene.findall(".//OrthoViewpoint"))
            stats["lights"] = sum(len(scene.findall(f".//{t}")) for t in ("PointLight", "DirectionalLight", "SpotLight"))
            for ifs in scene.findall(".//IndexedFaceSet"):
                coord = ifs.find("Coordinate")
                if coord is None or not coord.attrib.get("point"):
                    issues.append({"code": "x3d_empty_coord", "severity": "error", "message": "IndexedFaceSet missing Coordinate"})
                    continue
                nv = len(coord.attrib["point"].split()) // 3
                stats["vertices"] += nv
                _check_idx_list(ifs.attrib.get("coordIndex"), nv, "x3d_idx_oob", issues)
                nrm = ifs.find("Normal")
                if nrm is not None and ifs.attrib.get("normalIndex"):
                    _check_idx_list(ifs.attrib["normalIndex"], len(nrm.attrib.get("vector", "").split()) // 3, "x3d_norm_idx_oob", issues)
                uv = ifs.find("TextureCoordinate")
                if uv is not None and ifs.attrib.get("texCoordIndex"):
                    _check_idx_list(ifs.attrib["texCoordIndex"], len(uv.attrib.get("point", "").split()) // 2, "x3d_uv_idx_oob", issues)
                col = ifs.find("Color")
                if col is not None and ifs.attrib.get("colorIndex"):
                    _check_idx_list(ifs.attrib["colorIndex"], len(col.attrib.get("color", "").split()) // 3, "x3d_col_idx_oob", issues)
        text = raw.decode("utf-8", errors="ignore").replace("\\", "/")
        for needle in forbidden_paths:
            if needle and len(needle) > 3 and needle.replace("\\", "/") in text:
                issues.append({"code": "x3d_local_path_leak", "severity": "error", "message": "X3D contains local path"})
                break
    except Exception as exc:
        issues.append({"code": "x3d_xml_error", "severity": "error", "message": str(exc)})
    errors = sum(1 for i in issues if i["severity"] == "error")
    return {"verified": errors == 0, "verdict": "clean" if not issues else ("errors" if errors else "warnings"),
            "bytes": os.path.getsize(filepath) if os.path.isfile(filepath) else 0, "issues": issues, "stats": stats}


def _srgb3(rgb):
    return (linear_to_srgb(rgb[0]), linear_to_srgb(rgb[1]), linear_to_srgb(rgb[2]))


def _extract_x3d_material(mat):
    if mat is None:
        return {"diffuse": (0.8, 0.8, 0.8)}
    out = {"diffuse": _srgb3(mat.diffuse_color[:3]), "shininess": 0.25, "transparency": 0.0}
    tree = getattr(mat, "node_tree", None)
    if tree is not None:
        for nd in tree.nodes:
            if nd.type == "BSDF_PRINCIPLED":
                bc = nd.inputs["Base Color"]
                out["diffuse"] = _srgb3(bc.default_value[:3])
                if bc.is_linked and bc.links[0].from_node.type == "TEX_IMAGE" and bc.links[0].from_node.image:
                    im = bc.links[0].from_node.image
                    out["texture"] = safe_texture_basename(im.filepath, im.name)
                    out["diffuse"] = (1.0, 1.0, 1.0)
                rgh = float(nd.inputs["Roughness"].default_value)
                out["shininess"] = max(0.0, min(1.0, 1.0 - rgh))
                alp = float(nd.inputs["Alpha"].default_value)
                out["transparency"] = max(0.0, min(1.0, 1.0 - alp))
                em, ems = nd.inputs.get("Emission Color"), nd.inputs.get("Emission Strength")
                if em and ems and float(ems.default_value) > 1e-4:
                    st = float(ems.default_value)
                    out["emissive"] = _srgb3([min(1.0, float(em.default_value[i]) * st) for i in range(3)])
                break
    return out


def export_x3d(window, filepath, *, selection_only=False, apply_modifiers=True, y_up=True,
               export_vertex_colors=True, export_lights=True, export_cameras=True):
    """Export scene meshes, materials, sRGB vertex colors, lights, and cameras to X3D 3.3 (.x3d)."""
    import bpy
    from mathutils import Matrix, Vector
    from .engine_export_state import preserve

    filepath = resolve_export_path(filepath)
    started = time.perf_counter()

    with preserve(window, object_mode=True) as context:
        scene, layer = context.scene, context.view_layer
        depsgraph = context.evaluated_depsgraph_get() if apply_modifiers else None
        selected = set(getattr(context, "selected_objects", None) or ())
        conv = Matrix(((1, 0, 0, 0), (0, 0, 1, 0), (0, -1, 0, 0), (0, 0, 0, 1))) if y_up else Matrix.Identity(4)
        conv3 = conv.to_3x3()
        aspect = (scene.render.resolution_x * scene.render.pixel_aspect_x) / max(
            1.0, scene.render.resolution_y * scene.render.pixel_aspect_y,
        )

        shapes, lights, viewpoints = [], [], []
        for obj in scene.objects:
            if not obj.visible_get(view_layer=layer) or (selection_only and obj not in selected):
                continue
            if obj.type == "MESH":
                eval_obj = obj.evaluated_get(depsgraph) if depsgraph is not None else obj
                mesh = eval_obj.to_mesh() if apply_modifiers else obj.data
                try:
                    mesh.calc_loop_triangles()
                    if not mesh.loop_triangles:
                        continue
                    wmat = conv @ obj.matrix_world
                    w3 = wmat.to_3x3().inverted_safe().transposed()
                    flip = wmat.determinant() < 0.0
                    order = (0, 2, 1) if flip else (0, 1, 2)
                    uv_lay = mesh.uv_layers.active
                    c_norms = getattr(mesh, "corner_normals", None)
                    has_cnorm = bool(c_norms is not None and len(c_norms) == len(mesh.loops))

                    ca = None
                    if export_vertex_colors and mesh.color_attributes:
                        ca = mesh.color_attributes.active_color or mesh.color_attributes[0]
                    col_domain = ca.domain if ca is not None else None
                    has_pcol = bool(col_domain == "POINT" and len(ca.data) == len(mesh.vertices))
                    has_ccol = bool(col_domain == "CORNER" and len(ca.data) == len(mesh.loops))

                    slot_mats = [s.material for s in obj.material_slots] if obj.material_slots else list(mesh.materials)
                    by_mat = {}
                    for lt in mesh.loop_triangles:
                        by_mat.setdefault(lt.material_index, []).append(lt)

                    for mi, lts in by_mat.items():
                        mat = slot_mats[mi] if 0 <= mi < len(slot_mats) else None
                        # Compact per-slot vertices/UVs/normals/colors so multi-material meshes never bloat.
                        v_remap, coords = {}, []
                        u_remap, uvs = {}, []
                        c_idx, n_vecs, n_idx, u_idx = [], [], [], []
                        col_vecs, col_idx = [], []
                        for lt in lts:
                            fn = None if has_cnorm else (w3 @ lt.normal).normalized()
                            for k in order:
                                vi, li = int(lt.vertices[k]), int(lt.loops[k])
                                if vi not in v_remap:
                                    v_remap[vi] = len(coords)
                                    coords.append(tuple((wmat @ mesh.vertices[vi].co)[:3]))
                                    if has_pcol:
                                        col_vecs.append(_srgb3(ca.data[vi].color[:3]))
                                c_idx.append(v_remap[vi])
                                n = (w3 @ c_norms[li].vector).normalized() if has_cnorm else fn
                                n_idx.append(len(n_vecs))
                                n_vecs.append((n.x, n.y, n.z))
                                if uv_lay is not None:
                                    if li not in u_remap:
                                        u_remap[li] = len(uvs)
                                        uvs.append((float(uv_lay.data[li].uv[0]), float(uv_lay.data[li].uv[1])))
                                    u_idx.append(u_remap[li])
                                if has_ccol:
                                    col_idx.append(len(col_vecs))
                                    col_vecs.append(_srgb3(ca.data[li].color[:3]))
                            c_idx.append(-1)
                            n_idx.append(-1)
                            if uv_lay is not None:
                                u_idx.append(-1)
                            if has_ccol:
                                col_idx.append(-1)
                        sname = obj.name if len(by_mat) == 1 else f"{obj.name}_mat{mi}"
                        shapes.append({
                            "name": sname, "material": _extract_x3d_material(mat),
                            "coords": coords, "coord_index": c_idx,
                            "normals": n_vecs, "normal_index": n_idx,
                            "uvs": uvs, "uv_index": u_idx,
                            "colors": col_vecs, "color_index": col_idx if has_ccol else [],
                        })
                finally:
                    if apply_modifiers:
                        eval_obj.to_mesh_clear()
            elif obj.type == "LIGHT" and export_lights:
                loc = tuple((conv @ obj.matrix_world.translation)[:3])
                fwd = (conv3 @ (obj.matrix_world.to_3x3() @ Vector((0, 0, -1)))).normalized()
                lights.append({
                    "kind": obj.data.type, "color": _srgb3(obj.data.color[:3]),
                    "intensity": min(1.0, float(obj.data.energy) / 100.0 if obj.data.type != "SUN" else float(obj.data.energy) / 5.0),
                    "location": loc, "direction": (fwd.x, fwd.y, fwd.z),
                    "cutoff": max(0.01, min(math.pi * 0.5, float(getattr(obj.data, "spot_size", 0.785)) * 0.5)),
                })
            elif obj.type == "CAMERA" and export_cameras:
                m = conv @ obj.matrix_world
                pos, rot_q, _scl = m.decompose()
                axis, angle = rot_q.to_axis_angle()
                if axis.length < 1e-6:
                    axis, angle = Vector((0, 1, 0)), 0.0
                if getattr(obj.data, "type", "PERSP") == "ORTHO":
                    oscl = float(getattr(obj.data, "ortho_scale", 6.0))
                    hw = oscl * 0.5 if aspect >= 1.0 else (oscl * 0.5 * aspect)
                    hh = (oscl * 0.5 / aspect) if aspect >= 1.0 else (oscl * 0.5)
                    viewpoints.append({
                        "name": obj.name, "ortho": True, "position": tuple(pos[:3]),
                        "orientation": (axis.x, axis.y, axis.z, float(angle)),
                        "ortho_half_w": hw, "ortho_half_h": hh,
                    })
                else:
                    ax = float(getattr(obj.data, "angle_x", getattr(obj.data, "angle", math.radians(45.0))))
                    ay = float(getattr(obj.data, "angle_y", ax))
                    fov = max(0.01, min(math.pi - 0.01, min(ax, ay)))
                    viewpoints.append({
                        "name": obj.name, "position": tuple(pos[:3]),
                        "orientation": (axis.x, axis.y, axis.z, float(angle)), "fov": fov,
                    })

        if not shapes:
            raise ValueError("No visible meshes to export as X3D.")
        title = os.path.splitext(os.path.basename(filepath))[0] or scene.name
        xml_bytes = build_x3d_xml(shapes, lights=lights, viewpoints=viewpoints, title=title)
        forbidden = default_forbidden_paths(bpy.data.filepath)

        def _write(path):
            with open(path, "wb") as fh:
                fh.write(xml_bytes)

        readback, size = atomic_write_and_verify(
            filepath, _write, lambda p: verify_x3d_file(p, forbidden_paths=forbidden), label="X3D",
        )

    return {
        "format": "X3D", "verified": readback["verified"], "verdict": readback["verdict"],
        "bytes": size, "export_ms": round((time.perf_counter() - started) * 1000.0, 1),
        "readback": readback, "stats": readback["stats"],
    }
