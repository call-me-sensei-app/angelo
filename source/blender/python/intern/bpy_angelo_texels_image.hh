/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <optional>

#include "BLI_span.hh"

#include "DNA_image_types.h"

struct _object;

namespace blender {

struct ImBuf;
struct UndoStack;

namespace angelo::texels {

/** An image buffer acquired for one call, for one UDIM tile or the whole image. */
struct HeldBuffer {
  Image *image;
  ImageUser user;
  ImBuf *ibuf = nullptr;

  HeldBuffer(Image *image, std::optional<int> tile = std::nullopt);
  ~HeldBuffer();
  HeldBuffer(const HeldBuffer &) = delete;
  HeldBuffer &operator=(const HeldBuffer &) = delete;

  bool inside(int x, int y) const;
  int64_t index(int x, int y) const;

 private:
  void *lock_ = nullptr;
};

/** Extract the RNA pointer without dereferencing the supplied image. */
Image *image_argument(_object *object);
bool paintable_source(const Image &image);
/** Discard the writer's verified pending image step without encoding or restoring it. */
bool discard_pending_image_step(UndoStack &stack);
_object *read(_object *self, _object *args);
_object *read_pixels(_object *self, _object *args);

/** Recording calls require the stroke's pending image Undo step to still be current. */
size_t paint(HeldBuffer &held, Span<int> xy, const float display[4], bool recording);
size_t restore(HeldBuffer &held, Span<int> xy);
/** Nullopt means fill scratch storage could not be allocated. */
std::optional<size_t> fill(HeldBuffer &held,
                           int x,
                           int y,
                           const float display[4],
                           bool diagonal,
                           const uchar *allowed,
                           bool recording);

}  // namespace angelo::texels
}  // namespace blender
