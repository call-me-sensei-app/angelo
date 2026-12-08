.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Shape Key Toolkit
=================

Non-modal 3D-view corner card for inspecting, syncing, cleaning, sorting, batching and saving/loading mesh shape keys.
Open from chat bar :menuselection:`+ --> Rig --> Shape Key Toolkit` or **F3** > **Shape Key Toolkit**
(``angelo.shape_key_card``).

Sections and operators
----------------------

* **Active mesh summary**: Live count of shape keys, category summary (ARKit, Viseme, Corrective, Custom), and driven
  and locked counts.
* **Body-to-Target Sync**: Syncs matching shape keys from the active source mesh onto all other selected target meshes
  in ``Link Drivers``, ``Copy Values`` or ``Unlink`` mode via ``bpy.ops.angelo.shape_key_sync``.
* **Cleanup & Organize**: Toggles for ``Empty keys``, ``Duplicates`` and ``Broken drivers``; read-only ``Preview
  Cleanup`` showing exact removable vs protected counts; ``Apply Cleanup`` via ``bpy.ops.angelo.shape_key_cleanup``; and
  ``Sort by Category`` via ``bpy.ops.angelo.shape_key_sort``.
* **Batch & Presets**: ``Zero All`` via ``bpy.ops.angelo.shape_key_batch``, ``Save Preset…`` via
  ``bpy.ops.angelo.shape_key_preset_save``, and ``Load Preset…`` via ``bpy.ops.angelo.shape_key_preset_load``.
