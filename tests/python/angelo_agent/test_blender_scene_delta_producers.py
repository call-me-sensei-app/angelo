# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scene delta across the two field-digest producers; isolated factory-startup only.

An object's field digests come from the bulk native pass (plain objects) or the Python capture, which encode most
fields differently. An object that moves between them must never show an exact change in a field nobody changed
(2.3.0 W-26 r6 review: a disabled Bevel on a plain mesh read as an exact geometry change). Also the collection-link cap
of the bulk pass: rows past it are read natively one at a time, with the revision a standalone read gives.

Run the existing native binary --background --factory-startup --python FILE.
No user document, provider, credential/account, network or paid inference access.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
from pathlib import Path
import tempfile
import traceback

import bpy

assert "--factory-startup" in sys.argv, "Never run fixture mutations in a user project"
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-scene-delta-producers"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT/"accounts"),
                  ANGELO_STATE_DIR=str(OUT/"state"))
sys.path.insert(0, str(Path(__file__).resolve().parents[3]/"scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from angelo_agent import scene_queries as queries  # noqa: E402

report = {"checks": {}, "details": {}, "paid_requests": 0, "user_projects_opened": 0}
window = bpy.context.window_manager.windows[0]


def check(name, condition, detail=None):
    report["checks"][name] = bool(condition)
    if detail is not None:
        report["details"][name] = detail
    assert condition, (name, detail)


def run(tool, **args):
    return queries.execute(window, tool, args)


def observe(obj, coverage):
    if coverage == "OBJECTS":
        return run("angelo_scene_object", object=queries.object_handle(obj))["observation_token"]
    return run("angelo_scene_search", limit=50)["observation_token"]


def rows_for(result, obj):
    handle = queries.object_handle(obj)
    return [row for row in result["changes"] if row["object"]["object"] == handle]


def mesh(name, location):
    data = bpy.data.meshes.new(name + " mesh")
    data.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    obj = bpy.data.objects.new(name, data)
    obj.location = location
    window.scene.collection.objects.link(obj)
    return obj


def switch_case(label, obj, change, undo, coverage, expect_shared=()):
    """``change`` moves ``obj`` to the other producer; only ``expect_shared`` (shared fields) may read as changed."""
    token = observe(obj, coverage)
    change()
    window.view_layer.update()
    result = run("angelo_scene_delta", observation_token=token)
    rows = rows_for(result, obj)
    detail = {"rows": [{k: r.get(k) for k in ("change", "fields", "exact", "reason")} for r in rows],
              "delta_exact": result["delta_exact"]}
    named = {field for row in rows for field in row.get("fields", ())}
    ok = (len(rows) == 1 and named == set(expect_shared) and not result["delta_exact"]
          and result["uncertain_count"] >= 1 and not any(row.get("exact") for row in rows))
    if expect_shared:
        ok = ok and rows[0]["change"] == "MODIFIED"
    else:
        ok = ok and rows[0]["change"] == "UNCERTAIN" and rows[0]["reason"] == "revision_source_changed"
    check(f"{label}_{coverage.lower()}_names_no_uncompared_field", ok, detail)
    undo()
    window.view_layer.update()


def producer_switches():
    plain = mesh("Producer plain", (0, 0, 0))
    anchor = bpy.data.objects.new("Producer anchor", None)
    window.scene.collection.objects.link(anchor)
    window.view_layer.update()
    try:
        def bevel():
            modifier = plain.modifiers.new("Off bevel", "BEVEL")
            modifier.show_viewport = modifier.show_render = False
        for coverage in ("OBJECTS", "SCENE"):
            # The reported case, then held-out switches the fix was not developed on.
            switch_case("disabled_bevel", plain, bevel, plain.modifiers.clear, coverage)
            # A constraint or a key makes the object time-dependent: its shared context digest gains the frame.
            switch_case("constraint", plain, lambda: plain.constraints.new("COPY_ROTATION"), plain.constraints.clear,
                        coverage, expect_shared=("context",))
            switch_case("empty_constraint", anchor, lambda: anchor.constraints.new("LIMIT_SCALE"),
                        anchor.constraints.clear, coverage, expect_shared=("context",))
            switch_case("keyframe", plain, lambda: plain.keyframe_insert("rotation_euler"), plain.animation_data_clear,
                        coverage, expect_shared=("context",))
            # A parent moves the world matrix: the shared transform digest names it, the rest stays unknown.
            switch_case("parent", plain, lambda: setattr(plain, "parent", anchor),
                        lambda: setattr(plain, "parent", None), coverage, expect_shared=("transform",))
        # Back to the fast pass: a Python baseline, then the modifier removed.
        bevel()
        window.view_layer.update()
        token = observe(plain, "OBJECTS")
        plain.modifiers.clear()
        window.view_layer.update()
        rows = rows_for(run("angelo_scene_delta", observation_token=token), plain)
        check("removed_modifier_back_to_native_names_no_uncompared_field",
              len(rows) == 1 and rows[0]["change"] == "UNCERTAIN" and not rows[0].get("fields"), rows)
        # One producer on both sides stays exact, in either producer.
        for label, prepare in (("native", lambda: None), ("python", bevel)):
            prepare()
            window.view_layer.update()
            token = observe(plain, "OBJECTS")
            plain.location.x += 0.5
            plain.data.vertices[0].co.z += 0.25
            plain.data.update()
            window.view_layer.update()
            result = run("angelo_scene_delta", observation_token=token)
            rows = rows_for(result, plain)
            check(f"same_producer_{label}_stays_exact",
                  len(rows) == 1 and rows[0]["change"] == "MODIFIED" and rows[0]["exact"] and result["delta_exact"]
                  and {"transform", "geometry"} <= set(rows[0]["fields"]), rows)
            plain.modifiers.clear()
        edit_mode(plain, bevel)
    finally:
        if plain.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        for obj in (plain, anchor):
            data = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            if data is not None and not data.users:
                bpy.data.meshes.remove(data)
        window.view_layer.update()


def edit_mode(plain, bevel):
    """r7 review: one Python reader on both sides, but Edit Mode's geometry digest is a BMesh one. Entering and leaving
    Edit Mode without an edit never reads as a geometry change, with or without the native fast pass."""
    for label, prepare in (("python", bevel), ("native", lambda: None)):
        prepare()
        window.view_layer.objects.active = plain
        window.view_layer.update()
        token = observe(plain, "OBJECTS")
        bpy.ops.object.mode_set(mode="EDIT")
        entered = run("angelo_scene_delta", observation_token=token)
        token = observe(plain, "OBJECTS")
        bpy.ops.object.mode_set(mode="OBJECT")
        window.view_layer.update()
        left = run("angelo_scene_delta", observation_token=token)
        for step, result in (("enter", entered), ("leave", left)):
            rows = rows_for(result, plain)
            check(f"edit_mode_{label}_{step}_names_no_geometry_change",
                  len(rows) == 1 and "geometry" not in rows[0].get("fields", ()) and not rows[0].get("exact")
                  and not result["delta_exact"], rows)
        plain.modifiers.clear()


def dependency_targets():
    """r8 review: assigning or clearing a Mirror origin (one Python reader on both sides) is an exact dependency
    change; a retained target entering Edit Mode leaves the dependency field uncompared."""
    owner = mesh("Mirror owner", (0, -8, 0))
    origin = mesh("Mirror origin", (2, -8, 0))
    owner.modifiers.new("Mirror", "MIRROR")
    window.view_layer.update()
    try:
        for step, value in (("assign", origin), ("clear", None)):
            token = observe(owner, "OBJECTS")
            owner.modifiers["Mirror"].mirror_object = value
            window.view_layer.update()
            result = run("angelo_scene_delta", observation_token=token)
            rows = rows_for(result, owner)
            check(f"mirror_origin_{step}_is_an_exact_dependency_change",
                  len(rows) == 1 and rows[0]["change"] == "MODIFIED" and "dependencies" in rows[0]["fields"]
                  and rows[0]["exact"] and result["delta_exact"], rows)
        owner.modifiers["Mirror"].mirror_object = origin
        window.view_layer.update()
        token = observe(owner, "OBJECTS")
        window.view_layer.objects.active = origin
        bpy.ops.object.mode_set(mode="EDIT")
        result = run("angelo_scene_delta", observation_token=token)
        rows = rows_for(result, owner)
        check("a_target_switching_readers_leaves_dependencies_uncompared",
              len(rows) == 1 and "dependencies" not in rows[0].get("fields", ()) and not result["delta_exact"], rows)
        bpy.ops.object.mode_set(mode="OBJECT")
    finally:
        for obj in (owner, origin):
            data = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.meshes.remove(data)
        window.view_layer.update()


def readers_agree_on_transforms():
    """The transform digest is compared across readers: the bulk native pass and the standalone native digest must emit
    the same digest for the same transform (field_encodings.NATIVE_TRANSFORM)."""
    from angelo_agent import native_fingerprint
    made = []
    try:
        for index, mode in enumerate(("XYZ", "ZXY", "QUATERNION", "AXIS_ANGLE")):
            obj = mesh("Transform reader %d" % index, (index * 1.5, -4, 0.25 * index))
            obj.rotation_mode = mode
            obj.rotation_euler = (0.1 * index, 0.2, -0.3)
            obj.rotation_quaternion = (0.9, 0.1 * index, 0.3, 0.2)
            obj.rotation_axis_angle = (0.5, 0, 1, 0.25 * index)
            obj.scale = (1 + index, 0.5, 2)
            obj.delta_location = (0.01 * index, 0, 0)
            obj.lock_location[index % 3] = True
            made.append(obj)
        window.view_layer.update()
        rows = queries._scene_snapshot(window)["objects"]
        pairs = {queries.object_handle(obj): (rows[queries.object_handle(obj)]["fields"].get("transform"),
                                              native_fingerprint.transform_digest(obj),
                                              rows[queries.object_handle(obj)].get("encoding")) for obj in made}
        check("bulk_and_standalone_transform_digests_agree",
              all(fast == alone and encoding == "native_fast" for fast, alone, encoding in pairs.values()), pairs)
    finally:
        for obj in made:
            data = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.meshes.remove(data)
        window.view_layer.update()


def budget_limited_context():
    """r7 review: an untouched mesh whose capture runs out of work budget hashes the frame without proving the object
    depends on it; its context is not compared with an exact capture's, so no context change is reported."""
    plain = mesh("Budget plain", (0, 6, 0))
    window.view_layer.update()
    old = queries.MAX_ELEMENTS
    try:
        token = observe(plain, "OBJECTS")
        queries.MAX_ELEMENTS = 1
        result = run("angelo_scene_delta", observation_token=token)
        rows = rows_for(result, plain)
        check("budget_limited_capture_reports_no_context_change",
              len(rows) == 1 and rows[0]["change"] == "UNCERTAIN" and not result["delta_exact"], rows)
    finally:
        queries.MAX_ELEMENTS = old
        data = plain.data
        bpy.data.objects.remove(plain, do_unlink=True)
        bpy.data.meshes.remove(data)
        window.view_layer.update()


def link_cap_overflow():
    """Past the bulk pass's collection-link cap every row is declined and read natively on its own: SCENE and PAGE
    revisions equal a standalone detail's, and an untouched mesh stays out of a delta that crosses the cap."""
    collection = bpy.data.collections.new("Overflow shelf")
    window.scene.collection.children.link(collection)
    objects = [mesh("Overflow prop %02d" % index, (index * 2.0, 3, 0)) for index in range(6)]
    for obj in objects:
        collection.objects.link(obj)
    window.view_layer.update()
    old_cap = queries.MAX_MEMBERSHIP_LINKS
    try:
        below = run("angelo_scene_search", query="Overflow prop", limit=10)
        queries.MAX_MEMBERSHIP_LINKS = 2
        fallbacks = queries._counters["membership_fallbacks"]
        scene = run("angelo_scene_search", query="Overflow prop", limit=10)
        page = run("angelo_scene_search", query="Overflow prop", limit=10, coverage="PAGE")
        check("link_cap_is_crossed", queries._counters["membership_fallbacks"] > fallbacks,
              queries._counters["membership_fallbacks"] - fallbacks)
        standalone = {queries.object_handle(obj): run("angelo_scene_object", object=queries.object_handle(obj))[
            "object_revision"] for obj in objects}
        for label, result in (("scene", scene), ("page", page), ("below_cap", below)):
            revisions = {row["object"]: row["object_revision"] for row in result["objects"]}
            check(f"overflow_{label}_revisions_equal_standalone", revisions == standalone,
                  {"got": revisions, "want": standalone})
        objects[0].location.y += 1
        window.view_layer.update()
        for label, token in (("from_below_cap", below["observation_token"]),
                             ("past_cap", scene["observation_token"])):
            result = run("angelo_scene_delta", observation_token=token)
            moved = rows_for(result, objects[0])
            untouched = [row for obj in objects[1:] for row in rows_for(result, obj)]
            check(f"overflow_delta_{label}_names_only_the_edit",
                  untouched == [] and len(moved) == 1 and moved[0]["fields"] == ["transform"] and moved[0]["exact"],
                  {"moved": moved, "untouched": untouched})
    finally:
        queries.MAX_MEMBERSHIP_LINKS = old_cap
        for obj in objects:
            data = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.meshes.remove(data)
        bpy.data.collections.remove(collection)
        window.view_layer.update()


def main():
    try:
        producer_switches()
        readers_agree_on_transforms()
        dependency_targets()
        budget_limited_context()
        link_cap_overflow()
        report["completed"] = True
    except Exception:
        report.update(completed=False, error=traceback.format_exc())
    (OUT/"results.json").write_text(json.dumps(report, indent=2, default=str))
    print("ANGELO_SCENE_DELTA_PRODUCERS", json.dumps(report, default=str), flush=True)
    assert report["completed"], report.get("error")


if __name__ == "__main__":
    main()
