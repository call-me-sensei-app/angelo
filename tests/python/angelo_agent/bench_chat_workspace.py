# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a chat's own folder costs a script (doc/angelo/script_confinement.rst, "Each chat's own folder: cost"), in
the app with the C confinement: the same build, the same scripts, run for a chat (``<chat id>/<call id>``) and for no
chat (``<call id>``), alternated ABAB in rounds so drift falls on both sides alike.

* ``run_us``: one admitted ``run_confined`` of a one-line script (the run's chat parsed, interned and scoped).
* ``open_us``: one ``open`` + ``read`` of a file in an ordinary folder, inside a script (each judged path compares
  one more key per registered parent).
* ``own_open_us``: the same in the chat's own folder (only the chat side can open it).

Every round is counted; the report gives each side's median, p25 and p75 and the median difference.
``blender --background --factory-startup --python bench_chat_workspace.py -- <work folder> [rounds]``
"""

import json
import os
import statistics
import sys
import time
from pathlib import Path

WORK = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
ROUNDS = int(sys.argv[sys.argv.index("--") + 2]) if len(sys.argv) > sys.argv.index("--") + 2 else 20
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
STATE = WORK / "state"
os.environ["ANGELO_STATE_DIR"] = str(STATE)
PLAIN = WORK / "plain"
for folder in (STATE, PLAIN):
    folder.mkdir(parents=True, exist_ok=True)
(PLAIN / "sample.txt").write_text("x" * 64)

from angelo_agent import chat_workspace, script_confinement as confinement  # noqa: E402
from angelo_agent import script_confinement_blender as blender_side  # noqa: E402
from confinement_attacks_admit import admit  # noqa: E402

PRIVATE, FAMILIES = blender_side.folders(str(STATE), str(WORK / "connections"), [], dict(os.environ))
confinement.install(private=PRIVATE, families=FAMILIES)
assert confinement.native(), "the bench measures the C confinement"
confinement._guard.install_wrappers()
CHAT = "0a7f1c3e-5b2d-4e6f-8a9b-1c2d3e4f5a6b"
OWN = chat_workspace.ensure(STATE, CHAT)
(OWN / "sample.txt").write_text("x" * 64)
counter = [0]


def run(source, chat, **names):
    counter[0] += 1
    key = ("%s/c%d" % (chat, counter[0])) if chat else "c%d" % counter[0]
    namespace = {"__name__": "__angelo_script__", "out": {}, **names}
    admit(key, source)
    confinement.run_confined(source, namespace, None, key)
    return namespace["out"]


RUNS, OPENS = 200, 2000
LOOP = ("import time\nstarted = time.perf_counter()\nfor _ in range(COUNT):\n"
        "    with open(PATH) as handle:\n        handle.read()\n"
        "out['us'] = (time.perf_counter() - started) / COUNT * 1e6")


def runs(chat):
    started = time.perf_counter()
    for _ in range(RUNS):
        run("x = 1", chat)
    return (time.perf_counter() - started) / RUNS * 1e6


def opens(chat, path):
    return run(LOOP, chat, COUNT=OPENS, PATH=str(path))["us"]


samples = {name: {"chat": [], "none": []} for name in ("run_us", "open_us")}
own = []
for warm in range(3):   # Warm-up, discarded: caches, the first resolve of each folder.
    runs(CHAT), runs(""), opens(CHAT, PLAIN / "sample.txt"), opens("", PLAIN / "sample.txt")
for round_number in range(ROUNDS):
    order = ("chat", "none") if round_number % 2 == 0 else ("none", "chat")
    for side in order:
        chat = CHAT if side == "chat" else ""
        samples["run_us"][side].append(runs(chat))
        samples["open_us"][side].append(opens(chat, PLAIN / "sample.txt"))
    own.append(opens(CHAT, OWN / "sample.txt"))


def summary(values):
    values = sorted(values)
    q = statistics.quantiles(values, n=4)
    return {"median": round(statistics.median(values), 3), "p25": round(q[0], 3), "p75": round(q[2], 3),
            "n": len(values)}


report = {"rounds": ROUNDS, "runs_per_sample": RUNS, "opens_per_sample": OPENS}
for name, sides in samples.items():
    report[name] = {side: summary(values) for side, values in sides.items()}
    report[name]["median_difference"] = round(statistics.median(
        [chat - none for chat, none in zip(sides["chat"], sides["none"])]), 3)
report["own_open_us"] = summary(own)
print("ANGELO_CHAT_WORKSPACE_BENCH " + json.dumps(report))
