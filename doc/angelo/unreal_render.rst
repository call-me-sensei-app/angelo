.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

#######################
Unreal 5.9 render engine
#######################

Angelo 3.0 registers **Unreal 5.9** (``ANGELO_UNREAL``) as a first-class ``bpy.types.RenderEngine``
beside EEVEE and Cycles so artists can render interactive **Rendered** 3D viewports and **F12 / Render
Animation** outputs through a local Unreal Engine 5.9 ``-AgentEditor`` process
(``https://github.com/call-me-sensei-app/unreal-engine``).

.. contents::
   :local:

Licence and process boundary
============================

Angelo is GPLv3+ (own modules ``GPL-2.0-or-later``); Unreal Engine 5.9 is governed by Epic's Unreal Engine
EULA (Update 23, December 10, 2026). To keep both licences strictly compatible:

* Angelo contains **zero** Unreal Engine source code, headers, shaders, or binaries.
* Rendering runs strictly **out of process**: Angelo spawns the user's separately built or installed Unreal
  5.9 ``AgentEditor`` (or ``UnrealEditor``) executable and communicates over **stdin/stdout JSON-RPC 2.0
  pipes** (no network listener or open port) plus owner-only (``0700``) temporary scene/frame files.
* The helper script staged inside the temporary scratch Unreal host project
  (``scripts/addons_core/angelo_agent/unreal_plugin/AngeloRender/angelo_render_bridge.py``) is MIT-licensed
  and contains no Blender, Angelo GPL, or Epic Engine source code.

Modules
=======

==============================  ===========================================================================
Module                          Responsibility
==============================  ===========================================================================
``unreal_render_math.py``       Pure stdlib Blender→UE 5.9 coordinate, ``FRotator``, FOV, light, platform
                                binary discovery, RHI flags, and ``-AgentEditor`` argv builders.
``unreal_render_io.py``         Owner-only short scratch ``.uproject`` staging and worker-safe pure-Python
                                / NumPy PNG→linear float32 RGBA decoder (no ``bpy`` / ``imbuf``).
``unreal_render_session.py``    Warm ``-AgentEditor`` subprocess lifecycle, JSON-RPC 2.0 stdin/stdout
                                client (``AGENT_RPC:`` prefix), incremental sync hashing, clean teardown.
``unreal_render_scene.py``      Main-thread Blender scene/camera/light/world extraction, ``.glb`` export,
                                and ``imbuf`` linear decode for F12 renders.
``unreal_render_ui.py``         ``Scene.angelo_unreal_render`` settings, Properties > Render panel, and
                                Restart / Stop worker operators.
``unreal_render_engine.py``     ``ANGELO_RENDER_UNREAL(bpy.types.RenderEngine)`` for F12 and non-blocking
                                coalesced Rendered viewport drawing, plus ``load_pre`` teardown.
``unreal_plugin/AngeloRender``  MIT Unreal-side Python 3.11 bridge invoked via ``exec`` JSON command files.
==============================  ===========================================================================

Coordinate and camera calibration
=================================

Calibrated against Unreal Interchange ``.glb`` imports (:doc:`unreal_link`, "Scale and axes"):

* **Position:** Blender ``(x, y, z)`` metres maps to Unreal ``(x * 100, -y * 100, z * 100)`` centimetres.
* **Camera and directional/spot/area lights:** Blender local ``-Z`` forward, ``+X`` right, ``+Y`` up maps
  through Y-mirroring to Unreal local ``+X`` forward, ``+Y`` right, ``+Z`` up and decomposes into Unreal's
  ``FRotator(Pitch, Yaw, Roll)`` convention (including ``±90°`` gimbal-pole handling).
* **Horizontal FOV:** Extracted directly from the perspective projection matrix (``2 * atan(1 / P[0][0])``),
  with camera sensor-fit fallback, matching Unreal's ``ViewFOV``.

Platform discovery (macOS, Windows, Linux)
==========================================

``unreal_render_math.resolve_executable`` resolves the worker executable in priority order, always preferring
the lightweight trimmed ``AgentEditor`` binary over full ``UnrealEditor``:

1. Add-on Preferences ``unreal_executable_path`` (and ``unreal_project_path`` for a ``.uproject`` override),
   guarded by ``grant_guard.setting`` so untrusted ``.blend`` files can never choose a binary or project.
2. Environment variables ``ANGELO_UNREAL_EDITOR``, ``ANGELO_UNREAL_RENDER_BIN``, or ``ANGELO_UNREAL_ROOT``
   (plus ``ANGELO_UNREAL_PROJECT`` for a project override).
3. Platform default install locations:

   * **macOS (Metal):** ``~/CascadeProjects/unreal-engine``, ``~/unreal-engine``, ``~/UnrealEngine*``,
     ``/Users/Shared/Epic Games/UE_5.9*``, ``/Users/Shared/Epic Games/UE_5.*``, ``/Applications/Unreal*``.
   * **Windows (Direct3D 12):** ``%USERPROFILE%/CascadeProjects/unreal-engine``,
     ``%USERPROFILE%/unreal-engine``, ``%ProgramFiles%/Epic Games/UE_5.9*``,
     ``%ProgramFiles%/Epic Games/UE_5.*``, ``%LOCALAPPDATA%/UnrealEngine*``, ``C:/UnrealEngine*``.
   * **Linux (Vulkan):** ``~/CascadeProjects/unreal-engine``, ``~/unreal-engine``, ``~/UnrealEngine*``,
     ``~/Linux_Unreal_Engine_*``, ``/opt/UnrealEngine*``, ``/opt/unreal-engine*``.

Launch and JSON-RPC 2.0 contract
================================

The staged scratch ``DefaultEngine.ini`` enables Lumen GI/Reflections, Mesh Distance Fields, Virtual Shadow
Maps, and ``+D3D12TargetedShaderFormats=PCD3D_SM6`` (so Windows D3D12 runs at Feature Level **SM6** alongside
macOS ``SF_METAL_SM6`` and Linux ``SF_VULKAN_SM6`` instead of falling back to SM5). First-boot cold shader
compilation timeout defaults to ``600 s`` and can be overridden via ``ANGELO_UNREAL_READY_TIMEOUT``.

Workers launch with ``shell=False`` (``CREATE_NO_WINDOW`` on Windows, ``start_new_session=True`` on POSIX):

.. code-block:: text

   <AgentEditor|UnrealEditor> <scratch.uproject>
     -AgentEditor -RenderOffScreen -NoSound
     -AgentEditorCLI -AgentEditorResponsePrefix=AGENT_RPC: -AgentEditorQuitOnEof
     -AgentEditorPreset=import,python
     -ResX=<W> -ResY=<H> -AgentEditorIdleHz=15
     [-AgentEditorLowMem -AgentEditorTexturePoolMB=<N>]
     [-d3d12 | -Vulkan | -metal]
     [-LocalDataCachePath=<short_ddc_dir>]
     -unattended -nop4 -nosplash

Incremental sync minimizes work per frame:

* **Camera-only changes** invoke only ``set_camera`` and ``capture`` (no export or re-import).
* **Transform, light, or world changes** write ``scene_state.json`` and run ``sync_delta`` via ``exec``.
* **Mesh or material changes** export ``scene.glb`` on Blender's main thread and run ``sync_scene``.

Validation boundaries
=====================

* **Host suite** (``test_native_unreal_render.py``): verifies coordinate/rotator/FOV/light math (including
  random quaternion round-trips and gimbal poles), macOS/Windows/Linux executable discovery and launch args,
  pure-Python PNG linear decoding, MIT bridge behaviour on a stand-in ``unreal`` module, and live JSON-RPC
  2.0 session sync/capture/teardown against a real subprocess stand-in implementing the ``-AgentEditor``
  protocol.
* **Compiled Blender suite** (``test_blender_unreal_render.py``): runs inside the compiled Angelo binary,
  verifying ``ANGELO_UNREAL`` registration, switcher discovery, ``angelo.render_engine_set``, and a real
  ``bpy.ops.render.render()`` F12 pass writing linear pixels into ``Render Result`` from a stand-in
  ``-AgentEditor`` subprocess.
* **Live GPU end-to-end verification (macOS, Windows, Linux):** verified inside compiled Angelo against
  trimmed ``AgentEditor`` binaries built from ``call-me-sensei-app/unreal-engine`` (``agentic-headless-editor``
  with ``UE_AGENT_EDITOR_UNIQUE_BUILD=1`` and
  ``UE_AGENT_EDITOR_EXTRA_PLUGINS="Interchange,InterchangeEditor,InterchangeAssets,PythonScriptPlugin,ContentBrowserFileDataSource,EditorScriptingUtilities"``)
  across macOS Apple Silicon (Metal ``METAL_SM6`` + live GUI 3D Viewport Rendered-mode draw), Windows x64
  NVIDIA Tesla T4 (Direct3D 12 ``PCD3D_SM6``), and Linux x64 NVIDIA Tesla T4 (Vulkan ``SF_VULKAN_SM6``).
