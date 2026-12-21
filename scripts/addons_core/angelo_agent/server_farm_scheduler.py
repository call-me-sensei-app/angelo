# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Multi-worker / multi-endpoint frame-lease render scheduler with Frame-1 MAE calibration (v3.2.0).

Distributes sparse dirty animation frames across local and remote ``angelo-server`` GPU
workers while integrating directly with ``FrameStore`` (cached frames are materialized
locally and never dispatched) and ``CasChunkStore`` (remote workers receive delta uploads).

For heterogeneous hardware cohorts (e.g., Apple Silicon Metal + Linux CUDA/OptiX), runs a
parallel Frame-1 MAE calibration render comparing each secondary cohort against the primary
cohort before leasing bulk frames, automatically quarantining cohorts whose normalized image
error exceeds ``max_cohort_mae``.
"""

from __future__ import annotations

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time

from . import frame_store, shared_replace

DEFAULT_LEASE_BATCH_SIZE = 4
DEFAULT_MAX_COHORT_MAE = 0.02
DEFAULT_MAX_RETRIES_PER_FRAME = 2


@dataclass
class FarmWorkerNode:
    """Descriptor for one local or remote render worker participating in sequence leasing."""

    worker_id: str
    cohort: str
    render_batch_fn: object  # callable(frames: list[int], out_dir: Path) -> dict[int, Path]
    weight: int = 1
    max_consecutive_failures: int = 2
    metadata: dict = field(default_factory=dict)


def _safe_dir_slug(raw):
    clean = "".join(ch if (ch.isalnum() or ch in {"-", "_"}) else "_" for ch in str(raw or "worker"))
    return (clean[:48] or "worker")


def _atomic_copy_file(src, dest):
    dest_p = Path(dest)
    dest_p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".angelo_fm_", dir=str(dest_p.parent))
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        with shared_replace.open_file(src, nofollow=True) as sfh, open(tmp, "wb") as dfh:
            shutil.copyfileobj(sfh, dfh, 1024 * 1024)
        shared_replace.replace(tmp, dest_p)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _decode_frame_rgb_float(path):
    """Decode PNG (or Blender-supported image) to float32 HxWx3 [0,1] (lazy NumPy)."""
    from . import post_review_guide

    p = Path(path)
    if p.suffix.lower() != ".png":
        return None, f"Calibration decoder supports 8-bit PNG (got {p.suffix or 'unknown'})"
    try:
        arr = post_review_guide._decode_png_bytes_rgba(shared_replace.read_bytes(p), name=p.name)
        if arr is None:
            return None, "Could not decode calibration PNG"
        return post_review_guide._to_rgb_float(arr), ""
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)


def compare_calibration_frames(primary_path, secondary_path):
    """Return normalized RGB MAE & RMSE between two rendered calibration frames."""
    import numpy as np

    a, err_a = _decode_frame_rgb_float(primary_path)
    if a is None:
        return {"ok": False, "mae": 1.0, "rmse": 1.0, "error": err_a}
    b, err_b = _decode_frame_rgb_float(secondary_path)
    if b is None:
        return {"ok": False, "mae": 1.0, "rmse": 1.0, "error": err_b}
    if a.shape != b.shape:
        return {
            "ok": False,
            "mae": 1.0,
            "rmse": 1.0,
            "error": f"Resolution mismatch: {a.shape[:2]} vs {b.shape[:2]}",
        }
    diff = np.abs(a - b)
    mae = float(np.mean(diff))
    rmse = float(np.sqrt(np.mean(diff * diff)))
    return {"ok": True, "mae": round(mae, 6), "rmse": round(rmse, 6)}


class FarmRenderScheduler:
    """Lease-based multi-worker frame dispatcher with FrameStore reuse & cohort MAE gating."""

    def __init__(
        self,
        workers,
        *,
        store=None,
        lease_batch_size=DEFAULT_LEASE_BATCH_SIZE,
        max_cohort_mae=DEFAULT_MAX_COHORT_MAE,
        max_retries=DEFAULT_MAX_RETRIES_PER_FRAME,
    ):
        self.workers = list(workers or ())
        if not self.workers:
            raise ValueError("FarmRenderScheduler requires at least one FarmWorkerNode")
        self.store = store
        self.lease_batch_size = max(1, int(lease_batch_size))
        self.max_cohort_mae = max(0.0, float(max_cohort_mae))
        self.max_retries = max(0, int(max_retries))

    def _render_cal_one(self, worker, ref_frame, dest_dir, cancel_event):
        last_err = ""
        dest_dir.mkdir(parents=True, exist_ok=True)
        for _attempt in range(max(1, self.max_retries + 1)):
            if cancel_event is not None and cancel_event.is_set():
                return None, "cancelled"
            try:
                out = worker.render_batch_fn([int(ref_frame)], dest_dir) or {}
                cand = out.get(int(ref_frame))
                if cand and frame_store.verify_frame_integrity(cand)[0]:
                    return cand, ""
                last_err = "Calibration frame failed integrity check"
            except Exception as exc:  # noqa: BLE001
                last_err = str(exc)
        return None, last_err

    def calibrate_cohorts(self, ref_frame, cal_root, *, cancel_event=None):
        """Render ``ref_frame`` in parallel across unique cohorts and gate by ``max_cohort_mae``."""
        primary = self.workers[0]
        primary_cohort = primary.cohort
        by_cohort = {}
        for w in self.workers:
            by_cohort.setdefault(w.cohort, w)

        report = {
            "ref_frame": int(ref_frame),
            "primary_cohort": primary_cohort,
            "max_mae": self.max_cohort_mae,
            "cohorts": {},
            "primary_frame_path": "",
        }
        if len(by_cohort) <= 1:
            report["cohorts"][primary_cohort] = {"accepted": True, "mae": 0.0, "primary": True}
            return list(self.workers), report

        cal_dir = Path(cal_root) / "_calibration"
        cal_dir.mkdir(parents=True, exist_ok=True)

        rendered = {}
        with ThreadPoolExecutor(max_workers=len(by_cohort), thread_name_prefix="angelo-cal") as pool:
            futs = {
                cohort: pool.submit(
                    self._render_cal_one,
                    worker,
                    ref_frame,
                    cal_dir / f"cohort_{_safe_dir_slug(worker.worker_id)}",
                    cancel_event,
                )
                for cohort, worker in by_cohort.items()
            }
            for cohort, fut in futs.items():
                rendered[cohort] = fut.result()

        prim_path, prim_err = rendered[primary_cohort]
        if not prim_path:
            report["cohorts"][primary_cohort] = {"accepted": False, "error": prim_err, "primary": True}
            return [], report

        report["primary_frame_path"] = str(prim_path)
        report["cohorts"][primary_cohort] = {"accepted": True, "mae": 0.0, "rmse": 0.0, "primary": True}
        accepted_cohorts = {primary_cohort}

        for cohort, (sec_path, sec_err) in rendered.items():
            if cohort == primary_cohort:
                continue
            if not sec_path:
                report["cohorts"][cohort] = {"accepted": False, "mae": 1.0, "error": sec_err}
                continue
            cmp_res = compare_calibration_frames(prim_path, sec_path)
            accepted = bool(cmp_res.get("ok")) and float(cmp_res.get("mae", 1.0)) <= self.max_cohort_mae
            report["cohorts"][cohort] = {
                "accepted": accepted,
                "mae": cmp_res.get("mae"),
                "rmse": cmp_res.get("rmse"),
                "error": cmp_res.get("error", ""),
            }
            if accepted:
                accepted_cohorts.add(cohort)

        return [w for w in self.workers if w.cohort in accepted_cohorts], report

    def render_sequence(
        self,
        *,
        frames,
        output_dir,
        scene_digest="",
        render_settings=None,
        asset_digests=None,
        pass_name="BEAUTY",
        ext=".png",
        filename_fn=None,
        calibrate_mixed_cohorts=True,
        cancel_event=None,
    ):
        """Render a sparse sequence across available workers with FrameStore caching & lease recovery."""
        started = time.monotonic()
        # Preserve caller order while deduplicating repeated frame numbers.
        ordered = list(dict.fromkeys(int(f) for f in frames))
        out_root = Path(output_dir).resolve()
        out_root.mkdir(parents=True, exist_ok=True)
        name_fn = filename_fn or (lambda f: f"frame_{int(f):04d}{ext}")
        primary = self.workers[0]
        primary_cohort = primary.cohort

        def _key_for(f, cohort_id):
            return frame_store.compute_frame_key(
                scene_digest=scene_digest,
                frame=f,
                render_settings=render_settings,
                pass_name=pass_name,
                asset_digests=asset_digests,
                cohort=cohort_id,
            )

        # 1. Check FrameStore & materialize cached hits first.
        cached_frames = []
        dirty_frames = []
        frame_paths = {}
        for f in ordered:
            dest = out_root / name_fn(f)
            if self.store is not None and scene_digest:
                if self.store.materialize(_key_for(f, primary_cohort), dest, ext=ext):
                    cached_frames.append(f)
                    frame_paths[f] = str(dest)
                    continue
            dirty_frames.append(f)

        if not dirty_frames:
            return {
                "ok": True,
                "frames_total": len(ordered),
                "frames_cached": len(cached_frames),
                "frames_rendered": 0,
                "frames_failed": [],
                "hit_rate": 1.0 if ordered else 0.0,
                "calibration": {"skipped": True, "reason": "all_cached"},
                "worker_stats": {},
                "frame_paths": {str(f): frame_paths[f] for f in ordered},
                "elapsed_ms": round((time.monotonic() - started) * 1000.0, 2),
            }

        scratch_root = Path(tempfile.mkdtemp(prefix=".angelo_farm_", dir=str(out_root)))
        try:
            # 2. Mixed-hardware Frame-1 MAE calibration if >1 cohort participates.
            calibration = {"skipped": True, "reason": "single_cohort"}
            active_workers = list(self.workers)
            calibrated = False
            reused_cal_frame = False
            if calibrate_mixed_cohorts and len({w.cohort for w in self.workers}) > 1:
                active_workers, calibration = self.calibrate_cohorts(
                    dirty_frames[0], scratch_root, cancel_event=cancel_event
                )
                if not active_workers:
                    return {
                        "ok": False,
                        "error": "No worker cohort passed Frame-1 calibration",
                        "frames_total": len(ordered),
                        "frames_cached": len(cached_frames),
                        "frames_rendered": 0,
                        "frames_failed": list(dirty_frames),
                        "calibration": calibration,
                        "worker_stats": {},
                        "frame_paths": {str(f): frame_paths[f] for f in cached_frames},
                        "elapsed_ms": round((time.monotonic() - started) * 1000.0, 2),
                    }
                calibrated = True
                cal_path = calibration.get("primary_frame_path")
                ref_f = dirty_frames[0]
                if cal_path and Path(cal_path).is_file():
                    dest_ref = out_root / name_fn(ref_f)
                    if self.store is not None and scene_digest:
                        blob = self.store.put(
                            _key_for(ref_f, primary_cohort),
                            cal_path,
                            metadata={"frame": ref_f, "cohort": primary_cohort},
                        )
                        _atomic_copy_file(blob, dest_ref)
                    else:
                        _atomic_copy_file(cal_path, dest_ref)
                    frame_paths[ref_f] = str(dest_ref)
                    dirty_frames = dirty_frames[1:]
                    reused_cal_frame = True

            # 3. Dynamic lease queue with Condition wait so healthy workers recover in-flight crashes!
            lock = threading.Lock()
            cond = threading.Condition(lock)
            pending = deque(dirty_frames)
            in_flight = 0
            retries = {f: 0 for f in dirty_frames}
            failed = []
            rendered_count = 1 if reused_cal_frame else 0
            worker_stats = {
                w.worker_id: {
                    "cohort": w.cohort,
                    "frames_done": 1 if (reused_cal_frame and w.worker_id == primary.worker_id) else 0,
                    "batches": 1 if (reused_cal_frame and w.worker_id == primary.worker_id) else 0,
                    "failures": 0,
                    "quarantined": False,
                }
                for w in active_workers
            }
            consecutive_fails = {w.worker_id: 0 for w in active_workers}

            def _worker_loop(worker):
                nonlocal rendered_count, in_flight
                wid = worker.worker_id
                w_out = scratch_root / f"worker_{_safe_dir_slug(wid)}"
                w_out.mkdir(parents=True, exist_ok=True)
                batch_sz = max(1, int(self.lease_batch_size) * max(1, int(worker.weight)))
                store_cohort = primary_cohort if (calibrated or worker.cohort == primary_cohort) else worker.cohort

                while True:
                    with cond:
                        while True:
                            if cancel_event is not None and cancel_event.is_set():
                                cond.notify_all()
                                return
                            if consecutive_fails[wid] >= worker.max_consecutive_failures:
                                worker_stats[wid]["quarantined"] = True
                                cond.notify_all()
                                return
                            if pending:
                                lease = []
                                while pending and len(lease) < batch_sz:
                                    lease.append(pending.popleft())
                                in_flight += 1
                                break
                            if in_flight == 0:
                                return
                            cond.wait(timeout=0.25)

                    try:
                        returned = worker.render_batch_fn(list(lease), w_out) or {}
                    except Exception:  # noqa: BLE001
                        returned = {}
                        with cond:
                            in_flight -= 1
                            worker_stats[wid]["failures"] += 1
                            consecutive_fails[wid] += 1
                            for f in lease:
                                if retries[f] < self.max_retries:
                                    retries[f] += 1
                                    pending.append(f)
                                else:
                                    failed.append(f)
                            cond.notify_all()
                        continue

                    batch_ok = 0
                    missing_in_batch = []
                    for f in lease:
                        src = returned.get(f)
                        try:
                            if not src:
                                missing_in_batch.append(f)
                                continue
                            dest = out_root / name_fn(f)
                            if self.store is not None and scene_digest:
                                blob = self.store.put(
                                    _key_for(f, store_cohort),
                                    src,
                                    metadata={"frame": f, "worker": wid, "cohort": store_cohort},
                                )
                                _atomic_copy_file(blob, dest)
                            else:
                                if not frame_store.verify_frame_integrity(src)[0]:
                                    missing_in_batch.append(f)
                                    continue
                                _atomic_copy_file(src, dest)
                            with lock:
                                frame_paths[f] = str(dest)
                                rendered_count += 1
                                worker_stats[wid]["frames_done"] += 1
                            batch_ok += 1
                        except Exception:  # noqa: BLE001
                            missing_in_batch.append(f)

                    with cond:
                        in_flight -= 1
                        worker_stats[wid]["batches"] += 1
                        if batch_ok > 0 and not missing_in_batch:
                            consecutive_fails[wid] = 0
                        elif missing_in_batch:
                            worker_stats[wid]["failures"] += 1
                            consecutive_fails[wid] += 1
                            for f in missing_in_batch:
                                if retries[f] < self.max_retries:
                                    retries[f] += 1
                                    pending.append(f)
                                else:
                                    failed.append(f)
                        cond.notify_all()

            if pending:
                with ThreadPoolExecutor(max_workers=len(active_workers), thread_name_prefix="angelo-farm") as pool:
                    futs = [pool.submit(_worker_loop, w) for w in active_workers]
                    for fut in futs:
                        fut.result()

            while pending:
                failed.append(pending.popleft())
            failed_sorted = sorted(set(failed))
            return {
                "ok": not failed_sorted and not (cancel_event is not None and cancel_event.is_set()),
                "frames_total": len(ordered),
                "frames_cached": len(cached_frames),
                "frames_rendered": rendered_count,
                "frames_failed": failed_sorted,
                "hit_rate": round(len(cached_frames) / max(1, len(ordered)), 4),
                "calibration": calibration,
                "worker_stats": worker_stats,
                "frame_paths": {str(f): frame_paths[f] for f in ordered if f in frame_paths},
                "elapsed_ms": round((time.monotonic() - started) * 1000.0, 2),
            }
        finally:
            shutil.rmtree(scratch_root, ignore_errors=True)
