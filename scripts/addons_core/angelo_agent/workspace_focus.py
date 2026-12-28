# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Adaptive Artist Discipline Profiles ("Workspace Focus") — prioritize UI without hiding tools (NO_NUMPY_OK).

Pure Python standard library (zero ``bpy`` or ``numpy`` imports at module level).
Persists user-owned workspace focus preferences in ``workspace_focus.json`` inside Angelo's
user state folder (never mutating ``.blend`` files).

Core UX invariant: **Prioritize, never hide.** Every studio, menu entry, search result,
and agent action remains reachable regardless of active focus.
"""

import copy
from dataclasses import dataclass
import json
import os
from pathlib import Path

from .ui_text import iface_, n_

FOCUS_FILE = "workspace_focus.json"
DEFAULT_PROFILE_ID = "ALL_AROUND"
_FOCUS_CACHE = {}


@dataclass(frozen=True, slots=True)
class FocusProfile:
    """One artist discipline profile driving non-destructive UI prioritization."""

    id: str
    label: str
    short_label: str
    summary: str
    default_dock: str
    pinned_studios: tuple[str, ...]
    priority_intents_model: tuple[str, ...]
    priority_intents_rig: tuple[str, ...]
    preferred_tabs: tuple[tuple[str, str], ...]
    migrator_keywords: tuple[str, ...]
    migrator_categories: tuple[str, ...]
    chat_examples: tuple[str, ...]
    starter_shelf_name: str
    starter_shelf: tuple[tuple[str, str], ...]
    starter_pie: tuple[tuple[str, str], ...]


FOCUS_PROFILES = (
    FocusProfile(
        id="ALL_AROUND",
        label=n_("All-Around 3D (Generalist)"),
        short_label=n_("All-Around 3D"),
        summary=n_("Balanced workspace showing every studio in default order"),
        default_dock="ALL",
        pinned_studios=("pbr_paint", "light_mixer", "takes", "char_studio", "animator_pack", "pro_scene"),
        priority_intents_model=(
            "MODEL_CREATE", "MODEL_EDIT", "MODEL_DETAIL", "MODEL_PAINT",
            "MODEL_CHAR", "MODEL_SCATTER", "MODEL_PHYSICS", "MODEL_ARCH",
        ),
        priority_intents_rig=(
            "RIG_BUILD", "RIG_SKIN", "RIG_POSE", "RIG_FACE",
            "RIG_HANDS", "RIG_MOTION", "RIG_DEFORM", "RIG_EXPORT",
        ),
        preferred_tabs=(),
        migrator_keywords=(),
        migrator_categories=(),
        chat_examples=(
            n_("Round the cube's edges and make it brushed gold"),
            n_("Make a ring of eight small cubes around the cube"),
            n_("Animate the cube spinning once over two seconds"),
            n_("Light the cube with warm three-point lighting"),
        ),
        starter_shelf_name=n_("Modeling Essentials"),
        starter_shelf=(
            (n_("Manual Retopo"), "angelo.retopo_surface_draw"),
            (n_("Set Flow"), "angelo.mesh_set_flow"),
            (n_("Smart Extrude"), "angelo.mesh_smart_extrude"),
            (n_("Volume SDF"), "angelo.volume_sdf_build"),
            (n_("Parametric Array"), "angelo.parametric_array_build"),
            (n_("Metric UV (1 m)"), "angelo.uv_real_world_scale"),
        ),
        starter_pie=(
            (n_("Character Precision"), "angelo.char_precision_card"),
            (n_("Garment Studio"), "angelo.garment_studio_card"),
            (n_("Volume & Array"), "angelo.volume_array_card"),
            (n_("Takes & Overrides"), "angelo.takes_card"),
            (n_("Light Mixer"), "angelo.light_mixer_card"),
            (n_("Animator Pack"), "angelo.animator_pack_card"),
            (n_("Set Flow"), "angelo.mesh_set_flow"),
            (n_("Metric UV"), "angelo.uv_real_world_scale"),
        ),
    ),
    FocusProfile(
        id="VFX_FILM",
        label=n_("VFX & Film Compositing"),
        short_label=n_("VFX & Film"),
        summary=n_("Prioritizes plate integration, lens/STMap, OCIO/ACES, LookDev, AOVs, Nuke/Fusion bridge, fluids, fracture & dailies"),
        default_dock="VFX",
        pinned_studios=("light_mixer", "takes", "v30_pipeline", "v30_fluids", "fracture_damage", "openpbr"),
        priority_intents_model=(
            "MODEL_PHYSICS", "MODEL_DETAIL", "MODEL_PAINT", "MODEL_CREATE",
            "MODEL_SCATTER", "MODEL_EDIT", "MODEL_CHAR", "MODEL_ARCH",
        ),
        priority_intents_rig=(
            "RIG_POSE", "RIG_FACE", "RIG_DEFORM", "RIG_MOTION",
            "RIG_BUILD", "RIG_SKIN", "RIG_HANDS", "RIG_EXPORT",
        ),
        preferred_tabs=(
            ("light_mixer", "vfx"),
            ("takes", "vfx_layers"),
            ("v30_pipeline", "vfx_pipeline"),
        ),
        migrator_keywords=("nuke", "fusion", "houdini", "maya", "aces", "ocio", "stmap", "overscan", "aov", "cryptomatte", "shadow catcher", "otio", "dailies", "deep exr"),
        migrator_categories=("LOOKDEV_RENDER", "ANIMATION_LAYOUT"),
        chat_examples=(
            n_("Audit scene OCIO/ACES textures and spawn a LookDev Macbeth and chrome/grey ball rig"),
            n_("Set up Shadow Catcher Pro with matched plate grain and optical light wrap"),
            n_("Configure 15% camera overscan and export paired undistort and redistort STMaps"),
            n_("Build VFX multi-layer EXR passes and generate a Nuke AOV beauty rebuild script"),
        ),
        starter_shelf_name=n_("VFX Shot Essentials"),
        starter_shelf=(
            (n_("VFX Plate & Lens"), "angelo.light_mixer_card"),
            (n_("VFX Layers & Dailies"), "angelo.takes_card"),
            (n_("VFX Color & Projection"), "angelo.v30_pipeline_card"),
            (n_("Fluids & VDB Cache"), "angelo.v30_fluids_card"),
            (n_("Fracture & Damage"), "angelo.fracture_damage_card"),
            (n_("OpenPBR & MaterialX"), "angelo.openpbr_card"),
        ),
        starter_pie=(
            (n_("VFX Plate & Lens"), "angelo.light_mixer_card"),
            (n_("VFX Layers & Bridge"), "angelo.takes_card"),
            (n_("VFX Color & USD"), "angelo.v30_pipeline_card"),
            (n_("Fluids & VDB"), "angelo.v30_fluids_card"),
            (n_("Fracture & Damage"), "angelo.fracture_damage_card"),
            (n_("OpenPBR / MaterialX"), "angelo.openpbr_card"),
            (n_("MoCap & VCam"), "angelo.animator_pack_card"),
            (n_("3D PBR Paint"), "angelo.pbr_paint_card"),
        ),
    ),
    FocusProfile(
        id="GAME_DEV",
        label=n_("Game Dev & Real-Time"),
        short_label=n_("Game Dev"),
        summary=n_("Prioritizes game-ready baking, ORM channel packing, VAT/flipbooks, Live Link, PBR painting, retopo & foliage"),
        default_dock="PIPELINE",
        pinned_studios=("game_dev_kit", "pbr_paint", "image_to_pbr", "foliage_studio", "pro_scene", "fracture_damage"),
        priority_intents_model=(
            "MODEL_EDIT", "MODEL_PAINT", "MODEL_DETAIL", "MODEL_SCATTER",
            "MODEL_CREATE", "MODEL_CHAR", "MODEL_PHYSICS", "MODEL_ARCH",
        ),
        priority_intents_rig=(
            "RIG_EXPORT", "RIG_BUILD", "RIG_SKIN", "RIG_MOTION",
            "RIG_POSE", "RIG_HANDS", "RIG_FACE", "RIG_DEFORM",
        ),
        preferred_tabs=(
            ("game_dev", "cleanup"),
            ("pbr_paint", "paint"),
        ),
        migrator_keywords=("unreal", "unity", "godot", "marmoset", "substance", "vat", "orm", "live link", "speedtree", "collision"),
        migrator_categories=("BOX_SUBD_MODELING", "LOOKDEV_RENDER"),
        chat_examples=(
            n_("Run the game-ready pipeline with auto-cage baking and Unreal ORM packing"),
            n_("Bake a rigid-body Vertex Animation Texture and shader for Unreal Engine"),
            n_("Unwrap and pack selected meshes for 2K at 10 px/cm with mip-safe padding"),
            n_("Generate collision hulls and check the rig for Unreal, Unity or Godot export"),
        ),
        starter_shelf_name=n_("Game Dev Essentials"),
        starter_shelf=(
            (n_("Game Dev Studio"), "angelo.game_dev_card"),
            (n_("3D PBR Layer Painter"), "angelo.pbr_paint_card"),
            (n_("Image to PBR"), "angelo.image_to_pbr_card"),
            (n_("Foliage Studio"), "angelo.foliage_studio"),
            (n_("Manual Retopo"), "angelo.retopo_surface_draw"),
            (n_("Metric UV (1 m)"), "angelo.uv_real_world_scale"),
        ),
        starter_pie=(
            (n_("Game Dev Studio"), "angelo.game_dev_card"),
            (n_("3D PBR Paint"), "angelo.pbr_paint_card"),
            (n_("Image to PBR"), "angelo.image_to_pbr_card"),
            (n_("Foliage Studio"), "angelo.foliage_studio"),
            (n_("Manual Retopo"), "angelo.retopo_surface_draw"),
            (n_("Pro Studio Kit"), "angelo.pro_scene_card"),
            (n_("Takes & Queue"), "angelo.takes_card"),
            (n_("Animator Pack"), "angelo.animator_pack_card"),
        ),
    ),
    FocusProfile(
        id="CHARACTER_AVATAR",
        label=n_("Characters, Anime & Avatars"),
        short_label=n_("Characters & Avatars"),
        summary=n_("Prioritizes Character Studio, GNM realistic heads, Hair Studios, Garment CAD, Clothing Refit, VRChat & VRM"),
        default_dock="CHARACTER",
        pinned_studios=("char_studio", "garment_studio", "hair_card_studio", "v27_char", "ref_sandbox", "vrm_export"),
        priority_intents_model=(
            "MODEL_CHAR", "MODEL_EDIT", "MODEL_PAINT", "MODEL_CREATE",
            "MODEL_DETAIL", "MODEL_SCATTER", "MODEL_PHYSICS", "MODEL_ARCH",
        ),
        priority_intents_rig=(
            "RIG_FACE", "RIG_DEFORM", "RIG_SKIN", "RIG_BUILD",
            "RIG_HANDS", "RIG_POSE", "RIG_MOTION", "RIG_EXPORT",
        ),
        preferred_tabs=(
            ("char_studio", "head"),
        ),
        migrator_keywords=("metahuman", "vrchat", "vroid", "vrm", "vtuber", "marvelous", "zbrush", "hair", "garment", "shapekey"),
        migrator_categories=("CHARACTER_RIGGING", "BOX_SUBD_MODELING"),
        chat_examples=(
            n_("Generate a parametric realistic human head with OpenXR 68 blendshapes"),
            n_("Analyze this hair mesh, rectify strip UVs and build sway physics bones"),
            n_("Draft a tailored jacket sewing pattern and simulate cloth on the avatar"),
            n_("Audit this avatar for VRChat PC/Quest rank and mask hidden body faces"),
        ),
        starter_shelf_name=n_("Character & Avatar"),
        starter_shelf=(
            (n_("Character Studio"), "angelo.char_studio_card"),
            (n_("Garment Studio"), "angelo.garment_studio_card"),
            (n_("Stylized Hair"), "angelo.stylized_hair_card"),
            (n_("Clothing Refit"), "angelo.cloth_refit_card"),
            (n_("Shape Key Toolkit"), "angelo.shape_key_card"),
            (n_("Anime & Stylized"), "angelo.anime_card"),
        ),
        starter_pie=(
            (n_("Character Studio"), "angelo.char_studio_card"),
            (n_("Garment Studio"), "angelo.garment_studio_card"),
            (n_("Stylized Hair"), "angelo.stylized_hair_card"),
            (n_("Clothing Refit"), "angelo.cloth_refit_card"),
            (n_("Character Precision"), "angelo.char_precision_card"),
            (n_("Transfer Rig"), "angelo.rig_transfer_card"),
            (n_("Shape Keys"), "angelo.shape_key_card"),
            (n_("Anime & Stylized"), "angelo.anime_card"),
        ),
    ),
    FocusProfile(
        id="ANIMATION_MOCAP",
        label=n_("Animation & MoCap"),
        short_label=n_("Animation & MoCap"),
        summary=n_("Prioritizes Animator Pack, MoCap Studio, Phone VCam, Editable Motion Paths, Pose/Clip Library & Face Capture"),
        default_dock="CHARACTER",
        pinned_studios=("animator_pack", "light_mixer", "v27_char", "motion_combo", "takes", "mograph_fields"),
        priority_intents_model=(
            "MODEL_CHAR", "MODEL_SCATTER", "MODEL_PHYSICS", "MODEL_CREATE",
            "MODEL_EDIT", "MODEL_PAINT", "MODEL_DETAIL", "MODEL_ARCH",
        ),
        priority_intents_rig=(
            "RIG_POSE", "RIG_MOTION", "RIG_HANDS", "RIG_FACE",
            "RIG_DEFORM", "RIG_BUILD", "RIG_SKIN", "RIG_EXPORT",
        ),
        preferred_tabs=(
            ("animator_pack", "mocap"),
            ("light_mixer", "vcam"),
        ),
        migrator_keywords=("motionbuilder", "cascadeur", "animbot", "studio library", "mocap", "vcam", "xsens", "optitrack", "rokoko", "motion path"),
        migrator_categories=("ANIMATION_LAYOUT", "CHARACTER_RIGGING"),
        chat_examples=(
            n_("Clean foot sliding and limb pops on this MoCap take with MoCap Doctor"),
            n_("Turn on editable 3D motion trails and smooth the wrist arc"),
            n_("Pair a phone as a live Virtual Camera and record a handheld take"),
            n_("Add secondary overlap and live Center-of-Mass HUD to the active rig"),
        ),
        starter_shelf_name=n_("Animation & MoCap"),
        starter_shelf=(
            (n_("Animator Pack & MoCap"), "angelo.animator_pack_card"),
            (n_("Puppet Body Pose"), "angelo.puppet_pose_modal"),
            (n_("Tactile Hand Feel"), "angelo.tactile_hand_feel"),
            (n_("Space Switch"), "angelo.anim_space_switch"),
            (n_("Light Mixer & VCam"), "angelo.light_mixer_card"),
            (n_("Takes & Render Queue"), "angelo.takes_card"),
        ),
        starter_pie=(
            (n_("Animator Pack"), "angelo.animator_pack_card"),
            (n_("Puppet Body Pose"), "angelo.puppet_pose_modal"),
            (n_("Tactile Hand Feel"), "angelo.tactile_hand_feel"),
            (n_("Space Switch"), "angelo.anim_space_switch"),
            (n_("Light Mixer & VCam"), "angelo.light_mixer_card"),
            (n_("Takes & Queue"), "angelo.takes_card"),
            (n_("Shape Keys"), "angelo.shape_key_card"),
            (n_("Hand Grab"), "angelo.hand_grab_card"),
        ),
    ),
    FocusProfile(
        id="ARCHVIZ_BIM",
        label=n_("Architecture & Interior"),
        short_label=n_("Architecture & BIM"),
        summary=n_("Prioritizes Floor Plan to BIM, IFC 4.3, 2-Point Interior Cameras, Finishes/FF&E, Sky & Sun, Foliage & Queue"),
        default_dock="PIPELINE",
        pinned_studios=("arch_bim_kit", "light_mixer", "takes", "foliage_studio", "pbr_paint", "image_to_pbr"),
        priority_intents_model=(
            "MODEL_ARCH", "MODEL_SCATTER", "MODEL_PAINT", "MODEL_CREATE",
            "MODEL_DETAIL", "MODEL_EDIT", "MODEL_PHYSICS", "MODEL_CHAR",
        ),
        priority_intents_rig=(
            "RIG_POSE", "RIG_BUILD", "RIG_EXPORT", "RIG_MOTION",
            "RIG_SKIN", "RIG_HANDS", "RIG_FACE", "RIG_DEFORM",
        ),
        preferred_tabs=(
            ("arch_cad", "interior"),
            ("light_mixer", "camera"),
            ("takes", "queue"),
        ),
        migrator_keywords=("revit", "sketchup", "autocad", "3ds max", "floorgenerator", "2-point perspective", "bim", "ifc", "v-ray", "interior"),
        migrator_categories=("CAD_ARCHITECTURAL", "LOOKDEV_RENDER"),
        chat_examples=(
            n_("Convert this calibrated floor plan into editable BIM walls with live doors"),
            n_("Set up a 2-point perspective interior camera with GI-safe wall cutaway"),
            n_("Generate herringbone hardwood flooring and export the FF&E room schedule"),
            n_("Queue A/B/C lighting takes in the background render queue with a review sheet"),
        ),
        starter_shelf_name=n_("Architecture & Interior"),
        starter_shelf=(
            (n_("CAD & Architecture"), "angelo.arch_cad_card"),
            (n_("Camera & Physical EV"), "angelo.light_mixer_card"),
            (n_("Takes & Render Queue"), "angelo.takes_card"),
            (n_("Foliage Studio"), "angelo.foliage_studio"),
            (n_("Image to PBR"), "angelo.image_to_pbr_card"),
            (n_("Metric UV (1 m)"), "angelo.uv_real_world_scale"),
        ),
        starter_pie=(
            (n_("CAD & Architecture"), "angelo.arch_cad_card"),
            (n_("Camera & Lights"), "angelo.light_mixer_card"),
            (n_("Takes & Queue"), "angelo.takes_card"),
            (n_("Foliage Studio"), "angelo.foliage_studio"),
            (n_("Image to PBR"), "angelo.image_to_pbr_card"),
            (n_("3D PBR Paint"), "angelo.pbr_paint_card"),
            (n_("2.5D Surface Snap"), "angelo.snap_25d"),
            (n_("Metric UV"), "angelo.uv_real_world_scale"),
        ),
    ),
    FocusProfile(
        id="PRODUCT_MAKER",
        label=n_("Product, Jewelry & 3D Print"),
        short_label=n_("Product & 3D Print"),
        summary=n_("Prioritizes Packaging Dielines, Exploded Views, Jewelry Studio, 3D Print Prep, ISO Hardware, Hard-Surface & LookDev"),
        default_dock="LOOKDEV",
        pinned_studios=("arch_bim_kit", "jewelry_studio", "pro_scene", "light_mixer", "pbr_paint", "takes"),
        priority_intents_model=(
            "MODEL_ARCH", "MODEL_DETAIL", "MODEL_CREATE", "MODEL_PAINT",
            "MODEL_EDIT", "MODEL_SCATTER", "MODEL_PHYSICS", "MODEL_CHAR",
        ),
        priority_intents_rig=(
            "RIG_EXPORT", "RIG_POSE", "RIG_BUILD", "RIG_MOTION",
            "RIG_SKIN", "RIG_HANDS", "RIG_FACE", "RIG_DEFORM",
        ),
        preferred_tabs=(
            ("arch_cad", "print_prep"),
            ("light_mixer", "camera"),
        ),
        migrator_keywords=("plasticity", "rhino", "fusion 360", "keyshot", "bambu", "prusaslicer", "3mf", "dieline", "fefco", "jewelry", "gridfinity", "zebra"),
        migrator_categories=("CAD_ARCHITECTURAL", "BOX_SUBD_MODELING"),
        chat_examples=(
            n_("Check overhangs, hollow with drain holes and split with dovetail pins for 3MF"),
            n_("Generate a folding mailer carton dieline and an exploded assembly view"),
            n_("Set up a millimeter macro jewelry studio and build a 6-prong solitaire ring"),
            n_("Inspect surface continuity with Zebra stripes and build a turntable studio shot"),
        ),
        starter_shelf_name=n_("Product & Maker"),
        starter_shelf=(
            (n_("3D Print & ProductViz"), "angelo.arch_cad_card"),
            (n_("Jewelry Studio"), "angelo.jewelry_studio_card"),
            (n_("Pro Studio Kit"), "angelo.pro_scene_card"),
            (n_("Light Mixer & Camera"), "angelo.light_mixer_card"),
            (n_("3D PBR Paint"), "angelo.pbr_paint_card"),
            (n_("Takes & Render Queue"), "angelo.takes_card"),
        ),
        starter_pie=(
            (n_("3D Print & Product"), "angelo.arch_cad_card"),
            (n_("Jewelry Studio"), "angelo.jewelry_studio_card"),
            (n_("Pro Studio Kit"), "angelo.pro_scene_card"),
            (n_("Volume & Array"), "angelo.volume_array_card"),
            (n_("Light Mixer"), "angelo.light_mixer_card"),
            (n_("Takes & Queue"), "angelo.takes_card"),
            (n_("3D PBR Paint"), "angelo.pbr_paint_card"),
            (n_("Bevel Edges"), "mesh.bevel"),
        ),
    ),
)

FOCUS_PROFILE_BY_ID = {p.id: p for p in FOCUS_PROFILES}
VALID_PROFILE_IDS = frozenset(FOCUS_PROFILE_BY_ID)
PROFILE_CHOICES = tuple((p.id, p.label) for p in FOCUS_PROFILES)
PROFILE_SHORT_CHOICES = tuple((p.id, p.short_label) for p in FOCUS_PROFILES)


def default_focus_state():
    """Return the default declarative Workspace Focus payload."""
    return {
        "version": 1,
        "primary": DEFAULT_PROFILE_ID,
        "secondary": [],
        "configured": False,
    }


def normalize_focus_state(raw):
    """Validate and sanitize a loaded JSON Workspace Focus state."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return default_focus_state()
    if not isinstance(raw, dict):
        return default_focus_state()
    primary = str(raw.get("primary") or DEFAULT_PROFILE_ID).strip().upper()
    if primary not in VALID_PROFILE_IDS:
        primary = DEFAULT_PROFILE_ID
    seen = {primary}
    secondary = []
    raw_sec = raw.get("secondary")
    if isinstance(raw_sec, (list, tuple)):
        for item in raw_sec:
            pid = str(item or "").strip().upper()
            if pid in VALID_PROFILE_IDS and pid != DEFAULT_PROFILE_ID and pid not in seen:
                seen.add(pid)
                secondary.append(pid)
                if len(secondary) >= 3:
                    break
    return {
        "version": 1,
        "primary": primary,
        "secondary": secondary,
        "configured": bool(raw.get("configured", primary != DEFAULT_PROFILE_ID)),
    }


def serialize_focus_state(state):
    """Serialize validated Workspace Focus state to canonical JSON text."""
    return json.dumps(normalize_focus_state(state), indent=2, ensure_ascii=False) + "\n"


def get_profile(profile_id=None):
    """Return the ``FocusProfile`` for ``profile_id`` (falling back to ``ALL_AROUND``)."""
    pid = str(profile_id or DEFAULT_PROFILE_ID).strip().upper()
    return FOCUS_PROFILE_BY_ID.get(pid, FOCUS_PROFILE_BY_ID[DEFAULT_PROFILE_ID])


def focus_config_path(base_dir=None):
    """Resolve user state JSON path for Workspace Focus preferences."""
    if base_dir is not None:
        root = Path(base_dir)
    else:
        from . import ui
        root = Path(ui.state_directory())
    return root / FOCUS_FILE


def invalidate_focus_cache(base_dir=None):
    """Invalidate cached Workspace Focus data."""
    if base_dir is None:
        _FOCUS_CACHE.clear()
        return
    _FOCUS_CACHE.pop(str(focus_config_path(base_dir)), None)


def load_focus_state(base_dir=None):
    """Load and normalize ``workspace_focus.json`` (mtime-cached, zero disk read on hot draw)."""
    from . import change_clock, shared_replace

    try:
        path = focus_config_path(base_dir)
    except Exception:
        return default_focus_state()
    key = str(path)
    try:
        st = os.stat(path)
    except OSError:
        _FOCUS_CACHE.pop(key, None)
        return default_focus_state()

    sig = change_clock.cache_key(st, (st.st_mtime_ns, st.st_size))
    cached = _FOCUS_CACHE.get(key)
    if cached is not None and cached[0] == sig:
        return copy.deepcopy(cached[1])

    try:
        raw = shared_replace.read_text(path, encoding="utf-8")
    except OSError:
        _FOCUS_CACHE.pop(key, None)
        return default_focus_state()
    norm = normalize_focus_state(raw)
    _FOCUS_CACHE[key] = (sig, norm)
    return copy.deepcopy(norm)


def save_focus_state(state, base_dir=None, *, notify_bus=True):
    """Atomically write validated ``workspace_focus.json`` and notify ``StateBus``."""
    from . import change_clock, owned_paths, shared_replace

    norm = normalize_focus_state(state)
    path = focus_config_path(base_dir)
    owned_paths.require_writable(path.parent)
    owned_paths.require_writable(path)
    key = str(path)
    _FOCUS_CACHE.pop(key, None)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    owned_paths.require_writable(tmp)
    tmp.write_text(serialize_focus_state(norm), encoding="utf-8")
    shared_replace.replace(tmp, path)
    try:
        st = os.stat(path)
        _FOCUS_CACHE[key] = (change_clock.cache_key(st, (st.st_mtime_ns, st.st_size)), copy.deepcopy(norm))
    except OSError:
        pass
    if notify_bus:
        try:
            from .ui_shell import default_bus
            default_bus().mark_dirty(
                "PREF_UPDATE",
                payload={"workspace_focus": norm["primary"], "secondary": tuple(norm["secondary"])},
            )
        except Exception:
            pass
        try:
            import bpy
            wm = getattr(getattr(bpy, "context", None), "window_manager", None)
            if wm is not None:
                for win in getattr(wm, "windows", ()):
                    scr = getattr(win, "screen", None)
                    if scr is not None:
                        for area in getattr(scr, "areas", ()):
                            area.tag_redraw()
        except Exception:
            pass
    return norm


def active_profile_id(base_dir=None):
    """Return the user's active primary focus profile ID (never raises)."""
    try:
        return load_focus_state(base_dir=base_dir)["primary"]
    except Exception:
        return DEFAULT_PROFILE_ID


def active_profile_ids(base_dir=None):
    """Return ``(primary, *secondary)`` active profile IDs."""
    try:
        st = load_focus_state(base_dir=base_dir)
        return (st["primary"], *st["secondary"])
    except Exception:
        return (DEFAULT_PROFILE_ID,)


def set_active_profile(primary, secondary=(), *, base_dir=None, notify_bus=True):
    """Persist a new primary (and optional secondary) Workspace Focus profile."""
    return save_focus_state(
        {
            "version": 1,
            "primary": primary,
            "secondary": list(secondary or ()),
            "configured": True,
        },
        base_dir=base_dir,
        notify_bus=notify_bus,
    )


def preferred_tab_for(card_kind, profile_id=None, *, base_dir=None):
    """Return the focus-preferred tab ID for ``card_kind``, or ``''`` when neutral."""
    pid = profile_id if profile_id is not None else active_profile_id(base_dir=base_dir)
    prof = get_profile(pid)
    ck = str(card_kind or "").strip().lower()
    for kind_key, tab_id in prof.preferred_tabs:
        if kind_key.lower() == ck:
            return tab_id
    return ""


def rank_studio_commands(commands, profile_id=None, secondary=()):
    """Return ``commands`` ordered with profile-pinned and profile-matched studios first (never drops any)."""
    prof = get_profile(profile_id)
    if prof.id == DEFAULT_PROFILE_ID and not secondary:
        return list(commands)
    active_ids = {prof.id, *(str(s).upper() for s in (secondary or ()) if s in VALID_PROFILE_IDS)}
    pinned_index = {sid: idx for idx, sid in enumerate(prof.pinned_studios)}

    def _sort_key(item):
        cid = item.get("id", "")
        if cid in pinned_index:
            return (0, pinned_index[cid], cid)
        item_profs = set(item.get("profiles") or ())
        if prof.id in item_profs:
            return (1, 0, cid)
        if item_profs & active_ids:
            return (2, 0, cid)
        if item.get("dock") == prof.default_dock and prof.default_dock != "ALL":
            return (3, 0, cid)
        return (4, 0, cid)

    return sorted(commands, key=_sort_key)


def prioritize_intent_order(group_id, intents, profile_id=None):
    """Reorder intent headings for ``group_id`` by active profile without hiding or dropping any heading."""
    prof = get_profile(profile_id)
    if prof.id == DEFAULT_PROFILE_ID:
        return tuple(intents)
    pref = prof.priority_intents_model if group_id == "model" else (
        prof.priority_intents_rig if group_id == "rig" else ()
    )
    if not pref:
        return tuple(intents)
    by_id = {iid: lbl for iid, lbl in intents}
    ordered = []
    seen = set()
    for iid in pref:
        if iid in by_id and iid not in seen:
            ordered.append((iid, by_id[iid]))
            seen.add(iid)
    for iid, lbl in intents:
        if iid not in seen:
            ordered.append((iid, lbl))
            seen.add(iid)
    return tuple(ordered)


def rank_migrator_entries(entries, profile_id=None):
    """Prioritize Workflow Migrator entries matching the active profile's source DCCs (never hides any)."""
    prof = get_profile(profile_id)
    if prof.id == DEFAULT_PROFILE_ID:
        return list(entries)
    kw_set = set(prof.migrator_keywords)
    cat_set = set(prof.migrator_categories)

    def _score(idx_entry):
        idx, entry = idx_entry
        kws = {str(k).lower() for k in (entry.get("keywords") or ())}
        concept = str(entry.get("concept") or "").lower()
        kw_hits = sum(1 for k in kw_set if k in kws or k in concept)
        cat_hit = 1 if entry.get("category") in cat_set else 0
        return (-kw_hits, -cat_hit, idx)

    return [entry for _idx, entry in sorted(enumerate(entries), key=_score)]


def starter_shelves_config_for(profile_id=None):
    """Build a validated starter shelves + 8-slot radial pie dict tailored to ``profile_id``."""
    from .shelves_migrator_spec import default_shelves_config, is_safe_shelf_operator

    prof = get_profile(profile_id)
    base = default_shelves_config()
    if prof.id == DEFAULT_PROFILE_ID:
        return base

    shelf_items = [
        {"label": lbl, "operator": op}
        for lbl, op in prof.starter_shelf
        if is_safe_shelf_operator(op)
    ]
    pie_items = [
        {"label": lbl, "operator": op}
        for lbl, op in prof.starter_pie
        if is_safe_shelf_operator(op)
    ]
    if not shelf_items:
        return base

    shelves = {prof.starter_shelf_name: shelf_items}
    for existing_name, existing_items in base["shelves"].items():
        if existing_name not in shelves:
            shelves[existing_name] = existing_items
    # Pad pie to 8 slots from base if any candidate was filtered out.
    if len(pie_items) < 8:
        seen_ops = {it["operator"] for it in pie_items}
        for fallback in base["pie"]:
            if fallback["operator"] not in seen_ops:
                pie_items.append(fallback)
                seen_ops.add(fallback["operator"])
            if len(pie_items) >= 8:
                break
    return {
        "version": 1,
        "active_shelf": prof.starter_shelf_name,
        "shelves": shelves,
        "pie": pie_items[:8],
    }


def merge_starter_shelves_config(existing_cfg, profile_id=None):
    """Non-destructively merge the focus starter shelf and pie into ``existing_cfg`` without wiping user shelves."""
    starter = starter_shelves_config_for(profile_id)
    if not isinstance(existing_cfg, dict) or not isinstance(existing_cfg.get("shelves"), dict):
        return starter
    merged_shelves = copy.deepcopy(existing_cfg["shelves"])
    target_name = starter["active_shelf"]
    merged_shelves[target_name] = copy.deepcopy(starter["shelves"][target_name])
    return {
        "version": 1,
        "active_shelf": target_name,
        "shelves": merged_shelves,
        "pie": copy.deepcopy(starter["pie"]),
    }


def focus_readiness_summary(*, base_dir=None):
    """Side-effect-free summary exposed to ``system_readiness`` and agents (read-only)."""
    st = load_focus_state(base_dir=base_dir)
    prof = get_profile(st["primary"])
    return {
        "primary": prof.id,
        "label": iface_(prof.short_label),
        "secondary": list(st["secondary"]),
        "configured": bool(st["configured"]),
        "default_dock": prof.default_dock,
        "available_profiles": [p.id for p in FOCUS_PROFILES],
        "ui_location": "Setup Card / Custom Shelves & Guide / Studio Command Palette",
    }
