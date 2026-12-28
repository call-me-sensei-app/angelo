# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Self-contained Director Take Review & A/B Comparison Sheet generator (no bpy, no hard numpy/PIL deps).

Writes an offline, CSP-hardened ``takes_review.html`` (Split-Wipe, Side-by-Side, Toggle A/B,
Solo, animation frame scrubber, contact sheet, and override diff badges) alongside a
machine-readable ``takes_review.json`` receipt with SHA-256 digests, contrast checks,
and pairwise pixel-diff witnesses.
"""

from datetime import datetime, timezone
import hashlib
import html as _html
import json
import os
from pathlib import Path
import struct
import tempfile
from urllib.parse import quote
import zlib

try:
    import numpy as np
except ImportError:
    np = None

from .takes_spec import summarize_take_overrides

REVIEW_SCHEMA = "angelo_takes_review_v1"
REVIEW_HTML_NAME = "takes_review.html"
REVIEW_JSON_NAME = "takes_review.json"
DEFAULT_DIFF_THRESHOLD = 2
LOW_CONTRAST_THRESHOLD = 8
MAX_PNG_PIXELS = 67_108_864  # 64 MP safety cap against decompression bombs.
_PNG_SIG = b"\x89PNG\r\n\x1a\n"
_COLOR_CHANNELS = {0: 1, 2: 3, 4: 2, 6: 4}


def _json_for_script_tag(payload):
    """Serialize JSON safely for embedding inside an HTML ``<script>`` tag."""
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=True)
    return (
        raw.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _is_confined_regular_file(path, root_dir):
    """Return resolved Path if ``path`` is a regular non-symlink file strictly inside ``root_dir``."""
    try:
        root = Path(root_dir).resolve()
        cand = Path(path)
        if not cand.is_absolute():
            cand = root / cand
        if cand.is_symlink() or not cand.is_file():
            return None
        resolved = cand.resolve()
        if not resolved.is_relative_to(root):
            return None
        # Reject symlinked intermediate directories between root and file.
        rel = resolved.relative_to(root)
        cur = root
        for part in rel.parts:
            cur = cur / part
            if cur.is_symlink():
                return None
        return resolved
    except (OSError, ValueError):
        return None


def _file_sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


def _paeth(a, b, c):
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def _unfilter_scanlines(raw, width, height, bpp):
    stride = width * bpp
    expected = height * (stride + 1)
    if len(raw) < expected:
        raise ValueError("Truncated PNG image data")
    out = bytearray(height * stride)
    prev = bytearray(stride)
    pos = 0
    for y in range(height):
        flt = raw[pos]
        pos += 1
        row_end = pos + stride
        src = raw[pos:row_end]
        pos = row_end
        row = bytearray(stride)
        if flt == 0:
            row[:] = src
        elif flt == 1:
            if np is not None:
                arr = np.frombuffer(src, dtype=np.uint8).reshape(width, bpp)
                rec = (np.cumsum(arr, axis=0, dtype=np.uint16) & 0xFF).astype(np.uint8)
                row[:] = rec.tobytes()
            else:
                for i in range(stride):
                    left = row[i - bpp] if i >= bpp else 0
                    row[i] = (src[i] + left) & 0xFF
        elif flt == 2:
            if np is not None:
                a = np.frombuffer(src, dtype=np.uint8)
                b = np.frombuffer(prev, dtype=np.uint8)
                row[:] = ((a.astype(np.uint16) + b.astype(np.uint16)) & 0xFF).astype(np.uint8).tobytes()
            else:
                for i in range(stride):
                    row[i] = (src[i] + prev[i]) & 0xFF
        elif flt == 3:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (src[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif flt == 4:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                up = prev[i]
                up_left = prev[i - bpp] if i >= bpp else 0
                row[i] = (src[i] + _paeth(left, up, up_left)) & 0xFF
        else:
            raise ValueError(f"Unsupported PNG filter {flt}")
        out[y * stride:(y + 1) * stride] = row
        prev = row
    return out


def decode_png_rgb(path):
    """Decode an 8/16-bit non-interlaced Gray/RGB/RGBA PNG to ``(width, height, bit_depth, channels, rgb8)``.

    Returns ``rgb8`` as an ``(H, W, 3)`` uint8 NumPy array when NumPy is available, otherwise a
    packed ``bytes`` buffer of length ``width * height * 3``. Returns ``None`` for non-PNG files
    or unsupported PNG variants (e.g. indexed/interlaced).
    """
    data = Path(path).read_bytes()
    if len(data) < 33 or not data.startswith(_PNG_SIG):
        return None
    offset = 8
    ihdr = None
    idat_parts = []
    while offset + 12 <= len(data):
        length, ctype = struct.unpack(">I4s", data[offset:offset + 8])
        chunk_start = offset + 8
        chunk_end = chunk_start + length
        if chunk_end + 4 > len(data):
            return None
        chunk = data[chunk_start:chunk_end]
        offset = chunk_end + 4
        if ctype == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", chunk)
        elif ctype == b"IDAT":
            idat_parts.append(chunk)
        elif ctype == b"IEND":
            break
    if ihdr is None or not idat_parts:
        return None
    width, height, bit_depth, color_type, compression, filter_method, interlace = ihdr
    channels = _COLOR_CHANNELS.get(color_type)
    if (
        width <= 0 or height <= 0 or width * height > MAX_PNG_PIXELS
        or bit_depth not in (8, 16) or channels is None
        or compression != 0 or filter_method != 0 or interlace != 0
    ):
        return None

    bpp = channels * (2 if bit_depth == 16 else 1)
    max_raw = height * (width * bpp + 1)
    decomp = zlib.decompressobj()
    try:
        raw = decomp.decompress(b"".join(idat_parts), max_raw + 1)
        if len(raw) > max_raw:
            return None
        raw += decomp.flush()
    except zlib.error:
        return None
    if len(raw) < max_raw:
        return None

    pixels = _unfilter_scanlines(raw, width, height, bpp)
    if np is not None:
        if bit_depth == 16:
            arr = np.frombuffer(pixels, dtype=">u2").reshape(height, width, channels)
            arr = (arr >> 8).astype(np.uint8)
        else:
            arr = np.frombuffer(pixels, dtype=np.uint8).reshape(height, width, channels)
        if channels == 1:
            rgb = np.repeat(arr, 3, axis=2)
        elif channels == 2:
            rgb = np.repeat(arr[:, :, :1], 3, axis=2)
        else:
            rgb = arr[:, :, :3].copy()
        return width, height, bit_depth, channels, rgb

    # Pure-Python fallback (NO_NUMPY_OK).
    step = 2 if bit_depth == 16 else 1
    out = bytearray(width * height * 3)
    src_i = 0
    dst_i = 0
    if channels == 1:
        for _ in range(width * height):
            v = pixels[src_i]
            out[dst_i] = out[dst_i + 1] = out[dst_i + 2] = v
            src_i += step
            dst_i += 3
    elif channels == 2:
        inc = 2 * step
        for _ in range(width * height):
            v = pixels[src_i]
            out[dst_i] = out[dst_i + 1] = out[dst_i + 2] = v
            src_i += inc
            dst_i += 3
    elif channels == 3:
        if step == 1:
            out[:] = pixels
        else:
            for _ in range(width * height):
                out[dst_i] = pixels[src_i]
                out[dst_i + 1] = pixels[src_i + 2]
                out[dst_i + 2] = pixels[src_i + 4]
                src_i += 6
                dst_i += 3
    else:  # RGBA
        inc = 4 * step
        for _ in range(width * height):
            out[dst_i] = pixels[src_i]
            out[dst_i + 1] = pixels[src_i + step]
            out[dst_i + 2] = pixels[src_i + 2 * step]
            src_i += inc
            dst_i += 3
    return width, height, bit_depth, channels, bytes(out)


def image_contrast_stats(rgb8):
    """Return ``(min_luma, max_luma, contrast_range, low_contrast)`` for an RGB8 buffer or array."""
    if np is not None and isinstance(rgb8, np.ndarray):
        if rgb8.size == 0:
            return 0, 0, 0, True
        luma = (
            rgb8[:, :, 0].astype(np.uint16) * 54
            + rgb8[:, :, 1].astype(np.uint16) * 183
            + rgb8[:, :, 2].astype(np.uint16) * 19
        ) >> 8
        lo, hi = int(luma.min()), int(luma.max())
    else:
        if not rgb8:
            return 0, 0, 0, True
        lo, hi = 255, 0
        for i in range(0, len(rgb8), 3):
            y = (rgb8[i] * 54 + rgb8[i + 1] * 183 + rgb8[i + 2] * 19) >> 8
            if y < lo:
                lo = y
            if y > hi:
                hi = y
    span = hi - lo
    return lo, hi, span, span < LOW_CONTRAST_THRESHOLD


def compute_rgb_diff(rgb_a, rgb_b, threshold=DEFAULT_DIFF_THRESHOLD):
    """Compare two equal-sized RGB8 images and return quantitative pixel-diff metrics."""
    if np is not None and isinstance(rgb_a, np.ndarray) and isinstance(rgb_b, np.ndarray):
        if rgb_a.shape != rgb_b.shape or rgb_a.ndim != 3 or rgb_a.shape[2] != 3:
            return None
        pixel_count = int(rgb_a.shape[0] * rgb_a.shape[1])
        if pixel_count == 0:
            return None
        delta = np.abs(rgb_a.astype(np.int16) - rgb_b.astype(np.int16))
        max_ch = delta.max(axis=2)
        changed = int(np.count_nonzero(max_ch > threshold))
        exact_changed = int(np.count_nonzero(max_ch > 0))
        mean_abs = round(float(delta.mean()), 3)
        max_abs = int(max_ch.max())
    else:
        if not isinstance(rgb_a, (bytes, bytearray)) or not isinstance(rgb_b, (bytes, bytearray)):
            return None
        if len(rgb_a) != len(rgb_b) or len(rgb_a) == 0 or len(rgb_a) % 3:
            return None
        pixel_count = len(rgb_a) // 3
        changed = 0
        exact_changed = 0
        total_abs = 0
        max_abs = 0
        for i in range(0, len(rgb_a), 3):
            dr = abs(rgb_a[i] - rgb_b[i])
            dg = abs(rgb_a[i + 1] - rgb_b[i + 1])
            db = abs(rgb_a[i + 2] - rgb_b[i + 2])
            total_abs += dr + dg + db
            m = dr if dr >= dg and dr >= db else (dg if dg >= db else db)
            if m > 0:
                exact_changed += 1
                if m > threshold:
                    changed += 1
                if m > max_abs:
                    max_abs = m
        mean_abs = round(total_abs / (pixel_count * 3.0), 3)
    return {
        "pixel_count": pixel_count,
        "changed_pixels": changed,
        "exact_changed_pixels": exact_changed,
        "changed_pct": round((changed * 100.0) / pixel_count, 2),
        "mean_abs_diff": mean_abs,
        "max_abs_diff": max_abs,
        "threshold": int(threshold),
        "identical": exact_changed == 0,
    }


def _atomic_write_text(dest, text):
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=dest.parent, prefix=".angelo_review_", suffix=".tmp", delete=False,
        ) as fh:
            tmp_path = Path(fh.name)
            fh.write(text)
        os.replace(tmp_path, dest)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
    return dest


def _override_badges(take_record):
    """Build compact human-readable badge strings for a take's overrides."""
    if not isinstance(take_record, dict):
        return []
    badges = []
    if take_record.get("camera"):
        badges.append(f"Cam: {take_record['camera']}")
    if take_record.get("render_engine") and take_record["render_engine"] != "KEEP":
        eng = str(take_record["render_engine"]).replace("BLENDER_", "")
        badges.append(f"Engine: {eng}")
    if take_record.get("samples") is not None:
        badges.append(f"Samples: {take_record['samples']}")
    cp = take_record.get("color_preset", "KEEP")
    if cp and cp != "KEEP":
        badges.append(f"Color: {cp}")
    elif take_record.get("view_transform"):
        badges.append(f"Color: {take_record['view_transform']}")
    if take_record.get("exposure") is not None:
        badges.append(f"Exp: {float(take_record['exposure']):+.2f} EV")
    if take_record.get("override_material"):
        mat = "Clay" if take_record["override_material"] == "CLAY_OVERRIDE" else str(take_record["override_material"])
        badges.append(f"Mat: {mat}")
    if take_record.get("hidden_collections"):
        badges.append(f"Hidden: {len(take_record['hidden_collections'])} col")
    if take_record.get("light_overrides"):
        badges.append(f"Lights: {len(take_record['light_overrides'])}")
    if take_record.get("override_rules"):
        badges.append(f"Rules: {len(take_record['override_rules'])}")
    if take_record.get("frame_start") is not None or take_record.get("frame_end") is not None:
        badges.append(f"Frames: {take_record.get('frame_start', '')}-{take_record.get('frame_end', '')}")
    return badges


def build_review_manifest(
    output_dir,
    rendered_entries,
    *,
    scene_name="Scene",
    store=None,
    animation=False,
    diff_threshold=DEFAULT_DIFF_THRESHOLD,
):
    """Inspect rendered take outputs inside ``output_dir`` and build a structured review manifest."""
    root = Path(output_dir).resolve()
    takes_map = (store or {}).get("takes") if isinstance(store, dict) else {}
    takes_out = []
    decoded_cache = {}
    warnings = []

    for idx, entry in enumerate(rendered_entries or ()):
        name = str(entry.get("take") or f"Take_{idx + 1}")
        take_rec = takes_map.get(name) if isinstance(takes_map, dict) else None
        raw_frames = list(entry.get("files") or ())
        if not raw_frames and entry.get("filepath"):
            raw_frames = [entry["filepath"]]

        confined_frames = []
        frame_hashes = []
        for fpath in raw_frames:
            resolved = _is_confined_regular_file(fpath, root)
            if resolved is not None:
                confined_frames.append(resolved)
                frame_hashes.append(_file_sha256(resolved))

        primary = confined_frames[0] if confined_frames else None
        rel_urls = [quote(p.relative_to(root).as_posix(), safe="/") for p in confined_frames]
        rel_paths = [p.relative_to(root).as_posix() for p in confined_frames]

        rec = {
            "index": idx,
            "take": name,
            "exists": primary is not None,
            "file": rel_paths[0] if rel_paths else "",
            "url": rel_urls[0] if rel_urls else "",
            "files": rel_paths,
            "urls": rel_urls,
            "frame_count": len(confined_frames),
            "distinct_frames": len(set(frame_hashes)),
            "size_bytes": primary.stat().st_size if primary is not None else 0,
            "sha256": frame_hashes[0] if frame_hashes else "",
            "render_s": round(float(entry["render_s"]), 3) if entry.get("render_s") is not None else None,
            "camera": entry.get("camera") or (take_rec.get("camera") if isinstance(take_rec, dict) else None),
            "render_engine": entry.get("render_engine") or (take_rec.get("render_engine") if isinstance(take_rec, dict) else None),
            "samples": entry.get("samples") if entry.get("samples") is not None else (take_rec.get("samples") if isinstance(take_rec, dict) else None),
            "summary": entry.get("summary") or (summarize_take_overrides(take_rec) if isinstance(take_rec, dict) else "base"),
            "badges": _override_badges(take_rec) if isinstance(take_rec, dict) else [],
            "width": None,
            "height": None,
            "contrast_range": None,
            "low_contrast": False,
            "diff_vs_prev": None,
        }

        if primary is None:
            warnings.append(f"{name}: rendered output file missing or outside output folder")
        else:
            if len(confined_frames) > 1 and rec["distinct_frames"] < len(confined_frames):
                warnings.append(f"{name}: repeated frames ({rec['distinct_frames']}/{len(confined_frames)} unique)")
            decoded = decode_png_rgb(primary)
            if decoded is not None:
                w, h, _bd, _ch, rgb8 = decoded
                rec["width"], rec["height"] = w, h
                _lo, _hi, span, low_c = image_contrast_stats(rgb8)
                rec["contrast_range"] = span
                rec["low_contrast"] = low_c
                if low_c:
                    warnings.append(f"{name}: very low contrast (luma span {span}/255)")
                decoded_cache[idx] = rgb8
        takes_out.append(rec)

    pairwise = {}
    for i in range(len(takes_out)):
        for j in range(i + 1, len(takes_out)):
            if i in decoded_cache and j in decoded_cache:
                diff = compute_rgb_diff(decoded_cache[i], decoded_cache[j], threshold=diff_threshold)
                if diff is not None:
                    diff_entry = {"take_a": takes_out[i]["take"], "take_b": takes_out[j]["take"], **diff}
                    pairwise[f"{i}:{j}"] = diff_entry
                    if j == i + 1:
                        takes_out[j]["diff_vs_prev"] = {"compared_against": takes_out[i]["take"], **diff}
                    if diff["identical"]:
                        warnings.append(f"{takes_out[i]['take']} vs {takes_out[j]['take']}: identical pixels (0 changed)")

    total_render_s = round(sum(t["render_s"] for t in takes_out if t["render_s"] is not None), 3)
    return {
        "schema": REVIEW_SCHEMA,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "scene": str(scene_name or "Scene"),
        "output_dir": str(root),
        "animation": bool(animation),
        "take_count": len(takes_out),
        "total_render_s": total_render_s,
        "takes": takes_out,
        "pairwise_diffs": pairwise,
        "warnings": warnings,
    }


_STYLE = """<style>
*{box-sizing:border-box}html{color-scheme:dark}
body{margin:0;background:#0e1116;color:#edf1f7;font:14px/1.5 system-ui,-apple-system,Segoe UI,sans-serif}
.wrap{width:min(96%,1480px);margin:0 auto;padding:20px 0 40px}
header{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;flex-wrap:wrap;padding-bottom:14px;border-bottom:1px solid #242b38}
.eyebrow{color:#7daeff;letter-spacing:.14em;font-size:11px;font-weight:700;text-transform:uppercase}
h1{margin:4px 0 2px;font-size:clamp(22px,2.4vw,30px);font-weight:700}
.meta{color:#98a4b8;font-size:13px;font-variant-numeric:tabular-nums}
.warn-box{margin:14px 0;padding:10px 14px;border-radius:8px;background:#2b2112;border:1px solid #8a6220;color:#ffd891;font-size:13px}
.toolbar{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:16px 0 10px}
.seg{display:inline-flex;background:#171c26;border:1px solid #2a3344;border-radius:8px;padding:2px;gap:2px}
button,select{background:#1b2230;color:#eef2f8;border:1px solid #2f3a4e;border-radius:7px;padding:7px 11px;font:inherit;cursor:pointer}
button:hover,select:hover{border-color:#5a8dff}
button.active{background:#3b7cff;border-color:#3b7cff;color:#fff;font-weight:600}
.sep{width:1px;height:24px;background:#2a3344;margin:0 2px}
.stage{position:relative;background:#07090d;border:1px solid #242b38;border-radius:10px;overflow:hidden;min-height:240px;user-select:none}
.wipe-box{position:relative;width:100%;aspect-ratio:16/9;max-height:74vh;overflow:hidden;cursor:ew-resize;background:#07090d}
.wipe-box img{position:absolute;inset:0;width:100%;height:100%;object-fit:contain;pointer-events:none}
.wipe-a{clip-path:inset(0 calc(100% - var(--wipe,50%)) 0 0)}
.wipe-line{position:absolute;top:0;bottom:0;left:var(--wipe,50%);width:2px;background:#4a8dff;box-shadow:0 0 8px rgba(74,141,255,.8);pointer-events:none}
.wipe-knob{position:absolute;top:50%;left:var(--wipe,50%);transform:translate(-50%,-50%);width:30px;height:30px;border-radius:50%;background:#151b26;border:2px solid #4a8dff;display:grid;place-items:center;font-size:11px;font-weight:700;color:#fff;pointer-events:none}
.tag{position:absolute;top:12px;padding:4px 9px;border-radius:6px;background:rgba(12,15,22,.82);border:1px solid rgba(255,255,255,.14);font-size:12px;font-weight:600;pointer-events:none}
.tag-a{left:12px;color:#9bc0ff}.tag-b{right:12px;color:#ffd08a}
.sbs{display:grid;grid-template-columns:1fr 1fr;gap:2px;background:#1d2430}
.sbs.solo{grid-template-columns:1fr}
.sbs figure{margin:0;position:relative;background:#07090d}
.sbs img{display:block;width:100%;max-height:74vh;object-fit:contain}
.scrub{display:flex;align-items:center;gap:10px;padding:10px 12px;background:#141923;border-top:1px solid #242b38;flex-wrap:wrap}
.scrub input[type=range]{flex:1;min-width:140px;accent-color:#4a8dff}
.telemetry{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;margin:10px 0 20px;padding:10px 14px;border-radius:8px;background:#151a24;border:1px solid #252e3e;font-size:13px;font-variant-numeric:tabular-nums}
.pill{display:inline-block;padding:2px 8px;border-radius:999px;font-size:11px;font-weight:600;background:#202a3c;color:#c7d8f5;border:1px solid #32425e;margin:2px 4px 2px 0}
.pill.warn{background:#342510;color:#ffd384;border-color:#8a6220}
.pill.ok{background:#122c24;color:#82e5c1;border-color:#266953}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:14px;margin-top:14px}
.card{background:#151a24;border:1px solid #242b38;border-radius:10px;overflow:hidden;display:flex;flex-direction:column}
.card.sel-a{border-color:#4a8dff}.card.sel-b{border-color:#e5a94c}
.card .thumb{display:block;background:#07090d;aspect-ratio:16/9;overflow:hidden}
.card .thumb img{width:100%;height:100%;object-fit:contain;display:block}
.card .body{padding:12px;display:flex;flex-direction:column;gap:6px;flex:1}
.card h3{margin:0;font-size:15px;display:flex;justify-content:space-between;gap:8px;align-items:center}
.card .actions{display:flex;gap:6px;margin-top:auto;padding-top:6px}
.card .actions button{padding:5px 9px;font-size:12px}
.empty{padding:40px;text-align:center;color:#98a4b8}
[hidden]{display:none!important}
@media(max-width:760px){.sbs{grid-template-columns:1fr}}
</style>"""


_SCRIPT = """(()=>{
const D=DATA,T=D.takes||[],P=D.pairwise_diffs||{};
const $=id=>document.getElementById(id);
let mode=T.length>=2?'wipe':'solo',idxA=0,idxB=T.length>=2?1:0,blinkB=false,wipe=50,frame=0,playing=false,timer=null;
const selA=$('selA'),selB=$('selB'),stage=$('stage'),telem=$('telemetry'),grid=$('grid'),scrub=$('scrub');
function esc(s){return String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));}
function urlOf(t,f){const u=t.urls||[];return u.length?u[Math.min(f,u.length-1)]:(t.url||'');}
function pairKey(a,b){return a<b?a+':'+b:b+':'+a;}
function diffInfo(a,b){return a===b?null:(P[pairKey(a,b)]||null);}
function maxFrames(){const a=T[idxA],b=T[idxB];return Math.max(1,(a&&a.frame_count)||1,(b&&b.frame_count)||1);}
function setWipe(pct){wipe=Math.max(0,Math.min(100,pct));const wb=stage.querySelector('.wipe-box');if(wb)wb.style.setProperty('--wipe',wipe+'%');const r=$('wipeRange');if(r)r.value=String(Math.round(wipe));}
function renderStage(){
  if(!T.length){stage.innerHTML='<div class="empty">No rendered takes available.</div>';return;}
  const A=T[idxA],B=T[idxB]||A,uA=urlOf(A,frame),uB=urlOf(B,frame);
  if(mode==='wipe'&&T.length>=2){
    stage.innerHTML='<div class="wipe-box" id="wb" style="--wipe:'+wipe+'%">'+
      '<img src="'+esc(uB)+'" alt="'+esc(B.take)+'">'+
      '<img class="wipe-a" src="'+esc(uA)+'" alt="'+esc(A.take)+'">'+
      '<div class="wipe-line"></div><div class="wipe-knob">&#8596;</div>'+
      '<div class="tag tag-a">A &middot; '+esc(A.take)+'</div>'+
      '<div class="tag tag-b">B &middot; '+esc(B.take)+'</div></div>';
    const wb=$('wb');let drag=false;
    const upd=e=>{const r=wb.getBoundingClientRect();setWipe(((e.clientX-r.left)/Math.max(1,r.width))*100);};
    wb.onpointerdown=e=>{drag=true;wb.setPointerCapture(e.pointerId);upd(e);};
    wb.onpointermove=e=>{if(drag)upd(e);};
    wb.onpointerup=()=>{drag=false;};
  }else if(mode==='sbs'&&T.length>=2){
    stage.innerHTML='<div class="sbs"><figure><img src="'+esc(uA)+'" alt="'+esc(A.take)+'"><div class="tag tag-a">A &middot; '+esc(A.take)+'</div></figure>'+
      '<figure><img src="'+esc(uB)+'" alt="'+esc(B.take)+'"><div class="tag tag-b">B &middot; '+esc(B.take)+'</div></figure></div>';
  }else if(mode==='blink'&&T.length>=2){
    const cur=blinkB?B:A,u=blinkB?uB:uA,lbl=(blinkB?'B':'A')+' &middot; '+esc(cur.take)+' (click or Space to toggle)';
    stage.innerHTML='<div class="sbs solo" id="blinkBox" style="cursor:pointer"><figure><img src="'+esc(u)+'" alt="'+esc(cur.take)+'"><div class="tag '+(blinkB?'tag-b':'tag-a')+'">'+lbl+'</div></figure></div>';
    $('blinkBox').onclick=()=>{blinkB=!blinkB;renderStage();};
  }else{
    stage.innerHTML='<div class="sbs solo"><figure><a href="'+esc(uA)+'" target="_blank" rel="noopener"><img src="'+esc(uA)+'" alt="'+esc(A.take)+'"></a><div class="tag tag-a">A &middot; '+esc(A.take)+'</div></figure></div>';
  }
  const mf=maxFrames();
  const hasAnim=mf>1;
  scrub.hidden=!hasAnim&&(mode!=='wipe'||T.length<2);
  $('wipeCtrl').hidden=!(mode==='wipe'&&T.length>=2);
  $('animCtrl').hidden=!hasAnim;
  if(hasAnim){$('frameRange').max=String(mf-1);$('frameRange').value=String(frame);$('frameOut').textContent='Frame '+(frame+1)+' / '+mf;}
  const d=diffInfo(idxA,idxB);
  let html='<div><strong>A:</strong> '+esc(A.take)+' ('+esc(A.summary)+')';
  if(T.length>=2&&idxA!==idxB)html+=' &nbsp; <strong>vs</strong> &nbsp; <strong>B:</strong> '+esc(B.take)+' ('+esc(B.summary)+')';
  html+='</div><div>';
  if(d){
    html+=d.identical?'<span class="pill warn">Identical pixels (0 changed)</span>':
      '<span class="pill ok">'+d.changed_pixels.toLocaleString()+' px changed ('+d.changed_pct+'%)</span>'+
      '<span class="pill">Mean &Delta; '+d.mean_abs_diff+' / Max &Delta; '+d.max_abs_diff+'</span>';
  }else if(A.width){html+='<span class="pill">'+A.width+'&times;'+A.height+'</span>';}
  html+='</div>';
  telem.innerHTML=html;
  [...document.querySelectorAll('.mode-btn')].forEach(b=>b.classList.toggle('active',b.dataset.mode===mode));
  [...grid.children].forEach((c,i)=>{c.classList.toggle('sel-a',i===idxA);c.classList.toggle('sel-b',T.length>=2&&i===idxB);});
}
function stopPlay(){playing=false;clearInterval(timer);timer=null;$('playBtn').textContent='Play';}
function togglePlay(){
  if(playing){stopPlay();return;}
  const mf=maxFrames();if(mf<=1)return;
  playing=true;$('playBtn').textContent='Pause';
  const fps=Math.max(1,24*Number($('speedSel').value||1));
  timer=setInterval(()=>{frame=(frame+1)%mf;renderStage();},Math.round(1000/fps));
}
function buildControls(){
  selA.innerHTML=T.map((t,i)=>'<option value="'+i+'">A: '+esc(t.take)+'</option>').join('');
  selB.innerHTML=T.map((t,i)=>'<option value="'+i+'">B: '+esc(t.take)+'</option>').join('');
  selA.value=String(idxA);selB.value=String(idxB);
  selB.disabled=T.length<2;$('swapBtn').disabled=T.length<2;
  selA.onchange=()=>{idxA=+selA.value;frame=0;renderStage();};
  selB.onchange=()=>{idxB=+selB.value;frame=0;renderStage();};
  $('swapBtn').onclick=()=>{const t=idxA;idxA=idxB;idxB=t;selA.value=String(idxA);selB.value=String(idxB);renderStage();};
  document.querySelectorAll('.mode-btn').forEach(b=>{
    if(T.length<2&&b.dataset.mode!=='solo')b.disabled=true;
    b.onclick=()=>{mode=b.dataset.mode;blinkB=false;renderStage();};
  });
  $('wipeRange').oninput=e=>setWipe(+e.target.value);
  $('frameRange').oninput=e=>{stopPlay();frame=+e.target.value;renderStage();};
  $('prevFrame').onclick=()=>{stopPlay();frame=Math.max(0,frame-1);renderStage();};
  $('nextFrame').onclick=()=>{stopPlay();frame=Math.min(maxFrames()-1,frame+1);renderStage();};
  $('playBtn').onclick=togglePlay;
  $('speedSel').onchange=()=>{if(playing){stopPlay();togglePlay();}};
  grid.innerHTML=T.map((t,i)=>{
    const badges=(t.badges||[]).map(b=>'<span class="pill">'+esc(b)+'</span>').join('');
    const dp=t.diff_vs_prev;
    const diffBadge=dp?(dp.identical?'<span class="pill warn">0 px vs '+esc(dp.compared_against)+'</span>':
      '<span class="pill ok">'+dp.changed_pixels.toLocaleString()+' px ('+dp.changed_pct+'%) vs '+esc(dp.compared_against)+'</span>'):'';
    const warnBadge=t.low_contrast?'<span class="pill warn">Low contrast ('+t.contrast_range+'/255)</span>':'';
    const res=(t.width&&t.height)?t.width+'&times;'+t.height:'';
    const rt=t.render_s!=null?t.render_s+'s':'';
    const sha=t.sha256?t.sha256.slice(0,10):'';
    return '<article class="card"><a class="thumb" href="'+esc(t.url)+'" target="_blank" rel="noopener">'+
      (t.url?'<img loading="lazy" src="'+esc(t.url)+'" alt="'+esc(t.take)+'">':'<div class="empty">Missing</div>')+'</a>'+
      '<div class="body"><h3><span>'+esc(t.take)+'</span><span class="meta">'+esc([res,rt].filter(Boolean).join(' · '))+'</span></h3>'+
      '<div>'+badges+diffBadge+warnBadge+'</div>'+
      '<div class="meta">'+esc([t.file,sha?'sha256:'+sha:''].filter(Boolean).join(' · '))+'</div>'+
      '<div class="actions"><button type="button" data-pick="a" data-i="'+i+'">Set A</button>'+
      (T.length>=2?'<button type="button" data-pick="b" data-i="'+i+'">Set B</button>':'')+
      (t.url?'<a href="'+esc(t.url)+'" target="_blank" rel="noopener"><button type="button">Full PNG</button></a>':'')+
      '</div></div></article>';
  }).join('');
  grid.onclick=e=>{
    const btn=e.target.closest('button[data-pick]');if(!btn)return;
    const i=+btn.dataset.i;
    if(btn.dataset.pick==='a'){idxA=i;selA.value=String(i);}else{idxB=i;selB.value=String(i);}
    renderStage();
  };
  document.addEventListener('keydown',e=>{
    if(e.altKey||e.ctrlKey||e.metaKey||e.target.matches('select,input,textarea'))return;
    if(e.key==='1'&&T.length>=2){mode='wipe';renderStage();}
    else if(e.key==='2'&&T.length>=2){mode='sbs';renderStage();}
    else if(e.key==='3'&&T.length>=2){mode='blink';renderStage();}
    else if(e.key==='4'){mode='solo';renderStage();}
    else if(e.code==='Space'){e.preventDefault();if(maxFrames()>1)togglePlay();else if(mode==='blink'){blinkB=!blinkB;renderStage();}}
    else if(e.key==='ArrowLeft'&&maxFrames()>1){e.preventDefault();stopPlay();frame=Math.max(0,frame-1);renderStage();}
    else if(e.key==='ArrowRight'&&maxFrames()>1){e.preventDefault();stopPlay();frame=Math.min(maxFrames()-1,frame+1);renderStage();}
  });
}
buildControls();renderStage();
})();"""


def render_review_html(manifest):
    """Render a self-contained, CSP-hardened Director Take Review HTML document."""
    scene_title = _html.escape(str(manifest.get("scene") or "Scene"), quote=True)
    generated_at = _html.escape(str(manifest.get("generated_at") or ""), quote=True)
    take_count = int(manifest.get("take_count") or 0)
    total_s = manifest.get("total_render_s")
    meta_parts = [f"{take_count} take{'s' if take_count != 1 else ''}"]
    if total_s:
        meta_parts.append(f"{total_s}s total")
    if generated_at:
        meta_parts.append(generated_at)
    meta_line = _html.escape(" · ".join(meta_parts), quote=True)

    warn_html = ""
    warnings = manifest.get("warnings") or ()
    if warnings:
        items = "".join(f"<li>{_html.escape(str(w), quote=True)}</li>" for w in warnings)
        warn_html = f'<div class="warn-box"><strong>Review checks:</strong><ul style="margin:4px 0 0 18px;padding:0">{items}</ul></div>'

    safe_json = _json_for_script_tag(manifest)
    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" '
        'content="default-src \'none\'; img-src \'self\' file: data:; media-src \'self\' file:; '
        'style-src \'unsafe-inline\'; script-src \'unsafe-inline\'">'
        f"<title>Angelo Take Review — {scene_title}</title>"
        f"{_STYLE}</head><body><div class=\"wrap\">"
        f"<header><div><div class=\"eyebrow\">Angelo &middot; Takes &amp; Overrides Review</div>"
        f"<h1>{scene_title}</h1></div><div class=\"meta\">{meta_line}</div></header>"
        f"{warn_html}"
        '<div class="toolbar">'
        '<div class="seg" role="group" aria-label="Comparison mode">'
        '<button type="button" class="mode-btn" data-mode="wipe">Split Wipe (1)</button>'
        '<button type="button" class="mode-btn" data-mode="sbs">Side by Side (2)</button>'
        '<button type="button" class="mode-btn" data-mode="blink">Toggle A/B (3)</button>'
        '<button type="button" class="mode-btn" data-mode="solo">Solo (4)</button>'
        "</div><div class=\"sep\"></div>"
        '<select id="selA" aria-label="Take A"></select>'
        '<select id="selB" aria-label="Take B"></select>'
        '<button type="button" id="swapBtn">Swap A &harr; B</button>'
        "</div>"
        '<div class="stage"><div id="stage"></div>'
        '<div class="scrub" id="scrub" hidden>'
        '<div id="wipeCtrl" style="display:flex;align-items:center;gap:8px;flex:1">'
        '<span class="meta">Wipe</span><input id="wipeRange" type="range" min="0" max="100" value="50" aria-label="Split wipe position"></div>'
        '<div id="animCtrl" style="display:flex;align-items:center;gap:8px;flex:2" hidden>'
        '<button type="button" id="playBtn">Play</button>'
        '<button type="button" id="prevFrame">&minus;1</button>'
        '<button type="button" id="nextFrame">+1</button>'
        '<select id="speedSel" aria-label="Playback speed"><option value="1">1&times;</option><option value="0.5">&frac12;&times;</option><option value="0.25">&frac14;&times;</option></select>'
        '<input id="frameRange" type="range" min="0" max="0" value="0" aria-label="Frame">'
        '<span class="meta" id="frameOut">Frame 1 / 1</span></div>'
        "</div></div>"
        '<div class="telemetry" id="telemetry"></div>'
        '<section><div class="eyebrow">Contact Sheet</div><div class="grid" id="grid"></div></section>'
        f"</div><script>const DATA={safe_json};\n{_SCRIPT}</script></body></html>\n"
    )


def write_review_sheet(
    output_dir,
    rendered_entries,
    *,
    scene_name="Scene",
    store=None,
    animation=False,
    diff_threshold=DEFAULT_DIFF_THRESHOLD,
):
    """Atomically write ``takes_review.json`` and ``takes_review.html`` inside ``output_dir``."""
    root = Path(output_dir).resolve()
    manifest = build_review_manifest(
        root,
        rendered_entries,
        scene_name=scene_name,
        store=store,
        animation=animation,
        diff_threshold=diff_threshold,
    )
    json_path = _atomic_write_text(root / REVIEW_JSON_NAME, json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    html_path = _atomic_write_text(root / REVIEW_HTML_NAME, render_review_html(manifest))
    return {
        "review_html": str(html_path),
        "review_json": str(json_path),
        "manifest": manifest,
    }
