# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python COLLADA 1.4.1 XML serializer and read-back verifier (NO_NUMPY_OK, no Blender)."""

import datetime
import os
import re
import xml.etree.ElementTree as ET

from .extra_exports_common import IdAllocator, fmt_float, xml_escape

NS_DAE = "http://www.collada.org/2005/11/COLLADASchema"


def sid(text, prefix="id"):
    """Encode an identifier safely as ASCII COLLADA ID/SID (preserving uniqueness across non-ASCII names)."""
    return IdAllocator(allow_hyphen=True).alloc(text, prefix=prefix)


def _mat4_str(m):
    return " ".join(fmt_float(m[r][c]) for r in range(4) for c in range(4))


def _emit_bind_material(lines, binds, indent, has_uv=True):
    if not binds:
        return
    lines.append(f'{indent}<bind_material><technique_common>')
    for sym, mat_id in binds:
        if has_uv:
            lines.append(f'{indent}  <instance_material symbol="{xml_escape(sym)}" target="#{xml_escape(mat_id)}">')
            lines.append(f'{indent}    <bind_vertex_input semantic="UVMap" input_semantic="TEXCOORD" input_set="0"/>')
            lines.append(f'{indent}  </instance_material>')
        else:
            lines.append(f'{indent}  <instance_material symbol="{xml_escape(sym)}" target="#{xml_escape(mat_id)}"/>')
    lines.append(f'{indent}</technique_common></bind_material>')


def build_dae_xml(scene_data):
    """Build a complete COLLADA 1.4.1 XML document bytes from plain ``scene_data``."""
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    up_axis = scene_data.get("up_axis", "Z_UP")
    unit_scale = float(scene_data.get("unit_scale", 1.0))

    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        f'<COLLADA xmlns="{NS_DAE}" version="1.4.1">',
        '  <asset>',
        '    <contributor><authoring_tool>Angelo 3.0.0</authoring_tool></contributor>',
        f'    <created>{now}</created>',
        f'    <modified>{now}</modified>',
        f'    <unit name="meter" meter="{fmt_float(unit_scale)}"/>',
        f'    <up_axis>{up_axis}</up_axis>',
        '  </asset>',
    ]

    images = scene_data.get("images") or []
    if images:
        lines.append('  <library_images>')
        for img in images:
            lines.append(f'    <image id="{xml_escape(img["id"])}" name="{xml_escape(img["name"])}"><init_from>{xml_escape(img["filename"])}</init_from></image>')
        lines.append('  </library_images>')

    materials = scene_data.get("materials") or []
    if materials:
        lines.append('  <library_effects>')
        for mat in materials:
            eid, col = mat["effect_id"], mat["diffuse"]
            em = mat.get("emission", (0.0, 0.0, 0.0, 1.0))
            spec = mat.get("specular", (0.2, 0.2, 0.2, 1.0))
            shin = float(mat.get("shininess", 25.0))
            img_id = mat.get("image_id")
            lines.append(f'    <effect id="{xml_escape(eid)}"><profile_COMMON>')
            if img_id:
                lines.append(f'      <newparam sid="{xml_escape(eid)}-surface"><surface type="2D"><init_from>{xml_escape(img_id)}</init_from></surface></newparam>')
                lines.append(f'      <newparam sid="{xml_escape(eid)}-sampler"><sampler2D><source>{xml_escape(eid)}-surface</source></sampler2D></newparam>')
            lines.append('      <technique sid="common"><phong>')
            lines.append(f'        <emission><color>{fmt_float(em[0])} {fmt_float(em[1])} {fmt_float(em[2])} 1</color></emission>')
            if img_id:
                lines.append(f'        <diffuse><texture texture="{xml_escape(eid)}-sampler" texcoord="UVMap"/></diffuse>')
            else:
                lines.append(f'        <diffuse><color>{fmt_float(col[0])} {fmt_float(col[1])} {fmt_float(col[2])} {fmt_float(col[3])}</color></diffuse>')
            lines.append(f'        <specular><color>{fmt_float(spec[0])} {fmt_float(spec[1])} {fmt_float(spec[2])} 1</color></specular>')
            lines.append(f'        <shininess><float>{fmt_float(shin)}</float></shininess>')
            lines.append('      </phong></technique>')
            lines.append('    </profile_COMMON></effect>')
        lines.append('  </library_effects>')
        lines.append('  <library_materials>')
        for mat in materials:
            lines.append(f'    <material id="{xml_escape(mat["id"])}" name="{xml_escape(mat["name"])}"><instance_effect url="#{xml_escape(mat["effect_id"])}"/></material>')
        lines.append('  </library_materials>')

    geom_has_uv = {}
    lines.append('  <library_geometries>')
    for g in scene_data.get("geometries") or ():
        gid, pos, nrm = g["id"], g["positions"], g["normals"]
        uvs, cols = g.get("uvs") or [], g.get("colors") or []
        geom_has_uv[gid] = bool(uvs)
        lines.append(f'    <geometry id="{xml_escape(gid)}" name="{xml_escape(g["name"])}"><mesh>')
        lines.append(f'      <source id="{xml_escape(gid)}-positions"><float_array id="{xml_escape(gid)}-positions-array" count="{len(pos) * 3}">'
                     + " ".join(f"{fmt_float(x)} {fmt_float(y)} {fmt_float(z)}" for x, y, z in pos) + '</float_array>'
                     f'<technique_common><accessor source="#{xml_escape(gid)}-positions-array" count="{len(pos)}" stride="3">'
                     '<param name="X" type="float"/><param name="Y" type="float"/><param name="Z" type="float"/></accessor></technique_common></source>')
        lines.append(f'      <source id="{xml_escape(gid)}-normals"><float_array id="{xml_escape(gid)}-normals-array" count="{len(nrm) * 3}">'
                     + " ".join(f"{fmt_float(x)} {fmt_float(y)} {fmt_float(z)}" for x, y, z in nrm) + '</float_array>'
                     f'<technique_common><accessor source="#{xml_escape(gid)}-normals-array" count="{len(nrm)}" stride="3">'
                     '<param name="X" type="float"/><param name="Y" type="float"/><param name="Z" type="float"/></accessor></technique_common></source>')
        if uvs:
            lines.append(f'      <source id="{xml_escape(gid)}-uvs"><float_array id="{xml_escape(gid)}-uvs-array" count="{len(uvs) * 2}">'
                         + " ".join(f"{fmt_float(u)} {fmt_float(v)}" for u, v in uvs) + '</float_array>'
                         f'<technique_common><accessor source="#{xml_escape(gid)}-uvs-array" count="{len(uvs)}" stride="2">'
                         '<param name="S" type="float"/><param name="T" type="float"/></accessor></technique_common></source>')
        if cols:
            lines.append(f'      <source id="{xml_escape(gid)}-colors"><float_array id="{xml_escape(gid)}-colors-array" count="{len(cols) * 4}">'
                         + " ".join(f"{fmt_float(r)} {fmt_float(gr)} {fmt_float(b)} {fmt_float(a)}" for r, gr, b, a in cols) + '</float_array>'
                         f'<technique_common><accessor source="#{xml_escape(gid)}-colors-array" count="{len(cols)}" stride="4">'
                         '<param name="R" type="float"/><param name="G" type="float"/><param name="B" type="float"/><param name="A" type="float"/></accessor></technique_common></source>')
        lines.append(f'      <vertices id="{xml_escape(gid)}-vertices"><input semantic="POSITION" source="#{xml_escape(gid)}-positions"/></vertices>')
        for group in g["triangle_groups"]:
            sym, tris = group.get("material_symbol", ""), group["indices"]
            mat_attr = f' material="{xml_escape(sym)}"' if sym else ""
            lines.append(f'      <triangles{mat_attr} count="{len(tris) // 3}">')
            lines.append(f'        <input semantic="VERTEX" source="#{xml_escape(gid)}-vertices" offset="0"/>')
            lines.append(f'        <input semantic="NORMAL" source="#{xml_escape(gid)}-normals" offset="1"/>')
            off = 2
            if uvs:
                lines.append(f'        <input semantic="TEXCOORD" source="#{xml_escape(gid)}-uvs" offset="{off}" set="0"/>')
                off += 1
            if cols:
                lines.append(f'        <input semantic="COLOR" source="#{xml_escape(gid)}-colors" offset="{off}" set="0"/>')
            p_vals = [str(i) for entry in tris for i in entry]
            lines.append('        <p>' + " ".join(p_vals) + '</p></triangles>')
        lines.append('    </mesh></geometry>')
    lines.append('  </library_geometries>')

    ctrl_has_uv = {}
    controllers = scene_data.get("controllers") or []
    if controllers:
        lines.append('  <library_controllers>')
        for ctrl in controllers:
            cid, joints, ibms, weights = ctrl["id"], ctrl["joints"], ctrl["inv_bind_matrices"], ctrl["weights"]
            ctrl_has_uv[cid] = geom_has_uv.get(ctrl["geometry_id"], False)
            lines.append(f'    <controller id="{xml_escape(cid)}" name="{xml_escape(ctrl["name"])}"><skin source="#{xml_escape(ctrl["geometry_id"])}">')
            lines.append(f'      <bind_shape_matrix>{_mat4_str(ctrl["bind_shape_matrix"])}</bind_shape_matrix>')
            lines.append(f'      <source id="{xml_escape(cid)}-joints"><Name_array id="{xml_escape(cid)}-joints-array" count="{len(joints)}">'
                         + " ".join(xml_escape(j) for j in joints) + '</Name_array>'
                         f'<technique_common><accessor source="#{xml_escape(cid)}-joints-array" count="{len(joints)}" stride="1">'
                         '<param name="JOINT" type="name"/></accessor></technique_common></source>')
            lines.append(f'      <source id="{xml_escape(cid)}-bind_poses"><float_array id="{xml_escape(cid)}-bind_poses-array" count="{len(ibms) * 16}">'
                         + " ".join(_mat4_str(m) for m in ibms) + '</float_array>'
                         f'<technique_common><accessor source="#{xml_escape(cid)}-bind_poses-array" count="{len(ibms)}" stride="16">'
                         '<param name="TRANSFORM" type="float4x4"/></accessor></technique_common></source>')
            lines.append(f'      <source id="{xml_escape(cid)}-weights"><float_array id="{xml_escape(cid)}-weights-array" count="{len(weights)}">'
                         + " ".join(fmt_float(w) for w in weights) + '</float_array>'
                         f'<technique_common><accessor source="#{xml_escape(cid)}-weights-array" count="{len(weights)}" stride="1">'
                         '<param name="WEIGHT" type="float"/></accessor></technique_common></source>')
            lines.append(f'      <joints><input semantic="JOINT" source="#{xml_escape(cid)}-joints"/><input semantic="INV_BIND_MATRIX" source="#{xml_escape(cid)}-bind_poses"/></joints>')
            lines.append(f'      <vertex_weights count="{len(ctrl["vcounts"])}"><input semantic="JOINT" source="#{xml_escape(cid)}-joints" offset="0"/>'
                         f'<input semantic="WEIGHT" source="#{xml_escape(cid)}-weights" offset="1"/>'
                         f'<vcount>{" ".join(str(c) for c in ctrl["vcounts"])}</vcount>'
                         f'<v>{" ".join(str(x) for x in ctrl["vpairs"])}</v></vertex_weights>')
            lines.append('    </skin></controller>')
        lines.append('  </library_controllers>')

    anims = scene_data.get("animations") or []
    if anims:
        lines.append('  <library_animations>')
        for anim in anims:
            aid, times, mats = anim["id"], anim["times"], anim["matrices"]
            lines.append(f'    <animation id="{xml_escape(aid)}">')
            lines.append(f'      <source id="{xml_escape(aid)}-input"><float_array id="{xml_escape(aid)}-input-array" count="{len(times)}">'
                         + " ".join(fmt_float(t) for t in times) + '</float_array>'
                         f'<technique_common><accessor source="#{xml_escape(aid)}-input-array" count="{len(times)}" stride="1"><param name="TIME" type="float"/></accessor></technique_common></source>')
            lines.append(f'      <source id="{xml_escape(aid)}-output"><float_array id="{xml_escape(aid)}-output-array" count="{len(mats) * 16}">'
                         + " ".join(_mat4_str(m) for m in mats) + '</float_array>'
                         f'<technique_common><accessor source="#{xml_escape(aid)}-output-array" count="{len(mats)}" stride="16"><param name="TRANSFORM" type="float4x4"/></accessor></technique_common></source>')
            lines.append(f'      <source id="{xml_escape(aid)}-interp"><Name_array id="{xml_escape(aid)}-interp-array" count="{len(times)}">'
                         + " ".join(["LINEAR"] * len(times)) + '</Name_array>'
                         f'<technique_common><accessor source="#{xml_escape(aid)}-interp-array" count="{len(times)}" stride="1"><param name="INTERPOLATION" type="name"/></accessor></technique_common></source>')
            lines.append(f'      <sampler id="{xml_escape(aid)}-sampler"><input semantic="INPUT" source="#{xml_escape(aid)}-input"/>'
                         f'<input semantic="OUTPUT" source="#{xml_escape(aid)}-output"/><input semantic="INTERPOLATION" source="#{xml_escape(aid)}-interp"/></sampler>')
            lines.append(f'      <channel source="#{xml_escape(aid)}-sampler" target="{xml_escape(anim["target_node_id"])}/transform"/>')
            lines.append('    </animation>')
        lines.append('  </library_animations>')

    lines.append('  <library_visual_scenes><visual_scene id="Scene" name="Scene">')

    def emit_node(nd, indent="    "):
        sid_attr = f' sid="{xml_escape(nd["sid"])}"' if nd.get("sid") else ""
        lines.append(f'{indent}<node id="{xml_escape(nd["id"])}" name="{xml_escape(nd["name"])}"{sid_attr} type="{nd.get("type", "NODE")}">')
        lines.append(f'{indent}  <matrix sid="transform">{_mat4_str(nd["matrix"])}</matrix>')
        if nd.get("controller_id"):
            lines.append(f'{indent}  <instance_controller url="#{xml_escape(nd["controller_id"])}">')
            for skel in nd.get("skeletons") or ():
                lines.append(f'{indent}    <skeleton>#{xml_escape(skel)}</skeleton>')
            _emit_bind_material(lines, nd.get("material_binds") or (), indent + "    ", has_uv=ctrl_has_uv.get(nd["controller_id"], False))
            lines.append(f'{indent}  </instance_controller>')
        elif nd.get("geometry_id"):
            lines.append(f'{indent}  <instance_geometry url="#{xml_escape(nd["geometry_id"])}">')
            _emit_bind_material(lines, nd.get("material_binds") or (), indent + "    ", has_uv=geom_has_uv.get(nd["geometry_id"], False))
            lines.append(f'{indent}  </instance_geometry>')
        for child in nd.get("children") or ():
            emit_node(child, indent + "  ")
        lines.append(f'{indent}</node>')

    for root_nd in scene_data.get("nodes") or ():
        emit_node(root_nd)
    lines.append('  </visual_scene></library_visual_scenes>')
    lines.append('  <scene><instance_visual_scene url="#Scene"/></scene>')
    lines.append('</COLLADA>')
    return "\n".join(lines).encode("utf-8")


def verify_dae_file(filepath, *, forbidden_paths=()):
    """Read back a written ``.dae`` XML file and verify COLLADA 1.4.1 structure, unique IDs, and internal refs."""
    issues = []
    stats = {"geometries": 0, "controllers": 0, "materials": 0, "animations": 0, "nodes": 0}
    try:
        with open(filepath, "rb") as fh:
            raw = fh.read()
        root = ET.fromstring(raw)
        if not root.tag.endswith("COLLADA") or root.attrib.get("version") != "1.4.1":
            issues.append({"code": "dae_header", "severity": "error", "message": "Invalid COLLADA 1.4.1 root"})
        for key, tag in (("geometries", "geometry"), ("controllers", "controller"), ("materials", "material"),
                         ("animations", "animation"), ("nodes", "node")):
            stats[key] = len(root.findall(f".//{{{NS_DAE}}}{tag}"))
        if stats["nodes"] == 0:
            issues.append({"code": "dae_empty_scene", "severity": "error", "message": "Visual scene has no nodes"})
        # Verify unique IDs and that every #id URI reference resolves.
        all_ids = set()
        for elem in root.iter():
            eid = elem.attrib.get("id")
            if eid is not None:
                if eid in all_ids:
                    issues.append({"code": "dae_duplicate_id", "severity": "error", "message": f"Duplicate XML id '{eid}'"})
                all_ids.add(eid)
        for elem in root.iter():
            for attr in ("source", "url", "target"):
                val = elem.attrib.get(attr, "")
                if val.startswith("#") and val[1:] not in all_ids:
                    issues.append({"code": "dae_dangling_ref", "severity": "error", "message": f"Unresolved reference '{val}'"})
        for skel in root.findall(f".//{{{NS_DAE}}}skeleton"):
            val = (skel.text or "").strip()
            if val.startswith("#") and val[1:] not in all_ids:
                issues.append({"code": "dae_dangling_ref", "severity": "error", "message": f"Unresolved skeleton '{val}'"})
        text = raw.decode("utf-8", errors="ignore").replace("\\", "/")
        for needle in forbidden_paths:
            if needle and len(needle) > 3 and needle.replace("\\", "/") in text:
                issues.append({"code": "dae_local_path_leak", "severity": "error", "message": "DAE contains local path"})
                break
    except Exception as exc:
        issues.append({"code": "dae_xml_error", "severity": "error", "message": str(exc)})
    errors = sum(1 for i in issues if i["severity"] == "error")
    return {"verified": errors == 0, "verdict": "clean" if not issues else ("errors" if errors else "warnings"),
            "bytes": os.path.getsize(filepath) if os.path.isfile(filepath) else 0, "issues": issues, "stats": stats}
