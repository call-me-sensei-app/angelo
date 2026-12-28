.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

###########################################################
Modular Procedural Rig, Shot Sculpt & Live Cage Streaming
###########################################################

Angelo v4.0.0 adds a cross-platform (macOS, Windows, Linux) procedural rigging, layered skinning, direct surface
posing, per-shot sculpting, zero-mutation cached playback, multi-shot editorial sequence, and live deforming
base-cage streaming studio hosted inside **Animator Pack** (zero net-new floating cards) and exposed natively to
every built-in and external MCP agent via ``rig_anim_studio_ops``.

Capabilities
============

1. **Direct Geometry ('Selection-Less') Surface Posing** (``DIRECT_MESH_POSE`` + ``angelo.puppet_pose_modal``):
   Raycasts cached evaluated deformed character mesh(es) under the cursor (reading deform vertex weights directly
   from the evaluated mesh so Subsurf/Mirror modifiers pick accurately), highlights the active bone's surface region
   in 3D, bridges active IK controls or drives full-body Puppet IK / local 2-bone IK using grab-relative deltas, and
   twists the hit bone around its local axis with ``Shift+Drag`` (``D`` toggles Direct Surface mode inside Live Puppet
   Pose).
2. **Per-Shot Non-Destructive Shot Sculpt & Multi-Frame Sticky Pin Deformer Layers** (``SHOT_SCULPT_CAPTURE``,
   ``SHOT_SCULPT_RETIME``, ``SHOT_SCULPT_REMOVE``, ``STICKY_PIN_APPLY``):
   Converts posed corrective sculpts or world-space procedural brush strokes (``GRAB``, ``PUSH``, ``INFLATE``,
   ``SMOOTH``) back through Blender's native ``crazyspace_eval`` deformation pullback (supporting segmented B-Bones,
   Dual-Quaternion Preserve Volume, and stacked deformers) into rest-space relative Shape Keys and keyframes bounded
   feathered Blender 5.3 Action/Slot envelopes (``ease_in`` / ``ease_out``). Sticky Pin samples across
   ``[frame_start, frame_end]`` into crossfaded per-sample keys (with ``APPLY`` / ``RETIME`` / ``REMOVE``) so pinned
   patches hold across moving limbs without sliding.
3. **Modular Procedural Rig Blueprint & Non-Destructive Reference Layers** (``RIG_BLUEPRINT_BUILD``,
   ``RIG_BLUEPRINT_REBUILD``, ``RIG_REF_LAYER_ADD``, ``RIG_REF_LAYER_REMOVE``):
   Builds editable armatures from composable modules (``spine``, ``limb_arm``, ``limb_leg``, ``neck_head``,
   ``hand_fingers``, ``face_curves`` hooked NURBS facial guides, quadruped limbs, ``tail_chain``, ``ear_chain``,
   ``wing_chain``) with empirically calibrated untwisted IK poles, end-bone Copy Rotation, and C simple-expression
   drivers. Non-destructive Reference Layers stack joint offsets (propagating to descendants and IK controls), bone
   rolls, delete/rename ops, extra modules, and safe drivers in priority order while refusing to overwrite unowned
   bones on foreign rigs and preserving Blender 5.3 Action/Slot animation bindings.
4. **Hierarchical Layered Bone + Matrix-Curve Skinning & Global Deformers** (``SKIN_LAYER_SET``,
   ``SKIN_LAYER_COMPILE``, ``DEFORMER_APPLY``):
   Authors non-destructive skinning layers (``SET``/``REMOVE``/``TOGGLE``/``LIST``; ``REPLACE``, ``ADD``, ``SUBTRACT``,
   ``MULTIPLY``, ``MASK``, opacity, vertex-group mask, O(N) spatial-hash X-mirroring) combining explicit bone weights
   and vectorized UVN arc-length **matrix-curve** weights in one unified stack compiled to normalized Blender vertex
   groups (with configurable ``max_influences``). Includes rest-bound length-weighted **Delta Mush**
   (``CORRECTIVE_SMOOTH``), chunked global 3D **RBF** interpolation (Thin Plate / Multiquadric / Gaussian with
   adaptive constant/affine polynomial tail and Tikhonov regularization), and chunked smooth **Voronoi** spatial
   deformers (``APPLY`` / ``REMOVE``; ``control_pairs`` in mesh-local meters).
5. **Live Unreal Pre-Subsurf Deforming Base-Cage Streaming + Multi-Engine Cache Export** (``CAGE_STREAM_CONFIG``,
   ``CAGE_CACHE_EXPORT``):
   Evaluates object-local deformed character geometry *before* viewport ``SUBSURF`` modifiers, sends an ``AGCT`` v1
   topology handshake (exact Blender vertex indices, material slots, UVs, and arity-aware ``topo_crc``) followed by
   coalesced ``AGCD`` v1 binary vertex frames (24-byte LE header + ``12 * N`` float32 positions) over ``angelo-link/1``
   to Unreal ``AngeloLinkLive`` (which validates CRC/counts/finiteness and evaluates cached O(V) Loop subdivision
   stencils preserving UVs and Loop boundary weights at levels 0..3 without polluting Unreal's undo buffer). For
   Godot, Unity, Three.js, and offline pipelines, ``CAGE_CACHE_EXPORT`` streams coordinate-converted ``.agcd`` plus
   pre-Subsurf Alembic/USD cage sequences and a JSON manifest cleanly to disk.
6. **Zero-Mutation Playback Cache & Multi-Shot Sequence Viewer** (``PLAYBACK_CACHE_OP``, ``SEQUENCE_SHOT_OP``):
   Caches evaluated deformed vertices with shared triangle buffers, cached ``GPUBatch`` drawing, depsgraph staleness
   detection, and strict memory capping without ever mutating source mesh vertices or modifiers. Sequence shots
   organize multi-camera frame ranges, ``Takes`` activation (via ``takes_engine.apply_take``), ``AngeloShot:``
   Timeline Camera Markers, and muted editorial VSE reference strips (so F12 renders are never occluded).

Verification
============

* Host unit tests: ``tests/python/angelo_agent/test_native_v400_rig_anim_studio.py`` and ``test_native_unreal_link_live.py``.
* Native headless Blender 5.3.1 E2E suite: ``tests/python/angelo_agent/test_blender_v400_rig_anim_studio_e2e.py``.
