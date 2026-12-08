# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Publish a benign transcript for the manual Windows clipboard proof in doc/angelo/agent_chat.rst."""

import json
import os
from pathlib import Path
import sys

PROMPT = "Prompt café — 雪\nPrompt piñata — λ"
REPLY = "Reply naïve — 山\n\nReply Größe — Ω"
PARTIAL = {"prompt": "café", "reply": "Größe"}
INTERRUPTED = "naïve"


def verified_sources(bundle, chat, startup):
    """Record where the running app loaded the chat and the startup layout from."""
    if not bundle["matches"]:
        raise RuntimeError("Clipboard proof requires a matching bundle-source.json")
    scripts = Path(bundle["app"]["folder"]).resolve(strict=True)
    loaded = {}
    for module, relative in ((chat, "addons_core/angelo_agent/chat_view.py"),
                             (startup, "startup/angelo_default_layout.py")):
        source = getattr(module, "__file__", None)
        if not source:
            raise RuntimeError(f"Clipboard proof requires a loaded source file for {relative}")
        path = Path(source).resolve(strict=True)
        if path != scripts / relative:
            raise RuntimeError(f"Clipboard proof loaded {path}; preparation verified {scripts / relative}")
        loaded[Path(relative).stem] = str(path)
    return loaded


def setup():
    import bpy

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import gui_launch
    import qa_boot
    from angelo_agent import chat_view, console, live_windows, ui

    if bpy.app.background or gui_launch.INPUT_ISOLATION in sys.argv:
        raise RuntimeError("The desktop witness requires a foreground window with real input")
    qa_dir = Path(os.environ["ANGELO_QA_DIR"])
    bundle = json.loads((qa_dir.parent / "bundle-source.json").read_text(encoding="utf-8"))
    loaded = verified_sources(bundle, chat_view, sys.modules.get("angelo_default_layout"))
    bpy.context.preferences.view.show_splash = False
    bpy.context.preferences.use_preferences_save = False
    output = qa_dir / "clipboard-ready.json"
    expected_rows = {line for line in (PROMPT + "\n" + REPLY).splitlines() if line}
    area_pointer = None

    def publish():
        nonlocal area_pointer
        if area_pointer is None:
            area = next((area for _, area in live_windows.window_areas(bpy.context.window_manager)
                         if console.is_chat(area)), None)
            if area is None:
                return 0.2
            area_pointer = area.session_uid
            controller = ui.get_controller()
            controller.state["messages"][:] = [{"role": "user", "text": PROMPT}, {"role": "assistant", "text": REPLY}]
            controller.version += 1
            area.tag_redraw()
            return 0.2
        runs = chat_view._views.get(area_pointer, {}).get("transcript_runs", ())
        if expected_rows <= {run.value for run in runs}:
            expected = {"prompt": PROMPT, "reply": REPLY, "partial": PARTIAL, "interrupted": INTERRUPTED,
                        "build_hash": bpy.app.build_hash.decode("ascii"), "loaded_sources": loaded}
            output.write_text(json.dumps(expected, indent=2), encoding="utf-8")
            return None
        return 0.2

    bpy.app.timers.register(qa_boot.gated(publish), first_interval=0.5)


def prepare():
    import argparse

    import native_addon_guard
    import native_suite_manifest as manifest
    from run_native_suites import INHERITED_ENV, ROOT, build_environment

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path, help="a new scratch directory")
    args = parser.parse_args()
    if sys.platform != "win32" or not args.binary.is_file():
        parser.error("pass the compiled Angelo executable on the disposable Windows desktop")
    binary, output, script = args.binary.resolve(), args.out.resolve(), Path(__file__).resolve()
    output.mkdir(parents=True)
    bundled = native_addon_guard.check(binary, ROOT)
    receipt = output / "bundle-source.json"
    receipt.write_text(json.dumps(bundled, indent=2), encoding="utf-8")
    if not bundled["matches"]:
        parser.error(f"Angelo's bundled add-on or startup modules differ from the checkout. See {receipt}")
    profile = manifest.Suite(script.name, manifest.GUI, "Manual clipboard setup", default_chat=True)
    inherited = {key: os.environ[key] for key in INHERITED_ENV if key in os.environ}
    print(json.dumps(build_environment(profile, output, binary, inherited, output / "angelo.log",
                                       pycache=output / "pycache")))


if "--python" in sys.argv:
    setup()
elif __name__ == "__main__":
    prepare()
