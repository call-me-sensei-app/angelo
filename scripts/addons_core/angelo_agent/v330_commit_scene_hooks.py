# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scene, image, rigidbody, and assembly post-commit hooks for Angelo v3.3.0."""

import contextlib
from pathlib import Path

try:
    import bpy
except ImportError:  # Host unit tests outside Blender.
    bpy = None

try:
    import numpy as _np
except ImportError:
    _np = None

from . import rna_rules
from .action_selectors_v2 import select_objects
from .program_fields import set_transforms, transform_values
from .program_jobs import ProgramError
from .program_transfers import _live_id, _set_settings, _settings
from .safe_math_ast import compile_expr
from .v300_path_guard import require_read_path, require_write_path, safe_filename

_ASM_PREFIX = "_angelo_assembly_"


@contextlib.contextmanager
def _scene_override(scene, view_layer, **extra):
    with bpy.context.temp_override(window=None, area=None, region=None):
        with bpy.context.temp_override(scene=scene, view_layer=view_layer, **extra):
            yield


def _apply_rigidbody(stage, live_scene, source_map, undo_journal, resolve_live):
    rb_cfg = stage.extras.get("v330_rigidbody") or {}
    if not rb_cfg:
        return
    vl = live_scene.view_layers[0]
    wcfg = rb_cfg.get("world")
    if isinstance(wcfg, dict):
        had_w = live_scene.rigidbody_world is not None
        prev_w = (live_scene.rigidbody_world.substeps_per_frame, live_scene.rigidbody_world.solver_iterations,
                  live_scene.rigidbody_world.time_scale) if had_w else None
        with _scene_override(live_scene, vl):
            if live_scene.rigidbody_world is None:
                bpy.ops.rigidbody.world_add()
        rbw = live_scene.rigidbody_world
        rbw.substeps_per_frame, rbw.solver_iterations, rbw.time_scale = (
            int(wcfg["substeps_per_frame"]), int(wcfg["solver_iterations"]), float(wcfg["time_scale"]))
        def _rb_world(sc=live_scene, v=vl, had=had_w, pw=prev_w):
            with _scene_override(sc, v):
                if not had and sc.rigidbody_world is not None:
                    bpy.ops.rigidbody.world_remove()
                elif had and sc.rigidbody_world is not None and pw is not None:
                    sc.rigidbody_world.substeps_per_frame, sc.rigidbody_world.solver_iterations, sc.rigidbody_world.time_scale = pw
        undo_journal.append(_rb_world)
    for item in rb_cfg.get("ops") or ():
        live_obj = resolve_live(stage, live_scene, item.get("target"))
        if live_obj is None:
            continue
        op = item["op"]
        if live_obj.name not in live_scene.objects:
            with _scene_override(live_scene, vl):
                if live_scene.rigidbody_world is None:
                    bpy.ops.rigidbody.world_add()
            rbw = live_scene.rigidbody_world
            if op == "OBJECT_ADD" and rbw.collection is not None and live_obj.name not in rbw.collection.objects:
                rbw.collection.objects.link(live_obj)
            elif op == "CONSTRAINT_ADD":
                if rbw.constraints is not None and live_obj.name not in rbw.constraints.objects:
                    rbw.constraints.objects.link(live_obj)
                if live_obj.rigid_body_constraint is not None:
                    rbc = live_obj.rigid_body_constraint
                    if rbc.object1 is not None: rbc.object1 = _live_id(rbc.object1, source_map)
                    if rbc.object2 is not None: rbc.object2 = _live_id(rbc.object2, source_map)
            continue
        had_rb, had_rbc = live_obj.rigid_body is not None, live_obj.rigid_body_constraint is not None
        prev_rb = _settings(live_obj.rigid_body) if had_rb else None
        prev_rbc = _settings(live_obj.rigid_body_constraint) if had_rbc else None
        with _scene_override(live_scene, vl, object=live_obj, active_object=live_obj, selected_objects=[live_obj]):
            if op == "OBJECT_ADD":
                bpy.ops.rigidbody.object_add(type=item["body_type"])
                rb = live_obj.rigid_body
                rb.collision_shape, rb.mass = item["shape"], float(item["mass"])
                rb.friction, rb.restitution = float(item["friction"]), float(item["bounciness"])
                rb.collision_margin, rb.kinematic = float(item["collision_margin"]), bool(item["kinematic"])
            elif op == "OBJECT_REMOVE" and live_obj.rigid_body is not None:
                bpy.ops.rigidbody.object_remove()
            elif op == "CONSTRAINT_ADD":
                bpy.ops.rigidbody.constraint_add(type=item["constraint_type"])
                rbc = live_obj.rigid_body_constraint
                rbc.disable_collisions, rbc.use_breaking = bool(item["disable_collisions"]), bool(item["use_breaking"])
                rbc.breaking_threshold = float(item["breaking_threshold"])
                if item.get("object1"): rbc.object1 = resolve_live(stage, live_scene, item["object1"])
                if item.get("object2"): rbc.object2 = resolve_live(stage, live_scene, item["object2"])
            elif op == "CONSTRAINT_REMOVE" and live_obj.rigid_body_constraint is not None:
                bpy.ops.rigidbody.constraint_remove()
        def _rb_obj(sc=live_scene, v=vl, o=live_obj, hrb=had_rb, prb=prev_rb, hrc=had_rbc, prc=prev_rbc):
            with _scene_override(sc, v, object=o, active_object=o, selected_objects=[o]):
                if not hrb and o.rigid_body is not None: bpy.ops.rigidbody.object_remove()
                elif hrb and prb is not None:
                    if o.rigid_body is None: bpy.ops.rigidbody.object_add()
                    _set_settings(o.rigid_body, prb, {})
                if not hrc and o.rigid_body_constraint is not None: bpy.ops.rigidbody.constraint_remove()
                elif hrc and prc is not None:
                    if o.rigid_body_constraint is None: bpy.ops.rigidbody.constraint_add()
                    _set_settings(o.rigid_body_constraint, prc, {})
        undo_journal.append(_rb_obj)


def _read_pixels_buf(img):
    w, h = int(img.size[0]), int(img.size[1])
    total = w * h * 4
    if _np is not None and total > 0 and len(img.pixels) == total:
        buf = _np.empty(total, dtype=_np.float32)
        img.pixels.foreach_get(buf)
        return buf
    return list(img.pixels[:])


def _apply_pixel_op(img, op, p):
    if op == "RESIZE":
        img.scale(int(p["width"]), int(p["height"]))
        return
    w, h = int(img.size[0]), int(img.size[1])
    total = w * h * 4
    if _np is not None and total > 0 and len(img.pixels) == total:
        px = _np.empty(total, dtype=_np.float32)
        img.pixels.foreach_get(px)
        arr = px.reshape(h, w, 4)
        if op == "INVERT":
            ch = p["invert_channels"]
            for c in range(4):
                if ch[c]:
                    arr[:, :, c] = _np.subtract(1.0, arr[:, :, c], dtype=_np.float64).astype(_np.float32)
            img.pixels.foreach_set(px)
        elif op == "FLIP":
            if p.get("flip_y"):
                arr = arr[::-1, :, :]
            if p.get("flip_x"):
                arr = arr[:, ::-1, :]
            img.pixels.foreach_set(_np.ascontiguousarray(arr).ravel())
        elif op == "ROTATE":
            deg = int(p["degrees"])
            nw, nh = (h, w) if deg in (90, 270) else (w, h)
            if deg == 90:
                out = arr.transpose(1, 0, 2)[::-1, :, :]
            elif deg == 180:
                out = arr[::-1, ::-1, :]
            else:
                out = arr.transpose(1, 0, 2)[:, ::-1, :]
            if (nw, nh) != (w, h):
                img.scale(nw, nh)
            img.pixels.foreach_set(_np.ascontiguousarray(out).ravel())
        img.update()
        return
    px = list(img.pixels[:])
    if op == "INVERT":
        ch = p["invert_channels"]
        img.pixels.foreach_set([(1.0 - px[i] if ch[i % 4] else px[i]) for i in range(len(px))])
    elif op == "FLIP":
        rows = [px[r * w * 4:(r + 1) * w * 4] for r in range(h)]
        if p.get("flip_y"): rows.reverse()
        if p.get("flip_x"): rows = [[v for c in range(w - 1, -1, -1) for v in row[c * 4:(c + 1) * 4]] for row in rows]
        img.pixels.foreach_set([v for row in rows for v in row])
    elif op == "ROTATE":
        deg = int(p["degrees"])
        nw, nh = (h, w) if deg in (90, 270) else (w, h)
        out = [0.0] * (nw * nh * 4)
        for y in range(h):
            for x in range(w):
                nx, ny = (y, w - 1 - x) if deg == 90 else (w - 1 - x, h - 1 - y) if deg == 180 else (h - 1 - y, x)
                out[(ny * nw + nx) * 4:(ny * nw + nx) * 4 + 4] = px[(y * w + x) * 4:(y * w + x) * 4 + 4]
        if (nw, nh) != (w, h): img.scale(nw, nh)
        img.pixels.foreach_set(out)
    img.update()


def _apply_image_writes(stage, undo_journal):
    for item in stage.extras.get("v330_image_writes") or ():
        op, name = item["op"], item["image_name"]
        img = bpy.data.images.get(name)
        if img is None:
            raise ProgramError(f"image_manage {op}: image {name!r} no longer exists at commit", code="STALE_DEPENDENCY")
        if op == "SAVE_AS":
            fp = require_write_path(item["filepath"], forbid_symlinks=True)
            if fp.exists() and not item.get("overwrite", False):
                raise ProgramError(f"Refusing to overwrite '{fp}' without overwrite=true", code="VALIDATION")
            existed, prev_b = fp.is_file(), fp.read_bytes() if fp.is_file() else b""
            prev_raw, prev_fmt = img.filepath_raw, img.file_format
            fp.parent.mkdir(parents=True, exist_ok=True)
            img.filepath_raw, img.file_format = str(fp), item["file_format"]
            img.save()
            def _rb_save(im=img, path=fp, had=existed, old=prev_b, pr=prev_raw, pf=prev_fmt):
                im.filepath_raw, im.file_format = pr, pf
                if had: path.write_bytes(old)
                elif path.is_file(): path.unlink()
            undo_journal.append(_rb_save)
        elif op == "PACK":
            was_packed = img.packed_file is not None
            img.pack()
            if not was_packed:
                undo_journal.append(lambda im=img: im.unpack(method="REMOVE") if im.packed_file is not None else None)
        elif op == "UNPACK":
            raw_dest = bpy.path.abspath(img.filepath) if img.filepath else (
                str(Path(bpy.data.filepath).parent / "textures" / safe_filename(img.name)) if bpy.data.filepath else "")
            require_write_path(raw_dest, forbid_symlinks=True)
            img.unpack(method="USE_LOCAL")
        elif op in ("RESIZE", "FLIP", "INVERT", "ROTATE"):
            ow, oh, opx = int(img.size[0]), int(img.size[1]), _read_pixels_buf(img)
            _apply_pixel_op(img, op, item)
            def _rb_px(im=img, w=ow, h=oh, px=opx):
                if (int(im.size[0]), int(im.size[1])) != (w, h): im.scale(w, h)
                im.pixels.foreach_set(px); im.update()
            undo_journal.append(_rb_px)
        elif op == "UDIM_TILE":
            tnum, top = int(item["tile_number"]), item["tile_op"]
            if top == "ADD":
                img.tiles.new(tile_number=tnum)
                undo_journal.append(lambda im=img, tn=tnum: im.tiles.remove(im.tiles.get(tn)) if im.tiles.get(tn) else None)
            elif top == "REMOVE" and img.tiles.get(tnum) is not None:
                img.tiles.remove(img.tiles.get(tnum))
                undo_journal.append(lambda im=img, tn=tnum: im.tiles.new(tile_number=tn))


def _apply_scene_ops(stage, live_scene, field_journal, undo_journal, keep_roots, resolve_live):
    owned_uids = {int(b.session_uid) for b in stage.owned_ids + list(stage.context.created_ids) if b is not None}
    for item in stage.extras.get("v330_scene_ops") or ():
        op, p = item["op"], item["params"]
        if op == "ORPHANS_PURGE" and not p.get("dry_run", True):
            colls = p.get("datablock_types") or ["meshes", "materials", "node_groups", "images", "actions", "armatures", "curves"]
            orphans = [b for c in colls for b in list(getattr(bpy.data, c, ()))
                       if b.users == 0 and not getattr(b, "use_fake_user", False) and int(b.session_uid) not in owned_uids]
            if orphans:
                bpy.data.batch_remove(ids=orphans)
        elif op == "OBJECTS_RENAME":
            for i, o in enumerate(select_objects(live_scene.objects, p.get("object_set") or {})):
                old = o.name
                new = old.replace(p["find"], p.get("replace") or "") if p.get("find") else (p.get("pattern") or "{name}").format(name=old, i=i, type=o.type)
                field_journal.append((o, "name", old))
                o.name = new
        elif op == "BULK_SET":
            rna_rules.screen_path(p["property_path"])
            objs = select_objects(live_scene.objects, p.get("object_set") or {})
            compiled = compile_expr(p["expr"], allowed_vars=("i", "n", "x", "y", "z"), require_prefix=True) if p.get("expr") else None
            for i, o in enumerate(objs):
                val = compiled.eval({"i": float(i), "n": float(len(objs)), "x": float(o.location[0]),
                                     "y": float(o.location[1]), "z": float(o.location[2])}) if compiled else p["value"]
                holder, prop = rna_rules.resolve(o, p["property_path"])
                prev = rna_rules.read(holder, prop)
                rna_rules.write(holder, prop, p["property_path"], val)
                undo_journal.append(lambda h=holder, pr=prop, pt=p["property_path"], pv=prev: rna_rules.write(h, pr, pt, pv))
        elif op == "COLLECTION_MANAGE":
            cop, cname = p["collection_op"], p.get("collection") or "AngeloCollection"
            if cop == "CREATE":
                col = bpy.data.collections.new(cname)
                parent = bpy.data.collections.get(p["parent_collection"]) if p.get("parent_collection") else live_scene.collection
                parent.children.link(col)
                undo_journal.append(lambda c=col, pr=parent: (pr.children.unlink(c), bpy.data.collections.remove(c)))
            elif cop == "DELETE" and cname in bpy.data.collections:
                col = bpy.data.collections[cname]
                old_objs = list(col.objects)
                bpy.data.collections.remove(col)
                def _rb_dc(nm=cname, obs=old_objs, sc=live_scene):
                    c = bpy.data.collections.new(nm); sc.collection.children.link(c)
                    for o in obs: c.objects.link(o)
                undo_journal.append(_rb_dc)
            elif cop in ("LINK", "UNLINK", "MOVE"):
                col = bpy.data.collections.get(cname)
                if col is None: raise ProgramError(f"Collection '{cname}' not found", code="VALIDATION")
                for o in select_objects(live_scene.objects, p.get("object_set") or {}):
                    if cop == "MOVE":
                        for old_c in list(o.users_collection):
                            old_c.objects.unlink(o)
                            undo_journal.append(lambda c=old_c, ob=o: c.objects.link(ob) if ob.name not in c.objects else None)
                    if cop in ("LINK", "MOVE") and o.name not in col.objects:
                        col.objects.link(o)
                        undo_journal.append(lambda c=col, ob=o: c.objects.unlink(ob) if ob.name in c.objects else None)
                    elif cop == "UNLINK" and o.name in col.objects:
                        col.objects.unlink(o)
                        undo_journal.append(lambda c=col, ob=o: c.objects.link(ob) if ob.name not in c.objects else None)
            elif cop == "SET_FLAGS" and cname in bpy.data.collections:
                col = bpy.data.collections[cname]
                for fk, fv in (p.get("flags") or {}).items():
                    if fk in ("hide_viewport", "hide_render", "hide_select") and hasattr(col, fk):
                        field_journal.append((col, fk, getattr(col, fk))); setattr(col, fk, bool(fv))
        elif op == "VIEW_LAYER_PASSES":
            vl = live_scene.view_layers.get(p["view_layer"]) if p.get("view_layer") else live_scene.view_layers[0]
            for k, v in (p.get("passes") or {}).items():
                if hasattr(vl, k) and k.startswith("use_pass_"):
                    field_journal.append((vl, k, getattr(vl, k))); setattr(vl, k, bool(v))
            for a in p.get("aovs") or ():
                if a.get("op", "ADD") == "ADD":
                    aov = vl.aovs.add(); aov.name, aov.type = a["name"], a.get("type", "COLOR")
                    undo_journal.append(lambda v=vl, av=aov: v.aovs.remove(av))
            for lg in p.get("lightgroups") or ():
                if lg.get("op", "ADD") == "ADD":
                    lgo = vl.lightgroups.add(name=lg["name"])
                    undo_journal.append(lambda v=vl, l=lgo: v.lightgroups.remove(l))
            ll = p.get("light_linking")
            if isinstance(ll, dict) and ll.get("light"):
                lo = resolve_live(stage, live_scene, ll["light"])
                if lo is not None:
                    for f in ("receiver_collection", "blocker_collection"):
                        if ll.get(f) and hasattr(lo.light_linking, f):
                            col = bpy.data.collections.get(ll[f]) or bpy.data.collections.new(ll[f])
                            field_journal.append((lo.light_linking, f, getattr(lo.light_linking, f)))
                            setattr(lo.light_linking, f, col)
        elif op == "BLEND_APPEND_LINK":
            safe = require_read_path(p["filepath"], forbid_symlinks=True)
            if not safe.is_file(): raise ProgramError(f"Blend file not found: {safe}", code="VALIDATION")
            db_attr = str(p["datablock_type"]).lower()
            with bpy.data.libraries.load(str(safe), link=bool(p.get("link", False))) as (data_from, data_to):
                avail = getattr(data_from, db_attr, [])
                setattr(data_to, db_attr, [n for n in (p.get("names") or avail) if n in avail])
            loaded = [b for b in (getattr(data_to, db_attr, ()) or ()) if b is not None]
            for block in loaded:
                keep_roots.append(block)
                if db_attr == "objects" and block.name not in live_scene.objects:
                    live_scene.collection.objects.link(block)
            undo_journal.append(lambda ids=loaded: bpy.data.batch_remove(ids=ids))


def _sync_asm_props(live_obj, prop_dict, undo_journal):
    for key, val in prop_dict.items():
        if not isinstance(key, str) or not key.startswith(_ASM_PREFIX):
            continue
        had, prev = key in live_obj, live_obj.get(key)
        live_obj[key] = val
        def _rb(o=live_obj, k=key, h=had, p=prev):
            if h: o[k] = p
            elif k in o: del o[k]
        undo_journal.append(_rb)


def _apply_assembly_hooks(stage, live_scene, source_map, field_journal, undo_journal, keep_roots, resolve_live):
    ex = stage.extras
    writes_bound = set(stage.binding.get("writes", ()))
    prunes_raw = ex.get("v330_assembly_prunes") or ()
    pruned_handles = {it["handle"] if isinstance(it, dict) else it for it in prunes_raw}
    for handle in ex.get("v330_assembly_live") or ():
        if handle in pruned_handles or handle not in stage.originals or handle not in stage.objects:
            continue
        orig, staged = stage.originals[handle], stage.objects[handle]
        if handle not in writes_bound and handle in stage.changes:
            res = stage.changes[handle]
            if res & {"mesh", "data"} and orig.data != staged.data:
                field_journal.append((orig, "data", orig.data)); orig.data = staged.data
                for t_sl, s_sl in zip(orig.material_slots, staged.material_slots):
                    t_sl.link, t_sl.material = s_sl.link, s_sl.material
            if "transforms" in res:
                prev_t = transform_values(orig); set_transforms(orig, transform_values(staged))
                undo_journal.append(lambda o=orig, pt=prev_t: set_transforms(o, pt))
            prev_mods = [(m.name, m.type, _settings(m)) for m in orig.modifiers]
            def _rb_mods(o=orig, snap=prev_mods):
                for m in list(o.modifiers): o.modifiers.remove(m)
                for mn, mt, ms in snap:
                    nm = o.modifiers.new(mn, mt); _set_settings(nm, ms, {})
            undo_journal.append(_rb_mods)
            wanted_mods = {m.name: m.type for m in staged.modifiers}
            for lm in list(orig.modifiers):
                if lm.name not in wanted_mods or lm.type != wanted_mods[lm.name]:
                    orig.modifiers.remove(lm)
            for sm in staged.modifiers:
                lm = orig.modifiers.get(sm.name) or orig.modifiers.new(sm.name, sm.type)
                _set_settings(lm, _settings(sm), source_map)
            keep_roots.append(orig)
        asm_props = {k: staged[k] for k in staged.keys() if k.startswith(_ASM_PREFIX)}
        if asm_props:
            _sync_asm_props(orig, asm_props, undo_journal)
    raw_props = ex.get("v330_assembly_props") or {}
    for entry in (raw_props.items() if isinstance(raw_props, dict) else raw_props):
        ref, pmap = (entry["target"], entry["props"]) if isinstance(entry, dict) else entry
        live_obj = resolve_live(stage, live_scene, ref)
        if live_obj is not None and isinstance(pmap, dict):
            _sync_asm_props(live_obj, pmap, undo_journal)
    raw_parents = ex.get("v330_assembly_parents") or {}
    for entry in (raw_parents.items() if isinstance(raw_parents, dict) else raw_parents):
        ref, pref = (entry["target"], entry["parent"]) if isinstance(entry, dict) else entry
        live_obj = resolve_live(stage, live_scene, ref)
        if live_obj is None: continue
        new_p = resolve_live(stage, live_scene, pref) if pref is not None else None
        old_p, old_pt, old_mpi = live_obj.parent, live_obj.parent_type, live_obj.matrix_parent_inverse.copy()
        live_obj.parent = new_p
        undo_journal.append(lambda o=live_obj, op=old_p, opt=old_pt, ompi=old_mpi: (
            setattr(o, "parent", op), setattr(o, "parent_type", opt), setattr(o, "matrix_parent_inverse", ompi)))
    deferred_remove = ex.setdefault("_v330_doomed_objects", [])
    for item in prunes_raw:
        req_root = item.get("assembly_id") if isinstance(item, dict) else None
        ref = item.get("handle", item.get("name", item.get("uid"))) if isinstance(item, dict) else item
        live_obj = resolve_live(stage, live_scene, ref)
        if live_obj is None: continue
        cur_root = live_obj.get("_angelo_assembly_root")
        if not cur_root or (req_root is not None and cur_root != req_root): continue
        old_cols = list(live_obj.users_collection)
        for col in old_cols:
            if live_obj.name in col.objects:
                col.objects.unlink(live_obj)
        if not live_obj.users_collection and live_obj not in deferred_remove:
            deferred_remove.append(live_obj)
        def _rb_pr(ob=live_obj, cols=old_cols):
            for c in cols:
                if ob.name not in c.objects:
                    c.objects.link(ob)
        undo_journal.append(_rb_pr)


def apply_scene_and_assembly(stage, live_scene, source_map, field_journal, undo_journal, keep_roots, resolve_live):
    _apply_rigidbody(stage, live_scene, source_map, undo_journal, resolve_live)
    _apply_image_writes(stage, undo_journal)
    _apply_scene_ops(stage, live_scene, field_journal, undo_journal, keep_roots, resolve_live)
    _apply_assembly_hooks(stage, live_scene, source_map, field_journal, undo_journal, keep_roots, resolve_live)
