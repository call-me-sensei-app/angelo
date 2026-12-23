Fracture & Edge Damage
======================

**Fracture & Edge Damage** brings non-destructive procedural fracture, chipped edge wear,
an interactive 3D manual cut-plane gizmo, and watertight rigid-body shard baking to Angelo v3.3.0.

Powered by a sanitized, Merkle-verified CC0 Blender 5.3 Geometry Nodes asset
(``scripts/addons_core/angelo_agent/assets/fracture_edge_damage.blend``) derived from
Jolan Huijskes's ``JolansAssetLibrary`` (CC0 1.0 Universal).

Where to Open It
----------------

* **3D Viewport ``+`` menu**: ``+ -> Model -> Fracture & Edge Damage``
* **Menu bar**: ``View -> Angelo -> Fracture & Edge Damage``
* **Studio Command Palette**: search *fracture*, *edge damage*, *chip*, *ruins*, *slice*, or *molten*
* **Operators**: ``angelo.fracture_damage_card``, ``angelo.fracture_edge_damage``,
  ``angelo.fracture_bake_shards``, ``angelo.fracture_damage_remove``
* **Agent actions**: ``fracture_edge_damage`` and ``fracture_bake_shards``

When to Use Which Fracture Tool
-------------------------------

* **``fracture_edge_damage``**: art-directed static breakage, ruins, chipped corners,
  manual 3D cut planes, and glowing magma cracks (non-destructive Geometry Nodes).
* **``material_fracture_sim``**: impact/ballistic shattering (radial glass, bullet impacts).
* **``voronoi_fracture``**: fast convex Voronoi cell chunking.

Presets
-------

* **Concrete Block** (``CONCRETE_BLOCK``) — 3-iteration concrete breakage with chipped edges and interior relief.
* **Stone Ruins** (``STONE_RUINS``) — heavy architectural fracture with bottom ground-mask protection.
* **Shattered Pillar** (``SHATTERED_PILLAR``) — dramatic multi-piece column fracture with chipped edges.
* **Subtle Edge Wear** (``SUBTLE_EDGE_WEAR``) — chipped edge wear only (no split cuts).
* **Manual Slice** (``MANUAL_SLICE``) — interactive 3D viewport cut-plane gizmo centered on object bounds.
* **Molten Cracks** (``MOLTEN_CRACK``) — emissive glowing interior fissures with subtle explode spread.

Material Slot Preservation
--------------------------

Interior and Edge Damage materials are driven through standard Blender Material Slot indices
(``Interior Material Slot`` and ``Edge Damage Material Slot``). Pre-existing user material
slots are **never overwritten**: Angelo appends dedicated interior/chip slots at the end of
the material list (or reuses its own tagged slots on ``UPDATE`` / ``RESEED``), uses
``OBJECT``-linked slots on shared ``Alt+D`` duplicates, and pops only unused feature-owned
trailing slots on ``REMOVE``.

You can also replace any slot with custom PBR materials from **Image to PBR** without
touching the node group.

Parameter Guide & Precedence
----------------------------

Resolution precedence for ``fracture_edge_damage``:
``defaults -> existing modifier (UPDATE/RESEED) -> preset -> explicit parameters``.

* ``chip_depth`` (positive meters, preferred) / ``damage_depth`` (signed SDF offset, negative chips inward):
  automatically adapted/clamped relative to local mesh extent so 5 cm props and 50 m monuments both preserve volume.
* ``voxel_size`` (relative SDF size, smaller = finer): automatically clamped for responsive evaluation.
* ``cut_orientation`` (``HORIZONTAL``, ``VERTICAL_X``, ``VERTICAL_Y``, ``DIAGONAL``) & ``cut_center`` (``BBOX`` / ``ORIGIN``):
  quick local-space Manual cut-plane setup.
* ``auto_solidify``: inserts a thickness-matched pre-fracture Solidify modifier for open shells (e.g. Suzanne or pottery).

Baking Shards & Stable Physics
------------------------------

``fracture_bake_shards`` converts evaluated islands into individual watertight mesh objects
in ``<Object>_Shards`` with volume-weighted origins, baked world scale, preserved UV maps,
``Harden Boundary`` sharp edges, and optional Active Rigid Body physics:

* Default ``collision_shape="MESH"`` (with 1 mm margin) prevents concave fracture pieces from
  exploding apart on frame 2; ``CONVEX_HULL`` is available for lightweight game simulation.
* ``rigid_body_start="DEACTIVATED"`` keeps cracked walls/pillars intact until impacted.
* ``overflow_policy="REFUSE"`` (default) protects against silent shard loss when pieces exceed ``max_shards``;
  pass ``overflow_policy="LARGEST"`` to keep the largest shards by 3D volume.

Troubleshooting
---------------

* **Open mesh / Suzanne refused (`NOT_MANIFOLD`)**: click **Auto-Solidify & Apply** in the card's warning banner
  or pass ``auto_solidify=true``.
* **Manual 3D gizmo not visible**: ensure Viewport Overlays are enabled in the 3D header and the
  ``Angelo Fracture & Edge Damage`` modifier is active.
* **Non-uniform object scale**: apply scale (``Ctrl+A -> Scale``) for isotropic chipping and noise density.
