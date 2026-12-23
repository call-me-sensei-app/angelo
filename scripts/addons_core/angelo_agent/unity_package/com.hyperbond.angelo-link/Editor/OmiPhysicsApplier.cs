// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: MIT
//
// Parses standard glTF OMI_physics_body and OMI_physics_shape extensions directly from a .glb binary's JSON chunk
// (via MiniJson) and creates matching Unity BoxCollider, SphereCollider, CapsuleCollider, MeshCollider and Rigidbody
// components on live preview roots (so widening a doorway or editing colliders in Angelo updates Unity Play Mode
// immediately without manual collider adjustments).

using System;
using System.Collections.Generic;
using System.Text;
using UnityEngine;

namespace Hyperbond.AngeloLink
{
    static class OmiPhysicsApplier
    {
        public static Dictionary<string, object> ParseGlbJson(byte[] glb)
        {
            if (glb == null || glb.Length < 20)
                return null;
            // glTF binary header: magic "glTF" (0x46546C67), version 2, length; chunk 0: length, type "JSON" (0x4E4F534A).
            if (glb[0] != (byte)'g' || glb[1] != (byte)'l' || glb[2] != (byte)'T' || glb[3] != (byte)'F')
                return null;
            var chunkLen = BitConverter.ToInt32(glb, 12);
            if (chunkLen <= 0 || 20 + chunkLen > glb.Length)
                return null;
            var jsonText = Encoding.UTF8.GetString(glb, 20, chunkLen);
            return MiniJson.Deserialize(jsonText) as Dictionary<string, object>;
        }

        public static void ApplyToPreviewRoot(GameObject previewRoot, byte[] glb, bool playMode)
        {
            if (previewRoot == null || glb == null)
                return;
            var doc = ParseGlbJson(glb);
            var appliedOmi = false;
            if (doc != null)
                appliedOmi = ApplyOmiExtensions(previewRoot, doc, playMode);
            if (!appliedOmi && playMode)
            {
                // Fallback when the glTF carries no OMI physics: ensure static MeshColliders match updated mesh geometry.
                foreach (var mf in previewRoot.GetComponentsInChildren<MeshFilter>(true))
                {
                    if (mf == null || mf.sharedMesh == null)
                        continue;
                    var mc = mf.gameObject.GetComponent<MeshCollider>() ?? mf.gameObject.AddComponent<MeshCollider>();
                    mc.sharedMesh = mf.sharedMesh;
                    mc.convex = false;
                    mc.hideFlags = HideFlags.HideAndDontSave;
                }
            }
        }

        static bool ApplyOmiExtensions(GameObject root, Dictionary<string, object> doc, bool playMode)
        {
            var shapes = ExtractShapes(doc);
            if (!(doc.TryGetValue("nodes", out var nodesObj) && nodesObj is List<object> nodes))
                return false;
            var byName = new Dictionary<string, Transform>();
            foreach (var t in root.GetComponentsInChildren<Transform>(true))
                if (t != null && !byName.ContainsKey(t.name))
                    byName[t.name] = t;

            var anyApplied = false;
            foreach (var nObj in nodes)
            {
                if (!(nObj is Dictionary<string, object> node))
                    continue;
                if (!(node.TryGetValue("extensions", out var extObj) && extObj is Dictionary<string, object> ext))
                    continue;
                if (!(ext.TryGetValue("OMI_physics_body", out var bodyObj) && bodyObj is Dictionary<string, object> body))
                    continue;

                var nodeName = node.TryGetValue("name", out var nm) ? nm.ToString() : "";
                var target = byName.TryGetValue(nodeName, out var found) ? found.gameObject : root;
                var isTrigger = body.ContainsKey("trigger");
                var shapeIdx = ExtractShapeIndex(body, isTrigger);
                if (shapeIdx >= 0 && shapeIdx < shapes.Count)
                {
                    AttachShape(target, shapes[shapeIdx], isTrigger);
                    anyApplied = true;
                }
                if (playMode && !isTrigger && body.TryGetValue("motion", out var mObj) && mObj is Dictionary<string, object> motion)
                {
                    var mtype = motion.TryGetValue("type", out var mt) ? mt.ToString() : "static";
                    if (mtype == "dynamic" || mtype == "kinematic")
                    {
                        var rb = target.GetComponent<Rigidbody>() ?? target.AddComponent<Rigidbody>();
                        rb.isKinematic = mtype == "kinematic";
                        if (motion.TryGetValue("mass", out var massObj))
                            rb.mass = Mathf.Max(0.01f, Convert.ToSingle(massObj));
                        rb.hideFlags = HideFlags.HideAndDontSave;
                    }
                }
            }
            return anyApplied;
        }

        static List<Dictionary<string, object>> ExtractShapes(Dictionary<string, object> doc)
        {
            var outList = new List<Dictionary<string, object>>();
            if (doc.TryGetValue("extensions", out var extObj) && extObj is Dictionary<string, object> ext
                && ext.TryGetValue("OMI_physics_shape", out var psObj) && psObj is Dictionary<string, object> ps
                && ps.TryGetValue("shapes", out var shObj) && shObj is List<object> shapes)
            {
                foreach (var item in shapes)
                    if (item is Dictionary<string, object> d)
                        outList.Add(d);
            }
            return outList;
        }

        static int ExtractShapeIndex(Dictionary<string, object> body, bool isTrigger)
        {
            var key = isTrigger ? "trigger" : "collider";
            if (body.TryGetValue(key, out var subObj) && subObj is Dictionary<string, object> sub
                && sub.TryGetValue("shape", out var idxObj))
                return Convert.ToInt32(idxObj);
            return -1;
        }

        static void AttachShape(GameObject target, Dictionary<string, object> shape, bool isTrigger)
        {
            var kind = shape.TryGetValue("type", out var tObj) ? tObj.ToString().ToLowerInvariant() : "";
            Collider col = null;
            if (kind == "box" && shape.TryGetValue("box", out var bObj) && bObj is Dictionary<string, object> box)
            {
                var bc = target.GetComponent<BoxCollider>() ?? target.AddComponent<BoxCollider>();
                if (box.TryGetValue("size", out var szObj) && szObj is List<object> sz && sz.Count >= 3)
                    bc.size = new Vector3(Convert.ToSingle(sz[0]), Convert.ToSingle(sz[1]), Convert.ToSingle(sz[2]));
                col = bc;
            }
            else if (kind == "sphere" && shape.TryGetValue("sphere", out var sObj) && sObj is Dictionary<string, object> sph)
            {
                var sc = target.GetComponent<SphereCollider>() ?? target.AddComponent<SphereCollider>();
                if (sph.TryGetValue("radius", out var rObj))
                    sc.radius = Mathf.Max(0.001f, Convert.ToSingle(rObj));
                col = sc;
            }
            else if ((kind == "capsule" || kind == "cylinder") && shape.TryGetValue(kind, out var cObj) && cObj is Dictionary<string, object> cap)
            {
                var cc = target.GetComponent<CapsuleCollider>() ?? target.AddComponent<CapsuleCollider>();
                if (cap.TryGetValue("radius", out var rObj))
                    cc.radius = Mathf.Max(0.001f, Convert.ToSingle(rObj));
                else if (cap.TryGetValue("radiusTop", out var rtObj))
                    cc.radius = Mathf.Max(0.001f, Convert.ToSingle(rtObj));
                if (cap.TryGetValue("height", out var hObj))
                    cc.height = Mathf.Max(cc.radius * 2f, Convert.ToSingle(hObj));
                col = cc;
            }
            else if (kind == "convex" || kind == "trimesh")
            {
                var mf = target.GetComponentInChildren<MeshFilter>(true);
                if (mf != null && mf.sharedMesh != null)
                {
                    var mc = mf.gameObject.GetComponent<MeshCollider>() ?? mf.gameObject.AddComponent<MeshCollider>();
                    mc.sharedMesh = mf.sharedMesh;
                    mc.convex = kind == "convex" || isTrigger;
                    col = mc;
                }
            }
            if (col != null)
            {
                col.isTrigger = isTrigger;
                col.hideFlags = HideFlags.HideAndDontSave;
            }
        }
    }
}
