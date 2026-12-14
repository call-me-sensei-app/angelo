.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

Custom Shelves & Guide
======================

Organize your favorite modeling, character, and lookdev operators onto
JSON-persisted Custom Shelves and an 8-slot Radial Pie Menu, and look up
standard 3D industry workflow concepts inside the built-in Workflow Migrator
Coach.

Security & Persistence
----------------------

* Stored as declarative JSON in ``custom_shelves.json`` inside Angelo's user
  state folder — zero arbitrary Python execution.
* Every shelf and pie entry is validated both on load/save and before execution
  against a closed allowlist of safe scene-editing and card-opening operators;
  grant, account, file, and script operators are always refused.

User Interface
--------------

* Open from the chat bar :menuselection:`+ --> Model --> Custom Shelves & Guide`
  or via **F3** > **Custom Shelves & Guide** (``angelo.shelves_migrator_card``).
* Open the radial pie menu directly via **F3** > **Open Custom Pie Menu**
  (``angelo.custom_pie_open`` / ``ANGELO_MT_custom_pie``).
