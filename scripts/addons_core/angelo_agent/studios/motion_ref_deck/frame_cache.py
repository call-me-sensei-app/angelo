# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bounded LRU frame cache, per-clip worker decoders & main-thread GPU texture pump for Motion Reference Deck."""

from array import array
from collections import OrderedDict
import queue
import threading
import time

from . import frame_source as fs

MAX_CACHED_FRAMES = 72
MAX_GPU_TEXTURES = 36
MAX_ACTIVE_WORKERS = 16
ERROR_RETRY_SECS = 5.0
_DROPPED = object()


class _ClipWorker:
    """Single-worker thread owning one native ``_angelo_movie`` handle for lock-free parallel clip decoding."""

    def __init__(self, path_str, epoch, on_open_failed):
        self.path_str = path_str
        self.epoch = int(epoch)
        self._on_open_failed = on_open_failed
        self._q = queue.Queue(maxsize=4)
        self._stop = threading.Event()
        self._handle = None
        self._thread = threading.Thread(target=self._run, name="angelo-refdeck-dec", daemon=True)
        self._thread.start()

    def submit(self, key, frame_idx, max_w, max_h, on_done):
        """Enqueue a decode request, coalescing stale queued items and returning any dropped keys."""
        dropped = []
        while self._q.full():
            try:
                old = self._q.get_nowait()
                if old is not None:
                    dropped.append(old[0])
            except queue.Empty:
                break
        try:
            self._q.put_nowait((key, int(frame_idx), int(max_w), int(max_h), on_done))
        except queue.Full:
            dropped.append(key)
        return dropped

    def _drain_remaining_as_dropped(self):
        while True:
            try:
                old = self._q.get_nowait()
            except queue.Empty:
                break
            if old is not None:
                old[4](self.epoch, old[0], 0, 0, None, _DROPPED)

    def _run(self):
        native = fs.native_movie_module()
        if native is None:
            self._drain_remaining_as_dropped()
            self._on_open_failed(self.epoch, self, self.path_str, "Native movie decoder unavailable")
            return
        try:
            info = native.open(self.path_str)
            self._handle = info["handle"]
        except Exception as exc:
            self._drain_remaining_as_dropped()
            self._on_open_failed(self.epoch, self, self.path_str, str(exc) or "Could not open movie")
            return
        try:
            while not self._stop.is_set():
                try:
                    item = self._q.get(timeout=0.15)
                except queue.Empty:
                    continue
                if item is None:
                    break
                key, frame_idx, max_w, max_h, on_done = item
                # Drain to the newest pending request, marking superseded keys DROPPED.
                while True:
                    try:
                        newer = self._q.get_nowait()
                    except queue.Empty:
                        break
                    if newer is None:
                        on_done(self.epoch, key, 0, 0, None, _DROPPED)
                        self._stop.set()
                        break
                    on_done(self.epoch, key, 0, 0, None, _DROPPED)
                    key, frame_idx, max_w, max_h, on_done = newer
                if self._stop.is_set():
                    break
                try:
                    w, h, raw_bytes = native.decode(self._handle, frame_idx, max_w, max_h)
                    floats = array("f")
                    floats.frombytes(raw_bytes)
                    on_done(self.epoch, key, int(w), int(h), floats, None)
                except Exception as exc:
                    on_done(self.epoch, key, 0, 0, None, str(exc))
        finally:
            self._drain_remaining_as_dropped()
            if self._handle is not None:
                try:
                    native.close(self._handle)
                except Exception:
                    pass
                self._handle = None

    def close(self):
        self._stop.set()
        while self._q.full():
            try:
                old = self._q.get_nowait()
                if old is not None:
                    old[4](self.epoch, old[0], 0, 0, None, _DROPPED)
            except queue.Empty:
                break
        try:
            self._q.put_nowait(None)
        except queue.Full:
            pass
        if self._thread.is_alive():
            self._thread.join(timeout=0.5)


class ReferenceFrameCache:
    """Thread-safe LRU cache separating background decode from main-thread ``gpu.types.GPUTexture`` uploads."""

    def __init__(self, max_frames=MAX_CACHED_FRAMES, max_textures=MAX_GPU_TEXTURES):
        self._lock = threading.Lock()
        self._epoch = 0
        self._max_frames = int(max_frames)
        self._max_textures = int(max_textures)
        self._pixels = OrderedDict()          # (path, frame, max_w, max_h) -> (w, h, array('f'))
        self._ready_q = queue.Queue(maxsize=24)  # bounded queue for main-thread texture uploads
        self._inflight = set()
        self._errors = {}                     # path -> (err_msg, retry_after_monotonic)
        self._workers = OrderedDict()         # path -> _ClipWorker (bounded LRU)
        self._textures = OrderedDict()        # (path, frame, max_w, max_h) -> (GPUTexture, w, h)
        self._last_tex_by_path = {}           # path -> (GPUTexture, w, h) fallback while next frame decodes

    def _enqueue_ready(self, item):
        for _ in range(4):
            try:
                self._ready_q.put_nowait(item)
                return
            except queue.Full:
                try:
                    old = self._ready_q.get_nowait()
                except queue.Empty:
                    continue
                if old and old[0] in ("REUPLOAD", "FALLBACK_DECODE") and len(old) >= 3:
                    with self._lock:
                        self._inflight.discard(old[2])

    def _on_worker_open_failed(self, epoch, worker, path_str, err_msg):
        with self._lock:
            if epoch != self._epoch:
                return
            if self._workers.get(path_str) is worker:
                self._workers.pop(path_str, None)
            self._errors[path_str] = (str(err_msg), time.monotonic() + ERROR_RETRY_SECS)
            stale = [k for k in self._inflight if k[0] == path_str]
            for k in stale:
                self._inflight.discard(k)

    def _on_worker_done(self, epoch, key, w, h, floats, err):
        with self._lock:
            if epoch != self._epoch:
                return
            self._inflight.discard(key)
            if err is _DROPPED:
                return
            if err:
                self._errors[key[0]] = (str(err), time.monotonic() + ERROR_RETRY_SECS)
                return
            self._errors.pop(key[0], None)
            self._pixels[key] = (w, h, floats)
            self._pixels.move_to_end(key)
            while len(self._pixels) > self._max_frames:
                self._pixels.popitem(last=False)
        self._enqueue_ready(("UPLOAD", epoch, key, w, h, floats))

    def request_texture(self, path_str, frame_idx, *, max_w=512, max_h=512, media_kind="VIDEO"):
        """Non-blocking call for draw paths: returns ``(GPUTexture|None, w, h, status)`` without touching disk."""
        pstr = str(path_str)
        key = (pstr, int(frame_idx), int(max_w), int(max_h))
        tex_entry = self._textures.get(key)
        if tex_entry is not None:
            self._textures.move_to_end(key)
            return tex_entry[0], tex_entry[1], tex_entry[2], "READY"

        evicted_worker = None
        ready_item = None
        now = time.monotonic()
        with self._lock:
            ep = self._epoch
            err_entry = self._errors.get(pstr)
            if err_entry is not None:
                if now < err_entry[1]:
                    return None, 0, 0, "ERROR"
                # Backoff expired: allow one fresh retry.
                self._errors.pop(pstr, None)

            pix_entry = self._pixels.get(key)
            if pix_entry is not None:
                # Re-upload evicted GPU texture from still-cached decoded pixels!
                self._pixels.move_to_end(key)
                if key not in self._inflight:
                    self._inflight.add(key)
                    ready_item = ("REUPLOAD", ep, key, pix_entry[0], pix_entry[1], pix_entry[2])
            elif key not in self._inflight:
                self._inflight.add(key)
                if media_kind == "VIDEO" and fs.native_movie_module() is not None:
                    worker = self._workers.get(pstr)
                    if worker is None:
                        worker = _ClipWorker(pstr, ep, self._on_worker_open_failed)
                        self._workers[pstr] = worker
                        if len(self._workers) > MAX_ACTIVE_WORKERS:
                            _old_p, evicted_worker = self._workers.popitem(last=False)
                    else:
                        self._workers.move_to_end(pstr)
                    dropped_keys = worker.submit(key, frame_idx, max_w, max_h, self._on_worker_done)
                    for dk in dropped_keys:
                        self._inflight.discard(dk)
                else:
                    # Queue for main-thread fallback decode (never decode inside draw callback).
                    ready_item = ("FALLBACK_DECODE", ep, key, media_kind)

        if ready_item is not None:
            self._enqueue_ready(ready_item)
        if evicted_worker is not None:
            evicted_worker.close()

        fallback = self._last_tex_by_path.get(pstr)
        if fallback is not None:
            return fallback[0], fallback[1], fallback[2], "STALE"
        return None, 0, 0, "LOADING"

    def pump_uploads(self, max_uploads=6):
        """Main-thread timer pump: upload ready decoded frames to ``GPUTexture`` (returns True if any updated)."""
        uploaded = False
        count = 0
        while count < max_uploads:
            try:
                item = self._ready_q.get_nowait()
            except queue.Empty:
                break
            count += 1
            tag = item[0]
            item_epoch = item[1]
            if item_epoch != self._epoch:
                continue
            if tag == "FALLBACK_DECODE":
                _, _ep, key, _mk = item
                path_str, frame_idx, max_w, max_h = key
                try:
                    w, h, floats = fs.decode_frame_rgba_float(path_str, frame_idx, max_w=max_w, max_h=max_h)
                    with self._lock:
                        if item_epoch != self._epoch:
                            continue
                        self._errors.pop(path_str, None)
                        self._pixels[key] = (w, h, floats)
                        self._pixels.move_to_end(key)
                        while len(self._pixels) > self._max_frames:
                            self._pixels.popitem(last=False)
                    self._upload_to_gpu(key, w, h, floats)
                    uploaded = True
                except Exception as exc:
                    with self._lock:
                        if item_epoch == self._epoch:
                            self._errors[path_str] = (str(exc), time.monotonic() + ERROR_RETRY_SECS)
                finally:
                    with self._lock:
                        self._inflight.discard(key)
            elif tag == "REUPLOAD":
                _, _ep, key, w, h, floats = item
                try:
                    self._upload_to_gpu(key, w, h, floats)
                    uploaded = True
                except Exception as exc:
                    with self._lock:
                        if item_epoch == self._epoch:
                            self._errors[key[0]] = (str(exc), time.monotonic() + ERROR_RETRY_SECS)
                finally:
                    with self._lock:
                        self._inflight.discard(key)
            elif tag == "UPLOAD":
                _, _ep, key, w, h, floats = item
                try:
                    self._upload_to_gpu(key, w, h, floats)
                    uploaded = True
                except Exception as exc:
                    with self._lock:
                        if item_epoch == self._epoch:
                            self._errors[key[0]] = (str(exc), time.monotonic() + ERROR_RETRY_SECS)
        return uploaded

    def evict_path(self, path_str):
        """Release worker file handle (Windows file-lock safety) and cached entries for one media path."""
        pstr = str(path_str or "")
        if not pstr:
            return
        with self._lock:
            worker = self._workers.pop(pstr, None)
            for k in [k for k in self._pixels if k[0] == pstr]:
                self._pixels.pop(k, None)
            for k in [k for k in self._inflight if k[0] == pstr]:
                self._inflight.discard(k)
            self._errors.pop(pstr, None)
        if worker is not None:
            worker.close()
        for k in [k for k in self._textures if k[0] == pstr]:
            self._textures.pop(k, None)
        self._last_tex_by_path.pop(pstr, None)

    def _upload_to_gpu(self, key, w, h, floats):
        import gpu
        buf = gpu.types.Buffer("FLOAT", w * h * 4, floats)
        tex = gpu.types.GPUTexture((w, h), format="RGBA8", data=buf)
        self._textures[key] = (tex, w, h)
        self._textures.move_to_end(key)
        self._last_tex_by_path[key[0]] = (tex, w, h)
        while len(self._textures) > self._max_textures:
            self._textures.popitem(last=False)

    def pending(self):
        with self._lock:
            return bool(self._inflight) or not self._ready_q.empty()

    def clear(self):
        with self._lock:
            self._epoch += 1
            workers = list(self._workers.values())
            self._workers.clear()
            self._pixels.clear()
            self._inflight.clear()
            self._errors.clear()
        for w in workers:
            w.close()
        self._textures.clear()
        self._last_tex_by_path.clear()
        while not self._ready_q.empty():
            try:
                self._ready_q.get_nowait()
            except queue.Empty:
                break
        fs.clear_validation_cache()
        native = fs.native_movie_module()
        if native is not None:
            try:
                native.close_all()
            except Exception:
                pass


_CACHE = ReferenceFrameCache()


def cache():
    return _CACHE


def clear_cache(*_args):
    _CACHE.clear()


clear_cache._bpy_persistent = True
