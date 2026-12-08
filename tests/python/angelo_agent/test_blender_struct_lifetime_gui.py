# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""RNA wrappers retained by real collection importer and editor search draws expire with their UI allocations."""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import traceback
from pathlib import Path

import bpy

import qa_boot


OUT = Path(os.environ["ANGELO_QA_DIR"])
operator_draws = []
search_draws = []


class ANGELO_OT_lifetime_import(bpy.types.Operator):
    bl_idname = "angelo.lifetime_import"
    bl_label = "Lifetime Import Fixture"
    bl_description = ""
    filepath: bpy.props.StringProperty(subtype='FILE_PATH')

    def execute(self, _context):
        return {'FINISHED'}

    def draw(self, _context):
        uid = self.session_uid
        operator_draws.append((self, uid, self.session_uid))
        self.layout.label(text="Importer settings")


class ANGELO_FH_lifetime_import(bpy.types.FileHandler):
    bl_idname = "ANGELO_FH_lifetime_import"
    bl_label = "Lifetime Import Fixture"
    bl_import_operator = "angelo.lifetime_import"
    bl_file_extensions = ".lifetimefixture"
    bl_collection_import_enabled = True

    @classmethod
    def poll_drop(cls, _context):
        return False


def record_search(panel, context):
    area, space = context.area, context.space_data
    search_draws.append((area, area.session_uid, space, space.session_uid))
    panel.layout.label(text="Search lifetime fixture")


class ANGELO_PT_lifetime_properties(bpy.types.Panel):
    bl_label = "Search Lifetime Fixture"
    bl_description = ""
    bl_space_type, bl_region_type, bl_context = 'PROPERTIES', 'WINDOW', 'scene'
    draw = record_search


class ANGELO_PT_lifetime_preferences(bpy.types.Panel):
    bl_label = "Search Lifetime Fixture"
    bl_description = ""
    bl_space_type, bl_region_type, bl_context = 'PREFERENCES', 'WINDOW', 'editing'
    draw = record_search


class ANGELO_PT_lifetime_sidebar(bpy.types.Panel):
    bl_label = "Search Lifetime Fixture"
    bl_space_type, bl_region_type, bl_category = 'VIEW_3D', 'UI', 'Lifetime'
    draw = record_search


def redraw(window, area):
    area.tag_redraw()
    with bpy.context.temp_override(window=window, area=area):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)


def expired(wrapper):
    try:
        wrapper.session_uid
    except ReferenceError:
        return True
    return False


def check_importer(window, area):
    area.type = 'PROPERTIES'
    collection = bpy.data.collections.new("Lifetime Fixture Collection")
    window.scene.collection.children.link(collection)
    window.view_layer.update()
    window.view_layer.active_layer_collection = window.view_layer.layer_collection.children[collection.name]
    redraw(window, area)  # Populate the new editor's available tabs and context data.
    area.spaces.active.context = 'COLLECTION'
    redraw(window, area)
    filepath = str(OUT / "fixture.lifetimefixture")
    with bpy.context.temp_override(window=window, area=area):
        assert bpy.ops.collection.importer_add('EXEC_DEFAULT', name=ANGELO_FH_lifetime_import.bl_idname,
                                               filepath=filepath) == {'FINISHED'}
    collection.importer.is_open = True
    redraw(window, area)
    assert operator_draws, "Importer draw did not run"
    op, uid, live_uid = operator_draws[-1]
    assert uid == live_uid and uid > 0 and op.session_uid == uid

    start = len(operator_draws)
    redraw(window, area)
    assert len(operator_draws) > start, "No fresh temporary operator after redraw"
    assert expired(op), "The old operator survived teardown"
    assert all(new_uid != uid for _, new_uid, _ in operator_draws[start:])
    assert collection.importer.filepath == filepath, "Borrowed importer properties changed"
    return len(operator_draws)


def check_search(window, area, search_owner, *, copies_space=True):
    live_area_uid, live_space_uid = area.session_uid, area.spaces.active.session_uid
    areas_seen, spaces_seen = set(), set()
    for query in ("zz lifetime first scan zz", "zz lifetime second scan zz"):
        search_draws.clear()
        search_owner.search_filter = query
        redraw(window, area)
        temporary = [draw for draw in search_draws if draw[1] != live_area_uid]
        assert temporary, f"{area.type} did not draw the other tab or category during search"
        for area_copy, _, space_copy, number in temporary:
            assert expired(area_copy), f"{area.type} search left a live temporary Area"
            if copies_space:
                assert number != live_space_uid and expired(space_copy), "Temporary Space survived"
            else:
                assert space_copy.session_uid == live_space_uid, "Shared sidebar Space expired"
        area_numbers = {draw[1] for draw in temporary}
        assert areas_seen.isdisjoint(area_numbers), f"{area.type} reused a search Area's number"
        areas_seen.update(area_numbers)
        if copies_space:
            space_numbers = {draw[3] for draw in temporary}
            assert spaces_seen.isdisjoint(space_numbers), f"{area.type} reused a search Space's number"
            spaces_seen.update(space_numbers)
        assert area.session_uid == live_area_uid and area.spaces.active.session_uid == live_space_uid
    search_owner.search_filter = ""
    return len(areas_seen)


def check_sidebar(window, area):
    area.type = 'VIEW_3D'
    area.spaces.active.show_region_ui = True
    redraw(window, area)
    region = next(region for region in area.regions if region.type == 'UI')
    with bpy.context.temp_override(window=window, area=area, region=region):
        assert bpy.ops.ui.region_start_filter() == {'FINISHED'}
    redraw(window, area)
    region.active_panel_category = 'Item'
    return check_search(window, area, region, copies_space=False)


def run():
    report = {"phase": "run", "success": False}
    try:
        window = bpy.context.window_manager.windows[0]
        area = max((area for area in window.screen.areas if area.type not in {'TOPBAR', 'STATUSBAR'}),
                   key=lambda area: area.width * area.height)
        for cls in (ANGELO_OT_lifetime_import, ANGELO_FH_lifetime_import,
                    ANGELO_PT_lifetime_properties, ANGELO_PT_lifetime_preferences, ANGELO_PT_lifetime_sidebar):
            bpy.utils.register_class(cls)
        report["operator_draws"] = check_importer(window, area)
        area.spaces.active.context = 'RENDER'
        report["properties_search_numbers"] = check_search(window, area, area.spaces.active)
        area.type = 'PREFERENCES'
        bpy.context.preferences.active_section = 'INTERFACE'
        report["preferences_search_numbers"] = check_search(window, area, area.spaces.active)
        report["sidebar_search_numbers"] = check_sidebar(window, area)
        report.update(phase="complete", success=True)
    except Exception:
        report["error"] = traceback.format_exc()
    (OUT / "struct-lifetime-gui.json").write_text(json.dumps(report, indent=2))
    bpy.ops.wm.quit_blender()


bpy.app.timers.register(qa_boot.gated(run), first_interval=0.2)
