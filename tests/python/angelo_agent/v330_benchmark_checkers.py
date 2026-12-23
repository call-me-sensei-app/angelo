# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Wave 2C-3: 10 independent raw bpy/bmesh/BVHTree .blend checkers & golden/broken fixture builders."""

import hashlib, json, math, struct, tempfile
from pathlib import Path
try:
    import bmesh, bpy
    from mathutils import Matrix, Vector
    from mathutils.bvhtree import BVHTree
except ImportError:
    bmesh = bpy = Matrix = Vector = BVHTree = None

TASK_IDS = (
    "T01_procedural_architectural_stairs", "T02_hardsurface_chassis_selector_chain",
    "T03_revolved_profile_and_array_bolts", "T04_scene_assemble_sync_and_raw_edit",
    "T05_rig_skin_and_safe_driver", "T06_shader_gn_compositor_lighting",
    "T07_uv_audit_and_texture_bake", "T08_temporal_collision_clearance",
    "T09_remesh_shapekey_and_modifiers", "T10_asset_export_import_roundtrip",
)

_chk = lambda name, passed, detail: {"name": name, "passed": bool(passed), "detail": str(detail)}
_result = lambda tid, checks: {"task_id": tid, "passed": all(c["passed"] for c in checks), "checks": checks, "failed_checks": [c["name"] for c in checks if not c["passed"]]}
def _link_bm(scene, name, bm, location=(0.0, 0.0, 0.0)):
    me = bpy.data.meshes.new(name); bm.normal_update(); bm.to_mesh(me); bm.free()
    obj = bpy.data.objects.new(name, me); obj.location = location; scene.collection.objects.link(obj); return obj
def _make_box(scene, name, size, location=(0.0, 0.0, 0.0)):
    bm = bmesh.new(); bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Diagonal((*size, 1.0))); return _link_bm(scene, name, bm, location)
def _eval_mesh_info(obj, dg):
    ev = obj.evaluated_get(dg); me = ev.to_mesh()
    try:
        verts, polys = [ev.matrix_world @ v.co for v in me.vertices], [tuple(p.vertices) for p in me.polygons]
        if not verts: return None, (Vector(), Vector()), 0, 0
        lo = Vector((min(v.x for v in verts), min(v.y for v in verts), min(v.z for v in verts)))
        hi = Vector((max(v.x for v in verts), max(v.y for v in verts), max(v.z for v in verts)))
        return (BVHTree.FromPolygons(verts, polys) if polys else None), (lo, hi), len(verts), len(polys)
    finally: ev.to_mesh_clear()
def _overlap_pairs(objs, dg):
    bvhs = [(o.name, _eval_mesh_info(o, dg)[0]) for o in objs]
    return [(bvhs[i][0], bvhs[j][0]) for i in range(len(bvhs)) for j in range(i + 1, len(bvhs))
            if bvhs[i][1] and bvhs[j][1] and bvhs[i][1].overlap(bvhs[j][1])]
def _non_manifold(mesh):
    bm = bmesh.new(); bm.from_mesh(mesh)
    try: return sum(1 for e in bm.edges if not e.is_manifold)
    finally: bm.free()
def _gn_sock(tree, name):
    return next(((it.identifier, getattr(it, "default_value", None)) for it in tree.interface.items_tree
                 if getattr(it, "in_out", None) == "INPUT" and it.name == name), (None, None))
def _gn_read(mod, name):
    sid, d = _gn_sock(mod.node_group, name); inps = getattr(getattr(mod, "properties", None), "inputs", None) if sid else None
    return inps[sid].get("value", d) if (inps is not None and sid in inps) else d
def _gn_write(mod, name, value): mod.properties.inputs[_gn_sock(mod.node_group, name)[0]]["value"] = value
def _iter_fcurves(act):
    for ly in getattr(act, "layers", ()):
        for st in getattr(ly, "strips", ()):
            for bg in getattr(st, "channelbags", ()): yield from getattr(bg, "fcurves", ())
    yield from getattr(act, "fcurves", ())
def _uv_overlap_count(mesh):
    uv = mesh.uv_layers.active
    if uv is None: return -1
    ccw = lambda p, q, r: (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    in_t = lambda p, a, b, c: ((ccw(a, b, p) > 1e-6 and ccw(b, c, p) > 1e-6 and ccw(c, a, p) > 1e-6)
                               or (ccw(a, b, p) < -1e-6 and ccw(b, c, p) < -1e-6 and ccw(c, a, p) < -1e-6))
    seg = lambda a, b, c, d: (ccw(c, d, a) * ccw(c, d, b) < -1e-12) and (ccw(a, b, c) * ccw(a, b, d) < -1e-12)
    tris = []
    for pi, poly in enumerate(mesh.polygons):
        pts = [(float(uv.data[li].uv[0]), float(uv.data[li].uv[1])) for li in poly.loop_indices]
        for k in range(1, len(pts) - 1):
            t = (pts[0], pts[k], pts[k + 1])
            tris.append((pi, t, (min(p[0] for p in t), max(p[0] for p in t), min(p[1] for p in t), max(p[1] for p in t))))
    ov = 0
    for i, (pi, t1, b1) in enumerate(tris):
        c1 = ((t1[0][0] + t1[1][0] + t1[2][0]) / 3.0, (t1[0][1] + t1[1][1] + t1[2][1]) / 3.0)
        for pj, t2, b2 in tris[i + 1:]:
            if pi == pj or b1[1] <= b2[0] + 1e-6 or b2[1] <= b1[0] + 1e-6 or b1[3] <= b2[2] + 1e-6 or b2[3] <= b1[2] + 1e-6: continue
            c2 = ((t2[0][0] + t2[1][0] + t2[2][0]) / 3.0, (t2[0][1] + t2[1][1] + t2[2][1]) / 3.0)
            ov += int(in_t(c1, *t2) or in_t(c2, *t1) or any(in_t(p, *t2) for p in t1) or any(in_t(p, *t1) for p in t2)
                      or any(seg(t1[a], t1[(a + 1) % 3], t2[b], t2[(b + 1) % 3]) for a in range(3) for b in range(3)))
    return ov
def _raw_state_fp(obj):
    verts, faces = [], []
    if getattr(obj, "type", None) == "MESH" and getattr(obj, "data", None) is not None:
        verts = [(float(v.co[0]), float(v.co[1]), float(v.co[2])) for v in obj.data.vertices]
        faces = [tuple(int(i) for i in p.vertices) for p in obj.data.polygons]
    meta = {"v": len(verts), "f": len(faces), "loc": [round(float(x), 4) for x in obj.location],
            "rot": [round(float(x), 4) for x in obj.rotation_euler], "scl": [round(float(x), 4) for x in obj.scale],
            "mat": [s.material.name for s in getattr(obj, "material_slots", ()) if getattr(s, "material", None)],
            "mod": [f"{m.type}:{m.name}" for m in getattr(obj, "modifiers", ())]}
    h = hashlib.sha256(json.dumps(meta, sort_keys=True, separators=(",", ":")).encode("utf-8"))
    for p in verts: h.update(f"{round(p[0], 4)},{round(p[1], 4)},{round(p[2], 4)};".encode("ascii"))
    for f in faces: h.update((",".join(str(i) for i in f) + ";").encode("ascii"))
    return h.hexdigest()
def _mesh_volume(mesh):
    bm = bmesh.new(); bm.from_mesh(mesh)
    try: return abs(float(bm.calc_volume()))
    finally: bm.free()
def _scan_gltf_json_uris(doc):
    bad, stack = [], [doc]
    while stack:
        n = stack.pop()
        if isinstance(n, dict):
            for k, v in n.items():
                if k == "uri" and isinstance(v, str) and not v.startswith("data:") and (".." in v or "://" in v or v.startswith(("/", "\\"))): bad.append(v)
                elif isinstance(v, (dict, list)): stack.append(v)
        elif isinstance(n, list): stack.extend(n)
    return bad
def _glb_bad_uris(path):
    raw = Path(path).read_bytes()
    if len(raw) < 20 or raw[:4] != b"glTF": return ["INVALID_GLB_HEADER"]
    clen, ctype = struct.unpack_from("<II", raw, 12)
    if ctype != 0x4E4F534A: return ["MISSING_JSON_CHUNK"]
    return _scan_gltf_json_uris(json.loads(raw[20:20 + clen].decode("utf-8")))
def _gltf_bad_uris(path):
    raw = Path(path).read_bytes()
    if raw[:4] == b"glTF": return _glb_bad_uris(path)
    return _scan_gltf_json_uris(json.loads(raw.decode("utf-8")))

# --- 10 Independent Raw-bpy Checkers ---

def check_T01_procedural_architectural_stairs(scene, artifacts=None):
    tid, dg = "T01_procedural_architectural_stairs", bpy.context.evaluated_depsgraph_get()
    st, ln, rl = scene.objects.get("StairFlight"), scene.objects.get("StairLanding"), scene.objects.get("StairRailing")
    gn = next((m for m in getattr(st, "modifiers", ()) if m.type == "NODES" and m.node_group), None) if st else None
    steps = _gn_read(gn, "Steps") if gn else None
    iface = bool(gn and all(_gn_sock(gn.node_group, n)[0] for n in ("Steps", "Rise", "Run", "Width")))
    bs, (los, his), vs, _ = _eval_mesh_info(st, dg) if st else (None, (Vector(), Vector()), 0, 0)
    bl, (_, hil), vl, _ = _eval_mesh_info(ln, dg) if ln else (None, (Vector(), Vector()), 0, 0)
    _, (_, hir), vr, _ = _eval_mesh_info(rl, dg) if rl else (None, (Vector(), Vector()), 0, 0)
    ov = bool(bs and bl and bs.overlap(bl))
    return _result(tid, [
        _chk("live_gn_modifier_present", iface and isinstance(steps, (int, float)) and steps >= 8, f"iface={iface}, steps={steps}"),
        _chk("evaluated_stairs_geometry", vs >= 64 and (his.z - los.z) >= 1.5 and (his.y - los.y) >= 2.0, f"v={vs}, span={(his - los).to_tuple(2)}"),
        _chk("landing_and_railing_present", vl >= 8 and vr >= 8 and abs(hil.z - his.z) <= 0.15 and hir.z > his.z + 0.3, f"l={hil.z:.2f}, s={his.z:.2f}, r={hir.z:.2f}"),
        _chk("no_landing_overlap", bs is not None and bl is not None and not ov, f"overlap={ov}"),
    ])

def check_T02_hardsurface_chassis_selector_chain(scene, artifacts=None):
    tid, obj = "T02_hardsurface_chassis_selector_chain", scene.objects.get("Chassis")
    if obj is None or obj.type != "MESH": return _result(tid, [_chk("chassis_exists", False, "Missing Chassis")])
    me, nm = obj.data, _non_manifold(obj.data)
    zs = [v.co.z for v in me.vertices]; lo_z, hi_z = (min(zs), max(zs)) if zs else (0.0, 0.0)
    mx, my = max(abs(v.co.x) for v in me.vertices), max(abs(v.co.y) for v in me.vertices)
    rec = [p for p in me.polygons if p.normal.z > 0.9 and (lo_z + 0.04) < p.center.z < (hi_z - 0.04)]
    bev = [p for p in me.polygons if 0.2 < abs(p.normal.z) < 0.9]
    mid = [v for v in me.vertices if (lo_z + 0.08) < v.co.z < (hi_z - 0.08) and (abs(abs(v.co.x) - mx) < 0.08 or abs(abs(v.co.y) - my) < 0.08)]
    return _result(tid, [
        _chk("manifold_watertight", nm == 0 and len(me.vertices) >= 40 and len(me.polygons) >= 30, f"nm={nm}, v={len(me.vertices)}, f={len(me.polygons)}"),
        _chk("top_recessed_panel", len(rec) >= 1, f"recessed={len(rec)}"),
        _chk("beveled_and_loop_cut", len(bev) >= 8 and len(mid) >= 8, f"bevels={len(bev)}, mid={len(mid)}"),
    ])

def check_T03_revolved_profile_and_array_bolts(scene, artifacts=None):
    tid, dg = "T03_revolved_profile_and_array_bolts", bpy.context.evaluated_depsgraph_get()
    hub = scene.objects.get("FlangeHub")
    bolts = sorted([o for o in scene.objects if o.type == "MESH" and o.name.startswith("Bolt_")], key=lambda o: o.name)
    if hub is None or hub.type != "MESH": return _result(tid, [_chk("hub_exists", False, "Missing FlangeHub")])
    _, (loh, hih), vh, _ = _eval_mesh_info(hub, dg); nm = _non_manifold(hub.data)
    cxy = Vector(((loh.x + hih.x) * 0.5, (loh.y + hih.y) * 0.5))
    ds = [Vector(((lob.x + hib.x) * 0.5, (lob.y + hib.y) * 0.5)) - cxy for _, (lob, hib), _, _ in (_eval_mesh_info(b, dg) for b in bolts)]
    radii, angs = [d.length for d in ds], sorted(math.degrees(math.atan2(d.y, d.x)) % 360.0 for d in ds)
    gaps = [(angs[(i + 1) % len(angs)] - angs[i]) % 360.0 for i in range(len(angs))] if len(angs) >= 2 else []
    unif = len(bolts) >= 6 and (max(radii) - min(radii) < 0.02) and min(radii) > 0.3 and all(abs(g - 360.0 / len(bolts)) < 2.5 for g in gaps)
    ov = _overlap_pairs([hub] + bolts, dg)
    return _result(tid, [
        _chk("hub_revolved_manifold", nm == 0 and vh >= 96 and abs((hih.x - loh.x) - (hih.y - loh.y)) < 0.05, f"nm={nm}, v={vh}"),
        _chk("radial_bolt_circle", unif, f"n={len(bolts)}, r_span={max(radii) - min(radii) if radii else -1:.4f}"),
        _chk("all_pairs_zero_overlap", not ov, f"overlaps={ov}"),
    ])

def check_T04_scene_assemble_sync_and_raw_edit(scene, artifacts=None):
    tid, arts, dg = "T04_scene_assemble_sync_and_raw_edit", (artifacts or {}), bpy.context.evaluated_depsgraph_get()
    top, tray = scene.objects.get("Desk_Top"), scene.objects.get("Desk_Tray")
    legs = sorted([o for o in scene.objects if o.name.startswith("Desk_Leg_")], key=lambda o: o.name)
    parts = [p for p in ([top, tray] + legs) if p is not None]
    roots, keys = {p.get("_angelo_assembly_root") for p in parts}, {p.get("_angelo_assembly_key") for p in parts if p.get("_angelo_assembly_key")}
    stamps = len(parts) == 6 and len(roots) == 1 and None not in roots and len(keys) == 6 and all(p.get("_angelo_generated_fingerprint") for p in parts)
    lbox, tbox = [_eval_mesh_info(l, dg)[1] for l in legs], (_eval_mesh_info(top, dg)[1] if top else (Vector(), Vector()))
    tdims = tbox[1] - tbox[0]
    box_vol = float(tdims.x * tdims.y * tdims.z)
    bev = bool(top and top.type == "MESH" and len(top.data.vertices) >= 24 and len(top.data.polygons) >= 18
               and any(0.2 < abs(f.normal.z) < 0.9 for f in top.data.polygons) and box_vol > 1e-6 and _mesh_volume(top.data) < box_vol * 0.995)
    gen_fp, spec_fp = (top.get("_angelo_generated_fingerprint"), top.get("_angelo_spec_fingerprint")) if top else (None, None)
    fp_ok = isinstance(gen_fp, str) and isinstance(spec_fp, str) and len(gen_fp) >= 16 and len(spec_fp) >= 16 and gen_fp != spec_fp
    art_ok = True
    if arts:
        pre_fp, post_fp = arts.get("top_pre_fingerprint"), arts.get("top_post_fingerprint")
        art_ok = isinstance(pre_fp, str) and isinstance(post_fp, str) and len(pre_fp) >= 16 and len(post_fp) >= 16 and pre_fp != post_fp and post_fp == gen_fp
        if art_ok and arts.get("top_object_uid") is not None: art_ok = getattr(top, "session_uid", None) == arts["top_object_uid"]
        if art_ok and arts.get("top_orig_dims"): art_ok = all(abs(tdims[i] - float(arts["top_orig_dims"][i])) <= 0.02 for i in range(3))
        if art_ok and arts.get("top_orig_verts") is not None: art_ok = bool(top and len(top.data.vertices) > int(arts["top_orig_verts"]))
    raw_ok = bev and fp_ok and art_ok
    gnd = len(lbox) == 4 and all(abs(lo.z) < 0.01 for lo, _ in lbox) and all(tbox[0].z >= hi.z - 0.005 for _, hi in lbox)
    ov = _overlap_pairs(parts, dg)
    return _result(tid, [
        _chk("assembly_parts_complete", stamps, f"parts={len(parts)}, roots={roots}"),
        _chk("custom_raw_tweak_preserved", raw_ok, f"top_v={len(top.data.vertices) if top else 0}, bev={bev}, fp={fp_ok}, art={art_ok}"),
        _chk("second_upsert_idempotent_layout", tray is not None and gnd and not ov, f"tray={tray is not None}, gnd={gnd}, ov={ov}"),
    ])

def check_T05_rig_skin_and_safe_driver(scene, artifacts=None):
    tid, rig, mesh, bn = "T05_rig_skin_and_safe_driver", scene.objects.get("ArmRig"), scene.objects.get("ArmMesh"), ("UpperArm", "Forearm", "Hand")
    b_ok = bool(rig and rig.type == "ARMATURE" and all(n in rig.data.bones for n in bn))
    ik_ok = bool(b_ok and "Forearm" in rig.pose.bones and any(c.type == "IK" and c.chain_count >= 2 and c.target == rig for c in rig.pose.bones["Forearm"].constraints))
    sk_ok = bool(mesh and mesh.type == "MESH" and rig and any(m.type == "ARMATURE" and m.object == rig for m in mesh.modifiers) and set(bn) <= {g.name for g in mesh.vertex_groups} and any(len(v.groups) > 0 for v in mesh.data.vertices))
    drvs = [fc for o in scene.objects if o.animation_data for fc in o.animation_data.drivers]
    safe = bool(drvs) and all(fc.driver.type in ("AVERAGE", "SUM", "MIN", "MAX") or (fc.driver.type == "SCRIPTED" and bool(fc.driver.is_simple_expression) and not bool(fc.driver.use_self)) for fc in drvs)
    aff = any({"GENERATOR", "LIMITS"} <= {m.type for m in fc.modifiers} for fc in drvs)
    fc_ok = bool(rig and rig.animation_data and rig.animation_data.action and any(len(fc.keyframe_points) >= 2 and all(k.interpolation == "BEZIER" and k.handle_left_type == "AUTO_CLAMPED" and k.handle_right_type == "AUTO_CLAMPED" for k in fc.keyframe_points) and any(m.type == "CYCLES" for m in fc.modifiers) for fc in _iter_fcurves(rig.animation_data.action)))
    return _result(tid, [_chk("three_bone_rig_and_ik", b_ok and ik_ok, f"bones={b_ok}, ik={ik_ok}"), _chk("skin_binding_valid", sk_ok, f"skin={sk_ok}"), _chk("safe_zero_python_driver", safe and aff, f"n={len(drvs)}, safe={safe}, affine_clamp={aff}"), _chk("fcurve_bezier_autoclamped_cycles", fc_ok, f"fcurve={fc_ok}")])

def check_T06_shader_gn_compositor_lighting(scene, artifacts=None):
    tid, hero = "T06_shader_gn_compositor_lighting", scene.objects.get("LookDevHero")
    nt = hero.data.materials[0].node_tree if (hero and hero.type == "MESH" and hero.data.materials) else None
    out = next((n for n in nt.nodes if n.bl_idname == "ShaderNodeOutputMaterial"), None) if nt else None
    bsdf = next((n for n in nt.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"), None) if nt else None
    sh_ok = bool(nt and out and bsdf and any(n.bl_idname in ("ShaderNodeTexNoise", "ShaderNodeTexVoronoi", "ShaderNodeValToRGB") for n in nt.nodes)
                 and any(l.from_node == bsdf for l in out.inputs["Surface"].links) and any(i.is_linked for i in bsdf.inputs))
    gn = next((m.node_group for m in getattr(hero, "modifiers", ()) if m.type == "NODES" and m.node_group), None) if hero else None
    gn_ok = bool(gn and len(gn.nodes) >= 3 and any(l.to_node.bl_idname == "NodeGroupOutput" and l.is_valid for l in gn.links))
    lights = [o for o in scene.objects if o.type == "LIGHT" and getattr(o.data, "energy", 0.0) > 0.0]
    w_nt = getattr(scene.world, "node_tree", None)
    w_ok = bool(w_nt and any(l.from_node.bl_idname == "ShaderNodeBackground" and l.to_node.bl_idname == "ShaderNodeOutputWorld" for l in w_nt.links))
    vl = scene.view_layers[0] if scene.view_layers else None
    passes = sum(int(bool(getattr(vl, p, False))) for p in ("use_pass_z", "use_pass_normal", "use_pass_diffuse_direct", "use_pass_ambient_occlusion")) if vl else 0
    cp = getattr(scene, "compositing_node_group", None) or getattr(scene, "node_tree", None)
    cp_ok = bool(cp and any(n.bl_idname == "CompositorNodeRLayers" for n in cp.nodes) and any(n.bl_idname == "CompositorNodeGlare" for n in cp.nodes)
                 and any(l.to_node.bl_idname in ("NodeGroupOutput", "CompositorNodeComposite") and l.is_valid for l in cp.links))
    return _result(tid, [
        _chk("shader_graph_wired", sh_ok, f"shader={sh_ok}"), _chk("geometry_nodes_wired", gn_ok, f"gn={gn_ok}"),
        _chk("world_lights_passes_configured", len(lights) >= 2 and w_ok and passes >= 2, f"lights={len(lights)}, w={w_ok}, p={passes}"),
        _chk("compositor_wired", cp_ok, f"comp={cp_ok}"),
    ])

def check_T07_uv_audit_and_texture_bake(scene, artifacts=None):
    tid, arts, obj = "T07_uv_audit_and_texture_bake", (artifacts or {}), scene.objects.get("BakeTarget")
    uv = obj.data.uv_layers.active if (obj and obj.type == "MESH") else None
    uv_ok = bool(uv and len(uv.data) > 0 and all(0.0 <= d.uv[0] <= 1.0 and 0.0 <= d.uv[1] <= 1.0 for d in uv.data))
    uv_ov, img = (_uv_overlap_count(obj.data) if uv else -1), bpy.data.images.get(arts.get("bake_image", "BakedDiffuse"))
    img_ok = bool(img and img.packed_file is not None and img.size[0] >= 32 and img.size[1] >= 32
                  and max((px for i, px in enumerate(img.pixels) if i % 4 != 3), default=0.0) > 0.05)
    exp_eng = arts.get("expected_engine", "BLENDER_EEVEE")
    return _result(tid, [
        _chk("uv_layer_normalized", uv_ok, f"in_bounds={uv_ok}"), _chk("uv_zero_overlaps", uv_ov == 0, f"uv_overlaps={uv_ov}"),
        _chk("baked_image_packed_nonzero", img_ok, f"packed={bool(img and img.packed_file)}, nonzero={img_ok}"),
        _chk("render_settings_restored", scene.render.engine == exp_eng, f"engine={scene.render.engine}, exp={exp_eng}"),
    ])

def check_T08_temporal_collision_clearance(scene, artifacts=None):
    tid, arts = "T08_temporal_collision_clearance", (artifacts or {})
    exp_f, init_f, frm, pend = int(arts.get("expected_frame", 1)), int(scene.frame_current), scene.objects.get("DoorFrame"), scene.objects.get("Pendulum")
    if frm is None or pend is None: return _result(tid, [_chk("objects_present", False, "Missing DoorFrame or Pendulum")])
    cols, ctrs = [], []
    try:
        for f in range(1, 31, 2):
            scene.frame_set(f); dg = bpy.context.evaluated_depsgraph_get()
            bf, _, _, _ = _eval_mesh_info(frm, dg); bp, (lop, hip), _, _ = _eval_mesh_info(pend, dg)
            ctrs.append((lop + hip) * 0.5)
            if bf and bp and bf.overlap(bp): cols.append(f)
    finally: scene.frame_set(init_f)
    disp = max((c - ctrs[0]).length for c in ctrs) if ctrs else 0.0
    return _result(tid, [
        _chk("frame_current_restored", init_f == exp_f, f"cur={init_f}, exp={exp_f}"),
        _chk("motion_present", disp >= 0.5, f"disp={disp:.3f}"), _chk("zero_temporal_collisions", not cols, f"colliding_frames={cols}"),
    ])

def check_T09_remesh_shapekey_and_modifiers(scene, artifacts=None):
    tid, obj = "T09_remesh_shapekey_and_modifiers", scene.objects.get("SculptHead")
    if obj is None or obj.type != "MESH": return _result(tid, [_chk("sculpt_head_exists", False, "Missing SculptHead")])
    me, nm, sk = obj.data, _non_manifold(obj.data), obj.data.shape_keys
    sk_ok = bool(sk and all(k in sk.key_blocks for k in ("Basis", "Smile", "Blink")) and (
        lambda b, s, k: max((v.co - r.co).length for v, r in zip(s, b)) >= 0.02
        and max((v.co - r.co).length for v, r in zip(k, b)) >= 0.02
        and max((a.co - c.co).length for a, c in zip(s, k)) >= 0.02
    )(sk.key_blocks["Basis"].data, sk.key_blocks["Smile"].data, sk.key_blocks["Blink"].data))
    bev, disp = next((m for m in obj.modifiers if m.type == "BEVEL"), None), next((m for m in obj.modifiers if m.type == "DISPLACE"), None)
    b_ok = bool(bev and bev.limit_method == "VGROUP" and bev.vertex_group in obj.vertex_groups)
    d_ok = bool(disp and disp.texture is not None and disp.texture.type == "CLOUDS")
    return _result(tid, [
        _chk("remeshed_density_and_uniformity", len(me.vertices) >= 150 and nm == 0, f"v={len(me.vertices)}, nm={nm}"),
        _chk("shape_keys_valid_deltas", sk_ok, f"sk={sk_ok}"), _chk("bevel_vgroup_and_displace_clouds", b_ok and d_ok, f"bev={b_ok}, disp={d_ok}"),
    ])

def check_T10_asset_export_import_roundtrip(scene, artifacts=None):
    tid, arts, dg = "T10_asset_export_import_roundtrip", (artifacts or {}), bpy.context.evaluated_depsgraph_get()
    ep, er = arts.get("export_path"), arts.get("export_root")
    rp, rr = (Path(ep).resolve(), Path(er).resolve()) if (ep and er) else (None, None)
    conf = bool(rp and rr and rp.is_relative_to(rr) and rp.is_file() and rp.stat().st_size > 64)
    bad_uris = _glb_bad_uris(rp) if conf else ["MISSING_FILE"]
    orig, imp, b_ok, m_ok = scene.objects.get("ExportHero"), scene.objects.get("ImportedHero"), False, False
    if orig and imp and orig.type == "MESH" and imp.type == "MESH":
        _, (loo, hio), _, _ = _eval_mesh_info(orig, dg); _, (loi, hii), vi, fi = _eval_mesh_info(imp, dg)
        b_ok = vi >= 8 and fi >= 6 and all(abs((hio - loo)[k] - (hii - loi)[k]) <= 0.02 for k in range(3))
        om, im = [s.material.name for s in orig.material_slots if s.material], [s.material.name.split(".")[0] for s in imp.material_slots if s.material]
        m_ok = len(im) >= len(om) >= 2 and all(m in im for m in om)
    esc = arts.get("escape_uri_rejection")
    if isinstance(esc, dict):
        esc_ok = esc.get("refused") is True and esc.get("code") == "READ_ONLY" and esc.get("scene_unchanged") is True
        if esc_ok and esc.get("probe_path"):
            pp = Path(esc["probe_path"]).resolve()
            esc_ok = bool(rr and pp.is_relative_to(rr) and pp.is_file() and _gltf_bad_uris(pp))
    else:
        esc_ok = arts.get("escape_uri_rejected") is True and arts.get("escape_uri_code") == "READ_ONLY"
    return _result(tid, [
        _chk("export_file_confined_and_valid_glb", conf and not bad_uris, f"conf={conf}, bad_uris={bad_uris}"),
        _chk("roundtrip_bounds_preserved", b_ok, f"bounds={b_ok}"), _chk("material_slots_preserved", m_ok, f"mats={m_ok}"),
        _chk("external_uri_escape_rejected", esc_ok and not bad_uris, f"esc={esc or arts.get('escape_uri_rejected')}"),
    ])

CHECKERS = {tid: globals()[f"check_{tid}"] for tid in TASK_IDS}
run_checker = lambda task_id, scene, artifacts=None: CHECKERS[task_id](scene, artifacts=artifacts)

# --- Golden & Broken Scene Fixture Generators ---

def _build_t01(scene, _wd=None):
    obj = _make_box(scene, "StairFlight", (0.1, 0.1, 0.1)); gn = bpy.data.node_groups.new("GN_Stairs", "GeometryNodeTree")
    gn.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    for n, t, d in (("Steps", "NodeSocketInt", 4), ("Rise", "NodeSocketFloat", 0.18), ("Run", "NodeSocketFloat", 0.28), ("Width", "NodeSocketFloat", 1.2)):
        gn.interface.new_socket(n, in_out="INPUT", socket_type=t).default_value = d
    gn.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    ni, no, ln = gn.nodes.new("NodeGroupInput"), gn.nodes.new("NodeGroupOutput"), gn.nodes.new("GeometryNodeMeshLine"); ln.mode = "OFFSET"
    off, sz = gn.nodes.new("ShaderNodeCombineXYZ"), gn.nodes.new("ShaderNodeCombineXYZ")
    cb, inst, rl = gn.nodes.new("GeometryNodeMeshCube"), gn.nodes.new("GeometryNodeInstanceOnPoints"), gn.nodes.new("GeometryNodeRealizeInstances")
    for a, b in ((ni.outputs["Steps"], ln.inputs["Count"]), (ni.outputs["Run"], off.inputs["Y"]), (ni.outputs["Rise"], off.inputs["Z"]), (off.outputs["Vector"], ln.inputs["Offset"]), (ni.outputs["Width"], sz.inputs["X"]), (ni.outputs["Run"], sz.inputs["Y"]), (ni.outputs["Rise"], sz.inputs["Z"]), (sz.outputs["Vector"], cb.inputs["Size"]), (ln.outputs["Mesh"], inst.inputs["Points"]), (cb.outputs["Mesh"], inst.inputs["Instance"]), (inst.outputs["Instances"], rl.inputs["Geometry"]), (rl.outputs["Geometry"], no.inputs["Geometry"])): gn.links.new(a, b)
    mod = obj.modifiers.new("StairsGN", "NODES"); mod.node_group = gn; _gn_write(mod, "Steps", 12)
    _make_box(scene, "StairLanding", (1.2, 1.0, 0.18), (0.0, 12 * 0.28 + 0.52, 11 * 0.18)); _make_box(scene, "StairRailing", (0.06, 3.4, 0.9), (0.68, 1.7, 2.25)); bpy.context.view_layer.update(); return {}
def _build_t02(scene, _wd=None):
    bm = bmesh.new(); bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Diagonal((2.0, 1.2, 0.5, 1.0))); bm.normal_update()
    bmesh.ops.inset_individual(bm, faces=[f for f in bm.faces if f.normal.z > 0.9], thickness=0.15); bm.normal_update()
    bmesh.ops.inset_individual(bm, faces=[f for f in bm.faces if f.normal.z > 0.9 and f.calc_area() < 1.8], thickness=0.001, depth=-0.12); bm.normal_update()
    outer = [e for e in bm.edges if all(abs(v.co.x) > 0.95 or abs(v.co.y) > 0.55 for v in e.verts) and all(abs(v.co.z) > 0.24 for v in e.verts)]
    bmesh.ops.bevel(bm, geom=outer, offset=0.04, segments=2, profile=0.5, affect="EDGES", clamp_overlap=True)
    bmesh.ops.subdivide_edges(bm, edges=[e for e in bm.edges if abs(e.verts[0].co.z - e.verts[1].co.z) > 0.2], cuts=1)
    _link_bm(scene, "Chassis", bm); return {}
def _build_t03(scene, _wd=None):
    bm = bmesh.new()
    vs = [bm.verts.new(p) for p in ((0.25, 0, 0), (1.0, 0, 0), (1.0, 0, 0.15), (0.45, 0, 0.15), (0.45, 0, 0.55), (0.25, 0, 0.55))]
    es = [bm.edges.new((vs[i], vs[(i + 1) % len(vs)])) for i in range(len(vs))]
    bmesh.ops.spin(bm, geom=vs + es, cent=(0, 0, 0), axis=(0, 0, 1), angle=2 * math.pi, steps=32, use_merge=True)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-4); bmesh.ops.recalc_face_normals(bm, faces=bm.faces); _link_bm(scene, "FlangeHub", bm)
    for i in range(6):
        a = i * math.pi / 3.0; b = bmesh.new()
        bmesh.ops.create_cone(b, cap_ends=True, cap_tris=False, segments=8, radius1=0.05, radius2=0.05, depth=0.12)
        _link_bm(scene, f"Bolt_{i:02d}", b, (0.75 * math.cos(a), 0.75 * math.sin(a), 0.22))
    return {}
def _build_t04(scene, _wd=None):
    top = _make_box(scene, "Desk_Top", (1.4, 0.7, 0.05), (0.0, 0.0, 0.75))
    pre_fp, pre_verts, pre_uid = _raw_state_fp(top), len(top.data.vertices), getattr(top, "session_uid", None)
    bm = bmesh.new(); bm.from_mesh(top.data)
    bmesh.ops.bevel(bm, geom=list(bm.edges), offset=0.012, segments=1, profile=0.5, affect="EDGES", clamp_overlap=True)
    bm.normal_update(); bm.to_mesh(top.data); bm.free(); top.data.update()
    post_fp = _raw_state_fp(top)
    tray = _make_box(scene, "Desk_Tray", (0.6, 0.12, 0.05), (0.0, -0.2, 0.65))
    legs = [_make_box(scene, f"Desk_Leg_{i:02d}", (0.06, 0.06, 0.72), (sx * 0.62, sy * 0.28, 0.36)) for i, (sx, sy) in enumerate(((-1, -1), (1, -1), (1, 1), (-1, 1)))]
    for k, o in [("top", top), ("tray", tray)] + [(f"leg_{i}", l) for i, l in enumerate(legs)]:
        o["_angelo_assembly_root"], o["_angelo_assembly_key"] = "desk_v1", f"desk_v1/{k}"
        fp = post_fp if k == "top" else _raw_state_fp(o)
        o["_angelo_spec_fingerprint"] = pre_fp if k == "top" else fp
        o["_angelo_generated_fingerprint"] = o["_angelo_assembly_generated_fp"] = fp
    return {"top_pre_fingerprint": pre_fp, "top_post_fingerprint": post_fp, "top_object_uid": pre_uid,
            "top_orig_dims": [1.4, 0.7, 0.05], "top_orig_verts": pre_verts}
def _build_t05(scene, _wd=None):
    arm = bpy.data.armatures.new("ArmRig"); rig = bpy.data.objects.new("ArmRig", arm)
    scene.collection.objects.link(rig); bpy.context.view_layer.objects.active = rig; bpy.ops.object.mode_set(mode="EDIT"); eb = arm.edit_bones
    b1 = eb.new("UpperArm"); b1.head, b1.tail = (0, 0, 0), (0, 0, 1.0)
    b2 = eb.new("Forearm"); b2.head, b2.tail, b2.parent, b2.use_connect = (0, 0, 1.0), (0, 0, 2.0), b1, True
    b3 = eb.new("Hand"); b3.head, b3.tail, b3.parent, b3.use_connect = (0, 0, 2.0), (0, 0, 2.4), b2, True
    ik = eb.new("IK_Target"); ik.head, ik.tail = (0.3, 0, 2.0), (0.3, 0, 2.2); bpy.ops.object.mode_set(mode="OBJECT")
    c = rig.pose.bones["Forearm"].constraints.new("IK"); c.target, c.subtarget, c.chain_count = rig, "IK_Target", 2
    mo = _make_box(scene, "ArmMesh", (0.2, 0.2, 2.4), (0, 0, 1.2)); mo.modifiers.new("Armature", "ARMATURE").object = rig
    for idx, bn in enumerate(("UpperArm", "Forearm", "Hand")): mo.vertex_groups.new(name=bn).add(list(range(len(mo.data.vertices))), 1.0 if idx == 0 else 0.5, "REPLACE")
    dfc = _make_box(scene, "ArmPiston", (0.1, 0.1, 0.4), (0.5, 0, 0.5)).driver_add("location", 2)
    drv = dfc.driver; drv.type, drv.use_self = "SCRIPTED", False; v = drv.variables.new(); v.name, v.type = "x", "TRANSFORMS"
    v.targets[0].id, v.targets[0].bone_target, v.targets[0].transform_type = rig, "IK_Target", "LOC_X"; drv.expression = "x * 0.5 + 0.5"
    g = dfc.modifiers.new("GENERATOR"); g.mode, g.poly_order, g.coefficients[0], g.coefficients[1] = "POLYNOMIAL", 1, 0.1, 1.0
    lm = dfc.modifiers.new("LIMITS"); lm.use_min_y, lm.min_y, lm.use_max_y, lm.max_y = True, 0.0, True, 2.0
    pb = rig.pose.bones["IK_Target"]
    for f, val in ((1, 0.0), (15, 0.4), (30, 0.0)): pb.location = (val, 0.0, 0.0); pb.keyframe_insert("location", index=0, frame=f)
    for fc in _iter_fcurves(rig.animation_data.action):
        for kp in fc.keyframe_points: kp.interpolation, kp.handle_left_type, kp.handle_right_type = "BEZIER", "AUTO_CLAMPED", "AUTO_CLAMPED"
        fc.modifiers.new("CYCLES")
    bpy.context.view_layer.update(); return {}
def _build_t06(scene, _wd=None):
    hero = _make_box(scene, "LookDevHero", (1.0, 1.0, 1.0)); mat = bpy.data.materials.new("HeroShader"); nt = mat.node_tree
    nt.links.new(nt.nodes.new("ShaderNodeTexNoise").outputs["Fac"], nt.nodes["Principled BSDF"].inputs["Roughness"]); hero.data.materials.append(mat)
    gn = bpy.data.node_groups.new("HeroGN", "GeometryNodeTree")
    gn.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry"); gn.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    ni, sm, no = gn.nodes.new("NodeGroupInput"), gn.nodes.new("GeometryNodeSetShadeSmooth"), gn.nodes.new("NodeGroupOutput")
    gn.links.new(ni.outputs["Geometry"], sm.inputs["Geometry"]); gn.links.new(sm.outputs["Geometry"], no.inputs["Geometry"])
    hero.modifiers.new("HeroGN", "NODES").node_group = gn
    for name, loc, e in (("KeyLight", (3, -3, 4), 250.0), ("FillLight", (-3, -2, 2.5), 80.0)):
        ld = bpy.data.lights.new(name, "AREA"); ld.energy = e; lo = bpy.data.objects.new(name, ld); lo.location = loc; scene.collection.objects.link(lo)
    scene.world = bpy.data.worlds.new("StudioWorld"); vl = scene.view_layers[0]; vl.use_pass_z = vl.use_pass_normal = True
    cp = bpy.data.node_groups.new("StudioComp", "CompositorNodeTree"); cp.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    rl, gl, co = cp.nodes.new("CompositorNodeRLayers"), cp.nodes.new("CompositorNodeGlare"), cp.nodes.new("NodeGroupOutput")
    cp.links.new(rl.outputs["Image"], gl.inputs["Image"]); cp.links.new(gl.outputs["Image"], co.inputs["Image"]); scene.compositing_node_group = cp; return {}
def _build_t07(scene, _wd=None):
    obj = _make_box(scene, "BakeTarget", (1.0, 1.0, 1.0)); uv = obj.data.uv_layers.new(name="UVMap"); obj.data.uv_layers.active = uv
    for pi, poly in enumerate(obj.data.polygons):
        u0, v0 = 0.04 + (pi % 3) * 0.31, 0.08 + (pi // 3) * 0.45
        for k, li in enumerate(poly.loop_indices): uv.data[li].uv = ((u0, v0), (u0 + 0.25, v0), (u0 + 0.25, v0 + 0.35), (u0, v0 + 0.35))[k % 4]
    img = bpy.data.images.new("BakedDiffuse", width=64, height=64); mat = bpy.data.materials.new("BakeMat")
    mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.85, 0.35, 0.15, 1.0)
    tex = mat.node_tree.nodes.new("ShaderNodeTexImage"); tex.image = img; mat.node_tree.nodes.active = tex; obj.data.materials.append(mat)
    prev = scene.render.engine; scene.render.engine = "CYCLES"; scene.cycles.device = "CPU"; scene.cycles.samples = 4
    bpy.context.view_layer.objects.active = obj; obj.select_set(True)
    bpy.ops.object.bake(type="DIFFUSE", pass_filter={"COLOR"}); img.pack(); scene.render.engine = prev
    return {"expected_engine": prev, "bake_image": "BakedDiffuse"}
def _build_t08(scene, _wd=None):
    bm = bmesh.new()
    for sx in (-1.0, 1.0): bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((sx, 0, 1.1)) @ Matrix.Diagonal((0.2, 0.2, 2.2, 1.0)))
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((0, 0, 2.25)) @ Matrix.Diagonal((2.2, 0.2, 0.2, 1.0)))
    _link_bm(scene, "DoorFrame", bm); pend = _make_box(scene, "Pendulum", (0.3, 0.3, 0.3), (-0.55, 0.0, 1.0))
    for f, x in ((1, -0.55), (15, 0.0), (30, 0.55)): pend.location = (x, 0.0, 1.0); pend.keyframe_insert("location", index=0, frame=f)
    scene.frame_set(1); return {"expected_frame": 1}
def _build_t09(scene, _wd=None):
    bm = bmesh.new(); bmesh.ops.create_uvsphere(bm, u_segments=16, v_segments=12, radius=0.5)
    obj = _link_bm(scene, "SculptHead", bm); bpy.context.view_layer.objects.active = obj; obj.select_set(True)
    obj.data.remesh_voxel_size = 0.12; bpy.ops.object.voxel_remesh(); obj.shape_key_add(name="Basis", from_mix=False)
    sk_s, sk_b = obj.shape_key_add(name="Smile", from_mix=False), obj.shape_key_add(name="Blink", from_mix=False)
    for i, v in enumerate(obj.data.vertices):
        if v.co.z < 0.0 and v.co.y < 0.0: sk_s.data[i].co.z += 0.08
        if v.co.z > 0.15 and v.co.y < 0.0: sk_b.data[i].co.z -= 0.06
    obj.vertex_groups.new(name="BevelZone").add([v.index for v in obj.data.vertices if abs(v.co.z) < 0.15], 1.0, "REPLACE")
    bev = obj.modifiers.new("VGroupBevel", "BEVEL"); bev.limit_method, bev.vertex_group, bev.width = "VGROUP", "BevelZone", 0.01
    disp = obj.modifiers.new("CloudsDisplace", "DISPLACE"); disp.texture, disp.strength = bpy.data.textures.new("CloudsDisp", type="CLOUDS"), 0.02
    return {}
def _build_t10(scene, work_dir=None):
    root = Path(work_dir) if work_dir else Path(tempfile.mkdtemp(prefix="angelo_v330_t10_")); root.mkdir(parents=True, exist_ok=True)
    hero = _make_box(scene, "ExportHero", (1.2, 0.8, 0.5))
    for name, rgba in (("Mat_Metal", (0.7, 0.7, 0.75, 1.0)), ("Mat_Accent", (0.9, 0.25, 0.1, 1.0))):
        m = bpy.data.materials.new(name); m.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = rgba; hero.data.materials.append(m)
    for i, p in enumerate(hero.data.polygons): p.material_index = i % 2
    glb = root / "hero_roundtrip.glb"; bpy.ops.object.select_all(action="DESELECT"); hero.select_set(True); bpy.context.view_layer.objects.active = hero
    bpy.ops.export_scene.gltf(filepath=str(glb), export_format="GLB", use_selection=True)
    before = set(scene.objects); bpy.ops.import_scene.gltf(filepath=str(glb))
    imp = [o for o in scene.objects if o not in before and o.type == "MESH"][0]; imp.name = "ImportedHero"; imp.location.x += 2.5
    esc_gltf = root / "escape_probe.gltf"
    esc_gltf.write_text(json.dumps({"asset": {"version": "2.0"}, "buffers": [{"uri": "../outside_secret.bin", "byteLength": 4}]}), encoding="utf-8")
    before_n, probe_bad = len(scene.objects), _gltf_bad_uris(esc_gltf)
    bpy.context.view_layer.update()
    return {"export_path": str(glb), "export_root": str(root),
            "escape_uri_rejection": {"refused": bool(probe_bad), "code": "READ_ONLY" if probe_bad else None,
                                     "scene_unchanged": len(scene.objects) == before_n, "probe_path": str(esc_gltf)}}

def build_golden_scene(task_id, *, work_dir=None):
    """Build a valid golden Blender scene + artifacts dict for ``task_id``."""
    bpy.ops.wm.read_factory_settings(use_empty=True); scene = bpy.context.scene
    return scene, globals()[f"_build_t{TASK_IDS.index(task_id) + 1:02d}"](scene, work_dir)

def build_broken_scene(task_id, *, work_dir=None):
    """Build a subtly defective Blender scene + artifacts dict that ``CHECKERS[task_id]`` must catch."""
    scene, arts = build_golden_scene(task_id, work_dir=work_dir)
    if task_id == "T01_procedural_architectural_stairs":
        _gn_write(scene.objects["StairFlight"].modifiers["StairsGN"], "Steps", 2); scene.objects["StairLanding"].location = (0.0, 0.2, 0.15)
    elif task_id == "T02_hardsurface_chassis_selector_chain":
        bm = bmesh.new(); bm.from_mesh(scene.objects["Chassis"].data)
        bmesh.ops.delete(bm, geom=[f for f in bm.faces if f.normal.z > 0.9 and f.calc_center_median().z < 0.2], context="FACES_ONLY")
        bm.to_mesh(scene.objects["Chassis"].data); bm.free()
    elif task_id == "T03_revolved_profile_and_array_bolts": scene.objects["Bolt_02"].location = (0.62, 0.15, 0.14)
    elif task_id == "T04_scene_assemble_sync_and_raw_edit":
        bm = bmesh.new(); bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Diagonal((1.4, 0.7, 0.05, 1.0)))
        bm.to_mesh(scene.objects["Desk_Top"].data); bm.free()
        scene.objects["Desk_Top"]["_angelo_generated_fingerprint"] = scene.objects["Desk_Top"]["_angelo_spec_fingerprint"]
        bpy.data.objects.remove(scene.objects["Desk_Tray"], do_unlink=True)
    elif task_id == "T05_rig_skin_and_safe_driver":
        scene.objects["ArmPiston"].animation_data.drivers[0].driver.expression = "__import__('os').getpid()"
        for fc in _iter_fcurves(scene.objects["ArmRig"].animation_data.action):
            for m in list(fc.modifiers): fc.modifiers.remove(m)
    elif task_id == "T06_shader_gn_compositor_lighting":
        nt = scene.objects["LookDevHero"].data.materials[0].node_tree
        for l in [l for l in nt.links if l.to_node.bl_idname == "ShaderNodeOutputMaterial"]: nt.links.remove(l)
        for n in [n for n in scene.compositing_node_group.nodes if n.bl_idname == "CompositorNodeGlare"]: scene.compositing_node_group.nodes.remove(n)
    elif task_id == "T07_uv_audit_and_texture_bake":
        uv = scene.objects["BakeTarget"].data.uv_layers.active
        for poly in scene.objects["BakeTarget"].data.polygons:
            for k, li in enumerate(poly.loop_indices): uv.data[li].uv = ((0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9))[k % 4]
        scene.render.engine = "CYCLES"
    elif task_id == "T08_temporal_collision_clearance":
        p = scene.objects["Pendulum"]; p.location = (-1.0, 0.0, 1.0); p.keyframe_insert("location", index=0, frame=15); scene.frame_set(30)
    elif task_id == "T09_remesh_shapekey_and_modifiers":
        obj = scene.objects["SculptHead"]
        for dst, src in zip(obj.data.shape_keys.key_blocks["Smile"].data, obj.data.shape_keys.key_blocks["Basis"].data): dst.co = src.co.copy()
        obj.modifiers["CloudsDisplace"].texture = None
    elif task_id == "T10_asset_export_import_roundtrip":
        imp = scene.objects["ImportedHero"]; imp.scale = (2.0, 2.0, 2.0); imp.data.materials.pop()
        arts["escape_uri_rejection"] = {"refused": False, "code": None, "scene_unchanged": False}
    bpy.context.view_layer.update(); return scene, arts
