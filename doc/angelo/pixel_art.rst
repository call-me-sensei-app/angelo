.. SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
.. SPDX-License-Identifier: GPL-2.0-or-later

#########
Pixel Art
#########

Pixel art painted on a 3D model with even texel density per UV island, a limited palette, a pencil that
paints whole texels, nearest-texel display and an export for sprite tools and engines (Angelo 2.3.0). Blender 5.3 can do
each part by hand (Closest interpolation, manual UV scaling, and its Paint and Erase Pixel Art brushes: hard,
non-antialiased brushes sized in screen pixels) but nothing keeps texels even across faces, snaps a brush to whole
texels or limits a texture to a palette; the Pixel Pencil sits beside those brushes. Angelo has no paint layer stack: pixel art paints one image
texture per object through Blender's own image and Texture Paint mode. Written from public behaviour only.

Set up: ``angelo.pixel_art``
============================

``pixel_art.setup(obj, spec)`` starts in Object Mode on a local, editable mesh. Make shared mesh data single-user
first. The setup works on a private layout mesh, then publishes a new UV map, texture, material and palette.
If any part fails, including the final read-back, the operation restores the target's prior state.

1. **UV layout.** UV Layout (:doc:`uv_layout`) runs on the private mesh at the requested density. It uses the Fast
   box packer, zero mip levels and rotation. Choose ``SMART`` (default), ``SEAMS``, or ``KEEP`` to copy the active
   UVs. The smallest power-of-two side from 16 to 4096 is estimated at 45% fill, and grows up to that cap if a chart
   is too wide or the layout needs another tile. A refused layout rolls back its unwrap, so the retry uses the
   requested method again. An unwrap (``SMART`` or ``SEAMS``, never the person's ``KEEP`` UVs) can fold a few faces
   of a curved chart over others. After a pack sets every island apart, the faces still overlapping (the analysis
   the final check reads) are unwrapped again, angle based, as patches; a pack at the same size sets them apart and
   the check runs again. Only faces still folded after that become islands of their own. The unfold selects only the
   folded faces directly on the private mesh without changing the scene's selection mode, with every unwrap option
   given (none read from the scene). A too-wide pack starts the unwrap and
   this unfold again at the next size, without the seams an earlier pass added. The scene's ToolSettings are kept
   across the whole layout, on success and refusal: the RNA values and those Blender's unwrap, Smart UV Project and
   Pack Islands remember without RNA (method, margin, iterations, weights, flags; read and put back through
   ``_bpy._angelo_uv_inspect.unwrap_settings``/``set_unwrap_settings``). UV Layout keeps them the same way.
   Make takes the first available ``PixelArt`` name, including numbered names, checking
   all mesh attributes. Earlier maps and other attributes keep their names and contents.
2. **The texel grid.** ``ISLANDS`` (default) moves each island by at most half a texel per axis. It puts the
   island's minimum U and V on the grid if any triangle then covers a texel centre. Otherwise it moves the packed
   island so the centroid of its largest UV triangle lands on the nearest texel centre. Each island must cover a
   centre of its own. ``CORNERS`` snaps each UV to the nearest grid corner and can stretch or collapse a face.
   ``NONE`` keeps the packed coordinates. Make and Check report ``islands_without_texel``, the number of base
   mesh UV islands that cover no texel centre. Before baking, Make requires in-bounds UVs with positive surface
   faces still having UV area in every triangle the renderer draws, and those triangles all wound one way (a face
   drawn folded in UV counts as collapsed), no overlapping or stacked charts, and coverage at texel centres.
   The overlap test counts overlap no deeper than ``1e-6`` times the UV extent (with a minimum extent of 1 and
   an allowance for float32 UV rounding) as touching. A sliver of overlap between centres can therefore pass.
3. **Look and palette.** ``LOOK`` (default) bakes the evaluated look (:ref:`pixel-art-look`).
   ``BLANK`` fills the texture with the first palette colour, or mid grey. ``colours`` (2–256, default 32) sets
   the maximum size of the automatic palette. Supply ``palette`` as six-digit hex colours separated by whitespace,
   commas or semicolons, or ``from_palette`` as a Blender palette name. Each baked texel takes its nearest palette
   colour, and a two-texel gutter copies nearby palette texels. The remaining space stays transparent.
4. **Publication.** The new UV map becomes active for editing and rendering. The image is packed and the mesh's
   material is replaced with one showing it through that map, sampled at **Closest**. ``LIT`` uses a matte
   Principled BSDF and ``FLAT`` uses emission. In both, the image's alpha lets erased texels show through.
   ``FLAT`` shows the palette's exact colours through the **Standard** view transform; AgX and Filmic reshape every
   emission colour, so Pixel Art reports the scene's ``view_transform`` in its receipt and never changes the person's
   colour management. The person's materials the new one replaces, and their previous palette, are kept in the file
   (``_angelo_pixel_art_kept_materials`` / ``_angelo_pixel_art_kept_palettes`` scene properties) when they would
   otherwise have no user left, so an ordinary save never drops them.
   The image node stays active for Texture Paint and Solid mode's Texture colour.
5. **Paint and history.** Make binds the new canvas and palette in Image mode with Closest interpolation.
   If replacing the previous palette would remove its last user, the scene keeps a reference to it. Undo and Redo
   of Make restore the mode, interpolation, canvas and palette on their respective sides of the operation.
   A short scene record follows Blender's memfile history and the addon rebinds the restored IDs when Make is crossed.

Density
-------

Density is the texture size times the square root of UV area over surface area, aggregated per island.
UV Layout's density groups faces that meet at a shared mesh vertex with the same UV coordinate. The native packer
and overlap checker operate on their own UV edge connectivity. Layout and the base density facts use the base
mesh at the object's world scale, including nonuniform scale, measured in Blender units. The UI's metre and
centimetre labels assume one Blender unit per metre. Changing Scene Unit Scale does not change the calculation.
Island density specifies average area per texel. Directional stretch, face-to-face differences within an island,
and density on a posed shape key or modifier output can differ. For an evaluated surface the verifier also reports
its face-density range separately.

By hand
=======

Chat bar :menuselection:`+ --> Model --> Pixel Art`, or F3 > **Pixel Art**, opens the Pixel Art card
(``pixel_art_card``, Angelo's card kit) over the 3D view on the active mesh. Composing, the card takes the view's input
and stands centred, or beside the mesh when there is room for that (``card_keep_clear.place_beside``):

* **Pixel size**: how big one pixel is on the model, coarse to fine (12.5, 6.2, 3.1, 1.6 or 0.8 cm: 8, 16, 32, 64 or
  128 pixels per metre), with what that means ("32 pixels per metre: one pixel is 3.1 cm on the model"). The word
  texel appears only in the operator's tooltip, which explains it.
* **Palette**: **Automatic from the Current Look** (built from the baked look) or any palette of the file with
  colours. **Colors** (4, 8, 16, 32 or 64) is greyed while a palette is chosen: the palette brings its own.
* **Start from** (Current Look, Blank), **Shading** (Lit, Flat), and behind the **UVs** disclosure **Unwrap** (Smart
  Project, From Seams, Keep UVs) and **Snap** (Islands, Every Corner, None): choices and list entries in Title Case,
  headings and captions in sentence case (the UI house rule).
* **Start Painting** (on): Texture Paint with the Pixel Pencil once it is made. **Make Pixel Art** (Return) runs the
  set-up as one Undo step ("Pixel Art"), Start Painting's switch to Texture Paint included, so Undo and Redo take
  and bring back both; **Cancel**, the close button or Escape leave everything as it was. Escape
  with a list open closes the list first.

A refusal stays on the card in the interface's language. A successful result moves to the corner that clears
Angelo's overlays and covers the least of the mesh (:ref:`ui-kit-object-cards`). It shows the texture at nearest
sampling, cropped to its painted texels, plus its size, density and up to 64 swatches. **Export…** opens the save
browser bound to the result's object and image identities. **Paint** starts the Pixel Pencil. **Done** closes
the card.

The compact result places the texture beside the facts and swatches when there is room, and stacks them when
the available width is smaller. The card keeps the interface's Resolution Scale and can use a roomier host.
A tall result scrolls below its heading, and its preview moves and clips with the rest of the content. When the
card would cover too much of the mesh it opens folded. The preview shares the open card's fade and stays upright
in right-to-left layouts (see ``card_fold``). The agent's ``pixel_art`` operation runs the set-up
operator with EXEC_DEFAULT.

Palettes
--------

``pixel_art_math.palette`` measures colour in OKLab (Björn Ottosson, 2020), where distance follows how different two
colours look. With no more distinct colours than asked, it keeps them all. Otherwise it runs weighted k-means over the
distinct colours, seeded farthest first (each next seed the colour least like every seed so far, weighted by the square
root of its texel count), so a small accent (an eye, a gem) keeps a colour of its own beside large areas
(``test_native_pixel_art`` checks three accents of 0.2% of the texels). Each palette colour is then the most common
real colour of its cluster, a colour the texture has rather than an average none carries, as whole bytes so a painted
texel reads back exactly. The seed and ordering rules are deterministic. Distance calculations run in blocks of at most 4M entries.
Blender Palette RNA stores swatches in the file's scene-linear working space. Setup and the Pixel Pencil use
Blender's colour management to convert swatches and picked colours. The texture and fixed hex palette store
sRGB bytes. Float pixel operations derive the working-space-to-linear-Rec.709 matrix from Blender once per
operation, then apply it and the sRGB transfer in NumPy bands.

.. _pixel-art-look:

The look
========

``pixel_art_bake.bake_colour`` freezes a checked copy of the evaluated viewport mesh, with the named layout UV
present in its corner data. It checks render material selection for modifier stacks and refuses visibility or
material differences that would change the bake. A modifier that replaces the published material or strips the
UV makes setup refuse. The layout still measures the base mesh.

Bake Maps follows the Cycles surface shader, including groups, and builds two Emit passes for the supported base
colour and emission inputs. This keeps the base colour of metallic Principled materials and the emission inside
groups. Unsupported reachable shader operations receive a refusal, including Shader to RGB and renderer-dependent
inputs the bake mesh cannot reproduce. A look Cycles can see through (a Transparent or Holdout closure, or a
Principled Alpha that is linked or below one, reachable from the output; decided by what is reachable, since a
colour into a factor converts by luminance in Cycles) gets a third pass of Bake Maps' alpha channel: each texel is
then whole (opacity at least one half) or cut out, as pixel art is, the gutter copies each texel's alpha with its
colour, and the automatic palette comes from the shown texels. The alpha follows Cycles: one minus the average of
the transparency (a Transparent BSDF passes its Color, so a dark tint is nearly solid), and a constant colour that
reaches a float input inside a group converts by the working space's luminance, as Cycles converts it, never by its
red channel. A look with no covered texel at least half opaque ("transparent everywhere") is refused before Make
changes anything. The passes run at eight CPU samples with independent sampling settings.
They must finish with matching, nonempty coverage. The result combines them in the file's linear working space,
then converts and clips to sRGB before quantization.

Bake Maps prepares the private materials and scratch images for every pass (see :doc:`long_jobs`, Texture sets).
Blender's bake checks the prepared material IDs and the single allowed destination image ID in its evaluated
graph before writing. Its target map is on a private mesh without further modifiers. The old UVs remain available
to the source shader. The bake restores the scene's settings and pre-existing bake status, and the private
materials, nodes and images are removed after use.

The Pixel Pencil
================

The **Pixel Pencil** tool (Texture Paint mode, and the Image Editor's paint mode) runs ``angelo.pixel_paint`` on each
left-button press. Ctrl picks a colour. Shift and the other modifiers use the selected mode. The tool settings hold
**Mode** (Pencil, Erase, Fill, Pick), **Size** (1-64 texels), **Round Tip**, **Pixel Perfect**, the palette and
**Export Pixel Art Texture**.

* **What it paints.** Texture Paint uses its canvas (Image mode) or the active material's paint slot, through the
  active UV map (the slot's own map in Material mode). The Image Editor uses its displayed image. The Pencil
  converts the active palette swatch or brush colour to sRGB for the writer. Pick converts the sampled sRGB back
  to the file's linear working space.
* **Where.** A 3D sample casts against the active object's evaluated mesh alone. An object in front can hide the
  surface from view while the Pencil still reaches it. The Pencil caches one BVH, triangle UVs and island IDs
  for the last paint target in each of the two most recently sampled scene and view-layer pairs. The surface uses
  the mesh and transform from that pair's evaluation. A mesh geometry or object transform update drops its
  view's entry. An object-level geometry update, such as a modifier change at a new frame or a stroke's image
  update, asks the next sample to compare a fingerprint of the evaluated arrays and rebuild the BVH only when
  they differ. File load and Undo clear the cache. The hit's UV wraps into a single image in 3D.
  In the Image Editor a single image uses the half-open range ``[0, 1)`` on both axes. Turn on **Display Repeated**
  to paint, fill or pick from a repeated copy. A UDIM hit uses the dimensions of the tile under the pointer.
* **The cursor** (``pixel_art_cursor``): while the tool is active, each pointer move (``angelo.pixel_hover`` on the
  tool's MOUSEMOVE, passing the event on) outlines the texels a click would paint. In 3D the outline's texel corners
  are placed on the hit triangle's plane through its UV-to-surface map, so the square lies on the model, at the
  texel's real size and angle; in the Image Editor they are image coordinates. Fill and Pick outline one texel.
* **Whole texels.** The cursor and Pencil use the same ``Size`` x ``Size`` block nearest the hit (``footprint``),
  clipped at the tile edge. Round Tip keeps the texels of that block whose centres lie in its circle. Samples about
  2 screen pixels apart are joined by an 8-connected line when they are up to 8 texels apart in the same tile or
  repeat cell and, in 3D, on the same UV island. Faces connect across a mesh edge when the UVs agree at both ends.
  Joined footprints carry the hit positions' fractional texel offsets.
* **Erase** paints the same texels transparent (alpha 0), which the set-up material shows as holes.
* **Pixel Perfect** (size 1) puts a corner texel between two diagonal neighbours back to its pre-stroke colour.
  Each disconnected segment starts fresh corner tracking. Earlier passes on the same tile keep their texels.
* **Fill** floods the texels of exactly the clicked texel's colour that touch it (4-connected) in the texture, so it
  can run into another island that touches in UV space. **Pick** (or Ctrl-click) makes the clicked texel's
  colour the painted one: the palette's entry of that colour, added when it has none.
* **Undo and redraw.** Before opening Undo, the Pencil checks that the writer can read the canvas tile under the
  pointer. Missing files and tiles, Viewer images including Render Result, and float buffers with an unsupported
  channel count get a report. Writes go through ``_bpy._angelo_texels``. Release and cancellation close the stroke
  and leave its paint in one native Undo step when an Undo stack exists. Guarded Angelo work waits while that native
  stroke is open. Blender's image Undo captures the original 64 × 64 texel tiles before the writer changes them
  (``ED_imapaint_dirty_region``). The writer marks the
  written rectangle for the GPU (``IMB_partial_update_mark_region``). The writer takes display (sRGB) colours.
  An sRGB byte buffer stores those values at byte precision. Other byte colour spaces and premultiplied scene-linear
  float buffers receive converted values. A build without the module says so and paints nothing.

The writer exposes ``begin(image, space)``, ``paint(image, tile, texels, colour)``, ``restore``, ``fill(...,
diagonal, mask)``, ``read``, ``read_pixels(image, buffer)``, ``end(image=None)`` and ``is_open``. ``read`` samples
one texel. ``read_pixels`` fills a contiguous float32 RGBA array in bottom-to-top row order with the same colour
conversion. Both reads run on Blender's main thread. One stroke is open at a time on a file, generated
or tiled image. Without an Undo stack, as in ordinary background Blender, ``begin`` returns false and writes run
without Undo. With a stack, ``begin`` requires a new image Undo step. A file replacement or the loss of that pending
step expires the stroke. Writes resolve the canvas by session ID in the stroke's document and compare the caller's
image pointer with the resolved canvas. If that canvas was deleted or its source revision changed, for example on
reload, the next writer check discards the pending step and frees the tile snapshots without reading the canvas.
``is_open()`` returns false for an expired stroke, writes raise ``ValueError``, and ``end`` adds no Undo step.

Any Undo push can claim a pending image step, also after other code removed or reloaded the canvas and before the
writer checks it again. Blender's image Undo then drops every tile whose image is gone (its session ID no longer
names that image), whose source revision changed (a reload, even if a fresh buffer reuses the old address), whose
buffer is no longer cached in memory, or whose dimensions or byte/float format changed, instead of reading the freed
image or mismatched buffer (``image_undo.cc``, ``ptile_is_live``); this protects Blender's own paint stroke the same
way. Known limits: (1) as with stock Blender paint, an unrelated generic Undo push while a stroke is pending claims
that pending ``IMAGE`` step (keeping its ``Pixel Pencil`` label) rather than pushing a separate MemFile step
(subsequent pushes own their own steps normally); (2) changing a generated canvas's fill colour
(``rna_Image_generated_update``) frees its cache through ``IMA_SIGNAL_FREE`` without advancing
``angelo_source_revision``—if the canvas is reacquired before Undo encode and the allocator reuses the freed ``ImBuf``
address at the same dimensions and byte/float format, ``ptile_is_live`` cannot distinguish the replacement buffer and
the stale tile can still pass; and (3) stock Blender paint's Cancel, Anchored, and Drag Dot stroke modes restore tiles
through the runtime restore path (``ED_image_undo_restore`` / ``ptile_restore_runtime_map``), which bypasses the
encode-time ``ptile_is_live`` guard. When focus leaves the window mid-drag, whose button release may then never arrive,
the stroke ends there (``WINDOW_DEACTIVATE``) instead of painting on pointer moves until the next click.

Coordinates accept a C-contiguous native-endian int32 buffer or a sequence of two-element sequences.
The confinement guard refuses stroke creation, closure and writes while an agent script runs
(:doc:`script_confinement`). Scripts paint through ``Image.pixels``.

Fill finds horizontal runs in the seed's exact colour using a visited bitmap, with four- or eight-connected
neighbours and an optional mask. It captures Undo tiles in the result's bounding rectangle once, then writes the
selected texels. Search storage uses two bitmaps and at most one 64-bit index per word of the pending bitmap.
The scratch allocation is bounded by 24 bytes per group of up to 64 texels, or 6 MiB at 4096² and 24 MiB at 8192²,
plus fixed bookkeeping. The image pixels, caller's mask and Blender's Undo tiles are separate allocations.
The binding converts C++ exceptions to Python errors, including ``std::bad_alloc`` from standard containers to
``MemoryError``. Blender's ``MEM_*`` allocations can return null instead. The writer checks its fill scratch
allocations and raises ``MemoryError`` before it captures tiles or writes pixels if one fails.

Export
======

**Export Pixel Art Texture** (``angelo.pixel_art_export``; File > Export and the tool settings) saves the object's
pixel texture as PNG with every texel ``scale`` x ``scale`` pixels (1-32, nearest), and with **Palette File** the
colours the texture uses as a GIMP ``.gpl`` palette, which Aseprite, Krita and GIMP read. The painted image is never
changed (``pixel_art_export``).

- **Where.** In the save browser the PNG is the person's pick. The operator refuses agent scripts and asks the
  native writable check for the PNG. A trusted direct call can also use a writable path under the rules in
  :doc:`script_confinement`. The derived palette is ``<stem>.gpl`` in the same directory. The browser names an
  existing palette of the person's and **Replace Palette File** approves that file in this run. A change to the
  destination or the file clears the tick. The shared rule (``sibling_files``) refuses folders and symbolic links.
  Pixel Art Export also refuses a PNG or palette with more than one hard link, including after confirmation.
  It names the affected file before creating any output or temporary copy. The browser also shows the
  reason for a hard-linked palette. Browser confirmations and Angelo's remembered palette ownership compare
  observed filesystem metadata (identity, mode, link count, size, modification time, and change or creation
  time) rather than file contents; an in-place edit that preserves all observed metadata can leave an existing
  browser confirmation valid or suppress re-confirmation for a previously created palette on a later export in
  the same process. A missing PNG is staged in a same-directory temporary and published without overwriting a
  file that arrived meanwhile (atomically via a hard link on POSIX filesystems that support hard links or a
  non-replacing rename on Windows; POSIX mounts without hard links fall back to checking absence before replacing
  and carry a narrow second-actor window); a missing palette is created exclusively in the observed folder and
  filled through the descriptor that created it.
- **Source and size.** An export can carry the mesh and image session IDs from the result card. The operator
  resolves them on opening and confirming the browser and refuses a missing or reassigned texture. When both IDs
  are zero it uses the active object's texture. The source needs readable RGBA pixels and is limited to 8192 texels
  per side and 16,777,216 texels in total. The native bulk read takes at most 256 MiB of Python float storage.
  Quantization and PNG encoding work in bands, and a 24-bit color table and packed color keys bound the palette scan.
  The browser clamps Scale to fit the 16384-pixel output side. Export, Check and Pencil Pick share the same read.
  Float textures are unpremultiplied and converted from the file's working space to sRGB. Byte textures convert
  from their own colour space to sRGB. Data textures bypass colour conversion.
- **Publication.** Every PNG (whether new or replacing an existing file) and every replacement palette is staged
  in a same-directory temporary and published sequentially once both files are complete; a missing palette is
  created exclusively and filled through its descriptor. For a paired export over an existing PNG, Angelo streams a
  before-image backup of the prior PNG (through a delete-sharing read verified against the observed stamp) into a
  same-directory temporary before publishing either file, and verifies the published PNG before publishing the
  palette. If encoding or publication of either file fails, Angelo rolls back the pair: a published PNG that
  replaced an existing file is atomically restored from the backup (preserving prior native ownership status), a
  published brand-new PNG is removed, and unfinished temporaries and a newly created palette are removed. Rollback
  verifies the published PNG's witness just before acting so a second actor's intervening edit at the PNG's name is
  never overwritten or deleted; if restoring or cleaning up a file fails, the backup temporary is kept on disk and
  the operator reports every affected file. On success, removing the backup temporary is non-fatal and reports a
  warning naming any leftover temporary. Known limits: on POSIX, if hard-linking the staged PNG
  to its final name succeeds but removing the temporary ``.part`` file fails, the export reports a PNG save
  failure while both names remain on disk (giving the PNG two hard links), so the next export refuses that PNG
  until the leftover ``.part`` file is removed. On removable-media filesystems such as FAT32 or exFAT, a rename
  that changes the file identifier can cause post-publication verification of the PNG to refuse the pair or prevent
  the newly written palette from matching its native ownership record, so the next export can ask for confirmation
  again; on POSIX mounts without hard links, publishing a new PNG falls back to checking absence before replacing
  and carries a narrow second-actor window. Each replacement, cleanup, and native ownership registration checks
  the entry it acts on just before acting by its path; another process that changes that name in the moment
  between the check and the operation (a second actor) can still have its entry replaced or removed, or — if a
  ``.part`` temporary is replaced between its first verification and ownership registration — leave the guard's
  descriptor pin on the replacement outside Pixel Art's reaper while the next check cancels the export. A single
  export never races itself.

Models keep their texels crisp in engines: the glTF exporter writes Closest as a NEAREST sampler.

The agent
=========

Until the shared runner lands (:doc:`wrapped_ops`), the agent runs ``bpy.ops.angelo.pixel_art`` from
``angelo_execute_python``. The individual RNA properties validate their numeric ranges in the operator.
Use ``spec_json=json.dumps(spec)`` to validate the exact JSON types and numbers before per-property RNA conversion.
Check the operator result and parse ``bpy.context.window_manager.angelo_pixel_art_receipt``. Make and
``angelo.pixel_art_check`` replace that unsaved receipt with their own ``operation``, ``run_id``, ``status``
and target object and mesh session UIDs. On refusal it holds the English reason. A finished Make also names
the image and its session UID.

* **Facts** (``pixel_art.facts``). The verifier follows the materials used by the evaluated faces back from their
  Cycles and EEVEE surface outputs. It supports a shared image and UV route through a textured Principled or
  Emission shader, including the Flat setup's alpha mix, simple group connections and reroutes. A named UV map
  or Blender's default render UV determines the texels measured. It counts opaque texels sampled at triangle
  texel centres, excluding off-surface pixels and the unsampled gutter. The facts include the image, UV map,
  texture size, sampler, covered and painted texels, sampled colours, UV defects, base and visible density.
* **Checks** (``pixel_art_ops.checks_from_facts``). They require a visible texture, nearest sampling, valid UVs
  and opaque sampled texels. Base island density is checked near the target (5%, or 25% for a corner snap).
  Face density separately reports stretch. The low and high density values use surface-weighted 1st and 99th
  percentiles. A fixed palette check uses exact membership with the setup parser.
* **Declaration.** ``pixel_art_ops.WRAPPED_OPS`` declares ``pixel_art`` for the shared pattern, with
  ``density``, ``colours``, ``palette``, ``unwrap``, ``snap``, ``source`` and ``shading``. The operation
  updates the mesh, material assignment and scene paint settings, and publishes one image, material and palette.

Cost
====

``tests/python/angelo_agent/bench_pixel_art.py`` records the triangle and material slot counts, texture size, each
wall-time sample, the median and p95, and cumulative process peak RSS where available. Its optional ``--matrix``
varies texture area, palette size and mesh connectivity. It includes a 4096² alpha-mask quad and a 2,048-face grid
with 64 slots that share one material. Compare ``texture_cutout_2048`` with ``texture_2048`` and ``grid_2048_slots_64`` with ``grid_2048``. Run each case
with ``--only CASE`` in a fresh process to compare peak RSS. On a 64-core Linux Release build (``angelo-ag1-11``,
1 warm-up + 5 trials per fresh process): ``texture_2048`` (4096² opaque quad) ran in 11,055.7 ms median (11,105.8 ms
p95, 3,989.6 MiB peak RSS) vs ``texture_cutout_2048`` (4096² alpha-mask quad) at 14,584.5 ms median (14,618.2 ms p95,
4,075.3 MiB peak RSS: +31.9% wall time, +85.7 MiB RSS); ``grid_2048`` (2,048 triangles, 1 slot, 64²) ran in 124.0 ms
median (125.8 ms p95, 366.6 MiB peak RSS) vs ``grid_2048_slots_64`` (64 slots sharing one material) at 124.9 ms median
(126.8 ms p95, 367.0 MiB peak RSS: +0.7% wall time, +0.4 MiB RSS). The previous 2.2.0 Linux benchmark preceded the
checked bake and verifier. Remeasure on the target Mac and Windows builds before using the old declaration's triangle
bound for this implementation.

Make and EXEC run synchronously. Pixel Art uses the native UV overlap and raster kernels, and reuses the validated
layout when publication reads it back unchanged. The dilation reuses the image buffer and copies in bounded bands.
When a look needs transparency, its bake runs first. The RGBA read is reduced to byte-sized coverage and opacity
masks before either colour pass starts. Together they use 32 MiB at 4096². Slot collapse keeps the face index
attribute in place, then sets all face indices to zero with one bulk write. Cycles, packed-image read-back and
palette reduction have texture-dependent costs. UV Layout builds its own Python island records, with extra passes
for layouts that spill. The effect on UI latency and process peak memory needs platform measurements.

Validation
==========

* ``tests/python/angelo_agent/test_native_pixel_art.py`` (host): palettes, colours, texture sizes, snaps, density
  spread, texels, lines, Pixel Perfect, non-manifold UV island connectivity, checks, the .gpl file and the declaration.
* ``tests/python/angelo_agent/test_blender_pixel_art_colour.py`` (Blender, background) checks Rec.709, ACEScg and
  Rec.2020 swatches, Pick, bake and float read-back, PNG and GPL consistency, Pencil cache invalidation, cutouts kept
  (an alpha mask whose hidden cells reach neither the texels nor the palette, a Transparent mix), an opaque picture
  wired into Alpha kept whole, a dark-tinted Transparent BSDF kept whole, a group outputting the mixed shader with a
  red (refused) and a green (whole) colour factor, and a look transparent everywhere refused. The receipt records the
  cold hover on a 400,000-corner quad grid and its fingerprint recheck with the suspect flag set directly. A small
  grid checks reuse after a real stroke, distinct texels on the same object in scenes at different frames, and
  reuse of the first scene's surface on return.
* ``tests/python/angelo_agent/test_blender_pixel_art_native.py`` (Blender, background) covers native Undo ownership,
  deletion, reload, same-revision cache invalidation (verifying ``Image.has_data`` remains false across the push), and
  in-place resize (both out-of-bounds and in-bounds shrink with distinct pixels) of the stroke canvas, plus argument
  conversion, coordinate formats and masked fill. ``source/blender/editors/undo/angelo_image_undo_liveness_test.cc``
  (GTest ``editor_undo``) pins deterministic same-address ``ImBuf`` reuse on revision change, unacquired same-revision
  drop, and in-bounds shrink. The 2048² uniform-fill test records both ``texels.fill`` and ``texels.end`` (Undo tile
  validation and encoding) wall times and peak RSS and enforces a 5 s combined reference ceiling scaled by
  ``qa_waits.machine_limit`` (quiet-slot 64-core Linux Release median: 35.28 ms fill + 13.60 ms encode = 49.09 ms total,
  101.9× margin below 5,000 ms, 453.5 MiB peak RSS).
* ``tests/python/angelo_agent/test_blender_pixel_art.py`` (Blender, background): set-up facts, the four looks, a fixed
  palette, a second run, refusals, the agent's EXEC route, the feature guide's example run through the executor as
  the agent runs it (confined, approved) with every check passing, a script refused the native writer, the native
  writer (a stroke records Undo where
  Blender has an Undo stack and ``restore`` puts texels back from it; without a stack it paints unrecorded and
  ``restore`` refuses), the stroke order against Pixel Perfect, the export, the person's export after a script ran (a new palette, a link or folder at its
  name, an unconfirmed and a confirmed palette of theirs, the size limit before any read, a failure halfway that leaves
  nothing) and held-out meshes.
* ``tests/python/angelo_agent/test_blender_pixel_art_unfold.py`` (Blender, background): on curved meshes (the
  held-out organic mesh, a subdivided monkey, a torus, a UV sphere and a bent, twisted tube) at 32, 64 and 128 px/m,
  no overlap and no more islands than the first pack plus the unfolded faces, the person's ToolSettings unchanged,
  and a too-wide pack after an unfold starting the unwrap again. A tiny triangle, straight and bent thin strips,
  and a quad with existing coverage check centre ownership, preservation of the grid snap, and the missing-island
  count with ``NONE`` against native rasterization of each island.
* ``tests/python/angelo_agent/test_blender_pixel_art_export_director_gui.py`` (GUI, Director, the real save browser):
  before and after a script region, the person's palette is named in the browser, kept with Replace Palette File
  unticked (nothing written) and replaced with it ticked, with the PNG at the chosen scale.
* ``tests/python/angelo_agent/test_blender_pixel_art_gui.py`` (GUI, real mouse events): hovering outlines the texel
  under the pointer on the face's plane, a drag paints one unbroken
  one-texel line, Ctrl+Z and Ctrl+Shift+Z take it back and bring it back in one step, Ctrl-click picks, Fill floods,
  Erase clears, the same tool paints and undoes in the Image Editor, and two real windows on one scene verify that
  running Make Pixel Art -> Blank with Smart Project (both 0-fold and unfolded meshes) leaves another window's Edge
  Select mode, selected edges and selection history unchanged. Under Xvfb a window's first click only
  activates it, so the suite clicks once (a pick) before its first stroke.
* ``tests/python/angelo_agent/test_native_pixel_art_card.py`` (host): the card's words (pixels per metre and
  centimetres, Automatic, colours greyed by a palette), the UVs disclosure, Make handing the set-up its spec, a
  plural UV Layout refusals, the corner result, Return and Escape, preview opacity, and reflow at 4×.
* ``tests/python/angelo_agent/test_blender_pixel_art_card_director_gui.py`` (GUI, Director, real events): chat bar
  :menuselection:`+ --> Model --> Pixel Art` opens the card; clicks choose 16 pixels per metre, Rock and back to
  Automatic, 16 colours and the
  UVs; Make Pixel Art passes every check, starts the Pixel Pencil and shows the result in the corner; a cube with no UV
  map and Keep UVs is refused on the card and Escape leaves it unchanged. Variants: English, German, Japanese, Arabic
  and a 1024 x 700 window, each with screenshots (``pixel-art-card-*.png``).
* ``tests/python/angelo_agent/test_blender_pixel_art_tasks.py`` (Blender, background): the live eval's ``pixel-art``
  set (``eval_pixel_art_tasks``: a crate, a mushroom and a rock, each asked for in plain words) fails each prop as
  built and passes it after Pixel Art. Alternate visible shader routing passes, while an unused Closest image,
  geometry edits at the same counts, and sampled off-palette texels fail. Also covers shared and overridden
  meshes, many-slot collapse and late rollback, destination checks on both colour passes, evaluated UV loss, metal
  and grouped emission, sizing and retry, the Blender midtone swatch, raw agent inputs, and one Make Undo and Redo.
