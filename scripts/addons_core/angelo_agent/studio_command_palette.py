# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unified Studio Hub Workspace Docks, Project Output Defaults & Fuzzy Studio Command Palette (NO_NUMPY_OK)."""

from pathlib import Path
import sys
import tempfile

from .ui_text import iface_, n_, rpt_

COULD_NOT_OPEN = n_("Could not open {tool}: {reason}")

WORKSPACE_DOCKS = (
    ("ALL", n_("All Studios")),
    ("LOOKDEV", n_("Lookdev & Paint")),
    ("MOTION", n_("Motion Graphics & Fields")),
    ("PHYSICS", n_("Physics & Fluids")),
    ("CHARACTER", n_("Character & Groom")),
    ("PIPELINE", n_("Game, Arch & Pipeline")),
)

STUDIO_COMMANDS = (
    {"id": "foliage_studio", "dock": "LOOKDEV", "label": n_("Foliage Studio & Photo-to-Foliage"),
     "keywords": "foliage brush paint scatter photo plant flower grass bush biome wind unreal brushwood",  # i18n: internal search keywords
     "card_kind": "foliage_studio", "operator": "angelo.foliage_studio", "catalog_query": "foliage"},
    {"id": "pbr_paint", "dock": "LOOKDEV", "label": n_("3D PBR Layer Painter"),
     "keywords": "pbr paint texture brush smart material curvature ao",  # i18n: internal search keywords
     "card_kind": "pbr_paint", "operator": "angelo.pbr_paint_card"},
    {"id": "image_to_pbr", "dock": "LOOKDEV", "label": n_("Image to PBR"),
     "keywords": "image photo to pbr albedo delight roughness normal height displacement ao seamless material",  # i18n: internal search keywords
     "card_kind": "image_to_pbr", "operator": "angelo.image_to_pbr_card", "catalog_query": "image_to_pbr"},
    {"id": "openpbr", "dock": "LOOKDEV", "label": n_("OpenPBR, MaterialX & POM"),
     "keywords": "openpbr materialx mtlx parallax pom shader preview swatch",  # i18n: internal search keywords
     "card_kind": "openpbr_fx", "operator": "angelo.openpbr_card"},
    {"id": "light_mixer", "dock": "LOOKDEV", "label": n_("Interactive Light Mixer & Gobos"),
     "keywords": "light mixer gobo ies exposure tint studio",  # i18n: internal search keywords
     "card_kind": "light_mixer", "operator": "angelo.light_mixer_card"},
    {"id": "takes", "dock": "LOOKDEV", "label": n_("Takes & Render Overrides"),
     "keywords": "takes overrides batch render camera",  # i18n: internal search keywords
     "card_kind": "takes", "operator": "angelo.takes_card"},
    {"id": "blockout_video", "dock": "LOOKDEV", "label": n_("Blockout Video Guides"),
     "keywords": "blockout video guide clay color id depth normal edge mp4",  # i18n: internal search keywords
     "card_kind": "blockout_video", "operator": "angelo.blockout_video_card"},
    {"id": "mograph_fields", "dock": "MOTION", "label": n_("Universal Fields & Motion Graphics"),
     "keywords": "fields cloner effector stack packing voronoi tracer text motion graphics",  # i18n: internal search keywords
     "card_kind": "mograph_fields", "operator": "angelo.mograph_fields_card"},
    {"id": "pro_scene", "dock": "MOTION", "label": n_("Groups, Live Primitives & Pro Splines"),
     "keywords": "group collection modifier primitive sweep loft boolean spline",  # i18n: internal search keywords
     "card_kind": "pro_scene", "operator": "angelo.pro_scene_card"},
    {"id": "v27_physics", "dock": "PHYSICS", "label": n_("Unified GPU Multi-Physics & Fracture"),
     "keywords": "cloth tearing strand rope rigid destruction fracture wood glass concrete",  # i18n: internal search keywords
     "card_kind": "v27_physics", "operator": "angelo.v27_physics_card"},
    {"id": "fracture_damage", "dock": "PHYSICS", "label": n_("Fracture & Edge Damage (Live Geometry Nodes & 3D Cut Gizmo)"),
     "keywords": "fracture edge damage chip chipping wear weathering crack hairline shatter rubble stone concrete gizmo manual cut bake shards",  # i18n: internal search keywords
     "card_kind": "fracture_damage", "operator": "angelo.fracture_damage_card", "catalog_query": "fracture_edge_damage"},
    {"id": "v30_fluids", "dock": "PHYSICS", "label": n_("GPU Smoke, Fire, OpenVDB & Liquids"),
     "keywords": "smoke fire vdb openvdb liquid water buoyancy particles mpm snow sand",  # i18n: internal search keywords
     "card_kind": "v30_fluids", "operator": "angelo.v30_fluids_card"},
    {"id": "garment_studio", "dock": "PHYSICS", "label": n_("Garment Studio & 2D Pattern CAD"),
     "keywords": "garment cloth sewing pattern cad 2d drape dxf svg kes nonlinear hoodie seam pucker",  # i18n: internal search keywords
     "card_kind": "garment_studio", "operator": "angelo.garment_studio_card"},
    {"id": "pattern_cad", "dock": "PHYSICS", "label": n_("2D Pattern CAD Editor (Live GPU Drape)"),
     "keywords": "pattern cad 2d editor sew seam fabric kes nonlinear warp weft shear hoodie garment",  # i18n: internal search keywords
     "card_kind": "garment_studio", "operator": "angelo.garment_pattern_editor", "catalog_query": "garment_pattern_graph"},
    {"id": "char_studio", "dock": "CHARACTER", "label": n_("Character Studio (Anatomy, Proportions, 4-Bone Skin & Textile PBR)"),
     "keywords": "character anthropometric measure tape proportion pinning foot plantar nail skin reduce 4-bone weave knit lace hosiery sheer textile pbr fit map",  # i18n: internal search keywords
     "card_kind": "char_studio", "operator": "angelo.char_studio_card", "catalog_query": "char_measure"},
    {"id": "motion_combo", "dock": "CHARACTER", "label": n_("Pose Connector"),
     "keywords": "pose connector animation timing keyframes rig transition hold",  # i18n: internal search keywords
     "card_kind": "motion_combo", "operator": "angelo.motion_combo"},
    {"id": "skin_voxel", "dock": "CHARACTER", "label": n_("Geodesic Voxel Skin & Cached Playback"),
     "keywords": "skin bind voxel geodesic weights layers cache playback timeline",  # i18n: internal search keywords
     "card_kind": "skin_voxel", "operator": "angelo.skin_voxel_card"},
    {"id": "animator_pack", "dock": "CHARACTER", "label": n_("Animator Pack (Knee Anti-Pop, IK/FK Bake, Space Switch & 2D Picker)"),
     "keywords": "animator pack knee pop anti-pop soft ik hyperextension ik fk arm ik bake range puppet pose space switch bone mask trail ghost 2d picker mmd",  # i18n: internal search keywords
     "card_kind": "animator_pack", "operator": "angelo.animator_pack_card", "catalog_query": "anim_space_switch"},
    {"id": "leg_antipop", "dock": "CHARACTER", "label": n_("Soften Leg Knee Pop (Soft IK Anti-Pop)"),
     "keywords": "knee pop anti-pop soft ik hyperextension straight leg leg pop pelvis drop mmd rigify fk ik",  # i18n: internal search keywords
     "card_kind": "animator_pack", "operator": "angelo.anim_leg_antipop", "catalog_query": "anim_leg_antipop"},
    {"id": "v27_char", "dock": "CHARACTER", "label": n_("Neural Deformer, Groom, Creature Rig & Time Editor"),
     "keywords": "neural deformer onnx hlsl hair fur feather groom mesh to hair tripo strands cards macro-locks creature quadruped gallop time editor layer clips vmd lip sync mmd",  # i18n: internal search keywords
     "card_kind": "v27_char", "operator": "angelo.v27_char_card", "catalog_query": "time_editor_clips"},
    {"id": "hair_card_studio", "dock": "CHARACTER", "label": n_("Hair Card Studio (Real-Time Game Hair Cards & Atlas)"),
     "keywords": "hair card studio game hair cards ponytail curly fade layered bob strand atlas dome normals gltf threejs triptych",  # i18n: internal search keywords
     "card_kind": "hair_card_studio", "operator": "angelo.hair_card_studio_card", "catalog_query": "create_hair_cards"},
    {"id": "ref_sandbox", "dock": "CHARACTER", "label": n_("Reference Studio (Hands, Live Clothing Folds, Notan & Line Art)"),
     "keywords": "reference studio handref hand pose folds clothing mannequin drape wind unbutton notan line art bjd planar",  # i18n: internal search keywords
     "card_kind": "ref_sandbox", "operator": "angelo.ref_sandbox_card", "catalog_query": "ref_sandbox_stage"},
    {"id": "mmd_import_pmx", "dock": "CHARACTER", "label": n_("Import MikuMikuDance Model (.pmx)"),
     "keywords": "mmd pmx import model mikumikudance anime avatar rig morph shape keys",  # i18n: internal search keywords
     "card_kind": "mmd_io", "operator": "angelo.import_pmx", "catalog_query": "time_editor_clips"},
    {"id": "mmd_import_vmd", "dock": "CHARACTER", "label": n_("Import MikuMikuDance Motion (.vmd, .vpd)"),
     "keywords": "mmd vmd vpd import motion dance pose lip sync facial morph camera time editor",  # i18n: internal search keywords
     "card_kind": "mmd_io", "operator": "angelo.import_vmd", "catalog_query": "time_editor_clips"},
    {"id": "mmd_export_vmd", "dock": "CHARACTER", "label": n_("Export MikuMikuDance Motion (.vmd)"),
     "keywords": "mmd vmd export bake animation motion dance pose morph ik",  # i18n: internal search keywords
     "card_kind": "mmd_io", "operator": "angelo.export_vmd", "catalog_query": "time_editor_clips"},
    {"id": "vrm_export", "dock": "CHARACTER", "label": n_("VRM Avatar Export & Extended 3D Formats"),
     "keywords": "vrm vrma vtuber vroid mtoon springbone avatar export 3mf collada dae dxf x3d pmx mmd",  # i18n: internal search keywords
     "card_kind": "vrm_export", "operator": "angelo.vrm_panel"},
    {"id": "v30_pipeline", "dock": "PIPELINE", "label": n_("OpenUSD Stage, Batch Flows & Deep EXR"),
     "keywords": "usd stage sublayer variant payload batch pipeline unity unreal godot link deep exr flesh",  # i18n: internal search keywords
     "card_kind": "v30_pipeline", "operator": "angelo.v30_pipeline_card"},
    {"id": "game_dev_kit", "dock": "PIPELINE", "label": n_("Game Dev Studio (Cage Bake, UV, LOD, Hulls & Live Link)"),
     "keywords": "game cage bake normal lod impostor collision hull ucx lightmap uv2 texel trim orm retarget unity unreal godot live link",  # i18n: internal search keywords
     "card_kind": "game_dev", "operator": "angelo.game_dev_card", "catalog_query": "game"},
    {"id": "arch_bim_kit", "dock": "PIPELINE", "label": n_("CAD & Architecture Studio (STEP/DXF, BIM, IFC, Sun & Plans)"),
     "keywords": "arch architect cad step iges dxf dwg 3dm bim ifc wall window stair roof sun daylight lux section plan svg bom gis attribute inspector",  # i18n: internal search keywords
     "card_kind": "arch_cad", "operator": "angelo.arch_cad_card", "catalog_query": "arch"},
    {"id": "pro_dcc_kit", "dock": "PIPELINE", "label": n_("Pro Studio Kit (Poly Stack, Rail Sweep, Frustum Scatter, MPM)"),
     "keywords": "mpm snow sand wedge dag dependency graph asset poly stack chamfer weighted normals rail sweep frustum scatter gimbal arc",  # i18n: internal search keywords
     "card_kind": "pro_scene", "operator": "angelo.pro_scene_card", "catalog_query": "edit_poly"},
    {"id": "places", "dock": "PIPELINE", "label": n_("Project Folder Controls / Places"),
     "keywords": "places project folder workspace exports outputs paths working directory context",  # i18n: internal search keywords
     "card_kind": "places", "operator": "angelo.places_card"},
    {"id": "jewelry_studio", "dock": "PIPELINE", "label": n_("Jewelry Studio (Rings, Gems, Settings, Casting)"),
     "keywords": "jewelry ring size shank gem diamond cut carat cutter prong bezel pave engrave casting weight 3dm stl 3mf",  # i18n: internal search keywords
     "card_kind": "jewelry_studio", "operator": "angelo.jewelry_studio_card", "catalog_query": "jewelry"},
)


def resolve_project_output_dir(subdir="Exports", custom_path="", filename=""):
    """Resolve a user-friendly export folder or file path without hardcoded /tmp defaults.

    Priority: active server confinement job_dir -> explicit custom_path -> configured Places Exports folder
    -> saved .blend project folder -> active chat file workspace -> tempfile.gettempdir()/Angelo_Exports fallback.
    """
    from .v300_path_guard import current_server_scope
    scope = current_server_scope()
    if scope is not None:
        base = Path(scope[0])
        if custom_path and str(custom_path).strip():
            raw = Path(str(custom_path).strip())
            target = raw if raw.is_absolute() else (base / raw)
        else:
            target = base / subdir if subdir else base
        return str(target / filename) if filename else str(target)

    cleaned = str(custom_path or "").strip()
    if cleaned:
        cand = Path(cleaned).expanduser()
        if cand.is_absolute():
            return str(cand / filename) if filename else str(cand)

    places_exports = None
    try:
        from . import places_card
        raw_exports = places_card.place_for("exports", default=False)
        if raw_exports:
            places_exports = Path(raw_exports).expanduser().resolve()
    except Exception:
        places_exports = None

    if places_exports is not None:
        if cleaned:
            target = places_exports / cleaned
        else:
            sub = str(subdir or "").strip().strip("/\\")
            if sub.lower() == "exports":
                sub = ""
            elif sub.lower().startswith(("exports/", "exports\\")):
                sub = sub[8:]
            target = (places_exports / sub) if sub else places_exports
        return str(target / filename) if filename else str(target)

    project_root = None
    try:
        import bpy
        fp = getattr(getattr(bpy, "data", None), "filepath", "") or ""
        if fp:
            project_root = Path(fp).expanduser().resolve().parent
    except Exception:
        project_root = None
    if project_root is None:
        try:
            from .ui import get_controller
            ctrl = get_controller()
            root = getattr(getattr(ctrl, "files", None), "root", None)
            if root:
                project_root = Path(root).expanduser().resolve()
        except Exception:
            project_root = None
    if project_root is None:
        project_root = Path(tempfile.gettempdir()) / "Angelo_Exports"

    if cleaned:
        target = project_root / cleaned
    else:
        target = (project_root / subdir) if subdir else project_root
    return str(target / filename) if filename else str(target)


def search_studio_commands(query="", dock="ALL"):
    """Fuzzy filter studio commands by keyword query and Workspace Dock."""
    q = str(query or "").strip().lower()
    dk = str(dock or "ALL").upper()
    out = []
    for item in STUDIO_COMMANDS:
        if dk != "ALL" and item["dock"] != dk:
            continue
        lbl = str(iface_(item["label"])).lower()
        hay = f"{item['id']} {lbl} {item['keywords']}".lower()
        if not q or all(tok in hay for tok in q.split()):
            out.append(item)
    return out


def open_studio_command(command_id):
    """Invoke the corresponding studio card operator in Blender (or return action catalog matches headless)."""
    for item in STUDIO_COMMANDS:
        if item["id"] == command_id:
            op_id = item.get("operator", "")
            invoked = False
            error = ""
            cancelled = False
            try:
                import bpy
            except ImportError:
                bpy = None
            if bpy is not None:
                try:
                    if "." not in op_id:
                        error = f"Invalid studio operator id: {op_id!r}"  # i18n: technical fallback detail
                    else:
                        ns, name = op_id.split(".", 1)
                        op_fn = getattr(getattr(bpy.ops, ns, None), name, None)
                        if op_fn is None:
                            error = f"Operator {op_id} is not registered"  # i18n: technical fallback detail
                        elif not op_fn.poll():
                            error = f"Operator {op_id} cannot run in the current context"  # i18n: technical fallback detail
                        else:
                            op_res = op_fn("INVOKE_DEFAULT")
                            if isinstance(op_res, set) and (op_res & {"RUNNING_MODAL", "FINISHED"}):
                                invoked = True
                            else:
                                cancelled = bool(isinstance(op_res, set) and "CANCELLED" in op_res)
                                error = f"Operator {op_id} returned {op_res!r}"  # i18n: technical fallback detail
                except Exception as exc:  # noqa: BLE001 - report operator failures cleanly to caller/UI
                    invoked = False
                    error = f"{type(exc).__name__}: {exc}"
            res = {"opened": item["id"], "card_kind": item["card_kind"], "operator": op_id,
                   "dock": item["dock"], "invoked": invoked}
            if error:
                res["error"] = error
            if cancelled:
                res["cancelled"] = True
            if item.get("catalog_query"):
                from .agent_catalog_ux import search_action_catalog
                res["catalog"] = search_action_catalog(query=item["catalog_query"], limit=8)["matches"]
            return res
    return {"opened": False, "invoked": False, "error": f"Unknown studio command: {command_id}"}  # i18n: machine-facing error


_PALETTE_ITEMS_CACHE = {}


def _palette_items(_self, _context):
    # Cache per active UI language so Blender's EnumProperty C string pointers never dangle.
    lang_key = str(iface_(STUDIO_COMMANDS[0]["label"])) if STUDIO_COMMANDS else ""
    cached = _PALETTE_ITEMS_CACHE.get(lang_key)
    if cached is None:
        cached = [(it["id"], str(iface_(it["label"])), it["keywords"][:80].strip()) for it in STUDIO_COMMANDS]
        _PALETTE_ITEMS_CACHE[lang_key] = cached
    return cached


def _make_palette_operator():
    import bpy

    class ANGELO_OT_studio_command_palette(bpy.types.Operator):
        """Search and launch any Angelo Studio card or workflow"""

        bl_idname = "angelo.studio_command_palette"
        bl_label = "Studio Command Palette"
        bl_description = "Search and launch any Angelo Studio tool card"
        bl_property = "command_id"

        command_id: bpy.props.EnumProperty(name="Studio Tool", items=_palette_items)

        def invoke(self, context, _event):
            context.window_manager.invoke_search_popup(self)
            return {"RUNNING_MODAL"}

        def execute(self, _context):
            res = open_studio_command(self.command_id)
            if not res.get("invoked"):
                reason = res.get("error") or str(res.get("operator") or self.command_id)
                self.report({"WARNING"}, rpt_(COULD_NOT_OPEN, tool=str(self.command_id), reason=reason))
                return {"CANCELLED"}
            return {"FINISHED"}

    return ANGELO_OT_studio_command_palette


_CLASSES = ()
_KEYMAPS = []
PALETTE_SHORTCUTS = (
    {"type": "K", "value": "PRESS", "ctrl": True, "shift": True},
    {"type": "K", "value": "PRESS", "oskey": True, "shift": True},
)


def register_keymaps(keyconfig=None):
    """Register collision-free Ctrl+Shift+K / Cmd+Shift+K shortcuts in 3D View for Studio Command Palette."""
    if keyconfig is None:
        try:
            import bpy
            wm = getattr(getattr(bpy, "context", None), "window_manager", None)
            keyconfig = getattr(getattr(wm, "keyconfigs", None), "addon", None)
        except Exception:
            keyconfig = None
    if keyconfig is None:
        return []
    km = keyconfig.keymaps.new(name="3D View", space_type="VIEW_3D")
    specs = PALETTE_SHORTCUTS if sys.platform == "darwin" else PALETTE_SHORTCUTS[:1]
    added = []
    for chord in specs:
        already = any(
            getattr(item, "idname", "") == "angelo.studio_command_palette"
            and getattr(item, "type", "") == chord["type"]
            and bool(getattr(item, "ctrl", False)) == bool(chord.get("ctrl", False))
            and bool(getattr(item, "oskey", False)) == bool(chord.get("oskey", False))
            and bool(getattr(item, "shift", False)) == bool(chord.get("shift", False))
            for item in getattr(km, "keymap_items", ())
        )
        if already:
            continue
        mods = {k: v for k, v in chord.items() if k in {"ctrl", "alt", "shift", "oskey"} and v}
        kmi = km.keymap_items.new("angelo.studio_command_palette", chord["type"], chord["value"], **mods)
        _KEYMAPS.append((km, kmi))
        added.append((km, kmi))
    return added


def unregister_keymaps():
    """Remove any Studio Command Palette keymap items registered by this module."""
    for km, kmi in list(_KEYMAPS):
        try:
            km.keymap_items.remove(kmi)
        except Exception:
            pass
    _KEYMAPS.clear()


def _clipboard_text():
    try:
        import bpy
        wm = getattr(getattr(bpy, "context", None), "window_manager", None)
        return str(getattr(wm, "clipboard", "") or "")
    except Exception:
        return ""


def card_field_act(fields, action, value):
    """Handle focus/paste/reveal clicks for ``{name: FieldState}`` maps on studio cards."""
    from . import ui_kit_field as field
    if action == "field" and value in fields:
        for key, fs in fields.items():
            fs.editing = (key == value)
            if key == value:
                fs.cursor = None
                fs.error = ""
        return True
    if action == "reveal" and value in fields:
        fields[value].revealed = not fields[value].revealed
        return True
    if action == "paste" and value in fields:
        field.paste(fields[value], _clipboard_text())
        return True
    return False


def card_field_blur(fields):
    """End text editing across all ``FieldState`` entries in ``fields``."""
    for fs in fields.values():
        fs.editing = False


def card_field_key(fields, event):
    """Route a key press to whichever ``FieldState`` in ``fields`` is active."""
    from . import ui_kit_field as field
    for fs in fields.values():
        if fs.editing:
            return field.handle_event(fs, event, _clipboard_text) is not None
    return False


def register():
    global _CLASSES
    import bpy
    if not _CLASSES:
        _CLASSES = (_make_palette_operator(),)
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    register_keymaps()


def unregister():
    import bpy
    unregister_keymaps()
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
