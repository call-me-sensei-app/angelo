.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

Takes & Overrides
=================

Manage multiple non-destructive scene variations in a single ``.blend`` file
without duplicating scenes or losing base settings.

Overview
--------

Each take stores an explicit set of overrides layered cleanly over a captured
**Base** snapshot stored in ``scene["angelo_takes_v1"]``:

* **Active camera** (switch hero, close-up, and turntable angles per take).
* **World lighting & color** (Background node strength and RGBA tint).
* **Color management** (AgX None, AgX Punchy, AgX High Contrast, Standard).
* **Collection visibility** (hide selected collections in both viewport and render).
* **Material overrides** (assign an existing material or a neutral matte
  ``CLAY_OVERRIDE`` lookdev material to selected targets or all scene meshes).
* **Frame range & render preset** (``frame_start``, ``frame_end``, Cycles / EEVEE
  engine switch, and sample count).
* **Batch Render Marked Takes** (sequentially activates every marked take, renders
  to per-take suffixed output stems, and always restores the previously active take).

Switching from Take A to Take B always restores the Base snapshot first so
overrides never bleed across takes.

User Interface
--------------

Open from the chat bar :menuselection:`+ --> Render --> Takes & Overrides` or via
**F3** > **Takes & Overrides** (``angelo.takes_card``).

Operators
---------

* ``angelo.takes_card`` — opens the non-modal Takes & Overrides corner card.
* ``angelo.take_manage`` — Undoable take creation, capture, activation, marking,
  deletion, and Base restoration.
* ``angelo.take_batch_render`` — batch renders all marked takes sequentially and
  restores the prior active take on completion or error.

Staged Native Program Verb
--------------------------

``scene_take_manage`` targets the bound scene handle (auto-bound when omitted)
with actions ``CREATE``, ``UPDATE``, ``ACTIVATE``, ``DELETE``, ``LIST``,
``MARK``, ``CAPTURE_CURRENT``, and ``RESTORE_BASE``. Supports ``PREVIEW`` with
zero live mutations, atomic ``APPLY`` with Blender Undo rollback, and linked-scene
refusal.
