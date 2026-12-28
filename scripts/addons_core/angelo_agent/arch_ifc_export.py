# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""ISO 10303-21 IFC4X3_ADD2 STEP-SPF Exporter with hierarchical storey & element IFCLOCALPLACEMENT."""

from datetime import datetime, timezone
import hashlib

from . import app_version

try:
    import bmesh
except ImportError:
    bmesh = None

_IFC_CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"


def _ifc_guid(seed_text):
    """Deterministic 22-character base-64 IFC GlobalId from a seed string."""
    h = int.from_bytes(hashlib.sha256(seed_text.encode("utf-8")).digest()[:16], "big")
    out = []
    for _ in range(22):
        out.append(_IFC_CHARS[h & 63])
        h >>= 6
    return "".join(reversed(out))


def _esc_ifc(s):
    """Encode a Python string into valid ISO 10303-21 STEP-SPF string literal content (\\X2\\ / \\X4\\ for Unicode)."""
    out = []
    for ch in str(s):
        code = ord(ch)
        if ch == "\0":
            continue
        if ch in ("\r", "\n"):
            out.append(" ")
        elif ch == "\\":
            out.append("\\\\")
        elif ch == "'":
            out.append("''")
        elif 32 <= code <= 126:
            out.append(ch)
        elif code <= 0xFFFF:
            out.append(f"\\X2\\{code:04X}\\X0\\")
        else:
            out.append(f"\\X4\\{code:08X}\\X0\\")
    return "".join(out)


def _infer_ifc_class(obj):
    cls = str(obj.get("angelo_ifc_class", "")).upper()
    if cls.startswith("IFC"):
        return cls
    nm = obj.name.lower()
    if "wall" in nm:
        return "IFCWALL"
    if "door" in nm:
        return "IFCDOOR"
    if "window" in nm or "curtain" in nm:
        return "IFCWINDOW"
    if "slab" in nm or "floor" in nm:
        return "IFCSLAB"
    if "roof" in nm:
        return "IFCROOF"
    if "stair" in nm:
        return "IFCSTAIR"
    if "col" in nm or "pillar" in nm:
        return "IFCCOLUMN"
    if "beam" in nm:
        return "IFCBEAM"
    return "IFCBUILDINGELEMENTPROXY"


def build_ifc43_text(scene, objs, project_name="Angelo_BIM_Project",
                     lat_deg=35.6762, lon_deg=139.6503, elev_m=40.0, crs_epsg="EPSG:4326",
                     bmesh_mod=None):
    """Serialize Blender meshes + BIM metadata into standards-compliant ISO 10303-21 IFC4X3_ADD2 STEP-SPF."""
    lines = []
    nid = [0]

    def emit(body):
        nid[0] += 1
        lines.append(f"#{nid[0]}={body};")
        return nid[0]

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    ver = app_version.current()
    unit_scale = float(getattr(getattr(scene, "unit_settings", None), "scale_length", 1.0) or 1.0)
    header = [
        "ISO-10303-21;",
        "HEADER;",
        "FILE_DESCRIPTION(('ViewDefinition [ReferenceView_V1.2]'),'2;1');",
        f"FILE_NAME('{_esc_ifc(project_name)}.ifc','{now}',('Angelo Architect'),('Hyperbond Studio'),'Angelo v{_esc_ifc(ver)}','Angelo OpenBIM','');",
        "FILE_SCHEMA(('IFC4X3_ADD2'));",
        "ENDSEC;",
        "DATA;",
    ]

    p_org = emit("IFCORGANIZATION($,'Hyperbond Studio',$,$,$)")
    p_per = emit("IFCPERSON($,'Architect',$,$,$,$,$,$)")
    p_po = emit(f"IFCPERSONANDORGANIZATION(#{p_per},#{p_org},$)")
    p_app = emit(f"IFCAPPLICATION(#{p_org},'{_esc_ifc(ver)}','Angelo Studio','ANGELO')")
    p_own = emit(f"IFCOWNERHISTORY(#{p_po},#{p_app},$,.ADDED.,$,$,$,0)")

    p_orig = emit("IFCCARTESIANPOINT((0.,0.,0.))")
    p_z = emit("IFCDIRECTION((0.,0.,1.))")
    p_x = emit("IFCDIRECTION((1.,0.,0.))")
    p_ax3 = emit(f"IFCAXIS2PLACEMENT3D(#{p_orig},#{p_z},#{p_x})")
    p_ctx = emit(f"IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.E-5,#{p_ax3},$)")
    p_sub = emit(f"IFCGEOMETRICREPRESENTATIONSUBCONTEXT('Body','Model',*,*,*,*,#{p_ctx},$,.MODEL_VIEW.,$)")

    u_len = emit("IFCSIUNIT(*,.LENGTHUNIT.,$,.METRE.)")
    u_area = emit("IFCSIUNIT(*,.AREAUNIT.,$,.SQUARE_METRE.)")
    u_vol = emit("IFCSIUNIT(*,.VOLUMEUNIT.,$,.CUBIC_METRE.)")
    u_ang = emit("IFCSIUNIT(*,.PLANEANGLEUNIT.,$,.RADIAN.)")
    u_set = emit(f"IFCUNITASSIGNMENT((#{u_len},#{u_area},#{u_vol},#{u_ang}))")

    p_crs = emit(f"IFCPROJECTEDCRS('{_esc_ifc(crs_epsg)}','World Geodetic System 1984','WGS84',$,$,$,#{u_len})")
    emit(f"IFCMAPCONVERSION(#{p_ctx},#{p_crs},{lon_deg:.6f},{lat_deg:.6f},{elev_m:.3f},1.,0.,1.)")

    p_proj = emit(f"IFCPROJECT('{_ifc_guid('proj:' + project_name)}',#{p_own},'{_esc_ifc(project_name)}',$,$,$,$,(#{p_ctx}),#{u_set})")
    p_loc_site = emit(f"IFCLOCALPLACEMENT($,#{p_ax3})")
    p_site = emit(f"IFCSITE('{_ifc_guid('site:' + project_name)}',#{p_own},'Site',$,$,#{p_loc_site},$,$,.ELEMENT.,$,$,{elev_m:.3f},$,$)")
    p_loc_bldg = emit(f"IFCLOCALPLACEMENT(#{p_loc_site},#{p_ax3})")
    p_bldg = emit(f"IFCBUILDING('{_ifc_guid('bldg:' + project_name)}',#{p_own},'Building',$,$,#{p_loc_bldg},$,$,.ELEMENT.,$,$,$)")
    emit(f"IFCRELAGGREGATES('{_ifc_guid('agg:ps:' + project_name)}',#{p_own},$,$,#{p_proj},(#{p_site}))")
    emit(f"IFCRELAGGREGATES('{_ifc_guid('agg:sb:' + project_name)}',#{p_own},$,$,#{p_site},(#{p_bldg}))")

    # Pre-compute storey elevations (scaled to SI meters) from member objects for hierarchical IFCLOCALPLACEMENT
    mesh_objs = [o for o in objs if o.type == "MESH" and o.data is not None and len(o.data.vertices) >= 3 and len(o.data.polygons) >= 1]
    storey_elev = {}
    for o in mesh_objs:
        st_name = str(o.get("angelo_bim_storey", "Level_01"))
        if "angelo_bim_storey_elev_m" in o:
            storey_elev[st_name] = float(o["angelo_bim_storey_elev_m"])
        else:
            oz = float(o.matrix_world.translation.z) * unit_scale
            storey_elev[st_name] = min(storey_elev.get(st_name, oz), oz)
    for st_name, ez in list(storey_elev.items()):
        if abs(ez) < 1e-4:
            storey_elev[st_name] = 0.0

    storeys = {}
    storey_members = {}
    obj_el_ids = {}
    obj_locs = {}
    used_guids = set()
    exported_count = 0

    def _unique_guid(candidate, fallback_seed):
        g = candidate if (isinstance(candidate, str) and len(candidate) == 22 and candidate not in used_guids) else ""
        if not g:
            g = _ifc_guid(fallback_seed)
            salt = 1
            while g in used_guids:
                g = _ifc_guid(f"{fallback_seed}:{salt}")
                salt += 1
        used_guids.add(g)
        return g

    for o in mesh_objs:
        st_name = str(o.get("angelo_bim_storey", "Level_01"))
        st_z = float(storey_elev.get(st_name, 0.0))
        if st_name not in storeys:
            if abs(st_z) > 1e-5:
                p_st_pt = emit(f"IFCCARTESIANPOINT((0.,0.,{st_z:.5f}))")
                p_st_ax = emit(f"IFCAXIS2PLACEMENT3D(#{p_st_pt},#{p_z},#{p_x})")
            else:
                p_st_ax = p_ax3
            p_loc_st = emit(f"IFCLOCALPLACEMENT(#{p_loc_bldg},#{p_st_ax})")
            st_guid = _unique_guid("", f"storey:{project_name}:{st_name}")
            st_id = emit(f"IFCBUILDINGSTOREY('{st_guid}',#{p_own},'{_esc_ifc(st_name)}',$,$,#{p_loc_st},$,$,.ELEMENT.,{st_z:.5f})")
            storeys[st_name] = (st_id, p_loc_st, st_z)
            storey_members[st_name] = []

        st_id, st_loc, st_z = storeys[st_name]
        ox = float(o.matrix_world.translation.x) * unit_scale
        oy = float(o.matrix_world.translation.y) * unit_scale
        oz = float(o.matrix_world.translation.z) * unit_scale
        rel_x, rel_y, rel_z = ox, oy, oz - st_z

        bm_api = bmesh_mod if bmesh_mod is not None else bmesh
        bm = bm_api.new()
        bm.from_mesh(o.data)
        bm_api.ops.transform(bm, matrix=o.matrix_world, verts=bm.verts)
        bm_api.ops.triangulate(bm, faces=list(bm.faces))
        bm.verts.index_update()
        # Express Tessellation coordinates in SI meters relative to element placement (ox, oy, oz)
        pts_str = ",".join(
            f"({v.co.x * unit_scale - ox:.5f},{v.co.y * unit_scale - oy:.5f},{v.co.z * unit_scale - oz:.5f})"
            for v in bm.verts
        )
        idx_str = ",".join(f"({f.verts[0].index + 1},{f.verts[1].index + 1},{f.verts[2].index + 1})" for f in bm.faces if len(f.verts) == 3)
        bm.free()

        p_pts = emit(f"IFCCARTESIANPOINTLIST3D(({pts_str}))")
        p_tfs = emit(f"IFCTRIANGULATEDFACESET(#{p_pts},$,.T.,({idx_str}),$)")
        p_rep = emit(f"IFCSHAPEREPRESENTATION(#{p_sub},'Body','Tessellation',(#{p_tfs}))")
        p_pds = emit(f"IFCPRODUCTDEFINITIONSHAPE($,$,(#{p_rep}))")
        if abs(rel_x) > 1e-5 or abs(rel_y) > 1e-5 or abs(rel_z) > 1e-5:
            p_el_pt = emit(f"IFCCARTESIANPOINT(({rel_x:.5f},{rel_y:.5f},{rel_z:.5f}))")
            p_el_ax = emit(f"IFCAXIS2PLACEMENT3D(#{p_el_pt},#{p_z},#{p_x})")
        else:
            p_el_ax = p_ax3
        p_el_loc = emit(f"IFCLOCALPLACEMENT(#{st_loc},#{p_el_ax})")

        ifc_cls = _infer_ifc_class(o)
        saved_guid = str(o.get("angelo_ifc_guid", "")).strip()
        guid = _unique_guid(saved_guid, f"el:{project_name}:{o.name}:{exported_count}")
        if ifc_cls in {"IFCDOOR", "IFCWINDOW"}:
            h_m = float(o.dimensions.z) * unit_scale if o.dimensions.z > 0 else 2.1
            w_m = max(float(o.dimensions.x) * unit_scale, float(o.dimensions.y) * unit_scale, 0.9)
            el_id = emit(f"{ifc_cls}('{guid}',#{p_own},'{_esc_ifc(o.name)}',$,$,#{p_el_loc},#{p_pds},$,{h_m:.3f},{w_m:.3f},$,$,$)")
        elif ifc_cls in {"IFCWALL", "IFCSLAB", "IFCROOF", "IFCCOLUMN", "IFCBEAM", "IFCSTAIR", "IFCCOVERING", "IFCCURTAINWALL", "IFCRAILING"}:
            el_id = emit(f"{ifc_cls}('{guid}',#{p_own},'{_esc_ifc(o.name)}',$,$,#{p_el_loc},#{p_pds},$,$)")
        elif ifc_cls in {"IFCFURNITURE", "IFCFURNISHINGELEMENT"}:
            el_id = emit(f"IFCFURNITURE('{guid}',#{p_own},'{_esc_ifc(o.name)}',$,$,#{p_el_loc},#{p_pds},$,$)")
        else:
            el_id = emit(f"IFCBUILDINGELEMENTPROXY('{guid}',#{p_own},'{_esc_ifc(o.name)}',$,$,#{p_el_loc},#{p_pds},$,.USERDEFINED.)")
        obj_el_ids[o.name] = (el_id, ifc_cls, o, p_el_loc, p_pds, (ox, oy, oz))
        obj_locs[o.name] = p_el_loc

        # Attach IfcPropertySet with Thermal U-value & Fire Rating
        props = []
        u_val = float(o.get("angelo_bim_u_value", 0.28))
        props.append(emit(f"IFCPROPERTYSINGLEVALUE('ThermalTransmittance',$,IFCTHERMALTRANSMITTANCEMEASURE({u_val:.3f}),$)"))
        fr = str(o.get("angelo_bim_fire_rating", "REI_60"))
        props.append(emit(f"IFCPROPERTYSINGLEVALUE('FireRating',$,IFCLABEL('{_esc_ifc(fr)}'),$)"))
        pset_guid = _unique_guid("", f"pset:{project_name}:{o.name}:{exported_count}")
        relp_guid = _unique_guid("", f"relp:{project_name}:{o.name}:{exported_count}")
        pset_id = emit(f"IFCPROPERTYSET('{pset_guid}',#{p_own},'Pset_AngeloBIMCommon',$,({','.join(f'#{x}' for x in props)}))")
        emit(f"IFCRELDEFINESBYPROPERTIES('{relp_guid}',#{p_own},$,$,(#{el_id}),#{pset_id})")

        storey_members[st_name].append(el_id)
        exported_count += 1

    # Emit IFCOPENINGELEMENT (placed relative to host wall!) + IFCRELVOIDSELEMENT + IFCRELFILLSELEMENT
    voids_emitted = 0
    for oname, (el_id, ifc_cls, o, p_el_loc, p_pds, (ox, oy, oz)) in obj_el_ids.items():
        if ifc_cls not in {"IFCDOOR", "IFCWINDOW"}:
            continue
        host_name = str(o.get("angelo_bim_host_wall") or (o.parent.name if o.parent is not None else "")).strip()
        if not host_name or host_name not in obj_el_ids:
            continue
        host_el_id, _, _, host_loc_id, _, (hx, hy, hz) = obj_el_ids[host_name]
        op_dx, op_dy, op_dz = (ox - hx), (oy - hy), (oz - hz)
        if abs(op_dx) > 1e-5 or abs(op_dy) > 1e-5 or abs(op_dz) > 1e-5:
            p_op_pt = emit(f"IFCCARTESIANPOINT(({op_dx:.5f},{op_dy:.5f},{op_dz:.5f}))")
            p_op_ax = emit(f"IFCAXIS2PLACEMENT3D(#{p_op_pt},#{p_z},#{p_x})")
        else:
            p_op_ax = p_ax3
        p_op_loc = emit(f"IFCLOCALPLACEMENT(#{host_loc_id},#{p_op_ax})")
        op_guid = _unique_guid(str(o.get("angelo_ifc_opening_guid", "")).strip(), f"opening:{project_name}:{host_name}:{oname}")
        void_guid = _unique_guid("", f"void:{project_name}:{host_name}:{oname}")
        fill_guid = _unique_guid("", f"fill:{project_name}:{host_name}:{oname}")
        op_id = emit(f"IFCOPENINGELEMENT('{op_guid}',#{p_own},'{_esc_ifc(oname)}_Opening',$,$,#{p_op_loc},#{p_pds},$,.OPENING.)")
        emit(f"IFCRELVOIDSELEMENT('{void_guid}',#{p_own},$,$,#{host_el_id},#{op_id})")
        emit(f"IFCRELFILLSELEMENT('{fill_guid}',#{p_own},$,$,#{op_id},#{el_id})")
        voids_emitted += 1

    if storeys:
        st_refs = ",".join(f"#{v[0]}" for v in storeys.values())
        emit(f"IFCRELAGGREGATES('{_unique_guid('', 'agg:bst:' + project_name)}',#{p_own},$,$,#{p_bldg},({st_refs}))")
        for st_name, members in storey_members.items():
            if members:
                st_id = storeys[st_name][0]
                m_refs = ",".join(f"#{m}" for m in members)
                emit(f"IFCRELCONTAINEDINSPATIALSTRUCTURE('{_unique_guid('', 'cont:' + project_name + ':' + st_name)}',#{p_own},$,$,({m_refs}),#{st_id})")

    text = "\n".join(header + lines + ["ENDSEC;", "END-ISO-10303-21;", ""])
    return text, {"exported_elements": exported_count, "storeys": list(storeys.keys()), "entity_count": nid[0], "voids_emitted": voids_emitted}
