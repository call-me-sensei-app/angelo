.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

Light Mixer & Gobos
===================

Rebalance scene lighting interactively over Cycles Light Groups without re-rendering,
bake edits directly back into scene lights, and project clean procedural Gobo / IES
lighting patterns from any light.

Overview
--------

* **Automatic Light Groups**: splits every scene light and the World background into
  dedicated Cycles Light Groups while snapshotting baseline energy and color in
  ``scene["angelo_light_mixer_v1"]``.
* **Interactive Linear Mixing**: adjust per-group exposure stops (EV, linear gain
  ``2^ev``), RGBA color tint, **Solo**, and **Mute** over multi-pass outputs without
  re-rendering.
* **Push to Scene Lights & Reset**: bake the mixed exposure, tint, solo, and mute
  states directly back into live Blender light energies, colors, and World strength,
  or reset cleanly to recorded baselines.
* **8 Procedural Gobo / IES Projectors**: ``WINDOW_BLINDS``, ``LEAF_CANOPY``,
  ``WINDOW_GRID``, ``ARCH_WINDOW``, ``STRIP_SOFTBOX``, ``SPOT_FRESNEL``,
  ``CAUSTIC_RIPPLE``, and ``WALL_WASH_IES`` (analytical cosine-power photometric
  falloff) built as self-contained light shader node trees with zero external files.

User Interface
--------------

Open from the chat bar :menuselection:`+ --> Render --> Light Mixer & Gobos` or via
**F3** > **Light Mixer & Gobos** (``angelo.light_mixer_card``).

Operators & Staged Verbs
------------------------

* Operators: ``angelo.light_mixer_card``, ``angelo.light_mixer_setup``,
  ``angelo.light_mixer_push``, ``angelo.light_gobo_apply``.
* Staged verbs: ``light_mixer_adjust`` (scene-targeted) and ``light_gobo_ies``
  (light-object targeted), supporting ``PREVIEW``, atomic ``APPLY`` with Undo, and
  linked-scene refusal.
