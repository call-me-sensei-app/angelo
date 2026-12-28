# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native VRM 1.0 Importer, Real-Time SpringBone Verlet Solver & VTuber Sandbox (v3.2.0)."""

import math
from pathlib import Path
import time

from . import face_audio_lipsync as lipsync, gltf_morph, grant_guard, vrm_glb
from .vrm_spring_solver import SpringBoneWorld, SpringCollider, SpringJoint, _quat_from_two_vecs, _v_norm  # noqa: F401

try:
    import bpy
    from bpy_extras.io_utils import ImportHelper
    from mathutils import Euler, Quaternion, Vector
except ImportError:
    bpy = None
    class ImportHelper:  # noqa: N801
        pass
    Euler = Quaternion = Vector = None


class _DummyOp:
    pass


class _DummyProps:
    def __getattr__(self, _name):
        return lambda *a, **k: None


_Operator = bpy.types.Operator if bpy is not None else _DummyOp
_Props = bpy.props if bpy is not None else _DummyProps()


def parse_vrm_metadata(glb_bytes):
    """Parse VRM 1.0 (``VRMC_vrm`` / ``VRMC_springBone`` / ``VRMC_materials_mtoon``) or VRM 0.x JSON."""
    doc, _bin_chunk = vrm_glb.parse_glb(glb_bytes)
    exts = doc.get("extensions") or {}
    nodes = doc.get("nodes") or []
    meshes = doc.get("meshes") or []
    materials = doc.get("materials") or []

    def _node_name(idx):
        if isinstance(idx, int) and 0 <= idx < len(nodes):
            return str(nodes[idx].get("name") or f"Node_{idx}")
        return ""

    if "VRMC_vrm" in exts:
        vrm1 = exts["VRMC_vrm"] or {}
        meta = dict(vrm1.get("meta") or {})
        hum_raw = (vrm1.get("humanoid") or {}).get("humanBones") or {}
        humanoid = {str(k): _node_name(v.get("node")) for k, v in hum_raw.items() if isinstance(v, dict)}
        exprs = {}
        preset_map = (vrm1.get("expressions") or {}).get("preset") or {}
        custom_map = (vrm1.get("expressions") or {}).get("custom") or {}
        for ename, edef in (*preset_map.items(), *custom_map.items()):
            binds = []
            for b in (edef or {}).get("morphTargetBinds") or ():
                ni = b.get("node")
                mi = nodes[ni].get("mesh") if isinstance(ni, int) and 0 <= ni < len(nodes) else None
                mname = _node_name(ni)
                t_names = ((meshes[mi].get("extras") or {}).get("targetNames") or []) if isinstance(mi, int) and 0 <= mi < len(meshes) else []
                bi = int(b.get("index", 0))
                sk = str(t_names[bi]) if 0 <= bi < len(t_names) else f"Key_{bi}"
                binds.append({"mesh": mname, "shape_key": sk, "weight": float(b.get("weight", 1.0))})
            exprs[str(ename)] = {"is_binary": bool((edef or {}).get("isBinary", False)), "binds": binds}
        sb_ext = exts.get("VRMC_springBone") or {}
        colliders = []
        for c in sb_ext.get("colliders") or ():
            sh = c.get("shape") or {}
            if "capsule" in sh:
                cap = sh["capsule"]
                colliders.append({"bone": _node_name(c.get("node")), "shape": "capsule",
                                  "offset": list(cap.get("offset") or [0.0, 0.0, 0.0]),
                                  "tail": list(cap.get("tail") or [0.0, 0.1, 0.0]),
                                  "radius": float(cap.get("radius", 0.05))})
            elif "sphere" in sh:
                sph = sh["sphere"]
                colliders.append({"bone": _node_name(c.get("node")), "shape": "sphere",
                                  "offset": list(sph.get("offset") or [0.0, 0.0, 0.0]),
                                  "tail": [0.0, 0.0, 0.0], "radius": float(sph.get("radius", 0.05))})
        col_groups = [{"name": str(g.get("name") or f"Group_{i}"), "colliders": list(g.get("colliders") or ())}
                      for i, g in enumerate(sb_ext.get("colliderGroups") or ())]
        springs = []
        for s in sb_ext.get("springs") or ():
            joints = [{
                "bone": _node_name(j.get("node")), "hit_radius": float(j.get("hitRadius", 0.02)),
                "stiffness": float(j.get("stiffness", 1.0)), "gravity_power": float(j.get("gravityPower", 0.0)),
                "gravity_dir": list(j.get("gravityDir") or [0.0, -1.0, 0.0]),
                "drag_force": float(j.get("dragForce", 0.4)),
            } for j in s.get("joints") or ()]
            springs.append({"name": str(s.get("name") or "Spring"), "center_bone": _node_name(s.get("center")),
                            "joints": joints, "collider_groups": list(s.get("colliderGroups") or ())})
        mtoons = {str(m.get("name") or ""): dict((m.get("extensions") or {})["VRMC_materials_mtoon"])
                  for m in materials if (m.get("extensions") or {}).get("VRMC_materials_mtoon")}
        look_at_raw = vrm1.get("lookAt") or {}
        look_at = {}
        for jkey, akey in (
            ("rangeMapHorizontalInner", "h_inner"),
            ("rangeMapHorizontalOuter", "h_outer"),
            ("rangeMapVerticalDown", "v_down"),
            ("rangeMapVerticalUp", "v_up"),
        ):
            rm = look_at_raw.get(jkey)
            if isinstance(rm, dict) and rm.get("outputScale") is not None:
                look_at[akey] = float(rm["outputScale"])
        return {"spec_version": "1.0", "meta": meta, "humanoid": humanoid, "expressions": exprs,
                "springs": springs, "colliders": colliders, "collider_groups": col_groups, "mtoon": mtoons,
                "look_at": look_at}

    vrm0 = exts.get("VRM") or {}
    hum_list = (vrm0.get("humanoid") or {}).get("humanBones") or []
    humanoid = {str(h.get("bone")): _node_name(h.get("node")) for h in hum_list if h.get("bone")}

    # Map mesh index -> first node name referencing that mesh (for VRM 0.x blendShapeMaster binds)
    mesh_to_node = {}
    for ni, nd in enumerate(nodes):
        mi = nd.get("mesh")
        if isinstance(mi, int) and mi not in mesh_to_node:
            mesh_to_node[mi] = _node_name(ni)

    _VRM0_PRESET_MAP = {
        "a": "aa", "i": "ih", "u": "ou", "e": "ee", "o": "oh",
        "blink": "blink", "blink_l": "blinkLeft", "blink_r": "blinkRight",
        "joy": "happy", "angry": "angry", "sorrow": "sad", "fun": "relaxed",
        "lookup": "lookUp", "lookdown": "lookDown", "lookleft": "lookLeft", "lookright": "lookRight",
        "neutral": "neutral",
    }
    exprs0 = {}
    for grp in (vrm0.get("blendShapeMaster") or {}).get("blendShapeGroups") or ():
        if not isinstance(grp, dict):
            continue
        p_raw = str(grp.get("presetName") or "").strip().lower()
        ename = _VRM0_PRESET_MAP.get(p_raw) or str(grp.get("name") or "").strip()
        if not ename:
            continue
        binds = []
        for b in grp.get("binds") or ():
            if not isinstance(b, dict):
                continue
            mi = b.get("mesh")
            if not isinstance(mi, int) or not (0 <= mi < len(meshes)):
                continue
            m_obj = meshes[mi]
            mname = mesh_to_node.get(mi) or str(m_obj.get("name") or f"Mesh_{mi}")
            t_names = (m_obj.get("extras") or {}).get("targetNames")
            if not t_names:
                prims = m_obj.get("primitives") or ()
                if prims and isinstance(prims[0], dict):
                    t_names = (prims[0].get("extras") or {}).get("targetNames")
            t_names = t_names or []
            bi = int(b.get("index", 0))
            sk = str(t_names[bi]) if 0 <= bi < len(t_names) else f"Key_{bi}"
            raw_w = float(b.get("weight", 100.0))
            wt = raw_w / 100.0 if raw_w > 1.0 else raw_w
            binds.append({"mesh": mname, "shape_key": sk, "weight": max(0.0, min(1.0, wt))})
        if binds:
            exprs0[ename] = {"is_binary": bool(grp.get("isBinary", False)), "binds": binds}

    def _vec3_vrm0(v, default):
        if isinstance(v, dict):
            return [float(v.get("x", default[0])), float(v.get("y", default[1])), float(v.get("z", default[2]))]
        if isinstance(v, (list, tuple)) and len(v) >= 3:
            return [float(v[0]), float(v[1]), float(v[2])]
        return list(default)

    sec = vrm0.get("secondaryAnimation") or {}
    colliders0 = []
    col_groups0 = []
    for gi, cg in enumerate(sec.get("colliderGroups") or ()):
        if not isinstance(cg, dict):
            continue
        bname = _node_name(cg.get("node"))
        c_idxs = []
        for col in cg.get("colliders") or ():
            if not isinstance(col, dict):
                continue
            c_idxs.append(len(colliders0))
            colliders0.append({
                "bone": bname,
                "group": f"Group_{gi}",
                "shape": "sphere",
                "offset": _vec3_vrm0(col.get("offset"), (0.0, 0.0, 0.0)),
                "tail": [0.0, 0.0, 0.0],
                "radius": float(col.get("radius", 0.05)),
            })
        col_groups0.append({"name": f"Group_{gi}", "colliders": c_idxs})

    springs0 = []
    for bi, bg in enumerate(sec.get("boneGroups") or ()):
        if not isinstance(bg, dict):
            continue
        stiff = float(bg.get("stiffiness", bg.get("stiffness", 1.0)))
        drag = float(bg.get("dragForce", 0.4))
        gpow = float(bg.get("gravityPower", 0.0))
        gdir = _vec3_vrm0(bg.get("gravityDir"), (0.0, -1.0, 0.0))
        hrad = float(bg.get("hitRadius", 0.02))
        c_idx = bg.get("center")
        c_bone = _node_name(c_idx) if isinstance(c_idx, int) and c_idx >= 0 else ""
        cgrps = [int(x) for x in (bg.get("colliderGroups") or ()) if isinstance(x, int)]
        bname_base = str(bg.get("comment") or f"Spring_{bi}")
        for r_idx in bg.get("bones") or ():
            rb = _node_name(r_idx)
            if not rb:
                continue
            springs0.append({
                "name": f"{bname_base}_{rb}",
                "center_bone": c_bone,
                "joints": [{
                    "bone": rb, "hit_radius": hrad, "stiffness": stiff,
                    "gravity_power": gpow, "gravity_dir": gdir, "drag_force": drag,
                }],
                "collider_groups": cgrps,
            })

    fp0 = vrm0.get("firstPerson") or {}
    look_at0 = {}
    for jkey, akey in (
        ("lookAtHorizontalInner", "h_inner"),
        ("lookAtHorizontalOuter", "h_outer"),
        ("lookAtVerticalDown", "v_down"),
        ("lookAtVerticalUp", "v_up"),
    ):
        rm = fp0.get(jkey)
        if isinstance(rm, dict) and rm.get("yRange") is not None:
            look_at0[akey] = float(rm["yRange"])

    return {
        "spec_version": "0.0", "meta": dict(vrm0.get("meta") or {}), "humanoid": humanoid,
        "expressions": exprs0, "springs": springs0, "colliders": colliders0,
        "collider_groups": col_groups0, "mtoon": {}, "look_at": look_at0,
    }


def import_vrm_file(filepath, context=None):
    """Import a ``.vrm`` avatar into Blender and hydrate ``Armature.angelo_vrm`` + MToon settings."""
    if bpy is None:
        raise RuntimeError("import_vrm_file requires Blender runtime.")
    p = Path(filepath)
    raw = p.read_bytes()
    meta = parse_vrm_metadata(raw)
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(p), **gltf_morph.import_options(p))
    created = [o for o in bpy.data.objects if o not in before]
    arm = next((o for o in created if o.type == "ARMATURE"), None)
    if arm is not None and hasattr(arm.data, "angelo_vrm"):
        cfg = arm.data.angelo_vrm
        cfg.spec_version = meta["spec_version"]
        cfg.model_name = str(meta["meta"].get("name") or meta["meta"].get("title") or p.stem)
        cfg.version = str(meta["meta"].get("version") or "1.0")
        arm.data["angelo_vrm_configured"] = True
        look_at_meta = meta.get("look_at") or {}
        if "h_inner" in look_at_meta:
            cfg.look_at_h_inner = float(look_at_meta["h_inner"])
        if "h_outer" in look_at_meta:
            cfg.look_at_h_outer = float(look_at_meta["h_outer"])
        if "v_down" in look_at_meta:
            cfg.look_at_v_down = float(look_at_meta["v_down"])
        if "v_up" in look_at_meta:
            cfg.look_at_v_up = float(look_at_meta["v_up"])
        for bkey, bname in meta["humanoid"].items():
            if hasattr(cfg.humanoid, bkey) and bname in arm.data.bones:
                setattr(cfg.humanoid, bkey, bname)
        cfg.expressions.clear()
        for ename, edef in meta["expressions"].items():
            item = cfg.expressions.add()
            item.name = ename
            item.is_binary = bool(edef.get("is_binary", False))
            for b in edef.get("binds") or ():
                bnd = item.binds.add()
                bnd.mesh_name = b["mesh"]
                bnd.shape_key = b["shape_key"]
                bnd.weight = float(b["weight"])
        col_group_names = [str(g.get("name") or f"Group_{i}") for i, g in enumerate(meta.get("collider_groups") or ())]
        col_idx_to_group = {}
        for gi, g in enumerate(meta.get("collider_groups") or ()):
            gname = col_group_names[gi]
            for ci in g.get("colliders") or ():
                if isinstance(ci, int):
                    col_idx_to_group[ci] = gname
        cfg.springs.clear()
        for sp in meta["springs"]:
            if not sp.get("joints"):
                continue
            s_item = cfg.springs.add()
            s_item.name = sp["name"]
            s_item.root_bone = sp["joints"][0]["bone"]
            s_item.center_bone = sp.get("center_bone") or ""
            s_item.stiffness = sp["joints"][0]["stiffness"]
            s_item.drag_force = sp["joints"][0]["drag_force"]
            s_item.gravity_power = sp["joints"][0]["gravity_power"]
            if sp["joints"][0].get("gravity_dir"):
                s_item.gravity_dir = tuple(sp["joints"][0]["gravity_dir"][:3])
            s_item.hit_radius = sp["joints"][0]["hit_radius"]
            c_names = [
                col_group_names[ci] if (isinstance(ci, int) and 0 <= ci < len(col_group_names)) else str(ci)
                for ci in (sp.get("collider_groups") or ())
            ]
            s_item.collider_groups = ",".join(c_names)
        cfg.colliders.clear()
        for idx, c in enumerate(meta["colliders"]):
            c_item = cfg.colliders.add()
            c_item.group = str(c.get("group") or col_idx_to_group.get(idx) or f"Group_{idx}")
            c_item.shape = c["shape"]
            c_item.bone = c["bone"]
            c_item.radius = c["radius"]
            c_item.offset = tuple(c["offset"][:3])
            c_item.tail = tuple(c["tail"][:3])
    return {"ok": True, "armature": arm.name if arm else "", "objects": [o.name for o in created], "vrm": meta}


def _armature_driven_meshes(arm):
    """Return ONLY meshes parented to or deformed by ``arm`` (never mutate unrelated scene meshes)."""
    if bpy is None or arm is None:
        return []
    out = []
    for obj in bpy.data.objects:
        if obj.type != "MESH" or obj.data is None or obj.data.shape_keys is None:
            continue
        if obj.parent == arm or any(m.type == "ARMATURE" and getattr(m, "object", None) == arm for m in obj.modifiers):
            out.append(obj)
    return out


class VTuberSandbox:
    """Real-time Blender 3D Viewport VTuber preview (ARKit -> VRM expressions + Head/VMC + SpringBones)."""

    def __init__(self, armature_name, *, receiver=None, webcam=None, fps=60.0):
        self.armature_name = str(armature_name)
        self.receiver = receiver
        self.webcam = webcam
        self.dt = 1.0 / float(max(15.0, min(120.0, fps)))
        self.running = False
        self.world = SpringBoneWorld()
        self._last_t = time.monotonic()
        self._saved_shapes = {}  # (obj_name, key_name) -> original float value
        self._saved_poses = {}   # bone_name -> (rotation_mode, quat_tuple, euler_tuple)
        self._init_world()

    def _init_world(self):
        if bpy is None:
            return
        arm = bpy.data.objects.get(self.armature_name)
        if arm is None or arm.type != "ARMATURE":
            return
        # Always snapshot initial shape-key values & pose rotations so stop() restores the scene cleanly.
        for obj in _armature_driven_meshes(arm):
            for kb in obj.data.shape_keys.key_blocks:
                self._saved_shapes[(obj.name, kb.name)] = float(kb.value)
        if arm.pose is not None:
            for pb in arm.pose.bones:
                self._saved_poses[pb.name] = (
                    pb.rotation_mode, tuple(pb.rotation_quaternion), tuple(pb.rotation_euler),
                )
        if not hasattr(arm.data, "angelo_vrm"):
            return
        cfg, mw = arm.data.angelo_vrm, arm.matrix_world
        # Attach all VRM SpringBone colliders to the world.
        for c_item in getattr(cfg, "colliders", ()):
            bone = arm.data.bones.get(c_item.bone) if c_item.bone else None
            b_mat = (mw @ bone.matrix_local) if bone is not None else mw
            off = Vector(tuple(c_item.offset))
            tl = Vector(tuple(c_item.tail))
            self.world.add_collider(SpringCollider(
                shape=c_item.shape, head=tuple(b_mat @ off), tail=tuple(b_mat @ tl),
                radius=c_item.radius, group=c_item.group or "default",
                bone=c_item.bone or "", local_offset=tuple(c_item.offset), local_tail=tuple(c_item.tail),
            ))
        # Traverse full branching bone subtrees under each spring root (BFS).
        seen_bones = set()
        for sp in cfg.springs:
            root = arm.data.bones.get(sp.root_bone)
            if root is None:
                continue
            groups = tuple(g.strip() for g in str(getattr(sp, "collider_groups", "") or "").split(",") if g.strip())
            queue = [root]
            while queue:
                bone = queue.pop(0)
                if bone.name in seen_bones:
                    continue
                seen_bones.add(bone.name)
                self.world.add_joint(SpringJoint(
                    bone.name, mw @ bone.head_local, mw @ bone.tail_local,
                    stiffness=sp.stiffness, drag_force=sp.drag_force,
                    gravity_power=sp.gravity_power, gravity_dir=tuple(sp.gravity_dir),
                    hit_radius=sp.hit_radius, collider_groups=groups,
                ))
                queue.extend(list(bone.children))

    def restore(self):
        """Restore initial shape-key values and pose-bone transforms captured before preview started."""
        if bpy is None:
            return
        for (obj_name, kb_name), val in self._saved_shapes.items():
            obj = bpy.data.objects.get(obj_name)
            if obj is not None and obj.type == "MESH" and obj.data and obj.data.shape_keys:
                kb = obj.data.shape_keys.key_blocks.get(kb_name)
                if kb is not None:
                    kb.value = val
        arm = bpy.data.objects.get(self.armature_name)
        if arm is not None and arm.type == "ARMATURE" and arm.pose is not None:
            for bname, (rmode, rq, re) in self._saved_poses.items():
                pb = arm.pose.bones.get(bname)
                if pb is not None:
                    pb.rotation_mode = rmode
                    pb.rotation_quaternion = Quaternion(rq)
                    pb.rotation_euler = Euler(re)

    def _update_colliders(self, arm):
        if not self.world.colliders or arm.pose is None:
            return
        mw = arm.matrix_world
        for col in self.world.colliders:
            pb = arm.pose.bones.get(col.bone) if col.bone else None
            b_mat = (mw @ pb.matrix) if pb is not None else mw
            h = b_mat @ Vector(col.local_offset)
            col.head[:] = (h.x, h.y, h.z)
            if col.shape == "capsule":
                t = b_mat @ Vector(col.local_tail)
                col.tail[:] = (t.x, t.y, t.z)

    def step(self):
        if bpy is None or not self.running:
            return None
        arm = bpy.data.objects.get(self.armature_name)
        if arm is None or arm.type != "ARMATURE":
            stop_vtuber_sandbox()
            return None
        now = time.monotonic()
        dt = max(1e-3, min(0.05, now - self._last_t))
        self._last_t = now

        shapes, pose = {}, {}
        if self.receiver is not None:
            _, shapes = self.receiver.latest()
            _, pose = self.receiver.latest_pose()
        elif self.webcam is not None:
            _, shapes, pose = self.webcam.latest()

        # Apply expressions ONLY to meshes driven by this armature, skipping unchanged values.
        if shapes:
            vrm_exprs = lipsync.arkit_to_vrm_visemes(shapes)
            for obj in _armature_driven_meshes(arm):
                kbs = obj.data.shape_keys.key_blocks
                for mapping in (shapes, vrm_exprs):
                    for k, v in mapping.items():
                        kb = kbs.get(k)
                        if kb is not None and math.isfinite(v) and abs(kb.value - v) > 1e-4:
                            kb.value = float(v)

        cfg = getattr(arm.data, "angelo_vrm", None)
        if pose and cfg is not None and arm.pose is not None:
            from . import mocap_retarget
            head_bn = getattr(cfg.humanoid, "head", "")
            pb = arm.pose.bones.get(head_bn) if head_bn else None
            if pb is not None and any(k in pose for k in ("headPitch", "headRoll", "headYaw")):
                hp, hr, hy = float(pose.get("headPitch", 0.0)), float(pose.get("headRoll", 0.0)), float(pose.get("headYaw", 0.0))
                if math.isfinite(hp) and math.isfinite(hr) and math.isfinite(hy):
                    pb.rotation_mode = "QUATERNION"
                    q = Quaternion(mocap_retarget.head_pose_to_bone_quat_wxyz(hp, hy, hr))
                    pb.rotation_quaternion = pb.rotation_quaternion.slerp(q, 0.35)
            if pose.get("vmc_bones"):
                self._neutral_hips = mocap_retarget.apply_humanoid_bones(
                    arm, cfg, pose, neutral_hips=getattr(self, "_neutral_hips", None),
                )

        if self.world.joints and arm.pose is not None:
            self._update_colliders(arm)
            mw = arm.matrix_world
            heads = {j.bone_name: tuple(mw @ pb.head) for j in self.world.joints if (pb := arm.pose.bones.get(j.bone_name)) is not None}
            res = self.world.step(dt, heads)
            for bn, state in res.items():
                pb = arm.pose.bones.get(bn)
                if pb is not None:
                    pb.rotation_mode = "QUATERNION"
                    w, x, y, z = state["quat_wxyz"]
                    pb.rotation_quaternion = Quaternion((w, x, y, z))
        return self.dt if self.running else None


_ACTIVE_SANDBOX = None
_ACTIVE_SOURCE = "none"
_LOAD_HANDLER_REGISTERED = False


def _on_load_pre(_dummy=None):
    """Stop active webcam/UDP sandbox cleanly before a new .blend loads (prevents camera leaks)."""
    stop_vtuber_sandbox()


def _ensure_load_handler():
    global _LOAD_HANDLER_REGISTERED
    if _LOAD_HANDLER_REGISTERED or bpy is None:
        return
    handlers = getattr(getattr(bpy, "app", None), "handlers", None)
    load_pre = getattr(handlers, "load_pre", None)
    if load_pre is not None and _on_load_pre not in load_pre:
        load_pre.append(_on_load_pre)
        _LOAD_HANDLER_REGISTERED = True


@grant_guard.entry
def start_vtuber_sandbox(armature_name, receiver=None, webcam=None, fps=60.0, source="none"):
    global _ACTIVE_SANDBOX, _ACTIVE_SOURCE
    stop_vtuber_sandbox()
    _ensure_load_handler()
    sb = VTuberSandbox(armature_name, receiver=receiver, webcam=webcam, fps=fps)
    sb.running = True
    _ACTIVE_SANDBOX = sb
    _ACTIVE_SOURCE = str(source or "none")
    if bpy is not None:
        bpy.app.timers.register(sb.step, first_interval=sb.dt)
    return sb


def stop_vtuber_sandbox():
    global _ACTIVE_SANDBOX, _ACTIVE_SOURCE
    sb, _ACTIVE_SANDBOX, _ACTIVE_SOURCE = _ACTIVE_SANDBOX, None, "none"
    if sb is not None:
        sb.running = False
        if sb.webcam is not None:
            try:
                sb.webcam.stop()
            except Exception:
                pass
        if sb.receiver is not None:
            try:
                sb.receiver.stop()
            except Exception:
                pass
        try:
            sb.restore()
        except Exception:
            pass


def sandbox_active():
    return _ACTIVE_SANDBOX is not None and _ACTIVE_SANDBOX.running


def sandbox_status():
    """Return read-only live status dict for VRM panel & coding-agent readiness inspection."""
    sb = _ACTIVE_SANDBOX
    if sb is None or not sb.running:
        return {"active": False, "source": "none", "armature": "", "endpoint": "", "packets": 0, "last_error": ""}
    endpoint, packets, last_error = "", 0, ""
    if sb.receiver is not None:
        st = sb.receiver.status()
        endpoint = f"{st.get('host', '127.0.0.1')}:{st.get('port', 0)}"
        packets = int(st.get("packets", 0))
        last_error = str(st.get("last_error") or "")
    elif sb.webcam is not None:
        fr, _, _ = sb.webcam.latest()
        endpoint = str(getattr(sb.webcam, "active_backend", "") or "webcam")
        packets = int(fr)
        last_error = str(getattr(sb.webcam, "last_error", "") or "")
    return {
        "active": True,
        "source": _ACTIVE_SOURCE,
        "armature": sb.armature_name,
        "endpoint": endpoint,
        "packets": packets,
        "last_error": last_error,
    }


from .vrm_sandbox_ops import (  # noqa: E402, F401
    ANGELO_OT_face_audio_lipsync,
    ANGELO_OT_import_vrm,
    ANGELO_OT_vrm_sandbox_toggle,
    LAN_STREAM_SOURCES as _LAN_STREAM_SOURCES,
    MOCAP_SOURCE_ITEMS as _MOCAP_SOURCE_ITEMS,
    SANDBOX_CLASSES,
    STREAM_PORTS as _STREAM_PORTS,
    WEBCAM_SOURCES as _WEBCAM_SOURCES,
)
