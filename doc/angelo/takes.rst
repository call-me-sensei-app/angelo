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
  to per-take suffixed output stems, writes an offline Director Take Review & A/B
  Comparison Sheet, and always restores the previously active take).

Switching from Take A to Take B always restores the Base snapshot first so
overrides never bleed across takes.

Take Review & A/B Comparison Sheet (v4.0.0)
-------------------------------------------

Batch rendering marked takes (with ``write_review=True``, on by default) atomically
writes two confined review artifacts beside the rendered images inside the output
folder across macOS, Windows, and Linux:

* ``takes_review.html`` — a self-contained, CSP-hardened offline HTML viewer with
  **Split Wipe** (draggable A/B slider), **Side by Side**, **Toggle A/B** blink,
  **Solo**, animation frame scrubbing, override diff badges, and a full contact sheet.
* ``takes_review.json`` — a machine-readable receipt (``angelo_takes_review_v1``)
  recording per-take SHA-256 digests, dimensions, luminance contrast checks
  (flagging low-contrast/blank renders), render timing, and pairwise A/B pixel-diff
  witnesses (``changed_pixels``, ``changed_pct``, ``mean_abs_diff``, ``max_abs_diff``,
  and identical-frame warnings).

Once generated, the **Takes & Overrides** card exposes a one-click **Open Review**
button, and ``scene_take_manage`` (``LIST``) surfaces ``last_review`` metadata for
agents.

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
