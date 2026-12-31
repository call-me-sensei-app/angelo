# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native Blender 5.3 AngeloSimNodeTree, typed sockets, 16-node editor UI & bidirectional IR sync."""

import json
import bpy

from ...ui_text import iface_, n_, rpt_
from .ir import (
    plan_simulation, read_results_store, read_scene_pipeline_ir,
    sync_ir_from_scene, write_scene_pipeline_ir,
)
from .spec import (
    DEFAULT_SIM_TREE_NAME, NODE_CATALOG, NODE_CATEGORY_ORDER,
    SCENE_TREE_PROP, SIM_TREE_IDNAME, SOCKET_SPECS,
)

_SYNCING = False
_NODE_CLASSES = []
_SOCKET_CLASSES = []
_CATEGORIES_REGISTERED = False
_CAT_ID = "ANGELO_SIM_PIPELINE_CATS"
_PANEL_PLAN_CACHE = {}


def _resolve_owner_scene(ntree, context=None):
    """Resolve the exact Scene owning ``ntree`` by live SCENE_TREE_PROP reference (rename-safe across scenes!)."""
    if ntree is not None:
        for sc in getattr(bpy.data, "scenes", ()):
            if str(sc.get(SCENE_TREE_PROP) or "").strip() == ntree.name:
                ntree["angelo_owner_scene_name"] = sc.name
                return sc
        owner = str(ntree.get("angelo_owner_scene_name") or "").strip()
        if owner and owner in bpy.data.scenes:
            cand = bpy.data.scenes[owner]
            ct = str(cand.get(SCENE_TREE_PROP) or "").strip()
            if not ct or ct == ntree.name: return cand
    return getattr(context, "scene", None) if context is not None else getattr(bpy.context, "scene", None)


class AngeloSimNodeTree(bpy.types.NodeTree):
    bl_idname = SIM_TREE_IDNAME
    bl_label = "Angelo Simulation Pipeline"
    bl_icon = "MOD_CLOTH"


def _make_socket_cls(stype_key, spec):
    col, unit, lbl = tuple(spec["color"]), spec["unit"], spec["label"]
    class _SimSocket(bpy.types.NodeSocket):
        bl_idname, bl_label = spec["bl_idname"], lbl
        def draw(self, _context, layout, _node, text):
            layout.label(text=f"{text} ({unit})" if unit and unit != "1" else text)
        def draw_color(self, _context, _node):
            return col
    _SimSocket.__name__ = spec["bl_idname"]
    return _SimSocket


_SOCKET_CLASSES.extend(_make_socket_cls(k, s) for k, s in SOCKET_SPECS.items())


def _on_node_prop_update(node, context):
    """Sync parameter edits back to owning scene Pipeline IR WITHOUT ever auto-baking simulations."""
    if _SYNCING:
        return
    ntree = getattr(node, "id_data", None)
    scene = _resolve_owner_scene(ntree, context)
    if scene is not None and ntree is not None and getattr(ntree, "bl_idname", "") == SIM_TREE_IDNAME:
        sync_nodetree_to_ir(scene, ntree)


class _AngeloSimNodeBase(bpy.types.Node):
    @classmethod
    def poll(cls, ntree):
        return getattr(ntree, "bl_idname", "") == SIM_TREE_IDNAME

    def init(self, _context):
        cat = NODE_CATALOG[self.angelo_node_type]
        self.label = cat["label"]
        self.use_custom_color = True
        col_map = {"INPUTS": (0.14, 0.28, 0.24), "TAILOR": (0.34, 0.22, 0.12), "AIRFLOW": (0.12, 0.24, 0.36), "SOLVERS": (0.28, 0.16, 0.34), "OUTPUTS": (0.22, 0.28, 0.16)}
        self.color = col_map.get(cat["category"], (0.22, 0.22, 0.24))
        for s in cat["inputs"]:
            sock = self.inputs.new(SOCKET_SPECS[s["type"]]["bl_idname"], s["label"], identifier=s["name"])
            if s.get("multi") and hasattr(sock, "link_limit"):
                sock.link_limit = 64
        for s in cat["outputs"]:
            self.outputs.new(SOCKET_SPECS[s["type"]]["bl_idname"], s["label"], identifier=s["name"])

    def update(self):
        if _SYNCING:
            return
        ntree = getattr(self, "id_data", None)
        scene = _resolve_owner_scene(ntree)
        if scene is not None and ntree is not None and getattr(ntree, "bl_idname", "") == SIM_TREE_IDNAME:
            sync_nodetree_to_ir(scene, ntree)

    def draw_buttons(self, _context, layout):
        if hasattr(self, "target_object") and self.angelo_node_type in ("GARMENT_INPUT", "BODY_COLLIDER", "HAIR_GROOM", "AIR_NOZZLE", "WAIST_HOLD", "TRIM_TACK"):
            row = layout.row(align=True)
            row.prop(self, "target_object", text="")
            if self.target_object:
                row.operator("angelo.sim_pipeline_select_object", text="", icon="RESTRICT_SELECT_OFF").object_name = self.target_object
        for pname in getattr(self, "_ui_props", ()):
            if hasattr(self, pname):
                layout.prop(self, pname)


def _make_node_cls(ntype_key, spec):
    attrs = {
        "bl_idname": f"AngeloSimNode_{ntype_key}", "bl_label": spec["label"],
        "bl_width_default": 210.0, "angelo_node_type": ntype_key,
        "__annotations__": {
            "angelo_node_id": bpy.props.StringProperty(name="Node ID", default=""),
            "angelo_params_json": bpy.props.StringProperty(name="Extra Params JSON", default="{}"),
            "target_object": bpy.props.StringProperty(name="Object", default="", update=_on_node_prop_update),
        },
        "_ui_props": (),
    }
    ui_props = []
    skip_k = {"object", "body_object", "tack_object", "nodes", "recipe_nodes", "recipe_links", "ambient_wind", "position", "origin", "direction", "velocity_mps"}
    for k, v in spec["defaults"].items():
        if k in skip_k or len(ui_props) >= 4:
            continue
        pname, plbl = f"p_{k}", k.replace("_", " ").title()
        if isinstance(v, bool): prop = bpy.props.BoolProperty(name=plbl, default=v, update=_on_node_prop_update)
        elif isinstance(v, int): prop = bpy.props.IntProperty(name=plbl, default=v, update=_on_node_prop_update)
        elif isinstance(v, float): prop = bpy.props.FloatProperty(name=plbl, default=v, update=_on_node_prop_update)
        elif isinstance(v, str): prop = bpy.props.StringProperty(name=plbl, default=v, update=_on_node_prop_update)
        else: continue
        attrs["__annotations__"][pname] = prop
        ui_props.append(pname)
    attrs["_ui_props"] = tuple(ui_props)
    return type(f"AngeloSimNode_{ntype_key}", (_AngeloSimNodeBase,), attrs)


_NODE_CLASSES.extend(_make_node_cls(k, s) for k, s in NODE_CATALOG.items())


def _tree_owned_by_other_scene(nt, scene):
    """Return True if ``nt`` is currently referenced or owned by another live scene (rename-safe!)."""
    if nt is None or scene is None:
        return False
    for sc in getattr(bpy.data, "scenes", ()):
        if sc is not scene and str(sc.get(SCENE_TREE_PROP) or "").strip() == nt.name:
            return True
    # If ``scene`` itself points to ``nt`` via SCENE_TREE_PROP (and no other scene does), ``scene`` is the authoritative owner!
    if str(scene.get(SCENE_TREE_PROP) or "").strip() == nt.name:
        return False
    owner = str(nt.get("angelo_owner_scene_name") or "").strip()
    if owner and owner != scene.name:
        osc = bpy.data.scenes.get(owner)
        if osc is not None and osc is not scene:
            return True
    return False


def get_or_create_sim_nodetree(name=None, *, scene=None):
    """Resolve or create a per-scene owned AngeloSimNodeTree (never collides across multiple or renamed scenes)."""
    if not getattr(AngeloSimNodeTree, "is_registered", False):
        register()
    if scene is not None and not name:
        saved_nm = str(scene.get(SCENE_TREE_PROP) or "").strip()
        if saved_nm:
            nt = bpy.data.node_groups.get(saved_nm)
            if nt is not None and getattr(nt, "bl_idname", "") == SIM_TREE_IDNAME and not _tree_owned_by_other_scene(nt, scene):
                nt["angelo_owner_scene_name"] = scene.name
                return nt
        existing_def = bpy.data.node_groups.get(DEFAULT_SIM_TREE_NAME)
        if existing_def is not None and getattr(existing_def, "bl_idname", "") == SIM_TREE_IDNAME and not _tree_owned_by_other_scene(existing_def, scene):
            existing_def["angelo_owner_scene_name"] = scene.name
            scene[SCENE_TREE_PROP] = existing_def.name
            return existing_def
        cand_name = DEFAULT_SIM_TREE_NAME if existing_def is None else f"{DEFAULT_SIM_TREE_NAME}_{scene.name}"
        nt = bpy.data.node_groups.new(name=cand_name, type=SIM_TREE_IDNAME)
        nt["angelo_owner_scene_name"] = scene.name
        scene[SCENE_TREE_PROP] = nt.name
        return nt
    eff_name = name or DEFAULT_SIM_TREE_NAME
    nt = bpy.data.node_groups.get(eff_name)
    if nt is not None and getattr(nt, "bl_idname", "") == SIM_TREE_IDNAME:
        if scene is not None:
            nt["angelo_owner_scene_name"] = scene.name
            scene[SCENE_TREE_PROP] = nt.name
        return nt
    nt = bpy.data.node_groups.new(name=eff_name, type=SIM_TREE_IDNAME)
    if scene is not None:
        nt["angelo_owner_scene_name"] = scene.name
        scene[SCENE_TREE_PROP] = nt.name
    return nt


def sync_ir_to_nodetree(scene, tree_name=None, *, ir=None):
    """Project canonical Pipeline IR onto scene-owned ``AngeloSimNodeTree``, preserving artist node positions."""
    global _SYNCING
    if _SYNCING:
        return None
    _SYNCING = True
    try:
        src_ir = ir if isinstance(ir, dict) else (read_scene_pipeline_ir(scene) or sync_ir_from_scene(scene))
        nt = get_or_create_sim_nodetree(tree_name, scene=scene)
        _PANEL_PLAN_CACHE.pop(scene.name if scene is not None else "", None)
        existing_pos = {}
        for nd in list(nt.nodes):
            nid = getattr(nd, "angelo_node_id", "") or nd.name
            existing_pos[nid] = (float(nd.location.x), float(nd.location.y))
        nt.links.clear()
        nt.nodes.clear()

        col_rows = {}
        created = {}
        for nrec in (src_ir.get("nodes") or ()):
            ntype = str(nrec.get("type", "")).upper()
            if ntype not in NODE_CATALOG:
                continue
            nid = str(nrec["id"])
            nd = nt.nodes.new(f"AngeloSimNode_{ntype}")
            nd.name = nid
            nd.angelo_node_id = nid
            nd.label = str(nrec.get("label") or NODE_CATALOG[ntype]["label"])
            nd.mute = bool(nrec.get("muted", False))
            params = dict(NODE_CATALOG[ntype]["defaults"])
            params.update(nrec.get("params") or {})
            obj_val = params.get("object") or params.get("body_object") or params.get("tack_object") or ""
            nd.target_object = str(obj_val)
            for pname in getattr(nd, "_ui_props", ()):
                pk = pname[2:]
                if pk in params:
                    try: setattr(nd, pname, params[pk])
                    except Exception: pass
            nd.angelo_params_json = json.dumps(params, sort_keys=True)
            pos = nrec.get("position")
            if isinstance(pos, (list, tuple)) and len(pos) >= 2:
                nd.location = (float(pos[0]), float(pos[1]))
            elif nid in existing_pos:
                nd.location = existing_pos[nid]
            else:
                col = int(NODE_CATALOG[ntype]["column"])
                row = col_rows.get(col, 0)
                col_rows[col] = row + 1
                nd.location = (col * 280.0, -row * 210.0)
            created[nid] = nd

        for lk in (src_ir.get("links") or ()):
            fn, fs = created.get(str(lk.get("from_node"))), str(lk.get("from_socket"))
            tn, ts = created.get(str(lk.get("to_node"))), str(lk.get("to_socket"))
            if fn is None or tn is None:
                continue
            osock = next((s for s in fn.outputs if s.identifier == fs), None)
            isock = next((s for s in tn.inputs if s.identifier == ts), None)
            if osock is not None and isock is not None:
                try: nt.links.new(osock, isock)
                except Exception: pass
        return nt
    finally:
        _SYNCING = False


def sync_nodetree_to_ir(scene, ntree):
    """Read artist edits from ``AngeloSimNodeTree`` back into ``scene['angelo_sim_pipeline_v1']`` & airflow recipe."""
    global _SYNCING
    if _SYNCING or scene is None or ntree is None:
        return None
    _SYNCING = True
    try:
        prev = read_scene_pipeline_ir(scene) or sync_ir_from_scene(scene)
        nodes_out = []
        id_map = {}
        for idx, nd in enumerate(ntree.nodes):
            ntype = getattr(nd, "angelo_node_type", None)
            if ntype not in NODE_CATALOG:
                continue
            nid = str(getattr(nd, "angelo_node_id", "") or nd.name or f"{ntype.lower()}_{idx}")
            nd.angelo_node_id = nid
            id_map[nd] = nid
            try:
                params = json.loads(str(getattr(nd, "angelo_params_json", "{}") or "{}"))
                if not isinstance(params, dict):
                    params = {}
            except (ValueError, TypeError):
                params = {}
            dflt = NODE_CATALOG[ntype]["defaults"]
            merged = dict(dflt)
            merged.update(params)
            if "object" in dflt:
                merged["object"] = str(nd.target_object)
            elif "body_object" in dflt:
                merged["body_object"] = str(nd.target_object)
            elif "tack_object" in dflt:
                merged["tack_object"] = str(nd.target_object)
            for pname in getattr(nd, "_ui_props", ()):
                pk = pname[2:]
                if hasattr(nd, pname):
                    merged[pk] = getattr(nd, pname)
            nodes_out.append({
                "id": nid, "type": ntype, "label": str(nd.label or NODE_CATALOG[ntype]["label"]),
                "params": merged, "muted": bool(nd.mute),
                "position": [round(float(nd.location.x), 1), round(float(nd.location.y), 1)],
            })
        links_out = []
        for lk in ntree.links:
            fn = id_map.get(lk.from_node)
            tn = id_map.get(lk.to_node)
            if fn and tn:
                links_out.append({
                    "from_node": fn, "from_socket": str(lk.from_socket.identifier),
                    "to_node": tn, "to_socket": str(lk.to_socket.identifier),
                })
        next_ir = {
            "schema_version": prev.get("schema_version", 1),
            "graph_id": prev.get("graph_id", "sim_pipeline"),
            "revision": int(prev.get("revision", 1)) + 1,
            "nodes": nodes_out,
            "links": links_out,
        }
        write_scene_pipeline_ir(scene, next_ir)
        _PANEL_PLAN_CACHE.pop(scene.name, None)
        from .ops import sync_ir_airflow_to_scene
        sync_ir_airflow_to_scene(scene, next_ir)
        # Propagate any Save-As foreign cache_path purge back into open node JSON so later edits cannot resurrect it!
        ir_by_id = {str(n["id"]): n for n in next_ir["nodes"]}
        for nd in ntree.nodes:
            n_ir = ir_by_id.get(str(getattr(nd, "angelo_node_id", "") or ""))
            if n_ir is not None and n_ir.get("type") in ("AIR_DOMAIN", "FLOW_VIEW_OUTPUT") and not (n_ir.get("params") or {}).get("cache_path"):
                if hasattr(nd, "p_cache_path") and getattr(nd, "p_cache_path", ""): nd.p_cache_path = ""
                try:
                    pj = json.loads(str(getattr(nd, "angelo_params_json", "{}") or "{}"))
                    if isinstance(pj, dict) and pj.get("cache_path"):
                        pj["cache_path"] = ""; nd.angelo_params_json = json.dumps(pj, sort_keys=True)
                except (ValueError, TypeError): pass
        return next_ir
    finally:
        _SYNCING = False


class ANGELO_OT_sim_pipeline_open(bpy.types.Operator):
    """Open and sync the native Angelo Simulation Pipeline Node Editor."""
    bl_idname = "angelo.sim_pipeline_open"
    bl_label = "Open Simulation Node Graph"
    bl_options = {"REGISTER"}

    def execute(self, context):
        scene = context.scene
        ir = sync_ir_from_scene(scene)
        write_scene_pipeline_ir(scene, ir)
        nt = sync_ir_to_nodetree(scene, ir=ir)
        switched = False
        win = getattr(context, "window", None)
        scr = getattr(win, "screen", None) if win is not None else None
        if scr is not None:
            for area in scr.areas:
                if area.type == "NODE_EDITOR":
                    area.ui_type = SIM_TREE_IDNAME
                    if area.spaces.active is not None:
                        area.spaces.active.node_tree = nt
                    switched = True
                    break
        if switched:
            self.report({"INFO"}, rpt_("Opened simulation node graph '{name}' ({n} nodes)", name=nt.name, n=len(nt.nodes)))
        else:
            self.report({"INFO"}, rpt_("Synced simulation node graph '{name}' ({n} nodes); switch an editor to Angelo Simulation Pipeline to view", name=nt.name, n=len(nt.nodes)))
        return {"FINISHED"}


class ANGELO_OT_sim_pipeline_sync(bpy.types.Operator):
    bl_idname, bl_label, bl_options = "angelo.sim_pipeline_sync", "Sync Pipeline Graph", {"REGISTER", "UNDO"}
    def execute(self, context):
        ir = sync_ir_from_scene(context.scene)
        write_scene_pipeline_ir(context.scene, ir)
        nt = sync_ir_to_nodetree(context.scene, ir=ir)
        self.report({"INFO"}, rpt_("Synced {n} pipeline nodes", n=len(nt.nodes)))
        return {"FINISHED"}


class ANGELO_OT_sim_pipeline_validate(bpy.types.Operator):
    bl_idname, bl_label, bl_options = "angelo.sim_pipeline_validate", "Validate & Plan Pipeline", {"REGISTER"}
    def execute(self, context):
        ir = read_scene_pipeline_ir(context.scene) or sync_ir_from_scene(context.scene)
        plan = plan_simulation(ir, scene=context.scene)
        if not plan["valid"]:
            blocker_msg = "; ".join(plan["blockers"][:3])
            self.report({"ERROR"}, blocker_msg)
            return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Pipeline valid: ~{tris} tris, {mb} MB, {d} dirty nodes", tris=plan["estimated_peak_tris"], mb=plan["estimated_memory_mb"], d=len(plan["dirty_nodes"])))
        return {"FINISHED"}


class ANGELO_OT_sim_pipeline_select_object(bpy.types.Operator):
    bl_idname, bl_label, bl_options = "angelo.sim_pipeline_select_object", "Select Node Object in Viewport", {"REGISTER", "UNDO"}
    object_name: bpy.props.StringProperty(name="Object Name", default="")
    def execute(self, context):
        obj = context.scene.objects.get(self.object_name) if self.object_name else None
        if obj is None:
            self.report({"WARNING"}, rpt_("Object '{name}' not found in scene", name=self.object_name))
            return {"CANCELLED"}
        for o in list(context.selected_objects): o.select_set(False)
        obj.select_set(True); context.view_layer.objects.active = obj
        return {"FINISHED"}


class ANGELO_OT_sim_pipeline_run(bpy.types.Operator):
    bl_idname, bl_label, bl_options = "angelo.sim_pipeline_run", "Run Simulation Pipeline", {"REGISTER", "UNDO"}
    def execute(self, context):
        from .ops import execute_pipeline_graph
        try: res = execute_pipeline_graph(context.scene, view_layer=context.view_layer)
        except Exception as err: self.report({"ERROR"}, str(err)); return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Simulation pipeline complete (solve {sid})", sid=res.get("solve_id", "")))
        return {"FINISHED"}


class ANGELO_OT_sim_pipeline_restore_result(bpy.types.Operator):
    bl_idname, bl_label, bl_options = "angelo.sim_pipeline_restore_result", "Restore Previous Result", {"REGISTER", "UNDO"}
    result_id: bpy.props.StringProperty(name="Result ID", default="")
    def execute(self, context):
        from .ops import restore_result_by_id
        try: res = restore_result_by_id(context.scene, self.result_id or None, sync_node_tree=True)
        except Exception as err: self.report({"ERROR"}, str(err)); return {"CANCELLED"}
        self.report({"INFO"}, rpt_("Restored pipeline snapshot {sid}", sid=res.get("restored_solve_id", "")))
        return {"FINISHED"}


class ANGELO_PT_sim_pipeline_panel(bpy.types.Panel):
    """Sidebar controls for Angelo Simulation Pipeline NodeTree."""
    bl_label = "Angelo Sim Pipeline"
    bl_idname = "ANGELO_PT_sim_pipeline_panel"
    bl_space_type = "NODE_EDITOR"
    bl_region_type = "UI"
    bl_category = "Angelo Sim"

    @classmethod
    def poll(cls, context):
        sd = getattr(context, "space_data", None)
        return sd is not None and getattr(sd, "tree_type", "") == SIM_TREE_IDNAME

    def draw(self, context):
        lay = self.layout
        sc = context.scene
        ir = read_scene_pipeline_ir(sc) or sync_ir_from_scene(sc)
        results = read_results_store(sc)
        ckey = (sc.name, int(ir.get("revision", 0)), len(sc.objects), len(results))
        cached = _PANEL_PLAN_CACHE.get(sc.name)
        if cached is not None and cached[0] == ckey:
            plan = cached[1]
        else:
            plan = plan_simulation(ir, scene=sc)
            _PANEL_PLAN_CACHE[sc.name] = (ckey, plan)
        box = lay.box()
        box.label(text=iface_("Valid ({n} nodes)", n=len(ir.get("nodes") or ())) if plan["valid"] else iface_("Invalid ({n} blockers)", n=len(plan["blockers"])),
                  icon="CHECKMARK" if plan["valid"] else "ERROR")
        box.label(text=iface_("Est: {t} tris | {mb} MB | {d} dirty", t=plan["estimated_peak_tris"], mb=plan["estimated_memory_mb"], d=len(plan["dirty_nodes"])))
        col = lay.column(align=True)
        col.operator("angelo.sim_pipeline_run", icon="PLAY")
        row = col.row(align=True)
        row.operator("angelo.sim_pipeline_validate", text=n_("Validate"), icon="CHECKMARK")
        row.operator("angelo.sim_pipeline_sync", text=n_("Sync"), icon="FILE_REFRESH")
        if results:
            rbox = lay.box()
            rbox.label(text=iface_("Recorded Solves ({n})", n=len(results)), icon="TIME")
            for rec in results[-4:][::-1]:
                rrow = rbox.row(align=True)
                rrow.label(text=f"{rec.get('solve_id', '?')} (r{rec.get('revision', 1)})")
                rrow.operator("angelo.sim_pipeline_restore_result", text="", icon="LOOP_BACK").result_id = str(rec.get("solve_id", ""))


_OP_AND_PANEL_CLASSES = (
    ANGELO_OT_sim_pipeline_open, ANGELO_OT_sim_pipeline_sync, ANGELO_OT_sim_pipeline_validate,
    ANGELO_OT_sim_pipeline_select_object, ANGELO_OT_sim_pipeline_run,
    ANGELO_OT_sim_pipeline_restore_result, ANGELO_PT_sim_pipeline_panel,
)


def register():
    global _CATEGORIES_REGISTERED
    for cls in (AngeloSimNodeTree, *_SOCKET_CLASSES, *_NODE_CLASSES, *_OP_AND_PANEL_CLASSES):
        if not getattr(cls, "is_registered", False): bpy.utils.register_class(cls)
    try:
        import nodeitems_utils
        from nodeitems_utils import NodeCategory, NodeItem
        class _AngeloSimCategory(NodeCategory):
            @classmethod
            def poll(cls, context): return getattr(context.space_data, "tree_type", "") == SIM_TREE_IDNAME
        cats = [
            _AngeloSimCategory(f"ANGELO_SIM_{ck}", cl, items=its)
            for ck, cl in NODE_CATEGORY_ORDER
            if (its := [NodeItem(f"AngeloSimNode_{nk}") for nk, sp in NODE_CATALOG.items() if sp["category"] == ck])
        ]
        nodeitems_utils.register_node_categories(_CAT_ID, cats)
        _CATEGORIES_REGISTERED = True
    except Exception: _CATEGORIES_REGISTERED = False


def unregister():
    global _CATEGORIES_REGISTERED
    if _CATEGORIES_REGISTERED:
        try:
            import nodeitems_utils; nodeitems_utils.unregister_node_categories(_CAT_ID)
        except Exception: pass
        _CATEGORIES_REGISTERED = False
    for cls in reversed((AngeloSimNodeTree, *_SOCKET_CLASSES, *_NODE_CLASSES, *_OP_AND_PANEL_CLASSES)):
        try: bpy.utils.unregister_class(cls)
        except Exception: pass
