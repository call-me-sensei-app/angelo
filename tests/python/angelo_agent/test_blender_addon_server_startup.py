# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``AllowAddOnServers`` false is in force before the person's own startup scripts run (break-it review 1ba66edb0e0,
M1.4), in a real ``Angelo --background`` start. No provider usage, no network.

This suite starts two more background Angelos with the person's scripts folder (``BLENDER_USER_SCRIPTS``) holding a
startup script that opens a server at import, at register and on a thread, and a ``--python-expr`` that opens one
after start-up: one under a policy file that refuses add-on servers (every server refused), one without (every one
opens, so the probe itself is shown to work). Angelo's own local servers still open under the policy.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import subprocess
import tempfile
import traceback
from pathlib import Path

import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-addon-server-startup"))
OUT.mkdir(parents=True, exist_ok=True)
STARTUP = '''import json, os, socket, threading

def attempt():
    try:
        socket.create_server(("127.0.0.1", 0)).close()
        return "opened"
    except PermissionError as error:
        return "refused" if "accept connections" in str(error) else repr(error)

def record(name, value):
    with open(os.path.join(os.environ["QA_RESULTS"], name), "w") as handle:
        handle.write(value)

record("import", attempt())

def register():
    record("register", attempt())
    box = []
    worker = threading.Thread(target=lambda: box.append(attempt()))
    worker.start()
    worker.join(10)
    record("thread", box[0] if box else "no answer")

def unregister():
    pass
'''
AFTER = ("import os, socket\n"
         "def attempt():\n"
         "    try:\n        socket.create_server(('127.0.0.1', 0)).close()\n        return 'opened'\n"
         "    except PermissionError:\n        return 'refused'\n"
         "from angelo_agent import web_preview_server\n"
         "own = 'opened'\n"
         "try:\n    web_preview_server._Server().server_close()\n"
         "except PermissionError:\n    own = 'refused'\n"
         "open(os.path.join(os.environ['QA_RESULTS'], 'after'), 'w').write(attempt())\n"
         "open(os.path.join(os.environ['QA_RESULTS'], 'angelo'), 'w').write(own)\n"
         # Past Python's guard (its bind passes: the class listens through the guard), as a library that listens in
         # native code does: only the native layer (bpy_angelo_listen.hh) sees the listen of Python's own _socket,
         # a library loaded after start-up (break-it delta review M1).
         "import _bpy, _socket, sys\n"
         "sock = socket.socket()\n"
         "sock.bind(('127.0.0.1', 0))\n"
         "try:\n    _socket.socket.listen(sock, 4)\n    native = 'opened'\n"
         "except PermissionError:\n    native = 'refused'\n"
         "sock.close()\n"
         "layer = _bpy._angelo_listen\n"
         "open(os.path.join(os.environ['QA_RESULTS'], 'native'), 'w').write(native)\n"
         "open(os.path.join(os.environ['QA_RESULTS'], 'native_installed'), 'w').write(str(layer.installed()))\n"
         "open(os.path.join(os.environ['QA_RESULTS'], 'native_images'), 'w').write('\\n'.join(layer.refusals()))\n"
         # Windows: a module that imports listen, loaded after install (a second _socket from a copy of its file):
         # the loader's notification comes before its imports are bound, so the next tick's rescan must patch it
         # (delta review of int29 N4; int31's Windows checks). Its socket comes from a bound one (no bind of its own).
         "late = 'n/a'\n"
         "if sys.platform == 'win32':\n"
         "    import importlib.machinery, importlib.util, shutil, tempfile\n"
         "    copy = os.path.join(tempfile.mkdtemp(), os.path.basename(_socket.__file__))\n"
         "    shutil.copyfile(_socket.__file__, copy)\n"
         "    loader = importlib.machinery.ExtensionFileLoader('_socket', copy)\n"
         "    second = importlib.util.module_from_spec(importlib.util.spec_from_file_location('_socket', copy, "
         "loader=loader))\n"
         "    loader.exec_module(second)\n"
         "    layer.rescan()   # What the guard's tick does while refused.\n"
         "    plain = socket.socket()\n"
         "    plain.bind(('127.0.0.1', 0))\n"
         "    late_sock = second.socket(fileno=plain.detach())\n"
         "    try:\n        late_sock.listen(4)\n        late = 'opened'\n"
         "    except PermissionError:\n        late = 'refused'\n"
         "    late_sock.close()\n"
         "open(os.path.join(os.environ['QA_RESULTS'], 'late_module'), 'w').write(late)\n")


def start(name, policy):
    folder = OUT / name
    scripts, results = folder / "user-scripts", folder / "results"
    (scripts / "startup").mkdir(parents=True, exist_ok=True)
    results.mkdir(parents=True, exist_ok=True)
    (scripts / "startup" / "qa_command_port.py").write_text(STARTUP)
    environ = dict(os.environ, BLENDER_USER_SCRIPTS=str(scripts), QA_RESULTS=str(results),
                   ANGELO_CONNECTIONS_DIR=str(folder / "connections"), ANGELO_STATE_DIR=str(folder / "state"))
    environ.pop("ANGELO_POLICY_FILE", None)
    if policy is not None:
        (folder / "policy.json").write_text(json.dumps(policy))
        environ["ANGELO_POLICY_FILE"] = str(folder / "policy.json")
    done = subprocess.run([bpy.app.binary_path, "-b", "--python-expr", AFTER], env=environ, capture_output=True,
                          text=True, timeout=300)
    seen = {path.name: path.read_text() for path in results.iterdir()}
    (folder / "log.txt").write_text(done.stdout + done.stderr)
    return {"exit": done.returncode, **seen}


state = {"success": False}
try:
    refused = start("refused", {"AllowAddOnServers": False})
    allowed = start("allowed", None)
    state.update(refused=refused, allowed=allowed)
    scripts = ("import", "register", "thread", "after")
    state["checks"] = {
        "startup_script_refused_at_import_register_and_on_a_thread": all(refused.get(k) == "refused" for k in scripts),
        "angelos_own_server_opens_under_the_policy": refused.get("angelo") == "opened",
        "without_the_policy_every_server_opens": all(allowed.get(k) == "opened" for k in scripts + ("angelo",)),
        "every_listen_in_the_process_is_judged_natively": refused.get("native_installed") == "True",
        "a_listen_past_pythons_guard_is_refused_natively": refused.get("native") == "refused",
        "the_native_refusal_names_the_library_that_listened": "_socket" in refused.get("native_images", ""),
        "without_the_policy_a_native_listen_opens": allowed.get("native") == "opened",
        "a_module_loaded_later_is_patched_at_the_next_tick": refused.get("late_module") in (
            ("refused",) if sys.platform == "win32" else ("n/a",)),
        "without_the_policy_the_later_module_listens": allowed.get("late_module") in (
            ("opened",) if sys.platform == "win32" else ("n/a",)),
    }
    state["success"] = all(state["checks"].values())
except Exception as error:  # noqa: BLE001 - the receipt says what failed.
    state.update(error=str(error), traceback=traceback.format_exc())
(OUT / "addon-server-startup.json").write_text(json.dumps(state, indent=2))
print("ANGELO_ADDON_SERVER_STARTUP", json.dumps(state), flush=True)
sys.exit(0 if state["success"] else 1)
