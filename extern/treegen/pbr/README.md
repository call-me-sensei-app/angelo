# TreeGen PBR

Physically based materials for everything TreeGen grows, and for the sea. One header,
[`treegen/pbr.h`](include/treegen/pbr.h), in plain C, in a library of its own: `treegen_pbr`.

TreeGen paints a colour, a normal map, and occlusion, roughness and height for every part of a plant. Those pictures
are made to match the JavaScript version texel for texel, and they stay that way. This module reads them through
`treegen.h` alone and makes from them what a physically based renderer wants:

| Map | Holds |
| --- | --- |
| `base_colour` | Albedo without the shade that was painted into it, within what real bark, leaves, stone and soil reflect. Alpha cuts out leaves and keeps their coverage at every level |
| `normal` | Unit normals at every level |
| `mask` | Roughness, occlusion, metal, height. Where bumps grow too small for a level to show, roughness grows instead (Toksvig), so that bark, sand and the sea do not sparkle from afar |
| `scatter` | Leaves: colour and amount of light that shines through. Soils: colour when wet and how much water they hold. Water: light scattered under thin crests |

Every map comes with all its levels down to one texel, as plain bytes or, with `TG_PBR_BLOCKS`, compressed as BC3
and BC5 straight from the material, level by level: a graphics card takes them as they are, and no full-size copy of
plain bytes is ever made.

```c
tg_part part = TG_INIT(tg_part);
tg_plant_part(plant, 1, &part);

tg_pbr_material* leaves;
tg_pbr_from_part(&part, NULL, &leaves);   /* or with tg_pbr_options: surface, resolution, roughness */
upload(leaves->base_colour);              /* sRGB */
upload(leaves->normal);                   /* linear */
tg_pbr_destroy(leaves);
```

Soils come from `tg_pbr_soil`, which paints them with `tg_paint_soil` first. `tg_pbr_water` makes a tile of the open
sea from a spectrum of waves raised by wind (Phillips; Tessendorf): normals, height and foam that repeat without a
seam, to lay over waves that a shader moves.

## How it is made

- **Shade out of the colour.** How strongly the painted brightness follows the painted occlusion is measured over each
  picture, and exactly that much is divided out again. A picture without painted shade keeps its colour.
- **Plausible values.** Albedo and roughness are held to what each kind of surface measures, keeping hue.
- **Levels that keep their light.** Normals are averaged without being normalised. The shorter the mean, the more the
  normals under it disagree, and that spread is added to the roughness of the level.
- **Coverage.** Leaves keep the share of texels that their alpha keeps at a half (Castaño). Where TreeGen made smaller
  pictures of leaves itself, to keep thin needles, its alpha is used as it is.

## Build and check

It is built with TreeGen unless `TREEGEN_PBR` is off.

```
cmake -S . -B build && cmake --build build --config Release
build/Release/test_pbr                       palms, broadleaves, ferns, rocks, six soils and the sea
build/Release/pbr_maps "Coconut Palm" out    writes every map as .tga
```

There is no JavaScript version to compare with, so `test_pbr` checks what makes a material physically based: unit
normals, colour and roughness in range, roughness that never falls towards smaller levels, leaves that keep their
coverage and let light through, soils that darken when wet, maps that tile, two runs that give the same bytes, and a
part that is left as it was.
