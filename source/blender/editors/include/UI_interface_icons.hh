/* SPDX-FileCopyrightText: 2001-2002 NaN Holding BV. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup editorui
 */

#pragma once

#include "BLI_sys_types.hh"

/* Required for #eIconSizes. */
#include "DNA_ID_enums.h"

namespace blender {

struct Collection;
struct ID;
struct ImBuf;
struct Object;
struct PointerRNA;
struct PreviewImage;
struct Scene;
struct bContext;

namespace ui {

struct IconTextOverlay {
  char text[5];
  uchar color[4] = {0};
};

#define UI_NO_ICON_OVERLAY_TEXT NULL

#define ICON_DEFAULT_HEIGHT 16
#define ICON_DEFAULT_WIDTH 16

#define ICON_DEFAULT_HEIGHT_TOOLBAR 32

#define ICON_DEFAULT_HEIGHT_SCALE int(UI_UNIT_Y * 0.8f)
#define ICON_DEFAULT_WIDTH_SCALE int(UI_UNIT_X * 0.8f)

#define PREVIEW_DEFAULT_HEIGHT 128

#define PREVIEW_DRAG_DRAW_SIZE 96.0f

enum class AlertIcon : int8_t {
  None = -1,
  Warning = 0,
  Question = 1,
  Error = 2,
  Info = 3,
  Max,
};

ImBuf *icon_alert_imbuf_get(AlertIcon icon, float size);

/**
 * Resizable Icons for Blender
 */
void icons_init();

bool icon_get_theme_color(int icon_id, unsigned char color[4]);

/**
 * Render a #PreviewImage for the data block.
 *
 * Note that if an ID doesn't support jobs for preview creation, \a use_job will be ignored.
 *
 * Angelo: returns false when code the request ran (handlers, drivers) freed the preview or the ID
 * rendered: the request was dropped, and neither \a id nor its preview may be used again without
 * finding them anew (#ED_preview_icon_job).
 */
bool icon_render_id(const bContext *C, Scene *scene, ID *id, enum eIconSizes size, bool use_job);
/**
 * Angelo: whether #icon_render_id would render \a id's preview of \a size now (none yet, one
 * changed or missing; never a user-edited one), for local data a batch renders (materials,
 * textures, images, worlds, lights). It does not cover deferred loading from disk (a preview read
 * from a file, which #icon_set_image admits) and does not clear a user-edited preview's change flag.
 */
bool icon_render_id_would_render(const ID *id, enum eIconSizes size);

/**
 * Render the data block into the provided #PreviewImage. Angelo: returns false as
 * #icon_render_id does (then neither \a id_to_render nor \a r_preview_image may be used again).
 */
bool icon_render_id_ex(const bContext *C,
                       Scene *scene,
                       ID *id_to_render,
                       const enum eIconSizes size,
                       const bool use_job,
                       PreviewImage *r_preview_image);

/**
 * Render size for preview images and icons
 */
int icon_preview_to_render_size(enum eIconSizes size);

/**
 * Draws icon with DPI scale factor.
 */
void icon_draw(float x, float y, int icon_id);
void icon_draw_alpha(float x, float y, int icon_id, float alpha);
void icon_draw_preview(float x, float y, int icon_id, float aspect, float alpha, int size);

void icon_draw_ex(float x,
                  float y,
                  int icon_id,
                  float aspect,
                  float alpha,
                  float desaturate,
                  const uchar mono_color[4],
                  bool mono_border,
                  const IconTextOverlay *text_overlay,
                  const bool inverted = false,
                  float scale = 1.0f);

ImBuf *svg_icon_bitmap(uint icon_id, float size, bool multicolor = false);

void icons_free();
void icons_free_drawinfo(void *drawinfo);

PreviewImage *icon_to_preview(int icon_id);

int icon_from_rnaptr(const bContext *C, PointerRNA *ptr, int rnaicon, bool big);
int icon_from_idcode(int idcode);
int icon_from_library(const ID *id);
int icon_from_object_mode(int mode);
int icon_from_object_type(const Object *object);
int icon_color_from_collection(const Collection *collection);

void icon_text_overlay_init_from_count(IconTextOverlay *text_overlay,
                                       const int icon_indicator_number);

void icon_ensure_deferred(const bContext *C, int icon_id, bool big);

}  // namespace ui
}  // namespace blender
