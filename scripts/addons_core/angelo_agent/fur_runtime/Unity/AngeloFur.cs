// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: MIT
using UnityEngine;

[DisallowMultipleComponent, RequireComponent(typeof(SkinnedMeshRenderer))]
public sealed class AngeloFur : MonoBehaviour
{
    public Shader shellShader;
    public Texture coatTexture;
    [Range(0, 6)] public int shellCount = 3;
    [Min(0)] public float depth = 0.087f;
    public Vector2 sweep = new Vector2(0, 0.48f);
    [Min(1)] public float density = 28;
    [Min(0)] public float cutoffDistance = 8;
    public Camera lodCamera;

    SkinnedMeshRenderer target;
    Material[] original, coat;
    Bounds originalBounds;
    bool near;

    void OnEnable()
    {
        if (shellCount <= 0 || depth <= 0) return;
        target = GetComponent<SkinnedMeshRenderer>();
        var slots = target.sharedMaterials;
        // Additional materials render the last submesh again with the same skinning.
        if (!shellShader || !target.sharedMesh || slots.Length == 0 ||
            slots.Length != target.sharedMesh.subMeshCount || !slots[slots.Length - 1])
        {
            Debug.LogWarning("Angelo Fur needs the shell shader and one material per submesh.", this);
            return;
        }
        var source = slots[slots.Length - 1];
        Texture color = coatTexture;
        if (!color && source.HasProperty("baseColorTexture")) color = source.GetTexture("baseColorTexture");
        if (!color && source.HasProperty("_BaseColorTexture")) color = source.GetTexture("_BaseColorTexture");
        if (!color && source.HasProperty("_BaseMap")) color = source.GetTexture("_BaseMap");
        if (!color) color = source.mainTexture;
        if (!color)
        {
            Debug.LogWarning("Assign the fur albedo to Coat Texture.", this);
            return;
        }
        original = slots;
        originalBounds = target.localBounds;
        Bounds bounds = originalBounds;
        bounds.Expand(2 * depth * (1 + sweep.magnitude));
        target.localBounds = bounds;
        int count = Mathf.Min(6, shellCount);
        coat = new Material[slots.Length + count];
        slots.CopyTo(coat, 0);
        for (int i = 0; i < count; i++)
        {
            var shell = new Material(shellShader) { hideFlags = HideFlags.DontSave };
            shell.SetTexture("_BaseMap", color);
            shell.SetFloat("_Depth", depth);
            shell.SetFloat("_Density", density);
            shell.SetFloat("_Fraction", (i + 1f) / count);
            shell.SetVector("_Sweep", new Vector4(sweep.x, sweep.y, 0, 0));
            coat[slots.Length + i] = shell;
        }
        near = false;
        LateUpdate();
    }

    void LateUpdate()
    {
        if (coat == null) return;
        Camera cam = lodCamera ? lodCamera : Camera.main;
        bool show = !cam || cutoffDistance <= 0 ||
            (cam.transform.position - target.bounds.center).sqrMagnitude < cutoffDistance * cutoffDistance;
        if (show == near) return;
        target.sharedMaterials = show ? coat : original;
        near = show;
    }

    void OnDisable()
    {
        if (coat == null) return;
        if (target)
        {
            if (near) target.sharedMaterials = original;
            target.localBounds = originalBounds;
        }
        for (int i = original.Length; i < coat.Length; i++) Destroy(coat[i]);
        coat = original = null;
    }
}
