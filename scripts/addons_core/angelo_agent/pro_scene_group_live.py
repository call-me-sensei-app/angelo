# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Open/Close Group isolation mode + live depsgraph Collection Modifier auto-sync."""

import json

import bpy

GROUP_MODS_PROP = "angelo_group_mods_v1"
_DEPSGRAPH_HANDLER_INSTALLED = False
_TRACKED_MOD_COLS = None  # None => rescan once; set of collection names carrying GROUP_MODS_PROP


def _invalidate_tracked_cols(*_args):
    global _TRACKED_MOD_COLS
    _TRACKED_MOD_COLS = None


def apply_group_open_close(scene, gname, op, undo_journal=None):
    """Toggle Open/Close Group isolation or bounding-box visibility on ``gname``."""
    grp = scene.objects.get(gname)
    if grp is None:
        return {"group": gname, "status": "NOT_FOUND"}
    children = [o for o in scene.objects if o.parent == grp]
    if op == "TOGGLE_GROUP_BBOX":
        cur = bool(grp.get("angelo_group_bbox_visible", True))
        grp["angelo_group_bbox_visible"] = not cur
        return {"group": grp.name, "bbox_visible": not cur}

    opening = (op == "OPEN_GROUP")
    prev_open = bool(grp.get("angelo_group_open", False))
    prev_states = [(o.name, bool(o.hide_select)) for o in children]
    grp["angelo_group_open"] = opening
    grp.empty_display_type = "CUBE" if opening else "PLAIN_AXES"
    for o in children:
        # Closed groups lock children against accidental stray drags; Open groups allow free member editing
        o.hide_select = not opening
    if undo_journal is not None:
        gn = grp.name
        def _rb_oc(g_nm=gn, po=prev_open, st=prev_states):
            g = bpy.data.objects.get(g_nm)
            if g is not None:
                g["angelo_group_open"] = po
                g.empty_display_type = "CUBE" if po else "PLAIN_AXES"
            for on, hs in st:
                ob = bpy.data.objects.get(on)
                if ob is not None:
                    ob.hide_select = hs
        undo_journal.append(_rb_oc)
    return {"group": grp.name, "group_open": opening, "member_count": len(children)}


def record_collection_modifier_recipe(col, mtype, mp):
    if col is None:
        return
    raw = col.get(GROUP_MODS_PROP)
    recipes = json.loads(raw) if isinstance(raw, str) and raw.startswith("{") else {}
    recipes[mtype] = dict(mp)
    col[GROUP_MODS_PROP] = json.dumps(recipes)
    if _TRACKED_MOD_COLS is not None:
        _TRACKED_MOD_COLS.add(col.name)


def _sync_collection_mods_on_depsgraph(_scene, depsgraph=None):
    global _TRACKED_MOD_COLS
    from . import edit_tool_hold
    if not bpy.app.background and edit_tool_hold.running():
        return
    if _TRACKED_MOD_COLS is None:
        _TRACKED_MOD_COLS = {
            c.name for c in bpy.data.collections
            if isinstance(c.get(GROUP_MODS_PROP), str) and c.get(GROUP_MODS_PROP).startswith("{")
        }
    if not _TRACKED_MOD_COLS:
        return
    if depsgraph is not None:
        updates = getattr(depsgraph, "updates", None)
        if updates is not None and not any(
            getattr(getattr(u, "id", None), "id_type", None) in ("COLLECTION", "SCENE", "OBJECT", None)
            for u in updates
        ):
            return
    from .pro_scene_ops import _apply_modifier_params
    stale = []
    for cname in tuple(_TRACKED_MOD_COLS):
        col = bpy.data.collections.get(cname)
        if col is None:
            stale.append(cname)
            continue
        raw = col.get(GROUP_MODS_PROP)
        if not isinstance(raw, str) or not raw.startswith("{"):
            stale.append(cname)
            continue
        try:
            recipes = json.loads(raw)
        except Exception:
            continue
        for obj in col.objects:
            if obj.type != "MESH":
                continue
            for mtype, mp in recipes.items():
                mname = f"Angelo_Grp_{mtype}"
                if mname not in obj.modifiers:
                    try:
                        md = obj.modifiers.new(mname, mtype)
                        _apply_modifier_params(md, mtype, mp)
                    except Exception:
                        pass
    for cname in stale:
        _TRACKED_MOD_COLS.discard(cname)


def ensure_group_depsgraph_sync():
    global _DEPSGRAPH_HANDLER_INSTALLED
    if _DEPSGRAPH_HANDLER_INSTALLED:
        return True
    if _sync_collection_mods_on_depsgraph not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(_sync_collection_mods_on_depsgraph)
    if _invalidate_tracked_cols not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_invalidate_tracked_cols)
    _DEPSGRAPH_HANDLER_INSTALLED = True
    return True
