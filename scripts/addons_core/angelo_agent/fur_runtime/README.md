# Angelo Real-Time Fur

Start with an unwrapped mesh. In Material Properties > Surface Effects, choose Real-Time Fur.
Choose the UV direction from root to tip. Start with Clumping 0.85 and Clumps Across 29.
Lower Clumps Across for broader locks. Use Restyle Fur to regenerate the material. Use one UV tile and orient the
islands consistently. Choose File > Export > Game Engine, then explicitly select glTF (.glb).
The file contains a standard opaque material with two embedded 512 × 512 textures. Engines
can use the color and normal maps even if they ignore the optional sheen and anisotropy.

The optional scripts below add a fuzzy silhouette to the same animated surface. The GLB
does not embed the scripts. Copy only the files for your engine into your project and
retain LICENSE.md. These scripts use UV0, normals and tangents. Have the importer generate
missing tangents. Use smooth normals and avoid mirrored or split seams in visible areas.

## Godot 4

1. Copy the Godot folder into your project and import the GLB. Open a new inherited scene.
2. Attach angelo_fur.gd to the character's MeshInstance3D. Set Surface to the zero-based index
   of the fur StandardMaterial3D. Leave Material Override and Next Pass unset.
3. Run the scene. The script duplicates the material locally and adds the shell passes.
   For characters with an existing mesh script, integrate the callbacks into that script.

## Unity 6 with URP

1. Copy the Unity folder into Assets. Import the GLB with glTFast or a compatible importer.
   Keep Unity’s Image Conversion and Animation modules enabled for embedded PNGs and clips.
2. Ensure fur is the last submesh on its SkinnedMeshRenderer, with one material per
   submesh. A dedicated single-material tail mesh works well.
3. Add AngeloFur to this renderer. Drag AngeloFur.shader onto Shell Shader. If your importer
   uses a custom texture property, assign the albedo to Coat Texture. Use the imported
   UV convention for both textures. Assign LOD Camera or tag the main camera MainCamera.
4. Enter Play mode. While enabled the component manages this renderer's material list.
   Disable it before changing that list. It restores the base materials on disable.

## Tuning

Set parameters before starting. For a two-unit tail try three shells, Depth 0.087,
Density 28 and Sweep (0, -0.48) in Godot or (0, 0.48) in Unity with glTFast.
Update those values manually on previously configured components. Reverse the sweep
if the import flips V. For horizontal locks try (0.48, 0). Reduce depth for short plush.

Depth controls puffiness in mesh units. Density controls the number of tufts along
the outline independently of the painted locks. The shader clips the rim into broad
tufts with finer points. It uses a cool shadow and a soft cel band. A directional
light brings out the band. The Unity shader uses the URP main light.

Each shell draws the coated triangles again. Keep coats local. The base material
uses the normal map. Shells sample only albedo and approximate lighting. Thin tips
may shimmer at small screen sizes, and the switch to the base material can be visible.

Cutoff Distance uses world units from the camera. Beyond it only the base coat renders.
Zero disables the cutoff. Zero shells keeps the base material at every distance.
Profile on the target device, especially for close-ups or many characters.
