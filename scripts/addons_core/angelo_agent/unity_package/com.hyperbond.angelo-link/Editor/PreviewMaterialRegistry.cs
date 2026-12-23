// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: MIT
//
// Isolated preview-material registry for Unity Live Link v2: clones preview materials with HideAndDontSave so
// live delta updates patch visible preview GameObjects without ever mutating shared project Material assets,
// converts linear RGB -> sRGB (Color.gamma), and supports glTFast + Built-in + URP + HDRP shader property names.

using System;
using System.Collections.Generic;
using UnityEngine;

namespace Hyperbond.AngeloLink
{
    static class PreviewMaterialRegistry
    {
        public static int ApplyToRoot(GameObject previewRoot, string matUid, string matName,
            Dictionary<string, object> parameters, Dictionary<string, object> parametersSrgb)
        {
            if (previewRoot == null || parameters == null)
                return 0;
            var patched = 0;
            foreach (var rend in previewRoot.GetComponentsInChildren<Renderer>(true))
            {
                if (rend == null)
                    continue;
                var mats = rend.sharedMaterials;
                var replaced = false;
                for (var i = 0; i < mats.Length; i++)
                {
                    var mat = mats[i];
                    if (mat == null || !Matches(mat, matUid, matName))
                        continue;
                    if ((mat.hideFlags & HideFlags.HideAndDontSave) == 0)
                    {
                        var clone = new Material(mat) { name = mat.name, hideFlags = HideFlags.HideAndDontSave };
                        mats[i] = clone;
                        mat = clone;
                        replaced = true;
                    }
                    ApplyParams(mat, parameters, parametersSrgb);
                    patched++;
                }
                if (replaced)
                    rend.sharedMaterials = mats;
            }
            return patched;
        }

        static bool Matches(Material mat, string matUid, string matName)
        {
            var cleanName = mat.name.Replace(" (Instance)", "");
            if (!string.IsNullOrEmpty(matName) && cleanName == matName)
                return true;
            return !string.IsNullOrEmpty(matUid) && cleanName == matUid;
        }

        static Color ReadColor(Dictionary<string, object> p, Dictionary<string, object> pSrgb, string key, out bool ok)
        {
            ok = false;
            if (pSrgb != null && pSrgb.TryGetValue(key, out var sObj) && sObj is List<object> sArr && sArr.Count >= 3)
            {
                ok = true;
                return new Color(Convert.ToSingle(sArr[0]), Convert.ToSingle(sArr[1]), Convert.ToSingle(sArr[2]),
                    sArr.Count > 3 ? Convert.ToSingle(sArr[3]) : 1f);
            }
            if (p != null && p.TryGetValue(key, out var lObj) && lObj is List<object> lArr && lArr.Count >= 3)
            {
                ok = true;
                var lin = new Color(Convert.ToSingle(lArr[0]), Convert.ToSingle(lArr[1]), Convert.ToSingle(lArr[2]),
                    lArr.Count > 3 ? Convert.ToSingle(lArr[3]) : 1f);
                return lin.gamma;
            }
            return Color.white;
        }

        static void SetFloatAny(Material mat, float val, params string[] names)
        {
            foreach (var n in names)
                if (mat.HasProperty(n))
                    mat.SetFloat(n, val);
        }

        static void SetColorAny(Material mat, Color col, params string[] names)
        {
            foreach (var n in names)
                if (mat.HasProperty(n))
                    mat.SetColor(n, col);
        }

        public static void ApplyParams(Material mat, Dictionary<string, object> p, Dictionary<string, object> pSrgb)
        {
            var bc = ReadColor(p, pSrgb, "base_color", out var hasBc);
            if (hasBc)
            {
                if (p.TryGetValue("alpha", out var alObj))
                    bc.a = Mathf.Clamp01(Convert.ToSingle(alObj));
                // glTFast uses baseColorFactor; URP/HDRP use _BaseColor; Built-in uses _Color.
                SetColorAny(mat, bc, "baseColorFactor", "_BaseColor", "_Color");
            }
            if (p.TryGetValue("roughness", out var rObj))
            {
                var rough = Mathf.Clamp01(Convert.ToSingle(rObj));
                SetFloatAny(mat, rough, "roughnessFactor", "_Roughness");
                SetFloatAny(mat, 1f - rough, "_Smoothness", "_Glossiness");
            }
            if (p.TryGetValue("metallic", out var mObj))
                SetFloatAny(mat, Mathf.Clamp01(Convert.ToSingle(mObj)), "metallicFactor", "_Metallic");
            if (p.TryGetValue("coat_weight", out var cwObj))
                SetFloatAny(mat, Mathf.Clamp01(Convert.ToSingle(cwObj)), "clearcoatFactor", "_ClearCoatMask", "_CoatMask");
            if (p.TryGetValue("coat_roughness", out var crObj))
            {
                var cr = Mathf.Clamp01(Convert.ToSingle(crObj));
                SetFloatAny(mat, cr, "clearcoatRoughnessFactor");
                SetFloatAny(mat, 1f - cr, "_ClearCoatSmoothness");
            }
            if (p.TryGetValue("specular_anisotropy", out var anObj))
                SetFloatAny(mat, Mathf.Clamp(Convert.ToSingle(anObj), -1f, 1f), "_Anisotropy");
            if (p.TryGetValue("pom_depth", out var pdObj))
                SetFloatAny(mat, Mathf.Clamp(Convert.ToSingle(pdObj), 0f, 0.5f), "_HeightAmplitude", "_Parallax");
            var em = ReadColor(p, pSrgb, "emission_color", out var hasEm);
            if (hasEm || p.TryGetValue("emission_strength", out _))
            {
                var strength = p.TryGetValue("emission_strength", out var esObj) ? Mathf.Max(0f, Convert.ToSingle(esObj)) : 1f;
                var scaled = (hasEm ? em : Color.white) * strength;
                if (strength > 0.001f)
                    mat.EnableKeyword("_EMISSION");
                SetColorAny(mat, scaled, "emissiveFactor", "_EmissionColor", "_EmissiveColor");
            }
        }

        public static Dictionary<string, object> ReadMaterialForAngelo(Material mat)
        {
            var outParams = new Dictionary<string, object>();
            if (mat == null)
                return outParams;
            foreach (var n in new[] { "baseColorFactor", "_BaseColor", "_Color" })
            {
                if (!mat.HasProperty(n)) continue;
                var c = mat.GetColor(n);
                outParams["base_color"] = new List<object> { c.r, c.g, c.b, c.a };
                outParams["alpha"] = c.a;
                break;
            }
            if (mat.HasProperty("roughnessFactor"))
                outParams["roughness"] = Mathf.Clamp01(mat.GetFloat("roughnessFactor"));
            else if (mat.HasProperty("_Roughness"))
                outParams["roughness"] = Mathf.Clamp01(mat.GetFloat("_Roughness"));
            else if (mat.HasProperty("_Smoothness"))
                outParams["roughness"] = Mathf.Clamp01(1f - mat.GetFloat("_Smoothness"));
            else if (mat.HasProperty("_Glossiness"))
                outParams["roughness"] = Mathf.Clamp01(1f - mat.GetFloat("_Glossiness"));
            if (mat.HasProperty("metallicFactor"))
                outParams["metallic"] = Mathf.Clamp01(mat.GetFloat("metallicFactor"));
            else if (mat.HasProperty("_Metallic"))
                outParams["metallic"] = Mathf.Clamp01(mat.GetFloat("_Metallic"));
            return outParams;
        }
    }
}
