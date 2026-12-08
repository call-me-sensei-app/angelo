# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Record the Fab panel's state changes while a person uses Angelo (live QA aid, not a suite).

``angelo --python tests/python/angelo_agent/fab_status_log.py``: every half second, when the Library's Fab view changes,
one JSON line with the time and its closed fields only (status, reason code, the can_* flags, search status, whether a
browser process of this Angelo runs) goes to ``ANGELO_QA_DIR/fab-status.jsonl``. No query, result, title, account,
page, cookie or profile content is read or written, so it can run while the person signs in.
"""
import json
import os
from pathlib import Path
import tempfile
import time

import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or tempfile.gettempdir()) / "fab-status.jsonl"
FIELDS = ("status", "reason_code", "search_status", "lookup_status", "can_connect", "can_search", "can_disconnect",
          "expired_sign_in", "account_verified", "import_ready")
last = None


def browsers():
    """How many of this Angelo's children are Chrome (the Fab browser runs as its child)."""
    count = 0
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                fields = Path("/proc", name, "stat").read_text().rsplit(")", 1)[1].split()
                if int(fields[1]) == os.getpid() and "chrome" in Path("/proc", name, "comm").read_text():
                    count += 1
            except (OSError, ValueError, IndexError):
                pass
    return count


def tick():
    global last
    try:
        from angelo_agent import fab_ui
        view = fab_ui.snapshot() or {}
    except Exception as error:  # noqa: BLE001  Not loaded yet, or gone at quit.
        view = {"status": "unavailable:" + type(error).__name__}
    row = {key: view.get(key) for key in FIELDS}
    row["browsers"] = browsers()
    if row != last:
        last = row
        with OUT.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(dict(row, at=time.strftime("%H:%M:%S"))) + "\n")
    return 0.5


bpy.app.timers.register(tick, first_interval=1.0, persistent=True)
