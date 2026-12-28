# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""MARS-02 MYCELIUM Stage: Native C++ ``_bpy._angelo_stage`` Detached-Main Multi-Zone Staging & Relink (NO_NUMPY_OK).

Cross-platform across macOS, Windows, and Linux; imports cleanly outside Blender (zero top-level
``bpy`` or ``numpy``). Inside Angelo/Blender, compiles spatial zones via ``mars_mycelium``,
executes each zone in an isolated private stage scene detached into a C++ ``PrivateStage`` ``Main``
via ``_bpy._angelo_stage.detach``, deduplicates identical Materials and Meshes by content hash via
``_bpy._angelo_stage.relink``, commits atomically into ``G_MAIN`` in 1 single Undo step, and runs
``mars_silicon_oracle.post_commit_spatial_digest`` seam verification.
"""

import copy, hashlib, json, re, time, uuid
from . import mars_mycelium, perf_flags

_NUM_SUFFIX_RE = re.compile(r"\.\d{3}$")
_SCENE_GLOBAL_KINDS = frozenset(("world_configure", "property_set", "marker_edit"))
_OBJ_REF_KEYS = ("alias", "camera_alias")


class MyceliumStageError(mars_mycelium.MyceliumError):
    """Raised when native detached-Main multi-zone staging or relink fails."""


def _try_native_stage():
    """Lazily bind ``bpy``, ``_bpy._angelo_stage``, and ``_bpy._angelo_undo`` inside Blender."""
    try: import bpy, _bpy
    except ImportError: return None, None, None
    stage_mod, undo_mod = getattr(_bpy, "_angelo_stage", None), getattr(_bpy, "_angelo_undo", None)
    if stage_mod is None or any(not callable(getattr(stage_mod, fn, None)) for fn in ("detach", "attach", "discard", "relink")):
        return None, None, None
    if getattr(getattr(bpy, "context", None), "scene", None) is None: return None, None, None
    return bpy, stage_mod, undo_mod


def native_stage_available():
    """True when running inside Angelo/Blender with native C++ ``_bpy._angelo_stage``."""
    return _try_native_stage()[1] is not None


def _flatten_program_ops(prog):
    return [op for ch in prog["programs"] for op in ch["operations"]] if "programs" in prog else list(prog.get("operations") or ())


def _extract_zone_ops(compiled):
    """Partition compiled ops into self-contained per-zone op lists plus scene-global ops."""
    slugs = [z["slug"] for z in compiled["zones"]]
    alias_to_slug = {new_ref: z["slug"] for z in compiled["zones"] for new_ref in (z.get("aliases") or {}).values()}

    def _ref_slug(ref):
        if not isinstance(ref, str) or not ref.startswith("$"): return None
        if ref in alias_to_slug: return alias_to_slug[ref]
        return next((sl for sl in slugs if ref.startswith(f"$z_{sl}_")), None)

    per_zone, global_ops, mat_defs = {sl: [] for sl in slugs}, [], {}
    for raw_op in _flatten_program_ops(compiled["program"]):
        op = copy.deepcopy(raw_op)
        kind, params = op.get("kind"), (op.get("parameters") if isinstance(op.get("parameters"), dict) else {})
        if kind == "material_principled" and isinstance(params.get("name"), str):
            mat_defs[params["name"]] = copy.deepcopy(params.get("inputs") or {})
        if kind in ("material_principled", "material_assign"):
            targets = ([op["target"]] if isinstance(op.get("target"), str) else []) + list(params.get("also") or ())
            by_slug = {}
            for tgt in targets:
                sl = _ref_slug(tgt) or (slugs[0] if slugs else None)
                if sl is not None: by_slug.setdefault(sl, []).append(tgt)
            if len(by_slug) > 1 or (kind == "material_assign" and params.get("material") in mat_defs):
                mname = params.get("name") if kind == "material_principled" else params.get("material")
                for sl, tlist in by_slug.items():
                    also_d = {"also": tlist[1:]} if len(tlist) > 1 else {}
                    if mname in mat_defs and not params.get("face_indices") and params.get("face_selector") is None:
                        per_zone[sl].append({"kind": "material_principled", "target": tlist[0],
                                             "parameters": {"name": mname, "inputs": copy.deepcopy(mat_defs[mname]), **also_d}})
                    else:
                        pc = copy.deepcopy(params); pc.pop("also", None); pc.update(also_d)
                        per_zone[sl].append({"kind": kind, "target": tlist[0], "parameters": pc})
                continue
        if kind in _SCENE_GLOBAL_KINDS: global_ops.append(op); continue
        owner = _ref_slug(op.get("target"))
        if owner is None:
            for ak in _OBJ_REF_KEYS:
                if isinstance(params.get(ak), str) and params[ak].strip():
                    owner = _ref_slug("$" + params[ak].strip().lstrip("$"))
                    if owner: break
        if owner is None and isinstance(params.get("source"), str): owner = _ref_slug(params["source"])
        if owner is None and slugs: owner = slugs[0]
        if owner is not None: per_zone[owner].append(op)
    return per_zone, global_ops


def _hash_material_bpy(mat):
    """Deterministic content hash for a Blender Material (logical name + shader graph/BSDF inputs)."""
    sig = {"base": _NUM_SUFFIX_RE.sub("", str(mat.name)), "use_nodes": bool(getattr(mat, "use_nodes", False))}
    nt = getattr(mat, "node_tree", None)
    if nt is not None:
        nodes = []
        for nd in sorted(nt.nodes, key=lambda n: (n.bl_idname, n.name)):
            ins = {}
            for inp in nd.inputs:
                if inp.is_linked or not hasattr(inp, "default_value"): continue
                v = inp.default_value
                if isinstance(v, (int, float, bool)): ins[inp.name] = round(float(v), 5)
                elif isinstance(v, str): ins[inp.name] = v
                else:
                    try: ins[inp.name] = [round(float(x), 5) for x in v]
                    except TypeError: ins[inp.name] = str(v)
            nodes.append({"t": nd.bl_idname, "n": nd.name, "i": ins})
        sig["nodes"] = nodes
        sig["links"] = sorted((lk.from_node.name, lk.from_socket.name, lk.to_node.name, lk.to_socket.name) for lk in nt.links)
    else:
        sig["dc"] = [round(float(x), 5) for x in getattr(mat, "diffuse_color", (0.8, 0.8, 0.8, 1.0))]
        sig["r"], sig["m"] = round(float(getattr(mat, "roughness", 0.5)), 5), round(float(getattr(mat, "metallic", 0.0)), 5)
    return hashlib.sha256(json.dumps(sig, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()[:24]


def _hash_mesh_bpy(mesh):
    """Deterministic geometry + material-slot content hash for a Blender Mesh datablock."""
    nv, npoly, nloop = len(mesh.vertices), len(mesh.polygons), len(mesh.loops)
    h = hashlib.sha256()
    mat_uids = [int(m.session_uid) if m is not None else 0 for m in mesh.materials]
    h.update(f"M:{nv}:{npoly}:{nloop}:{mat_uids}:".encode("utf-8"))
    if nv:
        coords = [0.0] * (nv * 3); mesh.vertices.foreach_get("co", coords)
        h.update(",".join(str(int(round(c * 10000.0))) for c in coords).encode("ascii"))
    if nloop:
        lv = [0] * nloop; mesh.loops.foreach_get("vertex_index", lv)
        h.update(b"|L:" + ",".join(str(i) for i in lv).encode("ascii"))
    if npoly:
        pl = [0] * npoly; mesh.polygons.foreach_get("loop_total", pl)
        h.update(b"|P:" + ",".join(str(i) for i in pl).encode("ascii"))
    return h.hexdigest()[:24]


def _collect_zone_owned_ids(ctx, z_scene, z_coll, anchor_scene):
    anchor_uid, by_uid = int(anchor_scene.session_uid), {}

    def _add(block):
        if block is None or getattr(block, "is_embedded_data", False): return
        uid = int(block.session_uid)
        if uid == anchor_uid or uid in by_uid: return
        if getattr(block, "use_fake_user", False): block.use_fake_user = False
        by_uid[uid] = block

    _add(z_scene); _add(z_coll)
    for b in list(ctx.owned_ids) + list(ctx.created_ids): _add(b)
    for obj in list(z_coll.objects):
        _add(obj)
        if getattr(obj, "data", None) is not None:
            _add(obj.data)
            for m in getattr(obj.data, "materials", ()): _add(m)
        for sl in getattr(obj, "material_slots", ()): _add(sl.material)
    return list(by_uid.values())


_STORE_ATTRS = {
    "SCENE": "scenes", "COLLECTION": "collections", "OBJECT": "objects", "MESH": "meshes",
    "MATERIAL": "materials", "CAMERA": "cameras", "LIGHT": "lights", "CURVE": "curves",
    "ARMATURE": "armatures", "NODETREE": "node_groups", "ACTION": "actions",
}


def _safe_remove_id(bpy, block):
    if block is None: return
    try:
        attr = _STORE_ATTRS.get(block.id_type)
        store = getattr(bpy.data, attr, None) if attr else None
        if store is not None: store.remove(block)
    except Exception: pass


def _ensure_undo_ready(bpy, undo_mod):
    if getattr(getattr(bpy, "app", None), "background", False) and undo_mod is not None:
        keep_fn = getattr(undo_mod, "keep_background_document", None)
        if callable(keep_fn):
            try: keep_fn()
            except Exception: pass


def _host_spatial_digest(compiled, *, environ=None):
    if not perf_flags.mars_rt_oracle(environ=environ):
        return {"disabled": True, "floating_count": 0, "overlap_count": 0, "camera_ok": None, "hints": []}
    sc = compiled["spatial_contract"]
    proxy_objs = [{"name": z["name"], "min": z["scene_bounds"]["min"], "max": z["scene_bounds"]["max"]}
                  for z in compiled["zones"] if isinstance(z.get("scene_bounds"), dict) and z["scene_bounds"].get("min")]
    try:
        import numpy  # noqa: F401
        from . import mars_silicon_oracle
        if proxy_objs: return mars_silicon_oracle.post_commit_spatial_digest({"objects": proxy_objs}, environ=environ)
    except Exception: pass
    hints = [f"ground:{u['zone'][:16]}" for u in (sc.get("ungrounded_zones") or ())[:2]]
    hints.extend(f"sep:{o['zones'][0][:8]}/{o['zones'][1][:8]}" for o in (sc.get("cross_zone_overlaps") or ())[:3])
    return {"floating_count": len(sc.get("ungrounded_zones") or ()), "overlap_count": len(sc.get("cross_zone_overlaps") or ()), "camera_ok": None, "hints": hints[:5]}


def _apply_global_ops(bpy, anchor_scene, global_ops):
    applied = 0
    for op in global_ops:
        kind, params = op.get("kind"), (op.get("parameters") or {})
        if kind == "world_configure":
            world = anchor_scene.world or bpy.data.worlds.new("MyceliumWorld")
            anchor_scene.world = world; world.use_nodes = True
            bg = next((n for n in world.node_tree.nodes if n.type == "BACKGROUND"), None)
            if bg is not None:
                if "strength" in params: bg.inputs["Strength"].default_value = float(params["strength"])
                if isinstance(params.get("color"), (list, tuple)) and len(params["color"]) >= 3:
                    bg.inputs["Color"].default_value = (*[float(c) for c in params["color"][:3]], 1.0)
            applied += 1
        elif kind == "property_set":
            for path, val in (params.get("values") or {}).items():
                parts, cur = str(path).split("."), anchor_scene
                try:
                    for p in parts[:-1]: cur = getattr(cur, p)
                    setattr(cur, parts[-1], val)
                except Exception: pass
            applied += 1
    return applied


class MyceliumDetachedStageRunner:
    """Native C++ detached-Main multi-zone stage runner with content-hash relink & 1-Undo commit."""

    def __init__(self, *, max_workers=4, create_zone_collections=True, verify_oracle=True,
                 undo_message="Mycelium Multi-Zone Stage", environ=None):
        self.max_workers = max(1, int(max_workers or 4))
        self.create_zone_collections, self.verify_oracle = bool(create_zone_collections), bool(verify_oracle)
        self.undo_message, self._environ = str(undo_message or "Mycelium Multi-Zone Stage"), environ

    def run(self, zones, *, palette=None, base_args=None, scene_handle=None,
            auto_ground_z=False, bounds_mode="WARN", optimize=None, dry_run=False, environ=None):
        """Compile zones in parallel; stage in detached native Mains inside Blender or return host plan."""
        t0 = time.perf_counter()
        env = self._environ if environ is None else environ
        compiled = mars_mycelium.compile_spatial_zones(
            zones, palette=palette, max_workers=self.max_workers, base_args=base_args,
            scene_handle=scene_handle, auto_ground_z=auto_ground_z, bounds_mode=bounds_mode,
            optimize=optimize, environ=env,
        )
        bpy, stage_mod, undo_mod = (None, None, None) if dry_run else _try_native_stage()
        if bpy is None or stage_mod is None:
            per_zone, global_ops = _extract_zone_ops(compiled)
            zone_stages = [{
                "name": z["name"], "slug": z["slug"], "collection_name": f"Zone_{z['slug']}",
                "op_count": len(per_zone.get(z["slug"]) or ()), "detached_main": False,
                "objects": [], "bounds": z["bounds"], "grounded": z["grounded"],
            } for z in compiled["zones"]]
            digest = _host_spatial_digest(compiled, environ=env) if self.verify_oracle else None
            dt_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            perf_flags.record_trace("mars_mycelium_stage", dt_ms, tool="mars_mycelium_stage",
                                    extra={"backend": "HOST_PLAN", "zones": len(zone_stages)}, environ=env)
            return {
                "ok": True, "backend": "HOST_PLAN", "compiled": compiled, "program": compiled["program"],
                "spatial_contract": compiled["spatial_contract"], "zone_stages": zone_stages,
                "global_ops": len(global_ops),
                "dedup": {"materials_deduped": len(compiled["materials"]["shared_across_zones"]),
                          "meshes_deduped": compiled["stats"]["instanced_count"], "relink_pairs": 0},
                "undo_steps": 0, "spatial_digest": digest, "elapsed_ms": dt_ms,
            }

        iso = mars_mycelium.compile_spatial_zones(
            zones, palette=palette, max_workers=self.max_workers, base_args=base_args,
            scene_handle=scene_handle, auto_ground_z=auto_ground_z, bounds_mode=bounds_mode,
            optimize=False, environ=env,
        )
        per_zone, global_ops = _extract_zone_ops(iso)
        return self._run_native_detached(bpy, stage_mod, undo_mod, compiled, iso, per_zone, global_ops, t0, env)

    def _run_native_detached(self, bpy, stage_mod, undo_mod, compiled, iso, per_zone, global_ops, t0, env):
        from .action_context import StagedActionContext
        from .action_kernels import apply_operation

        anchor = bpy.context.scene
        _ensure_undo_ready(bpy, undo_mod)
        detached_records, active_cleanup = [], []
        try:
            for z in iso["zones"]:
                slug, z_ops = z["slug"], (per_zone.get(z["slug"]) or [])
                token = f"myc_{slug}_{uuid.uuid4().hex[:8]}"
                z_scene = bpy.data.scenes.new(f"__angelo_stage_{token}")
                z_scene["_angelo_program_stage"] = token
                z_coll = bpy.data.collections.new(f"__angelo_stage_objects_{token}")
                z_scene.collection.children.link(z_coll)
                active_cleanup = [z_scene, z_coll]
                ctx = StagedActionContext(z_scene, z_coll, owned_ids=[z_scene, z_coll], view_layer=z_scene.view_layers[0], operations=z_ops)
                with bpy.context.temp_override(scene=z_scene, view_layer=z_scene.view_layers[0]):
                    for op in z_ops: apply_operation(ctx, op)
                owned = _collect_zone_owned_ids(ctx, z_scene, z_coll, anchor)
                active_cleanup = list(owned)
                capsule = stage_mod.detach(z_scene, owned, anchor)
                if capsule is None:
                    raise MyceliumStageError(f"Zone {z['name']!r} failed native closed-graph detach")
                active_cleanup = []
                detached_records.append({
                    "name": z["name"], "slug": slug, "capsule": capsule, "op_count": len(z_ops),
                    "scene_name": f"__angelo_stage_{token}", "coll_name": f"__angelo_stage_objects_{token}",
                    "bounds": z["bounds"], "grounded": z["grounded"],
                })
        except Exception:
            for blk in reversed(active_cleanup): _safe_remove_id(bpy, blk)
            for rec in detached_records:
                try: stage_mod.discard(rec["capsule"])
                except Exception: pass
            raise

        all_objs, all_mats, all_meshes, stage_shells, zone_stage_objs = [], [], [], [], {}
        for rec in detached_records:
            stage_mod.attach(rec["capsule"])
            z_scene, z_coll = bpy.data.scenes.get(rec["scene_name"]), bpy.data.collections.get(rec["coll_name"])
            z_objs = list(z_coll.objects) if z_coll is not None else []
            zone_stage_objs[rec["slug"]] = (z_scene, z_coll, z_objs); all_objs.extend(z_objs)
            if z_scene is not None: stage_shells.append(z_scene)
            if z_coll is not None: stage_shells.append(z_coll)
            for obj in z_objs:
                if getattr(obj, "type", None) == "MESH" and obj.data is not None:
                    all_meshes.append(obj.data)
                    all_mats.extend(m for m in obj.data.materials if m is not None)
                all_mats.extend(sl.material for sl in obj.material_slots if sl.material is not None)

        mat_canon, mat_pairs, dup_mats, seen_m = {}, [], [], set()
        for mat in all_mats:
            uid = int(mat.session_uid)
            if uid in seen_m: continue
            seen_m.add(uid); mh = _hash_material_bpy(mat)
            if mh in mat_canon: mat_pairs.append((mat, mat_canon[mh])); dup_mats.append(mat)
            else: mat_canon[mh] = mat

        relink_count = 0
        if mat_pairs:
            holders = list({int(b.session_uid): b for b in (*all_objs, *all_meshes, *all_mats) if b is not None}.values())
            stage_mod.relink(holders, mat_pairs); relink_count += len(mat_pairs)
            for dm in dup_mats: _safe_remove_id(bpy, dm)
            for cm in mat_canon.values():
                clean = _NUM_SUFFIX_RE.sub("", cm.name)
                if clean != cm.name and clean not in bpy.data.materials: cm.name = clean

        mesh_canon, mesh_pairs, dup_meshes, seen_g = {}, [], [], set()
        for me in all_meshes:
            uid = int(me.session_uid)
            if uid in seen_g: continue
            seen_g.add(uid); gh = _hash_mesh_bpy(me)
            if gh in mesh_canon: mesh_pairs.append((me, mesh_canon[gh])); dup_meshes.append(me)
            else: mesh_canon[gh] = me

        if mesh_pairs:
            live_h = list({int(b.session_uid): b for b in (*all_objs, *mesh_canon.values()) if b is not None}.values())
            stage_mod.relink(live_h, mesh_pairs); relink_count += len(mesh_pairs)
            for dme in dup_meshes: _safe_remove_id(bpy, dme)

        zone_stages = []
        for rec in detached_records:
            slug = rec["slug"]; z_scene, z_coll, z_objs = zone_stage_objs[slug]
            cname = f"Zone_{slug}"
            if self.create_zone_collections:
                target_coll = bpy.data.collections.get(cname) or bpy.data.collections.new(cname)
                if target_coll.name not in anchor.collection.children: anchor.collection.children.link(target_coll)
            else:
                target_coll, cname = anchor.collection, anchor.collection.name
            for obj in z_objs:
                if obj.name not in target_coll.objects: target_coll.objects.link(obj)
                if z_coll is not None and obj.name in z_coll.objects: z_coll.objects.unlink(obj)
            zone_stages.append({
                "name": rec["name"], "slug": slug, "collection_name": cname, "op_count": rec["op_count"],
                "detached_main": True, "objects": [o.name for o in z_objs], "bounds": rec["bounds"], "grounded": rec["grounded"],
            })

        for blk in stage_shells: _safe_remove_id(bpy, blk)
        global_applied = _apply_global_ops(bpy, anchor, global_ops)
        anchor.view_layers[0].update()

        undo_steps = 0
        try:
            if "FINISHED" in bpy.ops.ed.undo_push(message=self.undo_message): undo_steps = 1
        except Exception: undo_steps = 0

        digest = None
        if self.verify_oracle:
            from . import mars_silicon_oracle
            digest = mars_silicon_oracle.post_commit_spatial_digest(anchor, environ=env)

        dt_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        perf_flags.record_trace("mars_mycelium_stage", dt_ms, tool="mars_mycelium_stage",
                                extra={"backend": "NATIVE_DETACHED_STAGE", "zones": len(zone_stages),
                                       "materials_deduped": len(dup_mats), "meshes_deduped": len(dup_meshes),
                                       "relink_pairs": relink_count, "undo_steps": undo_steps}, environ=env)
        return {
            "ok": True, "backend": "NATIVE_DETACHED_STAGE", "compiled": compiled, "program": compiled["program"],
            "spatial_contract": compiled["spatial_contract"], "zone_stages": zone_stages, "global_ops": global_applied,
            "dedup": {"materials_deduped": len(dup_mats), "meshes_deduped": len(dup_meshes),
                      "relink_pairs": relink_count, "canonical_materials": sorted(m.name for m in mat_canon.values())},
            "undo_steps": undo_steps, "spatial_digest": digest, "elapsed_ms": dt_ms,
        }
