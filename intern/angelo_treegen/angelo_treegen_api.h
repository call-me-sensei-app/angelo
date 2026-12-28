/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 * SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Plain-C ABI for Angelo's native TreeGen bridge (bf_intern_angelo_treegen).
 * Wraps vendored MIT `extern/treegen` with fused Blender-ready mesh adaptation (+Z up,
 * unused-vertex compaction, V-flipped UVs, linear RGBA vertex tint, hierarchical wind weights)
 * and a fast multi-threaded Level-0 PBR material finisher (delighted albedo, unit normals,
 * glTF-ordered ORM + height, backlit leaf/soil/water scatter, vertically flipped for Blender).
 */
#ifndef ANGELO_TREEGEN_API_H
#define ANGELO_TREEGEN_API_H

#include <stdint.h>

#if defined(_WIN32)
#  if defined(ANGELO_TREEGEN_BUILD)
#    define ANGELO_TG_API __declspec(dllexport)
#  else
#    define ANGELO_TG_API __declspec(dllimport)
#  endif
#else
#  define ANGELO_TG_API __attribute__((visibility("default")))
#endif

#ifdef __cplusplus
extern "C" {
#endif

#define ANGELO_TREEGEN_ABI_VERSION 1u

typedef enum AngeloTreeStatus {
  ANGELO_TG_OK = 0,
  ANGELO_TG_ERR_ARG = 1,
  ANGELO_TG_ERR_NOT_FOUND = 2,
  ANGELO_TG_ERR_MEMORY = 3,
  ANGELO_TG_ERR_INTERNAL = 4,
} AngeloTreeStatus;

typedef enum AngeloTreeSurface {
  ANGELO_TG_SURFACE_AUTO = 0,
  ANGELO_TG_SURFACE_BARK = 1,
  ANGELO_TG_SURFACE_LEAF = 2,
  ANGELO_TG_SURFACE_STONE = 3,
  ANGELO_TG_SURFACE_SOIL = 4,
  ANGELO_TG_SURFACE_WATER = 5,
} AngeloTreeSurface;

typedef struct AngeloTreeNumSetting {
  const char *name;
  double value;
} AngeloTreeNumSetting;

typedef struct AngeloTreeTextSetting {
  const char *name;
  const char *value;
} AngeloTreeTextSetting;

typedef struct AngeloTreeGrowOptions {
  uint32_t struct_size;
  uint32_t pbr_finish;      /* 1 = run fast Level-0 PBR finisher; 0 = raw painted maps (still V-flipped/ORM-ready) */
  uint32_t surface_override;/* AngeloTreeSurface (0 = AUTO) */
  uint32_t flip_v;          /* 1 = flip image rows and UV V for Blender bottom-up convention */
  uint32_t z_up;            /* 1 = swizzle +Y up -> +Z up: (x, y, z) -> (x, -z, y) */
  uint32_t compact_unused;  /* 1 = strip vertices unused by any triangle (e.g. closeup mode) */
  uint32_t compute_wind;    /* 1 = synthesize wind_mask (float) and wind_rgba (float[4]) */
  float delight;            /* 0..1 delighting strength (<0 disables delighting, 0 defaults to 1.0) */
  float roughness_scale;    /* roughness multiplier (<=0 defaults to 1.0) */
} AngeloTreeGrowOptions;

typedef struct AngeloTreeImage {
  const uint8_t *rgba;      /* tightly packed width * height * 4 uint8_t bytes */
  uint32_t width;
  uint32_t height;
} AngeloTreeImage;

typedef struct AngeloTreePart {
  uint32_t struct_size;
  uint32_t is_leaf;
  uint32_t surface;         /* resolved AngeloTreeSurface */
  uint32_t vertex_count;
  uint32_t index_count;     /* multiple of 3 */
  const float *positions;   /* vertex_count * 3 */
  const float *normals;     /* vertex_count * 3 */
  const float *colors_rgba; /* vertex_count * 4 linear float32 (may exceed 1.0) */
  const float *uvs;         /* vertex_count * 2 */
  const float *wind_mask;   /* vertex_count (NULL if compute_wind == 0) */
  const float *wind_rgba;   /* vertex_count * 4: R=trunk, G=branch, B=leaf, A=phase (NULL if compute_wind == 0) */
  const uint32_t *indices;  /* index_count */
  AngeloTreeImage base_color; /* sRGB RGBA8, alpha cutout at 0.5 */
  AngeloTreeImage normal;     /* linear RGBA8 tangent-space normal */
  AngeloTreeImage orm;        /* linear RGBA8: R=AO, G=Roughness, B=Metal, A=Height (glTF ORM order!) */
  AngeloTreeImage scatter;    /* sRGB RGBA8 backlit leaf/soil/water scatter (width=0 when unused) */
  float specular;
  float ior;
  float bounds_min[3];
  float bounds_max[3];
} AngeloTreePart;

typedef struct AngeloTreeGroundDesc {
  uint32_t struct_size;
  const char *preset;       /* "meadow", "lawn", "pasture", "tussock", "prairie", "sedge", "woodland", "alpine", "dirt" */
  uint32_t quality;         /* 0=light, 1=balanced, 2=fine */
  uint32_t is_round;        /* 1=feathered round patch, 0=square tile */
  uint32_t texels;          /* power of two 64..2048 for soil textures */
  double seed;              /* <0 keeps preset default */
  double metres;            /* <=0 keeps preset default */
  double density;           /* <=0 keeps preset default */
  double height;            /* <=0 keeps preset default */
  double width;             /* <=0 keeps preset default */
  double bend;              /* <0 keeps preset default */
  double patchiness;        /* <0 keeps preset default */
  double dryness;           /* <0 keeps preset default */
  double variation;         /* <0 keeps preset default */
  const char *soil;         /* NULL/empty keeps preset default */
  const char *green;        /* NULL/empty keeps preset default */
  const char *tips;         /* NULL/empty keeps preset default */
} AngeloTreeGroundDesc;

typedef struct AngeloTreeWaterDesc {
  uint32_t struct_size;
  uint32_t texels;          /* power of two 64..2048 */
  double metres;            /* tile side in metres */
  double wind;              /* wind speed m/s (1..30) */
  double direction;         /* radians */
  double choppiness;        /* 0..2 */
  double seed;
  uint32_t flip_v;          /* 1 = vertical flip for Blender */
} AngeloTreeWaterDesc;

typedef struct AngeloTreeResult AngeloTreeResult;

ANGELO_TG_API uint32_t angelo_tg_abi_version(void);
ANGELO_TG_API uint32_t angelo_tg_upstream_version(void);
ANGELO_TG_API const char *angelo_tg_last_error(void);
ANGELO_TG_API void angelo_tg_set_threads(uint32_t count);

ANGELO_TG_API uint32_t angelo_tg_species_count(void);
ANGELO_TG_API const char *angelo_tg_species_name(uint32_t index);
ANGELO_TG_API const char *angelo_tg_species_kind(uint32_t index);

ANGELO_TG_API int32_t angelo_tg_grow_plant(
    const char *species,
    const AngeloTreeNumSetting *num_settings,
    uint32_t num_count,
    const AngeloTreeTextSetting *text_settings,
    uint32_t text_count,
    const AngeloTreeGrowOptions *options,
    AngeloTreeResult **out_result);

ANGELO_TG_API int32_t angelo_tg_grow_turf(
    const AngeloTreeGroundDesc *desc,
    const AngeloTreeGrowOptions *options,
    AngeloTreeResult **out_result);

ANGELO_TG_API int32_t angelo_tg_paint_soil(
    const AngeloTreeGroundDesc *desc,
    const AngeloTreeGrowOptions *options,
    AngeloTreeResult **out_result);

ANGELO_TG_API int32_t angelo_tg_make_water(
    const AngeloTreeWaterDesc *desc,
    AngeloTreeResult **out_result);

ANGELO_TG_API uint32_t angelo_tg_result_part_count(const AngeloTreeResult *result);
ANGELO_TG_API int32_t angelo_tg_result_part(
    const AngeloTreeResult *result,
    uint32_t index,
    AngeloTreePart *out_part);
ANGELO_TG_API void angelo_tg_result_destroy(AngeloTreeResult *result);

#ifdef __cplusplus
}
#endif

#endif /* ANGELO_TREEGEN_API_H */
