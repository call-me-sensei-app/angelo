Live Procedural Weathering & Thin-Shell Decay
=============================================

**Live Procedural Weathering** (`weathering_ops`) brings UV-free Geometry Nodes environment aging,
deterministic EEVEE Next + Cycles proximity/crevice/drip masks, shared-material-safe reversible shader
weathering, Scatter Around dressing, masked climbing ivy, and non-manifold thin-shell decay to Angelo v4.0.0.

Where to Open It
----------------

* **3D Viewport ``+`` menu**: ``+ -> Model -> Materials & Paint -> Weathering tab`` (with live zero-recompile sliders, Ground/Contact pickers, Grow Ivy, and Mask Atlas / PBR Bake)
* **Object Properties**: ``Properties -> Object -> Angelo Weathering`` (native panel for live per-object sliders, dent depth, Freeze, Bake, and Remove)
* **Studio Command Palette**: search *weathering*, *rust*, *moss*, *grime*, *corrugated*, *scatter around*, or *thin shell*
* **Agent action**: ``angelo_scene_program`` operation ``weathering_ops``

Operations
----------

* ``INSPECT`` / ``DIAGNOSE``: read-only status, mask statistics, low-poly check (`WT_LOWPOLY_MASKS`), and modifier-order audit.
* ``ADD_MASKS``: attaches ``Angelo Weathering Masks`` writing ``angelo_w_ground``, ``angelo_w_proximity``,
  ``angelo_w_crevice`` (concave edges + fixed-hemisphere self-raycasts; zero Cycles-only shader AO),
  ``angelo_w_edge_wear``, ``angelo_w_slope_up``, ``angelo_w_drip``, and ``angelo_w_rest``. Supports 3-tier
  ``mask_detail`` (`AUTO` / `VERTEX` / `SUBDIVIDE`) so even 2-triangle architectural walls display live contact masks.
* ``APPLY_SHADER``: splices one shared ``Angelo_Weathering_Shader`` group before Principled BSDF sockets, reading
  per-object knobs from ``Object.angelo_weathering`` (`strength`, `rust`, `moss`, `grime`, `damp`, `peel`, `dust`,
  `erosion`) so shared materials compile once and unweathered objects (`strength=0`) remain unchanged.
* ``SCATTER_AROUND`` / ``GROW_AROUND``: drives Angelo's native `scatter_system` (proximity near host or crevice/slope mask)
  and `botanical_growth_ops` (`seed_mask='angelo_w_ground'`) without duplicating geometry code.
* ``SHELL_DECAY``: non-manifold thin-shell dents/buckling + rust-edge alpha erosion (`cut_holes=True` opt-in, refused
  with `WT_TOPOLOGY_LOCKED` on meshes with decals, shape keys, or multires).
* ``BAKE`` / ``FREEZE`` / ``REMOVE`` / ``RECIPE``: bakes either a UV-dilated 4-channel RGBA mask atlas
  (``bake_mode='MASK_ATLAS'``: `R=contact/ground`, `G=crevice`, `B=edge_wear`, `A=drip`, straight alpha) or
  full Cycles PBR texture maps (``bake_mode='PBR'``: Base Color, Roughness, Metallic, Normal), freezes evaluated
  masks onto base vertices, losslessly restores exact pre-splice `material_manager_ops` SHA-256 material
  fingerprints and multi-material polygon indices on `REMOVE`, or executes a full scene-aging preset in one
  atomic Undo step with live mask telemetry.

Curved Conform Decals
---------------------

Pairs directly with ``decal_place(projection='CONFORM', angle=175, crease=75)`` (see :doc:`decals`), which unfolds
host triangles isometrically (accelerated cross-platform by `_bpy._angelo_decal_unfold`) to wrap pipes, bottles,
corrugated walls, and deforming limbs up to 180 degrees with zero stretching and cut-locus-safe per-corner UVs.
Host-finish decals automatically inherit host ``angelo_w_*`` weathering attributes.
