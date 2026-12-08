# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Save Version hands working-file overwrite decisions to the native Save dialog."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import re
import shutil
import subprocess
import tempfile
import time
import traceback
from pathlib import Path

import bpy
from _bpy import _angelo_jobs, _angelo_saved

import gui_launch  # noqa: E402
import qa_boot  # noqa: E402
import qa_waits  # noqa: E402
from angelo_agent import live_windows, product_env  # noqa: E402

product_env.clear('DISABLE_DEFAULT_CHAT')   # The default view, Director with its chat, as people open it.

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-helpers-save-version"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "boot", "success": False, "checks": {}}
bpy.context.preferences.use_preferences_save = False


def wait_for(predicate, description):
    deadline = time.monotonic() + 15 * qa_waits.timeout_scale()
    while not (result := predicate()):
        assert time.monotonic() < deadline, description
        yield 0.1
    return result


def buttons(win, block_name="save_file_overwrite_popup"):
    return {label: (int(x + w / 2), int(y + h / 2))
            for pointer, block, label, _op, x, y, w, h in _angelo_jobs.popup_buttons()
            if pointer == win.as_pointer() and block == block_name and w > 0 and h > 0}


def click(win, point, label=None):
    """As a person clicks: move onto the button with real pointer motion on every retry so Authority::note_move never
    treats retries as refreshes, assert arming explicitly (review r9 SHOULD), then press."""
    x, y = point
    offset = 0
    win.event_simulate(type='MOUSEMOVE', value='NOTHING', x=x - 1, y=y)
    win.event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
    if label is not None:
        deadline = time.monotonic() + 2.0 * qa_waits.timeout_scale()
        armed = False
        while time.monotonic() < deadline:
            if any(pointer == win.as_pointer() and text == label and is_armed
                   for pointer, text, is_armed, *_ in _angelo_jobs.button_arming()):
                armed = True
                break
            yield 0.05
            offset = 1 - offset
            win.event_simulate(type='MOUSEMOVE', value='NOTHING', x=x - offset, y=y)
        assert armed, f"Button {label!r} did not arm before pressing"
    win.event_simulate(type='LEFTMOUSE', value='PRESS', x=x, y=y)
    win.event_simulate(type='LEFTMOUSE', value='RELEASE', x=x, y=y)


def save_version(win, context):
    area = live_windows.largest_area(win)
    region = next(region for region in area.regions if region.type == 'WINDOW')
    with bpy.context.temp_override(window=win, area=area, region=region):
        return bpy.ops.angelo.save_version(context)


def in_working_file(working, name):
    """Whether the file on disk holds ``name``. Blender refuses to read the open file as a library, so read a copy."""
    with tempfile.TemporaryDirectory(dir=OUT) as scratch:
        copy = Path(scratch) / "inspected.blend"
        copy.write_bytes(Path(working).read_bytes())
        try:
            with bpy.data.libraries.load(str(copy)) as (source, _target):
                return name in source.objects
        finally:
            for library in [lib for lib in bpy.data.libraries if Path(bpy.path.abspath(lib.filepath)) == copy]:
                bpy.data.libraries.remove(library)


def saved_frame(path):
    """Inspect a saved .blend file's scene frame_current without disturbing the open file's path."""
    with tempfile.TemporaryDirectory(dir=OUT) as scratch:
        copy = Path(scratch) / "frame_check.blend"
        copy.write_bytes(Path(path).read_bytes())
        try:
            with bpy.data.libraries.load(str(copy)) as (source, target):
                target.scenes = list(source.scenes[:1])
            loaded = target.scenes[0]
            frame = loaded.frame_current
            bpy.data.scenes.remove(loaded)
            return frame
        finally:
            for library in [lib for lib in bpy.data.libraries if Path(bpy.path.abspath(lib.filepath)) == copy]:
                bpy.data.libraries.remove(library)


def fixture(working, kind):
    if kind == "missing_view":
        bpy.context.scene.view_settings.view_transform = "AgX"
    assert bpy.ops.wm.save_as_mainfile(filepath=str(working), compress=False) == {'FINISHED'}
    if kind == "missing_ocio":
        project = working.parent / ".blender_project"
        project.mkdir()
        (project / "project.toml").write_text(
            'schema_version = 1\nname = "Missing config fixture"\n'
            'ocio_config = "{project_root}/ocio/config.ocio"\n', encoding="utf-8")
    elif kind == "missing_view":
        content = working.read_bytes()
        assert b"AgX\x00" in content, "Expected AgX view_transform in uncompressed blend file"
        working.write_bytes(content.replace(b"AgX\x00", b"AgZ\x00"))
    else:
        # Keep the app's own DNA and file-format version. Only advance the
        # writer version used by read_global to set the compatibility warning.
        content = working.read_bytes()
        header = re.match(rb"BLENDER\d\d-01v(\d{4})", content)
        assert header is not None, "Expected a current, uncompressed blend file"
        start, end = header.span(1)
        writer = f"{int(header[1]) + 1:04d}".encode("ascii")
        assert len(writer) == end - start
        working.write_bytes(content[:start] + writer + content[end:])
    assert bpy.ops.wm.open_mainfile(filepath=str(working), load_ui=False) == {'FINISHED'}
    if kind == "missing_ocio":
        assert bpy.data.colorspace.is_missing_opencolorio_config and bpy.data.colorspace.is_failed_opencolorio_config
    elif kind == "missing_view":
        assert (bpy.data.colorspace.is_missing_opencolorio_config
                and not bpy.data.colorspace.is_failed_opencolorio_config)
    else:
        assert not bpy.data.colorspace.is_missing_opencolorio_config


def run():
    yield from wait_for(qa_boot.started, "Application did not start")
    bpy.context.preferences.filepaths.save_version = 1
    with tempfile.TemporaryDirectory(dir=OUT) as root:
        root_path = Path(root).resolve()
        REPORT["phase"] = "compressed_without_warning"
        folder = root_path / "compressed"
        folder.mkdir()
        working = folder / "Compressed.blend"
        assert bpy.ops.wm.save_as_mainfile(filepath=str(working), compress=True) == {'FINISHED'}
        assert working.read_bytes().startswith(bytes.fromhex("28 b5 2f fd"))
        assert bpy.ops.wm.open_mainfile(filepath=str(working), load_ui=False) == {'FINISHED'}
        assert not bpy.data.colorspace.is_missing_opencolorio_config
        yield .3
        win = live_windows.first(bpy.context.window_manager)
        marker = bpy.data.objects.new("Unsaved compressed edit", None)
        win.scene.collection.objects.link(marker)
        assert not in_working_file(working, marker.name)
        assert save_version(win, 'INVOKE_DEFAULT') == {'FINISHED'}
        (version,) = (folder / "Compressed versions").glob("*.blend")
        REPORT["checks"]["ordinary_ui_save_keeps_both_files_compressed"] = (
            working.read_bytes().startswith(bytes.fromhex("28 b5 2f fd"))
            and version.read_bytes().startswith(bytes.fromhex("28 b5 2f fd"))
            and bpy.data.filepath == str(working)
            and all(in_working_file(path, marker.name) for path in (working, version)))
        for kind in ("missing_ocio", "missing_view", "newer_writer"):
            REPORT["phase"] = kind
            folder = root_path / kind
            folder.mkdir()
            working = folder / "Assembly.blend"
            versions = folder / "Assembly versions"
            fixture(working, kind)
            yield .3
            win = live_windows.first(bpy.context.window_manager)
            win.scene.frame_current = 1
            marker = bpy.data.objects.new("Unsaved edit " + kind, None)
            win.scene.collection.objects.link(marker)
            name = marker.name
            original = working.read_bytes()
            assert not in_working_file(working, name)

            if kind == "missing_ocio":
                # The warning returns on every save: the interface refuses before writing, and says what clears it.
                try:
                    save_version(win, 'INVOKE_DEFAULT')
                except RuntimeError as error:
                    refused = "color configuration failed to load" in str(error)
                else:
                    refused = False
                yield .5
                REPORT["checks"]["missing_config_is_refused_before_any_write"] = (
                    refused and not buttons(win) and working.read_bytes() == original
                    and not versions.exists())
            for action in (() if kind == "missing_ocio" else ("Cancel", "Overwrite")):
                try:
                    save_version(win, 'INVOKE_DEFAULT')
                except RuntimeError as error:
                    assert "the numbered copy follows the save" in str(error), str(error)
                else:
                    raise AssertionError("Save Version did not hand off the working save")
                drawn = yield from wait_for(lambda: buttons(win), "Native Save confirmation did not draw")
                assert "Cancel" in drawn and "Overwrite" in drawn and "Save As..." in drawn
                reason = "OpenColorIO" if kind in ("missing_ocio", "missing_view") else "older Blender version"
                assert any(reason in label for label in drawn), drawn
                assert working.read_bytes() == original and not list(versions.iterdir())

                if action == "Cancel":
                    yield from click(win, drawn[action], action)
                    yield from wait_for(lambda: not buttons(win), f"Save dialog did not close after {action}")
                    REPORT["checks"][kind + "_cancel_leaves_working_file_and_versions_alone"] = (
                        working.read_bytes() == original and not in_working_file(working, name)
                        and not list(versions.iterdir()))
                else:
                    # r9 MUST 1, 3, 4 & SHOULD 3: save_pre backup copy + save_post frame change; verify original
                    # .blend1 bytes survive, both files keep frame 1, and the deferred status-bar report arrives.
                    pre_backup_path = folder / "pre_backup.blend"
                    reports_before = len(_angelo_jobs.window_reports())

                    def pre_backup(filepath, *_args):
                        if Path(bpy.path.abspath(filepath)).resolve() == working:
                            bpy.ops.wm.save_as_mainfile(filepath=str(pre_backup_path), copy=True)

                    def post_bump_frame(filepath, *_args):
                        if Path(bpy.path.abspath(filepath)).resolve() == working:
                            bpy.context.scene.frame_current = 99

                    bpy.app.handlers.save_pre.insert(0, pre_backup)
                    bpy.app.handlers.save_post.insert(0, post_bump_frame)
                    try:
                        yield from click(win, drawn[action], action)
                        yield from wait_for(lambda: not buttons(win), f"Save dialog did not close after {action}")
                        yield from wait_for(lambda: working.read_bytes() != original,
                                            "Overwrite did not write the file")
                        first = versions / "Assembly v001.blend"
                        yield from wait_for(first.exists, "The numbered copy did not follow the approved save")
                        yield from wait_for(
                            lambda: any("Saved, and kept Assembly v001.blend" in msg
                                        for _flag, msg in _angelo_jobs.window_reports()[reports_before:]),
                            "Deferred Save Version report did not reach the status bar")
                    finally:
                        bpy.app.handlers.save_pre.remove(pre_backup)
                        bpy.app.handlers.save_post.remove(post_bump_frame)
                    backup = working.with_suffix(".blend1")
                    REPORT["checks"][kind + "_overwrite_saves_the_working_file_then_its_version"] = (
                        in_working_file(working, name) and in_working_file(first, name)
                        and [path.name for path in versions.glob("*.blend")] == [first.name]
                        and backup.exists() and backup.read_bytes() == original
                        and pre_backup_path.exists()
                        and saved_frame(working) == 1 and saved_frame(first) == 1
                        and win.scene.frame_current == 99)

            # Overwrite clears the newer-writer warning. A script still saves a version with the config missing, as
            # scripted File > Save does.
            context = 'EXEC_DEFAULT' if kind == "missing_ocio" else 'INVOKE_DEFAULT'
            kept = {path.name for path in versions.glob("*.blend")}
            assert save_version(win, context) == {'FINISHED'}
            (version,) = (path for path in versions.glob("*.blend") if path.name not in kept)
            expected = "Assembly v%03d.blend" % (len(kept) + 1)
            REPORT["checks"][kind + "_subsequent_" + context + "_makes_the_next_version"] = (
                version.name == expected and in_working_file(version, name)
                and bpy.data.filepath == str(working))
            if kind == "missing_ocio":
                # MUST 4: Restore a valid OCIO config at the configured path and test the documented
                # restart in a fresh process; verify working file and new numbered copy after restart.
                bundled_ocio = Path(bpy.utils.resource_path('LOCAL')) / "datafiles/colormanagement"
                shutil.copytree(bundled_ocio, folder / "ocio")
                kept_after_restore = {path.name for path in versions.glob("*.blend")}
                child_report = folder / "restart-check.json"
                child_log = OUT / "restart-check.log"
                child_env = dict(os.environ)
                child_env["ANGELO_SV_RESTART_TARGET"] = str(working)
                child_env["ANGELO_SV_RESTART_REPORT"] = str(child_report)
                command = [str(bpy.app.binary_path), "--factory-startup", "--disable-autoexec",
                           "--python-exit-code", "1", *gui_launch.window_flags(),
                           "--python", str(Path(__file__).resolve())]
                with child_log.open("w", encoding="utf-8") as log_out:
                    restarted = subprocess.run(command, env=child_env, stdout=log_out,
                                               stderr=subprocess.STDOUT, timeout=90)
                child_data = json.loads(child_report.read_text(encoding="utf-8")) if child_report.exists() else {}
                new_copies = [path for path in versions.glob("*.blend") if path.name not in kept_after_restore]
                REPORT["checks"]["missing_config_restored_allows_save_version"] = (
                    restarted.returncode == 0
                    and bool(child_data.get("success"))
                    and not child_data.get("failed_ocio")
                    and not child_data.get("missing_ocio")
                    and in_working_file(working, "PostRestartEdit")
                    and len(new_copies) == 1
                    and new_copies[0].name == "Assembly v002.blend"
                    and in_working_file(new_copies[0], "PostRestartEdit"))
        yield from cancel_then_file_save(root_path)
        yield from two_windows_prompt_attribution(root_path)
        yield from save_as_invalidates_stale_overwrite_popup(root_path)
        yield from two_windows_save_version_prompts(root_path)
        yield from failed_open_keeps_save_version_and_reload_invalidates(root_path)
        yield from dirty_image_under_ask_every_time(root_path)
        yield from restored_scene_save_version(root_path)
    REPORT["phase"] = "complete"


def run_restart_child():
    """Fresh-process child for MUST 4: open working file with restored OCIO config, edit, and Save Version."""
    target = Path(os.environ["ANGELO_SV_RESTART_TARGET"])
    report_path = Path(os.environ["ANGELO_SV_RESTART_REPORT"])
    child_report = {"phase": "boot", "success": False}
    try:
        yield from wait_for(qa_boot.started, "Restarted Angelo did not start")
        assert bpy.ops.wm.open_mainfile(filepath=str(target), load_ui=False) == {'FINISHED'}
        yield .3
        win = live_windows.first(bpy.context.window_manager)
        marker = bpy.data.objects.new("PostRestartEdit", None)
        win.scene.collection.objects.link(marker)
        child_report["failed_ocio"] = bool(bpy.data.colorspace.is_failed_opencolorio_config)
        child_report["missing_ocio"] = bool(bpy.data.colorspace.is_missing_opencolorio_config)
        status = save_version(win, 'INVOKE_DEFAULT')
        child_report["status"] = sorted(status)
        child_report["success"] = (
            not child_report["failed_ocio"] and not child_report["missing_ocio"]
            and status == {'FINISHED'} and not buttons(win))
        child_report["phase"] = "complete"
    except Exception:
        child_report["error"] = traceback.format_exc()
    report_path.write_text(json.dumps(child_report, indent=2), encoding="utf-8")
    bpy.ops.wm.quit_blender()


def cancel_then_file_save(root):
    """r8 MUST 7 & r9 SHOULD 3: Save Version's question cancelled, then File > Save approved via BOTH shortcut
    (INVOKE_DEFAULT) and menu (EXEC_AREA, space_topbar.py:184): neither keeps a numbered copy."""
    from angelo_agent import helpers_save_continue
    REPORT["phase"] = "cancel_then_file_save"
    for mode in ("INVOKE_DEFAULT", "EXEC_AREA"):
        folder = root / ("cancelled_" + mode.lower())
        folder.mkdir()
        working = folder / "Assembly.blend"
        versions = folder / "Assembly versions"
        fixture(working, "newer_writer")
        yield .3
        win = live_windows.first(bpy.context.window_manager)
        original = working.read_bytes()
        try:
            save_version(win, 'INVOKE_DEFAULT')
        except RuntimeError:
            pass
        drawn = yield from wait_for(lambda: buttons(win), "Save Version's question did not draw")
        yield from click(win, drawn["Cancel"], "Cancel")
        yield from wait_for(lambda: not buttons(win), "The question did not close after Cancel")
        area = live_windows.largest_area(win)
        with bpy.context.temp_override(window=win, area=area,
                                       region=next(r for r in area.regions if r.type == 'WINDOW')):
            bpy.ops.wm.save_mainfile(mode)
        if mode == "INVOKE_DEFAULT":
            drawn = yield from wait_for(lambda: buttons(win), "File > Save's question did not draw")
            yield from click(win, drawn["Overwrite"], "Overwrite")
        yield from wait_for(lambda: working.read_bytes() != original, f"File > Save ({mode}) did not write the file")
        yield 1.0   # Time for any continuation to run.
        key = ("file_save_after_a_cancelled_save_version_keeps_no_version" if mode == "INVOKE_DEFAULT"
               else "menu_exec_area_save_after_cancelled_save_version_keeps_no_version")
        REPORT["checks"][key] = not any(versions.glob("*.blend")) and helpers_save_continue.pending() is None


def two_windows_prompt_attribution(root):
    """r9 MUST 2: two main windows open on the same newer-writer document. Approving ordinary Save in A must not
    publish B's Save Version; reversing which window requested Save Version must still publish A's own copy."""
    REPORT["phase"] = "two_windows_prompt_attribution"
    for direction in ("save_a_version_b", "version_a_save_b"):
        folder = root / direction
        folder.mkdir()
        working = folder / "Assembly.blend"
        versions = folder / "Assembly versions"
        fixture(working, "newer_writer")
        yield .3
        wm = bpy.context.window_manager
        win_a = live_windows.first(wm)
        area_a = live_windows.largest_area(win_a)
        with bpy.context.temp_override(window=win_a, area=area_a):
            bpy.ops.wm.window_new()
        yield .4
        win_b = next(win for win in live_windows.windows(wm) if win.as_pointer() != win_a.as_pointer())
        win_b_ptr = win_b.as_pointer()
        original = working.read_bytes()
        try:
            if direction == "save_a_version_b":
                with bpy.context.temp_override(window=win_a, area=area_a,
                                               region=next(r for r in area_a.regions if r.type == 'WINDOW')):
                    bpy.ops.wm.save_mainfile('INVOKE_DEFAULT')
                drawn_a = yield from wait_for(lambda: buttons(win_a), "Window A Save prompt did not draw")
                try:
                    save_version(win_b, 'INVOKE_DEFAULT')
                except RuntimeError:
                    pass
                drawn_b = yield from wait_for(lambda: buttons(win_b), "Window B Save Version prompt did not draw")
                yield from click(win_a, drawn_a["Overwrite"], "Overwrite")
                yield from wait_for(lambda: working.read_bytes() != original, "Window A Overwrite did not save")
                yield 0.5
                no_copy_after_a = not any(versions.glob("*.blend"))
                # r10 MUST 1 & review-mac2-0095 SHOULD 2: force a real RGN_REFRESH_UI popup rebuild after A
                # cleared shared flags, verify B's rebuilt filename and buttons, then approve B.
                _angelo_jobs.refresh_popups()
                yield 0.25
                drawn_b = yield from wait_for(lambda: buttons(win_b), "Window B prompt vanished after A saved")
                rebuilt_ok = ("Assembly.blend" in drawn_b and "Overwrite" in drawn_b
                              and "Cancel" in drawn_b and "Save As..." in drawn_b)
                reports_before_b = len(_angelo_jobs.window_reports())
                yield from click(win_b, drawn_b["Overwrite"], "Overwrite")
                yield from wait_for(lambda: not buttons(win_b), "Window B Save Version prompt did not close")
                first = versions / "Assembly v001.blend"
                yield from wait_for(first.exists, "Window B approved Save Version dropped its copy after A saved")
                yield from wait_for(
                    lambda: any("Saved, and kept Assembly v001.blend" in msg
                                for _flag, msg in _angelo_jobs.window_reports()[reports_before_b:]),
                    "Window B deferred Save Version report did not reach the status bar")
                REPORT["checks"]["other_window_save_never_publishes_or_drops_save_version"] = (
                    no_copy_after_a and rebuilt_ok and [p.name for p in versions.glob("*.blend")] == [first.name])
            else:
                try:
                    save_version(win_a, 'INVOKE_DEFAULT')
                except RuntimeError:
                    pass
                drawn_a = yield from wait_for(lambda: buttons(win_a), "Window A Save Version prompt did not draw")
                area_b = live_windows.largest_area(win_b)
                with bpy.context.temp_override(window=win_b, area=area_b,
                                               region=next(r for r in area_b.regions if r.type == 'WINDOW')):
                    bpy.ops.wm.save_mainfile('INVOKE_DEFAULT')
                drawn_b = yield from wait_for(lambda: buttons(win_b), "Window B Save prompt did not draw")
                yield from click(win_a, drawn_a["Overwrite"], "Overwrite")
                yield from wait_for(lambda: working.read_bytes() != original, "Window A Overwrite did not save")
                first = versions / "Assembly v001.blend"
                yield from wait_for(first.exists, "Window A approved Save Version dropped its copy")
                if buttons(win_b):
                    yield from click(win_b, drawn_b["Cancel"], "Cancel")
                REPORT["checks"]["save_version_survives_second_window_save_prompt"] = first.exists()
        finally:
            live_b = live_windows.find(bpy.context.window_manager, live_windows.Address(win_b_ptr))
            if live_b is not None:
                with bpy.context.temp_override(window=live_b):
                    bpy.ops.wm.window_close()
                yield .3


def save_as_invalidates_stale_overwrite_popup(root):
    """review-mac2-0095 MUST 1: Save As to Copy.blend in window A invalidates window B's open overwrite popup and
    question for Original.blend so a rebuild never displays Copy.blend and Overwrite can never overwrite Original."""
    from angelo_agent import helpers_save_continue
    REPORT["phase"] = "save_as_invalidates_stale_overwrite_popup"
    folder = root / "save_as_invalidates"
    folder.mkdir()
    original_path = folder / "Original.blend"
    copy_path = folder / "Copy.blend"
    fixture(original_path, "newer_writer")
    yield .3
    wm = bpy.context.window_manager
    win_a = live_windows.first(wm)
    area_a = live_windows.largest_area(win_a)
    with bpy.context.temp_override(window=win_a, area=area_a):
        bpy.ops.wm.window_new()
    yield .4
    win_b = next(win for win in live_windows.windows(wm) if win.as_pointer() != win_a.as_pointer())
    win_b_ptr = win_b.as_pointer()
    original_bytes = original_path.read_bytes()
    try:
        try:
            save_version(win_b, 'INVOKE_DEFAULT')
        except RuntimeError:
            pass
        question_b = wm.angelo_save_question
        drawn_b = yield from wait_for(lambda: buttons(win_b), "Window B overwrite popup did not draw")
        assert "Original.blend" in drawn_b, drawn_b
        with bpy.context.temp_override(window=win_a, area=area_a):
            assert bpy.ops.wm.save_as_mainfile(filepath=str(copy_path), copy=False) == {'FINISHED'}
        yield .2
        _angelo_jobs.refresh_popups()
        yield .3
        REPORT["checks"]["save_as_in_other_window_invalidates_stale_overwrite_popup"] = (
            not buttons(win_b)
            and not _angelo_saved.save_question_open(question_b)
            and helpers_save_continue.pending() is None
            and original_path.read_bytes() == original_bytes
            and copy_path.exists()
            and bpy.data.filepath == str(copy_path)
            and not any((folder / "Original versions").glob("*.blend"))
            and not (folder / "Copy versions").exists())
    finally:
        live_b = live_windows.find(bpy.context.window_manager, live_windows.Address(win_b_ptr))
        if live_b is not None:
            with bpy.context.temp_override(window=live_b):
                bpy.ops.wm.window_close()
            yield .3


def two_windows_save_version_prompts(root):
    """review-mac2-0095 MUST 2: opening Save Version in both windows keeps both requests keyed by question number;
    cancelling either preserves the other, and approving both publishes two distinct numbered copies."""
    from angelo_agent import helpers_save_continue
    REPORT["phase"] = "two_windows_save_version_prompts"
    outcomes = {}
    for scenario in ("cancel_b_approve_a", "cancel_a_approve_b", "approve_a_then_b"):
        folder = root / ("two_sv_" + scenario)
        folder.mkdir()
        working = folder / "Assembly.blend"
        versions = folder / "Assembly versions"
        fixture(working, "newer_writer")
        yield .3
        wm = bpy.context.window_manager
        win_a = live_windows.first(wm)
        area_a = live_windows.largest_area(win_a)
        with bpy.context.temp_override(window=win_a, area=area_a):
            bpy.ops.wm.window_new()
        yield .4
        win_b = next(win for win in live_windows.windows(wm) if win.as_pointer() != win_a.as_pointer())
        win_b_ptr = win_b.as_pointer()
        original = working.read_bytes()
        try:
            for win in (win_a, win_b):
                try:
                    save_version(win, 'INVOKE_DEFAULT')
                except RuntimeError:
                    pass
            drawn_a = yield from wait_for(lambda: buttons(win_a), f"{scenario}: window A popup did not draw")
            drawn_b = yield from wait_for(lambda: buttons(win_b), f"{scenario}: window B popup did not draw")
            if scenario == "cancel_b_approve_a":
                yield from click(win_b, drawn_b["Cancel"], "Cancel")
                yield from wait_for(lambda: not buttons(win_b), "Window B popup did not close")
                reports_before = len(_angelo_jobs.window_reports())
                yield from click(win_a, drawn_a["Overwrite"], "Overwrite")
                yield from wait_for(lambda: not buttons(win_a), "Window A popup did not close")
                first = versions / "Assembly v001.blend"
                yield from wait_for(first.exists, "Window A copy dropped after cancelling B")
                yield from wait_for(
                    lambda: any("Saved, and kept Assembly v001.blend" in msg
                                for _f, msg in _angelo_jobs.window_reports()[reports_before:]),
                    "Window A deferred report missing")
                outcomes[scenario] = (
                    working.read_bytes() != original
                    and [p.name for p in versions.glob("*.blend")] == ["Assembly v001.blend"]
                    and helpers_save_continue.pending() is None)
            elif scenario == "cancel_a_approve_b":
                yield from click(win_a, drawn_a["Cancel"], "Cancel")
                yield from wait_for(lambda: not buttons(win_a), "Window A popup did not close")
                reports_before = len(_angelo_jobs.window_reports())
                yield from click(win_b, drawn_b["Overwrite"], "Overwrite")
                yield from wait_for(lambda: not buttons(win_b), "Window B popup did not close")
                first = versions / "Assembly v001.blend"
                yield from wait_for(first.exists, "Window B copy dropped after cancelling A")
                yield from wait_for(
                    lambda: any("Saved, and kept Assembly v001.blend" in msg
                                for _f, msg in _angelo_jobs.window_reports()[reports_before:]),
                    "Window B deferred report missing")
                outcomes[scenario] = (
                    working.read_bytes() != original
                    and [p.name for p in versions.glob("*.blend")] == ["Assembly v001.blend"]
                    and helpers_save_continue.pending() is None)
            else:
                yield from click(win_a, drawn_a["Overwrite"], "Overwrite")
                yield from wait_for(lambda: not buttons(win_a), "Window A popup did not close")
                first = versions / "Assembly v001.blend"
                yield from wait_for(first.exists, "Window A copy missing")
                _angelo_jobs.refresh_popups()
                yield .25
                drawn_b = yield from wait_for(lambda: buttons(win_b), "Window B popup vanished after A approved")
                rebuilt_b = ("Assembly.blend" in drawn_b and "Overwrite" in drawn_b
                             and "Cancel" in drawn_b and "Save As..." in drawn_b)
                yield from click(win_b, drawn_b["Overwrite"], "Overwrite")
                yield from wait_for(lambda: not buttons(win_b), "Window B popup did not close")
                second = versions / "Assembly v002.blend"
                yield from wait_for(second.exists, "Window B second copy missing")
                outcomes[scenario] = (
                    rebuilt_b
                    and sorted(p.name for p in versions.glob("*.blend")) == ["Assembly v001.blend", "Assembly v002.blend"]
                    and helpers_save_continue.pending() is None)
        finally:
            live_b = live_windows.find(bpy.context.window_manager, live_windows.Address(win_b_ptr))
            if live_b is not None:
                with bpy.context.temp_override(window=live_b):
                    bpy.ops.wm.window_close()
                yield .3
    REPORT["checks"]["two_windows_save_version_prompts_preserve_both_and_cancel_either"] = all(outcomes.values())


def failed_open_keeps_save_version_and_reload_invalidates(root):
    """r13 MUST 1: a failed Open (corrupt or missing .blend) in window A leaves window B's pending Save Version
    popup and Python request intact so Overwrite still writes the numbered copy; a successful reload invalidates it."""
    from angelo_agent import helpers_save_continue
    REPORT["phase"] = "failed_open_keeps_save_version_and_reload_invalidates"
    # Part 1: failed Open in A must not drop B's live Save Version request.
    folder = root / "failed_open_keeps_sv"
    folder.mkdir()
    working = folder / "Assembly.blend"
    versions = folder / "Assembly versions"
    corrupt = folder / "Corrupt.blend"
    corrupt.write_bytes(b"not a valid blend file")
    missing = folder / "Missing.blend"
    fixture(working, "newer_writer")
    yield .3
    wm = bpy.context.window_manager
    win_a = live_windows.first(wm)
    area_a = live_windows.largest_area(win_a)
    with bpy.context.temp_override(window=win_a, area=area_a):
        bpy.ops.wm.window_new()
    yield .4
    win_b = next(win for win in live_windows.windows(wm) if win.as_pointer() != win_a.as_pointer())
    win_b_ptr = win_b.as_pointer()
    original = working.read_bytes()
    failed_open_ok = False
    try:
        try:
            save_version(win_b, 'INVOKE_DEFAULT')
        except RuntimeError:
            pass
        question_b = wm.angelo_save_question
        drawn_b = yield from wait_for(lambda: buttons(win_b), "Window B Save Version popup did not draw")
        assert "Overwrite" in drawn_b and "Assembly.blend" in drawn_b, drawn_b
        for bad_path in (corrupt, missing):
            try:
                with bpy.context.temp_override(window=win_a, area=area_a):
                    result = bpy.ops.wm.open_mainfile(filepath=str(bad_path), load_ui=False)
                assert result != {'FINISHED'}, f"Expected failed Open for {bad_path}, got {result}"
            except RuntimeError:
                pass
            yield .2
        still_live = (
            bpy.data.filepath == str(working)
            and bool(buttons(win_b))
            and _angelo_saved.save_question_open(question_b)
            and helpers_save_continue.pending() == str(working))
        reports_before = len(_angelo_jobs.window_reports())
        drawn_b = buttons(win_b)
        yield from click(win_b, drawn_b["Overwrite"], "Overwrite")
        yield from wait_for(lambda: not buttons(win_b), "Window B popup did not close after Overwrite")
        yield from wait_for(lambda: working.read_bytes() != original, "Window B Overwrite did not save working file")
        first = versions / "Assembly v001.blend"
        # Wait briefly so a buggy drop (01c48ef41ba) fails clearly instead of hanging, while valid publish lands fast.
        deadline = time.monotonic() + 3.0 * qa_waits.timeout_scale()
        while not first.exists() and time.monotonic() < deadline:
            yield .1
        got_report = False
        if first.exists():
            yield from wait_for(
                lambda: any("Saved, and kept Assembly v001.blend" in msg
                            for _flag, msg in _angelo_jobs.window_reports()[reports_before:]),
                "Deferred Save Version report did not arrive after failed Open")
            got_report = True
        failed_open_ok = (
            still_live and first.exists() and got_report
            and [p.name for p in versions.glob("*.blend")] == ["Assembly v001.blend"]
            and helpers_save_continue.pending() is None)
    finally:
        live_b = live_windows.find(bpy.context.window_manager, live_windows.Address(win_b_ptr))
        if live_b is not None:
            with bpy.context.temp_override(window=live_b):
                bpy.ops.wm.window_close()
            yield .3

    # Part 2: successful reload in A invalidates B's popup and Python Save Version request.
    reload_folder = root / "successful_reload_drops_sv"
    reload_folder.mkdir()
    reload_working = reload_folder / "Reload.blend"
    reload_versions = reload_folder / "Reload versions"
    fixture(reload_working, "newer_writer")
    yield .3
    wm = bpy.context.window_manager
    win_a = live_windows.first(wm)
    area_a = live_windows.largest_area(win_a)
    with bpy.context.temp_override(window=win_a, area=area_a):
        bpy.ops.wm.window_new()
    yield .4
    win_b = next(win for win in live_windows.windows(wm) if win.as_pointer() != win_a.as_pointer())
    win_b_ptr = win_b.as_pointer()
    reload_invalidated = False
    try:
        try:
            save_version(win_b, 'INVOKE_DEFAULT')
        except RuntimeError:
            pass
        question_b = wm.angelo_save_question
        yield from wait_for(lambda: buttons(win_b), "Reload test: window B popup did not draw")
        assert helpers_save_continue.pending() == str(reload_working)
        with bpy.context.temp_override(window=win_a, area=area_a):
            assert bpy.ops.wm.open_mainfile(filepath=str(reload_working), load_ui=False) == {'FINISHED'}
        yield .2
        _angelo_jobs.refresh_popups()
        yield .3
        live_b = live_windows.find(bpy.context.window_manager, live_windows.Address(win_b_ptr))
        reload_invalidated = (
            (live_b is None or not buttons(live_b))
            and not _angelo_saved.save_question_open(question_b)
            and helpers_save_continue.pending() is None
            and not any(reload_versions.glob("*.blend")))
    finally:
        live_b = live_windows.find(bpy.context.window_manager, live_windows.Address(win_b_ptr))
        if live_b is not None:
            with bpy.context.temp_override(window=live_b):
                bpy.ops.wm.window_close()
            yield .3

    REPORT["checks"]["failed_open_keeps_save_version_and_reload_invalidates"] = failed_open_ok and reload_invalidated


def dirty_image_under_ask_every_time(root):
    """Prior SHOULD: under Ask Every Time, Save Version never shows Blender's unsaved-images dialog and leaves the
    dirty external PNG untouched, while a later File > Save menu call still asks."""
    REPORT["phase"] = "dirty_image_under_ask_every_time"
    folder = root / "dirty_image"
    folder.mkdir()
    working = folder / "Painting.blend"
    png = folder / "albedo.png"
    assert bpy.ops.wm.save_as_mainfile(filepath=str(working), compress=False) == {'FINISHED'}
    assert bpy.ops.wm.open_mainfile(filepath=str(working), load_ui=False) == {'FINISHED'}
    yield .3
    img = bpy.data.images.new("Albedo", width=2, height=2)
    img.filepath_raw = str(png)
    img.file_format = 'PNG'
    img.save()
    original_png = png.read_bytes()
    img.pixels[0] = 0.25
    assert img.is_dirty
    prefs = bpy.context.preferences.filepaths
    previous = prefs.save_modified_images
    prefs.save_modified_images = 'ASK'
    try:
        win = live_windows.first(bpy.context.window_manager)
        assert save_version(win, 'INVOKE_DEFAULT') == {'FINISHED'}
        versions = folder / "Painting versions"
        saved_copy = (versions / "Painting v001.blend").exists()
        unchanged = png.read_bytes() == original_png and img.is_dirty
        area = live_windows.largest_area(win)
        with bpy.context.temp_override(window=win, area=area,
                                       region=next(r for r in area.regions if r.type == 'WINDOW')):
            bpy.ops.wm.save_mainfile('EXEC_AREA', show_save_modified_images_dialog=True)
        img_buttons = yield from wait_for(
            lambda: buttons(win, "save_modified_images_popup"),
            "File > Save did not ask about the dirty image")
        yield from click(win, img_buttons["Cancel"], "Cancel")
        yield from wait_for(lambda: not buttons(win, "save_modified_images_popup"),
                            "Save modified images dialog did not close")
        REPORT["checks"]["dirty_image_save_version_skips_prompt_and_file_save_still_asks"] = (
            saved_copy and unchanged and "Cancel" in img_buttons)
    finally:
        prefs.save_modified_images = previous


def restored_scene_save_version(root):
    """r10 SHOULD 1: Save Version over a restored scene shows Blender's restored-scene confirmation dialog
    (wm_block_dialog_create); Cancel keeps the working file untouched, and Save writes the working file,
    numbered copy, and deferred status-bar report."""
    import _bpy
    from angelo_agent import ui
    REPORT["phase"] = "restored_scene_save_version"
    folder = root / "restored_scene"
    folder.mkdir()
    working = folder / "Restored.blend"
    versions = folder / "Restored versions"
    assert bpy.ops.wm.save_as_mainfile(filepath=str(working), compress=False) == {'FINISHED'}
    assert bpy.ops.wm.open_mainfile(filepath=str(working), load_ui=False) == {'FINISHED'}
    yield .3
    controller = ui.get_controller()
    point = ui.capture_checkpoint(controller)
    controller.state["messages"].append({"role": "user", "text": "Restored Save Version fixture",
                                         "checkpoint": point["id"], "checkpoint_scope": "before_request"})
    win = live_windows.first(bpy.context.window_manager)
    marker = bpy.data.objects.new("BeforeRestore", None)
    win.scene.collection.objects.link(marker)
    with bpy.context.temp_override(window=win):
        assert bpy.ops.angelo.restore_checkpoint(checkpoint_id=point["id"]) == {'FINISHED'}
    yield .3
    win = live_windows.first(bpy.context.window_manager)
    assert _bpy._angelo_checkpoint.restored_save_pending()
    kept_edit = bpy.data.objects.new("AfterRestoreEdit", None)
    win.scene.collection.objects.link(kept_edit)
    original = working.read_bytes()

    # Cancel: leaves working file untouched, 0 versions, restored question still pending.
    try:
        save_version(win, 'INVOKE_DEFAULT')
    except RuntimeError as error:
        assert "the numbered copy follows the save" in str(error), str(error)
    else:
        raise AssertionError("Restored Save Version did not hand off the confirmation")
    drawn = yield from wait_for(lambda: buttons(win, "wm_block_dialog_create"),
                                "Restored-scene Save dialog did not draw")
    assert "Cancel" in drawn and "Save" in drawn, drawn
    yield from click(win, drawn["Cancel"], "Cancel")
    yield from wait_for(lambda: not buttons(win, "wm_block_dialog_create"),
                        "Restored-scene Save dialog did not close after Cancel")
    cancel_ok = (working.read_bytes() == original and not any(versions.glob("*.blend"))
                 and _bpy._angelo_checkpoint.restored_save_pending())

    # Save: writes working file, publishes v001, delivers status-bar report, clears restored flag.
    reports_before = len(_angelo_jobs.window_reports())
    try:
        save_version(win, 'INVOKE_DEFAULT')
    except RuntimeError as error:
        assert "the numbered copy follows the save" in str(error), str(error)
    else:
        raise AssertionError("Restored Save Version did not hand off on retry")
    drawn = yield from wait_for(lambda: buttons(win, "wm_block_dialog_create"),
                                "Restored-scene Save dialog did not redraw")
    yield from click(win, drawn["Save"], "Save")
    yield from wait_for(lambda: not buttons(win, "wm_block_dialog_create"),
                        "Restored-scene Save dialog did not close after Save")
    yield from wait_for(lambda: working.read_bytes() != original, "Restored Save did not write working file")
    first = versions / "Restored v001.blend"
    yield from wait_for(first.exists, "Restored Save Version did not publish numbered copy")
    yield from wait_for(
        lambda: any("Saved, and kept Restored v001.blend" in msg
                    for _flag, msg in _angelo_jobs.window_reports()[reports_before:]),
        "Restored deferred Save Version report did not reach the status bar")
    REPORT["checks"]["restored_scene_save_version_cancel_and_save"] = (
        cancel_ok and in_working_file(working, "AfterRestoreEdit") and in_working_file(first, "AfterRestoreEdit")
        and not _bpy._angelo_checkpoint.restored_save_pending())


def tick():
    if os.environ.get("ANGELO_SV_RESTART_TARGET"):
        try:
            return next(steps)
        except StopIteration:
            return None
    try:
        return next(steps)
    except StopIteration:
        REPORT["success"] = REPORT["phase"] == "complete" and all(REPORT["checks"].values())
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "helpers-save-version-gui.json").write_text(json.dumps(REPORT, indent=2), encoding="utf-8")
    bpy.ops.wm.quit_blender()
    return None


steps = run_restart_child() if os.environ.get("ANGELO_SV_RESTART_TARGET") else run()
bpy.app.timers.register(tick, first_interval=0.25, persistent=True)
