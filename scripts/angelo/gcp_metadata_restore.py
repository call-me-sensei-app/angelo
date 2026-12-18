# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What puts a VM's metadata back as it was before a run: every key the run set, changed or removed.

gcp_windows_mcp_live.sh removes a bench's leftover ``angelo-bench-*`` keys (so a hold can never become a billed bench)
and the VM tool's send sets ``angelo-stages``, ``angelo-src-commit``, ``angelo-src-nonce`` and ``angelo-hold-minutes``.
The Codex run on angelo-win-aids-astra-a-c1 (2026-11-27) left all of that behind: 14 bench keys gone and
``angelo-stages`` at ``gui``, so the machine's next start would have run this run's stage instead of its owner's.
Keys the driver hands back itself (``--leave``: its lock, and a bucket it moves only when that is safe) are never
touched.

    python3 gcp_metadata_restore.py BEFORE.json VALUES_DIR [--leave key,key] < NOW.json

BEFORE/NOW are ``gcloud compute instances describe --format=json``. Prints two lines, ``set <key>=<file>,...`` (each
value in its own file, since ``--metadata-from-file`` splits on commas and a value may hold one) and
``remove <key>,...``; a bare ``set`` and ``remove`` when the metadata is already as before.
"""

import argparse
import json
import re
import sys
from pathlib import Path

KEY = re.compile(r"^[A-Za-z0-9_-]+$")   # GCE metadata keys; anything else would break the comma-joined lists.


def items(describe):
    return {item["key"]: item.get("value", "") for item in describe.get("metadata", {}).get("items", [])}


def plan(before, now, leave=()):
    """``(to_set, to_remove)``: the keys whose value differs from before (or vanished), and the keys added since."""
    old, new = items(before), items(now)
    keys = [key for key in sorted(set(old) | set(new)) if key not in leave and old.get(key) != new.get(key)]
    for key in keys:
        if not KEY.match(key):
            raise ValueError("metadata key %r can't be restored safely" % key)
    return {key: old[key] for key in keys if key in old}, [key for key in keys if key not in old]


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("before")
    parser.add_argument("values")
    parser.add_argument("--leave", default="")
    args = parser.parse_args(argv)
    folder = Path(args.values).resolve()
    if "," in str(folder) or "=" in str(folder):
        raise SystemExit("the values folder's path can't hold ',' or '=' (gcloud splits on them)")
    to_set, to_remove = plan(json.loads(Path(args.before).read_text(encoding="utf-8")), json.load(sys.stdin),
                             {key for key in args.leave.split(",") if key})
    folder.mkdir(parents=True, exist_ok=True)
    for key, value in to_set.items():
        (folder / key).write_text(value, encoding="utf-8", newline="")
    print(("set " + ",".join("%s=%s" % (key, folder / key) for key in to_set)).rstrip())
    print(("remove " + ",".join(to_remove)).rstrip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
