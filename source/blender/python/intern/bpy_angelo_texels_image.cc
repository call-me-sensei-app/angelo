/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * Whole-texel image access, Undo tiles and redraw for the Pixel Pencil.
 */

#include <Python.h>

#include <algorithm>
#include <memory>

#include "BLI_bit_span_ops.hh"
#include "BLI_math_base_c.hh"
#include "BLI_math_bits.hh"
#include "BLI_math_color_c.hh"
#include "BLI_math_vector_c.hh"
#include "BLI_rect.hh"
#include "BLI_utildefines.hh"

#include "BKE_image.hh"
#include "BKE_paint_types.hh"
#include "BKE_undo_system.hh"

#include "DNA_ID.h"
#include "DNA_image_types.h"
#include "DNA_scene_types.h"

#include "ED_paint.hh"

#include "IMB_colormanagement.hh"
#include "IMB_imbuf.hh"
#include "IMB_imbuf_types.hh"
#include "IMB_partial_update.hh"

#include "MEM_guardedalloc.h"

#include "RNA_access.hh"
#include "RNA_prototypes.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "bpy_angelo_texels_image.hh"
#include "bpy_rna.hh"

namespace blender::angelo::texels {

Image *image_argument(PyObject *object)
{
  const PointerRNA *ptr = pyrna_struct_as_ptr(object, RNA_Image);
  Image *image = ptr != nullptr ? ptr->data_as<Image>() : nullptr;
  if (image == nullptr && !PyErr_Occurred()) {
    PyErr_SetString(PyExc_TypeError, "Expected a live Blender image");
  }
  return image;
}

bool paintable_source(const Image &image)
{
  if (!ELEM(image.source, IMA_SRC_FILE, IMA_SRC_GENERATED, IMA_SRC_TILED)) {
    PyErr_SetString(PyExc_ValueError, "a stroke needs a file, generated, or tiled image");
    return false;
  }
  return true;
}

bool discard_pending_image_step(UndoStack &stack)
{
  if (BKE_undosys_restore_protects_stack(&stack)) {
    return false;
  }
  UndoStep *step = stack.step_init;
  BLI_assert(step != nullptr && step->type == BKE_UNDOSYS_TYPE_IMAGE);
  /* The unlinked step owns tile snapshots. Freeing them never reads the canvas or its buffers. */
  stack.step_init = nullptr;
  step->type->step_free(step);
  MEM_delete(step);
  return true;
}

HeldBuffer::HeldBuffer(Image *image, const std::optional<int> tile) : image(image)
{
  BKE_imageuser_default(&user);
  user.tile = tile.value_or(0);
  /* The whole-image read uses the same default frame, tile and lock as Image.pixels. */
  ibuf = BKE_image_acquire_ibuf(image, tile ? &user : nullptr, tile ? nullptr : &lock_);
  if (ibuf == nullptr || (ibuf->float_data() == nullptr && ibuf->byte_data() == nullptr)) {
    PyErr_SetString(PyExc_ValueError, "the image has no pixels for that tile");
  }
  else if (ibuf->float_data() != nullptr && ibuf->channels != 4) {
    PyErr_SetString(PyExc_ValueError, "only four-channel float images can be painted");
  }
  else {
    return;
  }
  BKE_image_release_ibuf(image, ibuf, lock_);
  ibuf = nullptr;
  lock_ = nullptr;
}

HeldBuffer::~HeldBuffer()
{
  BKE_image_release_ibuf(image, ibuf, lock_);
}

bool HeldBuffer::inside(const int x, const int y) const
{
  return x >= 0 && y >= 0 && x < ibuf->x && y < ibuf->y;
}

int64_t HeldBuffer::index(const int x, const int y) const
{
  return int64_t(y) * ibuf->x + x;
}

/** Display input is sRGB. The buffer stores it in its own byte colour space or as premultiplied
 * scene-linear floats. */
struct Ink {
  uchar bytes[4];
  float floats[4];
};

static Ink ink_for(const ImBuf *ibuf, const float display[4])
{
  Ink ink;
  float rgb[3] = {display[0], display[1], display[2]};
  const float alpha = clamp_f(display[3], 0.0f, 1.0f);
  if (ibuf->byte_data() != nullptr) {
    if (!IMB_colormanagement_space_is_srgb(&ibuf->byte_colorspace())) {
      IMB_colormanagement_srgb_to_scene_linear_v3(rgb, rgb);
      IMB_colormanagement_scene_linear_to_colorspace_v3(rgb, &ibuf->byte_colorspace());
    }
    rgb_float_to_uchar(ink.bytes, rgb);
    ink.bytes[3] = unit_float_to_uchar_clamp(alpha);
  }
  IMB_colormanagement_srgb_to_scene_linear_v3(ink.floats, display);
  mul_v3_fl(ink.floats, alpha);
  ink.floats[3] = alpha;
  return ink;
}

static bool same_texel(const ImBuf *ibuf, const int64_t a, const int64_t b)
{
  if (ibuf->float_data() != nullptr) {
    const float *fa = ibuf->float_data() + 4 * size_t(a);
    const float *fb = ibuf->float_data() + 4 * size_t(b);
    return fa[0] == fb[0] && fa[1] == fb[1] && fa[2] == fb[2] && fa[3] == fb[3];
  }
  const uchar *ba = ibuf->byte_data() + 4 * size_t(a);
  const uchar *bb = ibuf->byte_data() + 4 * size_t(b);
  return ba[0] == bb[0] && ba[1] == bb[1] && ba[2] == bb[2] && ba[3] == bb[3];
}

static void record_region(HeldBuffer &held,
                          const bool recording,
                          const int x,
                          const int y,
                          const int width,
                          const int height)
{
  if (recording) {
    ED_imapaint_dirty_region(held.image, held.ibuf, &held.user, x, y, width, height);
  }
  else {
    IMB_mark_dirty(held.ibuf);
  }
}

static void publish(HeldBuffer &held, const rcti &written)
{
  ImBuf *ibuf = held.ibuf;
  if (!BLI_rcti_is_empty(&written)) {
    if (ibuf->color_mode == ImColorMode::BW) {
      ibuf->color_mode = ImColorMode::RGBA; /* As Blender's paint: a grey buffer gains colour. */
      IMB_partial_update_mark_full(ibuf);
    }
    else {
      IMB_partial_update_mark_region(ibuf, written);
    }
    WM_main_add_notifier(NC_IMAGE | NA_PAINTING, held.image);
  }
  ED_imapaint_clear_partial_redraw();
}

static void include_run(rcti &bounds, const int x_start, const int x_end, const int y)
{
  rcti run;
  BLI_rcti_init(&run, x_start, x_end, y, y + 1);
  BLI_rcti_do_minmax_rcti(&bounds, &run);
}

size_t paint(HeldBuffer &held, const Span<int> xy, const float display[4], const bool recording)
{
  ImBuf *ibuf = held.ibuf;
  const Ink ink = ink_for(ibuf, display);
  rcti written;
  BLI_rcti_init_minmax(&written);
  size_t count = 0;
  for (int64_t i = 0; i < xy.size(); i += 2) {
    const int x = xy[i], y = xy[i + 1];
    if (!held.inside(x, y)) {
      continue;
    }
    record_region(held, recording, x, y, 1, 1);
    const size_t offset = 4 * size_t(held.index(x, y));
    if (ibuf->float_data() != nullptr) {
      copy_v4_v4(ibuf->float_data_for_write() + offset, ink.floats);
    }
    else {
      std::copy_n(ink.bytes, 4, ibuf->byte_data_for_write() + offset);
    }
    include_run(written, x, x + 1, y);
    count++;
  }
  publish(held, written);
  return count;
}

size_t restore(HeldBuffer &held, const Span<int> xy)
{
  ImBuf *ibuf = held.ibuf;
  PaintTileMap *tiles = ED_image_paint_tile_map_get();
  rcti written;
  BLI_rcti_init_minmax(&written);
  size_t count = 0;
  for (int64_t i = 0; i < xy.size(); i += 2) {
    const int x = xy[i], y = xy[i + 1];
    if (!held.inside(x, y)) {
      continue;
    }
    const ImBuf *before = ED_image_paint_tile_find(tiles,
                                                held.image,
                                                ibuf,
                                                &held.user,
                                                x >> ED_IMAGE_UNDO_TILE_BITS,
                                                y >> ED_IMAGE_UNDO_TILE_BITS,
                                                nullptr,
                                                false);
    if (before == nullptr) {
      continue; /* This stroke has not touched the tile. */
    }
    const int local = (y & (ED_IMAGE_UNDO_TILE_SIZE - 1)) * ED_IMAGE_UNDO_TILE_SIZE +
                      (x & (ED_IMAGE_UNDO_TILE_SIZE - 1));
    const size_t offset = 4 * size_t(held.index(x, y));
    if (ibuf->float_data() != nullptr) {
      copy_v4_v4(ibuf->float_data_for_write() + offset, before->float_data() + 4 * local);
    }
    else {
      std::copy_n(before->byte_data() + 4 * local, 4, ibuf->byte_data_for_write() + offset);
    }
    include_run(written, x, x + 1, y);
    count++;
  }
  publish(held, written);
  return count;
}

template<typename T> using FillStorage = std::unique_ptr<T[], decltype(&MEM_delete<T>)>;

/** Pending scanlines are represented by their leftmost texel. Keep a stack of nonempty words
 * so even a one-texel-wide run uses a bit, and finding the next seed takes constant time. */
class FillFrontier {
  FillStorage<bits::BitInt> pending_;
  FillStorage<int64_t> nonempty_words_;
  int64_t size_ = 0;

 public:
  explicit FillFrontier(const size_t words)
      : pending_(MEM_new_array_zeroed<bits::BitInt>(words, __func__), MEM_delete<bits::BitInt>),
        nonempty_words_(MEM_new_array_uninitialized<int64_t>(words, __func__), MEM_delete<int64_t>)
  {
  }

  bool allocated() const
  {
    return pending_ && nonempty_words_;
  }

  void push(const int64_t texel)
  {
    const int64_t word_index = texel / bits::BitsPerInt;
    bits::BitInt &word = pending_[word_index];
    if (word == 0) {
      nonempty_words_[size_++] = word_index;
    }
    word |= bits::mask_single_bit(texel % bits::BitsPerInt);
  }

  bool is_empty() const
  {
    return size_ == 0;
  }

  int64_t pop()
  {
    const int64_t word_index = nonempty_words_[size_ - 1];
    bits::BitInt &word = pending_[word_index];
    const int bit = int(bitscan_forward_clear_uint64(&word));
    if (word == 0) {
      size_--;
    }
    return word_index * bits::BitsPerInt + bit;
  }
};

static size_t collect_fill(const HeldBuffer &held,
                           const int x,
                           const int y,
                           const uchar *allowed,
                           const bool diagonal,
                           bits::MutableBoundedBitSpan selected,
                           FillFrontier &pending,
                           rcti &bounds)
{
  const int width = held.ibuf->x, height = held.ibuf->y;
  const int64_t seed = held.index(x, y);
  size_t count = 0;

  const auto can_add = [&](const int64_t index) {
    return !selected[index] && (allowed == nullptr || allowed[index]) &&
           same_texel(held.ibuf, index, seed);
  };
  const auto add_run = [&](const int64_t row, const int row_y, const int hit_x) {
    int start = hit_x, end = hit_x + 1;
    while (start > 0 && can_add(row + start - 1)) {
      start--;
    }
    while (end < width && can_add(row + end)) {
      end++;
    }
    selected.slice(IndexRange(row + start, end - start)).set_all(true);
    pending.push(row + start);
    include_run(bounds, start, end, row_y);
    count += size_t(end - start);
    return end;
  };

  add_run(held.index(0, y), y, x);
  while (!pending.is_empty()) {
    const int64_t first = pending.pop();
    const int row_y = int(first / width);
    const int start = int(first % width);
    const int64_t row = first - start;
    /* Each discovery marks a maximal run, so distinct selected runs on a row have a gap. */
    int end = start + 1;
    while (end < width && selected[row + end]) {
      end++;
    }
    const int probe_start = start - (diagonal && start > 0);
    const int probe_end = end + (diagonal && end < width);
    for (const int next_y : {row_y - 1, row_y + 1}) {
      if (next_y < 0 || next_y >= height) {
        continue;
      }
      const int64_t next_row = held.index(0, next_y);
      for (int next_x = probe_start; next_x < probe_end;) {
        if (can_add(next_row + next_x)) {
          next_x = add_run(next_row, next_y, next_x);
        }
        else {
          next_x++;
        }
      }
    }
  }
  return count;
}

std::optional<size_t> fill(HeldBuffer &held,
                           const int x,
                           const int y,
                           const float display[4],
                           const bool diagonal,
                           const uchar *allowed,
                           const bool recording)
{
  if (!held.inside(x, y) || (allowed != nullptr && !allowed[held.index(x, y)])) {
    return 0;
  }
  ImBuf *ibuf = held.ibuf;
  const int64_t total = int64_t(ibuf->x) * ibuf->y;
  const size_t words = size_t((total + bits::BitsPerInt - 1) / bits::BitsPerInt);
  FillStorage<bits::BitInt> selected_words(MEM_new_array_zeroed<bits::BitInt>(words, __func__),
                                          MEM_delete<bits::BitInt>);
  if (!selected_words) {
    return std::nullopt;
  }
  bits::MutableBoundedBitSpan selected(selected_words.get(), total);
  rcti written;
  BLI_rcti_init_minmax(&written);
  size_t count;
  {
    FillFrontier pending(words);
    if (!pending.allocated()) {
      return std::nullopt;
    }
    count = collect_fill(held, x, y, allowed, diagonal, selected, pending, written);
  }
  /* Snapshot each Undo tile in the bounding rectangle once, before modifying any texel. */
  record_region(held,
                recording,
                written.xmin,
                written.ymin,
                BLI_rcti_size_x(&written),
                BLI_rcti_size_y(&written));
  const Ink ink = ink_for(ibuf, display);
  if (ibuf->float_data() != nullptr) {
    float *pixels = ibuf->float_data_for_write();
    bits::foreach_1_index(selected, [&](const int64_t index) {
      copy_v4_v4(pixels + 4 * size_t(index), ink.floats);
    });
  }
  else {
    uchar *pixels = ibuf->byte_data_for_write();
    bits::foreach_1_index(selected, [&](const int64_t index) {
      std::copy_n(ink.bytes, 4, pixels + 4 * size_t(index));
    });
  }
  publish(held, written);
  return count;
}

}  // namespace blender::angelo::texels
