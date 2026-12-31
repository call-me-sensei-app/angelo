# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""VRMA (VRMC_vrm_animation 1.0) glTF channel sanitizer, yaw orienter, and strict verifier (NO_NUMPY_OK)."""

import math
import struct

from .vrm_glb import append_buffer_view, compact_glb_buffers, read_accessor_floats
from .vrm_math import decompose_mat4, mat4_mul, mat4_rot_y, node_local_mat4, quat_mul
from .vrm_spec import HUMANOID_BONE_NAMES, HUMANOID_PARENT, required_ancestors

VRMA_EXCLUDED_BONES = frozenset({"leftEye", "rightEye"})


def _write_float_accessor(doc, bin_data, acc_type, tuples_out, include_minmax=False):
    width = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}[acc_type]
    buf = bytearray(len(tuples_out) * width * 4)
    fmt = "<" + ("f" * width)
    mins, maxs = [float("inf")] * width, [float("-inf")] * width
    for i, vals in enumerate(tuples_out):
        struct.pack_into(fmt, buf, i * width * 4, *vals)
        if include_minmax:
            for c in range(width):
                v = vals[c]
                if v < mins[c]:
                    mins[c] = v
                if v > maxs[c]:
                    maxs[c] = v
    bv_idx = append_buffer_view(doc, bin_data, buf)
    acc = {"bufferView": bv_idx, "byteOffset": 0, "componentType": 5126, "count": len(tuples_out), "type": acc_type}
    if include_minmax and tuples_out:
        acc["min"], acc["max"] = mins, maxs
    accessors = doc.setdefault("accessors", [])
    idx = len(accessors)
    accessors.append(acc)
    return idx


def _rotate_root_keyframes(doc, bin_data, root_nodes, yaw_radians):
    """Left-multiply rest transforms and translation/rotation keyframes on ``root_nodes`` by ``R_y(yaw_radians)``."""
    r_mat = mat4_rot_y(yaw_radians)
    q_yaw = [0.0, math.sin(yaw_radians * 0.5), 0.0, math.cos(yaw_radians * 0.5)]
    nodes = doc.get("nodes") or []

    for ri in root_nodes:
        t, q, s = decompose_mat4(mat4_mul(r_mat, node_local_mat4(nodes[ri])))
        nodes[ri].pop("matrix", None)
        nodes[ri]["translation"], nodes[ri]["rotation"], nodes[ri]["scale"] = t, q, s

    def rot_v3(v):
        return (
            r_mat[0][0] * v[0] + r_mat[0][1] * v[1] + r_mat[0][2] * v[2],
            r_mat[1][0] * v[0] + r_mat[1][1] * v[1] + r_mat[1][2] * v[2],
            r_mat[2][0] * v[0] + r_mat[2][1] * v[1] + r_mat[2][2] * v[2],
        )

    cache = {}
    for anim in doc.get("animations") or ():
        samplers = anim.get("samplers") or []
        for ch in anim.get("channels") or ():
            tgt = ch.get("target") or {}
            ni, path = tgt.get("node"), tgt.get("path")
            if ni not in root_nodes or path not in ("translation", "rotation"):
                continue
            si = ch.get("sampler")
            if not (isinstance(si, int) and 0 <= si < len(samplers)):
                continue
            samp = samplers[si]
            out_acc = samp.get("output")
            if not isinstance(out_acc, int):
                continue
            ckey = (path, out_acc)
            if ckey not in cache:
                rows = read_accessor_floats(doc, bin_data, out_acc)
                if path == "translation":
                    new_rows = [rot_v3(v) for v in rows]
                    cache[ckey] = _write_float_accessor(doc, bin_data, "VEC3", new_rows, include_minmax=False)
                else:
                    new_rows = [tuple(quat_mul(q_yaw, q)) for q in rows]
                    cache[ckey] = _write_float_accessor(doc, bin_data, "VEC4", new_rows, include_minmax=False)
            samp["output"] = cache[ckey]


def sanitize_vrma_glb(doc, bin_data, humanoid_map, *, yaw_radians=0.0):
    """Enforce ``VRMC_vrm_animation`` 1.0 channel rules, align +Z facing if needed, and compact buffers.

    * Drops forbidden ``scale`` tracks on all humanoid bones.
    * Drops forbidden ``translation`` tracks on all humanoid bones except ``hips``.
    * Prunes unused animation samplers and empty animations, then compacts accessors & bufferViews.
    """
    nodes = doc.get("nodes") or []
    scenes = doc.get("scenes") or []
    # Prefer non-mesh/joint nodes when resolving humanoid bone names.
    joint_set = {j for skin in (doc.get("skins") or ()) for j in (skin.get("joints") or ())}
    node_by_name = {}
    for idx, nd in enumerate(nodes):
        name = nd.get("name")
        if not name:
            continue
        if name not in node_by_name or (idx in joint_set and node_by_name[name] not in joint_set):
            node_by_name[name] = idx

    humanoid_nodes = set()
    hips_node = None
    for vb in HUMANOID_BONE_NAMES:
        if vb in VRMA_EXCLUDED_BONES:
            continue
        bname = (humanoid_map or {}).get(vb)
        if bname and bname in node_by_name:
            ni = node_by_name[bname]
            humanoid_nodes.add(ni)
            if vb == "hips":
                hips_node = ni

    # Strip illegal channels per VRMC_vrm_animation 1.0 spec.
    cleaned_anims = []
    for anim in doc.get("animations") or ():
        samplers = anim.get("samplers") or []
        kept_channels = []
        used_samplers = {}
        new_samplers = []
        for ch in anim.get("channels") or ():
            tgt = ch.get("target") or {}
            ni, path = tgt.get("node"), tgt.get("path")
            if ni in humanoid_nodes:
                if path == "scale":
                    continue
                if path == "translation" and ni != hips_node:
                    continue
            si = ch.get("sampler")
            if not (isinstance(si, int) and 0 <= si < len(samplers)):
                continue
            if si not in used_samplers:
                used_samplers[si] = len(new_samplers)
                new_samplers.append(dict(samplers[si]))
            new_ch = dict(ch)
            new_ch["sampler"] = used_samplers[si]
            kept_channels.append(new_ch)
        if kept_channels:
            new_anim = dict(anim)
            new_anim["channels"] = kept_channels
            new_anim["samplers"] = new_samplers
            cleaned_anims.append(new_anim)
    if cleaned_anims:
        doc["animations"] = cleaned_anims
    else:
        doc.pop("animations", None)

    if abs(yaw_radians) > 1e-7 and scenes:
        root_nodes = set(scenes[0].get("nodes") or ())
        if root_nodes:
            _rotate_root_keyframes(doc, bin_data, root_nodes, yaw_radians)

    doc, bin_data = compact_glb_buffers(doc, bin_data)
    return doc, bin_data


def verify_vrma_doc(doc, issues, bin_data=None):
    """Strict schema, sampler cardinality, and channel validation for ``VRMC_vrm_animation`` 1.0 documents."""
    def issue(code, severity, message):
        issues.append({"code": code, "severity": severity, "subject": "", "message": message})

    nodes = doc.get("nodes") or []
    accessors = doc.get("accessors") or []
    exts = doc.get("extensions") or {}
    used = set(doc.get("extensionsUsed") or ())
    parent_map = {}
    for idx, nd in enumerate(nodes):
        for child in nd.get("children") or ():
            parent_map[child] = idx

    def is_anc(anc, desc):
        cur, seen = parent_map.get(desc), set()
        while cur is not None and cur not in seen:
            if cur == anc:
                return True
            seen.add(cur)
            cur = parent_map.get(cur)
        return False

    bone_nodes = {}
    expr_nodes = set()
    look_at_node = None
    if "VRMC_vrm_animation" not in exts or "VRMC_vrm_animation" not in used:
        issue("vrma_missing_ext", "error", "VRMC_vrm_animation extension missing or undeclared.")
    else:
        vrma = exts["VRMC_vrm_animation"]
        if vrma.get("specVersion") != "1.0":
            issue("vrma_version", "error", f"Invalid VRMC_vrm_animation.specVersion: {vrma.get('specVersion')!r}.")
        hb = (vrma.get("humanoid") or {}).get("humanBones") or {}
        expr_raw = vrma.get("expressions") or {}
        for gk in ("preset", "custom"):
            for _ename, rec in (expr_raw.get(gk) or {}).items():
                ni = (rec or {}).get("node")
                if isinstance(ni, int) and 0 <= ni < len(nodes):
                    expr_nodes.add(ni)
                else:
                    issue("vrma_expr_oob", "error", f"VRMA expression '{_ename}' node {ni} out of range.")
        la_raw = vrma.get("lookAt")
        if isinstance(la_raw, dict):
            la_ni = la_raw.get("node")
            if isinstance(la_ni, int) and 0 <= la_ni < len(nodes):
                look_at_node = la_ni
            else:
                issue("vrma_lookat_oob", "error", f"VRMA lookAt node {la_ni} out of range.")

        # Per VRMC_vrm_animation 1.0, a clip may animate humanoid, expressions, and/or lookAt.
        # Hips is mandatory whenever humanoid.humanBones is present.
        if not hb and not expr_nodes and look_at_node is None:
            issue("vrma_no_bones", "error", "VRMC_vrm_animation defines no humanoid bones, expressions, or lookAt.")
        if hb and "hips" not in hb:
            issue("vrma_missing_hips", "error", "VRMC_vrm_animation humanoid.humanBones requires 'hips'.")
        seen_nodes = {}
        for bname, rec in hb.items():
            if bname in VRMA_EXCLUDED_BONES:
                issue("vrma_forbidden_eye_bone", "error", f"VRMA forbids eye bone '{bname}' in humanBones.")
            elif bname not in HUMANOID_PARENT:
                issue("vrma_unknown_bone", "error", f"Unknown VRMA humanoid bone '{bname}'.")
            ni = (rec or {}).get("node")
            if not (isinstance(ni, int) and 0 <= ni < len(nodes)):
                issue("vrma_bone_oob", "error", f"VRMA bone '{bname}' node {ni} out of range.")
                continue
            if ni in seen_nodes:
                issue("vrma_duplicate_bone_node", "error", f"VRMA node {ni} assigned to both '{seen_nodes[ni]}' and '{bname}'.")
            else:
                seen_nodes[ni] = bname
                bone_nodes[bname] = ni
        for bname, ni in bone_nodes.items():
            for anc in required_ancestors(bname):
                if anc in bone_nodes:
                    if not is_anc(bone_nodes[anc], ni):
                        issue("vrma_bone_hierarchy", "error", f"VRMA bone '{bname}' is not under '{anc}'.")
                    break

    anims = doc.get("animations") or []
    if not anims:
        issue("vrma_no_animations", "error", "VRMA file contains no glTF animations.")
    humanoid_node_set = set(bone_nodes.values())
    hips_ni = bone_nodes.get("hips")
    for ai, anim in enumerate(anims):
        channels = anim.get("channels") or []
        samplers = anim.get("samplers") or []
        if not channels or not samplers:
            issue("vrma_empty_animation", "error", f"animations[{ai}] has no channels or samplers.")
        for si, samp in enumerate(samplers):
            in_i, out_i = samp.get("input"), samp.get("output")
            bad_ref = False
            for field, acc_i in (("input", in_i), ("output", out_i)):
                if not (isinstance(acc_i, int) and not isinstance(acc_i, bool) and 0 <= acc_i < len(accessors)):
                    issue("vrma_sampler_accessor_oob", "error", f"animations[{ai}].samplers[{si}].{field} out of range.")
                    bad_ref = True
            if bad_ref:
                continue
            interp = str(samp.get("interpolation") or "LINEAR").upper()
            if interp not in ("LINEAR", "STEP", "CUBICSPLINE"):
                issue("vrma_sampler_interp", "error", f"animations[{ai}].samplers[{si}] invalid interpolation {interp!r}.")
                continue
            in_acc, out_acc = accessors[in_i], accessors[out_i]
            if in_acc.get("type") != "SCALAR" or in_acc.get("componentType") != 5126:
                issue("vrma_sampler_input_type", "error", f"animations[{ai}].samplers[{si}].input must be FLOAT SCALAR.")
            in_count = int(in_acc.get("count", 0))
            out_count = int(out_acc.get("count", 0))
            expected_out = (3 * in_count) if interp == "CUBICSPLINE" else in_count
            if in_count <= 0 or out_count != expected_out:
                issue(
                    "vrma_sampler_cardinality", "error",
                    f"animations[{ai}].samplers[{si}] ({interp}) expects {expected_out} outputs for {in_count} inputs, got {out_count}.",
                )
            if bin_data is not None:
                try:
                    t_rows = read_accessor_floats(doc, bin_data, in_i)
                    times = [float(r[0]) for r in t_rows]
                    if any(not math.isfinite(t) for t in times):
                        issue("vrma_sampler_nonfinite", "error", f"animations[{ai}].samplers[{si}].input has non-finite timestamps.")
                    elif any(times[k + 1] < times[k] - 1e-7 for k in range(len(times) - 1)):
                        issue("vrma_sampler_monotonic", "error", f"animations[{ai}].samplers[{si}].input timestamps are not monotonic.")
                    o_rows = read_accessor_floats(doc, bin_data, out_i)
                    if any(any(not math.isfinite(c) for c in row) for row in o_rows):
                        issue("vrma_sampler_nonfinite", "error", f"animations[{ai}].samplers[{si}].output has non-finite values.")
                except Exception as exc:
                    issue("vrma_sampler_read", "error", f"animations[{ai}].samplers[{si}] unreadable: {exc}")
        for ci, ch in enumerate(channels):
            si = ch.get("sampler")
            if not (isinstance(si, int) and 0 <= si < len(samplers)):
                issue("vrma_channel_sampler_oob", "error", f"animations[{ai}].channels[{ci}].sampler out of range.")
                continue
            tgt = ch.get("target") or {}
            ni, path = tgt.get("node"), tgt.get("path")
            if ni is not None and not (isinstance(ni, int) and 0 <= ni < len(nodes)):
                issue("vrma_channel_node_oob", "error", f"animations[{ai}].channels[{ci}].target.node out of range.")
            out_i = samplers[si].get("output")
            if isinstance(out_i, int) and 0 <= out_i < len(accessors):
                out_type = accessors[out_i].get("type")
                if path == "rotation" and out_type != "VEC4":
                    issue("vrma_channel_output_type", "error", f"Rotation channel[{ci}] expects VEC4, got {out_type!r}.")
                elif path in ("translation", "scale") and out_type != "VEC3":
                    issue("vrma_channel_output_type", "error", f"{path} channel[{ci}] expects VEC3, got {out_type!r}.")
            if ni in humanoid_node_set:
                if path == "scale":
                    issue("vrma_illegal_scale_channel", "error", f"VRMA forbids scale animation on humanoid node {ni}.")
                elif path == "translation" and ni != hips_ni:
                    issue("vrma_illegal_translation_channel", "error", f"VRMA allows translation only on hips, not node {ni}.")
            if ni in expr_nodes and ni not in humanoid_node_set and path != "translation":
                issue("vrma_illegal_expr_channel", "error", f"VRMA expression node {ni} must animate translation, not {path!r}.")
            if look_at_node is not None and ni == look_at_node and ni not in humanoid_node_set and path != "rotation":
                issue("vrma_illegal_lookat_channel", "error", f"VRMA lookAt node {ni} must animate rotation, not {path!r}.")
    return {
        "nodes": len(nodes),
        "animations": len(anims),
        "humanoid_bones": len(bone_nodes),
        "expressions": len(expr_nodes),
        "has_look_at": look_at_node is not None,
    }
