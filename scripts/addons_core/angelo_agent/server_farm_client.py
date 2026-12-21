# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Remote ``angelo-server`` HTTP worker adapter for ``FarmRenderScheduler`` (v3.2.0)."""

from __future__ import annotations

from pathlib import Path

from . import server_offload_prefs as prefs
from .server_farm_scheduler import FarmWorkerNode


def make_remote_worker_node(
    worker_id,
    cohort,
    server_url,
    token,
    scene_file,
    *,
    pass_name="CLAY",
    base_payload=None,
    allow_insecure_http=False,
    timeout=300.0,
    weight=1,
):
    """Build a ``FarmWorkerNode`` backed by a remote ``angelo-server`` with CAS delta uploads."""
    from . import server_offload_client as client

    origin = prefs.normalize_server_url(server_url, allow_insecure_http=allow_insecure_http)
    pass_u = str(pass_name or "CLAY").upper()

    def _render_batch(frames, out_dir):
        ordered = sorted(int(f) for f in frames)
        if not ordered:
            return {}
        out_root = Path(out_dir)
        out_root.mkdir(parents=True, exist_ok=True)
        spans = []
        for f in ordered:
            if spans and f == spans[-1][1] + 1:
                spans[-1] = (spans[-1][0], f)
            else:
                spans.append((f, f))
        produced = {}
        for fs, fe in spans:
            pl = dict(base_payload or {})
            pl.setdefault("passes", [pass_u])
            pl.setdefault("export_mp4", False)
            pl["frame_start"] = fs
            pl["frame_end"] = fe
            res = client.run_offload_to_completion(
                origin, token, "blockout_render", pl, scene_file=scene_file,
                timeout=timeout, allow_insecure_http=allow_insecure_http,
            )
            if not res.get("ok"):
                raise client.OffloadError(res.get("error") or f"Remote render failed for frames {fs}..{fe}")
            jid = res["job_id"]
            for idx_i, f in enumerate(range(fs, fe + 1), start=1):
                rel = f"blockout_guides/{pass_u.lower()}/frame_{idx_i:04d}.png"
                produced[f] = client.download_artifact(
                    origin, token, jid, rel, out_root / f"job_{jid}",
                    timeout=min(120.0, timeout), allow_insecure_http=allow_insecure_http,
                )
        return produced

    return FarmWorkerNode(
        worker_id=str(worker_id),
        cohort=str(cohort),
        render_batch_fn=_render_batch,
        weight=max(1, int(weight)),
        metadata={"server_url": origin, "pass_name": pass_u},
    )
