# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Export Pixel Art Texture in the running, confined app: the person's export writes the PNG they confirm and the
palette beside it only by the same rule as every derived sibling (``sibling_files``), before and after a script ran
(the break-it review of feature/native-pixel-art-v8, SHOULD-1 and SHOULD-4: no test exercised the export in the
state where the guard decides, and a person's own ``.gpl`` was replaced unasked).

Default Director startup, Angelo enabled as it starts (the real confinement). A crate set up as pixel art in a saved
document; the person keeps a curated palette where the export's palette goes (``<document>.gpl``). Twice, before any
script region (C allows every path then) and after one (C answers by its records), the person runs the export:

* the save browser opens in the document's folder on ``<document>.png``, and Return with Replace Palette File
  unticked writes nothing: neither the PNG nor over the person's palette;
* changing the filename, folder or file at the same name clears the tick and keeps the new destination's palette;
* opened again, the browser's own panel names the person's palette; with Replace Palette File ticked there (the suite
  sets the browser's operator property, as the person's click on the box does), Return writes the PNG at twice the
  texture's size and replaces the palette, even after another object becomes active.

Run through ``run_native_suites.py --gui --include test_blender_pixel_art_export_director_gui``; check
``pixel-art-export.json`` for ``success`` and ``phase == "complete"``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import struct
import tempfile
import time
import traceback
from pathlib import Path

import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-pixel-art-export-qa"))
OUT.mkdir(parents=True, exist_ok=True)
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
from angelo_agent import product_env  # noqa: E402

product_env.clear('DISABLE_DEFAULT_CHAT')   # The default Director startup, as people get it.
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
REPORT = OUT / "pixel-art-export.json"
DOCUMENT = OUT / "export-document" / "crate01.blend"
PERSONS = "GIMP Palette\nName: the person's curated palette\n"
INTERVENING = "GIMP Palette\nName: a different file at the same name\n"
state = {"phase": "boot", "success": False, "checks": {}, "details": {}, "pass": 0}
started = time.monotonic()
PASSES = ("before_any_script", "after_a_script")
ATTEMPTS = ("unticked", "name", "folder", "entry", "ticked")


def check(name, ok, detail=None):
    state["checks"][name] = bool(ok)
    if detail is not None:
        state["details"][name] = detail


def window():
    return bpy.context.window_manager.windows[0]


def view():
    area = max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def browser():
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type == 'FILE_BROWSER' and area.spaces.active.params is not None:
                return win, area, area.spaces.active.params
    return None


def press_return(win, region):
    for value in ('PRESS', 'RELEASE'):
        win.event_simulate(type='RET', value=value, x=region.x + region.width // 2, y=region.y + region.height // 2)


def png_size(path):
    """A PNG's (width, height) from its header, read here so the suite does not lean on the module it checks."""
    data = Path(path).read_bytes()[:24]
    return list(struct.unpack(">II", data[16:24])) if data[:8] == b"\x89PNG\r\n\x1a\n" else None


def crate():
    from angelo_agent import pixel_art
    for obj in [o for o in bpy.context.scene.objects if o.type == 'MESH']:
        bpy.data.objects.remove(obj)
    bpy.ops.mesh.primitive_cube_add(size=2.0)
    obj = bpy.context.active_object
    obj.name = "Crate"
    material = bpy.data.materials.new("Planks")
    obj.data.materials.append(material)
    receipt = pixel_art.setup(obj, {"density": 16.0, "colours": 8, "unwrap": "SMART", "source": "BLANK"})
    return obj, receipt


def run_a_script():
    """A script region, as an agent turn runs one (``script_confinement.run_confined``): C answers by its records
    from here on."""
    from angelo_agent import script_confinement, script_errors
    from confinement_attacks_admit import admit
    source = "result = 1\n"
    admit("escape", source)
    script_confinement.run_confined(source, {"__name__": "__angelo_script__", "bpy": bpy}, None, "escape",
                                    finish=lambda ns: script_errors.read_back(ns.get("result")))


def open_export(attempt):
    """Open the file browser from the main view, with the result card's source arguments on the final attempt."""
    from angelo_agent import pixel_art
    area, region = view()
    obj = bpy.data.objects["Crate"]
    bpy.context.view_layer.objects.active = obj
    source = (dict(source_object_uid=obj.session_uid, source_image_uid=pixel_art.pixel_image(obj)[0].session_uid)
              if attempt == "ticked" else {})
    with bpy.context.temp_override(window=window(), area=area, region=region, object=obj, active_object=obj,
                                   selected_objects=[obj]):
        bpy.ops.angelo.pixel_art_export('INVOKE_DEFAULT', scale=2, write_palette=True, **source)
    state["phase"], state["since"], state["attempt"] = "browser", time.monotonic(), attempt


def begin_pass():
    """A clean folder, the person's palette where the export's goes, then the export left unticked."""
    state["tag"] = PASSES[state["pass"]]
    paths = (DOCUMENT.with_suffix(".png"), DOCUMENT.with_name("crate02.png"), OUT / DOCUMENT.with_suffix(".png").name)
    state["destinations"] = dict(zip(("entry", "name", "folder"), map(str, paths)))
    for path in paths:
        path.unlink(missing_ok=True)
        path.with_suffix(".gpl").write_text(PERSONS, encoding="utf-8")
    open_export("unticked")


def finish(error=None):
    if error is not None:
        state["error"] = "".join(traceback.format_exception(error))
    else:
        state["phase"] = "complete"
        state["success"] = bool(state["checks"]) and all(state["checks"].values())
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_PIXEL_ART_EXPORT", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def closed(seconds=10):
    return browser() is None or time.monotonic() - state["since"] > seconds


def change_destination(attempt, win, area, region, picture):
    next_picture = Path(state["destinations"][attempt])
    with bpy.context.temp_override(window=win, area=area, region=region):
        if attempt == "name":
            bpy.ops.file.filenum(increment=1)
        elif attempt == "folder":
            bpy.ops.file.parent()
        else:
            persons = picture.with_suffix(".gpl")
            replacement = persons.with_name("replacement.gpl")
            replacement.write_text(INTERVENING, encoding="utf-8")
            replacement.replace(persons)
    area.tag_redraw()
    state.update(phase="changed", since=time.monotonic(), changed_path=str(next_picture))


def tick():
    try:
        assert time.monotonic() - started < 300, "Pixel Art export fixture timed out in " + state["phase"]
        from angelo_agent import director
        if state["phase"] == "boot":
            if not director.is_director(window()) or not qa_boot.started():
                return .2
            DOCUMENT.parent.mkdir(parents=True, exist_ok=True)
            obj, receipt = crate()
            state["size"] = receipt["size"]
            bpy.ops.mesh.primitive_ico_sphere_add()
            bpy.context.active_object.name = "Other Mesh"
            bpy.context.view_layer.objects.active = obj
            bpy.ops.wm.save_as_mainfile(filepath=str(DOCUMENT))
            begin_pass()
            return .3
        tag, attempt = state.get("tag"), state.get("attempt")
        persons, picture = DOCUMENT.with_suffix(".gpl"), DOCUMENT.with_suffix(".png")
        if state["phase"] == "browser":
            found = browser()
            if found is None:
                assert time.monotonic() - state["since"] < 10, "the save browser did not open"
                return .2
            win, area, params = found
            region = next(r for r in area.regions if r.type == 'WINDOW')
            directory = params.directory.decode() if isinstance(params.directory, bytes) else params.directory
            folder, name = Path(bpy.path.abspath(directory)), params.filename
            if attempt == "unticked":
                check(tag + "_browser_opens_on_the_documents_png", folder.resolve() == DOCUMENT.parent.resolve()
                      and name == picture.name, {"directory": str(folder), "filename": name})
            else:
                operator = area.spaces.active.active_operator
                assert operator is not None
                operator.replace_palette = True
                if not operator.replace_palette:
                    assert time.monotonic() - state["since"] < 10, "the palette offer did not draw"
                    return .2
                check(tag + "_browser_names_the_persons_palette_" + attempt,
                      [Path(p) for p in operator._theirs()] == [persons])
                if attempt != "ticked":
                    change_destination(attempt, win, area, region, picture)
                    return .3
                bpy.context.view_layer.objects.active = bpy.data.objects["Other Mesh"]
                area.tag_redraw()
            press_return(win, region)
            state["phase"] = "refused" if attempt == "unticked" else "written"
            state["since"] = time.monotonic()
            return .5
        if state["phase"] == "changed":
            win, area, _params = browser()
            region = next(r for r in area.regions if r.type == 'WINDOW')
            operator = area.spaces.active.active_operator
            destination = Path(state["changed_path"])
            check(tag + "_cleared_at_" + attempt, Path(bpy.path.abspath(operator.filepath)).resolve()
                  == destination.resolve() and not operator.replace_palette
                  and [Path(p) for p in operator._theirs()] == [destination.with_suffix(".gpl")])
            press_return(win, region)
            state.update(phase="refused", since=time.monotonic())
            return .5
        if state["phase"] == "refused":
            if browser() is not None:
                assert not closed(), "the browser did not close after refusal"
                return .2
            destination = Path(state["destinations"].get(attempt, picture))
            expected = INTERVENING if attempt == "entry" else PERSONS
            check(tag + "_kept_both_names_" + attempt, destination.with_suffix(".gpl").read_text(encoding="utf-8")
                  == expected and persons.read_text(encoding="utf-8") == expected
                  and not destination.exists() and not picture.exists())
            open_export(ATTEMPTS[ATTEMPTS.index(attempt) + 1])
            return .3
        if state["phase"] == "written":
            done = picture.exists() and persons.read_text(encoding="utf-8") != PERSONS
            if not done and time.monotonic() - state["since"] < 15:
                return .2
            lines = persons.read_text(encoding="utf-8").splitlines()
            size = png_size(picture) if picture.exists() else None
            receipt = json.loads(bpy.context.window_manager.angelo_pixel_art_receipt or "{}")
            check(tag + "_ticked_writes_the_png_and_replaces_the_palette", done and lines[:1] == ["GIMP Palette"]
                  and lines[1] == "Name: Crate" and receipt.get("object") == "Crate"
                  and size == [state["size"][0] * 2, state["size"][1] * 2],
                  {"size": size, "lines": lines[:2]})
            check(tag + "_nothing_half_written", not [p.name for p in DOCUMENT.parent.iterdir()
                                                      if p.name.endswith(".part")])
            state["pass"] += 1
            if state["pass"] < len(PASSES):
                run_a_script()
                begin_pass()
                return .3
            finish()
            return None
    except Exception as error:   # noqa: BLE001 - reported in the suite's JSON.
        finish(error)
        return None
    return .2


bpy.app.timers.register(tick, first_interval=1.0)
