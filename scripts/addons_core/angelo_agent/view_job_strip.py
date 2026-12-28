# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``angelo_view`` with ``image: "j<n>"|"LAST_JOB"`` and ``frames``: a contact strip of finished animation frames.

Composes 2 to 8 published frames of a finished ``RENDER_ANIMATION`` job into one labelled PNG
contact sheet (``view_motion.compose``), returning ``framing="FINISHED_IMAGE"`` so request
receipts never confuse a past render with a fresh capture of the live scene. Alongside the strip,
reports plain objective facts computed on decoded source pixels: whole-job missing frames
(``job_store.on_grid``), adjacent pixel-identical pairs, flat or fully transparent frames, and
per-frame mean luminance and adjacent mean pixel difference (no uncalibrated thresholds or
flicker verdicts).

Main thread; model-facing text is English.
"""

import datetime
import time
from pathlib import Path

from . import owned_paths, takes_review, view_motion, view_picture
from .job_store import ACTIVE, frame_file, frame_run, on_grid, output_name, output_names
from .refusal_codes import coded
from .view_png import encode_png
from .view_spec import RENDERED

JOB_STRIP_SECONDS = 30.0
MAX_REPORTED_MISSING = 32


def _job_grid(record):
    """``(start, end, step)`` from ``record['detail']`` when recorded, else None."""
    frames = record["detail"].get("frames")
    step = record["detail"].get("frame_step", 1)
    if (type(frames) is list and len(frames) == 2
            and type(frames[0]) is int and type(frames[1]) is int
            and type(step) is int and step > 0 and frames[0] <= frames[1]):
        return frames[0], frames[1], step
    return None


def _resolve_animation_files(controller, record, checked):
    """Resolve ``(available_by_frame, base_facts, file_label, stored_data, then_note)`` for a job strip."""
    from . import job_ui, view_finished, view_job_output

    identity, kind, status = record["id"], record["kind"], record["status"]
    if kind != "RENDER_ANIMATION":
        raise coded(RuntimeError("Job %s is %s; frames shows a strip from a RENDER_ANIMATION job"
                                 % (identity, kind)), "VALIDATION")
    if status in ACTIVE or status not in view_finished.TERMINAL:
        raise RuntimeError("Job %s has not finished (%s); its pictures exist once it ends" % (identity, status))

    chosen_file = view_job_output.chosen(record, checked)
    if chosen_file is not None:
        entries = view_job_output._files(record)
        entry = next((item for item in entries if item["file"] == chosen_file), None)
        if entry is None:
            if not entries:
                raise RuntimeError(view_job_output.needs_file(record)
                                   or "Job %s reports no outputs; leave file out" % identity)
            raise RuntimeError("Job %s reports no output %s. Its outputs: %s"
                               % (identity, chosen_file[:80], view_job_output._names(entries)))
        if entry.get("layers") or (entry.get("views") and chosen_file.lower().endswith(".exr")):
            held = ("layers " + ", ".join(map(str, entry["layers"])) if entry.get("layers")
                    else "views " + ", ".join(map(str, entry["views"])))
            raise coded(RuntimeError(
                "%s of job %s holds %s in one OpenEXR file; frames cannot show multilayer or multiview strips"
                % (chosen_file[:80], identity, held)), "VALIDATION")
        if frame_run(chosen_file) is None:
            raise coded(RuntimeError(
                "%s of job %s is one picture, not an animation frame sequence; leave frames out"
                % (chosen_file[:80], identity)), "VALIDATION")
        kept = job_ui.output_frames(record, chosen_file)
        available = {}
        for fr in kept:
            fpath = job_ui.output_file(record, chosen_file, fr)
            if fpath is not None:
                available[fr] = Path(fpath)
        facts = {"job": identity, "output": output_name(record), "file": chosen_file}
        facts.update({k: entry[k] for k in ("view", "views", "node", "slot", "tile", "map", "name") if k in entry})
        for key in ("engine", "samples"):
            if record["detail"].get(key) is not None:
                facts[key] = record["detail"][key]
        return available, facts, chosen_file, False, view_finished.FILE_THEN

    several = view_job_output.needs_file(record)
    if several:
        raise RuntimeError(several)
    path = job_ui.output_path(record)
    output = record["receipt"].get("output") or record["request"].get("output")
    available = {}
    if path is not None:
        for name in output_names(path):
            match = view_finished.FRAME_FILE.fullmatch(name.lower())
            if match:
                available[int(match.group(1))] = path / name
    facts = {"job": identity, "output": output, "engine": record["detail"].get("engine"),
             "samples": record["detail"].get("samples")}
    return available, facts, None, False, view_finished.FILE_THEN


def _whole_job_missing(record, available):
    """``(missing_sample, total_missing, expected_count)`` across the job's full frame grid."""
    grid = _job_grid(record)
    if grid is None:
        return [], 0, None
    start, end, step = grid
    expected = ((end - start) // step) + 1
    missing = []
    total_missing = 0
    for fr in range(start, end + 1, step):
        if fr not in available:
            total_missing += 1
            if len(missing) < MAX_REPORTED_MISSING:
                missing.append(fr)
    return missing, total_missing, expected


def _frame_aspect(source_size, region):
    width, height = source_size
    if region is not None:
        left, top, right, bottom = view_picture.pixel_box(region, width, height)
        rw, rh = max(1, right - left), max(1, bottom - top)
        return rw / float(rh)
    return width / float(max(1, height))


def _strip_note(identity, output, requested, drawn_count, tile_dims, *, region, first_source,
                record_status, missing_requested, job_missing_count, job_missing_sample,
                identical_pairs, flat_frames, transparent_frames, any_exr, scene_colour,
                any_multilayer, mixed_sizes, timed_out):
    frames_text = ", ".join(map(str, requested))
    if region:
        note = ("Frames %s of job %s (%s) as a contact strip (region crop, %dx%d tiles; left to right, top to bottom, "
                "each labelled in its top-left corner)." % (frames_text, identity, output, tile_dims[0], tile_dims[1]))
    else:
        note = ("Frames %s of job %s (%s) as a contact strip (%dx%d tiles of %dx%d frames; left to right, top to bottom, "
                "each labelled in its top-left corner)."
                % (frames_text, identity, output, tile_dims[0], tile_dims[1], first_source[0], first_source[1]))
    note += " It reads the job's current output files."
    if missing_requested:
        if record_status == "done":
            note += " Requested frame(s) %s are missing on disk (shown dark)." % ", ".join(map(str, missing_requested))
        else:
            note += (" Requested frame(s) %s were not written before the job ended (%s; shown dark)."
                     % (", ".join(map(str, missing_requested)), record_status))
    if timed_out:
        note += " Decoding stopped at the %d s strip budget; frame(s) %s are shown dark." % (
            int(JOB_STRIP_SECONDS), ", ".join(map(str, timed_out)))
    if job_missing_count:
        sample = ", ".join(map(str, job_missing_sample[:8]))
        more = " (and %d more)" % (job_missing_count - 8) if job_missing_count > 8 else ""
        if record_status == "done":
            note += " The finished job is missing %d on-grid frame(s) on disk: %s%s." % (
                job_missing_count, sample, more)
        else:
            note += " %d on-grid frame(s) were not written because job %s ended as %s." % (
                job_missing_count, identity, record_status)
    if identical_pairs:
        pairs_txt = ", ".join("%d-%d" % (a, b) for a, b in identical_pairs)
        note += " Adjacent on-grid frame pair(s) %s have identical decoded pixels." % pairs_txt
    if flat_frames:
        note += " Frame(s) %s have nearly uniform luminance (range < %d)." % (
            ", ".join(map(str, flat_frames)), view_picture.FLAT_LUMA_RANGE)
    if transparent_frames:
        note += " Frame(s) %s are fully transparent." % ", ".join(map(str, transparent_frames))
    if mixed_sizes:
        note += " Decoded frames had differing resolutions; tiles were resized to match the first frame."
    if any_exr:
        note += (" OpenEXR frames are shown as 8-bit display-referred previews through the scene's %s view transform; "
                 "reported luminance values are display-referred and clipped to display range."
                 % scene_colour["view_transform"])
    if any_multilayer:
        note += " Only the combined image is shown; separate passes, layers or views are not."
    return note


def shown_strip(window, checked, references, controller):
    """Decode 2-8 frames of a finished ``RENDER_ANIMATION`` job into one ``FINISHED_IMAGE`` strip with raw facts."""
    from . import scene_queries, view_finished, view_policy

    identity = checked["image"]
    requested = list(checked["frames"])
    region = checked.get("region")
    scene = window.scene
    wall = time.perf_counter()
    deadline = wall + JOB_STRIP_SECONDS

    record = view_finished.job_record(controller, identity)
    available, base_facts, chosen_file, stored_data, then_note = _resolve_animation_files(controller, record, checked)

    grid = _job_grid(record)
    if grid is not None:
        start, end, step = grid
        off_grid = [fr for fr in requested if not on_grid(record, fr)]
        if off_grid:
            raise coded(RuntimeError(
                "Requested frame(s) %s are outside job %s's frame grid (%d to %d, step %d)"
                % (", ".join(map(str, off_grid)), identity, start, end, step)), "VALIDATION")
    else:
        step = None

    job_missing_sample, job_missing_count, expected_count = _whole_job_missing(record, available)
    if not available:
        raise RuntimeError("Job %s kept no frames (%s), or they were moved or deleted" % (identity, record["status"]))
    if not any(fr in available for fr in requested):
        raise RuntimeError("Job %s has none of the requested frames (%s): it wrote %d frames, %d to %d"
                           % (identity, ", ".join(map(str, requested)), len(available), min(available), max(available)))

    columns, rows = view_motion.GRID[len(requested)]
    tiles = {}
    tile_dims = None
    first_source = None
    first_region_pixels = None
    per_frame = []
    adjacent_pairs = []
    identical_adjacent_pairs = []
    flat_frames = []
    fully_transparent_frames = []
    missing_requested = []
    timed_out_frames = []
    mixed_sizes = False
    any_exr = False
    any_multilayer = False
    any_exact_false = False
    unrestored_all = []
    max_transparent = 0.0
    prev_fr = None
    prev_rgb = None
    prev_luma = None

    with view_policy.making(controller) as python:
        for fr in requested:
            if fr not in available:
                missing_requested.append(fr)
                continue
            if tiles and time.perf_counter() > deadline:
                timed_out_frames.append(fr)
                continue
            shown_name = frame_file(chosen_file, fr) if chosen_file is not None else available[fr].name
            label = "Job %s frame %d" % (identity, fr)
            src = view_finished.file_source(
                scene, available[fr], references, label, shown_name, dict(base_facts),
                stored=stored_data, then=then_note,
            )
            try:
                src_w, src_h, _depth = view_picture.admit(src.path, src.label)
                if tile_dims is None:
                    aspect = _frame_aspect((src_w, src_h), region)
                    tile_dims = view_motion.tile_size(checked["resolution"], aspect, columns, rows)
                rgba_top, pic_facts, src_rgb = view_picture.decoded_rgba(
                    src.path, region, checked["resolution"],
                    stored=src.stored, target_size=tile_dims, measure_source=True,
                )
            except RuntimeError:
                raise
            except Exception as error:
                raise coded(RuntimeError("%s could not be read (%s)" % (label, str(error)[:120])),
                            "INTERNAL_ERROR") from None
            finally:
                if src.temporary is not None:
                    references.discard_observation(src.temporary)

            if src.facts.get("source_format") == "OPEN_EXR":
                any_exr = True
            if src.facts.get("multilayer"):
                any_multilayer = True
            if not src.exact:
                any_exact_false = True
            for u in src.unrestored:
                if u not in unrestored_all:
                    unrestored_all.append(u)

            tiles[fr] = rgba_top
            if first_source is None:
                first_source = list(pic_facts["source_size"])
                first_region_pixels = pic_facts.get("region_pixels")
            elif list(pic_facts["source_size"]) != first_source:
                mixed_sizes = True

            src_trans = float(pic_facts.get("transparent_source", pic_facts.get("transparent", 0.0)))
            max_transparent = max(max_transparent, src_trans)
            is_flat = bool(pic_facts.get("flat"))
            is_trans = bool(pic_facts.get("fully_transparent"))
            if is_flat:
                flat_frames.append(fr)
            if is_trans:
                fully_transparent_frames.append(fr)

            per_frame.append({
                "frame": fr,
                "source_size": list(pic_facts["source_size"]),
                "mean_luma": pic_facts["mean_luma"],
                "luma_range": pic_facts["luma_range"],
                "transparent": src_trans,
                "flat": is_flat,
                "fully_transparent": is_trans,
            })

            if prev_rgb is not None and src_rgb is not None and prev_rgb.shape == src_rgb.shape:
                diff = takes_review.compute_rgb_diff(prev_rgb, src_rgb)
                if diff is not None:
                    on_adj = (abs(fr - prev_fr) == step) if step is not None else (abs(fr - prev_fr) == 1)
                    adjacent_pairs.append({
                        "frames": [prev_fr, fr],
                        "on_grid_adjacent": on_adj,
                        "identical": diff["identical"],
                        "mean_abs_diff": diff["mean_abs_diff"],
                        "luma_delta": round(pic_facts["mean_luma"] - prev_luma, 2),
                    })
                    if on_adj and diff["identical"]:
                        identical_adjacent_pairs.append([prev_fr, fr])
            prev_fr, prev_rgb, prev_luma = fr, src_rgb, pic_facts["mean_luma"]

    prev_rgb = None  # Free last source buffer before encoding the contact sheet.
    sheet = view_motion.compose(tiles, requested, columns, rows, tile_dims)
    png = encode_png(sheet.tobytes(), sheet.shape[1], sheet.shape[0], bottom_up=False)
    ref_label = "Job %s frames %d-%d · rendered" % (identity, requested[0], requested[-1])
    if region:
        ref_label += " · region"
    reference = references.new_observation(ref_label)
    try:
        owned_paths.require_writable(reference["path"])
        Path(reference["path"]).write_bytes(png)
    except Exception:
        references.discard_observation(reference)
        raise
    reference["bytes"] = len(png)

    # CRITICAL: keep framing="FINISHED_IMAGE" (never "STRIP", which is in CURRENT_FRAMINGS).
    framing = "FINISHED_IMAGE"
    view = dict(
        reference,
        view_id=reference["id"],
        view="SCENE_CAMERA",
        framing=framing,
        shading=RENDERED,
        width=int(sheet.shape[1]),
        height=int(sheet.shape[0]),
        cache_hit=False,
        frames=requested,
        grid=[columns, rows],
        tile=list(tile_dims),
        camera={"source": framing},
    )
    if region:
        view["region"] = region

    scene_colour = view_picture.colour(scene)
    strip_facts = {
        "per_frame": per_frame,
        "adjacent_pairs": adjacent_pairs,
        "identical_adjacent_pairs": identical_adjacent_pairs,
        "flat_frames": flat_frames,
        "fully_transparent_frames": fully_transparent_frames,
        "missing_frames": missing_requested + timed_out_frames,
    }
    if job_missing_count:
        strip_facts["job_missing_frame_count"] = job_missing_count
        strip_facts["job_missing_frames"] = job_missing_sample
    if expected_count is not None:
        strip_facts["job_expected_frame_count"] = expected_count
    if mixed_sizes:
        strip_facts["mixed_sizes"] = True

    rendered = dict(
        base_facts,
        complete=True,
        source="CURRENT_OUTPUT_FILE",
        source_size=first_source,
        frames=requested,
        frame_count=len(available),
        job_frame_range=[min(available), max(available)],
        strip=strip_facts,
    )
    if region:
        rendered["region"] = region
        if first_region_pixels is not None:
            rendered["region_pixels"] = first_region_pixels
    if max_transparent > 0.0:
        rendered["transparent"] = round(max_transparent, 4)
    if any_exr:
        rendered.update(preview="DISPLAY_REFERRED", source_format="OPEN_EXR", color=scene_colour)
    if any_multilayer:
        rendered["multilayer"] = True

    side_effects = ([{"code": "render_settings_not_restored", "detail": (
        "Blender did not take these settings back; tell the person: " + ", ".join(unrestored_all[:8]))}]
        if unrestored_all else [])
    uncertainty = []
    if any_exact_false:
        uncertainty.append({"code": "render_color_approximate", "detail": (
            "The scene's view uses custom curves and its output overrides the colour management; this picture has the "
            "scene's view transform, look and exposure but the output's curves")})
    if timed_out_frames:
        uncertainty.append({"code": "strip_truncated", "detail": (
            "Stopped after %d s; frames %s are left empty"
            % (int(JOB_STRIP_SECONDS), ", ".join(map(str, timed_out_frames))))})

    result = {
        "success": True,
        "read_only": True,
        "scene_changed": False,
        "document_epoch": scene_queries.document_epoch(),
        "scene": scene.name[:128],
        "coverage": framing,
        "targets": [],
        "views": [view],
        "shading": RENDERED,
        "resolution": checked["resolution"],
        "captured_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds"),
        "uncertain": bool(uncertainty),
        "uncertainty": uncertainty,
        "side_effects": side_effects,
        "rendered": rendered,
        "note": _strip_note(
            identity, base_facts.get("output") or "", requested, len(tiles), tile_dims,
            region=region, first_source=first_source, record_status=record["status"],
            missing_requested=missing_requested, job_missing_count=job_missing_count,
            job_missing_sample=job_missing_sample, identical_pairs=identical_adjacent_pairs,
            flat_frames=flat_frames, transparent_frames=fully_transparent_frames,
            any_exr=any_exr, scene_colour=scene_colour, any_multilayer=any_multilayer,
            mixed_sizes=mixed_sizes, timed_out=timed_out_frames,
        ),
    }
    view_policy.disclose(result, python)
    return result
