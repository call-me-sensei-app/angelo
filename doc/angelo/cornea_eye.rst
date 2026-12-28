.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

Cornea & Eye Studio
*******************

Angelo v4.0.0 adds a clean-room, cross-platform **Real-Time Cornea & Eye Studio**
(``cornea_eye_ops``) hosted in **Character Studio** (:menuselection:`+ --> Model --> Character Studio`,
**Cornea & Eyes** tab — zero net-new floating cards).

Capabilities
============

1. **Analytical Single-Mesh Cornea Refraction (NaN-Free, Single-Pass DAG)**
   - Exact Snell refraction ``refract(-V, N', 1/n)`` through a curved cornea dome onto a recessed
     concave paraboloid iris bowl using the sign-stable conjugate quadratic form (bounded at grazing
     angles including 89.99° silhouettes and valid for both ``B >= 0`` and ``B < 0``).
   - Split two-stage node groups (``AngeloCorneaEye_RefractUV`` -> ``IrisImageTex`` ->
     ``AngeloCorneaEye_IrisShade``) evaluate refraction and procedural iris noise exactly once.
   - Two build-time frame variants with zero dead branches: ``OBJECT`` (rigid or bone-parented
     ``-Y`` forward eyeballs) and ``UV`` (skinned or single-mesh heads such as GNM Tier-1/2, VRChat,
     and VRM, reconstructing gaze from glTF V-flip-safe packed ``[0, 1]`` ``AngeloEyeGaze`` UV1 and
     MikkTSpace signed tangents).

2. **Per-Light Iris Caustics & Tapetum Retro-Reflection (EEVEE + Cycles Parity)**
   - Shared ``Principled BSDF`` handles wet cornea coat (``Coat Weight = 1.0``, ``Coat IOR = 1.376``),
     ``Specular IOR Level = 0.0`` (preserving EEVEE's 3-bin closure budget with zero stochastic noise),
     and near-binary sclera subsurface scattering.
   - **EEVEE output** adds a ``ShaderNodeLightAccumulation`` pass for per-light refraction-folded
     concave iris caustics (``N_eff = normalize(F - (k/n) * s_hit / r_L)``) and per-light GGX
     retro-reflection eyeshine (``LightEvaluation(GLOSSY, Normal=Incoming)``), plus an optional
     ``RUNTIME_PREVIEW`` shader profile matching the exported engine shaders.
   - **Cycles output** adds pure-SVM ``ShaderNodeBsdfToon(DIFFUSE, Normal=N_eff)`` +
     ``ShaderNodeBsdfGlossy(GGX, Normal=Incoming)`` (zero OSL; identical across Metal, CUDA/OptiX,
     HIP, oneAPI, and CPU). Note: Cycles retro-reflection naturally also reflects environment IBL
     behind the camera, whereas EEVEE's ``LightAccumulation`` evaluates scene lights only.

3. **Procedural Iris, Round/Slit Pupils & Portrait Iris Binding**
   - Seamless procedural stroma fibers, collarette, Voronoi crypts, limbal ring, and radial sclera
     capillaries built without ``atan2`` seams.
   - Closed-form conjugate-vesica pupil boundary covering ``ROUND``, ``SLIT_V`` (feline/reptile),
     and ``SLIT_H`` (goat/ungulate) across 11 presets (``HUMAN_HAZEL``, ``HUMAN_BLUE``,
     ``HUMAN_BROWN``, ``HUMAN_GREEN``, ``HUMAN_AMBER``, ``ANIME``, ``FELINE``, ``CANINE``,
     ``REPTILE``, ``GOAT``, ``CYBER``).
   - ``SET_IRIS_IMAGE`` binds external Cartesian iris textures (including ``char_portrait_skin_bake``'s
     polar de-glared iris) while automatically attenuating procedural limbal darkening to prevent
     double-ringing.

4. **Parametric Eyeball Pairs, Non-Destructive Upgrades & Portable Fallbacks**
   - ``BUILD_PAIR`` builds ``Angelo_Eye_L`` / ``Angelo_Eye_R`` with smooth-max cornea+sclera profile,
     analytic split normals, continuous non-overlapping ``AngeloEye`` UV0, and baked ``AngeloEyeGaze``
     UV1 (geometry-mirrored R with positive scale).
   - ``DETECT`` / ``UPGRADE`` / ``RESTORE`` non-destructively add cornea UVs and materials onto
     single-mesh, dual-shell (GNM), slot-split, or separate eyeball setups while preserving user UV0
     and recording a full restore table.
   - ``BAKE_FALLBACK`` enables the ``Bake View`` override (forcing ``V := F`` during Cycles bake) on
     an isolated temporary single-material copy to bake front-view refracted Albedo, true concave
     ``N_eff`` tangent Normal, and per-region ORM (``AO=1``, iris/sclera roughness, ``Metallic=0``)
     maps onto a portable ``KHR_materials_clearcoat`` + ``KHR_materials_ior`` material for glTF 2.0,
     VRM, and VRChat Quest avatars.

5. **Clean-Room MIT Cross-Engine Runtime Shaders (``EXPORT_RUNTIME``)**
   - Exports deterministic SHA-256 verified MIT shaders across ``VRCHAT_BUILTIN`` (Unity 2022.3 Built-in
     ``ForwardBase`` + ``ForwardAdd`` + ``unity_SpecCube0`` IBL + SPS-I stereo + ``ShadowCaster`` +
     ``VRCFallback``), ``UNITY_URP`` (SRP-Batcher shared ``UnityPerMaterial`` CBUFFER across all 4 passes,
     ``UniversalForwardOnly``, ``LIGHT_LOOP_BEGIN/END``, ``GlossyEnvironmentReflection`` IBL),
     ``GODOT_4`` (glTF V-flip-safe view-space ``.gdshader`` with Cook-Torrance GGX & custom ``light()``),
     ``UE5`` (Eye Shading Model Custom HLSL with tangent-space ``OutIrisNormal`` & fully wired Editor Python
     Material builder), and ``THREE_TSL`` (WebGPURenderer view-space ``NodeMaterial`` + ``LightingModel``
     from ``three/tsl``) in ``DESKTOP`` and ``MOBILE`` tiers.

Verification
============

* Host contract, optics property sweep, emitter & UI tests:
  ``tests/python/angelo_agent/test_native_v400_cornea_eye.py``.
* Live Blender 5.3 mesh/upgrade/restore & EEVEE/Cycles calibration/render tests:
  ``tests/python/angelo_agent/test_blender_v400_cornea_eye_e2e.py``.
