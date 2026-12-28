.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
..
.. SPDX-License-Identifier: GPL-2.0-or-later

Compact ``.blend`` & ``.angelo`` Scene Codec
********************************************

Angelo v4.0.0 lets artists and AI agents shrink scene files safely across **macOS, Windows, and Linux**
using two complementary formats—both built purely on Python, NumPy, Blender's bundled ``zstandard``, and Blender's
native image codecs with zero external binaries:

1. **Compact ``.blend`` (Stock-Blender-Compatible)**
   Writes plain ``.blend`` files that open directly in both Angelo and stock Blender with zero add-ons (minimum stock
   Blender version is reported in every receipt as ``min_blender_version``—Blender 5.0+ for Blender 5.x ``LargeBHead8``
   files, Blender 5.3+ when AVIF textures are used, Blender 3.0+ for legacy Zstd ``.blend`` files):

   * **Safe Defaults**: ``COMPACT_BLEND`` defaults to ``LOSSLESS`` (zero quality loss) and refuses to overwrite
     existing files or the open scene unless ``overwrite=True`` (or **Overwrite Existing Target** in the dialog).
   * **Presets**: ``ZSTD_SEEKABLE`` (4 MiB default seekable frames, capped at 15 MiB to stay inside Blender's 16 MiB
     seek cache for fast Link/Append), ``ZSTD_MAX`` (single-frame Zstd LDM clamped to ``windowLog=27`` / 128 MiB),
     ``LOSSLESS`` (recursive orphan purge, full-attribute Mesh/Image deduplication preserving weights/normals/GN
     attributes/UDIMs/fake-users, lossless ``CORNER`` → ``POINT`` promotion, pixel-exact verified WebP & 32-bit EXR-PIZ),
     ``PERCEPTUAL`` (opt-in: safe Non-Color ORM channel packing preserving Vector mapping & unused Alpha, lossless
     Normal/ORM/Displacement textures, WebP/AVIF albedo, 16-bit EXR ``DWAA`` HDRIs, origin-safe adaptive float32
     BitRound, texture-aware UV quantization, sparse sum-preserving weight quantization skipping locked groups, and
     LINEAR-only range-scaled F-curve cleanup that preserves Bezier handles & CONSTANT holds), and ``AGGRESSIVE``.
   * Non-destructive copy save by default (runs compaction inside a ``--disable-autoexec --offline-mode`` background
     worker, rebasing ``//`` relative paths cleanly to the destination directory).

2. **``.angelo`` Native Compact Format (Most Compact — Reversible, Bit-Exact SHA-256)**
   Preserves 100% of Blender's DNA data model (every modifier, Geometry Node, shader graph, rig, constraint, driver,
   and NLA strip) and defaults to **bit-exact** ``RAW`` encoding (zero scene changes, 100% SHA-256 bit-exact round-trip
   back to stock ``.blend``; opt-in ``PERCEPTUAL``/``AGGRESSIVE`` presets combine scene compaction with ``.angelo``
   for maximum shrinkage):

   * **Single-scene ``.angelo`` (``ANGELO01``)**: parses ``BHead`` + ``SDNA``, splits ``BHead`` headers and
     ``MDeformVert``/``MDeformWeight`` into 64-bit/32-bit columnar streams, XOR-encodes shape keys against ``Basis``,
     selects optimal per-block SoA stride-1/2/3/4 delta + 2/4/8-byte plane shuffling via 16-window sampling, and
     embeds a 32-byte SHA-256 checksum verified on every decode/open.
   * **Multi-scene ``.angelo`` Bundle (``ANGBDL01``) & Concurrent Workspace Directory**: packs an entire project or
     concurrent multi-worker folder of ``.blend``/``.angelo`` files (or linked libraries, remapping out-of-tree links
     without mutating libraries) into one ``ANGBDL01`` ``.angelo`` bundle, OR into a concurrent ``.angelo`` workspace
     directory (``angelo_bundle.json`` + independent nested ``.angelo`` files) where live edits to individual scenes
     are tracked as workspace drift and seamlessly picked up on repack. Unpacking restores a folder of stock ``.blend``
     files atomically with cross-platform case/Unicode collision checks and bounded decompression-bomb guards.
   * **Safe Working-Copy Edit & Save Back**: opening an ``.angelo`` unpacks a visible non-clashing working copy
     (e.g. ``hero.working.blend`` beside the source so ``//`` relative assets keep working), prompts before discarding
     unsaved changes, and surfaces **Save Back to .angelo** (with conflict detection and ``.bak`` backup).

3. **Zero-Blender Angelo Lite Converter CLI**
   Ships as ``scripts/angelo/angelo_convert.py`` and via ``angelo convert`` / ``angelo lite convert`` across macOS,
   Windows, and Linux (zero Blender startup, zero GPU, safe no-clobber by default with ``--force``):

   .. code-block:: sh

      angelo convert scene.blend scene.angelo
      angelo convert scene.angelo scene.blend
      angelo convert ./project_folder project.angelo --main shot_01.blend
      angelo convert project.angelo ./unpacked_blends
      angelo lite convert project.angelo ./concurrent_workspace.angelo --unpack-mode angelo-dir
      angelo lite convert verify project.angelo
      angelo convert inspect scene.blend --format text

UI & Agent Access
=================

* **Menus**: **File > Export > Compact .blend / .angelo Scene** (and **Save Back to .angelo** when editing an opened
  ``.angelo``), **File > Import > Open / Unpack .angelo Scene**, **View > Angelo > Inspect & Export**, and **F3**
  (**Save Compact .blend / .angelo**, **Open / Unpack .angelo Scene**, **Save Back to .angelo**, **Analyze .blend File Size**).
* **Floating Card**: Chat bar :menuselection:`+ --> Render --> Takes & Render Queue` (**Doctor** tab).
* **Agent Action**: ``angelo_scene_program`` operation ``blend_compact_ops`` with ``ANALYZE`` (instant in-memory
  profile + top named assets), ``COMPACT_BLEND``, ``ENCODE_ANGELO``, ``DECODE_ANGELO``, and ``VERIFY_ANGELO``.
