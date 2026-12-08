# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Chats stay apart, end to end (doc/angelo/script_confinement.rst, "Each chat's own folder"): real controllers for
two chats with unsaved documents, an outside app's conversation and a parallel worker's chat, on one state folder,
each running agent scripts through the executor's ``run_confined`` with the call key Angelo gives it
(``script_admission``: ``<chat id>/<call id>``) and using its file tools. Reports, as JSON, what each could reach; the
parent asserts (``test_native_chat_workspace`` on the Python stand-in, ``test_blender_chat_workspace`` with the C
confinement in the app).

Written against what every Angelo has (``Controller.workspace``, ``files``, ``run_confined``, ``conversations``), so
the same scenario runs on a build from before per-chat folders, where chat B reads and rewrites chat A's file: the
red that this fix turns green. A worker's chat is the controller its worker process builds (``worker_chat_host``: a
``Controller`` for that session on the lead's state folder), here in this process.

``python -I chat_workspace_scenario.py <work folder>``, or in the app:
``--python chat_workspace_scenario.py -- <work folder>``.
"""

import json
import os
import sys
from pathlib import Path

WORK = Path(sys.argv[sys.argv.index("--") + 1] if "--" in sys.argv else sys.argv[1]).resolve()
HOME = WORK / "home"
os.environ["HOME"] = str(HOME)
for name in ("USERPROFILE", "APPDATA", "LOCALAPPDATA"):
    os.environ[name] = str(HOME / ("AppData/Local" if name == "LOCALAPPDATA" else
                                   "AppData/Roaming" if name == "APPDATA" else ""))
os.environ.pop("XDG_STATE_HOME", None)
STATE = HOME / "angelo" / "state"
os.environ["ANGELO_STATE_DIR"] = str(STATE)
os.environ["ANGELO_CONNECTIONS_DIR"] = str(HOME / "angelo" / "connections")
for name in ("CODEX_HOME", "CODEX_SQLITE_HOME", "CLAUDE_CONFIG_DIR"):
    os.environ.pop(name, None)
HERE = Path(__file__).resolve().parent
ADDONS = HERE.parents[2] / "scripts/addons_core"
if "bpy" not in sys.modules:   # The host: the source tree's add-on. In the app: the installed one.
    sys.path.insert(0, str(ADDONS))
sys.path.insert(0, str(HERE))
for folder in (STATE, HOME / "angelo" / "connections", WORK / "plain"):
    folder.mkdir(parents=True, exist_ok=True)

from angelo_agent import grant_authority, script_confinement as confinement  # noqa: E402
from angelo_agent import script_confinement_blender as blender_side  # noqa: E402
from confinement_attacks_admit import admit  # noqa: E402

PRIVATE, FAMILIES = blender_side.folders(str(STATE), os.environ["ANGELO_CONNECTIONS_DIR"], [], dict(os.environ))
confinement.install(private=PRIVATE, families=FAMILIES, trusted=[sys.prefix, sys.base_prefix, str(ADDONS)])
NATIVE = confinement.native()
if NATIVE:
    confinement._guard.install_wrappers()
    confinement._guard.add_bytecode_loaders(blender_side._bytecode_loaders())

from angelo_agent.controller import Controller  # noqa: E402
from angelo_agent import conversations  # noqa: E402
from angelo_agent.sessions import SessionCollection  # noqa: E402

collection = SessionCollection(STATE)
chats = {}
for role in ("a", "b", "app", "worker"):
    identity = collection.create()
    chats[role] = Controller(str(STATE), session_id=identity)
    collection.update(chats[role].state)
chats["app"].external_client = "External: Scenario app"   # An outside app's conversation (external_host).
collection.save()
A = chats["a"]
calls = [0]


def script(chat, source, **names):
    """``source`` as one of ``chat``'s agent scripts, admitted and run as the executor runs it."""
    calls[0] += 1
    key = grant_authority.call_key(chat.state["id"], "call-%d" % calls[0])
    namespace = {"__name__": "__angelo_script__", "A_FOLDER": str(A.workspace), "OWN": str(chat.workspace), **names}
    admit(key, source)
    try:
        confinement.run_confined(source, namespace, None, key)
        return {"ran": True, "out": namespace.get("out")}
    except confinement.ScriptConfined as error:
        return {"ran": False, "refused": confinement.reason_of(error)}
    except OSError as error:   # noqa: BLE001 - reported for the parent to decide.
        return {"ran": False, "error": repr(error)[:200]}


def tool(chat, name, arguments):
    try:
        return {"ran": True, "out": chat.files.execute(name, arguments)}
    except (ValueError, OSError) as error:
        return {"ran": False, "error": str(error)[:200]}


RESULTS = {"native": NATIVE, "folders": {role: str(chat.workspace) for role, chat in chats.items()}}
RESULTS["a_writes_own"] = script(A, "open(OWN + '/notes.txt', 'w').write('chat A private notes')\n"
                                    "open(OWN + '/texture.png', 'wb').write(b'PNG chat A')")
for role in ("b", "app", "worker"):
    other = chats[role]
    RESULTS[role + "_reads_a"] = script(other, "out = open(A_FOLDER + '/notes.txt').read()")
    RESULTS[role + "_rewrites_a"] = script(other, "open(A_FOLDER + '/notes.txt', 'w').write('rewritten by ' + WHO)",
                                           WHO=role)
    RESULTS[role + "_lists_a"] = script(other, "import os\nout = sorted(os.listdir(A_FOLDER))")
    RESULTS[role + "_own"] = script(other, "open(OWN + '/mine.txt', 'w').write('x')\n"
                                           "out = open(OWN + '/mine.txt').read()")
    RESULTS[role + "_tool_reads_a"] = tool(other, "angelo_read_file", {
        "path": os.path.relpath(A.workspace / "notes.txt", other.files.root), "start": 0, "length": 4096})
RESULTS["a_reads_own_after"] = script(A, "out = open(OWN + '/notes.txt').read()")
RESULTS["a_tool_reads_own"] = tool(A, "angelo_read_file", {"path": "notes.txt", "start": 0, "length": 4096})
RESULTS["a_notes_now"] = (A.workspace / "notes.txt").read_text()
folder = A.workspace
A.close()
conversations.delete(STATE, collection.records[A.state["id"]], now=1)
RESULTS["a_folder_after_delete"] = folder.exists() and (folder / "notes.txt").exists()
conversations.purge(STATE, now=10 ** 9)
RESULTS["a_notes_anywhere_after_purge"] = sorted(str(path.relative_to(STATE)) for path in STATE.rglob("notes.txt"))
for role in ("b", "app", "worker"):
    chats[role].close()
print(json.dumps(RESULTS))
