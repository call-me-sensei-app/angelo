# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure projections from the Unified StudioRegistry into Classic Blender surfaces and v5.0.0 Studio UI."""

from ..ui_text import n_
from .descriptor import VALID_DOCKS, VALID_UI_MODES
from .navigation import GROUP_INTENTS
from .registry import default_registry


def project_studio_commands(registry=None):
    """Project core studios into ``studio_command_palette.STUDIO_COMMANDS`` format,
    preserving exact existing IDs/operators while merging cross-DCC aliases and extension keywords.
    """
    reg = default_registry() if registry is None else registry
    ext_kw_by_host = {}
    ext_profiles_by_host = {}
    for ext in reg.extensions():
        ext_kw_by_host.setdefault(ext.host_studio, []).append(ext.all_keywords_text())
        if ext.profiles:
            ext_profiles_by_host.setdefault(ext.host_studio, set()).update(ext.profiles)

    out = []
    for desc in reg.core():
        kw_parts = [desc.all_keywords_text()]
        prof_set = set(desc.profiles)
        for key in (desc.id, desc.feature_id):
            if key and key in ext_kw_by_host:
                kw_parts.extend(ext_kw_by_host[key])
            if key and key in ext_profiles_by_host:
                prof_set.update(ext_profiles_by_host[key])
        merged_kw = " ".join(p for p in kw_parts if p)
        entry = {
            "id": desc.id,
            "dock": desc.dock,
            "label": desc.label,
            "keywords": merged_kw,
            "card_kind": desc.card_kind,
            "operator": desc.operator,
            "profiles": tuple(sorted(prof_set)),
        }
        if desc.catalog_query:
            entry["catalog_query"] = desc.catalog_query
        out.append(entry)
    return tuple(out)


def project_safe_angelo_operators(registry=None):
    """Return policy-checked safe READ/SCENE operators from the registry."""
    reg = default_registry() if registry is None else registry
    return reg.safe_shelf_ops()


def project_feature_keywords(registry=None):
    """Build ``{feature_id: 'cross-dcc keywords...'}`` for the ``+`` composer search index."""
    reg = default_registry() if registry is None else registry
    bucket = {}
    for desc in reg.core():
        fid = desc.feature_id or desc.id
        bucket.setdefault(fid, []).append(desc.all_keywords_text())
    for ext in reg.extensions():
        bucket.setdefault(ext.host_studio, []).append(ext.all_keywords_text())
    return {fid: " ".join(parts).strip() for fid, parts in bucket.items() if parts}


# Expanded v4.0.0 cross-DCC Workflow Migrator entries covering Houdini, Plasticity, Substance Painter,
# Marvelous Designer, SketchUp/Revit/ArchViz, and Maker 3D Printing.
V400_MIGRATOR_ENTRIES = (
    {
        "category": "BOX_SUBD_MODELING",
        "concept": n_("Preserve UVs While Editing Topology"),
        "keywords": ("preserve uvs", "correct face attributes", "maya", "3ds max", "edge slide uv", "bevel uv"),
        "angelo_path": n_("+ > Model > Pro Studio Kit > DCC Parity (or Edit Mode Header > Preserve UVs)"),
        "shortcut": n_("F3 > Preserve UVs"),
        "operator": "angelo.pro_scene_card",
    },
    {
        "category": "BOX_SUBD_MODELING",
        "concept": n_("Zebra Stripes, Curvature & Draft-Angle CAD Inspection"),
        "keywords": ("zebra", "curvature", "draft angle", "plasticity", "rhino", "surface continuity", "mold draft"),
        "angelo_path": n_("+ > Model > CAD & Architecture Studio > CAD Inspection"),
        "shortcut": n_("F3 > CAD & Architecture Studio"),
        "operator": "angelo.arch_cad_card",
    },
    {
        "category": "BOX_SUBD_MODELING",
        "concept": n_("Copy to Points / 10K+ MoGraph Cloner & Fields"),
        "keywords": ("copy to points", "houdini", "mograph", "cloner", "cinema 4d", "audio field", "delay", "push apart"),
        "angelo_path": n_("+ > Model > Universal Fields & Motion Graphics"),
        "shortcut": n_("Ctrl+Shift+K > MoGraph"),
        "operator": "angelo.mograph_fields_card",
    },
    {
        "category": "LOOKDEV_RENDER",
        "concept": n_("3D PBR Layer Stack, Smart Masks & Triplanar Paint"),
        "keywords": ("substance painter", "smart material", "edge wear", "triplanar", "udim", "mask generator", "pbr paint"),
        "angelo_path": n_("+ > Model > 3D PBR Layer Painter"),
        "shortcut": n_("Ctrl+Shift+K > PBR Layer Painter"),
        "operator": "angelo.pbr_paint_card",
    },
    {
        "category": "LOOKDEV_RENDER",
        "concept": n_("Pyro / FLIP Smoke, Liquid Whitewater & OpenVDB Cache"),
        "keywords": ("houdini", "pyro", "flip", "whitewater", "foam", "spray", "vdb", "openvdb", "file cache", "sim cache", "embergen"),
        "angelo_path": n_("+ > Model > GPU Smoke, Fire, OpenVDB & Liquids > Cache Tab"),
        "shortcut": n_("Ctrl+Shift+K > Fluids"),
        "operator": "angelo.v30_fluids_card",
    },
    {
        "category": "RIGGING_ANIMATION",
        "concept": n_("Modular Procedural Rig, Reference Layers, Direct Surface Posing, Shot Sculpt & Live Cage"),
        "keywords": ("rumba", "rumba rig", "procedural rig", "reference layers", "direct manipulation", "shot sculpt", "sticky pin", "layered skinning", "matrix curves", "delta mush", "voronoi", "cage stream", "unreal livelink", "sequence viewer"),
        "angelo_path": n_("+ > Rig > Animator Pack > Rig, Sculpt & Cage Tab (Live Puppet Pose: D for Direct Surface)"),
        "shortcut": n_("F3 > Animator Pack"),
        "operator": "angelo.animator_pack_card",
    },
    {
        "category": "CAD_ARCHITECTURAL",
        "concept": n_("2D Floor Plan -> Editable BIM Walls & Live Openings"),
        "keywords": ("sketchup", "revit", "floor plan", "dxf", "bim", "live door", "live window", "ifc", "archviz"),
        "angelo_path": n_("+ > Model > CAD & Architecture Studio > Interior & Finishes"),
        "shortcut": n_("Ctrl+Shift+K > CAD & Architecture"),
        "operator": "angelo.arch_cad_card",
    },
    {
        "category": "CAD_ARCHITECTURAL",
        "concept": n_("1-Click 2-Point Interior Camera, GI Cutaway & FloorGenerator"),
        "keywords": ("2-point perspective", "camera correction", "3ds max", "floorgenerator", "herringbone", "gi cutaway", "interior", "ffe"),
        "angelo_path": n_("+ > Model > CAD & Architecture Studio > Interior & Finishes"),
        "shortcut": n_("Ctrl+Shift+K > CAD & Architecture"),
        "operator": "angelo.arch_cad_card",
    },
    {
        "category": "CAD_ARCHITECTURAL",
        "concept": n_("3D Print Prep (Overhangs, Hollowing, Keyed Split & 3MF Color)"),
        "keywords": ("3d print", "bambu", "prusa", "overhang", "hollow", "drain hole", "keyed split", "dovetail", "3mf", "ams", "mmu"),
        "angelo_path": n_("+ > Model > CAD & Architecture Studio > 3D Print Prep"),
        "shortcut": n_("Ctrl+Shift+K > CAD & Architecture"),
        "operator": "angelo.arch_cad_card",
    },
    {
        "category": "CHARACTER_RIGGING",
        "concept": n_("Parametric Realistic Human Head & OpenXR 68 Blendshapes"),
        "keywords": ("metahuman", "gnm", "human head", "openxr", "arkit", "photo to head", "face rig", "unreal"),
        "angelo_path": n_("+ > Model > Character Studio > Realistic Head (GNM)"),
        "shortcut": n_("Ctrl+Shift+K > Character Studio"),
        "operator": "angelo.char_studio_card",
    },
    {
        "category": "CHARACTER_RIGGING",
        "concept": n_("Limb Twist Bones, Coil-Spring Weight Ramp & Game-Ready Corrective Bones"),
        "keywords": ("forearm twist", "twist bone", "candy wrapper", "weight ramp", "coil spring", "corrective bone",
                     "glute", "crotch", "pose interpolator", "pose driver", "ue5 twist", "maya", "unreal"),
        "angelo_path": n_("+ > Rig > Geodesic Skinning & Playback > Twist & Correctives"),
        "shortcut": n_("Ctrl+Shift+K > Geodesic Voxel Skin"),
        "operator": "angelo.skin_voxel_card",
    },
    {
        "category": "ANIMATION_LAYOUT",
        "concept": n_("Visual Pose & Clip Library + Center-of-Mass Physics HUD"),
        "keywords": ("studio library", "pose library", "clip library", "cascadeur", "center of mass", "com hud", "spring overlap"),
        "angelo_path": n_("+ > Rig > Animator Pack > Pose & Clip Library"),
        "shortcut": n_("Ctrl+Shift+K > Animator Pack"),
        "operator": "angelo.animator_pack_card",
    },
    {
        "category": "LOOKDEV_RENDER",
        "concept": n_("Vertex Animation Textures (VAT) & Flipbook -> Unreal / Unity / Godot"),
        "keywords": ("houdini", "labs vat", "vat", "vertex animation texture", "flipbook", "live link", "unreal", "unity", "godot"),
        "angelo_path": n_("+ > Inspect > Game Dev Studio > VAT & Live Link v2"),
        "shortcut": n_("Ctrl+Shift+K > Game Dev Studio"),
        "operator": "angelo.game_dev_card",
    },
    {
        "category": "LOOKDEV_RENDER",
        "concept": n_("Perspective Camera Match (fSpy), Physical EV/Kelvin Exposure & Camera Rigs"),
        "keywords": ("fspy", "camera match", "perspective match", "photographer", "ev100", "kelvin", "tilt shift", "turntable", "handheld"),
        "angelo_path": n_("+ > Render > Light Mixer & Camera > Camera & Match Tab"),
        "shortcut": n_("Ctrl+Shift+K > Light Mixer & Camera"),
        "operator": "angelo.light_mixer_card",
    },
    {
        "category": "LOOKDEV_RENDER",
        "concept": n_("Non-Blocking Background Render Queue & HTML Review Sheet"),
        "keywords": ("render queue", "batch render", "cinema 4d", "after effects", "background render", "review sheet"),
        "angelo_path": n_("+ > Render > Takes & Overrides > Queue Tab"),
        "shortcut": n_("Ctrl+Shift+K > Takes & Overrides"),
        "operator": "angelo.takes_card",
    },
    {
        "category": "LOOKDEV_RENDER",
        "concept": n_("Visual Material Manager, Duplicate Consolidation & Slot Cleaner"),
        "keywords": ("material manager", "cinema 4d", "hypershade", "consolidate .001", "purge slots", "clay override", "texel density"),
        "angelo_path": n_("+ > Model > Materials & Paint > Materials Tab"),
        "shortcut": n_("Ctrl+Shift+K > Materials & Paint"),
        "operator": "angelo.pbr_paint_card",
    },
    {
        "category": "LOOKDEV_RENDER",
        "concept": n_("AI / Scan Mesh -> Game-Ready Pipeline (Delight, Cage Bake & ORM)"),
        "keywords": ("game ready", "delight", "meshy", "tripo", "marmoset", "cage bake", "orm", "maskmap", "unreal", "unity", "godot"),
        "angelo_path": n_("+ > Inspect > Game Dev Studio > Game-Ready Tab"),
        "shortcut": n_("Ctrl+Shift+K > Game Dev Studio"),
        "operator": "angelo.game_dev_card",
    },
    {
        "category": "CHARACTER_RIGGING",
        "concept": n_("VRChat / VTuber / Game Avatar 1-Click Optimizer & Texture Atlas"),
        "keywords": ("vrchat", "vtuber", "cats", "d4rkavataroptimizer", "avatar optimizer", "body mask", "uv tile discard", "texture atlas"),
        "angelo_path": n_("+ > Model > Character Studio > VRChat / VTuber Avatar Optimizer"),
        "shortcut": n_("Ctrl+Shift+K > Character Studio"),
        "operator": "angelo.char_studio_card",
    },
    {
        "category": "BOX_SUBD_MODELING",
        "concept": n_("CAD Basepoint Snap, Live Boolean Cutter Stack & Auto-Restoring Node Preview"),
        "keywords": ("autocad", "basepoint snap", "hardops", "boxcutter", "boolean cutter", "modifier isolate", "node wrangler", "node preview"),
        "angelo_path": n_("+ > Model > Pro Studio Kit > Hard-Surface Quick-Stack"),
        "shortcut": n_("Ctrl+Shift+K > Pro Studio Kit"),
        "operator": "angelo.pro_scene_card",
    },
    {
        "category": "CAD_ARCHITECTURAL",
        "concept": n_("Functional 3D Print Maker Kit (ISO Bolts/Nuts, Heat-Set Inserts, Snap-Fits & Gridfinity)"),
        "keywords": ("gridfinity", "iso bolt", "metric thread", "heat set insert", "snap fit", "living hinge", "fusion 360", "3d print"),
        "angelo_path": n_("+ > Model > CAD & Architecture Studio > 3D Print Prep"),
        "shortcut": n_("Ctrl+Shift+K > CAD & Architecture"),
        "operator": "angelo.arch_cad_card",
    },
    {
        "category": "CAD_ARCHITECTURAL",
        "concept": n_("Packaging Dieline-to-3D Folding (FEFCO/Tuck/Pouch/Bottle) & Exploded Views"),
        "keywords": ("packaging", "dieline", "fefco", "artioscad", "folding box", "pouch", "bottle", "exploded view", "keyshot"),
        "angelo_path": n_("+ > Model > CAD & Architecture Studio > Product Tab"),
        "shortcut": n_("Ctrl+Shift+K > CAD & Architecture"),
        "operator": "angelo.arch_cad_card",
    },
    {
        "category": "ANIMATION_LAYOUT",
        "concept": n_("Real Audio-Reactive FFT Spectrum Engine & Beat/BPM Effector"),
        "keywords": ("sound effector", "cinema 4d", "audio fft", "spectrum", "beat detection", "bpm", "audio reactive"),
        "angelo_path": n_("+ > Model > Universal Fields & Motion Graphics > Audio FFT Spectrum"),
        "shortcut": n_("Ctrl+Shift+K > MoGraph"),
        "operator": "angelo.mograph_fields_card",
    },
    {
        "category": "ANIMATION_LAYOUT",
        "concept": n_("Editable 3D Viewport Motion Paths (Arc Fairing, Retiming & Even Spacing)"),
        "keywords": ("maya", "editable motion trail", "motion path", "smooth arc", "even spacing", "retime", "3d bezier handles"),
        "angelo_path": n_("+ > Rig > Animator Pack > Motion Trails"),
        "shortcut": n_("Ctrl+Shift+K > Animator Pack"),
        "operator": "angelo.animator_pack_card",
    },
    {
        "category": "CHARACTER_RIGGING",
        "concept": n_("3D-Native 2.5D Layered Puppet (.PSD), Hybrid Head, 2D-Look Cheats & Wide-Angle Camera Flattening"),
        "keywords": (
            "live2d", "euclid", "cubism", "spine", "inochi2d", "2.5d puppet", "psd rig",
            "guilty gear", "2d look", "view cheat", "camera flatten", "wide angle", "face distortion", "uso parse",
        ),
        "angelo_path": n_("+ > Render > Anime & Stylized > 2.5D Puppet / 2D-Look 3D Tabs"),
        "shortcut": n_("Ctrl+Shift+K > Anime & Stylized"),
        "operator": "angelo.anime_card",
    },
    {
        "category": "LOOKDEV_RENDER",
        "concept": n_("Animated Mesh-to-3DGS, Triangle-Bound Splat Rigging & 4DGS SPZ/PLY Export"),
        "keywords": ("3dgs", "4dgs", "gaussian splat", "kiri engine", "gaussianavatars", "mesh to splat", "splat rig", "spz", "density heatmap"),
        "angelo_path": n_("+ > Inspect > Game Dev Studio > 3DGS Splats Tab"),
        "shortcut": n_("Ctrl+Shift+K > Game Dev Studio"),
        "operator": "angelo.game_dev_card",
    },
    {
        "category": "LOOKDEV_RENDER",
        "concept": n_("Live Procedural Weathering, Proximity Masks, Thin-Shell Decay & Conform Curved Decals"),
        "keywords": ("weathering", "damage control", "decal control", "curved decal", "conform decal", "rust", "moss", "grime", "scatter around", "thin shell", "corrugated"),
        "angelo_path": n_("+ > Model > Materials & Paint > Weathering & Age Tab (and Model > Decals > Conform Wrap)"),
        "shortcut": n_("Ctrl+Shift+K > Weathering"),
        "operator": "angelo.pbr_paint_card",
    },
    {
        "category": "CHARACTER_RIGGING",
        "concept": n_("Real-Time Cornea Refraction, Iris Caustics, Eyeshine & Engine Shaders"),
        "keywords": ("cornea", "eye shader", "iris parallax", "caustics", "eyeshine", "tapetum", "slit pupil", "vrchat eye", "metahuman eye"),
        "angelo_path": n_("+ > Model > Character Studio > Cornea & Eyes Tab"),
        "shortcut": n_("Ctrl+Shift+K > Character Studio"),
        "operator": "angelo.char_studio_card",
    },
    {
        "category": "LOOKDEV_RENDER",
        "concept": n_("Painterly Anime Trees, Brush-Cutout Foliage Canopies & Smooth Normal Transfer"),
        "keywords": ("ghibli", "painterly tree", "painterly foliage", "anime tree", "anime leaves", "canopy normals", "brushstroke leaves", "stylized tree", "anime cloud"),
        "angelo_path": n_("+ > Render > Anime & Stylized > Painterly Foliage Tab"),
        "shortcut": n_("Ctrl+Shift+K > Painterly Foliage"),
        "operator": "angelo.anime_card",
    },
    {
        "category": "CHARACTER_RIGGING",
        "concept": n_("Body Jiggle Physics (Breast & Butt Secondary Motion, SpringBone & PhysBone)"),
        "keywords": ("body jiggle", "breast jiggle", "butt jiggle", "glute jiggle", "boob physics", "jiggle physics", "wiggle bones", "springbone", "physbone", "kawaiiphysics"),
        "angelo_path": n_("+ > Rig > Animator Pack > Body Jiggle"),
        "shortcut": n_("Ctrl+Shift+K > Animator Pack"),
        "operator": "angelo.animator_pack_card",
    },
    {
        "category": "LOOKDEV_RENDER",
        "concept": n_("Compact .blend & Reversible .angelo Scene / Multi-File Bundle Codec"),
        "keywords": ("compact blend", "compress blend", "reduce file size", "file size", ".angelo", "usdz", "shrink blend", "zstd", "orm pack", "concurrent edit"),
        "angelo_path": n_("File > Export > Compact .blend / .angelo (or + > Render > Takes & Render Queue > Doctor)"),
        "shortcut": n_("F3 > Save Compact .blend / .angelo"),
        "operator": "angelo.takes_card",
    },
    {
        "category": "LOOKDEV_RENDER",
        "concept": n_("VFX Shadow Catcher Pro, Sampled Plate Grain & Optical Light Wrap"),
        "keywords": ("vfx", "nuke", "fusion", "shadow catcher", "plate integration", "grain match", "light wrap", "black levels", "defringe", "compositing"),
        "angelo_path": n_("+ > Render > Light Mixer & Camera > VFX Tab"),
        "shortcut": n_("Ctrl+Shift+K > Light Mixer & Camera"),
        "operator": "angelo.light_mixer_card",
    },
    {
        "category": "LOOKDEV_RENDER",
        "concept": n_("VFX Camera Overscan, Lens Calibration, 32-bit STMaps & Nuke Camera Export"),
        "keywords": ("vfx", "nuke", "syntheyes", "3dequalizer", "overscan", "stmap", "lens distortion", "undistort", "redistort", "alembic camera", "chan"),
        "angelo_path": n_("+ > Render > Light Mixer & Camera > VFX Tab"),
        "shortcut": n_("Ctrl+Shift+K > Light Mixer & Camera"),
        "operator": "angelo.light_mixer_card",
    },
    {
        "category": "LOOKDEV_RENDER",
        "concept": n_("VFX LookDev Reference Rig (18% Grey / Chrome / Macbeth) & HDRI Sun Unclipper"),
        "keywords": ("vfx", "lookdev", "macbeth", "colorchecker", "chrome ball", "grey ball", "turntable", "hdri unclip", "sun extractor", "maya", "houdini"),
        "angelo_path": n_("+ > Render > Light Mixer & Camera > VFX Tab"),
        "shortcut": n_("Ctrl+Shift+K > Light Mixer & Camera"),
        "operator": "angelo.light_mixer_card",
    },
    {
        "category": "LOOKDEV_RENDER",
        "concept": n_("VFX Render Layers, Holdouts, Multi-Layer EXR AOVs & Nuke .nk / Fusion .comp Bridge"),
        "keywords": ("vfx", "nuke", "fusion", "aov", "render layers", "view layers", "holdout", "light linking", "cryptomatte", "multilayer exr", "nk script"),
        "angelo_path": n_("+ > Render > Takes & Render Queue > VFX Layers Tab"),
        "shortcut": n_("Ctrl+Shift+K > Takes & Render Queue"),
        "operator": "angelo.takes_card",
    },
    {
        "category": "LOOKDEV_RENDER",
        "concept": n_("VFX OCIO / ACES 2.0 Color Auditor, Log Plate Ingest, 2.5D Projection & OTIO Dailies"),
        "keywords": ("vfx", "ocio", "aces", "logc", "slog3", "lut", "cdl", "camera projection", "clean plate", "3dgs", "otio", "edl", "slate", "burn-in", "dailies", "kitsu", "ayon"),
        "angelo_path": n_("+ > Render > Pipeline, USD & Deep EXR > VFX Pipeline Tab"),
        "shortcut": n_("Ctrl+Shift+K > Pipeline, USD & Deep EXR"),
        "operator": "angelo.v30_pipeline_card",
    },
    {
        "category": "ANIMATION_LAYOUT",
        "concept": n_("Procedural Crowds, Sidewalk Pedestrians, Stadiums & GPU RVO2 Simulation"),
        "keywords": ("procedural crowds", "crowd", "pedestrians", "stadium", "audience", "sidewalk", "boids", "rvo2", "populate", "masscrowd"),
        "angelo_path": n_("+ > Model > Scene Groups, Primitives & Splines > Procedural Crowds"),
        "shortcut": n_("Ctrl+Shift+K > Procedural Crowds"),
        "operator": "angelo.pro_scene_card",
    },
    {
        "category": "LOOKDEV_RENDER",
        "concept": n_("3D Painterly Brushstrokes, Watercolor/Gouache/Oil, Caustic Water & Paper Canvas"),
        "keywords": ("painterly", "brushstroke", "watercolor", "gouache", "oil impasto", "dry brush", "ghibli", "arcane", "rebelle", "kuwahara", "paper grain"),
        "angelo_path": n_("+ > Create > Render > Anime & Stylized > Painterly Tab"),
        "shortcut": n_("Ctrl+Shift+K > Anime & Stylized"),
        "operator": "angelo.anime_card",
    },
)


def project_v5_manifest(registry=None):
    """Build the pure JSON-serializable manifest consumed by v5.0.0's native Studio UI & Classic switcher."""
    from .. import workspace_focus

    reg = default_registry() if registry is None else registry
    return {
        "schema_version": 1,
        "ui_modes": list(VALID_UI_MODES),
        "docks": sorted(VALID_DOCKS),
        "intents": {
            gid: [{"id": iid, "label": lbl} for iid, lbl in items]
            for gid, items in GROUP_INTENTS.items()
        },
        "workspace_focus_profiles": [
            {
                "id": p.id,
                "label": p.label,
                "short_label": p.short_label,
                "summary": p.summary,
                "default_dock": p.default_dock,
                "pinned_studios": list(p.pinned_studios),
                "preferred_tabs": [{"card_kind": ck, "tab": tab} for ck, tab in p.preferred_tabs],
            }
            for p in workspace_focus.FOCUS_PROFILES
        ],
        "studios": [d.to_manifest_dict() for d in reg.core()],
        "extensions": [d.to_manifest_dict() for d in reg.extensions()],
        "safe_shelf_operators": sorted(reg.safe_shelf_ops()),
    }
