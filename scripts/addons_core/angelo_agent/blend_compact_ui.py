# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""File-menu & F3 Blender operators for Compact ``.blend`` & ``.angelo`` scenes.

Registers:
  - ``angelo.save_compact_blend`` (File > Export > Compact .blend / .angelo…)
  - ``angelo.open_angelo_scene`` (File > Import > Open / Unpack .angelo…)
  - ``angelo.save_back_to_angelo`` (Save edited working copy back into its source ``.angelo`` with backup + conflict check)
  - ``angelo.analyze_blend_size`` (F3 / Takes Doctor tab zero-side-effect size analyzer)
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil

import bpy
from bpy_extras.io_utils import ExportHelper, ImportHelper

from . import owned_paths
from .ui_text import iface_, rpt_

_PROP_SRC_PATH = "angelo_source_path"
_PROP_SRC_SHA = "angelo_source_sha256"
_PROP_IS_BUNDLE = "angelo_source_is_bundle"
_PROP_WORK_DIR = "angelo_working_dir"


def _strip_scene_suffix(name: str) -> str:
    low = name.lower()
    for suf in ("_workspace.angelo", "_compact.blend", ".working.blend", ".angelo", ".blend"):  # i18n: filename suffix
        if low.endswith(suf):
            return name[: -len(suf)]
    return name


def _compute_suggested_save_path(filepath: str, output_format: str, bundle_mode: str = "AUTO") -> str:
    """Compute a safe non-clashing save filename that NEVER targets the open ``.blend`` by accident."""
    fp = str(filepath or "").strip()
    target_ext = ".angelo" if output_format == "ANGELO" else ".blend"
    if not fp:
        base = "scene"
        parent = Path(".")
    else:
        p = Path(fp)
        parent = p.parent
        base = _strip_scene_suffix(p.name) or "scene"

    if output_format == "ANGELO":
        leaf = f"{base}_workspace.angelo" if str(bundle_mode).upper() == "DIRECTORY" else f"{base}.angelo"
    else:
        leaf = f"{base}_compact.blend"

    cand = parent / leaf if fp else Path(leaf)
    # Extra guard: never suggest the exact currently open .blend path
    cur_fp = str(bpy.data.filepath or "").strip()
    if cur_fp and target_ext == ".blend":
        try:
            if cand.resolve() == Path(cur_fp).resolve():
                cand = parent / f"{base}_compact_copy.blend"
        except OSError:
            pass
    return str(cand)


def _update_save_extension(self, _context):
    target_ext = ".angelo" if self.output_format == "ANGELO" else ".blend"
    self.filename_ext = target_ext
    if self.output_format == "ANGELO" and self.preset == "LOSSLESS":
        self.preset = "RAW"
    elif self.output_format == "BLEND" and self.preset == "RAW":
        self.preset = "LOSSLESS"
    fp = str(getattr(self, "filepath", "") or "").strip()
    if fp:
        self.filepath = _compute_suggested_save_path(fp, self.output_format, getattr(self, "bundle_mode", "AUTO"))


def _update_bundle_mode(self, _context):
    if self.output_format == "ANGELO":
        fp = str(getattr(self, "filepath", "") or "").strip()
        if fp:
            self.filepath = _compute_suggested_save_path(fp, "ANGELO", self.bundle_mode)


def _non_clashing_file(base_dir: Path, stem: str, suffix: str) -> Path:
    cand = base_dir / f"{stem}{suffix}"
    idx = 2
    while cand.exists():
        cand = base_dir / f"{stem}_{idx}{suffix}"
        idx += 1
    return cand


def _non_clashing_dir(base_dir: Path, name: str) -> Path:
    cand = base_dir / name
    idx = 2
    while cand.exists():
        cand = base_dir / f"{name}_{idx}"
        idx += 1
    return cand


def _resolve_working_root(src: Path) -> Path:
    """Return ``src.parent`` if writable (keeping ``//`` paths intact), else persistent ``~/.angelo/working``."""
    parent = src.parent
    if parent.is_dir() and os.access(parent, os.W_OK):
        return parent
    fallback = Path.home() / ".angelo" / "working"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def _source_digest_for_tracking(src: Path) -> str:
    """Stable content digest for conflict detection on Save Back to .angelo."""
    if src.is_dir():
        mf = src / "angelo_bundle.json"
        if mf.is_file():
            return hashlib.sha256(mf.read_bytes()).hexdigest()
        return ""
    h = hashlib.sha256()
    with src.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


class ANGELO_OT_save_compact_blend(bpy.types.Operator, ExportHelper):
    bl_idname = "angelo.save_compact_blend"
    bl_label = "Save Compact .blend / .angelo"
    bl_description = (
        "Save a non-destructive compact copy as either Angelo's smallest reversible .angelo archive "
        "or a stock-Blender-compatible .blend file"
    )
    bl_options = {"REGISTER"}

    filename_ext: bpy.props.StringProperty(default=".angelo", options={"HIDDEN"})  # i18n: file extension
    filter_glob: bpy.props.StringProperty(default="*.angelo;*.blend", options={"HIDDEN"})  # i18n: file filter glob

    output_format: bpy.props.EnumProperty(
        name="Format",
        items=(
            ("ANGELO", ".angelo (Smallest — Reversible Archive)", "Reversible SDNA-aware Angelo format with embedded SHA-256 verification; decodes bit-exact back to .blend"),
            ("BLEND", ".blend (Stock Blender Compatible)", "Plain .blend that opens directly in stock Blender (no Angelo required)"),
        ),
        default="ANGELO",
        update=_update_save_extension,
    )
    preset: bpy.props.EnumProperty(
        name="Mode",
        items=(
            ("RAW", "Exact Copy (Bit-Exact — Recommended)", "Zero scene edits; 100% bit-exact reversible compression"),
            ("LOSSLESS", "Lossless Cleanup (Zero Quality Loss)", "Purges orphans, safely deduplicates identical meshes/images, promotes CORNER->POINT & pixel-exact lossless WebP/EXR"),
            ("PERCEPTUAL", "Smart Shrink (Smaller, Near-Identical)", "Lossless Normal/ORM/Displacement + WebP/AVIF albedo + 16-bit HDRI + origin-safe precision + linear F-curve cleanup"),
            ("AGGRESSIVE", "Maximum Shrink (Smallest, Lossy)", "Strongest WebP/AVIF & EXR DWAB compression + tighter precision & linear F-curve reduction"),
        ),
        default="RAW",
    )
    bundle_mode: bpy.props.EnumProperty(
        name="Packaging",
        items=(
            ("AUTO", "Single File (Auto Bundle if Libraries)", "Single .angelo scene, or ANGBDL01 bundle if linked libraries are included"),
            ("BUNDLE", "Single .angelo Bundle", "Pack scene + linked libraries into one portable ANGBDL01 .angelo file"),
            ("DIRECTORY", "Concurrent .angelo Workspace Folder", "Save independent nested .angelo files in a folder for concurrent editing"),
        ),
        default="AUTO",
        update=_update_bundle_mode,
    )
    include_linked_libraries: bpy.props.BoolProperty(
        name="Include Linked Libraries",
        description="Pack linked .blend libraries bit-exact into a multi-scene .angelo bundle or workspace folder",
        default=False,
    )
    overwrite: bpy.props.BoolProperty(
        name="Overwrite Existing Target",
        description="Allow replacing an existing file or folder at the chosen output path",
        default=False,
    )
    show_advanced: bpy.props.BoolProperty(
        name="Advanced Codec Settings",
        default=False,
    )
    image_codec: bpy.props.EnumProperty(
        name="Color Image Codec",
        items=(
            ("WEBP", "WebP (Fast & Universal)", "Blender 3.2+ native WebP"),
            ("AVIF", "AVIF (Smallest — Blender 5.3+)", "Blender 5.3 native AVIF"),
        ),
        default="WEBP",
    )
    orm_pack: bpy.props.BoolProperty(
        name="Pack Matching ORM Channels (AO/Rough/Metal)",
        default=True,
    )
    seekable: bpy.props.BoolProperty(
        name="Seekable Zstd Frames (Fast Link/Append)",
        description="Write 4 MiB seekable frames (within Blender's 16 MiB cache) for instant linking/appending",
        default=False,
    )
    seek_frame_mb: bpy.props.IntProperty(
        name="Seek Frame Size (MB)",
        default=4,
        min=1,
        max=15,
    )
    zstd_level: bpy.props.IntProperty(
        name="Zstd Compression Level",
        default=19,
        min=1,
        max=22,
    )

    def invoke(self, context, event):
        target_ext = ".angelo" if self.output_format == "ANGELO" else ".blend"
        self.filename_ext = target_ext
        if self.output_format == "ANGELO":
            self.preset = "RAW"
        elif self.output_format == "BLEND" and self.preset == "RAW":
            self.preset = "LOSSLESS"
        cur = str(bpy.data.filepath or "").strip()
        self.filepath = _compute_suggested_save_path(cur, self.output_format, self.bundle_mode)
        return super().invoke(context, event)

    def draw(self, _context):
        layout = self.layout
        box = layout.box()
        box.label(text=iface_("Non-destructive copy — open scene stays untouched."), icon="INFO", translate=False)
        layout.prop(self, "output_format")
        layout.prop(self, "preset")
        if self.preset in ("PERCEPTUAL", "AGGRESSIVE"):
            warn = layout.box()
            warn.label(text=iface_("Lossy preset: keep your source file if archiving."), icon="ERROR", translate=False)
        if self.output_format == "ANGELO":
            layout.prop(self, "bundle_mode")
            lib_n = len(bpy.data.libraries)
            if lib_n > 0:
                layout.prop(self, "include_linked_libraries", text=iface_("Include Linked Libraries ({n})", n=lib_n), translate=False)
            else:
                layout.prop(self, "include_linked_libraries")
        else:
            layout.prop(self, "seekable")
        layout.prop(self, "overwrite")
        layout.prop(self, "show_advanced", icon="TRIA_DOWN" if self.show_advanced else "TRIA_RIGHT", emboss=False)
        if self.show_advanced:
            adv = layout.box()
            if self.preset in ("PERCEPTUAL", "AGGRESSIVE"):
                adv.prop(self, "image_codec")
                adv.prop(self, "orm_pack")
            if self.output_format == "BLEND" and self.seekable:
                adv.prop(self, "seek_frame_mb")
            adv.prop(self, "zstd_level")

    def execute(self, context):
        from .studios.blend_compact.ops import apply_blend_compact_ops

        op_name = "ENCODE_ANGELO" if self.output_format == "ANGELO" else "COMPACT_BLEND"
        out_path = str(self.filepath or "").strip()
        eff_bundle_mode = str(self.bundle_mode or "AUTO").upper() if self.output_format == "ANGELO" else "SINGLE"
        want_ext = ".angelo" if self.output_format == "ANGELO" else ".blend"
        if out_path and eff_bundle_mode != "DIRECTORY" and not out_path.lower().endswith(want_ext):
            out_path = str(Path(out_path).with_suffix(want_ext))

        # Safety guard: refuse overwriting the active open .blend file even by mistake
        cur_fp = str(bpy.data.filepath or "").strip()
        if cur_fp and out_path:
            try:
                if Path(out_path).resolve() == Path(cur_fp).resolve() and not self.overwrite:
                    self.report(
                        {"ERROR"},
                        rpt_("Refused to overwrite the currently open scene file. Choose a separate output path."),
                    )
                    return {"CANCELLED"}
            except OSError:
                pass

        win = getattr(context, "window", None)
        if win is not None:
            try:
                win.cursor_set("WAIT")
            except Exception:
                pass
        try:
            # Vouch the human-picked File Browser output path with Angelo's native C write guard.
            is_dir_target = eff_bundle_mode == "DIRECTORY"
            vouch_targets = [out_path, str(Path(out_path).parent)] if is_dir_target else [out_path]
            with owned_paths.vouched_during(vouch_targets, folder=is_dir_target):
                rec = apply_blend_compact_ops(
                    context,
                    {
                        "kind": "blend_compact_ops",
                        "target": None,
                        "parameters": {
                            "operation": op_name,
                            "output_path": out_path,
                            "preset": self.preset,
                            "image_codec": self.image_codec,
                            "orm_pack": bool(self.orm_pack),
                            "bundle_mode": eff_bundle_mode,
                            "include_linked_libraries": bool(self.include_linked_libraries),
                            "seekable": bool(self.seekable) if self.output_format == "BLEND" else False,
                            "seek_frame_mb": int(self.seek_frame_mb),
                            "zstd_level": int(self.zstd_level),
                            "overwrite": bool(self.overwrite),
                            "in_place": False,
                            "verify": True,
                        },
                    },
                )
        finally:
            cur_win = getattr(bpy.context, "window", None)
            if cur_win is not None:
                try:
                    cur_win.cursor_modal_restore()
                except Exception:
                    pass

        if not rec.get("ok"):
            self.report({"ERROR"}, rpt_("Compact save failed: {reason}", reason=str(rec.get("message") or rec.get("error") or "")))
            return {"CANCELLED"}
        m = rec.get("measured") or {}
        out_bytes = int(m.get("output_bytes", m.get("angelo_bytes", 0)))
        disk_ref = int(m.get("source_disk_bytes") or m.get("raw_before_bytes") or m.get("raw_blend_bytes") or out_bytes)
        ratio = disk_ref / max(1, out_bytes)
        kind_tag = iface_("lossy") if m.get("content_lossy") else iface_("lossless")
        self.report(
            {"INFO"},
            rpt_(
                "Saved {file} ({mb:.2f} MB, {ratio:.1f}x smaller, {kind})",
                file=os.path.basename(out_path),
                mb=out_bytes / 1e6,
                ratio=ratio,
                kind=kind_tag,
            ),
        )
        return {"FINISHED"}


class ANGELO_OT_open_angelo_scene(bpy.types.Operator, ImportHelper):
    bl_idname = "angelo.open_angelo_scene"
    bl_label = "Open / Unpack .angelo Scene"
    bl_description = (
        "Open a SHA-256 verified .angelo scene, bundle, or workspace folder into a visible sibling working copy "
        "(so Save Back to .angelo and // relative links keep working), or unpack to stock .blend"
    )
    bl_options = {"REGISTER"}

    filename_ext = ".angelo"  # i18n: file extension
    filter_glob: bpy.props.StringProperty(default="*.angelo;angelo_bundle.json", options={"HIDDEN"})  # i18n: file filter glob

    action_mode: bpy.props.EnumProperty(
        name="Action",
        items=(
            ("OPEN", "Open in Angelo (Working Copy)", "Verify SHA-256, unpack to a visible working .blend beside the .angelo, and track for Save Back"),
            ("UNPACK_BLEND", "Unpack to Stock .blend", "Restore bit-exact stock-Blender-compatible .blend files beside the .angelo"),
            ("UNPACK_CONCURRENT_DIR", "Unpack to Concurrent .angelo Folder", "Extract a multi-scene .angelo bundle into independent .angelo files for concurrent editing"),
        ),
        default="OPEN",
    )
    restore_zstd: bpy.props.EnumProperty(
        name="Restored .blend Compression",
        items=(
            ("STOCK_SEEKABLE", "Stock Blender Zstd (Fast)", "Standard seekable Zstd .blend"),
            ("MAX", "Max Zstd LDM (Smallest .blend)", "Single-frame Zstd LDM .blend"),
            ("NONE", "Uncompressed .blend", "Fastest open, largest file"),
        ),
        default="STOCK_SEEKABLE",
    )
    confirm_discard_unsaved: bpy.props.BoolProperty(
        name="Discard Unsaved Changes in Current Scene",
        description="Required when opening an .angelo scene while the current scene has unsaved edits",
        default=False,
    )
    overwrite: bpy.props.BoolProperty(
        name="Overwrite Existing Target",
        default=False,
    )

    def draw(self, _context):
        layout = self.layout
        layout.prop(self, "action_mode")
        if self.action_mode == "OPEN" and bpy.data.is_dirty:
            warn = layout.box()
            warn.label(text=iface_("Current scene has unsaved changes!"), icon="ERROR", translate=False)
            warn.prop(self, "confirm_discard_unsaved")
        if self.action_mode != "UNPACK_CONCURRENT_DIR":
            layout.prop(self, "restore_zstd")
        if self.action_mode != "OPEN":
            layout.prop(self, "overwrite")

    def execute(self, context):
        from .studios.blend_compact import analyzer, angelo_codec

        raw_src = Path(str(self.filepath or "").strip())
        # Selecting angelo_bundle.json inside a workspace directory opens the workspace directory itself
        src = raw_src.parent if (raw_src.is_file() and raw_src.name == analyzer.ANGELO_BUNDLE_MANIFEST) else raw_src
        if not src.exists():
            self.report({"ERROR"}, rpt_("File not found: {path}", path=str(src)))
            return {"CANCELLED"}
        if self.action_mode == "OPEN" and bpy.data.is_dirty and not self.confirm_discard_unsaved:
            self.report(
                {"ERROR"},
                rpt_("Current scene has unsaved changes. Save first or enable 'Discard Unsaved Changes'."),
            )
            return {"CANCELLED"}

        win = getattr(context, "window", None)
        if win is not None:
            try:
                win.cursor_set("WAIT")
            except Exception:
                pass
        try:
            is_bundle = src.is_dir() or analyzer.is_angelo_bundle_file_fast(src)
            if self.action_mode == "UNPACK_CONCURRENT_DIR":
                if not is_bundle:
                    self.report({"ERROR"}, rpt_("Selected .angelo is a single scene, not a multi-scene bundle."))
                    return {"CANCELLED"}
                dst_dir = (
                    src.with_name(src.stem + "_workspace.angelo")
                    if self.overwrite
                    else _non_clashing_dir(src.parent, src.stem + "_workspace.angelo")
                )
                with owned_paths.vouched_during([str(dst_dir), str(dst_dir.parent)], folder=True):
                    rep = angelo_codec.decode_angelo_bundle(
                        src, dst_dir, unpack_mode="ANGELO_DIR", verify_sha256=True, overwrite=bool(self.overwrite)
                    )
                self.report(
                    {"INFO"},
                    rpt_(
                        "Unpacked {n} nested .angelo scenes to {dir} (SHA-256 verified)",
                        n=int(rep.get("member_count", 0)),
                        dir=dst_dir.name,
                    ),
                )
                return {"FINISHED"}

            if self.action_mode == "UNPACK_BLEND":
                if is_bundle:
                    dst_dir = (
                        src.with_name(src.stem + "_blends")
                        if self.overwrite
                        else _non_clashing_dir(src.parent, src.stem + "_blends")
                    )
                    with owned_paths.vouched_during([str(dst_dir), str(dst_dir.parent)], folder=True):
                        rep = angelo_codec.decode_angelo_bundle(
                            src,
                            dst_dir,
                            unpack_mode="BLEND",
                            restore_zstd=self.restore_zstd,
                            verify_sha256=True,
                            overwrite=bool(self.overwrite),
                        )
                    self.report(
                        {"INFO"},
                        rpt_(
                            "Unpacked {n} stock .blend files to {dir} (SHA-256 verified)",
                            n=int(rep.get("member_count", 0)),
                            dir=dst_dir.name,
                        ),
                    )
                else:
                    dst_blend = (
                        src.with_suffix(".blend")
                        if self.overwrite
                        else _non_clashing_file(src.parent, src.stem, ".blend")
                    )
                    with owned_paths.vouched_during([str(dst_blend)], folder=False):
                        rep = angelo_codec.decode_angelo_file(
                            src,
                            dst_blend,
                            restore_zstd=self.restore_zstd,
                            verify_sha256=True,
                            overwrite=bool(self.overwrite),
                        )
                    self.report(
                        {"INFO"},
                        rpt_(
                            "Unpacked stock .blend: {file} ({mb:.2f} MB, SHA-256 verified)",
                            file=dst_blend.name,
                            mb=int(rep.get("output_disk_bytes", 0)) / 1e6,
                        ),
                    )
                return {"FINISHED"}

            # OPEN in Angelo: unpack to visible sibling working copy (or persistent ~/.angelo/working if read-only)
            work_root = _resolve_working_root(src)
            src_digest = _source_digest_for_tracking(src)
            work_dir_str = ""
            if is_bundle:
                work_dir = _non_clashing_dir(work_root, src.stem + "_working")
                with owned_paths.vouched_during([str(work_dir), str(work_dir.parent)], folder=True):
                    rep = angelo_codec.decode_angelo_bundle(
                        src, work_dir, unpack_mode="BLEND", restore_zstd="NONE", verify_sha256=True, overwrite=False
                    )
                open_target = str(rep["main_output_path"])
                work_dir_str = str(work_dir.resolve())
            else:
                dst_blend = _non_clashing_file(work_root, src.stem + ".working", ".blend")
                with owned_paths.vouched_during([str(dst_blend)], folder=False):
                    angelo_codec.decode_angelo_file(
                        src, dst_blend, restore_zstd="NONE", verify_sha256=True, overwrite=False
                    )
                open_target = str(dst_blend)

            bpy.ops.wm.open_mainfile(filepath=open_target)
            scn = getattr(bpy.context, "scene", None)
            if scn is not None:
                scn[_PROP_SRC_PATH] = str(src.resolve())
                scn[_PROP_SRC_SHA] = src_digest
                scn[_PROP_IS_BUNDLE] = bool(is_bundle)
                scn[_PROP_WORK_DIR] = work_dir_str
            self.report(
                {"INFO"},
                rpt_(
                    "Opened working copy of {file} ({work}) — use 'Save Back to .angelo' when finished.",
                    file=src.name,
                    work=os.path.basename(open_target),
                ),
            )
            return {"FINISHED"}
        except Exception as err:
            self.report({"ERROR"}, rpt_("Failed to open/unpack .angelo: {reason}", reason=str(err)))
            return {"CANCELLED"}
        finally:
            cur_win = getattr(bpy.context, "window", None)
            if cur_win is not None:
                try:
                    cur_win.cursor_modal_restore()
                except Exception:
                    pass


class ANGELO_OT_save_back_to_angelo(bpy.types.Operator):
    bl_idname = "angelo.save_back_to_angelo"
    bl_label = "Save Back to .angelo"
    bl_description = (
        "Re-encode this edited working copy bit-exact back into its source .angelo file or bundle "
        "(verifies SHA-256, keeps a .bak backup, and refuses if the source changed externally)"
    )
    bl_options = {"REGISTER"}

    force_overwrite: bpy.props.BoolProperty(
        name="Overwrite Even If Source Changed on Disk",
        default=False,
    )

    @classmethod
    def poll(cls, context):
        scn = getattr(context, "scene", None)
        return scn is not None and bool(scn.get(_PROP_SRC_PATH, ""))

    def execute(self, context):
        from .studios.blend_compact import angelo_codec, compactor

        scn = context.scene
        src_str = str(scn.get(_PROP_SRC_PATH, "") or "").strip()
        expected_sha = str(scn.get(_PROP_SRC_SHA, "") or "").strip()
        is_bundle = bool(scn.get(_PROP_IS_BUNDLE, False))
        work_dir_str = str(scn.get(_PROP_WORK_DIR, "") or "").strip()
        if not src_str:
            self.report({"ERROR"}, rpt_("This scene is not an opened .angelo working copy."))
            return {"CANCELLED"}
        src_p = Path(src_str)

        # Conflict check: refuse if source .angelo changed externally since we opened it
        if src_p.exists() and expected_sha and not self.force_overwrite:
            cur_sha = _source_digest_for_tracking(src_p)
            if cur_sha and cur_sha != expected_sha:
                self.report(
                    {"ERROR"},
                    rpt_(
                        "Source {file} changed on disk since you opened it. Save a new copy or enable Force Overwrite.",
                        file=src_p.name,
                    ),
                )
                return {"CANCELLED"}

        win = getattr(context, "window", None)
        if win is not None:
            try:
                win.cursor_set("WAIT")
            except Exception:
                pass
        try:
            # First save the working .blend copy if it has a path so bundle repacks pick up the latest edits
            cur_fp = str(bpy.data.filepath or "").strip()
            if cur_fp:
                with owned_paths.vouched_during([cur_fp], folder=False):
                    bpy.ops.wm.save_as_mainfile(filepath=cur_fp, compress=False)

            bak_p = src_p.with_name(src_p.name + ".bak")
            if is_bundle and work_dir_str and Path(work_dir_str).is_dir():
                bmode = "DIRECTORY" if src_p.is_dir() else "BUNDLE"
                vouch_list = [str(src_p), str(src_p.parent), str(bak_p)]
                with owned_paths.vouched_during(vouch_list, folder=True):
                    if src_p.is_file():
                        shutil.copy2(src_p, bak_p)
                    rep = angelo_codec.encode_angelo_bundle_from_dir(
                        Path(work_dir_str), src_p, bundle_mode=bmode, verify=True, overwrite=True
                    )
                out_bytes = int(rep.get("angelo_bytes", 0))
            else:
                with owned_paths.vouched_during([str(src_p), str(bak_p)], folder=False):
                    if src_p.is_file():
                        shutil.copy2(src_p, bak_p)
                    rep = compactor.write_open_scene_compacted(
                        src_p,
                        target_format="ANGELO",
                        preset="RAW",
                        verify=True,
                        overwrite=True,
                    )
                out_bytes = int(rep.get("output_bytes", 0))

            scn[_PROP_SRC_SHA] = _source_digest_for_tracking(src_p)
            self.report(
                {"INFO"},
                rpt_(
                    "Saved back to {file} ({mb:.2f} MB, SHA-256 verified, backup {bak})",
                    file=src_p.name,
                    mb=out_bytes / 1e6,
                    bak=bak_p.name,
                ),
            )
            return {"FINISHED"}
        except Exception as err:
            self.report({"ERROR"}, rpt_("Save Back to .angelo failed: {reason}", reason=str(err)))
            return {"CANCELLED"}
        finally:
            cur_win = getattr(bpy.context, "window", None)
            if cur_win is not None:
                try:
                    cur_win.cursor_modal_restore()
                except Exception:
                    pass


class ANGELO_OT_analyze_blend_size(bpy.types.Operator):
    bl_idname = "angelo.analyze_blend_size"
    bl_label = "Analyze .blend File Size"
    bl_description = "Instantly profile estimated scene size by category (Textures, Meshes, Shape Keys, Animation) and top assets"
    bl_options = {"REGISTER"}

    def execute(self, context):
        from .studios.blend_compact.ops import apply_blend_compact_ops

        rec = apply_blend_compact_ops(
            context,
            {"kind": "blend_compact_ops", "target": None, "parameters": {"operation": "ANALYZE"}},
        )
        if not rec.get("ok"):
            self.report({"ERROR"}, rpt_("Analyze failed: {reason}", reason=str(rec.get("message") or rec.get("error") or "")))
            return {"CANCELLED"}
        m = rec.get("measured") or {}
        owners = m.get("by_owner_bytes") or {}
        labels = {
            "IM": iface_("Textures"),
            "ME": iface_("Meshes"),
            "KE": iface_("Shape Keys"),
            "AC": iface_("Animation"),
        }
        top = ", ".join(
            f"{labels.get(k, k)} {v / 1e6:.1f} MB" for k, v in list(owners.items())[:4] if v > 0
        )
        self.report(
            {"INFO"},
            rpt_(
                "Estimated raw {raw:.2f} MB (disk {disk:.2f} MB) | {top}",
                raw=float(m.get("raw_mb", 0.0)),
                disk=float(m.get("disk_mb", 0.0)),
                top=top or iface_("empty"),
            ),
        )
        return {"FINISHED"}


def draw_export_menu(self, context):
    layout = self.layout
    scn = getattr(context, "scene", None)
    if scn is not None and scn.get(_PROP_SRC_PATH, ""):
        layout.operator(
            ANGELO_OT_save_back_to_angelo.bl_idname,
            text=iface_("Save Back to .angelo ({file})", file=os.path.basename(str(scn.get(_PROP_SRC_PATH)))),
            translate=False,
        )
    layout.operator(
        ANGELO_OT_save_compact_blend.bl_idname,
        text=iface_("Compact .blend / .angelo Scene (.angelo, .blend)"),
        translate=False,
    )


def draw_import_menu(self, _context):
    self.layout.operator(
        ANGELO_OT_open_angelo_scene.bl_idname,
        text=iface_("Open / Unpack .angelo Scene (.angelo)"),
        translate=False,
    )


CLASSES = (
    ANGELO_OT_save_compact_blend,
    ANGELO_OT_open_angelo_scene,
    ANGELO_OT_save_back_to_angelo,
    ANGELO_OT_analyze_blend_size,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_file_export.append(draw_export_menu)
    bpy.types.TOPBAR_MT_file_import.append(draw_import_menu)


def unregister():
    for mt, fn in (
        (bpy.types.TOPBAR_MT_file_import, draw_import_menu),
        (bpy.types.TOPBAR_MT_file_export, draw_export_menu),
    ):
        try:
            mt.remove(fn)
        except ValueError:
            pass
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
