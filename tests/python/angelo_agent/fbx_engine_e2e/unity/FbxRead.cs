// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: GPL-2.0-or-later
// The Unity side of fbx_engine_e2e/run_engines.py (-batchmode -executeMethod AngeloFbxTests.FbxRead.Run). Every
// FBX in Assets/Models imported with Unity's defaults (Generic rig), read as plain facts: skin skeletons and transforms
// under its root (name, parent, world position), meshes (world bounds, blend shape names), the animation clips Unity
// made (name, length in seconds) and the importer's warnings. Writes ANGELO_UNITY_REPORT and exits. Test only.
using System.Collections.Generic;
using System.IO;
using System.Text;
using UnityEditor;
using UnityEngine;

namespace AngeloFbxTests
{
    public static class FbxRead
    {
        static Bounds BindBounds(Matrix4x4 toWorld, Bounds local)
        {
            var box = new Bounds(toWorld.MultiplyPoint3x4(local.min), Vector3.zero);
            for (int i = 0; i < 8; i++)
                box.Encapsulate(toWorld.MultiplyPoint3x4(new Vector3(i % 2 == 0 ? local.min.x : local.max.x,
                    (i / 2) % 2 == 0 ? local.min.y : local.max.y, i / 4 == 0 ? local.min.z : local.max.z)));
            return box;
        }

        // The mesh as Unity draws it, in world space: a skinned mesh baked with its bones' current transforms and its
        // blend shapes at their weights (BakeMesh), a static mesh's own vertices. Null when there is nothing to read.
        // Unity's bounds count every blend shape target, so they are no shape (2026-11-27). "drawn_alt" bakes without
        // the renderer's scale and maps through its full matrix: the two agree when the bake's space is as read here.
        static Bounds? Drawn(Renderer r, Mesh mesh, bool alt)
        {
            Vector3[] verts;
            Matrix4x4 toWorld;
            if (r is SkinnedMeshRenderer s)
            {
                var baked = new Mesh();
                s.BakeMesh(baked, !alt);
                verts = baked.vertices;
                toWorld = alt ? r.transform.localToWorldMatrix : Matrix4x4.TRS(r.transform.position, r.transform.rotation, Vector3.one);
                Object.DestroyImmediate(baked);
            }
            else
            {
                if (mesh == null || !mesh.isReadable) return null;
                verts = mesh.vertices;
                toWorld = r.transform.localToWorldMatrix;
            }
            if (verts == null || verts.Length == 0) return null;
            var box = new Bounds(toWorld.MultiplyPoint3x4(verts[0]), Vector3.zero);
            foreach (var v in verts) box.Encapsulate(toWorld.MultiplyPoint3x4(v));
            return box;
        }

        static string Q(string s) { return "\"" + (s ?? "").Replace("\\", "\\\\").Replace("\"", "\\\"").Replace("\n", " ") + "\""; }
        static string V(Vector3 v) { return "[" + v.x.ToString("R") + "," + v.y.ToString("R") + "," + v.z.ToString("R") + "]"; }

        static void WriteTransform(StringBuilder json, Transform transform)
        {
            var parent = transform.parent;
            json.Append("{\"id\":").Append(transform.GetInstanceID()).Append(",\"name\":").Append(Q(transform.name))
                .Append(",\"parent_id\":").Append(parent == null ? 0 : parent.GetInstanceID())
                .Append(",\"head\":").Append(V(transform.position)).Append("}");
        }

        static HashSet<Transform> SkeletonRoots(GameObject instance)
        {
            var roots = new HashSet<Transform>();
            foreach (var skin in instance.GetComponentsInChildren<SkinnedMeshRenderer>(true))
            {
                Transform root = null;
                foreach (var bone in skin.bones)
                {
                    if (bone == null) continue;
                    if (root == null) root = bone;
                    while (root != null && root != bone && !bone.IsChildOf(root)) root = root.parent;
                }
                if (skin.rootBone != null && skin.rootBone != instance.transform &&
                    (root == null || root == skin.rootBone || root.IsChildOf(skin.rootBone)))
                    root = skin.rootBone;
                if (root != null) roots.Add(root);
            }
            return roots;
        }

        static void WriteSkeletons(StringBuilder json, GameObject instance)
        {
            var roots = SkeletonRoots(instance);
            var first = true;
            foreach (var root in roots)
            {
                json.Append(first ? "[" : ",[");
                first = false;
                var pending = new Stack<Transform>();
                pending.Push(root);
                var firstBone = true;
                while (pending.Count != 0)
                {
                    var bone = pending.Pop();
                    if (bone != root && roots.Contains(bone)) continue;
                    if (!firstBone) json.Append(",");
                    firstBone = false;
                    WriteTransform(json, bone);
                    for (int i = bone.childCount - 1; i >= 0; i--) pending.Push(bone.GetChild(i));
                }
                json.Append("]");
            }
        }

        public static void Run()
        {
            var json = new StringBuilder();
            json.Append("{\"engine\":").Append(Q(Application.unityVersion)).Append(",\"files\":{");
            var firstFile = true;
            foreach (var path in Directory.GetFiles("Assets/Models", "*.fbx"))
            {
                var importer = (ModelImporter)AssetImporter.GetAtPath(path);
                // Read/Write only keeps a CPU copy of the vertices for this reader; the geometry Unity makes is the same.
                if (importer != null && !importer.isReadable) { importer.isReadable = true; importer.SaveAndReimport(); }
                json.Append(firstFile ? "" : ",").Append(Q(Path.GetFileName(path))).Append(":{");
                firstFile = false;
                json.Append("\"takes\":").Append(importer != null ? importer.importedTakeInfos.Length : -1);
                var root = AssetDatabase.LoadAssetAtPath<GameObject>(path);
                json.Append(",\"transforms\":[");
                var first = true;
                if (root != null)
                {
                    var instance = (GameObject)Object.Instantiate(root);
                    foreach (var t in instance.GetComponentsInChildren<Transform>(true))
                    {
                        if (!first) json.Append(",");
                        first = false;
                        WriteTransform(json, t);
                    }
                    json.Append("],\"skeletons\":[");
                    WriteSkeletons(json, instance);
                    json.Append("],\"meshes\":[");
                    first = true;
                    foreach (var r in instance.GetComponentsInChildren<Renderer>(true))
                    {
                        Mesh mesh = r is SkinnedMeshRenderer s ? s.sharedMesh : r.GetComponent<MeshFilter>()?.sharedMesh;
                        var shapes = new List<string>();
                        if (mesh != null) for (int i = 0; i < mesh.blendShapeCount; i++) shapes.Add(Q(mesh.GetBlendShapeName(i)));
                        // A skinned mesh: its bind pose (the mesh in the renderer's space), never the renderer's import-time
                        // bounds estimate, which is no shape (2026-11-27). A static mesh: its renderer's world bounds.
                        Bounds box = r.bounds;
                        if (r is SkinnedMeshRenderer && mesh != null) box = BindBounds(r.transform.localToWorldMatrix, mesh.bounds);
                        json.Append(first ? "" : ",").Append("{\"name\":").Append(Q(r.name)).Append(",\"low\":").Append(V(box.min))
                            .Append(",\"high\":").Append(V(box.max));
                        var drawn = Drawn(r, mesh, false);
                        if (drawn.HasValue) json.Append(",\"drawn_low\":").Append(V(drawn.Value.min)).Append(",\"drawn_high\":").Append(V(drawn.Value.max));
                        var drawnAlt = Drawn(r, mesh, true);
                        if (drawnAlt.HasValue) json.Append(",\"drawn_alt_low\":").Append(V(drawnAlt.Value.min)).Append(",\"drawn_alt_high\":").Append(V(drawnAlt.Value.max));
                        json.Append(",\"shape_keys\":[").Append(string.Join(",", shapes)).Append("]}");
                        first = false;
                    }
                    Object.DestroyImmediate(instance);
                }
                else json.Append("],\"meshes\":[");
                json.Append("],\"clips\":[");
                first = true;
                foreach (var asset in AssetDatabase.LoadAllAssetsAtPath(path))
                {
                    if (!(asset is AnimationClip clip) || clip.name.StartsWith("__preview__")) continue;
                    json.Append(first ? "" : ",").Append("{\"name\":").Append(Q(clip.name)).Append(",\"seconds\":")
                        .Append(clip.length.ToString("R")).Append("}");
                    first = false;
                }
                json.Append("]}");
            }
            json.Append("}}");
            File.WriteAllText(System.Environment.GetEnvironmentVariable("ANGELO_UNITY_REPORT"), json.ToString());
            EditorApplication.Exit(0);
        }
    }
}
