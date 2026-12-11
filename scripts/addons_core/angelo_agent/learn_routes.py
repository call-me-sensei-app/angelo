# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""How a person does by hand what one typed operation did: the reviewed hand routes (learn mode). No Blender here.

Each entry holds identifiers only (an operator's idname, menu classes, RNA names, or an Angelo ``+`` menu path for
Angelo-native toolkits); ``learn_resolver`` reads Blender's labels and keys live when a card is drawn. Every kind in
``action_schemas.ACTION_SCHEMAS`` is answered with a route or a reason (``NO_ROUTE``).
Text here is display text (``n_``), translated where a card is drawn; nothing in this module is read by a model.
"""

from dataclasses import dataclass

from . import learn_routes_angelo as _angelo
from .learn_routes_settings import MODIFIER_MENU, MODIFIER_PAGE  # noqa: F401  (re-exported for callers & tests)
from .ui_text import n_

VIEW_3D, PROPERTIES, UV_EDITOR, NODE_EDITOR = "VIEW_3D", "PROPERTIES", "IMAGE_EDITOR", "NODE_EDITOR"
SHADER_EDITOR, GEOMETRY_EDITOR = "SHADER_EDITOR", "GEOMETRY_EDITOR"
OBJECT, EDIT, POSE = "OBJECT", "EDIT", "POSE"
MODES = (OBJECT, EDIT, POSE)


@dataclass(frozen=True)
class Route:
    """One command a person runs, one place they change a setting, or one Angelo UI tool."""
    operator: str = ""       # Operator idname ("" for settings-only or Angelo UI card routes).
    editor: str = VIEW_3D    # Editor whose menus and keys apply.
    mode: str = OBJECT       # Mode the person must be in.
    menus: tuple = ()        # Blender menu classes from the editor's header down to the command.
    properties: tuple = ()   # ((RNA name, value), ...) that define this action.
    choice: str = ""         # RNA name in ``properties`` whose value is the enum menu item.
    item: str = ""           # Menu's own text for the command, as Blender's bl_ui writes it.
    submenu: bool = False    # Choice items live in a submenu named by ``item`` or the label.
    settings: tuple = ()     # ((operation parameter, operator RNA name), ...).
    tab: str = ""            # Properties editor tab (``SpaceProperties.context``).
    title: str = ""          # n_: step title when there is no operator.
    differs: str = ""        # n_: how doing it by hand differs from what Angelo did.
    popup_menu: str = ""     # C++ popup MenuType (e.g. OBJECT_MT_move_to_collection) for wm.call_menu key lookup.
    tool_id: str = ""        # Active Tool fallback (wm.tool_set_by_id, e.g. builtin.move in Industry Compatible).
    angelo_path: tuple = ()  # Angelo UI menu/card trail (n_ parts, e.g. ("+", "Model", "Stylized Hair")).
    extra_free: tuple = ()   # Extra RNA names left free on keymap match (e.g. "confirm").
    step_tag: str = ""       # Sub-step tag ("translate", "rotate", "scale", "pipe_solidify", "pose", "rest").

    @property
    def free(self):
        return tuple(name for name in (self.choice,) + tuple(rna for _, rna in self.settings) + self.extra_free if name)


# How the hand tool differs. Whole sentences, one fact each.
BY_MOUSE = n_("By hand you start the tool and move the mouse; Angelo gave the distance as numbers.")
BY_MOUSE_ROTATE = n_("By hand you start the tool and move the mouse; Angelo gave the angle as numbers.")
BY_MOUSE_SCALE = n_("By hand you start the tool and move the mouse; Angelo gave the scale as numbers.")
BY_MOUSE_DRAG = n_("By hand you select the elements, start the tool, and drag the mouse; then adjust values in F9.")
BY_CLICK = n_("By hand you click the parts to select them first; Angelo chose them by number.")
BY_CURSOR = n_("By hand the origin goes to the 3D cursor, so the cursor is placed at the point first.")
BONE_BY_BONE = n_("By hand you add one bone and extrude the others from it; Angelo placed them all at once.")
AUTO_WEIGHTS = n_("By hand the app works out the weights when you parent to the armature; Angelo wrote its own.")
NODE_BY_NODE = n_("By hand each node is added from this menu and linked by dragging between sockets; "
                  "Angelo built the graph in one step.")
SET_THEN_KEY = n_("By hand you go to the frame, set the value, then insert the key.")
IN_THE_STACK = n_("By hand this is done on the modifier's own panel, in its menu or by dragging its handle.")
PIPE_NOTE = n_("A pipe is built by adding an uncapped cylinder, then adding a Solidify modifier for wall thickness.")
FLESH_HINT = n_("Or set up in one click from Angelo's chat + menu (Rig > Flesh).")

# Why a kind has no single hand command.
OWN_TOOL = n_("Angelo did this with its own tool. No single command does the same by hand.")
IN_A_FIELD = n_("By hand this is typed or picked in a field of the editor, not run as a command.")
BY_DRAWING = n_("By hand this is drawn or placed point by point with the mouse.")
KEY_BY_KEY = n_("By hand this is done in an animation editor, key by key; Angelo wrote the result directly.")
AS_A_PATTERN = n_("Angelo repeated one step as a pattern. By hand it is done once, then duplicated or arrayed.")

# Titles of steps that change settings instead of running a command.
T_SETTINGS, T_MODIFIER = n_("Change settings"), n_("Configure Modifier")
T_CONSTRAINT, T_MATERIAL = n_("Configure Constraint"), n_("Configure Material")
T_MATERIAL_ASSIGN, T_CAMERA = n_("Assign Material"), n_("Configure Camera")
T_LIGHT, T_WORLD = n_("Configure Light"), n_("Configure World")
T_POSE_BONE, T_BONE_REST = n_("Pose Bone Settings"), n_("Edit Bone Geometry & Settings")
T_PARTICLES, T_SHAPE_KEY = n_("Configure Particles"), n_("Set Shape Key Value")
T_SHADER_NODES, T_GEO_NODES, T_NODE_EDIT = n_("Build Shader Nodes"), n_("Build Geometry Nodes"), n_("Edit Node Graph")

# Localized Angelo UI titles, menu trail labels, and hints (symbolic keys from ``learn_routes_angelo``).
_ANGELO_TITLES = {
    "hair_panel": n_("Stylized Hair Panel"), "hair_wall": n_("Stylized Hair Wall"),
    "hair_braid": n_("Stylized Hair Braid"), "hair_highlight": n_("Stylized Hair Highlight"),
    "hair_spec": n_("Stylized Hair Spec"), "stylized_hair": n_("Stylized Hair"), "cloth_refit": n_("Clothing Refit"),
    "cloth_clipping": n_("Fix Clothing Clipping"), "cloth_export": n_("Export Clothing Fit & Toggle"),
    "anime_cel": n_("Anime Cel Shader"), "anime_outline": n_("Anime Outline"),
    "anime_normals": n_("Anime Face Normals"), "anime_lineart": n_("Anime Line Art"),
    "anime_hair_strand": n_("Anime Hair Strand"), "anime_lighting": n_("Anime 3-Point Lighting"),
    "anime_char_base": n_("Anime Character Base"), "anime_eye_kit": n_("Anime Eye Kit"),
    "anime_hair_style": n_("Anime Hair Style"), "anime_face_sdf": n_("Anime Face SDF Shader"),
    "anime_garment_fit": n_("Anime Garment Fit"), "anime_char_check": n_("Anime Character Check"),
    "anime_toolkit": n_("Anime & Stylized"), "flesh": n_("Flesh"), "hand_grab": n_("Hand Grab"),
    "face_expressions": n_("Face Expressions"), "rig_auto": n_("Rig from Markers"), "rig_twist": n_("Twist limits"),
    "decals": n_("Decals"), "scatter": n_("Scatter"), "pixel_art": n_("Pixel Art"),
    "bevel_edit": n_("Edit Bevels"), "light_place": n_("Place Light"), "sky": n_("Sky and Sun"),
    "bake_maps": n_("Bake maps…"), "sk_sync": n_("Sync Shape Keys"), "sk_cleanup": n_("Clean Up Shape Keys"),
    "sk_batch": n_("Batch Edit Shape Keys"), "shape_keys": n_("Shape Key Toolkit"),
    "anim_layers": n_("Animation Layers"), "ai_motion": n_("Motion from Words…"),
}
_ANGELO_PATH_LABELS = {
    "plus": "+",   # i18n: symbol of the chat bar's + button
    "create": n_("Create"), "render": n_("Render"), "model": n_("Model"), "rig": n_("Rig"),
    "stylized_hair": n_("Stylized Hair"), "cloth_refit": n_("Clothing Refit"),
    "anime_toolkit": n_("Anime & Stylized"), "flesh": n_("Flesh"), "hand_grab": n_("Hand Grab"),
    "face_expressions": n_("Face Expressions"), "rig_auto": n_("Rig from Markers"), "pose_body": n_("Pose Body"),
    "rig_retarget": n_("Retarget animation"), "root_motion": n_("Root motion"), "rig_twist": n_("Twist limits"),
    "decals": n_("Decals"), "scatter": n_("Scatter"), "pixel_art": n_("Pixel Art"),
    "bevel_edit": n_("Edit Bevels"), "light_place": n_("Place Light"), "sky": n_("Sky and Sun"),
    "bake_maps": n_("Bake maps…"), "shape_keys": n_("Shape Key Toolkit"),
    "anim_layers": n_("Animation Layers"), "ai_motion": n_("Motion from Words…"),
}
_ANGELO_NOTES = {
    "hair_card": n_("Open Angelo's Stylized Hair card from the chat + menu (Trace Guides are available on the card)."),
    "hair_wall_keys": n_("In Draw Stylized Hair Guides: F bridges curves into a wall, E thickens, 1–4 picks profile."),
    "hair_braid_keys": n_("In Draw Stylized Hair Guides: draw a guide curve and press B (or click Braid on the card)."),
    "hair_spec_card": n_("Declarative Spec-Only hair assembly (stored in the blend file for resumable iteration)."),
    "cloth_refit_card": n_("Select garment and body, then open Clothing Refit from the chat + menu."),
    "anime_card": n_("Open Angelo's Anime & Stylized card from the chat + menu to adjust style and character controls."),
    "flesh_card": n_("Select posed mesh and colliders, then open Flesh from the chat + menu."),
    "hand_grab_card": n_("Select the armature and prop mesh, then open Hand Grab from the chat + menu."),
    "shape_key_card": n_("Select the source and target meshes, then open Shape Key Toolkit from the chat + menu."),
    "anim_layers_panel": n_("Also available in the 3D Viewport sidebar (N) under Animation > Animation Layers."),
    "angelo_card": n_("Open this tool from Angelo's chat + menu or F3 search."),
}

_ADD, _OBJECT, _MESH, _POSE = ("VIEW3D_MT_add",), ("VIEW3D_MT_object",), ("VIEW3D_MT_edit_mesh",), ("VIEW3D_MT_pose",)
_PRIMITIVES = {
    "CUBE": ("mesh.primitive_cube_add", "Cube", (("size", "size"),)),
    "PLANE": ("mesh.primitive_plane_add", "Plane", (("size", "size"),)),
    "UV_SPHERE": ("mesh.primitive_uv_sphere_add", "UV Sphere", (("radius", "radius"), ("segments", "segments"),   # i18n: Blender's menu text
                                                               ("rings", "ring_count"))),
    "ICO_SPHERE": ("mesh.primitive_ico_sphere_add", "Ico Sphere", (("radius", "radius"),   # i18n: Blender's menu text
                                                                   ("subdivisions", "subdivisions"))),
    "CYLINDER": ("mesh.primitive_cylinder_add", "Cylinder", (("radius", "radius"), ("depth", "depth"),
                                                             ("segments", "vertices"))),
    "CONE": ("mesh.primitive_cone_add", "Cone", (("radius", "radius1"), ("radius_top", "radius2"), ("depth", "depth"),
                                                 ("segments", "vertices"))),
    "GRID": ("mesh.primitive_grid_add", "Grid", (("size", "size"), ("x_segments", "x_subdivisions"),
                                                 ("y_segments", "y_subdivisions"))),
    "CIRCLE": ("mesh.primitive_circle_add", "Circle", (("radius", "radius"), ("segments", "vertices"))),
    "TORUS": ("mesh.primitive_torus_add", "Torus", (("major_radius", "major_radius"), ("minor_radius", "minor_radius"),
                                                    ("major_segments", "major_segments"),
                                                    ("minor_segments", "minor_segments"))),
}
_EMPTIES = {"PLAIN_AXES": "Plain Axes", "ARROWS": "Arrows", "SINGLE_ARROW": "Single Arrow", "CIRCLE": "Circle",   # i18n: Blender's menu text
            "CUBE": "Cube", "SPHERE": "Sphere", "CONE": "Cone"}
_UNWRAP_ITEMS = {"ANGLE_BASED": "Unwrap Angle Based", "CONFORMAL": "Unwrap Conformal"}   # i18n: Blender's menu text
_APPLY_ITEMS = {(True, False, False): "Location", (False, True, False): "Rotation", (False, False, True): "Scale",
                (True, True, True): "All Transforms", (False, True, True): "Rotation & Scale"}   # i18n: Blender's menu text
_LIGHTS = ("POINT", "SUN", "SPOT", "AREA")
_SEPARATE = {"SELECTION": "SELECTED", "LOOSE": "LOOSE", "MATERIAL": "MATERIAL"}
_DELETE = {"FACES": "FACE", "FACES_ONLY": "ONLY_FACE"}
_ORIGIN = {"BOUNDS_CENTER": (("type", "ORIGIN_GEOMETRY"), ("center", "BOUNDS")),
           "MEDIAN": (("type", "ORIGIN_GEOMETRY"), ("center", "MEDIAN")), "POINT": (("type", "ORIGIN_CURSOR"),)}
_UV_PROJECT = {"CUBE": "uv.cube_project", "SPHERICAL": "uv.sphere_project"}
_UV_MAP, _UVS = ("VIEW3D_MT_uv_map",), ("IMAGE_MT_uvs",)


def _angelo_path(keys):
    return tuple(_ANGELO_PATH_LABELS[k] for k in keys)


def _angelo_route_from(spec):
    title_key, path_keys, mode, _fields, note_key = spec
    return (Route(mode=mode, title=_ANGELO_TITLES[title_key], angelo_path=_angelo_path(path_keys),
                  differs=_ANGELO_NOTES.get(note_key, "")),)


def _create_primitive(p):
    primitive = p["primitive"]
    if primitive == "PIPE":
        cyl = Route("mesh.primitive_cylinder_add", menus=_ADD + ("VIEW3D_MT_mesh_add",), item="Cylinder",
                    settings=(("outer_radius", "radius"), ("depth", "depth"), ("segments", "vertices")),
                    differs=PIPE_NOTE, step_tag="pipe_cyl")
        solidify = Route("object.modifier_add", PROPERTIES, tab="MODIFIER",
                         menus=(MODIFIER_MENU, MODIFIER_PAGE["SOLIDIFY"]),
                         properties=(("type", "SOLIDIFY"),), choice="type", step_tag="pipe_solidify")
        return (cyl, solidify)
    operator, item, settings = _PRIMITIVES[primitive]
    return (Route(operator, menus=_ADD + ("VIEW3D_MT_mesh_add",), item=item, settings=settings),)


def _create_object(p):
    kind = p["type"]
    if kind == "EMPTY":
        display = p.get("display", "PLAIN_AXES")
        return (Route("object.empty_add", menus=_ADD + ("VIEW3D_MT_empty_add",), properties=(("type", display),),
                      item=_EMPTIES[display]),)
    if kind == "TEXT":
        return (Route("object.text_add", menus=_ADD, item="Text"),)
    if kind == "CURVE":
        if p.get("shape") == "CIRCLE":
            return (Route("curve.primitive_bezier_circle_add", menus=_ADD + ("VIEW3D_MT_curve_add",), item="Circle"),)
        return (Route("curve.primitive_bezier_curve_add", menus=_ADD + ("VIEW3D_MT_curve_add",), item="Bézier"),)
    return ()


def _transform(p):
    """Move, rotate and scale are three commands by hand; only those the operation states."""
    specs = (("location", "transform.translate", "", BY_MOUSE, "builtin.move", "translate"),
             ("rotation", "transform.rotate", "", BY_MOUSE_ROTATE, "builtin.rotate", "rotate"),
             ("scale", "transform.resize", "Scale", BY_MOUSE_SCALE, "builtin.scale", "scale"))
    return tuple(Route(op, menus=_OBJECT + ("VIEW3D_MT_transform_object",), item=item, differs=differs,
                       tool_id=tool_id, step_tag=tag)
                 for field, op, item, differs, tool_id, tag in specs if p.get(field) is not None)


def _bone_set(p):
    """Pose edits happen in Pose Mode (3D Viewport G/R/S or Bone tab); rest geometry edits happen in Edit Mode."""
    found = []
    has_rest = any(p.get(k) is not None for k in ("head", "tail", "roll", "parent", "connected")) \
        or bool(p.get("unparent")) or bool(p.get("settings"))
    if has_rest:
        found.append(Route(editor=PROPERTIES, mode=EDIT, tab="BONE", title=T_BONE_REST, step_tag="rest"))
    pose_specs = (("location", "transform.translate", "", BY_MOUSE, "builtin.move", "translate"),
                  ("rotation", "transform.rotate", "", BY_MOUSE_ROTATE, "builtin.rotate", "rotate"),
                  ("scale", "transform.resize", "Scale", BY_MOUSE_SCALE, "builtin.scale", "scale"))
    for field, op, item, differs, tool_id, tag in pose_specs:
        if p.get(field) is not None:
            found.append(Route(op, VIEW_3D, POSE, menus=_POSE + ("VIEW3D_MT_transform_armature",),
                               item=item, differs=differs, tool_id=tool_id, step_tag=tag))
    if p.get("rotation_mode") is not None or bool(p.get("pose_settings")) or not found:
        found.append(Route(editor=PROPERTIES, mode=POSE, tab="BONE", title=T_POSE_BONE, step_tag="pose"))
    return tuple(found)


def _modifier_add(p):
    kind = p["type"]
    page = MODIFIER_PAGE.get(kind)
    return (Route("object.modifier_add", PROPERTIES, tab="MODIFIER",
                  menus=(MODIFIER_MENU,) + ((page,) if page else ()), properties=(("type", kind),),
                  choice="type", differs=FLESH_HINT if kind == "FLESH" else ""),)


def _bridge_fill(p):
    chosen = bool(p.get("edge_indices")) or p.get("edge_selector") is not None
    if p.get("operation") != "CAP_HOLES" or p.get("recalculate_normals", True) or not chosen:
        return ()
    return (Route("mesh.fill_holes", mode=EDIT, menus=_MESH + ("VIEW3D_MT_edit_mesh_clean",),
                  settings=(("max_hole_sides", "sides"),), differs=BY_CLICK),)


def _parent_set(p):
    if p.get("parent") is None:
        kind = "CLEAR_KEEP_TRANSFORM" if p.get("keep_transform", True) else "CLEAR"
        return (Route("object.parent_clear", menus=_OBJECT + ("VIEW3D_MT_object_parent",),
                      properties=(("type", kind),), choice="type"),)
    return (Route("object.parent_set", menus=_OBJECT + ("VIEW3D_MT_object_parent",),
                  properties=(("type", "OBJECT"),), choice="type"),)


def _transform_apply(p):
    chosen = (bool(p.get("location")), bool(p.get("rotation")), bool(p.get("scale")))
    item = _APPLY_ITEMS.get(chosen)
    if item:
        return (Route("object.transform_apply", menus=_OBJECT + ("VIEW3D_MT_object_apply",), item=item),)
    if not any(chosen):
        return ()
    first = next(name for name, on in zip(("Location", "Rotation", "Scale"), chosen) if on)   # i18n: Blender's menu text
    return (Route("object.transform_apply", menus=_OBJECT + ("VIEW3D_MT_object_apply",), item=first,
                  settings=(("location", "location"), ("rotation", "rotation"), ("scale", "scale"))),)


def _duplicate(p):
    operator = "object.duplicate_move_linked" if p.get("linked") else "object.duplicate_move"
    return (Route(operator, menus=_OBJECT, differs=BY_MOUSE),)


def _visibility(p):
    if p.get("collection") is not None or p.get("hidden") is None:
        return ()
    if p["hidden"]:
        return (Route("object.hide_view_set", menus=_OBJECT + ("VIEW3D_MT_object_showhide",),
                      properties=(("unselected", False),), item="Hide Selected"),)   # i18n: Blender's menu text
    return (Route("object.hide_view_clear", menus=_OBJECT + ("VIEW3D_MT_object_showhide",)),)


def _collection(p):
    if p.get("mode") == "UNLINK":
        return ()
    if p.get("mode") == "MOVE":
        return (Route("object.move_to_collection", menus=_OBJECT + ("VIEW3D_MT_object_collection",),
                      popup_menu="OBJECT_MT_move_to_collection"),)
    return (Route("object.link_to_collection", menus=_OBJECT + ("VIEW3D_MT_object_collection",),
                  popup_menu="OBJECT_MT_link_to_collection"),)


def _mesh_delete(p):
    kind = _DELETE.get(p.get("mode", "FACES"))
    if kind is None:
        return ()
    return (Route("mesh.delete", mode=EDIT, menus=_MESH + ("VIEW3D_MT_edit_mesh_delete",),
                  properties=(("type", kind),), choice="type", differs=BY_CLICK),)


def _mesh_recalculate_normals(p):
    inside = bool(p.get("inside", False))
    item = "Recalculate Inside" if inside else "Recalculate Outside"   # i18n: Blender's menu text
    return (Route("mesh.normals_make_consistent", mode=EDIT, menus=_MESH + ("VIEW3D_MT_edit_mesh_normals",),
                  properties=(("inside", inside),), item=item),)


def _mesh_separate(p):
    return (Route("mesh.separate", mode=EDIT, menus=_MESH,
                  properties=(("type", _SEPARATE[p.get("mode", "LOOSE")]),), choice="type", submenu=True,
                  differs=BY_CLICK),)


def _origin(p):
    mode = p.get("mode", "BOUNDS_CENTER")
    return (Route("object.origin_set", menus=_OBJECT, properties=_ORIGIN[mode], choice="type", item="Set Origin",   # i18n: Blender's menu text
                  submenu=True, differs=BY_CURSOR if mode == "POINT" else ""),)


def _uv_unwrap(p):
    return (Route("uv.unwrap", VIEW_3D, EDIT, menus=_UV_MAP, item=_UNWRAP_ITEMS[p.get("method", "ANGLE_BASED")]),)


def _uv_project(p):
    operator = _UV_PROJECT.get(p.get("method", "CUBE"))
    return (Route(operator, VIEW_3D, EDIT, menus=_UV_MAP),) if operator else ()


def _light(p):
    kind = (p.get("settings") or {}).get("light_type", "POINT")
    return (Route("object.light_add", menus=_ADD + ("VIEW3D_MT_light_add",),
                  properties=(("type", kind),) if kind in _LIGHTS else (), choice="type" if kind in _LIGHTS else ""),)


def _material_assign(p):
    if p.get("face_indices") or p.get("face_selector") is not None:
        return (Route("object.material_slot_assign", PROPERTIES, EDIT, tab="MATERIAL", differs=BY_CLICK),)
    return (Route(editor=PROPERTIES, mode=OBJECT, tab="MATERIAL", title=T_MATERIAL_ASSIGN),)


def _node_edit(p):
    editor = GEOMETRY_EDITOR if p.get("modifier") else SHADER_EDITOR
    return (Route(editor=editor, menus=("NODE_MT_add",), title=T_NODE_EDIT, differs=NODE_BY_NODE),)


def _operator_run(p):
    from . import action_operator_spec as spec
    operator = p["operator"]
    module = operator.split(".", 1)[0]
    mode = POSE if module in spec.POSE_MODULES else (EDIT if spec.edit_only(operator) else OBJECT)
    given = p.get("properties") if isinstance(p.get("properties"), dict) else {}
    properties = tuple((name, tuple(value) if isinstance(value, list) else value) for name, value in given.items())
    menus, item = _header_entry(operator, dict(properties))
    editor = UV_EDITOR if module == "uv" else (PROPERTIES if module == "constraint" else VIEW_3D)
    return (Route(operator, editor, mode, menus=menus, properties=properties, item=item,
                  settings=tuple((name, name) for name in given), tab="CONSTRAINT" if module == "constraint" else ""),)


def _header_entry(operator, properties):
    from .learn_menu_paths import PATHS
    best = None
    for menus, item, fixed in PATHS.get(operator, ()):
        if all(name in properties and properties[name] == value for name, value in fixed):
            if best is None or len(fixed) > len(best[2]):
                best = (menus, item, fixed)
    return best[:2] if best else ((), "")


def _settings(title, tab, mode=OBJECT):
    return lambda p: (Route(editor=PROPERTIES, mode=mode, tab=tab, title=title),)


def _one(*args, **kwargs):
    route = Route(*args, **kwargs)
    return lambda p: (route,)


ROUTES = {
    "create_primitive": _create_primitive, "create_object": _create_object,
    "camera_create": _one("object.camera_add", menus=_ADD + ("VIEW3D_MT_camera_add",), item="Camera"),
    "light_create": _light,
    "armature_create": _one("object.armature_add", menus=_ADD, item="Armature", differs=BONE_BY_BONE),
    "transform": _transform, "transform_apply": _transform_apply, "origin_set": _origin,
    "parent_set": _parent_set, "object_duplicate": _duplicate,
    "object_delete": _one("object.delete", menus=_OBJECT, properties=(("use_global", False),), item="Delete"),
    "object_join": _one("object.join", menus=_OBJECT),
    "object_convert": _one("object.convert", menus=_OBJECT + ("VIEW3D_MT_object_convert",),
                           properties=(("target", "MESH"),), choice="target"),
    "collection_link": _collection, "visibility_set": _visibility,
    "mesh_extrude": _one("view3d.edit_mesh_extrude_move_normal", mode=EDIT, menus=("VIEW3D_MT_edit_mesh_faces",),
                         item="Extrude Faces", differs=BY_MOUSE, tool_id="builtin.extrude_region"),   # i18n: Blender's menu text
    "mesh_inset": _one("mesh.inset", mode=EDIT, menus=("VIEW3D_MT_edit_mesh_faces",),
                       settings=(("thickness", "thickness"), ("depth", "depth"), ("individual", "use_individual"),
                                 ("use_even_offset", "use_even_offset")),
                       differs=BY_MOUSE_DRAG, tool_id="builtin.inset_faces"),
    "mesh_bevel": _one("mesh.bevel", mode=EDIT, menus=("VIEW3D_MT_edit_mesh_edges",),
                       properties=(("affect", "EDGES"),), item="Bevel Edges",   # i18n: Blender's menu text
                       settings=(("offset", "offset"), ("segments", "segments"), ("profile", "profile"),
                                 ("clamp_overlap", "clamp_overlap")),
                       differs=BY_MOUSE_DRAG, tool_id="builtin.bevel"),
    "mesh_subdivide": _one("mesh.subdivide", mode=EDIT, menus=("VIEW3D_MT_edit_mesh_edges",),
                           settings=(("cuts", "number_cuts"), ("smoothness", "smoothness")), differs=BY_CLICK),
    "mesh_merge_by_distance": _one("mesh.remove_doubles", mode=EDIT, menus=_MESH + ("VIEW3D_MT_edit_mesh_merge",),
                                   item="By Distance", settings=(("distance", "threshold"),), differs=BY_CLICK),   # i18n: Blender's menu text
    "mesh_delete": _mesh_delete, "mesh_recalculate_normals": _mesh_recalculate_normals,
    "mesh_separate": _mesh_separate, "mesh_bridge_fill": _bridge_fill,
    "modifier_add": _modifier_add, "modifier_configure": _settings(T_MODIFIER, "MODIFIER"),
    "modifier_apply": _one("object.modifier_apply", PROPERTIES, tab="MODIFIER", differs=IN_THE_STACK),
    "modifier_remove": _one("object.modifier_remove", PROPERTIES, tab="MODIFIER", differs=IN_THE_STACK),
    "modifier_move": _one("object.modifier_move_to_index", PROPERTIES, tab="MODIFIER", differs=IN_THE_STACK),
    "material_principled": _one("material.new", PROPERTIES, tab="MATERIAL"),
    "material_assign": _material_assign,
    "shader_nodes": _one(editor=SHADER_EDITOR, menus=("NODE_MT_add",), title=T_SHADER_NODES, differs=NODE_BY_NODE),
    "geometry_nodes": _one(editor=GEOMETRY_EDITOR, menus=("NODE_MT_add",), title=T_GEO_NODES, differs=NODE_BY_NODE),
    "node_edit": _node_edit, "uv_project": _uv_project, "uv_unwrap": _uv_unwrap,
    "uv_smart_project": _one("uv.smart_project", VIEW_3D, EDIT, menus=_UV_MAP, item="Smart UV Project...",   # i18n: Blender's menu text
                             settings=(("angle_limit", "angle_limit"), ("island_margin", "island_margin"),
                                       ("area_weight", "area_weight"), ("correct_aspect", "correct_aspect"),
                                       ("scale_to_bounds", "scale_to_bounds"))),
    "uv_pack": _one("uv.pack_islands", UV_EDITOR, EDIT, menus=_UVS, settings=(("margin", "margin"), ("rotate", "rotate"))),
    "constraint_add": lambda p: (Route("object.constraint_add", PROPERTIES, tab="CONSTRAINT",
                                       properties=(("type", p["type"]),), choice="type"),),
    "constraint_configure": _settings(T_CONSTRAINT, "CONSTRAINT"),
    "keyframe_insert": _one("anim.keyframe_insert", menus=_OBJECT + ("VIEW3D_MT_object_animation",),
                            item="Insert Keyframe", differs=SET_THEN_KEY),   # i18n: Blender's menu text
    "keyframe_delete": _one("anim.keyframe_delete_v3d", menus=_OBJECT + ("VIEW3D_MT_object_animation",),
                            item="Delete Keyframes..."),   # i18n: Blender's menu text
    "property_keyframe": _one("anim.keyframe_insert_button", PROPERTIES, differs=SET_THEN_KEY),
    "armature_bind": _one("object.parent_set", menus=_OBJECT + ("VIEW3D_MT_object_parent",),
                          properties=(("type", "ARMATURE_AUTO"),), choice="type", differs=AUTO_WEIGHTS),
    "shape_key_add": _one("object.shape_key_add", PROPERTIES, tab="DATA"),
    "shape_key_value": _settings(T_SHAPE_KEY, "DATA"), "property_set": _settings(T_SETTINGS, ""),
    "camera_configure": _settings(T_CAMERA, "DATA"), "light_configure": _settings(T_LIGHT, "DATA"),
    "world_configure": _settings(T_WORLD, "WORLD"), "bone_set": _bone_set,
    "particle_set": _settings(T_PARTICLES, "PARTICLES"), "operator_run": _operator_run,
    **{kind: (lambda spec: (lambda _p: _angelo_route_from(spec)))(spec) for kind, spec in _angelo.ANGELO_EXACT.items()},
}

NO_ROUTE = {
    "mesh_bend": OWN_TOOL, "create_object": OWN_TOOL, "uv_project": OWN_TOOL,
    "collection_link": IN_A_FIELD, "visibility_set": IN_A_FIELD, "object_rename": IN_A_FIELD,
    "action_set": IN_A_FIELD, "curve_points": BY_DRAWING, "batch": AS_A_PATTERN, "transform": IN_A_FIELD,
    **dict.fromkeys(("keyframe_edit", "keyframe_copy", "keyframe_configure", "fcurve_modifier",
                     "marker_edit", "nla_edit", "nla_push_down"), KEY_BY_KEY),
    **dict.fromkeys(("create_lathe", "create_sweep", "material_pbr_preset", "mesh_cleanup",
                     "object_place_on_surface", "scene_studio_setup",
                     "mesh_bridge_fill", "mesh_boolean", "object_align"), OWN_TOOL),
    **dict.fromkeys(("object_arrange", "pattern_linear", "pattern_radial"), AS_A_PATTERN),
}


def _wrapped(kind, operator):
    wrapped_ui = _angelo.wrapped_spec(kind)
    path = _angelo_path(wrapped_ui[0]) if wrapped_ui else ()
    menus, item = _header_entry(operator, {})
    return lambda p: (Route(operator, VIEW_3D, OBJECT, menus=menus, item=item, angelo_path=path),)


def _add_wrapped():
    from .wrapped_op_kinds import agent_declarations
    ROUTES.update({kind: _wrapped(kind, item["operator"]) for kind, item in agent_declarations().items()})


_add_wrapped()


def _arrange_reason(p):
    return OWN_TOOL if p.get("mode") == "MIRROR_GEOMETRY" and p.get("merge_into_target") else None


REASONS = {"object_arrange": _arrange_reason}


@dataclass(frozen=True)
class Hand:
    routes: tuple = ()   # The commands a person runs, in order.
    reason: str = ""     # n_: why there is none, when ``routes`` is empty.


def hand(operation):
    """How a person does ``operation`` by hand: its routes, Angelo UI card, or the reason there is no single command."""
    kind = operation.get("kind") if isinstance(operation, dict) else None
    parameters = operation.get("parameters") if isinstance(operation, dict) else None
    build = ROUTES.get(kind)
    if build is not None and isinstance(parameters, dict):
        try:
            routes = tuple(build(parameters))
        except (KeyError, TypeError, AttributeError):
            routes = ()
        if routes:
            return Hand(routes)
    if build is None and kind not in NO_ROUTE:
        prefixed = _angelo.prefix_spec(kind)
        if prefixed is not None:
            return Hand(_angelo_route_from(prefixed))
    reason = REASONS[kind](parameters) if kind in REASONS and isinstance(parameters, dict) else None
    return Hand(reason=reason or NO_ROUTE.get(kind, OWN_TOOL))


def answered():
    """Every kind this table answers, with a route or a reason."""
    return frozenset(ROUTES) | frozenset(NO_ROUTE)
