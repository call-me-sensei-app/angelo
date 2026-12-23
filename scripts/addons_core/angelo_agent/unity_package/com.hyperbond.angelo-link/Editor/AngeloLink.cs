// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: MIT
//
// Angelo Link for Unity: "Edit in Angelo" on a .blend, .glb or .fbx model (Project window, Hierarchy, the Scene view's
// Angelo Link overlay). Angelo asks the person before it opens the asset; then every change made there shows live on
// the asset's instances in the open scenes (LivePreview), and saving in Angelo updates the asset file, which this
// package re-imports (AssetDatabase.ImportAsset), replacing the live preview with the real asset. Nothing is written
// into a scene. The contract is doc/angelo/unity_link.rst; Angelo's side is shared with the Godot plugin.
//
// Everything here runs on the editor's main thread from EditorApplication.update; the socket never blocks it.

using System.Collections.Generic;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

namespace Hyperbond.AngeloLink
{
    [InitializeOnLoad]
    public static class AngeloLink
    {
        public const string PluginVersion = "0.1.0";
        const string LinkedKey = "Hyperbond.AngeloLink.Linked";   // SessionState: survives domain reloads.
        const double RescanSeconds = 0.5;

        public static LinkClient Client { get; private set; }
        public static LivePreview Preview { get; } = new LivePreview();
        public static string Linked { get; private set; } = "";   // Asset path linked to Angelo, or "".
        public static string Waiting { get; private set; } = "";  // Asset path of an unanswered request.
        static string _waitingId = "";   // That request's id: only its own answer ends the wait.
        static string _closing = "";     // The asset this editor stopped: its saves re-import until Angelo's "ended".
        public static string LastMessage { get; private set; } = "";   // The newest notice (tests read it).

        static int _nextId = 1;
        static long _saving = -1;   // The "save" of Angelo's newest "saved" for the linked asset, until re-imported.
        static bool _rescan;
        static double _lastRescan;
        // Each model's root transform as last imported (KeepPlacement), per asset: a stopped or ended asset's last
        // import can finish after another asset is linked, and must never write that asset's root.
        static readonly Dictionary<string, Matrix4x4?> _modelRoots = new Dictionary<string, Matrix4x4?>();

        static AngeloLink()
        {
            Client = new LinkClient(ClientInfo());
            Client.Message += OnMessage;
            Preview.Shown += OnShown;
            EditorApplication.update += Update;
            EditorApplication.hierarchyChanged += () => _rescan = true;
            EditorApplication.playModeStateChanged += OnPlayMode;
            EditorApplication.quitting += OnQuitting;
            EditorSceneManager.sceneOpened += (_, __) => _rescan = true;
            AssemblyReloadEvents.beforeAssemblyReload += OnBeforeReload;
            LivePreview.DestroyLeftovers();
            var linked = SessionState.GetString(LinkedKey, "");
            if (linked != "" && !EditorApplication.isPlayingOrWillChangePlaymode)
            {
                LivePreview.RestoreAsset(linked);
                EditAsset(linked, "");   // Rejoin after a domain reload: Angelo answers "opened" and re-exports.
            }
        }

        static Dictionary<string, object> ClientInfo()
        {
            return new Dictionary<string, object>
            {
                ["engine"] = LinkProtocol.Engine, ["unity"] = Application.unityVersion,
                ["project"] = AssetRules.ProjectRoot, ["project_name"] = Application.productName,
                ["plugin"] = PluginVersion,
                // "acks": previewed/reimported; Live Link v2 (v3.3.0): preview material registry, OMI physics, Play sync.
                ["capabilities"] = new List<object> { "durable", "live", "acks", "bidirectional", "shaders", "material_v2", "blobs", "play_sync" },
            };
        }

        static double _lastSyncPoll;
        static readonly Dictionary<int, (Vector3 pos, Quaternion rot, Vector3 scl)> _lastLocalXforms =
            new Dictionary<int, (Vector3, Quaternion, Vector3)>();
        static readonly Dictionary<int, double> _suppressUntil = new Dictionary<int, double>();

        public static void PushTransformDelta(GameObject go)
        {
            if (go == null || Linked == "" || Client == null || !Client.IsReady) return;
            var t = go.transform;
            var p = t.localPosition;
            var q = t.localRotation;
            var s = t.localScale;
            Client.Request(new Dictionary<string, object>
            {
                ["type"] = "transform_sync", ["name"] = go.name,
                ["location"] = new List<object> { p.x, p.y, p.z },
                ["rotation_quat"] = new List<object> { q.x, q.y, q.z, q.w },
                ["scale"] = new List<object> { s.x, s.y, s.z },
            });
        }

        public static void PushMaterialDelta(string matName, Dictionary<string, object> parameters, string colorSpace = "srgb")
        {
            if (string.IsNullOrEmpty(matName) || parameters == null || Linked == "" || Client == null || !Client.IsReady) return;
            Client.Request(new Dictionary<string, object>
            {
                ["type"] = "material_params", ["material"] = matName, ["parameters"] = parameters,
                ["color_space"] = colorSpace, ["origin"] = "manual",
            });
        }

        public static void PushSelectedMaterial()
        {
            var go = Selection.activeGameObject;
            var rend = go != null ? go.GetComponentInChildren<Renderer>(true) : null;
            var mat = rend != null ? rend.sharedMaterial : null;
            if (mat == null)
            {
                Notify("Select an object with a Material to send its parameters to Angelo.", true);
                return;
            }
            var p = PreviewMaterialRegistry.ReadMaterialForAngelo(mat);
            if (p.Count == 0)
                return;
            PushMaterialDelta(mat.name.Replace(" (Instance)", ""), p, "srgb");
            Notify("Sent " + mat.name + " parameters to Angelo.", false);
        }

        // What the person does --------------------------------------------------------------------------------

        public static void EditGameObject(GameObject gameObject)
        {
            var asset = AssetRules.AssetOf(gameObject);
            if (asset == null)
            {
                Notify(gameObject.name + " isn't from a .blend, .glb or .fbx file. Angelo edits models imported from those files.", true);
                return;
            }
            EditAsset(asset, gameObject.name);
        }

        public static void EditAsset(string asset, string nodeName)
        {
            if (!Client.EnsureConnected())
            {
                Notify(Client.LastError, true);
                return;
            }
            Waiting = asset;
            _waitingId = NewId();
            Client.Request(new Dictionary<string, object>
            {
                ["type"] = "open", ["id"] = _waitingId, ["project"] = AssetRules.ProjectRoot,
                ["project_name"] = Application.productName, ["asset"] = AssetRules.ToWire(asset), ["node"] = nodeName,
            });
        }

        public static void StopLink()
        {
            if (Linked != "" && Client.IsReady)
            {
                Client.Request(new Dictionary<string, object>
                {
                    ["type"] = "close", ["id"] = NewId(), ["project"] = AssetRules.ProjectRoot,
                    ["asset"] = AssetRules.ToWire(Linked),
                });
                _closing = Linked;   // A save Angelo is still writing reaches here before its "ended".
            }
            SetLinked("");
            Waiting = "";
            Preview.Clear();
        }

        public static string StatusText()
        {
            if (Linked != "")
                return "Live: " + System.IO.Path.GetFileName(Linked);
            if (Waiting != "")
                return "Waiting for Angelo…";
            return Client.IsReady ? "Connected to Angelo" : "Not connected";
        }

        // The editor loop ----------------------------------------------------------------------------------------

        static void Update()
        {
            Client.Poll();
            if (!Preview.Follow())
                _rescan = true;
            if (_rescan && EditorApplication.timeSinceStartup - _lastRescan > RescanSeconds)
            {
                _rescan = false;
                _lastRescan = EditorApplication.timeSinceStartup;
                if (Preview.InstancesChanged())
                    Preview.Apply();
            }
            if (Linked != "" && Client.IsReady && EditorApplication.timeSinceStartup - _lastSyncPoll >= 0.1)
            {
                _lastSyncPoll = EditorApplication.timeSinceStartup;
                PollOutboundEdits();
            }
        }

        static GameObject FindInLinkedSubtrees(string name)
        {
            if (string.IsNullOrEmpty(Linked) || string.IsNullOrEmpty(name)) return null;
            foreach (var root in AssetRules.FindInstances(Linked))
            {
                if (root == null) continue;
                if (root.name == name) return root;
                foreach (var tf in root.GetComponentsInChildren<Transform>(true))
                    if (tf != null && tf.name == name) return tf.gameObject;
            }
            return null;
        }

        static void PollOutboundEdits()
        {
            var now = EditorApplication.timeSinceStartup;
            var seen = new HashSet<int>();
            foreach (var root in AssetRules.FindInstances(Linked))
            {
                if (root == null) continue;
                foreach (var tf in root.GetComponentsInChildren<Transform>(true))
                {
                    if (tf == null) continue;
                    var id = tf.gameObject.GetInstanceID();
                    seen.Add(id);
                    var cur = (tf.localPosition, tf.localRotation, tf.localScale);
                    if (_suppressUntil.TryGetValue(id, out var exp) && exp > now)
                    {
                        _lastLocalXforms[id] = cur;
                        continue;
                    }
                    if (_lastLocalXforms.TryGetValue(id, out var prev))
                    {
                        if ((prev.pos - cur.pos).sqrMagnitude > 1e-8f || Quaternion.Angle(prev.rot, cur.rot) > 1e-3f || (prev.scl - cur.scl).sqrMagnitude > 1e-8f)
                        {
                            _lastLocalXforms[id] = cur;
                            PushTransformDelta(tf.gameObject);
                        }
                    }
                    else
                    {
                        _lastLocalXforms[id] = cur;
                    }
                }
            }
        }

        static void OnPlayMode(PlayModeStateChange change)
        {
            if (change == PlayModeStateChange.ExitingEditMode)
            {
                if (!Preview.PlayModeSync)
                    Preview.Suspend();
            }
            else if (change == PlayModeStateChange.EnteredPlayMode && Preview.PlayModeSync && Preview.HasExport)
                Preview.Apply();
            else if (change == PlayModeStateChange.EnteredEditMode)
                Preview.Apply();
        }

        static void OnBeforeReload()
        {
            Preview.Suspend();   // This domain's objects go; the next one rejoins from SessionState.
            Client.Close();
        }

        static void OnQuitting()
        {
            if (Linked != "" && Client.IsReady)
            {
                StopLink();
                Client.Poll();
            }
            Client.Close();
        }

        // Angelo's messages --------------------------------------------------------------------------------------

        static void OnMessage(Dictionary<string, object> header, byte[] payload)
        {
            var asset = AssetRules.FromWire(LinkProtocol.Text(header, "asset"));
            var name = System.IO.Path.GetFileName(asset);
            switch (LinkProtocol.Text(header, "type"))
            {
                case "pending":
                    Notify("Angelo is asking whether to open " + name + ".", false);
                    BringAngeloForward();
                    break;
                case "opened":
                    SetLinked(asset);
                    _modelRoots[asset] = ModelRoot(asset);
                    var answer = LinkProtocol.Text(header, "id");   // None: the agent's request, by asset.
                    if (answer != "" ? answer == _waitingId : Waiting == asset)   // Not an earlier one's late answer.
                        Waiting = "";
                    Notify(name + " is open in Angelo. Changes made there show here live.", false);
                    break;
                case "refused":
                    if (LinkProtocol.Text(header, "code") != "superseded")
                        Notify(LinkProtocol.Text(header, "message", "Angelo didn't open the asset."), true);
                    if (LinkProtocol.Text(header, "id") == _waitingId)
                        Waiting = "";
                    break;
                case "scene":
                    if (asset == Linked)
                    {
                        Preview.Show(asset, LinkProtocol.Number(header, "version"), payload);
                        if (Preview.LastError != "")
                            Notify(Preview.LastError, true);
                    }
                    break;
                case "saved":
                    if (asset != "" && (asset == Linked || asset == _closing))
                    {
                        _saving = header.ContainsKey("save") ? LinkProtocol.Number(header, "save", -1) : -1;
                        AssetDatabase.ImportAsset(asset, ImportAssetOptions.ForceUpdate);   // Re-import now.
                    }
                    break;
                case "closed":
                    if (asset == _closing)
                        _closing = "";
                    break;
                case "ended":
                    if (asset == _closing)
                        _closing = "";
                    if (asset == Linked)
                    {
                        SetLinked("");
                        Preview.Clear();   // A Stop asked here already unlinked, so this is Angelo's own end.
                        Notify("Angelo stopped editing " + name + ".", false);
                    }
                    break;
                case "scene_delta":
                    ApplySceneDelta(header, payload);
                    break;
                case "material_state":
                case "material_params":
                    ApplyMaterialMessage(header);
                    break;
                case "status":
                    Notify(LinkProtocol.Text(header, "message"), LinkProtocol.Text(header, "code").EndsWith("failed"));
                    break;
            }
        }

        /// <summary>From the asset postprocessor: the linked asset was re-imported, so its instances show the saved
        /// asset; the next change in Angelo brings a new preview. Angelo hears "reimported".</summary>
        internal static void OnImported(string[] imported)
        {
            // The asset this editor stopped keeps its placement repair through its last import (Angelo sends its
            // "saved" before "ended"), but only the linked asset's preview and acknowledgement belong to the link.
            if (_closing != "" && _closing != Linked && System.Array.IndexOf(imported, _closing) >= 0)
            {
                var closing = _closing;
                var kept = Placements(closing);
                EditorApplication.delayCall += () => KeepPlacement(closing, kept);
            }
            if (Linked == "" || System.Array.IndexOf(imported, Linked) < 0)
                return;
            Preview.Clear();   // Forget the export too, or the next rescan would put the old preview back.
            LivePreview.RestoreAsset(Linked);
            var asset = Linked;
            var placements = Placements(asset);   // Now, while the instances still have the old root.
            EditorApplication.delayCall += () => KeepPlacement(asset, placements);   // Unity rebuilds them after this.
            var report = new Dictionary<string, object>
            {
                ["type"] = "status", ["code"] = "reimported", ["asset"] = AssetRules.ToWire(Linked),
            };
            if (_saving >= 0)
                report["save"] = _saving;   // Which "saved" this re-import answers.
            _saving = -1;
            if (Client.IsReady)
                Client.Request(report);
        }

        /// <summary>A live scene's outcome: Angelo hears "previewed" (with the instances showing it) or
        /// "preview_failed".</summary>
        static void OnShown(string asset, long version, int instances, string error)
        {
            if (asset != Linked || !Client.IsReady)
                return;
            var report = new Dictionary<string, object>
            {
                ["type"] = "status", ["asset"] = AssetRules.ToWire(asset), ["version"] = version,
                ["code"] = error == "" ? "previewed" : "preview_failed",
            };
            if (error == "")
                report["instances"] = (long)instances;
            else
                report["message"] = error;
            Client.Request(report);
        }

        /// <summary>Keep every instance of the re-imported model where it was when the model's root changed. A model
        /// file with one object imports with that object as the prefab root, and each scene instance's root transform
        /// holds the object's own transform (Blender's axis rotation included) as an override. When an edit adds a
        /// second object, the model gets a new, empty root and the old object becomes its child, so the instances'
        /// overrides would turn and move the whole model, while the values they don't override follow the new root.
        /// So each instance's placement relative to the old root is taken before Unity rebuilds the instances
        /// (<see cref="Placements"/>), and the rebuilt root is set to that placement times the new root: every object
        /// stays where it was. One Undo step; the scene is left to the person to save.</summary>
        static void KeepPlacement(string asset, Dictionary<Object, Matrix4x4> placements)
        {
            var after = ModelRoot(asset);
            _modelRoots[asset] = after;   // This asset's own root, never the asset linked now.
            if (placements == null || after == null)
                return;
            var moved = 0;
            foreach (var instance in AssetRules.FindInstances(asset))
            {
                var handle = PrefabUtility.GetPrefabInstanceHandle(instance);
                if (handle == null || !placements.TryGetValue(handle, out var placement))
                    continue;
                var placed = placement * after.Value;
                var transform = instance.transform;
                Undo.RecordObject(transform, "Keep " + System.IO.Path.GetFileName(asset) + " in place");
                transform.localPosition = placed.GetColumn(3);
                transform.localRotation = placed.rotation;
                transform.localScale = placed.lossyScale;
                moved++;
            }
            if (moved > 0)
                Notify(System.IO.Path.GetFileName(asset) + " has a new root object; its " + moved
                       + " instances kept their place. Save the scene to keep that.", false);
        }

        /// <summary>{prefab instance handle: the instance's placement relative to the model's root} when the model's root
        /// is about to change (the re-import of Angelo's save gave it another root transform), else null.</summary>
        static Dictionary<Object, Matrix4x4> Placements(string asset)
        {
            var before = _modelRoots.TryGetValue(asset, out var root) ? root : null;
            var after = ModelRoot(asset);
            if (before == null || after == null || before.Value == after.Value)
                return null;
            var placements = new Dictionary<Object, Matrix4x4>();
            foreach (var instance in AssetRules.FindInstances(asset))
            {
                var handle = PrefabUtility.GetPrefabInstanceHandle(instance);
                var transform = instance.transform;
                if (handle != null)
                    placements[handle] = Matrix4x4.TRS(transform.localPosition, transform.localRotation, transform.localScale)
                                         * before.Value.inverse;
            }
            return placements;
        }

        static Matrix4x4? ModelRoot(string asset)
        {
            var model = AssetDatabase.LoadAssetAtPath<GameObject>(asset);
            if (model == null)
                return null;
            var transform = model.transform;
            return Matrix4x4.TRS(transform.localPosition, transform.localRotation, transform.localScale);
        }

        // Presentation -------------------------------------------------------------------------------------------

        static void ApplyMaterialMessage(Dictionary<string, object> msg)
        {
            if (msg == null || string.IsNullOrEmpty(Linked))
                return;
            var uid = LinkProtocol.Text(msg, "uid");
            var name = LinkProtocol.Text(msg, "material");
            var p = msg.TryGetValue("parameters", out var pObj) ? pObj as Dictionary<string, object> : null;
            var pSrgb = msg.TryGetValue("parameters_srgb", out var sObj) ? sObj as Dictionary<string, object> : null;
            if (p == null)
                return;
            var patched = Preview.ApplyMaterialParams(uid, name, p, pSrgb);
            if (Client != null && Client.IsReady && LinkProtocol.Text(msg, "type") == "material_state")
            {
                Client.Request(new Dictionary<string, object>
                {
                    ["type"] = "material_status", ["uid"] = uid, ["material"] = name,
                    ["topology_hash"] = LinkProtocol.Text(msg, "topology_hash"),
                    ["status"] = "applied", ["patched"] = patched,
                });
            }
        }

        static void SetLinked(string asset)
        {
            Linked = asset;
            SessionState.SetString(LinkedKey, asset);
        }

        static void ApplySceneDelta(Dictionary<string, object> header, byte[] payload)
        {
            if (string.IsNullOrEmpty(Linked)) return;
            var now = EditorApplication.timeSinceStartup;
            if (header.TryGetValue("transforms", out var tObj) && tObj is List<object> tList)
            {
                foreach (var entry in tList)
                {
                    if (!(entry is Dictionary<string, object> d) || !d.TryGetValue("name", out var nmObj))
                        continue;
                    var go = FindInLinkedSubtrees(nmObj.ToString());
                    if (go == null) continue;
                    _suppressUntil[go.GetInstanceID()] = now + 0.4;
                    Undo.RecordObject(go.transform, "Angelo Live Sync");
                    if (d.TryGetValue("location", out var locObj) && locObj is List<object> loc && loc.Count == 3)
                        go.transform.localPosition = new Vector3(System.Convert.ToSingle(loc[0]), System.Convert.ToSingle(loc[1]), System.Convert.ToSingle(loc[2]));
                    if (d.TryGetValue("rotation_quat", out var qObj) && qObj is List<object> q && q.Count == 4)
                        go.transform.localRotation = new Quaternion(System.Convert.ToSingle(q[0]), System.Convert.ToSingle(q[1]), System.Convert.ToSingle(q[2]), System.Convert.ToSingle(q[3])).normalized;
                    if (d.TryGetValue("scale", out var sObj) && sObj is List<object> s && s.Count == 3)
                        go.transform.localScale = new Vector3(System.Convert.ToSingle(s[0]), System.Convert.ToSingle(s[1]), System.Convert.ToSingle(s[2]));
                    if (d.TryGetValue("visible", out var visObj) && visObj is bool vis)
                        go.SetActive(vis);
                }
            }
            if (header.TryGetValue("materials", out var mObj) && mObj is List<object> mList)
            {
                foreach (var entry in mList)
                {
                    if (entry is Dictionary<string, object> d)
                        ApplyMaterialMessage(d);
                }
            }
            if (payload != null && payload.Length > 0 && header.TryGetValue("mesh_deltas", out var mdObj) && mdObj is List<object> mdList)
            {
                foreach (var entry in mdList)
                {
                    if (!(entry is Dictionary<string, object> d) || !d.TryGetValue("name", out var nmObj)) continue;
                    var go = FindInLinkedSubtrees(nmObj.ToString());
                    var mf = go != null ? go.GetComponent<MeshFilter>() : null;
                    if (mf == null || mf.sharedMesh == null) continue;
                    var off = d.TryGetValue("byte_offset", out var oObj) ? System.Convert.ToInt32(oObj) : 0;
                    var blen = d.TryGetValue("byte_length", out var lObj) ? System.Convert.ToInt32(lObj) : 0;
                    if (off < 0 || blen <= 0 || off + blen > payload.Length) continue;
                    var nv = blen / 12;
                    if (nv != mf.sharedMesh.vertexCount) continue;
                    var verts = new Vector3[nv];
                    for (int i = 0; i < nv; i++)
                    {
                        int p = off + i * 12;
                        verts[i] = new Vector3(
                            System.BitConverter.ToSingle(payload, p),
                            System.BitConverter.ToSingle(payload, p + 4),
                            System.BitConverter.ToSingle(payload, p + 8));
                    }
                    mf.sharedMesh.vertices = verts;
                    mf.sharedMesh.RecalculateNormals();
                    mf.sharedMesh.RecalculateBounds();
                }
            }
            SceneView.RepaintAll();
        }

        static void Notify(string text, bool warning)
        {
            if (string.IsNullOrEmpty(text))
                return;
            LastMessage = text;
            if (warning)
                Debug.LogWarning("Angelo: " + text);
            else
                Debug.Log("Angelo: " + text);
            var view = SceneView.lastActiveSceneView;
            if (view != null)
                view.ShowNotification(new GUIContent("Angelo: " + text), warning ? 4.0 : 2.0);
        }

        static void BringAngeloForward()
        {
            var app = Client.AppPath;   // Windows: Angelo flashes its own taskbar button.
            if (Application.platform == RuntimePlatform.OSXEditor && app.EndsWith(".app") && System.IO.Directory.Exists(app))
                System.Diagnostics.Process.Start("open", "-a \"" + app + "\"");
        }

        static string NewId()
        {
            _nextId++;
            return _nextId.ToString();
        }
    }

    /// <summary>Tells the link when Unity re-imported assets (Angelo's "saved", or any other import).</summary>
    sealed class AngeloLinkImportWatcher : AssetPostprocessor
    {
        static void OnPostprocessAllAssets(string[] imported, string[] deleted, string[] moved, string[] movedFrom)
        {
            AngeloLink.OnImported(imported);
        }
    }
}
