# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The other machines that read a Windows VM bucket: a run never writes into a bucket another machine reads.

    gcloud compute instances list --project=P --format=json | python3 gcp_bucket_readers.py P ZONE VM BUCKET

Prints one ``name (status)`` line per other instance whose commands come from ``gs://BUCKET``: its ``angelo-bucket``
metadata names it, or it has none and ``BUCKET`` is ``<project>-<name>`` (the VM tool's default). Prints nothing when
``VM`` in ``ZONE`` is its only reader; one of the same name in another zone is another machine. It sees only this
project's instances: a machine in another project, or one an instance template would make, is not listed.

A machine reads its bucket's queue (``cmd*``), its sends (``input/``) and its tools at every boot, so even a
TERMINATED one is harmed by another's redo: its pending send is deleted and the other tree's
``input/confirmed-commit`` makes its next boot fail the tree check (a clone kept its parent's bucket, 2026-11-27).
"""

import json
import sys


def bucket_of(instance, project):
    """The bucket ``instance`` reads: its ``angelo-bucket`` metadata, else the VM tool's ``<project>-<name>``."""
    for item in (instance.get("metadata") or {}).get("items") or []:
        if item.get("key") == "angelo-bucket" and item.get("value"):
            return item["value"]
    return f"{project}-{instance.get('name', '')}"


def _is(instance, zone, vm):
    """Whether ``instance`` is ``vm`` in ``zone`` (a listing names the zone by its URL)."""
    return instance.get("name") == vm and str(instance.get("zone", "")).rsplit("/", 1)[-1] == zone


def other_readers(instances, project, zone, vm, bucket):
    return [f"{i.get('name')} ({i.get('status', '?')})" for i in instances
            if not _is(i, zone, vm) and bucket_of(i, project) == bucket]


def main(argv):
    if len(argv) != 5:
        print(__doc__.strip().splitlines()[2].strip(), file=sys.stderr)
        return 2
    project, zone, vm, bucket = argv[1:]
    for line in other_readers(json.load(sys.stdin), project, zone, vm, bucket):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
