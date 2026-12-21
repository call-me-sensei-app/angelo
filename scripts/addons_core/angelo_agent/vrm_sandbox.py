# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native VRM 1.0 Importer, Real-Time SpringBone Verlet Solver & VTuber Sandbox (v3.2.0)."""

import math
from pathlib import Path
import time

from . import face_audio_lipsync as lipsync, grant_guard, vrm_glb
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
        return {"spec_version": "1.0", "meta": meta, "humanoid": humanoid, "expressions": exprs,
                "springs": springs, "colliders": colliders, "collider_groups": col_groups, "mtoon": mtoons}

    vrm0 = exts.get("VRM") or {}
    hum_list = (vrm0.get("humanoid") or {}).get("humanBones") or []
    humanoid = {str(h.get("bone")): _node_name(h.get("node")) for h in hum_list if h.get("bone")}
    return {
        "spec_version": "0.0", "meta": dict(vrm0.get("meta") or {}), "humanoid": humanoid,
        "expressions": {}, "springs": [], "colliders": [], "collider_groups": [], "mtoon": {},
    }


def import_vrm_file(filepath, context=None):
    """Import a ``.vrm`` avatar into Blender and hydrate ``Armature.angelo_vrm`` + MToon settings."""
    if bpy is None:
        raise RuntimeError("import_vrm_file requires Blender runtime.")
    p = Path(filepath)
    raw = p.read_bytes()
    meta = parse_vrm_metadata(raw)
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(p))
    created = [o for o in bpy.data.objects if o not in before]
    arm = next((o for o in created if o.type == "ARMATURE"), None)
    if arm is not None and hasattr(arm.data, "angelo_vrm"):
        cfg = arm.data.angelo_vrm
        cfg.spec_version = meta["spec_version"]
        cfg.model_name = str(meta["meta"].get("name") or meta["meta"].get("title") or p.stem)
        cfg.version = str(meta["meta"].get("version") or "1.0")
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
            s_item.hit_radius = sp["joints"][0]["hit_radius"]
        cfg.colliders.clear()
        for idx, c in enumerate(meta["colliders"]):
            c_item = cfg.colliders.add()
            c_item.group = f"Group_{idx}"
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
            head_bn = getattr(cfg.humanoid, "head", "")
            pb = arm.pose.bones.get(head_bn) if head_bn else None
            if pb is not None and any(k in pose for k in ("headPitch", "headRoll", "headYaw")):
                hp, hr, hy = float(pose.get("headPitch", 0.0)), float(pose.get("headRoll", 0.0)), float(pose.get("headYaw", 0.0))
                if math.isfinite(hp) and math.isfinite(hr) and math.isfinite(hy):
                    pb.rotation_mode = "QUATERNION"
                    q = Euler((hp, hr, hy), "XYZ").to_quaternion()
                    pb.rotation_quaternion = pb.rotation_quaternion.slerp(q, 0.35)
            # Apply VMC humanoid bone poses with finite-quaternion validation.
            vmc_bones = pose.get("vmc_bones") or {}
            if isinstance(vmc_bones, dict) and vmc_bones:
                for vmc_name, bdata in vmc_bones.items():
                    qxyzw = (bdata or {}).get("quat_xyzw")
                    if not isinstance(qxyzw, (list, tuple)) or len(qxyzw) != 4:
                        continue
                    qx, qy, qz, qw = [float(c) for c in qxyzw]
                    if not (math.isfinite(qx) and math.isfinite(qy) and math.isfinite(qz) and math.isfinite(qw)):
                        continue
                    norm = math.sqrt(qx * qx + qy * qy + qz * qz + qw * qw)
                    if norm < 1e-6:
                        continue
                    h_attr = vmc_name[0].lower() + vmc_name[1:] if vmc_name else ""
                    mapped = getattr(cfg.humanoid, h_attr, "") or vmc_name
                    bpose = arm.pose.bones.get(mapped)
                    if bpose is not None:
                        bpose.rotation_mode = "QUATERNION"
                        bpose.rotation_quaternion = Quaternion((qw / norm, qx / norm, qy / norm, qz / norm))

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


def start_vtuber_sandbox(armature_name, receiver=None, webcam=None, fps=60.0):
    global _ACTIVE_SANDBOX
    stop_vtuber_sandbox()
    sb = VTuberSandbox(armature_name, receiver=receiver, webcam=webcam, fps=fps)
    sb.running = True
    _ACTIVE_SANDBOX = sb
    if bpy is not None:
        bpy.app.timers.register(sb.step, first_interval=sb.dt)
    return sb


def stop_vtuber_sandbox():
    global _ACTIVE_SANDBOX
    sb, _ACTIVE_SANDBOX = _ACTIVE_SANDBOX, None
    if sb is not None:
        sb.running = False
        if sb.webcam is not None:
            try:
                sb.webcam.stop()
            except Exception:
                pass
        try:
            sb.restore()
        except Exception:
            pass


def sandbox_active():
    return _ACTIVE_SANDBOX is not None and _ACTIVE_SANDBOX.running


class ANGELO_OT_import_vrm(_Operator, ImportHelper):
    bl_idname = "angelo.import_vrm"
    bl_label = "Import VRM (.vrm)"
    bl_description = "Import a VRM 1.0 or 0.x avatar with humanoid bones, expressions, MToon and SpringBones"
    bl_options = {"REGISTER", "UNDO"}
    filename_ext = ".vrm"
    filter_glob: _Props.StringProperty(default="*.vrm", options={"HIDDEN"})

    def execute(self, context):
        from .ui_text import rpt_
        try:
            res = import_vrm_file(self.filepath, context=context)
            self.report({"INFO"}, rpt_("Imported VRM {version} ({target})", version=res["vrm"]["spec_version"], target=res["armature"] or "mesh"))
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, rpt_("VRM import failed: {error}", error=exc))
            return {"CANCELLED"}


class ANGELO_OT_vrm_sandbox_toggle(_Operator):
    bl_idname = "angelo.vrm_sandbox_toggle"
    bl_label = "Toggle VTuber Sandbox Preview"
    bl_description = "Start or stop live VRM 1.0 expressions and SpringBone physics preview in the viewport"
    bl_options = {"REGISTER"}
    use_webcam: _Props.BoolProperty(name="Enable Webcam MoCap", default=False)

    def execute(self, context):
        if sandbox_active():
            stop_vtuber_sandbox()
            self.report({"INFO"}, "Stopped VTuber Sandbox preview.")
            return {"FINISHED"}
        from . import face_webcam_mocap, vrm_export
        arm = vrm_export.find_target_armature(context)
        if arm is None:
            self.report({"ERROR"}, "Select a VRM humanoid armature first.")
            return {"CANCELLED"}
        cam = None
        if self.use_webcam:
            cam = face_webcam_mocap.start_webcam_capture()
            if cam is None:
                self.report({"WARNING"}, "Webcam MoCap unavailable; running SpringBone preview.")
        from .ui_text import rpt_
        start_vtuber_sandbox(arm.name, webcam=cam)
        if cam:
            self.report({"INFO"}, rpt_("Started VTuber Sandbox preview on '{name}' (Webcam ON).", name=arm.name))
        else:
            self.report({"INFO"}, rpt_("Started VTuber Sandbox preview on '{name}'.", name=arm.name))
        return {"FINISHED"}


class ANGELO_OT_face_audio_lipsync(_Operator, ImportHelper):
    bl_idname = "angelo.face_audio_lipsync"
    bl_label = "Audio to Lip-Sync (ARKit-52)"
    bl_description = "Generate multilingual ARKit-52 lip-sync keyframes from a WAV file or VSE audio strip"
    bl_options = {"REGISTER", "UNDO"}
    filename_ext = ".wav"
    filter_glob: _Props.StringProperty(default="*.wav", options={"HIDDEN"})
    language: _Props.StringProperty(name="Language", default="auto")
    strength: _Props.FloatProperty(name="Strength", default=1.0, min=0.1, max=2.5)
    start_frame: _Props.IntProperty(name="Start Frame", default=1)

    def execute(self, context):
        obj = context.active_object
        if obj is None or obj.type != "MESH" or obj.data.shape_keys is None:
            self.report({"ERROR"}, "Select a face mesh with ARKit shape keys first.")
            return {"CANCELLED"}
        from .ui_text import rpt_
        try:
            res = lipsync.apply_audio_lipsync(
                context.scene, obj, self.filepath or None,
                start_frame=self.start_frame, language=self.language, strength=self.strength,
            )
            self.report({"INFO"}, rpt_("Keyed {count} lip-sync curves ({duration}s).", count=res["shapes_keyed"], duration=res["duration_s"]))
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, rpt_("Audio lip-sync failed: {error}", error=exc))
            return {"CANCELLED"}


grant_guard.guard(ANGELO_OT_vrm_sandbox_toggle)
SANDBOX_CLASSES = (ANGELO_OT_import_vrm, ANGELO_OT_vrm_sandbox_toggle, ANGELO_OT_face_audio_lipsync) if bpy is not None else ()
