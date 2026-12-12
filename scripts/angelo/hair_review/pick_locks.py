# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Write an offline lock picker to stdout from a completed Angelo hair review."""

import argparse
import base64
import hashlib
import json
from pathlib import Path
import sys


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _id_png(path):
    data = path.read_bytes()
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError(f"Invalid ID image {path.name}")
    return "data:image/png;base64," + base64.b64encode(data).decode("ascii")


def report(spec_path):
    """The caller places the HTML beside the spec. Color and clay stay in .spec_renders."""
    root = spec_path.parent
    audit = _read(root / "audit_spec.json")
    source = spec_path.read_bytes()
    if audit["spec_sha256"] != hashlib.sha256(source).hexdigest():
        raise ValueError("Spec changed since the review. Rebuild it before picking locks.")
    spec = json.loads(source)
    legend = _read(root / "id_matte_legend.json")
    colors = audit["id_matte_fragments"]["color_space"]
    channel = {"srgb": "srgb_255", "linear": "rgb_255"}[colors]
    counts = {record["id"]: record["tris"] for record in audit["locks"]}
    data = []
    for i, layer in enumerate(spec["layers"]):
        for j, lock in enumerate(layer.get("locks", [])):
            name = lock["id"]
            meta = legend[name]
            if meta["layer"] != layer["name"]:
                raise ValueError(f"Wrong layer in ID legend for {name}")
            data.append(dict(name=name, layer=layer["name"], mode=meta["mode"], tris=counts[name],
                             rgb=meta[channel], path=f"/layers/{i}/locks/{j}", lock=lock))
    if len(data) != audit["total_locks"]:
        raise ValueError("Lock count does not match review")

    # Inline only the ID buffers needed for pixel reads, even under file:// origin rules.
    views = {}
    for view in ("000", "090", "180", "270"):
        folder = root / ".spec_renders"
        if all((folder / f"{kind}_{view}.png").is_file() for kind in ("id", "cel", "clay")):
            views[view] = _id_png(folder / f"id_{view}.png")
    if not views or not data:
        raise ValueError("Review needs a lock and matching ID, color and clay renders")
    payload = json.dumps(dict(views=views, locks=data), ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    template = Path(__file__).with_name("picker.html").read_text(encoding="utf-8")
    return template.replace("<!--LOCK_DATA-->", payload.replace("<", "\\u003c"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path, help="JSON used by the hair review CLI")
    try:
        sys.stdout.buffer.write(report(parser.parse_args().spec).encode("utf-8"))
    except (KeyError, OSError, ValueError, TypeError) as exc:
        parser.error(f"Cannot read the finished hair review ({exc})")
